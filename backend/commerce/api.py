from __future__ import annotations

import json
import hashlib
import os
import time
import uuid
from contextvars import ContextVar
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from mangum import Mangum
from botocore.exceptions import ClientError

from .config import Settings
from . import conversations as chat
from .domain import ApprovalDecision, JobSubmit, MappingProvision, ReturnConfirmation, ReturnProposal
from .security import Forbidden, Principal, owner_key, principal_from_gateway_context
from .business import BusinessError, MappingRepository, inline_handler, shopify_client

settings = Settings.load()
_gateway_principal: ContextVar[Principal | None] = ContextVar("gateway_principal", default=None)
app = FastAPI(title="NovaMind Commerce API", version="0.1.0", docs_url=None, redoc_url=None)
app.add_middleware(CORSMiddleware, allow_origins=list(settings.allowed_origins), allow_methods=["GET", "POST", "OPTIONS"], allow_headers=["Authorization", "Content-Type", "Idempotency-Key"], allow_credentials=False)
_lambda_adapter = Mangum(app, lifespan="off")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH"}:
        try:
            content_length = int(request.headers.get("content-length", "0"))
        except ValueError:
            content_length = 65_537
        if content_length > 65_536:
            response = JSONResponse({"detail": "request body too large"}, status_code=413)
            response.headers.update({"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'"})
            return response
        body = await request.body()
        if len(body) > 65_536:
            response = JSONResponse({"detail": "request body too large"}, status_code=413)
            response.headers.update({"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'"})
            return response
        sent = False

        async def receive():
            nonlocal sent
            if sent:
                return {"type": "http.request", "body": b"", "more_body": False}
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        request._receive = receive
    response = await call_next(request)
    response.headers.update({"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'"})
    return response


def _principal(authorization: str | None) -> Principal:
    if settings.mode == "local-demo":
        if authorization != "Bearer local-demo-customer":
            raise HTTPException(401, "unauthorized")
        return Principal("local-customer-0001", frozenset({"Customer"}), {})
    # Only the Lambda boundary loads this context, from API Gateway's verified JWT authorizer claims.
    principal = _gateway_principal.get()
    if principal is None:
        raise HTTPException(401, "trusted API Gateway authorizer context required")
    return principal


def _table():
    if settings.mode == "local-demo":
        raise HTTPException(503, "local demo fixtures are not enabled for persistent operations")
    import boto3
    return boto3.resource("dynamodb", region_name=settings.region).Table(settings.table_name)


def _ddb_item(item: dict[str, Any]) -> dict[str, Any]:
    from boto3.dynamodb.types import TypeSerializer
    serializer = TypeSerializer()
    return {key: serializer.serialize(value) for key, value in item.items()}


def _ddb_transaction(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Serialize resource-style Python values once for the low-level DynamoDB client."""
    encoded = []
    for action in items:
        name, operation = next(iter(action.items()))
        operation = dict(operation)
        for field in ("Item", "Key", "ExpressionAttributeValues"):
            if field in operation:
                operation[field] = _ddb_item(operation[field])
        encoded.append({name: operation})
    return encoded


def _admin(principal: Principal) -> None:
    if not principal.is_admin:
        raise HTTPException(403, "forbidden")


def _owner_return_items(table: Any, owner: str) -> list[dict[str, Any]]:
    items, key = [], None
    while True:
        args = {"KeyConditionExpression": "PK = :pk AND begins_with(SK, :sk)",
                "ExpressionAttributeValues": {":pk": f"OWNER#{owner}", ":sk": "RETURN#"},
                "ConsistentRead": True}
        if key:
            args["ExclusiveStartKey"] = key
        page = table.query(**args)
        items.extend(page.get("Items", []))
        key = page.get("LastEvaluatedKey")
        if not key:
            return items


def _active_return_status(status: Any) -> bool:
    return status in {"PENDING_APPROVAL", "APPROVED"}


def _overlap(order_name: str, line_ids: list[str], existing: list[dict[str, Any]]) -> bool:
    requested = set(line_ids)
    return any(row.get("order_name") == order_name and _active_return_status(row.get("status"))
               and requested.intersection(row.get("line_item_ids", [])) for row in existing)


def _return_guard_key(order_name: str, line_id: str) -> dict[str, str]:
    digest = hashlib.sha256(f"{order_name}\0{line_id}".encode()).hexdigest()
    return {"PK": "RETURN_GUARD", "SK": f"ORDER_ITEM#{digest}"}


@app.get("/health")
def health():
    ready = settings.mode == "local-demo" or (settings.harness_arn != "UNBOUND" and settings.gateway_arn.startswith("arn:"))
    return {"status": "ok", "mode": settings.mode, "capabilities": "local-demo" if settings.mode == "local-demo" else "configured" if ready else "not-ready"}


@app.get("/catalog/products")
def catalog_products(query: str, limit: int = 10, authorization: str | None = Header(default=None),
                     catalog_view: int = 0, product_type: str = "", currency: str = "", min_price: str = "",
                     max_price: str = "", in_stock: bool = False, sort: str = "relevance", gift_cards: str = "exclude"):
    _principal(authorization)
    if len(query) > 100 or not 1 <= limit <= 20 or catalog_view not in {0, 1}:
        raise HTTPException(422, "invalid catalog search")
    try:
        if catalog_view == 1:
            return shopify_client().browse_products(query, limit, product_type=product_type, currency=currency,
                min_price=min_price, max_price=max_price, in_stock=in_stock, sort=sort, gift_cards=gift_cards)
        if not query.strip():
            raise ValueError("invalid catalog search")
        from .tools import resolve
        return resolve("search_products", {"query": query, "limit": limit})
    except ValueError as exc:
        raise HTTPException(422, "invalid catalog filters") from exc
    except Exception as exc:
        raise HTTPException(503, "catalog unavailable") from exc


@app.post("/catalog/compare")
def catalog_compare(body: dict[str, Any], authorization: str | None = Header(default=None)):
    _principal(authorization)
    try:
        from .tools import resolve
        return resolve("compare_products", body)
    except ValueError as exc:
        raise HTTPException(422, "invalid comparison") from exc
    except Exception as exc:
        raise HTTPException(503, "catalog unavailable") from exc


@app.get("/me")
def me(authorization: str | None = Header(default=None)):
    p = _principal(authorization)
    return {"role": "Admin" if p.is_admin else "Customer"}


@app.post("/agent/jobs", status_code=202)
async def submit_job(body: JobSubmit, authorization: str | None = Header(default=None), idempotency_key: str | None = Header(default=None)):
    p = _principal(authorization)
    if settings.mode != "local-demo" and (settings.harness_arn == "UNBOUND" or not settings.harness_arn.startswith("arn:")):
        raise HTTPException(503, "managed Harness binding is not complete")
    if len(body.prompt) > settings.max_prompt_chars or not idempotency_key or len(idempotency_key) > 100:
        raise HTTPException(422, "invalid job request")
    owner = owner_key(p.subject)
    request_hash = hashlib.sha256((body.prompt + "\0" + (body.conversation_id or "")).encode()).hexdigest()
    conversation_id = body.conversation_id or str(uuid.uuid5(uuid.NAMESPACE_URL, f"{owner}:conversation:{idempotency_key}"))
    job_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{owner}:{idempotency_key}"))
    now = int(time.time())
    table = _table()
    existing = chat.get(table, owner, 'JOB', job_id)
    def replay(row):
        if row.get('request_hash') != request_hash:
            raise HTTPException(409, 'idempotency key conflict')
        chat.owned(table, owner, row.get('conversation_id', ''), now)
        return {'job_id': job_id, 'conversation_id': row['conversation_id'], 'status': chat.status(row, now), 'poll_after_ms': 1200, 'conversation_contract': 1}
    if existing:
        return replay(existing)
    if body.conversation_id is not None:
        previous = chat.owned(table, owner, conversation_id, now)
    else:
        previous = chat.get(table, owner, 'CONVERSATION', conversation_id)
        if previous is not None:
            raise HTTPException(409, 'conversation already exists; refresh history')
    if previous and previous.get('state', 'active') != 'active':
        raise HTTPException(409, 'restore archived conversation before submitting')
    ids = chat.job_ids(previous) if previous else []
    if previous and 'job_ids' not in previous and not ids:
        raise HTTPException(409, 'legacy conversation history unavailable; start a new chat')
    if len(ids) >= chat.MAX_TURNS:
        raise HTTPException(409, 'conversation turn limit reached; start a new chat')
    if ids and chat.status(chat.available_job(table, owner, conversation_id, ids[-1], now), now) in chat.ACTIVE:
        raise HTTPException(409, 'conversation already has an active job')
    invocation_prompt, context_turns = chat.build_context(table, owner, conversation_id, ids, body.prompt, now, min(settings.max_prompt_chars, 4000))
    conversation_row = {**(previous or {}), **chat.key(owner, 'CONVERSATION', conversation_id),
        'entity_type': 'conversation', 'state': 'active', 'title': (previous or {}).get('title', 'Conversation'),
        'created_at': (previous or {}).get('created_at', now), 'updated_at': now, 'ttl': now + 30 * 86400,
        'job_ids': [*ids, job_id], 'last_job_id': job_id, 'revision': int((previous or {}).get('revision', 0))+1,
        'legacy_history': bool(previous and previous.get('legacy_history', 'job_ids' not in previous))}
    if previous is None:
        from .security import redact
        conversation_row['title'] = redact(' '.join(body.prompt.split()), 72) or 'Conversation'
    item = {**chat.key(owner, 'JOB', job_id), 'status': 'PENDING', 'created_at': now,
        'expires_at': now + settings.max_job_seconds, 'ttl': now + 7 * 86400, 'request_hash': request_hash,
        'prompt': body.prompt, 'invocation_prompt': invocation_prompt, 'context_turns': context_turns,
        'conversation_id': conversation_id, 'conversation_v': 1, 'entity_type': 'job'}
    try:
        table.meta.client.transact_write_items(TransactItems=_ddb_transaction([
            chat.conversation_put(table, owner, conversation_id, previous, conversation_row),
            {'Put': {'TableName': table.name, 'Item': item, 'ConditionExpression': 'attribute_not_exists(PK)'}}]))
    except ClientError as exc:
        existing = chat.get(table, owner, 'JOB', job_id)
        if existing:
            return replay(existing)
        if exc.response.get('Error', {}).get('Code') in {'TransactionCanceledException', 'ConditionalCheckFailedException'}:
            raise HTTPException(409, 'conversation changed; refresh') from exc
        raise HTTPException(503, 'job storage unavailable') from exc
    # Dispatch only opaque ID, using Lambda async invocation; secret/auth are read by worker from trusted state.
    try:
        worker = os.getenv("WORKER_FUNCTION_NAME")
        if not worker:
            raise RuntimeError("worker configuration missing")
        boto3_client = __import__("boto3").client("lambda", region_name=settings.region)
        boto3_client.invoke(FunctionName=worker, InvocationType="Event", Payload=json.dumps({"job_id": job_id, "owner": owner}).encode())
    except Exception as exc:
        table.update_item(Key={"PK": f"OWNER#{owner}", "SK": f"JOB#{job_id}"}, UpdateExpression="SET #s=:failed, public_error=:error", ConditionExpression="#s=:queued", ExpressionAttributeNames={"#s": "status"}, ExpressionAttributeValues={":failed": "FAILED", ":queued": "PENDING", ":error": "Job dispatch unavailable"})
        raise HTTPException(503, "job dispatch unavailable") from exc
    return {"job_id": job_id, "conversation_id": conversation_id, "status": "PENDING", "poll_after_ms": 1200, "conversation_contract": 1}


@app.get("/agent/jobs/{job_id}")
def job_status(job_id: str, authorization: str | None = Header(default=None)):
    p = _principal(authorization)
    if settings.mode == "local-demo":
        return {"job_id": job_id, "status": "FAILED", "error": "demo worker unavailable"}
    item = _table().get_item(Key={"PK": f"OWNER#{owner_key(p.subject)}", "SK": f"JOB#{job_id}"}, ConsistentRead=True).get("Item")
    if not item or int(item.get('ttl', 0)) <= int(time.time()):
        raise HTTPException(404, "not found")
    if item.get('conversation_id'):
        linked = chat.get(_table(), owner_key(p.subject), 'CONVERSATION', item['conversation_id'])
        if (linked and not chat.visible(linked, int(time.time()))) or (item.get('conversation_v') == 1 and not linked):
            raise HTTPException(404, 'not found')
    if item.get("expires_at", 0) < int(time.time()) and item.get("status") in {"PENDING", "QUEUED", "RUNNING"}:
        try:
            _table().update_item(Key={"PK": f"OWNER#{owner_key(p.subject)}", "SK": f"JOB#{job_id}"}, UpdateExpression="SET #s=:expired", ConditionExpression="#s=:current", ExpressionAttributeNames={"#s":"status"}, ExpressionAttributeValues={":expired":"EXPIRED", ":current":item["status"]})
        except ClientError:
            current = chat.get(_table(), owner_key(p.subject), 'JOB', job_id)
            if current and current.get('status') not in chat.ACTIVE:
                return {"job_id": job_id, "status": current["status"], "result": current.get("result"), "error": current.get("public_error")}
        return {"job_id": job_id, "status": "EXPIRED"}
    return {"job_id": job_id, "status": item["status"], "result": item.get("result"), "error": item.get("public_error")}


@app.get("/conversations")
def conversations(authorization: str | None = Header(default=None), cursor: str | None = None):
    p = _principal(authorization)
    if settings.mode == 'local-demo':
        return {'conversation_contract': 1, 'items': [], 'cursor': None}
    return chat.list_conversations(_table(), owner_key(p.subject), int(time.time()), cursor)


@app.get("/conversations/{conversation_id}")
def conversation(conversation_id: str, authorization: str | None = Header(default=None), before: int | None = None):
    p = _principal(authorization)
    if settings.mode == 'local-demo':
        raise HTTPException(404, 'not found')
    if before is not None and not 1 <= before <= chat.MAX_TURNS:
        raise HTTPException(422, 'invalid history cursor')
    table, owner, now = _table(), owner_key(p.subject), int(time.time())
    row = chat.owned(table, owner, conversation_id, now)
    return chat.history(table, owner, conversation_id, row, now, before)


@app.post("/conversations/{conversation_id}")
def change_conversation(conversation_id: str, body: dict[str, Any], authorization: str | None = Header(default=None)):
    p = _principal(authorization)
    if set(body) - {'action', 'title'} or not isinstance(body.get('action'), str):
        raise HTTPException(422, 'invalid conversation action')
    return chat.change(_table(), owner_key(p.subject), conversation_id, body['action'], body.get('title'), int(time.time()), _ddb_transaction)


@app.get("/returns")
def returns(authorization: str | None = Header(default=None)):
    p = _principal(authorization)
    if settings.mode == "local-demo":
        return {"items": []}
    result = _table().query(KeyConditionExpression="PK = :pk AND begins_with(SK, :sk)", ExpressionAttributeValues={":pk": f"OWNER#{owner_key(p.subject)}", ":sk": "RETURN#"})
    fields = ("return_id", "status", "order_name", "line_item_ids", "created_at", "updated_at")
    return {"items": [{k: item[k] for k in fields if k in item} for item in result.get("Items", [])]}


@app.get("/returns/{return_id}")
def return_status(return_id: str, authorization: str | None = Header(default=None)):
    p = _principal(authorization)
    item = _table().get_item(Key={"PK": f"OWNER#{owner_key(p.subject)}", "SK": f"RETURN#{return_id}"}, ConsistentRead=True).get("Item") if settings.mode != "local-demo" else None
    if not item:
        raise HTTPException(404, "not found")
    fields = ("return_id", "status", "order_name", "line_item_ids", "reason", "created_at", "updated_at", "reviewer_reason")
    return {k: item[k] for k in fields if k in item}


@app.get("/my/orders")
def my_orders(authorization: str | None = Header(default=None), limit: int = 10):
    principal = _principal(authorization)
    if not 1 <= limit <= 20:
        raise HTTPException(422, "invalid limit")
    try:
        customer_id = MappingRepository(_table()).get(principal.subject)
        orders = shopify_client().get_customer_orders(customer_id, limit=limit)
        return {"items": [order.public() for order in orders]}
    except BusinessError as exc:
        raise HTTPException(404, "orders unavailable") from exc
    except Exception as exc:
        raise HTTPException(503, "orders temporarily unavailable") from exc


@app.post("/returns/proposals", status_code=201)
def create_return_proposal(body: ReturnProposal, authorization: str | None = Header(default=None)):
    principal = _principal(authorization)
    try:
        owner = owner_key(principal.subject)
        table = _table()
        proposal = inline_handler("request_return", body.model_dump(), owner, table, shopify_client())
        if proposal.get("eligible"):
            rows = _owner_return_items(table, owner)
            if _overlap(body.order_name, body.line_item_ids, rows):
                proposal.update(eligible=False, message="An active return request already covers one or more selected items.")
            else:
                proposal["proposal_fingerprint"] = hashlib.sha256(json.dumps(
                    {"order_name": body.order_name, "line_item_ids": sorted(body.line_item_ids), "reason": body.reason.strip()},
                    sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return proposal
    except BusinessError as exc:
        raise HTTPException(404, "order unavailable") from exc
    except Exception as exc:
        raise HTTPException(503, "return eligibility unavailable") from exc


@app.post("/returns/confirm", status_code=201)
def confirm_return(body: ReturnConfirmation, authorization: str | None = Header(default=None), idempotency_key: str | None = Header(default=None)):
    principal = _principal(authorization)
    if not idempotency_key or len(idempotency_key) > 100:
        raise HTTPException(422, "idempotency key required")
    owner = owner_key(principal.subject)
    table = _table()
    proposal_key = {"PK": f"OWNER#{owner}", "SK": f"PROPOSAL#{body.proposal_id}"}
    proposal = table.get_item(Key=proposal_key, ConsistentRead=True).get("Item")
    if not proposal or proposal.get("expires_at", 0) <= int(time.time()):
        raise HTTPException(404, "proposal unavailable")
    try:
        from .business import shopify_client
        customer_id = MappingRepository(table).get(principal.subject)
        current = shopify_client().get_customer_orders(customer_id, limit=20, order_name=proposal["order_name"])
        if hashlib.sha256(customer_id.encode()).hexdigest() != proposal.get("customer_id_hash") or not current:
            raise BusinessError("proposal eligibility changed")
        order = current[0]
        from datetime import datetime, timezone
        created = datetime.fromisoformat(order.created_at.replace("Z", "+00:00"))
        eligible = order.fulfillment_status == "FULFILLED" and 0 <= (datetime.now(timezone.utc) - created).days <= 30
        valid_lines = {line["id"] for line in order.line_items}
        eligible = eligible and bool(proposal.get("line_item_ids")) and set(proposal["line_item_ids"]) <= valid_lines
        if not eligible:
            raise BusinessError("proposal eligibility changed")
    except Exception as exc:
        raise HTTPException(409, "return proposal could not be revalidated") from exc
    return_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{owner}:return:{idempotency_key}"))
    request_hash = hashlib.sha256(json.dumps({k: proposal.get(k) for k in ("order_name", "line_item_ids", "reason")}, sort_keys=True).encode()).hexdigest()
    now = int(time.time())
    return_item = {"PK": f"OWNER#{owner}", "SK": f"RETURN#{return_id}", "entity_type": "return", "return_id": return_id,
                   "status": "PENDING_APPROVAL", "created_at": now, "updated_at": now, "ttl": now + 90 * 86400,
                   "order_name": proposal["order_name"], "line_item_ids": proposal["line_item_ids"], "reason": proposal["reason"],
                   "request_hash": request_hash, "GSI1PK": "APPROVAL#PENDING", "GSI1SK": f"{now:010d}#{return_id}",
                   "audit": [{"status": "PENDING_APPROVAL", "actor": owner, "at": now}]}
    existing_returns = _owner_return_items(table, owner)
    if _overlap(proposal["order_name"], proposal["line_item_ids"], existing_returns):
        raise HTTPException(409, "an active return already covers one or more selected items")
    try:
        guard_actions = [{"Put": {"TableName": table.name,
            "Item": {**_return_guard_key(proposal["order_name"], line_id), "owner": owner,
                      "order_name": proposal["order_name"], "line_item_id": line_id,
                      "return_id": return_id, "status": "ACTIVE"},
            "ConditionExpression": "attribute_not_exists(PK) OR #s = :released",
            "ExpressionAttributeNames": {"#s": "status"},
            "ExpressionAttributeValues": {":released": "RELEASED"}}}
            for line_id in proposal["line_item_ids"]]
        table.meta.client.transact_write_items(TransactItems=_ddb_transaction([
            {"Put": {"TableName": table.name, "Item": return_item, "ConditionExpression": "attribute_not_exists(PK)"}},
            {"Update": {"TableName": table.name, "Key": proposal_key, "UpdateExpression": "SET #s=:used, return_id=:rid", "ConditionExpression": "attribute_exists(PK) AND expires_at > :now AND #s=:available", "ExpressionAttributeNames": {"#s": "status"}, "ExpressionAttributeValues": {":used": "CONFIRMED", ":rid": return_id, ":available": "AVAILABLE", ":now": now}}},
            *guard_actions,
        ]), ClientRequestToken=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{owner}:confirm:{idempotency_key}")))
    except ClientError as exc:
        existing = table.get_item(Key={"PK": f"OWNER#{owner}", "SK": f"RETURN#{return_id}"}, ConsistentRead=True).get("Item")
        if existing and existing.get("request_hash") == request_hash:
            return {"return_id": return_id, "status": existing["status"], "internal_workflow": True}
        consumed = table.get_item(Key=proposal_key, ConsistentRead=True).get("Item")
        if consumed and consumed.get("status") == "CONFIRMED" and consumed.get("return_id"):
            existing = table.get_item(Key={"PK": f"OWNER#{owner}", "SK": f"RETURN#{consumed['return_id']}"}, ConsistentRead=True).get("Item")
            if existing and existing.get("request_hash") == request_hash:
                return {"return_id": existing["return_id"], "status": existing["status"], "internal_workflow": True}
        raise HTTPException(409, "proposal already used or request conflict") from exc
    return {"return_id": return_id, "status": "PENDING_APPROVAL", "internal_workflow": True}


@app.get("/admin/approvals")
def approvals(authorization: str | None = Header(default=None)):
    principal = _principal(authorization)
    _admin(principal)
    result = _table().query(IndexName="GSI1", KeyConditionExpression="GSI1PK = :pk", FilterExpression="#s=:pending", ExpressionAttributeValues={":pk": "APPROVAL#PENDING", ":pending": "PENDING_APPROVAL"}, ExpressionAttributeNames={"#s": "status"}, ScanIndexForward=True, Limit=50)
    items = [{k: item.get(k) for k in ("return_id", "status", "order_name", "line_item_ids", "reason", "created_at")} for item in result.get("Items", [])]
    return {"items": items}


@app.post("/admin/approvals/{return_id}/decision")
def decision(return_id: str, body: ApprovalDecision, authorization: str | None = Header(default=None)):
    principal = _principal(authorization)
    _admin(principal)
    rows = _table().query(IndexName="GSI1", KeyConditionExpression="GSI1PK = :pk", FilterExpression="return_id = :id", ExpressionAttributeValues={":pk": "APPROVAL#PENDING", ":id": return_id}, Limit=10).get("Items", [])
    if not rows:
        raise HTTPException(404, "approval unavailable")
    row = rows[0]
    status = "APPROVED" if body.decision == "approve" else "REJECTED"
    if row.get("status") in {"APPROVED", "REJECTED"}:
        if row["status"] == status:
            return {"return_id": return_id, "status": status, "internal_workflow": True, "idempotent_replay": True}
        raise HTTPException(409, "return already has a different administrator decision")
    now = int(time.time())
    try:
        from datetime import datetime, timezone
        owner = str(row["PK"]).removeprefix("OWNER#")
        customer_id = MappingRepository(_table()).get_by_owner(owner)
        current = shopify_client().get_customer_orders(customer_id, limit=20, order_name=row["order_name"])
        if not current:
            raise BusinessError("order unavailable")
        order = current[0]
        created = datetime.fromisoformat(order.created_at.replace("Z", "+00:00"))
        valid_lines = {line["id"] for line in order.line_items}
        if order.fulfillment_status != "FULFILLED" or not 0 <= (datetime.now(timezone.utc)-created).days <= 30 or not set(row.get("line_item_ids", [])) <= valid_lines:
            raise BusinessError("return eligibility changed")
    except Exception as exc:
        raise HTTPException(409, "approval could not revalidate order eligibility") from exc
    try:
        updates = [{"Update": {"TableName": _table().name, "Key": {"PK": row["PK"], "SK": row["SK"]},
            "UpdateExpression": "SET #s=:next, updated_at=:now, reviewer=:reviewer, reviewer_reason=:reason, audit=list_append(if_not_exists(audit,:empty),:event)",
            "ConditionExpression": "#s=:pending", "ExpressionAttributeNames": {"#s": "status"},
            "ExpressionAttributeValues": {":next": status, ":pending": "PENDING_APPROVAL", ":now": now,
                ":reviewer": owner_key(principal.subject), ":reason": body.reviewer_reason, ":empty": [],
                ":event": [{"status": status, "actor": owner_key(principal.subject), "at": now}]}}}]
        if status == "REJECTED":
            for line_id in row.get("line_item_ids", []):
                guard_key = _return_guard_key(row["order_name"], line_id)
                guard = _table().get_item(Key=guard_key, ConsistentRead=True).get("Item")
                if guard and guard.get("return_id") == return_id:
                    updates.append({"Update": {"TableName": _table().name, "Key": guard_key,
                        "UpdateExpression": "SET #s=:released", "ConditionExpression": "#s=:active AND return_id=:rid",
                        "ExpressionAttributeNames": {"#s": "status"},
                        "ExpressionAttributeValues": {":released": "RELEASED", ":active": "ACTIVE", ":rid": return_id}}})
        _table().meta.client.transact_write_items(TransactItems=_ddb_transaction(updates))
    except ClientError as exc:
        raise HTTPException(409, "approval already decided or expired") from exc
    return {"return_id": return_id, "status": status, "internal_workflow": True}


@app.post("/admin/customer-mappings", status_code=201)
def provision_mapping(body: MappingProvision, authorization: str | None = Header(default=None)):
    principal = _principal(authorization)
    _admin(principal)
    if body.subject == principal.subject:
        raise HTTPException(403, "self-mapping is not allowed")
    try:
        MappingRepository(_table()).provision(body.subject, body.shopify_customer_id, owner_key(principal.subject))
    except BusinessError as exc:
        raise HTTPException(409, "mapping conflict") from exc
    except ValueError as exc:
        raise HTTPException(422, "invalid mapping") from exc
    return {"status": "ACTIVE"}


@app.get("/admin/telemetry")
def telemetry(authorization: str | None = Header(default=None)):
    principal = _principal(authorization)
    _admin(principal)
    table = _table()
    import datetime
    events = []
    for offset in range(7):
        day = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=offset)).strftime("%Y-%m-%d")
        result = table.query(KeyConditionExpression="PK = :pk", ExpressionAttributeValues={":pk": f"METRIC#{day}"}, Limit=100, ScanIndexForward=False)
        events.extend(result.get("Items", []))
    events.sort(key=lambda x: x.get("created_at", 0), reverse=True)
    allowed = ("correlation_id", "job_id", "harness_execution_id", "duration_ms", "model_latency_ms", "status", "tool_calls", "input_tokens", "output_tokens", "error_type", "created_at")
    safe = [{k: row[k] for k in allowed if k in row} for row in events[:100]]
    return {"items": safe, "summary": {"count": len(events), "succeeded": sum(x.get("status") == "SUCCEEDED" for x in events), "failed": sum(x.get("status") == "FAILED" for x in events)}, "inference_cost_estimate": None, "cost_note": "No price schedule or billing data is configured; no cost is inferred."}


@app.get("/admin/capabilities")
def capabilities(authorization: str | None = Header(default=None)):
    principal = _principal(authorization)
    _admin(principal)
    return {"managed_harness": "configured, not live verified", "memory": "disabled", "hooks": "configured candidate", "skills": "local files, not live discovered", "guardrails": "pending", "gateway_policy": "pending", "evaluations": "local regression only", "identity_delegation": "not configured", "versions": "deployment plan only"}


def lambda_handler(event: dict[str, Any], context: Any):
    """API Gateway HTTP API v2 Lambda boundary with trusted JWT claims."""
    if event.get("rawPath") == "/health":
        return _lambda_adapter(event, context)
    try:
        principal = principal_from_gateway_context(event, issuer=settings.cognito_issuer, client_id=settings.cognito_client_id, required_scope="novamind/api")
    except Forbidden:
        return {"statusCode": 401, "headers": {"content-type": "application/json", "cache-control": "no-store"}, "body": '{"detail":"unauthorized"}'}
    token = _gateway_principal.set(principal)
    try:
        return _lambda_adapter(event, context)
    finally:
        _gateway_principal.reset(token)
