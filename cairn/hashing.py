"""SHA-256 helpers."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from cairn.iojson import canonical_json


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_canonical(data: Any) -> str:
    return sha256_text(canonical_json(data))
