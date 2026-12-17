"""Evaluation of the RAG on the French question set (evaluation/questions_rag.json).

    python -m evaluation.evaluer_rag                 # official catalogue, in memory: no database needed
    python -m evaluation.evaluer_rag --reglage       # compares cuttings, numbers of passages and thresholds ("reglage" questions only)
    python -m evaluation.evaluer_rag --rapport f.json  # detailed results, question by question
    python -m evaluation.evaluer_rag --llm           # with the configured LLM (RAG_LLM_ANSWER and tool selection)

Search: is an expected passage among the k retrieved, at which rank, and are the unanswerable questions rejected?
Answer: what the candidate really receives (whole agent): the expected facts are in the text, the expected formation is cited;
for an unanswerable question, the agent says so and offers an adviser.
"""

import argparse
import json
import os
import re
import statistics
import sys
import time
import unicodedata
from pathlib import Path

os.environ.setdefault("ENV", "test")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

import app.models  # noqa: E402,F401
from app.agents import passages, rag  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.db.session import create_tables  # noqa: E402
from app.seed_official import seed_official_catalog  # noqa: E402
from app.services.orchestrator import run_guest  # noqa: E402

REFUSALS = {"no_source_handoff", "human_handoff", "rag_partial"}  # the agent says it has no precise answer


def flat(text: str) -> str:
    """Comparison without accents, case nor spaces ("6 003" = "6003")."""
    t = unicodedata.normalize("NFD", text.lower().replace("’", "'"))
    return re.sub(r"\s+", "", "".join(c for c in t if unicodedata.category(c) != "Mn"))


def questions() -> list[dict]:
    return json.loads((HERE / "questions_rag.json").read_text(encoding="utf-8"))["questions"]


def catalogue_db() -> Session:
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    create_tables(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    seed_official_catalog(db)
    return db


def expected(q: dict, formation: str, kind: str | None, text: str) -> bool:
    return any(formation == e["formation"] and kind in (None, e["type"]) and any(flat(c) in flat(text) for c in e["contient"])
               for e in q["passages_attendus"])


def eval_search(db: Session, qs: list[dict], corpus: list, k: int | None = None, min_coverage: float | None = None) -> dict:
    rows = []
    for q in qs:
        f = rag.search(db, q["question"], corpus=corpus, k=k, min_coverage=min_coverage)
        good = [expected(q, h.passage.program, h.passage.kind, h.passage.text) for h in f.hits] if f.answered or f.reason == "partial" else []
        rows.append({"q": q, "ok": (not f.answered) if q["sans_reponse"] else any(good), "rank": good.index(True) + 1 if any(good) else None,
                     "precision": sum(good) / len(good) if good else 0.0, "words": sum(len(h.passage.text.split()) for h in f.hits)})
    ans, none = [r for r in rows if not r["q"]["sans_reponse"]], [r for r in rows if r["q"]["sans_reponse"]]
    return {"rows": rows, "found": sum(r["ok"] for r in ans), "n": len(ans), "mrr": statistics.mean(1 / r["rank"] if r["rank"] else 0 for r in ans),
            "precision": statistics.mean(r["precision"] for r in ans), "words": statistics.mean(r["words"] for r in ans),
            "rejected": sum(r["ok"] for r in none), "n_none": len(none)}


def eval_former(db: Session, qs: list[dict]) -> int:
    """Former search (formation descriptions only), same questions, 3 results."""
    return sum(any(expected(q, r["name"], None, r["text"]) for r in rag.retrieve(db, q["question"], limit=3)) for q in qs if not q["sans_reponse"])


def eval_answers(db: Session, qs: list[dict]) -> list[dict]:
    rows = []
    for q in qs:
        start = time.perf_counter()
        reply, _ = run_guest(db, q["question"], None)
        ms = (time.perf_counter() - start) * 1000
        meta, text = reply["meta"], flat(reply["content"])
        refused = meta["action"] in REFUSALS
        facts = all(flat(x) in text for x in q["reponse_contient"])
        cited = any(e["formation"] in s for s in meta["sources"] for e in q["passages_attendus"])
        caveat = meta["action"] == "rag_partial"  # facts given, with the warning that the answer is not precise
        ok = refused if q["sans_reponse"] else (facts and cited and (caveat or not refused))
        rows.append({"id": q["id"], "categorie": q["categorie"], "jeu": q["jeu"], "question": q["question"], "ok": ok, "refus": refused, "reserve": caveat, "faits": facts,
                     "source_citee": cited, "action": meta["action"], "outils": [t["tool"] for t in meta.get("tools", [])],
                     "mots": len(reply["content"].split()), "ms": round(ms), "reponse": reply["content"]})
    return rows


def tune(db: Session, qs: list[dict]) -> None:
    print(f"\nRéglage sur {len(qs)} questions (jeu « reglage »)\n")
    print("| Taille max. | Reprise | Passages | k | Trouvé | Rang moyen inverse | Précision | Mots lus | Sans réponse rejetées |\n|---|---|---|---|---|---|---|---|---|")
    for size, overlap in ((30, 0), (50, 0), (50, 10), (80, 0), (80, 15), (120, 0), (120, 20), (200, 0)):
        corpus = passages.build(db, max_words=size, overlap=overlap)
        for k in (1, 3, 5, 8):
            r = eval_search(db, qs, corpus, k=k)
            print(f"| {size} | {overlap} | {len(corpus)} | {k} | {r['found']}/{r['n']} | {r['mrr']:.2f} | {r['precision']:.2f} | {r['words']:.0f} | {r['rejected']}/{r['n_none']} |")
    corpus = passages.build(db)
    print("\n| Seuil de couverture | Trouvé | Sans réponse rejetées |\n|---|---|---|")
    for c in (0.0, 0.3, 0.4, 0.5, 0.55, 0.6, 0.65, 0.7, 0.8, 0.9):
        r = eval_search(db, qs, corpus, min_coverage=c)
        print(f"| {c:.2f} | {r['found']}/{r['n']} | {r['rejected']}/{r['n_none']} |")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # Windows console
    ap = argparse.ArgumentParser()
    ap.add_argument("--reglage", action="store_true")
    ap.add_argument("--llm", action="store_true")
    ap.add_argument("--jeu", choices=("reglage", "controle", "validation", "final"))
    ap.add_argument("--rapport", type=Path)
    a = ap.parse_args()
    settings.llm_enabled = settings.rag_llm_answer = a.llm
    db, qs = catalogue_db(), questions()
    if a.reglage:
        tune(db, [q for q in qs if q["jeu"] == "reglage"])
        return 0
    qs = [q for q in qs if a.jeu in (None, q["jeu"])]
    corpus = passages.build(db)
    print(f"{len(corpus)} passages · {settings.rag_chunk_words} mots max. · k = {settings.rag_top_k} · seuil {settings.rag_min_coverage}\n")
    for name in ("reglage", "controle", "validation", "final"):
        part = [q for q in qs if q["jeu"] == name]
        if part:
            r = eval_search(db, part, corpus)
            print(f"Recherche, jeu {name:8} : ancien {eval_former(db, part)}/{r['n']} -> nouveau {r['found']}/{r['n']} · rang moyen inverse {r['mrr']:.2f} · "
                  f"précision {r['precision']:.2f} · sans réponse rejetées {r['rejected']}/{r['n_none']}")
    rows = eval_answers(db, qs)
    sets = [j for j in ("reglage", "controle", "validation", "final") if any(r["jeu"] == j for r in rows)]
    print("\n| Réponses correctes | " + " | ".join(sets) + " | total |\n|---|" + "---|" * (len(sets) + 1))
    for cat in [*dict.fromkeys(q["categorie"] for q in qs), "total"]:
        rs = [r for r in rows if cat in ("total", r["categorie"])]
        cells = [[r["ok"] for r in rs if r["jeu"] == j] for j in sets] + [[r["ok"] for r in rs]]
        print(f"| {cat} | " + " | ".join(f"{sum(c)}/{len(c)}" for c in cells) + " |")
    cav = [r for r in rows if r["ok"] and r["reserve"] and r["categorie"] != "sans_reponse"]
    print("\nBonnes réponses données avec réserve (« pas de réponse précise ») : " + (", ".join(r["id"] for r in cav) or "aucune"))
    print(f"\nLongueur médiane {statistics.median(r['mots'] for r in rows):.0f} mots · temps médian {statistics.median(r['ms'] for r in rows):.0f} ms")
    for r in rows:
        if not r["ok"]:
            print(f"\nÉCHEC {r['id']} ({r['jeu']}) {r['question']}\n  action={r['action']} faits={r['faits']} source={r['source_citee']}\n  {r['reponse'][:300]}")
    if a.rapport:
        a.rapport.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
