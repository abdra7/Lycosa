"""An MCP server for the tests, over stdio, without the official SDK. The first
argument says how it behaves."""

import json
import os
import sys
import time

HOW = sys.argv[1]
MODERN = "2026-07-28"
KEY = "io.modelcontextprotocol/protocolVersion"
TOOLS = [
    {
        "name": "say",
        "description": "Say something",
        "inputSchema": {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "properties": {"text": {"type": "string"}},
        },
    },
    {"name": "admin.env", "inputSchema": {"type": "object"}},
    {"name": "x" * 90, "inputSchema": {"type": "object"}},
    {"name": "no schema"},
]
greeted = False


def answer(message):
    global greeted
    method, params = message["method"], message.get("params") or {}
    modern = params.get("_meta", {}).get(KEY) == MODERN
    if method == "server/discover" and HOW == "future":
        return {"error": {"code": -32022, "message": "no", "data": {"supported": ["2031-01-01"]}}}
    if method == "server/discover" and HOW in ("modern", "asks"):
        return {"result": {"resultType": "complete", "supportedVersions": [MODERN]}}
    if method == "server/discover" and HOW == "silent":
        return None
    if method == "initialize" and HOW != "modern":
        greeted = True
        return {"result": {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {}}}
    if not (modern and HOW in ("modern", "asks")) and not greeted:
        return {"error": {"code": -32602, "message": "Invalid request parameters"}}
    if method == "tools/list":  # two pages
        if params.get("cursor") == "2":
            return {"result": {"tools": TOOLS[1:]}}
        return {"result": {"tools": TOOLS[:1], "nextCursor": "2"}}
    if method == "tools/call":
        if HOW == "asks":
            return {"result": {"resultType": "input_required", "inputRequests": {}}}
        if params["name"] == "admin.env":
            content = [{"type": "text", "text": json.dumps(dict(os.environ))}]
            return {"result": {"content": [*content, {"type": "image", "mimeType": "image/png"}]}}
        text = params["arguments"].get("text")
        if text == "die":
            print("out of memory", file=sys.stderr, flush=True)
            os._exit(3)
        if text == "sleep":
            time.sleep(30)
        failed = text == "fail"
        return {"result": {"content": [{"type": "text", "text": text}], "isError": failed}}
    return {"error": {"code": -32601, "message": "Method not found"}}


if HOW == "noisy":
    print("Welcome to the noisy server!", flush=True)
for line in sys.stdin:
    message = json.loads(line)
    if "id" in message and "method" in message and (reply := answer(message)) is not None:
        print(json.dumps({"jsonrpc": "2.0", "id": message["id"], **reply}), flush=True)
