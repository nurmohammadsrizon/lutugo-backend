import pytest
from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import Response

from app.middleware.body_limit import BodyLimitMiddleware


def make_request(path: str, content_length: int) -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": path,
        "headers": [(b"content-length", str(content_length).encode())],
        "query_string": b"",
        "server": ("testserver", 80),
        "client": ("testclient", 1234),
        "scheme": "http",
        "http_version": "1.1",
    }
    return Request(scope)


@pytest.mark.asyncio
async def test_file_upload_limit_does_not_raise_general_request_limit() -> None:
    middleware = BodyLimitMiddleware(lambda _scope, _receive, _send: None, limit_bytes=1024)

    async def call_next(_request: Request) -> Response:
        return Response(status_code=204)

    response = await middleware.dispatch(make_request("/api/v1/files", 2048), call_next)
    assert response.status_code == 204

    with pytest.raises(HTTPException) as exc_info:
        await middleware.dispatch(make_request("/api/v1/profile", 2048), call_next)
    assert exc_info.value.status_code == 413


@pytest.mark.asyncio
async def test_file_upload_limit_rejects_bodies_above_configured_cap() -> None:
    middleware = BodyLimitMiddleware(
        lambda _scope, _receive, _send: None,
        limit_bytes=1024,
        upload_limit_bytes=2048,
    )

    async def call_next(_request: Request) -> Response:
        return Response(status_code=204)

    with pytest.raises(HTTPException) as exc_info:
        await middleware.dispatch(make_request("/api/v1/files", 2049), call_next)
    assert exc_info.value.status_code == 413
