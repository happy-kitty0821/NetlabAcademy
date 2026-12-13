"""
apps.courses.tests.test_checks_raguard
--------------------------------------
The RA guard check (ra_guard: a switch port blocks or lets through router
advertisements), a ping that only works once RA guard stops the rogue
router, and the checks suggested from a solution lab that adds RA guard.

The lab: PC1 (SLAAC) on SW1 Fa0/1, R1 (2001:DB8:1::1/64) on Fa0/24 and a
rogue router R2 (2001:DB8:666::1/64) on Fa0/2.  The solution attaches a
host policy to Fa0/2 and a router policy to Fa0/24.
"""

from __future__ import annotations

import copy

from django.test import SimpleTestCase

from apps.courses import check_suggest
from apps.courses import checks as lab_checks

from .check_lab import _edge, _node

R1 = ("hostname R1\nipv6 unicast-routing\n"
      "interface GigabitEthernet0/0\n ipv6 address 2001:DB8:1::1/64\n no shutdown\nend\n")
R2 = ("hostname R2\nipv6 unicast-routing\n"
      "interface GigabitEthernet0/0\n ipv6 address 2001:DB8:666::1/64\n no shutdown\nend\n")
GUARD = ("ipv6 nd raguard policy HOSTS\n device-role host\n"
         "ipv6 nd raguard policy UPLINK\n device-role router\n"
         "interface FastEthernet0/2\n ipv6 nd raguard attach-policy HOSTS\n"
         "interface FastEthernet0/24\n ipv6 nd raguard attach-policy UPLINK\n")


def _lab(guarded: bool) -> dict:
    pc1 = _node("pc1", "cisco-pc", "host", "PC1", ip="192.168.1.10/24", gateway="192.168.1.1")
    pc1["data"]["config"] = {"ipv6": {"auto": True}}
    r1 = _node("r1", "cisco-2911", "router", "R1")
    r1["data"]["config"] = {"startup_config": R1}
    r2 = _node("r2", "cisco-2911", "router", "R2")
    r2["data"]["config"] = {"startup_config": R2}
    sw1 = _node("sw1", "cisco-2960", "switch", "SW1")
    sw1["data"]["config"] = {"startup_config": "hostname SW1\n" + (GUARD if guarded else "") + "end\n"}
    return {
        "nodes": [r1, r2, sw1, pc1],
        "edges": [_edge("e1", "pc1", "eth0", "sw1", "Fa0/1"), _edge("e2", "r2", "Gi0/0", "sw1", "Fa0/2"),
                  _edge("e3", "sw1", "Fa0/24", "r1", "Gi0/0")],
    }


STARTER = _lab(False)
SOLUTION = _lab(True)

CHECKS = [
    {"kind": "ra_guard", "device": "sw1", "interface": "Fa0/2"},
    {"kind": "ra_guard", "device": "sw1", "interface": "fastethernet0/24", "expect": "allows"},
    {"kind": "ipv6_address", "device": "pc1", "address": "2001:db8:666::/64", "eui64": True, "expect": "absent"},
]


class RaGuardCheckTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cleaned = lab_checks.clean_checks(CHECKS, STARTER)
        cls.done = lab_checks.run_checks(cls.cleaned, SOLUTION, STARTER)
        cls.before = lab_checks.run_checks(cls.cleaned, STARTER, STARTER)

    def test_results_on_the_solution_and_the_starting_lab(self):
        self.assertEqual([r["passed"] for r in self.done["results"]], [True, True, True],
                         self.done["results"])
        # The starting lab has no RA guard: Fa0/24 allows RAs there too, and PC1 took the rogue prefix.
        self.assertEqual([r["passed"] for r in self.before["results"]], [False, True, False],
                         self.before["results"])

    def test_stored_form_descriptions_and_details(self):
        self.assertEqual(self.cleaned[0]["expect"], "blocks")
        self.assertEqual(self.cleaned[1]["interface"], "Fa0/24")
        names = {"sw1": "SW1"}
        self.assertEqual(lab_checks.describe(self.cleaned[0], names),
                         "Fa0/2 on SW1 blocks router advertisements (RA guard)")
        self.assertEqual(lab_checks.describe(self.cleaned[1], names),
                         "Fa0/24 on SW1 lets router advertisements through")
        details = [r["detail"] for r in self.done["results"]]
        self.assertEqual(details[0], "Policy HOSTS, device-role host")
        self.assertEqual(details[1], "Policy UPLINK, device-role router")
        self.assertEqual(self.before["results"][0]["detail"], "No RA guard policy on this port")

    def test_validation(self):
        with self.assertRaisesMessage(Exception, "This kind of check needs a switch."):
            lab_checks.clean_checks([{"kind": "ra_guard", "device": "r1", "interface": "Gi0/0"}], STARTER)
        with self.assertRaisesMessage(Exception, "The port"):
            lab_checks.clean_checks([{"kind": "ra_guard", "device": "sw1"}], STARTER)
        with self.assertRaises(Exception):
            lab_checks.clean_checks([{"kind": "ra_guard", "device": "sw1", "interface": "Fa0/2",
                                      "expect": "maybe"}], STARTER)

    def test_a_missing_port(self):
        checks = lab_checks.clean_checks([{"kind": "ra_guard", "device": "sw1", "interface": "Fa0/99"}], STARTER)
        result = lab_checks.run_checks(checks, SOLUTION, STARTER)["results"][0]
        self.assertFalse(result["passed"])
        self.assertEqual(result["detail"], "SW1 has no port Fa0/99.")


class RaGuardSuggestionTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.result = check_suggest.suggest(STARTER, SOLUTION)

    def test_suggests_the_guarded_port_only(self):
        guard = [s["check"] for s in self.result["suggestions"] if s["check"]["kind"] == "ra_guard"]
        self.assertEqual([(c["device"], c["interface"], c["expect"]) for c in guard], [("sw1", "Fa0/2", "blocks")])
        self.assertEqual({s["category"] for s in self.result["suggestions"]
                          if s["check"]["kind"] == "ra_guard"}, {"Security"})

    def test_the_solution_itself_suggests_no_ra_guard_check(self):
        result = check_suggest.suggest(copy.deepcopy(SOLUTION), SOLUTION)
        self.assertNotIn("ra_guard", [s["check"]["kind"] for s in result["suggestions"]])
