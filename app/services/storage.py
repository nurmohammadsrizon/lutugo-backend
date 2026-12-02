import asyncio
import struct
import uuid
import zlib
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Literal

import boto3  # type: ignore[import-untyped]
from fastapi import HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.models.file import FileAsset
from app.models.user import User

UploadPurpose = Literal[
    "profile_photo",
    "portfolio",
    "gig_image",
    "job_attachment",
    "message_attachment",
    "nid_document",
    "profile_document",
    "skill_sample",
]

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
MAGIC_TYPES = {
    b"\xff\xd8\xff": "image/jpeg",
    b"\x89PNG\r\n\x1a\n": "image/png",
    b"%PDF-": "application/pdf",
}


class MalwareScanner(ABC):
    @abstractmethod
    async def scan(self, content: bytes) -> None:
        """Raise an exception when a file is unsafe."""


class DevelopmentScanner(MalwareScanner):
    async def scan(self, content: bytes) -> None:
        return None


class ClamAVScanner(MalwareScanner):
    CHUNK_BYTES = 64 * 1024

    def __init__(self, host: str, port: int, timeout_seconds: float) -> None:
        self.host = host
        self.port = port
        self.timeout_seconds = timeout_seconds

    async def scan(self, content: bytes) -> None:
        writer: asyncio.StreamWriter | None = None
        try:
            reader, connection = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port),
                timeout=self.timeout_seconds,
            )
            writer = connection
            connection.write(b"zINSTREAM\0")
            for offset in range(0, len(content), self.CHUNK_BYTES):
                chunk = content[offset : offset + self.CHUNK_BYTES]
                connection.write(struct.pack("!I", len(chunk)) + chunk)
            connection.write(b"\0\0\0\0")
            await asyncio.wait_for(connection.drain(), timeout=self.timeout_seconds)
            response = await asyncio.wait_for(
                reader.readuntil(b"\0"), timeout=self.timeout_seconds
            )
        except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError) as exc:
            raise HTTPException(
                status_code=503, detail="Malware scanning service is unavailable"
            ) from exc
        finally:
            if writer is not None:
                writer.close()
                try:
                    await writer.wait_closed()
                except OSError:
                    pass

        result = response.rstrip(b"\0")
        if result.endswith(b"FOUND"):
            raise HTTPException(status_code=422, detail="Uploaded file was rejected by malware scanning")
        if not result.endswith(b"OK"):
            raise HTTPException(status_code=503, detail="Malware scanner returned an invalid response")


class S3Storage:
    def __init__(self) -> None:
        self.settings = get_settings()
        self._client: Any = None

    def _get_client(self) -> Any:
        if self._client is None:
            self._client = boto3.client(
                "s3",
                endpoint_url=self.settings.s3_endpoint_url,
                region_name=self.settings.s3_region,
                aws_access_key_id=self.settings.s3_access_key,
                aws_secret_access_key=self.settings.s3_secret_key,
            )
        return self._client

    async def save(self, object_key: str, content: bytes, content_type: str) -> None:
        await run_in_threadpool(
            self._get_client().put_object,
            Bucket=self.settings.s3_bucket,
            Key=object_key,
            Body=content,
            ContentType=content_type,
            ServerSideEncryption="AES256",
        )

    async def presigned_get(self, object_key: str, expires_seconds: int = 300) -> str:
        return await run_in_threadpool(
            self._get_client().generate_presigned_url,
            "get_object",
            Params={"Bucket": self.settings.s3_bucket, "Key": object_key},
            ExpiresIn=expires_seconds,
        )

    async def delete(self, object_key: str) -> None:
        await run_in_threadpool(
            self._get_client().delete_object,
            Bucket=self.settings.s3_bucket,
            Key=object_key,
        )


class LocalStorage:
    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or Path(__file__).resolve().parents[2] / "uploads").resolve()

    def path_for(self, object_key: str) -> Path:
        path = (self.root / object_key).resolve()
        if path == self.root or not path.is_relative_to(self.root):
            raise ValueError("Invalid local storage key")
        return path

    async def save(self, object_key: str, content: bytes, content_type: str) -> None:
        await run_in_threadpool(self._save, object_key, content)

    def _save(self, object_key: str, content: bytes) -> None:
        path = self.path_for(object_key)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.root.chmod(0o700)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.parent.chmod(0o700)
        with path.open("xb") as destination:
            destination.write(content)
        path.chmod(0o600)

    async def delete(self, object_key: str) -> None:
        await run_in_threadpool(self.path_for(object_key).unlink, missing_ok=True)


class FileUploadService:
    def __init__(self, storage: LocalStorage, scanner: MalwareScanner) -> None:
        self.storage = storage
        self.scanner = scanner

    async def upload(self, user: User, purpose: UploadPurpose, file: UploadFile) -> FileAsset:
        is_nid = purpose == "nid_document"
        is_document = purpose in {"nid_document", "profile_document", "skill_sample"}
        max_bytes = MAX_DOCUMENT_BYTES if is_document else MAX_IMAGE_BYTES
        content = await file.read(max_bytes + 1)
        if not content:
            raise HTTPException(status_code=400, detail="Empty upload")
        if len(content) > max_bytes:
            raise HTTPException(status_code=413, detail="File is too large")
        content_type, normalized = self._validate_and_normalize(
            content, is_nid, allow_pdf=is_document
        )
        await self.scanner.scan(normalized)
        extensions = {
            "image/jpeg": ".jpg",
            "image/png": ".png",
            "image/webp": ".webp",
            "application/pdf": ".pdf",
        }
        object_key = f"{user.id}/{uuid.uuid4().hex}{extensions[content_type]}"
        await self.storage.save(object_key, normalized, content_type)
        filename = (file.filename or "upload").replace("\\", "/").rsplit("/", 1)[-1]
        filename = "".join(character for character in filename if character.isprintable())[:120]
        asset = FileAsset(
            owner_id=str(user.id),
            object_key=object_key,
            purpose=purpose,
            content_type=content_type,
            filename=filename or "upload",
            private=True,
        )
        await asset.insert()
        return asset

    async def download_url(self, user: User, asset_id: str) -> str:
        from bson import ObjectId

        if not ObjectId.is_valid(asset_id):
            raise HTTPException(status_code=404, detail="File not found")
        asset = await FileAsset.get(ObjectId(asset_id))
        if asset is None or asset.owner_id != str(user.id):
            raise HTTPException(status_code=404, detail="File not found")
        return f"/api/v1/files/{asset_id}/content"

    @staticmethod
    def _validate_and_normalize(
        content: bytes,
        is_nid: bool,
        *,
        allow_pdf: bool = False,
    ) -> tuple[str, bytes]:
        content_type: str | None
        if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
            content_type = "image/webp"
        else:
            content_type = next(
                (mime for signature, mime in MAGIC_TYPES.items() if content.startswith(signature)),
                None,
            )
        if content_type is None or (
            is_nid and content_type not in {"application/pdf", "image/jpeg", "image/png"}
        ):
            raise HTTPException(status_code=415, detail="Unsupported file content")
        if content_type == "application/pdf":
            if allow_pdf:
                return content_type, content
            raise HTTPException(status_code=415, detail="Unsupported file content")

        try:
            if content_type == "image/jpeg":
                normalized = FileUploadService._strip_jpeg_metadata(content)
            elif content_type == "image/png":
                normalized = FileUploadService._strip_png_metadata(content)
            else:
                normalized = FileUploadService._strip_webp_metadata(content)
        except (ValueError, struct.error, zlib.error) as exc:
            raise HTTPException(status_code=415, detail="Invalid image file") from exc
        return content_type, normalized

    @staticmethod
    def _strip_jpeg_metadata(content: bytes) -> bytes:
        if not content.startswith(b"\xff\xd8"):
            raise ValueError("Invalid JPEG header")
        output = bytearray(content[:2])
        offset = 2
        while offset < len(content):
            if content[offset] != 0xFF:
                raise ValueError("Invalid JPEG marker")
            marker_start = offset
            while offset < len(content) and content[offset] == 0xFF:
                offset += 1
            if offset >= len(content):
                raise ValueError("Truncated JPEG marker")
            marker = content[offset]
            offset += 1
            if marker == 0xDA:
                output.extend(content[marker_start:])
                return bytes(output)
            if marker in {0xD9, 0xD8} or 0xD0 <= marker <= 0xD7:
                output.extend(content[marker_start:offset])
                if marker == 0xD9:
                    return bytes(output)
                continue
            if offset + 2 > len(content):
                raise ValueError("Truncated JPEG segment")
            segment_length = int.from_bytes(content[offset : offset + 2], "big")
            segment_end = offset + segment_length
            if segment_length < 2 or segment_end > len(content):
                raise ValueError("Invalid JPEG segment length")
            if marker not in {0xE1, 0xED, 0xFE}:
                output.extend(content[marker_start:segment_end])
            offset = segment_end
        raise ValueError("JPEG has no image data")

    @staticmethod
    def _strip_png_metadata(content: bytes) -> bytes:
        signature = b"\x89PNG\r\n\x1a\n"
        if not content.startswith(signature):
            raise ValueError("Invalid PNG header")
        output = bytearray(signature)
        offset = len(signature)
        saw_header = False
        while offset < len(content):
            if offset + 12 > len(content):
                raise ValueError("Truncated PNG chunk")
            length = int.from_bytes(content[offset : offset + 4], "big")
            chunk_end = offset + 12 + length
            if chunk_end > len(content):
                raise ValueError("Invalid PNG chunk length")
            chunk_type = content[offset + 4 : offset + 8]
            chunk_data = content[offset + 8 : offset + 8 + length]
            expected_crc = int.from_bytes(content[offset + 8 + length : chunk_end], "big")
            if zlib.crc32(chunk_type + chunk_data) & 0xFFFFFFFF != expected_crc:
                raise ValueError("Invalid PNG chunk checksum")
            if not saw_header:
                if chunk_type != b"IHDR" or length != 13:
                    raise ValueError("PNG must start with IHDR")
                saw_header = True
            if chunk_type not in {b"eXIf", b"tEXt", b"zTXt", b"iTXt"}:
                output.extend(content[offset:chunk_end])
            offset = chunk_end
            if chunk_type == b"IEND":
                if length != 0 or offset != len(content):
                    raise ValueError("Invalid PNG trailer")
                return bytes(output)
        raise ValueError("PNG has no end chunk")

    @staticmethod
    def _strip_webp_metadata(content: bytes) -> bytes:
        if len(content) < 12 or content[:4] != b"RIFF" or content[8:12] != b"WEBP":
            raise ValueError("Invalid WebP header")
        declared_size = int.from_bytes(content[4:8], "little")
        if declared_size + 8 != len(content):
            raise ValueError("Invalid WebP size")
        chunks = bytearray()
        offset = 12
        saw_image = False
        while offset < len(content):
            if offset + 8 > len(content):
                raise ValueError("Truncated WebP chunk")
            chunk_type = content[offset : offset + 4]
            length = int.from_bytes(content[offset + 4 : offset + 8], "little")
            end = offset + 8 + length + (length & 1)
            if end > len(content):
                raise ValueError("Invalid WebP chunk length")
            if chunk_type not in {b"EXIF", b"XMP "}:
                chunks.extend(content[offset:end])
            if chunk_type in {b"VP8 ", b"VP8L", b"VP8X"}:
                saw_image = True
            offset = end
        if not chunks or not saw_image:
            raise ValueError("WebP image data is missing")
        return b"RIFF" + struct.pack("<I", len(chunks) + 4) + b"WEBP" + bytes(chunks)
