"""练习链簿（签发簿）：只追加的哈希链。

链上只允许出现匿名的“本期一次性标记”、料类、截止、站点/料盒/回条等业务字段，
绝不写入姓名或跨期统一识别号。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .util import (
    GENESIS_PREV_HASH,
    Home,
    WorkshopError,
    append_jsonl,
    hash_canonical,
    now_iso,
    read_json,
    read_jsonl,
    sign_body,
    verify_signature,
)


@dataclass
class ChainVerifyResult:
    ok: bool
    height: int
    head: str | None
    errors: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "height": self.height, "head": self.head, "errors": self.errors}


class Chain:
    """对 `chain/blocks.jsonl` 的追加与校验。"""

    def __init__(self, home: Home):
        self.home = home

    # ---- 密钥与签认 -------------------------------------------------
    def key_for(self, actor: str) -> str:
        path = self.home.key_file(actor)
        if not path.exists():
            raise WorkshopError("E_NO_KEY", f"缺少角色签认密钥：{path.name}（请先 init）")
        return path.read_text(encoding="utf-8").strip()

    def ensure_key(self, actor: str) -> str:
        from .util import new_key_hex

        path = self.home.key_file(actor)
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(new_key_hex() + "\n", encoding="utf-8")
        return path.read_text(encoding="utf-8").strip()

    # ---- 读写 -------------------------------------------------------
    def blocks(self) -> list[dict[str, Any]]:
        return read_jsonl(self.home.chain_blocks)

    def head(self) -> dict[str, Any] | None:
        blocks = self.blocks()
        return blocks[-1] if blocks else None

    def append(
        self,
        block_type: str,
        actor: str,
        payload: dict[str, Any],
        *,
        ts: str | None = None,
    ) -> dict[str, Any]:
        blocks = self.blocks()
        height = len(blocks) + 1
        prev_hash = blocks[-1]["hash"] if blocks else GENESIS_PREV_HASH
        body = {
            "height": height,
            "prev_hash": prev_hash,
            "ts": ts or now_iso(),
            "type": block_type,
            "actor": actor,
            "payload": payload,
        }
        block = dict(body)
        block["hash"] = hash_canonical(body)
        block["sig"] = sign_body(self.key_for(actor), body)
        append_jsonl(self.home.chain_blocks, block)
        return block

    # ---- 校验 -------------------------------------------------------
    def verify(self) -> ChainVerifyResult:
        errors: list[str] = []
        blocks = self.blocks()
        for i, block in enumerate(blocks):
            try:
                body = {k: block[k] for k in ("height", "prev_hash", "ts", "type", "actor", "payload")}
            except KeyError as exc:
                errors.append(f"第 {i + 1} 块缺字段 {exc}")
                continue
            if block.get("height") != i + 1:
                errors.append(f"高度不连续：区块 {block.get('height')} 位于第 {i + 1} 行")
            expected_prev = blocks[i - 1]["hash"] if i > 0 else GENESIS_PREV_HASH
            if block.get("prev_hash") != expected_prev:
                errors.append(f"高度 {block.get('height')} 的 prev_hash 断链")
            if hash_canonical(body) != block.get("hash"):
                errors.append(f"高度 {block.get('height')} 的区块哈希不符（内容被改动？）")
            key_path = self.home.key_file(block.get("actor", ""))
            if not key_path.exists():
                errors.append(f"高度 {block.get('height')} 的签认角色 {block.get('actor')} 无密钥")
            elif not verify_signature(key_path.read_text().strip(), body, block.get("sig", "")):
                errors.append(f"高度 {block.get('height')} 的本地签认无效")
        return ChainVerifyResult(
            ok=not errors,
            height=len(blocks),
            head=blocks[-1]["hash"] if blocks else None,
            errors=errors,
        )

    # ---- 状态折叠 ---------------------------------------------------
    def fold_markers(self, blocks: list[dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
        """把链上事件折叠成每个本期标记的生命周期状态。"""
        blocks = blocks if blocks is not None else self.blocks()
        markers: dict[str, dict[str, Any]] = {}

        def state(marker: str) -> dict[str, Any]:
            return markers.setdefault(
                marker,
                {
                    "marker": marker,
                    "period": None,
                    "material": None,
                    "material_name": None,
                    "deadline": None,
                    "bind_station": None,
                    "offline": False,
                    "cred_sig": None,
                    "issue_height": None,
                    "issue_ts": None,
                    "issue_block_hash": None,
                    "revoked": False,
                    "revoke_events": [],
                    "restore_events": [],
                    "redemptions": [],
                    "backorders": [],
                },
            )

        for b in blocks:
            btype = b.get("type")
            p = b.get("payload") or {}
            if btype == "GENESIS":
                continue
            if btype == "ISSUE":
                cred = p.get("credential") or {}
                marker = cred.get("marker")
                if not marker:
                    continue
                st = state(marker)
                st.update(
                    {
                        "period": cred.get("period"),
                        "material": cred.get("material"),
                        "material_name": cred.get("material_name"),
                        "deadline": cred.get("deadline"),
                        "bind_station": cred.get("bind_station"),
                        "offline": bool(cred.get("offline")),
                        "cred_sig": cred.get("sig"),
                        "issue_height": b["height"],
                        "issue_ts": b["ts"],
                        "issue_block_hash": b["hash"],
                    }
                )
            elif btype == "REVOKE":
                st = state(p["marker"])
                st["revoked"] = True
                st["revoke_events"].append(
                    {"height": b["height"], "ts": b["ts"], "reason": p.get("reason", "")}
                )
            elif btype == "RESTORE":
                st = state(p["marker"])
                st["revoked"] = False
                st["restore_events"].append(
                    {"height": b["height"], "ts": b["ts"], "reason": p.get("reason", "")}
                )
            elif btype == "REDEEM":
                st = state(p["marker"])
                st["redemptions"].append(
                    {
                        "height": b["height"],
                        "ts": b["ts"],
                        "station": p.get("station"),
                        "station_name": p.get("station_name"),
                        "receipt_no": p.get("receipt_no"),
                        "request_id": p.get("request_id"),
                        "box_id": p.get("box_id"),
                        "slot_id": p.get("slot_id"),
                        "material": p.get("material"),
                        "source": p.get("source", "online"),
                        "offline_event_id": p.get("offline_event_id"),
                        "print_sn": p.get("print_sn"),
                        "actor": b.get("actor"),
                    }
                )
            elif btype == "BACKORDER":
                st = state(p["marker"])
                st["backorders"].append(
                    {
                        "height": b["height"],
                        "ts": b["ts"],
                        "station": p.get("station"),
                        "backorder_no": p.get("backorder_no"),
                        "status": p.get("status", "WAIT_STOCK"),
                        "reason": p.get("reason", ""),
                    }
                )
        return markers


def marker_phase(st: dict[str, Any]) -> str:
    """给人看的标记阶段。交料记录永远保留，撤销不抹掉历史。"""
    redeemed = bool(st.get("redemptions"))
    if redeemed and st.get("revoked"):
        return "CONSUMED_THEN_REVOKED"  # 已交料，之后被撤销（交料记录保留）
    if redeemed:
        return "CONSUMED"  # 已兑销（交料一次）
    if st.get("revoked"):
        return "REVOKED"  # 已撤销且未交料
    if st.get("backorders"):
        return "BACKORDER_WAIT"  # 资格有效，欠料待补
    return "OPEN"  # 已签发，可兑
