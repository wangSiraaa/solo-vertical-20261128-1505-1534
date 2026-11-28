"""离线公共物品筹资演练——具体场景配置与运行编排。

场景：三个放映点共用同一个有限配捐池。

  S 南坡  片盘甲  坐标 22km  场租时限 N2  场租 14.5  订场款 3.0
  W 河西  片盘甲  坐标 35km  场租时限 N3  场租 9.2   订场款 2.0
  O 旧仓  片盘乙  坐标 10km  场租时限 N1  场租 3.5   订场款 2.0

其中 S 与 W **同时争夺片盘甲**（同夜不能连放两场）。

成员与捐助（净额按“成员×项目”合并）：
  S: a=4, b=3, c=2
  W: a=2, b=3, d=0.6+0.4（拆捐）
  O: b=2, c=1

时间线（撤捐期结束于 cutoff=10）：
  t=1  a,b,c 的捐助
  t=3  d 向 W 捐 0.6
  t=4  d 向 W 捐 0.4（末笔）
  t=5  金库（路线 B）可在此用临时账本判断是否早签订场款
  t=6  d 撤销对 W 的末笔 0.4（撤捐期内，合法）
  t=10 撤捐期结束，结算

金额内部为微单位整数（1 单位 = 1e6 micro）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .fleet import Itinerary, Venue, schedule
from .qf import Allocation, Budget, Ledger, compute_budgets
from .treasury import Treasury, TreasuryResult
from .units import UM, fmt

# ---- 时间线 ----
T_BASE = 1
T_D_SPLIT1 = 3
T_D_SPLIT2 = 4
T_EARLY = 5
T_REVOKE = 6
CUTOFF = 10

POOL = 10 * UM
RESERVE_CAP = 500_000          # 默认周转准备金上限 0.5
SPEED_KMH = 24


def build_venues() -> list[Venue]:
    return [
        Venue("S", "南坡", cost=14_500_000, deposit=3_000_000, reel="甲", loc=22, deadline_night=2),
        Venue("W", "河西", cost=9_200_000, deposit=2_000_000, reel="甲", loc=35, deadline_night=3),
        Venue("O", "旧仓", cost=3_500_000, deposit=2_000_000, reel="乙", loc=10, deadline_night=1),
    ]


def build_ledger(revoke: bool) -> Ledger:
    """按时间线记录捐助；``revoke=True`` 时在 t=6 撤销 d 对 W 的末笔。"""
    ledger = Ledger(cutoff=CUTOFF)

    ledger.now = T_BASE
    for member, project, whole in [
        ("a", "S", 4), ("b", "S", 3), ("c", "S", 2),
        ("a", "W", 2), ("b", "W", 3),
        ("b", "O", 2), ("c", "O", 1),
    ]:
        ledger.donate(member, project, whole * UM)

    ledger.now = T_D_SPLIT1
    ledger.donate("d", "W", 600_000)
    ledger.now = T_D_SPLIT2
    ledger.donate("d", "W", 400_000)

    if revoke:
        ledger.now = T_REVOKE
        ledger.revoke_last("d", "W")

    return ledger


def build_ledger_unsplit() -> Ledger:
    """对照账本：d 一次性捐 1.0（不拆捐），用于验证拆捐不变性。"""
    ledger = Ledger(cutoff=CUTOFF)
    ledger.now = T_BASE
    for member, project, whole in [
        ("a", "S", 4), ("b", "S", 3), ("c", "S", 2),
        ("a", "W", 2), ("b", "W", 3),
        ("b", "O", 2), ("c", "O", 1),
    ]:
        ledger.donate(member, project, whole * UM)
    ledger.now = T_D_SPLIT1
    ledger.donate("d", "W", 1 * UM)
    return ledger


# --------------------------------------------------------------------------
# 运行结果
# --------------------------------------------------------------------------

@dataclass
class Check:
    name: str
    passed: bool
    detail: str

    def render(self) -> str:
        mark = "✔" if self.passed else "✘"
        return f"  [{mark}] {self.name}：{self.detail}"


@dataclass
class RunResult:
    label: str
    revoked: bool
    rail: str
    venues: list[Venue]
    ledger: Ledger
    provisional: dict[str, Budget]     # t=T_EARLY 的临时预算
    final: dict[str, Budget]           # 截止时的最终预算
    allocation: Allocation             # 最终配捐分配
    treasury: TreasuryResult
    itinerary: Itinerary
    checks: list[Check] = field(default_factory=list)

    @property
    def signed(self) -> dict[str, int]:
        return self.treasury.signed


def run(
    *,
    revoked: bool,
    rail: str,
    reserve_cap: int = RESERVE_CAP,
    label: str = "",
) -> RunResult:
    """完整跑一遍：QF 结算 → 金库签出 → 车队排程，并附可复算断言。"""
    assert rail in ("A", "B")
    venues = build_venues()
    ledger = build_ledger(revoked)

    provisional, _ = compute_budgets(ledger, POOL, as_of=T_EARLY)
    final, allocation = compute_budgets(ledger, POOL, as_of=CUTOFF)

    treasury = Treasury(POOL, reserve_cap=reserve_cap)

    if rail == "A":
        tr = treasury.settle_conservative(ledger, at=CUTOFF)
    else:
        deposits = {v.project: v.deposit for v in venues}
        early_signed, _, _ = treasury.sign_early_deposits(
            ledger, venues, deposits, at=T_EARLY
        )
        tr = treasury.settle_bridge(
            ledger, venues, deposits, early_signed, at=CUTOFF
        )

    itinerary = schedule(tr.signed, venues)

    result = RunResult(
        label=label,
        revoked=revoked,
        rail=rail,
        venues=venues,
        ledger=ledger,
        provisional=provisional,
        final=final,
        allocation=allocation,
        treasury=tr,
        itinerary=itinerary,
    )
    result.checks = _checks(result)
    return result


# --------------------------------------------------------------------------
# 可复算断言
# --------------------------------------------------------------------------

def _checks(run: RunResult) -> list[Check]:
    checks: list[Check] = []

    # 1. 池子恰好分完（尾差处理）
    total_award = sum(run.allocation.awards.values())
    checks.append(
        Check(
            "配捐池守衡",
            total_award == POOL,
            f"Σ配捐={fmt(total_award)} == 池 {fmt(POOL)}",
        )
    )

    # 2. 拆捐不变性：d 的 0.6+0.4 与单笔 1.0 的最终预算一致（未撤捐时）
    if not run.revoked:
        alt, _ = compute_budgets(build_ledger_unsplit(), POOL, as_of=CUTOFF)
        same = all(alt[p].total == run.final[p].total for p in run.final)
        detail = "；".join(
            f"{p}:{fmt(run.final[p].total)}" for p in sorted(run.final)
        )
        checks.append(
            Check("拆捐不变性（净额合并）", same, f"拆捐与单笔结果一致：{detail}")
        )

    # 3. 车队只接收已签出经费
    for v in run.venues:
        signed = run.treasury.signed.get(v.project, 0)
        if v.project in run.itinerary.served:
            ok = signed >= v.cost
            checks.append(
                Check(
                    f"{v.project} 签出额度足场租",
                    ok,
                    f"签出 {fmt(signed)} ≥ 场租 {fmt(v.cost)}，可签入行程",
                )
            )
        else:
            ok = signed < v.cost
            reason = "经费不足或早订作废"
            checks.append(
                Check(
                    f"{v.project} 未签入因经费不足",
                    ok,
                    f"签出 {fmt(signed)} < 场租 {fmt(v.cost)}（{reason}）",
                )
            )

    # 4. 场租时限
    by_proj = {v.project: v for v in run.venues}
    for p in run.itinerary.served:
        v = by_proj[p]
        n = run.itinerary.night_of[p]
        checks.append(
            Check(
                f"{p} 不超场租时限",
                n <= v.deadline_night,
                f"排 N{n} ≤ 时限 N{v.deadline_night}",
            )
        )

    # 5. 片盘流转：同夜同片盘冲突必须为空
    checks.append(
        Check(
            "片盘流转（同夜不重片）",
            not run.itinerary.collisions,
            "无同夜同片盘冲突" if not run.itinerary.collisions
            else f"冲突 {run.itinerary.collisions}",
        )
    )

    # 6. 早订与缺口（路线 B）
    tr = run.treasury
    if run.rail == "B":
        checks.append(
            Check(
                "准备金上限",
                tr.reserve_drawn <= tr.reserve_cap,
                f"借出 {fmt(tr.reserve_drawn)} ≤ 上限 {fmt(tr.reserve_cap)}",
            )
        )
        # 早签订场款必须有临时预算作依据
        for p, dep in tr.deposits.items():
            b = run.provisional.get(p)
            ok = b is not None and b.total >= dep
            got = fmt(b.total) if b else "0"
            checks.append(
                Check(
                    f"{p} 早订有依据",
                    ok,
                    f"临时预算 {got} ≥ 订场款 {fmt(dep)}",
                )
            )
        # 早订未兑现时应确实经费不足以覆盖场租
        for p, ok_hon in tr.honored.items():
            if not ok_hon:
                v = by_proj[p]
                checks.append(
                    Check(
                        f"{p} 早订作废符合事实",
                        tr.signed.get(p, 0) < v.cost,
                        f"签出 {fmt(tr.signed.get(p, 0))} < 场租 {fmt(v.cost)}，无法兑现",
                    )
                )

    return checks


# --------------------------------------------------------------------------
# 几个即席对照（用于报告里的“如无依据/准备金不足”演示）
# --------------------------------------------------------------------------

def basis_counterfactual() -> str:
    """若把旧仓订场款抬到 4.0（高于其临时预算），早签应因依据不足被拒。"""
    venues = build_venues()
    ledger = build_ledger(False)
    treasury = Treasury(POOL)
    bumped = {v.project: v.deposit for v in venues}
    bumped["O"] = 4_000_000
    signed, prov, notes = treasury.sign_early_deposits(ledger, venues, bumped, at=T_EARLY)
    o_prov = prov.get("O")
    o_basis = fmt(o_prov.total) if o_prov else "0"
    signed_o = fmt(signed.get("O", 0))
    return (
        f"把旧仓 O 的订场款抬到 {fmt(4_000_000)}（> 其临时预算 {o_basis}）后，"
        f"早签结果 O={signed_o}（依据不足，不早签）。"
    )
