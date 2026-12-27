"""Installed nelko-bridge command line interface."""

import argparse
import asyncio
import errno
from importlib.metadata import version
import json
from pathlib import Path
import sys

from .client import request
from .config import DEFAULT_PORT
from .image_input import encode_image_file
from . import library


def port_number(value):
    number = int(value)
    if not 1 <= number <= 65535:
        raise argparse.ArgumentTypeError("port must be between 1 and 65535")
    return number


def state_option(parser):
    parser.add_argument("--state-file", type=Path, help="Use a custom state file (same path for start, status and print)")


def connection_options(parser):
    state_option(parser)
    parser.add_argument("--port", type=port_number, default=DEFAULT_PORT)


def server_options(parser):
    connection_options(parser)
    parser.add_argument("--host", default="0.0.0.0", help="Listen address (default: all network interfaces)")


def label_options(parser):
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--text", help="Label text; line breaks are supported")
    source.add_argument("--image", type=Path, help="PNG, JPEG, WebP or GIF file")
    source.add_argument("--library", help="Library image ID; use nelko-bridge library to list them")
    source.add_argument("--sample", action="store_true", help="Use the bundled OpenMoji rocket")
    parser.add_argument("--width", type=float, default=14, metavar="MM")
    parser.add_argument("--length", type=float, default=40, metavar="MM")
    parser.add_argument("--gap", type=float, default=5, metavar="MM")
    parser.add_argument("--density", type=int, default=15, metavar="1-15")
    parser.add_argument("--copies", type=int, default=1, metavar="1-10")
    parser.add_argument("--add-library", action="append", default=[], metavar="ID", help="Add a library image to --text; repeat for multiple images")
    parser.add_argument("--image-position", choices=["before", "after", "above", "below"], default="before")
    parser.add_argument("--icon-size", type=float, default=6, metavar="MM", help="Size of each added library image (3–10 mm)")
    parser.add_argument("--font-size", type=float, default=0, metavar="PT", help="Text size in points; 0 fits automatically (default)")
    parser.add_argument("--font-family", choices=["sans", "serif", "mono"], default="sans")
    parser.add_argument("--align", choices=["left", "center", "right"], default="center", help="Text alignment")
    parser.add_argument("--line-spacing", type=int, default=3, metavar="DOTS", help="Extra gap between text lines (0–20 dots)")
    for style in ("bold", "italic", "underline"):
        parser.add_argument("--" + style, action="store_true", help=style.capitalize() + " text")
    parser.add_argument("--fit", choices=["contain", "cover"], default="contain")
    parser.add_argument("--rotate", type=int, choices=[0, 90, 180, 270], default=0, help="Clockwise image rotation")
    parser.add_argument("--mode", choices=["threshold", "dither"], default="threshold")


def parser():
    result = argparse.ArgumentParser(prog="nelko-bridge", description="Local printing for the Nelko P21.")
    result.add_argument("--version", action="version", version=version("nelko-local-bridge"))
    commands = result.add_subparsers(dest="command", required=True)
    server_options(commands.add_parser("start", help="Run the local web bridge in the foreground"))
    commands.add_parser("scan", help="Discover nearby P21s without printing")
    catalog = commands.add_parser("library", help="List offline animal and symbol image IDs")
    catalog.add_argument("--json", action="store_true", help="Output the image catalog as JSON")
    connection_options(commands.add_parser("status", help="Read readiness, battery and roll size from the running bridge"))
    printing = commands.add_parser("print", help="Print through the running bridge (never retried automatically)")
    label_options(printing)
    connection_options(printing)
    preview = commands.add_parser("preview", help="Save a PNG locally; no server or Bluetooth required")
    label_options(preview)
    preview.add_argument("--output", type=Path, default=Path("label-preview.png"))
    services = commands.add_parser("service", help="Manage a Linux systemd user service")
    actions = services.add_subparsers(dest="service_action", required=True)
    install = actions.add_parser("install", help="Install and start a service using this Python environment")
    server_options(install)
    install.add_argument("--linger", action="store_true", help="Enable startup at boot and after logout using sudo")
    for action in ("start", "stop", "restart", "status"):
        actions.add_parser(action)
    logs = actions.add_parser("logs")
    logs.add_argument("--lines", type=int, default=30)
    return result


def label(args):
    if args.add_library and args.text is None:
        raise ValueError("Use --add-library with --text (use --text '' for images only).")
    data = {"copies": args.copies, "width_mm": args.width, "length_mm": args.length,
            "gap_mm": args.gap, "density": args.density}
    if args.text is not None:
        data.update(text=args.text, font_size=args.font_size, font_family=args.font_family,
                    text_align=args.align, line_spacing=args.line_spacing,
                    bold=args.bold, italic=args.italic, underline=args.underline)
        if args.add_library:
            data.update(library_ids=args.add_library, image_position=args.image_position,
                        icon_size_mm=args.icon_size)
    elif args.library is not None:
        data.update(library_id=args.library, image_fit=args.fit,
                    image_rotation=args.rotate, image_mode=args.mode)
    else:
        image = Path(__file__).parent / "assets/openmoji-rocket.png" if args.sample else args.image
        data.update(image=encode_image_file(image), image_fit=args.fit,
                    image_rotation=args.rotate, image_mode=args.mode)
    return data


def execute(args):
    if args.command == "start":
        from .bridge import serve
        serve(host=args.host, port=args.port, state_file=args.state_file)
    elif args.command == "scan":
        from .bridge import Printer
        print(json.dumps(asyncio.run(Printer({}).scan()), indent=2))
    elif args.command == "library":
        if args.json:
            print(json.dumps({"images": library.public_images()}, indent=2))
        else:
            for image in library.images():
                print(f"{image['id']:<14} {image['name']:<16} {image['category']}")
    elif args.command == "status":
        print(json.dumps(json.loads(request("status", port=args.port, state_file=args.state_file)), indent=2))
    elif args.command == "print":
        from .bridge import settings
        data = label(args)
        settings(data)
        print(request("print", data, port=args.port, state_file=args.state_file).decode())
    elif args.command == "preview":
        from .bridge import render, settings
        image = render(settings(label(args)))
        destination = args.output.expanduser().absolute()
        image.save(destination, format="PNG")
        print(f"Saved {destination}")
    elif args.command == "service":
        from . import service
        if args.service_action == "install":
            service.install(linger=args.linger, host=args.host, port=args.port, state_file=args.state_file)
        else:
            service.control(args.service_action, lines=getattr(args, "lines", 30))


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        execute(args)
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        from .bridge import error_message
        if args.command == "start" and isinstance(error, OSError) and error.errno == errno.EADDRINUSE:
            message = (f"Port {args.port} is already in use. Another bridge may already be running. "
                       "Stop the existing server before starting this bridge.")
        else:
            message = error_message(error)
        print(f"Error: {message}", file=sys.stderr)
        return 1
    return 0
