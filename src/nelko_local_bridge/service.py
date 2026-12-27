"""Linux user service management for the installed Python application."""

import getpass
import json
import os
from pathlib import Path
import subprocess
import sys

from .config import DEFAULT_PORT, state_path
from .errors import BridgeError

NAME = "nelko-local-bridge.service"


def require_linux():
    if not sys.platform.startswith("linux"):
        raise BridgeError("Service commands require Linux with systemd. On macOS use: nelko-bridge start")


def run(args):
    try:
        subprocess.run([str(arg) for arg in args], check=True)
    except FileNotFoundError as error:
        raise BridgeError(f"Command not found: {args[0]}") from error
    except subprocess.CalledProcessError as error:
        raise BridgeError(f"{args[0]} failed (exit {error.returncode}).") from error


def unit_text(executable, state_file, host="0.0.0.0", port=DEFAULT_PORT):
    # Preserve the virtualenv executable path; resolving its symlink loses the venv.
    executable = Path(executable).absolute()
    state_file = state_path(state_file)
    directory = str(state_file.parent).replace("%", "%%")
    if "\n" in directory or "\r" in directory:
        raise BridgeError("The Linux service state directory cannot contain line breaks.")

    def quote(value):
        return json.dumps(str(value).replace("%", "%%").replace("$", "$$"), ensure_ascii=False)

    arguments = [executable, "-u", "-m", "nelko_local_bridge", "start",
                 "--state-file", state_file, "--host", host, "--port", port]
    return ("[Unit]\nDescription=Local Nelko P21 print bridge\n\n"
            "[Service]\nType=exec\n"
            f"WorkingDirectory={directory}\n"
            f"ExecStart={' '.join(map(quote, arguments))}\n"
            "Restart=on-failure\nRestartSec=5\nUMask=0077\n\n"
            "[Install]\nWantedBy=default.target\n")


def install(linger=False, state_file=None, host="0.0.0.0", port=DEFAULT_PORT):
    require_linux()
    state_file = state_path(state_file)
    state_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    config = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
    destination = config / "systemd/user" / NAME
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(unit_text(sys.executable, state_file, host, port))
    run(["systemctl", "--user", "daemon-reload"])
    if linger:
        run(["sudo", "loginctl", "enable-linger", getpass.getuser()])
    run(["systemctl", "--user", "enable", NAME])
    run(["systemctl", "--user", "restart", NAME])
    try:
        run(["systemctl", "--user", "is-active", "--quiet", NAME])
    except BridgeError as error:
        raise BridgeError("The service is not active. Inspect it with: nelko-bridge service logs") from error
    print(f"Installed {destination}")
    if not linger:
        print("To enable startup at boot and after logout, rerun with --linger.")


def control(action, lines=30):
    require_linux()
    if action == "logs":
        run(["journalctl", "--user", "-u", NAME, "-n", lines, "--no-pager"])
    elif action == "status":
        run(["systemctl", "--user", "status", "--no-pager", NAME])
    else:
        run(["systemctl", "--user", action, NAME])
