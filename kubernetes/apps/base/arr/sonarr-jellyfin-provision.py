import json
import os
import sys
import xml.etree.ElementTree as ET
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def sonarr_request(base_url, api_key, method, path="", body=None):
    request = Request(
        f"{base_url}/api/v3/notification{path}",
        data=json.dumps(body).encode() if body is not None else None,
        headers={"X-Api-Key": api_key, "Content-Type": "application/json"},
        method=method,
    )
    try:
        with urlopen(request, timeout=15) as response:
            data = response.read()
    except HTTPError as error:
        raise RuntimeError(f"Sonarr {method} notification{path}: HTTP {error.code}") from None
    except (URLError, TimeoutError):
        raise RuntimeError(f"Sonarr {method} notification{path}: connection failed") from None
    return json.loads(data) if data else None


def configure_connection(base_url, sonarr_key, jellyfin_host, jellyfin_key):
    connections = sonarr_request(base_url, sonarr_key, "GET")
    connection = next((item for item in connections if item["name"] == "Jellyfin"), None)
    if connection is not None and connection["implementation"] != "MediaBrowser":
        raise RuntimeError("The name Jellyfin is already used by another Sonarr connection")

    if connection is None:
        schema = sonarr_request(base_url, sonarr_key, "GET", "/schema")
        connection = next((item for item in schema if item["implementation"] == "MediaBrowser"), None)
        if connection is None:
            raise RuntimeError("Sonarr did not advertise its Emby/Jellyfin connection")
        connection["name"] = "Jellyfin"

    settings = {
        "host": jellyfin_host,
        "port": 8096,
        "useSsl": False,
        "urlBase": "",
        "apiKey": jellyfin_key,
        "notify": False,
        "updateLibrary": True,
        "mapFrom": "/downloads/Series",
        "mapTo": "/media/Series",
    }
    fields = {field["name"]: field for field in connection["fields"]}
    for name, value in settings.items():
        fields[name]["value"] = value
    connection.update(onDownload=True, onUpgrade=True)

    # Sonarr masks API keys on GET and validates changed settings before saving.
    if connection_id := connection.get("id"):
        sonarr_request(base_url, sonarr_key, "PUT", f"/{connection_id}", connection)
    else:
        sonarr_request(base_url, sonarr_key, "POST", body=connection)
    print("Sonarr's Jellyfin connection is current")


def main():
    sonarr_key = ET.parse(sys.argv[1]).findtext("ApiKey")
    jellyfin_key = os.environ["JELLYFIN_API_KEY"].strip()
    if not sonarr_key or not jellyfin_key:
        raise RuntimeError("The Sonarr or Jellyfin API key is empty")
    configure_connection(
        os.environ["SONARR_URL"].rstrip("/"),
        sonarr_key,
        os.environ["JELLYFIN_HOST"],
        jellyfin_key,
    )


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        sys.exit(str(error))
    except (OSError, ET.ParseError, KeyError, ValueError):
        sys.exit("Could not read the Sonarr configuration or reconcile the Jellyfin connection")
