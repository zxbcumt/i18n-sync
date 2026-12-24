"""Append-only writer for iOS ``.strings`` files."""

from __future__ import annotations

import re
from pathlib import Path

from i18n_sync.models import Entry, FilePlan, PendingString, SkippedString, load_text, save_text

# First existing folder wins. ``se`` / ``no`` also look for the usual Apple codes.
_IOS_MATCH: dict[str, list[str]] = {
    "en": ["en", "en-us", "en-gb"],
    "de": ["de", "de-de"],
    "fr": ["fr", "fr-fr"],
    "es": ["es", "es-es"],
    "se": ["sv", "sv-se", "se"],
    "sv": ["sv", "sv-se", "se"],
    "no": ["nb", "nb-no", "no", "nn"],
    "nb": ["nb", "nb-no", "no"],
    "it": ["it", "it-it"],
    "pt": ["pt", "pt-pt", "pt-br"],
    "da": ["da", "da-dk"],
    "fi": ["fi", "fi-fi"],
    "ru": ["ru", "ru-ru"],
    "nl": ["nl", "nl-nl"],
    "ar": ["ar", "ar-sa"],
    "cs": ["cs", "cs-cz"],
    "ja": ["ja", "ja-jp"],
    "pl": ["pl", "pl-pl"],
    "tr": ["tr", "tr-tr"],
    "zh": ["zh-hans", "zh-cn", "zh", "zh-hant", "zh-tw"],
}
_IOS_CREATE = {"se": "sv", "sv": "sv", "no": "nb", "nb": "nb", "nn": "nn"}
_STRINGS_FILENAME = "Translate.strings"
_TAG_LIKE = re.compile(r"</?([A-Za-z][A-Za-z0-9]*)\b")


def escape_ios_value(value: str) -> str:
    """Escape ``\\``, quotes and raw newlines for a double-quoted ``.strings`` value.

    A backslash that is already part of ``\\n``, ``\\"`` or ``\\\\`` is left as-is.
    A real line break becomes the two characters ``\\`` and ``n``.
    """

    text = value.replace("\r\n", "\n").replace("\r", "\n")
    output: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char == "\\":
            nxt = text[index + 1] if index + 1 < length else ""
            if nxt in "ntr\\\"'":
                output.append("\\")
                output.append(nxt)
                index += 2
                continue
            output.append("\\\\")
            index += 1
            continue
        if char == '"':
            output.append('\\"')
        elif char == "\n":
            output.append("\\n")
        else:
            output.append(char)
        index += 1
    return "".join(output)


def ios_value_warnings(value: str) -> list[str]:
    names = sorted(set(_TAG_LIKE.findall(value)))
    if not names:
        return []
    shown = ", ".join(f"<{name}>" for name in names)
    return [f"含 HTML 标签 {shown}，按原文写入 .strings"]


def existing_ios_keys(content: str) -> set[str]:
    """Collect keys from ``key = \"value\";`` and ``\"key\" = \"value\";``, skipping comments."""

    keys: set[str] = set()
    index = 0
    length = len(content)
    while index < length:
        if content.startswith("/*", index):
            end = content.find("*/", index + 2)
            index = length if end < 0 else end + 2
            continue
        if content.startswith("//", index):
            end = content.find("\n", index)
            index = length if end < 0 else end + 1
            continue
        if content[index] == '"':
            key, index = _read_quoted(content, index)
            if key is None:
                continue
            if _followed_by_equals(content, index):
                keys.add(key)
                index = _skip_value(content, index)
            continue
        if _is_unquoted_key_char(content[index]):
            start = index
            index += 1
            while index < length and _is_unquoted_key_char(content[index]):
                index += 1
            if _followed_by_equals(content, index):
                keys.add(content[start:index])
                index = _skip_value(content, index)
            continue
        index += 1
    return keys


def normalize_ios_dir(path: Path) -> tuple[Path, str | None]:
    if not path.exists():
        raise FileNotFoundError(f"iOS 字符串目录不存在: {path}")
    if not path.is_dir():
        raise NotADirectoryError(f"iOS 字符串目录不是文件夹: {path}")
    if path.name.lower().endswith(".lproj"):
        parent = path.parent
        return parent, f"传入的是 {path.name}，已改用上级目录 {parent} 以便同步全部语言"
    return path, None


def plan_ios(entries: list[Entry], ios_dir: Path, languages: list[str]) -> tuple[list[FilePlan], list[str]]:
    ios_dir, notice = normalize_ios_dir(ios_dir)
    notices = [notice] if notice else []
    lproj_map = _list_lproj(ios_dir)
    flat_files = _list_flat_strings(ios_dir)
    plans = [_plan_language(entries, ios_dir, language, lproj_map, flat_files) for language in languages]
    return plans, notices


def apply_ios(plan: FilePlan) -> int:
    if plan.platform != "iOS" or plan.status == "blocked" or plan.path is None or not plan.to_add:
        return 0
    if plan.exists:
        text, encoding, newline = load_text(plan.path)
        existing = existing_ios_keys(text)
        adding = [item for item in plan.to_add if item.key not in existing]
        if not adding:
            return 0
        if text and not text.endswith(("\n", "\r")):
            text += newline
        save_text(plan.path, text + _render_block(adding, newline), encoding)
        return len(adding)

    save_text(plan.path, _render_block(plan.to_add, "\n"), "utf-8")
    return len(plan.to_add)


def _plan_language(
    entries: list[Entry],
    ios_dir: Path,
    language: str,
    lproj_map: dict[str, Path],
    flat_files: dict[str, Path],
) -> FilePlan:
    path, exists, status, detail = _resolve_strings_file(ios_dir, language, lproj_map, flat_files)
    plan = FilePlan(
        platform="iOS",
        language=language,
        path=path,
        exists=exists,
        encoding="utf-8",
        newline="\n",
        status=status,
        status_detail=detail,
    )
    if status == "blocked":
        return plan
    existing: set[str] = set()
    if exists and path is not None:
        text, encoding, newline = load_text(path)
        plan.encoding = encoding
        plan.newline = newline
        existing = existing_ios_keys(text)

    added: set[str] = set()
    reported: set[tuple[str, str]] = set()
    empty_rows: dict[str, int] = {}

    def skip_once(key: str, row_number: int, reason: str, kind: str) -> None:
        if (kind, key) in reported:
            return
        reported.add((kind, key))
        plan.skipped.append(SkippedString(key, row_number, reason))

    for entry in entries:
        key = entry.ios_key
        if not key:
            continue
        if "\n" in key or "\r" in key:
            skip_once(key, entry.row_number, "iOSKey 含换行，已跳过", "invalid")
            continue
        if key in existing:
            skip_once(key, entry.row_number, "本地已存在，保持原样", "exists")
            continue
        if key in added:
            skip_once(key, entry.row_number, "表格内 iOSKey 重复，已采用前面的非空文案", "duplicate")
            continue
        value = entry.values.get(language)
        if value is None:
            empty_rows.setdefault(key, entry.row_number)
            continue
        added.add(key)
        empty_rows.pop(key, None)
        plan.to_add.append(
            PendingString(
                key=key,
                value=value,
                escaped=escape_ios_value(value),
                row_number=entry.row_number,
                warnings=ios_value_warnings(value),
            )
        )
    for key, row_number in empty_rows.items():
        plan.skipped.append(SkippedString(key, row_number, "该语言列为空，已跳过"))
    return plan


def _resolve_strings_file(
    ios_dir: Path,
    language: str,
    lproj_map: dict[str, Path],
    flat_files: dict[str, Path],
) -> tuple[Path | None, bool, str, str]:
    candidates = _IOS_MATCH.get(language, [language])
    matched = [lproj_map[code.lower()] for code in candidates if code.lower() in lproj_map]
    if matched:
        folder = matched[0]
        extra = ""
        if len(matched) > 1:
            names = ", ".join(item.name for item in matched)
            extra = f"同时存在 {names}，只写入 {folder.name}。"
        translated = _find_child(folder, _STRINGS_FILENAME)
        if translated is not None:
            return translated, True, "ready", extra
        target = folder / _STRINGS_FILENAME
        return target, False, "create", extra + f"{folder.name} 中没有 {_STRINGS_FILENAME}，将新建该文件"

    flat = flat_files.get(_STRINGS_FILENAME.lower())
    if flat is not None:
        return flat, True, "ready", ""

    folder_name = _IOS_CREATE.get(language, language)
    target = ios_dir / f"{folder_name}.lproj" / _STRINGS_FILENAME
    return target, False, "create", f"没有找到 {language} 的 {_STRINGS_FILENAME}，将新建 {folder_name}.lproj/{_STRINGS_FILENAME}"


def _list_lproj(ios_dir: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for child in ios_dir.iterdir():
        if child.is_dir() and child.name.lower().endswith(".lproj"):
            found[child.name[:-6].lower()] = child
    return found


def _list_flat_strings(ios_dir: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for child in ios_dir.iterdir():
        if child.is_file() and child.suffix.lower() == ".strings":
            found[child.name.lower()] = child
    return found


def _find_child(directory: Path, filename: str) -> Path | None:
    expected = filename.lower()
    for child in directory.iterdir():
        if child.is_file() and child.name.lower() == expected:
            return child
    return None


def _is_unquoted_key_char(char: str) -> bool:
    return char.isalnum() or char in "._-$"


def _followed_by_equals(content: str, index: int) -> bool:
    length = len(content)
    while index < length and content[index] in " \t":
        index += 1
    return index < length and content[index] == "="


def _skip_value(content: str, index: int) -> int:
    length = len(content)
    while index < length and content[index] in " \t":
        index += 1
    if index < length and content[index] == "=":
        index += 1
    while index < length and content[index] in " \t":
        index += 1
    if index < length and content[index] == '"':
        _, index = _read_quoted(content, index)
        return index
    while index < length and content[index] not in ";\n":
        index += 1
    return index


def _read_quoted(content: str, index: int) -> tuple[str | None, int]:
    if index >= len(content) or content[index] != '"':
        return None, index + 1
    index += 1
    chars: list[str] = []
    length = len(content)
    while index < length:
        char = content[index]
        if char == "\\":
            if index + 1 >= length:
                return None, length
            mapped = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", '"': '"', "'": "'"}.get(
                content[index + 1], content[index + 1]
            )
            chars.append(mapped)
            index += 2
            continue
        if char == '"':
            return "".join(chars), index + 1
        chars.append(char)
        index += 1
    return None, length


def _render_block(entries: list[PendingString], newline: str) -> str:
    lines = ["/* i18n-sync appended */"]
    for item in entries:
        lines.append(f'{item.key} = "{item.escaped}";')
    return newline.join(lines) + newline
