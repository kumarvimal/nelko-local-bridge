from contextlib import redirect_stdout
import asyncio
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

from nelko_local_bridge import bridge, cli, library
from nelko_local_bridge.history import HistoryStore


class LibraryTests(unittest.TestCase):
    def test_all_catalog_artwork_is_bundled_unchanged_and_renders_with_ink(self):
        self.assertEqual(len(library.images()), 48)
        self.assertEqual(len({entry["id"] for entry in library.images()}), 48)
        self.assertEqual({entry["category"] for entry in library.images()}, {"Animals", "Nature", "Symbols", "Everyday"})
        for entry in library.images():
            with self.subTest(image=entry["id"]):
                content = (library.ASSETS / entry["filename"]).read_bytes()
                self.assertEqual(hashlib.sha256(content).hexdigest(), entry["sha256"])
                image = bridge.render(bridge.settings({"library_id": entry["id"]}))
                self.assertEqual(image.size, (320, 96))
                self.assertEqual(image.mode, "1")
                self.assertEqual(image.getextrema(), (0, 255))

    def test_cli_library_and_offline_preview(self):
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(["library", "--json"]), 0)
        self.assertEqual(len(json.loads(output.getvalue())["images"]), 48)
        with tempfile.TemporaryDirectory() as temporary, redirect_stdout(io.StringIO()), \
             patch.object(cli, "request", side_effect=AssertionError("preview used HTTP")):
            path = Path(temporary) / "cat.png"
            self.assertEqual(cli.main(["preview", "--library", "cat", "--output", str(path)]), 0)
            with Image.open(path) as image:
                self.assertEqual(image.getextrema(), (0, 255))

    def test_cli_print_sends_one_library_source(self):
        with patch.object(cli, "request", return_value=b'{"sent":true}') as request, redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["print", "--library", "dog"]), 0)
        data = request.call_args.args[1]
        self.assertEqual(data["library_id"], "dog")
        self.assertNotIn("image", data)
        self.assertNotIn("text", data)


class LibraryHistoryApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.app = bridge.create_app({"token": "test-secret"}, state_file=Path(temporary.name) / "state.json")
        self.store = self.app[bridge.HISTORY_KEY]
        self.printer = self.app[bridge.PRINTER_KEY]
        self.printer.status = AsyncMock(return_value={"ready": True})
        self.printer.write = AsyncMock()
        self.client = TestClient(TestServer(self.app))
        self.addAsyncCleanup(self.client.close)
        await self.client.start_server()
        self.headers = {"X-Print-Token": "test-secret"}

    async def send(self, data=None):
        with patch("nelko_local_bridge.bridge.asyncio.sleep", new_callable=AsyncMock):
            response = await self.client.post("/api/print", json=data or {"library_id": "dog"}, headers=self.headers)
        self.assertEqual(response.status, 200)
        return await response.json()

    async def test_library_catalog_and_assets_work_locally(self):
        response = await self.client.get("/api/library", headers=self.headers)
        images = (await response.json())["images"]
        self.assertEqual(len(images), 48)
        dog = next(image for image in images if image["id"] == "dog")
        response = await self.client.get(dog["src"])
        self.assertEqual(response.status, 200)
        self.assertTrue((await response.read()).startswith(b"\x89PNG"))
        self.assertFalse(self.store.path.exists())

    async def test_preview_does_not_save_history_or_connect(self):
        response = await self.client.post("/api/preview", json={"library_id": "cat"}, headers=self.headers)
        self.assertEqual(response.status, 200)
        self.printer.status.assert_not_awaited()
        self.assertFalse(self.store.path.exists())

    async def test_invalid_or_mixed_library_source_cannot_print(self):
        for data in ({"library_id": "../state.json"}, {"library_id": "dog", "text": "also text"},
                     {"library_id": "cat", "image": "abcd"}):
            with self.subTest(data=data):
                response = await self.client.post("/api/print", json=data, headers=self.headers)
                self.assertEqual(response.status, 400)
        self.printer.status.assert_not_awaited()

    async def test_saved_image_and_reprint_preserve_the_exact_bitmap(self):
        result = await self.send({"library_id": "dog", "copies": 2})
        identifier = result["history_id"]
        original = self.printer.write.await_args_list[-2].args[0]
        response = await self.client.get("/api/history", headers=self.headers)
        entry = (await response.json())["entries"][0]
        self.assertEqual((entry["title"], entry["kind"], entry["copies"]), ("Dog", "library", 2))
        self.assertNotIn("image", entry)
        response = await self.client.get(f"/api/history/{identifier}/image", headers=self.headers)
        image_bytes = await response.read()
        saved = Image.open(io.BytesIO(image_bytes))
        self.assertEqual(saved.transpose(Image.Transpose.ROTATE_90).tobytes(), original)
        self.assertEqual(HistoryStore(self.store.path).get(identifier)["image"], image_bytes)
        self.assertEqual(self.store.path.stat().st_mode & 0o777, 0o600)
        with patch("nelko_local_bridge.bridge.asyncio.sleep", new_callable=AsyncMock):
            response = await self.client.post(f"/api/history/{identifier}/print", json={}, headers=self.headers)
        self.assertEqual(response.status, 200)
        self.assertEqual(self.printer.write.await_args_list[-2].args[0], original)
        self.assertEqual(self.printer.write.await_args_list[-1].args[0], b"\r\nPRINT 1\r\n")
        self.assertEqual(len(self.store.list()["entries"]), 2)

    async def test_history_images_and_mutations_require_authentication(self):
        identifier = (await self.send())["history_id"]
        for method, path in [("GET", "/api/history"), ("GET", f"/api/history/{identifier}/image"),
                             ("POST", f"/api/history/{identifier}/print"), ("DELETE", f"/api/history/{identifier}"),
                             ("DELETE", "/api/history")]:
            response = await self.client.request(method, path, json={} if method == "POST" else None)
            self.assertEqual(response.status, 401)
        self.assertEqual(len(self.store.list()["entries"]), 1)

    async def test_delete_and_clear_remove_saved_images_and_reprint_sources(self):
        first = (await self.send())["history_id"]
        second = (await self.send({"library_id": "cat"}))["history_id"]
        response = await self.client.delete(f"/api/history/{first}", headers=self.headers)
        self.assertEqual(response.status, 200)
        response = await self.client.get(f"/api/history/{first}/image", headers=self.headers)
        self.assertEqual(response.status, 404)
        response = await self.client.post(f"/api/history/{first}/print", json={}, headers=self.headers)
        self.assertEqual(response.status, 404)
        response = await self.client.delete("/api/history", headers=self.headers)
        self.assertEqual((await response.json())["deleted"], 1)
        self.assertEqual(self.store.list()["entries"], [])
        response = await self.client.get(f"/api/history/{second}/image", headers=self.headers)
        self.assertEqual(response.status, 404)

    async def test_failed_transfer_is_not_recorded_as_sent(self):
        self.printer.write.side_effect = RuntimeError("Connection lost")
        with self.assertLogs(level="ERROR"):
            response = await self.client.post("/api/print", json={"library_id": "dog"}, headers=self.headers)
        self.assertEqual(response.status, 503)
        self.assertEqual(self.store.list()["entries"], [])

    async def test_history_failure_cannot_turn_a_sent_job_into_a_retryable_print_failure(self):
        with patch.object(self.store, "add", side_effect=OSError("Disk full")), self.assertLogs(level="ERROR"):
            result = await self.send()
        self.assertTrue(result["sent"])
        self.assertFalse(result["history_saved"])
        self.assertIn("Label sent", result["warning"])
        self.assertEqual(self.printer.write.await_args_list[-1].args[0], b"\r\nPRINT 1\r\n")

    async def test_history_pagination_and_invalid_bounds(self):
        label = bridge.settings({"library_id": "star"})
        image = bridge.render(label)
        for number in range(4):
            self.store.add(label, image, f"Star {number}", "library")
        first = self.store.list(limit=2)
        second = self.store.list(limit=2, offset=2)
        self.assertTrue(first["has_more"])
        self.assertFalse(second["has_more"])
        self.assertFalse({e["id"] for e in first["entries"]} & {e["id"] for e in second["entries"]})
        for query in ("limit=0", "limit=51", "offset=-1", "limit=hello"):
            response = await self.client.get("/api/history?" + query, headers=self.headers)
            self.assertEqual(response.status, 400)


if __name__ == "__main__":
    unittest.main()
