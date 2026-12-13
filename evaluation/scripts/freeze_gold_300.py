from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DATASET_DIR = ROOT / "evaluation" / "datasets" / "marxism_v1"


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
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


def evidence_ids(row: dict[str, Any]) -> set[str]:
    return {
        chunk_id
        for evidence in row.get("evidence", [])
        for ids in evidence.get("chunk_ids_by_index", {}).values()
        for chunk_id in ids
    }


def build_components(rows: list[dict[str, Any]]) -> list[list[int]]:
    parent = list(range(len(rows)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    by_chunk: dict[str, list[int]] = defaultdict(list)
    for index, row in enumerate(rows):
        for chunk_id in evidence_ids(row):
            by_chunk[chunk_id].append(index)
    for indexes in by_chunk.values():
        for index in indexes[1:]:
            union(indexes[0], index)
    groups: dict[int, list[int]] = defaultdict(list)
    for index in range(len(rows)):
        groups[find(index)].append(index)
    return list(groups.values())


def main() -> None:
    rows = load_jsonl(DATASET_DIR / "gold_300_candidate.jsonl")
    variants = load_jsonl(
        DATASET_DIR / "gold_variants_20_30_candidate.jsonl"
    )
    if len(rows) != 300:
        raise RuntimeError(f"Expected 300 gold rows, got {len(rows)}")
    if not 20 <= len(variants) <= 30:
        raise RuntimeError(f"Expected 20-30 variants, got {len(variants)}")

    answerable_indexes = [
        index
        for index, row in enumerate(rows)
        if row["task_type"] != "no_answer"
    ]
    answerable_rows = [rows[index] for index in answerable_indexes]
    components = build_components(answerable_rows)

    states: dict[tuple[int, int], tuple[int, list[int]]] = {(0, 0): (0, [])}
    for component_index, component in enumerate(components):
        component_rows = [answerable_rows[index] for index in component]
        size = len(component_rows)
        multihop = sum(
            1
            for row in component_rows
            if row["task_type"] == "multihop"
        )
        cost_dev = sum(1 for row in component_rows if row["split"] != "dev")
        cost_test = sum(1 for row in component_rows if row["split"] == "dev")
        next_states = dict(states)
        for (total, multi_total), (cost, chosen) in states.items():
            new_total = total + size
            new_multi = multi_total + multihop
            if new_total > 120 or new_multi > 60:
                continue
            key = (new_total, new_multi)
            candidate = (cost + cost_dev, chosen + [component_index])
            current = next_states.get(key)
            if current is None or candidate[0] < current[0]:
                next_states[key] = candidate
        states = next_states
    if (120, 60) not in states:
        raise RuntimeError("Could not partition evidence groups into 120/60 dev")
    _, dev_component_indexes = states[(120, 60)]
    dev_set = set(dev_component_indexes)

    old_splits = {
        row["id"]: row["split"] for row in answerable_rows
    }
    changed = 0
    for component_index, component in enumerate(components):
        split = "dev" if component_index in dev_set else "test"
        for local_index in component:
            row = answerable_rows[local_index]
            if row["split"] != split:
                changed += 1
            row["split"] = split

    for index, row in zip(answerable_indexes, answerable_rows):
        rows[index] = row
    for row in rows:
        if row["task_type"] == "no_answer":
            row["split"] = "adversarial"
        row["review_status"] = "approved"
        row["approved_at"] = date.today().isoformat()
        row["approved_by"] = "business_owner_via_chat"
    for variant in variants:
        variant["review_status"] = "approved"
        variant["approved_at"] = date.today().isoformat()
        variant["approved_by"] = "business_owner_via_chat"

    dev_chunks = {
        chunk_id
        for row in rows
        if row["split"] == "dev"
        for chunk_id in evidence_ids(row)
    }
    test_chunks = {
        chunk_id
        for row in rows
        if row["split"] == "test"
        for chunk_id in evidence_ids(row)
    }
    overlap = dev_chunks.intersection(test_chunks)
    if overlap:
        raise RuntimeError(f"Evidence leakage remains: {sorted(overlap)[:20]}")

    gold_path = DATASET_DIR / "gold_300.jsonl"
    variants_path = DATASET_DIR / "gold_variants_20_30.jsonl"
    write_jsonl(gold_path, rows)
    write_jsonl(variants_path, variants)

    blind_core = [
        {
            "id": row["id"],
            "question": row["question"],
            "history": row.get("history", []),
            "tenant_id": row["tenant_id"],
            "allowed_document_ids": row["allowed_document_ids"],
        }
        for row in rows
    ]
    blind_variants = [
        {
            "id": row["id"],
            "question": row["question"],
            "history": row.get("history", []),
            "tenant_id": row["tenant_id"],
            "allowed_document_ids": row["allowed_document_ids"],
        }
        for row in variants
    ]
    blind_core_path = DATASET_DIR / "questions_blind_300.jsonl"
    blind_all_path = DATASET_DIR / "questions_blind_all.jsonl"
    write_jsonl(blind_core_path, blind_core)
    write_jsonl(blind_all_path, blind_core + blind_variants)

    split_manifest = {
        "dataset": "marxism_v1",
        "created_at": date.today().isoformat(),
        "group_by": "connected_evidence_chunks",
        "split_changed_rows": changed,
        "splits": dict(sorted(Counter(row["split"] for row in rows).items())),
        "task_splits": {
            split: dict(
                sorted(
                    Counter(
                        row["task_type"]
                        for row in rows
                        if row["split"] == split
                    ).items()
                )
            )
            for split in ("dev", "test", "adversarial")
        },
        "dev_test_chunk_overlap": len(overlap),
        "test_question_ids": [
            row["id"] for row in rows if row["split"] == "test"
        ],
        "test_chunk_ids": sorted(test_chunks),
        "hashes": {
            "gold_300": sha256(gold_path),
            "variants": sha256(variants_path),
            "questions_blind_300": sha256(blind_core_path),
            "questions_blind_all": sha256(blind_all_path),
        },
    }
    (DATASET_DIR / "split_manifest.json").write_text(
        json.dumps(split_manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (DATASET_DIR / "test_freeze_manifest.json").write_text(
        json.dumps(
            {
                "frozen_at": date.today().isoformat(),
                "question_count": len(split_manifest["test_question_ids"]),
                "question_ids": split_manifest["test_question_ids"],
                "chunk_ids": split_manifest["test_chunk_ids"],
                "gold_sha256": split_manifest["hashes"]["gold_300"],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (DATASET_DIR / "gold_300_approval.json").write_text(
        json.dumps(
            {
                "dataset": "marxism_v1",
                "phase": "gold_300",
                "query_count": len(rows),
                "variant_count": len(variants),
                "approved_at": date.today().isoformat(),
                "approved_by": "business_owner_via_chat",
                "gold_sha256": split_manifest["hashes"]["gold_300"],
                "variants_sha256": split_manifest["hashes"]["variants"],
                "split_changed_rows": changed,
                "evidence_leakage_count": len(overlap),
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    dataset = json.loads(
        (DATASET_DIR / "dataset.json").read_text(encoding="utf-8")
    )
    dataset["queries"] = "gold_300.jsonl"
    (DATASET_DIR / "dataset.json").write_text(
        json.dumps(dataset, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(split_manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
