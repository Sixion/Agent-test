#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把 config/prompt-patches/AGENT_MAIN.md 应用为一个自定义智能体并激活。

背景：内置智能体「默认助手」的提示词不可通过接口修改，因此评测用的补充规则
（多子问必须逐项作答）以「自定义智能体 + 只覆盖 AGENT_MAIN 槽位」的方式生效，
其余槽位自动回落到内置智能体。

用法（服务已启动、admin/admin 可登录）：
    embed-server\\.venv\\Scripts\\python.exe scripts\\apply_prompt_patch.py
    ... --api http://127.0.0.1:9090/api/ragent --agent-name 星云计划评测助手
"""
import argparse
import json
import urllib.error
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_PATCH = BASE_DIR / "config" / "prompt-patches" / "AGENT_MAIN.md"


def call(base, method, path, body=None, token=None):
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = token
    req = urllib.request.Request(base.rstrip("/") + path, data=data, headers=headers, method=method)
    try:
        raw = urllib.request.urlopen(req, timeout=30).read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"{method} {path} -> HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')[:300]}")
    obj = json.loads(raw)
    if obj.get("code") not in ("0", 0, None):
        raise RuntimeError(f"{method} {path} -> {obj.get('code')} {obj.get('message')}")
    return obj.get("data")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:9090/api/ragent")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default="admin")
    ap.add_argument("--agent-name", default="星云计划评测助手")
    ap.add_argument("--patch-file", default=str(DEFAULT_PATCH))
    args = ap.parse_args()

    content = Path(args.patch_file).read_text(encoding="utf-8")
    if "逐项作答" not in content:
        raise SystemExit(f"patch file has no 多子问规则: {args.patch_file}")

    token = call(args.api, "POST", "/auth/login", {"username": args.user, "password": args.password})["token"]
    data = call(args.api, "GET", "/agents", token=token)
    agents = data.get("agents", [])
    mine = next((a for a in agents if not a.get("builtin") and a.get("name") == args.agent_name), None)
    if mine is None:
        aid = call(args.api, "POST", "/agents", {
            "name": args.agent_name,
            "description": "复制内置 Agent 人设，补充「多子问逐项作答」规则的评测用助手",
            "avatar": "orbit-indigo",
        }, token=token)
        print(f"[agent] created: {args.agent_name} id={aid}")
    else:
        aid = mine["id"]
        print(f"[agent] reuse: {args.agent_name} id={aid}")

    call(args.api, "PUT", f"/agents/{aid}/prompts/AGENT_MAIN", {"content": content}, token=token)
    print("[agent] AGENT_MAIN prompt saved")
    call(args.api, "POST", f"/agents/{aid}/activate", token=token)
    print(f"[agent] activated: {aid}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
