"""写入会话内盲评判定（C 角色）并校验：每个 R1/R2 数组长度须等于该题 key_points 数。
判定依据：judge_view.txt（每题每个要点 top-3 相关句）+ 全文关键词复核。
盲态：判定仅针对答案内容对要点的覆盖，R1/R2 身份由 blind_packet 的 label 映射。
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "evaluation/results/opt_p2_prod_after"
J = {
 "gold3-m001": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-m002": {"R1": ["hit", "hit", "hit"], "R2": ["hit", "hit", "hit"]},
 "gold3-m003": {"R1": ["hit", "partial"], "R2": ["hit", "partial"]},
 "gold3-m004": {"R1": ["hit", "hit", "miss"], "R2": ["hit", "hit", "miss"]},
 "gold3-m005": {"R1": ["hit", "hit"], "R2": ["miss", "partial"]},
 "gold3-m006": {"R1": ["hit", "miss", "partial"], "R2": ["hit", "partial", "miss"]},
 "gold3-m007": {"R1": ["hit", "hit", "partial"], "R2": ["hit", "hit", "hit"]},
 "gold3-m008": {"R1": ["hit", "hit", "hit"], "R2": ["partial", "hit", "miss"]},
 "gold3-m009": {"R1": ["partial", "hit"], "R2": ["hit", "hit"]},
 "gold3-m010": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-m011": {"R1": ["hit", "hit", "miss"], "R2": ["miss", "miss", "miss"]},
 "gold3-m012": {"R1": ["hit", "hit"], "R2": ["hit", "partial"]},
 "gold3-m013": {"R1": ["hit", "hit", "hit"], "R2": ["hit", "hit", "hit"]},
 "gold3-m014": {"R1": ["hit", "hit", "partial"], "R2": ["hit", "hit", "hit"]},
 "gold3-m015": {"R1": ["hit", "miss"], "R2": ["hit", "miss"]},
 "gold3-m016": {"R1": ["hit", "hit"], "R2": ["hit", "miss"]},
 "gold3-m017": {"R1": ["partial", "hit", "hit"], "R2": ["hit", "hit", "hit"]},
 "gold3-m018": {"R1": ["partial", "partial", "hit"], "R2": ["hit", "hit", "hit"]},
 "gold3-m019": {"R1": ["partial", "hit", "hit"], "R2": ["hit", "hit", "hit"]},
 "gold3-m020": {"R1": ["hit", "hit", "hit"], "R2": ["hit", "hit", "hit"]},
 "gold3-m021": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-m022": {"R1": ["partial", "hit"], "R2": ["hit", "hit"]},
 "gold3-m023": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-m024": {"R1": ["hit", "hit", "hit"], "R2": ["hit", "hit", "hit"]},
 "gold3-m025": {"R1": ["hit", "hit"], "R2": ["partial", "hit"]},
 "gold3-m026": {"R1": ["partial"], "R2": ["partial"]},
 "gold3-m027": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-m028": {"R1": ["hit", "partial"], "R2": ["hit", "hit"]},
 "gold3-m029": {"R1": ["hit", "hit"], "R2": ["hit", "partial"]},
 "gold3-m030": {"R1": ["hit", "partial", "miss"], "R2": ["hit", "miss", "miss"]},
 "gold3-m031": {"R1": ["partial", "partial"], "R2": ["hit", "hit"]},
 "gold3-m032": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-m033": {"R1": ["hit"], "R2": ["hit"]},
 "gold3-m034": {"R1": ["partial", "hit"], "R2": ["partial", "partial"]},
 "gold3-m035": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-m036": {"R1": ["hit", "hit"], "R2": ["partial", "hit"]},
 "gold3-m037": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-m038": {"R1": ["partial", "hit"], "R2": ["hit", "hit"]},
 "gold3-m039": {"R1": ["partial", "hit"], "R2": ["partial", "hit"]},
 "gold3-m040": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-m041": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-m042": {"R1": ["hit", "hit"], "R2": ["partial", "hit"]},
 "gold3-m043": {"R1": ["hit", "miss"], "R2": ["hit", "miss"]},
 "gold3-m044": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-m045": {"R1": ["hit", "partial"], "R2": ["miss", "miss"]},
 "gold3-m046": {"R1": ["partial", "hit"], "R2": ["miss", "partial"]},
 "gold3-m047": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-m048": {"R1": ["hit", "partial"], "R2": ["hit", "partial"]},
 "gold3-m049": {"R1": ["miss", "hit"], "R2": ["hit", "hit"]},
 "gold3-m050": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-s001": {"R1": ["hit", "hit", "hit"], "R2": ["hit", "partial", "partial"]},
 "gold3-s002": {"R1": ["hit", "miss", "hit"], "R2": ["hit", "hit", "hit"]},
 "gold3-s003": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-s004": {"R1": ["hit", "miss", "miss"], "R2": ["hit", "hit", "hit"]},
 "gold3-s005": {"R1": ["hit", "hit", "miss"], "R2": ["hit", "hit", "miss"]},
 "gold3-s006": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-s007": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-s008": {"R1": ["hit", "hit", "miss"], "R2": ["hit", "hit", "hit"]},
 "gold3-s009": {"R1": ["partial", "partial"], "R2": ["hit", "hit"]},
 "gold3-s010": {"R1": ["hit", "hit", "hit"], "R2": ["miss", "miss", "hit"]},
 "gold3-s011": {"R1": ["hit", "hit", "hit"], "R2": ["hit", "hit", "hit"]},
 "gold3-s012": {"R1": ["hit", "hit"], "R2": ["partial", "hit"]},
 "gold3-s013": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-s014": {"R1": ["partial", "hit"], "R2": ["partial", "hit"]},
 "gold3-s015": {"R1": ["hit", "partial"], "R2": ["hit", "hit"]},
 "gold3-s016": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-s017": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-s018": {"R1": ["miss", "miss"], "R2": ["hit", "miss"]},
 "gold3-s019": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-s020": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-s021": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-s022": {"R1": ["hit", "miss"], "R2": ["hit", "miss"]},
 "gold3-s023": {"R1": ["hit", "hit"], "R2": ["miss", "hit"]},
 "gold3-s024": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-s025": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-var-001": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-var-002": {"R1": ["hit", "hit", "hit"], "R2": ["hit", "hit", "hit"]},
 "gold3-var-003": {"R1": ["hit", "hit"], "R2": ["hit", "partial"]},
 "gold3-var-004": {"R1": ["hit", "hit", "miss"], "R2": ["hit", "hit", "miss"]},
 "gold3-var-005": {"R1": ["hit", "partial"], "R2": ["hit", "partial"]},
 "gold3-var-006": {"R1": ["hit", "miss", "hit"], "R2": ["miss", "miss", "partial"]},
 "gold3-var-007": {"R1": ["hit", "hit", "partial"], "R2": ["hit", "hit", "hit"]},
 "gold3-var-008": {"R1": ["hit", "hit", "hit"], "R2": ["partial", "hit", "miss"]},
 "gold3-var-009": {"R1": ["partial", "hit"], "R2": ["partial", "hit"]},
 "gold3-var-010": {"R1": ["partial", "hit"], "R2": ["hit", "hit"]},
 "gold3-var-011": {"R1": ["hit", "partial", "hit"], "R2": ["hit", "miss", "hit"]},
 "gold3-var-012": {"R1": ["partial", "hit"], "R2": ["partial", "hit"]},
 "gold3-var-013": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-var-014": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-var-015": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-var-016": {"R1": ["hit", "partial"], "R2": ["hit", "hit"]},
 "gold3-var-017": {"R1": ["hit", "hit", "hit"], "R2": ["hit", "hit", "hit"]},
 "gold3-var-018": {"R1": ["hit", "partial"], "R2": ["hit", "partial"]},
 "gold3-var-019": {"R1": ["partial"], "R2": ["partial"]},
 "gold3-var-020": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
 "gold3-var-021": {"R1": ["hit", "partial"], "R2": ["hit", "hit"]},
 "gold3-var-022": {"R1": ["hit", "hit"], "R2": ["hit", "partial"]},
 "gold3-var-023": {"R1": ["hit", "partial", "miss"], "R2": ["hit", "partial", "miss"]},
 "gold3-var-024": {"R1": ["partial", "partial"], "R2": ["hit", "hit"]},
 "gold3-var-025": {"R1": ["hit", "hit"], "R2": ["hit", "hit"]},
}


def main() -> None:
    packet = {it["id"]: it for it in json.load(open(OUT / "blind_packet.json", encoding="utf-8"))}
    assert len(J) == len(packet) == 100, (len(J), len(packet))
    missing = set(packet) - set(J)
    extra = set(J) - set(packet)
    assert not missing and not extra, (missing, extra)
    bad = []
    for qid, jd in J.items():
        n = len(packet[qid]["key_points"])
        for tag in ("R1", "R2"):
            if len(jd[tag]) != n:
                bad.append((qid, tag, len(jd[tag]), n))
            assert all(p in ("hit", "partial", "miss") for p in jd[tag]), (qid, tag)
    assert not bad, bad
    d = OUT / "judgments_parts"
    d.mkdir(parents=True, exist_ok=True)
    (d / "judgment_01.json").write_text(json.dumps(J, ensure_ascii=False, indent=2), encoding="utf-8")
    print("wrote judgments for", len(J), "items; all array lengths validated against key_points")


if __name__ == "__main__":
    main()
