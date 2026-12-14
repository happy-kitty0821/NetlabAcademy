"""
apps.courses.tests.test_checks_fhrp
-----------------------------------
The first hop redundancy check (fhrp: a router's role in an HSRP, VRRP or
GLBP group), a ping through the virtual gateway, and the checks suggested
from a solution lab that adds HSRP.

The lab: PC1 (gateway 192.168.1.254) on SW1 Fa0/1, R1 (192.168.1.1) on
Fa0/23 and R2 (192.168.1.2) on Fa0/24.  The solution runs HSRP group 1
with R1 active (priority 110) and VRRP group 2 with R2 master.
"""

from __future__ import annotations

import copy

from django.test import SimpleTestCase

from apps.courses import check_suggest
from apps.courses import checks as lab_checks

from .check_lab import _edge, _node


def _router(name: str, ip: str, extra: str) -> str:
    return (f"hostname {name}\ninterface GigabitEthernet0/0\n ip address {ip} 255.255.255.0\n"
            f"{extra} no shutdown\nend\n")


R1_FHRP = (" standby 1 ip 192.168.1.254\n standby 1 priority 110\n standby 1 preempt\n"
           " vrrp 2 ip 192.168.1.253\n")
R2_FHRP = " standby 1 ip 192.168.1.254\n vrrp 2 ip 192.168.1.253\n vrrp 2 priority 120\n"


def _lab(redundant: bool) -> dict:
    pc1 = _node("pc1", "cisco-pc", "host", "PC1", ip="192.168.1.10/24", gateway="192.168.1.254")
    r1 = _node("r1", "cisco-2911", "router", "R1")
    r1["data"]["config"] = {"startup_config": _router("R1", "192.168.1.1", R1_FHRP if redundant else "")}
    r2 = _node("r2", "cisco-2911", "router", "R2")
    r2["data"]["config"] = {"startup_config": _router("R2", "192.168.1.2", R2_FHRP if redundant else "")}
    sw1 = _node("sw1", "cisco-2960", "switch", "SW1")
    return {
        "nodes": [r1, r2, sw1, pc1],
        "edges": [_edge("e1", "pc1", "eth0", "sw1", "Fa0/1"), _edge("e2", "r1", "Gi0/0", "sw1", "Fa0/23"),
                  _edge("e3", "r2", "Gi0/0", "sw1", "Fa0/24")],
    }


STARTER = _lab(False)
SOLUTION = _lab(True)

CHECKS = [
    {"kind": "fhrp", "device": "r1", "interface": "Gi0/0", "protocol": "hsrp", "fhrp_group": 1,
     "expect": "active", "virtual_ip": "192.168.1.254"},
    {"kind": "fhrp", "device": "r2", "interface": "gigabitethernet0/0", "protocol": "hsrp", "fhrp_group": 1,
     "expect": "standby"},
    {"kind": "fhrp", "device": "r2", "interface": "Gi0/0", "protocol": "vrrp", "fhrp_group": 2},
    {"kind": "ping", "device": "pc1", "target": "192.168.1.254"},
]


class FhrpCheckTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cleaned = lab_checks.clean_checks(CHECKS, STARTER)
        cls.done = lab_checks.run_checks(cls.cleaned, SOLUTION, STARTER)
        cls.before = lab_checks.run_checks(cls.cleaned, STARTER, STARTER)

    def test_results_on_the_solution_and_the_starting_lab(self):
        self.assertEqual([r["passed"] for r in self.done["results"]], [True, True, True, True],
                         self.done["results"])
        self.assertEqual([r["passed"] for r in self.before["results"]], [False, False, False, False],
                         self.before["results"])

    def test_stored_form_descriptions_and_details(self):
        self.assertEqual(self.cleaned[1]["interface"], "Gi0/0")
        self.assertEqual(self.cleaned[2]["expect"], "master")      # VRRP's default role
        self.assertEqual(self.cleaned[2]["fhrp_group"], 2)
        names = {"r1": "R1", "r2": "R2"}
        self.assertEqual(lab_checks.describe(self.cleaned[0], names),
                         "R1 is the active router for HSRP group 1 on Gi0/0 (192.168.1.254)")
        self.assertEqual(lab_checks.describe(self.cleaned[1], names),
                         "R2 is the standby router for HSRP group 1 on Gi0/0")
        self.assertEqual(lab_checks.describe(self.cleaned[2], names),
                         "R2 is the master for VRRP group 2 on Gi0/0")
        details = [r["detail"] for r in self.done["results"]]
        self.assertEqual(details[0], "HSRP group 1 is Active, priority 110, 192.168.1.254")
        self.assertEqual(details[2], "VRRP group 2 is Master, priority 120, 192.168.1.253")
        self.assertEqual(self.before["results"][0]["detail"], "No HSRP group 1 on Gi0/0")

    def test_a_wrong_virtual_ip_fails(self):
        checks = lab_checks.clean_checks([dict(CHECKS[0], virtual_ip="192.168.1.250")], STARTER)
        self.assertFalse(lab_checks.run_checks(checks, SOLUTION, STARTER)["results"][0]["passed"])

    def test_validation(self):
        def bad(message, **fields):
            check = {"kind": "fhrp", "device": "r1", "interface": "Gi0/0", "protocol": "hsrp", **fields}
            with self.assertRaisesMessage(Exception, message):
                lab_checks.clean_checks([check], STARTER)

        bad("The protocol must be hsrp, vrrp or glbp.", protocol="carp")
        bad("The HSRP group must be a number from 0 to 4095.", fhrp_group=5000)
        bad("The VRRP group must be a number from 1 to 255.", protocol="vrrp", fhrp_group=0)
        bad("A VRRP router can be: master, backup.", protocol="vrrp", expect="active")
        bad("A HSRP router can be: active, standby, listen.", expect="avf")
        bad("GLBP is IPv4 only.", protocol="glbp", ipv6=True)
        bad("The virtual address", virtual_ip="not-an-address")
        with self.assertRaisesMessage(Exception, "This kind of check needs a router or switch."):
            lab_checks.clean_checks([{"kind": "fhrp", "device": "pc1", "interface": "eth0"}], STARTER)
        with self.assertRaisesMessage(Exception, "GLBP runs on routers."):
            lab_checks.clean_checks([{"kind": "fhrp", "device": "sw1", "interface": "Vlan1",
                                      "protocol": "glbp"}], STARTER)

    def test_a_missing_port(self):
        checks = lab_checks.clean_checks([dict(CHECKS[0], interface="Gi0/9")], STARTER)
        result = lab_checks.run_checks(checks, SOLUTION, STARTER)["results"][0]
        self.assertFalse(result["passed"])
        self.assertEqual(result["detail"], "R1 has no port Gi0/9.")


class FhrpSuggestionTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.result = check_suggest.suggest(STARTER, SOLUTION)

    def test_suggests_each_routers_role(self):
        fhrp = [s["check"] for s in self.result["suggestions"] if s["check"]["kind"] == "fhrp"]
        self.assertEqual(sorted((c["device"], c["protocol"], c["fhrp_group"], c["expect"], c["virtual_ip"])
                                for c in fhrp), [
            ("r1", "hsrp", 1, "active", "192.168.1.254"),
            ("r1", "vrrp", 2, "backup", "192.168.1.253"),
            ("r2", "hsrp", 1, "standby", "192.168.1.254"),
            ("r2", "vrrp", 2, "master", "192.168.1.253"),
        ])
        self.assertEqual({s["category"] for s in self.result["suggestions"]
                          if s["check"]["kind"] == "fhrp"}, {"Redundancy"})

    def test_the_solution_itself_suggests_no_fhrp_check(self):
        result = check_suggest.suggest(copy.deepcopy(SOLUTION), SOLUTION)
        self.assertNotIn("fhrp", [s["check"]["kind"] for s in result["suggestions"]])
