# Code Mode v4 Runtime (`exec`)

You have one unified execution tool, `exec`, running in-process on Windows with a Pure Vyn AVX2 host and a lazy persistent Python 3.11 runtime. Pass one mode per call (optional `cwd`, `timeout<=300`, `max_output` default `128000` up to `1000000`, `stop_on_error`, `reset: true`):

- `sh`: Raw shell execution (no output rewriting). A native AVX2 CLI `cm` is on `PATH` (`cm grep|count|glob|trace|sym|map|syms|read|head|tail|wc|stat|ls|tree|diff|edit`) for sub-millisecond repo ops inside pipes and scripts.
- `py`: Persistent Python session (vars/imports/cwd persist until `reset: true`) with 48 zero-import globals (`read`, `read_symbol`, `trace_symbol`, `repo_map`, `grep`, `glob`, `edit`, `multi_edit`, `diff`, `sh`, `fetch`, `pick`, `compact`, `snippets`, `sqlite_query`, `parallel`, `pmap`, `bg`, `tools_help`), `mcp.*` (`search`, `stubs`, `call`, `parallel`), and persistent `MEM` dict.
- `ops`: Zero-Python 4-core AVX2 batch (`[{op,...}]`) with `$prev`/`$var`, `silent`, `for_each`/`$item`, `if_ok`/`if_err`/`if_match`, `pick`/`filter`, and `read_out`.

**Self-managed memory & spillover:** `$CM_DIR` (`CM_DIR` in Python) is a session scratch directory you own. Any output exceeding `max_output` is saved intact to `$CM_DIR/out_N.txt` (and `read_out`). Each reply ends with a resource meter `[cm #N | time | +tok (sess tok)]`.
