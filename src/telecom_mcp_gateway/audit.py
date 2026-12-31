"""An append-only audit log: one JSON object on each line."""

import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Seven or more digits in a row is treated as a phone number. Record IDs are shorter.
_PHONE_NUMBER = re.compile(r"\d{7,}")
_MAX_TEXT = 200


def mask(value: Any) -> Any:
    """Hide phone numbers, wherever they appear in a tool's arguments."""
    if isinstance(value, dict):
        return {mask(str(key)): mask(item) for key, item in value.items()}
    if isinstance(value, list):
        return [mask(item) for item in value]
    if isinstance(value, bool) or value is None:
        return value
    return _PHONE_NUMBER.sub(lambda match: "***" + match.group()[-3:], str(value))[:_MAX_TEXT]


class AuditLog:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._path = path

    def write(self, **fields: Any) -> None:
        """Add one line. Raise OSError if it cannot be stored."""
        line = json.dumps({"time": datetime.now(UTC).isoformat(), **fields}) + "\n"
        # O_APPEND keeps lines whole when several gateway instances share the file.
        descriptor = os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(descriptor, line.encode())
        finally:
            os.close(descriptor)
