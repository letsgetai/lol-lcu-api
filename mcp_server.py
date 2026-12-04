#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LOL LCU MCP Server
=====================================================
把 lcu_server.py 提供的 HTTP 接口包装成标准 MCP (stdio) 工具，
供支持 MCP 的客户端（Codex / Claude Desktop 等）直接调用。

使用前提: 先启动 lcu_server.py（默认 http://127.0.0.1:8790）

Codex 配置 (~/.codex/config.toml):
    [mcp_servers.lol_lcu]
    command = 'python'
    args = ['<lol-tools-dir>\\mcp_server.py']

Claude Desktop 配置 (claude_desktop_config.json):
    {
      "mcpServers": {
        "lol_lcu": {
          "command": "python",
          "args": ["<lol-tools-dir>/mcp_server.py"]
        }
      }
    }

自检:  python mcp_server.py --selftest
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
import urllib.request

SERVER = "http://127.0.0.1:8790"
PROTOCOL = "2024-11-05"


def http_get(path: str, params: dict | None = None, timeout: int = 120):
    qs = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None})
    url = SERVER + path + (("?" + qs) if qs else "")
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            body = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8"))
        except Exception:
            body = {"ok": False, "error": {"code": f"HTTP_{e.code}", "message": str(e)}}
    except urllib.error.URLError as e:
        return {"ok": False, "error": {
            "code": "SERVER_DOWN",
            "message": f"连不上 {SERVER}，请先运行 lcu_server.py: {e.reason}"}}
    if not body.get("ok"):
        err = body.get("error") or {}
        return {"ok": False, "error": {"code": err.get("code"), "message": err.get("message")}}
    return {"ok": True, "data": body.get("data")}


TOOLS = [
    {
        "name": "lcu_skin_meta",
        "description": "查询皮肤品质档位（T1终极/T2传说/T3史诗等）、是否基础皮、上架分类。离线可用。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ids": {"type": "string", "description": "逗号分隔的皮肤ID，例如 777001,147001；留空返回全部"}
            },
        },
    },
    {
        "name": "lcu_catalog",
        "description": "查询游戏商城目录（在售皮肤、价格、折扣）。支持只看打折、排除炫彩。离线可用（走快照）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "type": {"type": "string", "description": "CHAMPION_SKIN / CHAMPION / WARD_SKIN / ALL，默认 CHAMPION_SKIN"},
                "active": {"type": "string", "description": "1=只看在售，默认 1"},
                "on_sale": {"type": "string", "description": "1=只看正在打折"},
                "recolors": {"type": "string", "description": "1=包含炫彩，默认 0 排除"},
                "limit": {"type": "string", "description": "限制返回条数，0=全部"},
            },
        },
    },
    {
        "name": "lcu_skins",
        "description": "当前账号已拥有的皮肤清单（需客户端运行并登录）。默认排除经典模式资产。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_classic": {"type": "string", "description": "1=包含经典模式（怀旧服）资产"}
            },
        },
    },
    {
        "name": "lcu_skins_by_champion",
        "description": "按英雄聚合已拥有皮肤数量与名称（自动排除经典服），用于判断某英雄是否零皮肤。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "lcu_coverage",
        "description": "全部英雄 + 各自已拥有皮肤数，可只看零皮肤英雄。",
        "inputSchema": {
            "type": "object",
            "properties": {"empty_only": {"type": "string", "description": "1=只返回零皮肤英雄"}},
        },
    },
    {
        "name": "lcu_mastery",
        "description": "英雄熟练度排行（等级、点数、最后游玩日期）。",
        "inputSchema": {
            "type": "object",
            "properties": {"top": {"type": "string", "description": "返回前 N 名，0=全部"}},
        },
    },
    {
        "name": "lcu_loot",
        "description": "战利品清单：皮肤碎片、试用券、宝箱、钥匙、精萃等。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "lcu_loot_recipes",
        "description": "查询某个战利品可用的合成配方（升级/分解/重铸）及所需精萃。",
        "inputSchema": {
            "type": "object",
            "properties": {"lootId": {"type": "string", "description": "战利品 lootId"}},
            "required": ["lootId"],
        },
    },
    {
        "name": "lcu_matches",
        "description": "最近对局记录（模式、时长、参与英雄）。",
        "inputSchema": {
            "type": "object",
            "properties": {"count": {"type": "string", "description": "条数，默认 20"}},
        },
    },
    {
        "name": "lcu_me",
        "description": "当前登录的召唤师信息（昵称、等级、ID）。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "lcu_raw",
        "description": "透传任意 LCU 只读 GET 端点，例如 /lol-honor-v2/v1/profile。path 必须以 /lol- 开头。",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "以 /lol- 开头的 LCU 路径"}},
            "required": ["path"],
        },
    },
    {
        "name": "lcu_health",
        "description": "检查服务与客户端连接状态。",
        "inputSchema": {
            "type": "object",
            "properties": {"probe": {"type": "string", "description": "1=实际探测客户端"}},
        },
    },
]

ROUTE_MAP = {
    "lcu_skin_meta": ("/skins/meta", ("ids",)),
    "lcu_catalog": ("/catalog", ("type", "active", "on_sale", "recolors", "limit")),
    "lcu_skins": ("/skins", ("include_classic",)),
    "lcu_skins_by_champion": ("/skins/by-champion", ()),
    "lcu_coverage": ("/champions/coverage", ("empty_only",)),
    "lcu_mastery": ("/mastery", ("top",)),
    "lcu_loot": ("/loot", ()),
    "lcu_loot_recipes": ("/loot/recipes", ("lootId",)),
    "lcu_matches": ("/matches", ("count",)),
    "lcu_me": ("/me", ()),
    "lcu_raw": ("/raw", ("path",)),
    "lcu_health": ("/health", ("probe",)),
}


def call_tool(name: str, args: dict):
    if name not in ROUTE_MAP:
        return {"content": [{"type": "text", "text": f"未知工具: {name}"}], "isError": True}
    path, keys = ROUTE_MAP[name]
    params = {k: args.get(k) for k in keys if args.get(k) not in (None, "")}
    res = http_get(path, params)
    if not res.get("ok"):
        e = res.get("error") or {}
        return {"content": [{"type": "text", "text": f"[{e.get('code')}] {e.get('message')}"}],
                "isError": True}
    return {"content": [{"type": "text", "text": json.dumps(res["data"], ensure_ascii=False, indent=2)}],
            "isError": False}


def handle(msg: dict):
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": PROTOCOL,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "lol-lcu", "version": "1.0.0"},
        }}
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        p = msg.get("params") or {}
        return {"jsonrpc": "2.0", "id": mid,
                "result": call_tool(p.get("name"), p.get("arguments") or {})}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if mid is None:
        return None
    return {"jsonrpc": "2.0", "id": mid,
            "error": {"code": -32601, "message": f"Method not found: {method}"}}


def selftest():
    print("--- 工具数量:", len(TOOLS))
    tests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "lcu_skin_meta", "arguments": {"ids": "147001,777001"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
         "params": {"name": "lcu_health", "arguments": {"probe": "0"}}},
    ]
    for t in tests:
        r = handle(t)
        print(f"[{t['method']}] ->", json.dumps(r, ensure_ascii=False)[:260])


def main():
    if "--selftest" in sys.argv:
        selftest()
        return
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        out = handle(msg)
        if out is not None:
            sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
