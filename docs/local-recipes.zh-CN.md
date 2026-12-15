# 本地配方与构建

按 [README](../README.md) 准备 Python 环境。已有两份字体、只需要一个 Regular 时，直接用快捷命令。需要多种样式、带空格的字体族名、指定字符范围或保留许可材料时，使用 JSON 配方。两种方式都可以直接引用 Homebrew 管理的文件，无需下载缓存。

## 选择输入

- 输入须为带 `glyf` 轮廓的静态或可变 TrueType 单字体文件。TTC 和 OTC 字体集合即使只含一款字体也不支持。
- 西文字体须覆盖可打印 ASCII（U+0020 至 U+007E），且字宽相同并大于零。需要 Nerd 图标时，选择已含单列图标的西文字体，工具不会补充图标。
- 中文字体须在选定范围内提供字符。合成会提取字形并调整字宽，使用前请核对[修改权限](licenses-and-risks.zh-CN.md)。

## 快捷合成

`--latin`、`--cjk`、`--name` 须一起使用。路径相对于当前工作目录。`--name` 同时用作字体族名与 PostScript 前缀，以 ASCII 字母开头，只能包含 ASCII 字母、数字和连字符，最多 48 个字符。

```sh
.venv/bin/python scripts/fonts.py build \
  --latin "$HOME/Fonts/Latin.ttf" --cjk "$HOME/Fonts/CJK.ttf" \
  --name DeskMono --output "$HOME/font-builds/desk"
```

两款输入都须为直立常规体。可变字体的 `wght` 取 400，其他轴使用默认值。[默认字符范围](../scripts/recipes.py)内的重复码位优先使用中文输入。

## 编写 JSON 配方

将示例保存为 `~/font-recipes/personal.json`。把两个 `fonts` 路径改为实际文件路径。相对路径从 **JSON 所在目录** 解析，也支持绝对路径和 `~`。例如，`inputs/latin.ttf` 指向 `~/font-recipes/inputs/latin.ttf`。

```json
{
  "recipe": {
    "family": "Personal Local Mono",
    "postscript_prefix": "PersonalLocalMono",
    "latin": "latin-input",
    "cjk": "cjk-input",
    "cjk_ranges": [[11904, 40959], [65280, 65519]],
    "styles": {
      "Regular": {"latin": "Regular", "cjk": "Variable", "weight": 400}
    }
  },
  "sources": {
    "latin-input": {
      "fonts": {"Regular": "inputs/latin.ttf"}
    },
    "cjk-input": {
      "fonts": {"Variable": "inputs/cjk.ttf"}
    }
  }
}
```

`recipe.latin` 和 `recipe.cjk` 指向 `sources` 中的来源。`styles.Regular` 再从两个来源各选一个 `fonts` 条目。这里选择西文的 `Regular` 和中文的 `Variable`。条目名只是索引，实际可用的轴由文件决定。

```sh
.venv/bin/python scripts/fonts.py build --recipe-file ~/font-recipes/personal.json --dry-run
.venv/bin/python scripts/fonts.py build --recipe-file ~/font-recipes/personal.json
```

第二条命令生成 `~/font-builds/personal/PersonalLocalMono-Regular.ttf` 以及配套报告。要[安装并管理](font-management.zh-CN.md)这组字体，可执行 `python3 scripts/fonts.py install ~/font-builds/personal`，安装名为 `personal`。

### 配方字段

| 字段 | 含义 |
| --- | --- |
| `recipe.family` | 必填，输出字体族名，可含空格 |
| `recipe.postscript_prefix` | 必填，PostScript 名和文件名的前缀，格式同 `--name` |
| `recipe.latin`、`recipe.cjk` | 必填，分别引用西文、中文来源 |
| `recipe.cjk_ranges` | 必填，至少一个 Unicode 闭区间，起止码位用十进制整数。只选取中文字体实际覆盖的码位 |
| `recipe.conflict_priority` | 重复码位默认选 `cjk`，也可设为 `latin`。可打印 ASCII 必须保留在西文侧 |
| `recipe.styles` | 可选，按样式指定输入和轴值。省略时生成 Regular、Bold、Italic 和 BoldItalic |
| `recipe.output_license` | 可选，输出许可声明。省略时为 `NOASSERTION`，填写时须提供非空的 `id` 和 `notice`，`url` 可选 |
| 每个来源的 `fonts` | 必填，将输入名称映射到文件路径或带摘要的文件对象 |
| 每个来源的 `version`、`license`、`metadata` | 可选，按原值写入 `build.json` |
| 每个来源的 `license_files` | 可选，许可材料列表。列出的文件须存在且非空，不能是字体或压缩包 |

### 样式与可变轴

每个样式的 `latin` 默认按样式名选文件。`cjk` 默认先选 `fonts.Variable`，没有这个键时按样式名选。`weight` 取 1 到 1000 的整数，常规和斜体默认为 400，粗体和粗斜体默认为 700。样式名称不会把常规轮廓自动加粗或倾斜。

要用两款可变字体生成两个字重，在每个来源的 `fonts` 中用 `Variable` 指向相应文件，再将以下片段中的 `styles` 合入 `recipe`。两款字体的 `wght` 轴都要覆盖 400 和 700。

```json
{
  "styles": {
    "Regular": {"latin": "Variable", "cjk": "Variable", "weight": 400},
    "Bold": {"latin": "Variable", "cjk": "Variable", "weight": 700}
  }
}
```

`weight` 写入输出字体的 `OS/2.usWeightClass`，也作为两个输入的默认 `wght`。可在样式中用 `latin_axes` 或 `cjk_axes` 单独覆盖轴值。例如 `weight` 为 400 且 `latin_axes` 为 `{"wght": 500}` 时，西文使用 500 的轮廓，输出字重仍标记为 400。其他轴取字体默认值。静态输入不能指定轴坐标，输出始终是静态字体。

### 固定输入版本

`fonts` 中的路径或 `license_files` 中的列表项可以换成文件对象。以下片段仅适用于[来源清单](../catalog/sources.json)指定的 Noto Sans SC 原件。

```json
{"file": "inputs/cjk.ttf", "sha256": "a3041811a78c361b1de50f953c805e0244951c21c5bd412f7232ef0d899af0da"}
```

省略 `sha256` 时工具会计算实际摘要。填写时须使用与文件匹配的 64 位十六进制字符串，大小写均可，不接受 `null` 或空串。

## 预检与输出

三种入口只能选一种。`--dry-run` 使用临时快照，检查输入、摘要、许可材料、轴值、西文等宽和中文选区，列出每个样式和目标目录。预检不合并字形，也不创建输出目录。正式构建仍需验证合并结果。

| 入口 | 默认输出目录 |
| --- | --- |
| 快捷合成 | `~/font-builds/名称-UTC时间-随机后缀/`，预检和正式构建的路径会不同 |
| 本地 JSON 配方 | `~/font-builds/配方文件名去掉扩展名/` |
| 内置配方 | `~/font-builds/配方名/` |

可在预检和正式构建中使用相同的 `--output` 固定路径。所有样式通过验证后，工具才将 TTF、`build.json`、`NOTICE.txt` 和 `licenses/` 一起写入目标目录。报告包含文件摘要、字符数量、排版特性和[许可记录](licenses-and-risks.zh-CN.md)。

构建会核对字符覆盖、西文 GSUB / GPOS 特性标签、ASCII 和西文私用区图标的单列宽度及轮廓。中文选区的汉字占两列，半角形式占一列，非间距和包围标记（`Mn`、`Me`）为零宽。工具还检查 `ccmp`、`locl` 的单字形替换，以及基字与零宽标记形成的连字。请在目标应用中确认连字、组合字符和上下边缘是否显示正常。

## 常见问题

| 情况 | 处理方式 |
| --- | --- |
| 找不到 fontTools | 使用安装了 [requirements.txt](../requirements.txt) 的同一个 Python 解释器执行 `build` |
| 输入不存在或摘要不符 | 核对路径基准、版本和 SHA-256。若建立快照时文件发生变化，等更新结束后重试 |
| 不是常规字重的直立字体 | 换用 Regular 输入，或用 JSON 指定对应样式和轴值 |
| 中文选区为空 | 核对 `cjk_ranges`，并检查 `latin` 优先规则是否排除了全部选中码位 |
| 输出已存在、是符号链接或指向仓库内 | 用 `--output` 指定仓库外尚不存在的新目录，不要先创建该目录 |
| 内置缓存缺失、摘要不符或更新中断 | 按[缓存恢复说明](../CONTRIBUTING.md#缓存与恢复)对同一来源重新运行 `download` |
