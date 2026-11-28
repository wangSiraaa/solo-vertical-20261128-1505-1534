"""巡回放映车队的排程器。

题面约束：
  * 车队**不认识投票表**——它只接收金库已签出的经费（``signed`` 字典），
    按“场租时限（deadline_night）+ 片盘流转（reel）+ 车程（km）”签出实际行程。
  * 同一片盘（reel）同一晚至多放映一场（片盘流转约束）。
  * 每个场点必须在自己的场租时限当夜或之前放映，否则场地落空。
  * 只在“已签出经费 ≥ 场租”时车队才认为该场点可负担、可签入行程。

求解：对可负担场点枚举访问顺序，按其顺序贪心分配最早可行的放映夜
（受 deadline 与“同夜同片盘”约束），取总车程最小的可行行程；车程相同按
最早期限优先（EDF）决胜。场点数很小，穷举完全可复算。
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import permutations

DEPOT = "车库"


@dataclass(frozen=True)
class Venue:
    project: str
    venue: str
    cost: int              # 场租（微单位）
    deposit: int           # 不可撤的订场款（微单位，金库提前签出时用）
    reel: str              # 所需片盘
    loc: int               # 走廊坐标（km），车库在 0
    deadline_night: int    # 场租时限：最晚这一夜放映


@dataclass
class Visit:
    project: str
    venue: str
    reel: str
    loc: int
    night: int


@dataclass
class Itinerary:
    visits: list[Visit]
    legs: list[tuple[str, str, int]]      # (from, to, km)
    total_km: int
    served: list[str]
    skipped_unaffordable: list[str]
    night_of: dict[str, int]
    collisions: list[tuple[int, str]]     # (night, reel) 若同夜同片盘则记录

    @property
    def nights(self) -> list[int]:
        return sorted(set(self.night_of.values()))

    def same_night_same_reel(self) -> list[tuple[int, str]]:
        return self.collisions

    def render(self, speed_kmh: int = 24) -> str:
        lines = []
        if not self.visits:
            lines.append("（无场点可负担，行程为空）")
        for v in self.visits:
            lines.append(
                f"  N{v.night}  {v.project}·{v.venue}  片盘 {v.reel}  "
                f"坐标 {v.loc}km  场租时限 N{v.night}"
            )
        if self.legs:
            legs = "  ".join(f"{a}→{b} {km}km" for a, b, km in self.legs)
            hours = self.total_km / speed_kmh
            lines.append(
                f"  车程：{legs}  合计 {self.total_km}km ≈ {hours:.2f}h"
            )
        if self.skipped_unaffordable:
            lines.append(f"  未签入（经费不足）：{', '.join(self.skipped_unaffordable)}")
        if self.collisions:
            lines.append(f"  同夜同片盘冲突：{self.collisions}")
        return "\n".join(lines)


def _dist(a: int, b: int) -> int:
    return abs(a - b)


def _assign_nights(order: list[Venue]) -> dict[str, int] | None:
    """按访问顺序贪心分配最早可行的放映夜；不可行返回 None。"""
    used: dict[int, set[str]] = {}
    night_of: dict[str, int] = {}
    last = 1
    for v in order:
        n = last
        while True:
            if n > v.deadline_night:
                return None
            if v.reel not in used.get(n, set()):
                break
            n += 1
        used.setdefault(n, set()).add(v.reel)
        night_of[v.project] = n
        last = n
    return night_of


def _route_km(order: list[Venue], depot_loc: int = 0) -> int:
    if not order:
        return 0
    km = _dist(depot_loc, order[0].loc)
    for a, b in zip(order, order[1:]):
        km += _dist(a.loc, b.loc)
    km += _dist(order[-1].loc, depot_loc)
    return km


def schedule(signed: dict[str, int], venues: list[Venue], depot_loc: int = 0) -> Itinerary:
    """按已签出经费与场点约束排出车程最小的可行行程。"""
    affordable = [v for v in venues if signed.get(v.project, 0) >= v.cost]
    skipped = [v.project for v in venues if signed.get(v.project, 0) < v.cost]

    if not affordable:
        return Itinerary([], [], 0, [], skipped, {}, [])

    best = None  # (km, edf_key, order, night_of)
    for perm in permutations(affordable):
        n_of = _assign_nights(list(perm))
        if n_of is None:
            continue
        km = _route_km(list(perm), depot_loc)
        edf = tuple((v.deadline_night, v.project) for v in perm)
        cand = (km, edf, perm, n_of)
        if best is None or cand[:2] < best[:2]:
            best = cand

    if best is None:
        raise ValueError("可负担场点无法满足场租时限/片盘约束，行程不可行")

    km, _edf, order, night_of = best
    order = list(order)

    visits = [
        Visit(v.project, v.venue, v.reel, v.loc, night_of[v.project]) for v in order
    ]

    legs: list[tuple[str, str, int]] = []
    prev_name, prev_loc = DEPOT, depot_loc
    for v in order:
        legs.append((prev_name, f"{v.project}·{v.venue}", _dist(prev_loc, v.loc)))
        prev_name, prev_loc = f"{v.project}·{v.venue}", v.loc
    legs.append((prev_name, DEPOT, _dist(prev_loc, depot_loc)))

    # 校验同夜同片盘
    seen: dict[int, set[str]] = {}
    collisions = []
    for v in visits:
        s = seen.setdefault(v.night, set())
        if v.reel in s:
            collisions.append((v.night, v.reel))
        s.add(v.reel)

    return Itinerary(
        visits=visits,
        legs=legs,
        total_km=km,
        served=[v.project for v in order],
        skipped_unaffordable=skipped,
        night_of=dict(night_of),
        collisions=collisions,
    )
