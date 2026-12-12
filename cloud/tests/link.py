"""Disposable loopback test for encrypted backups and the TLS forwarding path."""

import asyncio
import contextlib
import os
import secrets
import ssl
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch, AsyncMock
from uuid import uuid4

import asyncpg
import httpx
from aiohttp import web
from integration import binary, port, urlsplit, cloud


async def run(root):
    db = os.environ["PILOT_TEST_DATABASE_URL"]
    assert urlsplit(db).hostname == "127.0.0.1" and not urlsplit(db).query
    os.environ.update(
        SECRET_KEY=secrets.token_hex(32),
        DATABASE_URL=db.replace("postgresql://", "postgresql+asyncpg://"),
        STREAMARR_CLOUD_DIR=str(root),
    )
    from streamarr.services import link_backup as vault, link_remote as remote

    private = cloud.key(create=True)
    identity = cloud.public(private)
    cert = root / "test.crt"
    key = root / "test.key"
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
            "subjectAltName=IP:127.0.0.1,DNS:*.home.test",
            "-days",
            "1",
            "-keyout",
            key,
            "-out",
            cert,
        ],
        check=True,
        stderr=subprocess.DEVNULL,
    )
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    verify = ssl.create_default_context(cafile=str(cert))
    api, control, public, gateway, secondary, reserve = [port() for _ in range(6)]

    def addr(p):
        return f"127.0.0.1:{p}"

    origin = "https://" + addr(gateway)
    os.environ.update(
        STREAMARR_CLOUD_URL=origin,
        STREAMARR_CLOUD_CA_FILE=str(cert),
        STREAMARR_LINK_GATEWAY=addr(gateway),
    )
    env = dict(
        os.environ,
        DATABASE_URL=db,
        LISTEN=addr(api),
        TURN_SERVER="localhost:3478",
        TURN_SECRET=secrets.token_hex(32),
        OIDC_ISSUER=origin,
        OIDC_CLIENT_ID="test",
        OIDC_CLIENT_SECRET="test",
        CLOUD_ORIGIN=origin,
        LINK_DOMAIN="home.test",
        LINK_EDGES=addr(control) + "," + addr(secondary),
        EDGE_PUBLIC=addr(public),
        EDGE_CONNECT=addr(control),
        EDGE_CERT=str(cert),
        EDGE_KEY=str(key),
    )
    subprocess.run([binary, "migrate"], env=env, check=True)
    conn = await asyncpg.connect(db)
    household = uuid4()
    await conn.execute(
        "INSERT INTO accounts(household,issuer,subject,public_key) VALUES($1,'test',$2,$3)",
        household,
        str(household),
        identity,
    )

    async def proxy(request):
        async with httpx.AsyncClient(trust_env=False) as client:
            response = await client.post(
                "http://" + addr(api) + request.path,
                content=await request.read(),
                headers={"Content-Type": "application/json"},
            )
            return web.Response(status=response.status_code, body=response.content)

    app = web.Application()
    app.router.add_post("/v1/{action}", proxy)

    async def film(request):
        if request.headers.get("Range") != "bytes=2-5":
            raise web.HTTPBadRequest()
        return web.Response(
            body=b"2345", status=206, headers={"Content-Range": "bytes 2-5/10"}
        )

    app.router.add_get("/film", film)

    async def echo(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for message in ws:
            await ws.send_str(message.data)
        return ws

    app.router.add_get("/ws", echo)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", gateway, ssl_context=ctx).start()
    try:
        with (
            subprocess.Popen([binary], env=env) as server,
            subprocess.Popen([binary, "edge"], env=env) as edge,
            subprocess.Popen(
                [binary, "edge"],
                env=dict(env, EDGE_PUBLIC=addr(reserve), EDGE_CONNECT=addr(secondary)),
            ) as standby,
        ):
            try:
                await asyncio.sleep(0.5)
                info = (await cloud.request(private, "status"))["remote"]
                recovery = cloud.encode(os.urandom(32))
                os.environ["STREAMARR_BACKUP_DIR"] = str(root)
                path = root / "streamarr-db-20261212T001500Z.dump"
                sample = os.getenv("PILOT_TEST_DUMP")
                path.write_bytes(
                    Path(sample).read_bytes()
                    if sample
                    else b"PGDMP" + os.urandom(600000)
                )
                for _ in range(4):
                    uid = (await vault.upload(private, recovery, path))["id"]
                items = (await cloud.request(private, "backup-list"))["items"]
                assert len(items) == 3 and items[0]["id"] == uid
                for invalid in [cloud.encode(os.urandom(32)), "bad"]:
                    try:
                        await vault.recover(private, invalid, uid)
                    except ValueError:
                        continue
                    raise AssertionError("wrong key accepted")
                restored = Path((await vault.recover(private, recovery, uid))["file"])
                assert restored.read_bytes() == path.read_bytes()
                if sample and os.getenv("PILOT_RECOVER_TO"):
                    with Path(os.environ["PILOT_RECOVER_TO"]).open("xb") as out:
                        out.write(restored.read_bytes())
                assert restored.stat().st_mode & 0o077 == 0
                print(
                    "Verified",
                    restored.stat().st_size,
                    "bytes across",
                    items[0]["parts"],
                    "parts",
                )
                other = cloud.Ed25519PrivateKey.generate()
                await conn.execute(
                    "INSERT INTO accounts(household,issuer,subject,public_key) VALUES($1,'test',$2,$3)",
                    uuid4(),
                    str(uuid4()),
                    cloud.public(other),
                )
                for action in ["backup-get", "backup-delete"]:
                    try:
                        await cloud.request(
                            other, action, uid + ".0" if action == "backup-get" else uid
                        )
                    except httpx.HTTPStatusError as err:
                        assert err.response.status_code == 404
                    else:
                        raise AssertionError("cross-account access")
                await cloud.request(private, "backup-delete", uid)
                assert len((await cloud.request(private, "backup-list"))["items"]) == 2
                print(
                    "OK: encrypted dump, key rejection, retention, tenant isolation, deletion"
                )
                with patch.object(remote, "allowed", AsyncMock(return_value=True)):
                    await remote.enable(private, info)
                    task = asyncio.create_task(
                        remote.run(private, remote.enabled(private))
                    )
                    try:
                        async with asyncio.timeout(12):
                            while not remote.online(private):
                                await asyncio.sleep(0.2)

                        async def connect(target):
                            return await asyncio.open_connection(
                                "127.0.0.1",
                                target,
                                ssl=verify,
                                server_hostname=info["host"],
                            )

                        reader, writer = await connect(public)
                        writer.write(
                            b"GET /film HTTP/1.1\r\nHost: home.test\r\nRange: bytes=2-5\r\nConnection: close\r\n\r\n"
                        )
                        reply = await asyncio.wait_for(reader.read(), 5)
                        assert b"206 Partial" in reply and reply.endswith(b"2345"), (
                            reply
                        )
                        writer.close()
                        edge.terminate()
                        edge.wait(timeout=3)
                        reader, writer = await connect(reserve)
                        print(
                            "OK: connected over second edge after first edge shutdown"
                        )
                        writer.write(
                            b"GET /ws HTTP/1.1\r\nHost: home.test\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n"
                        )
                        assert b"101 " in await reader.readuntil(b"\r\n\r\n")
                        writer.write(
                            b"\x81\x82abcd" + bytes([ord("h") ^ 97, ord("i") ^ 98])
                        )
                        assert await reader.readexactly(4) == b"\x81\x02hi"
                        await cloud.request(private, "disconnect")
                        assert await asyncio.wait_for(reader.read(), 12) == b""
                        writer.close()
                        print(
                            "OK: TLS, HTTP Range, WebSocket, active session revocation"
                        )
                    finally:
                        task.cancel()
                        with contextlib.suppress(asyncio.CancelledError):
                            await task
            finally:
                edge.terminate()
                standby.terminate()
                server.terminate()
    finally:
        await conn.close()
        await runner.cleanup()


with tempfile.TemporaryDirectory() as work:
    asyncio.run(asyncio.wait_for(run(Path(work)), 40))
