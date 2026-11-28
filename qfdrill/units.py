"""货币单位工具。所有金额在内部一律以“微单位”(micro)整数保存。

1.000000 货币单位 = 1_000_000 micro。

只使用整数运算，保证演练可复算、无浮点误差。
"""

from decimal import Decimal

UM = 1_000_000  # micro per currency unit


def to_micro(text: str) -> int:
    """把 "4.0" 之类的人类可读金额解析成微单位整数（必须恰好整除）。"""
    d = Decimal(text)
    scaled = d * UM
    if scaled != scaled.to_integral_value():
        raise ValueError(f"金额 {text} 超过最小货币单位精度")
    return int(scaled)


def fmt(micro: int, places: int = 6) -> str:
    """把微单位整数显示为定点字符串，便于阅读与核对。"""
    sign = "-" if micro < 0 else ""
    micro = abs(micro)
    whole, frac = divmod(micro, UM)
    if places == 0:
        return f"{sign}{whole}"
    frac_s = str(frac).rjust(6, "0")[:places]
    return f"{sign}{whole}.{frac_s}"


def fmt_signed(micro: int, places: int = 6) -> str:
    return ("+" if micro >= 0 else "") + fmt(micro, places)
