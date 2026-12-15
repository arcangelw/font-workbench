import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit

if __package__:
    from . import inputs, recipes as recipe_spec
else:
    import inputs, recipes as recipe_spec


ROOT = Path(__file__).resolve().parent.parent
PAYLOAD_SUFFIXES = inputs.FONT_SUFFIXES | inputs.ARCHIVE_SUFFIXES | {".pdf", ".png", ".jpg", ".jpeg"}
GENERATED_LICENSE = re.compile(r"(?:^|/)licenses/[0-9]+-[0-9]+-[^/]+\Z", re.IGNORECASE)
LFS_HEADER = re.compile(r"version https://(?:git-lfs|hawser)\.github\.com/spec/v1\r?\n")
PERSONAL_PATH = re.compile(
    r"""(?<![a-z0-9_.-])(?:/(?:Users|home)/|[a-z]:[\\/]+Users[\\/]+)"""
    r"""[\w.-][^/\\\r\n"'`<>]*(?:[\\/]|$|["'`])""",
    re.IGNORECASE | re.MULTILINE,
)
WEB_URL = re.compile(r"""https?://[^\s<>"'`()，。；]+""", re.IGNORECASE)


def git(*arguments):
    return subprocess.check_output(["git", "-C", str(ROOT), *arguments])


def https_url(value):
    if not isinstance(value, str) or re.search(r"\s", value):
        return False
    parsed = urlsplit(value)
    return parsed.scheme == "https" and bool(parsed.hostname)


def restricted_content(text):
    text = text.lstrip("\ufeff \t\r\n")
    if text.rstrip().replace("\r\n", "\n") == recipe_spec.BUILD_NOTICE.rstrip():
        return "合成产物 NOTICE"
    if (
        LFS_HEADER.match(text)
        and re.search(r"^oid sha256:[0-9a-f]{64}\r?$", text, re.MULTILINE)
        and re.search(r"^size [0-9]+\r?$", text, re.MULTILINE)
    ):
        return "Git LFS 指针"
    if not text.startswith("{"):
        return None
    try:
        document = json.loads(text)
    except ValueError:
        return None
    if document.get("format") == inputs.INSTALL_FORMAT:
        return "安装记录"
    if isinstance(document.get("sources"), dict):
        if isinstance(document.get("recipe"), dict):
            return "个人配方"
        if "recipe" in document and isinstance(document.get("outputs"), list):
            return "构建报告"
    return None


def validate_source(source_id, source):
    if not isinstance(source, dict) or not re.fullmatch(r"[A-Za-z0-9_-]+", source_id):
        raise ValueError(f"无效来源：{source_id}")
    for field in ("version", "license"):
        if not isinstance(source.get(field), str) or not source[field].strip():
            raise ValueError(f"{source_id} 缺少 {field}")
    if source["version"].strip().lower() == "latest" or not https_url(source.get("homepage")):
        raise ValueError(f"{source_id} 须提供固定版本和 HTTPS 主页")
    for field in ("artifacts", "license_files"):
        if not isinstance(source.get(field), list) or not source[field]:
            raise ValueError(f"{source_id} 缺少非空的 {field} 列表")
    available = set()
    archives = set()
    empty_files = set()
    for artifact in source["artifacts"]:
        if not isinstance(artifact, dict) or not https_url(artifact.get("url")):
            raise ValueError(f"{source_id} 下载地址无效")
        digest = inputs.checked_digest(artifact.get("sha256"), source_id)
        if digest == inputs.EMPTY_SHA256:
            empty_files.add(inputs.safe_relative(artifact["file"]))
        members = artifact.get("extract", [])
        if not isinstance(members, list):
            raise ValueError(f"{source_id} 的 extract 须为列表")
        if members:
            archives.add(inputs.safe_relative(artifact["file"]))
        for name in (artifact["file"], *members):
            relative = inputs.safe_relative(name)
            if relative in available:
                raise ValueError(f"{source_id} 重复的下载或解包路径：{name}")
            available.add(relative)
    mappings = source.get("fonts", {})
    if not isinstance(mappings, dict):
        raise ValueError(f"{source_id} 的 fonts 须为对象")
    for name in mappings.values():
        path = inputs.safe_relative(name)
        inputs.validate_font_name(path)
        if path not in available or path in archives or path.suffix.lower() not in inputs.SINGLE_FONT_SUFFIXES:
            raise ValueError(f"{source_id} 字体映射须指向已声明的字体文件：{name}")
    for name in source["license_files"]:
        path = inputs.safe_relative(name)
        if path not in available or path in archives:
            raise ValueError(f"{source_id} 许可材料须指向已声明的独立文件：{name}")
        if path in empty_files:
            raise ValueError(f"{source_id} 许可材料不能为空：{name}")
        inputs.validate_license_name(path)


def validate_catalog(sources, recipes):
    if not isinstance(sources, dict) or not sources or not isinstance(recipes, dict):
        raise ValueError("sources 和 recipes 须为对象，来源不能为空")
    for source_id, source in sources.items():
        validate_source(source_id, source)
    for recipe_id, recipe in recipes.items():
        for source_id in recipe_spec.recipe_sources(recipe, sources):
            if not sources[source_id].get("fonts"):
                raise ValueError(f"{recipe_id} 引用的 {source_id} 缺少字体映射")
        recipe_spec.recipe_styles(recipe, sources)


def main():
    parser = argparse.ArgumentParser(description="本地检查公开源码，禁止字体载荷、设备记录和自动化入口")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--staged", action="store_true")
    modes.add_argument("--worktree", action="store_true", help="检查当前工作区及未忽略的新文件")
    arguments = parser.parse_args()
    revision = "" if arguments.staged else "HEAD"
    if arguments.worktree:
        paths = git("ls-files", "-z", "--cached", "--others", "--exclude-standard")
    elif arguments.staged:
        paths = git("ls-files", "-z")
    else:
        paths = git("ls-tree", "-r", "--name-only", "-z", revision)
    errors = []
    contents = {}
    for raw_path in sorted(set(filter(None, paths.split(b"\x00")))):
        path = raw_path.decode("utf-8")
        if arguments.worktree:
            if any((ROOT / parent).is_symlink() for parent in reversed(Path(path).parents)):
                errors.append(f"父目录是符号链接，无法检查：{path}")
                continue
            file = ROOT / path
            if file.is_symlink():
                data = os.fsencode(os.readlink(file))
            elif file.is_file():
                data = file.read_bytes()
            else:
                continue
        else:
            data = git("show", f"{revision}:{path}")
        if Path(path).suffix.lower() in PAYLOAD_SUFFIXES or b"\x00" in data:
            errors.append(f"禁止提交字体或二进制：{path}")
            continue
        if path.startswith((".github/", ".githooks/", "Casks/", "private/", "local/")):
            errors.append(f"不属于公开源码：{path}")
        try:
            text = data.decode("utf-8")
            contents[path] = text
            restricted = restricted_content(text)
            if restricted:
                errors.append(f"禁止提交{restricted}：{path}")
            if PERSONAL_PATH.search(WEB_URL.sub(" ", text.replace("\\/", "/"))):
                errors.append(f"包含个人绝对路径：{path}")
        except UnicodeDecodeError:
            errors.append(f"不是 UTF-8 文本：{path}")
    try:
        sources = json.loads(contents["catalog/sources.json"])
        recipes = json.loads(contents["catalog/recipes.json"])
        validate_catalog(sources, recipes)
        cached_licenses = tuple(
            f"/{source_id}/{Path(name).as_posix()}".casefold()
            for source_id, source in sources.items() for name in source["license_files"]
        )
        for path in contents:
            if GENERATED_LICENSE.search(path) or f"/{path}".casefold().endswith(cached_licenses):
                errors.append(f"禁止提交随包许可材料：{path}")
    except (KeyError, ValueError, TypeError) as error:
        errors.append(f"来源清单错误：{error}")
    for error in errors:
        print(error, file=sys.stderr)
    if errors:
        return 1
    print(f"已检查 {len(contents)} 个文本文件，未检测到受限文件或个人路径。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
