from __future__ import annotations

import io
import urllib.error
from dataclasses import replace

import pytest

from app.answering import normalize_answer_text
from app.llm import LlmUnavailable, generate_with_llm


def test_provider_errors_redact_api_keys(settings, monkeypatch):
    secret = "super-secret-key"
    configured = replace(
        settings,
        llm_base_url="https://llm.example.com/v1",
        llm_model="test-model",
        llm_api_key=secret,
    )

    def fail(*args, **kwargs):
        raise urllib.error.HTTPError(
            "https://llm.example.com/v1/chat/completions",
            401,
            "Unauthorized",
            {},
            io.BytesIO(
                (
                    f"invalid key {secret}; "
                    "Authorization: Bearer sk-TEST-PLACEHOLDER-NOTREAL"
                ).encode()
            ),
        )

    monkeypatch.setattr("urllib.request.urlopen", fail)
    with pytest.raises(LlmUnavailable) as exc_info:
        generate_with_llm(
            settings=configured,
            question="test",
            evidence=[
                {
                    "document_name": "test.txt",
                    "location": "全文",
                    "text": "evidence",
                }
            ],
        )
    message = str(exc_info.value)
    assert secret not in message
    assert "sk-TEST-PLACEHOLDER-NOTREAL" not in message
    assert "[REDACTED]" in message


def test_answer_format_removes_markdown_bullets():
    formatted = normalize_answer_text(
        "# 结论\n\n- 第一点\n- 第二点\n\n**模型补充**：完整说明。"
    )
    assert "（1）第一点" in formatted
    assert "（2）第二点" in formatted
    assert "#" not in formatted
    assert "**" not in formatted
