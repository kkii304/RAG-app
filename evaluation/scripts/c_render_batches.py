"""把盲评包渲染成分批的可读文本，供评测模型逐题评分。

批次文件只呈现评分模型可见字段，不含任何 B 身份信息。
"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
C_DIR = ROOT / "evaluation" / "results" / "c_in_session_judge"
BATCH_DIR = C_DIR / "batches"
BATCH_DIR.mkdir(parents=True, exist_ok=True)
BATCH_SIZE = 12


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def clip(text: str, limit: int) -> str:
    text = (text or "").replace("\r", "")
    return text if len(text) <= limit else text[:limit] + f"…[截断,共{len(text)}字]"


def render(p: dict[str, Any]) -> str:
    g = "空白题" if p["group"] == "blank" else ("口语变体" if p["group"] == "variant" else "核心题")
    lines = [
        f"### {p['id']}  [{g} | {p.get('split')} | {p.get('task_type')} | {p.get('difficulty')} | {p.get('chapter')}]",
        f"问题：{p.get('question')}",
        f"标准答案：{p.get('gold_answer')}",
    ]
    if p.get("gold_evidence"):
        lines.append("标准证据（required 为必含要点）：")
        for i, ev in enumerate(p["gold_evidence"], 1):
            lines.append(f"  [E{i}][required={ev['required']}][PDF第{ev.get('pdf_page')}页] {clip(ev['text'], 700)}")
    else:
        lines.append("标准证据：无（本题为不可回答题）")
    lines.append(f"RAG回答：{clip(p.get('rag_answer'), 2000)}")
    if p.get("rag_citations"):
        lines.append("RAG引用（引用编号是否真正支持主张需逐条核对）：")
        for c in p["rag_citations"]:
            lines.append(f"  [{c['id']}][{c.get('location')}] {clip(c.get('text'), 650)}")
    else:
        lines.append("RAG引用：无")
    cm = p.get("citation_meta", {})
    lines.append(f"引用编号状态：used={cm.get('used_ids')} valid={cm.get('valid_ids')} invalid={cm.get('invalid_ids')}")
    return "\n".join(lines) + "\n"


def main() -> int:
    manifest = []
    for name in ("answerable", "blank", "variant"):
        packets = load_jsonl(C_DIR / f"blind_packets_{name}.jsonl")
        for bi in range(0, len(packets), BATCH_SIZE):
            chunk = packets[bi : bi + BATCH_SIZE]
            fname = f"judge_{name}_{bi // BATCH_SIZE + 1:02d}.txt"
            (BATCH_DIR / fname).write_text(
                "\n".join(render(p) for p in chunk), encoding="utf-8"
            )
            manifest.append({"file": fname, "group": name, "ids": [p["id"] for p in chunk]})
    (BATCH_DIR / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"wrote {len(manifest)} batches:")
    for m in manifest:
        print(f"  {m['file']:26s} {m['group']:11s} {m['ids'][0]}..{m['ids'][-1]} ({len(m['ids'])})")


if __name__ == "__main__":
    raise SystemExit(main())
