import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from datetime import datetime, timezone

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.config import settings
from app.db.session import get_db
from app.models.models import Document, PreRegistration, Program, Role, User
from app.services.audit import log
from app.schemas.schemas import ORM

router = APIRouter(prefix="/documents", tags=["documents"])

ALLOWED = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png"}
MAGIC = {"application/pdf": b"%PDF", "image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG"}
KINDS = {"Relevé de notes", "Pièce d’identité", "Attestation de réussite", "Autre document"}
STAFF = {Role.iit_head, Role.isb_head, Role.interviewer, Role.admin}


class DocumentOut(ORM):
    id: int
    kind: str
    filename: str
    content_type: str
    size: int
    status: str
    created_at: datetime | None = None


@router.get("", response_model=list[DocumentOut])
def mine(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return db.scalars(select(Document).where(Document.user_id == user.id).order_by(Document.id.desc())).all()


@router.post("", response_model=DocumentOut, status_code=201)
async def upload(kind: str = Form("Relevé de notes"), file: UploadFile = File(...), user: User = Depends(current_user), db: Session = Depends(get_db)):
    if kind not in KINDS:
        raise HTTPException(422, "Type de document inconnu")
    if file.content_type not in ALLOWED:
        raise HTTPException(415, "Format non accepté : PDF, JPG ou PNG uniquement")
    data = await file.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(413, "Fichier trop volumineux : 10 Mo maximum")
    if not data.startswith(MAGIC[file.content_type]):
        raise HTTPException(415, "Le contenu du fichier ne correspond pas à son format")
    folder = Path(settings.upload_dir) / str(user.id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex}{ALLOWED[file.content_type]}"  # never trust the client filename on disk
    path.write_bytes(data)
    doc = Document(user_id=user.id, kind=kind, filename=Path(file.filename or "document").name[:255], content_type=file.content_type, size=len(data), storage_path=str(path))
    db.add(doc)
    db.flush()
    pre = _latest_pre(db, user.id)
    if pre is not None:
        reqs = [dict(r) for r in (pre.requested_documents or [])]
        for r in reqs:  # the first open request of this kind is fulfilled by the upload
            if r.get("kind") == kind and not r.get("fulfilled_at"):
                r["fulfilled_at"] = datetime.now(timezone.utc).isoformat()
                break
        pre.requested_documents = reqs
    log(db, user, "document_uploaded", f"Document déposé · {kind} · {doc.filename}", pre_id=pre.id if pre else None, target=("document", doc.id))
    db.commit()
    db.refresh(doc)
    return doc


def _latest_pre(db: Session, user_id: int) -> PreRegistration | None:
    return db.scalars(select(PreRegistration).where(PreRegistration.user_id == user_id).order_by(PreRegistration.id.desc())).first()


class DocumentStatusIn(BaseModel):
    status: str = Field(pattern="^(a_verifier|conforme|refuse)$")
    note: str | None = Field(None, max_length=300)


TEAM_REVIEW = {Role.iit_head, Role.isb_head, Role.interviewer, Role.admin}
STATUS_LABEL = {"a_verifier": "à vérifier", "conforme": "conforme", "refuse": "refusé"}


@router.put("/{doc_id}/status", response_model=DocumentOut)
def set_status(doc_id: int, body: DocumentStatusIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The team checks a candidate document (academic heads only for their institution)."""
    if user.role not in TEAM_REVIEW:
        raise HTTPException(403, "Insufficient role")
    doc = db.get(Document, doc_id)
    pre = _latest_pre(db, doc.user_id) if doc else None
    prog = db.get(Program, pre.program_id) if pre else None
    scope = {Role.iit_head: "IIT", Role.isb_head: "ISB"}.get(user.role)
    if not doc or (scope and (not prog or prog.institution.value != scope)):
        raise HTTPException(404, "Document introuvable")
    doc.status = body.status
    log(db, user, "document_reviewed", f"Document {STATUS_LABEL[body.status]} · {doc.kind}" + (f" · {body.note}" if body.note else ""),
        institution=prog.institution.value if prog else None, pre_id=pre.id if pre else None, target=("document", doc.id))
    db.commit()
    db.refresh(doc)
    return doc


@router.get("/{doc_id}/file")
def download(doc_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    doc = db.get(Document, doc_id)
    scope = {Role.iit_head: "IIT", Role.isb_head: "ISB"}.get(user.role)
    if doc and scope and doc.user_id != user.id:  # academic heads: only documents of their institution's candidates
        pre = _latest_pre(db, doc.user_id)
        prog = db.get(Program, pre.program_id) if pre else None
        if not prog or prog.institution.value != scope:
            doc = None
    if not doc or (doc.user_id != user.id and user.role not in STAFF):
        raise HTTPException(404, "Document introuvable")
    if not Path(doc.storage_path).is_file():
        raise HTTPException(410, "Fichier indisponible")
    return FileResponse(doc.storage_path, media_type=doc.content_type, filename=doc.filename)
