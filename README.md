# Font Workbench

为终端和编辑器下载原版字体，或将西文等宽字体与中文字体离线合成静态 TTF。可以单独安装、检查和卸载当前用户的字体。

Homebrew 支持的字体优先交给 Homebrew 管理，合成时可直接引用已安装的文件。Font Workbench 不改应用设置，也不上传文件。合成前请确认两款字体的[许可允许修改](docs/licenses-and-risks.zh-CN.md)。

## 准备环境

在 macOS 或 Linux 上使用 Python 3.11 及以上版本。在仓库根目录运行后续命令。

```sh
git clone https://github.com/arcangelw/font-workbench.git
cd font-workbench
python3 scripts/fonts.py list
```

只有 `build` 需要 [fontTools](requirements.txt)。要合成字体，首次使用时先安装依赖。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

## 下载和安装原版

以下命令下载 Helix Mono 1.0，预览并安装 12 款字体，然后核对安装结果。只想下载时执行第一条即可。

```sh
python3 scripts/fonts.py download helix-mono
python3 scripts/fonts.py install helix-mono --dry-run
python3 scripts/fonts.py install helix-mono
python3 scripts/fonts.py status helix-mono
```

`download` 按[来源清单](catalog/sources.json)校验 SHA-256，默认缓存到 `~/.cache/font-workbench/`。`install` 只读取本地原件或合成目录，遇到未接管的同名文件会停止。

## 用本地文件合成

将路径换成自己的字体文件。两款字体都要支持直立的常规字重 400，可用静态或可变 TrueType 单字体文件。先预检，确认文件、字重和中文字符数量后，去掉 `--dry-run` 再执行。

```sh
.venv/bin/python scripts/fonts.py build \
  --latin "$HOME/Fonts/Latin.ttf" \
  --cjk "$HOME/Fonts/CJK.ttf" \
  --name DeskMono --output ~/font-builds/desk --dry-run
```

正式合成后，`~/font-builds/desk/` 中包含 `DeskMono-Regular.ttf`、构建报告 `build.json` 和许可提示 `NOTICE.txt`。需要安装时，将输出目录交给 `install`。

```sh
python3 scripts/fonts.py install ~/font-builds/desk
python3 scripts/fonts.py status desk
```

需要多个样式、自定义字符范围或随附许可材料时，按[本地配方指南](docs/local-recipes.zh-CN.md)创建 JSON 文件，再执行以下命令。

```sh
.venv/bin/python scripts/fonts.py build --recipe-file ~/font-recipes/personal.json
```

## 用内置配方合成

没有本地字体时，可以直接用[内置配方](catalog/recipes.json)合成 **Personal CJK Mono**。前两条命令准备 JetBrains Mono 和 Noto Sans SC，保留缓存中的下载原件后即可离线执行第三条。

```sh
python3 scripts/fonts.py download jetbrains-mono
python3 scripts/fonts.py download noto-sans-sc
.venv/bin/python scripts/fonts.py build personal-cjk-mono
```

输出位于 `~/font-builds/personal-cjk-mono/`，包含 Regular、Bold、Italic、BoldItalic 四种样式及两份上游许可。斜体样式中的中文保持直立。

所有 `build` 命令都离线运行，支持 `--dry-run` 预检。输入、缓存和输出须放在仓库外。已有目录不会被覆盖，重复构建时可用 `--output` 指定新目录。

## 查看和卸载

`status` 列出本工具管理的安装名和文件状态。原版使用来源名，合成字体使用输出目录名。卸载前可预览会移除哪些文件。

```sh
python3 scripts/fonts.py status
python3 scripts/fonts.py uninstall helix-mono --dry-run
```

确认后去掉 `--dry-run` 执行卸载。工具只移除自己安装且仍与记录匹配的字体，保留缓存和合成目录。已有字体、新版本替换和异常处理见[用户字体管理](docs/font-management.zh-CN.md)。

## 更多说明

- [本地配方、输出与常见问题](docs/local-recipes.zh-CN.md)
- [字体许可与分发限制](docs/licenses-and-risks.zh-CN.md) · 项目原创代码与文档采用 [MIT](LICENSE)
- [来源维护、测试与提交检查](CONTRIBUTING.md)
