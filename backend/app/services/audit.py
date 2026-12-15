"""Activity log helper: one line per meaningful action, written in the same transaction as the action itself."""

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.models import AuditLog, User

ROLE_LABEL = {"candidate": "Candidat", "iit_head": "Responsable IIT", "isb_head": "Responsable ISB", "interviewer": "Conseiller",
              "direction": "Direction", "admin": "Administrateur"}


def actor_label(user: User | None) -> str:
    if user is None:
        return "Système"
    role = user.role.value if hasattr(user.role, "value") else str(user.role)
    return f"{user.full_name or user.email} · {ROLE_LABEL.get(role, role)}"


def log(db: Session, actor: User | None, action: str, summary: str, *, category: str = "dossier", institution: str | None = None,
        pre_id: int | None = None, target: tuple[str, int] | None = None, **detail) -> AuditLog:
    row = AuditLog(at=datetime.now(timezone.utc), actor_id=actor.id if actor else None, actor_label=actor_label(actor), action=action,
                   category=category, summary=summary[:500], institution=institution, pre_registration_id=pre_id,
                   target_type=target[0] if target else None, target_id=target[1] if target else None, detail=detail)
    db.add(row)
    return row
