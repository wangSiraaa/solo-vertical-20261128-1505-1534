"""二次方配捐（QF）引擎。

规则（按题面）：
  1. 每个已登记成员对同一项目的多次捐助，先按“净捐总额”合并（拆捐不改变结果）。
  2. 对每个项目，取各成员净捐 c_i，计算需求量
         D = (Σ √c_i)^2 − Σ c_i
     即平方根求和、平方后扣除原捐。
  3. 有限配捐池按各项目 D 的比例分配；D 全为 0 时不分配。
  4. 尾差按“最大余数法”落到最小货币单位，余数相同按项目 id 字典序，完全可复算。

所有金额为微单位整数（1 货币单位 = 1_000_000 micro）。
√ 用整数平方根 isqrt 向下取整；单成员项目的 D 可能因取整落到 0 附近，
统一做 max(0, ·) 截断，并在文档中说明该取整口径。
"""

from __future__ import annotations

from dataclasses import dataclass
from math import isqrt

from .units import fmt


# --------------------------------------------------------------------------
# 捐助账本
# --------------------------------------------------------------------------

@dataclass
class Donation:
    seq: int          # 全局顺序号（决定“末笔”）
    time: int         # 记账时刻
    member: str
    project: str
    micro: int
    revoked_at: int | None = None   # 撤销时刻；None 表示仍有效

    @property
    def revoked(self) -> bool:
        return self.revoked_at is not None


class Ledger:
    """带截止时刻的捐助账本。

    - ``donate`` 在 ``now`` 时刻记账。
    - ``revoke_last`` 在 ``now`` 时刻撤销某成员对某项目的**末笔**（最近一笔未撤销捐助）；
      截止后再撤销会被拒绝。
    - ``netted`` 给出截至某时刻、未撤销捐助按 (成员, 项目) 的净额。
    """

    def __init__(self, cutoff: int):
        self.cutoff = cutoff
        self.now = 0
        self._seq = 0
        self._log: list[Donation] = []

    # ---- 写入 ----
    def donate(self, member: str, project: str, micro: int) -> Donation:
        if micro <= 0:
            raise ValueError("捐助额必须为正")
        self._seq += 1
        d = Donation(self._seq, self.now, member, project, micro)
        self._log.append(d)
        return d

    def revoke_last(self, member: str, project: str) -> Donation:
        if self.now > self.cutoff:
            raise ValueError("撤捐期已结束，不能撤销")
        for d in reversed(self._log):
            if d.member == member and d.project == project and not d.revoked:
                if d.time > self.cutoff:
                    raise ValueError("该笔已过截止，不能撤销")
                d.revoked_at = self.now
                return d
        raise ValueError(f"{member} 对 {project} 没有可撤销的捐助")

    # ---- 读取 ----
    def netted(self, as_of: int | None = None) -> dict[str, dict[str, int]]:
        """返回 {project: {member: net_micro}}，只看 as_of 时点有效的捐助。

        时点语义：一笔捐助在 ``time <= as_of`` 时计入，且其撤销在
        ``revoked_at <= as_of`` 时才生效。因此撤销前的临时快照不会
        被将来的撤销“回溯污染”。
        """
        limit = self.cutoff if as_of is None else as_of
        out: dict[str, dict[str, int]] = {}
        for d in self._log:
            if d.time > limit:
                continue
            if d.revoked_at is not None and d.revoked_at <= limit:
                continue
            bucket = out.setdefault(d.project, {})
            bucket[d.member] = bucket.get(d.member, 0) + d.micro
        return out

    def entries(self) -> list[Donation]:
        return list(self._log)


# --------------------------------------------------------------------------
# 需求与分配
# --------------------------------------------------------------------------

def project_demand(contribs) -> int:
    """单个项目的 QF 需求量 D（微单位），整数可复算。"""
    vals = [c for c in contribs if c > 0]
    if not vals:
        return 0
    s = sum(isqrt(c) for c in vals)
    return max(0, s * s - sum(vals))


@dataclass(frozen=True)
class RoundingLine:
    """一个项目的配捐分配明细，用于尾差复算。"""
    project: str
    demand: int
    numerator: int      # pool * demand
    quotient: int       # numerator // total_demand
    remainder: int      # numerator % total_demand
    rank: int           # 余数名次（0 起），用于领取尾差
    awarded: int        # 最终配捐（微单位）

    def render(self, total_demand: int) -> str:
        tail = "＋尾差1" if self.awarded > self.quotient else ""
        return (
            f"{self.project}: 需求={fmt(self.demand)}  "
            f"floor({self.numerator}/{total_demand})={self.quotient} "
            f"余{self.remainder} 名次#{self.rank}{tail}  → {fmt(self.awarded)}"
        )


@dataclass
class Allocation:
    pool: int
    demands: dict[str, int]
    awards: dict[str, int]
    lines: list[RoundingLine]
    total_demand: int
    undistributed: int   # 需求全为 0 时，池子未分配部分

    def render(self) -> str:
        done = sum(self.awards.values())
        head = (
            f"配捐池 {fmt(self.pool)}，总需求 {fmt(self.total_demand)}，"
            f"已分 {fmt(done)}，未分 {fmt(self.undistributed)}"
        )
        body = "\n".join("  " + ln.render(self.total_demand) for ln in self.lines)
        return head + ("\n" + body if body else "")

    def check(self) -> None:
        if self.total_demand > 0:
            assert sum(self.awards.values()) == self.pool, "配捐未恰好分完池子"
            assert self.undistributed == 0
        else:
            assert all(v == 0 for v in self.awards.values())
            assert self.undistributed == self.pool


def allocate(pool: int, demands: dict[str, int]) -> Allocation:
    """把有限池按需求量比例分配，尾差用最大余数法落到最小货币单位。

    尾差规则（可复算）：
      - 每项目先得 floor(pool * D_i / T)；
      - 剩余 R = pool − Σ floor，按余数 pool*D_i % T 从大到小各发 1 微单位；
      - 余数相同按项目 id 字典序优先。
    """
    total = sum(demands.values())
    awards = {p: 0 for p in demands}
    lines: list[RoundingLine] = []

    if total <= 0:
        for p in demands:
            lines.append(RoundingLine(p, 0, 0, 0, 0, 0, 0))
        alloc = Allocation(pool, dict(demands), awards, lines, 0, pool)
        alloc.check()
        return alloc

    quotients: dict[str, int] = {}
    remainders: dict[str, int] = {}
    for p in demands:
        num = pool * demands[p]
        quotients[p] = num // total
        remainders[p] = num % total

    leftover = pool - sum(quotients.values())
    order = sorted(demands, key=lambda p: (-remainders[p], p))
    extra = set(order[:leftover])
    rank_of = {p: i for i, p in enumerate(order)}

    for p in demands:
        awards[p] = quotients[p] + (1 if p in extra else 0)
        lines.append(
            RoundingLine(
                project=p,
                demand=demands[p],
                numerator=pool * demands[p],
                quotient=quotients[p],
                remainder=remainders[p],
                rank=rank_of[p],
                awarded=awards[p],
            )
        )

    alloc = Allocation(pool, dict(demands), awards, lines, total, 0)
    alloc.check()
    return alloc


# --------------------------------------------------------------------------
# 便捷封装：从账本直接算预算
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Budget:
    project: str
    net: int        # 净捐
    match: int      # 配捐
    total: int      # 净捐 + 配捐

    def render(self) -> str:
        return (
            f"{self.project}: 净捐 {fmt(self.net)} + 配捐 {fmt(self.match)} "
            f"= {fmt(self.total)}"
        )


def compute_budgets(
    ledger: Ledger,
    pool: int,
    as_of: int | None = None,
) -> tuple[dict[str, Budget], Allocation]:
    """在 ``as_of`` 时刻结算：返回各项目预算与完整分配明细。"""
    nets = ledger.netted(as_of)
    demands = {p: project_demand(m.values()) for p, m in nets.items()}
    alloc = allocate(pool, demands)
    budgets = {
        p: Budget(p, sum(nets[p].values()), alloc.awards[p], sum(nets[p].values()) + alloc.awards[p])
        for p in nets
    }
    return budgets, alloc
