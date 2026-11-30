"""platforms.base / platforms.manual / credentials: the shared Post record, HTTP helper, secrets file."""
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import credentials  # noqa: E402
from platforms import base, manual  # noqa: E402


class Unauthorized(BaseHTTPRequestHandler):
    status, body = 401, b'{"error": {"message": "token expired"}}'

    def do_GET(self):
        body = self.body
        self.send_response(self.status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class Base(unittest.TestCase):
    def test_as_int_none_and_strings(self):
        self.assertEqual([base.as_int(v) for v in ("1.234", "12,5K", "", None, 7, "2M", "1,234")],
                         [1234, 12500, None, None, 7, 2000000, 1234])

    def test_post_to_row_roundtrip(self):
        p = base.Post("tiktok", "1", "https://t/1", "cap", "2026-11-02T10:00:00Z", 5, None, 1, 0)
        row = p.to_row()
        self.assertEqual(row["likes"], None)
        self.assertEqual(base.Post(**row), p)

    def test_credentials_status_hides_secrets(self):
        with tempfile.TemporaryDirectory() as d:
            old, credentials.PATH = credentials.PATH, Path(d) / "secrets.json"
            try:
                credentials.put("tiktok", client_key="k", client_secret="secret", access_token="tok")
                self.assertEqual(credentials.get("tiktok")["client_secret"], "secret")
                status = credentials.status()
                self.assertTrue(status["tiktok"]["connected"])
                self.assertFalse(status["youtube"]["connected"])
                self.assertNotIn("secret", json.dumps(status))
                self.assertNotIn("tok", json.dumps(status).replace("tiktok", ""))
            finally:
                credentials.PATH = old

    def test_parse_csv_mapping(self):
        text = "Video;Weergaven;Vind-ik-leuks;Datum\nhttps://t/9;12,5K;1.234;2026-11-02\n"
        posts = manual.parse_csv(text, {"url": "Video", "views": "Weergaven", "likes": "Vind-ik-leuks",
                                        "posted_at": "Datum"}, "tiktok")
        self.assertEqual((posts[0].views, posts[0].likes, posts[0].source), (12500, 1234, "manual"))
        self.assertEqual(posts[0].post_id, "https://t/9")  # no id column: the url is the id

    def error_from(self, handler):
        server = HTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.handle_request, daemon=True).start()
        with self.assertRaises(base.PlatformError) as cm:
            base.http_json("GET", f"http://127.0.0.1:{server.server_port}/x")
        server.server_close()
        return cm.exception

    def test_http_json_401_reconnect(self):
        e = self.error_from(Unauthorized)
        self.assertTrue(e.reconnect)
        self.assertIn("token expired", str(e))

    def test_http_json_oauth_code_190_reconnect(self):
        """M4: Meta answers an expired or revoked token with HTTP 400 + OAuthException code 190."""
        class Expired(Unauthorized):
            status = 400
            body = b'{"error": {"message": "Session has expired", "type": "OAuthException", "code": 190}}'

        class BadRequest(Unauthorized):
            status = 400
            body = b'{"error": {"message": "Unsupported get request", "code": 100}}'
        self.assertTrue(self.error_from(Expired).reconnect)
        self.assertFalse(self.error_from(BadRequest).reconnect)


if __name__ == "__main__":
    unittest.main()
