from typing import Any

from fastapi import HTTPException, status
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response


class BodyLimitMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app: Any,
        limit_bytes: int,
        upload_limit_bytes: int = 11_000_000,
    ) -> None:
        super().__init__(app)
        self.limit_bytes = limit_bytes
        self.upload_limit_bytes = upload_limit_bytes

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        content_length = request.headers.get("content-length")
        limit = (
            self.upload_limit_bytes
            if request.method == "POST" and request.url.path == "/api/v1/files"
            else self.limit_bytes
        )
        if content_length and int(content_length) > limit:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="Request body exceeds the allowed size",
            )
        return await call_next(request)
