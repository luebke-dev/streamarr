"""Loopback Compose test fixture. Exposes one deterministic Newznab category."""
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit


class Indexer(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        if url.path != "/api" or query.get("t") != ["caps"]:
            self.send_error(404)
            return
        if query.get("apikey") != ["fixture-only"]:
            self.send_error(403)
            return
        payload = json.dumps({"categories": {"category": [{"id": 2000, "name": "Movies"}]}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass  # The query string contains the test key.


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8080), Indexer).serve_forever()
