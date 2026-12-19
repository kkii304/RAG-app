from __future__ import annotations

import json
import asyncio
import hashlib
import logging
import ipaddress
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote, urlparse

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile, status
from starlette.background import BackgroundTask
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .answering import (
    answer_question,
    build_local_answer,
    prepare_answer_context,
    select_used_citations,
)
from .config import BASE_DIR, DEFAULT_SETTINGS, Settings
from .db import AccountDeletionBlocked, Database, new_id
from .embeddings import embedding_configured, embedding_model_label
from .file_types import ALL_UPLOAD_LIMITS, ARCHIVE_LIMITS
from .ingestion import prepare_queued_document
from . import llm as llm_module
from .llm import LlmUnavailable, generate_with_llm, llm_configured, stream_with_llm
from .mailer import send_email, smtp_configured
from .ocr import ocr_available
from .model_config import effective_settings, encrypt_secret
from .rate_limit import SlidingWindowLimiter
from .security import (
    detect_injection,
    hash_password,
    new_session_token,
    redact_pii,
    session_expiry,
    sign_collab_token,
    token_expiry,
    token_hash,
    verify_password,
)
from .sms import send_phone_code
from .storage import get_storage
from .worker import JobWorker


EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_PATTERN = re.compile(r"^\+?[0-9]{7,15}$")
SESSION_COOKIE = "zhihui_session"

class RegisterRequest(BaseModel):
    email: str
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: str
    password: str = Field(min_length=1, max_length=128)


class EmailRequest(BaseModel):
    email: str


class TokenRequest(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class PasswordResetRequest(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    password: str = Field(min_length=8, max_length=128)


class AccountDeleteRequest(BaseModel):
    confirmation: str = Field(pattern="^DELETE$")


class InvitationAcceptRequest(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class PhoneRequest(BaseModel):
    phone: str
    purpose: str = Field(default="login", pattern="^(login|register)$")


class PhoneVerifyRequest(BaseModel):
    phone: str
    code: str = Field(pattern=r"^[0-9]{6}$")
    purpose: str = Field(default="login", pattern="^(login|register)$")


class KnowledgeBaseCreate(BaseModel):
    workspace_id: str
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class MemberInvite(BaseModel):
    email: str
    role: str = Field(pattern="^(admin|editor|viewer)$")


class MemberRoleUpdate(BaseModel):
    role: str = Field(pattern="^(admin|editor|viewer)$")


class KnowledgeBaseAccessMember(BaseModel):
    user_id: str
    role: str = Field(pattern="^(editor|viewer)$")


class KnowledgeBaseAccessUpdate(BaseModel):
    access_mode: str = Field(pattern="^(workspace|restricted)$")
    members: list[KnowledgeBaseAccessMember] = Field(default_factory=list)


class KnowledgeBaseRename(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2_000)
    top_k: int = Field(default=8, ge=1, le=16)


class FeedbackRequest(BaseModel):
    rating: str = Field(pattern="^(up|down)$")
    reasons: list[str] = Field(default_factory=list, max_length=10)
    comment: str = Field(default="", max_length=500)


class QaEventRequest(BaseModel):
    event_type: str = Field(pattern="^(citation_open|save_note|regenerate)$")
    payload: dict[str, Any] = Field(default_factory=dict)


class PromptCreateRequest(BaseModel):
    version: str = Field(min_length=1, max_length=64)
    content: str = Field(min_length=1, max_length=20_000)
    status: str = Field(default="archived", pattern="^(active|canary|archived)$")


class PromptStatusRequest(BaseModel):
    status: str = Field(pattern="^(active|canary|archived)$")


class BadcaseStatusRequest(BaseModel):
    status: str = Field(pattern="^(pending|triaged|fixed|regressed)$")


class ConversationCreate(BaseModel):
    title: str = Field(default="新对话", min_length=1, max_length=100)


class StreamMessageRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2_000)
    top_k: int = Field(default=8, ge=1, le=16)


class CollabPageCreate(BaseModel):
    title: str = Field(default="未命名知识卡", min_length=1, max_length=100)


class CollabUpdateRequest(BaseModel):
    update: str = Field(min_length=4, max_length=2_000_000)


class CollabCommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=2_000)
    parent_id: str | None = None


class CollabCommentResolve(BaseModel):
    resolved: bool = True


class CollabVersionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    content: str = Field(default="", max_length=2_000_000)


class CollabKnowledgeAttach(BaseModel):
    source_kb_id: str
    source_type: str = Field(pattern="^(document|topic)$")
    source_id: str


class NoteFromMessageCreate(BaseModel):
    message_id: str
    title: str = Field(min_length=1, max_length=120)


class ModelConfigUpdate(BaseModel):
    llm_base_url: str = Field(default="", max_length=500)
    llm_model: str = Field(default="", max_length=200)
    llm_api_key: str | None = Field(default=None, max_length=1000)
    clear_llm_api_key: bool = False
    embedding_base_url: str = Field(default="", max_length=500)
    embedding_model: str = Field(default="", max_length=200)
    embedding_api_key: str | None = Field(default=None, max_length=1000)
    clear_embedding_api_key: bool = False


class WorkspaceQuotaUpdate(BaseModel):
    monthly_questions: int = Field(default=0, ge=0, le=10_000_000)
    storage_bytes: int = Field(default=0, ge=0, le=10**15)


def normalize_email(email: str) -> str:
    normalized = email.strip().lower()
    if not EMAIL_PATTERN.match(normalized):
        raise HTTPException(status_code=422, detail="请输入有效邮箱地址")
    return normalized


def normalize_phone(phone: str) -> str:
    normalized = re.sub(r"[\s\-()]", "", phone.strip())
    if not PHONE_PATTERN.match(normalized):
        raise HTTPException(status_code=422, detail="请输入有效手机号，建议包含国家区号")
    return normalized


def public_user(user: dict[str, Any]) -> dict[str, Any]:
    email = user["email"]
    return {
        "id": user["id"],
        "email": None if str(email).endswith("@phone.invalid") else email,
        "phone": user.get("phone"),
        "created_at": user["created_at"],
    }


def public_document(document: dict[str, Any]) -> dict[str, Any]:
    warnings = document.get("warnings")
    if warnings is None:
        try:
            warnings = json.loads(document.get("warnings_json") or "[]")
        except json.JSONDecodeError:
            warnings = []
    try:
        tags = json.loads(document.get("tags_json") or "[]")
    except json.JSONDecodeError:
        tags = []
    return {
        "id": document["id"],
        "kb_id": document["kb_id"],
        "name": document["name"],
        "ext": document["ext"],
        "size_bytes": document["size_bytes"],
        "status": document["status"],
        "error": document.get("error", ""),
        "unit_count": document.get("unit_count", 0),
        "chunk_count": document.get("chunk_count", 0),
        "version_number": document.get("version_number", 1),
        "previous_version_id": document.get("previous_version_id"),
        "is_current": bool(document.get("is_current")),
        "version_count": document.get("version_count", 1),
        "created_at": document["created_at"],
        "warnings": warnings,
        "category": document.get("category", "未分类"),
        "tags": tags,
        "summary": document.get("summary", ""),
        "topic_id": document.get("topic_id"),
        "duplicate": bool(document.get("duplicate", False)),
    }


def safe_filename(filename: str) -> str:
    name = (filename or "未命名文件").replace("\\", "/").split("/")[-1].strip()
    name = re.sub(r"[\x00-\x1f<>:\"/\\|?*]", "_", name)
    return name[:220] or "未命名文件"


def set_session_cookie(response, raw_token: str, settings: Settings) -> None:
    response.set_cookie(
        key=SESSION_COOKIE,
        value=raw_token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        path="/",
    )


def extract_session_token(request: Request) -> str | None:
    bearer = request.headers.get("authorization", "")
    if bearer.lower().startswith("bearer "):
        return bearer[7:].strip()
    return request.cookies.get(SESSION_COOKIE)


def resolve_client_ip(request: Request, settings: Settings) -> str:
    fallback = request.client.host if request.client else "unknown"
    if not settings.trusted_proxy_headers:
        return fallback
    candidates = [
        request.headers.get("cf-connecting-ip", "").strip(),
        request.headers.get("x-real-ip", "").strip(),
    ]
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        candidates.append(forwarded.split(",", 1)[0].strip())
    for candidate in candidates:
        try:
            return str(ipaddress.ip_address(candidate))
        except ValueError:
            continue
    return fallback


def get_current_user(request: Request) -> dict[str, Any]:
    token = extract_session_token(request)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="请先登录")
    database: Database = request.app.state.db
    user = database.get_user_for_session(token_hash(token))
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="登录已过期")
    return user


CurrentUser = Annotated[dict[str, Any], Depends(get_current_user)]


def create_app(settings: Settings | None = None) -> FastAPI:
    active_settings = settings or DEFAULT_SETTINGS
    active_settings.validate_production()
    active_settings.ensure_directories()
    database = Database(active_settings.database_url or active_settings.db_path)
    database.initialize()
    # V1.2：首次启动把内置 SYSTEM_PROMPT 作为 active 版本写入 registry（幂等）
    try:
        if not database.get_active_prompt("SYSTEM_PROMPT", status="active"):
            builtin = llm_module.SYSTEM_PROMPT
            database.add_prompt(
                name="SYSTEM_PROMPT",
                version="773872df",
                content=builtin,
                content_hash=hashlib.sha256(builtin.encode("utf-8")).hexdigest()[:8],
                status="active",
            )
    except Exception:
        pass

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        worker = JobWorker(database, active_settings)
        worker.start()
        application.state.worker = worker
        collab_process = None
        if active_settings.collab_enabled:
            node = shutil.which("node")
            collab_server = BASE_DIR / "collab" / "server.mjs"
            collab_modules = BASE_DIR / "collab" / "node_modules"
            if node and collab_server.exists() and collab_modules.exists():
                environment = os.environ.copy()
                environment.update(
                    {
                        "COLLAB_PORT": str(active_settings.collab_port),
                        "COLLAB_SECRET": active_settings.collab_secret,
                        "COLLAB_DATA_DIR": str(active_settings.data_dir / "collab"),
                    }
                )
                creation_flags = (
                    subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
                )
                collab_process = subprocess.Popen(
                    [node, str(collab_server)],
                    cwd=str(BASE_DIR),
                    env=environment,
                    creationflags=creation_flags,
                )
        try:
            yield
        finally:
            worker.stop()
            if collab_process and collab_process.poll() is None:
                collab_process.terminate()
                try:
                    collab_process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    collab_process.kill()

    app = FastAPI(
        title=active_settings.app_name,
        version="0.8.0",
        description="单人可运行的私有 RAG 知识库 MVP",
        docs_url="/api/docs" if active_settings.app_env != "production" else None,
        redoc_url=None,
        lifespan=lifespan,
    )
    if active_settings.cors_allow_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(active_settings.cors_allow_origins),
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    app.state.settings = active_settings
    app.state.db = database
    rate_limiter = SlidingWindowLimiter()

    static_dir = BASE_DIR / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        origin = request.headers.get("origin", "").rstrip("/")
        if (
            origin
            and request.method in {"POST", "PUT", "PATCH", "DELETE"}
            and active_settings.cors_allow_origins
        ):
            request_origin = (
                f"{request.url.scheme}://{request.url.netloc}".rstrip("/")
            )
            allowed_origins = {
                *active_settings.cors_allow_origins,
                active_settings.app_public_url.rstrip("/"),
                request_origin,
            }
            if origin not in allowed_origins:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "请求来源未获授权"},
                )
        if request.method == "POST":
            path = request.url.path
            limit_rule = None
            if path == "/api/auth/login":
                limit_rule = (20, 300, "login")
            elif path == "/api/auth/register":
                limit_rule = (5, 3600, "register")
            elif path.endswith("/ask") or path.endswith("/messages/stream"):
                limit_rule = (60, 60, "question")
            elif path.endswith("/documents"):
                limit_rule = (30, 60, "upload")
            elif path.endswith("/token") and "/collab-pages/" in path:
                limit_rule = (60, 60, "collab-token")
            elif path in {
                "/api/auth/email/resend",
                "/api/auth/password/reset/request",
            }:
                limit_rule = (10, 3600, "auth-email")
            elif path == "/api/auth/phone/send":
                limit_rule = (5, 600, "auth-phone")
            if limit_rule:
                limit, window, category = limit_rule
                client_ip = resolve_client_ip(request, active_settings)
                allowed, retry_after = rate_limiter.allow(
                    f"{category}:{client_ip}",
                    limit=limit,
                    window_seconds=window,
                )
                if not allowed:
                    return JSONResponse(
                        status_code=429,
                        content={"detail": "请求过于频繁，请稍后重试"},
                        headers={"Retry-After": str(retry_after)},
                    )
        response = await call_next(request)
        collab_origins = {
            f"ws://127.0.0.1:{active_settings.collab_port}",
            f"ws://localhost:{active_settings.collab_port}",
        }
        if active_settings.collab_ws_url:
            parsed = urlparse(active_settings.collab_ws_url)
            if parsed.scheme and parsed.netloc:
                collab_origins.add(f"{parsed.scheme}://{parsed.netloc}")
        connect_sources = " ".join(
            [
                "'self'",
                *active_settings.cors_allow_origins,
                *sorted(collab_origins),
            ]
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; "
            f"connect-src {connect_sources}; "
            "frame-ancestors 'none'; "
            "base-uri 'self'; form-action 'self'"
        )
        return response

    def require_kb(kb_id: str, user_id: str) -> dict[str, Any]:
        kb = database.get_accessible_kb(kb_id, user_id)
        if not kb:
            raise HTTPException(status_code=404, detail="知识库不存在或无权访问")
        return kb

    def require_edit(kb: dict[str, Any]) -> None:
        if kb["role"] not in {"owner", "admin", "editor"}:
            raise HTTPException(status_code=403, detail="当前角色没有编辑权限")

    def enforce_question_quota(workspace_id: str) -> None:
        quota = database.get_workspace_quota(workspace_id)
        limit = int(quota["monthly_questions"] or 0)
        if not limit:
            return
        used = database.get_workspace_monthly_question_count(workspace_id)
        if used >= limit:
            raise HTTPException(
                status_code=429,
                detail=f"本月团队提问额度已用完（{used}/{limit}）",
            )

    def enforce_qa_rate_limit(user_id: str) -> None:
        """P2-1：问答限流，复用现有滑动窗口，防止滥用与成本失控。"""
        window = active_settings.qa_rate_limit_window_seconds
        limit = active_settings.qa_rate_limit_per_minute
        if limit <= 0:
            return
        allowed, retry_after = rate_limiter.allow(
            f"qa:{user_id}", limit=limit, window_seconds=window
        )
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail=f"提问过于频繁，请 {retry_after} 秒后再试",
                headers={"Retry-After": str(retry_after)},
            )

    def resolved_prompt() -> dict[str, str]:
        """返回本次实际使用的 prompt 内容与版本（P1-2）。
        canary 若存在则优先；否则 active；都没有则回退到内置 SYSTEM_PROMPT。"""
        try:
            canary = database.get_active_prompt("SYSTEM_PROMPT", status="canary")
            if canary and canary.get("content"):
                return {"content": canary["content"], "version": canary["version"]}
            active = database.get_active_prompt("SYSTEM_PROMPT", status="active")
            if active and active.get("content"):
                return {"content": active["content"], "version": active["version"]}
        except Exception:
            pass
        return {"content": llm_module.SYSTEM_PROMPT, "version": "773872df"}

    def resolved_prompt_version(settings, base_settings) -> str:
        return resolved_prompt()["version"]

    def require_any_manager(user: CurrentUser) -> None:
        """prompt/badcase 管理是全局能力：用户需是任一工作区的 owner/admin。"""
        workspaces = database.list_workspaces(user["id"])
        if not any(ws.get("role") in {"owner", "admin"} for ws in workspaces):
            raise HTTPException(status_code=403, detail="仅管理员可访问")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(static_dir / "index.html")

    @app.get("/api/health")
    def health():
        database_ready = database.ping()
        worker = getattr(app.state, "worker", None)
        worker_ready = bool(
            worker
            and worker._thread.is_alive()
            and not worker._stop.is_set()
        )
        payload = {
            "status": "ok" if database_ready and worker_ready else "degraded",
            "app": active_settings.app_name,
            "version": "0.8.0",
            "checks": {
                "database": "ok" if database_ready else "failed",
                "worker": "ok" if worker_ready else "failed",
            },
        }
        return JSONResponse(
            content=payload,
            status_code=200 if payload["status"] == "ok" else 503,
        )

    @app.get("/api/quality/metrics")
    def quality_metrics(user: CurrentUser, since_minutes: int = 60):
        metrics = database.get_quality_metrics(
            since_minutes=max(1, min(since_minutes, 1440))
        )
        metrics["health"] = "ok"
        return metrics

    @app.post("/api/messages/{message_id}/feedback")
    def submit_feedback(
        message_id: str,
        payload: FeedbackRequest,
        user: CurrentUser,
    ):
        owner = database.get_message_owner(message_id)
        if not owner or owner["user_id"] != user["id"]:
            raise HTTPException(status_code=404, detail="消息不存在或无权访问")
        feedback = database.save_feedback(
            message_id=message_id,
            conversation_id=owner["conversation_id"],
            user_id=user["id"],
            kb_id=owner["kb_id"],
            rating=payload.rating,
            reasons=payload.reasons,
            comment=payload.comment,
        )
        # 点踩自动进 badcase 队列（P1-1 回流入口）
        if payload.rating == "down":
            from .evaluation_tags import classify_reason, severity_for_reason

            error_type = classify_reason(payload.reasons)
            severity = severity_for_reason(payload.reasons, error_type)
            database.enqueue_badcase(
                feedback_id=feedback["id"],
                message_id=message_id,
                error_type=error_type,
                severity=severity,
            )
        database.add_audit_event(
            user_id=user["id"],
            action="qa.feedback",
            resource_type="knowledge_base",
            resource_id=owner["kb_id"],
            workspace_id=owner["workspace_id"],
            metadata={"message_id": message_id, "rating": payload.rating},
        )
        return {"ok": True, "feedback": feedback}

    @app.post("/api/messages/{message_id}/qa-events")
    def submit_qa_event(
        message_id: str,
        payload: QaEventRequest,
        user: CurrentUser,
    ):
        owner = database.get_message_owner(message_id)
        if not owner or owner["user_id"] != user["id"]:
            raise HTTPException(status_code=404, detail="消息不存在或无权访问")
        query = database.get_query_by_message(message_id)
        if not query:
            return {"ok": True, "recorded": False}
        database.record_qa_event(
            query_id=query["id"],
            event_type=payload.event_type,
            payload=payload.payload,
        )
        return {"ok": True, "recorded": True}

    # ---------------- V1.2 管理接口：Prompt 版本 / Badcase ----------------

    @app.get("/api/admin/prompts")
    def list_prompts(user: CurrentUser):
        require_any_manager(user)
        return {"items": database.list_prompts()}

    @app.post("/api/admin/prompts", status_code=201)
    def create_prompt(payload: PromptCreateRequest, user: CurrentUser):
        require_any_manager(user)
        content_hash = hashlib.sha256(payload.content.encode("utf-8")).hexdigest()[:8]
        item = database.add_prompt(
            name="SYSTEM_PROMPT",
            version=payload.version,
            content=payload.content,
            content_hash=content_hash,
            created_by=user["id"],
            status=payload.status,
        )
        database.add_audit_event(
            user_id=user["id"],
            action="prompt.create",
            resource_type="prompt",
            resource_id=item.get("id", ""),
            metadata={"version": payload.version, "status": payload.status},
        )
        return item

    @app.post("/api/admin/prompts/{prompt_id}/status")
    def switch_prompt_status(
        prompt_id: str,
        payload: PromptStatusRequest,
        user: CurrentUser,
    ):
        require_any_manager(user)
        if not database.set_prompt_status(prompt_id, payload.status):
            raise HTTPException(status_code=404, detail="Prompt 版本不存在")
        database.add_audit_event(
            user_id=user["id"],
            action="prompt.status",
            resource_type="prompt",
            resource_id=prompt_id,
            metadata={"status": payload.status},
        )
        return {"ok": True, "status": payload.status}

    @app.get("/api/admin/badcases")
    def list_badcases(user: CurrentUser, status: str | None = None, limit: int = 200):
        require_any_manager(user)
        return {"items": database.list_badcases(status=status, limit=min(max(limit, 1), 500))}

    @app.post("/api/admin/badcases/{badcase_id}/status")
    def set_badcase_status(
        badcase_id: str,
        payload: BadcaseStatusRequest,
        user: CurrentUser,
    ):
        require_any_manager(user)
        if not database.set_badcase_status(badcase_id, payload.status):
            raise HTTPException(status_code=404, detail="Badcase 不存在")
        return {"ok": True, "status": payload.status}

    @app.get("/api/config")
    def public_config():
        return {
            "app_name": active_settings.app_name,
            "llm_configured": llm_configured(active_settings) and active_settings.platform_llm_enabled,
            "platform_llm_available": bool(
                active_settings.platform_llm_enabled and active_settings.llm_api_key
            ),
            "ocr_enabled": ocr_available(active_settings),
            "embedding_configured": embedding_configured(active_settings),
            "embedding_backend": active_settings.embedding_backend,
            "embedding_model": embedding_model_label(active_settings),
            "supported_extensions": list(ALL_UPLOAD_LIMITS),
            "archive_extensions": list(ARCHIVE_LIMITS),
            "email_verification_required": active_settings.require_email_verification,
            "max_upload_mb": max(1, active_settings.max_upload_bytes // (1024 * 1024)),
        }

    def issue_email_verification(user_id: str, email: str) -> str:
        raw_token = new_session_token()
        database.create_auth_token(
            user_id=user_id,
            purpose="verify_email",
            token_hash=token_hash(raw_token),
            expires_at=token_expiry(24 * 60),
        )
        link = (
            f"{active_settings.app_public_url}/api/auth/email/verify"
            f"?token={quote(raw_token)}"
        )
        try:
            return send_email(
                settings=active_settings,
                recipient=email,
                subject="验证你的知汇账号",
                text_body=(
                    "请点击以下链接验证邮箱，链接 24 小时内有效：\n"
                    f"{link}\n\n如果不是你本人操作，请忽略此邮件。"
                ),
                html_body=(
                    "<p>请点击以下按钮验证邮箱，链接 24 小时内有效。</p>"
                    f'<p><a href="{link}">验证邮箱</a></p>'
                ),
            )
        except Exception:
            return "delivery_failed"

    @app.post("/api/auth/register", status_code=201)
    def register(payload: RegisterRequest, request: Request, response: Response):
        email = normalize_email(payload.email)
        if (
            active_settings.app_env == "production"
            and active_settings.require_email_verification
            and not smtp_configured(active_settings)
        ):
            raise HTTPException(status_code=503, detail="邮件服务尚未配置，暂时无法注册")
        if len(payload.password) < 8:
            raise HTTPException(status_code=422, detail="密码至少需要 8 位")
        if database.get_user_by_email(email):
            raise HTTPException(status_code=409, detail="该邮箱已注册")
        try:
            user = database.create_user_with_defaults(
                email=email,
                password_hash=hash_password(payload.password),
            )
        except Exception as exc:
            if "UNIQUE constraint failed" in str(exc):
                raise HTTPException(status_code=409, detail="该邮箱已注册") from exc
            raise
        accepted_workspaces = database.accept_pending_invitations(
            user_id=user["id"],
            email=email,
        )
        for workspace_id in accepted_workspaces:
            database.add_audit_event(
                user_id=user["id"],
                action="workspace.invitation.accept",
                resource_type="workspace",
                resource_id=workspace_id,
            )
        raw_token = new_session_token()
        if active_settings.require_email_verification:
            delivery = issue_email_verification(user["id"], email)
        else:
            database.mark_email_verified(user["id"])
            delivery = None
            database.create_session(
                token_hash=token_hash(raw_token),
                user_id=user["id"],
                expires_at=session_expiry(active_settings.session_ttl_hours),
            )
            set_session_cookie(response, raw_token, active_settings)
        database.add_audit_event(
            user_id=user["id"],
            action="auth.register",
            resource_type="user",
            resource_id=user["id"],
            metadata={"ip": request.client.host if request.client else None},
        )
        stored_user = database.get_user_by_email(email) or user
        return {
            "user": public_user(stored_user) if not active_settings.require_email_verification else None,
            "verification_required": active_settings.require_email_verification,
            "delivery": delivery,
            "session_token": (
                raw_token if not active_settings.require_email_verification else None
            ),
        }

    @app.post("/api/auth/login")
    def login(payload: LoginRequest, request: Request, response: Response):
        email = normalize_email(payload.email)
        user = database.get_user_by_email(email)
        if not user or not verify_password(payload.password, user["password_hash"]):
            raise HTTPException(status_code=401, detail="邮箱或密码错误")
        if active_settings.require_email_verification and not user["email_verified"]:
            raise HTTPException(status_code=403, detail="请先验证邮箱后再登录")
        raw_token = new_session_token()
        database.create_session(
            token_hash=token_hash(raw_token),
            user_id=user["id"],
            expires_at=session_expiry(active_settings.session_ttl_hours),
        )
        set_session_cookie(response, raw_token, active_settings)
        database.add_audit_event(
            user_id=user["id"],
            action="auth.login",
            resource_type="user",
            resource_id=user["id"],
            metadata={"ip": request.client.host if request.client else None},
        )
        return {"user": public_user(user), "session_token": raw_token}

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response):
        token = extract_session_token(request)
        if token:
            database.delete_session(token_hash(token))
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"ok": True}

    @app.delete("/api/account")
    def delete_current_account(
        payload: AccountDeleteRequest,
        user: CurrentUser,
    ):
        try:
            deleted = database.delete_account(user["id"])
        except AccountDeletionBlocked as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        cleanup_errors = []
        storage = get_storage(active_settings)
        for storage_path in deleted["storage_paths"]:
            try:
                storage.delete(storage_path)
            except Exception as exc:
                cleanup_errors.append(f"文件清理失败：{exc}")
        collab_dir = active_settings.data_dir / "collab"
        for page_id in deleted["page_ids"]:
            try:
                (collab_dir / f"{page_id}.bin").unlink(missing_ok=True)
            except OSError as exc:
                cleanup_errors.append(f"协同快照清理失败：{exc}")
        response = JSONResponse(
            {"ok": True, "cleanup_warnings": cleanup_errors}
        )
        response.delete_cookie(SESSION_COOKIE, path="/")
        return response

    @app.get("/api/auth/me")
    def me(user: CurrentUser):
        return {"user": public_user(user)}

    @app.get("/api/auth/email/verify")
    def verify_email(token: str):
        record = database.consume_auth_token(token_hash(token), "verify_email")
        if not record:
            return HTMLResponse(
                "<h2>验证链接无效或已过期</h2><p>请返回知汇重新发送验证邮件。</p>",
                status_code=400,
            )
        database.mark_email_verified(record["user_id"])
        database.add_audit_event(
            user_id=record["user_id"],
            action="auth.email.verify",
            resource_type="user",
            resource_id=record["user_id"],
        )
        return HTMLResponse(
            "<h2>邮箱验证成功</h2><p>现在可以返回知汇并登录。</p>"
            f'<p><a href="{active_settings.app_public_url}">前往知汇</a></p>'
        )

    @app.post("/api/auth/email/resend")
    def resend_email_verification(payload: EmailRequest):
        email = normalize_email(payload.email)
        user = database.get_user_by_email(email)
        delivery = None
        if user and not user["email_verified"]:
            delivery = issue_email_verification(user["id"], email)
        return {"ok": True, "delivery": delivery}

    @app.post("/api/auth/phone/send")
    def send_phone_login_code(payload: PhoneRequest):
        if active_settings.app_env == "production" and not active_settings.sms_webhook_url:
            raise HTTPException(status_code=503, detail="短信服务尚未配置")
        phone = normalize_phone(payload.phone)
        code = f"{secrets.randbelow(1_000_000):06d}"
        database.create_phone_code(
            phone=phone,
            code_hash=token_hash(f"{phone}:{payload.purpose}:{code}"),
            purpose=payload.purpose,
            expires_at=token_expiry(max(1, active_settings.phone_code_ttl_seconds // 60)),
        )
        try:
            delivery = send_phone_code(
                settings=active_settings,
                phone=phone,
                code=code,
                purpose=payload.purpose,
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        response = {
            "ok": True,
            "delivery": delivery,
            "expires_in": active_settings.phone_code_ttl_seconds,
        }
        if (
            active_settings.app_env in {"development", "test", "eval"}
            and not active_settings.sms_webhook_url
        ):
            response["debug_code"] = code
        return response

    @app.post("/api/auth/phone/verify")
    def verify_phone_login(payload: PhoneVerifyRequest, response: Response):
        phone = normalize_phone(payload.phone)
        valid = database.consume_phone_code(
            phone=phone,
            code_hash=token_hash(f"{phone}:{payload.purpose}:{payload.code}"),
            purpose=payload.purpose,
        )
        if not valid:
            raise HTTPException(status_code=401, detail="验证码错误或已过期")
        user = database.get_user_by_phone(phone)
        if not user:
            placeholder = (
                "phone-"
                + hashlib.sha256(phone.encode("utf-8")).hexdigest()[:20]
                + "@phone.invalid"
            )
            user = database.create_phone_user(
                phone=phone,
                email_placeholder=placeholder,
            )
        raw_token = new_session_token()
        database.create_session(
            token_hash=token_hash(raw_token),
            user_id=user["id"],
            expires_at=session_expiry(active_settings.session_ttl_hours),
        )
        set_session_cookie(response, raw_token, active_settings)
        database.add_audit_event(
            user_id=user["id"],
            action="auth.phone.login",
            resource_type="user",
            resource_id=user["id"],
        )
        return {"user": public_user(user), "session_token": raw_token}

    @app.post("/api/auth/password/reset/request")
    def request_password_reset(payload: EmailRequest):
        try:
            email = normalize_email(payload.email)
        except HTTPException:
            return {"ok": True}
        user = database.get_user_by_email(email)
        if user:
            raw_token = new_session_token()
            database.create_auth_token(
                user_id=user["id"],
                purpose="reset_password",
                token_hash=token_hash(raw_token),
                expires_at=token_expiry(60),
            )
            link = (
                f"{active_settings.app_public_url}/reset-password"
                f"?token={quote(raw_token)}"
            )
            try:
                send_email(
                    settings=active_settings,
                    recipient=email,
                    subject="重置知汇密码",
                    text_body=(
                        "请在 1 小时内打开以下链接重置密码：\n"
                        f"{link}\n\n如果不是你本人操作，请忽略此邮件。"
                    ),
                )
            except Exception:
                pass
        return {"ok": True}

    @app.get("/reset-password", include_in_schema=False)
    def reset_password_page():
        return FileResponse(static_dir / "reset-password.html")

    @app.post("/api/auth/password/reset")
    def reset_password(payload: PasswordResetRequest):
        record = database.consume_auth_token(
            token_hash(payload.token),
            "reset_password",
        )
        if not record:
            raise HTTPException(status_code=400, detail="重置链接无效或已过期")
        database.update_password(
            record["user_id"],
            hash_password(payload.password),
        )
        database.add_audit_event(
            user_id=record["user_id"],
            action="auth.password.reset",
            resource_type="user",
            resource_id=record["user_id"],
        )
        return {"ok": True}

    @app.get("/api/workspaces")
    def list_workspaces(user: CurrentUser):
        return {"items": database.list_workspaces(user["id"])}

    @app.post("/api/workspaces", status_code=201)
    def create_workspace(payload: WorkspaceCreate, user: CurrentUser):
        workspace = database.create_workspace(owner_id=user["id"], name=payload.name.strip())
        knowledge_base = database.create_knowledge_base(
            workspace_id=workspace["id"],
            user_id=user["id"],
            name="团队知识库",
            description="团队共享资料与问答",
        )
        workspace["default_kb_id"] = knowledge_base["id"]
        database.add_audit_event(
            user_id=user["id"],
            action="workspace.create",
            resource_type="workspace",
            resource_id=workspace["id"],
        )
        return workspace

    def require_workspace_manager(workspace_id: str, user: CurrentUser) -> dict[str, Any]:
        membership = database.get_workspace_membership(workspace_id, user["id"])
        if not membership:
            raise HTTPException(status_code=404, detail="工作区不存在")
        if membership["is_personal"]:
            raise HTTPException(status_code=409, detail="个人工作区不支持成员管理")
        if membership["role"] not in {"owner", "admin"}:
            raise HTTPException(status_code=403, detail="只有所有者或管理员可以管理成员")
        return membership

    def require_workspace_model_access(
        workspace_id: str,
        user: CurrentUser,
    ) -> dict[str, Any]:
        membership = database.get_workspace_membership(workspace_id, user["id"])
        if not membership:
            raise HTTPException(status_code=404, detail="工作区不存在")
        if membership["role"] not in {"owner", "admin"}:
            raise HTTPException(status_code=403, detail="只有所有者或管理员可以配置模型")
        return membership

    @app.get("/api/workspaces/{workspace_id}/members")
    def list_workspace_members(workspace_id: str, user: CurrentUser):
        membership = database.get_workspace_membership(workspace_id, user["id"])
        if not membership:
            raise HTTPException(status_code=404, detail="工作区不存在")
        if membership["is_personal"]:
            raise HTTPException(status_code=409, detail="个人工作区仅自己可见")
        result = {
            "items": database.list_workspace_members(workspace_id),
            "current_role": membership["role"],
        }
        if membership["role"] in {"owner", "admin"}:
            result["invitations"] = database.list_workspace_invitations(workspace_id)
        return result

    @app.post("/api/workspaces/{workspace_id}/members")
    def invite_workspace_member(
        workspace_id: str,
        payload: MemberInvite,
        user: CurrentUser,
    ):
        require_workspace_manager(workspace_id, user)
        email = normalize_email(payload.email)
        invited = database.get_user_by_email(email)
        # 即便对方已注册，也必须先发送邀请、由对方确认后才会加入工作区，
        # 不允许管理员单方面把成员"直接加进去"。
        if invited and database.get_workspace_membership(workspace_id, invited["id"]):
            raise HTTPException(status_code=409, detail="该用户已在工作区中")

        raw_token = new_session_token()
        invitation = database.create_workspace_invitation(
            workspace_id=workspace_id,
            email=email,
            role=payload.role,
            invited_by=user["id"],
            token_hash=token_hash(raw_token),
            expires_at=token_expiry(7 * 24 * 60),
        )
        invitation_url = (
            f"{active_settings.app_public_url}/invite"
            f"?token={quote(raw_token)}"
        )
        try:
            delivery = send_email(
                settings=active_settings,
                recipient=email,
                subject="邀请你加入知汇团队",
                text_body=(
                    f"{user['email']} 邀请你以 {payload.role} 角色加入团队。\n"
                    f"打开以下链接并在 7 天内完成注册或登录：\n{invitation_url}"
                ),
                html_body=(
                    f"<p>{user['email']} 邀请你加入知汇团队。</p>"
                    f'<p><a href="{invitation_url}">接受邀请</a></p>'
                ),
            )
        except Exception:
            delivery = "delivery_failed"
        database.add_audit_event(
            user_id=user["id"],
            action="workspace.invitation.create",
            resource_type="workspace",
            resource_id=workspace_id,
            metadata={"email": email, "role": payload.role},
        )
        return {
            "ok": True,
            "status": "invited",
            "delivery": delivery,
            "invitation": invitation,
            "invitation_url": (
                invitation_url
                if active_settings.app_env != "production"
                else None
            ),
        }

    @app.delete("/api/workspaces/{workspace_id}/invitations/{invitation_id}")
    def revoke_workspace_invitation(
        workspace_id: str,
        invitation_id: str,
        user: CurrentUser,
    ):
        require_workspace_manager(workspace_id, user)
        if not database.revoke_workspace_invitation(workspace_id, invitation_id):
            raise HTTPException(status_code=404, detail="邀请不存在或已失效")
        database.add_audit_event(
            user_id=user["id"],
            action="workspace.invitation.revoke",
            resource_type="workspace",
            resource_id=workspace_id,
            metadata={"invitation_id": invitation_id},
        )
        return {"ok": True}

    @app.post("/api/invitations/accept")
    def accept_workspace_invitation(
        payload: InvitationAcceptRequest,
        user: CurrentUser,
    ):
        workspace_id = database.accept_workspace_invitation(
            token_hash=token_hash(payload.token),
            user_id=user["id"],
            email=user["email"],
        )
        if not workspace_id:
            raise HTTPException(
                status_code=400,
                detail="邀请无效、已过期，或与当前登录邮箱不一致",
            )
        database.add_audit_event(
            user_id=user["id"],
            action="workspace.invitation.accept",
            resource_type="workspace",
            resource_id=workspace_id,
        )
        return {"ok": True, "workspace_id": workspace_id}

    @app.get("/api/invitations/inbox")
    def list_invitation_inbox(user: CurrentUser):
        email = user.get("email") or ""
        return {"items": database.list_incoming_invitations(email)}

    @app.get("/api/invitations/sent")
    def list_invitation_sent(user: CurrentUser):
        return {"items": database.list_sent_invitations(user["id"])}

    @app.post("/api/invitations/{invitation_id}/accept")
    def accept_invitation_by_id(invitation_id: str, user: CurrentUser):
        workspace_id = database.accept_invitation_by_id(
            invitation_id=invitation_id,
            user_id=user["id"],
            email=user.get("email") or "",
        )
        if not workspace_id:
            raise HTTPException(
                status_code=400,
                detail="邀请无效、已过期，或与当前登录邮箱不一致",
            )
        database.add_audit_event(
            user_id=user["id"],
            action="workspace.invitation.accept",
            resource_type="workspace",
            resource_id=workspace_id,
            metadata={"invitation_id": invitation_id},
        )
        return {"ok": True, "workspace_id": workspace_id}

    @app.post("/api/invitations/{invitation_id}/decline")
    def decline_invitation_by_id(invitation_id: str, user: CurrentUser):
        if not database.decline_invitation_by_id(
            invitation_id=invitation_id,
            email=user.get("email") or "",
        ):
            raise HTTPException(status_code=404, detail="邀请不存在或已处理")
        database.add_audit_event(
            user_id=user["id"],
            action="workspace.invitation.decline",
            resource_type="workspace",
            metadata={"invitation_id": invitation_id},
        )
        return {"ok": True}

    @app.delete("/api/invitations/{invitation_id}")
    def revoke_invitation_by_id(invitation_id: str, user: CurrentUser):
        if not database.revoke_invitation_by_id(
            invitation_id=invitation_id,
            user_id=user["id"],
        ):
            raise HTTPException(status_code=404, detail="邀请不存在或已处理")
        database.add_audit_event(
            user_id=user["id"],
            action="workspace.invitation.revoke",
            resource_type="workspace",
            metadata={"invitation_id": invitation_id},
        )
        return {"ok": True}

    @app.get("/invite", include_in_schema=False)
    def invitation_page():
        return FileResponse(static_dir / "invite.html")

    @app.patch("/api/workspaces/{workspace_id}/members/{member_id}")
    def update_workspace_member(
        workspace_id: str,
        member_id: str,
        payload: MemberRoleUpdate,
        user: CurrentUser,
    ):
        membership = require_workspace_manager(workspace_id, user)
        if member_id == membership["owner_id"]:
            raise HTTPException(status_code=409, detail="不能修改工作区所有者角色")
        if not database.update_workspace_member_role(workspace_id, member_id, payload.role):
            raise HTTPException(status_code=404, detail="成员不存在")
        database.add_audit_event(
            user_id=user["id"],
            action="workspace.member.role_update",
            resource_type="workspace",
            resource_id=workspace_id,
            metadata={"member_id": member_id, "role": payload.role},
        )
        return {"ok": True}

    @app.delete("/api/workspaces/{workspace_id}/members/{member_id}")
    def remove_workspace_member(
        workspace_id: str,
        member_id: str,
        user: CurrentUser,
    ):
        membership = require_workspace_manager(workspace_id, user)
        if member_id == membership["owner_id"]:
            raise HTTPException(status_code=409, detail="不能移除工作区所有者")
        if not database.remove_workspace_member(workspace_id, member_id):
            raise HTTPException(status_code=404, detail="成员不存在")
        database.add_audit_event(
            user_id=user["id"],
            action="workspace.member.remove",
            resource_type="workspace",
            resource_id=workspace_id,
            metadata={"member_id": member_id},
        )
        return {"ok": True}

    @app.get("/api/workspaces/{workspace_id}/admin/overview")
    def workspace_admin_overview(workspace_id: str, user: CurrentUser):
        require_workspace_manager(workspace_id, user)
        return database.get_workspace_admin_overview(workspace_id)

    @app.get("/api/workspaces/{workspace_id}/admin/audit")
    def workspace_admin_audit(workspace_id: str, user: CurrentUser, limit: int = 100):
        require_workspace_manager(workspace_id, user)
        return {
            "items": database.list_workspace_audit_events(
                workspace_id,
                min(max(limit, 1), 300),
            )
        }

    @app.get("/api/workspaces/{workspace_id}/admin/models")
    def workspace_admin_models(workspace_id: str, user: CurrentUser):
        require_workspace_model_access(workspace_id, user)
        model_settings = effective_settings(
            database,
            active_settings,
            workspace_id,
        )
        # V1.3：平台模型可用性（只下发布尔标志，绝不下发平台 Key）
        platform_enabled = bool(
            active_settings.platform_llm_enabled and active_settings.llm_api_key
        )
        workspace_config = database.get_workspace_model_config(workspace_id) or {}
        workspace_has_own_llm = bool(
            workspace_config.get("llm_base_url")
            or workspace_config.get("llm_model")
            or workspace_config.get("llm_api_key_encrypted")
        )
        return {
            "llm_configured": llm_configured(model_settings),
            "llm_base_url": model_settings.llm_base_url,
            "llm_model": model_settings.llm_model or None,
            "has_llm_api_key": bool(model_settings.llm_api_key),
            "platform_llm_available": platform_enabled,
            "platform_llm_label": active_settings.platform_llm_label if platform_enabled else None,
            "using_platform_llm": bool(platform_enabled and not workspace_has_own_llm),
            "embedding_configured": embedding_configured(model_settings),
            "embedding_backend": model_settings.embedding_backend,
            "embedding_base_url": model_settings.embedding_base_url,
            "embedding_model": embedding_model_label(model_settings),
            "has_embedding_api_key": bool(model_settings.embedding_api_key),
            "ocr_enabled": ocr_available(active_settings),
        }

    @app.get("/api/workspaces/{workspace_id}/admin/quota")
    def workspace_admin_quota(workspace_id: str, user: CurrentUser):
        require_workspace_manager(workspace_id, user)
        quota = database.get_workspace_quota(workspace_id)
        return {
            **quota,
            "questions_used": database.get_workspace_monthly_question_count(
                workspace_id
            ),
            "storage_used_bytes": database.get_workspace_storage_bytes(workspace_id),
        }

    @app.put("/api/workspaces/{workspace_id}/admin/quota")
    def update_workspace_quota(
        workspace_id: str,
        payload: WorkspaceQuotaUpdate,
        user: CurrentUser,
    ):
        require_workspace_manager(workspace_id, user)
        database.save_workspace_quota(
            workspace_id=workspace_id,
            monthly_questions=payload.monthly_questions,
            storage_bytes=payload.storage_bytes,
        )
        database.add_audit_event(
            user_id=user["id"],
            action="workspace.quota.update",
            resource_type="workspace",
            resource_id=workspace_id,
            metadata=payload.model_dump(),
        )
        return workspace_admin_quota(workspace_id, user)

    @app.put("/api/workspaces/{workspace_id}/admin/models")
    def update_workspace_models(
        workspace_id: str,
        payload: ModelConfigUpdate,
        user: CurrentUser,
    ):
        require_workspace_model_access(workspace_id, user)
        current = database.get_workspace_model_config(workspace_id) or {}
        if payload.clear_llm_api_key:
            llm_key = ""
        elif payload.llm_api_key:
            llm_key = encrypt_secret(payload.llm_api_key, active_settings)
        else:
            llm_key = current.get("llm_api_key_encrypted", "")
        if payload.clear_embedding_api_key:
            embedding_key = ""
        elif payload.embedding_api_key:
            embedding_key = encrypt_secret(payload.embedding_api_key, active_settings)
        else:
            embedding_key = current.get("embedding_api_key_encrypted", "")
        database.save_workspace_model_config(
            workspace_id=workspace_id,
            user_id=user["id"],
            llm_base_url=payload.llm_base_url.strip().rstrip("/"),
            llm_model=payload.llm_model.strip(),
            llm_api_key_encrypted=llm_key,
            embedding_base_url=payload.embedding_base_url.strip().rstrip("/"),
            embedding_model=payload.embedding_model.strip(),
            embedding_api_key_encrypted=embedding_key,
        )
        database.add_audit_event(
            user_id=user["id"],
            action="admin.models.update",
            resource_type="workspace",
            resource_id=workspace_id,
        )
        return {"ok": True}

    @app.post("/api/workspaces/{workspace_id}/admin/models/test")
    def test_workspace_models(workspace_id: str, user: CurrentUser):
        require_workspace_model_access(workspace_id, user)
        model_settings = effective_settings(
            database,
            active_settings,
            workspace_id,
        )
        if not llm_configured(model_settings):
            raise HTTPException(status_code=400, detail="请先配置并保存回答模型")
        try:
            result = generate_with_llm(
                settings=model_settings,
                question="这是连接测试，请只回复“连接成功”。",
                evidence=[
                    {
                        "document_name": "连接测试",
                        "location": "系统",
                        "text": "这是知汇知识库的模型连接测试。",
                    }
                ],
            )
        except LlmUnavailable as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {
            "ok": True,
            "model": result.model,
            "sample": result.answer[:200],
        }

    @app.get("/api/knowledge-bases")
    def list_knowledge_bases(user: CurrentUser):
        return {"items": database.list_knowledge_bases(user["id"])}

    @app.post("/api/knowledge-bases", status_code=201)
    def create_knowledge_base(payload: KnowledgeBaseCreate, user: CurrentUser):
        membership = database.get_workspace_membership(payload.workspace_id, user["id"])
        if not membership:
            raise HTTPException(status_code=404, detail="工作区不存在")
        if membership["role"] not in {"owner", "admin", "editor"}:
            raise HTTPException(status_code=403, detail="当前角色不能创建知识库")
        kb = database.create_knowledge_base(
            workspace_id=payload.workspace_id,
            user_id=user["id"],
            name=payload.name.strip(),
            description=payload.description.strip(),
        )
        database.add_audit_event(
            user_id=user["id"],
            action="kb.create",
            resource_type="knowledge_base",
            resource_id=kb["id"],
        )
        return kb

    @app.get("/api/knowledge-bases/{kb_id}/documents")
    def list_documents(kb_id: str, user: CurrentUser):
        require_kb(kb_id, user["id"])
        return {"items": [public_document(item) for item in database.list_documents(kb_id)]}

    @app.get("/api/knowledge-bases/{kb_id}/topics")
    def list_topics(kb_id: str, user: CurrentUser):
        require_kb(kb_id, user["id"])
        topics = database.list_topics(kb_id)
        for topic in topics:
            try:
                topic["tags"] = json.loads(topic.pop("tags_json", "[]"))
            except json.JSONDecodeError:
                topic["tags"] = []
            try:
                topic["conflicts"] = json.loads(topic.pop("conflicts_json", "[]"))
            except json.JSONDecodeError:
                topic["conflicts"] = []
        return {"items": topics}

    @app.get("/api/knowledge-bases/{kb_id}/topics/{topic_id}")
    def get_topic(kb_id: str, topic_id: str, user: CurrentUser):
        require_kb(kb_id, user["id"])
        topic = database.get_topic_with_documents(kb_id, topic_id)
        if not topic:
            raise HTTPException(status_code=404, detail="主题知识卡不存在")
        try:
            topic["tags"] = json.loads(topic.pop("tags_json", "[]"))
        except json.JSONDecodeError:
            topic["tags"] = []
        try:
            topic["conflicts"] = json.loads(topic.pop("conflicts_json", "[]"))
        except json.JSONDecodeError:
            topic["conflicts"] = []
        return topic

    @app.delete("/api/knowledge-bases/{kb_id}/topics/{topic_id}")
    def delete_topic(kb_id: str, topic_id: str, user: CurrentUser):
        kb = require_kb(kb_id, user["id"])
        require_edit(kb)
        if not database.delete_topic(kb_id, topic_id):
            raise HTTPException(status_code=404, detail="主题知识卡不存在")
        database.add_audit_event(
            user_id=user["id"],
            action="topic.delete",
            resource_type="knowledge_base",
            resource_id=kb_id,
            metadata={"topic_id": topic_id},
        )
        return {"ok": True}

    @app.get("/api/documents/{document_id}/content")
    def get_document_content(document_id: str, user: CurrentUser, download: bool = False):
        document = database.get_document_by_id(document_id)
        if not document:
            raise HTTPException(status_code=404, detail="文件不存在")
        require_kb(document["kb_id"], user["id"])
        storage = get_storage(active_settings)
        if not storage.exists(document["storage_path"]):
            raise HTTPException(status_code=404, detail="原始文件已不可用")
        if document["storage_path"].startswith("s3://"):
            temporary = None
            with storage.materialize(
                document["storage_path"],
                suffix=document["ext"],
            ) as temp_path:
                with tempfile.NamedTemporaryFile(
                    suffix=document["ext"],
                    delete=False,
                ) as exported:
                    temporary = Path(exported.name)
                shutil.copy2(temp_path, temporary)
            return FileResponse(
                path=str(temporary),
                filename=document["name"] if download else None,
                media_type="application/octet-stream" if download else None,
                background=BackgroundTask(temporary.unlink, missing_ok=True),
            )
        return FileResponse(
            path=document["storage_path"],
            filename=document["name"] if download else None,
            media_type="application/octet-stream" if download else None,
        )

    @app.get("/api/knowledge-bases/{kb_id}/access")
    def get_knowledge_base_access(kb_id: str, user: CurrentUser):
        kb = require_kb(kb_id, user["id"])
        require_workspace_manager(kb["workspace_id"], user)
        explicit = {
            item["user_id"]: item["role"]
            for item in database.get_knowledge_base_access_members(kb_id)
        }
        members = database.list_workspace_members(kb["workspace_id"])
        return {
            "access_mode": kb["access_mode"],
            "members": [
                {
                    **member,
                    "access_role": explicit.get(member["user_id"]),
                }
                for member in members
            ],
        }

    @app.patch("/api/knowledge-bases/{kb_id}/rename")
    def rename_knowledge_base(
        kb_id: str,
        payload: KnowledgeBaseRename,
        user: CurrentUser,
    ):
        kb = require_kb(kb_id, user["id"])
        membership = database.get_workspace_membership(kb["workspace_id"], user["id"])
        can_rename = (
            membership
            and membership["role"] in {"owner", "admin"}
        ) or kb.get("created_by") == user["id"]
        if not can_rename:
            raise HTTPException(status_code=403, detail="只有所有者或管理员可以重命名知识库")
        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="名称不能为空")
        updated = database.rename_knowledge_base(kb_id, name)
        if not updated:
            raise HTTPException(status_code=404, detail="知识库不存在")
        database.add_audit_event(
            user_id=user["id"],
            action="kb.rename",
            resource_type="knowledge_base",
            resource_id=kb_id,
            metadata={"name": name},
        )
        return {"ok": True, "id": kb_id, "name": name}

    @app.put("/api/knowledge-bases/{kb_id}/access")
    def update_knowledge_base_access(
        kb_id: str,
        payload: KnowledgeBaseAccessUpdate,
        user: CurrentUser,
    ):
        kb = require_kb(kb_id, user["id"])
        workspace = require_workspace_manager(kb["workspace_id"], user)
        unique_members: dict[str, str] = {}
        for member in payload.members:
            workspace_member = database.get_workspace_membership(
                workspace["id"], member.user_id
            )
            if not workspace_member:
                raise HTTPException(status_code=422, detail="指定成员不在当前工作区")
            if workspace_member["role"] == "owner":
                continue
            unique_members[member.user_id] = member.role
        database.set_knowledge_base_access(
            kb_id=kb_id,
            access_mode=payload.access_mode,
            members=[
                {"user_id": member_id, "role": role}
                for member_id, role in unique_members.items()
            ],
        )
        database.add_audit_event(
            user_id=user["id"],
            action="kb.access.update",
            resource_type="knowledge_base",
            resource_id=kb_id,
            metadata={
                "access_mode": payload.access_mode,
                "members": len(unique_members),
            },
        )
        return {"ok": True}

    @app.post("/api/knowledge-bases/{kb_id}/documents", status_code=202)
    async def upload_document(
        kb_id: str,
        user: CurrentUser,
        file: Annotated[UploadFile, File()],
    ):
        kb = require_kb(kb_id, user["id"])
        require_edit(kb)
        original_name = safe_filename(file.filename or "")
        ext = Path(original_name).suffix.lower()
        if ext not in ALL_UPLOAD_LIMITS:
            supported = "、".join(sorted(ALL_UPLOAD_LIMITS))
            raise HTTPException(status_code=415, detail=f"暂不支持该格式。当前支持：{supported}")
        limit = min(ALL_UPLOAD_LIMITS[ext], active_settings.max_upload_bytes)
        upload_id = new_id()
        kb_dir = active_settings.upload_dir / kb_id
        kb_dir.mkdir(parents=True, exist_ok=True)
        temp_path = kb_dir / f"{upload_id}.part"
        archive_path = kb_dir / f"archive-{upload_id}{ext}"
        size = 0

        try:
            with temp_path.open("wb") as destination:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    if size > limit:
                        raise HTTPException(
                            status_code=413,
                            detail=(
                                f"文件超过 {limit // (1024 * 1024)} MB 上限，"
                                "未上传成功。请压缩或拆分后重试。"
                            ),
                        )
                    destination.write(chunk)
            if size == 0:
                raise HTTPException(status_code=422, detail="文件为空")
            quota = database.get_workspace_quota(kb["workspace_id"])
            storage_limit = int(quota["storage_bytes"] or 0)
            if storage_limit:
                used = database.get_workspace_storage_bytes(kb["workspace_id"])
                if used + size > storage_limit:
                    raise HTTPException(
                        status_code=413,
                        detail=(
                            "团队存储额度不足：当前已用 "
                            f"{used / (1024 * 1024):.1f} MB，"
                            f"额度 {storage_limit / (1024 * 1024):.1f} MB"
                        ),
                    )

            if ext in ARCHIVE_LIMITS:
                temp_path.replace(archive_path)
                extract_dir = kb_dir / f"extract-{upload_id}"
                job = database.enqueue_job(
                    user_id=user["id"],
                    kind="archive",
                    payload={
                        "archive_path": str(archive_path),
                        "extract_dir": str(extract_dir),
                        "kb_id": kb_id,
                        "user_id": user["id"],
                        "original_name": original_name,
                    },
                )
                database.add_audit_event(
                    user_id=user["id"],
                    action="archive.upload",
                    resource_type="knowledge_base",
                    resource_id=kb_id,
                    metadata={"name": original_name, "job_id": job["id"]},
                )
                return {
                    "archive": {
                        "name": original_name,
                        "status": "queued",
                        "job_id": job["id"],
                    },
                    "documents": [],
                    "skipped": [],
                    "duplicate": False,
                }

            document = prepare_queued_document(
                database=database,
                settings=active_settings,
                kb_id=kb_id,
                user_id=user["id"],
                source_path=temp_path,
                display_name=original_name,
                ext=ext,
            )
            if document["duplicate"]:
                return {**public_document(document), "job_id": None}
            job = database.enqueue_job(
                user_id=user["id"],
                kind="document",
                payload={
                    "document_id": document["id"],
                    "kb_id": kb_id,
                    "user_id": user["id"],
                },
            )
            return {**public_document(document), "job_id": job["id"]}
        except HTTPException:
            temp_path.unlink(missing_ok=True)
            archive_path.unlink(missing_ok=True)
            raise
        except Exception as exc:
            temp_path.unlink(missing_ok=True)
            archive_path.unlink(missing_ok=True)
            raise HTTPException(status_code=500, detail=f"文件处理失败：{exc}") from exc
        finally:
            await file.close()

    @app.delete("/api/knowledge-bases/{kb_id}/documents/{document_id}")
    def delete_document(kb_id: str, document_id: str, user: CurrentUser):
        kb = require_kb(kb_id, user["id"])
        require_edit(kb)
        document = database.get_document(document_id, kb_id)
        if not document:
            raise HTTPException(status_code=404, detail="文件不存在")
        topic_id = document.get("topic_id")
        database.delete_document(document_id)
        database.restore_latest_document_version(kb_id, document["logical_key"])
        database.refresh_topic_after_document_delete(kb_id, topic_id)
        try:
            get_storage(active_settings).delete(document["storage_path"])
        except Exception:
            pass
        database.add_audit_event(
            user_id=user["id"],
            action="document.delete",
            resource_type="document",
            resource_id=document_id,
            metadata={"kb_id": kb_id},
        )
        return {"ok": True}

    @app.post("/api/knowledge-bases/{kb_id}/documents/{document_id}/retry")
    def retry_document(kb_id: str, document_id: str, user: CurrentUser):
        kb = require_kb(kb_id, user["id"])
        require_edit(kb)
        document = database.get_document(document_id, kb_id)
        if not document:
            raise HTTPException(status_code=404, detail="文件不存在")
        if document["status"] not in {"failed", "partially_ready"}:
            raise HTTPException(status_code=409, detail="只有失败或部分成功的文件可以重试")
        database.mark_document_queued(document_id)
        job = database.enqueue_job(
            user_id=user["id"],
            kind="document",
            payload={
                "document_id": document_id,
                "kb_id": kb_id,
                "user_id": user["id"],
            },
        )
        updated = database.get_document(document_id, kb_id) or {}
        return {**public_document(updated), "job_id": job["id"]}

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str, user: CurrentUser):
        job = database.get_job(job_id)
        if not job or job["user_id"] != user["id"]:
            raise HTTPException(status_code=404, detail="任务不存在")
        try:
            result = json.loads(job["result_json"])
        except json.JSONDecodeError:
            result = {}
        return {
            "id": job["id"],
            "kind": job["kind"],
            "status": job["status"],
            "attempts": job["attempts"],
            "error": job["error"],
            "result": result,
            "created_at": job["created_at"],
            "started_at": job["started_at"],
            "finished_at": job["finished_at"],
        }

    @app.post("/api/knowledge-bases/{kb_id}/conversations", status_code=201)
    def create_conversation(
        kb_id: str,
        payload: ConversationCreate,
        user: CurrentUser,
    ):
        require_kb(kb_id, user["id"])
        return database.create_conversation(
            kb_id=kb_id,
            user_id=user["id"],
            title=payload.title.strip(),
        )

    @app.get("/api/knowledge-bases/{kb_id}/conversations")
    def list_conversations(kb_id: str, user: CurrentUser):
        require_kb(kb_id, user["id"])
        return {
            "items": database.list_conversations(kb_id=kb_id, user_id=user["id"])
        }

    @app.get("/api/conversations/recent")
    def list_recent_conversations(user: CurrentUser):
        return {"items": database.list_recent_conversations(user["id"])}

    @app.get("/api/notes")
    def list_notes(user: CurrentUser):
        return {"items": database.list_notes(user["id"])}

    @app.post("/api/notes/from-message", status_code=201)
    def create_note_from_message(
        payload: NoteFromMessageCreate,
        user: CurrentUser,
    ):
        title = payload.title.strip()
        if not title:
            raise HTTPException(status_code=422, detail="笔记标题不能为空")
        note = database.create_note_from_message(
            user_id=user["id"],
            message_id=payload.message_id,
            title=title,
        )
        if not note:
            raise HTTPException(status_code=404, detail="回答不存在或无权访问")
        return note

    @app.delete("/api/notes/{note_id}")
    def delete_note(note_id: str, user: CurrentUser):
        if not database.delete_note(note_id, user["id"]):
            raise HTTPException(status_code=404, detail="笔记不存在")
        return {"ok": True}

    @app.get("/api/conversations/{conversation_id}")
    def get_conversation(conversation_id: str, user: CurrentUser):
        conversation = database.get_conversation(conversation_id, user["id"])
        if not conversation:
            raise HTTPException(status_code=404, detail="会话不存在")
        require_kb(conversation["kb_id"], user["id"])
        return {
            **conversation,
            "messages": database.list_messages(conversation_id),
        }

    @app.delete("/api/conversations/{conversation_id}")
    def delete_conversation(conversation_id: str, user: CurrentUser):
        conversation = database.get_conversation(conversation_id, user["id"])
        if not conversation:
            raise HTTPException(status_code=404, detail="会话不存在")
        database.delete_conversation(conversation_id, user["id"])
        return {"ok": True}

    @app.get("/api/knowledge-bases/{kb_id}/collab-pages")
    def list_collab_pages(kb_id: str, user: CurrentUser):
        require_kb(kb_id, user["id"])
        return {"items": database.list_collab_pages(kb_id)}

    @app.post("/api/knowledge-bases/{kb_id}/collab-pages", status_code=201)
    def create_collab_page(
        kb_id: str,
        payload: CollabPageCreate,
        user: CurrentUser,
    ):
        kb = require_kb(kb_id, user["id"])
        require_edit(kb)
        page = database.create_collab_page(
            kb_id=kb_id,
            user_id=user["id"],
            title=payload.title.strip(),
        )
        database.add_audit_event(
            user_id=user["id"],
            action="collab.page.create",
            resource_type="collab_page",
            resource_id=page["id"],
        )
        return page

    @app.get("/api/collab-pages/{page_id}/token")
    def get_collab_token(page_id: str, request: Request, user: CurrentUser):
        page = database.get_collab_page(page_id)
        if not page:
            raise HTTPException(status_code=404, detail="知识卡不存在")
        kb = require_kb(page["kb_id"], user["id"])
        can_edit = kb["role"] in {"owner", "admin", "editor"}
        expires_at = int(time.time()) + 300
        token = sign_collab_token(
            {
                "page_id": page_id,
                "user_id": user["id"],
                "email": user["email"],
                "can_edit": can_edit,
                "exp": expires_at,
            },
            active_settings.collab_secret,
        )
        if active_settings.collab_ws_url:
            ws_url = active_settings.collab_ws_url
        else:
            scheme = "wss" if request.url.scheme == "https" else "ws"
            ws_url = (
                f"{scheme}://{request.url.hostname}:"
                f"{active_settings.collab_port}/collaboration"
            )
        database.touch_collab_page(page_id)
        return {
            "token": token,
            "ws_url": ws_url,
            "transport": active_settings.collab_transport,
            "can_edit": can_edit,
            "expires_at": expires_at,
            "page": page,
        }

    @app.get("/api/collab-pages/{page_id}/http-state")
    def get_collab_http_state(page_id: str, user: CurrentUser):
        page = database.get_collab_page(page_id)
        if not page:
            raise HTTPException(status_code=404, detail="知识卡不存在")
        kb = require_kb(page["kb_id"], user["id"])
        return {
            "can_edit": kb["role"] in {"owner", "admin", "editor"},
            "items": database.list_collab_updates(page_id),
        }

    @app.post("/api/collab-pages/{page_id}/http-updates", status_code=201)
    def add_collab_http_update(
        page_id: str,
        payload: CollabUpdateRequest,
        user: CurrentUser,
    ):
        page = database.get_collab_page(page_id)
        if not page:
            raise HTTPException(status_code=404, detail="知识卡不存在")
        kb = require_kb(page["kb_id"], user["id"])
        require_edit(kb)
        updated = database.add_collab_update(
            page_id=page_id,
            user_id=user["id"],
            update_data=payload.update,
        )
        return updated

    @app.get("/api/collab-pages/{page_id}/comments")
    def list_collab_comments(page_id: str, user: CurrentUser):
        page = database.get_collab_page(page_id)
        if not page:
            raise HTTPException(status_code=404, detail="知识卡不存在")
        require_kb(page["kb_id"], user["id"])
        return {"items": database.list_collab_comments(page_id)}

    @app.post("/api/collab-pages/{page_id}/comments", status_code=201)
    def create_collab_comment(
        page_id: str,
        payload: CollabCommentCreate,
        user: CurrentUser,
    ):
        page = database.get_collab_page(page_id)
        if not page:
            raise HTTPException(status_code=404, detail="知识卡不存在")
        require_kb(page["kb_id"], user["id"])
        parent_id = payload.parent_id
        if parent_id:
            parent = database.get_collab_comment(parent_id)
            if (
                not parent
                or parent["page_id"] != page_id
                or parent.get("parent_id")
            ):
                raise HTTPException(status_code=422, detail="回复目标无效")
        body = payload.body.strip()
        if not body:
            raise HTTPException(status_code=422, detail="评论内容不能为空")
        comment = database.add_collab_comment(
            page_id=page_id,
            user_id=user["id"],
            author_email=user["email"],
            body=body,
            parent_id=parent_id,
        )
        database.add_audit_event(
            user_id=user["id"],
            action="collab.comment.create",
            resource_type="collab_page",
            resource_id=page_id,
        )
        return comment

    @app.patch("/api/collab-pages/{page_id}/comments/{comment_id}")
    def resolve_collab_comment(
        page_id: str,
        comment_id: str,
        payload: CollabCommentResolve,
        user: CurrentUser,
    ):
        page = database.get_collab_page(page_id)
        comment = database.get_collab_comment(comment_id)
        if not page or not comment or comment["page_id"] != page_id:
            raise HTTPException(status_code=404, detail="评论不存在")
        kb = require_kb(page["kb_id"], user["id"])
        require_edit(kb)
        database.set_collab_comment_resolved(comment_id, payload.resolved)
        return {"ok": True}

    @app.delete("/api/collab-pages/{page_id}/comments/{comment_id}")
    def delete_collab_comment(
        page_id: str,
        comment_id: str,
        user: CurrentUser,
    ):
        page = database.get_collab_page(page_id)
        comment = database.get_collab_comment(comment_id)
        if not page or not comment or comment["page_id"] != page_id:
            raise HTTPException(status_code=404, detail="评论不存在")
        kb = require_kb(page["kb_id"], user["id"])
        if comment["user_id"] != user["id"] and kb["role"] not in {"owner", "admin"}:
            raise HTTPException(status_code=403, detail="没有删除该评论的权限")
        database.delete_collab_comment(comment_id)
        return {"ok": True}

    @app.get("/api/collab-pages/{page_id}/versions")
    def list_collab_versions(page_id: str, user: CurrentUser):
        page = database.get_collab_page(page_id)
        if not page:
            raise HTTPException(status_code=404, detail="知识卡不存在")
        require_kb(page["kb_id"], user["id"])
        return {"items": database.list_collab_versions(page_id)}

    @app.post("/api/collab-pages/{page_id}/versions", status_code=201)
    def create_collab_version(
        page_id: str,
        payload: CollabVersionCreate,
        user: CurrentUser,
    ):
        page = database.get_collab_page(page_id)
        if not page:
            raise HTTPException(status_code=404, detail="知识卡不存在")
        kb = require_kb(page["kb_id"], user["id"])
        require_edit(kb)
        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="版本名称不能为空")
        version = database.create_collab_version(
            page_id=page_id,
            name=name,
            content=payload.content,
            user_id=user["id"],
            author_email=user["email"],
        )
        database.add_audit_event(
            user_id=user["id"],
            action="collab.version.create",
            resource_type="collab_page",
            resource_id=page_id,
        )
        return version

    @app.get("/api/collab-pages/{page_id}/versions/{version_id}")
    def get_collab_version(
        page_id: str,
        version_id: str,
        user: CurrentUser,
    ):
        page = database.get_collab_page(page_id)
        version = database.get_collab_version(version_id)
        if not page or not version or version["page_id"] != page_id:
            raise HTTPException(status_code=404, detail="版本不存在")
        require_kb(page["kb_id"], user["id"])
        return version

    @app.get("/api/collab-pages/{page_id}/knowledge")
    def list_collab_knowledge(page_id: str, user: CurrentUser):
        page = database.get_collab_page(page_id)
        if not page:
            raise HTTPException(status_code=404, detail="知识卡不存在")
        require_kb(page["kb_id"], user["id"])
        return {"items": database.list_collab_knowledge_items(page_id)}

    @app.post("/api/collab-pages/{page_id}/knowledge", status_code=201)
    def attach_collab_knowledge(
        page_id: str,
        payload: CollabKnowledgeAttach,
        user: CurrentUser,
    ):
        page = database.get_collab_page(page_id)
        if not page:
            raise HTTPException(status_code=404, detail="知识卡不存在")
        kb = require_kb(page["kb_id"], user["id"])
        require_edit(kb)
        source_kb = require_kb(payload.source_kb_id, user["id"])
        metadata: dict[str, Any] = {}
        if payload.source_type == "document":
            document = database.get_document_by_id(payload.source_id)
            if not document or document["kb_id"] != source_kb["id"]:
                raise HTTPException(status_code=404, detail="来源资料不存在")
            chunks = database.list_chunks_for_document(document["id"])
            title = document["name"]
            content = "\n\n".join(
                f"【{chunk['location']}】\n{chunk['text']}" for chunk in chunks
            ) or document.get("summary", "")
            metadata = {
                "document_id": document["id"],
                "document_name": document["name"],
                "source_kb_name": source_kb["name"],
                "added_by_email": user["email"],
            }
        else:
            topic = database.get_topic_with_documents(source_kb["id"], payload.source_id)
            if not topic:
                raise HTTPException(status_code=404, detail="来源主题知识卡不存在")
            title = topic["title"]
            sections = []
            document_names = []
            for document in topic["documents"]:
                document_names.append(document["name"])
                chunks = database.list_chunks_for_document(document["id"])
                body = "\n".join(chunk["text"] for chunk in chunks)
                sections.append(f"【{document['name']}】\n{body}")
            content = "\n\n".join(sections) or topic.get("summary", "")
            metadata = {
                "topic_id": topic["id"],
                "documents": document_names,
                "source_kb_name": source_kb["name"],
                "added_by_email": user["email"],
            }
        if len(content) > 2_000_000:
            raise HTTPException(status_code=413, detail="带入内容过大，请选择更小的知识卡")
        item = database.add_collab_knowledge_item(
            page_id=page_id,
            source_kb_id=source_kb["id"],
            source_type=payload.source_type,
            source_id=payload.source_id,
            title=title,
            content=content,
            metadata=metadata,
            user_id=user["id"],
        )
        database.add_audit_event(
            user_id=user["id"],
            action="collab.knowledge.attach",
            resource_type="collab_page",
            resource_id=page_id,
            metadata={
                "source_type": payload.source_type,
                "source_id": payload.source_id,
            },
        )
        try:
            item["metadata"] = json.loads(item.pop("metadata_json", "{}"))
        except json.JSONDecodeError:
            item["metadata"] = {}
        return item

    @app.delete("/api/collab-pages/{page_id}/knowledge/{item_id}")
    def delete_collab_knowledge(
        page_id: str,
        item_id: str,
        user: CurrentUser,
    ):
        page = database.get_collab_page(page_id)
        if not page:
            raise HTTPException(status_code=404, detail="知识卡不存在")
        kb = require_kb(page["kb_id"], user["id"])
        require_edit(kb)
        if not database.delete_collab_knowledge_item(page_id, item_id):
            raise HTTPException(status_code=404, detail="协作资料不存在")
        return {"ok": True}

    @app.post("/api/conversations/{conversation_id}/messages/stream")
    async def stream_message(
        conversation_id: str,
        payload: StreamMessageRequest,
        user: CurrentUser,
    ):
        conversation = database.get_conversation(conversation_id, user["id"])
        if not conversation:
            raise HTTPException(status_code=404, detail="会话不存在")
        kb = require_kb(conversation["kb_id"], user["id"])
        answer_settings = effective_settings(
            database,
            active_settings,
            kb["workspace_id"],
        )
        enforce_question_quota(kb["workspace_id"])
        enforce_qa_rate_limit(user["id"])
        question = payload.question.strip()
        question_hash = hashlib.sha256(question.encode("utf-8")).hexdigest()[:16]
        injected = active_settings.injection_guard_enabled and detect_injection(question)
        if injected:
            database.add_audit_event(
                user_id=user["id"],
                action="qa.injection_detected",
                resource_type="knowledge_base",
                resource_id=kb["id"],
                workspace_id=kb["workspace_id"],
                metadata={"question_hash": question_hash},
            )
        qa_started = time.monotonic()
        history = database.list_recent_messages(
            conversation_id,
            limit=answer_settings.query_history_messages,
        )
        database.add_message(
            conversation_id=conversation_id,
            role="user",
            content=question,
        )
        chunks = database.list_chunks_for_kb(kb["id"])
        context = prepare_answer_context(
            settings=answer_settings,
            chunks=chunks,
            question=question,
            top_k=payload.top_k,
            history=history,
        )
        prompt = resolved_prompt()

        def event(name: str, data: dict[str, Any]) -> str:
            return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

        async def generate():
            evidence = context["evidence"]
            citations = context["citations"]
            retrieval_results = context["retrieval_results"]
            model_evidence = context["model_evidence"]
            generation_history = context["generation_history"]
            context_info = context["context_info"]
            query_plan = context["query_plan"]
            warning = context["warning"]
            if injected:
                warning = "；".join(
                    v for v in (warning, "检测到疑似提示注入，已记录并做安全处理") if v
                )
            parts: list[str] = []
            generated_by = "none"
            model_name = None
            streamed_text = ""
            try:
                yield event(
                    "started",
                    {
                        "conversation_id": conversation_id,
                        "citation_count": len(citations),
                        "retrieval_results": retrieval_results,
                        "citations": citations,
                        "context_info": context_info,
                        "query_plan": query_plan.to_dict(),
                        "warning": warning,
                    },
                )
                if not evidence:
                    answer = "当前知识库中没有找到足够依据回答这个问题。"
                    yield event("delta", {"text": answer})
                    parts.append(answer)
                elif llm_configured(answer_settings):
                    generated_by = "llm"
                    model_name = answer_settings.llm_model
                    try:
                        async for delta in stream_with_llm(
                            settings=answer_settings,
                            question=query_plan.standalone_query,
                            evidence=model_evidence,
                            history=generation_history,
                            system_prompt=prompt["content"],
                        ):
                            parts.append(delta)
                            yield event("delta", {"text": delta})
                    except LlmUnavailable as exc:
                        warning = "；".join(
                            value
                            for value in (
                                warning,
                                f"模型流式调用失败，已降级为本地检索：{exc}",
                            )
                            if value
                        )
                        if not parts:
                            generated_by = "local_extractive_fallback"
                            local_answer = build_local_answer(evidence)
                            for index in range(0, len(local_answer), 48):
                                delta = local_answer[index : index + 48]
                                parts.append(delta)
                                yield event("delta", {"text": delta})
                                await asyncio.sleep(0.01)
                else:
                    generated_by = "local_extractive"
                    local_answer = build_local_answer(evidence)
                    for index in range(0, len(local_answer), 48):
                        delta = local_answer[index : index + 48]
                        parts.append(delta)
                        yield event("delta", {"text": delta})
                        await asyncio.sleep(0.01)

                streamed_text = "".join(parts)
                allowed_source_ids = (
                    {
                        str(item.get("source_id"))
                        for item in model_evidence
                        if item.get("source_id")
                    }
                    if generated_by == "llm"
                    else None
                )
                final_answer, used_citations, citation_info = select_used_citations(
                    streamed_text,
                    citations,
                    evidence,
                    allowed_source_ids=allowed_source_ids,
                )
                if final_answer.startswith(streamed_text) and len(final_answer) > len(streamed_text):
                    suffix = final_answer[len(streamed_text) :]
                    yield event("delta", {"text": suffix})
                elif final_answer != streamed_text:
                    yield event("answer.replace", {"text": final_answer})
                assistant = database.add_message(
                    conversation_id=conversation_id,
                    role="assistant",
                    content=final_answer,
                    generated_by=generated_by,
                    model=model_name,
                    warning=warning or "",
                    citations=used_citations,
                )
                # V1.2：记录问答埋点（延迟、截断、token、prompt 版本）
                # 埋点是尽力而为的辅助能力：即使监控表缺失或写入失败，也不能拖垮已经生成的回答。
                prompt_version = prompt["version"]
                usage = llm_module.last_usage or {}
                latency_ms = int((time.monotonic() - qa_started) * 1000)
                query_id = ""
                try:
                    query_id = database.record_qa_query(
                        user_id=user["id"],
                        kb_id=kb["id"],
                        workspace_id=kb["workspace_id"],
                        question_hash=question_hash,
                        generated_by=generated_by,
                        model=model_name,
                        citation_count=len(used_citations),
                        latency_ms=latency_ms,
                        finish_reason=usage.get("finish_reason", ""),
                        prompt_version=prompt_version,
                        prompt_tokens=int(usage.get("prompt_tokens", 0) or 0),
                        completion_tokens=int(usage.get("completion_tokens", 0) or 0),
                        error_type=(
                            "injection_suspected"
                            if injected
                            else "llm_unavailable" if "降级" in warning else ""
                        ),
                        message_id=assistant["id"],
                    )
                except Exception as telemetry_exc:
                    logging.getLogger("knowledgehub.telemetry").warning(
                        "问答埋点写入失败（不影响回答）：%s", telemetry_exc
                    )
                yield event(
                    "completed",
                    {
                        "message_id": assistant["id"],
                        "query_id": query_id,
                        "answer": final_answer,
                        "expanded_answer": final_answer,
                        "retrieval_results": retrieval_results,
                        "context_info": context_info,
                        "query_plan": query_plan.to_dict(),
                        "generated_by": generated_by,
                        "model": model_name,
                        "warning": warning,
                        "citations": used_citations,
                        "citation_info": citation_info,
                        "finish_reason": usage.get("finish_reason", ""),
                        "prompt_version": prompt_version,
                    },
                )
            except Exception as exc:
                yield event("error", {"message": f"回答生成失败：{exc}"})

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/knowledge-bases/{kb_id}/ask")
    def ask(kb_id: str, payload: AskRequest, user: CurrentUser):
        kb = require_kb(kb_id, user["id"])
        enforce_question_quota(kb["workspace_id"])
        enforce_qa_rate_limit(user["id"])
        chunks = database.list_chunks_for_kb(kb_id)
        answer_settings = effective_settings(
            database,
            active_settings,
            kb["workspace_id"],
        )
        question = payload.question.strip()
        injected = active_settings.injection_guard_enabled and detect_injection(question)
        if injected:
            database.add_audit_event(
                user_id=user["id"],
                action="qa.injection_detected",
                resource_type="knowledge_base",
                resource_id=kb_id,
                workspace_id=kb["workspace_id"],
                metadata={"question_hash": hashlib.sha256(question.encode("utf-8")).hexdigest()[:16]},
            )
        qa_started = time.monotonic()
        prompt = resolved_prompt()
        result = answer_question(
            settings=answer_settings,
            chunks=chunks,
            question=question,
            top_k=payload.top_k,
            system_prompt=prompt["content"],
        )
        latency_ms = int((time.monotonic() - qa_started) * 1000)
        usage = llm_module.last_usage or {}
        # 埋点失败不影响已经生成的回答（监控表可能尚未建好或不可写）。
        try:
            database.record_qa_query(
                user_id=user["id"],
                kb_id=kb_id,
                workspace_id=kb["workspace_id"],
                question_hash=hashlib.sha256(question.encode("utf-8")).hexdigest()[:16],
                generated_by=result["generated_by"],
                model=result.get("model"),
                citation_count=len(result["citations"]),
                latency_ms=latency_ms,
                finish_reason=usage.get("finish_reason", ""),
                prompt_version=resolved_prompt_version(answer_settings, active_settings),
                prompt_tokens=int(usage.get("prompt_tokens", 0) or 0),
                completion_tokens=int(usage.get("completion_tokens", 0) or 0),
                error_type=(
                    "injection_suspected"
                    if injected
                    else "llm_unavailable" if "降级" in result.get("warning", "") else ""
                ),
            )
        except Exception as telemetry_exc:
            logging.getLogger("knowledgehub.telemetry").warning(
                "问答埋点写入失败（不影响回答）：%s", telemetry_exc
            )
        if injected:
            result["warning"] = "；".join(
                v for v in (result.get("warning", ""), "检测到疑似提示注入，已记录并做安全处理") if v
            )
        database.add_audit_event(
            user_id=user["id"],
            action="qa.ask",
            resource_type="knowledge_base",
            resource_id=kb_id,
            metadata={
                "generated_by": result["generated_by"],
                "citation_count": len(result["citations"]),
            },
        )
        return result

    return app


app = create_app()

