"""Commands for running everything on one machine. Do not use these in production.

local-stack  starts the simulator and the gateway.
dev-token    prints a short-lived token. It stands in for a company sign-in page.
"""

import argparse
import asyncio
import os
import secrets
import time
from pathlib import Path

import jwt
import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from operator_simulator.app import build_simulator
from telecom_mcp_gateway.audit import mask_server_logs
from telecom_mcp_gateway.auth import READ_SCOPE, WRITE_SCOPE
from telecom_mcp_gateway.config import load_settings
from telecom_mcp_gateway.server import build_app

CONFIG = Path("config/local.toml")
PRIVATE_KEY = Path(".local/dev-private-key.pem")
PUBLIC_KEY = Path(".local/dev-public-key.pem")
ISSUER = "http://127.0.0.1:9100"
AUDIENCE = "http://127.0.0.1:8000/mcp"
COUNTRIES = ("XN", "XE", "XS")
SIMULATOR_PORT = 9000


def new_key_pair() -> tuple[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return private.decode(), public.decode()


def sign_token(
    private_key: str,
    *,
    country: str,
    user: str = "demo-agent",
    scopes: tuple[str, ...] = (READ_SCOPE,),
    issuer: str = ISSUER,
    audience: str = AUDIENCE,
    lifetime_seconds: int = 3600,
) -> str:
    now = int(time.time())
    claims = {
        "iss": issuer,
        "aud": audience,
        "sub": user,
        "client_id": "local-dev",
        "country": country,
        "scope": " ".join(scopes),
        "iat": now,
        "exp": now + lifetime_seconds,
    }
    return jwt.encode(claims, private_key, algorithm="RS256")


def ensure_keys() -> str:
    if not PRIVATE_KEY.exists() or not PUBLIC_KEY.exists():
        private, public = new_key_pair()
        PRIVATE_KEY.parent.mkdir(exist_ok=True)
        PRIVATE_KEY.touch(mode=0o600)
        PRIVATE_KEY.write_text(private)
        PUBLIC_KEY.write_text(public)
    return PRIVATE_KEY.read_text()


def dev_token() -> None:
    parser = argparse.ArgumentParser(description="Print a token that is valid for one hour.")
    parser.add_argument("--country", choices=COUNTRIES, required=True)
    parser.add_argument("--user", default="demo-agent")
    parser.add_argument("--write", action="store_true", help="also allow resend_message")
    args = parser.parse_args()
    scopes = (READ_SCOPE, WRITE_SCOPE) if args.write else (READ_SCOPE,)
    print(sign_token(ensure_keys(), country=args.country, user=args.user, scopes=scopes))


def new_api_keys() -> dict[str, str]:
    """Create a key for each simulated platform, and put it where the settings look for it."""
    api_keys = {code: secrets.token_hex(16) for code in COUNTRIES}
    for code, key in api_keys.items():
        os.environ[f"OPERATOR_API_KEY_{code}"] = key
    return api_keys


def local_stack() -> None:
    mask_server_logs()
    ensure_keys()
    api_keys = new_api_keys()
    settings = load_settings(CONFIG)

    async def serve_both() -> None:
        simulator = uvicorn.Config(build_simulator(api_keys), port=SIMULATOR_PORT)
        gateway = uvicorn.Config(build_app(settings), host=settings.host, port=settings.port)
        await asyncio.gather(uvicorn.Server(simulator).serve(), uvicorn.Server(gateway).serve())

    asyncio.run(serve_both())
