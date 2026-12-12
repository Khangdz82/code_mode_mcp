#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Minimal worker-side proxy talking to native Vyn McpHub over keep-alive loopback TCP."""
import json
import threading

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


def _norm_name(name):
    return name.replace("-", "_").replace(".", "_").replace(" ", "_")


class _ToolCallable:
    def __init__(self, client, server, tool, signature="", description=""):
        self._client = client
        self._server = server
        self._tool = tool
        self.__name__ = tool
        self.__doc__ = f"{server}.{signature}\n{description}".strip()

    def __call__(self, *args, **kwargs):
        if args:
            if len(args) == 1 and isinstance(args[0], dict) and not kwargs:
                kwargs = args[0]
            else:
                raise TypeError("MCP tools accept keyword arguments (or one dict argument)")
        return self._client.call(self._server, self._tool, kwargs)

    def __repr__(self):
        return f"<McpTool {self._server}.{self._tool}>"


class _ServerProxy:
    def __init__(self, client, server):
        self._client = client
        self._server = server
        self._cache = None

    def _tools_map(self, refresh=False):
        if self._cache is None or refresh:
            self._cache = self._client._request("list_tools", {"server": self._server, "refresh": refresh})
        return self._cache

    def __dir__(self):
        return sorted({t["attr"] for t in self._tools_map() if t.get("attr")})

    def __getitem__(self, tool_name):
        for t in self._tools_map():
            if t["name"] == tool_name or t["attr"] == _norm_name(tool_name):
                return _ToolCallable(self._client, self._server, t["name"], t["signature"], t["description"])
        return _ToolCallable(self._client, self._server, tool_name)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return self[name]

    def __repr__(self):
        return f"<McpServer '{self._server}'>"


class McpClient:
    """Worker-side Cloudflare Code Mode MCP client with thread-local keep-alive bridge sockets."""

    def __init__(self, port, token):
        self._port = int(port) if port else None
        self._token = token or ""
        self._local = threading.local()

    def _get_conn(self):
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            return conn
        import socket
        sock = socket.create_connection(("127.0.0.1", self._port), timeout=180)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        rfile = sock.makefile("rb")
        conn = (sock, rfile)
        self._local.conn = conn
        return conn

    def _close_conn(self):
        conn = getattr(self._local, "conn", None)
        self._local.conn = None
        if conn is not None:
            sock, rfile = conn
            for obj in (rfile, sock):
                try:
                    obj.close()
                except OSError:
                    pass

    def _request(self, op, params=None):
        if not self._port:
            raise RuntimeError("No upstream MCP bridge is active (no upstream MCP servers configured).")
        payload = (json.dumps({"token": self._token, "op": op, "params": params or {}}, ensure_ascii=False) + "\n").encode("utf-8")
        last_exc = None
        for attempt in range(2):
            sock, rfile = self._get_conn()
            try:
                sock.sendall(payload)
                raw_bytes = rfile.readline()
                if not raw_bytes:
                    raise EOFError("Bridge closed keep-alive connection")
                resp = json.loads(raw_bytes.decode("utf-8", errors="replace").strip())
                if not resp.get("ok"):
                    raise RuntimeError(resp.get("error", "MCP bridge error"))
                return resp.get("result")
            except (OSError, EOFError, ValueError) as exc:
                last_exc = exc
                self._close_conn()
                if attempt == 1:
                    raise RuntimeError(f"MCP bridge error: {last_exc}") from last_exc

    def servers(self):
        return self._request("servers") if self._port else []

    def reload(self):
        return self._request("reload") if self._port else []

    def search(self, query="", server=None, limit=20):
        return self._request("search", {"query": query, "server": server, "limit": limit}) if self._port else []

    def stubs(self, server="", limit=120):
        """Return compact Cloudflare-style typed signatures for a server (or all servers) in ~10x fewer tokens."""
        return self._request("stubs", {"server": server or "", "limit": limit}) if self._port else "(no upstream tools)"

    def describe(self, target, tool=None):
        return self._request("describe", {"target": target, "tool": tool})

    def call(self, server_or_path, tool=None, arguments=None, timeout=120, **kwargs):
        server = server_or_path
        if tool is None:
            if "/" not in server_or_path:
                raise ValueError("Specify tool name: mcp.call('server', 'tool', ...) or mcp.call('server/tool', ...)")
            server, tool = server_or_path.split("/", 1)
        merged = dict(arguments or {})
        merged.update(kwargs)
        return self._request("call", {"server": server, "tool": tool, "arguments": merged, "timeout": timeout})

    def parallel(self, calls, max_workers=8):
        items = list(calls)
        if not items:
            return []

        norm_calls = []
        servers = set()
        for item in items:
            if len(item) == 2:
                srv_path, args = item[0], item[1]
                if "/" not in srv_path:
                    raise ValueError("Each call must be ('server/tool', args_dict) or ('server', 'tool', args_dict)")
                srv, tl = srv_path.split("/", 1)
            elif len(item) == 3:
                srv, tl, args = item[0], item[1], item[2]
            else:
                raise ValueError("Each call must be ('server/tool', args_dict) or ('server', 'tool', args_dict)")
            servers.add(srv)
            norm_calls.append({"server": srv, "tool": tl, "arguments": dict(args or {})})

        if len(items) == 1:
            c = norm_calls[0]
            return [self.call(c["server"], c["tool"], c["arguments"])]

        # Same-server calls serialize cleanly in ONE TCP batch frame instead of N socket hops
        if len(servers) == 1 and self._port:
            return self._request("batch", {"calls": norm_calls})

        # Multi-server batch: group by server -> concurrent cross-server + pipelined per-server!
        if self._port:
            by_srv = {}
            for idx, c in enumerate(norm_calls):
                by_srv.setdefault(c["server"], []).append((idx, c))
            out = [None] * len(norm_calls)

            def _run_group(group):
                if len(group) == 1:
                    i0, c0 = group[0]
                    return [(i0, self.call(c0["server"], c0["tool"], c0["arguments"]))]
                res_list = self._request("batch", {"calls": [c for _, c in group]})
                return [(group[k][0], res_list[k]) for k in range(len(group))]

            pool = _get_pool()
            for pairs in pool.map(_run_group, list(by_srv.values())):
                for i0, val in pairs:
                    out[i0] = val
            return out

        def _invoke(c):
            return self.call(c["server"], c["tool"], c["arguments"])

        pool = _get_pool()
        return list(pool.map(_invoke, norm_calls))

    def __dir__(self):
        base = ["servers", "reload", "search", "stubs", "describe", "call", "parallel"]
        return sorted(set(base + [s["attr"] for s in self.servers()]))

    def __getitem__(self, server_name):
        return _ServerProxy(self, server_name)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return _ServerProxy(self, name)

    def __repr__(self):
        return f"<McpClient servers={[s['name'] for s in self.servers()]}>"
