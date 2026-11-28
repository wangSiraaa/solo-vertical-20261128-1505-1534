"""规范字节编码。

所有链上对象都用同一套自描述长度前缀编码，区块容量即按这些**实际编码字节**
计算（含头部开销，而不是按表项条数估算）。

  u64   无符号 LEB128
  i64   ZigZag 后走 LEB128（增权可以是负数，即减权）
  str   u64 长度 + UTF-8 字节
  bytes u64 长度 + 原始字节
  list  u64 元素个数 + 逐元素编码
"""

from __future__ import annotations


def enc_u64(value: int) -> bytes:
    if value < 0:
        raise ValueError("u64 不能为负")
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def dec_u64(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        if pos >= len(buf):
            raise ValueError("u64 编码被截断")
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            raise ValueError("u64 溢出")


def enc_i64(value: int) -> bytes:
    # ZigZag：0 -> 0, -1 -> 1, 1 -> 2, -2 -> 3 ...
    return enc_u64((value << 1) ^ (value >> 63))


def dec_i64(buf: bytes, pos: int) -> tuple[int, int]:
    unsigned, pos = dec_u64(buf, pos)
    value = (unsigned >> 1) ^ -(unsigned & 1)
    return value, pos


def enc_str(value: str) -> bytes:
    raw = value.encode("utf-8")
    return enc_u64(len(raw)) + raw


def dec_str(buf: bytes, pos: int) -> tuple[str, int]:
    length, pos = dec_u64(buf, pos)
    raw = buf[pos:pos + length]
    if len(raw) != length:
        raise ValueError("str 编码被截断")
    return raw.decode("utf-8"), pos + length


def enc_bytes(value: bytes) -> bytes:
    return enc_u64(len(value)) + value


def dec_bytes(buf: bytes, pos: int) -> tuple[bytes, int]:
    length, pos = dec_u64(buf, pos)
    value = buf[pos:pos + length]
    if len(value) != length:
        raise ValueError("bytes 编码被截断")
    return value, pos + length


def enc_typed_list(items: list[tuple[int, bytes]]) -> bytes:
    """带类型标签的列表：[(tag, payload), ...]。"""
    out = bytearray(enc_u64(len(items)))
    for tag, payload in items:
        out += enc_u64(tag)
        out += payload
    return bytes(out)


def dec_typed_list(buf: bytes, pos: int, decoders: dict[int, object]) -> list:
    count, pos = dec_u64(buf, pos)
    items = []
    for _ in range(count):
        tag, pos = dec_u64(buf, pos)
        if tag not in decoders:
            raise ValueError(f"未知类型标签 {tag}")
        value, pos = decoders[tag](buf, pos)
        items.append(value)
    if pos != len(buf):
        raise ValueError("列表解码后仍有剩余字节")
    return items


def sized(payload: bytes) -> bytes:
    """给一段载荷加长度前缀，形成可独立切分的帧。"""
    return enc_u64(len(payload)) + payload


def open_sized(buf: bytes, pos: int) -> tuple[bytes, int]:
    length, pos = dec_u64(buf, pos)
    payload = buf[pos:pos + length]
    if len(payload) != length:
        raise ValueError("帧被截断")
    return payload, pos + length
