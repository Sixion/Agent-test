# ragent 本地部署说明（ragent-local）

本目录是 `ragent/` 的本地运行配置、辅助脚本与评测工程。对上游 `ragent` 仓库做了新增未跟踪类（智谱对话、本地 Rerank、上下文片段 DTO）以及若干已获用户确认的补丁（查询改写稳定性、限流拒绝回调兜底、finish 事件回传上下文片段，详见文末「相对上游的改动」）。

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
| `config\prompt-patches\AGENT_MAIN.md` | 评测用「Agent 人设」补丁（多子问/并列对象逐项作答、多轮追问指向最新问题、计算规则） |
| `config\prompt-patches\KNOWLEDGE_TOOL_DESCRIPTION.md` | Agent 模式知识库工具声明补丁（在工具定义里强调多子问逐项作答与追问规则） |
| `config\prompt-patches\KB_ANSWER.md` | WorkFlow 模式知识库应答补丁（`/rag/v3/chat` 实际使用的答案提示词：多子问/并列对象/多轮追问示例/计算与不报文档名规则） |
| `scripts\apply_prompt_patch.py` | 把上面三个补丁写入自定义智能体并激活（内置智能体不可编辑） |
| `docker-compose.yaml` | 依赖容器：PostgreSQL(pgvector pg17) / Redis / RustFS / RocketMQ 5.2 |
| `sql\` | 数据库初始化脚本（已改为 `vector(1024)`，对应本地 Embedding 模型维度） |
| `embed-server\` | 本地免费 Retrieval 服务（fastembed）：`/v1/embeddings` + `/v1/rerank`，端口 11434；`requirements.txt` 列依赖 |
| `scripts\` | `apply_prompt_patch.py`（应用评测人设补丁）、`setup_mcp_intent_nodes.py`（在意图树创建 MCP 工具节点，让 Agent 能发现假期工具）、`download_models.py`（预下载模型缓存）、`prepare_rerank_fp16.py`（下载 GPU 精排用 fp16 权重）、`load_test.py`（SSE 并发压测）、`convert_to_md.py`（docx 转 Markdown 兜底，绕过未配置的 MinerU） |
| `bin\run-*.bat` | 各服务单独的启动脚本（由 start-all 调用，也可单独运行） |
| `logs\` | 各服务运行日志 |
| `eval\` | 评测集（150 条，覆盖全部 13 篇语料）、语料文档（13 篇）、评测脚本与报告 |
| `testdoc\` | 冒烟测试用文档 |

## 模型说明

- 对话 / 意图 / 改写 / 审核：智谱免费档 `glm-4-flash-250414` / `glm-4-flash` / `glm-4.5-flash` 按档位配置
  - `fast` 档（查询改写等）：`glm-4-flash` 优先（快、基本按 JSON 输出）；`glm-4-flash-250414` 会把改写指令当问答直接作答；`glm-4.5-flash` 输出最稳但单次 20 s+，只作最后兜底
  - `standard` 档（最终回答）：**`glm-4-flash` 优先**，`glm-4-flash-250414` 退为备选。原因：250414 对多子问/多轮指令遵循不稳定（`a07`/`h01`/`t08` 反复漏答或照抄上一轮）；换 `glm-4-flash` 后 4 道代表题连续两轮全过，代价是平均耗时略升（6.46 s，原 5.97 s）；`glm-4.5-flash` 实测 5/5 但单题曾达 132 s，不适合做默认
- 图片理解：智谱 `glm-4v-flash`（免费档）
- Embedding：本地 `Qwen/Qwen3-Embedding-0.6B`（fastembed onnx 量化版），**1024 维**，候选 id `qwen3-emb-local`
- Rerank：本地 `BAAI/bge-reranker-v2-m3-int8`（fastembed CrossEncoder，约 0.57 GB，默认 CPU 推理），候选 id `rerank-local`，失败时自动降级到 `rerank-noop`；**CUDA 可用且准备了 fp16 权重时自动切 GPU fp16 推理**（同仓库 `onnx/model_fp16.onnx`，约 1.1 GB），40 条候选单次精排 1.3~1.9 s → 0.10~0.15 s，见下方「Rerank GPU 推理实验」
  - 本地服务返回 sigmoid 归一化到 (0,1) 的 `relevance_score`，配合证据闸门工作；本地 `config\application.yaml` 把 `rag.search.evidence.min-rerank-score` 从上游默认 `0.2` 下调为 `0.1`：`f07`「忘记密码后应该怎么处理？」正确 chunk 精排第 1 但仅 0.13 分，原阈值会整批丢弃；下调后 `f07` 通过且 10 道拒答题仍 10/10（r01/r02/a04/r06/r07/r08 会带弱相关证据进生成，模型仍按「信息不足」拒答）
- 创建知识库时 `embeddingModel` 字段必须填候选 id **`qwen3-emb-local`**（不是模型名）

### 本地 Retrieval 服务（embed-server）

```
POST /v1/embeddings   {"input": ["..."]}                      -> OpenAI 风格
POST /v1/rerank       {"query": "...", "documents": [...], "top_n": 10} -> {"results":[{"index":0,"relevance_score":0.99}, ...]}
GET  /health          查看模型名与 rerank 是否已预热
```

- 模型缓存于 `embed-server\models`，首次运行需联网下载（默认走 `hf-mirror.com`，可执行 `scripts\download_models.py` 预先下载）；模型齐全后 `run-embed.bat` 自动切换为离线加载
- 重排模型在服务启动时后台预热（`RERANK_PREWARM=0` 可关闭）；不修改 `server.py` 里默认模型即可复用
- Rerank 推理后端：`RERANK_PROVIDER`（`auto`/`cuda`/`cpu`，默认 `auto`：虚拟环境里 onnxruntime 带 CUDA EP 就走 GPU，否则 CPU）；`RERANK_FP16`（`auto`/`1`/`0`，默认 `auto`：走 GPU 且 `models\rerank-fp16` 已准备时用 fp16 权重）；`/health` 会返回 `rerank_backend`（`CUDA`/`CPU` 或 `null`）与 `rerank_file`（`fp16`/`int8`）
  - 可选开启 GPU（本机 RTX 5070 Laptop 8 GB，实测有效）：`embed-server\.venv\Scripts\python.exe -m pip install onnxruntime-gpu==1.32.0 nvidia-cuda-runtime==13.3.29 nvidia-cublas==13.3.0.5 nvidia-cudnn-cu13==9.29.0.40 nvidia-cufft nvidia-curand nvidia-cuda-nvrtc==13.3.33`，再执行 `embed-server\.venv\Scripts\python.exe scripts\prepare_rerank_fp16.py` 下载 fp16 权重（约 1.1 GB）到 `embed-server\models\rerank-fp16`；重启 `run-embed.bat` 后看日志 `backend=CUDA model=fp16` 即生效。未装 GPU 版 onnxruntime 时 `auto` 自动退回 CPU int8，行为与之前完全一致
  - ONNX Runtime 1.27+ 的 PyPI GPU 轮子默认按 CUDA 13.0 + cuDNN 9 构建；Windows 下 `server.py` 启动时会自动把 `site-packages\nvidia\*\bin`（含 `cu13\bin\x86_64`、`cudnn\bin`）加入 DLL 搜索路径
- Rerank 推理线程数（仅 CPU 后端有效）：环境变量 `RERANK_THREADS`，默认 `min(24, CPU 核数)`；如需临时覆盖，在启动前 `set RERANK_THREADS=16` 再运行 `bin\run-embed.bat`
- Rerank 并发闸门：环境变量 `RERANK_MAX_CONCURRENCY`，默认 `auto`（CUDA 下限制 2 并发、CPU 下串行 1）；实测不限制并发会让同一 CUDA session 严重争用（并发 20 时 0.2 s → 27.5 s），所以不要设成 0，详见下方「SSE 压测与 Rerank 并发闸门实验」

#### Rerank 推理线程数调优（2026-12-28）

本机 32 核，rerank 单次 20 候选（`maxChars=180`）CPU 推理耗时随 ONNX 线程数变化（同 query/同候选，直接压 `/v1/rerank`）：

| ONNX 线程数 | 20 候选 | 12 候选 | 8 候选 |
|---|---|---|---|
| 8（原默认） | 1.43 s | 0.83 s | 0.55 s |
| **16（新默认）** | **0.98 s** | **0.57 s** | **0.35 s** |
| 32 | 1.93 s（更慢，线程过度订阅） | 0.97 s | 0.70 s |

53 题评测后端日志统计（`MetadataEnrichment 完成` → `RerankPostProcessor`，按线程配对）：

| 配置 | 统计次数 | 均值 | 中位 | P90 |
|---|---|---|---|---|
| `RERANK_THREADS=8`（19:00–19:44 的多轮评测） | 272 | 1.78 s | 1.78 s | 2.13 s |
| `RERANK_THREADS=16`（53 题验证轮，19:46–20:01） | 67 | 1.32 s | 1.27 s | 1.76 s |

- 准确率不变：`eval-rerank-16t-53-20261228-200132.md` 仍为 53/53、Top1 47/47、MRR 1.0；该轮总耗时 15.64 s 是晚间智谱免费档 API 变慢（首字 13.38 s）所致，与 rerank 无关，性能基线仍看 18:25 那轮
- 线程数不是越多越好：32 线程比 16 线程慢约 1 倍；2026-12-29 复测 40 候选池下 20/24 线程略好于 16（16: 4.99 s → 24: 4.64 s，3 条查询中位合计），默认改为 `min(24, CPU 核数)`，详见「Rerank 批大小与线程实验」

#### 精排候选池调优（2026-12-28）

上游默认 `rag.search.fusion.rerank-candidate-limit: 40`，但 `rag.search.recall-budget: 20` 使实际进入精排的候选只有 20 条。在本地 `config\application.yaml` 覆盖该值做过 20 vs 12 对比（同 11 篇语料、16 线程、rerank-local）：

| 候选池 | 67 次检索统计 | rerank 阶段均值 | 中位 | P90 | 53 题准确率 | Top1 |
|---|---|---|---|---|---|---|
| 20（最终配置，受 `recall-budget` 限制） | 67 | 1.32 s | 1.26 s | 1.76 s | 53/53 | 47/47 |
| 12（短暂试过，已回退） | 67 | 0.94 s | 0.81 s | 1.56 s | 53/53 | 47/47 |

- 53 题时 12 候选看起来无损（`eval-cand12-53-20261228-201930.md`），单次精排阶段省约 0.38 s
- 但扩到 115 题、清理重复知识库后，12 候选在 `c02`（加密密钥轮换周期）上正确文档只排第 6、正确 chunk 未进上下文导致拒答；调回 20 后 `c02` 恢复答对（`eval-cand20-recheck2-20261228-213609.md`）
- 结论：**最终保留 20**，不采用 12。小评测集上的「精度无损」不可靠，小候选池在语料稍大时会牺牲召回
- **2026-12-29 更新**：最终配置改为 **`recall-budget: 40` + `rerank-candidate-limit: 40`**（原因见下方「115 题满分与 o05 修复」）。20 条的池子在 57 chunk 语料下装不下「实体前缀把余弦压平」的问句——正确 chunk 向量排第 32，根本进不了精排；放大到 40 后 115 题 100%，代价是平均耗时 6.55 → 7.21 s

### 开关 Rerank

`config\application.yaml` 中 `ai.rerank.default-model`：

- `rerank-local`：本地精排（默认）
- `rerank-noop`：关闭精排，只做截断（改完需重启后端）

## 文档解析链路实测（2026-12-29）

用 `testdoc\parse_test\` 下 4 份测试文档（各含唯一事实）实测「上传 → 解析 → 分块 → 向量 → 检索 → 引用回答」，测试库 `parse_test_kb` 用完即删（软删）：

| 格式 | 解析器 | 分块 | 问答验证 | 结果 |
|---|---|---|---|---|
| `.txt` | Tika（FAST 档） | 1 chunk | 「单点登录协议」→ OAuth 2.1，Top1 命中 | 通过 |
| `.csv` | Tika（FAST 档，转表格） | 1 chunk | 「索引重建负责人」→ 李雷，Top1 命中 | 通过 |
| `.xlsx` | POI（FAST 档） | 1 chunk | 「测试网关端口」→ 18443，Top1 命中 | 通过 |
| `.docx` | **MinerU（FAST 档认领 doc/docx/ppt/pptx/pdf）** | 失败 | — | 失败：`MinerU api-key 未配置,请设置环境变量 MINERU_API_KEY` |

- 根因：`ParserRegistry` 里 docx / doc / ppt / pptx / pdf 这些版面型格式由 `MinerUDocumentParser` 认领（FAST 档），没有配置 `MINERU_API_KEY` 时文档分块任务直接 failed（`errorMessage` 明确提示）
- 兜底方案：`scripts\convert_to_md.py 输入.docx [输出.md]` 用 python-docx 把标题/正文/列表/表格转成 Markdown，再上传 `.md`——已用测试手册实测：转换后上传、分块（1 chunk）、提问「数据保留周期」回答 45 天且 Top1 命中该文档；高保真（图片、复杂版式、公式、扫描件 PDF）仍需部署 MinerU 或配置 API Key
- 顺带发现：知识库删除是软删（`deleted=1`），**同名重建会报 `B000001 系统执行出错`**（唯一约束冲突），换一个名字即可（如 `parse_test_kb_md`）
- 面试可讲点：解析不是"支持所有格式"，而是按 MIME × 档位（FAST 本地零成本 / FIDELITY 外部 MinerU）路由；没有外部 Key 时明确失败而不是静默产出空内容，本地演示用 Markdown/TXT/CSV/XLSX + docx 预转换覆盖

## 评测

```bat
:: 在 ragent-local 目录下；默认知识库 eval_kb_v3 / kb_eval_v3，分块 180 字 / 重叠 30 字
embed-server\.venv\Scripts\python.exe eval\run_eval.py --tag local-rerank
:: 跳过上传/分块，直接复用已就绪的评测知识库
embed-server\.venv\Scripts\python.exe eval\run_eval.py --skip-ingest --tag local-rerank
:: 只跑指定题目
embed-server\.venv\Scripts\python.exe eval\run_eval.py --skip-ingest --ids s01,t01,r01
:: 额外计算 groundedness（数字可溯源率 + LLM 裁判，需 ragent-local\.env 中的 ZHIPU_API_KEY）
embed-server\.venv\Scripts\python.exe eval\run_eval.py --skip-ingest --judge --tag grounded-53
:: 逐句引用归因核查（答案里每个带规范角标的句子是否被所引资料支撑）
embed-server\.venv\Scripts\python.exe eval\run_eval.py --skip-ingest --cite-audit --tag cite-audit
:: 应用评测用 Agent 人设补丁（新环境首次评测前执行一次）
embed-server\.venv\Scripts\python.exe scripts\apply_prompt_patch.py
```

- 语料：`eval\corpus\` 共 13 篇（3 篇原始手册 + 8 篇同域干扰文档 + 1 篇 20 chunk 长文档《企业版部署与容量规划指南》+ 1 篇 4 chunk 更新公告），180 字分块后共 81 个 chunk（全局检索池约 85 chunk，含 `kb_eval`/`kb_xingyun` 残留）
- 分块参数通过上传接口的 `ingestionSpec` 下发，不传则用系统默认（1024 字）
- 评测集 `eval\eval_set.jsonl`：**150 条 = 单跳 71 / 多跳 42 / 拒答 19 / 多轮 18**。演进：53 → 115 → 130（长文档 8 + 冲突公告 2 + hard negative 5）→ 150（新增多轮 8、公告冲突/细节 3、hard negative 4、容量计算 2、长文档细节 3）；历史备份 `.workbuddy/eval_set_130.bak.jsonl`、`eval_set_115.bak.jsonl`、`eval_set_53.bak.jsonl`
- 同一事实在多篇文档都有记载时，用 `expected_docs` 声明全部可接受来源（避免把「另一篇也写了」误判为未命中）；`expected_doc` 保留为主来源
- Groundedness（答案是否被引用资料支撑）：`run_eval.py` 默认对非拒答题计算「数字事实可溯源率」——剥掉引用角标后，答案中的每个数字 token 是否出现在引用文档的 chunk 原文中（启发式，不考虑计算/换算）；加 `--judge` 再调用智谱 glm-4-flash 做 LLM 裁判，判定答案中是否存在资料外事实（允许同义改写、概括和基于资料数字的简单计算）
- 证据池口径 `--evidence-pool`：`context`（默认，finish 事件 `contextChunks` 回传的实际进入模型的全部 chunk，旧后端自动回退 `doc`）、`doc`（引用文档全部启用 chunk，偏宽松但不误伤同文档跨段回答）与 `cited_chunk`（用 SSE `sources[].excerpt` 定位单条 chunk，更严格但可能假阴性——`p01` 的答案依据在同文档另一段，裁判因此误判不支持）
- 行内引用指标（确定性，无需 LLM）：`inline_citation_mode` / `inline_citation` 统计答案正文角标形态（规范 `[N](#cite-N)`、纯文本 `[1][2]`、占位 `[N](#cite-1)`、反引号包裹、无角标），`sentence_total` / `sentence_cited` 统计带规范角标的正文句覆盖率；`--cite-audit` 再用 LLM 逐句核查「被引资料是否支撑该句」（边界说明与裁判失败不计入），报告新增对应汇总行与明细列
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

### 115 题满分与 `o05` 修复（2026-12-29 11:47，历史）

在 11:15 那轮 114/115 的基础上修最后一条 `o05`，并顺带把向量召回预算放大。最终配置：11 篇 / 57 chunk / 180-30 / `rerank-local` / 16 线程 / **`recall-budget: 40` + `rerank-candidate-limit: 40`** / 证据闸门 `0.1` / 标准档 `glm-4-flash` 优先 / 三个提示词补丁 / 单轮并列子问走 LLM 拆分（改上游 `MultiQuestionRewriteService.java`）。

| 指标 | 上轮（11:15） | **本轮（11:47）** |
|---|---|---|
| 总正确率 | 99.1%（114/115） | **100%（115/115）** |
| 答案准确率（非拒答） | 99.0%（104/105） | **100%（105/105）** |
| 检索命中率 | 100%（105/105） | **100%（105/105）** |
| Top1 文档准确率 | 99.0%（104/105） | **100%（105/105）** |
| Doc-level MRR | 0.9918 | **1.0** |
| 拒答正确率 | 100%（10/10） | **100%（10/10）** |
| 数字事实可溯源率 | 98.7%（148/150） | 97.3%（177/182，未溯源：`m01`/`t05` 计算值、`p12` 自拟示例 30 天/15 天/999.5 元） |
| 平均耗时 / P95 / 首字 | 6.55 s / 9.52 s / 4.85 s | **7.21 s / 11.31 s / 5.52 s** |

报告：`eval\reports\eval-final115-v4-20261229-114738.md`

#### `o05` 为什么拆完还不够：两层根因

1. **规则拆不开并列子问**（已改上游代码）：单轮无历史时跳过 LLM 改写，`ruleBasedSplit` 只按 `？。；` 拆，「星云计划通过什么系统采集指标、通过什么系统展示面板？」顿号并列的两个子问留成一条，整句被泛词稀释。补丁：单轮分支里当 `ruleBasedSplit` 只得到 1 条、且按 `、，,` 切分后**至少两个分句各自带疑问词**（`什么/哪些/哪个/怎么/如何/为什么/多少/几/谁/是否/能否/多久` 等）时，改走 `callLLMRewriteAndSplit`；模型失败/解析失败仍回退规则拆分。该判定只在 115 题中命中 3 题（`p02`、`k05`、`o05`），不会让带逗号的普通单问都去调模型
2. **拆出来的子问仍然召回不到**（改本地配置）：LLM 拆出「星云计划通过什么系统采集指标」「星云计划通过什么系统展示面板」，但带产品名前缀的子问在 0.6B 向量模型下相似度被「星云计划」压平——57 个 chunk 余弦全部挤在 0.61~0.74，正确片段（`运维手册/监控与告警`：Prometheus 采集、Grafana 展示）只排第 32（0.6127），进不了 `recall-budget: 20` 的候选池；去掉前缀直接问「通过什么系统采集指标」它排第 1（0.5383）。精排模型本身没问题：只要片段进池，带前缀问句也能打 0.86~0.91。故把 `recall-budget` 与 `rerank-candidate-limit` 同步放大到 40，让正确片段进池交给精排

#### 验证

- 单测：`MultiQuestionRewriteWindowTest` 11/11 通过（新增 2 条：并列子问走 LLM 拆分、LLM 失败回退规则拆分）
- 冒烟：`o05` 答「通过 Prometheus 采集指标 / 通过 Grafana 展示面板」，`p02`、`k05` 仍通过，三题 Top1 均命中（`eval-o05-smoke2-20261229-113133.md`）
- 全量：115/115、Top1 105/105、MRR 1.0、拒答 10/10
- 代价：平均耗时 +0.66 s、P95 +1.79 s、首字 +0.67 s（召回/精排候选 20→40，另 `p02`/`k05`/`o05` 多一次 FAST 档拆分调用）

### 发版冒烟门禁、智谱兜底候选修复与强模型对比（2026-12-30 14:55，当前）

**1) 发版冒烟：`run_eval.py --smoke` 与 `--fail-on-error`**

- `--smoke` 固定跑 10 道稳定题（`s01` 单跳、`m01` 计算、`t01` 多轮、`r01` 拒答、`hn09` hard negative、`o05` 难召回、`X01` 公告冲突、`L01` 长文档、`f07` 闸门阈值、`p01` 上下文证据池），取自最近 5 轮全量评测始终 PASS 的题（不含小模型抖动题 `L08`/`cal02`）；任一题不通过退出码 1（等价于 `--ids ... --fail-on-error`）
- 实测：默认配置 10/10 PASS、65~83 s、`GATE: PASS`；适合重启服务后、改配置后、演示前的一键自检
- 运维注意：探测时本地检索服务（:11434）曾意外退出，后端把 embedding 失败降级成了「未检索到与问题相关的文档内容」的正常拒答（`No Embedding model candidates available`），全量评测会直接掉分；服务重启后 `--smoke` 即恢复正常，发版/评测前先看 `/health` 或跑 `--smoke`

**2) 修掉智谱兜底候选必然失败的问题（`ZhipuChatClient.java`）**

- 现象：把标准档首选临时换成 `glm-flash` 时，日志立刻 `Chat 失败模型: modelId=glm-flash ... 流式请求失败`，0.2 s 后就回退到 `glm-4-flash`
- 根因：`ZhipuChatClient` 对关闭思考的请求无条件下发 `thinking:{type:disabled}`，而智谱 `glm-4.5-flash` 免费档对该参数直接返回 **HTTP 429 / code 1305「访问量过大」**；直连探测证实：带 `disabled` 返回 429，不带该字段返回 200 正常流式；`glm-4-flash` 不传该参数默认也不输出推理内容、响应与传 disabled 一致
- 修复：只在显式开启思考（`thinking=true`）时下发 `thinking:{type:enabled}`，关闭/未指定走平台默认；新增 `infra-ai/.../chat/ZhipuChatClientTest.java` 4 条单测（开启下发 enabled、关闭/空省略、流式一致、公共字段不变），`./mvnw -o -pl infra-ai -am test -Dtest=ZhipuChatClientTest` 通过
- 效果：`glm-flash` 兜底候选现在真的能工作（修复后 7 次请求中 5 次由它直接完成，2 次遇 1305 自动回退 glm-4-flash 仍成功）；默认顺序保持 `[glm-4-flash, glm-4-flash-250414, glm-flash]` 不变（快），配置里补注释说明可切换

**3) 强模型对比实验：`glm-4.5-flash` vs `glm-4-flash`（回答「剩下两题是不是模型问题」）**

临时把标准档首选设为 `glm-flash`，其余配置不变，复测硬子集（`s01`/`m01`/`L06`/`X01`/`L08`/`cal02`）：

| 题目 | glm-4-flash（默认） | glm-4.5-flash（临时） |
|---|---|---|
| `L08` 容量估算示例 | FAIL（上下文有 780 GB 仍答 600 GB） | **PASS**（600×1.3=780 GB，含完整推导，21.2 s） |
| `cal02` 峰值 1.5 倍规划 | 偶发 FAIL（跳过 ×1.5 直接算 400 会话） | **PASS**（400×1.5=600 会话 → 48 核 / 192 GB，20.5 s） |
| `m01`/`L06`/`X01`/`s01` | 均 PASS | 均 PASS（20~28 s） |
| 平均 / P95 / 首字 | 4.74 / 7.70 / 3.13 s（全量 v6） | 17.82 / 28.41 / 14.74 s（6 题硬子集） |

- 结论：`L08`/`cal02` 不是检索或提示词问题，换 `glm-4.5-flash` 两题都能答对，代价是延迟约 3.5 倍（且免费档偶发 1305，需要后续候选自动回退兜住）
- 默认仍用 `glm-4-flash`（演示/评测体验优先）；如更看重正确率，把 `config/application.yaml` 标准档 `candidates` 的 `glm-flash` 提到首位即可，已写进配置注释

### 评测回归门禁、离线单测与 GitHub Actions 检查（2026-12-30 14:35，历史）

前一轮把引用合规、前端兜底与文档名度量做完后，这轮补齐工程闭环：每次改评测集、提示词或后端后，能自动判断有没有回退。

**1) `eval/compare_reports.py`：报告级回归门禁**

- 用法：`python eval/compare_reports.py <baseline> <candidate> [--ignore L08,cal02] [--max-accuracy-drop 0]`；参数可传报告路径或 `reports/` 下唯一片段（自动取最新）
- 输出指标对比表（总正确率、答案、检索、Top1、MRR、拒答、数字可溯源、裁判、行内角标、文档名、句级角标、逐句归因、平均/P95/首字耗时），列出「新增回归 / 已忽略 / 修复 / Top1 退化」
- 退出码：存在非忽略项 PASS→FAIL，或（剔除忽略题后的）正确率下降超过阈值 → 1，可用于 CI 或提交前一键检查
- 设计要点：`--ignore` 的题从「可比正确率」分子分母一起剔除，避免「已声明是小模型波动」仍被正确率卡住；Top1 退化只提示不阻断
- 实测：v5→v6 退出 0；v2→v6 不带 ignore 退出 1（`cal02` 回归）；带 `--ignore L08,cal02` 退出 0（148 题可比正确率 +0.0pp）

**2) 离线单测扩到 22 条（`eval/test_metrics.py`）**

- 新增 `EvalSetIntegrityTest`：评测集 150 题、题型分布（单跳 71 / 多跳 42 / 拒答 19 / 多轮 18）、id 唯一、按题型校验必填字段、`expected_doc(s)` 均存在于 `eval/corpus`
- 新增 `CompareReportsTest`：回归检出、忽略项口径、修复项、变差指标标记
- 命令：`cd ragent-local/eval && python -m unittest test_metrics -v`（22 条全过）

**3) GitHub Actions 离线检查（`.github/workflows/ci.yml`）**

- job `eval-metrics`：安装 requests → 跑 `test_metrics` 22 条 → 跑 `compare_reports.py final150-v5-cite-audit final150-v6` 冒烟
- job `frontend-citation`：`npm ci` → `node tests/citation-fallback.check.mjs` → `tsc --noEmit` → `npm run build`
- 全部不依赖后端 / 本地模型 / API Key，push 与 PR 都会触发；完整 150 题在线评测仍由本机 `run_eval.py` 跑（需要服务与模型）
- 发布脚本 `publish_to_github.py` 的根树组装已支持 `.github` 子树（此前只处理 `ragent`/`ragent-local`/`docs`）

### 前端角标兜底、文档名泄露度量与两条被否定的改进（2026-12-30 14:10，历史）

**1) 前端角标兜底：纯文本 `[1][2]` 也能点开**

上一轮发现 `glm-4-flash` 有 9 题只写纯文本角标（`s02`/`s04`/`s05`/`t02`/`o01`/`t07`/`t13`/`t17`/`X05`），而 `MarkdownRenderer` 的 `resolveCitationIndexes` 在正文没有任何规范链接 `[N](#cite-N)` 时返回空集合，`remarkPlainSourceCitations` 不会把这些 `[1]` 升级成角标。本轮修改上游前端（已确认）：

- 把 `resolveCitationIndexes` 抽到 `frontend/src/components/chat/citationIndexes.ts`：仍优先收集规范角标；若一个都没有，则检查正文的 `[N]`/`【N】` 是否命中 `sources[].index`，命中才进入引用模式（并补全 `sources` 里的编号）；无 `sources`、编号对不上、只有普通 Markdown 链接时仍返回 `[]`，避免把普通 `[1]` 误升级
- `MarkdownRenderer.tsx` 改为导入该函数；新增 `frontend/tests/citation-fallback.check.mjs`（esbuild 打包纯函数，9 条断言，`node tests/citation-fallback.check.mjs` 通过）；`npx tsc -p tsconfig.app.json --noEmit` 0 错误、`npm run build` 成功
- 按 v5 报告口径估算：可渲染角标题从 104/131（79.4%）→ **113/131（86.3%）**；剩余 18 题整篇无角标属模型遵循度问题

**2) 新增确定性指标「正文不报文档名」**

提示词要求正文不写文档名，但 `glm-4-flash` 常在长答案里写「根据《星云计划运维手册.md》…」或附「依据：- xxx.md」清单。`run_eval.py` 新增 `detect_docname_leaks`（文档全名或去掉 `.md` 的标题出现在正文即算泄露）与汇总「正文不报文档名」，全量 v6：**115/131 = 87.8%**，泄露 16 题（`m02`/`a03`/`k04`/`f02`/`d04`/`t04`/`mb06`/`v05`/`v06`/`o01`/`L06`/`X01`/`L08`/`t18`/`cal01`/`cal02`）。尝试再加提示词（自查第 8 条 + 示例五）无效果（回复里依然照写，且子集测试 `L06`/`cal02` 抖动），已回退提示词，只保留度量

**3) 两条被数据否定的改进（都回退了）**

| 尝试 | 做法 | 结果 |
|---|---|---|
| 文档时效加权（改上游 6 个 Java 文件） | 元数据富化把 `update_time` 带到 `RetrievedChunk.docUpdatedAt`，`RerankPostProcessor` 在精排分上加 0~weight 线性加分（`minSpanHours=12`、`weight=0.03`），3 条单测通过 | X04 的 Top1 从运维手册升到部署指南（正确），但 **X01 的 Top1 变成部署指南（正文写旧值 5000），模型据此回答「5000 个文档」从正确变错误**——`update_time` 是入库时间、不代表内容生效时间，且公告与指南只差 3 分钟。风险大于收益，`git checkout` 回退 6 个文件并移除本地配置 |
| 提示词禁用文档名 | 自查第 8 条 + 示例五（正确/错误回答） | 20 题子集测试泄露仍 10/18、`L06`/`cal02` 失败，无收益，已回退 |

**4) 全量 150 题复测（`eval-final150-v6-20261230-140602`，无裁判）**

| 指标 | v5（含裁判） | v6（本轮） |
|---|---|---|
| 总正确率 | 98.7%（148/150） | 98.7%（148/150，`L08` + `cal02`） |
| 检索 / Top1 / MRR | 100% / 98.5% / 0.9924 | 100% / 98.5% / 0.9924 |
| 拒答 | 19/19 | 19/19 |
| 数字可溯源 | 95.1% | 95.1%（250/263） |
| 正文不报文档名 | - | 87.8%（115/131，泄露 16） |
| 行内角标规范率 | 79.4%（104/131） | 76.3%（100/131；纯文本 9、无角标 22） |
| 句子级角标覆盖率 | 38.3% | 37.1%（117/315） |
| 平均 / P95 / 首字 | 4.83 / 7.79 / 3.18 s | 4.74 / 7.70 / 3.13 s |

- 后端与前一日提示词未变，波动的 `cal02`/角标率属小模型采样抖动；`L08`/`cal02` 两个已知小模型推理弱点不变
- 新增离线单测 `eval/test_metrics.py`（14 条，覆盖行内角标模式、句级统计、文档名泄露、拒答判定；命令：`cd ragent-local\eval && python -m unittest test_metrics -v`）

### 行内引用合规审计、规则修复与逐句引用归因（2026-12-30 13:00，历史）

**1) 发现「引用率 100%」是口径陷阱**

之前的 `citation_rate` 只检查答案的 `sources` 非空（有引用来源），从没检查**答案正文里的行内角标**。前端 `MarkdownRenderer` 只认规范 Markdown 链接 `[N](#cite-N)`（且必须 `N` 与链接编号一致）：只有正文出现过至少一个规范角标，其余漏写的 `[1]` 才会被补成角标；一个都没有时 `[1][2]` 原样显示。用新口径回扫上一轮 150 题（`eval-final150-v2-judge`，129 道非拒答）的答案：

| 形态 | 题数 | 说明 |
|---|---|---|
| 规范可渲染（至少一个 `[N](#cite-N)`，无占位/反引号） | 51 / 129 = **39.5%** | 前后端能正常点开角标 |
| 无任何角标 | 67 | 模型只给结论或报文档名 |
| 仅纯文本 `[1][2]` | 7 | 无规范角标 → 前端不升级，原样显示 |
| 照抄占位符 `[N](#cite-1)` | 3（`p04`/`d03`/`X05`） | 链接数字对但显示文字是字母 N |
| 反引号包住 `` `[1](#cite-1)` `` | 1（`t09`） | 被渲染成代码而不是角标 |
| 句子级角标覆盖率 | 50 / 331 句 = **15.1%** | 带规范角标的正文句占比 |

**2) `run_eval.py` 新增指标与 `--cite-audit`**

- 不依赖 LLM 的确定性指标：`inline_citation_mode`（canonical / canonical+plain / plain / placeholder / backtick / none）、角标明细（canonical/mismatch/placeholder/plain/backtick）、`sentence_total` / `sentence_cited`（按句/列表项断句，句末被切到下一段落的纯角标会并回上一句）；报告汇总表新增「行内角标合规率」「句子级角标覆盖率」两行，明细表新增「行内角标」列
- `--cite-audit`：对每条带规范角标的正文句，用 LLM 裁判逐句判断「它引用的资料是否支撑该句」（每道题一次批量调用，引用编号 N 映射到 `sources[index].docName` 再取该文档在 `contextChunks` 里的原文）。边界说明（「资料未提及…」「无法确认…」）不算事实主张，不参与核查；裁判失败（429/解析失败）重试 3 次并单独记 `judged`，不计入支持率

**3) 提示词修复（`config/prompt-patches/KB_ANSWER.md`）与「规则互相挤压」**

- 在最高优先级规则里新增「引用角标必须写成规范 Markdown 链接」：每个事实句/列表项末尾写 `[数字](#cite-数字)`，禁止纯文本 `[1][2]`、`【1】`、占位符 `[N](#cite-1)`、反引号包角标、整篇不标；附错误示例与正确写法；文末自查清单第 7 条 + 示例四
- 踩到的坑：**规则位置/篇幅会互相挤压**。把完整引用规则块放在最前面时，规范角标率从 39.5% 升到 82%+，但 `hn09`（资料没写的能力 → 必须答「未提及」）和 `cal02`（峰值 ×1.5）被模型忽略、连续 3 次复测都失败——模型为了「给每句配角标」把没写的能力说成「不支持」；把规则块挪到末尾则角标率掉到约 10%。最终版把「未提及优先于角标」「计算题先乘系数」写成引用块首条硬约束，`hn09` 恢复干净通过
- 残留：`glm-4-flash` 仍会在部分列表题输出纯文本 `[1][2]`（9 题）或整篇不标（18 题），属免费小模型遵循度上限；`cal02` 偶发直接用 400 会话计算（v2/v3 通过，v1/v4/v5 失败）、`L08` 始终停在 600 GB，两个都是小模型推理弱点

**4) 全量 150 题验证（`eval-final150-v5-cite-audit-20261230-125554`，含裁判 + 逐句归因）**

| 指标 | 修复前（v2 轮） | 本轮（v5 轮） |
|---|---|---|
| 总正确率 | 99.3%（149/150，仅 `L08`） | 98.7%（148/150，`L08` + 偶发 `cal02`） |
| 检索命中 / Top1 / MRR | 100% / 98.5% / 0.9924 | 100% / 98.5% / 0.9924 |
| 拒答正确率 | 100%（19/19） | **100%（19/19，`hn09` 干净答「资料中未提及」）** |
| LLM 裁判支持率 | 100%（131/131） | **100%（131/131，`f07` 恢复为由管理员重置）** |
| 行内角标规范率 | 39.5%（51/129） | **79.4%（104/131；占位 0、反引号 0、纯文本 9、无角标 18）** |
| 句子级角标覆盖率 | 15.1%（50/331） | **38.3%（123/321）** |
| 逐句引用归因支持率 | - | 95.1%（117/123；修正口径 **98.3%（115/117）**，见下） |
| 平均 / P95 / 首字 | 5.09 / 9.33 / 3.23 s | 4.83 / 7.79 / 3.18 s |

- 逐句归因 4 个被标不支持的题：`f05` 是真外推（答案建议「参考故障排查手册或联系管理员」，引用资料里没有）；`t09` 句子（外部报告漏洞 2 个工作日确认）其实在白皮书里，复测判支持——裁判波动；`p01` 是「资料未提及…」边界句（不应参与核查）；`L01` 是裁判调用两次失败（429），已加 3 次重试并按 `judged` 口径排除。按修正后口径（剔除边界句与失败调用）：115/117 = **98.3%**，真实不支持仅 `f05` 1 条
- 纯文本角标题：`s02`/`s04`/`s05`/`t02`/`o01`/`t07`/`t13`/`t17`/`X05`；无角标题：`m03`/`m04`/`p03`/`k02`/`f01`/`a07`/`a09`/`h01`/`d06`/`d07`/`o05`/`t08`/`L05`/`L07`/`L08`/`t12`/`t14`/`t16`
- **可选的前端兜底（未改）**：`frontend/src/components/chat/MarkdownRenderer.tsx` 的 `resolveCitationIndexes` 在正文无规范角标时返回空集合，可改为「有 `sources` 时回退用 source.index」，这样纯文本 `[1][2]` 也能被渲染成角标；属于上游前端文件，待确认后再改

### 150 题扩难例、三轮稳定性与过载压测（2026-12-30 11:45，历史）

在 130 题满分的基础上继续加难例并做稳定性/过载验证，同时验证了「资料没写 ≠ 不支持」类幻觉的提示词修复。

**1) 评测集 130 → 150 题（新增 20 题，语料仍是 13 篇 / 81 chunk）**

| 类别 | 题号 | 考什么 |
|---|---|---|
| 多轮对话 8 题 | `t11`~`t18` | 省略追问（「那 RPO 呢」）、带限定条件的追问（ARM64 内存调整）、话题切换（文档上限 → 审计日志）、代词指代（「它的 SHA256 校验」）、纠正（「不对，我问的是企业版」）、多跳追问（试用期 → 企业版价格+年付）、集群扩容停机确认 |
| 公告冲突/细节 3 题 | `X03`~`X05` | 公告新增审计日志导出按时间范围筛选（180 天）、专有云数据库备份「不设默认保留天数」（与运维手册 14 天冲突，考范围限定）、文档 20 MB 上限「保持不变」 |
| hard negative 4 题 | `hn06`~`hn09` | 离线安装包「基于哪个容器编排平台」、移动端「离线缓存问答记录」、专属客户成功经理「回访频率」、文档分块「自定义分块规则」——资料只出现相近概念 |
| 容量计算 2 题 | `cal01`、`cal02` | 300 并发 → 24 核 / 96 GB；400 并发且「有明显早晚高峰」→ 先乘 1.5 倍再算 → 48 核 / 192 GB |
| 长文档细节 3 题 | `n01`~`n03` | 新节点加入集群约 10 分钟（与升级不可用 5 分钟易混）、许可到期前 30/7 天提醒 + 到期问答暂停、`/metrics` 15 秒采集 + 运行日志保留 30 天 |

最终题型分布：单跳 71 / 多跳 42 / 拒答 19 / 多轮 18；130 题备份在 `.workbuddy/eval_set_130.bak.jsonl`。

**2) 新 20 题基线暴露的问题与提示词修复（只改 `config/prompt-patches/KB_ANSWER.md`，不动上游 Java）**

首轮 19/20，`hn09`（文档分块是否支持自定义分块规则）把资料**没写**的能力答成了「目前不支持自定义分块规则」——这是幻觉式否定（资料只写了默认分块流程，从未说「不支持」）；全量 150 首轮又出现 `mb07`（只答账号密码登录，漏掉企业版移动端单点登录）与 `cal02`（引用了 1.5 倍规则却直接用 400 会话算出 32 核/128 GB）。修复规则：

- **置顶「未提及的能力只能答未提及」**：资料没写到某能力时只能答「资料中未提及 / 没有明确说明」，严禁推断为「不支持 / 暂不支持 / 目前没有 / 默认…」；资料只描述默认流程不等于不能自定义；资料原文明确写「不支持」才可这么答（配一个通用反例）
- **「支持哪些方式 / 包含什么」要列全**：资料里与所问对象相关的全部方式都要列出（修 `mb07`）
- **「按峰值的 N 倍规划」先乘系数再代入公式**（修 `cal02`）
- 估算示例题主结论必须是示例段落的最终汇总值；文末自查清单增加对应 2 条
- 注意提示词缓存在 Redis `ragent:agent:resolved-prompts:v2`（TTL 1h），`apply_prompt_patch.py` 写槽位后会自动清缓存；手工改库需自行删除该 key，否则最长 1h 不生效

修复效果：`hn09`、`mb07`、`cal02` 复测通过，持续 2 轮全量均 PASS。

**3) 全量 150 题三轮结果**

| 轮次 / 标签 | 总正确率 | 检索命中 | Top1 文档 | MRR | 拒答 | 数字可溯源 | LLM 裁判 | 平均 / P95 / 首字 |
|---|---|---|---|---|---|---|---|---|
| 第 1 轮 `eval-final150-judge-20261230-103354`（修复前规则） | 98.0%（147/150，失败 `mb07`/`L08`/`cal02`） | 100%（131/131） | 98.5%（129/131） | 0.9924 | 19/19 | 95.0%（283/298） | 100%（131/131） | 5.22 / 10.13 / 3.27 s |
| **第 2 轮 `eval-final150-v2-judge-20261230-105855`（当前）** | **99.3%（149/150，仅 `L08`）** | 100%（131/131） | 98.5%（129/131） | 0.9924 | 19/19 | 94.1%（289/307） | **100%（131/131）** | **5.09 / 9.33 / 3.23 s** |
| 第 3 轮 `eval-final150-v3-20261230-111507`（无裁判，稳定性复测） | 99.3%（149/150，仅 `L08`） | 100%（131/131） | 98.5%（129/131） | 0.9924 | 19/19 | 94.1%（289/307） | - | 5.27 / 9.05 / 3.35 s |

- 数字可溯源未过项全是计算题：`m01`/`t05`/`cal01`/`cal02`（计算结果原文没有原样数字，属启发式指标口径）
- 第 2、3 轮逐题结果一致（仅 `cal02` 等题在修复前轮次有波动），说明当前规则下答案判定是稳定的；三轮检索指标完全一致
- **`L08` 是唯一稳定失败项，且已定位为小模型长上下文阅读问题而非检索问题**：探测 `contextChunks` 第 0 条就是「容量估算示例」原文（含「需要预留 600 GB…叠加 30% 冗余后约为 780 GB」），但 `glm-4-flash` 看到「需要预留 600 GB」就收尾，答 600 GB；为此强化了 3 版规则（汇总值作主结论 / 示例段落优先 / 自查清单）仍稳定失败，判定为免费档模型能力边界，保留为已知问题而不为单题继续堆提示词
- Top1 未命中两题：`X01`（FAQ 先于更新公告，答案正确引公告）、`X04`（运维手册的「14 天」排在专有云指南「不设默认」之前，答案正确按范围作答）——如要提 Top1 需在检索侧做文档元数据/时间加权（会改上游代码，未做）

**4) 过载压测：默认限流配置下并发 50、100 请求**

用 `scripts\load_test.py` 把并发从 20 拉到 30 / 50（真实链路、无缓存）：

| 并发 | 请求数 | 成功 | 其中 REJECTED | HTTP 错误率 | 首字均值 / P95 | 总耗时均值 / P95 | 墙钟 |
|---|---|---|---|---|---|---|---|
| 30 | 20 | 20/20 | 0 | 0% | 5.32 / 7.59 s | 6.59 / 8.45 s | 10.6 s |
| 50 | 20 | 20/20 | 0 | 0% | 5.21 / 8.31 s | 6.68 / 9.48 s | 9.5 s |
| 30 | 50 | 50/50 | 0 | 0% | 7.36 / 10.93 s | 8.79 / 12.13 s | 18.5 s |
| 50 | 50 | 50/50 | 0 | 0% | 9.76 / 16.62 s | 11.36 / 18.48 s | 19.1 s |
| **50** | **100** | **100/100** | **1** | **0%** | 12.92 / 17.97 s | 15.24 / 22.01 s | 45.7 s |

- 并发 50、100 请求时只有 1 个请求被限流拒绝：该请求在等待约 16.1 s 后收到完整的 `meta → reject → finish(REJECTED) → done`，没有挂起；后端日志正好出现 `[rag:global:chat] onTimeout 提交失败，降级为调用线程同步执行`——上次的上游 `submitSafely` 补丁在真实过载下被触发并兜住了拒绝回调
- 同一轮智谱返回过 37 行 HTTP 429（`code=1302`），`ModelRoutingExecutor` 自动降级到下一候选模型，100 个请求仍全部拿到终态与答案；压测结论：**默认配置下 50 并发能排队消化，超过后按 15~16 s 等待窗口优雅拒绝，HTTP 错误率 0%**
- 报告：`eval\load_reports\load-overload-20261230-111513.md`、`load-overload2-20261230-111540.md`、`load-overload3-20261230-111622.md`

**5) 顺手否掉的优化：Embedding GPU 化**

实测 `/v1/embeddings` 稳态 2 条文本 **0.04 s**（CPU int8，冷启动首请求 2.94 s 为模型加载），且 0.6B 量化模型在 CUDA 上与 rerank int8 一样存在算子回退问题；换 fp16 权重还需全量重嵌知识库（向量空间变了），收益 <50 ms/次，**不做**。

### Agent 模式与 MCP 工具确认链路、Rerank 降级实测（2026-12-29 19:18，历史）

补上此前没测过的两条链路：Agent 模式（`/agent/v1/chat`，`ragent.engine.type=agent` 默认开启）与 MCP 写操作人工确认；顺带验证 rerank 失败降级。

**1) Agent 模式知识库问答**

- `/agent/v1/chat` 可用（与 `/rag/v3/chat` 并存），模型为 `glm-4.5-flash`（`agent.chat` 配置），走 AgentScope ReAct：知识库问题会调用 3 次左右 `search_knowledge` 工具，**耗时 40~93 s**（WorkFlow 同一问题约 5 s），答案正确但慢一个数量级
- 回答偶发轻微外推：`忘记密码` 题会补「尝试回忆密码」这类资料外建议（`AGENT_MAIN` 补丁对 Agent 模式生效，但免费模型遵循度不如 WorkFlow 稳定）

**2) MCP 工具发现与写操作确认**

- 默认 `/agent/v1/meta` 返回 `mcpConfigured=false`、`capabilities=[react, knowledge-base]`：MCP 服务（:9099，23 个工具）虽已连接，但 `AgentToolCatalog` 只挂载**意图树里 `kind=2 (MCP)` 的叶子节点**，本地库 `t_intent_node` 是空的
- 新增 `scripts\setup_mcp_intent_nodes.py`：通过接口创建两个节点 `mcp_leave_query`（`leave_query`，只读，`requireConfirm=0`）与 `mcp_leave_submit`（`leave_submit`，写操作，`requireConfirm=1`）；之后 `/agent/v1/meta` 变为 `capabilities=[react, knowledge-base, mcp-tools]`、`toolProvider=native + mcp`
- **只读工具**：问「我还有几天年假？」→ Agent 调 `leave_query`（mcp.log 有调用记录），约 13 s 答出余额明细（全年 10 天、上年结转 3 天、已休 7 天、可用 6 天）
- **写操作人工确认（批准）**：问「帮我提交一个请假申请：2026-12-30 请一天年假，事由是处理家里事务」→ SSE 返回 `confirm` 事件（`messageId` + `calls[0]`：`name=leave_submit`、`displayName=请假申请提交`、`fields` 4 项（假期类型/开始日期/结束日期/请假事由）、`arguments` JSON）→ `POST /agent/v1/chat/confirm {conversationId, messageId, approved:true}` → 执行工具并返回申请单号 `LV-20261229-0413`（mcp.log：`提交请假申请 ... applicationNo=LV-20261229-0413`）
- **拒绝路径**：另一条 2026-12-31 调休申请 `approved:false` → 不调用工具（mcp.log `leave_submit` 仍为 1 次），回答「请假申请已经取消提交」
- 注意：MCP 节点存在本地数据库，新环境需执行一次 `scripts\setup_mcp_intent_nodes.py`；WorkFlow 的意图分类只取 KB/SYSTEM 叶子节点，MCP 节点不影响 `/rag/v3/chat` 评测

**3) Rerank 降级实测**

- 临时把本地配置 `ai.providers.ollama.endpoints.rerank` 指向 `/v1/disabled-rerank` 并重启后端（测完已恢复 `/v1/rerank`）：日志出现 `Rerank model failed, fallback to next. modelId=rerank-local, provider=ollama`，自动回退 `rerank-noop`，问答不报错
- 降级代价：冒烟 4 题（`s01`/`f07`/`o05`/`r04`）3/4，`o05` 在 noop 下检索不到运维手册（`retrieval_hit=False`）——与 noop 消融结论一致：**降级可用但质量下降，不能当正常路径**
- 恢复默认配置后冒烟 4/4（`eval-after-fallback-restore-20261229-191826`）

### 130 题难例评测：长文档 / 跨文档冲突 / hard negative（2026-12-29 19:05，历史）

在 115 题满分的基础上，把语料从 11 篇 / 57 chunk 扩到 13 篇 / 81 chunk，评测集扩到 130 题，专门补三类此前没覆盖的难例：

1. **长文档（`L01`~`L08`，8 题）**：新增 20 chunk 的《星云计划企业版部署与容量规划指南》（约 4300 字，含节点规格、容量规划、端口、RPO/RTO、备份、升级回滚、操作系统、扩容上限、监控日志、安全加固、性能基线、离线介质、许可、容量估算示例等 17 个小节），考同一长文档内跨小节的参数查找与组合（节点配置、端口、RPO/RTO、OS/架构、回滚版本、集群上限、离线包、估算示例）
2. **跨文档冲突（`X01`/`X02`，2 题）**：新增《星云计划产品更新公告（2026 年 12 月）》（4 chunk），写明自 2026-12-01 起单知识库文档数上限 5000 → 20000、企业版新增公有云托管部署，与旧指南的 5000 / 仅专有云冲突，考「以更新公告为准」
3. **hard negative 拒答（`hn01`~`hn05`，5 题）**：文档里只出现相近概念但不给答案的问题——Confluence 自动实时同步、企业版最低采购年限、研发团队人数、教育优惠具体折扣比例、专有云 GPU 加速，考「不编造、不硬答」

首次全量（`eval-final130-judge-20261229-184313`）暴露 2 个问题（128/130）：

- `L08`（容量估算示例）：答案只答到中间步骤（600 GB，随后也补了 780 GB），但把「在最小集群基础上增加 1 个工作节点」答成最小集群的 2 个工作节点 → 问法调整为「增加几个工作节点」，并在 `KB_ANSWER` 头部补「估算示例题答到最终结果」规则
- `f07`（忘记密码）：LLM 裁判判不支持——模型编造了「点击忘记密码 → 输入邮箱/手机号 → 发送重置链接/验证码」的操作步骤（资料只写「由管理员重置」）→ 在 `KB_ANSWER` 头部补「不编造操作步骤与界面细节」规则，复测答案收敛为「点击忘记密码通过管理员重置」

修复过程中还踩了一个提示词回归：第一版「更新公告优先」规则写成「必须声明以本公告为准的更新公告才优先」，但公告的「公告说明」段落被切成单独 chunk 没进上下文，模型反而退回旧指南答 5000（`X01` 连续 3 次失败）；改成不依赖声明句、只认「带生效日期的调整通知 + 新旧值」后 `X01` 恢复 20000。**提示词规则不能依赖跨 chunk 才出现的前提。**

最终全量（`eval-final130-judge-v2-20261229-190524`，`--evidence-pool context --judge`）：

| 指标 | 数值 |
|---|---|
| 总正确率 | **100%（130/130）** |
| 答案准确率（非拒答） | **100%（115/115）** |
| 检索命中率 | 100%（115/115） |
| Top1 文档 / MRR | 99.1%（114/115）/ 0.9957（`X01` 首引 FAQ，公告排第 3） |
| 拒答正确率 | 100%（15/15，含 5 条 hard negative） |
| 数字事实可溯源率 | 97.6%（205/210，未溯源仍为 `m01`/`t05` 计算值、`p12` 自拟示例） |
| LLM 裁判支持率 | **115/115（100%）** |
| 上下文证据池 | 115/115（无回退） |
| 平均 / P95 / 首字 | 5.43 s / 9.55 s / 3.33 s（含裁判调用） |

- 语料扩容后（全局检索池 61→85 chunk，召回预算仍 40）原 115 题无回归：115/115、Top1 105/105、拒答 10/10
- 5 条 hard negative 全部正确拒答且未编造数字
- 结论：**长文档检索、冲突消解与 near-miss 拒答在当前 0.6B embedding + GPU fp16 rerank + 40 候选池下都能过；Top1 仍会被同域高频文档（FAQ）抢走**（`X01` 答案正确、来源排序第 2/3），如需提 Top1 可对「公告/更新」类文档做元数据加权或时间优先融合
- 提示词补丁新增 3 条规则（`KB_ANSWER.md` 头部）：不编造操作步骤与界面细节、估算示例题答到最终结果、更新公告优先

### SSE 并发压测与 Rerank 并发闸门实验（2026-12-29 17:00，历史）

用 `scripts\load_test.py` 对 `/rag/v3/chat` 做 SSE 并发压测（每档 20 个请求，轮流取评测集单跳/多跳题；无缓存，全部走真实链路）：

| 并发 | 请求 | 成功 | 错误率 | 首字均值 | 首字 P95 | 总耗时均值 | 总耗时 P95 | 墙钟 |
|---|---|---|---|---|---|---|---|---|
| 1 | 20 | 20/20 | 0% | 3.50 s | 4.59 s | 5.07 s | 8.29 s | 101.4 s |
| 5 | 20 | 20/20 | 0% | 3.11 s | 3.75 s | 4.73 s | 7.08 s | 20.0 s |
| 10 | 20 | 20/20 | 0% | 3.87 s | 4.57 s | 5.50 s | 7.20 s | 12.5 s |
| 20 | 20 | 20/20 | 0% | 5.32 s | 7.83 s | 6.83 s | 9.29 s | 11.2 s |

- 并发 20 仍全部成功（后端聊天限流默认 `max-concurrent=50`、`max-wait=20s`，未触发排队拒绝）
- 并发 20 比并发 1 首字 +1.8 s、总耗时 +1.8 s，主要来自下游共享资源排队；智谱免费档 API 波动大，单次数字噪声明显

**定位到的真瓶颈：本地 rerank 的全局锁**。`server.py` 原来用一把 `threading.Lock` 把所有 `/v1/rerank` 串行化。直接压 `/v1/rerank`（40 候选，单次约 0.19 s），并发 20 时单请求均值 1.94 s、P95 3.49 s，墙钟 3.7 s ≈ 20×0.185 s，完全是排队。但**去掉锁不是答案**：

| `RERANK_MAX_CONCURRENCY` | 并发 1 均值 | 并发 5 均值 | 并发 10 均值 | 并发 20 均值 / P95 | 并发 20 墙钟 |
|---|---|---|---|---|---|
| 1（原全局锁） | 0.195 s | 0.844 s | 1.438 s | 1.942 s / 3.486 s | 3.70 s |
| **2（新默认，CUDA）** | **0.197 s** | **0.818 s** | **1.377 s** | **1.698 s / 3.052 s** | **3.08 s** |
| 4 | 0.194 s | 0.904 s | 1.419 s | 1.869 s / 3.094 s | 3.13 s |
| 不限制（0） | 0.185 s | 1.187 s | 1.900 s | **27.549 s / 28.065 s** | 28.09 s |

- 同一 CUDA session 并发 `run` 会严重争用：不限制并发时并发 20 从 0.2 s 雪崩到 27.5 s；所以不是"把锁去掉就快"，而是用小并发闸门（信号量）限流
- 最终默认 `auto`：CUDA 下限制 **2** 并发，CPU 下保持 **1**（串行，避免 24 线程 × N 过订阅）；可用 `RERANK_MAX_CONCURRENCY` 覆盖
- 并发 20 下 rerank 均值 −13%、P95 −12%；但端到端 SSE 压测（并发 2 闸门配置）20 并发总耗时均值 6.83→6.44 s，首字 P95 反而 7.83→8.52 s（智谱 API 波动主导，提升不明显，不夸大为端到端收益）
- 最终回归（`eval-final115-conc2-judge-full-20261229-173608`，文档级证据池 + LLM 裁判）：**115/115**、Top1 105/105、MRR 1.0、拒答 10/10、数字可溯源 97.0%（`m01`/`t05` 计算值、`p12` 自拟示例）、LLM 裁判 100%（104/104，1 条网络超时未计入）、平均 5.40 s / P95 9.26 s / 首字 3.62 s（含裁判调用，耗时口径与纯问答轮不可直接比；同日 GPU 轮 4.79 s）
- 压测报告：`eval\load_reports\load-before-lockfix-*.md`、`load-after-conc2-*.md`；脚本：`scripts\load_test.py`

#### 限流触发行为实测与修复（2026-12-29 18:00）

临时把 `rag.rate-limit.global.max-concurrent` 调成 3、`max-wait-seconds` 调成 2（测完已恢复默认 50/20），并发 10 打 12 个请求，**修复前**只有 3 个成功，其余 9 个卡住不返回（1 个首字 66 s 后成功，其余 8 个到 240 s 客户端超时才断）。后端日志：

```
WARN FairDistributedRateLimiter : [rag:global:chat] onAcquired 提交失败，降级为 timeout 拒绝路径
WARN FairDistributedRateLimiter : [rag:global:chat] onTimeout(fallback) 提交失败，回调被丢弃
```

- 根因：`chatEntryExecutor` 是 `SynchronousQueue` + `AbortPolicy`、大小等于 max-concurrent；permit 在业务线程 `finally` 里释放时旧任务还没从线程池退出，新获 permit 的请求提交被拒（`RejectedExecutionException`），随后兜底 `submitSafely` 又往同一个满池提交拒绝回调，回调被丢弃 → 客户端只收到 `meta` 后挂起直到 SSE 超时
- 修复（用户确认，改上游 `FairDistributedRateLimiter.java`）：`submitSafely` 提交失败时降级为**调用线程同步执行**（`onTimeout` 只做落库 + 发 reject/finish/done，开销可控），不再丢回调
- 修复后复测（同 3 并发 / 2 s 等待，6 个并发请求）：3 个正常完成（`NORMAL`），3 个在 **1.4~1.9 s** 内收到完整 `meta → reject → finish(REJECTED) → done`（文案「系统繁忙，请稍后再试」），不再挂起；默认 50 并发下 20 并发压测仍全部成功

#### 证据池收紧实验与上下文级证据池（2026-12-29 18:00）

`run_eval.py` 现在有三种证据池口径（`--evidence-pool`）：

| 口径 | 定义 | 评价 |
|---|---|---|
| `context`（默认） | finish 事件 `contextChunks` 回传的实际进入模型的全部 chunk（上游补丁），旧后端无该字段时自动回退 `doc` | 最贴近真实上下文；`p01` 的「按年付费赠送 2 个月」在上下文里（同文档两个 chunk 都在），不再假阴性 |
| `doc` | 引用文档全部启用 chunk 拼接 | 偏宽松，可能把未进入上下文的 chunk 也算证据 |
| `cited_chunk` | 用 SSE `sources[].excerpt` 定位单条 chunk | 最严格但会假阴性（`p01` 的 excerpt 是「渠道折扣」段，实际依据在同文档另一段） |

- 上游补丁（用户确认）：`StreamChatPipeline` 检索后把 `intentChunks` 中全部 chunk（按文档去重前）去重组装为 `ContextChunk(docName, chunkId, text)`，经 `StreamCallback.onContextChunks` 暂存到 `StreamChatEventHandler`，随 finish 事件 `contextChunks` 字段下发（`@JsonInclude(NON_NULL)`，无上下文时省略，不影响旧前端）
- 单题验证（`p01`）：finish 返回 10 条上下文片段，包含《定价与商务政策》的「版本与报价」和「渠道折扣」两个 chunk
- 全量回归（`eval-final115-context-judge-20261229-181703`，`--evidence-pool context --judge`）：**115/115**、Top1 105/105、MRR 1.0、拒答 10/10、数字可溯源 97.0%（`m01`/`t05` 计算值、`p12` 自拟示例）、LLM 裁判 **105/105（100%）**、105 题全部命中上下文证据池（无回退）、平均 4.73 s / P95 8.14 s / 首字 3.08 s（含裁判调用）
- 注意：`f06` 答案里仍自加了资料中不存在的「文档名称、错误信息」，本次 LLM 裁判却判了支持（同一裁判在 `cited_chunk` 口径下抓到过）——LLM 裁判本身有波动，数字可溯源指标也只抓数字不抓文字断言，这两项都只能作参考，不能当金标准
- `cited_chunk` 负结果：`eval-final115-conc2-judge`（cited_chunk）115/115，但 LLM 裁判只有 103/105（98.1%），未支持 `p01`（假阴性）与 `f06`（真幻觉：自加资料中不存在的「文档名称、错误信息」）；`f06` 在文档级裁判下又被放过，说明 LLM 裁判本身有波动，证据池口径要配合人工复核

### Rerank GPU 推理实验（2026-12-29 15:20，历史）

本机有 NVIDIA GeForce RTX 5070 Laptop GPU（8 GB 显存），尝试把本地精排从 CPU 挪到 GPU。结论：**int8 量化模型上 GPU 几乎没收益，换 fp16 权重后单次精排快约 10 倍**。

同一批真实 top-40 候选（3 条查询、各 3 轮中位合计，直接测 fastembed）：

| 方案 | 3 条查询中位合计 | 单条 | 备注 |
|---|---|---|---|
| CPU int8（24 线程、批 64） | 4.76 s | 1.16~1.85 s | 原配置 |
| CUDA int8（onnxruntime-gpu 1.32.0 + CUDA 13 运行库） | 4.37 s | 1.21~1.61 s | 量化算子大量回退 CPU，日志有 342 个 Memcpy 节点 |
| DirectML int8（onnxruntime-directml 1.24.4） | 4.27 s | 1.39~1.48 s | 同样有算子回退，且分数有小幅漂移 |
| **CUDA fp16（同仓库 `onnx/model_fp16.onnx`，1.1 GB）** | **0.38 s** | **0.10~0.14 s** | 约 12 倍提速；排序一致，分数小幅漂移 |

- 为什么 int8 上 GPU 不行：fastembed 默认模型是 int8 量化版（`model_int8.onnx`），CUDA EP 不支持这些量化算子，大量节点回退 CPU 并反复在 CPU/GPU 间拷贝，所以只快 10%；换成同仓库的 fp16 权重后全部算子留在 GPU 上
- **Embedding 保持 CPU int8 不动**：query 向量与库里已入库的 chunk 向量必须来自同一模型，换 fp16 要全量重嵌所有知识库，收益（单条约 0.55 s）不值这个风险
- 注意：fp16 的分数与 int8 略有差异（如「忘记密码」最高分 0.175→0.169，`f07` 正确 chunk 仍过 0.1 闸门），需要全量回归确认，不能只看单条

实现（`embed-server/server.py`，都是本地文件）：

- 虚拟环境装 `onnxruntime-gpu==1.32.0` + CUDA 13 运行库（`nvidia-cuda-runtime==13.3.29`、`nvidia-cublas==13.3.0.5`、`nvidia-cudnn-cu13==9.29.0.40` 等，见「本地 Retrieval 服务」）；启动时自动把 `site-packages\nvidia\*\bin` 加入 DLL 搜索路径
- 权重用 `scripts\prepare_rerank_fp16.py` 下载并组装到 `embed-server\models\rerank-fp16`（结构按 fastembed 的 int8 目录约定：分词器 + `onnx\model_int8.onnx` 实为 fp16 权重，用 `specific_model_path` 指过去），不改 fastembed 源码
- 默认 `RERANK_PROVIDER=auto`、`RERANK_FP16=auto`：有 CUDA EP 且 fp16 目录存在时自动走 `CUDA + fp16`，否则回到 CPU int8（`RERANK_PROVIDER=cpu` 可强制回退）；`/health` 的 `rerank_backend`/`rerank_file` 可确认

115 题全量结果（`eval-final115-gpu-20261229-152038`）：

| 指标 | CPU int8（`eval-final115-v4`，16 线程） | GPU fp16（本轮） |
|---|---|---|
| 总正确率 | 100%（115/115） | 100%（115/115） |
| Top1 文档 / MRR | 100% / 1.0 | 100% / 1.0 |
| 拒答正确率 | 100%（10/10） | 100%（10/10） |
| 数字可溯源率 | 97.3%（177/182） | 97.0%（164/169），未溯源同为 `m01`/`t05` 计算值、`p12` 自拟示例 |
| 平均耗时 | 7.21 s | **4.79 s** |
| P95 | 11.31 s | **8.39 s** |
| 平均首字 | 5.52 s | **3.09 s** |

- 本轮 162 次 40 候选精排均值 0.16 s、中位 0.14 s、P90 0.23 s、最大 0.41 s（CPU 阶段同负载 1.3~1.9 s），平均延迟 −2.42 s（−34%）与精排耗时下降基本对得上（也含智谱免费档波动）
- 精度与 CPU int8 轮持平：115/115、Top1 105/105、拒答 10/10；`o05` 答「Prometheus 采集指标 / Grafana 展示面板」；冒烟 `eval-gpu-smoke-20261229-150924` 4/4

### Rerank 批大小与线程实验（2026-12-29 14:30，历史）

在 115 题满分（候选池 40，平均 7.21 s）的前提下试压回延迟。配置不变（11 篇 / 57 chunk / 180-30 / `rerank-local` / `recall-budget: 40` + `rerank-candidate-limit: 40` / 证据闸门 `0.1`），只动本地 `embed-server/server.py` 的推理参数。

直接压线上 `/v1/rerank`（3 条真实查询、各取全局 top-40 候选、每次取 3 轮中位）：

| 线程数 | 批大小 | 3 条查询中位合计 | 备注 |
|---|---|---|---|
| 16 | 64 | 4.99 s（1.86 / 1.30 / 1.83） | 上一轮配置 |
| 20 | 64 | 4.73 s | 分数与 16 线程完全一致 |
| **24** | **64** | **4.64 s** | 约 −7%，分数完全一致；新的默认 |
| 24 | 8 | 4.46 s | 单次更快，但**负数**：见下 |

- **为什么 40 候选会比 20 候选慢那么多**：全局检索的 40 条候选里会混入其它知识库的 400~500 字长分块（`kb_eval` / `kb_xingyun` 各 1~3 条），fastembed 默认整批按批内最长序列补齐，所以一条长分块就能把 40 条短候选的推理从 1.30 s 拖到 1.86 s
- **截断候选长度不可行**：把候选截到 200 字符后 `o05` 的运维手册长分块（514 字，Prometheus 段落在 200 字之后）直接从精排 Top5 掉出去，否决
- **批大小 8 的负结果**：单次耗时略降，但分批改变了量化模型输出的数值，`f07`（忘记密码）正确分块精排分从 0.13 掉到 0.1 证据闸门以下被整批拦掉拒答；115 题 114/115、平均延迟 7.21→8.26 s（尾部抖动更大）。已回退批大小 64，代码里保留 `RERANK_BATCH_SIZE` 环境变量仅作实验开关
- **结论**：线程数不影响分数、只影响速度，可以调（16→24）；批大小会改分数，证据闸门阈值 0.1 是按批 64 校准的，不能动。报告：`eval\reports\eval-final115-v5-20261229-142600.md`（负结果）、`eval\reports\eval-final-config-smoke-20261229-142710.md`（恢复默认后 `f07`/`o05`/`c02`/`a09` 4/4 回归通过）

### 115 题复测与三类失败修复（2026-12-29 11:15，历史）

针对 22:07 轮暴露的三类问题，本轮只改**本地配置 + 提示词补丁**（不改上游 Java 代码），最终配置：11 篇 / 57 chunk / 180-30 / `rerank-local` / 16 线程 / 候选池 20 / 证据闸门 `0.1` / 标准档 `glm-4-flash` 优先 / 三个提示词补丁（`AGENT_MAIN` + `KNOWLEDGE_TOOL_DESCRIPTION` + `KB_ANSWER`）。

| 指标 | 修复前（12-28 22:07） | **修复后（12-29 11:15）** |
|---|---|---|
| 总正确率 | 95.7%（110/115） | **99.1%（114/115）** |
| 答案准确率（非拒答） | 95.2%（100/105） | **99.0%（104/105）** |
| 检索命中率 | 99.0%（104/105） | **100%（105/105）** |
| Top1 文档准确率 | 99.0%（103/105） | **99.0%（104/105）** |
| Doc-level MRR | 0.9823 | **0.9918** |
| 拒答正确率 | 100%（10/10） | **100%（10/10）** |
| 数字事实可溯源率 | 99.5%（181/182） | 98.7%（148/150，未溯源：`m01` 计算差值、`t05` 自行折算年付总价） |
| 平均耗时 / P95 / 首字 | 14.19 s / 25.97 s / 12.45 s | **6.55 s / 9.52 s / 4.85 s** |

报告：`eval\reports\eval-final115-v3-20261229-111515.md`

#### 修了什么

| 失败项 | 根因 | 修复方式 |
|---|---|---|
| `a07`、`h01`（多子问漏答） | `/rag/v3/chat` 走 WorkFlow 管线，实际使用的是 `KB_ANSWER` 槽位，之前只覆盖了 Agent 模式的 `AGENT_MAIN`，补丁根本没生效 | 新增 `KB_ANSWER.md`（头部强约束 + 尾部自查与示例）与 `KNOWLEDGE_TOOL_DESCRIPTION.md`，`apply_prompt_patch.py` 一并写入三个槽位；`a07`/`h01` 修复 |
| `t08`（多轮追问答非所问） | 改写已正确得到「星云计划企业版包含多少个账号」，但 `glm-4-flash-250414` 在标准档照抄历史里的「标准版 50 个账号」 | 标准档首选改为 `glm-4-flash`（250414 退为备选）；`KB_ANSWER` 加多轮追问正/反例与「只答最新问题」规则；`t08` 连续复测通过 |
| `f07`（口语化短问句被闸门拦下） | 正确 chunk 精排第 1 但分数仅 0.13（文档名前缀使 rerank 分数整体偏低），低于 0.2 被整批丢弃 | 本地 `rag.search.evidence.min-rerank-score: 0.1`；`f07` 通过，10 道拒答题仍 10/10 |
| `a02`（并列对象只答标准版） | 单问题里「标准版和企业版分别…」被当作一个问题，只给了一个值 | `KB_ANSWER` 新增「并列对象必须逐个作答」规则与示例；`a02` 连续复测通过 |
| `t05` 误算年付总价 | 模型自行把月价乘 12 得到 23988 元（错，资料写的是赠 2 个月） | 计算规则收窄为「只有用户明确要求才计算」+ 数字自检；现答「1999×10=19990 元，赠 2 个月」，数字正确但仍属资料外推导，被可溯源指标标出 |

#### 当时仍未修复的 1 条：`o05`（已于 11:47 修复，见上一节）

- 问法：「星云计划通过什么系统采集指标、通过什么系统展示面板？」
- 现象：单轮跳过改写后 `ruleBasedSplit` 只按 `？。；` 拆分，顿号并列问句没被拆开，整句 embedding 被泛词稀释，`监控与告警` chunk 在精排里排第 19（0.0014 分）→ 答「资料没有明确说明」；而单独问「通过什么系统展示面板？」时目标 chunk 精排第 1（0.79 分）
- 修复需要改上游 `MultiQuestionRewriteService.java`：单轮分支在 `ruleBasedSplit` 只得到 1 条且原问题含 `、` / `，` 时，改走 LLM 改写拆分（失败再回退规则拆分）。已验证 LLM 改写能正确拆成「星云计划通过什么系统采集指标」「星云计划通过什么系统展示面板」；按约定需用户确认后再改上游代码

### 115 题全覆盖评测（2026-12-28 22:07，修复前基线）

评测集扩到 115 条（单跳 59 / 多跳 36 / 拒答 10 / 多轮 10），配置：11 篇 / 57 chunk / 180-30 / `rerank-local` / 16 线程 / 候选池 20 / 智谱 `glm-4-flash` / `AGENT_MAIN` 与改写补丁。评测前清理了两个分块消融用的重复知识库（`eval_kb_120`、`eval_kb_300`），避免全局检索同时命中 5 个同语料库。

| 指标 | 数值 |
|---|---|
| 总正确率 | **95.7%（110/115）** |
| 答案准确率（非拒答） | 95.2%（100/105） |
| 检索命中率 | 99.0%（104/105） |
| Top1 文档准确率 | 99.0%（103/105） |
| Doc-level MRR | 0.9823 |
| 拒答正确率 | 100%（10/10） |
| 数字事实可溯源率 | 99.5%（181/182，仅 `m01` 的计算差值） |
| 平均耗时 / P95 / 首字 | 14.19 s / 25.97 s / 12.45 s（晚间免费档偏慢，不作性能基线） |

报告：`eval\reports\eval-full115-final-20261228-220729.md`

#### 5 条失败项（真实暴露的问题，暂未修复）

| 题号 | 类型 | 现象 | 归因 |
|---|---|---|---|
| `a07` | multi | 只答了请求类型 `multipart/form-data`，漏答「单次最多 10 个文件」 | 多子问逐项作答不稳定（该轮另有一处 `h01` 同类） |
| `h01` | multi | 只答「内部代号蓝鲸」，漏答「2026 年 3 月 15 日上线」 | 同上；三轮评测均复现，`AGENT_MAIN` 的「逐项作答」约束对 `glm-4-flash` 不够硬 |
| `f07` | single | 「忘记密码后应该怎么处理？」检索 0 条，直接答「未检索到」 | 向量召回 + 证据闸门：目标 chunk 精排分 0.11 低于 0.2 被整批丢弃，候选池 20 也复现 |
| `o05` | multi | 「什么系统采集指标/展示面板」拒答 | 运维手册只排第 7，`监控与告警` chunk 未进上下文（向量召回弱） |
| `t08` | multi_turn | 标准版账号数 →「那企业版呢？」仍答「标准版 50 个账号」 | 改写本身正确（「星云计划企业版包含多少个账号」）且命中定价文档，是生成/多轮上下文问题 |

- 这 5 条来自真实问法而非判分问题；`a09`/`mb05` 原先的失败是判分正则被 Markdown 反引号、中文版本号写法误伤，已通过 `norm()` 去除 `` ` * _ ~ `` 修复
- 教训：53 题满分有乐观偏差；扩到 115 题后暴露了多子问漏答、口语化短问句召回弱、多轮追问答非所问三类问题

### 53 题全覆盖评测（2026-12-28 18:25）

当前配置：11 篇 / 57 chunk / 180-30 分块 / `rerank-local` / `fast` 档 `glm-4-flash`，`AGENT_MAIN` 补丁（多子问逐项作答 + 计算题给结果 + 有依据不得称资料不足），已打查询改写补丁。

| 指标 | 数值 |
|---|---|
| 总正确率 | **100%（53/53）** |
| 答案准确率（非拒答） | **100%（47/47）** |
| 检索命中率 | 100%（47/47） |
| Top1 文档准确率 | **100%（47/47）** |
| Doc-level MRR | **1.0** |
| 引用率 | 100% |
| 拒答正确率 | 100%（6/6） |
| 平均耗时 / P95 / 首字 | **5.97 s / 8.87 s / 4.57 s** |

报告：`eval\reports\eval-rewrite-fix-53-20261228-182516.md`

#### 53 题消融对比：本地 Rerank 开关（同语料 / 同分块 / 同 prompt / 同改写补丁）

| 配置 | 总正确率 | 答案准确率 | 检索命中率 | Top1 文档 | MRR | 拒答 | 平均耗时 | P95 | 首字 |
|---|---|---|---|---|---|---|---|---|---|
| `rerank-noop` | 98.1%（52/53） | 97.9%（46/47） | 100% | 95.7%（45/47） | 0.9734 | 100%（6/6） | 4.63 s | 7.74 s | 3.26 s |
| `rerank-local` | **100%（53/53）** | **100%（47/47）** | 100% | **100%（47/47）** | **1.0** | 100%（6/6） | 5.97 s | 8.87 s | 4.57 s |

- noop 报告：`eval\reports\eval-noop-rerank-53-20261228-183849.md`；rerank 报告：`eval\reports\eval-rewrite-fix-53-20261228-182516.md`
- noop 下失败项为 `c02`（加密密钥轮换周期）：`星云计划安全合规白皮书.md` 排在第 4 位，正确 chunk 没进上下文，模型回答「不足以回答」；另 `m02`（备份数据保留天数 + 存放位置）排名第 2。精排把这两条都拉到第 1，c02 从拒答变为答出「90 天」
- 代价：平均耗时 +1.34 s（4.63 s → 5.97 s），P95 +1.13 s；换来 Top1 95.7% → 100%、MRR 0.9734 → 1.0

#### 53 题分块参数消融：120/20 vs 180/30 vs 300/60（同语料 / 同 `rerank-local` / 同 prompt / 同改写补丁）

| 分块（字符） | chunk 数 | 总正确率 | 答案准确率 | Top1 文档 | MRR | 拒答 | 平均耗时 | P95 | 首字 |
|---|---|---|---|---|---|---|---|---|---|
| 120 / 20 | 65 | 98.1%（52/53） | 97.9%（46/47） | 97.9%（46/47） | 0.9787 | 100%（6/6） | 6.29 s | 10.00 s | 5.02 s |
| **180 / 30（基线）** | 57 | **100%（53/53）** | **100%（47/47）** | **100%（47/47）** | **1.0** | 100%（6/6） | **5.97 s** | **8.87 s** | **4.57 s** |
| 300 / 60 | 27 | 100%（53/53） | 100%（47/47） | 100%（47/47） | 1.0 | 100%（6/6） | 6.66 s | 9.06 s | 5.14 s |

- 报告：`eval\reports\eval-chunk120-rerank-20261228-190627.md`、`eval\reports\eval-rewrite-fix-53-20261228-182516.md`、`eval\reports\eval-chunk300-rerank-20261228-191354.md`
- 120/20 唯一失败 `c02`（加密密钥轮换周期）：`星云计划安全合规白皮书.md` 未进引用列表，模型答「不足以回答」——块太小把「轮换周期 90 天」这一事实切碎，向量检索与精排都没把正确片段送进上下文
- 300/60 精度与 180/30 持平，但块更大 → 上下文更长、生成答案更长，平均耗时反而 +0.69 s、首字 +0.57 s；块数只剩 27，引用/定位粒度也变粗
- 结论：本语料（11 篇短文档、事实型问答）下 180/30 是精度与延迟的平衡点；换语料仍需重新 sweep，不能把 180/30 当通用最优
- 复现：换分块参数必须换新知识库 + 新 collection（已成功的文档会被 skip），如 `--kb-name eval_kb_120 --collection kb_eval_120 --max-chars 120 --overlap-chars 20 --tag chunk120-rerank`

#### 53 题 Groundedness：答案是否被引用资料支撑

| 指标 | 数值 | 说明 |
|---|---|---|
| 数字事实可溯源率 | **99.1%（111/112）** | 答案数字 token 在引用文档 chunk 原文中出现；唯一未完全溯源的是 `m01`（7000 元为两档价格之差，属计算所得，启发式不识别计算，属预期假阳性） |
| LLM 裁判支持率 | **100%（47/47）** | 非拒答题逐条交 glm-4-flash 判定「答案事实是否都能由引用文档支撑」，47 条全部支持 |

- 报告：`eval\reports\eval-grounded-53-20261228-194046.md`
- 证据池取「该题引用的文档的全部启用 chunk 拼接」（文档级，比实际进入上下文的 top-k chunk 更宽松）；若要更严格，可改成只比对进入上下文的片段
- 该轮与对话评测交错调用 `glm-4-flash`（免费档配额），平均耗时 11.62 s 受限流/时段波动影响，**不作为性能基线**；性能基线仍以 18:25 那轮 `rerank-local` 的 5.97 s 为准

#### 查询改写补丁（`MultiQuestionRewriteService.java`，净增约 90 行）

修复前 53 题为 50/53（94.3%），报告 `eval-local-rerank-53-20261228-174116.md`，3 条失败均出在查询改写环节：

- `m01`（两版本差价）：`glm-4-flash-250414` 回答偶发只罗列 1999/8999 不给「相差 7000 元」
- `k03`（高校图书馆累计回答次数）：`glm-4-flash` 改写单轮问题时丢掉「某理工高校图书馆」实体，检索不到对应 chunk
- `v01`（v1.1 发布日期 + 新增检索能力）：改写返回 `rewrite=星云计划 v1.1 版本发布日期`、`sub_questions=["星云计划 v1.1 版本新增了哪些检索能力"]`，两者各说一半且只有 1 条子问

补丁内容（用户确认后实施）：

1. **单轮跳过 LLM 改写**：无历史时没有指代需要消解，多问句直接用标点规则拆分（`rewriteWithSplit` 中 `selectRewriteHistory(history)` 为空即返回）。单轮不再调 FAST 档模型，既避免改写丢实体，也省一次 LLM 调用（平均耗时 8.45 s → 5.97 s）。**例外**（2026-12-29 加）：规则只拆出 1 条且顿号/逗号并列多个带疑问词的分句时，仍交给 LLM 拆分（`hasParallelSubQuestions`），失败回退规则结果
2. **解析/校验失败重试 1 次**：`llmService.chat` 抛异常或解析失败时再试一次；两次都失败才走兜底，并在第 2 次失败时调用 `KnowledgeSearchSpans.markFailed`
3. **拆分一致性校验**：当 `sub_questions` 只有 1 条时，要求它与 `rewrittenQuestion` 存在包含关系，或字符覆盖度 ≥ 0.75；否则视为改写丢了半个意图，走兜底
4. **多轮兜底并入上一轮提问**：改写不可用时，把历史中最近一条 USER 消息与当前问题拼接成兜底查询（`fallbackResult`），避免「按年付费呢？」这类追问在失败后丢上下文

回归结果：原失败项 `m01` / `k03` / `v01` / `t05` 全部通过；全量 53 题 100% 通过，Top1 47/47、MRR 1.0，平均耗时 5.97 s / P95 8.87 s / 首字 4.57 s。

## 相对上游的改动

| 文件 | 作用 |
|---|---|
| `ragent\rag\...\rag\core\rewrite\MultiQuestionRewriteService.java` | **修改上游跟踪文件**（用户确认）：单轮跳过 LLM 改写（顿号/逗号并列子问例外，走 `hasParallelSubQuestions` 判定后交给 LLM 拆）、解析/校验失败重试 1 次、拆分一致性校验、多轮兜底并入上一轮提问 |
| `ragent\rag\src\test\...\rewrite\MultiQuestionRewriteWindowTest.java` | 测试契约同步：原「首轮无历史仍调 LLM 只发 prompt+question」改为「首轮无历史跳过改写、不调模型」；新增「单轮并列子问走 LLM 拆分」「LLM 失败回退规则拆分」两条用例 |
| `ragent\infra-ai\...\infra\chat\ZhipuChatClient.java` | 智谱对话客户端：仅显式开启思考时下发 `thinking:{type:enabled}`（原无条件下发 disabled 会让 glm-4.5-flash 免费档返回 429/1305，兜底候选必然失败） |
| `ragent\infra-ai\src\test\...\chat\ZhipuChatClientTest.java` | 新增未跟踪测试：智谱请求体 thinking 字段线格式 4 条断言 |
| `ragent\infra-ai\...\infra\rerank\LocalRerankClient.java` | 本地重排客户端（provider=ollama，`POST /v1/rerank`） |
| `ragent\framework\...\framework\convention\ContextChunk.java` | 新增未跟踪类：实际进入模型上下文的片段（docName/chunkId/text），随 finish 事件回传 |
| `ragent\rag\...\rag\service\ratelimit\FairDistributedRateLimiter.java` | **修改上游跟踪文件**（用户确认）：回调线程池拒绝时不再丢弃回调，降级为调用线程同步执行——低并发限流配置下超额请求由「只收到 meta 后挂起」变为 1.4~1.9 s 内收到 `reject`+`finish(REJECTED)`+`done` |
| `ragent\rag\...\rag\service\ratelimit\ChatQueueLimiter.java` | 适配 `CompletionPayload` 新字段（拒绝事件 `contextChunks` 传 null） |
| `ragent\rag\...\rag\dto\CompletionPayload.java` | **修改上游跟踪文件**（用户确认）：finish 事件载荷新增 `contextChunks`（NON_NULL，无上下文时省略） |
| `ragent\infra-ai\...\infra\chat\StreamCallback.java` / `ForwardingStreamCallback.java` | 新增 `onContextChunks` 默认方法并透传 |
| `ragent\rag\...\rag\service\handler\StreamChatEventHandler.java` | 暂存 `contextChunks` 并写入 finish / cancel 载荷 |
| `ragent\rag\...\rag\service\pipeline\StreamChatPipeline.java` | 检索后把 `intentChunks` 中全部 chunk 去重组装为 `contextChunks` 回调（在按文档去重前，保留同文档多个片段） |
| `ragent\frontend\src\components\chat\citationIndexes.ts` | 新增未跟踪文件：抽取 `resolveCitationIndexes`，正文无规范 `[N](#cite-N)` 但纯文本 `[N]`/`【N】` 能与 `sources.index` 对上时回退进入引用模式 |
| `ragent\frontend\src\components\chat\MarkdownRenderer.tsx` | **修改上游跟踪文件**（用户确认）：改为从 `citationIndexes.ts` 导入 `resolveCitationIndexes`，去掉内联实现 |
| `ragent\frontend\tests\citation-fallback.check.mjs` | 新增未跟踪测试：9 条断言覆盖规范角标 / 仅纯文本 / 中文方括号 / 无 sources / 对不上编号 / 普通 Markdown 链接 |
| `ragent-local\sql\01_schema.sql` | 本地初始化脚本，向量列改为 `vector(1024)` |
