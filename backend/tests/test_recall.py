"""The agent remembers what the candidate said in the conversation (first name, level, subjects...) and can repeat it."""

from app.agents.language import intents_in
from app.agents.profile import find_name


def _chat(client, auth, cid, text):
    r = client.post(f"/api/conversations/{cid}/messages", json={"content": text}, headers=auth)
    assert r.status_code == 200, r.text
    return r.json()


def _conv(client, auth) -> int:
    return client.post("/api/conversations", headers=auth).json()["id"]


def test_find_name():
    assert find_name("esmi yosr nheb nkamel 9rayti") == "Yosr"
    assert find_name("Je m'appelle Hélène") == "Hélène"
    assert find_name("bonjour, mon prénom est Ahmed") == "Ahmed"
    assert find_name("اسمي يسر") == "يسر"
    assert find_name("chno esmi ?") is None
    assert find_name("esmi chnowa ?") is None


def test_recall_intent():
    assert "recall" in intents_in("chno esmi ?")
    assert "recall" in intents_in("Quel est mon nom ?")
    assert "recall" in intents_in("tu te souviens de ma moyenne ?")
    assert "recall" not in intents_in("esmi yosr nheb nkamel 9rayti")


def test_name_is_remembered_and_repeated(client, auth):
    cid = _conv(client, auth)
    first = _chat(client, auth, cid, "esmi yosr nheb nkamel 9rayti chno tensa7ni")
    assert first["content"].startswith("Tcharrafna ya Yosr")
    again = _chat(client, auth, cid, "chno esmi ?")
    assert again["meta"]["action"] == "recall"
    assert again["content"] == "Esmek Yosr."


def test_unknown_name_is_not_invented(client, auth):
    cid = _conv(client, auth)
    _chat(client, auth, cid, "Bonjour")
    r = _chat(client, auth, cid, "Quel est mon nom ?")
    assert r["meta"]["action"] == "recall" and "pas encore dit votre prénom" in r["content"]


def test_summary_of_what_was_said(client, auth):
    cid = _conv(client, auth)
    _chat(client, auth, cid, "Je m'appelle Yosr, j'ai un bac math et j'aime l'informatique")
    r = _chat(client, auth, cid, "Tu te souviens de ce que je t'ai dit ?")
    assert r["meta"]["action"] == "recall"
    assert "Yosr" in r["content"] and "Bac math" in r["content"] and "informatique" in r["content"]


def test_names_do_not_leak_between_conversations(client, auth):
    _chat(client, auth, _conv(client, auth), "esmi Yosr")
    r = _chat(client, auth, _conv(client, auth), "chno esmi ?")
    assert r["content"] == "Mazelt ma 9oltlich esmek."


def test_visitor_name_travels_with_the_state(client):
    r1 = client.post("/api/conversations/guest/messages", json={"content": "esmi Yosr"})
    assert r1.status_code == 200, r1.text
    r2 = client.post("/api/conversations/guest/messages", json={"content": "chno esmi ?", "state": r1.json()["state"]})
    assert r2.json()["content"] == "Esmek Yosr."


def test_any_stated_information_is_recalled(client, auth):
    cid = _conv(client, auth)
    _chat(client, auth, cid, "J'ai 14 de moyenne au bac")
    r = _chat(client, auth, cid, "Quelle est ma moyenne ?")
    assert r["meta"]["action"] == "recall" and "14" in r["content"]


def test_stated_information_is_recalled_in_arabizi(client, auth):
    cid = _conv(client, auth)
    _chat(client, auth, cid, "nheb nkhdem fil cybersécurité ba3d el 9raya")
    _chat(client, auth, cid, "3andi 15 fil maths")
    r = _chat(client, auth, cid, "9addech 3andi fil maths ?")
    assert r["meta"]["action"] == "recall" and "15" in r["content"]


def test_a_question_is_never_quoted_as_a_fact(client, auth):
    cid = _conv(client, auth)
    _chat(client, auth, cid, "Quelle moyenne faut-il pour la licence en informatique ?")
    r = _chat(client, auth, cid, "Quelle est ma moyenne ?")
    assert r["meta"]["action"] != "recall" or "faut-il" not in r["content"]


def test_formation_questions_still_answered_normally(client, auth):
    cid = _conv(client, auth)
    _chat(client, auth, cid, "J'aime l'informatique")
    r = _chat(client, auth, cid, "Quelles sont les conditions de la licence en informatique ?")
    assert r["meta"]["action"] != "recall"


def test_only_the_relevant_part_is_quoted_and_goals_are_recalled(client, auth):
    cid = _conv(client, auth)
    _chat(client, auth, cid, "esmi yosr, 3andi bac math w moyenti 14.5")
    _chat(client, auth, cid, "nheb nkhdem fil intelligence artificielle")
    r = _chat(client, auth, cid, "9addech moyenti ?")
    assert r["meta"]["action"] == "recall" and "moyenti 14.5" in r["content"] and "bac math" not in r["content"]
    r = _chat(client, auth, cid, "chnowa nheb nkhdem ?")
    assert r["meta"]["action"] == "recall" and "intelligence artificielle" in r["content"]


def test_free_information_is_recalled(client, auth):
    cid = _conv(client, auth)
    _chat(client, auth, cid, "J'habite à Sfax")
    r = _chat(client, auth, cid, "Où j'habite ?")
    assert r["meta"]["action"] == "recall" and "Sfax" in r["content"]
