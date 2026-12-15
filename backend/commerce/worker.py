from __future__ import annotations

import os
import time
import uuid
from decimal import Decimal
from typing import Any

import boto3
from botocore.exceptions import ClientError

from .harness import HarnessAdapter
from .security import redact
from .business import inline_handler, shopify_client
from .telemetry import emit_event


def acquire_model_slot(table: Any, context: Any, interval_seconds: int = 4) -> None:
    """Serialize model requests through a DynamoDB token slot below the observed 20 RPM."""
    key = {"PK": "SYSTEM#RATE_LIMIT", "SK": "HARNESS#MODEL"}
    while True:
        now = time.time()
        remaining = max(0.0, (context.get_remaining_time_in_millis() - 5000) / 1000) if context else 110.0
        if remaining <= 0:
            raise TimeoutError("model rate slot exceeded job deadline")
        try:
            table.update_item(
                Key=key,
                UpdateExpression="SET next_allowed_at=:next",
                ConditionExpression="attribute_not_exists(next_allowed_at) OR next_allowed_at <= :now",
                ExpressionAttributeValues={
                    ":next": Decimal(str(now + interval_seconds)),
                    ":now": Decimal(str(now)),
                },
            )
            return
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
            slot = table.get_item(Key=key, ConsistentRead=True).get("Item", {}).get("next_allowed_at", now + interval_seconds)
            delay = max(0.01, float(slot) - time.time())
            if delay >= remaining:
                raise TimeoutError("model rate slot exceeded job deadline")
            time.sleep(delay)


def lambda_handler(event: dict[str, Any], context: Any):
    """Async worker claims owner-scoped jobs and records a bounded, redacted terminal result."""
    table_name = os.environ["STATE_TABLE_NAME"]
    table = boto3.resource("dynamodb").Table(table_name)
    job_id, owner = str(event.get("job_id", "")), str(event.get("owner", ""))
    if not job_id or not owner or len(owner) != 64:
        return {"status": "REJECTED"}
    key = {"PK": f"OWNER#{owner}", "SK": f"JOB#{job_id}"}
    now = int(time.time())
    fencing = str(uuid.uuid4())
    try:
        row = table.get_item(Key=key, ConsistentRead=True).get("Item")
        if not row or row.get("expires_at", 0) <= now or row.get("status") != "PENDING":
            return {"status": "NOOP"}
        table.update_item(Key=key, UpdateExpression="SET #s=:running, lease_until=:lease, fencing_token=:fence", ConditionExpression="#s=:queued AND expires_at > :now", ExpressionAttributeNames={"#s": "status"}, ExpressionAttributeValues={":running": "RUNNING", ":queued": "PENDING", ":now": now, ":lease": min(now + 125, int(row["expires_at"])), ":fence": fencing})
    except ClientError:
        return {"status": "NOOP"}
    started = time.monotonic()
    session_id = str(row.get("runtime_session_id") or uuid.uuid4())
    result = None
    try:
        adapter = HarnessAdapter(os.environ["HARNESS_ARN"], os.environ["GATEWAY_ARN"], os.getenv("AWS_REGION", "us-east-1"), before_request=lambda: acquire_model_slot(table, context))
        result = adapter.invoke_with_handoffs(session_id, owner,
                str(row.get("invocation_prompt", row.get("prompt", ""))), lambda name, args: inline_handler(name, args, owner, table, shopify_client()),
                max_handoffs=4, deadline_seconds=min(110, max(1, int(int(row["expires_at"]) - time.time()))))
        if result.failed or result.stop_reason not in {"end_turn", "tool_use", "hook_stopped"}:
            raise RuntimeError("incomplete harness response")
        status = "SUCCEEDED" if result.stop_reason == "end_turn" else "FAILED"
        public = {"text": redact(result.text, 12000), "stop_reason": result.stop_reason}
        table.update_item(Key=key, UpdateExpression="SET #s=:status, #r=:result, completed_at=:now REMOVE lease_until", ConditionExpression="#s=:running AND fencing_token=:fence", ExpressionAttributeNames={"#s": "status", "#r": "result"}, ExpressionAttributeValues={":status": status, ":result": public, ":now": int(time.time()), ":running": "RUNNING", ":fence": fencing})
        if row.get("conversation_id") and row.get("conversation_v") != 1:
            table.update_item(Key={"PK": f"OWNER#{owner}", "SK": f"CONVERSATION#{row['conversation_id']}"}, UpdateExpression="SET last_job_id=:job, updated_at=:now", ExpressionAttributeValues={":job": job_id, ":now": int(time.time())})
        try:
            emit_event(table, job_id=job_id, owner=owner, harness_execution_id=session_id, duration_ms=int((time.monotonic()-started)*1000), status=status, tool_calls=result.tool_calls, input_tokens=result.input_tokens, output_tokens=result.output_tokens, model_latency_ms=result.model_latency_ms)
        except Exception:
            pass
        return {"status": status}
    except Exception as exc:
        # Sanitized failure, bounded retry is owned by Lambda async config; duplicate invocation cannot re-claim RUNNING.
        try:
            table.update_item(Key=key, UpdateExpression="SET #s=:failed, public_error=:error, completed_at=:now REMOVE lease_until", ConditionExpression="#s=:running AND fencing_token=:fence", ExpressionAttributeNames={"#s": "status"}, ExpressionAttributeValues={":failed": "FAILED", ":error": "The request could not be completed.", ":now": int(time.time()), ":running": "RUNNING", ":fence": fencing})
            if row.get("conversation_id") and row.get("conversation_v") != 1:
                table.update_item(Key={"PK": f"OWNER#{owner}", "SK": f"CONVERSATION#{row['conversation_id']}"}, UpdateExpression="SET last_job_id=:job, updated_at=:now", ExpressionAttributeValues={":job": job_id, ":now": int(time.time())})
            try:
                emit_event(table, job_id=job_id, owner=owner, harness_execution_id=session_id, duration_ms=int((time.monotonic()-started)*1000), status="FAILED", error_type=(type(exc).__name__ + ":" + result.failure_reason if result is not None and result.failure_reason else type(exc).__name__), tool_calls=result.tool_calls if result is not None else None, input_tokens=result.input_tokens if result is not None else None, output_tokens=result.output_tokens if result is not None else None, model_latency_ms=result.model_latency_ms if result is not None else None)
            except Exception:
                pass
        except ClientError:
            pass
        return {"status": "FAILED", "error_type": type(exc).__name__}
