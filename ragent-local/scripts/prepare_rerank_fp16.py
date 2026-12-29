#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""准备 GPU 精排用的 fp16 模型（约 1.1GB）。

背景：fastembed 默认的 bge-reranker-v2-m3-int8 是 int8 量化模型，在 CUDA / DirectML 下大量量化算子
回退到 CPU，40 条候选单次精排只从 1.8s 降到 1.6s（几乎没收益）；换成同仓库的 fp16 权重后
40 条候选单次精排约 0.10~0.15s（约 10 倍）。server.py 在检测到 CUDA 可用且本目录存在时自动启用 fp16。

用法（在 ragent-local 目录下，使用 embed-server 的 venv）：
    embed-server\\.venv\\Scripts\\python.exe scripts\\prepare_rerank_fp16.py
默认走 https://hf-mirror.com ，可用环境变量 HF_ENDPOINT 覆盖。
"""
import os
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
MODELS_DIR = BASE_DIR / "embed-server" / "models"
TARGET_DIR = MODELS_DIR / "rerank-fp16"
REPO_ID = "onnx-community/bge-reranker-v2-m3-ONNX"
META_FILES = ["config.json", "tokenizer.json", "tokenizer_config.json", "special_tokens_map.json"]
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")


def main():
    from huggingface_hub import hf_hub_download

    target_model = TARGET_DIR / "onnx" / "model_int8.onnx"
    if target_model.exists() and target_model.stat().st_size > 1_000_000_000:
        print("already prepared:", target_model)
        return

    t0 = time.time()
    print(f"[1/2] downloading {REPO_ID} onnx/model_fp16.onnx (~1.1GB) ...", flush=True)
    downloaded = hf_hub_download(repo_id=REPO_ID, filename="onnx/model_fp16.onnx", local_dir=str(TARGET_DIR))
    # 目录结构按 fastembed 的 int8 模型约定摆放（server.py 用 specific_model_path 指到本目录）
    os.replace(downloaded, target_model)
    print(f"      done in {time.time() - t0:.1f}s -> {target_model}", flush=True)

    t1 = time.time()
    print("[2/2] downloading tokenizer / config files ...", flush=True)
    for name in META_FILES:
        hf_hub_download(repo_id=REPO_ID, filename=name, local_dir=str(TARGET_DIR))
    print(f"      done in {time.time() - t1:.1f}s", flush=True)
    print("fp16 rerank model ready:", TARGET_DIR)


if __name__ == "__main__":
    main()
