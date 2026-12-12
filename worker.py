#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Persistent Python worker for Code Mode: fast capture, preloaded toolkit, and session state."""
import ast
import builtins
from collections import deque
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

sys.stdin.reconfigure(encoding="utf-8")

# Isolate the JSON-RPC stdout pipe on a private duplicated FD and redirect raw OS fd 1
# to devnull so stray writes from C extensions, DLLs, or subprocesses can never desync
# or deadlock the parent<->worker protocol stream.
_PROTO_FD = os.dup(1)
_PROTO_OUT = os.fdopen(_PROTO_FD, "w", encoding="utf-8", newline="\n")
try:
    _DEVNULL_FD = os.open(os.devnull, os.O_WRONLY)
    os.dup2(_DEVNULL_FD, 1)
    os.close(_DEVNULL_FD)
except OSError:
    pass
sys.stdout.reconfigure(encoding="utf-8", newline="\n")

_BRIDGE_PORT = os.environ.pop("CODE_MODE_BRIDGE_PORT", "")
_BRIDGE_TOKEN = os.environ.pop("CODE_MODE_BRIDGE_TOKEN", "")
_MCP_CLIENT = McpClient(_BRIDGE_PORT, _BRIDGE_TOKEN)

_TOOLKIT = build_toolkit({"mcp": _MCP_CLIENT})
_BASE_BUILTINS = dict(vars(builtins))
_BASE_BUILTINS.update(_TOOLKIT)

STATE = {
    "__name__": "__main__",
    "__builtins__": _BASE_BUILTINS,
    "CM_DIR": os.environ.get("CM_DIR", ""),
    "MEM": {},
}
_EXEC_SEQ = 0
_LC_KEYS = deque()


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
        _LC_KEYS.append(filename)
        while len(_LC_KEYS) > 32:
            linecache.cache.pop(_LC_KEYS.popleft(), None)
        tree = ast.parse(code, filename, "exec")
        last_expr = None
        if tree.body and isinstance(tree.body[-1], ast.Expr):
            last_expr = tree.body.pop()
        if tree.body:
            exec(compile(tree, filename, "exec"), STATE)
        if last_expr is not None:
            value = eval(compile(ast.Expression(last_expr.value), filename, "eval"), STATE)
            has_value = value is not None
    except BaseException:
        ok = False
        traceback.print_exc()
    finally:
        sys.stdout, sys.stderr = old_out, old_err
    return {
        "ok": ok,
        "stdout": out.getvalue(),
        "stderr": err.getvalue(),
        "value": repr(value)[:1000000] if has_value else None,
        "has_value": has_value,
    }


def _send_proto(payload):
    _PROTO_OUT.write(json.dumps(payload, ensure_ascii=False) + "\n")
    _PROTO_OUT.flush()


def main():
    try:
        while True:
            raw = sys.stdin.readline()
            if not raw:
                break
            raw = raw.strip()
            if not raw:
                continue
            try:
                request = json.loads(raw)
            except ValueError:
                _send_proto({"ok": False, "error": "Invalid JSON"})
                continue
            req_id = request.get("id")
            code_file = request.get("code_file")
            if code_file:
                try:
                    with open(code_file, "r", encoding="utf-8") as fh:
                        code = fh.read()
                except OSError as exc:
                    resp = {"ok": False, "error": f"Failed to read code_file: {exc}"}
                    if req_id is not None:
                        resp["id"] = req_id
                    _send_proto(resp)
                    continue
                finally:
                    try:
                        os.unlink(code_file)
                    except OSError:
                        pass
            else:
                code = request.get("code") or ""
            result = execute(code, request.get("cwd") or None)
            if req_id is not None:
                result["id"] = req_id
            _send_proto(result)
    finally:
        bg.kill()
        try:
            _PROTO_OUT.close()
        except OSError:
            pass


if __name__ == "__main__":
    main()
