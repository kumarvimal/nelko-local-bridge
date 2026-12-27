"""User-writable configuration, independent of the installed package location."""

import os
from pathlib import Path
import sys

DEFAULT_PORT = 8765


def state_path(path=None):
    if path is not None:
        return Path(path).expanduser().absolute()
    if sys.platform == "darwin":
        directory = Path.home() / "Library/Application Support"
    else:
        directory = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
    return directory / "nelko-local-bridge/state.json"
