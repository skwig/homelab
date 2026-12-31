import json
import os
import sys
import xml.etree.ElementTree as ET
from functools import partial
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from arr_audio_profiles import configure_audio_profiles, save_resource
from arr_config import (
    JELLYFIN_HOST,
    JELLYFIN_PORT,
    SERIES_ROOT,
    SONARR_CONFIG_PATH,
    SONARR_PROFILE,
    SONARR_URL,
)


def request(base_url, key, method, path, body=None):
    call = Request(
        base_url + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"X-Api-Key": key, "Content-Type": "application/json"},
        method=method,
    )
    try:
        with urlopen(call, timeout=30) as response:
            data = response.read()
    except HTTPError as error:
        raise RuntimeError(f"{method} {base_url}{path}: HTTP {error.code}") from None
    except (URLError, TimeoutError):
        raise RuntimeError(f"{method} {base_url}{path}: connection failed") from None
    return json.loads(data) if data else None


def configure_provider(api, path, name, implementation, contract, settings, **options):
    matches = [item for item in api("GET", path) if item["name"] == name]
    if len(matches) > 1 or (matches and matches[0]["implementation"] != implementation):
        raise RuntimeError(f"Conflicting {name} entries at {path}")
    resource = matches[0] if matches else {
        "name": name,
        "implementation": implementation,
        "configContract": contract,
        "tags": [],
    }

    fields = {field["name"]: field for field in resource.get("fields", [])}
    if matches and all(fields.get(name, {}).get("value") == value for name, value in settings.items()):
        if all(resource.get(name) == value for name, value in options.items()):
            return
    fields.update({name: {"name": name, "value": value} for name, value in settings.items()})
    resource["fields"] = list(fields.values())
    resource.update(options)
    save_resource(api, path, resource)


def configure_sonarr(sonarr, qbit_key, jellyfin_key):
    if not any(root["path"].rstrip("/") == SERIES_ROOT for root in sonarr("GET", "/rootfolder")):
        sonarr("POST", "/rootfolder", {"path": SERIES_ROOT})

    for path, setting in (
        ("/config/mediamanagement", "copyUsingHardlinks"),
        ("/config/downloadclient", "enableCompletedDownloadHandling"),
    ):
        config = sonarr("GET", path)
        if not config[setting]:
            config[setting] = True
            sonarr("PUT", f"{path}/{config['id']}", config)

    configure_provider(
        sonarr, "/downloadclient", "qBittorrent", "QBittorrent", "QBittorrentSettings",
        {
            "host": "qbittorrent.arr.svc.cluster.local",
            "port": 8080,
            "useSsl": False,
            "urlBase": "",
            "apiKey": qbit_key,
            "username": "",
            "password": "",
            "tvCategory": "sonarr",
        },
        enable=True,
    )
    configure_provider(
        sonarr, "/notification", "Jellyfin", "MediaBrowser", "MediaBrowserSettings",
        {
            "host": JELLYFIN_HOST,
            "port": JELLYFIN_PORT,
            "useSsl": False,
            "urlBase": "",
            "apiKey": jellyfin_key,
            "notify": False,
            "updateLibrary": True,
            "mapFrom": SERIES_ROOT,
            "mapTo": "/media/Series",
        },
        onDownload=True, onUpgrade=True,
    )


def main():
    qbit_key = os.environ["QBITTORRENT_API_KEY"].strip()
    jellyfin_key = os.environ["JELLYFIN_API_KEY"].strip()
    if not qbit_key or not jellyfin_key:
        raise RuntimeError("A download client or media server API key is empty")
    key = ET.parse(SONARR_CONFIG_PATH).findtext("ApiKey")
    if not key:
        raise RuntimeError(f"No API key in {SONARR_CONFIG_PATH}")
    sonarr = partial(request, SONARR_URL + "/api/v3", key)
    configure_sonarr(sonarr, qbit_key, jellyfin_key)
    configure_audio_profiles(sonarr, "Sonarr", SONARR_PROFILE)
    print("Sonarr configuration is current")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        sys.exit(str(error))
    except (OSError, ET.ParseError, KeyError, ValueError):
        sys.exit("Could not read the Sonarr configuration, secret or API response")
