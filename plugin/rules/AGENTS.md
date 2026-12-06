# Code Mode (`ax_exec` + `py_exec`)

- Prefer `ax_exec` (0-Python pure Axon AVX2 + `$prev`/`$var`/`silent`/`pick`/`filter` + direct `mcp_*`) for: `read`, `read_many`, `read_symbol`, `repo_map`, `read_out`, `head`, `tail`, `stat`, `create_file`, `write`, `edit`, `multi_edit`, `diff`, `mkdir`, `cp`, `mv`, `rm`, `glob`, `grep` (grouped `@file`), `find_symbols`, `ls`, `tree`, `sh` (ANSI-scrubbed), `fetch`, `mcp_servers`, `mcp_search`, `mcp_stubs`, `mcp_describe`, `mcp_call`, `mcp_reload`.
- Use `py_exec` (lazy Python + 47 globals: `read_symbol`/`repo_map`/`pick`/`compact`/`snippets`/`sqlite_query`/`read_csv`/`web_search`/`download`/`hash_file`/`parallel`/`pmap`/`bg`/`mcp.stubs`/`mcp.parallel`) for loops, AST, and stateful transforms.
- Batch ops in 1 call; mark intermediate steps `"silent":true`; use `read_out` for spilled `out_N` results; `max_output` up to 500,000; `py_reset` when done.
