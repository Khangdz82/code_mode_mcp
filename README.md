# Code Mode for Antigravity

A native **Axon v1.2.0** MCP stdio host (`code-mode.exe`) and pre-warmed persistent Python REPL (`py_exec` / `py_reset`) built around two ideas: **Cloudflare's Code Mode (Sept 2025)** for zero-bloat progressive MCP discovery, and **Claude Code's Code Mode** for batching multi-step agent workflows into a single execution turn.

Instead of exposing dozens of raw MCP schemas and paying an LLM round-trip per file read, grep, or shell command, the agent sees **2 tools** (`py_exec`, `py_reset`) and orchestrates files, shell commands, HTTP calls, and upstream MCP servers directly in code.

## Architecture

```text
AI Agent (Antigravity / Claude Code / Cursor)
   │  MCP stdio (JSON-RPC 2.0, 2 tools: py_exec, py_reset)
   ▼
code-mode.exe  [100% Pure Axon v1.2.0, -O3 --shield]
   ├── Win32 Pipe Orchestrator ──► worker.py (pre-warmed Python REPL)
   │                                  ├── toolkit.py ──► core_ax/code_mode_core.dll (Axon SWAR)
   │                                  └── mcp_client.py (keep-alive loopback TCP)
   │                                         │
   └── Native McpHub + Schema Cache ◄────────┘
          ├── Stdio Upstreams (persistent pipes, lazy-spawned)
          └── HTTP / HTTPS Upstreams (std::net + std::tls / SSE)
```

## Measured Performance

Measured on Windows x64 (`axc 1.2.0 -O3 --shield`, Python 3.11):

| Operation | Result |
|---|---|
| Warm `py_exec` round-trip | **0.4 ms** |
| 50 sequential upstream MCP calls (keep-alive bridge) | **37.3 ms** (`~0.75 ms/call`) |
| `mcp.search` / `mcp.describe` (disk schema cache hit) | **0** upstream processes spawned |
| `grep` across repo (`**/*.ax`, Axon SWAR vs Python 8-thread) | **17.16 ms** vs 37.07 ms (**2.16x faster**) |
| `read` tail slice (`119990..120000` on 7.8 MB file) | **5.72 ms** vs 19.57 ms (**3.42x faster**) |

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
code-mode.exe             Compiled Axon v1.2.0 MCP host & CLI installer (win-x64)
axon.toml / axon.lock     Axon project manifest & lockfile
src_ax/                   Pure Axon host sources (main, hub, proc, jsonx, cli)
core_ax/                  Axon native DLL core (code_mode_core.ax/.dll + ax_native.py)
worker.py                 Minimal persistent Python REPL subprocess
toolkit.py                Built-in agent toolkit + Axon DLL dispatch
mcp_client.py             Thin worker-side proxy to Axon McpHub
plugin/                   Antigravity plugin metadata & AGENTS.md rules
test_client.py            End-to-end integration test suite
```

## Build & Verify

```powershell
# Verify and build native Axon host
axc check --json src_ax/main.ax
axc test src_ax/hub.ax --shield
axc build src_ax/main.ax -O3 --shield -o code-mode.exe

# Build native Axon SWAR DLL core
axc check --json core_ax/code_mode_core.ax
axc build core_ax/code_mode_core.ax -O3 --shared --shield -o core_ax/code_mode_core.dll

# Run full end-to-end tests (without writing __pycache__)
python -B -u test_client.py
```

## Security

- **Axon `@shield` Hardening:** Both `code-mode.exe` (`13` `@shield` hardened functions) and `core_ax/code_mode_core.dll` (`4` `@shield` hardened functions) are compiled with `-O3 --shield` (`.text` MAC integrity check, signed integer overflow traps, Perceus 0-GC, and `E0502` taint verification).
- **Bridge Auth:** The local TCP bridge (`127.0.0.1`) is authenticated with a per-session 256-bit CSPRNG token (`BCryptGenRandom` + constant-time `ct_eq_str`) and stripped from child shell environments.
- **Execution Boundary:** `py_exec` runs Python with your current OS user permissions (not an isolated sandbox). Use only in trusted workspaces.

## License

MIT — see [LICENSE](LICENSE).
