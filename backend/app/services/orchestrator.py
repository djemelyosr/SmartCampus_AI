"""Supervisor of the agentic layer: language -> memory -> intent -> choice of a tool -> execution by the backend -> reply.

One bounded agent (docs/architecture_agentique.md). The rules choose the tool when the request is clear; the LLM is asked only when
they do not recognise it (app/services/tool_selection.py). Whoever chooses, the tools run through `agent_tools.run()`, which checks
the permissions, the configuration of the institution and the limits, and asks for an explicit confirmation before changing data.
Replies are sourced texts; an optional LLM rephrases them in Derja (`llm.polish()`) without changing facts.
run_agent() keeps its original signature. Steps are traced in meta["trace"], tool calls in meta["tools"].
"""

import logging
import re

from sqlalchemy.orm import Session

from app.agents import llm, orientation, profile as prof, rag
from app.agents.language import detect_language, intents_in, norm, tokens
from app.agents.replies import QUICK, RECALL_LABELS, label, tr
from app.core.dates import tn_today
from app.models.models import Conversation, Program, User
from app.models.rag import Audience
from app.services import agent_config, agent_tools, document_answer, session_memory as sm, tool_selection as pick, vector_store

DECISION_TOKENS = {"admis", "admise", "accepte", "acceptee", "maqboul", "مقبول", "مقبولة"}
RESUMABLE = {"preinscription", "compare"}  # requests the agent interrupted by asking a question
MAX_FOLLOWUP_TOKENS = 8  # a bare answer is short; a long message is a new request
GUEST_SIGNUP = {  # a pre-registration needs an account: the visitor is invited to create one, nothing is stored
    "fr": "Pour faire une pré-inscription, il faut un compte candidat (gratuit). Créez-le via « Créer un compte » : vous pourrez ensuite la lancer ici en un message. En attendant, je peux vous renseigner sur les formations, les conditions et les frais.",
    "tn": "باش تعمل تسجيل أوّلي لازمك حساب مترشّح (ببلاش). اعمل حسابك من «إنشاء حساب» و بعدها نعمللك التسجيل هنا. وقتها نجّم نعاونك على الاختصاصات و الشروط و المصاريف.",
    "arabizi": "Bech ta3mel pré-inscription lazmek compte candidat (gratuit). A3mel compte men « Créer un compte » w baed na3mlek l'inscription houni. Fil wa9t hedha n9dar n3awnek fil formations, les conditions w les frais.",
}
RECALL_NAME_WORDS = ("esm", "ism", "nom", "appelle", "name", "اسم", "إسم")
# "What did I tell you about X?": a question about oneself ("ma moyenne", "moyenti", "3andi"...) whose subject the
# candidate already STATED earlier in this session. The answer quotes that statement: nothing is generated.
QUESTION_WORDS = {"quel", "quelle", "quels", "quelles", "combien", "quoi", "comment", "ou", "chno", "chnou", "chnowa", "chnoua",
                  "chniya", "chnia", "9addech", "9adech", "kifech", "win", "wa9tech", "شنوة", "شنو", "شنية", "قداش", "كيفاش", "وين", "what", "how"}
SELF_FR = {"mon", "ma", "mes", "moi", "je", "j", "jai", "my", "i"}
SELF_VERBS = {"nheb", "n7eb", "nehb", "nhab", "nokhdem", "nkhdem", "nekhdem", "n9ra", "nakra", "nkamel", "nkamal", "9rit", "ena"}
CONCEPT_LABELS = {"ia_data": "IA / data", "maths": "maths", "physique": "physique", "informatique": "informatique",
                  "gestion": "gestion", "finance": "finance", "ingenierie": "ingénierie", "pratique": "pratique",
                  "progressif": "progressif", "prepa": "prépa", "licence": "licence"}
NOT_SELF = {"brabi", "behi", "bahi", "9oulli", "9olli", "yaani", "ya3ni", "fil", "ki", "chnia", "esmi"}
RECALL_STOP = rag.STOP | QUESTION_WORDS | SELF_FR | {"est", "sont", "cest", "tu", "te", "souviens", "rappelle", "rappelles", "dit", "dis",
                                                   "9oltlek", "tetfakker", "quelle", "quel", "ena", "enti", "3andi", "andi", "lik", "liya"}


def _content_stems(text: str) -> set[str]:
    return {t[:4] for t in tokens(text) if len(t) > 2 and t not in RECALL_STOP and not t.isdigit()}


def _asks_about_self(text: str) -> bool:
    toks = tokens(text)
    if not ("?" in text or set(toks) & QUESTION_WORDS):
        return False
    if re.search(r"\bj['’]|\b(?:je|moi|mon|ma|mes|my|i)\b", text.lower()):  # "où j'habite ?" (the apostrophe is dropped by norm)
        return True
    return bool(set(toks) & (SELF_FR | SELF_VERBS)) or any(
        (len(t) >= 4 and t.endswith("i") and t.isascii() and t not in NOT_SELF) or (len(t) >= 3 and t.endswith("ي")) for t in toks)


def _said_before(text: str, mem: dict) -> str | None:
    """Most recent earlier STATEMENT of the candidate (not a question) about what this question asks."""
    if not _asks_about_self(text):
        return None
    asked = _content_stems(text)
    if not asked:
        return None
    best, best_score = None, 0
    for turn in reversed(mem["turns"][:-1]):  # the last turn is the current question; most recent first
        said = turn.get("t", "")
        if turn.get("r") != "user" or "?" in said or set(tokens(said)) & QUESTION_WORDS:
            continue
        # quote only the part of the sentence that answers ("esmi Yosr, 3andi bac math w moyenti 14.5" -> "moyenti 14.5")
        parts = [x.strip() for x in re.split(r"[,;!]|\.(?=\s|$)|\s(?:w|et|and|و)\s", said) if x.strip()] or [said]
        for part in parts:
            score = len(asked & _content_stems(part))
            if score > best_score:
                best, best_score = part, score
    return best


def _recall(db: Session, lang: str, text: str, profile: dict, mem: dict) -> str:
    """Answer "what did I tell you?" ONLY from what the candidate said in this conversation (never from the model)."""
    t = norm(text)
    if any(norm(w) in t for w in RECALL_NAME_WORDS):
        return tr("recall_name", lang, name=profile["name"]) if profile.get("name") else tr("recall_name_unknown", lang)
    facts = []
    if profile.get("name"):
        facts.append(("name", profile["name"]))
    if profile.get("level"):
        facts.append(("level", profile["level"]))
    for key in ("subjects", "interests", "goal", "style"):
        if profile.get(key):
            facts.append((key, ", ".join(CONCEPT_LABELS.get(v, v) for v in profile[key])))
    names = [p.name for p in _programs(db, mem.get("last_programs") or [])]
    if names:
        facts.append(("programs", ", ".join(names)))
    if not facts:
        return tr("recall_none", lang)
    return tr("recall_summary", lang, facts=" ; ".join(f"{label(RECALL_LABELS, k, lang)} : {v}" for k, v in facts))


NOTED = {"subjects": "matières", "interests": "centres d’intérêt", "goal": "objectif", "level": "niveau", "style": "préférence", "tracks": "parcours envisagés"}


def _lang(conv: Conversation, text: str) -> str:
    lang = detect_language(text)
    # very short neutral messages keep the language already used in the conversation
    if lang == "fr" and conv.language in ("tn", "arabizi") and len(tokens(text)) <= 2:
        lang = conv.language
    conv.language = lang
    return lang


def _ask(lang: str, profile: dict) -> tuple[str, str | None]:
    slot = prof.next_missing(profile)
    if slot:
        profile["asked"].append(slot)
        return tr(f"q_{slot}", lang), slot
    return "", None


def _programs(db: Session, ids: list[int]) -> list[Program]:
    return [p for p in (db.get(Program, i) for i in ids) if p]


def _resume(db: Session, user: User, text: str, intents: list[str], mem: dict) -> str | None:
    """A short bare answer ("la licence en informatique", "c'est fait") continues the request the agent interrupted."""
    pending = mem.get("pending") or {}
    intent = pending.get("intent")
    if intent not in RESUMABLE or intents or len(tokens(text)) > MAX_FOLLOWUP_TOKENS:
        return None
    if pick.named_programs(db, text):
        return intent
    if pending.get("program") and user is not None and user.profile and user.profile.consent_given:  # consent was the missing piece
        return intent
    return None


def _resolve_program(db: Session, text: str, profile: dict, mem: dict) -> Program | None:
    named = pick.named_programs(db, text)
    if len(named) == 1:
        return named[0]
    if named:
        return None
    recent = _programs(db, mem["last_programs"])
    if len(recent) == 1:  # "this one" = the only formation just discussed
        return recent[0]
    chosen = profile.get("chosen_program")
    return db.get(Program, chosen) if chosen else None


def _info_programs(db: Session, text: str, profile: dict, mem: dict) -> list[Program]:
    """Formations an information question is about: named in the message, else just discussed, else the shortlist, else RAG."""
    progs = pick.named_programs(db, text)[:2]
    if not progs:
        progs = _programs(db, mem["last_programs"])[:2]  # follow-up: "et les frais ?"
    if not progs and profile["shortlist"]:
        progs = _programs(db, profile["shortlist"][:2])
    if not progs:
        hits = rag.retrieve(db, text, limit=2)
        progs = _programs(db, [h["program_id"] for h in hits if h["program_id"]])
    return [p for p in progs if p.active][:2]


def _compare_programs(db: Session, text: str, profile: dict, mem: dict) -> list[Program]:
    progs = rag.find_programs_named(db, text)
    if len(progs) < 2:  # "et la prépa ?" = compare with the formation just discussed, then with the shortlist
        progs += [p for p in _programs(db, mem["last_programs"]) if p not in progs]
    if len(progs) < 2 and profile["shortlist"]:
        progs = _programs(db, profile["shortlist"])
    return progs[:3]


THRESHOLD = re.compile(r"\b(?:moyenne|note|score|seuil)\b.*\b(?:minimal|minimum|minimale|mini|faut|requis|requise|exige|exigee|demande|demandee)|"
                       r"\b(?:quelle|combien de) (?:moyenne|note)\b")


def _has_threshold(db: Session, progs: list[Program]) -> bool:
    from app.services.official_info import official_info

    return any(c.threshold is not None for p in progs for c in official_info(db, p)["admission_conditions"])


def _open_message(ctx, text: str, question: bool, changed: dict, use, call) -> None:
    """A message the rules do not recognise: a free question goes to the sources; the LLM, when it is on, may choose another tool."""
    if pick.wants_advice(text):
        return  # "que me conseillez-vous ?": the orientation questions, then the proposal
    result = None
    if question:
        result = call("rechercher_information", {"question": text[:2000]})
        if result.status != "empty":
            return use(result)
    elif changed:
        return  # the candidate talks about themself: the profile is being completed
    choice = pick.choose_with_llm(ctx, text)
    if choice and not (result and choice.tool == "rechercher_information"):  # that search has just found nothing
        second = call(choice.tool, choice.args, choice.decided_by)
        if second.reply:
            return use(second)
    if result and ctx.lang == "fr" and not (changed and pick.talks_about_self(text)):
        use(result)  # nothing official on this: say so and offer an adviser rather than change the subject


def _document_answer(db: Session, lang: str, text: str, mem: dict) -> dict | None:
    """SA-54 / SA-55: answer from the uploaded official documents (vector database, published public ones only).
    None when no passage fits, so the agent goes on as before (handoff, profile question...)."""
    if not vector_store.is_available(db):
        return None
    try:
        res = document_answer.answer(db, text, lang=lang, audiences={Audience.public}, history=mem.get("turns"))
    except Exception:  # the document search must never break the conversation
        logging.getLogger("smartcampus.agent").exception("document answer failed")
        return None
    return res if res["found"] else None


def run_agent(db: Session, conv: Conversation, user: User | None, text: str) -> dict:
    state = dict(conv.state or {})
    profile = state.get("profile") or prof.empty()
    for k, v in prof.empty().items():
        profile.setdefault(k, v)
    lang = _lang(conv, text)
    if user is None:  # visitor without account: the working memory travels with the client, nothing is stored here
        raw = dict(state.get("memory") or {})
        if sm.guest_expired(raw):  # idle too long, too old or tampered: start again from nothing (slots included)
            raw, profile = {}, prof.empty()
        fresh = not raw  # before bound(), which fills the missing keys in place
        row, mem = None, sm.bound(raw)
    else:
        row, mem, fresh = sm.load(db, conv)  # temporary working memory: recent turns, last formations, pending question
    intents = intents_in(text)
    resumed = _resume(db, user, text, intents, mem)
    if resumed:
        intents = [resumed]
    changed = prof.extract(profile, text)
    sm.record_turn(mem, "user", text)
    trace = [f"language={lang}", f"intents={intents}", f"profile_update={sorted(changed)}",
             f"memory={'new' if fresh else 'reused'}" + (f", resumed={resumed}" if resumed else "")]
    meta: dict = {"agent": "supervisor", "language": lang, "intents": intents}
    reply, sources, replies, action = "", [], [], "fallback"
    focus: list[int] = []  # formations this answer is about -> what "it / this one" means next turn
    pending: dict | None = None  # question asked back to the candidate, to resume once answered
    ctx = agent_tools.Context(db=db, user=user, lang=lang, profile=profile, mem=mem, today=tn_today(), config=agent_config.load(db),
                              conversation_id=conv.id)

    def use(result: agent_tools.Result) -> None:
        """The result of a tool becomes the answer of this message."""
        nonlocal reply, sources, action, focus, pending, replies
        reply, sources, action, pending = result.reply, result.sources, result.action, result.pending
        focus = result.programs or focus
        meta.update(result.data)
        if result.handoff:
            meta["handoff"] = True
        if result.status == "to_confirm":
            replies = QUICK["confirm"][lang]
        if result.action == "shortlist":
            profile["shortlist"], replies = result.programs, QUICK["shortlist"][lang]

    def call(tool: str, args: dict | None = None, by: str = "rule") -> agent_tools.Result:
        return agent_tools.run(ctx, tool, args or {}, decided_by=by)

    asked = (mem.get("pending") or {}).get("confirm")
    confirmed = agent_tools.confirm(ctx, asked, text) if isinstance(asked, dict) else None
    if asked:
        trace.append(f"confirmation={confirmed.status if confirmed else 'dropped'}")
    intents = meta["intents"] = pick.refine(text, intents, lang)
    info_kinds = [k for k in ("conditions", "frais", "paiement", "debouches", "duree") if k in intents][:3]
    question = pick.is_question(text)

    if confirmed:
        use(confirmed)
    elif set(tokens(text)) & DECISION_TOKENS or "human" in intents:
        use(call("transferer_conseiller"))
    elif "recall" in intents and any(norm(w) in norm(text) for w in RECALL_NAME_WORDS):
        reply, action = _recall(db, lang, text, profile, mem), "recall"
    elif said := _said_before(text, mem):
        reply, action = tr("recall_said", lang, quote=said), "recall"
    elif "recall" in intents:
        reply, action = _recall(db, lang, text, profile, mem), "recall"
    elif "preinscription" in intents and user is None:  # a pre-registration belongs to an account
        reply, action = GUEST_SIGNUP.get(lang, GUEST_SIGNUP["fr"]), "need_account"
    elif "preinscription" in intents:
        prog = _resolve_program(db, text, profile, mem)
        if prog is None:
            reply, action, pending = tr("preinsc_which", lang), "ask_program", {"intent": "preinscription"}
        else:
            profile["chosen_program"] = prog.id
            use(call("creer_preinscription", {"program": prog.id}))  # never creates here: it asks for the confirmation
    elif "rdv" in intents:
        reply, action = tr("rdv", lang), "explain_rdv"
    elif "qcm" in intents:
        reply, action = tr("qcm", lang), "explain_qcm"
    elif "compare" in intents:
        progs = _compare_programs(db, text, profile, mem)
        if len(progs) < 2:
            reply, action, pending = tr("compare_need", lang), "ask_compare", {"intent": "compare"}
        else:
            use(call("comparer_formations", {"programs": [p.id for p in progs]}))
    elif info_kinds:
        progs = _info_programs(db, text, profile, mem)
        doc = None if progs else _document_answer(db, lang, text, mem)  # official documents before a human
        if doc:
            reply, action, meta["documents"] = doc["answer"], "rag_documents", doc
            sources = [document_answer.source_label(x) for x in doc["sources"]]
        elif not progs:
            reply, action, meta["handoff"] = tr("no_source", lang), "no_source_handoff", True
        else:
            use(call("consulter_fiche", {"programs": [p.id for p in progs], "kinds": info_kinds}))
            if THRESHOLD.search(norm(text)) and "conditions" in info_kinds and not _has_threshold(db, progs):
                reply = tr("no_threshold", lang) + "\n" + reply + "\n\n" + tr("no_source", lang)
                action, meta["handoff"] = "no_source_handoff", True
    elif ("greeting" in intents or "thanks" in intents) and not changed and not question:
        action = "greeting" if "greeting" in intents else "thanks"
        reply = tr(action, lang)
        replies = QUICK["greeting"][lang] if action == "greeting" else []
    else:
        _open_message(ctx, text, question, changed, use, call)
        if question and (not reply or action in ("no_source_handoff", "rag_partial")):
            doc = _document_answer(db, lang, text, mem)  # the uploaded documents before a handoff or a profile question
            if doc:
                reply, action, meta["documents"] = doc["answer"], "rag_documents", doc
                sources, pending = [document_answer.source_label(x) for x in doc["sources"]], None
                meta.pop("handoff", None)
        if not reply:  # nothing to look up: get to know the candidate, then propose formations
            ask, slot = _ask(lang, profile)
            if prof.completeness(profile) >= 3 or (not ask and orientation.profile_concepts(profile)):
                result = call("recommander_formations")
                if result.reply:
                    use(result)
            if not reply and (changed or ask):
                noted = ", ".join(NOTED[k] for k in changed if k in NOTED)
                reply = (tr("ack_ask", lang, noted=noted) if noted else "") + ask
                action = f"ask_{slot}" if slot else "ack"
                if slot:
                    pending = {"slot": slot}
        if not reply.strip():
            reply = tr("fallback", lang)

    if changed.get("name") and action not in llm.SKIP_ACTIONS and action != "recall":
        reply = tr("hello_name", lang, name=changed["name"]) + reply  # the candidate just introduced themself
    trace += [f"tool={c['tool']}:{c['status']}" + (f"({c['reason']})" if c["reason"] else "") for c in ctx.calls] + [f"action={action}"]
    meta["tools"] = [{k: c[k] for k in ("tool", "decided_by", "status", "reason", "ms")} for c in ctx.calls]
    meta.update({"action": action, "sources": sources, "trace": trace, "profile_completeness": prof.completeness(profile)})
    if replies:
        meta["replies"] = replies
    state["profile"] = profile
    conv.state = state
    if user is not None:
        prof.sync_to_db(db, user, profile)

    # Keep only what is useful for the next message: the formations just discussed and the open question.
    if focus:
        mem["last_programs"] = focus[: sm.MAX_PROGRAMS]
    mem["last_intent"] = intents[0] if intents else mem.get("last_intent")
    mem["last_action"], mem["pending"] = action, pending
    # Optional existing Derja LLM (no fine-tuning): rephrases the sourced reply, falls back to it when unfaithful.
    doc_labels = {document_answer.source_label(x) for x in meta.get("documents", {}).get("sources", [])}
    names = [s.split(" · ", 1)[-1] for s in sources if s not in doc_labels]  # document titles are not formation names
    if profile.get("name") and profile["name"] in reply:
        names.append(profile["name"])  # the LLM rewrite must keep the candidate's name unchanged
    if meta.get("documents", {}).get("used_llm"):  # already generated from the passages in the right language (SA-54)
        meta["llm"] = {"used": False, "skipped": "document_answer_generated"}
    else:
        reply, meta["llm"] = llm.polish(reply, lang, action=action, history=mem["turns"], names=names)
    sm.record_turn(mem, "assistant", reply, action)
    if row is None:  # visitor: the bounded, stamped memory goes back to the client with the state
        state["memory"] = sm.guest_stamp(sm.bound(mem))
        conv.state = state
    else:
        sm.save(row, mem)
    left = max(0, int((sm.aware(row.expires_at) - sm.now()).total_seconds())) if row is not None else sm.guest_left(state["memory"])
    meta["memory"] = {"new": fresh, "resumed": resumed, "expires_in_seconds": left}
    return {"content": reply, "meta": meta}


class GuestConversation:
    """In-memory stand-in for Conversation: a visitor has no account, so nothing is written to the database."""

    id = None
    user_id = None

    def __init__(self, state: dict | None = None):
        self.state = dict(state or {})
        lang = self.state.get("language")
        self.language = lang if lang in ("fr", "tn", "arabizi") else None


def run_guest(db: Session, text: str, state: dict | None) -> tuple[dict, dict]:
    """Answer a visitor with the same agent (catalogue, official info, orientation) minus everything that needs an account.
    Returns (reply, new_state): the profile slots, the working memory and the language go back to the client."""
    conv = GuestConversation(state)
    reply = run_agent(db, conv, None, text)
    new_state = dict(conv.state)
    new_state["language"] = conv.language
    return reply, new_state
