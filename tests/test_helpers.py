from contextlib import redirect_stdout
import configparser
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import urllib.request

from invoke import Context, Exit

from image_input import decode_image

from _stool import _common, bridge as commands, service


class HelperTests(unittest.TestCase):
    def test_service_working_directory_is_an_absolute_systemd_value(self):
        configuration = configparser.ConfigParser(interpolation=None)
        configuration.read_string(service.unit_text(Path("/home/user/Print Bridge")))
        directory = configuration["Service"]["WorkingDirectory"]
        self.assertTrue(Path(directory).is_absolute())
        self.assertEqual(directory, "/home/user/Print Bridge")

    def test_service_install_does_not_report_success_for_inactive_unit(self):
        def run(args):
            if "is-active" in args:
                raise Exit(code=3)

        with tempfile.TemporaryDirectory() as temporary, \
             patch("_stool.service.sys.platform", "linux"), \
             patch.dict("os.environ", {"XDG_CONFIG_HOME": temporary}), \
             patch.object(service, "python"), patch.object(service, "run", side_effect=run), \
             redirect_stdout(io.StringIO()) as output:
            with self.assertRaises(Exit):
                service.install.body(Context())
            self.assertNotIn("Installed", output.getvalue())

    def test_print_helper_preserves_multiline_text_and_copy_count(self):
        text = 'Grüße\nBox "A"'
        with patch.object(commands, "request", return_value=b'{"sent":true,"copies":2}') as request, \
             redirect_stdout(io.StringIO()) as output:
            commands.print_label.body(Context(), text=text, copies=2)
        self.assertEqual(request.call_args.args[0], "print")
        self.assertEqual(request.call_args.args[1]["text"], text)
        self.assertEqual(request.call_args.args[1]["copies"], 2)
        self.assertEqual(json.loads(output.getvalue()), {"sent": True, "copies": 2})

    def test_image_helper_reads_local_file_and_passes_image_options(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "test.png"
            path.write_bytes(b"test image bytes")
            with patch.object(commands, "request", return_value=b'{"sent":true}') as request, \
                 redirect_stdout(io.StringIO()):
                commands.print_label.body(Context(), image=str(path), fit="cover", rotate=90, mode="dither")
        data = request.call_args.args[1]
        self.assertNotIn("text", data)
        self.assertEqual(decode_image(data["image"]), b"test image bytes")
        self.assertEqual((data["image_fit"], data["image_rotation"], data["image_mode"]),
                         ("cover", 90, "dither"))

    def test_helper_requires_exactly_one_content_source(self):
        for options in ({}, {"text": "test", "sample": True}, {"text": "test", "image": "test.png"}):
            with self.subTest(options=options), patch.object(commands, "request") as request:
                with self.assertRaises(Exit):
                    commands.print_label.body(Context(), **options)
                request.assert_not_called()
        sample = commands.content("", "", True, "contain", 0, "threshold")
        self.assertTrue(decode_image(sample["image"]).startswith(b"\x89PNG"))

    def test_local_client_sends_private_token_directly_without_proxy(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / ".local-state.json").write_text(json.dumps({"token": "test-only-token"}))
            opener = MagicMock()
            opener.open.return_value.__enter__.return_value.read.return_value = b'{"ready":true}'
            with patch.object(_common, "ROOT", root), \
                 patch("urllib.request.build_opener", return_value=opener) as build:
                result = _common.request("status", port=9001)
        proxy = build.call_args.args[0]
        self.assertIsInstance(proxy, urllib.request.ProxyHandler)
        self.assertEqual(proxy.proxies, {})
        job = opener.open.call_args.args[0]
        self.assertEqual(job.full_url, "http://127.0.0.1:9001/api/status")
        self.assertEqual(dict((key.lower(), value) for key, value in job.header_items())["x-print-token"], "test-only-token")
        self.assertEqual(result, b'{"ready":true}')
