"""
simulator_core.l3.web_server
~~~~~~~~~~~~~~~~~~~~~~~~~~~~
The Server appliance's web server (its Services panel's Web tab): HTTP on
port 80 and HTTPS on port 443, over IPv4 and IPv6.

- Every server has pages of its own: HTML, style sheets and text, up to
  MAX_PAGES of MAX_TEXT bytes each.  It starts with a home page
  (``index.html``, what ``/`` answers with), an error page (``404.html``)
  and the ``style.css`` both use; all three can be edited, deleted and
  put back.
- A request is one TCP connection (l3/tcp.py): the request segment, the
  response with its status and size, the page in a few data segments, and
  the close by the server.
- HTTPS adds the TLS handshake (Client Hello, Server Hello with the
  server's certificate) before the request.  The certificate is self-signed:
  l3/web_client.py shows it as not trusted.  No real cryptography runs; the
  trace shows a TLS request or response only as "Application Data" of so
  many bytes, as a capture would, while plain HTTP can be read there.
- A log of requests.

Pages are text and are never run here.  No real web server process, no host
I/O.  A page's text travels in each segment's ``chunk``, which the trace
never shows.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional

from simulator_core.frames import HTTPMessage
from simulator_core.l3.file_server import from_chunks, stream_plan

HTTP_PORT = 80
HTTPS_PORT = 443
HOME_PAGE = "index.html"
ERROR_PAGE = "404.html"
MAX_PAGES = 50
#: Most bytes one page holds, and all pages together.
MAX_TEXT = 64 * 1024
MAX_TOTAL = 512 * 1024
#: How many log records the server keeps (oldest dropped first).
MAX_LOG_ENTRIES = 500

CONTENT_TYPES = {"html": "text/html", "htm": "text/html", "css": "text/css", "txt": "text/plain"}

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

REASONS = {200: "OK", 400: "Bad Request", 404: "Not Found", 405: "Method Not Allowed"}

DEFAULT_PAGES = {
    "index.html": """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Welcome</title>
  <link rel="stylesheet" href="style.css">
</head>
<body>
  <main>
    <h1>It works!</h1>
    <p>This is the home page of your lab's web server.</p>
    <p>To change it, open the server's <strong>Web</strong> tab and edit
      <code>index.html</code>. Add more pages there and link to them, for
      example <code>&lt;a href="about.html"&gt;About&lt;/a&gt;</code>.</p>
  </main>
</body>
</html>
""",
    "404.html": """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Page not found</title>
  <link rel="stylesheet" href="/style.css">
</head>
<body>
  <main>
    <h1>404: page not found</h1>
    <p>This server has no page with that name.</p>
    <p><a href="/">Go to the home page</a></p>
  </main>
</body>
</html>
""",
    "style.css": """body {
  margin: 0;
  font-family: system-ui, sans-serif;
  line-height: 1.5;
  color: #222;
  background: #f4f6f8;
}
main {
  max-width: 40rem;
  margin: 2rem auto;
  padding: 1rem 1.5rem;
  background: #fff;
  border: 1px solid #d5dbe1;
  border-radius: 6px;
}
h1 { margin-top: 0; }
a { color: #0b62a8; }
""",
}


def content_type(name: str) -> Optional[str]:
    """The content type a page's extension stands for, or None."""
    return CONTENT_TYPES.get(name.rpartition(".")[2].lower()) if "." in name else None


def check_page(name: Any, text: Any) -> str:
    """The text of a page to keep; ValueError says what is wrong with it."""
    if not isinstance(name, str) or not _NAME_RE.match(name) or content_type(name) is None:
        raise ValueError(f"page {str(name)[:70] or '?'}: use 1-64 letters, digits, '.', '_' or '-', "
                         "ending in .html, .htm, .css or .txt")
    if not isinstance(text, str):
        raise ValueError(f"page {name}: expected text")
    try:
        size = len(text.encode())
    except UnicodeEncodeError:
        raise ValueError(f"page {name}: not valid text") from None
    if size > MAX_TEXT:
        raise ValueError(f"page {name}: larger than {MAX_TEXT // 1024} KB")
    return text


def check_pages(pages: dict[str, str]) -> None:
    if len(pages) > MAX_PAGES:
        raise ValueError(f"web: at most {MAX_PAGES} pages")
    if sum(len(t.encode()) for t in pages.values()) > MAX_TOTAL:
        raise ValueError(f"web: the pages hold more than {MAX_TOTAL // 1024} KB together")


@dataclass
class RequestRecord:
    seq: int
    received: float                 # lab time
    client: str
    protocol: str                   # "http" or "https"
    method: str
    host: str
    path: str
    status: int
    size: int


class WebService:
    """HTTP and HTTPS on one Server appliance."""

    def __init__(self) -> None:
        self.http_enabled = False
        self.https_enabled = False
        self.pages: dict[str, str] = dict(DEFAULT_PAGES)
        self.log: list[RequestRecord] = []
        self._seq = 0

    # -- pages ---------------------------------------------------------------

    def save_page(self, name: Any, text: Any) -> None:
        """Create or replace a page; ValueError says why not."""
        text = check_page(name, text)
        check_pages({**self.pages, name: text})
        self.pages[name] = text

    def delete_page(self, name: str) -> bool:
        return self.pages.pop(name, None) is not None

    def restore_page(self, name: str) -> bool:
        """Put a default page back as it was; False if *name* is not one."""
        if name not in DEFAULT_PAGES:
            return False
        self.save_page(name, DEFAULT_PAGES[name])
        return True

    # -- answering -----------------------------------------------------------

    def answer(self, msg: HTTPMessage, client: str, secure: bool, now: float) -> tuple[HTTPMessage, str]:
        """The response to the request *msg* and the page it carries; logged."""
        name = msg.path.lstrip("/") or HOME_PAGE
        if msg.method not in ("GET", "HEAD"):
            status, text, kind = 405, "Method Not Allowed\n", "text/plain"
        elif name in self.pages:
            status, text, kind = 200, self.pages[name], content_type(name) or "text/plain"
        elif ERROR_PAGE in self.pages:
            status, text, kind = 404, self.pages[ERROR_PAGE], "text/html"
        else:
            status, text, kind = 404, "Not Found\n", "text/plain"
        reply = HTTPMessage(kind="response", status=status, reason=REASONS[status],
                            content_type=kind, size=len(text.encode()), tls=secure)
        self._record(now, client, secure, msg, reply)
        return reply, "" if msg.method == "HEAD" else text

    def _record(self, now: float, client: str, secure: bool, msg: HTTPMessage,
                reply: HTTPMessage) -> None:
        self._seq += 1
        self.log.append(RequestRecord(
            seq=self._seq, received=now, client=client, protocol="https" if secure else "http",
            method=msg.method, host=msg.host, path=msg.path, status=reply.status, size=reply.size))
        if len(self.log) > MAX_LOG_ENTRIES:
            del self.log[: len(self.log) - MAX_LOG_ENTRIES]

    def clear_log(self) -> None:
        self.log.clear()

    # -- configuration (Services panel) --------------------------------------

    def configure(self, data: dict[str, Any]) -> None:
        """
        {"http": bool, "https": bool, "pages": [{"name", "text"}]}.  The
        pages are kept unless *data* lists them (a saved lab).  ValueError
        names the bad field; nothing changes then.
        """
        pages = None
        if "pages" in data:
            pages = {}
            for n, item in enumerate(data.get("pages") or [], start=1):
                if not isinstance(item, dict):
                    raise ValueError(f"page {n}: expected an object")
                text = check_page(item.get("name"), item.get("text"))
                pages[item["name"]] = text
            check_pages(pages)
        self.http_enabled = bool(data.get("http"))
        self.https_enabled = bool(data.get("https"))
        if pages is not None:
            self.pages = pages

    def to_dict(self) -> dict[str, Any]:
        """Settings, the list of pages (not their text) and the log, for the panel."""
        return {
            "http": self.http_enabled,
            "https": self.https_enabled,
            "pages": [{"name": n, "type": content_type(n), "size": len(t.encode()),
                       "default": n in DEFAULT_PAGES, "changed": DEFAULT_PAGES.get(n, t) != t}
                      for n, t in sorted(self.pages.items())],
            "missing_defaults": [n for n in DEFAULT_PAGES if n not in self.pages],
            "log": [{"seq": r.seq, "received": r.received, "client": r.client,
                     "protocol": r.protocol, "method": r.method, "host": r.host, "path": r.path,
                     "status": r.status, "size": r.size} for r in self.log],
        }

    def saved(self) -> dict[str, Any]:
        """What a saved lab keeps (the pages only once one was changed)."""
        out: dict[str, Any] = {"http": self.http_enabled, "https": self.https_enabled}
        if self.pages != DEFAULT_PAGES:
            out["pages"] = [{"name": n, "text": t} for n, t in self.pages.items()]
        return out

    def is_default(self) -> bool:
        return not (self.http_enabled or self.https_enabled) and self.pages == DEFAULT_PAGES


# ---------------------------------------------------------------------------
# The connections (l3/tcp.py)
# ---------------------------------------------------------------------------

def peek(host) -> Optional[WebService]:
    return getattr(getattr(host, "services", None), "web", None)


def protocol_on(host, port: int) -> Optional[str]:
    """What *host* serves on *port*: "http", "https" or None (nothing listens)."""
    web = peek(host)
    if web is None:
        return None
    if port == HTTP_PORT and web.http_enabled:
        return "http"
    if port == HTTPS_PORT and web.https_enabled:
        return "https"
    return None


def certificate_name(host) -> str:
    """Who the server's self-signed certificate is issued to (and by)."""
    return str(getattr(getattr(host, "_device", None), "hostname", "") or "server")


def segment(sim, host, conn, msg: HTTPMessage) -> None:
    """A message from the client on an open connection."""
    from simulator_core.l3 import tcp
    from simulator_core.l3.dns_server import fmt
    web = peek(host)
    if web is None:
        return
    secure = conn.app == "https"

    def send(reply: HTTPMessage) -> None:
        tcp.push(host, conn, reply, carrier="http")

    if msg.kind == "client_hello":
        if secure:
            conn.keyed = True
            send(HTTPMessage(kind="server_hello", tls=True, certificate=certificate_name(host)))
        else:
            tcp.finish(host, conn)          # port 80 does not speak TLS
        return
    if msg.kind != "request":
        return
    if secure and not (conn.keyed and msg.tls):
        text = "The plain HTTP request was sent to HTTPS port\n"
        reply = HTTPMessage(kind="response", status=400, reason=REASONS[400],
                            content_type="text/plain", size=len(text))
        web._record(sim.lab_time, fmt(conn.remote_ip), False, msg, reply)
    else:
        reply, text = web.answer(msg, fmt(conn.remote_ip), secure, sim.lab_time)
    send(reply)
    for size, chunk in stream_plan(text, reply.size) if text else ():
        send(HTTPMessage(kind="data", size=size, chunk=chunk, tls=reply.tls))
    tcp.finish(host, conn)


__all__ = ["CONTENT_TYPES", "DEFAULT_PAGES", "HTTPS_PORT", "HTTP_PORT", "WebService",
           "certificate_name", "content_type", "from_chunks", "peek", "protocol_on", "segment"]
