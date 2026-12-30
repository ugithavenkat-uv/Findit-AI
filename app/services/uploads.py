"""Validated local image/proof upload handling (FR-13, FR-14, NFR-16, NFR-12)."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from flask import current_app
from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.datastructures import FileStorage

MAX_IMAGE_DIMENSION = 1600


class UploadValidationError(ValueError):
    """Raised when an uploaded file fails type, size or content validation."""


@dataclass(frozen=True)
class StoredFile:
    relative_path: str  # 'public/<name>' or 'private/<name>'
    original_name: str
    mime_type: str
    is_public: bool


def _extension_of(filename: str) -> str:
    return Path(filename or "").suffix.lower()


def _clean_image_bytes(data: bytes) -> tuple[bytes, str, str]:
    """Verify real image content, correct EXIF orientation, strip all metadata."""
    try:
        with Image.open(BytesIO(data)) as probe:
            probe.verify()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise UploadValidationError("The file is not a valid image.") from exc

    with Image.open(BytesIO(data)) as raw:
        fmt = (raw.format or "").upper()
        if fmt not in {"JPEG", "PNG", "WEBP"}:
            raise UploadValidationError("Only JPEG, PNG and WebP images are accepted.")
        img = ImageOps.exif_transpose(raw)  # also drops the EXIF metadata block
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA") if fmt in {"PNG", "WEBP"} else img.convert("RGB")
        elif img.mode != "RGB":
            img = img.convert("RGB")
        if max(img.size) > MAX_IMAGE_DIMENSION:
            img.thumbnail((MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION), Image.Resampling.LANCZOS)

        # Re-encoding into a fresh buffer guarantees no EXIF/GPS/device metadata remains.
        out = BytesIO()
        if fmt == "JPEG":
            img.convert("RGB").save(out, format="JPEG", quality=88, optimize=True)
            return out.getvalue(), "image/jpeg", ".jpg"
        if fmt == "PNG":
            img.save(out, format="PNG", optimize=True)
            return out.getvalue(), "image/png", ".png"
        img.save(out, format="WEBP", quality=88, method=4)
        return out.getvalue(), "image/webp", ".webp"


def save_item_image(file_storage: FileStorage, *, is_public: bool = True) -> StoredFile:
    """Validate and store a report photo under a generated, unguessable filename."""
    if not file_storage or not file_storage.filename:
        raise UploadValidationError("Please choose an image to upload.")
    ext = _extension_of(file_storage.filename)
    if ext not in current_app.config["ALLOWED_IMAGE_EXTENSIONS"]:
        raise UploadValidationError("Only JPEG, PNG and WebP images are accepted.")
    data = file_storage.read(current_app.config["MAX_IMAGE_BYTES"] + 1)
    if not data:
        raise UploadValidationError("The selected file is empty.")
    if len(data) > current_app.config["MAX_IMAGE_BYTES"]:
        raise UploadValidationError("The image must be 5 MB or smaller.")
    clean_data, mime, clean_ext = _clean_image_bytes(data)

    subdir = "public" if is_public else "private"
    filename = f"{secrets.token_hex(16)}{clean_ext}"
    target = Path(current_app.config["UPLOAD_ROOT"]) / subdir / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(clean_data)
    return StoredFile(
        relative_path=f"{subdir}/{filename}",
        original_name=Path(file_storage.filename).name[:255],
        mime_type=mime,
        is_public=is_public,
    )


def save_claim_proof(file_storage: FileStorage) -> StoredFile:
    """Store ownership proof (image or PDF) in the private upload directory."""
    if not file_storage or not file_storage.filename:
        raise UploadValidationError("Please choose a proof file to upload.")
    ext = _extension_of(file_storage.filename)
    data = file_storage.read(current_app.config["MAX_IMAGE_BYTES"] + 1)
    if not data:
        raise UploadValidationError("The selected file is empty.")
    if len(data) > current_app.config["MAX_IMAGE_BYTES"]:
        raise UploadValidationError("Proof files must be 5 MB or smaller.")

    if ext in current_app.config["ALLOWED_IMAGE_EXTENSIONS"]:
        clean_data, mime, clean_ext = _clean_image_bytes(data)
    elif ext == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise UploadValidationError("The PDF file is not valid.")
        clean_data, mime, clean_ext = data, "application/pdf", ".pdf"
    else:
        raise UploadValidationError("Proof must be a JPEG, PNG, WebP image or a PDF.")

    filename = f"{secrets.token_hex(16)}{clean_ext}"
    target = Path(current_app.config["PRIVATE_UPLOAD_DIR"]) / filename
    target.mkdir(parents=True, exist_ok=True)
    target.write_bytes(clean_data)
    return StoredFile(
        relative_path=f"private/{filename}",
        original_name=Path(file_storage.filename).name[:255],
        mime_type=mime,
        is_public=False,
    )


def resolve_stored_file(relative_path: str, *, public_only: bool = False) -> Path | None:
    """Resolve a stored path safely, blocking directory traversal and private leaks."""
    root = Path(current_app.config["UPLOAD_ROOT"]).resolve()
    target = (root / relative_path).resolve()
    if not target.is_relative_to(root):
        return None
    if public_only and not target.is_relative_to((root / "public").resolve()):
        return None
    if not target.is_file():
        return None
    return target
