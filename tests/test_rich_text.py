"""Inline document validation, print geometry, and HTTP/bitmap parity."""

import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer
from PIL import Image, ImageChops

from nelko_local_bridge import bridge
from nelko_local_bridge.rich_text import document_title


def text(value, *marks):
    return {"type": "text", "text": value, "marks": [{"type": mark} for mark in marks]}


def icon(identifier="dog", size=6):
    return {"type": "libraryImage", "attrs": {"libraryId": identifier, "sizeMm": size}}


def document(*nodes):
    return {"type": "doc", "content": [{"type": "paragraph", "content": list(nodes)}]}


def render(doc, **options):
    return bridge.render(bridge.settings({"document": doc, **options}))


class InlineDocumentTests(unittest.TestCase):
    def test_images_appear_before_between_and_after_text(self):
        outputs = []
        for doc in (document(icon(), text("Pets"), icon("cat")),
                    document(text("Pets"), icon(), icon("cat")),
                    document(icon(), icon("cat"), text("Pets"))):
            image = render(doc)
            self.assertEqual((image.size, image.mode), ((320, 96), "1"))
            x1, y1, x2, y2 = ImageChops.invert(image.convert("L")).getbbox()
            self.assertGreaterEqual(min(x1, y1), 6)
            self.assertLessEqual(x2, 314)
            self.assertLessEqual(y2, 90)
            outputs.append(image.tobytes())
        self.assertEqual(len(set(outputs)), 3)

    def test_image_sizes_are_independent_and_do_not_shrink_with_text(self):
        doc = document(icon("heart", 3), icon("heart", 8))
        small_font, large_font = render(doc, font_size=6), render(doc, font_size=20)
        self.assertEqual(small_font.tobytes(), large_font.tobytes())
        self.assertEqual(bridge.settings({"document": doc})["document"]["content"][0]["content"][1]["attrs"]["sizeMm"], 8)

    def test_text_marks_change_only_the_styled_run(self):
        plain = render(document(text("Box")), font_size=10)
        for mark in ("bold", "italic", "underline"):
            with self.subTest(mark=mark):
                styled = render(document(text("Box", mark)), font_size=10)
                self.assertNotEqual(styled.tobytes(), plain.tobytes())

    def test_paragraphs_and_hard_breaks_render_identically(self):
        paragraphs = {"type": "doc", "content": [{"type": "paragraph", "content": [text("Top")]}, {"type": "paragraph", "content": [text("Bottom")]}]}
        breaks = document(text("Top"), {"type": "hardBreak"}, text("Bottom"))
        self.assertEqual(render(paragraphs).tobytes(), render(breaks).tobytes())

    def test_manual_font_wraps_words_without_clipping(self):
        doc = document(text("Storage box label"))
        image = render(doc, font_size=14)
        self.assertIsNotNone(ImageChops.invert(image.convert("L")).getbbox())
        with self.assertRaisesRegex(ValueError, "does not fit"):
            render(doc, font_size=72)

    def test_whole_label_alignment_is_applied(self):
        doc = document(icon("cat", 3), text("Cat"))
        left, right = [ImageChops.invert(render(doc, font_size=8, text_align=align).convert("L")).getbbox() for align in ("left", "right")]
        self.assertLess(left[0], right[0])
        self.assertEqual(left[2] - left[0], right[2] - right[0])

    def test_literal_html_is_printed_as_text_and_urls_are_not_image_sources(self):
        self.assertEqual(render(document(text("<b>Box</b>"))).getextrema(), (0, 255))
        for node in ({"type": "image", "attrs": {"src": "https://example.com/image.png"}}, icon("../state.json"), {"type": "libraryImage", "attrs": {"src": "https://example.com/image.png"}}):
            with self.subTest(node=node), self.assertRaises(ValueError):
                bridge.settings({"document": document(node)})

    def test_invalid_shapes_marks_limits_and_sizes_are_rejected(self):
        invalid = [None, [], {}, {"type": "doc", "content": []}, document(), document(text(" ")),
                   document(text("x" * 501)), document(*([icon()] * 9)), document(icon(size=True)),
                   document(icon(size=11)), document(icon(size=float("nan"))), document({"type": "heading"}),
                   document({"type": "text", "text": 42}), document(text("Box", "link")),
                   document({"type": "text", "text": "Box", "marks": {}}),
                   {"type": "doc", "content": [{"type": "paragraph", "content": {}}]},
                   {"type": "doc", "content": [{"type": "paragraph"}] * 51}]
        for doc in invalid:
            with self.subTest(doc=doc), self.assertRaises(ValueError):
                bridge.settings({"document": doc})

    def test_legacy_sources_cannot_be_combined_with_document(self):
        for source in ({"text": "Box"}, {"image": "abcd"}, {"library_id": "cat"}, {"library_ids": ["cat"]}):
            with self.subTest(source=source), self.assertRaises(ValueError):
                bridge.settings({"document": document(text("Box")), **source})

    def test_history_title_contains_text_and_image_names_in_order(self):
        normalized = bridge.settings({"document": document(icon(), text(" Pets "), icon("cat"))})
        self.assertEqual(document_title(normalized["document"]), "Dog Pets Cat")


class InlineDocumentApiTests(unittest.IsolatedAsyncioTestCase):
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

    async def test_preview_print_and_saved_reprint_keep_identical_pixels(self):
        data = {"document": document(icon("dog", 5), text(" Pets ", "bold"), icon("cat", 4))}
        response = await self.client.post("/api/preview", json=data, headers=self.headers)
        self.assertEqual(response.status, 200)
        preview = Image.open(io.BytesIO(await response.read()))
        expected = preview.transpose(Image.Transpose.ROTATE_90).tobytes()
        self.printer.status.assert_not_awaited()
        self.assertFalse(self.app[bridge.HISTORY_KEY].path.exists())
        with patch("nelko_local_bridge.bridge.asyncio.sleep", new_callable=AsyncMock):
            response = await self.client.post("/api/print", json=data, headers=self.headers)
            self.assertEqual(response.status, 200)
            identifier = (await response.json())["history_id"]
            self.assertEqual(self.printer.write.await_args_list[-2].args[0], expected)
            saved = self.app[bridge.HISTORY_KEY].get(identifier)
            self.assertEqual((saved["title"], saved["kind"]), ("Dog Pets Cat", "document"))
            response = await self.client.post(f"/api/history/{identifier}/print", json={}, headers=self.headers)
            self.assertEqual(response.status, 200)
            self.assertEqual(self.printer.write.await_args_list[-2].args[0], expected)

    async def test_invalid_or_overflowing_documents_never_connect_or_print(self):
        for data in ({"document": document()}, {"document": document(icon("missing"))},
                     {"document": document(text("Box")), "font_size": 72},
                     {"document": document(*([icon("cat", 10)] * 8)), "length_mm": 10}):
            response = await self.client.post("/api/print", json=data, headers=self.headers)
            self.assertEqual(response.status, 400)
        self.printer.status.assert_not_awaited()
        self.printer.write.assert_not_awaited()

    async def test_editor_assets_are_available_offline_and_cannot_expose_other_files(self):
        response = await self.client.get("/")
        page = await response.text()
        self.assertIn('src="/static/app.js"', page)
        self.assertNotIn("cdn.", page)
        for name in ("app.js", "app.css", "THIRD_PARTY_NOTICES.txt"):
            response = await self.client.get("/static/" + name)
            self.assertEqual(response.status, 200)
            self.assertTrue(await response.read())
        response = await self.client.get("/static/package.json")
        self.assertEqual(response.status, 404)


if __name__ == "__main__":
    unittest.main()
