import asyncio

import pytest
from fastapi import HTTPException

from app.services.storage import ClamAVScanner


async def _start_scanner(response: bytes) -> tuple[asyncio.AbstractServer, ClamAVScanner]:
    async def handle_client(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        assert await reader.readexactly(len(b"zINSTREAM\0")) == b"zINSTREAM\0"
        while True:
            size = int.from_bytes(await reader.readexactly(4), "big")
            if size == 0:
                break
            await reader.readexactly(size)
        writer.write(response)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, ClamAVScanner("127.0.0.1", port, 1)


@pytest.mark.asyncio
async def test_clamav_scanner_streams_file_and_accepts_clean_result() -> None:
    server, scanner = await _start_scanner(b"stream: OK\0")
    try:
        await scanner.scan(b"file-content")
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_clamav_scanner_rejects_malware() -> None:
    server, scanner = await _start_scanner(b"stream: Eicar-Test-Signature FOUND\0")
    try:
        with pytest.raises(HTTPException) as exc_info:
            await scanner.scan(b"malware")
    finally:
        server.close()
        await server.wait_closed()

    assert exc_info.value.status_code == 422
