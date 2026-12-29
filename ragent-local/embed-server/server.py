"""本地免费 Retrieval 服务（OpenAI / Jina 兼容），供 ragent 后端以 provider=ollama 调用。

接口：
  POST /v1/embeddings  —— Qwen/Qwen3-Embedding-0.6B（fastembed onnx 量化版），1024 维
  POST /v1/rerank      —— BAAI/bge-reranker-v2-m3-int8（fastembed CrossEncoder，sigmoid 归一化）
  GET  /health、/v1/models

全程 CPU 运行、无需 API Key；模型首次运行时下载到 embed-server/models（可用 HF_ENDPOINT 指定镜像）。
启动：.venv/Scripts/python.exe server.py   （默认监听 127.0.0.1:11434）
环境变量：EMBED_PORT / EMBED_MODEL / RERANK_MODEL / RERANK_PREWARM / FASTEMBED_CACHE_PATH / HF_ENDPOINT
         RERANK_PROVIDER（auto/cuda/cpu，默认 auto：有 CUDA EP 走 GPU）/ RERANK_FP16（auto/1/0）/ RERANK_THREADS / RERANK_BATCH_SIZE
"""
import contextlib
import glob
import json
import os
import sysconfig
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_NAME = os.environ.get("EMBED_MODEL", "Qwen/Qwen3-Embedding-0.6B-Q")
RERANK_MODEL = os.environ.get("RERANK_MODEL", "BAAI/bge-reranker-v2-m3-int8")
# 重排批大小：fastembed 默认 64（按 token 数排序后整批补齐到最长序列）。
# 试过 8 + 24 线程：单条查询 rerank 略快，但分批改变了量化模型的数值，f07 正确分块精排分从 0.13 掉到 0.1 证据闸门以下被拒答，
# 且 115 题平均延迟 7.21→8.26s（尾部抖动更大），已回退 64。此开关仅保留作实验用，不要期望是免费的加速
RERANK_BATCH_SIZE = int(os.environ.get("RERANK_BATCH_SIZE", "64"))
# 精排并发：原实现用一把全局锁把所有 rerank 串行化。实测（40 候选、并发 20）：
#   串行(1) avg 1.94s / P95 3.49s；并发 2 → 1.70s / 3.05s；并发 4 → 1.87s / 3.09s；
#   不限制并发 → 27.5s（同一 CUDA session 并发 run 严重争用，性能雪崩）。
# 所以不是"去掉锁就快"：ONNX Runtime CUDA 单 session 本身不擅长并发，需要小并发闸门。
# auto = CUDA 下限制 2、CPU 下保持 1（串行，避免 24 线程×N 过订阅）；也可用环境变量显式指定整数。
RERANK_MAX_CONCURRENCY = os.environ.get("RERANK_MAX_CONCURRENCY", "auto").strip().lower()
CACHE_DIR = os.environ.get("FASTEMBED_CACHE_PATH", os.path.join(BASE_DIR, "models"))
PORT = int(os.environ.get("EMBED_PORT", "11434"))
HOST = os.environ.get("EMBED_HOST", "127.0.0.1")

# 精排推理后端：auto=有 CUDAExecutionProvider 就上 GPU，否则 CPU；可显式指定 cuda / cpu。
# 注意：int8 量化模型在 CUDA/DirectML 下大量量化算子回退 CPU 并产生数百次 Memcpy，实测只快约 10%（几乎没用）；
# GPU 上必须配 fp16 模型（models/rerank-fp16），40 条候选单次精排 1.3~1.9s → 0.10~0.15s。
RERANK_PROVIDER = os.environ.get("RERANK_PROVIDER", "auto").strip().lower()
# auto：走 GPU 且 models/rerank-fp16 已准备时启用 fp16；1/0 强制开关
RERANK_FP16 = os.environ.get("RERANK_FP16", "auto").strip().lower()
RERANK_FP16_DIR = os.path.join(CACHE_DIR, "rerank-fp16")


def _setup_gpu_dll_paths():
    """Windows 下 nvidia-* 轮的 DLL 在 site-packages/nvidia/<pkg>/bin（或 bin/x86_64），加载 ORT 前要加入 DLL 搜索路径。"""
    if os.name != "nt":
        return
    site_packages = sysconfig.get_paths()["purelib"]
    dll_dirs = []
    for pattern in ("nvidia/*/bin", "nvidia/*/bin/x86_64", "nvidia/*/lib", "nvidia/*/lib/x64"):
        dll_dirs.extend(glob.glob(os.path.join(site_packages, pattern)))
    for d in dll_dirs:
        if os.path.isdir(d):
            os.add_dll_directory(d)
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")


def _select_rerank_providers():
    if RERANK_PROVIDER == "cpu":
        return None
    try:
        import onnxruntime as ort
        available = ort.get_available_providers()
    except Exception:  # noqa: BLE001
        return None
    if "CUDAExecutionProvider" in available and RERANK_PROVIDER in ("auto", "cuda"):
        return ["CUDAExecutionProvider", "CPUExecutionProvider"]
    if RERANK_PROVIDER == "cuda":
        print("[rerank] CUDAExecutionProvider unavailable, falling back to CPU", flush=True)
    return None


_setup_gpu_dll_paths()

from fastembed import TextEmbedding  # noqa: E402
from fastembed.rerank.cross_encoder import TextCrossEncoder  # noqa: E402

_model = None
_reranker = None
_rerank_status = {"backend": None, "file": None}
_model_lock = threading.Lock()
_rerank_model_lock = threading.Lock()
_embed_lock = threading.Lock()
_rerank_sem = None
_rerank_sem_lock = threading.Lock()


def _rerank_slot():
    """返回 rerank 并发闸门（auto 时 CUDA 不限并发、CPU 串行）。"""
    global _rerank_sem
    if RERANK_MAX_CONCURRENCY in ("auto", ""):
        limit = 2 if _rerank_status.get("backend") == "CUDA" else 1
    else:
        limit = int(RERANK_MAX_CONCURRENCY)
    if limit <= 0:
        return contextlib.nullcontext()
    if _rerank_sem is None:
        with _rerank_sem_lock:
            if _rerank_sem is None:
                _rerank_sem = threading.Semaphore(limit)
    return _rerank_sem


def get_model():
    global _model
    if _model is None:
        with _model_lock:
            if _model is None:
                print(f"[embed] loading {MODEL_NAME} (cache={CACHE_DIR}) ...", flush=True)
                t0 = time.time()
                _model = TextEmbedding(model_name=MODEL_NAME, cache_dir=CACHE_DIR)
                print(f"[embed] model ready in {time.time() - t0:.1f}s", flush=True)
    return _model


def get_reranker():
    global _reranker
    if _reranker is None:
        with _rerank_model_lock:
            if _reranker is None:
                print(f"[rerank] loading {RERANK_MODEL} (cache={CACHE_DIR}) ...", flush=True)
                t0 = time.time()
                # CPU 推理线程数：默认 min(24, 核数)。实测 16→24 线程单次精排约快 5%~10%（40 候选 3 条查询中位合计 4.99→4.64s），
                # 32 线程反而因调度开销更慢（20 docs 1.93s vs 0.98s）；线程数不影响分数，只影响速度
                threads = int(os.environ.get("RERANK_THREADS", max(1, min(24, os.cpu_count() or 4))))
                threads = max(1, threads)
                providers = _select_rerank_providers()
                encoder_kwargs = {"providers": providers} if providers else {}
                model_tag = "int8"
                if providers and RERANK_FP16 not in ("0", "false", "no"):
                    fp16_model = os.path.join(RERANK_FP16_DIR, "onnx", "model_int8.onnx")
                    if os.path.exists(fp16_model):
                        encoder_kwargs["specific_model_path"] = RERANK_FP16_DIR
                        model_tag = "fp16"
                    elif RERANK_FP16 in ("1", "true", "yes"):
                        print("[rerank] RERANK_FP16=1 but models/rerank-fp16 not found, using int8", flush=True)
                _reranker = TextCrossEncoder(model_name=RERANK_MODEL, cache_dir=CACHE_DIR, threads=threads, **encoder_kwargs)
                backend = "CUDA" if providers else "CPU"
                _rerank_status.update(backend=backend, file=model_tag)
                print(f"[rerank] model ready in {time.time() - t0:.1f}s (backend={backend} model={model_tag} threads={threads})", flush=True)
    return _reranker


def _sigmoid(x: float) -> float:
    if x >= 0:
        z = 2.718281828459045 ** (-x)
        return 1.0 / (1.0 + z)
    z = 2.718281828459045 ** x
    return z / (1.0 + z)


def prewarm_reranker():
    """后台预热重排模型，避免首个检索请求承担加载耗时。"""
    try:
        get_reranker()
    except Exception as exc:  # noqa: BLE001
        print(f"[rerank] prewarm failed (will retry on demand): {exc!r}", flush=True)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, code, payload):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/", "/health"):
            self._send(200, {
                "status": "ok",
                "model": MODEL_NAME,
                "rerank_model": RERANK_MODEL,
                "rerank_ready": _reranker is not None,
                "rerank_backend": _rerank_status["backend"],
                "rerank_file": _rerank_status["file"],
            })
            return
        if self.path == "/v1/models":
            self._send(200, {"object": "list", "data": [
                {"id": MODEL_NAME, "object": "model", "owned_by": "local"},
                {"id": RERANK_MODEL, "object": "model", "owned_by": "local"},
            ]})
            return
        self._send(404, {"error": {"message": "not found"}})

    def do_POST(self):
        if self.path.startswith("/v1/embeddings"):
            self._handle_embeddings()
        elif self.path.startswith("/v1/rerank"):
            self._handle_rerank()
        else:
            self._send(404, {"error": {"message": "not found"}})

    def _read_json(self):
        length = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(length) or b"{}")

    def _handle_embeddings(self):
        try:
            body = self._read_json()
            inp = body.get("input")
            if isinstance(inp, str):
                texts = [inp]
            elif isinstance(inp, list):
                texts = [t if isinstance(t, str) else str(t.get("text", "")) for t in inp]
            else:
                texts = []
            if not texts:
                self._send(400, {"error": {"message": "input is empty"}})
                return

            dims = body.get("dimensions")
            t0 = time.time()
            with _embed_lock:
                vectors = list(get_model().embed(texts))
            out = []
            for i, v in enumerate(vectors):
                arr = v.astype("float32")
                if dims:
                    d = int(dims)
                    if 0 < d < arr.shape[0]:
                        # Matryoshka 截断后重新 L2 归一化
                        arr = arr[:d]
                        norm = float((arr * arr).sum() ** 0.5) or 1.0
                        arr = arr / norm
                out.append({"object": "embedding", "index": i, "embedding": [round(float(x), 6) for x in arr]})

            print(f"[embed] {len(texts)} texts -> {len(out[0]['embedding'])} dims in {time.time() - t0:.2f}s", flush=True)
            self._send(200, {
                "object": "list",
                "data": out,
                "model": MODEL_NAME,
                "usage": {"prompt_tokens": 0, "total_tokens": 0},
            })
        except Exception as exc:  # noqa: BLE001
            print(f"[embed] error: {exc!r}", flush=True)
            self._send(500, {"error": {"message": str(exc)}})

    def _handle_rerank(self):
        try:
            body = self._read_json()
            query = body.get("query")
            documents = body.get("documents")
            if documents is None and isinstance(body.get("input"), dict):
                # 兼容 Jina / Cohere 风格 {"input": {"query":..., "documents":[...]}}
                query = body["input"].get("query")
                documents = body["input"].get("documents")
            if isinstance(documents, dict):
                documents = [d.get("text", "") for d in documents]
            if not query or not isinstance(documents, list) or not documents:
                self._send(400, {"error": {"message": "query / documents is empty"}})
                return
            docs = [str(d) for d in documents]
            top_n = body.get("top_n")
            if top_n is None and isinstance(body.get("parameters"), dict):
                top_n = body["parameters"].get("top_n")
            top_n = int(top_n) if top_n else len(docs)
            top_n = max(0, min(top_n, len(docs)))

            t0 = time.time()
            with _rerank_slot():
                raw_scores = list(get_reranker().rerank(query, docs, batch_size=RERANK_BATCH_SIZE))
            scored = []
            for i, raw in enumerate(raw_scores):
                s = _sigmoid(float(raw))
                scored.append({"index": i, "relevance_score": round(s, 6)})
            scored.sort(key=lambda x: x["relevance_score"], reverse=True)
            results = scored[:top_n]
            print(f"[rerank] {len(docs)} docs top_n={top_n} in {time.time() - t0:.2f}s "
                  f"score_range=[{results[-1]['relevance_score'] if results else 0:.4f}, "
                  f"{results[0]['relevance_score'] if results else 0:.4f}]", flush=True)
            self._send(200, {"model": RERANK_MODEL, "results": results})
        except Exception as exc:  # noqa: BLE001
            print(f"[rerank] error: {exc!r}", flush=True)
            self._send(500, {"error": {"message": str(exc)}})

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    os.environ.setdefault("FASTEMBED_CACHE_PATH", CACHE_DIR)
    if os.environ.get("RERANK_PREWARM", "1") not in ("0", "false", "False"):
        threading.Thread(target=prewarm_reranker, daemon=True).start()
    print(f"[embed] model={MODEL_NAME} rerank={RERANK_MODEL} cache={CACHE_DIR} port={PORT}", flush=True)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"[embed] listening http://{HOST}:{PORT}", flush=True)
    server.serve_forever()
