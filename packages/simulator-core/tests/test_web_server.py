"""
The Server appliance's web server and the PC's web client: pages, HTTP and
HTTPS over IPv4 and IPv6, curl, the errors a broken path gives, access lists
and NAT, what the trace shows, and saved labs.
"""

from __future__ import annotations

import json

import pytest

from simulator_core.cli import CLISession
from simulator_core.frames import HTTPMessage, IPv4Packet, IPv6Packet
from simulator_core.l3 import web_client as W
from simulator_core.l3.ipv6 import packet_from_dict, packet_to_dict
from simulator_core.l3.web_server import DEFAULT_PAGES, MAX_PAGES, MAX_TEXT, WebService
from simulator_core.serialisation import _tcp_from_dict, _tcp_to_dict, trace_from_json, trace_to_json
from simulator_core.startup import apply_lab_state, lab_state
from tests.test_dns_server import S1, _dns, _ipv6, _serve, net  # noqa: F401  (fixture)
from tests.test_server_services import _cfg, lab  # noqa: F401  (fixture)

SECRET = "Marker-text-in-the-page"


def _web(sim, dev="srv1") -> WebService:
    return sim.get_host(dev).services.web


@pytest.fixture
def web(net):                                                                   # noqa: F811
    """The DNS lab with SRV1 (10.0.0.100, behind R1) serving web.lab.local over HTTP and HTTPS."""
    sim, s = net
    _serve(sim, "srv1", [{"name": "web.lab.local", "type": "A", "value": S1},
                         {"name": "web.lab.local", "type": "AAAA", "value": "2001:db8:a::100"},
                         {"name": "v4.lab.local", "type": "A", "value": S1}], ["lab.local"])
    _web(sim).configure({"http": True, "https": True})
    return sim, s


def _segments(sim):
    """Every TCP segment PC1 and SRV1 sent: (device, IP version, segment)."""
    out = []
    for e in sim.trace:
        if type(e).__name__ == "FrameTransmit" and e.device_id in ("pc1", "srv1"):
            p = e.frame.payload
            if isinstance(p, (IPv4Packet, IPv6Packet)) and p.tcp is not None:
                out.append((e.device_id, 6 if isinstance(p, IPv6Packet) else 4, p.tcp))
    return out


# -- a page --------------------------------------------------------------------

def test_curl_gets_the_home_page_by_name(web):
    sim, s = web
    out = s["pc1"].execute("curl http://web.lab.local/")
    assert out == DEFAULT_PAGES["index.html"].rstrip("\n")
    assert s["pc1"].execute("curl web.lab.local/index.html") == out
    flow = [(d, seg.http.summary if seg.http else seg.flags) for d, _v, seg in _segments(sim)][:9]
    size = len(DEFAULT_PAGES["index.html"].encode())
    assert flow == [("pc1", "SYN"), ("srv1", "SYN-ACK"), ("pc1", "ACK"),
                    ("pc1", "HTTP GET / (Host: web.lab.local)"), ("srv1", "ACK"),
                    ("srv1", f"HTTP 200 OK (text/html, {size} bytes)"),
                    ("srv1", f"HTTP page data, {size} bytes"), ("srv1", "FIN"), ("pc1", "ACK")]
    log = _web(sim).log
    assert [(r.client, r.protocol, r.method, r.path, r.status) for r in log] == [
        ("192.168.10.21", "http", "GET", "/", 200), ("192.168.10.21", "http", "GET", "/index.html", 200)]
    # Nothing is left open at either end.
    assert not sim.get_host("pc1").__dict__["tcp"].conns and not sim.get_host("srv1").__dict__["tcp"].conns


def test_each_server_has_its_own_pages(web):
    sim, s = web
    _web(sim).save_page("about.html", "<h1>SRV1</h1>")
    _web(sim, "srv2").configure({"http": True})
    assert s["pc1"].execute(f"curl {S1}/about.html") == "<h1>SRV1</h1>"
    assert "404: page not found" in s["pc1"].execute("curl 192.168.10.100/about.html")


def test_missing_pages_and_headers(web):
    sim, s = web
    ask = s["pc1"].execute
    assert ask("curl -I web.lab.local/nope.html").splitlines()[:2] == [
        "HTTP/1.1 404 Not Found", "Content-Type: text/html; charset=utf-8"]
    assert "Content-Type: text/css" in ask("curl -I web.lab.local/style.css")
    _web(sim).save_page("404.html", "gone")
    assert ask("curl web.lab.local/a/b/c") == "gone"
    _web(sim).delete_page("404.html")
    assert ask("curl web.lab.local/x") == "Not Found"
    _web(sim).delete_page("index.html")
    assert "404 Not Found" in ask("curl -I web.lab.local")
    assert _web(sim).restore_page("index.html") and "200 OK" in ask("curl -I web.lab.local")
    assert not _web(sim).restore_page("about.html")


def test_a_large_page_arrives_whole(web):
    sim, s = web
    text = "é<p>" * (MAX_TEXT // 5 - 1)
    _web(sim).save_page("big.html", text)
    assert s["pc1"].execute("curl web.lab.local/big.html") == text
    assert sum(1 for _d, _v, seg in _segments(sim) if seg.http and seg.http.kind == "data") <= 16


# -- HTTPS ---------------------------------------------------------------------

def test_https_hides_what_http_shows(web):
    sim, s = web
    _web(sim).save_page("salary.html", SECRET)
    out = s["pc1"].execute("curl https://web.lab.local/salary.html")
    assert out.startswith("curl: (60) SSL certificate problem: self-signed certificate")
    assert _web(sim).log == []                                  # no request was sent
    assert s["pc1"].execute("curl -k https://web.lab.local/salary.html") == SECRET
    assert _web(sim).log[-1].protocol == "https"
    shown = [seg.http.summary for _d, _v, seg in _segments(sim) if seg.http][-5:]
    assert shown[:2] == ["TLS Client Hello (SNI=web.lab.local)", "TLS Server Hello, Certificate (SRV1)"]
    assert all(t.startswith("TLS Application Data, ") for t in shown[2:])
    secure = json.dumps(trace_to_json(sim.trace))
    assert "salary" not in secure and SECRET not in secure and "Application Data" in secure
    # Plain HTTP: the request can be read on the wire (the page's text stays out of the trace).
    s["pc1"].execute("curl http://web.lab.local/salary.html")
    plain = trace_to_json(sim.trace)
    assert "/salary.html" in json.dumps(plain) and SECRET not in json.dumps(plain)
    assert len(trace_from_json(plain)) == len(sim.trace)


def test_the_wrong_protocol_for_the_port(web):
    sim, s = web
    ask = s["pc1"].execute
    assert ask("curl http://web.lab.local:443/") == "The plain HTTP request was sent to HTTPS port"
    assert "curl: (35) SSL connect error" in ask("curl -k https://web.lab.local:80/")


# -- IPv6 ----------------------------------------------------------------------

def test_ipv6_first_with_fallback_to_ipv4(web):
    sim, s = web
    _ipv6(sim, s)
    ask = s["pc1"].execute
    assert "It works!" in ask("curl http://web.lab.local/")
    assert {v for _d, v, _s in _segments(sim)} == {6}
    assert _web(sim).log[-1].client == "2001:DB8:10::21"
    assert "It works!" in ask("curl -4 web.lab.local") and _web(sim).log[-1].client == "192.168.10.21"
    assert "It works!" in ask("curl -k https://[2001:db8:a::100]/")
    assert "It works!" in ask("curl v4.lab.local")               # no AAAA record
    # A name whose IPv6 address does not answer still opens over IPv4.
    _serve(sim, "srv1", [{"name": "half.lab.local", "type": "A", "value": S1},
                         {"name": "half.lab.local", "type": "AAAA", "value": "2001:db8:a::bad"}], ["lab.local"])
    assert "It works!" in ask("curl half.lab.local") and _web(sim).log[-1].client == "192.168.10.21"
    assert "curl: (28)" in ask("curl -6 half.lab.local")
    # No route to that network: the router says so and the connect fails at once.
    assert "Host is unreachable" in ask("curl http://[2001:db8:ffff::1]/")


def test_a_router_refuses_web_connections_over_ipv6(web):
    sim, s = web
    _ipv6(sim, s)
    assert "Connection refused" in s["pc1"].execute("curl http://[2001:db8:10::1]/")
    assert "Connection refused" in s["pc1"].execute("curl http://192.168.10.1/")


# -- errors --------------------------------------------------------------------

def test_errors_name_the_problem(web):
    sim, s = web
    ask = s["pc1"].execute
    assert ask("curl nope.lab.local") == "curl: (6) Could not resolve host: nope.lab.local"
    s["pc2"].execute("ipconfig 192.168.10.22 255.255.255.0 192.168.10.1")
    assert ask("curl 192.168.10.22") == "curl: (7) Failed to connect to 192.168.10.22 port 80: Connection refused"
    assert "Connection timed out" in ask("curl 192.168.10.77")
    _web(sim).configure({"http": False, "https": True})
    assert "port 80: Connection refused" in ask("curl web.lab.local")
    sim.get_host("pc1")._primary_interface().default_gateway = None
    assert "Network is unreachable" in ask(f"curl {S1}")
    for bad in ("ftp://web.lab.local/", "http://", "http://a:b@web.lab.local/", "http://x:99999/", "http://x:0/"):
        assert ask(f"curl {bad}") == "curl: (3) URL rejected: not a web address"
    assert "option -z: is unknown" in ask("curl -z web.lab.local")
    assert "no URL specified" in ask("curl -I")


def test_an_access_list_blocks_http_but_not_https(web):
    sim, s = web
    _cfg(s["r1"], "ip access-list extended WEB", "deny tcp any any eq 80", "permit ip any any", "exit",
         "interface Gi0/0", "ip access-group WEB in")
    assert "Host is unreachable" in s["pc1"].execute("curl web.lab.local")
    assert "It works!" in s["pc1"].execute("curl -k https://web.lab.local")


def test_port_forwarding_reaches_the_server(web):
    sim, s = web
    _cfg(s["r1"], "interface Gi0/1", "ip nat inside", "exit", "interface Gi0/0", "ip nat outside", "exit",
         f"ip nat inside source static tcp {S1} 80 192.168.10.1 8080")
    assert "It works!" in s["pc1"].execute("curl http://192.168.10.1:8080/")
    assert _web(sim).log[-1].host == "192.168.10.1:8080"


def test_a_server_opens_its_own_pages(web):
    sim, _s = web
    srv = CLISession(device_id="srv1", simulation=sim)
    before = len(sim.trace)
    for url in ("localhost", S1, "http://[::1]/"):
        assert "It works!" in srv.execute(f"curl {url}")
    assert "(60)" in srv.execute("curl https://localhost") and "It works!" in srv.execute("curl -k https://localhost")
    assert "Connection refused" in srv.execute("curl localhost:8080")
    assert len(sim.trace) == before and _web(sim).log[0].client == "this server"


# -- the browser's fetch -------------------------------------------------------

def test_open_page_brings_the_style_sheets(web):
    sim, s = web
    page = W.open_page(s["pc1"], "web.lab.local")
    assert (page.status, page.url, page.address) == (200, "http://web.lab.local/", S1)
    assert page.styles == {"style.css": DEFAULT_PAGES["style.css"]}
    assert [r.path for r in _web(sim).log] == ["/", "/style.css"]
    _web(sim).save_page("index.html", '<link rel=stylesheet href="http://web.lab.local/style.css">'
                                      '<link rel=stylesheet href="missing.css"><link rel=icon href="style.css">')
    assert list(W.open_page(s["pc1"], "http://web.lab.local").styles) == ["http://web.lab.local/style.css"]
    page = W.open_page(s["pc1"], "https://web.lab.local")       # mixed content is not loaded
    assert page.styles == {} and page.certificate == "SRV1"


# -- settings, the trace format and saved labs ---------------------------------

def test_bad_settings_change_nothing():
    web = WebService()
    for name, text in (("../x.html", ""), ("x.exe", ""), ("noext", ""), ("a b.html", ""), ("x.html", None),
                       ("x.html", "x" * (MAX_TEXT + 1)), ("x.html", "\ud800"), (None, "")):
        with pytest.raises(ValueError):
            web.save_page(name, text)
    with pytest.raises(ValueError, match=f"at most {MAX_PAGES} pages"):
        web.configure({"http": True, "pages": [{"name": f"p{n}.html", "text": ""} for n in range(MAX_PAGES + 1)]})
    with pytest.raises(ValueError, match="KB together"):
        for n in range(20):
            web.save_page(f"p{n}.txt", "x" * MAX_TEXT)
    assert not web.http_enabled and "p7.txt" not in web.pages


def test_the_panel_lists_pages_without_their_text():
    web = WebService()
    web.save_page("index.html", SECRET)
    web.delete_page("404.html")
    shown = web.to_dict()
    assert SECRET not in json.dumps(shown) and shown["missing_defaults"] == ["404.html"]
    assert shown["pages"][0] == {"name": "index.html", "type": "text/html", "size": len(SECRET),
                                 "default": True, "changed": True}


def test_web_segments_survive_the_trace_format_without_the_page():
    from simulator_core.frames import TCPSegment
    seg = TCPSegment(80, 50000, "PSH", app="http", http=HTTPMessage(kind="data", size=5, chunk=SECRET))
    assert SECRET not in json.dumps(_tcp_to_dict(seg)) and SECRET not in repr(seg)
    assert _tcp_from_dict(_tcp_to_dict(seg)) == seg
    from ipaddress import IPv6Address
    pkt = IPv6Packet(src=IPv6Address("2001:db8::1"), dst=IPv6Address("2001:db8::2"), next_header=6,
                     hop_limit=64, payload=seg)
    assert packet_from_dict(packet_to_dict(pkt)) == pkt


def test_pages_survive_the_lab_state(web):
    sim, _s = web
    assert "pages" not in lab_state(sim, "srv1")["services"]["web"]         # still the default ones
    assert "web" not in lab_state(sim, "srv2")["services"]
    _web(sim).save_page("about.html", SECRET)
    _web(sim).delete_page("404.html")
    state = json.loads(json.dumps(lab_state(sim, "srv1")))
    _web(sim).configure({"pages": []})
    assert apply_lab_state(sim, "srv1", state) == []
    assert _web(sim).http_enabled and _web(sim).pages["about.html"] == SECRET
    assert "404.html" not in _web(sim).pages
    # Saving another tab's settings keeps the pages.
    sim.get_host("srv1").services.configure({"web": {"http": True, "https": False}})
    assert _web(sim).pages["about.html"] == SECRET
