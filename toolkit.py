#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Zero-dependency built-in agent toolkit exposed inside Code Mode py_exec."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
import difflib
import inspect
import itertools
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from core_ax.ax_native import AXON_ACTIVE, ax_grep_literal, ax_read_slice, ax_walk_files

_REGEX_META = frozenset(r"\.^$+?{}[]|()")

DEFAULT_IGNORES = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        "target",
        "dist",
        "build",
        ".next",
        ".nuxt",
        ".turbo",
        ".cache",
        "coverage",
    }
)

_IS_WIN = os.name == "nt"


def _resolve_path(path):
    return os.path.abspath(os.path.expanduser(os.fspath(path)))


def _normalize_ignores(ignore):
    if not ignore:
        return frozenset()
    if isinstance(ignore, str):
        return frozenset({ignore})
    return frozenset(ignore)


def _glob_to_regex(pattern):
    """Convert a POSIX glob pattern (supporting **) to a compiled regex."""
    pat = pattern.replace("\\", "/").lstrip("./")
    i = 0
    n = len(pat)
    out = ["^"]
    while i < n:
        c = pat[i]
        if c == "*":
            if i + 1 < n and pat[i + 1] == "*":
                if i + 2 < n and pat[i + 2] == "/":
                    out.append("(?:.*/)?")
                    i += 3
                    continue
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[":
            j = i + 1
            if j < n and pat[j] in ("!", "^"):
                j += 1
            if j < n and pat[j] == "]":
                j += 1
            while j < n and pat[j] != "]":
                j += 1
            if j >= n:
                out.append(r"\[")
            else:
                stuff = pat[i + 1 : j].replace("\\", "\\\\")
                if stuff and stuff[0] == "!":
                    stuff = "^" + stuff[1:]
                out.append("[" + stuff + "]")
                i = j
        else:
            out.append(re.escape(c))
        i += 1
    out.append("$")
    return re.compile("".join(out))


def _walk_files(root=".", ignore=DEFAULT_IGNORES, include_hidden=False):
    """Yield (abs_path, rel_posix_path) under root, pruning ignored directories."""
    base = _resolve_path(root)
    if os.path.isfile(base):
        yield base, os.path.basename(base).replace("\\", "/")
        return
    if not os.path.isdir(base):
        return
    ignores = _normalize_ignores(ignore)
    stack = [(base, "")]
    while stack:
        cur_dir, rel_prefix = stack.pop()
        try:
            with os.scandir(cur_dir) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue
        subdirs = []
        for entry in entries:
            name = entry.name
            if not include_hidden and name.startswith("."):
                continue
            rel = f"{rel_prefix}/{name}" if rel_prefix else name
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                if name in ignores:
                    continue
                subdirs.append((entry.path, rel))
            else:
                yield entry.path, rel
        for sub in reversed(subdirs):
            stack.append(sub)


def read(path, start_line=None, end_line=None, numbered=False, max_chars=None, encoding="utf-8", errors="replace"):
    """Read a text file, optionally slicing 1-based inclusive line numbers or adding line prefixes."""
    target = _resolve_path(path)
    if start_line is not None and start_line < 1:
        raise ValueError("start_line must be >= 1")
    if end_line is not None and start_line is not None and end_line < start_line:
        raise ValueError("end_line must be >= start_line")

    text = None
    if (
        AXON_ACTIVE
        and encoding.lower().replace("_", "-") == "utf-8"
        and errors == "replace"
        and (start_line is not None or end_line is not None)
        and os.path.isfile(target)
    ):
        try:
            if os.path.getsize(target) <= 134217728:
                text = ax_read_slice(target, start_line=start_line or 1, end_line=end_line or 0, numbered=numbered)
        except OSError:
            text = None

    if text is None:
        with open(target, "r", encoding=encoding, errors=errors) as fh:
            if start_line is None and end_line is None and not numbered:
                text = fh.read(max_chars + 1) if max_chars else fh.read()
            else:
                start_idx = (start_line - 1) if start_line else 0
                stop_idx = end_line if end_line else None
                lines = itertools.islice(fh, start_idx, stop_idx)
                if numbered:
                    text = "".join(f"{idx}: {line}" for idx, line in enumerate(lines, start=start_idx + 1))
                else:
                    text = "".join(lines)

    if max_chars is not None and len(text) > max_chars:
        return text[:max_chars] + f"\n... [truncated {len(text) - max_chars} chars]"
    return text


def read_many(paths, max_workers=8, on_error="raise", **kwargs):
    """Read multiple files (in parallel for >3 paths) returning {path: content}."""
    path_list = list(paths)
    if on_error not in ("raise", "none"):
        raise ValueError("on_error must be 'raise' or 'none'")

    def _one(p):
        try:
            return read(p, **kwargs)
        except Exception:
            if on_error == "none":
                return None
            raise

    if len(path_list) <= 3:
        return {p: _one(p) for p in path_list}

    results = {}
    workers = max(1, min(max_workers, len(path_list)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {pool.submit(_one, p): p for p in path_list}
        ordered = {}
        for fut in as_completed(future_map):
            ordered[future_map[fut]] = fut.result()
        for p in path_list:
            results[p] = ordered[p]
    return results


def write(path, content, create_dirs=True, encoding="utf-8", append=False):
    """Write or append text to a file, creating parent directories by default."""
    target = _resolve_path(path)
    if create_dirs:
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)
    mode = "a" if append else "w"
    with open(target, mode, encoding=encoding, newline="") as fh:
        fh.write(content)
    byte_count = len(content.encode(encoding, errors="replace"))
    line_count = content.count("\n") + (1 if content and not content.endswith("\n") else 0)
    return {"path": target, "bytes": byte_count, "lines": line_count, "mode": "append" if append else "write"}


def _apply_edit(text, old, new, replace_all=False, expected_count=None, path="<memory>"):
    if not isinstance(old, str) or not old:
        raise ValueError("old must be a non-empty string")
    if not isinstance(new, str):
        raise ValueError("new must be a string")
    count = text.count(old)
    if count == 0:
        raise ValueError(f"Target string not found in {path}")
    if expected_count is not None:
        if count != expected_count:
            raise ValueError(f"Expected {expected_count} match(es) in {path}, found {count}")
        return text.replace(old, new), count
    if count > 1 and not replace_all:
        raise ValueError(f"Found {count} matches in {path}; pass replace_all=True or include more context")
    return (text.replace(old, new), count) if replace_all else (text.replace(old, new, 1), 1)


def edit(path, old, new, replace_all=False, expected_count=None, show_diff=False, encoding="utf-8"):
    """Replace exact string match in a file (safe: rejects missing or ambiguous matches)."""
    target = _resolve_path(path)
    with open(target, "r", encoding=encoding, newline="") as fh:
        before = fh.read()
    after, replacements = _apply_edit(before, old, new, replace_all=replace_all, expected_count=expected_count, path=target)
    with open(target, "w", encoding=encoding, newline="") as fh:
        fh.write(after)
    result = {"path": target, "replacements": replacements}
    if show_diff:
        result["diff"] = "".join(
            difflib.unified_diff(
                before.splitlines(keepends=True),
                after.splitlines(keepends=True),
                fromfile=f"a/{os.path.basename(target)}",
                tofile=f"b/{os.path.basename(target)}",
            )
        )
    return result


def multi_edit(path, edits, show_diff=False, encoding="utf-8"):
    """Apply multiple edits atomically in memory before writing the file once."""
    target = _resolve_path(path)
    with open(target, "r", encoding=encoding, newline="") as fh:
        before = fh.read()
    cur = before
    total_replacements = 0
    for item in edits:
        if isinstance(item, dict):
            old = item["old"]
            new = item["new"]
            replace_all = bool(item.get("replace_all", False))
            expected_count = item.get("expected_count")
        else:
            old, new = item[0], item[1]
            replace_all = False
            expected_count = None
        cur, n = _apply_edit(cur, old, new, replace_all=replace_all, expected_count=expected_count, path=target)
        total_replacements += n
    with open(target, "w", encoding=encoding, newline="") as fh:
        fh.write(cur)
    result = {"path": target, "edits": len(edits), "replacements": total_replacements}
    if show_diff:
        result["diff"] = "".join(
            difflib.unified_diff(
                before.splitlines(keepends=True),
                cur.splitlines(keepends=True),
                fromfile=f"a/{os.path.basename(target)}",
                tofile=f"b/{os.path.basename(target)}",
            )
        )
    return result


def _extract_ext_hint(pattern):
    """Return literal suffix (e.g. '.py') if pattern ends with '*<literal_ext>', else ''."""
    if not pattern:
        return ""
    pat = pattern.replace("\\", "/")
    base = pat.rsplit("/", 1)[-1]
    if base.startswith("*.") and not any(ch in base[1:] for ch in "*?[]"):
        return base[1:]
    return ""


def _is_recursive_ext_glob(pattern):
    pat = pattern.replace("\\", "/").lstrip("./")
    return pat == "**/*" or (pat.startswith("**/*.") and "/" not in pat[5:] and not any(ch in pat[5:] for ch in "*?[]"))


def glob(pattern, root=".", include_hidden=False, ignore=DEFAULT_IGNORES, limit=1000):
    """Fast file discovery supporting ** globs while pruning ignored folders (.git, node_modules, etc.)."""
    pat = pattern.replace("\\", "/")
    if pat.startswith("."):
        include_hidden = True
    root_abs = _resolve_path(root)
    if AXON_ACTIVE and ignore == DEFAULT_IGNORES and os.path.isdir(root_abs):
        ext_hint = _extract_ext_hint(pat)
        if _is_recursive_ext_glob(pat):
            ax_paths = ax_walk_files(root_abs, ext=ext_hint, include_hidden=include_hidden, limit=100000)
            if ax_paths is not None:
                ax_paths.sort()
                return ax_paths[:limit]
        else:
            ax_paths = ax_walk_files(root_abs, ext=ext_hint, include_hidden=include_hidden, limit=100000)
            if ax_paths is not None:
                matcher = _glob_to_regex(pat)
                matched = sorted(p for p in ax_paths if matcher.match(p))
                return matched[:limit]

    matcher = _glob_to_regex(pat)
    matches = []
    for _, rel in _walk_files(root=root, ignore=ignore, include_hidden=include_hidden):
        if matcher.match(rel):
            matches.append(rel)
            if len(matches) >= limit:
                break
    return matches


class GrepResults(list):
    """List of grep matches with convenient formatting and file extraction helpers."""

    def files(self):
        seen = []
        seen_set = set()
        for m in self:
            f = m["file"] if isinstance(m, dict) else m
            if f not in seen_set:
                seen_set.add(f)
                seen.append(f)
        return seen

    def format(self, max_lines=100):
        lines = []
        for m in self[:max_lines]:
            if isinstance(m, dict):
                lines.append(f"{m['file']}:{m['line']}: {m['text']}")
            else:
                lines.append(str(m))
        if len(self) > max_lines:
            lines.append(f"... [{len(self) - max_lines} more match(es)]")
        return "\n".join(lines)

    def __str__(self):
        return self.format()


def _scan_file_for_grep(abs_path, rel_path, rx, context, files_only):
    try:
        with open(abs_path, "rb") as fh:
            head = fh.read(4096)
            if b"\x00" in head:
                return []
            raw = head + fh.read()
    except OSError:
        return []
    text = raw.decode("utf-8", errors="replace")
    if not rx.search(text):
        return []
    if files_only:
        return [rel_path]
    lines = text.splitlines()
    hits = []
    for idx, line in enumerate(lines):
        if rx.search(line):
            entry = {"file": rel_path, "line": idx + 1, "text": line}
            if context > 0:
                entry["before"] = lines[max(0, idx - context) : idx]
                entry["after"] = lines[idx + 1 : idx + 1 + context]
            hits.append(entry)
    return hits


def _is_literal_pattern(pattern, regex):
    if not pattern:
        return False
    if not regex:
        return True
    return not any(ch in _REGEX_META for ch in pattern)


def _is_simple_ext_filter(glob_filter):
    if not glob_filter:
        return True, ""
    pat = glob_filter.replace("\\", "/").lstrip("./")
    if pat in ("*", "**/*"):
        return True, ""
    if pat.startswith("**/*.") and "/" not in pat[5:]:
        ext = "." + pat[5:]
        if not any(ch in ext for ch in "*?[]"):
            return True, ext
    return False, ""


def grep(
    pattern,
    path=".",
    glob_filter=None,
    ignore_case=False,
    regex=True,
    context=0,
    max_results=200,
    files_only=False,
    ignore=DEFAULT_IGNORES,
    include_hidden=False,
):
    """Fast codebase text/regex search with Axon native SWAR acceleration and ignored-directory pruning."""
    root_abs = _resolve_path(path)
    simple_glob, ext_hint = _is_simple_ext_filter(glob_filter)
    if (
        AXON_ACTIVE
        and ignore == DEFAULT_IGNORES
        and context == 0
        and simple_glob
        and os.path.isdir(root_abs)
        and _is_literal_pattern(pattern, regex)
    ):
        ax_hits = ax_grep_literal(
            root_abs,
            pattern,
            ext=ext_hint,
            ignore_case=ignore_case,
            include_hidden=include_hidden,
            files_only=files_only,
            max_results=max_results,
        )
        if ax_hits is not None:
            return GrepResults(ax_hits)

    flags = re.IGNORECASE if ignore_case else 0
    rx = re.compile(pattern if regex else re.escape(pattern), flags)
    glob_rx = _glob_to_regex(glob_filter) if glob_filter else None

    candidates = []
    for abs_p, rel_p in _walk_files(root=path, ignore=ignore, include_hidden=include_hidden):
        if glob_rx is not None and not glob_rx.match(rel_p):
            continue
        candidates.append((abs_p, rel_p))

    out = GrepResults()
    if len(candidates) <= 20:
        for abs_p, rel_p in candidates:
            for item in _scan_file_for_grep(abs_p, rel_p, rx, context, files_only):
                out.append(item)
                if len(out) >= max_results:
                    return out
        return out

    workers = min(8, os.cpu_count() or 4, len(candidates))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for hits in pool.map(lambda c: _scan_file_for_grep(c[0], c[1], rx, context, files_only), candidates):
            for item in hits:
                out.append(item)
                if len(out) >= max_results:
                    return out
    return out


def ls(path=".", depth=1, include_hidden=False, ignore=DEFAULT_IGNORES, limit=500):
    """List directory entries up to given depth while skipping ignored folders."""
    base = _resolve_path(path)
    ignores = _normalize_ignores(ignore)
    results = []

    def _visit(cur_dir, rel_prefix, cur_depth):
        if len(results) >= limit:
            return
        try:
            with os.scandir(cur_dir) as it:
                entries = sorted(it, key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()))
        except OSError:
            return
        for entry in entries:
            if len(results) >= limit:
                return
            name = entry.name
            if not include_hidden and name.startswith("."):
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir and name in ignores:
                continue
            rel = f"{rel_prefix}/{name}" if rel_prefix else name
            size = None
            if not is_dir:
                try:
                    size = entry.stat(follow_symlinks=False).st_size
                except OSError:
                    size = None
            results.append({"name": name, "path": rel, "type": "dir" if is_dir else "file", "size": size})
            if is_dir and cur_depth < depth:
                _visit(entry.path, rel, cur_depth + 1)

    _visit(base, "", 1)
    return results


def tree(path=".", max_depth=3, include_hidden=False, ignore=DEFAULT_IGNORES, limit=300):
    """Return a compact ASCII directory tree string."""
    base = _resolve_path(path)
    ignores = _normalize_ignores(ignore)
    lines = [os.path.basename(base) or base]
    count = [0]
    truncated = [False]

    def _build(cur_dir, prefix, cur_depth):
        if cur_depth > max_depth or truncated[0]:
            return
        try:
            with os.scandir(cur_dir) as it:
                raw_entries = list(it)
        except OSError:
            return
        filtered = []
        for entry in raw_entries:
            name = entry.name
            if not include_hidden and name.startswith("."):
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir and name in ignores:
                continue
            filtered.append((entry, is_dir))
        filtered.sort(key=lambda item: (not item[1], item[0].name.lower()))

        for idx, (entry, is_dir) in enumerate(filtered):
            if count[0] >= limit:
                truncated[0] = True
                return
            count[0] += 1
            last = idx == len(filtered) - 1
            branch = "`-- " if last else "|-- "
            suffix = "/" if is_dir else ""
            lines.append(f"{prefix}{branch}{entry.name}{suffix}")
            if is_dir and cur_depth < max_depth:
                ext = "    " if last else "|   "
                _build(entry.path, prefix + ext, cur_depth + 1)

    _build(base, "", 1)
    if truncated[0]:
        lines.append(f"... [truncated at {limit} entries]")
    return "\n".join(lines)


@dataclass
class ShellResult:
    cmd: object
    returncode: int
    stdout: str
    stderr: str
    duration_ms: float
    timed_out: bool = False

    @property
    def ok(self):
        return self.returncode == 0 and not self.timed_out

    @property
    def text(self):
        return self.stdout.strip()

    @property
    def output(self):
        if self.stdout and self.stderr:
            return self.stdout.rstrip() + "\n" + self.stderr.rstrip()
        return (self.stdout or self.stderr).rstrip()

    def lines(self):
        return self.stdout.splitlines()

    def json(self):
        return json.loads(self.stdout)

    def check(self):
        if not self.ok:
            msg = self.stderr.strip() or self.stdout.strip() or f"Command exited with {self.returncode}"
            raise RuntimeError(f"Command failed ({self.returncode}): {msg}")
        return self

    def __str__(self):
        return self.output


def _kill_process_tree(proc):
    if proc.poll() is not None:
        return
    try:
        if _IS_WIN:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except OSError:
            pass


def _popen_kwargs(cwd, env, shell):
    proc_env = os.environ.copy()
    proc_env["PYTHONUTF8"] = "1"
    if env:
        proc_env.update({str(k): str(v) for k, v in env.items()})
    kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "shell": shell,
        "cwd": _resolve_path(cwd) if cwd else None,
        "env": proc_env,
    }
    if _IS_WIN:
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    return kwargs


def sh(cmd, cwd=None, timeout=60, env=None, check=False, shell=None):
    """Run a shell command with UTF-8 output and safe process-tree timeout cleanup."""
    use_shell = isinstance(cmd, str) if shell is None else bool(shell)
    t0 = time.perf_counter()
    proc = subprocess.Popen(cmd, **_popen_kwargs(cwd, env, use_shell))
    timed_out = False
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_process_tree(proc)
        out, err = proc.communicate()
        err = (err or "") + f"\n[Timed out after {timeout}s]"
    duration_ms = round((time.perf_counter() - t0) * 1000, 2)
    res = ShellResult(
        cmd=cmd,
        returncode=-1 if timed_out else proc.returncode,
        stdout=out or "",
        stderr=err or "",
        duration_ms=duration_ms,
        timed_out=timed_out,
    )
    if check:
        res.check()
    return res


def sh_many(cmds, cwd=None, timeout=60, env=None, max_workers=8):
    """Run multiple shell commands concurrently, returning ShellResult list in order."""
    cmd_list = list(cmds)
    if not cmd_list:
        return []
    if len(cmd_list) == 1:
        return [sh(cmd_list[0], cwd=cwd, timeout=timeout, env=env)]
    workers = max(1, min(max_workers, len(cmd_list)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda c: sh(c, cwd=cwd, timeout=timeout, env=env), cmd_list))


@dataclass
class FetchResult:
    url: str
    status: int
    headers: dict
    body: bytes
    duration_ms: float

    @property
    def ok(self):
        return 200 <= self.status < 400

    @property
    def text(self):
        return self.body.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self.text)

    def __str__(self):
        return self.text


def fetch(url, method="GET", headers=None, params=None, json_body=None, data=None, timeout=30):
    """Perform an HTTP request using stdlib urllib (handles JSON payloads and error bodies cleanly)."""
    target = url
    if params:
        sep = "&" if "?" in target else "?"
        target = target + sep + urllib.parse.urlencode(params, doseq=True)
    req_headers = dict(headers or {})
    payload = None
    if json_body is not None:
        payload = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
    elif data is not None:
        if isinstance(data, dict):
            payload = urllib.parse.urlencode(data, doseq=True).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
        elif isinstance(data, str):
            payload = data.encode("utf-8")
        else:
            payload = data

    req = urllib.request.Request(target, data=payload, headers=req_headers, method=method.upper())
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            status = resp.getcode()
            resp_headers = dict(resp.headers.items())
            final_url = resp.geturl()
    except urllib.error.HTTPError as exc:
        raw = exc.read() if exc.fp else b""
        status = exc.code
        resp_headers = dict(exc.headers.items()) if exc.headers else {}
        final_url = exc.geturl() if hasattr(exc, "geturl") else target
    duration_ms = round((time.perf_counter() - t0) * 1000, 2)
    return FetchResult(url=final_url, status=status, headers=resp_headers, body=raw, duration_ms=duration_ms)


def parallel(*tasks, max_workers=8, return_exceptions=False):
    """Run zero-arg callables concurrently and return their results in order."""
    if not tasks:
        return []
    if len(tasks) == 1:
        try:
            return [tasks[0]()]
        except Exception as exc:
            if return_exceptions:
                return [exc]
            raise
    workers = max(1, min(max_workers, len(tasks)))
    results = [None] * len(tasks)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {pool.submit(fn): idx for idx, fn in enumerate(tasks)}
        for fut in as_completed(future_map):
            idx = future_map[fut]
            try:
                results[idx] = fut.result()
            except Exception as exc:
                if not return_exceptions:
                    raise
                results[idx] = exc
    return results


def pmap(fn, items, max_workers=8):
    """Apply fn concurrently across items, returning results in input order."""
    item_list = list(items)
    if not item_list:
        return []
    if len(item_list) == 1:
        return [fn(item_list[0])]
    workers = max(1, min(max_workers, len(item_list)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(fn, item_list))


@dataclass
class _BgJob:
    job_id: str
    name: str
    kind: str
    started_at: float
    proc: object = None
    thread: object = None
    done: bool = False
    returncode: object = None
    result: object = None
    error: object = None
    output_lines: list = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    done_event: threading.Event = field(default_factory=threading.Event)


class BgManager:
    """Lightweight background task manager for long-running commands or callables."""

    def __init__(self):
        self._jobs = {}
        self._seq = 0
        self._lock = threading.Lock()

    def run(self, target, name=None, cwd=None, env=None, shell=None):
        """Start a shell command (str/list) or Python callable in the background; returns job_id."""
        with self._lock:
            self._seq += 1
            job_id = f"bg-{self._seq}"
        if callable(target):
            job = _BgJob(job_id=job_id, name=name or getattr(target, "__name__", job_id), kind="callable", started_at=time.time())
            with self._lock:
                self._jobs[job_id] = job

            def _runner():
                try:
                    job.result = target()
                except Exception as exc:
                    job.error = f"{type(exc).__name__}: {exc}"
                finally:
                    job.done = True
                    job.done_event.set()

            t = threading.Thread(target=_runner, daemon=True)
            job.thread = t
            t.start()
            return job_id

        use_shell = isinstance(target, str) if shell is None else bool(shell)
        kwargs = _popen_kwargs(cwd, env, use_shell)
        kwargs["stderr"] = subprocess.STDOUT
        proc = subprocess.Popen(target, **kwargs)
        job = _BgJob(job_id=job_id, name=name or str(target)[:60], kind="process", started_at=time.time(), proc=proc)
        with self._lock:
            self._jobs[job_id] = job

        def _drain():
            try:
                for line in proc.stdout:
                    with job.lock:
                        job.output_lines.append(line.rstrip("\r\n"))
                        if len(job.output_lines) > 500:
                            del job.output_lines[:100]
            finally:
                job.returncode = proc.wait()
                job.done = True
                job.done_event.set()

        t = threading.Thread(target=_drain, daemon=True)
        job.thread = t
        t.start()
        return job_id

    def _snapshot(self, job, tail=20):
        with job.lock:
            out_tail = "\n".join(job.output_lines[-tail:]) if tail else ""
        return {
            "job_id": job.job_id,
            "name": job.name,
            "kind": job.kind,
            "done": job.done,
            "returncode": job.returncode,
            "elapsed_s": round(time.time() - job.started_at, 2),
            "error": job.error,
            "result": job.result if job.done and job.error is None and job.kind == "callable" else None,
            "output_tail": out_tail,
        }

    def status(self, job_id=None, tail=20):
        """Get status and recent output for one job_id or all jobs."""
        with self._lock:
            if job_id is not None:
                job = self._jobs.get(job_id)
                if job is None:
                    raise KeyError(f"Unknown background job: {job_id}")
                return self._snapshot(job, tail=tail)
            return [self._snapshot(j, tail=tail) for j in self._jobs.values()]

    def wait(self, job_id, timeout=30, tail=50):
        """Wait for a background job to finish (up to timeout seconds) and return its status."""
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            raise KeyError(f"Unknown background job: {job_id}")
        job.done_event.wait(timeout=timeout)
        return self._snapshot(job, tail=tail)

    def kill(self, job_id=None):
        """Terminate one running background process job (or all jobs if job_id is None)."""
        with self._lock:
            targets = [self._jobs[job_id]] if job_id is not None else list(self._jobs.values())
        killed = []
        for job in targets:
            if job.proc is not None and not job.done:
                _kill_process_tree(job.proc)
                killed.append(job.job_id)
        if job_id is None:
            with self._lock:
                self._jobs.clear()
        return killed


bg = BgManager()


def build_toolkit(extra=None):
    """Return the dictionary of built-in Code Mode tools injected into worker builtins."""
    tools = {
        "read": read,
        "read_many": read_many,
        "write": write,
        "edit": edit,
        "multi_edit": multi_edit,
        "glob": glob,
        "grep": grep,
        "ls": ls,
        "tree": tree,
        "sh": sh,
        "sh_many": sh_many,
        "fetch": fetch,
        "parallel": parallel,
        "pmap": pmap,
        "bg": bg,
    }
    if extra:
        tools.update(extra)

    def tools_help(name=None):
        """Return compact signatures and descriptions for built-in Code Mode tools."""
        if name:
            obj = tools.get(name)
            if obj is None:
                return f"Unknown tool '{name}'. Available: {', '.join(sorted(tools))}"
            doc = inspect.getdoc(obj) or ""
            if callable(obj):
                return f"{name}{inspect.signature(obj)}\n  {doc}"
            methods = [m for m in dir(obj) if not m.startswith("_")]
            return f"{name}: {doc}\n  methods: {', '.join(methods)}"
        lines = []
        for key in sorted(tools):
            obj = tools[key]
            doc = (inspect.getdoc(obj) or "").splitlines()[0]
            if callable(obj):
                lines.append(f"- {key}{inspect.signature(obj)}: {doc}")
            else:
                methods = [m for m in dir(obj) if not m.startswith("_")]
                lines.append(f"- {key} ({', '.join(methods)}): {doc}")
        return "\n".join(lines)

    tools["tools_help"] = tools_help
    return tools
