from __future__ import annotations

"""V1.2 质量告警：定时读取近 N 分钟质量指标，超阈值发邮件告警。

用法（crontab 每 10 分钟）：
  */10 * * * * cd /srv/rag-app && .venv/bin/python scripts/check_quality_alerts.py

阈值（环境变量）：
  ALERT_EMAIL            收件人（未设置则只打印，不发送）
  ALERT_DOWNVOTE_RATE    点踩率阈值，默认 0.20
  ALERT_TRUNCATION_MIN   截断数阈值，默认 5
  ALERT_WINDOW_MINUTES   统计窗口分钟，默认 60
"""
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from app.config import Settings  # noqa: E402
from app.db import Database  # noqa: E402
from app.mailer import send_email, smtp_configured  # noqa: E402


def main() -> int:
    settings = Settings.from_env()
    db = Database(settings.database_url or settings.db_path)
    window = int(os.getenv("ALERT_WINDOW_MINUTES", "60"))
    downvote_rate_limit = float(os.getenv("ALERT_DOWNVOTE_RATE", "0.20"))
    truncation_limit = int(os.getenv("ALERT_TRUNCATION_MIN", "5"))
    recipient = os.getenv("ALERT_EMAIL", "").strip()

    metrics = db.get_quality_metrics(since_minutes=window)
    alerts = []
    if metrics["query_count"] >= 5 and metrics["downvote_rate"] >= downvote_rate_limit:
        alerts.append(
            f"点踩率 {metrics['downvote_rate']:.0%} ≥ 阈值 {downvote_rate_limit:.0%}"
            f"（{metrics['downvote_count']}/{metrics['feedback_count']} 条反馈）"
        )
    if metrics["truncation_count"] >= truncation_limit:
        alerts.append(
            f"finish_reason=length 截断 {metrics['truncation_count']} 次 ≥ 阈值 {truncation_limit}"
        )
    if metrics["error_count"] >= truncation_limit:
        alerts.append(f"问答错误 {metrics['error_count']} 次 ≥ 阈值 {truncation_limit}")

    summary = (
        f"近 {window} 分钟：{metrics['query_count']} 次问答，"
        f"p95 {metrics['p95_latency_ms']}ms，"
        f"截断 {metrics['truncation_count']}，点踩率 {metrics['downvote_rate']:.0%}"
    )
    if not alerts:
        print(f"[OK] {summary}")
        return 0

    body = summary + "\n\n触发告警：\n" + "\n".join(f"- {a}" for a in alerts)
    print("[ALERT] " + body)
    if recipient:
        send_email(
            settings=settings,
            recipient=recipient,
            subject="[知汇 KnowledgeHub] 质量告警",
            text_body=body,
        )
        print(f"告警已发送 -> {recipient}（{'smtp' if smtp_configured(settings) else 'dev_outbox'}）")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
