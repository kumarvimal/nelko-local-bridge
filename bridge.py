"""A local-only Nelko P21 print bridge. Run with `uv run bridge.py`."""

import argparse
import asyncio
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

from aiohttp import web
from bleak import BleakClient, BleakScanner
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
STATE = ROOT / ".local-state.json"
TX = "0000ff02-0000-1000-8000-00805f9b34fb"
RX = "0000ff01-0000-1000-8000-00805f9b34fb"
HEAD_DOTS = 96
DPI = 203
STATE_KEY = web.AppKey("state", dict)
STATUSES = {0: "Ready", 1: "Lid open", 2: "Feeding", 3: "Paper error",
            4: "No paper", 16: "Paused", 32: "Busy", 36: "Out of paper",
            48: "Low battery", 128: "Overheated", 144: "No power"}


def load_state():
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    if not state.get("token"):
        state["token"] = secrets.token_urlsafe(24)
        save_state(state)
    return state


def save_state(state):
    # Keep the private print link and selected printer out of Git.
    fd = os.open(STATE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(state, f)


def settings(data):
    if not isinstance(data, dict):
        raise ValueError("Send a JSON object.")
    text = data.get("text", "")
    if not isinstance(text, str) or not text.strip() or len(text) > 500:
        raise ValueError("Enter between 1 and 500 characters of label text.")
    result = {"text": text.strip()}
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


def font(size):
    for path in (
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/Library/Fonts/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)


def render(label):
    """Landscape preview: paper length x 96-dot printable head width."""
    image = Image.new("L", (round(label["length_mm"] * DPI / 25.4), HEAD_DOTS), 255)
    draw = ImageDraw.Draw(image)
    for size in range(72, 7, -1):
        face = font(size)
        box = draw.multiline_textbbox((0, 0), label["text"], font=face, spacing=3, align="center")
        width, height = box[2] - box[0], box[3] - box[1]
        if width <= image.width - 12 and height <= image.height - 12:
            draw.multiline_text(((image.width - width) / 2 - box[0],
                                 (image.height - height) / 2 - box[1]),
                                label["text"], font=face, fill=0, spacing=3, align="center")
            return image.point(lambda p: 255 if p >= 128 else 0, mode="1")
    raise ValueError("Text does not fit. Shorten it or add line breaks.")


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
    def __init__(self, state):
        self.state = state
        self.client = None
        self.devices = {}
        self.lock = asyncio.Lock()
        self.replies = asyncio.Queue()

    async def scan(self):
        found = await BleakScanner.discover(timeout=8, return_adv=True)
        self.devices = {d.address: d for d, ad in found.values()
                        if (ad.local_name or d.name or "").upper().startswith("P21")}
        return [{"id": d.address, "name": d.name or "P21"} for d in self.devices.values()]

    async def connect(self):
        if self.client and self.client.is_connected:
            return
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
        self.state["printer"] = device.address
        save_state(self.state)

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

    async def status(self):
        await self.connect()
        # Firmware 4.2.14 needs CRLF in the same BLE write for the ESC queries too.
        raw = await self.query(b"\x1b!?\r\n", 1)
        result = {"id": self.state.get("printer"), "ready": raw[0] == 0,
                  "status": STATUSES.get(raw[0], f"Printer status 0x{raw[0]:02x}")}
        battery = await self.query(b"BATTERY?\r\n", 12)
        if battery.startswith(b"BATTERY "):
            value = battery[8]
            result["battery"] = (value >> 4) * 10 + (value & 15)
            result["charging"] = bool(battery[9])
        roll = await self.query(b"\x1b!o\r\n", 16)
        if any(roll[2:14]):
            result["roll"] = {"width_mm": roll[13], "length_mm": roll[11]}
        return result

    async def close(self):
        if self.client:
            await self.client.disconnect()
            self.client = None


PRINTER_KEY = web.AppKey("printer", Printer)


def error_message(error):
    message = str(error.args[0]) if error.args else type(error).__name__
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
    except (ValueError, json.JSONDecodeError) as error:
        response = web.json_response({"error": str(error)}, status=400)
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
        save_state(printer.state)
        return web.json_response(await printer.status())


async def status(request):
    printer = request.app[PRINTER_KEY]
    async with printer.lock:
        return web.json_response(await printer.status())


async def preview(request):
    image = render(settings(await body(request)))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return web.Response(body=buffer.getvalue(), content_type="image/png")


async def print_label(request):
    label = settings(await body(request))
    image = render(label)
    printer = request.app[PRINTER_KEY]
    async with printer.lock:
        info = await printer.status()
        if not info["ready"]:
            raise ValueError(info["status"] + ". Resolve this before printing.")
        try:
            for part in print_parts(label, image):
                await printer.write(part)
            await asyncio.sleep(1)
        except Exception as error:
            await printer.close()
            raise RuntimeError("Connection lost. The label may have started printing; "
                               "check it before trying again.") from error
    # P21 has no print-completion acknowledgement. Do not claim physical success.
    return web.json_response({"sent": True, "copies": label["copies"]})


def create_app(state=None):
    app = web.Application(middlewares=[api_guard], client_max_size=8192)
    app[STATE_KEY] = state if state is not None else load_state()
    app[PRINTER_KEY] = Printer(app[STATE_KEY])
    app.add_routes([web.get("/", home), web.get("/api/printers", printers),
                    web.post("/api/select", select), web.get("/api/status", status),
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--scan", action="store_true", help="Find nearby P21s without printing")
    args = parser.parse_args()
    if args.scan:
        try:
            print(json.dumps(asyncio.run(Printer({}).scan()), indent=2))
        except Exception as error:
            parser.exit(1, f"Bluetooth scan failed: {error_message(error)}\n")
        return
    app = create_app()
    print("Private print links (keep this computer running):", flush=True)
    for ip in ["127.0.0.1"] + local_ips():
        print(f"  http://{ip}:{args.port}/#token={app[STATE_KEY]['token']}", flush=True)
    web.run_app(app, host=args.host, port=args.port, access_log=None)


if __name__ == "__main__":
    main()
