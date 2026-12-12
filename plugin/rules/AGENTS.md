# Code Mode × Freehand v5.1 (`exec` — Pure Vyn)

One unified tool `exec` (`cwd`, `timeout<=300`, `max_output` 128k..1M, `stop_on_error`, `reset:true`), pass one mode:
- `ops`: 48 native AVX2 ops (FS/AST/edit `dry_run`/SHA-256/SQLite/CSV/HTTP/`web_search`/bg/snippets/MemStore/`mcp_*`) with `silent`, `$prev`/`$var`/`$mem.k`, `for_each`, `if_ok`/`if_err`, `pick`/`filter`.
- `sh`: Raw UTF-8 shell + 25 in-process 0-spawn `cm` commands (`cm grep|trace|sym|map|read|edit|search|sql|csv|mem|out|mcp|help`).
- `vyn`: Native x64 Vyn script (`vync run`, `$CM_DIR` available).

**Memory & spillover:** Use `mem_*`/`$mem.k`/`cm mem` or `$CM_DIR`. Oversized output spills intact to `$CM_DIR/out_N.txt` with exact error line numbers (`err@L...`); inspect via `read_out`/`cm out`. Call `{"op":"help"}` or `cm help <topic>` for full op reference.
