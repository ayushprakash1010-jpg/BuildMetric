"""Third-party licences: what every package BuildMetric runs on is licensed under, with its texts.

Each package's licence is written out here after a person read it, not taken from package
metadata: metadata is inconsistent (PyMuPDF declares "Dual Licensed - GNU AFFERO GPL 3.0 or
Artifex Commercial License"), and a licence is never guessed. ``tests/test_licences.py`` fails
when ``uv.lock`` names a package this table lacks, when an installed package declares something
other than what was reviewed (an upgrade that changed its licence), and when a licence outside
``PERMISSIVE`` appears without a reason recorded here.

    uv sync --extra hosted                          # --write needs the hosted extra's texts
    uv run python -m buildmetric.licences --write   # regenerate THIRD_PARTY_LICENSES.md
    uv run python -m buildmetric.licences --check   # exit 1 when it is out of date

What the licences mean for running BuildMetric locally or for others: ``LICENSING.md``.
"""

from __future__ import annotations

import hashlib
import importlib.metadata as md
import re
import sysconfig
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: BuildMetric's own notice. The holder is the author's GitHub user name for now: when a full
#: legal name is chosen, change it here and in LICENSE (a test keeps the two the same).
OWN_NOTICE = "Copyright (c) 2026 ayushprakash1010-jpg. All rights reserved."

#: Licences that ask only for their notice to go with a copy given to someone.
PERMISSIVE = frozenset(
    {
        "0BSD",
        "Apache-2.0",
        "BSD-2-Clause",
        "BSD-3-Clause",
        "BSD-3-Clause-Open-MPI",
        "CC0-1.0",
        "ISC",
        "MIT",
        "MIT-0",
        "PSF-2.0",
        "Zlib",
    }
)

REPO_ROOT = Path(__file__).resolve().parents[3]
LOCK_FILE = REPO_ROOT / "uv.lock"
NOTICE_FILE = REPO_ROOT / "THIRD_PARTY_LICENSES.md"
#: The GNU AGPL v3 as published at https://www.gnu.org/licenses/agpl-3.0.txt. PyMuPDF's wheel
#: carries a one-line COPYING only, so the full text is kept here.
AGPL_FILE = Path(__file__).with_name("AGPL-3.0.txt")
AGPL_SHA256 = "0d96a4ff68ad6d4b6f1f30f713b18d5184912ba8dd389f86aa7710db079abcb0"

TEXTS_HEADING = "## Licence texts"


@dataclass(frozen=True)
class Part:
    """A library built into a package's files under a licence of its own."""

    what: str
    licence: str  # SPDX expression
    reason: str | None = None  # why a licence outside PERMISSIVE is acceptable


@dataclass(frozen=True)
class Package:
    licence: str  # SPDX expression, as reviewed
    declared: str  # what its metadata says: License-Expression, else License, else classifiers
    parts: tuple[Part, ...] = ()
    reason: str | None = None  # why a licence outside PERMISSIVE is acceptable


_MIT_CLASSIFIER = "License :: OSI Approved :: MIT License"

#: Every package the app runs on (the runtime closure of ``buildmetric`` in uv.lock).
RUNTIME: dict[str, Package] = {
    "annotated-doc": Package("MIT", "MIT"),
    "annotated-types": Package("MIT", "MIT"),
    "anyio": Package("MIT", "MIT"),
    "click": Package("BSD-3-Clause", "BSD-3-Clause"),
    "et-xmlfile": Package(
        "MIT",
        "MIT",
        parts=(Part("code from the Python standard library", "PSF-2.0"),),
    ),
    "ezdxf": Package("MIT", _MIT_CLASSIFIER),
    "fastapi": Package("MIT", "MIT"),
    "fonttools": Package(
        "MIT",
        "MIT",
        parts=(
            Part(
                "fonts used by its own tests (Lobster, Noto, XITS, Iosevka)",
                "OFL-1.1",
                reason="fonts only, never used by BuildMetric; the SIL Open Font License "
                "lets them be shipped with any software",
            ),
            Part(
                "Adobe AGL and AGLFN, and code from other projects",
                "BSD-3-Clause AND Apache-2.0 AND MIT",
            ),
        ),
    ),
    "h11": Package("MIT", "MIT"),
    "idna": Package("BSD-3-Clause", "BSD-3-Clause"),
    "numpy": Package(
        "BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0",
        "BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0",
        parts=(
            Part("OpenBLAS (a separate library file)", "BSD-3-Clause"),
            Part("LAPACK (inside OpenBLAS)", "BSD-3-Clause-Open-MPI"),
            Part(
                "GCC runtime library (inside OpenBLAS)",
                "GPL-3.0-or-later WITH GCC-exception-3.1",
                reason="the GCC Runtime Library Exception lets the runtime be shipped inside "
                "programs under any licence",
            ),
        ),
    ),
    "openpyxl": Package("MIT", "MIT"),
    "opentelemetry-api": Package("Apache-2.0", "Apache-2.0"),
    "pydantic": Package("MIT", "MIT"),
    "pydantic-core": Package("MIT", "MIT"),
    "pymupdf": Package(
        "AGPL-3.0-only OR LicenseRef-Artifex-Commercial",
        "Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License",
        parts=(
            Part(
                "MuPDF and the libraries MuPDF builds in (listed in MuPDF's source, thirdparty/)",
                "AGPL-3.0-only OR LicenseRef-Artifex-Commercial",
                reason="part of PyMuPDF, under the same terms",
            ),
        ),
        reason="used under the GNU AGPL v3: nothing to do while BuildMetric runs on your own "
        "computer; before anyone else uses it over a network, or is given a copy, read "
        "LICENSING.md",
    ),
    "pyparsing": Package("MIT", "MIT"),
    "python-multipart": Package("Apache-2.0", "Apache-2.0"),
    "pyyaml": Package("MIT", "MIT", parts=(Part("LibYAML (built into its wheels)", "MIT"),)),
    "shapely": Package(
        "BSD-3-Clause",
        "BSD-3-Clause",
        parts=(
            Part(
                "GEOS (a separate library file)",
                "LGPL-2.1-only",
                reason="used unchanged as the separate library file Shapely ships, which a "
                "user can replace",
            ),
            Part(
                "Microsoft Visual C++ runtime (Windows wheels only)",
                "LicenseRef-MSVC-Redistributable",
                reason="Microsoft's distributable-code terms let the runtime be shipped with "
                "a program",
            ),
        ),
    ),
    "starlette": Package("BSD-3-Clause", "BSD-3-Clause"),
    "typing-extensions": Package("PSF-2.0", "PSF-2.0"),
    "typing-inspection": Package("MIT", "MIT"),
    "uvicorn": Package("BSD-3-Clause", "BSD-3-Clause"),
    "xlsxwriter": Package("BSD-2-Clause", "BSD-2-Clause"),
}

#: What the optional ``hosted`` extra adds (M10d): the PostgreSQL driver and the S3 client of the
#: hosted stores (``app/hosted.py``). Installed only with ``uv sync --extra hosted``.
HOSTED: dict[str, Package] = {
    "asn1crypto": Package("MIT", "MIT"),
    "boto3": Package("Apache-2.0", "Apache-2.0"),
    "botocore": Package(
        "Apache-2.0",
        "Apache-2.0",
        parts=(
            Part(
                "the Mozilla list of trusted certificate authorities (cacert.pem)",
                "MPL-2.0",
                reason="an unmodified data file; the MPL 2.0 asks only that the file stay "
                "available as it was received, which it is, inside the package",
            ),
            Part("parts of requests (vendored)", "Apache-2.0"),
            Part("parts of urllib3 and six (vendored)", "MIT"),
        ),
    ),
    "jmespath": Package("MIT", "MIT"),
    "pg8000": Package("BSD-3-Clause", "BSD 3-Clause License"),
    "python-dateutil": Package("Apache-2.0 AND BSD-3-Clause", "Dual License"),
    "s3transfer": Package("Apache-2.0", "Apache License 2.0"),
    "scramp": Package("MIT-0", "MIT-0"),
    "six": Package("MIT", "MIT"),
    "urllib3": Package("MIT", "MIT"),
}

#: Development tools (the ``dev`` group): used to test and check BuildMetric, never part of it.
DEV: dict[str, Package] = {
    "colorama": Package("BSD-3-Clause", "License :: OSI Approved :: BSD License"),
    "greenlet": Package("MIT AND PSF-2.0", "MIT AND PSF-2.0"),
    "httpcore2": Package("BSD-3-Clause", "BSD-3-Clause"),
    "httpx2": Package("BSD-3-Clause", "BSD-3-Clause"),
    "httpx2-jsfetch": Package("BSD-3-Clause", "BSD-3-Clause"),
    "iniconfig": Package("MIT", "MIT"),
    "packaging": Package("Apache-2.0 OR BSD-2-Clause", "Apache-2.0 OR BSD-2-Clause"),
    "playwright": Package("Apache-2.0", "Apache-2.0"),
    "pluggy": Package("MIT", "MIT"),
    "pygments": Package("BSD-2-Clause", "BSD-2-Clause"),
    "pytest": Package("MIT", "MIT"),
    "ruff": Package("MIT", "MIT"),
    "truststore": Package("MIT", "MIT"),
}

#: Programs BuildMetric can start but does not include.
EXTERNAL = (
    (
        "Tesseract OCR",
        "Apache-2.0",
        "optional: reads text drawn as lines on a drawing, when installed on the computer",
    ),
    (
        "ODA File Converter",
        "Proprietary (Open Design Alliance User Agreement)",
        "optional external CLI (never bundled): converts .dwg to .dxf locally when installed by "
        "the user (see LICENSING.md)",
    ),
    (
        "GNU LibreDWG (dwg2dxf)",
        "GPL-3.0-or-later",
        "optional external CLI (never bundled): converts .dwg to .dxf in a separate subprocess "
        "when installed by the user (see LICENSING.md)",
    ),
)


# -- reading uv.lock and the installed packages ---------------------------------------------------


def lock_packages(
    lock_file: Path = LOCK_FILE,
) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """The packages ``uv.lock`` resolves for BuildMetric: (runtime, development only, added by
    the hosted extra), each name -> version. Platform markers are ignored, so every platform's
    packages are listed."""
    if not lock_file.is_file():
        raise FileNotFoundError(f"{lock_file} not found: run this from a copy of the repository")
    lock = tomllib.loads(lock_file.read_text(encoding="utf-8"))
    packages = {p["name"]: p for p in lock["package"]}

    def closure(roots: list[dict[str, Any]]) -> dict[str, str]:
        found: dict[str, str] = {}
        stack = [d["name"] for d in roots]
        while stack:
            name = stack.pop()
            if name in found:
                continue
            found[name] = packages[name]["version"]
            stack.extend(d["name"] for d in packages[name].get("dependencies", []))
        return found

    own = packages["buildmetric"]
    runtime = closure(own.get("dependencies", []))
    hosted_roots = own.get("optional-dependencies", {}).get("hosted", [])
    hosted = {n: v for n, v in closure(hosted_roots).items() if n not in runtime}
    dev_roots = [d for group in own.get("dev-dependencies", {}).values() for d in group]
    dev = {n: v for n, v in closure(dev_roots).items() if n not in runtime and n not in hosted}
    return runtime, dev, hosted


def hosted_installed() -> bool:
    """Whether every package of the hosted extra is installed (``uv sync --extra hosted``)."""
    for name in HOSTED:
        try:
            md.distribution(name)
        except md.PackageNotFoundError:
            return False
    return True


def declared(dist: md.Distribution) -> str:
    """What a package's metadata says its licence is."""
    meta = dist.metadata
    if meta.get("License-Expression"):
        return meta["License-Expression"].strip()
    if (meta.get("License") or "").strip():
        return meta["License"].strip()
    classifiers = [c for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    return "; ".join(classifiers)


def homepage(dist: md.Distribution) -> str | None:
    meta = dist.metadata
    if meta.get("Home-page"):
        return meta["Home-page"].strip()
    urls = [u.split(",", 1) for u in meta.get_all("Project-URL") or [] if "," in u]
    for wanted in ("homepage", "home", "source", "repository", "source code"):
        for label, url in urls:
            if label.strip().lower() == wanted:
                return url.strip()
    return urls[0][1].strip() if urls else None


def licence_files(dist: md.Distribution) -> list[tuple[str, str]]:
    """(path within its .dist-info folder, text) of every licence file a package ships."""
    out = []
    for f in dist.files or []:
        parts = f.parts
        if len(parts) < 2 or not parts[0].endswith(".dist-info"):
            continue
        inner = "/".join(parts[1:])
        name = parts[-1].upper()
        if parts[1] == "licenses" or (
            len(parts) == 2 and any(k in name for k in ("LICEN", "COPYING", "NOTICE", "AUTHORS"))
        ):
            text = f.locate().read_text(encoding="utf-8", errors="replace")
            out.append((inner, _lf(text).rstrip() + "\n"))
    return sorted(out)


def agpl_text() -> str:
    return _lf(AGPL_FILE.read_text(encoding="utf-8"))


def licence_ids(expression: str) -> set[str]:
    """The licence identifiers of an SPDX expression (operators and exceptions left out)."""
    expression = re.sub(r"\bWITH\s+\S+", "", expression)
    return {t for t in re.findall(r"[A-Za-z0-9.+-]+", expression) if t not in ("AND", "OR")}


def problems(lock_file: Path = LOCK_FILE) -> list[str]:
    """What is wrong with this table against uv.lock and the installed packages."""
    out = []
    runtime, dev, hosted = lock_packages(lock_file)
    for table, locked, label in (
        (RUNTIME, runtime, "runtime"),
        (DEV, dev, "development"),
        (HOSTED, hosted, "hosted extra"),
    ):
        for name in sorted(set(locked) - set(table)):
            out.append(f"{name} ({label}) is in uv.lock but its licence has not been reviewed")
        for name in sorted(set(table) - set(locked)):
            out.append(f"{name} ({label}) is reviewed but uv.lock no longer has it")
    for table, required in ((RUNTIME, True), (DEV, False), (HOSTED, False)):
        for name, pkg in sorted(table.items()):
            try:
                dist = md.distribution(name)
            except md.PackageNotFoundError:
                if required:
                    out.append(f"{name} is not installed: run `uv sync`")
                continue
            locked_version = runtime.get(name) or dev.get(name) or hosted.get(name)
            if locked_version and dist.version != locked_version:
                out.append(f"{name} {dist.version} is installed, uv.lock has {locked_version}")
            if declared(dist) != pkg.declared:
                out.append(
                    f"{name} now declares {declared(dist)!r}, reviewed as {pkg.declared!r}: "
                    "read its licence again"
                )
    out += unexplained({**RUNTIME, **DEV, **HOSTED})
    if _sha256(agpl_text()) != AGPL_SHA256:
        out.append(f"{AGPL_FILE.name} is not the text published by the FSF")
    return out


def not_permissive(table: dict[str, Package]) -> dict[str, set[str]]:
    """Package (or "package: part") -> the licences outside PERMISSIVE it is under."""
    out = {}
    for name, pkg in sorted(table.items()):
        for what, expression in [(name, pkg.licence)] + [
            (f"{name}: {p.what}", p.licence) for p in pkg.parts
        ]:
            others = licence_ids(expression) - PERMISSIVE
            if others:
                out[what] = others
    return out


def unexplained(table: dict[str, Package]) -> list[str]:
    """A licence outside PERMISSIVE with no reason recorded for it."""
    out = []
    for name, pkg in sorted(table.items()):
        for what, expression, reason in [(name, pkg.licence, pkg.reason)] + [
            (f"{name}: {p.what}", p.licence, p.reason) for p in pkg.parts
        ]:
            others = sorted(licence_ids(expression) - PERMISSIVE)
            if others and not reason:
                out.append(f"{what} is under {', '.join(others)}, with no reason recorded")
    return out


# -- THIRD_PARTY_LICENSES.md ----------------------------------------------------------------------


def render(
    lock_file: Path = LOCK_FILE, platform: str | None = None, hosted_texts: bool | None = None
) -> str:
    """THIRD_PARTY_LICENSES.md: the tables, then each runtime package's licence texts as the
    installed package ships them, and the hosted extra's when it is installed (``hosted_texts``,
    by default whether it is)."""
    runtime, dev, hosted = lock_packages(lock_file)
    platform = platform or sysconfig.get_platform()
    if hosted_texts is None:
        hosted_texts = hosted_installed()
    lines = [
        "# Third-party licences",
        "",
        f"BuildMetric's own code: {OWN_NOTICE} See `LICENSE`, and `LICENSING.md` for what the "
        "licences below mean for running BuildMetric on your own computer or for others.",
        "",
        "Generated by `uv run python -m buildmetric.licences --write` from `uv.lock` and the "
        "licence files of the installed packages. Do not edit it by hand.",
        "",
        f"Licence texts copied from the packages installed for: {platform}. A copy built for "
        "another platform carries the texts of its own packages (some libraries built into a "
        "package differ by platform); the app's About page shows those of the copy that runs. "
        "The texts of the hosted extra's packages are included when the file is written with "
        "the extra installed (`uv sync --extra hosted`).",
        "",
        f"## Packages BuildMetric runs on ({len(runtime)})",
        "",
        "| Package | Version | Licence | Built in | Notes |",
        "|---|---|---|---|---|",
    ]
    for name in sorted(runtime):
        pkg = RUNTIME.get(name)
        if pkg is None:
            raise KeyError(f"{name}: licence not reviewed (add it to RUNTIME)")
        built_in = "; ".join(f"{p.what}: {p.licence}" for p in pkg.parts)
        notes = "; ".join(r for r in [pkg.reason] + [p.reason for p in pkg.parts] if r)
        lines.append(f"| {name} | {runtime[name]} | {pkg.licence} | {built_in} | {notes} |")
    lines += [
        "",
        f"## Packages the optional hosted extra adds ({len(hosted)})",
        "",
        "Only with `uv sync --extra hosted`: the PostgreSQL driver and the S3 client of the hosted "
        "stores (records in PostgreSQL, drawings and workbooks in a bucket). Running BuildMetric "
        "on your own computer never needs them.",
        "",
        "| Package | Version | Licence | Built in | Notes |",
        "|---|---|---|---|---|",
    ]
    for name in sorted(hosted):
        pkg = HOSTED.get(name)
        if pkg is None:
            raise KeyError(f"{name}: licence not reviewed (add it to HOSTED)")
        built_in = "; ".join(f"{p.what}: {p.licence}" for p in pkg.parts)
        notes = "; ".join(r for r in [pkg.reason] + [p.reason for p in pkg.parts] if r)
        lines.append(f"| {name} | {hosted[name]} | {pkg.licence} | {built_in} | {notes} |")
    lines += [
        "",
        f"## Development tools ({len(dev)})",
        "",
        "Used to test and check BuildMetric; never part of the app, never given to anyone with "
        "it. Playwright downloads browsers for the tests; they are not part of the app either.",
        "",
        "| Package | Version | Licence |",
        "|---|---|---|",
    ]
    for name in sorted(dev):
        pkg = DEV.get(name)
        if pkg is None:
            raise KeyError(f"{name}: licence not reviewed (add it to DEV)")
        lines.append(f"| {name} | {dev[name]} | {pkg.licence} |")
    lines += [
        "",
        "## Programs BuildMetric can start but does not include",
        "",
        "| Program | Licence | Used for |",
        "|---|---|---|",
        *(f"| {p} | {lic} | {use} |" for p, lic, use in EXTERNAL),
        "",
        TEXTS_HEADING,
        "",
    ]
    for name in sorted([*runtime, *(hosted if hosted_texts else [])]):
        dist = md.distribution(name)
        lines += [f"### {name} {dist.version}", ""]
        home = homepage(dist)
        if home:
            lines += [f"Home: {home}", ""]
        for path, text in licence_files(dist):
            lines += [f"#### {path}", "", "````text", text.rstrip(), "````", ""]
        if name == "pymupdf":
            lines += [
                "#### GNU Affero General Public License, version 3",
                "",
                "From https://www.gnu.org/licenses/agpl-3.0.txt (PyMuPDF's package carries "
                "only the line above).",
                "",
                "````text",
                agpl_text().rstrip(),
                "````",
                "",
            ]
    return "\n".join(lines).rstrip() + "\n"


def tables_part(text: str) -> str:
    """The part of THIRD_PARTY_LICENSES.md that is the same on every platform."""
    head, _, _ = _lf(text).partition(TEXTS_HEADING)
    return re.sub(r"(?m)^Licence texts copied from the packages installed for: \S+", "", head)


def recorded_platform(text: str) -> str | None:
    m = re.search(
        r"(?m)^Licence texts copied from the packages installed for: (\S+)\. A copy", text
    )
    return m.group(1) if m else None


# -- the app's About page -------------------------------------------------------------------------


def about() -> dict[str, Any]:
    """The installed runtime packages and their licences, for the app's About page; with the
    hosted extra installed, its packages too."""
    packages = []
    for name, pkg in sorted({**RUNTIME, **HOSTED}.items()):
        try:
            dist = md.distribution(name)
        except md.PackageNotFoundError:
            continue
        packages.append(
            {
                "name": name,
                "version": dist.version,
                "licence": pkg.licence,
                "built_in": [{"what": p.what, "licence": p.licence} for p in pkg.parts],
                "note": pkg.reason,
                "home": homepage(dist),
            }
        )
    return {
        "notice": OWN_NOTICE,
        "licensing": (
            "BuildMetric uses PyMuPDF, licensed under the GNU AGPL v3 (or a commercial licence "
            "from Artifex). Run on your own computer, nothing more is asked. Before anyone else "
            "uses BuildMetric over a network (a hosted copy, a tunnel, an office network), or "
            "is given a copy, read LICENSING.md."
        ),
        "packages": packages,
        "external": [{"program": p, "licence": lic, "use": u} for p, lic, u in EXTERNAL],
    }


def licence_text(name: str) -> str | None:
    """The licence texts an installed runtime package (or a package of the hosted extra) ships,
    or None for any other name."""
    pkg = RUNTIME.get(name) or HOSTED.get(name)
    if pkg is None:
        return None
    try:
        dist = md.distribution(name)
    except md.PackageNotFoundError:
        return None
    parts = [f"{name} {dist.version}: {pkg.licence}\n"]
    for path, text in licence_files(dist):
        parts.append(f"\n===== {path} =====\n\n{text}")
    if name == "pymupdf":
        parts.append(f"\n===== GNU Affero General Public License, version 3 =====\n\n{agpl_text()}")
    return "".join(parts)


# -- helpers --------------------------------------------------------------------------------------


def _lf(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
