"""只读辅助：为盲评生成紧凑视图。对每个 key_point，用本地 bge 余弦相似度
从 R1/R2 答案中抽取最相关的若干句子，供会话内裁判逐点判定 hit/partial/miss。
不写任何评测产物，只输出 judge_view.json / judge_view.txt。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_SETTINGS  # noqa: E402
from app.embeddings import embed_texts  # noqa: E402

OUT = ROOT / "evaluation/results/opt_p2_prod_after"
CHUNKS = OUT / "blind_chunks"
SENT_SPLIT = re.compile(r"(?<=[。！？；\n])")


def sentences(text: str) -> list[str]:
    parts = [s.strip() for s in SENT_SPLIT.split(text) if s.strip()]
    # merge very short fragments
    merged: list[str] = []
    for s in parts:
        if merged and len(s) < 30:
            merged[-1] += s
        else:
            merged.append(s)
    return merged


def main() -> None:
    chunk_files = sorted(CHUNKS.glob("chunk_*.json"))
    items = []
    for f in chunk_files:
        items.extend(json.load(open(f, encoding="utf-8")))
    settings = DEFAULT_SETTINGS
    kps = []
    sents_by_answer: dict[str, list[str]] = {}
    for it in items:
        for kp in it["key_points"]:
            kps.append(kp)
        for tag in ("r1", "r2"):
            sents_by_answer[f"{it['id']}|{tag}"] = sentences(it[f"{tag}_answer"])
    all_sents = []
    sent_keys = []
    for key, ss in sents_by_answer.items():
        for idx, s in enumerate(ss):
            sent_keys.append((key, idx))
            all_sents.append(s)
    print("kps", len(kps), "sents", len(all_sents), flush=True)

    kp_vec = embed_texts(kps, settings, purpose="query")
    st_vec = embed_texts(all_sents, settings, purpose="document")
    kv = kp_vec.vectors
    sv = st_vec.vectors

    import numpy as np
    K = np.asarray(kv, dtype=np.float32)
    S = np.asarray(sv, dtype=np.float32)
    K = K / (np.linalg.norm(K, axis=1, keepdims=True) + 1e-9)
    S = S / (np.linalg.norm(S, axis=1, keepdims=True) + 1e-9)
    sims = K @ S.T  # kp x sent

    view = []
    txt_lines = []
    sent_key_list = [f"{k[0]}#{k[1]}" for k in sent_keys]
    for i, it in enumerate(items):
        entry = {"id": it["id"], "group": it["group"], "task_type": it["task_type"],
                 "question": it["question"], "key_points": it["key_points"], "sides": {}}
        txt_lines.append("=" * 90)
        txt_lines.append(f"ID {it['id']} | {it['group']} | {it['task_type']}")
        txt_lines.append("Q: " + it["question"])
        for pi, kp in enumerate(it["key_points"]):
            txt_lines.append(f"  KP{pi}: {kp}")
        for tag, label in (("r1", it["r1_label"]), ("r2", it["r2_label"])):
            sk = [j for j, k in enumerate(sent_keys) if k[0] == f"{it['id']}|{tag}"]
            picked = []
            for pi in range(len(it["key_points"])):
                kp_idx = sum(len(x["key_points"]) for x in items[:i]) + pi
                order = sorted(sk, key=lambda j: -sims[kp_idx, j])
                top = order[:3]
                for j in top:
                    if j not in [p["sent_idx"] for p in picked]:
                        picked.append({"kp": pi, "score": round(float(sims[kp_idx, j]), 3),
                                       "sent_idx": j, "text": all_sents[j]})
            picked.sort(key=lambda p: p["sent_idx"])
            entry["sides"][tag] = {"label": label, "picked": picked,
                                   "n_sent": len(sk), "chars": len(it[f"{tag}_answer"])}
            txt_lines.append(f"-- {label} ({tag}) n_sent={len(sk)} chars={len(it[f'{tag}_answer'])} --")
            for p in picked:
                txt_lines.append(f"  [KP{p['kp']} s={p['score']}] {p['text']}")
        view.append(entry)

    (OUT / "judge_view.json").write_text(json.dumps(view, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "judge_view.txt").write_text("\n".join(txt_lines), encoding="utf-8")
    print("wrote judge_view.txt lines", len(txt_lines), flush=True)


if __name__ == "__main__":
    main()
