#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""在意图树中创建两个 MCP 工具节点，让 Agent 模式能发现并调用 MCP 服务（:9099）的假期工具。

背景：Agent 模式的 MCP 工具不是自动全量挂载的——`AgentToolCatalog.resolveMcpTools()` 只取
意图树里 `kind=2 (MCP)` 的叶子节点，按 `mcp_tool_id` 去 MCP 服务发现的工具里找交集。
本地库里 t_intent_node 默认是空的，所以 /agent/v1/meta 一直返回 mcpConfigured=false。

用法（服务已启动、admin/admin 可登录）：
    embed-server\\.venv\\Scripts\\python.exe scripts\\setup_mcp_intent_nodes.py
    ... --api http://127.0.0.1:9090/api/ragent

创建的两个节点（已存在则跳过）：
  - mcp_leave_query  -> leave_query  只读（requireConfirm=0）：查假期余额
  - mcp_leave_submit -> leave_submit 写操作（requireConfirm=1）：提交请假申请，执行前需用户确认

注意：节点存在本地数据库（t_intent_node），新环境需要执行一次本脚本；WorkFlow 模式不使用 MCP 节点，不影响 /rag/v3/chat 评测。
"""
import argparse
import json
import sys
import urllib.error
import urllib.request

NODES = [
    {
        "intentCode": "mcp_leave_query",
        "name": "假期余额查询",
        "level": 2,
        "kind": 2,
        "mcpToolId": "leave_query",
        "requireConfirm": 0,
        "enabled": 1,
        "sortOrder": 10,
        "description": "查询当前员工的假期额度与余额，支持年假、调休、病假、事假，也可查询请假明细",
        "examples": ["我还有几天年假", "查一下我的调休余额", "我今年请了几天假"],
    },
    {
        "intentCode": "mcp_leave_submit",
        "name": "请假申请提交",
        "level": 2,
        "kind": 2,
        "mcpToolId": "leave_submit",
        "requireConfirm": 1,
        "enabled": 1,
        "sortOrder": 20,
        "description": "为当前登录员工提交请假申请，提交后进入直属经理审批流程，需要假期类型、开始日期、结束日期与事由",
        "examples": ["帮我请一天年假", "明天请个病假", "提交请假申请"],
    },
]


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
    args = ap.parse_args()

    token = call(args.api, "POST", "/auth/login", {"username": args.user, "password": args.password})["token"]
    trees = call(args.api, "GET", "/intent-tree/trees", token=token) or []
    existing = {n.get("intentCode") for n in trees}
    for node in NODES:
        code = node["intentCode"]
        if code in existing:
            print(f"[intent] skip (exists): {code}")
            continue
        nid = call(args.api, "POST", "/intent-tree", node, token=token)
        print(f"[intent] created: {code} -> {nid} (mcpToolId={node['mcpToolId']}, requireConfirm={node['requireConfirm']})")

    meta = call(args.api, "GET", "/agent/v1/meta", token=token)
    print("[agent] meta:", json.dumps(meta, ensure_ascii=False))
    if not (meta or {}).get("mcpConfigured"):
        print("[agent] WARNING: mcpConfigured=false，请确认 MCP 服务(:9099)已启动且工具名与 mcpToolId 一致")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
