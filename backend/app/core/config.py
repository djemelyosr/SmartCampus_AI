from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "SmartCampus AI"
    env: str = "dev"
    database_url: str = "postgresql+psycopg://smartcampus:0000@localhost:5432/smartcampus_v2"
    secret_key: str = "change-me"
    access_token_expire_minutes: int = 60
    cors_origins: str = "http://localhost:3000"
    embedding_dim: int = 768
    seed_team_password: str = ""  # dev only: creates one team account per role when set
    # Catalogue inserted at start-up: the official IIT/ISB formations (app/seed_official.py) are always seeded; the old
    # fictional demonstration formations (app/seed.py, app/seed_catalog.py) only when this is true, and hidden otherwise.
    seed_demo_catalog: bool = False
    # Vector database (SA-46): fictitious test documents (app/seed_rag.py) inserted at start-up, for development only.
    seed_rag_test_documents: bool = False
    upload_dir: str = "uploads"
    max_upload_bytes: int = 10 * 1024 * 1024
    # Session memory (temporary working memory of a conversation, see app/services/session_memory.py)
    session_ttl_minutes: int = 30  # idle expiry, extended at every message
    session_max_age_minutes: int = 240  # absolute lifetime, never extended
    session_max_turns: int = 6  # last N exchanges kept (user + assistant = 2 messages each)
    session_max_chars: int = 300  # characters kept per message
    session_max_bytes: int = 8192  # serialised size of one memory
    session_purge_interval_seconds: int = 300  # clean-up of expired memories
    # Optional LLM (existing Tunisian-Derja model, NOT fine-tuned here) behind any OpenAI-compatible endpoint (vLLM, Ollama...)
    # Chat without an account: nothing is stored, the state travels with the browser; these only bound abuse.
    guest_messages_per_minute: int = 20  # per IP address
    guest_max_state_bytes: int = 16384  # size of the state a visitor's browser may send back
    guest_claim_max_age_minutes: int = 240  # a visitor conversation can be attached to an account within this delay
    guest_claim_max_messages: int = 100  # exchanges (question + answer) that can be attached
    # Readable history of the conversations, one line per message (app/services/conv_log.py); empty = disabled.
    conversation_log_path: str = "logs/conversations.log"
    conversation_log_guests: bool = False  # visitors without an account are not recorded unless this is true
    llm_enabled: bool = False
    llm_base_url: str = "http://localhost:8000/v1"
    llm_model: str = "ESPRIT-Group/ESPRIT-Derja-Qwen3-8B-v2"
    llm_api_key: str = ""
    llm_timeout_seconds: float = 20.0
    llm_max_tokens: int = 400
    llm_temperature: float = 0.3
    llm_languages: str = "tn,arabizi"  # languages whose replies are rephrased by the LLM (French stays deterministic)
    # SA-78: interview questions proposed by the LLM (longer answer than a chat reply, a little more creative).
    llm_generation_max_tokens: int = 1500
    llm_generation_temperature: float = 0.5
    # SA-79: interview agent. After every answer the LLM chooses one tool (next question of the bank, follow-up or end)
    # within this delay; if it is off, slow or its choice is refused by the guardrails, a rule decides (interview goes on).
    interview_questions: int = 6
    interview_min_words: int = 8
    interview_max_followups: int = 2
    llm_followup_timeout_seconds: float = 45.0
    llm_agent_max_tokens: int = 350  # the agent answers with a short JSON: a reason and one tool
    # SA-80: evaluation of the interview (workflow, Gemma as the judge). Started in the background when the interview ends.
    evaluation_auto: bool = True
    llm_eval_max_tokens: int = 900
    llm_eval_temperature: float = 0.0  # same answers -> same evaluation (stability)
    evaluation_log_path: str = "logs/evaluations.log"  # readable history of the evaluations; empty = disabled
    # RAG (values chosen with evaluation/evaluer_rag.py, see docs/evaluation_rag.md)
    rag_chunk_words: int = 80  # maximum size of a passage
    rag_chunk_overlap: int = 0  # words repeated between two passages cut from the same long text
    rag_top_k: int = 3  # passages retrieved for a question
    rag_min_coverage: float = 0.6  # under this share of the question found in the passages, the agent says it does not know
    rag_topic_boost: float = 4.0  # bonus of the passages on the topic of the question (fees, admission...)
    rag_llm_answer: bool = False  # True: the LLM words the answer from the passages (checked); False: the passages are quoted
    # Agent: tool selection and limits (see app/services/agent_tools.py and docs/architecture_agentique.md)
    agent_llm_selection: bool = True  # the LLM chooses the tool when the rules do not recognise the request (needs LLM_ENABLED)
    agent_llm_timeout_seconds: float = 12.0  # after that, the rules decide
    agent_max_calls_per_turn: int = 4  # tool calls for one message
    agent_max_calls_per_minute: int = 20  # per account, all conversations
    agent_max_writes_per_hour: int = 3  # per account: operations that change data
    agent_confirm_ttl_minutes: int = 10  # a confirmation asked earlier than that is void
    # RAG over the uploaded official documents, vector database (SA-46, SA-49, SA-50, SA-54, SA-55)
    embedding_provider: str = "hashing"  # "hashing" (built-in, no model) or "openai" (any OpenAI-compatible /embeddings API)
    embedding_base_url: str = "http://localhost:11434/v1"  # e.g. Ollama
    embedding_model: str = "nomic-embed-text"  # must produce EMBEDDING_DIM values
    embedding_api_key: str = ""
    embedding_timeout_seconds: float = 30.0
    rag_doc_chunk_chars: int = 800  # target passage size when a document is split
    rag_doc_chunk_overlap: int = 120  # characters repeated between two passages of a long paragraph
    rag_doc_top_k: int = 4  # passages given to the LLM
    rag_doc_min_score: float = 0.15  # passages less similar than this are ignored (no answer rather than a wrong one)
    rag_doc_llm_answers: bool = True  # generate document answers with the LLM when LLM_ENABLED (otherwise extractive answer)

    @property
    def cors_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()
