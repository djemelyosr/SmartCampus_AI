"""Interview agent (SA-79): a bounded ReAct agent with tool calling and guardrails.

At every turn (the start, then after every answer of the candidate):
    1. observe  : the formation, the QCM results, the questions already asked with their answers, the questions of the
                  bank still available at the expected level, the follow-ups left;
    2. think    : the LLM (Gemma) writes a short reason and chooses ONE tool, as JSON;
    3. guardrail: the code checks the choice (question of the bank, right level, not asked yet, limits, wording);
    4. act      : poser_question(id) | relancer(texte) | terminer()  -> then the candidate answers: next turn.
If the LLM is off, slow (llm_followup_timeout_seconds) or its choice is refused, a rule decides instead
(ready-made follow-up for a very short answer, otherwise the next question of the expected level): the interview never stops.

The main questions ALWAYS come from the bank validated by the team (SA-78); the agent only writes follow-ups.
Levels: 2 easy, 3 medium, 1 hard (scaled to the number of questions). Follow-ups: 1 per question, 2 per interview.
The reference answers never reach the candidate, and no score is given here (the evaluation is SA-80).
The 3 actions of the agent are LangChain tools (@tool): LangChain writes their description for the LLM
(render_text_description); the LLM only CHOOSES one of them (JSON), the backend checks it and runs it (tool.invoke).
The other functions (start_interview, get_progress, save_answer...) can also be called by the chat agent (SA-76).
"""

import json
import random
import re
from contextvars import ContextVar
from datetime import datetime, timezone

from langchain_core.tools import render_text_description, tool

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import llm
from app.core.config import settings
from app.models.models import AiInterview, AiInterviewAnswer, PreRegistration, PreRegStatus, Program, Qcm, User
from app.services import conv_log
from app.services import qcm as qcm_service
from app.services.audit import log

PLAN = {"facile": 2, "moyen": 3, "difficile": 1}
ORDER = {"facile": 0, "moyen": 1, "difficile": 2}
FALLBACK = {  # ready-made follow-ups (rule used when the LLM is off, slow or refused)
    "motivation": "Pouvez-vous préciser ce qui vous attire concrètement, avec un exemple ?",
    "connaissances": "Pouvez-vous développer votre réponse avec un exemple précis ?",
    "projet": "Pouvez-vous préciser le métier ou le domaine visé, et comment vous comptez y arriver ?",
    "communication": "Pouvez-vous en dire un peu plus, avec un exemple concret ?",
    "mise_en_situation": "Pouvez-vous décrire plus précisément ce que vous feriez, étape par étape ?",
}
FORBIDDEN = re.compile(r"\b(admis|admise|admission|refus|refusé|refusée|note|/20|score|accepté|acceptée)\b", re.I)
AGENT = (
    "Tu es l'agent d'entretien d'orientation de l'IIT et de l'ISB (Sfax). Tu mènes un entretien écrit avec un candidat. "
    "À chaque tour, tu choisis UN outil parmi ceux autorisés :\n{tools}\n"
    "Règles : pour poser_question, choisis uniquement un id de la liste « Questions disponibles », la question la plus utile "
    "pour connaître ce candidat (ses réponses, ses résultats au QCM) ; relancer seulement si la dernière réponse est vague, "
    "hors sujet ou incomplète par rapport aux éléments attendus : une seule question courte et bienveillante, en français, "
    "qui ne donne jamais la réponse attendue, ne juge pas et ne parle ni de note ni d'admission ; terminer seulement quand "
    "toutes les questions prévues ont été posées.\n"
    "Réponds UNIQUEMENT avec un objet JSON, sans texte autour, de l'une de ces formes :\n"
    '{{"raison": "...", "tool": "poser_question", "id": 12}}\n'
    '{{"raison": "...", "tool": "relancer", "texte": "..."}}\n'
    '{{"raison": "...", "tool": "terminer"}}\n'
    "La raison tient en une phrase : elle sera lue par le conseiller."
)


class InterviewError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


# --- small helpers --------------------------------------------------------------------------------------------------------
def _words(text: str) -> int:
    return len(re.findall(r"\w+", text or ""))


def levels(count: int) -> list[str]:
    """Expected level of each main question: 2 easy, 3 medium, 1 hard for 6 (scaled otherwise)."""
    plan = dict(PLAN) if count == 6 else {d: round(n * count / 6) for d, n in PLAN.items()}
    out = [d for d in ORDER for _ in range(plan[d])]
    return (out + ["moyen"] * count)[:count]


def _snapshot(q: dict) -> dict:
    return {"question_id": q["id"], "category": q["category"], "difficulty": q["difficulty"], "text": q["text"],
            "reference_answer": q["reference_answer"], "max_points": q["max_points"], "source": q.get("source", "equipe")}


def candidates(itw: AiInterview) -> list[dict]:
    """Questions of the pool the agent may ask now: not asked yet, at the expected level (any level if none is left)."""
    asked = {q["question_id"] for q in itw.questions or []}
    left = [q for q in itw.pool or [] if q["question_id"] not in asked]
    want = levels(itw.planned or 0)[len(itw.questions or [])] if len(itw.questions or []) < (itw.planned or 0) else None
    same = [q for q in left if q["difficulty"] == want]
    return same or sorted(left, key=lambda q: abs(ORDER.get(q["difficulty"], 1) - ORDER.get(want or "moyen", 1)))


def rule_pick(itw: AiInterview) -> dict | None:
    """Fallback choice of the next question: one of the candidates, varying the themes (same draw when resuming)."""
    cands = candidates(itw)
    if not cands:
        return None
    seen = {q["category"] for q in itw.questions or []}
    rng = random.Random(f"{itw.pre_registration_id}-{len(itw.questions or [])}")
    fresh = [q for q in cands if q["category"] not in seen] or cands
    return rng.choice(fresh)


# --- the agent's tools (LangChain) -------------------------------------------------------------------------------------
_CTX: ContextVar[dict] = ContextVar("ai_interview_ctx")  # interview being run: set by run_tool, read by the tools


@tool
def poser_question(id: int) -> str:
    """Pose au candidat la question de la banque qui porte cet id (choisie parmi les « Questions disponibles »)."""
    ctx = _CTX.get()
    return _ask(ctx["itw"], {**ctx["action"], "id": id}, ctx["user"])


@tool
def relancer(texte: str) -> str:
    """Pose une relance courte pour faire préciser la dernière réponse du candidat (vague, hors sujet ou incomplète)."""
    ctx = _CTX.get()
    itw, user = ctx["itw"], ctx["user"]
    itw.followup = " ".join(texte.split())
    itw.followups_used += 1
    conv_log.record("assistant", itw.followup, channel="entretien", who=user.email, conv_id=itw.id,
                    meta={"action": f"relance_{itw.current + 1}", "llm": {"used": ctx["action"]["decided_by"] == "llm",
                                                                          "model": ctx["action"].get("llm")}})
    return itw.followup


@tool
def terminer() -> str:
    """Termine l'entretien quand toutes les questions prévues ont été posées."""
    ctx = _CTX.get()
    itw, user, db = ctx["itw"], ctx["user"], ctx["db"]
    itw.followup, itw.status, itw.completed_at = None, "completed", datetime.now(timezone.utc)
    itw.current = len(itw.questions)
    prog = db.get(Program, itw.program_id)
    log(db, user, "ai_interview_completed", f"Entretien IA terminé · {prog.name if prog else ''}", category="agent",
        institution=prog.institution.value if prog else None, pre_id=itw.pre_registration_id, target=("ai_interview", itw.id))
    return "Entretien terminé"


TOOLS = {t.name: t for t in (poser_question, relancer, terminer)}


def run_tool(db: Session, itw: AiInterview, user: User, action: dict) -> str:
    """Execute the tool chosen (by the LLM or the rule) once the guardrails accepted it."""
    args = {"id": int(action["id"])} if action["tool"] == "poser_question" else \
        {"texte": str(action["texte"])} if action["tool"] == "relancer" else {}
    token = _CTX.set({"db": db, "itw": itw, "user": user, "action": action})
    try:
        return TOOLS[action["tool"]].invoke(args)
    finally:
        _CTX.reset(token)


# --- tools -----------------------------------------------------------------------------------------------------------------
def get_question_bank(db: Session, prog: Program) -> list[dict]:
    """Active questions of the formation + common ones, from the bank validated by the team (SA-78)."""
    from app.api.routes.interview_bank import bank_for  # the bank is defined there (single source of truth)
    return bank_for(db, prog)["questions"]


def _target(db: Session, user: User) -> tuple[PreRegistration | None, Program | None, str | None]:
    """Pre-registration the interview is about, or why the candidate cannot start it yet."""
    pre = db.scalars(select(PreRegistration).where(PreRegistration.user_id == user.id).order_by(PreRegistration.id.desc())).first()
    if pre is None or pre.status in (PreRegStatus.draft,):
        return None, None, "Envoyez d'abord votre pré-inscription, puis terminez votre QCM."
    qcm = db.scalars(select(Qcm).where(Qcm.pre_registration_id == pre.id)).first()
    if qcm is None or qcm.finished_at is None:
        return pre, None, "Terminez d'abord votre QCM : l'entretien IA vient juste après."
    if pre.status == PreRegStatus.abandoned:
        return pre, None, "Ce dossier a été abandonné."
    return pre, db.get(Program, pre.program_id), None


def get_progress(db: Session, user: User) -> dict:
    """Where the candidate is: not eligible yet, not started, in progress (current question) or completed."""
    pre, prog, why = _target(db, user)
    itw = db.scalars(select(AiInterview).where(AiInterview.pre_registration_id == pre.id)).first() if pre else None
    if itw:
        return {"eligible": True, "reason": None, "interview": view(db, itw)}
    return {"eligible": why is None, "reason": why, "interview": None,
            "program": {"id": prog.id, "name": prog.name, "institution": prog.institution.value} if prog else None,
            "questions": settings.interview_questions}


def _qcm_lines(db: Session, pre_id: int) -> str:
    """QCM results by section, for the observation (empty when unavailable)."""
    try:
        q = db.scalars(select(Qcm).where(Qcm.pre_registration_id == pre_id)).first()
        if not q or not q.questions:
            return "non disponibles"
        res = qcm_service.score({int(k): v for k, v in (q.answers or {}).items()}, q.questions)
        return f"{res['good']}/{res['total']} ; " + " ; ".join(f"{s['section']} {s['good']}/{s['total']}" for s in res["by_section"])
    except Exception:  # noqa: BLE001 - the QCM only helps the choice, it is never required
        return "non disponibles"


def observe(db: Session, itw: AiInterview, prog: Program | None, answers: list[AiInterviewAnswer], allowed: list[str]) -> list[dict]:
    """Messages given to the LLM: everything the agent needs to choose, nothing it must not see."""
    lines = []
    for a in answers:
        q = itw.questions[a.position]
        tag = "Relance" if a.kind == "relance" else f"Question {a.position + 1} ({q['difficulty']}, {q['category']})"
        lines.append(f"{tag} : {a.question_text}\nRéponse : {a.answer}")
    last = ""
    if answers:
        q = itw.questions[answers[-1].position]
        last = f"\nÉléments attendus pour la question en cours : {q['reference_answer']}"
    cands = candidates(itw) if "poser_question" in allowed else []
    avail = "\n".join(f"- id {q['question_id']} | {q['difficulty']} | {q['category']} | {q['text']}" for q in cands) or "(aucune)"
    asked, planned = len(itw.questions or []), itw.planned or 0
    state = (f"Formation : {prog.name if prog else '?'} ({prog.institution.value if prog else '?'})\n"
             f"Résultats du QCM : {_qcm_lines(db, itw.pre_registration_id)}\n"
             f"Questions posées : {asked} sur {planned} ; relances restantes : {settings.interview_max_followups - itw.followups_used}\n\n"
             f"Échanges :\n{chr(10).join(lines) or '(début de l’entretien)'}{last}\n\n"
             f"Actions autorisées maintenant : {', '.join(allowed)}\n"
             f"Questions disponibles :\n{avail}")
    system = AGENT.format(tools=render_text_description([TOOLS[n] for n in allowed]))  # LangChain describes the tools
    return [{"role": "system", "content": system}, {"role": "user", "content": state}]


def think(messages: list[dict]) -> tuple[dict | None, str | None]:
    """One call to the LLM; returns the parsed JSON action, or why there is none."""
    if not settings.llm_enabled:
        return None, "llm_disabled"
    try:
        raw = llm._post(messages, max_tokens=settings.llm_agent_max_tokens, temperature=0.2,
                        timeout=settings.llm_followup_timeout_seconds)
    except Exception as exc:  # timeout, tunnel down: the rule decides
        llm.log.warning("Interview agent: LLM unavailable (%s)", exc)
        return None, "llm_unavailable"
    raw = re.sub(r"<think>.*?</think>|```(?:json)?", "", raw or "", flags=re.S)
    start, end = raw.find("{"), raw.rfind("}")
    try:
        data = json.loads(raw[start:end + 1]) if start != -1 and end > start else None
    except ValueError:
        data = None
    return (data, None) if isinstance(data, dict) else (None, "llm_unreadable")


def guard(itw: AiInterview, action: dict, allowed: list[str]) -> str | None:
    """Guardrails: None when the action can be executed, otherwise the reason it is refused."""
    tool = action.get("tool")
    if tool not in allowed:
        return f"action non autorisée : {tool}"
    if tool == "poser_question":
        ids = {q["question_id"] for q in candidates(itw)}
        try:
            qid = int(action.get("id"))
        except (TypeError, ValueError):
            return "id manquant"
        if qid not in ids:
            return f"question {qid} hors des questions disponibles"
    if tool == "relancer":
        text = " ".join(str(action.get("texte", "")).split())
        if not 5 <= len(text) <= 300:
            return "relance vide ou trop longue"
        if FORBIDDEN.search(text):
            return "relance qui parle de note ou d'admission"
    return None


def _allowed(itw: AiInterview, last_kind: str | None) -> list[str]:
    asked, planned = len(itw.questions or []), itw.planned or 0
    out = []
    if last_kind == "question" and itw.followups_used < settings.interview_max_followups:
        out.append("relancer")
    if asked < planned and candidates(itw):
        out.append("poser_question")
    else:
        out.append("terminer")
    return out


def decide(db: Session, itw: AiInterview, prog: Program | None, answers: list[AiInterviewAnswer], last_text: str | None) -> dict:
    """The agent's turn: observe -> think (LLM) -> guardrails -> action; the rule decides when the LLM cannot."""
    last_kind = answers[-1].kind if answers else None
    allowed = _allowed(itw, last_kind)
    action, why = think(observe(db, itw, prog, answers, allowed))
    if action is not None:
        refused = guard(itw, action, allowed)
        if refused is None:
            return {**action, "decided_by": "llm", "llm": settings.llm_model, "raison": str(action.get("raison", ""))[:300]}
        why = f"refusé par les garde-fous : {refused}"
    # rule (fallback)
    if "relancer" in allowed and last_text is not None and _words(last_text) < settings.interview_min_words:
        q = itw.questions[answers[-1].position]
        return {"tool": "relancer", "texte": FALLBACK.get(q["category"], FALLBACK["connaissances"]), "decided_by": "rule",
                "raison": "Réponse très courte : relance prête.", "fallback": why}
    if "poser_question" in allowed:
        q = rule_pick(itw)
        return {"tool": "poser_question", "id": q["question_id"], "decided_by": "rule",
                "raison": "Question choisie par la règle de secours.", "fallback": why}
    return {"tool": "terminer", "decided_by": "rule", "raison": "Toutes les questions prévues ont été posées.", "fallback": why}


def _ask(itw: AiInterview, action: dict, user: User) -> str:
    """Execute poser_question: copy the chosen question of the pool into the interview."""
    q = next(x for x in itw.pool if x["question_id"] == int(action["id"]))
    q = {**q, "chosen_by": action["decided_by"], "reason": action.get("raison", "")}
    itw.questions = [*(itw.questions or []), q]  # reassign: JSON columns are not tracked in place
    itw.current, itw.followup = len(itw.questions) - 1, None
    conv_log.record("assistant", q["text"], channel="entretien", who=user.email, conv_id=itw.id,
                    meta={"action": f"question_{len(itw.questions)}", "llm": {"used": action["decided_by"] == "llm", "model": action.get("llm")}})
    return q["text"]


def start_interview(db: Session, user: User) -> AiInterview:
    """Create the interview (or return the one already started): copy the bank, then the agent chooses the 1st question."""
    pre, prog, why = _target(db, user)
    if why:
        raise InterviewError(409, why)
    itw = db.scalars(select(AiInterview).where(AiInterview.pre_registration_id == pre.id)).first()
    if itw:
        return itw
    pool = [_snapshot(q) for q in get_question_bank(db, prog)]
    if not pool:
        raise InterviewError(409, "Aucune question d'entretien n'est encore disponible pour cette formation : l'équipe a été prévenue.")
    itw = AiInterview(pre_registration_id=pre.id, user_id=user.id, program_id=prog.id, pool=pool, questions=[],
                      planned=min(settings.interview_questions, len(pool)))
    db.add(itw)
    db.flush()
    run_tool(db, itw, user, decide(db, itw, prog, [], None))
    log(db, user, "ai_interview_started", f"Entretien IA commencé · {prog.name} · {itw.planned} questions", category="agent",
        institution=prog.institution.value, pre_id=pre.id, target=("ai_interview", itw.id))
    db.commit()
    return itw


def save_answer(db: Session, itw: AiInterview, user: User, text: str) -> AiInterview:
    """Record the answer, then the agent's next turn (follow-up, next question of the bank, or end)."""
    if itw.status == "completed":
        raise InterviewError(409, "Cet entretien est déjà terminé : merci, vos réponses ont été transmises.")
    q = itw.questions[itw.current]
    kind = "relance" if itw.followup else "question"
    row = AiInterviewAnswer(interview_id=itw.id, position=itw.current, kind=kind, question_text=itw.followup or q["text"],
                            answer=text, meta={})
    db.add(row)
    db.flush()
    conv_log.record("user", text, channel="entretien", who=user.email, conv_id=itw.id)
    prog = db.get(Program, itw.program_id)
    action = decide(db, itw, prog, _answers(db, itw), text)
    row.meta = {k: action[k] for k in ("decided_by", "llm", "tool", "raison", "fallback") if action.get(k) is not None}
    run_tool(db, itw, user, action)  # the backend runs the tool; the LLM only chose it
    db.commit()
    return itw


# --- views -------------------------------------------------------------------------------------------------------------------
def _answers(db: Session, itw: AiInterview) -> list[AiInterviewAnswer]:
    return db.scalars(select(AiInterviewAnswer).where(AiInterviewAnswer.interview_id == itw.id).order_by(AiInterviewAnswer.id)).all()


def _iso(dt):
    return (dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)).isoformat() if dt else None


def _total(itw: AiInterview) -> int:
    return itw.planned or len(itw.questions or [])


def view(db: Session, itw: AiInterview) -> dict:
    """What the candidate sees: never the reference answers, the agent's reasons or a score."""
    prog = db.get(Program, itw.program_id)
    total = _total(itw)
    current = None
    if itw.status != "completed":
        q = itw.questions[itw.current]
        current = {"position": itw.current + 1, "kind": "relance" if itw.followup else "question",
                   "text": itw.followup or q["text"], "category": q["category"], "difficulty": q["difficulty"]}
    return {"id": itw.id, "status": itw.status, "total": total, "answered": min(itw.current, total),
            "program": {"id": prog.id, "name": prog.name, "institution": prog.institution.value} if prog else None,
            "current": current, "started_at": _iso(itw.created_at), "completed_at": _iso(itw.completed_at),
            "history": [{"position": a.position + 1, "kind": a.kind, "question": a.question_text, "answer": a.answer,
                         "at": _iso(a.created_at)} for a in _answers(db, itw)]}


def team_view(db: Session, pre_id: int) -> dict | None:
    """What the interviewer reads: questions, why the agent chose them, reference answers and the candidate's answers."""
    itw = db.scalars(select(AiInterview).where(AiInterview.pre_registration_id == pre_id)).first()
    if itw is None:
        return None
    answers = _answers(db, itw)
    items = []
    for i, q in enumerate(itw.questions or []):
        rows = [a for a in answers if a.position == i]
        asked = next((a for a in rows if a.kind == "question"), None)  # the answer that triggered the follow-up holds who decided it
        items.append({"position": i + 1, "category": q["category"], "difficulty": q["difficulty"], "question": q["text"],
                      "reference_answer": q["reference_answer"], "source": q.get("source", "equipe"),
                      "chosen_by": q.get("chosen_by"), "reason": q.get("reason"),
                      "exchanges": [{"kind": a.kind, "question": a.question_text, "answer": a.answer, "at": _iso(a.created_at),
                                     "followup_by": (asked.meta or {}).get("decided_by") if a.kind == "relance" and asked else None,
                                     "followup_reason": (asked.meta or {}).get("raison") if a.kind == "relance" and asked else None}
                                    for a in rows]})
    return {"id": itw.id, "status": itw.status, "total": _total(itw), "answered": min(itw.current, _total(itw)),
            "followups": itw.followups_used, "started_at": _iso(itw.created_at), "completed_at": _iso(itw.completed_at),
            "items": items, "note": "Réponses écrites par le candidat, sans note : l'évaluation est faite par l'équipe (et SA-80)."}
