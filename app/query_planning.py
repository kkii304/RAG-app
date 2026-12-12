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

DOMAIN_EXPANSIONS = {
    "负责人": ("项目经理",),
    "住宿标准": ("住宿费上限", "住宿限额"),
    "报销": ("费用报销", "报销单"),
    "权限": ("访问控制", "授权范围"),
    "阻塞项": ("风险项", "待解决问题"),
    "压缩格式": ("压缩包格式", "支持的文件类型"),
    "发布时间": ("发布日期", "上线时间"),
    "复盘": ("事故复盘", "回顾分析"),
    "依据不足": ("没有找到足够依据", "证据不足"),
    "模型调用": ("LLM 调用", "大模型调用"),
    "OCR": ("文字识别", "光学字符识别"),
}


@dataclass(frozen=True)
class QueryPlan:
    original_query: str
    standalone_query: str
    expansions: tuple[str, ...] = ()
    warning: str | None = None
    method: str = "none"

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
            "method": self.method,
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


def _last_user_query(history: list[dict[str, Any]] | None) -> str | None:
    for message in reversed(history or []):
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            normalized = _normalize_query(content)
            if normalized:
                return normalized
    return None


def _local_standalone_query(
    question: str,
    history: list[dict[str, Any]] | None,
) -> str:
    if not re.search(
        r"它|这|那|该[项条个]|上述|其|同一|原来|刚才|前面",
        question,
    ):
        return question
    previous = _last_user_query(history)
    if not previous or previous == question:
        return question
    return f"{previous}；{question}"


def _clean_subquery(value: str) -> str:
    query = re.sub(
        r"^(?:请问|那么|那|以及|还有|和|与)\s*",
        "",
        value.strip(),
    )
    query = re.sub(
        r"(?:分别)?(?:是什么|是多少|怎么规定|如何|有哪些|为多少|呢|吗|？|\?)+$",
        "",
        query,
    )
    return query.strip(" ，,；;、")


def _compound_expansions(question: str) -> list[str]:
    has_parallel_signal = bool(
        re.search(r"分别|各自|以及|还有|、|；|;|，|,", question)
    )
    has_multi_item_signal = bool(re.search(r"有哪些|哪几个|分别是", question))
    if not has_parallel_signal and not (
        has_multi_item_signal and re.search(r"和|与", question)
    ):
        return []
    parts = re.split(r"分别|各自|以及|还有|、|；|;|，|,|和|与", question)
    cleaned = [_clean_subquery(part) for part in parts]
    return _unique_queries(
        part
        for part in cleaned
        if len(part) >= 4 and part != question
    )[:4]


def _domain_expansions(question: str) -> list[str]:
    queries: list[str] = []
    for term, alternatives in DOMAIN_EXPANSIONS.items():
        if term.lower() not in question.lower():
            continue
        pattern = re.compile(re.escape(term), flags=re.IGNORECASE)
        queries.extend(pattern.sub(alternative, question, count=1) for alternative in alternatives)
    return _unique_queries(query for query in queries if query != question)[:4]


def _local_expansions(
    question: str,
    *,
    domain_enabled: bool,
) -> list[str]:
    return _unique_queries(
        [
            *_compound_expansions(question),
            *(_domain_expansions(question) if domain_enabled else []),
        ]
    )[:4]


def _local_plan(
    original: str,
    history: list[dict[str, Any]] | None,
    settings: Settings,
) -> QueryPlan:
    standalone = _local_standalone_query(original, history)
    expansions = _local_expansions(
        original,
        domain_enabled=settings.query_domain_expansion_enabled,
    )
    changed = standalone != original or bool(expansions)
    return QueryPlan(
        original_query=original,
        standalone_query=standalone,
        expansions=tuple(expansions),
        method="local" if changed else "none",
    )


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
    if not settings.query_rewrite_enabled:
        return QueryPlan(
            original_query=original,
            standalone_query=original,
        )
    if not llm_configured(settings):
        return _local_plan(original, history, settings)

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
        fallback = _local_plan(original, history, settings)
        return QueryPlan(
            original_query=fallback.original_query,
            standalone_query=fallback.standalone_query,
            expansions=fallback.expansions,
            warning=f"查询改写失败，已使用本地查询规划：{exc}",
            method=fallback.method,
        )

    standalone = _normalize_query(payload.get("standalone_query")) or original
    raw_expansions = payload.get("expansions")
    if isinstance(raw_expansions, str):
        raw_expansions = [raw_expansions]
    if not isinstance(raw_expansions, list):
        raw_expansions = []
    base_queries = {original.casefold(), standalone.casefold()}
    candidate_expansions = [
        *_local_expansions(
            original,
            domain_enabled=settings.query_domain_expansion_enabled,
        ),
        *(
            normalized
            for value in raw_expansions
            if (normalized := _normalize_query(value))
            and normalized.casefold() not in base_queries
        ),
    ]
    expansions = _unique_queries(
        candidate_expansions
    )[:expansion_limit]
    return QueryPlan(
        original_query=original,
        standalone_query=standalone,
        expansions=tuple(expansions),
        method="llm",
    )
