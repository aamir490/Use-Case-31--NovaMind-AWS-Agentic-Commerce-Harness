from __future__ import annotations

import json
import copy
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable

import boto3
from botocore.config import Config

GATEWAY_TOOLS = ("search_products", "get_product_details", "compare_products", "check_inventory", "search_store_policies")
GATEWAY_ALLOWED_TOOLS = tuple(f"commerce-catalog___{name}" for name in GATEWAY_TOOLS)
INLINE_SCHEMAS: dict[str, dict[str, Any]] = {
    "get_my_orders": {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 10}}, "additionalProperties": False},
    "track_order": {"type": "object", "properties": {"order_name": {"type": "string", "maxLength": 32}}, "required": ["order_name"], "additionalProperties": False},
    "request_return": {"type": "object", "properties": {"order_name": {"type": "string", "maxLength": 32}, "line_item_ids": {"type": "array", "maxItems": 10, "items": {"type": "string"}}, "reason": {"type": "string", "maxLength": 500}}, "required": ["order_name", "line_item_ids", "reason"], "additionalProperties": False},
    "get_return_status": {"type": "object", "properties": {"return_id": {"type": "string", "maxLength": 80}}, "required": ["return_id"], "additionalProperties": False},
}


def inline_tools() -> list[dict[str, Any]]:
    descriptions = {"get_my_orders": "Read the authenticated customer's orders", "track_order": "Track an owned order by order name", "request_return": "Prepare a return eligibility proposal; does not create a request", "get_return_status": "Read the authenticated customer's internal return status"}
    return [{"type": "inline_function", "name": name, "config": {"inlineFunction": {"description": descriptions[name], "inputSchema": schema}}} for name, schema in INLINE_SCHEMAS.items()]


def validate_inline_arguments(name: str, args: Any) -> dict[str, Any]:
    if name not in INLINE_SCHEMAS or not isinstance(args, dict):
        raise ValueError("invalid inline tool request")
    allowed = set(INLINE_SCHEMAS[name]["properties"])
    required = set(INLINE_SCHEMAS[name].get("required", []))
    if set(args) - allowed or required - set(args):
        raise ValueError("invalid inline tool arguments")
    if name == "get_my_orders" and "limit" in args and (type(args["limit"]) is not int or not 1 <= args["limit"] <= 10):
        raise ValueError("invalid inline tool arguments")
    if name == "track_order" and (not isinstance(args["order_name"], str) or not __import__("re").fullmatch(r"#?[A-Za-z0-9-]{1,30}", args["order_name"])):
        raise ValueError("invalid inline tool arguments")
    if name == "request_return":
        ids, reason, order = args["line_item_ids"], args["reason"], args["order_name"]
        if (not isinstance(order, str) or not __import__("re").fullmatch(r"#?[A-Za-z0-9-]{1,30}", order) or
            not isinstance(ids, list) or not 1 <= len(ids) <= 10 or len(ids) != len(set(ids)) or
            any(not isinstance(x, str) or len(x) > 128 for x in ids) or
            not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500):
            raise ValueError("invalid inline tool arguments")
    if name == "get_return_status" and (not isinstance(args["return_id"], str) or not __import__("re").fullmatch(r"[0-9a-f-]{36}", args["return_id"])):
        raise ValueError("invalid inline tool arguments")
    return args


def gateway_tool(gateway_arn: str) -> dict[str, Any]:
    return {"type": "agentcore_gateway", "name": "commerce-catalog", "config": {"agentCoreGateway": {"gatewayArn": gateway_arn, "outboundAuth": {"awsIam": {}}}}}


@dataclass
class Handoff:
    tool_use_id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class StreamResult:
    text: str = ""
    stop_reason: str | None = None
    handoffs: list[Handoff] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    model_latency_ms: int = 0
    hook_denied: set[str] = field(default_factory=set)
    failed: bool = False
    failure_reason: str | None = None
    inline_authorization_observed: bool = False
    tool_authorizations: int = 0
    tool_sequence: list[tuple[str, str]] = field(default_factory=list)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)


def assemble_stream(events: Iterable[dict[str, Any]]) -> StreamResult:
    """Parse only complete indexed blocks; never treat intermediate Gateway toolUse as inline handoff."""
    result = StreamResult()
    blocks: dict[int, dict[str, Any]] = {}
    for event in events:
        if "runtimeClientError" in event or any(key in event for key in ("internalServerException", "throttlingException", "validationException", "accessDeniedException", "resourceNotFoundException")):
            result.failed = True
            result.failure_reason = "harness_stream_error"
        if "messageStart" in event:
            blocks.clear()
        if "contentBlockStart" in event:
            start = event["contentBlockStart"]
            index = int(start.get("contentBlockIndex", 0))
            blocks[index] = dict(start.get("start", {}))
        if "contentBlockDelta" in event:
            delta = event["contentBlockDelta"]
            index = int(delta.get("contentBlockIndex", 0))
            entry = blocks.setdefault(index, {})
            d = delta.get("delta", {})
            if "text" in d:
                entry["text"] = entry.get("text", "") + d["text"]
            elif "toolUse" in d:
                entry["input_json"] = entry.get("input_json", "") + d["toolUse"].get("input", "")
        if "contentBlockStop" in event:
            index = int(event["contentBlockStop"].get("contentBlockIndex", 0))
            entry = blocks.pop(index, {})
            if "text" in entry:
                result.text += entry["text"]
            if "toolResult" in entry:
                completed_id = entry["toolResult"].get("toolUseId")
                result.handoffs = [h for h in result.handoffs if h.tool_use_id != completed_id]
            if "toolUse" in entry:
                use = entry["toolUse"]
                use_type = use.get("type")
                tool_name = str(use.get("name", ""))
                if use_type in {"server_tool_use", "mcp_tool_use"} or (use_type is None and tool_name not in INLINE_SCHEMAS):
                    result.tool_calls.append({"name": tool_name, "success": None, "source": "gateway"})
                    result.tool_sequence.append(("gateway", str(use.get("toolUseId", ""))))
                    continue
                if use_type not in {None, "tool_use"}:
                    result.failed = True
                    result.failure_reason = "unexpected_tool_type"
                    continue
                try:
                    if len(entry.get("input_json", "")) > 8000:
                        raise ValueError("tool input too large")
                    args = json.loads(entry.get("input_json", "{}"))
                except (ValueError, TypeError):
                    result.failed = True
                    result.failure_reason = "invalid_tool_input"
                    continue
                if isinstance(args, dict):
                    tool_id = str(use.get("toolUseId", ""))
                    result.handoffs.append(Handoff(tool_id, str(use.get("name", "")), args))
                    result.tool_sequence.append(("inline", tool_id))
                else:
                    result.failed = True
                    result.failure_reason = "invalid_tool_input"
        hook = event.get("hookEvent", {})
        if hook.get("name") == "authorize_tool" and hook.get("type") == "before_tool_call" and hook.get("decision") == "allow":
            result.inline_authorization_observed = True
            result.tool_authorizations += 1
        if "hookEvent" in event and event["hookEvent"].get("decision") == "deny":
            result.hook_denied.add(str(event["hookEvent"].get("toolUseId", "")))
            # Hook events need not expose a tool-use ID; abort conservatively.
            result.failed = True
            result.failure_reason = "hook_denied"
        metadata = event.get("metadata")
        if metadata:
            usage = metadata.get("usage", {})
            result.input_tokens += int(usage.get("inputTokens", 0) or 0)
            result.output_tokens += int(usage.get("outputTokens", 0) or 0)
            result.model_latency_ms += int((metadata.get("metrics") or {}).get("latencyMs", 0) or 0)
        stop = event.get("messageStop")
        if stop:
            result.stop_reason = stop.get("stopReason")
    if result.stop_reason != "tool_use":
        result.handoffs.clear()
    return result


class HarnessAdapter:
    def __init__(self, harness_arn: str, gateway_arn: str, region: str, before_request: Any = None):
        if not harness_arn or not gateway_arn:
            raise ValueError("Harness and Gateway ARNs are required")
        self.harness_arn, self.gateway_arn = harness_arn, gateway_arn
        self.before_request = before_request
        self.client = boto3.client("bedrock-agentcore", region_name=region, config=Config(read_timeout=115, connect_timeout=4, retries={"max_attempts": 1, "mode": "standard"}))

    def invoke(self, session_id: str, trusted_user_id: str, prompt: str, tool_results: list[dict[str, Any]] | None = None) -> StreamResult:
        if len(session_id) < 33 or len(prompt) > 4000:
            raise ValueError("invalid invocation bounds")
        tools = [gateway_tool(self.gateway_arn), *inline_tools()]
        content: list[dict[str, Any]] = [{"text": prompt}]
        if tool_results:
            content = tool_results
        if self.before_request:
            self.before_request()
        response = self.client.invoke_harness(harnessArn=self.harness_arn, runtimeSessionId=session_id, runtimeUserId=trusted_user_id, messages=[{"role": "user", "content": content}], allowedTools=[*(f"@commerce-catalog/{name}" for name in GATEWAY_ALLOWED_TOOLS), *(f"@{name}" for name in INLINE_SCHEMAS)], tools=tools)
        return assemble_stream(response["stream"])

    def invoke_with_handoffs(self, session_id: str, trusted_user_id: str, prompt: str,
                             execute: Any, *, max_handoffs: int = 4, deadline_seconds: int = 110) -> StreamResult:
        """Execute only the current pending inline call, then await a new handoff boundary."""
        import time
        deadline = time.monotonic() + deadline_seconds
        aggregate = StreamResult()
        seen: set[str] = set()
        continuation = None
        pending: list[Handoff] = []
        pending_authorizations = 0

        def fail(reason):
            aggregate.failed = True
            aggregate.failure_reason = reason
            return aggregate

        while True:
            if time.monotonic() >= deadline:
                return fail("deadline")
            try:
                current = self.invoke(session_id, trusted_user_id, prompt if continuation is None else "", continuation)
            except Exception:
                # Preserve accumulated metadata without storing exception text or payloads.
                return fail("invoke_or_stream_exception")
            aggregate.text += current.text
            aggregate.input_tokens += current.input_tokens
            aggregate.output_tokens += current.output_tokens
            aggregate.model_latency_ms += current.model_latency_ms
            aggregate.tool_calls.extend(current.tool_calls)
            aggregate.stop_reason = current.stop_reason
            aggregate.hook_denied |= current.hook_denied
            if current.failed:
                return fail(current.failure_reason or "stream_failed")
            if current.stop_reason == "end_turn":
                return fail("pending_handoff_at_terminal_stop") if pending else aggregate
            if current.stop_reason != "tool_use":
                return fail("unexpected_stop")
            if len(seen) >= max_handoffs:
                return fail("handoff_limit")
            if time.monotonic() >= deadline:
                return fail("deadline")
            if current.handoffs:
                if pending:
                    return fail("ambiguous_handoff_order")
                sequence = current.tool_sequence
                first = next((i for i, (source, _) in enumerate(sequence) if source == "inline"), None)
                if first is None:
                    return fail("missing_handoff")
                end = first
                while end < len(sequence) and sequence[end][0] == "inline":
                    end += 1
                if end < len(sequence) or current.tool_authorizations > len(sequence):
                    return fail("ambiguous_handoff_order")
                ids = [tool_id for _, tool_id in sequence[first:end]]
                pending = [h for h in current.handoffs if h.tool_use_id in ids]
                if [h.tool_use_id for h in pending] != ids or len(current.handoffs) != len(pending):
                    return fail("ambiguous_handoff_order")
                if any(not x or x in seen for x in ids) or len(ids) != len(set(ids)):
                    return fail("invalid_or_replayed_handoff")
                if any(h.name not in INLINE_SCHEMAS for h in pending):
                    return fail("unapproved_inline_tool")
                if len(seen) + len(pending) > max_handoffs:
                    return fail("handoff_limit")
                try:
                    for h in pending:
                        validate_inline_arguments(h.name, h.arguments)
                except ValueError:
                    return fail("invalid_inline_arguments")
                # Hook events have no toolUseId. Count earlier Gateway calls first.
                # An allow for a later Gateway call must not authorize an inline call.
                pending_authorizations = max(0, min(current.tool_authorizations - first, len(pending)))
            elif pending:
                if current.tool_sequence or current.tool_authorizations > 1:
                    return fail("ambiguous_handoff_order")
                pending_authorizations += current.tool_authorizations
            else:
                return fail("missing_handoff")
            if pending_authorizations < 1:
                return fail("missing_or_ambiguous_authorization")
            handoff = pending.pop(0)
            pending_authorizations -= 1
            seen.add(handoff.tool_use_id)
            try:
                value = execute(handoff.name, handoff.arguments)
                encoded = _bounded_json(value)
                decoded = json.loads(encoded)
                status = "error" if isinstance(decoded, dict) and "error" in decoded else "success"
            except Exception:
                encoded = '{"error":"The requested operation is unavailable."}'
                status = "error"
            aggregate.tool_calls.append({"name": handoff.name, "success": status == "success", "source": "inline"})
            continuation = [{"toolResult": {"toolUseId": handoff.tool_use_id,
                                            "content": [{"text": encoded}], "status": status}}]


def new_runtime_session_id() -> str:
    return str(uuid.uuid4())


def _bounded_json(value: Any, max_chars: int = 8000) -> str:
    safe = copy.deepcopy(value)
    def encode() -> str:
        return json.dumps(safe, separators=(",", ":"), ensure_ascii=False)
    while len(encode()) > max_chars:
        if isinstance(safe, dict) and isinstance(safe.get("items"), list) and safe["items"]:
            safe["items"].pop()
            safe["truncated"] = True
            continue
        changed = False
        if isinstance(safe, dict):
            for item in safe.get("items", []) if isinstance(safe.get("items"), list) else []:
                if isinstance(item, dict) and isinstance(item.get("line_items"), list) and item["line_items"]:
                    item["line_items"].pop()
                    safe["truncated"] = True
                    changed = True
                    break
        if changed:
            continue
        return json.dumps({"error": "Result exceeded the safe response limit.", "truncated": True}, separators=(",", ":"))
    return encode()
