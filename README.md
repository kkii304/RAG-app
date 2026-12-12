---
title: Zhihui KnowledgeHub
emoji: 📚
colorFrom: indigo
colorTo: blue
sdk: docker
app_port: 8000
pinned: false
---

# 知汇 KnowledgeHub

面向个人与小团队的私有 RAG 知识库。当前版本具备 Web、Electron 桌面端、多人协作、管理员权限和公网部署能力，采用 Python FastAPI + 原生 Web 前端，并通过 Docker/Caddy 或本机隧道发布。

![登录界面](login-preview.png)

## 当前已实现

- 邮箱注册、登录、退出和 HttpOnly 会话 Cookie。
- 可选邮箱验证、验证邮件重发和密码重置；SMTP 未配置时写入本地开发邮箱。
- 手机号验证码登录/注册，支持短信 Webhook 和本地开发验证码。
- 每位用户自动获得个人工作区与默认知识库。
- 团队工作区、成员邀请、管理员/编辑者/只读角色。
- 知识库级访问范围与成员授权。
- 创建多个私有知识库。
- 同名文件自动形成版本，检索只使用当前版本，删除当前版本后恢复上一版。
- 失败资料可重新解析。
- 持久后台任务：上传后立即返回，OCR、解析和压缩包处理不阻塞页面。
- 上传并解析：
  - PDF
  - Word（DOCX）
  - PowerPoint（PPTX）
  - Excel（XLSX）
  - CSV
  - TXT / Markdown
- PNG / JPG / WebP 图片 OCR
- 扫描版 PDF 页面 OCR
- ZIP/7Z/RAR（安全解压并逐文件入库）
- 按标题、段落、页、幻灯片和工作表生成结构感知切片，并使用中文/英文标点递归切分。
- 短段落在同一章节内自动合并，长文本保留可配置 overlap，并为 Embedding 补充文件名、章节和位置上下文。
- 默认使用本地 `BAAI/bge-small-zh-v1.5` 生成 512 维中文语义向量，查询与文档采用 BGE 非对称输入。
- 保留中文/英文关键词混合检索；本地模型不可用时降级到哈希向量，也可由工作区配置 OpenAI-compatible Embedding 覆盖。
- Embedding 模型切换后，可先运行 `python scripts/reindex_embeddings.py` 检查旧索引，再添加 `--apply` 重建文档 chunks 和向量。
- 自动分类、主题知识卡和跨版本冲突提示。
- 持久流式会话，问答历史跨刷新保留。
- Yjs 多人实时知识卡协作，支持在线人数与快照恢复。
- HTTP 增量同步降级：不支持 WebSocket 的隧道仍可多人编辑知识卡。
- 知识卡评论、解决状态、命名版本保存与恢复。
- 未注册邮箱团队邀请，受邀邮箱注册后自动加入团队。
- 团队每月提问额度和总存储额度。
- 资料文件名、标签、摘要搜索与处理状态筛选。
- 资料上传与直接问答合并在同一知识库页面。
- 主题知识卡可打开关联资料，也可独立删除而不删除原文件。
- RAG、LLM、API 等技术缩写强信号检索，过滤无关泛化问句命中。
- 多轮问题会基于最近会话历史改写成独立 query，并生成少量扩展 query 进行加权 RRF 融合；原问题始终保留为最高权重检索路径。
- 未配置 LLM 时仍支持本地追问补全和复合问题拆分，保证基础召回能力不依赖外部模型。
- 无 LLM 检索支持 PRF 伪相关反馈二次召回，并为每个子查询保留至少一条覆盖结果。
- 本地抽取式回答会使用最多 5 条去重证据，而不是只看前 3 条。
- Sparse BM25 与 Dense BGE 双路召回使用可配置加权 RRF，纯语义命中不会被零词面覆盖过滤。
- 检索索引会缓存预解析的 token、向量矩阵和候选索引；小库使用精确矩阵检索，大库自动切换 USearch HNSW。
- 可选多语言 Cross-Encoder Rerank，支持失败自动回退；默认关闭，避免未预热的重排模型拖慢首个请求。
- 发给 LLM 的证据会按父章节扩展、去重并限制总字符预算；界面展示和引用仍使用命中子块，便于精确追溯。
- 生成 Prompt 会带入受限的最近会话历史；答案引用只接受实际发送给模型的 source ID，无效引用会被移除。
- 回答先原样展示检索原文，再展示大模型补充回答。
- 个人工作区可配置大模型，提供 OpenAI、DeepSeek、通义千问等预设。
- 协作知识卡支持拖动资料或主题卡进入共同编辑，并生成协作者可见的共享快照。
- 未配置模型时显示醒目提示，清除 Key 后立即恢复未配置状态。
- 最近会话统一显示在侧边栏，并支持跨知识库切换。
- 协作右栏按“知识资料、版本提交、评论”排列，评论支持回复。
- 回答采用中文标题层级、重点加粗和分段排版。
- 模型回答可命名收藏到“我的笔记”。
- 团队管理工作台：资源概览、模型配置、加密密钥与审计记录。
- Electron Windows 桌面客户端。
- 提问返回带文件名和定位信息的引用。
- 可配置任意 OpenAI-compatible 模型进行基于检索证据的扩展回答。
- 用户之间的数据隔离测试。
- 账号注销：删除个人工作区、资料、问答和协同快照，并阻止误删共享团队资产。
- 生产配置校验、可信代理客户端识别和数据库/Worker 健康检查。

## 暂未实现

- 正式对象存储环境的上传、备份和恢复演练。
- Windows/macOS 代码签名及正式安装器。
- 中文重排模型与 500 题正式评测。
- 多副本、自动故障转移和正式公网 GA 合规验收。

这些能力会按 `docs/SOLO_ROADMAP.md` 的顺序逐步加入。

## 本地启动

直接双击 `start.cmd`，或在命令行运行：

```cmd
cd /d D:\知识库项目
start.cmd
```

打开 <http://127.0.0.1:8000>。

![知识库问答界面](ui-app-workspace.png)

如系统允许执行 PowerShell 脚本，也可以运行 `.\start.ps1`；当前电脑默认禁止脚本，因此 `start.cmd` 是推荐入口。

如需在新电脑重新安装：

```powershell
cd D:\知识库项目
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
cd collab
npm.cmd ci
npm.cmd run build:client
cd ..
cd desktop
npm.cmd ci
cd ..
Copy-Item .env.example .env
start.cmd
```

当前电脑已将 Node 协同依赖和 Electron 依赖安装到项目内。

## 公网部署

Hugging Face Spaces 免费 Docker 部署见
[Hugging Face Spaces 部署指南](docs/HUGGINGFACE_DEPLOYMENT.md:1)。
独立 GitHub Pages 前端部署见
[GitHub Pages 部署指南](docs/GITHUB_PAGES_DEPLOYMENT.md:1)。

本地 SQLite 与文件存储、Supabase 数据迁移见
[本地数据库指南](docs/LOCAL_DATABASE.md:1)。
阿里云 ECS + Docker + Caddy 公网部署见
[阿里云部署指南](docs/ALIYUN_DEPLOYMENT.md:1)。

Windows 本机快速生成公网 HTTPS 地址：

```powershell
.\scripts\public_deploy.ps1
```

地址会写入 `.public-run\PUBLIC_URL.txt`。停止服务：

```powershell
.\scripts\public_stop.ps1
```

临时隧道适合验收，不适合作为正式 GA 地址。域名、Linux 服务器、Docker、备份和恢复的完整步骤见 [公网部署指南](docs/PUBLIC_DEPLOYMENT.md:1)。

## 邮件配置

生产环境在 `.env` 中配置：

```dotenv
APP_PUBLIC_URL=https://你的域名
REQUIRE_EMAIL_VERIFICATION=true
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_USERNAME=
SMTP_PASSWORD=
SMTP_FROM=知汇 <no-reply@example.com>
SMTP_USE_TLS=true
```

未配置 SMTP 时，开发邮件写入 `data/dev_outbox.jsonl`，不会外发。

## 短信配置

短信通过 `SMS_WEBHOOK_URL` 对接供应商适配层，请求体为：

```json
{"phone":"+8613800000000","code":"123456","purpose":"login","template":"zhihui_login_code"}
```

未配置 Webhook 时，验证码写入 `data/dev_outbox.jsonl`，开发环境会直接填入登录框。

## 使用模型回答（可选）

编辑 `.env`：

```dotenv
LLM_BASE_URL=https://你的兼容服务/v1
LLM_API_KEY=你的密钥
LLM_MODEL=你的模型名
```

未配置模型时，系统仍可检索并返回证据摘录，界面会明确标记为“本地检索模式”。

## 测试

```powershell
cd D:\知识库项目
.\.venv\Scripts\python.exe -m pytest
```

## 数据目录

默认数据位于 `zhihui/data/`：

- `zhihui.db`：账号、会话、知识库、文件和切片元数据。
- `uploads/`：上传的原始文件。

数据库和上传文件已加入 `.gitignore`，不要提交真实用户资料。

## 安全说明

- 密码使用 scrypt 哈希；会话令牌只存哈希。
- Web 会话使用 HttpOnly、SameSite=Lax Cookie。
- 所有知识库和文件查询都校验当前用户的工作区成员关系。
- 上传文件名被重写，原文件使用服务端生成路径。
- 当前适合本地或受控内测，未经过公网级别的完整安全审计。

## OCR 说明

Windows 环境默认使用系统自带的 Windows OCR，不需要额外安装模型。中文识别效果取决于系统已安装的语言包。也可以安装 Tesseract 并将 `OCR_BACKEND=tesseract`；生产环境应固定 OCR 语言包和版本，并评估扫描件识别质量。

## 部署与桌面端

- 容器部署：[docker-compose.yml](docker-compose.yml)、[Dockerfile](Dockerfile)、[Caddyfile](deploy/Caddyfile)
- 桌面端源码：[desktop](desktop)
- Windows 便携版：[知汇-Windows-Portable.zip](desktop/release/知汇-Windows-Portable.zip)

当前机器没有 Docker，容器配置已完成语法检查但尚未在本机启动。Windows 便携版已实际启动并通过浏览器自动检查。

数据库层支持本地 SQLite 与生产 PostgreSQL。`DATABASE_URL` 为空时使用 SQLite；生产 Compose 默认启动 PostgreSQL。

文件存储支持本地磁盘和 S3-compatible 对象存储。配置 `S3_BUCKET`、`S3_ENDPOINT_URL` 和访问凭证后，原文件直接保存到对象存储。

