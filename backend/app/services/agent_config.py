"""What the agent is allowed to use, institution by institution: official sources and predefined business tools.

The lists below are fixed in the code: a head switches an entry on or off, nobody can add a tool from the dashboard. Each
head configures their own institution; the administrator configures both (same rule as the catalogue). Stored in `app_settings`
(one document per institution, only the choices made), read again at every message: a change applies to the next answer.
"""

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.models import AppSetting, Institution, User
from app.services.audit import log


@dataclass(frozen=True)
class Entry:
    key: str
    label: str
    description: str
    default: bool = True
    locked: bool = False  # always on, cannot be changed
    writes: bool = False  # changes data: the candidate must confirm every time
    needs: tuple[str, ...] = ()  # the tool is useless unless at least one of these sources is on


SOURCES: dict[str, Entry] = {e.key: e for e in (
    Entry("catalogue", "Catalogue des formations", "Présentation, durée, spécialités et débouchés des formations actives."),
    Entry("programmes", "Programmes pédagogiques", "Matières par semestre."),
    Entry("admissions", "Conditions d’admission", "Conditions publiées et valides aujourd’hui : diplômes, dossier, dates limites."),
    Entry("frais", "Frais de scolarité", "Tarifs publiés et valides aujourd’hui."),
    Entry("paiement", "Modalités de paiement", "Modalités publiées et valides aujourd’hui."),
    Entry("documents", "Documents importés", "Passages de documents officiels (nécessite pgvector).", default=False),
)}
TOOLS: dict[str, Entry] = {e.key: e for e in (
    Entry("rechercher_information", "Recherche dans les sources", "Retrouve les passages officiels qui répondent à une question libre (RAG).",
          needs=tuple(SOURCES)),
    Entry("consulter_fiche", "Consulter une formation", "Lit les conditions, frais, paiement, débouchés ou durée d’une formation.",
          needs=("catalogue", "admissions", "frais", "paiement")),
    Entry("comparer_formations", "Comparer des formations", "Met deux ou trois formations côte à côte.", needs=("catalogue",)),
    Entry("recommander_formations", "Proposer des formations", "Propose deux ou trois pistes à partir du profil du candidat.", needs=("catalogue",)),
    Entry("creer_preinscription", "Créer une préinscription", "Crée un brouillon de préinscription après confirmation explicite du candidat.",
          writes=True),
    Entry("transferer_conseiller", "Transférer à un conseiller", "Passe la main à l’équipe admissions. Toujours disponible.", locked=True),
)}
INSTITUTIONS = tuple(i.value for i in Institution)


def _key(institution: str) -> str:
    return f"agent_tools:{institution}"


@dataclass(frozen=True)
class AgentConfig:
    """Effective permissions at one moment: {institution: {keys switched on}}."""

    sources: dict[str, set[str]]
    tools: dict[str, set[str]]

    def allows(self, tool: str, institution: str) -> bool:
        return tool in self.tools.get(institution, set())

    def institutions_for(self, tool: str) -> set[str]:
        return {i for i, keys in self.tools.items() if tool in keys}

    def sources_for(self, tool: str) -> dict[str, set[str]]:
        """Sources this tool may read, in the institutions where the tool itself is on."""
        return {i: self.sources[i] for i in self.institutions_for(tool)}


def _effective(entries: dict[str, Entry], chosen: dict) -> dict[str, bool]:
    return {k: True if e.locked else bool(chosen.get(k, e.default)) for k, e in entries.items()}


def _stored(db: Session, institution: str) -> tuple[AppSetting | None, dict]:
    row = db.get(AppSetting, _key(institution))
    return row, dict(row.value or {}) if row else {}


def load(db: Session) -> AgentConfig:
    sources, tools = {}, {}
    for inst in INSTITUTIONS:
        _, value = _stored(db, inst)
        src = {k for k, on in _effective(SOURCES, value.get("sources") or {}).items() if on}
        sources[inst] = src
        tools[inst] = {k for k, on in _effective(TOOLS, value.get("tools") or {}).items() if on and (not TOOLS[k].needs or src & set(TOOLS[k].needs))}
    return AgentConfig(sources, tools)


def describe(db: Session, institution: str) -> dict:
    """Everything a settings screen needs, labels included."""
    row, value = _stored(db, institution)
    src, tls = _effective(SOURCES, value.get("sources") or {}), _effective(TOOLS, value.get("tools") or {})
    usable = load(db).tools[institution]
    by = db.get(User, row.updated_by_id) if row and row.updated_by_id else None
    at = row.updated_at if row else None
    return {
        "institution": institution,
        "sources": [{"key": e.key, "label": e.label, "description": e.description, "enabled": src[e.key], "locked": e.locked}
                    for e in SOURCES.values()],
        "tools": [{"key": e.key, "label": e.label, "description": e.description, "enabled": tls[e.key], "locked": e.locked,
                   "writes": e.writes, "requires_confirmation": e.writes, "requires_one_of": list(e.needs), "usable": e.key in usable}
                  for e in TOOLS.values()],
        "updated_at": (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).isoformat() if at else None,
        "updated_by": (by.full_name or by.email) if by else None,
    }


class ConfigError(ValueError):
    pass


def save(db: Session, institution: str, actor: User, sources: dict[str, bool], tools: dict[str, bool]) -> None:
    """Change the given entries only. Unknown or locked entries are refused as a whole (nothing is saved)."""
    for given, known in ((sources, SOURCES), (tools, TOOLS)):
        unknown = sorted(set(given) - set(known))
        if unknown:
            raise ConfigError(f"Élément inconnu : {', '.join(unknown)}")
        locked = [known[k].label for k, on in given.items() if known[k].locked and not on]
        if locked:
            raise ConfigError(f"Toujours actif, ne peut pas être désactivé : {', '.join(locked)}")
    row, value = _stored(db, institution)
    before = {**_effective(SOURCES, value.get("sources") or {}), **_effective(TOOLS, value.get("tools") or {})}
    changed = {k: on for k, on in {**sources, **tools}.items() if before[k] != on}
    new = {"sources": {**(value.get("sources") or {}), **sources}, "tools": {**(value.get("tools") or {}), **tools}}
    row = row or AppSetting(key=_key(institution))
    row.value, row.updated_at, row.updated_by_id = new, datetime.now(timezone.utc), actor.id
    db.add(row)
    if changed:
        labels = {**{k: e.label for k, e in SOURCES.items()}, **{k: e.label for k, e in TOOLS.items()}}
        summary = ", ".join(f"{labels[k]} {'activé' if on else 'désactivé'}" for k, on in changed.items())
        log(db, actor, "agent_config", f"Outils de l’agent {institution} · {summary}", category="rights", institution=institution, changed=changed)
