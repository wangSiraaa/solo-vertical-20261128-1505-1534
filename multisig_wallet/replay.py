"""独立复演与追查：只凭公开记录重建事实，不引用任何工作站内存。

* 成员侧：从创始资金 + 落链收据/提款事件，逐步复演每个高度的余额；
* 确认链：逐条重算 prev_hash 与 HMAC 标签，定位被替换的同意；
* 供应方侧：从发票、贷项与真实提款事件复算到款；
* 最终裁决：列出批号实际落链的操作、被退回的补单与执行后余额。
"""

from __future__ import annotations

from typing import Any

from .canonical import digest, short
from .ledger import Ledger
from .models import ops_from_tuples
from .policy import PolicyBook
from .signing import KeyStore, seal_message
from .supplier import SupplierPortal

GENESIS_PREV = "0" * 64


def replay_member_balances(
    funds: dict[str, int], ledger_log: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """成员视角：从创始资金与事件日志逐步复演余额。"""
    sim = Ledger(funds=dict(funds))
    timeline = [
        {
            "height": 0,
            "event": "genesis",
            "balances": dict(sorted(sim.balances.items())),
            "state_hash": sim.state_hash(),
        }
    ]
    for ev in ledger_log:
        while sim.height < ev["height"]:
            sim.tick()
        if ev["event"] == "execute":
            for tup in ev["ops"]:
                op = ops_from_tuples([tup])[0]
                sim.apply_batch(
                    batch=f"replay-{ev['batch']}-{tup}",
                    ops=[op],
                    policy=ev["policy"],
                    source=ev["source"],
                )
        elif ev["event"] == "pull":
            sim.supplier_pull(
                ev["payee"], ev["currency"], ev["amount"], ev["ref"]
            )
        elif ev["event"] == "freeze":
            # 冻结只影响可动用余额，展示即可
            for currency, amount in ev["need"].items():
                sim.frozen[currency] = sim.frozen.get(currency, 0) + amount
        timeline.append(
            {
                "height": ev["height"],
                "event": ev["event"],
                "batch": ev.get("batch") or ev.get("ref"),
                "balances": dict(sorted(sim.balances.items())),
                "frozen": dict(sorted(sim.frozen.items())),
                "state_hash": sim.state_hash(),
            }
        )
    return timeline


def verify_confirmation_chain(
    confirmations: list[dict[str, Any]],
    book: PolicyBook,
    keys: KeyStore,
) -> dict[str, Any]:
    """对交接包内的确认记录做独立追查。"""
    prev = GENESIS_PREV
    rows = []
    for rec in confirmations:
        link_ok = rec["prev_hash"] == prev
        tag_ok = keys.verify(
            rec["member"],
            seal_message(rec["seal"], rec["policy"], book),
            rec["tag"],
        )
        rows.append(
            {
                "member": rec["member"],
                "height": rec["height"],
                "policy": rec["policy"],
                "chain_intact": link_ok,
                "tag_valid": tag_ok,
            }
        )
        prev = digest(rec)
    return {"all_intact": all(r["chain_intact"] and r["tag_valid"] for r in rows),
            "records": rows}


def final_verdict(
    ledgers: dict[str, Ledger],
    plans: dict[str, Any],
    bundles: dict[str, str],
) -> dict[str, Any]:
    """回答标题问题：同一份提案接力后，究竟执行了哪一组链上操作？"""
    verdict: dict[str, Any] = {"batches": {}}
    for name, ledger in ledgers.items():
        executed = [r.to_dict() for r in ledger.receipts.values()]
        verdict["batches"][name] = {
            "executed_receipts": executed,
            "returned_proposals": (
                plans.get(name).explain()["returned_proposals"]
                if plans.get(name) is not None
                else []
            ),
            "end_balances": dict(sorted(ledger.balances.items())),
            "end_allowances": {
                f"{p}|{c}": {
                    "cap": cap,
                    "drawn": ledger.drawn.get((p, c), 0),
                    "remaining": cap - ledger.drawn.get((p, c), 0),
                }
                for (p, c), cap in sorted(ledger.allowances.items())
            },
            "end_state_hash": ledger.state_hash(),
            "bundle_fingerprint": (
                short(bundles[name]) if name in bundles else None
            ),
        }
    return verdict


def supplier_receipt_replay(portal: SupplierPortal, currency: str) -> dict[str, Any]:
    """供应方视角：发票与真实提款的独立复算入口。"""
    return portal.reconciliation(currency)
