"""
apps.courses.tests.test_checks_acl
----------------------------------
Access-list checks: a described packet is permitted or denied by the list
applied to a port, whatever the list is called or however it is written,
and the checks suggested from a solution lab that applies lists.

The lab: PC1 (10.1.1.10) - R1 - R2 - PC2 (10.2.2.10) and SRV (10.2.2.20).
The solution stops PC1 pinging PC2 and allows web traffic to SRV only.
"""

from __future__ import annotations

import copy

from django.test import SimpleTestCase

from apps.courses import check_suggest
from apps.courses import checks as lab_checks

from .check_lab import _edge, _node

BASE = {
    "R1": "hostname R1\ninterface GigabitEthernet0/0\n ip address 10.1.1.1 255.255.255.0\n no shutdown\n"
          "interface GigabitEthernet0/1\n ip address 10.0.12.1 255.255.255.252\n no shutdown\n"
          "ip route 10.2.2.0 255.255.255.0 10.0.12.2\n",
    "R2": "hostname R2\ninterface GigabitEthernet0/0\n ip address 10.2.2.1 255.255.255.0\n no shutdown\n"
          "interface GigabitEthernet0/1\n ip address 10.0.12.2 255.255.255.252\n no shutdown\n"
          "ip route 10.1.1.0 255.255.255.0 10.0.12.1\n",
}
ACL = {
    "R1": "",
    "R2": "ip access-list extended FROM-LAN1\n deny icmp host 10.1.1.10 host 10.2.2.10 echo\n"
          " permit tcp any host 10.2.2.20 eq www\n permit icmp any any\n"
          "interface GigabitEthernet0/1\n ip access-group FROM-LAN1 in\n",
}


def _lab(with_acl: bool) -> dict:
    canvas = {
        "nodes": [_node("r1", "cisco-2911", "router", "R1"), _node("r2", "cisco-2911", "router", "R2"),
                  _node("sw2", "cisco-2960", "switch", "SW2"),
                  _node("pc1", "cisco-pc", "host", "PC1", ip="10.1.1.10/24", gateway="10.1.1.1"),
                  _node("pc2", "cisco-pc", "host", "PC2", ip="10.2.2.10/24", gateway="10.2.2.1"),
                  _node("srv", "cisco-pc", "host", "SRV", ip="10.2.2.20/24", gateway="10.2.2.1")],
        "edges": [_edge("e1", "pc1", "eth0", "r1", "Gi0/0"), _edge("e2", "r1", "Gi0/1", "r2", "Gi0/1"),
                  _edge("e3", "r2", "Gi0/0", "sw2", "Fa0/24"), _edge("e4", "pc2", "eth0", "sw2", "Fa0/1"),
                  _edge("e5", "srv", "eth0", "sw2", "Fa0/2")],
    }
    for node in canvas["nodes"]:
        name = node["data"]["hostname"]
        if name in BASE:
            node["data"]["config"] = {"startup_config": BASE[name] + (ACL[name] if with_acl else "") + "end\n"}
    return canvas


STARTER = _lab(False)
SOLUTION = _lab(True)

FLOW = {"kind": "acl", "device": "r2", "interface": "Gi0/1", "direction": "in"}
CHECKS = [
    {**FLOW, "protocol": "icmp", "src": "10.1.1.10", "dst": "10.2.2.10", "expect": "deny"},
    {**FLOW, "protocol": "tcp", "src": "10.1.1.10", "dst": "10.2.2.10", "port": 80,
     "expect": "deny"},
    {**FLOW, "protocol": "udp", "src": "10.1.1.10", "dst": "10.2.2.20", "port": 53,
     "expect": "deny"},
    {"kind": "ping", "device": "pc1", "target": "10.2.2.10", "expect": "fail"},
]
STILL_OPEN = [
    {**FLOW, "protocol": "tcp", "src": "10.1.1.10", "dst": "10.2.2.20", "port": 80},
    {**FLOW, "protocol": "icmp", "src": "10.1.1.10", "dst": "10.2.2.20"},
    {"kind": "ping", "device": "pc1", "target": "10.2.2.20"},
]


class AclCheckTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cleaned = lab_checks.clean_checks(CHECKS, STARTER)
        cls.done = lab_checks.run_checks(cls.cleaned, SOLUTION, STARTER)
        cls.before = lab_checks.run_checks(cls.cleaned, STARTER, STARTER)

    def test_every_check_passes_on_the_solution(self):
        for item in self.done["results"]:
            with self.subTest(check=item):
                self.assertTrue(item["passed"], item.get("detail"))

    def test_and_fails_on_the_starting_lab(self):
        for item in self.before["results"]:
            with self.subTest(check=item):
                self.assertFalse(item["passed"], item.get("detail"))

    def test_permitted_traffic_still_passes(self):
        checks = lab_checks.clean_checks(STILL_OPEN, STARTER)
        result = lab_checks.run_checks(checks, SOLUTION, STARTER)
        self.assertEqual(result["score"], result["total"],
                         [c for c in result["results"] if not c["passed"]])

    def test_details_name_the_entry_or_the_implicit_deny(self):
        details = [r["detail"] for r in self.done["results"]]
        self.assertIn("entry 10", details[0])
        self.assertIn("implicit deny", details[1])
        self.assertIn("no access list is applied", self.before["results"][0]["detail"])

    def test_an_equivalent_numbered_list_gets_the_same_credit(self):
        other = copy.deepcopy(STARTER)
        r2 = next(n for n in other["nodes"] if n["id"] == "r2")
        r2["data"]["config"]["startup_config"] = BASE["R2"] + (
            "access-list 150 permit tcp 10.1.1.0 0.0.0.255 host 10.2.2.20 eq 80\n"
            "access-list 150 deny icmp any host 10.2.2.10\n"
            "access-list 150 permit icmp any any\n"
            "interface GigabitEthernet0/1\n ip access-group 150 in\nend\n")
        result = lab_checks.run_checks(self.cleaned, other, STARTER)
        self.assertEqual(result["score"], result["total"],
                         [c for c in result["results"] if not c["passed"]])

    def test_descriptions(self):
        hostnames = {"r2": "R2", "pc1": "PC1"}
        text = lab_checks.describe(self.cleaned[1], hostnames)
        self.assertEqual(text, "Gi0/1 on R2 denies TCP from 10.1.1.10 to 10.2.2.10 port 80 inbound")
        text = lab_checks.describe(self.cleaned[0], hostnames)
        self.assertIn("ping (ICMP echo)", text)

    def test_validation(self):
        bad = [
            {**FLOW, "protocol": "icmp", "src": "10.1.1.10"},                         # no destination
            {**FLOW, "protocol": "gre", "src": "10.1.1.10", "dst": "10.2.2.10"},
            {**FLOW, "direction": "both", "protocol": "ip", "src": "1.1.1.1", "dst": "2.2.2.2"},
            {**FLOW, "protocol": "tcp", "src": "1.1.1.1", "dst": "2.2.2.2", "port": 70000},
            {**FLOW, "device": "pc1", "protocol": "ip", "src": "1.1.1.1", "dst": "2.2.2.2"},
        ]
        for raw in bad:
            with self.subTest(raw=raw):
                with self.assertRaises(Exception):
                    lab_checks.clean_checks([raw], STARTER)

    def test_port_is_dropped_for_icmp(self):
        check = lab_checks.clean_checks([{**FLOW, "protocol": "icmp", "src": "1.1.1.1",
                                          "dst": "2.2.2.2", "port": 80}], STARTER)[0]
        self.assertIsNone(check["port"])


class AclSuggestionTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.result = check_suggest.suggest(STARTER, SOLUTION)
        cls.acl = [s for s in cls.result["suggestions"] if s["check"]["kind"] == "acl"]

    def test_suggests_denied_and_still_permitted_packets(self):
        self.assertTrue(self.acl)
        self.assertTrue(all(s["category"] == "Access lists" for s in self.acl))
        expects = {s["check"]["expect"] for s in self.acl}
        self.assertEqual(expects, {"permit", "deny"})
        denied = [s["check"] for s in self.acl if s["check"]["expect"] == "deny"]
        self.assertIn(("icmp", "10.1.1.10", "10.2.2.10"),
                      {(c["protocol"], c["src"], c["dst"]) for c in denied})

    def test_no_config_line_suggestions_for_the_lists(self):
        configs = [s["check"].get("line", "") for s in self.result["suggestions"]
                   if s["check"]["kind"] == "config"]
        self.assertFalse([c for c in configs if "access-list" in c or "access-group" in c], configs)

    def test_suggestions_pass_on_the_solution(self):
        checks = lab_checks.clean_checks([s["check"] for s in self.acl], STARTER)
        on_solution = lab_checks.run_checks(checks, SOLUTION, STARTER)
        self.assertEqual(on_solution["score"], on_solution["total"],
                         [c for c in on_solution["results"] if not c["passed"]])

    def test_the_solution_itself_suggests_no_acl_checks(self):
        result = check_suggest.suggest(copy.deepcopy(SOLUTION), SOLUTION)
        self.assertNotIn("acl", [s["check"]["kind"] for s in result["suggestions"]])
