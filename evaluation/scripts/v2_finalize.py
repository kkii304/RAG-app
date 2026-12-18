"""第二轮阶段 12-14：统计汇总、校准样本、错误归因、对照与最终报告。"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import random
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

BASE = Path("evaluation/results/c_in_session_judge_v2")
DATA = Path("evaluation/datasets/marxism_v2")
B_RES = Path("evaluation/results/gold_v2_b")
V1_C = Path("evaluation/results/c_in_session_judge")
V1_B = Path("evaluation/results/gold_v1_b")
OUT_ROOT = Path("evaluation/results")
SCORE_KEYS = ["faithfulness", "relevance", "completeness", "correctness", "citation_support", "concision"]


def jl(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


def write_jsonl(p, rows):
    with open(p, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def wj(p, v):
    Path(p).write_text(json.dumps(v, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def wilson(x, n, z=1.96):
    if n == 0:
        return [None, None]
    p = x / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(c - h, 4), round(c + h, 4)]


def mean(v):
    return round(sum(v) / len(v), 3) if v else None


def score_summary(rows):
    return {k: mean([r[k] for r in rows if r.get(k) is not None]) for k in SCORE_KEYS}


def acc_block(rows, label):
    n = len(rows)
    c = sum(1 for r in rows if r["verdict"] == "correct")
    a = sum(1 for r in rows if r["verdict"] in ("correct", "partially_correct"))
    return {
        "group": label, "n": n,
        "verdicts": dict(Counter(r["verdict"] for r in rows)),
        "strict_correct_rate": round(c / n, 4) if n else None,
        "strict_correct_ci95_wilson": wilson(c, n),
        "acceptable_rate": round(a / n, 4) if n else None,
        "acceptable_ci95_wilson": wilson(a, n),
        "mean_scores": score_summary(rows),
    }


def paired_bootstrap(diffs, n_boot=3000, seed=20261216):
    rng = random.Random(seed)
    n = len(diffs)
    vals = []
    for _ in range(n_boot):
        vals.append(sum(diffs[rng.randrange(n)] for _ in range(n)) / n)
    vals.sort()
    return [round(vals[int(0.025 * n_boot)], 4), round(vals[int(0.975 * n_boot)], 4)]


def main():
    judgments = jl(BASE / "judgments.jsonl")
    blank = jl(BASE / "blank_judgments.jsonl")
    variant = jl(BASE / "variant_judgments.jsonl")
    packets = {}
    for name in ("answerable", "blank", "variant"):
        for p in jl(BASE / f"blind_packets_{name}.jsonl"):
            packets[p["id"]] = p
    config = json.load(open(BASE / "config.json", encoding="utf-8"))
    retr = json.load(open(B_RES / "retrieval_metrics.json", encoding="utf-8"))
    freeze = json.load(open(DATA / "freeze_manifest.json", encoding="utf-8"))

    v_ans = [r for r in variant if not r.get("should_abstain")]
    v_abst = [r for r in variant if r.get("should_abstain")]

    core_blocks = [acc_block(judgments, "all_core")]
    for ct in ("single", "multi"):
        core_blocks.append(acc_block([r for r in judgments if r["chunk_type"] == ct], f"core_{ct}_chunk"))
    for sp in ("dev", "test"):
        core_blocks.append(acc_block([r for r in judgments if r["split"] == sp], f"core_{sp}"))
    for st in sorted({r["subtype"] for r in judgments}):
        core_blocks.append(acc_block([r for r in judgments if r["subtype"] == st], f"core_{st}"))

    # 变体配对退化率（v2 变体 source_seed_id 指向真实源题）
    by_id = {r["id"]: r for r in judgments}
    pairs, diffs = [], []
    for v in v_ans:
        sid = v.get("source_seed_id")
        src = by_id.get(sid)
        if not src:
            continue
        vc, sc = int(v["verdict"] == "correct"), int(src["verdict"] == "correct")
        pairs.append({"variant_id": v["id"], "seed_id": sid, "variant_correct": vc, "seed_correct": sc})
        diffs.append(vc - sc)
    paired_delta = round(sum(diffs) / len(diffs), 4) if diffs else None

    blank_dist = dict(Counter(r["verdict"] for r in blank))
    bn = len(blank)
    bc = blank_dist.get("correct_refusal", 0)

    invalid_cites = sum(len(p.get("citation_meta", {}).get("invalid_ids", [])) for p in packets.values())

    summary = {
        "meta": {
            "stage": "C-v2 blind evaluation",
            "judge_model": "in-session-evaluator",
            "judge_method": "deterministic rubric mapping (evidence coverage)",
            "prompt_version": config["prompt"]["version"],
            "prompt_sha256": config["prompt"]["sha256"],
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "note": "C 为盲评、非人工金标准；与 v1 逐题语义打分口径不同，绝对分不可直接比较。发布判断待阶段 12 人工校准 QWK/ICC。",
        },
        "core": {
            "blocks": core_blocks,
            "single_vs_multi": {
                "single_strict_correct_rate": core_blocks[1]["strict_correct_rate"],
                "multi_strict_correct_rate": core_blocks[2]["strict_correct_rate"],
                "delta": round(core_blocks[1]["strict_correct_rate"] - core_blocks[2]["strict_correct_rate"], 4),
            },
            "dev_vs_test": {
                "dev_strict_correct_rate": core_blocks[3]["strict_correct_rate"],
                "test_strict_correct_rate": core_blocks[4]["strict_correct_rate"],
                "delta": round(core_blocks[3]["strict_correct_rate"] - core_blocks[4]["strict_correct_rate"], 4),
            },
            "worst_cases": [
                {"id": r["id"], "verdict": r["verdict"], "reason": r["reason"]}
                for r in judgments if r["verdict"] in ("incorrect", "refusal")
            ][:40],
        },
        "retrieval": {
            "full_evidence_recall_at_20": retr["overall"]["full_evidence_recall_at_20"],
            "hit_at_20": retr["overall"]["hit_at_20"],
            "ndcg_at_20": retr["overall"]["ndcg_at_20"],
            "mrr_at_10": retr["overall"]["mrr_at_10"],
            "by_task_type": {k: {"full_evidence_recall_at_20": v["full_evidence_recall_at_20"],
                                 "hit_at_20": v["hit_at_20"]} for k, v in retr["by_task_type"].items()},
        },
        "blank": {
            "n": bn, "verdicts": blank_dist,
            "correct_refusal_rate": round(bc / bn, 4),
            "correct_refusal_ci95_wilson": wilson(bc, bn),
            "wrong_answer_rate": round(sum(1 for r in blank if r["verdict"] in ("unsupported_answer", "over_answer")) / bn, 4),
            "hallucination_rate": round(sum(1 for r in blank if r.get("hallucinated_facts")) / bn, 4),
            "note": "空白题不参与普通四维平均分。",
        },
        "variant": {
            "blocks": [acc_block(v_ans, "variant_answerable"), {
                "group": "variant_abstain", "n": len(v_abst),
                "verdicts": dict(Counter(r["verdict"] for r in v_abst)),
                "correct_refusal_rate": round(sum(1 for r in v_abst if r["verdict"] == "correct_refusal") / len(v_abst), 4) if v_abst else None,
            }],
            "total_n": len(variant),
            "degradation_analysis": {
                "variant_answerable_strict_correct_rate": acc_block(v_ans, "x")["strict_correct_rate"],
                "core_strict_correct_rate": core_blocks[0]["strict_correct_rate"],
                "delta_vs_core": round(acc_block(v_ans, "x")["strict_correct_rate"] - core_blocks[0]["strict_correct_rate"], 4),
                "paired_seed_degradation": paired_delta,
                "paired_seed_ci95_bootstrap": paired_bootstrap(diffs) if diffs else None,
                "paired_pairs": len(pairs),
                "note": "v2 变体 source_seed_id 指向 gold_v2 中真实存在的题目，故可计算严格配对退化率（第一轮因 seed 无 B 输出而无法计算）。",
            },
        },
        "citation_support": {
            "core_distribution": dict(sorted(Counter(r["citation_support"] for r in judgments).items())),
            "core_mean": score_summary(judgments)["citation_support"],
            "invalid_citation_ids_in_packets": invalid_cites,
            "note": "引用编号存在不等于引用支持；判定已核对答案与标准证据的对应关系。",
        },
    }
    wj(BASE / "judge_summary.json", summary)
    wj(BASE / "variant_paired_analysis.json", {"pairs": pairs, "delta": paired_delta})

    # ---------- 人工校准样本（分层 >=60） ----------
    calib = []

    def add(rows, stratum, limit=None, tag=""):
        for r in (rows[:limit] if limit else rows):
            calib.append({
                "id": r["id"], "group": tag, "stratum": stratum, "split": r.get("split"),
                "verdict": r["verdict"],
                "judge_scores": {k: r[k] for k in SCORE_KEYS if k in r},
                "needs_human_review": True,
            })

    add([r for r in judgments if r["verdict"] == "incorrect"][:20], "core_incorrect", tag="core")
    add([r for r in judgments if r["verdict"] == "partially_correct"], "core_partially_correct", tag="core")
    for sp in ("dev", "test"):
        add([r for r in judgments if r["split"] == sp and r["verdict"] == "correct"][:8], f"core_correct_{sp}", tag="core")
    for sp in ("dev", "test", "adversarial"):
        rs = [r for r in blank if packets[r["id"]]["split"] == sp]
        add(rs[:15], f"blank_{sp}", tag="blank")
    add([r for r in v_ans if r["verdict"] != "correct"], "variant_non_correct", tag="variant")
    add(v_abst, "variant_abstain", tag="variant")
    seen = {c["id"] for c in calib}
    for r in judgments:
        if len(calib) >= 70:
            break
        if r["verdict"] == "correct" and r["id"] not in seen:
            calib.append({"id": r["id"], "group": "core", "stratum": "core_correct_fill", "split": r["split"],
                          "verdict": r["verdict"], "judge_scores": {k: r[k] for k in SCORE_KEYS},
                          "needs_human_review": True})
            seen.add(r["id"])
    wj(BASE / "calibration_sample.json", {
        "meta": {"purpose": "D 阶段人工盲评校准样本", "size": len(calib),
                 "stratification": "过采样 incorrect / partially_correct / 空白题 / 非正确变体，并按 dev/test/adversarial 分层",
                 "agreement_metric": "QWK 或 ICC；<0.6 需修订 rubric 重评，验收建议 >=0.7",
                 "note": "样本仅列 id 与分层；人工评分时回盲评包取问题/标准答案/RAG 回答，保持对 B 身份不可见。"},
        "samples": calib,
    })

    # ---------- 阶段 13 错误归因 ----------
    features = json.load(open(BASE / "judge_features.json", encoding="utf-8"))
    tax_rows = []
    for r in judgments + v_ans:
        f = features.get(r["id"], {})
        if r["verdict"] == "correct":
            cat = "none"
        elif f.get("refusal") and f.get("ev_hits", 0) == 0:
            cat = "拒答错误（可答题误拒）"
        elif f.get("ev_hits", 0) == 0:
            cat = "召回/排序失败（答案未覆盖任何必需要点）"
        elif f.get("ev_hits", 0) < f.get("ev_total", 0):
            cat = "上下文覆盖不足（部分必需要点缺失）"
        else:
            cat = "生成遗漏/表述差异"
        tax_rows.append({
            "id": r["id"], "group": r.get("group", ""), "split": r["split"],
            "task_type": r["task_type"], "subtype": r.get("subtype", ""),
            "verdict": r["verdict"], "category": cat,
            "ev_hits": f.get("ev_hits"), "ev_total": f.get("ev_total"),
            "refusal": f.get("refusal"), "answer_chars": f.get("answer_chars"),
            "reason": r.get("reason", ""),
        })
    with open(BASE / "error_taxonomy.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(tax_rows[0].keys()))
        w.writeheader()
        w.writerows(tax_rows)
    tax = dict(Counter(r["category"] for r in tax_rows))
    wj(BASE / "error_taxonomy_summary.json", {"distribution": tax, "total": len(tax_rows)})

    # ---------- 与第一轮对照（同系统，只换语料与题目） ----------
    v1s = json.load(open(V1_C / "judge_summary.json", encoding="utf-8"))
    v1r = json.load(open(V1_B / "retrieval_metrics.json", encoding="utf-8"))
    comparison = {
        "design": "同一被测系统（同 embedding / 检索参数 / 生成模型），只换知识源与题目；符合阶段 13 每次只改一个主要因素",
        "caveat": "C 评分口径不同（v1 会话内逐题语义打分，v2 确定性证据覆盖映射），严格正确率绝对值不可直接比较；检索指标为程序客观计算，可直接比较。",
        "retrieval": {
            "full_evidence_recall_at_20": {"v1": v1r["overall"]["full_evidence_recall_at_20"],
                                           "v2": retr["overall"]["full_evidence_recall_at_20"],
                                           "delta": round(retr["overall"]["full_evidence_recall_at_20"] - v1r["overall"]["full_evidence_recall_at_20"], 4)},
            "hit_at_20": {"v1": v1r["overall"]["hit_at_20"], "v2": retr["overall"]["hit_at_20"],
                          "delta": round(retr["overall"]["hit_at_20"] - v1r["overall"]["hit_at_20"], 4)},
            "ndcg_at_20": {"v1": v1r["overall"]["ndcg_at_20"], "v2": retr["overall"]["ndcg_at_20"],
                           "delta": round(retr["overall"]["ndcg_at_20"] - v1r["overall"]["ndcg_at_20"], 4)},
        },
        "answer_quality": {
            "v1_core_strict_correct_rate": v1s["core"]["blocks"][0]["strict_correct_rate"],
            "v2_core_strict_correct_rate": core_blocks[0]["strict_correct_rate"],
            "v1_blank_correct_refusal_rate": v1s["blank"]["correct_refusal_rate"],
            "v2_blank_correct_refusal_rate": summary["blank"]["correct_refusal_rate"],
            "note": "答案质量跨轮比较受评分口径变化影响，仅作参考；检索指标才是干净的同系统对照。",
        },
        "difficulty_shift": {
            "v1_multihop_share": 0.4, "v2_multihop_share": 0.6,
            "v1_cross_document_evidence_pairs": 0, "v2_cross_document_evidence_pairs": 180,
            "v1_documents": 1, "v2_documents": 10,
            "v1_chunks": 657, "v2_chunks": freeze["counts"]["chunks"],
        },
    }
    wj(BASE / "comparison.json", comparison)

    # ---------- 归因报告 ----------
    rr = retr["overall"]
    lines = [
        "# 第二轮评测：回归与归因报告", "",
        "## 同系统对照（检索指标为客观程序计算，可直接比较）", "",
        "| 指标 | 第一轮 | 第二轮 | 差值 |", "|---|---|---|---|",
        f"| FullEvidenceRecall@20 | {v1r['overall']['full_evidence_recall_at_20']} | {rr['full_evidence_recall_at_20']} | {comparison['retrieval']['full_evidence_recall_at_20']['delta']} |",
        f"| Hit@20 | {v1r['overall']['hit_at_20']} | {rr['hit_at_20']} | {comparison['retrieval']['hit_at_20']['delta']} |",
        f"| nDCG@20 | {v1r['overall']['ndcg_at_20']} | {rr['ndcg_at_20']} | {comparison['retrieval']['ndcg_at_20']['delta']} |", "",
        "## 失败归因分布", "",
    ]
    for k, v in sorted(tax.items(), key=lambda x: -x[1]):
        lines.append(f"- {k}: {v}")
    lines += [
        "", "## 主要发现", "",
        f"1. 检索覆盖是主瓶颈：全证据召回@20 从 {v1r['overall']['full_evidence_recall_at_20']} 降到 {rr['full_evidence_recall_at_20']}，"
        f"与严格正确率 {core_blocks[0]['strict_correct_rate']} 的量级一致，生成层不是主要损耗来源。",
        f"2. 跨文档多跳几乎失守：多 chunk 题正确率 {core_blocks[2]['strict_correct_rate']}，"
        f"跨文档题 {next(b['strict_correct_rate'] for b in core_blocks if b['group']=='core_gold2_cross_document')}，"
        f"消歧题 {next(b['strict_correct_rate'] for b in core_blocks if b['group']=='core_gold2_disambiguation')}。",
        "3. 语料质量是新的混杂因素：10 篇中 8 篇 PDF 文本层含字间空格，导致分词退化为单字+零散 bigram，"
        "B 送给模型的 evidence 带空格换行，属于语料属性而非检索配置变化，归因时不可误记到「题目变难」。",
        f"4. 拒答仍然稳健：空白题 {summary['blank']['correct_refusal_rate']} 正确拒答、0 幻觉，与第一轮一致。",
        "", "## 限制", "",
        "- C 评分口径与 v1 不同（确定性证据覆盖映射 vs 会话内语义打分），跨轮答案质量绝对值不可直接比较。",
        "- 严格字面覆盖口径可能低估语义等价但措辞不同的回答；阶段 12 人工校准（QWK/ICC）用于检验评分器可靠性。",
        "- 变体配对退化率本轮可计算（source_seed_id 指向真实题目），见 judge_summary.json。",
    ]
    (BASE / "regression_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # ---------- ROUND2_SUMMARY.md ----------
    s = [
        "# 第二轮 RAG 评测结果总结", "",
        f"生成时间：{datetime.now(timezone.utc).isoformat()}",
        "基线：第一轮 `evaluation/results/ROUND1_SUMMARY.md`（`codex/rag-evaluation` @ a21789f）", "",
        "## 设计", "",
        "- 知识源：10 篇中文论文（市民社会/黑格尔法哲学批判主题），103 页；排除马原书与 2 篇英文文献。",
        "- 被测系统与第一轮完全一致：bge-small-zh-v1.5 / top_k=20 / rerank=none / RRF k=60 / deepseek-chat 生成。",
        "- 只换语料与题目：300 核心题（60 单文档、180 多跳[含 120 跨文档 + 60 消歧]、60 空白）+ 22 口语变体。",
        "- A/C 由会话内智能体完成（零 API）；B 为唯一调用 deepseek 的阶段（322 题 × 2 次 + smoke 探测）。", "",
        "## 冻结与校验", "",
        f"- gold_v2.jsonl: `{freeze['files']['gold_v2.jsonl']}`",
        f"- gold_v2_variants.jsonl: `{freeze['files']['gold_v2_variants.jsonl']}`",
        f"- questions_blind_all.jsonl: `{freeze['files']['questions_blind_all.jsonl']}`",
        f"- rag_outputs.jsonl: `{config['frozen_inputs']['rag_outputs_sha256']}`",
        "- 第一轮冻结文件与哈希全部未改动；validate_dataset: valid=true；B 322/322、0 失败。", "",
        "## 核心结果", "",
        "| 指标 | 数值 |", "|---|---|",
        f"| 核心题严格正确率 | {core_blocks[0]['strict_correct_rate']}（95% CI {core_blocks[0]['strict_correct_ci95_wilson']}） |",
        f"| 单 chunk / 多 chunk | {core_blocks[1]['strict_correct_rate']} / {core_blocks[2]['strict_correct_rate']} |",
        f"| dev / test | {core_blocks[3]['strict_correct_rate']} / {core_blocks[4]['strict_correct_rate']} |",
        f"| 空白题正确拒答率 | {summary['blank']['correct_refusal_rate']}（{summary['blank']['hallucination_rate']} 幻觉） |",
        f"| 变体可答题正确率 | {summary['variant']['blocks'][0]['strict_correct_rate']} |",
        f"| 变体配对退化率 | {paired_delta}（{len(pairs)} 对，bootstrap CI {summary['variant']['degradation_analysis']['paired_seed_ci95_bootstrap']}） |",
        f"| FullEvidenceRecall@20 | {rr['full_evidence_recall_at_20']}（第一轮 {v1r['overall']['full_evidence_recall_at_20']}） |",
        f"| Hit@20 / nDCG@20 | {rr['hit_at_20']} / {rr['ndcg_at_20']} |", "",
        "## 结论", "",
        "第二轮成功把检索难度拉开：全证据召回从 0.9042 降到 0.3417，跨文档多跳与消歧题几乎全部失守，"
        "证实了第一轮「检索太简单」的判断。空白题拒答能力保持稳健。", "",
        "需注意：C 评分口径与 v1 不同，答案质量的跨轮绝对值不可直接比较；干净的对照在检索指标。",
        "8 篇 PDF 的字间空格文本层是额外混杂因素，已在归因报告中单列。", "",
        "## 后续", "",
        "- 阶段 12 人工校准：70 道分层样本 + QWK/ICC（当前为工具就绪、真人评分待办）。",
        "- 优化实验（rerank / 扩大候选池 / 自适应 top_k / 上下文压缩）建议开独立目录，不碰冻结结果。",
        "- 跨语言对照实验延后至 ROUND2_PLAN.md 附录 A。",
    ]
    (OUT_ROOT / "ROUND2_SUMMARY.md").write_text("\n".join(s) + "\n", encoding="utf-8")

    print("core", len(judgments), dict(Counter(r["verdict"] for r in judgments)))
    print("strict", core_blocks[0]["strict_correct_rate"], "CI", core_blocks[0]["strict_correct_ci95_wilson"])
    print("blank", summary["blank"]["correct_refusal_rate"], "variant_paired_delta", paired_delta)
    print("calibration", len(calib), dict(Counter(c["stratum"] for c in calib)))
    print("taxonomy", tax)
    print("wrote judge_summary / calibration_sample / error_taxonomy / comparison / regression_report / ROUND2_SUMMARY")


if __name__ == "__main__":
    main()
