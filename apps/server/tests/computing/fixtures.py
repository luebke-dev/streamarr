import pytest

from streamarr.modules.computing.services import runners


def capabilities(*, devices=(), roles=runners.ROLES, transcodes=0, games=0):
    return runners.Capabilities(
        protocol=1,
        hostname="runner",
        roles=list(roles),
        devices=list(devices),
        games=games,
        game_limit=2,
        transcodes=transcodes,
        analysis=0,
        encoders=["libx264"],
        runtime="docker",
    )


def gpu(key="a", vendor="AMD", roles=("gaming", "video")):
    return runners.Device(
        id=key * 16,
        vendor=vendor,
        name=f"{vendor} GPU",
        roles=list(roles),
        encoders=["h264", "hevc"],
    )


def node(key="default", **policy):
    ident = key if key == "default" else key * 32
    return runners.Host(
        runners.Policy(id=ident, **policy),
        f"http://node-{key}:8009",
        "example-test-key" * 3,
    )


@pytest.fixture
def runner_pool(monkeypatch):
    nodes = {}

    async def lookup(self, **_kwargs):
        return nodes[self.id][1]

    async def all_hosts(_db=None):
        return [v[0] for v in nodes.values()]

    monkeypatch.setattr(runners.Host, "sample", lookup)
    monkeypatch.setattr(runners, "hosts", all_hosts)

    def register(host, sample):
        nodes[host.id] = (host, sample)
        return host

    return register


@pytest.fixture
def media_runner(monkeypatch, tmp_path):
    """Stand in for the separate runner on the test-only temporary volume.

    The real transport, ranges, job execution and grants also run against
    Coordinator in the isolated Compose test.
    """
    import asyncio
    import subprocess
    from pathlib import Path
    from uuid import uuid4

    import httpx
    from starlette.responses import FileResponse

    from streamarr.modules.computing.services import delivery

    monkeypatch.delenv("STREAMARR_MEDIA_PROXY", raising=False)
    host = node()
    grants = {}

    def in_fixture(path):
        return path.is_file() and path.resolve().is_relative_to(tmp_path.resolve())

    async def dispatch(role, action, body, **_kwargs):
        path = Path(body["path"] if action == "files" else body["input_path"])
        if not await asyncio.to_thread(in_fixture, path):
            httpx.Response(
                404, request=httpx.Request("POST", host.url)
            ).raise_for_status()
        if action == "files":
            assert role == "files"
            grant = uuid4().hex
            headers = {}
            if body.get("disposition"):
                headers["Content-Disposition"] = body["disposition"]
            grants[grant] = FileResponse(
                path, media_type=body["media_type"], headers=headers
            )
            return host, httpx.Response(201, json={"grant": grant})
        op = body["operation"]
        assert (role, action) == ("analysis", "analyze")
        if op["kind"] == "probe":
            command = [
                "ffprobe",
                "-v",
                "error",
                "-show_format",
                "-show_streams",
                "-of",
                "json",
                str(path),
            ]
        elif op["kind"] in {"check_audio", "check_trailer"}:
            command = [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-xerror",
                "-abort_on",
                "empty_output",
                "-nostats",
                "-progress",
                "pipe:1",
                "-threads",
                "1",
                "-protocol_whitelist",
                "file",
                "-i",
                str(path),
                "-map",
                "0:a:0",
                "-af",
                "asetpts=N/SR/TB",
                *(
                    ["-map", "0:v:0", "-vf", "setpts=PTS-STARTPTS"]
                    if op["kind"] == "check_trailer"
                    else []
                ),
                "-f",
                "null",
                "-",
            ]
        else:
            assert op["kind"] == "cover"
            command = [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(path),
                "-map",
                f"0:{op['index']}",
                "-c",
                "copy",
                "-frames:v",
                "1",
                "-f",
                "image2pipe",
                "pipe:1",
            ]
        out = await asyncio.to_thread(
            subprocess.run, command, capture_output=True, timeout=10
        )
        if out.returncode:
            httpx.Response(
                422, request=httpx.Request("POST", host.url)
            ).raise_for_status()
        return host, httpx.Response(200, content=out.stdout)

    async def relay(_request, target, grant):
        assert target is host
        return grants.pop(grant)

    monkeypatch.setattr(runners, "dispatch", dispatch)
    monkeypatch.setattr(delivery, "_relay", relay)
    return grants
