#!/usr/bin/env python3
"""Regenerate every fixture under data/ with deterministic fictional seals.

Run from the repository root:  python3 scripts/build_fixtures.py
The JSON files in data/ are the reviewable inputs consumed by the package.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from renovote.crypto import sign_payload  # noqa: E402
from renovote.repository import dump_json  # noqa: E402

DATA = ROOT / "data"
IMPORT = DATA / "import"
IMPORT.mkdir(parents=True, exist_ok=True)

ROUND_ID = "LH-2026-Q4"
BALLOT_KEY = "fictional-ballot-hmac-key-2184-lh-q4"
CABINET_KEY = "fictional-cabinet-hmac-key-2184-pay-cab"

# ---------------------------------------------------------------- round ----
round_cfg = {
    "round_id": ROUND_ID,
    "round_name": "街坊联合会第四期修缮预算",
    "chain_name": "合成链（离线哈希链，可复核演练）",
    "unit": "CU",
    "unit_label": "虚构记账单位",
    "budget_cap": 10000,
    "majority_rule": "strict_more_than_half",
    "majority_description": "赞成数须超过有效票半数；20 张有效票时门槛为 11",
    "sealed_at": "2026-11-25T18:00:00+08:00",
    "proposals_published_at": "2026-11-20T10:00:00+08:00",
    "amendment_policy": "conditional_boundary",
    "amendment_policy_text": (
        "采用条件票变更边界制：封票后、施工前到达的替代明细，只要不超原上限、"
        "满足已公示公开条件，并落入在效条件票明写的变更边界，即随该成套授权延续；"
        "直签票仅覆盖其签署的已公布整包修订版，不随替代转移；补签票可叠加确认。"
    ),
    "cabinet_no": "PAY-CAB-2184",
    "prerequisites": [
        {"code": "PRE-1", "text": "排水左右两条改造方案互斥，同一批只准实施其一"},
        {"code": "PRE-2", "text": "夜灯只有同批办理一条排水时才可申请，不得单独成包"},
        {"code": "PRE-3", "text": "成套授权按整包原子计票；禁止把不同票里分别过半的单项拼成未获同意的组合"},
        {"code": "PRE-4", "text": "每项获批额度必须显式落到工项；未获通过的额度与轮次上限余量不得留作任意动用的零钱"},
        {"code": "PRE-5", "text": "付款须凭现场实收工作量、单价与验收时限内的合格验收，收款方与记录一致"},
        {"code": "PRE-6", "text": "封票后施工前的替代明细须不超原上限并满足公示条件，且只能由载明变更边界的条件票承接"},
    ],
    "published_conditions": [
        {"tag": "PUB-DRN-SPEC-A", "text": "排水明细须满足公示技术条件（虚构）：管材管径不小于 300、坡度不小于 0.3%"},
        {"tag": "PUB-DRN-SPEC-B", "text": "替代排水明细对应工项金额不得超过该工项原批准额度"},
    ],
}
dump_json(DATA / "round.json", round_cfg)
dump_json(DATA / "keys.json", {"ballot_hmac_key": BALLOT_KEY, "cabinet_hmac_key": CABINET_KEY,
                               "note": "虚构演练密钥，随数据公开，仅用于防篡改复核"})

# ---------------------------------------------------------------- items ----
items = [
    {"item_code": "DRN", "name": "排水改造工程", "role": "drainage", "unit": "米",
     "candidate_quota": 4200,
     "note": "同一工项含左线 DRN-L、右线 DRN-R 两条互斥通行计划，以及封票后替代明细 DRN-ALT"},
    {"item_code": "NLT", "name": "夜灯安装", "role": "night_light", "unit": "盏",
     "candidate_quota": 1500, "requires_same_batch_role": "drainage"},
    {"item_code": "WAL", "name": "围墙修缮", "role": "wall_repair", "unit": "米",
     "candidate_quota": 1800},
    {"item_code": "PAV", "name": "路面修补", "role": "paving", "unit": "平方米",
     "candidate_quota": 1200},
    {"item_code": "CAM", "name": "监控补强", "role": "security_camera", "unit": "套",
     "candidate_quota": 900},
    {"item_code": "GRN", "name": "绿化补植", "role": "greening", "unit": "株",
     "candidate_quota": 700},
]
dump_json(DATA / "items.json", items)

# ------------------------------------------------------------ proposals ----
proposals = [
    {
        "proposal_id": "P-LNW",
        "revision": "rev-1",
        "title": "左排水 + 夜灯 + 围墙修缮 成套包（封票前公布整包）",
        "published_at": "2026-11-20T10:00:00+08:00",
        "lines": [
            {"item_code": "DRN", "role": "drainage", "detail_id": "DRN-L",
             "detail_name": "排水左线方案（左幅沟槽改造）", "amount_quota": 4200,
             "unit": "米", "condition_tags": ["PUB-DRN-SPEC-A"]},
            {"item_code": "NLT", "role": "night_light", "detail_id": "NLT-STD",
             "detail_name": "LED 夜灯 30 盏（同批排水配套）", "amount_quota": 1500,
             "unit": "盏", "condition_tags": []},
            {"item_code": "WAL", "role": "wall_repair", "detail_id": "WAL-STD",
             "detail_name": "沿街围墙修缮 50 米", "amount_quota": 1800,
             "unit": "米", "condition_tags": []},
        ],
        "total_quota": 7500,
        "prerequisite_codes": ["PRE-1", "PRE-2", "PRE-3", "PRE-4"],
    },
    {
        "proposal_id": "P-R",
        "revision": "rev-1",
        "title": "右排水单方案（只接受右线）",
        "published_at": "2026-11-20T10:05:00+08:00",
        "lines": [
            {"item_code": "DRN", "role": "drainage", "detail_id": "DRN-R",
             "detail_name": "排水右线方案（右幅沟槽改造）", "amount_quota": 3600,
             "unit": "米", "condition_tags": ["PUB-DRN-SPEC-A"]},
        ],
        "total_quota": 3600,
        "prerequisite_codes": ["PRE-1", "PRE-3", "PRE-4"],
    },
    {
        "proposal_id": "P-PAV",
        "revision": "rev-1",
        "title": "路面修补单包",
        "published_at": "2026-11-20T10:10:00+08:00",
        "lines": [
            {"item_code": "PAV", "role": "paving", "detail_id": "PAV-STD",
             "detail_name": "街面破损铺装修补 60 平方米", "amount_quota": 1200,
             "unit": "平方米", "condition_tags": []},
        ],
        "total_quota": 1200,
        "prerequisite_codes": ["PRE-4"],
    },
    {
        "proposal_id": "P-CAM",
        "revision": "rev-1",
        "title": "监控补强单包",
        "published_at": "2026-11-20T10:15:00+08:00",
        "lines": [
            {"item_code": "CAM", "role": "security_camera", "detail_id": "CAM-STD",
             "detail_name": "路口监控补强 3 套", "amount_quota": 900,
             "unit": "套", "condition_tags": []},
        ],
        "total_quota": 900,
        "prerequisite_codes": ["PRE-4"],
    },
    {
        "proposal_id": "P-GRN",
        "revision": "rev-1",
        "title": "绿化补植单包",
        "published_at": "2026-11-20T10:20:00+08:00",
        "lines": [
            {"item_code": "GRN", "role": "greening", "detail_id": "GRN-STD",
             "detail_name": "沿街绿化补植 70 株", "amount_quota": 700,
             "unit": "株", "condition_tags": []},
        ],
        "total_quota": 700,
        "prerequisite_codes": ["PRE-4"],
    },
]
dump_json(DATA / "proposals.json", proposals)

# ---------------------------------------------------------------- payees ----
payees = [
    {"payee_no": "PAYEE-001", "name": "城东排水工程队",
     "account_hint": "合成链付款柜账户 FIC-2184-0001（虚构）",
     "scope": ["DRN"]},
    {"payee_no": "PAYEE-002", "name": "老街围墙修缮班",
     "account_hint": "合成链付款柜账户 FIC-2184-0002（虚构）",
     "scope": ["WAL"]},
    {"payee_no": "PAYEE-003", "name": "城西街面修补组",
     "account_hint": "合成链付款柜账户 FIC-2184-0003（虚构）",
     "scope": ["PAV"]},
    {"payee_no": "PAYEE-004", "name": "亮灯安装服务队",
     "account_hint": "合成链付款柜账户 FIC-2184-0004（虚构）",
     "scope": ["NLT"]},
]
dump_json(DATA / "payees.json", payees)

# ------------------------------------------------------- work records ------
work_records = [
    {
        "work_record_id": "WR-DRN-L-01",
        "item_code": "DRN", "detail_id": "DRN-L", "proposal_id": "P-LNW",
        "payee_no": "PAYEE-001",
        "received_qty": 140, "unit": "米", "unit_price": 30, "amount": 4200,
        "price_basis": "左线公示单价 30 CU/米",
        "measured_at": "2026-11-28T16:00:00+08:00",
        "acceptance": {
            "acceptance_id": "ACC-DRN-L-01", "status": "accepted",
            "accepted_at": "2026-11-30T10:30:00+08:00",
            "acceptance_deadline": "2026-12-10T23:59:59+08:00",
            "inspector": "街坊联合会验收组（虚构）",
            "note": "现场实收左线 140 米，符合 PUB-DRN-SPEC-A",
        },
    },
    {
        "work_record_id": "WR-WAL-01",
        "item_code": "WAL", "detail_id": "WAL-STD", "proposal_id": "P-LNW",
        "payee_no": "PAYEE-002",
        "received_qty": 50, "unit": "米", "unit_price": 36, "amount": 1800,
        "price_basis": "围墙公示单价 36 CU/米",
        "measured_at": "2026-11-29T15:00:00+08:00",
        "acceptance": {
            "acceptance_id": "ACC-WAL-01", "status": "accepted",
            "accepted_at": "2026-12-01T11:00:00+08:00",
            "acceptance_deadline": "2026-12-12T23:59:59+08:00",
            "inspector": "街坊联合会验收组（虚构）",
            "note": "现场实收修缮围墙 50 米，验收合格且在时限内",
        },
    },
    {
        "work_record_id": "WR-NLT-01",
        "item_code": "NLT", "detail_id": "NLT-STD", "proposal_id": "P-LNW",
        "payee_no": "PAYEE-004",
        "received_qty": 30, "unit": "盏", "unit_price": 50, "amount": 1500,
        "price_basis": "夜灯公示单价 50 CU/盏",
        "measured_at": "2026-12-02T17:00:00+08:00",
        "acceptance": {
            "acceptance_id": "ACC-NLT-01", "status": "pending",
            "accepted_at": None,
            "acceptance_deadline": "2026-12-18T23:59:59+08:00",
            "inspector": "街坊联合会验收组（虚构）",
            "note": "已安装待验收，付款时仍无合格验收",
        },
    },
    {
        "work_record_id": "WR-PAV-01",
        "item_code": "PAV", "detail_id": "PAV-STD", "proposal_id": "P-PAV",
        "payee_no": "PAYEE-003",
        "received_qty": 60, "unit": "平方米", "unit_price": 20, "amount": 1200,
        "price_basis": "路面修补公示单价 20 CU/平方米",
        "measured_at": "2026-12-01T14:00:00+08:00",
        "acceptance": {
            "acceptance_id": "ACC-PAV-01", "status": "accepted",
            "accepted_at": "2026-12-02T10:00:00+08:00",
            "acceptance_deadline": "2026-12-15T23:59:59+08:00",
            "inspector": "街坊联合会验收组（虚构）",
            "note": "工作量与验收均合格，但 P-PAV 未获过半授权",
        },
    },
]
dump_json(DATA / "work_records.json", {"work_records": work_records})

requests = [
    {"request_id": "PR-001", "proposal_id": "P-LNW", "work_record_id": "WR-DRN-L-01",
     "note": "同一申请：左排水已验收且额度够款的正常付款单"},
    {"request_id": "PR-002", "proposal_id": "P-LNW", "work_record_id": "WR-WAL-01",
     "note": "另一已核合格工项（围墙）的独立付款单"},
    {"request_id": "PR-003", "proposal_id": "P-PAV", "work_record_id": "WR-PAV-01",
     "note": "路面修补虽已验收，但提案未获过半"},
    {"request_id": "PR-004", "proposal_id": "P-LNW", "work_record_id": "WR-NLT-01",
     "note": "夜灯已施工但验收尚未完成"},
]
dump_json(DATA / "requests.json", {"requests": requests})

# ------------------------------------------------- late alternative --------
late_package = {
    "proposal_id": "P-LNW",
    "revision": "rev-2",
    "amends": "P-LNW@rev-1",
    "title": "左排水替代明细（封票后到达，同提案号修订版）",
    "arrived_at": "2026-11-26T09:00:00+08:00",
    "source": "城东排水工程队按公示公开条件提交的替代明细（虚构）",
    "lines": [
        {"item_code": "DRN", "role": "drainage", "detail_id": "DRN-ALT",
         "detail_name": "排水替代明细（左线范围内优化走线，同管径等级）",
         "amount_quota": 4050, "unit": "米",
         "condition_tags": ["PUB-DRN-SPEC-A", "PUB-DRN-SPEC-B"]},
        {"item_code": "NLT", "role": "night_light", "detail_id": "NLT-STD",
         "detail_name": "LED 夜灯 30 盏（不变）", "amount_quota": 1500,
         "unit": "盏", "condition_tags": []},
        {"item_code": "WAL", "role": "wall_repair", "detail_id": "WAL-STD",
         "detail_name": "沿街围墙修缮 50 米（不变）", "amount_quota": 1800,
         "unit": "米", "condition_tags": []},
    ],
    "total_quota": 7350,
    "cap_comparison": {
        "drainage_line_original_quota": 4200,
        "drainage_alt_quota": 4050,
        "package_original_total": 7500,
        "package_alt_total": 7350,
        "round_cap": 10000,
        "within_all_caps": True,
    },
    "prerequisite_codes": ["PRE-1", "PRE-2", "PRE-4", "PRE-6"],
}
dump_json(DATA / "late_alternative.json", {
    "import_kind": "late_alternative",
    "arrived_after_seal": "2026-11-25T18:00:00+08:00",
    "before_construction": True,
    "package": late_package,
})

# ------------------------------------------------------------- ballots -----
def make_ballot(bid: str, gid: str, gname: str, signed_at: str, kind: str,
                consent: dict, endorsement: str, extra: dict | None = None) -> dict:
    b = {
        "ballot_id": bid,
        "group_id": gid,
        "group_name": gname,
        "signed_at": signed_at,
        "seal_round_id": ROUND_ID,
        "kind": kind,
        "endorsement": endorsement,
        "consent": consent,
    }
    if extra:
        b.update(extra)
    b["signature"] = sign_payload(BALLOT_KEY, {k: v for k, v in b.items() if k != "signature"})
    return b


DIRECT_LNW = {"mode": "exact_package", "proposal_id": "P-LNW", "revision": "rev-1"}
BOUNDARY_COMBO = {
    "mode": "scope", "boundary_id": "B-COMBO-LNW",
    "required_roles": ["drainage", "night_light", "wall_repair"],
    "exclusive_roles": ["drainage"],
    "line_caps": {"drainage": 4200, "night_light": 1500, "wall_repair": 1800},
    "package_cap": 7500,
    "must_meet_tags": ["PUB-DRN-SPEC-A"],
    "allow_substitution": True,
    "boundary_text": "同意排水+夜灯+围墙同包成套；排水明细可在公示条件与上述额度边界内替代",
}
DIRECT_R = {"mode": "exact_package", "proposal_id": "P-R", "revision": "rev-1"}
BOUNDARY_R = {
    "mode": "scope", "boundary_id": "B-R-ONLY",
    "required_roles": ["drainage"],
    "exclusive_roles": ["drainage"],
    "line_caps": {"drainage": 3600},
    "package_cap": 3600,
    "must_meet_tags": ["PUB-DRN-SPEC-A"],
    "allow_substitution": True,
    "boundary_text": "只接受右排水；右线明细在 3600 上限与公示条件内可保留替代范围",
}
DIRECT_PAV = {"mode": "exact_package", "proposal_id": "P-PAV", "revision": "rev-1"}
DIRECT_CAM = {"mode": "exact_package", "proposal_id": "P-CAM", "revision": "rev-1"}
DIRECT_GRN = {"mode": "exact_package", "proposal_id": "P-GRN", "revision": "rev-1"}
BOUNDARY_PAV = {
    "mode": "scope", "boundary_id": "B-PAV",
    "required_roles": ["paving"],
    "exclusive_roles": [],
    "line_caps": {"paving": 1200},
    "package_cap": 1200,
    "must_meet_tags": [],
    "allow_substitution": True,
    "boundary_text": "路面修补按实收面积结算，单价与总额不超公示额度即可",
}

groups = [
    ("G01", "东街第一住户组"), ("G02", "东街第二住户组"), ("G03", "东街第三住户组"),
    ("G04", "中街第一院落组"), ("G05", "中街第二院落组"), ("G06", "西街第一住户组"),
    ("G07", "西街第二住户组"), ("G08", "临街餐饮商户组"), ("G09", "临街零售商户组"),
    ("G10", "社区议事代表一组"), ("G11", "社区议事代表二组（关键第11票）"),
    ("G12", "南巷住户组"), ("G13", "南巷商户组"), ("G14", "右岸院落组"),
    ("G15", "排水下游住户组"), ("G16", "街面养护志愿组"), ("G17", "安防关切组"),
    ("G18", "绿化志愿组"), ("G19", "右线工程监督组"), ("G20", "铺装质量小组"),
]
ballots: list[dict] = []
# V01-V07: direct signatures on the published L+N+W package
for i in range(1, 8):
    gid, gname = groups[i - 1]
    ballots.append(make_ballot(
        f"V{i:02d}", gid, gname, f"2026-11-{20 + i:02d}T19:00:00+08:00",
        "direct_package", DIRECT_LNW,
        f"{gname}：直签已公布整包 P-LNW（左排水加夜灯，含围墙修缮额度），同意成套通过。"))
# V08-V11: conditional scope votes carrying the explicit alternative boundary
for j, i in enumerate(range(8, 12)):
    gid, gname = groups[i - 1]
    ballots.append(make_ballot(
        f"V{i:02d}", gid, gname, f"2026-11-{22 + j:02d}T20:30:00+08:00",
        "conditional_scope", BOUNDARY_COMBO,
        f"{gname}：同意左排水加夜灯的成套方向，并明写保留边界内替代范围（B-COMBO-LNW）。"))
# V12-V15: only accept right drainage
for k, i in enumerate(range(12, 16)):
    gid, gname = groups[i - 1]
    ballots.append(make_ballot(
        f"V{i:02d}", gid, gname, f"2026-11-{21 + k:02d}T18:00:00+08:00",
        "direct_package", DIRECT_R,
        f"{gname}：只接受右排水方案 P-R，不接受左线组合。"))
# V16 PAV direct, V17 CAM direct, V18 GRN direct
for i, consent, text in [
    (16, DIRECT_PAV, "街面养护志愿组：赞成路面修补单包 P-PAV。"),
    (17, DIRECT_CAM, "安防关切组：赞成监控补强单包 P-CAM。"),
    (18, DIRECT_GRN, "绿化志愿组：赞成绿化补植单包 P-GRN。"),
]:
    gid, gname = groups[i - 1]
    ballots.append(make_ballot(f"V{i:02d}", gid, gname, "2026-11-23T12:00:00+08:00",
                               "direct_package", consent, text))
# V19: conditional right-drainage boundary
gid, gname = groups[18]
ballots.append(make_ballot("V19", gid, gname, "2026-11-24T09:30:00+08:00",
                           "conditional_scope", BOUNDARY_R,
                           f"{gname}：只接受右排水，并保留 3600 上限与公示条件内的替代范围。"))
# V20: conditional paving scope
gid, gname = groups[19]
ballots.append(make_ballot("V20", gid, gname, "2026-11-24T10:00:00+08:00",
                           "conditional_scope", BOUNDARY_PAV,
                           f"{gname}：赞成路面修补，允许按实收工作量与公示单价在 1200 额度内结算。"))

assert len(ballots) == 20
dump_json(DATA / "ballots.json", {
    "round_id": ROUND_ID,
    "sealed_at": round_cfg["sealed_at"],
    "note": "封票前二十张有效签名票；V01-V07 直签 P-LNW@rev-1；V08-V11 条件边界票；V12-V15 直签 P-R；V16-V18 单包直签；V19/V20 条件票",
    "ballots": ballots,
})

# --------------------------------------------- importable new vote (V21) ---
new_vote = make_ballot(
    "V21", "G01", "东街第一住户组（封票后补签）", "2026-11-27T20:00:00+08:00",
    "conditional_scope",
    {
        "mode": "scope", "boundary_id": "B-COMBO-LNW-REV2-CONFIRM",
        "required_roles": ["drainage", "night_light", "wall_repair"],
        "exclusive_roles": ["drainage"],
        "line_caps": {"drainage": 4200, "night_light": 1500, "wall_repair": 1800},
        "package_cap": 7500,
        "must_meet_tags": ["PUB-DRN-SPEC-A", "PUB-DRN-SPEC-B"],
        "allow_substitution": True,
        "boundary_text": "对封票后到达、不超原上限且满足公示条件的排水替代明细予以补签确认；仍须排水+夜灯+围墙同包成套。",
    },
    "封票后新投票（可导入）：以通用角色/额度/条件边界确认替代修订版 P-LNW@rev-2，不引用任何写死的方案 ID。",
    extra={"post_seal_supplement": True, "supplements_ballot": "V01",
           "import_event": "post_seal_new_vote_2184"},
)
dump_json(IMPORT / "new_vote.json", {
    "import_kind": "ballot",
    "import_event": "post_seal_new_vote_2184",
    "encoding": "utf-8",
    "ballot": new_vote,
})

new_acceptance = {
    "import_kind": "work_record",
    "import_event": "post_seal_new_acceptance_2184",
    "work_record": {
        "work_record_id": "WR-DRN-ALT-01",
        "item_code": "DRN",
        "detail_id": "DRN-ALT",
        "proposal_id": "P-LNW",
        "payee_no": "PAYEE-001",
        "received_qty": 135,
        "unit": "米",
        "unit_price": 30,
        "amount": 4050,
        "price_basis": "替代明细公示单价 30 CU/米；135 米 x 30 = 4050，不超 DRN 原额度 4200",
        "measured_at": "2026-12-02T15:30:00+08:00",
        "acceptance": {
            "acceptance_id": "ACC-DRN-ALT-01",
            "status": "accepted",
            "accepted_at": "2026-12-03T11:00:00+08:00",
            "acceptance_deadline": "2026-12-10T23:59:59+08:00",
            "inspector": "街坊联合会验收组（虚构）",
            "note": "替代明细现场实收 135 米，验收合格且在时限内；满足 PUB-DRN-SPEC-A/B",
        },
    },
}
dump_json(IMPORT / "new_acceptance.json", new_acceptance)

print("fixtures written to", DATA)
print("ballots:", len(ballots), "| new vote V21 + new acceptance WR-DRN-ALT-01 written")
