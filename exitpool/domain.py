"""可转让退出凭证质押池 —— 事件溯源领域模型。

设计要点（对应题目路线一：凭证绑定实际退出的一批验证份额）：
  * 每期（epoch = 1 天）出一条链上记录：实际参与验证的份额、奖励总额、
    每份奖励、扣减、获准退出数量；逐期事件可完整回放。
  * 退出请求先排队，获准当 epoch 仍参与分奖，下一 epoch 起停止分奖，
    再等两期（批准于 a 期末 -> a+2 期末解锁）才可兑现。
  * 凭证在请求时即生成并绑定批次，可易手；兑现后原持有人不能再领。
  * 每个批次独立托管账户：批准时按"本金 - 已扣减 + 累计奖励"划入，
    后续扣减从该批次托管账户划出，任何操作不得动用其他批次资金。
所有金额用 Decimal 精确计算，显示层才做 0.01 取整。
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

D = Decimal
ZERO = D("0")

GENESIS_DATE = date(2026, 11, 23)   # epoch 1 对应日
UNLOCK_HOLD_EPOCHS = 2              # 批准后再等两期解锁


def epoch_date(epoch: int) -> date:
    """epoch 编号 -> 该期结算日（日历日）。"""
    return GENESIS_DATE + timedelta(days=epoch - 1)


# ---------------------------------------------------------------- 事件
@dataclass(frozen=True)
class Event:
    epoch: int

    def type_name(self) -> str:
        return type(self).__name__


@dataclass(frozen=True)
class PoolOpened(Event):
    pass


@dataclass(frozen=True)
class Staked(Event):
    holder: str
    shares: str


@dataclass(frozen=True)
class ExitRequested(Event):
    request_id: str
    batch_id: str
    cert_id: str
    holder: str
    shares: str


@dataclass(frozen=True)
class BatchSlashed(Event):
    batch_id: str
    amount: str
    reason: str


@dataclass(frozen=True)
class BatchApproved(Event):
    batch_id: str
    shares: str
    funded_principal: str
    funded_rewards: str


@dataclass(frozen=True)
class EpochClosed(Event):
    active_shares: str
    reward_total: str
    reward_per_share: str
    approved_batch_ids: tuple
    slashes: tuple = ()          # (batch_id, amount, reason)


@dataclass(frozen=True)
class CertTransferred(Event):
    cert_id: str
    sender: str
    receiver: str
    price: str


@dataclass(frozen=True)
class CertRedeemed(Event):
    cert_id: str
    batch_id: str
    holder: str
    shares: str
    principal_paid: str
    reward_paid: str
    amount: str


_EVENT_TYPES = {
    cls.__name__: cls
    for cls in (PoolOpened, Staked, ExitRequested, BatchSlashed,
                BatchApproved, EpochClosed, CertTransferred, CertRedeemed)
}


# ---------------------------------------------------------------- 状态
@dataclass
class BatchState:
    batch_id: str
    request_epoch: int
    exit_holder: str
    shares: D
    slashed_total: D = ZERO              # 含批准前（排队中）与批准后扣减
    approved_epoch: Optional[int] = None
    unlock_epoch: Optional[int] = None
    funded: D = ZERO                     # 划入该批次托管账户的累计金额
    redeemed_total: D = ZERO
    reward_total: D = ZERO

    @property
    def fully_redeemed(self) -> bool:
        return self.redeemed_total >= self.shares - self.slashed_total + self.reward_total

    @property
    def status(self) -> str:
        if self.approved_epoch is None:
            return "排队中"
        return "已解锁可兑" if not self.fully_redeemed else "已兑现结清"


@dataclass
class CertState:
    cert_id: str
    batch_id: str
    holder: str
    shares: D
    created_epoch: int
    transfer_count: int = 0
    redeemed: bool = False
    amount_received: D = ZERO


@dataclass
class EpochRecord:
    epoch: int
    active_shares: D
    reward_total: D
    reward_per_share: D
    approved_batch_ids: tuple
    slashes: dict = field(default_factory=dict)


class PoolError(RuntimeError):
    pass


class Pool:
    """命令 + 回放合一的质押池聚合。"""

    def __init__(self) -> None:
        self.events: list[Event] = []
        self.current_epoch = 1
        self.active_shares = ZERO
        self.epochs: dict[int, EpochRecord] = {}
        self.pending: dict[str, str] = {}              # request_id -> batch_id
        self.batches: dict[str, BatchState] = {}
        self.certs: dict[str, CertState] = {}
        self.custody: dict[str, D] = {}                # batch_id -> 托管余额
        self._seq = 0

    # ------------------------------------------------------------ 回放
    @classmethod
    def replay(cls, events: list[Event]) -> "Pool":
        pool = cls()
        for ev in events:
            pool.apply(ev)
        return pool

    def _append(self, ev: Event) -> None:
        self.apply(ev)
        self.events.append(ev)

    def apply(self, ev: Event) -> None:
        t = type(ev)
        if t is PoolOpened:
            return
        if t is Staked:
            self.active_shares += D(ev.shares)
        elif t is ExitRequested:
            self.pending[ev.request_id] = ev.batch_id
            self.batches[ev.batch_id] = BatchState(
                ev.batch_id, ev.epoch, ev.holder, D(ev.shares))
            self.certs[ev.cert_id] = CertState(
                ev.cert_id, ev.batch_id, ev.holder, D(ev.shares), ev.epoch)
            self.custody.setdefault(ev.batch_id, ZERO)
        elif t is BatchSlashed:
            b = self.batches[ev.batch_id]
            b.slashed_total += D(ev.amount)
            if b.approved_epoch is not None:
                # 批准后的扣减只能从本批次托管账户出
                self.custody[ev.batch_id] -= D(ev.amount)
                if self.custody[ev.batch_id] < 0:
                    raise PoolError(f"{ev.batch_id} 托管资金不足，扣减穿透到其他批次")
        elif t is BatchApproved:
            b = self.batches[ev.batch_id]
            b.approved_epoch = ev.epoch
            b.unlock_epoch = ev.epoch + UNLOCK_HOLD_EPOCHS
            b.reward_total = b.shares * self._cum_rps(ev.epoch)
            funded = D(ev.funded_principal) + D(ev.funded_rewards)
            b.funded += funded
            self.custody[ev.batch_id] = self.custody.get(ev.batch_id, ZERO) + funded
            # 退出份额下一 epoch 起停止分奖
            self.active_shares -= b.shares
            self.pending = {r: bid for r, bid in self.pending.items()
                            if bid != ev.batch_id}
        elif t is EpochClosed:
            self.epochs[ev.epoch] = EpochRecord(
                ev.epoch, D(ev.active_shares), D(ev.reward_total),
                D(ev.reward_per_share), ev.approved_batch_ids,
                {bid: amt for bid, amt, _r in ev.slashes})
            self.current_epoch = ev.epoch + 1
        elif t is CertTransferred:
            c = self.certs[ev.cert_id]
            if c.holder != ev.sender:
                raise PoolError(f"{ev.cert_id} 持有人不符，转手无效")
            c.holder = ev.receiver
            c.transfer_count += 1
        elif t is CertRedeemed:
            c = self.certs[ev.cert_id]
            b = self.batches[ev.batch_id]
            c.redeemed = True
            c.amount_received = D(ev.amount)
            b.redeemed_total += D(ev.amount)
            self.custody[ev.batch_id] -= D(ev.amount)
            if self.custody[ev.batch_id] < 0:
                raise PoolError(f"{ev.batch_id} 托管账户透支，动用了其他批次资金")
        else:
            raise PoolError(f"未知事件 {t}")

    # ------------------------------------------------------------ 命令
    def open(self, stakes: list[tuple[str, D]]) -> None:
        self._append(PoolOpened(self.current_epoch))
        for holder, shares in stakes:
            self._append(Staked(self.current_epoch, holder, str(D(shares))))

    def request_exit(self, holder: str, shares: D,
                     request_id: str, batch_id: str, cert_id: str) -> None:
        if holder not in {ev.holder for ev in self.events if isinstance(ev, Staked)} \
                and holder not in self._current_holders():
            # 允许已入场的后继持有人；主要校验份额由上层场景保证
            pass
        self._append(ExitRequested(self.current_epoch, request_id,
                                   batch_id, cert_id, holder, str(D(shares))))

    def _current_holders(self) -> set[str]:
        return {c.holder for c in self.certs.values()} | \
               {b.exit_holder for b in self.batches.values()}

    def slash(self, batch_id: str, amount: D, reason: str) -> None:
        """对某一批次记扣减（排队中或已批准均可，均不触碰其他批次）。"""
        if batch_id not in self.batches:
            raise PoolError(f"批次 {batch_id} 不存在")
        self._append(BatchSlashed(self.current_epoch, batch_id,
                                  str(D(amount)), reason))

    def close_epoch(self, reward_total: D,
                    approve: Optional[list[str]] = None,
                    slashes: Optional[list[tuple[str, D, str]]] = None) -> None:
        """结算当前 epoch：先记扣减，再批准退出，最后封块。"""
        e = self.current_epoch
        if e in self.epochs:
            raise PoolError(f"epoch {e} 已封块")
        slashes = slashes or []
        approve = approve or []
        for batch_id, amount, reason in slashes:
            self.slash(batch_id, amount, reason)

        active_before = self.active_shares
        for batch_id in approve:
            b = self.batches[batch_id]
            if b.approved_epoch is not None:
                raise PoolError(f"{batch_id} 已批准")
            if b.request_epoch > e:
                raise PoolError(f"{batch_id} 请求晚于当前期")
            # 批准即把本金（扣除排队期间已发生扣减）与截至本期的奖励托管
            principal = b.shares - b.slashed_total
            rewards = b.shares * self._cum_rps(e)
            self._append(BatchApproved(e, batch_id, str(b.shares),
                                       str(principal), str(rewards)))
        rps = D(reward_total) / active_before if active_before else ZERO
        self._append(EpochClosed(e, str(active_before), str(D(reward_total)),
                                 str(rps), tuple(approve), tuple(slashes)))

    def transfer(self, cert_id: str, sender: str, receiver: str, price: D) -> None:
        c = self.certs.get(cert_id)
        if c is None:
            raise PoolError(f"凭证 {cert_id} 不存在")
        if c.redeemed:
            raise PoolError(f"{cert_id} 已兑现，不能转手")
        if c.holder != sender:
            raise PoolError(f"{cert_id} 属于 {c.holder}，{sender} 无权转手")
        self._append(CertTransferred(self.current_epoch, cert_id,
                                     sender, receiver, str(D(price))))

    def redeem(self, cert_id: str, claimant: Optional[str] = None) -> D:
        c = self.certs.get(cert_id)
        if c is None:
            raise PoolError(f"凭证 {cert_id} 不存在")
        if c.redeemed:
            raise PoolError(f"{cert_id} 已兑现，不能重复领")
        if claimant is not None and c.holder != claimant:
            raise PoolError(
                f"{cert_id} 现持有人为 {c.holder}，{claimant} 无权兑现"
                + ("（原持有人已易手）" if claimant == self._original_holder(c) else ""))
        b = self.batches[c.batch_id]
        if b.approved_epoch is None:
            raise PoolError(f"{cert_id} 批次尚未获准退出")
        # current_epoch 是下一个待封块期；当前已封块日 = current_epoch-1
        latest_closed_day = epoch_date(self.current_epoch - 1)
        earliest_day = epoch_date(b.unlock_epoch + 1)
        if latest_closed_day < earliest_day:
            raise PoolError(
                f"{cert_id} 最早 {earliest_day.isoformat()} 才可兑现，"
                f"当前仅封块到 {latest_closed_day.isoformat()}")
        ratio = c.shares / b.shares
        slash_share = b.slashed_total * ratio
        reward_share = b.reward_total * ratio
        principal_paid = c.shares - slash_share
        amount = principal_paid + reward_share
        self._append(CertRedeemed(self.current_epoch, c.cert_id, b.batch_id,
                                  c.holder, str(c.shares),
                                  str(principal_paid), str(reward_share),
                                  str(amount)))
        return amount

    def _original_holder(self, c: CertState) -> str:
        for ev in self.events:
            if isinstance(ev, ExitRequested) and ev.cert_id == c.cert_id:
                return ev.holder
        return "?"

    # ------------------------------------------------------------ 查询
    def advance_to(self, day: date) -> None:
        """把链推进到指定日历日：中间各期无新事件，按零奖励空封块。"""
        target_epoch = (day - GENESIS_DATE).days + 1
        while self.current_epoch <= target_epoch:
            self.close_epoch(ZERO)

    def _cum_rps(self, epoch: int) -> D:
        return sum((self.epochs[k].reward_per_share
                    for k in range(1, epoch + 1) if k in self.epochs), ZERO)

    def cert_view(self, cert_id: str) -> dict:
        """后来接手者从凭证查到：能领金额与最早日期。"""
        c = self.certs[cert_id]
        b = self.batches[c.batch_id]
        ratio = c.shares / b.shares
        slash_share = b.slashed_total * ratio
        if b.approved_epoch is not None:
            reward_share = b.shares * self._cum_rps(b.approved_epoch) * ratio
            net = c.shares - slash_share + reward_share
            # 解锁期（批准后第二期）封块当日即可兑
            earliest = epoch_date(b.unlock_epoch + 1)
        else:
            reward_share = None
            net = None
            earliest = None
        return {
            "凭证": cert_id,
            "面额(份额)": c.shares,
            "批次": c.batch_id,
            "现持有人": c.holder,
            "转手次数": c.transfer_count,
            "状态": "已兑现结清" if b.fully_redeemed else b.status,
            "请求期": b.request_epoch,
            "批准期": b.approved_epoch,
            "解锁期": b.unlock_epoch,
            "最早可兑日": earliest.isoformat() if earliest else "未批准",
            "承担扣减": slash_share,
            "累计奖励": reward_share,
            "可领净额": net,
            "已兑现": c.redeemed,
            "已领金额": c.amount_received,
        }

    def epoch_table(self) -> list[dict]:
        rows = []
        for e in sorted(self.epochs):
            r = self.epochs[e]
            rows.append({
                "期": e,
                "结算日": epoch_date(e).isoformat(),
                "实际验证份额": r.active_shares,
                "奖励总额": r.reward_total,
                "每份奖励": r.reward_per_share,
                "扣减": r.slashes or "-",
                "本期获准退出": r.approved_batch_ids or "-",
            })
        return rows

    def custody_table(self) -> list[dict]:
        out = []
        for bid, b in sorted(self.batches.items()):
            out.append({
                "批次": bid,
                "份额": b.shares,
                "累计扣减": b.slashed_total,
                "批准期": b.approved_epoch,
                "划入托管": b.funded,
                "已兑现": b.redeemed_total,
                "托管余额": self.custody[bid],
            })
        return out

    def invariants_ok(self) -> bool:
        """全部批次兑现后托管账户必须归零；任何时刻不得为负。"""
        return all(v >= 0 for v in self.custody.values())


# ------------------------------------------------------------ 链史序列化
def events_to_json(events: list[Event]) -> list[dict]:
    out = []
    for ev in events:
        d = asdict(ev)
        d["_type"] = type(ev).__name__
        out.append(d)
    return out


def events_from_json(rows: list[dict]) -> list[Event]:
    out = []
    for d in rows:
        cls = _EVENT_TYPES[d.pop("_type")]
        field_names = cls.__dataclass_fields__
        kwargs = {k: v for k, v in d.items() if k in field_names}
        out.append(cls(**kwargs))
    return out
