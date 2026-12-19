from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parents[1]
ENV_FILE = Path(os.getenv("ZHIHUI_ENV_FILE", str(BASE_DIR / ".env")))
load_dotenv(ENV_FILE)


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_path(name: str, default: Path) -> Path:
    value = os.getenv(name, "").strip()
    if not value:
        return default
    path = Path(value)
    return path if path.is_absolute() else (BASE_DIR / path).resolve()


def _space_public_url() -> str:
    host = os.getenv("SPACE_HOST", "").strip().rstrip("/")
    if not host:
        return ""
    return host if "://" in host else f"https://{host}"


def _env_csv(name: str) -> tuple[str, ...]:
    return tuple(
        value.strip().rstrip("/")
        for value in os.getenv(name, "").split(",")
        if value.strip()
    )


@dataclass(frozen=True)
class Settings:
    app_name: str
    app_env: str
    host: str
    port: int
    data_dir: Path
    db_path: Path
    database_url: str
    s3_bucket: str
    s3_endpoint_url: str
    s3_region: str
    s3_access_key_id: str
    s3_secret_access_key: str
    upload_dir: Path
    cookie_secure: bool
    cookie_samesite: str
    cors_allow_origins: tuple[str, ...]
    session_ttl_hours: int
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_timeout_seconds: int
    ocr_backend: str
    ocr_language: str
    ocr_timeout_seconds: int
    ocr_max_pages: int
    seven_zip_path: str
    embedding_base_url: str
    embedding_api_key: str
    embedding_model: str
    embedding_timeout_seconds: int
    collab_enabled: bool
    collab_port: int
    collab_ws_url: str
    collab_transport: str
    collab_secret: str
    app_public_url: str
    require_email_verification: bool
    smtp_host: str
    smtp_port: int
    smtp_username: str
    smtp_password: str
    smtp_from: str
    smtp_use_tls: bool
    sms_webhook_url: str
    sms_api_key: str
    phone_code_ttl_seconds: int
    trusted_proxy_headers: bool
    max_upload_bytes: int
    model_encryption_key: str
    chunk_strategy: str = "recursive_v3"
    chunk_size: int = 700
    chunk_overlap: int = 100
    query_rewrite_enabled: bool = True
    query_expansion_count: int = 2
    query_history_messages: int = 6
    query_original_weight: float = 2.0
    query_rewrite_weight: float = 1.5
    query_expansion_weight: float = 1.0
    query_domain_expansion_enabled: bool = True
    query_prf_enabled: bool = False
    query_prf_seed_count: int = 3
    query_prf_max_terms: int = 6
    query_prf_weight: float = 0.75
    query_coverage_fusion_enabled: bool = True
    embedding_backend: str = "local"
    embedding_local_model: str = "BAAI/bge-small-zh-v1.5"
    embedding_local_device: str = "cpu"
    embedding_query_prefix: str = "为这个句子生成表示以用于检索相关文章："
    retrieval_lexical_weight: float = 1.0
    retrieval_vector_weight: float = 1.5
    retrieval_rrf_k: int = 60
    retrieval_multi_query_candidates: int = 40
    retrieval_rerank_backend: str = "none"
    retrieval_rerank_model: str = "BAAI/bge-reranker-base"
    retrieval_rerank_candidates: int = 20
    context_expand_parent: bool = True
    context_max_chars: int = 32_000
    context_item_max_chars: int = 3_000
    generation_history_messages: int = 4
    generation_history_max_chars: int = 4_000
    # V1.2 安全与成本：问答限流（0 表示关闭）、注入检测、PII 脱敏开关
    qa_rate_limit_per_minute: int = 30
    qa_rate_limit_window_seconds: int = 60
    injection_guard_enabled: bool = True
    pii_redaction_enabled: bool = True
    # V1.3 平台模型：开启后服务端 LLM_API_KEY 作为默认模型，用户免配置即可用
    platform_llm_enabled: bool = False
    platform_llm_label: str = "平台模型 · DeepSeek"

    @classmethod
    def from_env(cls) -> "Settings":
        data_dir = _env_path("DATA_DIR", BASE_DIR / "data")
        use_local_data = _env_bool("USE_LOCAL_DATA", False)
        return cls(
            app_name=os.getenv("APP_NAME", "知汇 KnowledgeHub"),
            app_env=os.getenv("APP_ENV", "development"),
            host=os.getenv("HOST", "127.0.0.1"),
            port=int(os.getenv("PORT", "8000")),
            data_dir=data_dir,
            db_path=data_dir / "zhihui.db",
            database_url=(
                "" if use_local_data else os.getenv("DATABASE_URL", "").strip()
            ),
            s3_bucket=(
                "" if use_local_data else os.getenv("S3_BUCKET", "").strip()
            ),
            s3_endpoint_url=(
                "" if use_local_data else os.getenv("S3_ENDPOINT_URL", "").strip()
            ),
            s3_region=(
                "auto"
                if use_local_data
                else os.getenv("S3_REGION", "auto").strip()
            ),
            s3_access_key_id=(
                "" if use_local_data else os.getenv("S3_ACCESS_KEY_ID", "").strip()
            ),
            s3_secret_access_key=(
                ""
                if use_local_data
                else os.getenv("S3_SECRET_ACCESS_KEY", "").strip()
            ),
            upload_dir=data_dir / "uploads",
            cookie_secure=_env_bool("COOKIE_SECURE", False),
            cookie_samesite=os.getenv("COOKIE_SAMESITE", "lax").strip().lower(),
            cors_allow_origins=_env_csv("CORS_ALLOW_ORIGINS"),
            session_ttl_hours=int(os.getenv("SESSION_TTL_HOURS", "168")),
            llm_base_url=os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
            llm_api_key=os.getenv("LLM_API_KEY", "").strip(),
            llm_model=os.getenv("LLM_MODEL", "").strip(),
            llm_timeout_seconds=int(os.getenv("LLM_TIMEOUT_SECONDS", "60")),
            ocr_backend=os.getenv("OCR_BACKEND", "auto").strip().lower(),
            ocr_language=os.getenv("OCR_LANGUAGE", "").strip(),
            ocr_timeout_seconds=int(os.getenv("OCR_TIMEOUT_SECONDS", "120")),
            ocr_max_pages=int(os.getenv("OCR_MAX_PAGES", "300")),
            seven_zip_path=os.getenv("SEVEN_ZIP_PATH", "").strip(),
            embedding_base_url=os.getenv("EMBEDDING_BASE_URL", "").strip().rstrip("/"),
            embedding_api_key=os.getenv("EMBEDDING_API_KEY", "").strip(),
            embedding_model=os.getenv("EMBEDDING_MODEL", "").strip(),
            embedding_timeout_seconds=int(os.getenv("EMBEDDING_TIMEOUT_SECONDS", "60")),
            embedding_backend=os.getenv("EMBEDDING_BACKEND", "local").strip().lower(),
            embedding_local_model=os.getenv(
                "EMBEDDING_LOCAL_MODEL",
                "BAAI/bge-small-zh-v1.5",
            ).strip(),
            embedding_local_device=os.getenv(
                "EMBEDDING_LOCAL_DEVICE",
                "cpu",
            ).strip(),
            embedding_query_prefix=os.getenv(
                "EMBEDDING_QUERY_PREFIX",
                "为这个句子生成表示以用于检索相关文章：",
            ).strip(),
            retrieval_lexical_weight=float(
                os.getenv("RETRIEVAL_LEXICAL_WEIGHT", "1.0")
            ),
            retrieval_vector_weight=float(
                os.getenv("RETRIEVAL_VECTOR_WEIGHT", "1.5")
            ),
            retrieval_rrf_k=int(os.getenv("RETRIEVAL_RRF_K", "60")),
            retrieval_multi_query_candidates=int(
                os.getenv("RETRIEVAL_MULTI_QUERY_CANDIDATES", "40")
            ),
            retrieval_rerank_backend=os.getenv(
                "RETRIEVAL_RERANK_BACKEND",
                "none",
            ).strip().lower(),
            retrieval_rerank_model=os.getenv(
                "RETRIEVAL_RERANK_MODEL",
                "BAAI/bge-reranker-base",
            ).strip(),
            retrieval_rerank_candidates=int(
                os.getenv("RETRIEVAL_RERANK_CANDIDATES", "20")
            ),
            context_expand_parent=_env_bool("CONTEXT_EXPAND_PARENT", True),
            context_max_chars=int(os.getenv("CONTEXT_MAX_CHARS", "32000")),
            context_item_max_chars=int(
                os.getenv("CONTEXT_ITEM_MAX_CHARS", "3000")
            ),
            generation_history_messages=int(
                os.getenv("GENERATION_HISTORY_MESSAGES", "4")
            ),
            generation_history_max_chars=int(
                os.getenv("GENERATION_HISTORY_MAX_CHARS", "4000")
            ),
            collab_enabled=_env_bool("COLLAB_ENABLED", True),
            collab_port=int(os.getenv("COLLAB_PORT", "8090")),
            collab_ws_url=os.getenv("COLLAB_WS_URL", "").strip(),
            collab_transport=os.getenv("COLLAB_TRANSPORT", "websocket").strip().lower(),
            collab_secret=os.getenv("COLLAB_SECRET", "").strip()
            or secrets.token_urlsafe(32),
            app_public_url=(
                os.getenv("APP_PUBLIC_URL", "").strip()
                or os.getenv("RENDER_EXTERNAL_URL", "").strip()
                or _space_public_url()
                or "http://127.0.0.1:8000"
            ).rstrip("/"),
            require_email_verification=_env_bool(
                "REQUIRE_EMAIL_VERIFICATION", False
            ),
            smtp_host=os.getenv("SMTP_HOST", "").strip(),
            smtp_port=int(os.getenv("SMTP_PORT", "587")),
            smtp_username=os.getenv("SMTP_USERNAME", "").strip(),
            smtp_password=os.getenv("SMTP_PASSWORD", ""),
            smtp_from=os.getenv("SMTP_FROM", "").strip(),
            smtp_use_tls=_env_bool("SMTP_USE_TLS", True),
            sms_webhook_url=os.getenv("SMS_WEBHOOK_URL", "").strip(),
            sms_api_key=os.getenv("SMS_API_KEY", "").strip(),
            phone_code_ttl_seconds=int(os.getenv("PHONE_CODE_TTL_SECONDS", "300")),
            trusted_proxy_headers=_env_bool("TRUSTED_PROXY_HEADERS", False),
            max_upload_bytes=int(
                float(os.getenv("MAX_UPLOAD_MB", "100")) * 1024 * 1024
            ),
            model_encryption_key=os.getenv("MODEL_ENCRYPTION_KEY", "").strip(),
            chunk_strategy=os.getenv("CHUNK_STRATEGY", "recursive_v3").strip(),
            chunk_size=int(os.getenv("CHUNK_SIZE", "700")),
            chunk_overlap=int(os.getenv("CHUNK_OVERLAP", "100")),
            query_rewrite_enabled=_env_bool("QUERY_REWRITE_ENABLED", True),
            query_expansion_count=int(os.getenv("QUERY_EXPANSION_COUNT", "2")),
            query_history_messages=int(os.getenv("QUERY_HISTORY_MESSAGES", "6")),
            query_original_weight=float(
                os.getenv("QUERY_ORIGINAL_WEIGHT", "2.0")
            ),
            query_rewrite_weight=float(
                os.getenv("QUERY_REWRITE_WEIGHT", "1.5")
            ),
            query_expansion_weight=float(
                os.getenv("QUERY_EXPANSION_WEIGHT", "1.0")
            ),
            query_domain_expansion_enabled=_env_bool(
                "QUERY_DOMAIN_EXPANSION_ENABLED",
                True,
            ),
            query_prf_enabled=_env_bool("QUERY_PRF_ENABLED", False),
            query_prf_seed_count=int(os.getenv("QUERY_PRF_SEED_COUNT", "3")),
            query_prf_max_terms=int(os.getenv("QUERY_PRF_MAX_TERMS", "6")),
            query_prf_weight=float(os.getenv("QUERY_PRF_WEIGHT", "0.75")),
            query_coverage_fusion_enabled=_env_bool(
                "QUERY_COVERAGE_FUSION_ENABLED",
                True,
            ),
            qa_rate_limit_per_minute=int(os.getenv("QA_RATE_LIMIT_PER_MINUTE", "30")),
            qa_rate_limit_window_seconds=int(os.getenv("QA_RATE_LIMIT_WINDOW_SECONDS", "60")),
            injection_guard_enabled=_env_bool("INJECTION_GUARD_ENABLED", True),
            pii_redaction_enabled=_env_bool("PII_REDACTION_ENABLED", True),
            platform_llm_enabled=_env_bool("PLATFORM_LLM_ENABLED", False),
            platform_llm_label=os.getenv("PLATFORM_LLM_LABEL", "平台模型 · DeepSeek").strip(),
        )

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.upload_dir.mkdir(parents=True, exist_ok=True)

    def validate_production(self) -> None:
        if self.app_env != "production":
            return
        problems = []
        if not self.cookie_secure:
            problems.append("COOKIE_SECURE must be true")
        if self.cookie_samesite not in {"lax", "strict", "none"}:
            problems.append("COOKIE_SAMESITE must be lax, strict, or none")
        if self.cookie_samesite == "none" and not self.cookie_secure:
            problems.append("COOKIE_SAMESITE=none requires COOKIE_SECURE=true")
        if any(
            not origin.startswith("https://")
            for origin in self.cors_allow_origins
        ):
            problems.append("CORS_ALLOW_ORIGINS entries must use https://")
        if not self.app_public_url.startswith("https://"):
            problems.append("APP_PUBLIC_URL must use https://")
        if len(self.collab_secret) < 32:
            problems.append("COLLAB_SECRET must contain at least 32 characters")
        if self.collab_transport not in {"websocket", "http"}:
            problems.append("COLLAB_TRANSPORT must be websocket or http")
        if problems:
            raise RuntimeError("Invalid production configuration: " + "; ".join(problems))


DEFAULT_SETTINGS = Settings.from_env()

