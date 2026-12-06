"""学徒工坊 · 本机练习链领料账 —— 基础工具。

只使用 Python 标准库。所有“签认”都是本机练习用的 HMAC-SHA256 本地签认：
持有对应角色密钥文件的程序才能生成有效签名，不涉及网络、不依赖第三方服务。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

# 让被管道捕获时中文输出也稳定为 UTF-8。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass

GENESIS_PREV_HASH = "0" * 64


class WorkshopError(Exception):
    """业务拒绝。code 是稳定的机器可读错误码，message 是给柜员看的中文说明。"""

    def __init__(self, code: str, message: str, *, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


def repo_root() -> Path:
    """仓库根目录（本文件位于 <root>/workshop/util.py）。"""
    return Path(__file__).resolve().parent.parent


def default_home() -> Path:
    return Path(os.environ.get("WORKSHOP_HOME") or (repo_root() / "workshop_data"))


def now_dt() -> datetime:
    """当前演练时钟。

    演示脚本通过 WORKSHOP_NOW 注入固定时间（如 2026-12-04T14:00:00+08:00），
    使整段剧情可重复；未设置时使用本机真实时间（带时区）。
    """
    raw = os.environ.get("WORKSHOP_NOW")
    if raw:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    return datetime.now().astimezone()


def now_iso() -> str:
    return now_dt().isoformat(timespec="seconds")


def today_str() -> str:
    return now_dt().date().isoformat()


def parse_iso(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def canonical(obj: Any) -> bytes:
    """确定性序列化：键排序、无空白、不转义中文。用于哈希与签认。"""
    return json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def hash_canonical(obj: Any) -> str:
    return sha256_hex(canonical(obj))


def new_key_hex() -> str:
    return secrets.token_hex(32)


def sign_body(key_hex: str, body: Any) -> str:
    """对规范化内容做 HMAC-SHA256，返回 hex。"""
    return hmac.new(bytes.fromhex(key_hex), canonical(body), hashlib.sha256).hexdigest()


def verify_signature(key_hex: str, body: Any, signature_hex: str) -> bool:
    if not key_hex or not signature_hex:
        return False
    try:
        expected = sign_body(key_hex, body)
    except Exception:
        return False
    return hmac.compare_digest(expected, signature_hex)


def gen_id(prefix: str, nbytes: int = 4) -> str:
    return f"{prefix}-{secrets.token_hex(nbytes).upper()}"


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def atomic_write_json(path: Path, obj: Any) -> None:
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False) + "\n")


def read_text_retry(path: str | Path, *, attempts: int = 8, delay: float = 0.05) -> str:
    """读文本；对本机环境里偶发的瞬时 EACCES（安全代理/索引器/沙箱文件代理）做短重试。

    账册文件属主与进程相同、权限正常时一次成功；重试总预算约 0.3s，
    若持续无权限则把最后一个 PermissionError 原样抛出。
    """
    p = Path(path)
    last: PermissionError | None = None
    for i in range(attempts):
        try:
            return p.read_text(encoding="utf-8")
        except PermissionError as exc:  # pragma: no cover - 环境相关
            last = exc
            time.sleep(delay * (i + 1))
    assert last is not None
    raise last


def read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        if default is not None:
            return default
        raise FileNotFoundError(str(path))
    return json.loads(read_text_retry(path))


def append_jsonl(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False, sort_keys=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    text = read_text_retry(path)
    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise WorkshopError(
                "E_LEDGER_CORRUPT", f"账本行 {path.name}:{lineno} 不是合法 JSON：{exc}"
            ) from exc
    return rows


def write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    """整体重写 JSONL（仅用于快照复制等可重建文件）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=False) + "\n")


def mask_marker(marker: str) -> str:
    """回执/屏幕上可部分掩码标记？这里保留完整标记——它本身是本期随机一次性标记，
    不是身份号；查询消耗必须靠它。仅用于日志里的次要展示。"""
    return marker


@dataclass(frozen=True)
class Home:
    """一个演练账套的全部本机路径。"""

    root: Path

    @classmethod
    def resolve(cls, home: str | Path | None = None) -> "Home":
        return cls(Path(home or os.environ.get("WORKSHOP_HOME") or default_home()).resolve())

    # 目录
    @property
    def keys_dir(self) -> Path:
        return self.root / "keys"

    @property
    def chain_dir(self) -> Path:
        return self.root / "chain"

    @property
    def chain_blocks(self) -> Path:
        return self.chain_dir / "blocks.jsonl"

    @property
    def private_dir(self) -> Path:
        return self.root / "private"

    @property
    def roster_map(self) -> Path:
        """本地发行名单（姓名 ↔ 本期标记）——绝不得进入链或导出。"""
        return self.private_dir / "roster_map.json"

    @property
    def names_file(self) -> Path:
        return self.private_dir / "apprentices.txt"

    @property
    def tickets_dir(self) -> Path:
        return self.root / "tickets"

    @property
    def receipts_dir(self) -> Path:
        return self.root / "receipts"

    @property
    def backorders_dir(self) -> Path:
        return self.root / "backorders"

    @property
    def exports_dir(self) -> Path:
        return self.root / "exports"

    @property
    def reports_dir(self) -> Path:
        return self.root / "reports"

    @property
    def drill_pack_dir(self) -> Path:
        return self.root / "drill_pack"

    @property
    def catalog_file(self) -> Path:
        return self.root / "catalog.json"

    @property
    def inventory_file(self) -> Path:
        return self.root / "inventory.json"

    @property
    def network_file(self) -> Path:
        return self.root / "network.json"

    @property
    def counters_file(self) -> Path:
        return self.root / "counters.json"

    def station_dir(self, station: str) -> Path:
        return self.root / "stations" / station

    def station_state(self, station: str) -> Path:
        return self.station_dir(station) / "state.json"

    def station_receipts(self, station: str) -> Path:
        return self.station_dir(station) / "receipts.jsonl"

    def station_journal(self, station: str) -> Path:
        return self.station_dir(station) / "offline_journal.jsonl"

    def station_deferred(self, station: str) -> Path:
        return self.station_dir(station) / "deferred.jsonl"

    def station_cabinet_log(self, station: str) -> Path:
        return self.station_dir(station) / "cabinet_events.jsonl"

    def station_snapshot(self, station: str) -> Path:
        return self.station_dir(station) / "chain_snapshot.jsonl"

    def sync_state_file(self, station: str) -> Path:
        return self.station_dir(station) / "sync_state.json"

    def conflicts_file(self) -> Path:
        return self.reports_dir / "conflicts.jsonl"

    def key_file(self, actor: str) -> Path:
        return self.keys_dir / f"{actor}.key"

    def ensure_dirs(self) -> None:
        for p in [
            self.root,
            self.keys_dir,
            self.chain_dir,
            self.private_dir,
            self.tickets_dir,
            self.receipts_dir,
            self.backorders_dir,
            self.exports_dir,
            self.reports_dir,
            self.drill_pack_dir,
        ]:
            p.mkdir(parents=True, exist_ok=True)
        for station in ("A", "B"):
            self.station_dir(station).mkdir(parents=True, exist_ok=True)


STATION_NAMES = {"A": "甲站", "B": "乙站"}
ACTOR_FOR_STATION = {"A": "station_A", "B": "station_B"}
STATION_FOR_ACTOR = {"station_A": "A", "station_B": "B"}

MATERIAL_NAMES = {
    "BOARD": "板材练习盒",
    "ELEC": "电工练习料盒",
}
