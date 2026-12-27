"""Local HTTP client used by the installed command line interface."""

import json
import urllib.error
import urllib.request

from .config import DEFAULT_PORT, state_path
from .errors import BridgeError

def request(path, data=None, port=DEFAULT_PORT, state_file=None):
    try:
        token = json.loads(state_path(state_file).read_text())["token"]
    except (OSError, ValueError, KeyError) as error:
        raise BridgeError("Start the bridge first: nelko-bridge start") from error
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
        raise BridgeError(message) from error
    except (urllib.error.URLError, TimeoutError) as error:
        raise BridgeError("Cannot reach the local bridge. Start it with: nelko-bridge start") from error
