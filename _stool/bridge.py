import json
from pathlib import Path

import invoke

from image_input import encode_image_file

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


def content(text, image, sample, fit, rotate, mode):
    if sum((bool(text.strip()), bool(image), sample)) != 1:
        raise invoke.Exit("Choose exactly one of --text, --image PATH, or --sample.", code=1)
    if text.strip():
        return {"text": text}
    path = ROOT / "assets" / "openmoji-rocket.png" if sample else Path(image)
    try:
        return {"image": encode_image_file(path), "image_fit": fit,
                "image_rotation": rotate, "image_mode": mode}
    except (OSError, ValueError) as error:
        raise invoke.Exit(str(error), code=1) from error


@invoke.task(name="print")
def print_label(ctx, text="", image="", sample=False, fit="contain", rotate=0,
                mode="threshold", copies=1, width="14", length="40", gap="5",
                density=15, port=DEFAULT_PORT):
    """Print --text, --image PATH, or --sample (no automatic retry).

    Image options: --fit contain/cover, --rotate 0/90/180/270 clockwise,
    --mode threshold (logos) or dither (photos).
    """
    data = label("", copies, width, length, gap, density)
    data.pop("text")
    data.update(content(text, image, sample, fit, rotate, mode))
    print(request("print", data, port=port).decode())


@invoke.task
def preview(ctx, text="", image="", sample=False, fit="contain", rotate=0,
            mode="threshold", output="label-preview.png", width="14", length="40",
            port=DEFAULT_PORT):
    """Save a PNG preview of --text, --image PATH, or --sample without Bluetooth.

    Image options: --fit contain/cover, --rotate 0/90/180/270 clockwise,
    --mode threshold (logos) or dither (photos).
    """
    data = label("", 1, width, length, 5, 15)
    data.pop("text")
    data.update(content(text, image, sample, fit, rotate, mode))
    destination = Path(output).expanduser().resolve()
    destination.write_bytes(request("preview", data, port=port))
    print(f"Saved {destination}")
