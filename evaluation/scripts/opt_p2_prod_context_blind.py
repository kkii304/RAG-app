"""P2 步骤 1 盲评包：A=12000 预算答案，B=32000 预算答案，R1/R2 随机隐藏版本。

- 仅含可答题（dev 38）：按 rubric_v3 要点覆盖率逐点盲判；
- 空白题拒答由 judge 脚本机械判定（两臂同口径）；
- gold 要点优先读取 gold_v3_corrections.json 的修正版（s004/s008），并标注来源。
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "evaluation/datasets/marxism_v3"
OUT = ROOT / "evaluation/results/opt_p2_prod_context"


def load_outputs(path: Path) -> dict[str, dict]:
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    return {r["id"]: r for r in rows}


def key_points_with_corrections(gold: dict[str, dict]) -> tuple[dict[str, list[str]], dict[str, str]]:
    corrections = json.load(open(DATA / "gold_v3_corrections.json", encoding="utf-8"))
    kp = {qid: g["key_points"] for qid, g in gold.items()}
    source = {qid: "gold_v3" for qid in gold}
    for c in corrections.get("corrections", []):
        corr_kp = (c.get("corrected") or {}).get("key_points")
        if corr_kp and c["id"] in kp:
            kp[c["id"]] = corr_kp
            source[c["id"]] = "gold_v3_corrections"
    return kp, source


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--subdir", default="", help="results subdirectory under OUT")
    ap.add_argument("--chunks", type=int, default=0, help="also split packet into N chunk files for parallel blind judging")
    args = ap.parse_args()
    out = OUT / args.subdir if args.subdir else OUT
    gold = {}
    for name in ("gold_v3.jsonl", "gold_v3_variants.jsonl"):
        for line in (DATA / name).read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                gold[row["id"]] = row
    a = load_outputs(out / "arm_A_12000" / "outputs_A.jsonl")
    b = load_outputs(out / "arm_B_32000" / "outputs_B.jsonl")
    ids = [qid for qid in a if qid in b and gold[qid]["task_type"] != "no_answer"]
    kp, kp_source = key_points_with_corrections(gold)
    rng = random.Random(20261218)
    items = []
    for qid in ids:
        pair = [("A", a[qid]["answer"]), ("B", b[qid]["answer"])]
        rng.shuffle(pair)
        items.append({
            "id": qid,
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
    (out / "blind_packet.json").write_text(
        json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    print("blind items", len(items), "out", out, flush=True)
    if args.chunks > 0:
        chunk_dir = out / "blind_chunks"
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
    for it in items:
        print(it["id"], it["task_type"], "R1", it["r1_label"], "R2", it["r2_label"],
              "kp", len(it["key_points"]), it["key_points_source"], flush=True)


if __name__ == "__main__":
    main()
