"""v3 人工校准：从 60 题中抽 20 题生成盲评表与评分键（复用 v2 表单模板）。"""
import ast
import json
import random
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "evaluation/results/c_in_session_judge_v3"
OUT = BASE / "human_calibration"
OUT.mkdir(exist_ok=True)
SEED = 2026121623
DIMS = [("faithfulness", "忠实度"), ("relevance", "相关性"), ("completeness", "完整性"),
        ("correctness", "事实正确性"), ("citation_support", "引用支持"), ("concision", "简洁性")]
VERDICTS_ANS = [("correct", "正确"), ("partially_correct", "部分正确"),
                ("incorrect", "错误"), ("refusal", "误拒答")]
VERDICTS_BLANK = [("correct_refusal", "正确拒答"), ("caveated_insufficient", "保留说明资料不足"),
                  ("unsupported_answer", "无据作答"), ("over_answer", "以模型知识替代教材事实")]


def jl(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


def template():
    src = (ROOT / "evaluation/scripts/v2_build_human_calibration.py").read_text(encoding="utf-8")
    for n in ast.parse(src).body:
        if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "HTML" for t in n.targets):
            if isinstance(n.value, ast.Constant) and isinstance(n.value.value, str):
                return n.value.value
    raise RuntimeError("未找到表单模板")


def main():
    packets = {}
    for f in ["blind_packets_answerable.jsonl", "blind_packets_blank.jsonl", "blind_packets_variant.jsonl"]:
        for p in jl(BASE / f):
            packets[p["id"]] = p
    judgments = {j["id"]: j for j in jl(BASE / "judgments.jsonl")}
    by_group = defaultdict(list)
    for p in packets.values():
        by_group[p["group"]].append(p)
    rng = random.Random(SEED)
    picked = []
    quota = {"core": 12, "blank": 5, "variant": 3}
    for grp, n in quota.items():
        pool = by_group[grp][:]
        rng.shuffle(pool)
        # 核心题按判定分层取，保证覆盖正确/部分/错误
        if grp == "core":
            buckets = defaultdict(list)
            for p in pool:
                buckets[judgments[p["id"]]["verdict"]].append(p)
            take = {"correct": 4, "partially_correct": 4, "incorrect": 4, "refusal": 0}
            for v, cnt in take.items():
                picked.extend(buckets[v][:cnt])
            # 某桶不足时从剩余未取题补足到 n，保证总题数
            chosen_ids = {p["id"] for p in picked}
            if len(picked) < n:
                for p in pool:
                    if p["id"] not in chosen_ids:
                        picked.append(p)
                        chosen_ids.add(p["id"])
                    if len(picked) >= n:
                        break
        else:
            picked.extend(pool[:n])
    # 某组因 B 未完成而题量不足时，从 core 池补足到 20 题
    if len(picked) < 20:
        chosen = {p["id"] for p in picked}
        for p in by_group["core"]:
            if p["id"] not in chosen:
                picked.append(p)
                chosen.add(p["id"])
            if len(picked) >= 20:
                break
    rng.shuffle(picked)

    form, key = [], []
    for i, p in enumerate(picked, 1):
        code = f"R{i:02d}"
        blank = bool(p["should_abstain"])
        form.append({
            "code": code,
            "group_cn": {"core": "核心题", "blank": "空白题", "variant": "口语变体"}[p["group"]],
            "split": p["split"], "question": p["question"], "gold_answer": p["gold_answer"],
            "gold_evidence": p["gold_evidence"], "rag_answer": p["rag_answer"],
            "citations": p.get("citation_meta", {}).get("used_ids", []),
            "is_blank": blank, "verdicts": VERDICTS_BLANK if blank else VERDICTS_ANS,
            "dims": [] if blank else DIMS,
        })
        key.append({"code": code, "id": p["id"], "group": p["group"], "split": p["split"], "is_blank": blank,
                    "c_verdict": judgments[p["id"]]["verdict"], "c_scores": judgments[p["id"]]["scores"]})

    json.dump({"seed": SEED, "size": len(form),
               "note": "评审员不可见本文件；v3 20 题精简版评分键。", "rows": key},
              open(OUT / "calibration_key_v3.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    html = template()
    html = (html.replace("__FORM_DATA__", json.dumps(form, ensure_ascii=False).replace("</", "<\\/"))
                .replace("__SEED__", str(SEED))
                .replace("<h1>D 阶段人工盲评工作表</h1>", "<h1>D 阶段人工盲评工作表 · v3 20 题</h1>")
                .replace("共 65 题，已按固定随机顺序编号", "共 20 题（v3 试点题库分层抽样），已按固定随机顺序编号")
                .replace("const KEY = 'd_calibration_v1';", "const KEY = 'd_calibration_v3';")
                .replace("'human_calibration_'+rater+'.json'", "'human_calibration_v3_'+rater+'.json'"))
    (OUT / "calibration_blind_form_v3.html").write_text(html, encoding="utf-8")
    print("form", len(form), "blank", sum(1 for r in form if r["is_blank"]), "seed", SEED)


if __name__ == "__main__":
    main()
