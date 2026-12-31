"""The HTTP client for one country's operator platform."""

import logging
from decimal import Decimal
from typing import Any
from urllib.parse import quote

import httpx2

from telecom_mcp_gateway.config import Country
from telecom_mcp_gateway.models import Money

logger = logging.getLogger(__name__)

_TIMEOUT_SECONDS = 5.0
_ATTEMPTS = 2
_RETRY_STATUSES = frozenset({502, 503, 504})


class RecordNotFound(Exception):
    pass


class RequestConflict(Exception):
    pass


class PlatformUnavailable(Exception):
    pass


class OperatorApi:
    def __init__(
        self, country: Country, transport: httpx2.AsyncBaseTransport | None = None
    ) -> None:
        self.country = country
        self._http = httpx2.AsyncClient(
            base_url=country.base_url,
            headers={"X-Api-Key": country.api_key},
            timeout=_TIMEOUT_SECONDS,
            transport=transport,
        )

    async def close(self) -> None:
        await self._http.aclose()

    def money(self, minor_units: int) -> Money:
        """Turn 1250 into 12.50, or leave it as 1250 where the currency has no decimals."""
        decimals = self.country.currency_decimals
        amount = Decimal(minor_units).scaleb(-decimals)
        return Money(amount=f"{amount:.{decimals}f}", currency=self.country.currency)

    async def get(self, *path: str, **query: int) -> dict[str, Any]:
        return await self._request("GET", path, params=query)

    async def resend_message(self, message_id: str) -> dict[str, Any]:
        # The key comes from the message, not from the model. However many times this
        # request is retried, and by whichever instance, the platform sees the same key.
        return await self._request(
            "POST",
            ("messages", message_id, "resend"),
            headers={"Idempotency-Key": f"resend:{message_id}"},
        )

    async def _request(self, method: str, path: tuple[str, ...], **options: Any) -> dict[str, Any]:
        url = "/" + "/".join(quote(part, safe="") for part in path)
        response = await self._send_with_retry(method, url, **options)
        if response.status_code == 404:
            raise RecordNotFound
        if response.status_code == 409:
            raise RequestConflict
        if not response.is_success:
            logger.error("%s platform returned %s", self.country.code, response.status_code)
            raise PlatformUnavailable
        body: dict[str, Any] = response.json()
        return body

    async def _send_with_retry(self, method: str, url: str, **options: Any) -> httpx2.Response:
        """Try twice. This is safe for the write too, because of its idempotency key."""
        for attempt in range(1, _ATTEMPTS + 1):
            try:
                response = await self._http.request(method, url, **options)
            except httpx2.TransportError as error:
                logger.warning(
                    "%s platform: %s, attempt %s",
                    self.country.code,
                    type(error).__name__,
                    attempt,
                )
                continue
            if response.status_code not in _RETRY_STATUSES:
                return response
        raise PlatformUnavailable
