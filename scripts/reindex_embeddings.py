from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_SETTINGS
from app.db import Database
from app.ingestion import reprocess_document
from app.model_config import effective_settings


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Recompute chunks and embeddings for existing ready documents."
    )
    parser.add_argument("--workspace")
    parser.add_argument("--document")
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually reprocess documents. Without this flag, only reports.",
    )
    args = parser.parse_args()

    database = Database(
        DEFAULT_SETTINGS.database_url or DEFAULT_SETTINGS.db_path
    )
    conditions = ["d.status = 'ready'", "d.is_current = 1"]
    params: list[object] = []
    if args.workspace:
        conditions.append("kb.workspace_id = ?")
        params.append(args.workspace)
    if args.document:
        conditions.append("d.id = ?")
        params.append(args.document)
    query = (
        "SELECT d.*, kb.workspace_id FROM documents d "
        "JOIN knowledge_bases kb ON kb.id = d.kb_id "
        f"WHERE {' AND '.join(conditions)} ORDER BY d.created_at"
    )
    if args.limit:
        query += " LIMIT ?"
        params.append(max(1, args.limit))
    with database.connect() as conn:
        documents = [dict(row) for row in conn.execute(query, params).fetchall()]
        source_rows = conn.execute(
            "SELECT c.embedding_source, COUNT(*) AS count FROM chunks c "
            "JOIN documents d ON d.id = c.document_id "
            "WHERE d.status = 'ready' AND d.is_current = 1 "
            "GROUP BY c.embedding_source ORDER BY count DESC"
        ).fetchall()
        document_sources: dict[str, dict[str, int]] = {}
        if documents:
            document_ids = [document["id"] for document in documents]
            placeholders = ",".join("?" for _ in document_ids)
            for row in conn.execute(
                "SELECT document_id, embedding_source, COUNT(*) AS count "
                "FROM chunks "
                f"WHERE document_id IN ({placeholders}) "
                "GROUP BY document_id, embedding_source",
                document_ids,
            ).fetchall():
                document_sources.setdefault(row["document_id"], {})[
                    row["embedding_source"]
                ] = int(row["count"])

    print(
        "Current embedding sources:",
        dict(Counter({row["embedding_source"]: row["count"] for row in source_rows})),
    )
    print(f"Documents selected: {len(documents)}")
    if not args.apply:
        print("Dry run only. Add --apply to rebuild chunks and embeddings.")
        for document in documents:
            sources = document_sources.get(document["id"], {})
            print(f"- {document['name']} ({document['id']}) sources={sources}")
        return

    failures = 0
    for index, document in enumerate(documents, start=1):
        settings = effective_settings(
            database,
            DEFAULT_SETTINGS,
            document["workspace_id"],
        )
        updated = reprocess_document(
            database=database,
            settings=settings,
            document=document,
            user_id=document["created_by"],
        )
        status = updated.get("status")
        print(f"[{index}/{len(documents)}] {document['name']}: {status}")
        if status != "ready":
            failures += 1
    if failures:
        raise SystemExit(f"{failures} documents failed to reindex")


if __name__ == "__main__":
    main()
