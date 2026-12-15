# Font Workbench

将西文等宽字体与中文字体合成静态 TTF，适用于终端和编辑器。也可以单独下载指定版本的原版字体。

已有 Homebrew 管理的字体时，直接使用本地文件。Font Workbench 不安装字体、不改应用设置，也不上传文件。合成前请确认两款字体的[许可允许修改](docs/licenses-and-risks.zh-CN.md)。

## 准备环境

在 macOS 或 Linux 上使用 Python 3.11 及以上版本。在仓库根目录运行后续命令。

```sh
git clone https://github.com/arcangelw/font-workbench.git
cd font-workbench
python3 scripts/fonts.py list
```

查看清单和下载原版只需 Python 标准库。合成还需要 [fontTools](requirements.txt)，首次使用时安装依赖。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

## 用本地文件合成

将路径换成自己的字体文件。两款字体都要支持直立的常规字重 400，可用静态或可变 TrueType 单字体文件。先预检，确认文件、字重和中文字符数量后，去掉 `--dry-run` 再执行。

```sh
.venv/bin/python scripts/fonts.py build \
  --latin "$HOME/Fonts/Latin.ttf" \
  --cjk "$HOME/Fonts/CJK.ttf" \
  --name DeskMono --dry-run
```

每次正式合成都在 `~/font-builds/` 下新建以 `DeskMono-` 开头的目录，生成 `DeskMono-Regular.ttf`、构建报告 `build.json` 和许可提示 `NOTICE.txt`。

需要多个样式、自定义字符范围或随附许可材料时，按[本地配方指南](docs/local-recipes.zh-CN.md)创建 JSON 文件，再执行以下命令。

```sh
.venv/bin/python scripts/fonts.py build --recipe-file ~/font-recipes/personal.json
```

## 从官方来源下载

`download` 按[来源清单](catalog/sources.json)校验 SHA-256，默认缓存到 `~/.cache/font-workbench/`。例如，下载 Helix Mono 的 12 款原版 TTF 及许可文件。

```sh
python3 scripts/fonts.py download helix-mono
```

没有本地字体时，可以直接用[内置配方](catalog/recipes.json)合成 **Personal CJK Mono**。前两条命令准备 JetBrains Mono 和 Noto Sans SC，保留缓存中的下载原件后即可离线执行第三条。

```sh
python3 scripts/fonts.py download jetbrains-mono
python3 scripts/fonts.py download noto-sans-sc
.venv/bin/python scripts/fonts.py build personal-cjk-mono
```

输出位于 `~/font-builds/personal-cjk-mono/`，包含 Regular、Bold、Italic、BoldItalic 四种样式及两份上游许可。斜体样式中的中文保持直立。

所有 `build` 命令都离线运行，支持 `--dry-run` 预检。输入、缓存和输出须放在仓库外。已有目录不会被覆盖，重复构建时可用 `--output` 指定新目录。

## 更多说明

- [本地配方、输出与常见问题](docs/local-recipes.zh-CN.md)
- [字体许可与分发限制](docs/licenses-and-risks.zh-CN.md) · 项目原创代码与文档采用 [MIT](LICENSE)
- [来源维护、测试与提交检查](CONTRIBUTING.md)
