#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""In-process ctypes bridge to Vyn native core DLL (`core_vyn/code_mode_core.dll`)."""
import ctypes
import os
import platform
import struct

_HERE = os.path.dirname(os.path.abspath(__file__))
_DLL_PATH = os.path.join(_HERE, "code_mode_core.dll")


def _load_core():
    if os.environ.get("CODE_MODE_DISABLE_VYN") == "1" or os.environ.get("CODE_MODE_DISABLE_AXON") == "1":
        return None
    if platform.system() != "Windows" or struct.calcsize("P") * 8 != 64:
        return None
    if not os.path.isfile(_DLL_PATH):
        return None
    try:
        lib = ctypes.CDLL(_DLL_PATH)
        lib.ax_abi_version.argtypes = []
        lib.ax_abi_version.restype = ctypes.c_int64
        if lib.ax_abi_version() != 1:
            return None
        lib.ax_free_mem.argtypes = [ctypes.c_int64]
        lib.ax_free_mem.restype = ctypes.c_int64
        lib.ax_scan.argtypes = [ctypes.c_int64]
        lib.ax_scan.restype = ctypes.c_int64
        lib.ax_read_slice.argtypes = [ctypes.c_int64]
        lib.ax_read_slice.restype = ctypes.c_int64
        if hasattr(lib, "ax_head_tail"):
            lib.ax_head_tail.argtypes = [ctypes.c_int64]
            lib.ax_head_tail.restype = ctypes.c_int64
        return lib
    except OSError:
        return None


_LIB = _load_core()
VYN_ACTIVE = _LIB is not None
AXON_ACTIVE = VYN_ACTIVE


def _run_scan(root_bytes, pat_bytes, ext_bytes, flags, max_results):
    root_buf = ctypes.create_string_buffer(root_bytes) if root_bytes else None
    pat_buf = ctypes.create_string_buffer(pat_bytes) if pat_bytes else None
    ext_buf = ctypes.create_string_buffer(ext_bytes) if ext_bytes else None
    args = (ctypes.c_int64 * 11)(
        ctypes.addressof(root_buf) if root_buf else 0,
        len(root_bytes),
        ctypes.addressof(pat_buf) if pat_buf else 0,
        len(pat_bytes),
        flags,
        max_results,
        0,
        0,
        0,
        ctypes.addressof(ext_buf) if ext_buf else 0,
        len(ext_bytes),
    )
    rc = _LIB.ax_scan(ctypes.addressof(args))
    if rc != 0:
        return None, 0
    res_ptr = args[6]
    res_len = args[7]
    hits = args[8]
    try:
        raw = ctypes.string_at(res_ptr, res_len) if (res_ptr and res_len > 0) else b""
    finally:
        if res_ptr:
            _LIB.ax_free_mem(res_ptr)
    return raw.decode("utf-8", errors="replace"), hits


def ax_walk_files(root, ext="", include_hidden=False, limit=100000):
    """Walk directory via native Win32 UTF-16 + Vyn pruning, returning relative POSIX paths."""
    if _LIB is None:
        return None
    flags = 8 | (2 if include_hidden else 0)
    raw, _ = _run_scan(root.encode("utf-8"), b"", ext.encode("utf-8"), flags, limit)
    if raw is None:
        return None
    if not raw:
        return []
    return raw[:-1].split("\n") if raw.endswith("\n") else raw.split("\n")


def ax_grep_literal(root, pattern, ext="", ignore_case=False, include_hidden=False, files_only=False, max_results=200):
    """Run native SWAR literal search across files in root."""
    if _LIB is None or not pattern:
        return None
    flags = (1 if ignore_case else 0) | (2 if include_hidden else 0) | (4 if files_only else 0)
    raw, _ = _run_scan(root.encode("utf-8"), pattern.encode("utf-8"), ext.encode("utf-8"), flags, max_results)
    if raw is None:
        return None
    if not raw:
        return []
    lines = raw[:-1].split("\n") if raw.endswith("\n") else raw.split("\n")
    if files_only:
        return sorted(lines)
    hits = []
    for rec in lines:
        parts = rec.split("\t", 2)
        if len(parts) == 3:
            hits.append({"file": parts[0], "line": int(parts[1]), "text": parts[2]})
    hits.sort(key=lambda item: (item["file"], item["line"]))
    return hits


def ax_read_slice(path, start_line=1, end_line=0, numbered=False):
    """Read 1-based line slice via native Vyn SWAR newline scanner."""
    if _LIB is None:
        return None
    path_bytes = path.encode("utf-8")
    pbuf = ctypes.create_string_buffer(path_bytes)
    args = (ctypes.c_int64 * 8)(
        ctypes.addressof(pbuf),
        len(path_bytes),
        int(start_line or 1),
        int(end_line or 0),
        1 if numbered else 0,
        0,
        0,
        0,
    )
    rc = _LIB.ax_read_slice(ctypes.addressof(args))
    res_ptr = args[5]
    res_len = args[6]
    if rc != 0:
        if res_ptr:
            _LIB.ax_free_mem(res_ptr)
        return None
    try:
        raw = ctypes.string_at(res_ptr, res_len) if (res_ptr and res_len > 0) else b""
    finally:
        if res_ptr:
            _LIB.ax_free_mem(res_ptr)
    return raw.decode("utf-8", errors="replace").replace("\r\n", "\n")


def ax_head_tail(path, n=50, tail_mode=False):
    """Read first/last n lines via native Vyn AVX2 kernel."""
    if _LIB is None or not hasattr(_LIB, "ax_head_tail"):
        return None
    if n <= 0:
        return ""
    path_bytes = path.encode("utf-8")
    pbuf = ctypes.create_string_buffer(path_bytes)
    args = (ctypes.c_int64 * 7)(
        ctypes.addressof(pbuf),
        len(path_bytes),
        int(n),
        1 if tail_mode else 0,
        0,
        0,
        0,
    )
    rc = _LIB.ax_head_tail(ctypes.addressof(args))
    res_ptr = args[4]
    res_len = args[5]
    if rc != 0:
        if res_ptr:
            _LIB.ax_free_mem(res_ptr)
        return None
    try:
        raw = ctypes.string_at(res_ptr, res_len) if (res_ptr and res_len > 0) else b""
    finally:
        if res_ptr:
            _LIB.ax_free_mem(res_ptr)
    return raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
