"""公益店侧：独立掌握宴席种类、可交餐位与已领取簿。

铁律：
- 接到转换凭据（ConversionWindow 签发的 NewVoucher 或换发子券）才上餐；
- 每份交餐写一条 ClaimRecord 进已领取簿，按 lot_id 去重，旧份/子券不得重复交；
- 餐位按宴席扣减，已发餐位在后续订单中不得重复使用，库存绝不为负；
- 用途校验严格跟随 PortionLot.scope（受限捐赠的真实餐量用途）。
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict
from typing import Any

from .model import (
    AlreadyClaimedError,
    Banquet,
    ClaimRecord,
    CredentialError,
    DeviceCapacityError,
    Disposition,
    NewVoucher,
    PendingRecord,
    ReissueRecord,
    SeatShortageError,
    VoucherError,
    now_iso,
)


class SplitDevice:
    """有拆分能力的柜台/设备。capacity 为该班次允许的换发（拆券）作业单数。"""

    def __init__(self, device_id: str, name: str = "", reissue_capacity: int = 1):
        self.device_id = device_id
        self.name = name or device_id
        self.reissue_capacity = max(0, int(reissue_capacity))
        self.jobs_used = 0

    def can_reissue(self) -> bool:
        return self.jobs_used < self.reissue_capacity

    def remaining_jobs(self) -> int:
        return self.reissue_capacity - self.jobs_used

    def consume_job(self) -> None:
        if not self.can_reissue():
            raise DeviceCapacityError(
                f"可拆券设备 {self.device_id} 本班次换发额度 "
                f"{self.reissue_capacity} 单已用尽（已用 {self.jobs_used}）")
        self.jobs_used += 1

    def to_dict(self) -> dict[str, Any]:
        return {"device_id": self.device_id, "name": self.name,
                "reissue_capacity": self.reissue_capacity,
                "jobs_used": self.jobs_used,
                "remaining_jobs": self.remaining_jobs()}


class CharityShop:
    def __init__(self, shop_id: str = "GY-SHOP-01", name: str = "社区公益店",
                 clock: str | None = None, ledger_path: str | os.PathLike[str] | None = None):
        self.shop_id = shop_id
        self.name = name
        self.clock = clock
        self.ledger_path = str(ledger_path) if ledger_path else None

        # 独立掌握的三类台账
        self.banquets: dict[str, Banquet] = {}
        self.seats_remaining: dict[str, int] = {}
        self.claims: list[ClaimRecord] = []          # 已领取簿（append-only 语义）
        self.pending: list[PendingRecord] = []        # 待补簿
        self.reissues: list[ReissueRecord] = []       # 换发记录
        self.devices: dict[str, SplitDevice] = {}

        # 凭据登记（转换窗口签发后送交店里核验）
        self.credentials: dict[str, NewVoucher] = {}
        self._claimed_lot_ids: set[str] = set()
        self._claim_seq = 0
        self._pending_seq = 0
        self._reissue_seq = 0

    def _now(self) -> str:
        return self.clock or now_iso()

    # ----------------------------------------------------------- 宴席/餐位
    def register_banquet(self, code: str, name: str, seats: int,
                         custom: bool = True) -> Banquet:
        if seats < 0:
            raise ValueError(f"宴席 {code} 餐位不能为负")
        banquet = Banquet(code=code, name=name, seats_total=int(seats), custom=custom)
        self.banquets[code] = banquet
        # 同一宴席重复登记视为盘点调整：以新的剩余餐位初始化（仅未营业时）。
        self.seats_remaining.setdefault(code, int(seats))
        return banquet

    def register_banquet_dict(self, d: dict[str, Any]) -> Banquet:
        return self.register_banquet(
            code=str(d["code"]), name=str(d.get("name", d["code"])),
            seats=int(d.get("seats", d.get("seats_total", 0))),
            custom=bool(d.get("custom", True)))

    def add_seats(self, banquet_code: str, count: int) -> int:
        """班次中追加可交餐位（盘点/加台）。"""
        if banquet_code not in self.banquets:
            raise KeyError(f"店里未掌握宴席：{banquet_code}")
        if count < 0:
            raise ValueError("追加餐位不能为负")
        self.seats_remaining[banquet_code] += int(count)
        return self.seats_remaining[banquet_code]

    def remaining_seats(self, banquet_code: str) -> int:
        if banquet_code not in self.banquets:
            raise KeyError(f"店里未掌握宴席：{banquet_code}")
        return self.seats_remaining[banquet_code]

    def banquet_names(self) -> dict[str, str]:
        return {code: b.name for code, b in self.banquets.items()}

    # ------------------------------------------------------------- 设备
    def register_device(self, device: SplitDevice) -> SplitDevice:
        self.devices[device.device_id] = device
        return device

    def register_device_dict(self, d: dict[str, Any]) -> SplitDevice:
        return self.register_device(SplitDevice(
            device_id=str(d["device_id"]),
            name=str(d.get("name", "")),
            reissue_capacity=int(d.get("reissue_capacity", d.get("capacity", 1))),
        ))

    # ----------------------------------------------------------- 凭据接收
    def register_credential(self, credential: NewVoucher) -> NewVoucher:
        """接到转换凭据才上餐：先登记凭据，之后所有兑付都经店里核验。"""
        if credential.new_no in self.credentials:
            raise CredentialError(f"凭据 {credential.new_no} 已在店登记")
        self.credentials[credential.new_no] = credential
        return credential

    def get_credential(self, credential_no: str) -> NewVoucher:
        if credential_no not in self.credentials:
            raise KeyError(f"公益店未接到转换凭据：{credential_no}")
        return self.credentials[credential_no]

    def verify_credential(self, credential_no: str) -> dict[str, Any]:
        """店员验用途、查来源编号（返回 clerk 视图）。"""
        cred = self.get_credential(credential_no)
        return cred.clerk_view(banquet_names=self.banquet_names())

    # ------------------------------------------------------------- 台账编号
    def _next_claim_id(self) -> str:
        self._claim_seq += 1
        return f"CLM-{self._claim_seq:05d}"

    def _next_pending_id(self) -> str:
        self._pending_seq += 1
        return f"PEND-{self._pending_seq:04d}"

    def _next_reissue_id(self) -> str:
        self._reissue_seq += 1
        return f"RIS-{self._reissue_seq:04d}"

    def record_pending(self, order_id: str, banquet_code: str, requested: int,
                       credential_no: str, reason: str, reason_text: str,
                       detail: dict[str, Any] | None = None) -> PendingRecord:
        rec = PendingRecord(
            pending_id=self._next_pending_id(), at=self._now(),
            order_id=order_id, banquet_code=banquet_code, requested=requested,
            credential_no=credential_no, reason=reason, reason_text=reason_text,
            detail=detail or {})
        self.pending.append(rec)
        return rec

    # ------------------------------------------------------------- 交餐内核
    def _consume_seats(self, banquet_code: str, count: int) -> None:
        if banquet_code not in self.banquets:
            raise VoucherError(f"自定义宴席未在公益店登记：{banquet_code}")
        free = self.seats_remaining[banquet_code]
        if free < count:
            raise SeatShortageError(
                f"宴席 {self.banquets[banquet_code].name}({banquet_code}) "
                f"剩余可交餐位 {free}，本次需要 {count}")
        self.seats_remaining[banquet_code] = free - count

    def _write_claim(self, cred: NewVoucher, lot, banquet_code: str,
                     order_id: str, route: str, device_id: str = "") -> ClaimRecord:
        if lot.lot_id in self._claimed_lot_ids or lot.consumed:
            raise AlreadyClaimedError(
                f"分份 {lot.lot_id}（来源旧号 {lot.source_old_no}）已领取，不得重复交餐")
        banquet_name = self.banquets[banquet_code].name
        claim = ClaimRecord(
            claim_id=self._next_claim_id(), at=self._now(), shop_id=self.shop_id,
            banquet_code=banquet_code, banquet_name=banquet_name,
            order_id=order_id, credential_no=cred.new_no, lot_id=lot.lot_id,
            source_old_no=lot.source_old_no, donation_id=lot.donation_id,
            scope=lot.scope, route=route, device_id=device_id)
        self.claims.append(claim)
        self._claimed_lot_ids.add(lot.lot_id)
        lot.consumed = True
        return claim

    def _finish_credential_if_all_consumed(self, cred: NewVoucher) -> None:
        if cred.state == "issued" and all(lot.consumed for lot in cred.lots):
            cred.state = "consumed"

    # ------------------------------------------------- 路线二：签整券交餐
    def settle_whole(self, credential_no: str, banquet_code: str, order_id: str,
                     route: str = "whole",
                     device_id: str = "WHOLE-READER") -> list[ClaimRecord]:
        """旧式整刷机：把整张凭据的全部份一次性签在同一宴席交餐。

        要求：凭据为 issued 整券（未换发/未兑付）；每一份的真实用途都允许该宴席；
        该宴席餐位足够。任一不满足则整单不能按整券交。
        """
        cred = self.get_credential(credential_no)
        if cred.state == "reissued":
            raise CredentialError(
                f"凭据 {cred.new_no} 已换发为分份券 {cred.reissue_children}，"
                "整张母券不再受理，请使用换发券")
        if cred.state == "consumed":
            raise AlreadyClaimedError(f"凭据 {cred.new_no} 已全部兑付")
        if banquet_code not in self.banquets:
            raise VoucherError(f"公益店未掌握宴席：{banquet_code}")

        lots = cred.active_lots()
        if not lots:
            raise CredentialError(f"凭据 {cred.new_no} 没有可兑分份")
        incompatible = [lot for lot in lots if not lot.allows(banquet_code)]
        if incompatible:
            bad = ", ".join(f"{lot.lot_id}(用途={lot.scope})" for lot in incompatible)
            raise VoucherError(
                f"整券 {cred.new_no} 含不能用于 {banquet_code} 的分份：{bad}；"
                "整单不符合，需拆分/换发或待补")
        self._consume_seats(banquet_code, len(lots))
        claims: list[ClaimRecord] = []
        try:
            for lot in lots:
                claims.append(self._write_claim(
                    cred, lot, banquet_code, order_id, route=route, device_id=device_id))
        except Exception:
            # 写账中途异常应回滚已扣餐位（正常流程不会发生，保险）。
            self.seats_remaining[banquet_code] += len(lots) - len(claims)
            raise
        cred.state = "consumed"
        if self.ledger_path:
            self.save_ledger(self.ledger_path)
        return claims

    # --------------------------------------------- 路线一：分份独立交餐
    def settle_lot(self, credential_no: str, lot_id: str, banquet_code: str,
                   order_id: str, route: str = "split",
                   device_id: str = "SPLIT-COUNTER") -> ClaimRecord:
        """在有拆分能力的柜台，把某一个分份（或一张单份换发券）交到指定宴席。"""
        cred = self.get_credential(credential_no)
        if cred.state == "consumed":
            raise AlreadyClaimedError(f"凭据 {cred.new_no} 已兑付")
        lot = next((lt for lt in cred.lots if lt.lot_id == lot_id), None)
        if lot is None:
            raise CredentialError(f"凭据 {cred.new_no} 无分份 {lot_id}")
        if lot.consumed or lot.lot_id in self._claimed_lot_ids:
            raise AlreadyClaimedError(f"分份 {lot_id} 已交餐，旧号/分份不可重复使用")
        if not lot.allows(banquet_code):
            raise VoucherError(
                f"分份 {lot_id} 的真实捐赠用途为 {lot.scope}，"
                f"不能用于宴席 {banquet_code}（受限用途跟随真实餐量）")
        self._consume_seats(banquet_code, 1)
        claim = self._write_claim(cred, lot, banquet_code, order_id,
                                  route=route, device_id=device_id)
        self._finish_credential_if_all_consumed(cred)
        if self.ledger_path:
            self.save_ledger(self.ledger_path)
        return claim

    def settle_order_lots(self, credential_no: str, banquet_code: str, portions: int,
                          order_id: str, route: str = "split",
                          device_id: str = "SPLIT-COUNTER") -> list[ClaimRecord]:
        """一张桌单要在同一宴席交 portions 份：从凭据中选取相容且未用的分份。

        桌单按整单原子处理：相容份数或餐位不足时抛错（由编排层登记待补），
        不做部分扣减，避免“整单待补”却已发部分餐的歧义。
        """
        cred = self.get_credential(credential_no)
        if cred.state == "reissued":
            raise CredentialError(
                f"母券 {cred.new_no} 已换发，请直接使用子券 {cred.reissue_children}")
        candidates = [lot for lot in cred.active_lots() if lot.allows(banquet_code)]
        if len(candidates) < portions:
            raise VoucherError(
                f"订单 {order_id} 需要 {banquet_code} {portions} 份，"
                f"凭据 {cred.new_no} 仅 {len(candidates)} 个相容分份")
        if self.remaining_seats(banquet_code) < portions:
            raise SeatShortageError(
                f"宴席 {banquet_code} 餐位不足：需要 {portions}，"
                f"剩余 {self.remaining_seats(banquet_code)}")
        chosen = candidates[:portions]
        self._consume_seats(banquet_code, portions)
        claims: list[ClaimRecord] = []
        try:
            for lot in chosen:
                claims.append(self._write_claim(
                    cred, lot, banquet_code, order_id, route=route, device_id=device_id))
        except Exception:
            self.seats_remaining[banquet_code] += len(chosen) - len(claims)
            raise
        self._finish_credential_if_all_consumed(cred)
        if self.ledger_path:
            self.save_ledger(self.ledger_path)
        return claims

    # ------------------------------------------------------------- 换发出券
    def reissue_split(self, parent_no: str, device_id: str,
                      at: str | None = None) -> list[NewVoucher]:
        """经唯一的可拆券设备把整张母券重新出券为每份一张的单份券。

        换发后母券状态置 reissued，所有兑付只能走子券；母券与子券共享同一批
        PortionLot（lot_id 不变），已领取簿按 lot_id 去重，杜绝重复交餐。
        """
        parent = self.get_credential(parent_no)
        if parent.state != "issued":
            raise CredentialError(
                f"母券 {parent_no} 当前状态 {parent.state}，不能再换发")
        if any(lot.consumed for lot in parent.lots):
            raise CredentialError(f"母券 {parent_no} 已有分份交餐，不能整券换发")
        device = self.devices.get(device_id)
        if device is None:
            raise KeyError(f"店里没有可拆券设备：{device_id}")
        device.consume_job()  # 额度不足抛 DeviceCapacityError

        ts = at or self._now()
        children: list[NewVoucher] = []
        child_nos: list[str] = []
        for lot in parent.lots:
            child_no = f"{parent.new_no}-S{lot.seq}"
            child = NewVoucher(
                new_no=child_no, holder_id=parent.holder_id, lots=[lot],
                conversion_id=parent.conversion_id, issued_at=ts,
                kind="split_child", parent_no=parent.new_no, state="issued",
                note=f"由 {parent.new_no} 经 {device.device_id} 换发")
            self.credentials[child_no] = child
            children.append(child)
            child_nos.append(child_no)
        parent.state = "reissued"
        parent.reissue_children = child_nos
        self.reissues.append(ReissueRecord(
            reissue_id=self._next_reissue_id(), at=ts, device_id=device.device_id,
            parent_no=parent.new_no, child_nos=child_nos,
            source_old_nos=[lot.source_old_no for lot in parent.lots],
            jobs_used_after=device.jobs_used))
        if self.ledger_path:
            self.save_ledger(self.ledger_path)
        return children

    # ------------------------------------------------------------- 报告/持久化
    def claimed_summary(self) -> dict[str, int]:
        summary: dict[str, int] = {}
        for c in self.claims:
            summary[c.banquet_code] = summary.get(c.banquet_code, 0) + 1
        return summary

    def save_ledger(self, path: str | os.PathLike[str] | None = None) -> str:
        path = str(path or self.ledger_path)
        if not path:
            raise ValueError("未指定已领取簿路径")
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        payload = {
            "shop_id": self.shop_id, "name": self.name, "clock": self.clock,
            "banquets": [b.to_dict() for b in self.banquets.values()],
            "seats_remaining": dict(self.seats_remaining),
            "devices": [d.to_dict() for d in self.devices.values()],
            "credentials": [c.to_dict() for c in self.credentials.values()],
            "claims": [c.to_dict() for c in self.claims],
            "pending": [p.to_dict() for p in self.pending],
            "reissues": [r.to_dict() for r in self.reissues],
            "claimed_lot_ids": sorted(self._claimed_lot_ids),
            "seq": {"claim": self._claim_seq, "pending": self._pending_seq,
                    "reissue": self._reissue_seq},
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        return path

    def ledger_report(self) -> dict[str, Any]:
        return {
            "shop_id": self.shop_id,
            "宴席与餐位": [
                {"code": code, "名称": b.name, "总餐位": b.seats_total,
                 "剩余餐位": self.seats_remaining[code],
                 "已交份数": self.claimed_summary().get(code, 0)}
                for code, b in self.banquets.items()
            ],
            "已领取簿条数": len(self.claims),
            "已交餐汇总": self.claimed_summary(),
            "待补条数": len(self.pending),
            "换发次数": len(self.reissues),
            "设备": [d.to_dict() for d in self.devices.values()],
        }
