import getpass
import json
import os
from pathlib import Path
import sys

import invoke

from ._common import ROOT, python, run

NAME = "nelko-local-bridge.service"


def require_linux():
    if not sys.platform.startswith("linux"):
        raise invoke.Exit("Service commands require Linux with systemd. On macOS use: uv run st bridge.start", code=1)


def unit_text(root):
    # systemd parses quoted arguments itself, without a shell. Escape its own
    # specifiers and ExecStart environment-variable expansion in filesystem paths.
    def quote(path, executable=False):
        value = str(path).replace("%", "%%")
        if executable:
            value = value.replace("$", "$$")
        return json.dumps(value, ensure_ascii=False)

    working_directory = str(root).replace("%", "%%")
    if "\n" in working_directory or "\r" in working_directory:
        raise invoke.Exit("The Linux service checkout path cannot contain line breaks.", code=1)
    return ("[Unit]\nDescription=Local Nelko P21 print bridge\n\n"
            "[Service]\nType=exec\n"
            f"WorkingDirectory={working_directory}\n"
            f"ExecStart={quote(root / '.venv/bin/python', True)} -u {quote(root / 'bridge.py', True)}\n"
            "Restart=on-failure\nRestartSec=5\nUMask=0077\n\n"
            "[Install]\nWantedBy=default.target\n")


@invoke.task
def install(ctx, linger=False):
    """Install and start a user service for this checkout; --linger enables boot/logout startup."""
    require_linux()
    python()
    config = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
    destination = config / "systemd/user" / NAME
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(unit_text(ROOT))
    run(["systemctl", "--user", "daemon-reload"])
    if linger:
        run(["sudo", "loginctl", "enable-linger", getpass.getuser()])
    run(["systemctl", "--user", "enable", "--now", NAME])
    try:
        run(["systemctl", "--user", "is-active", "--quiet", NAME])
    except invoke.Exit as error:
        raise invoke.Exit("The service is not active. Inspect it with: uv run st service.logs", code=1) from error
    print(f"Installed {destination}")
    if not linger:
        print("To enable startup at boot and after logout, rerun with --linger.")


@invoke.task
def status(ctx):
    """Show the Linux user service status."""
    require_linux()
    run(["systemctl", "--user", "status", "--no-pager", NAME])


@invoke.task
def stop(ctx):
    """Stop the Linux bridge service."""
    require_linux()
    run(["systemctl", "--user", "stop", NAME])


@invoke.task
def start(ctx):
    """Start the installed Linux bridge service."""
    require_linux()
    run(["systemctl", "--user", "start", NAME])


@invoke.task
def restart(ctx):
    """Restart the Linux bridge service after updating the checkout."""
    require_linux()
    run(["systemctl", "--user", "restart", NAME])


@invoke.task
def logs(ctx, lines=30):
    """Show recent Linux bridge logs, including its private print link."""
    require_linux()
    run(["journalctl", "--user", "-u", NAME, "-n", lines, "--no-pager"])
