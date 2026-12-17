"""Append-only writer for Android ``strings.xml`` files."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from i18n_sync.models import Entry, FilePlan, PendingString, SkippedString, load_text, save_text

# Spreadsheet codes that do not match Android resource qualifiers.
_ANDROID_MATCH: dict[str, list[str]] = {
    "en": ["", "en"],
    "se": ["sv", "se"],
    "sv": ["sv", "se"],
    "no": ["nb", "no", "nn"],
    "nb": ["nb", "no"],
    "nn": ["nn", "no"],
}
_ANDROID_CREATE: dict[str, str] = {
    "en": "values",
    "se": "values-sv",
    "sv": "values-sv",
    "no": "values-nb",
    "nb": "values-nb",
    "nn": "values-nn",
}
_ENTITY = re.compile(r"&(#x[0-9A-Fa-f]+|#\d+|amp|lt|gt|quot|apos);")
_IOS_PLACEHOLDER = re.compile(r"%(\d+\$)?@")
_TAG_LIKE = re.compile(r"</?([A-Za-z][A-Za-z0-9]*)\b")
_ANDROID_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_STRING_NAME = re.compile(
    r"""<string\b[^>]*?\bname\s*=\s*(['"])(.*?)\1""",
    re.IGNORECASE | re.DOTALL,
)
_XML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_VALUES_DIR = re.compile(r"^([a-z]{2,3})(?:-r([a-z0-9]+))?$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def escape_android_value(value: str) -> tuple[str, list[str]]:
    """Escape one string for ``strings.xml`` and collect risk notes.

    Plain text escapes ``'``, ``"``, ``&``, ``<``, ``>`` and real newlines.
    Text that contains HTML tags is wrapped in ``CDATA`` with the original
    characters left unchanged, so ``Html.fromHtml`` receives the tags.
    """

    warnings: list[str] = []
    tag_names = sorted(set(_TAG_LIKE.findall(value)))
    if tag_names:
        result = _wrap_cdata(_CONTROL.sub("", value))
        shown = ", ".join(f"<{name}>" for name in tag_names)
        warnings.append(f"含 HTML 标签 {shown}，已使用 CDATA，原文不转义")
        if not _is_well_formed(result):
            result = escape_android_text(value)
            warnings.append("CDATA 无法组成合法 XML，已改为转义 < >")
    else:
        result = escape_android_text(value)
        if not _is_well_formed(result):
            result = escape_android_text(_CONTROL.sub("", value))

    if _CONTROL.search(value):
        warnings.append("已移除 XML 不允许的控制字符")
    if _IOS_PLACEHOLDER.search(normalized):
        warnings.append("含 iOS 占位符 %@，Android 格式化时可能崩溃；工具不会把 %@ 改成 %s")
    return result, warnings


def escape_android_text(value: str) -> str:
    """Escape a plain text node. Existing ``\\n`` / ``\\'`` / ``\\"`` sequences are kept."""

    return _escape_resource_text(value, keep_markup=False)


def _escape_resource_text(value: str, *, keep_markup: bool) -> str:
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    output: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if _CONTROL.match(char):
            index += 1
            continue
        if char == "\\":
            nxt = text[index + 1] if index + 1 < length else ""
            if nxt in "ntr\\'\"u":
                output.append("\\")
                output.append(nxt)
                index += 2
                continue
            output.append("\\\\")
            index += 1
            continue
        if char == "&":
            entity = _ENTITY.match(text, index)
            if entity:
                output.append(entity.group(0))
                index = entity.end()
            else:
                output.append("&amp;")
                index += 1
            continue
        if char == "<":
            output.append(char if keep_markup else "&lt;")
        elif char == ">":
            output.append(char if keep_markup else "&gt;")
        elif char == "'":
            output.append("\\'")
        elif char == '"':
            output.append('\\"')
        elif char == "\n":
            output.append("\\n")
        elif char == "\t":
            output.append("\\t")
        else:
            output.append(char)
        index += 1
    return "".join(output)


def _wrap_cdata(body: str) -> str:
    # A literal ]]> inside the translation would close the section early.
    safe = body.replace("]]>", "]]]]><![CDATA[>")
    return f"<![CDATA[{safe}]]>"


def existing_android_keys(text: str) -> set[str]:
    """Keys already declared as ``<string name=\"...\">``, ignoring XML comments."""

    visible = _XML_COMMENT.sub("", text)
    return {name for _, name in _STRING_NAME.findall(visible)}


def normalize_res_dir(path: Path) -> tuple[Path, str | None]:
    if not path.exists():
        raise FileNotFoundError(f"Android 资源目录不存在: {path}")
    if not path.is_dir():
        raise NotADirectoryError(f"Android 资源目录不是文件夹: {path}")
    if path.name.lower().startswith("values"):
        parent = path.parent
        return parent, f"传入的是 {path.name}，已改用上级资源目录 {parent}"
    return path, None


def plan_android(entries: list[Entry], res_dir: Path, languages: list[str]) -> tuple[list[FilePlan], list[str]]:
    res_dir, notice = normalize_res_dir(res_dir)
    notices = [notice] if notice else []
    folders = _list_value_folders(res_dir)
    plans: list[FilePlan] = []
    for language in languages:
        plans.append(_plan_language(entries, res_dir, language, folders))
    return plans, notices


def apply_android(plan: FilePlan) -> int:
    """Append planned keys. Returns how many ``<string>`` nodes were written."""

    if plan.platform != "Android" or plan.status == "blocked" or plan.path is None or not plan.to_add:
        return 0
    if not plan.exists:
        content = _render_new_file(plan.to_add, plan.newline)
        save_text(plan.path, content, "utf-8")
        return len(plan.to_add)

    text, encoding, newline = load_text(plan.path)
    if "</resources>" not in text:
        raise ValueError(f"{plan.path} 中没有 </resources>，已拒绝写入")
    existing = existing_android_keys(text)
    adding = [item for item in plan.to_add if item.key not in existing]
    if not adding:
        return 0
    indent = _detect_indent(text)
    block = _render_entries(adding, indent, newline)
    closing = text.rfind("</resources>")
    prefix = text[:closing]
    suffix = text[closing:]
    if prefix and not prefix.endswith(("\n", "\r")):
        prefix += newline
    save_text(plan.path, prefix + block + suffix, encoding)
    return len(adding)


def _plan_language(
    entries: list[Entry],
    res_dir: Path,
    language: str,
    folders: list[tuple[Path, str, str | None]],
) -> FilePlan:
    path, exists, status, detail = _resolve_strings_file(res_dir, language, folders)
    plan = FilePlan(
        platform="Android",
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
        if "</resources>" not in text:
            plan.status = "blocked"
            plan.status_detail = "文件里没有 </resources>，为避免破坏 XML 已跳过该语言"
            return plan
        existing = existing_android_keys(text)

    added: set[str] = set()
    reported: set[tuple[str, str]] = set()
    empty_rows: dict[str, int] = {}

    def skip_once(key: str, row_number: int, reason: str, kind: str) -> None:
        if (kind, key) in reported:
            return
        reported.add((kind, key))
        plan.skipped.append(SkippedString(key, row_number, reason))

    for entry in entries:
        key = entry.android_key
        if not key:
            continue
        if not _ANDROID_KEY.fullmatch(key):
            skip_once(key, entry.row_number, "不是合法的 Android 资源名（仅允许字母、数字、下划线），已跳过", "invalid")
            continue
        if key in existing:
            skip_once(key, entry.row_number, "本地已存在，保持原样", "exists")
            continue
        if key in added:
            skip_once(key, entry.row_number, "表格内 AndroidKey 重复，已采用前面的非空文案", "duplicate")
            continue
        value = entry.values.get(language)
        if value is None:
            empty_rows.setdefault(key, entry.row_number)
            continue
        escaped, warnings = escape_android_value(value)
        if not _is_well_formed(escaped):
            plan.skipped.append(SkippedString(key, entry.row_number, "转义后仍不是合法 XML，已跳过"))
            continue
        added.add(key)
        empty_rows.pop(key, None)
        plan.to_add.append(
            PendingString(
                key=key,
                value=value,
                escaped=escaped,
                row_number=entry.row_number,
                warnings=warnings,
            )
        )
    for key, row_number in empty_rows.items():
        plan.skipped.append(SkippedString(key, row_number, "该语言列为空，已跳过"))
    return plan


def _resolve_strings_file(
    res_dir: Path,
    language: str,
    folders: list[tuple[Path, str, str | None]],
) -> tuple[Path | None, bool, str, str]:
    candidates = _ANDROID_MATCH.get(language, [language])
    regionless = [path for path, lang, region in folders if lang in candidates and region is None]
    # Prefer the qualifier order in candidates (values before values-en, values-sv before values-se).
    regionless.sort(key=lambda folder: _qualifier_rank(folder, candidates))
    existing_files = [folder / "strings.xml" for folder in regionless if (folder / "strings.xml").is_file()]
    if existing_files:
        chosen = existing_files[0]
        detail = ""
        if len(existing_files) > 1:
            names = ", ".join(path.parent.name for path in existing_files)
            detail = f"同时存在 {names}，只写入 {chosen.parent.name}/strings.xml"
        return chosen, True, "ready", detail
    if regionless:
        target = regionless[0] / "strings.xml"
        return target, False, "create", f"{regionless[0].name} 已存在但没有 strings.xml，将新建该文件"

    regional = [path for path, lang, region in folders if lang in candidates and region is not None]
    regional_files = [folder / "strings.xml" for folder in regional if (folder / "strings.xml").is_file()]
    if len(regional_files) == 1:
        return regional_files[0], True, "ready", f"未找到不带地区的目录，使用已有的 {regional_files[0].parent.name}"
    if len(regional) == 1 and not regional_files:
        target = regional[0] / "strings.xml"
        return target, False, "create", f"将新建 {target.parent.name}/strings.xml"
    if len(regional) > 1:
        names = ", ".join(path.name for path in regional)
        return None, False, "blocked", f"匹配到多个地区目录（{names}），无法判断该写入哪一个，已跳过"

    folder_name = _ANDROID_CREATE.get(language, f"values-{language}")
    target = res_dir / folder_name / "strings.xml"
    return target, False, "create", f"资源目录中没有 {language}，将新建 {folder_name}/strings.xml"


def _qualifier_rank(folder: Path, candidates: list[str]) -> tuple[int, int, str]:
    parsed = _parse_values_dir(folder.name)
    language = parsed[0] if parsed else folder.name
    try:
        rank = candidates.index(language)
    except ValueError:
        rank = len(candidates)
    bcp47_penalty = 1 if folder.name.lower().startswith("values-b+") else 0
    return rank, bcp47_penalty, folder.name.lower()


def _list_value_folders(res_dir: Path) -> list[tuple[Path, str, str | None]]:
    found: list[tuple[Path, str, str | None]] = []
    for child in sorted(res_dir.iterdir(), key=lambda item: item.name.lower()):
        if not child.is_dir():
            continue
        parsed = _parse_values_dir(child.name)
        if parsed is None:
            continue
        found.append((child, parsed[0], parsed[1]))
    return found


def _parse_values_dir(name: str) -> tuple[str, str | None] | None:
    if name.lower() == "values":
        return "", None
    if not name.lower().startswith("values-"):
        return None
    qualifier = name[7:].lower()
    if qualifier.startswith("b+"):
        parts = [part for part in qualifier[2:].split("+") if part]
        if not parts:
            return None
        region = "+".join(parts[1:]) or None
        return parts[0], region
    match = _VALUES_DIR.fullmatch(qualifier)
    if not match:
        return None
    return match.group(1), match.group(2)


def _is_well_formed(body: str) -> bool:
    try:
        ET.fromstring(f'<string name="k">{body}</string>')
    except ET.ParseError:
        return False
    return True


def _detect_indent(content: str) -> str:
    for line in content.splitlines():
        match = re.match(r"^([ \t]+)<string\b", line)
        if match:
            return match.group(1)
    return "    "


def _render_entries(entries: list[PendingString], indent: str, newline: str) -> str:
    lines = [f"{indent}<!-- i18n-sync appended -->"]
    for item in entries:
        lines.append(f'{indent}<string name="{item.key}">{item.escaped}</string>')
    return newline.join(lines) + newline


def _render_new_file(entries: list[PendingString], newline: str) -> str:
    body = _render_entries(entries, "    ", newline)
    return f'<?xml version="1.0" encoding="utf-8"?>{newline}<resources>{newline}{body}</resources>{newline}'
