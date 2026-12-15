from contextlib import contextmanager
import copy
import hashlib
import os
from pathlib import Path
import re
import shlex
import shutil
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parent.parent
RECOVERY_NAME = ".font-workbench-recovery"
INSTALL_FORMAT = "font-workbench-install-v1"
COLLECTION_SUFFIXES = {".ttc", ".otc"}
SINGLE_FONT_SUFFIXES = {".ttf", ".otf", ".woff", ".woff2"}
FONT_SUFFIXES = SINGLE_FONT_SUFFIXES | COLLECTION_SUFFIXES
ARCHIVE_SUFFIXES = {".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".zst"}
ARCHIVE_SIGNATURES = (
    b"\x1f\x8b", b"\xfd7zXZ\x00", b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07", b"\x28\xb5\x2f\xfd",
)
FONT_SIGNATURES = {b"\x00\x01\x00\x00", b"true", b"typ1", b"OTTO", b"ttcf", b"wOFF", b"wOF2"}
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


class FontError(ValueError):
    pass


def outside_repository(path):
    resolved = Path(path).expanduser().resolve()
    for candidate in (resolved, *resolved.parents):
        if candidate.exists() and candidate.samefile(ROOT):
            raise FontError("字体输入、缓存、个人配方和输出必须位于仓库外")
    return resolved


def safe_relative(name):
    if not isinstance(name, str) or "\0" in name:
        raise FontError("无效的相对文件名")
    relative = Path(name)
    if (
        relative.is_absolute() or ".." in relative.parts or "\\" in name or not relative.parts
        or relative.parts[0].casefold() == RECOVERY_NAME
    ):
        raise FontError(f"不安全的相对文件名：{name}")
    return relative


def digest_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checked_digest(value, name):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", value):
        raise FontError(f"sha256 须为 64 位十六进制字符串：{name}")
    return value.lower()


def cache_entry(directory, name):
    target = directory
    for component in safe_relative(name).parts:
        target = target / component
        if target.is_symlink():
            raise FontError("缓存路径不能包含符号链接")
    return target


def write_cache_file(source, destination, expected=None):
    if destination.parent.resolve() != destination.parent or destination.is_symlink():
        raise FontError("缓存路径不能包含符号链接")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
            temporary = Path(stream.name)
            shutil.copyfileobj(source, stream)
        if expected is not None and digest_file(temporary) != expected:
            raise FontError(f"下载摘要不符：{destination.name}")
        os.replace(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@contextmanager
def directory_lock(directory, *, shared=False):
    try:
        import fcntl
    except ImportError as error:
        raise FontError("写入需要支持 fcntl 文件锁的系统，请使用 macOS 或 Linux") from error
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def validate_font_name(name):
    if Path(name).suffix.lower() in COLLECTION_SUFFIXES:
        raise FontError(f"不支持 TTC/OTC 字体集合，请使用单字体文件：{Path(name).name}")


def checked_output(output):
    if Path(output).expanduser().is_symlink():
        raise FontError("输出目录不能是符号链接")
    output = outside_repository(output)
    if output.exists():
        raise FontError("输出目录已存在，请选择新的目录")
    return output


def input_name(specification):
    name = specification.get("file") if isinstance(specification, dict) else specification
    if not isinstance(name, str) or not name:
        raise FontError("输入须为文件名或包含 file、可选 sha256 的对象")
    return name


def input_file(specification, directory, *, builtin=False):
    name = input_name(specification)
    if builtin:
        path = cache_entry(directory, name)
    else:
        path = outside_repository(directory / Path(name).expanduser())
    if not path.is_file():
        raise FontError(f"输入文件不存在：{path.name}")
    expected = None
    if isinstance(specification, dict) and "sha256" in specification:
        expected = checked_digest(specification["sha256"], path.name)
    actual = digest_file(path)
    if expected is not None and expected != actual:
        raise FontError(f"输入摘要不符：{path.name}")
    return {"path": path, "file": path.name, "sha256": actual}


def validate_license_name(name):
    if Path(name).suffix.lower() in FONT_SUFFIXES | ARCHIVE_SUFFIXES:
        raise FontError(f"许可材料不能是字体或压缩包：{Path(name).name}")


def validate_license_material(record):
    validate_license_name(record["file"])
    with record["path"].open("rb") as stream:
        header = stream.read(512)
    if not header:
        raise FontError(f"许可材料不能为空：{record['file']}")
    if (
        (header[:4] in FONT_SIGNATURES and b"\x00" in header[:12])
        or header.startswith(ARCHIVE_SIGNATURES)
        or re.match(rb"BZh[1-9]", header)
        or header[257:263] in (b"ustar\x00", b"ustar ")
        or zipfile.is_zipfile(record["path"])
    ):
        raise FontError(f"许可材料不能是字体或压缩包：{record['file']}")


def resolve_source(source, directory, *, builtin=False):
    return {
        "version": source.get("version", "unknown"),
        "license": source.get("license", "NOASSERTION"),
        "metadata": source.get("metadata", {}),
        "fonts": {
            name: input_file(specification, directory, builtin=builtin)
            for name, specification in source["fonts"].items()
        },
        "license_files": [
            input_file(specification, directory, builtin=builtin)
            for specification in source.get("license_files", [])
        ],
    }


def snapshot_sources(sources, workspace):
    snapshots = {}
    frozen = copy.deepcopy(sources)
    for source in frozen.values():
        for record in (*source["fonts"].values(), *source["license_files"]):
            original = record["path"]
            if original not in snapshots:
                snapshot = workspace / f"input-{len(snapshots)}"
                shutil.copyfile(original, snapshot)
                snapshots[original] = (snapshot, digest_file(snapshot))
            snapshot, digest = snapshots[original]
            if digest != record["sha256"]:
                raise FontError(f"建立快照时输入已变化：{record['file']}，请重新合成")
            record["path"] = snapshot
    return frozen


def source_directory(cache, source_id):
    cache = Path(cache).expanduser()
    if cache.is_symlink():
        raise FontError("缓存目录不能是符号链接")
    return outside_repository(cache_entry(outside_repository(cache), source_id))


def extract_members(verified, directory, members):
    extracted = {}
    if members:
        with zipfile.ZipFile(verified) as archive:
            for member in members:
                target = cache_entry(directory, member)
                with archive.open(member) as stream:
                    write_cache_file(stream, target)
                extracted[safe_relative(member)] = target
    return extracted


def snapshot_cached_source(source_id, source, cache, snapshot):
    cached = source_directory(cache, source_id)
    directory = snapshot / safe_relative(source_id)
    needed = {
        safe_relative(input_name(specification))
        for specification in (*source["fonts"].values(), *source.get("license_files", []))
    }
    command = shlex.join(["download", source_id, "--cache-dir", str(cache)])
    if not cached.is_dir():
        raise FontError(f"缓存缺失，请先执行 {command}")
    with directory_lock(cached, shared=True):
        recovery = cached / RECOVERY_NAME
        if recovery.exists() or recovery.is_symlink():
            raise FontError(f"缓存更新未完成，请先执行 {command}")
        for artifact in source["artifacts"]:
            members = [name for name in artifact.get("extract", []) if safe_relative(name) in needed]
            if not members and safe_relative(artifact["file"]) not in needed:
                continue
            original = cache_entry(cached, artifact["file"])
            if not original.is_file():
                raise FontError(f"缓存缺失，请先执行 {command}")
            destination = cache_entry(directory, artifact["file"])
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(original, destination)
            if digest_file(destination) != checked_digest(artifact.get("sha256"), destination.name):
                raise FontError(f"缓存摘要不符，请先执行 {command}")
            extract_members(destination, directory, members)
    return directory


def prepare_inputs(recipe, styles, sources, workspace, cache, local_directory):
    selected = {}
    for role in ("latin", "cjk"):
        source_id = recipe[role]
        source = sources[source_id]
        mapping = selected.setdefault(source_id, {**source, "fonts": {}})["fonts"]
        for settings in styles.values():
            name = settings[role]
            mapping[name] = source["fonts"][name]
    resolved = {}
    builtin = local_directory is None
    for source_id, source in selected.items():
        directory = local_directory
        if builtin:
            directory = snapshot_cached_source(source_id, source, cache, workspace / "sources")
        resolved[source_id] = resolve_source(source, directory, builtin=builtin)
    return resolved if builtin else snapshot_sources(resolved, workspace)
