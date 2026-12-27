"""Formatting must change the rendered label, never just the browser editor."""

from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer
from PIL import Image, ImageChops

from nelko_local_bridge import bridge, cli
from nelko_local_bridge.text_render import font


def render(text="Label", **options):
    return bridge.render(bridge.settings({"text": text, **options}))


def ink(image):
    return ImageChops.invert(image.convert("L")).getbbox()


class TextFormattingTests(unittest.TestCase):
    def test_fixed_point_sizes_change_printed_size(self):
        small, large = ink(render(font_size=6)), ink(render(font_size=12))
        self.assertGreater(large[2] - large[0], (small[2] - small[0]) * 1.7)
        self.assertGreater(large[3] - large[1], (small[3] - small[1]) * 1.7)

    def test_left_center_and_right_alignment_use_label_margins(self):
        left, center, right = [ink(render(font_size=10, text_align=align))
                               for align in ("left", "center", "right")]
        self.assertLessEqual(abs(left[0] - 6), 2)
        self.assertLessEqual(abs((center[0] + center[2]) / 2 - 160), 2)
        self.assertLessEqual(abs(right[2] - 314), 2)
        self.assertEqual(left[2] - left[0], right[2] - right[0])

    def test_font_families_and_every_style_combination_render_inside_margins(self):
        families = []
        for family in ("sans", "serif", "mono"):
            plain = render("Grüße\nBox 42", font_family=family)
            families.append(plain.tobytes())
            for bold, italic in ((True, False), (False, True), (True, True)):
                with self.subTest(family=family, bold=bold, italic=italic):
                    styled = render("Grüße\nBox 42", font_family=family, bold=bold,
                                    italic=italic, underline=True)
                    self.assertEqual(styled.mode, "1")
                    self.assertNotEqual(styled.tobytes(), plain.tobytes())
                    x1, y1, x2, y2 = ink(styled)
                    self.assertGreaterEqual(min(x1, y1), 6)
                    self.assertLessEqual(x2, styled.width - 6)
                    self.assertLessEqual(y2, styled.height - 6)
        self.assertEqual(len(set(families)), 3)

    def test_underline_adds_a_continuous_rule(self):
        plain, underlined = render(font_size=10), render(font_size=10, underline=True)
        self.assertGreater(underlined.convert("L").histogram()[0], plain.convert("L").histogram()[0])
        self.assertGreater(ink(underlined)[3] - ink(underlined)[1], ink(plain)[3] - ink(plain)[1])

    def test_line_spacing_changes_gap_without_changing_font_size(self):
        tight = ink(render("Box\nBox", font_size=8, line_spacing=0))
        wide = ink(render("Box\nBox", font_size=8, line_spacing=14))
        self.assertEqual(wide[3] - wide[1] - (tight[3] - tight[1]), 14)
        self.assertEqual(wide[2] - wide[0], tight[2] - tight[0])

    def test_auto_fit_succeeds_while_fixed_size_overflow_is_rejected(self):
        self.assertIsNotNone(ink(render("A long storage label")))
        with self.assertRaisesRegex(ValueError, "Reduce the font size"):
            render("A long storage label", font_size=24)
        with self.assertRaisesRegex(ValueError, "does not fit"):
            render("A", font_size=72)

    def test_invalid_formatting_is_rejected(self):
        invalid = [{"font_size": value} for value in (True, "12", None, -1, 5, 73, float("nan"), float("inf"))]
        invalid += [{"line_spacing": value} for value in (True, "3", -1, 21, 2.5, float("nan"))]
        invalid += [{"font_family": value} for value in (None, [], "comic")]
        invalid += [{"text_align": value} for value in (True, {}, "justify")]
        invalid += [{key: value} for key in ("bold", "italic", "underline") for value in (1, "false", None)]
        for options in invalid:
            with self.subTest(options=options), self.assertRaises(ValueError):
                bridge.settings({"text": "Label", **options})

    def test_cli_print_sends_formatting_and_preview_renders_same_pixels(self):
        args = ["--text", "Box", "--font-family", "mono", "--font-size", "10.5",
                "--align", "right", "--bold", "--italic", "--underline", "--line-spacing", "8"]
        with patch.object(cli, "request", return_value=b'{"sent":true}') as request, redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["print", *args]), 0)
        data = request.call_args.args[1]
        self.assertEqual((data["font_size"], data["font_family"], data["text_align"], data["line_spacing"]),
                         (10.5, "mono", "right", 8))
        self.assertTrue(data["bold"] and data["italic"] and data["underline"])
        with tempfile.TemporaryDirectory() as temporary, redirect_stdout(io.StringIO()):
            destination = Path(temporary) / "preview.png"
            self.assertEqual(cli.main(["preview", *args, "--output", str(destination)]), 0)
            with Image.open(destination) as image:
                self.assertEqual(image.tobytes(), bridge.render(bridge.settings(data)).tobytes())

    def test_cli_invalid_font_size_never_sends(self):
        with patch.object(cli, "request") as request, redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["print", "--text", "Label", "--font-size", "5"]), 1)
        request.assert_not_called()

    def test_font_fallback_does_not_silently_discard_requested_styles(self):
        font.cache_clear()
        self.addCleanup(font.cache_clear)
        with patch("nelko_local_bridge.text_render.Path.is_file", return_value=False):
            self.assertIsNotNone(ink(render()))
            with self.assertRaisesRegex(ValueError, "font is unavailable"):
                render(bold=True)


class TextFormattingApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.app = bridge.create_app({"token": "test-secret"}, state_file=Path(temporary.name) / "state.json")
        self.client = TestClient(TestServer(self.app))
        self.addAsyncCleanup(self.client.close)
        await self.client.start_server()
        self.headers = {"X-Print-Token": "test-secret"}

    async def test_styled_preview_print_and_history_reprint_use_identical_pixels(self):
        printer = self.app[bridge.PRINTER_KEY]
        printer.status = AsyncMock(return_value={"ready": True})
        printer.write = AsyncMock()
        data = {"text": "Kitchen\nBox 42", "font_family": "serif", "font_size": 9,
                "bold": True, "italic": True, "underline": True,
                "text_align": "left", "line_spacing": 0}
        response = await self.client.post("/api/preview", json=data, headers=self.headers)
        self.assertEqual(response.status, 200)
        preview = Image.open(io.BytesIO(await response.read()))
        printer.status.assert_not_awaited()
        self.assertFalse(self.app[bridge.HISTORY_KEY].path.exists())
        expected = preview.transpose(Image.Transpose.ROTATE_90).tobytes()
        with patch("nelko_local_bridge.bridge.asyncio.sleep", new_callable=AsyncMock):
            response = await self.client.post("/api/print", json=data, headers=self.headers)
            self.assertEqual(response.status, 200)
            entry = (await response.json())["history_id"]
            self.assertEqual(printer.write.await_args_list[-2].args[0], expected)
            response = await self.client.post(f"/api/history/{entry}/print", json={}, headers=self.headers)
            self.assertEqual(response.status, 200)
            self.assertEqual(printer.write.await_args_list[-2].args[0], expected)

    async def test_overflow_and_invalid_styles_cannot_connect_or_print(self):
        printer = self.app[bridge.PRINTER_KEY]
        printer.status = AsyncMock()
        printer.write = AsyncMock()
        for options in ({"font_size": 72}, {"font_size": 5}, {"bold": "true"}):
            response = await self.client.post("/api/print", json={"text": "Label", **options}, headers=self.headers)
            self.assertEqual(response.status, 400)
        printer.status.assert_not_awaited()
        printer.write.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
