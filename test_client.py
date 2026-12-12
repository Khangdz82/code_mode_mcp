#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Comprehensive smoke & integration test for Code Mode Antigravity over MCP stdio JSON-RPC."""
import http.server
import json
import os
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
            body = json.dumps({"ok": True, "query": self.path}).encode("utf-8")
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
        elif self.path.startswith("/blob"):
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.end_headers()
            self.wfile.write(b"BIN12345")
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

    def ax_exec(self, ops, cwd=None, max_output=24000, timeout=None):
        args = {"ops": ops, "max_output": max_output}
        if cwd is not None:
            args["cwd"] = cwd
        if timeout is not None:
            args["timeout"] = timeout
        return self.rpc("tools/call", {"name": "ax_exec", "arguments": args})

    def py_exec(self, code, cwd=None, timeout=60):
        args = {"code": code, "timeout": timeout}
        if cwd is not None:
            args["cwd"] = cwd
        return self.rpc("tools/call", {"name": "py_exec", "arguments": args})

    def py_reset(self):
        return self.rpc("tools/call", {"name": "py_reset", "arguments": {}})

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=10)
        assert self.proc.returncode == 0, self.proc.returncode


def test_core_repl():
    sess = _McpSession({"CODE_MODE_NO_UPSTREAMS": "1"})
    try:
        init = sess.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test"}})
        print("initialize:", init["result"]["serverInfo"], "| protocol:", init["result"]["protocolVersion"])

        tools = [t["name"] for t in sess.rpc("tools/list")["result"]["tools"]]
        print("tools:", tools)
        assert tools == ["ax_exec", "py_exec", "py_reset"], tools

        # Pure Vyn zero-Python cold call (no worker spawned yet)
        t_ax0 = time.perf_counter()
        ax1 = sess.ax_exec({"op": "stat", "path": "vyn.toml"}, cwd=BASE)
        ax_ms = (time.perf_counter() - t_ax0) * 1000
        ax1_txt = ax1["result"]["content"][0]["text"]
        print(f"ax_exec #1 cold ({ax_ms:.2f}ms):", ax1_txt)
        assert ax1["result"]["isError"] is False and "file size=" in ax1_txt

        # Batch native ops in pure Vyn + $prev/$0 chaining + paths_from + find_symbols
        with tempfile.TemporaryDirectory() as ax_tmp:
            axb = sess.ax_exec([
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
            ], cwd=ax_tmp)
            axb_txt = axb["result"]["content"][0]["text"]
            assert axb["result"]["isError"] is False, axb_txt
            assert "1: ONE" in axb_txt and "2: TWO" in axb_txt and "ax_sh_ok" in axb_txt, axb_txt
            assert "got:ax_sh_ok" in axb_txt and "function ax_sym_fn" in axb_txt and "class AxSymCls" in axb_txt, axb_txt
            assert "-- sub/c.txt --" in axb_txt, axb_txt

            # Regression: anchored regex, multi-branch alternation, subdir traversal, files_only with ^, glob top-only vs recursive, append, deletion edit, & parallel waves
            axr = sess.ax_exec([
                {"op": "create_file", "path": "nested/deep.vyn", "content": "// hdr\r\nfn target_one() {\r\n    check_stmt(1)\r\n}\r\n    fn indented_skip()\r\n"},
                {"op": "create_file", "path": ".env", "content": "K=1\n"},
                {"op": "write", "path": "a.txt", "content": "FOUR\n", "append": True},
                {"op": "grep", "path": ".", "pattern": "^fn ", "files_only": True},
                {"op": "grep", "path": "nested/deep.vyn", "pattern": "^fn target_one|check_stmt|missing_alt"},
                {"op": "grep", "path": "nested/deep.vyn", "pattern": "^fn "},
                {"op": "grep", "path": ".", "pattern": "check_stmt\\(1\\)$"},
                {"op": "glob", "pattern": "*.vyn", "path": "."},
                {"op": "glob", "pattern": "nested/*.vyn", "path": "."},
                {"op": "glob", "pattern": ".env", "path": "."},
                {"op": "read", "path": "a.txt"},
            ], cwd=ax_tmp)
            axr_txt = axr["result"]["content"][0]["text"]
            assert axr["result"]["isError"] is False, axr_txt
            assert "nested/deep.vyn" in axr_txt and "@deep.vyn\n2: fn target_one()" in axr_txt and "3:     check_stmt(1)" in axr_txt, axr_txt
            assert "deep.vyn:2: fn target_one()" in axr_txt and "indented_skip" not in axr_txt, axr_txt
            assert "=== [7] glob ===\n\n=== [8] glob ===\nnested/deep.vyn" in axr_txt, axr_txt
            assert "=== [9] glob ===\n.env" in axr_txt and "FOUR" in axr_txt, axr_txt

            # v3.2 token-saving superpowers: silent + $var + filter + pick + read_symbol + repo_map + flat grep
            axv = sess.ax_exec([
                {"op": "glob", "pattern": "**/*.vyn", "as": "vyn_files", "silent": True},
                {"op": "read_symbol", "path": "$vyn_files", "symbols": ["target_one"]},
                {"op": "repo_map", "path": "."},
                {"op": "grep", "path": "nested/deep.vyn", "pattern": "^fn target_one|check_stmt", "flat": True},
            ], cwd=ax_tmp)
            axv_txt = axv["result"]["content"][0]["text"]
            assert axv["result"]["isError"] is False, axv_txt
            assert "=== [0]" not in axv_txt and "@deep.vyn:2-4 (function target_one)" in axv_txt, axv_txt
            assert "deep.vyn (5L): target_one, indented_skip" in axv_txt and "deep.vyn:2: fn target_one()" in axv_txt, axv_txt

            # v3.4 token-saving & 1-request breakthroughs: search_replace (dry_run + apply), edit_many, dedup_lines, read_many(symbols), sh_many, hash_file/wc/read_csv/sqlite_query, Smart Spillover Error Digest!
            ax34 = sess.ax_exec([
                {"op": "create_file", "path": "sr1.py", "content": "def helper_v3():\n    return old_token + old_token\n"},
                {"op": "create_file", "path": "sr2.py", "content": "def helper_v3():\n    return old_token\n"},
                {"op": "search_replace", "path": ".", "glob_filter": "*.py", "old": "old_token", "new": "new_token", "dry_run": True},
                {"op": "search_replace", "path": ".", "glob_filter": "*.py", "old": "old_token", "new": "new_token"},
                {"op": "edit_many", "files": [
                    {"path": "sr1.py", "old": "new_token + new_token", "new": "final_1"},
                    {"path": "sr2.py", "edits": [{"old": "new_token", "new": "final_2"}]},
                ]},
                {"op": "read_many", "paths": ["sr1.py", "sr2.py"], "symbols": ["helper_v3"]},
                {"op": "create_file", "path": "noisy.log", "content": ("WARN: deprecated\n" * 50) + "ERROR: boom at L51\n" + ("WARN: deprecated\n" * 50)},
                {"op": "read", "path": "noisy.log", "dedup_lines": True},
                {"op": "sh_many", "cmds": ["echo SM_1", "echo SM_2"]},
                {"op": "wc", "path": "sr1.py"},
                {"op": "hash_file", "path": "sr1.py"},
                {"op": "create_file", "path": "t.csv", "content": "k,v\na,1\nb,2\n"},
                {"op": "read_csv", "path": "t.csv"},
                {"op": "sqlite_query", "path": "s.db", "sql": "CREATE TABLE t(x INTEGER)", "write": True},
                {"op": "sqlite_query", "path": "s.db", "sql": "INSERT INTO t VALUES (?)", "params": [77], "write": True},
                {"op": "sqlite_query", "path": "s.db", "sql": "SELECT x FROM t"},
            ], cwd=ax_tmp)
            t34 = ax34["result"]["content"][0]["text"]
            assert ax34["result"]["isError"] is False, t34
            assert "[dry_run] Total: 3 repl(s) in 2 file(s)" in t34 and "Total: 3 repl(s) in 2 file(s)" in t34, t34
            assert "final_1" in t34 and "final_2" in t34 and "[x100] WARN: deprecated" in t34, t34
            assert "SM_1" in t34 and "SM_2" in t34 and '"k":"a","v":"1"' in t34 and '[{"x":77}]' in t34, t34

            # Smart Spillover Error Digest on huge read
            big_l = [f"INFO line {i:04d} " + ("z" * 40) for i in range(400)]
            big_l[199] = "ERROR: missing semicolon at main.vyn:200"
            sess.ax_exec({"op": "create_file", "path": "big_err.log", "content": "\n".join(big_l)}, cwd=ax_tmp)
            r_sp = sess.ax_exec({"op": "read", "path": "big_err.log"}, cwd=ax_tmp, max_output=2000)
            t_sp = r_sp["result"]["content"][0]["text"]
            assert r_sp["result"]["isError"] is False and "400L | 1 err@L200 | full=out_1: read_out" in t_sp, t_sp

        # Lazy Python worker startup + persistent REPL checks
        t0 = time.perf_counter()
        r1 = sess.py_exec("import os\nx = 41\nprint(os.getcwd())", cwd=BASE)
        first_ms = (time.perf_counter() - t0) * 1000
        t1_text = r1["result"]["content"][0]["text"]
        print(f"py_exec #1 ({first_ms:.1f}ms):", t1_text.replace("\n", " | "))
        assert os.path.normcase(BASE) in os.path.normcase(t1_text)

        t0 = time.perf_counter()
        r2 = sess.py_exec("print(x + 1, os.getcwd())")
        warm_ms = (time.perf_counter() - t0) * 1000
        t2_text = r2["result"]["content"][0]["text"]
        print(f"py_exec #2 ({warm_ms:.1f}ms):", t2_text.replace("\n", " | "))
        assert "42" in t2_text and os.path.normcase(BASE) in os.path.normcase(t2_text)

        r3 = sess.py_exec("1", cwd=os.path.join(BASE, "_does_not_exist_"))
        assert r3["result"]["isError"] is True

        r4 = sess.py_exec("print('before error')\nraise ValueError('test error')")
        assert r4["result"]["isError"] is True
        assert "before error" in r4["result"]["content"][0]["text"]

        r_feat = sess.py_exec(
            "import inspect, subprocess, sys\n"
            "assert sys.stdout.encoding == 'utf-8'\n"
            "sys.stdout.buffer.write(b'buf_ok\\n')\n"
            "def _f(x): return x + 1\n"
            "assert 'return x + 1' in inspect.getsource(_f)\n"
            "p = subprocess.run([sys.executable, '-c', 'print(\"Việt Nam\")'], capture_output=True, text=True, encoding='utf-8')\n"
            "assert p.returncode == 0 and 'Việt Nam' in p.stdout, p.stderr\n"
            "print(chr(10).join(f'L{i:04d}_' + 'x'*50 for i in range(1100)))"
        )
        t_feat = r_feat["result"]["content"][0]["text"]
        assert r_feat["result"]["isError"] is False, t_feat[:300]
        assert "buf_ok" in t_feat
        assert len(t_feat) <= 32200 and "[truncated " in t_feat and "L1099_" in t_feat.splitlines()[-1] and "[value] None" not in t_feat, t_feat[-200:]
        # Zero-loss spillover verification: recover middle line L0500_ from out_2 without re-running py_exec!
        assert "full=out_2: read_out" in t_feat, t_feat
        r_spill = sess.ax_exec({"op": "read_out", "id": "out_2", "pattern": "L0500_"})
        assert r_spill["result"]["isError"] is False and "L0500_" in r_spill["result"]["content"][0]["text"], r_spill

        r_val = sess.py_exec("x + 1")
        assert r_val["result"]["isError"] is False and "[value] 42" in r_val["result"]["content"][0]["text"], r_val

        r_to = sess.py_exec("import time; time.sleep(3)", timeout=1)
        assert r_to["result"]["isError"] is True and "Timed out" in r_to["result"]["content"][0]["text"]

        # Regression: raw OS fd 1 stray writes + >4KB/>64KB scripts + large responses must never deadlock
        r_fd1 = sess.py_exec("import os\nos.write(1, b'STRAY_FD1\\nMORE_STRAY\\n')\n'A' * 12000")
        assert r_fd1["result"]["isError"] is False and "AAAA" in r_fd1["result"]["content"][0]["text"], r_fd1
        big_5k = "# " + ("x" * 5000) + "\nprint('BIG_5K_OK')"
        r_5k = sess.py_exec(big_5k)
        assert r_5k["result"]["isError"] is False and "BIG_5K_OK" in r_5k["result"]["content"][0]["text"], r_5k
        big_80k = "# " + ("y" * 80000) + "\nprint('BIG_80K_OK')"
        r_80k = sess.py_exec(big_80k)
        assert r_80k["result"]["isError"] is False and "BIG_80K_OK" in r_80k["result"]["content"][0]["text"], r_80k

        # Regression: ax_exec ls recursive=true + batch timeout enforcement
        r_ls_rec = sess.ax_exec({"op": "ls", "path": "src_vyn", "recursive": True}, cwd=BASE)
        assert r_ls_rec["result"]["isError"] is False and "main.vyn" in r_ls_rec["result"]["content"][0]["text"], r_ls_rec
        t_axto = time.perf_counter()
        r_axto = sess.ax_exec({"op": "sh", "cmd": f'"{sys.executable}" -c "import time; time.sleep(5)"'}, timeout=1)
        axto_s = time.perf_counter() - t_axto
        assert r_axto["result"]["isError"] is True and "TIMEOUT" in r_axto["result"]["content"][0]["text"], r_axto
        assert axto_s < 4.5, f"ax_exec timeout took too long: {axto_s:.2f}s"

        sess.py_reset()
        r6 = sess.py_exec("import os; print('x' in globals(), os.getcwd())")
        t6 = r6["result"]["content"][0]["text"]
        assert "False" in t6 and os.path.normcase(BASE) in os.path.normcase(t6), t6
    finally:
        sess.close()


def test_builtin_toolkit():
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _TestHttpHandler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            sess = _McpSession({"CODE_MODE_NO_UPSTREAMS": "1"})
            try:
                code = f"""
import json, os, time
# 1. write / read / read_many / edit / multi_edit / local import in cwd
write("local_mod.py", "MAGIC = 777\\n")
import local_mod
assert local_mod.MAGIC == 777
write("src/app.py", "alpha = 1\\nbeta = 2\\ngamma = 3\\n")
write("src/sub/helper.py", "def greet():\\n    return 'hi'\\n")
write("src/tieng_viet.txt", "dòng 1\\ndòng 2\\twith_tab\\nbeta = 20\\n")
# File >256KB to exercise Axon SWAR large-file buffer reallocation + read_slice
big_lines = "".join(f"L{{i:05d}} padding line text here\\n" for i in range(10000))
write("src/big_log.txt", big_lines)
assert read("src/big_log.txt", start_line=9999, end_line=10000, numbered=True) == "9999: L09998 padding line text here\\n10000: L09999 padding line text here\\n"
write(".git/ignored.py", "secret_token = 'should_skip'\\n")
write("node_modules/pkg.py", "secret_token = 'should_skip'\\n")

assert read("src/app.py", start_line=2, end_line=3, numbered=True) == "2: beta = 2\\n3: gamma = 3\\n"
many = read_many(["src/app.py", "src/sub/helper.py", "a", "b"], on_error="none")
assert many["src/app.py"].startswith("alpha") and many["a"] is None

ed = edit("src/app.py", "beta = 2", "beta = 20", show_diff=True)
assert ed["replacements"] == 1 and "-beta = 2" in ed["diff"]

# Atomic multi_edit must fail cleanly without partial write if any edit misses
try:
    multi_edit("src/app.py", [("alpha = 1", "alpha = 10"), ("missing", "x")])
    raise AssertionError("Expected ValueError")
except ValueError:
    pass
assert "alpha = 1" in read("src/app.py")

me = multi_edit("src/app.py", [("alpha = 1", "alpha = 10"), ("gamma = 3", "gamma = 30")])
assert me["replacements"] == 2
assert read("src/app.py") == "alpha = 10\\nbeta = 20\\ngamma = 30\\n"

# 2. glob / grep / ls / tree with ignore pruning & Axon SWAR fast path
write(".env", "ENV_OK=1\\n")
py_files = glob("**/*.py")
assert py_files == ["local_mod.py", "src/app.py", "src/sub/helper.py"], py_files
assert glob("*.py") == ["local_mod.py"], glob("*.py")
assert glob("src/sub/*.py") == ["src/sub/helper.py"], glob("src/sub/*.py")
assert glob(".env") == [".env"], glob(".env")

hits_lit = grep("beta = 20")
assert hits_lit.files() == ["src/app.py", "src/tieng_viet.txt"], hits_lit
hits_big = grep("L09998", glob_filter="**/*.txt")
assert len(hits_big) == 1 and hits_big[0]["line"] == 9999, hits_big
hits_icase = grep("WITH_TAB", ignore_case=True)
assert len(hits_icase) == 1 and "dòng 2\\twith_tab" in hits_icase[0]["text"], hits_icase
hits = grep("beta = 20|greet")
assert sorted(hits.files()) == ["src/app.py", "src/sub/helper.py", "src/tieng_viet.txt"], hits
assert grep("^def ", files_only=True) == ["src/sub/helper.py"]
assert len(grep("beta = 20$")) == 2
assert len(grep("secret_token")) == 0
# Regression: cross-newline regex must NEVER false-positive across line breaks!
assert len(grep(r"alpha = 10\\s+beta = 20")) == 0
assert grep(r"alpha = 10\\s+beta = 20", files_only=True) == []

assert any(e["name"] == "src" and e["type"] == "dir" for e in ls("."))
assert "helper.py" in tree(".")

# 3. sh / sh_many / parallel / pmap
r = sh([r"{sys.executable}", "-c", "import json; print(json.dumps({{'v': 99}}))"]).check()
assert r.json() == {{"v": 99}}

t_par0 = time.perf_counter()
res_many = sh_many([
    [r"{sys.executable}", "-c", "import time; time.sleep(0.15); print('one')"],
    [r"{sys.executable}", "-c", "import time; time.sleep(0.15); print('two')"],
    [r"{sys.executable}", "-c", "import time; time.sleep(0.15); print('three')"],
])
par_elapsed = time.perf_counter() - t_par0
assert [x.text for x in res_many] == ["one", "two", "three"]
assert parallel(lambda: 1 + 1, lambda: 2 + 2) == [2, 4]
assert pmap(lambda n: n * n, [2, 3, 4]) == [4, 9, 16]

# 4. bg jobs
jid = bg.run([r"{sys.executable}", "-c", "print('bg_done')"], name="bgtest")
st = bg.wait(jid, timeout=10)
assert st["done"] and st["returncode"] == 0 and "bg_done" in st["output_tail"], st

# 5. fetch, fetch_text, download, port_open, web_search (offline stub)
g = fetch("http://127.0.0.1:{port}/ping", params={{"x": "1"}})
assert g.ok and g.status == 200 and g.json()["ok"] is True
p = fetch("http://127.0.0.1:{port}/echo", method="POST", json_body={{"hello": "code-mode"}})
assert p.status == 201 and p.json() == {{"echo": {{"hello": "code-mode"}}}}
nf = fetch("http://127.0.0.1:{port}/missing")
assert not nf.ok and nf.status == 404 and nf.text == "not found"
ft = fetch_text("http://127.0.0.1:{port}/page")
assert ft["ok"] and ft["title"] == "Code Mode Page" and "ignored" not in ft["text"]
assert "Hello World" in ft["text"] and ft["links"] == [{{"text": "Docs", "url": "https://example.com/docs"}}]
dl = download("http://127.0.0.1:{port}/blob", "dl/blob.bin")
assert dl["bytes"] == 8 and read_bytes("dl/blob.bin") == b"BIN12345"
assert port_open("127.0.0.1", {port}) is True

import toolkit as _tk
_orig_fetch = _tk.fetch
try:
    def _mock_fetch(url, **kw):
        if "api.duckduckgo.com" in url:
            payload = json.dumps({{"Heading": "Axon", "AbstractText": "Axon lang", "AbstractURL": "https://axon.example/1"}}).encode()
        else:
            payload = json.dumps({{"query": {{"search": [{{"title": "Axon", "snippet": "<b>Axon</b> doc"}}]}}}}).encode()
        return _tk.FetchResult(url=url, status=200, headers={{}}, body=payload, duration_ms=1.0)
    _tk.fetch = _mock_fetch
    ws = web_search("Axon", max_results=5)
    assert len(ws) == 2 and ws[0]["source"] == "duckduckgo" and ws[1]["source"] == "wikipedia"
    assert "<b>" not in ws[1]["snippet"]
finally:
    _tk.fetch = _orig_fetch

# 6. create_file, FS ops, head/tail/stat/hash/diff, find_symbols, env/pwd/cd
cf = create_file("fs_test/created.txt", "line1\\nline2\\nline3\\n")
assert cf["created"] and cf["lines"] == 3
try:
    create_file("fs_test/created.txt", "dup")
    raise AssertionError("expected FileExistsError")
except FileExistsError:
    pass
create_file("fs_test/created.txt", "l1\\nl2\\nl3\\nl4\\n", overwrite=True)
assert head("fs_test/created.txt", 2) == "l1\\nl2\\n"
assert tail("fs_test/created.txt", 2) == "l3\\nl4\\n"
assert stat("fs_test/created.txt")["type"] == "file"
assert len(hash_file("fs_test/created.txt")) == 64
write_bytes("fs_test/raw.bin", b"\\x00\\x01XYZ")
assert read_bytes("fs_test/raw.bin", offset=2, length=3) == b"XYZ"
mkdir("fs_test/sub")
cp("fs_test/created.txt", "fs_test/sub/copied.txt")
mv("fs_test/sub/copied.txt", "fs_test/sub/moved.txt")
assert "diff_line" in diff("a\\n", "a\\ndiff_line\\n")
rm("fs_test/sub", recursive=True)
assert not stat("fs_test/sub")["exists"]
create_file("sym_sample.py", "def alpha():\\n    return 1\\n\\nclass Beta:\\n    pass\\n")
syms = [s["name"] for s in find_symbols("sym_sample.py")]
assert syms == ["alpha", "Beta"], syms
assert which(r"{sys.executable}") or which("python")
assert isinstance(env(), dict)
_orig_cwd = pwd()
assert os.path.basename(cd("fs_test")) == "fs_test"
cd(_orig_cwd)

# 7. JSON, CSV, SQLite
write_json("data/cfg.json", {{"k": [1, 2]}})
assert read_json("data/cfg.json") == {{"k": [1, 2]}}
assert read_json("data/missing.json", default={{"fallback": True}}) == {{"fallback": True}}
write("data/rows.csv", "name,val\\na,10\\nb,20\\n")
assert read_csv("data/rows.csv") == [{{"name": "a", "val": "10"}}, {{"name": "b", "val": "20"}}]
sqlite_query("data/test.db", "CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)", write=True)
sqlite_query("data/test.db", "INSERT INTO items (name) VALUES (?)", ("ok",), write=True)
assert sqlite_query("data/test.db", "SELECT name FROM items") == [{{"name": "ok"}}]
try:
    sqlite_query("data/test.db", "INSERT INTO items (name) VALUES ('ro_fail')")
    raise AssertionError("expected read-only OperationalError")
except Exception:
    pass

# 8. v3.2/v3.3 token & request-saving tools (read_symbol, trace_symbol, repo_map, pick, compact, snippets) & tools_help (48-tool suite)
sym_out = read_symbol("src/sub/helper.py", ["greet"])
assert "@helper.py:1-2 (function greet)" in sym_out and "return 'hi'" in sym_out, sym_out
rm_out = repo_map(".")
assert "helper.py (2L): greet" in rm_out, rm_out
assert pick({{"total": 2, "items": [{{"id": 1, "name": "x"}}, {{"id": 2, "name": "y"}}]}}, "total", "items[].name") == {{"total": 2, "items[].name": ["x", "y"]}}
assert "keys" in compact({{"a": {{"b": {{"c": {{"d": {{"e": 1}}}}}}}}}}, max_depth=3)
os.environ["CODE_MODE_SNIPPETS_PATH"] = os.path.join(pwd(), "data", "snippets.json")
snippets.save("double_val", "result = n * 2", "Double n")
assert snippets.run("double_val", n=21) == 42
assert snippets.delete("double_val")["deleted"] is True

help_all = tools_help()
help_lines = help_all.splitlines()
assert len(help_lines) == 48, f"expected 48 tools, got {{len(help_lines)}}:\\n{{help_all}}"
assert "read(" in help_all and "read_symbol(" in help_all and "repo_map(" in help_all and "snippets" in help_all and "mcp" in help_all
print(f"TOOLKIT_OK tools={{len(help_lines)}} sh_many_s={{par_elapsed:.3f}}")
"""
                res = sess.py_exec(code, cwd=tmp)
                out = res["result"]["content"][0]["text"]
                print("toolkit:", out)
                assert res["result"]["isError"] is False, out
                assert "TOOLKIT_OK" in out
                ax_html = sess.ax_exec({"op": "fetch", "url": f"http://127.0.0.1:{port}/page"})
                ax_ht = ax_html["result"]["content"][0]["text"]
                assert ax_html["result"]["isError"] is False and "Code Mode Page" in ax_ht and "Hello World" in ax_ht and "ignored" not in ax_ht, ax_ht
            finally:
                sess.close()
    finally:
        httpd.shutdown()
        httpd.server_close()


MOCK_MCP_SERVER = r"""#!/usr/bin/env python
import json, os, sys

TOOLS = [
    {
        "name": "add_numbers",
        "description": "Add two integers and return sum with server PID.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "a": {"type": "integer", "description": "First number"},
                "b": {"type": "integer", "description": "Second number", "default": 0},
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
            resp = {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": json.dumps({"msg": args.get("msg")})}]}}
        elif name == "fail_tool":
            resp = {"jsonrpc": "2.0", "id": rid, "result": {"isError": True, "content": [{"type": "text", "text": "boom from upstream"}]}}
        else:
            resp = {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Unknown tool"}}
    else:
        resp = {"jsonrpc": "2.0", "id": rid, "result": {}}
    sys.stdout.write(json.dumps(resp) + "\n")
    sys.stdout.flush()
"""


def test_cloudflare_mcp_hub():
    with tempfile.TemporaryDirectory() as tmp:
        mock_path = os.path.join(tmp, "mock_mcp.py")
        cfg_path = os.path.join(tmp, "upstreams.json")
        with open(mock_path, "w", encoding="utf-8") as fh:
            fh.write(MOCK_MCP_SERVER)
        cfg = {
            "mcpServers": {
                "code-mode": {"command": SERVER, "args": []},
                "disabled-srv": {"command": sys.executable, "args": ["-u", mock_path], "disabled": True},
                "mock-srv": {"command": sys.executable, "args": ["-u", mock_path]},
            }
        }
        with open(cfg_path, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)

        cache_path = os.path.join(tmp, "mcp_cache.json")
        sess = _McpSession({"CODE_MODE_MCP_CONFIG": cfg_path, "CODE_MODE_MCP_CACHE_PATH": cache_path})
        try:
            init = sess.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test"}})
            instr = init["result"]["instructions"]
            assert "mock-srv" in instr and "disabled-srv" not in instr, instr

            r1 = sess.py_exec(
                "import time\n"
                "srvs = mcp.servers()\n"
                "assert [s['name'] for s in srvs] == ['mock-srv'], srvs\n"
                "assert srvs[0]['connected'] is False\n"
                "found = mcp.search('add')\n"
                "assert len(found) == 1 and found[0]['tool'] == 'add_numbers', found\n"
                "desc = mcp.describe('mock-srv', 'add_numbers')\n"
                "assert 'a: int' in desc and 'b: int = 0' in desc, desc\n"
                "r_attr = mcp.mock_srv.add_numbers(a=10, b=32)\n"
                "assert r_attr['sum'] == 42, r_attr\n"
                "r_echo = mcp.call('mock-srv/echo-json', msg='xin chào')\n"
                "assert r_echo == {'msg': 'xin chào'}, r_echo\n"
                "par = mcp.parallel([\n"
                "    ('mock-srv/add_numbers', {'a': 1, 'b': 2}),\n"
                "    ('mock-srv', 'add_numbers', {'a': 3, 'b': 4}),\n"
                "])\n"
                "assert [p['sum'] for p in par] == [3, 7], par\n"
                "t_ka0 = time.perf_counter()\n"
                "for i in range(50):\n"
                "    assert mcp.mock_srv.add_numbers(a=i, b=1)['sum'] == i + 1\n"
                "ka_ms = (time.perf_counter() - t_ka0) * 1000\n"
                "try:\n"
                "    mcp.mock_srv.fail_tool()\n"
                "    raise AssertionError('Expected error')\n"
                "except RuntimeError as exc:\n"
                "    assert 'boom from upstream' in str(exc)\n"
                "print(f'PID_BEFORE {r_attr[\"pid\"]} KA_50_MS={ka_ms:.1f}')\n"
            )
            out1 = r1["result"]["content"][0]["text"]
            print("mcp_hub #1:", out1.replace("\n", " | "))
            assert r1["result"]["isError"] is False, out1
            pid_before = out1.split("PID_BEFORE ")[1].split()[0]

            t_par50 = time.perf_counter()
            r_par50 = sess.py_exec(
                "res = mcp.parallel([('mock-srv/add_numbers', {'a': i, 'b': 1}) for i in range(50)])\n"
                "assert len(res) == 50 and res[49]['sum'] == 50\n"
                "print('PAR_50_OK')\n"
            )
            par50_ms = (time.perf_counter() - t_par50) * 1000
            assert r_par50["result"]["isError"] is False and "PAR_50_OK" in r_par50["result"]["content"][0]["text"], r_par50
            print(f"mcp_parallel: BATCH_50_MS={par50_ms:.1f}")

            # Upstream MCP server must stay warm across py_reset + test zero-Python ax_exec MCP 50-call batch!
            sess.py_reset()
            t_axm0 = time.perf_counter()
            r_axm = sess.ax_exec([{"op": "mcp_call", "server": "mock-srv", "tool": "add_numbers", "arguments": {"a": i, "b": 1}} for i in range(50)])
            axm_ms = (time.perf_counter() - t_axm0) * 1000
            out_axm = r_axm["result"]["content"][0]["text"]
            assert r_axm["result"]["isError"] is False and f'"pid":{pid_before}' in out_axm.replace(" ", "") and '"sum":50' in out_axm.replace(" ", ""), out_axm[:400]
            r_ax_srch = sess.ax_exec([{"op": "mcp_search", "query": "add"}, {"op": "mcp_describe", "target": "mock-srv/add_numbers"}])
            assert r_ax_srch["result"]["isError"] is False and "mock-srv/add_numbers(a: int" in r_ax_srch["result"]["content"][0]["text"]
            r_ax_par = sess.ax_exec({"op": "mcp_parallel", "calls": [{"target": "mock-srv/add_numbers", "arguments": {"a": i, "b": 2}} for i in range(20)]})
            assert r_ax_par["result"]["isError"] is False
            par_arr = json.loads(r_ax_par["result"]["content"][0]["text"])
            assert len(par_arr) == 20 and par_arr[19]["sum"] == 21, par_arr[-1]
            print(f"ax_exec_mcp: 50_CALLS_MS={axm_ms:.1f} | mcp_parallel_20=OK")

            r2 = sess.py_exec("print('PID_AFTER', mcp.mock_srv.add_numbers(a=1)['pid'])")
            out2 = r2["result"]["content"][0]["text"]
            print("mcp_hub #2:", out2)
            assert r2["result"]["isError"] is False, out2
            pid_after = out2.split("PID_AFTER ")[1].strip().splitlines()[0]
            assert pid_before == pid_after, (pid_before, pid_after)
        finally:
            sess.close()

        # Session 2: verify disk schema cache lets search/describe run with 0 upstream process spawns
        sess2 = _McpSession({"CODE_MODE_MCP_CONFIG": cfg_path, "CODE_MODE_MCP_CACHE_PATH": cache_path})
        try:
            sess2.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test2"}})
            rc = sess2.py_exec(
                "srvs = mcp.servers()\n"
                "assert srvs[0]['cached'] is True and srvs[0]['connected'] is False and srvs[0]['tool_count'] == 3, srvs\n"
                "found = mcp.search('add')\n"
                "assert len(found) == 1 and found[0]['tool'] == 'add_numbers'\n"
                "assert mcp.servers()[0]['connected'] is False\n"
                "print('CACHE_ZERO_SPAWN_OK')\n"
            )
            out_c = rc["result"]["content"][0]["text"]
            print("mcp_cache:", out_c.replace("\n", " | "))
            assert rc["result"]["isError"] is False and "CACHE_ZERO_SPAWN_OK" in out_c
        finally:
            sess2.close()


def test_vyn_cli_installer():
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
    test_core_repl()
    test_builtin_toolkit()
    test_cloudflare_mcp_hub()
    test_vyn_cli_installer()
    print("ALL CHECKS PASSED")


if __name__ == "__main__":
    main()
