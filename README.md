# Code Mode

**Zero-Python native AVX2 execution (`ax_exec`), a lazy-warmed persistent Python 3.11 REPL (`py_exec` / `py_reset`), and Cloudflare-style progressive MCP orchestration in one lightweight binary.**

Instead of flooding agent context with dozens of raw MCP tool schemas and paying an LLM round-trip per read, grep, or shell call, Code Mode exposes **3 tools** (`ax_exec`, `py_exec`, `py_reset`):

- **`ax_exec`** runs file, search, edit, symbol extraction, shell, HTTP/HTML-to-text, and upstream MCP pipelines **100% natively in Pure Axon (`-O3 --simd=avx2 --shield`)** — **1.57 ms** cold start, **0 Python processes**, **$0/$prev pipeline chaining**.
- **`py_exec` / `py_reset`** spins up a persistent Python 3.11 session **lazily on first Python call** with **42 zero-import built-in tools** for stateful transforms, AST analysis, SQLite, CSV, and multi-threaded `parallel`/`pmap`/`bg` orchestration.

## Why Two Tiers?

| Dimension | `ax_exec` (Pure Axon AVX2) | `py_exec` (Lazy Python REPL) |
|---|---|---|
| **Cold latency** | **1.57 ms** (0 Python startup) | **138.9 ms** first call (`0.2 ms` warm) |
| **Runtime overhead** | In-process Win32 + AVX2 SIMD | Persistent pipe + keep-alive TCP bridge |
| **Repo `grep` (`5x` on `std/**/*.ax`)** | **55.9 ms** (`11.2 ms/round`) | `108.8 ms` via AVX2 DLL (`319.7 ms` pure Python) |
| **50 upstream MCP calls** | **62.6 ms** direct in-process | **63.7 ms** via `mcp.parallel` batch (`190.3 ms` sequential) |
| **Best for** | File/edit/FS/grep/glob/`find_symbols`/`sh`/`fetch`/MCP batches & `$prev` chains | Loops, state across turns, `sqlite_query`, `read_csv`, `web_search`, `hash_file`, `bg` |

## Architecture

```text
Any MCP Client (Claude Code / Cursor / Windsurf / Antigravity / Zed / Codex / Cline)
   │  MCP stdio JSON-RPC 2.0 (ax_exec, py_exec, py_reset)
   ▼
code-mode.exe  [Pure Axon v1.2.1 · -O3 --simd=avx2 --shield · 782 KB]
   ├── ax_exec (native_exec.ax + fast_fs.ax)
   │     ├── Win32 UTF-16 + AVX2 traversal, grep, glob, head/tail, symbol outline
   │     ├── $prev / $0..$9 pipeline substitution & automatic HTML-to-text cleaning
   │     └── Direct in-process McpHub dispatch (0 Python, 0 TCP loopback)
   │
   ├── Win32 Pipe + 1ms Timer Loop (lazy-spawned on first py_exec)
   │     └── worker.py (persistent session state + 42 built-in globals)
   │           ├── toolkit.py ──► core_ax/code_mode_core.dll (25.6 KB AVX2)
   │           └── mcp_client.py (keep-alive loopback TCP + single-frame batch)
   │
   └── Native McpHub + Fingerprint Schema Cache + JSON Minifier
         ├── Stdio Upstreams (persistent pipes, lazy-spawned)
         └── HTTP / HTTPS Upstreams (std::net + std::tls / SSE)
```

## Highlights & Token Efficiency

- **34.5% Smaller Prompt Footprint:** `initialize` + `tools/list` + rule instructions total **2,241 bytes** (down from `3,421 bytes`), even with `ax_exec` included alongside `py_exec` and `py_reset`.
- **Automatic Response Compaction:**
  - `jx_minify` strips pretty-print whitespace from upstream MCP JSON payloads without altering values.
  - `ax_exec` `fetch` strips `<script>`, `<style>`, `<svg>`, and HTML boilerplate automatically (pass `raw: true` for raw HTML).
  - `grep` caps minified single-line noise (`> 280 chars`) while keeping exact file paths and line numbers.
  - `max_output` defaults to `24,000` chars (configurable `1,000..100,000`) using newline-aligned head+tail truncation so bottom stack traces stay intact.
- **Pipeline Chaining Without Python (`$prev` / `$0..$9`):** Chain `glob -> read_many(paths_from="$prev")` or `sh -> create_file` in a single `ax_exec` call.
- **Fast `O(1)` Upstream Tool Lookup & Compact Discovery:** Cached tool schemas support zero-spawn `mcp_search` / `mcp_describe` and exact-name fast-path calls without re-parsing schema arrays.

## Examples

### 1. Zero-Python Batch & Chaining (`ax_exec`)

```json
{
  "cwd": "C:/path/to/repo",
  "ops": [
    {"op": "find_symbols", "path": "src"},
    {"op": "glob", "pattern": "**/*.py"},
    {"op": "read_many", "paths_from": "$prev", "end_line": 40},
    {"op": "mcp_search", "query": "image"},
    {"op": "fetch", "url": "https://example.com/docs"}
  ]
}
```

### 2. Stateful Python Workflow (`py_exec`)

All **42 tools** and `mcp` are pre-injected into Python builtins — no imports needed:

```python
hits = grep("retry_limit", glob_filter="**/*.py")
files = read_many(hits.files())

multi_edit("src/client.py", [("retry_limit = 3", "retry_limit = 5")])
checks = sh_many(["pytest -q", "ruff check src"])

tools = mcp.search("image")
results = mcp.parallel([
    ("omni-studio/ping", {}),
    ("axon/axon_targets", {}),
])

print({"hits": len(hits), "tests_ok": all(c.ok for c in checks), "mcp": len(results)})
```

## Built-in Tool Reference

### Inside `ax_exec` (26 Native Axon Ops)

| Category | Ops |
|---|---|
| **Files & Inspect** | `read`, `read_many` (`paths` or `paths_from`), `head`, `tail`, `stat` |
| **Create, Edit & FS** | `create_file`, `write`, `edit`, `multi_edit`, `diff`, `mkdir`, `cp`, `mv`, `rm` |
| **Search & Symbols** | `glob`, `grep` (AVX2/regex), `find_symbols`, `ls`, `tree` |
| **Shell & Web** | `sh`, `fetch` (auto HTML-to-text unless `raw: true`) |
| **Upstream MCP** | `mcp_servers`, `mcp_search`, `mcp_describe`, `mcp_call`, `mcp_reload` |

### Inside `py_exec` (42 Built-in Globals)

| Category | Functions |
|---|---|
| **Read & Inspect (7)** | `read`, `read_many`, `read_bytes`, `head`, `tail`, `stat`, `hash_file` |
| **Create, Edit & FS (10)** | `create_file`, `write`, `write_bytes`, `edit`, `multi_edit`, `diff`, `mkdir`, `cp`, `mv`, `rm` |
| **Search & Symbols (5)** | `glob`, `grep`, `ls`, `tree`, `find_symbols` |
| **Shell & Env (6)** | `sh`, `sh_many`, `which`, `env`, `pwd`, `cd` |
| **Web & Network (5)** | `fetch`, `fetch_text`, `web_search`, `download`, `port_open` |
| **Data & SQLite (4)** | `read_json`, `write_json`, `read_csv`, `sqlite_query` |
| **Concurrency (3)** | `parallel(*fns)`, `pmap(fn, items)`, `bg.run` / `bg.status` / `bg.wait` / `bg.kill` |
| **Upstream MCP (1)** | `mcp.servers()`, `mcp.search()`, `mcp.describe()`, `mcp.call()`, `mcp.parallel()`, `mcp.<server>.<tool>()`, `mcp.reload()` |
| **Help (1)** | `tools_help()` / `tools_help("web_search")` |

## Quick Start (Any AI Agent)

Preview detected agent configs and upstream MCP servers without modifying files:

```powershell
.\code-mode.exe --preview
```

Install automatically (creates `.bak-*` backups before writing):

```powershell
.\code-mode.exe --all          # All detected agents (Claude Code, Cursor, Windsurf, Antigravity)
.\code-mode.exe --claude       # Claude Code (~/.claude.json)
.\code-mode.exe --cursor       # Cursor (~/.cursor/mcp.json)
.\code-mode.exe --windsurf     # Windsurf (~/.codeium/windsurf/mcp_config.json)
.\code-mode.exe --write        # Gemini / Antigravity (~/.gemini/config/mcp_config.json + plugin rules)
.\code-mode.exe --print-json   # Generic MCP JSON snippet (Cline, Zed, Codex, etc.)
```

### Zero-Schema-Bloat Proxy Mode (`--wrap-mcp`)

Move all sibling MCP server entries out of your client config into `~/.gemini/config/code-mode-upstreams.json` so your agent only loads `ax_exec`, `py_exec`, and `py_reset`, discovering everything else via `mcp_search` / `mcp.search`:

```powershell
.\code-mode.exe --write --wrap-mcp
.\code-mode.exe --unwrap-mcp   # Restore original config entries anytime
```

Restart your AI client after installing.

## Environment Variables

- `CODE_MODE_MCP_CONFIG` — custom upstream MCP config path(s) (`;`-separated) or inline JSON.
- `CODE_MODE_PREWARM_MCP` — set `1` (or comma-separated server names) to pre-connect upstream MCP servers at startup.
- `CODE_MODE_PREWARM_PY` — set `1` to eagerly pre-spawn `worker.py` at boot (default is lazy-spawn on first `py_exec`).
- `CODE_MODE_MCP_CACHE` — set `0` to disable disk schema caching (`~/.gemini/config/code-mode-mcp-cache.json`).
- `CODE_MODE_DISABLE_AXON` — set `1` to force pure-Python fallback instead of `core_ax/code_mode_core.dll`.
- `CODE_MODE_PYTHON` — explicit `python.exe` path for `worker.py`.

## Repository Layout

```text
code-mode.exe             Compiled Axon v1.2.1 MCP host & CLI installer (win-x64, AVX2 + @shield)
axon.toml / axon.lock     Axon project manifest & lockfile
src_ax/                   Pure Axon host sources (main, hub, native_exec, fast_fs, proc, jsonx, cli)
core_ax/                  Axon native AVX2 DLL core (code_mode_core.ax/.dll + ax_native.py)
worker.py                 Minimal persistent Python REPL subprocess (lazy-warmed)
toolkit.py                42-tool lazy-import built-in Python toolkit + Axon DLL dispatch
mcp_client.py             Worker-side keep-alive + batch TCP proxy to Axon McpHub
plugin/                   Optional client plugin metadata & compact AGENTS.md guidance
test_client.py            End-to-end MCP, AVX2 toolkit, hub, and installer test suite
```

## Build & Verify

```powershell
# Verify, test, and build native Axon host (AVX2 + @shield)
axc check --json src_ax/main.ax
axc test src_ax/hub.ax -O3 --simd=avx2 --shield
axc build src_ax/main.ax -O3 --simd=avx2 --shield -o code-mode.exe

# Build native Axon AVX2 DLL core
axc check --json core_ax/code_mode_core.ax
axc build core_ax/code_mode_core.ax -O3 --shared --simd=avx2 --shield -o core_ax/code_mode_core.dll

# Run full integration suite (without writing __pycache__)
python -B -u test_client.py
```

## Security

- **Axon `@shield` Hardening:** `code-mode.exe` (`12` `@shield` functions across `src_ax/`) and `core_ax/code_mode_core.dll` (`3` `@shield` functions) are compiled with `-O3 --simd=avx2 --shield` (`.text` MAC integrity verification, integer overflow traps, Perceus 0-GC, and `E0502` taint tracking).
- **Bridge Auth:** Loopback TCP IPC (`127.0.0.1`) is authenticated via per-session 256-bit CSPRNG token (`BCryptGenRandom` + constant-time `ct_eq_str`), stripped from child shell environments.
- **Execution Boundary:** `ax_exec` and `py_exec` execute with the host OS permissions of the launching user rather than a container sandbox. Use only in trusted workspaces.

## License

MIT — see [LICENSE](LICENSE).
