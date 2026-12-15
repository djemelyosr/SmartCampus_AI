"""SA-78 - the LLM proposes interview questions for a formation; a human validates them.

Input: the official description of the formation (presentation, admission requirements, outcomes, specialties) and the
questions already in its bank (to avoid duplicates). Output: questions with a reference answer, a difficulty and a theme.

Safety: the proposals are stored INACTIVE with source="ia": no candidate ever sees them until an academic head has read,
corrected if needed and activated them. Every proposal is checked (allowed theme and difficulty, length, no duplicate);
an unusable answer is rejected rather than stored. The LLM never changes an existing question.
"""

import json
import re

from app.agents import llm
from app.core.config import settings
from app.models.models import Program

CATEGORIES = ("motivation", "connaissances", "projet", "communication", "mise_en_situation")
DIFFICULTIES = ("facile", "moyen", "difficile")
POINTS = {"facile": 5, "moyen": 5, "difficile": 10}

SYSTEM = (
    "Tu aides l'équipe des admissions de l'IIT et de l'ISB (Sfax, Tunisie) à préparer l'entretien d'orientation des "
    "candidats. Tu proposes des questions d'entretien en français, claires, bienveillantes et adaptées à un bachelier ou "
    "à un étudiant. Règles : appuie-toi uniquement sur la description de la formation fournie ; n'invente ni frais, ni "
    "date, ni condition d'admission ; pas de question sur la vie privée, la religion, la santé, la famille ou l'argent ; "
    "pas de question à laquelle on répond par oui ou non ; ne reprends pas une question déjà présente dans la banque. "
    "Pour chaque question, donne une réponse de référence : les éléments attendus dans une bonne réponse, en une ou deux phrases. "
    "Réponds UNIQUEMENT avec un objet JSON valide, sans texte autour, de la forme : "
    '{"questions": [{"category": "...", "difficulty": "...", "text": "...", "reference_answer": "..."}]} '
    f"avec category parmi {', '.join(CATEGORIES)} et difficulty parmi {', '.join(DIFFICULTIES)}."
)


class GenerationError(Exception):
    """The LLM could not be used (disabled, unreachable) or gave nothing usable. `status` is the HTTP code to return."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def describe(prog: Program) -> str:
    parts = [f"Formation : {prog.name} ({prog.institution.value}, niveau {prog.level.value})"]
    if prog.description:
        parts.append(f"Présentation : {prog.description[:1500]}")
    if prog.admission_requirements:
        parts.append(f"Conditions d'admission : {prog.admission_requirements[:600]}")
    if prog.career_outcomes:
        parts.append("Débouchés : " + ", ".join(str(x) for x in prog.career_outcomes[:10]))
    specialties = [s.name for s in (prog.specialties or []) if s.active]
    if specialties:
        parts.append("Parcours / spécialités : " + ", ".join(specialties[:10]))
    return "\n".join(parts)


def prompt(prog: Program, count: int, existing: list[str], difficulty: str | None, category: str | None) -> list[dict]:
    wish = f"Propose exactement {count} nouvelles questions"
    if difficulty:
        wish += f", toutes de difficulté « {difficulty} »"
    else:
        wish += ", en variant la difficulté (facile, moyen, difficile)"
    wish += f", toutes sur le thème « {category} »." if category else ", en variant les thèmes."
    known = "\n".join(f"- {q}" for q in existing[:40]) or "(aucune)"
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": f"{describe(prog)}\n\nQuestions déjà dans la banque (à ne pas répéter) :\n{known}\n\n{wish}"}]


def _norm(text: str) -> str:
    return re.sub(r"[^\w]+", " ", text.lower()).strip()


def parse(raw: str, existing: list[str], count: int, difficulty: str | None, category: str | None) -> tuple[list[dict], int]:
    """Valid proposals (at most `count`) and how many were rejected."""
    raw = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.S)
    raw = re.sub(r"```(?:json)?", "", raw)
    start, end = raw.find("{"), raw.rfind("}")
    items = None
    if start != -1 and end > start:
        try:
            data = json.loads(raw[start:end + 1])
            items = data.get("questions") if isinstance(data, dict) else None
        except ValueError:
            items = None
    if items is None:  # some models answer with the bare list
        s, e = raw.find("["), raw.rfind("]")
        try:
            items = json.loads(raw[s:e + 1]) if s != -1 and e > s else None
        except ValueError:
            items = None
    if not isinstance(items, list):
        return [], 0
    seen = {_norm(q) for q in existing}
    kept, rejected = [], 0
    for it in items:
        if not isinstance(it, dict):
            rejected += 1
            continue
        text = " ".join(str(it.get("text", "")).split())
        ref = " ".join(str(it.get("reference_answer", "")).split())
        cat = str(it.get("category", "")).strip().lower().replace(" ", "_").replace("é", "e")
        diff = str(it.get("difficulty", "")).strip().lower()
        cat = category or (cat if cat in CATEGORIES else "connaissances")
        diff = difficulty or (diff if diff in DIFFICULTIES else "moyen")
        if not (5 <= len(text) <= 2000) or not ref or len(ref) > 4000 or _norm(text) in seen or len(kept) >= count:
            rejected += 1
            continue
        seen.add(_norm(text))
        kept.append({"category": cat, "difficulty": diff, "text": text, "reference_answer": ref, "max_points": POINTS[diff]})
    return kept, rejected


def generate(prog: Program, count: int, existing: list[str], difficulty: str | None = None,
             category: str | None = None) -> tuple[list[dict], int]:
    """Ask the LLM; raises GenerationError when it is disabled, unreachable or gives nothing usable."""
    if not settings.llm_enabled:
        raise GenerationError(503, "Le LLM n'est pas activé (LLM_ENABLED=false) : la génération de questions est indisponible")
    try:
        raw = llm._post(prompt(prog, count, existing, difficulty, category),
                        max_tokens=settings.llm_generation_max_tokens, temperature=settings.llm_generation_temperature)
    except Exception as exc:  # timeout, tunnel down, bad payload
        llm.log.warning("Question generation: LLM unavailable (%s)", exc)
        raise GenerationError(503, "Le LLM est indisponible pour le moment : vérifiez qu'il est allumé, puis réessayez") from exc
    kept, rejected = parse(raw, existing, count, difficulty, category)
    if not kept:
        raise GenerationError(502, "Le LLM n'a proposé aucune question exploitable : réessayez")
    return kept, rejected
