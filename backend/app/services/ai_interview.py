"""Interview agent (SA-79): a guided workflow, with tools and the LLM where it is useful.

Workflow, the same for every candidate (fair and comparable):
    start_interview   -> get_question_bank (SA-78) -> select_questions (2 easy, 3 medium, 1 hard, varied themes)
    for each question -> ask -> save_answer -> follow-up?  -> next question ... -> completed
    get_progress      -> the candidate can stop and resume where they left off

Follow-up decision (option C):
    * very short answer (fewer than `interview_min_words` words) -> ready-made follow-up at once, by rule (no waiting);
    * otherwise -> generate_followup: Gemma reads the question and the answer and decides whether a follow-up is useful,
      and writes it, within `llm_followup_timeout_seconds`. LLM off, slow or unusable -> no follow-up, the interview goes on.
    At most one follow-up per question and `interview_max_followups` per interview.

The agent never shows the reference answers to the candidate and never gives a score (evaluation = SA-80).
These functions are the tools of the agent: the candidate page uses them now, the chat agent (SA-76) will call
start_interview / get_progress the same way.
"""

import json
import random
import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import llm
from app.core.config import settings
from app.models.models import AiInterview, AiInterviewAnswer, PreRegistration, PreRegStatus, Program, Qcm, User
from app.services import conv_log
from app.services.audit import log

PLAN = {"facile": 2, "moyen": 3, "difficile": 1}
ORDER = {"facile": 0, "moyen": 1, "difficile": 2}
FALLBACK = {  # ready-made follow-ups (rule, or LLM unavailable)
    "motivation": "Pouvez-vous préciser ce qui vous attire concrètement, avec un exemple ?",
    "connaissances": "Pouvez-vous développer votre réponse avec un exemple précis ?",
    "projet": "Pouvez-vous préciser le métier ou le domaine visé, et comment vous comptez y arriver ?",
    "communication": "Pouvez-vous en dire un peu plus, avec un exemple concret ?",
    "mise_en_situation": "Pouvez-vous décrire plus précisément ce que vous feriez, étape par étape ?",
}
JUDGE = (
    "Tu es l'assistant d'entretien d'orientation de l'IIT et de l'ISB (Sfax). On te donne une question d'entretien, les "
    "éléments attendus et la réponse écrite d'un candidat. Décide s'il faut UNE relance : seulement si la réponse est vague, "
    "hors sujet ou incomplète par rapport aux éléments attendus. La relance est une seule question courte, bienveillante, en "
    "français, qui aide le candidat à préciser sa réponse ; elle ne donne jamais la réponse attendue, ne juge pas et ne parle "
    "ni de note ni d'admission. Réponds UNIQUEMENT avec un objet JSON : "
    '{"relance": true, "question": "..."} ou {"relance": false}'
)


class InterviewError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


# --- tools -----------------------------------------------------------------------------------------------------------------
def get_question_bank(db: Session, prog: Program) -> list[dict]:
    """Active questions of the formation + common ones, from the bank validated by the team (SA-78)."""
    from app.api.routes.interview_bank import bank_for  # the bank is defined there (single source of truth)
    return bank_for(db, prog)["questions"]


def select_questions(bank: list[dict], count: int, seed: int) -> list[dict]:
    """2 easy, 3 medium, 1 hard (scaled to `count`), varied themes; shortfalls filled from the other levels. Easy -> hard."""
    rng = random.Random(seed)
    pool = {d: [q for q in bank if q["difficulty"] == d] for d in ORDER}
    for qs in pool.values():
        rng.shuffle(qs)
    plan = dict(PLAN) if count == 6 else {d: round(n * count / 6) for d, n in PLAN.items()}
    chosen: list[dict] = []
    for level, want in plan.items():
        picked: list[dict] = []
        for q in pool[level]:  # first pass: one question per theme
            if len(picked) < want and q["category"] not in {x["category"] for x in picked}:
                picked.append(q)
        for q in pool[level]:  # second pass: same themes allowed if the level is still short
            if len(picked) < want and q not in picked:
                picked.append(q)
        chosen += picked
    rest = [q for level in ("moyen", "facile", "difficile") for q in pool[level] if q not in chosen]
    chosen += rest[: max(0, count - len(chosen))]
    chosen = chosen[:count]
    return [{"question_id": q["id"], "category": q["category"], "difficulty": q["difficulty"], "text": q["text"],
             "reference_answer": q["reference_answer"], "max_points": q["max_points"], "source": q.get("source", "equipe")}
            for q in sorted(chosen, key=lambda q: ORDER.get(q["difficulty"], 1))]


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


def start_interview(db: Session, user: User) -> AiInterview:
    """Create the interview of the candidate (or return the one already started: never two per pre-registration)."""
    pre, prog, why = _target(db, user)
    if why:
        raise InterviewError(409, why)
    itw = db.scalars(select(AiInterview).where(AiInterview.pre_registration_id == pre.id)).first()
    if itw:
        return itw
    questions = select_questions(get_question_bank(db, prog), settings.interview_questions, seed=pre.id)
    if not questions:
        raise InterviewError(409, "Aucune question d'entretien n'est encore disponible pour cette formation : l'équipe a été prévenue.")
    itw = AiInterview(pre_registration_id=pre.id, user_id=user.id, program_id=prog.id, questions=questions)
    db.add(itw)
    db.flush()
    log(db, user, "ai_interview_started", f"Entretien IA commencé · {prog.name} · {len(questions)} questions", category="agent",
        institution=prog.institution.value, pre_id=pre.id, target=("ai_interview", itw.id))
    db.commit()
    conv_log.record("assistant", questions[0]["text"], channel="entretien", who=user.email, conv_id=itw.id,
                    meta={"action": "question_1"})
    return itw


def _words(text: str) -> int:
    return len(re.findall(r"\w+", text))


def generate_followup(question: dict, answer: str) -> tuple[str | None, dict]:
    """Gemma decides whether a follow-up is useful and writes it (within a time limit). Never raises."""
    if not settings.llm_enabled:
        return None, {"decided_by": "none", "llm": "disabled"}
    messages = [{"role": "system", "content": JUDGE},
                {"role": "user", "content": f"Question : {question['text']}\nÉléments attendus : {question['reference_answer']}\n"
                                            f"Réponse du candidat : {answer[:2000]}"}]
    try:
        raw = llm._post(messages, max_tokens=200, temperature=0.2, timeout=settings.llm_followup_timeout_seconds)
    except Exception as exc:  # timeout, tunnel down: the interview goes on without a follow-up
        llm.log.warning("Interview follow-up: LLM unavailable (%s)", exc)
        return None, {"decided_by": "llm", "llm": "unavailable"}
    raw = re.sub(r"<think>.*?</think>|```(?:json)?", "", raw or "", flags=re.S)
    start, end = raw.find("{"), raw.rfind("}")
    try:
        data = json.loads(raw[start:end + 1]) if start != -1 and end > start else {}
    except ValueError:
        data = {}
    text = " ".join(str(data.get("question", "")).split())
    if data.get("relance") is True and 5 <= len(text) <= 300:
        return text, {"decided_by": "llm", "llm": settings.llm_model}
    return None, {"decided_by": "llm", "llm": settings.llm_model, "followup": False}


def save_answer(db: Session, itw: AiInterview, user: User, text: str) -> AiInterview:
    """Record the answer, decide the follow-up, move to the next question; completes the interview after the last one."""
    if itw.status == "completed":
        raise InterviewError(409, "Cet entretien est déjà terminé : merci, vos réponses ont été transmises.")
    q = itw.questions[itw.current]
    asked = itw.followup or q["text"]
    kind = "relance" if itw.followup else "question"
    row = AiInterviewAnswer(interview_id=itw.id, position=itw.current, kind=kind, question_text=asked, answer=text, meta={})
    db.add(row)
    conv_log.record("user", text, channel="entretien", who=user.email, conv_id=itw.id)
    follow = None
    if kind == "question" and itw.followups_used < settings.interview_max_followups:
        if _words(text) < settings.interview_min_words:  # rule: very short answer, ready-made follow-up at once
            follow, row.meta = FALLBACK.get(q["category"], FALLBACK["connaissances"]), {"decided_by": "rule", "words": _words(text)}
        else:
            follow, row.meta = generate_followup(q, text)
    if follow:
        itw.followup, itw.followups_used = follow, itw.followups_used + 1
        conv_log.record("assistant", follow, channel="entretien", who=user.email, conv_id=itw.id,
                        meta={"action": f"relance_{itw.current + 1}", "llm": {"used": row.meta.get("decided_by") == "llm", "model": row.meta.get("llm")}})
    else:
        itw.followup = None
        itw.current += 1
        if itw.current >= len(itw.questions):
            itw.status, itw.completed_at = "completed", datetime.now(timezone.utc)
            prog = db.get(Program, itw.program_id)
            log(db, user, "ai_interview_completed", f"Entretien IA terminé · {prog.name if prog else ''}", category="agent",
                institution=prog.institution.value if prog else None, pre_id=itw.pre_registration_id, target=("ai_interview", itw.id))
        else:
            conv_log.record("assistant", itw.questions[itw.current]["text"], channel="entretien", who=user.email,
                            conv_id=itw.id, meta={"action": f"question_{itw.current + 1}"})
    db.commit()
    return itw


# --- views -------------------------------------------------------------------------------------------------------------------
def _answers(db: Session, itw: AiInterview) -> list[AiInterviewAnswer]:
    return db.scalars(select(AiInterviewAnswer).where(AiInterviewAnswer.interview_id == itw.id).order_by(AiInterviewAnswer.id)).all()


def _iso(dt):
    return (dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)).isoformat() if dt else None


def view(db: Session, itw: AiInterview) -> dict:
    """What the candidate sees: never the reference answers, never a score."""
    prog = db.get(Program, itw.program_id)
    total = len(itw.questions)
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
    """What the interviewer reads before the meeting: questions, reference answers and the candidate's answers."""
    itw = db.scalars(select(AiInterview).where(AiInterview.pre_registration_id == pre_id)).first()
    if itw is None:
        return None
    answers = _answers(db, itw)
    items = []
    for i, q in enumerate(itw.questions):
        rows = [a for a in answers if a.position == i]
        asked = next((a for a in rows if a.kind == "question"), None)  # the answer that triggered the follow-up holds who decided it
        items.append({"position": i + 1, "category": q["category"], "difficulty": q["difficulty"], "question": q["text"],
                      "reference_answer": q["reference_answer"], "source": q.get("source", "equipe"),
                      "exchanges": [{"kind": a.kind, "question": a.question_text, "answer": a.answer, "at": _iso(a.created_at),
                                     "followup_by": (asked.meta or {}).get("decided_by") if a.kind == "relance" and asked else None}
                                    for a in rows]})
    return {"id": itw.id, "status": itw.status, "total": len(itw.questions), "answered": min(itw.current, len(itw.questions)),
            "followups": itw.followups_used, "started_at": _iso(itw.created_at), "completed_at": _iso(itw.completed_at),
            "items": items, "note": "Réponses écrites par le candidat, sans note : l'évaluation est faite par l'équipe (et SA-80)."}
