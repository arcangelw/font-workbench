# 用户字体管理

在[仓库根目录](../README.md#准备环境)运行命令。下载和合成都不会自动安装。`install`、`status`、`uninstall` 只使用 Python 标准库，离线运行，无需 `sudo`。

## 选择安装来源

| 要安装的内容 | 命令 | 安装名 |
| --- | --- | --- |
| 已下载的原版 | `python3 scripts/fonts.py install helix-mono` | `helix-mono` |
| 默认目录下的内置配方产物 | `python3 scripts/fonts.py install personal-cjk-mono` | `personal-cjk-mono` |
| 指定目录下的合成产物 | `python3 scripts/fonts.py install ~/font-builds/desk` | `desk` |

先加 `--dry-run` 可检查来源和同名冲突，预览待写入文件。单个名称优先匹配[来源清单](../catalog/sources.json)，其次查找 `~/font-builds/` 下的同名目录。指定其他目录时使用绝对路径或 `./` 开头的相对路径。安装名取目录最后一段，建议给不同项目使用不同的目录名。

- 原版须先运行 `download`。自定义缓存时，两条命令使用相同的 `--cache-dir`。安装会重新核对下载原件的 SHA-256，从原件中读取清单指定的 TTF 或 OTF。
- 合成目录须包含 `build.json`。工具只复制 `outputs` 列出且 SHA-256 匹配的字体，忽略目录中的其他文件。只使用自己生成或信任的报告，摘要不能证明来源可信。
- macOS 写入 `~/Library/Fonts/`，Linux 写入 `~/.local/share/fonts/`。检查范围是该目录内的文件名，不会扫描系统字体、查询 Homebrew 或按字体内部名称排查重复。

## 查看状态

```sh
python3 scripts/fonts.py status
python3 scripts/fonts.py status helix-mono
python3 scripts/fonts.py status ~/font-builds/desk
```

不带参数时汇总本工具管理的项目。指定安装名时列出文件明细，已登记的项目无需保留原下载或构建目录即可检查。没有记录时，可指定来源名或合成目录，按文件名检查用户字体目录。

| 结果 | 处理方式 |
| --- | --- |
| 正常 | 文件标识和 SHA-256 均匹配。若应用尚未显示字体，重新加载应用并核对字体选择 |
| 缺失 | 用同一来源和版本重新执行 `install`，只补齐缺少的文件 |
| 已修改、已替换 | 安装和卸载都会停止。先确认是谁改动了文件，再决定是否放弃管理 |
| 未接管 | 同名文件已存在，工具不会覆盖或登记，即使内容相同 |
| 未安装 | 该文件名在用户字体目录中不存在，也没有安装记录 |

查询的项目全部正常或总览为空时退出码为 `0`。有异常或指定的项目未登记时返回 `1`。检查结果反映文件状态，不验证应用实际渲染。

## 迁移、更新和卸载

Homebrew 管理的字体继续使用 Homebrew 更新和卸载。以前手动安装的字体可以原样保留。若要迁移，先核对原件和安装方式，将确认属于自己的旧副本移到字体目录外备份，再执行 `install`。不要移动其他工具管理的文件。

```sh
python3 scripts/fonts.py uninstall desk --dry-run
```

确认预览后去掉 `--dry-run`。卸载按安装名整组检查，跳过已经缺失的文件，保留下载、合成产物和许可材料。更新时先准备好新版本，保留旧版来源以便回退，卸载旧组后再安装新版。

如果只想停止管理，使用 `python3 scripts/fonts.py uninstall desk --forget`。该操作只移除整组记录，所有字体留在原位。也可先加 `--dry-run`。

安装记录位于 `~/.local/state/font-workbench/installations.json`。请保留在仓库外，勿手动编辑。写入失败时工具会尝试回滚。若操作被强制中断，先用 `status` 检查，再用相同的命令补齐安装或完成卸载。若提示回滚未完成，请保留提示中的目录并核对原文件。
