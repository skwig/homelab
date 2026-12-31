import json
import os
import sys
import xml.etree.ElementTree as ET
from functools import partial
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from arr_audio_profiles import configure_audio_profiles
from arr_config import JELLYFIN_HOST, JELLYFIN_PORT, MOVIES_ROOT, RADARR_CONFIG_PATH, RADARR_PROFILE, RADARR_URL


def request(key, method, path, body=None):
    call = Request(
        RADARR_URL + "/api/v3" + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"X-Api-Key": key, "Content-Type": "application/json"},
        method=method,
    )
    try:
        with urlopen(call, timeout=30) as response:
            data = response.read()
    except HTTPError as error:
        raise RuntimeError(f"Radarr {method} {path}: HTTP {error.code}") from None
    except (URLError, TimeoutError):
        raise RuntimeError(f"Radarr {method} {path}: connection failed") from None
    return json.loads(data) if data else None


def configure_provider(api, path, name, implementation, contract, settings, **options):
    matches = [item for item in api("GET", path) if item["name"] == name]
    if len(matches) > 1 or (matches and matches[0]["implementation"] != implementation):
        raise RuntimeError(f"Conflicting {name} entries at {path}")
    if matches:
        resource = matches[0]
    else:
        template = next((
            item for item in api("GET", f"{path}/schema")
            if item["implementation"] == implementation and item["configContract"] == contract
        ), None)
        if template is None:
            raise RuntimeError(f"Radarr does not provide the {name} schema at {path}")
        resource = template | {"name": name}

    fields = {field["name"]: field for field in resource.get("fields", [])}
    masked_key = fields.get("apiKey", {}).get("value") == "********"
    if matches and all(resource.get(key) == value for key, value in options.items()) and all(
        fields.get(key, {}).get("value") == value
        for key, value in settings.items() if not (masked_key and key == "apiKey")
    ):
        if not masked_key:
            return
        # The test endpoint uses the saved secret when the field is masked.
        try:
            api("POST", f"{path}/test", resource)
            return
        except RuntimeError:
            pass  # Try the current key if the saved one no longer works.
    fields.update({key: {"name": key, "value": value} for key, value in settings.items()})
    resource["fields"] = list(fields.values())
    resource.update(options)
    if matches:
        api("PUT", f"{path}/{resource['id']}", resource)
    else:
        api("POST", path, resource)


def configure_radarr(radarr, qbit_key, jellyfin_key):
    if not any(root["path"].rstrip("/") == MOVIES_ROOT for root in radarr("GET", "/rootfolder")):
        radarr("POST", "/rootfolder", {"path": MOVIES_ROOT})

    for path, setting in (
        ("/config/mediamanagement", "copyUsingHardlinks"),
        ("/config/downloadclient", "enableCompletedDownloadHandling"),
    ):
        config = radarr("GET", path)
        if not config[setting]:
            config[setting] = True
            radarr("PUT", f"{path}/{config['id']}", config)

    configure_provider(
        radarr, "/downloadclient", "qBittorrent", "QBittorrent", "QBittorrentSettings",
        {
            "host": "qbittorrent.arr.svc.cluster.local",
            "port": 8080,
            "useSsl": False,
            "urlBase": "",
            "apiKey": qbit_key,
            "username": "",
            "password": "",
            "movieCategory": "radarr",
        },
        enable=True,
    )
    configure_provider(
        radarr, "/notification", "Jellyfin", "MediaBrowser", "MediaBrowserSettings",
        {
            "host": JELLYFIN_HOST,
            "port": JELLYFIN_PORT,
            "useSsl": False,
            "urlBase": "",
            "apiKey": jellyfin_key,
            "notify": False,
            "updateLibrary": True,
            "mapFrom": MOVIES_ROOT,
            "mapTo": "/media/Movies",
        },
        onDownload=True, onUpgrade=True,
    )


def main():
    qbit_key = os.environ["QBITTORRENT_API_KEY"].strip()
    jellyfin_key = os.environ["JELLYFIN_API_KEY"].strip()
    if not qbit_key or not jellyfin_key:
        raise RuntimeError("A download client or media server API key is empty")
    key = ET.parse(RADARR_CONFIG_PATH).findtext("ApiKey")
    if not key:
        raise RuntimeError(f"No API key in {RADARR_CONFIG_PATH}")
    radarr = partial(request, key)
    configure_radarr(radarr, qbit_key, jellyfin_key)
    configure_audio_profiles(radarr, "Radarr", RADARR_PROFILE, allow_any_language=True)
    print("Radarr configuration is current")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        sys.exit(str(error))
    except (OSError, ET.ParseError, KeyError, ValueError):
        sys.exit("Could not read the Radarr configuration, secret or API response")
