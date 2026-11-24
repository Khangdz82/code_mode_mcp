#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Persistent Python worker for Code Mode: fast capture, preloaded toolkit, and session state."""
import ast
import builtins
import io
import json
import linecache
import os
import sys
import traceback

from mcp_client import McpClient
from toolkit import bg, build_toolkit

if "" not in sys.path:
    sys.path.insert(0, "")

sys.stdout.reconfigure(encoding="utf-8", newline="\n")
sys.stdin.reconfigure(encoding="utf-8")

_BRIDGE_PORT = os.environ.pop("CODE_MODE_BRIDGE_PORT", "")
_BRIDGE_TOKEN = os.environ.pop("CODE_MODE_BRIDGE_TOKEN", "")
_MCP_CLIENT = McpClient(_BRIDGE_PORT, _BRIDGE_TOKEN)

_TOOLKIT = build_toolkit({"mcp": _MCP_CLIENT})
_BASE_BUILTINS = dict(vars(builtins))
_BASE_BUILTINS.update(_TOOLKIT)

STATE = {"__name__": "__main__", "__builtins__": _BASE_BUILTINS}
_EXEC_SEQ = 0


class _BytesToTextBuffer:
    def __init__(self, text_stream):
        self._stream = text_stream

    def write(self, data):
        if isinstance(data, (bytes, bytearray, memoryview)):
            self._stream.write(bytes(data).decode("utf-8", "replace"))
            return len(data)
        raise TypeError("a bytes-like object is required")

    def flush(self):
        pass


class _FastCapture(io.StringIO):
    encoding = "utf-8"
    errors = "replace"

    def __init__(self):
        super().__init__(newline="\n")
        self._buf = None

    @property
    def buffer(self):
        if self._buf is None:
            self._buf = _BytesToTextBuffer(self)
        return self._buf


def execute(code, cwd=None):
    global _EXEC_SEQ
    out = _FastCapture()
    err = _FastCapture()
    old_out, old_err = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = out, err
    value = None
    has_value = False
    ok = True
    try:
        if cwd:
            os.chdir(cwd)
        _EXEC_SEQ += 1
        filename = "<py_exec_%d>" % _EXEC_SEQ
        linecache.cache[filename] = (len(code), None, code.splitlines(keepends=True), filename)
        tree = ast.parse(code, filename, "exec")
        last_expr = None
        if tree.body and isinstance(tree.body[-1], ast.Expr):
            last_expr = tree.body.pop()
        if tree.body:
            exec(compile(tree, filename, "exec"), STATE)
        if last_expr is not None:
            value = eval(compile(ast.Expression(last_expr.value), filename, "eval"), STATE)
            has_value = True
    except BaseException:
        ok = False
        traceback.print_exc()
    finally:
        sys.stdout, sys.stderr = old_out, old_err
    return {
        "ok": ok,
        "stdout": out.getvalue(),
        "stderr": err.getvalue(),
        "value": repr(value)[:20000] if has_value else None,
        "has_value": has_value,
    }


def main():
    try:
        for raw in sys.stdin:
            raw = raw.strip()
            if not raw:
                continue
            try:
                request = json.loads(raw)
            except ValueError:
                sys.stdout.write(json.dumps({"ok": False, "error": "Invalid JSON"}, ensure_ascii=False) + "\n")
                sys.stdout.flush()
                continue
            result = execute(request.get("code") or "", request.get("cwd") or None)
            sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    finally:
        bg.kill()


if __name__ == "__main__":
    main()
