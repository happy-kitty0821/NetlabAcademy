"""
apps.labs.tests.test_server_services_view
-----------------------------------------
The Server appliance's Services endpoint: read and replace the DHCP, DNS,
syslog and AAA configuration, clear the syslog and the AAA log, and the
PC's DNS server from the lab document.
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User


TOPOLOGY = {
    "nodes": [
        {"id": "sw1", "model": "switch", "hostname": "SW1", "catalogId": "cisco-2960",
         "interfaces": []},
        {"id": "srv1", "model": "host", "hostname": "SRV1", "catalogId": "cisco-server",
         "interfaces": [{"name": "eth0", "ip": "192.168.1.100/24"}]},
        {"id": "pc1", "model": "host", "hostname": "PC1", "catalogId": "cisco-pc",
         "interfaces": [{"name": "eth0", "ip": "192.168.1.10/24", "dns": "192.168.1.100"}]},
    ],
    "links": [
        {"id": "l1", "device_a": "srv1", "interface_a": "eth0", "device_b": "sw1", "interface_b": "Fa0/1"},
        {"id": "l2", "device_a": "pc1", "interface_a": "eth0", "device_b": "sw1", "interface_b": "Fa0/2"},
    ],
}

CONFIG = {
    "dhcp": {"enabled": True, "pools": [{
        "name": "LAN", "network": "192.168.1.0", "mask": "255.255.255.0",
        "default_router": "192.168.1.1", "dns_server": "192.168.1.100",
        "domain_name": "lab.local", "start": "192.168.1.50", "max_users": 20,
    }]},
    "dns": {"enabled": True, "records": [{"name": "www.lab.local", "address": "192.168.1.100"}]},
    "syslog": {"enabled": True},
}


class ServerServicesViewTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(
            email="student@example.com", password="secret123",
            first_name="Sam", last_name="Student",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=user)
        res = self.client.post("/api/v1/labs/simulations/", TOPOLOGY, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.base = f"/api/v1/labs/simulations/{res.json()['id']}"

    def url(self, device: str = "srv1") -> str:
        return f"{self.base}/devices/{device}/services/"

    def test_a_new_server_runs_no_services(self):
        res = self.client.get(self.url())
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertFalse(body["dhcp"]["enabled"])
        self.assertEqual(body["dhcp"]["pools"], [])
        self.assertFalse(body["dns"]["enabled"])
        self.assertEqual(body["syslog"]["entries"], [])

    def test_put_replaces_the_configuration(self):
        res = self.client.put(self.url(), CONFIG, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        pool = res.json()["dhcp"]["pools"][0]
        self.assertEqual(pool["start"], "192.168.1.50")
        self.assertEqual(pool["max_users"], 20)
        self.assertEqual(res.json()["dns"]["records"],
                         [{"name": "www.lab.local", "address": "192.168.1.100"}])
        self.assertEqual(self.client.get(self.url()).json()["dhcp"]["pools"][0]["name"], "LAN")

    def test_bad_configuration_is_rejected_with_the_reason(self):
        bad = {**CONFIG, "dns": {"enabled": True,
                                 "records": [{"name": "www.lab.local", "address": "999.1.1.1"}]}}
        res = self.client.put(self.url(), bad, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("not an IPv4 address", res.json()["error"]["message"])
        self.assertFalse(self.client.get(self.url()).json()["dhcp"]["enabled"])

    def test_only_servers_have_services(self):
        self.assertEqual(self.client.get(self.url("pc1")).status_code, 404)
        self.assertEqual(self.client.get(self.url("sw1")).status_code, 404)

    def test_clear_syslog(self):
        res = self.client.post(self.url(), {"action": "clear_syslog"}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.client.post(self.url(), {"action": "nope"}, format="json").status_code, 400)

    def test_pc_uses_the_dns_server_from_the_lab(self):
        self.client.put(self.url(), CONFIG, format="json")
        res = self.client.post(f"{self.base}/cli/",
                               {"device_id": "pc1", "command": "nslookup www.lab.local"},
                               format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertIn("Address:  192.168.1.100", res.json()["output"])


AAA = {"tacacs": True, "radius": True, "clients": [{"address": "192.168.1.1", "key": "Tac4Key"}],
       "users": [{"username": "netadmin", "password": "Adm1nPass", "privilege": 15}]}


class ServerAAAViewTests(ServerServicesViewTests):
    def test_aaa_section_never_returns_a_password(self):
        res = self.client.put(self.url(), {**CONFIG, "aaa": AAA}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        body = self.client.get(self.url()).json()
        self.assertNotIn("Adm1nPass", repr(body))
        self.assertEqual(body["aaa"]["users"], [{"username": "netadmin", "privilege": 15, "password_set": True}])
        self.assertEqual(body["aaa"]["clients"], AAA["clients"])
        self.assertTrue(body["aaa"]["tacacs"] and body["aaa"]["radius"])

    def test_a_user_without_a_password_keeps_it_and_a_new_one_needs_one(self):
        self.client.put(self.url(), {**CONFIG, "aaa": AAA}, format="json")
        keep = {**AAA, "users": [{"username": "netadmin", "privilege": 1, "password": ""}]}
        self.assertEqual(self.client.put(self.url(), {**CONFIG, "aaa": keep}, format="json").status_code, 200)
        new = {**AAA, "users": [{"username": "other", "privilege": 1}]}
        res = self.client.put(self.url(), {**CONFIG, "aaa": new}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("enter a password", res.json()["error"]["message"])

    def test_put_without_aaa_keeps_it_and_the_log_clears(self):
        self.client.put(self.url(), {**CONFIG, "aaa": AAA}, format="json")
        self.client.put(self.url(), CONFIG, format="json")
        self.assertTrue(self.client.get(self.url()).json()["aaa"]["tacacs"])
        res = self.client.post(self.url(), {"action": "clear_aaa_log"}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["aaa"]["log"], [])


FILES = {"tftp": True, "ftp": True, "anonymous": False,
         "accounts": [{"username": "backup", "password": "Bk1Backup", "write": True}],
         "files": [{"name": "r1-confg", "text": "hostname R1\n"}]}


class ServerFilesViewTests(ServerServicesViewTests):
    def test_files_section_never_returns_a_password_or_file_text(self):
        res = self.client.put(self.url(), {**CONFIG, "files": FILES}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        body = self.client.get(self.url()).json()
        self.assertNotIn("Bk1Backup", repr(body))
        self.assertNotIn("hostname R1", repr(body))
        files = body["files"]
        self.assertTrue(files["tftp"] and files["ftp"])
        self.assertEqual(files["accounts"], [{"username": "backup", "write": True, "password_set": True}])
        names = {f["name"]: f for f in files["files"]}
        self.assertEqual(names["r1-confg"]["size"], 12)
        self.assertTrue(any(f["readonly"] for f in files["files"]))      # the platform images

    def test_read_and_delete_a_file(self):
        self.client.put(self.url(), {**CONFIG, "files": FILES}, format="json")
        res = self.client.post(self.url(), {"action": "read_file", "name": "r1-confg"}, format="json")
        self.assertEqual(res.json(), {"name": "r1-confg", "text": "hostname R1\n"})
        res = self.client.post(self.url(), {"action": "delete_file", "name": "r1-confg"}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertNotIn("r1-confg", [f["name"] for f in res.json()["files"]["files"]])
        res = self.client.post(self.url(), {"action": "read_file", "name": "r1-confg"}, format="json")
        self.assertEqual(res.status_code, 404)
        image = next(f["name"] for f in self.client.get(self.url()).json()["files"]["files"] if f["readonly"])
        res = self.client.post(self.url(), {"action": "delete_file", "name": image}, format="json")
        self.assertEqual(res.status_code, 400)
        res = self.client.post(self.url(), {"action": "delete_file"}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_put_without_files_keeps_them_and_the_log_clears(self):
        self.client.put(self.url(), {**CONFIG, "files": FILES}, format="json")
        self.client.put(self.url(), CONFIG, format="json")
        body = self.client.get(self.url()).json()
        self.assertTrue(body["files"]["ftp"])
        res = self.client.post(self.url(), {"action": "clear_file_log"}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["files"]["log"], [])

    def test_a_bad_files_section_changes_nothing(self):
        bad = {**FILES, "accounts": [{"username": "anonymous", "password": "x"}]}
        res = self.client.put(self.url(), {**CONFIG, "files": bad, "aaa": AAA}, format="json")
        self.assertEqual(res.status_code, 400)
        body = self.client.get(self.url()).json()
        self.assertFalse(body["files"]["ftp"])
        self.assertFalse(body["aaa"]["tacacs"])
