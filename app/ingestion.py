from __future__ import annotations

import hashlib
import shutil
import stat
import subprocess
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from .chunking import ChunkConfig, chunk_units
from .classification import classify_document
from .config import Settings
from .db import Database, new_id
from .embeddings import embed_texts
from .file_types import (
    ARCHIVE_MAX_ENTRY_RATIO,
    ARCHIVE_MAX_EXTRACTED_BYTES,
    ARCHIVE_MAX_FILES,
    FILE_LIMITS,
)
from .parsing import ParseResult, parse_file
from .ocr import ocr_image
from .storage import get_storage
from .text import tokenize


@dataclass
class ExtractResult:
    files: list[tuple[Path, str, str]]
    skipped: list[str]


def _find_archive_tool(settings: Settings) -> Path | None:
    candidates = [
        Path(settings.seven_zip_path) if settings.seven_zip_path else None,
        Path(__file__).resolve().parents[1] / "tools" / "7z.exe",
        Path(__file__).resolve().parents[1] / "tools" / "7zr.exe",
        Path(r"C:\Program Files\7-Zip\7z.exe"),
        Path(r"C:\Program Files (x86)\7-Zip\7z.exe"),
        Path(shutil.which("7z")) if shutil.which("7z") else None,
        Path(shutil.which("7zr")) if shutil.which("7zr") else None,
    ]
    return next((candidate for candidate in candidates if candidate and candidate.exists()), None)


def _parse_7z_entries(output: str) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in output.splitlines() + [""]:
        if not line.strip():
            if current.get("Path"):
                entries.append(current)
            current = {}
            continue
        if " = " in line:
            key, value = line.split(" = ", 1)
            current[key] = value
    return entries


def _extract_with_7z(
    *,
    archive_path: Path,
    destination: Path,
    settings: Settings,
) -> ExtractResult:
    executable = _find_archive_tool(settings)
    if not executable:
        raise ValueError("未找到 7-Zip 解压组件，无法处理该压缩包")
    if archive_path.suffix.lower() == ".rar" and executable.name.lower() == "7zr.exe":
        raise ValueError("当前 7zr 组件不支持 RAR，请安装完整 7-Zip 或设置 SEVEN_ZIP_PATH")

    listing = subprocess.run(
        [str(executable), "l", "-slt", "-sccUTF-8", str(archive_path)],
        capture_output=True,
        timeout=120,
        check=False,
    )
    if listing.returncode != 0:
        message = listing.stderr.decode("utf-8", errors="replace").strip()[:400]
        raise ValueError(message or "压缩包无法读取或已损坏")
    entries = _parse_7z_entries(listing.stdout.decode("utf-8", errors="replace"))
    if len(entries) > ARCHIVE_MAX_FILES:
        raise ValueError(f"压缩包内文件数量超过 {ARCHIVE_MAX_FILES} 个")

    total_size = 0
    for entry in entries:
        path_text = entry.get("Path", "")
        _safe_archive_path(path_text)
        if entry.get("Encrypted") == "+":
            raise ValueError(f"压缩包文件已加密：{path_text}")
        if entry.get("Folder") == "+" or entry.get("Attributes", "").startswith("D"):
            continue
        try:
            size = int(entry.get("Size", "0"))
        except ValueError:
            size = 0
        total_size += size
        if total_size > ARCHIVE_MAX_EXTRACTED_BYTES:
            raise ValueError("压缩包解压后预计超过 3 GB，已停止处理")

    destination.mkdir(parents=True, exist_ok=True)
    extracted = subprocess.run(
        [
            str(executable),
            "x",
            "-y",
            "-sccUTF-8",
            f"-o{destination}",
            str(archive_path),
        ],
        capture_output=True,
        timeout=300,
        check=False,
    )
    if extracted.returncode != 0:
        message = extracted.stderr.decode("utf-8", errors="replace").strip()[:400]
        raise ValueError(message or "压缩包解压失败")

    files: list[tuple[Path, str, str]] = []
    skipped: list[str] = []
    destination_resolved = destination.resolve()
    for candidate in destination.rglob("*"):
        if not candidate.is_file():
            continue
        resolved = candidate.resolve()
        if destination_resolved not in resolved.parents:
            raise ValueError(f"压缩包解压路径越界：{candidate}")
        relative = resolved.relative_to(destination_resolved)
        ext = resolved.suffix.lower()
        display_name = str(relative)
        if ext in {".zip", ".7z", ".rar"}:
            skipped.append(f"{display_name}：暂不支持嵌套压缩包")
            continue
        if ext not in FILE_LIMITS:
            skipped.append(f"{display_name}：不支持的格式")
            continue
        if resolved.stat().st_size > FILE_LIMITS[ext]:
            raise ValueError(
                f"{display_name} 解压后超过 {FILE_LIMITS[ext] // (1024 * 1024)} MB 上限"
            )
        files.append((resolved, display_name, ext))
    return ExtractResult(files=files, skipped=skipped)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _prepare_chunk_rows(
    *,
    parsed: ParseResult,
    settings: Settings,
    kb_id: str,
    display_name: str,
    ext: str,
) -> list[dict[str, Any]]:
    config = ChunkConfig(
        strategy=settings.chunk_strategy,
        chunk_size=settings.chunk_size,
        chunk_overlap=settings.chunk_overlap,
    )
    units = chunk_units(
        parsed,
        document_name=display_name,
        ext=ext,
        config=config,
    )
    rows: list[dict[str, Any]] = []
    for index, unit in enumerate(units):
        embedding_text = unit.embedding_text or (
            f"{display_name}\n{unit.location}\n{unit.text}"
        )
        rows.append(
            {
                "id": new_id(),
                "kb_id": kb_id,
                "chunk_index": index,
                "text": unit.text,
                "location": unit.location,
                "page_number": unit.page_number,
                "slide_number": unit.slide_number,
                "sheet_name": unit.sheet_name,
                "heading_path": " > ".join(unit.heading_path),
                "chunk_kind": unit.unit_type,
                "chunk_strategy": config.strategy,
                "chunk_config_hash": config.config_hash,
                "embedding_text": embedding_text,
                "parent_text": unit.parent_text or "",
                "search_tokens": tokenize(embedding_text),
            }
        )
    return rows


def ingest_path(
    *,
    database: Database,
    settings: Settings,
    kb_id: str,
    user_id: str,
    source_path: Path,
    display_name: str,
    ext: str,
    keep_source: bool = False,
) -> dict[str, Any]:
    size = source_path.stat().st_size
    sha256 = file_sha256(source_path)
    duplicate = database.find_duplicate_document(kb_id, sha256)
    if duplicate:
        if not keep_source:
            source_path.unlink(missing_ok=True)
        return {**duplicate, "duplicate": True, "warnings": []}

    document_id = new_id()
    previous = database.find_latest_document_by_name(kb_id, display_name)
    version_number = (previous["version_number"] + 1) if previous else 1
    previous_version_id = previous["id"] if previous else None
    storage = get_storage(settings)
    storage_path = storage.save_file(
        source_path,
        f"documents/{kb_id}/{document_id}{ext}",
        move=not keep_source,
    )

    document = database.create_document(
        document_id=document_id,
        kb_id=kb_id,
        user_id=user_id,
        name=display_name,
        ext=ext,
        size_bytes=size,
        sha256=sha256,
        storage_path=storage_path,
        version_number=version_number,
        previous_version_id=previous_version_id,
    )
    parsed = None
    try:
        with storage.materialize(storage_path, suffix=ext) as processing_path:
            parsed = parse_file(
                processing_path,
                ext,
                ocr_func=lambda image_path: ocr_image(image_path, settings),
                max_ocr_pages=settings.ocr_max_pages,
            )
        chunk_rows = _prepare_chunk_rows(
            parsed=parsed,
            settings=settings,
            kb_id=kb_id,
            display_name=display_name,
            ext=ext,
        )
        embeddings = embed_texts(
            [row["embedding_text"] for row in chunk_rows],
            settings,
            purpose="document",
        )
        if embeddings.warning:
            parsed.warnings.append(embeddings.warning)
        for row, vector in zip(chunk_rows, embeddings.vectors):
            row["embedding"] = vector
            row["embedding_source"] = embeddings.source
        classification = classify_document(
            display_name,
            "\n".join(unit.text for unit in parsed.units),
        )
        database.update_document_classification(
            document_id=document_id,
            category=classification.category,
            tags=classification.tags,
            summary=classification.summary,
            topic_key=classification.topic_key,
        )
        database.publish_document(
            document_id=document_id,
            units=[{"text": unit.text} for unit in parsed.units],
            chunks=chunk_rows,
            unit_count=len(parsed.units),
            warnings=parsed.warnings,
            logical_key=display_name.strip().lower(),
        )
        database.assign_document_topic(document_id)
    except Exception as exc:
        database.mark_document_failed(
            document_id,
            str(exc),
            getattr(parsed, "warnings", []),
        )
        document = database.get_document(document_id, kb_id)
        database.add_audit_event(
            user_id=user_id,
            action="document.parse_failed",
            resource_type="document",
            resource_id=document_id,
            metadata={"error": str(exc)[:300]},
        )
        return {
            **(document or {}),
            "duplicate": False,
            "warnings": getattr(parsed, "warnings", []),
        }

    document = database.get_document(document_id, kb_id)
    database.add_audit_event(
        user_id=user_id,
        action="document.upload",
        resource_type="document",
        resource_id=document_id,
        metadata={"kb_id": kb_id, "ext": ext, "size": size},
    )
    return {
        **(document or {}),
        "duplicate": False,
        "warnings": getattr(parsed, "warnings", []),
    }


def prepare_queued_document(
    *,
    database: Database,
    settings: Settings,
    kb_id: str,
    user_id: str,
    source_path: Path,
    display_name: str,
    ext: str,
) -> dict[str, Any]:
    size = source_path.stat().st_size
    sha256 = file_sha256(source_path)
    duplicate = database.find_duplicate_document(kb_id, sha256)
    if duplicate:
        source_path.unlink(missing_ok=True)
        return {**duplicate, "duplicate": True, "warnings": []}

    document_id = new_id()
    previous = database.find_latest_document_by_name(kb_id, display_name)
    version_number = (previous["version_number"] + 1) if previous else 1
    previous_version_id = previous["id"] if previous else None
    storage_path = get_storage(settings).save_file(
        source_path,
        f"documents/{kb_id}/{document_id}{ext}",
    )
    document = database.create_document(
        document_id=document_id,
        kb_id=kb_id,
        user_id=user_id,
        name=display_name,
        ext=ext,
        size_bytes=size,
        sha256=sha256,
        storage_path=storage_path,
        version_number=version_number,
        previous_version_id=previous_version_id,
        status="queued",
    )
    return {
        **document,
        "duplicate": False,
        "warnings": [],
    }


def reprocess_document(
    *,
    database: Database,
    settings: Settings,
    document: dict[str, Any],
    user_id: str,
) -> dict[str, Any]:
    document_id = document["id"]
    kb_id = document["kb_id"]
    storage = get_storage(settings)
    if not storage.exists(document["storage_path"]):
        database.mark_document_failed(document_id, "原始文件不存在，无法重试")
        return database.get_document(document_id, kb_id) or {}

    database.mark_document_processing(document_id)
    parsed = None
    try:
        with storage.materialize(
            document["storage_path"],
            suffix=document["ext"],
        ) as source_path:
            parsed = parse_file(
                source_path,
                document["ext"],
                ocr_func=lambda image_path: ocr_image(image_path, settings),
                max_ocr_pages=settings.ocr_max_pages,
            )
        chunk_rows = _prepare_chunk_rows(
            parsed=parsed,
            settings=settings,
            kb_id=kb_id,
            display_name=document["name"],
            ext=document["ext"],
        )
        embeddings = embed_texts(
            [row["embedding_text"] for row in chunk_rows],
            settings,
            purpose="document",
        )
        if embeddings.warning:
            parsed.warnings.append(embeddings.warning)
        for row, vector in zip(chunk_rows, embeddings.vectors):
            row["embedding"] = vector
            row["embedding_source"] = embeddings.source
        classification = classify_document(
            document["name"],
            "\n".join(unit.text for unit in parsed.units),
        )
        database.update_document_classification(
            document_id=document_id,
            category=classification.category,
            tags=classification.tags,
            summary=classification.summary,
            topic_key=classification.topic_key,
        )
        database.publish_document(
            document_id=document_id,
            units=[{"text": unit.text} for unit in parsed.units],
            chunks=chunk_rows,
            unit_count=len(parsed.units),
            warnings=parsed.warnings,
            logical_key=document["name"].strip().lower(),
        )
        database.assign_document_topic(document_id)
        updated = database.get_document(document_id, kb_id) or {}
        updated["warnings"] = parsed.warnings
        database.add_audit_event(
            user_id=user_id,
            action="document.retry",
            resource_type="document",
            resource_id=document_id,
            metadata={"success": True},
        )
        return updated
    except Exception as exc:
        database.mark_document_failed(
            document_id,
            str(exc),
            getattr(parsed, "warnings", []),
        )
        updated = database.get_document(document_id, kb_id) or {}
        updated["warnings"] = getattr(parsed, "warnings", [])
        database.add_audit_event(
            user_id=user_id,
            action="document.retry",
            resource_type="document",
            resource_id=document_id,
            metadata={"success": False, "error": str(exc)[:300]},
        )
        return updated


def _safe_archive_path(name: str) -> PurePosixPath:
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"压缩包包含不安全路径：{name}")
    if not path.parts:
        raise ValueError("压缩包包含空路径")
    return path


def extract_zip_safely(archive_path: Path, destination: Path) -> ExtractResult:
    destination.mkdir(parents=True, exist_ok=True)
    extracted: list[tuple[Path, str, str]] = []
    skipped: list[str] = []

    try:
        archive = zipfile.ZipFile(archive_path)
    except zipfile.BadZipFile as exc:
        raise ValueError("ZIP 压缩包损坏或格式不正确") from exc

    with archive:
        infos = archive.infolist()
        if len(infos) > ARCHIVE_MAX_FILES:
            raise ValueError(f"压缩包内文件数量超过 {ARCHIVE_MAX_FILES} 个")
        total_expected = sum(max(info.file_size, 0) for info in infos)
        if total_expected > ARCHIVE_MAX_EXTRACTED_BYTES:
            raise ValueError("压缩包解压后预计超过 3 GB，已停止处理")

        for index, info in enumerate(infos):
            if info.is_dir():
                continue
            relative = _safe_archive_path(info.filename)
            mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(mode):
                raise ValueError(f"压缩包包含符号链接：{info.filename}")
            if info.flag_bits & 0x1:
                raise ValueError(f"压缩包文件已加密：{info.filename}")
            if info.file_size > 100 * 1024 * 1024 and info.compress_size > 0:
                ratio = info.file_size / info.compress_size
                if ratio > ARCHIVE_MAX_ENTRY_RATIO:
                    raise ValueError(f"压缩包异常压缩比过高：{info.filename}")

            name = relative.name
            ext = Path(name).suffix.lower()
            if ext in {".zip", ".7z", ".rar"}:
                skipped.append(f"{info.filename}：暂不支持嵌套压缩包")
                continue
            if ext not in FILE_LIMITS:
                skipped.append(f"{info.filename}：不支持的格式")
                continue
            if info.file_size > FILE_LIMITS[ext]:
                raise ValueError(
                    f"{info.filename} 解压后超过 {FILE_LIMITS[ext] // (1024 * 1024)} MB 上限"
                )

            safe_name = Path(name).name
            target = destination / f"{index:04d}-{safe_name}"
            written = 0
            with archive.open(info) as source, target.open("wb") as output:
                while chunk := source.read(1024 * 1024):
                    written += len(chunk)
                    if written > FILE_LIMITS[ext]:
                        target.unlink(missing_ok=True)
                        raise ValueError(f"{info.filename} 实际解压体积超过允许上限")
                    output.write(chunk)
            display_name = str(relative)
            extracted.append((target, display_name, ext))

    return ExtractResult(files=extracted, skipped=skipped)


def extract_archive_safely(
    *,
    archive_path: Path,
    destination: Path,
    settings: Settings,
) -> ExtractResult:
    ext = archive_path.suffix.lower()
    if ext == ".zip":
        return extract_zip_safely(archive_path, destination)
    if ext in {".7z", ".rar"}:
        return _extract_with_7z(
            archive_path=archive_path,
            destination=destination,
            settings=settings,
        )
    raise ValueError(f"暂不支持 {ext} 压缩包")
