"""Application settings loaded from environment via pydantic-settings."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All application configuration, loaded from environment variables / .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # ===== App =====
    APP_NAME: str = "LegalEase AI"
    APP_ENV: str = "development"
    APP_DEBUG: bool = True
    APP_HOST: str = "0.0.0.0"
    APP_PORT: int = 8000
    API_V1_PREFIX: str = "/api/v1"

    # ===== Security =====
    SECRET_KEY: str = Field(default="change-me", min_length=8)
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    BCRYPT_ROUNDS: int = 12

    # ===== CORS =====
    CORS_ORIGINS: str = "http://localhost:5173"

    @property
    def is_development(self) -> bool:
        """True when APP_ENV is development/dev/local."""
        return self.APP_ENV.lower() in {"development", "dev", "local"}

    @property
    def cors_origins_list(self) -> list[str]:
        """CORS_ORIGINS split into a list of trimmed, non-empty origins."""
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    # ===== Database =====
    DATABASE_URL: str = "postgresql+psycopg2://legalease:legalease_dev_pw@localhost:5432/legalease"
    DATABASE_ECHO: bool = False
    # Connection pool (Postgres only; SQLite doesn't use a pool). When every
    # connection is checked out, a request waits up to DB_POOL_TIMEOUT seconds
    # for one to free up, then gets a clear 503 instead of a raw 500.
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_POOL_TIMEOUT: int = 30


    # ===== Groq (primary) =====
    # The prompts and the rewrite's reasoning_effort setting are tuned for
    # gpt-oss; it is also what backend/.env runs.
    GROQ_API_KEY: str = ""
    GROQ_MODEL: str = "openai/gpt-oss-120b"

    # ===== OpenAI =====
    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "gpt-4o-mini"
    OPENAI_EMBEDDINGS_MODEL: str = "text-embedding-3-small"

    # ===== Gemini =====
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-2.0-flash"
    # ===== Sentence Transformers =====
    EMBEDDING_MODEL_NAME: str = "paraphrase-multilingual-MiniLM-L12-v2"
    EMBEDDING_DIMENSION: int = 384
    # Search under load (app.ai.embeddings.embed_query): at most this many
    # query embeddings run at once; a repeated question within this many
    # seconds reuses its cached vector instead of re-embedding; a request
    # that can't get a slot within the queue timeout gets a 429.
    SEARCH_MAX_CONCURRENT: int = 4
    SEARCH_CACHE_TTL_SECONDS: int = 60
    SEARCH_QUEUE_TIMEOUT: float = 1.0

    # ===== FAISS =====
    FAISS_INDEX_PATH: str = "./storage/faiss/legal_corpus.faiss"
    FAISS_METADATA_PATH: str = "./storage/faiss/legal_corpus_meta.json"

    # ===== Legal NER (Document Analysis) =====
    # Fine-tuned DistilBERT from ai-services/ner_training/ (weights gitignored;
    # see docs/evaluation/ner_training_results.md). Missing folder -> NER is skipped and
    # /documents/{id}/analyze still returns the LLM summary.
    NER_MODEL_PATH: str = "./storage/models/legal_ner"
    NER_ENABLED: bool = True

    # ===== Tesseract =====
    TESSERACT_CMD: str = ""
    TESSERACT_LANG: str = "eng+urd"

    # ===== Storage =====
    UPLOAD_DIR: str = "./uploads"
    # Fernet key(s) for uploaded files at rest (app/core/file_crypto.py). Comma-separated:
    # the first encrypts, all decrypt. Empty: new uploads are stored unencrypted.
    FILE_ENCRYPTION_KEY: str = ""
    MAX_UPLOAD_SIZE_MB: int = 50
    DOC_MAX_SIZE_MB: int = 20

    # ===== Email =====
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = "noreply@legalease.ai"
    SMTP_TLS: bool = True

    # ===== Notifications (Phase 4B) =====
    # Notifications are always stored in-app; email goes out only when SMTP is configured, else it is logged.
    NOTIFICATION_EMAIL: bool = True
    HEARING_REMINDER_DAYS: int = 2            # remind when the next hearing is this many days away or fewer
    NOTIFICATION_JOB_ENABLED: bool = True     # the daily hearing-reminder job inside the API process
    NOTIFICATION_JOB_HOUR_UTC: int = 3        # 03:00 UTC = 08:00 in Pakistan

    # ===== RAG =====
    RAG_TOP_K: int = 5
    # Tuned down from 0.7 based on a 78-question real-world eval: at 0.7,
    # only ~1-25% of genuine questions passed (see
    # data/processed/qa_eval/retrieval_eval_results.json); 0.65 lets most
    # real questions through while still refusing the weakest matches.
    RAG_SIMILARITY_THRESHOLD: float = 0.65
    RAG_CHUNK_SIZE: int = 800
    RAG_CHUNK_OVERLAP: int = 100

    # ===== Chat quality steps (Oct 2026) =====
    # Each step is shipped only if the offline evaluation shows it helps;
    # otherwise it stays built but off. Results:
    # docs/evaluation/chat_quality_steps_2026-10.md
    # Query rewrite at temperature 0, no statute names added.
    REWRITE_V2: bool = False
    # Answer prompt: every claim tied to a numbered passage, no analogy,
    # no consequences from memory, say what the passages don't cover.
    STRICT_GROUNDING: bool = False
    # Note on answers whose best passage scores in [threshold, upper).
    LOW_CONFIDENCE_NOTE: bool = True  # on since 2026-10-06 (approved after the 78-question check)
    LOW_CONFIDENCE_UPPER: float = 0.70
    # Family-law side index (core family statutes re-embedded in windows).
    FAMILY_INDEX: bool = False
    FAMILY_THRESHOLD: float = 0.65
    # Knowledge base v2: section-aware index searched before the v1 index
    # (app/kb/index_v2.py). Off: search is exactly the v1 search. On by
    # default since 2026-12: the v2 index is the built, current one; the
    # v1 index (./storage/faiss/legal_corpus.faiss) is not shipped.
    KB_V2: bool = True
    # Similarity threshold used only when KB_V2 is on (RAG_SIMILARITY_THRESHOLD otherwise).
    KB_V2_THRESHOLD: float = 0.65
    # KB_V2 scope gate: a question with clear legal terms (and no foreign country)
    # that reaches no passage at the threshold may use passages down to this score
    # (shown with the weak-match note). Off-topic questions top out at 0.597.
    KB_V2_SCOPE_RESCUE_FLOOR: float = 0.60
    KB_DIR: str = "./storage/kb"            # records/, raw/, category_map.json (read-only at runtime)
    KB_V2_INDEX_PATH: str = "./storage/kb/faiss_v2.faiss"
    KB_V2_METADATA_PATH: str = "./storage/kb/faiss_v2_meta.json"
    # kb-v2 C7: every sectioned law (the 35 core + records_all/). Used instead
    # of faiss_v2 once both files exist (the builder writes them only when
    # every chunk has a vector); until then faiss_v2 is used, unchanged.
    KB_V2_ALL_INDEX_PATH: str = "./storage/kb/faiss_v2_all.faiss"
    KB_V2_ALL_METADATA_PATH: str = "./storage/kb/faiss_v2_all_meta.json"
    # Judgments (kb-v2 C1): where scripts/kb/build_index_judgments.py writes the index.
    KB_JUDGMENTS_INDEX_PATH: str = "./storage/kb/faiss_judgments.faiss"
    KB_JUDGMENTS_METADATA_PATH: str = "./storage/kb/faiss_judgments_meta.json"
    # Judgments in Research, Chat and the Knowledge Base (kb-v2 C2). Off: the
    # app behaves exactly as before (no judgment endpoints, nothing retrieved).
    JUDGMENTS_V2: bool = False
    # The index the app SEARCHES (separate from the builder's path, so a dev
    # copy can be used while a build writes faiss_judgments.*). Metadata path
    # empty = "<index stem>_meta.json" next to it.
    JUDGMENTS_INDEX_PATH: str = "./storage/kb/faiss_judgments.faiss"
    JUDGMENTS_METADATA_PATH: str = ""
    JUDGMENTS_MIN_SCORE: float = 0.50     # search: best paragraph per judgment at or above this
    JUDGMENTS_TOP_K: int = 5              # judgments per Research search
    JUDGMENTS_CHAT_K: int = 3             # judgment paragraphs given to the chat model
    JUDGMENTS_SHOW_MIN: float = 0.55      # weaker matches are not shown in Chat (nor sent to the model)
    JUDGMENTS_CHAT_MIN: float = 0.58      # kb-v2 C8: Chat's own floor for case paragraphs (Research keeps MIN_SCORE)
    # Scraped laws and judgments (kb-v2 C3), staged as files under
    # KB_DIR/scraped/ by scripts/scraping/scrape_laws.py --stage-files. Off: nothing
    # scraped is searched or listed, and Research's "Sources checked" line
    # reads the database as before.
    SCRAPED_V2: bool = False
    # Document Analysis reasoning layer (kb-v2 C4, app/ai/reasoning.py): one
    # extra JSON model call after the summary and NER, checked without a
    # second call. Off: the analysis response and what is saved are unchanged.
    # Query hints (kb-v2 C5, app/kb/query_hints.py): search terms appended to
    # a question that names a family-law topic, before embedding. Only with
    # KB_V2 on; never shown to the model.
    QUERY_HINTS: bool = True
    # Hybrid retrieval (kb-v2 C8, app/kb/lexical.py): BM25 over section headings and
    # text fused with the vector ranking (reciprocal rank fusion). KB_V2 only.
    HYBRID_SEARCH: bool = True
    HINT_EXACT_SECTIONS: bool = True    # kb-v2 C8: a matching hint's exact sections join the ranking
    # kb-v2 C8: once the scope gate has passed (a passage at the threshold), the
    # hybrid ranking's other SECTIONS down to this score go to the model too, in
    # rank order, within RAG_TOP_K. The gate itself is unchanged.
    CHAT_SUPPORT_MIN: float = 0.55
    # kb-v2 C17: when scraped laws are merged in, sections of the 35 core laws sort as if this
    # much higher (their relevance score itself, and so the gate, is unchanged). 0 = off.
    CORE_PRIORITY: float = 0.03
    # kb-v2 C19: the core (hybrid) search's first N results keep places 1..N when scraped laws are
    # merged in; the rest are merged by score. 0 = off (everything merged by score).
    CORE_KEEP_TOP: int = 2
    HYBRID_MIN_COSINE: float = 0.40     # a section found only by words must still be this close in meaning
    # Section expansion (kb-v2 C8): Chat sends a retrieved section's full text
    # from the records (not a 120-token chunk), capped, top sections only.
    SECTION_EXPANSION: bool = True
    SECTION_MAX_TOKENS: int = 700
    SECTION_MAX_COUNT: int = 4
    # kb-v2 C13: when the top passage is a section that passed the gate, the sections just
    # before and after it in the same Act join as supporting passages (same caps as above).
    SECTION_NEIGHBOURS: bool = True
    QUERY_HINTS_PATH: str = "./storage/kb/query_hints.json"
    REASONING_V2: bool = False
    REASONING_INPUT_TOKENS: int = 5000     # document text per call (kb-v2 C10: the document is split into parts)
    REASONING_MAX_TOKENS: int = 1500       # reply cap per call
    REASONING_MAX_CALLS: int = 5           # parts per document: ~12,000+ words fully covered
    REASONING_TPM: int = 7500              # tokens a minute the calls stay under (Groq: 8,000, prompt + reply cap)
    REASONING_MAX_WAIT: float = 45.0       # seconds of 429 back-off before giving up
    REASONING_RELATED_MIN: float = 0.55    # related past judgments (JUDGMENTS_V2) at or above this score
    KB_SCRAPED_INDEX_PATH: str = "./storage/kb/faiss_scraped.faiss"
    KB_SCRAPED_METADATA_PATH: str = "./storage/kb/faiss_scraped_meta.json"
    KB_SCRAPED_JUDGMENTS_INDEX_PATH: str = "./storage/kb/faiss_scraped_judgments.faiss"
    KB_SCRAPED_JUDGMENTS_METADATA_PATH: str = "./storage/kb/faiss_scraped_judgments_meta.json"


    # ===== Rate limits (app/core/rate_limit.py): "requests/seconds" =====
    # Per signed-in user, or per IP when not signed in. Over the limit: 429 + Retry-After.
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_LOGIN: str = "10/60"     # login, sign-up, OTP and password-reset routes (by IP)
    RATE_LIMIT_AI: str = "20/60"        # every route that calls the language model
    RATE_LIMIT_UPLOAD: str = "10/60"    # document uploads

    # ===== Practice Simulator (app/simulator) =====
    # Its own SQLite file: simulator tables only, whatever DATABASE_URL points at.
    SIMULATOR_DATABASE_URL: str = "sqlite:///./storage/simulator/simulator.db"
    # Messages (not exchanges) of history sent with each turn. Short on purpose:
    # Groq's free tier allows 8,000 tokens a minute for every AI feature.
    SIMULATOR_HISTORY_MESSAGES: int = 8
    SIMULATOR_TURN_MAX_TOKENS: int = 450        # reply cap per AI turn (reasoning tokens count)
    SIMULATOR_FEEDBACK_MAX_TOKENS: int = 1300   # reply cap for the one feedback call
    SIMULATOR_MAX_USER_TURNS: int = 30          # safety cap per session
    SIMULATOR_MAX_INPUT_CHARS: int = 1500       # one spoken or typed answer
    SIMULATOR_TTS_CACHE_DIR: str = "./storage/simulator/tts_cache"   # spoken lines, cached by text and voice
    SIMULATOR_TTS_TIMEOUT: float = 12.0         # seconds to wait for the voice service, per try


@lru_cache
def get_settings() -> Settings:
    """Cached Settings instance, built once per process."""
    return Settings()


settings = get_settings()
