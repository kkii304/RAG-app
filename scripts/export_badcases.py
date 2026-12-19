from __future__ import annotations

"""V1.2：把线上点踩形成的 badcase 导出为评测可消费格式，回流到独立目录。

输出目录：evaluation/badcases/online/（不碰冻结数据集）
输出内容：
  - badcases_<timestamp>.jsonl  逐条 badcase（含问题、答案、归因、严重度）
  - badcases_latest.csv         对齐 error_taxonomy_v3.csv 的列，便于 A/C 角色消费
"""
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from app.config import Settings  # noqa: E402
from app.db import Database  # noqa: E402

OUT_DIR = BASE_DIR / "evaluation" / "badcases" / "online"


def main() -> int:
    settings = Settings.from_env()
    db = Database(settings.database_url or settings.db_path)
    items = db.list_badcases(limit=1000)
    if not items:
        print("没有待回流的 badcase。")
        return 0

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

    jsonl_path = OUT_DIR / f"badcases_{ts}.jsonl"
    with jsonl_path.open("w", encoding="utf-8") as f:
        for item in items:
            record = {
                "id": item["id"],
                "message_id": item["message_id"],
                "rating": item.get("rating"),
                "reasons": item.get("reasons", []),
                "error": item.get("error_type", ""),
                "error_type": item.get("error_type", ""),
                "severity": item.get("severity", "P2"),
                "status": item.get("status", "pending"),
                "answer_excerpt": (item.get("answer") or "")[:500],
                "comment": item.get("comment", ""),
                "created_at": item.get("created_at", ""),
            }
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    csv_path = OUT_DIR / "badcases_latest.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["id", "group", "split", "error", "severity", "status", "reasons"])
        for item in items:
            writer.writerow(
                [
                    item["id"],
                    "online",
                    "badcase",
                    item.get("error_type", ""),
                    item.get("severity", "P2"),
                    item.get("status", "pending"),
                    "|".join(item.get("reasons", [])),
                ]
            )

    print(f"导出 {len(items)} 条 badcase -> {jsonl_path.name}, {csv_path.name}")
    return len(items)


if __name__ == "__main__":
    raise SystemExit(main())
