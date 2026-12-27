import io
import json
from types import SimpleNamespace
import unittest
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, call, patch

from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

from nelko_local_bridge import bridge


class AddressTests(unittest.TestCase):
    def test_linux_links_use_interface_addresses_without_loopback_or_duplicates(self):
        interfaces = [{"addr_info": [
            {"family": "inet", "local": "192.168.1.25"},
            {"family": "inet", "local": "127.0.0.1"},
            {"family": "inet", "local": "192.168.1.25"},
            {"family": "inet", "local": "169.254.1.10"},
            {"family": "inet", "local": "not-an-address"}]}]
        with patch("nelko_local_bridge.bridge.sys.platform", "linux"), \
             patch("nelko_local_bridge.bridge.subprocess.check_output", return_value=json.dumps(interfaces)):
            self.assertEqual(bridge.local_ips(), ["192.168.1.25"])

    def test_missing_linux_ip_tool_does_not_prevent_server_start(self):
        with patch("nelko_local_bridge.bridge.sys.platform", "linux"), \
             patch("nelko_local_bridge.bridge.subprocess.check_output", side_effect=FileNotFoundError):
            self.assertEqual(bridge.local_ips(), [])


class LabelTests(unittest.TestCase):
    def test_p21_bitmap_polarity_and_geometry(self):
        label = bridge.settings({"text": "Test"})
        image = Image.new("1", (320, 96), 1)
        image.putpixel((0, 0), 0)
        job = bridge.print_commands(label, image)
        header, payload = job.split(b"BITMAP 0,0,12,320,1,", 1)
        self.assertIn(b"SIZE 14 mm,40 mm\r\n", header)
        self.assertTrue(payload.endswith(b"\r\nPRINT 1\r\n"))
        raw = payload[:-len(b"\r\nPRINT 1\r\n")]
        self.assertEqual(len(raw), 12 * 320)
        self.assertEqual(raw.count(b"\xff"), 3839)
        # A pixel at the preview's top left rotates to the last row, first bit.
        self.assertEqual(raw[-12], 0x7f)

    def test_render_has_ink_and_white_margins(self):
        image = bridge.render(bridge.settings({"text": "Grüße\nBox 42"}))
        self.assertEqual(image.size, (320, 96))
        self.assertEqual(image.mode, "1")
        self.assertEqual(image.getextrema(), (0, 255))
        self.assertEqual(image.getpixel((0, 0)), 255)

    def test_reject_invalid_or_injected_settings(self):
        for invalid in ({"copies": 1.5}, {"copies": True}, {"density": 999},
                        {"length_mm": float("nan")}, {"gap_mm": "5\r\nPRINT 100"},
                        {"text": " "}, {"text": ["test"]}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                bridge.settings({"text": "Test", **invalid})


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_delayed_discovery_reuses_remembered_printer(self):
        printer = bridge.Printer({"printer": "known-device"})
        device = SimpleNamespace(address="known-device", name="P21")
        client = SimpleNamespace(connect=AsyncMock(), start_notify=AsyncMock(),
                                 disconnect=AsyncMock(),
                                 services=SimpleNamespace(get_characteristic=lambda _: None))

        async def scan():
            printer.devices[device.address] = device
            return [{"id": device.address, "name": device.name}]

        printer.scan = scan
        with patch("nelko_local_bridge.bridge.BleakScanner.find_device_by_address", new_callable=AsyncMock, return_value=None), \
             patch("nelko_local_bridge.bridge.BleakClient", return_value=client) as factory, patch("nelko_local_bridge.bridge.save_state"):
            await printer.connect()
        factory.assert_called_once_with(device, timeout=20)
        client.connect.assert_awaited_once()
        self.assertIs(printer.client, client)

    async def test_pacing_keeps_every_packet_within_twenty_bytes(self):
        printer = bridge.Printer({})
        printer.client = AsyncMock()
        data = bytes(range(255))
        with patch("nelko_local_bridge.bridge.asyncio.sleep", new_callable=AsyncMock) as sleep:
            await printer.write(data)
        chunks = [call.args[1] for call in printer.client.write_gatt_char.call_args_list]
        self.assertEqual(b"".join(chunks), data)
        self.assertTrue(all(len(chunk) <= 20 for chunk in chunks))
        self.assertEqual(sleep.await_count, len(chunks))
        self.assertTrue(all(call.kwargs == {"response": False}
                            for call in printer.client.write_gatt_char.call_args_list))

    async def test_query_discards_old_notifications_and_joins_fragments(self):
        printer = bridge.Printer({})
        printer.replies.put_nowait(b"old")

        async def send(_command):
            printer.replies.put_nowait(b"BAT")
            printer.replies.put_nowait(b"TERY \x85\x00\r\n")

        printer.write = send
        self.assertEqual(await printer.query(b"BATTERY?\r\n", 12), b"BATTERY \x85\x00\r\n")

    async def test_battery_and_roll_decode(self):
        printer = bridge.Printer({"printer": "device"})
        printer.connect = AsyncMock()
        printer.query = AsyncMock(side_effect=[
            b"\x00", b"BATTERY \x85\x00\r\n", bytes.fromhex("000c011203000301121215280f0eed03")])
        info = await printer.status()
        self.assertTrue(info["ready"])
        self.assertEqual(info["battery"], 85)
        self.assertEqual(info["roll"], {"width_mm": 14, "length_mm": 40})
        self.assertEqual(printer.query.await_args_list, [
            call(b"\x1b!?\r\n", 1), call(b"BATTERY?\r\n", 12), call(b"\x1b!o\r\n", 16)])


class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        state_file = Path(temporary.name) / "state.json"
        self.app = bridge.create_app({"token": "test-secret"}, state_file=state_file)
        self.client = TestClient(TestServer(self.app))
        self.addAsyncCleanup(self.client.close)
        await self.client.start_server()
        self.headers = {"X-Print-Token": "test-secret"}

    async def test_unauthenticated_request_cannot_print(self):
        self.app[bridge.PRINTER_KEY].write = AsyncMock()
        response = await self.client.post("/api/print", json={"text": "Test"})
        self.assertEqual(response.status, 401)
        self.app[bridge.PRINTER_KEY].write.assert_not_awaited()

    async def test_preview_is_png_and_does_not_connect(self):
        self.app[bridge.PRINTER_KEY].connect = AsyncMock()
        response = await self.client.post("/api/preview", json={"text": "Test"}, headers=self.headers)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.content_type, "image/png")
        self.assertEqual(Image.open(io.BytesIO(await response.read())).size, (320, 96))
        self.app[bridge.PRINTER_KEY].connect.assert_not_awaited()

    async def test_printer_error_blocks_job(self):
        printer = self.app[bridge.PRINTER_KEY]
        printer.status = AsyncMock(return_value={"ready": False, "status": "No paper"})
        printer.write = AsyncMock()
        response = await self.client.post("/api/print", json={"text": "Test"}, headers=self.headers)
        self.assertEqual(response.status, 400)
        printer.write.assert_not_awaited()

    async def test_lost_connection_does_not_retry_job(self):
        printer = self.app[bridge.PRINTER_KEY]
        printer.status = AsyncMock(return_value={"ready": True})
        printer.write = AsyncMock(side_effect=RuntimeError("link lost"))
        with self.assertLogs(level="ERROR"):
            response = await self.client.post("/api/print", json={"text": "Test"}, headers=self.headers)
        self.assertEqual(response.status, 503)
        self.assertIn("check it before trying again", (await response.json())["error"])
        self.assertEqual(printer.write.await_count, 1)

    async def test_success_only_claims_job_was_sent(self):
        printer = self.app[bridge.PRINTER_KEY]
        printer.status = AsyncMock(return_value={"ready": True})
        printer.write = AsyncMock()
        with patch("nelko_local_bridge.bridge.asyncio.sleep", new_callable=AsyncMock):
            response = await self.client.post("/api/print", json={"text": "Test"}, headers=self.headers)
        result = await response.json()
        self.assertTrue(result["sent"])
        self.assertEqual(result["copies"], 1)
        self.assertIn("history_id", result)
        self.assertEqual(printer.write.await_args_list[-1], call(b"\r\nPRINT 1\r\n"))


if __name__ == "__main__":
    unittest.main()
