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
from typing import Any, Literal, Protocol

import pymupdf
from pydantic import BaseModel, Field

from buildmetric.drawing.labels import find_room_labels
from buildmetric.drawing.models import Box
from buildmetric.drawing.patterns import (
    SIZE_RE,
    kind_for_tag,
    parse_size,
    plain_text,
    written_tag,
)
from buildmetric.drawing.pdf import Span, open_page
from buildmetric.drawing.schedule import find_schedules, height_first
from buildmetric.drawing.strokes import StrokeText

#: Lines below this confidence (0-100) are flagged low-confidence for human verification.
MIN_CROP_CONFIDENCE = 80.0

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

    def _run(self, png: bytes, *, psm: int = 4) -> str:
        done = subprocess.run(
            [self.exe, "stdin", "stdout", "--psm", str(psm), "--dpi", "300", "-l", "eng", "tsv"],
            input=png,
            capture_output=True,
            timeout=self.timeout,
            check=False,
        )
        if done.returncode != 0:
            message = done.stderr.decode("utf-8", "replace").strip().splitlines()
            raise OcrError(message[-1] if message else f"exit code {done.returncode}")
        return done.stdout.decode("utf-8", "replace")

    def read_region(
        self, png: bytes, *, psm: int = 6
    ) -> list[tuple[tuple[int, int, int, int], str, float]]:
        """Reads a free-form crop PNG and returns (pixel_bbox, line_text, min_confidence)."""
        return parse_tsv_lines(self._run(png, psm=psm))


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


def parse_tsv_lines(tsv: str) -> list[tuple[tuple[int, int, int, int], str, float]]:
    """Groups Tesseract TSV words into reading-order lines with pixel bbox and min confidence."""
    groups: dict[tuple[Any, ...], list[tuple[int, int, int, int, str, float]]] = {}
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row.get("level") != "5":
            continue
        text = (row.get("text") or "").strip()
        if not text:
            continue
        try:
            left = int(row["left"])
            top = int(row["top"])
            width = int(row["width"])
            height = int(row["height"])
            conf = float(row["conf"])
        except (KeyError, TypeError, ValueError):
            continue
        key: tuple[Any, ...]
        if all(row.get(k) not in (None, "") for k in ("block_num", "par_num", "line_num")):
            key = (row["block_num"], row["par_num"], row["line_num"])
        else:
            key = ("row", top // 16)
        groups.setdefault(key, []).append((left, top, left + width, top + height, text, conf))

    lines: list[tuple[tuple[int, int, int, int], str, float]] = []
    for words in groups.values():
        words.sort(key=lambda w: w[0])
        bbox = (
            min(w[0] for w in words),
            min(w[1] for w in words),
            max(w[2] for w in words),
            max(w[3] for w in words),
        )
        conf = min(w[5] for w in words)
        lines.append((bbox, " ".join(w[4] for w in words), conf))
    lines.sort(key=lambda item: (item[0][1], item[0][0]))
    return lines


class CropOcrLine(BaseModel):
    text: str
    bbox: Box
    confidence: float
    low_confidence: bool = False


class CropOcrResult(BaseModel):
    """On-demand local crop OCR result: strictly unconfirmed proposals for human review."""

    engine: str
    box: Box
    mode: Literal["text", "room", "schedule"] = "text"
    lines: list[CropOcrLine] = Field(default_factory=list)
    raw_text: str = ""
    min_confidence: float | None = None
    mean_confidence: float | None = None
    low_confidence: bool = False
    proposals: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


def _crop_schedule_fallback(spans: list[Span]) -> tuple[list[dict[str, Any]], str | None]:
    """Tag + size rows of a cropped table whose heading was not read, and a warning when the crop
    does not say which number of a size is the width."""
    order = height_first(s.text for s in spans)
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for span in spans:
        tokens = span.text.split()
        tag = next((found for tok in tokens if (found := written_tag(tok))), None)
        size = parse_size(span.text)
        if size is None:
            matched = SIZE_RE.search(span.text)
            if matched:
                size = parse_size(matched.group(0))
        if tag and size and tag not in seen:
            seen.add(tag)
            kind = kind_for_tag(tag)
            width, height = (size[1], size[0]) if order else size
            rows.append(
                {
                    "tag": tag,
                    "kind": kind.value if kind else None,
                    "width_mm": width,
                    "height_mm": height,
                    "bbox": span.bbox,
                }
            )
    if not rows or order is not None:
        return rows, None
    return rows, (
        "The crop does not say which number of a size is the width (no W X H or H X W heading "
        "was read): the first is shown as the width. Crop the table with its headings, or check "
        "each size."
    )


def read_crop(
    path: str | Path,
    page_index: int,
    box: Box,
    reader: TextReader | None = None,
    *,
    mode: Literal["text", "room", "schedule"] = "text",
    psm: int = 6,
) -> CropOcrResult:
    """Renders a page region locally at ~300 DPI equivalent and extracts text proposals only."""
    active = reader if reader is not None else find_reader()
    if active is None:
        raise OcrError(
            "no local Tesseract OCR program is installed on this computer "
            f"(set {ENV} to its path; nothing is sent online)"
        )
    doc, page = open_page(path, page_index)
    try:
        x0, x1 = sorted((float(box[0]), float(box[2])))
        y0, y1 = sorted((float(box[1]), float(box[3])))
        clip = pymupdf.Rect(x0, y0, x1, y1) & page.rect
        if clip.is_empty or clip.width < 4.0 or clip.height < 4.0:
            raise ValueError("OCR crop box must be at least 4 x 4 page points inside the page")
        clamped: Box = (
            round(float(clip.x0), 2),
            round(float(clip.y0), 2),
            round(float(clip.x1), 2),
            round(float(clip.y1), 2),
        )
        zoom = min(
            4.2,
            max(2.0, 900.0 / max(clip.height, 20.0)),
            2400.0 / max(clip.width, clip.height, 1.0),
        )
        pix = page.get_pixmap(
            matrix=pymupdf.Matrix(zoom, zoom), clip=clip, colorspace=pymupdf.csGRAY, alpha=False
        )
        png = pix.tobytes("png")
    finally:
        doc.close()

    try:
        if hasattr(active, "read_region"):
            raw_lines = active.read_region(png, psm=psm)
        else:
            readings = active.read([Crop(box=clamped, png=png)])
            raw_lines = []
            for reading in readings:
                if reading is not None and reading.text.strip():
                    raw_lines.append(
                        ((0, 0, pix.width, pix.height), reading.text.strip(), reading.confidence)
                    )
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise OcrError(f"{active.name} failed on crop: {exc}") from exc

    lines: list[CropOcrLine] = []
    spans: list[Span] = []
    for (px0, py0, px1, py1), raw_text, conf in raw_lines:
        clean = plain_text(raw_text)
        if not clean:
            continue
        pbox: Box = (
            round(clip.x0 + px0 / zoom, 2),
            round(clip.y0 + py0 / zoom, 2),
            round(clip.x0 + px1 / zoom, 2),
            round(clip.y0 + py1 / zoom, 2),
        )
        height = max(1.0, pbox[3] - pbox[1])
        lines.append(
            CropOcrLine(
                text=clean,
                bbox=pbox,
                confidence=round(float(conf), 1),
                low_confidence=float(conf) < MIN_CROP_CONFIDENCE,
            )
        )
        spans.append(
            Span(
                text=clean,
                x0=pbox[0],
                y0=pbox[1],
                x1=pbox[2],
                y1=pbox[3],
                layer="(ocr crop)",
                size=height,
                horizontal=True,
            )
        )

    proposals: dict[str, Any] = {}
    size_warning: str | None = None
    if mode in ("text", "room"):
        found_rooms = [r.model_dump() for r in find_room_labels(spans, [])]
        proposals["rooms"] = found_rooms
    if mode in ("text", "schedule"):
        found_scheds = find_schedules(spans)
        sched_rows = [row.model_dump(mode="json") for sch in found_scheds for row in sch.rows]
        if not sched_rows:
            sched_rows, size_warning = _crop_schedule_fallback(spans)
        proposals["schedule_rows"] = sched_rows

    confs = [ln.confidence for ln in lines]
    low = (not lines) or any(ln.low_confidence for ln in lines)
    warnings = [
        "Crop OCR results are unconfirmed proposals: verify text and numbers against the scan."
    ]
    if not lines:
        warnings.append("No text was recognized inside this crop box.")
    elif any(ln.low_confidence for ln in lines):
        warnings.append(
            f"Some words have confidence below {MIN_CROP_CONFIDENCE:.0f}% — check carefully."
        )
    if size_warning:
        warnings.append(size_warning)

    return CropOcrResult(
        engine=active.name,
        box=clamped,
        mode=mode,
        lines=lines,
        raw_text="\n".join(ln.text for ln in lines),
        min_confidence=min(confs) if confs else None,
        mean_confidence=round(sum(confs) / len(confs), 1) if confs else None,
        low_confidence=low,
        proposals=proposals,
        warnings=warnings,
    )
