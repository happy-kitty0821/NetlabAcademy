"""
apps.courses.tests.test_checks_ipv6
-----------------------------------
IPv6 in assignment checks: a PC's IPv6 address (address check), an
interface's IPv6 address including EUI-64 and link-local (ipv6_address),
pinging an IPv6 address, IPv6 routes (route), and the checks suggested
from a solution lab that adds IPv6.

The lab: PC1 (SLAAC) - SW1 - R1 Gi0/0 (2001:DB8:1::1/64); R1 Gi0/1
(2001:DB8:2::/64 eui-64, link-local FE80::1) - PC2 (2001:DB8:2::10/64);
R1 has a static route to 2001:DB8:9::/64 via 2001:DB8:2::99.
"""

from __future__ import annotations

import copy

from django.test import SimpleTestCase

from apps.courses import check_suggest
from apps.courses import checks as lab_checks

from .check_lab import _edge, _node

R1_V6 = ("ipv6 unicast-routing\n"
         "interface GigabitEthernet0/0\n ipv6 address 2001:DB8:1::1/64\n no shutdown\n"
         "interface GigabitEthernet0/1\n ipv6 address FE80::1 link-local\n"
         " ipv6 address 2001:DB8:2::/64 eui-64\n no shutdown\n"
         "!\nipv6 route 2001:DB8:9::/64 2001:DB8:2::99\n")


def _lab(with_v6: bool) -> dict:
    pc1 = _node("pc1", "cisco-pc", "host", "PC1", ip="192.168.1.10/24", gateway="192.168.1.1")
    pc2 = _node("pc2", "cisco-pc", "host", "PC2", ip="192.168.2.10/24", gateway="192.168.2.1")
    r1 = _node("r1", "cisco-2911", "router", "R1")
    r1["data"]["config"] = {"startup_config": "hostname R1\n" + (R1_V6 if with_v6 else "") + "end\n"}
    if with_v6:
        pc1["data"]["config"] = {"ipv6": {"auto": True}}
        pc2["data"]["config"] = {"ipv6": {"address": "2001:db8:2::10/64", "gateway": "fe80::1"}}
    return {
        "nodes": [r1, _node("sw1", "cisco-2960", "switch", "SW1"), pc1, pc2],
        "edges": [_edge("e1", "pc1", "eth0", "sw1", "Fa0/1"), _edge("e2", "sw1", "Fa0/24", "r1", "Gi0/0"),
                  _edge("e3", "r1", "Gi0/1", "pc2", "eth0")],
    }


STARTER = _lab(False)
SOLUTION = _lab(True)

CHECKS = [
    {"kind": "address", "device": "pc2", "address": "2001:db8:2::10/64", "gateway": "FE80::1"},
    {"kind": "ipv6_address", "device": "r1", "interface": "Gi0/0", "address": "2001:db8:1::1/64"},
    {"kind": "ipv6_address", "device": "r1", "interface": "Gi0/1", "address": "2001:db8:2::/64",
     "eui64": True},
    {"kind": "ipv6_address", "device": "r1", "interface": "Gi0/1", "address": "fe80::1"},
    {"kind": "ipv6_address", "device": "pc1", "address": "2001:db8:1::/64", "eui64": True},
    {"kind": "ping", "device": "pc1", "target": "2001:db8:2::10", "expect": "reach"},
    {"kind": "route", "device": "r1", "prefix": "2001:db8:9::1/64", "source": "static",
     "next_hop": "2001:db8:2::99"},
    {"kind": "route", "device": "r1", "prefix": "2001:db8:1::/64", "source": "connected"},
]


class Ipv6CheckTests(SimpleTestCase):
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

    def test_stored_form_uses_ios_spelling(self):
        self.assertEqual(self.cleaned[0]["address"], "2001:DB8:2::10/64")
        self.assertEqual(self.cleaned[0]["gateway"], "FE80::1")
        self.assertEqual(self.cleaned[2]["address"], "2001:DB8:2::/64")
        self.assertEqual(self.cleaned[3]["address"], "FE80::1/64")
        self.assertEqual(self.cleaned[5]["target"], "2001:DB8:2::10")
        self.assertEqual((self.cleaned[6]["prefix"], self.cleaned[6]["next_hop"]),
                         ("2001:DB8:9::/64", "2001:DB8:2::99"))

    def test_details_and_descriptions(self):
        self.assertEqual(self.done["results"][0]["detail"],
                         "IPv6 address 2001:DB8:2::10/64, gateway FE80::1")
        self.assertIn("2001:DB8:1::1/64", self.done["results"][1]["detail"])
        self.assertEqual(self.before["results"][1]["detail"], "IPv6 not enabled")
        names = {"r1": "R1", "pc1": "PC1", "pc2": "PC2"}
        self.assertEqual(lab_checks.describe(self.cleaned[2], names),
                         "Gi0/1 on R1 has an EUI-64 address in 2001:DB8:2::/64")
        self.assertEqual(lab_checks.describe(self.cleaned[1], names),
                         "Gi0/0 on R1 has IPv6 address 2001:DB8:1::1/64")
        self.assertEqual(lab_checks.describe(self.cleaned[5], names), "PC1 can ping 2001:DB8:2::10")
        self.assertEqual(lab_checks.describe(self.cleaned[6], names),
                         "R1 has static route to 2001:DB8:9::/64 via 2001:DB8:2::99")
        self.assertEqual(self.done["results"][6]["detail"], "Static via 2001:DB8:2::99")
        self.assertEqual(self.done["results"][7]["detail"], "Connected")
        self.assertEqual(self.before["results"][6]["detail"], "No route to it")

    def test_a_route_with_another_next_hop_fails(self):
        check = lab_checks.clean_checks([{**CHECKS[6], "next_hop": "2001:db8:2::98"}], STARTER)
        result = lab_checks.run_checks(check, SOLUTION, STARTER)["results"][0]
        self.assertFalse(result["passed"])
        self.assertEqual(result["detail"], "Only a static route via 2001:DB8:2::99")

    def test_absent(self):
        check = lab_checks.clean_checks([{**CHECKS[1], "expect": "absent"}], STARTER)
        self.assertTrue(lab_checks.run_checks(check, STARTER, STARTER)["results"][0]["passed"])
        self.assertFalse(lab_checks.run_checks(check, SOLUTION, STARTER)["results"][0]["passed"])

    def test_validation(self):
        bad = [
            {"kind": "ipv6_address", "device": "r1", "address": "2001:db8::1/64"},       # no port
            {"kind": "ipv6_address", "device": "r1", "interface": "Gi0/0", "address": "2001:db8::1"},
            {"kind": "ipv6_address", "device": "r1", "interface": "Gi0/0", "address": "2001:db8::/80",
             "eui64": True},
            {"kind": "route", "device": "r1", "prefix": "10.0.0.0/24", "next_hop": "2001:db8::1"},
            {"kind": "route", "device": "r1", "prefix": "2001:db8::/64", "next_hop": "10.0.0.1"},
            {"kind": "route", "device": "r1", "prefix": "2001:db8::/129"},
            {"kind": "ping", "device": "pc1", "target": "fe80::1"},
            {"kind": "ping", "device": "pc1", "target": "2001:db8::zz"},
            {"kind": "address", "device": "pc1", "address": "2001:db8::1/64", "gateway": "10.0.0.1"},
        ]
        for raw in bad:
            with self.subTest(raw=raw):
                with self.assertRaises(Exception):
                    lab_checks.clean_checks([raw], STARTER)


class Ipv6SuggestionTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.result = check_suggest.suggest(STARTER, SOLUTION)
        cls.v6 = [s["check"] for s in cls.result["suggestions"] if s["category"] == "IPv6"]

    def test_suggests_the_router_and_pc_addresses(self):
        kinds = sorted((c["kind"], c.get("interface", ""), c["address"]) for c in self.v6)
        self.assertIn(("address", "", "2001:DB8:2::10/64"), kinds)
        self.assertIn(("ipv6_address", "Gi0/0", "2001:DB8:1::1/64"), kinds)
        self.assertIn(("ipv6_address", "Gi0/1", "2001:DB8:2::/64"), kinds)
        # PC1 uses SLAAC: an EUI-64 address in the prefix R1 advertises.
        self.assertIn(("ipv6_address", "pc1", True, "2001:DB8:1::/64"),
                      [(c["kind"], c["device"], c.get("eui64"), c["address"]) for c in self.v6])

    def test_suggests_the_static_route(self):
        routes = [s["check"] for s in self.result["suggestions"] if s["check"]["kind"] == "route"]
        self.assertIn({"kind": "route", "device": "r1", "prefix": "2001:DB8:9::/64", "source": "static",
                       "next_hop": "2001:DB8:2::99"},
                      [{k: c[k] for k in ("kind", "device", "prefix", "source", "next_hop")}
                       for c in routes])
        configs = [s["check"].get("line", "") for s in self.result["suggestions"]]
        self.assertFalse(any("ipv6 route" in line for line in configs))

    def test_suggestions_pass_on_the_solution(self):
        checks = lab_checks.clean_checks(self.v6, STARTER)
        on_solution = lab_checks.run_checks(checks, SOLUTION, STARTER)
        self.assertEqual(on_solution["score"], on_solution["total"],
                         [c for c in on_solution["results"] if not c["passed"]])

    def test_the_solution_itself_suggests_no_ipv6_checks(self):
        result = check_suggest.suggest(copy.deepcopy(SOLUTION), SOLUTION)
        self.assertNotIn("IPv6", [s["category"] for s in result["suggestions"]])
