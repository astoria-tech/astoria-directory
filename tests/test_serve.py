"""Tests for serve.py routing + headers: what is public under /data/, that
traversal and directories 404 (never a listing), and that every response carries
the security headers. Offline: serves a temp dist layout on an ephemeral port."""
import contextlib
import io
import os
import socket
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import serve


def check(name, cond):
    print(("  ok  " if cond else " FAIL ") + name)
    assert cond, name


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def raw_get(port, path):
    """GET with the path sent byte-for-byte (urllib would normalize `..`)."""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(f"GET {path} HTTP/1.0\r\nHost: x\r\n\r\n".encode())
        data = b""
        while chunk := s.recv(65536):
            data += chunk
    head, _, body = data.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    status = int(lines[0].split()[1])
    headers = {k.lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:])}
    return status, headers, body


with tempfile.TemporaryDirectory() as root:
    web, data, pages = (os.path.join(root, d) for d in ("web", "data", "pages"))
    write(os.path.join(web, "index.html"), "<h1>calendar</h1>")
    write(os.path.join(web, "app.js"), "// app")
    write(os.path.join(web, "vendor", "leaflet", "leaflet.js"), "// leaflet")
    write(os.path.join(data, "communities.json"), '{"events": []}')
    write(os.path.join(data, "calendar.ics"), "BEGIN:VCALENDAR")
    write(os.path.join(data, "calendar.rss"), "<rss/>")
    write(os.path.join(data, "refresh_report.json"), '{"secret": true}')
    write(os.path.join(data, "communities.json.bak"), "{}")
    write(os.path.join(data, "regenerate.log"), "log")
    write(os.path.join(pages, "e", "some-event", "index.html"), "<h1>event</h1>")
    write(os.path.join(root, "sources.json"), '{"private": true}')
    serve.WEB, serve.DATA, serve.PAGES = web, data, pages

    class QuietHandler(serve.Handler):
        def log_message(self, fmt, *args):               # keep test output quiet
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        st, h, body = raw_get(port, "/")
        check("/ serves web/index.html", st == 200 and b"calendar" in body)
        check("nosniff header", h.get("x-content-type-options") == "nosniff")
        check("frame denial header", h.get("x-frame-options") == "DENY")
        csp = h.get("content-security-policy-report-only", "")
        check("report-only CSP present", "default-src 'self'" in csp
              and "frame-ancestors 'none'" in csp)
        check("referrer policy kept", h.get("referrer-policy") == "no-referrer")

        for name in ("communities.json", "calendar.ics", "calendar.rss"):
            st, _, _ = raw_get(port, f"/data/{name}")
            check(f"/data/{name} is public", st == 200)
        check("/data/ query strings still resolve",
              raw_get(port, "/data/communities.json?t=1")[0] == 200)

        for name in ("refresh_report.json", "communities.json.bak", "regenerate.log",
                     "nope.json", ""):
            st, h, _ = raw_get(port, f"/data/{name}")
            check(f"/data/{name or '(dir)'} is 404", st == 404)
        check("headers ride on a 404 too", h.get("x-content-type-options") == "nosniff")

        check("/data/../ traversal is 404", raw_get(port, "/data/../")[0] == 404)
        check("/data/../sources.json traversal is 404",
              raw_get(port, "/data/../sources.json")[0] == 404)
        st, _, body = raw_get(port, "/../sources.json")
        check("web traversal is 404", st == 404 and b"private" not in body)
        check("/e/ traversal is 404", raw_get(port, "/e/../../sources.json")[0] == 404)

        st, _, body = raw_get(port, "/vendor/")
        check("a directory without index.html is 404, not a listing",
              st == 404 and b"leaflet.js" not in body)
        check("a directory without a trailing slash is 404 too",
              raw_get(port, "/vendor/leaflet")[0] == 404)
        check("generated landing page is served",
              raw_get(port, "/e/some-event/")[0] == 200)
        check("static asset is served", raw_get(port, "/app.js")[0] == 200)

        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/data/refresh_report.json")
            check("urllib sees the 404", False)
        except urllib.error.HTTPError as e:
            check("urllib sees the 404", e.code == 404)
    finally:
        httpd.shutdown()

# log_message escapes control characters (no terminal escapes into journald)
handler = serve.Handler.__new__(serve.Handler)        # no socket needed to log
handler.address_string = lambda: "1.2.3.4"
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    handler.log_message('"%s" %s', "GET /\x1b[31mred HTTP/1.1", "404")
check("control characters are escaped in the log",
      "\x1b" not in buf.getvalue() and "\\x1b[31mred" in buf.getvalue())

print("\nall serve tests passed")
