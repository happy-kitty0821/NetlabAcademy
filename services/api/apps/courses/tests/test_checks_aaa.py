"""
apps.courses.tests.test_checks_aaa
----------------------------------
The remote_access check's "via" field: a login authenticated by TACACS+,
RADIUS or the local user database (aaa new-model, l3/aaa.py).

The lab: PC1 (192.168.1.10) and the Server SRV (192.168.1.100) on SW1 with
R1 (192.168.1.1).  The solution makes R1 use the server's TACACS+ for vty
logins, with exec authorization, falling back to its local database.
"""

from __future__ import annotations

from django.test import SimpleTestCase

from apps.courses import checks as lab_checks

from .check_lab import _edge, _node

KEY = "Tac4Key"
R1_SOLUTION = ("hostname R1\nusername local1 privilege 15 secret L0calPass\naaa new-model\n"
               "aaa authentication login default group tacacs+ local\n"
               "aaa authorization exec default group tacacs+ local\n"
               "interface GigabitEthernet0/0\n ip address 192.168.1.1 255.255.255.0\n no shutdown\n"
               f"tacacs server TAC1\n address ipv4 192.168.1.100\n key {KEY}\n"
               "line vty 0 4\n transport input telnet\nend\n")
R1_STARTER = ("hostname R1\nusername local1 privilege 15 secret L0calPass\n"
              "interface GigabitEthernet0/0\n ip address 192.168.1.1 255.255.255.0\n no shutdown\n"
              "line vty 0 4\n login local\n transport input telnet\nend\n")
SERVICES = {"aaa": {"tacacs": True, "radius": False,
                    "clients": [{"address": "192.168.1.1", "key": KEY}],
                    "users": [{"username": "netadmin", "password": "Adm1nPass", "privilege": 15}]}}


def _lab(solved: bool) -> dict:
    pc1 = _node("pc1", "cisco-pc", "host", "PC1", ip="192.168.1.10/24", gateway="192.168.1.1")
    srv = _node("srv", "cisco-server", "host", "SRV", ip="192.168.1.100/24", gateway="192.168.1.1")
    srv["data"]["config"] = {"services": SERVICES}
    r1 = _node("r1", "cisco-2911", "router", "R1")
    r1["data"]["config"] = {"startup_config": R1_SOLUTION if solved else R1_STARTER}
    sw1 = _node("sw1", "cisco-2960", "switch", "SW1")
    return {
        "nodes": [r1, sw1, pc1, srv],
        "edges": [_edge("e1", "pc1", "eth0", "sw1", "Fa0/1"), _edge("e2", "srv", "eth0", "sw1", "Fa0/2"),
                  _edge("e3", "r1", "Gi0/0", "sw1", "Fa0/24")],
    }


STARTER = _lab(False)
SOLUTION = _lab(True)

CHECKS = [
    {"kind": "remote_access", "device": "pc1", "protocol": "telnet", "target": "192.168.1.1",
     "username": "netadmin", "password": "Adm1nPass", "privileged": "yes", "via": "tacacs"},
    {"kind": "remote_access", "device": "pc1", "protocol": "telnet", "target": "192.168.1.1",
     "username": "local1", "password": "L0calPass", "via": "local"},
]


class AAACheckTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cleaned = lab_checks.clean_checks(CHECKS, STARTER)
        cls.done = lab_checks.run_checks(cls.cleaned, SOLUTION, STARTER)
        cls.before = lab_checks.run_checks(cls.cleaned, STARTER, STARTER)

    def test_results(self):
        # Solution: netadmin by TACACS+; local1 is unknown to the server (FAIL, no fallback).
        self.assertEqual([r["passed"] for r in self.done["results"]], [True, False], self.done["results"])
        # Starting lab: netadmin unknown locally; local1 logs in by the local database.
        self.assertEqual([r["passed"] for r in self.before["results"]], [False, True], self.before["results"])

    def test_details_name_the_method_and_never_the_password(self):
        detail = self.done["results"][0]["detail"]
        self.assertEqual(detail, "Logged in with Telnet (R1#), authenticated by TACACS+ 192.168.1.100")
        self.assertEqual(self.before["results"][1]["detail"],
                         "Logged in with Telnet (R1#), authenticated by the local user database")
        text = repr(self.done) + repr(self.before)
        self.assertNotIn("Adm1nPass", text)
        self.assertNotIn("L0calPass", text)

    def test_description_and_validation(self):
        self.assertEqual(lab_checks.describe(self.cleaned[0], {"pc1": "PC1"}),
                         "PC1 can log in to 192.168.1.1 with Telnet as netadmin at privileged EXEC (#), "
                         "authenticated by TACACS+")
        with self.assertRaises(Exception):
            lab_checks.clean_checks([{**CHECKS[0], "via": "kerberos"}], STARTER)
        refused = lab_checks.clean_checks([{**CHECKS[0], "expect": "refused"}], STARTER)
        self.assertNotIn("via", refused[0])
