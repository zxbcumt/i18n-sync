"""Tests for append-only Android / iOS translation sync."""

from __future__ import annotations

import csv
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from i18n_sync.android_writer import (  # noqa: E402
    escape_android_value,
    existing_android_keys,
    plan_android,
)
from i18n_sync.cli import main  # noqa: E402
from i18n_sync.ios_writer import escape_ios_value, existing_ios_keys  # noqa: E402
from i18n_sync.reader import read_csv  # noqa: E402


def write_csv(path: Path, rows: list[list[str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerows(rows)


class EscapeTests(unittest.TestCase):
    def test_android_plain_text_escapes(self) -> None:
        escaped, warnings = escape_android_value("It's a \"deal\" & more\nnext")
        self.assertEqual(escaped, "It\\'s a \\\"deal\\\" &amp; more\\nnext")
        self.assertEqual(warnings, [])

    def test_android_keeps_existing_backslash_n(self) -> None:
        escaped, _ = escape_android_value("line1\\nline2")
        self.assertEqual(escaped, "line1\\nline2")

    def test_android_escapes_unknown_backslash(self) -> None:
        escaped, _ = escape_android_value("a\\b")
        self.assertEqual(escaped, "a\\\\b")

    def test_android_does_not_double_escape_entities(self) -> None:
        escaped, _ = escape_android_value("Terms &amp; Conditions")
        self.assertEqual(escaped, "Terms &amp; Conditions")

    def test_android_comparison_is_not_html(self) -> None:
        escaped, warnings = escape_android_value("a < b and c > d")
        self.assertEqual(escaped, "a &lt; b and c &gt; d")
        self.assertEqual(warnings, [])

    def test_android_wraps_html_in_cdata(self) -> None:
        font, warnings = escape_android_value(
            "Please include <font color=#FF7176>all suit items</font> in the package."
        )
        self.assertEqual(
            font,
            "<![CDATA[Please include <font color=#FF7176>all suit items</font> in the package.]]>",
        )
        self.assertTrue(any("CDATA" in item and "<font>" in item for item in warnings))
        ET.fromstring(f"<string name='k'>{font}</string>")

        anchor, _ = escape_android_value("<a href='/orderSwatch'>Order swatches</a> to feel")
        self.assertEqual(
            anchor,
            "<![CDATA[<a href='/orderSwatch'>Order swatches</a> to feel]]>",
        )

        broken_quotes, _ = escape_android_value('<a href=\\"https\\">check</a>')
        self.assertEqual(broken_quotes, '<![CDATA[<a href=\\"https\\">check</a>]]>')

        breaks, _ = escape_android_value("closed.<br><br>Our policy")
        self.assertEqual(breaks, "<![CDATA[closed.<br><br>Our policy]]>")

        ampersand, _ = escape_android_value("See <a href='x'>A & B</a>")
        self.assertIn("A & B", ampersand)
        self.assertNotIn("&amp;", ampersand)
        self.assertTrue(ampersand.startswith("<![CDATA["))

    def test_android_keeps_closed_bold_and_escapes_apostrophe(self) -> None:
        raw = (
            "Give your BFFs <b>12% off</b> their first order, and you'll get "
            "<b>12% off</b>."
        )
        escaped, warnings = escape_android_value(raw)
        self.assertTrue(escaped.startswith("<![CDATA["))
        self.assertIn("<b>12% off</b>", escaped)
        self.assertIn("you'll", escaped)
        self.assertNotIn("you\\'ll", escaped)
        self.assertTrue(any("CDATA" in item for item in warnings))
        ET.fromstring(f"<string name='k'>{escaped}</string>")

    def test_android_keeps_unclosed_tags_inside_cdata(self) -> None:
        escaped, warnings = escape_android_value("from <a> and a <b> discount")
        self.assertEqual(escaped, "<![CDATA[from <a> and a <b> discount]]>")
        self.assertTrue(any("CDATA" in item for item in warnings))
        ET.fromstring(f"<string name='k'>{escaped}</string>")

    def test_android_warns_on_ios_placeholder_without_rewriting_it(self) -> None:
        escaped, warnings = escape_android_value("Save %1$@")
        self.assertIn("%1$@", escaped)
        self.assertTrue(any("%@" in item for item in warnings))

    def test_ios_escapes_quote_backslash_and_newline_only(self) -> None:
        self.assertEqual(escape_ios_value('say "hi" \\ path'), 'say \\"hi\\" \\\\ path')
        self.assertEqual(escape_ios_value("line1\nline2"), "line1\\nline2")
        self.assertEqual(escape_ios_value("line1\\nline2"), "line1\\nline2")
        self.assertEqual(escape_ios_value("it's <b>ok</b> & fine"), "it's <b>ok</b> & fine")


class ReaderTests(unittest.TestCase):
    def test_start_row_is_logical_and_inclusive(self) -> None:
        path = ROOT / "tests" / "_start_row_fixture.csv"
        try:
            write_csv(
                path,
                [
                    ["AndroidKey", "en", "de", "iOSKey"],
                    ["old_key", "old", "alt", "OldKey"],
                    ["multi", "line1\nline2", "x", "Multi"],
                    ["new_key", "world", "", "NewKey"],
                ],
            )
            result = read_csv(path, 4)
        finally:
            path.unlink(missing_ok=True)
        self.assertEqual([entry.android_key for entry in result.entries], ["new_key"])
        self.assertEqual(result.entries[0].row_number, 4)
        self.assertEqual(result.entries[0].empty_languages, ["de"])
        self.assertNotIn("de", result.entries[0].values)

    def test_strips_wrapping_quotes_and_skips_nan(self) -> None:
        path = ROOT / "tests" / "_quote_fixture.csv"
        write_csv(
            path,
            [
                ["AndroidKey", "en", "de", "iOSKey"],
                ["", "Hello", "NaN", '"adyen.blik.code"'],
            ],
        )
        try:
            result = read_csv(path, 2)
        finally:
            path.unlink(missing_ok=True)
        entry = result.entries[0]
        self.assertEqual(entry.android_key, "")
        self.assertEqual(entry.ios_key, "adyen.blik.code")
        self.assertEqual(entry.values, {"en": "Hello"})
        self.assertIn("de", entry.empty_languages)

    def test_blank_sheet_past_start_row_has_no_entries(self) -> None:
        path = ROOT / "tests" / "_empty_fixture.csv"
        write_csv(path, [["AndroidKey", "en", "iOSKey"], ["old", "x", "Old"]])
        try:
            result = read_csv(path, 5)
        finally:
            path.unlink(missing_ok=True)
        self.assertEqual(result.entries, [])
        self.assertLess(result.total_rows, result.start_row)


class SyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = ROOT / "tests" / "_workspace"
        if self.root.exists():
            _remove_tree(self.root)
        self.root.mkdir(parents=True)
        self.csv_path = self.root / "translations.csv"
        self.res = self.root / "res"
        self.ios = self.root / "ios"
        (self.res / "values").mkdir(parents=True)
        (self.res / "values-de").mkdir()
        (self.ios / "en.lproj").mkdir(parents=True)
        (self.ios / "de.lproj").mkdir()
        self.en_xml = self.res / "values" / "strings.xml"
        self.de_xml = self.res / "values-de" / "strings.xml"
        self.en_xml.write_text(
            "\n".join(
                [
                    '<?xml version="1.0" encoding="utf-8"?>',
                    "<resources>",
                    "    <!-- <string name=\"from_comment\">hidden</string> -->",
                    '    <string name="old_key">KEEP_EXACT</string>',
                    "</resources>",
                    "",
                ]
            ),
            encoding="utf-8",
            newline="\n",
        )
        self.de_xml.write_text(
            '<?xml version="1.0" encoding="utf-8"?>\n<resources>\n    <string name="old_key">ALT_EXACT</string>\n</resources>\n',
            encoding="utf-8",
            newline="\n",
        )
        (self.ios / "en.lproj" / "Translate.strings").write_text(
            '/* "Fake" = "no"; */\n// "AlsoFake" = "no";\n"OldKey" = "KEEP_EXACT";\n',
            encoding="utf-8",
            newline="\n",
        )
        (self.ios / "de.lproj" / "Translate.strings").write_text(
            '"OldKey" = "ALT_EXACT";\n',
            encoding="utf-8",
            newline="\n",
        )
        write_csv(
            self.csv_path,
            [
                ["AndroidKey", "en", "de", "iOSKey"],
                ["old_key", "changed", "changed", "OldKey"],
                ["only_android", "Hello", "Hallo", ""],
                ["", "World", "NaN", '"Only.Ios"'],
                ["both_key", "Both", "", "BothKey"],
                ["bad-key", "Nope", "Nein", "BadKey"],
                ["new_key", "it's & \"go\"\nnext", "Neu", "NewKey"],
            ],
        )

    def tearDown(self) -> None:
        _remove_tree(self.root)

    def test_existing_key_parsers_ignore_comments(self) -> None:
        self.assertEqual(existing_android_keys(self.en_xml.read_text(encoding="utf-8")), {"old_key"})
        ios_text = (self.ios / "en.lproj" / "Translate.strings").read_text(encoding="utf-8")
        self.assertEqual(existing_ios_keys(ios_text), {"OldKey"})

    def test_dry_run_does_not_touch_files(self) -> None:
        before = {
            path: path.read_bytes()
            for path in (self.en_xml, self.de_xml, self.ios / "en.lproj" / "Translate.strings")
        }
        code = main(
            [
                "--csv",
                str(self.csv_path),
                "--start-row",
                "3",
                "--android-res-dir",
                str(self.res),
                "--ios-dir",
                str(self.ios),
            ]
        )
        self.assertEqual(code, 0)
        for path, payload in before.items():
            self.assertEqual(path.read_bytes(), payload)

    def test_apply_appends_without_changing_history(self) -> None:
        original_xml = self.en_xml.read_text(encoding="utf-8")
        original_ios = (self.ios / "en.lproj" / "Translate.strings").read_text(encoding="utf-8")
        prefix = original_xml[: original_xml.rfind("</resources>")]
        code = main(
            [
                "--csv",
                str(self.csv_path),
                "--start-row",
                "3",
                "--android-res-dir",
                str(self.res),
                "--ios-dir",
                str(self.ios),
                "--apply",
            ]
        )
        self.assertEqual(code, 0)
        updated_xml = self.en_xml.read_text(encoding="utf-8")
        updated_ios = (self.ios / "en.lproj" / "Translate.strings").read_text(encoding="utf-8")
        self.assertTrue(updated_xml.startswith(prefix))
        self.assertIn('name="old_key">KEEP_EXACT<', updated_xml)
        self.assertIn('name="only_android">Hello<', updated_xml)
        self.assertIn('name="both_key">Both<', updated_xml)
        self.assertIn('name="new_key">it\\\'s &amp; \\"go\\"\\nnext<', updated_xml)
        self.assertNotIn('name="bad-key"', updated_xml)
        self.assertNotIn("changed", updated_xml)
        self.assertTrue(updated_ios.startswith(original_ios))
        self.assertIn('Only.Ios = "World";', updated_ios)
        self.assertIn('NewKey = "it\'s & \\"go\\"\\nnext";', updated_ios)
        self.assertNotIn('"Only.Ios"', updated_ios)
        self.assertNotIn('"NewKey"', updated_ios)
        self.assertNotIn('"OldKey" = "changed"', updated_ios)
        de_xml = self.de_xml.read_text(encoding="utf-8")
        self.assertIn('name="only_android">Hallo<', de_xml)
        self.assertNotIn('name="both_key"', de_xml)
        self.assertIn("ALT_EXACT", de_xml)
        de_ios = (self.ios / "de.lproj" / "Translate.strings").read_text(encoding="utf-8")
        self.assertNotIn("Only.Ios", de_ios)
        self.assertIn('NewKey = "Neu";', de_ios)

        snapshot = updated_xml
        again = main(
            [
                "--csv",
                str(self.csv_path),
                "--start-row",
                "3",
                "--android-res-dir",
                str(self.res),
                "--ios-dir",
                str(self.ios),
                "--apply",
            ]
        )
        self.assertEqual(again, 0)
        self.assertEqual(self.en_xml.read_text(encoding="utf-8"), snapshot)

    def test_rows_before_start_are_not_imported(self) -> None:
        bare = self.root / "bare-res"
        (bare / "values").mkdir(parents=True)
        (bare / "values" / "strings.xml").write_text(
            "<resources>\n</resources>\n",
            encoding="utf-8",
        )
        code = main(
            [
                "--csv",
                str(self.csv_path),
                "--start-row",
                "7",
                "--android-res-dir",
                str(bare),
                "--apply",
            ]
        )
        self.assertEqual(code, 0)
        text = (bare / "values" / "strings.xml").read_text(encoding="utf-8")
        self.assertIn('name="new_key"', text)
        self.assertNotIn("old_key", text)
        self.assertNotIn("only_android", text)

    def test_start_past_end_exits_without_writing(self) -> None:
        before = self.en_xml.read_bytes()
        code = main(
            [
                "--csv",
                str(self.csv_path),
                "--start-row",
                "50",
                "--android-res-dir",
                str(self.res),
                "--apply",
            ]
        )
        self.assertEqual(code, 0)
        self.assertEqual(self.en_xml.read_bytes(), before)

    def test_missing_locale_is_created_on_apply_only(self) -> None:
        fresh = self.root / "fresh-ios"
        fresh.mkdir()
        code = main(
            [
                "--csv",
                str(self.csv_path),
                "--start-row",
                "7",
                "--langs",
                "en",
                "--ios-dir",
                str(fresh),
            ]
        )
        self.assertEqual(code, 0)
        self.assertFalse((fresh / "en.lproj").exists())
        code = main(
            [
                "--csv",
                str(self.csv_path),
                "--start-row",
                "7",
                "--langs",
                "en",
                "--ios-dir",
                str(fresh),
                "--apply",
            ]
        )
        self.assertEqual(code, 0)
        created = fresh / "en.lproj" / "Translate.strings"
        self.assertTrue(created.is_file())
        text = created.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("/* i18n-sync appended */"))
        self.assertIn('NewKey = "', text)

    def test_swedish_uses_existing_values_se(self) -> None:
        res = self.root / "se-res"
        (res / "values-se").mkdir(parents=True)
        target = res / "values-se" / "strings.xml"
        target.write_text("<resources>\n</resources>\n", encoding="utf-8")
        write_csv(
            self.csv_path,
            [
                ["AndroidKey", "se", "iOSKey"],
                ["ship_tip", "Hej", "ShipTip"],
            ],
        )
        plans, _ = plan_android(read_csv(self.csv_path, 2).entries, res, ["se"])
        self.assertEqual(plans[0].path, target)
        self.assertEqual(plans[0].status, "ready")

    def test_ambiguous_regional_folders_are_not_written(self) -> None:
        res = self.root / "pt-res"
        for name in ("values-pt-rBR", "values-pt-rPT"):
            folder = res / name
            folder.mkdir(parents=True)
            (folder / "strings.xml").write_text("<resources>\n</resources>\n", encoding="utf-8")
        write_csv(
            self.csv_path,
            [
                ["AndroidKey", "pt", "iOSKey"],
                ["hello_pt", "Olá", "HelloPt"],
            ],
        )
        before = {path: path.read_bytes() for path in res.glob("values-*/strings.xml")}
        code = main(
            [
                "--csv",
                str(self.csv_path),
                "--start-row",
                "2",
                "--android-res-dir",
                str(res),
                "--apply",
            ]
        )
        self.assertEqual(code, 0)
        after = {path: path.read_bytes() for path in res.glob("values-*/strings.xml")}
        self.assertEqual(before, after)

    def test_infoplist_only_folder_is_not_used(self) -> None:
        ios = self.root / "plist-ios"
        folder = ios / "en.lproj"
        folder.mkdir(parents=True)
        plist = folder / "InfoPlist.strings"
        plist.write_text('"CFBundleName" = "App";\n', encoding="utf-8")
        before = plist.read_bytes()
        code = main(
            [
                "--csv",
                str(self.csv_path),
                "--start-row",
                "7",
                "--langs",
                "en",
                "--ios-dir",
                str(ios),
                "--apply",
            ]
        )
        self.assertEqual(code, 0)
        self.assertEqual(plist.read_bytes(), before)
        created = (folder / "Translate.strings").read_text(encoding="utf-8")
        self.assertIn('NewKey = "', created)


class RealCsvTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        matches = [path for path in ROOT.glob("*.csv")]
        cls.csv_path = matches[0] if matches else None

    def test_start_row_1770_and_past_the_end(self) -> None:
        if self.csv_path is None:
            self.skipTest("workspace csv is not present")
        included = read_csv(self.csv_path, 1770)
        self.assertGreaterEqual(included.total_rows, 1770)
        self.assertGreaterEqual(len(included.entries), 1)
        self.assertEqual(included.entries[0].android_key, "select_size")
        self.assertEqual(included.entries[0].ios_key, "SelectSize")
        self.assertGreaterEqual(len(included.languages), 10)

        code = main(["--csv", str(self.csv_path), "--start-row", str(included.total_rows + 1)])
        self.assertEqual(code, 0)

    def test_every_real_cell_escapes_to_well_formed_xml(self) -> None:
        if self.csv_path is None:
            self.skipTest("workspace csv is not present")
        result = read_csv(self.csv_path, 2)
        problems: list[str] = []
        for entry in result.entries:
            for language, value in entry.values.items():
                escaped, _ = escape_android_value(value)
                ios_escaped = escape_ios_value(value)
                if "\n" in ios_escaped:
                    problems.append(f"row {entry.row_number} {language} still has a raw newline")
                if "\n" in escaped and not escaped.startswith("<![CDATA["):
                    problems.append(f"row {entry.row_number} {language} still has a raw newline")
                try:
                    ET.fromstring(f"<string name='k'>{escaped}</string>")
                except ET.ParseError as exc:
                    problems.append(f"row {entry.row_number} {language}: {exc}; {escaped[:120]!r}")
        self.assertEqual(problems, [])


def _remove_tree(path: Path) -> None:
    if not path.exists():
        return
    for child in sorted(path.rglob("*"), reverse=True):
        if child.is_file():
            child.unlink()
        else:
            child.rmdir()
    path.rmdir()


if __name__ == "__main__":
    unittest.main()
