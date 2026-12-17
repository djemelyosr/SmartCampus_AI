"""Evaluation of the AI interview (SA-80): a WORKFLOW (fixed steps, run by the code) with Gemma as the judge (LLM as a judge).

Steps, run in the background as soon as the interview of SA-79 is completed (and again when the team asks to regenerate):
    1. prepare  (code)  : the criteria of the formation (SA-78: weight + 4 levels), the questions asked with their expected
                          elements (reference answer split on ";"), the candidate's answers and follow-ups, the QCM;
    2. answers  (Gemma) : for every answer, its RELEVANCE (0..1: does it answer the question asked?) and which expected
                          elements are present -> the code computes the COVERAGE (%) and lists the missing elements;
    3. criteria (Gemma) : one call per criterion: level 1..4 of the grid (or "non_evaluable"), an exact QUOTE of the
                          candidate as proof, a one-sentence justification;
    4. guardrails (code): valid JSON, level 1..4, the quote must exist word for word in the candidate's answers (no
                          invention), no word about admission / refusal / mark; refused -> one more try -> "non évaluable";
    5. score    (code)  : weighted score /100 = sum(weight x (level - 1) / 3 x 100) / sum(weights of the evaluable criteria);
    6. report   (Gemma) : 2-3 strengths and 2-3 points to check at the meeting, each with a quote as proof; points whose proof
                          cannot be found are removed (faithfulness). Gemma unavailable -> a report written by the code.
Then the interviewer VALIDATES or CORRECTS each level (human validation): the final score uses the human levels, and the
agreement between Gemma and the human (exact, within one level) is measured.

Metrics of the judge itself (kept with each evaluation, averaged by /interviews/evaluations/metrics):
hallucination rate (quotes not found / quotes given), faithfulness of the report (points with a valid proof / points with a
proof), agreement with the human (exact, +-1 level) and stability (same levels when the evaluation is generated again).
The candidate never sees any of this. It is a help for the team, never an admission decision.
"""

import json
import logging
import re
import unicodedata
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import llm
from app.core.config import settings
from app.models.models import AiInterview, AiInterviewAnswer, InterviewEvaluation, PreRegistration, Program, Qcm, User
from app.services import eval_log
from app.services import qcm as qcm_service
from app.services.audit import log

logger = logging.getLogger("smartcampus.evaluation")

LABELS = {1: "Insuffisant", 2: "Passable", 3: "Bien", 4: "Très bien"}
FORBIDDEN = re.compile(r"\b(admis|admise|admission|refus|refusé|refusée|/20|accepté|acceptée|recalé|recalée)\b", re.I)
# Which questions of the bank (category) speak about which criterion; Communication (and any criterion added by the team
# that matches nothing) is judged on all the answers.
CATEGORY_HINTS = (
    ("motiv", {"motivation"}),
    ("connaiss", {"connaissances", "mise_en_situation"}),
    ("logique", {"mise_en_situation", "connaissances"}),
    ("algo", {"mise_en_situation", "connaissances"}),
    ("projet", {"projet"}),
)

JUDGE_ANSWERS = (
    "Tu vérifies les réponses écrites d'un candidat à un entretien d'orientation (IIT, ISB, Sfax). Pour chaque question, on te "
    "donne la question, la liste numérotée des éléments attendus et la réponse du candidat (avec sa relance éventuelle). "
    "Pour chaque question indique :\n"
    "- pertinence : à quel point la réponse répond à la question posée, de 0 (hors sujet ou vide) à 1 (répond directement) ;\n"
    "- presents : les numéros des éléments attendus qui sont clairement présents dans la réponse (liste vide si aucun).\n"
    "pertinence et presents portent sur toute la réponse, relance comprise. Si la question a eu une relance, donne AUSSI "
    "pertinence_premiere et presents_premiere pour la première réponse SEULE (avant la relance).\n"
    "Juge uniquement ce qui est écrit, sans rien supposer. Réponds UNIQUEMENT avec un objet JSON, sans texte autour :\n"
    '{"reponses": [{"question": 1, "pertinence": 0.9, "presents": [1, 3], "pertinence_premiere": 0.2, "presents_premiere": []}, '
    '{"question": 2, "pertinence": 0.8, "presents": [2]}]}'
)
JUDGE_CRITERION = (
    "Tu es évaluateur d'entretiens d'orientation (IIT, ISB, Sfax). Tu évalues UN critère à partir des réponses écrites d'un "
    "candidat, avec la grille donnée. Règles : base-toi uniquement sur les réponses du candidat ; choisis le niveau (1, 2, 3 ou 4) "
    "dont la description correspond le mieux ; donne comme preuve une citation EXACTE, copiée mot pour mot, d'une réponse du "
    "candidat (3 à 25 mots) ; la justification tient en une phrase, factuelle et bienveillante ; ne parle jamais d'admission, de "
    "refus ni de note. Si une question porte sur ce critère et que le candidat n'y répond pas, répond à côté ou recopie une "
    "réponse sans rapport, c'est le niveau 1 (cite alors sa réponse à côté) ; réponds \"non_evaluable\" comme niveau "
    "SEULEMENT si aucune question ne porte sur ce critère.\n"
    "Réponds UNIQUEMENT avec un objet JSON, sans texte autour :\n"
    '{"niveau": 3, "citation": "...", "justification": "..."}'
)
JUDGE_REPORT = (
    "Tu rédiges, pour le conseiller d'orientation, la synthèse d'un entretien écrit déjà évalué. Donne 2 ou 3 points forts et "
    "2 ou 3 points à vérifier pendant le rendez-vous. Chaque point : une phrase courte et factuelle, sans note, sans parler "
    "d'admission ni de refus, et une preuve : une citation EXACTE, copiée mot pour mot, d'une réponse du candidat (laisse la "
    "preuve vide pour un point à vérifier qui porte sur une information absente). Réponds UNIQUEMENT avec un objet JSON :\n"
    '{"points_forts": [{"texte": "...", "preuve": "..."}], "points_a_verifier": [{"texte": "...", "preuve": ""}]}'
)


class EvaluationError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


class LlmDown(Exception):
    """Gemma cannot be reached (disabled, timeout, tunnel down): the evaluation waits and can be regenerated later."""


# --- small helpers ------------------------------------------------------------------------------------------------------
def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt):
    return (dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)).isoformat() if dt else None


def norm(text: str) -> str:
    """Text compared for the quotes: lower case, same apostrophes and quotes, no accents, single spaces."""
    t = (text or "").replace("’", "'").replace("‘", "'").replace("«", " ").replace("»", " ").replace("“", " ").replace("”", " ")
    t = unicodedata.normalize("NFKD", t.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(t.split()).strip(" \"'.,;:!?…-")


def quote_found(quote: str, corpus: str) -> bool:
    """Guardrail against invention: the quote (2 words at least) must appear word for word in the candidate's answers."""
    q = norm(quote)
    return len(q.split()) >= 2 and q in norm(corpus)


def elements(reference: str) -> list[str]:
    """Expected elements of a question: its reference answer (SA-78) split on ";"."""
    return [e.strip(" .") for e in re.split(r"\s*;\s*", reference or "") if e.strip(" .")]


def level_score(level: int) -> float:
    return (level - 1) / 3 * 100


def weighted_score(rows: list[dict], key: str) -> int | None:
    """Score /100 weighted by the criteria; the criteria without a level (non évaluable) are left out."""
    done = [(r["weight"], r[key]) for r in rows if isinstance(r.get(key), int)]
    total = sum(w for w, _ in done)
    return round(sum(w * level_score(lvl) for w, lvl in done) / total) if total else None


def _parse(raw: str) -> dict | None:
    raw = re.sub(r"<think>.*?</think>|```(?:json)?", "", raw or "", flags=re.S)
    start, end = raw.find("{"), raw.rfind("}")
    try:
        data = json.loads(raw[start:end + 1]) if start != -1 and end > start else None
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def ask(system: str, user: str, max_tokens: int) -> dict | None:
    """One call to Gemma (temperature 0: the same answers give the same evaluation). None = unreadable answer."""
    if not settings.llm_enabled:
        raise LlmDown("llm_disabled")
    try:
        raw = llm._post([{"role": "system", "content": system}, {"role": "user", "content": user}],
                        max_tokens=max_tokens, temperature=settings.llm_eval_temperature, timeout=settings.llm_timeout_seconds)
    except Exception as exc:  # timeout, tunnel down
        logger.warning("Evaluation: LLM unavailable (%s)", exc)
        raise LlmDown("llm_unavailable") from exc
    return _parse(raw)


# --- step 1: prepare (code) ----------------------------------------------------------------------------------------------
def _criteria(db: Session, prog: Program) -> list[dict]:
    from app.api.routes.interview_bank import bank_for  # criteria of the formation, or the common ones (SA-78)
    return [{"name": c["name"], "description": c.get("description", ""), "weight": c["weight"], "levels": c.get("levels") or []}
            for c in bank_for(db, prog)["criteria"]]


def _items(db: Session, itw: AiInterview) -> list[dict]:
    """One item per question asked: the question, its expected elements, the main answer and the follow-up exchange."""
    rows = db.scalars(select(AiInterviewAnswer).where(AiInterviewAnswer.interview_id == itw.id).order_by(AiInterviewAnswer.id)).all()
    out = []
    for i, q in enumerate(itw.questions or []):
        mine = [r for r in rows if r.position == i]
        out.append({"position": i + 1, "question": q["text"], "category": q["category"], "difficulty": q["difficulty"],
                    "elements": elements(q.get("reference_answer", "")),
                    "exchanges": [{"kind": r.kind, "question": r.question_text, "answer": r.answer} for r in mine],
                    "first_answer": next((r.answer for r in mine if r.kind == "question"), ""),
                    "followups": sum(1 for r in mine if r.kind == "relance")})
    return out


def _answer_text(item: dict) -> str:
    return " ".join(e["answer"] for e in item["exchanges"])


def _block(item: dict, with_elements: bool = True) -> str:
    lines = [f"Question {item['position']} ({item['category']}) : {item['question']}"]
    if with_elements and item["elements"]:
        lines.append("Éléments attendus : " + " ; ".join(f"{n}. {e}" for n, e in enumerate(item["elements"], 1)))
    for e in item["exchanges"]:
        if e["kind"] == "relance":
            lines.append(f"Relance (la première réponse était trop courte ou incomplète) : {e['question']}")
            lines.append(f"Réponse du candidat après la relance : {e['answer']}")
        else:
            lines.append(f"{'Première réponse' if item['followups'] else 'Réponse'} du candidat : {e['answer']}")
    return "\n".join(lines)


def dedicated(criterion: str, items: list[dict]) -> bool:
    """True when questions of the interview were asked about this criterion: then "non évaluable" is not acceptable
    (no answer or an answer beside the question = level 1). Communication is judged on every answer."""
    name = norm(criterion)
    if "communic" in name:
        return bool(items)
    cats = next((c for key, c in CATEGORY_HINTS if key in name), None)
    return any(cats and it["category"] in cats for it in items)


def relevant(criterion: str, items: list[dict]) -> list[dict]:
    """Questions that speak about this criterion (by category); all of them for Communication or an unknown criterion."""
    name = norm(criterion)
    cats = next((c for key, c in CATEGORY_HINTS if key in name), None)
    picked = [it for it in items if cats and it["category"] in cats]
    return picked or items


def _qcm(db: Session, pre_id: int) -> dict | None:
    q = db.scalars(select(Qcm).where(Qcm.pre_registration_id == pre_id)).first()
    if not q or not q.questions or q.finished_at is None:
        return None
    try:
        res = qcm_service.score({int(k): v for k, v in (q.answers or {}).items()}, q.questions)
    except Exception:  # noqa: BLE001 - the QCM is only shown next to the evaluation
        return None
    return {"good": res["good"], "total": res["total"],
            "sections": [{"section": s["section"], "good": s["good"], "total": s["total"]} for s in res["by_section"]]}


def _qcm_line(qcm: dict | None) -> str:
    if not qcm:
        return "non disponible"
    return f"{qcm['good']}/{qcm['total']} ; " + " ; ".join(f"{s['section']} {s['good']}/{s['total']}" for s in qcm["sections"])


# --- step 2: relevance and coverage of each answer (Gemma) ---------------------------------------------------------------
def judge_answers(items: list[dict], prog_name: str) -> list[dict]:
    data = ask(JUDGE_ANSWERS, f"Formation : {prog_name}\n\n" + "\n\n".join(_block(it) for it in items),
               settings.llm_eval_max_tokens) or {}
    given = {}
    for r in data.get("reponses") or []:
        try:
            given[int(r.get("question"))] = r
        except (TypeError, ValueError, AttributeError):
            continue
    out = []
    for it in items:
        r, n = given.get(it["position"]), len(it["elements"])
        pert, present, ok = None, [], False
        first = _first(r, n, it) if it["followups"] else None
        if isinstance(r, dict):
            try:
                pert = float(r.get("pertinence"))
                present = sorted({int(x) for x in (r.get("presents") or []) if 1 <= int(x) <= n})
                ok = 0 <= pert <= 1
            except (TypeError, ValueError):
                ok = False
        out.append({"position": it["position"], "question": it["question"], "category": it["category"],
                    "pertinence": round(pert, 2) if ok else None,
                    "coverage": round(100 * len(present) / n) if ok and n else None,
                    "present": [it["elements"][i - 1] for i in present] if ok else [],
                    "missing": [e for i, e in enumerate(it["elements"], 1) if i not in present] if ok else [],
                    "judged": ok, "followups": it["followups"],
                    "first_answer": it["first_answer"] if it["followups"] else None,
                    "first_pertinence": first["pertinence"] if first else None,
                    "first_coverage": first["coverage"] if first else None})
    return out


def _first(r, n: int, it: dict) -> dict | None:
    """Relevance and coverage of the first answer alone, when a follow-up was needed (None if Gemma did not give them)."""
    if not isinstance(r, dict) or r.get("pertinence_premiere") is None:
        return None
    try:
        pert = float(r.get("pertinence_premiere"))
        present = {int(x) for x in (r.get("presents_premiere") or []) if 1 <= int(x) <= n}
    except (TypeError, ValueError):
        return None
    if not 0 <= pert <= 1:
        return None
    return {"pertinence": round(pert, 2), "coverage": round(100 * len(present) / n) if n else None}


# --- steps 3 and 4: one level per criterion (Gemma) + guardrails (code) --------------------------------------------------
def guard_level(data: dict | None, corpus: str, allow_na: bool = True) -> tuple[dict | None, str | None]:
    """None reason = accepted. Returns the cleaned verdict, or why it is refused."""
    if data is None:
        return None, "réponse illisible (JSON)"
    lvl = data.get("niveau")
    just = " ".join(str(data.get("justification") or "").split())[:400]
    if isinstance(lvl, str) and norm(lvl).replace(" ", "_") in ("non_evaluable", "non-evaluable"):
        if not allow_na:
            return None, "non évaluable refusé : des questions portaient sur ce critère (sans réponse utile = niveau 1)"
        if FORBIDDEN.search(just):
            return None, "justification qui parle d'admission"
        return {"level": None, "quote": "", "justification": just or "Les réponses ne permettent pas de juger ce critère."}, None
    try:
        lvl = int(lvl)
    except (TypeError, ValueError):
        return None, f"niveau invalide : {lvl!r}"
    if lvl not in LABELS:
        return None, f"niveau hors de la grille : {lvl}"
    quote = " ".join(str(data.get("citation") or "").split())
    if not quote_found(quote, corpus):
        return None, "citation introuvable dans les réponses"
    if not just or FORBIDDEN.search(just):
        return None, "justification vide ou qui parle d'admission"
    return {"level": lvl, "quote": quote.strip(" \"«»"), "justification": just}, None


def judge_criterion(crit: dict, items: list[dict], prog_name: str, stats: dict) -> dict:
    picked = relevant(crit["name"], items)
    allow_na = not dedicated(crit["name"], items)
    corpus = " ".join(_answer_text(it) for it in picked)
    grid = "\n".join(f"{n} = {txt}" for n, txt in enumerate(crit["levels"], 1)) or \
        "1 = insuffisant\n2 = passable\n3 = bien\n4 = très bien"
    user = (f"Formation : {prog_name}\nCritère : {crit['name']} : {crit['description']}\nGrille :\n{grid}\n"
            + ("Des questions de l'entretien portent sur ce critère : non_evaluable n'est pas possible.\n" if not allow_na else "")
            + "\n"
            f"Réponses du candidat :\n" + "\n\n".join(_block(it) for it in picked))
    needed = [it["position"] for it in items if it["followups"]]
    if "communic" in norm(crit["name"]):
        user += (f"\n\nRelances nécessaires : {len(needed)} sur {len(items)} questions"
                 + (f" (questions {', '.join(map(str, needed))}) : la première réponse était trop courte ou incomplète ; "
                    "tiens-en compte pour ce critère." if needed else "."))
    refused = []
    for _ in range(2):  # one more try when the guardrails refuse the first verdict
        data = ask(JUDGE_CRITERION, user, settings.llm_eval_max_tokens)
        if data is not None and str(data.get("citation") or "").strip():
            stats["quotes"] += 1
        verdict, why = guard_level(data, corpus, allow_na)
        if why == "citation introuvable dans les réponses":
            stats["invented"] += 1
        if verdict:
            break
        refused.append(why)
    else:
        verdict = {"level": None, "quote": "", "justification": "Évaluation refusée par les garde-fous : " + " ; ".join(refused)
                   + ". Le conseiller choisit le niveau."}
    return {"name": crit["name"], "description": crit["description"], "weight": crit["weight"], "levels": crit["levels"],
            "questions": [it["position"] for it in picked], "llm_level": verdict["level"],
            "llm_label": LABELS.get(verdict["level"]) if verdict["level"] else "Non évaluable",
            "quote": verdict["quote"], "justification": verdict["justification"], "refused": refused,
            "human_level": None, "human_note": None}


# --- step 6: report (Gemma, or the code when Gemma cannot) ---------------------------------------------------------------
def _clean_points(points, corpus: str, need_proof: bool, stats: dict) -> list[dict]:
    out = []
    for p in (points or [])[:4]:
        if not isinstance(p, dict):
            continue
        text = " ".join(str(p.get("texte") or "").split())[:250]
        proof = " ".join(str(p.get("preuve") or "").split())
        if not text or FORBIDDEN.search(text):
            continue
        if proof or need_proof:
            stats["claims"] += 1
            if not quote_found(proof, corpus):
                continue  # unsupported: removed (faithfulness)
            stats["supported"] += 1
        out.append({"text": text, "proof": proof.strip(" \"«»")})
    return out


def rule_report(criteria: list[dict], answers: list[dict], qcm: dict | None) -> dict:
    strong = [f"{c['name']} : {c['llm_label'].lower()}. {c['justification']}" for c in criteria if (c["llm_level"] or 0) >= 3]
    check = [f"{c['name']} : {c['llm_label'].lower()}. {c['justification']}" for c in criteria if (c["llm_level"] or 0) <= 2]
    check += [f"Question {a['position']} : éléments absents ({', '.join(a['missing'][:3])})."
              for a in answers if a["coverage"] is not None and a["coverage"] < 50]
    check += [f"Question {a['position']} : première réponse trop courte, il a fallu une relance (« {a['first_answer']} »)."
              for a in answers if a.get("followups")]
    if qcm:
        check += [f"QCM, {s['section']} : {s['good']}/{s['total']}." for s in qcm["sections"] if s["total"] and s["good"] / s["total"] < 0.6]
    return {"strengths": [{"text": t, "proof": ""} for t in strong[:3]], "to_check": [{"text": t, "proof": ""} for t in check[:3]],
            "source": "rule"}


def write_report(criteria: list[dict], answers: list[dict], items: list[dict], qcm: dict | None, prog_name: str, stats: dict) -> dict:
    corpus = " ".join(_answer_text(it) for it in items)
    lines = [f"- {c['name']} : {c['llm_label']} ({c['justification']})" for c in criteria]
    lines += [f"- Question {a['position']} : éléments attendus absents : {', '.join(a['missing'])}" for a in answers if a["missing"]]
    lines += [f"- Question {a['position']} : première réponse trop courte ou incomplète (« {a['first_answer']} »), relance nécessaire"
              for a in answers if a.get("followups")]
    user = (f"Formation : {prog_name}\nRésultats du QCM : {_qcm_line(qcm)}\n\nÉvaluation par critère et éléments manquants :\n"
            + "\n".join(lines) + "\n\nRéponses du candidat :\n" + "\n\n".join(_block(it, False) for it in items))
    try:
        data = ask(JUDGE_REPORT, user, settings.llm_eval_max_tokens)
    except LlmDown:
        return rule_report(criteria, answers, qcm)
    if not data:
        return rule_report(criteria, answers, qcm)
    strengths = _clean_points(data.get("points_forts"), corpus, True, stats)
    to_check = _clean_points(data.get("points_a_verifier"), corpus, False, stats)
    if not strengths and not to_check:
        return rule_report(criteria, answers, qcm)
    return {"strengths": strengths, "to_check": to_check, "source": "llm"}


# --- the workflow ----------------------------------------------------------------------------------------------------------
def evaluate(db: Session, ev: InterviewEvaluation) -> InterviewEvaluation:
    """Run the 6 steps. Gemma unavailable: the evaluation waits ("pending"), or keeps the previous result when there is one."""
    itw = db.get(AiInterview, ev.interview_id)
    prog = db.get(Program, itw.program_id)
    cand = db.get(User, itw.user_id)
    items = _items(db, itw)
    crits = _criteria(db, prog)
    qcm = _qcm(db, itw.pre_registration_id)
    stats = {"quotes": 0, "invented": 0, "claims": 0, "supported": 0}
    try:
        answers = judge_answers(items, prog.name)
        criteria = [judge_criterion(c, items, prog.name, stats) for c in crits]
    except LlmDown as down:
        ev.error = str(down)
        if ev.criteria:  # a regeneration: the previous evaluation stays
            ev.status = "done"
        else:
            ev.status = "pending"
        eval_log.record(eval_log.pending(ev, cand, str(down)))
        db.commit()
        return ev
    report = write_report(criteria, answers, items, qcm, prog.name, stats)
    previous = [{"name": c["name"], "level": c["llm_level"]} for c in (ev.criteria or [])]
    ev.history = [*(ev.history or []), {"at": _iso(_now()), "levels": [{"name": c["name"], "level": c["llm_level"]} for c in criteria],
                                        "score": weighted_score(criteria, "llm_level")}]
    ev.criteria, ev.answers, ev.report, ev.qcm = criteria, answers, report, qcm
    ev.score_llm = weighted_score(criteria, "llm_level")
    ev.score_final, ev.validated_by_id, ev.validated_at = None, None, None  # new levels: the team validates them again
    ev.metrics = {
        "quotes": stats["quotes"], "invented_quotes": stats["invented"],
        "hallucination_rate": round(stats["invented"] / stats["quotes"], 2) if stats["quotes"] else None,
        "report_claims": stats["claims"], "report_supported": stats["supported"],
        "faithfulness": round(stats["supported"] / stats["claims"], 2) if stats["claims"] else None,
        "stability": stability(previous, criteria) if previous else None,
        "evaluable": sum(1 for c in criteria if c["llm_level"]), "criteria": len(criteria),
    }
    ev.status, ev.error, ev.llm, ev.evaluated_at = "done", None, settings.llm_model, _now()
    log(db, None, "ai_evaluation_done", f"Évaluation IA de l’entretien · score {ev.score_llm if ev.score_llm is not None else '?'}/100",
        category="agent", institution=prog.institution.value, pre_id=itw.pre_registration_id, target=("ai_evaluation", ev.id))
    eval_log.record(eval_log.done(ev, cand))
    db.commit()
    return ev


def stability(previous: list[dict], criteria: list[dict]) -> float | None:
    """Share of criteria that got the same level as in the previous evaluation of the same answers."""
    before = {p["name"]: p["level"] for p in previous}
    same = [c for c in criteria if c["name"] in before]
    return round(sum(1 for c in same if before[c["name"]] == c["llm_level"]) / len(same), 2) if same else None


# --- start, validate, read ------------------------------------------------------------------------------------------------
def prepare(db: Session, itw: AiInterview) -> InterviewEvaluation:
    """Create (or reset to "running") the evaluation of a completed interview; the caller runs it in the background."""
    if itw.status != "completed":
        raise EvaluationError(409, "L’entretien IA n’est pas encore terminé.")
    ev = db.scalars(select(InterviewEvaluation).where(InterviewEvaluation.interview_id == itw.id)).first()
    if ev and ev.status == "running":
        raise EvaluationError(409, "L’évaluation est déjà en cours.")
    if ev is None:
        ev = InterviewEvaluation(interview_id=itw.id, pre_registration_id=itw.pre_registration_id, program_id=itw.program_id,
                                 criteria=[], answers=[], report={}, metrics={}, history=[])
        db.add(ev)
    ev.status, ev.error = "running", None
    db.commit()
    return ev


def run(bind, evaluation_id: int) -> None:
    """Background task: its own database session (the request is already answered)."""
    with Session(bind=bind, expire_on_commit=False) as db:
        ev = db.get(InterviewEvaluation, evaluation_id)
        if ev is None:
            return
        try:
            evaluate(db, ev)
        except Exception as exc:  # noqa: BLE001 - never leave an evaluation "running" forever
            logger.exception("Evaluation %s failed", evaluation_id)
            db.rollback()
            ev = db.get(InterviewEvaluation, evaluation_id)
            ev.status = "done" if ev.criteria else "failed"
            ev.error = f"erreur : {exc.__class__.__name__}"
            db.commit()


def schedule_after_interview(db: Session, itw: AiInterview, tasks) -> None:
    """Called when the candidate gives the last answer: the evaluation starts in the background (the candidate does not wait)."""
    if not settings.evaluation_auto:
        return
    try:
        ev = prepare(db, itw)
    except EvaluationError:
        return
    tasks.add_task(run, db.get_bind(), ev.id)


def validate(db: Session, ev: InterviewEvaluation, user: User, decisions: list[dict]) -> InterviewEvaluation:
    """Human validation: the interviewer keeps or corrects each level; final score and agreement with Gemma are computed."""
    if ev.status != "done" or not ev.criteria:
        raise EvaluationError(409, "Il n’y a pas encore d’évaluation à valider.")
    given = {d["criterion"]: d for d in decisions}
    unknown = set(given) - {c["name"] for c in ev.criteria}
    if unknown:
        raise EvaluationError(422, f"Critère inconnu : {', '.join(sorted(unknown))}")
    criteria = []
    for c in ev.criteria:
        d = given.get(c["name"], {})
        lvl = d.get("level", c["llm_level"]) if "level" in d else (c["human_level"] or c["llm_level"])
        if lvl is not None and lvl not in LABELS:
            raise EvaluationError(422, "Le niveau doit être 1, 2, 3 ou 4.")
        if c["llm_level"] and lvl != c["llm_level"] and not (d.get("note") or c.get("human_note") or "").strip():
            raise EvaluationError(422, f"Expliquez la correction du critère « {c['name']} ».")
        criteria.append({**c, "human_level": lvl, "human_note": (d.get("note") if "note" in d else c.get("human_note")) or None})
    both = [c for c in criteria if c["llm_level"] and c["human_level"]]
    ev.criteria = criteria
    ev.score_final = weighted_score(criteria, "human_level")
    ev.metrics = {**(ev.metrics or {}), "agreement_compared": len(both),
                  "agreement_exact": round(sum(1 for c in both if c["llm_level"] == c["human_level"]) / len(both), 2) if both else None,
                  "agreement_within_one": round(sum(1 for c in both if abs(c["llm_level"] - c["human_level"]) <= 1) / len(both), 2) if both else None,
                  "corrected": sum(1 for c in both if c["llm_level"] != c["human_level"])}
    ev.validated_by_id, ev.validated_at = user.id, _now()
    pre = db.get(PreRegistration, ev.pre_registration_id)
    prog = db.get(Program, ev.program_id)
    log(db, user, "ai_evaluation_validated", f"Évaluation IA validée · score final {ev.score_final if ev.score_final is not None else '?'}/100"
        f" · {ev.metrics['corrected']} correction(s)", category="agent", institution=prog.institution.value if prog else None,
        pre_id=pre.id if pre else None, target=("ai_evaluation", ev.id))
    eval_log.record(eval_log.validated(ev, db.get(User, db.get(AiInterview, ev.interview_id).user_id), user))
    db.commit()
    return ev


def _who(db: Session, user_id: int | None) -> str | None:
    u = db.get(User, user_id) if user_id else None
    return (u.full_name or u.email) if u else None


def view(db: Session, ev: InterviewEvaluation) -> dict:
    """What the team reads (never the candidate)."""
    return {"id": ev.id, "interview_id": ev.interview_id, "status": ev.status, "error": ev.error,
            "score_llm": ev.score_llm, "score_final": ev.score_final,
            # how many criteria the scores rest on (a criterion left "non évaluable" is out of the score: said on the page)
            "score_basis": {"criteria": len(ev.criteria or []),
                            "llm": sum(1 for c in ev.criteria or [] if c.get("llm_level")),
                            "final": sum(1 for c in ev.criteria or [] if c.get("human_level")) if ev.validated_at else None},
            "criteria": [{**c, "human_label": LABELS.get(c.get("human_level")) if c.get("human_level") else None}
                         for c in ev.criteria or []],
            "answers": ev.answers or [], "report": ev.report or {}, "qcm": ev.qcm, "metrics": ev.metrics or {},
            "runs": len(ev.history or []), "llm": ev.llm, "evaluated_at": _iso(ev.evaluated_at),
            "validated_by": _who(db, ev.validated_by_id), "validated_at": _iso(ev.validated_at),
            "labels": LABELS,
            "note": "Aide à la décision pour l’équipe : ce n’est ni une note officielle ni une décision d’admission."}


def team_view(db: Session, pre_id: int) -> dict | None:
    ev = db.scalars(select(InterviewEvaluation).where(InterviewEvaluation.pre_registration_id == pre_id)).first()
    return view(db, ev) if ev else None


def metrics(evaluations: list[InterviewEvaluation]) -> dict:
    """Quality of Gemma as a judge, over all the evaluations given."""
    done = [e for e in evaluations if e.status == "done" and e.criteria]
    m = [e.metrics or {} for e in done]

    def ratio(num, den):
        n, d = sum(x.get(num) or 0 for x in m), sum(x.get(den) or 0 for x in m)
        return {"value": round(n / d, 2) if d else None, "count": d}

    def mean(key, rows):
        vals = [x.get(key) for x in rows if x.get(key) is not None]
        return {"value": round(sum(vals) / len(vals), 2) if vals else None, "count": len(vals)}

    validated = [x for e, x in zip(done, m) if e.validated_at]
    scores = [e.score_llm for e in done if e.score_llm is not None]
    finals = [e.score_final for e in done if e.score_final is not None]
    hallu = ratio("invented_quotes", "quotes")
    return {"evaluations": len(done), "validated": len(validated),
            "pending": sum(1 for e in evaluations if e.status in ("pending", "failed")),
            "mean_score_llm": round(sum(scores) / len(scores)) if scores else None,
            "mean_score_final": round(sum(finals) / len(finals)) if finals else None,
            "hallucination_rate": hallu, "faithfulness": ratio("report_supported", "report_claims"),
            "agreement_exact": mean("agreement_exact", validated), "agreement_within_one": mean("agreement_within_one", validated),
            "stability": mean("stability", m),
            "note": "Qualité de Gemma comme évaluateur (LLM as a judge) : hallucinations, fidélité du rapport, accord avec "
                    "l’humain et stabilité."}
