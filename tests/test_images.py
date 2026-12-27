import base64
import io
import unittest
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer
from PIL import Image, ImageChops

from nelko_local_bridge import bridge
from nelko_local_bridge.image_input import MAX_IMAGE_BYTES, decode_image, encode_image_file


def encoded(image, format="PNG", **options):
    buffer = io.BytesIO()
    image.save(buffer, format=format, **options)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def rendered(image, **options):
    return bridge.render(bridge.settings({"image": encoded(image), **options}))


class ImageTests(unittest.TestCase):
    def test_transparency_prints_white_and_fit_preserves_shape_and_margins(self):
        picture = Image.new("RGBA", (20, 20), (0, 0, 0, 0))
        for x in range(5, 15):
            for y in range(5, 15):
                picture.putpixel((x, y), (0, 0, 0, 255))
        image = rendered(picture)
        ink = ImageChops.invert(image.convert("L")).getbbox()
        self.assertEqual(image.size, (320, 96))
        self.assertEqual(image.mode, "1")
        self.assertEqual(image.getpixel((116, 4)), 255)
        self.assertEqual(image.getpixel((160, 48)), 0)
        self.assertEqual(ink[2] - ink[0], ink[3] - ink[1])
        self.assertEqual(image.getpixel((0, 0)), 255)

    def test_cover_fills_canvas_and_clockwise_rotation_changes_orientation(self):
        picture = Image.new("RGB", (40, 20), "white")
        for x in range(20):
            for y in range(20):
                picture.putpixel((x, y), (0, 0, 0))
        image = rendered(picture, image_fit="cover")
        self.assertEqual(image.getpixel((0, 0)), 0)
        self.assertEqual(image.getpixel((319, 95)), 255)
        rotated = rendered(picture, image_fit="cover", image_rotation=90)
        self.assertEqual(rotated.getpixel((160, 0)), 0)
        self.assertEqual(rotated.getpixel((160, 95)), 255)

    def test_photo_dithering_preserves_midtones_as_dots(self):
        picture = Image.new("RGB", (80, 80), (160, 160, 160))
        sharp = rendered(picture, image_fit="cover")
        dithered = rendered(picture, image_fit="cover", image_mode="dither")
        self.assertEqual(sharp.getextrema(), (255, 255))
        self.assertEqual(dithered.getextrema(), (0, 255))
        black = dithered.convert("L").histogram()[0]
        self.assertTrue(0.25 < black / (320 * 96) < 0.5)

    def test_supported_formats_and_exif_orientation(self):
        picture = Image.new("RGB", (40, 20), "black")
        for format in ("PNG", "JPEG", "WEBP", "GIF"):
            with self.subTest(format=format):
                image = bridge.render(bridge.settings({"image": encoded(picture, format)}))
                self.assertEqual(image.getextrema(), (0, 255))
        exif = Image.Exif()
        exif[274] = 6  # Camera orientation: rotate 90 degrees clockwise.
        image = bridge.render(bridge.settings({"image": encoded(picture, "JPEG", exif=exif)}))
        ink = ImageChops.invert(image.convert("L")).getbbox()
        self.assertEqual((ink[2] - ink[0], ink[3] - ink[1]), (44, 88))

    def test_animation_uses_only_first_frame(self):
        first = Image.new("RGB", (20, 20), "black")
        second = Image.new("RGB", (20, 20), "white")
        image = bridge.render(bridge.settings({"image": encoded(first, "GIF", save_all=True,
                                                               append_images=[second])}))
        self.assertEqual(image.getpixel((160, 48)), 0)

    def test_invalid_images_and_bounded_decoding(self):
        for value in ("not base64!", "", "data:image/svg+xml;base64,PHN2Zy8+", "https://example.com/image.png"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                decode_image(value)
        with self.assertRaisesRegex(ValueError, "5 MiB"):
            decode_image(base64.b64encode(bytes(MAX_IMAGE_BYTES + 1)).decode())
        with self.assertRaisesRegex(ValueError, "Cannot read"):
            bridge.render(bridge.settings({"image": base64.b64encode(b"not an image").decode()}))
        with patch("nelko_local_bridge.bridge.MAX_IMAGE_PIXELS", 100), self.assertRaisesRegex(ValueError, "20 megapixels"):
            rendered(Image.new("RGB", (20, 20)))

    def test_image_settings_reject_mixed_content_and_invalid_options(self):
        sample = encode_image_file(bridge.ROOT / "assets" / "openmoji-rocket.png")
        self.assertTrue(decode_image("data:image/png;base64," + sample).startswith(b"\x89PNG"))
        for options in ({"text": "also text"}, {"image_fit": "stretch"}, {"image_mode": "color"},
                        {"image_rotation": True}, {"image_rotation": 90.0}, {"image_rotation": 45}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                bridge.settings({"image": sample, **options})


class ImageApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        state_file = Path(temporary.name) / "state.json"
        self.app = bridge.create_app({"token": "test-secret"}, state_file=state_file)
        self.client = TestClient(TestServer(self.app))
        self.addAsyncCleanup(self.client.close)
        await self.client.start_server()
        self.headers = {"X-Print-Token": "test-secret"}
        self.sample = encode_image_file(bridge.ROOT / "assets" / "openmoji-rocket.png")

    async def test_real_sample_preview_and_print_use_identical_bitmap(self):
        printer = self.app[bridge.PRINTER_KEY]
        printer.status = AsyncMock(return_value={"ready": True})
        printer.write = AsyncMock()
        data = {"image": self.sample, "image_rotation": 90, "image_mode": "dither"}
        response = await self.client.post("/api/preview", json=data, headers=self.headers)
        self.assertEqual(response.status, 200)
        preview = Image.open(io.BytesIO(await response.read()))
        printer.status.assert_not_awaited()
        with patch("nelko_local_bridge.bridge.asyncio.sleep", new_callable=AsyncMock):
            response = await self.client.post("/api/print", json=data, headers=self.headers)
        result = await response.json()
        self.assertTrue(result["sent"])
        self.assertEqual(result["copies"], 1)
        self.assertIn("history_id", result)
        expected = preview.transpose(Image.Transpose.ROTATE_90).tobytes()
        self.assertEqual(printer.write.await_args_list[-2].args[0], expected)
        self.assertEqual(printer.write.await_args_list[-1].args[0], b"\r\nPRINT 1\r\n")

    async def test_bad_image_cannot_connect_or_print(self):
        printer = self.app[bridge.PRINTER_KEY]
        printer.status = AsyncMock()
        response = await self.client.post("/api/print", json={"image": "invalid!"}, headers=self.headers)
        self.assertEqual(response.status, 400)
        self.assertIn("base64", (await response.json())["error"])
        printer.status.assert_not_awaited()

    async def test_oversized_request_has_a_json_error(self):
        self.app._client_max_size = 100
        response = await self.client.post("/api/preview", json={"image": self.sample}, headers=self.headers)
        self.assertEqual(response.status, 413)
        self.assertIn("5 MiB", (await response.json())["error"])

    async def test_sample_and_credits_are_available_without_internet_or_token(self):
        response = await self.client.get("/assets/openmoji-rocket.png")
        self.assertEqual(response.status, 200)
        self.assertEqual(await response.read(), decode_image(self.sample))
        response = await self.client.get("/assets/NOTICE.txt")
        self.assertIn("CC BY-SA 4.0", await response.text())
        response = await self.client.get("/assets/.local-state.json")
        self.assertEqual(response.status, 404)


if __name__ == "__main__":
    unittest.main()
