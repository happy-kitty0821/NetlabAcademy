"""
apps.courses.tests.test_checks_ospfv3_advanced
----------------------------------------------
OSPFv3 checks for the advanced features: ON1/ON2 routes inside an NSSA
(source ``ospf_nssa``), the checks suggested for them, and an OSPFv3
neighbour stuck in EXSTART/EXCHANGE by an ``ipv6 mtu`` mismatch.

The lab is test_checks_ospfv3's: R1 --(area 0)-- R2 --(area 1)-- R3.  In
the solution area 1 is an NSSA and R3 redistributes its connected
Loopback1 2001:DB8:300::/64 as type 7; R2 translates it to type 5 for R1.
"""

from __future__ import annotations

from django.test import SimpleTestCase

from apps.courses import check_suggest
from apps.courses import checks as lab_checks

from .check_lab import _edge, _node
from .test_checks_ospfv3 import BASE, OSPF

EXT = "interface Loopback1\n ipv6 address 2001:DB8:300::1/64\n"
NSSA = dict(OSPF)
NSSA["R2"] = OSPF["R2"] + " area 1 nssa\n"
NSSA["R3"] = EXT + OSPF["R3"] + " area 1 nssa\n redistribute connected\n"
PLAIN = dict(OSPF)
PLAIN["R3"] = EXT + OSPF["R3"]


def _lab(extra: dict) -> dict:
    canvas = {
        "nodes": [_node(n.lower(), "cisco-2911", "router", n) for n in ("R1", "R2", "R3")],
        "edges": [_edge("e1", "r1", "Gi0/0", "r2", "Gi0/0"), _edge("e2", "r2", "Gi0/1", "r3", "Gi0/1")],
    }
    for node in canvas["nodes"]:
        name = node["data"]["hostname"]
        node["data"]["config"] = {"startup_config": BASE[name] + extra.get(name, "") + "end\n"}
    return canvas


STARTER = _lab(PLAIN)
SOLUTION = _lab(NSSA)


class Ospfv3NssaRouteCheckTests(SimpleTestCase):
    CHECKS = [
        {"kind": "route", "device": "r2", "prefix": "2001:db8:300::/64", "source": "ospf_nssa"},
        {"kind": "route", "device": "r1", "prefix": "2001:db8:300::/64", "source": "ospf_external"},
    ]

    def test_nssa_routes_pass_only_once_the_area_is_an_nssa(self):
        cleaned = lab_checks.clean_checks(self.CHECKS, STARTER)
        done = lab_checks.run_checks(cleaned, SOLUTION, STARTER)
        for item in done["results"]:
            with self.subTest(check=item):
                self.assertTrue(item["passed"], item.get("detail"))
        self.assertTrue(done["results"][0]["detail"].startswith("OSPF NSSA external via FE80::"),
                        done["results"][0]["detail"])
        before = lab_checks.run_checks(cleaned, STARTER, STARTER)
        self.assertFalse(before["results"][0]["passed"])
        self.assertEqual(before["results"][0]["detail"], "No route to it")

    def test_ospf_source_includes_nssa(self):
        cleaned = lab_checks.clean_checks(
            [{"kind": "route", "device": "r2", "prefix": "2001:db8:300::/64", "source": "ospf"}], STARTER)
        self.assertEqual(lab_checks.run_checks(cleaned, SOLUTION, STARTER)["score"], 1)

    def test_suggested_checks_include_the_nssa_route(self):
        result = check_suggest.suggest(STARTER, SOLUTION)
        routes = {(c["device"], c["prefix"], c["source"]) for s in result["suggestions"]
                  for c in [s["check"]] if c["kind"] == "route"}
        self.assertIn(("r2", "2001:DB8:300::/64", "ospf_nssa"), routes)
        self.assertIn(("r1", "2001:DB8:300::/64", "ospf_external"), routes)
        checks = lab_checks.clean_checks([s["check"] for s in result["suggestions"]], STARTER)
        on_solution = lab_checks.run_checks(checks, SOLUTION, STARTER)
        self.assertEqual(on_solution["score"], on_solution["total"],
                         [c for c in on_solution["results"] if not c["passed"]])


class Ospfv3StuckNeighborCheckTests(SimpleTestCase):
    MTU = {**OSPF, "R1": OSPF["R1"] + "interface GigabitEthernet0/0\n ipv6 mtu 1400\n"}

    def test_exstart_state(self):
        check = [{"kind": "ospf_neighbor", "device": "r1", "neighbor": "r2", "state": "exstart",
                  "ipv6": True}]
        cleaned = lab_checks.clean_checks(check, STARTER)
        stuck = lab_checks.run_checks(cleaned, _lab(self.MTU), STARTER)["results"][0]
        self.assertTrue(stuck["passed"], stuck.get("detail"))
        self.assertIn("EXSTART", stuck["detail"])
        healthy = lab_checks.run_checks(cleaned, _lab(OSPF), STARTER)["results"][0]
        self.assertFalse(healthy["passed"])
        self.assertIn("FULL", healthy["detail"])

    def test_mtu_ignore_reaches_full(self):
        fixed = {**self.MTU, "R1": self.MTU["R1"] + " ipv6 ospf mtu-ignore\n"}
        check = [{"kind": "ospf_neighbor", "device": "r1", "neighbor": "r2", "state": "full", "ipv6": True}]
        cleaned = lab_checks.clean_checks(check, STARTER)
        self.assertFalse(lab_checks.run_checks(cleaned, _lab(self.MTU), STARTER)["results"][0]["passed"])
        result = lab_checks.run_checks(cleaned, _lab(fixed), STARTER)["results"][0]
        self.assertTrue(result["passed"], result.get("detail"))
