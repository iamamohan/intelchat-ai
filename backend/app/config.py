import os
import contextvars
from typing import List
from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve backend root directory (parent of the app directory)
BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_FILE_PATH = os.path.join(BACKEND_DIR, ".env")


class Settings(BaseSettings):
    APP_NAME: str = "AI Knowledge Assistant"
    APP_VERSION: str = "1.0.0"
    UPLOAD_FOLDER: str = "uploads"
    MAX_UPLOAD_SIZE: int = 20971520  # 20MB in bytes
    CHUNK_SIZE: int = 500
    CHUNK_OVERLAP: int = 100

    # ChromaDB configuration
    CHROMA_DB_PATH: str = "chroma_db"
    CHROMA_COLLECTION: str = "documents"
    EMBEDDING_MODEL: str = "sentence-transformers/all-MiniLM-L6-v2"
    EMBEDDING_BATCH_SIZE: int = 32
    TOP_K_RESULTS: int = 5
    MIN_SIMILARITY_SCORE: float = 0.40
    CANDIDATE_MULTIPLIER: int = 2

    # Groq Cloud LLM configuration
    LLM_PROVIDER: str = "groq"
    GROQ_API_KEY: str | None = None
    GROQ_MODEL: str = "qwen/qwen3.8-27b"
    ALLOWED_ORIGINS: str = "http://localhost:3000"

    # LLM Generation & Rate Limit parameters
    LLM_TEMPERATURE: float = 0.2
    LLM_MAX_TOKENS: int = 1024
    LLM_INPUT_TOKEN_BUDGET: int = 4096
    LLM_TIMEOUT: int = 60
    LLM_MAX_RETRIES: int = 2
    TOP_P: float = 0.95

    # Application & Provider Rate Limiting
    RATE_LIMIT_REQUESTS_PER_MINUTE: int = 20
    PROVIDER_RPM_LIMIT: int = 10
    PROVIDER_TPM_LIMIT: int = 8000

    # Retrieval & Compression parameters
    MAX_CONTEXT_CHARACTERS: int = 1500
    MAX_CONTEXT_CHUNKS: int = 2
    ENABLE_CONTEXT_COMPRESSION: bool = True
    ENABLE_DIVERSITY_FILTER: bool = True
    DEFAULT_TOP_K: int = 5
    ENABLE_RETRIEVAL_CACHE: bool = True
    CACHE_SIZE: int = 100
    CACHE_TTL_SECONDS: int = 300

    # Document Management configurations
    MAX_DOCUMENTS: int = 100
    MAX_TOTAL_STORAGE_MB: float = 500.0
    ENABLE_DOCUMENT_FILTER: bool = True
    ENABLE_DUPLICATE_DETECTION: bool = True
    DOCUMENT_REGISTRY_PATH: str = "document_registry.db"

    # Conversational Memory & Multi-Turn RAG parameters
    MAX_HISTORY_MESSAGES: int = 8
    MAX_HISTORY_TOKENS: int = 1200
    ENABLE_CONVERSATION_SUMMARIZATION: bool = True
    SUMMARY_TRIGGER_MESSAGES: int = 10
    AUTO_TITLE_GENERATION: bool = True
    ENABLE_QUERY_REWRITE: bool = True
    RESERVED_OUTPUT_TOKENS: int = 1024
    TOTAL_MODEL_CONTEXT_LIMIT: int = 4096
    SAFETY_BUFFER_TOKENS: int = 256

    # Adaptive TOP_K mapping based on question types
    ADAPTIVE_TOP_K: dict = {
        "Definition": 2,
        "Explanation": 2,
        "Advantages": 2,
        "Disadvantages": 2,
        "Features": 2,
        "Components": 2,
        "Architecture": 3,
        "Comparison": 3,
        "Working Process": 3,
        "Procedure": 3,
        "Summary": 3,
        "UNKNOWN": 2,
    }

    @property
    def cors_origins(self) -> List[str]:
        """Parses allowed origins into a list of strings."""
        return [origin.strip() for origin in self.ALLOWED_ORIGINS.split(",") if origin.strip()]

    @property
    def upload_folder_path(self) -> str:
        """Resolves UPLOAD_FOLDER to an absolute path relative to the backend root."""
        if os.path.isabs(self.UPLOAD_FOLDER):
            return self.UPLOAD_FOLDER
        return os.path.abspath(os.path.join(BACKEND_DIR, self.UPLOAD_FOLDER))

    @property
    def has_groq_api_key(self) -> bool:
        """Returns True if a non-empty GROQ_API_KEY is configured."""
        return bool(self.GROQ_API_KEY and self.GROQ_API_KEY.strip())

    model_config = SettingsConfigDict(
        env_file=ENV_FILE_PATH,
        env_file_encoding="utf-8",
        extra="ignore",
    )


# Pre-instantiated settings object for easy import
settings = Settings()

document_filter_context = contextvars.ContextVar("document_filter_context", default=None)
