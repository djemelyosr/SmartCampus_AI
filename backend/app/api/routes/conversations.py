import json
import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import profile as prof
from app.api.deps import current_user, require_roles
from app.db.session import get_db
from app.core.config import settings
from app.models.models import Conversation, GuestClaim, Message, PreRegistration, Role, User
from app.schemas.schemas import ConversationOut, MessageIn, MessageOut
from app.services import conv_log, guest_claim, session_memory
from app.services.audit import log
from app.services.orchestrator import run_agent, run_guest

router = APIRouter(prefix="/conversations", tags=["conversations"])


def _own(db: Session, conv_id: int, user: User) -> Conversation:
    conv = db.get(Conversation, conv_id)
    if not conv or conv.user_id != user.id:
        raise HTTPException(404, "Conversation not found")
    return conv


# --- Chat without an account ---------------------------------------------------------------------------------------------
# Same agent, nothing stored: the profile slots, the bounded working memory and the language go back to the browser with every
# answer and come back with the next question. Declared before "/{conv_id}/..." so that "guest" is never read as an id.
_guest_hits: dict[str, deque[float]] = defaultdict(deque)


class GuestMessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=2000)
    modality: str = "text"
    state: dict | None = None  # what the previous answer returned (untrusted: bounded and validated by the agent)


class GuestMessageOut(BaseModel):
    content: str
    meta: dict
    state: dict


def _client(request: Request) -> str:
    return request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (request.client.host if request.client else "?")


def _guest_allowed(client: str) -> bool:
    now = time.monotonic()
    hits = _guest_hits[client]
    while hits and now - hits[0] > 60:
        hits.popleft()
    if len(hits) >= settings.guest_messages_per_minute:
        return False
    hits.append(now)
    return True


@router.post("/guest/messages", response_model=GuestMessageOut)
def guest_message(body: GuestMessageIn, request: Request, db: Session = Depends(get_db)):
    if not _guest_allowed(_client(request)):
        raise HTTPException(429, "Too many messages: wait a moment or sign in")
    if body.state is not None and len(json.dumps(body.state, ensure_ascii=False).encode()) > settings.guest_max_state_bytes:
        raise HTTPException(413, "Conversation state too large")
    given = dict(body.state or {})
    claim = guest_claim.current(given.pop("claim", None))  # signed receipt of this visitor session (see guest_claim.py)
    try:
        reply, state = run_guest(db, body.content, given)
    except HTTPException:
        raise
    except Exception:  # a tampered state must not become a server error: start again from an empty one
        reply, state = run_guest(db, body.content, None)
        claim = guest_claim.start()
    state["claim"] = guest_claim.extend(claim, body.content, reply["content"])
    if (reply.get("meta") or {}).get("handoff"):
        log(db, None, "handoff", "Relais vers un conseiller demandé par un visiteur (sans compte)", category="agent")
        db.commit()
    if settings.conversation_log_guests:  # masked: a visitor's e-mail or phone number never reaches the file
        conv_log.record("user", session_memory.redact(body.content), channel="visiteur", who="(sans compte)")
        conv_log.record("assistant", session_memory.redact(reply["content"]), channel="visiteur", who="(sans compte)",
                        meta=reply.get("meta"))
    return {"content": reply["content"], "meta": reply.get("meta", {}), "state": state}


# --- Keep the visitor conversation after signing up / signing in -------------------------------------------------------------
class GuestExchange(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    answer: str = Field(max_length=20000)


class GuestClaimIn(BaseModel):
    consent: bool = False  # the candidate explicitly agreed to attach this conversation to their profile
    claim: dict  # signed receipt returned with the last visitor answer (state["claim"])
    exchanges: list[GuestExchange] = Field(default_factory=list, max_length=200)
    state: dict | None = None  # last visitor state: profile slots and working memory carried over when still valid


class GuestClaimOut(BaseModel):
    conversation_id: int
    messages: int
    memory_kept: bool


def _clean_profile(raw: dict) -> dict:
    out = prof.empty()
    scalar = (str, int, float)
    for key, default in out.items():
        value = raw.get(key)
        if isinstance(default, list) and isinstance(value, list):
            out[key] = [v for v in value if isinstance(v, scalar)][:20]
        elif default is None and (value is None or (isinstance(value, scalar) and not isinstance(value, bool))):
            out[key] = value[:80] if isinstance(value, str) else value
    return out


@router.post("/claim", response_model=GuestClaimOut, status_code=201)
def claim_guest(body: GuestClaimIn, user: User = Depends(require_roles(Role.candidate)), db: Session = Depends(get_db)):
    """Attach the visitor conversation of this browser to the signed-in candidate, with explicit consent."""
    if body.consent is not True:
        raise HTTPException(400, "Explicit consent is required to attach the conversation")
    if body.state is not None and len(json.dumps(body.state, ensure_ascii=False).encode()) > settings.guest_max_state_bytes:
        raise HTTPException(413, "Conversation state too large")
    exchanges = [(e.question, e.answer) for e in body.exchanges]
    if not exchanges:
        raise HTTPException(400, "Nothing to attach")
    if not guest_claim.verify(body.claim, exchanges):  # proof that this session is the one this browser had
        raise HTTPException(403, "This conversation could not be verified as yours")
    if guest_claim.too_old(body.claim):
        raise HTTPException(410, "This visitor conversation is too old to be attached")
    sid = body.claim["sid"]
    if db.get(GuestClaim, sid):
        raise HTTPException(409, "This conversation was already attached to an account")

    state = dict(body.state or {})
    memory = state.get("memory") if isinstance(state.get("memory"), dict) else {}
    lang = state.get("language") if state.get("language") in ("fr", "tn", "arabizi") else None
    keep = bool(memory) and not session_memory.guest_expired(memory)
    clean: dict = {}
    if keep:  # the browser's copy is untrusted: only known keys with the expected types are carried over
        try:
            clean = session_memory.bound({k: memory[k] for k in session_memory.empty() if k in memory})
            clean["pending"] = None  # never an open confirmation coming from the browser (see agent_tools.confirm)
            json.dumps(clean)
        except Exception:
            keep = False
    conv = Conversation(user_id=user.id, language=lang, state={})
    if keep and isinstance(state.get("profile"), dict):
        conv.state = {"profile": _clean_profile(state["profile"])}
    db.add(conv)
    db.flush()
    for question, answer in exchanges:
        db.add(Message(conversation_id=conv.id, role="user", content=question, meta={"from_guest": True}))
        db.add(Message(conversation_id=conv.id, role="assistant", content=answer, meta={"from_guest": True}))
    if keep:
        row, _, _ = session_memory.load(db, conv)
        session_memory.save(row, clean)
    db.add(GuestClaim(sid=sid, user_id=user.id, conversation_id=conv.id, created_at=session_memory.now()))
    db.commit()
    for question, answer in exchanges:  # the visitor exchanges now belong to this account: same history file
        conv_log.record("user", question, channel="chat", who=user.email, conv_id=conv.id)
        conv_log.record("assistant", answer, channel="chat", who=user.email, conv_id=conv.id, meta={"from_guest": True})
    return {"conversation_id": conv.id, "messages": 2 * len(exchanges), "memory_kept": keep}


@router.post("", response_model=ConversationOut, status_code=201)
def start(user: User = Depends(current_user), db: Session = Depends(get_db)):
    conv = Conversation(user_id=user.id)
    db.add(conv)
    db.commit()
    return conv


@router.get("", response_model=list[ConversationOut])
def mine(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return db.scalars(select(Conversation).where(Conversation.user_id == user.id)).all()


@router.get("/{conv_id}", response_model=ConversationOut)
def get(conv_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _own(db, conv_id, user)


@router.get("/{conv_id}/memory")
def memory(conv_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """What the agent temporarily remembers of this conversation (redacted, bounded, expiring)."""
    _own(db, conv_id, user)
    row = session_memory.peek(db, conv_id)
    if row is None:
        return {"active": False, "turns": [], "context": None, "expires_at": None, "expires_in_seconds": 0}
    return session_memory.describe(row)


@router.delete("/{conv_id}/memory", status_code=204)
def forget(conv_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The candidate asks the agent to forget the working memory (messages and profile history are untouched)."""
    _own(db, conv_id, user)
    session_memory.forget(db, conv_id)
    db.commit()


@router.post("/{conv_id}/messages", response_model=MessageOut)
def send(conv_id: int, body: MessageIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    conv = _own(db, conv_id, user)
    db.add(Message(conversation_id=conv.id, role="user", content=body.content, modality=body.modality))
    db.flush()
    reply = run_agent(db, conv, user, body.content)
    msg = Message(conversation_id=conv.id, role="assistant", content=reply["content"], meta=reply.get("meta", {}))
    db.add(msg)
    if (reply.get("meta") or {}).get("handoff"):
        pre = db.scalars(select(PreRegistration).where(PreRegistration.user_id == user.id).order_by(PreRegistration.id.desc())).first()
        log(db, user, "handoff", f"Relais vers un conseiller · {user.full_name or user.email}", category="agent",
            pre_id=pre.id if pre else None, target=("conversation", conv.id))
    db.commit()
    conv_log.record("user", body.content, channel="chat", who=user.email, conv_id=conv.id)
    conv_log.record("assistant", msg.content, channel="chat", who=user.email, conv_id=conv.id, meta=msg.meta)
    return msg
