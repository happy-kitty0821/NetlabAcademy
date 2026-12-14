"""
apps.courses.tests.test_checks_mgmt
-----------------------------------
The management checks: remote_access (log in from a device with SSH or
Telnet) and ntp (a clock synchronised by NTP), on saved and running labs,
and the NTP check suggested from a solution lab.

The lab: PC1 (192.168.1.10) and R2 (192.168.1.2) on SW1 with R1
(192.168.1.1).  The solution makes R1 an SSH server (keys, a local user,
vty lines for SSH only) and the NTP master, with R2 its NTP client.
"""

from __future__ import annotations

from django.test import SimpleTestCase

from apps.courses import check_suggest
from apps.courses import checks as lab_checks
from apps.labs.services import simulation_adapter as adapter

from .check_lab import _edge, _node

R1_SOLUTION = ("hostname R1\nip domain-name lab.local\nusername admin privilege 15 secret cisco123\n"
               "username op secret op123\nntp master 4\n"
               "interface GigabitEthernet0/0\n ip address 192.168.1.1 255.255.255.0\n no shutdown\n"
               "line vty 0 4\n login local\n transport input ssh\nend\n")
R1_STARTER = ("hostname R1\ninterface GigabitEthernet0/0\n ip address 192.168.1.1 255.255.255.0\n"
              " no shutdown\nend\n")
R2_SOLUTION = ("hostname R2\ninterface GigabitEthernet0/0\n ip address 192.168.1.2 255.255.255.0\n"
               " no shutdown\nntp server 192.168.1.1\nend\n")
R2_STARTER = ("hostname R2\ninterface GigabitEthernet0/0\n ip address 192.168.1.2 255.255.255.0\n"
              " no shutdown\nend\n")


def _lab(solved: bool) -> dict:
    pc1 = _node("pc1", "cisco-pc", "host", "PC1", ip="192.168.1.10/24", gateway="192.168.1.1")
    r1 = _node("r1", "cisco-2911", "router", "R1")
    r1["data"]["config"] = {"startup_config": R1_SOLUTION if solved else R1_STARTER}
    if solved:
        r1["data"]["config"]["rsa"] = {"modulus": 2048}
    r2 = _node("r2", "cisco-2911", "router", "R2")
    r2["data"]["config"] = {"startup_config": R2_SOLUTION if solved else R2_STARTER}
    sw1 = _node("sw1", "cisco-2960", "switch", "SW1")
    return {
        "nodes": [r1, r2, sw1, pc1],
        "edges": [_edge("e1", "pc1", "eth0", "sw1", "Fa0/1"), _edge("e2", "r1", "Gi0/0", "sw1", "Fa0/23"),
                  _edge("e3", "r2", "Gi0/0", "sw1", "Fa0/24")],
    }


STARTER = _lab(False)
SOLUTION = _lab(True)

CHECKS = [
    {"kind": "remote_access", "device": "pc1", "protocol": "ssh", "target": "192.168.1.1",
     "username": "admin", "password": "cisco123", "privileged": "yes"},
    {"kind": "remote_access", "device": "r2", "protocol": "ssh", "target": "192.168.1.1",
     "username": "op", "password": "op123", "privileged": "no"},
    {"kind": "remote_access", "device": "pc1", "protocol": "telnet", "target": "192.168.1.1",
     "expect": "refused"},
    {"kind": "remote_access", "device": "pc1", "protocol": "ssh", "target": "192.168.1.1",
     "username": "admin", "password": "wrong", "expect": "refused"},
    {"kind": "ntp", "device": "r2", "server": "192.168.1.1"},
    {"kind": "ntp", "device": "r1"},
]


class ManagementCheckTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cleaned = lab_checks.clean_checks(CHECKS, STARTER)
        cls.done = lab_checks.run_checks(cls.cleaned, SOLUTION, STARTER)
        cls.before = lab_checks.run_checks(cls.cleaned, STARTER, STARTER)

    def test_results_on_the_solution_and_the_starting_lab(self):
        self.assertEqual([r["passed"] for r in self.done["results"]], [True] * 6, self.done["results"])
        # The starting lab: no SSH, and no telnet password either (refused), no NTP.
        self.assertEqual([r["passed"] for r in self.before["results"]],
                         [False, False, True, True, False, False], self.before["results"])

    def test_details_never_show_the_password(self):
        details = [r["detail"] for r in self.done["results"]]
        self.assertEqual(details[0], "Logged in with SSH (R1#)")
        self.assertEqual(details[1], "Logged in with SSH (R1>)")
        # vty 0-4 take SSH only; Telnet lands on vty 5, which has no password.
        self.assertEqual(details[2], "Password required, but none set")
        self.assertEqual(details[3], "The login was refused (wrong username or password)")
        self.assertEqual(details[4], "Synchronised to 192.168.1.1, stratum 5")
        self.assertEqual(details[5], "Its own reference clock (ntp master), stratum 4")
        for r in self.done["results"] + self.before["results"]:
            self.assertNotIn("cisco123", r["detail"])
        self.assertEqual(self.before["results"][4]["detail"], "No NTP server configured")

    def test_descriptions(self):
        names = {"pc1": "PC1", "r1": "R1", "r2": "R2"}
        self.assertEqual([lab_checks.describe(c, names) for c in self.cleaned], [
            "PC1 can log in to 192.168.1.1 with SSH as admin at privileged EXEC (#)",
            "R2 can log in to 192.168.1.1 with SSH as op at user EXEC (>)",
            "PC1 can't log in to 192.168.1.1 with Telnet",
            "PC1 can't log in to 192.168.1.1 with SSH as admin",
            "R2's clock is synchronised by NTP to 192.168.1.1",
            "R1's clock is synchronised by NTP",
        ])

    def test_validation(self):
        bad = [
            ({"kind": "remote_access", "device": "pc1", "protocol": "ssh", "target": "192.168.1.1"},
             "The username"),
            ({"kind": "remote_access", "device": "pc1", "protocol": "rlogin", "target": "192.168.1.1"},
             "The protocol must be ssh or telnet."),
            ({"kind": "remote_access", "device": "pc1", "protocol": "telnet", "target": "R1"},
             "The address to connect to"),
            ({"kind": "ntp", "device": "pc1"}, "This kind of check needs a router or switch."),
            ({"kind": "ntp", "device": "r1", "server": "nowhere"}, "The NTP server"),
        ]
        for raw, message in bad:
            with self.subTest(raw=raw):
                with self.assertRaises(Exception) as caught:
                    lab_checks.clean_checks([raw], STARTER)
                self.assertIn(message, str(caught.exception))

    def test_grading_the_same_lab_twice_gives_the_same_result(self):
        again = lab_checks.run_checks(self.cleaned, SOLUTION, STARTER)
        self.assertEqual(again, self.done)

    def test_later_checks_see_the_lab_as_it_was(self):
        # Logging in leaves no vty in use; the NTP check's waiting is on a copy.
        session = lab_checks.boot_for_checks(SOLUTION)
        before = session.simulation.lab_time
        lab_checks.check_session(self.cleaned, session, STARTER, SOLUTION)
        self.assertEqual(session.simulation.lab_time, before)
        users = adapter.run_device_command(session, "r1", "show users")
        self.assertNotIn("vty", users)

    def test_live_checks_on_a_running_lab(self):
        session = lab_checks.boot_for_checks(SOLUTION)
        result = lab_checks.check_session(self.cleaned, lab_checks.copy_session(session), STARTER, SOLUTION)
        self.assertEqual([r["passed"] for r in result["results"]], [True] * 6, result["results"])


class ManagementSuggestionTests(SimpleTestCase):
    def test_an_ntp_client_is_suggested(self):
        found = check_suggest.suggest(STARTER, SOLUTION)
        ntp = [s for s in found["suggestions"] if s["check"]["kind"] == "ntp"]
        self.assertEqual([(s["category"], s["check"]["device"], s["check"]["server"]) for s in ntp],
                         [("Management", "r2", "192.168.1.1")])
        self.assertEqual(ntp[0]["description"], "R2's clock is synchronised by NTP to 192.168.1.1")
