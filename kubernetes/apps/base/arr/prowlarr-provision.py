import json
import sys
import xml.etree.ElementTree as ET
from functools import partial
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from arr_config import (
    PROWLARR_CONFIG_PATH,
    PROWLARR_URL,
    RADARR_CONFIG_PATH,
    RADARR_URL,
    SONARR_CONFIG_PATH,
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
    # Prowlarr validates enabled providers before saving them.
    if resource_id := resource.get("id"):
        api("PUT", f"{path}/{resource_id}", resource)
    else:
        api("POST", path, resource)


def configure_application(prowlarr, name, url, key):
    path = "/applications"
    matches = [item for item in prowlarr("GET", path) if item["name"] == name]
    if len(matches) > 1 or (matches and matches[0]["implementation"] != name):
        raise RuntimeError(f"Conflicting {name} entries at {path}")
    resource = matches[0] if matches else {
        "name": name,
        "implementation": name,
        "configContract": f"{name}Settings",
        "tags": [],
    }

    settings = {"baseUrl": url, "prowlarrUrl": PROWLARR_URL, "apiKey": key}
    fields = {field["name"]: field.get("value") for field in resource.get("fields", [])}
    masked_key = fields.get("apiKey") == "********"
    if matches and resource.get("syncLevel") == "fullSync" and all(
        fields.get(name) == value for name, value in settings.items() if not (masked_key and name == "apiKey")
    ):
        if not masked_key:
            return
        # Prowlarr interprets the masked field as its saved key.
        try:
            prowlarr("POST", f"{path}/test", resource)
            return
        except RuntimeError:
            pass  # Try the current key; Prowlarr validates it before replacing the old one.
    set_fields(resource, settings)
    resource["syncLevel"] = "fullSync"
    save_provider(prowlarr, path, resource)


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
        if "priority" in entry:
            priority = entry["priority"]
            if type(priority) is not int or not 1 <= priority <= 50:
                raise RuntimeError("An indexer priority must be an integer from 1 to 50")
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
        settings = {"name": entry["name"], "enable": entry["enabled"]}
        if "priority" in entry:
            settings["priority"] = entry["priority"]
        if (
            matches and all(resource.get(name) == value for name, value in settings.items())
            and all(fields[name] == value for name, value in entry["fields"].items())
        ):
            continue
        set_fields(resource, entry["fields"])
        resource.update(settings)
        save_provider(prowlarr, "/indexer", resource)


def main():
    entries = read_indexers(Path("/credentials/indexers.json").read_text())
    sonarr_key = api_key(SONARR_CONFIG_PATH)
    radarr_key = api_key(RADARR_CONFIG_PATH)
    prowlarr = partial(request, PROWLARR_URL + "/api/v1", api_key(PROWLARR_CONFIG_PATH))
    configure_application(prowlarr, "Sonarr", SONARR_URL, sonarr_key)
    configure_application(prowlarr, "Radarr", RADARR_URL, radarr_key)
    configure_indexers(prowlarr, entries)
    print("Prowlarr configuration is current")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        sys.exit(str(error))
    except (OSError, ET.ParseError, KeyError, ValueError):
        sys.exit("Could not read the Prowlarr configuration, secret or API response")
