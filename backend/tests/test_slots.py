"""SA-75 - slots registered by the team (/api/planning/slots) and slot blocking enforced by the database."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError

import test_planning as tp  # module import: its tests are not collected twice
from app.api.routes import appointments as appt_routes
from app.api.routes.appointments import TUNIS
from app.db.session import get_db
from app.main import app as api
from app.models.models import Appointment, AuditLog, Institution, Role


def _db():
    return next(api.dependency_overrides[get_db]())


def _at(day_offset: int, hour: int, minute: int = 0) -> str:
    d = tp._next_monday() + timedelta(days=day_offset)
    return datetime(d.year, d.month, d.day, hour, minute, tzinfo=TUNIS).isoformat()


def _candidate_slots(client, h, day_offset: int) -> dict[str, bool]:
    start = (tp._next_monday() + timedelta(days=day_offset)).isoformat()
    return {s["slot"]: s["available"] for s in client.get("/api/appointments/slots", headers=h, params={"start": start, "days": 1}).json()}


def _team_slot(client, h, slot: str) -> dict:
    start = slot[:10]
    rows = client.get("/api/planning/slots", headers=h, params={"start": start, "days": 1}).json()["slots"]
    return next(r for r in rows if r["slot"] == slot)


def test_team_opens_an_extra_slot_that_a_candidate_books(client):
    prog = tp._prog(Institution.IIT, "Licence en informatique")
    cand, _ = tp._candidate(client, "ali@example.com", prog)
    iv, _ = tp._team(client, Role.interviewer, "iv@example.com")
    saturday = _at(5, 10)
    assert saturday not in _candidate_slots(client, cand, 5)  # not in the default grid

    r = client.post("/api/planning/slots", headers=iv, json={"slot": saturday})
    assert r.status_code == 201 and r.json()["open"] and r.json()["source"] == "team"
    assert _candidate_slots(client, cand, 5) == {saturday: True}

    assert client.post("/api/appointments", headers=cand, json={"slot": saturday}).status_code == 201
    assert _candidate_slots(client, cand, 5) == {saturday: False}
    assert _team_slot(client, iv, saturday)["booked"] is True


def test_team_closes_a_slot_then_reopens_it(client):
    prog = tp._prog(Institution.IIT, "Licence en informatique")
    cand, pre = tp._candidate(client, "ali@example.com", prog)
    iv, _ = tp._team(client, Role.interviewer, "iv@example.com")
    monday10 = _at(0, 10)
    assert _candidate_slots(client, cand, 0)[monday10] is True

    r = client.request("DELETE", "/api/planning/slots", headers=iv, params={"slot": monday10})
    assert r.status_code == 200 and r.json()["open"] is False
    assert monday10 not in _candidate_slots(client, cand, 0)
    assert client.post("/api/appointments", headers=cand, json={"slot": monday10}).status_code == 422
    assert client.post("/api/planning/invitations", headers=iv, json={"pre_registration_id": pre, "slot": monday10}).status_code == 422
    week = client.get("/api/planning", headers=iv, params={"start": monday10[:10]}).json()
    assert all(s["slot"] != monday10 for s in week["slots"])
    assert client.request("DELETE", "/api/planning/slots", headers=iv, params={"slot": monday10}).status_code == 409  # already closed

    assert client.post("/api/planning/slots", headers=iv, json={"slot": monday10}).status_code == 201
    assert client.post("/api/appointments", headers=cand, json={"slot": monday10}).status_code == 201

    actions = [a.action for a in _db().query(AuditLog).order_by(AuditLog.id).all()]
    assert "slot_closed" in actions and "slot_opened" in actions


def test_a_booked_slot_cannot_be_closed(client):
    prog = tp._prog(Institution.IIT, "Licence en informatique")
    cand, _ = tp._candidate(client, "ali@example.com", prog)
    iv, _ = tp._team(client, Role.interviewer, "iv@example.com")
    slot = _at(1, 9)
    assert client.post("/api/appointments", headers=cand, json={"slot": slot}).status_code == 201
    r = client.request("DELETE", "/api/planning/slots", headers=iv, params={"slot": slot})
    assert r.status_code == 409 and "réservé" in r.json()["detail"]


def test_slot_rules_and_rights(client):
    prog = tp._prog(Institution.IIT, "Licence en informatique")
    cand, _ = tp._candidate(client, "ali@example.com", prog)
    iv, _ = tp._team(client, Role.interviewer, "iv@example.com")
    post = lambda body, h=iv: client.post("/api/planning/slots", headers=h, json=body).status_code  # noqa: E731
    assert post({"slot": _at(2, 3)}) == 422  # 03:00: outside 08:00-18:00
    assert post({"slot": _at(2, 15, 15)}) == 422  # not on :00 or :30
    assert post({"slot": (datetime.now(TUNIS) - timedelta(days=2)).replace(hour=10, minute=0, second=0, microsecond=0).isoformat()}) == 422
    assert post({"slot": _at(2, 10)}) == 409  # already open (default grid)
    assert post({"slot": _at(2, 15, 30)}) == 201  # an extra half-hour slot
    assert post({"slot": _at(2, 16)}, cand) == 403  # candidates cannot register slots
    assert client.get("/api/planning/slots", headers=cand).status_code == 403


def test_database_refuses_two_active_appointments_on_one_slot(client):
    prog = tp._prog(Institution.IIT, "Licence en informatique")
    _, pre1 = tp._candidate(client, "ali@example.com", prog)
    _, pre2 = tp._candidate(client, "sana@example.com", prog)
    _, iv1 = tp._team(client, Role.interviewer, "iv1@example.com")
    _, iv2 = tp._team(client, Role.interviewer, "iv2@example.com")
    at = datetime.fromisoformat(_at(3, 14))
    db = _db()
    db.add(Appointment(pre_registration_id=pre1, scheduled_at=at, status="confirmed"))
    db.commit()
    db.add(Appointment(pre_registration_id=pre2, scheduled_at=at, status="confirmed"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    db.add(Appointment(pre_registration_id=pre2, scheduled_at=at, status="cancelled"))  # cancelled ones do not hold the slot
    db.commit()
    db.add(Appointment(pre_registration_id=pre1, scheduled_at=at + timedelta(days=1), status="proposed", interviewer_id=iv1))
    db.add(Appointment(pre_registration_id=pre2, scheduled_at=at + timedelta(days=1), status="proposed", interviewer_id=iv2))
    db.commit()  # same time, two different interviewers: allowed


def test_simultaneous_booking_gets_a_clean_409(client, monkeypatch):
    """Two candidates click the same slot at the same moment: the API check passes for both, the database refuses the second."""
    prog = tp._prog(Institution.IIT, "Licence en informatique")
    c1, _ = tp._candidate(client, "ali@example.com", prog)
    c2, _ = tp._candidate(client, "sana@example.com", prog)
    slot = _at(4, 11, 30)
    monkeypatch.setattr(appt_routes, "_taken", lambda db: set())  # as if both requests had checked before either wrote
    assert client.post("/api/appointments", headers=c1, json={"slot": slot}).status_code == 201
    r = client.post("/api/appointments", headers=c2, json={"slot": slot})
    assert r.status_code == 409 and r.json()["detail"] == "Ce créneau n’est plus disponible"
    assert client.get("/api/appointments/me", headers=c2).json() == []
