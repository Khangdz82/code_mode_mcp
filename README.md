# Code Mode

**Zero-Python native AVX2 execution (`ax_exec`), a lazy-warmed persistent Python 3.11 REPL (`py_exec` / `py_reset`), and Cloudflare-style progressive MCP orchestration in one lightweight binary.**

Instead of flooding agent context with dozens of raw MCP tool schemas and paying an LLM round-trip per read, grep, or shell call, Code Mode exposes **3 tools** (`ax_exec`, `py_exec`, `py_reset`, **~368 tokens total** vs Cloudflare's ~1,000-token baseline):

- **`ax_exec`** runs **32 native ops** (file, multi-range `read`, structural `read_symbol`, `trace_symbol`, `repo_map`, 5-tier AVX2 `grep`, `glob`, smart-hint `edit`, shell with ANSI/CR scrub, HTTP/HTML-to-text, zero-loss `read_out`, and pipelined upstream MCP) **100% natively in Pure Vyn (`-O3 --simd=avx2 --shield`)** — **0.91 ms** cold start, 4-core lock-free parallelism, **0 Python processes**, plus 1-request mega-batching (`for_each`/`$item`, `stop_on_error`, `if_ok`/`if_err`/`if_match`, `"silent": true`, `$var`, `pick`, `filter`).
- **`py_exec` / `py_reset`** spins up a persistent Python 3.11 session **lazily on first Python call** with **48 zero-import built-in tools** (including `read(ranges=...)`, `read_symbol`, `trace_symbol`, `repo_map`, `pick`, `compact`, durable `snippets`, `sqlite_query`, `read_csv`, and multi-server pipelined `mcp.parallel`).

## Why Two Tiers?

| Dimension | `ax_exec` (Pure Vyn AVX2 + 4-Core Pool) | `py_exec` (Lazy Python REPL + AVX2 DLL) |
|---|---|---|
| **Cold / warm latency** | **0.88 ms** cold (0 Python startup) | **134.7 ms** first call (`0.3 ms` warm) |
| **Runtime overhead** | In-process Win32 + 5-tier AVX2 + lock-free pool | Persistent pipe + keep-alive TCP bridge |
| **Repo `grep` (`std/` 229 files, `^fn \|^struct `)** | **1.43 ms** (4-core AVX2, deterministic) | `8.21 ms` regex / `5.09 ms` literal AVX2 DLL |
| **4-op anchored/multi-alt `grep` batch** | **1.35 ms** parallel across 4 files | — |
| **50 upstream MCP calls** | **2.8 ms** stdio-pipelined in-process | **3.0 ms** via multi-server pipelined `mcp.parallel` |
| **5 MB log `head` / `tail` (`n=50`)** | **0.87 ms** / **0.88 ms** (backward seek) | **0.35 ms** / **0.43 ms** (AVX2 DLL) |
| **Max output ceiling** | **`500,000` chars** + zero-loss `OutStore` (`read_out`) | **`500,000` chars** + zero-loss `OutStore` (`read_out`) |
| **Best for** | File/symbol/map/grep/glob/edit/`sh`/`fetch`/MCP pipelines & `$prev`/`$var` chains | Loops, state across turns, `snippets`, `sqlite_query`, `read_csv`, `web_search`, `hash_file`, `bg` |

## Architecture

```text
Any MCP Client (Claude Code / Cursor / Windsurf / Antigravity / Zed / Codex / Cline)
   │  MCP stdio JSON-RPC 2.0 (ax_exec, py_exec, py_reset · ~331 tokens)
   ▼
code-mode.exe  [Pure Vyn v1.2.5 · -O3 --simd=avx2 --shield · 492 KB]
   ├── ax_exec (native_exec.vyn + fast_fs.vyn + fast_rx.vyn + par_pool.vyn)
   │     ├── 5-tier AVX2 regex engine + 4-core lock-free fork-join pool
   │     ├── Win32 UTF-16 traversal, grouped grep/symbols, read_symbol, trace_symbol, repo_map
   │     ├── $prev / $0..$9 / $var pipelines, silent intermediates, for_each, stop_on_error, if_ok/if_err, native pick/filter, ANSI scrub
   │     ├── Zero-loss 8-slot OutStore ring cache (4 MB/slot, 500K max_output, read_out recovery)
   │     └── Direct in-process stdio-pipelined McpHub dispatch (0 Python, 0 TCP loopback)
   │
   ├── Win32 Pipe + 1ms Timer Loop (lazy-spawned on first py_exec)
   │     └── worker.py (persistent session state + 48 built-in globals, 0 `[value] None` noise)
   │           ├── toolkit.py ──► core_vyn/code_mode_core.dll (AVX2 streaming & backward-seek)
   │           └── mcp_client.py (keep-alive loopback TCP + per-server pipelined mcp.parallel)
   │
   └── Native McpHub + Fingerprint Schema Cache + JSON Minifier + Typed Stubs
         ├── Stdio Upstreams (persistent pipes, 32-call out-of-order pipelined waves)
         └── HTTP / HTTPS Upstreams (std::net + std::tls / SSE)
```

## Request-Reduction & Token-Savings Breakthroughs (v3.3.0)

| Real-World Workflow | Before | v3.3.0 | Saved | Latency |
|---|---:|---:|---:|---:|
| **Trace symbol def + body + callers (`trace_symbol`)** | 3–4 reqs | **1 req** | **-75% reqs** | `1.74 ms` |
| **Read 3 non-contiguous slices in 3,000L file (`ranges`)** | 3 reqs | **1 req** | **-67% reqs** | `0.99 ms` |
| **Grep + refactor 15 files (`for_each` + `$item`)** | 16 reqs | **1 req** | **-94% reqs** | `12.17 ms` |
| **Gated edit → check → verify → `if_err` handler** | 4 reqs | **1 req** | **-75% reqs** | `0.94 ms` |
| **Tool schema prompt (`tools/list`)** | ~1,000 tok *(Cloudflare)* | **~368 tok** | **-63.2% tok** | `0 ms` |
| **Inspect 2 functions in 2,600L file (`read` → `read_symbol`)** | 31,595 tok | **972 tok** | **-96.9% tok** | `1.14 ms` |
| **Full 229-file `std/` atlas (`tree`+`find_symbols` → `repo_map`)** | 65,765 tok | **8,177 tok** | **-87.6% tok** | `6.23 ms` |
| **55 KB JSON response (raw → native `pick`)** | 14,655 tok | **15 tok** | **-99.9% tok** | `1.14 ms` |
| **Noisy ANSI/CR build log (raw → auto-scrub + `filter`)** | 3,697 tok | **12 tok** | **-99.7% tok** | `53.0 ms` |

- **1-Request Pipeline Control Flow:** `for_each` (`$item`/`${item}`/`$idx`/`${idx}`), `stop_on_error` (top-level or per-step), and conditional guards (`if_ok`, `if_err` diagnostic handlers that still run after halt, `if_match`/`if_not_match`, `if_empty`/`if_nonempty`).
- **Zero-Retry Smart Diagnostics:** `edit`/`multi_edit` attach exact match lines (`L42, L118`) on ambiguity (`409`) and nearest-anchor context snippet on miss (`404`); `mcp_call` errors automatically attach `[expected: srv/tool(arg: type)]` from cache.

- **5× Higher `max_output` (`500,000` chars) + Zero-Loss `OutStore` Spillover:** Never lose data on truncation — any response exceeding `max_output` is stored intact in an 8-slot in-memory ring buffer (`out_1..out_8`, up to 4 MB/slot) and inspectable via `read_out` (line slices, AVX2 `pattern` grep, `filter`, `pick`, `head_lines`/`tail_lines`).
- **Zero-Noise Execution Pipelines:** Mark intermediate steps `"silent": true` with `"as": "var"` (`$var` bindings, intra-wave dependency safe, fail-loud on errors), plus per-step native `"pick"`, `"filter"`/`"invert_filter"`, `"head_lines"`, `"tail_lines"`, and `"count_only"`.
- **Cloudflare-Beating MCP Discovery & Pipelining:** `mcp_stubs` emits ultra-compact typed signatures (`tool(a: int, b: bool = false) # desc`), `mcp_search` splits camelCase/snake_case with automatic partial-match fallback, and `mcp.parallel` pipelines up to 32 out-of-order requests per server concurrently across multiple servers.
- **Automatic Output Compaction (100% Lossless):** Grouped `@file` output in `grep`/`find_symbols` (`flat: true` opt-out), ANSI CSI/OSC + `\r` progress-bar scrubbing in `sh` (`raw_ansi: true` opt-out), `jx_minify` on upstream MCP JSON, HTML-to-text in `fetch`, and zero `[value] None` tail waste in `py_exec`.

## Examples

### 1. Zero-Python Batch, Silent Chaining & Projection (`ax_exec`)

```json
{
  "cwd": "C:/path/to/repo",
  "ops": [
    {"op": "repo_map", "path": "src", "max_syms": 6},
    {"op": "grep", "path": "src", "pattern": "retry_limit", "files_only": true, "as": "hit", "silent": true},
    {"op": "read_symbol", "path": "$hit", "symbols": ["fetch_with_retry"]},
    {"op": "mcp_stubs", "server": "vyn"},
    {"op": "fetch", "url": "https://api.example.com/status", "pick": "status,items[].name"}
  ]
}
```

### 2. Stateful Python Workflow (`py_exec`)

All **47 tools** and `mcp` are pre-injected into Python builtins — no imports needed:

```python
hits = grep("retry_limit", glob_filter="**/*.py")
files = read_many(hits.files())

multi_edit("src/client.py", [("retry_limit = 3", "retry_limit = 5")])
checks = sh_many(["pytest -q", "ruff check src"])

tools = mcp.search("image")
results = mcp.parallel([
    ("omni-studio/ping", {}),
    ("vyn/vyn_targets", {}),
])

print({"hits": len(hits), "tests_ok": all(c.ok for c in checks), "mcp": len(results)})
```

## Built-in Tool Reference

### Inside `ax_exec` (40 Native Vyn Ops — Zero Python)

| Category | Ops |
|---|---|
| **Files & Inspect** | `read` (`ranges`), `read_many` (`paths`/`paths_from`/`symbols`), `read_symbol`, `trace_symbol`, `read_out` (`out_N`/`last`/`list` + error-line digest), `head`, `tail`, `stat`, `wc`, `hash_file` (streaming HW SHA-256), `read_csv`, `sqlite_query` (RO default) |
| **Create, Edit & Refactor** | `create_file`, `write`, `edit` (`dry_run`, smart hints), `multi_edit` (`dry_run`), `edit_many` (1-op multi-file), `search_replace` (1-op multi-file AVX2 refactor + `dry_run`), `diff` (256KB streaming identity check), `mkdir`, `cp`, `mv`, `rm` |
| **Search & Code Atlas** | `glob`, `grep` (5-tier AVX2, grouped `@file`), `find_symbols`, `repo_map`, `ls`, `tree` |
| **Shell & Web** | `sh` (ANSI/CR scrubbed unless `raw_ansi: true`), `sh_many` (4-core parallel), `fetch` (auto HTML-to-text unless `raw: true`) |
| **Upstream MCP** | `mcp_servers`, `mcp_search` (camelCase/partial + typed sigs), `mcp_stubs`, `mcp_describe`, `mcp_call` (error sig hints), `mcp_parallel` (32-way multi-server pipelined), `mcp_reload` |
| **Control Flow & Compaction** | `as` (`$var`), `silent`/`hide`, `for_each` (`$item`/`$idx`), `stop_on_error`, `if_ok`/`if_err`/`if_match`/`if_not_match`/`if_empty`/`if_nonempty`, `pick`, `filter`, `dedup_lines` (`[xN]`), `head_lines`, `tail_lines`, `count_only` |

### Inside `py_exec` (48 Built-in Globals)

| Category | Functions |
|---|---|
| **Read & Inspect (9)** | `read` (`ranges`), `read_many`, `read_symbol`, `trace_symbol`, `read_bytes`, `head`, `tail`, `stat`, `hash_file` |
| **Create, Edit & FS (10)** | `create_file`, `write`, `write_bytes`, `edit`, `multi_edit`, `diff`, `mkdir`, `cp`, `mv`, `rm` |
| **Search & Code Atlas (6)** | `glob`, `grep`, `ls`, `tree`, `find_symbols`, `repo_map` |
| **Shell & Env (6)** | `sh`, `sh_many`, `which`, `env`, `pwd`, `cd` |
| **Web & Network (5)** | `fetch`, `fetch_text`, `web_search`, `download`, `port_open` |
| **Data, Compaction & Snippets (7)** | `read_json`, `write_json`, `read_csv`, `sqlite_query`, `pick`, `compact`, `snippets` (`save`/`run`/`list`/`delete`) |
| **Concurrency (3)** | `parallel(*fns)`, `pmap(fn, items)`, `bg.run` / `bg.status` / `bg.wait` / `bg.kill` |
| **Upstream MCP (1)** | `mcp.servers()`, `mcp.search()`, `mcp.stubs()`, `mcp.describe()`, `mcp.call()`, `mcp.parallel()`, `mcp.<server>.<tool>()`, `mcp.reload()` |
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
- `CODE_MODE_DISABLE_VYN` (or `CODE_MODE_DISABLE_AXON`) — set `1` to force pure-Python fallback instead of `core_vyn/code_mode_core.dll`.
- `CODE_MODE_PYTHON` — explicit `python.exe` path for `worker.py`.

## Repository Layout

```text
code-mode.exe             Compiled Vyn v1.2.5 MCP host & CLI installer (win-x64, AVX2 + @shield)
vyn.toml / vyn.lock       Vyn project manifest & lockfile
src_vyn/                  Pure Vyn host sources (main, hub, native_exec, fast_fs, fast_rx, par_pool, proc, jsonx, cli)
core_vyn/                 Vyn native AVX2 DLL core (code_mode_core.vyn/.dll + vyn_native.py)
worker.py                 Minimal persistent Python REPL subprocess (lazy-warmed)
toolkit.py                48-tool lazy-import built-in Python toolkit + Vyn DLL dispatch
mcp_client.py             Worker-side keep-alive + per-server pipelined TCP proxy to Vyn McpHub
plugin/                   Optional client plugin metadata & compact AGENTS.md guidance
test_client.py            End-to-end MCP, AVX2 toolkit, hub, and installer test suite
```

## Build & Verify

```powershell
# Verify, test, and build native Vyn host (AVX2 + @shield)
vync check --json src_vyn/main.vyn
vync test src_vyn/hub.vyn -O3 --simd=avx2 --shield
vync build src_vyn/main.vyn -O3 --simd=avx2 --shield -o code-mode.exe

# Build native Vyn AVX2 DLL core
vync check --json core_vyn/code_mode_core.vyn
vync build core_vyn/code_mode_core.vyn -O3 --shared --simd=avx2 --shield -o core_vyn/code_mode_core.dll

# Run full integration suite (without writing __pycache__)
python -B -u test_client.py
```

## Security

- **Vyn `@shield` Hardening:** `code-mode.exe` (`12` `@shield` functions across `src_vyn/`) and `core_vyn/code_mode_core.dll` (`3` `@shield` functions) are compiled with `-O3 --simd=avx2 --shield` (`.text` MAC integrity verification, integer overflow traps, Perceus 0-GC, and `E0502` taint tracking).
- **Bridge Auth:** Loopback TCP IPC (`127.0.0.1`) is authenticated via per-session 256-bit CSPRNG token (`BCryptGenRandom` + constant-time `ct_eq_str`), stripped from child shell environments.
- **Execution Boundary:** `ax_exec` and `py_exec` execute with the host OS permissions of the launching user rather than a container sandbox. Use only in trusted workspaces.

## License

MIT — see [LICENSE](LICENSE).
