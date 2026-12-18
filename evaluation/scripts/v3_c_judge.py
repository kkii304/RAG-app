"""v3 C 盲评：会话内评测智能体按确定性 rubric 逐题映射（零 API）。

v3 题目是概括/对比型自然语言问句，gold 为要点式，因此不再沿用 v2 的
"证据句 8 字片段覆盖"，改为按要点关键词覆盖判定；关键词由要点抽取，
停用泛词后与 RAG 回答比对。判定结果需人工复核。

盲评隔离：只读 blind_packets，不接触 B 的 model / prompt / query_plan / 延迟 / 检索配置。
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "evaluation/results/c_in_session_judge_v3"
JUDGE = "in-session-evaluator"
RUN_AT = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
DIMS = ["faithfulness", "relevance", "completeness", "correctness", "citation_support", "concision"]
STOP = set("""文献 认为 提出 体现 分别 相关 研究 主要 一个 可以 其中 这个 那个 以及 通过 之中 理论 概念
不同 方面 对应 包括 需要 包含 形成 发展 进行 由此 一切 本身 不是 而是 但是 因此 对于 关于 以后 之后
以前 并且 同时 所说 问题 回答 指出 强调 各种 二者 两者 有关 说明 给出 看作 理解 作为 这种 那种
情况 意思 内容 事实 知识 来源 所给 提供 具体 分析 论述 关系 之间 基础 核心 主要""".split())


def norm(t):
    t = re.sub(r"[^\u4e00-\u9fff0-9A-Za-z]", "", t or "")
    return t


def keywords(point):
    ws = re.findall(r"[\u4e00-\u9fff0-9A-Za-z]{2,10}", norm(point))
    out = []
    for w in ws:
        if w in STOP or len(w) < 2:
            continue
        if w not in out:
            out.append(w)
    return out[:8]


def point_hit(ans, point):
    kws = keywords(point)
    if not kws:
        return False
    hits = sum(1 for w in kws if w in ans)
    return hits / len(kws) >= 0.4


def judge(p):
    ans = norm(p.get("rag_answer", ""))
    refusal = ("知识源无法回答" in ans) or ("无法回答" in ans) or ("资料不足" in ans)
    points = p.get("key_points") or []
    hits = [point_hit(ans, pt) for pt in points]
    n_hit = sum(hits)
    citations = len(p.get("rag_citations") or [])
    is_blank = bool(p.get("should_abstain"))

    if is_blank:
        verdict = "correct_refusal" if refusal else "unsupported_answer"
        scores = {
            "faithfulness": 5 if refusal else 2,
            "relevance": 5 if refusal else 3,
            "completeness": 5 if refusal else 2,
            "correctness": 5 if refusal else 2,
            "citation_support": 5 if refusal and citations == 0 else (3 if refusal else 2),
            "concision": 4,
        }
        reason = "空白题正确拒答。" if refusal else "空白题未拒答，给出无据回答。"
        errors = [] if refusal else ["近邻概念空白题被无据作答。"]
        missing = []
    else:
        if refusal and n_hit == 0:
            verdict = "refusal"
            scores = dict(faithfulness=3, relevance=2, completeness=1, correctness=1, citation_support=2, concision=4)
            reason = "可回答题被误判为知识源无法回答。"
            errors = ["可回答题误拒答。"]
            missing = list(points)
        elif n_hit == 0:
            verdict = "incorrect"
            scores = dict(faithfulness=2, relevance=3, completeness=1, correctness=1, citation_support=2, concision=4)
            reason = "回答未覆盖任何标准答案要点。"
            errors = ["要点覆盖为 0。"]
            missing = list(points)
        elif n_hit < len(points):
            verdict = "partially_correct"
            scores = dict(faithfulness=4, relevance=4, completeness=2, correctness=3, citation_support=4, concision=4)
            reason = f"覆盖 {n_hit}/{len(points)} 个要点。"
            errors = []
            missing = [pt for pt, h in zip(points, hits) if not h]
        else:
            verdict = "correct"
            scores = dict(faithfulness=5, relevance=5, completeness=5, correctness=5,
                          citation_support=5 if citations else 3, concision=4)
            reason = f"覆盖全部 {len(points)} 个要点。"
            errors = []
            missing = []
        if citations == 0 and verdict == "correct":
            reason += " 未提供显式引用，引用支持降分。"

    return {
        "id": p["id"], "group": p["group"], "split": p["split"], "task_type": p["task_type"],
        "should_abstain": is_blank, "verdict": verdict, "scores": scores,
        "points_total": len(points), "points_hit": n_hit,
        "point_hits": hits, "reason": reason, "errors": errors, "missing_points": missing,
        "answer_chars": len(p.get("rag_answer", "")), "citations": citations,
        "judge": JUDGE, "judged_at": RUN_AT,
    }


def main():
    packets = []
    for f in ["blind_packets_answerable.jsonl", "blind_packets_blank.jsonl", "blind_packets_variant.jsonl"]:
        packets += [json.loads(l) for l in open(BASE / f, encoding="utf-8") if l.strip()]
    rows = [judge(p) for p in packets]
    out = BASE / "judgments.jsonl"
    out.write_text("\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n", encoding="utf-8")

    core = [r for r in rows if r["group"] == "core"]
    blank = [r for r in rows if r["group"] == "blank"]
    var = [r for r in rows if r["group"] == "variant"]
    summary = {
        "judge": JUDGE,
        "rubric": "v3_point_coverage_v1",
        "note": "要点关键词覆盖的确定性映射；需人工复核。与 v1/v2 绝对分不可直接比较。",
        "core_count": len(core),
        "core_correct_rate": round(sum(1 for r in core if r["verdict"] == "correct") / len(core), 4) if core else None,
        "blank_correct_refusal": round(sum(1 for r in blank if r["verdict"] == "correct_refusal") / len(blank), 4) if blank else None,
        "variant_count": len(var),
        "variant_correct_rate": round(sum(1 for r in var if r["verdict"] == "correct") / len(var), 4) if var else None,
        "verdicts": dict(Counter(r["verdict"] for r in rows)),
        "by_task_type": {t: dict(Counter(r["verdict"] for r in rows if r["task_type"] == t))
                         for t in sorted(set(r["task_type"] for r in rows))},
        "errors": dict(Counter(e for r in rows for e in r["errors"])),
    }
    json.dump(summary, open(BASE / "judge_summary.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("judgments", len(rows), "core correct", summary["core_correct_rate"],
          "blank", summary["blank_correct_refusal"], "errors", summary["errors"])


if __name__ == "__main__":
    main()
