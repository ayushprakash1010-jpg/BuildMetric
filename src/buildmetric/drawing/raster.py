"""Scanned image ingestion for assisted raster drawing measurement (M10i).

Raster images (PNG, JPEG, TIFF) are wrapped losslessly into a 1-page PDF via PyMuPDF so the
viewer, scale calibration, crop OCR, drawing edits, and markup PDF work identically across
scanned PDFs and image uploads. Nothing here reads dimensions automatically or produces any
takeoff quantity.
"""

from __future__ import annotations

from pathlib import Path

import pymupdf

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".tif", ".tiff"})
#: The most pixels (width x height, every frame of the file together) an image may have. Checked
#: from the image headers before anything is decoded: a small file can declare a huge image (a
#: decompression bomb), and the page size alone does not show it, since an image declaring a high
#: DPI makes a small page (points = pixels x 72 / DPI).
MAX_RASTER_PIXELS = 80_000_000


class RasterError(ValueError):
    """Raised when an uploaded raster image cannot be validated or wrapped as a PDF."""


def magic_image_format(data: bytes) -> str | None:
    """Identifies PNG, JPEG, or TIFF strictly from file signature bytes."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith((b"II*\x00", b"MM\x00*")):
        return "tiff"
    return None


def is_image(filename: str, data: bytes) -> str | None:
    """Returns canonical image format if ``data`` or ``filename`` looks like PNG/JPEG/TIFF."""
    fmt = magic_image_format(data)
    if fmt is not None:
        return fmt
    ext = Path(filename).suffix.lower()
    if ext == ".png":
        return "png"
    if ext in (".jpg", ".jpeg"):
        return "jpeg"
    if ext in (".tif", ".tiff"):
        return "tiff"
    return None


def image_pixels(src: pymupdf.Document) -> tuple[int, int, int]:
    """(width, height) in pixels of the largest frame of an opened image file, and the pixels of
    all its frames together, read from the image headers: nothing is decoded."""
    largest = (0, 0)
    total = 0
    for page in src:
        infos = page.get_image_info()
        if not infos:
            raise RasterError("an image frame holds no picture")
        for info in infos:
            width, height = int(info["width"]), int(info["height"])
            if width <= 0 or height <= 0:
                raise RasterError("an image frame has no pixels")
            total += width * height
            if width * height > largest[0] * largest[1]:
                largest = (width, height)
    return largest[0], largest[1], total


def image_to_pdf(data: bytes, filename: str = "scan.png") -> tuple[bytes, str]:
    """Validates and wraps PNG/JPEG/TIFF bytes as a single-page PDF.

    Returns ``(pdf_bytes, image_format)``. Closes PyMuPDF handles strictly before returning.
    """
    fmt = magic_image_format(data)
    if fmt is None:
        raise RasterError(
            f"{filename}: unsupported or corrupted image (supported formats: PNG, JPEG, TIFF)"
        )
    try:
        src = pymupdf.open(stream=data, filetype=fmt)
    except Exception as exc:
        raise RasterError(f"could not read image {filename}: {exc}") from exc
    try:
        if src.page_count < 1:
            raise RasterError(f"image {filename} has no frames")
        rect = src[0].rect
        if rect.width <= 0 or rect.height <= 0:
            raise RasterError(f"image {filename} has empty bounds")
        width, height, total = image_pixels(src)
        if total > MAX_RASTER_PIXELS:
            raise RasterError(
                f"image {filename} has {width}x{height} pixels"
                + (f" ({total:,} in all frames)" if total != width * height else "")
                + f"; the largest image accepted has {MAX_RASTER_PIXELS:,} pixels"
            )
        pdf_bytes = src.convert_to_pdf()
    except RasterError:
        raise
    except Exception as exc:
        raise RasterError(f"could not convert image {filename} to PDF: {exc}") from exc
    finally:
        src.close()
    if not pdf_bytes or not pdf_bytes.startswith(b"%PDF"):
        raise RasterError(f"could not wrap image {filename} into a valid PDF")
    return pdf_bytes, fmt
