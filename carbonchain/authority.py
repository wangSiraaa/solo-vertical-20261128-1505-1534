"""出证方：决定某一航班在某一天能否结算，并保管报告版本族。

出证门控（按顺序，任何一关不过就延办而不是硬出报告）
----------------------------------------------------
1. 报表期：航班申报日必须落在已登记报表期内，按机场自己的期界判断。
2. 合并合同：合同必须在出证日有效；并表授权起点晚于出证日的，
   机场不能用未来才生效的新授权补发该班统计（不可追溯）。
3. 受托模式：受托清算席必须在场；双方对受托席的明细访问授权都在
   出证日有效。任一授权撤回/过期即失效，且不得继续使用缓存的明细。
4. 见证模式：双方确认的共用坐标集必须已核准，双方见证落在该坐标集
   上且在出证日有效；缺共同坐标则暂候承运商补齐。
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from datetime import date

from .blocks import BlockStore
from .model import GrantKind
from .station import (
    CollectionStation,
    IntervalWitness,
    StationFlight,
    TRUSTEE_MODE,
    WITNESS_MODE,
)

ISSUED = "issued"
DEFERRED = "deferred"

# 延办原因（交回批外客户，可按原编号回查延办结论）
PERIOD_NOT_REGISTERED = "period-not-registered"
CONTRACT_NOT_EFFECTIVE = "contract-not-effective"
CONTRACT_NOT_RETROACTIVE = "contract-not-retroactive"
TRUSTEE_SEAT_ABSENT = "trustee-seat-absent"
DETAIL_GRANT_MISSING = "detail-grant-missing-or-expired"
COMMON_COORDINATES_UNAPPROVED = "common-coordinates-unapproved"
AWAITING_COMMON_COORDINATES = "awaiting-common-coordinates"
WITNESS_INVALID = "witness-not-on-approved-coordinates"
WITNESS_GRANT_MISSING = "witness-grant-missing-or-expired"
PROVENANCE_FORBIDDEN = "provenance-forbidden"


@dataclass
class ReportingPeriod:
    period_id: str
    start: str          # ISO 日期，闭区间
    end: str


@dataclass
class AirportConfig:
    """机场账户：批准的披露粒度 + 已登记报表期 + 组织并入批准时间。"""

    airport_id: str
    disclosure_grain: str          # 固定 "station-level"
    org_merge_approved_at: str     # 组织并入的批准时间
    periods: list[ReportingPeriod] = field(default_factory=list)


@dataclass
class MergerContract:
    contract_id: str
    flight: str
    parties: tuple[str, str]
    auth_from: str                 # 并表授权起点（早于此日出证 = 追溯，禁止）
    auth_to: str | None = None     # None 表示长期有效


@dataclass
class Grant:
    """承运商给出的披露授权（DETAIL 与 WITNESS 是两种明确不同的授权）。"""

    grant_id: str
    reporter: str
    kind: GrantKind
    valid_from: str
    valid_to: str | None           # None 表示长期；撤回即写入 valid_to
    coordinate_set_id: str | None = None


@dataclass
class CoordinateSet:
    coordinate_set_id: str
    flight: str
    parties: tuple[str, ...]
    approved_at: str | None        # None = 一段共同单位尚未核准


@dataclass
class TrusteeSeat:
    trustee_id: str
    absent_from: str | None = None  # 受托席缺席起点；None 表示在场


@dataclass
class AuditorAccess:
    """细到承运商的账只给获许看的审计人。"""

    auditor_id: str
    reporter: str
    valid_from: str
    valid_to: str | None


@dataclass
class WitnessRecord:
    """已登记的区间见证：只含共认坐标上的截取区间，不含业务明细。"""

    witness_id: str
    flight: str
    reporter: str
    segment: str
    start_km: int
    end_km: int
    coordinate_set_id: str
    signature: str
    effective_from: str


@dataclass
class Registry:
    airports: dict[str, AirportConfig] = field(default_factory=dict)
    contracts: list[MergerContract] = field(default_factory=list)
    grants: list[Grant] = field(default_factory=list)
    coordinate_sets: dict[str, CoordinateSet] = field(default_factory=dict)
    trustee: TrusteeSeat = field(
        default_factory=lambda: TrusteeSeat(trustee_id="TRUSTEE-1"))
    auditors: list[AuditorAccess] = field(default_factory=list)
    witnesses: list[WitnessRecord] = field(default_factory=list)

    # ------------------------------------------------------------ 序列化
    @classmethod
    def load(cls, path: str) -> "Registry":
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
        reg = cls()
        for a in raw["airports"].values():
            reg.airports[a["airport_id"]] = AirportConfig(
                airport_id=a["airport_id"],
                disclosure_grain=a["disclosure_grain"],
                org_merge_approved_at=a["org_merge_approved_at"],
                periods=[ReportingPeriod(**p) for p in a["periods"]])
        reg.contracts = [MergerContract(**c) for c in raw["contracts"]]
        reg.grants = [
            Grant(kind=GrantKind(g["kind"]), **{k: v for k, v in g.items()
                                                 if k != "kind"})
            for g in raw["grants"]
        ]
        reg.coordinate_sets = {
            k: CoordinateSet(**v) for k, v in raw["coordinate_sets"].items()}
        reg.trustee = TrusteeSeat(**raw["trustee"])
        reg.auditors = [AuditorAccess(**a) for a in raw["auditors"]]
        reg.witnesses = [WitnessRecord(**w) for w in raw.get("witnesses", [])]
        return reg

    def save(self, path: str) -> None:
        payload = {
            "airports": {
                aid: {
                    "airport_id": a.airport_id,
                    "disclosure_grain": a.disclosure_grain,
                    "org_merge_approved_at": a.org_merge_approved_at,
                    "periods": [asdict(p) for p in a.periods],
                }
                for aid, a in self.airports.items()
            },
            "contracts": [asdict(c) for c in self.contracts],
            "grants": [
                {**asdict(g), "kind": g.kind.value} for g in self.grants],
            "coordinate_sets": {k: asdict(v)
                                for k, v in self.coordinate_sets.items()},
            "trustee": asdict(self.trustee),
            "auditors": [asdict(a) for a in self.auditors],
            "witnesses": [asdict(w) for w in self.witnesses],
        }
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)

    # ------------------------------------------------------------ 查询
    def active_grants(self, reporter: str, kind: GrantKind,
                      on_day: str) -> list[Grant]:
        return [
            g for g in self.grants
            if g.reporter == reporter and g.kind == kind
            and g.valid_from <= on_day
            and (g.valid_to is None or on_day < g.valid_to)
        ]

    def contract_for(self, flight: str, on_day: str) -> MergerContract | None:
        for c in self.contracts:
            if c.flight != flight:
                continue
            if c.auth_from <= on_day and (
                    c.auth_to is None or on_day <= c.auth_to):
                return c
        return None

    def witnesses_for(self, flight: str,
                      on_day: str) -> list[IntervalWitness]:
        """取出证日有效的区间见证，并转成归集站输入（不携带任何明细）。"""
        return [
            IntervalWitness(
                witness_id=w.witness_id, flight=w.flight,
                reporter=w.reporter, segment=w.segment,
                start_km=w.start_km, end_km=w.end_km,
                coordinate_set_id=w.coordinate_set_id,
                signature=w.signature, effective_from=w.effective_from)
            for w in self.witnesses
            if w.flight == flight and w.effective_from <= on_day
        ]

    def contract_record(self, flight: str) -> MergerContract | None:
        for c in self.contracts:
            if c.flight == flight:
                return c
        return None


@dataclass(frozen=True, slots=True)
class Issuance:
    report_id: str            # RPT-0001-003（报告族号 + 版本号）
    family: str               # RPT-0001
    version: int
    request_id: str           # RQ-0007
    flight: str
    airport_id: str
    issue_date: str
    mode: str
    net_km: int
    covered_range: tuple[int, int]
    public_view: dict
    station_detail: dict      # 含分段依据/上游争议；仅受托模式带片坐标
    witness_refs: tuple[str, ...]
    supersedes_report: str | None


@dataclass(frozen=True, slots=True)
class Deferral:
    request_id: str
    flight: str
    airport_id: str
    request_date: str
    mode: str
    reason: str
    detail: str


class Certifier:
    def __init__(self, store_dir: str):
        self.store_dir = store_dir
        self.blocks = BlockStore.load(store_dir)
        self.registry = Registry.load(os.path.join(store_dir, "registry.json"))
        self.station = CollectionStation()
        os.makedirs(os.path.join(store_dir, "requests"), exist_ok=True)
        os.makedirs(os.path.join(store_dir, "reports"), exist_ok=True)
        self._seq = self._load_seq()

    # ------------------------------------------------------------ 编号/落盘
    def _load_seq(self) -> int:
        req_dir = os.path.join(self.store_dir, "requests")
        existing = [n for n in os.listdir(req_dir) if n.endswith(".json")]
        return len(existing)

    def _next_request_id(self) -> str:
        self._seq += 1
        return f"RQ-{self._seq:04d}"

    def _save_request(self, req_id: str, payload: dict) -> None:
        with open(os.path.join(self.store_dir, "requests", f"{req_id}.json"),
                  "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)

    def _save_report(self, report: Issuance) -> None:
        with open(os.path.join(self.store_dir, "reports",
                               f"{report.report_id}.json"), "w",
                  encoding="utf-8") as fh:
            json.dump(asdict(report), fh, ensure_ascii=False, indent=2)

    def _next_report_id(self, flight: str) -> tuple[str, str, int]:
        family = self._family_for(flight)
        versions = [
            n for n in os.listdir(os.path.join(self.store_dir, "reports"))
            if n.startswith(f"{family}-")
        ]
        version = len(versions) + 1
        return f"{family}-{version:03d}", family, version

    def _family_for(self, flight: str) -> str:
        # 同一航班的所有版本归一个报告族；按首个请求出现顺序编号
        map_path = os.path.join(self.store_dir, "families.json")
        mapping: dict[str, str] = {}
        if os.path.exists(map_path):
            with open(map_path, encoding="utf-8") as fh:
                mapping = json.load(fh)
        if flight not in mapping:
            mapping[flight] = f"RPT-{len(mapping) + 1:04d}"
            with open(map_path, "w", encoding="utf-8") as fh:
                json.dump(mapping, fh, ensure_ascii=False, indent=2)
        return mapping[flight]

    # ------------------------------------------------------------ 门控
    def _check_period(self, airport: AirportConfig,
                      request_date: str) -> ReportingPeriod | None:
        for p in airport.periods:
            if p.start <= request_date <= p.end:
                return p
        return None

    def _check_contract(self, flight: str, request_date: str
                        ) -> tuple[MergerContract | None, str | None]:
        contract = self.registry.contract_record(flight)
        if contract is None:
            return None, CONTRACT_NOT_EFFECTIVE
        active = self.registry.contract_for(flight, request_date)
        if active is None and contract.auth_from > request_date:
            # 授权起点在该票之后：机场不能用新授权补发这班的合并统计
            return contract, CONTRACT_NOT_RETROACTIVE
        if active is None:
            return contract, CONTRACT_NOT_EFFECTIVE
        return active, None

    def _trustee_gate(self, contract: MergerContract,
                      request_date: str) -> str | None:
        seat = self.registry.trustee
        if seat.absent_from is not None and seat.absent_from <= request_date:
            return TRUSTEE_SEAT_ABSENT  # 受托席缺席前不得把明细交机场
        for party in contract.parties:
            if not self.registry.active_grants(
                    party, GrantKind.DETAIL, request_date):
                return DETAIL_GRANT_MISSING
        return None

    def _witness_gate(self, contract: MergerContract, request_date: str,
                      witnesses: list[IntervalWitness]
                      ) -> tuple[CoordinateSet | None, str | None]:
        if not witnesses:
            return None, AWAITING_COMMON_COORDINATES
        # 与 DETAIL 授权对称：双方的 WITNESS 授权都必须在出证日有效
        for party in contract.parties:
            if not self.registry.active_grants(
                    party, GrantKind.WITNESS, request_date):
                return None, WITNESS_GRANT_MISSING
        coords: dict[str, CoordinateSet] = {}
        for w in witnesses:
            cset = self.registry.coordinate_sets.get(w.coordinate_set_id)
            if cset is None or cset.approved_at is None \
                    or cset.approved_at > request_date:
                return cset, COMMON_COORDINATES_UNAPPROVED
            if w.effective_from > request_date:
                return cset, WITNESS_INVALID
            if not (w.start_km >= 0 and w.end_km > w.start_km):
                return cset, WITNESS_INVALID
            coords[cset.coordinate_set_id] = cset
        parties = set(contract.parties)
        reporters = {w.reporter for w in witnesses}
        if not parties.issubset(reporters):
            return None, AWAITING_COMMON_COORDINATES
        return next(iter(coords.values())), None

    # ------------------------------------------------------------ 业务入口 1
    def submit_merge(self, *, flight: str, airport_id: str,
                     request_date: str, mode: str,
                     witnesses: list[IntervalWitness] | None = None
                     ) -> Issuance | Deferral:
        """批外客户递一张合并请求：出新报告，或按编号回查延办。"""
        req_id = self._next_request_id()
        airport = self.registry.airports.get(airport_id)
        if airport is None:
            return self._defer(req_id, flight, airport_id, request_date,
                               mode, PERIOD_NOT_REGISTERED,
                               "机场账户未登记")
        if airport.disclosure_grain != "station-level":
            return self._defer(req_id, flight, airport_id, request_date,
                               mode, PERIOD_NOT_REGISTERED,
                               "机场批准的披露粒度不是站级")
        if self._check_period(airport, request_date) is None:
            return self._defer(req_id, flight, airport_id, request_date,
                               mode, PERIOD_NOT_REGISTERED,
                               f"{request_date} 不在机场已登记报表期内")
        contract, reason = self._check_contract(flight, request_date)
        if reason:
            return self._defer(
                req_id, flight, airport_id, request_date, mode, reason,
                f"合并合同 {contract.contract_id if contract else '-'} "
                f"在 {request_date} 不可用")
        assert contract is not None

        if mode == TRUSTEE_MODE:
            gate = self._trustee_gate(contract, request_date)
            if gate:
                # 关键：这里不读、不缓存任何明细；授权失效后旧明细访问权作废
                return self._defer(req_id, flight, airport_id, request_date,
                                   mode, gate,
                                   "受托清算明细通道在出证日不可用")
            self.blocks.verify()
            active = self.blocks.active_pieces(flight, request_date)
            result = self.station.compute(flight, request_date, active)
            witness_refs: tuple[str, ...] = ()
        elif mode == WITNESS_MODE:
            if witnesses is None:
                # 默认从注册表取出证日有效的区间见证（不含任何业务明细）
                witnesses = self.registry.witnesses_for(flight, request_date)
            cset, gate = self._witness_gate(
                contract, request_date, witnesses)
            if gate:
                return self._defer(
                    req_id, flight, airport_id, request_date, mode, gate,
                    f"共认坐标集 "
                    f"{cset.coordinate_set_id if cset else '-'} 未就绪")
            result = self.station.compute_from_witnesses(
                flight, request_date, witnesses or [])
            witness_refs = tuple(w.witness_id for w in witnesses or [])
        else:
            raise ValueError(f"未知授权模式: {mode}")

        report_id, family, version = self._next_report_id(flight)
        prior = version - 1
        supersedes = f"{family}-{prior:03d}" if prior else None
        issuance = Issuance(
            report_id=report_id, family=family, version=version,
            request_id=req_id, flight=flight, airport_id=airport_id,
            issue_date=request_date, mode=mode, net_km=result.net_km,
            covered_range=result.covered_range,
            public_view=result.to_public_dict(),
            station_detail=self._station_detail(result),
            witness_refs=witness_refs, supersedes_report=supersedes)
        self._save_report(issuance)
        self._save_request(req_id, {"outcome": ISSUED,
                                    "report_id": report_id,
                                    "flight": flight,
                                    "airport_id": airport_id,
                                    "request_date": request_date,
                                    "mode": mode})
        return issuance

    def _defer(self, req_id: str, flight: str, airport_id: str,
               request_date: str, mode: str, reason: str,
               detail: str) -> Deferral:
        deferral = Deferral(request_id=req_id, flight=flight,
                            airport_id=airport_id, request_date=request_date,
                            mode=mode, reason=reason, detail=detail)
        self._save_request(req_id, {"outcome": DEFERRED, **asdict(deferral)})
        return deferral

    @staticmethod
    def _station_detail(result: StationFlight) -> dict:
        return {
            "flight": result.flight,
            "as_of": result.as_of,
            "mode": result.mode,
            "net_km": result.net_km,
            "covered_range_km": list(result.covered_range),
            "segments": [asdict(s) for s in result.segments],
            "disputes": [asdict(d) for d in result.disputes],
            "excluded": [asdict(e) for e in result.excluded],
            "inputs_used": result.inputs_used,
        }

    # ------------------------------------------------------------ 业务入口 2
    def query(self, ref: str, *, requester: str,
              detail: bool = False,
              on_day: str | None = None) -> dict:
        """按原编号回查：报告编号取报告，请求编号取请求（含延办结论）。

        机场只拿站级公开视图；审计人凭登记授权看承运商明细；
        承运商持有效授权向受托人追分段来历。授权按 on_day 重新核验，
        过期的明细访问权一律不认。
        """
        today = on_day or date.today().isoformat()
        report_path = os.path.join(self.store_dir, "reports", f"{ref}.json")
        if os.path.exists(report_path):
            with open(report_path, encoding="utf-8") as fh:
                raw = json.load(fh)
            return self._view_report(raw, requester, detail, today)
        req_path = os.path.join(self.store_dir, "requests", f"{ref}.json")
        if os.path.exists(req_path):
            with open(req_path, encoding="utf-8") as fh:
                return json.load(fh)
        raise KeyError(f"编号 {ref} 不存在")

    def _view_report(self, raw: dict, requester: str,
                     include_detail: bool, today: str) -> dict:
        is_airport = requester in self.registry.airports
        if is_airport:
            # 面向机场的公开报告：站级统计 + 受覆盖航班范围，无主体明细
            return {"report_id": raw["report_id"], "family": raw["family"],
                    "version": raw["version"], "flight": raw["flight"],
                    "issue_date": raw["issue_date"], "mode": raw["mode"],
                    "view": "station-level-public",
                    "public": raw["public_view"]}
        if include_detail:
            if not self._may_see_detail(requester, raw, today):
                return {"report_id": raw["report_id"],
                        "view": "denied",
                        "reason": PROVENANCE_FORBIDDEN,
                        "detail": "查询日无有效明细/审计授权，"
                                  "过期访问权不得继续使用"}
            return {"report_id": raw["report_id"], "family": raw["family"],
                    "version": raw["version"], "flight": raw["flight"],
                    "issue_date": raw["issue_date"], "mode": raw["mode"],
                    "view": "full-provenance",
                    "station_detail": raw["station_detail"],
                    "witness_refs": list(raw["witness_refs"])}
        return {"report_id": raw["report_id"], "family": raw["family"],
                "version": raw["version"], "flight": raw["flight"],
                "issue_date": raw["issue_date"], "mode": raw["mode"],
                "view": "station-level-public",
                "public": raw["public_view"]}

    def _may_see_detail(self, requester: str, raw: dict,
                        today: str) -> bool:
        # 审计人：登记过且在效
        for acc in self.registry.auditors:
            if acc.auditor_id == requester \
                    and acc.valid_from <= today \
                    and (acc.valid_to is None or today < acc.valid_to):
                return True
        # 受托清算席：在场 + 明细授权仍有效；见证模式本就没有片级明细
        if requester == self.registry.trustee.trustee_id:
            seat = self.registry.trustee
            if seat.absent_from is not None and seat.absent_from <= today:
                return False
            if raw["mode"] == WITNESS_MODE:
                return False
            contract = self.registry.contract_record(raw["flight"])
            if contract is None:
                return False
            return all(
                self.registry.active_grants(p, GrantKind.DETAIL, today)
                for p in contract.parties)
        # 承运商：对自己那一侧的来历，凭 DETAIL 授权找受托人通道
        for g in self.registry.grants:
            if g.reporter == requester and g.kind == GrantKind.DETAIL \
                    and g.valid_from <= today \
                    and (g.valid_to is None or today < g.valid_to):
                seat = self.registry.trustee
                return seat.absent_from is None or seat.absent_from > today
        return False

    def provenance_for_carrier(self, report_id: str, *, carrier: str,
                               on_day: str) -> dict:
        """承运商持授权向同一受托人追分段来历（按 on_day 重新验权）。"""
        path = os.path.join(self.store_dir, "reports", f"{report_id}.json")
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
        seat = self.registry.trustee
        if seat.absent_from is not None and seat.absent_from <= on_day:
            return {"report_id": report_id, "view": "denied",
                    "reason": TRUSTEE_SEAT_ABSENT}
        if not self.registry.active_grants(carrier, GrantKind.DETAIL, on_day):
            return {"report_id": report_id, "view": "denied",
                    "reason": DETAIL_GRANT_MISSING}
        # 只回与该承运商有关的分段与其自身片坐标，不交出对手方业务明细
        own_piece_ids = {
            p.piece_id for b in self.blocks
            for p in b.pieces if p.reporter == carrier}
        own_segments = []
        for seg in raw["station_detail"]["segments"]:
            if carrier not in seg["contributors"]:
                continue
            own = dict(seg)
            own["sources"] = [
                s for s in seg["sources"]
                if any(pid in s for pid in own_piece_ids)]
            own_segments.append(own)
        return {"report_id": report_id, "view": "carrier-provenance",
                "carrier": carrier, "segments": own_segments,
                "net_km": raw["net_km"]}
