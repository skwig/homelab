import json
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from arr_config import (
    JELLYFIN_HOST,
    JELLYFIN_OWNER,
    JELLYFIN_PORT,
    SERIES_REQUESTER,
    SERIES_ROOT,
    SONARR_CONFIG_PATH,
    SONARR_HOST,
    SONARR_PORT,
    SONARR_PROFILE,
)


SEERR_URL = "http://seerr.arr.svc.cluster.local:5055/api/v1"
JELLYFIN_PUBLIC_URL = "https://jellyfin.skwig.party"
JELLYFIN_LIBRARY = "Shows"
JELLYFIN_TRANSPORT = {"port": JELLYFIN_PORT, "useSsl": False, "urlBase": ""}
SONARR_NAME = "Sonarr"

# Seerr's permission flags.
ADMIN = 2
AUTO_APPROVE_SERIES = 512
REQUEST_SERIES = 524288


def request(method, path, body=None, key=None):
    headers = {"Content-Type": "application/json"}
    if key is not None:
        headers["X-API-Key"] = key
    call = Request(
        SEERR_URL + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers=headers,
        method=method,
    )
    try:
        with urlopen(call, timeout=30) as response:
            data = response.read()
    except HTTPError as error:
        raise RuntimeError(f"Seerr {method} {path}: HTTP {error.code}") from None
    except (URLError, TimeoutError):
        raise RuntimeError("Could not reach Seerr") from None
    return json.loads(data) if data else None


def seerr_api_key(config):
    key = json.loads(config.read_text())["main"]["apiKey"]
    if not key:
        raise RuntimeError("The Seerr API key is missing")
    return key


def check_owner(api, key):
    owner = api("GET", "/user/1", key=key)
    username = (owner.get("jellyfinUsername") or "").casefold()
    if username != JELLYFIN_OWNER.casefold() or not owner["permissions"] & ADMIN:
        raise RuntimeError("Seerr's configured owner is missing its administrator access")


def grant_series_requests(api, key):
    users = api("GET", "/settings/jellyfin/users", key=key)
    requester_name = SERIES_REQUESTER.casefold()
    matches = [user for user in users if user["username"].casefold() == requester_name]
    if len(matches) != 1:
        raise RuntimeError("Could not identify the configured Jellyfin requester")

    jellyfin_id = matches[0]["id"]
    search = f"/user?q={quote(SERIES_REQUESTER, safe='')}"
    imported = api("GET", search, key=key)["results"]
    requester = next((user for user in imported if user.get("jellyfinUserId") == jellyfin_id), None)
    if requester is None:
        api("POST", "/user/import-from-jellyfin", {"jellyfinUserIds": [jellyfin_id]}, key=key)
        imported = api("GET", search, key=key)["results"]
        requester = next((user for user in imported if user.get("jellyfinUserId") == jellyfin_id), None)
    if requester is None or requester["id"] == 1:
        raise RuntimeError("Could not resolve the imported requester without changing the owner")

    permissions = REQUEST_SERIES | AUTO_APPROVE_SERIES
    if requester["permissions"] != permissions:
        api("POST", f'/user/{requester["id"]}/settings/permissions', {"permissions": permissions}, key=key)
    print("Series request permissions are current")


def configure_jellyfin(api, key, jellyfin):
    if jellyfin.get("externalHostname") != JELLYFIN_PUBLIC_URL:
        api("POST", "/settings/jellyfin", {"externalHostname": JELLYFIN_PUBLIC_URL}, key=key)

    libraries = api("GET", "/settings/jellyfin/library", key=key)
    if not any(library["name"] == JELLYFIN_LIBRARY and library["type"] == "show" for library in libraries):
        libraries = api("POST", "/settings/jellyfin/library/sync", key=key)
    shows = [library for library in libraries if library["name"] == JELLYFIN_LIBRARY and library["type"] == "show"]
    if len(shows) != 1:
        raise RuntimeError(f"Could not identify one Jellyfin TV library named {JELLYFIN_LIBRARY}")
    for library in libraries:
        enabled = library["id"] == shows[0]["id"]
        if library["enabled"] != enabled:
            library_id = quote(str(library["id"]), safe="")
            api("PUT", f"/settings/jellyfin/library/{library_id}", {"enabled": enabled}, key=key)


def configure_sonarr(api, seerr_key, sonarr_key):
    endpoint = {"hostname": SONARR_HOST, "port": SONARR_PORT, "useSsl": False, "baseUrl": ""}
    sonarr = endpoint | {"apiKey": sonarr_key}
    available = api("POST", "/settings/sonarr/test", sonarr, key=seerr_key)
    profile = next((item for item in available["profiles"] if item["name"] == SONARR_PROFILE), None)
    if profile is None or not any(folder["path"].rstrip("/") == SERIES_ROOT for folder in available["rootFolders"]):
        raise RuntimeError(f"Sonarr is missing the {SONARR_PROFILE} profile or {SERIES_ROOT} root folder")

    servers = [server for server in api("GET", "/settings/sonarr", key=seerr_key) if not server.get("is4k")]
    matches = [
        server for server in servers
        if all(server.get(name) == value for name, value in endpoint.items())
    ]
    if len(matches) > 1 or any(
        server not in matches and (server.get("isDefault") or server.get("name") == SONARR_NAME)
        for server in servers
    ):
        raise RuntimeError("Conflicting Sonarr connections in Seerr")
    settings = sonarr | {
        "name": SONARR_NAME,
        "isDefault": True,
        "is4k": False,
        "activeProfileId": profile["id"],
        "activeProfileName": profile["name"],
        "activeDirectory": SERIES_ROOT,
        "syncEnabled": True,
        "preventSearch": False,
        "tagRequests": False,
        "tags": [],
        "overrideRule": [],
        "seriesType": "standard",
        "animeSeriesType": "anime",
        "enableSeasonFolders": True,
        "monitorNewItems": "all",
    }
    if not matches:
        api("POST", "/settings/sonarr", settings, key=seerr_key)
    elif any(matches[0].get(name) != value for name, value in settings.items()):
        saved = matches[0]
        api("PUT", f'/settings/sonarr/{saved["id"]}', saved | settings, key=seerr_key)


def provision(api, seerr_config, sonarr_config, get_password):
    status = api("GET", "/settings/public")
    sonarr_key = ET.parse(sonarr_config).findtext("ApiKey")
    if not sonarr_key:
        raise RuntimeError(f"No API key in {sonarr_config}")
    if not status["initialized"] and status["mediaServerType"] == 4:  # Unconfigured
        password = get_password()
        if not password:
            raise RuntimeError("The Jellyfin bootstrap password is empty")
        api("POST", "/auth/jellyfin", {
            "username": JELLYFIN_OWNER,
            "password": password,
            "hostname": JELLYFIN_HOST,
            **JELLYFIN_TRANSPORT,
            "serverType": 2,  # Jellyfin
        })
    elif status["mediaServerType"] != 2:
        raise RuntimeError("Seerr is already connected to a different media server type")

    key = seerr_api_key(seerr_config)
    jellyfin = api("GET", "/settings/jellyfin", key=key)
    if not status["initialized"] and not jellyfin.get("ip"):
        raise RuntimeError("Seerr did not save its Jellyfin connection; restart Seerr to retry initial login")
    if jellyfin.get("ip") != JELLYFIN_HOST or any(
        jellyfin.get(name) != value for name, value in JELLYFIN_TRANSPORT.items()
    ):
        raise RuntimeError("Seerr is already connected to a different Jellyfin server")

    check_owner(api, key)
    main = api("GET", "/settings/main", key=key)
    if main.get("mediaServerLogin") is False:
        raise RuntimeError("Seerr's media server login is disabled; cannot safely disable local login")

    configure_sonarr(api, key, sonarr_key)
    configure_jellyfin(api, key, jellyfin)

    desired = {"localLogin": False, "defaultPermissions": 0}
    if any(main.get(name) != value for name, value in desired.items()):
        api("POST", "/settings/main", desired, key=key)
    if not status["initialized"]:
        api("POST", "/settings/initialize", key=key)
        print("Initialized Seerr")
    grant_series_requests(api, key)
    print("Seerr configuration is current")


if __name__ == "__main__":
    try:
        provision(
            request, Path("/seerr/settings.json"), SONARR_CONFIG_PATH,
            lambda: os.environ.get("JELLYFIN_ROOT_PASSWORD", ""),
        )
    except RuntimeError as error:
        sys.exit(str(error))
    except (OSError, ET.ParseError, KeyError, ValueError):
        sys.exit("Could not read the Seerr or Sonarr configuration")
