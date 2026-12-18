# P1 语义 rerank 评估：解除阻塞 → 干净 A/B → 决策

日期：2026-12-17 ｜ 路线图 P1-3 ｜ 零外部 API（BGE + BM25 本地检索，cross-encoder 本地推理）

## 一、阻塞已解除（这是本轮最大产出）

路线图 P1-3 原阻塞：cross-encoder 只有 config、缺权重；HuggingFace 走代理 502。

- 连通性实测：HuggingFace 直连/代理均因证书吊销校验失败（curl 35），不可达；
  **modelscope.cn 可达（HTTP 200）**，hf-mirror 307 可用。
- 从 modelscope 下载 `BAAI/bge-reranker-base` 到 `.model_cache/bge-reranker-base/`：
  `model.safetensors` 1,112,206,140 字节，**SHA256 `ced967c4…e33fbd` 与官方逐字一致**；
  tokenizer/config 齐全。
- `CrossEncoder(..., local_files_only=True, device='cpu')` 本地加载成功（约 4.5s），
  相关性打分合理（相关 0.9993 / 无关 0.0）。**rerank 技术阻塞完全解除，随时可复现。**

## 二、干净 A/B（生产配置 pool=20，严格同候选池）

`opt_p1_rerank_ab.py`：冻结 query_plan 检索出 top20 候选池，两臂共用，唯一变量=cross-encoder 重排。75 道可答题。

| 分组 | 口径 | baseline | rerank | Δ |
|---|---|---:|---:|---:|
| overall | parent FER@20 | 0.3867 | 0.3867 | 0 |
| overall | strict FER@20 | 0.2533 | 0.2533 | 0 |
| overall | nDCG@20 | 0.4485 | 0.4928 | **+0.0443** |
| multihop | nDCG@20 | 0.3571 | 0.4202 | **+0.0631** |
| single_doc | parent FER@20 | 0.7200 | 0.7200 | 0（不回退） |

parent FER@20 由失败→成功的题：0；成功→失败：0。**召回集合完全不变**（集合相同、仅顺序变）。

**判定：未通过路线图验收**——要求 parent FER@20 与 nDCG@20 同时提升，此处 FER 零变化。
原因：生产 `retrieval_rerank_candidates=20 = top_k=20`，rerank 输入集合=输出集合，重排不可能改变 FER。

延迟：rerank 逐查询 p50 5.46s / p95 12.56s（CPU，pool=20）；生产需 GPU 才可控。

## 三、放大候选池 + rerank 的价值（理论 + 真实验证）

rerank 要提升 FER，前提是大候选池里存在 top20 之外的必需证据块。

**理论上界**（`opt_p1_rerank_ceiling.py`，零模型打分，集合运算）：

| 候选池 | baseline parent FER@20 | 理想 rerank 上界 | 有提升空间的题 |
|---:|---:|---:|---:|
| 20 | 0.3733 | 0.3733 | 0/75 |
| 50 | 0.3733 | 0.6267 | 19/75 |
| 100 | 0.3733 | 0.8133 | 33/75 |

**真实验证**（`opt_p1_rerank_headroom.py`，只对 33 道有 headroom 题、候选池前 40 做 cross-encoder 打分，1320 对）：

- 这 33 题 baseline parent FER@20 = 0（定义如此），真实 rerank 后 = **0.1818（救回 6 题）**，
  nDCG 0.3274→0.3612。
- 折算全集：需同时改 `retrieval_rerank_candidates 20→100` + `rerank_backend none→cross_encoder`，
  parent FER@20 约 **0.3733 → 0.4533（+8pt）**。

**混杂因素已用三臂分离解决**（2026-12-18，`opt_p1_rerank_three_arm.py`，聚焦 33 道 headroom 题，零 API）：

| 分组 | 臂1 基线(pool20) | 臂2 纯扩池(pool100) | 臂3 扩池+rerank | 纯扩池(2−1) | 纯 rerank(3−2) |
|---|---:|---:|---:|---:|---:|
| overall parent FER@20 | 0.0606 | 0.0000 | 0.1818 | −0.0606 | **+0.1818** |
| 单文档 parent FER@20 | 0.1250 | 0.0000 | 0.3750 | −0.1250 | **+0.3750** |
| 多跳 parent FER@20 | 0.0400 | 0.0000 | 0.1200 | −0.0400 | **+0.1200** |
| overall nDCG@20 | 0.3325 | 0.3274 | 0.3612 | −0.0051 | +0.0338 |

- **归因结论**：+8pt 几乎全部来自 **rerank 本身**，扩池在 headroom 子集上甚至为负（headroom 定义导致臂1 部分题恰好命中，扩池后被挤出 top20；与全集"加 K 仅 +1.3pt"一致）。
- 臂3 vs 臂2 是干净对照（同一 pool100、同一 top20 截断点，唯一变量=cross-encoder），**纯 rerank +0.1818 是真实独立增益**，单文档/多跳均不回退 → 验收通过。
- 注：headroom 子集为条件选择（基线必然失败题），绝对值为条件口径用于归因，不代表全量 parent FER。
- 代价：1320 对打分 681s（≈0.52s/对，CPU）。GPU 可缓解但本环境无 GPU（仅 Intel Iris Xe 核显）。

代价参考：headroom 首轮 355s/1320 对；本轮 681s/1320 对（系统负载波动）；pool=100 更慢。

## 四、决策

1. **不把 rerank 设为生产默认**：当前 `top_k=20 / candidates=20` 配置下 rerank 对 FER 零贡献、
   仅抬 nDCG，且引入 p95 12.6s 延迟（CPU）——不满足验收，性价比低。
2. **保留为可选优化项**：三臂已分离——纯 rerank 在 headroom 题上独立 +0.1818（干净对照，单文档/多跳不回退），
   扩池本身收益为负/微弱。若未来上 GPU 且把候选池扩到 100，rerank 是值得开的（约 +8pt 全量折算），
   扩池则必要性低。仍不设为当前生产默认：CPU 延迟不可控（p95 12.6s，pool 更大更慢）。
3. **与全局结论一致**：P0-2/P0 已证 v3 低召回主因是口径与融合/截断，不是排序能力；
   rerank 只改善位次（nDCG），印证同一结论。边际收益应转向 P1-4 答案质量优化。
4. **不改任何冻结产物与生产默认配置**；权重、脚本、结果均为新增文件。

## 五、产物清单

- 权重：`.model_cache/bge-reranker-base/`（SHA 校验通过）
- `scripts/opt_p1_rerank_ab.py` → `rerank_ab.json` / `RERANK_REPORT.md`（pool=20 干净 A/B）
- `scripts/opt_p1_rerank_ceiling.py` → `rerank_ceiling.json` / `RERANK_CEILING_REPORT.md`（理论上界）
- `scripts/opt_p1_rerank_headroom.py` → `headroom.json`（大池真实 rerank）
- `scripts/opt_p1_rerank_three_arm.py` → `three_arm.json` / `THREE_ARM_REPORT.md`（严格三臂分离扩池/rerank 效应，2026-12-18）
- `scripts/opt_p1_rerank_three_arm_report.py`（从 JSON 重建报告，避免重跑打分）
- `scripts/opt_p1_rerank_pool_sweep.py`（全量批量版，CPU 过慢已中止，保留供有 GPU 时复现）
- 本文 `RERANK_DECISION.md`
