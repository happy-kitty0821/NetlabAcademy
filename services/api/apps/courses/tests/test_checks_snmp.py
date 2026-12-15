"""
apps.courses.tests.test_checks_snmp
-----------------------------------
The "snmp" check: from the Server appliance, an SNMP Get to a router is
answered or refused (by community, or by SNMPv3 user and level), optionally
with a sysName / sysLocation / sysContact value; or the Server's trap
receiver got a trap from it.  Community and v3 passwords are lab values
that never show in results.
"""

from __future__ import annotations

import json

from django.test import SimpleTestCase

from apps.courses import check_suggest
from apps.courses import checks as lab_checks

from .check_lab import _edge, _node

COMMUNITY = "LabRead9"
AUTH_PW = "AuthPass77"
PRIV_PW = "PrivPass77"

AGENT = (
    f"snmp-server community {COMMUNITY} RO\n"
    "snmp-server location Rack 4\n"
    "snmp-server group NMS v3 priv\n"
    f"snmp-server user nms NMS v3 auth sha {AUTH_PW} priv aes 128 {PRIV_PW}\n"
    "snmp-server host 192.168.1.100 version 2c " + COMMUNITY + "\n"
    "snmp-server enable traps snmp coldstart\n"
)


def _lab(solved: bool) -> dict:
    srv = _node("srv", "cisco-server", "host", "SRV", ip="192.168.1.100/24", gateway="192.168.1.1")
    srv["data"]["config"] = {"services": {"snmp": {"enabled": True}}}
    r1 = _node("r1", "cisco-2911", "router", "R1")
    r1["data"]["config"] = {"startup_config": "hostname R1\ninterface GigabitEthernet0/0\n"
                                              " ip address 192.168.1.1 255.255.255.0\n no shutdown\n"
                                              + (AGENT if solved else "") + "end\n"}
    sw1 = _node("sw1", "cisco-2960", "switch", "SW1")
    return {"nodes": [r1, sw1, srv],
            "edges": [_edge("e1", "srv", "eth0", "sw1", "Fa0/1"), _edge("e2", "r1", "Gi0/0", "sw1", "Fa0/24")]}


STARTER = _lab(False)
SOLUTION = _lab(True)
V3 = {"version": "3", "username": "nms", "level": "priv", "auth": "sha", "auth_password": AUTH_PW,
      "priv": "aes128", "priv_password": PRIV_PW}

CHECKS = [
    {"kind": "snmp", "device": "srv", "target": "192.168.1.1", "community": COMMUNITY},
    {"kind": "snmp", "device": "srv", "target": "192.168.1.1", "community": COMMUNITY,
     "object": "sysLocation", "value": "rack 4"},
    {"kind": "snmp", "device": "srv", "target": "192.168.1.1", **V3, "object": "sysName", "value": "R1"},
    {"kind": "snmp", "device": "srv", "target": "192.168.1.1", "version": "3", "username": "nms",
     "level": "noauth", "expect": "refused"},
    {"kind": "snmp", "device": "srv", "target": "192.168.1.1", "community": "public", "expect": "refused"},
    {"kind": "snmp", "device": "srv", "target": "192.168.1.1", "expect": "trap", "trap": "coldStart"},
]


class SnmpCheckTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cleaned = lab_checks.clean_checks(CHECKS, STARTER)
        cls.done = lab_checks.run_checks(cls.cleaned, SOLUTION, STARTER)
        cls.before = lab_checks.run_checks(cls.cleaned, STARTER, STARTER)

    def test_results(self):
        self.assertEqual([r["passed"] for r in self.done["results"]], [True] * 6, self.done["results"])
        self.assertEqual([r["passed"] for r in self.before["results"]],
                         [False, False, False, True, True, False], self.before["results"])
        self.assertEqual(self.done["results"][1]["detail"], "Answered: sysLocation.0 = Rack 4")
        self.assertIn("authorizationError", self.done["results"][3]["detail"])
        self.assertEqual(self.done["results"][5]["detail"], "Received coldStart from 192.168.1.1 (SNMPv2c)")

    def test_no_secret_in_results(self):
        for result in (self.done, self.before):
            text = json.dumps(result)
            for secret in (COMMUNITY, AUTH_PW, PRIV_PW):
                self.assertNotIn(secret, text)

    def test_description_and_validation(self):
        names = {"srv": "SRV"}
        d = [lab_checks.describe(c, names) for c in self.cleaned]
        self.assertEqual(d[0], "SRV gets an SNMP answer from 192.168.1.1 with SNMPv2c")
        self.assertEqual(d[2], "SRV gets an SNMP answer from 192.168.1.1 with SNMPv3 as nms (authPriv): sysName “R1”")
        self.assertEqual(d[3], "SRV gets no SNMP answer from 192.168.1.1 with SNMPv3 as nms (noAuthNoPriv)")
        self.assertEqual(d[5], "SRV receives a coldStart trap from 192.168.1.1")
        for text in d:
            self.assertNotIn(COMMUNITY, text)
        self.assertNotIn("auth_password", self.cleaned[3])          # noauth keeps no password
        for bad in ({**CHECKS[0], "device": "r1"}, {**CHECKS[0], "community": ""},
                    {**CHECKS[0], "version": "4"}, {**CHECKS[0], "object": "ifDescr"},
                    {**CHECKS[2], "priv_password": ""}, {**CHECKS[5], "trap": "warmBoot"},
                    {**CHECKS[0], "target": "nowhere"}):
            with self.assertRaises(Exception):
                lab_checks.clean_checks([bad], STARTER)

    def test_community_is_not_suggested_as_text(self):
        result = check_suggest.suggest(STARTER, SOLUTION)
        self.assertNotIn(COMMUNITY, json.dumps(result))
        self.assertNotIn(AUTH_PW, json.dumps(result))
