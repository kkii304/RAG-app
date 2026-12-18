from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path


DATASET_DIR = Path(__file__).resolve().parents[1] / "datasets" / "marxism_v1"


def load_jsonl(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "\n".join(
            json.dumps(row, ensure_ascii=False, separators=(",", ":"))
            for row in rows
        )
        + "\n",
        encoding="utf-8",
    )


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    pilot_path = DATASET_DIR / "pilot_50_candidate.jsonl"
    variants_path = DATASET_DIR / "pilot_variants_10_candidate.jsonl"
    pilot = load_jsonl(pilot_path)
    variants = load_jsonl(variants_path)
    for row in pilot + variants:
        row["review_status"] = "approved"
        row["approved_at"] = date.today().isoformat()
        row["approved_by"] = "business_owner_via_chat"
    write_jsonl(pilot_path, pilot)
    write_jsonl(variants_path, variants)

    approval = {
        "dataset": "marxism_v1",
        "phase": "pilot",
        "pilot_count": len(pilot),
        "variant_count": len(variants),
        "approved_at": date.today().isoformat(),
        "approved_by": "business_owner_via_chat",
        "pilot_sha256": sha256(pilot_path),
        "variants_sha256": sha256(variants_path),
        "rubric": "scoring_rubric_v1",
    }
    (DATASET_DIR / "pilot_approval.json").write_text(
        json.dumps(approval, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(approval, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
