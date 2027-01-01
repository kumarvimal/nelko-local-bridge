"""Typed Unicode emoji must use artwork, including on hosts without emoji fonts."""

from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
import zipfile

from aiohttp.test_utils import TestClient, TestServer
from PIL import Image, ImageChops

from nelko_local_bridge import bridge, cli, emoji_art


def document(text):
    return {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}]}


class EmojiTests(unittest.TestCase):
    def test_release_archive_is_unmodified_and_matches_its_metadata(self):
        metadata = json.loads((bridge.ROOT / 'assets/emoji.json').read_text())
        self.assertEqual(hashlib.sha256(emoji_art.ARCHIVE.read_bytes()).hexdigest(), metadata['sha256'])
        with zipfile.ZipFile(emoji_art.ARCHIVE) as archive:
            self.assertEqual(len(archive.namelist()), metadata['entries'])
            self.assertIn('1F981.png', archive.namelist())

    def test_lion_is_rendered_from_artwork_instead_of_a_missing_font_glyph(self):
        image = bridge.render(bridge.settings({"text": "🦁"}))
        with zipfile.ZipFile(emoji_art.ARCHIVE) as archive, Image.open(io.BytesIO(archive.read('1F981.png'))) as source:
            expected = Image.new('RGBA', (72, 72), 'white')
            expected.alpha_composite(source.convert('RGBA'))
            expected = expected.convert('L').point(lambda p: 255 if p >= 128 else 0, mode='1')
        self.assertEqual(image.crop((124, 12, 196, 84)).tobytes(), expected.tobytes())

    def test_combined_sequences_are_single_emoji_and_variation_selectors_are_consumed(self):
        for value in ('🦁', '🦁️', '👍🏽', '🇮🇳', '👩‍🚀', '👨‍👩‍👧‍👦', '🏳️‍🌈', '1️⃣', '❤️', '❤', '❤︎', '🏴\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f'):
            with self.subTest(value=value):
                parts = emoji_art.split_emoji(value)
                self.assertEqual(len(parts), 1)
                self.assertEqual(parts[0][0], value)
                self.assertIsNotNone(parts[0][1])
                self.assertEqual(bridge.render(bridge.settings({"text": value})).getextrema(), (0, 255))

    def test_text_order_and_plain_characters_are_preserved(self):
        value = 'A🦁lion❤️B'
        parts = emoji_art.split_emoji(value)
        self.assertEqual(''.join(part for part, _ in parts), value)
        self.assertEqual([part for part, asset in parts if asset], ['🦁', '❤️'])
        for plain in ('Grüße Box 123 # *', '中文', '1234567890', '\nText\t'):
            self.assertEqual(emoji_art.split_emoji(plain), ((plain, None),))

    def test_editor_and_legacy_text_render_identical_emoji_pixels(self):
        for value in ('🦁 lion', '🦁lion', '👩‍🚀 Rocket', '👍🏽\nGreat', '🇮🇳 ❤️'):
            with self.subTest(value=value):
                plain = bridge.render(bridge.settings({"text": value}))
                rich = bridge.render(bridge.settings({"document": document(value)}))
                self.assertEqual(plain.tobytes(), rich.tobytes())
                x1, y1, x2, y2 = ImageChops.invert(plain.convert('L')).getbbox()
                self.assertGreaterEqual(min(x1, y1), 6)
                self.assertLessEqual(x2, plain.width - 6)
                self.assertLessEqual(y2, plain.height - 6)

    def test_font_size_styles_alignment_and_mixed_library_images(self):
        small = bridge.render(bridge.settings({"text": '🦁', 'font_size': 6}))
        large = bridge.render(bridge.settings({"text": '🦁', 'font_size': 12}))
        bounds = [ImageChops.invert(image.convert('L')).getbbox() for image in (small, large)]
        self.assertGreater(bounds[1][2] - bounds[1][0], bounds[0][2] - bounds[0][0])
        for align in ('left', 'center', 'right'):
            image = bridge.render(bridge.settings({"text": '🦁 lion', 'font_size': 10,
                'font_family': 'serif', 'bold': True, 'italic': True, 'underline': True,
                'text_align': align, 'library_ids': ['cat'], 'icon_size_mm': 4}))
            self.assertEqual((image.size, image.mode), ((320, 96), '1'))

    def test_cli_preview_works_offline_without_state_http_or_bluetooth(self):
        with tempfile.TemporaryDirectory() as temporary, redirect_stdout(io.StringIO()), \
             patch.object(cli, 'request', side_effect=AssertionError('preview used HTTP')):
            destination = Path(temporary) / 'lion.png'
            self.assertEqual(cli.main(['preview', '--text', '🦁 lion', '--output', str(destination)]), 0)
            with Image.open(destination) as image:
                self.assertEqual(image.tobytes(), bridge.render(bridge.settings({'text': '🦁 lion'})).tobytes())


class EmojiApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.app = bridge.create_app({'token': 'test-secret'}, state_file=Path(temporary.name) / 'state.json')
        self.client = TestClient(TestServer(self.app))
        self.addAsyncCleanup(self.client.close)
        await self.client.start_server()
        self.headers = {'X-Print-Token': 'test-secret'}
        self.printer = self.app[bridge.PRINTER_KEY]
        self.printer.status = AsyncMock(return_value={'ready': True})
        self.printer.write = AsyncMock()

    async def test_preview_print_and_saved_reprint_use_the_same_emoji_bitmap(self):
        data = {'document': document('🦁 lion 👩‍🚀')}
        response = await self.client.post('/api/preview', json=data, headers=self.headers)
        self.assertEqual(response.status, 200)
        image = Image.open(io.BytesIO(await response.read()))
        expected = image.transpose(Image.Transpose.ROTATE_90).tobytes()
        self.printer.status.assert_not_awaited()
        with patch('nelko_local_bridge.bridge.asyncio.sleep', new_callable=AsyncMock):
            response = await self.client.post('/api/print', json=data, headers=self.headers)
            self.assertEqual(response.status, 200)
            identifier = (await response.json())['history_id']
            self.assertEqual(self.printer.write.await_args_list[-2].args[0], expected)
            response = await self.client.post(f'/api/history/{identifier}/print', json={}, headers=self.headers)
            self.assertEqual(response.status, 200)
            self.assertEqual(self.printer.write.await_args_list[-2].args[0], expected)

    async def test_emoji_overflow_is_rejected_before_bluetooth(self):
        response = await self.client.post('/api/print', json={'text': '🦁 lion', 'font_size': 72}, headers=self.headers)
        self.assertEqual(response.status, 400)
        self.printer.status.assert_not_awaited()
        self.printer.write.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
