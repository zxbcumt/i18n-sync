"""Command line entry for the incremental translation sync."""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from i18n_sync import __version__
from i18n_sync.android_writer import apply_android, plan_android
from i18n_sync.ios_writer import apply_ios, plan_ios
from i18n_sync.models import FilePlan, ReadResult
from i18n_sync.reader import read_csv


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="i18n-sync",
        description=(
            "把翻译 CSV 里从指定行开始的新词条，增量追加到 Android strings.xml 和 iOS .strings。"
            "默认只做 dry-run，传入 --apply 才写入。已有 key 不会被修改或删除。"
        ),
    )
    parser.add_argument("--csv", required=True, help="翻译 CSV 路径")
    parser.add_argument(
        "--start-row",
        type=int,
        default=1770,
        help="从这一行开始处理（含该行，表头是第 1 行）。默认 1770",
    )
    parser.add_argument("--android-res-dir", help="Android res 目录，例如 app/src/main/res。传入才同步 Android")
    parser.add_argument("--ios-dir", help="iOS .lproj 所在目录。传入才同步 iOS")
    parser.add_argument("--langs", help="只同步这些语言列，逗号分隔，例如 en,de,fr。默认自动识别")
    parser.add_argument("--apply", action="store_true", help="真正写入文件。不传则只打印 dry-run 报告")
    parser.add_argument("--version", action="version", version=f"i18n-sync {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = build_parser().parse_args(argv)
    languages = _parse_langs(args.langs)
    try:
        result = read_csv(Path(args.csv).expanduser(), args.start_row, languages)
    except (FileNotFoundError, UnicodeError, ValueError, csv.Error) as exc:
        print(f"读取 CSV 失败: {exc}", file=sys.stderr)
        return 1

    if not result.entries:
        print(_empty_message(result))
        print("未修改任何历史词条文件。")
        return 0

    plans: list[FilePlan] = []
    notices = list(result.notices)
    try:
        if args.android_res_dir:
            android_plans, android_notices = plan_android(
                result.entries, Path(args.android_res_dir).expanduser(), result.languages
            )
            plans.extend(android_plans)
            notices.extend(android_notices)
        if args.ios_dir:
            ios_plans, ios_notices = plan_ios(
                result.entries, Path(args.ios_dir).expanduser(), result.languages
            )
            plans.extend(ios_plans)
            notices.extend(ios_notices)
    except (FileNotFoundError, NotADirectoryError, UnicodeError, ValueError) as exc:
        print(f"读取本地字符串文件失败: {exc}", file=sys.stderr)
        return 1

    print(_render_report(result, plans, notices, apply=args.apply, has_target=bool(plans)))
    if not plans:
        print("未传入 --android-res-dir 或 --ios-dir，只预览了表格，没有写入。")
        return 0
    if not args.apply:
        print("当前是 dry-run，没有写入文件。确认报告后，在同一条命令末尾加上 --apply。")
        return 0

    written_android = 0
    written_ios = 0
    try:
        for plan in plans:
            if plan.platform == "Android":
                written_android += apply_android(plan)
            else:
                written_ios += apply_ios(plan)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"写入失败，已停止: {exc}", file=sys.stderr)
        return 1

    print(f"写入完成: Android {written_android} 条，iOS {written_ios} 条。已有 key 未改动。")
    return 0


def _parse_langs(raw: str | None) -> list[str] | None:
    if not raw:
        return None
    names = [part.strip() for part in raw.split(",") if part.strip()]
    return names or None


def _empty_message(result: ReadResult) -> str:
    if result.total_rows < result.start_row:
        return (
            f"从第 {result.start_row} 行开始没有新词条："
            f"表格一共 {result.total_rows} 行（含表头），还没有到达起始行。"
        )
    return (
        f"从第 {result.start_row} 行到第 {result.total_rows} 行没有新词条："
        f"这些行的 AndroidKey 和 iOSKey 都是空的（空行 {result.blank_rows} 行）。"
    )


def _render_report(
    result: ReadResult,
    plans: list[FilePlan],
    notices: list[str],
    *,
    apply: bool,
    has_target: bool,
) -> str:
    android_entries = sum(1 for entry in result.entries if entry.android_key)
    ios_entries = sum(1 for entry in result.entries if entry.ios_key)
    mode = "apply（将写入）" if apply and has_target else "dry-run（不写入）"
    lines = [
        f"i18n-sync {mode}",
        f"CSV 编码: {result.encoding}；表头为第 1 行；处理第 {result.start_row} 行到第 {result.total_rows} 行",
        f"范围内 {result.rows_in_range} 行，有效词条 {len(result.entries)} 行"
        f"（含 AndroidKey {android_entries}，含 iOSKey {ios_entries}，空 key 行 {result.blank_rows}）",
        "语言列: " + (", ".join(result.languages) if result.languages else "（无）"),
    ]
    for notice in notices:
        lines.append(f"提示: {notice}")
    if not has_target:
        lines.append("")
        lines.append("词条预览:")
        for entry in result.entries:
            android = entry.android_key or "—"
            ios = entry.ios_key or "—"
            filled = ",".join(entry.values) or "无文案"
            lines.append(f"  [{entry.row_number}] Android={android}  iOS={ios}  有值语言: {filled}")
        return "\n".join(lines)

    lines.append("")
    for plan in plans:
        lines.extend(_render_plan(plan))
        lines.append("")

    add_android = sum(len(plan.to_add) for plan in plans if plan.platform == "Android" and plan.status != "blocked")
    add_ios = sum(len(plan.to_add) for plan in plans if plan.platform == "iOS" and plan.status != "blocked")
    skip_existing = sum(1 for plan in plans for item in plan.skipped if "已存在" in item.reason)
    skip_empty = sum(1 for plan in plans for item in plan.skipped if "为空" in item.reason)
    blocked = [plan for plan in plans if plan.status == "blocked"]
    lines.append(
        f"合计: Android 将新增 {add_android} 条，iOS 将新增 {add_ios} 条；"
        f"已存在跳过 {skip_existing} 条，空值跳过 {skip_empty} 条。"
    )
    if blocked:
        lines.append("以下语言没有写入目标，已整段跳过: " + ", ".join(f"{item.platform}/{item.language}" for item in blocked))
    return "\n".join(lines)


def _render_plan(plan: FilePlan) -> list[str]:
    location = str(plan.path) if plan.path is not None else "（无目标文件）"
    if plan.status == "blocked":
        state = "已跳过"
    elif plan.status == "create":
        state = "将新建"
    else:
        state = f"已存在 {plan.encoding}"
    lines = [f"## {plan.platform} / {plan.language}  {state}", f"   {location}"]
    if plan.status_detail:
        lines.append(f"   提示: {plan.status_detail}")
    if plan.status == "blocked":
        return lines
    if not plan.to_add:
        lines.append("   没有要新增的 key")
    for item in plan.to_add:
        lines.append(f"   + [{item.row_number}] {item.key}")
        lines.append(f"     {_one_line(item.escaped)}")
        for warning in item.warnings:
            lines.append(f"     ! {warning}")
    if plan.skipped:
        lines.append("   跳过:")
        for item in plan.skipped:
            label = item.key or "（空 key）"
            lines.append(f"   ~ [{item.row_number}] {label}  {item.reason}")
    return lines


def _one_line(value: str) -> str:
    return value.replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n")


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            continue


if __name__ == "__main__":
    raise SystemExit(main())
