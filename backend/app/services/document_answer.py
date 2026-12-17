"""Answer a question from the official documents (SA-54) and return it with its sources (SA-55).

Chain:  question -> retrieval query (Derja / Arabizi words mapped to the French vocabulary of the documents)
        -> vector search restricted to published, valid, authorised documents (SA-46)
        -> passages above RAG_DOC_MIN_SCORE -> LLM prompt with numbered passages -> checked answer citing [n]
        -> {answer, sources: [{n, title, source, page, excerpt...}]}.

Safety rules (the agent must never invent official information):
  * no passage good enough -> no answer, the agent hands over to a human ("no_source");
  * the LLM only sees the passages and must cite them; an answer containing a number that is in no passage, citing a
    passage that does not exist, or written in the wrong script is rejected;
  * LLM disabled, unreachable or rejected -> extractive answer (the most relevant sentences of the passages, cited).
"""

import logging
import re
from collections.abc import Iterable

from sqlalchemy.orm import Session

from app.agents import llm
from app.agents.language import concepts_in, detect_language, intents_in, norm, tokens
from app.agents.replies import tr
from app.core.config import settings
from app.models.models import Institution, User
from app.models.rag import Audience
from app.services import vector_store

log = logging.getLogger("smartcampus.document_answer")

NO_ANSWER = "PAS_DE_REPONSE"
EXCERPT_CHARS = 240

# Derja / Arabizi questions use other words than the French documents: add the French vocabulary of what was asked.
INTENT_TERMS = {
    "conditions": "conditions d'admission dossier de candidature",
    "frais": "frais de scolarité tarif",
    "paiement": "paiement tranches modalités de paiement",
    "debouches": "débouchés métiers carrière",
    "duree": "durée des études années",
    "preinscription": "inscription candidature dossier",
    "rdv": "rendez-vous entretien",
    "qcm": "test qcm",
}
CONCEPT_TERMS = {"ia_data": "intelligence artificielle données"}

LANGUAGE_NAME = {"fr": "français", **llm.DIALECT}
INTRO = {
    "fr": "D’après les documents officiels :",
    "tn": "حسب الوثائق الرسمية :",
    "arabizi": "7asb el wetha2e9 er-rasmiya :",
}
SYSTEM = (
    "Tu es l’assistant d’orientation SmartCampus (IIT et ISB). Réponds à la question UNIQUEMENT à partir des passages "
    "numérotés ci-dessous, extraits de documents officiels publiés. Règles strictes : n’utilise aucune autre connaissance ; "
    "n’invente aucun chiffre, montant, date, condition ni débouché ; recopie les montants et les dates exactement ; après "
    "chaque information, cite le numéro du passage entre crochets, par exemple [1] ; si les passages ne permettent pas de "
    f"répondre, réponds seulement {NO_ANSWER} ; ne décide jamais d’une admission ; réponds en {{language}}, en 2 à 6 phrases, "
    "sans parler de ces règles."
)
_CITATION = re.compile(r"\[(\d{1,2})\]")
_NUMBER = re.compile(r"(?<![^\W\d_])\d+(?![^\W\d_])")  # not the Arabizi letters 3, 7, 9... inside a word
_SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n+")


def retrieval_query(question: str, lang: str) -> str:
    """The question plus the French words of its intents and topics (helps Derja / Arabizi questions find French text)."""
    extra = [INTENT_TERMS[i] for i in intents_in(question) if i in INTENT_TERMS]
    extra += [CONCEPT_TERMS.get(c, c.replace("_", " ")) for c in concepts_in(question)]
    if lang == "fr" and not extra:
        return question
    return " ".join([question, *dict.fromkeys(extra)])


def _label(p: dict) -> str:
    return f"{p['title']} — p. {p['page']}" if p.get("page") else p["title"]


def build_messages(question: str, passages: list[dict], lang: str, history: list[dict] | None = None) -> list[dict]:
    """Chat messages for the LLM: rules + numbered passages + the question (SA-54)."""
    numbered = "\n\n".join(f"[{i}] ({_label(p)})\n{p['text']}" for i, p in enumerate(passages, 1))
    context = ""
    if history:
        context = "Échanges récents (contexte seulement) :\n" + "\n".join(
            f"{'Candidat' if t.get('r') == 'user' else 'Guide'} : {t.get('t', '')}" for t in history[-4:]) + "\n\n"
    return [
        {"role": "system", "content": SYSTEM.format(language=LANGUAGE_NAME.get(lang, LANGUAGE_NAME["fr"]))},
        {"role": "user", "content": f"{context}Passages :\n{numbered}\n\nQuestion : {question}"},
    ]


def check_answer(answer: str, passages: list[dict], question: str, lang: str) -> str | None:
    """None when the generated answer can be shown, otherwise why it is rejected."""
    if not answer.strip():
        return "empty"
    cited = {int(n) for n in _CITATION.findall(answer)}
    if any(n < 1 or n > len(passages) for n in cited):
        return "unknown_citation"
    allowed = set(_NUMBER.findall(question)) | {n for p in passages for n in _NUMBER.findall(p["text"])}
    if any(n not in allowed for n in _NUMBER.findall(_CITATION.sub(" ", answer))):
        return "numbers_not_in_sources"
    if len(answer) > 2500:
        return "too_long"
    letters = [c for c in answer if c.isalpha()]
    arabic = sum(1 for c in letters if "؀" <= c <= "ۿ") / max(1, len(letters))
    if (lang == "tn" and arabic < 0.25) or (lang in ("fr", "arabizi") and arabic > 0.3):
        return "wrong_script"
    return None


def _best_sentences(text: str, query_words: set[str], limit: int = 2, max_chars: int = 320) -> str:
    sentences = [s.strip() for s in _SENTENCE.split(text) if len(s.strip()) > 2]
    if not sentences:
        return text[:max_chars]
    ranked = sorted(range(len(sentences)), key=lambda i: (-len(query_words & set(tokens(sentences[i]))), i))
    keep = sorted(ranked[:limit])  # original order reads better
    out = " ".join(sentences[i] for i in keep)
    return out if len(out) <= max_chars else out[: max_chars - 1].rsplit(" ", 1)[0] + "…"


def extractive_answer(question: str, passages: list[dict], lang: str, max_passages: int = 3) -> str:
    """No LLM: the most relevant sentences of the best passages, each followed by its citation."""
    words = {norm(t) for t in tokens(question) if len(t) > 2}
    lines = [f"• {_best_sentences(p['text'], words)} [{i}]" for i, p in enumerate(passages[:max_passages], 1)]
    return INTRO.get(lang, INTRO["fr"]) + "\n" + "\n".join(lines)


def _source(n: int, p: dict) -> dict:
    excerpt = " ".join(p["text"].split())
    return {
        "n": n, "title": p["title"], "source": p["source"], "page": p.get("page"), "score": p["score"],
        "document_id": p["document_id"], "chunk_id": p["chunk_id"], "institution": p.get("institution"),
        "excerpt": excerpt if len(excerpt) <= EXCERPT_CHARS else excerpt[: EXCERPT_CHARS - 1].rsplit(" ", 1)[0] + "…",
    }


def source_label(s: dict) -> str:
    """Short text shown as a chip in the chat: "Guide des admissions IIT 2026 · p. 2"."""
    return f"{s['title']} · p. {s['page']}" if s.get("page") else s["title"]


def answer(
    db: Session, question: str, *, lang: str | None = None, user: User | None = None,
    audiences: Iterable[Audience] | None = None, k: int | None = None, institution: Institution | None = None,
    program_id: int | None = None, history: list[dict] | None = None,
) -> dict:
    """Answer from the documents. Raises vector_store.VectorStoreUnavailable when there is no vector database."""
    lang = lang or detect_language(question)
    k = max(1, min(k or settings.rag_doc_top_k, vector_store.MAX_K))
    found = vector_store.search(db, retrieval_query(question, lang), user=user, audiences=audiences, k=k,
                                institution=institution, program_id=program_id)
    passages = [p for p in found if p["score"] >= settings.rag_doc_min_score]
    result = {"language": lang, "found": False, "sources": [], "used_llm": False, "fallback": None}
    if not passages:
        return {**result, "answer": tr("no_source", lang), "fallback": "no_passage"}

    text, used_llm, fallback = None, False, None
    if not settings.llm_enabled:
        fallback = "llm_disabled"
    elif not settings.rag_doc_llm_answers:
        fallback = "rag_doc_llm_answers_off"
    else:
        try:
            out = llm._THINK.sub("", llm._post(build_messages(question, passages, lang, history))).strip()
        except Exception as exc:  # timeout, refused connection, bad payload
            log.warning("LLM unavailable for the document answer (%s): extractive answer", exc)
            fallback = "llm_unavailable"
        else:
            if NO_ANSWER in out:
                return {**result, "answer": tr("no_source", lang), "fallback": "llm_no_answer", "used_llm": True}
            fallback = check_answer(out, passages, question, lang)
            if fallback is None:
                text, used_llm = out, True
            else:
                log.info("LLM document answer rejected: %s", fallback)
    if text is None:
        text = extractive_answer(question, passages, lang)

    cited = {int(n) for n in _CITATION.findall(text)}
    sources = [_source(i, p) for i, p in enumerate(passages, 1) if not cited or i in cited]
    return {**result, "answer": text, "found": True, "sources": sources, "used_llm": used_llm, "fallback": fallback,
            "model": settings.llm_model if used_llm else None}
