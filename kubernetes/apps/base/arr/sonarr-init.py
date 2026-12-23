import os
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import NamedTemporaryFile

from arr_config import SERIES_ROOT


def configure_external_auth(path):
    config = ET.parse(path).getroot() if path.exists() else ET.Element("Config")
    if config.tag != "Config":
        raise SystemExit("Unexpected app config XML root")

    method = config.find("AuthenticationMethod")
    if method is None:
        method = ET.SubElement(config, "AuthenticationMethod")
    if method.text == "External":
        return
    method.text = "External"
    with NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temp = Path(output.name)
        try:
            ET.ElementTree(config).write(output, encoding="utf-8")
            output.close()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


if __name__ == "__main__":
    Path(SERIES_ROOT).mkdir(parents=True, exist_ok=True)
    configure_external_auth(Path("/config/config.xml"))
