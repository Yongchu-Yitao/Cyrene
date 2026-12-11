"""JSON Schema validation at the Plugin execution boundary."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from collections import OrderedDict
from dataclasses import dataclass
import json
import math
import re
import threading
from typing import Any

from jsonschema import exceptions, validators

from ..context.serialization import clone_json_value


# Process-local, bounded successes only. Never retain a caller's mutable schema.
_SCHEMA_CACHE_LIMIT = 256
_SCHEMA_CACHE_KEY_LIMIT = 65536
_SCHEMA_CHECK_CACHE: OrderedDict[tuple[Any, ...], Any] = OrderedDict()
_SCHEMA_CHECK_CACHE_LOCK = threading.Lock()
_STANDARD_VALIDATORS = (
    validators.Draft3Validator,
    validators.Draft4Validator,
    validators.Draft6Validator,
    validators.Draft7Validator,
    validators.Draft201909Validator,
    validators.Draft202012Validator,
)
_STANDARD_META_JSON = {
    v: (
        v.META_SCHEMA,
        json.dumps(v.META_SCHEMA, sort_keys=True, separators=(",", ":"), allow_nan=False),
    )
    for v in _STANDARD_VALIDATORS
}
_ORIGINAL_DRAFT202012_META_SCHEMA = validators.Draft202012Validator.META_SCHEMA
_ORIGINAL_DRAFT202012_CHECK_SCHEMA = getattr(
    validators.Draft202012Validator.check_schema,
    "__func__",
    validators.Draft202012Validator.check_schema,
)
_EXACT_JSON_SCALARS = frozenset((str, int, bool, type(None)))
_SCHEMA_KEY_ENCODER = json.JSONEncoder(
    sort_keys=True,
    separators=(",", ":"),
    allow_nan=False,
).encode
_DRAFT202012_SIMPLE_TYPES = frozenset(
    {"array", "boolean", "integer", "null", "number", "object", "string"}
)
_DRAFT202012_STR_KEYWORDS = frozenset({"description", "title", "format", "$comment"})
_DRAFT202012_BOOL_KEYWORDS = frozenset(
    {"uniqueItems", "readOnly", "writeOnly", "deprecated"}
)
_DRAFT202012_NONNEG_INT_KEYWORDS = frozenset(
    {"maxLength", "minLength", "maxItems", "minItems", "maxProperties", "minProperties"}
)
_DRAFT202012_NUM_KEYWORDS = frozenset(
    {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"}
)
_DRAFT202012_SUBSCHEMA_KEYWORDS = frozenset(
    {"additionalProperties", "items", "not", "if", "then", "else", "propertyNames", "contains"}
)
_DRAFT202012_SUBSCHEMA_LIST_KEYWORDS = frozenset({"oneOf", "anyOf", "allOf", "prefixItems"})


def _is_exact_json_value(value: Any, _depth: int = 0) -> bool:
    if _depth > 64:
        return False
    value_type = type(value)
    if value_type in _EXACT_JSON_SCALARS:
        return True
    if value_type is float:
        return math.isfinite(value)
    if value_type is not dict and value_type is not list:
        return False
    scalars = _EXACT_JSON_SCALARS
    isfinite = math.isfinite
    stack: list[tuple[Any, int]] = [(value, _depth)]
    while stack:
        current, depth = stack.pop()
        if not current:
            continue
        next_depth = depth + 1
        if next_depth > 64:
            return False
        if type(current) is dict:
            for k, v in current.items():
                if type(k) is not str:
                    return False
                t = type(v)
                if t in scalars:
                    continue
                if t is float:
                    if not isfinite(v):
                        return False
                elif t is dict or t is list:
                    stack.append((v, next_depth))
                else:
                    return False
        else:
            for item in current:
                t = type(item)
                if t in scalars:
                    continue
                if t is float:
                    if not isfinite(item):
                        return False
                elif t is dict or t is list:
                    stack.append((item, next_depth))
                else:
                    return False
    return True


def _is_valid_type_keyword(value: Any) -> bool:
    if type(value) is str:
        return value in _DRAFT202012_SIMPLE_TYPES
    if type(value) is list and value:
        for item in value:
            if type(item) is not str or item not in _DRAFT202012_SIMPLE_TYPES:
                return False
        return len(set(value)) == len(value)
    return False


def _is_fast_valid_draft202012_subschema(schema: Any, depth: int) -> bool:
    if type(schema) is bool:
        return True
    return _is_fast_valid_draft202012_schema(schema, depth)


def _is_valid_draft202012_scalar_keyword(key: str, value: Any) -> bool | None:
    if key == "type":
        return _is_valid_type_keyword(value)
    if key in _DRAFT202012_STR_KEYWORDS:
        return type(value) is str
    if key in _DRAFT202012_BOOL_KEYWORDS:
        return type(value) is bool
    if key in _DRAFT202012_NONNEG_INT_KEYWORDS:
        return type(value) is int and value >= 0
    if key in _DRAFT202012_NUM_KEYWORDS:
        return (type(value) is int or type(value) is float) and math.isfinite(value)
    if key == "multipleOf":
        return (type(value) is int or type(value) is float) and math.isfinite(value) and value > 0
    if key == "required":
        if type(value) is not list:
            return False
        for item in value:
            if type(item) is not str:
                return False
        return len(set(value)) == len(value)
    return None


def _is_valid_draft202012_keyword(key: Any, value: Any, depth: int) -> bool:
    if type(key) is not str:
        return False
    scalar_result = _is_valid_draft202012_scalar_keyword(key, value)
    if scalar_result is not None:
        return scalar_result
    if key == "properties":
        if type(value) is not dict:
            return False
        next_depth = depth + 1
        for k, v in value.items():
            if type(k) is not str or not _is_fast_valid_draft202012_subschema(v, next_depth):
                return False
        return True
    if key in _DRAFT202012_SUBSCHEMA_KEYWORDS:
        return _is_fast_valid_draft202012_subschema(value, depth + 1)
    if key in _DRAFT202012_SUBSCHEMA_LIST_KEYWORDS:
        if type(value) is not list or not value:
            return False
        next_depth = depth + 1
        for item in value:
            if not _is_fast_valid_draft202012_subschema(item, next_depth):
                return False
        return True
    if key == "enum":
        return type(value) is list and _is_exact_json_value(value, depth + 1)
    if key in {"const", "default"}:
        return _is_exact_json_value(value, depth + 1)
    return False


def _is_fast_valid_draft202012_schema(schema: Any, depth: int = 0) -> bool:
    if depth > 64 or type(schema) is not dict:
        return False
    for k, v in schema.items():
        if not _is_valid_draft202012_keyword(k, v, depth):
            return False
    return True


def _check_schema_fast_or_full(normalized: dict[str, Any], validator: Any) -> None:
    if (
        validator is validators.Draft202012Validator
        and validator.META_SCHEMA is _ORIGINAL_DRAFT202012_META_SCHEMA
        and getattr(validator.check_schema, "__func__", validator.check_schema)
        is _ORIGINAL_DRAFT202012_CHECK_SCHEMA
        and _is_fast_valid_draft202012_schema(normalized)
    ):
        return
    validator.check_schema(normalized)


def _store_schema_cache(key: tuple[Any, ...], compiled: Any) -> None:
    with _SCHEMA_CHECK_CACHE_LOCK:
        existing = _SCHEMA_CHECK_CACHE.get(key)
        _SCHEMA_CHECK_CACHE[key] = compiled if compiled is not None else existing
        _SCHEMA_CHECK_CACHE.move_to_end(key)
        while len(_SCHEMA_CHECK_CACHE) > _SCHEMA_CACHE_LIMIT:
            _SCHEMA_CHECK_CACHE.popitem(last=False)


def _schema_check_key(schema: dict[str, Any], validator: Any) -> tuple[Any, ...] | None:
    # Custom validators may have stateful schema checks; preserve every call.
    cached_meta = _STANDARD_META_JSON.get(validator)
    if cached_meta is None:
        return None
    # Non-JSON Python values (e.g. tuples or integer keys) may have different
    # validation semantics. They keep the original, uncached path.
    if not _is_exact_json_value(schema):
        return None
    try:
        encoded = _SCHEMA_KEY_ENCODER(schema)
        orig_meta, orig_meta_json = cached_meta
        meta = (
            orig_meta_json
            if validator.META_SCHEMA is orig_meta
            else _SCHEMA_KEY_ENCODER(validator.META_SCHEMA)
        )
        if len(encoded) + len(meta) > _SCHEMA_CACHE_KEY_LIMIT:
            return None
        check = validator.check_schema
        return validator, getattr(check, "__func__", check), meta, encoded
    except (TypeError, ValueError, OverflowError, RecursionError):
        return None


class PluginSchemaError(ValueError):
    """Raised when a Plugin declares an invalid input schema."""


_MAX_REPORTED_VALIDATION_ISSUES = 5


@dataclass(frozen=True, slots=True)
class PluginInputValidationIssue:
    """One normalized validation issue reported to the model caller."""

    path: str
    reason: str
    validator: str = ""
    validator_value: Any = None
    instance: Any = None


def _format_zh_validation_issue(
    path: str,
    reason: str,
    validator: str,
    validator_value: Any,
    instance: Any,
) -> str:
    display_path = path.removeprefix("arguments.") or "arguments"
    if validator == "required":
        match = re.match(r"^'([^']+)' is a required property$", reason)
        field = match.group(1) if match else reason
        if display_path != "arguments":
            field = f"{display_path}.{field}"
        return f"缺少必填参数：{field}。"
    if validator == "enum":
        choices = validator_value if isinstance(validator_value, list) else []
        rendered_choices = "、".join(repr(item) for item in choices)
        return f"参数 {display_path} 无效：{instance!r} 不是允许的选项；可选值：{rendered_choices}。"
    if validator == "additionalProperties":
        match = re.search(r"\((.+?) (?:was|were) unexpected\)", reason)
        fields = match.group(1) if match else reason
        return f"参数 {display_path} 包含不支持的字段：{fields}。"
    if validator == "type":
        return f"参数 {display_path} 的类型无效，应为 {validator_value}。"
    if validator == "const":
        return f"参数 {display_path} 必须为 {validator_value!r}。"
    if validator in {"minLength", "maxLength"}:
        bound = "至少需要" if validator == "minLength" else "最多允许"
        return f"参数 {display_path} {bound} {validator_value} 个字符。"
    return f"参数 {display_path} 无效：{reason}。"


class PluginInputValidationError(ValueError):
    """A caller-correctable error in a plugin argument or argument combination."""

    def __init__(
        self,
        message: str,
        *,
        plugin_name: str = "",
        path: str = "",
        reason: str = "",
        validator: str = "",
        validator_value: Any = None,
        instance: Any = None,
        issues: tuple[PluginInputValidationIssue, ...] = (),
        extra_issue_count: int = 0,
    ) -> None:
        super().__init__(message)
        self.plugin_name = plugin_name
        self.path = path
        self.reason = reason
        self.validator = validator
        self.validator_value = validator_value
        self.instance = instance
        self.issues = issues
        self.extra_issue_count = extra_issue_count

    def localized_message(self, language: str) -> str:
        """Localize common errors without dropping paths or validation details."""

        if language != "zh" or not self.reason:
            return str(self)
        if len(self.issues) > 1:
            rendered = " ".join(
                _format_zh_validation_issue(
                    issue.path,
                    issue.reason,
                    issue.validator,
                    issue.validator_value,
                    issue.instance,
                )
                for issue in self.issues
            )
            if self.extra_issue_count > 0:
                rendered += f" 另有 {self.extra_issue_count} 处参数错误。"
            return rendered
        return _format_zh_validation_issue(
            self.path,
            self.reason,
            self.validator,
            self.validator_value,
            self.instance,
        )


@dataclass(frozen=True, slots=True)
class PluginArgumentRepair:
    """One deterministic, lossless repair applied before strict validation."""

    path: str
    kind: str
    detail: str = ""

    def as_dict(self) -> dict[str, str]:
        result = {"path": self.path, "kind": self.kind}
        if self.detail:
            result["detail"] = self.detail
        return result


@dataclass(frozen=True, slots=True)
class PluginArgumentNormalization:
    """Canonical Plugin arguments plus an auditable repair trail."""

    arguments: dict[str, Any]
    repairs: tuple[PluginArgumentRepair, ...] = ()
    validated: bool = False


def check_input_schema(schema: Mapping[str, Any]) -> None:
    """Reject malformed schemas when a Plugin is created."""

    normalized = dict(schema)
    validator = validators.validator_for(normalized)
    key = _schema_check_key(normalized, validator)
    if key is not None:
        with _SCHEMA_CHECK_CACHE_LOCK:
            if key in _SCHEMA_CHECK_CACHE:
                _SCHEMA_CHECK_CACHE.move_to_end(key)
                return
    try:
        _check_schema_fast_or_full(normalized, validator)
    except exceptions.SchemaError as exc:
        raise PluginSchemaError(f"invalid Plugin input_schema: {exc.message}") from exc
    if key is not None:
        _store_schema_cache(key, None)


def _compiled_validator(
    schema: Mapping[str, Any],
    *,
    plugin_name: str | None = None,
    validator_cache: list[Any] | None = None,
) -> Any:
    if validator_cache is not None:
        cached = validator_cache[0]
        if cached is not None:
            (
                cached_schema,
                cached_vtype,
                cached_meta,
                cached_check,
                cached_validator_for,
                compiled,
            ) = cached
            if (
                cached_schema is schema
                and validators.validator_for is cached_validator_for
                and cached_vtype.META_SCHEMA is cached_meta
                and getattr(
                    cached_vtype.check_schema,
                    "__func__",
                    cached_vtype.check_schema,
                )
                is cached_check
            ):
                return compiled
    normalized_schema = dict(schema)
    validator_type = validators.validator_for(normalized_schema)
    key = _schema_check_key(normalized_schema, validator_type)
    checked = False
    compiled = None
    if key is not None:
        with _SCHEMA_CHECK_CACHE_LOCK:
            if key in _SCHEMA_CHECK_CACHE:
                _SCHEMA_CHECK_CACHE.move_to_end(key)
                cached_compiled = _SCHEMA_CHECK_CACHE[key]
                if cached_compiled is not None:
                    compiled = cached_compiled
                checked = True
    if compiled is None:
        if not checked:
            try:
                _check_schema_fast_or_full(normalized_schema, validator_type)
            except exceptions.SchemaError as exc:
                if plugin_name is not None:
                    raise PluginSchemaError(
                        f"Plugin {plugin_name!r} has an invalid input_schema: {exc.message}"
                    ) from exc
                raise
        if key is not None:
            compiled = validator_type(clone_json_value(normalized_schema))
            _store_schema_cache(key, compiled)
        else:
            compiled = validator_type(normalized_schema)
    if validator_cache is not None and key is not None:
        validator_cache[0] = (
            schema,
            validator_type,
            validator_type.META_SCHEMA,
            getattr(
                validator_type.check_schema,
                "__func__",
                validator_type.check_schema,
            ),
            validators.validator_for,
            compiled,
        )
    return compiled


def _schema_types(schema: Mapping[str, Any]) -> frozenset[str]:
    expected = schema.get("type")
    if isinstance(expected, str):
        return frozenset((expected,))
    if isinstance(expected, list):
        return frozenset(str(item) for item in expected if isinstance(item, str))
    if isinstance(schema.get("properties"), Mapping):
        return frozenset(("object",))
    if "items" in schema:
        return frozenset(("array",))
    return frozenset()


def _schema_accepts(value: Any, schema: Mapping[str, Any]) -> bool:
    try:
        return _compiled_validator(schema).is_valid(value)
    except exceptions.SchemaError:
        return False


def _canonical_property_name(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value).casefold())


def _normalize_declared_aliases(
    value: Mapping[str, Any],
    schema: Mapping[str, Any],
    aliases: Mapping[str, str],
    repairs: list[PluginArgumentRepair],
) -> dict[str, Any]:
    """Apply schema-scoped aliases without guessing semantic equivalence."""

    properties = schema.get("properties")
    property_schemas = properties if isinstance(properties, Mapping) else {}
    canonical_aliases: dict[str, str] = {}
    for alias, target in aliases.items():
        normalized_alias = _canonical_property_name(alias)
        normalized_target = str(target).strip()
        if normalized_alias and normalized_target in property_schemas:
            canonical_aliases[normalized_alias] = normalized_target

    result = {str(key): clone_json_value(item) for key, item in value.items()}
    for source_key in tuple(result):
        if source_key in property_schemas:
            continue
        target_key = canonical_aliases.get(_canonical_property_name(source_key))
        if target_key is None or target_key in result:
            continue
        result[target_key] = result.pop(source_key)
        repairs.append(
            PluginArgumentRepair(
                f"arguments.{source_key}",
                "normalize_property_alias",
                detail=f"{source_key}->{target_key}",
            )
        )
    return result


def _normalize_object_fields(
    value: Mapping[str, Any],
    schema: Mapping[str, Any],
    path: str,
    repairs: list[PluginArgumentRepair],
    *,
    allow_wrappers: bool,
) -> dict[str, Any]:
    properties = schema.get("properties")
    property_schemas = properties if isinstance(properties, Mapping) else {}
    canonical_properties: dict[str, list[str]] = {}
    for property_name in property_schemas:
        canonical = _canonical_property_name(property_name)
        if canonical:
            canonical_properties.setdefault(canonical, []).append(
                str(property_name)
            )
    result: dict[str, Any] = {}
    for key, item in value.items():
        source_key = str(key)
        target_key = source_key
        child_schema = property_schemas.get(source_key)
        if not isinstance(child_schema, Mapping):
            canonical = _canonical_property_name(source_key)
            matches = canonical_properties.get(canonical, ())
            if (
                len(matches) == 1
                and matches[0] not in value
                and matches[0] not in result
            ):
                target_key = matches[0]
                child_schema = property_schemas.get(target_key)
                repairs.append(
                    PluginArgumentRepair(
                        f"{path}.{source_key}",
                        "normalize_property_name",
                        detail=f"{source_key}->{target_key}",
                    )
                )
        if isinstance(child_schema, Mapping):
            result[target_key] = _normalize_value(
                item,
                child_schema,
                f"{path}.{target_key}",
                repairs,
                allow_wrappers=allow_wrappers,
            )
        else:
            result[source_key] = clone_json_value(item)
    return result


def _nested_argument_objects(value: Mapping[str, Any]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    current: Any = value
    for _ in range(8):
        if not isinstance(current, Mapping):
            break
        candidates.append(dict(current))
        nested = current.get("arguments")
        if not isinstance(nested, Mapping):
            break
        current = nested
    return candidates


def _flatten_call_envelope(
    value: Mapping[str, Any],
    schema: Mapping[str, Any],
) -> dict[str, Any] | None:
    if str(value.get("operation") or "") != "call":
        return None
    capability = value.get("capability")
    parameters = value.get("parameters")
    if not isinstance(capability, str) or not capability.strip():
        return None
    if not isinstance(parameters, Mapping):
        return None
    properties = schema.get("properties")
    operation_schema = (
        properties.get("operation")
        if isinstance(properties, Mapping)
        else None
    )
    operation_enum = (
        operation_schema.get("enum")
        if isinstance(operation_schema, Mapping)
        else None
    )
    if not isinstance(operation_enum, list) or capability.strip() not in operation_enum:
        return None
    flattened = {
        str(key): clone_json_value(item)
        for key, item in value.items()
        if key not in {"operation", "capability", "parameters"}
    }
    flattened.update({str(key): clone_json_value(item) for key, item in parameters.items()})
    flattened["operation"] = capability.strip()
    return flattened


def _promote_operation_to_invocation(
    value: Mapping[str, Any],
    schema: Mapping[str, Any],
) -> tuple[dict[str, Any], str] | None:
    """Repair a dispatcher call whose target name was put in ``operation``.

    Models sometimes collapse a gateway call such as ``toolbox.invoke`` into
    ``{"operation": "browser_snapshot", "name": "cyrene_browser"}``.  Detect
    that shape from the gateway schema itself, promote the invalid operation
    value to the invocation target, and keep strict validation authoritative.
    """

    properties = schema.get("properties")
    if not isinstance(properties, Mapping):
        return None
    operation_schema = properties.get("operation")
    name_schema = properties.get("name")
    arguments_schema = properties.get("arguments")
    if not all(
        isinstance(item, Mapping)
        for item in (operation_schema, name_schema, arguments_schema)
    ):
        return None

    operation_enum = operation_schema.get("enum")
    required = schema.get("required")
    if (
        not isinstance(operation_enum, list)
        or "invoke" not in operation_enum
        or not isinstance(required, list)
        or "operation" not in required
        or schema.get("additionalProperties") is not False
        or "string" not in _schema_types(name_schema)
        or "object" not in _schema_types(arguments_schema)
    ):
        return None

    target_name = str(value.get("operation") or "").strip()
    wrapper_name = str(value.get("name") or "").strip()
    if (
        not target_name
        or target_name in operation_enum
        or not wrapper_name
        or wrapper_name == target_name
    ):
        return None

    raw_nested = value.get("arguments")
    if raw_nested is None:
        nested: dict[str, Any] = {}
    elif isinstance(raw_nested, Mapping):
        nested = {str(key): clone_json_value(item) for key, item in raw_nested.items()}
    else:
        return None

    candidate = {
        str(key): clone_json_value(item)
        for key, item in value.items()
        if key in properties and key not in {"operation", "name", "arguments"}
    }
    for key, item in value.items():
        if key in properties:
            continue
        nested_key = str(key)
        if nested_key in nested and nested[nested_key] != item:
            return None
        nested[nested_key] = clone_json_value(item)
    candidate.update(
        {
            "operation": "invoke",
            "name": target_name,
            "arguments": nested,
        }
    )
    if not _schema_accepts(candidate, schema):
        return None
    return candidate, wrapper_name


def _project_unique_schema_fields(
    candidates: list[dict[str, Any]],
    schema: Mapping[str, Any],
) -> dict[str, Any]:
    properties = schema.get("properties")
    if not isinstance(properties, Mapping):
        return {}
    projected: dict[str, Any] = {}
    for field in properties:
        values = [candidate[field] for candidate in candidates if field in candidate]
        if values and all(value == values[0] for value in values[1:]):
            projected[str(field)] = clone_json_value(values[0])
    return projected


def _normalize_nested_candidates(
    value: Mapping[str, Any],
    schema: Mapping[str, Any],
    path: str,
    repairs: list[PluginArgumentRepair],
) -> dict[str, Any] | None:
    candidates = _nested_argument_objects(value)
    if len(candidates) <= 1:
        return None

    for depth, candidate in reversed(list(enumerate(candidates[1:], start=1))):
        candidate_repairs: list[PluginArgumentRepair] = []
        normalized_candidate = _normalize_object_fields(
            candidate,
            schema,
            path,
            candidate_repairs,
            allow_wrappers=False,
        )
        if _schema_accepts(normalized_candidate, schema):
            repairs.append(
                PluginArgumentRepair(
                    path,
                    "unwrap_arguments",
                    detail=f"depth={depth}",
                )
            )
            repairs.extend(candidate_repairs)
            return normalized_candidate

    for candidate in candidates:
        flattened = _flatten_call_envelope(candidate, schema)
        if flattened is None:
            continue
        flattened_repairs: list[PluginArgumentRepair] = []
        normalized_flattened = _normalize_object_fields(
            flattened,
            schema,
            path,
            flattened_repairs,
            allow_wrappers=False,
        )
        if _schema_accepts(normalized_flattened, schema):
            repairs.append(PluginArgumentRepair(path, "flatten_call_envelope"))
            repairs.extend(flattened_repairs)
            return normalized_flattened

    projected = _project_unique_schema_fields(candidates, schema)
    if not projected:
        return None
    projected_repairs: list[PluginArgumentRepair] = []
    normalized_projected = _normalize_object_fields(
        projected,
        schema,
        path,
        projected_repairs,
        allow_wrappers=False,
    )
    if not _schema_accepts(normalized_projected, schema):
        return None
    repairs.append(
        PluginArgumentRepair(
            path,
            "project_schema_fields",
            detail=",".join(sorted(projected)),
        )
    )
    repairs.extend(projected_repairs)
    return normalized_projected


def _normalize_value(
    value: Any,
    schema: Mapping[str, Any],
    path: str,
    repairs: list[PluginArgumentRepair],
    *,
    allow_wrappers: bool = True,
) -> Any:
    # A value that already satisfies its declared schema is canonical. This is
    # especially important for union schemas where, for example, both a string
    # and an integer may be intentional representations.
    if _schema_accepts(value, schema):
        return clone_json_value(value)

    expected = _schema_types(schema)

    if "array" in expected:
        if (
            isinstance(value, Mapping)
            and set(value) == {"item"}
            and isinstance(value.get("item"), list)
        ):
            repairs.append(PluginArgumentRepair(path, "unwrap_item_array"))
            value = value["item"]
        if isinstance(value, list):
            item_schema = schema.get("items")
            if isinstance(item_schema, Mapping):
                return [
                    _normalize_value(
                        item,
                        item_schema,
                        f"{path}[{index}]",
                        repairs,
                        allow_wrappers=allow_wrappers,
                    )
                    for index, item in enumerate(value)
                ]
            return clone_json_value(value)

    if (
        "integer" in expected
        and isinstance(value, str)
        and re.fullmatch(r"-?(?:0|[1-9][0-9]*)", value)
    ):
        repairs.append(PluginArgumentRepair(path, "coerce_integer_string"))
        return int(value)

    if "object" not in expected or not isinstance(value, Mapping):
        return clone_json_value(value)

    direct_repairs: list[PluginArgumentRepair] = []
    direct = _normalize_object_fields(
        value,
        schema,
        path,
        direct_repairs,
        allow_wrappers=allow_wrappers,
    )
    if _schema_accepts(direct, schema) or not allow_wrappers:
        repairs.extend(direct_repairs)
        return direct

    promoted = _promote_operation_to_invocation(direct, schema)
    if promoted is not None:
        promoted_arguments, wrapper_name = promoted
        repairs.extend(direct_repairs)
        repairs.append(
            PluginArgumentRepair(
                path,
                "promote_operation_to_invocation",
                detail=(
                    f"operation->{promoted_arguments['name']};"
                    f"previous_name={wrapper_name}"
                ),
            )
        )
        return promoted_arguments

    nested_candidate = _normalize_nested_candidates(value, schema, path, repairs)
    if nested_candidate is not None:
        return nested_candidate

    flattened = _flatten_call_envelope(value, schema)
    if flattened is not None:
        flattened_repairs: list[PluginArgumentRepair] = []
        normalized_flattened = _normalize_object_fields(
            flattened,
            schema,
            path,
            flattened_repairs,
            allow_wrappers=False,
        )
        if _schema_accepts(normalized_flattened, schema):
            repairs.append(PluginArgumentRepair(path, "flatten_call_envelope"))
            repairs.extend(flattened_repairs)
            return normalized_flattened

    repairs.extend(direct_repairs)
    return direct


def normalize_plugin_arguments(
    arguments: Mapping[str, Any],
    schema: Mapping[str, Any],
    *,
    property_aliases: Mapping[str, str] | None = None,
    validator_cache: list[Any] | None = None,
    _owned_arguments: bool = False,
) -> PluginArgumentNormalization:
    """Repair only unambiguous model argument shapes using the resolved schema.

    The returned arguments are not implicitly trusted: callers must still run
    :func:`validate_plugin_arguments` before permission review or execution.
    """

    compiled = None
    if validator_cache is not None:
        try:
            compiled = _compiled_validator(schema, validator_cache=validator_cache)
        except exceptions.SchemaError as exc:
            raise PluginSchemaError(
                f"invalid Plugin input_schema: {exc.message}"
            ) from exc
    else:
        check_input_schema(schema)
    repairs: list[PluginArgumentRepair] = []
    if property_aliases:
        normalized_input = _normalize_declared_aliases(
            arguments,
            schema,
            property_aliases,
            repairs,
        )
        already_cloned = True
    elif type(arguments) is dict and all(type(k) is str for k in arguments):
        normalized_input = arguments
        already_cloned = _owned_arguments
    else:
        normalized_input = {
            str(key): clone_json_value(item) for key, item in arguments.items()
        }
        already_cloned = True
    if compiled is not None:
        if compiled.is_valid(normalized_input):
            result_args = (
                normalized_input
                if already_cloned
                else clone_json_value(normalized_input)
            )
            return PluginArgumentNormalization(
                dict(result_args), tuple(repairs), validated=True
            )
    normalized = _normalize_value(
        normalized_input,
        dict(schema),
        "arguments",
        repairs,
    )
    if not isinstance(normalized, Mapping):
        normalized = dict(arguments)
        repairs = []
    return PluginArgumentNormalization(dict(normalized), tuple(repairs))


def _default_tagged_branches(branches, tags):
    return [i for i, tag in enumerate(tags)
            if tag.get("default") == tag["const"] and "type" not in branches[i].get("required", [])]


def _expand_validation_errors(
    error: exceptions.ValidationError,
) -> list[exceptions.ValidationError]:
    """Explain a tagged oneOf using its explicit type or declared default."""
    if error.validator != "oneOf" or not error.context or not isinstance(error.instance, Mapping):
        return [error]
    branches = error.validator_value
    tags = [branch.get("properties", {}).get("type", {}) if isinstance(branch, Mapping) else {} for branch in branches]
    if not all(isinstance(tag, Mapping) and isinstance(tag.get("const"), str) for tag in tags):
        return [error]
    if "type" in error.instance:
        selected = [i for i, tag in enumerate(tags) if tag["const"] == error.instance["type"]]
        if not selected:
            choices = list(dict.fromkeys(tag["const"] for tag in tags))
            return [exceptions.ValidationError(
                f"{error.instance['type']!r} is not one of {choices!r}",
                validator="enum", validator_value=choices, instance=error.instance["type"],
                path=[*error.absolute_path, "type"],
            )]
    else:
        selected = _default_tagged_branches(branches, tags)
    if len(selected) != 1:
        return [error]
    children = [child for child in error.context if child.schema_path[0] == selected[0]]
    expanded = [item for child in children for item in _expand_validation_errors(child)]
    return expanded or [error]


def _format_validation_path(parts: Sequence[Any], *, index_slot: tuple[int, str] | None = None) -> str:
    path = "arguments"
    for pos, part in enumerate(parts):
        if index_slot is not None and pos == index_slot[0]:
            path += f"[{index_slot[1]}]"
        elif isinstance(part, int):
            path += f"[{part}]"
        else:
            path += f".{part}"
    return path


def _format_index_range(indices: list[int]) -> str:
    ordered = sorted(set(indices))
    if len(ordered) == 1:
        return str(ordered[0])
    if ordered == list(range(ordered[0], ordered[-1] + 1)):
        return f"{ordered[0]}..{ordered[-1]}"
    if len(ordered) <= 4:
        return ",".join(str(item) for item in ordered)
    return f"{ordered[0]},{ordered[1]},...({len(ordered)} items)"


def _coalesce_validation_errors(
    errors: Sequence[exceptions.ValidationError],
) -> list[PluginInputValidationIssue]:
    deduped: list[exceptions.ValidationError] = []
    seen_exact: set[tuple[tuple[Any, ...], str, str]] = set()
    for err in errors:
        key = (tuple(err.absolute_path), str(err.validator or ""), err.message)
        if key in seen_exact:
            continue
        seen_exact.add(key)
        deduped.append(err)

    grouped: dict[tuple[Any, ...], list[tuple[int, exceptions.ValidationError]]] = {}
    order: list[tuple[str, Any]] = []
    for err in deduped:
        parts = tuple(err.absolute_path)
        last_int = next((i for i in range(len(parts) - 1, -1, -1) if isinstance(parts[i], int)), None)
        if last_int is None:
            order.append(("single", err))
            continue
        group_key = (parts[:last_int], parts[last_int + 1:], str(err.validator or ""), err.message)
        if group_key not in grouped:
            grouped[group_key] = []
            order.append(("group", group_key))
        grouped[group_key].append((parts[last_int], err))

    issues: list[PluginInputValidationIssue] = []
    for kind, item in order:
        if kind == "single":
            err = item
            issues.append(
                PluginInputValidationIssue(
                    path=_format_validation_path(tuple(err.absolute_path)),
                    reason=err.message,
                    validator=str(err.validator or ""),
                    validator_value=err.validator_value,
                    instance=err.instance,
                )
            )
            continue
        entries = grouped[item]
        indices = [idx for idx, _ in entries]
        first_err = entries[0][1]
        parts = tuple(first_err.absolute_path)
        last_int = len(item[0])
        slot = (last_int, _format_index_range(indices)) if len(set(indices)) > 1 else None
        issues.append(
            PluginInputValidationIssue(
                path=_format_validation_path(parts, index_slot=slot),
                reason=first_err.message,
                validator=str(first_err.validator or ""),
                validator_value=first_err.validator_value,
                instance=first_err.instance,
            )
        )
    return issues


def validate_plugin_arguments(
    plugin_name: str,
    arguments: Mapping[str, Any],
    schema: Mapping[str, Any],
    *,
    validator_cache: list[Any] | None = None,
) -> None:
    """Validate one call against the schema attached to the resolved Plugin."""

    compiled = _compiled_validator(
        schema, plugin_name=plugin_name, validator_cache=validator_cache
    )
    target = arguments if type(arguments) is dict else dict(arguments)
    expanded = [
        resolved
        for item in compiled.iter_errors(target)
        for resolved in _expand_validation_errors(item)
    ]
    if not expanded:
        return

    primary = exceptions.best_match(expanded)
    ordered = [primary, *(item for item in expanded if item is not primary)]
    issues = _coalesce_validation_errors(ordered)
    reported = tuple(issues[:_MAX_REPORTED_VALIDATION_ISSUES])
    extra_count = max(0, len(issues) - len(reported))
    lead = reported[0]
    if len(reported) == 1:
        message = f"Invalid arguments for Plugin {plugin_name!r} at {lead.path}: {lead.reason}"
    else:
        summary = "; ".join(f"{issue.path}: {issue.reason}" for issue in reported)
        if extra_count > 0:
            summary += f" (+{extra_count} more)"
        message = f"Invalid arguments for Plugin {plugin_name!r}: {summary}"
    raise PluginInputValidationError(
        message,
        plugin_name=plugin_name,
        path=lead.path,
        reason=lead.reason,
        validator=lead.validator,
        validator_value=lead.validator_value,
        instance=lead.instance,
        issues=reported,
        extra_issue_count=extra_count,
    )


__all__ = [
    "PluginArgumentNormalization",
    "PluginArgumentRepair",
    "PluginInputValidationError",
    "PluginSchemaError",
    "check_input_schema",
    "normalize_plugin_arguments",
    "validate_plugin_arguments",
]
