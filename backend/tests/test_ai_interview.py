"""SA-79 - interview agent (bounded ReAct): observe -> LLM chooses one tool -> guardrails -> act; a rule when the LLM cannot."""

import json
import re
from datetime import datetime, timezone

from sqlalchemy import select

import test_planning as tp  # module import: its tests are not collected twice
from app.agents import llm
from app.core.config import settings
from app.db.session import get_db
from app.main import app as api
from app.models.models import AiInterview, AiInterviewAnswer, AuditLog, Institution, PreRegistration, PreRegStatus, Qcm, Role, User
from app.seed_interview import seed_interview_bank
from app.services.ai_interview import levels
from app.services.qcm import BANK
from conftest import register

A = "/api/ai-interview"
LONG = "J'aime beaucoup la programmation et j'ai déjà réalisé un petit site web pour mon lycée avec des amis."


def _db():
    return next(api.dependency_overrides[get_db]())


def _candidate(client, email="sami@example.com", qcm_done=True):
    prog = tp._prog(Institution.IIT, "Licence en Informatique")
    seed_interview_bank(_db())
    h = register(client, email)
    db = _db()
    uid = db.scalar(select(User.id).where(User.email == email))
    pre = PreRegistration(user_id=uid, program_id=prog, status=PreRegStatus.qcm_pending)
    db.add(pre)
    db.flush()
    answers = {i: q["correct"] for i, q in enumerate(BANK)}
    db.add(Qcm(pre_registration_id=pre.id, questions=[dict(q) for q in BANK], answers=answers,
               finished_at=datetime.now(timezone.utc) if qcm_done else None))
    db.commit()
    return h, pre.id, prog


class Agent:
    """Fake LLM: records what it observed and answers with the action chosen by `choose(user_message)`."""

    def __init__(self, monkeypatch, choose):
        self.seen = []
        monkeypatch.setattr(settings, "llm_enabled", True)

        def post(messages, **kw):
            self.seen.append(messages[1]["content"])
            out = choose(messages[1]["content"])
            if isinstance(out, Exception):
                raise out
            return out if isinstance(out, str) else json.dumps(out)
        monkeypatch.setattr(llm, "_post", post)


def _ids(observation: str) -> list[int]:
    return [int(x) for x in re.findall(r"- id (\d+) \|", observation)]


def last_available(obs):  # an agent that always picks the LAST question offered (the rule would vary)
    return {"raison": "Question choisie selon le profil.", "tool": "poser_question", "id": _ids(obs)[-1]} if _ids(obs) \
        else {"raison": "Fin.", "tool": "terminer"}


def test_levels_plan():
    assert levels(6) == ["facile", "facile", "moyen", "moyen", "moyen", "difficile"]
    assert len(levels(4)) == 4


def test_only_after_the_qcm(client):
    h, _, _ = _candidate(client, qcm_done=False)
    cur = client.get(f"{A}/current", headers=h).json()
    assert cur["eligible"] is False and "QCM" in cur["reason"] and cur["interview"] is None
    assert client.post(f"{A}/start", headers=h).status_code == 409
    h2 = register(client, "nobody@example.com")
    assert "pré-inscription" in client.get(f"{A}/current", headers=h2).json()["reason"]


def test_llm_off_the_rule_runs_the_whole_interview(client):
    h, pre, _ = _candidate(client)
    v = client.post(f"{A}/start", headers=h).json()
    assert v["total"] == 6 and v["current"]["position"] == 1 and v["current"]["difficulty"] == "facile"
    assert "reference_answer" not in json.dumps(v)  # the expected answer never reaches the candidate
    assert client.post(f"{A}/start", headers=h).json()["id"] == v["id"]  # never two interviews
    diffs = [v["current"]["difficulty"]]
    for _ in range(6):
        v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).json()
        if v["current"]:
            diffs.append(v["current"]["difficulty"])
    assert diffs == ["facile", "facile", "moyen", "moyen", "moyen", "difficile"]
    assert v["status"] == "completed" and v["answered"] == 6 and len(v["history"]) == 6
    assert client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).status_code == 409
    assert _db().scalars(select(AuditLog).where(AuditLog.action == "ai_interview_completed")).first() is not None
    assert client.get("/api/dossier", headers=h).json()["journey"] == 6
    itw = _db().scalars(select(AiInterview)).first()
    assert all(q["chosen_by"] == "rule" for q in itw.questions)  # LLM off: every choice made by the rule


def test_the_agent_chooses_from_the_bank_and_observes_the_qcm(client, monkeypatch):
    h, pre, _ = _candidate(client)
    agent = Agent(monkeypatch, last_available)
    v = client.post(f"{A}/start", headers=h).json()
    first = agent.seen[0]
    assert "Résultats du QCM : 12/12" in first and "Logique & algorithmique 5/5" in first  # the QCM is observed
    assert "(début de l’entretien)" in first and "Actions autorisées maintenant : poser_question" in first
    offered = _ids(first)
    itw = _db().scalars(select(AiInterview)).first()
    assert itw.questions[0]["question_id"] == offered[-1]  # the agent's choice is executed
    assert itw.questions[0]["chosen_by"] == "llm" and itw.questions[0]["reason"] == "Question choisie selon le profil."
    pool = {q["question_id"]: q for q in itw.pool}
    assert all(pool[i]["difficulty"] == "facile" for i in offered)  # only questions of the expected level are offered
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).json()
    assert "Réponse : " + LONG in agent.seen[-1] and "Éléments attendus" in agent.seen[-1]  # the answer is observed
    assert v["current"]["position"] == 2


def test_the_agent_writes_a_followup_then_moves_on(client, monkeypatch):
    h, _, _ = _candidate(client)

    def choose(obs):
        if "relancer" in obs.split("Actions autorisées maintenant : ")[1].split("\n")[0]:
            return {"raison": "Réponse vague.", "tool": "relancer", "texte": "Quel exemple concret pourriez-vous donner ?"}
        return last_available(obs)
    Agent(monkeypatch, choose)
    v = client.post(f"{A}/start", headers=h).json()
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": "Parce que j'aime ça."}).json()  # short: still the LLM
    assert v["current"] == {**v["current"], "kind": "relance", "text": "Quel exemple concret pourriez-vous donner ?", "position": 1}
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).json()  # no follow-up on a follow-up
    assert v["current"]["kind"] == "question" and v["current"]["position"] == 2
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).json()  # 2nd follow-up (limit)
    assert v["current"]["kind"] == "relance"
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).json()
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).json()  # limit reached: next question
    assert v["current"]["kind"] == "question" and v["current"]["position"] == 4
    rows = _db().scalars(select(AiInterviewAnswer).order_by(AiInterviewAnswer.id)).all()
    assert rows[0].meta["decided_by"] == "llm" and rows[0].meta["tool"] == "relancer" and rows[0].meta["raison"] == "Réponse vague."


def test_guardrails_refuse_bad_choices_and_the_rule_decides(client, monkeypatch):
    h, _, _ = _candidate(client)
    bad = iter([
        {"raison": "x", "tool": "poser_question", "id": 9999},                    # not in the bank: refused
        {"raison": "x", "tool": "relancer", "texte": "Vous êtes admis si vous répondez bien."},  # admission: refused
        {"raison": "x", "tool": "terminer"},                                      # too early: refused
        "pas du JSON",                                                            # unreadable
    ])
    Agent(monkeypatch, lambda obs: next(bad))
    v = client.post(f"{A}/start", headers=h).json()
    assert v["current"]["position"] == 1  # the rule chose the 1st question
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": "ok merci"}).json()
    assert v["current"]["kind"] == "relance" and "admis" not in v["current"]["text"]  # rule: ready-made follow-up
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).json()
    assert v["current"]["position"] == 2 and v["status"] == "in_progress"  # "terminer" refused
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).json()
    assert v["current"]["position"] == 3
    itw = _db().scalars(select(AiInterview)).first()
    rows = _db().scalars(select(AiInterviewAnswer).order_by(AiInterviewAnswer.id)).all()
    assert itw.questions[0]["chosen_by"] == "rule"
    assert "admission" in rows[0].meta["fallback"] and "terminer" in rows[1].meta["fallback"]
    assert rows[2].meta["fallback"] == "llm_unreadable"


def test_llm_down_the_interview_goes_on(client, monkeypatch):
    h, _, _ = _candidate(client)
    Agent(monkeypatch, lambda obs: TimeoutError("kaggle off"))
    v = client.post(f"{A}/start", headers=h).json()
    v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).json()
    assert v["current"]["kind"] == "question" and v["current"]["position"] == 2
    assert _db().scalars(select(AiInterviewAnswer)).first().meta["fallback"] == "llm_unavailable"


def test_progress_is_kept_to_resume_later(client):
    h, _, _ = _candidate(client)
    v = client.post(f"{A}/start", headers=h).json()
    client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": "ok"})  # rule follow-up
    client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG})
    again = client.get(f"{A}/current", headers=h).json()["interview"]
    assert again["answered"] == 1 and again["current"]["position"] == 2 and len(again["history"]) == 2


def test_rights_and_team_view_with_reasons(client, monkeypatch):
    h, pre, _ = _candidate(client)

    def choose(obs):
        if "relancer" in obs.split("Actions autorisées maintenant : ")[1].split("\n")[0]:
            return {"raison": "Il manque un exemple.", "tool": "relancer", "texte": "Pouvez-vous citer un exemple ?"}
        return last_available(obs)
    Agent(monkeypatch, choose)
    v = client.post(f"{A}/start", headers=h).json()
    other = register(client, "other@example.com")
    assert client.post(f"{A}/{v['id']}/answer", headers=other, json={"text": LONG}).status_code == 404
    assert client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": " "}).status_code == 422
    client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG})
    client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG})
    assert "raison" not in json.dumps(client.get(f"{A}/current", headers=h).json())  # reasons are for the team only
    iv, _ = tp._team(client, Role.interviewer, "iv@example.com")
    team = client.get(f"/api/interviews/candidates/{pre}", headers=iv).json()["ai_interview"]
    item = team["items"][0]
    assert item["chosen_by"] == "llm" and item["reason"] == "Question choisie selon le profil." and item["reference_answer"]
    assert [(x["kind"], x["followup_by"]) for x in item["exchanges"]] == [("question", None), ("relance", "llm")]
    assert item["exchanges"][1]["followup_reason"] == "Il manque un exemple."


def test_the_three_actions_are_langchain_tools_described_to_the_llm(client, monkeypatch):
    from langchain_core.tools import BaseTool
    from app.services.ai_interview import TOOLS
    assert set(TOOLS) == {"poser_question", "relancer", "terminer"} and all(isinstance(t, BaseTool) for t in TOOLS.values())
    h, _, _ = _candidate(client)
    systems = []
    monkeypatch.setattr(settings, "llm_enabled", True)

    def post(messages, **kw):
        systems.append(messages[0]["content"])
        return json.dumps(last_available(messages[1]["content"]))
    monkeypatch.setattr(llm, "_post", post)
    v = client.post(f"{A}/start", headers=h).json()
    assert "poser_question(id: int)" in systems[0] and "relancer(texte: str)" not in systems[0]  # only the allowed tools are offered
    client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG})
    assert "relancer(texte: str)" in systems[1] and "poser_question(id: int)" in systems[1]
