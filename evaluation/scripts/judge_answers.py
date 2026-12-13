from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_SETTINGS
from app.db import Database
from app.llm import generate_chat
from app.model_config import effective_settings


JUDGE_PROMPT = """你是严格、保守的 RAG 答案评测员。你的任务是拿“标准答案”检查“RAG回答”。

注意：
1. 表述不同但语义相同，应判为正确。
2. RAG回答包含标准答案之外的正确补充，不应算事实错误，但可能降低简洁性。
3. RAG回答与标准答案关键事实矛盾、核心问题答非所问、或者重要结论缺失，应判为错误或部分正确。
4. groundedness 检查 RAG回答是否主要由提供的检索原文支持。
5. citation_support 检查关键事实后的 [S数字] 是否确实支持该事实，不得因为编号存在就判为有效。
6. 不要因为回答更长就自动扣正确性，但应单独评价简洁性。

只输出一个 JSON 对象，不要输出 Markdown，不要输出推理过程。格式：
{
  "verdict": "correct|partially_correct|incorrect|refusal",
  "correctness": 0,
  "completeness": 0,
  "groundedness": 0,
  "citation_support": 0,
  "concision": 0,
  "critical_errors": ["..."],
  "missing_points": ["..."],
  "unsupported_additions": ["..."],
  "reason": "一句话说明"
}

各分数范围为 0 到 5。correctness、groundedness 和 citation_support 最重要。
"""


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def parse_json_object(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("Judge did not return a JSON object")
    value = json.loads(cleaned[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("Judge response is not a JSON object")
    allowed_verdicts = {
        "correct",
        "partially_correct",
        "incorrect",
        "refusal",
    }
    if value.get("verdict") not in allowed_verdicts:
        raise ValueError(f"Invalid verdict: {value.get('verdict')}")
    for key in (
        "correctness",
        "completeness",
        "groundedness",
        "citation_support",
        "concision",
    ):
        score = value.get(key)
        if not isinstance(score, (int, float)) or not 0 <= score <= 5:
            raise ValueError(f"Invalid score {key}: {score}")
        value[key] = float(score)
    for key in (
        "critical_errors",
        "missing_points",
        "unsupported_additions",
    ):
        if not isinstance(value.get(key), list):
            raise ValueError(f"{key} must be a list")
    return value


def build_user_prompt(query: dict[str, Any]) -> str:
    evidence = str(query.get("rag_full_response") or "")[:20_000]
    return (
        f"问题：\n{query['question']}\n\n"
        f"标准答案：\n{query['gold_answer']}\n\n"
        f"RAG回答：\n{query.get('rag_generated_answer', '')}\n\n"
        f"检索原文与引用：\n{evidence}\n"
    )


def mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def main() -> int:
    parser = argparse.ArgumentParser(description="使用已配置模型评测 RAG 答案")
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--workspace-id", required=True)
    args = parser.parse_args()

    run_dir = args.run_dir.resolve()
    queries = load_jsonl(run_dir / "per_query.jsonl")
    settings = effective_settings(
        Database(DEFAULT_SETTINGS.db_path),
        DEFAULT_SETTINGS,
        args.workspace_id,
    )
    settings = replace(settings, llm_timeout_seconds=120)
    if not (settings.llm_api_key and settings.llm_model and settings.llm_base_url):
        raise RuntimeError("工作区没有可用的 LLM 配置")

    judgments: list[dict[str, Any]] = []
    errors: list[str] = []
    for query in queries:
        last_error: Exception | None = None
        for _attempt in range(2):
            try:
                result = generate_chat(
                    settings=settings,
                    messages=[
                        {"role": "system", "content": JUDGE_PROMPT},
                        {"role": "user", "content": build_user_prompt(query)},
                    ],
                    temperature=0.0,
                    max_tokens=1_200,
                )
                judgment = parse_json_object(result.answer)
                judgments.append(
                    {
                        "id": query["id"],
                        "question": query["question"],
                        "model": result.model,
                        **judgment,
                    }
                )
                last_error = None
                break
            except Exception as exc:
                last_error = exc
        if last_error is not None:
            errors.append(f"{query['id']}: {last_error}")

    verdicts = Counter(item["verdict"] for item in judgments)
    summary = {
        "run_dir": str(run_dir),
        "judge_model": settings.llm_model,
        "query_count": len(queries),
        "judged_count": len(judgments),
        "verdicts": dict(sorted(verdicts.items())),
        "correct_rate": round(
            verdicts["correct"] / len(queries) if queries else 0.0,
            4,
        ),
        "non_incorrect_rate": round(
            (
                verdicts["correct"] + verdicts["partially_correct"]
            )
            / len(queries)
            if queries
            else 0.0,
            4,
        ),
        "correctness_avg": round(
            mean([item["correctness"] for item in judgments]),
            4,
        ),
        "completeness_avg": round(
            mean([item["completeness"] for item in judgments]),
            4,
        ),
        "groundedness_avg": round(
            mean([item["groundedness"] for item in judgments]),
            4,
        ),
        "citation_support_avg": round(
            mean([item["citation_support"] for item in judgments]),
            4,
        ),
        "concision_avg": round(
            mean([item["concision"] for item in judgments]),
            4,
        ),
        "errors": errors,
        "disclaimer": (
            "这是同一模型家族的 LLM-as-judge 结果，不是人工金标准。"
            "正式发布前应人工复核 incorrect/partially_correct 样本。"
        ),
    }
    (run_dir / "judgments.jsonl").write_text(
        "\n".join(
            json.dumps(item, ensure_ascii=False, separators=(",", ":"))
            for item in judgments
        )
        + "\n",
        encoding="utf-8",
    )
    (run_dir / "judge_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
