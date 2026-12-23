from pathlib import Path


SONARR_HOST = "sonarr.arr.svc.cluster.local"
SONARR_PORT = 8989
SONARR_URL = f"http://{SONARR_HOST}:{SONARR_PORT}"
SONARR_CONFIG_PATH = Path("/sonarr/config.xml")
SONARR_PROFILE = "HD-1080p"

RADARR_HOST = "radarr.arr.svc.cluster.local"
RADARR_PORT = 7878
RADARR_URL = f"http://{RADARR_HOST}:{RADARR_PORT}"
RADARR_CONFIG_PATH = Path("/radarr/config.xml")
RADARR_PROFILE = "HD-1080p"

PROWLARR_HOST = "prowlarr.arr.svc.cluster.local"
PROWLARR_PORT = 9696
PROWLARR_URL = f"http://{PROWLARR_HOST}:{PROWLARR_PORT}"
PROWLARR_CONFIG_PATH = Path("/prowlarr/config.xml")

JELLYFIN_HOST = "jellyfin.jellyfin.svc.cluster.local"
JELLYFIN_PORT = 8096
SERIES_ROOT = "/downloads/Series"
MOVIES_ROOT = "/downloads/Movies"

# Homelab preferences
JELLYFIN_OWNER = "root"
SERIES_REQUESTER = "skwig"
AUDIO_PROFILE_LANGUAGES = {"SK": "Slovak", "CZ": "Czech"}
