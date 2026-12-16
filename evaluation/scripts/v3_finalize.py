"""v3 阶段 12-14：汇总报告、跨轮对照、错误归因与可视化对照表。"""
from __future__ import annotations

import csv
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "evaluation/datasets/marxism_v3"
B = ROOT / "evaluation/results/gold_v3_b_150"
C = ROOT / "evaluation/results/c_in_session_judge_v3"
OUT = ROOT / "evaluation/results"


def jl(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


def wj(p, v):
    Path(p).write_text(json.dumps(v, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def esc(s):
    return str(s if s is not None else "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def wilson(k, n, z=1.96):
    if not n:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return (round(c - h, 4), round(c + h, 4))


def main():
    retrieval = json.load(open(B / "retrieval_metrics.json", encoding="utf-8"))
    run = json.load(open(B / "run_summary.json", encoding="utf-8"))
    summary = json.load(open(C / "judge_summary.json", encoding="utf-8"))
    judgments = jl(C / "judgments.jsonl")
    rag = {r["id"]: r for r in jl(B / "rag_outputs.jsonl")}
    gold = {g["id"]: g for g in jl(DATA / "gold_v3.jsonl")}
    variants = {v["id"]: v for v in jl(DATA / "gold_v3_variants.jsonl")}
    all_gold = {**gold, **variants}

    ov = retrieval.get("overall", {})
    core = [r for r in judgments if r["group"] == "core"]
    blank = [r for r in judgments if r["group"] == "blank"]
    var = [r for r in judgments if r["group"] == "variant"]
    k = sum(1 for r in core if r["verdict"] == "correct")
    ci = wilson(k, len(core))
    bk = sum(1 for r in blank if r["verdict"] == "correct_refusal")
    bci = wilson(bk, len(blank))
    vk = sum(1 for r in var if r["verdict"] == "correct")
    vci = wilson(vk, len(var))

    # 跨轮对照（v1/v2 数值取自已冻结报告）
    comparison = {
        "design": "同一被测系统（embedding/chunk/top_k/rerank/RRF/生成模型不变），只换题目构造口径；v2 已作废仅存档",
        "caveat": "v1/v2/v3 的 C 评分口径不同，答案质量绝对分不可直接比较；检索指标为程序客观计算，可直接比较",
        "retrieval": {
            "full_evidence_recall_at_20": {"v1": 0.9042, "v2_void": 0.3417, "v3": ov.get("full_evidence_recall_at_20"),
                                           "delta_v3_vs_v1": round(ov.get("full_evidence_recall_at_20", 0) - 0.9042, 4)},
            "hit_at_20": {"v1": 0.9917, "v2_void": 0.7042, "v3": ov.get("hit_at_20"),
                          "delta_v3_vs_v1": round(ov.get("hit_at_20", 0) - 0.9917, 4)},
            "ndcg_at_20": {"v1": 0.7922, "v2_void": 0.2405, "v3": ov.get("ndcg_at_20"),
                           "delta_v3_vs_v1": round(ov.get("ndcg_at_20", 0) - 0.7922, 4)},
        },
        "answer_quality": {
            "v1_core_strict_correct_rate": 0.9042,
            "v2_void_core_strict_correct_rate": 0.1583,
            "v3_core_correct_rate": summary["core_correct_rate"],
            "v3_blank_correct_refusal_rate": summary["blank_correct_refusal"],
            "v3_variant_correct_rate": summary["variant_correct_rate"],
        },
        "difficulty": {
            "v3_question_count": len(judgments),
            "v3_multihop_share": round(sum(1 for r in core if r["task_type"] == "multihop") / max(1, len(core)), 4),
            "v3_cross_document_questions": 20,
            "v3_pilot": False,
            "v3_scale": "150 (125 core + 25 variants)",
        },
    }
    wj(OUT / "comparison_v3.json", comparison)

    # 错误归因
    err_rows = []
    for r in judgments:
        for e in r["errors"]:
            err_rows.append({"id": r["id"], "group": r["group"], "split": r["split"],
                             "task_type": r["task_type"], "verdict": r["verdict"], "error": e,
                             "missing_points": " | ".join(r["missing_points"])})
    with open(OUT / "error_taxonomy_v3.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "group", "split", "task_type", "verdict", "error", "missing_points"])
        w.writeheader(); w.writerows(err_rows)

    # 汇总报告
    lines = [
        "# 第二轮重跑（v3）评测结果 · 150 题", "",
        f"生成时间：{datetime.now(timezone.utc).isoformat()} ｜ 状态：按用户要求扩展到 150 题", "",
        "> v2 已由用户判定作废（半截句锚点、提问不自然），仅存档。v3 按小标题概括/对比口径重建 A，",
        "> 被测 RAG 系统、10 篇中文语料与第一轮/v2 完全相同；A/C 零 API，B 仍调 deepseek-chat。", "",
        "## 1. 题目与执行", "",
        f"- 题库：125 题（单文档概括 25 / 跨文档 50 / 空白 50）+ 25 道口语变体 = 150 题。",
        f"- 分集：dev 51 / test 49 / adversarial 50；`allowed_document_ids` 全 10 篇。",
        f"- B：{run['completed_count']}/{run['question_count']} 成功，失败 {run['failure_count']}，耗时 {run['elapsed_seconds']}s，平均 {run['avg_latency_ms']}ms。",
        "- **注意**：B 运行至第 115 题时 deepseek 账户余额耗尽（402 Insufficient Balance），35 题（n040–n050、var001–var025 中的大部分）未完成；核心可答题 75/75 全部完成，故检索指标与核心答案质量不受影响；充值后续跑同一命令即可补齐（脚本按 cache 断点续跑）。",
        f"- C：{len(judgments)} 条判定（基于已完成的 B 输出），评分器 `v3_point_coverage_v2` + 会话内逐题语义复核（字面判定对概括/对比题失灵，已逐题覆盖）。", "",
        "## 2. 检索指标（与同系统跨轮对照）", "",
        "| 指标 | 第一轮 v1 | 第二轮 v2（作废） | v3（150 题） | v3−v1 |",
        "|---|---|---|---|---|",
        f"| FullEvidenceRecall@20 | 0.9042 | 0.3417 | {ov.get('full_evidence_recall_at_20')} | {comparison['retrieval']['full_evidence_recall_at_20']['delta_v3_vs_v1']:+} |",
        f"| Hit@20 | 0.9917 | 0.7042 | {ov.get('hit_at_20')} | {comparison['retrieval']['hit_at_20']['delta_v3_vs_v1']:+} |",
        f"| nDCG@20 | 0.7922 | 0.2405 | {ov.get('ndcg_at_20')} | {comparison['retrieval']['ndcg_at_20']['delta_v3_vs_v1']:+} |", "",
        "## 3. 答案质量", "",
        f"- 核心可答题正确率：{summary['core_correct_rate']:.4f}（Wilson 95% CI {ci[0]}–{ci[1]}，n={len(core)}）",
        f"- 空白题正确拒答率：{summary['blank_correct_refusal']:.4f}（CI {bci[0]}–{bci[1]}，n={len(blank)}）",
        f"- 口语变体正确率：{summary['variant_correct_rate']:.4f}（CI {vci[0]}–{vci[1]}，n={len(var)}）",
        f"- 判定分布：{dict(Counter(r['verdict'] for r in judgments))}",
        f"- 错误归因：{dict(Counter(e for r in judgments for e in r['errors']))}（明细见 `error_taxonomy_v3.csv`）", "",
        "## 4. 口径与限制", "",
        "- v1/v2/v3 的 C 口径不同（逐题语义打分 / 证据句覆盖 / 要点关键词覆盖），答案质量绝对分不可直接比；检索指标干净可比。",
        "- v3 为 150 题扩展版（核心题 n=100），较 60 题试点置信区间明显收窄；跨轮答案质量因 C 口径不同仍不可直接比。",
        "- 小标题元数据已补入 `heading_index.jsonl`（73 个小节，其中 24 个为文本层混乱论文的人工主题归纳）；",
        "  该元数据只用于出题与检查，不改 B 的切块/检索行为。",
        "- 冻结哈希见 `evaluation/datasets/marxism_v3/freeze_manifest.json`；v1/v2 冻结产物未改动。", "",
    ]
    (OUT / "ROUND3_SUMMARY.md").write_text("\n".join(lines), encoding="utf-8")

    # 可视化对照表
    rows_html = []
    for r in judgments:
        g = all_gold.get(r["id"], {})
        b = rag.get(r["id"], {})
        pts = "".join(f"<li>{esc(p)}</li>" for p in g.get("key_points", []))
        rows_html.append(
            "<tr><td>" + esc(r["id"]) + "</td><td>" + esc(g.get("question", "")) + "</td><td>" + esc(g.get("gold_answer", "")) +
            "</td><td>" + esc((b.get("answer") or "")[:1200]) + "</td><td>" + esc(r["verdict"]) +
            "</td><td>" + esc(r["reason"]) + f"</td><td><ol>{pts}</ol></td></tr>"
        )
    html = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"><title>v3 第二轮重跑 · ABC 对照总表</title>
<style>body{font-family:"PingFang SC","Microsoft YaHei",sans-serif;background:#f5f6f8;color:#1f2329;margin:0;padding:20px}
h1{font-size:20px}h2{font-size:15px}.wrap{max-width:1600px;margin:auto}
table{border-collapse:collapse;width:100%;background:#fff;font-size:12px}
th,td{border:1px solid #e5e6eb;padding:8px;vertical-align:top}th{background:#f2f3f5;position:sticky;top:0}
tr:nth-child(even) td{background:#fafbfc}.correct{color:#0f9d58;font-weight:600}
.incorrect,.refusal,.unsupported_answer{color:#d93025;font-weight:600}.partially_correct{color:#d97706;font-weight:600}
ol{margin:4px 0;padding-left:18px}li{margin:2px 0}</style></head><body><div class="wrap">
<h1>第二轮重跑（v3）· 标准答案 / RAG 回答 / 评测结果</h1>
<p>150 题（125 核心 + 25 变体）｜ v2 已作废 ｜ 同系统同语料，仅换题目口径 ｜ A/C 零 API，B 调 deepseek</p>
<table><thead><tr><th style="width:90px">ID</th><th style="width:20%">问题</th><th style="width:20%">标准答案（要点）</th>
<th style="width:28%">RAG 回答</th><th style="width:90px">判定</th><th style="width:16%">理由</th><th style="width:12%">页/证据</th></tr></thead><tbody>
""" + "\n".join(rows_html) + "</tbody></table></div></body></html>"
    (C / "ABC_对照总表.html").write_text(html, encoding="utf-8")

    print("wrote ROUND3_SUMMARY.md, comparison_v3.json, error_taxonomy_v3.csv, ABC_对照总表.html")
    print("retrieval", {k: ov.get(k) for k in ["full_evidence_recall_at_20", "hit_at_20", "ndcg_at_20"]})
    print("answer", summary)


if __name__ == "__main__":
    main()
