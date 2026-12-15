import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
import commerce.hooks as hooks


SESSION = "12345678-1234-5678-9abc-123456789012"
HARNESS = "arn:aws:bedrock-agentcore:us-east-1:357001292388:harness/novamind-commerce-dev"


def payload(event, context):
    # Common fields and before_invocation context follow AWS's documented hook payload.
    return {
        "hookEventId": "1234abcd-12ab-34cd-56ef-1234567890ab",
        "name": "validate_request",
        "event": event,
        "harnessArn": HARNESS,
        "sessionId": SESSION,
        "context": context,
    }


def invoke(event, context):
    return hooks.lambda_handler(payload(event, context), None)


def decision(event, context):
    return invoke(event, context)["decision"]


@pytest.mark.parametrize("event", ["before_invocation", "before_tool_call", "after_tool_call", "after_invocation"])
def test_missing_null_and_malformed_context_denied(event):
    for context in (None, "context", [], 5):
        assert decision(event, context) == "deny"
    missing = payload(event, {})
    missing.pop("context")
    assert hooks.lambda_handler(missing, None)["decision"] == "deny"


def test_truncated_context_denied_in_all_documented_shapes():
    assert invoke("before_invocation", {"truncated": True, "messageCount": 1, "messages": []})["reason"] == "HOOK_DENY_TRUNCATED_CONTEXT"
    assert invoke("before_tool_call", {"toolInput": {"truncated": True, "preview": "secret"}})["reason"] == "HOOK_DENY_TRUNCATED_CONTEXT"
    assert invoke("after_tool_call", {"toolResult": {"truncated": True, "preview": "secret"}})["reason"] == "HOOK_DENY_TRUNCATED_CONTEXT"
    assert invoke("after_tool_call", {"toolResult": {"truncated": True}})["reason"] == "HOOK_DENY_TRUNCATED_CONTEXT"


def test_invalid_event_types_and_invalid_common_identifiers_denied():
    for event in (None, "unexpected", "BEFORE_INVOCATION", {}):
        assert decision(event, {}) == "deny"
    for field, value in (("hookEventId", ""), ("name", "bad value"), ("harnessArn", "arn:bad"), ("sessionId", "short")):
        item = payload("before_invocation", {"messageCount": 1, "messages": [{"role": "user", "content": [{"text": "hello"}]}]})
        item[field] = value
        assert hooks.lambda_handler(item, None)["decision"] == "deny"


@pytest.mark.parametrize("context", [
    {},
    {"toolType": "inline_function", "toolUseId": "tooluse_abc", "toolInput": {}},
    {"toolName": "get_my_orders", "toolType": "inline_function", "toolUseId": "", "toolInput": {}},
    {"toolName": "get_my_orders", "toolType": "inline_function", "toolUseId": "tooluse_abc"},
])
def test_missing_tool_name_and_required_identifiers_denied(context):
    assert decision("before_tool_call", context) == "deny"


@pytest.mark.parametrize("tool,tool_type", [
    ("shell", "builtin"),
    ("read", "builtin"),
    ("browser", "agentcore_browser"),
    ("code_interpreter", "agentcore_code_interpreter"),
    ("other-gateway___search_products", "agentcore_gateway"),
    ("commerce-catalog___unknown", "agentcore_gateway"),
])
def test_unauthorized_tools_denied(tool, tool_type):
    assert decision("before_tool_call", {"toolName": tool, "toolType": tool_type, "toolUseId": "tooluse_123", "toolInput": {}}) == "deny"


def test_valid_invocation_request_allowed():
    context = {"messageCount": 1, "messages": [{"role": "user", "content": [{"text": "Find a product"}]}]}
    result = invoke("before_invocation", context)
    assert result == {"decision": "allow", "reason": "HOOK_ALLOW_VALID_INVOCATION"}


def test_valid_gateway_mcp_tool_call_allowed():
    context = {"toolName": "commerce-catalog___search_products", "toolType": "agentcore_gateway",
               "toolUseId": "tooluse_123", "toolInput": {"query": "snowboard", "limit": 5}}
    assert invoke("before_tool_call", context)["decision"] == "allow"


@pytest.mark.parametrize("tool,args", [
    ("get_my_orders", {"limit": 5}),
    ("track_order", {"order_name": "#1002"}),
    ("request_return", {"order_name": "#1002", "line_item_ids": ["gid://shopify/LineItem/123"], "reason": "Damaged item"}),
    ("get_return_status", {"return_id": "12345678-1234-5678-9abc-123456789012"}),
])
def test_valid_inline_tool_calls_allowed(tool, args):
    context = {"toolName": tool, "toolType": "inline_function", "toolUseId": "tooluse_123", "toolInput": args}
    assert invoke("before_tool_call", context)["decision"] == "allow"


def test_valid_inline_tool_result_continuation_allowed():
    # AWS documents a user message containing the matching toolResult after a tool_use handoff.
    context = {"messageCount": 1, "messages": [{"role": "user", "content": [{"toolResult": {
        "toolUseId": "tooluse_123", "content": [{"text": "Order #1002 is in transit."}], "status": "success"
    }}]}]}
    result = invoke("before_invocation", context)
    assert result == {"decision": "allow", "reason": "HOOK_ALLOW_VALID_INVOCATION"}


def test_after_inline_tool_call_accepts_documented_result_context():
    context = {"toolName": "track_order", "toolType": "inline_function", "toolUseId": "tooluse_123",
               "toolResult": {"status": "success", "content": [{"text": "Order is in transit"}]}}
    assert invoke("after_tool_call", context)["decision"] == "allow"


def test_invalid_invocation_context_and_malformed_continuation_denied():
    cases = [
        {"messageCount": 1, "messages": []},
        {"messageCount": 2, "messages": [{"role": "user", "content": [{"text": "hi"}]}]},
        {"messageCount": 1, "messages": [{"role": "system", "content": [{"text": "hi"}]}]},
        {"messageCount": 1, "messages": [{"role": "user", "content": [{"toolResult": {"toolUseId": "x", "content": []}}]}]},
    ]
    assert all(decision("before_invocation", item) == "deny" for item in cases)


def test_missing_required_after_tool_and_invocation_fields_denied():
    assert decision("after_tool_call", {"toolName": "track_order", "toolType": "inline_function", "toolUseId": "tooluse_1"}) == "deny"
    assert decision("after_invocation", {"stopReason": "end_turn"}) == "deny"


def test_unexpected_exception_returns_fixed_fail_closed_reason(monkeypatch):
    def explode(_event):
        raise RuntimeError("sensitive payload must not appear")

    monkeypatch.setattr(hooks, "_evaluate", explode)
    result = hooks.lambda_handler(payload("before_invocation", {}), None)
    assert result == {"decision": "deny", "reason": "HOOK_DENY_INTERNAL_ERROR"}
    assert "sensitive" not in str(result)
