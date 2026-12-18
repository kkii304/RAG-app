"""阶段 12：v3 人工校准一致性计算（QWK + 一致率）。

输入：
  calibration_key_v3.json          评分键（C 判定 + 六维分）
  human_calibration_v3_<rater>.json 评审导出的评分（本目录）
输出：
  inter_rater_agreement_v3.json

- QWK：可答题六维分数合并，按维度名对齐，只取双方非 None 的配对
- 空白题：仅比较 verdict（拒答类型）
- 判定一致率：可答题中 human verdict 非空者参与
- 阈值：QWK<0.6 告警，>=0.7 通过
"""
import glob
import itertools
import json
from pathlib import Path

BASE = Path(__file__).resolve().parents[2] / "evaluation/results/c_in_session_judge_v3/human_calibration"
KEY = json.load(open(BASE / "calibration_key_v3.json", encoding="utf-8"))
KEYMAP = {r["code"]: r for r in KEY["rows"]}
DIMS = ["faithfulness", "relevance", "completeness", "correctness", "citation_support", "concision"]


def qwk(a, b):
    if not a:
        return None
    k = 5
    num = den = 0.0
    n = len(a)
    for i in range(k):
        for j in range(k):
            d = (i + 1 - j - 1) ** 2
            o = sum(1 for x, y in zip(a, b) if x == i + 1 and y == j + 1)
            e = sum(1 for x in a if x == i + 1) * sum(1 for y in b if y == j + 1) / n
            num += d * o
            den += d * e
    return round(1 - num / den, 4) if den else (1.0 if num == 0 else 0.0)


def dim_map(row):
    if not row:
        return {}
    return row.get("scores") or row.get("c_scores") or {}


def paired(a_map, b_map):
    return [(a_map.get(d), b_map.get(d)) for d in DIMS
            if a_map.get(d) is not None and b_map.get(d) is not None]


def load_raters():
    out = {}
    for fp in sorted(glob.glob(str(BASE / "human_calibration_v3_*.json"))):
        d = json.load(open(fp, encoding="utf-8"))
        name = d.get("rater") or Path(fp).stem.replace("human_calibration_v3_", "")
        out[name] = {r["code"]: r for r in d.get("rows", [])}
    return out


def verdict_stats(rows, only_blank):
    """verdict 一致率。only_blank=True 只看空白题；False 看可答题中 human 非空者。"""
    agree = total = 0
    for c, kk in KEYMAP.items():
        if kk["is_blank"] != only_blank:
            continue
        hv = (rows.get(c) or {}).get("verdict")
        cv = kk.get("c_verdict")
        if not hv or not cv:
            continue
        total += 1
        agree += 1 if hv == cv else 0
    return agree, total


def main():
    raters = load_raters()
    if not raters:
        print("NO_RATER_FILES: 请把 human_calibration_v3_<rater>.json 放入", BASE)
        return 1

    result = {
        "meta": {
            "key_seed": KEY["seed"],
            "key_file": "calibration_key_v3.json",
            "key_size": KEY.get("size"),
            "rater_files": sorted(raters),
            "note": "QWK 基于可答题六维分数合并；空白题仅比较 verdict。人工为最终仲裁。",
        },
        "per_rater_vs_c": {},
        "inter_rater": {},
        "thresholds": {"warn": 0.6, "pass": 0.7},
    }

    c_key = {c: dim_map(kk) for c, kk in KEYMAP.items()}

    for name, rows in raters.items():
        va, vb = [], []
        for c in sorted(KEYMAP):
            if KEYMAP[c]["is_blank"]:
                continue
            for x, y in paired(dim_map(rows.get(c)), c_key[c]):
                va.append(x); vb.append(y)
        n = len(va)
        q = qwk(va, vb)
        exact = sum(1 for x, y in zip(va, vb) if x == y)
        adjacent = sum(1 for x, y in zip(va, vb) if abs(x - y) <= 1)
        ba, bt = verdict_stats(rows, only_blank=True)
        ca, ct = verdict_stats(rows, only_blank=False)
        result["per_rater_vs_c"][name] = {
            "n_dimensions": n,
            "qwk": q,
            "exact_agreement": round(exact / n, 4) if n else None,
            "adjacent_agreement": round(adjacent / n, 4) if n else None,
            "blank_verdict_agreement": round(ba / bt, 4) if bt else None,
            "blank_n": bt,
            "core_verdict_agreement": round(ca / ct, 4) if ct else None,
            "core_verdict_n": ct,
            "status": "PASS" if q is not None and q >= 0.7 else ("WARN" if q is not None and q >= 0.6 else "FAIL"),
        }

    names = sorted(raters)
    if len(names) >= 2:
        for a, b in itertools.combinations(names, 2):
            va, vb = [], []
            for c in sorted(KEYMAP):
                if KEYMAP[c]["is_blank"]:
                    continue
                for x, y in paired(dim_map(raters[a].get(c)), dim_map(raters[b].get(c))):
                    va.append(x); vb.append(y)
            result["inter_rater"][f"{a}_vs_{b}"] = {"n_dimensions": len(va), "qwk": qwk(va, vb)}

    out = BASE / "inter_rater_agreement_v3.json"
    json.dump(result, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("wrote", out)
    for name, v in result["per_rater_vs_c"].items():
        print(name, "QWK", v["qwk"], "exact", v["exact_agreement"], "adjacent", v["adjacent_agreement"],
              "blank", v["blank_verdict_agreement"], "core_verdict", v["core_verdict_agreement"], "status", v["status"])
    for k2, v in result["inter_rater"].items():
        print(k2, "QWK", v["qwk"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
