"""What each tool returns.

These models are allow-lists. The operator API also returns names and SMS text;
those fields are not declared here, so they are dropped and never reach Claude.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class Money(BaseModel):
    amount: str = Field(description="Decimal amount in the country's currency, such as 12.50.")
    currency: str


class Subscriber(BaseModel):
    phone_number: str
    status: Literal["active", "suspended"]
    plan: Literal["prepaid", "postpaid"]
    balance: Money


class Activity(BaseModel):
    type: Literal["ussd_session", "sms", "charge"]
    id: str = Field(description="Pass this ID to the tool for its type to see the details.")
    time: datetime
    summary: str


class RecentActivity(BaseModel):
    phone_number: str
    items: list[Activity] = Field(description="Newest first.")
    has_more: bool = Field(description="True if older items exist. Ask again with a higher limit.")


class UssdStep(BaseModel):
    time: datetime
    screen: str
    customer_input: str | None = Field(description="Null if the customer did not answer.")


class UssdSession(BaseModel):
    session_id: str
    phone_number: str
    service_code: str
    started_at: datetime
    outcome: Literal["completed", "timed_out"]
    steps: list[UssdStep]
    charge_id: str | None = Field(description="Null if the session did not lead to a charge.")


class DeliveryEvent(BaseModel):
    time: datetime
    status: Literal["queued", "sent", "delivered", "failed"]
    detail: str


class MessageTrace(BaseModel):
    message_id: str
    phone_number: str
    purpose: str
    status: Literal["queued", "sent", "delivered", "failed"]
    events: list[DeliveryEvent]
    charge_id: str | None
    resend_of: str | None = Field(description="The original message, if this one is a resend.")


class Charge(BaseModel):
    charge_id: str
    phone_number: str
    time: datetime
    product: str
    amount: Money
    payment_status: Literal["completed", "failed"]
    product_status: Literal["delivered", "not_delivered"] = Field(
        description="not_delivered with a completed payment means that the customer paid and got nothing."
    )
    session_id: str | None
    receipt_message_id: str | None


class ResendResult(BaseModel):
    original_message_id: str
    new_message_id: str = Field(description="Pass this to trace_message to check delivery.")
    already_resent: bool = Field(
        description="True if an earlier request already sent it. No second SMS was sent."
    )
