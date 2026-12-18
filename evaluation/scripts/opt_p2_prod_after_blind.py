"""P2 步骤 3 盲评包：before=冻结 v3 B 答案，after=当前生产配置答案，R1/R2 随机隐藏版本。

- 可答题 100（75 核心 + 25 变体）：按 rubric_v3 要点覆盖率逐点盲判；
- 空白题 50 拒答由 judge 脚本机械判定（两侧同口径）；
- gold 要点优先读取 gold_v3_corrections.json 的修正版（s004/s008），并标注来源。
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = ROOT / "evaluation/results/opt_p2_prod_after"

import sys
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from evaluation.scripts.opt_p2_prod_context_blind import key_points_with_corrections  # noqa: E402


def load_jsonl(path: Path) -> dict[str, dict]:
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    return {r["id"]: r for r in rows}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chunks", type=int, default=0, help="split packet into N chunk files for parallel blind judging")
    args = ap.parse_args()
    gold = {}
    for name in ("gold_v3.jsonl", "gold_v3_variants.jsonl"):
        for line in (DATA / name).read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                gold[row["id"]] = row
    before = load_jsonl(RUN / "rag_outputs.jsonl")
    after = load_jsonl(OUT / "arm_after" / "outputs_after.jsonl")
    ids = [qid for qid in before if qid in after and gold[qid]["task_type"] != "no_answer"]
    assert len(ids) == 100, len(ids)
    kp, kp_source = key_points_with_corrections(gold)
    rng = random.Random(20261219)
    items = []
    for qid in ids:
        pair = [("before", before[qid]["answer"]), ("after", after[qid]["answer"])]
        rng.shuffle(pair)
        items.append({
            "id": qid,
            "group": "core" if not qid.startswith("gold3-var-") else "variant",
            "task_type": gold[qid]["task_type"],
            "split": gold[qid].get("split"),
            "question": gold[qid]["question"],
            "key_points": kp[qid],
            "key_points_source": kp_source[qid],
            "r1_label": pair[0][0],
            "r1_answer": pair[0][1],
            "r2_label": pair[1][0],
            "r2_answer": pair[1][1],
        })
    (OUT / "blind_packet.json").write_text(
        json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    print("blind items", len(items), "out", OUT, flush=True)
    if args.chunks > 0:
        chunk_dir = OUT / "blind_chunks"
        chunk_dir.mkdir(parents=True, exist_ok=True)
        for old in chunk_dir.glob("chunk_*.json"):
            old.unlink()
        size = (len(items) + args.chunks - 1) // args.chunks
        for ci in range(args.chunks):
            part = items[ci * size:(ci + 1) * size]
            if not part:
                continue
            path = chunk_dir / f"chunk_{ci + 1:02d}.json"
            path.write_text(json.dumps(part, ensure_ascii=False, indent=2), encoding="utf-8")
            print("chunk", path.name, "n", len(part), "ids", part[0]["id"], "..", part[-1]["id"], flush=True)


if __name__ == "__main__":
    main()