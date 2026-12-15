from functools import lru_cache
from typing import Any, Literal

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LLMProvider = Literal["openai", "gemini", "gemini_platform", "anthropic"]
EmbeddingProviderName = Literal["openai", "gemini", "gemini_platform", "local"]

# Model mặc định khi MODEL_* để trống. Gemini (AI Studio): đều có bậc miễn phí; chưa dùng gemini-3.8-flash vì
# bậc miễn phí liên tục trả 503/504 khi đo thử (25/11/2026).
# Gemini Platform (Vertex AI Express Mode, vertexai=True + API key): mặc định gemini-2.5-flash / gemini-2.5-flash-lite.
DEFAULT_MODELS: dict[str, dict[str, str]] = {
    "openai": {"model_classify": "gpt-4o-mini", "model_generate": "gpt-4o", "model_judge": "gpt-4o-mini"},
    "gemini": {
        "model_classify": "gemini-3.5-flash-lite",
        "model_generate": "gemini-3.6-flash",
        "model_judge": "gemini-3.5-flash-lite",
    },
    "gemini_platform": {
        "model_classify": "gemini-2.5-flash",
        "model_generate": "gemini-2.5-flash",
        "model_judge": "gemini-3.5-flash",
    },
    "anthropic": {
        "model_classify": "claude-haiku-5-5",
        "model_generate": "claude-opus-5-5",
        "model_judge": "claude-sonnet-5-5",
    },
}
DEFAULT_EMBEDDING_MODELS = {
    "openai": "text-embedding-3-small",
    "gemini": "gemini-embedding-2",
    "gemini_platform": "gemini-embedding-1",
    "local": "local",
}
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_ANTHROPIC_BASE_URL = "https://api.anthropic.com"
DEFAULT_VERTEX_EXPRESS_BASE_URL = "https://aiplatform.googleapis.com/"
_PROVIDER_ALIASES = {
    "google": "gemini",
    "claude": "anthropic",
    "gemini-platform": "gemini_platform",
    "vertex": "gemini_platform",
    "vertexai": "gemini_platform",
    "vertex_ai": "gemini_platform",
    "vertex-ai": "gemini_platform",
    "vertex_express": "gemini_platform",
    "vertex-express": "gemini_platform",
    "express": "gemini_platform",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # App
    app_name: str = "AI20K Agent"
    app_env: Literal["development", "production", "test"] = "development"
    app_port: int = Field(default=8000, ge=1, le=65535)
    app_host: str = "0.0.0.0"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    cors_origins: str = "http://localhost:3000"

    # LLM — cascade router: mỗi task type một model (bài học cost-management:
    # không đốt model mạnh cho việc classify). Judge PHẢI khác model generator
    # để tránh self-preference bias (bài học team 002 — eval judge riêng).
    # LLM_PROVIDER chọn nhà cung cấp; chỉ cần điền khóa của nhà cung cấp đó.
    llm_provider: LLMProvider = "openai"
    openai_api_key: str = ""
    openai_base_url: str = ""  # endpoint tương thích OpenAI (LiteLLM, vLLM, OpenRouter…); trống = api.openai.com
    llm_base_url: str = ""  # tên cũ của openai_base_url, vẫn được hỗ trợ (CSA-34)
    gemini_api_key: str = Field(default="", validation_alias=AliasChoices("gemini_api_key", "google_api_key"))
    gemini_platform_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("gemini_platform_api_key", "vertex_api_key", "vertexai_api_key"),
    )
    anthropic_api_key: str = ""
    anthropic_base_url: str = ""
    # Trống = model mặc định của LLM_PROVIDER (DEFAULT_MODELS)
    model_classify: str = ""  # cheap: classify / route / quyết định tool
    model_generate: str = ""  # strong: sinh câu trả lời cuối
    model_judge: str = ""  # judge: khác model_generate

    # Rate Limiter & Cost/Token Budget Guard (CSA-34: mặc định 30 req/giờ/user)
    chat_rate_limit_per_hour: int = Field(default=30, ge=1, le=10000)
    chat_rate_limit_window_seconds: int = Field(default=3600, ge=1, le=86400)
    user_hourly_cost_budget_usd: float = Field(default=0.25, ge=0.0, le=100.0)
    user_hourly_token_budget: int = Field(default=100000, ge=100, le=10000000)

    # Agent loop — escape hatch chống loop vô hạn (bài học team 011:
    # luôn phải có một đường tới END dù LLM cứ đòi gọi tool mãi)
    agent_max_iterations: int = Field(default=8, ge=1, le=50)

    # Domain Microservices via Kong API Gateway (:8000)
    gateway_url: str = "http://localhost:8000"
    card_service_url: str = "http://localhost:8000"
    club_service_url: str = "http://localhost:8000"
    event_service_url: str = "http://localhost:8000"
    schedule_service_url: str = "http://localhost:8000"
    map_service_url: str = "http://localhost:8000"
    notify_service_url: str = "http://localhost:8000"
    identity_service_url: str = "http://localhost:8000"
    approval_service_url: str = "http://localhost:8000"
    campus_tool_timeout_seconds: float = Field(default=3.0, ge=0.5, le=30.0)

    # Database
    database_url: str = "sqlite:///./data/app.db"
    checkpoint_schema: str = "ai"

    # Vector Store & RAG
    chroma_persist_dir: str = "./data/chroma"
    rag_vector_backend: Literal["auto", "memory", "chroma", "pgvector"] = "auto"
    rag_collection_name: str = "vinuni_campus_docs"
    embedding_provider: Literal["auto", "openai", "gemini", "gemini_platform", "local"] = "auto"
    rag_embedding_model: str = ""  # trống = model mặc định của embedding provider
    # Khác 1536 của OpenAI để đổi provider mà quên nạp lại tài liệu sẽ báo lỗi rõ, không tìm sai âm thầm.
    gemini_embedding_dim: int = Field(default=768, ge=128, le=3072)
    rag_abstain_threshold: float = Field(default=0.35, ge=0.0, le=1.0)
    rag_use_llm: bool = True

    # Observability & Monitoring (OpenTelemetry, Prometheus, Sentry)
    otel_exporter_otlp_endpoint: str = ""
    otel_service_name: str = "campus-agent-backend"
    sentry_dsn: str = ""
    sentry_environment: str = "development"
    sentry_traces_sample_rate: float = Field(default=0.1, ge=0.0, le=1.0)
    metrics_enabled: bool = True

    @field_validator("llm_provider", mode="before")
    @classmethod
    def _normalize_provider(cls, value: Any) -> Any:
        name = str(value or "openai").strip().lower()
        return _PROVIDER_ALIASES.get(name, name)

    @field_validator("embedding_provider", mode="before")
    @classmethod
    def _normalize_embedding_provider(cls, value: Any) -> Any:
        name = str(value or "auto").strip().lower()
        return _PROVIDER_ALIASES.get(name, name)

    @model_validator(mode="after")
    def _fill_default_models(self) -> "Settings":
        for name, default in DEFAULT_MODELS[self.llm_provider].items():
            if not getattr(self, name).strip():
                setattr(self, name, default)
        return self

    @property
    def effective_openai_base_url(self) -> str:
        """Luôn là URL tường minh: biến môi trường OPENAI_BASE_URL rỗng sẽ làm SDK dùng URL rỗng."""
        return self.openai_base_url.strip() or self.llm_base_url.strip() or DEFAULT_OPENAI_BASE_URL

    @property
    def effective_anthropic_base_url(self) -> str:
        return self.anthropic_base_url.strip() or DEFAULT_ANTHROPIC_BASE_URL

    def provider_api_key(self, provider: str | None = None) -> str:
        """Khóa API của provider (mặc định: LLM_PROVIDER đang chọn)."""
        return {
            "openai": self.openai_api_key,
            "gemini": self.gemini_api_key,
            "gemini_platform": self.gemini_platform_api_key,
            "anthropic": self.anthropic_api_key,
        }.get(provider or self.llm_provider, "")


@lru_cache
def get_settings() -> Settings:
    return Settings()
