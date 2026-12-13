# 阶段 12：人工盲评与校准（待真人执行）

## 为什么这一步必须由真人做

执行计划把人工评审定义为"最终仲裁"，并明确禁止编排方（E）代替人工判断。
C 盲评只是机器评分，不是金标准。如果由我（C 的评分者）再冒充人工打分，
QWK/ICC 一致性就变成自己和自己比，失去全部意义。因此这里只提供工具，
实际评分需由你或业务方指定的评审员完成。

## 操作步骤

1. 打开 `calibration_blind_form.html`（浏览器直接打开，无需服务器）。
2. 在顶部填"评审员编号"，例如 `RATER-A`。
3. 逐题评分：
   - 可答题（48 题）：判定 verdict + 六维 1–5 分。
   - 空白题（17 题）：只判定拒答类型，不打六维分数。
   - 每题可写理由（可选）。
   - 评分自动保存在浏览器本地，刷新不丢失。
4. 全部评完后点"导出评分结果 JSON"，得到 `human_calibration_<评审员编号>.json`。
5. 把导出的 JSON 放回本目录。

## 盲评隔离说明

- 工作表中题目已按固定 seed（20261213）重编号为 R01–R65 并随机排序。
- 不显示 B 的模型/配置/版本身份，不显示 C 的 verdict 与六维分数。
- 分层标签（如 core_incorrect）也不在表中显示，仅保留在 `calibration_key.json`，
  供后续计算一致性与偏差分析用，评审员不要打开该文件。

## 一致性计算

建议至少两名评审独立评分（执行计划建议 ≥20 题双人标注）。
回收 ≥1 份 JSON 后运行：

```bash
python evaluation/scripts/c_compute_agreement.py
```

输出 `inter_rater_agreement.json`，包含：
- 每个评审 vs C 盲评的 QWK、完全一致率、相邻一致率、空白题判定一致率。
- 评审两两之间的 QWK（双人时）。
- 阈值判定：QWK < 0.6 告警并需修订 rubric；≥ 0.7 通过。

## 文件清单

- `calibration_blind_form.html` — 评审员填写用的盲评工作表
- `calibration_key.json` — 序号→题目 ID/分层/C 判定的映射（评审员勿看）
- `README.md` — 本说明
- （待回收）`human_calibration_<rater>.json` — 评审导出的评分
- （待生成）`inter_rater_agreement.json` — 一致性计算结果
