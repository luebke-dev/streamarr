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
        # Keep buffered commands from an old socket in that run's log.
        requests = self.server.requests
        if self.server.silent.is_set():
            # The port accepts TCP but the server never sends its greeting.
            self.request.settimeout(4)
            with contextlib.suppress(OSError):
                self.request.recv(1)
            return
        self.wfile.write(b"200 ready\r\n")
        for line in self.rfile:
            command = line.split()[0]
            if command == b"AUTHINFO":
                with self.server.lock:
                    self.server.attempts += 1
                    full = self.server.attempts > self.server.login_limit
                if full:
                    self.wfile.write(b"502 Too many connections\r\n")
                    return
            if self.server.offline.is_set() and command in {b"BODY", b"STAT"}:
                self.wfile.write(b"400 temporarily unavailable\r\n")
                continue
            if command in {b"BODY", b"STAT"} and line.split()[1] in self.server.missing:
                self.wfile.write(b"430 no such article\r\n")
                continue
            if command == b"BODY":
                number = int(line.split()[1].strip(b"<>").split(b"@")[0])
                requests.append(number)
                if gate := self.server.hold.get(number):
                    gate.wait(8)
                if number == 37 and requests.count(number) == 1:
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
            try:
                self.wfile.write(answer)
            except (BrokenPipeError, ConnectionResetError):
                return  # The tests deliberately restart clients mid-response.


class Restart(unittest.TestCase):
    @contextlib.contextmanager
    def server(self, **overrides):
        with (
            tempfile.TemporaryDirectory() as folder,
            socketserver.ThreadingTCPServer(("127.0.0.1", 0), Articles) as server,
        ):
            server.requests = []
            server.attempts = 0
            server.login_limit = float("inf")
            server.lock = threading.Lock()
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

            def api(path, body=None, method=None):
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/{path}",
                    method=method,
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
            def running(**restart_overrides):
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
                        **restart_overrides,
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

    def test_one_file_uses_the_pool_and_commits_only_in_order(self):
        for depth in (1, 4):
            with self.subTest(depth=depth), self.server(
                USENET_CONNECTIONS="4", NNTP_PIPELINE_REQUESTS=str(depth),
                DOWNLOAD_MAX_CONCURRENT_JOBS="1", SPEED_LIMIT_KBPS="0"
            ) as ctx:
                root, _, server, api, wait, running = ctx
                gate = threading.Event()
                # Hold the first reply on each socket. One connection cannot
                # service the next batch before receiving its first reply.
                server.hold.update(dict.fromkeys(range(101, 165), gate))
                with running():
                    job = api("jobs", self.job("parallel", 101, 64))["id"]
                    try:
                        wait(lambda: len(server.requests) >= 4)
                        self.assertEqual(api("status")["connections"], 4)
                        self.assertEqual(sorted(server.requests), [101 + i * depth for i in range(4)])
                    finally:
                        gate.set()
                    wait(lambda: api("jobs/" + job)["status"] == "completed")
                    self.assertEqual(sorted(server.requests), list(range(101, 165)))
                    expected = b"".join(bytes([n % 10 + 30]) * 4096 for n in range(101, 165))
                    self.assertEqual((root / "parallel/test.bin").read_bytes(), expected)

    def test_slow_first_pipeline_keeps_later_articles_bounded_and_out_of_the_file(self):
        with self.server(
            USENET_CONNECTIONS="4", NNTP_PIPELINE_REQUESTS="4",
            DOWNLOAD_MAX_CONCURRENT_JOBS="1", SPEED_LIMIT_KBPS="0"
        ) as ctx:
            root, db, server, api, wait, running = ctx
            server.hold[101] = gate = threading.Event()
            with running():
                job = api("jobs", self.job("ordered", 101, 160))["id"]
                try:
                    wait(lambda: 116 in server.requests)
                    # Three pipelines are complete. Credit them once without
                    # publishing an out-of-order file or an invalid prefix.
                    wait(lambda: api("jobs/" + job)["downloaded_bytes"] == 12 * 4096)
                    self.assertGreater(api("jobs/" + job)["speed_bps"], 0)
                    self.assertLessEqual(len(server.requests), 4 * 4)
                    for suffix in ("", "-wal", "-shm"):
                        sidecar = Path(str(db) + ".parts" + suffix)
                        self.assertEqual(sidecar.stat().st_mode & 0o077, 0)
                    self.assertFalse((root / "stage" / job / "test.bin").exists())
                    with contextlib.closing(sqlite3.connect(db)) as conn:
                        self.assertIsNone(conn.execute("SELECT segments FROM file_prefix WHERE job=?", (job,)).fetchone())
                finally:
                    gate.set()
                wait(lambda: api("jobs/" + job)["status"] == "completed")
                expected = b"".join(bytes([n % 10 + 30]) * 4096 for n in range(101, 261))
                self.assertEqual((root / "ordered/test.bin").read_bytes(), expected)

    @staticmethod
    def saved_articles(db, job):
        with contextlib.closing(sqlite3.connect(str(db) + ".parts")) as conn:
            return {r[0] for r in conn.execute(
                "SELECT idx FROM part WHERE job=?", (job,)
            )}

    def test_restart_reuses_verified_articles_around_a_gap_with_changed_pipeline(self):
        for corrupt in (False, True):
            with self.subTest(corrupt=corrupt), self.server(
                USENET_CONNECTIONS="4", NNTP_PIPELINE_REQUESTS="4", SPEED_LIMIT_KBPS="0"
            ) as (root, db, server, api, wait, running):
                # Stop in the middle of the first pipeline. Other responses
                # are complete, but there is no contiguous file checkpoint yet.
                server.hold[102] = gate = threading.Event()
                try:
                    with running():
                        job = api("jobs", self.job("gap", 101, 80))["id"]
                        wait(lambda: api("jobs/" + job)["downloaded_bytes"] == 13 * 4096)
                        self.assertFalse((root / "gap/test.bin").exists())
                    cached = self.saved_articles(db, job)
                    self.assertEqual(cached, {0, *range(4, 16)})
                    if corrupt:
                        with contextlib.closing(sqlite3.connect(str(db) + ".parts")) as conn:
                            conn.execute("UPDATE part SET body=zeroblob(4096) WHERE job=? AND idx=5", (job,))
                            conn.commit()
                        cached.remove(5)
                finally:
                    gate.set()
                server.requests = []
                with running(USENET_CONNECTIONS="3", NNTP_PIPELINE_REQUESTS="7"):
                    wait(lambda: api("jobs/" + job)["status"] == "completed")
                    expected = [n for n in range(101, 181) if n-101 not in cached]
                    self.assertEqual(sorted(server.requests), expected)
                    self.assertEqual(self.saved_articles(db, job), set())
                    self.assertEqual(api("jobs/" + job)["downloaded_bytes"], 80 * 4096)
                    data = b"".join(bytes([n % 10 + 30]) * 4096 for n in range(101, 181))
                    self.assertEqual((root / "gap/test.bin").read_bytes(), data)

    def test_paused_gap_survives_restart_and_a_job_with_the_same_filename(self):
        with self.server(
            USENET_CONNECTIONS="4", NNTP_PIPELINE_REQUESTS="4",
            DOWNLOAD_MAX_CONCURRENT_JOBS="1", SPEED_LIMIT_KBPS="0"
        ) as (root, db, server, api, wait, running):
            server.hold[101] = gate = threading.Event()
            try:
                with running():
                    first = api("jobs", self.job("paused", 101, 80))["id"]
                    wait(lambda: api("jobs/" + first)["downloaded_bytes"] == 12 * 4096)
                    self.assertEqual(api(f"jobs/{first}/pause", {})["status"], "paused")
            finally:
                gate.set()
            saved = self.saved_articles(db, first)
            self.assertEqual(saved, set(range(4, 16)))
            server.requests = []
            with running():
                # Same filename, different NZB and content.
                other = api("jobs", self.job("next", 202, 32))["id"]
                wait(lambda: api("jobs/" + other)["status"] == "completed")
                self.assertEqual(api("jobs/" + first)["status"], "paused")
                self.assertEqual(sorted(server.requests), list(range(202, 234)))
                self.assertEqual(self.saved_articles(db, first), saved)
                api(f"jobs/{first}/resume", {})
                wait(lambda: api("jobs/" + first)["status"] == "completed")
                self.assertEqual(self.saved_articles(db, first), set())
                requested = [n for n in server.requests if n < 202]
                self.assertEqual(sorted(requested), [n for n in range(101, 181) if n-101 not in saved])
                for name, numbers in [("paused", range(101, 181)), ("next", range(202, 234))]:
                    data = b"".join(bytes([n % 10 + 30]) * 4096 for n in numbers)
                    self.assertEqual((root / name / "test.bin").read_bytes(), data)

    def test_cancel_during_gap_cannot_recreate_cached_articles(self):
        with self.server(
            USENET_CONNECTIONS="4", NNTP_PIPELINE_REQUESTS="4", SPEED_LIMIT_KBPS="0"
        ) as (root, db, server, api, wait, running):
            server.hold[101] = gate = threading.Event()
            with running():
                job = api("jobs", self.job("cancelled", 101, 80))["id"]
                try:
                    wait(lambda: api("jobs/" + job)["downloaded_bytes"] == 12 * 4096)
                    self.assertTrue(self.saved_articles(db, job))
                    self.assertEqual(api(f"jobs/{job}", method="DELETE")["status"], "cancelled")
                finally:
                    gate.set()
                other = api("jobs", self.job("other", 301, 8))["id"]
                wait(lambda: api("jobs/" + other)["status"] == "completed")
                self.assertEqual(self.saved_articles(db, job), set())
                self.assertFalse((root / "cancelled/test.bin").exists())

    def test_unavailable_article_cache_preserves_ordered_downloads(self):
        with self.server(SPEED_LIMIT_KBPS="0") as (root, db, _, api, wait, running):
            # The cache must never damage an existing directory or prevent
            # startup, even when it cannot create its SQLite file.
            blocker = Path(str(db) + ".parts")
            blocker.mkdir()
            with running():
                job = api("jobs", self.job("no_cache", 101, 32))["id"]
                wait(lambda: api("jobs/" + job)["status"] == "completed")
                self.assertEqual(api("jobs/" + job)["downloaded_bytes"], 32 * 4096)
                data = b"".join(bytes([n % 10 + 30]) * 4096 for n in range(101, 133))
                self.assertEqual((root / "no_cache/test.bin").read_bytes(), data)
                self.assertEqual(list(blocker.iterdir()), [])

    def test_server_at_capacity_keeps_active_sockets_and_finishes_the_same_job(self):
        with self.server(
            USENET_CONNECTIONS="24", NNTP_PIPELINE_REQUESTS="4",
            DOWNLOAD_MAX_CONCURRENT_JOBS="1", SPEED_LIMIT_KBPS="0"
        ) as ctx:
            root, _, server, api, wait, running = ctx
            server.login_limit = 2
            gate = threading.Event()
            server.hold.update(dict.fromkeys(range(101, 261), gate))
            with running():
                job = api("jobs", self.job("limited", 101, 160))["id"]
                try:
                    wait(lambda: len(server.requests) == 2 and server.attempts > 2)
                    self.assertEqual(api("status")["connections"], 2)
                    self.assertEqual(api("jobs/" + job)["status"], "downloading")
                finally:
                    gate.set()
                wait(lambda: api("jobs/" + job)["status"] == "completed")
                # No retry storm after the first rejection, even when the
                # number of active pipelines exceeds the server's allowance.
                self.assertLessEqual(server.attempts, server.login_limit + 6)
                self.assertEqual(sorted(server.requests), list(range(101, 261)))
                expected = b"".join(bytes([n % 10 + 30]) * 4096 for n in range(101, 261))
                self.assertEqual((root / "limited/test.bin").read_bytes(), expected)

    def test_selective_recovery_uses_the_pool_and_publishes_only_complete_volumes(self):
        # A stub repair tool requests one volume. Check its contents after publication.
        # All data, including the damaged article, is synthetic.
        settings = {"USENET_CONNECTIONS": "4", "NNTP_PIPELINE_REQUESTS": "4",
                    "DOWNLOAD_MAX_CONCURRENT_JOBS": "1", "SPEED_LIMIT_KBPS": "0"}
        with tempfile.TemporaryDirectory() as tools, self.server(PATH=tools, **settings) as ctx:
            root, _, server, api, wait, running = ctx
            tool = Path(tools) / "par2repair"
            tool.write_text(
                "#!/bin/sh\n"
                "if [ -e test.vol0+1.par2 ]; then echo 'Repair complete'; exit 0; fi\n"
                "echo 'You need 1 more recovery block to be able to repair.'; exit 2\n"
            )
            tool.chmod(0o700)
            server.missing.add(b"<103@test>")
            gate = threading.Event()
            server.hold.update(dict.fromkeys(range(301, 317), gate))
            parts = []
            for name, start, count in [
                ("test.bin", 101, 8), ("test.par2", 201, 1),
                ("test.vol0+1.par2", 301, 16), ("test.vol1+2.par2", 401, 16)
            ]:
                segments = "".join(
                    f'<segment bytes="4096" number="{n}">{n}@test</segment>'
                    for n in range(start, start + count)
                )
                parts.append(f'<file subject="&quot;{name}&quot;"><segments>{segments}</segments></file>')
            with running():
                job = api("jobs", {
                    "name": "recovery",
                    "nzb_content": base64.b64encode(("<nzb>" + "".join(parts) + "</nzb>").encode()).decode(),
                })["id"]
                try:
                    wait(lambda: sum(n >= 301 for n in server.requests) == 4)
                    self.assertEqual(api("status")["connections"], 4)
                    self.assertFalse((root / "stage" / job / "test.vol0+1.par2").exists())
                    self.assertEqual(api("jobs/" + job)["processing"]["phase"], "recovering")
                    other = api("jobs", self.job("after-repair", 901, 1))["id"]
                    self.assertEqual(api("jobs/" + other)["status"], "queued")
                    api(f"jobs/{other}/pause", {})
                finally:
                    gate.set()
                wait(lambda: api("jobs/" + job)["status"] == "completed")
                expected = b"".join(bytes([n % 10 + 30]) * 4096 for n in range(301, 317))
                self.assertEqual((root / "recovery/test.vol0+1.par2").read_bytes(), expected)
                self.assertEqual(sorted(n for n in server.requests if n >= 301), list(range(301, 317)))
                self.assertFalse((root / "recovery/.streamarr-unpack").exists())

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
                    # 101 is safe even though 102 in its pipeline is blocked.
                    self.assertEqual(current["downloaded_bytes"], 6 * 4096)
                    self.assertEqual(current["progress"], 60)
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

    @contextlib.contextmanager
    def held_archive(self, direct=False):
        # The private reader streams half of its declared output and blocks
        # until the test explicitly lets it finish. No real archives or network.
        with tempfile.TemporaryDirectory() as tools, self.server(
            PATH=tools, DOWNLOAD_MAX_CONCURRENT_JOBS="1", SPEED_LIMIT_KBPS="0",
            DIRECT_UNPACK=str(direct).lower(),
        ) as ctx:
            root, db, server, api, wait, running = ctx
            reader = Path(tools) / "unrar"
            reader.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = lt ]; then\n"
                "  printf 'Name: demo.bin\\nType: File\\nSize: 8\\n'; exit 0\n"
                "fi\n"
                "printf 0123\n"
                "while [ ! -e release ]; do /bin/sleep 0.05; done\n"
                "printf 4567\n"
            )
            reader.chmod(0o700)
            with running():
                first = api("jobs", self.archive_job("first", [(101, "first.rar", 4096)]))["id"]
                try:
                    wait(lambda: api("jobs/" + first).get("processing", {}).get("processed_bytes") == 4)
                    yield root, db, server, api, wait, first
                finally:
                    (root / "release").touch()

    def test_one_transfer_overlaps_extraction_without_building_an_archive_backlog(self):
        for direct in (False, True):
            with self.subTest(direct=direct), self.held_archive(direct) as ctx:
                root, _, server, api, wait, first = ctx
                server.hold[201] = gate = threading.Event()
                try:
                    second = api("jobs", self.archive_job("second", [(201, "second.rar", 4096)]))["id"]
                    third = api("jobs", self.job("third", 301, 1))["id"]
                    wait(lambda: 201 in server.requests)
                    jobs = {row["id"]: row for row in api("jobs?active_only=true")}
                    self.assertEqual(jobs[first]["processing"], {
                        "phase": "extracting", "processed_bytes": 4, "total_bytes": 8,
                    })
                    self.assertEqual(jobs[first]["speed_bps"], 0)
                    self.assertNotIn("processing", jobs[second])
                    self.assertEqual(jobs[third]["status"], "queued")
                    self.assertFalse((root / "first/demo.bin").exists())
                finally:
                    gate.set()
                wait(lambda: api("jobs/" + second).get("processing", {}).get("phase") == "waiting")
                self.assertEqual(server.requests, [101, 201])
                self.assertFalse((root / "stage" / second / ".streamarr-unpack").exists())
                (root / "release").touch()
                for job in (first, second, third):
                    wait(lambda: api("jobs/" + job)["status"] == "completed")
                    self.assertNotIn("processing", api("jobs/" + job))
                for name in ("first", "second"):
                    self.assertEqual((root / name / "demo.bin").read_bytes(), b"01234567")
                self.assertEqual(server.requests, [101, 201, 301])

    def test_pause_during_extraction_releases_lane_and_resumes_without_refetching(self):
        with self.held_archive() as (root, _, server, api, wait, first):
            paused = api(f"jobs/{first}/pause", {})
            self.assertEqual(paused["status"], "paused")
            self.assertNotIn("processing", paused)
            second = api("jobs", self.job("second", 201, 1))["id"]
            wait(lambda: api("jobs/" + second)["status"] == "completed")
            self.assertFalse((root / "stage" / first / ".streamarr-unpack").exists())
            self.assertFalse((root / "first/demo.bin").exists())
            self.assertEqual(api("jobs/" + first)["status"], "paused")
            (root / "release").touch()
            api(f"jobs/{first}/resume", {})
            wait(lambda: api("jobs/" + first)["status"] == "completed")
            self.assertEqual((root / "first/demo.bin").read_bytes(), b"01234567")
            self.assertEqual(server.requests, [101, 201])

    def test_pause_blocks_next_transfer_and_cancel_during_extraction_cannot_publish(self):
        with self.held_archive() as (root, _, server, api, wait, first):
            self.assertTrue(api("control/pause", {})["paused"])
            next_id = api("jobs", self.job("next", 201, 1))["id"]
            paused = api("jobs", self.job("paused", 301, 1, 10))["id"]
            api(f"jobs/{paused}/pause", {})
            result = api(f"jobs/{first}", method="DELETE")
            self.assertEqual(result["status"], "cancelled")
            self.assertNotIn("processing", result)
            (root / "release").touch()
            self.assertEqual(api("jobs/" + next_id)["status"], "queued")
            self.assertFalse(api("control/resume", {})["paused"])
            wait(lambda: api("jobs/" + next_id)["status"] == "completed")
            self.assertEqual(api("jobs/" + paused)["status"], "paused")
            self.assertEqual(server.requests, [101, 201])
            self.assertFalse((root / "first/demo.bin").exists())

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

    @unittest.skipUnless(shutil.which("7z"), "needs the 7z archive reader")
    def test_split_7z_publishes_only_after_full_verification(self):
        with self.server(PATH=os.environ["PATH"], SPEED_LIMIT_KBPS="0") as ctx:
            root, _, server, api, wait, running = ctx
            inputs = root / "inputs"
            inputs.mkdir()
            media = inputs / "Example.Movie.2025.2160p.mkv"
            media.write_bytes(bytes(range(256)) * 393)
            subprocess.run(
                ["7z", "a", "-t7z", "-mx0", "-pfixture-key", "-mhe=on",
                 "-v1024b", "fixture.7z", media.name],
                cwd=inputs, stdout=subprocess.DEVNULL, check=True,
            )
            files = []
            for n, part in enumerate(sorted(inputs.glob("fixture.7z.*")), 101):
                server.frames[n] = part.read_bytes()
                files.append((n, part.name, part.stat().st_size))
            self.assertGreater(len(files), 90)
            with running():
                for name, pieces, password in [
                    ("complete", files[::-1], "fixture-key"),
                    ("missing-volume", files[:1] + files[2:], "fixture-key"),
                    ("truncated", files[:-1], "fixture-key"),
                    ("invalid-password", files, "incorrect"),
                ]:
                    with self.subTest(name=name):
                        payload = self.archive_job(name, pieces)
                        header = f'<head><meta type="password">{password}</meta></head>'
                        xml = base64.b64decode(payload["nzb_content"]).decode()
                        xml = xml.replace("<nzb>", "<nzb>" + header)
                        payload["nzb_content"] = base64.b64encode(xml.encode()).decode()
                        job = api("jobs", payload)["id"]
                        wait(lambda job=job: api("jobs/" + job)["status"] in {"completed", "failed"})
                        result = api("jobs/" + job)
                        self.assertNotIn(password, json.dumps(result))
                        folder = root / name
                        if name == "complete":
                            self.assertEqual(result["status"], "completed", result.get("error"))
                            self.assertEqual(list(folder.iterdir()), [folder / media.name])
                            self.assertEqual((folder / media.name).read_bytes(), media.read_bytes())
                        else:
                            self.assertEqual(result["status"], "failed")
                            self.assertFalse(folder.exists() and any(folder.iterdir()))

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
                # Different pipelines may reach the provider in either order.
                # All eight requests must still belong to the playback job.
                self.assertEqual(sorted(server.requests[:8]), list(range(901, 909)))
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
            saved = self.saved_articles(database, active)
            server.offline.clear()
            server.requests.clear()
            with running():
                api("control/speedlimit", {"kbps": 0})
                wait(lambda: api("jobs/" + pending)["status"] == "completed")
                self.assertEqual(api("jobs/" + active)["status"], "completed")
                needed = [n for n in range(101 + count, 181) if n - 101 not in saved]
                self.assertEqual(sorted(server.requests[:len(needed)]), needed)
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
            saved = self.saved_articles(database, job["id"])
            server.requests.clear()
            with running():
                self.assertTrue(api("control")["paused"])
                self.assertFalse(server.requests)
                api("control/resume", {})
                wait(lambda: api("jobs/" + job["id"])["status"] == "completed")
                self.assertEqual(set(server.requests), {n for n in range(count + 1, 81) if n - 1 not in saved})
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
