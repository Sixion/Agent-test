# Agent-test · ragent（RAG + Agent 知识库问答系统）本地免费部署与评测

本仓库是 [nageoffer/ragent](https://github.com/nageoffer/ragent) 的本地化部署、扩展与评测工程：

- `ragent/`：上游 ragent 源码（Java 21/Spring Boot + React/TypeScript），新增三个未跟踪类（智谱对话、本地 Rerank、上下文片段 DTO），另对查询改写、限流回调兜底、finish 事件上下文片段做了补丁（均经确认，见文末「相对上游 ragent 的改动」）
- `ragent-local/`：本地一键部署配置、脚本、语料与评测报告，全部模型走**免费方案**（智谱免费档 + 本地 Embedding / Rerank；Rerank 有 CUDA 时自动走 GPU fp16，否则 CPU int8）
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

> 本地 Retrieval 服务（`ragent-local/embed-server/server.py`）使用 fastembed 提供 `/v1/embeddings`（Qwen3-Embedding-0.6B，1024 维，CPU int8）与 `/v1/rerank`（bge-reranker-v2-m3，sigmoid 分数）：默认 CPU int8；若虚拟环境装了 `onnxruntime-gpu` 且执行过 `scripts/prepare_rerank_fp16.py`（fp16 权重约 1.1 GB），自动切到 GPU fp16。首次运行会从 hf-mirror 下载 CPU 模型到 `ragent-local/embed-server/models`（约 1.7 GB，已被 `.gitignore` 排除）。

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
5. **评测集扩到 115 条，覆盖全部 11 篇语料**
   - 在 53 条基础上新增 62 条：覆盖 API 错误码/限流/回调、发票合同、安全合规、手册、案例、移动端、故障排查、迁移导出、版本记录、运维监控，并补更多拒答/多轮场景
   - 脚本支持 `expected_docs`（同一事实多篇文档都有记载时声明全部可接受来源，避免误判未命中）
6. **修复查询改写稳定性问题**
   - `fast` 档首选改为 `glm-4-flash`（`glm-4-flash-250414` 会把改写指令当问答直接作答）
   - 定位到 `glm-4-flash` 改写偶发丢实体/拆分不一致；试过切到 `glm-4.5-flash`（6/6 通过但单条 15~41 s，过慢已改回）
   - 经确认后给上游 `MultiQuestionRewriteService.java` 打补丁：单轮跳过 LLM 改写、解析/校验失败重试 1 次、拆分一致性校验、多轮兜底并入上一轮提问；53 题回归 **53/53 = 100%**，平均耗时 8.45 s → 5.97 s
7. **评测增强与提示词补丁**
   - `run_eval.py` 增加 groundedness：数字 token 对引用文档 chunk 原文做可溯源检查；`--judge` 用 `glm-4-flash` 判答案是否被引用资料支撑
   - 发现 `/rag/v3/chat` 走 WorkFlow 管线读 `KB_ANSWER` 槽位（不是 `AGENT_MAIN`），新增 `KB_ANSWER.md`、`KNOWLEDGE_TOOL_DESCRIPTION.md` 补丁并由 `apply_prompt_patch.py` 统一写入
   - 标准档首选从 `glm-4-flash-250414` 换成 `glm-4-flash`（250414 多轮追问会照抄历史答案）；证据闸门 `min-rerank-score` 0.2 → 0.1（`f07` 正确 chunk 精排第 1 但仅 0.13 分）
8. **修 `o05` 拿满分：单轮并列子问拆分 + 召回预算放大**
   - 上游 `MultiQuestionRewriteService.java` 单轮分支：规则只拆出 1 条且按顿号/逗号切分后至少两个分句各带疑问词时，交给 LLM 拆分，失败回退规则结果
   - 发现带产品名前缀的子问向量相似度被压平（57 个 chunk 余弦 0.61~0.74，正确片段排第 32），本地 `recall-budget` 与 `rerank-candidate-limit` 同步放大到 40，115 题 **115/115 = 100%**
9. **压延迟实验：线程 16→24 有效，批大小 64→8 否掉**
   - 40 候选池下混入 400~500 字长分块会让整批按最长补齐（1.30→1.86s）；候选截断不可行（`o05` 运维手册长块 514 字，截断后掉出 Top5）
   - rerank 批大小改 8 单次略快，但量化数值漂移使 `f07` 精排分掉到 0.1 闸门以下被拒答，115 题 114/115、平均 7.21→8.26s，回退批大小 64；只保留线程 24（分数不变，3 条查询中位合计 4.99→4.64s）
10. **Rerank 上 GPU：int8 没收益，fp16 提速约 12 倍**
    - 实测 int8 量化模型在 CUDA / DirectML 下大量算子回退 CPU（4.76→4.37 / 4.27 s，仅 ~8%），换同仓库 fp16 权重走 CUDA 13 + onnxruntime-gpu 1.32 后，40 候选单次精排 1.3~1.9 s → 0.10~0.15 s（3 条查询中位合计 4.76→0.38 s）
    - 只改本地 `embed-server/server.py`（自动选 CUDA fp16 / 回退 CPU int8）并新增 `scripts/prepare_rerank_fp16.py`；全量 115 题回归仍 **115/115**，平均耗时 7.21→4.79 s、P95 11.31→8.39 s、首字 5.52→3.09 s
11. **SSE 并发压测与 rerank 并发闸门（反直觉实验）**
    - 新增 `scripts/load_test.py`：并发 1/5/10/20 各 20 请求全部成功、错误率 0%，并发 20 首字 5.32 s / 总耗时 6.83 s（并发 1 为 3.50 / 5.07 s）
    - 定位 rerank 全局锁：并发 20 单请求 0.19→1.94 s；但直接去锁让同一 CUDA session 争用雪崩到 27.5 s，改为信号量（CUDA 限 2 并发、CPU 串行），并发 20 精排均值 1.94→1.70 s（−13%）、P95 −12%；端到端收益被免费档 API 波动掩盖，如实记录
    - 最终回归 `eval-final115-conc2-judge-full`：115/115、Top1 105/105、MRR 1.0、拒答 10/10、数字可溯源 97.0%、LLM 裁判 104/104（100%，1 条网络超时未计入）
    - 限流实测（临时 `max-concurrent=3`）发现上游缺陷：突发排队时回调线程池也满，超时拒绝回调被丢弃，客户端只收到 `meta` 就挂起；默认 50 并发不触发，修复待确认
12. **解析链路实测与 docx 兜底**
    - txt / csv / xlsx（Tika / POI，FAST 档）上传→分块→检索→问答全部通过
    - `.docx` 由 `MinerUDocumentParser` 认领，未配置 `MINERU_API_KEY` 时分块 failed；新增 `scripts/convert_to_md.py`（docx→Markdown）实测转换后上传问答通过，高保真仍走 MinerU
    - 证据池收紧实验：`--evidence-pool cited_chunk`（按 SSE excerpt 定位单条 chunk）出现假阴性（`p01` 依据在同文档另一段），默认保留文档级证据池，真正上下文级证据池需上游暴露上下文 chunk 列表
13. **两处上游补丁：限流拒绝回调兜底 + finish 事件回传上下文片段**
    - 限流：`FairDistributedRateLimiter.submitSafely` 在线程池拒绝时降级为调用线程同步执行；临时 `max-concurrent=3` 复测，6 并发下 3 个正常完成、3 个在 1.4~1.9 s 内收到完整 `meta → reject → finish(REJECTED) → done`（修复前会挂起到 240 s 客户端超时）
    - 上下文：`CompletionPayload` 新增 `contextChunks`（实际进入模型的全部 chunk，按文档去重前），`StreamChatPipeline` 组装后经 `StreamCallback.onContextChunks` 回传
    - 评测脚本 `--evidence-pool` 新增 `context` 并设为默认；全量 `eval-final115-context-judge`：**115/115**、Top1 105/105、MRR 1.0、拒答 10/10、数字可溯源 97.0%、LLM 裁判 105/105、105 题全部命中上下文证据池，平均 4.73 s / P95 8.14 s / 首字 3.08 s（含裁判调用）
14. **130 题难例评测：长文档 / 跨文档冲突 / hard negative**
    - 语料 11 篇 / 57 chunk → 13 篇 / 81 chunk：新增 20 chunk 长文档《星云计划企业版部署与容量规划指南》（约 4300 字、17 小节）与 4 chunk《星云计划产品更新公告（2026 年 12 月）》（单知识库文档数上限 5000 → 20000、企业版新增公有云托管，与旧指南冲突）
    - 评测集 115 → 130 题（单跳 67 / 多跳 38 / 拒答 15 / 多轮 10）：长文档 8 题（`L01`~`L08`）、跨文档冲突 2 题（`X01`/`X02`）、hard negative 拒答 5 题（`hn01`~`hn05`）
    - 首次全量 128/130 暴露 2 个问题：`L08` 容量估算示例只答默认配置、`f07` 编造「点击忘记密码→输入邮箱→发验证码」操作步骤被 LLM 裁判抓到 → `KB_ANSWER` 头部补 3 条规则（不编造操作步骤与界面细节 / 估算示例题答到最终结果 / 更新公告优先）；第一版公告规则因依赖未进上下文的声明 chunk 导致 `X01` 退回 5000，改写成不依赖声明句后恢复
    - 最终 `eval-final130-judge-v2`：**130/130 = 100%**、Top1 114/115（99.1%）、MRR 0.9957、拒答 15/15、LLM 裁判 115/115、数字可溯源 97.6%、平均 5.43 s / P95 9.55 s / 首字 3.33 s（含裁判调用）；原 115 题无回归
15. **Agent 模式、MCP 写操作人工确认与 Rerank 降级实测**
    - Agent 模式 `/agent/v1/chat`（`glm-4.5-flash`，ReAct）知识库问答正确但 40~93 s（WorkFlow 约 5 s），演示以 WorkFlow 为主
    - MCP 工具需在意图树配置 `kind=2` 节点才会挂载：新增 `scripts/setup_mcp_intent_nodes.py` 创建 `leave_query`（只读）与 `leave_submit`（写、需确认）后，`/agent/v1/meta` 显示 `native + mcp`；问年假余额 13 s 返回明细；请假申请先返回 SSE `confirm`（字段预览 + arguments），批准后执行返回单号 `LV-20261229-0413`，拒绝则不调用工具
    - Rerank 降级：把 rerank endpoint 指向 `/v1/disabled-rerank` 后日志出现 `Rerank model failed, fallback to next`，自动回退 `rerank-noop` 不报错，但 `o05` 在 noop 下召回失败（降级可用、质量下降）；恢复配置后冒烟 4/4
16. **评测集扩到 150 题 + 提示词规则修「幻觉式否定」+ 三轮稳定性**
    - 130 → 150 题：多轮 8（省略/指代/纠正/话题切换）、公告冲突与范围限定 3（`X03`~`X05`）、hard negative 4（`hn06`~`hn09`）、容量计算 2（`cal01`/`cal02`）、长文档细节 3（`n01`~`n03`）；分布为单跳 71 / 多跳 42 / 拒答 19 / 多轮 18
    - 新题 `hn09` 暴露「资料没写的能力被答成不支持」：`KB_ANSWER` 置顶「未提及的能力只能答未提及」规则（配通用反例），另修 `mb07` 漏列登录方式、`cal02` 未乘 1.5 倍峰值系数；`mb07`/`cal02`/`hn09` 复测均 PASS
    - 全量 150 题（第 2 轮 `eval-final150-v2-judge`）：**149/150（99.3%）**、检索 131/131（100%）、Top1 129/131（98.5%）、MRR 0.9924、拒答 19/19、LLM 裁判 131/131、数字可溯源 94.1%（未溯源均为计算题）、平均 5.09 s / P95 9.33 s / 首字 3.23 s；第 3 轮无裁判复测逐题结果一致
    - 唯一稳定失败 `L08`（容量估算示例只答 600 GB）：探针确认上下文里就有「叠加 30% 冗余后约为 780 GB」，属 `glm-4-flash` 长上下文阅读弱点，非检索问题，留作已知边界并记录（3 版规则加强仍无效）
17. **过载压测 + Embedding GPU 化否定结论**
    - `load_test.py` 并发 30/50（各 50 请求）全部成功；并发 50、100 请求：99 正常 + 1 个等待约 16.1 s 后收到 `meta→reject→finish(REJECTED)→done`，HTTP 错误率 0%；后端日志触发上次的 `onTimeout 提交失败，降级为调用线程同步执行` 补丁，证明限流拒绝回调兜底在真实过载下有效；同轮智谱 429 由模型路由自动降级处理
    - Embedding GPU 化实测否掉：`/v1/embeddings` 稳态 2 条文本 0.04 s（CPU int8），换 fp16 需全量重嵌知识库，收益 <50 ms/次，不做
18. **行内引用合规审计 + 逐句引用归因（`--cite-audit`）**
    - 发现「引用率 100%」只查 `sources` 非空：回扫 150 题答案，规范可渲染行内角标 `[N](#cite-N)` 仅 **39.5%（51/129）**，无角标 67、纯文本 `[1][2]` 7、占位符 `[N](#cite-1)` 3、反引号包裹 1，句级角标覆盖率 15.1%
    - `run_eval.py` 新增确定性指标（`inline_citation_mode`、句级 `sentence_total/sentence_cited`）与 `--cite-audit` 逐句归因（边界说明/裁判失败不计入，重试 3 次）
    - `KB_ANSWER.md` 新增「引用角标必须写成规范 Markdown 链接」规则 + 错误示例 + 自查第 7 条；定位并解决规则互相挤压（引用规则置顶会让 `hn09`/`cal02` 挂掉，把「未提及优先」「先乘系数」写进引用块首条硬约束）
    - 结果（`eval-final150-v5-cite-audit`）：148/150（98.7%）、检索 100%、Top1 98.5%、MRR 0.9924、拒答 19/19、LLM 裁判 131/131、行内角标规范率 **79.4%（104/131；占位/反引号清零，纯文本 9、无角标 18）**、句级覆盖率 38.3%、逐句归因修正口径 **115/117=98.3%**（真实不支持仅 `f05`）；失败 `L08` + 偶发 `cal02` 均为小模型推理弱点
19. **前端纯文本角标兜底 + 文档名泄露度量 + 两条负结果回退**
    - 上游前端改动（已确认）：把 `MarkdownRenderer` 的 `resolveCitationIndexes` 抽到 `citationIndexes.ts`——正文没有规范 `[N](#cite-N)`、但有纯文本 `[N]`/`【N】` 且编号命中 `sources[].index` 时也进入引用模式（无 sources 或对不上仍返回空）；新增 `tests/citation-fallback.check.mjs` 9 条断言，`tsc --noEmit`、`npm run build` 通过；v5 中 9 道纯文本角标题从点不开变为可点，可渲染率 79.4% → 估算 **86.3%（113/131）**
    - `run_eval.py` 新增「正文不报文档名」确定性指标（`detect_docname_leaks`）：v6 全量 115/131=**87.8%**，16 题仍写「根据《xxx.md》」；加提示词（自查第 8 条 + 示例五）无效，已回退
    - 负结果 1：文档时效加权（`update_time` → 精排分 0~0.03 线性加分，改 6 个 Java 文件 + 3 条单测）让 X04 Top1 修对，却把 X01 Top1 换成写旧值 5000 的部署指南、答案从 20000 变 5000，整体回退——入库时间不是内容生效时间
    - 负结果 2：提示词禁用文档名（自查 + 示例五）无效且子集 `L06`/`cal02` 抖动，已回退
    - 新增离线单测 `ragent-local/eval/test_metrics.py`（14 条）；全量 v6 无裁判：148/150（98.7%，`L08` + `cal02`）、检索 100%、Top1 98.5%、拒答 19/19、数字可溯源 95.1%、角标规范率 76.3%、平均 4.74 s / P95 7.70 s / 首字 3.13 s
20. **评测回归门禁 + 离线单测 22 条 + GitHub Actions 离线检查**
    - 新增 `ragent-local/eval/compare_reports.py`：对比基线/候选报告，输出 15 项指标表与逐题「新增回归 / 已忽略 / 修复 / Top1 退化」；非忽略项 PASS→FAIL 或可比正确率下降 > 阈值时退出码 1（`--ignore` 题从可比正确率分子分母一起剔除）；实测 v5→v6 退出 0、v2→v6 无 ignore 退出 1（`cal02`）、`--ignore L08,cal02` 退出 0
    - `test_metrics.py` 扩到 22 条：评测集完整性（150 题 / 题型分布 / id 唯一 / 必填字段 / expected_doc 都在语料）+ 门禁纯函数
    - 新增 `.github/workflows/ci.yml`：`eval-metrics`（离线单测 + 门禁冒烟）与 `frontend-citation`（`npm ci`、角标回退单测、`tsc --noEmit`、`npm run build`），不依赖后端与 API Key
21. **发版冒烟门禁 + 智谱兜底候选修复 + 强模型对比**
    - `run_eval.py` 新增 `--smoke`（10 道稳定题，65~83 s，任一失败退出码 1）与 `--fail-on-error`；重启/改配置/演示前一键自检
    - 修复 `ZhipuChatClient` 无条件下发 `thinking:{type:disabled}` 的 bug：智谱 glm-4.5-flash 免费档会返回 HTTP 429/1305，导致标准档兜底候选永远失败；改为仅显式开启思考时下发 `thinking:{type:enabled}`，新增 `ZhipuChatClientTest` 4 条单测
    - 强模型对比：临时将标准档首选设为 glm-4.5-flash，`L08`（780 GB）与 `cal02`（600 会话→48 核/192 GB）均 PASS，其他 4 题也 PASS；硬子集平均 17.82 s / 首字 14.74 s（默认 glm-4-flash 为 4.74 / 3.13 s），证实剩余失败是小模型上限而非检索/提示词问题；默认仍快模型，配置注释记录切换方式
    - 发现并记录：本地检索服务 :11434 意外退出时后端会把 embedding 失败降级为「未检索到相关文档」的正常拒答，`--smoke` 可作为服务可用性自检

## 评测结果

### 150 条全覆盖评测（当前，GPU fp16 精排 + 难例集 + 引用合规 / 前端角标兜底 / 文档名度量）

评测集 150 条（单跳 71 / 多跳 42 / 拒答 19 / 多轮 18），覆盖全部 13 篇语料（11 篇原始/干扰文档 + 20 chunk 长文档 + 4 chunk 更新公告）。配置：13 篇 / 81 chunk / 180-30 / `rerank-local`（GPU fp16）/ `recall-budget: 40` + `rerank-candidate-limit: 40` / 证据闸门 `0.1` / 标准档 `glm-4-flash` 优先 / 三个提示词补丁 / 单轮并列子问走 LLM 拆分。

| 指标 | 本轮（v6，无裁判） | v5（含裁判 + `--cite-audit`） |
|---|---|---|
| 总正确率 | 98.7%（148/150，失败 `L08` + `cal02`） | 98.7%（148/150） |
| 答案准确率（非拒答） | 98.5%（129/131） | 98.5%（129/131） |
| 检索命中率 | 100%（131/131） | 100%（131/131） |
| Top1 文档准确率 | 98.5%（129/131，`X01`/`X04` 第 2） | 98.5%（129/131） |
| Doc-level MRR | 0.9924 | 0.9924 |
| 拒答正确率 | 100%（19/19） | 100%（19/19，`hn09` 答「资料中未提及」） |
| 数字事实可溯源率 | 95.1%（250/263，未溯源均为计算题 `m01`/`t05`/`cal01`/`cal02`） | 95.1% |
| LLM 裁判支持率 | -（未跑裁判） | **100%（131/131）** |
| 正文不报文档名 | **87.8%（115/131，泄露 16 题）** | - |
| 行内角标规范率（原文） | 76.3%（100/131；纯文本 9、无角标 22） | **79.4%（104/131）** |
| 前端可渲染角标率（含回退兜底） | 估算 **86.3%（113/131）** | 79.4% |
| 句子级角标覆盖率 | 37.1%（117/315） | 38.3%（123/321） |
| 逐句引用归因支持率 | - | 95.1%（117/123）→ 修正口径 **98.3%（115/117）** |
| 平均耗时 / P95 / 首字 | **4.74 s / 7.70 s / 3.13 s** | 4.83 s / 7.79 s / 3.18 s |

主报告：`ragent-local/eval/reports/eval-final150-v6-20261230-140602.md`（无裁判，含文档名度量）；引用合规与逐句归因轮：`eval-final150-v5-cite-audit-20261230-125554.md`；稳定性轮：`eval-final150-v3-20261230-111507.md`（149/150）。失败项 `L08`（上下文有 780 GB 仍答 600 GB）与偶发 `cal02`（跳过 ×1.5 系数）均为 `glm-4-flash` 推理弱点。本轮已把前端纯文本角标兜底落地（`citationIndexes.ts` + 9 条前端断言），并验证否定了「文档时效加权（入库时间）」与「提示词禁用文档名」两条改动（详见 `ragent-local/README.md`）。上一版 130 题满分轮：`eval-final130-judge-v2-20261229-190524.md`。迭代过程（95.7% → 99.1% → 100% → GPU 4.79 s → 130 题 100% → 150 题 149/150 → 引用合规 79.4% + 逐句归因 98.3% → 前端兜底 86.3%）与根因分析见 `ragent-local/README.md` 与 `docs/interview-guide.md`。

### 53 条全覆盖评测（历史，本地 rerank + glm-4-flash + 查询改写补丁）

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

### 20 条基线对比（历史，单跳 8 / 多跳 5 / 拒答 4 / 多轮 3）

| 配置 | 总正确率 | 答案准确率 | Top1 文档 | MRR | 平均耗时 | P95 |
|---|---|---|---|---|---|---|
| 首轮：3 篇语料 + noop | 95.0% (19/20) | 93.8% (15/16) | - | - | 5.22 s | 9.43 s |
| 扩语料 11 篇 / 57 chunk + noop rerank | 100% (20/20) | 100% (16/16) | 50.0% (8/16) | 0.7208 | 4.84 s | 7.02 s |
| 同上 + 本地 rerank | 100% (20/20) | 100% (16/16) | **75.0% (12/16)** | **0.8646** | 7.41 s | 12.99 s |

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
    ├── eval/              # 语料（13 篇）、评测集（150 条）、run_eval.py、reports/
    ├── scripts/           # apply_prompt_patch.py、download_models.py、prepare_rerank_fp16.py、load_test.py、convert_to_md.py
    ├── sql/               # 初始化 SQL（vector(1024)）
    └── docker-compose.yaml
```

## 相对上游 ragent 的改动

新增文件（未跟踪）：

- `ragent/infra-ai/src/main/java/com/nageoffer/ai/ragent/infra/chat/ZhipuChatClient.java`：智谱对话客户端（OpenAI 兼容，处理 `thinking:{type:disabled}`）
- `ragent/infra-ai/src/main/java/com/nageoffer/ai/ragent/infra/rerank/LocalRerankClient.java`：本地 Rerank 客户端（`POST /v1/rerank`）
- `ragent/framework/src/main/java/com/nageoffer/ai/ragent/framework/convention/ContextChunk.java`：实际进入模型上下文的片段（docName/chunkId/text）

修改上游已有文件（用户确认后实施）：

- `ragent/rag/src/main/java/com/nageoffer/ai/ragent/rag/core/rewrite/MultiQuestionRewriteService.java`：单轮跳过 LLM 改写（顿号/逗号并列子问例外，走 `hasParallelSubQuestions` 判定后交给 LLM 拆）、改写解析/校验失败重试 1 次、拆分一致性校验（单条子问须与 rewrite 语义一致）、多轮兜底把上一轮提问并入
- `ragent/rag/src/test/java/com/nageoffer/ai/ragent/rag/rewrite/MultiQuestionRewriteWindowTest.java`：同步测试契约（首轮无历史改为跳过改写、不调用模型），并新增「单轮并列子问走 LLM 拆分」「LLM 失败回退规则拆分」两条用例
- `ragent/rag/src/main/java/com/nageoffer/ai/ragent/rag/service/ratelimit/FairDistributedRateLimiter.java`：回调线程池拒绝时降级为调用线程同步执行，避免限流拒绝回调被丢弃导致客户端挂起
- `ragent/rag/src/main/java/com/nageoffer/ai/ragent/rag/dto/CompletionPayload.java`、`StreamChatEventHandler.java`、`StreamChatPipeline.java`、`ChatQueueLimiter.java`、`ragent/infra-ai/.../StreamCallback.java`、`ForwardingStreamCallback.java`：finish 事件新增 `contextChunks`，回传实际进入模型的全部检索片段（评测上下文级证据池）

## 安全说明

- `ragent-local/.env`、运行日志、数据库/对象存储数据目录、`.venv` 与模型缓存均不提交（见 `.gitignore`）
- Key 只通过环境变量 `ZHIPU_API_KEY` 读取，配置文件中不含任何密钥
