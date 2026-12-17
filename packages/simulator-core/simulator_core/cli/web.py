"""
``curl`` on a PC or the Server appliance (Windows and Linux both have it).

    curl <url>              print the page
    curl -I <url>           only the response's headers (a HEAD request)
    curl -k <url>           accept the server's self-signed certificate
    curl -4 | -6 <url>      use the name's IPv4 or IPv6 address

As the real one, it refuses https with a self-signed certificate unless
``-k`` is given, and its errors carry curl's exit codes.
"""

from __future__ import annotations

from simulator_core.l3 import web_client as W

USAGE = "Usage: curl [-I] [-k] [-4 | -6] <url>"


def curl(session, tokens: list[str]) -> str:
    head = insecure = False
    family, urls = None, []
    for token in tokens[1:]:
        if token in ("-I", "--head"):
            head = True
        elif token in ("-k", "--insecure"):
            insecure = True
        elif token in ("-4", "-6"):
            family = int(token[1])
        elif token.startswith("-") and token[1:] and set(token[1:]) <= set("Ik"):
            head, insecure = head or "I" in token, insecure or "k" in token     # -Ik
        elif token.startswith("-"):
            return f"curl: option {token}: is unknown\n{USAGE}"
        else:
            urls.append(token)
    if len(urls) != 1:
        return f"curl: {'no URL specified' if not urls else 'one URL at a time'}\n{USAGE}"
    try:
        target = W.parse_url(urls[0])
    except ValueError:
        return "curl: (3) URL rejected: not a web address"
    if target.scheme == "https" and not insecure:
        # The handshake, without sending the request.
        page = W.fetch(session, target, family=family, handshake_only=True)
        if not page.error:
            return ("curl: (60) SSL certificate problem: self-signed certificate\n"
                    "More details here: https://curl.se/docs/sslcerts.html\n"
                    "To accept it anyway, use -k.")
    else:
        page = W.fetch(session, target, "HEAD" if head else "GET", family)
    if page.error:
        return _error(page, target)
    if head:
        return (f"HTTP/1.1 {page.status} {page.reason}\n"
                f"Content-Type: {page.content_type}; charset=utf-8\n"
                f"Content-Length: {page.size}\nConnection: close")
    return page.text.rstrip("\n")


def _error(page: W.Page, target: W.Url) -> str:
    where = f"{target.host} port {target.port}"
    if page.error == W.NAME:
        return f"curl: (6) Could not resolve host: {target.host}"
    if page.error == W.REFUSED:
        return f"curl: (7) Failed to connect to {where}: Connection refused"
    if page.error == W.UNREACHABLE:
        return f"curl: (7) Failed to connect to {where}: Host is unreachable"
    if page.error == W.NO_ROUTE:
        return f"curl: (7) Failed to connect to {where}: Network is unreachable"
    if page.error == W.TIMED_OUT:
        return f"curl: (28) Failed to connect to {where}: Connection timed out"
    if page.error == W.TLS:
        return f"curl: (35) SSL connect error: {where} does not use TLS"
    return "curl: (52) Empty reply from server"


__all__ = ["curl"]
