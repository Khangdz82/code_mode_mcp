# Code Mode

**Zero-Python native AVX2 execution (`ax_exec`), a lazy-warmed persistent Python 3.11 REPL (`py_exec` / `py_reset`), and Cloudflare-style progressive MCP orchestration in one lightweight binary.**

Instead of flooding agent context with dozens of raw MCP tool schemas and paying an LLM round-trip per read, grep, or shell call, Code Mode exposes **3 tools** (`ax_exec`, `py_exec`, `py_reset`, **~331 tokens total** vs Cloudflare's ~1,000-token baseline):

- **`ax_exec`** runs **31 native ops** (file, structural `read_symbol`, `repo_map`, 5-tier AVX2 `grep`, `glob`, edit, shell with ANSI/CR scrub, HTTP/HTML-to-text, zero-loss `read_out`, and pipelined upstream MCP) **100% natively in Pure Axon (`-O3 --simd=avx2 --shield`)** — **0.88 ms** cold start, 4-core lock-free parallelism, **0 Python processes**, and zero-waste `"silent": true` / `$var` / `pick` / `filter` pipelines.
- **`py_exec` / `py_reset`** spins up a persistent Python 3.11 session **lazily on first Python call** with **47 zero-import built-in tools** (including `read_symbol`, `repo_map`, `pick`, `compact`, durable `snippets`, `sqlite_query`, `read_csv`, and multi-server pipelined `mcp.parallel`).

## Why Two Tiers?

| Dimension | `ax_exec` (Pure Axon AVX2 + 4-Core Pool) | `py_exec` (Lazy Python REPL + AVX2 DLL) |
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
code-mode.exe  [Pure Axon v1.2.2 · -O3 --simd=avx2 --shield · 485 KB]
   ├── ax_exec (native_exec.ax + fast_fs.ax + fast_rx.ax + par_pool.ax)
   │     ├── 5-tier AVX2 regex engine + 4-core lock-free fork-join pool
   │     ├── Win32 UTF-16 traversal, grouped grep/symbols, read_symbol, repo_map
   │     ├── $prev / $0..$9 / $var pipelines, silent intermediates, native pick/filter, ANSI scrub
   │     ├── Zero-loss 8-slot OutStore ring cache (4 MB/slot, 500K max_output, read_out recovery)
   │     └── Direct in-process stdio-pipelined McpHub dispatch (0 Python, 0 TCP loopback)
   │
   ├── Win32 Pipe + 1ms Timer Loop (lazy-spawned on first py_exec)
   │     └── worker.py (persistent session state + 47 built-in globals, 0 `[value] None` noise)
   │           ├── toolkit.py ──► core_ax/code_mode_core.dll (AVX2 streaming & backward-seek)
   │           └── mcp_client.py (keep-alive loopback TCP + per-server pipelined mcp.parallel)
   │
   └── Native McpHub + Fingerprint Schema Cache + JSON Minifier + Typed Stubs
         ├── Stdio Upstreams (persistent pipes, 32-call out-of-order pipelined waves)
         └── HTTP / HTTPS Upstreams (std::net + std::tls / SSE)
```

## Token-Savings & Breakthroughs (v3.2.0)

| Real-World Scenario | Baseline (tok) | v3.2.0 (tok) | Saved | Latency |
|---|---:|---:|---:|---:|
| **Tool schema prompt (`tools/list`)** | ~1,000 *(Cloudflare)* | **~331** | **66.9%** | `0 ms` |
| **Inspect 2 functions in 2,600L file (`read` → `read_symbol`)** | 28,076 | **972** | **96.5%** | `1.11 ms` |
| **Full 229-file `std/` atlas (`tree`+`find_symbols` → `repo_map`)** | 65,765 | **8,177** | **87.6%** | `6.23 ms` |
| **3-step pipeline (all outputs → `silent` + `$var`)** | 361 | **26** | **92.8%** | `2.14 ms` |
| **55 KB JSON response (raw → native `pick`)** | 14,655 | **15** | **99.9%** | `1.05 ms` |
| **Noisy ANSI/CR build log (raw → auto-scrub + `filter`)** | 3,697 | **12** | **99.7%** | `54.0 ms` |
| **4-file `^fn ` grep (flat → grouped `@file`, 100% lossless)** | 2,571 | **2,280** | **11.3%** | `1.10 ms` |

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
    {"op": "mcp_stubs", "server": "axon"},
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
    ("axon/axon_targets", {}),
])

print({"hits": len(hits), "tests_ok": all(c.ok for c in checks), "mcp": len(results)})
```

## Built-in Tool Reference

### Inside `ax_exec` (31 Native Axon Ops)

| Category | Ops |
|---|---|
| **Files & Inspect** | `read`, `read_many` (`paths`/`paths_from`), `read_symbol`, `read_out` (`out_N`/`last`/`list`), `head`, `tail`, `stat` |
| **Create, Edit & FS** | `create_file`, `write`, `edit`, `multi_edit`, `diff`, `mkdir`, `cp`, `mv`, `rm` |
| **Search & Code Atlas** | `glob`, `grep` (5-tier AVX2, grouped `@file`), `find_symbols`, `repo_map`, `ls`, `tree` |
| **Shell & Web** | `sh` (ANSI/CR scrubbed unless `raw_ansi: true`), `fetch` (auto HTML-to-text unless `raw: true`) |
| **Upstream MCP** | `mcp_servers`, `mcp_search` (camelCase/partial), `mcp_stubs`, `mcp_describe`, `mcp_call`, `mcp_reload` |
| **Per-Step Modifiers** | `as` (`$var`), `silent`/`hide`, `pick`, `filter` (`invert_filter`, `filter_icase`), `head_lines`, `tail_lines`, `count_only` |

### Inside `py_exec` (47 Built-in Globals)

| Category | Functions |
|---|---|
| **Read & Inspect (8)** | `read`, `read_many`, `read_symbol`, `read_bytes`, `head`, `tail`, `stat`, `hash_file` |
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
- `CODE_MODE_DISABLE_AXON` — set `1` to force pure-Python fallback instead of `core_ax/code_mode_core.dll`.
- `CODE_MODE_PYTHON` — explicit `python.exe` path for `worker.py`.

## Repository Layout

```text
code-mode.exe             Compiled Axon v1.2.2 MCP host & CLI installer (win-x64, AVX2 + @shield)
axon.toml / axon.lock     Axon project manifest & lockfile
src_ax/                   Pure Axon host sources (main, hub, native_exec, fast_fs, fast_rx, par_pool, proc, jsonx, cli)
core_ax/                  Axon native AVX2 DLL core (code_mode_core.ax/.dll + ax_native.py)
worker.py                 Minimal persistent Python REPL subprocess (lazy-warmed)
toolkit.py                47-tool lazy-import built-in Python toolkit + Axon DLL dispatch
mcp_client.py             Worker-side keep-alive + per-server pipelined TCP proxy to Axon McpHub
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
