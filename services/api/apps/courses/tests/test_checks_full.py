"""
apps.courses.tests.test_checks_full
-----------------------------------
The full set of automatic checks (interface, VLAN, route, CDP neighbor,
spanning-tree root, DHCP, config sections, several lines and patterns),
hints, all-or-nothing groups, the minute of lab time before checking, and
checks suggested from a solution lab.
"""

from __future__ import annotations

import copy

from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.courses import check_suggest
from apps.courses import checks as lab_checks
from apps.courses.models import Course, Enrollment
from apps.labs.models import Lab

from .check_lab import STARTER, finished

# Each passes on the finished lab and fails on the starting lab, except
# where the second value says it passes on both.
CHECKS = [
    ({"kind": "interface", "device": "sw1", "interface": "GigabitEthernet0/1", "mode": "trunk", "status": "up"}, False),
    ({"kind": "interface", "device": "sw1", "interface": "fa0/1", "mode": "access", "access_vlan": 10}, False),
    ({"kind": "interface", "device": "sw1", "interface": "Fa0/23", "status": "admin-down"}, False),
    ({"kind": "interface", "device": "r1", "interface": "Gi0/0", "ip": "10.0.10.1/24", "status": "up"}, False),
    ({"kind": "vlan", "device": "sw1", "vlan": 10, "name": "staff", "ports": "Fa0/1, Fa0/2"}, False),
    ({"kind": "vlan", "device": "sw1", "vlan": 20, "expect": "absent"}, True),
    ({"kind": "route", "device": "r1", "prefix": "192.168.99.0/24", "source": "static",
      "next_hop": "10.0.10.254"}, False),
    ({"kind": "route", "device": "r1", "prefix": "10.0.10.0/24", "source": "connected"}, False),
    ({"kind": "neighbor", "device": "sw1", "neighbor": "sw2", "interface": "Gi0/1"}, True),
    ({"kind": "neighbor", "device": "r1", "neighbor": "sw1"}, False),
    ({"kind": "stp_root", "device": "sw1", "vlan": 10}, False),
    ({"kind": "stp_root", "device": "sw2", "vlan": 10, "expect": "not_root"}, True),
    ({"kind": "dhcp", "device": "pc1", "subnet": "10.0.10.0/24", "gateway": "10.0.10.1"}, False),
    ({"kind": "config", "device": "sw1", "section": "interface Gi0/1", "line": "switchport mode trunk"}, False),
    ({"kind": "config", "device": "sw1", "section": "interface FastEthernet0/2",
      "line": "switchport mode trunk", "expect": "absent"}, True),
    ({"kind": "config", "device": "r1", "section": "ip dhcp pool STAFF",
      "line": "network 10.0.10.0 255.255.255.0\ndefault-router 10.0.10.1"}, False),
    ({"kind": "show", "device": "sw1", "command": "show vlan brief", "text": r"^10\s+STAFF\s+active",
      "match": "regex"}, False),
    ({"kind": "show", "device": "sw1", "command": "show interfaces trunk", "text": "Gi0/1\ntrunking"}, False),
    ({"kind": "ping", "device": "pc1", "target": "10.0.10.20"}, False),
]


def _pc1_on_dhcp(lab: dict) -> dict:
    lab = copy.deepcopy(lab)
    data = next(n["data"] for n in lab["nodes"] if n["id"] == "pc1")
    data.pop("ip", None), data.pop("gateway", None)
    data["dhcp"] = True
    return lab


class CheckKindTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cleaned = lab_checks.clean_checks([c for c, _ in CHECKS], STARTER)
        cls.done = lab_checks.run_checks(cls.cleaned, finished(), STARTER)
        cls.before = lab_checks.run_checks(cls.cleaned, STARTER, STARTER)

    def test_every_kind_passes_on_the_finished_lab(self):
        failed = [(c, r) for c, r in zip(self.cleaned, self.done["results"]) if not r["passed"]]
        self.assertEqual(failed, [])
        self.assertEqual(self.done["score"], self.done["total"])

    def test_and_fails_on_the_starting_lab(self):
        for (raw, passes_before), result in zip(CHECKS, self.before["results"]):
            with self.subTest(raw=raw):
                self.assertEqual(result["passed"], passes_before, result)

    def test_details_say_why(self):
        details = {c["kind"] + str(i): r["detail"] for i, (c, r) in
                   enumerate(zip(self.cleaned, self.before["results"]))}
        self.assertEqual(details["interface0"], "No: it is an access port.")
        self.assertEqual(details["interface1"], "No: its access VLAN is 1.")
        self.assertEqual(details["vlan4"], "VLAN 10 doesn't exist")
        self.assertEqual(details["route6"], "No route to it")
        self.assertEqual(details["dhcp12"], "Uses a static address, not DHCP")
        self.assertEqual(details["config15"], "No “ip dhcp pool STAFF” section")
        done = [r["detail"] for r in self.done["results"]]
        self.assertEqual(done[1], "Up, access, VLAN 10")
        self.assertEqual(done[6], "Static via 10.0.10.254")
        self.assertEqual(done[8], "Seen on Gi0/1")
        self.assertTrue(done[12].startswith("Got 10.0.10."))

    def test_an_automatic_address_is_not_a_lease(self):
        lab = _pc1_on_dhcp(STARTER)
        check = {"kind": "dhcp", "device": "pc1"}
        session = lab_checks.boot_for_checks(lab)
        passed, detail = lab_checks._run_one(
            lab_checks._Context(session, {}), lab_checks.clean_checks([check], lab)[0])
        self.assertFalse(passed)
        self.assertRegex(detail, r"^No DHCP server answered: it uses 169\.254\.\d+\.\d+, ")

    def test_suggestions_with_a_pc_no_server_answers(self):
        # The starting lab's PC is on DHCP already: the lease is still what the solution adds.
        kinds = [(s["check"]["kind"], s["check"]["device"])
                 for s in check_suggest.suggest(_pc1_on_dhcp(STARTER), finished())["suggestions"]]
        self.assertIn(("dhcp", "pc1"), kinds)
        # A solution whose PC got no lease suggests nothing about its address.
        found = check_suggest.suggest(STARTER, _pc1_on_dhcp(STARTER))["suggestions"]
        self.assertNotIn("169.254", str(found))

    def test_cdp_needs_the_minute_of_lab_time(self):
        # Without it, CDP has not run yet and the neighbor check would fail.
        session = lab_checks.boot_for_checks(finished())
        self.assertTrue(session.simulation.topology.devices["sw1"].interfaces)
        check = self.cleaned[8]
        self.assertTrue(lab_checks._run_one(lab_checks._Context(session, {}), check)[0])

    def test_interface_names_are_stored_in_short_form(self):
        self.assertEqual(self.cleaned[0]["interface"], "Gi0/1")
        self.assertEqual(self.cleaned[1]["interface"], "Fa0/1")
        self.assertEqual(self.cleaned[4]["ports"], ["Fa0/1", "Fa0/2"])
        # Cleaning a stored check again keeps it the same.
        again = lab_checks.clean_checks(self.cleaned, STARTER)
        self.assertEqual(again, self.cleaned)

    def test_descriptions(self):
        names = {d["id"]: d["hostname"] for d in lab_checks.canvas_devices(STARTER)}
        text = [lab_checks.describe(c, names) for c in self.cleaned]
        self.assertEqual(text[1], "Fa0/1 on SW1 is an access port, is in VLAN 10")
        self.assertEqual(text[8], "SW1 sees SW2 by CDP on Gi0/1")
        self.assertEqual(text[11], "SW2 isn't the spanning-tree root for VLAN 10")
        self.assertEqual(text[13], "SW1's configuration has “switchport mode trunk” under “interface Gi0/1”")

    def test_validation(self):
        bad = [
            ({"kind": "vlan", "device": "r1", "vlan": 10}, "needs a switch"),
            ({"kind": "stp_root", "device": "pc1", "vlan": 10}, "needs a switch"),
            ({"kind": "dhcp", "device": "sw1"}, "PC or server"),
            ({"kind": "interface", "device": "sw1", "interface": "Gi0/1"}, "Say what to check"),
            ({"kind": "interface", "device": "r1", "interface": "Gi0/0", "mode": "trunk"}, "needs a switch"),
            ({"kind": "interface", "device": "sw1", "interface": "Gi0/1", "mode": "trunk", "access_vlan": 10},
             "goes with access mode"),
            ({"kind": "interface", "device": "sw1", "interface": "0/1", "status": "up"}, "port name"),
            ({"kind": "vlan", "device": "sw1", "vlan": 5000}, "1 to 4094"),
            ({"kind": "vlan", "device": "sw1", "vlan": 10, "expect": "absent", "name": "X"}, "no name"),
            ({"kind": "route", "device": "r1", "prefix": "10.0.0/24"}, "network such as"),
            ({"kind": "neighbor", "device": "sw1", "neighbor": "sw1"}, "other devices"),
            ({"kind": "show", "device": "sw1", "command": "show run", "text": "(", "match": "regex"},
             "Not a valid pattern"),
            ({"kind": "config", "device": "sw1", "line": "\n".join(["x"] * 11)}, "at most 10 lines"),
            ({"kind": "ping", "device": "pc1", "target": "1.1.1.1", "hint": "x" * 301}, "at most 300"),
        ]
        for raw, message in bad:
            with self.subTest(raw=raw):
                with self.assertRaisesMessage(Exception, message):
                    lab_checks.clean_checks([raw], STARTER)


class GroupAndHintTests(SimpleTestCase):
    def test_all_or_nothing_group(self):
        checks = lab_checks.clean_checks([
            {"kind": "vlan", "device": "sw1", "vlan": 10, "group": "VLANs", "group_all": True, "points": 2},
            {"kind": "vlan", "device": "sw1", "vlan": 30, "group": "VLANs", "points": 3},
            {"kind": "stp_root", "device": "sw1", "vlan": 10, "group": "STP", "points": 4},
            {"kind": "vlan", "device": "sw2", "vlan": 10, "group": "Trunk", "points": 1},
            {"kind": "vlan", "device": "sw2", "vlan": 31, "group": "Trunk", "points": 1},
        ], STARTER)
        # One check marked the group all-or-nothing: so are the others in it.
        self.assertTrue(checks[1]["group_all"])
        self.assertNotIn("group_all", checks[3])
        run = lab_checks.run_checks(checks, finished(), STARTER)
        r = run["results"]
        self.assertEqual([x["passed"] for x in r], [True, False, True, True, False])
        self.assertEqual([x["earned"] for x in r], [0, 0, 4, 1, 0])
        self.assertTrue(r[0]["group_failed"])
        self.assertEqual(run["score"], 5)

    def test_students_see_hints_and_groups(self):
        checks = lab_checks.clean_checks([
            {"kind": "vlan", "device": "sw1", "vlan": 10, "hint": "Use the vlan command.",
             "group": " Part   1 ", "label": "VLAN 10"},
        ], STARTER)
        self.assertEqual(checks[0]["group"], "Part 1")
        self.assertEqual(lab_checks.public_checks(checks, STARTER), [
            {"id": checks[0]["id"], "label": "VLAN 10", "points": 1,
             "hint": "Use the vlan command.", "group": "Part 1"}])


SECRET_R1 = """enable secret class
!
line vty 0 4
 password cisco
 login
!
"""


class SuggestTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.solution = finished()
        r1 = next(n for n in cls.solution["nodes"] if n["id"] == "r1")["data"]["config"]
        r1["startup_config"] = r1["startup_config"].replace("end\n", SECRET_R1 + "end\n")
        cls.result = check_suggest.suggest(STARTER, cls.solution)
        cls.by_text = {s["description"]: s for s in cls.result["suggestions"]}

    def test_suggests_what_the_solution_adds(self):
        expected = {
            "PC1 gets an address by DHCP in 10.0.10.0/24 with gateway 10.0.10.1": "Addressing",
            "PC2 has address 10.0.10.20/24 and gateway 10.0.10.1": "Addressing",
            "Gi0/1 on SW1 is a trunk port": "Interfaces",
            "Fa0/23 on SW1 is shut down": "Interfaces",
            "SW1 has VLAN 10 named STAFF on Fa0/1, Fa0/2, Fa0/24": "VLANs",
            "SW1 is the spanning-tree root for VLAN 10": "Spanning tree",
            "Gi0/0 on R1 is up, has address 10.0.10.1/24": "Interfaces",
            "R1 has static route to 192.168.99.0/24 via 10.0.10.254": "Routing",
            "PC1 can ping 10.0.10.20": "Connectivity",
        }
        for text, category in expected.items():
            with self.subTest(text=text):
                self.assertIn(text, self.by_text)
                self.assertEqual(self.by_text[text]["category"], category)
        self.assertEqual(self.result["unmatched"], [])
        # Not a ping to an address DHCP handed out (it can differ).
        self.assertNotIn("PC2 can ping 10.0.10.100", self.by_text)

    def test_password_values_are_left_out(self):
        secret = [s["check"] for s in self.result["suggestions"]
                  if s["check"]["kind"] == "config" and "secret" in s["check"]["line"]]
        self.assertEqual(secret[0]["line"], r"^enable\s+secret\b")
        self.assertEqual(secret[0]["match"], "regex")
        vty = next(s["check"] for s in self.result["suggestions"]
                   if s["check"].get("section") == "line vty 0 4")
        # "login" is already in the starting lab, so only the password is new.
        self.assertEqual(vty["line"], r"^password\b")

    def test_suggestions_pass_on_the_solution_and_not_on_the_starter(self):
        checks = lab_checks.clean_checks([s["check"] for s in self.result["suggestions"]], STARTER)
        on_solution = lab_checks.run_checks(checks, self.solution, STARTER)
        self.assertEqual(on_solution["score"], on_solution["total"])
        # Another password still passes.
        other = copy.deepcopy(self.solution)
        r1 = next(n for n in other["nodes"] if n["id"] == "r1")["data"]["config"]
        r1["startup_config"] = r1["startup_config"].replace("password cisco", "password s3cret")
        on_other = lab_checks.run_checks(checks, other, STARTER)
        self.assertEqual(on_other["score"], on_other["total"])
        on_starter = lab_checks.run_checks(checks, STARTER, STARTER)
        self.assertEqual(on_starter["score"], 0)

    def test_checks_the_assignment_has_are_left_out(self):
        existing = lab_checks.clean_checks([{"kind": "stp_root", "device": "sw1", "vlan": 10}], STARTER)
        result = check_suggest.suggest(STARTER, self.solution, existing)
        texts = {s["description"] for s in result["suggestions"]}
        self.assertNotIn("SW1 is the spanning-tree root for VLAN 10", texts)
        self.assertEqual(len(texts), len(self.by_text) - 1)

    def test_devices_matched_by_hostname_when_ids_differ(self):
        renamed = copy.deepcopy(self.solution)
        for node in renamed["nodes"]:
            node["id"] = "x-" + node["id"]
        for edge in renamed["edges"]:
            edge["source"], edge["target"] = "x-" + edge["source"], "x-" + edge["target"]
        result = check_suggest.suggest(STARTER, renamed)
        self.assertEqual(result["unmatched"], [])
        self.assertIn("R1 has static route to 192.168.99.0/24 via 10.0.10.254",
                      {s["description"] for s in result["suggestions"]})


class SuggestApiTests(TestCase):
    def setUp(self):
        mk = User.objects.create_user
        self.instructor = mk(email="teach@example.com", password="x", role=Role.INSTRUCTOR)
        self.other = mk(email="other@example.com", password="x", role=Role.INSTRUCTOR)
        self.student = mk(email="stu@example.com", password="x", role=Role.STUDENT)
        self.course = Course.objects.create(name="CCNA 1", code="NET101", instructor=self.instructor)
        Enrollment.objects.create(course=self.course, student=self.student)
        starter = Lab.objects.create(owner=self.instructor, name="Start", topology=STARTER)
        self.solution = Lab.objects.create(owner=self.instructor, name="Solution", topology=finished())
        teach = self.client_for(self.instructor)
        res = teach.post(f"/api/v1/courses/{self.course.pk}/assignments/",
                         {"title": "VLANs", "starter_lab_id": str(starter.pk), "status": "published"},
                         format="json")
        self.assertEqual(res.status_code, 201, res.data)
        self.url = f"/api/v1/courses/assignments/{res.data['id']}/checks/suggest/"

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_instructor_gets_suggestions(self):
        res = self.client_for(self.instructor).post(self.url, {"lab_id": str(self.solution.pk)}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertGreaterEqual(len(res.data["suggestions"]), 10)
        self.assertNotIn("id", res.data["suggestions"][0]["check"])

    def test_someone_elses_private_lab_or_no_lab(self):
        private = Lab.objects.create(owner=self.other, name="Theirs", topology=finished())
        teach = self.client_for(self.instructor)
        for body in ({"lab_id": str(private.pk)}, {}, {"lab_id": "not-a-uuid"}):
            res = teach.post(self.url, body, format="json")
            self.assertEqual(res.status_code, 400, body)
            self.assertIn("lab_id", res.data["error"]["detail"])

    def test_students_cannot_ask(self):
        res = self.client_for(self.student).post(self.url, {"lab_id": str(self.solution.pk)}, format="json")
        self.assertEqual(res.status_code, 403)
