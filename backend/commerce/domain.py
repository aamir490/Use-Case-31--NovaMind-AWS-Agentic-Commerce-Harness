from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class JobSubmit(StrictModel):
    prompt: str = Field(min_length=1, max_length=4000)
    conversation_id: str | None = Field(default=None, max_length=80)


class OrderLookup(StrictModel):
    order_name: str = Field(min_length=2, max_length=32, pattern=r"^#?[A-Za-z0-9-]+$")


class ReturnProposal(StrictModel):
    order_name: str = Field(min_length=2, max_length=32, pattern=r"^#?[A-Za-z0-9-]+$")
    line_item_ids: list[str] = Field(min_length=1, max_length=10)
    reason: str = Field(min_length=3, max_length=500)

    @field_validator("line_item_ids")
    @classmethod
    def unique_line_items(cls, v: list[str]) -> list[str]:
        if len(v) != len(set(v)):
            raise ValueError("line item IDs must be unique")
        return v


class ReturnConfirmation(StrictModel):
    proposal_id: str = Field(min_length=36, max_length=36, pattern=r"^[0-9a-f-]{36}$")


class MappingProvision(StrictModel):
    subject: str = Field(min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    shopify_customer_id: str = Field(pattern=r"^gid://shopify/Customer/[0-9]+$")


class ApprovalDecision(StrictModel):
    decision: str
    reviewer_reason: str = Field(min_length=3, max_length=500)

    @field_validator("decision")
    @classmethod
    def valid_decision(cls, v: str) -> str:
        if v not in {"approve", "reject"}:
            raise ValueError("decision must be approve or reject")
        return v


class Decision(StrictModel):
    decision: str
    reviewer_reason: str = Field(min_length=3, max_length=500)

    @field_validator("decision")
    @classmethod
    def valid_decision(cls, v: str) -> str:
        if v not in {"approve", "reject"}:
            raise ValueError("decision must be approve or reject")
        return v


class JobState(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"


def parse_money(value: Any, currency: str | None) -> dict[str, str | None]:
    if not currency or not re.fullmatch(r"[A-Z]{3}", currency):
        return {"amount": None, "currency": currency}
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return {"amount": None, "currency": currency}
    if not amount.is_finite() or amount < 0:
        return {"amount": None, "currency": currency}
    return {"amount": format(amount, "f"), "currency": currency}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()
