"""零依赖 HTTP API（可选服务面）。

启动：python -m forced_exit serve --port 8000

主要端点：
  GET  /health
  GET  /scenarios
  POST /api/valuation   {"customer_id":"C1","custodian_id":"CUST-NEW","correction_ids":[]}
  POST /api/run         {"scenario_id":"switch_c1_compare"}
  POST /api/review/price  {"instrument":"SYN-Z","net_unit":7,"reviewer":"复核甲"}
  POST /api/review/pledge {"leg_id":"C1-X","pledgee":"...","reviewer":"复核乙"}

托管实到账的有状态录入见 forced_exit.custody.CustodyDesk.post_arrival，
规范场景 c2_pair_recovery 演示“补录缺边回执后推进”的完整闭环。
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .engine import load_workspace, run_scenario
from .review import ReviewDesk

ROOT = Path(__file__).resolve().parent.parent
API_REVIEW_PATH = ROOT / "runtime" / "api_review_overrides.json"


def make_handler(ws):
    review_desk = ReviewDesk(API_REVIEW_PATH)
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        server_version = "forced-exit/1.0"

        def log_message(self, fmt: str, *args: Any) -> None:  # 静默常规访问日志
            return

        def _send(self, status: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", 0) or 0)
            if not length:
                return {}
            raw = self.rfile.read(length)
            try:
                return json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                return {}

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/health":
                self._send(200, {"ok": True, "service": "forced-exit"})
            elif self.path == "/scenarios":
                self._send(200, {"scenarios": [{"id": sid, "title": ws.get_scenario(sid).get("title", "")}
                                                 for sid in ws.scenario_ids()]})
            else:
                self._send(404, {"error": "not found", "routes": ["/health", "/scenarios", "/api/valuation", "/api/run",
                                                                   "/api/review/price", "/api/review/pledge"]})

        def do_POST(self) -> None:  # noqa: N802
            payload = self._read_json()
            try:
                if self.path == "/api/valuation":
                    from .engine import valuation_liquidation_request

                    req = valuation_liquidation_request(
                        customer_id=payload["customer_id"],
                        custodian_id=payload.get("custodian_id", "CUST-OLD"),
                        correction_ids=payload.get("correction_ids", []),
                        review=review_desk if payload.get("use_review", True) else None,
                        combo_overlay=payload.get("combo_overlay"),
                        ws=ws,
                    )
                    self._send(200, req.to_dict())
                elif self.path == "/api/run":
                    sid = payload["scenario_id"]
                    with lock:
                        obj = run_scenario(sid, ws=ws, review=review_desk)
                    self._send(200, obj.to_dict())
                elif self.path == "/api/review/price":
                    rec = review_desk.record_price(
                        instrument=payload["instrument"],
                        net_unit=float(payload["net_unit"]),
                        reviewer=payload.get("reviewer", "API复核员"),
                        note=payload.get("note", ""),
                    )
                    self._send(200, {"ok": True, "record": rec.to_dict()})
                elif self.path == "/api/review/pledge":
                    p = review_desk.record_pledge(
                        leg_id=payload["leg_id"],
                        pledgee=payload["pledgee"],
                        reviewer=payload.get("reviewer", "API复核员"),
                        since=payload.get("since", ""),
                        note=payload.get("note", ""),
                        releasable=bool(payload.get("releasable", False)),
                    )
                    self._send(200, {"ok": True, "record": p.to_dict()})
                else:
                    self._send(404, {"error": "not found"})
            except KeyError as exc:
                self._send(400, {"error": f"missing field {exc}"})
            except Exception as exc:  # noqa: BLE001
                self._send(500, {"error": str(exc), "type": type(exc).__name__})

    return Handler


def serve(host: str = "127.0.0.1", port: int = 8000, data_dir: str | Path | None = None) -> None:
    ws = load_workspace(data_dir)
    httpd = ThreadingHTTPServer((host, port), make_handler(ws))
    print(f"forced-exit API listening on http://{host}:{port}  (Ctrl+C 退出)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    serve()
