# i18n-sync

独立于 Android / iOS 业务仓库的双端多语言增量同步工具。翻译表放在这个仓库（或任意路径）里，在两台电脑上分别克隆本工具，再把各自工程的资源目录传进去。

默认是 **dry-run**：只打印将要追加的词条和风险，不改文件。命令末尾加上 `--apply` 才会写入。

已有 key **只跳过、不修改、不删除**。某一端的 key 为空就跳过这一端；某个语言列为空或 `NaN` 就跳过该语言，不会把已有文案覆盖成空。

## 环境

- Python 3.9 及以上
- 只用标准库，不需要 `pip install`

在工具仓库根目录执行：

```powershell
python sync.py --help
```

## 表格约定

- 第 1 行是表头，必须有 `AndroidKey` 和 `iOSKey`。其余非空列且不是 `Unnamed:*` 的，都当作语言列（如 `en,de,fr,es,se,no,...`）。
- `--start-row` 按表格逻辑行计算，**包含这一行**。单元格里的换行仍算同一行，不会把一行拆成多行。
- 同一行里 `AndroidKey` 和 `iOSKey` 各自独立：谁有值就同步谁。
- 会去掉 key 首尾空白，以及 `iOSKey` 外面多包的一层双引号（例如 `"adyen.blik.code"`）。
- 从起始行开始如果没有有效 key，程序会说明原因并直接退出，不会打开或改写历史字符串文件。

当前这份 `APP 小语言翻译.xlsx - 语言包补充.csv` 一共 1770 行（含表头），最后一行是 `select_size` / `SelectSize`。默认 `--start-row 1770` 会把这一行算进去。如果它已经进过工程，下一次请改成 `--start-row 1771`。

## Android 电脑

先预览：

```powershell
python sync.py `
  --csv "C:\path\to\APP 小语言翻译.xlsx - 语言包补充.csv" `
  --start-row 1770 `
  --android-res-dir "C:\work\android-app\app\src\main\res"
```

确认报告后再写入：

```powershell
python sync.py `
  --csv "C:\path\to\APP 小语言翻译.xlsx - 语言包补充.csv" `
  --start-row 1770 `
  --android-res-dir "C:\work\android-app\app\src\main\res" `
  --apply
```

`--android-res-dir` 指到 `res` 目录（里面是 `values`、`values-de` 这些文件夹）。英文写入已有的 `values/strings.xml`；如果同时还有 `values-en/strings.xml`，报告会提示只写了默认的 `values`。瑞典语优先找 `values-sv`，其次 `values-se`。挪威语优先 `values-nb`，其次 `values-no`。找不到任何目录时，dry-run 会写明将要新建的路径（例如 `values-sv/strings.xml`），`--apply` 才会创建。

新 key 插在 `</resources>` 前面，原有内容原样保留。普通文案会转义 `&`、`<`、`>`、`'`（写成 `\'`）、`"`（写成 `\"`）和真实换行（写成 `\n`）。含 `<b>`、`<font>`、`<a>`、`<br>`、`<span>` 等标签的文案会整段包进 `<![CDATA[...]]>`，标签按原文保留，方便现有代码用 `Html.fromHtml(getString(...))` 显示，并在报告里提醒。

工具**不会**把 iOS 的 `%@` 改成 Android 的 `%s`。报告里会标出这类占位符。

## iOS 电脑

先预览：

```bash
python3 sync.py \
  --csv "/Users/me/translations/APP 小语言翻译.xlsx - 语言包补充.csv" \
  --start-row 1770 \
  --ios-dir "/Users/me/ios-app/MyApp/Resources"
```

确认后再写入：

```bash
python3 sync.py \
  --csv "/Users/me/translations/APP 小语言翻译.xlsx - 语言包补充.csv" \
  --start-row 1770 \
  --ios-dir "/Users/me/ios-app/MyApp/Resources" \
  --apply
```

`--ios-dir` 指到放着 `en.lproj`、`de.lproj` 的那一层。每个语言只读写该目录下的 `Translate.strings`，不会改 `Localizable.strings` 或 `InfoPlist.strings`。目录里还没有 `Translate.strings` 时，dry-run 会标明将新建，`--apply` 才会创建。瑞典语优先 `sv.lproj`，其次 `se.lproj`；挪威语优先 `nb.lproj`，其次 `no.lproj`。

追加格式：

```text
"key" = "value";
```

文件使用 UTF-8（已有文件如果是 UTF-16，会按原编码追加，避免整份重写）。`\`、`"` 和真实换行会转义；`'`、`&`、`<`、`>` 保持原样。

## 只同步部分语言，或两端一起跑

```powershell
python sync.py `
  --csv "C:\path\to\translations.csv" `
  --start-row 1770 `
  --langs en,de,fr `
  --android-res-dir "C:\work\android-app\app\src\main\res" `
  --ios-dir "C:\work\ios-app\Resources"
```

两端目录都传时，同一行会按各自的 key 分别追加。只想跑一端时，不要传另一端的目录。

## 报告里会看到什么

- `+`：将要追加的 key 和转义后的文案
- `~`：跳过。包括本地已存在、该语言为空、key 不合法、表格里重复
- `!`：风险。包括包进 CDATA 的 HTML 标签、Android 文案里的 `%@`
- 多个地区目录对不上（例如同时有 `values-pt-rBR` 和 `values-pt-rPT`，又没有 `values-pt`）时，该语言整段跳过

第二次对同一批行执行 `--apply` 时，这些 key 已经存在，会全部跳过，文件不再变动。

## 目录

```text
sync.py                      不安装也能直接运行
src/i18n_sync/reader.py      读 CSV，按起始行过滤
src/i18n_sync/android_writer.py
src/i18n_sync/ios_writer.py
src/i18n_sync/cli.py
tests/test_sync.py
```

也可以把 `src` 加到 `PYTHONPATH` 后执行 `python -m i18n_sync ...`。参数与 `python sync.py` 相同。

## 自测

```powershell
python tests\test_sync.py
```
