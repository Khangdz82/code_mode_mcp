# Code Mode (`py_exec`)

- Batch multi-file reads, searches, multi-edits, shell commands, HTTP calls, and upstream MCP calls into **one `py_exec` call** (pass `cwd` on the first call) instead of multiple round-trips.
- Built-in globals available immediately inside `py_exec` (no imports needed):
  - Files & Search: `read`, `read_many`, `write`, `edit`, `multi_edit`, `glob`, `grep`, `ls`, `tree`
  - Shell & Web: `sh`, `sh_many`, `fetch`
  - Concurrency & Background: `parallel`, `pmap`, `bg` (`bg.run`, `bg.status`, `bg.wait`, `bg.kill`)
  - Upstream MCP (Cloudflare Code Mode): `mcp.servers()`, `mcp.search(query)`, `mcp.describe(server, tool)`, `mcp.call(server, tool, **kwargs)`, `mcp.parallel([...])`, `mcp.<server>.<tool>(**kwargs)`
  - Reference: `tools_help()` or `tools_help("grep")`
- Filter and summarize data locally in Python; only `print()` concise metrics, diffs, or errors (stdout caps at 50,000 chars).
- Call `py_reset` when switching tasks to clear session variables and worker background jobs (upstream MCP connections remain warm).
