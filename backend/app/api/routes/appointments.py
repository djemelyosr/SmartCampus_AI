from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.db.session import get_db
from app.models.models import Appointment, PreRegistration, PreRegStatus, User
from app.services.audit import log
from app.services.slots import SLOT_MINUTES, SLOT_TIMES, TUNIS, as_utc, db_utc, is_open, open_slots  # noqa: F401 (re-exported)

router = APIRouter(prefix="/appointments", tags=["appointments"])

ACTIVE = ("proposed", "confirmed")


class BookIn(BaseModel):
    slot: datetime  # ISO 8601, timezone-aware recommended (naive = Tunis time)


class AppointmentOut(BaseModel):
    id: int
    scheduled_at: datetime
    ends_at: datetime
    status: str
    mode: str = "Visioconférence"
    interviewer: str | None = None
    notes: str | None = None
    reschedule_of_id: int | None = None
    proposed_by_team: bool = False  # waiting for the candidate's answer (invitation or rescheduling)


_utc = as_utc  # kept for the modules that import these names from here
_db_utc = db_utc


def _out(a: Appointment, db: Session | None = None) -> AppointmentOut:
    start = _db_utc(a.scheduled_at)
    who = db.get(User, a.interviewer_id) if (db is not None and a.interviewer_id) else None
    return AppointmentOut(id=a.id, scheduled_at=start, ends_at=start + timedelta(minutes=SLOT_MINUTES), status=a.status,
                          mode=a.mode or "Visioconférence", interviewer=(who.full_name or who.email) if who else None,
                          notes=a.notes, reschedule_of_id=a.reschedule_of_id, proposed_by_team=a.status == "proposed")


def _taken(db: Session) -> set[datetime]:
    rows = db.scalars(select(Appointment).where(Appointment.status.in_(ACTIVE))).all()
    return {_db_utc(r.scheduled_at) for r in rows}


@router.get("/slots")
def slots(start: date | None = None, days: int = 7, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Open 30-min slots of the period (default grid adjusted by the team), Tunis time; past and taken ones are not available."""
    days = max(1, min(days, 21))
    first = start or datetime.now(TUNIS).date()
    taken, now = _taken(db), datetime.now(timezone.utc)
    return [{"slot": at.astimezone(TUNIS).isoformat(), "available": at > now and at not in taken} for at in open_slots(db, first, days)]


@router.get("/me", response_model=list[AppointmentOut])
def mine(user: User = Depends(current_user), db: Session = Depends(get_db)):
    pre_ids = db.scalars(select(PreRegistration.id).where(PreRegistration.user_id == user.id)).all()
    if not pre_ids:
        return []
    rows = db.scalars(select(Appointment).where(Appointment.pre_registration_id.in_(pre_ids)).order_by(Appointment.id.desc())).all()
    return [_out(a, db) for a in rows]


@router.post("", response_model=AppointmentOut, status_code=201)
def book(body: BookIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    pre = db.scalars(select(PreRegistration).where(PreRegistration.user_id == user.id).order_by(PreRegistration.id.desc())).first()
    if not pre:
        raise HTTPException(409, "Une pré-inscription est nécessaire avant de réserver un entretien")
    at = _utc(body.slot)
    if not is_open(db, at):
        raise HTTPException(422, "Créneau invalide")
    if at <= datetime.now(timezone.utc):
        raise HTTPException(422, "Ce créneau est passé")
    if at in _taken(db):
        raise HTTPException(409, "Ce créneau n’est plus disponible")
    existing = db.scalars(select(Appointment).where(Appointment.pre_registration_id == pre.id, Appointment.status.in_(ACTIVE))).first()
    if existing:
        raise HTTPException(409, "Un rendez-vous est déjà réservé : annulez-le avant d’en choisir un autre")
    a = Appointment(pre_registration_id=pre.id, scheduled_at=at, status="confirmed")
    db.add(a)
    pre.status = PreRegStatus.interview_scheduled
    flush_or_taken(db)
    log(db, user, "appointment_booked", f"Entretien réservé par le candidat · {_when(at)}", pre_id=pre.id, target=("appointment", a.id))
    db.commit()
    return _out(a, db)


@router.delete("/{appointment_id}", response_model=AppointmentOut)
def cancel(appointment_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    a = db.get(Appointment, appointment_id)
    pre = db.get(PreRegistration, a.pre_registration_id) if a else None
    if not a or not pre or pre.user_id != user.id:
        raise HTTPException(404, "Rendez-vous introuvable")
    if a.status not in ACTIVE:
        raise HTTPException(409, "Rendez-vous déjà annulé")
    a.status = "cancelled"
    for p in db.scalars(select(Appointment).where(Appointment.reschedule_of_id == a.id, Appointment.status == "proposed")).all():
        p.status = "cancelled"  # a rescheduling proposal has no object any more
    if not _active_left(db, pre.id):
        pre.status = PreRegStatus.qcm_pending
    log(db, user, "appointment_cancelled", f"Entretien annulé par le candidat · {_when(_db_utc(a.scheduled_at))}", pre_id=pre.id, target=("appointment", a.id))
    db.commit()
    return _out(a, db)


def flush_or_taken(db: Session) -> None:
    """Write the new appointment; if another request booked the same slot in the meantime, the unique index refuses it."""
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Ce créneau n’est plus disponible")


def _when(at: datetime) -> str:
    return at.astimezone(TUNIS).strftime("%d/%m/%Y %H:%M")


def _active_left(db: Session, pre_id: int) -> bool:
    return db.scalars(select(Appointment.id).where(Appointment.pre_registration_id == pre_id, Appointment.status.in_(ACTIVE))).first() is not None


def _own_proposal(db: Session, appointment_id: int, user: User) -> tuple[Appointment, PreRegistration]:
    a = db.get(Appointment, appointment_id)
    pre = db.get(PreRegistration, a.pre_registration_id) if a else None
    if not a or not pre or pre.user_id != user.id:
        raise HTTPException(404, "Rendez-vous introuvable")
    if a.status != "proposed":
        raise HTTPException(409, "Ce rendez-vous n’attend pas de réponse")
    return a, pre


@router.post("/{appointment_id}/accept", response_model=AppointmentOut)
def accept(appointment_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The candidate accepts an invitation or a rescheduling proposed by the team (the replaced slot is then released)."""
    a, pre = _own_proposal(db, appointment_id, user)
    if _db_utc(a.scheduled_at) <= datetime.now(timezone.utc):
        raise HTTPException(409, "Ce créneau est passé : demandez un autre créneau à l’équipe")
    if a.reschedule_of_id:
        old = db.get(Appointment, a.reschedule_of_id)
        if old and old.status in ACTIVE:
            old.status = "cancelled"
    a.status = "confirmed"
    pre.status = PreRegStatus.interview_scheduled
    log(db, user, "appointment_accepted", f"Entretien accepté par le candidat · {_when(_db_utc(a.scheduled_at))}", pre_id=pre.id, target=("appointment", a.id))
    db.commit()
    return _out(a, db)


@router.post("/{appointment_id}/decline", response_model=AppointmentOut)
def decline(appointment_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The candidate refuses a proposal: a refused rescheduling keeps the current appointment."""
    a, pre = _own_proposal(db, appointment_id, user)
    a.status = "cancelled"
    if not _active_left(db, pre.id):
        pre.status = PreRegStatus.qcm_pending
    log(db, user, "appointment_declined", f"Proposition d’entretien refusée par le candidat · {_when(_db_utc(a.scheduled_at))}", pre_id=pre.id, target=("appointment", a.id))
    db.commit()
    return _out(a, db)
