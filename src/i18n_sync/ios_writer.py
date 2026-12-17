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
    """Collect keys from ``\"key\" = \"value\";`` lines, skipping comments."""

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
            cursor = index
            while cursor < length and content[cursor] in " \t":
                cursor += 1
            if cursor < length and content[cursor] == "=":
                keys.add(key)
                index = cursor + 1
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
        localized = _find_child(folder, "Localizable.strings")
        if localized is not None:
            return localized, True, "ready", extra
        others = [child for child in folder.iterdir() if child.is_file() and child.suffix.lower() == ".strings"]
        if not others:
            target = folder / "Localizable.strings"
            return target, False, "create", extra + f"{folder.name} 中没有 .strings，将新建 Localizable.strings"
        names = ", ".join(child.name for child in others)
        return (
            None,
            False,
            "blocked",
            extra + f"{folder.name} 里没有 Localizable.strings（现有: {names}），已跳过，避免写进错误文件",
        )

    for code in candidates:
        flat = flat_files.get(f"{code.lower()}.strings")
        if flat is not None:
            return flat, True, "ready", ""

    folder_name = _IOS_CREATE.get(language, language)
    target = ios_dir / f"{folder_name}.lproj" / "Localizable.strings"
    return target, False, "create", f"没有找到 {language} 的 .strings，将新建 {folder_name}.lproj/Localizable.strings"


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
        lines.append(f'"{escape_ios_value(item.key)}" = "{item.escaped}";')
    return newline.join(lines) + newline
