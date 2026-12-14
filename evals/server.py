"""Lokalny serwer fixture'ów dla ewaluacji (bez internetu, deterministyczny)."""

from __future__ import annotations

import threading
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

FIXTURES = Path(__file__).parent / "fixtures"


class FixtureServer:
    def __init__(self):
        self.posts: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, body: bytes, content_type: str, status: int = 200):
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                parsed = urlsplit(self.path)
                if parsed.path == "/search":
                    q = escape(parse_qs(parsed.query).get("q", [""])[0])
                    page = (
                        "<!doctype html><html lang='pl'><head><meta charset='utf-8'>"
                        "<title>Wyniki</title></head><body>"
                        f"<h1>Wyniki wyszukiwania dla: {q}</h1>"
                        f"<ul><li>Wynik 1 o {q}</li><li>Wynik 2 o {q}</li></ul></body></html>"
                    )
                    return self._send(page.encode(), "text/html; charset=utf-8")
                if parsed.path == "/api/status.json":
                    return self._send((FIXTURES / "status.json").read_bytes(), "application/json")
                name = "index.html" if parsed.path in ("", "/") else parsed.path.lstrip("/")
                target = (FIXTURES / name).resolve()
                if target.parent != FIXTURES.resolve() or not target.is_file():
                    return self._send(b"not found", "text/plain", 404)
                return self._send(target.read_bytes(), "text/html; charset=utf-8")

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                outer.posts.append(self.rfile.read(length).decode("utf-8", "replace"))
                self._send(b"ok", "text/plain")

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._httpd.shutdown()
        self._httpd.server_close()
