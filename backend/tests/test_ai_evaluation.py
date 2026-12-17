"""SA-80 - evaluation of the AI interview: a workflow with Gemma as the judge (LLM as a judge), guardrails, score computed by
the code, human validation by the team, metrics of the judge, .log file and CSV export."""

import json
import re

from sqlalchemy import select

import test_planning as tp  # module import: its tests are not collected twice
from test_ai_interview import LONG, _candidate, _db
from app.agents import llm
from app.core.config import settings
from app.models.models import AuditLog, InterviewEvaluation, Role
from app.services.ai_evaluation import dedicated, guard_level, level_score, norm, quote_found, weighted_score

A = "/api/ai-interview"
QUOTE = "j'ai déjà réalisé un petit site web"  # word for word in LONG
LEVELS = {"Motivation": 4, "Logique & algorithmique": 2, "Communication": 3, "Projet professionnel": 3}
# Licence en Informatique (SA-78): Motivation 20 %, Logique 35 %, Communication 15 %, Projet 30 %
EXPECTED = round((20 * 100 + 35 * 100 / 3 + 15 * 200 / 3 + 30 * 200 / 3) / 100)  # = 62


def _interview(client, email="sami@example.com", first=""):
    """A candidate who finished the interview (LLM off: the rule leads it; the evaluation waits).
    `first`: a short first answer to question 1 (the rule then asks a follow-up)."""
    h, pre, prog = _candidate(client, email)
    v = client.post(f"{A}/start", headers=h).json()
    if first:
        v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": first}).json()
    while v["status"] != "completed":
        v = client.post(f"{A}/{v['id']}/answer", headers=h, json={"text": LONG}).json()
    return h, pre


class Judge:
    """Fake Gemma: answers each kind of request of the workflow (answers / one criterion / report)."""

    def __init__(self, monkeypatch, levels=None, criterion=None, report=None, down=False):
        self.calls = {"answers": 0, "criterion": 0, "report": 0}
        self.prompts = []
        monkeypatch.setattr(settings, "llm_enabled", True)
        levels = levels or LEVELS

        def post(messages, **kw):
            assert kw.get("temperature") == 0.0  # stable evaluation
            system, user = messages[0]["content"], messages[1]["content"]
            self.prompts.append(user)
            if down:
                raise TimeoutError("kaggle off")
            if system.startswith("Tu vérifies"):
                self.calls["answers"] += 1
                nums = [int(n) for n in re.findall(r"^Question (\d+) \(", user, re.M)]
                return json.dumps({"reponses": [{"question": n, "pertinence": 0.9, "presents": [1], "pertinence_premiere": 0.2,
                                                 "presents_premiere": []} for n in nums]})
            if "UN critère" in system:
                self.calls["criterion"] += 1
                name = re.search(r"Critère : (.+?) : ", user).group(1)
                if criterion:
                    return criterion(name, self.calls["criterion"])
                return json.dumps({"niveau": levels[name], "citation": QUOTE, "justification": f"{name} : réponse illustrée."})
            self.calls["report"] += 1
            return json.dumps(report or {
                "points_forts": [{"texte": "Projet concret déjà réalisé.", "preuve": "un petit site web pour mon lycée"}],
                "points_a_verifier": [{"texte": "Logique à vérifier à l'oral.", "preuve": ""},
                                      {"texte": "Aime les robots.", "preuve": "je construis des robots"}]})  # invented: removed
        monkeypatch.setattr(llm, "_post", post)


def _team(client, role=Role.interviewer, email="iv@example.com"):
    h, _ = tp._team(client, role, email)
    return h


def _eval(client, iv, pre):
    return client.get(f"/api/interviews/candidates/{pre}/evaluation", headers=iv).json()


def test_quotes_and_score_are_computed_by_the_code():
    assert quote_found("J’ai déjà RÉALISÉ un petit site web.", LONG) and not quote_found("un site", "autre chose")
    assert not quote_found("web", LONG)  # one word is not a proof
    assert norm("« Très   bien »") == "tres bien"
    assert [round(level_score(n)) for n in (1, 2, 3, 4)] == [0, 33, 67, 100]
    rows = [{"weight": 25, "lvl": 4}, {"weight": 30, "lvl": 3}, {"weight": 20, "lvl": 3}, {"weight": 25, "lvl": None}]
    assert weighted_score(rows, "lvl") == round((25 * 100 + 50 * 200 / 3) / 75)  # the non-evaluable criterion is left out


def test_llm_off_the_evaluation_waits_and_the_candidate_never_sees_it(client):
    h, pre = _interview(client)
    ev = _db().scalars(select(InterviewEvaluation)).first()
    assert ev.status == "pending" and ev.error == "llm_disabled"  # started automatically at the end of the interview
    assert client.get(f"/api/interviews/candidates/{pre}/evaluation", headers=h).status_code == 403
    assert "ai_evaluation" not in json.dumps(client.get(f"{A}/current", headers=h).json())
    assert _eval(client, _team(client), pre)["status"] == "pending"


def test_gemma_judges_the_code_checks_and_computes(client, monkeypatch, tmp_path):
    logf = tmp_path / "logs" / "evaluations.log"
    monkeypatch.setattr(settings, "evaluation_log_path", str(logf))
    _, pre = _interview(client)
    iv = _team(client)
    judge = Judge(monkeypatch)
    r = client.post(f"/api/interviews/candidates/{pre}/evaluation", headers=iv)
    assert r.status_code == 202
    e = _eval(client, iv, pre)
    assert e["status"] == "done" and e["llm"] == settings.llm_model
    assert judge.calls == {"answers": 1, "criterion": 4, "report": 1}  # 1 + one per criterion + 1
    crit = {c["name"]: c for c in e["criteria"]}
    assert {n: c["llm_level"] for n, c in crit.items()} == LEVELS and crit["Motivation"]["llm_label"] == "Très bien"
    assert crit["Motivation"]["quote"] == QUOTE and crit["Communication"]["questions"] == [1, 2, 3, 4, 5, 6]
    assert e["score_llm"] == EXPECTED and e["score_final"] is None  # computed by the code, validated later by a human
    a = e["answers"][0]
    assert a["pertinence"] == 0.9 and a["judged"] and a["coverage"] == round(100 / (len(a["present"]) + len(a["missing"])))
    assert e["report"]["source"] == "llm" and len(e["report"]["strengths"]) == 1
    assert [p["text"] for p in e["report"]["to_check"]] == ["Logique à vérifier à l'oral."]  # invented proof removed
    m = e["metrics"]
    assert m["hallucination_rate"] == 0 and m["quotes"] == 4 and m["faithfulness"] == 0.5 and m["stability"] is None
    assert e["qcm"]["good"] == 12 and "note" in e
    team = client.get(f"/api/interviews/candidates/{pre}", headers=iv).json()
    assert team["ai_evaluation"]["score_llm"] == EXPECTED
    assert _db().scalars(select(AuditLog).where(AuditLog.action == "ai_evaluation_done")).first() is not None
    lines = logf.read_text(encoding="utf-8").splitlines()
    assert "EN ATTENTE : llm_disabled" in lines[0]
    assert f"score IA {EXPECTED}/100" in lines[1] and "Motivation 4/4 (Très bien)" in lines[1] and "citations inventées 0/4" in lines[1]


def test_guardrails_refuse_invented_quotes_bad_levels_and_admission_words(client, monkeypatch):
    _, pre = _interview(client)
    iv = _team(client)

    def criterion(name, n):
        if name == "Motivation":  # invented quote twice -> non évaluable
            return json.dumps({"niveau": 4, "citation": "je rêve d'être pilote depuis toujours", "justification": "Très motivé."})
        if name == "Logique & algorithmique":  # out of the grid, then unreadable
            return json.dumps({"niveau": 7, "citation": QUOTE, "justification": "x"}) if n % 2 else "pas du JSON"
        if name == "Communication":  # speaks about admission
            return json.dumps({"niveau": 3, "citation": QUOTE, "justification": "Il sera admis sans problème."})
        return json.dumps({"niveau": "non_evaluable", "citation": "", "justification": "Pas de question sur le projet."})  # Projet
    Judge(monkeypatch, criterion=criterion)
    client.post(f"/api/interviews/candidates/{pre}/evaluation", headers=iv)
    e = _eval(client, iv, pre)
    crit = {c["name"]: c for c in e["criteria"]}
    assert all(c["llm_level"] is None and c["llm_label"] == "Non évaluable" for c in crit.values())
    assert crit["Motivation"]["refused"] == ["citation introuvable dans les réponses"] * 2
    assert "hors de la grille" in crit["Logique & algorithmique"]["refused"][0]
    assert "admission" in crit["Communication"]["refused"][0]
    projet = crit["Projet professionnel"]  # "non évaluable" accepted only when no question of the interview was about it
    asked_about_it = any(a["category"] == "projet" for a in e["answers"])
    assert (projet["refused"] != []) == asked_about_it
    if asked_about_it:
        assert "portaient sur ce critère" in projet["refused"][0] and "Le conseiller choisit le niveau" in projet["justification"]
    assert e["score_llm"] is None and e["metrics"]["evaluable"] == 0
    assert e["metrics"]["invented_quotes"] == 2 and e["metrics"]["hallucination_rate"] == round(2 / 5, 2)  # 5 quotes given, 2 invented


def test_gemma_down_keeps_the_previous_result_and_stability_is_measured(client, monkeypatch):
    _, pre = _interview(client)
    iv = _team(client)
    Judge(monkeypatch)
    client.post(f"/api/interviews/candidates/{pre}/evaluation", headers=iv)
    Judge(monkeypatch, down=True)
    client.post(f"/api/interviews/candidates/{pre}/evaluation", headers=iv)
    e = _eval(client, iv, pre)
    assert e["status"] == "done" and e["error"] == "llm_unavailable" and e["score_llm"] == EXPECTED and e["runs"] == 1
    Judge(monkeypatch)
    client.post(f"/api/interviews/candidates/{pre}/evaluation", headers=iv)
    e = _eval(client, iv, pre)
    assert e["runs"] == 2 and e["metrics"]["stability"] == 1.0 and e["error"] is None


def test_report_written_by_the_code_when_gemma_writes_nothing_usable(client, monkeypatch):
    _, pre = _interview(client)
    iv = _team(client)
    Judge(monkeypatch, report={"points_forts": [{"texte": "Il est admis.", "preuve": QUOTE}], "points_a_verifier": []})
    client.post(f"/api/interviews/candidates/{pre}/evaluation", headers=iv)
    rep = _eval(client, iv, pre)["report"]
    assert rep["source"] == "rule" and rep["strengths"][0]["text"].startswith("Motivation : très bien")
    assert any(p["text"].startswith("Logique & algorithmique : passable") for p in rep["to_check"])


def test_human_validation_final_score_and_agreement(client, monkeypatch, tmp_path):
    logf = tmp_path / "evaluations.log"
    monkeypatch.setattr(settings, "evaluation_log_path", str(logf))
    _, pre = _interview(client)
    iv = _team(client)
    url = f"/api/interviews/candidates/{pre}/evaluation/validate"
    assert client.post(url, headers=iv, json={"criteria": []}).status_code == 409  # nothing to validate yet (pending)
    Judge(monkeypatch)
    client.post(f"/api/interviews/candidates/{pre}/evaluation", headers=iv)
    bad = client.post(url, headers=iv, json={"criteria": [{"criterion": "Logique & algorithmique", "level": 3}]})
    assert bad.status_code == 422 and "Expliquez" in bad.json()["detail"]  # a correction needs a reason
    assert client.post(url, headers=iv, json={"criteria": [{"criterion": "Inconnu", "level": 3}]}).status_code == 422
    assert client.post(url, headers=iv, json={"criteria": [{"criterion": "Motivation", "level": 5}]}).status_code == 422
    e = client.post(url, headers=iv, json={"criteria": [
        {"criterion": "Logique & algorithmique", "level": 3, "note": "Démarche correcte à l'oral."}]}).json()
    crit = {c["name"]: c for c in e["criteria"]}
    assert crit["Logique & algorithmique"]["human_level"] == 3 and crit["Motivation"]["human_level"] == 4  # kept as proposed
    assert e["score_final"] == round((20 * 100 + 35 * 200 / 3 + 15 * 200 / 3 + 30 * 200 / 3) / 100)
    assert e["metrics"]["agreement_exact"] == 0.75 and e["metrics"]["agreement_within_one"] == 1.0
    assert e["validated_by"] and e["validated_at"]
    assert "VALIDATION iv@example.com" in logf.read_text(encoding="utf-8") and "accord exact 3/4" in logf.read_text(encoding="utf-8")
    client.post(f"/api/interviews/candidates/{pre}/evaluation", headers=iv)  # regenerated: the team validates again
    assert _eval(client, iv, pre)["validated_at"] is None


def test_metrics_csv_export_and_rights(client, monkeypatch):
    h, pre = _interview(client)
    iv = _team(client)
    Judge(monkeypatch)
    client.post(f"/api/interviews/candidates/{pre}/evaluation", headers=iv)
    client.post(f"/api/interviews/candidates/{pre}/evaluation/validate", headers=iv, json={"criteria": []})  # all accepted
    m = client.get("/api/interviews/evaluations/metrics", headers=iv).json()
    assert m["evaluations"] == 1 and m["validated"] == 1 and m["mean_score_llm"] == EXPECTED
    assert m["hallucination_rate"] == {"value": 0.0, "count": 4} and m["agreement_exact"]["value"] == 1.0
    r = client.get("/api/interviews/evaluations/export.csv", headers=iv)
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    text = r.content.decode("utf-8")
    assert text.startswith("﻿")  # Excel opens the accents correctly
    header, row = text.lstrip("﻿").splitlines()[:2]
    assert "Motivation (IA)" in header and "Motivation (conseiller)" in header and "Score IA /100" in header
    assert f";{EXPECTED};{EXPECTED};" in row and "Licence en Informatique" in row
    isb = _team(client, Role.isb_head, "isb@example.com")  # an IIT formation: not in the ISB head's scope
    assert client.get("/api/interviews/evaluations/metrics", headers=isb).json()["evaluations"] == 0
    for url in ("/api/interviews/evaluations/metrics", "/api/interviews/evaluations/export.csv"):
        assert client.get(url, headers=h).status_code == 403  # never the candidate
    assert client.post(f"/api/interviews/candidates/{pre}/evaluation", headers=h).status_code == 403


def test_a_short_first_answer_and_its_follow_up_are_shown_and_count_for_communication(client, monkeypatch):
    _, pre = _interview(client, first="Je suis en terminale.")  # 4 words: the rule asks a follow-up
    iv = _team(client)
    judge = Judge(monkeypatch)
    client.post(f"/api/interviews/candidates/{pre}/evaluation", headers=iv)
    e = _eval(client, iv, pre)
    q1, q2 = e["answers"][0], e["answers"][1]
    assert q1["followups"] == 1 and q1["first_answer"] == "Je suis en terminale."
    assert q1["first_pertinence"] == 0.2 and q1["first_coverage"] == 0 and q1["pertinence"] == 0.9  # before / after
    assert q2["followups"] == 0 and q2["first_answer"] is None and q2["first_pertinence"] is None
    answers_prompt = judge.prompts[0]
    assert "Première réponse du candidat : Je suis en terminale." in answers_prompt
    assert "Réponse du candidat après la relance : " + LONG in answers_prompt
    communication = next(u for u in judge.prompts if "Critère : Communication" in u)
    assert "Relances nécessaires : 1 sur 6 questions (questions 1)" in communication
    assert "Relances nécessaires" not in next(u for u in judge.prompts if "Critère : Motivation" in u)


def test_non_evaluable_is_refused_when_questions_were_asked_about_the_criterion():
    items = [{"category": "motivation"}, {"category": "connaissances"}]
    assert dedicated("Motivation", items) and dedicated("Connaissances", items) and dedicated("Communication", items)
    assert not dedicated("Projet professionnel", items)  # no question about the project: "non évaluable" is possible
    na = {"niveau": "non_evaluable", "citation": "", "justification": "Le candidat n'a pas répondu."}
    verdict, why = guard_level(na, LONG, allow_na=False)
    assert verdict is None and "niveau 1" in why
    verdict, why = guard_level(na, LONG, allow_na=True)
    assert why is None and verdict["level"] is None
    off_topic = {"niveau": 1, "citation": QUOTE, "justification": "Réponse sans rapport avec la question."}
    assert guard_level(off_topic, LONG, allow_na=False)[0]["level"] == 1  # an answer beside the question = level 1


def test_the_page_is_told_when_the_score_rests_on_fewer_criteria(client, monkeypatch):
    _, pre = _interview(client)
    iv = _team(client)
    Judge(monkeypatch, levels={**LEVELS, "Communication": "non_evaluable"})  # refused twice (all answers count), left to the team
    client.post(f"/api/interviews/candidates/{pre}/evaluation", headers=iv)
    e = _eval(client, iv, pre)
    assert e["score_basis"] == {"criteria": 4, "llm": 3, "final": None}
    e = client.post(f"/api/interviews/candidates/{pre}/evaluation/validate", headers=iv,
                    json={"criteria": [{"criterion": "Communication", "level": 2}]}).json()  # the human chooses the level
    assert e["score_basis"]["final"] == 4 and e["score_final"] is not None


def test_the_metrics_script_kappa_and_report():
    from app.tools.metriques_evaluation import agreement, build_report, cohen_kappa
    assert cohen_kappa([(1, 1), (2, 2), (3, 3), (4, 4)]) == 1.0  # perfect agreement
    pairs = [(3, 3), (4, 4), (3, 3), (3, 3), (3, 2), (1, 1), (2, 2), (1, 1), (2, 2), (3, 3), (2, 3), (2, 3)]
    a = agreement(pairs)
    assert (a["exact"], a["within_one"], a["n"]) == (9, 12, 12) and round(a["kappa"], 2) == 0.63
    rows = [{"email": "x@example.com", "score_llm": 50, "score_final": 50, "validated": True,
             "criteria": [{"name": "Motivation", "llm_level": 1, "human_level": 1}],
             "metrics": {"quotes": 4, "invented_quotes": 1}}]
    text = build_report(rows)
    assert "1/4 = 25 %" in text and "Matrice de confusion" in text
