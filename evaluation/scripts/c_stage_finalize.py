"""C 阶段终稿：合并判定、写配置、统计汇总、生成人工校准样本。

只读盲评包与已完成的判定片段，不触碰 gold / B 输出。
"""
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

BASE = Path("evaluation/results/c_in_session_judge")
PROMPT_PATH = Path("evaluation/configs/c_judge_prompt_v1.md")
PROMPT_SHA = "72e696edd27314ee7853c4e3b0b1348fc9441499d5badf3850e7d9cce1f5effe"
JUDGE_MODEL = "in-session-evaluator"
PROMPT_VERSION = "c_judge_prompt_v1"
GIT_COMMIT = "23aa20810e992289a9f5a6fa09d9a6e1d77ba7af"
RUN_AT = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

SCORE_KEYS = [
    "faithfulness", "relevance", "completeness", "correctness",
    "citation_support", "concision",
]


def load_jsonl(p):
    return [json.loads(line) for line in open(p, encoding="utf-8") if line.strip()]


def write_jsonl(p, rows):
    with open(p, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def wilson(x, n, z=1.96):
    if n == 0:
        return [None, None]
    p = x / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return [round(center - half, 4), round(center + half, 4)]


# ---------- 盲评包元数据 ----------
packets = {}
for group, fname in [
    ("answerable", "blind_packets_answerable.jsonl"),
    ("blank", "blind_packets_blank.jsonl"),
    ("variant", "blind_packets_variant.jsonl"),
]:
    for p in load_jsonl(BASE / fname):
        packets[p["id"]] = p

# ---------- 合并 240 核心题判定 ----------
frag_dir = BASE / "judge_fragments"
merged = {}
for fp in sorted(frag_dir.glob("answerable_*.json")):
    merged.update(json.load(open(fp, encoding="utf-8")))

judgments = []
for jid in sorted(merged):
    src = merged[jid]
    pkt = packets[jid]
    row = {
        "id": jid,
        "split": pkt["split"],
        "task_type": pkt["task_type"],
        "difficulty": pkt.get("difficulty"),
        "chapter": pkt.get("chapter"),
        "group": "core",
        "chunk_type": "single" if jid.startswith("gold-s") else "multi",
        "verdict": src["verdict"],
    }
    for k in SCORE_KEYS:
        row[k] = src[k]
    for k in ("critical_errors", "missing_points", "unsupported_additions"):
        row[k] = src.get(k, [])
    row["reason"] = src.get("reason", "")
    row["judge_model"] = JUDGE_MODEL
    row["prompt_version"] = PROMPT_VERSION
    row["prompt_sha256"] = PROMPT_SHA
    row["temperature"] = None
    judgments.append(row)

assert len(judgments) == 240, len(judgments)
write_jsonl(BASE / "judgments.jsonl", judgments)

# ---------- 配置记录 ----------
config = {
    "stage": "C",
    "output_dir": str(BASE),
    "judge": {
        "provider": "in-session evaluator (no external LLM API available)",
        "requested_model": JUDGE_MODEL,
        "returned_model": JUDGE_MODEL,
        "note": "当前环境唯一配置的 LLM 为 deepseek-chat（B 阶段生成模型），"
                "为满足盲评隔离未复用；C 阶段由会话内新评测智能体直接评分。",
    },
    "prompt": {
        "version": PROMPT_VERSION,
        "path": str(PROMPT_PATH),
        "sha256": PROMPT_SHA,
    },
    "sampling": {
        "temperature": None,
        "top_p": None,
        "max_tokens": None,
        "seed": None,
        "note": "会话内人工式盲评，非 API 采样调用；故无采样参数。",
    },
    "run": {
        "timestamp_utc": RUN_AT,
        "git_commit": GIT_COMMIT,
        "batches": 27,
        "counts": {"core": 240, "blank": 60, "variant": 22, "total": 322},
    },
    "frozen_inputs": {
        "gold_300_sha256": "c1efd2dc3459158b1723213b1771d243e6d670af55e7d020e1a2a605490a7ffb",
        "variants_sha256": "a35755ec1d21026054cf66a648af7e3815f3162b0c98d8dae0f7c82531db91bf",
        "rag_outputs_sha256": "5fb9de6df8ac692a399387ae1678d7cad87cc4ce5b097a94cd1400abb4160b21",
        "untouched": True,
    },
}
json.dump(config, open(BASE / "config.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)

# ---------- 统计 ----------
blank = load_jsonl(BASE / "blank_judgments.jsonl")
variant = load_jsonl(BASE / "variant_judgments.jsonl")


def verdict_dist(rows):
    return dict(Counter(r["verdict"] for r in rows))


def score_summary(rows):
    out = {}
    for k in SCORE_KEYS:
        vals = [r[k] for r in rows if k in r]
        out[k] = round(sum(vals) / len(vals), 3) if vals else None
    return out


def acc_block(rows, label):
    n = len(rows)
    correct = sum(1 for r in rows if r["verdict"] == "correct")
    acceptable = sum(1 for r in rows if r["verdict"] in ("correct", "partially_correct"))
    return {
        "group": label,
        "n": n,
        "verdicts": verdict_dist(rows),
        "strict_correct_rate": round(correct / n, 4) if n else None,
        "strict_correct_ci95_wilson": wilson(correct, n),
        "acceptable_rate": round(acceptable / n, 4) if n else None,
        "acceptable_ci95_wilson": wilson(acceptable, n),
        "mean_scores": score_summary(rows),
    }


core_blocks = [acc_block(judgments, "all_core")]
for ct in ("single", "multi"):
    core_blocks.append(acc_block([r for r in judgments if r["chunk_type"] == ct], f"core_{ct}_chunk"))
for sp in ("dev", "test"):
    core_blocks.append(acc_block([r for r in judgments if r["split"] == sp], f"core_{sp}"))

# 空白题
blank_dist = verdict_dist(blank)
blank_correct = blank_dist.get("correct_refusal", 0)
blank_n = len(blank)

# 变体（可回答 20 + 拒答 2 分开）
v_ans = [r for r in variant if not r.get("should_abstain")]
v_abst = [r for r in variant if r.get("should_abstain")]
variant_blocks = [acc_block(v_ans, "variant_answerable")]
variant_blocks.append({
    "group": "variant_abstain",
    "n": len(v_abst),
    "verdicts": verdict_dist(v_abst),
    "correct_refusal_rate": round(sum(1 for r in v_abst if r["verdict"] == "correct_refusal") / len(v_abst), 4) if v_abst else None,
})

# 引用支持统计
cite = Counter(r["citation_support"] for r in judgments)
cite_variant = Counter(r.get("citation_support") for r in v_ans)
invalid_cites = 0
for pid, pkt in packets.items():
    meta = pkt.get("citation_meta", {})
    invalid_cites += len(meta.get("invalid_ids", []))

summary = {
    "meta": {
        "stage": "C blind evaluation",
        "judge_model": JUDGE_MODEL,
        "prompt_version": PROMPT_VERSION,
        "prompt_sha256": PROMPT_SHA,
        "timestamp_utc": RUN_AT,
        "note": "C 阶段盲评结果，不是人工金标准；D 阶段人工校准后需计算 QWK/ICC。",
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
        ],
    },
    "blank": {
        "n": blank_n,
        "verdicts": blank_dist,
        "correct_refusal_rate": round(blank_correct / blank_n, 4),
        "correct_refusal_ci95_wilson": wilson(blank_correct, blank_n),
        "wrong_answer_rate": round(sum(1 for r in blank if r["verdict"] in ("unsupported_answer", "over_answer")) / blank_n, 4),
        "hallucination_rate": round(sum(1 for r in blank if r.get("hallucinated_facts")) / blank_n, 4),
        "note": "空白题不参与普通四维平均分。",
    },
    "variant": {
        "blocks": variant_blocks,
        "total_n": len(variant),
        "degradation_analysis": {
            "variant_answerable_strict_correct_rate": variant_blocks[0]["strict_correct_rate"],
            "core_strict_correct_rate": core_blocks[0]["strict_correct_rate"],
            "delta_vs_core": round(variant_blocks[0]["strict_correct_rate"] - core_blocks[0]["strict_correct_rate"], 4),
            "paired_seed_degradation": None,
            "note": "口语变体的 source_seed_id 指向 seed-01..seed-10，"
                    "但 gold_300 与 B 输出中均无对应 seed 题，"
                    "无法计算严格配对退化率；此处仅给出变体与核心题总体差值。",
        },
    },
    "citation_support": {
        "core_distribution": dict(sorted(cite.items())),
        "variant_answerable_distribution": dict(sorted(cite_variant.items())),
        "core_mean": score_summary(judgments)["citation_support"],
        "invalid_citation_ids_in_packets": invalid_cites,
        "note": "引用编号存在不等于引用支持；评分已核对引用内容与主张对应关系。",
    },
}
json.dump(summary, open(BASE / "judge_summary.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)

# ---------- 人工校准样本（分层，>=60）----------
# 分层：核心题 incorrect / partially_correct 全取，correct 按 split 分层抽样补足；
# 空白题按 split 分层抽样；变体非 correct 全取。
calib = []


def add_calib(rows, stratum, limit=None, tag=""):
    picked = rows[:limit] if limit else rows
    for r in picked:
        calib.append({
            "id": r["id"],
            "group": tag,
            "stratum": stratum,
            "split": r.get("split"),
            "verdict": r["verdict"],
            "judge_scores": {k: r[k] for k in SCORE_KEYS if k in r},
            "needs_human_review": True,
        })


core_bad = [r for r in judgments if r["verdict"] == "incorrect"]
core_partial = [r for r in judgments if r["verdict"] == "partially_correct"]
add_calib(core_bad, "core_incorrect", tag="core")
add_calib(core_partial, "core_partially_correct", tag="core")
# 正确题按 split 分层各取 10
for sp in ("dev", "test"):
    add_calib([r for r in judgments if r["split"] == sp and r["verdict"] == "correct"][:10],
              f"core_correct_{sp}", tag="core")
# 空白题过采样 15（空白题在 gold 中全部属 adversarial）
blank_by_split = defaultdict(list)
for r in blank:
    blank_by_split[packets[r["id"]]["split"]].append(r)
for sp, rs in blank_by_split.items():
    add_calib(rs[:15], f"blank_{sp}", tag="blank")
# 变体非 correct 全取
add_calib([r for r in v_ans if r["verdict"] != "correct"], "variant_non_correct", tag="variant")
add_calib(v_abst, "variant_abstain", tag="variant")

# 若不足 60，从剩余 correct 核心题按 split 轮换补足
seen = {c["id"] for c in calib}
if len(calib) < 60:
    for r in judgments:
        if r["verdict"] == "correct" and r["id"] not in seen:
            calib.append({
                "id": r["id"], "group": "core", "stratum": "core_correct_fill",
                "split": r["split"], "verdict": r["verdict"],
                "judge_scores": {k: r[k] for k in SCORE_KEYS},
                "needs_human_review": True,
            })
            seen.add(r["id"])
        if len(calib) >= 60:
            break

assert len(calib) >= 60, len(calib)
calib_out = {
    "meta": {
        "purpose": "D 阶段人工盲评校准样本",
        "size": len(calib),
        "stratification": "过采样 incorrect / partially_correct / 空白题 / 非正确变体，"
                          "并按 dev/test/adversarial 分层",
        "agreement_metric": "QWK 或 ICC（有序分数）；低于 0.6 需修订 rubric 后重评，"
                            "正式验收建议 >= 0.7",
        "note": "样本仅列 id 与分层信息，人工评分时需回盲评包取问题/标准答案/RAG 回答，"
                "保持对 B 身份不可见。",
    },
    "samples": calib,
}
json.dump(calib_out, open(BASE / "calibration_sample.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)

print("judgments", len(judgments))
print("blank", blank_n, blank_dist)
print("variant", len(variant), verdict_dist(variant))
print("calibration", len(calib), dict(Counter(c["stratum"] for c in calib)))
print("core verdicts", verdict_dist(judgments))
print("citations", dict(sorted(cite.items())))
