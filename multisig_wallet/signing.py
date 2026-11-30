"""虚构密码学：成员密钥保管与 HMAC-SHA256 确认标签。

教学系统不接真实密钥基础设施。每个成员持有一个对称秘密，确认标签覆盖
政策版本摘要与被签对象，使“谁、按哪版政策、对什么内容同意”可独立验证。
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass

from .canonical import canonical
from .policy import PolicyBook


@dataclass
class KeyStore:
    """成员工作站的秘密保管处（每个工作站只装本成员的钥匙）。"""

    secrets: dict[str, bytes]

    @classmethod
    def teaching_keystore(cls, members: list[str]) -> "KeyStore":
        # 确定性的教学秘密，仅用于复演，绝不是真实密钥
        return cls(
            {m: hashlib.sha256(f"teaching-secret::{m}".encode()).digest()
             for m in members}
        )

    @classmethod
    def for_member(cls, member: str) -> "KeyStore":
        """只装一个成员钥匙的工作站钥匙站。"""
        return cls.teaching_keystore([member])

    @classmethod
    def verification_book(cls, members: list[str]) -> "KeyStore":
        """验签簿：含全部成员的公开验签材料，但 sign() 仍可调用——

        真实体系里这里只放公钥；教学 HMAC 体系下用同一秘密验签，
        语义上标记为“只用于验证他人确认”，工作站的签名能力由成员钥匙站约束。
        """
        return cls.teaching_keystore(members)

    def can_sign(self, member: str) -> bool:
        return member in self.secrets

    def sign(self, member: str, message: bytes) -> str:
        if member not in self.secrets:
            raise KeyError(f"本工作站没有成员 {member} 的钥匙，无法代签")
        return hmac.new(self.secrets[member], message, hashlib.sha256).hexdigest()

    def verify(self, member: str, message: bytes, tag: str) -> bool:
        if member not in self.secrets:
            return False
        expect = self.sign(member, message)
        return hmac.compare_digest(expect, tag)


def seal_message(seal: str, policy: str, book: PolicyBook) -> bytes:
    """封存确认的签名载荷：封存哈希 + 政策版本摘要。"""
    return canonical(
        {"seal": seal, "policy": policy, "policy_hash": book.version_hash(policy)}
    )


def consent_message(consent_body: dict) -> bytes:
    """范围同意的签名载荷（不含 tag/prev_hash）。"""
    body = dict(consent_body)
    body.pop("tag", None)
    body.pop("prev_hash", None)
    return canonical(body)
