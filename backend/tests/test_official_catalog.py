"""Official IIT/ISB catalogue (app/seed_official.py, data from iit.tn and isb.tn)."""

from datetime import date

import pytest

from app.db.session import get_db
from app.main import app as api


def _db():
    return next(api.dependency_overrides[get_db]())


@pytest.fixture()
def official(client, monkeypatch):
    from app import seed_official

    # Inside the 2026-2027 validity window whatever the day the tests run.
    for target in ("app.core.dates.tn_today", "app.models.catalog.tn_today", "app.api.publication.tn_today",
                   "app.services.official_info.tn_today", "app.services.orchestrator.tn_today"):
        monkeypatch.setattr(target, lambda: date(2026, 12, 4))
    first = seed_official.seed_official_catalog(_db())
    return first


def _program(client, name):
    return next(p for p in client.get("/api/programs").json() if p["name"] == name)


def test_official_catalogue_is_complete_and_idempotent(client, official):
    from app.seed_official import load_catalogue, seed_official_catalog

    data = load_catalogue()
    assert official["programs"] == len(data["programs"]) == 23
    assert official["subjects"] > 700 and official["specialties"] == 15
    assert seed_official_catalog(_db()) == dict.fromkeys(official, 0)  # second run adds nothing

    names = {(p["institution"], p["name"]) for p in client.get("/api/programs?limit=100").json()}
    assert {("IIT", "Génie Informatique"), ("IIT", "Cycle Préparatoire"), ("ISB", "Licence Nationale en Gestion"),
            ("ISB", "Master of Business Administration (MBA)")} <= names


def test_iit_licence_has_its_four_tracks_subjects_and_fees(client, official):
    lic = _program(client, "Licence en Informatique")
    assert lic["institution"] == "IIT" and lic["duration_years"] == 3
    specs = {s["name"] for s in client.get(f"/api/specialties?program_id={lic['id']}").json()}
    assert specs == {"Big Data et Analyse de données", "Génie Logiciel & Systèmes Intelligents",
                     "Systèmes Embarqués & Internet des Objets (IoT)", "Réseaux et Cybersécurité"}
    subjects = client.get(f"/api/subjects?program_id={lic['id']}&limit=200").json()
    assert {"Machine Learning", "DevSecOps", "Systèmes Temps Réel (RTOS)"} <= {s["name"] for s in subjects}

    fees = {f["label"]: f for f in client.get(f"/api/fees?program_id={lic['id']}").json()}
    assert fees["Frais de scolarité (étudiants tunisiens)"]["amount"] == 667 * 9
    assert fees["Droit d'inscription (étudiants internationaux)"]["currency"] == "EUR"


def test_isb_semesters_and_no_invented_fees(client, official):
    be = _program(client, "Licence en Sciences Économiques : Business Economics")
    subjects = client.get(f"/api/subjects?program_id={be['id']}&limit=200").json()
    by_name = {s["name"]: s["semester"] for s in subjects}
    assert by_name["Principes d’économie"] == 1 and by_name["Initiation à l’économétrie"] == 5 and by_name["Enquête et sondage"] == 6
    assert client.get(f"/api/fees?program_id={be['id']}").json() == []  # isb.tn publishes no tuition
    conditions = client.get(f"/api/admission-conditions?program_id={be['id']}").json()
    assert any(c["kind"] == "diploma" for c in conditions)


def test_demo_formations_are_hidden_and_restorable(client, official):
    from app.seed import seed_programs
    from app.seed_official import set_demo_programs_active

    db = _db()
    seed_programs(db)
    assert set_demo_programs_active(db, False) == 5
    names = {p["name"] for p in client.get("/api/programs?limit=100").json()}
    assert "Parcours en gestion" not in names and "Licence en Informatique" in names
    assert set_demo_programs_active(db, True) == 5
    assert "Parcours en gestion" in {p["name"] for p in client.get("/api/programs?limit=100").json()}
