"""
apps.courses.tests.test_checks_file
-----------------------------------
The "file" check: the Server appliance holds a file (a configuration
backup copied by TFTP or FTP, l3/file_server.py), optionally containing
some lines.  The solution's server already holds R1's backup.
"""

from __future__ import annotations

from django.test import SimpleTestCase

from apps.courses import check_suggest
from apps.courses import checks as lab_checks

from .check_lab import _edge, _node

BACKUP = "hostname R1\ninterface GigabitEthernet0/0\n ip address 192.168.1.1 255.255.255.0\n"


def _lab(solved: bool) -> dict:
    srv = _node("srv", "cisco-server", "host", "SRV", ip="192.168.1.100/24", gateway="192.168.1.1")
    files = {"tftp": True, "files": [{"name": "r1-confg", "text": BACKUP}] if solved else []}
    srv["data"]["config"] = {"services": {"files": files}}
    r1 = _node("r1", "cisco-2911", "router", "R1")
    r1["data"]["config"] = {"startup_config": "hostname R1\ninterface GigabitEthernet0/0\n"
                                              " ip address 192.168.1.1 255.255.255.0\n no shutdown\nend\n"}
    sw1 = _node("sw1", "cisco-2960", "switch", "SW1")
    return {"nodes": [r1, sw1, srv],
            "edges": [_edge("e1", "srv", "eth0", "sw1", "Fa0/1"), _edge("e2", "r1", "Gi0/0", "sw1", "Fa0/24")]}


STARTER = _lab(False)
SOLUTION = _lab(True)

CHECKS = [
    {"kind": "file", "device": "srv", "name": "r1-confg"},
    {"kind": "file", "device": "srv", "name": "r1-confg", "line": "hostname R1\nip address 192.168.1.1 255.255.255.0"},
    {"kind": "file", "device": "srv", "name": "r1-confg", "line": "hostname R9"},
    {"kind": "file", "device": "srv", "name": "r1-confg", "expect": "absent"},
]


class FileCheckTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cleaned = lab_checks.clean_checks(CHECKS, STARTER)
        cls.done = lab_checks.run_checks(cls.cleaned, SOLUTION, STARTER)
        cls.before = lab_checks.run_checks(cls.cleaned, STARTER, STARTER)

    def test_results(self):
        self.assertEqual([r["passed"] for r in self.done["results"]], [True, True, False, False],
                         self.done["results"])
        self.assertEqual([r["passed"] for r in self.before["results"]], [False, False, False, True],
                         self.before["results"])
        self.assertEqual(self.before["results"][0]["detail"], "No file r1-confg")
        self.assertEqual(self.done["results"][0]["detail"], f"r1-confg: {len(BACKUP)} bytes")

    def test_description_and_validation(self):
        names = {"srv": "SRV"}
        self.assertEqual(lab_checks.describe(self.cleaned[0], names), "SRV has the file “r1-confg”")
        self.assertEqual(lab_checks.describe(self.cleaned[2], names),
                         "SRV has the file “r1-confg” containing “hostname R9”")
        self.assertEqual(lab_checks.describe(self.cleaned[3], names), "SRV has no file “r1-confg”")
        self.assertNotIn("line", lab_checks.clean_checks([{**CHECKS[2], "expect": "absent"}], STARTER)[0])
        for bad in ({**CHECKS[0], "name": "../x"}, {**CHECKS[0], "name": ""}, {**CHECKS[0], "device": "r1"}):
            with self.assertRaises(Exception):
                lab_checks.clean_checks([bad], STARTER)

    def test_suggested_from_the_solution(self):
        result = check_suggest.suggest(STARTER, SOLUTION)
        files = [s["check"] for s in result["suggestions"] if s["check"]["kind"] == "file"]
        self.assertEqual(len(files), 1)
        self.assertEqual((files[0]["device"], files[0]["name"]), ("srv", "r1-confg"))
