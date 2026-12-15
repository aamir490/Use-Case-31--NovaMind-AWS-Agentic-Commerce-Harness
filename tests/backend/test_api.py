import os
import sys
from botocore.exceptions import ClientError
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

os.environ["APP_MODE"] = "local-demo"
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from commerce.api import app
import commerce.api as api_module
from commerce.security import Principal, owner_key
from fastapi import HTTPException

client = TestClient(app)
AUTH = {"Authorization": "Bearer local-demo-customer"}


def test_health_is_non_sensitive_and_demo_is_labeled():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "mode": "local-demo", "capabilities": "local-demo"}
    assert response.headers["cache-control"] == "no-store"


def test_private_route_rejects_missing_authentication():
    assert client.get("/me").status_code == 401


def test_admin_only_routes_reject_customer_principal():
    try:
        api_module._admin(Principal("customer_123456", frozenset({"Customer"}), {}))
    except HTTPException as exc:
        assert exc.status_code == 403
    else:
        raise AssertionError("customer must not pass admin authorization")


def test_all_seventeen_private_api_routes_require_gateway_jwt_context(monkeypatch):
    from commerce.api import lambda_handler
    import commerce.api as api_module
    monkeypatch.setattr(api_module, "settings", replace(api_module.settings, cognito_issuer="https://issuer.example", cognito_client_id="spa"))
    paths = ["/catalog/products", "/catalog/compare", "/me", "/agent/jobs", "/agent/jobs/id",
             "/conversations", "/conversations/id", "/returns", "/returns/id", "/my/orders",
             "/returns/proposals", "/returns/confirm", "/admin/approvals",
             "/admin/approvals/id/decision", "/admin/customer-mappings", "/admin/telemetry", "/admin/capabilities"]
    assert len(paths) == 17
    for path in paths:
        result = lambda_handler({"rawPath": path, "requestContext": {}}, None)
        assert result["statusCode"] == 401, path


def test_mutating_request_body_is_bounded():
    response = client.post("/catalog/compare", content=b"x" * 65_537)
    assert response.status_code == 413
    assert response.headers["x-content-type-options"] == "nosniff"


def test_return_confirmation_requires_server_issued_proposal():
    response = client.post(
        "/returns/confirm",
        headers={**AUTH, "Idempotency-Key": "synthetic"},
        json={"proposal_id": "00000000-0000-4000-8000-000000000000"},
    )
    assert response.status_code == 503
    assert "local demo fixtures are not enabled" in response.json()["detail"]


class FakeTable:
    name = "synthetic"

    def __init__(self):
        self.rows = {}
        from types import SimpleNamespace
        self.meta = SimpleNamespace(client=self)

    def transact_write_items(self, TransactItems):
        from boto3.dynamodb.types import TypeDeserializer
        from copy import deepcopy
        deserialize = TypeDeserializer().deserialize
        staged = deepcopy(self.rows)
        for operation in TransactItems:
            assert set(operation) == {"Put"}
            put = operation["Put"]
            item = {k: deserialize(v) for k, v in put["Item"].items()}
            key = (item["PK"], item["SK"])
            old = staged.get(key)
            condition = put["ConditionExpression"]
            values = {k: deserialize(v) for k, v in put.get("ExpressionAttributeValues", {}).items()}
            if condition == "attribute_not_exists(PK)":
                matches = old is None
            elif condition == "#rev = :r":
                matches = old is not None and old.get("revision") == values[":r"]
            elif condition.startswith("attribute_exists(PK) AND attribute_not_exists(#rev)"):
                matches = old is not None and "revision" not in old and old.get("updated_at") == values[":u"] and old.get("last_job_id") == values.get(":j")
            else:
                raise AssertionError(condition)
            if not matches:
                raise ClientError({"Error": {"Code": "TransactionCanceledException"}}, "TransactWriteItems")
            staged[key] = item
        self.rows = staged
        return {}

    def query(self, **kwargs):
        values = kwargs["ExpressionAttributeValues"]
        rows = [row for (pk, sk), row in self.rows.items() if pk == values[":pk"] and sk.startswith(values[":sk"])]
        rows.sort(key=lambda row: row["SK"], reverse=not kwargs.get("ScanIndexForward", True))
        if kwargs.get("ExclusiveStartKey"):
            cursor = kwargs["ExclusiveStartKey"]["SK"]
            rows = [r for r in rows if r["SK"] < cursor] if not kwargs.get("ScanIndexForward", True) else [r for r in rows if r["SK"] > cursor]
        limit = kwargs.get("Limit", 50)
        result = {"Items": rows[:limit]}
        if len(rows) > limit:
            result["LastEvaluatedKey"] = {k: rows[limit-1][k] for k in ("PK", "SK")}
        return result

    def put_item(self, Item, **kwargs):
        key = (Item["PK"], Item["SK"])
        if key in self.rows:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        self.rows[key] = Item

    def get_item(self, Key, **kwargs):
        return {"Item": self.rows.get((Key["PK"], Key["SK"]))}

    def update_item(self, Key, ExpressionAttributeValues, **kwargs):
        row = self.rows[(Key["PK"], Key["SK"])]
        row["status"] = (
            ExpressionAttributeValues[":failed"]
            if ":failed" in ExpressionAttributeValues
            else ExpressionAttributeValues[":expired"]
        )
        return {"Attributes": row}


def test_job_submission_is_owner_scoped_and_dispatches_only_opaque_id(monkeypatch):
    table = FakeTable()
    captured = {}
    monkeypatch.setattr(api_module, "settings", replace(api_module.settings, mode="production", harness_arn="arn:aws:bedrock-agentcore:us-east-1:123456789012:harness/test", gateway_arn="arn:aws:bedrock-agentcore:us-east-1:123456789012:gateway/test"))
    monkeypatch.setattr(
        api_module,
        "_principal",
        lambda _authorization: Principal("customer_123456", frozenset({"Customer"}), {}),
    )
    monkeypatch.setattr(api_module, "_table", lambda: table)
    monkeypatch.setenv("WORKER_FUNCTION_NAME", "synthetic-worker")

    class Lambda:
        def invoke(self, **kwargs):
            captured.update(kwargs)
            return {"StatusCode": 202}

    with patch("boto3.client", return_value=Lambda()):
        r = client.post(
            "/agent/jobs",
            headers={"Idempotency-Key": "sample-one"},
            json={"prompt": "Find a product"},
        )
    assert r.status_code == 202
    assert r.json()["status"] == "PENDING"
    event = __import__("json").loads(captured["Payload"])
    assert set(event) == {"job_id", "owner"}
    assert event["owner"] == owner_key("customer_123456")
    assert "prompt" not in event
    row = next(item for item in table.rows.values() if item.get("entity_type") == "job")
    assert row["prompt"] == "Find a product" and row["status"] == "PENDING"


def test_job_status_returns_non_enumerating_not_found_for_other_owner(monkeypatch):
    monkeypatch.setattr(api_module, "settings", replace(api_module.settings, mode="production", harness_arn="arn:aws:bedrock-agentcore:us-east-1:123456789012:harness/test", gateway_arn="arn:aws:bedrock-agentcore:us-east-1:123456789012:gateway/test"))
    monkeypatch.setattr(
        api_module,
        "_principal",
        lambda _authorization: Principal("customer_123456", frozenset({"Customer"}), {}),
    )
    monkeypatch.setattr(api_module, "_table", lambda: FakeTable())
    assert client.get("/agent/jobs/not-owned").status_code == 404


def test_conversation_lifecycle_context_and_owner_isolation(monkeypatch):
    table = FakeTable()
    user = {"subject": "customer_123456"}
    calls = []
    monkeypatch.setattr(api_module, "settings", replace(api_module.settings, mode="production", harness_arn="arn:aws:bedrock-agentcore:us-east-1:123456789012:harness/test"))
    monkeypatch.setattr(api_module, "_principal", lambda _: Principal(user["subject"], frozenset({"Customer"}), {}))
    monkeypatch.setattr(api_module, "_table", lambda: table)
    monkeypatch.setenv("WORKER_FUNCTION_NAME", "synthetic-worker")
    class Lambda:
        def invoke(self, **kwargs):
            calls.append(kwargs)
            return {"StatusCode": 202}
    def submit(prompt, key, cid=None):
        return client.post("/agent/jobs", headers={"Idempotency-Key": key}, json={"prompt": prompt, **({"conversation_id": cid} if cid else {})})
    with patch("boto3.client", return_value=Lambda()):
        first = submit("Find a product", "first")
        assert first.status_code == 202, first.text
        cid, jid = first.json()["conversation_id"], first.json()["job_id"]
        assert submit("Find a product", "first").json()["job_id"] == jid
        assert len(calls) == 1
        assert submit("New request", "second", cid).status_code == 409
        assert client.post(f"/conversations/{cid}", json={"action": "delete"}).status_code == 409
        owner = owner_key(user["subject"])
        row = table.rows[(f"OWNER#{owner}", f"JOB#{jid}")]
        row.update(status="SUCCEEDED", result={"text": "Sample product A"})
        second = submit("Which product?", "second", cid)
        assert second.status_code == 202, second.text
        jid2 = second.json()["job_id"]
        row2 = table.rows[(f"OWNER#{owner}", f"JOB#{jid2}")]
        assert row2["prompt"] == "Which product?" and row2["context_turns"] == 1
        assert "Sample product A" in row2["invocation_prompt"] and "Current customer request" in row2["invocation_prompt"]
        assert len(row2["invocation_prompt"]) <= 4000
        row2.update(status="SUCCEEDED", result={"text":"Answer two"})
        detail = client.get(f"/conversations/{cid}").json()
        assert [t["job_id"] for t in detail["turns"]] == [jid, jid2]
        assert detail["turns"][1]["prompt"] == "Which product?"
        user["subject"] = "other_customer_123456"
        assert client.get(f"/conversations/{cid}").status_code == 404
        assert client.post(f"/conversations/{cid}", json={"action":"rename", "title":"stolen"}).status_code == 404
        assert submit("Steal context", "foreign", cid).status_code == 404
        assert client.get("/conversations").json()["items"] == []
        user["subject"] = "customer_123456"
        assert client.post(f"/conversations/{cid}", json={"action":"rename", "title":"Shopping"}).json()["title"] == "Shopping"
        assert client.post(f"/conversations/{cid}", json={"action":"archive"}).json()["state"] == "archived"
        assert submit("Blocked", "third", cid).status_code == 409
        assert client.post(f"/conversations/{cid}", json={"action":"restore"}).json()["state"] == "active"
        assert client.post(f"/conversations/{cid}", json={"action":"delete"}).json()["state"] == "deleted"
        assert client.get(f"/conversations/{cid}").status_code == 404
        assert client.get(f"/agent/jobs/{jid}").status_code == 404
        assert submit("New", "fourth", cid).status_code == 404
        assert client.get("/conversations").json()["items"] == []
        assert len(calls) == 2


def test_context_budget_and_missing_history():
    import time, uuid
    from commerce import conversations as chat
    table, owner, cid, jid = FakeTable(), "a"*64, str(uuid.uuid4()), str(uuid.uuid4())
    now = int(time.time())
    table.rows[(f"OWNER#{owner}", f"JOB#{jid}")] = {"conversation_id": cid, "ttl": now+60, "status":"SUCCEEDED", "prompt":"Previous question", "result":{"text":"Evidence"}}
    prompt = "x"*4000
    assert chat.build_context(table, owner, cid, [jid], prompt, now) == (prompt, 0)
    assert chat.build_context(table, "b"*64, cid, [jid], "Question", now) == ("Question", 0)
    assert chat.build_context(table, owner, cid, [jid], "Question", now+61) == ("Question", 0)
    assert chat.build_context(table, owner, cid, [jid], "Question", now)[1] == 1


def test_conversation_transaction_revision_guard():
    import uuid, time
    from commerce import conversations as chat
    table, owner, cid = FakeTable(), "a"*64, str(uuid.uuid4())
    row = {**chat.key(owner, "CONVERSATION", cid), "revision": 1, "ttl": int(time.time())+60}
    table.rows[(row["PK"],row["SK"])] = row
    action = chat.conversation_put(table, owner, cid, row, {**row, "revision": 2})
    table.transact_write_items(TransactItems=api_module._ddb_transaction([action]))
    try:
        table.transact_write_items(TransactItems=api_module._ddb_transaction([action]))
    except ClientError as exc:
        assert exc.response["Error"]["Code"] == "TransactionCanceledException"
    else:
        raise AssertionError("stale revision was accepted")


def test_conversation_pagination_and_expired_job_disclosure():
    import time, uuid
    from commerce import conversations as chat
    table, owner, now = FakeTable(), 'a'*64, int(time.time())
    ids=[]
    for _ in range(52):
        cid=str(uuid.uuid4());ids.append(cid)
        row={**chat.key(owner,'CONVERSATION',cid),'ttl':now+100,'updated_at':now,'job_ids':[]}
        table.rows[(row['PK'],row['SK'])]=row
    first=chat.list_conversations(table,owner,now)
    second=chat.list_conversations(table,owner,now,first['cursor'])
    assert len(first['items'])==50 and len(second['items'])==2
    assert len({r['conversation_id'] for r in first['items']+second['items']})==52
    cid=ids[0];row=chat.owned(table,owner,cid,now)
    row['job_ids']=[str(uuid.uuid4()) for _ in range(16)]
    detail=chat.history(table,owner,cid,row,now)
    assert detail['before']==1 and len(detail['turns'])==15
    assert all(t['status']=='UNAVAILABLE' for t in detail['turns'])
    assert len(chat.history(table,owner,cid,row,now,detail['before'])['turns'])==1
