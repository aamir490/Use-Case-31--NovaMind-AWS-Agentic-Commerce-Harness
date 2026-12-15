from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    mode: str
    region: str
    shop_domain: str
    shopify_api_version: str
    shopify_secret_arn: str
    table_name: str
    harness_arn: str
    gateway_arn: str
    cognito_issuer: str
    cognito_client_id: str
    allowed_origins: tuple[str, ...]
    max_job_seconds: int = 120
    max_prompt_chars: int = 4000

    @classmethod
    def load(cls) -> "Settings":
        mode = os.getenv("APP_MODE", "production")
        if mode not in {"production", "local-demo"}:
            raise ValueError("APP_MODE must be production or local-demo")
        values = dict(
            mode=mode,
            region=os.getenv("AWS_REGION", "us-east-1"),
            shop_domain=os.getenv("SHOPIFY_SHOP_DOMAIN", "your-store.myshopify.com"),
            shopify_api_version=os.getenv("SHOPIFY_API_VERSION", "2026-10"),
            shopify_secret_arn=os.getenv("SHOPIFY_SECRET_ARN", ""),
            table_name=os.getenv("STATE_TABLE_NAME", ""),
            harness_arn=os.getenv("HARNESS_ARN", ""),
            gateway_arn=os.getenv("GATEWAY_ARN", ""),
            cognito_issuer=os.getenv("COGNITO_ISSUER", ""),
            cognito_client_id=os.getenv("COGNITO_CLIENT_ID", ""),
            allowed_origins=tuple(x.strip() for x in os.getenv("ALLOWED_ORIGINS", "").split(",") if x.strip()),
        )
        if mode == "production":
            missing = [key for key in ("shopify_secret_arn", "table_name", "harness_arn", "gateway_arn", "cognito_issuer", "cognito_client_id", "allowed_origins") if not values[key]]
            if missing:
                raise ValueError("Missing production configuration: " + ", ".join(missing))
        return cls(**values)
