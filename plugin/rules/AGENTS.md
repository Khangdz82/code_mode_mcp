# Code Mode (`ax_exec` + `py_exec`) — Min Requests & Tokens

- **Batch into 1 `ax_exec` call** (40 0-Python AVX2 ops, `max_output<=1M`, `out_N` err-digest):
  - **Explore:** `repo_map` + `trace_symbol` + `read_symbol` / `read(ranges)` / `read_many(paths_from:"$prev", symbols:[...])`.
  - **Refactor:** `search_replace` (`dry_run:true`), `edit_many`, or `edit`/`multi_edit` + `sh`/`sh_many` (`check:true`, `stop_on_error:true`, `dedup_lines:true`) + `if_err`.
  - **Compact/MCP:** `silent:true` + `as:"v"` (`$v`), `pick`, `filter`, `dedup_lines:true`, `mcp_search` → `mcp_parallel`.
- Use `py_exec` (48 globals) only for custom Python transforms; `py_reset` when done.
