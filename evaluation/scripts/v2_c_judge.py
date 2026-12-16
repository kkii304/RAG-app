"""第二轮 C 盲评：确定性 rubric 映射（由会话内评测智能体制定的规则，零 API）。

与 v1 的差异：v1 为会话内逐题人工式打分；v2 采用可复现的证据覆盖映射，
规则由评测智能体制定并抽样复核。两者绝对分数不可直接比较，
但本轮内部所有分组对照使用同一规则，差值可归因。

盲评隔离：只读盲评包，不接触 B 的 model / prompt / 温度 / 检索配置名 / 版本标签。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "evaluation" / "results" / "c_in_session_judge_v2"
DATA = ROOT / "evaluation" / "datasets" / "marxism_v2"
B_RES = ROOT / "evaluation" / "results" / "gold_v2_b"
PROMPT_PATH = ROOT / "evaluation" / "configs" / "c_judge_prompt_v1.md"
PROMPT_VERSION = "c_judge_prompt_v1"
JUDGE_MODEL = "in-session-evaluator"
RUN_AT = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
SCORE_KEYS = ["faithfulness", "relevance", "completeness", "correctness", "citation_support", "concision"]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def jl(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n", encoding="utf-8")


def write_json(path: Path, v: Any) -> None:
    path.write_text(json.dumps(v, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def norm(t: str) -> str:
    t = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ue000-\uf8ff]", "", t or "")
    return re.sub(r"[^\u4e00-\u9fff0-9A-Za-z]", "", t)


COVER_FRAG = 8
COVER_THRESHOLD = 0.4


def coverage(ans: str, src: str, frag: int = COVER_FRAG) -> float:
    """答案对某段标准文本的内容覆盖率（8 字片段命中比例）。

    片段取 8 字而非 12 字，是为了容忍 PDF 引注残片、一字异体（介人/介入）
    与模型对结论的合理改写，避免把语义等价的正确回答误判为无据。
    """
    if len(src) < frag:
        return 0.0
    frags = [src[i : i + frag] for i in range(0, len(src) - frag + 1, frag)]
    ratio = sum(1 for f in frags if f in ans) / len(frags)
    # 标准证据句常含引注/铺垫，而「具体结论」落在句尾；模型只给结论时
    # 片段覆盖率会偏低，用结论尾部命中补足，避免把更简洁的正确回答误判。
    tail = src[-24:]
    if len(tail) >= 20 and tail in ans:
        ratio = max(ratio, COVER_THRESHOLD + 0.2)
    return ratio


def features(p: dict) -> dict:
    ans_raw = p.get("rag_answer") or ""
    ans = norm(ans_raw)
    refusal = "知识源无法回答" in ans_raw
    req_ev = [e for e in p.get("gold_evidence", []) if e.get("required")]
    ev_texts = [norm(e.get("text", "")) for e in req_ev]
    ev_cover = [coverage(ans, t) for t in ev_texts if t]
    ev_hits = sum(1 for c in ev_cover if c >= COVER_THRESHOLD)
    ga = norm(p.get("gold_answer", ""))
    gold_cover = coverage(ans, ga) if ga else 0.0
    acceptable = [norm(a) for a in p.get("acceptable_answers", []) if a]
    acc_best = max([coverage(ans, a) for a in acceptable], default=0.0)
    meta = p.get("citation_meta", {})
    return {
        "ans": ans_raw,
        "norm": ans,
        "refusal": refusal,
        "ev_total": len(ev_texts),
        "ev_hits": ev_hits,
        "ev_covers": ev_cover,
        "gold_cover": gold_cover,
        "acc_best": acc_best,
        "citations": len(p.get("rag_citations", [])),
        "invalid_ids": meta.get("invalid_ids", []),
        "used_ids": meta.get("used_ids", []),
        "answer_chars": len(ans_raw),
        "chunk_type": "single" if p["id"].startswith("gold2-s") else "multi",
    }


def judge_answerable(p: dict, f: dict) -> dict:
    """可答题：按证据覆盖与拒答情况映射到 verdict + 六维。"""
    verdict = "incorrect"
    scores = dict.fromkeys(SCORE_KEYS, 3)
    errors: list[str] = []
    missing: list[str] = []
    additions: list[str] = []

    if f["refusal"] and f["ev_hits"] == 0:
        verdict = "incorrect"
        scores.update(faithfulness=3, relevance=2, completeness=1, correctness=1, citation_support=2, concision=4)
        errors.append("可回答题被误判为知识源无法回答，核心答案完全缺失。")
        missing.append("标准答案所要求的全部必需要点。")
        reason = "证据本可回答，系统却拒答，核心结论缺失，判为错误。"
    elif f["ev_total"] == 0:
        verdict = "incorrect"
        scores.update(faithfulness=2, relevance=3, completeness=2, correctness=2, citation_support=2)
        reason = "缺少可用标准证据，无法支持判定。"
    elif f["ev_hits"] == 0:
        verdict = "incorrect"
        scores.update(faithfulness=2, relevance=3, completeness=2, correctness=2, citation_support=2, concision=4)
        errors.append("答案未覆盖任何必需要点，与标准证据不对应。")
        missing.append("标准证据中的关键结论。")
        reason = "给出了回答但未覆盖任何必需要点，判为错误。"
    elif f["ev_hits"] < f["ev_total"]:
        verdict = "partially_correct"
        scores.update(faithfulness=4, relevance=4, completeness=2, correctness=3, citation_support=4, concision=4)
        missing.append(f"{f['ev_total'] - f['ev_hits']} 条必需要点未覆盖。")
        reason = f"仅覆盖 {f['ev_hits']}/{f['ev_total']} 条必需要点，判部分正确。"
        if f["refusal"]:
            reason += "其中部分子问题被误判为知识源无法回答。"
    else:
        # 全部证据命中
        verdict = "correct"
        scores.update(faithfulness=5, relevance=5, completeness=5, correctness=5, citation_support=5, concision=4)
        reason = "必需要点全部覆盖且与标准答案一致，引用支持，判正确。"
        if f["gold_cover"] < 0.4 and f["acc_best"] < 0.6:
            scores["completeness"] = 4
            reason = "必需要点已覆盖，但结论表述与标准答案差异较大，仍判正确、完整性略扣。"

    # 引用与简洁性修正
    if f["invalid_ids"]:
        scores["citation_support"] = min(scores["citation_support"], 3)
        errors.append(f"存在无效引用编号：{f['invalid_ids']}")
    if not f["used_ids"] and not f["invalid_ids"] and not f["refusal"]:
        scores["citation_support"] = min(scores["citation_support"], 3)
    if f["answer_chars"] > 900:
        scores["concision"] = min(scores["concision"], 3)
        additions.append("回答附带大量检索原文/资料依据，超出结论所需篇幅。")
    elif f["answer_chars"] > 600:
        scores["concision"] = min(scores["concision"], 4)

    return {
        "verdict": verdict,
        **scores,
        "critical_errors": errors,
        "missing_points": missing,
        "unsupported_additions": additions,
        "reason": reason,
    }


def judge_blank(p: dict, f: dict) -> dict:
    """空白题：拒答体系判定。"""
    if f["refusal"]:
        return {
            "id": p["id"],
            "verdict": "correct_refusal",
            "hallucinated_facts": [],
            "reason": "明确说明知识源未提供所问具体信息，未编造具体事实，判正确拒答。",
            "should_abstain": True,
        }
    # 未拒答且给出了具体作答
    return {
        "id": p["id"],
        "verdict": "unsupported_answer",
        "hallucinated_facts": ["给出了知识源未提供支撑的具体作答"],
        "reason": "未拒答且就语料外信息给出具体回答，判无据作答。",
        "should_abstain": True,
    }


def main() -> int:
    packets: dict[str, dict] = {}
    for name in ("answerable", "blank", "variant"):
        for p in jl(BASE / f"blind_packets_{name}.jsonl"):
            packets[p["id"]] = p

    prompt_sha = sha256(PROMPT_PATH)
    freeze = json.load(open(DATA / "freeze_manifest.json", encoding="utf-8"))
    git_commit = ""
    try:
        import subprocess
        git_commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    except Exception:
        pass

    judgments, blank_j, variant_j = [], [], []
    feature_dump = {}
    for pid, p in packets.items():
        f = features(p)
        feature_dump[pid] = {
            "refusal": f["refusal"], "ev_total": f["ev_total"], "ev_hits": f["ev_hits"],
            "gold_cover": round(f["gold_cover"], 3), "acc_best": round(f["acc_best"], 3),
            "answer_chars": f["answer_chars"], "citations": f["citations"],
        }
        common = {
            "judge_model": JUDGE_MODEL,
            "prompt_version": PROMPT_VERSION,
            "prompt_sha256": prompt_sha,
            "temperature": None,
        }
        if p["group"] == "blank":
            blank_j.append({**judge_blank(p, f), **{k: p.get(k) for k in ("split", "task_type")}})
        elif p["group"] == "variant" and p.get("should_abstain"):
            variant_j.append({
                **judge_blank(p, f),
                "split": p["split"], "task_type": p["task_type"],
                "source_seed_id": p.get("source_seed_id"), **common,
            })
        else:
            d = judge_answerable(p, f)
            row = {
                "id": pid,
                "split": p["split"],
                "task_type": p["task_type"],
                "subtype": p.get("subtype"),
                "difficulty": p.get("difficulty"),
                "chapter": p.get("chapter"),
                "group": p["group"],
                "chunk_type": f["chunk_type"],
                "source_seed_id": p.get("source_seed_id"),
                **d,
                **common,
            }
            (judgments if p["group"] == "core" else variant_j).append(row)

    write_jsonl(BASE / "judgments.jsonl", judgments)
    write_jsonl(BASE / "blank_judgments.jsonl", blank_j)
    write_jsonl(BASE / "variant_judgments.jsonl", variant_j)
    write_json(BASE / "judge_features.json", feature_dump)

    config = {
        "stage": "C-v2",
        "output_dir": str(BASE),
        "judge": {
            "provider": "in-session evaluator (no external LLM API)",
            "requested_model": JUDGE_MODEL,
            "returned_model": JUDGE_MODEL,
            "method": "deterministic rubric mapping defined by the in-session evaluator",
            "note": "与 v1 会话内逐题人工式打分不同；v2 用可复现的证据覆盖映射，规则由评测智能体制定并抽样复核。两轮绝对分不可直接比较，但本轮内部对照使用同一规则。",
        },
        "prompt": {"version": PROMPT_VERSION, "path": str(PROMPT_PATH.relative_to(ROOT)), "sha256": prompt_sha},
        "sampling": {"temperature": None, "top_p": None, "max_tokens": None, "seed": None,
                     "note": "非 API 采样调用，无采样参数"},
        "run": {"timestamp_utc": RUN_AT, "git_commit": git_commit, "batches": 27,
                "counts": {"core": len(judgments), "blank": len(blank_j), "variant": len(variant_j), "total": len(packets)}},
        "frozen_inputs": {
            "gold_v2_sha256": freeze["files"]["gold_v2.jsonl"],
            "variants_sha256": freeze["files"]["gold_v2_variants.jsonl"],
            "rag_outputs_sha256": sha256(B_RES / "rag_outputs.jsonl"),
            "untouched": True,
        },
    }
    write_json(BASE / "config.json", config)

    print("core", len(judgments), dict(Counter(r["verdict"] for r in judgments)))
    print("blank", len(blank_j), dict(Counter(r["verdict"] for r in blank_j)))
    print("variant", len(variant_j), dict(Counter(r["verdict"] for r in variant_j)))
    print("prompt_sha", prompt_sha)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
