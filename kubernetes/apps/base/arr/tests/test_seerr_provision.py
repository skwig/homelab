import json
import runpy
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory


SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))


class Seerr:
    def __init__(self, *, initialized=True, connected=True):
        self.initialized = initialized
        self.connected = connected
        self.writes = []
        self.has_root = True
        self.imported = True
        self.permissions = 524800
        self.owner = {"jellyfinUsername": "Root", "permissions": 2}
        self.jellyfin = {
            "ip": "jellyfin.jellyfin.svc.cluster.local" if connected else "",
            "port": 8096,
            "useSsl": False,
            "urlBase": "",
            "externalHostname": "https://jellyfin.skwig.party",
        }
        self.libraries = [{"id": "tv", "name": "Shows", "type": "show", "enabled": True}]
        self.main = {"localLogin": False, "defaultPermissions": 0, "mediaServerLogin": True}
        self.servers = []

    def __call__(self, method, path, body=None, key=None):
        if path not in {"/settings/public", "/auth/jellyfin"}:
            assert key == "seerr-key"
        if method != "GET" and path != "/settings/sonarr/test":
            self.writes.append((method, path))
        if path == "/settings/public":
            return {"initialized": self.initialized, "mediaServerType": 2 if self.connected else 4}
        if path == "/auth/jellyfin":
            assert body["username"] == "root" and body["password"] == "password"
            self.connected = True
            self.jellyfin["ip"] = body["hostname"]
        elif path == "/settings/initialize":
            self.initialized = True
        elif path == "/settings/jellyfin":
            self.jellyfin.update(body or {})
            return deepcopy(self.jellyfin)
        elif path == "/settings/jellyfin/library":
            return deepcopy(self.libraries)
        elif path == "/settings/jellyfin/library/sync":
            self.libraries = [{"id": "tv", "name": "Shows", "type": "show", "enabled": False}]
            return deepcopy(self.libraries)
        elif path.startswith("/settings/jellyfin/library/"):
            library = next(library for library in self.libraries if library["id"] == path.rsplit("/", 1)[1])
            library.update(body)
        elif path == "/settings/sonarr/test":
            return {
                "profiles": [{"name": "HD-1080p", "id": 7}],
                "rootFolders": [{"path": "/downloads/Series/"}] if self.has_root else [],
            }
        elif path == "/settings/sonarr":
            if method == "POST":
                self.servers.append(dict(body, id=1))
            return deepcopy(self.servers)
        elif path.startswith("/settings/sonarr/"):
            server = next(server for server in self.servers if server["id"] == int(path.rsplit("/", 1)[1]))
            server.clear()
            server.update(body)
        elif path == "/settings/main":
            self.main.update(body or {})
            return deepcopy(self.main)
        elif path == "/user/1":
            return self.owner
        elif path == "/settings/jellyfin/users":
            return [{"username": "skwig", "id": "jellyfin-user"}]
        elif path == "/user?q=skwig":
            return {"results": [
                {"jellyfinUserId": "jellyfin-user", "id": 2, "permissions": self.permissions}
            ] if self.imported else []}
        elif path == "/user/import-from-jellyfin":
            self.imported = True
        elif path == "/user/2/settings/permissions":
            self.permissions = body["permissions"]
        else:
            raise AssertionError((method, path))


class SeerrProvisioningTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue((SCRIPTS / "seerr-provision.py").is_file(), "Seerr provisioner does not exist")
        self.provision = runpy.run_path(str(SCRIPTS / "seerr-provision.py"))["provision"]
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.seerr_config = directory / "settings.json"
        self.seerr_config.write_text(json.dumps({"main": {"apiKey": "seerr-key"}}))
        self.sonarr_config = directory / "config.xml"
        self.sonarr_config.write_text("<Config><ApiKey>sonarr-key</ApiKey></Config>")

    def run_provisioner(self, api, *, fresh=False):
        def password():
            self.assertTrue(fresh, "Unexpected password lookup")
            return "password"

        self.provision(api, self.seerr_config, self.sonarr_config, password)

    def test_fresh_instance_initializes_once(self):
        api = Seerr(initialized=False, connected=False)
        api.imported = False
        api.libraries.clear()
        self.run_provisioner(api, fresh=True)
        self.assertTrue(api.initialized)
        self.assertTrue(api.imported)
        self.assertEqual(api.writes.count(("POST", "/auth/jellyfin")), 1)
        self.assertEqual(api.writes.count(("POST", "/settings/initialize")), 1)
        self.assertTrue(api.libraries[0]["enabled"])
        api.writes.clear()
        self.run_provisioner(api)
        self.assertEqual(api.writes, [])

    def test_partial_setup_resumes_without_password(self):
        api = Seerr(initialized=False)
        self.run_provisioner(api)
        self.assertTrue(api.initialized)
        self.assertNotIn(("POST", "/auth/jellyfin"), api.writes)

    def test_initialized_instance_repairs_managed_drift(self):
        api = Seerr()
        self.run_provisioner(api)
        api.servers[0].update(apiKey="stale", preventSearch=True, custom="retained")
        other = {"id": 9, "name": "Other", "hostname": "other", "isDefault": False}
        api.servers.append(other.copy())
        api.jellyfin["externalHostname"] = "https://old.invalid"
        api.main["localLogin"] = True
        api.libraries.append({"id": "movies", "name": "Movies", "type": "movie", "enabled": True})
        api.permissions = 0
        api.writes.clear()
        self.run_provisioner(api)
        self.assertEqual(api.servers[0]["apiKey"], "sonarr-key")
        self.assertFalse(api.servers[0]["preventSearch"])
        self.assertEqual(api.servers[0]["custom"], "retained")
        self.assertEqual(api.servers[1], other)
        self.assertEqual(api.jellyfin["externalHostname"], "https://jellyfin.skwig.party")
        self.assertFalse(api.main["localLogin"])
        self.assertFalse(api.libraries[1]["enabled"])
        self.assertEqual(api.permissions, 524800)
        self.assertNotIn(("POST", "/settings/initialize"), api.writes)

    def test_missing_sonarr_prerequisites_does_not_initialize(self):
        api = Seerr(initialized=False)
        api.has_root = False
        with self.assertRaises(RuntimeError):
            self.run_provisioner(api)
        self.assertEqual(api.writes, [])
        self.assertFalse(api.initialized)

    def test_conflicting_sonarr_default_is_not_replaced(self):
        api = Seerr()
        api.servers.append({"id": 9, "name": "Other", "hostname": "other", "isDefault": True})
        with self.assertRaises(RuntimeError):
            self.run_provisioner(api)
        self.assertEqual(api.writes, [])

    def test_sonarr_name_does_not_authorize_replacing_another_endpoint(self):
        for endpoint in ({"hostname": "another-sonarr", "port": 8989},
                         {"hostname": "sonarr.arr.svc.cluster.local", "port": 8990}):
            with self.subTest(endpoint=endpoint):
                api = Seerr()
                api.servers.append({"id": 9, "name": "Sonarr", "isDefault": True} | endpoint)
                with self.assertRaises(RuntimeError):
                    self.run_provisioner(api)
                self.assertEqual(api.writes, [])

    def test_no_settings_writes_when_the_expected_owner_is_missing(self):
        api = Seerr(initialized=False)
        api.owner = {"jellyfinUsername": "Someone Else", "permissions": 2}
        api.main["localLogin"] = True
        with self.assertRaises(RuntimeError):
            self.run_provisioner(api)
        self.assertEqual(api.writes, [])

    def test_local_login_is_preserved_when_media_server_login_is_disabled(self):
        api = Seerr()
        api.main.update(localLogin=True, mediaServerLogin=False)
        with self.assertRaises(RuntimeError):
            self.run_provisioner(api)
        self.assertTrue(api.main["localLogin"])
        self.assertEqual(api.writes, [])

    def test_jellyfin_connection_requires_the_expected_endpoint(self):
        for drift in ({"port": 8097}, {"useSsl": True}, {"urlBase": "/other"}):
            with self.subTest(drift=drift):
                api = Seerr()
                api.jellyfin.update(drift)
                with self.assertRaises(RuntimeError):
                    self.run_provisioner(api)
                self.assertEqual(api.writes, [])

    def test_unsaved_jellyfin_bootstrap_reports_restart_and_retries_when_unconfigured(self):
        api = Seerr(initialized=False)
        api.jellyfin["ip"] = ""
        with self.assertRaisesRegex(RuntimeError, "restart Seerr"):
            self.run_provisioner(api)
        self.assertEqual(api.writes, [])

        # Reloading the persisted, unconfigured settings lets Seerr retry its initial login.
        api.connected = False
        self.run_provisioner(api, fresh=True)
        self.assertTrue(api.initialized)
