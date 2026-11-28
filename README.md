# Code Mode for Antigravity

A native **Axon v1.2.1 (`-O3 --simd=avx2 --shield`)** MCP stdio host ([code-mode.exe](code-mode.exe)), **zero-Python native AVX2 executor (`ax_exec`)**, and **lazy-warmed persistent Python REPL (`py_exec` / `py_reset`)** implementing Cloudflare's Code Mode (progressive MCP discovery) + multi-step turn batching.

Instead of bloating context with dozens of MCP schemas or spawning subprocesses per action, agents use **3 tools** (`ax_exec`, `py_exec`, `py_reset`): **`ax_exec`** runs file/edit/search/shell/HTTP/`mcp_*` pipelines 100% natively in Pure Axon (**2.47 ms cold**, **0 Python processes**), while **`py_exec`** provides a persistent Python 3.11 runtime with **42 built-in tools**.

## Architecture

```text
AI Agent (Antigravity / Claude Code / Cursor / Windsurf)
   │  MCP stdio JSON-RPC 2.0 (ax_exec, py_exec, py_reset)
   ▼
code-mode.exe  [100% Pure Axon v1.2.1, -O3 --simd=avx2 --shield]
   ├── ax_exec (native_exec.ax) ──► Zero-Python AVX2 fs/grep/edit/sh/fetch + direct McpHub
   ├── Win32 Pipe (lazy-spawn) ───► worker.py (persistent Python REPL, 42 built-ins)
   │                                  ├── toolkit.py ──► core_ax/code_mode_core.dll (AVX2)
   │                                  └── mcp_client.py (keep-alive TCP + batch frame)
   └── Native McpHub + Schema Cache + JSON Minifier
          ├── Stdio Upstreams (persistent pipes, lazy-spawned)
          └── HTTP / HTTPS Upstreams (std::net + std::tls / SSE)
```

## Measured Performance

Measured on Windows x64 (`axc 1.2.1-selfhosted -O3 --simd=avx2 --shield`, Python 3.11):

| Operation | Result |
|---|---|
| Cold `ax_exec` first call (0 Python processes) | **1.57 ms** (vs `295.6 ms` pre-v3.1 Python cold boot) |
| Lazy `py_exec #1` / warm `py_exec #2` | **138.9 ms** / **0.2 ms** |
| `ax_exec` 50 MCP calls (0 Python/TCP) / `mcp.parallel` batch | **62.6 ms** / **63.7 ms** (vs `190.3 ms` sequential) |
| `ax_exec` `grep` (`std/**/*.ax`, `fast_fs` AVX2 vs `tk_grep`) | **11.2 ms/round** (`55.9 ms` / 5x) vs `42.6 ms` (**3.8x faster**) |
| Token overhead (`init` + `tools/list` + `AGENTS.md`) | **2,241 bytes** (down from `3,421 bytes`, **-34.5%**) |
| Default output cap (`max_output`) | **24,000 chars** middle-truncated (head+tail, configurable) |

## Quick Start (Any AI Agent)

Preview detected agent configs and sibling upstream MCP servers without modifying any files:

```powershell
.\code-mode.exe --preview
```

One-command install into your agent(s) (creates `.bak-*` backups before editing):

```powershell
.\code-mode.exe --write              # Antigravity + plugin rules
.\code-mode.exe --claude             # Claude Code (~/.claude.json)
.\code-mode.exe --cursor             # Cursor (~/.cursor/mcp.json)
.\code-mode.exe --windsurf           # Windsurf (~/.codeium/windsurf/mcp_config.json)
.\code-mode.exe --all                # All detected agents at once
.\code-mode.exe --print-json         # Generic JSON snippet for any MCP client (Cline, Zed, Codex, etc.)
```

### Cloudflare Zero-Schema-Bloat Mode (`--wrap-mcp`)

Move all sibling MCP servers from your agent config into `~/.gemini/config/code-mode-upstreams.json` so the LLM only loads `py_exec` + `py_reset` and discovers everything else lazily via `mcp.*`:

```powershell
.\code-mode.exe --write --wrap-mcp
```

Restore original MCP entries anytime:

```powershell
.\code-mode.exe --unwrap-mcp
```

Restart your AI agent after installing.

## Example: Multi-Step Workflow in One Turn

All toolkit helpers and `mcp` are injected into Python builtins inside `py_exec` — no imports required:

```python
# 1. Find & inspect files in parallel (prunes .git, node_modules, .venv, target, etc.)
hits = grep("retry_limit", glob_filter="**/*.py")
files = read_many(hits.files())

# 2. Apply atomic multi-edit and run parallel checks
multi_edit("src/client.py", [("retry_limit = 3", "retry_limit = 5")])
checks = sh_many(["pytest -q", "ruff check src"])

# 3. Progressive upstream MCP discovery & batched calls
tools = mcp.search("image")
results = mcp.parallel([
    ("omni-studio/ping", {}),
    ("axon/axon_targets", {}),
])

print({"hits": len(hits), "tests_ok": all(c.ok for c in checks), "mcp": len(results)})
```

## Built-in API Inside `py_exec` (42 Tools)

| Group | Functions |
|---|---|
| **Read & Inspect (7)** | `read`, `read_many`, `read_bytes`, `head`, `tail`, `stat`, `hash_file` |
| **Create, Edit & FS (10)** | `create_file`, `write`, `write_bytes`, `edit`, `multi_edit`, `diff`, `mkdir`, `cp`, `mv`, `rm` |
| **Search & Symbols (5)** | `glob`, `grep`, `ls`, `tree`, `find_symbols` |
| **Shell & Env (6)** | `sh`, `sh_many`, `which`, `env`, `pwd`, `cd` |
| **Web & Network (5)** | `fetch`, `fetch_text`, `web_search`, `download`, `port_open` |
| **Data & SQLite (4)** | `read_json`, `write_json`, `read_csv`, `sqlite_query` |
| **Concurrency (3)** | `parallel(*fns)`, `pmap(fn, items)`, `bg.run` / `bg.status` / `bg.wait` / `bg.kill` |
| **Upstream MCP (1)** | `mcp.servers()`, `mcp.search(query)`, `mcp.describe(target, tool)`, `mcp.call(server, tool, **kw)`, `mcp.parallel(calls)`, `mcp.<server>.<tool>(**kw)`, `mcp.reload()` |
| **Help (1)** | `tools_help()` / `tools_help("web_search")` |

### Environment Variables

- `CODE_MODE_MCP_CONFIG` — custom upstream MCP config path(s) (`;`-separated) or inline JSON.
- `CODE_MODE_PREWARM_MCP` — set `1` (or comma-separated server names) to pre-connect upstream MCP servers at startup.
- `CODE_MODE_MCP_CACHE` — set `0` to disable disk schema caching (`~/.gemini/config/code-mode-mcp-cache.json`).
- `CODE_MODE_DISABLE_AXON` — set `1` to force pure-Python fallback instead of `core_ax/code_mode_core.dll`.
- `CODE_MODE_PYTHON` — explicit `python.exe` path for `worker.py`.

## Repository Layout

```text
code-mode.exe             Compiled Axon v1.2.1 MCP host & CLI installer (win-x64, AVX2 + @shield)
axon.toml / axon.lock     Axon project manifest & lockfile
src_ax/                   Pure Axon host sources (main, hub, native_exec, fast_fs, proc, jsonx, cli)
core_ax/                  Axon native AVX2 DLL core (code_mode_core.ax/.dll + ax_native.py)
worker.py                 Minimal persistent Python REPL subprocess
toolkit.py                42-tool lazy-import built-in toolkit + Axon DLL dispatch
mcp_client.py             Thin worker-side keep-alive + batch proxy to Axon McpHub
plugin/                   Antigravity plugin metadata & compact AGENTS.md rules
test_client.py            End-to-end integration test suite
```

## Build & Verify

```powershell
# Verify and build native Axon host
axc check --json src_ax/main.ax
axc test src_ax/hub.ax -O3 --simd=avx2 --shield
axc build src_ax/main.ax -O3 --simd=avx2 --shield -o code-mode.exe

# Build native Axon AVX2 DLL core
axc check --json core_ax/code_mode_core.ax
axc build core_ax/code_mode_core.ax -O3 --shared --simd=avx2 --shield -o core_ax/code_mode_core.dll

# Run full end-to-end tests (without writing __pycache__)
python -B -u test_client.py
```

## Security

- **Axon `@shield` Hardening:** Both `code-mode.exe` (`13` `@shield` hardened functions) and `core_ax/code_mode_core.dll` (`4` `@shield` hardened functions) are compiled with `-O3 --shield` (`.text` MAC integrity check, signed integer overflow traps, Perceus 0-GC, and `E0502` taint verification).
- **Bridge Auth:** The local TCP bridge (`127.0.0.1`) is authenticated with a per-session 256-bit CSPRNG token (`BCryptGenRandom` + constant-time `ct_eq_str`) and stripped from child shell environments.
- **Execution Boundary:** `py_exec` runs Python with your current OS user permissions (not an isolated sandbox). Use only in trusted workspaces.

## License

MIT — see [LICENSE](LICENSE).
