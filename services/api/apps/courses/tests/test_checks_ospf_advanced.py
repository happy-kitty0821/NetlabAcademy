"""
apps.courses.tests.test_checks_ospf_advanced
--------------------------------------------
OSPF checks for the advanced features: O N1/N2 routes inside an NSSA
(source ``ospf_nssa``) and a neighbour stuck in EXSTART/EXCHANGE by an
MTU mismatch (state ``exstart``).

The lab: R1 --(area 0)-- R2 --(area 1, NSSA)-- R3.  R3 redistributes its
loopback 172.16.3.0/24 as type 7; R2 translates it to type 5 for R1.
"""

from __future__ import annotations

from django.test import SimpleTestCase

from apps.courses import checks as lab_checks

from .check_lab import _edge, _node
from .test_checks_ospf import BASE, OSPF

NSSA = dict(OSPF)
NSSA["R2"] = OSPF["R2"] + " area 1 nssa\n"
NSSA["R3"] = OSPF["R3"] + " area 1 nssa\n"


def _lab(extra: dict) -> dict:
    canvas = {
        "nodes": [_node(n.lower(), "cisco-2911", "router", n) for n in ("R1", "R2", "R3")],
        "edges": [_edge("e1", "r1", "Gi0/0", "r2", "Gi0/0"), _edge("e2", "r2", "Gi0/1", "r3", "Gi0/1")],
    }
    for node in canvas["nodes"]:
        name = node["data"]["hostname"]
        node["data"]["config"] = {"startup_config": BASE[name] + extra.get(name, "") + "end\n"}
    return canvas


STARTER = _lab(OSPF)
SOLUTION = _lab(NSSA)


class NssaRouteCheckTests(SimpleTestCase):
    CHECKS = [
        {"kind": "route", "device": "r2", "prefix": "172.16.3.0/24", "source": "ospf_nssa",
         "next_hop": "10.0.23.3"},
        {"kind": "route", "device": "r1", "prefix": "172.16.3.0/24", "source": "ospf_external"},
    ]

    def test_nssa_routes_pass_only_once_the_area_is_an_nssa(self):
        cleaned = lab_checks.clean_checks(self.CHECKS, STARTER)
        done = lab_checks.run_checks(cleaned, SOLUTION, STARTER)
        for item in done["results"]:
            with self.subTest(check=item):
                self.assertTrue(item["passed"], item.get("detail"))
        before = lab_checks.run_checks(cleaned, STARTER, STARTER)
        self.assertFalse(before["results"][0]["passed"])
        self.assertIn("external", before["results"][0]["detail"].lower())

    def test_ospf_source_includes_nssa(self):
        cleaned = lab_checks.clean_checks(
            [{"kind": "route", "device": "r2", "prefix": "172.16.3.0/24", "source": "ospf"}], STARTER)
        self.assertEqual(lab_checks.run_checks(cleaned, SOLUTION, STARTER)["score"], 1)

    def test_route_parsing_reads_n1_and_n2(self):
        routes = lab_checks._routes(
            "O N2     172.16.3.0/24 [110/20] via 10.0.23.3, 00:00:12, GigabitEthernet0/1\n"
            "O*N2  0.0.0.0/0 [110/1] via 10.0.23.2, 00:00:12, GigabitEthernet0/0\n"
            "O N1     172.16.4.0/24 [110/21] via 10.0.23.3, 00:00:12, GigabitEthernet0/1\n")
        self.assertEqual({(r["prefix"], r["source"]) for r in routes},
                         {("172.16.3.0/24", "ospf_nssa"), ("0.0.0.0/0", "ospf_nssa"),
                          ("172.16.4.0/24", "ospf_nssa")})

    def test_description(self):
        cleaned = lab_checks.clean_checks(self.CHECKS[:1], STARTER)
        text = lab_checks.describe(cleaned[0], {"r1": "R1", "r2": "R2", "r3": "R3"})
        self.assertIn("NSSA", text)


class StuckNeighborCheckTests(SimpleTestCase):
    MTU = {**OSPF, "R1": OSPF["R1"] + "interface GigabitEthernet0/0\n ip mtu 1400\n"}

    def test_exstart_state(self):
        check = [{"kind": "ospf_neighbor", "device": "r1", "neighbor": "r2", "state": "exstart"}]
        cleaned = lab_checks.clean_checks(check, STARTER)
        stuck = lab_checks.run_checks(cleaned, _lab(self.MTU), STARTER)["results"][0]
        self.assertTrue(stuck["passed"], stuck.get("detail"))
        self.assertIn("EXSTART", stuck["detail"])
        healthy = lab_checks.run_checks(cleaned, STARTER, STARTER)["results"][0]
        self.assertFalse(healthy["passed"])
        self.assertIn("FULL", healthy["detail"])
        self.assertIn("stuck (EXSTART/EXCHANGE)",
                      lab_checks.describe(cleaned[0], {"r1": "R1", "r2": "R2"}))

    def test_full_fails_with_the_stuck_state(self):
        check = [{"kind": "ospf_neighbor", "device": "r1", "neighbor": "r2", "state": "full"}]
        cleaned = lab_checks.clean_checks(check, STARTER)
        result = lab_checks.run_checks(cleaned, _lab(self.MTU), STARTER)["results"][0]
        self.assertFalse(result["passed"])
        self.assertIn("Stuck in EXSTART", result["detail"])

    def test_validation(self):
        with self.assertRaises(Exception):
            lab_checks.clean_checks([{"kind": "ospf_neighbor", "device": "r1", "neighbor": "r2",
                                      "state": "loading"}], STARTER)
        with self.assertRaises(Exception):
            lab_checks.clean_checks([{"kind": "route", "device": "r1", "prefix": "10.0.0.0/8",
                                      "source": "ospf_n2"}], STARTER)
