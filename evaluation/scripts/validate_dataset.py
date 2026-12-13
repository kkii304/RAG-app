from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any


SPLITS = {"dev", "test", "adversarial"}
TASK_TYPES = {
    "single_doc_fact",
    "paraphrase",
    "multi_doc",
    "multihop",
    "multi_turn",
    "no_answer",
    "version_conflict",
    "table_numeric",
    "ocr",
    "permission",
    "long_document",
    "noisy",
}
CONFIDENTIALITY = {"public", "internal", "restricted"}


def load_json(path: Path, errors: list[str]) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        errors.append(f"缺少文件: {path}")
        return {}
    except json.JSONDecodeError as exc:
        errors.append(f"JSON 格式错误: {path}: {exc}")
        return {}
    if not isinstance(value, dict):
        errors.append(f"应为 JSON 对象: {path}")
        return {}
    return value


def load_jsonl(path: Path, errors: list[str]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        errors.append(f"缺少文件: {path}")
        return records
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"{path}:{line_number}: JSON 格式错误: {exc}")
            continue
        if not isinstance(value, dict):
            errors.append(f"{path}:{line_number}: 每行必须是 JSON 对象")
            continue
        value["_line"] = line_number
        records.append(value)
    return records


def non_empty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def validate(dataset_dir: Path, check_files: bool) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    manifest = load_json(dataset_dir / "dataset.json", errors)

    if manifest:
        if manifest.get("schema_version") != 1:
            errors.append("dataset.json: schema_version 必须为 1")
        for key in ("name", "language", "corpus_manifest", "queries", "corpus_root"):
            if not non_empty_string(manifest.get(key)):
                errors.append(f"dataset.json: 缺少非空字段 {key}")
        splits = manifest.get("splits")
        if not isinstance(splits, list) or not splits:
            errors.append("dataset.json: splits 必须是非空数组")
        elif set(splits) - SPLITS:
            errors.append(f"dataset.json: 未知 split: {sorted(set(splits) - SPLITS)}")
        if manifest.get("confidentiality") not in CONFIDENTIALITY:
            errors.append("dataset.json: confidentiality 值无效")

    corpus_manifest_name = manifest.get("corpus_manifest", "corpus_manifest.jsonl")
    queries_name = manifest.get("queries", "queries.jsonl")
    documents = load_jsonl(dataset_dir / str(corpus_manifest_name), errors)
    queries = load_jsonl(dataset_dir / str(queries_name), errors)

    document_by_id: dict[str, dict[str, Any]] = {}
    for document in documents:
        line = document.get("_line")
        document_id = document.get("id")
        if not non_empty_string(document_id):
            errors.append(f"corpus_manifest 第 {line} 行: id 为空")
            continue
        if document_id in document_by_id:
            errors.append(f"corpus_manifest 第 {line} 行: 重复文档 ID {document_id}")
            continue
        document_by_id[document_id] = document
        for key in ("path", "format", "title"):
            if not non_empty_string(document.get(key)):
                errors.append(
                    f"corpus_manifest 第 {line} 行: 缺少非空字段 {key}"
                )
        tenant_ids = document.get("tenant_ids")
        if not isinstance(tenant_ids, list) or not tenant_ids:
            errors.append(
                f"corpus_manifest 第 {line} 行: tenant_ids 必须是非空数组"
            )
        if document.get("classification") not in (None, *CONFIDENTIALITY):
            errors.append(
                f"corpus_manifest 第 {line} 行: classification 值无效"
            )

    corpus_root = dataset_dir / str(manifest.get("corpus_root", "documents"))
    if check_files:
        for document_id, document in document_by_id.items():
            relative_path = document.get("path")
            if not non_empty_string(relative_path):
                continue
            source_path = corpus_root / relative_path
            if not source_path.is_file():
                errors.append(
                    f"文档 {document_id}: 文件不存在 {source_path}"
                )
                continue
            expected_hash = document.get("sha256")
            if non_empty_string(expected_hash):
                actual_hash = file_sha256(source_path)
                if actual_hash.lower() != expected_hash.lower():
                    errors.append(
                        f"文档 {document_id}: SHA-256 不匹配，"
                        f"期望 {expected_hash}，实际 {actual_hash}"
                    )

    query_ids: set[str] = set()
    split_counts: Counter[str] = Counter()
    task_counts: Counter[str] = Counter()
    abstain_count = 0
    for query in queries:
        line = query.get("_line")
        query_id = query.get("id")
        if not non_empty_string(query_id):
            errors.append(f"queries 第 {line} 行: id 为空")
            continue
        if query_id in query_ids:
            errors.append(f"queries 第 {line} 行: 重复问题 ID {query_id}")
        query_ids.add(query_id)

        split = query.get("split")
        if split not in SPLITS:
            errors.append(f"问题 {query_id}: split 值无效")
        else:
            split_counts[str(split)] += 1

        task_type = query.get("task_type")
        if task_type not in TASK_TYPES:
            errors.append(f"问题 {query_id}: task_type 值无效")
        else:
            task_counts[str(task_type)] += 1

        for key in ("question", "tenant_id", "gold_answer"):
            if not isinstance(query.get(key), str):
                errors.append(f"问题 {query_id}: {key} 必须是字符串")
        if not non_empty_string(query.get("question")):
            errors.append(f"问题 {query_id}: question 不能为空")
        if not non_empty_string(query.get("tenant_id")):
            errors.append(f"问题 {query_id}: tenant_id 不能为空")

        for key in (
            "allowed_document_ids",
            "qrels",
            "evidence_spans",
            "acceptable_answers",
        ):
            if not isinstance(query.get(key), list):
                errors.append(f"问题 {query_id}: {key} 必须是数组")

        for key in ("should_abstain", "citations_required"):
            if not isinstance(query.get(key), bool):
                errors.append(f"问题 {query_id}: {key} 必须是布尔值")

        history = query.get("history", [])
        if not isinstance(history, list):
            errors.append(f"问题 {query_id}: history 必须是数组")
        else:
            for index, turn in enumerate(history):
                if not isinstance(turn, dict):
                    errors.append(
                        f"问题 {query_id}: history[{index}] 必须是对象"
                    )
                    continue
                if turn.get("role") not in {"user", "assistant"}:
                    errors.append(
                        f"问题 {query_id}: history[{index}].role 无效"
                    )
                if not isinstance(turn.get("content"), str):
                    errors.append(
                        f"问题 {query_id}: history[{index}].content 必须是字符串"
                    )

        allowed_ids = query.get("allowed_document_ids", [])
        if isinstance(allowed_ids, list):
            if len(allowed_ids) != len(set(allowed_ids)):
                errors.append(f"问题 {query_id}: allowed_document_ids 有重复值")
            for document_id in allowed_ids:
                if document_id not in document_by_id:
                    errors.append(
                        f"问题 {query_id}: allowed_document_ids 引用未知文档 "
                        f"{document_id}"
                    )

        qrels = query.get("qrels", [])
        if isinstance(qrels, list):
            for qrel_index, qrel in enumerate(qrels):
                if not isinstance(qrel, dict):
                    errors.append(
                        f"问题 {query_id}: qrels[{qrel_index}] 必须是对象"
                    )
                    continue
                document_id = qrel.get("document_id")
                if document_id not in document_by_id:
                    errors.append(
                        f"问题 {query_id}: qrels[{qrel_index}] 引用未知文档 "
                        f"{document_id}"
                    )
                if isinstance(document_id, str) and isinstance(allowed_ids, list):
                    if document_id not in allowed_ids:
                        errors.append(
                            f"问题 {query_id}: qrel 文档 {document_id} "
                            "不在 allowed_document_ids 中"
                        )
                grade = qrel.get("grade")
                if not isinstance(grade, int) or isinstance(grade, bool):
                    errors.append(
                        f"问题 {query_id}: qrels[{qrel_index}].grade 必须是整数"
                    )
                elif not 0 <= grade <= 3:
                    errors.append(
                        f"问题 {query_id}: qrels[{qrel_index}].grade 超出 0..3"
                    )
                page = qrel.get("page")
                if page is not None and (
                    not isinstance(page, int)
                    or isinstance(page, bool)
                    or page < 1
                ):
                    errors.append(
                        f"问题 {query_id}: qrels[{qrel_index}].page 必须 >= 1"
                    )

        should_abstain = query.get("should_abstain")
        if should_abstain is True:
            abstain_count += 1
            if qrels:
                warnings.append(
                    f"问题 {query_id}: 拒答题仍有 qrels，请确认是否为证据不足场景"
                )
        elif should_abstain is False and not qrels:
            errors.append(f"问题 {query_id}: 可回答题必须至少有一个 qrel")

        gold_answer = query.get("gold_answer")
        if isinstance(gold_answer, str) and not gold_answer.strip():
            warnings.append(f"问题 {query_id}: gold_answer 为空")

    if not queries:
        errors.append("queries 为空")
    if not documents:
        errors.append("corpus_manifest 为空")

    return {
        "dataset": manifest.get("name"),
        "dataset_dir": str(dataset_dir.resolve()),
        "document_count": len(documents),
        "query_count": len(queries),
        "abstain_count": abstain_count,
        "split_counts": dict(sorted(split_counts.items())),
        "task_type_counts": dict(sorted(task_counts.items())),
        "errors": errors,
        "warnings": warnings,
        "valid": not errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="校验 RAG 评测数据集")
    parser.add_argument("dataset_dir", type=Path)
    parser.add_argument(
        "--check-files",
        action="store_true",
        help="检查文档路径和 manifest 中的 SHA-256",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="以 JSON 输出完整结果",
    )
    args = parser.parse_args()

    result = validate(args.dataset_dir, args.check_files)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"数据集: {result.get('dataset')}")
        print(
            f"文档: {result['document_count']}  问题: {result['query_count']}  "
            f"拒答: {result['abstain_count']}"
        )
        print(f"划分: {result['split_counts']}")
        print(f"题型: {result['task_type_counts']}")
        for warning in result["warnings"]:
            print(f"WARNING: {warning}")
        for error in result["errors"]:
            print(f"ERROR: {error}")
        print("结果: PASS" if result["valid"] else "结果: FAIL")
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
