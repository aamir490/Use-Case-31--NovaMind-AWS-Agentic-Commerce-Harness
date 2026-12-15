import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from commerce.domain import JobSubmit, parse_money
from commerce.harness import (
    GATEWAY_TOOLS,
    GATEWAY_ALLOWED_TOOLS,
    INLINE_SCHEMAS,
    assemble_stream,
    HarnessAdapter,
    validate_inline_arguments,
)
from commerce.tools import resolve, _validate
from commerce.business import MappingRepository, BusinessError, inline_handler
from commerce.security import Forbidden, owner_key, principal_from_gateway_context, redact
from commerce.shopify import ShopifyClient


SCOPES = "read_products,read_inventory,read_locations,read_orders,read_customers"


def client_for(handler):
    return ShopifyClient(
        "your-store.myshopify.com",
        "2026-10",
        lambda: ("test-client", "test-secret"),
        httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False),
    )


def test_nine_tool_contract_names_and_schema():
    assert GATEWAY_TOOLS == (
        "search_products",
        "get_product_details",
        "compare_products",
        "check_inventory",
        "search_store_policies",
    )
    assert GATEWAY_ALLOWED_TOOLS == tuple(f"commerce-catalog___{name}" for name in GATEWAY_TOOLS)
    assert set(INLINE_SCHEMAS) == {
        "get_my_orders",
        "track_order",
        "request_return",
        "get_return_status",
    }
    assert sum(map(len, (GATEWAY_TOOLS, tuple(INLINE_SCHEMAS)))) == 9


def test_job_validation_and_money_unknowns():
    assert JobSubmit(prompt="hello").prompt == "hello"
    with pytest.raises(Exception):
        JobSubmit(prompt=" ")
    assert parse_money("not a price", "INR") == {"amount": None, "currency": "INR"}
    assert parse_money("100.20", "INR")["amount"] == "100.20"


def test_authority_comes_from_gateway_claims_only():
    claims = {
        "sub": "customer_123456",
        "token_use": "access",
        "cognito:groups": "Customer",
        "iss": "https://issuer.example",
        "client_id": "spa",
        "scope": "openid commerce/api",
        "exp": 2000000000,
    }
    p = principal_from_gateway_context(
        {"requestContext": {"authorizer": {"jwt": {"claims": claims}}}},
        issuer="https://issuer.example",
        client_id="spa",
        now=100,
    )
    assert not p.is_admin
    admin_claims = {**claims, "cognito:groups": "Administrator"}
    admin = principal_from_gateway_context(
        {"requestContext": {"authorizer": {"jwt": {"claims": admin_claims}}}},
        issuer="https://issuer.example", client_id="spa", now=100,
    )
    assert admin.is_admin
    with pytest.raises(Forbidden):
        principal_from_gateway_context({"body": {"sub": "customer_123456", "group": "Admin"}})
    with pytest.raises(Forbidden):
        principal_from_gateway_context(
            {
                "requestContext": {
                    "authorizer": {
                        "jwt": {
                            "claims": {
                                "sub": "customer_123456",
                                "token_use": "access",
                                "cognito:groups": "Other",
                            }
                        }
                    }
                }
            }
        )


@pytest.mark.parametrize(
    "changes", [{"exp": 1}, {"iss": "https://wrong"}, {"client_id": "other"}, {"scope": "openid"}]
)
def test_gateway_claims_expiry_issuer_client_and_scope(changes):
    claims = {
        "sub": "customer_123456",
        "token_use": "access",
        "cognito:groups": "Customer",
        "iss": "https://issuer.example",
        "client_id": "spa",
        "scope": "openid commerce/api",
        "exp": 200,
    }
    claims.update(changes)
    event = {"requestContext": {"authorizer": {"jwt": {"claims": claims}}}}
    with pytest.raises(Forbidden):
        principal_from_gateway_context(
            event, issuer="https://issuer.example", client_id="spa", now=100
        )


def test_owner_is_opaque_and_redaction():
    assert len(owner_key("customer_123456")) == 64
    assert "name@example.com" not in redact("mail name@example.com or +1 555 333 2222")


def test_graphql_read_only_and_redirect_configuration():
    with pytest.raises(ValueError):
        ShopifyClient("evil.example", "2026-10", lambda: ("x", "y"))
    c = ShopifyClient("your-store.myshopify.com", "2026-10", lambda: ("x", "y"))
    with pytest.raises(ValueError):
        c.query("mutation { productCreate }", {})
    assert c.http.follow_redirects is False
    c.http.close()


def test_shopify_search_filters_storefront_and_sanitizes_search():
    seen = {}

    def handler(request):
        if request.url.path.endswith("access_token"):
            return httpx.Response(
                200, json={"access_token": "synthetic-token", "expires_in": 86400, "scope": SCOPES}
            )
        seen.update(__import__("json").loads(request.content))
        products = [
            {
                "id": "gid://shopify/Product/1",
                "title": "Visible",
                "handle": "visible",
                "status": "ACTIVE",
                "onlineStoreUrl": "https://your-store.myshopify.com/products/visible",
                "priceRangeV2": {"minVariantPrice": {"amount": "10.50", "currencyCode": "INR"}},
                "variants": {"nodes": []},
            },
            {
                "id": "gid://shopify/Product/2",
                "title": "Wrong host",
                "handle": "a",
                "status": "ACTIVE",
                "onlineStoreUrl": "https://evil.example/products/a",
            },
            {
                "id": "gid://shopify/Product/3",
                "title": "Draft",
                "handle": "draft",
                "status": "DRAFT",
                "onlineStoreUrl": "https://your-store.myshopify.com/products/draft",
            },
        ]
        return httpx.Response(200, json={"data": {"products": {"nodes": products}}})

    client = client_for(handler)
    result = client.search_products('bag status:archived "', 50)
    assert [x["title"] for x in result] == ["Visible"]
    assert result[0]["price"] == {"amount": "10.50", "currency": "INR"}
    assert seen["variables"]["q"] == "status:active published_status:published bag status archived"
    client.http.close()


def test_shopify_response_text_is_sanitized_and_url_origin_is_exact():
    client = ShopifyClient("your-store.myshopify.com", "2026-10", lambda: ("x", "y"))
    product = {
        "id": "gid://shopify/Product/4", "status": "ACTIVE", "title": "Bag <script>bad()</script> name@example.com",
        "handle": "bag", "onlineStoreUrl": "https://your-store.myshopify.com/products/bag",
        "description": "<b>Soft</b> +1 555 333 2222",
        "priceRangeV2": {"minVariantPrice": {"amount": "12.00", "currencyCode": "INR"}},
        "variants": {"nodes": [{"title": "Blue <b>Large</b>", "inventoryItem": {"tracked": False}}]},
    }
    result = client.normalize_product(product, published_to_online_store=True)
    assert "<script>" not in result["title"] and "name@example.com" not in result["title"]
    assert "<b>" not in result["description"] and "555 333 2222" not in result["description"]
    assert "<b>" not in result["variants"][0]["title"]
    product["onlineStoreUrl"] += "?email=name%40example.com#fragment"
    assert "?" not in client.normalize_product(product, published_to_online_store=True)["storefront_url"]
    for url in ("https://user@your-store.myshopify.com/products/a", "https://your-store.myshopify.com:443/products/a"):
        product["onlineStoreUrl"] = url
        assert client.normalize_product(product, published_to_online_store=True) is None


def test_shopify_refreshes_once_after_401():
    counts = {"token": 0, "query": 0}

    def handler(request):
        if request.url.path.endswith("access_token"):
            counts["token"] += 1
            return httpx.Response(
                200,
                json={
                    "access_token": f"token-{counts['token']}",
                    "expires_in": 86400,
                    "scope": SCOPES,
                },
            )
        counts["query"] += 1
        if counts["query"] == 1:
            return httpx.Response(401)
        return httpx.Response(200, json={"data": {"shop": {"name": "masked"}}})

    client = client_for(handler)
    assert client.query("query { shop { name } }", {}) == {"shop": {"name": "masked"}}
    assert counts == {"token": 2, "query": 2}
    client.http.close()


def test_shopify_graphql_errors_are_sanitized_and_access_denied_distinct():
    def handler(request):
        if request.url.path.endswith("access_token"):
            return httpx.Response(
                200, json={"access_token": "synthetic-token", "expires_in": 86400, "scope": SCOPES}
            )
        return httpx.Response(
            200,
            json={
                "errors": [
                    {"message": "private response body", "extensions": {"code": "ACCESS_DENIED"}}
                ]
            },
        )

    client = client_for(handler)
    with pytest.raises(Exception, match="Shopify access denied"):
        client.query("query { shop { name } }", {})
    client.http.close()


def test_stream_assembly_complete_inline_only_after_tool_use_stop():
    events = [
        {
            "contentBlockStart": {
                "contentBlockIndex": 0,
                "start": {"toolUse": {"toolUseId": "tu-1", "name": "track_order", "type": "tool_use"}},
            }
        },
        {
            "contentBlockDelta": {
                "contentBlockIndex": 0,
                "delta": {"toolUse": {"input": '{"order_'}},
            }
        },
        {
            "contentBlockDelta": {
                "contentBlockIndex": 0,
                "delta": {"toolUse": {"input": 'name":"#1001"}'}},
            }
        },
        {"contentBlockStop": {"contentBlockIndex": 0}},
        {"metadata": {"usage": {"inputTokens": 5, "outputTokens": 2}, "metrics": {"latencyMs": 88}}},
        {"messageStop": {"stopReason": "tool_use"}},
    ]
    r = assemble_stream(events)
    assert r.handoffs[0].arguments == {"order_name": "#1001"}
    assert r.input_tokens == 5
    assert r.model_latency_ms == 88
    events[-1] = {"messageStop": {"stopReason": "end_turn"}}
    assert not assemble_stream(events).handoffs


def test_unknown_and_error_streams_fail_closed():
    r = assemble_stream(
        [{"runtimeClientError": {"message": "redacted"}}, {"messageStop": {"stopReason": "error"}}]
    )
    assert r.failed and not r.handoffs


def test_gateway_tool_use_is_tracked_but_never_sent_to_inline_dispatch():
    result = assemble_stream([
        {"contentBlockStart":{"contentBlockIndex":2,"start":{"toolUse":{"toolUseId":"gateway-1","name":"commerce-catalog___search_products","type":"mcp_tool_use","serverName":"commerce-catalog"}}}},
        {"contentBlockStop":{"contentBlockIndex":2}},
        {"messageStop":{"stopReason":"end_turn"}},
    ])
    assert not result.handoffs
    assert result.tool_calls == [{"name":"commerce-catalog___search_products","success":None,"source":"gateway"}]


def test_gateway_tools_validate_allowlist_and_return_deterministic_empty_results():
    assert resolve("search_store_policies", {"query": "not-a-policy"}) == {"items": []}
    with pytest.raises(ValueError):
        _validate("search_products", {"query": "bag", "customer_id": "gid://shopify/Customer/1"})
    with pytest.raises(ValueError):
        _validate("unknown", {})


def test_gateway_product_contracts_with_fake_client():
    class Fake:
        def get_product_details(self, product_id):
            return {"id": product_id, "variants": [{"stock_status": "unknown"}]}

        def compare_products(self, ids):
            return [{"id": x} for x in ids]

        def browse_products(self, query, limit, **filters):
            assert query == 'bag' and limit == 10
            assert filters == {
                'product_type': '', 'currency': '', 'min_price': '', 'max_price': '',
                'max_price_exclusive': False, 'in_stock': False,
                'sort': 'relevance', 'gift_cards': 'exclude',
            }
            self.browse_called = True
            return {'items': [], 'product_types': [], 'scan_complete': True,
                    'variants_complete': True, 'more_matches': False}

    client = Fake()
    result = resolve("search_products", {"query": "bag"}, client)
    assert client.browse_called is True
    assert result['search_contract'] == 2
    assert result['items'] == [] and result['returned_count'] == 0
    assert result['constraints_applied'] == {
        'query': 'bag', 'limit': 10, 'product_type': '', 'currency': '',
        'min_price': '', 'max_price': '', 'max_price_exclusive': False,
        'in_stock': False, 'sort': 'relevance', 'gift_cards': 'exclude',
    }
    assert result['product_types'] == []
    assert result['scan_complete'] is True and result['variants_complete'] is True
    assert result['more_matches'] is False and result['incomplete_evidence'] is False
    assert isinstance(result['notice'], str) and result['notice']
    assert resolve("get_product_details", {"product_id": "gid://shopify/Product/1"}, client)[
        "item"
    ]["id"].endswith("/1")
    assert (
        resolve("check_inventory", {"product_id": "gid://shopify/Product/1"}, client)["variants"][
            0
        ]["stock_status"]
        == "unknown"
    )
    assert (
        len(
            resolve(
                "compare_products",
                {"product_ids": ["gid://shopify/Product/1", "gid://shopify/Product/2"]},
                client,
            )["items"]
        )
        == 2
    )


def test_order_is_not_returned_when_shopify_customer_association_differs():
    order = {
        "id": "gid://shopify/Order/1",
        "name": "#1",
        "customer": {"id": "gid://shopify/Customer/2"},
    }
    assert ShopifyClient.normalize_order(order, "gid://shopify/Customer/1") is None


def test_order_response_text_is_sanitized():
    order = {"id": "gid://shopify/Order/1", "name": "#1", "createdAt": "2026-01-01T00:00:00Z",
             "customer": {"id": "gid://shopify/Customer/1"},
             "lineItems": {"nodes": [{"id": "gid://shopify/LineItem/1", "title": "Gift <b>name@example.com</b>",
                                         "quantity": 1, "variant": {"title": "+1 555 333 2222"}}]}}
    normalized = ShopifyClient.normalize_order(order, "gid://shopify/Customer/1")
    assert "name@example.com" not in normalized.public()["line_items"][0]["title"]
    assert "555 333 2222" not in normalized.public()["line_items"][0]["variant_title"]


def test_inline_argument_schema_rejects_extra_or_malformed_fields():
    with pytest.raises(ValueError):
        validate_inline_arguments(
            "track_order", {"order_name": "#1001", "customer_id": "gid://shopify/Customer/1"}
        )
    with pytest.raises(ValueError):
        validate_inline_arguments(
            "request_return", {"order_name": "#2", "line_item_ids": ["x", "x"], "reason": "ok"}
        )
    assert validate_inline_arguments("get_my_orders", {"limit": 3}) == {"limit": 3}


def test_harness_inline_handoff_uses_documented_same_session_result():
    def handoff():
        return [
            {
                "contentBlockStart": {
                    "contentBlockIndex": 0,
                    "start": {"toolUse": {"toolUseId": "call-1", "name": "track_order", "type": "tool_use"}},
                }
            },
            {
                "contentBlockDelta": {
                    "contentBlockIndex": 0,
                    "delta": {"toolUse": {"input": '{"order_name":"#1001"}'}},
                }
            },
            {"contentBlockStop": {"contentBlockIndex": 0}},
            {"hookEvent": {"hookEventId": "00000000-0000-0000-0000-000000000001", "name": "authorize_tool", "type": "before_tool_call", "decision": "allow"}},
            {"metadata": {"usage": {"inputTokens": 3, "outputTokens": 2}}},
            {"messageStop": {"stopReason": "tool_use"}},
        ]

    def done():
        return [
            {"contentBlockStart": {"contentBlockIndex": 0, "start": {}}},
            {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "Order shipped"}}},
            {"contentBlockStop": {"contentBlockIndex": 0}},
            {"metadata": {"usage": {"inputTokens": 5, "outputTokens": 4}}},
            {"messageStop": {"stopReason": "end_turn"}},
        ]

    class Client:
        def __init__(self):
            self.calls = []

        def invoke_harness(self, **kwargs):
            self.calls.append(kwargs)
            return {"stream": handoff() if len(self.calls) == 1 else done()}

    adapter = HarnessAdapter.__new__(HarnessAdapter)
    adapter.harness_arn = "arn:synthetic:harness"
    adapter.gateway_arn = "arn:synthetic:gateway"
    adapter.client = Client()
    rate_checks = []
    adapter.before_request = lambda: rate_checks.append(True)
    seen = []
    result = adapter.invoke_with_handoffs(
        "1" * 36,
        "trusted-owner",
        "track my order",
        lambda name, args: seen.append((name, args)) or {"status": "FULFILLED"},
    )
    assert result.stop_reason == "end_turn" and result.text == "Order shipped"
    assert (result.input_tokens, result.output_tokens) == (8, 6)
    assert len(rate_checks) == 2
    assert seen == [("track_order", {"order_name": "#1001"})]
    assert adapter.client.calls[1]["runtimeSessionId"] == "1" * 36
    assert (
        adapter.client.calls[1]["messages"][0]["content"][0]["toolResult"]["toolUseId"] == "call-1"
    )


def test_model_rate_slot_reserves_four_second_interval():
    from commerce.worker import acquire_model_slot

    class Table:
        values = None

        def update_item(self, **kwargs):
            self.values = kwargs["ExpressionAttributeValues"]

    class Context:
        def get_remaining_time_in_millis(self):
            return 20_000

    table = Table()
    acquire_model_slot(table, Context())
    assert table.values[":next"] - table.values[":now"] == 4


def test_customer_mapping_is_server_resolved_and_missing_mapping_fails_closed():
    from commerce.security import owner_key

    class Table:
        rows = {}

        def get_item(self, **kwargs):
            return {"Item": self.rows.get((kwargs["Key"]["PK"], kwargs["Key"]["SK"]))}

    table = Table()
    subject = "customer_123456"
    table.rows[("OWNER#" + owner_key(subject), "PROFILE")] = {
        "status": "ACTIVE",
        "shopify_customer_id": "gid://shopify/Customer/101",
    }
    assert MappingRepository(table).get(subject) == "gid://shopify/Customer/101"
    with pytest.raises(BusinessError):
        MappingRepository(table).get("customer_987654")

    class Shopify:
        def get_customer_orders(self, customer_id, **kwargs):
            assert customer_id == "gid://shopify/Customer/101"
            return []

    assert inline_handler("get_my_orders", {}, owner_key(subject), table, Shopify()) == {
        "items": []
    }
    with pytest.raises(BusinessError):
        inline_handler("get_my_orders", {}, owner_key("customer_987654"), table, Shopify())
