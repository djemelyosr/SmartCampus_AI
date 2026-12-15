"""Pre-registration of a candidate (SA-74): create a draft, change it, check the mandatory fields, then submit it.

A pre-registration starts as a draft (`draft`). The candidate's information lives in their profile (PUT /auth/me/profile);
the draft holds the chosen formation and can be changed until it is submitted. Submitting checks the mandatory fields
server side (the same ones as the form) and moves the request to `submitted`; it can no longer be edited after that.
"""

import re

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.db.session import get_db
from app.models.models import PreRegistration, PreRegStatus, Program, User
from app.services.audit import log
from app.schemas.schemas import PreRegIn, PreRegOut, PreRegUpdate

router = APIRouter(prefix="/preinscriptions", tags=["preinscriptions"])

# Mandatory before submitting: the fields marked * in the pre-registration form, plus the school level and the consent.
REQUIRED = (
    ("first_name", "Prénom"),
    ("last_name", "Nom"),
    ("phone", "Téléphone"),
    ("school_level", "Niveau scolaire"),
    ("city", "Ville"),
    ("birth", "Date de naissance"),
    ("consent_given", "Consentement au traitement des données"),
    ("program", "Formation choisie (active)"),
)


@router.post("", response_model=PreRegOut, status_code=201)
def create(body: PreRegIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    program = db.get(Program, body.program_id)
    if not program:
        raise HTTPException(404, "Program not found")
    if not (user.profile and user.profile.consent_given):
        raise HTTPException(400, "Consent required before pre-registration")
    pre = PreRegistration(user_id=user.id, program_id=body.program_id)
    db.add(pre)
    db.flush()
    log(db, user, "preinscription_created", f"Pré-inscription reçue · {program.name}, {program.institution.value}",
        institution=program.institution.value, pre_id=pre.id, target=("preinscription", pre.id))
    db.commit()
    return pre


@router.get("", response_model=list[PreRegOut])
def mine(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return db.scalars(select(PreRegistration).where(PreRegistration.user_id == user.id)).all()


def _own(db: Session, pre_id: int, user: User) -> PreRegistration:
    pre = db.get(PreRegistration, pre_id)
    if not pre or pre.user_id != user.id:
        raise HTTPException(404, "Pré-inscription introuvable")
    return pre


def _missing(db: Session, user: User, pre: PreRegistration) -> list[dict]:
    """Mandatory fields still empty or invalid, as [{"field", "label"}]."""
    p = user.profile
    c = (p.constraints or {}) if p else {}
    names = (user.full_name or "").split()
    phone_digits = re.sub(r"\D", "", (p.phone or "") if p else "")
    program = db.get(Program, pre.program_id)
    ok = {
        "first_name": len(names) >= 1,
        "last_name": len(names) >= 2,
        "phone": len(phone_digits) >= 8,  # a Tunisian number has 8 digits (more with the +216 prefix)
        "school_level": bool(p and (p.school_level or "").strip()),
        "city": bool(str(c.get("city") or "").strip()),
        "birth": bool(str(c.get("birth") or "").strip()),
        "consent_given": bool(p and p.consent_given),
        "program": bool(program and program.active),
    }
    return [{"field": f, "label": label} for f, label in REQUIRED if not ok[f]]


@router.patch("/{pre_id}", response_model=PreRegOut)
def update_draft(pre_id: int, body: PreRegUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Change the formation of a draft. A submitted request can no longer be changed."""
    pre = _own(db, pre_id, user)
    if pre.status != PreRegStatus.draft:
        raise HTTPException(409, "Cette demande a déjà été soumise : elle ne peut plus être modifiée")
    program = db.get(Program, body.program_id)
    if not program or not program.active:
        raise HTTPException(404, "Formation introuvable ou fermée")
    pre.program_id = program.id
    log(db, user, "preinscription_updated", f"Brouillon de pré-inscription modifié · {program.name}, {program.institution.value}",
        institution=program.institution.value, pre_id=pre.id, target=("preinscription", pre.id))
    db.commit()
    return pre


@router.get("/{pre_id}/check")
def check(pre_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """What is still missing before the request can be submitted (the form can show it)."""
    pre = _own(db, pre_id, user)
    missing = _missing(db, user, pre)
    return {"id": pre.id, "status": pre.status.value, "ready": not missing and pre.status == PreRegStatus.draft, "missing": missing}


@router.post("/{pre_id}/submit", response_model=PreRegOut)
def submit(pre_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Submit the draft once every mandatory field is filled in; it then goes to the admissions team."""
    pre = _own(db, pre_id, user)
    if pre.status != PreRegStatus.draft:
        raise HTTPException(409, "Cette demande a déjà été soumise")
    missing = _missing(db, user, pre)
    if missing:
        raise HTTPException(422, {"message": "Champs obligatoires manquants", "missing": missing})
    pre.status = PreRegStatus.submitted
    program = db.get(Program, pre.program_id)
    log(db, user, "preinscription_submitted", f"Pré-inscription soumise · {program.name}, {program.institution.value}",
        institution=program.institution.value, pre_id=pre.id, target=("preinscription", pre.id))
    db.commit()
    return pre
