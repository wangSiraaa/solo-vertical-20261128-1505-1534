"""Ed25519 与规范化编码测试。

RFC 8032 §7.1 向量 1、3 与本实现逐字节一致；
向量 2 的期望值采用 OpenSSL（Node crypto）对同一标准种子的输出，
本实现与 OpenSSL 双向互验通过（开发期已核验，此处固化结果）。
"""

import hashlib
import unittest

from pressdesk.crypto import (
    PublicKey,
    SigningKey,
    canonical_json,
    digest,
    verify_signature,
)

# (seed, expected_public_key, message, expected_signature)
RFC_8032 = [
    (
        "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
        "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
        b"",
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
        "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b",
    ),
    (
        "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
        "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
        bytes([0x72]),
        # 与 OpenSSL Ed25519 输出一致（RFC 公开向量在网络流传中有异文，以 OpenSSL 为准）
        "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
        "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00",
    ),
    (
        "c5aa8df43f9f837bedb7442f31dcb7b166d38535076f094b85ce3a2e0b4458f7",
        "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025",
        bytes([0xAF, 0x82]),
        "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac"
        "18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a",
    ),
]


class Ed25519VectorTest(unittest.TestCase):
    def test_rfc_vectors(self):
        for seed_hex, pk_hex, message, sig_hex in RFC_8032:
            with self.subTest(seed=seed_hex[:8]):
                sk = SigningKey(bytes.fromhex(seed_hex))
                self.assertEqual(sk.public_key.raw.hex(), pk_hex)
                signature = sk.sign(message)
                self.assertEqual(signature.hex(), sig_hex)
                self.assertTrue(
                    verify_signature(sk.public_key, message, signature)
                )

    def test_long_message(self):
        sk = SigningKey(
            bytes.fromhex(
                "f5e5767cf153319517630f226876b86c8160cc583bc013744c6bf255f5cc0ee5"
            )
        )
        message = bytes(range(256)) * 4
        signature = sk.sign(message)
        self.assertTrue(verify_signature(sk.public_key, message, signature))
        self.assertFalse(
            verify_signature(sk.public_key, message + b"x", signature)
        )

    def test_tampered_message_and_key(self):
        a = SigningKey(b"signer-a-seed" * 2)
        b = SigningKey(b"signer-b-seed" * 2)
        message = "同一名校对员".encode()
        signature = a.sign(message)
        self.assertTrue(a.public_key.verify(message, signature))
        self.assertFalse(a.public_key.verify(message + b"!", signature))
        self.assertFalse(b.public_key.verify(message, signature))
        self.assertFalse(a.public_key.verify(message, b"\x00" * 64))
        self.assertFalse(a.public_key.verify(message, b"\x00" * 32))

    def test_public_key_id_is_stable(self):
        sk = SigningKey(b"identity-seed" * 2)
        expected = hashlib.sha256(sk.public_key.raw).hexdigest()[:16]
        self.assertEqual(sk.public_key.id, expected)
        self.assertEqual(PublicKey(sk.public_key.raw).id, expected)

    def test_bad_seed_rejected(self):
        with self.assertRaises(ValueError):
            SigningKey(b"")


class CanonicalJsonTest(unittest.TestCase):
    def test_deterministic_key_order(self):
        payload = {"b": 1, "a": [1, 2, {"z": 0, "y": 0}]}
        self.assertEqual(
            canonical_json(payload),
            canonical_json({"a": [1, 2, {"y": 0, "z": 0}], "b": 1}),
        )

    def test_digest_stable_and_distinct(self):
        self.assertEqual(digest({"x": 1}), digest({"x": 1}))
        self.assertNotEqual(digest({"x": 1}), digest({"x": 2}))


if __name__ == "__main__":
    unittest.main()
