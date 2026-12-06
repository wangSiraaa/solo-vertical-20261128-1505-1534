"""归集站：把经签申报片归成某航班的净可纳入里程。

核心不变量
----------
1. 同一实航段在不同承运商之间只计一次——对正式片做区间并集，
   重叠部分靠并集天然去重，绝不做长度相加。
2. 维修调机（MAINTENANCE）另走独立合同，永远不进净里程，只作排除依据。
3. 每个净里程分段都要留下计量依据（覆盖它的申报片/见证与来源坐标），
   跨主体重叠同时登记为上游争议交给出证方。
4. 受托清算模式吃经签原始片；区间见证模式只吃截取后的区间见证，
   两条输入路径物理分开，后者永远拿不到承运商业务明细。
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import Label, Piece

TRUSTEE_MODE = "trustee"   # 受托清算员可见双方明细，按重合区间合并
WITNESS_MODE = "witness"   # 仅共认坐标上的截取区间见证


@dataclass(frozen=True, slots=True)
class IntervalInput:
    """归集站可消费的最小区间输入（两种模式各自的适配结果）。"""

    reporter: str
    start_km: int
    end_km: int
    segment: str
    sources: tuple[str, ...]   # 受托模式=片坐标；见证模式=见证编号
    source_kind: str           # "piece" | "witness"


@dataclass(frozen=True, slots=True)
class SegmentBasis:
    """一段净里程的分段计量依据。"""

    segment: str
    start_km: int
    end_km: int
    length_km: int
    contributors: tuple[str, ...]
    sources: tuple[str, ...]
    source_kind: str
    overlap_counted_once: bool


@dataclass(frozen=True, slots=True)
class UpstreamDispute:
    """两家承运商对同一真实轨迹的重叠申报（去重已完成，留作出证留痕）。"""

    reporter_a: str
    reporter_b: str
    start_km: int
    end_km: int
    overlap_km: int
    sources: tuple[str, ...]
    resolution: str = "union-counted-once"


@dataclass(frozen=True, slots=True)
class ExcludedInput:
    reporter: str
    start_km: int
    end_km: int
    reason: str
    sources: tuple[str, ...]
    source_kind: str


@dataclass(frozen=True, slots=True)
class StationFlight:
    flight: str
    as_of: str
    mode: str
    net_km: int
    covered_range: tuple[int, int]
    segments: tuple[SegmentBasis, ...]
    disputes: tuple[UpstreamDispute, ...]
    excluded: tuple[ExcludedInput, ...]
    inputs_used: int

    def to_public_dict(self) -> dict:
        """面向机场公开报告：只有站级统计与受覆盖航班范围，无主体明细。"""
        return {
            "flight": self.flight,
            "net_km": self.net_km,
            "covered_range_km": list(self.covered_range),
            "segments": [
                {"segment": s.segment, "start_km": s.start_km,
                 "end_km": s.end_km, "length_km": s.length_km}
                for s in self.segments
            ],
            "excluded_maintenance_km": sum(
                e.end_km - e.start_km for e in self.excluded),
        }


def _merge_intervals(inputs: list[IntervalInput]) -> list[
        tuple[int, int, list[IntervalInput]]]:
    """闭开整数区间并集；返回每段及覆盖该段的全部输入。"""
    if not inputs:
        return []
    ordered = sorted(inputs, key=lambda x: (x.start_km, x.end_km))
    merged: list[list] = []
    cur_s, cur_e = ordered[0].start_km, ordered[0].end_km
    cur_members = [ordered[0]]
    for item in ordered[1:]:
        if item.start_km <= cur_e:  # 相邻或重叠都并为一段实航
            cur_members.append(item)
            if item.end_km > cur_e:
                cur_e = item.end_km
        else:
            merged.append([cur_s, cur_e, cur_members])
            cur_s, cur_e, cur_members = item.start_km, item.end_km, [item]
    merged.append([cur_s, cur_e, cur_members])
    return [(s, e, members) for s, e, members in merged]


def _cross_disputes(inputs: list[IntervalInput]) -> list[UpstreamDispute]:
    disputes: list[UpstreamDispute] = []
    for i, a in enumerate(inputs):
        for b in inputs[i + 1:]:
            if a.reporter == b.reporter:
                continue
            lo, hi = max(a.start_km, b.start_km), min(a.end_km, b.end_km)
            if hi > lo:
                disputes.append(UpstreamDispute(
                    reporter_a=a.reporter, reporter_b=b.reporter,
                    start_km=lo, end_km=hi, overlap_km=hi - lo,
                    sources=tuple(sorted(a.sources + b.sources))))
    return disputes


class CollectionStation:
    """无状态归集器：同一组输入永远得到同一组站级结果。"""

    # -------- 受托清算模式：经签原始片（含维修片排除与更正后的在效片）
    def compute(self, flight: str, as_of: str,
                active_pieces: tuple[Piece, ...]) -> StationFlight:
        official, excluded = [], []
        for p in active_pieces:
            source = f"block{p.block_seq:06d}#piece{p.piece_seq}:{p.piece_id}"
            if p.label == Label.MAINTENANCE:
                excluded.append(ExcludedInput(
                    reporter=p.reporter, start_km=p.start_km, end_km=p.end_km,
                    reason="maintenance-ferry-independent-contract",
                    sources=(source,), source_kind="piece"))
                continue
            official.append(IntervalInput(
                reporter=p.reporter, start_km=p.start_km, end_km=p.end_km,
                segment=p.segment, sources=(source,), source_kind="piece"))
        result = self._build(flight, as_of, TRUSTEE_MODE, official)
        return StationFlight(
            flight=result.flight, as_of=as_of, mode=TRUSTEE_MODE,
            net_km=result.net_km, covered_range=result.covered_range,
            segments=result.segments, disputes=result.disputes,
            excluded=tuple(excluded), inputs_used=len(official))

    # -------- 区间见证模式：只拿共认坐标上的截取区间，无业务明细
    def compute_from_witnesses(
            self, flight: str, as_of: str,
            witnesses: list["IntervalWitness"]) -> StationFlight:
        inputs = [
            IntervalInput(
                reporter=w.reporter, start_km=w.start_km, end_km=w.end_km,
                segment=w.segment, sources=(w.witness_id,),
                source_kind="witness")
            for w in witnesses
        ]
        result = self._build(flight, as_of, WITNESS_MODE, inputs)
        return StationFlight(
            flight=result.flight, as_of=as_of, mode=WITNESS_MODE,
            net_km=result.net_km, covered_range=result.covered_range,
            segments=result.segments, disputes=result.disputes,
            excluded=(), inputs_used=len(inputs))

    # ------------------------------------------------------------------
    def _build(self, flight: str, as_of: str, mode: str,
               inputs: list[IntervalInput]) -> StationFlight:
        merged = _merge_intervals(inputs)
        segments: list[SegmentBasis] = []
        for s, e, members in merged:
            contributors = tuple(sorted({m.reporter for m in members}))
            sources = tuple(sorted(x for m in members for x in m.sources))
            segments.append(SegmentBasis(
                segment=members[0].segment, start_km=s, end_km=e,
                length_km=e - s, contributors=contributors, sources=sources,
                source_kind=members[0].source_kind,
                overlap_counted_once=len(members) > 1))
        net = sum(seg.length_km for seg in segments)
        covered = (merged[0][0], merged[-1][1]) if merged else (0, 0)
        return StationFlight(
            flight=flight, as_of=as_of, mode=mode, net_km=net,
            covered_range=covered, segments=tuple(segments),
            disputes=tuple(_cross_disputes(inputs)), excluded=(),
            inputs_used=len(inputs))


@dataclass(frozen=True, slots=True)
class IntervalWitness:
    """承运商在获准共认坐标上截取后交出的区间见证（不含业务明细）。"""

    witness_id: str
    flight: str
    reporter: str
    segment: str
    start_km: int
    end_km: int
    coordinate_set_id: str
    signature: str
    effective_from: str
