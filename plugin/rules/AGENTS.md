# Code Mode (`py_exec`)

- Batch multi-file reads, searches, multi-edits, shell commands, HTTP calls, and upstream MCP calls into **one `py_exec` call** (pass `cwd` on the first call) instead of multiple round-trips.
- 42 built-in globals available immediately inside `py_exec` (no imports needed):
  - Read & Inspect: `read`, `read_many`, `read_bytes`, `head`, `tail`, `stat`, `hash_file`
  - Create, Edit & FS: `create_file`, `write`, `write_bytes`, `edit`, `multi_edit`, `diff`, `mkdir`, `cp`, `mv`, `rm`
  - Search & Symbols: `glob`, `grep`, `ls`, `tree`, `find_symbols`
  - Shell & Env: `sh`, `sh_many`, `which`, `env`, `pwd`, `cd`
  - Web & Network: `fetch`, `fetch_text`, `web_search`, `download`, `port_open`
  - Data & SQLite: `read_json`, `write_json`, `read_csv`, `sqlite_query`
  - Concurrency & Background: `parallel`, `pmap`, `bg` (`bg.run`, `bg.status`, `bg.wait`, `bg.kill`)
  - Upstream MCP (Cloudflare Code Mode): `mcp.servers()`, `mcp.search(query)`, `mcp.describe(server, tool)`, `mcp.call(server, tool, **kwargs)`, `mcp.parallel([...])`, `mcp.<server>.<tool>(**kwargs)`
  - Reference: `tools_help()` or `tools_help("web_search")`
- Filter and summarize data locally in Python; only `print()` concise metrics, diffs, or errors (stdout caps at 50,000 chars).
- Call `py_reset` when switching tasks to clear session variables and worker background jobs (upstream MCP connections remain warm).
