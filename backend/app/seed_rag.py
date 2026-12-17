"""Test documents of the vector database (SA-46). Fictitious content, clearly labelled « document de test ».

They cover every visibility case, so the filters of the search can be checked by hand or by the tests:
published + public (returned to everybody), published + staff (team only), draft, archived and expired (never returned).

    python -m app.seed_rag          insert them (idempotent; needs PostgreSQL with pgvector)

Also inserted at start-up when SEED_RAG_TEST_DOCUMENTS=true.
"""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.catalog import PublicationStatus
from app.models.models import Institution
from app.models.rag import Audience, RagDocument
from app.services import vector_store

PREFIX = "test://"

TEST_DOCUMENTS = [
    {
        "title": "Guide d'admission IIT 2026-2027 (document de test)",
        "source": PREFIX + "iit-guide-admission-2026.pdf", "institution": Institution.IIT,
        "status": PublicationStatus.published, "audience": Audience.public,
        "passages": [
            {"page": 1, "text": "Conditions d'admission à l'IIT : la licence en informatique est ouverte aux bacheliers des "
                                "sections mathématiques, sciences expérimentales, informatique et technique."},
            {"page": 2, "text": "Dossier de candidature IIT : copie du diplôme du baccalauréat, relevé de notes, carte "
                                "d'identité et deux photos. Le dossier est déposé en ligne avant le 15 septembre."},
            {"page": 3, "text": "Le cycle préparatoire intégré de l'IIT dure deux ans et prépare au parcours en ingénierie."},
        ],
    },
    {
        "title": "Frais de scolarité ISB 2026-2027 (document de test)",
        "source": PREFIX + "isb-frais-scolarite-2026.pdf", "institution": Institution.ISB,
        "status": PublicationStatus.published, "audience": Audience.public,
        "passages": [
            {"page": 1, "text": "Frais de scolarité ISB : le parcours en gestion coûte 6 500 dinars par an, payables en "
                                "trois versements."},
            {"page": 1, "text": "Modalités de paiement ISB : virement bancaire, chèque ou espèces auprès du service financier."},
        ],
    },
    {
        "title": "Grille d'évaluation des entretiens (note interne de test)",
        "source": PREFIX + "grille-entretiens-interne.pdf", "institution": Institution.IIT,
        "status": PublicationStatus.published, "audience": Audience.staff,
        "passages": [
            {"page": 1, "text": "Grille interne d'évaluation des entretiens : motivation sur 5, projet professionnel sur 5, "
                                "communication sur 5. Réservé à l'équipe pédagogique."},
        ],
    },
    {
        "title": "Projet de frais IIT 2027-2028 (brouillon de test)",
        "source": PREFIX + "iit-frais-2027-brouillon.pdf", "institution": Institution.IIT,
        "status": PublicationStatus.draft, "audience": Audience.public,
        "passages": [
            {"page": 1, "text": "Brouillon des frais de scolarité IIT : 9 999 dinars par an, montant non validé."},
        ],
    },
    {
        "title": "Ancien règlement des examens 2024 (archivé, document de test)",
        "source": PREFIX + "reglement-examens-2024.pdf", "institution": Institution.IIT,
        "status": PublicationStatus.archived, "audience": Audience.public,
        "passages": [
            {"page": 4, "text": "Ancien règlement des examens : la session de rattrapage avait lieu en septembre 2024."},
        ],
    },
    {
        "title": "Calendrier des inscriptions 2025 (expiré, document de test)",
        "source": PREFIX + "calendrier-inscriptions-2025.pdf", "institution": Institution.ISB,
        "status": PublicationStatus.published, "audience": Audience.public,
        "valid_from": date(2025, 1, 1), "valid_until": date(2025, 12, 31),
        "passages": [
            {"page": 1, "text": "Calendrier des inscriptions ISB 2025 : clôture des inscriptions le 30 septembre 2025."},
        ],
    },
]


def seed_rag_test_documents(db: Session) -> int:
    """Insert the missing test documents; returns how many were added. Does nothing without the vector table."""
    if not vector_store.is_available(db):
        return 0
    existing = set(db.scalars(select(RagDocument.source).where(RagDocument.source.startswith(PREFIX))).all())
    added = 0
    for d in TEST_DOCUMENTS:
        if d["source"] in existing:
            continue
        vector_store.index_document(db, **d)
        added += 1
    db.commit()
    return added


if __name__ == "__main__":
    from app.db.session import SessionLocal, create_tables, engine

    create_tables(engine)
    with SessionLocal() as s:
        if not vector_store.is_available(s):
            raise SystemExit("Vector table missing: PostgreSQL with the pgvector extension is required (image pgvector/pgvector).")
        print(f"{seed_rag_test_documents(s)} test document(s) added.")
