"""Exercise the Docker boundary with synthetic video and two sleeping guests.

Run on a disposable Docker host using an already built Coordinator
image. Nothing listens on the host. The fixture owns its project, volumes,
bridge, guest image and temporary files. Real account keys are never loaded.
"""

import argparse
import grp
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

BASE = Path(__file__).resolve().parents[2] / "deployment/docker"
# Run in the fixture coordinator. Use the private test runner's temporary key.
CLIENT = """
import base64, hmac, json, sys, time, urllib.request
from pathlib import Path

def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=')

user, path, body = sys.argv[1:]
claims = dict(sub=user,exp=int(time.time())+60,aud="coordinator",
              scope="coordinator:list coordinator:media coordinator:image")
head=encode(b'{"alg":"HS256","typ":"JWT"}')+b"."+encode(json.dumps(claims).encode())
sig=encode(hmac.digest(Path("/run/secrets/runner").read_bytes().strip(),head,'sha256'))
headers={"Authorization":"Bearer "+(head+b"."+sig).decode(),"Content-Type":"application/json"}
request=urllib.request.Request("http://127.0.0.1:8009/api/"+path,body.encode() if body else None,headers)
with urllib.request.urlopen(request,timeout=45) as reply:
    print(reply.read().decode())
"""


# Drop signaling after the server offers both tracks. Reopening must keep
# the existing guest, home and audio server. Keep tickets off the command line.
SIGNAL = r"""
import base64, json, os, socket, sys
info = json.load(sys.stdin)
key = base64.b64encode(os.urandom(16)).decode()
with socket.create_connection(("127.0.0.1", 8009), 15) as ws:
    request = [
        f"GET {info['ws_url']} HTTP/1.1",
        "Host: localhost:8009", "Connection: Upgrade", "Upgrade: websocket",
        "Sec-WebSocket-Version: 13", "Sec-WebSocket-Key: " + key,
        "Sec-WebSocket-Protocol: coordinator, " + info['ws_ticket'], "", "",
    ]
    ws.sendall("\r\n".join(request).encode())
    data = b""
    while len(data) < 65536:
        message = ws.recv(8192)
        assert message, "Signaling closed before SDP"
        data += message
        if b'"offer"' in data and b'm=audio' in data and b'm=video' in data:
            break
    assert data.startswith(b"HTTP/1.1 101") and b'm=audio' in data and b'm=video' in data
"""


def docker(*args, data=None, check=True):
    return subprocess.run(
        ["docker", *args],
        input=data,
        capture_output=True,
        text=True,
        check=check,
        timeout=160,
    )


def inspect(name):
    return json.loads(docker("inspect", name).stdout)[0]


def wait_until(check, message, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if result := check():
            return result
        time.sleep(0.3)
    raise AssertionError(message)


def verify_guest(name, session, other, gpu, pad):
    info = inspect(name)
    config = info["HostConfig"]
    assert not config["Privileged"] and not config["CapAdd"]
    assert "no-new-privileges" in config["SecurityOpt"]
    mounts = {m["Destination"]: m for m in info["Mounts"]}
    assert mounts["/tmp/sockets"]["Source"].endswith("/sessions/" + session)
    assert mounts["/games"]["RW"] is False
    report = "/run/streamarr-launcher"
    assert set(mounts) <= {"/games", "/home/retro", "/tmp/sockets", "/run/udev", report}
    assert mounts[report]["RW"] is True
    docker("exec", "-u", "1000:1000", name, "test", "-w", report)
    devices = [d["PathOnHost"] for d in config["Devices"] or []]
    assert all(
        re.fullmatch(r"/dev/(dri/(card|renderD)|input/(event|js))\d+", d)
        for d in devices
    )
    if pad:
        event = next(d for d in devices if d.startswith("/dev/input/event"))
        # Use the image user and the groups assigned at launch. Overriding
        # the primary group here would hide a missing runtime group grant.
        docker(
            "exec",
            name,
            "python3",
            "-c",
            "import os,sys; assert os.geteuid() == os.getegid() == 1000; "
            "os.close(os.open(sys.argv[1], os.O_RDWR | os.O_NONBLOCK))",
            event,
        )
    else:
        assert not any(d.startswith("/dev/input/") for d in devices)
    if gpu:
        assert config["DeviceRequests"][0]["DeviceIDs"] == [gpu]
        assert any("/dev/dri/renderD" in node for node in devices)
    else:
        assert not config["DeviceRequests"]
    docker(
        "exec",
        name,
        "sh",
        "-ec",
        'test -S "/tmp/sockets/$WAYLAND_DISPLAY" && test ! -e /var/run/docker.sock && '
        "test ! -e /run/streamarr-runtime/control.sock && test ! -e /run/secrets/runner",
    )
    for kind in ("sinks", "sources"):
        result = docker(
            "exec", "-u", "1000:1000", name, "pactl", "list", "short", kind
        ).stdout.splitlines()
        assert len(result) == 1 and session in result[0] and other not in result[0], (
            kind
        )
    # No read access to the other fixture's monitor, even by exact name.
    denied = docker(
        "exec",
        name,
        "timeout",
        "2",
        "parec",
        "--device",
        f"coordinator_sink_{other}.monitor",
        "--raw",
        check=False,
    )
    assert denied.returncode == 1 and not denied.stdout
    assert docker(
        "exec",
        name,
        "pactl",
        "set-sink-mute",
        "coordinator_sink_" + other,
        "1",
        check=False,
    ).returncode


def run_test(compose, project, gpu, pad):
    compose("up", "-d", "--pull", "never", "--wait", "--wait-timeout", "120")
    coordinator = compose("ps", "-q", "coordinator").stdout.strip()
    broker = compose("ps", "-q", "coordinator-runtime").stdout.strip()
    docker(
        "exec",
        coordinator,
        "sh",
        "-ec",
        "test ! -e /var/run/docker.sock && test -S /run/streamarr-runtime/control.sock",
    )
    docker(
        "exec",
        broker,
        "sh",
        "-ec",
        "test -S /var/run/docker.sock && test ! -e /run/secrets/runner",
    )
    assert inspect(broker)["HostConfig"]["NetworkMode"] == "none"
    print(
        "Runtime has no network or API key. Coordinator has no Docker socket.",
        flush=True,
    )

    alice, bob, binding = (str(uuid.uuid4()) for _ in range(3))

    def api(path, body=None, user=alice):
        result = docker(
            "exec",
            coordinator,
            "python3",
            "-c",
            CLIENT,
            user,
            path,
            json.dumps(body) if body is not None else "",
        )
        return json.loads(result.stdout or "null")

    def launch(user):
        payload = {
            "title": "Isolation",
            "app_id": "fixture",
            "app_env": {"STREAMARR_LAUNCHER_BINDING": binding},
            "runtime_profile": "gow-app",
            "render_node": "auto" if gpu else "software",
            "width": 1280,
            "height": 720,
            "start_virtual_compositor": True,
            "start_audio_server": True,
            "app_mounts": [
                {
                    "host": str(Path.cwd() / "data/library/games/fixture"),
                    "container": "/games",
                    "ro": True,
                }
            ],
        }
        return api("launch", payload, user)

    def signal(connection):
        docker(
            "exec",
            "-i",
            coordinator,
            "python3",
            "-c",
            SIGNAL,
            data=json.dumps(connection),
        )
        wait_until(
            lambda: api("sessions")["sessions"][0]["devices"] == 0,
            "Signaling peer did not detach",
        )

    connection = launch(alice)
    one, two = connection["session_id"], launch(bob)["session_id"]
    assert one != two
    prefix = f"coordinator_{project}_session-"
    assert [s["session_id"] for s in api("sessions")["sessions"]] == [one]
    verify_guest(prefix + one, one, two, gpu, pad)
    verify_guest(prefix + two, two, one, gpu, pad)
    first, second = [inspect(prefix + sid) for sid in (one, two)]

    def directory(info, target):
        return next(m["Source"] for m in info["Mounts"] if m["Destination"] == target)

    reports = "/run/streamarr-launcher"
    for info, user in [(first, alice), (second, bob)]:
        assert directory(info, reports).endswith(
            f"/.launcher_inventory/{user}/{binding}"
        )
        assert directory(info, "/home/retro").endswith(f"/apps_state/{user}/fixture")

    def inputs(info):
        return {
            d["PathOnHost"]
            for d in info["HostConfig"]["Devices"] or []
            if d["PathOnHost"].startswith("/dev/input/")
        }

    assert inputs(first).isdisjoint(inputs(second))
    print("Separate audio, home directories and launcher reports verified.", flush=True)
    if pad:
        print("Each guest received only its virtual gamepad.", flush=True)
    if gpu:
        print(
            "Both guests have a private Wayland socket and the selected GPU.",
            flush=True,
        )

    signal(connection)
    path = "/library/movies/generated.mp4"
    api("media/analyze", {"input_path": path, "operation": {"kind": "probe"}})

    def encoder():
        devices = api("media/capabilities")["devices"]
        return next(
            (
                d["id"]
                for d in devices
                if d["vendor"] == "NVIDIA" and "h264" in d["encoders"]
            ),
            None,
        )

    which = wait_until(encoder, "No NVIDIA H.264 encoder", 60) if gpu else "cpu"
    job = api(
        "media/jobs",
        {
            "session_id": "test",
            "input_path": path,
            "gpu": which,
            "hls": {"video_codec": "h264", "hls_time": 2},
        },
    )
    assert job["gpu"] == (which if gpu else None)

    def completed():
        state = api("media/jobs/" + job["task_id"])["status"]
        assert state != "failed", "Conversion failed"
        return state == "completed"

    wait_until(completed, "HLS did not finish")
    assert "#EXT-X-ENDLIST" in Path("data/temp/test.m3u8").read_text()
    assert Path("data/temp/test_000.ts").stat().st_size > 0
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-xerror",
            "-i",
            "data/temp/test.m3u8",
            "-map",
            "0:v:0",
            "-f",
            "null",
            "-",
        ],
        check=True,
    )
    print(
        "Probe and HLS playback output verified with",
        "NVIDIA" if gpu else "CPU",
        flush=True,
    )

    compose("restart", "coordinator-runtime")
    wait_until(
        lambda: inspect(broker)["State"]["Health"]["Status"] == "healthy",
        "Broker did not recover",
    )
    assert [s["session_id"] for s in api("sessions")["sessions"]] == [one]
    assert [s["session_id"] for s in api("sessions", user=bob)["sessions"]] == [two]
    signal(connection)
    assert inspect(prefix + one)["Id"] == first["Id"]
    print("Audio and video signaling reconnected to the original guest.", flush=True)
    api("stop", {"session_id": one})
    verify_guest(prefix + two, two, one, gpu, pad)
    api("stop", {"session_id": two}, bob)
    for sid in (one, two):
        assert docker("inspect", prefix + sid, check=False).returncode
    print("Broker restart, individual stop and survivor audio verified.", flush=True)


def fixture(args):
    project = "coordtest" + secrets.token_hex(5)
    guest = f"{project}/game:fixture"
    # Fail before touching anything if the base is not already present.
    assert re.fullmatch(r"[a-zA-Z0-9._:/@-]+", args.image)
    docker("image", "inspect", args.image)
    for name in ("runner.yaml", "gaming.yaml", "runner-gaming.yaml"):
        shutil.copyfile(BASE / name, name)
    Path("runner.key").write_text(secrets.token_hex(32))
    Path("runner.key").chmod(0o600)
    for d in (
        "runner-state",
        "runner-runtime",
        "data/library/movies",
        "data/library/games/fixture",
        "data/temp",
        "data/cache",
        "data/torrent/downloads",
        "data/usenet/downloads",
        "data/coordinator/state/apps_state",
    ):
        Path(d).mkdir(exist_ok=True, parents=True)
    for path in ("data/cache", "data/temp"):
        Path(path).chmod(0o1777)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=640x360:r=24",
            "-t",
            "5",
            "-an",
            "-threads",
            "2",
            "-c:v",
            "mpeg4",
            "data/library/movies/generated.mp4",
        ],
        check=True,
    )
    os.environ["DATA_DIR"] = str(Path.cwd() / "data")
    os.environ["PWD"] = str(Path.cwd())
    os.environ["RUNNER_BIND"] = "127.0.0.1"
    base = {
        "image": args.image,
        "restart": "no",
        "network_mode": "none",
        "healthcheck": {"interval": "2s"},
    }
    gpu = None
    if args.render:
        node = Path(args.render)
        assert re.fullmatch(r"/dev/dri/renderD\d+", str(node)) and node.is_char_device()
        sysdev = Path("/sys/class/drm") / node.name / "device"
        assert (sysdev / "vendor").read_text().strip() == "0x10de"
        cards = [
            str(Path("/dev/dri") / d.name)
            for d in (sysdev / "drm").iterdir()
            if re.fullmatch(r"card\d+", d.name)
        ]
        gpu = next(
            uid.strip()
            for line in subprocess.check_output(
                ["nvidia-smi", "--query-gpu=pci.bus_id,uuid", "--format=csv,noheader"],
                text=True,
            ).splitlines()
            for bus, uid in [line.split(",")]
            if bus.lower().endswith(sysdev.resolve().name)
        )
        base.update(
            devices=[f"{name}:{name}:rw" for name in [str(node), *cards]],
            deploy={
                "resources": {
                    "reservations": {
                        "devices": [
                            {
                                "driver": "nvidia",
                                "capabilities": ["gpu"],
                                "device_ids": [gpu],
                            }
                        ]
                    }
                }
            },
        )
    rootless = (
        "name=rootless" in docker("info", "--format", "{{.SecurityOptions}}").stdout
    )
    control = os.getenv("DOCKER_HOST", "unix:///var/run/docker.sock")
    if not control.startswith("unix://") or (
        rootless and control == "unix:///var/run/docker.sock"
    ):
        raise ValueError(
            "Use a local Docker Engine and specify its own socket with DOCKER_HOST"
        )
    sock = Path(control.removeprefix("unix://"))
    assert sock.is_socket() and sock.is_absolute()
    services = {}
    for name in ("coordinator-runtime", "coordinator"):
        settings = {"COORDINATOR_GOW_IMAGE": guest, "COORDINATOR_INSTANCE": project}
        if gpu:
            settings["NVIDIA_DRIVER_CAPABILITIES"] = (
                "utility"
                if name == "coordinator-runtime"
                else "compute,video,utility,graphics"
            )
        service = {**base, "environment": settings}
        if name == "coordinator-runtime":
            service["volumes"] = [f"{sock}:/var/run/docker.sock:rw"]
            if args.pad:
                settings["COORDINATOR_VIRTUAL_PAD_GID"] = os.getenv(
                    "COORDINATOR_VIRTUAL_PAD_GID"
                ) or str(grp.getgrnam("input").gr_gid)
        if name == "coordinator" and gpu:
            service["runtime"] = "nvidia"
        if name == "coordinator" and args.pad:
            assert Path("/dev/uinput").is_char_device()
            service["devices"] = [
                *base.get("devices", []),
                "/dev/uinput:/dev/uinput:rw",
            ]
            settings["COORDINATOR_VIRTUAL_PAD"] = "1"
        services[name] = service
    Path("test.json").write_text(json.dumps({"services": services}))

    def compose(*cmd, check=True):
        return docker(
            "compose",
            "--project-name",
            project,
            "--env-file",
            "/dev/null",
            "-f",
            "runner.yaml",
            "-f",
            "runner-gaming.yaml",
            "-f",
            "test.json",
            *cmd,
            check=check,
        )

    docker(
        "build",
        "--pull=false",
        "--network=none",
        "-t",
        guest,
        "-",
        data="FROM "
        + args.image
        + "\nUSER 1000:1000"
        + '\nENTRYPOINT ["/bin/bash","-c","trap \\"exit 0\\" TERM; for n in {1..450}; do sleep 1; done"]\n',
    )
    try:
        run_test(compose, project, gpu, args.pad)
    except BaseException:
        logs = compose("logs", "--no-color", "--tail", "36", check=False)
        print(logs.stdout, flush=True)
        raise
    finally:
        compose("down", "--volumes", check=False)
        owner = f"{project}:coordinator-runtime:{project}"
        for label in ("game-owner", "media-owner"):
            ids = docker(
                "ps", "-aq", "--filter", f"label=io.streamarr.coordinator.{label}={owner}"
            ).stdout.split()
            if ids:
                docker("rm", "-fv", *ids)
        docker("network", "rm", f"coordinator_{project}_session-games", check=False)
        docker("image", "rm", guest, check=False)
        # Docker creates homes and launcher report directories with its
        # own UID mapping. Remove only empty test directories in that
        # namespace so an unprivileged caller can drop the temporary tree.
        profiles = Path.cwd() / "data/coordinator/state/apps_state"
        docker(
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--cap-add=DAC_OVERRIDE",
            "--security-opt=no-new-privileges",
            "-v",
            f"{profiles}:/profiles:rw",
            "--entrypoint",
            "/usr/bin/find",
            args.image,
            "/profiles",
            "-xdev",
            "-depth",
            "-mindepth",
            "1",
            "-type",
            "d",
            "-empty",
            "-delete",
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image")
    parser.add_argument(
        "--render", help="Optional NVIDIA render node on a dedicated test host"
    )
    parser.add_argument(
        "--pad",
        action="store_true",
        help="Allow creation of virtual pads on a dedicated test host",
    )
    opts = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="streamarr-coordinator-") as root:
        before = Path.cwd()
        try:
            os.chdir(root)
            os.umask(0o022)
            fixture(opts)
        except subprocess.CalledProcessError as e:
            raise RuntimeError(e.stderr[-1400:]) from None
        finally:
            os.chdir(before)
