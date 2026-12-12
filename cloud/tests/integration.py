"""Loopback-only test with disposable Postgres, two API replicas and real coturn."""

import asyncio
import hashlib
import itertools
import os
import re
import secrets
import socket
import ssl
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
from aiohttp import web
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Response
from jose import jwt

from streamarr.services import cloud

binary = Path(__file__).resolve().parents[1] / "target/debug/streamarr-cloud"


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def run(root):
    db = os.environ["PILOT_TEST_DATABASE_URL"]
    if urlsplit(db).hostname != "127.0.0.1" or urlsplit(db).query:
        raise ValueError("use a disposable loopback database")
    os.environ.update(
        SECRET_KEY=secrets.token_hex(32),
        DATABASE_URL=db.replace("postgresql://", "postgresql+asyncpg://"),
    )
    from streamarr.api.v1.cloud import Command, change, status, usage

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nums = key.public_key().public_numbers()
    signing_key = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    tlskey = root / "tls.key"
    cert = root / "tls.crt"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-addext",
            "basicConstraints=critical,CA:FALSE",
            "-days",
            "1",
            "-keyout",
            tlskey,
            "-out",
            cert,
        ],
        check=True,
        stderr=subprocess.DEVNULL,
    )
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, tlskey)
    tlsport = port()
    origin = f"https://127.0.0.1:{tlsport}"
    issuer = origin + "/id"
    backends = [f"127.0.0.1:{port()}" for _ in range(2)]
    cycle = itertools.cycle(backends)
    handled = {}
    turn = port()
    secret = secrets.token_hex(32)
    log = root / "relay.log"
    env = dict(
        os.environ,
        DATABASE_URL=db,
        OIDC_CLIENT_ID="test",
        OIDC_CLIENT_SECRET="test",
        OIDC_ISSUER=issuer,
        OIDC_CA_FILE=str(cert),
        CLOUD_ORIGIN=origin,
        TURN_SERVER=f"127.0.0.1:{turn}",
        TURN_SECRET=secret,
        RELAY_LOG_PATH=str(log),
        RELAY_LOG_ID=secrets.token_hex(10),
    )
    os.environ.update(
        STREAMARR_CLOUD_URL=origin,
        STREAMARR_CLOUD_DIR=str(root / "identity"),
        STREAMARR_CLOUD_CA_FILE=str(cert),
    )
    auth = {}
    proofs = []

    async def proxy(request):
        path = request.path
        if path == "/id/.well-known/openid-configuration":
            return web.json_response(
                dict(
                    issuer=issuer,
                    authorization_endpoint=issuer + "/authorize",
                    token_endpoint=issuer + "/token",
                    jwks_uri=issuer + "/jwks",
                    response_types_supported=["code"],
                    subject_types_supported=["public"],
                    id_token_signing_alg_values_supported=["RS256"],
                )
            )
        if path == "/id/jwks":
            return web.json_response(
                {
                    "keys": [
                        dict(
                            kid="rsa",
                            kty="RSA",
                            alg="RS256",
                            use="sig",
                            n=cloud.encode(nums.n.to_bytes(256, "big")),
                            e="AQAB",
                        )
                    ]
                }
            )
        if path == "/id/token":
            form = await request.post()
            assert (
                cloud.encode(hashlib.sha256(form["code_verifier"].encode()).digest())
                == auth["code_challenge"]
            )
            now = int(time.time())
            claims = dict(
                iss=issuer,
                aud="test",
                sub="owner",
                iat=now,
                exp=now + 120,
                nonce=auth["nonce"],
                email="owner@example.org",
                email_verified=True,
            )
            return web.json_response(
                dict(
                    id_token=jwt.encode(
                        claims, signing_key, algorithm="RS256", headers={"kid": "rsa"}
                    ),
                    access_token="unused",
                    token_type="Bearer",
                )
            )
        if path == "/v1/turn":
            proofs.append(await request.read())
        async with httpx.AsyncClient(trust_env=False) as client:
            handled[path] = next(cycle)
            response = await client.request(
                request.method,
                "http://" + handled[path] + request.path_qs,
                headers={
                    k: v
                    for k, v in request.headers.items()
                    if k.lower() in ("content-type", "cookie")
                },
                content=await request.read(),
            )
            return web.Response(
                status=response.status_code,
                headers={
                    k: v
                    for k, v in response.headers.items()
                    if k in ("set-cookie", "location", "content-type", "cache-control")
                },
                body=response.content,
            )

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", proxy)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", tlsport, ssl_context=ctx).start()
    children = []
    try:
        subprocess.run([binary, "migrate"], env=env, check=True)
        for addr in backends:
            children.append(subprocess.Popen([binary], env=dict(env, LISTEN=addr)))
        config = root / "turnserver.conf"
        config.write_text(f"""listening-ip=127.0.0.1
relay-ip=127.0.0.1
listening-port={turn}
min-port=54100
max-port=54149
realm=test.local
use-auth-secret
static-auth-secret={secret}
no-tls
no-dtls
no-cli
no-multicast-peers
allow-loopback-peers
relay-threads=1
userdb={root}/db
pidfile={root}/pid
verbose
log-file=stdout
""")
        with log.open("wb") as out:
            children.append(
                subprocess.Popen(
                    ["stdbuf", "-oL", "turnserver", "-c", config],
                    stdout=out,
                    stderr=out,
                )
            )
        await asyncio.sleep(0.6)
        assert all(p.poll() is None for p in children)

        async def change_state(action, approval=""):
            return await change(
                Command(action=action, approval=approval), None, Response()
            )

        start = await change_state("start")
        async with httpx.AsyncClient(
            verify=ssl.create_default_context(cafile=str(cert)), trust_env=False
        ) as browser:
            r = await browser.get(start["url"])
            assert r.status_code == 303, r.status_code
            auth.update(
                {
                    k: v[0]
                    for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()
                }
            )
            assert auth["code_challenge_method"] == "S256"
            assert (
                await browser.get(origin + "/callback?code=bad&state=bad")
            ).status_code == 403
            cb = origin + "/callback?code=test&state=" + auth["state"]
            r = await browser.get(cb)
            assert r.status_code == 200 and start["fingerprint"] in r.text, (
                r.status_code
            )
            assert (await browser.get(cb)).status_code == 410
            approval = re.search('name="approval" value="([^"]+)"', r.text)[1]
            assert (
                await browser.post(origin + "/approve", data={"approval": approval})
            ).status_code == 200
        # Simulate the load balancer removing the replica that accepted approval.
        failed = backends.index(handled["/approve"])
        children[failed].kill()
        children[failed].wait(timeout=4)
        cycle = itertools.cycle([backends[1 - failed]])
        pending = await status(None, Response())
        assert pending["email"] == "owner@example.org" and not pending["connected"]
        linked = await change_state("activate", pending["approval"])
        assert linked["connected"] and linked["plan"] == "pilot"
        assert linked["email"] == pending["email"]
        assert handled["/v1/activate"] != handled["/approve"]
        print("OK: activated after loss of approving replica", flush=True)
        children[failed] = subprocess.Popen(
            [binary], env=dict(env, LISTEN=backends[failed])
        )
        await asyncio.sleep(0.5)
        cycle = itertools.cycle(backends)
        assert (await change_state("enable"))["relay"]
        private = cloud.key()
        lease = await cloud.request(private, "turn")
        assert 3500 < lease["expires_at"] - time.time() <= 3600
        async with httpx.AsyncClient(
            verify=ssl.create_default_context(cafile=str(cert)), trust_env=False
        ) as browser:
            replay = await browser.post(
                origin + "/v1/turn",
                content=proofs[0],
                headers={"content-type": "application/json"},
            )
            assert replay.status_code == 401
            altered = await browser.post(
                origin + "/v1/disconnect",
                content=proofs[0],
                headers={"content-type": "application/json"},
            )
            assert altered.status_code == 401
        print(
            "OK: OIDC, PKCE, state, replay, two replicas, local admin, TURN lease",
            flush=True,
        )
        client = subprocess.run(
            [
                "turnutils_uclient",
                "-t",
                "-y",
                "-c",
                "-n",
                "20",
                "-p",
                str(turn),
                "-u",
                lease["username"],
                "-w",
                lease["credential"],
                "127.0.0.1",
            ],
            capture_output=True,
            timeout=18,
        )
        assert client.returncode == 0, client.returncode
        await asyncio.sleep(0.6)
        children[-1].terminate()
        children[-1].wait(timeout=4)
        counts = [
            int(line.split("sb=")[-1])
            for line in log.read_text().splitlines()
            if "usage: realm=" in line and lease["username"] in line
        ]
        assert sum(counts) > 0, (len(counts), client.stdout[-250:])
        for _ in range(2):
            subprocess.run([binary, "meter-once"], env=env, check=True)
            result = await usage(None, Response())
            assert (
                result["months"][0]["bytes"] == sum(counts) and result["collecting"]
            ), result
        print(
            "OK: coturn traffic, repeated import, monthly usage",
            sum(counts),
            flush=True,
        )
        assert not (await change_state("disconnect"))["connected"]
        try:
            await cloud.request(private, "turn")
        except httpx.HTTPStatusError as exc:
            assert exc.response.status_code == 401
        else:
            raise AssertionError("Revoked key still accepted")
        print("OK: disconnected, old key refused")
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=12)
        await runner.cleanup()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        asyncio.run(run(Path(work)))
