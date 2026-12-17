"""Read new translation rows from the spreadsheet CSV.

Row numbers match the spreadsheet: the header is row 1, and ``--start-row``
is inclusive. Quoted cells that contain line breaks still count as one row.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from i18n_sync.models import Entry, ReadResult

_KEY_ALIASES = {
    "androidkey": "android",
    "ioskey": "ios",
}
_BLANK_TOKENS = {"", "nan"}


def is_blank(value: str | None) -> bool:
    if value is None:
        return True
    return value.strip().casefold() in _BLANK_TOKENS


def clean_key(raw: str, *, strip_quotes: bool) -> str:
    text = raw.replace("\ufeff", "").strip()
    if not strip_quotes:
        return text
    while len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        inner = text[1:-1].strip()
        if inner == text:
            break
        text = inner
    return text


def read_csv(path: Path, start_row: int, languages: list[str] | None = None) -> ReadResult:
    if start_row < 2:
        raise ValueError("起始行号必须大于等于 2（第 1 行是表头）")
    if not path.is_file():
        raise FileNotFoundError(f"找不到 CSV 文件: {path}")

    text, encoding = _read_csv_text(path)
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        raise ValueError(f"CSV 是空文件: {path}")

    header = rows[0]
    column_map, detected_languages, header_notices = _map_header(header)
    if "android" not in column_map or "ios" not in column_map:
        raise ValueError("CSV 表头必须同时包含 AndroidKey 和 iOSKey 列")

    selected, language_notices = _select_languages(detected_languages, languages)
    notices = header_notices + language_notices
    entries: list[Entry] = []
    rows_in_range = 0
    blank_rows = 0
    quote_stripped = 0

    for row_number, row in enumerate(rows, start=1):
        if row_number < start_row:
            continue
        rows_in_range += 1
        android_raw = _cell(row, column_map["android"])
        ios_raw = _cell(row, column_map["ios"])
        android_key = clean_key(android_raw, strip_quotes=True)
        ios_key = clean_key(ios_raw, strip_quotes=True)
        if ios_raw.strip() and ios_key != ios_raw.strip():
            quote_stripped += 1
        if not android_key and not ios_key:
            blank_rows += 1
            continue

        values: dict[str, str] = {}
        empty_languages: list[str] = []
        for language in selected:
            raw_value = _cell(row, column_map[language])
            if is_blank(raw_value):
                empty_languages.append(language)
            else:
                values[language] = raw_value
        entries.append(
            Entry(
                row_number=row_number,
                android_key=android_key,
                ios_key=ios_key,
                values=values,
                empty_languages=empty_languages,
            )
        )

    if quote_stripped:
        notices.append(f"已去除 {quote_stripped} 个 iOSKey 首尾的多余双引号")

    return ReadResult(
        entries=entries,
        languages=selected,
        encoding=encoding,
        total_rows=len(rows),
        start_row=start_row,
        rows_in_range=rows_in_range,
        blank_rows=blank_rows,
        notices=notices,
    )


def _read_csv_text(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16"), "utf-16"
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig"), "utf-8-sig"
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("gb18030"), "gb18030"


def _map_header(header: list[str]) -> tuple[dict[str, int], list[str], list[str]]:
    column_map: dict[str, int] = {}
    languages: list[str] = []
    notices: list[str] = []
    for index, name in enumerate(header):
        label = name.replace("\ufeff", "").strip()
        if not label or label.casefold().startswith("unnamed"):
            continue
        alias = _KEY_ALIASES.get(label.casefold())
        if alias:
            if alias in column_map:
                notices.append(f"表头出现重复列 {label}，使用第一次出现的列")
                continue
            column_map[alias] = index
            continue
        if label in column_map:
            notices.append(f"表头出现重复语言列 {label}，使用第一次出现的列")
            continue
        column_map[label] = index
        languages.append(label)
    return column_map, languages, notices


def _select_languages(
    detected: list[str], requested: list[str] | None
) -> tuple[list[str], list[str]]:
    if not requested:
        return list(detected), []
    lookup = {name.casefold(): name for name in detected}
    selected: list[str] = []
    notices: list[str] = []
    for name in requested:
        actual = lookup.get(name.casefold())
        if actual is None:
            notices.append(f"表格中没有语言列 {name}，已忽略")
            continue
        if actual not in selected:
            selected.append(actual)
    return selected, notices


def _cell(row: list[str], index: int) -> str:
    if index >= len(row):
        return ""
    return row[index] or ""
