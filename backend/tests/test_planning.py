"""Interview planning by the team (/api/planning) and the candidate's answer (/api/appointments/{id}/accept|decline)."""

from datetime import date, datetime, timedelta

from conftest import register

from app.api.routes.appointments import TUNIS
from app.core.security import hash_password
from app.db.session import get_db
from app.main import app as api
from app.models.models import Institution, Level, Program, Role, User

PWD = "a-long-team-password"


def _team(client, role: Role, email: str, name: str | None = None) -> tuple[dict, int]:
    db = next(api.dependency_overrides[get_db]())
    u = User(email=email, full_name=name or role.value, role=role, hashed_password=hash_password(PWD))
    db.add(u)
    db.commit()
    tok = client.post("/api/auth/login", data={"username": email, "password": PWD}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}, u.id


def _prog(inst: Institution, name: str) -> int:
    db = next(api.dependency_overrides[get_db]())
    p = Program(institution=inst, level=Level.licence, name=name)
    db.add(p)
    db.commit()
    return p.id


def _candidate(client, email: str, program_id: int) -> tuple[dict, int]:
    h = register(client, email, name=email.split("@")[0])
    client.put("/api/auth/me/profile", headers=h, json={"consent_given": True})
    r = client.post("/api/preinscriptions", headers=h, json={"program_id": program_id})
    assert r.status_code == 201
    return h, r.json()["id"]


def _next_monday() -> date:
    today = datetime.now(TUNIS).date()
    return today + timedelta(days=7 - today.weekday())


def _slot(day_offset: int = 0, hour: int = 10) -> str:
    d = _next_monday() + timedelta(days=day_offset)
    return datetime(d.year, d.month, d.day, hour, 0, tzinfo=TUNIS).isoformat()


def _setup(client):
    iit, isb = _prog(Institution.IIT, "Licence en informatique"), _prog(Institution.ISB, "Licence en gestion")
    c1, pre1 = _candidate(client, "ali@example.com", iit)
    c2, pre2 = _candidate(client, "sana@example.com", isb)
    iv, iv_id = _team(client, Role.interviewer, "iv@example.com", "Amira Mansour")
    return {"iit": iit, "isb": isb, "c1": c1, "pre1": pre1, "c2": c2, "pre2": pre2, "iv": iv, "iv_id": iv_id}


def test_week_lists_free_slots_and_candidates_to_plan(client):
    s = _setup(client)
    assert client.get("/api/planning", headers=s["c1"]).status_code == 403  # candidates never see the team planning
    w = client.get("/api/planning", params={"start": _next_monday().isoformat()}, headers=s["iv"]).json()
    assert w["start"] == _next_monday().isoformat() and len(w["slots"]) == 5 * len(w["slot_times"])
    assert all(x["free"] for x in w["slots"]) and w["appointments"] == []
    assert {q["candidate"] for q in w["queue"]} == {"ali", "sana"}
    assert [i["name"] for i in client.get("/api/planning/interviewers", headers=s["iv"]).json()] == ["Amira Mansour"]


def test_invitation_then_candidate_accepts(client):
    s = _setup(client)
    r = client.post("/api/planning/invitations", headers=s["iv"],
                    json={"pre_registration_id": s["pre1"], "slot": _slot(0, 10), "interviewer_id": s["iv_id"], "mode": "Sur site"})
    assert r.status_code == 201, r.text
    appt = r.json()
    assert appt["status"] == "proposed" and appt["interviewer"]["name"] == "Amira Mansour" and appt["mode"] == "Sur site"
    w = client.get("/api/planning", params={"start": _next_monday().isoformat()}, headers=s["iv"]).json()
    assert [a["candidate"] for a in w["appointments"]] == ["ali"] and "ali" not in {q["candidate"] for q in w["queue"]}
    assert not next(x for x in w["slots"] if x["slot"].startswith(_slot(0, 10)[:16]))["free"]
    # same slot for the same interviewer, and a second invitation for the same candidate, are refused
    assert client.post("/api/planning/invitations", headers=s["iv"],
                       json={"pre_registration_id": s["pre2"], "slot": _slot(0, 10), "interviewer_id": s["iv_id"]}).status_code == 409
    assert client.post("/api/planning/invitations", headers=s["iv"],
                       json={"pre_registration_id": s["pre1"], "slot": _slot(1, 10)}).status_code == 409
    mine = client.get("/api/appointments/me", headers=s["c1"]).json()
    assert mine[0]["proposed_by_team"] and mine[0]["interviewer"] == "Amira Mansour"
    assert client.post(f"/api/appointments/{appt['id']}/accept", headers=s["c2"]).status_code == 404  # not theirs
    ok = client.post(f"/api/appointments/{appt['id']}/accept", headers=s["c1"])
    assert ok.status_code == 200 and ok.json()["status"] == "confirmed"
    assert client.get("/api/planning", params={"status": "confirmed", "start": _next_monday().isoformat()}, headers=s["iv"]).json()["appointments"][0]["status"] == "confirmed"


def test_reschedule_keeps_current_until_accepted(client):
    s = _setup(client)
    a = client.post("/api/planning/invitations", headers=s["iv"], json={"pre_registration_id": s["pre1"], "slot": _slot(0, 9)}).json()
    client.post(f"/api/appointments/{a['id']}/accept", headers=s["c1"])
    r = client.post(f"/api/planning/{a['id']}/reschedule", headers=s["iv"], json={"slot": _slot(2, 14), "reason": "Indisponibilité du conseiller"})
    assert r.status_code == 201 and r.json()["reschedule_of_id"] == a["id"] and r.json()["notes"].startswith("Replanification")
    statuses = {x["id"]: x["status"] for x in client.get("/api/appointments/me", headers=s["c1"]).json()}
    assert statuses == {a["id"]: "confirmed", r.json()["id"]: "proposed"}  # the current one is kept
    assert client.post(f"/api/planning/{a['id']}/reschedule", headers=s["iv"], json={"slot": _slot(3, 14), "reason": "x2"}).status_code == 409
    client.post(f"/api/appointments/{r.json()['id']}/accept", headers=s["c1"])
    statuses = {x["id"]: x["status"] for x in client.get("/api/appointments/me", headers=s["c1"]).json()}
    assert statuses == {a["id"]: "cancelled", r.json()["id"]: "confirmed"}


def test_declined_rescheduling_keeps_the_appointment(client):
    s = _setup(client)
    a = client.post("/api/planning/invitations", headers=s["iv"], json={"pre_registration_id": s["pre1"], "slot": _slot(0, 9)}).json()
    client.post(f"/api/appointments/{a['id']}/accept", headers=s["c1"])
    r = client.post(f"/api/planning/{a['id']}/reschedule", headers=s["iv"], json={"slot": _slot(1, 9), "reason": "Autre motif"}).json()
    assert client.post(f"/api/appointments/{r['id']}/decline", headers=s["c1"]).json()["status"] == "cancelled"
    statuses = {x["id"]: x["status"] for x in client.get("/api/appointments/me", headers=s["c1"]).json()}
    assert statuses[a["id"]] == "confirmed"


def test_heads_are_limited_to_their_institution(client):
    s = _setup(client)
    isb_head, _ = _team(client, Role.isb_head, "isb@example.com")
    w = client.get("/api/planning", params={"institution": "IIT"}, headers=isb_head).json()
    assert w["queue"] == [] and w["appointments"] == []
    assert {q["candidate"] for q in client.get("/api/planning", headers=isb_head).json()["queue"]} == {"sana"}
    assert client.post("/api/planning/invitations", headers=isb_head, json={"pre_registration_id": s["pre1"], "slot": _slot()}).status_code == 404


def test_invalid_slots_and_cancel(client):
    s = _setup(client)
    past = datetime(2020, 1, 6, 10, 0, tzinfo=TUNIS).isoformat()
    for slot in (past, _slot(5, 10), _slot(0, 12)):  # past, Saturday, not a slot time
        assert client.post("/api/planning/invitations", headers=s["iv"], json={"pre_registration_id": s["pre1"], "slot": slot}).status_code == 422
    assert client.post("/api/planning/invitations", headers=s["iv"],
                       json={"pre_registration_id": s["pre1"], "slot": _slot(), "interviewer_id": 99999}).status_code == 422
    a = client.post("/api/planning/invitations", headers=s["iv"], json={"pre_registration_id": s["pre1"], "slot": _slot()}).json()
    assert client.delete(f"/api/planning/{a['id']}", headers=s["iv"]).json()["status"] == "cancelled"
    assert client.delete(f"/api/planning/{a['id']}", headers=s["iv"]).status_code == 409
    assert "ali" in {q["candidate"] for q in client.get("/api/planning", headers=s["iv"]).json()["queue"]}
