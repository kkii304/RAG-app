"""阶段 12：人工校准一致性计算。

输入：human_calibration/ 下 ≥1 份 human_calibration_<rater>.json（表单导出）
      calibration_key.json（评分键）
输出：inter_rater_agreement.json

计算：
- 评审两两之间：QWK（六维合并的有序分数）
- 每个评审 vs C 盲评：QWK + 完全一致率 + 相邻一致率
- 空白题：verdict 一致率
- 阈值：QWK<0.6 告警，>=0.7 通过
"""
import argparse
import glob
import itertools
import json
from pathlib import Path

BASE = Path(__file__).resolve().parents[2] / "evaluation/results/c_in_session_judge_v2/human_calibration"


def load_key(calib_set):
    """calib_set=20 使用精简版 20 题评分键；默认使用完整 116 题评分键。"""
    key_file = BASE / ("calibration_key_20.json" if calib_set == 20 else "calibration_key.json")
    key = json.load(open(key_file, encoding="utf-8"))
    return key, key_file


def rater_pattern(calib_set):
    return "human_calibration_20_*.json" if calib_set == 20 else "human_calibration_*.json"


# 默认值（完整 116 题）；main() 会依据 --set 覆盖
KEY, KEY_FILE = load_key(116)
KEYMAP = {r["code"]: r for r in KEY["rows"]}
RATER_PATTERN = rater_pattern(116)
OUT_NAME = "inter_rater_agreement.json"

DIMS = ["faithfulness", "relevance", "completeness", "correctness", "citation_support", "concision"]


def qwk(a, b, minv=1, maxv=5):
    k = maxv - minv + 1
    n = len(a)
    if n == 0:
        return None
    oa = [min(max(int(x), minv), maxv) - minv for x in a]
    ob = [min(max(int(x), minv), maxv) - minv for x in b]
    hist_a = [0] * k
    hist_b = [0] * k
    mat = [[0] * k for _ in range(k)]
    for x, y in zip(oa, ob):
        hist_a[x] += 1
        hist_b[y] += 1
        mat[x][y] += 1
    expected = [[hist_a[i] * hist_b[j] / n for j in range(k)] for i in range(k)]
    num = 0.0
    den = 0.0
    for i in range(k):
        for j in range(k):
            d2 = (i - j) ** 2
            num += d2 * mat[i][j]
            den += d2 * expected[i][j]
    if den == 0:
        return 1.0 if num == 0 else 0.0
    return round(1 - num / den, 4)


def dim_map(code, source):
    """取某题的六维分数 dict。source 为评审 rows 或 key 行。"""
    if "scores" in source:
        return source.get("scores", {}) or {}
    return source.get("c_scores", {}) or {}


def paired_values(map_a, map_b):
    """按维度名对齐，只返回两边都非 None 的 (a, b)。"""
    out = []
    for d in DIMS:
        va, vb = map_a.get(d), map_b.get(d)
        if va is not None and vb is not None:
            out.append((va, vb))
    return out


def load_raters():
    raters = {}
    for fp in sorted(glob.glob(str(BASE / RATER_PATTERN))):
        # 完整版模式不要把 20 题导出混进来（code 集合不同，会污染 QWK）
        if OUT_NAME == "inter_rater_agreement.json" and "_20_" in Path(fp).name:
            continue
        d = json.load(open(fp, encoding="utf-8"))
        name = d.get("rater") or Path(fp).stem.replace("human_calibration_20_", "").replace("human_calibration_", "")
        rows = {r["code"]: r for r in d.get("rows", [])}
        raters[name] = rows
    return raters


def main():
    global KEY, KEY_FILE, KEYMAP, RATER_PATTERN, OUT_NAME
    ap = argparse.ArgumentParser(description="阶段 12 人工校准一致性计算")
    ap.add_argument("--set", dest="calib_set", type=int, choices=[20, 116], default=116,
                    help="20=精简版 20 题评分键；116=完整版（默认）")
    args = ap.parse_args()
    KEY, KEY_FILE = load_key(args.calib_set)
    KEYMAP = {r["code"]: r for r in KEY["rows"]}
    RATER_PATTERN = rater_pattern(args.calib_set)
    OUT_NAME = "inter_rater_agreement_20.json" if args.calib_set == 20 else "inter_rater_agreement.json"

    raters = load_raters()
    if not raters:
        tip = "human_calibration_20_<rater>.json" if OUT_NAME.endswith("_20.json") else "human_calibration_<rater>.json"
        print(f"NO_RATER_FILES: 请把评审导出的 {tip} 放入 {BASE}")
        return 1

    result = {
        "meta": {
            "key_seed": KEY["seed"],
            "key_file": KEY_FILE.name,
            "key_size": KEY.get("size"),
            "rater_files": sorted(raters),
            "note": "QWK 基于可答题六维分数合并；空白题仅比较 verdict。人工为最终仲裁。",
        },
        "per_rater_vs_c": {},
        "inter_rater": {},
        "blank_verdict_agreement": {},
        "thresholds": {"warn": 0.6, "pass": 0.7},
    }

    c_key = {c: KEYMAP[c] for c in KEYMAP}

    for name, rows in raters.items():
        va_all, vb_all = [], []
        for c in sorted(KEYMAP):
            if KEYMAP[c]["is_blank"]:
                continue
            for va, vb in paired_values(dim_map(c, rows.get(c, {})), dim_map(c, c_key[c])):
                va_all.append(va)
                vb_all.append(vb)
        n = len(va_all)
        q = qwk(va_all, vb_all)
        exact = sum(1 for a, b in zip(va_all, vb_all) if a == b)
        adjacent = sum(1 for a, b in zip(va_all, vb_all) if abs(a - b) <= 1)
        # 空白题 verdict（按 code 对齐）
        blank_codes = [c for c in sorted(KEYMAP) if KEYMAP[c]["is_blank"]]
        bc = [(rows.get(c, {}).get("verdict"), KEYMAP[c].get("c_verdict")) for c in blank_codes]
        blank_valid = [(h, cv) for h, cv in bc if h and cv]
        blank_agree = sum(1 for h, cv in blank_valid if h == cv)
        result["per_rater_vs_c"][name] = {
            "n_dimensions": n,
            "qwk": q,
            "exact_agreement": round(exact / n, 4) if n else None,
            "adjacent_agreement": round(adjacent / n, 4) if n else None,
            "blank_verdict_agreement": round(blank_agree / len(blank_valid), 4) if blank_valid else None,
            "blank_n": len(blank_valid),
            "status": "PASS" if q is not None and q >= 0.7 else ("WARN" if q is not None and q >= 0.6 else "FAIL"),
        }
        result["blank_verdict_agreement"][name] = {
            "agree": blank_agree,
            "total": len(blank_valid),
        }

    names = sorted(raters)
    if len(names) >= 2:
        for a, b in itertools.combinations(names, 2):
            va_all, vb_all = [], []
            for c in sorted(KEYMAP):
                if KEYMAP[c]["is_blank"]:
                    continue
                for va, vb in paired_values(dim_map(c, raters[a].get(c, {})), dim_map(c, raters[b].get(c, {}))):
                    va_all.append(va)
                    vb_all.append(vb)
            result["inter_rater"][f"{a}_vs_{b}"] = {
                "n_dimensions": len(va_all),
                "qwk": qwk(va_all, vb_all),
            }

    out = BASE / OUT_NAME
    json.dump(result, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("wrote", out)
    for name, v in result["per_rater_vs_c"].items():
        print(name, "QWK", v["qwk"], "exact", v["exact_agreement"], "adjacent", v["adjacent_agreement"], "status", v["status"])
    for k, v in result["inter_rater"].items():
        print(k, "QWK", v["qwk"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
