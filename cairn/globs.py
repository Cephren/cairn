"""Glob matching for allowed_write_globs audits."""

from __future__ import annotations

import fnmatch
import re
from pathlib import PurePosixPath


def _normalize(path: str) -> str:
    return str(PurePosixPath(path.replace("\\", "/")))


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    pattern = _normalize(pattern)
    parts: list[str] = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            parts.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            parts.append(".*")
            i += 2
        elif pattern[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(parts) + "$")


def match_glob(path: str, pattern: str) -> bool:
    path = _normalize(path).lstrip("./")
    pattern = _normalize(pattern)
    if glob_to_regex(pattern).match(path):
        return True
    return fnmatch.fnmatch(path, pattern)


def path_allowed(path: str, globs: list[str]) -> bool:
    return any(match_glob(path, g) for g in globs)
