"""Third-party licences (M10a): the reviewed table, THIRD_PARTY_LICENSES.md, the About page."""

import tomllib
from pathlib import Path

from fastapi.testclient import TestClient

from buildmetric import licences
from buildmetric.app import create_app
from buildmetric.licences import Package, Part

ROOT = Path(__file__).resolve().parents[1]


def test_every_locked_package_is_reviewed_and_installed_as_locked():
    # uv.lock against the reviewed table, the installed versions and what each package declares
    # (an upgrade that changes a licence fails here), and the AGPL text's checksum.
    assert licences.problems() == []


def test_third_party_licenses_file_is_up_to_date():
    current = (ROOT / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8")
    fresh = licences.render()
    # The tables are the same on every platform; the texts are those of the generating platform.
    assert licences.tables_part(current) == licences.tables_part(fresh), (
        "run: uv run python -m buildmetric.licences --write"
    )
    same_platform = licences.recorded_platform(current) == licences.recorded_platform(fresh)
    if same_platform and licences.hosted_installed():
        assert current.replace("\r\n", "\n") == fresh
    # Written with the hosted extra installed: its packages' texts are there, after the tables.
    head, _, texts = current.partition(licences.TEXTS_HEADING)
    assert "## Packages the optional hosted extra adds (10)" in head
    for name in licences.HOSTED:
        assert f"\n### {name} " in texts, name
    # Without the extra the tables are the same; only its texts are left out.
    plain = licences.render(hosted_texts=False)
    assert licences.tables_part(plain) == licences.tables_part(fresh)
    assert "\n### pg8000 " not in plain.partition(licences.TEXTS_HEADING)[2]
    # Another platform's file differs only in its texts and the platform it names.
    other = licences.render(platform="macosx-11.0-arm64")
    assert licences.recorded_platform(other) == "macosx-11.0-arm64"
    assert licences.tables_part(other) == licences.tables_part(fresh)


def test_the_licences_outside_the_permissive_list_are_exactly_the_reviewed_ones():
    # A new copyleft (or any non-permissive) licence must be added here on purpose.
    assert licences.not_permissive(licences.RUNTIME) == {
        "pymupdf": {"AGPL-3.0-only", "LicenseRef-Artifex-Commercial"},
        "pymupdf: MuPDF and the libraries MuPDF builds in (listed in MuPDF's source, "
        "thirdparty/)": {"AGPL-3.0-only", "LicenseRef-Artifex-Commercial"},
        "shapely: GEOS (a separate library file)": {"LGPL-2.1-only"},
        "shapely: Microsoft Visual C++ runtime (Windows wheels only)": {
            "LicenseRef-MSVC-Redistributable"
        },
        "numpy: GCC runtime library (inside OpenBLAS)": {"GPL-3.0-or-later"},
        "fonttools: fonts used by its own tests (Lobster, Noto, XITS, Iosevka)": {"OFL-1.1"},
    }
    assert licences.not_permissive(licences.DEV) == {}
    assert licences.not_permissive(licences.HOSTED) == {
        "botocore: the Mozilla list of trusted certificate authorities (cacert.pem)": {"MPL-2.0"}
    }


def test_a_licence_outside_the_permissive_list_needs_a_reason():
    table = {
        "fine": Package("MIT OR Apache-2.0", "MIT OR Apache-2.0"),
        "gpl": Package("GPL-3.0-only", "GPL-3.0-only"),
        "explained": Package("AGPL-3.0-only", "AGPL", reason="see LICENSING.md"),
        "bundles": Package("MIT", "MIT", parts=(Part("a library", "LGPL-2.1-only"),)),
    }
    assert licences.unexplained(table) == [
        "bundles: a library is under LGPL-2.1-only, with no reason recorded",
        "gpl is under GPL-3.0-only, with no reason recorded",
    ]


def test_licence_ids_leave_out_operators_and_exceptions():
    assert licences.licence_ids("BSD-3-Clause AND (MIT OR Apache-2.0)") == {
        "BSD-3-Clause",
        "MIT",
        "Apache-2.0",
    }
    assert licences.licence_ids("GPL-3.0-or-later WITH GCC-exception-3.1") == {"GPL-3.0-or-later"}


def test_lock_closure_lists_every_platform_and_keeps_dev_tools_apart(tmp_path):
    lock = tmp_path / "uv.lock"
    lock.write_text(
        """
version = 1
[[package]]
name = "buildmetric"
version = "0.1.0"
dependencies = [{ name = "a" }]
[package.optional-dependencies]
hosted = [{ name = "h" }]
[package.dev-dependencies]
dev = [{ name = "t" }]

[[package]]
name = "h"
version = "6.0"
dependencies = [{ name = "b" }, { name = "x" }]

[[package]]
name = "x"
version = "7.0"

[[package]]
name = "a"
version = "1.0"
dependencies = [{ name = "w", marker = "sys_platform == 'win32'" }, { name = "b" }]

[[package]]
name = "b"
version = "2.0"

[[package]]
name = "w"
version = "3.0"

[[package]]
name = "t"
version = "4.0"
dependencies = [{ name = "b" }, { name = "u" }]

[[package]]
name = "u"
version = "5.0"
""",
        encoding="utf-8",
    )
    runtime, dev, hosted = licences.lock_packages(lock)
    # w is Windows-only but listed; b is both runtime and a test tool's dependency: runtime only.
    assert runtime == {"a": "1.0", "b": "2.0", "w": "3.0"}
    assert dev == {"t": "4.0", "u": "5.0"}
    # The hosted extra: what it adds to the runtime packages (b is runtime already).
    assert hosted == {"h": "6.0", "x": "7.0"}


def test_agpl_text_is_the_one_the_fsf_publishes():
    text = licences.agpl_text()
    assert text.lstrip().startswith("GNU AFFERO GENERAL PUBLIC LICENSE")
    assert "Version 3, 19 November 2007" in text
    assert licences._sha256(text) == licences.AGPL_SHA256


def test_own_notice_is_the_same_everywhere():
    notice = licences.OWN_NOTICE
    assert notice == "Copyright (c) 2026 ayushprakash1010-jpg. All rights reserved."
    for name in ("LICENSE", "LICENSING.md", "THIRD_PARTY_LICENSES.md"):
        assert notice in (ROOT / name).read_text(encoding="utf-8"), name


def test_pyproject_declares_the_licence_and_is_never_uploaded():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    meta = project["project"]
    assert meta["license"] == "LicenseRef-BuildMetric-All-Rights-Reserved"
    assert meta["license-files"] == ["LICENSE", "LICENSING.md", "THIRD_PARTY_LICENSES.md"]
    assert all((ROOT / f).is_file() for f in meta["license-files"])
    assert "Private :: Do Not Upload" in meta["classifiers"]
    # PEP 639 metadata (license expression, license-files) needs hatchling 1.27 or later.
    assert project["build-system"]["requires"] == ["hatchling>=1.27"]


def test_about_page_lists_pymupdf_under_the_agpl(tmp_path):
    client = TestClient(create_app(tmp_path / "data"))
    about = client.get("/api/about").json()
    assert about["notice"] == licences.OWN_NOTICE
    assert "LICENSING.md" in about["licensing"]
    by_name = {p["name"]: p for p in about["packages"]}
    hosted = set(licences.HOSTED) if licences.hosted_installed() else set()
    assert set(by_name) == set(licences.RUNTIME) | hosted
    assert by_name["pymupdf"]["licence"] == "AGPL-3.0-only OR LicenseRef-Artifex-Commercial"
    assert by_name["shapely"]["built_in"][0]["licence"] == "LGPL-2.1-only"
    assert about["external"][0]["program"] == "Tesseract OCR"

    text = client.get("/api/about/licences/pymupdf")
    assert text.status_code == 200
    assert text.headers["content-type"].startswith("text/plain")
    assert text.headers["x-content-type-options"] == "nosniff"
    assert "GNU AFFERO GENERAL PUBLIC LICENSE" in text.text
    assert "MIT" in client.get("/api/about/licences/fastapi").text


def test_about_licence_texts_only_for_runtime_packages(tmp_path):
    client = TestClient(create_app(tmp_path / "data"))
    # A development tool, an unknown name and a path are all refused.
    for name in ("pytest", "no-such-package", "..%2F..%2Fpyproject.toml"):
        assert client.get(f"/api/about/licences/{name}").status_code == 404, name
    # A package of the hosted extra, when installed.
    pg = client.get("/api/about/licences/pg8000")
    if licences.hosted_installed():
        assert pg.status_code == 200 and "BSD 3-Clause License" in pg.text
    else:
        assert pg.status_code == 404
