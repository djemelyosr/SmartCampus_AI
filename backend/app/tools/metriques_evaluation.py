"""SA-80 - Metrics of Gemma as a judge (LLM as a judge), computed from the evaluations stored in PostgreSQL.

Run it yourself (the backend container must be running):
    docker exec smartcampus-backend python -m app.tools.metriques_evaluation

It prints, and writes to logs/metriques_evaluation.txt (C:\\Gen_AI\\SmartCampus\\logs on Windows):
  1. one line per evaluated candidate: Gemma's levels, the levels validated by the interviewer, the scores;
  2. the metrics of the judge:
     - hallucination rate   = quotes not found in the candidate's answers / quotes given by Gemma
     - faithfulness         = strengths of the report with a verified proof / strengths with a proof
     - exact agreement      = criteria where Gemma's level = the interviewer's level / criteria compared
     - agreement within one = criteria with at most one level of difference / criteria compared
     - Cohen's kappa        = agreement corrected for chance (0 = chance, 1 = perfect)
     - the same agreement and kappa WITHOUT the obvious candidates (every validated level = 1)
     - stability            = same levels when an evaluation is generated again
  3. the confusion matrix (rows = Gemma, columns = interviewer).
Nothing is written to the database.
"""

from collections import Counter
from pathlib import Path

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.models import InterviewEvaluation, PreRegistration, User

LEVELS = (1, 2, 3, 4)


def cohen_kappa(pairs: list[tuple[int, int]]) -> float | None:
    """Cohen's kappa for two judges giving levels 1..4: (observed agreement - chance agreement) / (1 - chance agreement)."""
    n = len(pairs)
    if not n:
        return None
    observed = sum(1 for a, b in pairs if a == b) / n
    ga, gb = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    chance = sum(ga[k] * gb[k] for k in LEVELS) / (n * n)
    return 1.0 if chance == 1 else (observed - chance) / (1 - chance)


def agreement(pairs: list[tuple[int, int]]) -> dict:
    n = len(pairs)
    exact = sum(1 for a, b in pairs if a == b)
    near = sum(1 for a, b in pairs if abs(a - b) <= 1)
    return {"n": n, "exact": exact, "within_one": near, "kappa": cohen_kappa(pairs)}


def reading(kappa: float | None) -> str:
    """Usual reading of a kappa (Landis & Koch, 1977)."""
    if kappa is None:
        return "non calculable"
    for limit, label in ((0.2, "faible"), (0.4, "passable"), (0.6, "moyen"), (0.8, "bon")):
        if kappa <= limit:
            return label
    return "très bon"


def pct(num: int, den: int) -> str:
    return f"{num}/{den} = {round(100 * num / den)} %" if den else "–"


def build_report(rows: list[dict]) -> str:
    """rows: [{"email", "score_llm", "score_final", "criteria": [...], "metrics": {...}, "validated": bool}]"""
    out = ["MÉTRIQUES DE GEMMA COMME ÉVALUATEUR (SA-80)", "=" * 60, "", "1. Candidats évalués", ""]
    out.append(f"{'Candidat':32} {'Gemma':>6} {'Final':>6}   Niveaux Gemma → conseiller")
    pairs, hard_pairs = [], []
    quotes = invented = claims = supported = 0
    stabilities = []
    for r in rows:
        levels = " · ".join(f"{c['name'][:12]} {c.get('llm_level') or '-'}→{c.get('human_level') or '-'}" for c in r["criteria"])
        final = "" if r["score_final"] is None else r["score_final"]
        out.append(f"{r['email']:32} {str(r['score_llm']):>6} {str(final):>6}   {levels}")
        m = r["metrics"] or {}
        quotes += m.get("quotes") or 0
        invented += m.get("invented_quotes") or 0
        claims += m.get("report_claims") or 0
        supported += m.get("report_supported") or 0
        if m.get("stability") is not None:
            stabilities.append(m["stability"])
        if r["validated"]:
            mine = [(c["llm_level"], c["human_level"]) for c in r["criteria"] if c.get("llm_level") and c.get("human_level")]
            pairs += mine
            if any(h != 1 for _, h in mine):  # not an obvious candidate (every level validated at 1)
                hard_pairs += mine
    allg, hard = agreement(pairs), agreement(hard_pairs)
    out += ["", "2. Métriques du juge", ""]
    out.append(f"Évaluations : {len(rows)} · validées par le conseiller : {sum(1 for r in rows if r['validated'])}")
    out.append(f"Taux d'hallucination (citations inventées)   : {pct(invented, quotes)}")
    out.append(f"Fidélité de la synthèse (faithfulness)      : {pct(supported, claims)}")
    out.append(f"Accord exact avec le conseiller             : {pct(allg['exact'], allg['n'])}")
    out.append(f"Accord à ±1 niveau                          : {pct(allg['within_one'], allg['n'])}")
    k = allg["kappa"]
    out.append(f"Kappa de Cohen                              : {'–' if k is None else round(k, 2)} ({reading(k)})")
    out.append("Sans les candidats évidents (tous les niveaux validés à 1) :")
    out.append(f"   accord exact                             : {pct(hard['exact'], hard['n'])}")
    out.append(f"   accord à ±1 niveau                       : {pct(hard['within_one'], hard['n'])}")
    k = hard["kappa"]
    out.append(f"   kappa de Cohen                           : {'–' if k is None else round(k, 2)} ({reading(k)})")
    stab = f"{round(100 * sum(stabilities) / len(stabilities))} % (sur {len(stabilities)} régénération(s))" if stabilities else "–"
    out.append(f"Stabilité (même niveau en régénérant)       : {stab}")
    out += ["", "3. Matrice de confusion (lignes = Gemma, colonnes = conseiller)", "",
            "          " + "".join(f"{f'cons. {h}':>9}" for h in LEVELS)]
    count = Counter(pairs)
    for g in LEVELS:
        out.append(f"Gemma {g}  " + "".join(f"{count[(g, h)]:>9}" for h in LEVELS))
    out += ["", "Lecture : la diagonale = accords ; à côté de la diagonale = un niveau d'écart.",
            "Kappa : ≤ 0,2 faible · ≤ 0,4 passable · ≤ 0,6 moyen · ≤ 0,8 bon · au-delà très bon (Landis & Koch)."]
    return "\n".join(out)


def load_rows() -> list[dict]:
    with SessionLocal() as db:
        rows = []
        for ev in db.scalars(select(InterviewEvaluation).where(InterviewEvaluation.status == "done")
                             .order_by(InterviewEvaluation.id)).all():
            pre = db.get(PreRegistration, ev.pre_registration_id)
            user = db.get(User, pre.user_id) if pre else None
            rows.append({"email": user.email if user else f"dossier {ev.pre_registration_id}", "score_llm": ev.score_llm,
                         "score_final": ev.score_final, "criteria": ev.criteria or [], "metrics": ev.metrics or {},
                         "validated": ev.validated_at is not None})
        return rows


def main() -> None:
    report = build_report(load_rows())
    print(report)
    try:
        path = Path("logs") / "metriques_evaluation.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(report + "\n", encoding="utf-8")
        print(f"\nRapport enregistré : {path} (C:\\Gen_AI\\SmartCampus\\logs\\metriques_evaluation.txt)")
    except OSError:
        pass


if __name__ == "__main__":
    main()
