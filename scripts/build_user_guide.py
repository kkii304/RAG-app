"""把 docs/USER_GUIDE.md 渲染成站点内的静态使用指引页面。

用法：python scripts/build_user_guide.py
输出：static/user-guide.html（图片引用 static/guide-screenshots/ 下的同名截图）
"""

from __future__ import annotations

import html
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "docs" / "USER_GUIDE.md"
TARGET = ROOT / "static" / "user-guide.html"


def heading_id(text: str) -> str:
    cleaned = re.sub(r"[#*_`]", "", text)
    cleaned = re.sub(r"[、：:，,。？?！!（）()【】\[\]]", "", cleaned)
    cleaned = cleaned.strip().replace(" ", "-").lower()
    return cleaned


def inline(text: str) -> str:
    value = html.escape(text)
    value = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', value)
    value = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", value)
    value = re.sub(r"`([^`]+)`", r"<code>\1</code>", value)
    value = re.sub(r"_([^_]+)_", r"<em>\1</em>", value)
    return value


def render(markdown: str) -> str:
    lines = markdown.splitlines()
    out: list[str] = []
    paragraph: list[str] = []
    list_open = False
    quote: list[str] = []

    def flush_paragraph() -> None:
        nonlocal paragraph
        if paragraph:
            out.append(f"<p>{inline(' '.join(paragraph))}</p>")
            paragraph = []

    def close_list() -> None:
        nonlocal list_open
        if list_open:
            out.append("</ul>")
            list_open = False

    def flush_quote() -> None:
        nonlocal quote
        if quote:
            out.append(f"<blockquote>{inline(' '.join(quote))}</blockquote>")
            quote = []

    for raw in lines:
        line = raw.rstrip()
        stripped = line.strip()

        if not stripped:
            flush_paragraph()
            close_list()
            flush_quote()
            continue

        if stripped.startswith("> "):
            flush_paragraph()
            close_list()
            quote.append(stripped[2:].strip())
            continue
        if quote:
            flush_quote()

        if stripped == "---":
            flush_paragraph()
            close_list()
            out.append("<hr>")
            continue

        heading = re.match(r"^(#{1,3})\s+(.+)$", stripped)
        if heading:
            flush_paragraph()
            close_list()
            level = len(heading.group(1))
            text = heading.group(2).strip()
            out.append(f"<h{level} id=\"{heading_id(text)}\">{inline(text)}</h{level}>")
            continue

        image = re.match(r"^!\[([^\]]*)\]\(([^)]+)\)$", stripped)
        if image:
            flush_paragraph()
            close_list()
            alt, src = image.group(1), image.group(2)
            out.append(
                '<figure class="guide-shot">'
                f'<img src="{html.escape(src)}" alt="{html.escape(alt)}" loading="lazy">'
                f"<figcaption>{html.escape(alt)}</figcaption>"
                "</figure>"
            )
            continue

        item = re.match(r"^-\s+(.+)$", stripped)
        if item:
            flush_paragraph()
            if not list_open:
                out.append("<ul>")
                list_open = True
            out.append(f"<li>{inline(item.group(1).strip())}</li>")
            continue
        close_list()

        paragraph.append(stripped)

    flush_paragraph()
    close_list()
    flush_quote()
    return "\n".join(out)


def build() -> None:
    body = render(SOURCE.read_text(encoding="utf-8"))
    page = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>使用指引 · 知汇 KnowledgeHub</title>
  <style>
    :root {{ --navy:#14233f; --muted:#667085; --line:#e5e9f0; --teal:#0b8f82; --bg:#f7f8fb; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; background:var(--bg); color:var(--navy); font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif; line-height:1.75; }}
    .guide-top {{ background:linear-gradient(135deg,#11233e,#1c3f5d); color:#fff; padding:26px 20px 30px; }}
    .guide-top-inner {{ max-width:920px; margin:0 auto; display:flex; align-items:center; justify-content:space-between; gap:20px; }}
    .guide-top h1 {{ margin:0; font-size:24px; letter-spacing:-.02em; }}
    .guide-top p {{ margin:6px 0 0; color:rgba(255,255,255,.7); font-size:13px; }}
    .guide-back {{ color:#fff; text-decoration:none; border:1px solid rgba(255,255,255,.35); border-radius:999px; padding:7px 14px; font-size:12px; white-space:nowrap; }}
    .guide-back:hover {{ background:rgba(255,255,255,.12); }}
    .guide-card {{ max-width:920px; margin:-14px auto 40px; background:#fff; border:1px solid var(--line); border-radius:16px; padding:34px 42px 46px; box-shadow:0 18px 50px rgba(20,35,63,.08); }}
    h1,h2,h3 {{ line-height:1.35; letter-spacing:-.01em; }}
    h1 {{ font-size:30px; margin:0 0 18px; }}
    h2 {{ font-size:22px; margin:38px 0 14px; padding-bottom:9px; border-bottom:1px solid var(--line); }}
    h3 {{ font-size:17px; margin:26px 0 8px; color:#234a6b; }}
    p {{ margin:10px 0; font-size:14px; }}
    ul {{ padding-left:22px; margin:10px 0; }}
    li {{ margin:5px 0; font-size:14px; }}
    a {{ color:var(--teal); }}
    code {{ background:#f1f5f9; border-radius:5px; padding:1px 6px; font-size:12px; }}
    blockquote {{ margin:16px 0; padding:12px 16px; border-left:3px solid var(--teal); background:#f2faf8; color:#345; border-radius:0 8px 8px 0; font-size:13px; }}
    hr {{ border:0; border-top:1px solid var(--line); margin:32px 0; }}
    .guide-shot {{ margin:18px 0 22px; }}
    .guide-shot img {{ display:block; width:100%; border:1px solid var(--line); border-radius:12px; box-shadow:0 8px 24px rgba(20,35,63,.07); background:#fff; }}
    .guide-shot figcaption {{ margin-top:8px; text-align:center; color:var(--muted); font-size:12px; }}
    @media (max-width:700px) {{ .guide-card {{ margin:0 12px 24px; padding:24px 18px 32px; }} .guide-top-inner {{ align-items:flex-start; flex-direction:column; }} }}
  </style>
</head>
<body>
  <header class="guide-top">
    <div class="guide-top-inner">
      <div>
        <h1>知汇 KnowledgeHub · 使用指引</h1>
        <p>文字说明 + 真实界面截图，跟着做一遍就能上手</p>
      </div>
      <a class="guide-back" href="/">← 返回知汇</a>
    </div>
  </header>
  <main class="guide-card">
{body}
  </main>
</body>
</html>
"""
    TARGET.write_text(page, encoding="utf-8")
    print(f"已生成 {TARGET.relative_to(ROOT)}")


if __name__ == "__main__":
    build()
