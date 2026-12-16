# 20 题精简盲评抽样说明（编排方文件，评审员勿看）

生成时间：2026-12-16 ｜ seed：`2026121620` ｜ 源样本：116 题 ｜ 抽中：20 题

## 抽取原则

- 分层配额按 20/116 比例取整，并保证 7 个 stratum 各至少 1 题；层内按 split 轮转取，层内顺序由固定 seed 打乱。
- 表单顺序再次由同一 seed 打乱后重编号 R01–R20；表单不显示 stratum、C 判定/分数与 B 身份。
- 评分规则沿用 Rubric v1：可答题打六维 1–5 分 + 判定；空白题只选拒答类型，不打六维。

## 配额与分布

| stratum | 配额 | 源样本数 |
|---|---|---|
| core_partially_correct | 8 | 45 |
| core_incorrect | 3 | 20 |
| variant_non_correct | 3 | 18 |
| blank_adversarial | 3 | 15 |
| core_correct_dev | 1 | 8 |
| core_correct_test | 1 | 8 |
| variant_abstain | 1 | 2 |

- split 分布：{'dev': 10, 'test': 6, 'adversarial': 4}
- C 判定分布：{'partially_correct': 8, 'incorrect': 6, 'correct': 2, 'correct_refusal': 4}
- 可答题（六维）：16 题 → 96 个分数对，满足 QWK 计算需要
- 空白/拒答题（仅 verdict）：4 题

## 使用方式

1. 评审员打开 `human_calibration/calibration_blind_form_20.html`，填评审编号，逐题评分后导出 JSON。
2. 导出文件名形如 `human_calibration_20_<rater>.json`，放回 `human_calibration/`。
3. 运行 `python evaluation/scripts/v2_compute_agreement.py --set 20` 计算一致性（输出 `inter_rater_agreement_20.json`）。
4. `calibration_key_20.json` 与 `calibration_20_selection.md` 仅供编排方核对，评审员不要打开。
