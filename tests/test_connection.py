import asyncio
from types import SimpleNamespace
import unittest
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer

from nelko_local_bridge import bridge

BATTERY = b"BATTERY \x99\x00\r\n"
ROLL = bytes.fromhex("000c011203000301121215280f0eed03")


class ConnectionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        state_file = Path(temporary.name) / "state.json"
        self.app = bridge.create_app({"token": "test-secret", "printer": "known-p21"}, state_file=state_file)
        self.printer = self.app[bridge.PRINTER_KEY]
        self.client = TestClient(TestServer(self.app))
        self.addAsyncCleanup(self.client.close)
        await self.client.start_server()
        self.headers = {"X-Print-Token": "test-secret"}

    def connected_printer(self, status=0):
        self.printer.client = SimpleNamespace(is_connected=True, disconnect=AsyncMock())
        self.printer.query = AsyncMock(side_effect=[bytes([status]), BATTERY, ROLL])

    async def connection(self):
        response = await self.client.get("/api/connection", headers=self.headers)
        self.assertEqual(response.status, 200)
        return await response.json()

    async def test_passive_poll_never_connects_a_disconnected_printer(self):
        self.printer.connect = AsyncMock()
        result = await self.connection()
        self.assertFalse(result["connected"])
        self.assertFalse(result["ready"])
        self.assertEqual(result["status"], "Disconnected")
        self.printer.connect.assert_not_awaited()

    async def test_connected_poll_refreshes_and_shares_cache_between_browsers(self):
        self.connected_printer()
        self.printer.connect = AsyncMock()
        first = await self.connection()
        second = await self.connection()
        self.assertTrue(first["connected"])
        self.assertTrue(first["ready"])
        self.assertEqual(first["status"], "Ready")
        self.assertEqual(first["battery"], 99)
        self.assertEqual(first, second)
        self.assertEqual(self.printer.query.await_count, 3)
        self.printer.connect.assert_not_awaited()

    async def test_reported_busy_and_ready_states_are_used_without_guessing_completion(self):
        self.connected_printer(status=32)
        result = await self.connection()
        self.assertEqual(result["status"], "Busy")
        self.assertFalse(result["ready"])
        self.assertEqual(result["activity"], "idle")
        self.printer.checked_at = 0
        self.printer.query.side_effect = [b"\x00", BATTERY, ROLL]
        result = await self.connection()
        self.assertTrue(result["ready"])
        self.assertEqual(result["status"], "Ready")

    async def test_lost_bluetooth_link_does_not_show_cached_ready_or_battery(self):
        self.connected_printer()
        await self.connection()
        self.printer.client.is_connected = False
        result = await self.connection()
        self.assertFalse(result["connected"])
        self.assertFalse(result["ready"])
        self.assertEqual(result["status"], "Disconnected")
        self.assertNotIn("battery", result)
        self.assertEqual(self.printer.query.await_count, 3)

    async def test_poll_timeout_displays_unavailable_instead_of_stale_ready(self):
        self.connected_printer()
        await self.connection()
        self.printer.checked_at = 0
        self.printer.query.side_effect = asyncio.TimeoutError()
        with self.assertLogs(level="WARNING"):
            result = await self.connection()
        self.assertTrue(result["connected"])
        self.assertFalse(result["ready"])
        self.assertEqual(result["status"], "Status unavailable")
        self.assertIn("did not reply", result["error"])

    async def test_explicit_status_failure_invalidates_ready_without_immediate_poll_retry(self):
        self.connected_printer()
        await self.connection()
        self.printer.query.side_effect = asyncio.TimeoutError()
        with self.assertLogs(level="ERROR"):
            response = await self.client.get("/api/status", headers=self.headers)
        self.assertEqual(response.status, 503)
        result = await self.connection()
        self.assertFalse(result["ready"])
        self.assertEqual(result["status"], "Status unavailable")
        self.assertEqual(self.printer.query.await_count, 4)

    async def test_disconnect_releases_link_and_keeps_selected_printer(self):
        self.connected_printer()
        await self.connection()
        client = self.printer.client
        response = await self.client.post("/api/disconnect", json={}, headers=self.headers)
        self.assertEqual(response.status, 200)
        self.assertFalse((await response.json())["connected"])
        client.disconnect.assert_awaited_once()
        self.assertIsNone(self.printer.client)
        self.assertEqual(self.printer.state["printer"], "known-p21")
        self.printer.connect = AsyncMock()
        result = await self.connection()
        self.assertFalse(result["connected"])
        self.printer.connect.assert_not_awaited()

    async def test_failed_disconnect_preserves_a_still_connected_client(self):
        self.connected_printer()
        await self.connection()
        client = self.printer.client
        client.disconnect.side_effect = RuntimeError("Disconnect failed")
        try:
            with self.assertLogs(level="ERROR"):
                response = await self.client.post("/api/disconnect", json={}, headers=self.headers)
            self.assertEqual(response.status, 503)
            self.assertIs(self.printer.client, client)
            self.assertTrue((await self.connection())["connected"])
            self.assertEqual(self.printer.activity, "idle")
        finally:
            client.disconnect.side_effect = None

    async def test_failed_close_does_not_hide_partial_print_warning(self):
        self.connected_printer()
        client = self.printer.client
        client.disconnect.side_effect = RuntimeError("Disconnect failed")
        self.printer.write = AsyncMock(side_effect=RuntimeError("Write failed"))
        try:
            with self.assertLogs(level="WARNING"):
                response = await self.client.post("/api/print", json={"text": "Test"}, headers=self.headers)
            self.assertEqual(response.status, 503)
            self.assertIn("label may have started", (await response.json())["error"])
            self.printer.write.assert_awaited_once()
            self.assertEqual(self.printer.activity, "idle")
        finally:
            client.disconnect.side_effect = None

    async def test_disconnect_requires_private_token(self):
        self.connected_printer()
        response = await self.client.post("/api/disconnect", json={})
        self.assertEqual(response.status, 401)
        self.printer.client.disconnect.assert_not_awaited()

    async def test_poll_and_disconnect_cannot_interrupt_a_bitmap_transfer(self):
        self.connected_printer()
        started = asyncio.Event()
        release = asyncio.Event()

        async def write(_data):
            started.set()
            await release.wait()

        self.printer.write = AsyncMock(side_effect=write)
        with patch("nelko_local_bridge.bridge.asyncio.sleep", new_callable=AsyncMock):
            job = asyncio.create_task(self.client.post("/api/print", json={"text": "Test"}, headers=self.headers))
            try:
                await asyncio.wait_for(started.wait(), timeout=1)
                result = await asyncio.wait_for(self.connection(), timeout=0.5)
                self.assertEqual(result["activity"], "sending")
                self.assertEqual(result["status"], "Sending label…")
                self.assertFalse(result["ready"])
                self.assertEqual(self.printer.query.await_count, 3)
                response = await self.client.post("/api/disconnect", json={}, headers=self.headers)
                self.assertEqual(response.status, 409)
                self.printer.client.disconnect.assert_not_awaited()
            finally:
                release.set()
                response = await asyncio.wait_for(job, timeout=1)
        self.assertEqual(response.status, 200)
        self.assertEqual(self.printer.activity, "idle")
        self.assertEqual(self.printer.checked_at, 0)


if __name__ == "__main__":
    unittest.main()
