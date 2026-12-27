"""The offline, explicitly bundled image catalog."""

from functools import lru_cache
import json
from pathlib import Path

ASSETS = Path(__file__).parent / "assets"


@lru_cache(maxsize=1)
def images():
    return json.loads((ASSETS / "library.json").read_text())["images"]


def item(identifier):
    if isinstance(identifier, str):
        for image in images():
            if image["id"] == identifier:
                return image
    raise ValueError("Unknown library image. Use nelko-bridge library to list available IDs.")


def public_images():
    return [{"id": image["id"], "name": image["name"], "category": image["category"],
             "keywords": image["keywords"], "src": "/assets/" + image["filename"]}
            for image in images()]


def asset_names():
    return {image["filename"] for image in images()} | {"NOTICE.txt", "OPENMOJI-LICENSE.txt", "library.json"}
