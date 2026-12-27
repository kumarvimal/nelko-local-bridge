"""Development server lifecycle tasks; printer operations stay in the application CLI."""

import os
from pathlib import Path
import re
import shutil
import subprocess

import invoke

from ._common import ROOT, run


def is_bridge_command(arguments):
    if not arguments:
        return False
    executable = Path(arguments[0]).name
    command = list(arguments[1:])
    if re.fullmatch(r"python(?:[0-9]+(?:\.[0-9]+)*)?", executable):
        while command and command[0] in {"-u", "-B", "-E", "-s", "-S", "-I", "-O", "-OO"}:
            command.pop(0)
        if command[:2] == ["-m", "nelko_local_bridge"]:
            command = command[2:]
        elif command and Path(command[0]).name == "nelko-bridge":
            command = command[1:]
        else:
            return False
    elif executable != "nelko-bridge":
        return False
    return bool(command) and command[0] == "start"


def listeners(port):
    if shutil.which("lsof") is None:
        raise invoke.Exit("Force start requires lsof. On Ubuntu/Debian: sudo apt-get install lsof", code=1)
    result = subprocess.run(["lsof", "-nP", "-t", "-a", f"-iTCP:{port}", "-sTCP:LISTEN"],
                            capture_output=True, text=True)
    if result.returncode == 1 and not result.stdout.strip() and not result.stderr.strip():
        return []
    if result.returncode != 0:
        raise invoke.Exit(f"Cannot inspect port {port}: {result.stderr.strip()}", code=1)
    try:
        return sorted({int(line) for line in result.stdout.splitlines() if line.strip()})
    except ValueError as error:
        raise invoke.Exit("Cannot identify the process using the bridge port.", code=1) from error


def stop_bridges(port):
    try:
        import psutil
    except ImportError as error:
        raise invoke.Exit("Install the dev extra with pip or uv (see README.md).", code=1) from error
    processes = []
    # Inspect every listener before stopping any of them.
    for pid in listeners(port):
        try:
            process = psutil.Process(pid)
            process.create_time()  # Cache identity so terminate checks for PID reuse.
            if process.uids().real != os.getuid() or not is_bridge_command(process.cmdline()):
                raise invoke.Exit(f"Port {port} is used by PID {pid}, which is not your Nelko bridge. "
                                  "Refusing to stop it.", code=1)
            processes.append(process)
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied as error:
            raise invoke.Exit(f"Cannot inspect PID {pid}; refusing to stop it.", code=1) from error
    for process in processes:
        try:
            process.terminate()
            print(f"Stopping Nelko bridge PID {process.pid} on port {port}…", flush=True)
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied as error:
            raise invoke.Exit(f"Cannot stop PID {process.pid}.", code=1) from error
    _, remaining = psutil.wait_procs(processes, timeout=5)
    if remaining:
        raise invoke.Exit("The existing bridge did not stop within 5 seconds. Replacement was not started.", code=1)
    if listeners(port):
        raise invoke.Exit(f"Port {port} is still in use. Replacement was not started.", code=1)


@invoke.task(default=True)
def start(ctx, force=False, host="0.0.0.0", port=8765, state_file=""):
    """Start the server; --force first closes this user's existing bridge on --port."""
    if not 1 <= port <= 65535:
        raise invoke.Exit("Port must be between 1 and 65535.", code=1)
    if not (ROOT / ".venv/bin/nelko-bridge").is_file():
        raise invoke.Exit("Install the application into .venv with pip or uv (see README.md).", code=1)
    if force:
        stop_bridges(port)
    arguments = [ROOT / "start.sh", "--host", host, "--port", port]
    if state_file:
        arguments.extend(["--state-file", str(Path(state_file).expanduser().absolute())])
    run(arguments)
