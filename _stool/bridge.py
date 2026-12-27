import json
from pathlib import Path

import invoke

from ._common import DEFAULT_PORT, ROOT, python, request, run


@invoke.task(default=True)
def start(ctx, host="0.0.0.0", port=DEFAULT_PORT):
    """Run the local web bridge in the foreground; Ctrl-C stops it."""
    run([ROOT / "start.sh", "--host", host, "--port", port])


@invoke.task
def scan(ctx):
    """Discover nearby P21s without printing."""
    run([python(), ROOT / "bridge.py", "--scan"])


@invoke.task
def status(ctx, port=DEFAULT_PORT):
    """Read printer readiness, battery, and roll size from the running bridge."""
    print(json.dumps(json.loads(request("status", port=port)), indent=2))


def label(text, copies, width, length, gap, density):
    try:
        return {"text": text, "copies": copies, "width_mm": float(width),
                "length_mm": float(length), "gap_mm": float(gap), "density": density}
    except (ValueError, TypeError) as error:
        raise invoke.Exit("Width, length, and gap must be numbers in millimetres.", code=1) from error


@invoke.task(name="print")
def print_label(ctx, text, copies=1, width="14", length="40", gap="5", density=15, port=DEFAULT_PORT):
    """Print text through the running local bridge (no automatic retry)."""
    data = label(text, copies, width, length, gap, density)
    print(request("print", data, port=port).decode())


@invoke.task
def preview(ctx, text, output="label-preview.png", width="14", length="40", port=DEFAULT_PORT):
    """Save a PNG preview through the running bridge without using Bluetooth."""
    data = label(text, 1, width, length, 5, 15)
    destination = Path(output).expanduser().resolve()
    destination.write_bytes(request("preview", data, port=port))
    print(f"Saved {destination}")
