"""Stable wire names for function APIs, with canonical names kept in storage.

Use the common 64-character ASCII subset accepted by provider APIs. Aliases
are independent of tool order and activation, preserving prompt cache prefixes.
"""
from dataclasses import replace
import hashlib
import logging
import re

from cyrene.model.error_details import ModelCallError, classify_model_error

logger = logging.getLogger(__name__)

_PREFIX = 'cyrene_fn_'
_VALID = re.compile(r'^[A-Za-z0-9_-]{1,64}$')
_SANITIZE = re.compile(r'[^A-Za-z0-9_-]+')
_COLLAPSE = re.compile(r'_+')
_HASH_LEN = 8
_MAX_SLUG_LEN = 64 - len(_PREFIX) - 1 - _HASH_LEN  # 45 chars


def _readable_slug(name: str) -> str:
    slug = _COLLAPSE.sub('_', _SANITIZE.sub('_', name)).strip('_')
    if len(slug) <= _MAX_SLUG_LEN:
        return slug
    head_len = 20
    tail_len = _MAX_SLUG_LEN - head_len - 1
    head = slug[:head_len].rstrip('_')
    tail = slug[-tail_len:].lstrip('_')
    if head and tail:
        return f'{head}_{tail}'[:_MAX_SLUG_LEN].rstrip('_')
    return slug[:_MAX_SLUG_LEN].rstrip('_')


class ToolNames:
    def __init__(self):
        self.originals = {}

    def encode(self, name):
        if not isinstance(name, str) or not name:
            return name
        if _VALID.fullmatch(name) and not name.startswith(_PREFIX):
            return name
        digest = hashlib.sha256(name.encode('utf-8')).hexdigest()
        slug = _readable_slug(name)
        alias = f'{_PREFIX}{slug}_{digest[:_HASH_LEN]}' if slug else f'{_PREFIX}{digest[:16]}'
        if alias in self.originals and self.originals[alias] != name:
            raise ValueError('Tool wire-name collision')
        self.originals[alias] = name
        return alias

    def _transform_call(self, call, transform):
        """Copy-on-write transform of one tool/call dict's wire name."""
        if not isinstance(call, dict):
            return call, False
        function = call.get('function')
        if isinstance(function, dict):
            if 'name' not in function:
                return call, False
            old_name = function['name']
            new_name = transform(old_name)
            if new_name == old_name and type(new_name) is type(old_name):
                return call, False
            return {**call, 'function': {**function, 'name': new_name}}, True
        if 'name' not in call:
            return call, False
        old_name = call['name']
        new_name = transform(old_name)
        if new_name == old_name and type(new_name) is type(old_name):
            return call, False
        return {**call, 'name': new_name}, True

    def request(self, arguments):
        updated = None

        tools = arguments.get('tools')
        if tools:
            new_tools = None
            for index, tool in enumerate(tools):
                if isinstance(tool, dict) and tool.get('type', 'function') == 'function':
                    next_tool, changed = self._transform_call(tool, self.encode)
                    if changed:
                        if new_tools is None:
                            new_tools = list(tools)
                        new_tools[index] = next_tool
            if new_tools is not None:
                updated = dict(arguments)
                updated['tools'] = new_tools

        choice = arguments.get('tool_choice')
        if isinstance(choice, dict):
            next_choice, changed = self._transform_call(choice, self.encode)
            if changed:
                if updated is None:
                    updated = dict(arguments)
                updated['tool_choice'] = next_choice

        messages = arguments.get('messages')
        if messages:
            new_messages = None
            for msg_index, message in enumerate(messages):
                if not isinstance(message, dict):
                    continue
                msg_copy = None

                raw_calls = message.get('tool_calls')
                if raw_calls:
                    new_calls = None
                    for call_index, call in enumerate(raw_calls):
                        next_call, changed = self._transform_call(call, self.encode)
                        if changed:
                            if new_calls is None:
                                new_calls = list(raw_calls)
                            new_calls[call_index] = next_call
                    if new_calls is not None:
                        msg_copy = dict(message)
                        msg_copy['tool_calls'] = new_calls

                if message.get('role') in {'tool', 'function'} and 'name' in message:
                    old_name = message['name']
                    new_name = self.encode(old_name)
                    if new_name != old_name or type(new_name) is not type(old_name):
                        if msg_copy is None:
                            msg_copy = dict(message)
                        msg_copy['name'] = new_name

                function_call = message.get('function_call')
                if isinstance(function_call, dict):
                    next_fc, changed = self._transform_call(function_call, self.encode)
                    if changed:
                        if msg_copy is None:
                            msg_copy = dict(message)
                        msg_copy['function_call'] = next_fc

                if msg_copy is not None:
                    if new_messages is None:
                        new_messages = list(messages)
                    new_messages[msg_index] = msg_copy

            if new_messages is not None:
                if updated is None:
                    updated = dict(arguments)
                updated['messages'] = new_messages

        return updated if updated is not None else arguments

    def response(self, result):
        # Validate the complete wire batch before restoring any canonical names.
        # Never repair protocol fragments into an executable tool name.
        raw_calls = result.get('tool_calls')
        if not raw_calls:
            return result
        for index, call in enumerate(raw_calls):
            if not isinstance(call, dict):
                continue  # Structural validation belongs to the tool-call parser.
            function = call.get('function')
            target = function if isinstance(function, dict) else call
            name = target.get('name')
            if not isinstance(name, str) or not _VALID.fullmatch(name):
                logger.warning("Invalid provider tool name at index %s: %r", index,
                               name[:256] if isinstance(name, str) else type(name).__name__)
                diagnostics = dict(result.get('stream_diagnostics') or {})
                diagnostics.update(
                    termination_reason='invalid_tool_name',
                    tool_calls=[{'index': index, 'name_validation': 'invalid_format'}],
                )
                raise ModelCallError(
                    replace(classify_model_error('invalid Provider Plugin result'),
                            retry_scope='different_arguments'),
                    diagnostics=diagnostics,
                )
        if not self.originals:
            return result

        def restore(name: str) -> str:
            return self.originals.get(name, name)

        new_calls = None
        for index, call in enumerate(raw_calls):
            next_call, changed = self._transform_call(call, restore)
            if changed:
                if new_calls is None:
                    new_calls = list(raw_calls)
                new_calls[index] = next_call
        if new_calls is None:
            return result
        return {**result, 'tool_calls': new_calls}
