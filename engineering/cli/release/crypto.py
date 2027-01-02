"""D01 发行锁签名原语：纯标准库 RSA PKCS#1 v1.5（SHA-256）。

只用于可核对发行锁的签名与验签；正式生产信任根由独立发行流程接入，
本模块不包含任何真实私钥或生产凭据。
"""
from __future__ import annotations

import base64
import hashlib

ALGORITHM = "RS256-PKCS1v1.5-SHA256"
# SHA-256 DigestInfo 前缀（RFC 8017 EMSA-PKCS1-v1_5）
_SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


class ReleaseCryptoError(ValueError):
    """签名或验签失败。"""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _int_from_hex(value: str) -> int:
    if not isinstance(value, str) or not value:
        raise ReleaseCryptoError("KEY_INVALID", "密钥参数缺失")
    try:
        return int(value, 16)
    except ValueError as exc:
        raise ReleaseCryptoError("KEY_INVALID", "密钥参数不是有效十六进制") from exc


def _emsa_pkcs1_v15_sha256(message: bytes, key_bytes: int) -> bytes:
    digest_info = _SHA256_PREFIX + hashlib.sha256(message).digest()
    padding_len = key_bytes - len(digest_info) - 3
    if padding_len < 8:
        raise ReleaseCryptoError("KEY_INVALID", "RSA 密钥长度不足")
    return b"\x00\x01" + (b"\xff" * padding_len) + b"\x00" + digest_info


def sign_bytes(message: bytes, private_key: dict) -> str:
    """使用合成或受控私钥签名，返回 base64url 编码签名。"""
    if private_key.get("algorithm") != ALGORITHM:
        raise ReleaseCryptoError("KEY_INVALID", "不支持的签名算法")
    n = _int_from_hex(private_key.get("n"))
    d = _int_from_hex(private_key.get("d"))
    key_bytes = (n.bit_length() + 7) // 8
    em = _emsa_pkcs1_v15_sha256(message, key_bytes)
    m = int.from_bytes(em, "big")
    if m >= n:
        raise ReleaseCryptoError("KEY_INVALID", "签名块超出模数范围")
    signature = pow(m, d, n).to_bytes(key_bytes, "big")
    return base64.urlsafe_b64encode(signature).rstrip(b"=").decode("ascii")


def verify_bytes(message: bytes, signature: str, public_key: dict) -> bool:
    """使用公钥验签；任何格式错误返回 False。"""
    if public_key.get("algorithm") != ALGORITHM:
        return False
    try:
        n = _int_from_hex(public_key.get("n"))
        e = _int_from_hex(public_key.get("e"))
        key_bytes = (n.bit_length() + 7) // 8
        padded = signature + "=" * (-len(signature) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        if len(raw) != key_bytes:
            return False
        s = int.from_bytes(raw, "big")
        if s >= n:
            return False
        em = pow(s, e, n).to_bytes(key_bytes, "big")
        expected = _emsa_pkcs1_v15_sha256(message, key_bytes)
        return em == expected
    except (ValueError, TypeError, ReleaseCryptoError):
        return False
