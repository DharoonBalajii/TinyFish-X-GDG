"""Card-number guard, log redaction and per-user limits."""

from __future__ import annotations

import logging
import re

# A run of 12–19 digits, optionally split by spaces or dashes (hard rule 5).
CARD_RUN = re.compile(r"(?<!\d)(?:\d[ -]?){11,18}\d(?!\d)")
CARD_REPLY = "Please send only the bank name and card type, never card numbers."


def looks_like_card_number(*values) -> bool:
    for v in values:
        if v is None:
            continue
        if isinstance(v, (list, tuple)):
            if looks_like_card_number(*v):
                return True
            continue
        if isinstance(v, dict):
            if looks_like_card_number(*v.values()):
                return True
            continue
        s = str(v)
        for m in CARD_RUN.finditer(s):
            if 12 <= len(re.sub(r"\D", "", m.group(0))) <= 19:
                return True
    return False


class RedactFilter(logging.Filter):
    """Masks card-like digit runs and known secrets in every log line."""

    def __init__(self, secrets: list[str]):
        super().__init__()
        self.secrets = [s for s in secrets if s and len(s) >= 8]

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        msg = CARD_RUN.sub("[redacted-digits]", msg)
        for s in self.secrets:
            msg = msg.replace(s, "[redacted]")
        record.msg, record.args = msg, ()
        return True


def setup_logging(secrets: list[str]) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    f = RedactFilter(secrets)
    for h in logging.getLogger().handlers:
        h.addFilter(f)
    logging.getLogger("httpx").setLevel(logging.WARNING)   # httpx logs full URLs incl. query strings
