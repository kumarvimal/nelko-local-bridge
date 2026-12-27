"""Mixed labels keep text and library art together through preview and reprints."""

from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer
from PIL import Image, ImageChops

from nelko_local_bridge import bridge, cli


def render(**options):
    return bridge.render(bridge.settings({"text": "Pets", "library_ids": ["dog", "cat"], **options}))


class CompositionTests(unittest.TestCase):
    def test_all_positions_keep_both_text_and_art_inside_white_margins(self):
        outputs = []
        for position in ("before", "after", "above", "below"):
            with self.subTest(position=position):
                image = render(image_position=position, icon_size_mm=3, font_size=8)
                self.assertEqual(image.size, (320, 96))
                self.assertEqual(image.mode, "1")
                ink = ImageChops.invert(image.convert("L"))
                x1, y1, x2, y2 = ink.getbbox()
                self.assertGreaterEqual(min(x1, y1), 6)
                self.assertLessEqual(x2, 314)
                self.assertLessEqual(y2, 90)
                self.assertGreater(ink.histogram()[255], 50)
                outputs.append(image.tobytes())
        self.assertEqual(len(set(outputs)), 4)

    def test_images_and_text_have_a_white_gap_and_do_not_overlap(self):
        # Two 3 mm icons occupy 52 dots; the label reserves a six-dot gap.
        for position, gap in (("before", (58, 6, 64, 90)), ("after", (256, 6, 262, 90))):
            with self.subTest(position=position):
                image = render(image_position=position, icon_size_mm=3, font_size=8)
                self.assertEqual(image.crop(gap).getextrema(), (255, 255))
        for position, gap in (("above", (6, 30, 314, 36)), ("below", (6, 60, 314, 66))):
            with self.subTest(position=position):
                image = render(image_position=position, icon_size_mm=3, font_size=8)
                self.assertEqual(image.crop(gap).getextrema(), (255, 255))

    def test_image_order_repeats_and_images_only(self):
        original = render(text="")
        reverse = render(text="", library_ids=["cat", "dog"])
        repeated = render(text="", library_ids=["dog", "dog"])
        self.assertNotEqual(original.tobytes(), reverse.tobytes())
        self.assertNotEqual(original.tobytes(), repeated.tobytes())
        self.assertEqual(repeated.crop((110, 0, 158, 96)).tobytes(), repeated.crop((162, 0, 210, 96)).tobytes())

    def test_requested_image_size_is_preserved(self):
        small = ImageChops.invert(render(text="", library_ids=["heart"], icon_size_mm=3).convert("L")).getbbox()
        large = ImageChops.invert(render(text="", library_ids=["heart"], icon_size_mm=6).convert("L")).getbbox()
        self.assertGreater(large[2] - large[0], (small[2] - small[0]) * 1.7)
        self.assertGreater(large[3] - large[1], (small[3] - small[1]) * 1.7)

    def test_text_formatting_changes_mixed_label(self):
        plain = render(font_size=10)
        styled = render(font_size=10, font_family="serif", bold=True, italic=True, underline=True)
        self.assertNotEqual(plain.tobytes(), styled.tobytes())
        # Both versions retain the exact same art at the left of the label.
        self.assertEqual(plain.crop((0, 0, 110, 96)).tobytes(), styled.crop((0, 0, 110, 96)).tobytes())

    def test_crowded_layout_and_fixed_text_overflow_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "Images do not fit"):
            render(length_mm=10)
        with self.assertRaisesRegex(ValueError, "Text and images do not fit"):
            render(font_size=72)
        self.assertEqual(render(library_ids=["dog"] * 8, length_mm=100, icon_size_mm=6).getextrema(), (0, 255))

    def test_invalid_compositions_are_rejected(self):
        invalid = [{"library_ids": value} for value in (None, "dog", [], {}, ["dog"] * 9, ["missing"], [None], ["../state.json"])]
        invalid += [{"image_position": value} for value in (None, [], "inside")]
        invalid += [{"icon_size_mm": value} for value in (True, "6", None, 2, 11, float("nan"), float("inf"))]
        invalid += [{"image": "abcd"}, {"library_id": "dog"}, {"text": "x" * 501}, {"bold": "true"}]
        for options in invalid:
            with self.subTest(options=options), self.assertRaises(ValueError):
                bridge.settings({"text": "Pets", "library_ids": ["dog"], **options})

    def test_cli_mixed_preview_and_print_preserve_order_and_settings(self):
        args = ["--text", "Pets", "--add-library", "dog", "--add-library", "cat",
                "--add-library", "dog", "--image-position", "after", "--icon-size", "3.5", "--bold"]
        with patch.object(cli, "request", return_value=b'{"sent":true}') as request, redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["print", *args]), 0)
        data = request.call_args.args[1]
        self.assertEqual(data["library_ids"], ["dog", "cat", "dog"])
        self.assertEqual((data["image_position"], data["icon_size_mm"], data["bold"]), ("after", 3.5, True))
        with tempfile.TemporaryDirectory() as temporary, redirect_stdout(io.StringIO()), patch.object(cli, "request") as request:
            path = Path(temporary) / "mixed.png"
            self.assertEqual(cli.main(["preview", *args, "--output", str(path)]), 0)
            with Image.open(path) as image:
                self.assertEqual(image.tobytes(), bridge.render(bridge.settings(data)).tobytes())
            request.assert_not_called()

    def test_cli_add_library_requires_text_and_valid_ids(self):
        for args in (["--library", "dog", "--add-library", "cat"],
                     ["--text", "Pets", "--add-library", "missing"]):
            with self.subTest(args=args), patch.object(cli, "request") as request, redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(["print", *args]), 1)
                request.assert_not_called()


class CompositionApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.app = bridge.create_app({"token": "test-secret"}, state_file=Path(temporary.name) / "state.json")
        self.client = TestClient(TestServer(self.app))
        self.addAsyncCleanup(self.client.close)
        await self.client.start_server()
        self.headers = {"X-Print-Token": "test-secret"}
        self.printer = self.app[bridge.PRINTER_KEY]
        self.printer.status = AsyncMock(return_value={"ready": True})
        self.printer.write = AsyncMock()

    async def test_preview_print_and_history_reprint_preserve_the_full_bitmap(self):
        data = {"text": "Pets", "library_ids": ["dog", "cat"], "bold": True, "image_position": "after"}
        response = await self.client.post("/api/preview", json=data, headers=self.headers)
        self.assertEqual(response.status, 200)
        preview = Image.open(io.BytesIO(await response.read()))
        expected = preview.transpose(Image.Transpose.ROTATE_90).tobytes()
        self.printer.status.assert_not_awaited()
        self.assertFalse(self.app[bridge.HISTORY_KEY].path.exists())
        with patch("nelko_local_bridge.bridge.asyncio.sleep", new_callable=AsyncMock):
            response = await self.client.post("/api/print", json=data, headers=self.headers)
            self.assertEqual(response.status, 200)
            entry = (await response.json())["history_id"]
            self.assertEqual(self.printer.write.await_args_list[-2].args[0], expected)
            saved = self.app[bridge.HISTORY_KEY].get(entry)
            self.assertEqual((saved["title"], saved["kind"]), ("Pets", "mixed"))
            response = await self.client.post(f"/api/history/{entry}/print", json={}, headers=self.headers)
            self.assertEqual(response.status, 200)
            self.assertEqual(self.printer.write.await_args_list[-2].args[0], expected)

    async def test_images_only_history_uses_image_names(self):
        with patch("nelko_local_bridge.bridge.asyncio.sleep", new_callable=AsyncMock):
            response = await self.client.post("/api/print", json={"library_ids": ["dog", "cat"]}, headers=self.headers)
        self.assertEqual(response.status, 200)
        saved = self.app[bridge.HISTORY_KEY].get((await response.json())["history_id"])
        self.assertEqual((saved["title"], saved["kind"]), ("Dog, Cat", "mixed"))

    async def test_invalid_or_overflowing_composition_never_connects(self):
        for options in ({"library_ids": []}, {"library_ids": ["missing"]}, {"font_size": 72}, {"length_mm": 10}):
            response = await self.client.post("/api/print", json={"text": "Pets", "library_ids": ["dog", "cat"], **options}, headers=self.headers)
            self.assertEqual(response.status, 400)
        self.printer.status.assert_not_awaited()
        self.printer.write.assert_not_awaited()

    async def test_mixed_preview_and_print_require_authentication(self):
        for endpoint in ("preview", "print"):
            response = await self.client.post("/api/" + endpoint, json={"text": "Pets", "library_ids": ["dog"]})
            self.assertEqual(response.status, 401)
        self.printer.status.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
