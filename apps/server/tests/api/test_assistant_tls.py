"""Verify private TLS trust at the actual HTTP boundary with a throwaway certificate."""

import asyncio
import contextlib
import ipaddress
import json
import secrets
import ssl
import subprocess

import httpx
import pytest

from streamarr.infrastructure.http import net
from streamarr.modules.automation.schemas.assistant import AssistantWrite
from streamarr.modules.automation.services.assistant import AssistantError, prepare


async def test_gateway_certificate_is_scoped_and_checked_before_sending_a_bearer(
    monkeypatch, tmp_path
):
    key, cert = tmp_path / "key.pem", tmp_path / "root.pem"
    await asyncio.to_thread(
        subprocess.run,
        [
            "openssl",
            "req",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-new",
            "-x509",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=models.invalid",
            "-addext",
            "subjectAltName=DNS:models.invalid",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
    )
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    seen = []
    secret = secrets.token_urlsafe(34)

    async def serve(reader, writer):
        try:
            request = await reader.readuntil(b"\r\n\r\n")
            seen.append(b"Authorization: Bearer " + secret.encode() in request)
            body = json.dumps({"data": [{"id": "test/model"}]}).encode()
            writer.write(
                b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: application/json\r\n\r\n"
                + body
            )
            await writer.drain()
        finally:
            writer.close()
            with contextlib.suppress(ConnectionError):
                await writer.wait_closed()

    # Override address resolution for this fixture only. Production hostname
    # verification still uses the original URL via SNI, including on failure.
    monkeypatch.setattr(
        net,
        "_validate_and_resolve",
        lambda url, **_: (httpx.URL(url), ipaddress.ip_address("127.0.0.1")),
    )
    async with await asyncio.start_server(serve, "127.0.0.1", 0, ssl=tls) as server:
        port = server.sockets[0].getsockname()[1]
        url = f"https://models.invalid:{port}/v1"
        request = AssistantWrite.model_validate(
            {"config": {"endpoint": url}, "secret": secret}
        )
        client = prepare(None, request)
        monkeypatch.delenv("STREAMARR_ASSISTANT_CA_FILE", raising=False)
        with pytest.raises(AssistantError, match="unavailable"):
            await client.models()
        monkeypatch.setenv("STREAMARR_ASSISTANT_CA_FILE", str(cert))
        assert await client.models() == ["test/model"]
        with pytest.raises(httpx.ConnectError):
            await net.pinned_json("GET", url + "/models")
        with pytest.raises(httpx.ConnectError):
            await net.pinned_json(
                "GET", url.replace("models.", "wrong.") + "/models", ca_file=str(cert)
            )
        monkeypatch.setenv("STREAMARR_ASSISTANT_CA_FILE", str(tmp_path / "missing.crt"))
        with pytest.raises(AssistantError, match="unavailable"):
            await client.models()
        assert seen == [True]
