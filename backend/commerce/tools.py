"""Gateway Lambda resolver: fixed allowlist, validated arguments, read-only Shopify access."""
from __future__ import annotations

import re
import json
from decimal import Decimal
from typing import Any

from .business import shopify_client
from .shopify import ShopifyUnavailable
from .catalog_search import SEARCH_PROPERTIES, SEARCH_SCHEMA, validate_search

ALLOWED = {"search_products", "get_product_details", "compare_products", "check_inventory", "search_store_policies"}
SCHEMAS = {
    "search_products": {"required": {"query"}, "allowed": set(SEARCH_PROPERTIES)},
    "get_product_details": {"required": {"product_id"}, "allowed": {"product_id"}},
    "compare_products": {"required": {"product_ids"}, "allowed": {"product_ids"}},
    "check_inventory": {"required": {"product_id"}, "allowed": {"product_id"}},
    "search_store_policies": {"required": set(), "allowed": {"query"}},
}
TOOL_SCHEMAS = {
    "search_products": SEARCH_SCHEMA,
    "get_product_details": {"type":"object","properties":{"product_id":{"type":"string","pattern":"^gid://shopify/Product/[0-9]+$"}},"required":["product_id"],"additionalProperties":False},
    "compare_products": {"type":"object","properties":{"product_ids":{"type":"array","minItems":2,"maxItems":4,"items":{"type":"string","pattern":"^gid://shopify/Product/[0-9]+$"}}},"required":["product_ids"],"additionalProperties":False},
    "check_inventory": {"type":"object","properties":{"product_id":{"type":"string","pattern":"^gid://shopify/Product/[0-9]+$"}},"required":["product_id"],"additionalProperties":False},
    "search_store_policies": {"type":"object","properties":{"query":{"type":"string","maxLength":100}},"additionalProperties":False},
}
DEMO_POLICIES = {"returns": "Demo policy only: fulfilled orders within 30 days may be proposed for internal review; no Shopify return or refund is executed.", "shipping": "Demo policy only: shipping timelines are illustrative and must be verified with the store."}


def _validate(name: str, args: Any) -> dict[str, Any]:
    if name not in ALLOWED or not isinstance(args, dict):
        raise ValueError("unsupported tool request")
    spec = SCHEMAS[name]
    if set(args) - spec["allowed"] or spec["required"] - set(args):
        raise ValueError("invalid tool arguments")
    if name == "search_products":
        validate_search(args)
    if name in {"get_product_details", "check_inventory"} and not re.fullmatch(r"gid://shopify/Product/[0-9]+", str(args["product_id"])):
        raise ValueError("invalid tool arguments")
    if name == "compare_products" and (not isinstance(args["product_ids"], list) or not 2 <= len(args["product_ids"]) <= 4 or any(not isinstance(x, str) or not re.fullmatch(r"gid://shopify/Product/[0-9]+", x) for x in args["product_ids"]) or len(args["product_ids"]) != len(set(args["product_ids"]))):
        raise ValueError("invalid tool arguments")
    if name == "search_store_policies" and "query" in args and (not isinstance(args["query"], str) or len(args["query"]) > 100):
        raise ValueError("invalid tool arguments")
    return args


def _filtered_search(client: Any, args: dict[str, Any]) -> dict[str, Any]:
    constraints = validate_search(args)
    query, limit = constraints["query"], constraints["limit"]
    filters = {k: v for k, v in constraints.items() if k not in {"query", "limit"}}
    result = client.browse_products(query, limit, **filters)
    items = []
    discarded = False
    for product in result["items"]:
        ids = set(product["matching_variant_ids"])
        variants = []
        for v in product["variants"]:
            if v["id"] not in ids:
                continue
            price = v["price"]
            if not isinstance(v["id"], str) or not re.fullmatch(r"gid://shopify/ProductVariant/[0-9]+", v["id"]) or price["amount"] is None or price["currency"] != product["price"]["currency"]:
                discarded = True
                continue
            variants.append({k: v[k] for k in ("id", "title", "price", "available_for_sale", "stock_status", "available_quantity", "tracked", "inventory_policy")})
        if not variants:
            discarded = True
            continue
        best = min((v["price"] for v in variants), key=lambda m: Decimal(m["amount"]))
        item = {k: product[k] for k in ("id", "title", "handle", "product_type", "is_gift_card", "storefront_url", "storefront_access", "storefront_link_notice", "source", "observed_at", "variants_complete")}
        item.update({"variants": variants, "matching_variant_ids": [v["id"] for v in variants], "matching_price_from": best,
                     "price_from": best, "price": best, "price_basis": "matching_variants_only"})
        items.append(item)
    return {"search_contract": 2, "items": items, "constraints_applied": constraints,
            "product_types": result["product_types"], "scan_complete": result["scan_complete"],
            "variants_complete": result["variants_complete"], "more_matches": result["more_matches"],
            "incomplete_evidence": discarded, "returned_count": len(items),
            "notice": "Only listed matching variants are evidence for this search. Stock is a snapshot, not a reservation. A partial scan cannot prove no other matches exist."}


def resolve(name: str, args: dict[str, Any], client: Any | None = None) -> dict[str, Any]:
    args = _validate(name, args)
    if name == "search_store_policies":
        query = args.get("query", "").lower()
        items = [{"topic": k, "text": v, "version": "demo-1", "provenance": "independently authored demo policy"} for k, v in DEMO_POLICIES.items() if not query or query in k or query in v.lower()]
        return {"items": items}
    client = client or shopify_client()
    if name == "search_products":
        return _filtered_search(client, args)
    if name == "get_product_details":
        return {"item": client.get_product_details(args["product_id"])}
    if name == "compare_products":
        return {"items": client.compare_products(args["product_ids"])}
    if name == "check_inventory":
        item = client.get_product_details(args["product_id"])
        return {"product_id": args["product_id"], "variants": item["variants"] if item else [], "source": "shopify" if item else "unavailable"}
    raise ValueError("unsupported tool request")


def _bounded(value: dict[str, Any], maximum: int = 24000) -> dict[str, Any]:
    safe = json.loads(json.dumps(value, separators=(",", ":"), ensure_ascii=False))
    def size() -> int: return len(json.dumps(safe, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    if safe.get("search_contract") == 2:
        # A deliberate response-size bound is not an AWS truncated-context preview.
        # Do not emit the reserved truncated marker for a normal partial catalog result.
        safe["output_limited"] = False
        while size() > maximum and safe["items"]:
            safe["items"].pop()
            safe["output_limited"] = True
            safe["more_matches"] = True
            safe["returned_count"] = len(safe["items"])
        if size() > maximum:
            return {"error": "Tool response exceeded the safe response limit.", "output_limited": True}
        return safe
    truncated = False
    for item in safe.get("items", []) if isinstance(safe.get("items"), list) else ([safe["item"]] if isinstance(safe.get("item"), dict) else []):
        if isinstance(item, dict):
            item["description"] = str(item.get("description", ""))[:300]
            for variant in item.get("variants", [])[:10]:
                variant["locations"] = variant.get("locations", [])[:5]
    while size() > maximum:
        items = safe.get("items") if isinstance(safe.get("items"), list) else None
        if items:
            items.pop()
            truncated = True
            continue
        if isinstance(safe.get("item"), dict) and safe["item"].get("variants"):
            safe["item"]["variants"].pop()
            truncated = True
            continue
        return {"error": "Tool response exceeded the safe response limit.", "truncated": True}
    if truncated:
        safe["truncated"] = True
    return safe


def lambda_handler(event: dict[str, Any], context: Any):
    try:
        custom = getattr(getattr(context, "client_context", None), "custom", None) or {}
        raw = custom.get("bedrockAgentCoreToolName")
        # Gateway names are target-prefixed as target_name___tool_name.
        name = str(raw or event.get("toolName") or event.get("name") or "").rsplit("___", 1)[-1]
        args = event.get("arguments") or event.get("input") or event
        return _bounded(resolve(name, args))
    except (ValueError, ShopifyUnavailable):
        raise
    except Exception as exc:
        raise RuntimeError("commerce tool unavailable") from exc
