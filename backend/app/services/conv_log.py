"""Readable history of the conversations in a .log file (one line per message), next to the PostgreSQL record.

Why: PostgreSQL (tables conversations / messages) stays the official record; this file lets the team read the history
at a glance (tests, evaluation of the agent, SA-79 interviews) without opening the database.

Line format:
    [2026-12-14 23:40:12] chat conv=3 candidat@example.com | CANDIDAT  : J'hésite entre Prépa et Licence
    [2026-12-14 23:40:13] chat conv=3 candidat@example.com | ASSISTANT : Quelles matières ...   [LLM gemma4:12b | action : ask_subjects]

`channel` names where the exchange happened: "chat" (assistant), "visiteur" (chat without an account, only when
conversation_log_guests is true, with e-mails and phone numbers masked) and "entretien" (interview, SA-79).
Writing the log must never break a conversation: every error is swallowed. Empty conversation_log_path = disabled.
"""

import logging
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from app.core.config import settings
from app.services.slots import TUNIS

_logger = logging.getLogger("smartcampus.conversations")
_logger.propagate = False
_path: str | None = None


def _ready() -> bool:
    """Open (or re-open after a settings change) the file handler; False when the log is disabled or not writable."""
    global _path
    path = settings.conversation_log_path
    if not path:
        return False
    if path != _path:
        for h in list(_logger.handlers):
            _logger.removeHandler(h)
            h.close()
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(message)s"))
        _logger.addHandler(handler)
        _logger.setLevel(logging.INFO)
        _path = path
    return True


def _tag(meta: dict | None) -> str:
    meta = meta or {}
    llm = meta.get("llm") or {}
    used = f"LLM {llm.get('model') or '?'}" if llm.get("used") else "sans LLM"
    return f"   [{used} | action : {meta.get('action') or '?'}]"


def line(role: str, content: str, *, channel: str, who: str, conv_id: int | None = None,
         meta: dict | None = None, at: datetime | None = None) -> str:
    when = (at or datetime.now(TUNIS)).astimezone(TUNIS).strftime("%Y-%m-%d %H:%M:%S")
    speaker = {"user": "CANDIDAT ", "assistant": "ASSISTANT"}.get(role, role.upper()[:9].ljust(9))
    where = f"{channel} conv={conv_id}" if conv_id is not None else channel
    text = " ".join((content or "").split())  # one message = one line
    return f"[{when}] {where} {who} | {speaker} : {text}" + (_tag(meta) if role == "assistant" else "")


def record(role: str, content: str, *, channel: str, who: str, conv_id: int | None = None,
           meta: dict | None = None) -> None:
    """Append one message to the conversation log (never raises)."""
    try:
        if _ready():
            _logger.info(line(role, content, channel=channel, who=who, conv_id=conv_id, meta=meta))
    except Exception:  # noqa: BLE001 - the log is a convenience, never a reason to fail a conversation
        pass
