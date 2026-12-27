from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import urllib.request

from invoke import Context

from _stool import _common, bridge as commands


class HelperTests(unittest.TestCase):
    def test_print_helper_preserves_multiline_text_and_copy_count(self):
        text = 'Grüße\nBox "A"'
        with patch.object(commands, "request", return_value=b'{"sent":true,"copies":2}') as request, \
             redirect_stdout(io.StringIO()) as output:
            commands.print_label.body(Context(), text=text, copies=2)
        self.assertEqual(request.call_args.args[0], "print")
        self.assertEqual(request.call_args.args[1]["text"], text)
        self.assertEqual(request.call_args.args[1]["copies"], 2)
        self.assertEqual(json.loads(output.getvalue()), {"sent": True, "copies": 2})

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
