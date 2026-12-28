# Agent-test · ragent（RAG + Agent 知识库问答系统）本地免费部署与评测

本仓库是 [nageoffer/ragent](https://github.com/nageoffer/ragent) 的本地化部署、扩展与评测工程：

- `ragent/`：上游 ragent 源码（Java 21/Spring Boot + React/TypeScript），新增两个未跟踪类，另对 `MultiQuestionRewriteService.java` 打了一处查询改写稳定性补丁（见文末「相对上游 ragent 的改动」）
- `ragent-local/`：本地一键部署配置、脚本、语料与评测报告，全部模型走**免费方案**（智谱免费档 + 本地 CPU 推理的 Embedding / Rerank）
- `docs/interview-guide.md`：面试讲解指南（架构、核心链路、本地化改造、评测数据、踩坑与高频问答）

## 快速开始

环境要求：Windows、Docker Desktop、JDK 21、Maven（或仓库自带 `mvnw`）、Node.js、Python 3.11+（用于本地检索服务与评测脚本）。

1. 构建后端与前端依赖：
   - `cd ragent && mvnw.cmd -DskipTests package`
   - `cd ragent/frontend && npm install`
2. 准备本地检索服务的 Python 环境与模型（约 1.7 GB，不随仓库提交）：
   - `cd ragent-local/embed-server && python -m venv .venv && .venv\Scripts\pip install -r requirements.txt`
   - `cd ragent-local && embed-server\.venv\Scripts\python.exe scripts\download_models.py`
3. 复制 `ragent-local\.env.example` 为 `ragent-local\.env`，填入自己的智谱 API Key（`ZHIPU_API_KEY`）
4. 双击 `ragent-local\start-all.bat`：启动 Docker → PostgreSQL(pgvector)/Redis/RustFS/RocketMQ → 本地 Retrieval 服务(:11434) → MCP(:9099) → 后端(:9090) → 前端(:5173)
5. 浏览器打开 http://127.0.0.1:5173 ，账号 `admin / admin`；停止：双击 `ragent-local\stop-all.bat`（保留数据）
6. 新环境首次评测前执行一次 `embed-server\.venv\Scripts\python.exe scripts\apply_prompt_patch.py`（激活带「多子问逐项作答」规则的自定义智能体）

> 本地 Retrieval 服务（`ragent-local/embed-server/server.py`）使用 fastembed 在 CPU 上同时提供 `/v1/embeddings`（Qwen3-Embedding-0.6B，1024 维）与 `/v1/rerank`（bge-reranker-v2-m3-int8，sigmoid 分数）。首次运行会从 hf-mirror 下载模型到 `ragent-local/embed-server/models`（约 1.7 GB，已被 `.gitignore` 排除）。

## 本次改进

1. **扩语料 + 调小分块，让检索指标有区分度**
   - `ragent-local/eval/corpus/` 从 3 篇扩到 11 篇（新增 8 篇同域干扰文档：API 接入、安全合规、定价商务、客户案例、版本记录、移动端、故障排查、数据迁移）
   - 通过上传接口的 `ingestionSpec` 把分块设为 `maxChars=180, overlapChars=30`，语料共 57 个 chunk
2. **接入真实本地 Rerank，并做前后对比**
   - 新增 `LocalRerankClient`（provider=ollama），配置 `ai.rerank.default-model: rerank-local`，失败降级 `rerank-noop`
   - 配合证据闸门 `min-rerank-score: 0.2`，无关问题整批丢弃
3. **修复 m03 漏答**
   - 通过自定义智能体覆盖 `AGENT_MAIN` 提示词槽位，补充「多子问必须逐项作答」规则（`ragent-local/config/prompt-patches/AGENT_MAIN.md` + `scripts/apply_prompt_patch.py`）
4. **评测脚本增强**
   - 新增 Top1 文档准确率、Doc-level MRR、平均引用文档数；支持分块参数、运行标签、`ingestionSpec` 上传；补全拒答判定词
5. **评测集扩到 53 条，覆盖全部 11 篇语料**
   - 在原有 20 条（只覆盖 3 篇原始文档）基础上新增 33 条：覆盖 API 接入、安全合规、定价商务、客户案例、版本记录、移动端、故障排查、数据迁移 8 篇文档，并补 2 个多轮与 1 个新拒答
   - 脚本支持 `expected_docs`（同一事实多篇文档都有记载时声明全部可接受来源，避免误判未命中）
6. **修复查询改写稳定性问题**
   - `fast` 档首选改为 `glm-4-flash`（`glm-4-flash-250414` 会把改写指令当问答直接作答）
   - 定位到 `glm-4-flash` 改写偶发丢实体/拆分不一致；试过切到 `glm-4.5-flash`（6/6 通过但单条 15~41 s，过慢已改回）
   - 经确认后给上游 `MultiQuestionRewriteService.java` 打补丁：单轮跳过 LLM 改写、解析/校验失败重试 1 次、拆分一致性校验、多轮兜底并入上一轮提问；53 题回归 **53/53 = 100%**，平均耗时 8.45 s → 5.97 s

## 评测结果

### 20 条基线对比（单跳 8 / 多跳 5 / 拒答 4 / 多轮 3）

| 配置 | 总正确率 | 答案准确率 | Top1 文档 | MRR | 平均耗时 | P95 |
|---|---|---|---|---|---|---|
| 首轮：3 篇语料 + noop | 95.0% (19/20) | 93.8% (15/16) | - | - | 5.22 s | 9.43 s |
| 扩语料 11 篇 / 57 chunk + noop rerank | 100% (20/20) | 100% (16/16) | 50.0% (8/16) | 0.7208 | 4.84 s | 7.02 s |
| 同上 + 本地 rerank | 100% (20/20) | 100% (16/16) | **75.0% (12/16)** | **0.8646** | 7.41 s | 12.99 s |

### 53 条全覆盖评测（当前，本地 rerank + glm-4-flash + 查询改写补丁）

| 指标 | 数值 |
|---|---|
| 总正确率 | **100%（53/53）** |
| 答案准确率（非拒答） | **100%（47/47）** |
| 检索命中率 | 100%（47/47） |
| Top1 文档准确率 | **100%（47/47）** |
| Doc-level MRR | **1.0** |
| 拒答正确率 | 100%（6/6） |
| 平均耗时 / P95 / 首字 | **5.97 s / 8.87 s / 4.57 s** |

打补丁前为 50/53（94.3%，报告 `eval-local-rerank-53-20261228-174116.md`），三条失败（`m01`/`k03`/`v01`）均为查询改写环节；补丁说明见 `ragent-local/README.md`。当前主报告：`ragent-local/eval/reports/eval-rewrite-fix-53-20261228-182516.md`。

**Rerank 消融（53 题，同条件）**

| 配置 | 总正确率 | 答案准确率 | Top1 文档 | MRR | 平均耗时 | P95 |
|---|---|---|---|---|---|---|
| `rerank-noop` | 98.1%（52/53） | 97.9%（46/47） | 95.7%（45/47） | 0.9734 | 4.63 s | 7.74 s |
| `rerank-local` | **100%（53/53）** | **100%（47/47）** | **100%（47/47）** | **1.0** | 5.97 s | 8.87 s |

noop 下 `c02`（加密密钥轮换周期）因正确 chunk 未进上下文而拒答，精排修复。报告：`eval-noop-rerank-53-20261228-183849.md`、`eval-rewrite-fix-53-20261228-182516.md`。

## 目录结构

```
.
├── LICENSE                # 本仓库原有 LICENSE
├── README.md
├── ragent/                # 上游 ragent 源码（Apache-2.0，见 ragent/LICENSE）
│   ├── agent/  bootstrap/  framework/  infra-ai/  mcp-server/  rag/  ...
│   └── frontend/          # React 18 + TypeScript + Vite + Tailwind
└── ragent-local/          # 本地部署与评测
    ├── start-all.bat / stop-all.bat / bin/run-*.bat
    ├── config/            # application.yaml 覆盖配置、prompt 补丁
    ├── embed-server/      # 本地 Embedding + Rerank 服务（fastembed）
    ├── eval/              # 语料（11 篇）、评测集（20 条）、run_eval.py、reports/
    ├── scripts/           # apply_prompt_patch.py
    ├── sql/               # 初始化 SQL（vector(1024)）
    └── docker-compose.yaml
```

## 相对上游 ragent 的改动

新增文件（未跟踪）：

- `ragent/infra-ai/src/main/java/com/nageoffer/ai/ragent/infra/chat/ZhipuChatClient.java`：智谱对话客户端（OpenAI 兼容，处理 `thinking:{type:disabled}`）
- `ragent/infra-ai/src/main/java/com/nageoffer/ai/ragent/infra/rerank/LocalRerankClient.java`：本地 Rerank 客户端（`POST /v1/rerank`）

修改上游已有文件（用户确认后实施）：

- `ragent/rag/src/main/java/com/nageoffer/ai/ragent/rag/core/rewrite/MultiQuestionRewriteService.java`：单轮跳过 LLM 改写（避免丢实体、省一次调用）、改写解析/校验失败重试 1 次、拆分一致性校验（单条子问须与 rewrite 语义一致）、多轮兜底把上一轮提问并入
- `ragent/rag/src/test/java/com/nageoffer/ai/ragent/rag/rewrite/MultiQuestionRewriteWindowTest.java`：同步测试契约（首轮无历史改为跳过改写、不调用模型）

## 安全说明

- `ragent-local/.env`、运行日志、数据库/对象存储数据目录、`.venv` 与模型缓存均不提交（见 `.gitignore`）
- Key 只通过环境变量 `ZHIPU_API_KEY` 读取，配置文件中不含任何密钥
