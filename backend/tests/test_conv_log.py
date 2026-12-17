"""Readable conversation history (.log): one line per message, never breaks the chat, visitors off by default."""

from app.core.config import settings
from app.services import conv_log


def _lines(path):
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def test_chat_messages_are_written_to_the_log(client, auth, tmp_path, monkeypatch):
    log = tmp_path / "logs" / "conversations.log"
    monkeypatch.setattr(settings, "conversation_log_path", str(log))
    cid = client.post("/api/conversations", headers=auth).json()["id"]
    r = client.post(f"/api/conversations/{cid}/messages", json={"content": "J'hésite\nentre Prépa et Licence"}, headers=auth)
    assert r.status_code == 200
    lines = _lines(log)
    assert len(lines) == 2  # question + answer, a multi-line message stays on one line
    assert f"chat conv={cid} test.candidate@example.com | CANDIDAT  : J'hésite entre Prépa et Licence" in lines[0]
    assert "| ASSISTANT : " in lines[1] and "[sans LLM | action : " in lines[1]
    assert lines[0].startswith("[20")


def test_log_disabled_or_broken_never_breaks_the_chat(client, auth, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "conversation_log_path", "")
    cid = client.post("/api/conversations", headers=auth).json()["id"]
    assert client.post(f"/api/conversations/{cid}/messages", json={"content": "bonjour"}, headers=auth).status_code == 200
    blocker = tmp_path / "not_a_folder"
    blocker.write_text("x")
    monkeypatch.setattr(settings, "conversation_log_path", str(blocker / "conversations.log"))  # cannot be created
    assert client.post(f"/api/conversations/{cid}/messages", json={"content": "bonjour"}, headers=auth).status_code == 200


def test_visitors_are_not_logged_unless_enabled_and_then_masked(client, tmp_path, monkeypatch):
    log = tmp_path / "conversations.log"
    monkeypatch.setattr(settings, "conversation_log_path", str(log))
    assert client.post("/api/conversations/guest/messages", json={"content": "bonjour"}).status_code == 200
    assert _lines(log) == []
    monkeypatch.setattr(settings, "conversation_log_guests", True)
    client.post("/api/conversations/guest/messages", json={"content": "mon mail est ali@example.com"})
    lines = _lines(log)
    assert lines and "visiteur (sans compte)" in lines[0] and "ali@example.com" not in lines[0]


def test_interview_channel_ready_for_sa79():
    text = conv_log.line("assistant", "Pourquoi cette formation ?", channel="entretien", who="candidat@example.com",
                         conv_id=7, meta={"action": "question_1"})
    assert "entretien conv=7 candidat@example.com | ASSISTANT : Pourquoi cette formation ?" in text
    assert text.endswith("[sans LLM | action : question_1]")
