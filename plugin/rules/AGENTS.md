# Code Mode (`ax_exec` + `py_exec`)

- Prefer `ax_exec` (0-Python pure Axon AVX2 + `$prev`/`$0` chaining + direct `mcp_*`) for: `read`, `read_many` (`paths`/`paths_from`), `head`, `tail`, `stat`, `create_file`, `write`, `edit`, `multi_edit`, `diff`, `mkdir`, `cp`, `mv`, `rm`, `glob`, `grep`, `find_symbols`, `ls`, `tree`, `sh`, `fetch` (auto-cleans HTML), `mcp_servers`, `mcp_search`, `mcp_describe`, `mcp_call`, `mcp_reload`.
- Use `py_exec` (lazy-warmed Python + 42 globals) for vars/loops/AST/`sqlite_query`/`read_csv`/`web_search`/`download`/`hash_file`/`parallel`/`pmap`/`bg`/`mcp.parallel`.
- Batch ops in 1 call; summarize in code; `tools_help("name")` for signatures, `py_reset` when done.
