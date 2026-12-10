"""Durable Plugin result codecs and user-question value normalization."""
from __future__ import annotations
import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from .plugin import PluginCallResult, PluginFailure


_EXACT_JSON_SCALARS = (str, int, float, bool, type(None))


def _json_key(key: Any) -> str:
    key_type = type(key)
    if key_type is str:
        return key
    if key is None:
        return "null"
    if key_type is bool:
        return "true" if key else "false"
    if key_type in (int, float):
        return str(key)
    raise TypeError(f"unsupported dict key type: {key_type.__name__}")


def _normalize_json(value: Any) -> Any:
    value_type = type(value)
    if value_type in _EXACT_JSON_SCALARS:
        return value
    if value_type is list:
        return [_normalize_json(item) for item in value]
    if value_type is dict:
        return {
            (k if type(k) is str else _json_key(k)): _normalize_json(v)
            for k, v in value.items()
        }
    if value_type is tuple:
        return [_normalize_json(item) for item in value]
    if isinstance(value, bool):
        return bool(value)
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value)
    if isinstance(value, str):
        return str(value)
    if isinstance(value, dict):
        return {
            (k if type(k) is str else _json_key(k)): _normalize_json(v)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_normalize_json(item) for item in value]
    return str(value)


def json_value(value: Any) -> Any:
    try:
        return _normalize_json(value)
    except (TypeError, RecursionError):
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def decoded_plugin_value(value: Any) -> Any:
    """Decode JSON-shaped Plugin output without changing ordinary strings."""

    if not isinstance(value, str):
        return value
    stripped = value.strip()
    if not stripped or stripped[0] not in "[{":
        return value
    try:
        return json.loads(stripped)
    except (TypeError, ValueError, json.JSONDecodeError):
        return value


def question_options(raw: Any) -> list[dict[str, str]]:
    options: list[dict[str, str]] = []
    for index, item in enumerate(raw if isinstance(raw, list) else (), start=1):
        if isinstance(item, Mapping):
            label = next(
                (
                    str(item.get(key) or "").strip()
                    for key in ("label", "text", "value", "title", "name")
                    if str(item.get(key) or "").strip()
                ),
                "",
            )
            option_id = str(item.get("id") or "").strip()
        else:
            label = str(item or "").strip()
            option_id = ""
        if not label:
            continue
        options.append(
            {
                "id": option_id or f"option_{index}",
                "label": label,
                **({key: item[key] for key in ("decision", "scope") if key in item}
                   if isinstance(item, Mapping) else {}),
            }
        )
        if len(options) >= 6:
            break
    return options


def stored_result(result: PluginCallResult) -> dict[str, Any]:
    return {
        "call_id": result.call_id,
        "name": result.name,
        "success": result.success,
        "value": json_value(result.value),
        "error": result.error,
        "time": result.time.isoformat(),
        **({"pack_id": result.pack_id} if result.pack_id else {}),
        **(
            {"failure": result.failure.as_dict()}
            if result.failure is not None
            else {}
        ),
    }


def restored_result(raw: Mapping[str, Any]) -> PluginCallResult:
    raw_failure = raw.get("failure")
    return PluginCallResult(
        str(raw.get("call_id") or ""),
        str(raw.get("name") or ""),
        bool(raw.get("success")),
        raw.get("value"),
        str(raw.get("error") or ""),
        datetime.fromisoformat(str(raw.get("time"))),
        (
            PluginFailure.from_dict(raw_failure)
            if isinstance(raw_failure, Mapping)
            else None
        ),
        pack_id=raw.get("pack_id"),
    )

