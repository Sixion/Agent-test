# ragent 本地部署说明（ragent-local）

本目录是 `ragent/` 的本地运行配置、辅助脚本与评测工程，**不修改 ragent 仓库已有的跟踪文件**（只在 `infra-ai` 新增两个未被上游跟踪的客户端类，见文末「相对上游的改动」）。

## 一键启停

- 启动：双击 `start-all.bat`（或命令行 `start-all.bat`）
  - 自动：启动 Docker Desktop（如未运行）→ 等 Docker 就绪 → `docker compose up -d` → 等 postgres 健康
    → 本地 Retrieval 服务(:11434，Embedding + Rerank) → MCP Server(:9099) → 后端(:9090) → 前端(:5173)
  - 已运行的服务会自动跳过；日志写入 `logs\`
- 停止：双击 `stop-all.bat`（停掉 5173/9090/9099/11434 及依赖容器，数据保留）

启动后访问 http://127.0.0.1:5173 ，账号 `admin / admin`。

### 新环境首次准备（克隆仓库后）

```bat
:: 1) 构建后端 jar 与前端依赖
cd ragent
mvnw.cmd -DskipTests package
cd frontend && npm install && cd ..

:: 2) 准备本地 Retrieval 服务的 Python 环境与模型
cd ..\ragent-local\embed-server
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
cd ..
embed-server\.venv\Scripts\python.exe scripts\download_models.py

:: 3) 配置 Key 并启动
copy .env.example .env   :: 填入 ZHIPU_API_KEY
start-all.bat
```

- 模型缓存（约 1.7 GB）不进仓库；`bin\run-embed.bat` 会在两个模型都已缓存时自动设置 `HF_HUB_OFFLINE=1`，否则允许从 `hf-mirror.com` 下载
- 数据库结构来自 `sql\` 初始化脚本，容器首次启动时自动执行；`vector` 列已是 1024 维

## 目录说明

| 路径 | 用途 |
|---|---|
| `.env` | 本机环境变量（`ZHIPU_API_KEY`），不入库；模板见 `.env.example` |
| `config\application.yaml` | 后端覆盖配置（Spring `additional-location` 加载）：智谱免费对话/视觉模型、本地 Embedding + 本地 Rerank、S3=19000 |
| `config\prompt-patches\AGENT_MAIN.md` | 评测用「Agent 人设」补丁（补充多子问逐项作答规则） |
| `scripts\apply_prompt_patch.py` | 把上面的补丁创建为自定义智能体并激活（内置智能体不可编辑） |
| `docker-compose.yaml` | 依赖容器：PostgreSQL(pgvector pg17) / Redis / RustFS / RocketMQ 5.2 |
| `sql\` | 数据库初始化脚本（已改为 `vector(1024)`，对应本地 Embedding 模型维度） |
| `embed-server\` | 本地免费 Retrieval 服务（fastembed）：`/v1/embeddings` + `/v1/rerank`，端口 11434；`requirements.txt` 列依赖 |
| `scripts\` | `apply_prompt_patch.py`（应用评测人设补丁）、`download_models.py`（预下载模型缓存） |
| `bin\run-*.bat` | 各服务单独的启动脚本（由 start-all 调用，也可单独运行） |
| `logs\` | 各服务运行日志 |
| `eval\` | 评测集（53 条，覆盖全部 11 篇语料）、语料文档（11 篇）、评测脚本与报告 |
| `testdoc\` | 冒烟测试用文档 |

## 模型说明

- 对话 / 意图 / 改写 / 审核：智谱免费档 `glm-4-flash-250414` / `glm-4-flash` / `glm-4.5-flash` 按档位配置
  - `fast` 档（查询改写等）：`glm-4-flash` 优先（快、基本按 JSON 输出）；`glm-4-flash-250414` 会把改写指令当问答直接作答；`glm-4.5-flash` 输出最稳但单次 20 s+，只作最后兜底
  - `standard` 档（最终回答）：`glm-4-flash-250414` 优先
- 图片理解：智谱 `glm-4v-flash`（免费档）
- Embedding：本地 `Qwen/Qwen3-Embedding-0.6B`（fastembed onnx 量化版），**1024 维**，候选 id `qwen3-emb-local`
- Rerank：本地 `BAAI/bge-reranker-v2-m3-int8`（fastembed CrossEncoder，约 0.57 GB，CPU 推理），候选 id `rerank-local`，失败时自动降级到 `rerank-noop`
  - 本地服务返回 sigmoid 归一化到 (0,1) 的 `relevance_score`，配合 `rag.search.evidence.min-rerank-score: 0.2` 的证据闸门工作
- 创建知识库时 `embeddingModel` 字段必须填候选 id **`qwen3-emb-local`**（不是模型名）

### 本地 Retrieval 服务（embed-server）

```
POST /v1/embeddings   {"input": ["..."]}                      -> OpenAI 风格
POST /v1/rerank       {"query": "...", "documents": [...], "top_n": 10} -> {"results":[{"index":0,"relevance_score":0.99}, ...]}
GET  /health          查看模型名与 rerank 是否已预热
```

- 模型缓存于 `embed-server\models`，首次运行需联网下载（默认走 `hf-mirror.com`，可执行 `scripts\download_models.py` 预先下载）；模型齐全后 `run-embed.bat` 自动切换为离线加载
- 重排模型在服务启动时后台预热（`RERANK_PREWARM=0` 可关闭）；不修改 `server.py` 里默认模型即可复用

### 开关 Rerank

`config\application.yaml` 中 `ai.rerank.default-model`：

- `rerank-local`：本地精排（默认）
- `rerank-noop`：关闭精排，只做截断（改完需重启后端）

## 评测

```bat
:: 在 ragent-local 目录下；默认知识库 eval_kb_v3 / kb_eval_v3，分块 180 字 / 重叠 30 字
embed-server\.venv\Scripts\python.exe eval\run_eval.py --tag local-rerank
:: 跳过上传/分块，直接复用已就绪的评测知识库
embed-server\.venv\Scripts\python.exe eval\run_eval.py --skip-ingest --tag local-rerank
:: 只跑指定题目
embed-server\.venv\Scripts\python.exe eval\run_eval.py --skip-ingest --ids s01,t01,r01
:: 应用评测用 Agent 人设补丁（新环境首次评测前执行一次）
embed-server\.venv\Scripts\python.exe scripts\apply_prompt_patch.py
```

- 语料：`eval\corpus\` 共 11 篇（3 篇原始手册 + 8 篇同域干扰文档：API 接入、安全合规、定价商务、客户案例、版本记录、移动端、故障排查、数据迁移），180 字分块后共 57 个 chunk
- 分块参数通过上传接口的 `ingestionSpec` 下发，不传则用系统默认（1024 字）
- 评测集 `eval\eval_set.jsonl`：53 条 = 单跳 24 / 多跳 18 / 拒答 6 / 多轮 5，覆盖全部 11 篇语料（原 20 条只覆盖 3 篇原始文档，新增 33 条覆盖 8 篇扩展文档与 2 个新拒答/多轮场景）
- 同一事实在多篇文档都有记载时，用 `expected_docs` 声明全部可接受来源（避免把「另一篇也写了」误判为未命中）；`expected_doc` 保留为主来源
- 指标：检索命中率（任一可接受来源出现在引用 sources）、Top1 文档准确率（首个引用文档属于可接受来源）、Doc-level MRR、答案关键词准确率、拒答正确率、引用率、平均/P95 耗时、首字耗时
- 报告输出到 `eval\reports\eval-<tag>-<时间>.json` 和 `.md`

### 基线对比（2026-12-28）

| 配置 | 总正确率 | 答案准确率 | 检索命中率 | Top1 文档 | MRR | 平均耗时 | P95 |
|---|---|---|---|---|---|---|---|
| 首轮：3 篇语料（各 1 chunk）+ noop | 95.0% (19/20) | 93.8% (15/16) | 100% | - | - | 5.22 s | 9.43 s |
| 扩语料 11 篇 / 57 chunk + noop rerank | 100% (20/20) | 100% (16/16) | 100% (16/16) | 50.0% (8/16) | 0.7208 | 4.84 s | 7.02 s |
| 同上 + 本地 rerank（`rerank-local`） | 100% (20/20) | 100% (16/16) | 100% (16/16) | **75.0% (12/16)** | **0.8646** | 7.41 s | 12.99 s |

对应报告：`eval\reports\eval-noop-rerank-20261228-163822.md`、`eval\reports\eval-local-rerank-20261228-164151.md`

结论：
- 扩语料 + 调小分块后，Top1/MRR 有了区分度；本地 Rerank 把 Top1 文档准确率从 50% 提到 75%、MRR 从 0.72 提到 0.86，拒答样例中有 2 条被证据闸门（精排最高分 < 0.2）直接拦下，不再把无关片段送进上下文
- 代价是平均延迟 +2.6 s（CPU 推理）；候选池 40 条时单次约 2~3 s，如只追求低延迟可调小 `rag.search.fusion.rerank-candidate-limit`
- m03 之前漏答「单次最多上传 10 个文件」：通过 `AGENT_MAIN` 补丁（多子问必须逐项作答）修复，复测已通过
- 评测脚本同步补充了拒答判定词（「未检索到」等）与 Top1 / MRR 指标

### 53 题全覆盖评测（2026-12-28 17:41）

当前配置：11 篇 / 57 chunk / 180-30 分块 / `rerank-local` / `fast` 档 `glm-4-flash`，`AGENT_MAIN` 补丁已升级为「多子问逐项作答 + 比较/差值类计算给出最终结果 + 有依据不得称资料不足」。

| 指标 | 数值 |
|---|---|
| 总正确率 | 94.3%（50/53） |
| 答案准确率（非拒答） | 93.6%（44/47） |
| 检索命中率 | 100%（47/47） |
| Top1 文档准确率 | 95.7%（45/47） |
| Doc-level MRR | 0.9734 |
| 引用率 | 100% |
| 拒答正确率 | 100%（6/6） |
| 平均耗时 / P95 / 首字 | 8.45 s / 12.98 s / 6.85 s |

报告：`eval\reports\eval-local-rerank-53-20261228-174116.md`（另有首次 53 题运行 `eval-local-rerank-53-20261228-171108.md`，52/53）。

三条失败项与根因（均为上游查询改写环节，不是检索/知识库问题）：
- `m01`（标准版与企业版差价）：检索命中且引用了正确文档，但模型有时只罗列 1999/8999 不给出「相差 7000 元」，属 `glm-4-flash-250414` 回答完整性的偶发波动（单独重测 2 次通过 1 次）
- `k03`（某理工高校图书馆累计回答次数）：`glm-4-flash` 改写时丢掉「某理工高校图书馆」这一实体，检索不到对应 chunk，模型如实拒答；该题在 `fast` 档换用 `glm-4.5-flash` 时通过
- `v01`（v1.1 发布日期 + 新增检索能力）：改写返回 `rewrite=发布日期`、`sub_questions=["新增了哪些检索能力"]`，拆分数为 1 导致提问只用 rewrite，回答只给了日期
- 对照实验：把 `fast` 档切到 `glm-4.5-flash` 后，上述 6 个问题（含多轮）重测 6/6 通过，但平均耗时涨到 20 s+（单条 15~41 s），不适合演示，已改回 `glm-4-flash`

已知限制与待确认的上游改动（涉及 `ragent/` 跟踪文件，需用户确认后才能改）：
- `MultiQuestionRewriteService` 改写 JSON 解析失败时直接回退到「当前归一化问题」，多轮场景会丢失上下文；且对「拆分后 sub_questions 与 rewrite 不一致」没有校验与重试
- 建议补丁：解析失败重试 1 次；校验拆分一致性（单条子问且不等于 rewrite 时回退原问题）；多轮解析失败时把上一轮用户问题并入回退查询；单轮问题可直接跳过改写或回退原问题

## 相对上游的改动（均为新增未跟踪文件，不改上游已有代码）

| 文件 | 作用 |
|---|---|
| `ragent\infra-ai\...\infra\chat\ZhipuChatClient.java` | 智谱对话客户端（处理 `thinking:{type:disabled}` 参数） |
| `ragent\infra-ai\...\infra\rerank\LocalRerankClient.java` | 本地重排客户端（provider=ollama，`POST /v1/rerank`） |
| `ragent-local\sql\01_schema.sql` | 本地初始化脚本，向量列改为 `vector(1024)` |
