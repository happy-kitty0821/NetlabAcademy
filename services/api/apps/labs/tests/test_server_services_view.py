"""
apps.labs.tests.test_server_services_view
-----------------------------------------
The Server appliance's Services endpoint: read and replace the DHCP, DNS,
syslog, AAA, file, SNMP and web configuration, clear the logs, poll an SNMP
agent, edit web pages and open them on a PC, and the PC's DNS server from the
lab document.
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User


TOPOLOGY = {
    "nodes": [
        {"id": "sw1", "model": "switch", "hostname": "SW1", "catalogId": "cisco-2960",
         "interfaces": []},
        {"id": "srv1", "model": "host", "hostname": "SRV1", "catalogId": "cisco-server",
         "interfaces": [{"name": "eth0", "ip": "192.168.1.100/24"}]},
        {"id": "pc1", "model": "host", "hostname": "PC1", "catalogId": "cisco-pc",
         "interfaces": [{"name": "eth0", "ip": "192.168.1.10/24", "dns": "192.168.1.100"}]},
    ],
    "links": [
        {"id": "l1", "device_a": "srv1", "interface_a": "eth0", "device_b": "sw1", "interface_b": "Fa0/1"},
        {"id": "l2", "device_a": "pc1", "interface_a": "eth0", "device_b": "sw1", "interface_b": "Fa0/2"},
    ],
}

CONFIG = {
    "dhcp": {"enabled": True, "pools": [{
        "name": "LAN", "network": "192.168.1.0", "mask": "255.255.255.0",
        "default_router": "192.168.1.1", "dns_server": "192.168.1.100",
        "domain_name": "lab.local", "start": "192.168.1.50", "max_users": 20,
    }]},
    "dns": {"enabled": True, "records": [{"name": "www.lab.local", "address": "192.168.1.100"}]},
    "syslog": {"enabled": True},
}


class ServerServicesViewTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(
            email="student@example.com", password="secret123",
            first_name="Sam", last_name="Student",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=user)
        res = self.client.post("/api/v1/labs/simulations/", TOPOLOGY, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.base = f"/api/v1/labs/simulations/{res.json()['id']}"

    def url(self, device: str = "srv1") -> str:
        return f"{self.base}/devices/{device}/services/"

    def test_a_new_server_runs_no_services(self):
        res = self.client.get(self.url())
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertFalse(body["dhcp"]["enabled"])
        self.assertEqual(body["dhcp"]["pools"], [])
        self.assertFalse(body["dns"]["enabled"])
        self.assertEqual(body["syslog"]["entries"], [])

    def test_put_replaces_the_configuration(self):
        res = self.client.put(self.url(), CONFIG, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        pool = res.json()["dhcp"]["pools"][0]
        self.assertEqual(pool["start"], "192.168.1.50")
        self.assertEqual(pool["max_users"], 20)
        self.assertEqual(res.json()["dns"]["records"],
                         [{"name": "www.lab.local", "type": "A", "value": "192.168.1.100", "ttl": 3600}])
        self.assertEqual(self.client.get(self.url()).json()["dhcp"]["pools"][0]["name"], "LAN")

    def test_bad_configuration_is_rejected_with_the_reason(self):
        bad = {**CONFIG, "dns": {"enabled": True,
                                 "records": [{"name": "www.lab.local", "address": "999.1.1.1"}]}}
        res = self.client.put(self.url(), bad, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("not an IPv4 address", res.json()["error"]["message"])
        self.assertFalse(self.client.get(self.url()).json()["dhcp"]["enabled"])

    def test_only_servers_have_services(self):
        self.assertEqual(self.client.get(self.url("pc1")).status_code, 404)
        self.assertEqual(self.client.get(self.url("sw1")).status_code, 404)

    def test_clear_syslog(self):
        res = self.client.post(self.url(), {"action": "clear_syslog"}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.client.post(self.url(), {"action": "nope"}, format="json").status_code, 400)

    def test_pc_uses_the_dns_server_from_the_lab(self):
        self.client.put(self.url(), CONFIG, format="json")
        res = self.client.post(f"{self.base}/cli/",
                               {"device_id": "pc1", "command": "nslookup www.lab.local"},
                               format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertIn("Address:  192.168.1.100", res.json()["output"])


DNS = {
    "enabled": True, "zones": ["lab.local"], "forwarder": "192.168.1.53",
    "records": [
        {"name": "www.lab.local", "type": "AAAA", "value": "2001:db8:1::100", "ttl": 60},
        {"name": "lab.local", "type": "MX", "value": "mail.lab.local", "priority": 5},
        {"name": "192.168.1.100", "type": "PTR", "value": "www.lab.local"},
    ],
}


class ServerDNSViewTests(TestCase):
    """Record types, zones, the forwarder, the query log, and DNS over IPv6."""

    setUp = ServerServicesViewTests.setUp
    url = ServerServicesViewTests.url

    def cli(self, device: str, command: str) -> str:
        res = self.client.post(f"{self.base}/cli/", {"device_id": device, "command": command}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()["output"]

    def test_records_zones_and_forwarder_round_trip(self):
        res = self.client.put(self.url(), {"dns": DNS}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        dns = self.client.get(self.url()).json()["dns"]
        self.assertEqual((dns["zones"], dns["forwarder"]), (["lab.local"], "192.168.1.53"))
        self.assertEqual(dns["records"][0]["value"], "2001:DB8:1::100")
        self.assertEqual(dns["records"][1]["priority"], 5)
        self.assertEqual(dns["records"][2]["name"], "100.1.168.192.in-addr.arpa")

    def test_bad_record_names_the_reason(self):
        for dns, reason in (
            ({"records": [{"name": "a.lab", "type": "MX", "value": "10.0.0.1"}]}, "points to a name"),
            ({"records": [{"name": "a.lab", "type": "LOC", "value": "x"}]}, "record type"),
            ({"records": "x"}, "expected a list"), ({"zones": ["a b"]}, "DNS zone"),
            ({"forwarder": "x"}, "DNS forwarder"), ("x", "dns must be an object"),
        ):
            res = self.client.put(self.url(), {"dns": dns}, format="json")
            self.assertEqual(res.status_code, 400, res.content)
            self.assertIn(reason, res.json()["error"]["message"])

    def test_query_log_shows_lookups_and_clears(self):
        self.client.put(self.url(), {"dns": DNS}, format="json")
        self.assertIn("MX preference = 5", self.cli("pc1", "nslookup -type=mx lab.local"))
        dns = self.client.get(self.url()).json()["dns"]
        self.assertEqual([(e["client"], e["type"], e["result"]) for e in dns["log"]],
                         [("192.168.1.10", "MX", "MX 5 mail.lab.local")])
        for action in ("clear_dns_log", "clear_dns_cache"):
            res = self.client.post(self.url(), {"action": action}, format="json")
            self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["dns"]["log"], [])

    def test_ipv6_on_the_server_and_dns_over_it(self):
        self.client.put(self.url(), {"dns": DNS}, format="json")
        for device, ipv6 in (("srv1", {"address": "2001:db8:1::100/64"}),
                             ("pc1", {"address": "2001:db8:1::10/64", "dns": "2001:db8:1::100"})):
            res = self.client.patch(f"{self.base}/devices/{device}/", {"ipv6": ipv6}, format="json")
            self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["ipv6"]["dns"], "2001:DB8:1::100")
        self.assertEqual(res.json()["dns"], "192.168.1.100")        # the IPv4 one is kept
        self.assertIn("Server:  [2001:DB8:1::100]", self.cli("pc1", "nslookup www.lab.local 2001:db8:1::100"))
        self.assertIn("Success rate is 100 percent", self.cli("pc1", "ping www.lab.local"))
        res = self.client.get(f"{self.base}/trace/")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertIn("DNS query AAAA www.lab.local 2001:DB8:1::10 → 2001:DB8:1::100",
                      self.client.get(f"{self.base}/trace/", {"since": 0}).content.decode())
        bad = self.client.patch(f"{self.base}/devices/pc1/",
                                {"ipv6": {"address": "2001:db8:1::10/64", "dns": "8.8.8.8"}}, format="json")
        self.assertEqual(bad.status_code, 400)
        self.assertIn("IPv6 DNS server", bad.json()["error"]["message"])


AAA = {"tacacs": True, "radius": True, "clients": [{"address": "192.168.1.1", "key": "Tac4Key"}],
       "users": [{"username": "netadmin", "password": "Adm1nPass", "privilege": 15}]}


class ServerAAAViewTests(ServerServicesViewTests):
    def test_aaa_section_never_returns_a_password(self):
        res = self.client.put(self.url(), {**CONFIG, "aaa": AAA}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        body = self.client.get(self.url()).json()
        self.assertNotIn("Adm1nPass", repr(body))
        self.assertEqual(body["aaa"]["users"], [{"username": "netadmin", "privilege": 15, "password_set": True}])
        self.assertEqual(body["aaa"]["clients"], AAA["clients"])
        self.assertTrue(body["aaa"]["tacacs"] and body["aaa"]["radius"])

    def test_a_user_without_a_password_keeps_it_and_a_new_one_needs_one(self):
        self.client.put(self.url(), {**CONFIG, "aaa": AAA}, format="json")
        keep = {**AAA, "users": [{"username": "netadmin", "privilege": 1, "password": ""}]}
        self.assertEqual(self.client.put(self.url(), {**CONFIG, "aaa": keep}, format="json").status_code, 200)
        new = {**AAA, "users": [{"username": "other", "privilege": 1}]}
        res = self.client.put(self.url(), {**CONFIG, "aaa": new}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("enter a password", res.json()["error"]["message"])

    def test_put_without_aaa_keeps_it_and_the_log_clears(self):
        self.client.put(self.url(), {**CONFIG, "aaa": AAA}, format="json")
        self.client.put(self.url(), CONFIG, format="json")
        self.assertTrue(self.client.get(self.url()).json()["aaa"]["tacacs"])
        res = self.client.post(self.url(), {"action": "clear_aaa_log"}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["aaa"]["log"], [])


FILES = {"tftp": True, "ftp": True, "anonymous": False,
         "accounts": [{"username": "backup", "password": "Bk1Backup", "write": True}],
         "files": [{"name": "r1-confg", "text": "hostname R1\n"}]}


class ServerFilesViewTests(ServerServicesViewTests):
    def test_files_section_never_returns_a_password_or_file_text(self):
        res = self.client.put(self.url(), {**CONFIG, "files": FILES}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        body = self.client.get(self.url()).json()
        self.assertNotIn("Bk1Backup", repr(body))
        self.assertNotIn("hostname R1", repr(body))
        files = body["files"]
        self.assertTrue(files["tftp"] and files["ftp"])
        self.assertEqual(files["accounts"], [{"username": "backup", "write": True, "password_set": True}])
        names = {f["name"]: f for f in files["files"]}
        self.assertEqual(names["r1-confg"]["size"], 12)
        self.assertTrue(any(f["readonly"] for f in files["files"]))      # the platform images

    def test_read_and_delete_a_file(self):
        self.client.put(self.url(), {**CONFIG, "files": FILES}, format="json")
        res = self.client.post(self.url(), {"action": "read_file", "name": "r1-confg"}, format="json")
        self.assertEqual(res.json(), {"name": "r1-confg", "text": "hostname R1\n"})
        res = self.client.post(self.url(), {"action": "delete_file", "name": "r1-confg"}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertNotIn("r1-confg", [f["name"] for f in res.json()["files"]["files"]])
        res = self.client.post(self.url(), {"action": "read_file", "name": "r1-confg"}, format="json")
        self.assertEqual(res.status_code, 404)
        image = next(f["name"] for f in self.client.get(self.url()).json()["files"]["files"] if f["readonly"])
        res = self.client.post(self.url(), {"action": "delete_file", "name": image}, format="json")
        self.assertEqual(res.status_code, 400)
        res = self.client.post(self.url(), {"action": "delete_file"}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_put_without_files_keeps_them_and_the_log_clears(self):
        self.client.put(self.url(), {**CONFIG, "files": FILES}, format="json")
        self.client.put(self.url(), CONFIG, format="json")
        body = self.client.get(self.url()).json()
        self.assertTrue(body["files"]["ftp"])
        res = self.client.post(self.url(), {"action": "clear_file_log"}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["files"]["log"], [])

    def test_a_bad_files_section_changes_nothing(self):
        bad = {**FILES, "accounts": [{"username": "anonymous", "password": "x"}]}
        res = self.client.put(self.url(), {**CONFIG, "files": bad, "aaa": AAA}, format="json")
        self.assertEqual(res.status_code, 400)
        body = self.client.get(self.url()).json()
        self.assertFalse(body["files"]["ftp"])
        self.assertFalse(body["aaa"]["tacacs"])


SNMP_AGENT = [
    "interface vlan 1", "ip address 192.168.1.2 255.255.255.0", "no shutdown", "exit",
    "snmp-server community LabRead9 RO", "snmp-server community LabWrite9 RW",
    "snmp-server group NMS v3 priv",
    "snmp-server user nms NMS v3 auth sha AuthPass77 priv aes 128 PrivPass77",
    "snmp-server host 192.168.1.100 version 2c LabRead9", "snmp-server enable traps",
]
V3 = {"version": "3", "user": "nms", "level": "priv", "auth": "sha", "auth_password": "AuthPass77",
      "priv": "aes128", "priv_password": "PrivPass77"}


class ServerSnmpViewTests(ServerServicesViewTests):
    def setUp(self):
        super().setUp()
        for command in ["", "enable", "configure terminal", *SNMP_AGENT, "end"]:
            res = self.client.post(f"{self.base}/cli/", {"device_id": "sw1", "command": command}, format="json")
            self.assertEqual(res.status_code, 200, res.content)

    def poll(self, **body):
        return self.client.post(self.url(), {"target": "192.168.1.2", **body}, format="json")

    def test_get_walk_and_set(self):
        res = self.poll(action="snmp_get", version="2c", community="LabRead9")
        self.assertEqual(res.status_code, 200, res.content)
        rows = {r["name"]: r["value"] for r in res.json()["varbinds"]}
        self.assertEqual(rows["sysName.0"], "SW1")
        self.assertEqual(len(rows), 6)
        res = self.poll(action="snmp_walk", version="2c", community="LabRead9", subtree="ifDescr")
        self.assertIn("FastEthernet0/1", [r["value"] for r in res.json()["varbinds"]])
        res = self.poll(action="snmp_set", version="2c", community="LabRead9", oid="sysLocation.0", value="Lab")
        self.assertFalse(res.json()["ok"])
        res = self.poll(action="snmp_set", version="2c", community="LabWrite9", oid="sysLocation.0", value="Lab")
        self.assertTrue(res.json()["ok"], res.json())
        out = self.client.post(f"{self.base}/cli/", {"device_id": "sw1", "command": "show running-config"},
                               format="json").json()["output"]
        self.assertIn("snmp-server location Lab", out)

    def test_v3_never_echoes_the_passwords(self):
        res = self.poll(action="snmp_get", oids=["sysName.0"], **V3)
        self.assertEqual(res.json()["varbinds"][0]["value"], "SW1")
        res = self.poll(action="snmp_get", oids=["sysName.0"], **{**V3, "level": "auth"})
        self.assertIn("authorizationError", res.json()["error"])
        trace = self.client.get(f"{self.base}/trace/").content.decode()
        for secret in ("AuthPass77", "PrivPass77"):
            self.assertNotIn(secret, trace)
            self.assertNotIn(secret, repr(self.client.get(self.url()).json()))

    def test_bad_requests(self):
        self.assertEqual(self.poll(action="snmp_get", version="2c", community="").status_code, 400)
        self.assertEqual(self.poll(action="snmp_get", version="9", community="x").status_code, 400)
        self.assertEqual(self.poll(action="snmp_walk", version="2c", community="x", subtree="nope").status_code, 400)
        self.assertEqual(self.poll(action="snmp_get", target="", version="2c", community="x").status_code, 400)
        self.assertEqual(self.client.post(self.url("pc1"), {"action": "snmp_get"}, format="json").status_code, 404)

    def test_receiver_users_and_trap_log(self):
        snmp = {"enabled": True, "users": [{"name": "nms", "auth": "sha", "auth_password": "AuthPass77",
                                            "priv": "", "priv_password": ""}]}
        res = self.client.put(self.url(), {**CONFIG, "snmp": snmp}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.client.post(f"{self.base}/cli/", {"device_id": "sw1", "command": "configure terminal"}, format="json")
        for command in ("snmp-server location Rack 2", "end"):
            self.client.post(f"{self.base}/cli/", {"device_id": "sw1", "command": command}, format="json")
        self.client.get(f"{self.base}/live/")
        from apps.labs.services import simulation_adapter as adapter
        sid = self.base.rsplit("/", 1)[1]
        adapter._sessions[sid].simulation.advance_time(5)
        body = self.client.get(self.url()).json()
        self.assertNotIn("AuthPass77", repr(body))
        self.assertEqual(body["snmp"]["users"][0]["auth_set"], True)
        self.assertTrue(any(e["trap"] == "ciscoConfigManEvent" for e in body["snmp"]["log"]), body["snmp"])
        res = self.client.post(self.url(), {"action": "clear_snmp_log"}, format="json")
        self.assertEqual(res.json()["snmp"]["log"], [])


class ServerWebViewTests(TestCase):
    """Web pages: edited on the server, opened on PC1 (DNS on SRV1)."""

    url = ServerServicesViewTests.url

    def setUp(self):
        ServerServicesViewTests.setUp(self)
        self.put({"http": True, "https": True})

    def put(self, web: dict):
        res = self.client.put(self.url(), {**CONFIG, "web": web}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def act(self, action: str, status: int = 200, **body) -> dict:
        res = self.client.post(self.url(), {"action": action, **body}, format="json")
        self.assertEqual(res.status_code, status, res.content)
        return res.json()

    def browse(self, url, device: str = "pc1", status: int = 200) -> dict:
        res = self.client.post(f"{self.base}/devices/{device}/browse/", {"url": url}, format="json")
        self.assertEqual(res.status_code, status, res.content)
        return res.json()

    def test_default_pages_and_a_server_that_is_off(self):
        web = self.put({"http": False, "https": False})["web"]
        self.assertEqual([p["name"] for p in web["pages"]], ["404.html", "index.html", "style.css"])
        self.assertEqual(self.browse("www.lab.local")["error"], "refused")

    def test_edit_a_page_and_open_it_on_a_pc(self):
        self.assertIn("<h1>", self.act("read_page", name="index.html")["text"])
        state = self.act("save_page", name="index.html", text='<link rel="stylesheet" href="style.css"><h1>Mine</h1>')
        self.assertNotIn("Mine", repr(state))
        page = self.browse("www.lab.local")
        self.assertEqual((page["url"], page["status"], page["error"], page["address"]),
                         ("http://www.lab.local/", 200, "", "192.168.1.100"))
        self.assertIn("<h1>Mine</h1>", page["text"])
        self.assertIn("font-family", page["styles"]["style.css"])
        self.assertEqual(self.browse("https://www.lab.local/")["certificate"], "SRV1")
        self.assertEqual(self.browse("http://www.lab.local/nope.html")["status"], 404)
        self.assertEqual(self.browse("http://localhost/", device="srv1")["status"], 200)
        # The requests are in the log and, for http, in the packet trace.
        log = self.client.get(self.url()).json()["web"]["log"]
        self.assertEqual([(r["path"], r["status"]) for r in log][:2], [("/", 200), ("/style.css", 200)])
        trace = self.client.get(f"{self.base}/trace/?since=0").content.decode()
        for text in ("HTTP GET / (Host: www.lab.local)", "TLS Client Hello (SNI=www.lab.local)", '"protocol":"TLS"'):
            self.assertIn(text, trace)
        self.assertNotIn("Mine", trace)
        self.assertEqual(self.act("clear_web_log")["web"]["log"], [])
        self.act("restore_page", name="index.html")
        self.assertIn("It works!", self.browse("www.lab.local")["text"])

    def test_pages_are_kept_by_save_stop_and_start(self):
        self.act("save_page", name="about.html", text="About us")
        self.put({"http": True, "https": False})            # the form sends no pages
        kept = self.client.get(f"{self.base}/configs/").json()["devices"]["srv1"]
        doc = {**TOPOLOGY, "nodes": [{**n, "config": kept} if n["id"] == "srv1" else n for n in TOPOLOGY["nodes"]]}
        res = self.client.post("/api/v1/labs/simulations/", doc, format="json")
        self.assertEqual((res.status_code, res.json()["config_errors"]), (201, {}))
        self.base = f"/api/v1/labs/simulations/{res.json()['id']}"
        self.assertEqual(self.browse("www.lab.local/about.html")["text"], "About us")

    def test_bad_pages_and_addresses(self):
        self.act("save_page", 400, name="../x.html", text="")
        self.act("save_page", 400, name="x.html")
        self.act("save_page", 400, name="x.html", text="x" * (64 * 1024 + 1))
        self.act("read_page", 404, name="x.html")
        self.act("delete_page", 404, name="x.html")
        self.act("restore_page", 400, name="x.html")
        self.assertEqual(self.act("delete_page", name="404.html")["web"]["missing_defaults"], ["404.html"])
        for url in (None, "", "ftp://www.lab.local/", "javascript:alert(1)", 5):
            self.browse(url, status=400)
        self.browse("www.lab.local", device="sw1", status=404)
        self.assertEqual(self.browse("nope.lab.local")["error"], "name")
