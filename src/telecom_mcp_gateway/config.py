"""Gateway settings, read from a TOML file. Secrets come from environment variables."""

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Country:
    code: str
    name: str
    currency: str
    currency_decimals: int
    base_url: str
    api_key: str = field(repr=False)


@dataclass(frozen=True)
class Settings:
    resource_url: str
    issuer: str
    public_key: str
    audit_log_file: Path
    countries: Mapping[str, Country]
    host: str = "127.0.0.1"
    port: int = 8000
    # Host headers to accept when the gateway runs behind a real hostname.
    # Empty means localhost only.
    allowed_hosts: tuple[str, ...] = ()


def load_settings(path: Path) -> Settings:
    raw = tomllib.loads(path.read_text())
    countries = {}
    for code, block in raw["countries"].items():
        api_key = os.environ.get(block["api_key_env"])
        if not api_key:
            raise RuntimeError(f"Set the environment variable {block['api_key_env']}.")
        countries[code] = Country(
            code=code,
            name=block["name"],
            currency=block["currency"],
            currency_decimals=block["currency_decimals"],
            base_url=block["base_url"],
            api_key=api_key,
        )
    return Settings(
        resource_url=raw["resource_url"],
        issuer=raw["issuer"],
        public_key=Path(raw["public_key_file"]).read_text(),
        audit_log_file=Path(raw["audit_log_file"]),
        countries=countries,
        host=raw.get("host", "127.0.0.1"),
        port=raw.get("port", 8000),
        allowed_hosts=tuple(raw.get("allowed_hosts", ())),
    )
