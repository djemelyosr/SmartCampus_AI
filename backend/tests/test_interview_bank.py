"""SA-78 - interview question bank and scoring criteria (/api/interview-bank)."""

from sqlalchemy import select

import test_planning as tp  # module import: its tests are not collected twice
from app.db.session import get_db
from app.main import app as api
from app.models.models import AuditLog, EvaluationCriterion, Institution, Role
from app.seed_interview import seed_interview_bank
from conftest import register

B = "/api/interview-bank"


def _db():
    return next(api.dependency_overrides[get_db]())


def _q(program_id=None, **kw):
    return {"program_id": program_id, "category": "motivation", "text": "Pourquoi cette formation ?",
            "reference_answer": "Raisons personnelles et concrètes", "difficulty": "facile", **kw}


def _setup(client):
    iit = tp._prog(Institution.IIT, "Licence en Informatique")
    isb = tp._prog(Institution.ISB, "Licence Nationale en Gestion")
    heads = {
        "iit": tp._team(client, Role.iit_head, "chef.iit@example.com")[0],
        "isb": tp._team(client, Role.isb_head, "chef.isb@example.com")[0],
        "admin": tp._team(client, Role.admin, "admin@example.com")[0],
        "iv": tp._team(client, Role.interviewer, "iv@example.com")[0],
    }
    return iit, isb, heads


def test_head_adds_a_question_team_reads_it_candidate_never(client):
    iit, _, h = _setup(client)
    r = client.post(f"{B}/questions", headers=h["iit"], json=_q(iit, difficulty="difficile", max_points=10))
    assert r.status_code == 201
    q = r.json()
    assert q["program_id"] == iit and q["difficulty"] == "difficile" and q["max_points"] == 10 and q["active"]
    seen = client.get(f"{B}/questions", headers=h["iv"], params={"program_id": iit}).json()
    assert [x["id"] for x in seen] == [q["id"]] and seen[0]["reference_answer"] == "Raisons personnelles et concrètes"
    cand = register(client, "cand@example.com")
    assert client.get(f"{B}/questions", headers=cand).status_code == 403
    assert client.get(f"{B}/programs/{iit}", headers=cand).status_code == 403
    assert client.post(f"{B}/questions", headers=h["iv"], json=_q(iit)).status_code == 403  # an interviewer only reads
    assert _db().scalars(select(AuditLog).where(AuditLog.action == "interview_question_added")).first() is not None


def test_rights_by_institution_and_common_items(client):
    iit, isb, h = _setup(client)
    r = client.post(f"{B}/questions", headers=h["iit"], json=_q(isb))
    assert r.status_code == 403 and "ISB" in r.json()["detail"]
    assert client.post(f"{B}/questions", headers=h["iit"], json=_q(None)).status_code == 403  # common = administrator
    assert client.post(f"{B}/questions", headers=h["admin"], json=_q(None)).status_code == 201
    assert client.post(f"{B}/questions", headers=h["admin"], json=_q(9999)).json()["detail"] == "Formation introuvable"
    client.post(f"{B}/questions", headers=h["iit"], json=_q(iit))
    client.post(f"{B}/questions", headers=h["isb"], json=_q(isb))
    isb_view = client.get(f"{B}/questions", headers=h["isb"]).json()
    assert {x["program_id"] for x in isb_view} == {None, isb}  # common + own institution only
    assert client.get(f"{B}/programs/{iit}", headers=h["isb"]).status_code == 403


def test_required_fields_and_allowed_values(client):
    iit, _, h = _setup(client)
    for bad in (_q(iit, difficulty="tres_dur"), _q(iit, category="autre"), _q(iit, text="   "), _q(iit, max_points=0)):
        assert client.post(f"{B}/questions", headers=h["iit"], json=bad).status_code == 422
    assert client.post(f"{B}/criteria", headers=h["iit"], json={"program_id": iit, "name": "Logique"}).status_code == 422  # no weight
    r = client.post(f"{B}/criteria", headers=h["iit"], json={"program_id": iit, "name": "Logique", "weight": 30, "levels": ["ok", "  "]})
    assert r.status_code == 422


def test_criteria_weights_never_exceed_100_percent(client):
    iit, _, h = _setup(client)
    a = client.post(f"{B}/criteria", headers=h["iit"], json={"program_id": iit, "name": "Logique", "weight": 60}).json()
    client.post(f"{B}/criteria", headers=h["iit"], json={"program_id": iit, "name": "Motivation", "weight": 40})
    r = client.post(f"{B}/criteria", headers=h["iit"], json={"program_id": iit, "name": "Communication", "weight": 10})
    assert r.status_code == 422 and "100 %" in r.json()["detail"] and "il reste 0 %" in r.json()["detail"]
    assert client.patch(f"{B}/criteria/{a['id']}", headers=h["iit"], json={"weight": 70}).status_code == 422
    assert client.patch(f"{B}/criteria/{a['id']}", headers=h["iit"], json={"weight": 50}).json()["weight"] == 50
    # common criteria are a separate set: the formation's 90 % does not count
    assert client.post(f"{B}/criteria", headers=h["admin"], json={"name": "Motivation", "weight": 100}).status_code == 201


def test_bank_of_a_formation_for_the_interview(client):
    iit, isb, h = _setup(client)
    common = client.post(f"{B}/questions", headers=h["admin"], json=_q(None, difficulty="moyen")).json()
    hard = client.post(f"{B}/questions", headers=h["iit"], json=_q(iit, difficulty="difficile")).json()
    easy = client.post(f"{B}/questions", headers=h["iit"], json=_q(iit, difficulty="facile")).json()
    client.post(f"{B}/questions", headers=h["isb"], json=_q(isb))  # another formation: not in this bank
    client.post(f"{B}/criteria", headers=h["admin"], json={"name": "Motivation", "weight": 40, "levels": ["faible", "forte"]})
    client.post(f"{B}/criteria", headers=h["admin"], json={"name": "Connaissances", "weight": 60})
    bank = client.get(f"{B}/programs/{iit}", headers=h["iv"]).json()
    assert [q["id"] for q in bank["questions"]] == [easy["id"], common["id"], hard["id"]]  # easy -> hard
    assert bank["questions_by_difficulty"] == {"facile": 1, "moyen": 1, "difficile": 1}
    assert bank["criteria_source"] == "commun" and bank["total_weight"] == 100 and bank["weights_complete"]
    client.post(f"{B}/criteria", headers=h["iit"], json={"program_id": iit, "name": "Logique", "weight": 70})
    bank = client.get(f"{B}/programs/{iit}", headers=h["iit"]).json()
    assert bank["criteria_source"] == "formation" and [c["name"] for c in bank["criteria"]] == ["Logique"]
    assert bank["total_weight"] == 70 and not bank["weights_complete"]


def test_deactivate_instead_of_delete_then_reactivate(client):
    iit, _, h = _setup(client)
    q = client.post(f"{B}/questions", headers=h["iit"], json=_q(iit)).json()
    assert client.delete(f"{B}/questions/{q['id']}", headers=h["iit"]).status_code == 204
    assert client.delete(f"{B}/questions/{q['id']}", headers=h["iit"]).status_code == 409
    assert client.get(f"{B}/programs/{iit}", headers=h["iit"]).json()["questions"] == []
    assert len(client.get(f"{B}/questions", headers=h["iit"], params={"include_inactive": True}).json()) == 1
    assert client.patch(f"{B}/questions/{q['id']}", headers=h["iit"], json={"active": True}).json()["active"] is True
    assert client.delete(f"{B}/questions/12345", headers=h["iit"]).json()["detail"] == "Question introuvable"
    c = client.post(f"{B}/criteria", headers=h["iit"], json={"program_id": iit, "name": "Logique", "weight": 80}).json()
    client.delete(f"{B}/criteria/{c['id']}", headers=h["iit"])
    client.post(f"{B}/criteria", headers=h["iit"], json={"program_id": iit, "name": "Motivation", "weight": 50})
    assert client.patch(f"{B}/criteria/{c['id']}", headers=h["iit"], json={"active": True}).status_code == 422  # 50 + 80 > 100


def test_starting_bank_is_seeded_once_and_complete(client):
    for name in ("Licence en Informatique", "Cycle Préparatoire", "Licence Nationale en Gestion"):
        tp._prog(Institution.IIT, name)
    db = _db()
    first = seed_interview_bank(db)
    assert first["questions"] >= 10 and first["criteria"] == 8
    assert seed_interview_bank(db) == {"questions": 0, "criteria": 0}  # the team's changes are never overwritten
    sets: dict = {}
    for c in db.scalars(select(EvaluationCriterion)).all():
        sets[c.program_id] = sets.get(c.program_id, 0) + c.weight
        assert len(c.levels) == 4
    assert set(sets.values()) == {100}


# --- SA-78, AI part: questions proposed by the LLM, validated by a head -------------------------------------------------
import json  # noqa: E402

from app.agents import llm  # noqa: E402
from app.core.config import settings  # noqa: E402

FAKE = {"questions": [
    {"category": "connaissances", "difficulty": "facile", "text": "Qu'est-ce qu'une base de données ?",
     "reference_answer": "Un ensemble organisé de données ; exemple concret."},
    {"category": "mise en situation", "difficulty": "difficile", "text": "Comment trieriez-vous une liste de notes ?",
     "reference_answer": "Comparer et échanger ; citer un tri simple."},
    {"category": "inventée", "difficulty": "???", "text": "Pourquoi l'informatique vous attire-t-elle ?",
     "reference_answer": "Intérêt concret, exemple de projet."},
    {"category": "motivation", "difficulty": "facile", "text": "Pourquoi cette formation ?",  # already in the bank
     "reference_answer": "x"},
    {"category": "projet", "difficulty": "moyen", "text": "Sans réponse de référence", "reference_answer": ""},
]}


def _fake_llm(monkeypatch, answer, calls=None):
    monkeypatch.setattr(settings, "llm_enabled", True)

    def post(messages, **kw):
        if calls is not None:
            calls.append((messages, kw))
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(llm, "_post", post)


def test_llm_proposes_questions_stored_inactive_until_a_head_validates(client, monkeypatch):
    iit, _, h = _setup(client)
    client.post(f"{B}/questions", headers=h["iit"], json=_q(iit))
    calls = []
    _fake_llm(monkeypatch, "Voici :\n```json\n" + json.dumps(FAKE, ensure_ascii=False) + "\n```", calls)
    r = client.post(f"{B}/programs/{iit}/generate", headers=h["iit"], json={"count": 5})
    assert r.status_code == 201
    out = r.json()
    assert out["generated"] == 3 and out["rejected"] == 2  # duplicate and empty reference answer rejected
    qs = out["questions"]
    assert all(q["source"] == "ia" and not q["active"] and q["program_id"] == iit for q in qs)
    assert [q["category"] for q in qs] == ["connaissances", "mise_en_situation", "connaissances"]  # unknown theme -> connaissances
    assert [q["difficulty"] for q in qs] == ["facile", "difficile", "moyen"] and qs[1]["max_points"] == 10
    messages, kw = calls[0]
    assert "Licence en Informatique" in messages[1]["content"] and "Pourquoi cette formation ?" in messages[1]["content"]
    assert kw["max_tokens"] == settings.llm_generation_max_tokens
    # not in the interview until validated
    assert len(client.get(f"{B}/programs/{iit}", headers=h["iv"]).json()["questions"]) == 1
    assert len(client.get(f"{B}/questions", headers=h["iit"], params={"source": "ia"}).json()) == 3
    client.patch(f"{B}/questions/{qs[0]['id']}", headers=h["iit"], json={"text": "Qu'est-ce qu'une base de données relationnelle ?", "active": True})
    bank = client.get(f"{B}/programs/{iit}", headers=h["iv"]).json()["questions"]
    assert len(bank) == 2 and any(q["source"] == "ia" and "relationnelle" in q["text"] for q in bank)
    assert _db().scalars(select(AuditLog).where(AuditLog.action == "interview_questions_generated")).first() is not None


def test_generation_rights_and_options(client, monkeypatch):
    iit, isb, h = _setup(client)
    calls = []
    _fake_llm(monkeypatch, json.dumps(FAKE["questions"][:2]), calls)  # a bare list is accepted too
    assert client.post(f"{B}/programs/{isb}/generate", headers=h["iit"]).status_code == 403
    assert client.post(f"{B}/programs/{iit}/generate", headers=h["iv"]).status_code == 403
    assert client.post(f"{B}/programs/9999/generate", headers=h["admin"]).status_code == 404
    assert client.post(f"{B}/programs/{iit}/generate", headers=h["iit"], json={"count": 50}).status_code == 422
    assert calls == []  # the LLM is never called for a refused request
    r = client.post(f"{B}/programs/{iit}/generate", headers=h["iit"], json={"count": 1, "difficulty": "difficile", "category": "projet"})
    assert r.status_code == 201 and r.json()["generated"] == 1
    assert r.json()["questions"][0]["difficulty"] == "difficile" and r.json()["questions"][0]["category"] == "projet"
    assert "toutes de difficulté « difficile »" in calls[0][0][1]["content"]


def test_generation_when_the_llm_is_off_down_or_useless(client, monkeypatch):
    iit, _, h = _setup(client)
    r = client.post(f"{B}/programs/{iit}/generate", headers=h["iit"])  # LLM_ENABLED=false in the tests
    assert r.status_code == 503 and "pas activé" in r.json()["detail"]
    _fake_llm(monkeypatch, TimeoutError("tunnel down"))
    r = client.post(f"{B}/programs/{iit}/generate", headers=h["iit"])
    assert r.status_code == 503 and "indisponible" in r.json()["detail"]
    _fake_llm(monkeypatch, "Désolé, je ne peux pas.")
    r = client.post(f"{B}/programs/{iit}/generate", headers=h["iit"])
    assert r.status_code == 502 and "aucune question" in r.json()["detail"]
    assert client.get(f"{B}/questions", headers=h["iit"], params={"source": "ia"}).json() == []  # nothing stored
