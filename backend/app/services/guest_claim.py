"""Attach a visitor conversation to the candidate account created or signed in afterwards (US: keep the previous chat).

Nothing is stored for a visitor, so ownership is proven with a signed receipt instead of a database row:
- the first answer opens a session: a random `sid`, its start time `born` and tag_0 = HMAC(secret, sid, born);
- every answer extends the chain: tag_n = HMAC(secret, tag_n-1, question, answer), returned to the browser with `n`;
- to attach, the browser sends back the receipt and the exchanges: the server recomputes the chain. Only the browser that
  received these answers can hold a matching tag (the secret never leaves the server), and any changed, added or removed
  message breaks it. A session can be attached once, within `guest_claim_max_age_minutes`, and only with explicit consent.
"""

import hashlib
import hmac
import secrets
import time

from app.core.config import settings

_SEP = "\x1f"


def _mac(*parts: str) -> str:
    return hmac.new(settings.secret_key.encode(), _SEP.join(("guest-claim", *parts)).encode(), hashlib.sha256).hexdigest()


def start() -> dict:
    sid, born = secrets.token_urlsafe(16), int(time.time())
    return {"sid": sid, "born": born, "n": 0, "tag": _mac("start", sid, str(born))}


def well_formed(claim: object) -> bool:
    return (isinstance(claim, dict) and isinstance(claim.get("sid"), str) and 0 < len(claim["sid"]) <= 64
            and isinstance(claim.get("born"), int) and isinstance(claim.get("n"), int) and claim["n"] >= 0
            and isinstance(claim.get("tag"), str) and len(claim["tag"]) == 64)


def too_old(claim: dict, at: float | None = None) -> bool:
    t = at if at is not None else time.time()
    return claim["born"] + settings.guest_claim_max_age_minutes * 60 <= t or claim["born"] > t + 60


def current(claim: object) -> dict:
    """The receipt to extend: the one sent back by the browser, or a new session when missing, malformed or too old."""
    if well_formed(claim) and not too_old(claim) and claim["n"] < settings.guest_claim_max_messages:
        return {k: claim[k] for k in ("sid", "born", "n", "tag")}
    return start()


def extend(claim: dict, question: str, answer: str) -> dict:
    return {**claim, "n": claim["n"] + 1, "tag": _mac("turn", claim["tag"], question, answer)}


def verify(claim: dict, exchanges: list[tuple[str, str]]) -> bool:
    """True when these exchanges are exactly the ones this server answered in this visitor session, in this order."""
    if not well_formed(claim) or claim["n"] != len(exchanges):
        return False
    tag = _mac("start", claim["sid"], str(claim["born"]))
    for question, answer in exchanges:
        tag = _mac("turn", tag, question, answer)
    return hmac.compare_digest(tag, claim["tag"])
