#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Comprehensive end-to-end verification suite for Code Mode v5.0 (100% Pure Vyn Standalone)."""
import hashlib
import http.server
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time

BASE = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(BASE, "code-mode.exe")


class _TestHttpHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/ping"):
            body = json.dumps({"ok": True, "query": self.path, "items": [{"name": "a"}, {"name": "b"}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
        elif self.path.startswith("/page"):
            html = (
                "<html><head><title>Code Mode Page</title>"
                "<script>ignored()</script></head>"
                "<body><h1>Title</h1><p>Hello <b>World</b></p>"
                '<a href="https://example.com/docs">Docs</a></body></html>'
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html)
        elif self.path.startswith("/ddg"):
            html = (
                '<html><body>'
                '<div class="result"><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fvyn&amp;rut=1">Vyn <b>Code</b> Mode</a>'
                '<a class="result__snippet">Fast &amp; exact <b>AVX2</b> MCP runtime.</a></div>'
                '<div class="result"><a class="result__a" href="https://example.org/freehand">Freehand Paper</a>'
                '<div class="result__snippet">Single unified tool architecture.</div></div>'
                '</body></html>'
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html)
        elif self.path.startswith("/blob"):
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.end_headers()
            self.wfile.write(b"BIN12345_VYN_PURE")
        else:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"not found")

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8")
        data = json.loads(raw) if raw else {}
        resp = json.dumps({"echo": data}).encode("utf-8")
        self.send_response(201)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(resp)

    def log_message(self, format, *args):
        pass


class _McpSession:
    def __init__(self, env=None):
        full_env = os.environ.copy()
        if env:
            full_env.update(env)
        self.proc = subprocess.Popen(
            [SERVER],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=full_env,
        )
        self._seq = 0

    def rpc(self, method, params=None):
        self._seq += 1
        msg = {"jsonrpc": "2.0", "id": self._seq, "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError("Server did not respond: %s" % self.proc.stderr.read())
        return json.loads(line)

    def exec_tool(self, **kwargs):
        return self.rpc("tools/call", {"name": "exec", "arguments": kwargs})

    def ops(self, ops, cwd=None, max_output=128000, timeout=None, stop_on_error=False):
        args = {"ops": ops, "max_output": max_output}
        if cwd is not None:
            args["cwd"] = cwd
        if timeout is not None:
            args["timeout"] = timeout
        if stop_on_error:
            args["stop_on_error"] = True
        return self.rpc("tools/call", {"name": "exec", "arguments": args})

    def sh(self, cmd, cwd=None, timeout=60, max_output=128000):
        args = {"sh": cmd, "timeout": timeout, "max_output": max_output}
        if cwd is not None:
            args["cwd"] = cwd
        return self.rpc("tools/call", {"name": "exec", "arguments": args})

    def vyn(self, code, cwd=None, timeout=60):
        args = {"vyn": code, "timeout": timeout}
        if cwd is not None:
            args["cwd"] = cwd
        return self.rpc("tools/call", {"name": "exec", "arguments": args})

    def reset(self):
        return self.rpc("tools/call", {"name": "exec", "arguments": {"reset": True}})

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=10)
        assert self.proc.returncode == 0, self.proc.returncode


def test_core_ops_and_sh():
    sess = _McpSession({"CODE_MODE_NO_UPSTREAMS": "1", "CODE_MODE_NO_METER": "1"})
    try:
        init = sess.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test"}})
        sinfo = init["result"]["serverInfo"]
        print("initialize:", sinfo, "| protocol:", init["result"]["protocolVersion"])
        assert sinfo["version"] == "5.1.0-vyn", sinfo

        tlist = sess.rpc("tools/list")["result"]["tools"]
        tools = [t["name"] for t in tlist]
        props = set(tlist[0]["inputSchema"]["properties"].keys())
        schema_tok = (len(json.dumps(tlist)) + 3) // 4
        print(f"tools: {tools} | schema ~{schema_tok} tok | props={sorted(props)}")
        assert tools == ["exec"], tools
        assert props == {"ops", "sh", "vyn", "cwd", "timeout", "max_output", "stop_on_error", "reset"}, props
        assert schema_tok <= 170, schema_tok

        # Cold pure-Vyn op latency
        t0 = time.perf_counter()
        r0 = sess.ops({"op": "stat", "path": "vyn.toml"}, cwd=BASE)
        cold_ms = (time.perf_counter() - t0) * 1000
        t0_txt = r0["result"]["content"][0]["text"]
        print(f"ops #1 cold ({cold_ms:.2f}ms):", t0_txt)
        assert r0["result"]["isError"] is False and "file size=" in t0_txt

        with tempfile.TemporaryDirectory() as tmp:
            # Batch FS + edit + multi_edit + diff + glob + read_many + find_symbols + grep + ls + tree + sh + $prev
            axb = sess.ops([
                {"op": "create_file", "path": "a.txt", "content": "one\ntwo\nthree\n"},
                {"op": "edit", "path": "a.txt", "old": "two", "new": "TWO", "show_diff": True},
                {"op": "multi_edit", "path": "a.txt", "edits": [{"old": "one", "new": "ONE"}, {"old": "three", "new": "THREE"}]},
                {"op": "mkdir", "path": "sub"},
                {"op": "cp", "src": "a.txt", "dst": "sub/b.txt"},
                {"op": "mv", "src": "sub/b.txt", "dst": "sub/c.txt"},
                {"op": "read", "path": "sub/c.txt", "numbered": True},
                {"op": "diff", "a": "x\n", "b": "x\ny\n"},
                {"op": "glob", "pattern": "**/*.txt"},
                {"op": "read_many", "paths_from": "$prev"},
                {"op": "create_file", "path": "mod_demo.py", "content": "def ax_sym_fn():\n    return 1\n\nclass AxSymCls:\n    pass\n"},
                {"op": "find_symbols", "path": "mod_demo.py"},
                {"op": "rm", "path": "sub", "recursive": True},
                {"op": "grep", "pattern": "TWO", "path": ".", "files_only": True},
                {"op": "ls", "path": "."},
                {"op": "tree", "path": ".", "max_depth": 2},
                {"op": "sh", "cmd": "echo ax_sh_ok"},
                {"op": "create_file", "path": "chained.txt", "content": "got:$prev"},
                {"op": "read", "path": "chained.txt"},
                {"op": "wc", "path": "a.txt"},
            ], cwd=tmp)
            txt = axb["result"]["content"][0]["text"]
            assert axb["result"]["isError"] is False, txt
            assert "1: ONE" in txt and "2: TWO" in txt and "ax_sh_ok" in txt, txt
            assert "got:ax_sh_ok" in txt and "function ax_sym_fn" in txt and "class AxSymCls" in txt, txt
            assert "-- sub/c.txt --" in txt and "3 lines" in txt, txt

            # Anchored regex, alternation, files_only, glob, append, read_symbol, trace_symbol, repo_map, for_each, if_err
            axr = sess.ops([
                {"op": "create_file", "path": "nested/deep.vyn", "content": "// hdr\r\nfn target_one() {\r\n    check_stmt(1)\r\n}\r\n    fn indented_skip()\r\n"},
                {"op": "create_file", "path": "caller.vyn", "content": "fn run() {\n    target_one()\n}\n"},
                {"op": "create_file", "path": ".env", "content": "K=1\n"},
                {"op": "write", "path": "a.txt", "content": "FOUR\n", "append": True},
                {"op": "grep", "path": ".", "pattern": "^fn ", "files_only": True},
                {"op": "grep", "path": "nested/deep.vyn", "pattern": "^fn target_one|check_stmt|missing_alt"},
                {"op": "glob", "pattern": "*.vyn", "path": "."},
                {"op": "glob", "pattern": "nested/*.vyn", "path": "."},
                {"op": "glob", "pattern": ".env", "path": "."},
                {"op": "read_symbol", "path": "nested/deep.vyn", "symbols": ["target_one"]},
                {"op": "trace_symbol", "symbol": "target_one", "path": "."},
                {"op": "repo_map", "path": "."},
                {"op": "read", "path": "a.txt", "ranges": ["1-1", "4-4"]},
            ], cwd=tmp)
            axr_txt = axr["result"]["content"][0]["text"]
            assert axr["result"]["isError"] is False, axr_txt
            assert "nested/deep.vyn" in axr_txt and "@deep.vyn\n2: fn target_one()" in axr_txt, axr_txt
            assert "indented_skip" not in axr_txt.split("=== [11] repo_map ===")[0], axr_txt
            assert "@deep.vyn:2-4 (function target_one)" in axr_txt, axr_txt
            assert "caller.vyn" in axr_txt and "FOUR" in axr_txt, axr_txt

            # Zero-loss disk spillover + Smart Error Digest + cm out recovery
            lines_arr = [f"LINE_{i:04d}_" + ("x" * 40) for i in range(600)]
            lines_arr[249] = "ERROR: build failed at widget.vyn:42"
            lines_arr[479] = "AssertionError: expected 1 got 2"
            sess.ops({"op": "create_file", "path": "big.txt", "content": "\n".join(lines_arr)}, cwd=tmp)
            r_big = sess.ops({"op": "read", "path": "big.txt"}, cwd=tmp, max_output=2000)
            t_big = r_big["result"]["content"][0]["text"]
            assert r_big["result"]["isError"] is False and "full=out_1: read_out" in t_big and "600L | 2 err@L250,L480" in t_big, t_big
            r_rec = sess.ops({"op": "read_out", "id": "out_1", "pattern": "LINE_0300_"}, cwd=tmp)
            assert r_rec["result"]["isError"] is False and "LINE_0300_" in r_rec["result"]["content"][0]["text"], r_rec
            r_cmo = sess.sh("cm out out_1 widget.vyn", cwd=tmp)
            assert r_cmo["result"]["isError"] is False and "widget.vyn:42" in r_cmo["result"]["content"][0]["text"], r_cmo

            # Unified MemStore across ops ($mem.k) & sh (cm mem) + edit dry_run + on-demand help
            r_dry = sess.ops({"op": "edit", "path": "a.txt", "old": "ONE", "new": "DRY_ONLY", "dry_run": True}, cwd=tmp)
            assert r_dry["result"]["isError"] is False and "[dry_run]" in r_dry["result"]["content"][0]["text"] and "+DRY_ONLY" in r_dry["result"]["content"][0]["text"], r_dry
            assert "DRY_ONLY" not in open(os.path.join(tmp, "a.txt"), "r", encoding="utf-8").read()

            r_m1 = sess.ops({"op": "mem_set", "key": "target_file", "value": "a.txt"}, cwd=tmp)
            assert r_m1["result"]["isError"] is False
            r_m2 = sess.ops({"op": "read", "path": "$mem.target_file", "start_line": 1, "end_line": 1}, cwd=tmp)
            assert r_m2["result"]["isError"] is False and "ONE" in r_m2["result"]["content"][0]["text"], r_m2
            r_m3 = sess.sh("cm mem get target_file", cwd=tmp)
            assert r_m3["result"]["isError"] is False and r_m3["result"]["content"][0]["text"].strip() == "a.txt", r_m3
            r_m4 = sess.sh("cm mem set note hello from freehand", cwd=tmp)
            assert r_m4["result"]["isError"] is False
            r_m5 = sess.ops({"op": "mem_get", "key": "note"}, cwd=tmp)
            assert r_m5["result"]["content"][0]["text"].strip() == "hello from freehand", r_m5
            r_hp = sess.ops({"op": "help", "topic": "ops"}, cwd=tmp)
            assert "48 native AVX2 ops" in r_hp["result"]["content"][0]["text"], r_hp
            r_chp = sess.sh("cm help cm", cwd=tmp)
            assert "25 in-process" in r_chp["result"]["content"][0]["text"], r_chp
            sess.reset()
            r_m6 = sess.ops({"op": "mem_list"}, cwd=tmp)
            assert "(empty)" in r_m6["result"]["content"][0]["text"], r_m6

            # Freehand sh: 0-spawn in-process `cm` CLI + multiline UTF-8 shell + $CM_DIR
            r_cm1 = sess.sh("cm grep target_one .", cwd=tmp)
            assert r_cm1["result"]["isError"] is False and "target_one" in r_cm1["result"]["content"][0]["text"], r_cm1
            r_cm2 = sess.sh("cm wc a.txt", cwd=tmp)
            assert r_cm2["result"]["isError"] is False and "4 lines" in r_cm2["result"]["content"][0]["text"], r_cm2
            r_ml = sess.sh("echo LINE_ONE\necho Việt_Nam_UTF8\necho %CM_DIR%", cwd=tmp)
            t_ml = r_ml["result"]["content"][0]["text"]
            assert r_ml["result"]["isError"] is False and "LINE_ONE" in t_ml and "Việt_Nam_UTF8" in t_ml and "cm_sess_" in t_ml, t_ml

            # Invalid mode rejection
            r_bad = sess.exec_tool(ops={"op": "ls"}, sh="echo hi")
            assert r_bad["result"]["isError"] is True
        print("core_ops_and_sh: OK")
    finally:
        sess.close()


def test_v5_native_superpowers():
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _TestHttpHandler)
    port = httpd.server_address[1]
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()

    with tempfile.TemporaryDirectory() as tmp:
        snip_path = os.path.join(tmp, "snips.json")
        sess = _McpSession({
            "CODE_MODE_NO_UPSTREAMS": "1",
            "CODE_MODE_SNIPPETS_PATH": snip_path,
            "CODE_MODE_SEARCH_URL": f"http://127.0.0.1:{port}/ddg",
        })
        try:
            sess.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "v5"}})

            # 1. HW SHA-256 bit-exact check (empty + UTF-8 + 5MB payload) + cm hash
            empty_f = os.path.join(tmp, "empty.bin")
            open(empty_f, "wb").close()
            small_f = os.path.join(tmp, "small.txt")
            small_data = "Xin chào Vyn AVX2 SHA-256!\n".encode("utf-8")
            open(small_f, "wb").write(small_data)
            big_f = os.path.join(tmp, "big5m.bin")
            big_data = (os.urandom(4096) * 1280)  # 5.24 MB
            open(big_f, "wb").write(big_data)

            r_h = sess.ops([
                {"op": "hash_file", "path": "empty.bin"},
                {"op": "hash_file", "path": "small.txt"},
                {"op": "hash_file", "path": "big5m.bin"},
            ], cwd=tmp)
            th_txt = r_h["result"]["content"][0]["text"]
            assert r_h["result"]["isError"] is False, th_txt
            assert hashlib.sha256(b"").hexdigest() in th_txt, th_txt
            assert hashlib.sha256(small_data).hexdigest() in th_txt, th_txt
            assert hashlib.sha256(big_data).hexdigest() in th_txt, th_txt
            assert "[cm #1 |" in th_txt and "tok (sess" in th_txt, th_txt  # Meter verified!

            r_cmh = sess.sh("cm hash small.txt", cwd=tmp)
            assert hashlib.sha256(small_data).hexdigest() in r_cmh["result"]["content"][0]["text"], r_cmh

            # 2. Native Windows winsqlite3.dll (read-only guard + write + parameterized SELECT)
            r_sq_w = sess.ops([
                {"op": "sqlite_query", "path": "test.db", "sql": "CREATE TABLE kv(id INTEGER PRIMARY KEY, k TEXT, v INTEGER)", "write": True},
                {"op": "sqlite_query", "path": "test.db", "sql": "INSERT INTO kv(k, v) VALUES (?, ?)", "params": ["alpha", 42], "write": True},
                {"op": "sqlite_query", "path": "test.db", "sql": "INSERT INTO kv(k, v) VALUES (?, ?)", "params": ["beta", 99], "write": True},
                {"op": "sqlite_query", "path": "test.db", "sql": "SELECT k, v FROM kv WHERE v >= ? ORDER BY id", "params": [40]},
            ], cwd=tmp)
            tsq = r_sq_w["result"]["content"][0]["text"]
            assert r_sq_w["result"]["isError"] is False, tsq
            assert '"k":"alpha","v":42' in tsq and '"k":"beta","v":99' in tsq, tsq

            # Read-only enforcement: INSERT without write:true MUST fail! + cm sql in-process
            r_sq_ro = sess.ops({"op": "sqlite_query", "path": "test.db", "sql": "INSERT INTO kv(k, v) VALUES ('hack', 1)"}, cwd=tmp)
            assert r_sq_ro["result"]["isError"] is True, r_sq_ro
            r_cmsql = sess.sh('cm sql test.db "SELECT k, v FROM kv ORDER BY id"', cwd=tmp)
            assert r_cmsql["result"]["isError"] is False and '"k":"alpha"' in r_cmsql["result"]["content"][0]["text"], r_cmsql

            # 3. Native RFC-4180 CSV -> JSON + cm csv in-process
            csv_f = os.path.join(tmp, "data.csv")
            open(csv_f, "w", encoding="utf-8").write('name,note,score\n"Alice","hi, world",95\nBob,ok,88\n')
            r_csv = sess.ops({"op": "read_csv", "path": "data.csv"}, cwd=tmp)
            t_csv = r_csv["result"]["content"][0]["text"]
            assert r_csv["result"]["isError"] is False and '"name":"Alice"' in t_csv and '"note":"hi, world"' in t_csv, t_csv
            r_cmcsv = sess.sh("cm csv data.csv 10", cwd=tmp)
            assert r_cmcsv["result"]["isError"] is False and '"name":"Bob"' in r_cmcsv["result"]["content"][0]["text"], r_cmcsv

            # 4. which, env, port_open, cm port
            with socket.socket() as s_unused:
                s_unused.bind(("127.0.0.1", 0))
                closed_port = s_unused.getsockname()[1]
            r_sys = sess.ops([
                {"op": "which", "cmd": "cmd"},
                {"op": "env", "name": "SystemRoot"},
                {"op": "port_open", "host": "127.0.0.1", "port": port},
                {"op": "port_open", "host": "127.0.0.1", "port": closed_port},
            ], cwd=tmp)
            t_sys = r_sys["result"]["content"][0]["text"]
            assert r_sys["result"]["isError"] is False, t_sys
            assert "cmd.exe" in t_sys.lower() and "=== [2] port_open ===\ntrue" in t_sys and "=== [3] port_open ===\nfalse" in t_sys, t_sys
            r_cmp = sess.sh(f"cm port 127.0.0.1 {port}", cwd=tmp)
            assert "open" in r_cmh["result"]["content"][0]["text"] or "open" in r_cmp["result"]["content"][0]["text"], r_cmp
            assert "open" in r_cmp["result"]["content"][0]["text"], r_cmp

            # 5. HTTP fetch (GET + pick, HTML-to-text, POST) + binary download
            r_net = sess.ops([
                {"op": "fetch", "url": f"http://127.0.0.1:{port}/ping", "pick": "ok,items[].name"},
                {"op": "fetch", "url": f"http://127.0.0.1:{port}/page"},
                {"op": "fetch", "url": f"http://127.0.0.1:{port}/echo", "method": "POST", "body": '{"k":7}'},
                {"op": "download", "url": f"http://127.0.0.1:{port}/blob", "path": "dl.bin"},
                {"op": "hash_file", "path": "dl.bin"},
            ], cwd=tmp)
            t_net = r_net["result"]["content"][0]["text"]
            assert r_net["result"]["isError"] is False, t_net
            assert "Hello World" in t_net and "ignored()" not in t_net, t_net
            assert '"k": 7' in t_net or '"k":7' in t_net, t_net
            assert hashlib.sha256(b"BIN12345_VYN_PURE").hexdigest() in t_net, t_net

            # 5b. Standalone Pure Vyn web_search (ops + cm search)
            r_ws = sess.ops({"op": "web_search", "query": "vyn code mode", "max_results": 5}, cwd=tmp)
            t_ws = r_ws["result"]["content"][0]["text"]
            assert r_ws["result"]["isError"] is False and "Vyn Code Mode — https://example.com/vyn" in t_ws and "Fast & exact AVX2 MCP runtime." in t_ws, t_ws
            r_cms = sess.sh("cm search -n 2 vyn freehand", cwd=tmp)
            t_cms = r_cms["result"]["content"][0]["text"]
            assert r_cms["result"]["isError"] is False and "Freehand Paper — https://example.org/freehand" in t_cms, t_cms

            # 6. 4-core parallel sh_many
            r_shm = sess.ops({"op": "sh_many", "cmds": ["echo P1", "echo P2", "echo P3", "echo P4"]}, cwd=tmp)
            t_shm = r_shm["result"]["content"][0]["text"]
            assert r_shm["result"]["isError"] is False and all(f"P{k}" in t_shm for k in (1, 2, 3, 4)), t_shm

            # 7. Native Win32 BgStore (bg_run -> bg_wait -> bg_status -> bg_kill + reset)
            r_bg1 = sess.ops({"op": "bg_run", "cmd": "echo BG_HELLO_VYN"}, cwd=tmp)
            t_bg1 = r_bg1["result"]["content"][0]["text"]
            assert r_bg1["result"]["isError"] is False and "bg-1" in t_bg1, t_bg1
            r_bgw = sess.ops({"op": "bg_wait", "id": "bg-1", "timeout": 10}, cwd=tmp)
            t_bgw = r_bgw["result"]["content"][0]["text"]
            assert r_bgw["result"]["isError"] is False and '"done":true' in t_bgw and "BG_HELLO_VYN" in t_bgw, t_bgw
            r_bgk = sess.ops({"op": "bg_kill", "id": "all"}, cwd=tmp)
            assert r_bgk["result"]["isError"] is False and "killed: 1" in r_bgk["result"]["content"][0]["text"], r_bgk

            # Long-running bg job killed cleanly by exec(reset=True)
            sess.ops({"op": "bg_run", "cmd": "ping -n 30 127.0.0.1"}, cwd=tmp)
            r_rst = sess.reset()
            assert r_rst["result"]["isError"] is False
            r_bgs = sess.ops({"op": "bg_status"}, cwd=tmp)
            assert r_bgs["result"]["content"][0]["text"].startswith("[]"), r_bgs

            # 8. Persistent snippets (save -> list -> run -> delete)
            r_sn = sess.ops([
                {"op": "snippet_save", "name": "greet", "ops": [{"op": "sh", "cmd": "echo SNIP_OK"}]},
                {"op": "snippet_list"},
                {"op": "snippet_run", "name": "greet"},
                {"op": "snippet_delete", "name": "greet"},
                {"op": "snippet_list"},
            ], cwd=tmp)
            t_sn = r_sn["result"]["content"][0]["text"]
            assert r_sn["result"]["isError"] is False and "SNIP_OK" in t_sn and "deleted snippet 'greet'" in t_sn, t_sn

            # 9. Native x64 Vyn execution mode (`exec(vyn=...)`)
            t_v0 = time.perf_counter()
            r_vyn = sess.vyn('mut s := 0\nmut i := 1\nwhile i <= 100 { s += i; i += 1 }\nprintln(f"VYN_SUM={s}")', cwd=tmp)
            vyn_ms = (time.perf_counter() - t_v0) * 1000
            t_vyn = r_vyn["result"]["content"][0]["text"]
            print(f"vyn native x64 ({vyn_ms:.1f}ms):", t_vyn.splitlines()[0])
            assert r_vyn["result"]["isError"] is False and "VYN_SUM=5050" in t_vyn, t_vyn

            print("v5_native_superpowers: OK")
        finally:
            sess.close()
            httpd.shutdown()


MOCK_MCP_SERVER = r"""
import json, os, sys

TOOLS = [
    {
        "name": "add_numbers",
        "description": "Add two integers a and b.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "a": {"type": "integer"},
                "b": {"type": "integer", "default": 0},
            },
            "required": ["a"],
        },
    },
    {
        "name": "echo-json",
        "description": "Echo payload back as JSON text.",
        "inputSchema": {
            "type": "object",
            "properties": {"msg": {"type": "string"}},
            "required": ["msg"],
        },
    },
    {
        "name": "fail_tool",
        "description": "Always returns an MCP error.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]

for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    req = json.loads(line)
    if "id" not in req:
        continue
    m = req.get("method")
    rid = req.get("id")
    p = req.get("params") or {}
    if m == "initialize":
        resp = {"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": p.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}}, "serverInfo": {"name": "mock-srv", "version": "1.0"}}}
    elif m == "tools/list":
        resp = {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}}
    elif m == "tools/call":
        name = p.get("name")
        args = p.get("arguments") or {}
        if name == "add_numbers":
            out = {"sum": int(args["a"]) + int(args.get("b", 0)), "pid": os.getpid()}
            resp = {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": json.dumps(out)}]}}
        elif name == "echo-json":
            resp = {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": json.dumps({"msg": args.get("msg")}, ensure_ascii=False)}]}}
        elif name == "fail_tool":
            resp = {"jsonrpc": "2.0", "id": rid, "result": {"isError": True, "content": [{"type": "text", "text": "boom from upstream"}]}}
        else:
            resp = {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Unknown tool"}}
    else:
        resp = {"jsonrpc": "2.0", "id": rid, "result": {}}
    sys.stdout.write(json.dumps(resp) + "\n")
    sys.stdout.flush()
"""


def test_mcp_hub_and_parallel():
    with tempfile.TemporaryDirectory() as tmp:
        mock_path = os.path.join(tmp, "mock_mcp.py")
        cfg_path = os.path.join(tmp, "upstreams.json")
        with open(mock_path, "w", encoding="utf-8") as fh:
            fh.write(MOCK_MCP_SERVER)
        cfg = {
            "mcpServers": {
                "code-mode": {"command": SERVER, "args": []},
                "disabled-srv": {"command": sys.executable, "args": ["-u", mock_path], "disabled": True},
                "mock-a": {"command": sys.executable, "args": ["-u", mock_path]},
                "mock-b": {"command": sys.executable, "args": ["-u", mock_path]},
            }
        }
        with open(cfg_path, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)

        cache_path = os.path.join(tmp, "mcp_cache.json")
        sess = _McpSession({"CODE_MODE_MCP_CONFIG": cfg_path, "CODE_MODE_MCP_CACHE_PATH": cache_path, "CODE_MODE_NO_METER": "1"})
        try:
            init = sess.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test"}})
            instr = init["result"]["instructions"]
            assert "mock-a" in instr and "mock-b" in instr and "disabled-srv" not in instr, instr

            r_disc = sess.ops([
                {"op": "mcp_servers"},
                {"op": "mcp_search", "query": "addNumbers"},
                {"op": "mcp_stubs", "server": "mock-a"},
                {"op": "mcp_describe", "target": "mock-a/add_numbers"},
                {"op": "mcp_call", "target": "mock-a/echo-json", "arguments": {"msg": "xin chào"}},
            ])
            td = r_disc["result"]["content"][0]["text"]
            assert r_disc["result"]["isError"] is False, td
            assert "mock-a/add_numbers(a: int" in td and "xin chào" in td, td

            # Interleaved 50-call multi-server `mcp_parallel` preserving exact order 0..49
            calls = [
                {"target": f"{'mock-a' if i % 2 == 0 else 'mock-b'}/add_numbers", "arguments": {"a": i, "b": 100}}
                for i in range(50)
            ]
            t0 = time.perf_counter()
            r_par = sess.ops({"op": "mcp_parallel", "calls": calls})
            par_ms = (time.perf_counter() - t0) * 1000
            assert r_par["result"]["isError"] is False, r_par
            arr = json.loads(r_par["result"]["content"][0]["text"])
            assert len(arr) == 50, len(arr)
            for i, item in enumerate(arr):
                assert item["sum"] == i + 100, (i, item)
            pid_a_before = arr[0]["pid"]
            pid_b_before = arr[1]["pid"]
            assert pid_a_before != pid_b_before
            print(f"mcp_parallel (50 interleaved across 2 servers): {par_ms:.2f}ms OK")

            # Upstream servers stay warm across reset
            sess.reset()
            r_after = sess.ops({"op": "mcp_call", "target": "mock-a/add_numbers", "arguments": {"a": 1, "b": 2}})
            pid_a_after = json.loads(r_after["result"]["content"][0]["text"])["pid"]
            assert pid_a_before == pid_a_after, (pid_a_before, pid_a_after)

            # Error propagation + signature hint + unified `cm mcp` in-process from `sh`!
            r_cmm = sess.sh("cm mcp call mock-a/add_numbers '{\"a\":20,\"b\":22}'")
            assert r_cmm["result"]["isError"] is False and '"sum":42' in r_cmm["result"]["content"][0]["text"].replace(" ", ""), r_cmm
            r_fail = sess.ops({"op": "mcp_call", "target": "mock-a/fail_tool", "arguments": {}})
            assert r_fail["result"]["isError"] is True and "boom from upstream" in r_fail["result"]["content"][0]["text"]
        finally:
            sess.close()

        # Session 2: disk schema cache allows search/describe with 0 upstream process spawns
        sess2 = _McpSession({"CODE_MODE_MCP_CONFIG": cfg_path, "CODE_MODE_MCP_CACHE_PATH": cache_path, "CODE_MODE_NO_METER": "1"})
        try:
            sess2.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test2"}})
            rc = sess2.ops([
                {"op": "mcp_servers"},
                {"op": "mcp_search", "query": "add"},
                {"op": "mcp_servers"},
            ])
            tc = rc["result"]["content"][0]["text"]
            assert rc["result"]["isError"] is False and "mock-a/add_numbers" in tc, tc
            assert '"connected":false' in tc.replace(" ", "") and '"cached":true' in tc.replace(" ", ""), tc
            print("mcp_cache_zero_spawn: OK")
        finally:
            sess2.close()


def test_vyn_cli_installer():
    prev = subprocess.run([SERVER, "--preview"], capture_output=True, text=True, check=True)
    assert "100% Pure Vyn" in prev.stdout and "worker.py" not in prev.stdout and "code_mode_core.dll" not in prev.stdout, prev.stdout
    with tempfile.TemporaryDirectory() as tmp:
        cfg_dir = os.path.join(tmp, ".gemini", "config")
        os.makedirs(cfg_dir)
        cfg_path = os.path.join(cfg_dir, "mcp_config.json")
        with open(cfg_path, "w", encoding="utf-8") as fh:
            json.dump({"mcpServers": {"alpha-srv": {"command": "echo", "args": ["hi"]}}}, fh)
        env = os.environ.copy()
        env["USERPROFILE"] = tmp
        env["HOME"] = tmp
        env["APPDATA"] = os.path.join(tmp, "AppData", "Roaming")
        subprocess.run([SERVER, "--write", "--wrap-mcp"], env=env, capture_output=True, text=True, check=True)
        with open(cfg_path, "r", encoding="utf-8") as fh:
            after_wrap = json.load(fh)
        assert list(after_wrap["mcpServers"].keys()) == ["code-mode"], after_wrap
        with open(os.path.join(cfg_dir, "code-mode-upstreams.json"), "r", encoding="utf-8") as fh:
            ups = json.load(fh)
        assert "alpha-srv" in ups["mcpServers"], ups
        assert os.path.isfile(os.path.join(cfg_dir, "plugins", "code-mode", "rules", "AGENTS.md"))
        subprocess.run([SERVER, "--unwrap-mcp"], env=env, capture_output=True, text=True, check=True)
        with open(cfg_path, "r", encoding="utf-8") as fh:
            after_unwrap = json.load(fh)
        assert "alpha-srv" in after_unwrap["mcpServers"] and "code-mode" in after_unwrap["mcpServers"], after_unwrap
        print("cli_installer: OK")


def main():
    test_core_ops_and_sh()
    test_v5_native_superpowers()
    test_mcp_hub_and_parallel()
    test_vyn_cli_installer()
    print("ALL CHECKS PASSED")


if __name__ == "__main__":
    main()
