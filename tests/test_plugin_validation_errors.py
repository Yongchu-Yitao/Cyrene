from copy import deepcopy

import pytest

from cyrene.core.plugin.validation import (
    PluginInputValidationError,
    normalize_plugin_arguments,
    validate_plugin_arguments,
)
from cyrene.plugins.builtin.cyrene_cards.definitions import definition


@pytest.mark.parametrize("operation,container", [("card.create", "spec"), ("card.update", "changes")])
@pytest.mark.parametrize("block,fragments", [
    ({"block_id": "weather", "type": "weather_observation", "location": "广州", "source": "气象站",
      "updated_at": "2026-11-18T10:30:00+08:00", "temperature_c": "暂无气温", "condition_code": None},
     ["blocks[0].temperature_c"]),
    ({"block_id": "app", "type": "embed"}, ["blocks[0].html", "缺少必填参数"]),
    ({"block_id": "app"}, ["blocks[0].html", "缺少必填参数"]),
    ({"block_id": "app", "html": ""}, ["blocks[0].html", "至少需要 1 个字符"]),
    ({"block_id": "app", "type": "video", "html": "<video></video>"}, ["blocks[0].type", "可选值", "embed"]),
    ({"block_id": "app", "type": "embed", "html": "<p>hi</p>", "autoplay": True},
     ["blocks[0]", "不支持的字段", "autoplay"]),
    ({"block_id": "items", "type": "timeline", "items": [{"item_id": "a"}]},
     ["blocks[0].items[0].label", "缺少必填参数"]),
])
def test_card_errors_identify_the_relevant_field(operation, container, block, fragments):
    args = {container: {"title": "Check", "blocks": [block]}}
    args.update({"template": "custom"} if operation == "card.create" else {"card_id": "card", "expected_revision": 1})
    original = deepcopy(args)
    schema = definition(operation)[1]
    normalized = normalize_plugin_arguments(args, schema).arguments
    with pytest.raises(PluginInputValidationError) as raised:
        validate_plugin_arguments(operation, normalized, schema)
    message = raised.value.localized_message("zh")
    assert container + ".blocks[0]" in message
    for fragment in fragments:
        assert fragment in message
    assert args == original


def test_explicit_type_takes_precedence_over_default_branch():
    args = {"template": "custom", "spec": {"title": "Check", "blocks": [{"block_id": "intro", "type": "text"}]}}
    with pytest.raises(PluginInputValidationError) as raised:
        validate_plugin_arguments("card.create", args, definition("card.create")[1])
    assert raised.value.localized_message("zh") == "缺少必填参数：spec.blocks[0].text。"
    assert "html" not in str(raised.value)


def test_ambiguous_union_does_not_invent_a_selected_branch():
    schema = {"oneOf": [
        {"type": "object", "properties": {"type": {"const": "same"}}, "required": ["left"]},
        {"type": "object", "properties": {"type": {"const": "same"}}, "required": ["right"]},
    ]}
    with pytest.raises(PluginInputValidationError) as raised:
        validate_plugin_arguments("ambiguous", {"type": "same"}, schema)
    assert raised.value.validator == "oneOf"


def test_other_constraints_keep_the_reason_and_path():
    schema = {"type": "object", "properties": {"count": {"type": "integer", "minimum": 1}}}
    with pytest.raises(PluginInputValidationError) as raised:
        validate_plugin_arguments("count", {"count": 0}, schema)
    error = raised.value
    assert "count" in error.localized_message("zh")
    assert error.reason in error.localized_message("zh")


def test_multiple_distinct_errors_are_aggregated_and_array_siblings_coalesced():
    args = {
        "template": "content",
        "spec": {
            "blocks": [
                {"type": "list", "items": [{"detail": "a"}, {"detail": "b"}, {"detail": "c"}]},
                {"type": "text"},
            ]
        },
    }
    with pytest.raises(PluginInputValidationError) as raised:
        validate_plugin_arguments("card.create", args, definition("card.create")[1])
    err = raised.value
    zh = err.localized_message("zh")
    assert "缺少必填参数：spec.title。" in zh
    assert "缺少必填参数：spec.blocks[0].items[0..2].label。" in zh
    assert "缺少必填参数：spec.blocks[1].text。" in zh
    assert "arguments.spec" in str(err)
    assert "arguments.spec.blocks[0].items[0..2]" in str(err)
    assert "arguments.spec.blocks[1]" in str(err)


def test_single_coalesced_array_error_reports_full_index_range():
    args = {
        "template": "content",
        "spec": {
            "title": "Checklist",
            "blocks": [
                {"type": "list", "items": [{"detail": "a"}, {"detail": "b"}, {"detail": "c"}]},
            ],
        },
    }
    with pytest.raises(PluginInputValidationError) as raised:
        validate_plugin_arguments("card.create", args, definition("card.create")[1])
    assert raised.value.localized_message("zh") == "缺少必填参数：spec.blocks[0].items[0..2].label。"


def test_validation_error_summary_caps_excess_issues():
    schema = {
        "type": "object",
        "properties": {f"f{i}": {"type": "string"} for i in range(7)},
        "required": [f"f{i}" for i in range(7)],
    }
    with pytest.raises(PluginInputValidationError) as raised:
        validate_plugin_arguments("many", {}, schema)
    assert len(raised.value.issues) == 5
    assert raised.value.extra_issue_count == 2
    assert "(+2 more)" in str(raised.value)
    assert "另有 2 处参数错误。" in raised.value.localized_message("zh")
