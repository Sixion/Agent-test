#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""下载本地 Embedding / Rerank 模型到 embed-server/models（供无缓存的新环境初始化）。

用法（在 ragent-local 目录下，使用 embed-server 的 venv）：
    embed-server\\.venv\\Scripts\\python.exe scripts\\download_models.py
默认走 https://hf-mirror.com ，可用环境变量 HF_ENDPOINT 覆盖。
"""
import os
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CACHE_DIR = BASE_DIR / "embed-server" / "models"
CACHE_DIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")


def main():
    from fastembed import TextEmbedding
    from fastembed.rerank.cross_encoder import TextCrossEncoder

    t0 = time.time()
    print("[1/2] downloading embedding model Qwen/Qwen3-Embedding-0.6B-Q ...", flush=True)
    TextEmbedding(model_name="Qwen/Qwen3-Embedding-0.6B-Q", cache_dir=str(CACHE_DIR))
    print(f"      done in {time.time() - t0:.1f}s", flush=True)
    t1 = time.time()
    print("[2/2] downloading rerank model BAAI/bge-reranker-v2-m3-int8 ...", flush=True)
    TextCrossEncoder(model_name="BAAI/bge-reranker-v2-m3-int8", cache_dir=str(CACHE_DIR))
    print(f"      done in {time.time() - t1:.1f}s", flush=True)
    print("models cached in", CACHE_DIR)


if __name__ == "__main__":
    main()
