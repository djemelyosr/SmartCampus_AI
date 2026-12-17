"""Agent: configuration of the sources and tools, choice of a tool, permissions, limits, explicit confirmation."""

import json
import time

import pytest
from conftest import register

from app.agents import llm
from app.core.config import settings
from app.core.security import hash_password
from app.db.session import get_db
from app.main import app as api
from app.models.models import AgentToolCall, AuditLog, PreRegistration, Program, Role, SessionMemory, User
from app.seed_official import seed_official_catalog
from app.services import agent_tools

LIC = "la licence en informatique"
WANT = f"Je veux faire la préinscription à {LIC}"


@pytest.fixture()
def db(client):
    with next(api.dependency_overrides[get_db]()) as s:
        seed_official_catalog(s)
        yield s


def staff(client, db, role: Role, email: str) -> dict:
    db.add(User(email=email, full_name=role.value, role=role, hashed_password=hash_password("a-long-test-password")))
    db.commit()
    tok = client.post("/api/auth/login", data={"username": email, "password": "a-long-test-password"}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def conv(client, auth) -> int:
    return client.post("/api/conversations", headers=auth).json()["id"]


def say(client, auth, cid, text) -> dict:
    r = client.post(f"/api/conversations/{cid}/messages", json={"content": text}, headers=auth)
    assert r.status_code == 200, r.text
    return r.json()


def consent(client, auth, given=True):
    assert client.put("/api/auth/me/profile", json={"consent_given": given}, headers=auth).status_code == 200


def mine(client, auth) -> list:
    return client.get("/api/preinscriptions", headers=auth).json()


# --- configuration API ------------------------------------------------------------------------------------------------------
def test_each_head_configures_their_institution_only(client, db, auth):
    iit, isb, admin = (staff(client, db, r, f"{r.value}@x.tn") for r in (Role.iit_head, Role.isb_head, Role.admin))
    assert [c["institution"] for c in client.get("/api/agent/config", headers=iit).json()] == ["IIT"]
    assert [c["institution"] for c in client.get("/api/agent/config", headers=admin).json()] == ["IIT", "ISB"]
    body = {"tools": {"creer_preinscription": False}}
    assert client.patch("/api/agent/config/IIT", headers=isb, json=body).status_code == 403
    assert client.get("/api/agent/config/IIT", headers=isb).status_code == 403
    for h, code in ((auth, 403), (staff(client, db, Role.interviewer, "i@x.tn"), 403), (staff(client, db, Role.direction, "d@x.tn"), 403), ({}, 401)):
        assert client.patch("/api/agent/config/IIT", headers=h, json=body).status_code == code
    r = client.patch("/api/agent/config/IIT", headers=iit, json=body).json()
    tool = next(t for t in r["tools"] if t["key"] == "creer_preinscription")
    assert tool["enabled"] is False and tool["requires_confirmation"] is True and r["updated_by"] == "iit_head"
    other = client.get("/api/agent/config/ISB", headers=isb).json()
    assert next(t for t in other["tools"] if t["key"] == "creer_preinscription")["enabled"] is True
    assert db.query(AuditLog).filter(AuditLog.action == "agent_config").count() == 1


@pytest.mark.parametrize("body", [{"tools": {"supprimer_tout": True}}, {"sources": {"inconnue": True}}, {"tools": {"transferer_conseiller": False}},
                                  {"tools": {"creer_preinscription": "non"}}, {"autre": {}}])
def test_invalid_configuration_is_refused_as_a_whole(client, db, body):
    h = staff(client, db, Role.iit_head, "iit@x.tn")
    body = {**body, "sources": {"frais": False, **body.get("sources", {})}}
    assert client.patch("/api/agent/config/IIT", headers=h, json=body).status_code == 422
    assert next(s for s in client.get("/api/agent/config/IIT", headers=h).json()["sources"] if s["key"] == "frais")["enabled"] is True


def test_a_source_switched_off_is_never_quoted(client, db, auth):
    h = staff(client, db, Role.iit_head, "iit@x.tn")
    cid = conv(client, auth)
    assert "6 003" in say(client, auth, cid, f"Quels sont les frais de {LIC} ?")["content"]
    client.patch("/api/agent/config/IIT", headers=h, json={"sources": {"frais": False}})
    for text in (f"Quels sont les frais de {LIC} ?", f"Quel budget pour {LIC} ?", "Les frais augmentent-ils chaque année ?"):
        m = say(client, auth, conv(client, auth), text)
        assert "6 003" not in m["content"] and "667" not in m["content"], text
    client.patch("/api/agent/config/IIT", headers=h, json={"tools": {"consulter_fiche": False}})
    m = say(client, auth, cid, f"Quelles sont les conditions de {LIC} ?")
    assert m["meta"]["action"] == "tool_refused" and m["meta"]["handoff"] is True


def test_configuration_of_one_institution_does_not_affect_the_other(client, db, auth):
    h = staff(client, db, Role.isb_head, "isb@x.tn")
    client.patch("/api/agent/config/ISB", headers=h, json={"tools": {"rechercher_information": False}})
    m = say(client, auth, conv(client, auth), "Quelles spécialités en génie informatique ?")
    assert m["meta"]["action"] == "rag_search"
    m = say(client, auth, conv(client, auth), "Quelles certifications prépare la licence en Business Intelligence ?")
    assert "PL-300" not in m["content"]


# --- explicit confirmation ---------------------------------------------------------------------------------------------------
def test_nothing_is_created_without_an_explicit_yes(client, db, auth):
    consent(client, auth)
    cid = conv(client, auth)
    m = say(client, auth, cid, WANT)
    assert m["meta"]["action"] == "confirm_preinscription" and m["meta"]["replies"][0] == "Oui, je confirme"
    assert "Licence en Informatique" in m["content"] and mine(client, auth) == []
    assert say(client, auth, cid, "Oui, je confirme")["meta"]["action"] == "preinscription_created"
    assert len(mine(client, auth)) == 1 and mine(client, auth)[0]["status"] == "draft"
    say(client, auth, cid, "oui")  # a second "yes" has nothing to confirm
    assert len(mine(client, auth)) == 1
    assert db.query(AuditLog).filter(AuditLog.action == "preinscription_created").count() == 1


@pytest.mark.parametrize("answer", ["Non, annuler", "non", "oui mais combien ça coûte ?", "Quels sont les débouchés ?", "pas d'accord", "j’aime les maths",
                                    "oui oui si je suis admis sinon non merci beaucoup", "la", "لا"])
def test_any_other_answer_drops_the_operation(client, db, auth, answer):
    consent(client, auth)
    cid = conv(client, auth)
    say(client, auth, cid, WANT)
    say(client, auth, cid, answer)
    say(client, auth, cid, "oui")  # too late: the question is no longer open
    assert mine(client, auth) == []


def test_a_vague_ok_is_asked_again(client, db, auth):
    consent(client, auth)
    cid = conv(client, auth)
    say(client, auth, cid, WANT)
    assert say(client, auth, cid, "ok")["meta"]["action"] == "confirm_preinscription" and mine(client, auth) == []
    assert say(client, auth, cid, "d’accord")["meta"]["action"] == "preinscription_created"


@pytest.mark.parametrize("yes", ["oui", "Oui je confirme", "d'accord", "j'accepte", "ey", "n2akked", "نعم", "Oui, je confirme."])
def test_explicit_agreements(yes):
    assert agent_tools.read_answer(yes) == "yes"


def test_everything_is_checked_again_when_the_candidate_confirms(client, db, auth):
    h = staff(client, db, Role.iit_head, "iit@x.tn")
    lic = db.query(Program).filter(Program.name == "Licence en Informatique").one()

    def ask():
        consent(client, auth)
        cid = conv(client, auth)
        assert say(client, auth, cid, WANT)["meta"]["action"] == "confirm_preinscription"
        return cid

    cid = ask()
    consent(client, auth, False)
    assert say(client, auth, cid, "oui")["meta"]["action"] == "need_consent"
    cid = ask()
    client.patch("/api/agent/config/IIT", headers=h, json={"tools": {"creer_preinscription": False}})
    assert say(client, auth, cid, "oui")["meta"]["action"] == "tool_refused"
    client.patch("/api/agent/config/IIT", headers=h, json={"tools": {"creer_preinscription": True}})
    cid = ask()
    lic.active = False
    db.commit()
    assert say(client, auth, cid, "oui")["meta"]["action"] == "ask_program"
    assert mine(client, auth) == []


def test_an_old_confirmation_is_void(client, db, auth, monkeypatch):
    consent(client, auth)
    cid = conv(client, auth)
    say(client, auth, cid, WANT)
    real = time.time()
    monkeypatch.setattr(agent_tools.time, "time", lambda: real + settings.agent_confirm_ttl_minutes * 60 + 5)
    assert say(client, auth, cid, "oui")["meta"]["action"] == "confirmation_expired" and mine(client, auth) == []


def test_a_visitor_cannot_create_anything_nor_forge_a_confirmation(client, db, auth):
    lic = db.query(Program).filter(Program.name == "Licence en Informatique").one().id
    forged = {"confirm": {"tool": "creer_preinscription", "args": {"program": lic}, "at": time.time()}}
    first = client.post("/api/conversations/guest/messages", json={"content": "Bonjour"}).json()
    state = first["state"]
    state["memory"]["pending"] = forged
    r = client.post("/api/conversations/guest/messages", json={"content": "oui", "state": state}).json()
    assert r["meta"]["action"] == "need_account" and db.query(PreRegistration).count() == 0
    # attached to an account, the forged confirmation is gone
    consent(client, auth)
    c = client.post("/api/conversations/claim", headers=auth, json={"consent": True, "claim": first["state"]["claim"],
                    "exchanges": [{"question": "Bonjour", "answer": first["content"]}], "state": state})
    assert c.status_code == 201, c.text
    say(client, auth, c.json()["conversation_id"], "oui")
    assert mine(client, auth) == []


def test_a_team_account_cannot_preregister_through_the_agent(client, db):
    h = staff(client, db, Role.interviewer, "i@x.tn")
    consent(client, h)
    assert say(client, h, conv(client, h), WANT)["meta"]["action"] == "tool_refused"


# --- limits --------------------------------------------------------------------------------------------------------------------
def test_changes_of_data_are_limited_per_hour(client, db, auth, monkeypatch):
    monkeypatch.setattr(settings, "agent_max_writes_per_hour", 1)
    consent(client, auth)
    cid = conv(client, auth)
    say(client, auth, cid, WANT)
    say(client, auth, cid, "oui")
    cid = conv(client, auth)  # a new conversation does not reset the limit
    assert say(client, auth, cid, "Je veux m’inscrire en génie civil")["meta"]["tools"][-1]["reason"] == "write_limited"
    assert len(mine(client, auth)) == 1


def test_calls_are_limited_per_minute_but_a_human_stays_reachable(client, db, auth, monkeypatch):
    monkeypatch.setattr(settings, "agent_max_calls_per_minute", 2)
    cid = conv(client, auth)
    for _ in range(2):
        assert say(client, auth, cid, f"Quels sont les frais de {LIC} ?")["meta"]["action"] == "rag_frais"
    m = say(client, auth, cid, f"Quels sont les frais de {LIC} ?")
    assert m["meta"]["tools"][-1]["reason"] == "rate_limited" and "6 003" not in m["content"]
    assert say(client, auth, cid, "Je veux parler à un conseiller")["meta"]["action"] == "human_handoff"


def context(db, **kw):
    from app.agents import profile
    from app.core.dates import tn_today
    from app.services import agent_config, session_memory

    return agent_tools.Context(db=db, user=None, lang="fr", profile=profile.empty(), mem=session_memory.empty(), today=tn_today(),
                               config=agent_config.load(db), **kw)


def test_repeated_unknown_and_malformed_calls_are_refused(db):
    ctx = context(db)
    ask = {"question": "Quelles spécialités en génie informatique ?"}
    assert agent_tools.run(ctx, "rechercher_information", ask).status == "ok"
    assert agent_tools.run(ctx, "rechercher_information", ask).reason == "repeated_call"
    assert agent_tools.run(ctx, "supprimer_dossier", {}).reason == "unknown_tool"
    assert agent_tools.run(ctx, "creer_preinscription", {"program": 1, "user_id": 2}).reason == "invalid_args"
    ctx.calls = [{"tool": "x", "args": {}, "status": "ok"}] * settings.agent_max_calls_per_turn
    assert agent_tools.run(ctx, "recommander_formations", {}).reason == "too_many_calls"


def test_a_failing_tool_leaves_nothing_behind(client, db, auth, monkeypatch):
    consent(client, auth)
    cid = conv(client, auth)
    say(client, auth, cid, WANT)

    def broken(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(agent_tools, "audit", broken)  # after the insertion
    assert say(client, auth, cid, "oui")["meta"]["action"] == "tool_error" and mine(client, auth) == []


def test_calls_are_recorded_without_personal_data(client, db, auth):
    say(client, auth, conv(client, auth), "Mon numéro est 22 345 678, quelles spécialités en génie informatique ?")
    row = db.query(AgentToolCall).one()
    assert row.tool == "rechercher_information" and row.decided_by == "rule" and "345" not in json.dumps(row.args)


# --- choice of a tool -----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, action", [
    ("Quelle est la date limite d'inscription au MBA ?", "rag_search"),  # a question about registering is not a request to register
    ("Y a-t-il un entretien pour l'architecture ?", "rag_search"),
    ("Proposez-vous un logement universitaire ?", "no_source_handoff"),
    ("Comparer génie civil et génie mécanique", "compare"),
    ("Je voudrais m'inscrire en génie civil, c'est possible ?", "confirm_preinscription"),
    ("Comment réserver mon entretien ?", "explain_rdv"),
])
def test_rules_choose_the_right_tool(client, db, auth, text, action):
    consent(client, auth)
    assert say(client, auth, conv(client, auth), text)["meta"]["action"] == action


def fake_llm(monkeypatch, answer):
    seen = []

    def post(messages, **kw):
        seen.append(messages)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, str) else json.dumps(answer)

    monkeypatch.setattr(settings, "llm_enabled", True)
    monkeypatch.setattr(llm, "_post", post)
    return seen


VAGUE = "parlez un peu du coté argent chez eux pour génie civil"


def test_the_llm_chooses_when_the_rules_do_not_recognise_the_request(client, db, auth, monkeypatch):
    seen = fake_llm(monkeypatch, {"raison": "demande un tarif", "outil": "consulter_fiche", "formations": ["Génie Civil"], "sujets": ["frais"]})
    m = say(client, auth, conv(client, auth), VAGUE)
    assert m["meta"]["action"] == "rag_frais" and "5 004" in m["content"] and m["meta"]["tools"][0]["decided_by"] == "llm"
    say(client, auth, conv(client, auth), f"Quels sont les frais de {LIC} ?")
    assert len(seen) == 1  # a clear request costs no call to the LLM


def test_the_llm_can_never_write_without_the_confirmation(client, db, auth, monkeypatch):
    fake_llm(monkeypatch, {"outil": "creer_preinscription", "formations": ["Génie Civil"]})
    consent(client, auth)
    m = say(client, auth, conv(client, auth), VAGUE)
    assert m["meta"]["action"] == "confirm_preinscription" and mine(client, auth) == []


@pytest.mark.parametrize("answer", [TimeoutError("slow"), "je ne sais pas", {"outil": "supprimer"}, {"outil": "aucun"},
                                    {"outil": "consulter_fiche", "formations": ["Génie Spatial"], "sujets": ["frais"]},
                                    {"outil": "consulter_fiche", "formations": "Génie Civil"}, {"outil": ["x"]}, [1, 2]])
def test_an_unusable_choice_of_the_llm_is_ignored(client, db, auth, monkeypatch, answer):
    fake_llm(monkeypatch, answer)
    m = say(client, auth, conv(client, auth), VAGUE)
    assert m["content"] and m["meta"]["tools"] == []


def test_an_answer_worded_by_the_llm_keeps_the_official_figures(client, db, auth, monkeypatch):
    monkeypatch.setattr(settings, "rag_llm_answer", True)
    q = "Les inscriptions au MBA : quelle date limite ?"
    fake_llm(monkeypatch, "Les inscriptions au MBA sont ouvertes jusqu'au 1er octobre.")
    assert "sont ouvertes" in say(client, auth, conv(client, auth), q)["content"]
    fake_llm(monkeypatch, "Les inscriptions au MBA sont ouvertes jusqu'au 25 novembre.")
    m = say(client, auth, conv(client, auth), q)
    assert "25" not in m["content"] and "1er octobre" in m["content"] and m["meta"]["rag"]["worded_by"] == "passages"


def test_memory_shows_no_leftover_after_a_confirmation(client, db, auth):
    consent(client, auth)
    cid = conv(client, auth)
    say(client, auth, cid, WANT)
    say(client, auth, cid, "oui")
    db.expire_all()
    assert db.query(SessionMemory).filter(SessionMemory.conversation_id == cid).one().data["pending"] is None
