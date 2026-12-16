"""The candidate's own file, read from the database (no more browser-side demo state): pre-registration, QCM, interview,
documents asked and sent, follow-up, history and the notifications derived from them."""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.api.routes.appointments import TUNIS
from app.db.session import get_db
from app.agents.orientation import LABELS
from app.models.models import AiInterview, Appointment, AuditLog, Conversation, Document, Message, PreRegistration, Program, Qcm, User, UserSetting
from app.services import qcm as qcm_service
from app.services.audit import log

router = APIRouter(prefix="/dossier", tags=["dossier"])

DEFAULT_PREFS = {"espace": True, "email": True, "sms": False, "confirmations": True, "rappels": True, "complements": True, "actus": False}
OUTCOME = {"favorable": "Avis favorable à l’étude", "other_orientation": "Autre orientation proposée", "document_requested": "Pièce complémentaire demandée"}


def _aware(dt: datetime | None) -> datetime | None:
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)) if dt else None


def _iso(dt: datetime | None) -> str | None:
    return _aware(dt).isoformat() if dt else None


def _name(db: Session, user_id: int | None) -> str | None:
    u = db.get(User, user_id) if user_id else None
    return (u.full_name or u.email) if u else None


def _ref(pre: PreRegistration) -> str:
    return f"SC-{pre.created_at.year if pre.created_at else 2026}-{pre.id:04d}"


def _settings(db: Session, user: User) -> UserSetting:
    row = db.get(UserSetting, user.id)
    if row is None:
        row = UserSetting(user_id=user.id, data={})
        db.add(row)
        db.flush()
    return row


def _orientation(db: Session, user: User) -> dict:
    """What the assistant learnt in the conversations (profile slots and shortlisted formations)."""
    convs = db.scalars(select(Conversation).where(Conversation.user_id == user.id).order_by(Conversation.id.desc())).all()
    used = [c for c in convs if db.scalar(select(Message.id).where(Message.conversation_id == c.id).limit(1))]
    last = db.scalars(select(Message).join(Conversation, Message.conversation_id == Conversation.id)
                      .where(Conversation.user_id == user.id).order_by(Message.id.desc()).limit(1)).first()
    slots: dict = {}
    for c in reversed(convs):  # oldest first: later conversations complete earlier ones
        for k, v in (((c.state or {}).get("profile")) or {}).items():
            if v:
                slots[k] = v
    lab = lambda keys: [LABELS.get(k, k) for k in (keys or [])]  # noqa: E731
    shortlist = []
    for pid in slots.get("shortlist") or []:
        p = db.get(Program, pid)
        if p and p.active:
            shortlist.append({"id": p.id, "name": p.name, "institution": p.institution.value, "level": p.level.value})
    return {"conversations": len(used), "last_message_at": _iso(last.created_at) if last else None,
            "subjects": lab(slots.get("subjects")), "interests": lab(slots.get("interests")), "goals": lab(slots.get("goal")),
            "style": lab(slots.get("style")), "tracks": lab(slots.get("tracks")), "level": slots.get("level"), "shortlist": shortlist}


def build(db: Session, user: User) -> dict:
    prof = user.profile
    fields = [prof.school_level, prof.favorite_subjects, prof.interests, prof.career_goal, prof.phone, prof.constraints] if prof else []
    profile = {
        "complete": bool(prof and prof.school_level and (prof.favorite_subjects or prof.interests)),
        "consent": bool(prof and prof.consent_given),
        "school_level": prof.school_level if prof else None,
        "favorite_subjects": list(prof.favorite_subjects or []) if prof else [],
        "interests": list(prof.interests or []) if prof else [],
        "career_goal": prof.career_goal if prof else None,
        "constraints": dict(prof.constraints or {}) if prof else {},
        "pct": round(100 * sum(1 for f in fields if f) / 6) if prof else 0,
    }
    orientation = _orientation(db, user)
    pre = db.scalars(select(PreRegistration).where(PreRegistration.user_id == user.id).order_by(PreRegistration.id.desc())).first()
    docs = db.scalars(select(Document).where(Document.user_id == user.id).order_by(Document.id.desc())).all()
    documents = [{"id": d.id, "kind": d.kind, "filename": d.filename, "status": d.status, "size": d.size, "created_at": _iso(d.created_at)} for d in docs]
    if pre is None:
        return {"has_preinscription": False, "profile": profile, "orientation": orientation, "documents": documents,
                "steps": _steps(None, None, [], None, profile), "history": [], "journey": 2 if orientation["shortlist"] else 1}

    prog = db.get(Program, pre.program_id)
    q = db.scalars(select(Qcm).where(Qcm.pre_registration_id == pre.id)).first()
    res = qcm_service.score({int(k): v for k, v in (q.answers or {}).items()}, q.questions) if q and q.score is not None else None
    qcm = {"status": "done" if res else ("in_progress" if q else "todo"), "id": q.id if q else None,
           "answered": len(q.answers or {}) if q else 0, "total": len(q.questions or []) if q else None,
           "good": res["good"] if res else None, "pct": res["pct"] if res else None, "finished_at": _iso(q.finished_at) if q else None}
    appts = db.scalars(select(Appointment).where(Appointment.pre_registration_id == pre.id).order_by(Appointment.id)).all()
    ai_done = db.scalar(select(AiInterview.id).where(AiInterview.pre_registration_id == pre.id, AiInterview.status == "completed")) is not None

    def appt(a: Appointment) -> dict:
        start = _aware(a.scheduled_at)
        return {"id": a.id, "scheduled_at": start.isoformat(), "ends_at": (start + timedelta(minutes=30)).isoformat(), "status": a.status,
                "mode": a.mode or "Visioconférence", "interviewer": _name(db, a.interviewer_id), "notes": a.notes,
                "reschedule_of_id": a.reschedule_of_id, "created_at": _iso(a.created_at)}

    confirmed = next((appt(a) for a in appts if a.status == "confirmed"), None)
    proposals = [appt(a) for a in appts if a.status == "proposed"]
    past_interview = bool(confirmed and datetime.fromisoformat(confirmed["scheduled_at"]) < datetime.now(timezone.utc))
    requested = list(pre.requested_documents or [])
    follow = {
        "interview_done": past_interview or bool(pre.interview_outcome),
        "outcome": OUTCOME.get(pre.interview_outcome) if pre.interview_outcome else None,
        "outcome_at": _iso(pre.interview_reported_at),
        "decision": pre.decision, "decision_note": pre.decision_note if pre.decision == "adjusted" else None, "decided_at": _iso(pre.decided_at),
    }
    history = [{"at": _iso(e.at), "summary": e.summary, "action": e.action}
               for e in db.scalars(select(AuditLog).where(AuditLog.pre_registration_id == pre.id).order_by(AuditLog.at)).all()
               if e.action not in ("interview_notes",)]  # internal team notes stay internal
    return {
        "has_preinscription": True,
        "reference": _ref(pre), "created_at": _iso(pre.created_at), "status": pre.status.value,
        "program": {"id": prog.id, "name": prog.name, "institution": prog.institution.value, "level": prog.level.value} if prog else None,
        "profile": profile, "qcm": qcm, "appointment": confirmed, "proposals": proposals,
        "documents": documents, "requested_documents": requested,
        "missing_documents": [r for r in requested if not r.get("fulfilled_at")],
        "follow_up": follow, "history": history, "orientation": orientation,
        "steps": _steps(pre, qcm, appts, follow, profile),
        # 4 QCM, 5 AI interview (SA-79, advised), 6 meeting: a booked meeting or a finished AI interview leads to step 6
        "journey": 6 if (confirmed or proposals or ai_done) else 5 if qcm["status"] == "done" else 4,
    }


def _steps(pre, qcm, appts, follow, profile) -> list[dict]:
    confirmed = next((a for a in appts if a.status == "confirmed"), None) if appts else None
    return [
        {"key": "profile", "label": "Profil d’orientation", "done": profile["complete"], "at": None},
        {"key": "preinscription", "label": "Pré-inscription reçue", "done": pre is not None, "at": _iso(pre.created_at) if pre else None},
        {"key": "qcm", "label": "QCM terminé", "done": bool(qcm and qcm["status"] == "done"), "at": qcm["finished_at"] if qcm else None},
        {"key": "interview", "label": "Entretien", "done": bool(follow and follow["interview_done"]),
         "at": _iso(confirmed.scheduled_at) if confirmed else None, "planned": confirmed is not None},
        {"key": "decision", "label": "Décision de l’établissement", "done": bool(follow and follow["decision"] == "validated"),
         "at": follow["decided_at"] if follow else None},
    ]


def notifications(d: dict) -> list[dict]:
    """Notifications derived from the file (no fake events): id, kind, title, body, at, cta, flags."""
    out: list[dict] = []
    add = lambda **n: out.append(n)  # noqa: E731
    if not d["has_preinscription"]:
        if not d["profile"]["complete"]:
            add(id="profile", icon="user", kind="Information à compléter", title="Complétez votre profil d’orientation",
                body="Votre niveau et vos matières préférées aident l’assistant à vous proposer des formations adaptées.",
                at=None, cta=["Compléter mon profil", "/espace/profil"], todo=True, rdv=False)
        return out
    prog = d["program"] or {}
    add(id=f"pre-{d['reference']}", icon="folder", kind="Confirmation", title="Votre pré-inscription a bien été reçue",
        body=f"Dossier {d['reference']} · {prog.get('name', '')}, {prog.get('institution', '')}. L’équipe étudiera vos informations ; ceci ne vaut pas admission.",
        at=d["created_at"], cta=["Voir ma candidature", "/espace/suivi"], todo=False, rdv=False)
    q = d["qcm"]
    if q["status"] != "done":
        add(id="qcm-todo", icon="clipboard", kind="QCM", title="Votre QCM vous attend" if q["status"] == "todo" else "Terminez votre QCM",
            body=f"{q['answered']} réponse(s) enregistrée(s)." if q["status"] == "in_progress" else "Un court QCM prépare l’échange avec le conseiller. Il ne décide pas de l’admission.",
            at=d["created_at"], cta=["Passer le QCM", "/espace/qcm"], todo=True, rdv=False)
    else:
        add(id=f"qcm-done-{q['id']}", icon="clipboard", kind="QCM", title="Votre QCM est terminé",
            body=f"Vos {q['total']} réponses sont enregistrées. Le bilan a été transmis au conseiller, sans décision automatique.",
            at=q["finished_at"], cta=["Consulter mes résultats", "/espace/qcm/resultats"], todo=False, rdv=False)
    for p in d["proposals"]:
        when = _fmt(p["scheduled_at"])
        title = "Un nouveau créneau vous est proposé" if p["reschedule_of_id"] else "Un entretien vous est proposé"
        add(id=f"appt-prop-{p['id']}", icon="calendar", kind="Rappel", title=title,
            body=f"{when} · {p['mode']}" + (f" avec {p['interviewer']}" if p["interviewer"] else "") + ". Acceptez ou refusez depuis votre espace.",
            at=p["created_at"], cta=["Répondre à la proposition", "/espace/entretien"], todo=True, rdv=True)
    a = d["appointment"]
    if a:
        start = datetime.fromisoformat(a["scheduled_at"])
        add(id=f"appt-conf-{a['id']}", icon="calendar", kind="Confirmation", title="Votre rendez-vous est confirmé",
            body=f"{_fmt(a['scheduled_at'])} · Entretien d’orientation de 30 minutes · {a['mode']}" + (f" avec {a['interviewer']}" if a["interviewer"] else "") + ".",
            at=a["created_at"], cta=["Voir mon rendez-vous", "/espace/entretien"], todo=False, rdv=True)
        now = datetime.now(timezone.utc)
        if now < start <= now + timedelta(hours=36):
            add(id=f"appt-remind-{a['id']}", icon="bell", kind="Rappel", title="Votre entretien a lieu bientôt",
                body=f"{_fmt(a['scheduled_at'])} · {a['mode']}.", at=(start - timedelta(hours=24)).isoformat(),
                cta=["Voir mon rendez-vous", "/espace/entretien"], todo=False, rdv=True)
    for i, r in enumerate(d["missing_documents"]):
        add(id=f"doc-req-{i}-{r['at']}", icon="filePlus", kind="Information à compléter", title=f"{r['kind']} demandé",
            body=(r.get("note") or "L’équipe vous invite à ajouter ce document pour compléter l’étude du dossier.")
            + " Si vous ne l’avez pas encore, signalez-le au conseiller.",
            at=r["at"], cta=["Ajouter un document", "/espace/documents"], todo=True, rdv=False)
    for doc in d["documents"]:
        if doc["status"] == "refuse":
            add(id=f"doc-ref-{doc['id']}", icon="filePlus", kind="Information à compléter", title=f"Document à remplacer · {doc['kind']}",
                body=f"« {doc['filename']} » n’a pas pu être validé par l’équipe. Déposez une nouvelle version.",
                at=doc["created_at"], cta=["Ajouter un document", "/espace/documents"], todo=True, rdv=False)
    f = d["follow_up"]
    if f["outcome"]:
        add(id="outcome", icon="msg", kind="Confirmation", title="Votre entretien a eu lieu",
            body="Le compte rendu a été transmis à l’équipe habilitée. Aucune admission n’est confirmée à ce stade.",
            at=f["outcome_at"], cta=["Suivre ma candidature", "/espace/suivi"], todo=False, rdv=False)
    if f["decision"]:
        ok = f["decision"] == "validated"
        add(id=f"decision-{f['decision']}", icon="check" if ok else "msg", kind="Confirmation" if ok else "Information à compléter",
            title="Votre orientation a été validée" if ok else "Votre orientation est à ajuster",
            body=("L’équipe a validé l’orientation proposée. L’inscription finale suit les formalités de l’établissement."
                  if ok else (f["decision_note"] or "Un échange avec le conseiller permettra d’ajuster la proposition.")),
            at=f["decided_at"], cta=["Suivre ma candidature", "/espace/suivi"], todo=not ok, rdv=False)
    out.sort(key=lambda n: n["at"] or "", reverse=True)
    return out


def _fmt(iso: str) -> str:
    d = datetime.fromisoformat(iso).astimezone(TUNIS)
    days = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
    months = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
    return f"{days[d.weekday()].capitalize()} {d.day} {months[d.month - 1]} à {d:%H:%M}"


@router.get("")
def my_file(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return build(db, user)


@router.get("/notifications")
def my_notifications(user: User = Depends(current_user), db: Session = Depends(get_db)):
    d = build(db, user)
    st = _settings(db, user)
    read = set((st.data or {}).get("read") or [])
    prefs = {**DEFAULT_PREFS, **((st.data or {}).get("prefs") or {})}
    db.commit()
    items = [{**n, "read": n["id"] in read} for n in notifications(d)]
    return {"reference": d.get("reference"), "email": user.email, "phone": user.profile.phone if user.profile else None,
            "items": items, "prefs": prefs, "unread": sum(1 for n in items if not n["read"])}


class ReadIn(BaseModel):
    ids: list[str] = Field(max_length=200)


@router.post("/notifications/read")
def mark_read(body: ReadIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    st = _settings(db, user)
    data = dict(st.data or {})
    data["read"] = sorted(set(data.get("read") or []) | set(body.ids))[-500:]
    st.data = data
    db.commit()
    return {"read": data["read"]}


class PrefsIn(BaseModel):
    prefs: dict[str, bool]


@router.put("/notifications/preferences")
def save_prefs(body: PrefsIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    st = _settings(db, user)
    data = dict(st.data or {})
    data["prefs"] = {k: bool(v) for k, v in body.prefs.items() if k in DEFAULT_PREFS}
    st.data = data
    db.commit()
    return {**DEFAULT_PREFS, **data["prefs"]}


class ReportIn(BaseModel):
    kind: str = Field(min_length=2, max_length=64)
    message: str = Field(min_length=2, max_length=1000)


@router.post("/reports", status_code=201)
def report_unavailable(body: ReportIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The candidate tells the team a requested document is not available yet (visible in the file history for the team)."""
    pre = db.scalars(select(PreRegistration).where(PreRegistration.user_id == user.id).order_by(PreRegistration.id.desc())).first()
    prog = db.get(Program, pre.program_id) if pre else None
    log(db, user, "document_unavailable", f"Pièce indisponible signalée · {body.kind} · « {body.message[:300]} »",
        institution=prog.institution.value if prog else None, pre_id=pre.id if pre else None)
    db.commit()
    return {"ok": True}
