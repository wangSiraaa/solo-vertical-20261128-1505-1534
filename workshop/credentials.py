"""匿名工料券（合成凭据）。

凭据只携带柜面必需的四样东西：料类、截止、本期一次性标记、可选的绑定站点；
外加期次与本地签认。刻意不含姓名、不含跨期统一识别号。

同一张资格可以多次打印，每次“印出的串号”(print_sn) 不同，但扫码后规范化出的
canonical marker 永远相同——兑销去重只认 marker，不认纸面串号。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .util import (
    Home,
    WorkshopError,
    append_jsonl,
    gen_id,
    now_iso,
    read_json,
    read_text_retry,
    sign_body,
    verify_signature,
)

CRED_KIND = "WORKSHOP_CRED_V1"

REQUIRED_FIELDS = ("kind", "marker", "period", "material", "deadline", "sig")


def build_credential(
    *,
    home: Home,
    marker: str,
    period_id: str,
    period_label: str,
    material: str,
    material_name: str,
    deadline: str,
    bind_station: str | None = None,
    offline: bool = False,
    issued_at: str | None = None,
) -> dict[str, Any]:
    body = {
        "kind": CRED_KIND,
        "marker": marker,
        "period": period_id,
        "period_label": period_label,
        "material": material,
        "material_name": material_name,
        "deadline": deadline,
        "bind_station": bind_station,
        "offline": bool(offline),
        "cred_id": gen_id("CRD", 5),
        "issued_at": issued_at or now_iso(),
    }
    key = home.key_file("association").read_text(encoding="utf-8").strip()
    body["sig"] = sign_body(key, body)
    return body


def parse_credential_text(text: str) -> dict[str, Any]:
    """解析凭据信封 JSON 或带 @@CRED@@ 载荷的打印票文本。"""
    if "@@CRED@@" in text:
        blob = text.split("@@CRED@@", 1)[1].strip()
        try:
            # 载荷是单行紧凑 JSON，后面可能还有票面装饰线；raw_decode 只取开头的 JSON。
            obj, _end = json.JSONDecoder().raw_decode(blob)
            if not isinstance(obj, dict):
                raise ValueError("载荷不是 JSON 对象")
            return obj
        except (json.JSONDecodeError, ValueError) as exc:
            raise WorkshopError("E_BAD_TICKET", f"打印票里的凭据载荷无法解析：{exc}") from exc
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        raise WorkshopError("E_BAD_CREDENTIAL", f"凭据内容不是合法 JSON：{exc}") from exc
    if not isinstance(obj, dict):
        raise WorkshopError("E_BAD_CREDENTIAL", "凭据内容不是 JSON 对象")
    return obj


def load_credential_file(path: str | Path) -> dict[str, Any]:
    """读取凭据；也兼容打印票文本（@@CRED@@ 之后嵌入的信封 JSON）。"""
    return parse_credential_text(read_text_retry(path))


def verify_credential(home: Home, cred: dict[str, Any]) -> None:
    """用协会本地签认密钥核验凭据本身，且结构完整。"""
    for field in REQUIRED_FIELDS:
        if field not in cred:
            raise WorkshopError("E_BAD_CREDENTIAL", f"凭据缺少字段 {field}，不是签发簿生成的合规票")
    if cred.get("kind") != CRED_KIND:
        raise WorkshopError("E_BAD_CREDENTIAL", "凭据类型标记不符，拒绝自报票")
    sig = cred.get("sig", "")
    body = {k: v for k, v in cred.items() if k != "sig"}
    key_path = home.key_file("association")
    if not key_path.exists():
        raise WorkshopError("E_NO_KEY", "协会签认密钥不存在，请先 init")
    key = key_path.read_text(encoding="utf-8").strip()
    if not verify_signature(key, body, sig):
        raise WorkshopError(
            "E_BAD_SIGNATURE",
            "凭据本地签认核验失败：可能是伪造、抄录改动或非签发簿生成",
        )


def next_print_sn(home: Home, station: str, date_str: str) -> str:
    counters_path = home.counters_file
    counters = read_json(counters_path, default={}) if counters_path.exists() else {}
    key = f"print_seq_{station}_{date_str}"
    seq = int(counters.get(key, 0)) + 1
    counters[key] = seq
    from .util import atomic_write_json

    atomic_write_json(counters_path, counters)
    return f"PSN-{station}-{date_str.replace('-', '')}-{seq:04d}"


def render_printed_ticket(
    home: Home,
    cred: dict[str, Any],
    *,
    station: str,
    print_sn: str,
    date_str: str,
) -> Path:
    from .util import STATION_NAMES, atomic_write_text

    station_name = STATION_NAMES.get(station, station)
    binding = cred.get("bind_station")
    if binding:
        bind_text = f"预先绑定领用站：{STATION_NAMES.get(binding, binding)}（{'离线专用券' if cred.get('offline') else '站绑券'}）"
    else:
        bind_text = "通用领取（两站联账后任一站可核兑）"
    envelope = json.dumps(cred, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    ticket = f"""============================================================
 学徒工坊 · 练习链领料柜  |  合成演练工料券（本地签认）
------------------------------------------------------------
 柜面印出串号 PRINT_SN : {print_sn}
 本期一次性标记 MARKER  : {cred['marker']}
 申领期 PERIOD         : {cred['period']} {cred.get('period_label', '')}
 料类 MATERIAL         : {cred['material']} {cred.get('material_name', '')}
 截止 DEADLINE         : {cred['deadline']}
 {bind_text}
 核验方式              : 柜面入口核验协会签发簿（链上 ISSUE 块）
 隐私声明              : 本票无姓名、无跨期识别号；去重只认 MARKER
============================================================
 扫码/读票载荷（同一资格无论印多少次，MARKER 不变）：
@@CRED@@
{envelope}
============================================================
"""
    out = home.tickets_dir / f"print_{print_sn}.txt"
    atomic_write_text(out, ticket)
    append_jsonl(
        home.root / "prints.jsonl",
        {
            "print_sn": print_sn,
            "marker": cred["marker"],
            "cred_id": cred.get("cred_id"),
            "station": station,
            "date": date_str,
            "ticket_file": str(out),
            "ts": now_iso(),
        },
    )
    return out
