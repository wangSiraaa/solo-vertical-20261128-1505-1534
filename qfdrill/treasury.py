"""金库：把 QF 结算结果签给车队。两条路线，可任选其一。

账务口径（两路一致）：
    * 一个项目最终可用经费 B = 净捐 + 配捐。
    * 场租 C。车队只在“已签出经费 >= C”时才肯签入行程。
    * 金库签给车队的金额 = 该项目最终签出的经费。

--------------------------------------------------------------------------
路线 A —— 等到撤捐期结束再一次性足额签出（保守）
    * 只在 at >= cutoff 时结算；签出额 = B。
    * 不预支、不借款，绝无缺口。
    * 若某项目 B < C，该项目本年就租不起场，行程里少一场。

路线 B —— 撤捐期内早签不可撤订场款 + 有上限的周转准备金（进取）
    1) 早签（t < cutoff）：用**临时账本**（时点快照，不受将来撤销回溯污染）
       估算临时预算 P。仅当 P >= 订场款 D 时，才把该场点记为“已早签”，
       即向场地方下不可撤的订场承诺。——“早订只在有依据时兑现”。
    2) 结算（at >= cutoff）：按最终预算 B 兑现。
         gap = max(0, C − B)。
         * B >= C：本场自给，早签兑现，签出 B。
         * B <  C：需要准备金补足 gap。准备金上限 cap，
                   按 gap 由小到大（同 gap 按项目 id）依次兑现，
                   累计 gap <= cap 的场点兑现（签出 C），
                   超出 cap 的场点早订无法兑现——不可撤订场款 D 沉没为损失，
                   该场点不获放映（签出 B < C，车队不签入）。
    3) 准备金实际动用额 = 已兑现场点的 gap 之和，恒 <= cap。

所有金额为微单位整数，账目可逐笔复算。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .fleet import Venue
from .qf import Allocation, Budget, Ledger, compute_budgets
from .units import fmt


@dataclass
class TreasuryResult:
    rail: str
    signed: dict[str, int]              # project -> 已签出经费（交给车队）
    budgets: dict[str, Budget]          # 结算时的最终预算
    allocation: Allocation
    deposits: dict[str, int] = field(default_factory=dict)    # 早签的订场款
    honored: dict[str, bool] = field(default_factory=dict)    # 早订是否兑现
    gap: dict[str, int] = field(default_factory=dict)         # 覆盖的缺口（最终预算 < 场租）
    sunk: dict[str, int] = field(default_factory=dict)        # 未兑现而沉没的订场款
    reserve_drawn: int = 0
    reserve_cap: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def reserve_remaining(self) -> int:
        return self.reserve_cap - self.reserve_drawn

    def render(self) -> str:
        lines = [f"金库路线：{self.rail}", self.allocation.render(), "", "签出经费："]
        for p in sorted(self.budgets):
            b = self.budgets[p]
            tail = ""
            if p in self.deposits:
                if self.honored.get(p):
                    if self.gap.get(p):
                        tail = f"  早订兑现；缺口 {fmt(self.gap[p])} 由准备金补足"
                    else:
                        tail = "  早订兑现（自给）"
                else:
                    tail = (
                        f"  早订未兑现；缺口 {fmt(self.gap.get(p, 0))} 超准备金，"
                        f"订场款 {fmt(self.sunk.get(p, 0))} 沉没"
                    )
            lines.append(f"  {b.render()}  签出 {fmt(self.signed.get(p, 0))}{tail}")
        if self.reserve_cap:
            lines.append(
                f"  周转准备金：上限 {fmt(self.reserve_cap)}，"
                f"动用 {fmt(self.reserve_drawn)}，余 {fmt(self.reserve_remaining)}"
            )
        if self.deposits:
            dep = "，".join(f"{p}={fmt(a)}" for p, a in sorted(self.deposits.items()))
            lines.append(f"  早签不可撤订场款：{dep}")
        for n in self.notes:
            lines.append(f"  · {n}")
        return "\n".join(lines)


class Treasury:
    def __init__(self, pool: int, reserve_cap: int = 0):
        self.pool = pool
        self.reserve_cap = reserve_cap
        self.reserve_drawn = 0

    # ------------------------------------------------------------------
    # 路线 A：等撤捐期结束再足额签出
    # ------------------------------------------------------------------
    def settle_conservative(self, ledger: Ledger, at: int) -> TreasuryResult:
        if at < ledger.cutoff:
            raise ValueError("路线 A 必须等撤捐期结束（at >= cutoff）才能签出")
        budgets, alloc = compute_budgets(ledger, self.pool, as_of=at)
        signed = {p: b.total for p, b in budgets.items()}
        return TreasuryResult(
            rail="A·截止后足额签出",
            signed=signed,
            budgets=budgets,
            allocation=alloc,
            reserve_cap=0,
            notes=["未提前订场，不存在缺口。"],
        )

    # ------------------------------------------------------------------
    # 路线 B：撤捐期内早签 + 有限准备金
    # ------------------------------------------------------------------
    def sign_early_deposits(
        self,
        ledger: Ledger,
        venues: list[Venue],
        deposits: dict[str, int],
        at: int,
    ) -> tuple[dict[str, int], dict[str, Budget], list[str]]:
        """撤捐期内（at < cutoff）按临时账本判断能否早签订场款。

        返回 (已早签 {project: deposit}, 临时预算, 说明)。
        依据：临时预算 P >= 订场款 D。
        """
        if at >= ledger.cutoff:
            raise ValueError("早签应在撤捐期内（at < cutoff）")
        prov, _ = compute_budgets(ledger, self.pool, as_of=at)
        signed_dep: dict[str, int] = {}
        notes: list[str] = []
        for v in venues:
            need = deposits.get(v.project, 0)
            if need <= 0:
                continue
            b = prov.get(v.project)
            if b is not None and b.total >= need:
                signed_dep[v.project] = need
                notes.append(
                    f"{v.project} 临时预算 {fmt(b.total)} ≥ 订场款 {fmt(need)}，早签。"
                )
            else:
                got = fmt(b.total) if b else "0"
                notes.append(
                    f"{v.project} 临时预算 {got} < 订场款 {fmt(need)}，依据不足，不早签。"
                )
        return signed_dep, prov, notes

    def settle_bridge(
        self,
        ledger: Ledger,
        venues: list[Venue],
        deposits: dict[str, int],
        early_signed: dict[str, int],
        at: int,
    ) -> TreasuryResult:
        """撤捐期结束后，按最终账本兑现早订并结算缺口。"""
        if at < ledger.cutoff:
            raise ValueError("路线 B 结算须等撤捐期结束")
        budgets, alloc = compute_budgets(ledger, self.pool, as_of=at)
        self.reserve_drawn = 0

        # 1) 先算早签场点的缺口
        gap: dict[str, int] = {}
        for v in venues:
            if v.project in early_signed:
                b = budgets.get(v.project)
                total = b.total if b else 0
                gap[v.project] = max(0, v.cost - total)

        # 2) 按 gap 由小到大（同 gap 按项目 id）用准备金兑现
        honored: set[str] = set()
        for p in sorted(gap, key=lambda p: (gap[p], p)):
            need = gap[p]
            if self.reserve_drawn + need <= self.reserve_cap:
                self.reserve_drawn += need
                honored.add(p)

        # 3) 结算每个场点
        signed: dict[str, int] = {}
        honored_map: dict[str, bool] = {}
        sunk: dict[str, int] = {}
        covered_gap: dict[str, int] = {}
        notes: list[str] = []

        for v in venues:
            b = budgets.get(v.project)
            total = b.total if b else 0
            if v.project in early_signed:
                if v.project in honored:
                    signed[v.project] = max(total, v.cost)
                    honored_map[v.project] = True
                    if gap[v.project] > 0:
                        covered_gap[v.project] = gap[v.project]
                        notes.append(
                            f"{v.project} 最终预算 {fmt(total)} 不足场租 {fmt(v.cost)}，"
                            f"缺口 {fmt(gap[v.project])} 由准备金补足，早订兑现。"
                        )
                    else:
                        notes.append(
                            f"{v.project} 最终预算 {fmt(total)} ≥ 场租 {fmt(v.cost)}，早订自给兑现。"
                        )
                else:
                    signed[v.project] = total
                    honored_map[v.project] = False
                    sunk[v.project] = early_signed[v.project]
                    notes.append(
                        f"{v.project} 缺口 {fmt(gap[v.project])} 超过可用准备金 "
                        f"{fmt(self.reserve_cap - (self.reserve_drawn))}，"
                        f"早订无法兑现，订场款 {fmt(early_signed[v.project])} 沉没。"
                    )
            else:
                signed[v.project] = total

        return TreasuryResult(
            rail="B·撤捐期内早签订场 + 有限准备金",
            signed=signed,
            budgets=budgets,
            allocation=alloc,
            deposits=dict(early_signed),
            honored=honored_map,
            gap=covered_gap,
            sunk=sunk,
            reserve_drawn=self.reserve_drawn,
            reserve_cap=self.reserve_cap,
            notes=notes,
        )
