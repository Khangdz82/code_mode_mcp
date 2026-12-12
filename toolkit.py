#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Zero-dependency built-in agent toolkit exposed inside Code Mode py_exec."""
import ast
from collections import deque
import itertools
import json
import os
import re
import sys
import threading
import time

from core_vyn.vyn_native import AXON_ACTIVE, ax_grep_literal, ax_head_tail, ax_read_slice, ax_walk_files

_POOL = None
_POOL_LOCK = threading.Lock()


def _get_pool():
    global _POOL
    if _POOL is None:
        with _POOL_LOCK:
            if _POOL is None:
                from concurrent.futures import ThreadPoolExecutor
                _POOL = ThreadPoolExecutor(max_workers=8)
    return _POOL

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


def _norm_glob_pat(pattern):
    pat = (pattern or "").replace("\\", "/")
    while pat.startswith("./"):
        pat = pat[2:]
    return pat.lstrip("/")


def _glob_to_regex(pattern):
    """Convert a POSIX glob pattern (supporting **) to a compiled regex."""
    pat = _norm_glob_pat(pattern)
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


def _parse_range_spec_py(spec):
    if isinstance(spec, (tuple, list)) and len(spec) == 2:
        return max(1, int(spec[0])), int(spec[1])
    s = str(spec).strip()
    for sep in ("..", "-", ":"):
        if sep in s:
            a, b = s.split(sep, 1)
            sl = int(a.strip()) if a.strip() else 1
            el = int(b.strip()) if b.strip() else 0
            return max(1, sl), el
    v = int(s)
    return max(1, v), max(1, v)


def read(path, start_line=None, end_line=None, numbered=False, max_chars=None, encoding="utf-8", errors="replace", ranges=None):
    """Read a text file, optionally slicing 1-based inclusive line numbers, multi-ranges (e.g. ['10-40','200-230']), or adding line prefixes."""
    target = _resolve_path(path)
    if ranges is not None:
        specs = [x.strip() for x in ranges.split(",") if x.strip()] if isinstance(ranges, str) else list(ranges)
        if not specs:
            return ""
        num_r = True if numbered is False else bool(numbered)
        with open(target, "r", encoding=encoding, errors=errors) as fh:
            all_lines = fh.read().splitlines()
        out_parts = []
        n_total = len(all_lines)
        for sp in specs:
            sl, el = _parse_range_spec_py(sp)
            if el > 0 and el < sl:
                continue
            hi = min(n_total, el) if el > 0 else n_total
            if len(specs) >= 2:
                out_parts.append(f"@@ L{sl}-{el if el > 0 else 'EOF'} @@")
            for lno in range(sl, hi + 1):
                if lno <= n_total:
                    out_parts.append(f"{lno}: {all_lines[lno - 1]}" if num_r else all_lines[lno - 1])
        text = "\n".join(out_parts)
        if max_chars is not None and len(text) > max_chars:
            return text[:max_chars] + f"\n... [truncated {len(text) - max_chars} chars]"
        return text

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

    pool = _get_pool()
    vals = list(pool.map(_one, path_list))
    return dict(zip(path_list, vals))


def read_bytes(path, offset=0, length=None):
    """Read raw bytes from a file, optionally starting at byte offset with max length."""
    if offset < 0:
        raise ValueError("offset must be >= 0")
    if length is not None and length < 0:
        raise ValueError("length must be >= 0")
    target = _resolve_path(path)
    with open(target, "rb") as fh:
        if offset:
            fh.seek(offset)
        return fh.read() if length is None else fh.read(length)


def head(path, n=50, encoding="utf-8", errors="replace"):
    """Read the first n lines of a text file."""
    if n < 0:
        raise ValueError("n must be >= 0")
    if n == 0:
        return ""
    target = _resolve_path(path)
    if (
        AXON_ACTIVE
        and encoding.lower().replace("_", "-") == "utf-8"
        and errors == "replace"
        and os.path.isfile(target)
    ):
        text = ax_head_tail(target, n=n, tail_mode=False)
        if text is not None:
            return text
    with open(target, "r", encoding=encoding, errors=errors) as fh:
        return "".join(itertools.islice(fh, n))


def tail(path, n=50, encoding="utf-8", errors="replace"):
    """Read the last n lines of a text file using bounded memory."""
    if n < 0:
        raise ValueError("n must be >= 0")
    if n == 0:
        return ""
    target = _resolve_path(path)
    if (
        AXON_ACTIVE
        and encoding.lower().replace("_", "-") == "utf-8"
        and errors == "replace"
        and os.path.isfile(target)
    ):
        try:
            if os.path.getsize(target) <= 134217728:
                text = ax_head_tail(target, n=n, tail_mode=True)
                if text is not None:
                    return text
        except OSError:
            pass
    with open(target, "r", encoding=encoding, errors=errors) as fh:
        return "".join(deque(fh, maxlen=n))


def stat(path):
    """Return file or directory metadata (exists, type, size, mtime, ctime, mode)."""
    target = _resolve_path(path)
    if not os.path.exists(target):
        return {"path": target, "exists": False}
    st = os.stat(target)
    kind = "dir" if os.path.isdir(target) else ("file" if os.path.isfile(target) else "other")
    return {
        "path": target,
        "exists": True,
        "type": kind,
        "size": st.st_size,
        "mtime": st.st_mtime,
        "ctime": st.st_ctime,
        "mode": oct(st.st_mode),
    }


def hash_file(path, algo="sha256"):
    """Compute hex cryptographic digest of a file (sha256, sha1, md5, blake2b, etc.)."""
    import hashlib
    target = _resolve_path(path)
    with open(target, "rb") as fh:
        if hasattr(hashlib, "file_digest"):
            return hashlib.file_digest(fh, algo).hexdigest()
        h = hashlib.new(algo)
        for chunk in iter(lambda: fh.read(262144), b""):
            h.update(chunk)
    return h.hexdigest()


def create_file(path, content="", overwrite=False, create_dirs=True, encoding="utf-8"):
    """Create a new text file (fails with FileExistsError unless overwrite=True)."""
    target = _resolve_path(path)
    if create_dirs:
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)
    mode = "w" if overwrite else "x"
    with open(target, mode, encoding=encoding, newline="") as fh:
        fh.write(content)
    byte_count = len(content.encode(encoding, errors="replace"))
    line_count = content.count("\n") + (1 if content and not content.endswith("\n") else 0)
    return {"path": target, "bytes": byte_count, "lines": line_count, "created": True}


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


def write_bytes(path, data, create_dirs=True):
    """Write raw bytes to a file, creating parent directories by default."""
    target = _resolve_path(path)
    if create_dirs:
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)
    raw = bytes(data)
    with open(target, "wb") as fh:
        fh.write(raw)
    return {"path": target, "bytes": len(raw)}


def _edit_diag_409_py(text, old):
    lines_out = []
    pos = 0
    total = 0
    while True:
        m = text.find(old, pos)
        if m < 0:
            break
        total += 1
        if len(lines_out) < 8:
            lno = text.count("\n", 0, m) + 1
            ls = text.rfind("\n", 0, m) + 1
            le = text.find("\n", ls)
            sn = (text[ls:] if le < 0 else text[ls:le]).rstrip("\r")[:90]
            lines_out.append(f"  L{lno}: {sn}")
        pos = m + len(old)
    if not lines_out:
        return ""
    extra = f"\n  ... (+{total - len(lines_out)} more)" if total > len(lines_out) else ""
    return "\nMatches:\n" + "\n".join(lines_out) + extra


def _edit_diag_404_py(text, old):
    anchor = max((ln.strip() for ln in old.splitlines()), key=len, default="")
    if len(anchor) < 4:
        return ""
    hit = text.find(anchor)
    if hit < 0:
        hit = text.lower().find(anchor.lower())
    if hit < 0 and len(anchor) > 24:
        hit = text.lower().find(anchor[:24].lower())
    if hit < 0:
        return ""
    lno = text.count("\n", 0, hit) + 1
    all_lines = text.splitlines()
    lo = max(1, lno - 1)
    hi = min(len(all_lines), lo + 5)
    ctx = "\n".join(f"{k}: {all_lines[k - 1][:140]}" for k in range(lo, hi + 1))
    return f"\nNearest anchor around L{lno}:\n{ctx}"


def _apply_edit(text, old, new, replace_all=False, expected_count=None, path="<memory>"):
    if not isinstance(old, str) or not old:
        raise ValueError("old must be a non-empty string")
    if not isinstance(new, str):
        raise ValueError("new must be a string")
    count = text.count(old)
    if count == 0:
        raise ValueError(f"Target string not found in {path}{_edit_diag_404_py(text, old)}")
    if expected_count is not None:
        if count != expected_count:
            raise ValueError(f"Expected {expected_count} match(es) in {path}, found {count}{_edit_diag_409_py(text, old)}")
        return text.replace(old, new), count
    if count > 1 and not replace_all:
        raise ValueError(f"Found {count} matches in {path}; pass replace_all=True or include more context{_edit_diag_409_py(text, old)}")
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
        import difflib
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
        import difflib
        result["diff"] = "".join(
            difflib.unified_diff(
                before.splitlines(keepends=True),
                cur.splitlines(keepends=True),
                fromfile=f"a/{os.path.basename(target)}",
                tofile=f"b/{os.path.basename(target)}",
            )
        )
    return result


def diff(a, b, from_file="a", to_file="b", files=False, context=3):
    """Return a unified diff between two strings (or two file paths when files=True)."""
    import difflib
    if files:
        from_file = a if from_file == "a" else from_file
        to_file = b if to_file == "b" else to_file
        a = read(a)
        b = read(b)
    if a == b:
        return ""
    return "".join(
        difflib.unified_diff(
            a.splitlines(keepends=True),
            b.splitlines(keepends=True),
            fromfile=from_file,
            tofile=to_file,
            n=context,
        )
    )


def mkdir(path, exist_ok=True):
    """Create a directory (and any missing parent directories)."""
    target = _resolve_path(path)
    os.makedirs(target, exist_ok=exist_ok)
    return {"path": target, "created": True}


def cp(src, dst, overwrite=True):
    """Copy a file or directory to dst."""
    import shutil
    src_p = _resolve_path(src)
    dst_p = _resolve_path(dst)
    if os.path.isdir(src_p):
        shutil.copytree(src_p, dst_p, dirs_exist_ok=overwrite)
        return {"src": src_p, "dst": dst_p, "type": "dir"}
    parent = os.path.dirname(dst_p)
    if parent:
        os.makedirs(parent, exist_ok=True)
    if not overwrite and os.path.exists(dst_p):
        raise FileExistsError(f"Destination exists: {dst_p}")
    shutil.copy2(src_p, dst_p)
    return {"src": src_p, "dst": dst_p, "type": "file"}


def mv(src, dst):
    """Move or rename a file or directory."""
    import shutil
    src_p = _resolve_path(src)
    dst_p = _resolve_path(dst)
    parent = os.path.dirname(dst_p)
    if parent:
        os.makedirs(parent, exist_ok=True)
    out = shutil.move(src_p, dst_p)
    return {"src": src_p, "dst": os.path.abspath(out)}


def rm(path, recursive=False, missing_ok=True):
    """Delete a file or directory (requires recursive=True for directories)."""
    import shutil
    target = _resolve_path(path)
    if not os.path.exists(target) and not os.path.islink(target):
        if missing_ok:
            return {"path": target, "deleted": False}
        raise FileNotFoundError(target)
    if os.path.isdir(target) and not os.path.islink(target):
        if not recursive:
            raise IsADirectoryError(f"Pass recursive=True to remove directory: {target}")
        shutil.rmtree(target)
    else:
        os.unlink(target)
    return {"path": target, "deleted": True}


def _extract_ext_hint(pattern):
    """Return literal suffix (e.g. '.py') if pattern ends with '*<literal_ext>', else ''."""
    if not pattern:
        return ""
    pat = _norm_glob_pat(pattern)
    base = pat.rsplit("/", 1)[-1]
    if base.startswith("*.") and not any(ch in base[1:] for ch in "*?[]"):
        return base[1:]
    return ""


def _is_recursive_ext_glob(pattern):
    pat = _norm_glob_pat(pattern)
    return pat in ("**/*", "**") or (pat.startswith("**/*.") and "/" not in pat[5:] and not any(ch in pat[5:] for ch in "*?[]"))


def _split_literal_prefix(pat, ignores, include_hidden):
    """Extract maximal literal directory prefix before wildcards/final segment."""
    parts = pat.split("/")
    pref = []
    for seg in parts[:-1]:
        if not seg or seg in (".", "..") or any(ch in seg for ch in "*?[]"):
            break
        if seg in ignores or (not include_hidden and seg.startswith(".")):
            return None, pat  # impossible under ignore/hidden rules
        pref.append(seg)
    if not pref:
        return "", pat
    return "/".join(pref), "/".join(parts[len(pref):])


def glob(pattern, root=".", include_hidden=False, ignore=DEFAULT_IGNORES, limit=1000):
    """Fast file discovery supporting ** globs while pruning ignored folders (.git, node_modules, etc.)."""
    pat = _norm_glob_pat(pattern)
    if pat.startswith("."):
        include_hidden = True
    root_abs = _resolve_path(root)
    ignores = _normalize_ignores(ignore)
    if not os.path.isdir(root_abs):
        return []

    sub_pref, rest_pat = _split_literal_prefix(pat, ignores, include_hidden)
    if sub_pref is None:
        return []
    scan_root = os.path.join(root_abs, sub_pref.replace("/", os.sep)) if sub_pref else root_abs
    if not os.path.isdir(scan_root):
        return []

    # Fast top-level single-directory scan (e.g. `*.py`, `src/codegen/*.vyn`) — never walks subdirs!
    if "/" not in rest_pat and rest_pat != "**":
        matcher = _glob_to_regex(pat)
        ext_hint = _extract_ext_hint(rest_pat)
        matched = []
        try:
            with os.scandir(scan_root) as it:
                for entry in it:
                    name = entry.name
                    if not include_hidden and name.startswith("."):
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            continue
                    except OSError:
                        continue
                    if ext_hint and not name.endswith(ext_hint):
                        continue
                    rel = f"{sub_pref}/{name}" if sub_pref else name
                    if matcher.match(rel):
                        matched.append(rel)
        except OSError:
            return []
        matched.sort()
        return matched[:limit]

    if AXON_ACTIVE and ignore == DEFAULT_IGNORES:
        ext_hint = _extract_ext_hint(rest_pat)
        ax_paths = ax_walk_files(scan_root, ext=ext_hint, include_hidden=include_hidden, limit=100000)
        if ax_paths is not None:
            if sub_pref:
                ax_paths = [f"{sub_pref}/{p}" for p in ax_paths]
            if _is_recursive_ext_glob(rest_pat):
                ax_paths.sort()
                return ax_paths[:limit]
            matcher = _glob_to_regex(pat)
            matched = sorted(p for p in ax_paths if matcher.match(p))
            return matched[:limit]

    matcher = _glob_to_regex(pat)
    matches = []
    for _, rel in _walk_files(root=scan_root, ignore=ignore, include_hidden=include_hidden):
        full_rel = f"{sub_pref}/{rel}" if sub_pref else rel
        if matcher.match(full_rel):
            matches.append(full_rel)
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

    def format(self, max_lines=100, max_line_chars=280, grouped=True):
        slice_items = self[:max_lines]
        lines = []
        i = 0
        n = len(slice_items)
        while i < n:
            m = slice_items[i]
            if not isinstance(m, dict):
                lines.append(str(m))
                i += 1
                continue
            if grouped:
                f = m["file"]
                j = i + 1
                while j < n and isinstance(slice_items[j], dict) and slice_items[j]["file"] == f:
                    j += 1
                if j - i >= 2:
                    lines.append(f"@{f}")
                    for k in range(i, j):
                        mk = slice_items[k]
                        txt = mk["text"]
                        if max_line_chars and len(txt) > max_line_chars:
                            txt = txt[:max_line_chars] + f" ... [+{len(txt) - max_line_chars} chars]"
                        lines.append(f"{mk['line']}: {txt}")
                    i = j
                    continue
            txt = m["text"]
            if max_line_chars and len(txt) > max_line_chars:
                txt = txt[:max_line_chars] + f" ... [+{len(txt) - max_line_chars} chars]"
            lines.append(f"{m['file']}:{m['line']}: {txt}")
            i += 1
        if len(self) > max_lines:
            lines.append(f"... [{len(self) - max_lines} more match(es)]")
        return "\n".join(lines)

    def __str__(self):
        return self.format()


def _scan_lines_fallback(scan_text, rel_path, rx, context, files_only):
    lines = scan_text.split("\n")
    if files_only:
        for line in lines:
            if rx.search(line):
                return [rel_path]
        return []
    hits = []
    for idx, line in enumerate(lines):
        if rx.search(line):
            entry = {"file": rel_path, "line": idx + 1, "text": line}
            if context > 0:
                entry["before"] = lines[max(0, idx - context) : idx]
                entry["after"] = lines[idx + 1 : idx + 1 + context]
            hits.append(entry)
    return hits


def _scan_file_for_grep(abs_path, rel_path, rx, rx_multi, context, files_only):
    try:
        with open(abs_path, "rb") as fh:
            head = fh.read(4096)
            if b"\x00" in head:
                return []
            raw = head + fh.read()
    except OSError:
        return []
    if not raw:
        return []
    text = raw.decode("utf-8", errors="replace")
    if "\r\n" in text:
        text = text.replace("\r\n", "\n")
    scan_text = text[:-1] if text.endswith("\n") else text
    if not scan_text and not text:
        return []

    if rx_multi is not None:
        first_m = rx_multi.search(scan_text)
        if first_m is None:
            return []
        if context == 0:
            hits = []
            m = first_m
            n = len(scan_text)
            lineno = 1
            scan_i = 0
            while m is not None:
                ms = m.start()
                me = m.end()
                if "\n" in scan_text[ms:me]:
                    return _scan_lines_fallback(scan_text, rel_path, rx, context, files_only)
                if files_only:
                    return [rel_path]
                if ms > scan_i:
                    lineno += scan_text.count("\n", scan_i, ms)
                    scan_i = ms
                prev_nl = scan_text.rfind("\n", 0, ms)
                ls = 0 if prev_nl < 0 else prev_nl + 1
                nl = scan_text.find("\n", me)
                le = n if nl < 0 else nl
                hits.append({"file": rel_path, "line": lineno, "text": scan_text[ls:le]})
                if nl < 0:
                    break
                pos = nl + 1
                lineno += 1
                scan_i = pos
                m = rx_multi.search(scan_text, pos)
            return hits
        if files_only and "\n" not in scan_text[first_m.start():first_m.end()]:
            return [rel_path]

    return _scan_lines_fallback(scan_text, rel_path, rx, context, files_only)


def _is_literal_pattern(pattern, regex):
    if not pattern:
        return False
    if not regex:
        return True
    return not any(ch in _REGEX_META for ch in pattern)


def _is_simple_ext_filter(glob_filter):
    if not glob_filter:
        return True, ""
    pat = _norm_glob_pat(glob_filter)
    if pat in ("**/*", "**"):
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
    """Fast codebase text/regex search with Vyn native SWAR acceleration and ignored-directory pruning."""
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
    pat_eff = pattern if regex else re.escape(pattern)
    rx = re.compile(pat_eff, flags)
    use_multi = not (regex and ("\\A" in pattern or "\\Z" in pattern or "\\r" in pattern or "\r" in pattern))
    rx_multi = re.compile(pat_eff, flags | re.MULTILINE) if use_multi else None
    glob_rx = _glob_to_regex(glob_filter) if glob_filter else None

    candidates = []
    if AXON_ACTIVE and ignore == DEFAULT_IGNORES and os.path.isdir(root_abs):
        ax_ext = _extract_ext_hint(glob_filter) if glob_filter else ""
        ax_rels = ax_walk_files(root_abs, ext=ax_ext, include_hidden=include_hidden, limit=200000)
        if ax_rels is not None:
            ax_rels.sort()
            for rel_p in ax_rels:
                if glob_rx is not None and not glob_rx.match(rel_p):
                    continue
                candidates.append((os.path.join(root_abs, rel_p.replace("/", os.sep)), rel_p))
        else:
            for abs_p, rel_p in _walk_files(root=path, ignore=ignore, include_hidden=include_hidden):
                if glob_rx is not None and not glob_rx.match(rel_p):
                    continue
                candidates.append((abs_p, rel_p))
    else:
        for abs_p, rel_p in _walk_files(root=path, ignore=ignore, include_hidden=include_hidden):
            if glob_rx is not None and not glob_rx.match(rel_p):
                continue
            candidates.append((abs_p, rel_p))

    out = GrepResults()
    if len(candidates) <= 20:
        for abs_p, rel_p in candidates:
            for item in _scan_file_for_grep(abs_p, rel_p, rx, rx_multi, context, files_only):
                out.append(item)
                if len(out) >= max_results:
                    return out
        return out

    pool = _get_pool()
    for hits in pool.map(lambda c: _scan_file_for_grep(c[0], c[1], rx, rx_multi, context, files_only), candidates):
        for item in hits:
            out.append(item)
            if len(out) >= max_results:
                return out
    return out


class LsResults(list):
    """List of directory entry dicts with a token-compact string summary."""

    def format(self, max_lines=200):
        lines = []
        for entry in self[:max_lines]:
            if entry.get("type") == "dir":
                lines.append(f"{entry['path']}/")
            else:
                sz = entry.get("size")
                lines.append(f"{entry['path']} ({sz}B)" if sz is not None else entry["path"])
        if len(self) > max_lines:
            lines.append(f"... [{len(self) - max_lines} more]")
        return "\n".join(lines)

    def __str__(self):
        return self.format()


def ls(path=".", depth=1, include_hidden=False, ignore=DEFAULT_IGNORES, limit=500):
    """List directory entries up to given depth while skipping ignored folders."""
    base = _resolve_path(path)
    ignores = _normalize_ignores(ignore)
    results = LsResults()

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


class ShellResult:
    def __init__(self, cmd, returncode, stdout, stderr, duration_ms, timed_out=False):
        self.cmd = cmd
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.duration_ms = duration_ms
        self.timed_out = timed_out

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
            import subprocess
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
        else:
            import signal
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except OSError:
            pass


def _popen_kwargs(cwd, env, shell):
    import subprocess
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


_ANSI_RX = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")


def _scrub_ansi_cr(text):
    if not text or ("\x1b" not in text and "\r" not in text):
        return text
    if "\x1b" in text:
        text = _ANSI_RX.sub("", text)
    if "\r" in text:
        text = text.replace("\r\n", "\n")
        if "\r" in text:
            text = "\n".join(line.rsplit("\r", 1)[-1] for line in text.split("\n"))
    return text


def sh(cmd, cwd=None, timeout=60, env=None, check=False, shell=None, raw_ansi=True):
    """Run a shell command with UTF-8 raw output (pass raw_ansi=False to scrub ANSI/CR) and safe timeout cleanup."""
    import subprocess
    use_shell = isinstance(cmd, str) if shell is None else bool(shell)
    t0 = time.perf_counter()
    kw = _popen_kwargs(cwd, env, use_shell)
    kw.pop("text", None)
    kw.pop("encoding", None)
    kw.pop("errors", None)
    proc = subprocess.Popen(cmd, **kw)
    timed_out = False
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_process_tree(proc)
        out, err = proc.communicate()
    duration_ms = round((time.perf_counter() - t0) * 1000, 2)
    out_s = (out or b"").decode("utf-8", errors="replace") if isinstance(out, (bytes, bytearray)) else (out or "")
    err_s = (err or b"").decode("utf-8", errors="replace") if isinstance(err, (bytes, bytearray)) else (err or "")
    if timed_out:
        err_s += f"\n[Timed out after {timeout}s]"
    if not raw_ansi:
        out_s = _scrub_ansi_cr(out_s)
        err_s = _scrub_ansi_cr(err_s)
    res = ShellResult(
        cmd=cmd,
        returncode=-1 if timed_out else proc.returncode,
        stdout=out_s,
        stderr=err_s,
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
    pool = _get_pool()
    return list(pool.map(lambda c: sh(c, cwd=cwd, timeout=timeout, env=env), cmd_list))


class FetchResult:
    def __init__(self, url, status, headers, body, duration_ms):
        self.url = url
        self.status = status
        self.headers = headers
        self.body = body
        self.duration_ms = duration_ms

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
    import urllib.error
    import urllib.parse
    import urllib.request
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


_SYM_RX = re.compile(
    r"^[ \t]*(?:export[ \t]+)?(?:pub[ \t]+)?(?:unsafe[ \t]+)?(?:async[ \t]+)?(?P<kind>def|class|fn|func|struct|interface|enum|function)[ \t]+(?P<name>[A-Za-z_][A-Za-z0-9_]*)",
    re.MULTILINE,
)


def find_symbols(path=".", kind=None, limit=300):
    """Extract function, class, and struct symbols from a file or directory."""
    target = _resolve_path(path)
    if os.path.isfile(target):
        files = [(target, os.path.basename(target))]
    elif AXON_ACTIVE and os.path.isdir(target):
        ax_rels = ax_walk_files(target, ext="", include_hidden=False, limit=100000)
        if ax_rels is not None:
            ax_rels.sort()
            files = [(os.path.join(target, r.replace("/", os.sep)), r) for r in ax_rels]
        else:
            files = list(_walk_files(root=target, ignore=DEFAULT_IGNORES, include_hidden=False))
    else:
        files = list(_walk_files(root=target, ignore=DEFAULT_IGNORES, include_hidden=False))

    out = []
    for abs_p, rel_p in files:
        ext = os.path.splitext(abs_p)[1].lower()
        if ext == ".py":
            try:
                src = read(abs_p)
                tree_ast = ast.parse(src)
                for node in ast.walk(tree_ast):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        k = "class" if isinstance(node, ast.ClassDef) else "function"
                        if kind and k != kind:
                            continue
                        out.append({"file": rel_p, "line": node.lineno, "kind": k, "name": node.name})
                        if len(out) >= limit:
                            break
            except (OSError, SyntaxError):
                pass
        elif ext in (".vyn", ".ax", ".js", ".ts", ".jsx", ".tsx", ".go", ".rs", ".java", ".c", ".h", ".cpp"):
            try:
                with open(abs_p, "r", encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
                lineno = 1
                scan_i = 0
                for m in _SYM_RX.finditer(text):
                    raw_k = m.group("kind")
                    k = "class" if raw_k in ("class", "struct", "interface", "enum") else "function"
                    if kind and k != kind:
                        continue
                    ms = m.start()
                    if ms > scan_i:
                        lineno += text.count("\n", scan_i, ms)
                        scan_i = ms
                    out.append({"file": rel_p, "line": lineno, "kind": k, "name": m.group("name")})
                    if len(out) >= limit:
                        break
            except OSError:
                pass
        if len(out) >= limit:
            break
    out.sort(key=lambda item: (item["file"], item["line"]))
    return out[:limit]


_CODE_EXTS = frozenset({".py", ".vyn", ".ax", ".js", ".ts", ".jsx", ".tsx", ".go", ".rs", ".java", ".c", ".h", ".cpp"})


def _find_brace_end_py(lines, start_idx):
    depth = 0
    paren = 0
    seen_brace = False
    in_dstr = False
    in_bcmt = False
    for li in range(start_idx, len(lines)):
        line = lines[li]
        n = len(line)
        i = 0
        while i < n:
            ch = line[i]
            if in_bcmt:
                if ch == "*" and i + 1 < n and line[i + 1] == "/":
                    in_bcmt = False
                    i += 2
                else:
                    i += 1
                continue
            if in_dstr:
                if ch == "\\" and i + 1 < n:
                    i += 2
                elif ch == '"':
                    in_dstr = False
                    i += 1
                else:
                    i += 1
                continue
            if ch == "/" and i + 1 < n:
                nx = line[i + 1]
                if nx == "/":
                    break
                if nx == "*":
                    in_bcmt = True
                    i += 2
                    continue
            if ch == '"':
                in_dstr = True
                i += 1
                continue
            if ch == "'":
                if i + 2 < n and line[i + 1] != "\\" and line[i + 2] == "'":
                    i += 3
                    continue
                if i + 3 < n and line[i + 1] == "\\" and line[i + 3] == "'":
                    i += 4
                    continue
                i += 1
                continue
            if ch == "(":
                paren += 1
            elif ch == ")":
                paren = max(0, paren - 1)
            elif ch == "{":
                depth += 1
                seen_brace = True
            elif ch == "}":
                depth = max(0, depth - 1)
                if seen_brace and depth == 0:
                    return li
            elif ch == ";" and not seen_brace and depth == 0 and paren == 0:
                return li
            i += 1
    return len(lines) - 1


def read_symbol(path, symbols, numbered=True):
    """Extract exact full bodies of named functions/classes/structs (85-95% fewer tokens than reading whole files)."""
    target = _resolve_path(path)
    if isinstance(symbols, str):
        targets = [s.strip() for s in symbols.split(",") if s.strip()]
    else:
        targets = [str(s).strip() for s in symbols if str(s).strip()]
    if not targets:
        raise ValueError("symbols must be non-empty")

    with open(target, "r", encoding="utf-8", errors="replace") as fh:
        src = fh.read()
    lines = src.splitlines()
    bn = os.path.basename(target)
    ext = os.path.splitext(target)[1].lower()
    matched_targets = set()
    blocks = []

    def _matches(name):
        hit = False
        for t in targets:
            if any(c in t for c in "*?["):
                if _glob_to_regex(t).match(name):
                    matched_targets.add(t)
                    hit = True
            elif name == t:
                matched_targets.add(t)
                hit = True
        return hit

    if ext in (".py", ".pyi"):
        tree_ast = ast.parse(src)
        nodes = [n for n in ast.walk(tree_ast) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        nodes.sort(key=lambda n: n.lineno)
        for node in nodes:
            if _matches(node.name):
                s_lno = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
                e_lno = getattr(node, "end_lineno", node.lineno)
                kind = "class" if isinstance(node, ast.ClassDef) else "function"
                hdr = f"@{bn}:{s_lno}-{e_lno} ({kind} {node.name})"
                body = [f"{ln}: {lines[ln - 1]}" if numbered else lines[ln - 1] for ln in range(s_lno, min(e_lno, len(lines)) + 1)]
                blocks.append("\n".join([hdr] + body))
    else:
        for idx, line in enumerate(lines):
            m = _SYM_RX.match(line)
            if not m:
                continue
            name = m.group("name")
            if not _matches(name):
                continue
            s_idx = idx
            back = 0
            while back < 4 and s_idx > 0:
                prev = lines[s_idx - 1].lstrip()
                if prev.startswith("@") or prev.startswith("#["):
                    s_idx -= 1
                    back += 1
                else:
                    break
            e_idx = _find_brace_end_py(lines, idx)
            raw_k = m.group("kind")
            kind = "class" if raw_k in ("class", "struct", "interface", "enum") else "function"
            hdr = f"@{bn}:{s_idx + 1}-{e_idx + 1} ({kind} {name})"
            body = [f"{ln + 1}: {lines[ln]}" if numbered else lines[ln] for ln in range(s_idx, e_idx + 1)]
            blocks.append("\n".join([hdr] + body))

    missing = [t for t in targets if t not in matched_targets]
    if missing:
        blocks.append("// not found: " + ", ".join(missing))
    return "\n".join(blocks)


def repo_map(path=".", glob_filter=None, limit_files=150, max_syms=12):
    """Return a single ultra-compact directory-grouped atlas of files, line counts, and top symbols."""
    target = _resolve_path(path)
    if AXON_ACTIVE and os.path.isdir(target):
        ax_rels = ax_walk_files(target, ext="", include_hidden=False, limit=100000)
        if ax_rels is not None:
            ax_rels.sort()
            all_files = [(os.path.join(target, r.replace("/", os.sep)), r) for r in ax_rels]
        else:
            all_files = list(_walk_files(root=target, ignore=DEFAULT_IGNORES, include_hidden=False))
    else:
        all_files = list(_walk_files(root=target, ignore=DEFAULT_IGNORES, include_hidden=False))

    glob_rx = _glob_to_regex(glob_filter) if glob_filter else None
    code_files = [
        (ap, rp) for ap, rp in all_files
        if os.path.splitext(ap)[1].lower() in _CODE_EXTS and (glob_rx is None or glob_rx.match(rp))
    ]
    total_code = len(code_files)
    chosen = code_files[:limit_files]

    out = []
    last_dir = None
    for ap, rp in chosen:
        d = (rp.rsplit("/", 1)[0] + "/") if "/" in rp else "./"
        bn = rp.rsplit("/", 1)[-1]
        if d != last_dir:
            out.append(d)
            last_dir = d
        try:
            with open(ap, "r", encoding="utf-8", errors="replace") as fh:
                txt = fh.read()
        except OSError:
            out.append(f"  {bn} (0L)")
            continue
        lcnt = txt.count("\n") + (1 if txt and not txt.endswith("\n") else 0)
        syms = [m.group("name") for m in _SYM_RX.finditer(txt)]
        if syms:
            head_s = ", ".join(syms[:max_syms])
            extra = f" (+{len(syms) - max_syms})" if len(syms) > max_syms else ""
            out.append(f"  {bn} ({lcnt}L): {head_s}{extra}")
        else:
            out.append(f"  {bn} ({lcnt}L)")
    if total_code > len(chosen):
        out.append(f"... (+{total_code - len(chosen)} more code files)")
    return "\n".join(out)


def trace_symbol(symbol, path=".", glob_filter=None, max_refs=100, max_defs=3, max_chars=50000):
    """Find structural definition(s) AND all grouped @file callers/references of `symbol` in one call."""
    if not symbol:
        raise ValueError("symbol must be a non-empty string")
    target = _resolve_path(path)
    is_dir = os.path.isdir(target)
    hits = grep(symbol, path=target, glob_filter=glob_filter, regex=False, max_results=max_refs + 120)
    if not hits:
        return f"// symbol not found: {symbol}"

    wb_rx = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(symbol)}(?![A-Za-z0-9_])")
    def_files = []
    ref_items = []
    for h in hits:
        txt = h["text"]
        if not wb_rx.search(txt):
            continue
        m_sym = _SYM_RX.match(txt)
        if m_sym and m_sym.group("name") == symbol:
            if h["file"] not in def_files:
                def_files.append(h["file"])
        elif len(ref_items) < max_refs:
            ref_items.append(h)

    parts = [f"=== DEF ({len(def_files)}) ==="]
    if not def_files:
        parts.append("(no definition found in scanned files)")
    else:
        for rel_d in def_files[:max_defs]:
            full_d = os.path.join(target, rel_d.replace("/", os.sep)) if is_dir else target
            body = read_symbol(full_d, [symbol], numbered=True)
            if is_dir:
                parts.append(f"# {rel_d}\n{body}")
            else:
                parts.append(body)
        if len(def_files) > max_defs:
            parts.append(f"... (+{len(def_files) - max_defs} more definition files)")

    parts.append(f"\n=== REFS ({len(ref_items)}) ===")
    if not ref_items:
        parts.append("(no other references)")
    else:
        parts.append(GrepResults(ref_items).format(grouped=True))

    res = "\n".join(parts)
    if max_chars and len(res) > max_chars:
        return res[:max_chars] + f"\n... [truncated {len(res) - max_chars} chars]"
    return res


def _eval_pick_path(cur, segs, pos=0):
    if pos >= len(segs):
        return cur
    seg = segs[pos]
    if not seg:
        return _eval_pick_path(cur, segs, pos + 1)
    if seg.endswith("[]"):
        key = seg[:-2]
        arr = cur.get(key) if (key and isinstance(cur, dict)) else (cur if not key else None)
        if not isinstance(arr, list):
            return []
        return [_eval_pick_path(item, segs, pos + 1) for item in arr]
    if "[" in seg and seg.endswith("]"):
        lb = seg.index("[")
        key = seg[:lb]
        try:
            idx = int(seg[lb + 1 : -1])
        except ValueError:
            return None
        arr = cur.get(key) if (key and isinstance(cur, dict)) else (cur if not key else None)
        if not isinstance(arr, list) or idx < 0 or idx >= len(arr):
            return None
        return _eval_pick_path(arr[idx], segs, pos + 1)
    if isinstance(cur, list):
        try:
            idx = int(seg)
            return _eval_pick_path(cur[idx], segs, pos + 1) if 0 <= idx < len(cur) else None
        except ValueError:
            return None
    if isinstance(cur, dict):
        return _eval_pick_path(cur.get(seg), segs, pos + 1) if seg in cur else None
    return None


def pick(data, *paths):
    """Project dot/array paths (e.g. pick(obj, 'total', 'items[].name')) from dicts, lists, or JSON strings."""
    obj = json.loads(data) if isinstance(data, str) else data
    flat_paths = []
    for p in paths:
        if isinstance(p, str):
            flat_paths.extend(x.strip() for x in p.split(",") if x.strip())
    if not flat_paths:
        return obj
    if len(flat_paths) == 1:
        return _eval_pick_path(obj, flat_paths[0].split("."))
    return {p: _eval_pick_path(obj, p.split(".")) for p in flat_paths}


def compact(obj, max_items=20, max_str=200, max_depth=4):
    """Return a token-dense truncated summary string of any large nested dict, list, or JSON string."""
    if isinstance(obj, str):
        s = obj.strip()
        if (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]")):
            try:
                obj = json.loads(s)
            except ValueError:
                pass

    def _shrink(val, depth):
        if isinstance(val, str):
            return val if len(val) <= max_str else val[:max_str] + f"...[+{len(val) - max_str}]"
        if isinstance(val, (int, float, bool)) or val is None:
            return val
        if depth >= max_depth:
            if isinstance(val, dict):
                return f"<dict:{len(val)} keys>"
            if isinstance(val, list):
                return f"<list:{len(val)} items>"
            return repr(val)[:max_str]
        if isinstance(val, list):
            head = [_shrink(x, depth + 1) for x in val[:max_items]]
            if len(val) > max_items:
                head.append(f"...+{len(val) - max_items}")
            return head
        if isinstance(val, dict):
            items = list(val.items())
            out_d = {str(k): _shrink(v, depth + 1) for k, v in items[:max_items]}
            if len(items) > max_items:
                out_d["__more__"] = f"+{len(items) - max_items} keys"
            return out_d
        return repr(val)[:max_str]

    return json.dumps(_shrink(obj, 0), ensure_ascii=False, separators=(",", ":"))


class SnippetStore:
    """Durable reusable Code Mode workflows (Cloudflare Snippets pattern for local agents)."""

    def _path(self):
        return os.environ.get("CODE_MODE_SNIPPETS_PATH") or os.path.join(os.path.expanduser("~"), ".code_mode_snippets.json")

    def _load(self):
        p = self._path()
        if not os.path.isfile(p):
            return {}
        try:
            with open(p, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_all(self, data):
        p = self._path()
        parent = os.path.dirname(p)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)

    def save(self, name, code, desc=""):
        """Save or update a reusable Python snippet by name."""
        data = self._load()
        data[str(name)] = {"code": str(code), "desc": str(desc)}
        self._save_all(data)
        return {"saved": str(name), "bytes": len(str(code))}

    def list(self):
        """List all saved snippet names and descriptions."""
        data = self._load()
        return [{"name": k, "desc": v.get("desc", ""), "bytes": len(v.get("code", ""))} for k, v in sorted(data.items())]

    def delete(self, name):
        """Delete a saved snippet by name."""
        data = self._load()
        existed = data.pop(str(name), None) is not None
        if existed:
            self._save_all(data)
        return {"deleted": existed, "name": str(name)}

    def run(self, name, **params):
        """Execute a saved snippet in the current Code Mode environment with optional kwargs in `params`."""
        data = self._load()
        entry = data.get(str(name))
        if not entry:
            raise KeyError(f"Unknown snippet '{name}'. Saved: {sorted(data)}")
        import inspect
        caller_globals = inspect.currentframe().f_back.f_globals
        ns = dict(caller_globals)
        ns["params"] = params
        ns.update(params)
        exec(compile(entry["code"], f"<snippet:{name}>", "exec"), ns)
        return ns.get("result")


snippets = SnippetStore()


def which(cmd):
    """Locate an executable on PATH (shutil.which wrapper)."""
    import shutil
    return shutil.which(cmd)


def env(name=None, default=None):
    """Read one environment variable or return a copy of all environment variables."""
    if name is None:
        return dict(os.environ)
    return os.environ.get(name, default)


def pwd():
    """Return current working directory."""
    return os.getcwd()


def cd(path):
    """Change current working directory and return the new absolute path."""
    target = _resolve_path(path)
    os.chdir(target)
    return os.getcwd()


_HTML_PARSER_CLS = None


def _new_html_parser():
    global _HTML_PARSER_CLS
    if _HTML_PARSER_CLS is None:
        from html.parser import HTMLParser

        class _HtmlTextParser(HTMLParser):
            def __init__(self):
                super().__init__(convert_charrefs=True)
                self._skip_depth = 0
                self._in_title = False
                self.title = []
                self.chunks = []
                self.links = []
                self._cur_href = None
                self._cur_link_txt = []

            def handle_starttag(self, tag, attrs):
                t = tag.lower()
                if t in ("script", "style", "noscript", "svg"):
                    self._skip_depth += 1
                elif t == "title":
                    self._in_title = True
                elif t == "a":
                    for k, v in attrs:
                        if k.lower() == "href" and v:
                            self._cur_href = v
                            self._cur_link_txt = []
                            break
                elif t in ("p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"):
                    self.chunks.append("\n")

            def handle_endtag(self, tag):
                t = tag.lower()
                if t in ("script", "style", "noscript", "svg") and self._skip_depth > 0:
                    self._skip_depth -= 1
                elif t == "title":
                    self._in_title = False
                elif t == "a" and self._cur_href is not None:
                    label = " ".join("".join(self._cur_link_txt).split())
                    if self._cur_href.startswith(("http://", "https://")):
                        self.links.append({"text": label, "url": self._cur_href})
                    self._cur_href = None
                    self._cur_link_txt = []

            def handle_data(self, data):
                if self._skip_depth > 0:
                    return
                if self._in_title:
                    self.title.append(data)
                if self._cur_href is not None:
                    self._cur_link_txt.append(data)
                self.chunks.append(data)

        _HTML_PARSER_CLS = _HtmlTextParser
    return _HTML_PARSER_CLS()


def fetch_text(url, headers=None, timeout=30, max_chars=50000):
    """Fetch a web page and extract clean readable text, title, and HTTP links."""
    req_headers = {"User-Agent": "code-mode/3.0"}
    if headers:
        req_headers.update(headers)
    res = fetch(url, headers=req_headers, timeout=timeout)
    ctype = (res.headers.get("Content-Type") or "").lower()
    raw_text = res.text
    if "html" in ctype or "<html" in raw_text[:512].lower():
        parser = _new_html_parser()
        parser.feed(raw_text)
        parser.close()
        lines = [" ".join(ln.split()) for ln in "".join(parser.chunks).splitlines()]
        clean = "\n".join(ln for ln in lines if ln)
        title = " ".join("".join(parser.title).split())
        links = parser.links[:100]
    else:
        clean = raw_text
        title = ""
        links = []
    if max_chars is not None and len(clean) > max_chars:
        clean = clean[:max_chars] + f"\n... [truncated {len(clean) - max_chars} chars]"
    return {"url": res.url, "status": res.status, "ok": res.ok, "title": title, "text": clean, "links": links}


def _strip_html_tags(raw):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", raw or "")).strip()


def _search_ddg_instant(query, limit, timeout):
    res = fetch(
        "https://api.duckduckgo.com/",
        params={"q": query, "format": "json", "no_html": "1", "skip_disambig": "1"},
        headers={"User-Agent": "code-mode/3.0"},
        timeout=timeout,
    )
    if not res.ok:
        return []
    data = res.json()
    out = []
    if data.get("AbstractText") and data.get("AbstractURL"):
        out.append({
            "title": data.get("Heading") or query,
            "url": data["AbstractURL"],
            "snippet": data["AbstractText"],
            "source": "duckduckgo",
        })
    for item in data.get("Results") or []:
        if item.get("FirstURL") and item.get("Text"):
            out.append({"title": item["Text"][:120], "url": item["FirstURL"], "snippet": item["Text"], "source": "duckduckgo"})
    for topic in data.get("RelatedTopics") or []:
        if isinstance(topic, dict) and topic.get("FirstURL") and topic.get("Text"):
            out.append({"title": topic["Text"].split(" - ", 1)[0][:120], "url": topic["FirstURL"], "snippet": topic["Text"], "source": "duckduckgo"})
        elif isinstance(topic, dict) and isinstance(topic.get("Topics"), list):
            for sub in topic["Topics"]:
                if isinstance(sub, dict) and sub.get("FirstURL") and sub.get("Text"):
                    out.append({"title": sub["Text"].split(" - ", 1)[0][:120], "url": sub["FirstURL"], "snippet": sub["Text"], "source": "duckduckgo"})
    return out[:limit]


def _search_wikipedia(query, limit, timeout):
    import urllib.parse
    res = fetch(
        "https://en.wikipedia.org/w/api.php",
        params={"action": "query", "list": "search", "srsearch": query, "format": "json", "srlimit": str(limit)},
        headers={"User-Agent": "code-mode/3.0"},
        timeout=timeout,
    )
    if not res.ok:
        return []
    data = res.json()
    out = []
    for item in (data.get("query") or {}).get("search") or []:
        title = item.get("title") or ""
        slug = urllib.parse.quote(title.replace(" ", "_"))
        out.append({
            "title": title,
            "url": f"https://en.wikipedia.org/wiki/{slug}",
            "snippet": _strip_html_tags(item.get("snippet")),
            "source": "wikipedia",
        })
    return out[:limit]


def web_search(query, max_results=8, timeout=20, provider="auto"):
    """Search the web (uses TAVILY/BRAVE/SERPER/SEARXNG env if set, else open DDG+Wikipedia APIs)."""
    prov = (provider or "auto").lower()
    tavily_key = os.environ.get("TAVILY_API_KEY", "").strip()
    brave_key = os.environ.get("BRAVE_API_KEY", "").strip()
    serper_key = os.environ.get("SERPER_API_KEY", "").strip()
    searx_url = os.environ.get("SEARXNG_URL", "").strip()

    if prov == "tavily" or (prov == "auto" and tavily_key):
        r = fetch("https://api.tavily.com/search", method="POST", json_body={"api_key": tavily_key, "query": query, "max_results": max_results}, timeout=timeout)
        r_json = r.json()
        return [{"title": x.get("title", ""), "url": x.get("url", ""), "snippet": x.get("content", ""), "source": "tavily"} for x in (r_json.get("results") or [])[:max_results]]

    if prov == "brave" or (prov == "auto" and brave_key):
        r = fetch("https://api.search.brave.com/res/v1/web/search", params={"q": query, "count": str(max_results)}, headers={"X-Subscription-Token": brave_key, "Accept": "application/json"}, timeout=timeout)
        r_json = r.json()
        return [{"title": x.get("title", ""), "url": x.get("url", ""), "snippet": x.get("description", ""), "source": "brave"} for x in ((r_json.get("web") or {}).get("results") or [])[:max_results]]

    if prov == "serper" or (prov == "auto" and serper_key):
        r = fetch("https://google.serper.dev/search", method="POST", headers={"X-API-KEY": serper_key}, json_body={"q": query, "num": max_results}, timeout=timeout)
        r_json = r.json()
        return [{"title": x.get("title", ""), "url": x.get("link", ""), "snippet": x.get("snippet", ""), "source": "serper"} for x in (r_json.get("organic") or [])[:max_results]]

    if prov == "searxng" or (prov == "auto" and searx_url):
        r = fetch(searx_url.rstrip("/") + "/search", params={"q": query, "format": "json"}, headers={"User-Agent": "code-mode/3.0"}, timeout=timeout)
        r_json = r.json()
        return [{"title": x.get("title", ""), "url": x.get("url", ""), "snippet": x.get("content", ""), "source": "searxng"} for x in (r_json.get("results") or [])[:max_results]]

    if prov == "ddg":
        return _search_ddg_instant(query, max_results, timeout)
    if prov == "wiki":
        return _search_wikipedia(query, max_results, timeout)

    ddg_hits, wiki_hits = parallel(
        lambda: _search_ddg_instant(query, max_results, timeout),
        lambda: _search_wikipedia(query, max_results, timeout),
        return_exceptions=True,
    )
    merged = []
    seen_urls = set()
    for bucket in (ddg_hits, wiki_hits):
        if isinstance(bucket, list):
            for item in bucket:
                u = item.get("url")
                if u and u not in seen_urls:
                    seen_urls.add(u)
                    merged.append(item)
                    if len(merged) >= max_results:
                        return merged
    return merged[:max_results]


def download(url, dest, headers=None, timeout=60, create_dirs=True):
    """Stream-download a URL directly to dest file path."""
    import urllib.request
    target = _resolve_path(dest)
    if create_dirs:
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)
    req = urllib.request.Request(url, headers=dict(headers or {"User-Agent": "code-mode/3.0"}))
    total = 0
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(target, "wb") as fh:
        for chunk in iter(lambda: resp.read(65536), b""):
            fh.write(chunk)
            total += len(chunk)
        status = resp.getcode()
    return {"path": target, "bytes": total, "status": status}


def port_open(host="127.0.0.1", port=80, timeout=1.0):
    """Return True if a TCP port is accepting connections."""
    import socket
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def read_json(path, default=None):
    """Read and parse a JSON file (returns default if file missing when default is provided)."""
    target = _resolve_path(path)
    if default is not None and not os.path.exists(target):
        return default
    with open(target, "r", encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path, data, indent=2, create_dirs=True):
    """Serialize data as formatted UTF-8 JSON and write to path."""
    content = json.dumps(data, ensure_ascii=False, indent=indent) + "\n"
    return write(path, content, create_dirs=create_dirs)


def read_csv(path, delimiter=",", limit=None, encoding="utf-8"):
    """Parse a CSV/TSV file into a list of dicts."""
    import csv
    target = _resolve_path(path)
    rows = []
    with open(target, "r", encoding=encoding, newline="") as fh:
        reader = csv.DictReader(fh, delimiter=delimiter)
        for row in reader:
            rows.append(dict(row))
            if limit is not None and len(rows) >= limit:
                break
    return rows


def sqlite_query(db_path, sql, params=(), write=False):
    """Execute SQL on a SQLite database (read-only by default; pass write=True for mutations)."""
    import sqlite3
    import urllib.parse
    target = _resolve_path(db_path)
    if write:
        conn = sqlite3.connect(target)
    else:
        uri = "file:" + urllib.parse.quote(target.replace("\\", "/")) + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.execute(sql, tuple(params))
        if cur.description is not None:
            return [dict(r) for r in cur.fetchall()]
        if write:
            conn.commit()
        return {"rowcount": cur.rowcount}
    finally:
        conn.close()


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
    from concurrent.futures import as_completed
    pool = _get_pool()
    results = [None] * len(tasks)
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
    pool = _get_pool()
    return list(pool.map(fn, item_list))


class _BgJob:
    def __init__(self, job_id, name, kind, started_at, proc=None):
        self.job_id = job_id
        self.name = name
        self.kind = kind
        self.started_at = started_at
        self.proc = proc
        self.thread = None
        self.done = False
        self.returncode = None
        self.result = None
        self.error = None
        self.output_lines = []
        self.lock = threading.Lock()
        self.done_event = threading.Event()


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
            if len(self._jobs) >= 64:
                done_ids = [k for k, v in self._jobs.items() if v.done]
                for old_id in done_ids[: len(done_ids) // 2 + 1]:
                    del self._jobs[old_id]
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

        import subprocess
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
    """Return the 48-tool standard dictionary exposed inside Code Mode py_exec builtins."""
    tools = {
        "read": read,
        "read_many": read_many,
        "read_bytes": read_bytes,
        "head": head,
        "tail": tail,
        "stat": stat,
        "hash_file": hash_file,
        "create_file": create_file,
        "write": write,
        "write_bytes": write_bytes,
        "edit": edit,
        "multi_edit": multi_edit,
        "diff": diff,
        "mkdir": mkdir,
        "cp": cp,
        "mv": mv,
        "rm": rm,
        "glob": glob,
        "grep": grep,
        "ls": ls,
        "tree": tree,
        "find_symbols": find_symbols,
        "read_symbol": read_symbol,
        "trace_symbol": trace_symbol,
        "repo_map": repo_map,
        "pick": pick,
        "compact": compact,
        "snippets": snippets,
        "sh": sh,
        "sh_many": sh_many,
        "which": which,
        "env": env,
        "pwd": pwd,
        "cd": cd,
        "fetch": fetch,
        "fetch_text": fetch_text,
        "web_search": web_search,
        "download": download,
        "port_open": port_open,
        "read_json": read_json,
        "write_json": write_json,
        "read_csv": read_csv,
        "sqlite_query": sqlite_query,
        "parallel": parallel,
        "pmap": pmap,
        "bg": bg,
    }
    if extra:
        tools.update(extra)

    def tools_help(name=None):
        """Return compact signatures and descriptions for built-in Code Mode tools."""
        import inspect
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
