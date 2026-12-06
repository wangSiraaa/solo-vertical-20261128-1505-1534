"""转换窗口（教学链登记侧）。

职责：
1. 接收旧券、捐款批准范围、兑换确认记录；
2. 按“每两份旧餐量 -> 一张面值两份新券”的合约升级规则兑换；
3. 同一持有人可用不同捐助人的份量合券，但每份的受限用途快照跟随真实餐量；
4. 旧号用过不可重复换（used_old_nos + 转换登记簿持久化）；
5. 产出带完整来源链的 NewVoucher，并提供领券人视图 / 店员核验视图。
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from typing import Any

from .model import (
    ConfirmationError,
    DonationApproval,
    ExchangeConfirmation,
    NewVoucher,
    OldVoucher,
    OldVoucherUsedError,
    PortionLot,
    UnknownDonationError,
    now_iso,
)

UPGRADE_PAIR_SIZE = 2  # 每两份旧餐量组成一张新券


@dataclass
class ConversionRecord:
    """一次成功兑换的登记记录（转换登记簿）。"""

    conversion_id: str
    confirmation_id: str
    new_no: str
    holder_id: str
    old_nos: list[str]
    donation_ids: list[str]
    scopes: list[str]
    at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ConversionWindow:
    """转换窗口：登记捐款范围与旧券，处理兑换确认，签发新券。"""

    def __init__(self, shop_id: str = "CONVERSION-DESK",
                 new_no_prefix: str = "NV",
                 clock: str | None = None,
                 ledger_path: str | os.PathLike[str] | None = None):
        self.desk_id = shop_id
        self.new_no_prefix = new_no_prefix
        self.clock = clock  # 固定时钟（脚本/测试用）；None 时取当前时间
        self.ledger_path = str(ledger_path) if ledger_path else None

        self.donations: dict[str, DonationApproval] = {}
        self.old_vouchers: dict[str, OldVoucher] = {}
        self.used_old_nos: set[str] = set()
        self.confirmations: list[ExchangeConfirmation] = []
        self.conversions: list[ConversionRecord] = []
        self.new_vouchers: dict[str, NewVoucher] = {}
        self._seq = 0
        self._conversion_seq = 0

    # ------------------------------------------------------------------ 时钟
    def _now(self) -> str:
        return self.clock or now_iso()

    # ------------------------------------------------------------- 输入登记
    def register_donation(self, approval: DonationApproval) -> None:
        """登记/更新一笔捐款的批准范围（接受新的捐款编号与自定义宴席 code）。"""
        self.donations[approval.donation_id] = approval

    def register_donation_dict(self, d: dict[str, Any]) -> DonationApproval:
        approval = DonationApproval(
            donation_id=str(d["donation_id"]),
            name=str(d.get("name", "")),
            scope=str(d.get("scope", d.get("approval_scope", "ALL"))),
            note=str(d.get("note", "")),
        )
        self.register_donation(approval)
        return approval

    def register_old_voucher(self, voucher: OldVoucher) -> None:
        if voucher.old_no in self.old_vouchers:
            raise ConfirmationError(f"旧券号重复登记：{voucher.old_no}")
        self.old_vouchers[voucher.old_no] = voucher

    def register_old_voucher_dict(self, d: dict[str, Any]) -> OldVoucher:
        voucher = OldVoucher(
            old_no=str(d["old_no"]),
            holder_id=str(d["holder_id"]),
            donation_id=str(d["donation_id"]),
            meal_portions=int(d.get("meal_portions", 1)),
            note=str(d.get("note", "")),
        )
        self.register_old_voucher(voucher)
        return voucher

    def load_envelope(self, envelope: dict[str, Any]) -> "ConversionWindow":
        """从一个输入信封载入捐款范围与旧券（确认记录可随后 convert_envelope 处理）。"""
        for d in envelope.get("donations", []):
            self.register_donation_dict(d)
        for d in envelope.get("old_vouchers", []):
            self.register_old_voucher_dict(d)
        return self

    # ------------------------------------------------------------- 编号签发
    def _next_new_no(self) -> str:
        self._seq += 1
        return f"{self.new_no_prefix}-{self._seq:04d}"

    def _next_conversion_id(self) -> str:
        self._conversion_seq += 1
        return f"CV-{self._conversion_seq:04d}"

    # ------------------------------------------------------------- 核心兑换
    def convert(self, confirmation: ExchangeConfirmation) -> NewVoucher:
        """处理一条兑换确认记录，签发一张面值两份的新券。

        校验链：确认记录合法 -> 旧号存在 -> 旧号未用过 -> 同一持有人 ->
        两份旧餐量 -> 两笔捐款的批准范围均已收到。
        """
        if confirmation.confirmation_id in {c.confirmation_id for c in self.confirmations}:
            raise ConfirmationError(
                f"兑换确认记录 {confirmation.confirmation_id} 已处理过，不得重复兑换")

        old_nos = list(confirmation.old_nos)
        if len(old_nos) != UPGRADE_PAIR_SIZE:
            raise ConfirmationError(
                f"升级合约要求每 {UPGRADE_PAIR_SIZE} 份旧餐量换一张新券，"
                f"确认 {confirmation.confirmation_id} 给出 {len(old_nos)} 个旧号：{old_nos}")

        vouchers: list[OldVoucher] = []
        total_portions = 0
        for old_no in old_nos:
            voucher = self.old_vouchers.get(old_no)
            if voucher is None:
                raise ConfirmationError(f"旧券 {old_no} 不在转换窗口登记册中")
            if old_no in self.used_old_nos:
                raise OldVoucherUsedError(f"旧号 {old_no} 已用过，不可重复换")
            if voucher.holder_id != confirmation.holder_id:
                raise ConfirmationError(
                    f"旧券 {old_no} 属于持有人 {voucher.holder_id}，"
                    f"与确认持有人 {confirmation.holder_id} 不一致；"
                    "同一持有人只能合并自己名下不同捐助人的份量")
            if voucher.donation_id not in self.donations:
                raise UnknownDonationError(
                    f"旧券 {old_no} 引用捐款编号 {voucher.donation_id}，"
                    "但窗口未收到该笔捐款的批准范围")
            total_portions += voucher.meal_portions
            vouchers.append(voucher)

        if total_portions != UPGRADE_PAIR_SIZE:
            raise ConfirmationError(
                f"两份旧餐量才能组成一张新券；{old_nos} 合计 {total_portions} 份")

        # 全部校验通过 -> 生成带源分份。顺序跟随确认记录中的旧号顺序。
        conversion_id = self._next_conversion_id()
        new_no = self._next_new_no()
        lots: list[PortionLot] = []
        donation_ids: list[str] = []
        scopes: list[str] = []
        for seq, (old_no, voucher) in enumerate(zip(old_nos, vouchers), start=1):
            approval = self.donations[voucher.donation_id]
            lot = PortionLot(
                lot_id=f"{new_no}#P{seq}",
                seq=seq,
                source_old_no=old_no,
                donation_id=voucher.donation_id,
                scope=approval.scope,  # 用途快照：受限捐赠跟随真实餐量
            )
            lots.append(lot)
            donation_ids.append(voucher.donation_id)
            scopes.append(approval.scope)

        issued_at = confirmation.confirmed_at or self._now()
        new_voucher = NewVoucher(
            new_no=new_no,
            holder_id=confirmation.holder_id,
            lots=lots,
            conversion_id=conversion_id,
            issued_at=issued_at,
            note=confirmation.note,
        )

        # 落账：旧号标记已用，登记确认/转换/新券。
        for old_no in old_nos:
            self.used_old_nos.add(old_no)
        self.confirmations.append(confirmation)
        self.conversions.append(ConversionRecord(
            conversion_id=conversion_id,
            confirmation_id=confirmation.confirmation_id,
            new_no=new_no,
            holder_id=confirmation.holder_id,
            old_nos=list(old_nos),
            donation_ids=donation_ids,
            scopes=scopes,
            at=issued_at,
        ))
        self.new_vouchers[new_no] = new_voucher
        if self.ledger_path:
            self.save_ledger(self.ledger_path)
        return new_voucher

    # ------------------------------------------------------------- 批量配对
    def auto_pair_confirmations(self) -> list[ExchangeConfirmation]:
        """按持有人分组、按旧号排序，每两张配对生成确认记录。

        同一持有人可混用不同捐助人的份量；单数剩余旧券无法组成新券，保留原样。
        """
        by_holder: dict[str, list[OldVoucher]] = {}
        for voucher in self.old_vouchers.values():
            by_holder.setdefault(voucher.holder_id, []).append(voucher)

        confirmations: list[ExchangeConfirmation] = []
        seq = 0
        for holder_id in sorted(by_holder):
            group = sorted(by_holder[holder_id], key=lambda v: v.old_no)
            for i in range(0, len(group) - 1, UPGRADE_PAIR_SIZE):
                pair = group[i:i + UPGRADE_PAIR_SIZE]
                seq += 1
                confirmations.append(ExchangeConfirmation(
                    confirmation_id=f"AUTO-CF-{seq:04d}",
                    old_nos=tuple(v.old_no for v in pair),
                    holder_id=holder_id,
                    confirmed_at=self._now(),
                    note="自动配对（同持有人两份旧餐量）",
                ))
        return confirmations

    def convert_confirmations(self, confirmations: list[ExchangeConfirmation]
                             ) -> list[NewVoucher]:
        issued: list[NewVoucher] = []
        for conf in confirmations:
            issued.append(self.convert(conf))
        return issued

    def convert_envelope(self, envelope: dict[str, Any],
                         ) -> tuple[list[NewVoucher], list[Exception]]:
        """处理完整输入信封。

        若信封带 exchange_confirmations 则逐条处理（单条失败不影响其余？
        —— 不，兑换是强一致业务，默认遇错即抛；这里收集错误供批量体检使用）。
        若不带确认记录，则按持有人自动配对。
        返回 (成功签发的新券列表, 被拒绝的确认及其错误)。
        """
        self.load_envelope(envelope)
        raw_confs = envelope.get("exchange_confirmations")
        errors: list[Exception] = []
        issued: list[NewVoucher] = []
        if raw_confs:
            # 逐条处理：合法确认正常签发；非法确认（重复旧号/未知捐款等）收集为错误，
            # 便于批量体检，且已成功的兑换落账不受影响。
            for d in raw_confs:
                conf = ExchangeConfirmation.from_dict(d)
                try:
                    issued.append(self.convert(conf))
                except VoucherError as exc:
                    errors.append(exc)
        else:
            for conf in self.auto_pair_confirmations():
                try:
                    issued.append(self.convert(conf))
                except VoucherError as exc:
                    errors.append(exc)
        return issued, errors

    # ------------------------------------------------------------- 核验视图
    def get_voucher(self, new_no: str) -> NewVoucher:
        if new_no not in self.new_vouchers:
            raise KeyError(f"转换窗口无此新券：{new_no}")
        return self.new_vouchers[new_no]

    def clerk_trace(self, new_no: str,
                    banquet_names: dict[str, str] | None = None
                    ) -> dict[str, Any]:
        """店员验用途、查来源编号。"""
        nv = self.get_voucher(new_no)
        donation_names = {d.donation_id: d.name for d in self.donations.values()}
        trace = nv.clerk_view(banquet_names=banquet_names,
                              donation_names=donation_names)
        trace["转换记录"] = next(
            (asdict(c) for c in self.conversions if c.new_no == new_no), None)
        return trace

    def holder_receipt(self, new_no: str,
                       banquet_names: dict[str, str] | None = None) -> dict[str, Any]:
        """领券人凭条：不包含捐款编号/来源旧号等他人捐赠详情。"""
        return self.get_voucher(new_no).holder_view(banquet_names=banquet_names)

    def unused_old_vouchers(self) -> list[OldVoucher]:
        return [v for no, v in sorted(self.old_vouchers.items())
                if no not in self.used_old_nos]

    # ------------------------------------------------------------- 持久化
    def save_ledger(self, path: str | os.PathLike[str] | None = None) -> str:
        path = str(path or self.ledger_path)
        if not path:
            raise ValueError("未指定登记簿路径")
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        payload = {
            "desk_id": self.desk_id,
            "new_no_prefix": self.new_no_prefix,
            "seq": self._seq,
            "conversion_seq": self._conversion_seq,
            "donations": [asdict(d) for d in self.donations.values()],
            "old_vouchers": [v.to_dict() for v in self.old_vouchers.values()],
            "used_old_nos": sorted(self.used_old_nos),
            "confirmations": [asdict(c) for c in self.confirmations],
            "conversions": [c.to_dict() for c in self.conversions],
            "new_vouchers": [nv.to_dict() for nv in self.new_vouchers.values()],
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        return path

    @classmethod
    def load_ledger(cls, path: str | os.PathLike[str],
                    clock: str | None = None) -> "ConversionWindow":
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        win = cls(shop_id=payload.get("desk_id", "CONVERSION-DESK"),
                  new_no_prefix=payload.get("new_no_prefix", "NV"),
                  clock=clock, ledger_path=path)
        win._seq = int(payload.get("seq", 0))
        win._conversion_seq = int(payload.get("conversion_seq", 0))
        for d in payload.get("donations", []):
            win.register_donation(DonationApproval(**d))
        for d in payload.get("old_vouchers", []):
            win.register_old_voucher(OldVoucher(**d))
        win.used_old_nos = set(payload.get("used_old_nos", []))
        for d in payload.get("confirmations", []):
            win.confirmations.append(ExchangeConfirmation(
                confirmation_id=d["confirmation_id"],
                old_nos=tuple(d["old_nos"]),
                holder_id=d["holder_id"],
                confirmed_at=d.get("confirmed_at", ""),
                note=d.get("note", ""),
            ))
        for d in payload.get("conversions", []):
            win.conversions.append(ConversionRecord(**d))
        for d in payload.get("new_vouchers", []):
            lots = [PortionLot(**lot) for lot in d.pop("lots")]
            nv = NewVoucher(lots=lots, **d)
            win.new_vouchers[nv.new_no] = nv
        return win
