import json
import re
from dataclasses import fields, is_dataclass
from datetime import date, datetime
from enum import Enum
from typing import Any
from uuid import UUID

from domain.dezimal import Dezimal
from pydantic import BaseModel

_DROPPED_KEYS = {"icon_url", "photo_url"}
# Texts written by the bank, some include the full card number
_BANK_TEXT_KEYS = {"concept", "counterparty", "name", "search"}
_CARD_NUMBER = re.compile(r"(?<![0-9A-Za-z])\d(?:[ -]?\d){12,18}(?![0-9])")


def _passes_luhn(digits: str) -> bool:
    total = 0
    for index, digit in enumerate(reversed(digits)):
        value = int(digit)
        if index % 2:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def mask_card_numbers(text: str) -> str:
    def mask(match: re.Match) -> str:
        digits = re.sub(r"\D", "", match.group())
        return f"*{digits[-4:]}" if _passes_luhn(digits) else match.group()

    return _CARD_NUMBER.sub(mask, text)


def _item(key: Any, value: Any) -> Any:
    item = to_jsonable(value)
    if key in _BANK_TEXT_KEYS and isinstance(item, str):
        return mask_card_numbers(item)
    return item


def _key(value: Any) -> str:
    if isinstance(value, Enum):
        return str(value.value)
    return str(value)


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, (list, dict)) and not value)


def to_jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, Dezimal):
        return float(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, BaseModel):
        return to_jsonable(value.model_dump())
    if is_dataclass(value) and not isinstance(value, type):
        result = {}
        for f in fields(value):
            if f.name in _DROPPED_KEYS:
                continue
            item = _item(f.name, getattr(value, f.name))
            if not _is_empty(item):
                result[f.name] = item
        return result
    if isinstance(value, dict):
        result = {}
        for k, v in value.items():
            if k in _DROPPED_KEYS:
                continue
            item = _item(k, v)
            if not _is_empty(item):
                result[_key(k)] = item
        return result
    if isinstance(value, (list, tuple, set, frozenset)):
        return [to_jsonable(item) for item in value]
    return str(value)


def to_json(value: Any) -> str:
    return json.dumps(to_jsonable(value), ensure_ascii=False, separators=(",", ":"))
