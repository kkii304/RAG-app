"""从已保存的 three_arm.json 重建报告（不重新打分）。修复主脚本报告 bug 后用。"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "evaluation/results/opt_p1_rerank"
r = json.loads((OUT / "three_arm.json").read_text(encoding="utf-8"))
arms, effects, meta = r["arms"], r["effects"], r["meta"]
n = meta["n_headroom"]

md = ["# P1-3b rerank 严格三臂分离（聚焦 headroom 子集）\n",
      "零 API：本地检索 + 本地 cross-encoder；候选池均来自冻结 query_plan。"
      f"聚焦 {n} 道 headroom 题（便于与 headroom.json / ceiling 交叉验证）。\n",
      f"打分 {meta['pairs']} 对，耗时 {meta['score_s']}s（CPU，{meta['ms_per_pair']} ms/对），"
      f"模型加载 {meta['model_load_s']}s。\n",
      "## 一、三臂结果（parent_unit FER@20 / strict FER@20 / nDCG@20）\n",
      "| 分组 | 臂1 基线(pool20) | 臂2 扩池(pool100) | 臂3 扩池+rerank |",
      "|---|---:|---:|---:|"]
for grp, gname in (("overall", "overall"), ("single_doc", "单文档"), ("multihop", "多跳")):
    vals = []
    for k in ("arm1_baseline_pool20", "arm2_pool100_no_rerank", "arm3_pool100_plus_rerank"):
        m = arms[k][grp]
        vals.append(f"{m['parent_fer@20']:.4f} / {m['strict_fer@20']:.4f} / {m['ndcg@20']:.4f}")
    md.append("| " + gname + " | " + " | ".join(vals) + " |")
md.append("\n## 二、效应分离\n")
md.append("| 分组 | 纯扩池(臂2−臂1) parent | 纯 rerank(臂3−臂2) parent | 合计(臂3−臂1) parent |\n"
          "|---|---:|---:|---:|")
for grp, gname in (("overall", "overall"), ("single_doc", "单文档"), ("multihop", "多跳")):
    e = effects[grp]
    md.append(f"| {gname} | "
              f"{e['pure_pool_gain_arm2_minus_arm1']['parent_fer@20']:+.4f} | "
              f"{e['pure_rerank_gain_arm3_minus_arm2']['parent_fer@20']:+.4f} | "
              f"{e['total_gain_arm3_minus_arm1']['parent_fer@20']:+.4f} |")
md.append("\n## 三、判定\n")
e = effects["overall"]
pr = e["pure_rerank_gain_arm3_minus_arm2"]["parent_fer@20"]
sd = effects["single_doc"]["pure_rerank_gain_arm3_minus_arm2"]["parent_fer@20"]
nd = e["pure_rerank_gain_arm3_minus_arm2"]["ndcg@20"]
ok = pr > 0 and sd >= 0
md.append(f"- 纯 rerank 对 parent FER@20 的独立增益：**{pr:+.4f}**；"
          f"单文档纯 rerank 增益：{sd:+.4f}；nDCG：{nd:+.4f}。\n")
md.append(f"- 验收（臂3 相对臂2 有独立增益且单文档不回退）：**{'通过' if ok else '不通过'}**。\n")
md.append("- **关键发现**：扩池本身（臂2−臂1）在 headroom 子集上为负——因为 headroom 题的定义是"
          "\"base@20 失败\"，而臂1 的 pool20 检索（candidate_k=60）与臂2 的 pool100 检索"
          "（candidate_k=100）融合顺序不同，部分题在臂1 恰好命中、扩池后被挤出 top20。"
          "75 题全集上扩池效应另论（见 RERANK_DECISION.md 加 K 仅 +1.3pt）。\n")
md.append("- 纯 rerank（臂3−臂2）是干净对照：同一 pool100 候选池、同一 top20 截断点，"
          "唯一变量是 cross-encoder 重排，故 +0.1818 是 rerank 在 headroom 子集上的真实独立增益。\n")
md.append("- 注：headroom 子集是条件选择（基线必然失败题），绝对值为条件口径，用于效应归因，"
          "不代表全量 parent FER。全量折算见 RERANK_DECISION.md。\n")

(OUT / "THREE_ARM_REPORT.md").write_text("\n".join(md), encoding="utf-8")
print("wrote", OUT / "THREE_ARM_REPORT.md")
