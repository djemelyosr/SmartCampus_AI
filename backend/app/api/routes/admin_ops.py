"""Administration console data: activity log, campaign and assistant settings, live supervision of the assistant and of
the official sources it answers from. Everything is read from the database (no demo data)."""

from collections import Counter
from datetime import date, datetime, timezone
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.config import settings
from app.db.session import get_db
from app.models.catalog import AdmissionCondition, Fee, PaymentTerm, PublicationStatus
from app.models.models import AppSetting, AuditLog, Conversation, Message, Program, Role, User
from app.services.audit import log

router = APIRouter(prefix="/admin", tags=["admin"])
public_router = APIRouter(prefix="/campaign", tags=["campaign"])
admin_only = require_roles(Role.admin)

DEFAULTS: dict[str, dict] = {
    "campaign": {
        "name": "Campagne 2026-2027", "institutions": "IIT et ISB", "contact_email": "", "opens_on": "2026-06-01", "closes_on": "2026-09-30",
        "status": "draft", "reminder_active": True, "auto": {"reception": True, "qcm": True, "espace": True},
        "reminders": {"documents": "Après 48 heures sans nouvelle pièce", "followup": "5 jours après la première · 2 maximum",
                      "appointment": "24 heures avant · Heure de Tunis", "escalation": "Après 7 jours ou demande du candidat"},
        "templates": {"qcm": "QCM personnalisé selon la formation · 12 questions", "confirmation": "Confirmation entretien · FR",
                      "reminder": "Rappel entretien J−1 · FR", "notification": "Votre entretien a lieu bientôt",
                      "reminder_subject": "Votre entretien SmartCampus a lieu demain"},
    },
    "assistant": {
        "languages": {"fr": True, "tn": True, "arabizi": True}, "default_language": "Français · Choix candidat prioritaire",
        "style": "Clair, rassurant, non prescriptif", "depth": "Courte · Approfondir sur demande",
        "toggles": {"detect": True, "stt": True, "review_transcript": True, "keep_raw_audio": False, "justify": True, "cite": True,
                    "roles": True, "mask": True},
        "sources_scope": "Sources IIT / ISB validées uniquement", "handoff_team": "Équipe admissions IIT / ISB", "note": "",
    },
}
LOCKED = {"assistant": {"toggles": {"keep_raw_audio": False}}}  # never stored: raw audio is not kept


def _iso(dt: datetime | None) -> str | None:
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).isoformat() if dt else None


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        if k in base:
            out[k] = _merge(base[k], v) if isinstance(base[k], dict) and isinstance(v, dict) else v
    return out


# --- activity log -------------------------------------------------------------------------------------------------------
@router.get("/audit")
def audit(
    category: str | None = Query(None, pattern="^(dossier|rights|catalogue|agent|account)$"),
    q: str = "",
    institution: str | None = Query(None, pattern="^(IIT|ISB)$"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    _: User = Depends(admin_only),
    db: Session = Depends(get_db),
):
    stmt = select(AuditLog)
    if category:
        stmt = stmt.where(AuditLog.category == category)
    if institution:
        stmt = stmt.where(AuditLog.institution == institution)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(AuditLog.summary.ilike(like), AuditLog.actor_label.ilike(like), AuditLog.action.ilike(like)))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(AuditLog.at.desc(), AuditLog.id.desc()).offset(offset).limit(limit)).all()
    counts = dict(db.execute(select(AuditLog.category, func.count()).group_by(AuditLog.category)).all())
    return {
        "total": total, "counts": counts,
        "items": [{"id": r.id, "at": _iso(r.at), "actor": r.actor_label, "action": r.action, "category": r.category, "summary": r.summary,
                   "institution": r.institution, "pre_registration_id": r.pre_registration_id, "target_type": r.target_type,
                   "target_id": r.target_id, "detail": r.detail or {}} for r in rows],
    }


# --- settings (campaign, assistant) -------------------------------------------------------------------------------------
@router.get("/settings/{key}")
def get_setting(key: str, _: User = Depends(admin_only), db: Session = Depends(get_db)):
    if key not in DEFAULTS:
        raise HTTPException(404, "Unknown settings")
    row = db.get(AppSetting, key)
    value = _merge(DEFAULTS[key], row.value if row else {})
    value = _merge(value, LOCKED.get(key, {}))
    return {"key": key, "value": value, "saved": row is not None, "updated_at": _iso(row.updated_at) if row else None,
            "updated_by": (lambda u: (u.full_name or u.email) if u else None)(db.get(User, row.updated_by_id) if row and row.updated_by_id else None)}


class SettingIn(BaseModel):
    value: dict


@router.put("/settings/{key}")
def put_setting(key: str, body: SettingIn, me: User = Depends(admin_only), db: Session = Depends(get_db)):
    if key not in DEFAULTS:
        raise HTTPException(404, "Unknown settings")
    value = _merge(_merge(DEFAULTS[key], body.value), LOCKED.get(key, {}))
    if key == "campaign":
        try:
            if date.fromisoformat(value["closes_on"]) < date.fromisoformat(value["opens_on"]):
                raise HTTPException(422, "La clôture doit être après l’ouverture")
        except ValueError:
            raise HTTPException(422, "Dates au format AAAA-MM-JJ")
    row = db.get(AppSetting, key) or AppSetting(key=key)
    row.value, row.updated_at, row.updated_by_id = value, datetime.now(timezone.utc), me.id
    db.add(row)
    label = {"campaign": "Paramètres de campagne", "assistant": "Paramètres de l’assistant"}[key]
    log(db, me, f"settings_{key}", f"{label} enregistrés", category="rights")
    db.commit()
    return get_setting(key, me, db)


# --- assistant supervision ----------------------------------------------------------------------------------------------
@router.get("/assistant")
def assistant(_: User = Depends(admin_only), db: Session = Depends(get_db)):
    """Live state of the assistant: model in use (no secret), usage of the last messages, handoffs, languages, sources cited."""
    msgs = db.scalars(select(Message).where(Message.role == "assistant").order_by(Message.id.desc()).limit(2000)).all()
    metas = [m.meta or {} for m in msgs]
    llm = [m.get("llm") or {} for m in metas]
    langs = Counter(c.language or "?" for c in db.scalars(select(Conversation)).all())
    actions = Counter(str(m.get("action") or "autre") for m in metas)
    handoffs = db.scalars(select(AuditLog).where(AuditLog.action == "handoff").order_by(AuditLog.at.desc()).limit(10)).all()
    host = urlparse(settings.llm_base_url).hostname or ""
    return {
        "model": {"enabled": settings.llm_enabled, "name": settings.llm_model, "host": host,
                  "languages": [x.strip() for x in settings.llm_languages.split(",") if x.strip()], "timeout_s": settings.llm_timeout_seconds},
        "memory": {"ttl_minutes": settings.session_ttl_minutes, "max_age_minutes": settings.session_max_age_minutes,
                   "max_turns": settings.session_max_turns},
        "usage": {"messages": len(msgs), "llm_used": sum(1 for x in llm if x.get("used")),
                  "llm_fallback": sum(1 for x in llm if x.get("fallback")), "with_sources": sum(1 for m in metas if m.get("sources")),
                  "handoffs": sum(1 for m in metas if m.get("handoff"))},
        "languages": dict(langs), "top_actions": actions.most_common(8),
        "recent_handoffs": [{"at": _iso(h.at), "summary": h.summary, "actor": h.actor_label} for h in handoffs],
    }


# --- official sources the assistant answers from -------------------------------------------------------------------------
@router.get("/sources")
def sources(_: User = Depends(admin_only), db: Session = Depends(get_db)):
    """The assistant's corpus is the catalogue itself (formations) and the official information (fees, payment terms,
    admission conditions) — only what is active, published and valid today reaches candidates."""
    today = date.today()
    out = []
    for p in db.scalars(select(Program).order_by(Program.institution, Program.name)).all():
        items = {}
        for label, model in (("Frais", Fee), ("Modalités de paiement", PaymentTerm), ("Conditions d’admission", AdmissionCondition)):
            rows = db.scalars(select(model).where(model.program_id == p.id)).all()
            items[label] = {"total": len(rows), "official": sum(1 for r in rows if r.active and r.status == PublicationStatus.published and r.in_validity(today)),
                            "draft": sum(1 for r in rows if r.status == PublicationStatus.draft),
                            "expired": sum(1 for r in rows if r.valid_until is not None and r.valid_until < today)}
        out.append({"id": p.id, "name": p.name, "institution": p.institution.value, "level": p.level.value, "active": p.active,
                    "has_description": bool((p.description or "").strip()), "has_admission_text": bool((p.admission_requirements or "").strip()),
                    "items": items})
    return {"programs": out, "as_of": today.isoformat()}


@public_router.get("")
def current_campaign(db: Session = Depends(get_db)):
    """Public part of the campaign settings (name, dates, institutions), shown to candidates."""
    row = db.get(AppSetting, "campaign")
    v = _merge(DEFAULTS["campaign"], row.value if row else {})
    return {k: v[k] for k in ("name", "institutions", "opens_on", "closes_on", "status", "contact_email")}
