import json
import sys
import xml.etree.ElementTree as ET
from functools import partial
from pathlib import Path

from arr_config import PROWLARR_CONFIG_PATH, PROWLARR_URL, SONARR_CONFIG_PATH, SONARR_URL
from servarr import api_key, configure_provider, request, save_provider, set_fields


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
    sonarr_key = api_key(SONARR_CONFIG_PATH)
    prowlarr = partial(request, PROWLARR_URL + "/api/v1", api_key(PROWLARR_CONFIG_PATH))
    configure_provider(
        prowlarr, "/applications", "Sonarr", "Sonarr", "SonarrSettings",
        {"baseUrl": SONARR_URL, "prowlarrUrl": PROWLARR_URL, "apiKey": sonarr_key},
        syncLevel="fullSync", check_saved_key=True,
    )
    configure_indexers(prowlarr, entries)
    print("Prowlarr configuration is current")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        sys.exit(str(error))
    except (OSError, ET.ParseError, KeyError, ValueError):
        sys.exit("Could not read the Prowlarr configuration, secret or API response")
