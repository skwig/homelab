import json
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


SEERR_URL = "http://seerr.arr.svc.cluster.local:5055/api/v1"
JELLYFIN_HOST = "jellyfin.jellyfin.svc.cluster.local"
JELLYFIN_LIBRARY = "Shows"
SONARR_HOST = "sonarr.arr.svc.cluster.local"
SERIES_ROOT = "/downloads/Series"
QUALITY_PROFILE = "HD-1080p"
SERIES_REQUESTER = "skwig"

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


def grant_series_requests(api, key):
    owner = api("GET", "/user/1", key=key)
    if (owner.get("jellyfinUsername") or "").casefold() != "root" or not owner["permissions"] & ADMIN:
        raise RuntimeError("Seerr's root owner is missing its administrator access")

    users = api("GET", "/settings/jellyfin/users", key=key)
    matches = [user for user in users if user["username"].casefold() == SERIES_REQUESTER]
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


def bootstrap(api, seerr_config, sonarr_config, get_password):
    status = api("GET", "/settings/public")
    if status["initialized"]:
        print("Seerr is already initialized")
        return

    if status["mediaServerType"] == 4:  # Seerr's unconfigured server type
        password = get_password()
        if not password:
            raise RuntimeError("The Jellyfin bootstrap password is empty")
        api("POST", "/auth/jellyfin", {
            "username": "root",
            "password": password,
            "hostname": JELLYFIN_HOST,
            "port": 8096,
            "useSsl": False,
            "urlBase": "",
            "serverType": 2,  # Jellyfin
        })
    elif status["mediaServerType"] != 2:
        raise RuntimeError("Seerr is already connected to a different media server type")

    seerr_key = seerr_api_key(seerr_config)
    sonarr_key = ET.parse(sonarr_config).findtext("ApiKey")
    if not sonarr_key:
        raise RuntimeError("The Sonarr API key is missing")

    jellyfin = api("GET", "/settings/jellyfin", key=seerr_key)
    if jellyfin["ip"] != JELLYFIN_HOST:
        raise RuntimeError("Seerr is already connected to a different Jellyfin server")
    api("POST", "/settings/jellyfin", {"externalHostname": "https://jellyfin.skwig.party"}, key=seerr_key)
    libraries = api("POST", "/settings/jellyfin/library/sync", key=seerr_key)
    shows = [library for library in libraries if library["name"] == JELLYFIN_LIBRARY and library["type"] == "show"]
    if len(shows) != 1:
        raise RuntimeError(f"Could not identify one Jellyfin TV library named {JELLYFIN_LIBRARY}")
    for library in libraries:
        enabled = library["id"] == shows[0]["id"]
        if library["enabled"] != enabled:
            library_id = quote(str(library["id"]), safe="")
            api("PUT", f"/settings/jellyfin/library/{library_id}", {"enabled": enabled}, key=seerr_key)

    sonarr = {"hostname": SONARR_HOST, "port": 8989, "apiKey": sonarr_key, "useSsl": False, "baseUrl": ""}
    available = api("POST", "/settings/sonarr/test", sonarr, key=seerr_key)
    profile = next((item for item in available["profiles"] if item["name"] == QUALITY_PROFILE), None)
    if profile is None or not any(folder["path"].rstrip("/") == SERIES_ROOT for folder in available["rootFolders"]):
        raise RuntimeError("Sonarr is missing the HD-1080p profile or Series root folder")

    servers = api("GET", "/settings/sonarr", key=seerr_key)
    if len(servers) > 1 or (servers and servers[0]["hostname"] != SONARR_HOST):
        raise RuntimeError("Unexpected Sonarr connections in uninitialized Seerr")
    settings = {
        "name": "Sonarr",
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
    if servers:
        api("PUT", f'/settings/sonarr/{servers[0]["id"]}', servers[0] | sonarr | settings, key=seerr_key)
    else:
        api("POST", "/settings/sonarr", sonarr | settings, key=seerr_key)

    api("POST", "/settings/main", {"localLogin": False, "defaultPermissions": 0}, key=seerr_key)
    api("POST", "/settings/initialize", key=seerr_key)
    print("Initialized Seerr with the Jellyfin Shows library and Sonarr automatic search")


if __name__ == "__main__":
    try:
        seerr_config = Path("/seerr/settings.json")
        bootstrap(
            request, seerr_config, Path("/sonarr/config.xml"),
            lambda: os.environ["JELLYFIN_ROOT_PASSWORD"],
        )
        grant_series_requests(request, seerr_api_key(seerr_config))
    except RuntimeError as error:
        sys.exit(str(error))
    except (OSError, ET.ParseError, KeyError, ValueError):
        sys.exit("Could not read the Seerr or Sonarr configuration")
