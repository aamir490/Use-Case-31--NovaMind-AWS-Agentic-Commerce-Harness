"""Fail-closed AgentCore Harness lifecycle-hook validation."""
from __future__ import annotations

import re
from typing import Any

from .catalog_search import validate_search

BLOCKED_TOOLS = {"shell", "read", "write", "edit", "browser", "code-interpreter", "InvokeAgentRuntimeCommand"}
ALLOWED_INLINE = {"get_my_orders", "track_order", "request_return", "get_return_status"}
ALLOWED_GATEWAY = {"search_products", "get_product_details", "compare_products", "check_inventory", "search_store_policies"}
GATEWAY_NAME = "commerce-catalog"
_EVENTS = {"before_invocation", "before_tool_call", "after_tool_call", "after_invocation"}
_SESSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{32,99}$")
_HARNESS_ARN = re.compile(r"^arn:[a-z0-9-]+:bedrock-agentcore:[a-z0-9-]+:[0-9]{12}:harness/[A-Za-z0-9_-]+$")
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_PRODUCT_ID = re.compile(r"^gid://shopify/Product/[0-9]+$")
_ORDER_NAME = re.compile(r"^#?[A-Za-z0-9-]{1,30}$")
_RETURN_ID = re.compile(r"^[0-9a-f-]{36}$")


def _decision(allow: bool, code: str) -> dict[str, str]:
    return {"decision": "allow" if allow else "deny", "reason": code}


def _deny(code: str) -> dict[str, str]:
    return _decision(False, code)


def _text(value: Any, *, maximum: int = 4096, nonempty: bool = True) -> bool:
    return isinstance(value, str) and len(value) <= maximum and (not nonempty or bool(value.strip()))


def _common(event: Any) -> tuple[str | None, dict[str, Any] | None, str | None]:
    if not isinstance(event, dict):
        return None, None, "HOOK_DENY_INVALID_EVENT"
    name = event.get("event")
    if not isinstance(name, str) or name not in _EVENTS:
        return None, None, "HOOK_DENY_INVALID_EVENT"
    if not _text(event.get("hookEventId"), maximum=128) or not _SAFE_ID.fullmatch(event["hookEventId"]):
        return None, None, "HOOK_DENY_INVALID_EVENT_ID"
    if not _text(event.get("name"), maximum=128) or not _SAFE_ID.fullmatch(event["name"]):
        return None, None, "HOOK_DENY_INVALID_HOOK_NAME"
    if not isinstance(event.get("harnessArn"), str) or not _HARNESS_ARN.fullmatch(event["harnessArn"]):
        return None, None, "HOOK_DENY_INVALID_HARNESS_ID"
    if not isinstance(event.get("sessionId"), str) or not _SESSION_ID.fullmatch(event["sessionId"]):
        return None, None, "HOOK_DENY_INVALID_SESSION_ID"
    context = event.get("context")
    if not isinstance(context, dict):
        return None, None, "HOOK_DENY_MISSING_CONTEXT"
    if context.get("truncated") is True or _has_truncation_preview(context):
        return None, None, "HOOK_DENY_TRUNCATED_CONTEXT"
    if "truncated" in context and type(context["truncated"]) is not bool:
        return None, None, "HOOK_DENY_INVALID_CONTEXT"
    return name, context, None


def _has_truncation_preview(value: Any) -> bool:
    if isinstance(value, dict):
        # AWS uses {"truncated": true, "preview": ...} for replaced fields.
        # Treat any true marker as unevaluable, including malformed variants.
        if value.get("truncated") is True:
            return True
        return any(_has_truncation_preview(child) for child in value.values())
    if isinstance(value, list):
        return any(_has_truncation_preview(child) for child in value)
    return False


def _valid_tool_result(result: Any) -> bool:
    if not isinstance(result, dict):
        return False
    if not isinstance(result.get("toolUseId"), str) or not _SAFE_ID.fullmatch(result["toolUseId"]):
        return False
    content = result.get("content")
    if not isinstance(content, list) or not content:
        return False
    for block in content:
        if not isinstance(block, dict) or set(block) != {"text"} or not _text(block["text"], maximum=24000, nonempty=False):
            return False
    return result.get("status", "success") in {"success", "error"}


def _evaluable_result(result: Any) -> bool:
    # Hook context exposes the tool's result; AWS does not require it to use the
    # InvokeHarness request's toolResult envelope at this callback boundary.
    return result is not None and isinstance(result, (dict, list, str, int, float, bool))


def _valid_invocation_context(context: dict[str, Any]) -> bool:
    if "truncated" in context and context["truncated"] is not False:
        return False
    count = context.get("messageCount")
    messages = context.get("messages")
    if type(count) is not int or count < 1 or not isinstance(messages, list) or count != len(messages):
        return False
    for message in messages:
        if not isinstance(message, dict) or message.get("role") not in {"user", "assistant"}:
            return False
        content = message.get("content")
        if not isinstance(content, list) or not content:
            return False
        for block in content:
            if not isinstance(block, dict):
                return False
            if set(block) == {"text"}:
                if not _text(block["text"], maximum=65536, nonempty=False):
                    return False
            elif set(block) == {"toolResult"} and message["role"] == "user":
                if not _valid_tool_result(block["toolResult"]):
                    return False
            else:
                return False
    return True


def _validated_tool(context: dict[str, Any], *, require_input: bool) -> tuple[str | None, str | None]:
    tool = context.get("toolName")
    tool_type = context.get("toolType")
    tool_use_id = context.get("toolUseId")
    if not _text(tool, maximum=256) or not _text(tool_type, maximum=64) or not _text(tool_use_id, maximum=128):
        return None, "HOOK_DENY_MISSING_TOOL_CONTEXT"
    if not _SAFE_ID.fullmatch(tool_use_id):
        return None, "HOOK_DENY_INVALID_TOOL_CONTEXT"

    if tool_type == "agentcore_gateway":
        parts = tool.split("___", 1)
        if len(parts) != 2 or parts[0] != GATEWAY_NAME or parts[1] not in ALLOWED_GATEWAY:
            return None, "HOOK_DENY_TOOL_NOT_ALLOWED"
        short_name = parts[1]
    elif tool_type == "inline_function":
        if tool not in ALLOWED_INLINE:
            return None, "HOOK_DENY_TOOL_NOT_ALLOWED"
        short_name = tool
    else:
        return None, "HOOK_DENY_TOOL_NOT_ALLOWED"

    if require_input:
        tool_input = context.get("toolInput")
        if not isinstance(tool_input, dict) or _has_truncation_preview(tool_input):
            return None, "HOOK_DENY_INVALID_TOOL_INPUT"
        if not _valid_tool_input(short_name, tool_input):
            return None, "HOOK_DENY_INVALID_TOOL_INPUT"
    return short_name, None


def _valid_tool_input(name: str, args: dict[str, Any]) -> bool:
    if name == "search_products":
        try:
            validate_search(args)
            return True
        except ValueError:
            return False
    if name in {"get_product_details", "check_inventory"}:
        return set(args) == {"product_id"} and isinstance(args.get("product_id"), str) and bool(_PRODUCT_ID.fullmatch(args["product_id"]))
    if name == "compare_products":
        ids = args.get("product_ids")
        return (set(args) == {"product_ids"} and isinstance(ids, list) and 2 <= len(ids) <= 4 and
                all(isinstance(item, str) and _PRODUCT_ID.fullmatch(item) for item in ids) and len(ids) == len(set(ids)))
    if name == "search_store_policies":
        return set(args) <= {"query"} and ("query" not in args or _text(args["query"], maximum=100, nonempty=False))
    if name == "get_my_orders":
        return set(args) <= {"limit"} and ("limit" not in args or (type(args["limit"]) is int and 1 <= args["limit"] <= 10))
    if name == "track_order":
        return set(args) == {"order_name"} and isinstance(args.get("order_name"), str) and bool(_ORDER_NAME.fullmatch(args["order_name"]))
    if name == "request_return":
        ids, reason, order = args.get("line_item_ids"), args.get("reason"), args.get("order_name")
        return (set(args) == {"order_name", "line_item_ids", "reason"} and isinstance(order, str) and bool(_ORDER_NAME.fullmatch(order)) and
                isinstance(ids, list) and 1 <= len(ids) <= 10 and len(ids) == len(set(ids)) and
                all(_text(item, maximum=128) for item in ids) and isinstance(reason, str) and 3 <= len(reason.strip()) <= 500)
    if name == "get_return_status":
        return set(args) == {"return_id"} and isinstance(args.get("return_id"), str) and bool(_RETURN_ID.fullmatch(args["return_id"]))
    return False


def _evaluate(event: Any) -> dict[str, str]:
    name, context, error = _common(event)
    if error:
        return _deny(error)
    assert context is not None

    if name == "before_invocation":
        if not _valid_invocation_context(context):
            return _deny("HOOK_DENY_INVALID_INVOCATION_CONTEXT")
        return _decision(True, "HOOK_ALLOW_VALID_INVOCATION")

    if name == "before_tool_call":
        _, error = _validated_tool(context, require_input=True)
        return _deny(error) if error else _decision(True, "HOOK_ALLOW_APPROVED_TOOL")

    if name == "after_tool_call":
        _, error = _validated_tool(context, require_input=False)
        if error:
            return _deny(error)
        result = context.get("toolResult")
        if not _evaluable_result(result):
            return _deny("HOOK_DENY_INVALID_TOOL_RESULT")
        if "error" in context and not _text(context["error"], maximum=4096, nonempty=False):
            return _deny("HOOK_DENY_INVALID_TOOL_RESULT")
        return _decision(True, "HOOK_ALLOW_VALID_TOOL_RESULT")

    if name == "after_invocation":
        stop_reason = context.get("stopReason")
        usage = context.get("usage")
        if (not _text(stop_reason, maximum=64) or not isinstance(usage, dict) or
                type(usage.get("inputTokens")) is not int or usage["inputTokens"] < 0 or
                type(usage.get("outputTokens")) is not int or usage["outputTokens"] < 0):
            return _deny("HOOK_DENY_INVALID_INVOCATION_RESULT")
        return _decision(True, "HOOK_ALLOW_VALID_INVOCATION_RESULT")

    return _deny("HOOK_DENY_INVALID_EVENT")


def lambda_handler(event: Any, _context: Any) -> dict[str, str]:
    """Return only a decision and a fixed non-sensitive reason code."""
    try:
        return _evaluate(event)
    except Exception:
        return _deny("HOOK_DENY_INTERNAL_ERROR")
