"""
simulator_core.l3.web_client
~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Getting a web page from a PC or the Server appliance: ``curl`` (cli/web.py)
and the web app's browser on a PC.

``fetch`` does what a browser does, through the network: it looks the name
up with the PC's DNS server, connects to port 80 or 443 (or the port in the
address), does the TLS handshake for https, sends the request and puts the
page together.  Routing, access lists, NAT and a server that is off all
show up as the error a browser gives.

- A PC with a global IPv6 address asks for the name's IPv6 address first
  and falls back to IPv4 when that connection fails.
- A server's own address (and localhost) is answered without the network.
- The query and the ``#fragment`` of an address are not sent: pages here
  are files.

No host I/O, no socket imports: nothing outside the lab can be reached.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from html.parser import HTMLParser
from ipaddress import IPv4Address, IPv6Address, ip_address
from typing import Any, Optional, Union
from urllib.parse import unquote, urljoin, urlsplit

from simulator_core.frames import HTTPMessage
from simulator_core.l3 import tcp, web_server

Address = Union[IPv4Address, IPv6Address]
MAX_URL = 500
#: Most style sheets a page's fetch follows.
MAX_STYLES = 5
_PORTS = {"http": web_server.HTTP_PORT, "https": web_server.HTTPS_PORT}

# What went wrong.
NAME = "name"                   # the name did not resolve
NO_ROUTE = "no route"           # no address, or no gateway
REFUSED = "refused"             # nothing listens on that port
UNREACHABLE = "unreachable"     # ICMP unreachable / administratively prohibited
TIMED_OUT = "timed out"
TLS = "tls"                     # the server does not speak TLS on that port
LOST = "lost"                   # the connection broke before the page arrived

_CONNECT_ERRORS = {tcp.REFUSED: REFUSED, tcp.UNREACHABLE: UNREACHABLE, tcp.TIMED_OUT: TIMED_OUT,
                   tcp.NO_ROUTE: NO_ROUTE}


@dataclass(frozen=True)
class Url:
    scheme: str
    host: str                       # a name or an address, without brackets
    port: int
    path: str

    @property
    def authority(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return host if self.port == _PORTS[self.scheme] else f"{host}:{self.port}"

    def __str__(self) -> str:
        return f"{self.scheme}://{self.authority}{self.path}"


def parse_url(text: Any) -> Url:
    """An address as typed (http:// may be left out); ValueError says what is wrong."""
    text = text.strip() if isinstance(text, str) else ""
    if not text:
        raise ValueError("Enter a web address, for example http://www.lab.local/.")
    if len(text) > MAX_URL or not text.isascii() or any(c.isspace() or not c.isprintable() for c in text):
        raise ValueError("That is not a web address.")
    if "://" not in text:
        text = f"http://{text}"
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        raise ValueError("That is not a web address.") from None
    scheme, host = parts.scheme.lower(), (parts.hostname or "").rstrip(".")
    if scheme not in _PORTS:
        raise ValueError("Only http:// and https:// addresses can be opened.")
    if not host or "@" in parts.netloc or "%" in host or len(host) > 253 or port == 0:
        raise ValueError("That is not a web address.")
    path = unquote(parts.path or "/")
    if not path.isprintable():
        raise ValueError("That is not a web address.")
    return Url(scheme, host.lower(), port or _PORTS[scheme], path)


@dataclass
class Page:
    """What came back: a page with its status, or an error."""
    url: str
    error: str = ""
    address: str = ""
    status: int = 0
    reason: str = ""
    content_type: str = ""
    size: int = 0
    text: str = ""
    #: https: who the (self-signed, not trusted) certificate is issued to.
    certificate: str = ""
    #: The style sheets the page links to: the link's href -> its text.
    styles: dict[str, str] = field(default_factory=dict)


def _candidates(session, host: str, family: Optional[int]) -> list[Address]:
    """The addresses to try for *host*, best first."""
    try:
        return [ip_address(host)]
    except ValueError:
        pass
    if host == "localhost":
        return [IPv4Address("127.0.0.1")]
    types = {4: ("A",), 6: ("AAAA",)}.get(family) or session._address_types()
    found = []
    for qtype in types:
        lookup, address = session._resolve(host, (qtype,))
        if address is not None:
            found.append(address)
        elif lookup.state != "answered" or lookup.rcode != "NOERROR":
            break                       # no DNS server, no answer, or no such name
    return found


def fetch(session, url: Union[str, Url], method: str = "GET", family: Optional[int] = None,
          handshake_only: bool = False) -> Page:
    """
    Get *url* on the PC of the console *session* (runs the simulation).
    With *handshake_only* it stops before sending the request (https: the
    page then holds the server's certificate only).  ValueError when the
    address itself is wrong.
    """
    target = url if isinstance(url, Url) else parse_url(url)
    sim = session.simulation
    host = sim.get_host(session.device_id)
    page = Page(url=str(target))
    addresses = _candidates(session, target.host, family)
    if not addresses:
        page.error = NAME
        return page
    request = None if handshake_only else HTTPMessage(
        kind="request", method=method, host=target.authority, path=target.path,
        tls=target.scheme == "https")
    from simulator_core.l3.dns_server import fmt
    for address in addresses:
        page.address, page.error = fmt(address), ""
        if address.is_loopback or address in host._own_addresses():
            _fetch_local(sim, host, target, request, page)
        else:
            _fetch(sim, host, address, target, request, page)
        if page.error not in (NO_ROUTE, REFUSED, UNREACHABLE, TIMED_OUT):
            break                       # connected: the next address is not tried
    return page


def _fill(page: Page, reply: HTTPMessage, text: str) -> None:
    page.status, page.reason = reply.status, reply.reason
    page.content_type, page.size, page.text = reply.content_type, reply.size, text


def _fetch(sim, host, address: Address, target: Url, request: Optional[HTTPMessage], page: Page) -> None:
    conn = tcp.open_connection(sim, host, address, target.port, target.scheme)
    if conn.state != "established":
        page.error = _CONNECT_ERRORS.get(conn.result, TIMED_OUT)
        return
    if target.scheme == "https":
        name = "" if _is_address(target.host) else target.host      # SNI carries names only
        tcp.request(sim, host, conn, HTTPMessage(kind="client_hello", tls=True, host=name),
                    carrier="http")
        hello = next((m for m in conn.replies if m.kind == "server_hello"), None)
        if hello is None:
            page.error = TLS if conn.state == "closed" else LOST
            tcp.close(sim, host, conn)
            return
        page.certificate = hello.certificate
    if request is None:
        tcp.close(sim, host, conn)
        return
    tcp.request(sim, host, conn, request, carrier="http")
    reply = next((m for m in conn.replies if m.kind == "response"), None)
    text = web_server.from_chunks(conn.chunks)
    complete = reply is not None and (request.method == "HEAD" or conn.received == reply.size)
    tcp.close(sim, host, conn)
    if not complete or text is None:
        page.error = LOST
        return
    _fill(page, reply, text)


def _fetch_local(sim, host, target: Url, request: Optional[HTTPMessage], page: Page) -> None:
    """A server asking itself: nothing goes onto the network."""
    served = web_server.protocol_on(host, target.port)
    if served is None:
        page.error = REFUSED
    elif served != target.scheme:
        page.error = TLS if target.scheme == "https" else LOST
    else:
        secure = served == "https"
        if secure:
            page.certificate = web_server.certificate_name(host)
        if request is not None:
            _fill(page, *web_server.peek(host).answer(request, "this server", secure, sim.lab_time))


def _is_address(text: str) -> bool:
    try:
        ip_address(text)
        return True
    except ValueError:
        return False


# ---------------------------------------------------------------------------
# A page with its style sheets, for the browser
# ---------------------------------------------------------------------------

class _StyleLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag, attrs) -> None:
        a = dict(attrs)
        if tag == "link" and "stylesheet" in (a.get("rel") or "").lower().split() and a.get("href"):
            if a["href"] not in self.hrefs:
                self.hrefs.append(a["href"])


def open_page(session, url: Union[str, Url]) -> Page:
    """``fetch``, and the style sheets an HTML page links to (each its own request)."""
    page = fetch(session, url)
    if page.error or page.content_type != "text/html":
        return page
    links = _StyleLinks()
    links.feed(page.text)
    for href in links.hrefs[:MAX_STYLES]:
        try:
            target = parse_url(urljoin(page.url, href.strip()))
        except ValueError:
            continue
        if page.url.startswith("https:") and target.scheme != "https":
            continue                    # mixed content: a browser blocks it
        sheet = fetch(session, target)
        if not sheet.error and sheet.status == 200 and sheet.content_type == "text/css":
            page.styles[href] = sheet.text
    return page


__all__ = ["Page", "Url", "fetch", "open_page", "parse_url"]
