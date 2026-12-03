"""
apps.labs.tests.test_lab_folders
--------------------------------
Folders in a user's own labs: create, rename, move, delete (contents move
up), putting labs in folders, and keeping all of it private to the owner.
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.labs.models import MAX_FOLDER_DEPTH, Lab, LabFolder, LabVisibility

FOLDERS_URL = "/api/v1/labs/folders/"
LABS_URL = "/api/v1/labs/labs/"


def folder_url(folder_id) -> str:
    return f"/api/v1/labs/folders/{folder_id}/"


def lab_url(lab_id) -> str:
    return f"/api/v1/labs/labs/{lab_id}/"


class LabFolderTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="me@example.com", password="x", first_name="Me")
        self.other = User.objects.create_user(
            email="other@example.com", password="x", first_name="Other", role=Role.INSTRUCTOR)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def make(self, name, parent=None, owner=None):
        return LabFolder.objects.create(owner=owner or self.user, name=name, parent=parent)

    # ── Folders ───────────────────────────────────────────────────────

    def test_create_and_list(self):
        response = self.client.post(FOLDERS_URL, {"name": "  Routing  "}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["name"], "Routing")
        self.assertIsNone(response.data["parent"])
        top = response.data["id"]
        response = self.client.post(FOLDERS_URL, {"name": "OSPF", "parent": top}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["parent"], LabFolder.objects.get(name="Routing").id)

        response = self.client.get(FOLDERS_URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([f["name"] for f in response.data], ["OSPF", "Routing"])

    def test_blank_and_duplicate_names_rejected(self):
        self.assertEqual(self.client.post(FOLDERS_URL, {"name": "   "}, format="json").status_code, 400)
        self.make("Routing")
        response = self.client.post(FOLDERS_URL, {"name": "routing"}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("already", str(response.data))
        # The same name is fine somewhere else.
        other_place = self.make("Archive")
        response = self.client.post(FOLDERS_URL, {"name": "Routing", "parent": str(other_place.id)},
                                    format="json")
        self.assertEqual(response.status_code, 201)

    def test_rename_and_move(self):
        a, b = self.make("A"), self.make("B")
        response = self.client.patch(folder_url(a.id), {"name": "Alpha"}, format="json")
        self.assertEqual(response.status_code, 200)
        response = self.client.patch(folder_url(a.id), {"parent": str(b.id)}, format="json")
        self.assertEqual(response.status_code, 200)
        a.refresh_from_db()
        self.assertEqual((a.name, a.parent), ("Alpha", b))
        response = self.client.patch(folder_url(a.id), {"parent": None}, format="json")
        a.refresh_from_db()
        self.assertIsNone(a.parent)

    def test_cannot_move_into_itself_or_below(self):
        a = self.make("A")
        b = self.make("B", parent=a)
        c = self.make("C", parent=b)
        for target in (a, b, c):
            response = self.client.patch(folder_url(a.id), {"parent": str(target.id)}, format="json")
            self.assertEqual(response.status_code, 400, target.name)
        a.refresh_from_db()
        self.assertIsNone(a.parent)

    def test_depth_limit(self):
        parent = None
        for i in range(MAX_FOLDER_DEPTH):
            parent = self.make(f"L{i}", parent=parent)
        response = self.client.post(FOLDERS_URL, {"name": "Too deep", "parent": str(parent.id)},
                                    format="json")
        self.assertEqual(response.status_code, 400)
        # Moving a two-level folder under the deepest-but-one is too deep too.
        sub = self.make("Sub")
        self.make("Leaf", parent=sub)
        response = self.client.patch(folder_url(sub.id), {"parent": str(parent.parent.id)},
                                     format="json")
        self.assertEqual(response.status_code, 400)

    def test_delete_moves_contents_up(self):
        top = self.make("Top")
        mid = self.make("Mid", parent=top)
        inner = self.make("Inner", parent=mid)
        lab = Lab.objects.create(owner=self.user, name="L", folder=mid)
        before = lab.updated_at
        response = self.client.delete(folder_url(mid.id))
        self.assertEqual(response.status_code, 204)
        self.assertFalse(LabFolder.objects.filter(id=mid.id).exists())
        lab.refresh_from_db()
        inner.refresh_from_db()
        self.assertEqual(lab.folder, top)
        self.assertEqual(lab.updated_at, before)
        self.assertEqual(inner.parent, top)

    def test_delete_top_folder_moves_labs_to_top(self):
        top = self.make("Top")
        lab = Lab.objects.create(owner=self.user, name="L", folder=top)
        self.client.delete(folder_url(top.id))
        lab.refresh_from_db()
        self.assertIsNone(lab.folder)

    def test_folders_are_private(self):
        theirs = self.make("Theirs", owner=self.other)
        self.assertEqual(self.client.get(FOLDERS_URL).data, [])
        self.assertEqual(self.client.get(folder_url(theirs.id)).status_code, 404)
        self.assertEqual(self.client.patch(folder_url(theirs.id), {"name": "x"}, format="json")
                         .status_code, 404)
        self.assertEqual(self.client.delete(folder_url(theirs.id)).status_code, 404)
        response = self.client.post(FOLDERS_URL, {"name": "Mine", "parent": str(theirs.id)},
                                    format="json")
        self.assertEqual(response.status_code, 400)

    def test_sign_in_required(self):
        self.assertEqual(APIClient().get(FOLDERS_URL).status_code, 401)

    # ── Labs in folders ───────────────────────────────────────────────

    def test_create_lab_in_folder_and_list_shows_it(self):
        folder = self.make("Routing")
        response = self.client.post(LABS_URL, {"name": "OSPF", "topology": {}, "folder": str(folder.id)},
                                    format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["folder"], folder.id)
        listed = self.client.get(LABS_URL).data
        self.assertEqual(listed[0]["folder"], folder.id)

    def test_move_lab_keeps_modified_time(self):
        folder = self.make("Routing")
        lab = Lab.objects.create(owner=self.user, name="L")
        before = lab.updated_at
        response = self.client.patch(lab_url(lab.id), {"folder": str(folder.id)}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["folder"], folder.id)
        lab.refresh_from_db()
        self.assertEqual(lab.folder, folder)
        self.assertEqual(lab.updated_at, before)
        response = self.client.patch(lab_url(lab.id), {"folder": None}, format="json")
        lab.refresh_from_db()
        self.assertIsNone(lab.folder)

    def test_cannot_use_someone_elses_folder(self):
        theirs = self.make("Theirs", owner=self.other)
        lab = Lab.objects.create(owner=self.user, name="L")
        response = self.client.patch(lab_url(lab.id), {"folder": str(theirs.id)}, format="json")
        self.assertEqual(response.status_code, 400)
        lab.refresh_from_db()
        self.assertIsNone(lab.folder)

    def test_folder_hidden_from_others_and_copies_start_at_top(self):
        folder = self.make("Private stuff", owner=self.other)
        shared = Lab.objects.create(owner=self.other, name="S", folder=folder,
                                    visibility=LabVisibility.PUBLIC)
        self.assertIsNone(self.client.get(lab_url(shared.id)).data["folder"])
        shared_list = self.client.get("/api/v1/labs/labs/shared/").data["results"]
        self.assertIsNone(shared_list[0]["folder"])
        copy = self.client.post(f"/api/v1/labs/labs/{shared.id}/copy/", {}, format="json").data
        self.assertIsNone(copy["folder"])

    def test_non_owner_cannot_move_shared_lab(self):
        shared = Lab.objects.create(owner=self.other, name="S", visibility=LabVisibility.PUBLIC)
        mine = self.make("Mine")
        response = self.client.patch(lab_url(shared.id), {"folder": str(mine.id)}, format="json")
        self.assertEqual(response.status_code, 403)
