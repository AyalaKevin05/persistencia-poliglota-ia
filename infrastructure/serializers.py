"""Normalización segura de valores SQL (Decimal, date, datetime, UUID, bytes) hacia JSON / NoSQL."""
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any
from uuid import UUID


def normalize_value(val: Any) -> Any:
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float, str)):
        return val
    if isinstance(val, Decimal):
        return int(val) if val == val.to_integral_value() else float(val)
    if isinstance(val, datetime):
        return val.isoformat(sep=" ")
    if isinstance(val, (date, time)):
        return val.isoformat()
    if isinstance(val, UUID):
        return str(val)
    if isinstance(val, (bytes, bytearray, memoryview)):
        try:
            return bytes(val).decode("utf-8")
        except Exception:
            return bytes(val).hex()
    if isinstance(val, (list, tuple)):
        return [normalize_value(x) for x in val]
    if isinstance(val, dict):
        return {str(k): normalize_value(v) for k, v in val.items()}
    return str(val)


def normalize_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{str(k): normalize_value(v) for k, v in row.items()} for row in rows]
