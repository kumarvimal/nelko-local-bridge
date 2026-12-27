"""The local HTTP server, label rendering, and P21 Bluetooth transport."""

import asyncio
import base64
import hmac
import io
import ipaddress
import json
import logging
import math
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
import warnings

from aiohttp import web
from bleak import BleakClient, BleakScanner
from PIL import Image, ImageOps, UnidentifiedImageError

from .config import DEFAULT_PORT, state_path
from .history import HistoryNotFound, HistoryStore, PAPER_KEYS
from . import library
from .text_render import render_text, text_settings
from .composition import composition_settings, render_composition
from .rich_text import document_settings, document_title, render_document
from .image_input import (IMAGE_LIMIT_MESSAGE, MAX_ENCODED_IMAGE_CHARS,
                         MAX_IMAGE_PIXELS, decode_image, encode_image_file)

ROOT = Path(__file__).resolve().parent
TX = "0000ff02-0000-1000-8000-00805f9b34fb"
RX = "0000ff01-0000-1000-8000-00805f9b34fb"
HEAD_DOTS = 96
DPI = 203
STATUS_REFRESH_SECONDS = 3
STATE_KEY = web.AppKey("state", dict)
RENDER_KEY = web.AppKey("render_slots", asyncio.Semaphore)
HISTORY_KEY = web.AppKey("history", HistoryStore)
STATUSES = {0: "Ready", 1: "Lid open", 2: "Feeding", 3: "Paper error",
            4: "No paper", 16: "Paused", 32: "Busy", 36: "Out of paper",
            48: "Low battery", 128: "Overheated", 144: "No power"}


def load_state(path=None):
    path = state_path(path)
    state = json.loads(path.read_text()) if path.exists() else {}
    if not isinstance(state, dict):
        raise ValueError(f"Invalid bridge state file: {path}")
    if not state.get("token"):
        state["token"] = secrets.token_urlsafe(24)
        save_state(state, path)
    return state


def save_state(state, path=None):
    path = state_path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        os.fchmod(f.fileno(), 0o600)
        json.dump(state, f)


def settings(data):
    if not isinstance(data, dict):
        raise ValueError("Send a JSON object.")
    text = data.get("text", "")
    if not isinstance(text, str):
        raise ValueError("Label text must be a string.")
    if "document" in data and (text.strip() or any(key in data for key in ("image", "library_id", "library_ids"))):
        raise ValueError("Send a document or a legacy label source, not both.")
    if "library_ids" in data and ("library_id" in data or "image" in data):
        raise ValueError("Choose library_ids with optional text, or a single image source.")
    if "library_id" in data:
        if text.strip() or "image" in data:
            raise ValueError("Choose exactly one of text, image, or library_id.")
        artwork = library.item(data["library_id"])
        data = {**data, "image": encode_image_file(library.ASSETS / artwork["filename"])}
    if "image" in data:
        if text.strip():
            raise ValueError("Choose either text or an image for this label.")
        image = data["image"]
        if not isinstance(image, str) or not image:
            raise ValueError("Choose a PNG, JPEG, WebP, or GIF image.")
        if len(image) > MAX_ENCODED_IMAGE_CHARS + 64:
            raise ValueError(IMAGE_LIMIT_MESSAGE)
        result = {"image": image}
        if "library_id" in data:
            result["library_id"] = data["library_id"]
        for key, default, choices in (
            ("image_fit", "contain", ("contain", "cover")),
            ("image_mode", "threshold", ("threshold", "dither")),
            ("image_rotation", 0, (0, 90, 180, 270)),
        ):
            value = data.get(key, default)
            if type(value) is not type(default) or value not in choices:
                raise ValueError(f"{key} must be one of: {', '.join(map(str, choices))}.")
            result[key] = value
    elif "document" in data:
        result = document_settings(data)
    elif "library_ids" in data:
        result = composition_settings(data)
    else:
        if not text.strip() or len(text) > 500:
            raise ValueError("Enter between 1 and 500 characters of label text.")
        result = {"text": text.strip(), **text_settings(data)}
    for key, default, low, high in (
        ("width_mm", 14, 12, 15), ("length_mm", 40, 10, 100),
        ("gap_mm", 5, 0, 10), ("density", 15, 1, 15), ("copies", 1, 1, 10),
    ):
        value = data.get(key, default)
        if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
            raise ValueError(f"{key} must be between {low} and {high}.")
        if key in ("density", "copies") and int(value) != value:
            raise ValueError(f"{key} must be a whole number.")
        result[key] = value
    return result


def render(label):
    """Landscape preview: paper length x 96-dot printable head width."""
    size = (round(label["length_mm"] * DPI / 25.4), HEAD_DOTS)
    if "document" in label:
        return render_document(label, size, DPI)
    if "library_ids" in label:
        return render_composition(label, size, DPI)
    if "image" in label:
        return render_image(label, size)
    return render_text(label, size, DPI)


def render_image(label, size):
    """Decode only local raster data, then render the exact monochrome print pixels."""
    data = decode_image(label["image"])
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "WEBP", "GIF"]) as source:
                if source.width * source.height > MAX_IMAGE_PIXELS:
                    raise ValueError("Choose an image with at most 20 megapixels.")
                # Image.open starts on the first frame of an animated image.
                picture = ImageOps.exif_transpose(source).convert("RGBA")
                if label["image_rotation"]:
                    picture = picture.rotate(-label["image_rotation"], expand=True)
                if label["image_fit"] == "cover":
                    picture = ImageOps.fit(picture, size, method=Image.Resampling.LANCZOS)
                else:
                    picture = ImageOps.contain(picture, (size[0] - 8, size[1] - 8),
                                               method=Image.Resampling.LANCZOS)
                canvas = Image.new("RGBA", size, "white")
                canvas.alpha_composite(picture, ((size[0] - picture.width) // 2,
                                                 (size[1] - picture.height) // 2))
                grayscale = canvas.convert("L")
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        raise ValueError("Choose an image with at most 20 megapixels.") from error
    except (UnidentifiedImageError, OSError, SyntaxError) as error:
        raise ValueError("Cannot read this image. Choose a valid PNG, JPEG, WebP, or GIF.") from error
    if label["image_mode"] == "dither":
        return grayscale.convert("1", dither=Image.Dither.FLOYDSTEINBERG)
    return grayscale.point(lambda p: 255 if p >= 128 else 0, mode="1")


def print_parts(label, image):
    # TSPL rows are MSB first, with 1 = white. PIL mode '1' has the same packing.
    bitmap = image.transpose(Image.Transpose.ROTATE_90)
    commands = [f"SIZE {label['width_mm']:g} mm,{label['length_mm']:g} mm\r\n",
                f"GAP {label['gap_mm']:g} mm,0 mm\r\n", "DIRECTION 0,0\r\n",
                f"DENSITY {int(label['density'])}\r\n", "CLS\r\n",
                f"BITMAP 0,0,{HEAD_DOTS // 8},{bitmap.height},1,"]
    # Keep command lines, bitmap bytes, and the final PRINT in separate BLE writes.
    # Send the final PRINT as a complete command packet after the bitmap transfer.
    return ([command.encode("ascii") for command in commands] + [bitmap.tobytes(),
            f"\r\nPRINT {int(label['copies'])}\r\n".encode("ascii")])


def print_commands(label, image):
    return b"".join(print_parts(label, image))


class Printer:
    def __init__(self, state, state_file=None):
        self.state = state
        self.state_file = state_path(state_file)
        self.client = None
        self.devices = {}
        self.lock = asyncio.Lock()
        self.replies = asyncio.Queue()
        self.name = "P21"
        self.info = {}
        self.activity = "idle"
        self.checked_at = 0
        self.status_error = None

    @property
    def connected(self):
        return bool(self.client and self.client.is_connected)

    def snapshot(self):
        connected = self.connected
        result = {"id": self.state.get("printer"), "name": self.name,
                  "connected": connected, "ready": False,
                  "activity": self.activity, "status": "Disconnected"}
        if connected:
            result.update(self.info)
            result["ready"] = bool(self.info.get("ready") and self.activity == "idle"
                                   and not self.status_error)
            result["status"] = self.info.get("status", "Checking status…")
            if self.status_error:
                result.update(status="Status unavailable", error=self.status_error)
        elif self.status_error:
            result["error"] = self.status_error
        if self.activity != "idle":
            result["status"] = {"connecting": "Connecting…", "sending": "Sending label…",
                                "disconnecting": "Disconnecting…"}[self.activity]
        return result

    async def scan(self):
        found = await BleakScanner.discover(timeout=8, return_adv=True)
        self.devices = {d.address: d for d, ad in found.values()
                        if (ad.local_name or d.name or "").upper().startswith("P21")}
        return [{"id": d.address, "name": d.name or "P21"} for d in self.devices.values()]

    async def connect(self):
        if self.connected:
            return
        self.info = {}
        self.status_error = None
        self.activity = "connecting"
        try:
            await self._connect()
        finally:
            self.activity = "idle"

    async def _connect(self):
        target = self.state.get("printer")
        device = self.devices.get(target)
        if target and device is None:
            device = await BleakScanner.find_device_by_address(target, timeout=8)
        if device is None:
            found = await self.scan()
            if not found:
                raise RuntimeError("P21 not found. Turn it on nearby and fully close the Nelko app. "
                                   "If another device is connected, disconnect it and restart the printer.")
            device = self.devices.get(target)
            if device is None:
                if target or len(found) != 1:
                    raise RuntimeError("Scan and select your printer first.")
                device = self.devices[found[0]["id"]]
        client = BleakClient(device, timeout=20)
        try:
            await client.connect()
            await client.start_notify(RX, lambda _c, data: self.replies.put_nowait(bytes(data)))
            # Enable optional control notifications/indications used by this firmware family.
            # Print data still uses conservative paced writes rather than credit pipelining.
            for suffix in ("ff03", "ff05"):
                channel = client.services.get_characteristic(f"0000{suffix}-0000-1000-8000-00805f9b34fb")
                if channel and ({"notify", "indicate"} & set(channel.properties)):
                    await client.start_notify(channel, lambda _c, _data: None)
        except BaseException:
            await client.disconnect()
            raise
        self.client = client
        self.name = device.name or "P21"
        self.state["printer"] = device.address
        save_state(self.state, self.state_file)

    async def write(self, payload):
        for offset in range(0, len(payload), 20):
            await self.client.write_gatt_char(TX, payload[offset:offset + 20], response=False)
            await asyncio.sleep(0.015)

    async def query(self, command, size):
        while not self.replies.empty():
            self.replies.get_nowait()
        await self.write(command)

        async def receive():
            data = bytearray()
            while len(data) < size:
                data.extend(await self.replies.get())
            return bytes(data)

        return await asyncio.wait_for(receive(), timeout=4)

    async def status(self, connect=True):
        try:
            if connect:
                await self.connect()
            elif not self.connected:
                return self.snapshot()
            # Firmware 4.2.14 needs CRLF in the same BLE write for the ESC queries too.
            raw = await self.query(b"\x1b!?\r\n", 1)
            result = {"id": self.state.get("printer"), "ready": raw[0] == 0,
                      "status": STATUSES.get(raw[0], f"Printer status 0x{raw[0]:02x}"),
                      "status_code": raw[0]}
            battery = await self.query(b"BATTERY?\r\n", 12)
            if battery.startswith(b"BATTERY "):
                value = battery[8]
                result["battery"] = (value >> 4) * 10 + (value & 15)
                result["charging"] = bool(battery[9])
            roll = await self.query(b"\x1b!o\r\n", 16)
            if any(roll[2:14]):
                result["roll"] = {"width_mm": roll[13], "length_mm": roll[11]}
            self.info = result
            self.status_error = None
            self.checked_at = time.monotonic()
            return result
        except Exception as error:
            self.status_error = error_message(error)
            self.checked_at = time.monotonic()
            raise

    async def close(self):
        self.activity = "disconnecting"
        try:
            if self.client:
                await self.client.disconnect()
            self.client = None
            self.info = {}
            self.checked_at = 0
            self.status_error = None
        finally:
            self.activity = "idle"


PRINTER_KEY = web.AppKey("printer", Printer)


def error_message(error):
    message = str(error) or type(error).__name__
    if "Bluetooth access is denied" in message:
        if sys.platform == "darwin":
            return ("macOS denied Bluetooth access. In System Settings → Privacy & Security → "
                    "Bluetooth, enable the application running this bridge.")
        return "Bluetooth access is denied. Check the BlueZ/D-Bus permissions for the user running the bridge."
    if isinstance(error, asyncio.TimeoutError):
        return "The printer did not reply. Check it is on, then reconnect and try again."
    return message


@web.middleware
async def api_guard(request, handler):
    if request.path.startswith("/api/"):
        token = request.headers.get("X-Print-Token", "")
        if not hmac.compare_digest(token.encode(), request.app[STATE_KEY]["token"].encode()):
            return web.json_response({"error": "Open the private print link shown on the bridge computer."}, status=401)
    try:
        response = await handler(request)
    except HistoryNotFound as error:
        response = web.json_response({"error": str(error)}, status=404)
    except (ValueError, json.JSONDecodeError) as error:
        response = web.json_response({"error": str(error)}, status=400)
    except web.HTTPRequestEntityTooLarge:
        response = web.json_response({"error": IMAGE_LIMIT_MESSAGE}, status=413)
    except web.HTTPException:
        raise
    except Exception as error:
        logging.exception("Printer request failed")
        response = web.json_response({"error": error_message(error)}, status=503)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


async def body(request):
    if request.content_type != "application/json":
        raise ValueError("Use Content-Type: application/json.")
    return await request.json()


async def home(_request):
    return web.FileResponse(ROOT / "index.html")


async def static_file(request):
    name = request.match_info["name"]
    if name not in {"app.js", "app.css", "app.js.LEGAL.txt", "THIRD_PARTY_NOTICES.txt"}:
        raise web.HTTPNotFound()
    return web.FileResponse(ROOT / "static" / name, headers={"Cache-Control": "no-cache"})


async def asset(request):
    name = request.match_info["name"]
    if name not in library.asset_names():
        raise web.HTTPNotFound()
    return web.FileResponse(ROOT / "assets" / name)


async def rendered_label(request):
    label = settings(await body(request))
    # Keep large decodes off the BLE event loop and bound peak image memory.
    async with request.app[RENDER_KEY]:
        image = await asyncio.to_thread(render, label)
    return label, image


async def printers(request):
    printer = request.app[PRINTER_KEY]
    async with printer.lock:
        return web.json_response({"printers": await printer.scan()})


async def select(request):
    data = await body(request)
    if not isinstance(data, dict) or not isinstance(data.get("id"), str):
        raise ValueError("Select a printer from the scan results.")
    printer = request.app[PRINTER_KEY]
    async with printer.lock:
        if data["id"] not in printer.devices:
            raise ValueError("Scan and select a P21 from the results.")
        await printer.close()
        printer.state["printer"] = data["id"]
        save_state(printer.state, printer.state_file)
        await printer.status()
        return web.json_response(printer.snapshot())


async def status(request):
    printer = request.app[PRINTER_KEY]
    async with printer.lock:
        await printer.status()
        return web.json_response(printer.snapshot())


async def connection(request):
    printer = request.app[PRINTER_KEY]
    # Never queue a status command into the middle of a bitmap transfer, and never
    # reconnect from polling. Multiple browsers share a short-lived status cache.
    if (printer.connected and not printer.lock.locked()
            and time.monotonic() - printer.checked_at >= STATUS_REFRESH_SECONDS):
        async with printer.lock:
            if printer.connected:
                try:
                    await printer.status(connect=False)
                except Exception as error:
                    printer.status_error = error_message(error)
                    printer.checked_at = time.monotonic()
                    logging.warning("Cannot refresh printer status: %s", printer.status_error)
    return web.json_response(printer.snapshot())


async def disconnect(request):
    printer = request.app[PRINTER_KEY]
    if printer.activity == "sending":
        return web.json_response({"error": "Wait until the label has been sent before disconnecting."}, status=409)
    async with printer.lock:
        await printer.close()
        return web.json_response(printer.snapshot())


async def preview(request):
    _, image = await rendered_label(request)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return web.Response(body=buffer.getvalue(), content_type="image/png")


async def print_label(request):
    label, image = await rendered_label(request)
    if "document" in label:
        source = (document_title(label["document"]), "document")
    elif "library_ids" in label:
        title = label["text"].splitlines()[0] if label["text"] else ", ".join(library.item(identifier)["name"] for identifier in label["library_ids"])
        source = (title[:80], "mixed")
    elif "library_id" in label:
        source = (library.item(label["library_id"])["name"], "library")
    elif "text" in label:
        source = (label["text"].splitlines()[0][:80], "text")
    else:
        source = ("Uploaded image", "image")
    return await send_label(request, label, image, source)


async def send_label(request, label, image, source):
    printer = request.app[PRINTER_KEY]
    async with printer.lock:
        info = await printer.status()
        if not info["ready"]:
            raise ValueError(info["status"] + ". Resolve this before printing.")
        printer.activity = "sending"
        try:
            for part in print_parts(label, image):
                await printer.write(part)
            await asyncio.sleep(1)
        except Exception as error:
            try:
                await printer.close()
            except Exception:
                logging.warning("Could not close the printer after a failed transfer", exc_info=True)
            raise RuntimeError("Connection lost. The label may have started printing; "
                               "check it before trying again.") from error
        finally:
            printer.activity = "idle"
            printer.checked_at = 0  # Read the device again immediately after the job.
    # P21 has no print-completion acknowledgement. Do not claim physical success.
    result = {"sent": True, "copies": label["copies"]}
    try:
        result["history_id"] = await asyncio.to_thread(request.app[HISTORY_KEY].add, label, image, *source)
    except Exception:
        # The job is already sent. Never turn a history/disk error into a failed
        # print response, which could encourage a duplicate physical print.
        logging.exception("Label sent but print history could not be saved")
        result.update(history_saved=False, warning="Label sent, but history could not be saved.")
    return web.json_response(result)


async def image_library(_request):
    return web.json_response({"images": library.public_images()})


async def history_list(request):
    limit = int(request.query.get("limit", "12"))
    offset = int(request.query.get("offset", "0"))
    if not 1 <= limit <= 50 or offset < 0:
        raise ValueError("Use a history limit of 1–50 and an offset of zero or more.")
    return web.json_response(await asyncio.to_thread(request.app[HISTORY_KEY].list, limit, offset))


async def history_image(request):
    entry = await asyncio.to_thread(request.app[HISTORY_KEY].get, request.match_info["id"])
    return web.Response(body=entry["image"], content_type="image/png")


async def history_delete(request):
    await asyncio.to_thread(request.app[HISTORY_KEY].delete, request.match_info["id"])
    return web.json_response({"deleted": request.match_info["id"]})


async def history_clear(request):
    count = await asyncio.to_thread(request.app[HISTORY_KEY].clear)
    return web.json_response({"deleted": count})


async def history_print(request):
    data = await body(request)
    if not isinstance(data, dict):
        raise ValueError("Send a JSON object.")
    entry = await asyncio.to_thread(request.app[HISTORY_KEY].get, request.match_info["id"])
    label = settings({"image": base64.b64encode(entry["image"]).decode("ascii"),
                      **{key: entry[key] for key in PAPER_KEYS}, "copies": data.get("copies", 1)})
    with Image.open(io.BytesIO(entry["image"])) as saved:
        if saved.mode != "1" or saved.size != (round(label["length_mm"] * DPI / 25.4), HEAD_DOTS):
            raise ValueError("The saved label bitmap is invalid.")
        image = saved.copy()
    return await send_label(request, label, image, (entry["title"], entry["kind"]))


def create_app(state=None, state_file=None):
    app = web.Application(middlewares=[api_guard],
                          client_max_size=MAX_ENCODED_IMAGE_CHARS + 16384)
    app[STATE_KEY] = state if state is not None else load_state(state_file)
    app[PRINTER_KEY] = Printer(app[STATE_KEY], state_file)
    app[RENDER_KEY] = asyncio.Semaphore(1)
    app[HISTORY_KEY] = HistoryStore(state_path(state_file).with_suffix(".history.sqlite3"))
    app.add_routes([web.get("/", home), web.get("/assets/{name}", asset),
                    web.get("/static/{name}", static_file),
                    web.get("/api/printers", printers),
                    web.post("/api/select", select), web.get("/api/status", status),
                    web.get("/api/connection", connection), web.post("/api/disconnect", disconnect),
                    web.get("/api/library", image_library), web.get("/api/history", history_list),
                    web.delete("/api/history", history_clear),
                    web.get("/api/history/{id}/image", history_image),
                    web.post("/api/history/{id}/print", history_print),
                    web.delete("/api/history/{id}", history_delete),
                    web.post("/api/preview", preview), web.post("/api/print", print_label)])

    async def cleanup(application):
        await application[PRINTER_KEY].close()

    app.on_cleanup.append(cleanup)
    return app


def local_ips():
    candidates = []
    if sys.platform.startswith("linux"):
        try:
            interfaces = json.loads(subprocess.check_output(
                ["ip", "-j", "-4", "address", "show", "scope", "global"],
                stderr=subprocess.DEVNULL, text=True, timeout=3))
            candidates = [address.get("local", "") for interface in interfaces
                          for address in interface.get("addr_info", []) if address.get("family") == "inet"]
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    elif sys.platform == "darwin":
        for interface in ("en0", "en1", "en2"):
            try:
                candidates.append(subprocess.check_output(
                    ["ipconfig", "getifaddr", interface], stderr=subprocess.DEVNULL,
                    text=True, timeout=3).strip())
            except (OSError, subprocess.SubprocessError):
                pass
    result = []
    for candidate in candidates:
        try:
            address = ipaddress.IPv4Address(candidate)
        except ipaddress.AddressValueError:
            continue
        if not (address.is_loopback or address.is_link_local or address.is_unspecified
                or address.is_multicast) and str(address) not in result:
            result.append(str(address))
    return result


def serve(host="0.0.0.0", port=DEFAULT_PORT, state_file=None):
    app = create_app(state_file=state_file)
    def started(message):
        # aiohttp calls this only after the listen socket has opened successfully.
        print("Private print links (keep this computer running):", flush=True)
        for ip in ["127.0.0.1"] + local_ips():
            print(f"  http://{ip}:{port}/#token={app[STATE_KEY]['token']}", flush=True)
        print(message, flush=True)

    web.run_app(app, host=host, port=port, access_log=None, print=started)
