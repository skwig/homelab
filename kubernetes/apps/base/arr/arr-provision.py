import json
import os
import sys
import xml.etree.ElementTree as ET
from functools import partial
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


SONARR_URL = "http://sonarr.arr.svc.cluster.local:8989"
PROWLARR_URL = "http://prowlarr.arr.svc.cluster.local:9696"
SERIES_ROOT = "/downloads/Series"
AUDIO_PROFILE_LANGUAGES = {"SK": "Slovak", "CZ": "Czech"}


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


def api_key(path):
    value = ET.parse(path).findtext("ApiKey")
    if not value:
        raise RuntimeError(f"No API key in {path}")
    return value


def set_fields(resource, settings):
    fields = {field["name"]: field for field in resource.get("fields", [])}
    fields.update({name: {"name": name, "value": value} for name, value in settings.items()})
    resource["fields"] = list(fields.values())


def save_provider(api, path, resource):
    # The apps validate enabled providers before saving them.
    if resource_id := resource.get("id"):
        api("PUT", f"{path}/{resource_id}", resource)
    else:
        api("POST", path, resource)


def configure_provider(api, path, name, implementation, contract, settings, *, check_saved_key=False, **options):
    matches = [item for item in api("GET", path) if item["name"] == name]
    if len(matches) > 1 or (matches and matches[0]["implementation"] != implementation):
        raise RuntimeError(f"Conflicting {name} entries at {path}")
    resource = matches[0] if matches else {
        "name": name,
        "implementation": implementation,
        "configContract": contract,
        "tags": [],
    }

    fields = {field["name"]: field.get("value") for field in resource.get("fields", [])}
    masked_key = check_saved_key and fields.get("apiKey") == "********"
    compared_settings = {key: value for key, value in settings.items() if not (masked_key and key == "apiKey")}
    if matches and all(fields.get(key) == value for key, value in compared_settings.items()):
        if all(resource.get(key) == value for key, value in options.items()):
            if not masked_key:
                return
            # Prowlarr interprets the masked field as its saved key.
            try:
                api("POST", f"{path}/test", resource)
                return
            except RuntimeError:
                pass  # Try the current key; Prowlarr validates it before replacing the old one.
    set_fields(resource, settings)
    resource.update(options)
    save_provider(api, path, resource)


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
            "host": "jellyfin.jellyfin.svc.cluster.local",
            "port": 8096,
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
    base = profiles.get("HD-1080p")
    if base is None or not set(AUDIO_PROFILE_LANGUAGES.values()) <= languages.keys():
        raise RuntimeError("Sonarr is missing HD-1080p or a configured audio language")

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
        name = f"HD-1080p ({label})"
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


def read_indexers(raw):
    document = json.loads(raw)
    if not isinstance(document, dict) or not isinstance(document.get("indexers"), list):
        raise RuntimeError("The indexer secret must contain an indexers array")
    entries = document["indexers"]
    names = set()
    selectors = set()
    for entry in entries:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("name"), str)
            or not entry["name"].strip()
            or not isinstance(entry.get("enabled"), bool)
            or not isinstance(entry.get("fields"), dict)
            or "definitionFile" in entry["fields"]
        ):
            raise RuntimeError("An indexer entry has missing or invalid fields")
        selector_keys = entry.keys() & {"definition", "implementation"}
        if len(selector_keys) != 1:
            raise RuntimeError("An indexer entry must set exactly one of definition or implementation")
        key, = selector_keys
        value = entry[key]
        if not isinstance(value, str) or not value.strip():
            raise RuntimeError("An indexer selector must be a non-empty string")
        selector = (key, value)
        name = entry["name"].casefold()
        if name in names or selector in selectors:
            raise RuntimeError("The indexer secret contains duplicate names or selectors")
        names.add(name)
        selectors.add(selector)
    return entries


def indexer_selector(resource):
    definition = next(
        (field.get("value") for field in resource.get("fields") or [] if field["name"] == "definitionFile"),
        None,
    )
    if definition is not None:
        return "definition", definition
    return "implementation", resource.get("implementation")


def configure_indexers(prowlarr, entries):
    current = prowlarr("GET", "/indexer")
    schemas = None
    profile_id = None
    for position, entry in enumerate(entries, start=1):
        key = "definition" if "definition" in entry else "implementation"
        selector = (key, entry[key])
        same_provider = [item for item in current if indexer_selector(item) == selector]
        matches = [item for item in same_provider if item["name"].casefold() == entry["name"].casefold()]
        if len(matches) > 1 or any(
            item["name"].casefold() == entry["name"].casefold() and item not in matches
            for item in current
        ) or (same_provider and not matches):
            raise RuntimeError(f"Conflicting indexer at entry {position}")
        if matches:
            resource = matches[0]
        else:
            if schemas is None:
                schemas = prowlarr("GET", "/indexer/schema")
            resource = next(
                (item for item in schemas if indexer_selector(item) == selector),
                None,
            )
            if resource is None:
                raise RuntimeError(f"Unknown indexer {key} at entry {position}")
            if profile_id is None:
                profile_id = next(
                    (profile["id"] for profile in prowlarr("GET", "/appprofile") if profile["name"] == "Standard"),
                    None,
                )
                if profile_id is None:
                    raise RuntimeError("Prowlarr's Standard app profile is missing")
            resource["appProfileId"] = profile_id

        fields = {field["name"]: field.get("value") for field in resource["fields"]}
        if not entry["fields"].keys() <= fields.keys():
            raise RuntimeError(f"Unknown indexer settings at entry {position}")
        if (
            matches and resource["name"] == entry["name"] and resource["enable"] == entry["enabled"]
            and all(fields[name] == value for name, value in entry["fields"].items())
        ):
            continue
        set_fields(resource, entry["fields"])
        resource.update(name=entry["name"], enable=entry["enabled"])
        save_provider(prowlarr, "/indexer", resource)


def main():
    entries = read_indexers(Path("/credentials/indexers.json").read_text())
    qbit_key = os.environ["QBITTORRENT_API_KEY"].strip()
    jellyfin_key = os.environ["JELLYFIN_API_KEY"].strip()
    if not qbit_key or not jellyfin_key:
        raise RuntimeError("A download client or media server API key is empty")
    sonarr_key = api_key("/sonarr/config.xml")
    sonarr = partial(request, SONARR_URL + "/api/v3", sonarr_key)
    prowlarr = partial(request, PROWLARR_URL + "/api/v1", api_key("/prowlarr/config.xml"))

    configure_sonarr(sonarr, qbit_key, jellyfin_key)
    configure_provider(
        prowlarr, "/applications", "Sonarr", "Sonarr", "SonarrSettings",
        {"baseUrl": SONARR_URL, "prowlarrUrl": PROWLARR_URL, "apiKey": sonarr_key},
        syncLevel="fullSync", check_saved_key=True,
    )
    configure_indexers(prowlarr, entries)
    configure_audio_profiles(sonarr)
    print("Sonarr and Prowlarr configuration is current")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        sys.exit(str(error))
    except (OSError, ET.ParseError, KeyError, ValueError):
        sys.exit("Could not read the app configuration, secret or API response")
