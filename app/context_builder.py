from __future__ import annotations

import re
from typing import Any

from .config import Settings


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
