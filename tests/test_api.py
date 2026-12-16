from __future__ import annotations

from io import BytesIO
from pathlib import Path
import subprocess
import time
import zipfile
import json
from dataclasses import replace
from urllib.parse import urlparse, parse_qs

from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from openpyxl import Workbook
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfWriter
from pptx import Presentation
from fastapi.testclient import TestClient as ApiClient

from app.config import Settings
from app.main import create_app, resolve_client_ip
from app.model_config import effective_settings


def wait_job(client, job_id: str, timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/api/jobs/{job_id}")
        assert response.status_code == 200
        job = response.json()
        if job["status"] in {"succeeded", "failed"}:
            return job
        time.sleep(0.05)
    raise AssertionError(f"Job did not finish: {job_id}")


def wait_document(client, kb_id: str, document_id: str, timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = client.get(f"/api/knowledge-bases/{kb_id}/documents").json()["items"]
        document = next((item for item in items if item["id"] == document_id), None)
        if document and document["status"] in {"ready", "failed"}:
            return document
        time.sleep(0.05)
    raise AssertionError(f"Document did not finish: {document_id}")


def _docx_bytes(text: str) -> bytes:
    document = DocxDocument()
    document.add_paragraph(text)
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def test_health_and_public_config(client: TestClient):
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["checks"] == {"database": "ok", "worker": "ok"}

    config = client.get("/api/config")
    assert config.status_code == 200
    assert config.json()["llm_configured"] is False
    assert ".pdf" in config.json()["supported_extensions"]


def test_trusted_proxy_client_ip(settings: Settings):
    from starlette.requests import Request

    trusted = replace(settings, trusted_proxy_headers=True)
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/auth/login",
            "headers": [
                (b"cf-connecting-ip", b"203.0.113.7"),
                (b"x-forwarded-for", b"198.51.100.2"),
            ],
            "client": ("127.0.0.1", 12345),
        }
    )
    assert resolve_client_ip(request, trusted) == "203.0.113.7"
    assert resolve_client_ip(request, settings) == "127.0.0.1"


def test_register_login_and_logout(client: TestClient):
    register = client.post(
        "/api/auth/register",
        json={"email": "User@Example.com", "password": "password123"},
    )
    assert register.status_code == 201
    assert register.json()["user"]["email"] == "user@example.com"

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "user@example.com"

    logout = client.post("/api/auth/logout")
    assert logout.status_code == 200
    assert client.get("/api/auth/me").status_code == 401

    bad_login = client.post(
        "/api/auth/login",
        json={"email": "user@example.com", "password": "wrong-password"},
    )
    assert bad_login.status_code == 401

    login = client.post(
        "/api/auth/login",
        json={"email": "user@example.com", "password": "password123"},
    )
    assert login.status_code == 200


def test_delete_account_removes_personal_data(client: TestClient):
    client.post(
        "/api/auth/register",
        json={"email": "delete-me@example.com", "password": "password123"},
    )
    denied = client.request(
        "DELETE",
        "/api/account",
        json={"confirmation": "delete"},
    )
    assert denied.status_code == 422

    deleted = client.request(
        "DELETE",
        "/api/account",
        json={"confirmation": "DELETE"},
    )
    assert deleted.status_code == 200
    assert deleted.json()["ok"] is True
    assert client.get("/api/auth/me").status_code == 401


def test_delete_account_is_blocked_for_shared_team_owner(client: TestClient):
    client.post(
        "/api/auth/register",
        json={"email": "team-owner-delete@example.com", "password": "password123"},
    )
    client.post("/api/workspaces", json={"name": "需要保留的团队"})
    deleted = client.request(
        "DELETE",
        "/api/account",
        json={"confirmation": "DELETE"},
    )
    assert deleted.status_code == 409
    assert "共享团队" in deleted.json()["detail"]


def test_register_creates_personal_workspace_and_default_kb(registered_client: TestClient):
    workspaces = registered_client.get("/api/workspaces")
    assert workspaces.status_code == 200
    assert len(workspaces.json()["items"]) == 1
    assert workspaces.json()["items"][0]["is_personal"] == 1

    kbs = registered_client.get("/api/knowledge-bases")
    assert kbs.status_code == 200
    assert kbs.json()["items"][0]["name"] == "我的知识库"


def test_text_upload_retrieval_and_citation(
    registered_client: TestClient,
    default_kb: dict,
):
    content = (
        "项目代号：星河。\n"
        "项目发布日期是 2027 年 3 月 15 日。\n"
        "负责人是林晓。\n"
        "本项目的目标是建立一个可追溯的私有知识库。"
    )
    upload = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={"file": ("项目说明.txt", content.encode("utf-8"), "text/plain")},
    )
    assert upload.status_code == 202
    queued = upload.json()
    document = wait_document(registered_client, default_kb["id"], queued["id"])
    assert document["status"] == "ready"
    assert document["chunk_count"] >= 1
    content_response = registered_client.get(
        f"/api/documents/{document['id']}/content"
    )
    assert content_response.status_code == 200
    assert "2027 年 3 月 15 日" in content_response.text

    answer = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/ask",
        json={"question": "项目什么时候发布？负责人是谁？", "top_k": 5},
    )
    assert answer.status_code == 200
    result = answer.json()
    assert result["generated_by"] == "local_extractive"
    assert "2027 年 3 月 15 日" in result["answer"]
    assert "【检索原文】" in result["answer"]
    assert "【模型补充回答】" in result["answer"]
    assert "2027 年 3 月 15 日" in result["retrieval_results"][0]["text"]
    assert result["citations"]
    assert result["citations"][0]["document_name"] == "项目说明.txt"
    assert result["citations"][0]["location"] == "全文"


def test_topic_card_is_removed_and_can_be_deleted_manually(
    registered_client: TestClient,
    default_kb: dict,
):
    upload = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={"file": ("旧知识卡.txt", b"topic lifecycle", "text/plain")},
    )
    document = wait_document(
        registered_client,
        default_kb["id"],
        upload.json()["id"],
    )
    topics = registered_client.get(
        f"/api/knowledge-bases/{default_kb['id']}/topics"
    ).json()["items"]
    assert topics
    topic_id = topics[0]["id"]
    detail = registered_client.get(
        f"/api/knowledge-bases/{default_kb['id']}/topics/{topic_id}"
    )
    assert detail.status_code == 200
    assert detail.json()["documents"][0]["id"] == document["id"]

    deleted = registered_client.delete(
        f"/api/knowledge-bases/{default_kb['id']}/documents/{document['id']}"
    )
    assert deleted.status_code == 200
    assert registered_client.get(
        f"/api/knowledge-bases/{default_kb['id']}/topics"
    ).json()["items"] == []

    second = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={"file": ("主题删除.txt", b"delete card only", "text/plain")},
    )
    wait_document(registered_client, default_kb["id"], second.json()["id"])
    second_topic = registered_client.get(
        f"/api/knowledge-bases/{default_kb['id']}/topics"
    ).json()["items"][0]
    removed = registered_client.delete(
        f"/api/knowledge-bases/{default_kb['id']}/topics/{second_topic['id']}"
    )
    assert removed.status_code == 200
    assert registered_client.get(
        f"/api/knowledge-bases/{default_kb['id']}/topics"
    ).json()["items"] == []


def test_persistent_conversation_and_streaming_answer(
    registered_client: TestClient,
    default_kb: dict,
):
    upload = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={
            "file": (
                "流式测试.txt",
                "流式回答的发布日期是 2027 年 5 月 20 日。".encode(),
                "text/plain",
            )
        },
    )
    wait_document(registered_client, default_kb["id"], upload.json()["id"])
    conversation = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/conversations",
        json={"title": "发布日期"},
    )
    assert conversation.status_code == 201
    conversation_id = conversation.json()["id"]

    with registered_client.stream(
        "POST",
        f"/api/conversations/{conversation_id}/messages/stream",
        json={"question": "什么时候发布？", "top_k": 5},
    ) as response:
        assert response.status_code == 200
        body = "".join(response.iter_text())
    assert "event: started" in body
    assert "event: delta" in body
    assert "event: completed" in body
    assert "2027 年 5 月 20 日" in body
    assert "retrieval_results" in body
    assert "query_plan" in body

    stored = registered_client.get(f"/api/conversations/{conversation_id}")
    assert stored.status_code == 200
    messages = stored.json()["messages"]
    assert len(messages) == 2
    assert messages[0]["role"] == "user"
    assert messages[1]["role"] == "assistant"
    assert messages[1]["citations"]

    note = registered_client.post(
        "/api/notes/from-message",
        json={"message_id": messages[1]["id"], "title": "发布日期笔记"},
    )
    assert note.status_code == 201
    assert note.json()["content"] == messages[1]["content"]
    notes = registered_client.get("/api/notes").json()["items"]
    assert notes[0]["title"] == "发布日期笔记"
    assert registered_client.delete(
        f"/api/notes/{note.json()['id']}"
    ).status_code == 200

    items = registered_client.get(
        f"/api/knowledge-bases/{default_kb['id']}/conversations"
    ).json()["items"]
    assert items[0]["question_count"] == 1
    recent = registered_client.get("/api/conversations/recent").json()["items"]
    assert recent[0]["id"] == conversation_id
    assert recent[0]["kb_name"] == default_kb["name"]


def test_collab_page_token_for_editor_and_viewer(
    settings,
):
    app = create_app(settings)
    with ApiClient(app) as owner:
        member = ApiClient(app)
        owner.post(
            "/api/auth/register",
            json={"email": "collab-owner@example.com", "password": "password123"},
        )
        member.post(
            "/api/auth/register",
            json={"email": "collab-viewer@example.com", "password": "password123"},
        )
        workspace = owner.post("/api/workspaces", json={"name": "协同团队"}).json()
        member_id = member.get("/api/auth/me").json()["user"]["id"]
        owner.post(
            f"/api/workspaces/{workspace['id']}/members",
            json={"email": "collab-viewer@example.com", "role": "viewer"},
        )
        viewer_invite = next(
            item["id"]
            for item in member.get("/api/invitations/inbox").json()["items"]
            if item["workspace_id"] == workspace["id"]
        )
        assert member.post(f"/api/invitations/{viewer_invite}/accept").status_code == 200
        owner.put(
            f"/api/knowledge-bases/{workspace['default_kb_id']}/access",
            json={
                "access_mode": "restricted",
                "members": [{"user_id": member_id, "role": "viewer"}],
            },
        )
        page = owner.post(
            f"/api/knowledge-bases/{workspace['default_kb_id']}/collab-pages",
            json={"title": "共同整理"},
        )
        assert page.status_code == 201
        owner_token = owner.get(f"/api/collab-pages/{page.json()['id']}/token")
        viewer_token = member.get(f"/api/collab-pages/{page.json()['id']}/token")
        assert owner_token.status_code == 200
        assert owner_token.json()["can_edit"] is True
        assert owner_token.json()["ws_url"].startswith("ws://")
        assert owner_token.json()["transport"] == "websocket"
        assert viewer_token.status_code == 200
        assert viewer_token.json()["can_edit"] is False
        update = owner.post(
            f"/api/collab-pages/{page.json()['id']}/http-updates",
            json={"update": "AQID"},
        )
        assert update.status_code == 201
        viewer_denied = member.post(
            f"/api/collab-pages/{page.json()['id']}/http-updates",
            json={"update": "BAUG"},
        )
        assert viewer_denied.status_code == 403
        state = member.get(f"/api/collab-pages/{page.json()['id']}/http-state")
        assert state.status_code == 200
        assert state.json()["can_edit"] is False
        assert state.json()["items"][0]["update_data"] == "AQID"

        comment = member.post(
            f"/api/collab-pages/{page.json()['id']}/comments",
            json={"body": "请补充数据来源"},
        )
        assert comment.status_code == 201
        owner_comments = owner.get(
            f"/api/collab-pages/{page.json()['id']}/comments"
        )
        assert owner_comments.status_code == 200
        assert owner_comments.json()["items"][0]["body"] == "请补充数据来源"
        reply = owner.post(
            f"/api/collab-pages/{page.json()['id']}/comments",
            json={"body": "补充来源链接", "parent_id": comment.json()["id"]},
        )
        assert reply.status_code == 201
        assert reply.json()["parent_id"] == comment.json()["id"]
        viewer_resolve = member.patch(
            f"/api/collab-pages/{page.json()['id']}/comments/{comment.json()['id']}",
            json={"resolved": True},
        )
        assert viewer_resolve.status_code == 403
        resolved = owner.patch(
            f"/api/collab-pages/{page.json()['id']}/comments/{comment.json()['id']}",
            json={"resolved": True},
        )
        assert resolved.status_code == 200
        assert owner.get(
            f"/api/collab-pages/{page.json()['id']}/comments"
        ).json()["items"][0]["resolved_at"]

        version = owner.post(
            f"/api/collab-pages/{page.json()['id']}/versions",
            json={"name": "评审后定稿", "content": "知识卡最终内容"},
        )
        assert version.status_code == 201
        versions = member.get(
            f"/api/collab-pages/{page.json()['id']}/versions"
        )
        assert versions.status_code == 200
        assert versions.json()["items"][0]["name"] == "评审后定稿"
        assert "content" not in versions.json()["items"][0]
        version_detail = member.get(
            f"/api/collab-pages/{page.json()['id']}/versions/{version.json()['id']}"
        )
        assert version_detail.status_code == 200
        assert version_detail.json()["content"] == "知识卡最终内容"
        viewer_version = member.post(
            f"/api/collab-pages/{page.json()['id']}/versions",
            json={"name": "无权限版本", "content": "不允许"},
        )
        assert viewer_version.status_code == 403

        upload = owner.post(
            f"/api/knowledge-bases/{workspace['default_kb_id']}/documents",
            files={
                "file": (
                    "共享资料.txt",
                    "RAG 共享知识卡要求协作者看到完整资料。".encode(),
                    "text/plain",
                )
            },
        )
        document = wait_document(
            owner,
            workspace["default_kb_id"],
            upload.json()["id"],
        )
        attached = owner.post(
            f"/api/collab-pages/{page.json()['id']}/knowledge",
            json={
                "source_kb_id": workspace["default_kb_id"],
                "source_type": "document",
                "source_id": document["id"],
            },
        )
        assert attached.status_code == 201
        shared = member.get(
            f"/api/collab-pages/{page.json()['id']}/knowledge"
        )
        assert shared.status_code == 200
        assert "完整资料" in shared.json()["items"][0]["content"]
        viewer_delete = member.delete(
            f"/api/collab-pages/{page.json()['id']}/knowledge/{attached.json()['id']}"
        )
        assert viewer_delete.status_code == 403


def test_workspace_model_config_is_encrypted_and_effective(settings):
    app = create_app(settings)
    with ApiClient(app) as client:
        client.post(
            "/api/auth/register",
            json={"email": "admin-model@example.com", "password": "password123"},
        )
        workspace = client.post("/api/workspaces", json={"name": "模型管理团队"}).json()
        saved = client.put(
            f"/api/workspaces/{workspace['id']}/admin/models",
            json={
                "llm_base_url": "https://llm.example.com/v1",
                "llm_model": "test-chat",
                "llm_api_key": "super-secret-key",
                "embedding_base_url": "https://embed.example.com/v1",
                "embedding_model": "test-embedding",
                "embedding_api_key": "embedding-secret",
            },
        )
        assert saved.status_code == 200
        status = client.get(f"/api/workspaces/{workspace['id']}/admin/models")
        assert status.status_code == 200
        data = status.json()
        assert data["llm_configured"] is True
        assert data["has_llm_api_key"] is True
        assert "super-secret-key" not in status.text

        config = app.state.db.get_workspace_model_config(workspace["id"])
        assert "super-secret-key" not in config["llm_api_key_encrypted"]
        effective = effective_settings(app.state.db, settings, workspace["id"])
        assert effective.llm_api_key == "super-secret-key"
        assert effective.embedding_model == "test-embedding"

        cleared = client.put(
            f"/api/workspaces/{workspace['id']}/admin/models",
            json={
                "llm_base_url": "https://llm.example.com/v1",
                "llm_model": "test-chat",
                "llm_api_key": None,
                "clear_llm_api_key": True,
                "embedding_base_url": "https://embed.example.com/v1",
                "embedding_model": "test-embedding",
                "embedding_api_key": None,
                "clear_embedding_api_key": True,
            },
        )
        assert cleared.status_code == 200
        cleared_status = client.get(
            f"/api/workspaces/{workspace['id']}/admin/models"
        ).json()
        assert cleared_status["llm_configured"] is False
        assert cleared_status["has_llm_api_key"] is False
        assert cleared_status["embedding_configured"] is False


def test_personal_workspace_can_configure_models(settings):
    app = create_app(settings)
    with ApiClient(app) as client:
        client.post(
            "/api/auth/register",
            json={"email": "personal-model@example.com", "password": "password123"},
        )
        workspace = client.get("/api/workspaces").json()["items"][0]
        saved = client.put(
            f"/api/workspaces/{workspace['id']}/admin/models",
            json={
                "llm_base_url": "https://api.example.com/v1",
                "llm_model": "personal-model",
                "llm_api_key": "personal-secret",
                "embedding_base_url": "",
                "embedding_model": "",
                "embedding_api_key": None,
            },
        )
        assert saved.status_code == 200
        config = client.get(
            f"/api/workspaces/{workspace['id']}/admin/models"
        )
        assert config.status_code == 200
        assert config.json()["llm_configured"] is True
        assert config.json()["llm_model"] == "personal-model"
        test_without_reachable_model = client.post(
            f"/api/workspaces/{workspace['id']}/admin/models/test"
        )
        assert test_without_reachable_model.status_code in {502, 504}


def test_workspace_question_and_storage_quotas(settings):
    app = create_app(settings)
    with ApiClient(app) as client:
        client.post(
            "/api/auth/register",
            json={"email": "quota-owner@example.com", "password": "password123"},
        )
        workspace = client.post(
            "/api/workspaces",
            json={"name": "额度团队"},
        ).json()
        quota = client.put(
            f"/api/workspaces/{workspace['id']}/admin/quota",
            json={"monthly_questions": 1, "storage_bytes": 5},
        )
        assert quota.status_code == 200
        assert quota.json()["monthly_questions"] == 1

        first_upload = client.post(
            f"/api/knowledge-bases/{workspace['default_kb_id']}/documents",
            files={"file": ("first.txt", b"1234", "text/plain")},
        )
        assert first_upload.status_code == 202
        wait_document(client, workspace["default_kb_id"], first_upload.json()["id"])
        second_upload = client.post(
            f"/api/knowledge-bases/{workspace['default_kb_id']}/documents",
            files={"file": ("second.txt", b"56", "text/plain")},
        )
        assert second_upload.status_code == 413

        first_question = client.post(
            f"/api/knowledge-bases/{workspace['default_kb_id']}/ask",
            json={"question": "第一问", "top_k": 3},
        )
        assert first_question.status_code == 200
        second_question = client.post(
            f"/api/knowledge-bases/{workspace['default_kb_id']}/ask",
            json={"question": "第二问", "top_k": 3},
        )
        assert second_question.status_code == 429
        status = client.get(
            f"/api/workspaces/{workspace['id']}/admin/quota"
        ).json()
        assert status["questions_used"] == 1
        assert status["storage_used_bytes"] == 4


def test_email_verification_and_password_reset(settings):
    verify_settings = replace(settings, require_email_verification=True)
    app = create_app(verify_settings)
    with ApiClient(app) as client:
        registered = client.post(
            "/api/auth/register",
            json={"email": "verify@example.com", "password": "old-password"},
        )
        assert registered.status_code == 201
        assert registered.json()["verification_required"] is True
        assert client.get("/api/auth/me").status_code == 401

        outbox = verify_settings.data_dir / "dev_outbox.jsonl"
        first_message = json.loads(
            [line for line in outbox.read_text(encoding="utf-8").splitlines() if line][-1]
        )
        verify_token = parse_qs(urlparse(first_message["text"].splitlines()[1]).query)["token"][0]
        verify = client.get("/api/auth/email/verify", params={"token": verify_token})
        assert verify.status_code == 200

        login = client.post(
            "/api/auth/login",
            json={"email": "verify@example.com", "password": "old-password"},
        )
        assert login.status_code == 200

        reset_request = client.post(
            "/api/auth/password/reset/request",
            json={"email": "verify@example.com"},
        )
        assert reset_request.status_code == 200
        reset_message = json.loads(
            [line for line in outbox.read_text(encoding="utf-8").splitlines() if line][-1]
        )
        reset_token = parse_qs(urlparse(reset_message["text"].splitlines()[1]).query)["token"][0]
        reset = client.post(
            "/api/auth/password/reset",
            json={"token": reset_token, "password": "new-password"},
        )
        assert reset.status_code == 200
        assert client.post(
            "/api/auth/login",
            json={"email": "verify@example.com", "password": "old-password"},
        ).status_code == 401
        assert client.post(
            "/api/auth/login",
            json={"email": "verify@example.com", "password": "new-password"},
        ).status_code == 200


def test_phone_code_login_creates_and_reuses_account(client: TestClient):
    sent = client.post(
        "/api/auth/phone/send",
        json={"phone": "+8613800000000", "purpose": "login"},
    )
    assert sent.status_code == 200
    code = sent.json()["debug_code"]
    verified = client.post(
        "/api/auth/phone/verify",
        json={"phone": "+8613800000000", "code": code, "purpose": "login"},
    )
    assert verified.status_code == 200
    assert verified.json()["user"]["phone"] == "+8613800000000"
    assert verified.json()["user"]["email"] is None
    assert client.get("/api/workspaces").status_code == 200
    assert client.post(
        "/api/auth/phone/verify",
        json={"phone": "+8613800000000", "code": code, "purpose": "login"},
    ).status_code == 401
    client.post("/api/auth/logout")

    resent = client.post(
        "/api/auth/phone/send",
        json={"phone": "+8613800000000", "purpose": "login"},
    )
    second = client.post(
        "/api/auth/phone/verify",
        json={
            "phone": "+8613800000000",
            "code": resent.json()["debug_code"],
            "purpose": "login",
        },
    )
    assert second.status_code == 200
    workspaces = client.get("/api/workspaces").json()["items"]
    assert len(workspaces) == 1


def test_docx_upload(registered_client: TestClient, default_kb: dict):
    doc = DocxDocument()
    doc.add_heading("考试范围", level=1)
    doc.add_paragraph("考试重点包括检索增强生成、引用验证和权限隔离。")
    buffer = BytesIO()
    doc.save(buffer)

    upload = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={
            "file": (
                "课程资料.docx",
                buffer.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert upload.status_code == 202
    uploaded = upload.json()
    assert wait_document(registered_client, default_kb["id"], uploaded["id"])["status"] == "ready"

    answer = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/ask",
        json={"question": "考试重点是什么？"},
    )
    assert answer.status_code == 200
    assert "检索增强生成" in answer.json()["answer"]


def test_pptx_upload_and_slide_citation(
    registered_client: TestClient,
    default_kb: dict,
):
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    slide.shapes.title.text = "发布计划"
    slide.placeholders[1].text = "产品将在六月发布，先进行小范围公测。"
    buffer = BytesIO()
    presentation.save(buffer)

    upload = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={
            "file": (
                "发布计划.pptx",
                buffer.getvalue(),
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            )
        },
    )
    assert upload.status_code == 202
    uploaded = upload.json()
    assert wait_document(registered_client, default_kb["id"], uploaded["id"])["status"] == "ready"

    answer = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/ask",
        json={"question": "产品什么时候公测？"},
    )
    assert answer.status_code == 200
    assert answer.json()["citations"][0]["location"] == "第 1 页幻灯片"


def test_xlsx_upload_and_sheet_citation(
    registered_client: TestClient,
    default_kb: dict,
):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "预算"
    sheet.append(["项目", "预算"])
    sheet.append(["知识库", 120000])
    buffer = BytesIO()
    workbook.save(buffer)

    upload = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={
            "file": (
                "预算.xlsx",
                buffer.getvalue(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert upload.status_code == 202
    uploaded = upload.json()
    assert wait_document(registered_client, default_kb["id"], uploaded["id"])["status"] == "ready"

    answer = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/ask",
        json={"question": "知识库预算多少？"},
    )
    assert answer.status_code == 200
    assert "120000" in answer.json()["answer"]
    assert "工作表 预算" in answer.json()["citations"][0]["location"]


def test_blank_pdf_is_marked_as_needs_ocr(
    registered_client: TestClient,
    default_kb: dict,
):
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    buffer = BytesIO()
    writer.write(buffer)
    upload = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={"file": ("扫描件.pdf", buffer.getvalue(), "application/pdf")},
    )
    assert upload.status_code == 202
    uploaded = upload.json()
    failed = wait_document(registered_client, default_kb["id"], uploaded["id"])
    assert failed["status"] == "failed"
    assert "OCR" in failed["error"]


def test_image_ocr_upload(registered_client: TestClient, default_kb: dict):
    image = Image.new("RGB", (1000, 280), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 42)
    draw.text((40, 65), "课程考试安排在六月十日。", font=font, fill="black")
    buffer = BytesIO()
    image.save(buffer, format="PNG")

    upload = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={"file": ("课程通知.png", buffer.getvalue(), "image/png")},
    )
    assert upload.status_code == 202
    uploaded = upload.json()
    image_document = wait_document(registered_client, default_kb["id"], uploaded["id"])
    assert image_document["status"] == "ready"
    assert "OCR" in image_document["warnings"][0]

    answer = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/ask",
        json={"question": "考试安排在哪一天？"},
    )
    assert answer.status_code == 200
    assert "六月十日" in answer.json()["answer"]
    assert "OCR" in answer.json()["citations"][0]["location"]


def test_scanned_pdf_uses_ocr(registered_client: TestClient, default_kb: dict):
    image = Image.new("RGB", (1000, 280), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 42)
    draw.text((40, 65), "项目负责人是林晓。", font=font, fill="black")
    buffer = BytesIO()
    image.save(buffer, format="PDF")

    upload = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={"file": ("扫描文件.pdf", buffer.getvalue(), "application/pdf")},
    )
    assert upload.status_code == 202
    uploaded = upload.json()
    assert wait_document(registered_client, default_kb["id"], uploaded["id"])["status"] == "ready"
    answer = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/ask",
        json={"question": "项目负责人是谁？"},
    )
    assert answer.status_code == 200
    assert "林晓" in answer.json()["answer"]


def test_zip_is_extracted_and_each_supported_file_is_indexed(
    registered_client: TestClient,
    default_kb: dict,
):
    archive_buffer = BytesIO()
    with zipfile.ZipFile(archive_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("资料/课程笔记.txt", "课程考试安排在六月十日。")
        archive.writestr("资料/不支持的程序.exe", b"not executable")
        archive.writestr("资料/另一个压缩包.zip", b"nested")

    upload = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={"file": ("课程资料.zip", archive_buffer.getvalue(), "application/zip")},
    )
    assert upload.status_code == 202
    result = upload.json()
    job = wait_job(registered_client, result["archive"]["job_id"])
    assert job["status"] == "succeeded"
    assert len(job["result"]["document_ids"]) == 1
    assert len(job["result"]["skipped"]) == 2
    documents = registered_client.get(
        f"/api/knowledge-bases/{default_kb['id']}/documents"
    ).json()["items"]
    assert documents[0]["name"] == "资料/课程笔记.txt"
    assert documents[0]["status"] == "ready"

    answer = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/ask",
        json={"question": "课程考试什么时候？"},
    )
    assert answer.status_code == 200
    assert "六月十日" in answer.json()["answer"]


def test_zip_path_traversal_is_rejected(
    registered_client: TestClient,
    default_kb: dict,
):
    archive_buffer = BytesIO()
    with zipfile.ZipFile(archive_buffer, "w") as archive:
        archive.writestr("../../escaped.txt", "unsafe")

    upload = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={"file": ("unsafe.zip", archive_buffer.getvalue(), "application/zip")},
    )
    assert upload.status_code == 202
    job = wait_job(registered_client, upload.json()["archive"]["job_id"])
    assert job["status"] == "failed"
    assert "不安全路径" in job["error"]


def test_7z_archive_is_extracted(
    registered_client: TestClient,
    default_kb: dict,
    tmp_path: Path,
):
    note = tmp_path / "7z资料.txt"
    note.write_text("7Z 压缩包中的项目代号是晨星。", encoding="utf-8")
    archive_path = tmp_path / "资料.7z"
    seven_zip = Path(__file__).resolve().parents[1] / "tools" / "7zr.exe"
    assert seven_zip.exists()
    result = subprocess.run(
        [str(seven_zip), "a", str(archive_path), note.name],
        cwd=tmp_path,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0

    upload = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={"file": ("资料.7z", archive_path.read_bytes(), "application/x-7z-compressed")},
    )
    assert upload.status_code == 202
    job = wait_job(registered_client, upload.json()["archive"]["job_id"])
    assert job["status"] == "succeeded"
    answer = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/ask",
        json={"question": "项目代号是什么？"},
    )
    assert answer.status_code == 200
    assert "晨星" in answer.json()["answer"]


def test_invalid_rar_is_rejected(
    registered_client: TestClient,
    default_kb: dict,
):
    upload = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={"file": ("资料.rar", b"not-a-real-rar", "application/vnd.rar")},
    )
    assert upload.status_code == 202
    job = wait_job(registered_client, upload.json()["archive"]["job_id"])
    assert job["status"] == "failed"
    assert "archive" in job["error"].lower()


def test_duplicate_upload_is_not_stored_twice(
    registered_client: TestClient,
    default_kb: dict,
):
    content = "重复资料内容的哈希测试。"
    first = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={"file": ("a.txt", content.encode(), "text/plain")},
    )
    second = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={"file": ("b.txt", content.encode(), "text/plain")},
    )
    assert first.status_code == 202
    assert second.status_code == 202
    assert second.json()["duplicate"] is True
    assert second.json()["id"] == first.json()["id"]
    wait_document(registered_client, default_kb["id"], first.json()["id"])

    docs = registered_client.get(f"/api/knowledge-bases/{default_kb['id']}/documents")
    assert len(docs.json()["items"]) == 1


def test_same_name_upload_creates_new_current_version(
    registered_client: TestClient,
    default_kb: dict,
):
    first = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={"file": ("项目说明.txt", "项目代号是旧版星河。".encode(), "text/plain")},
    )
    second = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={"file": ("项目说明.txt", "项目代号是新版晨星。".encode(), "text/plain")},
    )
    assert first.status_code == 202
    assert second.status_code == 202
    assert second.json()["version_number"] == 2
    assert "storage_path" not in second.json()
    assert "sha256" not in second.json()
    version_two = wait_document(registered_client, default_kb["id"], second.json()["id"])
    assert version_two["is_current"] is True

    documents = registered_client.get(
        f"/api/knowledge-bases/{default_kb['id']}/documents"
    ).json()["items"]
    assert len(documents) == 2
    assert documents[0]["version_count"] == 2

    answer = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/ask",
        json={"question": "项目代号是什么？"},
    ).json()
    assert "晨星" in answer["answer"]
    assert "旧版星河" not in answer["answer"]

    deleted = registered_client.delete(
        f"/api/knowledge-bases/{default_kb['id']}/documents/{second.json()['id']}"
    )
    assert deleted.status_code == 200
    answer = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/ask",
        json={"question": "项目代号是什么？"},
    ).json()
    assert "旧版星河" in answer["answer"]


def test_same_title_formats_are_grouped_into_one_topic(
    registered_client: TestClient,
    default_kb: dict,
):
    first = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={
            "file": (
                "项目计划.docx",
                _docx_bytes("项目计划目标是完成知识库发布，负责人是林晓。"),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    slide.shapes.title.text = "项目计划"
    slide.placeholders[1].text = "里程碑包括开发、测试和灰度发布。"
    ppt_buffer = BytesIO()
    presentation.save(ppt_buffer)
    second = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={
            "file": (
                "项目计划.pptx",
                ppt_buffer.getvalue(),
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            )
        },
    )
    assert first.status_code == 202
    assert second.status_code == 202
    wait_document(registered_client, default_kb["id"], first.json()["id"])
    wait_document(registered_client, default_kb["id"], second.json()["id"])

    topics = registered_client.get(
        f"/api/knowledge-bases/{default_kb['id']}/topics"
    ).json()["items"]
    assert len(topics) == 1
    assert topics[0]["title"] == "项目计划"
    assert topics[0]["document_count"] == 2
    assert topics[0]["tags"]


def test_topic_card_reports_conflicting_versions(
    registered_client: TestClient,
    default_kb: dict,
):
    first = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={
            "file": (
                "2025年差旅管理办法.txt",
                "一线城市住宿标准为每人每晚不超过500元。".encode(),
                "text/plain",
            )
        },
    )
    second = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={
            "file": (
                "2026年差旅管理办法.txt",
                "一线城市住宿标准为每人每晚不超过650元。".encode(),
                "text/plain",
            )
        },
    )
    wait_document(registered_client, default_kb["id"], first.json()["id"])
    wait_document(registered_client, default_kb["id"], second.json()["id"])

    topics = registered_client.get(
        f"/api/knowledge-bases/{default_kb['id']}/topics"
    ).json()["items"]
    travel_topic = next(item for item in topics if "差旅管理办法" in item["title"])
    assert travel_topic["document_count"] == 2
    assert travel_topic["conflicts"]


def test_failed_document_can_be_retried(
    registered_client: TestClient,
    default_kb: dict,
    settings,
):
    upload = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={"file": ("可重试.docx", b"broken-docx", "application/octet-stream")},
    )
    assert upload.status_code == 202
    queued = upload.json()
    failed = wait_document(registered_client, default_kb["id"], queued["id"])
    assert failed["status"] == "failed"

    stored_path = (
        settings.upload_dir / "documents" / default_kb["id"] / f"{failed['id']}.docx"
    )
    document = DocxDocument()
    document.add_paragraph("重试后成功解析，项目截止日期是十一月二十日。")
    document.save(stored_path)

    retry = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents/{failed['id']}/retry"
    )
    assert retry.status_code == 200
    assert retry.json()["status"] == "queued"
    retried = wait_document(registered_client, default_kb["id"], failed["id"])
    assert retried["status"] == "ready"
    assert retried["is_current"] is True

    answer = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/ask",
        json={"question": "项目截止日期是什么？"},
    ).json()
    assert "十一月二十日" in answer["answer"]


def test_unsupported_file_is_rejected(
    registered_client: TestClient,
    default_kb: dict,
):
    response = registered_client.post(
        f"/api/knowledge-bases/{default_kb['id']}/documents",
        files={"file": ("malware.exe", b"not executable", "application/octet-stream")},
    )
    assert response.status_code == 415


def test_user_data_isolation(client: TestClient):
    client.post(
        "/api/auth/register",
        json={"email": "first@example.com", "password": "password123"},
    )
    first_kb = client.get("/api/knowledge-bases").json()["items"][0]
    client.post("/api/auth/logout")

    client.post(
        "/api/auth/register",
        json={"email": "second@example.com", "password": "password123"},
    )
    assert client.get(f"/api/knowledge-bases/{first_kb['id']}/documents").status_code == 404
    assert (
        client.post(
            f"/api/knowledge-bases/{first_kb['id']}/ask",
            json={"question": "任何问题"},
        ).status_code
        == 404
    )


def test_unauthenticated_access_is_rejected(client: TestClient):
    assert client.get("/api/knowledge-bases").status_code == 401
    assert client.get("/api/workspaces").status_code == 401


def test_team_workspace_roles_and_member_management(settings):
    app = create_app(settings)
    with ApiClient(app) as owner:
        member = ApiClient(app)
        assert owner.post(
            "/api/auth/register",
            json={"email": "owner@example.com", "password": "password123"},
        ).status_code == 201
        assert member.post(
            "/api/auth/register",
            json={"email": "member@example.com", "password": "password123"},
        ).status_code == 201

        created = owner.post("/api/workspaces", json={"name": "研发团队"})
        assert created.status_code == 201
        workspace = created.json()
        assert workspace["role"] == "owner"

        invite = owner.post(
            f"/api/workspaces/{workspace['id']}/members",
            json={"email": "member@example.com", "role": "viewer"},
        )
        assert invite.status_code == 200
        # 已注册成员也必须先收到邀请并主动接受，不能单方面直接加入。
        assert invite.json()["status"] == "invited"
        assert not any(
            item["email"] == "member@example.com"
            for item in owner.get(
                f"/api/workspaces/{workspace['id']}/members"
            ).json()["items"]
        )
        inbox = member.get("/api/invitations/inbox").json()["items"]
        pending_id = next(
            item["id"]
            for item in inbox
            if item["workspace_id"] == workspace["id"]
        )
        accepted = member.post(f"/api/invitations/{pending_id}/accept")
        assert accepted.status_code == 200
        sent = owner.get("/api/invitations/sent").json()["items"]
        assert any(
            item["id"] == pending_id and item["status"] == "accepted"
            for item in sent
        )
        overview = owner.get(f"/api/workspaces/{workspace['id']}/admin/overview")
        assert overview.status_code == 200
        assert overview.json()["members"] == 2
        assert overview.json()["knowledge_bases"] == 1
        audit = owner.get(f"/api/workspaces/{workspace['id']}/admin/audit")
        assert audit.status_code == 200
        assert audit.json()["items"]
        assert member.get(
            f"/api/workspaces/{workspace['id']}/admin/overview"
        ).status_code == 403

        member_id = next(
            item["user_id"]
            for item in owner.get(
                f"/api/workspaces/{workspace['id']}/members"
            ).json()["items"]
            if item["email"] == "member@example.com"
        )
        restricted = owner.put(
            f"/api/knowledge-bases/{workspace['default_kb_id']}/access",
            json={"access_mode": "restricted", "members": []},
        )
        assert restricted.status_code == 200
        assert member.get(
            f"/api/knowledge-bases/{workspace['default_kb_id']}/documents"
        ).status_code == 404
        granted = owner.put(
            f"/api/knowledge-bases/{workspace['default_kb_id']}/access",
            json={
                "access_mode": "restricted",
                "members": [{"user_id": member_id, "role": "viewer"}],
            },
        )
        assert granted.status_code == 200

        member_workspaces = member.get("/api/workspaces").json()["items"]
        assert any(item["id"] == workspace["id"] for item in member_workspaces)
        member_kbs = member.get("/api/knowledge-bases").json()["items"]
        team_kb = next(item for item in member_kbs if item["workspace_id"] == workspace["id"])

        denied_upload = member.post(
            f"/api/knowledge-bases/{team_kb['id']}/documents",
            files={"file": ("禁止上传.txt", b"viewer", "text/plain")},
        )
        assert denied_upload.status_code == 403
        denied_invite = member.post(
            f"/api/workspaces/{workspace['id']}/members",
            json={"email": "other@example.com", "role": "viewer"},
        )
        assert denied_invite.status_code == 403

        promoted = owner.patch(
            f"/api/workspaces/{workspace['id']}/members/{member_id}",
            json={"role": "editor"},
        )
        assert promoted.status_code == 200
        denied_after_workspace_promotion = member.post(
            f"/api/knowledge-bases/{team_kb['id']}/documents",
            files={"file": ("仍需授权.txt", b"viewer", "text/plain")},
        )
        assert denied_after_workspace_promotion.status_code == 403
        kb_granted = owner.put(
            f"/api/knowledge-bases/{team_kb['id']}/access",
            json={
                "access_mode": "restricted",
                "members": [{"user_id": member_id, "role": "editor"}],
            },
        )
        assert kb_granted.status_code == 200

        allowed_upload = member.post(
            f"/api/knowledge-bases/{team_kb['id']}/documents",
            files={"file": ("团队资料.txt", "团队共享内容".encode(), "text/plain")},
        )
        assert allowed_upload.status_code == 202
        assert wait_document(
            member,
            team_kb["id"],
            allowed_upload.json()["id"],
        )["status"] == "ready"

        removed = owner.delete(f"/api/workspaces/{workspace['id']}/members/{member_id}")
        assert removed.status_code == 200
        assert member.get(
            f"/api/knowledge-bases/{team_kb['id']}/documents"
        ).status_code == 404


def test_personal_workspace_cannot_invite_members(registered_client: TestClient):
    workspace = registered_client.get("/api/workspaces").json()["items"][0]
    response = registered_client.get(f"/api/workspaces/{workspace['id']}/members")
    assert response.status_code == 409


def test_unregistered_invitation_auto_accepts_after_registration(settings):
    app = create_app(settings)
    with ApiClient(app) as owner:
        invited = ApiClient(app)
        owner.post(
            "/api/auth/register",
            json={"email": "invite-owner@example.com", "password": "password123"},
        )
        workspace = owner.post(
            "/api/workspaces",
            json={"name": "待邀请团队"},
        ).json()
        result = owner.post(
            f"/api/workspaces/{workspace['id']}/members",
            json={"email": "future-member@example.com", "role": "editor"},
        )
        assert result.status_code == 200
        assert result.json()["status"] == "invited"
        invitation_token = parse_qs(
            urlparse(result.json()["invitation_url"]).query
        )["token"][0]
        pending = owner.get(
            f"/api/workspaces/{workspace['id']}/members"
        ).json()["invitations"]
        assert pending[0]["email"] == "future-member@example.com"

        registered = invited.post(
            "/api/auth/register",
            json={"email": "future-member@example.com", "password": "password123"},
        )
        assert registered.status_code == 201
        invited_workspaces = invited.get("/api/workspaces").json()["items"]
        invited_workspace = next(
            item for item in invited_workspaces if item["id"] == workspace["id"]
        )
        assert invited_workspace["role"] == "editor"
        assert owner.get(
            f"/api/workspaces/{workspace['id']}/members"
        ).json()["invitations"] == []
        accepted_again = invited.post(
            "/api/invitations/accept",
            json={"token": invitation_token},
        )
        assert accepted_again.status_code == 200
        assert accepted_again.json()["workspace_id"] == workspace["id"]

        second = owner.post(
            f"/api/workspaces/{workspace['id']}/members",
            json={"email": "revoke-me@example.com", "role": "viewer"},
        )
        assert second.status_code == 200
        invitations = owner.get(
            f"/api/workspaces/{workspace['id']}/members"
        ).json()["invitations"]
        revoked = owner.delete(
            f"/api/workspaces/{workspace['id']}/invitations/{invitations[0]['id']}"
        )
        assert revoked.status_code == 200

