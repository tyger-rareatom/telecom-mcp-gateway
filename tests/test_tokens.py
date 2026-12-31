"""Who gets in. Each bad token has exactly one thing wrong with it."""

from typing import Any

import httpx2
import jwt
import pytest

from telecom_mcp_gateway.local import new_key_pair, sign_token
from tests.conftest import PRIVATE_KEY, PUBLIC_KEY, Stack

LIST_TOOLS = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/list",
}
OTHER_PRIVATE_KEY, _ = new_key_pair()


def status_for(stack: Stack, token: str | None) -> httpx2.Response:
    headers = {"Accept": "application/json, text/event-stream"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return httpx2.post(stack.urls[0], json=LIST_TOOLS, headers=headers)


def test_a_valid_token_is_accepted(stack: Stack) -> None:
    assert status_for(stack, sign_token(PRIVATE_KEY, country="XN")).status_code == 200


def test_bad_tokens_get_401(stack: Stack) -> None:
    def token(key: str = PRIVATE_KEY, **changes: Any) -> str:
        return sign_token(key, **{"country": "XN", **changes})

    claims = jwt.decode(token(), options={"verify_signature": False})
    bad_tokens = {
        "no token": None,
        "not a JWT": "hello",
        "issued for a different server": token(audience="http://other.example/mcp"),
        "wrong issuer": token(issuer="http://evil.example"),
        "expired": token(lifetime_seconds=-10),
        "signed by another key": token(OTHER_PRIVATE_KEY),
        "unknown country": token(country="ZZ"),
        "unsigned": jwt.encode(claims, "", algorithm="none"),
        "public key used as a shared secret": _hs256(claims, PUBLIC_KEY),
        "no expiry": jwt.encode(
            {k: v for k, v in claims.items() if k != "exp"}, PRIVATE_KEY, algorithm="RS256"
        ),
        "no country": jwt.encode(
            {k: v for k, v in claims.items() if k != "country"}, PRIVATE_KEY, algorithm="RS256"
        ),
    }
    results = {name: status_for(stack, bad).status_code for name, bad in bad_tokens.items()}
    assert results == dict.fromkeys(bad_tokens, 401)


def _hs256(claims: dict[str, Any], secret: str) -> str:
    """PyJWT refuses to sign with a PEM key, so build this attack by hand."""
    import base64
    import hashlib
    import hmac
    import json

    def encode(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    body = f"{encode(json.dumps({'alg': 'HS256', 'typ': 'JWT'}).encode())}.{encode(json.dumps(claims).encode())}"
    return f"{body}.{encode(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest())}"


def test_a_token_without_the_read_scope_gets_403(stack: Stack) -> None:
    token = sign_token(PRIVATE_KEY, country="XN", scopes=("something:else",))
    assert status_for(stack, token).status_code == 403


def test_a_rejected_client_is_told_where_to_sign_in(stack: Stack) -> None:
    header = status_for(stack, None).headers["WWW-Authenticate"]
    assert "resource_metadata=" in header


@pytest.mark.parametrize("host", ["evil.example", "gateway.example.com"])
def test_an_unknown_host_header_is_refused(stack: Stack, host: str) -> None:
    token = sign_token(PRIVATE_KEY, country="XN")
    response = httpx2.post(
        stack.urls[0],
        json=LIST_TOOLS,
        headers={"Authorization": f"Bearer {token}", "Host": host},
    )
    assert response.status_code == 421
