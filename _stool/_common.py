import json
from pathlib import Path
import subprocess
import urllib.error
import urllib.request

import invoke

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PORT = 8765


def run(args):
    try:
        return subprocess.run([str(arg) for arg in args], cwd=ROOT, check=True)
    except FileNotFoundError as error:
        raise invoke.Exit(f"Command not found: {args[0]}", code=1) from error
    except subprocess.CalledProcessError as error:
        raise invoke.Exit(code=error.returncode) from error


def python():
    executable = ROOT / ".venv/bin/python"
    if not executable.exists():
        raise invoke.Exit("Install dependencies first: uv sync --frozen", code=1)
    return executable


def request(path, data=None, port=DEFAULT_PORT):
    try:
        token = json.loads((ROOT / ".local-state.json").read_text())["token"]
    except (OSError, ValueError, KeyError) as error:
        raise invoke.Exit("Start the bridge first: uv run st bridge.start", code=1) from error
    headers = {"X-Print-Token": token, "Content-Type": "application/json"}
    payload = None if data is None else json.dumps(data).encode()
    job = urllib.request.Request(f"http://127.0.0.1:{int(port)}/api/{path}",
                                 data=payload, headers=headers)
    # Local bridge requests must not send the private token through an HTTP proxy.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(job, timeout=60) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        try:
            message = json.loads(error.read()).get("error", f"HTTP {error.code}")
        except ValueError:
            message = f"HTTP {error.code}"
        raise invoke.Exit(message, code=1) from error
    except (urllib.error.URLError, TimeoutError) as error:
        raise invoke.Exit("Cannot reach the local bridge. Start it with: uv run st bridge.start", code=1) from error
