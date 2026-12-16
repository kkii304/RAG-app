"""阶段 12（精简版）：从 116 题校准样本中分层抽取 20 题，生成人工盲评工作表。

抽样的目的不是"少评几题"这么简单，而是要保留原样本的分层结构，
使 QWK / 完全一致率 / 空白题判定一致率仍具代表性：
  - 覆盖全部 7 个 stratum（含正确、部分正确、错误、正确拒答各类）
  - 保持 dev / test / adversarial 的 split 覆盖
  - 可答题（六维）与空白题（仅 verdict）的配比接近原样本

盲评隔离与原版一致：表单不含 C 判定/分数、B 身份、stratum 标签；
映射与抽样依据只写在 calibration_key_20.json / calibration_20_selection.md（编排方文件）。
"""
import ast
import json
import random
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "evaluation/results/c_in_session_judge_v2"
OUT = BASE / "human_calibration"
OUT.mkdir(exist_ok=True)
SEED = 2026121620

# 按 20/116 的比例取整，并保证每个 stratum 至少 1 题（variant_abstain 仅 2 题）
QUOTA = {
    "core_partially_correct": 8,
    "core_incorrect": 3,
    "variant_non_correct": 3,
    "blank_adversarial": 3,
    "core_correct_dev": 1,
    "core_correct_test": 1,
    "variant_abstain": 1,
}

DIMS = [
    ("faithfulness", "忠实度"),
    ("relevance", "相关性"),
    ("completeness", "完整性"),
    ("correctness", "事实正确性"),
    ("citation_support", "引用支持"),
    ("concision", "简洁性"),
]
VERDICTS_ANS = [
    ("correct", "正确"), ("partially_correct", "部分正确"),
    ("incorrect", "错误"), ("refusal", "误拒答"),
]
VERDICTS_BLANK = [
    ("correct_refusal", "正确拒答"), ("caveated_insufficient", "保留说明资料不足"),
    ("unsupported_answer", "无据作答"), ("over_answer", "以模型知识替代教材事实"),
]


def jl(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


def stratified_pick(samples, rng):
    """层内按 split 轮转取，避免某一 split 被抽空；层内顺序随机。"""
    by_stratum = defaultdict(list)
    for s in samples:
        by_stratum[s["stratum"]].append(s)
    picked = []
    for stratum, n in QUOTA.items():
        pool = by_stratum[stratum]
        if len(pool) < n:
            raise RuntimeError(f"stratum {stratum} 只有 {len(pool)} 题，不足配额 {n}")
        by_split = defaultdict(list)
        for s in pool:
            by_split[s.get("split", "")].append(s)
        for k in by_split:
            rng.shuffle(by_split[k])
        keys = sorted(by_split)
        # 轮转：依次从每个 split 取 1 题，直到取够 n
        cursors = {k: 0 for k in keys}
        chosen = []
        while len(chosen) < n:
            moved = False
            for k in keys:
                if len(chosen) >= n:
                    break
                if cursors[k] < len(by_split[k]):
                    chosen.append(by_split[k][cursors[k]])
                    cursors[k] += 1
                    moved = True
            if not moved:
                break
        picked.extend(chosen)
    rng.shuffle(picked)
    return picked


def load_template():
    """复用原版表单 HTML 模板，避免两份模板漂移。"""
    src = (ROOT / "evaluation/scripts/v2_build_human_calibration.py").read_text(encoding="utf-8")
    for node in ast.parse(src).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "HTML" for t in node.targets
        ) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            return node.value.value
    raise RuntimeError("未能在 v2_build_human_calibration.py 中找到 HTML 模板常量")


def main():
    packets = {}
    for f in ["blind_packets_answerable.jsonl", "blind_packets_blank.jsonl", "blind_packets_variant.jsonl"]:
        for p in jl(BASE / f):
            packets[p["id"]] = p

    samples = json.load(open(BASE / "calibration_sample.json", encoding="utf-8"))["samples"]
    rng = random.Random(SEED)
    picked = stratified_pick(samples, rng)
    assert len(picked) == sum(QUOTA.values()) == 20

    form_rows, key_rows = [], []
    for seq, s in enumerate(picked, start=1):
        p = packets[s["id"]]
        code = f"R{seq:02d}"
        is_blank = bool(p.get("should_abstain", False))
        form_rows.append({
            "code": code,
            "group_cn": {"core": "核心题", "blank": "空白题", "variant": "口语变体"}[s["group"]],
            "split": s.get("split", ""),
            "question": p.get("question", ""),
            "gold_answer": p.get("gold_answer", "") or "",
            "gold_evidence": [
                {"required": bool(e.get("required")), "page": e.get("pdf_page"), "text": e.get("text", "")}
                for e in p.get("gold_evidence", [])
            ],
            "rag_answer": p.get("rag_answer", "") or "",
            "citations": (p.get("citation_meta", {}) or {}).get("used_ids", []),
            "is_blank": is_blank,
            "verdicts": VERDICTS_BLANK if is_blank else VERDICTS_ANS,
            "dims": [] if is_blank else DIMS,
        })
        key_rows.append({
            "code": code,
            "id": s["id"],
            "group": s["group"],
            "stratum": s["stratum"],
            "split": s.get("split", ""),
            "is_blank": is_blank,
            "c_verdict": s["verdict"],
            "c_scores": s.get("judge_scores", {}),
        })

    json.dump({
        "seed": SEED,
        "size": len(form_rows),
        "source_size": len(samples),
        "quota": QUOTA,
        "note": "评审员不可见本文件。20 题精简版评分键；用于把 R01–R20 映射回题目 ID 并计算一致性。",
        "rows": key_rows,
    }, open(OUT / "calibration_key_20.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    html = load_template()
    html = (html.replace("__FORM_DATA__", json.dumps(form_rows, ensure_ascii=False).replace("</", "<\\/"))
                .replace("__SEED__", str(SEED))
                .replace("<h1>D 阶段人工盲评工作表</h1>", "<h1>D 阶段人工盲评工作表 · 20 题精简版</h1>")
                .replace("共 65 题，已按固定随机顺序编号",
                         "共 20 题（从 116 题校准样本按分层配额抽取），已按固定随机顺序编号")
                .replace("const KEY = 'd_calibration_v1';", "const KEY = 'd_calibration_v2_20';")
                .replace("'human_calibration_'+rater+'.json'", "'human_calibration_20_'+rater+'.json'"))
    (OUT / "calibration_blind_form_20.html").write_text(html, encoding="utf-8")

    # 编排方可见的抽样依据（评审员不应打开）
    from collections import Counter
    stratum = Counter(r["stratum"] for r in key_rows)
    split = Counter(r["split"] for r in key_rows)
    verdict = Counter(r["c_verdict"] for r in key_rows)
    blank = sum(1 for r in key_rows if r["is_blank"])
    lines = [
        "# 20 题精简盲评抽样说明（编排方文件，评审员勿看）", "",
        f"生成时间：2026-12-16 ｜ seed：`{SEED}` ｜ 源样本：116 题 ｜ 抽中：20 题", "",
        "## 抽取原则", "",
        "- 分层配额按 20/116 比例取整，并保证 7 个 stratum 各至少 1 题；"
        "层内按 split 轮转取，层内顺序由固定 seed 打乱。",
        "- 表单顺序再次由同一 seed 打乱后重编号 R01–R20；表单不显示 stratum、C 判定/分数与 B 身份。",
        "- 评分规则沿用 Rubric v1：可答题打六维 1–5 分 + 判定；空白题只选拒答类型，不打六维。", "",
        "## 配额与分布", "",
        "| stratum | 配额 | 源样本数 |", "|---|---|---|",
    ]
    src_count = Counter(s["stratum"] for s in samples)
    for k, v in QUOTA.items():
        lines.append(f"| {k} | {v} | {src_count[k]} |")
    lines += ["", f"- split 分布：{dict(split)}", f"- C 判定分布：{dict(verdict)}",
              f"- 可答题（六维）：{20 - blank} 题 → {(20 - blank) * 6} 个分数对，满足 QWK 计算需要",
              f"- 空白/拒答题（仅 verdict）：{blank} 题", "",
              "## 使用方式", "",
              "1. 评审员打开 `human_calibration/calibration_blind_form_20.html`，填评审编号，逐题评分后导出 JSON。",
              "2. 导出文件名形如 `human_calibration_20_<rater>.json`，放回 `human_calibration/`。",
              "3. 运行 `python evaluation/scripts/v2_compute_agreement.py --set 20` 计算一致性"
              "（输出 `inter_rater_agreement_20.json`）。",
              "4. `calibration_key_20.json` 与 `calibration_20_selection.md` 仅供编排方核对，评审员不要打开。", ""]
    (BASE / "calibration_20_selection.md").write_text("\n".join(lines), encoding="utf-8")

    print("picked", len(form_rows), "seed", SEED)
    print("stratum", dict(stratum))
    print("split", dict(split))
    print("verdict", dict(verdict))
    print("blank", blank, "answerable", 20 - blank)
    print("form", OUT / "calibration_blind_form_20.html")
    print("key", OUT / "calibration_key_20.json")
    print("selection", BASE / "calibration_20_selection.md")


if __name__ == "__main__":
    main()
