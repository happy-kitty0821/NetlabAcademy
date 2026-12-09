"""
apps.courses.tests.test_checks_nat
----------------------------------
NAT checks: whether a router translates an inside host on its way to an
outside address (and to what), however the NAT is set up, and the checks
suggested from a solution lab that sets up NAT.

The lab: PC1 (192.168.1.10), PC3 (.11) and PC4 (.12) - SW1 - R1 - R2 - SRV
(8.8.8.8).  The solution gives PC3 a static address, PATs the rest of the
LAN on R1's outside port, and leaves PC4 out.
"""

from __future__ import annotations

import copy

from django.test import SimpleTestCase

from apps.courses import check_suggest
from apps.courses import checks as lab_checks

from .check_lab import _edge, _node

BASE = {
    "R1": "hostname R1\ninterface GigabitEthernet0/0\n ip address 192.168.1.1 255.255.255.0\n no shutdown\n"
          "interface GigabitEthernet0/1\n ip address 203.0.113.1 255.255.255.0\n no shutdown\n"
          "ip route 0.0.0.0 0.0.0.0 203.0.113.2\n",
    "R2": "hostname R2\ninterface GigabitEthernet0/0\n ip address 8.8.8.1 255.255.255.0\n no shutdown\n"
          "interface GigabitEthernet0/1\n ip address 203.0.113.2 255.255.255.0\n no shutdown\n",
}
NAT = {
    "R1": "access-list 1 deny host 192.168.1.12\naccess-list 1 permit 192.168.1.0 0.0.0.255\n"
          "interface GigabitEthernet0/0\n ip nat inside\ninterface GigabitEthernet0/1\n ip nat outside\n"
          "ip nat inside source list 1 interface GigabitEthernet0/1 overload\n"
          "ip nat inside source static 192.168.1.11 203.0.113.11\n",
    "R2": "",
}


def _lab(with_nat: bool, r1_nat: str | None = None) -> dict:
    canvas = {
        "nodes": [_node("r1", "cisco-2911", "router", "R1"), _node("r2", "cisco-2911", "router", "R2"),
                  _node("sw1", "cisco-2960", "switch", "SW1"),
                  _node("pc1", "cisco-pc", "host", "PC1", ip="192.168.1.10/24", gateway="192.168.1.1"),
                  _node("pc3", "cisco-pc", "host", "PC3", ip="192.168.1.11/24", gateway="192.168.1.1"),
                  _node("pc4", "cisco-pc", "host", "PC4", ip="192.168.1.12/24", gateway="192.168.1.1"),
                  _node("srv", "cisco-pc", "host", "SRV", ip="8.8.8.8/24", gateway="8.8.8.1")],
        "edges": [_edge("e1", "pc1", "eth0", "sw1", "Fa0/1"), _edge("e2", "pc3", "eth0", "sw1", "Fa0/2"),
                  _edge("e3", "pc4", "eth0", "sw1", "Fa0/3"), _edge("e4", "sw1", "Fa0/24", "r1", "Gi0/0"),
                  _edge("e5", "r1", "Gi0/1", "r2", "Gi0/1"), _edge("e6", "r2", "Gi0/0", "srv", "eth0")],
    }
    for node in canvas["nodes"]:
        name = node["data"]["hostname"]
        if name in BASE:
            extra = (r1_nat if (name == "R1" and r1_nat is not None) else NAT[name]) if with_nat else ""
            node["data"]["config"] = {"startup_config": BASE[name] + extra + "end\n"}
    return canvas


STARTER = _lab(False)
SOLUTION = _lab(True)

CHECKS = [
    {"kind": "nat", "device": "r1", "protocol": "icmp", "src": "192.168.1.10", "dst": "8.8.8.8",
     "expect": "translated", "global_ip": "203.0.113.1"},
    {"kind": "nat", "device": "r1", "protocol": "tcp", "src": "192.168.1.11", "dst": "8.8.8.8",
     "port": 443, "expect": "translated", "global_ip": "203.0.113.11"},
    {"kind": "nat", "device": "r1", "protocol": "ip", "src": "192.168.1.10", "dst": "8.8.8.8",
     "expect": "translated"},
    {"kind": "ping", "device": "pc1", "target": "8.8.8.8", "expect": "reach"},
]


class NatCheckTests(SimpleTestCase):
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

    def test_details(self):
        details = [r["detail"] for r in self.done["results"]]
        self.assertEqual(details[0], "Translated to 203.0.113.1 (access list 1, interface Gi0/1 overload)")
        self.assertEqual(details[1], "Translated to 203.0.113.11 (static mapping 192.168.1.11 -> 203.0.113.11)")
        self.assertIn("Not translated: no NAT is configured", self.before["results"][0]["detail"])

    def test_a_host_the_list_leaves_out(self):
        checks = lab_checks.clean_checks([
            {"kind": "nat", "device": "r1", "protocol": "icmp", "src": "192.168.1.12", "dst": "8.8.8.8",
             "expect": "untranslated"},
            {"kind": "nat", "device": "r1", "protocol": "icmp", "src": "192.168.1.12", "dst": "8.8.8.8",
             "expect": "translated"},
        ], STARTER)
        results = lab_checks.run_checks(checks, SOLUTION, STARTER)["results"]
        self.assertTrue(results[0]["passed"], results[0]["detail"])
        self.assertFalse(results[1]["passed"])
        self.assertIn("no static mapping or ip nat inside source list matches it", results[1]["detail"])

    def test_wrong_global_address_fails(self):
        check = lab_checks.clean_checks([{**CHECKS[0], "global_ip": "203.0.113.99"}], STARTER)
        result = lab_checks.run_checks(check, SOLUTION, STARTER)["results"][0]
        self.assertFalse(result["passed"])

    def test_a_pool_passes_for_any_of_its_addresses(self):
        pool = ("access-list 1 permit 192.168.1.0 0.0.0.255\n"
                "interface GigabitEthernet0/0\n ip nat inside\ninterface GigabitEthernet0/1\n ip nat outside\n"
                "ip nat pool PUB 203.0.113.20 203.0.113.30 netmask 255.255.255.0\n"
                "ip nat inside source list 1 pool PUB\n")
        other = _lab(True, pool)
        checks = lab_checks.clean_checks([
            {**CHECKS[0], "global_ip": "203.0.113.25"},
            {**CHECKS[0], "global_ip": "203.0.113.31"},
        ], STARTER)
        results = lab_checks.run_checks(checks, other, STARTER)["results"]
        self.assertTrue(results[0]["passed"], results[0]["detail"])
        self.assertFalse(results[1]["passed"], results[1]["detail"])
        self.assertIn("203.0.113.20-203.0.113.30", results[0]["detail"])

    def test_missing_inside_marking_fails(self):
        broken = NAT["R1"].replace("interface GigabitEthernet0/0\n ip nat inside\n", "")
        result = lab_checks.run_checks(self.cleaned[:1], _lab(True, broken), STARTER)["results"][0]
        self.assertFalse(result["passed"])
        self.assertIn("is not an ip nat inside interface", result["detail"])

    def test_descriptions(self):
        hostnames = {"r1": "R1"}
        self.assertEqual(lab_checks.describe(self.cleaned[0], hostnames),
                         "R1 translates ping (ICMP echo) from 192.168.1.10 to 8.8.8.8 to 203.0.113.1")
        self.assertEqual(lab_checks.describe(self.cleaned[1], hostnames),
                         "R1 translates TCP from 192.168.1.11 to 8.8.8.8 port 443 to 203.0.113.11")
        untranslated = lab_checks.clean_checks([{**CHECKS[0], "expect": "untranslated"}], STARTER)[0]
        self.assertEqual(untranslated["global_ip"], "")
        self.assertEqual(lab_checks.describe(untranslated, hostnames),
                         "R1 doesn't translate ping (ICMP echo) from 192.168.1.10 to 8.8.8.8")

    def test_validation(self):
        bad = [
            {"kind": "nat", "device": "r1", "protocol": "icmp", "src": "192.168.1.10"},
            {"kind": "nat", "device": "sw1", "protocol": "icmp", "src": "1.1.1.1", "dst": "2.2.2.2"},
            {"kind": "nat", "device": "r1", "protocol": "icmp", "src": "1.1.1.1", "dst": "2.2.2.2",
             "global_ip": "nope"},
            {"kind": "nat", "device": "r1", "protocol": "icmp", "src": "1.1.1.1", "dst": "2.2.2.2",
             "expect": "maybe"},
        ]
        for raw in bad:
            with self.subTest(raw=raw):
                with self.assertRaises(Exception):
                    lab_checks.clean_checks([raw], STARTER)


class NatSuggestionTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.result = check_suggest.suggest(STARTER, SOLUTION)
        cls.nat = [s["check"] for s in cls.result["suggestions"] if s["check"]["kind"] == "nat"]

    def test_suggests_translated_hosts_and_one_left_out(self):
        by_src = {c["src"]: c for c in self.nat}
        self.assertEqual(by_src["192.168.1.10"]["expect"], "translated")
        self.assertEqual(by_src["192.168.1.10"]["global_ip"], "203.0.113.1")
        self.assertEqual(by_src["192.168.1.11"]["global_ip"], "203.0.113.11")
        self.assertEqual(by_src["192.168.1.12"]["expect"], "untranslated")
        self.assertTrue(all(c["dst"] == "8.8.8.8" for c in self.nat))
        categories = {s["category"] for s in self.result["suggestions"] if s["check"]["kind"] == "nat"}
        self.assertEqual(categories, {"NAT"})

    def test_no_config_line_suggestions_for_nat(self):
        configs = [s["check"].get("line", "") for s in self.result["suggestions"]
                   if s["check"]["kind"] == "config"]
        self.assertFalse([c for c in configs if "ip nat" in c], configs)

    def test_suggestions_pass_on_the_solution(self):
        checks = lab_checks.clean_checks(self.nat, STARTER)
        on_solution = lab_checks.run_checks(checks, SOLUTION, STARTER)
        self.assertEqual(on_solution["score"], on_solution["total"],
                         [c for c in on_solution["results"] if not c["passed"]])

    def test_the_solution_itself_suggests_no_nat_checks(self):
        result = check_suggest.suggest(copy.deepcopy(SOLUTION), SOLUTION)
        self.assertNotIn("nat", [s["check"]["kind"] for s in result["suggestions"]])
