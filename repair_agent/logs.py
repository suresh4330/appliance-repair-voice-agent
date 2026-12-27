"""Structured logs: one JSON object per line, with the call ID. In logs/agent.jsonl, or stdout in a container."""

import json
import logging
import os
import re
import sys
from datetime import datetime

from repair_agent import config

# Dates and slots are found first and kept. Then any ten or more digits, in any grouping, are masked.
_DATE_OR_SLOT = r"\d{4}-\d\d-\d\d(?!\d)|(?<!\d)(?:09-11|11-13|14-16|16-18)(?!\d)"
_PHONE = r"(?<!\w)\+?\d(?:[\s().-]{0,2}\d){9,}(?!\w)"
_PATTERN = re.compile(f"(?P<keep>{_DATE_OR_SLOT})|{_PHONE}")


def mask_phones(text: str) -> str:
    return _PATTERN.sub(lambda match: match["keep"] or "******" + match.group()[-2:], text)


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.now(config.TIMEZONE).isoformat(timespec="seconds"),
            "level": record.levelname,
            "event": record.getMessage(),
            **getattr(record, "fields", {}),
        }
        return mask_phones(json.dumps(entry, ensure_ascii=False, default=str))


_logger = logging.getLogger("repair_agent")


def setup_logging() -> None:
    if os.getenv("LOG_TO_STDOUT"):
        handler = logging.StreamHandler(sys.stdout)
    else:
        folder = config.ROOT / "logs"
        folder.mkdir(exist_ok=True)
        handler = logging.FileHandler(folder / "agent.jsonl", encoding="utf-8")
    handler.setFormatter(_JsonFormatter())
    _logger.handlers = [handler]
    _logger.setLevel(logging.INFO)
    _logger.propagate = False


def log(event: str, *, call_id: str | None = None, level: int = logging.INFO, **fields) -> None:
    _logger.log(level, event, extra={"fields": {"call_id": call_id, **fields}})
