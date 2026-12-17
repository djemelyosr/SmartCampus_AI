"""Sources and tools the agent may use, set by the academic heads (own institution) or the administrator (both)."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy.orm import Session

from app.api.catalog import ensure_scope, manager_only, scope_of
from app.db.session import get_db
from app.models.models import Institution, User
from app.services import agent_config

router = APIRouter(prefix="/agent/config", tags=["agent"])


class ConfigIn(BaseModel):
    """Only the entries to change, e.g. {"tools": {"creer_preinscription": false}}."""

    model_config = ConfigDict(extra="forbid")
    sources: dict[str, StrictBool] = Field(default_factory=dict)
    tools: dict[str, StrictBool] = Field(default_factory=dict)


@router.get("")
def list_configs(me: User = Depends(manager_only), db: Session = Depends(get_db)) -> list[dict]:
    """Configuration of each institution the account manages."""
    scope = scope_of(me)
    return [agent_config.describe(db, i.value) for i in ([scope] if scope else Institution)]


@router.get("/{institution}")
def get_config(institution: Institution, me: User = Depends(manager_only), db: Session = Depends(get_db)) -> dict:
    ensure_scope(me, institution)
    return agent_config.describe(db, institution.value)


@router.patch("/{institution}")
def update_config(institution: Institution, body: ConfigIn, me: User = Depends(manager_only), db: Session = Depends(get_db)) -> dict:
    ensure_scope(me, institution)
    try:
        agent_config.save(db, institution.value, me, body.sources, body.tools)
    except agent_config.ConfigError as exc:
        raise HTTPException(422, str(exc))
    db.commit()
    return agent_config.describe(db, institution.value)
