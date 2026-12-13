"""
apps.courses.tests.test_checks_ospfv3
-------------------------------------
OSPFv3 in assignment checks: the OSPF neighbor, interface and router
checks with ``ipv6`` set, OSPFv3 route types in the IPv6 routing table
(O, OI, OE2) and the checks suggested from an OSPFv3 solution lab.

The lab (IPv6 only): R1 --(area 0)-- R2 --(area 1)-- R3, so R2 is the
ABR.  R1 originates a default route, so R1 is an ASBR and R3 learns an
OE2 ::/0.  R2's Gi0/0 is point-to-point with cost 5.
"""

from __future__ import annotations

import copy

from django.test import SimpleTestCase

from apps.courses import check_suggest
from apps.courses import checks as lab_checks

from .check_lab import _edge, _node

BASE = {
    "R1": "hostname R1\nipv6 unicast-routing\n"
          "interface GigabitEthernet0/0\n ipv6 address 2001:DB8:12::1/64\n no shutdown\n"
          "interface Loopback0\n ipv6 address 2001:DB8:11::1/64\n",
    "R2": "hostname R2\nipv6 unicast-routing\n"
          "interface GigabitEthernet0/0\n ipv6 address 2001:DB8:12::2/64\n no shutdown\n"
          "interface GigabitEthernet0/1\n ipv6 address 2001:DB8:23::2/64\n no shutdown\n",
    "R3": "hostname R3\nipv6 unicast-routing\n"
          "interface GigabitEthernet0/1\n ipv6 address 2001:DB8:23::3/64\n no shutdown\n"
          "interface Loopback0\n ipv6 address 2001:DB8:33::1/64\n",
}
OSPF = {
    "R1": "interface GigabitEthernet0/0\n ipv6 ospf network point-to-point\n ipv6 ospf 1 area 0\n"
          "interface Loopback0\n ipv6 ospf 1 area 0\n"
          "ipv6 router ospf 1\n router-id 1.1.1.1\n default-information originate always\n",
    "R2": "interface GigabitEthernet0/0\n ipv6 ospf network point-to-point\n ipv6 ospf cost 5\n"
          " ipv6 ospf 1 area 0\n"
          "interface GigabitEthernet0/1\n ipv6 ospf 1 area 1\n"
          "ipv6 router ospf 1\n router-id 2.2.2.2\n",
    "R3": "interface GigabitEthernet0/1\n ipv6 ospf 1 area 1\n"
          "interface Loopback0\n ipv6 ospf 1 area 1\n"
          "ipv6 router ospf 1\n router-id 3.3.3.3\n",
}


def _lab(with_ospf: bool) -> dict:
    canvas = {
        "nodes": [_node(n.lower(), "cisco-2911", "router", n) for n in ("R1", "R2", "R3")],
        "edges": [_edge("e1", "r1", "Gi0/0", "r2", "Gi0/0"), _edge("e2", "r2", "Gi0/1", "r3", "Gi0/1")],
    }
    for node in canvas["nodes"]:
        name = node["data"]["hostname"]
        node["data"]["config"] = {"startup_config": BASE[name] + (OSPF[name] if with_ospf else "") + "end\n"}
    return canvas


STARTER = _lab(False)
SOLUTION = _lab(True)

CHECKS = [
    {"kind": "ospf_neighbor", "device": "r1", "neighbor": "r2", "interface": "Gi0/0", "state": "full",
     "ipv6": True},
    {"kind": "ospf_neighbor", "device": "r3", "neighbor": "r2", "ipv6": True},
    {"kind": "ospf_interface", "device": "r2", "interface": "Gi0/0", "area": "0", "cost": 5,
     "network": "point-to-point", "role": "P2P", "ipv6": True},
    {"kind": "ospf_interface", "device": "r2", "interface": "Gi0/1", "area": "1", "ipv6": True},
    {"kind": "ospf_router", "device": "r2", "router_id": "2.2.2.2", "abr": "yes", "asbr": "no", "ipv6": True},
    {"kind": "ospf_router", "device": "r1", "asbr": "yes", "ipv6": True},
    {"kind": "route", "device": "r1", "prefix": "2001:db8:23::/64", "source": "ospf_inter"},
    {"kind": "route", "device": "r2", "prefix": "2001:db8:33::1/128", "source": "ospf_intra"},
    {"kind": "route", "device": "r3", "prefix": "::/0", "source": "ospf_external"},
    {"kind": "route", "device": "r3", "prefix": "2001:db8:11::1/128", "source": "ospf"},
]


class Ospfv3CheckTests(SimpleTestCase):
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

    def test_the_flag_is_stored_and_described(self):
        self.assertTrue(all(c["ipv6"] for c in self.cleaned if c["kind"].startswith("ospf")))
        texts = [lab_checks.describe(c, {"r1": "R1", "r2": "R2", "r3": "R3"}) for c in self.cleaned]
        self.assertEqual(texts[0], "R1 has a FULL OSPFv3 adjacency with R2 on Gi0/0")
        self.assertEqual(texts[2], "Gi0/0 on R2 is in OSPFv3 area 0, has OSPFv3 cost 5, "
                                   "is a point-to-point OSPFv3 link, is OSPFv3 network type point-to-point")
        self.assertEqual(texts[4], "R2 has OSPFv3 router ID 2.2.2.2, is an area border router, "
                                   "is not an ASBR")
        self.assertEqual(texts[8], "R3 has OSPF external route to ::/0")

    def test_details(self):
        details = [r["detail"] for r in self.done["results"]]
        self.assertEqual(details[0], "FULL on Gi0/0 (router ID 2.2.2.2)")
        self.assertEqual(details[4], "Router ID 2.2.2.2, ABR, not an ASBR")
        self.assertEqual(self.before["results"][0]["detail"], "OSPFv3 isn't running on this device.")
        self.assertTrue(details[8].startswith("OSPF external via FE80::"), details[8])
        self.assertTrue(details[6].startswith("OSPF inter-area via FE80::"), details[6])

    def test_an_ipv4_ospf_check_does_not_see_ospfv3(self):
        v4 = lab_checks.clean_checks([{**CHECKS[0], "ipv6": False}], STARTER)
        result = lab_checks.run_checks(v4, SOLUTION, STARTER)["results"][0]
        self.assertFalse(result["passed"])
        self.assertEqual(result["detail"], "OSPF isn't running on this device.")

    def test_a_wrong_route_type_fails(self):
        checks = lab_checks.clean_checks(
            [{"kind": "route", "device": "r1", "prefix": "2001:db8:23::/64", "source": "ospf_intra"}], STARTER)
        self.assertFalse(lab_checks.run_checks(checks, SOLUTION, STARTER)["results"][0]["passed"])


class Ospfv3SuggestionTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.result = check_suggest.suggest(STARTER, SOLUTION)
        cls.v3 = [s["check"] for s in cls.result["suggestions"] if s["category"] == "OSPFv3"]

    def test_suggests_adjacencies_roles_and_interface_settings(self):
        kinds = sorted((c["kind"], c["device"]) for c in self.v3)
        self.assertIn(("ospf_neighbor", "r1"), kinds)
        self.assertIn(("ospf_neighbor", "r2"), kinds)
        self.assertIn(("ospf_router", "r2"), kinds)
        self.assertIn(("ospf_interface", "r2"), kinds)
        self.assertTrue(all(c.get("ipv6") for c in self.v3))
        self.assertNotIn("OSPF", [s["category"] for s in self.result["suggestions"]])

    def test_suggests_ospfv3_routes(self):
        routes = {(c["device"], c["prefix"], c["source"]) for s in self.result["suggestions"]
                  for c in [s["check"]] if c["kind"] == "route"}
        self.assertIn(("r3", "::/0", "ospf_external"), routes)
        self.assertIn(("r1", "2001:DB8:23::/64", "ospf_inter"), routes)

    def test_suggestions_pass_on_the_solution(self):
        checks = lab_checks.clean_checks([s["check"] for s in self.result["suggestions"]], STARTER)
        on_solution = lab_checks.run_checks(checks, SOLUTION, STARTER)
        self.assertEqual(on_solution["score"], on_solution["total"],
                         [c for c in on_solution["results"] if not c["passed"]])

    def test_the_starter_with_ospfv3_suggests_no_adjacency_or_route(self):
        result = check_suggest.suggest(copy.deepcopy(SOLUTION), SOLUTION)
        kinds = [s["check"]["kind"] for s in result["suggestions"]]
        self.assertNotIn("ospf_neighbor", kinds)
        self.assertNotIn("route", kinds)
