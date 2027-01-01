"""Synthetic records. The countries are fictional and their dialling codes are unassigned,
so no phone number here can belong to a real person."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

Record = dict[str, Any]


@dataclass
class Platform:
    """One country's records, each keyed by ID. Amounts are in minor units, such as cents."""

    code: str
    subscribers: dict[str, Record] = field(default_factory=dict)
    sessions: dict[str, Record] = field(default_factory=dict)
    messages: dict[str, Record] = field(default_factory=dict)
    charges: dict[str, Record] = field(default_factory=dict)
    # Idempotency key to the ID of the message that the first request created.
    resends: dict[str, str] = field(default_factory=dict)


def _build(code: str, dial_code: str, first_id: int, unit: int, now: datetime) -> Platform:
    """The same four support cases in each country, with different IDs, numbers and amounts.

    They happened in the last two hours, so "I bought data earlier today" matches the records.
    """
    platform = Platform(code)
    price = 5 * unit

    def add_case(
        case: int,
        name: str,
        *,
        completed: bool = True,
        product_status: str = "delivered",
        failure: str | None = None,
    ) -> None:
        phone = f"{dial_code}555010{case}"
        started = now.replace(microsecond=0) - timedelta(hours=2) + timedelta(minutes=case)

        def at(seconds: int) -> str:
            return (started + timedelta(seconds=seconds)).isoformat()

        number = first_id + case - 1
        session_id, charge_id, message_id = (
            f"{code}-{kind}-{number}" for kind in ("USSD", "CHG", "SMS")
        )
        platform.subscribers[phone] = {
            "phone_number": phone,
            "full_name": name,
            "status": "active",
            "plan": "prepaid",
            "balance": (10 + case) * unit,
        }
        platform.sessions[session_id] = {
            "session_id": session_id,
            "phone_number": phone,
            "service_code": "*100#",
            "started_at": at(0),
            "outcome": "completed" if completed else "timed_out",
            "steps": [
                {
                    "time": at(0),
                    "screen": "1. Buy data  2. Check balance",
                    "customer_input": "1",
                },
                {
                    "time": at(8),
                    "screen": "1GB data bundle, valid 7 days. 1. Confirm  2. Cancel",
                    "customer_input": "1" if completed else None,
                },
            ],
            "charge_id": charge_id if completed else None,
        }
        if not completed:
            return
        platform.charges[charge_id] = {
            "charge_id": charge_id,
            "phone_number": phone,
            "time": at(15),
            "product": "1GB data bundle, 7 days",
            "amount": price,
            "payment_status": "completed",
            "product_status": product_status,
            "session_id": session_id,
            "receipt_message_id": message_id,
        }
        # The network keeps trying to deliver an SMS for 30 minutes, then gives up.
        final, final_seconds = ("failed", 17 + 30 * 60) if failure else ("delivered", 40)
        platform.messages[message_id] = {
            "message_id": message_id,
            "phone_number": phone,
            "purpose": "purchase receipt",
            "text": f"Dear {name}, you bought 1GB, valid 7 days. Ref {charge_id}.",
            "status": final,
            "events": [
                {"time": at(16), "status": "queued", "detail": "Accepted"},
                {"time": at(17), "status": "sent", "detail": "Sent to the network"},
                {
                    "time": at(final_seconds),
                    "status": final,
                    "detail": failure or "Confirmed by the handset",
                },
            ],
            "charge_id": charge_id,
            "resend_of": None,
        }

    add_case(
        1,
        "Test Customer One",
        failure="Handset switched off until the message expired after 30 minutes",
    )
    add_case(2, "Test Customer Two", completed=False)
    add_case(3, "Test Customer Three", product_status="not_delivered")
    add_case(4, "Test Customer Four")
    return platform


def build_platforms(now: datetime) -> dict[str, Platform]:
    return {
        "XN": _build("XN", "+210", first_id=1001, unit=100, now=now),
        "XE": _build("XE", "+214", first_id=2001, unit=2500, now=now),
        "XS": _build("XS", "+215", first_id=3001, unit=150, now=now),
    }
