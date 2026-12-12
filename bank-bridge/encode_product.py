"""Encode an optional BuildKit secret without printing its value or length.

This is obfuscation for the registration terms, not encryption against an
image owner. A new registration must ship in a new version (new build inputs).
"""

import secrets
import sys
from pathlib import Path


def encode(source: Path, target: Path) -> None:
    if not source.exists():
        return
    data = source.read_bytes().strip()
    if len(data) != 25 or not data.isalnum() or not data.isascii():
        raise SystemExit("Invalid product registration secret format")
    key = secrets.token_bytes(len(data))
    target.write_bytes(key + bytes(a ^ b for a, b in zip(key, data, strict=True)))


if __name__ == "__main__":
    encode(Path(sys.argv[1]), Path(sys.argv[2]))
