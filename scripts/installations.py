from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import unicodedata

if __package__:
    from . import inputs, recipes
    from .inputs import FontError
else:
    import inputs, recipes
    from inputs import FontError


SUFFIXES = {".ttf", ".otf"}


def user_paths():
    home = Path.home().resolve()
    if sys.platform == "darwin":
        fonts = home / "Library/Fonts"
    elif sys.platform == "linux":
        fonts = home / ".local/share/fonts"
    else:
        raise FontError("用户字体管理仅支持 macOS 和 Linux")
    registry = home / ".local/state/font-workbench/installations.json"
    for path in (fonts, registry):
        relative = path.relative_to(home)
        if any((home / part).is_symlink() for part in (relative, *relative.parents)):
            raise FontError("用户字体和安装记录路径不能包含符号链接")
        inputs.outside_repository(path)
    if fonts.exists() and not fonts.is_dir():
        raise FontError("用户字体目录不是普通目录")
    return fonts, registry


def checked_name(name, *, font=False):
    if (
        not isinstance(name, str) or not name.isprintable() or not name.strip()
        or name.startswith((".", "-")) or "/" in name or "\\" in name
        or (font and Path(name).suffix.lower() not in SUFFIXES)
    ):
        raise FontError(f"无效的{'字体文件名' if font else '安装名'}：{name!r}")
    return name


def file_key(name):
    return unicodedata.normalize("NFC", checked_name(name, font=True)).casefold()


def unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise FontError("JSON 中存在重复字段")
        fields[key] = value
    return fields


def read_json(path):
    if path.is_symlink() or not path.is_file():
        raise FontError(f"需要普通文件：{path}")
    document = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
    if not isinstance(document, dict):
        raise FontError(f"无效的文件格式：{path.name}")
    return document


def read_registry(path, fonts):
    if not path.exists() and not path.is_symlink():
        return {}
    document = read_json(path)
    groups = document.get("installations")
    if (
        document.get("format") != inputs.INSTALL_FORMAT
        or document.get("directory") != str(fonts) or not isinstance(groups, dict)
    ):
        raise FontError("安装记录格式或目标目录不符，请检查 installations.json")
    seen = set()
    for group, files in groups.items():
        checked_name(group)
        if not isinstance(files, dict) or not files:
            raise FontError("安装记录缺少文件列表")
        for name, record in files.items():
            key = file_key(name)
            if key in seen or not isinstance(record, dict) or type(record.get("inode")) is not int:
                raise FontError(f"安装记录重复或无效：{name}")
            seen.add(key)
            inputs.checked_digest(record.get("sha256"), name)
    return groups


@contextmanager
def locked_registry(path, fonts, *, writing):
    if not path.parent.exists():
        yield {}
        return
    with inputs.directory_lock(path.parent, shared=not writing):
        yield read_registry(path, fonts)


def save_registry(path, fonts, groups):
    document = {"format": inputs.INSTALL_FORMAT, "directory": str(fonts), "installations": groups}
    with tempfile.TemporaryDirectory(dir=path.parent) as temporary:
        new = Path(temporary) / path.name
        with new.open("w", encoding="utf-8") as stream:
            json.dump(document, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        new.chmod(0o600)
        os.replace(new, path)


def source_fonts(source):
    return [
        inputs.safe_relative(name)
        for artifact in source["artifacts"]
        for name in (artifact.get("extract") or [artifact["file"]])
        if Path(name).suffix.lower() in SUFFIXES
    ]


def build_files(directory):
    if directory.is_symlink():
        raise FontError("合成目录不能是符号链接")
    directory = inputs.outside_repository(directory)
    report = read_json(directory / "build.json")
    outputs = report.get("outputs")
    if not isinstance(outputs, list) or not outputs:
        raise FontError("build.json 缺少非空的 outputs 列表")
    for item in outputs:
        if not isinstance(item, dict):
            raise FontError("无效的 build.json 输出记录")
        name = checked_name(item.get("file"), font=True)
        yield directory / name, inputs.checked_digest(item.get("sha256"), name)


def resolve_target(target):
    if "/" in target:
        directory = Path(target).expanduser()
        return checked_name(directory.name), directory, None
    group = checked_name(target)
    source = recipes.catalog("sources").get(group)
    return group, Path.home() / "font-builds" / group, source


def prepare_files(target, cache, workspace):
    group, directory, source = resolve_target(target)
    if source is not None:
        paths = source_fonts(source)
        mapping = {str(path): str(path) for path in paths}
        snapshot = inputs.snapshot_cached_source(
            group, {**source, "fonts": mapping}, cache, workspace,
        )
        items = ((snapshot / path, None) for path in paths)
    else:
        items = build_files(directory)
    files = {}
    seen = set()
    for path, expected in items:
        key = file_key(path.name)
        if key in seen:
            raise FontError(f"重复的安装文件名：{path.name}")
        seen.add(key)
        if path.is_symlink() or not path.is_file():
            raise FontError(f"字体缺失或不是普通文件：{path.name}")
        digest = inputs.digest_file(path)
        if expected is not None and digest != expected:
            raise FontError(f"合成字体摘要不符：{path.name}")
        with path.open("rb") as stream:
            if stream.read(4) not in {b"\x00\x01\x00\x00", b"true", b"OTTO"}:
                raise FontError(f"需要 TTF 或 OTF 单字体文件：{path.name}")
        files[path.name] = (path, digest)
    if not files:
        raise FontError("来源没有可安装的 TTF 或 OTF 文件")
    return group, files


def file_status(path, record):
    try:
        current = path.lstat()
    except FileNotFoundError:
        return "缺失"
    if not stat.S_ISREG(current.st_mode) or current.st_ino != record["inode"]:
        return "已替换"
    if inputs.digest_file(path) != record["sha256"]:
        return "已修改"
    return "正常"


def status(fonts, groups, target):
    if target is not None:
        group = checked_name(Path(target).name)
        if group not in groups:
            group, directory, source = resolve_target(target)
            if source is None and not directory.is_dir():
                raise FontError(f"没有安装记录：{group}")
            paths = source_fonts(source) if source is not None else [path for path, digest in build_files(directory)]
            print(f"{group} | 无安装记录，仅按文件名检查 | {fonts}")
            for path in paths:
                destination = fonts / path.name
                label = "未接管" if destination.exists() or destination.is_symlink() else "未安装"
                print(f"  {label} | {path.name}")
            return 1
        groups = {group: groups[group]}
    if not groups:
        print("暂无安装记录。可用 status 来源名或合成目录检查已有文件。")
    healthy = True
    for group, records in sorted(groups.items()):
        states = {name: file_status(fonts / name, record) for name, record in records.items()}
        count = sum(value == "正常" for value in states.values())
        print(f"{group} | 正常 {count}/{len(states)} | {fonts}")
        for name, value in states.items():
            if target is not None or value != "正常":
                print(f"  {value} | {name}")
        healthy = healthy and count == len(states)
    return 0 if healthy else 1


def install(fonts, registry, groups, group, files, dry_run):
    previous = groups.get(group, {})
    recorded = {name: entry["sha256"] for name, entry in previous.items()}
    incoming = {name: digest for name, (path, digest) in files.items()}
    if previous and recorded != incoming:
        raise FontError(f"安装内容与记录不同，请先检查并卸载旧版本：{group}")
    owners = {file_key(name): owner for owner, records in groups.items() for name in records}
    pending = []
    for name in files:
        owner = owners.get(file_key(name))
        destination = fonts / name
        if owner is not None and owner != group:
            raise FontError(f"{name} 已由 {owner} 管理")
        if name in previous:
            state = file_status(destination, previous[name])
            if state == "正常":
                continue
            if state != "缺失":
                raise FontError(f"{name} {state}，已停止安装")
        elif destination.exists() or destination.is_symlink():
            raise FontError(f"同名文件未接管：{name}，请检查原安装方式或 Homebrew")
        pending.append(name)
    if not pending:
        print(f"{group} 已安装，全部 {len(files)} 个文件正常")
        return
    if dry_run:
        for name in pending:
            print(f"将安装 | {group} | {fonts / name}")
        return
    fonts.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=fonts, prefix=".font-install-") as temporary:
        records = previous.copy()
        prepared = {}
        for index, name in enumerate(pending):
            original, digest = files[name]
            staged = Path(temporary) / str(index)
            shutil.copyfile(original, staged)
            if inputs.digest_file(staged) != digest:
                raise FontError(f"安装时源文件已变化：{name}")
            records[name] = {"sha256": digest, "inode": staged.stat().st_ino}
            prepared[name] = staged
        save_registry(registry, fonts, {**groups, group: records})
        published = []
        try:
            for name, staged in prepared.items():
                os.link(staged, fonts / name)
                published.append(name)
        except BaseException:
            for name in published:
                if file_status(fonts / name, records[name]) == "正常":
                    (fonts / name).unlink()
            save_registry(registry, fonts, groups)
            raise
    print(f"已安装 {group} | 新增 {len(pending)} 个文件 | {fonts}")


def uninstall(fonts, registry, groups, group, dry_run, forget):
    group = checked_name(group)
    if group not in groups:
        raise FontError(f"没有安装记录：{group}")
    remaining = groups.copy()
    records = remaining.pop(group)
    pending = []
    if not forget:
        for name, record in records.items():
            state = file_status(fonts / name, record)
            if state == "正常":
                pending.append(name)
            elif state != "缺失":
                raise FontError(f"{name} {state}，已停止卸载。只想移除记录可用 --forget")
    if dry_run:
        for name in pending:
            print(f"将卸载 | {fonts / name}")
        print(f"将移除安装记录 | {group}")
        return
    if not pending:
        save_registry(registry, fonts, remaining)
    else:
        backup = Path(tempfile.mkdtemp(dir=fonts, prefix=".font-uninstall-"))
        moved = {}
        try:
            for index, name in enumerate(pending):
                saved = backup / str(index)
                (fonts / name).rename(saved)
                moved[name] = saved
                if file_status(saved, records[name]) != "正常":
                    raise FontError(f"卸载时文件已变化：{name}")
            save_registry(registry, fonts, remaining)
        except BaseException:
            try:
                for name, saved in moved.items():
                    os.link(saved, fonts / name, follow_symlinks=False)
            except OSError as error:
                raise FontError(f"回滚未完成，已保留原文件：{backup}") from error
            shutil.rmtree(backup)
            raise
        shutil.rmtree(backup)
    print(f"已移除安装记录 {group} | 卸载 {len(pending)} 个文件")


def run(arguments):
    fonts, registry = user_paths()
    if arguments.command == "install":
        with tempfile.TemporaryDirectory(prefix=".font-source-") as temporary:
            group, files = prepare_files(arguments.target, arguments.cache_dir, inputs.outside_repository(temporary))
            if not arguments.dry_run:
                registry.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with locked_registry(registry, fonts, writing=not arguments.dry_run) as groups:
                install(fonts, registry, groups, group, files, arguments.dry_run)
    else:
        writing = arguments.command == "uninstall" and not arguments.dry_run
        with locked_registry(registry, fonts, writing=writing) as groups:
            if arguments.command == "status":
                return status(fonts, groups, arguments.target)
            uninstall(fonts, registry, groups, arguments.target, arguments.dry_run, arguments.forget)
    return 0
