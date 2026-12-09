"""Optional external DWG -> DXF -> layered PDF conversion (M10h).

BuildMetric includes no DWG reader or converter binary. When an operator has installed
**ODA File Converter** or **GNU LibreDWG** (``dwg2dxf``) on the same computer, this module
invokes it as a short-lived local subprocess inside an isolated temporary directory and feeds the
resulting DXF through ``drawing/dxf.py``. Zero network imports or remote calls.

Never bundle either third-party binary with BuildMetric (see ``LICENSING.md``).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Protocol

from buildmetric.drawing.dxf import DxfConversion, convert_dxf

ENV = "BUILDMETRIC_DWG_CONVERTER"
_DWG_MAGIC_RE = re.compile(rb"^AC10\d{2}")
_TIMEOUT_S = 120.0

_ODA_NAMES = ("ODAFileConverter", "ODAFileConverter.exe")
_LIBREDWG_NAMES = ("dwg2dxf", "dwg2dxf.exe")


class DwgError(ValueError):
    """Raised when a DWG cannot be validated, converted, or no external converter is installed."""


class DwgConverter(Protocol):
    """A DWG -> DXF converter program installed locally on this computer."""

    name: str

    def convert(self, data: bytes, filename: str = "drawing.dwg") -> bytes:
        """Converts validated DWG bytes into DXF bytes."""
        ...


def is_dwg(filename: str, data: bytes) -> bool:
    """Whether ``filename`` or leading magic bytes identify an AutoCAD binary DWG."""
    if filename.lower().endswith(".dwg"):
        return True
    return bool(_DWG_MAGIC_RE.match(data[:12]))


def validate_dwg_bytes(data: bytes) -> str:
    """Checks the AutoCAD binary DWG version header (``AC10xx``) before invoking any binary."""
    if len(data) < 6 or not _DWG_MAGIC_RE.match(data[:6]):
        raise DwgError("not a valid AutoCAD binary DWG file (missing AC10xx header)")
    return data[:6].decode("ascii")


def _sub_env(headless_qt: bool = False) -> dict[str, str]:
    env = dict(os.environ)
    if headless_qt and "QT_QPA_PLATFORM" not in env:
        env["QT_QPA_PLATFORM"] = "offscreen"
    return env


class OdaConverter:
    """Invokes ODA File Converter (``ODAFileConverter in_dir out_dir ACAD2018 DXF 0 1``)."""

    def __init__(self, exe: str, *, version: str = "ACAD2018", timeout: float = _TIMEOUT_S) -> None:
        self.exe = exe
        self.version = version
        self.timeout = timeout

    @property
    def name(self) -> str:
        return f"ODA File Converter ({Path(self.exe).name})"

    def convert(self, data: bytes, filename: str = "drawing.dwg") -> bytes:
        validate_dwg_bytes(data)
        with tempfile.TemporaryDirectory(prefix="bm_oda_") as tmp:
            root = Path(tmp)
            in_dir = root / "in"
            out_dir = root / "out"
            in_dir.mkdir()
            out_dir.mkdir()
            # Fixed safe filename inside isolated dir (never untrusted upload names).
            (in_dir / "drawing.dwg").write_bytes(data)
            try:
                done = subprocess.run(
                    [
                        self.exe,
                        str(in_dir),
                        str(out_dir),
                        self.version,
                        "DXF",
                        "0",
                        "1",
                        "drawing.dwg",
                    ],
                    capture_output=True,
                    env=_sub_env(headless_qt=True),
                    timeout=self.timeout,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise DwgError(f"{self.name} failed to convert {filename}: {exc}") from exc
            out_dxf = out_dir / "drawing.dxf"
            if not out_dxf.is_file():
                dxf_files = sorted(out_dir.glob("*.dxf"))
                out_dxf = dxf_files[0] if dxf_files else out_dxf
            if done.returncode != 0 or not out_dxf.is_file() or out_dxf.stat().st_size == 0:
                stderr = done.stderr.decode("utf-8", "replace").strip().splitlines()
                msg = stderr[-1] if stderr else f"exit code {done.returncode}"
                raise DwgError(f"{self.name} could not convert {filename}: {msg}")
            return out_dxf.read_bytes()


class LibreDwgConverter:
    """Invokes GNU LibreDWG ``dwg2dxf`` (``dwg2dxf -y -o out.dxf in.dwg``)."""

    def __init__(self, exe: str, *, timeout: float = _TIMEOUT_S) -> None:
        self.exe = exe
        self.timeout = timeout

    @property
    def name(self) -> str:
        return f"GNU LibreDWG ({Path(self.exe).name})"

    def convert(self, data: bytes, filename: str = "drawing.dwg") -> bytes:
        validate_dwg_bytes(data)
        with tempfile.TemporaryDirectory(prefix="bm_ldwg_") as tmp:
            root = Path(tmp)
            in_file = root / "drawing.dwg"
            out_file = root / "drawing.dxf"
            in_file.write_bytes(data)
            try:
                done = subprocess.run(
                    [self.exe, "-y", "-o", str(out_file), str(in_file)],
                    capture_output=True,
                    timeout=self.timeout,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise DwgError(f"{self.name} failed to convert {filename}: {exc}") from exc
            if not out_file.is_file() or out_file.stat().st_size == 0:
                stderr = done.stderr.decode("utf-8", "replace").strip().splitlines()
                msg = stderr[-1] if stderr else f"exit code {done.returncode}"
                raise DwgError(f"{self.name} could not convert {filename}: {msg}")
            return out_file.read_bytes()


def _find_oda_exe() -> str | None:
    for candidate in _ODA_NAMES:
        found = shutil.which(candidate)
        if found:
            return found
    for root in (Path(r"C:\Program Files\ODA"), Path(r"C:\Program Files (x86)\ODA")):
        if root.is_dir():
            for match in sorted(root.glob("ODAFileConverter*/ODAFileConverter.exe"), reverse=True):
                if match.is_file():
                    return str(match)
    return None


def _find_libredwg_exe() -> str | None:
    for candidate in _LIBREDWG_NAMES:
        found = shutil.which(candidate)
        if found:
            return found
    for root in (Path(r"C:\Program Files\LibreDWG"), Path(r"C:\Program Files (x86)\LibreDWG")):
        exe = root / "dwg2dxf.exe"
        if exe.is_file():
            return str(exe)
    return None


def find_converter(
    preferred: str | None = None, env: Mapping[str, str] = os.environ
) -> DwgConverter | None:
    """Returns an installed external DWG -> DXF converter, or None if unavailable.

    Checks ``BUILDMETRIC_DWG_CONVERTER`` (``off`` disables, ``oda`` / ``libredwg`` selects kind,
    or a full executable path), then ``ODAFileConverter`` on PATH/Windows install folders, then
    GNU LibreDWG ``dwg2dxf``.
    """
    choice = (preferred if preferred is not None else env.get(ENV, "")).strip()
    low = choice.lower()
    if low in ("off", "none", "0"):
        return None
    if low == "oda":
        exe = _find_oda_exe()
        return OdaConverter(exe) if exe else None
    if low in ("libredwg", "dwg2dxf"):
        exe = _find_libredwg_exe()
        return LibreDwgConverter(exe) if exe else None
    if choice:
        resolved = shutil.which(choice) or (choice if Path(choice).is_file() else None)
        if resolved is None:
            return None
        stem = Path(resolved).stem.lower()
        return OdaConverter(resolved) if "oda" in stem else LibreDwgConverter(resolved)
    oda = _find_oda_exe()
    if oda:
        return OdaConverter(oda)
    ldwg = _find_libredwg_exe()
    if ldwg:
        return LibreDwgConverter(ldwg)
    return None


def dwg_to_pdf(
    data: bytes,
    filename: str = "drawing.dwg",
    *,
    converter: DwgConverter | None = None,
    env: Mapping[str, str] = os.environ,
) -> tuple[bytes, bytes, DxfConversion, str]:
    """Converts validated DWG bytes -> DXF -> layered PDF at exact scale where units are given.

    Returns ``(pdf_bytes, dxf_bytes, dxf_conversion_info, converter_name)``.
    """
    validate_dwg_bytes(data)
    active = converter if converter is not None else find_converter(env=env)
    if active is None:
        raw_cfg = env.get(ENV, "").strip()
        if raw_cfg.lower() in ("off", "none", "0"):
            raise DwgError(
                f"DWG conversion is disabled ({ENV}={raw_cfg!r}); "
                "export to DXF or vector PDF in CAD"
            )
        if raw_cfg:
            raise DwgError(
                f"{ENV}={raw_cfg!r} was not found as an executable; install ODA File Converter or "
                "GNU LibreDWG (dwg2dxf), or export to DXF/PDF in CAD (see LICENSING.md)"
            )
        raise DwgError(
            "cannot read .dwg without an external converter installed on this computer: install "
            "ODA File Converter or GNU LibreDWG (dwg2dxf) and retry, or export to DXF/vector PDF "
            "in CAD (see LICENSING.md)"
        )
    dxf_bytes = active.convert(data, filename)
    pdf_bytes, info = convert_dxf(dxf_bytes)
    return pdf_bytes, dxf_bytes, info, active.name
