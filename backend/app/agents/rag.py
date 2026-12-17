"""Retrieval over the official IIT/ISB corpus.

`search()` finds the passages (app/agents/passages.py) that answer a question: BM25 on normalised French words, after
1. resolving the formation(s) named in the question, 2. recognising its topic (fees, admission, careers...).
It returns nothing when the corpus does not cover the question, so the agent says so instead of inventing. No external service:
an embedding model can be added later as a second score in `search()`; measure it with evaluation/evaluer_rag.py.
`retrieve()` is the former formation-level scoring, kept to find a formation from a vague message.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.language import concepts_in, norm, tokens
from app.agents.passages import Passage, build
from app.core.config import settings
from app.models.models import Program
from app.models.rag import Audience
from app.services import vector_store

STOP = {"le", "la", "les", "de", "des", "du", "un", "une", "et", "en", "pour", "je", "tu", "est", "ce", "que", "qui", "quoi", "dans", "sur", "au", "aux", "a", "d", "l", "el", "w", "fi", "mta3"}
FIELDS = ("description", "admission_requirements", "duration", "careers")


def program_tags(p: Program) -> set[str]:
    txt = f"{p.name} {p.description} {' '.join(p.career_outcomes or [])}"
    tags = set(concepts_in(txt))
    tags.add(p.level.value)
    if p.level.value == "prepa":
        tags |= {"maths", "physique", "progressif"}
    if p.level.value == "ingenierie":
        tags |= {"ingenierie", "maths"}
    if p.institution.value == "IIT":
        tags |= {"informatique"} if p.level.value in ("licence", "ingenierie") else set()
    return tags


def program_passages(p: Program) -> dict[str, str]:
    outs = ", ".join(p.career_outcomes or []) or "Non renseigné"
    dur = f"{p.duration_years} an(s)" if p.duration_years else "Durée à confirmer auprès de l’établissement"
    return {
        "description": p.description or "",
        "admission_requirements": p.admission_requirements or "À confirmer auprès de l’établissement.",
        "duration": dur,
        "careers": outs,
    }


def source_label(p: Program) -> str:
    return f"{p.institution.value} · {p.name}"


def retrieve(db: Session, query: str, limit: int = 3) -> list[dict]:
    """Return [{source, program_id, name, text, score}] best first. Empty list = no sourced answer (never invent)."""
    q = {t for t in tokens(query) if t not in STOP and len(t) > 2} | set(concepts_in(query))
    out: list[dict] = []
    for p in db.scalars(select(Program).where(Program.active.is_(True))).all():
        hay = set(tokens(f"{p.name} {p.description} {' '.join(p.career_outcomes or [])}")) | program_tags(p)
        score = len(q & hay) + (3 if any(t in set(tokens(p.name)) for t in q) else 0)
        if score:
            out.append({"source": source_label(p), "program_id": p.id, "name": p.name, "text": p.description, "score": score})
    if vector_store.is_available(db):
        # Only passages of published, valid, public documents (SA-46): the agent answers visitors and candidates.
        for c in vector_store.search(db, query, audiences={Audience.public}, k=10):
            hits = len(q & set(tokens(c["text"])))
            if hits:
                out.append({"source": c["source"], "program_id": c["program_id"], "name": c["title"], "text": c["text"][:400],
                            "score": hits, "page": c["page"]})
    out.sort(key=lambda r: r["score"], reverse=True)
    return out[:limit]


def find_programs_named(db: Session, text: str) -> list[Program]:
    """Programmes explicitly mentioned (by name, level, domain) in a message, for comparisons."""
    cs = set(concepts_in(text)) | {t for t in tokens(text) if len(t) > 2}
    res = []
    for p in db.scalars(select(Program).where(Program.active.is_(True))).all():
        tags = program_tags(p) | set(tokens(p.name))
        # a programme is "named" when a domain/level concept or one of its name words appears
        if cs & (tags - {"informatique"} if len(cs) > 1 else tags):
            res.append(p)
    return res


# --- passage search ------------------------------------------------------------------------------------------------------
# Words of a question that say nothing about its subject (compared after `stem`).
NOISE = set("""le la les l un une des de du d et ou en au aux a y il elle on ils ce cet cette ces se s sa son ses sur dans par pour avec sans
je j tu vous nous me m moi mon ma mes votre vos notre nos leur qui que qu quoi quel quelle quels quelles dont ou comment combien quand est sont
etre ete ai as avez ont avoir fait faire faut peut peux puis pouvez peuvent doit dois veux voudrais souhaite aimerais savoir connaitre si ne pas
plus moins tres bien bon tout tous toute toutes autre aussi apres avant pendant entre vers chez comme ainsi donc mais car iit isb ecole institut
formation etude etudier etudie etudiant offre propose proposez propos existe exister parler parle parlez dire dites donner donne donnez donnent permet permettent
information renseignement merci bonjour svp plait possible acceder entrer entre rentrer passer avoir obtenir integrer choisir suivre jusqu
the of in and est-ce t quelque chose sujet concernant question prendre prepare preparer preparation chaque directement haute
passe passer passent deroule fois plusieurs quelques""".split())
# One vocabulary for the question and the corpus: stem -> canonical word.
CANON = {}
for _word, _variants in {
    "frais": "tarif prix cout coute coutent couter montant cher chere scolarite budget depense depenser", "paiement": "payer paie paient paye payement regler reglement tranche versement mensuel mensuellement facilite mensualite echelonner",
    "reduction": "remise rabais", "remboursement": "rembourse rembourser rembourses restitue", "majoration": "augmente augmentent augmentation augmenter",
    "baccalaureat": "bac baccalaureats", "preparatoire": "prepa", "mastere": "master masters msc", "ingenieur": "ingenierie ingenieurs",
    "condition": "prerequis requis requise exige exigee demande demandee accepte acceptee necessaire obligatoire admission admettre acces accede eligible integre suffit critere etape procedure processus modalite", "diplome": "titulaire",
    "document": "piece papier fournir justificatif", "inscription": "inscrire inscrivent preinscription candidature candidater inscrit inscrite postuler postule deposer", "limite": "cloture cloturer delai deadline termine terminer terminent ferme fermer fin expire",
    "debouche": "metier emploi job embauche recrutement carriere travailler travail profession poste devenir", "duree": "dure", "annee": "an ans", "enseigne": "enseignee enseignes enseignement cours",
    "matiere": "module programme apprend apprendre", "specialite": "parcours option filiere branche", "comptabilite": "comptable comptables",
    "securite": "cybersecurite cyber", "iot": "connecte connectes", "ia": "ai", "anglais": "english", "droit": "juridique law",
    "accredite": "accreditation habilite labellise label reconnu reconnue reconnaissance agree agreee", "industrie": "industriel industrielle", "energie": "energetique",
    "electrique": "electricite", "mobilite": "echange abroad", "cv": "curriculum", "entretien": "entrevue", "mecatronique": "mecatro", "international": "etranger etrangere", "selection": "selectionne selectionner selectionnee retenu",
    "langue": "langues",
    "economie": "economique economics", "gestion": "management",
}.items():
    for _v in _variants.split():
        CANON[_v] = _word
# Topic of the question -> kinds of passages that can answer it.
TOPICS: list[tuple[str, set[str], set[str]]] = [  # (name, words of the question, kinds)
    ("paiement", {"paiement", "reduction", "remboursement", "virement", "cheque", "espece"}, {"paiement"}),
    ("frais", {"frais", "majoration", "droit d'inscription"}, {"frais"}),
    ("debouches", {"debouche"}, {"debouches"}),
    ("programme", {"matiere", "semestre"}, {"programme"}),
    ("specialites", {"specialite"}, {"specialites", "presentation"}),
    ("admission", {"condition", "baccalaureat", "document", "dossier", "inscription", "limite", "entretien", "concour", "test", "moyenne",
                   "niveau", "diplome", "seuil", "selection", "age"}, {"admission"}),
    ("duree", {"duree"}, {"presentation"}),
    ("langue", {"langue"}, {"presentation", "admission"}),
]
LEVEL_WORDS = {"licence": {"licence"}, "prepa": {"preparatoire"}, "ingenierie": {"genie", "ingenieur"}, "other": {"mastere"}}
GENERIC_NAME = {"licence", "mastere", "genie", "national", "nationale", "professionnel", "systeme", "intelligent", "cycle", "science",
                "administration", "entreprise", "construit", "co"}
ORDINALS = {"premier": "1", "premiere": "1", "1er": "1", "1ere": "1", "deuxieme": "2", "second": "2", "seconde": "2", "2e": "2", "2eme": "2",
            "troisieme": "3", "3e": "3", "quatrieme": "4", "cinquieme": "5", "sixieme": "6"}


def stem(word: str) -> str:
    """Light French normalisation: ordinal, plural, then the shared vocabulary."""
    w = ORDINALS.get(word, word)
    if w in CANON:
        return CANON[w]
    if len(w) > 5 and w.endswith("aux"):  # internationaux -> international
        w = w[:-3] + "al"
    elif len(w) > 3 and w[-1] in "sx" and not w.endswith(("ss", "ais", "ois", "us", "is", "as")):
        w = w[:-1]
    return CANON.get(w, w)


def terms(text: str) -> list[str]:
    t = re.sub(r"[’'\-/.]", " ", text.lower())  # "l'IIT", "est-il", "e-commerce"
    return [stem(w) for w in re.findall(r"\w+", norm(t)) if w not in NOISE and (len(w) > 1 or w.isdigit()) and stem(w) not in NOISE]


ALIASES = {"lba": "business administration", "bi": "business intelligence", "rh": "ressources humaines", "isa": "architecture"}


# "avec un bac économie et gestion": what follows "bac" describes the candidate, not the formation asked about.
_BAC = re.compile(r"\bbac(?:calaureat)?s?\b.*?(?=\b(?:pour|permet|permettent|peut|peuvent|puis|donne|en|a|la|au|licence|mastere|master|cycle|genie)\b|[?,;.]|$)")


_BACKGROUND = re.compile(r"\b(?:apres|avec|j ai|jai|titulaire d|mon|ma) (?:une?|la|le|ma|mon)? ?(?:licence|mastere|master|diplome|prepa|cycle)\b[^,;?.]*")
_FEE_NAME = re.compile(r"\bdroits? d.? ?inscription")  # the registration fee, not the degree in law


def resolve_programs(programs: list[Program], question: str) -> list[Program]:
    """Formation(s) a question names, best match only ("licence en gestion" -> one formation, "master en finance" -> two)."""
    plain = norm(question.replace("’", " ").replace("'", " "))
    if plain != (rest := _BACKGROUND.sub(" ", plain)):  # "le mastère en finance après une licence en comptabilité": the first one
        first = resolve_programs(programs, rest)
        if first:
            return first
    question = _FEE_NAME.sub(" ", _BAC.sub(" ", norm(question.replace("’", " ").replace("'", " "))))
    words = tokens(question)
    q = set(terms(" ".join([question, *[ALIASES[w] for w in words if w in ALIASES]])))
    names = {p.id: set(terms(p.name)) for p in programs}
    df = Counter(t for ts in names.values() for t in ts)
    levels = {lv for lv, ws in LEVEL_WORDS.items() if ws & q}
    scored = []
    for p in programs:
        own = names[p.id] - GENERIC_NAME
        hit = own & q
        level_ok = p.level.value in levels
        if p.level.value == "prepa":
            if not level_ok:
                continue
            hit = own or {"preparatoire"}
        elif not hit or (levels and not level_ok and not (levels == {"prepa"})):
            continue
        weight = sum(math.log(1 + len(programs) / df[t]) for t in hit if t in df) or 1.0
        raw = set(tokens(p.name))
        # ties: share of the name that is covered, then the exact words ("mastère" is not "master")
        scored.append((round(weight + 0.6 * len(hit) / max(1, len(own)) + 0.25 * len(raw & set(words)), 4), p))
    if not scored:
        return []
    if "prepa" in levels and any(p.level.value != "prepa" for _, p in scored):  # "une prépa pour faire génie civil ?"
        scored = [(s, p) for s, p in scored if p.level.value != "prepa"]
    best = max(s for s, _ in scored)
    return [p for s, p in scored if s >= best - 0.15][:3]


# The corpus describes formations, not people ("qui est le directeur ?" must not match the job "directeur général").
_PERSON = re.compile(r"^\W*(?:qui est|qui sont|c est qui)\b")


_EXISTS = re.compile(r"(?:proposez|avez|offrez|existe|y a).*\b(?:licence|mastere|master|formation|doctorat|diplome|filiere|cursus)\b")


def topics_of(question: str) -> list[tuple[str, set[str]]]:
    q = set(terms(question))
    plain = norm(question.replace("’", " ").replace("'", " "))
    if re.search(r"\bavant (?:le|la|l|un|une|d)\b", plain):  # "quelles études avant le master ?"
        q = q | {"condition"}
    if re.search(r"combien (?:on |je |doit on |dois je )?(?:paie|paye|payer|coute)|combien .*\bpaie", plain):  # an amount, not a way to pay
        q = (q - {"paiement"}) | {"frais"}
    if _FEE_NAME.search(plain):
        q = (q - {"inscription"}) | {"frais"}
    if re.search(r"combien d.? ?ann?ee?s?|combien d.? ?ans|combien de temps", plain):
        q = q | {"duree"}
    found = [(name, kinds) for name, words, kinds in TOPICS if words & q]
    if any(n in ("frais", "paiement") for n, _ in found):  # "réduction si je paie à l'inscription": money, not admission
        found = [f for f in found if f[0] in ("frais", "paiement")]
    return found


@dataclass
class Hit:
    passage: Passage
    score: float


@dataclass
class Found:
    hits: list[Hit] = field(default_factory=list)
    programs: list[Program] = field(default_factory=list)  # formations named in the question
    topics: list[str] = field(default_factory=list)
    coverage: float = 0.0  # share of the meaningful words of the question found in the best passages (weighted by rarity)
    reason: str | None = None  # why the question is not answered: not_covered | not_published | partial
    # partial: the formation is known, but a word of the question appears nowhere; the closest passages are shown with that warning

    @property
    def answered(self) -> bool:
        return bool(self.hits) and self.reason is None


def search(db: Session, question: str, *, k: int | None = None, allowed: dict[str, set[str]] | None = None, on: date | None = None,
           corpus: list[Passage] | None = None, min_coverage: float | None = None, within: list[int] | None = None) -> Found:
    """The `k` passages that best answer the question, or none with the reason.

    `within`: formations being discussed, used when the question names none ("et pour les matières ?")."""
    k = k or settings.rag_top_k
    min_coverage = settings.rag_min_coverage if min_coverage is None else min_coverage
    corpus = build(db, on, allowed) if corpus is None else corpus
    programs = db.scalars(select(Program).where(Program.active.is_(True)).order_by(Program.id)).all()
    found = Found(programs=resolve_programs(programs, question))
    topics = topics_of(question)
    found.topics = [n for n, _ in topics]
    q = set(terms(question))
    plain = norm(question.replace("’", " ").replace("'", " "))
    if re.search(r"combien (?:d |de )(?:etudiant|eleve|personne|candidat|place)", plain):
        q.add("#effectif")  # a number of people, whatever the rest of the question
    if not found.programs and _EXISTS.search(plain):  # "avez-vous une licence en psychologie ?": a subject called "psychologie" is not a yes
        corpus = [p for p in corpus if p.kind != "programme"]
    if not corpus or not q:
        found.reason = "not_covered"
        return found

    docs = [Counter(terms(f"{p.program} {p.title.split(' — ')[-1]} {p.text}")) for p in corpus]
    n, avg = len(docs), sum(sum(d.values()) for d in docs) / len(docs)
    df = Counter(t for d in docs for t in d)
    idf = {t: math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5)) for t in q}
    if not found.programs and within:
        found.programs = [p for p in programs if p.id in within]
    named = {p.id for p in found.programs}
    kinds = set().union(*[ks for _, ks in topics]) if topics else set()

    hits = []
    for p, d in zip(corpus, docs):
        if named and p.program_id not in named:
            continue
        size = sum(d.values())
        s = sum(idf[t] * d[t] * 2.2 / (d[t] + 1.2 * (0.25 + 0.75 * size / avg)) for t in q if d[t])
        if s > 0:
            hits.append(Hit(p, s + (settings.rag_topic_boost if p.kind in kinds else 0.0)))
    hits.sort(key=lambda h: -h.score)
    found.hits = hits[:k]

    # Is the question really covered? Words that only name the formation or the topic prove nothing about the rest.
    topic_words = {w for name, ws, _ in TOPICS if name in found.topics for w in ws} | {"duree"}
    topic_words -= {"moyenne", "seuil"}  # a precise figure: covered only when a passage really gives it
    name_words = {t for p in found.programs for t in terms(p.name)} | {w for ws in LEVEL_WORDS.values() for w in ws} | {"cycle"}
    seen = {t for h in found.hits for t in terms(f"{h.passage.program} {h.passage.text}")}
    total = sum(idf.values())
    covered = sum(w for t, w in idf.items() if t in seen or (t in topic_words and any(h.passage.kind in kinds for h in found.hits))
                  or (named and t in name_words))
    found.coverage = round(covered / total, 3) if total else 0.0
    money = {"frais", "paiement"} & set(found.topics)
    if money and not any(h.passage.kind in money for h in hits):
        found.reason = "not_published"
    elif not hits or _PERSON.match(norm(question)):
        found.reason = "not_covered"
    elif found.coverage < min_coverage or "#effectif" in q:
        found.reason = "partial" if named else "not_covered"
    return found
