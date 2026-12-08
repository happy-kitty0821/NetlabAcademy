"""
apps.courses.tests.test_checks_ospf
-----------------------------------
OSPF checks: adjacencies, interface settings, router roles, OSPF route
types in ``show ip route`` (O, O IA, O E2, equal-cost paths) and the
checks suggested from an OSPF solution lab.

The lab: R1 --(area 0)-- R2 --(area 1)-- R3, so R2 is the ABR.  R3
redistributes its loopback 172.16.3.0/24, so R3 is an ASBR and R1 learns
an O E2 route.
"""

from __future__ import annotations

import copy

from django.test import SimpleTestCase

from apps.courses import check_suggest
from apps.courses import checks as lab_checks

from .check_lab import _edge, _node

BASE = {
    "R1": "hostname R1\ninterface GigabitEthernet0/0\n ip address 10.0.12.1 255.255.255.0\n no shutdown\n"
          "interface Loopback0\n ip address 1.1.1.1 255.255.255.255\n",
    "R2": "hostname R2\ninterface GigabitEthernet0/0\n ip address 10.0.12.2 255.255.255.0\n no shutdown\n"
          "interface GigabitEthernet0/1\n ip address 10.0.23.2 255.255.255.0\n no shutdown\n",
    "R3": "hostname R3\ninterface GigabitEthernet0/1\n ip address 10.0.23.3 255.255.255.0\n no shutdown\n"
          "interface Loopback1\n ip address 172.16.3.1 255.255.255.0\n",
}
OSPF = {
    "R1": "router ospf 1\n router-id 1.1.1.1\n network 10.0.12.0 0.0.0.255 area 0\n"
          " network 1.1.1.1 0.0.0.0 area 0\n passive-interface Loopback0\n",
    "R2": "interface GigabitEthernet0/0\n ip ospf cost 5\n ip ospf network point-to-point\n"
          "router ospf 1\n router-id 2.2.2.2\n network 10.0.12.0 0.0.0.255 area 0\n"
          " network 10.0.23.0 0.0.0.255 area 1\n",
    "R3": "router ospf 1\n router-id 3.3.3.3\n network 10.0.23.0 0.0.0.255 area 1\n"
          " redistribute connected subnets\n",
}
# R1's Gi0/0 must match R2's network type for the adjacency.
OSPF["R1"] = "interface GigabitEthernet0/0\n ip ospf network point-to-point\n" + OSPF["R1"]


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
    {"kind": "ospf_neighbor", "device": "r1", "neighbor": "r2", "interface": "Gi0/0", "state": "full"},
    {"kind": "ospf_neighbor", "device": "r2", "neighbor": "r3"},
    {"kind": "ospf_interface", "device": "r2", "interface": "Gi0/1", "area": "1"},
    {"kind": "ospf_interface", "device": "r2", "interface": "GigabitEthernet0/0", "cost": 5,
     "network": "point-to-point", "role": "P2P"},
    {"kind": "ospf_interface", "device": "r1", "interface": "Lo0", "passive": "yes"},
    {"kind": "ospf_router", "device": "r2", "router_id": "2.2.2.2", "abr": "yes"},
    {"kind": "ospf_router", "device": "r3", "asbr": "yes", "abr": "no"},
    {"kind": "route", "device": "r1", "prefix": "10.0.23.0/24", "source": "ospf_inter"},
    {"kind": "route", "device": "r1", "prefix": "172.16.3.0/24", "source": "ospf_external",
     "next_hop": "10.0.12.2"},
    {"kind": "route", "device": "r3", "prefix": "1.1.1.1/32", "source": "ospf"},
    {"kind": "route", "device": "r2", "prefix": "1.1.1.1/32", "source": "ospf_intra"},
]


class OspfCheckTests(SimpleTestCase):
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

    def test_wrong_values_fail_with_a_reason(self):
        wrong = lab_checks.clean_checks([
            {"kind": "ospf_interface", "device": "r2", "interface": "Gi0/1", "area": "0"},
            {"kind": "ospf_router", "device": "r1", "abr": "yes"},
            {"kind": "route", "device": "r1", "prefix": "172.16.3.0/24", "source": "ospf_intra"},
            {"kind": "ospf_neighbor", "device": "r1", "neighbor": "r3"},
        ], STARTER)
        result = lab_checks.run_checks(wrong, SOLUTION, STARTER)
        for item in result["results"]:
            with self.subTest(check=item):
                self.assertFalse(item["passed"])
                self.assertTrue(item.get("detail"))

    def test_absent_neighbor(self):
        check = lab_checks.clean_checks(
            [{"kind": "ospf_neighbor", "device": "r1", "neighbor": "r3", "expect": "absent"}], STARTER)
        self.assertEqual(lab_checks.run_checks(check, SOLUTION, STARTER)["score"], 1)

    def test_descriptions(self):
        hostnames = {"r1": "R1", "r2": "R2", "r3": "R3"}
        texts = [lab_checks.describe(c, hostnames) for c in self.cleaned]
        for text in texts:
            self.assertTrue(text and "None" not in text, text)
        self.assertTrue(any("OSPF" in t and "R2" in t for t in texts))

    def test_validation(self):
        bad = [
            {"kind": "ospf_interface", "device": "r1", "interface": "Gi0/0"},           # nothing to check
            {"kind": "ospf_router", "device": "r1"},                                     # nothing to check
            {"kind": "ospf_neighbor", "device": "r1", "neighbor": "nope"},
            {"kind": "ospf_interface", "device": "r1", "interface": "Gi0/0", "role": "BOSS"},
            {"kind": "route", "device": "r1", "prefix": "10.0.0.0/8", "source": "rip"},
        ]
        for raw in bad:
            with self.subTest(raw=raw):
                with self.assertRaises(Exception):
                    lab_checks.clean_checks([raw], STARTER)


class OspfRouteParsingTests(SimpleTestCase):
    OUTPUT = (
        "Gateway of last resort is 10.0.12.2 to network 0.0.0.0\n\n"
        "O*E2  0.0.0.0/0 [110/1] via 10.0.12.2, 00:00:12, GigabitEthernet0/0\n"
        "      10.0.0.0/8 is variably subnetted, 4 subnets, 2 masks\n"
        "C        10.0.12.0/24 is directly connected, GigabitEthernet0/0\n"
        "O IA     10.0.23.0/24 [110/2] via 10.0.12.2, 00:00:12, GigabitEthernet0/0\n"
        "O        10.0.34.0/24 [110/3] via 10.0.12.2, 00:00:12, GigabitEthernet0/0\n"
        "                      [110/3] via 10.0.13.3, 00:00:12, GigabitEthernet0/1\n"
        "O E1     172.16.3.0/24 [110/22] via 10.0.12.2, 00:00:12, GigabitEthernet0/0\n"
    )

    def test_codes_and_equal_cost_paths(self):
        routes = lab_checks._routes(self.OUTPUT)
        got = {(r["prefix"], r["source"], r["next_hop"]) for r in routes}
        self.assertIn(("0.0.0.0/0", "ospf_external", "10.0.12.2"), got)
        self.assertIn(("10.0.12.0/24", "connected", ""), got)
        self.assertIn(("10.0.23.0/24", "ospf_inter", "10.0.12.2"), got)
        self.assertIn(("10.0.34.0/24", "ospf_intra", "10.0.12.2"), got)
        self.assertIn(("10.0.34.0/24", "ospf_intra", "10.0.13.3"), got)
        self.assertIn(("172.16.3.0/24", "ospf_external", "10.0.12.2"), got)


class OspfSuggestionTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.result = check_suggest.suggest(STARTER, SOLUTION)
        cls.kinds = [s["check"]["kind"] for s in cls.result["suggestions"]]

    def test_suggests_adjacencies_roles_and_routes(self):
        self.assertEqual(self.kinds.count("ospf_neighbor"), 2)        # R1-R2, R2-R3: once each
        self.assertIn("ospf_router", self.kinds)
        self.assertIn("ospf_interface", self.kinds)
        sources = {s["check"].get("source") for s in self.result["suggestions"] if s["check"]["kind"] == "route"}
        self.assertTrue({"ospf_inter", "ospf_external"} & sources, sources)

    def test_suggestions_pass_on_the_solution_and_not_on_the_starter(self):
        ospf = [s["check"] for s in self.result["suggestions"]
                if s["check"]["kind"].startswith("ospf") or str(s["check"].get("source", "")).startswith("ospf")]
        checks = lab_checks.clean_checks(ospf, STARTER)
        on_solution = lab_checks.run_checks(checks, SOLUTION, STARTER)
        self.assertEqual(on_solution["score"], on_solution["total"],
                         [c for c in on_solution["results"] if not c["passed"]])
        self.assertEqual(lab_checks.run_checks(checks, STARTER, STARTER)["score"], 0)

    def test_the_starter_with_ospf_suggests_no_adjacency(self):
        result = check_suggest.suggest(copy.deepcopy(SOLUTION), SOLUTION)
        self.assertNotIn("ospf_neighbor", [s["check"]["kind"] for s in result["suggestions"]])
