"""A visitor who signs up / signs in can keep the previous conversation: explicit consent + proof that it is theirs."""

import time

import pytest

from app.api.routes import conversations as conv_routes
from app.core.config import settings
from app.services import guest_claim
from tests.conftest import register

GUEST = "/api/conversations/guest/messages"
CLAIM = "/api/conversations/claim"


@pytest.fixture(autouse=True)
def _fresh_rate_limit():
    """The visitor rate limit is per process: do not let these tests use up the budget of the others."""
    conv_routes._guest_hits.clear()
    yield
    conv_routes._guest_hits.clear()


def chat_as_guest(client, *questions):
    """Talk as a visitor like the browser does; returns (exchanges, last state)."""
    state, exchanges = None, []
    for q in questions:
        r = client.post(GUEST, json={"content": q, "state": state})
        assert r.status_code == 200, r.text
        state = r.json()["state"]
        exchanges.append({"question": q, "answer": r.json()["content"]})
    return exchanges, state


def body(exchanges, state, consent=True):
    return {"consent": consent, "claim": state["claim"], "exchanges": exchanges, "state": state}


def test_guest_answers_carry_a_signed_receipt(client):
    exchanges, state = chat_as_guest(client, "Bonjour", "Je m'appelle Yosr")
    claim = state["claim"]
    assert claim["n"] == 2 and len(claim["tag"]) == 64
    assert guest_claim.verify(claim, [(e["question"], e["answer"]) for e in exchanges])


def test_claim_with_consent_moves_the_conversation_to_the_account(client, auth):
    exchanges, state = chat_as_guest(client, "Bonjour, je m'appelle Yosr", "J'aime les maths")
    r = client.post(CLAIM, json=body(exchanges, state), headers=auth)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["messages"] == 4 and out["memory_kept"] is True
    conv = client.get(f"/api/conversations/{out['conversation_id']}", headers=auth).json()
    assert [m["content"] for m in conv["messages"]][::2] == ["Bonjour, je m'appelle Yosr", "J'aime les maths"]
    # The agent goes on with what the visitor said: the name was carried over with the profile and memory.
    reply = client.post(f"/api/conversations/{out['conversation_id']}/messages", json={"content": "Quel est mon nom ?"}, headers=auth)
    assert "Yosr" in reply.json()["content"]


def test_no_consent_no_attachment(client, auth):
    exchanges, state = chat_as_guest(client, "Bonjour")
    for consent in (False, None):
        r = client.post(CLAIM, json={**body(exchanges, state), "consent": consent} if consent is not None else
                        {k: v for k, v in body(exchanges, state).items() if k != "consent"}, headers=auth)
        assert r.status_code in (400, 422)
    assert client.get("/api/conversations", headers=auth).json() == []


def test_changed_added_or_removed_messages_are_refused(client, auth):
    exchanges, state = chat_as_guest(client, "Bonjour", "Quels sont les frais ?")
    changed = [exchanges[0], {**exchanges[1], "answer": "Tout est gratuit."}]
    added = exchanges + [{"question": "Inventé", "answer": "Inventé"}]
    for ex in (changed, added, exchanges[:1]):
        assert client.post(CLAIM, json=body(ex, state), headers=auth).status_code == 403


def test_forged_receipt_is_refused(client, auth):
    exchanges, state = chat_as_guest(client, "Bonjour")
    forged = {**state, "claim": {**state["claim"], "tag": "0" * 64}}
    assert client.post(CLAIM, json=body(exchanges, forged), headers=auth).status_code == 403
    other_sid = {**state, "claim": {**state["claim"], "sid": "someone-else"}}
    assert client.post(CLAIM, json=body(exchanges, other_sid), headers=auth).status_code == 403


def test_a_session_is_attached_once_only(client, auth):
    exchanges, state = chat_as_guest(client, "Bonjour")
    assert client.post(CLAIM, json=body(exchanges, state), headers=auth).status_code == 201
    assert client.post(CLAIM, json=body(exchanges, state), headers=auth).status_code == 409
    other = register(client, "other.candidate@example.com")
    assert client.post(CLAIM, json=body(exchanges, state), headers=other).status_code == 409


def test_requires_an_account(client):
    exchanges, state = chat_as_guest(client, "Bonjour")
    assert client.post(CLAIM, json=body(exchanges, state)).status_code == 401


def test_too_old_session_is_refused(client, auth, monkeypatch):
    exchanges, state = chat_as_guest(client, "Bonjour")
    later = time.time() + settings.guest_claim_max_age_minutes * 60 + 5
    monkeypatch.setattr(guest_claim.time, "time", lambda: later)
    assert client.post(CLAIM, json=body(exchanges, state), headers=auth).status_code == 410


def test_tampered_profile_is_cleaned(client, auth):
    exchanges, state = chat_as_guest(client, "Bonjour")
    state = {**state, "profile": {"name": {"x": 1}, "subjects": "not-a-list", "evil": "x"}}
    r = client.post(CLAIM, json=body(exchanges, state), headers=auth)
    assert r.status_code == 201
    conv_id = r.json()["conversation_id"]
    reply = client.post(f"/api/conversations/{conv_id}/messages", json={"content": "Bonjour"}, headers=auth)
    assert reply.status_code == 200


def test_new_receipt_when_the_browser_sends_garbage(client):
    r = client.post(GUEST, json={"content": "Bonjour", "state": {"claim": {"sid": 3, "tag": "x"}}})
    assert r.status_code == 200 and r.json()["state"]["claim"]["n"] == 1
