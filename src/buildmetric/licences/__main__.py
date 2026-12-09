"""uv run python -m buildmetric.licences [--write | --check]"""

from __future__ import annotations

import argparse
import sys

from buildmetric.licences import (
    NOTICE_FILE,
    problems,
    recorded_platform,
    render,
    tables_part,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m buildmetric.licences",
        description="Third-party licences: check the reviewed table, write THIRD_PARTY_LICENSES.md",
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--write", action="store_true", help="regenerate the file")
    action.add_argument("--check", action="store_true", help="exit 1 when it is out of date")
    args = parser.parse_args(argv)

    found = problems()
    for problem in found:
        print(f"problem: {problem}", file=sys.stderr)
    if found:
        return 1
    text = render()
    if args.write:
        NOTICE_FILE.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {NOTICE_FILE}")
        return 0
    if args.check:
        current = NOTICE_FILE.read_text(encoding="utf-8") if NOTICE_FILE.is_file() else ""
        same_platform = recorded_platform(current) == recorded_platform(text)
        stale = (
            current.replace("\r\n", "\n") != text
            if same_platform
            else tables_part(current) != tables_part(text)
        )
        if stale:
            print(
                f"{NOTICE_FILE.name} is out of date: uv run python -m buildmetric.licences --write",
                file=sys.stderr,
            )
            return 1
        print(f"{NOTICE_FILE.name} is up to date")
        return 0
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
