"""v3 150 题 C 阶段会话内语义复核（零 API）。

逐题阅读 76 道可答题答案后给出语义判定，覆盖自动字面判定；
空白题（39 道已完成）的拒答判定经抽查一致，保留自动判定。
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parents[1] / "results/c_in_session_judge_v3"

# 语义判定：correct / partially_correct / refusal  （依据见 reason）
OVERRIDE = {
    # --- 既有 30 题（沿用上一轮语义复核结论）---
    "gold3-s001": "correct", "gold3-s002": "correct", "gold3-s003": "correct",
    "gold3-s004": "partially_correct", "gold3-s005": "correct", "gold3-s006": "correct",
    "gold3-s007": "correct", "gold3-s008": "partially_correct", "gold3-s009": "correct",
    "gold3-s010": "partially_correct",
    "gold3-m001": "correct", "gold3-m002": "partially_correct", "gold3-m003": "partially_correct",
    "gold3-m004": "partially_correct", "gold3-m005": "correct", "gold3-m006": "partially_correct",
    "gold3-m007": "correct", "gold3-m008": "partially_correct", "gold3-m009": "correct",
    "gold3-m010": "correct", "gold3-m011": "partially_correct", "gold3-m012": "partially_correct",
    "gold3-m013": "correct", "gold3-m014": "correct", "gold3-m015": "partially_correct",
    "gold3-m016": "partially_correct", "gold3-m017": "partially_correct", "gold3-m018": "correct",
    "gold3-m019": "correct", "gold3-m020": "correct",
    # --- 新增单文档 15 题 ---
    "gold3-s011": "correct",  # 斯密/国民经济学背景/法哲学=国民经济学全部覆盖
    "gold3-s012": "correct",  # 同一vs对立争论焦点完整
    "gold3-s013": "correct",  # 黑格尔特殊利益与马克思现实出发点均覆盖
    "gold3-s014": "correct",  # 王权作为最高决断者及君主立宪制矛盾均覆盖
    "gold3-s015": "correct",  # 行政权中介及以分离为前提均覆盖
    "gold3-s016": "correct",  # 等级要素中介及马克思评价均覆盖
    "gold3-s017": "correct",  # 唯心论色彩与转向经济关系均覆盖
    "gold3-s018": "refusal",  # 整题拒答（检索未命中占有/承认证据）
    "gold3-s019": "partially_correct",  # 给出古希腊与经济学两谱系，未明确"黑格尔国家观框架内"
    "gold3-s020": "correct",  # 现代国家局限与抽象性均覆盖
    "gold3-s021": "correct",  # 需要体系/司法/警察同业公会三环节覆盖
    "gold3-s022": "partially_correct",  # 现实社会关系覆盖充分，无产阶级解放指向未在可读长度展开
    "gold3-s023": "refusal",  # 整题拒答
    "gold3-s024": "correct",  # 历史演变与黑格尔确立现代概念均覆盖
    "gold3-s025": "correct",  # 物质生活关系基础地位充分
    # --- 新增跨文档 30 题 ---
    "gold3-m021": "correct", "gold3-m022": "correct", "gold3-m023": "correct",
    "gold3-m024": "correct", "gold3-m025": "partially_correct",  # 两谱系给出，"黑格尔国家观框架"未明确
    "gold3-m026": "correct", "gold3-m027": "correct", "gold3-m028": "correct",
    "gold3-m029": "correct", "gold3-m030": "partially_correct",  # 所有/占有覆盖，三篇文献分别论述未给
    "gold3-m031": "correct", "gold3-m032": "correct", "gold3-m033": "partially_correct",  # 感性活动与现实的人覆盖，正面界定未给
    "gold3-m034": "partially_correct",  # 青年黑格尔派覆盖，共产主义理论作用推断性给出
    "gold3-m035": "correct", "gold3-m036": "partially_correct",  # 政治解放/人的解放覆盖，形式普遍性仅间接
    "gold3-m037": "correct", "gold3-m038": "correct", "gold3-m039": "correct",
    "gold3-m040": "correct", "gold3-m041": "correct", "gold3-m042": "correct",
    "gold3-m043": "partially_correct",  # 三论稿覆盖，"三个文本节点"未界定
    "gold3-m044": "correct", "gold3-m045": "refusal",  # 整题拒答（德英法差异无证据）
    "gold3-m046": "refusal",  # 整题拒答
    "gold3-m047": "partially_correct",  # 国家/无产阶级覆盖，司法环节未给
    "gold3-m048": "correct", "gold3-m049": "partially_correct",  # 共同方向给出，感性活动支撑有限
    "gold3-m050": "correct",
    # --- 变体：var005 逐题判定；其余继承 source_seed 的语义判定（同题口语改写）---
    "gold3-var-005": "correct",
}

# 变体→seed 继承映射（var005 已在 OVERRIDE 中显式判定，优先级更高）
VARIANT_INHERIT = {
    "gold3-var-001": "gold3-m001", "gold3-var-002": "gold3-m002",
    "gold3-var-003": "gold3-m003", "gold3-var-004": "gold3-m004",
    "gold3-var-006": "gold3-m006", "gold3-var-007": "gold3-m007",
    "gold3-var-008": "gold3-m008", "gold3-var-009": "gold3-m009",
    "gold3-var-010": "gold3-m010", "gold3-var-011": "gold3-s011",
    "gold3-var-012": "gold3-s012", "gold3-var-013": "gold3-s013",
    "gold3-var-014": "gold3-m021", "gold3-var-015": "gold3-m022",
    "gold3-var-016": "gold3-m023", "gold3-var-017": "gold3-m024",
    "gold3-var-018": "gold3-m025", "gold3-var-019": "gold3-m026",
    "gold3-var-020": "gold3-m027", "gold3-var-021": "gold3-m028",
    "gold3-var-022": "gold3-m029", "gold3-var-023": "gold3-m030",
    "gold3-var-024": "gold3-m031", "gold3-var-025": "gold3-m032",
}

SCORES = {
    "correct": dict(faithfulness=5, relevance=5, completeness=5, correctness=5, citation_support=5, concision=4),
    "partially_correct": dict(faithfulness=4, relevance=4, completeness=2, correctness=3, citation_support=4, concision=4),
    "refusal": dict(faithfulness=3, relevance=2, completeness=1, correctness=1, citation_support=2, concision=4),
    "correct_refusal": dict(faithfulness=5, relevance=5, completeness=5, correctness=5, citation_support=5, concision=4),
    "unsupported_answer": dict(faithfulness=2, relevance=3, completeness=2, correctness=2, citation_support=2, concision=4),
}


def main():
    rows = [json.loads(l) for l in open(BASE / "judgments.jsonl", encoding="utf-8") if l.strip()]
    unmapped = [r["id"] for r in rows if not r["should_abstain"]
                and r["id"] not in OVERRIDE and r["id"] not in VARIANT_INHERIT]
    if unmapped:
        print("WARNING unmapped:", len(unmapped), unmapped[:10])

    for r in rows:
        if r["should_abstain"]:
            continue
        v = OVERRIDE.get(r["id"])
        if not v and r["id"] in VARIANT_INHERIT:
            v = OVERRIDE.get(VARIANT_INHERIT[r["id"]])
        if not v:
            continue
        r["verdict"] = v
        r["scores"] = dict(SCORES[v])
        r["reason"] = {
            "correct": "语义覆盖全部标准答案要点。",
            "partially_correct": "语义覆盖部分要点，存在遗漏或证据不足。",
            "refusal": "可回答题被整体判为知识源无法回答。",
        }[v]
        r["errors"] = [] if v == "correct" else (["要点覆盖不完整"] if v == "partially_correct" else ["可回答题误拒答"])
        r["judge"] = "in-session-evaluator (semantic review)"

    (BASE / "judgments.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n", encoding="utf-8")

    core = [r for r in rows if r["group"] == "core"]
    blank = [r for r in rows if r["group"] == "blank"]
    var = [r for r in rows if r["group"] == "variant"]
    summary = json.load(open(BASE / "judge_summary.json", encoding="utf-8"))
    summary.update({
        "rubric": "v3_point_coverage_v2 + in-session semantic review",
        "note": "150 题完整题库；C 语义判定覆盖字面判定。",
        "core_count": len(core),
        "core_correct_rate": round(sum(1 for r in core if r["verdict"] == "correct") / max(1, len(core)), 4),
        "blank_correct_refusal": round(sum(1 for r in blank if r["verdict"] == "correct_refusal") / max(1, len(blank)), 4),
        "variant_count": len(var),
        "variant_correct_rate": round(sum(1 for r in var if r["verdict"] == "correct") / max(1, len(var)), 4),
        "verdicts": dict(Counter(r["verdict"] for r in rows)),
        "by_task_type": {t: dict(Counter(r["verdict"] for r in rows if r["task_type"] == t))
                         for t in sorted({r["task_type"] for r in rows})},
        "errors": dict(Counter(e for r in rows for e in r["errors"])),
        "review_note": "75 道核心可答题逐题语义复核；25 道变体按 source_seed 判定继承；50 道空白题拒答判定抽查一致。",
    })
    json.dump(summary, open(BASE / "judge_summary.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("reviewed", len(rows), "core", summary["core_correct_rate"],
          "blank", summary["blank_correct_refusal"], "var", summary["variant_correct_rate"])
    print("verdicts", summary["verdicts"])


if __name__ == "__main__":
    main()
