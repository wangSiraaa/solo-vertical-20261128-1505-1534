"""政策版本：成员角色权重、阈值与按高度生效的版本切换。

每个政策版本都是不可变快照；政策册（PolicyBook）保留全部历史版本，
于是“这份确认是按哪一版政策签的”“执行高度当前适用哪一版”都能独立追查。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .canonical import digest


@dataclass(frozen=True)
class Policy:
    version: str
    from_height: int
    members: dict[str, int]   # 成员 -> 权重（角色权重；0 或缺席即无角色）
    quorum: int

    def weight_of(self, member: str) -> int:
        return self.members.get(member, 0)

    def is_member(self, member: str) -> bool:
        return self.weight_of(member) > 0

    def snapshot(self) -> dict:
        # members 按成员名排序，保证任何工作站算出的政策摘要逐字节一致
        return {
            "version": self.version,
            "from": self.from_height,
            "members": {m: self.members[m] for m in sorted(self.members)},
            "quorum": self.quorum,
        }


class PolicyBook:
    """保留所有版本的政策册，按链高度回答当前政策。"""

    def __init__(self, versions: list[Policy], funds: dict[str, int]):
        self.versions = sorted(versions, key=lambda p: p.from_height)
        self.funds = dict(funds)

    @classmethod
    def from_fixture(cls, path: str | Path) -> "PolicyBook":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        funds = data.pop("funds")
        versions = [
            Policy(
                version=name,
                from_height=int(body["from"]),
                members={m: int(w) for m, w in body["members"].items()},
                quorum=int(body["quorum"]),
            )
            for name, body in data.items()
        ]
        return cls(versions, funds)

    def at(self, height: int) -> Policy:
        """该高度适用的政策（from_height <= height 的最新一版）。"""
        current = self.versions[0]
        for p in self.versions:
            if p.from_height <= height:
                current = p
            else:
                break
        return current

    def get(self, version: str) -> Policy:
        for p in self.versions:
            if p.version == version:
                return p
        raise KeyError(f"未知政策版本: {version}")

    def all_versions(self) -> list[Policy]:
        return list(self.versions)

    def version_hash(self, version: str) -> str:
        """政策版本自身的摘要，供确认记录绑定，防止政策被偷换。"""
        return digest(self.get(version).snapshot())

    def preview_identity(self, member: str, height: int) -> dict:
        """发起人预览：某成员在指定高度的身份（角色权重与是否在册）。

        对每个历史版本独立给出结论，支持“中途更换成员和阈值”的追查。
        """
        lines = []
        for p in self.versions:
            active = height >= p.from_height
            lines.append(
                {
                    "policy": p.version,
                    "active_at_height": active,
                    "weight": p.weight_of(member),
                    "is_member": p.is_member(member),
                }
            )
        current = self.at(height)
        return {
            "member": member,
            "height": height,
            "current_policy": current.version,
            "current_weight": current.weight_of(member),
            "recognized": current.is_member(member),
            "by_version": lines,
        }
