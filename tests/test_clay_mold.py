from __future__ import annotations

import copy
import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from clay_mold.core import (  # noqa: E402
    canonical_placement,
    load_json,
    material_desk,
    run_session_plan,
    validate_intake,
    verify_package,
    evaluate_order,
)
from clay_mold.render import write_artifact  # noqa: E402
from clay_mold.cli import make_handler  # noqa: E402
from http.server import ThreadingHTTPServer  # noqa: E402


class ClayMoldExerciseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.package_path = ROOT / "examples" / "package.json"
        cls.pkg = load_json(cls.package_path)
        cls.base_dir = cls.package_path.parent

    def test_chain_and_all_present_fingerprints_verify(self) -> None:
        report = verify_package(self.pkg, self.base_dir)
        self.assertTrue(report["fingerprints_ok"])
        # The one missing independent original is an expected, localized block.
        self.assertFalse(report["complete"])
        self.assertEqual(report["blocked_drawing_ids"], ["D-STANDALONE-01"])
        chain_errors = [c for c in report["checks"] if c["code"].startswith("CHAIN") and c["severity"] == "error"]
        self.assertEqual(chain_errors, [])

    def test_material_desk_reports_usable_layers_and_remake_regions(self) -> None:
        desk = material_desk(self.pkg, self.base_dir)
        usable = {(layer["build_id"], layer["layer_id"]): layer["usable"]
                  for layer in desk["usable_layers"]}
        self.assertTrue(usable[("BUILD-NORMAL-LEGAL", "L-TOP")])
        self.assertTrue(usable[("BUILD-A-INSET", "L-A-INSERT")])
        self.assertFalse(usable[("BUILD-MISSING-DEP", "L-IND")])
        regions = {(region["source"], region["build_id"], region["block_id"])
                   for region in desk["reworkable_regions"]}
        self.assertIn(("build_author_redo", "BUILD-A-INSET", "BLK-A-PATTERN"), regions)
        self.assertIn(("approved_revision", "BUILD-A-INSET", "BLK-A-PATTERN"), regions)
        self.assertEqual(desk["protected_old_finished"][0]["id"], "OLD-FIN-LOCKED-01")

    def test_same_named_real_versions_are_different_builds(self) -> None:
        self.assertEqual(canonical_placement(self.pkg, "D-TOP-LEGAL"),
                         ([2, 0], "BUILD-NORMAL-LEGAL"))
        self.assertEqual(canonical_placement(self.pkg, "D-TOP-ALT"),
                         ([0, 0], "BUILD-TOP-ALT"))

    def test_legal_normal_order_aligns_notch_to_two_cell_flange(self) -> None:
        result = evaluate_order(self.pkg, "ORD-NORMAL", base_dir=self.base_dir)
        self.assertEqual(result["status"], "ready",
                         json.dumps(result["checks"], ensure_ascii=False, indent=2))
        alignment = result["alignment"][0]
        self.assertTrue(alignment["ok"])
        self.assertEqual(alignment["expected_rect"], [2, 0, 2, 1])
        self.assertEqual(alignment["actual_rect"], [2, 0, 2, 1])
        self.assertEqual(result["material_usage_mm3"], 56800.0)
        self.assertTrue(any(c["code"] == "MOLD_HEAD_READY" for c in result["checks"]))

    def test_swapping_real_but_other_version_is_blocked_with_reasons(self) -> None:
        result = evaluate_order(
            self.pkg, "ORD-NORMAL",
            overrides={"surface_drawing_id": "D-TOP-ALT"},
            base_dir=self.base_dir,
        )
        self.assertEqual(result["status"], "blocked")
        codes = {c["code"] for c in result["checks"] if c["severity"] == "error"}
        self.assertIn("SURFACE_VERSION_NOT_REGISTERED_FOR_BUILD", codes)
        self.assertIn("FEATURE_ALIGNMENT_MISMATCH", codes)
        self.assertIn("OVERLAP_AUTHOR_NOT_AUTHORIZED", codes)
        alignment = result["alignment"][0]
        self.assertEqual(alignment["actual_rect"], [0, 0, 2, 1])
        self.assertEqual(alignment["expected_rect"], [2, 0, 2, 1])

    def test_thin_head_blocks_even_though_clay_is_ready(self) -> None:
        result = evaluate_order(
            self.pkg, "ORD-NORMAL",
            overrides={"mold_head_id": "HEAD-THIN-8"},
            base_dir=self.base_dir,
        )
        self.assertEqual(result["status"], "blocked")
        codes = {c["code"] for c in result["checks"] if c["severity"] == "error"}
        self.assertIn("MOLD_HEAD_THICKNESS_BELOW_REQUIRED", codes)
        self.assertTrue(any(c["code"] == "CLAY_MATERIAL_READY" for c in result["checks"]))
        self.assertFalse(any(c["code"].startswith("CLAY_") and c["severity"] == "error"
                             for c in result["checks"]))

    def test_missing_independent_drawing_only_blocks_its_order(self) -> None:
        missing = evaluate_order(self.pkg, "ORD-MISSING", base_dir=self.base_dir)
        self.assertEqual(missing["status"], "blocked")
        self.assertIn("ORIGINAL_NOT_RECEIVED",
                      {c["code"] for c in missing["checks"] if c["severity"] == "error"})

        normal = evaluate_order(self.pkg, "ORD-NORMAL", base_dir=self.base_dir)
        self.assertEqual(normal["status"], "ready")
        a = evaluate_order(self.pkg, "ORD-A", base_dir=self.base_dir)
        self.assertEqual(a["status"], "ready")
        b = evaluate_order(self.pkg, "ORD-B", base_dir=self.base_dir)
        self.assertEqual(b["status"], "ready")

    def test_modular_inset_revises_only_pattern_block_and_keeps_slot_free(self) -> None:
        session = run_session_plan(self.pkg, "modular_inset", base_dir=self.base_dir)
        result = session["chosen_result"]
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["rework"]["changed_block_ids"], ["BLK-A-PATTERN"])
        self.assertIn("A-INSERT-FRAME", result["rework"]["reusable_block_ids"])
        self.assertIn("A-BASE-BODY", result["rework"]["reusable_block_ids"])
        self.assertEqual(result["rework"]["incremental_clay_mm3"], 1600.0)
        self.assertIsNone(session["whole_slot_after"]["used_by"])

        with tempfile.TemporaryDirectory() as tmp:
            paths = write_artifact(result, tmp, "a-inset")
            html = paths["html"].read_text(encoding="utf-8")
            self.assertIn("回字纹", html)
            self.assertTrue(paths["svg"].read_text(encoding="utf-8").startswith("<svg"))

    def test_stacked_whole_uses_only_slot_and_delivers_b(self) -> None:
        session = run_session_plan(self.pkg, "stacked_whole", base_dir=self.base_dir)
        b = session["chosen_result"]
        a = session["revision_result"]
        self.assertEqual(b["status"], "ready")
        self.assertEqual(session["whole_slot_after"]["used_by"], "ORD-B")
        self.assertEqual(b["slot"]["reserved_for"], "ORD-B")
        self.assertEqual(a["rework"]["changed_block_ids"], ["BLK-A-PATTERN"])
        self.assertIn("A-BASE-BODY", a["rework"]["reusable_block_ids"])
        self.assertIn("A-INSERT-FRAME", a["rework"]["reusable_block_ids"])

        with tempfile.TemporaryDirectory() as tmp:
            paths = write_artifact(b, tmp, "b-whole")
            html = paths["html"].read_text(encoding="utf-8")
            self.assertIn("ORD-B", html)
            self.assertIn("SLOT-WHOLE-01", html)
            self.assertIn("锁定外缘", html)

    def test_intake_sample_and_invalid_tool(self) -> None:
        payload = load_json(ROOT / "examples" / "new-customer.json")
        receipt = validate_intake(payload)
        self.assertTrue(receipt["accepted"], json.dumps(receipt["checks"], ensure_ascii=False, indent=2))
        self.assertEqual(receipt["material_usage_mm3"], 42400.0)

        bad = copy.deepcopy(payload)
        bad["intake_id"] = "NEW-CUST-BAD-HEAD"
        bad["tool"]["rated_blank_thickness_mm"] = 8
        bad_receipt = validate_intake(bad)
        self.assertFalse(bad_receipt["accepted"])
        self.assertIn("INTAKE_TOOL_THICKNESS_INSUFFICIENT",
                      {c["code"] for c in bad_receipt["checks"] if c["severity"] == "error"})

    def test_local_intake_http_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            handler = make_handler(self.package_path, Path(tmp))
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                port = server.server_address[1]
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as response:
                    self.assertEqual(response.status, 200)
                    self.assertIn("新客户层位与工具办理入口", response.read().decode("utf-8"))

                payload = load_json(ROOT / "examples" / "new-customer.json")
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                request = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/intake",
                    data=data, headers={"Content-Type": "application/json"}, method="POST",
                )
                with urllib.request.urlopen(request, timeout=5) as response:
                    body = json.loads(response.read().decode("utf-8"))
                self.assertTrue(body["ok"])
                self.assertTrue(body["receipt"]["accepted"])
                self.assertIsNotNone(body["artifact_url"])
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
