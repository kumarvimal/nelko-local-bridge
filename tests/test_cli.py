from contextlib import redirect_stderr, redirect_stdout
import configparser
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import urllib.request

from PIL import Image

from nelko_local_bridge import bridge, cli, client, config, service
from nelko_local_bridge.errors import BridgeError
from nelko_local_bridge.image_input import decode_image


class CliTests(unittest.TestCase):
    def test_print_preserves_multiline_text_copy_count_and_connection_options(self):
        text = 'Grüße\nBox "A"'
        with patch.object(cli, "request", return_value=b'{"sent":true,"copies":2}') as request, \
             redirect_stdout(io.StringIO()) as output:
            result = cli.main(["print", "--text", text, "--copies", "2", "--port", "9001",
                               "--state-file", "/tmp/custom-state.json"])
        self.assertEqual(result, 0)
        self.assertEqual(request.call_args.args[0], "print")
        self.assertEqual(request.call_args.args[1]["text"], text)
        self.assertEqual(request.call_args.args[1]["copies"], 2)
        self.assertEqual(request.call_args.kwargs, {"port": 9001, "state_file": Path("/tmp/custom-state.json")})
        self.assertEqual(json.loads(output.getvalue()), {"sent": True, "copies": 2})

    def test_image_print_reads_file_and_passes_options(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "test.png"
            path.write_bytes(b"test image bytes")
            with patch.object(cli, "request", return_value=b'{"sent":true}') as request, \
                 redirect_stdout(io.StringIO()):
                result = cli.main(["print", "--image", str(path), "--fit", "cover",
                                   "--rotate", "90", "--mode", "dither"])
        self.assertEqual(result, 0)
        data = request.call_args.args[1]
        self.assertNotIn("text", data)
        self.assertEqual(decode_image(data["image"]), b"test image bytes")
        self.assertEqual((data["image_fit"], data["image_rotation"], data["image_mode"]),
                         ("cover", 90, "dither"))

    def test_missing_or_conflicting_content_and_invalid_options_never_send(self):
        for options in ([], ["--text", "test", "--sample"], ["--sample", "--rotate", "45"],
                        ["--sample", "--port", "0"]):
            with self.subTest(options=options), patch.object(cli, "request") as request, \
                 redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                cli.main(["print", *options])
            self.assertEqual(result.exception.code, 2)
            request.assert_not_called()

    def test_sample_preview_needs_no_bridge_state_or_http(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(cli, "request", side_effect=AssertionError("preview used HTTP")), \
             patch.object(bridge.Printer, "connect", side_effect=AssertionError("preview used Bluetooth")), \
             redirect_stdout(io.StringIO()):
            destination = Path(temporary) / "preview.png"
            result = cli.main(["preview", "--sample", "--output", str(destination)])
            with Image.open(destination) as image:
                self.assertEqual(image.size, (320, 96))
                self.assertEqual(image.mode, "1")
                self.assertEqual(image.getextrema(), (0, 255))
        self.assertEqual(result, 0)

    def test_failed_print_is_reported_once_without_retry(self):
        with patch.object(cli, "request", side_effect=BridgeError("Connection lost; check your label.")) as request, \
             redirect_stderr(io.StringIO()) as output:
            result = cli.main(["print", "--sample"])
        self.assertEqual(result, 1)
        request.assert_called_once()
        self.assertIn("check your label", output.getvalue())
        self.assertNotIn("Traceback", output.getvalue())

    def test_local_client_sends_private_token_directly_without_proxy(self):
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary) / "custom-state.json"
            state.write_text(json.dumps({"token": "test-only-token"}))
            opener = MagicMock()
            opener.open.return_value.__enter__.return_value.read.return_value = b'{"ready":true}'
            with patch("urllib.request.build_opener", return_value=opener) as build:
                result = client.request("status", port=9001, state_file=state)
        proxy = build.call_args.args[0]
        self.assertIsInstance(proxy, urllib.request.ProxyHandler)
        self.assertEqual(proxy.proxies, {})
        job = opener.open.call_args.args[0]
        self.assertEqual(job.full_url, "http://127.0.0.1:9001/api/status")
        self.assertEqual(dict((key.lower(), value) for key, value in job.header_items())["x-print-token"], "test-only-token")
        self.assertEqual(result, b'{"ready":true}')

    def test_state_is_created_outside_package_with_private_permissions(self):
        with tempfile.TemporaryDirectory() as temporary, patch("nelko_local_bridge.config.sys.platform", "linux"), \
             patch.dict("os.environ", {"XDG_CONFIG_HOME": temporary}):
            state = bridge.load_state()
            path = config.state_path()
            self.assertEqual(path, Path(temporary) / "nelko-local-bridge/state.json")
            self.assertEqual(json.loads(path.read_text()), state)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(bridge.load_state(), state)

    def test_server_uses_selected_state_file_when_remembering_printer(self):
        with tempfile.TemporaryDirectory() as temporary:
            state_file = Path(temporary) / "state.json"
            app = bridge.create_app({"token": "test"}, state_file=state_file)
            self.assertEqual(app[bridge.PRINTER_KEY].state_file, state_file)
            self.assertFalse(state_file.exists())


class ServiceTests(unittest.TestCase):
    def test_service_preserves_environment_path_and_absolute_working_directory(self):
        configuration = configparser.ConfigParser(interpolation=None)
        configuration.read_string(service.unit_text(Path("/opt/Print Env/bin/python"),
                                                    Path("/home/user/Print Bridge/state.json")))
        directory = configuration["Service"]["WorkingDirectory"]
        self.assertTrue(Path(directory).is_absolute())
        self.assertEqual(directory, "/home/user/Print Bridge")
        command = configuration["Service"]["ExecStart"]
        self.assertIn('"/opt/Print Env/bin/python"', command)
        self.assertIn('"nelko_local_bridge" "start"', command)
        self.assertIn('"--state-file" "/home/user/Print Bridge/state.json"', command)

    def test_install_restarts_service_and_does_not_claim_success_when_inactive(self):
        def run(args):
            if "is-active" in args:
                raise BridgeError("inactive")

        with tempfile.TemporaryDirectory() as temporary, \
             patch("nelko_local_bridge.service.sys.platform", "linux"), \
             patch.dict("os.environ", {"XDG_CONFIG_HOME": temporary}), \
             patch.object(service, "run", side_effect=run) as command, \
             redirect_stdout(io.StringIO()) as output:
            with self.assertRaises(BridgeError):
                service.install(state_file=Path(temporary) / "state.json")
            command.assert_any_call(["systemctl", "--user", "restart", service.NAME])
            self.assertNotIn("Installed", output.getvalue())


if __name__ == "__main__":
    unittest.main()
