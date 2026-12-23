import json
import xml.etree.ElementTree as ET
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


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
