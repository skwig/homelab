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
    MOVIES_ROOT,
    RADARR_CONFIG_PATH,
    RADARR_HOST,
    RADARR_PORT,
    RADARR_PROFILE,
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

# Seerr's permission flags.
ADMIN = 2
AUTO_APPROVE_MOVIE = 256
AUTO_APPROVE_SERIES = 512
REQUEST_ADVANCED = 8192
REQUEST_MOVIE = 262144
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


def grant_requests(api, key):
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

    permissions = REQUEST_SERIES | AUTO_APPROVE_SERIES | REQUEST_MOVIE | AUTO_APPROVE_MOVIE | REQUEST_ADVANCED
    if requester["permissions"] != permissions:
        api("POST", f'/user/{requester["id"]}/settings/permissions', {"permissions": permissions}, key=key)
    print("Movie and series request permissions are current")


def selected_libraries(libraries):
    shows = [library for library in libraries if library["name"] == JELLYFIN_LIBRARY and library["type"] == "show"]
    movies = [library for library in libraries if library["type"] == "movie"]
    return shows, movies


def discover_jellyfin_libraries(key):
    call = Request(
        f"http://{JELLYFIN_HOST}:{JELLYFIN_PORT}/Library/MediaFolders",
        headers={
            "Authorization": 'MediaBrowser Client="ARR", Device="ARR", '
            f'DeviceId="arr-provision", Version="1", Token="{key}"',
        },
    )
    try:
        with urlopen(call, timeout=30) as response:
            folders = json.load(response)["Items"]
    except HTTPError as error:
        raise RuntimeError(f"Could not list Jellyfin libraries: HTTP {error.code}") from None
    except (URLError, TimeoutError):
        raise RuntimeError("Could not reach Jellyfin to list its libraries") from None

    excluded = {"music", "books", "musicvideos", "homevideos", "boxsets"}
    return [
        {
            "id": folder["Id"],
            "name": folder["Name"],
            "type": "movie" if folder.get("CollectionType") == "movies" else "show",
        }
        for folder in folders
        if folder["Type"] == "CollectionFolder" and folder.get("CollectionType") not in excluded
    ]


def configure_jellyfin(api, key, jellyfin):
    cached = api("GET", "/settings/jellyfin/library", key=key)
    libraries = cached
    shows, movies = selected_libraries(libraries)
    refresh = not shows or not movies
    if refresh:
        # Seerr's sync endpoint writes its replacement list before it can be checked.
        libraries = discover_jellyfin_libraries(jellyfin["apiKey"])
        shows, movies = selected_libraries(libraries)
    if len(shows) != 1:
        raise RuntimeError(f"Could not identify one Jellyfin TV library named {JELLYFIN_LIBRARY}")
    if len(movies) != 1:
        raise RuntimeError("Could not identify a unique Jellyfin movie library")
    enabled_ids = {shows[0]["id"], movies[0]["id"]}

    settings = {}
    if jellyfin.get("externalHostname") != JELLYFIN_PUBLIC_URL:
        settings["externalHostname"] = JELLYFIN_PUBLIC_URL
    if refresh:
        existing = {library["id"]: library for library in cached}
        settings["libraries"] = [
            existing.get(library["id"], {}) | library | {"enabled": library["id"] in enabled_ids}
            for library in libraries
        ]
    if settings:
        api("POST", "/settings/jellyfin", settings, key=key)
    if refresh:
        return

    for library in libraries:
        enabled = library["id"] in enabled_ids
        if library["enabled"] != enabled:
            library_id = quote(str(library["id"]), safe="")
            api("PUT", f"/settings/jellyfin/library/{library_id}", {"enabled": enabled}, key=key)


def configure_server(api, seerr_key, name, host, port, *, api_key, profile_name, directory, **options):
    path = f"/settings/{name.lower()}"
    endpoint = {"hostname": host, "port": port, "useSsl": False, "baseUrl": ""}
    connection = endpoint | {"apiKey": api_key}
    available = api("POST", f"{path}/test", connection, key=seerr_key)
    profile = next((item for item in available["profiles"] if item["name"] == profile_name), None)
    if profile is None or not any(folder["path"].rstrip("/") == directory for folder in available["rootFolders"]):
        raise RuntimeError(f"{name} is missing the {profile_name} profile or {directory} root folder")

    servers = [server for server in api("GET", path, key=seerr_key) if not server.get("is4k")]
    matches = [
        server for server in servers
        if all(server.get(name) == value for name, value in endpoint.items())
    ]
    if len(matches) > 1 or any(
        server not in matches and (server.get("isDefault") or server.get("name") == name)
        for server in servers
    ):
        raise RuntimeError(f"Conflicting {name} connections in Seerr")
    settings = connection | {
        "name": name,
        "isDefault": True,
        "is4k": False,
        "activeProfileId": profile["id"],
        "activeProfileName": profile["name"],
        "activeDirectory": directory,
        "syncEnabled": True,
        "preventSearch": False,
        "tagRequests": False,
        "tags": [],
        "overrideRule": [],
    } | options
    if not matches:
        api("POST", path, settings, key=seerr_key)
    elif any(matches[0].get(name) != value for name, value in settings.items()):
        saved = matches[0]
        api("PUT", f'{path}/{saved["id"]}', saved | settings, key=seerr_key)


def servarr_api_key(path):
    key = ET.parse(path).findtext("ApiKey")
    if not key:
        raise RuntimeError(f"No API key in {path}")
    return key


def provision(api, seerr_config, sonarr_config, radarr_config, get_password):
    status = api("GET", "/settings/public")
    sonarr_key = servarr_api_key(sonarr_config)
    radarr_key = servarr_api_key(radarr_config)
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

    configure_server(
        api, key, "Sonarr", SONARR_HOST, SONARR_PORT,
        api_key=sonarr_key, profile_name=SONARR_PROFILE, directory=SERIES_ROOT,
        seriesType="standard", animeSeriesType="anime", enableSeasonFolders=True, monitorNewItems="all",
    )
    configure_server(
        api, key, "Radarr", RADARR_HOST, RADARR_PORT,
        api_key=radarr_key, profile_name=RADARR_PROFILE, directory=MOVIES_ROOT,
        minimumAvailability="released",
    )
    configure_jellyfin(api, key, jellyfin)

    desired = {"localLogin": False, "defaultPermissions": 0}
    if any(main.get(name) != value for name, value in desired.items()):
        api("POST", "/settings/main", desired, key=key)
    if not status["initialized"]:
        api("POST", "/settings/initialize", key=key)
        print("Initialized Seerr")
    grant_requests(api, key)
    print("Seerr configuration is current")


if __name__ == "__main__":
    try:
        provision(
            request, Path("/seerr/settings.json"), SONARR_CONFIG_PATH, RADARR_CONFIG_PATH,
            lambda: os.environ.get("JELLYFIN_ROOT_PASSWORD", ""),
        )
    except RuntimeError as error:
        sys.exit(str(error))
    except (OSError, ET.ParseError, KeyError, ValueError):
        sys.exit("Could not read the Seerr, Sonarr, or Radarr configuration")
