from __future__ import annotations

import re
from typing import Any

from .config import Settings


def select_generation_history(
    history: list[dict[str, Any]] | None,
    settings: Settings,
) -> list[dict[str, str]]:
    if not history:
        return []
    message_limit = max(0, min(settings.generation_history_messages, 12))
    budget = max(0, settings.generation_history_max_chars)
    selected: list[dict[str, str]] = []
    remaining = budget
    for message in reversed(history[-message_limit:]):
        role = message.get("role")
        content = message.get("content")
        if role not in {"user", "assistant"} or not isinstance(content, str):
            continue
        text = re.sub(r"\s+", " ", content).strip()
        if not text or remaining <= 0:
            continue
        text = text[-remaining:]
        selected.append({"role": role, "content": text})
        remaining -= len(text)
    selected.reverse()
    return selected


def _context_key(item: dict[str, Any], text: str) -> tuple[str, str]:
    document_id = str(item.get("document_id") or "")
    normalized = re.sub(r"\s+", " ", text).strip()
    return document_id, normalized


def build_llm_context(
    evidence: list[dict[str, Any]],
    settings: Settings,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    total_budget = max(500, settings.context_max_chars)
    item_budget = max(200, settings.context_item_max_chars)
    blocks: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    used_chars = 0
    expanded = 0
    for index, item in enumerate(evidence, start=1):
        child_text = str(item.get("text") or "").strip()
        parent_text = str(item.get("parent_text") or "").strip()
        use_parent = (
            settings.context_expand_parent
            and len(parent_text) >= len(child_text)
        )
        text = parent_text if use_parent else child_text
        text = text[:item_budget].strip()
        if not text:
            continue
        key = _context_key(item, text)
        if key in seen:
            continue
        remaining = total_budget - used_chars
        if remaining <= 0:
            break
        text = text[:remaining]
        block = dict(item)
        block["source_id"] = f"S{index}"
        block["context_text"] = text
        blocks.append(block)
        seen.add(key)
        used_chars += len(text)
        if use_parent:
            expanded += 1
    return blocks, {
        "source_count": len(blocks),
        "total_chars": used_chars,
        "parent_expanded_count": expanded,
        "max_chars": total_budget,
    }
