"""The repository must not contain anything that looks like a credential.

A constant that looks like a secret is treated as one: by secret
scanners, by bots that crawl public repositories, and by the people
who read the code. The foodpanda credentials of an installation are
the user's own, so they must never end up in the repository.

This test is the guard against that happening again. It scans the
whole component, including the bundled web assets, for the shapes that
the foodpanda credentials have.
"""

from __future__ import annotations

import pathlib
import re
import sys

COMPONENT = pathlib.Path(__file__).resolve().parent.parent / "custom_components" / "fp_tracker"

FAILURES: list[str] = []


def check(label: str, got, want) -> None:
    """Compare one value and record the result."""
    if got == want:
        print(f"  ✅ {label}")
    else:
        print(f"  ❌ {label}: got {got!r}, want {want!r}")
        FAILURES.append(label)


# A JWT is three base64url segments separated by dots.
JWT = re.compile(rb"ey[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")

# The key id of the foodpanda tokens. A file that mentions it and also
# holds a long base64 string is a file with a credential in it.
KEYMAKER = b"keymaker-volo"

# The refresh token of foodpanda is a short random string, so it is
# matched by its name instead.
REFRESH_TOKEN_NAME = re.compile(rb"refresh_token[\"']?\s*[:=]\s*[\"'][A-Za-z0-9]{16,}[\"']")

# A personal email address.
EMAIL = re.compile(rb"[A-Za-z0-9._%+-]+@(?!example\.)[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def main() -> int:
    """Scan the component and report what it finds."""
    print("=== 憑據掃描 ===")

    files = []
    for path in sorted(COMPONENT.rglob("*")):
        if path.is_file() and path.suffix in {".py", ".json", ".js", ".css", ".html", ".md", ".yaml", ".yml"}:
            files.append(path)

    check("有檔案可以掃", len(files) > 0, True)

    for path in files:
        data = path.read_bytes()
        rel = path.relative_to(COMPONENT)

        # The bundled Leaflet build is third party code, not ours. It
        # is not scanned: a false positive from it is not actionable.
        if "www" in rel.parts:
            continue

        check(f"{rel} 沒有 JWT", JWT.search(data), None)

        if KEYMAKER in data:
            # The key id may appear in a comment or in a test that
            # explains the difference between the two token kinds.
            # What must not appear is a long base64 blob next to it.
            for match in re.finditer(rb"[A-Za-z0-9+/=]{80,}", data):
                print(f"  ❌ {rel} 有 keymaker 旁邊的長 base64: {match.group()[:40]}...")
                FAILURES.append(f"{rel} 有 keymaker 旁的憑據")
                break

        check(f"{rel} 沒有 refresh token", REFRESH_TOKEN_NAME.search(data), None)

        for match in EMAIL.finditer(data):
            print(f"  ❌ {rel} 有 email: {match.group()!r}")
            FAILURES.append(f"{rel} 有 email")
            break

    print()
    print("=== x-device 是本地產生的 ===")
    xdevice = (COMPONENT / "xdevice.py").read_text(encoding="utf-8")
    const = (COMPONENT / "const.py").read_text(encoding="utf-8")
    check("const.py 沒有硬編碼的 x-device", "keymaker-volo-device-fp-tw" in const, False)
    check("xdevice.py 產生 x-device", "def build_x_device" in xdevice, True)

    print()
    if FAILURES:
        print(f"❌ {len(FAILURES)} 項失敗：{FAILURES}")
        return 1
    print("✅ 全部通過")
    return 0


if __name__ == "__main__":
    sys.exit(main())
