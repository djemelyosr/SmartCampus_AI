"""The agent's business tools: a closed list, executed by the backend under the same checks whoever chose them (rule or LLM).

`run()` is the only way to execute a tool:
    1. the tool exists and its arguments are valid (typed, nothing extra);
    2. permission: role of the account, then the configuration of the institution (app/services/agent_config.py);
    3. limits: calls per message, the same call twice in a message, calls per minute, changes of data per hour;
    4. a tool that changes data stops there and asks: it runs only from `confirm()`, on an explicit "yes" to the very next message.
       Everything is checked again at that moment (consent withdrawn, tool switched off, formation closed...);
    5. execution in a savepoint (a failure leaves nothing half-written), then one line in `agent_tool_calls`.
"""

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents import orientation, rag, rag_answer
from app.agents.language import norm, tokens
from app.agents.passages import amount as _amount
from app.agents.replies import METHOD, PERIOD, label, tr
from app.core.config import settings
from app.models.models import AgentToolCall, PreRegistration, Program, Role, User
from app.services import agent_config
from app.services.agent_config import AgentConfig
from app.services.audit import log as audit
from app.services.official_info import official_info
from app.services.session_memory import clip

logger = logging.getLogger("smartcampus.agent")
INFO_KINDS = ("conditions", "frais", "paiement", "debouches", "duree")
KIND_SOURCE = {"conditions": "admissions", "frais": "frais", "paiement": "paiement", "debouches": "catalogue", "duree": "catalogue"}


# --- arguments ------------------------------------------------------------------------------------------------------------
class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchArgs(_Args):
    question: str = Field(min_length=2, max_length=2000)


class SheetArgs(_Args):
    programs: list[int] = Field(min_length=1, max_length=2)
    kinds: list[str] = Field(min_length=1, max_length=3)


class CompareArgs(_Args):
    programs: list[int] = Field(min_length=2, max_length=3)


class NoArgs(_Args):
    pass


class PreRegArgs(_Args):
    program: int


# --- context and result ---------------------------------------------------------------------------------------------------
@dataclass
class Context:
    db: Session
    user: User | None  # None = visitor without an account
    lang: str
    profile: dict
    mem: dict
    today: date
    config: AgentConfig
    conversation_id: int | None = None
    calls: list[dict] = field(default_factory=list)  # calls of this message, exposed in meta["tools"]


@dataclass
class Result:
    status: str  # ok | empty | refused | to_confirm | error
    reply: str = ""
    action: str = ""  # what the conversation records (meta["action"])
    reason: str | None = None
    sources: list[str] = field(default_factory=list)
    programs: list[int] = field(default_factory=list)  # what "this one" means in the next message
    data: dict = field(default_factory=dict)
    pending: dict | None = None
    handoff: bool = False


@dataclass(frozen=True)
class Tool:
    name: str
    args: type[_Args]
    run: Callable[[Context, BaseModel], Result]
    account: bool = False  # needs a candidate account
    confirm: Callable[[Context, BaseModel], Result] | None = None  # changes data: what to check and ask first


def _active(db: Session, ids: list[int]) -> list[Program]:
    return [p for p in (db.get(Program, i) for i in dict.fromkeys(ids)) if p and p.active]


def _off(ctx: Context) -> Result:
    return Result("refused", tr("tool_off", ctx.lang), "tool_refused", reason="disabled", handoff=True)


# --- rechercher_information (RAG) --------------------------------------------------------------------------------------------
def _search(ctx: Context, a: SearchArgs) -> Result:
    allowed = ctx.config.sources_for("rechercher_information")
    found = rag.search(ctx.db, a.question, allowed=allowed, on=ctx.today)
    if not found.answered and not found.programs and ctx.mem.get("last_programs"):  # follow-up on the formation just discussed
        found = rag.search(ctx.db, a.question, allowed=allowed, on=ctx.today, within=ctx.mem["last_programs"])
    data = {"rag": {"answered": found.answered, "reason": found.reason, "coverage": found.coverage, "topics": found.topics,
                    "passages": [{"source": h.passage.title, "score": round(h.score, 2)} for h in found.hits]}}
    if found.reason == "partial":
        shown = rag_answer.relevant(found)[:2]
        return Result("empty", rag_answer.quote(shown, ctx.lang, "rag_partial"), "rag_partial", reason="partial", data=data,
                      sources=list(dict.fromkeys(p.source for p in shown)), programs=[p.id for p in found.programs])
    if not found.answered:
        return Result("empty", tr("no_source", ctx.lang), "no_source_handoff", reason=found.reason, data=data,
                      programs=[p.id for p in found.programs], handoff=True)
    reply, shown, data["rag"]["worded_by"] = rag_answer.write(a.question, found, ctx.lang)
    return Result("ok", reply, "rag_search", sources=list(dict.fromkeys(p.source for p in shown)), data=data,
                  programs=list(dict.fromkeys(p.program_id for p in shown if p.program_id)))


# --- consulter_fiche -------------------------------------------------------------------------------------------------------
def _until(lang: str, d) -> str:
    return tr("valid_until", lang, date=d.strftime("%d/%m/%Y")) if d else ""


def _scope(item) -> str:
    return f" [{item.specialty.name}]" if item.specialty is not None else ""


def shorten(text: str, limit: int) -> str:
    """Cut at a word boundary, and show that it was cut."""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def _condition_line(lang: str, c) -> str:
    desc = shorten(c.description, 600)
    return tr(
        "cond_line", lang, title=c.title + _scope(c),
        optional="" if c.required else tr("cond_optional", lang),
        threshold=tr("cond_threshold", lang, t=f"{c.threshold:g}") if c.threshold is not None else "",
        desc=f" : {desc}" if desc else "",
    ) + _until(lang, c.valid_until)


def _payment_line(lang: str, t) -> str:
    details = tr("pay_installments", lang, n=t.installments) if t.installments > 1 else ""
    if t.down_payment_percent is not None:
        details += tr("pay_down", lang, p=f"{t.down_payment_percent:g}")
    if t.due_date:
        details += tr("pay_due", lang, date=t.due_date.strftime("%d/%m/%Y"))
    if t.description.strip():
        details += f" — {shorten(t.description, 400)}"
    return tr("pay_line", lang, title=t.title + _scope(t), method=label(METHOD, t.method.value, lang), details=details + _until(lang, t.valid_until))


def _section(ctx: Context, kind: str, p: Program) -> tuple[str, bool]:
    """One block of the answer about one formation. Returns (text, found).

    Fees, payment terms and admission conditions come ONLY from official items (published, active, valid on `today`): a
    draft, an archived or an expired tariff is never quoted. When nothing official exists the agent says so instead of
    guessing. (Admission conditions fall back to the formation's own summary text, which the academic heads maintain.)"""
    lang, name, inst = ctx.lang, p.name, p.institution.value
    if kind in ("frais", "paiement", "conditions"):
        info = official_info(ctx.db, p, on=ctx.today)
        if kind == "frais":
            rows = info["fees"]
            if not rows:
                return tr("fees_none", lang, name=name, inst=inst), False
            lines = [tr("fee_line", lang, label=f.label + _scope(f), amount=_amount(f.amount), currency=f.currency,
                        period=label(PERIOD, f.period.value, lang), valid=_until(lang, f.valid_until)) for f in rows]
            # what comes with the amounts (yearly increase...), once: it is part of the price
            notes = dict.fromkeys(re.split(r"(?<=\.)\s", " ".join(f.description.split()))[0] for f in rows if f.description.strip())
            return tr("info_fees", lang, name=name, inst=inst, text="\n" + "\n".join(lines + [f"  {shorten(n, 300)}" for n in notes])), True
        if kind == "paiement":
            rows = info["payment_terms"]
            if not rows:
                return tr("payment_none", lang, name=name, inst=inst), False
            return tr("info_payment", lang, name=name, inst=inst, text="\n" + "\n".join(_payment_line(lang, t) for t in rows)), True
        if info["admission_conditions"]:
            return tr("info_conditions", lang, name=name, inst=inst,
                      text="\n" + "\n".join(_condition_line(lang, c) for c in info["admission_conditions"])), True
    passages = rag.program_passages(p)
    field_ = {"conditions": "admission_requirements", "debouches": "careers", "duree": "duration"}[kind]
    return tr({"conditions": "info_conditions", "debouches": "info_debouches", "duree": "info_duree"}[kind], lang, name=name, inst=inst,
              text=passages[field_]), True


def _sheet(ctx: Context, a: SheetArgs) -> Result:
    progs = [p for p in _active(ctx.db, a.programs) if ctx.config.allows("consulter_fiche", p.institution.value)]
    kinds = [k for k in INFO_KINDS if k in a.kinds]
    readable = {p.id: [k for k in kinds if KIND_SOURCE[k] in ctx.config.sources[p.institution.value]] for p in progs}
    if not any(readable.values()):
        return _off(ctx)
    blocks, complete, found_any = [], {}, False
    for kind in kinds:
        results = [_section(ctx, kind, p) for p in progs if kind in readable[p.id]]
        blocks.append("\n".join(t for t, _ in results) if results else tr("tool_off", ctx.lang))
        complete[kind] = bool(results) and all(ok for _, ok in results)
        found_any = found_any or any(ok for _, ok in results)
    reply = "\n\n".join(blocks)
    if found_any and {"frais", "paiement"} & set(kinds):
        reply += "\n\n" + tr("official_note", ctx.lang)
    official = {"as_of": ctx.today.isoformat(), "kinds": kinds, "complete": complete, "found": found_any}
    out = Result("ok", reply, "rag_" + "_".join(kinds), sources=[rag.source_label(p) for p in progs], programs=[p.id for p in progs],
                 data={"official": official})
    if not found_any:  # the formation is known but nothing official is published on this topic
        out.status, out.action, out.reason, out.handoff = "empty", "no_source_handoff", "not_published", True
        out.reply += "\n" + tr("no_source", ctx.lang)
    return out


# --- comparer_formations, recommander_formations ----------------------------------------------------------------------------------
def _compare(ctx: Context, a: CompareArgs) -> Result:
    progs = [p for p in _active(ctx.db, a.programs) if ctx.config.allows("comparer_formations", p.institution.value)
             and "catalogue" in ctx.config.sources[p.institution.value]]
    if len(progs) < 2:
        return _off(ctx)
    rows = orientation.compare(progs)
    for r in rows:
        if "admissions" not in ctx.config.sources[r["institution"]]:
            r["requirements"] = "—"
    reply = tr("compare_intro", ctx.lang) + "".join(
        tr("compare_line", ctx.lang, name=r["name"], inst=r["institution"], duration=r["duration"], careers=r["careers"],
           requirements=r["requirements"]) for r in rows)
    return Result("ok", reply, "compare", sources=[r["source"] for r in rows], programs=[p.id for p in progs])


def _recommend(ctx: Context, _: NoArgs) -> Result:
    allowed = {i for i in ctx.config.institutions_for("recommander_formations") if "catalogue" in ctx.config.sources[i]}
    if not allowed:
        return _off(ctx)
    top = [r for r in orientation.shortlist(ctx.db, ctx.profile, k=50) if r["institution"] in allowed][:3]
    if not top:
        return Result("empty", reason="no_match")
    for r in top:
        if "admissions" not in ctx.config.sources[r["institution"]]:
            r["requirements"] = None
    reply = tr("short_intro", ctx.lang, n=len(top)) + "".join(
        tr("short_line", ctx.lang, name=r["name"], inst=r["institution"], score=r["score"], matched=", ".join(r["matched"])) for r in top
    ) + tr("short_outro", ctx.lang)
    return Result("ok", reply, "shortlist", sources=[r["source"] for r in top], programs=[r["program_id"] for r in top], data={"shortlist": top})


# --- creer_preinscription (changes data) ------------------------------------------------------------------------------------------
def _prereg_blocked(ctx: Context, a: PreRegArgs) -> Result | None:
    """Why the pre-registration cannot be created now. Used before asking for the confirmation AND before creating."""
    prog = next(iter(_active(ctx.db, [a.program])), None)
    if prog is None:
        return Result("refused", tr("preinsc_which", ctx.lang), "ask_program", reason="program_closed", pending={"intent": "preinscription"})
    if not ctx.config.allows("creer_preinscription", prog.institution.value):
        return _off(ctx)
    src = {"sources": [rag.source_label(prog)], "programs": [prog.id]}
    if ctx.db.scalar(select(PreRegistration.id).where(PreRegistration.user_id == ctx.user.id, PreRegistration.program_id == prog.id).limit(1)):
        return Result("empty", tr("preinsc_exists", ctx.lang, name=prog.name), "preinscription_exists", reason="already_exists", **src)
    if not (ctx.user.profile and ctx.user.profile.consent_given):
        return Result("refused", tr("preinsc_consent", ctx.lang), "need_consent", reason="no_consent",
                      pending={"intent": "preinscription", "program": prog.id}, **src)
    return None


def _ask_prereg(ctx: Context, a: PreRegArgs) -> Result:
    blocked = _prereg_blocked(ctx, a)
    if blocked:
        return blocked
    prog = ctx.db.get(Program, a.program)
    return Result("to_confirm", tr("preinsc_confirm", ctx.lang, name=prog.name, inst=prog.institution.value), "confirm_preinscription",
                  sources=[rag.source_label(prog)], programs=[prog.id])


def _create_prereg(ctx: Context, a: PreRegArgs) -> Result:
    # One creation at a time per account: two "yes" sent together cannot create two files (no effect on SQLite, used by the tests).
    ctx.db.execute(select(User.id).where(User.id == ctx.user.id).with_for_update())
    blocked = _prereg_blocked(ctx, a)
    if blocked:
        return blocked
    prog = ctx.db.get(Program, a.program)
    pre = PreRegistration(user_id=ctx.user.id, program_id=prog.id, summary=f"Créée par l’assistant ({ctx.lang}), confirmée par le candidat.")
    ctx.db.add(pre)
    ctx.db.flush()
    audit(ctx.db, ctx.user, "preinscription_created", f"Pré-inscription reçue (assistant, confirmée) · {prog.name}, {prog.institution.value}",
          institution=prog.institution.value, pre_id=pre.id, target=("preinscription", pre.id), via="agent", conversation=ctx.conversation_id)
    return Result("ok", tr("preinsc_created", ctx.lang, name=prog.name, inst=prog.institution.value), "preinscription_created",
                  sources=[rag.source_label(prog)], programs=[prog.id], data={"preinscription_id": pre.id})


def _handoff(ctx: Context, _: NoArgs) -> Result:
    return Result("ok", tr("handoff", ctx.lang), "human_handoff", handoff=True)


TOOLS: dict[str, Tool] = {t.name: t for t in (
    Tool("rechercher_information", SearchArgs, _search),
    Tool("consulter_fiche", SheetArgs, _sheet),
    Tool("comparer_formations", CompareArgs, _compare),
    Tool("recommander_formations", NoArgs, _recommend),
    Tool("creer_preinscription", PreRegArgs, _create_prereg, account=True, confirm=_ask_prereg),
    Tool("transferer_conseiller", NoArgs, _handoff),
)}
assert set(TOOLS) == set(agent_config.TOOLS) and all(bool(t.confirm) == agent_config.TOOLS[n].writes for n, t in TOOLS.items())


# --- execution ----------------------------------------------------------------------------------------------------------------
def _limit(ctx: Context, tool: Tool, args: dict, confirmed: bool) -> str | None:
    if len(ctx.calls) >= settings.agent_max_calls_per_turn:
        return "too_many_calls"
    if any(c["tool"] == tool.name and c["args"] == args and not (confirmed and c["status"] == "to_confirm") for c in ctx.calls):
        return "repeated_call"
    if ctx.user is None or tool.name == "transferer_conseiller":  # visitors: limited per IP address by the route; a human stays reachable
        return None
    now = datetime.now(timezone.utc)
    mine = select(func.count()).select_from(AgentToolCall).where(AgentToolCall.user_id == ctx.user.id)
    if (ctx.db.scalar(mine.where(AgentToolCall.at > now - timedelta(minutes=1))) or 0) >= settings.agent_max_calls_per_minute:
        return "rate_limited"
    if tool.confirm:
        done = mine.where(AgentToolCall.writes.is_(True), AgentToolCall.status == "ok", AgentToolCall.at > now - timedelta(hours=1))
        if (ctx.db.scalar(done) or 0) >= settings.agent_max_writes_per_hour:
            return "write_limited"
    return None


def _checked(ctx: Context, tool: Tool, parsed: BaseModel, args: dict, confirmed: bool) -> Result:
    if tool.account and (ctx.user is None or ctx.user.role != Role.candidate):
        return Result("refused", tr("tool_role", ctx.lang), "need_account" if ctx.user is None else "tool_refused", reason="role")
    if not ctx.config.institutions_for(tool.name):
        return _off(ctx)
    reached = _limit(ctx, tool, args, confirmed)
    if reached:
        return Result("refused", tr("tool_limit", ctx.lang), "tool_refused", reason=reached)
    if tool.confirm and not confirmed:
        return tool.confirm(ctx, parsed)
    try:
        with ctx.db.begin_nested():
            return tool.run(ctx, parsed)
    except Exception:  # noqa: BLE001 - the conversation goes on; the savepoint undid the partial work
        logger.exception("agent tool %s failed", tool.name)
        return Result("error", tr("tool_error", ctx.lang), "tool_error", reason="exception")


def run(ctx: Context, name: str, args: dict, *, decided_by: str = "rule", _confirmed: bool = False) -> Result:
    start = time.perf_counter()
    tool = TOOLS.get(name)
    if tool is None:
        result, clean = Result("refused", tr("fallback", ctx.lang), "tool_refused", reason="unknown_tool"), {}
    else:
        try:
            parsed = tool.args.model_validate(args)
            clean = parsed.model_dump()
            result = _checked(ctx, tool, parsed, clean, _confirmed)
        except ValidationError:
            result, clean = Result("refused", tr("fallback", ctx.lang), "tool_refused", reason="invalid_args"), {}
    if result.status == "to_confirm":  # the only open question: its answer must be the next message
        result.pending = {"confirm": {"tool": name, "args": clean, "at": time.time()}}
    ms = round((time.perf_counter() - start) * 1000)
    ctx.calls.append({"tool": name[:64], "args": clean, "decided_by": decided_by, "status": result.status, "reason": result.reason, "ms": ms})
    if ctx.user is not None:
        kept = {**clean, "question": clip(clean["question"], 200)} if "question" in clean else clean
        ctx.db.add(AgentToolCall(at=datetime.now(timezone.utc), user_id=ctx.user.id, conversation_id=ctx.conversation_id, tool=name[:64], args=kept,
                                 decided_by=decided_by, status=result.status, reason=result.reason, writes=bool(tool and tool.confirm), duration_ms=ms))
        ctx.db.flush()
    return result


# --- explicit confirmation ------------------------------------------------------------------------------------------------------
_YES = {"oui", "confirme", "confirmer", "confirmation", "accord", "accepte", "ey", "eyh", "aywa", "ayh", "jaccepte", "daccord", "n2akked", "n2aked", "na3am", "نعم", "اي", "ايه", "إي", "نأكد", "موافق"}
_NO = {"non", "annuler", "annule", "pas", "stop", "jamais", "le", "la", "batel", "battel", "mouch", "لا", "بطل", "مش", "موش"}
_FILLER = {"je", "bien", "sur", "merci", "svp", "la", "preinscription"}
_VAGUE = {"ok", "okay", "okey", "behi", "bahi", "باهي", "vas", "y", "vasy", "go"}  # not explicit enough: asked again


def read_answer(text: str) -> str:
    """yes | no | unclear | other. "yes" only for a short, unambiguous agreement: "oui mais combien ça coûte ?" executes nothing."""
    words = tokens(text)  # already lower case, without accents nor apostrophes
    if not words or len(words) > 6 or "?" in text or "؟" in text:
        return "other"
    yes, no, filler = ({norm(w) for w in ws} for ws in (_YES, _NO, _FILLER))
    if any(w in no - {"la", "le"} for w in words) or words in (["la"], ["le"]):  # "la" = no in Tunisian, but also a French article
        return "no"
    if any(w in yes for w in words) and all(w in yes | filler for w in words):
        return "yes"
    return "unclear" if all(w in _VAGUE | filler for w in words) else "other"


def confirm(ctx: Context, pending: dict, text: str) -> Result | None:
    """Answer to a confirmation request. None = the message was about something else: the operation is dropped, nothing is done."""
    answer = read_answer(text)
    if answer == "other":
        return None
    if answer == "unclear":  # everything is checked again and the question is asked once more
        return run(ctx, str(pending.get("tool")), dict(pending.get("args") or {}), decided_by="candidate")
    if answer == "no":
        return Result("ok", tr("confirm_cancelled", ctx.lang), "confirmation_cancelled", reason="declined")
    try:
        fresh = 0 <= time.time() - float(pending["at"]) <= settings.agent_confirm_ttl_minutes * 60
    except (KeyError, TypeError, ValueError):
        fresh = False
    if not fresh:
        return Result("refused", tr("confirm_expired", ctx.lang), "confirmation_expired", reason="expired")
    return run(ctx, str(pending.get("tool")), dict(pending.get("args") or {}), decided_by="candidate", _confirmed=True)
