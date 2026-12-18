"""P2 步骤1 汇总（只读）：输出上限截断统计 + 盲评结果并排。

对每个结果根目录（默认 900 初始筛 + screen_mt2000 复筛）统计两臂：
答案长度、finish_reason 分布、句末无终止符比例、空白题拒答率；若存在
screen_results.json 则并排总体分组指标。结果写 OUT/output_cap_summary.json。
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "evaluation/results/opt_p2_prod_context"
REFUSAL_KEYS = ("无法回答", "依据不足", "知识源无法回答", "没有给出", "未出现", "找不到")
TERMINAL = re.compile(r"[。！？!?\.…][”」』）\)]?$")
ARM_DIRS = {"A": "arm_A_12000", "B": "arm_B_32000"}


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def arm_stats(records: list[dict]) -> dict:
    answerable = [r for r in records if r.get("task_type") != "no_answer"]
    blank = [r for r in records if r.get("task_type") == "no_answer"]
    lens = [len(r["answer"]) for r in answerable]
    finish: dict[str, int] = {}
    for r in records:
        key = r.get("finish_reason") or "unknown"
        finish[key] = finish.get(key, 0) + 1
    no_punct = sum(1 for r in answerable if not TERMINAL.search(r["answer"].rstrip()))
    blank_ok = sum(1 for r in blank if any(k in r["answer"] for k in REFUSAL_KEYS))
    return {
        "n_records": len(records),
        "n_answerable": len(answerable),
        "n_blank": len(blank),
        "answer_len_avg": round(sum(lens) / len(lens), 1) if lens else 0,
        "answer_len_min": min(lens) if lens else 0,
        "answer_len_max": max(lens) if lens else 0,
        "finish_reason": finish,
        "answerable_no_terminal_punct": no_punct,
        "blank_refusal_keyword": blank_ok,
        "blank_refusal_rate": round(blank_ok / len(blank), 4) if blank else 0.0,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--roots", nargs="*", default=["screen_mt900=.", "screen_mt2000=screen_mt2000"])
    ap.add_argument("--out-name", default="output_cap_summary.json")
    args = ap.parse_args()

    summary: dict = {}
    for spec in args.roots:
        label, _, sub = spec.partition("=")
        root = OUT / sub if sub not in {"", "."} else OUT
        entry: dict = {"root": str(root), "arms": {}}
        for arm, dirname in ARM_DIRS.items():
            path = root / dirname / f"outputs_{arm}.jsonl"
            if not path.exists():
                continue
            meta_path = root / dirname / f"meta_{arm}.json"
            meta = json.load(open(meta_path, encoding="utf-8")) if meta_path.exists() else {}
            entry["arms"][arm] = {
                "budget": meta.get("budget"),
                "max_tokens": meta.get("max_tokens"),
                "stats": arm_stats(load_jsonl(path)),
            }
        sr_path = root / "screen_results.json"
        if sr_path.exists():
            sr = json.load(open(sr_path, encoding="utf-8"))
            entry["screen_results"] = {
                "groups": sr["groups"],
                "blank_refusal": {a: {k: sr["blank_refusal"][a][k] for k in ("n", "correct_refusal", "rate")}
                                  for a in sr["blank_refusal"]},
                "paired": sr["paired"],
                "verdict": sr["verdict"],
            }
        summary[label] = entry
        print("==", label, root, flush=True)
        for arm, info in entry["arms"].items():
            print(" ", arm, info["stats"], flush=True)
        if "screen_results" in entry:
            sr = entry["screen_results"]["groups"]
            for gname in ("all_problem", "multihop", "single_doc"):
                print("  group", gname,
                      "A", sr[gname]["A"]["strict_correct_rate"], sr[gname]["A"]["mean_coverage"],
                      "B", sr[gname]["B"]["strict_correct_rate"], sr[gname]["B"]["mean_coverage"], flush=True)
            print("  paired", entry["screen_results"]["paired"], flush=True)
            print("  verdict", entry["screen_results"]["verdict"], flush=True)

    out_path = OUT / args.out_name
    out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("wrote", out_path, flush=True)


if __name__ == "__main__":
    main()
