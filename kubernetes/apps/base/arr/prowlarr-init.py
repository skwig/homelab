from pathlib import Path

from configure_external_auth import configure_external_auth


if __name__ == "__main__":
    configure_external_auth(Path("/config/config.xml"))
