from pathlib import Path

from arr_config import SERIES_ROOT
from configure_external_auth import configure_external_auth


if __name__ == "__main__":
    Path(SERIES_ROOT).mkdir(parents=True, exist_ok=True)
    configure_external_auth(Path("/config/config.xml"))
