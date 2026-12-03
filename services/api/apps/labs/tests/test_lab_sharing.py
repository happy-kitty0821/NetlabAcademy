"""
apps.labs.tests.test_lab_sharing
--------------------------------
Sharing and copying labs.

A lab is private until its owner shares it.  A shared lab can be opened and
copied by every signed-in user, but only its owner can change it (an admin
may also unshare or delete it).  A copy belongs to whoever made it, points
at its source through ``parent``, and is independent of the source.
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.labs.models import Lab, LabVisibility

LIST_URL = "/api/v1/labs/labs/"
SHARED_URL = "/api/v1/labs/labs/shared/"


def detail_url(lab_id) -> str:
    return f"/api/v1/labs/labs/{lab_id}/"


def copy_url(lab_id) -> str:
    return f"/api/v1/labs/labs/{lab_id}/copy/"


TOPOLOGY = {
    "nodes": [
        {"id": "r1", "type": "router", "data": {"hostname": "R1",
                                                "config": {"startup_config": "hostname R1"}}},
        {"id": "pc1", "type": "host", "data": {"hostname": "PC1"}},
    ],
    "edges": [{"id": "e1", "source": "r1", "target": "pc1"}],
}


class LabSharingTests(TestCase):
    def setUp(self):
        self.instructor = User.objects.create_user(
            email="teach@example.com", password="x", first_name="Ivy",
            last_name="Instructor", role=Role.INSTRUCTOR)
        self.student = User.objects.create_user(
            email="stu@example.com", password="x", first_name="Sam",
            last_name="Student", role=Role.STUDENT)
        self.admin = User.objects.create_user(
            email="admin@example.com", password="x", first_name="Ada",
            last_name="Admin", role=Role.ADMIN)
        self.lab = Lab.objects.create(
            owner=self.instructor, name="OSPF basics", description="Two areas",
            topology=TOPOLOGY)

    def client_for(self, user) -> APIClient:
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def share(self, lab=None):
        lab = lab or self.lab
        lab.visibility = LabVisibility.PUBLIC
        lab.save()

    # ── Sharing ───────────────────────────────────────────────────────

    def test_new_lab_is_private(self):
        response = self.client_for(self.student).post(
            LIST_URL, {"name": "Mine", "topology": TOPOLOGY}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["visibility"], "private")
        self.assertTrue(response.data["is_owner"])
        self.assertIsNone(response.data["parent"])

    def test_owner_shares_and_unshares(self):
        client = self.client_for(self.instructor)
        response = client.patch(detail_url(self.lab.id), {"visibility": "public"}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["visibility"], "public")
        response = client.patch(detail_url(self.lab.id), {"visibility": "private"}, format="json")
        self.assertEqual(response.data["visibility"], "private")

    def test_invalid_visibility_rejected(self):
        response = self.client_for(self.instructor).patch(
            detail_url(self.lab.id), {"visibility": "everyone"}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_student_can_share_own_lab(self):
        lab = Lab.objects.create(owner=self.student, name="Mine", topology=TOPOLOGY)
        response = self.client_for(self.student).patch(
            detail_url(lab.id), {"visibility": "public"}, format="json")
        self.assertEqual(response.status_code, 200)
        response = self.client_for(self.instructor).get(detail_url(lab.id))
        self.assertEqual(response.status_code, 200)

    def test_private_lab_hidden_from_others(self):
        client = self.client_for(self.student)
        self.assertEqual(client.get(detail_url(self.lab.id)).status_code, 404)
        self.assertEqual(client.post(copy_url(self.lab.id), {}, format="json").status_code, 404)
        self.assertEqual(client.get(SHARED_URL).data["results"], [])

    def test_shared_lab_opens_read_only_for_others(self):
        self.share()
        client = self.client_for(self.student)
        response = client.get(detail_url(self.lab.id))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["topology"], TOPOLOGY)
        self.assertFalse(response.data["is_owner"])
        self.assertEqual(response.data["owner_name"], "Ivy Instructor")
        self.assertEqual(response.data["owner_role"], "instructor")

        response = client.patch(detail_url(self.lab.id), {"name": "Hijacked"}, format="json")
        self.assertEqual(response.status_code, 403)
        self.assertIn("Make a copy", response.data["error"]["message"])
        response = client.patch(detail_url(self.lab.id), {"visibility": "private"}, format="json")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(client.delete(detail_url(self.lab.id)).status_code, 403)
        self.lab.refresh_from_db()
        self.assertEqual(self.lab.name, "OSPF basics")
        self.assertTrue(self.lab.is_shared)

    def test_shared_list(self):
        self.share()
        student_lab = Lab.objects.create(
            owner=self.student, name="Student VLANs", topology=TOPOLOGY,
            visibility=LabVisibility.PUBLIC)
        Lab.objects.create(owner=self.student, name="Private one", topology=TOPOLOGY)
        client = self.client_for(self.student)

        data = client.get(SHARED_URL).data
        self.assertEqual(data["count"], 2)
        names = {item["name"] for item in data["results"]}
        self.assertEqual(names, {"OSPF basics", "Student VLANs"})
        self.assertNotIn("topology", data["results"][0])

        data = client.get(SHARED_URL, {"mine": "0"}).data
        self.assertEqual([i["name"] for i in data["results"]], ["OSPF basics"])
        data = client.get(SHARED_URL, {"role": "student"}).data
        self.assertEqual([i["id"] for i in data["results"]], [str(student_lab.id)])
        data = client.get(SHARED_URL, {"q": "ivy"}).data
        self.assertEqual([i["name"] for i in data["results"]], ["OSPF basics"])
        data = client.get(SHARED_URL, {"q": "areas"}).data
        self.assertEqual(data["count"], 1)

    def test_my_labs_list_has_only_own_labs(self):
        self.share()
        response = self.client_for(self.student).get(LIST_URL)
        self.assertEqual(response.data, [])

    # ── Copying ───────────────────────────────────────────────────────

    def test_copy_shared_lab(self):
        self.share()
        client = self.client_for(self.student)
        response = client.post(copy_url(self.lab.id), {}, format="json")
        self.assertEqual(response.status_code, 201)
        data = response.data
        self.assertEqual(data["name"], "OSPF basics (copy)")
        self.assertEqual(data["description"], "Two areas")
        self.assertEqual(data["topology"], TOPOLOGY)
        self.assertEqual(data["visibility"], "private")
        self.assertTrue(data["is_owner"])
        self.assertEqual(data["owner_name"], "Sam Student")
        self.assertEqual(data["parent"], {
            "id": str(self.lab.id), "name": "OSPF basics",
            "owner_name": "Ivy Instructor", "available": True})

        copy = Lab.objects.get(id=data["id"])
        self.assertEqual(copy.owner, self.student)
        self.assertEqual(copy.parent, self.lab)
        # The copy shows in the student's own labs, and counts on the parent.
        mine = client.get(LIST_URL).data
        self.assertEqual([i["id"] for i in mine], [data["id"]])
        self.assertEqual(mine[0]["parent"]["name"], "OSPF basics")
        self.assertEqual(client.get(detail_url(self.lab.id)).data["copy_count"], 1)

    def test_copy_with_name(self):
        self.share()
        response = self.client_for(self.student).post(
            copy_url(self.lab.id), {"name": "  My OSPF  "}, format="json")
        self.assertEqual(response.data["name"], "My OSPF")

    def test_editing_copy_leaves_parent_alone(self):
        self.share()
        client = self.client_for(self.student)
        copy_id = client.post(copy_url(self.lab.id), {}, format="json").data["id"]
        changed = {"nodes": [{"id": "sw9", "type": "switch"}], "edges": []}
        response = client.patch(detail_url(copy_id), {"name": "Changed", "topology": changed},
                                format="json")
        self.assertEqual(response.status_code, 200)
        self.lab.refresh_from_db()
        self.assertEqual(self.lab.name, "OSPF basics")
        self.assertEqual(self.lab.topology, TOPOLOGY)

        # Nor does a later change to the parent reach the copy.
        self.lab.topology = {"nodes": [], "edges": []}
        self.lab.save()
        self.assertEqual(Lab.objects.get(id=copy_id).topology, changed)

    def test_copy_survives_parent_unshare_and_delete(self):
        self.share()
        client = self.client_for(self.student)
        copy_id = client.post(copy_url(self.lab.id), {}, format="json").data["id"]

        self.lab.visibility = LabVisibility.PRIVATE
        self.lab.save()
        parent = client.get(detail_url(copy_id)).data["parent"]
        self.assertEqual(parent["name"], "OSPF basics")
        self.assertFalse(parent["available"])

        self.lab.delete()
        response = client.get(detail_url(copy_id))
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data["parent"])

    def test_owner_can_copy_own_private_lab(self):
        response = self.client_for(self.instructor).post(copy_url(self.lab.id), {}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["parent"]["id"], str(self.lab.id))

    def test_save_a_copy_with_parent_id(self):
        """The workspace's "Save a copy" posts the edited canvas with parent_id."""
        self.share()
        client = self.client_for(self.student)
        edited = {"nodes": [{"id": "r1", "type": "router"}], "edges": []}
        response = client.post(LIST_URL, {
            "name": "My version", "topology": edited, "parent_id": str(self.lab.id),
        }, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["parent"]["id"], str(self.lab.id))
        self.assertEqual(response.data["topology"], edited)

    def test_parent_id_must_be_visible(self):
        client = self.client_for(self.student)
        response = client.post(LIST_URL, {
            "name": "Sneaky", "topology": TOPOLOGY, "parent_id": str(self.lab.id),
        }, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Lab.objects.filter(name="Sneaky").exists())

    def test_parent_id_cannot_be_changed(self):
        self.share()
        own = Lab.objects.create(owner=self.student, name="Mine", topology=TOPOLOGY)
        response = self.client_for(self.student).patch(
            detail_url(own.id), {"parent_id": str(self.lab.id)}, format="json")
        self.assertEqual(response.status_code, 400)
        own.refresh_from_db()
        self.assertIsNone(own.parent)

    # ── Admin moderation ──────────────────────────────────────────────

    def test_admin_can_unshare_and_delete_shared_lab(self):
        self.share()
        client = self.client_for(self.admin)
        response = client.patch(detail_url(self.lab.id), {"name": "Renamed"}, format="json")
        self.assertEqual(response.status_code, 403)
        response = client.patch(detail_url(self.lab.id), {"visibility": "private"}, format="json")
        self.assertEqual(response.status_code, 200)
        self.lab.refresh_from_db()
        self.assertFalse(self.lab.is_shared)
        # Unshared, it is private to its owner again, admin included.
        self.assertEqual(client.get(detail_url(self.lab.id)).status_code, 404)

        self.share()
        self.assertEqual(client.delete(detail_url(self.lab.id)).status_code, 204)
        self.assertFalse(Lab.objects.filter(id=self.lab.id).exists())

    def test_sign_in_required(self):
        self.share()
        client = APIClient()
        self.assertEqual(client.get(SHARED_URL).status_code, 401)
        self.assertEqual(client.post(copy_url(self.lab.id), {}).status_code, 401)
