"""站点自管的柜位与料盒：当天是否开放某类柜位、盒编号、真正交接。

链簿不管物理库存；这里是柜员/库管的柜账。每一次划盒都写 cabinet_events.jsonl，
留下“柜门开启 → 料盒划走”的实物交接痕迹。
"""
from __future__ import annotations

from typing import Any

from .util import (
    Home,
    WorkshopError,
    append_jsonl,
    atomic_write_json,
    now_iso,
    read_json,
)

DEFAULT_CATALOG: dict[str, Any] = {
    "materials": {
        "BOARD": {"name": "板材练习盒", "unit": "盒", "desc": "木工/板材练习料盒"},
        "ELEC": {"name": "电工练习料盒", "unit": "盒", "desc": "电工基础练习元器件套件"},
    }
}


def load_catalog(home: Home) -> dict[str, Any]:
    if not home.catalog_file.exists():
        atomic_write_json(home.catalog_file, DEFAULT_CATALOG)
    return read_json(home.catalog_file)


def material_name(home: Home, code: str) -> str:
    cat = load_catalog(home)
    mat = cat.get("materials", {}).get(code)
    if not mat:
        raise WorkshopError("E_UNKNOWN_MATERIAL", f"料类 {code} 不在料目表中")
    return mat["name"]


def load_inventory(home: Home) -> dict[str, Any]:
    return read_json(home.inventory_file, default={"slots": []})


def save_inventory(home: Home, inv: dict[str, Any]) -> None:
    atomic_write_json(home.inventory_file, inv)


def find_slot(
    inv: dict[str, Any], station: str, material: str, date_str: str, *, only_open: bool = True
) -> dict[str, Any] | None:
    for slot in inv.get("slots", []):
        if (
            slot.get("station") == station
            and slot.get("material") == material
            and slot.get("date") == date_str
            and (not only_open or slot.get("open"))
        ):
            return slot
    return None


def find_slot_by_id(inv: dict[str, Any], slot_id: str) -> dict[str, Any] | None:
    for slot in inv.get("slots", []):
        if slot.get("slot_id") == slot_id:
            return slot
    return None


def ensure_slot(
    home: Home, *, station: str, material: str, slot_id: str, date_str: str, open_: bool = True
) -> dict[str, Any]:
    inv = load_inventory(home)
    slot = find_slot_by_id(inv, slot_id)
    if slot is None:
        slot = {
            "slot_id": slot_id,
            "station": station,
            "material": material,
            "date": date_str,
            "open": open_,
            "boxes": [],
        }
        inv.setdefault("slots", []).append(slot)
    else:
        slot["station"] = station
        slot["material"] = material
        slot["date"] = date_str
        slot["open"] = open_
    save_inventory(home, inv)
    append_cabinet_event(
        home,
        station,
        {"event": "SLOT_ENSURE", "slot_id": slot_id, "material": material, "open": open_, "ts": now_iso()},
        actor="keeper",
    )
    return slot


def add_box(home: Home, slot_id: str, box_id: str) -> dict[str, Any]:
    inv = load_inventory(home)
    slot = find_slot_by_id(inv, slot_id)
    if slot is None:
        raise WorkshopError("E_NO_SLOT", f"柜位 {slot_id} 不存在")
    if any(b["box_id"] == box_id for b in slot.get("boxes", [])):
        raise WorkshopError("E_BOX_EXISTS", f"料盒 {box_id} 已在柜位 {slot_id} 中")
    box = {"box_id": box_id, "status": "READY", "added_ts": now_iso()}
    slot.setdefault("boxes", []).append(box)
    save_inventory(home, inv)
    append_cabinet_event(
        home,
        slot["station"],
        {
            "event": "BOX_STOCK_IN",
            "slot_id": slot_id,
            "box_id": box_id,
            "status": "READY",
            "ts": now_iso(),
        },
        actor="keeper",
    )
    return box


def set_slot_open(home: Home, slot_id: str, open_: bool) -> dict[str, Any]:
    inv = load_inventory(home)
    slot = find_slot_by_id(inv, slot_id)
    if slot is None:
        raise WorkshopError("E_NO_SLOT", f"柜位 {slot_id} 不存在")
    slot["open"] = open_
    save_inventory(home, inv)
    append_cabinet_event(
        home,
        slot["station"],
        {
            "event": "SLOT_OPEN_CHANGE",
            "slot_id": slot_id,
            "open": open_,
            "ts": now_iso(),
        },
        actor="keeper",
    )
    return slot


def set_duty_ready_count(
    home: Home, *, station: str, material: str, date_str: str, ready_count: int
) -> dict[str, Any]:
    """库管调整“当班库存”：把该站该类当天柜位的 READY 盒数调到指定值。

    调减时多余的 READY 盒标记为 WITHDRAWN（退回后仓/本班不开放），
    已 TAKEN 的盒子不动——交接痕迹不可抹。
    """
    inv = load_inventory(home)
    slot = find_slot(inv, station, material, date_str, only_open=False)
    if slot is None:
        raise WorkshopError("E_NO_SLOT", f"{station} 站 {date_str} 没有 {material} 柜位")
    if not slot.get("open"):
        slot["open"] = True
    ready = [b for b in slot["boxes"] if b.get("status") == "READY"]
    if ready_count > len(ready):
        raise WorkshopError(
            "E_STOCK_TOO_MANY",
            f"现有 READY 盒 {len(ready)}，无法把当班库存调到 {ready_count}（如需补货请用 box add）",
        )
    withdrawn: list[str] = []
    for box in ready[ready_count:]:
        box["status"] = "WITHDRAWN"
        box["withdrawn_ts"] = now_iso()
        box["withdraw_reason"] = "库管调整当班库存"
        withdrawn.append(box["box_id"])
    save_inventory(home, inv)
    append_cabinet_event(
        home,
        station,
        {
            "event": "DUTY_STOCK_ADJUST",
            "slot_id": slot["slot_id"],
            "material": material,
            "ready_count": ready_count,
            "withdrawn_boxes": withdrawn,
            "ts": now_iso(),
        },
        actor="keeper",
    )
    return {"slot_id": slot["slot_id"], "ready_count": ready_count, "withdrawn": withdrawn}


def pick_ready_box(
    home: Home, *, station: str, material: str, date_str: str, box_id: str | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """返回 (slot, box)；无可用盒时给出门槛清晰的业务错误。"""
    inv = load_inventory(home)
    slot = find_slot(inv, station, material, date_str, only_open=True)
    if slot is None:
        raise WorkshopError(
            "E_SLOT_CLOSED",
            f"{station} 站今天没有开放 {material} 类柜位（或柜位未建立）",
        )
    ready_boxes = [b for b in slot.get("boxes", []) if b.get("status") == "READY"]
    if box_id is not None:
        box = next((b for b in slot.get("boxes", []) if b["box_id"] == box_id), None)
        if box is None:
            raise WorkshopError("E_NO_BOX", f"柜位 {slot['slot_id']} 中查无料盒 {box_id}")
        if box.get("status") != "READY":
            raise WorkshopError(
                "E_BOX_NOT_READY",
                f"料盒 {box_id} 当前状态是 {box.get('status')}，不能再划走",
            )
        return slot, box
    if not ready_boxes:
        raise WorkshopError(
            "E_NO_BOX",
            f"{station} 站 {material} 柜位 {slot['slot_id']} 当班可用料盒为 0（可登记欠料）",
        )
    return slot, ready_boxes[0]


def dispense_box(
    home: Home,
    *,
    station: str,
    slot: dict[str, Any],
    box: dict[str, Any],
    receipt_no: str,
    marker: str,
    ts: str,
) -> dict[str, Any]:
    """真正的交接：柜门解锁、料盒划走、盒状态置 TAKEN，并写柜面事件。"""
    inv = load_inventory(home)
    target_slot = find_slot_by_id(inv, slot["slot_id"])
    target_box = next(b for b in target_slot["boxes"] if b["box_id"] == box["box_id"])
    target_box["status"] = "TAKEN"
    target_box["taken_ts"] = ts
    target_box["taken_receipt"] = receipt_no
    target_box["taken_marker"] = marker
    save_inventory(home, inv)
    event = {
        "event": "BOX_DISPENSED",
        "station": station,
        "slot_id": slot["slot_id"],
        "material": slot["material"],
        "box_id": box["box_id"],
        "receipt_no": receipt_no,
        "marker": marker,
        "door": "UNLOCKED",
        "motion": "SLID_OUT_FROM_CABINET",
        "ts": ts,
    }
    append_cabinet_event(home, station, event, actor=f"station_{station}")
    return event


def append_cabinet_event(home: Home, station: str, event: dict[str, Any], *, actor: str) -> None:
    event = dict(event)
    event.setdefault("actor", actor)
    append_jsonl(home.station_cabinet_log(station), event)


def cabinet_status(home: Home, station: str | None = None) -> list[dict[str, Any]]:
    inv = load_inventory(home)
    rows: list[dict[str, Any]] = []
    for slot in inv.get("slots", []):
        if station and slot.get("station") != station:
            continue
        rows.append(
            {
                "station": slot["station"],
                "slot_id": slot["slot_id"],
                "material": slot["material"],
                "date": slot["date"],
                "open": bool(slot.get("open")),
                "boxes": [
                    {
                        "box_id": b["box_id"],
                        "status": b.get("status"),
                        "taken_receipt": b.get("taken_receipt"),
                        "taken_marker": b.get("taken_marker"),
                    }
                    for b in slot.get("boxes", [])
                ],
            }
        )
    return rows
