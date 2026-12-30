#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""ragent RAG 评测脚本（20 条样例：单跳 / 多跳 / 拒答 / 多轮）

用法（在 ragent-local 目录下，用 embed-server 的 venv 运行）：
    embed-server\\.venv\\Scripts\\python.exe eval\\run_eval.py
    embed-server\\.venv\\Scripts\\python.exe eval\\run_eval.py --skip-ingest
    embed-server\\.venv\\Scripts\\python.exe eval\\run_eval.py --ids s01,t01,r01
    embed-server\\.venv\\Scripts\\python.exe eval\\run_eval.py --api http://127.0.0.1:9090/api/ragent

流程：
  1) 登录获取 token
  2) 准备知识库（默认 eval_kb，collection=kb_eval），上传 corpus 下文档并触发分块/向量化，等待完成
  3) 逐条提问（GET /rag/v3/chat，解析 SSE 的 meta / message / finish 事件）
  4) 计算检索命中率、答案准确率、拒答正确率、引用率、首字/总耗时，输出控制台 + reports/ 下的 JSON/Markdown 报告
  5) groundedness：非拒答题自动计算数字事实可溯源率；加 --judge 再用智谱 glm-4-flash 判答案是否被引用文档支撑
"""
import argparse
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CORPUS = BASE_DIR / "corpus"
DEFAULT_EVAL_SET = BASE_DIR / "eval_set.jsonl"
DEFAULT_REPORT_DIR = BASE_DIR / "reports"

# 发版冒烟题：10 题覆盖单跳 / 多跳计算 / 多轮 / 拒答 / hard negative / 难召回 / 公告冲突 / 长文档 / 闸门阈值 / 上下文证据池，
# 取自最近 5 轮全量评测中始终 PASS 的稳定题（不含小模型抖动题 L08 / cal02）；--smoke 等价于 --ids <这 10 题> --fail-on-error
SMOKE_IDS = ["s01", "m01", "t01", "r01", "hn09", "o05", "X01", "L01", "f07", "p01"]

REFUSE_MARKERS = [
    "未提及", "没有提及", "未提到", "没有提到", "未说明", "没有说明", "未涉及", "不涉及",
    "无法回答", "无法确定", "无法判断", "无法提供", "无法确认", "无法根据", "无法从", "无法给出",
    "不足", "没有明确", "未明确", "未给出", "资料中没有", "资料中未", "现有资料中",
    "不能回答", "没有相关", "无相关", "未找到", "没有找到", "查不到", "找不到",
    "未检索到", "没有检索到", "检索不到", "未搜索到", "没有搜索到", "未查询到", "查无",
    "不知道", "不包含", "没有关于", "没有足够", "并没有提到", "没有该", "无此",
]


def now_ts():
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def norm(text: str) -> str:
    """去掉空白、Markdown 行内代码/强调符号并转小写，避免「1999 元 / 1999元」「`3` 次 / 3次」这类格式差异。"""
    text = re.sub(r"[`*_~]", "", text or "")
    return re.sub(r"\s+", "", text).lower()


def refused(answer: str) -> bool:
    return any(m in (answer or "") for m in REFUSE_MARKERS)


def keywords_ok(answer: str, groups) -> bool:
    a = norm(answer)
    return all(any(norm(alt) in a for alt in group) for group in (groups or []))


def detect_docname_leaks(answer: str, doc_names) -> list:
    """答案正文里直接出现的知识库文档名（含不带 .md 后缀的标题），按文档名去重。"""
    ans = answer or ""
    hits = []
    for name in sorted(doc_names or [], key=len, reverse=True):
        base = name[:-3] if name.endswith(".md") else name
        if name in ans or (len(base) >= 4 and base in ans):
            hits.append(name)
    return sorted(set(hits))


# ---- 行内引用角标合规性（前端只认 Markdown 链接 [N](#cite-N)，且要求 N 与链接编号一致）----
CITE_CANON = re.compile(r"\[(\d+)\]\(#cite-(\d+)\)")
CITE_PLACEHOLDER = re.compile(r"\[N\]\(#cite-(\d+)\)", re.I)
CITE_PLAIN = re.compile(r"\[(\d+)\](?!\()")
CITE_LINK = re.compile(r"\[[^\]]*\]\(#cite-\d+\)")


def _strip_code_cite_spans(ans: str):
    """把行内代码里的引用标记拆出来（反引号包裹的 `[1](#cite-1)` 前端会渲染成代码而不是角标）。"""
    backtick = []

    def repl(m):
        span = m.group(0)
        if "(#cite-" in span:
            backtick.append(span)
            return ""
        return span

    stripped = re.sub(r"`[^`\n]*`", repl, ans)
    return stripped, backtick


def parse_inline_citations(answer: str):
    """返回 (模式, 明细)。模式用于提示词/前端渲染视角的合规性判断。"""
    ans = answer or ""
    visible, backtick_spans = _strip_code_cite_spans(ans)
    pairs = CITE_CANON.findall(visible)
    canonical = sum(1 for a, b in pairs if a == b)
    mismatch = sum(1 for a, b in pairs if a != b)
    placeholder = len(CITE_PLACEHOLDER.findall(visible))
    plain = len(CITE_PLAIN.findall(visible))
    backtick = len(backtick_spans)
    if placeholder and canonical:
        mode = "placeholder+canonical"
    elif placeholder:
        mode = "placeholder"
    elif backtick and canonical:
        mode = "canonical+backtick"
    elif backtick:
        mode = "backtick"
    elif canonical and plain:
        mode = "canonical+plain"
    elif canonical:
        mode = "canonical"
    elif plain:
        mode = "plain"
    elif mismatch:
        mode = "mismatch"
    else:
        mode = "none"
    return mode, {"canonical": canonical, "mismatch": mismatch, "placeholder": placeholder,
                  "plain": plain, "backtick": backtick}


def answer_units(answer: str):
    """把答案切成「正文单元」（句/列表项），每项带规范角标编号列表。"""
    tokens = []

    def protect(m):
        tokens.append(m.group(0))
        return f"\uE000{len(tokens) - 1}\uE001"

    protected = CITE_LINK.sub(protect, answer or "")
    lines = [ln.strip() for ln in protected.splitlines()]
    merged = []
    for ln in lines:
        if not ln:
            continue
        if re.fullmatch(r"(?:\uE000\d+\uE001)+", ln) and merged:
            merged[-1] += ln
        else:
            merged.append(ln)

    def merge_pieces(pieces):
        fixed = []
        for piece in pieces:
            s = piece.strip()
            if not s:
                continue
            # 句末角标被切到下一片段：把开头的纯角标片段并回上一句
            m = re.match(r"^((?:\uE000\d+\uE001)+)(.*)$", s, re.S)
            if m and fixed:
                fixed[-1] += m.group(1)
                if m.group(2).strip():
                    fixed.append(m.group(2))
            else:
                fixed.append(s)
        return fixed

    units = []
    for ln in merged:
        for raw in merge_pieces(re.split(r"(?<=[。！？!?;；])", ln)):
            raw = re.sub(r"^([-*•]\s+|\d+[.、)]\s*|#+\s*)", "", raw.strip())
            core = re.sub(r"[\uE000\uE001]", "", raw)
            core = re.sub(r"[#*_`>|:\-\s]", "", core)
            if len(core) < 6:
                continue
            restored = re.sub(r"\uE000(\d+)\uE001", lambda m: tokens[int(m.group(1))], raw)
            cites = []
            for a, b in CITE_CANON.findall(restored):
                if a == b and int(a) not in cites:
                    cites.append(int(a))
            clean = re.sub(r"\s+", " ", CITE_LINK.sub("", restored)).strip()
            units.append({"text": clean, "cites": cites})
    return units


def sentence_stats(answer: str):
    """统计「带规范角标的正文字句 / 全部正文字句」。"""
    units = answer_units(answer)
    return len(units), sum(1 for u in units if u["cites"])


class Api:
    def __init__(self, base: str, token: str = ""):
        self.base = base.rstrip("/")
        self.token = token

    def headers(self):
        return {"Authorization": self.token} if self.token else {}

    def _check(self, resp: requests.Response):
        resp.raise_for_status()
        obj = resp.json()
        if obj.get("code") not in ("0", 0):
            raise RuntimeError(f"API error: {obj.get('code')} {obj.get('message')}")
        return obj.get("data")

    def login(self, username: str, password: str):
        r = requests.post(f"{self.base}/auth/login", json={"username": username, "password": password}, timeout=20)
        data = self._check(r)
        self.token = data["token"]
        return self.token

    def get(self, path, params=None, timeout=30):
        r = requests.get(f"{self.base}{path}", params=params, headers=self.headers(), timeout=timeout)
        return self._check(r)

    def post(self, path, json_body=None, timeout=60, **kw):
        r = requests.post(f"{self.base}{path}", json=json_body, headers=self.headers(), timeout=timeout, **kw)
        return self._check(r)


# ---------------------------- 知识库准备 ----------------------------

def ensure_kb(api: Api, name: str, collection: str, embedding_model: str) -> str:
    data = api.get("/knowledge-base", {"current": 1, "size": 100})
    for rec in (data or {}).get("records", []):
        if rec.get("name") == name:
            print(f"[kb] reuse knowledge base: {name} (id={rec.get('id')})")
            return str(rec.get("id"))
    kb_id = api.post("/knowledge-base", {
        "name": name,
        "embeddingModel": embedding_model,
        "collectionName": collection,
    })
    print(f"[kb] created knowledge base: {name} (id={kb_id})")
    return str(kb_id)


def wait_doc_done(api: Api, doc_id: str, timeout_s: int = 240):
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout_s:
        doc = api.get(f"/knowledge-base/docs/{doc_id}")
        last = doc
        status = (doc or {}).get("status")
        if status == "success":
            return doc
        if status == "failed":
            raise RuntimeError(f"chunk failed for doc {doc_id}: {doc.get('errorMessage')}")
        time.sleep(2)
    raise RuntimeError(f"chunk timeout for doc {doc_id}, last status={last.get('status') if last else None}")


def ensure_docs(api: Api, kb_id: str, corpus_dir: Path, ingestion_spec: str = ""):
    data = api.get(f"/knowledge-base/{kb_id}/docs", {"current": 1, "size": 100})
    existing = {d.get("docName"): d for d in (data or {}).get("records", [])}
    files = sorted(p for p in corpus_dir.iterdir() if p.suffix.lower() in (".md", ".txt"))
    if not files:
        raise RuntimeError(f"no corpus files found in {corpus_dir}")
    for f in files:
        d = existing.get(f.name)
        doc_id = str(d.get("id")) if d else None
        if d and d.get("status") == "success":
            print(f"[doc] skip (already ingested): {f.name} id={doc_id} chunks={d.get('chunkCount')}")
            continue
        if doc_id is None:
            with open(f, "rb") as fh:
                form = {"sourceType": "file", "processMode": "chunk"}
                if ingestion_spec:
                    form["ingestionSpec"] = ingestion_spec
                r = requests.post(
                    f"{api.base}/knowledge-base/{kb_id}/docs/upload",
                    headers=api.headers(),
                    files={"file": (f.name, fh, "text/markdown")},
                    data=form,
                    timeout=60,
                )
            uploaded = api._check(r)
            doc_id = str(uploaded["id"])
            print(f"[doc] uploaded: {f.name} id={doc_id}")
        # 触发分块 + 向量化（对 failed 的文档也可重新触发）
        api.post(f"/knowledge-base/docs/{doc_id}/chunk")
        doc = wait_doc_done(api, doc_id)
        print(f"[doc] ingested: {f.name} chunkCount={doc.get('chunkCount')}")


# ---------------------------- 引用证据与 Groundedness ----------------------------
# groundedness 衡量「答案是否被引用文档支撑」：
#  1) 启发式：答案中的数字 token 是否出现在引用文档的 chunk 原文里（不考虑换算/计算，仅作参考）
#  2) LLM 裁判（--judge）：把问题 + 引用文档全文 + 答案交给 glm-4-flash，判断是否存在资料外事实

ZHIPU_CHAT_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
CITE_RE = re.compile(r"\[[^\]]*\]\(#cite-\d+\)|\[\d+\](?!\()")
LIST_NO_RE = re.compile(r"(?m)^\s*\d+[.、]\s*")
NUM_RE = re.compile(r"\d+(?:\.\d+)?")


def load_zhipu_key():
    key = os.environ.get("ZHIPU_API_KEY", "").strip()
    if key:
        return key
    env_file = BASE_DIR.parent / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line.startswith("ZHIPU_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise RuntimeError("ZHIPU_API_KEY not found (env or ragent-local/.env)")


def fetch_doc_chunk_map(api: Api, kb_id: str) -> dict:
    """docName -> 该文档所有启用 chunk 列表。

    证据池从「文档级（引用文档全部 chunk）」收紧为「引用片段级」：用 SSE sources 里的 excerpt
    （该文档最高分片段的原文前缀）在文档 chunk 列表里定位出被引用的那一条 chunk 作为证据；
    定位失败才回退整篇文档。比原文档级更严格（可能严于模型实际看到的 top-10 上下文，属于保守下界）。
    """
    docs = api.get(f"/knowledge-base/{kb_id}/docs", {"current": 1, "size": 200})
    out = {}
    for d in (docs or {}).get("records", []):
        name = d.get("docName")
        if not name:
            continue
        try:
            page = api.get(f"/knowledge-base/docs/{d.get('id')}/chunks", {"current": 1, "size": 500})
        except Exception:
            continue
        chunks = [c.get("content") or "" for c in (page or {}).get("records", []) if str(c.get("enabled", "1")) != "0"]
        out[name] = chunks
    return out


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def build_cited_evidence(sources, doc_chunks: dict):
    """按 sources 的 excerpt 定位被引用的 chunk，返回 (证据文本, 模式列表, 是否全部命中 chunk)。"""
    parts, modes, seen = [], [], set()
    for s in sources or []:
        name = s.get("docName")
        chunks = (doc_chunks or {}).get(name) or []
        if not chunks:
            continue
        excerpt = (s.get("excerpt") or "").strip().rstrip(".…").strip()
        probe = _squash(excerpt)[:60]
        matched = None
        if probe:
            for c in chunks:
                if probe in _squash(c):
                    matched = c
                    break
        if matched:
            modes.append("chunk")
            if matched not in seen:
                seen.add(matched)
                parts.append(matched)
        else:
            modes.append("doc")
            for c in chunks:
                if c not in seen:
                    seen.add(c)
                    parts.append(c)
    return "\n\n".join(parts), modes


def clean_answer(answer: str) -> str:
    text = CITE_RE.sub("", answer or "")
    text = LIST_NO_RE.sub("", text)
    return text


def numeric_grounded(answer: str, evidence: str):
    """返回 (数字 token 总数, 能在引用文档原文中找到的个数)；答案为纯文字时返回 (None, None)。"""
    ev = re.sub(r"[\s,，]", "", evidence or "")
    nums = NUM_RE.findall(clean_answer(answer))
    if not nums:
        return None, None
    hit = sum(1 for n in nums if n in ev)
    return len(nums), hit


def judge_groundedness(question: str, answer: str, evidence: str, model: str = "glm-4-flash", timeout: int = 90):
    key = load_zhipu_key()
    prompt = (
        "你是严格的 RAG 答案核查员。请判断【答案】中的事实性陈述是否都能由【资料】支撑。\n"
        "规则：\n"
        "- 允许同义改写、概括、单位/格式换算以及基于资料数字的简单计算（如差值），这类仍算有依据；\n"
        "- 若答案引入了资料中不存在的具体事实（数字、日期、名称、结论），判为不支持；\n"
        "- 「根据当前可用信息」「资料中提到」等措辞不算事实断言；\n"
        "- 只输出 JSON，不要多余文字：{\"supported\": true/false, \"reason\": \"不超过40字的中文理由\"}\n\n"
        f"【问题】{question}\n\n【资料】\n{evidence[:8000]}\n\n【答案】\n{answer}"
    )
    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
        "stream": False,
    }
    for attempt in range(2):
        try:
            r = requests.post(
                ZHIPU_CHAT_URL,
                json=body,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                timeout=timeout,
            )
            r.raise_for_status()
            obj = r.json()
            content = obj["choices"][0]["message"]["content"]
            m = re.search(r"\{.*\}", content, re.S)
            data = json.loads(m.group(0)) if m else {}
            if "supported" in data:
                return {"supported": bool(data["supported"]), "reason": str(data.get("reason", ""))[:120]}
        except Exception as exc:  # noqa: BLE001
            if attempt == 1:
                return {"supported": None, "reason": f"judge error: {exc}"[:120]}
            time.sleep(2)
    return {"supported": None, "reason": "judge parse error"}


def judge_citation_attribution(question: str, units, evidence_by_index: dict,
                               model: str = "glm-4-flash", timeout: int = 120):
    """逐句核查：每条主张是否被它引用的资料支撑。units: [{i, text, cites}]；返 {i: {supported, reason}}。"""
    key = load_zhipu_key()
    claim_lines = []
    for u in units:
        cite_txt = "".join(f"[{c}]" for c in u["cites"])
        claim_lines.append(f"{u['i']}. 主张：{u['text']}（引用资料：{cite_txt}）")
    ev_lines = []
    for idx in sorted({c for u in units for c in u["cites"]}):
        txt = (evidence_by_index.get(idx) or "").strip()
        ev_lines.append(f"【资料{idx}】\n{txt[:4000]}")
    prompt = (
        "你是严格的 RAG 引用归因核查员。下面每条「主张」标注了它引用的资料编号，"
        "请逐条判断该主张的关键事实是否都能由它所引用的【资料】支撑。\n"
        "规则：\n"
        "- 允许同义改写、概括、单位/格式换算以及基于资料数字的简单计算；\n"
        "- 若主张中的事实、数字或结论在它所引用的资料中找不到，或引用编号与该资料无关，判为不支持；\n"
        "- 「资料未提及…」「无法确认…」这类边界说明不是事实主张，不算不支持；\n"
        "- 只依据给定的【资料】判断，不要使用外部知识；\n"
        "- 只输出 JSON，不要多余文字：{\"results\":[{\"i\":1,\"supported\":true,\"reason\":\"不超过30字\"}]}\n\n"
        f"【问题】{question}\n\n【待核查主张】\n" + "\n".join(claim_lines)
        + "\n\n【引用资料】\n" + "\n\n".join(ev_lines)
    )
    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
        "stream": False,
    }
    for attempt in range(3):
        try:
            r = requests.post(
                ZHIPU_CHAT_URL,
                json=body,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                timeout=timeout,
            )
            r.raise_for_status()
            content = r.json()["choices"][0]["message"]["content"]
            m = re.search(r"\{.*\}", content, re.S)
            data = json.loads(m.group(0)) if m else {}
            by_i = {}
            for item in data.get("results") or []:
                try:
                    by_i[int(item.get("i"))] = {
                        "supported": bool(item.get("supported")),
                        "reason": str(item.get("reason", ""))[:100],
                    }
                except Exception:  # noqa: BLE001
                    continue
            if by_i:
                return by_i
        except Exception as exc:  # noqa: BLE001
            if attempt == 2:
                return {"error": str(exc)[:120]}
            time.sleep(3 * (attempt + 1))
    return {}


# ---------------------------- 对话与 SSE 解析 ----------------------------

def ask(api: Api, question: str, conversation_id: str = None, timeout: int = 240):
    params = {"question": question}
    if conversation_id:
        params["conversationId"] = conversation_id
    t0 = time.time()
    first_token = None
    answer_parts, reasoning_parts = [], []
    sources, conv_id, status, rejected = [], conversation_id, None, False
    context_chunks = []
    events = []

    r = requests.get(f"{api.base}/rag/v3/chat", params=params, headers=api.headers(), stream=True, timeout=(15, timeout))
    if r.status_code != 200:
        raise RuntimeError(f"chat http {r.status_code}: {r.text[:200]}")

    event = None
    for raw in r.iter_lines():
        if not raw:
            continue
        line = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
        if line.startswith("event:"):
            event = line[6:].strip()
            events.append(event)
            continue
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            obj = json.loads(payload)
        except Exception:
            continue
        if event == "meta":
            conv_id = obj.get("conversationId") or conv_id
        elif event == "message":
            t, d = obj.get("type"), obj.get("delta", "")
            if t == "response":
                if first_token is None:
                    first_token = time.time() - t0
                answer_parts.append(d)
            elif t == "reasoning":
                reasoning_parts.append(d)
        elif event == "finish":
            sources = obj.get("sources") or sources
            context_chunks = obj.get("contextChunks") or context_chunks
            status = obj.get("messageStatus") or status
        elif event == "reject":
            rejected = True
            answer_parts.append(obj.get("delta", ""))
        elif event == "cancel":
            answer_parts.append(obj.get("delta", ""))
    total = time.time() - t0
    r.close()
    return {
        "answer": "".join(answer_parts).strip(),
        "reasoning": "".join(reasoning_parts).strip(),
        "sources": sources or [],
        "contextChunks": context_chunks or [],
        "conversationId": conv_id,
        "messageStatus": status,
        "rejected": rejected,
        "first_token_s": round(first_token, 2) if first_token is not None else None,
        "total_s": round(total, 2),
        "events": events,
    }


def evaluate_item(api: Api, item: dict, doc_chunks: dict = None, judge: bool = False, judge_model: str = "glm-4-flash",
                  evidence_pool: str = "context", cite_audit: bool = False):
    turns = item.get("turns") or [item["question"]]
    conv = None
    last = None
    turn_logs = []
    for q in turns:
        last = ask(api, q, conversation_id=conv)
        conv = last.get("conversationId") or conv
        turn_logs.append({"question": q, "answer": last["answer"], "sources": [s.get("docName") for s in last["sources"]]})
        time.sleep(0.6)  # 给 @IdempotentSubmit 锁留一点释放时间

    answer = last["answer"]
    src_docs = sorted({s.get("docName") for s in last["sources"] if s.get("docName")})
    # sources 按该文档最高分片段降序排列：保留顺序做 Doc-level Rank / MRR 统计
    ordered_docs = []
    for s in last["sources"]:
        name = s.get("docName")
        if name and name not in ordered_docs:
            ordered_docs.append(name)
    expected_doc = item.get("expected_doc")
    # 同一事实在多篇文档中都有记载时，用 expected_docs 声明所有可接受来源
    acceptable = list(item.get("expected_docs") or ([expected_doc] if expected_doc else []))
    is_refuse = bool(item.get("refuse"))

    if is_refuse:
        ok = refused(answer)
        retrieval_hit = None
        expected_rank = None
        top1_hit = None
    else:
        ok = keywords_ok(answer, item.get("answer_keywords"))
        retrieval_hit = any(d in src_docs for d in acceptable) if acceptable else None
        ranks = [ordered_docs.index(d) + 1 for d in acceptable if d in ordered_docs]
        expected_rank = min(ranks) if ranks else None
        top1_hit = (ordered_docs[0] in acceptable) if acceptable and ordered_docs else None

    # ---- groundedness：只对非拒答题 ----
    # 证据池三种口径：
    #  context（默认）：finish 事件 contextChunks 回传的实际进入模型的全部 chunk（上游补丁），最贴近真实上下文；
    #                   旧后端 finish 无该字段时自动回退 doc
    #  doc：引用文档全部启用 chunk。偏宽松，但不会因为「引用了同文档另一段」而误判（实验记录见 README）
    #  cited_chunk：用 SSE excerpt 定位单条 chunk，更严格；但 excerpt 只是该文档最高分片段，模型可能用了同文档另一段，p01 已证明会假阴性
    numeric_total = numeric_hit = None
    judge_supported = judge_reason = None
    evidence_modes = []
    if not is_refuse and doc_chunks is not None and src_docs:
        ctx_chunks = last.get("contextChunks") or []
        if evidence_pool == "context" and ctx_chunks:
            texts = []
            seen = set()
            for c in ctx_chunks:
                t = (c.get("text") or "").strip()
                if t and t not in seen:
                    seen.add(t)
                    texts.append(t)
            evidence = "\n\n".join(texts)
            evidence_modes = ["context"] * len(texts)
        elif evidence_pool == "cited_chunk":
            evidence, evidence_modes = build_cited_evidence(last.get("sources"), doc_chunks)
        else:
            evidence = "\n\n".join("\n".join(doc_chunks.get(d, [])) for d in src_docs if doc_chunks.get(d))
            evidence_modes = ["doc"] * len(src_docs)
        if evidence:
            numeric_total, numeric_hit = numeric_grounded(answer, evidence)
            if judge:
                j = judge_groundedness(" -> ".join(turns), answer, evidence, model=judge_model)
                judge_supported, judge_reason = j.get("supported"), j.get("reason")
                time.sleep(0.3)

    if is_refuse:
        inline_mode, inline_detail, sent_total, sent_cited = None, None, None, None
        doc_leaks = []
    else:
        inline_mode, inline_detail = parse_inline_citations(answer)
        sent_total, sent_cited = sentence_stats(answer)
        doc_leaks = detect_docname_leaks(answer, doc_chunks.keys()) if doc_chunks else []

    # ---- 逐句引用归因（可选 --cite-audit）：被引资料是否真的支撑该句 ----
    # 边界说明（「资料未提及…」「无法确认…」）不是事实主张，不参与归因核查
    boundary_re = re.compile(r"未提及|没有提及|未提到|没有提到|未明确|没有明确|无法确认|无法确定|无法判断|无法提供|无法回答|资料不足|信息不足|没有足够")
    cite_audit_detail = None
    if cite_audit and not is_refuse:
        units = answer_units(answer)
        cited_units = [u for u in units if u["cites"] and not boundary_re.search(u["text"])]
        if cited_units:
            idx_to_doc = {}
            for s in last.get("sources") or []:
                try:
                    idx_to_doc[int(s.get("index"))] = s.get("docName")
                except (TypeError, ValueError):
                    continue
            ctx_by_doc = {}
            for c in last.get("contextChunks") or []:
                dn = c.get("docName")
                t = (c.get("text") or "").strip()
                if dn and t:
                    arr = ctx_by_doc.setdefault(dn, [])
                    if t not in arr:
                        arr.append(t)
            ev_by_idx = {}
            for idx, dn in idx_to_doc.items():
                texts = ctx_by_doc.get(dn) or ((doc_chunks or {}).get(dn) or [])
                if texts:
                    ev_by_idx[idx] = "\n\n".join(texts)[:6000]
            payload = [{"i": i + 1, "text": u["text"], "cites": u["cites"]}
                       for i, u in enumerate(cited_units[:12])]
            verdicts = judge_citation_attribution(" -> ".join(turns), payload, ev_by_idx, model=judge_model)
            details = []
            supported = judged = 0
            for p in payload:
                v = verdicts.get(p["i"]) if isinstance(verdicts, dict) else None
                sup = None if not v else v.get("supported")
                if sup is True:
                    supported += 1
                if sup is not None:
                    judged += 1
                details.append({"sentence": p["text"], "cites": p["cites"], "supported": sup,
                                "reason": (v or {}).get("reason", "") if isinstance(v, dict) else ""})
            cite_audit_detail = {"total": len(units), "cited": len(cited_units), "audited": len(payload),
                                 "judged": judged, "supported": supported, "details": details}
        else:
            cite_audit_detail = {"total": len(units), "cited": 0, "audited": 0, "judged": 0,
                                 "supported": 0, "details": []}
        time.sleep(0.3)

    return {
        "id": item["id"],
        "type": item.get("type"),
        "question": " -> ".join(turns),
        "answer": answer,
        "expected_doc": expected_doc,
        "expected_docs": acceptable or None,
        "source_docs": src_docs,
        "ordered_source_docs": ordered_docs,
        "retrieval_hit": retrieval_hit,
        "expected_rank": expected_rank,
        "top1_hit": top1_hit,
        "refused": refused(answer),
        "ok": bool(ok),
        "numeric_total": numeric_total,
        "numeric_grounded": numeric_hit,
        "evidence_modes": evidence_modes,
        "judge_supported": judge_supported,
        "judge_reason": judge_reason,
        "inline_citation_mode": inline_mode,
        "inline_citation": inline_detail,
        "sentence_total": sent_total,
        "sentence_cited": sent_cited,
        "docname_leaks": doc_leaks,
        "cite_audit": cite_audit_detail,
        "messageStatus": last.get("messageStatus"),
        "rejected": last.get("rejected"),
        "latency_s": last.get("total_s"),
        "first_token_s": last.get("first_token_s"),
        "turns": turn_logs if len(turn_logs) > 1 else None,
    }


def pct(a, b):
    return round(100.0 * a / b, 1) if b else 0.0


def summarize(results):
    total = len(results)
    correct = sum(1 for r in results if r["ok"])
    non_refuse = [r for r in results if r["type"] != "refuse"]
    refuse_items = [r for r in results if r["type"] == "refuse"]
    hit_items = [r for r in non_refuse if r["retrieval_hit"] is not None]
    hits = sum(1 for r in hit_items if r["retrieval_hit"])
    top1 = [r for r in hit_items if r.get("top1_hit") is not None]
    mrr = round(sum((1.0 / r["expected_rank"]) if r.get("expected_rank") else 0.0 for r in hit_items) / len(hit_items), 4) if hit_items else None
    cites = sum(1 for r in non_refuse if r["source_docs"])
    lat = sorted(r["latency_s"] for r in results if r["latency_s"] is not None)
    ft = [r["first_token_s"] for r in results if r["first_token_s"] is not None]
    p95 = lat[min(len(lat) - 1, int(round(0.95 * (len(lat) - 1))))] if lat else None
    num_total = sum(r.get("numeric_total") or 0 for r in results if not r.get("refused"))
    num_grounded = sum(r.get("numeric_grounded") or 0 for r in results if not r.get("refused"))
    num_unsupported = [r["id"] for r in results if r.get("numeric_total") and (r.get("numeric_grounded") or 0) < r["numeric_total"]]
    judged = [r for r in results if r.get("judge_supported") is not None]
    judge_ok = sum(1 for r in judged if r.get("judge_supported"))
    cite_items = [r for r in non_refuse if r.get("inline_citation_mode")]
    cite_ok_ids = []
    for r in cite_items:
        detail = r.get("inline_citation") or {}
        if (detail.get("canonical") or 0) >= 1 and not detail.get("placeholder") \
                and not detail.get("backtick") and not detail.get("mismatch"):
            cite_ok_ids.append(r["id"])
    cite_placeholder_ids = [r["id"] for r in cite_items
                            if (r.get("inline_citation") or {}).get("placeholder")]
    cite_backtick_ids = [r["id"] for r in cite_items
                         if (r.get("inline_citation") or {}).get("backtick")]
    cite_plain_ids = [r["id"] for r in cite_items if r["inline_citation_mode"] == "plain"]
    cite_missing_ids = [r["id"] for r in cite_items if r["inline_citation_mode"] == "none"]
    sent_total = sum(r.get("sentence_total") or 0 for r in cite_items)
    sent_cited = sum(r.get("sentence_cited") or 0 for r in cite_items)
    leak_items = [r for r in non_refuse if r.get("docname_leaks")]
    audit_items = [r for r in non_refuse if r.get("cite_audit")]
    audit_total = sum((r.get("cite_audit") or {}).get("judged") or 0 for r in audit_items)
    audit_supported = sum((r.get("cite_audit") or {}).get("supported") or 0 for r in audit_items)
    audit_unsupported_ids = []
    for r in audit_items:
        a = r.get("cite_audit") or {}
        if a.get("judged") and (a.get("supported") or 0) < a.get("judged"):
            audit_unsupported_ids.append(r["id"])
    return {
        "total": total,
        "correct": correct,
        "accuracy": pct(correct, total),
        "answer_total": len(non_refuse),
        "answer_correct": sum(1 for r in non_refuse if r["ok"]),
        "answer_accuracy": pct(sum(1 for r in non_refuse if r["ok"]), len(non_refuse)),
        "retrieval_total": len(hit_items),
        "retrieval_hit": hits,
        "retrieval_hit_rate": pct(hits, len(hit_items)),
        "top1_doc_hit": sum(1 for r in top1 if r["top1_hit"]),
        "top1_doc_accuracy": pct(sum(1 for r in top1 if r["top1_hit"]), len(top1)),
        "doc_mrr": mrr,
        "avg_source_docs": round(sum(len(r["source_docs"]) for r in non_refuse) / len(non_refuse), 1) if non_refuse else None,
        "citation_rate": pct(cites, len(non_refuse)),
        "refuse_total": len(refuse_items),
        "refuse_correct": sum(1 for r in refuse_items if r["ok"]),
        "refusal_accuracy": pct(sum(1 for r in refuse_items if r["ok"]), len(refuse_items)),
        "numeric_total_tokens": num_total,
        "numeric_grounded_tokens": num_grounded,
        "numeric_support_rate": round(100.0 * num_grounded / num_total, 1) if num_total else None,
        "numeric_unsupported_ids": num_unsupported,
        "evidence_chunk_items": sum(1 for r in results if r.get("evidence_modes") and all(m == "chunk" for m in r["evidence_modes"])),
        "evidence_context_items": sum(1 for r in results if r.get("evidence_modes") and all(m == "context" for m in r["evidence_modes"])),
        "evidence_doc_fallback_ids": [r["id"] for r in results if r.get("evidence_modes") and any(m not in ("chunk", "context") for m in r["evidence_modes"])],
        "judge_total": len(judged),
        "judge_supported": judge_ok,
        "judge_supported_rate": round(100.0 * judge_ok / len(judged), 1) if judged else None,
        "judge_unsupported_ids": [r["id"] for r in judged if not r.get("judge_supported")],
        "inline_citation_total": len(cite_items),
        "inline_citation_ok": len(cite_ok_ids),
        "inline_citation_rate": pct(len(cite_ok_ids), len(cite_items)),
        "inline_citation_placeholder_ids": cite_placeholder_ids,
        "inline_citation_backtick_ids": cite_backtick_ids,
        "inline_citation_plain_only_ids": cite_plain_ids,
        "inline_citation_missing_ids": cite_missing_ids,
        "sentence_total": sent_total,
        "sentence_cited": sent_cited,
        "sentence_citation_rate": pct(sent_cited, sent_total),
        "docname_clean": len(non_refuse) - len(leak_items),
        "docname_clean_rate": pct(len(non_refuse) - len(leak_items), len(non_refuse)),
        "docname_leak_ids": [r["id"] for r in leak_items],
        "cite_audit_total": audit_total,
        "cite_audit_supported": audit_supported,
        "cite_audit_support_rate": round(100.0 * audit_supported / audit_total, 1) if audit_total else None,
        "cite_audit_unsupported_ids": audit_unsupported_ids,
        "avg_latency_s": round(sum(lat) / len(lat), 2) if lat else None,
        "p95_latency_s": round(p95, 2) if p95 is not None else None,
        "avg_first_token_s": round(sum(ft) / len(ft), 2) if ft else None,
    }


def write_report(results, summary, out_dir: Path, meta: dict):
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = now_ts()
    tag = meta.get("tag") or ""
    prefix = f"eval-{tag}-" if tag else "eval-"
    json_path = out_dir / f"{prefix}{ts}.json"
    md_path = out_dir / f"{prefix}{ts}.md"
    json_path.write_text(json.dumps({"meta": meta, "summary": summary, "details": results}, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        f"# ragent 评测报告（{ts}）{' · ' + tag if tag else ''}",
        "",
        f"- 评测集：{meta.get('eval_set')}，共 {summary['total']} 条",
        f"- 知识库：{meta.get('kb_name')} (id={meta.get('kb_id')})，Embedding 模型：{meta.get('embedding_model')}",
        f"- 分块：{meta.get('ingestion_spec') or '默认'}；Rerank：{tag or '未标注'}",
        "",
        "## 汇总",
        "",
        "| 指标 | 数值 |",
        "|---|---|",
        f"| 总正确率 | {summary['accuracy']}%（{summary['correct']}/{summary['total']}） |",
        f"| 答案准确率（非拒答） | {summary['answer_accuracy']}%（{summary['answer_correct']}/{summary['answer_total']}） |",
        f"| 检索命中率（expected_doc 出现在引用中） | {summary['retrieval_hit_rate']}%（{summary['retrieval_hit']}/{summary['retrieval_total']}） |",
        f"| Top1 文档准确率（首个引用文档即 expected_doc） | {summary['top1_doc_accuracy']}%（{summary['top1_doc_hit']}/{summary['retrieval_total']}） |",
        f"| 文档级 MRR | {summary['doc_mrr']} |",
        f"| 平均引用文档数 | {summary['avg_source_docs']} |",
        f"| 引用率（有 sources） | {summary['citation_rate']}% |",
        f"| 行内角标合规率（规范 `[N](#cite-N)`，前端可渲染） | " + (
            f"{summary['inline_citation_rate']}%（{summary['inline_citation_ok']}/{summary['inline_citation_total']}；"
            f"N 占位 {len(summary.get('inline_citation_placeholder_ids') or [])}、"
            f"反引号 {len(summary.get('inline_citation_backtick_ids') or [])}、"
            f"纯文本 {len(summary.get('inline_citation_plain_only_ids') or [])}、"
            f"无角标 {len(summary.get('inline_citation_missing_ids') or [])}） |"
            if summary.get("inline_citation_total") else "- |"),
        f"| 正文不报文档名（未出现文档标题/文件名） | {summary.get('docname_clean_rate')}%（{summary.get('docname_clean')}/{summary['answer_total']}；泄露 {len(summary.get('docname_leak_ids') or [])} 题） |",
        f"| 句子级角标覆盖率（带规范角标的正文字句） | " + (
            f"{summary.get('sentence_citation_rate')}%（{summary.get('sentence_cited')}/{summary.get('sentence_total')}） |"
            if summary.get("sentence_total") is not None else "- |"),
        f"| 逐句引用归因支持率（被引资料是否支撑该句，`--cite-audit`） | " + (
            f"{summary.get('cite_audit_support_rate')}%（{summary.get('cite_audit_supported')}/{summary.get('cite_audit_total')}；"
            f"有不支持句的题：{', '.join(summary.get('cite_audit_unsupported_ids') or []) or '无'}） |"
            if summary.get("cite_audit_total") else "- |"),
        f"| 拒答正确率 | {summary['refusal_accuracy']}%（{summary['refuse_correct']}/{summary['refuse_total']}） |",
        f"| 数字事实可溯源率（启发式，参考答案数字在引用文档原文出现） | " + (
            f"{summary['numeric_support_rate']}%（{summary['numeric_grounded_tokens']}/{summary['numeric_total_tokens']}） |"
            if summary.get("numeric_support_rate") is not None else "- |"),
        f"| 数字未完全溯源题目（含计算/换算，仅作线索） | {', '.join(summary.get('numeric_unsupported_ids') or []) or '-'} |",
        f"| LLM 裁判支持率（答案均有引用资料支撑） | " + (
            f"{summary['judge_supported_rate']}%（{summary['judge_supported']}/{summary['judge_total']}） |"
            if summary.get("judge_supported_rate") is not None else "未启用 `--judge` |"),
        f"| 裁判判为不支持的题目 | {', '.join(summary.get('judge_unsupported_ids') or []) or '-'} |",
        f"| 平均耗时 | {summary['avg_latency_s']} s |",
        f"| P95 耗时 | {summary['p95_latency_s']} s |",
        f"| 平均首字耗时 | {summary['avg_first_token_s']} s |",
        "",
        "## 明细",
        "",
        "| ID | 类型 | 结果 | 检索命中 | 文档排名 | 数字支持 | 行内角标 | 裁判 | 引用文档（按相关度） | 耗时(s) | 问题 | 回答摘要 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        ans = (r["answer"] or "").replace("\n", " ").replace("|", "/")[:80]
        q = (r["question"] or "").replace("|", "/")[:50]
        hit = "-" if r["retrieval_hit"] is None else ("Y" if r["retrieval_hit"] else "N")
        rank = r.get("expected_rank")
        rank_text = "-" if rank is None else str(rank)
        num_text = "-" if r.get("numeric_total") is None else f"{r.get('numeric_grounded')}/{r['numeric_total']}"
        js = r.get("judge_supported")
        judge_text = "-" if js is None else ("支持" if js else "不支持:" + (r.get("judge_reason") or "").replace("|", "/")[:30])
        ordered = r.get("ordered_source_docs") or r.get("source_docs") or []
        cite_mode = r.get("inline_citation_mode")
        cite_cell = "-" if cite_mode is None else cite_mode
        lines.append(
            f"| {r['id']} | {r['type']} | {'PASS' if r['ok'] else 'FAIL'} | {hit} | {rank_text} | {num_text} | {cite_cell} | {judge_text} | {', '.join(ordered[:5]) or '-'} | {r['latency_s']} | {q} | {ans} |"
        )
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, md_path


def main():
    ap = argparse.ArgumentParser(description="ragent RAG evaluation runner")
    ap.add_argument("--api", default="http://127.0.0.1:9090/api/ragent")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default="admin")
    ap.add_argument("--kb-name", default="eval_kb_v3")
    ap.add_argument("--collection", default="kb_eval_v3")
    ap.add_argument("--embedding-model", default="qwen3-emb-local", help="必须是 embedding 候选 id，不是模型名")
    ap.add_argument("--kb-id", default="", help="指定已有知识库 id（跳过按名称查找/创建）")
    ap.add_argument("--max-chars", type=int, default=180, help="分块块大小（字符），随上传 ingestionSpec 下发")
    ap.add_argument("--overlap-chars", type=int, default=30, help="分块重叠（字符）")
    ap.add_argument("--rows-per-chunk", type=int, default=50, help="表格每块最大行数")
    ap.add_argument("--tag", default="", help="本次运行的标签（如 local-rerank / noop-rerank），写入报告文件名与 meta")
    ap.add_argument("--corpus", default=str(DEFAULT_CORPUS))
    ap.add_argument("--eval-set", default=str(DEFAULT_EVAL_SET))
    ap.add_argument("--report-dir", default=str(DEFAULT_REPORT_DIR))
    ap.add_argument("--skip-ingest", action="store_true", help="跳过上传/分块，直接用已有知识库提问")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 条（调试用）")
    ap.add_argument("--ids", default="", help="只跑指定 id，逗号分隔，如 s01,t01,r01")
    ap.add_argument("--smoke", action="store_true",
                    help="发版冒烟：等价于 --ids " + ",".join(SMOKE_IDS) + " 且启用 --fail-on-error")
    ap.add_argument("--fail-on-error", action="store_true", help="有任何一题未通过时退出码 1（用于发版/门禁）")
    ap.add_argument("--judge", action="store_true", help="用 LLM 裁判判断答案是否被引用文档支撑（groundedness）")
    ap.add_argument("--judge-model", default="glm-4-flash", help="裁判模型（默认智谱免费档 glm-4-flash）")
    ap.add_argument("--evidence-pool", choices=["context", "doc", "cited_chunk"], default="context",
                    help="groundedness 证据池口径：context=finish.contextChunks 实际上下文（默认，旧后端回退 doc）；doc=引用文档全部 chunk；cited_chunk=按 excerpt 定位单条 chunk")
    ap.add_argument("--cite-audit", action="store_true",
                    help="逐句核查行内引用：带规范角标的每个正文句是否被它所引用的资料支撑（逐题一次 LLM 调用）")
    args = ap.parse_args()
    ingestion_spec = json.dumps({
        "maxChars": args.max_chars,
        "overlapChars": args.overlap_chars,
        "rowsPerChunk": args.rows_per_chunk,
    }, ensure_ascii=False)

    items = [json.loads(line) for line in Path(args.eval_set).read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.smoke:
        args.ids = ",".join(SMOKE_IDS)
        args.fail_on_error = True
    if args.ids:
        wanted = {x.strip() for x in args.ids.split(",") if x.strip()}
        items = [it for it in items if it["id"] in wanted]
    if args.limit:
        items = items[: args.limit]
    if not items:
        print("no eval items selected")
        return 1

    api = Api(args.api)
    api.login(args.user, args.password)
    print(f"[api] logged in as {args.user} ({args.api})")

    if args.kb_id:
        kb_id = args.kb_id
    else:
        kb_id = ensure_kb(api, args.kb_name, args.collection, args.embedding_model)
    if not args.skip_ingest:
        ensure_docs(api, kb_id, Path(args.corpus), ingestion_spec)

    doc_chunks = fetch_doc_chunk_map(api, kb_id)
    print(f"[grounded] loaded chunk texts for {len(doc_chunks)} docs")

    results = []
    for idx, item in enumerate(items, 1):
        try:
            res = evaluate_item(api, item, doc_chunks=doc_chunks, judge=args.judge, judge_model=args.judge_model,
                                evidence_pool=args.evidence_pool, cite_audit=args.cite_audit)
        except Exception as exc:  # noqa: BLE001
            res = {
                "id": item["id"], "type": item.get("type"),
                "question": item.get("question") or " -> ".join(item.get("turns", [])),
                "answer": "", "expected_doc": item.get("expected_doc"), "source_docs": [],
                "retrieval_hit": False if item.get("expected_doc") else None,
                "refused": False, "ok": False, "numeric_total": None, "numeric_grounded": None,
                "judge_supported": None, "judge_reason": None,
                "messageStatus": None, "rejected": None,
                "latency_s": None, "first_token_s": None, "turns": None, "error": str(exc),
            }
        results.append(res)
        ans = (res["answer"] or "").replace("\n", " ")[:70]
        print(f"[{idx}/{len(items)}] {res['id']:<4} {res['type']:<10} {'PASS' if res['ok'] else 'FAIL'}  "
              f"hit={'-' if res['retrieval_hit'] is None else ('Y' if res['retrieval_hit'] else 'N')}  "
              f"src={','.join(res['source_docs']) or '-'}  t={res['latency_s']}s | {ans}")
        if res.get("error"):
            print(f"        ERROR: {res['error']}")

    summary = summarize(results)
    meta = {
        "eval_set": str(args.eval_set),
        "api": args.api,
        "kb_name": args.kb_name,
        "kb_id": kb_id,
        "embedding_model": args.embedding_model,
        "ingestion_spec": ingestion_spec,
        "tag": args.tag,
        "evidence_pool": args.evidence_pool,
        "judge": args.judge,
        "judge_model": args.judge_model if args.judge else None,
        "cite_audit": args.cite_audit,
    }
    json_path, md_path = write_report(results, summary, Path(args.report_dir), meta)

    print("\n========== SUMMARY ==========")
    print(f"accuracy            : {summary['accuracy']}% ({summary['correct']}/{summary['total']})")
    print(f"answer accuracy     : {summary['answer_accuracy']}% ({summary['answer_correct']}/{summary['answer_total']})")
    print(f"retrieval hit rate  : {summary['retrieval_hit_rate']}% ({summary['retrieval_hit']}/{summary['retrieval_total']})")
    print(f"top1 doc accuracy   : {summary['top1_doc_accuracy']}% ({summary['top1_doc_hit']}/{summary['retrieval_total']}), MRR={summary['doc_mrr']}, avg docs={summary['avg_source_docs']}")
    print(f"citation rate       : {summary['citation_rate']}%")
    if summary.get("inline_citation_total"):
        print(f"docname clean       : {summary.get('docname_clean_rate')}% ({summary.get('docname_clean')}/{summary['answer_total']}), leaks={len(summary.get('docname_leak_ids') or [])}")
        print(f"inline citation     : {summary['inline_citation_rate']}% ({summary['inline_citation_ok']}/{summary['inline_citation_total']}), "
              f"placeholder={len(summary.get('inline_citation_placeholder_ids') or [])}, "
              f"backtick={len(summary.get('inline_citation_backtick_ids') or [])}, "
              f"plain={len(summary.get('inline_citation_plain_only_ids') or [])}, "
              f"missing={len(summary.get('inline_citation_missing_ids') or [])}, "
              f"sentence={summary.get('sentence_citation_rate')}% ({summary.get('sentence_cited')}/{summary.get('sentence_total')})")
    if summary.get("cite_audit_total"):
        print(f"cite attribution    : {summary.get('cite_audit_support_rate')}% ({summary.get('cite_audit_supported')}/{summary.get('cite_audit_total')}), "
              f"unsupported ids: {summary.get('cite_audit_unsupported_ids')}")
    print(f"refusal accuracy    : {summary['refusal_accuracy']}% ({summary['refuse_correct']}/{summary['refuse_total']})")
    print(f"numeric support     : {summary['numeric_support_rate']}% ({summary['numeric_grounded_tokens']}/{summary['numeric_total_tokens']}), unsupported: {summary['numeric_unsupported_ids']}")
    if summary["judge_total"]:
        print(f"judge supported     : {summary['judge_supported_rate']}% ({summary['judge_supported']}/{summary['judge_total']}), unsupported: {summary['judge_unsupported_ids']}")
    else:
        print("judge supported     : not enabled (--judge)")
    print(f"avg latency         : {summary['avg_latency_s']} s, P95: {summary['p95_latency_s']} s, avg first token: {summary['avg_first_token_s']} s")
    print(f"report json         : {json_path}")
    print(f"report md           : {md_path}")
    failed_ids = [r["id"] for r in results if not r.get("ok")]
    if args.fail_on_error:
        if failed_ids:
            print(f"GATE: FAIL（{len(failed_ids)} 题未通过：{', '.join(failed_ids)}）")
            return 1
        print(f"GATE: PASS（{len(results)}/{len(results)} 题通过）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
