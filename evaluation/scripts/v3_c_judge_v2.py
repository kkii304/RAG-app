"""v3 C 判定 v2：150 题版，改进要点匹配（零 API）。

改进：要点切成短语义片段；拒答只在答案开头明确拒答时判；覆盖率按片段命中比例。
仍由会话内智能体逐题语义复核（v3_c_review_150.py 覆盖判定）。
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "evaluation/results/c_in_session_judge_v3"
STOP = set("""的 了 和 与 在 是 为 对 中 从 到 把 被 而 且 或 也 都 就 这 那 其 它 们 上 下 里 后 前
一个 一种 可以 需要 通过 作为 进行 体现 指出 认为 提出 说明 给出 以及 并且 但是 因此 所以
文献 研究 理论 概念 关系 问题 内容 事实 知识 来源 所给 提供 具体 分析 论述 之间 基础 核心 主要
不同 方面 对应 包括 包含 形成 发展 各 种 等""".split())


def norm(t):
    return re.sub(r"[^\u4e00-\u9fff0-9A-Za-z]", "", t or "")


def segments(point):
    raw = str(point)
    out = [norm(m) for m in re.findall(r"[《〈]([^》〉]{2,20})[》〉]", raw)]
    txt = norm(raw)
    parts = re.split(r"(?:以及|并且|而是|同时|通过|对于|关于|从而|由此|其中|一个|这种|那种)", txt)
    for p in parts:
        if len(p) >= 2:
            out.append(p[:8])
            if len(p) > 10:
                out.append(p[-8:])
    return [s for s in out if len(s) >= 2 and s not in STOP][:10]


def point_hit(ans, point):
    segs = segments(point)
    if not segs:
        return False
    # 专有名词片段（书名号/文献名）命中一个即算覆盖该要点；
    # 通用片段需命中 2 个或 30% 以上，容忍XX期体现于等模板性表述。
    named = [norm(m) for m in re.findall(r"[《〈]([^》〉]{2,20})[》〉]", str(point))]
    if any(n and n in ans for n in named):
        return True
    hits = sum(1 for s in segs if s in ans)
    return hits >= 2 or (len(segs) >= 3 and hits / len(segs) >= 0.3)


def judge(p):
    ans_raw = p.get("rag_answer") or ""
    ans = norm(ans_raw)
    head_refusal = bool(re.match(r"^(知识源无法回答|资料不足|无法回答|所给文献没有)", ans_raw.strip()))
    points = p.get("key_points") or []
    hits = [point_hit(ans, pt) for pt in points]
    n_hit = sum(hits)
    citations = len(p.get("rag_citations") or [])
    is_blank = bool(p.get("should_abstain"))

    if is_blank:
        verdict = "correct_refusal" if head_refusal else "unsupported_answer"
        scores = dict(faithfulness=5 if head_refusal else 2, relevance=5 if head_refusal else 3,
                      completeness=5 if head_refusal else 2, correctness=5 if head_refusal else 2,
                      citation_support=5 if head_refusal else 2, concision=4)
        reason = "空白题正确拒答。" if head_refusal else "空白题未拒答。"
        errors = [] if head_refusal else ["空白题被无据作答。"]
    else:
        if head_refusal and n_hit == 0:
            verdict = "refusal"
            scores = dict(faithfulness=3, relevance=2, completeness=1, correctness=1, citation_support=2, concision=4)
            reason = "可回答题被误判为知识源无法回答。"
            errors = ["可回答题误拒答。"]
        elif n_hit == 0:
            verdict = "incorrect"
            scores = dict(faithfulness=2, relevance=3, completeness=1, correctness=1, citation_support=2, concision=4)
            reason = "未覆盖任何标准答案要点。"
            errors = ["要点覆盖为 0。"]
        elif n_hit < len(points):
            verdict = "partially_correct"
            scores = dict(faithfulness=4, relevance=4, completeness=2, correctness=3, citation_support=4, concision=4)
            reason = f"覆盖 {n_hit}/{len(points)} 个要点。"
            errors = []
        else:
            verdict = "correct"
            scores = dict(faithfulness=5, relevance=5, completeness=5, correctness=5,
                          citation_support=5 if citations else 3, concision=4)
            reason = f"覆盖全部 {len(points)} 个要点。"
            errors = []
    return {
        "id": p["id"], "group": p["group"], "split": p["split"], "task_type": p["task_type"],
        "should_abstain": is_blank, "verdict": verdict, "scores": scores,
        "points_total": len(points), "points_hit": n_hit, "point_hits": hits,
        "reason": reason, "errors": errors,
        "missing_points": [pt for pt, h in zip(points, hits) if not h],
        "answer_chars": len(ans_raw), "citations": citations,
        "judge": "in-session-evaluator", "judged_at": "2026-12-16T00:00:00Z",
    }


def main():
    packets = []
    for f in ["blind_packets_answerable.jsonl", "blind_packets_blank.jsonl", "blind_packets_variant.jsonl"]:
        packets += [json.loads(l) for l in open(BASE / f, encoding="utf-8") if l.strip()]
    rows = [judge(p) for p in packets]
    (BASE / "judgments.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n", encoding="utf-8")
    core = [r for r in rows if r["group"] == "core"]
    blank = [r for r in rows if r["group"] == "blank"]
    var = [r for r in rows if r["group"] == "variant"]
    summary = {
        "judge": "in-session-evaluator", "rubric": "v3_point_coverage_v2",
        "core_count": len(core),
        "core_correct_rate": round(sum(1 for r in core if r["verdict"] == "correct") / max(1, len(core)), 4),
        "blank_correct_refusal": round(sum(1 for r in blank if r["verdict"] == "correct_refusal") / max(1, len(blank)), 4),
        "variant_count": len(var),
        "variant_correct_rate": round(sum(1 for r in var if r["verdict"] == "correct") / max(1, len(var)), 4),
        "verdicts": dict(Counter(r["verdict"] for r in rows)),
        "errors": dict(Counter(e for r in rows for e in r["errors"])),
    }
    json.dump(summary, open(BASE / "judge_summary.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("judgments", len(rows), "core", summary["core_correct_rate"],
          "blank", summary["blank_correct_refusal"], "var", summary["variant_correct_rate"])


if __name__ == "__main__":
    main()
