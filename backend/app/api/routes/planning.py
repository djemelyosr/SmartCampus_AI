"""Interview planning for the team (/equipe/planning): calendar of the week, candidates to plan, invitations, rescheduling.

Interviewers see both institutions; an academic head only sees and plans the candidates of their institution. Nothing is
imposed on the candidate: the team *proposes* (status `proposed`), the candidate accepts or declines from their space; a
rescheduling keeps the current appointment until the candidate accepts the new slot.
"""

from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.api.routes.appointments import ACTIVE, SLOT_MINUTES, SLOT_TIMES, TUNIS, _db_utc, _utc, flush_or_taken
from app.db.session import get_db
from app.models.models import Appointment, AvailableSlot, Institution, PreRegistration, PreRegStatus, Program, Role, User
from app.services.audit import log
from app.services.slots import grid, in_grid, is_open, open_slots, overrides, period, well_formed

router = APIRouter(prefix="/planning", tags=["planning"])
TEAM = (Role.interviewer, Role.iit_head, Role.isb_head)
team_only = require_roles(*TEAM)
MODES = ("Visioconférence", "Sur site", "Téléphone")
TO_PLAN = (PreRegStatus.draft, PreRegStatus.submitted, PreRegStatus.qcm_pending)  # pre-registered, no interview yet


def _scope(user: User) -> str | None:
    return {Role.iit_head: "IIT", Role.isb_head: "ISB"}.get(user.role)


def _ref(pre: PreRegistration) -> str:
    return f"SC-{pre.created_at.year if pre.created_at else 2026}-{pre.id:04d}"


def _name(u: User | None) -> str | None:
    return (u.full_name or u.email) if u else None


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _check_slot(db: Session, at_utc: datetime) -> None:
    if not is_open(db, at_utc):
        raise HTTPException(422, "Créneau invalide (ce créneau n’est pas ouvert au planning)")
    if at_utc <= datetime.now(timezone.utc):
        raise HTTPException(422, "Ce créneau est passé")


def _taken_by(db: Session, at_utc: datetime, interviewer_id: int | None) -> bool:
    """A slot is taken for an interviewer who already has an active appointment then (or for everyone when unassigned)."""
    rows = db.scalars(select(Appointment).where(Appointment.status.in_(ACTIVE))).all()
    return any(_db_utc(r.scheduled_at) == at_utc and (interviewer_id is None or r.interviewer_id in (None, interviewer_id)) for r in rows)


def _interviewer(db: Session, interviewer_id: int | None) -> User | None:
    if interviewer_id is None:
        return None
    u = db.get(User, interviewer_id)
    if not u or u.role != Role.interviewer or not u.is_active or u.is_blocked:
        raise HTTPException(422, "Conseiller inconnu ou inactif")
    return u


def _pre_in_scope(db: Session, pre_id: int, user: User) -> tuple[PreRegistration, Program, User]:
    pre = db.get(PreRegistration, pre_id)
    prog = db.get(Program, pre.program_id) if pre else None
    cand = db.get(User, pre.user_id) if pre else None
    if not pre or not prog or not cand or (_scope(user) and prog.institution.value != _scope(user)):
        raise HTTPException(404, "Dossier introuvable")
    return pre, prog, cand


def _row(db: Session, a: Appointment, pre: PreRegistration, prog: Program, cand: User) -> dict:
    start = _db_utc(a.scheduled_at)
    return {
        "id": a.id, "pre_registration_id": pre.id, "reference": _ref(pre), "candidate": _name(cand),
        "program": prog.name, "institution": prog.institution.value,
        "interviewer": {"id": a.interviewer_id, "name": _name(db.get(User, a.interviewer_id))} if a.interviewer_id else None,
        "scheduled_at": start.isoformat(), "ends_at": (start + timedelta(minutes=SLOT_MINUTES)).isoformat(),
        "status": a.status, "mode": a.mode or MODES[0], "notes": a.notes, "reschedule_of_id": a.reschedule_of_id,
    }


@router.get("/interviewers")
def interviewers(user: User = Depends(team_only), db: Session = Depends(get_db)):
    rows = db.scalars(select(User).where(User.role == Role.interviewer, User.is_active.is_(True)).order_by(User.full_name)).all()
    return [{"id": u.id, "name": _name(u)} for u in rows if not u.is_blocked]


@router.get("")
def week(
    start: date | None = None,
    days: int = Query(5, ge=1, le=14),
    institution: Institution | None = None,
    interviewer_id: int | None = None,
    status: str | None = Query(None, pattern="^(proposed|confirmed|free)$"),
    user: User = Depends(team_only),
    db: Session = Depends(get_db),
):
    """Calendar of a week (Mon-Fri by default) with the appointments, the free slots and the candidates still to plan."""
    first = _monday(start or datetime.now(TUNIS).date())
    last = first + timedelta(days=days)
    lo = datetime.combine(first, datetime.min.time(), tzinfo=TUNIS).astimezone(timezone.utc)
    hi = datetime.combine(last, datetime.min.time(), tzinfo=TUNIS).astimezone(timezone.utc)
    scope = _scope(user)
    inst = institution.value if institution else None
    if scope and inst and inst != scope:
        inst = "__none__"  # a head asking for the other institution sees nothing
    inst = inst or scope

    appts, busy = [], set()
    for a in db.scalars(select(Appointment).where(Appointment.status.in_(ACTIVE)).order_by(Appointment.scheduled_at)).all():
        at = _db_utc(a.scheduled_at)
        if not (lo <= at < hi):
            continue
        busy.add(at)
        pre = db.get(PreRegistration, a.pre_registration_id)
        prog = db.get(Program, pre.program_id) if pre else None
        cand = db.get(User, pre.user_id) if pre else None
        if not pre or not prog or not cand:
            continue
        if inst and prog.institution.value != inst:
            continue
        if interviewer_id is not None and a.interviewer_id != interviewer_id:
            continue
        if status and status != a.status:
            continue
        appts.append(_row(db, a, pre, prog, cand))

    now = datetime.now(timezone.utc)
    slots = [{"slot": at.astimezone(TUNIS).isoformat(), "free": at not in busy and at > now} for at in open_slots(db, first, days)]

    queue = []
    for pre in db.scalars(select(PreRegistration).where(PreRegistration.status.in_(TO_PLAN)).order_by(PreRegistration.id)).all():
        prog, cand = db.get(Program, pre.program_id), db.get(User, pre.user_id)
        if not prog or not cand or (inst and prog.institution.value != inst):
            continue
        if db.scalars(select(Appointment.id).where(Appointment.pre_registration_id == pre.id, Appointment.status.in_(ACTIVE))).first():
            continue
        queue.append({"pre_registration_id": pre.id, "reference": _ref(pre), "candidate": _name(cand), "program": prog.name,
                      "institution": prog.institution.value, "status": pre.status.value})

    return {
        "start": first.isoformat(), "end": (last - timedelta(days=1)).isoformat(), "timezone": "Africa/Tunis (UTC+1)",
        "slot_minutes": SLOT_MINUTES, "slot_times": [t.strftime("%H:%M") for t in SLOT_TIMES],
        "appointments": appts, "slots": [] if status in ("proposed", "confirmed") else slots, "queue": queue,
        "modes": list(MODES),
    }


# ---- SA-75: slots registered by the team (declared before /{appointment_id} so that "slots" is not read as an id) ----

class SlotIn(BaseModel):
    slot: datetime  # ISO 8601; a naive value is read as Tunis time


def _booked(db: Session, at_utc: datetime) -> bool:
    rows = db.scalars(select(Appointment.scheduled_at).where(Appointment.status.in_(ACTIVE))).all()
    return any(_db_utc(r) == at_utc for r in rows)


def _slot_view(at_utc: datetime, row: AvailableSlot | None, booked: bool) -> dict:
    return {"slot": at_utc.astimezone(TUNIS).isoformat(), "ends_at": (at_utc + timedelta(minutes=SLOT_MINUTES)).astimezone(TUNIS).isoformat(),
            "open": row.is_open if row else True, "source": "team" if row else "grid", "in_grid": in_grid(at_utc), "booked": booked}


def _set_slot(db: Session, at_utc: datetime, is_open_: bool, user: User) -> AvailableSlot:
    row = overrides(db, at_utc, at_utc + timedelta(seconds=1)).get(at_utc)
    if row:
        row.is_open, row.set_by_id = is_open_, user.id
    else:
        row = AvailableSlot(starts_at=at_utc, is_open=is_open_, set_by_id=user.id)
        db.add(row)
    try:
        db.flush()
    except IntegrityError:  # the same slot was changed by someone else at the same moment
        db.rollback()
        raise HTTPException(409, "Ce créneau vient d’être modifié : rechargez le planning")
    return row


@router.get("/slots")
def list_slots(start: date | None = None, days: int = Query(7, ge=1, le=31), user: User = Depends(team_only), db: Session = Depends(get_db)):
    """Slots of the period with their state: open or closed, from the default grid or registered by the team, booked or not."""
    first = start or datetime.now(TUNIS).date()
    ov = overrides(db, *period(first, days))
    booked = {_db_utc(r) for r in db.scalars(select(Appointment.scheduled_at).where(Appointment.status.in_(ACTIVE))).all()}
    return {"timezone": "Africa/Tunis (UTC+1)", "slot_minutes": SLOT_MINUTES, "default_times": [t.strftime("%H:%M") for t in SLOT_TIMES],
            "slots": [_slot_view(at, ov.get(at), at in booked) for at in sorted(grid(first, days) | set(ov))]}


@router.post("/slots", status_code=201)
def open_slot(body: SlotIn, user: User = Depends(team_only), db: Session = Depends(get_db)):
    """Register an available slot (extra hour, Saturday...) or re-open a closed one. Candidates see it at once."""
    at = _utc(body.slot)
    if not well_formed(at):
        raise HTTPException(422, "Créneau invalide : début à l’heure pile ou à la demi-heure, entre 08:00 et 18:00 (heure de Tunis)")
    if at <= datetime.now(timezone.utc):
        raise HTTPException(422, "Ce créneau est passé")
    if is_open(db, at):
        raise HTTPException(409, "Ce créneau est déjà ouvert")
    row = _set_slot(db, at, True, user)
    log(db, user, "slot_opened", f"Créneau d’entretien ouvert · {at.astimezone(TUNIS):%d/%m/%Y %H:%M}", target=("available_slot", row.id))
    db.commit()
    return _slot_view(at, row, False)


@router.delete("/slots")
def close_slot(slot: datetime, user: User = Depends(team_only), db: Session = Depends(get_db)):
    """Close a slot (bank holiday, absence...). Refused while an appointment holds it: cancel or reschedule it first."""
    at = _utc(slot)
    if not is_open(db, at):
        raise HTTPException(409, "Ce créneau est déjà fermé")
    if _booked(db, at):
        raise HTTPException(409, "Ce créneau est réservé : annulez ou replanifiez le rendez-vous avant de le fermer")
    row = _set_slot(db, at, False, user)
    log(db, user, "slot_closed", f"Créneau d’entretien fermé · {at.astimezone(TUNIS):%d/%m/%Y %H:%M}", target=("available_slot", row.id))
    db.commit()
    return _slot_view(at, row, False)


class InviteIn(BaseModel):
    pre_registration_id: int
    slot: datetime
    interviewer_id: int | None = None
    mode: str = Field("Visioconférence", pattern="^(Visioconférence|Sur site|Téléphone)$")
    notes: str | None = Field(None, max_length=500)


@router.post("/invitations", status_code=201)
def invite(body: InviteIn, user: User = Depends(team_only), db: Session = Depends(get_db)):
    """Propose an interview slot to a pre-registered candidate (they confirm it from their space)."""
    pre, prog, cand = _pre_in_scope(db, body.pre_registration_id, user)
    who = _interviewer(db, body.interviewer_id)
    at = _utc(body.slot)
    _check_slot(db, at)
    if db.scalars(select(Appointment.id).where(Appointment.pre_registration_id == pre.id, Appointment.status.in_(ACTIVE))).first():
        raise HTTPException(409, "Ce candidat a déjà un rendez-vous : proposez plutôt une replanification")
    if _taken_by(db, at, who.id if who else None):
        raise HTTPException(409, "Ce créneau n’est plus disponible")
    a = Appointment(pre_registration_id=pre.id, scheduled_at=at, status="proposed", mode=body.mode,
                    interviewer_id=who.id if who else None, notes=body.notes)
    db.add(a)
    flush_or_taken(db)
    log(db, user, "appointment_proposed", f"Entretien proposé à {_name(cand)} · {at.astimezone(TUNIS):%d/%m/%Y %H:%M} · {body.mode}",
        institution=prog.institution.value, pre_id=pre.id, target=("appointment", a.id))
    db.commit()
    return _row(db, a, pre, prog, cand)


class RescheduleIn(BaseModel):
    slot: datetime
    reason: str = Field(min_length=2, max_length=200)
    interviewer_id: int | None = None
    mode: str | None = Field(None, pattern="^(Visioconférence|Sur site|Téléphone)$")


def _appt_in_scope(db: Session, appointment_id: int, user: User):
    a = db.get(Appointment, appointment_id)
    if not a:
        raise HTTPException(404, "Rendez-vous introuvable")
    pre, prog, cand = _pre_in_scope(db, a.pre_registration_id, user)
    return a, pre, prog, cand


@router.post("/{appointment_id}/reschedule", status_code=201)
def reschedule(appointment_id: int, body: RescheduleIn, user: User = Depends(team_only), db: Session = Depends(get_db)):
    """Propose a new slot; the current appointment is kept until the candidate accepts."""
    a, pre, prog, cand = _appt_in_scope(db, appointment_id, user)
    if a.status != "confirmed":
        raise HTTPException(409, "Seul un rendez-vous confirmé peut être replanifié")
    if db.scalars(select(Appointment.id).where(Appointment.reschedule_of_id == a.id, Appointment.status == "proposed")).first():
        raise HTTPException(409, "Une replanification attend déjà la réponse du candidat")
    who = _interviewer(db, body.interviewer_id) if body.interviewer_id is not None else (db.get(User, a.interviewer_id) if a.interviewer_id else None)
    at = _utc(body.slot)
    _check_slot(db, at)
    if at == _db_utc(a.scheduled_at) or _taken_by(db, at, who.id if who else None):
        raise HTTPException(409, "Ce créneau n’est plus disponible")
    new = Appointment(pre_registration_id=pre.id, scheduled_at=at, status="proposed", mode=body.mode or a.mode,
                      interviewer_id=who.id if who else None, notes=f"Replanification · {body.reason}", reschedule_of_id=a.id)
    db.add(new)
    flush_or_taken(db)
    log(db, user, "appointment_rescheduling", f"Replanification proposée à {_name(cand)} · {at.astimezone(TUNIS):%d/%m/%Y %H:%M} · {body.reason}",
        institution=prog.institution.value, pre_id=pre.id, target=("appointment", new.id))
    db.commit()
    return _row(db, new, pre, prog, cand)


@router.delete("/{appointment_id}")
def cancel(appointment_id: int, user: User = Depends(team_only), db: Session = Depends(get_db)):
    """Withdraw a proposal or cancel an appointment (the candidate goes back to the list to plan)."""
    a, pre, prog, cand = _appt_in_scope(db, appointment_id, user)
    if a.status not in ACTIVE:
        raise HTTPException(409, "Rendez-vous déjà annulé")
    a.status = "cancelled"
    for p in db.scalars(select(Appointment).where(Appointment.reschedule_of_id == a.id, Appointment.status == "proposed")).all():
        p.status = "cancelled"
    if not db.scalars(select(Appointment.id).where(Appointment.pre_registration_id == pre.id, Appointment.status.in_(ACTIVE))).first():
        if pre.status == PreRegStatus.interview_scheduled:
            pre.status = PreRegStatus.qcm_pending
    log(db, user, "appointment_withdrawn", f"Rendez-vous annulé par l’équipe · {_name(cand)}", institution=prog.institution.value,
        pre_id=pre.id, target=("appointment", a.id))
    db.commit()
    return _row(db, a, pre, prog, cand)
