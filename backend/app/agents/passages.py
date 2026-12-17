"""Passages of the RAG corpus: the official catalogue cut into short, titled, sourced texts.

Built from the database at every search (about 1 000 short rows), so what a head has just archived, or a tariff that expired
this morning, can never be quoted: there is no index to refresh. Fees, payment terms and admission conditions go through
`official_info` (published, active and valid today), like every other answer of the agent.

Cutting: the items of one topic (conditions, fees, subjects of a semester...) are packed together up to `max_words`; a longer
item is cut at sentence, then comma boundaries, repeating `overlap` words. Every passage starts with its formation and topic, so
it stays understandable (and findable) on its own.
"""

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.dates import tn_today
from app.models.catalog import Curriculum, Specialty, Subject
from app.models.models import Program
from app.models.rag import Audience
from app.services import vector_store
from app.services.official_info import official_info

# kind of passage -> source a head can switch off (app/services/agent_config.py)
SOURCE_OF = {"presentation": "catalogue", "specialites": "catalogue", "debouches": "catalogue", "programme": "programmes",
             "admission": "admissions", "frais": "frais", "paiement": "paiement", "document": "documents"}
TITLES = {"presentation": "Présentation", "specialites": "Spécialités et parcours", "debouches": "Débouchés et métiers",
          "programme": "Matières", "admission": "Conditions d’admission", "frais": "Frais de scolarité",
          "paiement": "Modalités de paiement", "document": "Document"}
PERIODS = {"annual": "par an", "semester": "par semestre", "one_time": "une seule fois"}
LEVELS = {"licence": "Licence", "prepa": "Cycle préparatoire", "ingenierie": "Cycle ingénieur", "other": ""}


@dataclass(frozen=True)
class Passage:
    kind: str
    text: str
    program_id: int | None
    program: str  # name of the formation (or of the document)
    institution: str | None

    @property
    def source(self) -> str:
        return f"{self.institution} · {self.program}" if self.institution else self.program

    @property
    def title(self) -> str:
        return f"{self.source} — {TITLES[self.kind]}"


def _words(text: str) -> int:
    return len(text.split())


def split(text: str, max_words: int, overlap: int = 0) -> list[str]:
    """Cut a long text at sentence, then comma boundaries; only a single over-long clause is cut between words."""
    text = " ".join((text or "").split())
    if not text or _words(text) <= max_words:
        return [text] if text else []
    units: list[str] = []
    for sentence in re.split(r"(?<=[.;!?])\s+", text):
        for part in [sentence] if _words(sentence) <= max_words else re.split(r"(?<=,)\s+", sentence):
            w = part.split()
            units += [" ".join(w[i:i + max_words]) for i in range(0, len(w), max_words)]
    return pack(units, max_words, overlap, " ")


def pack(items: list[str], max_words: int, overlap: int = 0, sep: str = "\n") -> list[str]:
    """Group short items up to `max_words`; `overlap` words of the previous passage open the next one."""
    out: list[str] = []
    cur: list[str] = []
    for item in items:
        if cur and _words(sep.join(cur)) + _words(item) > max_words:
            done = sep.join(cur)
            out.append(done)
            cur = [" ".join(done.split()[-overlap:])] if overlap else []
        cur.append(item)
    return out + [sep.join(cur)] if cur else out


def amount(value: float) -> str:
    s = f"{value:,.2f}".replace(",", " ")
    return s[:-3] if s.endswith(".00") else s


def _scope(item) -> str:
    return f" [{item.specialty.name}]" if item.specialty is not None else ""


def build(db: Session, on: date | None = None, allowed: dict[str, set[str]] | None = None, *, max_words: int | None = None,
          overlap: int | None = None) -> list[Passage]:
    """Every passage an answer may quote. `allowed` = {institution: {sources switched on}} (None = no restriction)."""
    on = on or tn_today()
    max_words = max_words or settings.rag_chunk_words
    overlap = settings.rag_chunk_overlap if overlap is None else overlap
    out: list[Passage] = []

    def add(p: Program, kind: str, items: list[str]) -> None:
        inst = p.institution.value
        if allowed is not None and SOURCE_OF[kind] not in allowed.get(inst, set()):
            return
        pieces = [piece for item in items for piece in split(item, max_words, overlap)]
        out.extend(Passage(kind, text, p.id, p.name, inst) for text in pack(pieces, max_words))

    programs = db.scalars(select(Program).where(Program.active.is_(True)).order_by(Program.id)).all()
    specialties: dict[int, list[Specialty]] = defaultdict(list)
    for s in db.scalars(select(Specialty).where(Specialty.active.is_(True)).order_by(Specialty.id)).all():
        specialties[s.program_id].append(s)
    subjects: dict[int, dict[tuple, list[str]]] = defaultdict(lambda: defaultdict(list))
    rows = db.execute(select(Curriculum.program_id, Curriculum.id, Curriculum.name, Subject.semester, Subject.name)
                      .join(Subject, Subject.curriculum_id == Curriculum.id)
                      .where(Curriculum.active.is_(True), Subject.active.is_(True)).order_by(Curriculum.id, Subject.semester, Subject.id))
    for pid, cid, cname, semester, name in rows:
        subjects[pid][(cid, cname, semester)].append(name)

    for p in programs:
        years = f"Durée : {p.duration_years} an{'s' if p.duration_years > 1 else ''}. " if p.duration_years else ""
        level = f"{LEVELS.get(p.level.value) or ''}. " if LEVELS.get(p.level.value) else ""
        add(p, "presentation", [f"{level}{years}{p.description or ''}"])
        specs = specialties[p.id]
        if specs:
            names = "Spécialités : " + " ; ".join(s.name for s in specs) + "."
            add(p, "specialites", [names, *[f"{s.name} : {s.description}" for s in specs if (s.description or "").strip()]])
        if p.career_outcomes:
            add(p, "debouches", [", ".join(p.career_outcomes)])
        for (_, cname, semester), names in subjects[p.id].items():
            head = f"{cname}{f', semestre {semester}' if semester else ''} : "
            add(p, "programme", [head + ", ".join(names)])

        info = official_info(db, p, on=on)
        conditions = [f"{c.title}{_scope(c)}{'' if c.required else ' (facultatif)'}"
                      f"{f' — seuil : {c.threshold:g}' if c.threshold is not None else ''} : {c.description.strip()}"
                      for c in info["admission_conditions"]]
        add(p, "admission", conditions or ([p.admission_requirements] if (p.admission_requirements or "").strip() else []))
        add(p, "frais", [f"{f.label}{_scope(f)} : {amount(f.amount)} {f.currency} {PERIODS[f.period.value]}. {f.description.strip()}"
                         for f in info["fees"]])
        add(p, "paiement", [f"{t.title}{_scope(t)} : {t.description.strip()}" for t in info["payment_terms"]])

    # Uploaded documents (needs pgvector): only passages of published, active, valid, public documents (SA-46).
    for c in vector_store.visible_chunks(db, {Audience.public}, on):
        inst = c.institution.value if c.institution else None
        ok = allowed is None or ("documents" in allowed.get(inst, set()) if inst else all("documents" in s for s in allowed.values()))
        if ok:
            out.extend(Passage("document", t, c.program_id, c.source, inst) for t in split(c.content, max_words, overlap))
    return out
