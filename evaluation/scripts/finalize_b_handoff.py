from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DATASET_DIR = ROOT / "evaluation" / "datasets" / "marxism_v1"
RUN_DIR = ROOT / "evaluation" / "results" / "gold_v1_b"


def load_jsonl(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main() -> None:
    gold = load_jsonl(DATASET_DIR / "gold_300.jsonl")
    variants = load_jsonl(DATASET_DIR / "gold_variants_20_30.jsonl")
    outputs = load_jsonl(RUN_DIR / "rag_outputs.jsonl")
    expected_ids = {row["id"] for row in gold + variants}
    output_ids = {row["id"] for row in outputs}
    manifest = {
        "phase": "B",
        "status": "complete",
        "completed_at": date.today().isoformat(),
        "core_question_count": len(gold),
        "variant_count": len(variants),
        "output_count": len(outputs),
        "missing_ids": sorted(expected_ids - output_ids),
        "extra_ids": sorted(output_ids - expected_ids),
        "hashes": {
            "gold_300": sha256(DATASET_DIR / "gold_300.jsonl"),
            "variants": sha256(DATASET_DIR / "gold_variants_20_30.jsonl"),
            "rag_outputs": sha256(RUN_DIR / "rag_outputs.jsonl"),
            "config": sha256(RUN_DIR / "config.json"),
            "retrieval_metrics": sha256(RUN_DIR / "retrieval_metrics.json"),
        },
        "c_phase": {
            "started": False,
            "status": "deferred_until_model_replacement",
        },
    }
    if manifest["missing_ids"] or manifest["extra_ids"]:
        raise RuntimeError("B output IDs do not match frozen gold")
    (RUN_DIR / "b_handoff_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
