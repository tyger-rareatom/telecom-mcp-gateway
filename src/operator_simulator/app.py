"""The simulator's HTTP API. Each country has its own path and its own API key."""

import hmac
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from operator_simulator.data import Platform, Record, build_platforms


def build_simulator(api_keys: Mapping[str, str]) -> Starlette:
    platforms = build_platforms(datetime.now(UTC))

    def platform_for(request: Request) -> Platform:
        code = request.path_params["country"]
        expected = api_keys.get(code)
        given = request.headers.get("X-Api-Key", "")
        if expected is None or not hmac.compare_digest(given.encode(), expected.encode()):
            raise HTTPException(401, "Wrong API key for this country")
        return platforms[code]

    def lookup(records: Mapping[str, Record], key: str) -> Record:
        if key not in records:
            raise HTTPException(404, "Not found")
        return records[key]

    def show(
        select: Callable[[Platform], dict[str, Record]],
    ) -> Callable[[Request], Any]:
        async def endpoint(request: Request) -> JSONResponse:
            return JSONResponse(lookup(select(platform_for(request)), request.path_params["id"]))

        return endpoint

    async def activity(request: Request) -> JSONResponse:
        platform = platform_for(request)
        phone = request.path_params["id"]
        lookup(platform.subscribers, phone)
        limit = int(request.query_params.get("limit", "10"))
        items = _activity(platform, phone)
        return JSONResponse(
            {"phone_number": phone, "items": items[:limit], "has_more": len(items) > limit}
        )

    async def resend(request: Request) -> JSONResponse:
        platform = platform_for(request)
        original = lookup(platform.messages, request.path_params["id"])
        key = request.headers.get("Idempotency-Key")
        if not key:
            raise HTTPException(400, "Idempotency-Key is required")

        # There is no await between the check and the write, so two requests cannot interleave.
        already_resent = key in platform.resends
        if not already_resent:
            if original["status"] != "failed":
                raise HTTPException(409, "Only a failed message can be resent")
            platform.resends[key] = _send_again(platform, original)
        return JSONResponse(
            {
                "original_message_id": original["message_id"],
                "new_message_id": platform.resends[key],
                "already_resent": already_resent,
            }
        )

    return Starlette(
        routes=[
            Route("/{country}/v1/subscribers/{id}", show(lambda p: p.subscribers)),
            Route("/{country}/v1/subscribers/{id}/activity", activity),
            Route("/{country}/v1/ussd-sessions/{id}", show(lambda p: p.sessions)),
            Route("/{country}/v1/messages/{id}", show(lambda p: p.messages)),
            Route("/{country}/v1/messages/{id}/resend", resend, methods=["POST"]),
            Route("/{country}/v1/charges/{id}", show(lambda p: p.charges)),
        ]
    )


def _activity(platform: Platform, phone: str) -> list[Record]:
    items = [
        {
            "type": "ussd_session",
            "id": session["session_id"],
            "time": session["started_at"],
            "summary": f"USSD {session['service_code']}: {session['outcome']}",
        }
        for session in platform.sessions.values()
        if session["phone_number"] == phone
    ]
    items += [
        {
            "type": "charge",
            "id": charge["charge_id"],
            "time": charge["time"],
            "summary": f"{charge['product']}: payment {charge['payment_status']}",
        }
        for charge in platform.charges.values()
        if charge["phone_number"] == phone
    ]
    items += [
        {
            "type": "sms",
            "id": message["message_id"],
            "time": message["events"][0]["time"],
            "summary": f"SMS {message['purpose']}: {message['status']}",
        }
        for message in platform.messages.values()
        if message["phone_number"] == phone
    ]
    return sorted(items, key=lambda item: item["time"], reverse=True)


def _send_again(platform: Platform, original: Record) -> str:
    """Create the new message. It arrives in under a second."""
    number = max(int(message_id.rsplit("-", 1)[1]) for message_id in platform.messages) + 1
    new_id = f"{platform.code}-SMS-{number}"
    queued = datetime.now(UTC)

    def at(milliseconds: int) -> str:
        return (queued + timedelta(milliseconds=milliseconds)).isoformat()

    platform.messages[new_id] = {
        **original,
        "message_id": new_id,
        "status": "delivered",
        "events": [
            {"time": at(0), "status": "queued", "detail": "Accepted"},
            {"time": at(200), "status": "sent", "detail": "Sent to the network"},
            {"time": at(900), "status": "delivered", "detail": "Confirmed by the handset"},
        ],
        "resend_of": original["message_id"],
    }
    return new_id
