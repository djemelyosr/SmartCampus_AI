"""Readable history of the interview evaluations (SA-80) in a .log file, one line per event, next to PostgreSQL.

Same idea as conv_log (conversations): the table interview_evaluations stays the official record; this file lets the team
follow every evaluation at a glance (Notepad), without a database command. Empty evaluation_log_path = disabled.

    [2026-12-16 14:10:05] evaluation itw=2 candidat.trois@example.com | IA gemma4:12b | Motivation 3/4 (Bien) · ... | score IA 75/100 | citations inventées 0/4 | fidélité du rapport 3/3
    [2026-12-16 14:20:41] evaluation itw=2 candidat.trois@example.com | VALIDATION entretien@smartcampus.tn | Motivation 3→3 · ... | score final 75/100 | accord exact 4/4
    [2026-12-16 14:30:00] evaluation itw=3 candidat.deux@example.com | EN ATTENTE : llm_unavailable
Writing the log never breaks an evaluation: every error is swallowed.
"""

import logging
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from app.core.config import settings
from app.services.slots import TUNIS

_logger = logging.getLogger("smartcampus.evaluations")
_logger.propagate = False
_path: str | None = None


def _ready() -> bool:
    global _path
    path = settings.evaluation_log_path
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


def _head(ev, cand) -> str:
    when = datetime.now(TUNIS).strftime("%Y-%m-%d %H:%M:%S")
    return f"[{when}] evaluation itw={ev.interview_id} {cand.email if cand else '?'}"


def _lvl(level) -> str:
    return f"{level}/4" if level else "non évaluable"


def done(ev, cand) -> str:
    m = ev.metrics or {}
    crits = " · ".join(f"{c['name']} {_lvl(c['llm_level'])} ({c['llm_label']})" for c in ev.criteria or [])
    score = f"{ev.score_llm}/100" if ev.score_llm is not None else "?"
    faith = f"{m.get('report_supported', 0)}/{m.get('report_claims', 0)}" if m.get("report_claims") else "rapport écrit par la règle"
    return (f"{_head(ev, cand)} | IA {ev.llm or '?'} | {crits} | score IA {score} | "
            f"citations inventées {m.get('invented_quotes', 0)}/{m.get('quotes', 0)} | fidélité du rapport {faith}")


def validated(ev, cand, by) -> str:
    m = ev.metrics or {}
    crits = " · ".join(f"{c['name']} {c['llm_level'] or '-'}→{c['human_level'] or '-'}" for c in ev.criteria or [])
    score = f"{ev.score_final}/100" if ev.score_final is not None else "?"
    n = m.get("agreement_compared") or 0
    exact = round((m.get("agreement_exact") or 0) * n)
    return f"{_head(ev, cand)} | VALIDATION {by.email} | {crits} | score final {score} | accord exact {exact}/{n}"


def pending(ev, cand, why: str) -> str:
    return f"{_head(ev, cand)} | EN ATTENTE : {why}"


def record(text: str) -> None:
    try:
        if _ready():
            _logger.info(text)
    except Exception:  # noqa: BLE001 - the log is a convenience, never a reason to fail an evaluation
        pass
