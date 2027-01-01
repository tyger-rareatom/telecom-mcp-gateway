"""An append-only audit log: one JSON object on each line."""

import json
import logging
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Seven or more digits in a row is treated as a phone number. Record IDs are shorter.
_PHONE_NUMBER = re.compile(r"\d{7,}")
_MAX_TEXT = 200


def mask_text(text: str) -> str:
    """Hide the middle of each phone number.

    A full number keeps its first three digits, so the log shows when someone tried a number
    with another country's dialling code. A shorter one keeps only its last three.
    """

    def hide(match: re.Match[str]) -> str:
        digits = match.group()
        return (digits[:3] if len(digits) >= 10 else "") + "***" + digits[-3:]

    return _PHONE_NUMBER.sub(hide, text)


def mask(value: Any) -> Any:
    """Hide phone numbers, wherever they appear in a tool's arguments."""
    if isinstance(value, dict):
        return {mask(str(key)): mask(item) for key, item in value.items()}
    if isinstance(value, list):
        return [mask(item) for item in value]
    if isinstance(value, bool) or value is None:
        return value
    return mask_text(str(value))[:_MAX_TEXT]


def mask_server_logs() -> None:
    """Hide phone numbers in every log line of this process, including the libraries' lines.

    Request URLs hold phone numbers, and the HTTP client and web server both log URLs.
    """
    make_record = logging.getLogRecordFactory()

    def hide(value: object) -> object:
        if value is None or isinstance(value, int | float):
            return value
        text = str(value)
        masked = mask_text(text)
        return value if masked == text else masked

    def make_masked_record(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = make_record(*args, **kwargs)
        record.msg = hide(record.msg)
        # Mask each argument in place, because the web server's formatter reads them one by one.
        if isinstance(record.args, tuple):
            record.args = tuple(hide(value) for value in record.args)
        elif record.args:
            record.args = {key: hide(value) for key, value in record.args.items()}
        return record

    logging.setLogRecordFactory(make_masked_record)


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
