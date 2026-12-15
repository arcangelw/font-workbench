# 贡献指南

项目支持下载原版字体、离线合成和[用户字体管理](docs/font-management.zh-CN.md)。文档使用简体中文，技术名称和上游许可保留原文。提交内容须符合[公开仓库边界](docs/licenses-and-risks.zh-CN.md#公开仓库边界)，不包含个人路径、设备配置、安装清单、个人 Cask、Actions 或自动发布流程。

## 开发环境

按 [README](README.md#准备环境) 配置 Python，在仓库根目录执行命令。若已安装 `uv`，且缓存中有与当前解释器和平台匹配的依赖，也可在仓库外的新目录离线创建环境。后续将 `.venv/bin/python` 换成 `"$HOME/font-env/bin/python"`。

```sh
python3 -m venv --without-pip "$HOME/font-env"
uv pip install --offline --python "$HOME/font-env/bin/python" -r requirements.txt
```

## 修改来源或配方

- 在 [catalog/sources.json](catalog/sources.json) 记录官方 HTTPS 主页和下载地址、固定版本或提交、许可名称及每个原件的 SHA-256。ZIP 的 `extract` 只列出要提取的文件。
- 用 `license_files` 指向来源中的独立许可材料。用于内置合成的来源还需用 `fonts` 映射已声明的单字体文件。仅供下载的来源可以省略 `fonts`。
- 在 [catalog/recipes.json](catalog/recipes.json) 添加通用配方，引用清单中的来源。核对字体名称、许可原文与输出声明，同步更新[来源说明](docs/licenses-and-risks.zh-CN.md#内置来源)。[个人配方](docs/local-recipes.zh-CN.md)保存在仓库外。

## 修改合成与下载

三种构建入口共用 [scripts/fonts.py](scripts/fonts.py) 的 `compose()`。[scripts/recipes.py](scripts/recipes.py) 负责配方、样式和许可声明，[scripts/inputs.py](scripts/inputs.py) 负责路径、锁和输入快照。合成只记录许可声明，保持本地输入独立于公开清单和缓存。

只有 `download` 通过 [scripts/downloads.py](scripts/downloads.py) 联网获取字体并更新缓存。除 `build` 外的命令和 [scripts/check.py](scripts/check.py) 只依赖 Python 标准库。修改命令时，同步更新帮助、示例和对应测试。

## 修改安装管理

[scripts/installations.py](scripts/installations.py) 从已验证的缓存快照或合成目录读取字体。`install` 和 `uninstall` 在同一把目录锁内更新用户字体和安装记录，`status` 和预览只读。不得覆盖未登记文件、自动接管同名字体或根据记录中的任意路径删除文件。

安装测试用临时 `HOME` 和测试字体，覆盖同名冲突、重复安装、文件变更、清单异常、并发和失败回滚。手工验证时也要隔离 `HOME`，避免读写真实用户的安装记录。

## 缓存与恢复

自定义缓存时，下载和内置构建须使用相同的 `--cache-dir`。使用仓库外的普通目录，避免符号链接。保留下载原件，内置构建会从原件建立快照、核对摘要并按需解包。

```sh
python3 scripts/fonts.py download jetbrains-mono --cache-dir ~/font-cache
python3 scripts/fonts.py download noto-sans-sc --cache-dir ~/font-cache
.venv/bin/python scripts/fonts.py build personal-cjk-mono \
  --cache-dir ~/font-cache --output ~/font-builds/personal-cjk-mono-test
```

同一缓存的同一来源一次只允许一个下载进程写入。工具先校验原件、准备文件并备份待替换项，再逐个更新。写入失败时会尝试回滚。其他程序直接读取缓存时，请等待下载完成。

- 缓存缺失或摘要不符时，对相应来源重新运行 `download`。
- 更新中断时，`build` 会停止。使用原缓存目录和来源重新运行 `download`，工具会先核对恢复记录与备份摘要。
- 恢复失败时，保留原缓存及其中的 `.font-workbench-recovery`，改用新的 `--cache-dir` 重新准备所需来源。

## 验证与提交

在临时目录使用测试字体或公开来源的缓存副本。不要改动已安装字体、私人配方、原缓存和已有输出。先运行测试并检查工作区。

```sh
.venv/bin/python -B -m unittest discover -s tests -v
python3 -B -S scripts/check.py --worktree
git diff --check
```

修改合成算法时，固定来源、依赖与 `SOURCE_DATE_EPOCH`，比较输出摘要、字符覆盖、字宽、嵌入标记和排版特性。可用 HarfBuzz 的 `hb-shape` 抽查 `A中ｱ`、`は` 加 U+3099 和 `->`。编程连字以相应西文原版的实际表现为准。

暂存后复查拟提交内容。

```sh
python3 -B -S scripts/check.py --staged
git diff --cached --check
```

`scripts/check.py` 默认检查 `HEAD`。`--worktree` 包含未忽略的新文件，`--staged` 检查整个暂存区。工作区检查只读取符号链接的目标路径文本，遇到父目录为符号链接的文件会报错。

检查涵盖清单结构、受限文件、Git LFS 指针、常见个人路径、独立配方、构建报告、安装记录和工具生成的完整 `NOTICE.txt`。随包许可按缓存路径和输出命名规则识别，改名后可能漏检。检查不联网，仍需人工核对来源、摘要、许可原文和提交内容。
