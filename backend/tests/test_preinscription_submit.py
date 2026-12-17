"""SA-74 - pre-registration: change a draft, check the mandatory fields, submit."""

from conftest import register

from app.db.session import get_db
from app.main import app as api
from app.models.models import AuditLog, Institution, Level, Program

FULL = {"phone": "+216 20 123 456", "school_level": "Terminale", "consent_given": True,
        "constraints": {"city": "Sfax", "birth": "2007-05-14", "bac": "Mathématiques"}}


def _prog(name: str, active: bool = True) -> int:
    db = next(api.dependency_overrides[get_db]())
    p = Program(institution=Institution.IIT, level=Level.licence, name=name, active=active)
    db.add(p)
    db.commit()
    return p.id


def _draft(client, email="yosr@example.com", name="Yosr Djemel", profile=None) -> tuple[dict, int]:
    h = register(client, email, name=name)
    client.put("/api/auth/me/profile", headers=h, json=profile or {"consent_given": True})
    r = client.post("/api/preinscriptions", headers=h, json={"program_id": _prog("Licence en informatique")})
    assert r.status_code == 201 and r.json()["status"] == "draft"
    return h, r.json()["id"]


def test_check_lists_the_missing_mandatory_fields(client):
    h, pid = _draft(client, name="Yosr")  # no last name, no phone, no city, no birth date
    r = client.get(f"/api/preinscriptions/{pid}/check", headers=h).json()
    assert r["ready"] is False
    assert {m["field"] for m in r["missing"]} == {"last_name", "phone", "school_level", "city", "birth"}


def test_submit_is_refused_while_fields_are_missing_then_accepted(client):
    h, pid = _draft(client)
    r = client.post(f"/api/preinscriptions/{pid}/submit", headers=h)
    assert r.status_code == 422
    assert r.json()["detail"]["message"] == "Champs obligatoires manquants"
    assert "phone" in {m["field"] for m in r.json()["detail"]["missing"]}
    assert client.get("/api/preinscriptions", headers=h).json()[0]["status"] == "draft"  # unchanged

    client.put("/api/auth/me/profile", headers=h, json=FULL)
    assert client.get(f"/api/preinscriptions/{pid}/check", headers=h).json() == {"id": pid, "status": "draft", "ready": True, "missing": []}
    r = client.post(f"/api/preinscriptions/{pid}/submit", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "submitted"
    assert client.post(f"/api/preinscriptions/{pid}/submit", headers=h).status_code == 409  # already submitted
    db = next(api.dependency_overrides[get_db]())
    assert "preinscription_submitted" in [a.action for a in db.query(AuditLog).all()]


def test_invalid_phone_is_refused(client):
    h, pid = _draft(client, profile={**FULL, "phone": "12 34"})
    missing = client.post(f"/api/preinscriptions/{pid}/submit", headers=h).json()["detail"]["missing"]
    assert [m["field"] for m in missing] == ["phone"]


def test_draft_can_change_formation_until_submitted(client):
    h, pid = _draft(client, profile=FULL)
    other = _prog("Licence en mécatronique")
    r = client.patch(f"/api/preinscriptions/{pid}", headers=h, json={"program_id": other})
    assert r.status_code == 200 and r.json()["program_id"] == other
    closed = _prog("Formation fermée", active=False)
    assert client.patch(f"/api/preinscriptions/{pid}", headers=h, json={"program_id": closed}).status_code == 404
    assert client.patch(f"/api/preinscriptions/{pid}", headers=h, json={"program_id": 99999}).status_code == 404

    assert client.post(f"/api/preinscriptions/{pid}/submit", headers=h).status_code == 200
    assert client.patch(f"/api/preinscriptions/{pid}", headers=h, json={"program_id": other}).status_code == 409


def test_a_closed_formation_blocks_the_submission(client):
    h, pid = _draft(client, profile=FULL)
    db = next(api.dependency_overrides[get_db]())
    pre_prog = db.query(Program).filter(Program.name == "Licence en informatique").one()
    pre_prog.active = False
    db.commit()
    missing = client.post(f"/api/preinscriptions/{pid}/submit", headers=h).json()["detail"]["missing"]
    assert [m["field"] for m in missing] == ["program"]


def test_a_candidate_cannot_touch_another_ones_request(client):
    _, pid = _draft(client, profile=FULL)
    other = register(client, "autre@example.com", name="Autre Candidat")
    assert client.get(f"/api/preinscriptions/{pid}/check", headers=other).status_code == 404
    assert client.post(f"/api/preinscriptions/{pid}/submit", headers=other).status_code == 404
    assert client.patch(f"/api/preinscriptions/{pid}", headers=other, json={"program_id": 1}).status_code == 404
