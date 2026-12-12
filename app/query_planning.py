from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Iterable

from .config import Settings
from .llm import LlmUnavailable, generate_chat, llm_configured


QUERY_PLANNER_SYSTEM_PROMPT = """你是知识库检索查询规划器，只负责改写和扩展检索查询。

规则：
1. 根据最近对话将最新问题改写成可独立理解的问题，消解“它、这个、那里、上述”等指代。
2. 保留用户原始意图、实体、时间、范围和限定条件，不得回答问题，不得补充文档中不存在的事实。
3. 生成少量简短扩展查询，用于覆盖同义表达、术语别名和上下位概念。
4. 不改变语言，最新问题是中文时输出中文。
5. 只输出一个 JSON 对象，不要输出 Markdown 或解释。

输出格式：
{"standalone_query":"完整问题","expansions":["扩展查询1","扩展查询2"]}"""


@dataclass(frozen=True)
class QueryPlan:
    original_query: str
    standalone_query: str
    expansions: tuple[str, ...] = ()
    warning: str | None = None

    @property
    def queries(self) -> tuple[str, ...]:
        values = [self.original_query, self.standalone_query, *self.expansions]
        return tuple(_unique_queries(values))

    def to_dict(self) -> dict[str, Any]:
        return {
            "original_query": self.original_query,
            "standalone_query": self.standalone_query,
            "expansions": list(self.expansions),
            "queries": list(self.queries),
            "rewrite_applied": self.standalone_query != self.original_query,
            "warning": self.warning,
        }


def _normalize_query(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    query = re.sub(r"\s+", " ", value).strip().strip("\"'“”‘’")
    if not query or len(query) > 500:
        return None
    return query


def _unique_queries(values: Iterable[str]) -> list[str]:
    unique: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = _normalize_query(value)
        if not normalized:
            continue
        key = normalized.casefold()
        if key in seen:
            continue
        seen.add(key)
        unique.append(normalized)
    return unique


def _history_text(
    history: list[dict[str, Any]] | None,
    max_messages: int,
) -> str:
    if not history:
        return ""
    selected = history[-max(0, min(max_messages, 12)) :]
    lines: list[str] = []
    for message in selected:
        role = message.get("role")
        content = message.get("content")
        if role not in {"user", "assistant"} or not isinstance(content, str):
            continue
        clipped = re.sub(r"\s+", " ", content).strip()[:1200]
        if clipped:
            lines.append(f"{role}: {clipped}")
    return "\n".join(lines)


def _parse_plan_response(content: str) -> dict[str, Any]:
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("模型没有返回 JSON 对象")
    payload = json.loads(text[start : end + 1])
    if not isinstance(payload, dict):
        raise ValueError("查询规划结果不是对象")
    return payload


def build_query_plan(
    *,
    settings: Settings,
    question: str,
    history: list[dict[str, Any]] | None = None,
) -> QueryPlan:
    original = _normalize_query(question)
    if not original:
        original = question.strip()
    if not settings.query_rewrite_enabled or not llm_configured(settings):
        return QueryPlan(original_query=original, standalone_query=original)

    expansion_limit = max(0, min(settings.query_expansion_count, 4))
    history_text = _history_text(history, settings.query_history_messages)
    user_prompt = (
        f"<history>\n{history_text or '无历史对话'}\n</history>\n\n"
        f"<question>{original}</question>\n\n"
        f"请生成 1 个独立问题和最多 {expansion_limit} 个扩展查询。"
    )
    try:
        result = generate_chat(
            settings=settings,
            messages=[
                {"role": "system", "content": QUERY_PLANNER_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.0,
            max_tokens=320,
        )
        payload = _parse_plan_response(result.answer)
    except (LlmUnavailable, ValueError, json.JSONDecodeError) as exc:
        return QueryPlan(
            original_query=original,
            standalone_query=original,
            warning=f"查询改写失败，已使用原问题：{exc}",
        )

    standalone = _normalize_query(payload.get("standalone_query")) or original
    raw_expansions = payload.get("expansions")
    if isinstance(raw_expansions, str):
        raw_expansions = [raw_expansions]
    if not isinstance(raw_expansions, list):
        raw_expansions = []
    base_queries = {original.casefold(), standalone.casefold()}
    candidate_expansions = [
        normalized
        for value in raw_expansions
        if (normalized := _normalize_query(value))
        and normalized.casefold() not in base_queries
    ]
    expansions = _unique_queries(
        candidate_expansions
    )[:expansion_limit]
    return QueryPlan(
        original_query=original,
        standalone_query=standalone,
        expansions=tuple(expansions),
    )
