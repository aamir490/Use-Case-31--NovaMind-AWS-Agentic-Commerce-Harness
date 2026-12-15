"""Shared fail-closed catalog search argument validation; no network dependencies."""
from __future__ import annotations
import re
from decimal import Decimal
from typing import Any

SEARCH_PROPERTIES = {
    "query": {"type": "string", "minLength": 1, "maxLength": 100, "description": "Product search terms only, or * for a bounded catalog browse. Put constraints in separate fields."},
    "limit": {"type": "integer", "minimum": 1, "maximum": 20},
    "product_type": {"type": "string", "maxLength": 100, "description": "Exact Shopify product type, not a guessed category; discover available types if necessary."},
    "currency": {"type": "string", "pattern": "^[A-Z]{3}$", "description": "Explicit ISO currency code. Required for price bounds or price sorting; no conversion."},
    "min_price": {"type": "string", "description": "Inclusive decimal price floor; no currency symbol."},
    "max_price": {"type": "string", "description": "Decimal price ceiling; no currency symbol."},
    "max_price_exclusive": {"type": "boolean", "description": "True for under/below/less than; false for at most/up to. Requires max_price."},
    "in_stock": {"type": "boolean", "description": "True requires available for sale and verified positive tracked stock on the same matching variant."},
    "sort": {"type": "string", "enum": ["relevance", "price_asc", "price_desc"]},
    "gift_cards": {"type": "string", "enum": ["exclude", "include", "only"], "description": "Default exclude; only include when relevant to the request."},
}
SEARCH_SCHEMA = {"type": "object", "properties": SEARCH_PROPERTIES, "required": ["query"], "additionalProperties": False}


def validate_search(args: Any) -> dict[str, Any]:
    if not isinstance(args, dict) or set(args) - set(SEARCH_PROPERTIES) or "query" not in args:
        raise ValueError("invalid search arguments")
    def text(name, maximum, default="", required=False):
        value = args.get(name, default)
        if not isinstance(value, str) or len(value) > maximum or any(ord(c) < 32 or ord(c) == 127 for c in value) or (required and not value.strip()):
            raise ValueError("invalid search arguments")
        return value.strip()
    query = text("query", 100, required=True)
    limit = args.get("limit", 10)
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("invalid search limit")
    category = text("product_type", 100)
    currency = text("currency", 3)
    if currency and not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("invalid search currency")
    def price(name):
        value = args.get(name, "")
        if not isinstance(value, str) or (value and not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,4})?", value)):
            raise ValueError("invalid price constraint")
        return value
    low, high = price("min_price"), price("max_price")
    exclusive = args.get("max_price_exclusive", False)
    stock = args.get("in_stock", False)
    sort = args.get("sort", "relevance")
    gifts = args.get("gift_cards", "exclude")
    if type(exclusive) is not bool or type(stock) is not bool or not isinstance(sort, str) or sort not in {"relevance", "price_asc", "price_desc"} or not isinstance(gifts, str) or gifts not in {"exclude", "include", "only"}:
        raise ValueError("invalid search filter")
    if (low or high or sort != "relevance") and not currency:
        raise ValueError("currency required for price constraints")
    if exclusive and not high:
        raise ValueError("exclusive ceiling requires max_price")
    if low and high and (Decimal(low) > Decimal(high) or (exclusive and Decimal(low) == Decimal(high))):
        raise ValueError("empty or invalid price range")
    return {"query": query, "limit": limit, "product_type": category, "currency": currency, "min_price": low, "max_price": high,
            "max_price_exclusive": exclusive, "in_stock": stock, "sort": sort, "gift_cards": gifts}
