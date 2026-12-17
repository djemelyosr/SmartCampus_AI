import enum
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import false as sa_false, true as sa_true, Boolean, JSON, DateTime, Enum, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.config import settings
from app.db.base import Base


class Role(str, enum.Enum):
    candidate = "candidate"
    iit_head = "iit_head"
    isb_head = "isb_head"
    interviewer = "interviewer"
    direction = "direction"
    admin = "admin"


class ApprovalStatus(str, enum.Enum):
    """Access request of an account. Candidates are approved at once; a team role must be granted by an administrator."""

    pending = "pending"  # waiting for an administrator: the account cannot sign in
    approved = "approved"
    rejected = "rejected"


class Institution(str, enum.Enum):
    IIT = "IIT"
    ISB = "ISB"


class Level(str, enum.Enum):
    licence = "licence"
    prepa = "prepa"
    ingenierie = "ingenierie"
    other = "other"


class PreRegStatus(str, enum.Enum):
    draft = "draft"
    submitted = "submitted"
    qcm_pending = "qcm_pending"
    interview_scheduled = "interview_scheduled"
    validated = "validated"
    enrolled = "enrolled"
    abandoned = "abandoned"


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class User(Base, TimestampMixin):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(255), default="")
    hashed_password: Mapped[str] = mapped_column(String(255))
    role: Mapped[Role] = mapped_column(Enum(Role), default=Role.candidate)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true())
    # Access request: an account that asked for a team role stays `candidate` (no privilege) and `pending` until an
    # administrator approves it. Accounts created by an administrator or by the seed are approved.
    requested_role: Mapped[Role | None] = mapped_column(Enum(Role, native_enum=False, length=20))
    approval_status: Mapped[ApprovalStatus] = mapped_column(
        Enum(ApprovalStatus, native_enum=False, length=16), default=ApprovalStatus.approved, server_default="approved", index=True
    )
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[str | None] = mapped_column(String(500))
    # Account state of an approved account: active | inactive (is_active False: switched off, reactivable) | blocked
    # (is_blocked True: refused with a recorded reason; is_active is False as well). See /admin/users/{id}/status.
    is_blocked: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    blocked_reason: Mapped[str | None] = mapped_column(String(500))
    blocked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    blocked_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    profile: Mapped["CandidateProfile | None"] = relationship(back_populates="user", uselist=False)


class CandidateProfile(Base, TimestampMixin):
    __tablename__ = "candidate_profiles"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    phone: Mapped[str | None] = mapped_column(String(32))
    school_level: Mapped[str | None] = mapped_column(String(64))
    favorite_subjects: Mapped[list] = mapped_column(JSON, default=list)
    interests: Mapped[list] = mapped_column(JSON, default=list)
    career_goal: Mapped[str | None] = mapped_column(Text)
    constraints: Mapped[dict] = mapped_column(JSON, default=dict)
    consent_given: Mapped[bool] = mapped_column(default=False)
    user: Mapped[User] = relationship(back_populates="profile")


class Program(Base):
    __tablename__ = "programs"
    id: Mapped[int] = mapped_column(primary_key=True)
    institution: Mapped[Institution] = mapped_column(Enum(Institution))
    level: Mapped[Level] = mapped_column(Enum(Level))
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    admission_requirements: Mapped[str] = mapped_column(Text, default="")
    duration_years: Mapped[int | None] = mapped_column(Integer)
    career_outcomes: Mapped[list] = mapped_column(JSON, default=list)
    active: Mapped[bool] = mapped_column(default=True)
    # Academic catalogue (app/models/catalog.py): removed together with the formation.
    specialties: Mapped[list["Specialty"]] = relationship(back_populates="program", cascade="all")
    curricula: Mapped[list["Curriculum"]] = relationship(back_populates="program", cascade="all")
    admission_conditions: Mapped[list["AdmissionCondition"]] = relationship(back_populates="program", cascade="all")
    fees: Mapped[list["Fee"]] = relationship(back_populates="program", cascade="all")
    payment_terms: Mapped[list["PaymentTerm"]] = relationship(back_populates="program", cascade="all")


class DocumentChunk(Base):
    """One passage of an official document (RagDocument) with its embedding: the unit stored in the vector database (SA-46).

    Passage format shared by the RAG chain: text (`content`), source, page and embedding. `source`, `institution` and
    `program_id` are copied from the document so a search can filter without a join; visibility (publication status,
    audience, validity) is always read from the document itself.
    """

    __tablename__ = "document_chunks"
    __table_args__ = (
        # Approximate nearest-neighbour index on the cosine distance (pgvector HNSW).
        Index(
            "ix_document_chunks_embedding_hnsw", "embedding",
            postgresql_using="hnsw", postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("rag_documents.id", ondelete="CASCADE"), index=True)
    chunk_index: Mapped[int] = mapped_column(Integer, default=0)  # order of the passage in its document
    page: Mapped[int | None] = mapped_column(Integer)  # page of the source document, when known
    source: Mapped[str] = mapped_column(String(512))
    institution: Mapped[Institution | None] = mapped_column(Enum(Institution))
    program_id: Mapped[int | None] = mapped_column(ForeignKey("programs.id", ondelete="SET NULL"))
    content: Mapped[str] = mapped_column(Text)
    embedding = mapped_column(Vector(settings.embedding_dim), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    document: Mapped["RagDocument"] = relationship(back_populates="chunks")


class Conversation(Base, TimestampMixin):
    __tablename__ = "conversations"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    language: Mapped[str | None] = mapped_column(String(16))  # fr | tn | arabizi
    state: Mapped[dict] = mapped_column(JSON, default=dict)  # agent memory / graph state
    messages: Mapped[list["Message"]] = relationship(back_populates="conversation", order_by="Message.id")


class Message(Base, TimestampMixin):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    role: Mapped[str] = mapped_column(String(16))  # user | assistant | tool
    content: Mapped[str] = mapped_column(Text)
    modality: Mapped[str] = mapped_column(String(8), default="text")  # text | audio
    audio_path: Mapped[str | None] = mapped_column(String(512))
    meta: Mapped[dict] = mapped_column(JSON, default=dict)  # sources, intent, language...
    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class SessionMemory(Base):
    """Temporary working memory of a conversation (redacted, bounded, expiring). See app/services/session_memory.py."""

    __tablename__ = "session_memories"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class AuditLog(Base):
    """Trace of every meaningful action (candidates, team, administrators, agent). Read in /admin/journal and in the file history."""

    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    actor_label: Mapped[str] = mapped_column(String(255), default="")
    action: Mapped[str] = mapped_column(String(64), index=True)
    category: Mapped[str] = mapped_column(String(32), default="dossier", index=True)  # dossier | rights | catalogue | agent | account
    summary: Mapped[str] = mapped_column(String(500))
    institution: Mapped[str | None] = mapped_column(String(8))
    pre_registration_id: Mapped[int | None] = mapped_column(ForeignKey("pre_registrations.id", ondelete="SET NULL"), index=True)
    target_type: Mapped[str | None] = mapped_column(String(32))
    target_id: Mapped[int | None] = mapped_column(Integer)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


class AgentToolCall(Base):
    """Every tool call of the agent for a signed-in user: what was asked, who chose it, what happened. Also used for the limits.
    Visitors are not recorded (nothing is stored for them). See app/services/agent_tools.py."""

    __tablename__ = "agent_tool_calls"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    tool: Mapped[str] = mapped_column(String(64), index=True)
    args: Mapped[dict] = mapped_column(JSON, default=dict)  # formation ids and topics; a free question is redacted and clipped
    decided_by: Mapped[str] = mapped_column(String(16))  # rule | llm | candidate (confirmation)
    status: Mapped[str] = mapped_column(String(16))  # ok | empty | refused | to_confirm | error
    reason: Mapped[str | None] = mapped_column(String(64))
    writes: Mapped[bool] = mapped_column(Boolean, default=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)


class AppSetting(Base):
    """Settings edited in the admin console (campaign, assistant). One JSON document per key."""

    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class UserSetting(Base):
    """Per-user preferences (notifications read, channels). One JSON document per user."""

    __tablename__ = "user_settings"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)


class GuestClaim(Base):
    """A visitor conversation attached to a candidate account (once only). See app/services/guest_claim.py."""

    __tablename__ = "guest_claims"
    sid: Mapped[str] = mapped_column(String(64), primary_key=True)  # random id of the visitor session
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PreRegistration(Base, TimestampMixin):
    __tablename__ = "pre_registrations"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    program_id: Mapped[int] = mapped_column(ForeignKey("programs.id"))
    status: Mapped[PreRegStatus] = mapped_column(Enum(PreRegStatus), default=PreRegStatus.draft)
    compatibility_score: Mapped[int | None] = mapped_column(Integer)
    summary: Mapped[str | None] = mapped_column(Text)
    # Interview (team, internal): preparation notes, report and proposed follow-up. Never an admission decision.
    interview_prep: Mapped[str | None] = mapped_column(Text)
    interview_report: Mapped[str | None] = mapped_column(Text)
    interview_outcome: Mapped[str | None] = mapped_column(String(32))  # favorable | other_orientation | document_requested
    interview_outcome_note: Mapped[str | None] = mapped_column(Text)
    interview_reported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    interview_reported_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    # Orientation reviewed by an academic head (human validation; still not an admission).
    decision: Mapped[str | None] = mapped_column(String(16))  # validated | adjusted
    decision_note: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    # Documents asked by the team: [{"kind", "note", "at", "by", "fulfilled_at"}]
    requested_documents: Mapped[list] = mapped_column(JSON, default=list)


class Qcm(Base, TimestampMixin):
    __tablename__ = "qcms"
    id: Mapped[int] = mapped_column(primary_key=True)
    pre_registration_id: Mapped[int] = mapped_column(ForeignKey("pre_registrations.id"), index=True)
    questions: Mapped[list] = mapped_column(JSON, default=list)
    answers: Mapped[list] = mapped_column(JSON, default=list)
    score: Mapped[int | None] = mapped_column(Integer)
    summary: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Appointment(Base, TimestampMixin):
    __tablename__ = "appointments"
    id: Mapped[int] = mapped_column(primary_key=True)
    pre_registration_id: Mapped[int] = mapped_column(ForeignKey("pre_registrations.id"), index=True)
    interviewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(32), default="proposed")  # proposed | confirmed | cancelled
    notes: Mapped[str | None] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(String(32), default="Visioconférence", server_default="Visioconférence")
    # A rescheduling proposal points to the appointment it replaces; that one stays valid until the candidate accepts.
    reschedule_of_id: Mapped[int | None] = mapped_column(ForeignKey("appointments.id"))


# SA-75: a slot can hold only one active appointment per interviewer (no interviewer = 0). The database itself refuses the
# second booking, even when two requests arrive at the same moment.
Index(
    "uq_appointments_active_slot",
    Appointment.scheduled_at,
    func.coalesce(Appointment.interviewer_id, 0),
    unique=True,
    postgresql_where=Appointment.status.in_(("proposed", "confirmed")),
    sqlite_where=Appointment.status.in_(("proposed", "confirmed")),
)


class AvailableSlot(Base, TimestampMixin):
    """SA-75: an interview slot opened or closed by the team.

    Without a row, the default weekly grid applies (Mon-Fri, see app.services.slots.SLOT_TIMES). A row overrides it:
    is_open=True adds a slot (or re-opens a grid slot), is_open=False closes one (bank holiday, absence...).
    """

    __tablename__ = "available_slots"
    id: Mapped[int] = mapped_column(primary_key=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), unique=True, index=True)
    is_open: Mapped[bool] = mapped_column(Boolean, default=True)
    set_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class Document(Base, TimestampMixin):
    """Candidate-uploaded file (transcript, ID...). Never used as RAG source."""

    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(64), default="Relevé de notes")
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(Integer)
    storage_path: Mapped[str] = mapped_column(String(512))
    status: Mapped[str] = mapped_column(String(32), default="a_verifier")  # a_verifier | conforme | refuse


class InterviewQuestion(Base, TimestampMixin):
    """Interview question bank (SA-78): used by the interactive interview (SA-79) and its evaluation (SA-80).

    program_id empty = common question asked for every formation. The reference answer is internal: never sent to a candidate.
    """

    __tablename__ = "interview_questions"
    id: Mapped[int] = mapped_column(primary_key=True)
    program_id: Mapped[int | None] = mapped_column(ForeignKey("programs.id"), index=True)
    category: Mapped[str] = mapped_column(String(32))  # motivation | connaissances | projet | communication | mise_en_situation
    text: Mapped[str] = mapped_column(Text)
    reference_answer: Mapped[str] = mapped_column(Text, default="")  # elements expected in a good answer
    difficulty: Mapped[str] = mapped_column(String(16), default="moyen")  # facile | moyen | difficile
    max_points: Mapped[int] = mapped_column(Integer, default=5)
    active: Mapped[bool] = mapped_column(default=True)
    source: Mapped[str] = mapped_column(String(8), default="equipe")  # equipe | ia (proposed by the LLM, inactive until a head validates it)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class EvaluationCriterion(Base, TimestampMixin):
    """Scoring criterion of the interview (SA-78). A formation uses its own criteria when it has some, the common ones
    (program_id empty) otherwise; inside each set the weights add up to 100 % at most."""

    __tablename__ = "evaluation_criteria"
    id: Mapped[int] = mapped_column(primary_key=True)
    program_id: Mapped[int | None] = mapped_column(ForeignKey("programs.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    weight: Mapped[int] = mapped_column(Integer)  # percentage of the final interview score
    levels: Mapped[list] = mapped_column(JSON, default=list)  # what each level means, from the lowest to the highest
    active: Mapped[bool] = mapped_column(default=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class AiInterview(Base, TimestampMixin):
    """Interactive interview led by the agent (SA-79): one per pre-registration, after the QCM and before the meeting.

    `pool` is a COPY of the bank (SA-78) taken when the interview starts, so a later change of the bank never alters an
    interview in progress; the agent picks one question of the pool at every turn and appends it to `questions`.
    `current` = index (in `questions`) of the question being asked; `followup` = the follow-up waiting for an answer
    (None when the main question is asked). No score here: the evaluation is SA-80.
    """

    __tablename__ = "ai_interviews"
    id: Mapped[int] = mapped_column(primary_key=True)
    pre_registration_id: Mapped[int] = mapped_column(ForeignKey("pre_registrations.id"), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    program_id: Mapped[int] = mapped_column(ForeignKey("programs.id"))
    status: Mapped[str] = mapped_column(String(16), default="in_progress")  # in_progress | completed
    questions: Mapped[list] = mapped_column(JSON, default=list)  # questions asked so far, in order (copies from the bank)
    pool: Mapped[list] = mapped_column(JSON, default=list)  # the bank copied at the start: the agent chooses from it at every turn
    planned: Mapped[int | None] = mapped_column(Integer)  # number of main questions of this interview
    current: Mapped[int] = mapped_column(Integer, default=0)
    followup: Mapped[str | None] = mapped_column(Text)
    followups_used: Mapped[int] = mapped_column(Integer, default=0)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AiInterviewAnswer(Base, TimestampMixin):
    """One answer of the candidate: to a question of the interview (kind "question") or to a follow-up (kind "relance")."""

    __tablename__ = "ai_interview_answers"
    id: Mapped[int] = mapped_column(primary_key=True)
    interview_id: Mapped[int] = mapped_column(ForeignKey("ai_interviews.id"), index=True)
    position: Mapped[int] = mapped_column(Integer)  # index of the question in AiInterview.questions
    kind: Mapped[str] = mapped_column(String(8), default="question")  # question | relance
    question_text: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)  # how the follow-up was decided (rule / llm / fallback)


class InterviewEvaluation(Base, TimestampMixin):
    """Evaluation of an AI interview (SA-80), for the team only: Gemma judges (LLM as a judge), the code checks and computes,
    the interviewer validates or corrects (human validation). Never shown to the candidate, never an admission decision.

    criteria: [{name, weight, levels, questions, llm_level, llm_label, quote, justification, refused, human_level, human_note}]
    answers : [{position, question, category, pertinence 0..1, coverage %, present, missing, judged}]
    report  : {strengths: [{text, proof}], to_check: [{text, proof}], source: llm | rule}
    metrics : quality of the judge (hallucination rate, faithfulness, agreement with the human, stability)
    history : one entry per run of the evaluation (levels and score), to measure the stability
    """

    __tablename__ = "interview_evaluations"
    id: Mapped[int] = mapped_column(primary_key=True)
    interview_id: Mapped[int] = mapped_column(ForeignKey("ai_interviews.id"), unique=True, index=True)
    pre_registration_id: Mapped[int] = mapped_column(ForeignKey("pre_registrations.id"), index=True)
    program_id: Mapped[int] = mapped_column(ForeignKey("programs.id"))
    status: Mapped[str] = mapped_column(String(16), default="running")  # running | done | pending (Gemma off) | failed
    error: Mapped[str | None] = mapped_column(String(300))
    criteria: Mapped[list] = mapped_column(JSON, default=list)
    answers: Mapped[list] = mapped_column(JSON, default=list)
    report: Mapped[dict] = mapped_column(JSON, default=dict)
    qcm: Mapped[dict | None] = mapped_column(JSON)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    history: Mapped[list] = mapped_column(JSON, default=list)
    score_llm: Mapped[int | None] = mapped_column(Integer)  # weighted /100 from Gemma's levels
    score_final: Mapped[int | None] = mapped_column(Integer)  # weighted /100 from the levels validated by the interviewer
    llm: Mapped[str | None] = mapped_column(String(120))
    evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    validated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
