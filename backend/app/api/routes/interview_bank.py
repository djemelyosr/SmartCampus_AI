"""Interview question bank and scoring criteria (SA-78), with questions proposed by the LLM (Gemma) and validated by a head.

Tables: interview_questions and evaluation_criteria. Consumers: the interactive interview (SA-79) reads the questions of a
formation, the evaluation (SA-80) reads its reference answers and weighted criteria, both through GET /programs/{id}.

Rights: an academic head manages the bank of the formations of their institution, the administrator manages everything
(common items included), an interviewer only reads. A candidate never reaches these routes (reference answers are internal).
Nothing is deleted: DELETE deactivates, PATCH {"active": true} reactivates.
"""

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.agents import question_gen
from app.api.catalog import scope_of
from app.api.deps import require_roles
from app.core.config import settings
from app.db.session import get_db
from app.models.models import EvaluationCriterion, InterviewQuestion, Program, Role, User
from app.services.audit import log

router = APIRouter(prefix="/interview-bank", tags=["interview-bank"])

READERS = require_roles(Role.interviewer, Role.iit_head, Role.isb_head)  # the administrator always passes
MANAGERS = require_roles(Role.iit_head, Role.isb_head)
CATEGORIES = "^(motivation|connaissances|projet|communication|mise_en_situation)$"
DIFFICULTIES = "^(facile|moyen|difficile)$"
ORDER = {"facile": 0, "moyen": 1, "difficile": 2}


class _In(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class QuestionIn(_In):
    program_id: int | None = None  # empty = common question (administrator only)
    category: str = Field(pattern=CATEGORIES)
    text: str = Field(min_length=5, max_length=2000)
    reference_answer: str = Field("", max_length=4000)
    difficulty: str = Field("moyen", pattern=DIFFICULTIES)
    max_points: int = Field(5, ge=1, le=20)


class QuestionUpdate(_In):
    category: str | None = Field(None, pattern=CATEGORIES)
    text: str | None = Field(None, min_length=5, max_length=2000)
    reference_answer: str | None = Field(None, max_length=4000)
    difficulty: str | None = Field(None, pattern=DIFFICULTIES)
    max_points: int | None = Field(None, ge=1, le=20)
    active: bool | None = None


class CriterionIn(_In):
    program_id: int | None = None  # empty = common criterion (administrator only)
    name: str = Field(min_length=2, max_length=120)
    description: str = Field("", max_length=2000)
    weight: int = Field(ge=1, le=100)
    levels: list[str] = Field(default_factory=list, max_length=6)


class CriterionUpdate(_In):
    name: str | None = Field(None, min_length=2, max_length=120)
    description: str | None = Field(None, max_length=2000)
    weight: int | None = Field(None, ge=1, le=100)
    levels: list[str] | None = Field(None, max_length=6)
    active: bool | None = None


# --- helpers -------------------------------------------------------------------------------------------------------------
def _program(db: Session, program_id: int) -> Program:
    prog = db.get(Program, program_id)
    if prog is None:
        raise HTTPException(404, "Formation introuvable")
    return prog


def _can_manage(db: Session, user: User, program_id: int | None) -> Program | None:
    """The formation of the item (None = common); 403 when the user may not change it."""
    if program_id is None:
        if user.role != Role.admin:
            raise HTTPException(403, "Seul un administrateur peut modifier les éléments communs à toutes les formations")
        return None
    prog = _program(db, program_id)
    scope = scope_of(user)
    if scope is not None and scope != prog.institution:
        raise HTTPException(403, f"Seuls les responsables {prog.institution.value} peuvent modifier la banque de cette formation")
    return prog


def _can_read(db: Session, user: User, program_id: int) -> Program:
    prog = _program(db, program_id)
    scope = scope_of(user)
    if scope is not None and scope != prog.institution:
        raise HTTPException(403, f"Cette formation relève de l'établissement {prog.institution.value}")
    return prog


def _visible(stmt, model, user: User):
    """An academic head sees the common items and those of the formations of their institution."""
    scope = scope_of(user)
    if scope is None:
        return stmt
    return stmt.where(or_(model.program_id.is_(None), model.program_id.in_(select(Program.id).where(Program.institution == scope))))


def _q(q: InterviewQuestion) -> dict:
    return {"id": q.id, "program_id": q.program_id, "common": q.program_id is None, "category": q.category, "text": q.text,
            "reference_answer": q.reference_answer, "difficulty": q.difficulty, "max_points": q.max_points, "active": q.active,
            "source": q.source or "equipe"}


def _c(c: EvaluationCriterion) -> dict:
    return {"id": c.id, "program_id": c.program_id, "common": c.program_id is None, "name": c.name, "description": c.description,
            "weight": c.weight, "levels": c.levels or [], "active": c.active}


def _weight_used(db: Session, program_id: int | None, except_id: int | None = None) -> int:
    stmt = select(func.coalesce(func.sum(EvaluationCriterion.weight), 0)).where(EvaluationCriterion.active.is_(True))
    stmt = stmt.where(EvaluationCriterion.program_id.is_(None) if program_id is None else EvaluationCriterion.program_id == program_id)
    if except_id is not None:
        stmt = stmt.where(EvaluationCriterion.id != except_id)
    return int(db.scalar(stmt) or 0)


def _check_weight(db: Session, program_id: int | None, weight: int, except_id: int | None = None) -> None:
    used = _weight_used(db, program_id, except_id)
    if used + weight > 100:
        raise HTTPException(422, f"La somme des poids dépasserait 100 % : {used} % déjà utilisés, il reste {100 - used} %")


def _levels(levels: list[str] | None) -> list[str] | None:
    if levels is None:
        return None
    clean = [x.strip() for x in levels]
    if any(not x or len(x) > 300 for x in clean):
        raise HTTPException(422, "Chaque niveau doit être un texte non vide de 300 caractères au plus")
    return clean


def _where(prog: Program | None) -> str:
    return prog.name if prog else "toutes les formations"


# --- questions -----------------------------------------------------------------------------------------------------------
@router.get("/questions")
def list_questions(program_id: int | None = None, common: bool | None = None, difficulty: str | None = None,
                   category: str | None = None, source: str | None = None, include_inactive: bool = False,
                   user: User = Depends(READERS), db: Session = Depends(get_db)):
    stmt = _visible(select(InterviewQuestion), InterviewQuestion, user)
    if program_id is not None:
        stmt = stmt.where(InterviewQuestion.program_id == program_id)
    if common is not None:
        stmt = stmt.where(InterviewQuestion.program_id.is_(None) if common else InterviewQuestion.program_id.is_not(None))
    if difficulty:
        stmt = stmt.where(InterviewQuestion.difficulty == difficulty)
    if category:
        stmt = stmt.where(InterviewQuestion.category == category)
    if source:
        stmt = stmt.where(InterviewQuestion.source == source)
    if not include_inactive and source != "ia":  # the proposals of the LLM are inactive until a head validates them
        stmt = stmt.where(InterviewQuestion.active.is_(True))
    return [_q(q) for q in db.scalars(stmt.order_by(InterviewQuestion.id)).all()]


@router.post("/questions", status_code=201)
def add_question(body: QuestionIn, user: User = Depends(MANAGERS), db: Session = Depends(get_db)):
    prog = _can_manage(db, user, body.program_id)
    q = InterviewQuestion(**body.model_dump(), created_by_id=user.id)
    db.add(q)
    db.flush()
    log(db, user, "interview_question_added", f"Question d'entretien ajoutée · {_where(prog)}", category="catalogue",
        institution=prog.institution.value if prog else None, target=("interview_question", q.id))
    db.commit()
    return _q(q)


def _question(db: Session, question_id: int) -> InterviewQuestion:
    q = db.get(InterviewQuestion, question_id)
    if q is None:
        raise HTTPException(404, "Question introuvable")
    return q


@router.patch("/questions/{question_id}")
def update_question(question_id: int, body: QuestionUpdate, user: User = Depends(MANAGERS), db: Session = Depends(get_db)):
    q = _question(db, question_id)
    prog = _can_manage(db, user, q.program_id)
    for k, v in body.model_dump(exclude_unset=True).items():
        if v is not None:
            setattr(q, k, v)
    log(db, user, "interview_question_updated", f"Question d'entretien modifiée · {_where(prog)}", category="catalogue",
        institution=prog.institution.value if prog else None, target=("interview_question", q.id))
    db.commit()
    return _q(q)


@router.delete("/questions/{question_id}", status_code=204)
def deactivate_question(question_id: int, user: User = Depends(MANAGERS), db: Session = Depends(get_db)):
    q = _question(db, question_id)
    prog = _can_manage(db, user, q.program_id)
    if not q.active:
        raise HTTPException(409, "Cette question est déjà désactivée")
    q.active = False
    log(db, user, "interview_question_deactivated", f"Question d'entretien désactivée · {_where(prog)}", category="catalogue",
        institution=prog.institution.value if prog else None, target=("interview_question", q.id))
    db.commit()
    return Response(status_code=204)


# --- criteria ------------------------------------------------------------------------------------------------------------
@router.get("/criteria")
def list_criteria(program_id: int | None = None, common: bool | None = None, include_inactive: bool = False,
                  user: User = Depends(READERS), db: Session = Depends(get_db)):
    stmt = _visible(select(EvaluationCriterion), EvaluationCriterion, user)
    if program_id is not None:
        stmt = stmt.where(EvaluationCriterion.program_id == program_id)
    if common is not None:
        stmt = stmt.where(EvaluationCriterion.program_id.is_(None) if common else EvaluationCriterion.program_id.is_not(None))
    if not include_inactive:
        stmt = stmt.where(EvaluationCriterion.active.is_(True))
    return [_c(c) for c in db.scalars(stmt.order_by(EvaluationCriterion.id)).all()]


@router.post("/criteria", status_code=201)
def add_criterion(body: CriterionIn, user: User = Depends(MANAGERS), db: Session = Depends(get_db)):
    prog = _can_manage(db, user, body.program_id)
    _check_weight(db, body.program_id, body.weight)
    data = body.model_dump()
    data["levels"] = _levels(data["levels"])
    c = EvaluationCriterion(**data, created_by_id=user.id)
    db.add(c)
    db.flush()
    log(db, user, "evaluation_criterion_added", f"Critère d'évaluation ajouté · {c.name} ({c.weight} %) · {_where(prog)}",
        category="catalogue", institution=prog.institution.value if prog else None, target=("evaluation_criterion", c.id))
    db.commit()
    return _c(c)


def _criterion(db: Session, criterion_id: int) -> EvaluationCriterion:
    c = db.get(EvaluationCriterion, criterion_id)
    if c is None:
        raise HTTPException(404, "Critère introuvable")
    return c


@router.patch("/criteria/{criterion_id}")
def update_criterion(criterion_id: int, body: CriterionUpdate, user: User = Depends(MANAGERS), db: Session = Depends(get_db)):
    c = _criterion(db, criterion_id)
    prog = _can_manage(db, user, c.program_id)
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    if "levels" in changes:
        changes["levels"] = _levels(changes["levels"])
    if changes.get("active", c.active):  # the criterion stays (or becomes) active: its new weight must still fit
        _check_weight(db, c.program_id, changes.get("weight", c.weight), except_id=c.id)
    for k, v in changes.items():
        setattr(c, k, v)
    log(db, user, "evaluation_criterion_updated", f"Critère d'évaluation modifié · {c.name} · {_where(prog)}", category="catalogue",
        institution=prog.institution.value if prog else None, target=("evaluation_criterion", c.id))
    db.commit()
    return _c(c)


@router.delete("/criteria/{criterion_id}", status_code=204)
def deactivate_criterion(criterion_id: int, user: User = Depends(MANAGERS), db: Session = Depends(get_db)):
    c = _criterion(db, criterion_id)
    prog = _can_manage(db, user, c.program_id)
    if not c.active:
        raise HTTPException(409, "Ce critère est déjà désactivé")
    c.active = False
    log(db, user, "evaluation_criterion_deactivated", f"Critère d'évaluation désactivé · {c.name} · {_where(prog)}",
        category="catalogue", institution=prog.institution.value if prog else None, target=("evaluation_criterion", c.id))
    db.commit()
    return Response(status_code=204)


# --- bank of one formation (used by SA-79 and SA-80) ------------------------------------------------------------------------
def bank_for(db: Session, prog: Program) -> dict:
    """Active questions of the formation + common ones (easy → hard), and the criteria that apply to it."""
    questions = db.scalars(select(InterviewQuestion).where(
        InterviewQuestion.active.is_(True),
        or_(InterviewQuestion.program_id == prog.id, InterviewQuestion.program_id.is_(None)))).all()
    questions = sorted(questions, key=lambda q: (ORDER.get(q.difficulty, 1), q.program_id is not None, q.id))
    own = db.scalars(select(EvaluationCriterion).where(EvaluationCriterion.active.is_(True),
                                                       EvaluationCriterion.program_id == prog.id).order_by(EvaluationCriterion.id)).all()
    criteria = own or db.scalars(select(EvaluationCriterion).where(EvaluationCriterion.active.is_(True),
                                                                   EvaluationCriterion.program_id.is_(None)).order_by(EvaluationCriterion.id)).all()
    total = sum(c.weight for c in criteria)
    by_level = {d: sum(1 for q in questions if q.difficulty == d) for d in ORDER}
    return {"program": {"id": prog.id, "name": prog.name, "institution": prog.institution.value},
            "questions": [_q(q) for q in questions], "questions_by_difficulty": by_level,
            "criteria": [_c(c) for c in criteria], "criteria_source": "formation" if own else "commun",
            "total_weight": total, "weights_complete": total == 100}


@router.get("/programs/{program_id}")
def program_bank(program_id: int, user: User = Depends(READERS), db: Session = Depends(get_db)):
    return bank_for(db, _can_read(db, user, program_id))


# --- questions proposed by the LLM (the AI part of SA-78) -----------------------------------------------------------------
class GenerateIn(_In):
    count: int = Field(5, ge=1, le=10)
    difficulty: str | None = Field(None, pattern=DIFFICULTIES)
    category: str | None = Field(None, pattern=CATEGORIES)


@router.post("/programs/{program_id}/generate", status_code=201)
def generate_questions(program_id: int, body: GenerateIn | None = None, user: User = Depends(MANAGERS),
                       db: Session = Depends(get_db)):
    """The LLM proposes questions with their reference answer from the official description of the formation.
    They are stored INACTIVE (source "ia"): a head reads them, corrects them (PATCH) and activates them ({"active": true})."""
    body = body or GenerateIn()
    prog = _can_manage(db, user, program_id)
    existing = [q.text for q in db.scalars(select(InterviewQuestion).where(
        or_(InterviewQuestion.program_id == prog.id, InterviewQuestion.program_id.is_(None)))).all()]
    try:
        proposals, rejected = question_gen.generate(prog, body.count, existing, body.difficulty, body.category)
    except question_gen.GenerationError as err:
        raise HTTPException(err.status, err.message) from err
    rows = [InterviewQuestion(program_id=prog.id, active=False, source="ia", created_by_id=user.id, **p) for p in proposals]
    db.add_all(rows)
    db.flush()
    log(db, user, "interview_questions_generated", f"{len(rows)} question(s) d'entretien proposée(s) par l'IA · {prog.name}",
        category="catalogue", institution=prog.institution.value, target=("program", prog.id), model=settings.llm_model)
    db.commit()
    return {"program": {"id": prog.id, "name": prog.name}, "model": settings.llm_model, "generated": len(rows),
            "rejected": rejected, "questions": [_q(r) for r in rows],
            "message": "Questions proposées par l'IA, encore inactives : relisez-les, corrigez-les si besoin, "
                       "puis activez celles à garder (PATCH /questions/{id} avec {\"active\": true})."}
