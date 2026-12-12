# Code Mode (`ax_exec` + `py_exec`) — Minimize Requests & Tokens

- **Mega-batch into 1 call** instead of sequential turns:
  - **Explore in 1 call:** `repo_map` + `trace_symbol` (defs + callers in 1 op) + `read_symbol` / `read` (`ranges: ["10-40","200-230"]`).
  - **Edit + verify in 1 call:** `edit`/`multi_edit` (`stop_on_error: true`, smart mismatch hints) + `sh` (`check: true`, `stop_on_error: true`) + diagnostic `if_err` handler.
  - **Bulk ops in 1 call:** `for_each` (`$item`/`$idx`) over `$prev`/`$var` or JSON arrays; mark intermediate steps `"silent": true`.
  - **MCP in 1-2 calls:** `mcp_search` already includes typed signatures (`srv/tool(args)`) — call `mcp_call` / `mcp.parallel` directly without extra `mcp_describe`.
- Prefer `ax_exec` (0-Python AVX2, 32 ops, `if_ok`/`if_err`/`if_match`/`for_each`/`stop_on_error`, `pick`/`filter`, `read_out` for `out_N`, `max_output<=500k`); use `py_exec` (48 globals) for complex loops, AST, SQLite, or multi-step transforms; `py_reset` when done.
