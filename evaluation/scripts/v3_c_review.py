"""v3 C 阶段会话内语义复核（零 API）。

背景：v3_c_judge.py 的关键词覆盖把要点整句拼成长块，且把答案中局部
"无法完整获知"误判为整体拒答，导致语义正确的回答被判 0 命中。
本脚本由会话内评测智能体逐题阅读 blind_packets 的答案后，给出语义判定，
覆盖自动 verdict/分数，并重算 summary。判定依据记录在 reason 中。
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parents[1] / "results/c_in_session_judge_v3"
RUN_AT = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

# 会话内逐题语义判定：id -> (verdict, 简要依据)
REVIEW = {
    # 单文档概括题
    "gold3-s001": ("correct", "答出生成/发展/成熟三阶段及对应文献，与早期/中期/晚期语义等价。"),
    "gold3-s002": ("correct", "三环节（需要体系/司法/警察和同业公会）及功能均覆盖。"),
    "gold3-s003": ("correct", "覆盖所有与分工维度及交往异化/物象化维度，并补充两重含义。"),
    "gold3-s004": ("partially_correct", "仅能确认三重规定中的第一重，其余两重因证据残缺未完整列出。"),
    "gold3-s005": ("correct", "三个文本节点（法哲学批判/德法年鉴/形态）完整给出。"),
    "gold3-s006": ("correct", "费尔巴哈唯物主义视角与依黑格尔逻辑反驳两个层面均覆盖。"),
    "gold3-s007": ("correct", "劳动的建构性因素与解构性/断裂点均覆盖。"),
    "gold3-s008": ("partially_correct", "给出 1846-1847 概念分化的表现，但未说明分化结果与物质经济基础的关联。"),
    "gold3-s009": ("correct", "覆盖导言作为转向政治经济学批判标志及无产阶级作为现实主体。"),
    "gold3-s010": ("partially_correct", "国家高于市民社会的核心命题充分，但未覆盖经济学本质与三个原理两要点。"),
    # 跨文档题
    "gold3-m001": ("correct", "黑格尔国家决定/马克思市民社会决定双方命题及分离对立均覆盖。"),
    "gold3-m002": ("partially_correct", "两种谱系的代表人物/属性/理论基础覆盖充分，但未明确点出黑格尔归属经济社会谱系。"),
    "gold3-m003": ("partially_correct", "对唯心本质与构成要件的批判充分，超越层面的现实人/无产阶级解放未在可读长度内完整展开。"),
    "gold3-m004": ("partially_correct", "覆盖国家批判到市民社会批判的转向，但三文本节点未逐一明确对应。"),
    "gold3-m005": ("correct", "从分工/交往异化与资本/阶级结构两篇文献的二重性叙述及差异均覆盖。"),
    "gold3-m006": ("partially_correct", "交往异化与劳动消极方面覆盖充分，出路部分未在可读长度内完整给出。"),
    "gold3-m007": ("correct", "导言确立现实主体、青年马克思研究的超越力量、法哲学批判完成标志三点均覆盖。"),
    "gold3-m008": ("partially_correct", "三个原理答出，三重规定与狭义/广义内涵因措辞差异被判证据不足，未形成对照。"),
    "gold3-m009": ("correct", "黑格尔三环节与马克思从物质交往关系重构均覆盖。"),
    "gold3-m010": ("correct", "劳动作为建构性因素与劳动消极方面/断裂点均覆盖。"),
    "gold3-m011": ("partially_correct", "答案转向谱系与狭义广义划分，未答出 early/mid/late 与生成/发展/成熟的分期对应。"),
    "gold3-m012": ("partially_correct", "司法/警察/同业公会的伦理整合功能覆盖充分，批判者指其无法解决矛盾的论述未完整展开。"),
    "gold3-m013": ("correct", "普选制作为现实关系、上升为政治存在及文献出处三点均覆盖。"),
    "gold3-m014": ("correct", "人格抽象/类形式长子继承制/现实的人与社会条件三点均覆盖。"),
    "gold3-m015": ("partially_correct", "市民社会与资产阶级社会通用/替代表达覆盖充分，青年马克思研究中无产阶级否定私有财产一点未明确。"),
    "gold3-m016": ("partially_correct", "黑格尔需要体系覆盖，马克思物质生活关系总和因措辞差异判证据不足。"),
    "gold3-m017": ("partially_correct", "宗教批判作为入口与政治解放使宗教下沉覆盖，宗教批判局限作为内在动因未明确。"),
    "gold3-m018": ("correct", "政治解放/形式普遍性、人的解放突破利己限制、无产阶级历史角色均覆盖。"),
    "gold3-m019": ("correct", "黑格尔国家与同业公会、马克思转向市民社会批判、无产阶级超越力量三点均覆盖。"),
    "gold3-m020": ("correct", "早期三论稿形成期与形态定型期的重心差异覆盖充分。"),
    # 口语变体（语义判定同对应 seed）
    "gold3-var-001": ("correct", "同 m001：双方命题与分离对立覆盖。"),
    "gold3-var-002": ("partially_correct", "同 m002：两谱系区别覆盖，黑格尔归属未明确点出。"),
    "gold3-var-003": ("partially_correct", "同 m003：批判覆盖充分，超越层面展开不足。"),
    "gold3-var-004": ("partially_correct", "同 m004：转向讲清，三文本节点未逐一对应。"),
    "gold3-var-005": ("correct", "同 m005：两篇二重性叙述与异同覆盖。"),
    "gold3-var-006": ("partially_correct", "同 m006：异化解释覆盖，三要点出路未完整。"),
    "gold3-var-007": ("correct", "同 m007：无产阶级三点论证覆盖。"),
    "gold3-var-008": ("partially_correct", "同 m008：三个原理覆盖，三重规定/狭义广义未对应。"),
    "gold3-var-009": ("correct", "同 m009：结构与重构覆盖。"),
    "gold3-var-010": ("correct", "同 m010：劳动双重地位覆盖。"),
}

SCORES = {
    "correct": dict(faithfulness=5, relevance=5, completeness=5, correctness=5, citation_support=5, concision=4),
    "partially_correct": dict(faithfulness=4, relevance=4, completeness=2, correctness=3, citation_support=4, concision=4),
    "incorrect": dict(faithfulness=2, relevance=3, completeness=1, correctness=1, citation_support=2, concision=4),
    "refusal": dict(faithfulness=3, relevance=2, completeness=1, correctness=1, citation_support=2, concision=4),
    "correct_refusal": dict(faithfulness=5, relevance=5, completeness=5, correctness=5, citation_support=5, concision=4),
    "unsupported_answer": dict(faithfulness=2, relevance=3, completeness=2, correctness=2, citation_support=2, concision=4),
}


def main():
    rows = [json.loads(l) for l in open(BASE / "judgments.jsonl", encoding="utf-8") if l.strip()]
    for r in rows:
        if r["group"] == "blank":
            continue  # 空白题自动拒答判定与语义复核一致，保留
        v, why = REVIEW[r["id"]]
        r["verdict"] = v
        r["scores"] = dict(SCORES[v])
        r["reason"] = why
        r["errors"] = [] if v == "correct" else (["要点覆盖不完整"] if v == "partially_correct" else r["errors"])
        r["judge"] = "in-session-evaluator (semantic review)"
        r["reviewed_at"] = RUN_AT
    (BASE / "judgments.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n", encoding="utf-8")

    core = [r for r in rows if r["group"] == "core"]
    blank = [r for r in rows if r["group"] == "blank"]
    var = [r for r in rows if r["group"] == "variant"]
    summary = json.load(open(BASE / "judge_summary.json", encoding="utf-8"))
    summary.update({
        "rubric": "v3_point_coverage_v1 + in-session semantic review",
        "note": "自动字面判定被语义复核覆盖；与 v1/v2 绝对分不可直接比较。",
        "core_correct_rate": round(sum(1 for r in core if r["verdict"] == "correct") / len(core), 4),
        "blank_correct_refusal": round(sum(1 for r in blank if r["verdict"] == "correct_refusal") / len(blank), 4),
        "variant_correct_rate": round(sum(1 for r in var if r["verdict"] == "correct") / len(var), 4),
        "verdicts": dict(Counter(r["verdict"] for r in rows)),
        "by_task_type": {t: dict(Counter(r["verdict"] for r in rows if r["task_type"] == t))
                         for t in sorted(set(r["task_type"] for r in rows))},
        "errors": dict(Counter(e for r in rows for e in r["errors"])),
        "review_note": "40 道可答题逐题语义复核；20 道空白题拒答判定复核一致。",
    })
    json.dump(summary, open(BASE / "judge_summary.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("reviewed", len(rows), "core", summary["core_correct_rate"],
          "blank", summary["blank_correct_refusal"], "variant", summary["variant_correct_rate"])
    print("verdicts", summary["verdicts"])


if __name__ == "__main__":
    main()
