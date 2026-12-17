"""RAG: cutting of the passages, and the measured quality must not go down (evaluation/questions_rag.json)."""

import pytest

from app.agents import passages, rag
from evaluation import evaluer_rag as ev


@pytest.fixture(scope="module")
def db():
    return ev.catalogue_db()


def test_passages_respect_the_size_and_lose_no_word():
    text = " ".join(f"mot{i}{',' if i % 7 == 0 else ''}" for i in range(200)) + ". Fin."
    parts = passages.split(text, 30)
    assert all(len(p.split()) <= 30 for p in parts) and " ".join(parts).split() == text.split()
    again = passages.split(text, 30, overlap=5)
    assert again[1].split()[:5] == again[0].split()[-5:]


def test_an_expired_or_draft_tariff_is_never_a_passage(db):
    from datetime import date

    assert any(p.kind == "frais" for p in passages.build(db))
    assert not any(p.kind in ("frais", "paiement") for p in passages.build(db, on=date(2030, 1, 1)))


def test_sources_are_filtered_by_institution(db):
    only = passages.build(db, allowed={"IIT": {"frais"}, "ISB": set()})
    assert only and {(p.institution, p.kind) for p in only} == {("IIT", "frais")}


def test_the_registration_fee_is_not_the_law_degree(db):
    f = rag.search(db, "Quel est le montant du droit d'inscription au cycle préparatoire ?")
    assert [p.name for p in f.programs] == ["Cycle Préparatoire"] and f.answered


def test_measured_quality_does_not_go_down(db):
    rows = ev.eval_answers(db, ev.questions())
    ok = sum(r["ok"] for r in rows)
    assert ok >= 107, [r["id"] for r in rows if not r["ok"]]  # 108/111 when written
    assert all(r["ok"] for r in rows if r["categorie"] == "sans_reponse")  # never an answer presented as certain without a source
