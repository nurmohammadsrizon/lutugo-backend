import zlib
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.services.storage import FileUploadService, LocalStorage


def test_jpeg_strips_metadata_segments() -> None:
    jpeg = b"\xff\xd8" + b"\xff\xe1\x00\x08Exif\x00\x00" + b"\xff\xda\x00\x02" + b"\x00\xff\xd9"

    normalized = FileUploadService._strip_jpeg_metadata(jpeg)

    assert b"Exif" not in normalized
    assert normalized.startswith(b"\xff\xd8")
    assert normalized.endswith(b"\xff\xd9")


def test_png_strips_exif_and_text_chunks() -> None:
    def chunk(name: bytes, data: bytes) -> bytes:
        checksum = zlib.crc32(name + data) & 0xFFFFFFFF
        return len(data).to_bytes(4, "big") + name + data + checksum.to_bytes(4, "big")

    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", b"\x00" * 13)
        + chunk(b"eXIf", b"private")
        + chunk(b"tEXt", b"author\x00private")
        + chunk(b"IEND", b"")
    )

    normalized = FileUploadService._strip_png_metadata(png)

    assert b"private" not in normalized
    assert normalized.endswith(b"IEND\xaeB`\x82")


def test_upload_rejects_mismatched_magic_bytes() -> None:
    with pytest.raises(HTTPException) as exc_info:
        FileUploadService._validate_and_normalize(b"not an image", is_nid=False)

    assert exc_info.value.status_code == 415


def test_profile_documents_accept_pdf_but_profile_photos_do_not() -> None:
    assert FileUploadService._validate_and_normalize(
        b"%PDF-1.7 profile document", is_nid=False, allow_pdf=True
    ) == ("application/pdf", b"%PDF-1.7 profile document")

    with pytest.raises(HTTPException) as exc_info:
        FileUploadService._validate_and_normalize(b"%PDF-1.7", is_nid=False)

    assert exc_info.value.status_code == 415


@pytest.mark.asyncio
async def test_local_storage_confines_files_to_root(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path / "uploads")
    await storage.save("user-123/document.pdf", b"%PDF-1.7", "application/pdf")

    assert storage.path_for("user-123/document.pdf").read_bytes() == b"%PDF-1.7"
    with pytest.raises(ValueError):
        storage.path_for("../outside.pdf")

    await storage.delete("user-123/document.pdf")
    assert not storage.path_for("user-123/document.pdf").exists()
