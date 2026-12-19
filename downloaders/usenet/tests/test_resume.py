"""Loopback smoke test. Run cargo build and python3 tests/test_resume.py."""

import base64
import contextlib
import json
import socket
import socketserver
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zlib
from pathlib import Path


class Articles(socketserver.StreamRequestHandler):
    def handle(self):
        self.wfile.write(b"200 ready\r\n")
        for line in self.rfile:
            command = line.split()[0]
            if command == b"BODY":
                number = int(line.split()[1].strip(b"<>").split(b"@")[0])
                self.server.requests.append(number)
                if number == 37 and self.server.requests.count(number) == 1:
                    return  # Drop a real TCP connection halfway through the transfer.
                raw = bytes([number % 10 + 30]) * 4096
                encoded = bytes([raw[0] + 42]) * len(raw)
                answer = (
                    b"222 body\r\n=ybegin line=4096 size=4096 name=test.bin\r\n"
                    + encoded
                    + f"\r\n=yend size=4096 pcrc32={zlib.crc32(raw):08x}\r\n.\r\n".encode()
                )
            else:
                answer = {
                    b"AUTHINFO": b"281 ok",
                    b"GROUP": b"211 group",
                    b"STAT": b"223 present",
                    b"DATE": b"111 date",
                }[command] + b"\r\n"
            self.wfile.write(answer)


class Restart(unittest.TestCase):
    def test_partial_file(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            socketserver.ThreadingTCPServer(("127.0.0.1", 0), Articles) as server,
        ):
            server.requests = []
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
            root = Path(folder)
            database = root / "jobs.db"
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            http = urllib.request.build_opener(urllib.request.ProxyHandler({}))

            def api(path, body=None):
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/{path}",
                    data=json.dumps(body).encode() if body is not None else None,
                    headers={"Content-Type": "application/json"},
                )
                with http.open(req, timeout=3) as response:
                    return json.load(response)

            def wait(predicate):
                for _ in range(200):
                    if predicate():
                        return
                    time.sleep(0.05)
                self.fail("condition timed out")

            @contextlib.contextmanager
            def running():
                binary = (
                    Path(__file__).resolve().parents[1]
                    / "target/debug/usenet-downloader"
                )
                proc = subprocess.Popen(
                    [binary],
                    cwd=root,
                    env={
                        "SERVER_HOST": "127.0.0.1",
                        "SERVER_PORT": str(port),
                        "DATABASE_PATH": str(database),
                        "DOWNLOAD_DIR": str(root),
                        "DOWNLOAD_TEMP_DIR": str(root / "stage"),
                        "USENET_HOST": "127.0.0.1",
                        "USENET_PORT": str(server.server_address[1]),
                        "USENET_TLS": "false",
                        "USENET_USERNAME": "test",
                        "USENET_PASSWORD": "test",
                        "USENET_CONNECTIONS": "2",
                        "NNTP_PIPELINE_REQUESTS": "4",
                        "SPEED_LIMIT_KBPS": "64",
                    },
                )
                try:

                    def ready():
                        self.assertIsNone(proc.poll())
                        try:
                            return api("control")
                        except OSError:
                            return False

                    wait(ready)
                    yield
                finally:
                    proc.kill()
                    proc.wait()

            parts = "".join(
                f'<segment bytes="4096" number="{n}">{n}@test</segment>'
                for n in range(1, 81)
            )
            nzb = f'<nzb><file subject="&quot;test.bin&quot;"><groups><group>test</group></groups><segments>{parts}</segments></file></nzb>'
            with running():
                job = api(
                    "jobs",
                    {
                        "name": "output",
                        "nzb_content": base64.b64encode(nzb.encode()).decode(),
                    },
                )
                file = root / "stage" / job["id"] / "test.bin"
                wait(lambda: file.exists() and file.stat().st_size >= 6 * 4096)
                with contextlib.closing(sqlite3.connect(database)) as conn:
                    conn.execute("""CREATE TRIGGER reject_pause BEFORE UPDATE OF status ON jobs
                        WHEN NEW.status='paused' BEGIN SELECT RAISE(FAIL,'simulate full db'); END""")
                    with self.assertRaises(urllib.error.HTTPError) as error:
                        api("jobs/" + job["id"] + "/pause", {})
                    error.exception.close()
                    self.assertEqual(error.exception.code, 500)
                    self.assertEqual(api("jobs/" + job["id"])["status"], "downloading")
                    conn.execute("DROP TRIGGER reject_pause")
                self.assertTrue(api("control/pause", {})["paused"])
                time.sleep(0.1)
                size = file.stat().st_size
                hits = len(server.requests)
                time.sleep(0.5)
                self.assertEqual(
                    (file.stat().st_size, len(server.requests)), (size, hits)
                )
            with contextlib.closing(sqlite3.connect(database)) as conn:
                count = conn.execute("SELECT segments FROM file_prefix").fetchone()[0]
                self.assertGreaterEqual(count, 4)
            server.requests.clear()
            with running():
                self.assertTrue(api("control")["paused"])
                self.assertFalse(server.requests)
                api("control/resume", {})
                wait(lambda: api("jobs/" + job["id"])["status"] == "completed")
                self.assertEqual(server.requests[0], count + 1)
                expected = b"".join(bytes([n % 10 + 30]) * 4096 for n in range(1, 81))
                self.assertEqual((root / "output/test.bin").read_bytes(), expected)
                self.assertGreaterEqual(server.requests.count(37), 2)
                with contextlib.closing(sqlite3.connect(database)) as conn:
                    self.assertEqual(
                        conn.execute("SELECT COUNT(*) FROM file_prefix").fetchone()[0],
                        0,
                    )
                # Declare a much larger job than the test disk without writing it.
                large = nzb.replace('bytes="4096"', 'bytes="100000000000000"')
                hits = len(server.requests)
                large_job = api(
                    "jobs",
                    {
                        "name": "full",
                        "nzb_content": base64.b64encode(large.encode()).decode(),
                    },
                )
                wait(lambda: api("control")["paused"])
                self.assertEqual(api("jobs/" + large_job["id"])["status"], "paused")
                self.assertEqual(len(server.requests), hits)
            with running():
                self.assertTrue(api("control")["paused"])
                states = {j["id"]: j["status"] for j in api("jobs")}
                self.assertEqual(
                    states, {job["id"]: "completed", large_job["id"]: "paused"}
                )


if __name__ == "__main__":
    unittest.main()
