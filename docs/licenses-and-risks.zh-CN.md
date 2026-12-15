# 字体许可与分发限制

项目的 [MIT 许可](../LICENSE)适用于原创代码和文档。字体原件、字形和合成品适用各自的上游条款。

## 合成前核对什么

1. 确认许可是否允许**修改字体**。合成会提取字形、调整字宽并合并字体。免费使用或允许商用不一定包括这些操作。若条款禁止修改或二次开发，自用和离线处理也不会自动取得授权。权限不明确时，可在支持字体回退的应用里分别使用原版。
2. 核对各项**许可要求能否同时满足**。逐一检查每个输入版本的保留名称、署名和许可要求，包括已合入西文字体的图标。
3. 分享前另行确认**能否分发修改版**，以及应随附哪些版权声明和许可材料。请保留与实际输入版本对应的原文。

## 内置来源

以下版本由[来源清单](../catalog/sources.json)固定，均附带 [SIL Open Font License 1.1](https://openfontlicense.org/open-font-license-official-text/)。

| 字体 | 版本 | 许可依据 |
| --- | --- | --- |
| Helix Mono | 1.0 | [官方发行包](https://github.com/HelixDB/helix-mono/releases/tag/v1.0)中的 `HelixMono/OFL.txt` |
| JetBrains Mono | 2.304 | [对应版本的 OFL.txt](https://github.com/JetBrains/JetBrainsMono/blob/v2.304/OFL.txt) |
| Noto Sans SC | `a85815a42757` | [对应提交的 OFL.txt](https://github.com/google/fonts/blob/a85815a42757630ce188fdad368c2dfc444d4773/ofl/notosanssc/OFL.txt)，保留字体名称 `Source` |

OFL 允许按条款修改和合并字体。分发字体时须保留版权声明和许可，修改版仍须按 OFL 分发。未经相应权利人明确书面许可，修改版不得将保留名称用作面向用户的主字体名。字体或其组件不得单独出售。

[内置配方](../catalog/recipes.json)使用 JetBrains Mono 和 Noto Sans SC，采用独立名称 `Personal CJK Mono`，声明 `OFL-1.1`，并将两份许可文件复制到输出目录的 `licenses/` 下。

## 工具记录什么

本地合成没有许可白名单，也不要求确认授权。`build.json` 中的 `license_checked` 始终为 `false`。预检和构建成功仅说明技术检查通过。

- 报告记录输入文件摘要和字体内嵌的版权、商标、许可等字段。[本地配方](local-recipes.zh-CN.md)的 `license_files` 可省略，列出的材料经文件类型和非空检查后复制到 `licenses/`。工具不审核条款内容。
- 快捷合成或省略 `recipe.output_license` 时，`NOASSERTION` 表示没有声明输出许可，上游条款仍然适用。显式声明的 `id` 写入报告，`notice` 和非空的 `url` 分别写入字体名称表的字段 13 和 14。
- 每个样式汇总实际输入的版权声明，按较严格的嵌入权限合并 `OS/2.fsType`，保留有效的禁止子集化和仅限位图嵌入标记。工具会核对输出标记，但不会据此阻止字形提取。

## 公开仓库边界

本项目仅公开通用源码、测试、文档、来源清单和通用配方。字体、压缩包、随包许可、个人配方、构建产物和安装记录留在仓库外，不通过 Git、LFS、Releases 或附件分发。

[本地安装](font-management.zh-CN.md)仅复制字体文件，许可材料仍在下载缓存或合成目录中。请保留这些材料。安装记录包含用户字体目录、安装名、文件名、文件标识和摘要，不能作为授权证明。

报告保留文件名、配方参数和自填的 `metadata`，分享日志前请检查敏感信息。工具没有上传功能。`NOTICE.txt` 仅作提示，忽略规则和[本地检查](../CONTRIBUTING.md)可以减少误提交，无法阻止其他程序上传。
