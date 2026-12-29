#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""SSE 聊天并发压测（无第三方依赖，仅 requests）。

用法：
    python scripts/load_test.py --concurrency 10 --requests 20 --tag c10
    python scripts/load_test.py --levels 1,5,10,20 --requests 10 --tag baseline

指标：HTTP 错误率、SSE 正常完成率、拒答率、首字延迟、总耗时（P50/P95/均值）、限流/拒绝事件。
报告写到 eval/load_reports/load-<tag>-<ts>.json / .md。
"""
import argparse
import json
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import requests

BASE = "http://127.0.0.1:9090/api/ragent"
EVAL_SET = Path(__file__).resolve().parent.parent / "eval" / "eval_set.jsonl"
OUT_DIR = Path(__file__).resolve().parent.parent / "eval" / "load_reports"


def login(user="admin", pwd="admin"):
    r = requests.post(f"{BASE}/auth/login", json={"username": user, "password": pwd}, timeout=20)
    r.raise_for_status()
    obj = r.json()
    if obj.get("code") not in ("0", 0):
        raise RuntimeError(f"login failed: {obj}")
    return obj["data"]["token"]


def ask(token, question, timeout=240):
    t0 = time.time()
    first_token = None
    answer = []
    status = None
    rejected = False
    events = []
    err = None
    try:
        r = requests.get(
            f"{BASE}/rag/v3/chat",
            params={"question": question},
            headers={"Authorization": token},
            stream=True,
            timeout=(15, timeout),
        )
        if r.status_code != 200:
            return {"ok": False, "error": f"http {r.status_code}: {r.text[:160]}", "total_s": round(time.time() - t0, 2)}
        event = None
        for raw in r.iter_lines():
            if not raw:
                continue
            line = raw.decode("utf-8", errors="replace")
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
            if event == "message":
                t, d = obj.get("type"), obj.get("delta", "")
                if t == "response":
                    if first_token is None:
                        first_token = time.time() - t0
                    answer.append(d)
            elif event == "finish":
                status = obj.get("messageStatus") or status
            elif event in ("reject", "cancel"):
                if event == "reject":
                    rejected = True
                answer.append(obj.get("delta", ""))
        r.close()
    except Exception as exc:  # noqa: BLE001
        err = repr(exc)
    total = time.time() - t0
    text = "".join(answer).strip()
    ok = err is None and status is not None and len(text) > 0
    return {
        "ok": ok,
        "error": err,
        "first_token_s": round(first_token, 3) if first_token is not None else None,
        "total_s": round(total, 3),
        "answer_chars": len(text),
        "messageStatus": status,
        "rejected": rejected,
        "events": events,
    }


def pct(values, p):
    if not values:
        return None
    v = sorted(values)
    if len(v) == 1:
        return v[0]
    k = (len(v) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 3)


def load_questions():
    rows = [json.loads(l) for l in EVAL_SET.read_text(encoding="utf-8").splitlines() if l.strip()]
    qs = []
    for r in rows:
        if r.get("type") in ("single", "multi") and r.get("question"):
            qs.append(r["question"])
    return qs


def run_level(token, questions, concurrency, total_requests, timeout):
    lock = threading.Lock()
    results = []
    idx = {"i": 0}

    def worker():
        while True:
            with lock:
                if idx["i"] >= total_requests:
                    return
                i = idx["i"]
                idx["i"] += 1
            q = questions[i % len(questions)]
            res = ask(token, q, timeout=timeout)
            res["question"] = q
            res["seq"] = i
            with lock:
                results.append(res)

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        for _ in range(concurrency):
            pool.submit(worker)
    wall = time.time() - t0
    results.sort(key=lambda x: x["seq"])
    ok = [r for r in results if r.get("ok")]
    ft = [r["first_token_s"] for r in ok if r.get("first_token_s") is not None]
    tt = [r["total_s"] for r in results if r.get("total_s") is not None]
    return {
        "concurrency": concurrency,
        "requests": total_requests,
        "wall_s": round(wall, 2),
        "success": len(ok),
        "failed": len(results) - len(ok),
        "error_rate": round((len(results) - len(ok)) / max(1, len(results)), 4),
        "rejected": sum(1 for r in results if r.get("rejected")),
        "first_token_avg": round(statistics.mean(ft), 2) if ft else None,
        "first_token_p50": pct(ft, 0.5),
        "first_token_p95": pct(ft, 0.95),
        "total_avg": round(statistics.mean(tt), 2) if tt else None,
        "total_p50": pct(tt, 0.5),
        "total_p95": pct(tt, 0.95),
        "errors": [r.get("error") for r in results if not r.get("ok")][:10],
        "details": results,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--levels", default="1,5,10,20", help="逗号分隔并发级别")
    ap.add_argument("--requests", type=int, default=10, help="每个并发级别的请求数")
    ap.add_argument("--tag", default="run")
    ap.add_argument("--timeout", type=int, default=240)
    args = ap.parse_args()

    token = login()
    questions = load_questions()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    report = {"tag": args.tag, "ts": ts, "levels": []}
    for level in [int(x) for x in args.levels.split(",") if x.strip()]:
        print(f"== concurrency={level} requests={args.requests}", flush=True)
        res = run_level(token, questions, level, args.requests, args.timeout)
        report["levels"].append(res)
        print(
            f"  ok={res['success']}/{res['requests']} err={res['error_rate']:.0%} "
            f"first_avg={res['first_token_avg']} first_p95={res['first_token_p95']} "
            f"total_avg={res['total_avg']} total_p95={res['total_p95']} wall={res['wall_s']}s",
            flush=True,
        )
        for e in res["errors"]:
            print("  err:", e, flush=True)

    out = OUT_DIR / f"load-{args.tag}-{ts}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")

    lines = [f"# SSE 压测报告 {args.tag} ({ts})", "", "| 并发 | 请求 | 成功 | 错误率 | 首字均值 | 首字 P95 | 总耗时均值 | 总耗时 P95 | 墙钟 |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in report["levels"]:
        lines.append(
            f"| {r['concurrency']} | {r['requests']} | {r['success']} | {r['error_rate']:.0%} | "
            f"{r['first_token_avg']} | {r['first_token_p95']} | {r['total_avg']} | {r['total_p95']} | {r['wall_s']}s |"
        )
    md = OUT_DIR / f"load-{args.tag}-{ts}.md"
    md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("report:", out)
    print("report:", md)


if __name__ == "__main__":
    main()
