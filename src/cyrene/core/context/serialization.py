"""Serialization and clock helpers for context storage."""

from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import json
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from .errors import ContextValueError

Clock = Callable[[], datetime]
_IMMUTABLE_JSON_TYPES = (str, int, float, bool, type(None))
_SCALAR_JSON_TYPES = {str, int, float, bool, type(None)}
_VALUE_ENCODER = json.JSONEncoder(
    ensure_ascii=False,
    allow_nan=False,
    separators=(",", ":"),
).encode
_VALUE_DECODER = json._default_decoder.decode
_FALLBACK_TO_DECODE = object()


def clone_json_value(value: Any) -> Any:
    """Fast deep clone for JSON-shaped structures, falling back to deepcopy."""

    scalars = _SCALAR_JSON_TYPES
    value_type = type(value)
    if value_type in scalars:
        return value
    if value_type is dict:
        try:
            return {
                (key if type(key) is str else clone_json_value(key)): (
                    item if type(item) in scalars else clone_json_value(item)
                )
                for key, item in value.items()
            }
        except RecursionError:
            return deepcopy(value)
    if value_type is list:
        try:
            return [
                item if type(item) in scalars else clone_json_value(item)
                for item in value
            ]
        except RecursionError:
            return deepcopy(value)
    if value_type is tuple:
        try:
            return tuple(
                item if type(item) in scalars else clone_json_value(item)
                for item in value
            )
        except RecursionError:
            return deepcopy(value)
    return deepcopy(value)


def _clone_json_exact(value: Any) -> Any:
    value_type = type(value)
    if (
        value_type is str
        or value_type is int
        or value_type is float
        or value_type is bool
        or value is None
    ):
        return value
    if value_type is dict:
        cloned: dict[str, Any] = {}
        for key, item in value.items():
            if type(key) is not str:
                return _FALLBACK_TO_DECODE
            cloned_item = _clone_json_exact(item)
            if cloned_item is _FALLBACK_TO_DECODE:
                return _FALLBACK_TO_DECODE
            cloned[key] = cloned_item
        return cloned
    if value_type is list or value_type is tuple:
        cloned_list: list[Any] = []
        for item in value:
            cloned_item = _clone_json_exact(item)
            if cloned_item is _FALLBACK_TO_DECODE:
                return _FALLBACK_TO_DECODE
            cloned_list.append(cloned_item)
        return cloned_list
    return _FALLBACK_TO_DECODE


def clone_decoded_json(value: Any, encoded: str) -> Any:
    """Return an isolated JSON-decoded equivalent without reparsing plain JSON."""

    try:
        cloned = _clone_json_exact(value)
    except RecursionError:
        return decode_value(encoded)
    if cloned is _FALLBACK_TO_DECODE:
        return decode_value(encoded)
    return cloned


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def normalize_time(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


@lru_cache(maxsize=4096)
def parse_stored_timestamp(raw: str) -> datetime:
    return normalize_time(datetime.fromisoformat(raw))


def encode_value(value: Any) -> str:
    try:
        return _VALUE_ENCODER(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ContextValueError("context node values must be JSON serializable") from exc


def decode_value(raw: str) -> Any:
    try:
        return _VALUE_DECODER(raw)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ContextValueError("stored context node value is not valid JSON") from exc
