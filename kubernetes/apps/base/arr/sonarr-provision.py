import os
import sys
import xml.etree.ElementTree as ET
from functools import partial

from arr_config import JELLYFIN_HOST, JELLYFIN_PORT, SERIES_ROOT, SONARR_CONFIG_PATH, SONARR_PROFILE, SONARR_URL
from servarr import api_key, configure_provider, request, save_provider


AUDIO_PROFILE_LANGUAGES = {"SK": "Slovak", "CZ": "Czech"}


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


def matching_audio_format(resource, condition):
    if not resource or resource["includeCustomFormatWhenRenaming"] or len(resource["specifications"]) != 1:
        return False
    saved = resource["specifications"][0]
    return (
        all(saved[key] == value for key, value in condition.items() if key != "fields")
        and {field["name"]: field["value"] for field in saved["fields"]}
        == {field["name"]: field["value"] for field in condition["fields"]}
    )


def configure_audio_profiles(sonarr):
    if not AUDIO_PROFILE_LANGUAGES:
        return
    languages = {language["name"]: language["id"] for language in sonarr("GET", "/language")}
    profiles = {profile["name"]: profile for profile in sonarr("GET", "/qualityprofile")}
    base = profiles.get(SONARR_PROFILE)
    if base is None or not set(AUDIO_PROFILE_LANGUAGES.values()) <= languages.keys():
        raise RuntimeError(f"Sonarr is missing {SONARR_PROFILE} or a configured audio language")

    formats = {item["name"]: item for item in sonarr("GET", "/customformat")}
    for label, language in AUDIO_PROFILE_LANGUAGES.items():
        name = f"{label} Audio"
        condition = {
            "name": language,
            "implementation": "LanguageSpecification",
            "negate": False,
            "required": True,
            "fields": [
                {"name": "value", "value": languages[language]},
                {"name": "exceptLanguage", "value": False},
            ],
        }
        existing = formats.get(name)
        if not matching_audio_format(existing, condition):
            resource = (existing or {}) | {
                "name": name,
                "includeCustomFormatWhenRenaming": False,
                "specifications": [condition],
            }
            save_provider(sonarr, "/customformat", resource)

    # Sonarr requires every custom format to appear in each profile.
    formats = sonarr("GET", "/customformat")
    for label in AUDIO_PROFILE_LANGUAGES:
        audio_format = f"{label} Audio"
        name = f"{SONARR_PROFILE} ({label})"
        settings = {key: value for key, value in base.items() if key not in {"id", "formatItems"}}
        settings.update(name=name, minFormatScore=100, cutoffFormatScore=100)
        scores = [
            {"format": item["id"], "name": item["name"], "score": 100 if item["name"] == audio_format else 0}
            for item in formats
        ]
        existing = profiles.get(name)
        if existing and all(existing.get(key) == value for key, value in settings.items()) and (
            {item["format"]: item["score"] for item in existing["formatItems"]}
            == {item["format"]: item["score"] for item in scores}
        ):
            continue
        resource = (existing or {}) | settings | {"formatItems": scores}
        save_provider(sonarr, "/qualityprofile", resource)


def main():
    qbit_key = os.environ["QBITTORRENT_API_KEY"].strip()
    jellyfin_key = os.environ["JELLYFIN_API_KEY"].strip()
    if not qbit_key or not jellyfin_key:
        raise RuntimeError("A download client or media server API key is empty")
    sonarr = partial(request, SONARR_URL + "/api/v3", api_key(SONARR_CONFIG_PATH))
    configure_sonarr(sonarr, qbit_key, jellyfin_key)
    configure_audio_profiles(sonarr)
    print("Sonarr configuration is current")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        sys.exit(str(error))
    except (OSError, ET.ParseError, KeyError, ValueError):
        sys.exit("Could not read the Sonarr configuration, secret or API response")
