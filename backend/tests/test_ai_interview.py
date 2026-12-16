"""SA-79 - interactive interview led by the agent (/api/ai-interview)."""

import json
from datetime import datetime, timezone

from sqlalchemy import select

import test_planning as tp  # module import: its tests are not collected twice
from app.agents import llm
from app.core.config import settings
from app.db.session import get_db
from app.main import app as api
from app.models.models import AiInterviewAnswer, AuditLog, Institution, PreRegistration, PreRegStatus, Qcm, Role, User
from app.seed_interview import seed_interview_bank
from app.services.ai_interview import select_questions
from conftest import register

A = "/api/ai-interview"
LONG = "J'aime beaucoup la programmation et j'ai déjà réalisé un petit site web pour mon lycée avec des amis."


def _db():
    return next(api.dependency_overrides[get_db]())


def _candidate(client, email="sami@example.com", qcm_done=True, status=PreRegStatus.qcm_pending):
    prog = tp._prog(Institution.IIT, "Licence en Informatique")
    seed_interview_bank(_db())
    h = register(client, email)
    db = _db()
    uid = db.scalar(select(User.id).where(User.email == email))
    pre = PreRegistration(user_id=uid, program_id=prog, status=status)
    db.add(pre)
    db.flush()
    db.add(Qcm(pre_registration_id=pre.id, questions=[], answers=[], finished_at=datetime.now(timezone.utc) if qcm_done else None))
    db.commit()
    return h, pre.id, prog


def _fake_llm(monkeypatch, answer):
    monkeypatch.setattr(settings, "llm_enabled", True)

    def post(messages, **kw):
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(llm, "_post", post)


def test_selection_2_easy_3_medium_1_hard_varied_and_ordered():
    bank = [{"id": i, "difficulty": d, "category": c, "text": f"Q{i}", "reference_answer": "r", "max_points": 5}
            for i, (d, c) in enumerate([("facile", "motivation"), ("facile", "motivation"), ("facile", "connaissances"),
                                        ("moyen", "projet"), ("moyen", "projet"), ("moyen", "communication"),
                                        ("moyen", "connaissances"), ("difficile", "mise_en_situation"), ("difficile", "connaissances")])]
    qs = select_questions(bank, 6, seed=1)
    assert [q["difficulty"] for q in qs] == ["facile", "facile", "moyen", "moyen", "moyen", "difficile"]
    assert {q["category"] for q in qs if q["difficulty"] == "facile"} == {"motivation", "connaissances"}  # varied themes
    assert len({q["category"] for q in qs if q["difficulty"] == "moyen"}) == 3
    small = select_questions(bank[:2], 6, seed=1)  # small bank: everything available, nothing invented
    assert len(small) == 2
    assert select_questions(bank, 6, seed=7) == select_questions(bank, 6, seed=7)  # same draw when resuming


def test_only_after_the_qcm(client):
    h, _, _ = _candidate(client, qcm_done=False)
    cur = client.get(f"{A}/current", headers=h).json()
    assert cur["eligible"] is False and "QCM" in cur["reason"] and cur["interview"] is None
    assert client.post(f"{A}/start", headers=h).status_code == 409
    h2 = register(client, "nobody@example.com")
    assert "pré-inscription" in client.get(f"{A}/current", headers=h2).json()["reason"]


def test_full_interview_questions_in_order_answers_saved_and_completed(client):
    h, pre, _ = _candidate(client)
    assert client.get(f"{A}/current", headers=h).json()["eligible"] is True
    r = client.post(f"{A}/start", headers=h)
    assert r.status_code == 201
    v = r.json()
    assert v["total"] == 6 and v["answered"] == 0 and v["current"]["position"] == 1 and v["current"]["kind"] == "question"
    assert "reference_answer" not in json.dumps(v)  # the expected answer never reaches the candidate
    assert client.post(f"{A}/start", headers=h).json()["id"] == v["id"]  # never two interviews
    for i in range(6):
        v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).json()  # LLM off: no follow-up
    assert v["status"] == "completed" and v["current"] is None and v["answered"] == 6 and len(v["history"]) == 6
    assert client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).status_code == 409
    assert _db().scalars(select(AuditLog).where(AuditLog.action == "ai_interview_completed")).first() is not None
    assert client.get("/api/dossier", headers=h).json()["journey"] == 6  # journey goes on to the meeting


def test_progress_is_kept_to_resume_later(client):
    h, _, _ = _candidate(client)
    v = client.post(f"{A}/start", headers=h).json()
    client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG})
    client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG})
    again = client.get(f"{A}/current", headers=h).json()["interview"]  # the candidate came back later
    assert again["answered"] == 2 and again["current"]["position"] == 3 and len(again["history"]) == 2


def test_rule_followup_for_a_very_short_answer_then_next_question(client):
    h, _, _ = _candidate(client)
    v = client.post(f"{A}/start", headers=h).json()
    first = v["current"]["text"]
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": "Parce que j'aime ça."}).json()
    assert v["current"]["kind"] == "relance" and v["current"]["position"] == 1 and v["current"]["text"] != first
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": "ok"}).json()  # no second follow-up on a question
    assert v["current"]["kind"] == "question" and v["current"]["position"] == 2
    rows = _db().scalars(select(AiInterviewAnswer).order_by(AiInterviewAnswer.id)).all()
    assert [r.kind for r in rows] == ["question", "relance"] and rows[0].meta["decided_by"] == "rule"


def test_llm_judges_longer_answers_and_limits(client, monkeypatch):
    h, _, _ = _candidate(client)
    _fake_llm(monkeypatch, '{"relance": true, "question": "Quel exemple de projet pourriez-vous citer ?"}')
    v = client.post(f"{A}/start", headers=h).json()
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).json()
    assert v["current"] == {**v["current"], "kind": "relance", "text": "Quel exemple de projet pourriez-vous citer ?"}
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).json()
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).json()  # question 2 -> 2nd follow-up
    assert v["current"]["kind"] == "relance"
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).json()
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).json()  # limit of 2 reached
    assert v["current"]["kind"] == "question" and v["current"]["position"] == 4


def test_llm_says_no_or_is_down_the_interview_goes_on(client, monkeypatch):
    h, _, _ = _candidate(client)
    _fake_llm(monkeypatch, '{"relance": false}')
    v = client.post(f"{A}/start", headers=h).json()
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).json()
    assert v["current"]["kind"] == "question" and v["current"]["position"] == 2
    _fake_llm(monkeypatch, TimeoutError("kaggle off"))
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).json()
    assert v["current"]["kind"] == "question" and v["current"]["position"] == 3


def test_rights_and_team_view(client):
    h, pre, _ = _candidate(client)
    v = client.post(f"{A}/start", headers=h).json()
    other = register(client, "other@example.com")
    assert client.post(f"{A}/{v['id']}/answer", headers=other, json={"text": LONG}).status_code == 404
    assert client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": " "}).status_code == 422
    client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG})
    iv, _ = tp._team(client, Role.interviewer, "iv@example.com")
    team = client.get(f"/api/interviews/candidates/{pre}", headers=iv).json()["ai_interview"]
    assert team["answered"] == 1 and team["items"][0]["exchanges"][0]["answer"] == LONG
    assert team["items"][0]["reference_answer"]  # the team sees the expected elements


def test_team_view_says_who_decided_each_followup(client, monkeypatch):
    h, pre, _ = _candidate(client)
    v = client.post(f"{A}/start", headers=h).json()
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": "Parce que j'aime ça."}).json()  # rule
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).json()
    _fake_llm(monkeypatch, '{"relance": true, "question": "Pouvez-vous citer votre parcours ?"}')
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).json()  # Gemma
    client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG})
    iv, _ = tp._team(client, Role.interviewer, "iv@example.com")
    items = client.get(f"/api/interviews/candidates/{pre}", headers=iv).json()["ai_interview"]["items"]
    assert [(x["kind"], x["followup_by"]) for x in items[0]["exchanges"]] == [("question", None), ("relance", "rule")]
    assert [(x["kind"], x["followup_by"]) for x in items[1]["exchanges"]] == [("question", None), ("relance", "llm")]
