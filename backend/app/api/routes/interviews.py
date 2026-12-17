"""Interview preparation for the interviewer (and academic heads, limited to their institution)."""

import csv
import io
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.orientation import LABELS
from app.api.deps import require_roles
from app.db.session import get_db
from app.models.models import (AiInterview, Appointment, AuditLog, Conversation, Document, InterviewEvaluation, Message, PreRegistration,
                               PreRegStatus, Program, Qcm, Role, User)
from app.services import qcm as qcm_service
from app.services import ai_evaluation, ai_interview
from app.services.audit import log

router = APIRouter(prefix="/interviews", tags=["interviews"])
TEAM = (Role.interviewer, Role.iit_head, Role.isb_head)


def _scope(user: User) -> str | None:
    return {Role.iit_head: "IIT", Role.isb_head: "ISB"}.get(user.role)


def _qcm_result(db: Session, pre_id: int) -> dict | None:
    q = db.scalars(select(Qcm).where(Qcm.pre_registration_id == pre_id)).first()
    if not q or q.score is None:
        return None
    return qcm_service.score({int(k): v for k, v in (q.answers or {}).items()}, q.questions)


def _aware(dt: datetime | None) -> str | None:
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).isoformat() if dt else None


def _appointment(db: Session, pre_id: int) -> dict | None:
    rows = db.scalars(select(Appointment).where(Appointment.pre_registration_id == pre_id, Appointment.status.in_(("proposed", "confirmed")))
                      .order_by(Appointment.id)).all()
    a = next((r for r in rows if r.status == "confirmed"), rows[0] if rows else None)
    if not a:
        return None
    who = db.get(User, a.interviewer_id) if a.interviewer_id else None
    return {"id": a.id, "scheduled_at": _aware(a.scheduled_at), "status": a.status, "mode": a.mode or "Visioconférence",
            "interviewer": (who.full_name or who.email) if who else None}


STAGE = {
    "draft": "Pré-inscription reçue", "submitted": "Pré-inscription reçue", "qcm_pending": "QCM en cours",
    "interview_scheduled": "Entretien planifié", "validated": "Orientation validée", "enrolled": "Inscrit", "abandoned": "Abandon",
}


def _stage(db: Session, pre: PreRegistration, res: dict | None, appt: dict | None) -> tuple[str, str]:
    """Human label of where the file stands, and a tone for the badge (ok | warn | '')."""
    if pre.decision == "validated":
        return "Orientation validée", "ok"
    if pre.decision == "adjusted":
        return "Orientation à ajuster", "warn"
    if any(not r.get("fulfilled_at") for r in (pre.requested_documents or [])):
        return "Pièce manquante", "warn"
    if pre.interview_outcome:
        return "Compte rendu transmis", "ok"
    if appt:
        return ("Entretien confirmé", "ok") if appt["status"] == "confirmed" else ("Entretien proposé", "")
    if res:
        return "QCM terminé", ""
    return STAGE.get(pre.status.value, pre.status.value), ""


def _item(db: Session, pre: PreRegistration, user: User, prog: Program) -> dict:
    res = _qcm_result(db, pre.id)
    appt = _appointment(db, pre.id)
    stage, tone = _stage(db, pre, res, appt)
    return {
        "id": pre.id, "reference": f"SC-{pre.created_at.year if pre.created_at else 2026}-{pre.id:04d}",
        "name": user.full_name or user.email, "program": prog.name, "institution": prog.institution.value, "level": prog.level.value,
        "status": pre.status.value, "stage": stage, "tone": tone, "created_at": _aware(pre.created_at),
        "qcm": {"good": res["good"], "total": res["total"]} if res else None, "appointment": appt, "decision": pre.decision,
    }


@router.get("/candidates")
def candidates(user: User = Depends(require_roles(*TEAM)), db: Session = Depends(get_db)):
    scope, out = _scope(user), []
    for pre in db.scalars(select(PreRegistration).order_by(PreRegistration.id.desc())).all():
        prog, cand = db.get(Program, pre.program_id), db.get(User, pre.user_id)
        if prog and cand and (scope is None or prog.institution.value == scope):
            out.append(_item(db, pre, cand, prog))
    return out


def _summary(name: str, profile: dict, prof_row) -> str:
    lab = lambda keys: ", ".join(LABELS.get(k, k) for k in keys)  # noqa: E731
    parts = [f"{name.split()[0] if name else 'Le candidat'}"]
    if profile.get("subjects"):
        parts.append(f"aime {lab(profile['subjects'])}")
    if profile.get("interests"):
        parts.append(f"s’intéresse à {lab(profile['interests'])}")
    if profile.get("tracks"):
        parts.append(f"envisage {lab(profile['tracks'])}")
    if profile.get("style"):
        parts.append(f"préfère une approche : {lab(profile['style'])}")
    level = (prof_row.school_level if prof_row else None) or profile.get("level")
    if level:
        parts.append(f"niveau déclaré : {level}")
    return (", ".join(parts) + ".") if len(parts) > 1 else "Peu d’informations recueillies dans la conversation : explorer le profil à l’oral."


@router.get("/candidates/{pre_id}")
def candidate(pre_id: int, user: User = Depends(require_roles(*TEAM)), db: Session = Depends(get_db)):
    pre = db.get(PreRegistration, pre_id)
    prog = db.get(Program, pre.program_id) if pre else None
    cand = db.get(User, pre.user_id) if pre else None
    if not pre or not prog or not cand or (_scope(user) and prog.institution.value != _scope(user)):
        raise HTTPException(404, "Dossier introuvable")
    conv = db.scalars(select(Conversation).where(Conversation.user_id == cand.id).order_by(Conversation.id.desc())).first()
    profile = ((conv.state or {}).get("profile") if conv else None) or {}
    row = cand.profile
    res = _qcm_result(db, pre.id)
    shortlist = [p.name for p in (db.get(Program, i) for i in profile.get("shortlist", [])) if p]
    return {
        **_item(db, pre, cand, prog),
        "language": conv.language if conv else None,
        "summary": _summary(cand.full_name or "", profile, row),
        "school_level": row.school_level if row else None,
        "career_goal": row.career_goal if row else None,
        "recommendation": {"chosen": prog.name, "shortlist": shortlist, "validated_by_human": False},
        "qcm_result": res,
        "points": qcm_service.interview_points(res, row, prog.name),
        "disclaimer": "Synthèse IA à relire · Aucune décision d’admission : validation humaine obligatoire.",
        "qcm_finished_at": _qcm_finished_at(db, pre.id),
        "ai_interview": ai_interview.team_view(db, pre.id),  # SA-79: questions and written answers (no score)
        "ai_evaluation": ai_evaluation.team_view(db, pre.id),  # SA-80: Gemma's evaluation, validated by the team
        "phone": row.phone if row else None,
        "favorite_subjects": list(row.favorite_subjects or []) if row else [],
        "interests": list(row.interests or []) if row else [],
        "constraints": dict(row.constraints or {}) if row else {},
        "documents": [{"id": d.id, "kind": d.kind, "filename": d.filename, "status": d.status, "size": d.size, "created_at": _aware(d.created_at)}
                      for d in db.scalars(select(Document).where(Document.user_id == cand.id).order_by(Document.id.desc())).all()],
        "requested_documents": list(pre.requested_documents or []),
        "interview": {"prep": pre.interview_prep, "report": pre.interview_report, "outcome": pre.interview_outcome,
                      "outcome_note": pre.interview_outcome_note, "reported_at": _aware(pre.interview_reported_at),
                      "reported_by": _who(db, pre.interview_reported_by_id)},
        "decision_detail": {"decision": pre.decision, "note": pre.decision_note, "at": _aware(pre.decided_at), "by": _who(db, pre.decided_by_id)},
        "conversation": [{"role": m.role, "content": m.content, "at": _aware(m.created_at)}
                         for m in (db.scalars(select(Message).where(Message.conversation_id == conv.id).order_by(Message.id.desc()).limit(30)).all()[::-1] if conv else [])],
        "history": [{"at": _aware(e.at), "summary": e.summary, "actor": e.actor_label, "action": e.action}
                    for e in db.scalars(select(AuditLog).where(AuditLog.pre_registration_id == pre.id).order_by(AuditLog.at)).all()],
    }


def _who(db: Session, user_id: int | None) -> str | None:
    u = db.get(User, user_id) if user_id else None
    return (u.full_name or u.email) if u else None


def _qcm_finished_at(db: Session, pre_id: int) -> str | None:
    q = db.scalars(select(Qcm).where(Qcm.pre_registration_id == pre_id)).first()
    return _aware(q.finished_at) if q and q.finished_at else None


def _load(db: Session, pre_id: int, user: User) -> tuple[PreRegistration, Program, User]:
    pre = db.get(PreRegistration, pre_id)
    prog = db.get(Program, pre.program_id) if pre else None
    cand = db.get(User, pre.user_id) if pre else None
    if not pre or not prog or not cand or (_scope(user) and prog.institution.value != _scope(user)):
        raise HTTPException(404, "Dossier introuvable")
    return pre, prog, cand


class NotesIn(BaseModel):
    prep: str | None = Field(None, max_length=5000)
    report: str | None = Field(None, max_length=10000)


@router.put("/candidates/{pre_id}/notes")
def save_notes(pre_id: int, body: NotesIn, user: User = Depends(require_roles(*TEAM)), db: Session = Depends(get_db)):
    """Internal interview notes (preparation, report). Visible to the authorised team only."""
    pre, prog, cand = _load(db, pre_id, user)
    if "prep" in body.model_fields_set:
        pre.interview_prep = body.prep
    if "report" in body.model_fields_set:
        pre.interview_report = body.report
    log(db, user, "interview_notes", f"Notes d’entretien enregistrées · {cand.full_name or cand.email}", institution=prog.institution.value, pre_id=pre.id)
    db.commit()
    return {"prep": pre.interview_prep, "report": pre.interview_report}


OUTCOMES = {"favorable": "Avis favorable à l’étude", "other_orientation": "Autre orientation proposée", "document_requested": "Pièce complémentaire demandée"}


class OutcomeIn(BaseModel):
    outcome: str = Field(pattern="^(favorable|other_orientation|document_requested)$")
    note: str | None = Field(None, max_length=2000)
    reviewed: bool = False  # "J’ai relu le compte rendu et vérifié la suite proposée."


@router.post("/candidates/{pre_id}/outcome")
def submit_outcome(pre_id: int, body: OutcomeIn, user: User = Depends(require_roles(Role.interviewer)), db: Session = Depends(get_db)):
    """The interviewer sends the report and the proposed follow-up. Never an admission decision."""
    pre, prog, cand = _load(db, pre_id, user)
    if not body.reviewed:
        raise HTTPException(400, "Relisez le compte rendu et cochez la confirmation avant de le transmettre")
    if not (pre.interview_report or "").strip():
        raise HTTPException(409, "Enregistrez d’abord le compte rendu de l’entretien")
    if body.outcome != "favorable" and not (body.note or "").strip():
        raise HTTPException(422, "Ajoutez un motif pour cette suite")
    pre.interview_outcome, pre.interview_outcome_note = body.outcome, body.note
    pre.interview_reported_at, pre.interview_reported_by_id = datetime.now(timezone.utc), user.id
    log(db, user, "interview_outcome", f"Compte rendu transmis · {OUTCOMES[body.outcome]} · {cand.full_name or cand.email}",
        institution=prog.institution.value, pre_id=pre.id, outcome=body.outcome)
    db.commit()
    return candidate(pre_id, user, db)


class DocRequestIn(BaseModel):
    kind: str = Field(pattern="^(Relevé de notes|Pièce d’identité|Attestation de réussite|Autre document)$")
    note: str | None = Field(None, max_length=300)


@router.post("/candidates/{pre_id}/document-requests", status_code=201)
def request_document(pre_id: int, body: DocRequestIn, user: User = Depends(require_roles(*TEAM)), db: Session = Depends(get_db)):
    """Ask the candidate for a document; it shows in their space and is fulfilled by their next upload of that kind."""
    pre, prog, cand = _load(db, pre_id, user)
    if any(r.get("kind") == body.kind and not r.get("fulfilled_at") for r in (pre.requested_documents or [])):
        raise HTTPException(409, "Cette pièce est déjà demandée")
    pre.requested_documents = [*(pre.requested_documents or []), {"kind": body.kind, "note": body.note, "at": datetime.now(timezone.utc).isoformat(),
                                                                  "by": user.full_name or user.email, "fulfilled_at": None}]
    log(db, user, "document_requested", f"Pièce demandée · {body.kind} · {cand.full_name or cand.email}", institution=prog.institution.value, pre_id=pre.id)
    db.commit()
    return pre.requested_documents


class DecisionIn(BaseModel):
    decision: str = Field(pattern="^(validated|adjusted)$")
    note: str | None = Field(None, max_length=2000)


@router.post("/candidates/{pre_id}/decision")
def decide(pre_id: int, body: DecisionIn, user: User = Depends(require_roles(Role.iit_head, Role.isb_head)), db: Session = Depends(get_db)):
    """The academic head validates (or asks to adjust) the orientation. It is not an admission."""
    pre, prog, cand = _load(db, pre_id, user)
    if body.decision == "adjusted" and not (body.note or "").strip():
        raise HTTPException(422, "Expliquez l’ajustement demandé")
    pre.decision, pre.decision_note = body.decision, body.note
    pre.decided_at, pre.decided_by_id = datetime.now(timezone.utc), user.id
    if body.decision == "validated":
        pre.status = PreRegStatus.validated
    label = "Orientation validée" if body.decision == "validated" else "Orientation à ajuster"
    log(db, user, f"orientation_{body.decision}", f"{label} · {cand.full_name or cand.email} · {prog.name}", institution=prog.institution.value, pre_id=pre.id)
    db.commit()
    return candidate(pre_id, user, db)


# --- SA-80: evaluation of the AI interview (Gemma judges, the team validates) ------------------------------------------------
def _evaluation(db: Session, pre: PreRegistration) -> InterviewEvaluation:
    ev = db.scalars(select(InterviewEvaluation).where(InterviewEvaluation.pre_registration_id == pre.id)).first()
    if ev is None:
        raise HTTPException(404, "Pas encore d’évaluation pour cet entretien")
    return ev


def _evaluation_error(e: ai_evaluation.EvaluationError) -> HTTPException:
    return HTTPException(e.status, e.message)


@router.get("/candidates/{pre_id}/evaluation")
def evaluation(pre_id: int, user: User = Depends(require_roles(*TEAM)), db: Session = Depends(get_db)):
    """Gemma's evaluation of the AI interview: levels with their proof, relevance and coverage of each answer, report."""
    pre, _, _ = _load(db, pre_id, user)
    return ai_evaluation.view(db, _evaluation(db, pre))


@router.post("/candidates/{pre_id}/evaluation", status_code=202)
def regenerate_evaluation(pre_id: int, tasks: BackgroundTasks, user: User = Depends(require_roles(*TEAM)), db: Session = Depends(get_db)):
    """(Re)run the evaluation in the background (e.g. Gemma was off at the end of the interview); read it with GET."""
    pre, prog, cand = _load(db, pre_id, user)
    itw = db.scalars(select(AiInterview).where(AiInterview.pre_registration_id == pre.id)).first()
    if itw is None:
        raise HTTPException(409, "Le candidat n’a pas encore passé l’entretien IA")
    try:
        ev = ai_evaluation.prepare(db, itw)
    except ai_evaluation.EvaluationError as e:
        raise _evaluation_error(e) from e
    log(db, user, "ai_evaluation_requested", f"Évaluation IA demandée · {cand.full_name or cand.email}", category="agent",
        institution=prog.institution.value, pre_id=pre.id)
    db.commit()
    tasks.add_task(ai_evaluation.run, db.get_bind(), ev.id)
    return ai_evaluation.view(db, ev)


class LevelIn(BaseModel):
    criterion: str = Field(min_length=1, max_length=120)
    level: int | None = Field(None, ge=1, le=4)
    note: str | None = Field(None, max_length=500)


class ValidateIn(BaseModel):
    criteria: list[LevelIn] = Field(default_factory=list, max_length=20)


@router.post("/candidates/{pre_id}/evaluation/validate")
def validate_evaluation(pre_id: int, body: ValidateIn, user: User = Depends(require_roles(*TEAM)), db: Session = Depends(get_db)):
    """Human validation: keep or correct each level (a correction needs a short reason). The final score is recomputed."""
    pre, _, _ = _load(db, pre_id, user)
    decisions = [c.model_dump(exclude_unset=True) for c in body.criteria]
    try:
        ev = ai_evaluation.validate(db, _evaluation(db, pre), user, decisions)
    except ai_evaluation.EvaluationError as e:
        raise _evaluation_error(e) from e
    return ai_evaluation.view(db, ev)


def _scoped_evaluations(db: Session, user: User) -> list[tuple[InterviewEvaluation, PreRegistration, Program, User]]:
    out, scope = [], _scope(user)
    for ev in db.scalars(select(InterviewEvaluation).order_by(InterviewEvaluation.id)).all():
        pre, prog = db.get(PreRegistration, ev.pre_registration_id), db.get(Program, ev.program_id)
        cand = db.get(User, pre.user_id) if pre else None
        if pre and prog and cand and (scope is None or prog.institution.value == scope):
            out.append((ev, pre, prog, cand))
    return out


@router.get("/evaluations/metrics")
def evaluation_metrics(user: User = Depends(require_roles(*TEAM)), db: Session = Depends(get_db)):
    """Is Gemma a good judge? Hallucination rate, faithfulness of the reports, agreement with the team, stability."""
    return ai_evaluation.metrics([row[0] for row in _scoped_evaluations(db, user)])


@router.get("/evaluations/export.csv")
def export_evaluations(user: User = Depends(require_roles(*TEAM)), db: Session = Depends(get_db)):
    """All the evaluations in one table (opens in Excel): one line per candidate."""
    rows = _scoped_evaluations(db, user)
    names = list(dict.fromkeys(c["name"] for ev, *_ in rows for c in ev.criteria or []))
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Dossier", "Candidat", "Formation", "Établissement", "Statut", "Évalué le", "Modèle",
                *[f"{n} (IA)" for n in names], *[f"{n} (conseiller)" for n in names],
                "Score IA /100", "Score final /100", "Pertinence moyenne", "Couverture moyenne %", "QCM",
                "Citations inventées", "Citations données", "Fidélité du rapport", "Accord exact", "Accord ±1", "Stabilité",
                "Validé par", "Validé le"])
    for ev, pre, prog, cand in rows:
        crit = {c["name"]: c for c in ev.criteria or []}
        ans = [a for a in ev.answers or [] if a.get("judged")]
        m = ev.metrics or {}
        pert = round(sum(a["pertinence"] for a in ans) / len(ans), 2) if ans else ""
        covs = [a["coverage"] for a in ans if a.get("coverage") is not None]
        w.writerow([f"SC-{pre.created_at.year if pre.created_at else 2026}-{pre.id:04d}", cand.full_name or cand.email, prog.name,
                    prog.institution.value, ev.status, _aware(ev.evaluated_at) or "", ev.llm or "",
                    *[(crit.get(n) or {}).get("llm_level") or "" for n in names],
                    *[(crit.get(n) or {}).get("human_level") or "" for n in names],
                    "" if ev.score_llm is None else ev.score_llm, "" if ev.score_final is None else ev.score_final, pert,
                    round(sum(covs) / len(covs)) if covs else "", f"{ev.qcm['good']}/{ev.qcm['total']}" if ev.qcm else "",
                    m.get("invented_quotes", ""), m.get("quotes", ""), "" if m.get("faithfulness") is None else m["faithfulness"],
                    "" if m.get("agreement_exact") is None else m["agreement_exact"],
                    "" if m.get("agreement_within_one") is None else m["agreement_within_one"],
                    "" if m.get("stability") is None else m["stability"], _who(db, ev.validated_by_id) or "", _aware(ev.validated_at) or ""])
    log(db, user, "ai_evaluations_exported", f"Export des évaluations IA · {len(rows)} ligne(s)", category="agent", institution=_scope(user))
    db.commit()
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="evaluations_entretiens_ia.csv"'})
