"""Reading text drawn as lines (SHX fonts) with an OCR engine on this computer.

Strictly local: the crops of the drawing are rendered here and handed to an engine that runs
here (the Tesseract program, if installed). Nothing is sent over a network, and the AI helper is
never used for this. Without an engine the text stays unread, and the reading says so.

What OCR reads is a reading of the drawing, like any other text on it: it becomes text spans
for tags, room labels and the schedule, which a person reviews.
"""

from __future__ import annotations

import csv
import io
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import pymupdf

from buildmetric.drawing.patterns import plain_text
from buildmetric.drawing.pdf import Span, open_page
from buildmetric.drawing.strokes import StrokeText

#: Rendered text height (pixels) aimed at: OCR engines read best at 20-40 pixel letters.
TEXT_PX = 36
#: Words an engine is less sure of than this (0-100) are not used.
MIN_CONFIDENCE = 60.0
#: Space around each crop, as a share of the text height.
PAD_SHARE = 0.3
#: Cap height to font size: what a text span of this height would give as its size.
CAP_TO_SIZE = 0.7
ENV = "BUILDMETRIC_TESSERACT"
_WINDOWS_PATHS = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
)


@dataclass(frozen=True)
class Crop:
    """One row of stroke text, rendered upright as a greyscale PNG."""

    #: Where the row is on the page (points).
    box: tuple[float, float, float, float]
    png: bytes
    #: The row runs up or down the page and was turned to read left to right.
    turned: int = 0


@dataclass(frozen=True)
class Reading:
    text: str
    #: The engine's confidence, 0-100 (the lowest of the words).
    confidence: float


class TextReader(Protocol):
    """An OCR engine that runs on this computer."""

    #: Shown in the finding, e.g. "Tesseract 5.3.0 (local)".
    name: str

    def read(self, crops: list[Crop]) -> list[Reading | None]:
        """One reading per crop (None where nothing was read)."""
        ...


class OcrError(RuntimeError):
    pass


def find_reader() -> TextReader | None:
    """The Tesseract program, if it is installed: the path in BUILDMETRIC_TESSERACT, else
    ``tesseract`` on the PATH, else its usual place on Windows. BUILDMETRIC_TESSERACT=off turns
    OCR off."""
    configured = os.environ.get(ENV, "").strip()
    if configured.lower() in ("off", "none", "0"):
        return None
    candidates = [configured] if configured else []
    candidates += [shutil.which("tesseract") or "", *_WINDOWS_PATHS]
    for exe in candidates:
        if exe and Path(exe).is_file():
            return TesseractReader(exe)
    return None


def read_stroke_text(
    path: str | Path, page_index: int, rows: list[StrokeText], reader: TextReader
) -> tuple[list[Span | None], str]:
    """Renders each row, has the engine read it, and returns one text span per row (None where
    it could not be read) and the engine's name. Raises OcrError if the engine fails."""
    crops, owners = _crops(path, page_index, rows)
    try:
        readings = reader.read(crops)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise OcrError(f"{reader.name} failed: {exc}") from exc
    if len(readings) != len(crops):
        raise OcrError(f"{reader.name} returned {len(readings)} readings for {len(crops)} crops")
    best: dict[int, Reading] = {}
    for owner, reading in zip(owners, readings, strict=True):
        if reading is None or not reading.text.strip():
            continue
        if owner not in best or reading.confidence > best[owner].confidence:
            best[owner] = reading
    spans: list[Span | None] = []
    for i, row in enumerate(rows):
        reading = best.get(i)
        if reading is None or reading.confidence < MIN_CONFIDENCE:
            spans.append(None)
            continue
        spans.append(
            Span(
                text=" ".join(plain_text(reading.text).split()),
                x0=row.x0,
                y0=row.y0,
                x1=row.x1,
                y1=row.y1,
                layer=row.layer,
                size=row.height / CAP_TO_SIZE,
                horizontal=not row.vertical,
            )
        )
    return spans, reader.name


def _crops(
    path: str | Path, page_index: int, rows: list[StrokeText]
) -> tuple[list[Crop], list[int]]:
    """A crop per row; a vertical row twice, turned each way (which way it reads is not known
    from the strokes: the engine's confidence decides)."""
    crops: list[Crop] = []
    owners: list[int] = []
    doc, page = open_page(path, page_index)
    try:
        for i, row in enumerate(rows):
            pad = PAD_SHARE * row.height
            clip = pymupdf.Rect(row.x0 - pad, row.y0 - pad, row.x1 + pad, row.y1 + pad)
            zoom = min(max(TEXT_PX / max(row.height, 0.5), 2.0), 24.0)
            for turn in (90, -90) if row.vertical else (0,):
                matrix = pymupdf.Matrix(zoom, zoom).prerotate(turn)
                pix = page.get_pixmap(
                    matrix=matrix, clip=clip, colorspace=pymupdf.csGRAY, alpha=False
                )
                crops.append(Crop(box=row.bbox, png=pix.tobytes("png"), turned=turn))
                owners.append(i)
    finally:
        doc.close()
    return crops, owners


# -- Tesseract ------------------------------------------------------------------------------------

#: Crops per image handed to Tesseract (one program run per image).
STRIP_CROPS = 120
#: Blank space between crops in a strip (pixels).
STRIP_GAP = 40


class TesseractReader:
    """The Tesseract OCR program, run here as a subprocess. Crops are stacked into strips, one
    crop per text line, so a sheet with hundreds of strings needs only a few runs."""

    def __init__(self, exe: str, *, timeout: float = 120.0) -> None:
        self.exe = exe
        self.timeout = timeout
        self._name: str | None = None

    @property
    def name(self) -> str:
        if self._name is None:
            self._name = f"Tesseract {_version(self.exe)} (local)"
        return self._name

    def read(self, crops: list[Crop]) -> list[Reading | None]:
        readings: list[Reading | None] = []
        for start in range(0, len(crops), STRIP_CROPS):
            batch = crops[start : start + STRIP_CROPS]
            png, slots = strip(batch)
            readings += parse_tsv(self._run(png), slots)
        return readings

    def _run(self, png: bytes) -> str:
        done = subprocess.run(
            [self.exe, "stdin", "stdout", "--psm", "4", "--dpi", "300", "-l", "eng", "tsv"],
            input=png,
            capture_output=True,
            timeout=self.timeout,
            check=False,
        )
        if done.returncode != 0:
            message = done.stderr.decode("utf-8", "replace").strip().splitlines()
            raise OcrError(message[-1] if message else f"exit code {done.returncode}")
        return done.stdout.decode("utf-8", "replace")


def strip(crops: list[Crop]) -> tuple[bytes, list[tuple[int, int]]]:
    """The crops stacked top to bottom on white, left-aligned, as one greyscale PNG, and the
    pixel rows (top, bottom) each crop occupies."""
    images = [pymupdf.Pixmap(crop.png) for crop in crops]
    images = [im if im.n == 1 else pymupdf.Pixmap(pymupdf.csGRAY, im) for im in images]
    width = max(im.width for im in images) + 2 * STRIP_GAP
    height = sum(im.height for im in images) + STRIP_GAP * (len(images) + 1)
    sheet = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, width, height), False)
    sheet.clear_with(255)
    slots: list[tuple[int, int]] = []
    y = STRIP_GAP
    for im in images:
        im.set_origin(STRIP_GAP, y)
        sheet.copy(im, im.irect)
        slots.append((y, y + im.height))
        y += im.height + STRIP_GAP
    return sheet.tobytes("png"), slots


def parse_tsv(tsv: str, slots: list[tuple[int, int]]) -> list[Reading | None]:
    """Tesseract's TSV output: words (level 5) with their boxes and confidences, given to the
    crop whose rows hold the word's middle, in reading order."""
    words: list[list[tuple[int, int, str, float]]] = [[] for _ in slots]
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row.get("level") != "5" or not (row.get("text") or "").strip():
            continue
        try:
            top, height = int(row["top"]), int(row["height"])
            left, conf = int(row["left"]), float(row["conf"])
        except (KeyError, TypeError, ValueError):
            continue
        middle = top + height / 2
        for i, (y0, y1) in enumerate(slots):
            if y0 - STRIP_GAP / 2 <= middle < y1 + STRIP_GAP / 2:
                words[i].append((top, left, row["text"].strip(), conf))
                break
    out: list[Reading | None] = []
    for found in words:
        if not found:
            out.append(None)
            continue
        found.sort(key=lambda w: (w[0] // 10, w[1]))
        out.append(Reading(" ".join(w[2] for w in found), min(w[3] for w in found)))
    return out


def _version(exe: str) -> str:
    try:
        done = subprocess.run([exe, "--version"], capture_output=True, timeout=20, check=False)
    except (OSError, subprocess.SubprocessError):
        return "(version unknown)"
    text = (done.stdout or done.stderr).decode("utf-8", "replace").split()
    return text[1] if len(text) > 1 else "(version unknown)"
