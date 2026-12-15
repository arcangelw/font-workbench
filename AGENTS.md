# Font Workbench 工作约定

在仓库根目录执行命令。回复和文档使用简体中文，保留必要的技术名称与上游许可原文。

## 下载与合成

1. 优先使用用户指定或 Homebrew 已管理的字体文件。按 [README](README.md) 选择原版下载、双文件合成或内置配方。多样式、自定义轴值、文件摘要和许可材料用[仓库外 JSON 配方](docs/local-recipes.zh-CN.md)。
2. 先用 `--dry-run` 核对文件、样式、轴、中文码位数和目标目录。正式构建使用仓库外的新目录，需要固定路径时指定 `--output`。离线缺件时列出缺少的依赖或原件，保留现有缓存。
3. 核对 `build.json` 中的摘要、字符覆盖、嵌入标记与许可记录。交付时区分预检、实际合成和目标应用验证。自用、`NOASSERTION` 和检查通过均不代表取得修改授权。

## 代码与数据

- 三种入口共用 `scripts/fonts.py` 的 `compose()`，不要另写字体专用合成脚本。除 `build` 外的命令和 `scripts/check.py` 仅依赖标准库。
- 只有 `download` 可以联网获取字体并更新缓存。`build` 不调用下载、Homebrew、安装或上传工具。不要增加许可白名单、设备配置、Actions 或发布流程。
- [用户字体管理](docs/font-management.zh-CN.md)独立于下载和合成。安装和卸载先用 `--dry-run`，不接管已有文件。测试须隔离 `HOME`，安装记录保留在仓库外。
- 测试用临时目录和测试字体或公开来源的缓存副本。保留用户安装、私人配方、缓存、备份和应用设置。缓存恢复失败时保留恢复记录。遵守[公开仓库边界](docs/licenses-and-risks.zh-CN.md#公开仓库边界)。

## 验证

复用已装好依赖的 Python 环境。修改后运行以下检查。

```sh
.venv/bin/python -B -m unittest discover -s tests -v
python3 -B -S scripts/check.py --worktree
git diff --check
```

已有暂存内容时另运行 `python3 -B -S scripts/check.py --staged` 和 `git diff --cached --check`。不要为验证而改动用户的暂存区。算法变更按[贡献指南](CONTRIBUTING.md#验证与提交)比对输出和排版。明确说明未验证的部分。
