"""Check the signed API of the running image inside --network=none."""

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.request
import uuid


def call(path, data=None, expected=200, service="ytdlp", method=None):
    raw = json.dumps(data).encode() if data is not None else None
    verb = method or ("GET" if raw is None else "POST")
    req = urllib.request.Request(
        "http://127.0.0.1:3000/api/" + path, data=raw, method=verb
    )
    if raw is not None:
        req.add_header("Content-Type", "application/json")
    if service:
        timestamp = int(time.time())
        payload = (
            f"streamarr-v1\n{service}\n{timestamp}\napi\n{verb}\n/api/{path}\n".encode()
            + (raw or b"")
        )
        tag = hmac.new(
            os.environ["WEBHOOK_SECRET"].encode(), payload, hashlib.sha256
        ).digest()
        req.add_header(
            "x-streamarr-signature",
            f"{timestamp}." + base64.urlsafe_b64encode(tag).decode().rstrip("="),
        )
    try:
        res = urllib.request.urlopen(req, timeout=4)
    except urllib.error.HTTPError as error:
        res = error
    with res:
        assert res.status == expected, (path, res.status, expected)
        return json.load(res) if expected == 200 else None


assert call("health", service=None)["status"] == "ok"
call("status", service=None, expected=401)
call("status", service="torrent", expected=401)
assert not call("status")["paused"]
assert call("control/pause", method="POST")["paused"]
assert call("control/speedlimit", {"kbps": 120})["speed_limit_kbps"] == 120
call("inspect", {"source_id": "bad", "kind": "audio"}, 400)
call("inspect", {"source_id": "USERFIX1234"}, 422)
source = {"source_id": "USERFIX1234", "kind": "trailer"}
call("inspect", source, 429)
call("search", {"query": "Lab Calibration"}, 429)
call("search", {"query": ""}, 400)
job = str(uuid.uuid4())
data = {
    "job_id": job,
    "selection": {"source": source, "fingerprint": "0" * 64},
    "priority": 5,
}
call("jobs", data | {"url": "https://invalid"}, 422)
assert call("jobs", data)["id"] == job
assert call("jobs", data)["id"] == job
assert len(call("jobs?active_only=true")) == 1
assert call("jobs/" + job + "/pause", method="POST")["status"] == "paused"
assert call("jobs/" + job + "/resume", method="POST")["status"] == "queued"
assert call("jobs/" + job, method="DELETE")["status"] == "cancelled"
assert not call("control/resume", method="POST")["paused"]
print("Image OK. Signed API, replay, isolation, pause, rate, cancellation.")
