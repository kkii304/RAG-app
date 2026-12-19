from __future__ import annotations

import base64
import hashlib
import os
from dataclasses import replace
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from .config import Settings
from .db import Database


def _fernet(settings: Settings) -> Fernet:
    if settings.model_encryption_key:
        digest = hashlib.sha256(
            settings.model_encryption_key.encode("utf-8")
        ).digest()
        return Fernet(base64.urlsafe_b64encode(digest))
    path = settings.data_dir / ".model_secret"
    if path.exists():
        key = path.read_bytes()
    else:
        key = base64.urlsafe_b64encode(os.urandom(32))
        path.write_bytes(key)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return Fernet(key)


def encrypt_secret(value: str, settings: Settings) -> str:
    if not value:
        return ""
    return _fernet(settings).encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_secret(value: str, settings: Settings) -> str:
    if not value:
        return ""
    try:
        return _fernet(settings).decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return ""


def effective_settings(
    database: Database,
    settings: Settings,
    workspace_id: str,
) -> Settings:
    # V1.3：平台开关关闭时，清空服务端平台 Key，迫使用户自己配置
    if not settings.platform_llm_enabled:
        settings = replace(settings, llm_api_key="")
    config = database.get_workspace_model_config(workspace_id)
    if not config:
        return settings
    llm_key = decrypt_secret(config["llm_api_key_encrypted"], settings)
    embedding_key = decrypt_secret(config["embedding_api_key_encrypted"], settings)
    workspace_llm_override = bool(
        config.get("llm_base_url")
        or config.get("llm_model")
        or config.get("llm_api_key_encrypted")
    )
    workspace_embedding_override = bool(
        config.get("embedding_base_url")
        or config.get("embedding_model")
        or config.get("embedding_api_key_encrypted")
    )
    return replace(
        settings,
        llm_base_url=(config["llm_base_url"] or settings.llm_base_url).rstrip("/"),
        llm_model=config["llm_model"] or settings.llm_model,
        llm_api_key=(
            llm_key
            if workspace_llm_override
            else settings.llm_api_key
        ),
        embedding_base_url=(
            config["embedding_base_url"] or settings.embedding_base_url
        ).rstrip("/"),
        embedding_model=config["embedding_model"] or settings.embedding_model,
        embedding_api_key=(
            embedding_key
            if workspace_embedding_override
            else settings.embedding_api_key
        ),
        embedding_backend=(
            "api"
            if workspace_embedding_override
            else settings.embedding_backend
        ),
    )
