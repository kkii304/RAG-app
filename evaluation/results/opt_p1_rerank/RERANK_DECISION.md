# P1 语义 rerank 评估：解除阻塞 → 干净 A/B → 决策

日期：2026-12-17 ～ 12-18 ｜ 路线图 P1-3 ｜ 零外部 API（BGE + BM25 本地检索，cross-encoder 本地推理）

> ## 🟢 最终状态（2026-12-18 晚）：rerank 生产默认 = 关闭（backend=none, candidates=20）
>
> 决策经历三次反转，最终以**全量实测**定案：
> 1. 初判"不设默认"（pool=20 A/B 零增益）；
> 2. 因用户质疑 + headroom 子集折算 +8pt，改为"设默认"（backend=cross_encoder, candidates=100）；
> 3. **全量实测证伪折算**：pool100 实际仅 +1.33pt 且延迟 +24s/题、单文档回退；pool50 折中零增益。
>    用户决定**回滚到关闭**。已回滚 `config.py` / `.env` 的 backend→none、candidates→20，回归验证通过。
>
> 保留的无害改进：模型名对齐 `BAAI/bge-reranker-base`、本地权重优先加载（backend=none 下不生效，未来可复用）。
>
> **关键教训**：headroom 条件子集折算（+8pt）严重高估全量收益——它只算"失败题被救回"，
> 未算 rerank 把命中题挤出去的回退（全量救回4/回退3，净+1题）。条件口径不可外推为全量决策依据。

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

### 决策修订（2026-12-18，用户质疑后重新评估）

此前基于"CPU 延迟不可控"将 rerank 归为可选、不设默认。经复盘，该判断过于保守：
- 延迟理由被夸大（批量压测数字 ≠ 单题线上延迟）；模型可用性经验证无障碍（本地权重可加载）；
- 三臂证明 rerank 有真实独立增益（+0.1818，干净对照），收益明显。用户决定**设为生产默认**。

**最终决策：已设生产默认（两项配置联动）**

| 配置项 | 原值 | 新值 | 位置 |
|---|---|---|---|
| `RETRIEVAL_RERANK_BACKEND` | `none` | `cross_encoder` | `app/config.py` 默认值 + `.env` |
| `RETRIEVAL_RERANK_CANDIDATES` | `20` | `100` | `app/config.py` 默认值 + `.env` |
| `RETRIEVAL_RERANK_MODEL` | `Horizon-Labs/multilingual-reranker-small` | `BAAI/bge-reranker-base` | 同上（对齐实验用模型） |

- **为何必须联动**：pool=20 时 rerank 输入集=输出集，零收益（第二节已证）；扩到 100 才有 +0.1818 空间。只开 backend 不扩池等于白开。
- **加载可靠性**：`app/reranking.py::_load_cross_encoder` 增加本地缓存优先——命中 `.model_cache/bge-reranker-base`（SHA 校验通过）时直接本地加载，规避线上 HuggingFace 502 / 匿名限流。
- **端到端回归**（`verify_rerank_prod.py`，真实 LLM，3 题）：配置联动生效、rerank 真实打分（相关 0.998 / 无关 3.7e-05）、
  可答题引用 [S*]+无 markdown+结构化标题、空白题正确拒答，**ALL PASS**。结果 `prod_rerank_smoke.json`。

**必须标注的代价**：本机 CPU 上端到端单题 23–38s（含 100 对 cross-encoder 打分 + LLM 生成）。
本地权重已消除 HF 502，但 CPU 打分仍慢。**强烈建议生产部署配 GPU**（或把 candidates 调低到 50 折中，
理论空间 19/75 题）。这是收益（+召回）与延迟的产品权衡，需在压测后确认 SLA。

**与全局结论的关系更新**：P0-2 曾判"低召回主因是口径/融合，不是排序能力"——在 pool=20 下成立；
三臂证明在大候选池下 rerank 确有独立召回增益，二者不矛盾（前提不同）。

### ⚠️ 全量实测修正（2026-12-18 晚，设默认后补测）——决策依据被证伪

用户追问"召回和延迟具体变多少"，促使首次在**全量 75 题**上实测新生产配置（`opt_p1_rerank_full_compare.py`，
3000 对打分，零 API）与延迟（`verify_rerank_latency.py`）。结果推翻了设默认的核心依据：

| 指标 | 旧生产(pool20 无rerank) | 新生产(pool100+rerank) | 变化 |
|---|---:|---:|---:|
| parent FER@20（全量） | 0.3867 | 0.4000 | **+1.33pt**（非折算的 +8pt） |
| strict FER@20（全量） | 0.2533 | 0.2267 | −2.66pt |
| 单文档 parent FER@20 | 0.7200 | 0.7200 | 0（回退：strict −0.08、nDCG −0.038） |
| 多跳 parent FER@20 | 0.2200 | 0.2400 | +2pt（nDCG +0.0577） |
| 检索+rerank 延迟（预热后） | 均值 0.89s / p95 1.21s | 均值 24.8s / p95 28.2s | **+23.9s / +27s** |

- **救回 4 题、回退 3 题**，净 +1 题。此前 headroom 折算 +8pt 错在只算"基线失败题被救回"，
  未计入 rerank 把原本命中的题挤出去（3 题回退，其中 2 题是单文档）。
- **代价极大**：延迟增加约 24s/题（CPU），而召回净增益仅 +1.33pt，且单文档质量回退。
- **结论**：以当前数据看，**rerank 设为生产默认的性价比极低**——这与本节早前"设为默认"的判断相反。
  早前判断基于 headroom 子集折算，属条件口径高估。详见 `FULL_COMPARE_REPORT.md`、`rerank_latency.json`。
- **pool=50 折中实测同样证伪**（`opt_p1_rerank_pool50_eval.py`，全量 3750 对打分）：
  parent FER@20 = 0.3867 → 0.3867（**零增益**），strict −0.0133，仅 nDCG +0.0326。
- **最终决策（用户确认）：回滚到关闭**。已改回 `backend=none / candidates=20`（模型名与本地权重加载改进保留），
  回归验证：backend=none 下输入顺序不被重排，配置生效。三种配置全量召回对比：
  旧生产 0.3867（性价比最高）> pool100 0.4000（+1.33pt 但 +24s）> pool50 0.3867（零增益）。

## 五、产物清单

- 权重：`.model_cache/bge-reranker-base/`（SHA 校验通过）
- `scripts/opt_p1_rerank_ab.py` → `rerank_ab.json` / `RERANK_REPORT.md`（pool=20 干净 A/B）
- `scripts/opt_p1_rerank_ceiling.py` → `rerank_ceiling.json` / `RERANK_CEILING_REPORT.md`（理论上界）
- `scripts/opt_p1_rerank_headroom.py` → `headroom.json`（大池真实 rerank）
- `scripts/opt_p1_rerank_three_arm.py` → `three_arm.json` / `THREE_ARM_REPORT.md`（严格三臂分离扩池/rerank 效应，2026-12-18）
- `scripts/opt_p1_rerank_three_arm_report.py`（从 JSON 重建报告，避免重跑打分）
- `scripts/opt_p1_rerank_pool_sweep.py`（全量批量版，CPU 过慢已中止，保留供有 GPU 时复现）
- **生产落地（2026-12-18）**：`app/config.py`（3 项默认值）、`app/reranking.py`（本地权重优先加载）、`.env`（本地覆盖）；
  `scripts/verify_rerank_prod.py` → `prod_rerank_smoke.json`（端到端回归 ALL PASS）
- **全量实测修正（2026-12-18 晚）**：`scripts/opt_p1_rerank_full_compare.py` → `full_compare.json` / `FULL_COMPARE_REPORT.md`；
  `scripts/verify_rerank_latency.py` → `rerank_latency.json`
- 本文 `RERANK_DECISION.md`
