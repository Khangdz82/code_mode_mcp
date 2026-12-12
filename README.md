# Code Mode × Freehand v5.1

**Two architectures unified in one 545 KB 100% Pure Vyn AVX2 binary (`code-mode.exe`) — 0 Python, 0 DLL, 0 TCP Bridge, 0 idle 1ms timers.**

Combining Cloudflare **Code Mode** (programmatic multi-step pipelines, lazy zero-schema-bloat MCP discovery, native x64 compute) with Microsoft Research **Freehand** (*arXiv:2612.02442*: 1 unified tool `exec`, zero harness cage, raw shell + fast CLI, self-managed memory, passive resource meter), `code-mode.exe` exposes **1 tool (`exec`, ~145 tokens schema)**:

- **`ops`** — **48 native 4-core AVX2 ops** (`0.2–1.5 ms` cold): FS/edit (`dry_run`)/grep/AST/repo_map, **streaming hardware x86-64 SHA-256** (constant 256 KB RAM), native Windows **`winsqlite3.dll` SQLite** (read-only default `PRAGMA query_only = ON`), **RFC-4180 CSV**, TCP **`port_open`**, HTTP **`fetch`/`download`/`web_search`**, 4-core parallel **`sh_many`**, native Win32 **`bg_*`**, persistent **`snippet_*`**, cross-turn **`MemStore`** (`mem_*` / `$mem.<key>`), on-demand **`help`**, and 32-way pipelined **`mcp_parallel`**, with `$prev`/`$var`, `silent`, `for_each`, `stop_on_error`, `if_ok`/`if_err`/`if_match`, `pick`/`filter`, and `read_out`.
- **`sh`** — Raw unmodified shell (UTF-8 multiline safe on Windows) + **25 in-process 0-spawn `cm` AVX2 CLI commands** (`cm grep|count|glob|trace|sym|map|syms|read|head|tail|stat|wc|ls|tree|diff|edit|hash|port|search|sql|csv|mem|out|mcp|help`) sharing `MemStore`, `OutStore`, `$CM_DIR`, and `McpHub` in-process (~0.2 ms!).
- **`vyn`** — Native x64 compiled Vyn script execution via direct `CreateProcessW` → `vync run` (~60 ms cold, 0 `cmd.exe`) with `$CM_DIR` access.
- **Smart Spillover Error Digest (`128K..1M`):** Oversized outputs spill intact to `$CM_DIR/out_N.txt` and automatically report total lines + exact error line numbers (`err@L142,L890`) in the truncation footer so agents jump straight to failures in 1 surgical `read_out` / `cm out` call.
- **`reset: true`** — Clears `MemStore` and stops all background jobs inline while keeping warm MCP servers.

## Architecture

```text
Any MCP Client (Antigravity / Claude Code / Cursor / Windsurf / Zed / Codex / Cline)
   │  MCP stdio JSON-RPC 2.0 — 1 unified tool `exec` (~135 tokens schema)
   ▼
code-mode.exe  [100% Pure Vyn v1.2.5 · -O3 --simd=avx2 --shield · ~1.2 MB idle RAM · ~3 ms boot]
   ├── `ops`  ──► Direct 4-core AVX2 native executor (42 ops: FS, HW SHA-256, SQLite, CSV, HTTP, bg, snippets, mcp_parallel)
   ├── `sh`   ──► 0-spawn in-process `cm` CLI (~0.3–1.5 ms) + UTF-8 multiline raw shell + `$CM_DIR`
   ├── `vyn`  ──► Native x64 Vyn script execution (`vync run`, ~26 ms cold)
   │
   ├── Self-Managed Memory & Zero-Loss Spillover (`$CM_DIR/out_N.txt` + 512KB RAM fast-path, cap 128K..1M)
   ├── Passive Resource Meter (`[cm #N | Xms | +Y tok (sess Z tok)]`, opt-out: CODE_MODE_NO_METER=1)
   └── Native Vyn McpHub + Fingerprint Schema Cache + 32-call Stdio Pipelining
```

## Built-in Tool Reference

### Inside `exec(ops=[...])` (48 Native Pure Vyn Ops)

| Category | Ops |
|---|---|
| **Files & Inspect** | `read` (`ranges`), `read_many` (`paths`/`paths_from`), `read_symbol`, `trace_symbol`, `read_out` (`out_N`/`last`/`list`), `head`, `tail`, `stat`, `wc`, `hash_file` (streaming HW SHA-256) |
| **Structured Data** | `read_csv` (RFC-4180 -> JSON), `sqlite_query` (`winsqlite3.dll`, read-only default `PRAGMA query_only = ON`, bound `params`) |
| **Create, Edit & FS** | `create_file`, `write` (atomic CSPRNG / kernel append), `edit` (`dry_run`, `show_diff`, smart 404/409 hints), `multi_edit` (`dry_run`), `diff` (256KB streaming identity check), `mkdir`, `cp`, `mv`, `rm` |
| **Search & Code Atlas** | `glob`, `grep` (5-tier AVX2, grouped `@file`), `find_symbols`, `repo_map`, `ls`, `tree`, `web_search` |
| **Shell, Env & Net** | `sh` (ANSI/CR scrubbed unless `raw_ansi: true`), `sh_many` (4-core parallel), `which`, `env`, `port_open`, `fetch` (HTML-to-text unless `raw: true`), `download` |
| **Memory, Bg & Snippets** | `mem_set`, `mem_get`, `mem_list`, `mem_del` (`$mem.<key>`), `bg_run`/`status`/`wait`/`kill`, `snippet_save`/`run`/`list`/`delete`, `help` |
| **Upstream MCP** | `mcp_servers`, `mcp_search` (camelCase/partial + typed sigs), `mcp_stubs`, `mcp_describe`, `mcp_call` (error sig hints), `mcp_parallel` (multi-server 32-way pipelined), `mcp_reload` |
| **Control Flow & Modifiers** | `as` (`$var`), `silent`/`hide`, `for_each` (`$item`/`$idx`), `stop_on_error`, `if_ok`/`if_err`/`if_match`/`if_not_match`/`if_empty`/`if_nonempty`, `pick`, `filter`, `head_lines`, `tail_lines`, `count_only` |

### Inside `exec(sh="cm ...")` (25 In-Process 0-Spawn AVX2 Commands)

`cm grep` · `cm count` · `cm glob` · `cm trace` · `cm sym` · `cm map` · `cm syms` · `cm read` · `cm head` · `cm tail` · `cm stat` · `cm wc` · `cm ls` · `cm tree` · `cm diff` · `cm edit` (`--dry-run`) · `cm hash` · `cm port` · `cm search` · `cm sql` · `cm csv` · `cm mem` · `cm out` · `cm mcp` · `cm help`

## Quick Start (Any AI Agent)

```powershell
.\code-mode.exe --preview          # Dry-run preview (configs & upstreams)
.\code-mode.exe --all              # Install into Antigravity, Claude Code, Cursor, Windsurf
.\code-mode.exe --write            # Install into Antigravity + plugin rules
.\code-mode.exe --write --wrap-mcp # Route sibling MCP servers exclusively through code-mode
.\code-mode.exe --unwrap-mcp       # Restore wrapped MCP servers back into MCP config
.\code-mode.exe --print-json       # Print generic MCP JSON snippet
```

## Environment Variables

- `CODE_MODE_MCP_CONFIG` — custom upstream MCP config path(s) (`;`-separated) or inline JSON.
- `CODE_MODE_PREWARM_MCP` — set `1` (or comma-separated server names) to pre-connect upstream MCP servers at startup.
- `CODE_MODE_MCP_CACHE` — set `0` to disable disk schema caching (`~/.gemini/config/code-mode-mcp-cache.json`).
- `CODE_MODE_NO_METER` — set `1` to hide the 1-line `[cm #N | ...]` resource meter.
- `CODE_MODE_VYNC` — explicit `vync.exe` path for `exec(vyn="...")`.
- `CODE_MODE_SNIPPETS_PATH` — custom JSON path for `snippet_*` storage (default `~/.code_mode_snippets.json`).

## Repository Layout

```text
code-mode.exe             Single standalone Pure Vyn v1.2.5 binary (win-x64, AVX2 + @shield)
vyn.toml / vyn.lock       Vyn project manifest & lockfile
src_vyn/                  100% Pure Vyn sources (main, hub, native_exec, fast_fs, fast_rx, par_pool, proc, jsonx, cli)
plugin/                   Optional client plugin metadata & compact AGENTS.md guidance
test_client.py            External end-to-end verification harness (not required at runtime)
```

## Build & Verify

```powershell
vync check --json src_vyn/main.vyn
vync test src_vyn/fast_rx.vyn -O3 --simd=avx2 --shield
vync test src_vyn/par_pool.vyn -O3 --simd=avx2 --shield
vync test src_vyn/hub.vyn -O3 --simd=avx2 --shield
vync test src_vyn/jsonx.vyn -O3 --simd=avx2 --shield
vync build src_vyn/main.vyn -O3 --simd=avx2 --shield -o code-mode.exe
```

## Security

- **Vyn `@shield` Hardening:** Compiled with `-O3 --simd=avx2 --shield` (`.text` MAC integrity verification, integer overflow traps, Perceus 0-GC, and `E0502` taint tracking).
- **SQLite Read-Only Default:** `sqlite_query` enforces `PRAGMA query_only = ON;` unless `"write": true` is explicitly passed.
- **Execution Boundary:** `exec` runs with host OS permissions of the launching user rather than a container sandbox. Use only in trusted workspaces.

## License

MIT — see [LICENSE](LICENSE).
