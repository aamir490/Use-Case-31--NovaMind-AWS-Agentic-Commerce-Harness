from __future__ import annotations

import hashlib
import os
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any
from functools import lru_cache

import boto3
from botocore.exceptions import ClientError

from .security import owner_key


class BusinessError(Exception):
    pass


class MappingRepository:
    """Unique, administrator-managed Cognito-to-Shopify mapping in the state table."""
    def __init__(self, table: Any):
        self.table = table

    def get(self, subject: str) -> str:
        row = self.table.get_item(Key={"PK": f"OWNER#{owner_key(subject)}", "SK": "PROFILE"}, ConsistentRead=True).get("Item")
        if not row or row.get("status") != "ACTIVE" or not row.get("shopify_customer_id"):
            raise BusinessError("customer mapping unavailable")
        return str(row["shopify_customer_id"])

    def get_by_owner(self, owner: str) -> str:
        row = self.table.get_item(Key={"PK": f"OWNER#{owner}", "SK": "PROFILE"}, ConsistentRead=True).get("Item")
        if not row or row.get("status") != "ACTIVE" or not row.get("shopify_customer_id"):
            raise BusinessError("customer mapping unavailable")
        return str(row["shopify_customer_id"])

    def provision(self, subject: str, customer_id: str, actor: str) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", subject) or not re.fullmatch(r"gid://shopify/Customer/[0-9]+", customer_id):
            raise ValueError("invalid customer mapping")
        now = int(time.time())
        token = hashlib.sha256(customer_id.encode()).hexdigest()
        owner = owner_key(subject)
        try:
            self.table.meta.client.transact_write_items(TransactItems=[
                {"Put": {"TableName": self.table.name, "Item": {"PK": f"OWNER#{owner}", "SK": "PROFILE", "entity_type": "customer_mapping", "shopify_customer_id": customer_id, "status": "ACTIVE", "created_at": now, "created_by": actor}, "ConditionExpression": "attribute_not_exists(PK)"}},
                {"Put": {"TableName": self.table.name, "Item": {"PK": f"SHOPIFY#{token}", "SK": "MAPPING", "owner": owner}, "ConditionExpression": "attribute_not_exists(PK)"}},
            ])
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
                raise BusinessError("mapping already exists or conflicts") from exc
            raise


@lru_cache(maxsize=1)
def shopify_client():
    from .shopify import ShopifyClient
    secret_arn = os.environ["SHOPIFY_SECRET_ARN"]
    region = os.getenv("AWS_REGION", "us-east-1")
    def load() -> tuple[str, str]:
        value = boto3.client("secretsmanager", region_name=region).get_secret_value(SecretId=secret_arn)["SecretString"]
        import json
        data = json.loads(value)
        return data["client_id"], data["client_secret"]
    return ShopifyClient(os.environ.get("SHOPIFY_SHOP_DOMAIN", "your-store.myshopify.com"),
                         os.environ.get("SHOPIFY_API_VERSION", "2026-10"), load,
                         store_mode=os.environ.get("SHOPIFY_STORE_MODE", "production"))


def inline_handler(name: str, args: dict[str, Any], owner: str, table: Any, shopify: Any) -> dict[str, Any]:
    """Backend derives the mapping from the authenticated subject; no model customer ID accepted."""
    mapping = MappingRepository(table)
    customer_id = mapping.get_by_owner(owner)
    if name in {"get_my_orders", "track_order"}:
        orders = shopify.get_customer_orders(customer_id, limit=int(args.get("limit", 10)), order_name=args.get("order_name"))
        return {"items": [order.public() for order in orders]}
    if name == "request_return":
        orders = shopify.get_customer_orders(customer_id, limit=20, order_name=args["order_name"])
        if not orders:
            raise BusinessError("order unavailable")
        order = orders[0]
        try:
            created = datetime.fromisoformat(order.created_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise BusinessError("order eligibility unavailable") from exc
        age = (datetime.now(timezone.utc) - created).days
        valid_ids = {line["id"] for line in order.line_items}
        selected = args["line_item_ids"]
        eligible = order.fulfillment_status == "FULFILLED" and 0 <= age <= 30 and bool(selected) and len(selected) <= 10 and set(selected) <= valid_ids
        if not eligible:
            return {"eligible": False, "policy": "internal-demo-v1", "message": "This order does not meet the internal return review criteria."}
        proposal_id = str(uuid.uuid4())
        proposal = {"proposal_id": proposal_id, "order_name": order.name,
                "line_item_ids": selected, "reason": args["reason"], "expires_at": int(time.time()) + 600,
                "customer_id_hash": hashlib.sha256(customer_id.encode()).hexdigest(), "ttl": int(time.time()) + 7 * 86400}
        table.put_item(Item={"PK": f"OWNER#{owner}", "SK": f"PROPOSAL#{proposal_id}", "entity_type": "return_proposal", "status": "AVAILABLE", **proposal}, ConditionExpression="attribute_not_exists(PK)")
        return {"eligible": True, "proposal_id": proposal_id, "order_name": order.name,
                "line_item_ids": selected, "expires_at": proposal["expires_at"],
                "message": "Internal approval proposal only; explicit application confirmation is required."}
    if name == "get_return_status":
        row = table.get_item(Key={"PK": f"OWNER#{owner}", "SK": f"RETURN#{args['return_id']}"}, ConsistentRead=True).get("Item")
        if not row:
            raise BusinessError("return request unavailable")
        return {k: row[k] for k in ("return_id", "status", "order_name", "created_at") if k in row}
    raise BusinessError("unsupported operation")
