"""Candidate file (/api/dossier), team actions on a file (notes, outcome, document requests, decision) and the admin
console data (activity log, settings, assistant, sources). Everything comes from the database."""

import io

from test_planning import _candidate, _prog, _slot, _team

from app.models.models import Institution, Role


def _done_qcm(client, h):
    q = client.get("/api/qcm/current", headers=h).json()
    answers = {i: 0 for i in range(len(q["questions"]))}
    assert client.put(f"/api/qcm/{q['id']}/answers", headers=h, json={"answers": answers, "finish": True}).status_code == 200


def test_candidate_file_and_notifications_follow_real_events(client):
    iit = _prog(Institution.IIT, "Licence en informatique")
    h, pre = _candidate(client, "ali@example.com", iit)
    d = client.get("/api/dossier", headers=h).json()
    assert d["has_preinscription"] and d["program"]["name"] == "Licence en informatique" and d["qcm"]["status"] == "todo"
    assert d["reference"].startswith("SC-") and [s["key"] for s in d["steps"]][:3] == ["profile", "preinscription", "qcm"]
    n = client.get("/api/dossier/notifications", headers=h).json()
    assert {i["title"] for i in n["items"]} >= {"Votre pré-inscription a bien été reçue", "Votre QCM vous attend"}
    _done_qcm(client, h)
    iv, iv_id = _team(client, Role.interviewer, "iv@example.com", "Amira Mansour")
    client.post("/api/planning/invitations", headers=iv, json={"pre_registration_id": pre, "slot": _slot(0, 10), "interviewer_id": iv_id})
    n = client.get("/api/dossier/notifications", headers=h).json()
    titles = [i["title"] for i in n["items"]]
    assert "Votre QCM est terminé" in titles and "Un entretien vous est proposé" in titles and n["unread"] == len(titles)
    client.post("/api/dossier/notifications/read", headers=h, json={"ids": [n["items"][0]["id"]]})
    assert client.get("/api/dossier/notifications", headers=h).json()["unread"] == len(titles) - 1
    prefs = client.put("/api/dossier/notifications/preferences", headers=h, json={"prefs": {"sms": True, "hack": True}}).json()
    assert prefs["sms"] is True and "hack" not in prefs
    hist = [e["action"] for e in client.get("/api/dossier", headers=h).json()["history"]]
    assert hist[:3] == ["preinscription_created", "qcm_finished", "appointment_proposed"]


def test_team_notes_outcome_document_request_and_decision(client):
    iit = _prog(Institution.IIT, "Licence en informatique")
    h, pre = _candidate(client, "ali@example.com", iit)
    iv, _ = _team(client, Role.interviewer, "iv@example.com")
    head, _ = _team(client, Role.iit_head, "head@example.com")
    other, _ = _team(client, Role.isb_head, "isb@example.com")

    assert client.post(f"/api/interviews/candidates/{pre}/outcome", headers=iv, json={"outcome": "favorable", "reviewed": True}).status_code == 409
    assert client.put(f"/api/interviews/candidates/{pre}/notes", headers=iv, json={"report": "Motivé, projet clair."}).status_code == 200
    assert client.post(f"/api/interviews/candidates/{pre}/outcome", headers=iv, json={"outcome": "favorable"}).status_code == 400
    assert client.post(f"/api/interviews/candidates/{pre}/outcome", headers=iv, json={"outcome": "other_orientation", "reviewed": True}).status_code == 422
    r = client.post(f"/api/interviews/candidates/{pre}/outcome", headers=iv, json={"outcome": "favorable", "reviewed": True})
    assert r.status_code == 200 and r.json()["interview"]["outcome"] == "favorable"
    assert client.post(f"/api/interviews/candidates/{pre}/outcome", headers=head, json={"outcome": "favorable", "reviewed": True}).status_code == 403

    assert client.post(f"/api/interviews/candidates/{pre}/document-requests", headers=iv, json={"kind": "Relevé de notes", "note": "Bac"}).status_code == 201
    assert client.post(f"/api/interviews/candidates/{pre}/document-requests", headers=iv, json={"kind": "Relevé de notes"}).status_code == 409
    assert client.get("/api/dossier", headers=h).json()["missing_documents"][0]["kind"] == "Relevé de notes"
    up = client.post("/api/documents", headers=h, data={"kind": "Relevé de notes"}, files={"file": ("releve.pdf", io.BytesIO(b"%PDF-1.4 x"), "application/pdf")})
    assert up.status_code == 201
    assert client.get("/api/dossier", headers=h).json()["missing_documents"] == []
    doc_id = up.json()["id"]
    assert client.put(f"/api/documents/{doc_id}/status", headers=h, json={"status": "conforme"}).status_code == 403
    assert client.put(f"/api/documents/{doc_id}/status", headers=other, json={"status": "conforme"}).status_code == 404
    assert client.put(f"/api/documents/{doc_id}/status", headers=head, json={"status": "refuse"}).json()["status"] == "refuse"
    assert any(i["title"].startswith("Document à remplacer") for i in client.get("/api/dossier/notifications", headers=h).json()["items"])

    assert client.post(f"/api/interviews/candidates/{pre}/decision", headers=iv, json={"decision": "validated"}).status_code == 403
    assert client.post(f"/api/interviews/candidates/{pre}/decision", headers=other, json={"decision": "validated"}).status_code == 404
    assert client.post(f"/api/interviews/candidates/{pre}/decision", headers=head, json={"decision": "adjusted"}).status_code == 422
    d = client.post(f"/api/interviews/candidates/{pre}/decision", headers=head, json={"decision": "validated", "note": "Cohérent"}).json()
    assert d["decision_detail"]["decision"] == "validated" and d["stage"] == "Orientation validée"
    detail = client.get(f"/api/interviews/candidates/{pre}", headers=iv).json()
    assert [x["action"] for x in detail["history"]][-1] == "orientation_validated" and detail["documents"][0]["kind"] == "Relevé de notes"
    assert client.get("/api/dossier", headers=h).json()["follow_up"]["decision"] == "validated"


def test_admin_console_is_live_and_admin_only(client, auth):
    admin, _ = _team(client, Role.admin, "admin@example.com")
    iit = _prog(Institution.IIT, "Licence en informatique")
    _candidate(client, "ali@example.com", iit)
    assert client.get("/api/admin/audit", headers=auth).status_code == 403
    a = client.get("/api/admin/audit", headers=admin).json()
    assert a["total"] >= 2 and any(i["action"] == "preinscription_created" for i in a["items"])
    assert all(i["category"] == "dossier" for i in client.get("/api/admin/audit", params={"category": "dossier"}, headers=admin).json()["items"])
    s = client.get("/api/admin/settings/campaign", headers=admin).json()
    assert s["saved"] is False and s["value"]["name"] == "Campagne 2026-2027"
    bad = client.put("/api/admin/settings/campaign", headers=admin, json={"value": {"opens_on": "2026-09-01", "closes_on": "2026-06-01"}})
    assert bad.status_code == 422
    ok = client.put("/api/admin/settings/campaign", headers=admin, json={"value": {"status": "active", "closes_on": "2026-10-15"}}).json()
    assert ok["saved"] and ok["value"]["status"] == "active" and ok["value"]["opens_on"] == "2026-06-01"
    ai = client.put("/api/admin/settings/assistant", headers=admin, json={"value": {"toggles": {"keep_raw_audio": True, "cite": False}}}).json()
    assert ai["value"]["toggles"]["keep_raw_audio"] is False and ai["value"]["toggles"]["cite"] is False  # raw audio stays off
    assert client.get("/api/admin/settings/unknown", headers=admin).status_code == 404
    st = client.get("/api/admin/assistant", headers=admin).json()
    assert "model" in st and "api_key" not in str(st).lower()
    src = client.get("/api/admin/sources", headers=admin).json()
    assert src["programs"][0]["name"] == "Licence en informatique" and "Frais" in src["programs"][0]["items"]
