# Code Mode v5.0 Runtime (`exec` — 100% Pure Vyn Standalone)

You have one unified execution tool, `exec`, running in-process as a single native Pure Vyn AVX2 binary (0 Python, 0 DLL, 0 TCP bridge). Pass one mode per call (optional `cwd`, `timeout<=300`, `max_output` default `128000` up to `1000000`, `stop_on_error`, `reset: true`):

- `ops`: 42 native 4-core AVX2 ops (`read`/`ranges`, `read_many`, `read_symbol`, `trace_symbol`, `read_out`, `head`, `tail`, `stat`, `wc`, `hash_file`, `read_csv`, `sqlite_query`, `create_file`, `write`, `edit`, `multi_edit`, `diff`, `mkdir`, `cp`, `mv`, `rm`, `glob`, `grep`, `find_symbols`, `repo_map`, `ls`, `tree`, `sh`, `sh_many`, `which`, `env`, `port_open`, `fetch`, `download`, `bg_run`/`status`/`wait`/`kill`, `snippet_save`/`run`/`list`/`delete`, `mcp_servers`/`search`/`stubs`/`describe`/`call`/`parallel`/`reload`) with `$prev`/`$var`, `silent`, `for_each`/`$item`, `if_ok`/`if_err`/`if_match`, `pick`/`filter`.
- `sh`: Raw shell execution (UTF-8 multiline safe) + 18 in-process 0-spawn `cm` AVX2 CLI commands (`cm grep|count|glob|trace|sym|map|syms|read|head|tail|stat|wc|ls|tree|diff|edit|hash|port`).
- `vyn`: Native x64 compiled Vyn script (`vync run`, ~26ms cold) for custom high-speed compute/ETL.

**Memory & spillover:** `$CM_DIR` is a session scratch directory you own. Any output exceeding `max_output` is saved intact to `$CM_DIR/out_N.txt` (and `read_out`). Each reply ends with `[cm #N | time | +tok (sess tok)]`.
