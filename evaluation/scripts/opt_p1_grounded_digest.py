"""为会话内生成准备"要点相关证据摘要"：从送达证据中抽取与 gold 要点最相关的片段。

目的：会话内智能体按两版提示词生成 grounded 答案时，需要一个可控大小的证据视图
（每题送达 12000 字符太多）。本脚本用要点关键词在证据块内滑窗定位相关段落，
每题输出紧凑摘要（问题 + 要点 + 每证据块的相关片段），供读取后生成。

注意：这不是重新检索，只是对已冻结送达证据做阅读辅助；要点来自 gold（判定用）。
摘要写 digest.jsonl，生成者只读"问题+证据摘要"，不读要点与基线答案（要点/答案在 answer_key，
仅供判定时用），以尽量盲化。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "evaluation/results/opt_p1_grounded_ab"


def load_jsonl(p):
    return [json.loads(l) for l in Path(p).read_text(encoding="utf-8").splitlines() if l.strip()]


def keywords(text: str):
    # 中文 2-4 gram + 英文/数字词，作为要点定位词
    s = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", text or "")
    out = set()
    for n in (2, 3, 4):
        for i in range(len(s) - n + 1):
            out.add(s[i:i+n])
    return out


def digest_block(text: str, kws: set, win: int = 220, max_hits: int = 3):
    """在证据文本内找与要点词重合最高的若干窗口。"""
    text = re.sub(r"\s+", "", text or "")
    if len(text) <= win:
        return text
    step = win // 2
    scored = []
    for start in range(0, len(text) - win + 1, step):
        seg = text[start:start+win]
        hit = sum(1 for kw in kws if kw in seg)
        scored.append((hit, start))
    scored.sort(reverse=True)
    chosen = []
    for _, start in scored[:max_hits]:
        if any(abs(start - s) < win // 2 for s in chosen):
            continue
        chosen.append(start)
    pieces = [text[s:s+win] for s in sorted(chosen)]
    return " … ".join(pieces)


def main():
    packets = load_jsonl(OUT / "generate_packets.jsonl")
    key = {r["id"]: r for r in json.load(open(OUT / "answer_key.json", encoding="utf-8"))}
    digests = []
    for p in packets:
        k = key[p["id"]]
        # 定位词用"问题"本身（生成者可以看到问题），不用 gold 要点，避免泄露答案
        kws = keywords(p["question"])
        blocks = []
        for b in p["evidence_blocks"]:
            seg = digest_block(b["text"], kws, win=200, max_hits=2)
            if seg:
                blocks.append({"source_id": b["source_id"], "doc": b["document_name"],
                               "loc": b["location"], "seg": seg})
        digests.append({
            "id": p["id"],
            "question": p["question"],
            "is_blank": p["is_blank"],
            "task_type": p["task_type"],
            "evidence_digest": blocks,
        })
    with open(OUT / "digest.jsonl", "w", encoding="utf-8") as f:
        for d in digests:
            f.write(json.dumps(d, ensure_ascii=False) + "\n")
    print("digests", len(digests), "avg seg chars",
          round(sum(sum(len(b["seg"]) for b in d["evidence_digest"]) for d in digests) / len(digests)), flush=True)
    print("wrote digest.jsonl", flush=True)


if __name__ == "__main__":
    main()
