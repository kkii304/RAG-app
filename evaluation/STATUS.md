# RAG 评测执行状态

更新时间：2026-12-13

| 阶段 | 状态 | 结果 |
|---|---|---|
| 0. 范围与口径冻结 | 完成 | 严格拒答、全必需证据、同模型试点、人工校准 |
| 1. 语料与 OCR 审计 | 完成 | 364 页，正文 OCR 通过，1 个已确认空白页 |
| 2. chunk 与稳定证据映射 | 完成 | 657 chunks，363 个内容页全覆盖 |
| 3. 10 个种子问答 | 完成 | 业务方已确认，10/10 证据 chunk 已映射 |
| 4. 50 题试点 | 完成 | 业务方已确认；10 道空白题辅助验证均不可回答 |
| 5. 300 题正式候选集 | 完成 | 业务方已确认；22 个口语变体 |
| 6. gold 审计与冻结 | 完成 | 300 题通过审计并冻结 |
| 7. 数据划分与盲化 | 完成 | dev/test 各 120，adversarial 60；证据重叠 0 |
| 8. B 真实 RAG 运行 | 完成 | 322/322 成功，0 失败 |
| 9. 检索评测 | 完成 | 240 道可回答核心题指标已冻结 |
| 10. 生成与引用评测 | 完成 | C 阶段盲评已覆盖（240 核心 + 60 空白 + 22 变体） |
| 11. C 盲评 | 完成 | 322/322 已评；`c_in_session_judge/`，冻结哈希未变 |
| 12. 人工校准 | 准备就绪，待真人评分 | 已生成盲评工作表（65 题，去重编号/隐藏 C 判定）+ 一致性脚本；待评审导出 JSON |
| 13. 配置对比与错误归因 | 待办 | 已有错误归因；严格配对退化率因缺 seed 基线不可算 |
| 14. 统计报告与发布判断 | 待办 | 统计报告已出；发布判断待人工校准后定 |

## 当前阶段

C 盲评已完成。由于环境中唯一配置的 LLM 是 B 的生成模型 `deepseek-chat`，
为满足盲评隔离未复用；C 由会话内新评测智能体（in-session-evaluator）直接
按盲评包评分，prompt 为 `c_judge_prompt_v1`（SHA-256 见 config.json）。

阶段 12 准备：`evaluation/results/c_in_session_judge/human_calibration/`
- `calibration_blind_form.html` — 真人盲评工作表（65 题，R01–R65 随机编号，隐藏 B 身份与 C 判定）
- `calibration_key.json` — 序号映射（评审员勿看）
- 回收评审 JSON 后运行 `python evaluation/scripts/c_compute_agreement.py` 算 QWK/ICC

结果：`evaluation/results/c_in_session_judge/`
- 核心题 240：严格正确率 0.9042（Wilson 95% CI 0.8603–0.9353）
- 单 chunk 0.9583 vs 多 chunk 0.8500；dev 0.8833 vs test 0.9250
- 空白题 60：100% 正确拒答，0 幻觉
- 口语变体 22：可答 20 题严格正确率 0.75（较核心题 -15.4pp）；2 题正确拒答

B 交付清单和哈希：

`evaluation/results/gold_v1_b/b_handoff_manifest.json`

B 交付清单和哈希：

`evaluation/results/gold_v1_b/b_handoff_manifest.json`

完整交接文档：

`evaluation/handoff/README.md`
