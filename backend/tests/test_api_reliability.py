"""SA-22 — Fiabilité des API : ce qui est envoyé est bien enregistré puis relu, les champs obligatoires sont contrôlés,
les relations entre les données sont vérifiées, les accès sont protégés et les erreurs renvoient un code clair.
(Les autres fichiers de tests couvrent déjà chaque route en détail ; ce fichier regroupe les cas transverses.)"""

from conftest import register


# --- 1. Enregistrement puis relecture -------------------------------------------------------------------------------
def test_profile_is_saved_and_read_back(client, auth):
    body = {"phone": "+216 20 000 000", "school_level": "Bac math", "favorite_subjects": ["maths", "info"],
            "interests": ["ia"], "career_goal": "ingénieure IA", "constraints": {"ville": "Sfax"}, "consent_given": True}
    assert client.put("/api/auth/me/profile", headers=auth, json=body).status_code == 200
    got = client.get("/api/auth/me/profile", headers=auth).json()
    assert {k: got[k] for k in body} == body


def test_preinscription_is_saved_and_listed(client, auth, program):
    client.put("/api/auth/me/profile", headers=auth, json={"consent_given": True})
    created = client.post("/api/preinscriptions", headers=auth, json={"program_id": program})
    assert created.status_code == 201
    mine = client.get("/api/preinscriptions", headers=auth).json()
    assert [p["id"] for p in mine] == [created.json()["id"]] and mine[0]["program_id"] == program


def test_conversation_messages_are_saved_in_order(client, auth):
    cid = client.post("/api/conversations", headers=auth).json()["id"]
    client.post(f"/api/conversations/{cid}/messages", headers=auth, json={"content": "Bonjour"})
    msgs = client.get(f"/api/conversations/{cid}", headers=auth).json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"] and msgs[0]["content"] == "Bonjour"


# --- 2. Champs obligatoires et formats ------------------------------------------------------------------------------
def test_required_fields_and_formats_are_checked(client, auth):
    assert client.post("/api/auth/register", json={"password": "a-long-test-password"}).status_code == 422  # e-mail manquant
    assert client.post("/api/auth/register", json={"email": "pas-un-email", "password": "a-long-test-password"}).status_code == 422
    assert client.post("/api/auth/register", json={"email": "court@example.com", "password": "court"}).status_code == 422
    assert client.post("/api/preinscriptions", headers=auth, json={}).status_code == 422  # program_id manquant
    assert client.post("/api/preinscriptions", headers=auth, json={"program_id": "abc"}).status_code == 422
    cid = client.post("/api/conversations", headers=auth).json()["id"]
    assert client.post(f"/api/conversations/{cid}/messages", headers=auth, json={}).status_code == 422


def test_malformed_json_is_rejected(client, auth):
    r = client.post("/api/preinscriptions", headers={**auth, "Content-Type": "application/json"}, content=b"{pas du json")
    assert r.status_code == 422


# --- 3. Relations entre les données ---------------------------------------------------------------------------------
def test_preinscription_needs_an_existing_formation_and_consent(client, auth, program):
    assert client.post("/api/preinscriptions", headers=auth, json={"program_id": 999999}).status_code == 404
    assert client.post("/api/preinscriptions", headers=auth, json={"program_id": program}).status_code == 400  # pas de consentement


def test_unknown_ids_return_404(client, auth):
    assert client.get("/api/programs/999999").status_code == 404
    assert client.get("/api/conversations/999999", headers=auth).status_code == 404
    assert client.post("/api/conversations/999999/messages", headers=auth, json={"content": "x"}).status_code == 404


# --- 4. Autorisations d'accès ---------------------------------------------------------------------------------------
def test_private_routes_need_a_valid_token(client):
    for method, url in (("get", "/api/auth/me"), ("get", "/api/preinscriptions"), ("get", "/api/documents"),
                        ("get", "/api/appointments/me")):
        assert getattr(client, method)(url).status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": "Bearer jeton-invalide"}).status_code == 401


def test_a_candidate_cannot_read_another_candidates_data(client, auth, program):
    other = register(client, "autre.candidat@example.com")
    cid = client.post("/api/conversations", headers=auth).json()["id"]
    client.post(f"/api/conversations/{cid}/messages", headers=auth, json={"content": "secret"})
    assert client.get(f"/api/conversations/{cid}", headers=other).status_code == 404
    assert client.post(f"/api/conversations/{cid}/messages", headers=other, json={"content": "x"}).status_code == 404
    client.put("/api/auth/me/profile", headers=auth, json={"consent_given": True})
    client.post("/api/preinscriptions", headers=auth, json={"program_id": program})
    assert client.get("/api/preinscriptions", headers=other).json() == []


def test_a_candidate_cannot_use_team_routes(client, auth):
    assert client.post("/api/programs", headers=auth, json={"institution": "IIT", "level": "licence", "name": "X"}).status_code == 403
    assert client.get("/api/admin/users", headers=auth).status_code == 403
    assert client.get("/api/stats/overview", headers=auth).status_code == 403


# --- 5. Gestion des erreurs -----------------------------------------------------------------------------------------
def test_errors_are_clear_and_never_500(client, auth):
    register(client, "double@example.com")
    dup = client.post("/api/auth/register", json={"email": "double@example.com", "password": "a-long-test-password"})
    assert dup.status_code == 409 and "detail" in dup.json()
    bad = client.post("/api/auth/login", data={"username": "double@example.com", "password": "mauvais-mot-de-passe"})
    assert bad.status_code == 401 and "detail" in bad.json()
    assert client.get("/api/route-qui-n-existe-pas").status_code == 404
    assert client.delete("/api/auth/me", headers=auth).status_code == 405
