import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from exit_registry.cli import main  # noqa: E402
from exit_registry.scenarios import build_classroom_report  # noqa: E402


class CliAndReportTests(unittest.TestCase):
    def test_full_report_is_built(self) -> None:
        report = build_classroom_report()
        self.assertIn("queue_scenarios", report)
        self.assertIn("final_two_group_shared_spare_night", report)
        final = report["final_two_group_shared_spare_night"]
        self.assertEqual(
            final["committed_optimal_batch"]["selected_node_ids"],
            ["AST-A001", "AST-B002", "AST-C004"],
        )

    def test_demo_command_writes_handover_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rc = main(["demo", "--out", tmp])
            self.assertEqual(rc, 0)
            root = Path(tmp)
            for filename in (
                "classroom-report.json",
                "课堂退出登记簿报告.md",
                "退出明细.md",
                "最优回收单.md",
                "接班人交接单.md",
                "concurrency-trace.json",
            ):
                self.assertTrue((root / filename).is_file(), filename)


if __name__ == "__main__":
    unittest.main()
