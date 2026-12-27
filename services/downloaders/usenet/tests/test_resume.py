"""Loopback smoke test. Run cargo build and python3 tests/test_resume.py."""

import base64
import contextlib
import hmac
import io
import json
import os
import shutil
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
import zipfile
import zlib
from pathlib import Path


class Articles(socketserver.StreamRequestHandler):
    def handle(self):
        if self.server.silent.is_set():
            # The port accepts TCP but the server never sends its greeting.
            self.request.settimeout(4)
            with contextlib.suppress(OSError):
                self.request.recv(1)
            return
        self.wfile.write(b"200 ready\r\n")
        for line in self.rfile:
            command = line.split()[0]
            if self.server.offline.is_set() and command in {b"BODY", b"STAT"}:
                self.wfile.write(b"400 temporarily unavailable\r\n")
                continue
            if command in {b"BODY", b"STAT"} and line.split()[1] in self.server.missing:
                self.wfile.write(b"430 no such article\r\n")
                continue
            if command == b"BODY":
                number = int(line.split()[1].strip(b"<>").split(b"@")[0])
                self.server.requests.append(number)
                if gate := self.server.hold.get(number):
                    gate.wait(8)
                if number == 37 and self.server.requests.count(number) == 1:
                    return  # Drop a real TCP connection halfway through the transfer.
                raw = self.server.frames.get(number, bytes([number % 10 + 30]) * 4096)
                encoded = bytearray()
                for octet in raw:
                    value = (octet + 42) & 255
                    if value in (0, 10, 13, 46, 61):
                        encoded.append(61)
                        value = (value + 64) & 255
                    encoded.append(value)
                answer = (
                    f"222 body\r\n=ybegin line=4096 size={len(raw)} name=test.bin\r\n".encode()
                    + encoded
                    + f"\r\n=yend size={len(raw)} pcrc32={zlib.crc32(raw):08x}\r\n.\r\n".encode()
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
    @contextlib.contextmanager
    def server(self, **overrides):
        with (
            tempfile.TemporaryDirectory() as folder,
            socketserver.ThreadingTCPServer(("127.0.0.1", 0), Articles) as server,
        ):
            server.requests = []
            server.hold = {}
            server.frames = {}
            server.offline = threading.Event()
            server.silent = threading.Event()
            server.missing = set()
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
                ts = int(time.time())
                signed = f"streamarr-v1\nusenet\n{ts}\napi\n{req.get_method()}\n/api/{path}\n".encode()
                mac = hmac.digest(b"local-test", signed + (req.data or b""), "sha256")
                tag = base64.urlsafe_b64encode(mac).rstrip(b"=").decode()
                req.add_header("X-Streamarr-Signature", f"{ts}.{tag}")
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
                    [os.environ.get("USENET_TEST_BINARY", binary)],
                    cwd=root,
                    env={
                        "SERVER_HOST": "127.0.0.1",
                        "SERVER_PORT": str(port),
                        "WEBHOOK_SECRET": "local-test",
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
                        **overrides,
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

            yield root, database, server, api, wait, running

    @staticmethod
    def job(name, start, count, priority=5):
        parts = "".join(
            f'<segment bytes="4096" number="{n}">{n}@test</segment>'
            for n in range(start, start + count)
        )
        nzb = f'<nzb><file subject="&quot;test.bin&quot;"><groups><group>test</group></groups><segments>{parts}</segments></file></nzb>'
        return {
            "name": name,
            "nzb_content": base64.b64encode(nzb.encode()).decode(),
            "priority": priority,
        }

    @staticmethod
    def archive_job(name, files):
        parts = "".join(
            f'<file subject="&quot;{filename}&quot;"><groups><group>test</group></groups>'
            f'<segments><segment bytes="{size}" number="1">{n}@test</segment></segments></file>'
            for n, filename, size in files
        )
        return {
            "name": name,
            "nzb_content": base64.b64encode(f"<nzb>{parts}</nzb>".encode()).decode(),
            "priority": 5,
        }

    def test_pipeline_reports_incoming_bytes_before_writing_a_batch(self):
        with self.server(NNTP_PIPELINE_REQUESTS="10") as ctx:
            root, _, server, api, wait, running = ctx
            server.hold[102] = gate = threading.Event()
            with running():
                job = api("jobs", self.job("speed", 101, 10))["id"]
                try:
                    wait(lambda: 102 in server.requests)
                    wait(lambda: api("jobs/" + job)["speed_bps"] > 0)
                    current = api("jobs/" + job)
                    self.assertEqual(current["downloaded_bytes"], 0)
                    self.assertEqual(current["progress"], 0)
                finally:
                    gate.set()
                wait(lambda: api("jobs/" + job)["status"] == "completed")
                self.assertEqual((root / "speed" / "test.bin").stat().st_size, 40960)
                self.assertEqual(api("jobs/" + job)["speed_bps"], 0)

    def test_counts_all_durable_prefixes_while_some_files_still_wait(self):
        # There are more files than worker slots. Hold every second article
        # while checking the status of both open and not-yet-open files.
        with self.server(SPEED_LIMIT_KBPS="0") as ctx:
            root, database, server, api, wait, running = ctx
            gate = threading.Event()
            files = [f"file{index}.bin" for index in range(96)]
            parts = "".join(
                f'<file subject="&quot;{name}&quot;"><segments>'
                f'<segment bytes="4096" number="1">{index + 100}@test</segment>'
                f'<segment bytes="4096" number="2">{index + 200}@test</segment>'
                '</segments></file>'
                for index, name in enumerate(files)
            )
            with running():
                api("control/pause", {})
                job = api("jobs", {
                    "name": "partial",
                    "nzb_content": base64.b64encode(f"<nzb>{parts}</nzb>".encode()).decode(),
                })["id"]
            stage = root / "stage" / job
            stage.mkdir(parents=True, exist_ok=True)
            block = b"x" * 4096
            with contextlib.closing(sqlite3.connect(database)) as conn:
                for index, name in enumerate(files):
                    server.hold[index + 200] = gate
                    (stage / name).write_bytes(block)
                    conn.execute(
                        "INSERT INTO file_prefix VALUES(?,?,?,?,?)",
                        (job, name, 1, len(block), zlib.crc32(block)),
                    )
                conn.commit()
            with running():
                try:
                    api("control/resume", {})
                    wait(lambda: bool(server.requests))
                    wait(lambda: api("jobs/" + job)["downloaded_bytes"] > 0)
                    current = api("jobs/" + job)
                    self.assertEqual(current["downloaded_bytes"], len(files) * len(block))
                    self.assertEqual(current["progress"], 50)
                    self.assertEqual(current["speed_bps"], 0)
                finally:
                    gate.set()
                wait(lambda: api("jobs/" + job)["status"] == "completed")
                self.assertEqual(sorted(server.requests), list(range(200, 200 + len(files))))
                self.assertEqual(api("jobs/" + job)["downloaded_bytes"], len(files) * len(block) * 2)

    def test_limit_survives_restart_and_leaves_paused_queue_alone(self):
        with self.server() as ctx:
            *_, api, _, running = ctx
            with running():
                self.assertEqual(api("status")["speed_limit_kbps"], 64)
                self.assertTrue(api("control/pause", {})["paused"])
                self.assertEqual(api("control/speedlimit", {"kbps": 2048})["speed_limit_kbps"], 2048)
            with running():
                self.assertEqual(api("status")["speed_limit_kbps"], 2048)
                self.assertTrue(api("control")["paused"])
                self.assertEqual(api("control/speedlimit", {"kbps": 0})["speed_limit_kbps"], 0)
            with running():
                self.assertEqual(api("status")["speed_limit_kbps"], 0)
                self.assertTrue(api("status")["paused"])

    @unittest.skipUnless(shutil.which("7z"), "needs the 7z archive reader")
    def test_archive_budget_and_nested_output(self):
        with self.server(PATH=os.environ["PATH"]) as ctx:
            root, _, server, api, wait, running = ctx
            with running():
                for n, status in [(20, "completed"), (21, "failed")]:
                    stream = io.BytesIO()
                    data = bytes(range(256)) * 2 if n == 20 else bytes(256 * 1024)
                    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
                        archive.writestr("clips/clip.txt", data)
                    server.frames[n] = stream.getvalue()
                    payload = self.archive_job(str(n), [(n, "clips.zip", len(server.frames[n]))])
                    job = api("jobs", payload)["id"]
                    wait(lambda: api("jobs/" + job)["status"] in {"completed", "failed"})
                    self.assertEqual(api("jobs/" + job)["status"], status)
                    target = root / str(n) / "clips" / "clip.txt"
                    if status == "completed":
                        self.assertEqual(target.read_bytes(), data)
                    else:
                        self.assertFalse(target.exists())

    def test_unavailable_provider_after_restart_does_not_consume_the_queue(self):
        with self.server(DOWNLOAD_MAX_CONCURRENT_JOBS="3", NNTP_TIMEOUT_SECS="1") as ctx:
            _, database, server, api, wait, running = ctx
            with running():
                api("control/pause", {})
                jobs = [
                    api("jobs", self.job(str(start), start, 8))["id"]
                    for start in range(101, 1000, 100)
                ]
                api(f"jobs/{jobs[0]}/pause", {})
                api(f"jobs/{jobs[-1]}/promote", {})
            server.silent.set()
            with running():
                self.assertTrue(api("control")["paused"])
                self.assertEqual(api(f"jobs/{jobs[-1]}")["priority"], 10)
                api("control/resume", {})
                wait(lambda: api(f"jobs/{jobs[-1]}").get("error") is not None)
                self.assertEqual(api(f"jobs/{jobs[0]}")["status"], "paused")
                for job in jobs[1:]:
                    self.assertEqual(api("jobs/" + job)["status"], "queued")
                with contextlib.closing(sqlite3.connect(database)) as conn:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM pending_webhooks").fetchone()[0], 0)
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], len(jobs))
            server.silent.clear()
            with running():
                api("control/speedlimit", {"kbps": 0})
                wait(lambda: all(api("jobs/" + job)["status"] == "completed" for job in jobs[1:]))
                self.assertEqual(server.requests[:8], list(range(901, 909)))
                self.assertEqual(api(f"jobs/{jobs[0]}")["status"], "paused")

    def test_playback_retries_automatically_on_the_same_job_after_short_outage(self):
        with self.server(DOWNLOAD_MAX_CONCURRENT_JOBS="1") as ctx:
            root, _, server, api, wait, running = ctx
            server.offline.set()
            with running():
                urgent = api("jobs", self.job("urgent", 101, 8, 10))["id"]
                wait(lambda: api("jobs/" + urgent).get("error") is not None)
                self.assertEqual(api("jobs/" + urgent)["status"], "queued")
                server.offline.clear()
                wait(lambda: api("jobs/" + urgent)["status"] == "completed")
                self.assertEqual([row["id"] for row in api("jobs")], [urgent])
                self.assertEqual((root / "urgent/test.bin").stat().st_size, 8 * 4096)

    def test_explicit_missing_status_still_rejects_an_unavailable_release(self):
        with self.server(DOWNLOAD_MAX_CONCURRENT_JOBS="1") as ctx:
            root, _, server, api, wait, running = ctx
            prior = root / "first" / "already-imported.txt"
            prior.parent.mkdir()
            prior.write_text("completed")
            server.missing = {f"<{n}@test>".encode() for n in range(101, 109)}
            with running():
                first = api("jobs", self.job("first", 101, 8))["id"]
                second = api("jobs", self.job("second", 301, 8))["id"]
                wait(lambda: api("jobs/" + second)["status"] == "completed")
                self.assertEqual(api("jobs/" + first)["status"], "failed")
                self.assertEqual(prior.read_text(), "completed")
                self.assertFalse((root / "stage" / first).exists())

    def test_outage_keeps_queue_and_checkpoints(self):
        with self.server(DOWNLOAD_MAX_CONCURRENT_JOBS="1") as ctx:
            root, database, server, api, wait, running = ctx
            with running():
                active = api("jobs", self.job("first", 101, 80))["id"]
                pending = api("jobs", self.job("second", 301, 8))["id"]
                file = root / "stage" / active / "test.bin"
                wait(lambda: file.exists() and file.stat().st_size >= 6 * 4096)
                server.offline.set()
                wait(lambda: api("jobs/" + active)["status"] == "queued")
                time.sleep(0.3)
                for job in (active, pending):
                    self.assertEqual(api("jobs/" + job)["status"], "queued")
                with contextlib.closing(sqlite3.connect(database)) as conn:
                    count = conn.execute("SELECT segments FROM file_prefix WHERE job=?", (active,)).fetchone()[0]
                    self.assertGreaterEqual(count, 4)
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM pending_webhooks").fetchone()[0], 0)
                self.assertTrue(file.exists())
            server.offline.clear()
            server.requests.clear()
            with running():
                api("control/speedlimit", {"kbps": 0})
                wait(lambda: api("jobs/" + pending)["status"] == "completed")
                self.assertEqual(api("jobs/" + active)["status"], "completed")
                self.assertEqual(server.requests[0], 101 + count)
                self.assertEqual((root / "first/test.bin").stat().st_size, 80 * 4096)

    def test_play_then_prefetch_then_background_on_one_slot(self):
        with self.server(DOWNLOAD_MAX_CONCURRENT_JOBS="1") as ctx:
            _, _, server, api, wait, running = ctx
            with running():
                def add(start, priority=5):
                    return api("jobs", self.job(str(start), start, 80, priority))["id"]

                def status(job):
                    return api(f"jobs/{job}")["status"]

                regular = add(101)
                wait(lambda: api(f"jobs/{regular}")["downloaded_bytes"] > 0)
                following = add(201)
                promote = f"jobs/{following}/promote?priority=prefetch"
                self.assertEqual(api(promote, {})["priority"], 9)
                wait(lambda: api(f"jobs/{following}")["downloaded_bytes"] > 0)
                self.assertEqual(status(regular), "queued")
                now = add(301, 10)
                wait(lambda: api(f"jobs/{now}")["downloaded_bytes"] > 0)
                self.assertEqual(status(following), "queued")
                self.assertEqual(status(regular), "queued")
                self.assertEqual(api(f"jobs/{now}/promote?priority=prefetch", {})["priority"], 10)
                api("control/speedlimit", {"kbps": 0})
                wait(lambda: status(regular) == "completed")
                self.assertEqual(status(now), "completed")
                self.assertEqual(status(following), "completed")
                self.assertLess(server.requests.index(380), server.requests.index(280))
                self.assertLess(server.requests.index(280), server.requests.index(180))

    def test_playback_preempts_full_slots_and_preserves_manual_pause(self):
        with self.server(DOWNLOAD_MAX_CONCURRENT_JOBS="3") as ctx:
            root, _, server, api, wait, running = ctx
            with running():
                def add(start, priority=5):
                    return api("jobs", self.job(str(start), start, 80, priority))["id"]

                def status(job):
                    return api(f"jobs/{job}")["status"]

                background = [add(start) for start in (101, 201, 301)]
                wait(lambda: all(api(f"jobs/{job}")["downloaded_bytes"] > 0 for job in background))
                paused = add(401)
                self.assertEqual(api(f"jobs/{paused}/pause", {})["status"], "paused")
                queued = add(501)
                album = add(601)
                for _ in range(2):
                    self.assertEqual(api(f"jobs/{album}/promote", {})["priority"], 10)
                wait(lambda: any(n >= 601 for n in server.requests))
                self.assertTrue(all(status(job) == "queued" for job in background))
                self.assertEqual(status(queued), "queued")
                self.assertEqual(api(f"jobs/{paused}/promote", {})["status"], "paused")
                self.assertEqual(api(f"jobs/{paused}")["priority"], 5)
                self.assertEqual(len(api("jobs")), 6)
                checkpoint = len(server.requests)
                wait(lambda: len(server.requests) >= checkpoint + 8)
                self.assertTrue(all(n >= 601 for n in server.requests[checkpoint:]))
                self.assertFalse(api("control")["paused"])
                api("control/speedlimit", {"kbps": 0})
                wait(lambda: status(album) == "completed")
                wait(lambda: status(queued) == "completed")
                for job, start in zip(background, (101, 201, 301)):
                    wait(lambda: status(job) == "completed")
                    expected = b"".join(bytes([n % 10 + 30]) * 4096 for n in range(start, start + 80))
                    self.assertEqual((root / str(start) / "test.bin").read_bytes(), expected)
                    self.assertEqual(server.requests.count(start), 1)
                self.assertEqual(status(paused), "paused")
                self.assertFalse(any(401 <= n < 501 for n in server.requests))

    def test_cancel_foreground_does_not_resume_user_paused_jobs(self):
        with self.server(DOWNLOAD_MAX_CONCURRENT_JOBS="1") as ctx:
            _, _, server, api, wait, running = ctx
            with running():
                first = api("jobs", self.job("first", 101, 80))["id"]
                wait(lambda: len(server.requests) >= 8)
                api("control/pause", {})
                urgent = api("jobs", self.job("urgent", 201, 80, 10))["id"]
                time.sleep(0.2)
                self.assertEqual(api(f"jobs/{urgent}")["status"], "queued")
                self.assertFalse(any(n >= 201 for n in server.requests))
                api("control/resume", {})
                wait(lambda: any(n >= 201 for n in server.requests))
                api(f"jobs/{first}/pause", {})
                api(f"jobs/{urgent}/pause", {})
                self.assertEqual(api(f"jobs/{first}")["status"], "paused")
                api(f"jobs/{first}/resume", {})
                wait(lambda: api(f"jobs/{first}")["status"] == "downloading")
                self.assertEqual(api(f"jobs/{urgent}")["status"], "paused")

    def test_paused_playback_frees_a_full_queue_without_losing_its_prefix(self):
        with self.server(DOWNLOAD_MAX_CONCURRENT_JOBS="1") as ctx:
            root, _, server, api, wait, running = ctx
            with running():
                background = api("jobs", self.job("background", 101, 80))["id"]
                wait(lambda: api("jobs/" + background)["downloaded_bytes"] > 0)
                album = api("jobs", self.job("album", 201, 80, 10))["id"]
                wait(lambda: api("jobs/" + album)["downloaded_bytes"] > 0)
                api(f"jobs/{album}/pause", {})
                next_album = api("jobs", self.job("next", 401, 16, 10))["id"]
                wait(lambda: api("jobs/" + next_album)["status"] == "completed")
                self.assertEqual(api("jobs/" + album)["status"], "paused")
                api(f"jobs/{album}/resume", {})
                api("control/speedlimit", {"kbps": 0})
                wait(lambda: api("jobs/" + album)["status"] == "completed")
                wait(lambda: api("jobs/" + background)["status"] == "completed")
                self.assertEqual(server.requests.count(201), 1)
                expected = b"".join(bytes([n % 10 + 30]) * 4096 for n in range(201, 281))
                self.assertEqual((root / "album/test.bin").read_bytes(), expected)

    def test_partial_file(self):
        with self.server() as ctx:
            root, database, server, api, wait, running = ctx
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
