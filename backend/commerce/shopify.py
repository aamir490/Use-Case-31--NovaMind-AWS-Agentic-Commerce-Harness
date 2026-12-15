from __future__ import annotations

import random
import re
import threading
import time
import html
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable
from urllib.parse import urlparse

import httpx

from .domain import parse_money
from .security import redact


class ShopifyUnavailable(Exception):
    """Safe public error for Shopify transport, authorization, or GraphQL failures."""


@dataclass(frozen=True)
class Token:
    access_token: str
    expires_at: float
    scopes: frozenset[str]


@dataclass(frozen=True)
class ShopifyOrder:
    id: str
    name: str
    customer_id: str
    created_at: str
    financial_status: str | None
    fulfillment_status: str
    total: dict[str, str | None]
    line_items: tuple[dict[str, Any], ...]

    def public(self) -> dict[str, Any]:
        return {"name": self.name, "created_at": self.created_at, "financial_status": self.financial_status,
                "fulfillment_status": self.fulfillment_status, "total": self.total, "line_items": list(self.line_items)}


class ShopifyClient:
    """Fixed-host, read-only GraphQL Admin API client for the approved store."""

    REQUIRED_SCOPES = frozenset({"read_products", "read_inventory", "read_locations", "read_orders", "read_customers"})
    MAX_PAGES = 5
    MAX_PAGE_SIZE = 50
    PRODUCT_QUERY = """query SearchProducts($q: String!, $first: Int!, $after: String) {
      products(first: $first, after: $after, query: $q) {
        nodes { id title handle status onlineStoreUrl description
          priceRangeV2 { minVariantPrice { amount currencyCode } }
          variants(first: 20) { nodes { id title availableForSale inventoryPolicy price
            inventoryItem { tracked inventoryLevels(first: 10) { nodes { location { id name }
              quantities(names: [\"available\"]) { name quantity } } pageInfo { hasNextPage } } } } pageInfo { hasNextPage } }
        }
        pageInfo { hasNextPage endCursor }
      }
    }"""
    PRODUCT_BY_ID_QUERY = """query ProductById($q: String!) {
      products(first: 2, query: $q) { nodes { id title handle status onlineStoreUrl description
        priceRangeV2 { minVariantPrice { amount currencyCode } }
        variants(first: 20) { nodes { id title availableForSale inventoryPolicy price
          inventoryItem { tracked inventoryLevels(first: 10) { nodes { location { id name }
            quantities(names: [\"available\"]) { name quantity } } pageInfo { hasNextPage } } } } pageInfo { hasNextPage } }
      } }
    }"""
    BROWSE_QUERY = PRODUCT_QUERY.replace("description\n", "description productType isGiftCard featuredImage { url altText }\n")
    CUSTOMER_ORDERS_QUERY = """query CustomerOrders($id: ID!, $first: Int!, $after: String) {
      customer(id: $id) { id orders(first: $first, after: $after, sortKey: CREATED_AT, reverse: true) {
        nodes { id name createdAt displayFinancialStatus displayFulfillmentStatus customer { id }
          totalPriceSet { shopMoney { amount currencyCode } }
          lineItems(first: 50) { nodes { id title quantity variant { id title } } }
        }
        pageInfo { hasNextPage endCursor }
      } }
    }"""

    def __init__(self, shop_domain: str, api_version: str, secret_loader: Callable[[], tuple[str, str]],
                 client: httpx.Client | None = None, *, timeout_seconds: float = 8, max_attempts: int = 3,
                 sleep: Callable[[float], None] = time.sleep,
                 store_mode: str = "production"):
        if not re.fullmatch(r"[a-z0-9-]+\.myshopify\.com", shop_domain):
            raise ValueError("invalid configured Shopify shop host")
        if api_version != "2026-10":
            raise ValueError("API version differs from approved baseline")
        if store_mode not in {"production", "password_protected_development"}:
            raise ValueError("invalid Shopify store mode")
        self.host, self.version, self.secret_loader = shop_domain, api_version, secret_loader
        self.store_mode = store_mode
        self.http = client or httpx.Client(timeout=httpx.Timeout(timeout_seconds), follow_redirects=False)
        self.max_attempts, self.sleep = max(1, min(max_attempts, 4)), sleep
        self._token: Token | None = None
        self._lock = threading.Lock()

    def _get_token(self, refresh: bool = False) -> Token:
        with self._lock:
            if not refresh and self._token and self._token.expires_at > time.time() + 120:
                return self._token
            client_id, client_secret = self.secret_loader()
            if not client_id or not client_secret:
                raise ShopifyUnavailable("Shopify credentials unavailable")
            response = self.http.post(f"https://{self.host}/admin/oauth/access_token", data={
                "client_id": client_id, "client_secret": client_secret, "grant_type": "client_credentials"})
            if response.is_redirect or response.status_code >= 400:
                raise ShopifyUnavailable("Shopify authentication unavailable")
            try:
                body = response.json()
            except ValueError as exc:
                raise ShopifyUnavailable("invalid Shopify token response") from exc
            access_token, expires = body.get("access_token"), body.get("expires_in")
            raw_scopes = body.get("scope", "")
            scopes = frozenset(x.strip() for x in raw_scopes.split(",") if x.strip()) if isinstance(raw_scopes, str) else frozenset()
            if not isinstance(access_token, str) or not access_token or not isinstance(expires, int) or expires <= 120:
                raise ShopifyUnavailable("invalid Shopify token response")
            if not self.REQUIRED_SCOPES.issubset(scopes):
                raise ShopifyUnavailable("required Shopify access scopes unavailable")
            self._token = Token(access_token, time.time() + expires, scopes)
            return self._token

    @staticmethod
    def _retry_delay(response: httpx.Response | None, attempt: int) -> float:
        retry_after = response.headers.get("Retry-After") if response else None
        try:
            return min(max(float(retry_after), 0), 1.5) if retry_after else min(0.2 * (2 ** attempt) + random.random() / 10, 1.5)
        except ValueError:
            return min(0.2 * (2 ** attempt) + random.random() / 10, 1.5)

    def query(self, document: str, variables: dict[str, Any], *, deadline: float | None = None) -> dict[str, Any]:
        if re.search(r"\b(mutation|subscription)\b", document, re.I):
            raise ValueError("connector permits read-only GraphQL queries")
        if not re.match(r"^\s*query\b", document, re.I):
            raise ValueError("only explicit GraphQL queries are allowed")
        url = f"https://{self.host}/admin/api/{self.version}/graphql.json"
        refreshed = False
        for attempt in range(self.max_attempts):
            if deadline is not None and time.monotonic() >= deadline:
                raise ShopifyUnavailable("Shopify request deadline exceeded")
            token = self._get_token()
            try:
                response = self.http.post(url, headers={"X-Shopify-Access-Token": token.access_token}, json={"query": document, "variables": variables})
            except httpx.HTTPError as exc:
                if attempt + 1 >= self.max_attempts:
                    raise ShopifyUnavailable("Shopify transport unavailable") from exc
                self.sleep(min(0.2 * (2 ** attempt) + random.random() / 10, 1.5))
                continue
            if response.is_redirect:
                raise ShopifyUnavailable("Shopify redirect rejected")
            if response.status_code == 401 and not refreshed:
                self._get_token(refresh=True)
                refreshed = True
                continue
            if response.status_code == 403:
                raise ShopifyUnavailable("Shopify access denied")
            if response.status_code == 429 or response.status_code >= 500:
                if attempt + 1 >= self.max_attempts:
                    raise ShopifyUnavailable("Shopify temporarily unavailable")
                self.sleep(self._retry_delay(response, attempt))
                continue
            if response.status_code >= 400:
                raise ShopifyUnavailable("Shopify request rejected")
            try:
                payload = response.json()
            except ValueError as exc:
                raise ShopifyUnavailable("invalid Shopify response") from exc
            if payload.get("errors"):
                codes = {e.get("extensions", {}).get("code") for e in payload["errors"] if isinstance(e, dict)}
                if "THROTTLED" in codes and attempt + 1 < self.max_attempts:
                    self.sleep(self._retry_delay(response, attempt))
                    continue
                raise ShopifyUnavailable("Shopify access denied" if "ACCESS_DENIED" in codes else "Shopify temporarily unavailable" if "THROTTLED" in codes else "Shopify query failed")
            data = payload.get("data")
            if not isinstance(data, dict):
                raise ShopifyUnavailable("invalid Shopify response")
            return data
        raise ShopifyUnavailable("Shopify temporarily unavailable")

    @staticmethod
    def _valid_handle(value: Any) -> bool:
        return isinstance(value, str) and len(value) <= 255 and bool(
            re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value))

    def _storefront_url(self, product: dict[str, Any], *, published_to_online_store: bool) -> str | None:
        if not isinstance(product, dict) or not published_to_online_store or product.get("status") != "ACTIVE":
            return None
        if not re.fullmatch(r"gid://shopify/Product/[0-9]+", str(product.get("id", ""))):
            return None
        handle = product.get("handle")
        if not self._valid_handle(handle):
            return None
        url = product.get("onlineStoreUrl")
        if url is None and "onlineStoreUrl" in product and self.store_mode == "password_protected_development":
            return f"https://{self.host}/products/{handle}"
        if not isinstance(url, str):
            return None
        try:
            parsed = urlparse(url)
            safe_origin = (parsed.scheme == "https" and parsed.hostname == self.host and parsed.port is None
                           and parsed.username is None and parsed.password is None and parsed.netloc == self.host)
        except ValueError:
            safe_origin = False
        if not safe_origin or not parsed.path.strip("/"):
            return None
        return f"https://{self.host}{parsed.path}"

    @staticmethod
    def _safe_shop_text(value: Any, limit: int = 500) -> str:
        text = html.unescape(str(value or ""))
        text = re.sub(r"<[^>]{0,500}>", " ", text)
        text = re.sub(r"[\x00-\x1f\x7f]", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        return redact(text, limit)

    @staticmethod
    def _normalize_variant(variant: dict[str, Any], currency: str | None = None) -> dict[str, Any]:
        item = variant.get("inventoryItem") or {}
        tracked = item.get("tracked")
        levels = []
        total: int | None = 0 if tracked is True else None
        level_limit_hit = bool((item.get("inventoryLevels") or {}).get("pageInfo", {}).get("hasNextPage"))
        for level in (item.get("inventoryLevels") or {}).get("nodes", []):
            available = next((q.get("quantity") for q in level.get("quantities", []) if q.get("name") == "available"), None)
            levels.append({"location": {"id": (level.get("location") or {}).get("id"), "name": ShopifyClient._safe_shop_text((level.get("location") or {}).get("name"))}, "available": available})
            if tracked is True and type(available) is int and total is not None:
                total += available
            elif tracked is True:
                total = None
        if tracked is not True:
            stock = "untracked" if tracked is False else "unknown"
            quantity = None
        elif total is None or not levels or level_limit_hit:
            stock, quantity = "unknown", None
        elif total > 0:
            stock, quantity = "in_stock", total
        else:
            stock, quantity = "out_of_stock", 0
        price = variant.get("price")
        if isinstance(price, dict):
            normalized_price = parse_money(
                price.get("amount"),
                price.get("currencyCode")
            )
        else:
            normalized_price = parse_money(price, currency)
        return {"id": variant.get("id"), "title": ShopifyClient._safe_shop_text(variant.get("title")), "price": normalized_price,
                "available_for_sale": variant.get("availableForSale"), "inventory_policy": variant.get("inventoryPolicy"),
                "tracked": tracked, "stock_status": stock, "available_quantity": quantity, "locations": levels}

    def normalize_product(self, product: dict[str, Any], *, published_to_online_store: bool = False) -> dict[str, Any] | None:
        storefront_url = self._storefront_url(product, published_to_online_store=published_to_online_store)
        if storefront_url is None:
            return None
        if not isinstance(product.get("title"), str) or not product["title"].strip():
            return None
        if not isinstance(product.get("priceRangeV2") or {}, dict) or not isinstance(product.get("variants") or {}, dict):
            return None
        price = (product.get("priceRangeV2") or {}).get("minVariantPrice") or {}
        if not isinstance(price, dict):
            return None
        normalized_price = parse_money(price.get("amount"), price.get("currencyCode"))
        if normalized_price["amount"] is None:
            return None
        variant_nodes = (product.get("variants") or {}).get("nodes") or []
        if not isinstance(variant_nodes, list) or any(not isinstance(v, dict) for v in variant_nodes):
            return None
        password_protected = self.store_mode == "password_protected_development"
        return {"id": product.get("id"), "title": self._safe_shop_text(product.get("title")), "handle": self._safe_shop_text(product.get("handle")),
                "storefront_url": storefront_url, "description": self._safe_shop_text(product.get("description"), 1200),
                "storefront_access": "password_protected_development" if password_protected else "public",
                "storefront_link_notice": "Password-protected development store; store password required." if password_protected else None,
                "price_from": normalized_price,
                "price": normalized_price,
                "variants": [self._normalize_variant(v, price.get("currencyCode")) for v in variant_nodes[:20]],
                "variants_complete": not bool((product.get("variants") or {}).get("pageInfo", {}).get("hasNextPage")),
                "source": "shopify", "observed_at": datetime.now(timezone.utc).isoformat()}

    @staticmethod
    def _search_terms(search: str) -> str:
        terms = re.findall(r"[A-Za-z0-9_-]+", search[:100])
        return " ".join(term for term in terms if term.upper() not in {"AND", "OR", "NOT"})

    def search_products(self, search: str, first: int = 10) -> list[dict[str, Any]]:
        first = max(1, min(int(first), 20))
        terms = self._search_terms(search)
        query = f"status:active published_status:published {terms}".strip()
        after: str | None = None
        results: list[dict[str, Any]] = []
        for _ in range(self.MAX_PAGES):
            data = self.query(self.PRODUCT_QUERY, {"q": query, "first": first, "after": after}, deadline=time.monotonic() + 12)
            connection = data.get("products") or {}
            for product in connection.get("nodes", []):
                normalized = self.normalize_product(product, published_to_online_store=True)
                if normalized:
                    results.append(normalized)
                    if len(results) >= first:
                        return results[:first]
            page_info = connection.get("pageInfo") or {}
            if not page_info.get("hasNextPage"):
                return results
            after = page_info.get("endCursor")
            if not after:
                raise ShopifyUnavailable("invalid Shopify pagination response")
        return results[:first]

    @staticmethod
    def _catalog_image(raw: Any) -> dict[str, str] | None:
        if not isinstance(raw, dict) or not isinstance(raw.get("url"), str):
            return None
        url = raw["url"]
        if len(url) > 2048 or any(ord(c) < 33 for c in url) or "\\" in url:
            return None
        try:
            parsed = urlparse(url)
            if parsed.scheme != "https" or parsed.netloc != "cdn.shopify.com" or not parsed.path.startswith("/") or parsed.fragment:
                return None
        except ValueError:
            return None
        return {"url": url, "alt_text": ShopifyClient._safe_shop_text(raw.get("altText"), 200)}

    def browse_products(self, search: str, first: int = 12, *, product_type: str = "", currency: str = "",
                        min_price: str = "", max_price: str = "", in_stock: bool = False,
                        sort: str = "relevance", gift_cards: str = "exclude", max_price_exclusive: bool = False) -> dict[str, Any]:
        """Bounded read-only search; filter price and stock on the SAME variant."""
        if not isinstance(search, str) or len(search) > 100 or not 1 <= first <= 20 or len(product_type) > 100:
            raise ValueError("invalid search")
        if sort not in {"relevance", "price_asc", "price_desc"} or gift_cards not in {"exclude", "include", "only"}:
            raise ValueError("invalid filter")
        if currency and not re.fullmatch(r"[A-Z]{3}", currency):
            raise ValueError("invalid currency")
        if (min_price or max_price or sort != "relevance") and not currency:
            raise ValueError("currency required for price filters and sorting")
        def bound(value: str) -> Decimal | None:
            if not value:
                return None
            if not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,4})?", value):
                raise ValueError("invalid price bound")
            return Decimal(value)
        low, high = bound(min_price), bound(max_price)
        if type(max_price_exclusive) is not bool or (max_price_exclusive and high is None):
            raise ValueError("invalid price ceiling")
        if low is not None and high is not None and (low > high or (max_price_exclusive and low == high)):
            raise ValueError("invalid price range")
        query = f"status:active published_status:published {self._search_terms(search)}".strip()
        deadline = time.monotonic() + 12
        results, seen, types = [], set(), set()
        after = None
        complete = False
        variants_incomplete = False
        for _ in range(self.MAX_PAGES):
            connection = (self.query(self.BROWSE_QUERY, {"q": query, "first": 12, "after": after}, deadline=deadline).get("products") or {})
            for raw in connection.get("nodes", []):
                p = self.normalize_product(raw, published_to_online_store=True)
                if not p or p["id"] in seen:
                    continue
                seen.add(p["id"])
                category = self._safe_shop_text(raw.get("productType"), 100)
                if category:
                    types.add(category)
                if product_type and category.casefold() != product_type.casefold():
                    continue
                gift = raw.get("isGiftCard")
                if gift_cards == "exclude" and gift is not False or gift_cards == "only" and gift is not True:
                    continue
                if not p["variants_complete"]:
                    variants_incomplete = True
                matching = []
                for v in p["variants"]:
                    money = v["price"]
                    if currency and money["currency"] != currency:
                        continue
                    amount = Decimal(money["amount"]) if money["amount"] is not None else None
                    if (low is not None or high is not None or sort != "relevance") and amount is None:
                        continue
                    if (low is not None and amount < low) or (high is not None and (amount > high or (max_price_exclusive and amount == high))):
                        continue
                    if in_stock and not (v["available_for_sale"] is True and v["stock_status"] == "in_stock"):
                        continue
                    matching.append(v)
                if not matching and (currency or low is not None or high is not None or in_stock or sort != "relevance"):
                    continue
                priced = [v["price"] for v in matching if v["price"]["amount"] is not None and v["price"]["currency"] == p["price"]["currency"]]
                p.update({"image": self._catalog_image(raw.get("featuredImage")), "product_type": category,
                          "is_gift_card": gift if type(gift) is bool else None,
                          "matching_variant_ids": [v["id"] for v in matching],
                          "matching_price_from": min(priced, key=lambda m: Decimal(m["amount"])) if priced else None})
                results.append(p)
            info = connection.get("pageInfo") or {}
            if not info.get("hasNextPage"):
                complete = True
                break
            cursor = info.get("endCursor")
            if not cursor or cursor == after:
                raise ShopifyUnavailable("invalid Shopify pagination response")
            after = cursor
        if sort != "relevance":
            results = [p for p in results if p["matching_price_from"] is not None]
            results.sort(key=lambda p: Decimal(p["matching_price_from"]["amount"]), reverse=sort == "price_desc")
        return {"items": results[:first], "catalog_contract": 1, "scan_complete": complete,
                "variants_complete": not variants_incomplete, "more_matches": len(results) > first,
                "product_types": sorted(types, key=str.casefold)}

    def get_product_details(self, product_id: str) -> dict[str, Any] | None:
        if not re.fullmatch(r"gid://shopify/Product/[0-9]+", product_id):
            raise ValueError("invalid product identifier")
        number = product_id.rsplit("/", 1)[1]
        query = f"id:{number} status:active published_status:published"
        products = (self.query(self.PRODUCT_BY_ID_QUERY, {"q": query}).get("products") or {}).get("nodes") or []
        if not isinstance(products, list) or len(products) != 1:
            return None
        product = products[0]
        if not isinstance(product, dict) or product.get("id") != product_id:
            return None
        return self.normalize_product(product, published_to_online_store=True)

    def compare_products(self, product_ids: list[str]) -> list[dict[str, Any]]:
        if not 2 <= len(product_ids) <= 4:
            raise ValueError("compare requires two to four products")
        results = [self.get_product_details(pid) for pid in product_ids]
        return [item for item in results if item is not None]

    @staticmethod
    def normalize_order(order: dict[str, Any], expected_customer_id: str) -> ShopifyOrder | None:
        customer_id = (order.get("customer") or {}).get("id")
        if customer_id != expected_customer_id:
            return None
        total = ((order.get("totalPriceSet") or {}).get("shopMoney") or {})
        line_items = []
        for line in (order.get("lineItems") or {}).get("nodes", [])[:50]:
            variant = line.get("variant") or {}
            line_items.append({"id": line.get("id"), "title": ShopifyClient._safe_shop_text(line.get("title")), "quantity": line.get("quantity"), "variant_id": variant.get("id"), "variant_title": ShopifyClient._safe_shop_text(variant.get("title"))})
        return ShopifyOrder(order.get("id", ""), order.get("name", ""), customer_id, order.get("createdAt", ""),
                            order.get("displayFinancialStatus"), order.get("displayFulfillmentStatus", "UNKNOWN"),
                            parse_money(total.get("amount"), total.get("currencyCode")), tuple(line_items))

    def get_customer_orders(self, customer_id: str, limit: int = 10, order_name: str | None = None) -> list[ShopifyOrder]:
        if not re.fullmatch(r"gid://shopify/Customer/[0-9]+", customer_id):
            raise ValueError("invalid mapped customer identifier")
        limit = max(1, min(int(limit), 20))
        target = "#" + order_name.lstrip("#").upper() if order_name else None
        after: str | None = None
        matches: list[ShopifyOrder] = []
        for _ in range(self.MAX_PAGES):
            data = self.query(self.CUSTOMER_ORDERS_QUERY, {"id": customer_id, "first": self.MAX_PAGE_SIZE, "after": after}, deadline=time.monotonic() + 15)
            customer = data.get("customer")
            if not isinstance(customer, dict) or customer.get("id") != customer_id:
                return []
            connection = customer.get("orders") or {}
            for raw in connection.get("nodes", []):
                order = self.normalize_order(raw, customer_id)
                if order and (target is None or order.name.upper() == target):
                    matches.append(order)
                    if target or len(matches) >= limit:
                        return matches[:limit]
            page_info = connection.get("pageInfo") or {}
            if not page_info.get("hasNextPage"):
                break
            after = page_info.get("endCursor")
            if not after:
                raise ShopifyUnavailable("invalid Shopify pagination response")
        return matches[:limit]

