from __future__ import annotations

import json
import logging
import time
from typing import Any

from .security import redact

logger = logging.getLogger("novamind.commerce")


def emit_event(table: Any, *, job_id: str, owner: str, harness_execution_id: str,
               duration_ms: int, status: str, tool_calls: list[dict[str, Any]] | None = None,
               input_tokens: int | None = None, output_tokens: int | None = None,
               model_latency_ms: int | None = None,
               error_type: str | None = None) -> None:
    """Persist a strict telemetry allowlist; never serialize prompts, tool arguments, or results."""
    now = int(time.time())
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    item: dict[str, Any] = {"PK": f"METRIC#{day}", "SK": f"{now:010d}#{job_id}",
        "entity_type": "telemetry", "correlation_id": job_id, "job_id": job_id,
        "owner": owner, "harness_execution_id": harness_execution_id,
        "duration_ms": max(0, int(duration_ms)), "status": status,
        "tool_calls": [{"name": str(x.get("name", ""))[:64], "success": x.get("success") if isinstance(x.get("success"), bool) else None, "source": str(x.get("source", "harness"))[:16]} for x in (tool_calls or [])[:8]],
        "created_at": now, "ttl": now + 90 * 86400}
    if input_tokens is not None:
        item["input_tokens"] = max(0, int(input_tokens))
    if output_tokens is not None:
        item["output_tokens"] = max(0, int(output_tokens))
    if model_latency_ms is not None:
        item["model_latency_ms"] = max(0, int(model_latency_ms))
    if error_type:
        item["error_type"] = redact(error_type, 80)
    logger.info(json.dumps({k: item[k] for k in ("correlation_id", "duration_ms", "status", "tool_calls", "error_type") if k in item}, separators=(",", ":")))
    table.put_item(Item=item)
