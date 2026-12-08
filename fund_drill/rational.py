"""Exact rational helpers for the default-fund drill platform."""
from fractions import Fraction
import json
from typing import Any


def Q(value: Any) -> Fraction:
    """Convert an int, decimal string, fraction string, or Fraction to Fraction."""
    if isinstance(value, Fraction):
        return value
    if value is None:
        raise ValueError("amount is required")
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, float):
        return Fraction(value).limit_denominator(10**12)
    if isinstance(value, str):
        return Fraction(value.strip().replace(" ", ""))
    return Fraction(value)


def fmt(value: Any) -> str:
    """Canonical exact display: integer when possible, otherwise p/q."""
    f = Q(value)
    return str(f.numerator) if f.denominator == 1 else f"{f.numerator}/{f.denominator}"


def decimal(value: Any, places: int = 6) -> str:
    f = Q(value)
    return f"{float(f):.{places}f}".rstrip("0").rstrip(".")


def jsonable(obj: Any) -> Any:
    if isinstance(obj, Fraction):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [jsonable(v) for v in obj]
    return obj


def dumps(obj: Any, indent: int = 2) -> str:
    return json.dumps(jsonable(obj), ensure_ascii=False, indent=indent)


def dump_json(path: str, obj: Any) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(dumps(obj) + "\n")


def load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)
