import json
import os
from pathlib import Path
import shutil
import tempfile
import urllib.parse
import urllib.request

if __package__:
    from . import inputs
    from .inputs import FontError
else:
    import inputs
    from inputs import FontError


def fetch(artifact, destination, online, *, cached=None):
    destination = inputs.cache_entry(inputs.outside_repository(destination.parent), destination.name)
    expected = inputs.checked_digest(artifact.get("sha256"), destination.name)
    original = destination if cached is None else cached
    if original.is_file() and inputs.digest_file(original) == expected:
        return original
    if not online:
        raise FontError("缓存缺失或摘要不符，请先运行对应来源的 download 命令")
    if urllib.parse.urlparse(artifact["url"]).scheme != "https":
        raise FontError("来源必须使用 HTTPS")
    request = urllib.request.Request(artifact["url"], headers={"User-Agent": "Font-Workbench"})
    with urllib.request.urlopen(request, timeout=60) as response:
        inputs.write_cache_file(response, destination, expected)
    return destination


def prepare_source(source_id, sources, cache, online):
    if source_id not in sources:
        raise FontError(f"未知来源：{source_id}")
    source = sources[source_id]
    cached = inputs.source_directory(cache, source_id)
    allowed = {
        inputs.safe_relative(name)
        for item in source["artifacts"] for name in (item["file"], *item.get("extract", []))
    }
    cached.mkdir(parents=True, exist_ok=True)
    with inputs.directory_lock(cached):
        recover_cache(cached, allowed)
        with tempfile.TemporaryDirectory(prefix=".download-", dir=cached) as temporary:
            workspace = Path(temporary)
            prepared = prepare_artifacts(source, cached, workspace / "incoming", online)
            for name in source.get("license_files", []):
                path = prepared[inputs.safe_relative(name)]
                inputs.validate_license_material({"file": path.name, "path": path})
            records = stage_updates(cached, prepared, workspace)
        if records:
            publish_cache_files(cached, records, allowed)
    return cached


def prepare_artifacts(source, cached, directory, online):
    prepared = {}
    for artifact in source["artifacts"]:
        members = artifact.get("extract", [])
        destination = inputs.cache_entry(directory, artifact["file"])
        original = inputs.cache_entry(cached, artifact["file"])
        verified = fetch(artifact, destination, online, cached=original)
        prepared[inputs.safe_relative(artifact["file"])] = verified
        prepared.update(inputs.extract_members(verified, directory, members))
    return prepared


def existing_digest(target):
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise FontError(f"缓存目标不是普通文件：{target.name}")
    return inputs.digest_file(target) if target.exists() else None


def recovery_actions(cached, recovery, allowed):
    manifest = recovery / "manifest.json"
    if recovery.is_symlink() or manifest.is_symlink() or not manifest.is_file():
        raise FontError("恢复记录缺失或路径无效")
    records = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(records, list) or not records or len(records) > len(allowed):
        raise FontError("无效的缓存恢复记录")
    expected = {manifest}
    seen = set()
    actions = []
    for index, record in enumerate(records):
        if not isinstance(record, dict) or set(record) != {"path", "old", "new"}:
            raise FontError("无效的缓存恢复字段")
        relative = inputs.safe_relative(record["path"])
        if relative not in allowed or relative in seen:
            raise FontError("恢复路径与来源清单不符")
        seen.add(relative)
        target = inputs.cache_entry(cached, record["path"])
        previous = record["old"]
        backup = None
        if previous is not None:
            backup = recovery / str(index)
            expected.add(backup)
            if existing_digest(backup) != previous:
                raise FontError("缓存备份摘要不符")
        if inputs.checked_digest(record["new"], relative) != record["new"]:
            raise FontError("缓存恢复摘要无效")
        incoming = recovery / f"new-{index}"
        if incoming.exists() or incoming.is_symlink():
            if existing_digest(incoming) != record["new"]:
                raise FontError("待写入的缓存文件已变化")
            expected.add(incoming)
        actual = existing_digest(target)
        if actual == previous:
            continue
        if actual != record["new"]:
            raise FontError(f"缓存已被其他程序修改：{relative}")
        actions.append((target, backup))
    if set(recovery.iterdir()) != expected:
        raise FontError("恢复目录包含未知文件")
    return actions


def recover_cache(cached, allowed):
    recovery = cached / inputs.RECOVERY_NAME
    if not recovery.exists() and not recovery.is_symlink():
        return
    try:
        actions = recovery_actions(cached, recovery, allowed)
        with tempfile.TemporaryDirectory(prefix=".restore-", dir=cached) as temporary:
            for target, backup in reversed(actions):
                if backup is None:
                    target.unlink()
                else:
                    replacement = Path(temporary) / "restoring"
                    shutil.copy2(backup, replacement)
                    os.replace(replacement, target)
            recovery.rename(Path(temporary) / "recovered")
    except (OSError, ValueError) as error:
        raise FontError(f"缓存恢复失败，已保留恢复记录：{error}") from error


def stage_updates(cached, prepared, workspace):
    pending = workspace / "pending"
    pending.mkdir()
    records = []
    for relative, path in prepared.items():
        target = inputs.cache_entry(cached, str(relative))
        if path == target:
            continue
        previous = existing_digest(target)
        digest = inputs.digest_file(path)
        if previous == digest:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if previous is not None:
            backup = pending / str(len(records))
            shutil.copy2(target, backup)
            if inputs.digest_file(backup) != previous:
                raise FontError(f"备份时缓存已变化：{relative}")
        path.rename(pending / f"new-{len(records)}")
        records.append({"path": str(relative), "old": previous, "new": digest})
    if records:
        (pending / "manifest.json").write_text(json.dumps(records), encoding="utf-8")
        pending.rename(cached / inputs.RECOVERY_NAME)
    return records


def publish_cache_files(cached, records, allowed):
    recovery = cached / inputs.RECOVERY_NAME
    try:
        for index, record in enumerate(records):
            target = inputs.cache_entry(cached, record["path"])
            if existing_digest(target) != record["old"]:
                raise FontError(f"写入前缓存已变化：{record['path']}")
            os.replace(recovery / f"new-{index}", target)
        with tempfile.TemporaryDirectory(prefix=".commit-", dir=cached) as temporary:
            recovery.rename(Path(temporary) / "committed")
    except (OSError, FontError):
        recover_cache(cached, allowed)
        raise
