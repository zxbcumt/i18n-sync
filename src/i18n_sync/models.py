"""Shared data types and text file helpers."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Entry:
    """One spreadsheet row that has an Android key, an iOS key, or both."""

    row_number: int
    android_key: str
    ios_key: str
    values: dict[str, str]
    empty_languages: list[str] = field(default_factory=list)


@dataclass
class ReadResult:
    entries: list[Entry]
    languages: list[str]
    encoding: str
    total_rows: int
    start_row: int
    rows_in_range: int
    blank_rows: int
    notices: list[str] = field(default_factory=list)


@dataclass
class PendingString:
    key: str
    value: str
    escaped: str
    row_number: int
    warnings: list[str] = field(default_factory=list)


@dataclass
class SkippedString:
    key: str
    row_number: int
    reason: str


@dataclass
class FilePlan:
    platform: str
    language: str
    path: Path | None
    exists: bool
    encoding: str
    newline: str
    to_add: list[PendingString] = field(default_factory=list)
    skipped: list[SkippedString] = field(default_factory=list)
    status: str = "ready"  # ready | create | blocked
    status_detail: str = ""


def detect_encoding(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    for encoding in ("utf-8", "gb18030"):
        try:
            raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        return encoding
    raise UnicodeError(f"无法识别文件编码: {path}")


def load_text(path: Path) -> tuple[str, str, str]:
    encoding = detect_encoding(path)
    with path.open("r", encoding=encoding, newline="") as handle:
        text = handle.read()
    newline = "\r\n" if "\r\n" in text else "\n"
    return text, encoding, newline


def save_text(path: Path, content: str, encoding: str) -> None:
    """Write via a temp file so a crash cannot truncate the original."""

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".i18n-sync.tmp")
    try:
        with temporary.open("w", encoding=encoding, newline="") as handle:
            handle.write(content)
        os.replace(temporary, path)
    except Exception:
        if temporary.exists():
            temporary.unlink()
        raise
