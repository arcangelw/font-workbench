from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch
import zipfile

from scripts import downloads, inputs


class RecoveryDownloadTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.cached = self.root / "example"
        self.cached.mkdir()
        self.recovery = self.cached / inputs.RECOVERY_NAME
        self.names = ("font.ttf", "added.txt", "OFL.txt")
        self.source = {
            "fonts": {"Regular": "font.ttf"}, "license_files": ["OFL.txt"],
            "artifacts": [
                {"file": name, "url": f"https://example.invalid/{name}",
                 "sha256": hashlib.sha256(f"new-{name}".encode()).hexdigest()}
                for name in self.names
            ],
        }
        for name in ("font.ttf", "OFL.txt"):
            (self.cached / name).write_text(f"old-{name}")

    def download(self, before_fetch=None):
        def response(request, timeout):
            name = request.full_url.split("/")[-1]
            if before_fetch:
                before_fetch()
            return io.BytesIO(f"new-{name}".encode())

        with patch.object(downloads.urllib.request, "urlopen", response):
            downloads.prepare_source("example", {"example": self.source}, self.root, online=True)

    def interrupt(self, exception, *, break_restore=False):
        replace = os.replace
        failed = False

        def fail_during_publish(source, destination):
            nonlocal failed
            if destination == self.cached / "OFL.txt" and not failed:
                failed = True
                raise exception
            if failed and break_restore and destination == self.cached / "font.ttf":
                raise OSError("restore interrupted")
            replace(source, destination)

        with patch.object(os, "replace", fail_during_publish):
            self.download()

    def assert_originals(self):
        for name in ("font.ttf", "OFL.txt"):
            self.assertEqual((self.cached / name).read_text(), f"old-{name}")
        self.assertFalse((self.cached / "added.txt").exists())

    def assert_updated(self):
        self.assertEqual({path.name for path in self.cached.iterdir()}, set(self.names))
        for name in self.names:
            self.assertEqual((self.cached / name).read_text(), f"new-{name}")

    def test_failed_publish_reverts_replacements_and_additions(self):
        with self.assertRaisesRegex(OSError, "simulated"):
            self.interrupt(OSError("simulated"))
        self.assert_originals()
        self.assertFalse(self.recovery.exists())
        self.download()
        self.assert_updated()

    def test_failed_first_download_undoes_new_files(self):
        for name in ("font.ttf", "OFL.txt"):
            (self.cached / name).unlink()
        with self.assertRaises(OSError):
            self.interrupt(OSError("simulated"))
        self.assertEqual(list(self.cached.iterdir()), [])

    def test_interrupted_update_blocks_snapshot_until_download_recovers(self):
        with self.assertRaises(KeyboardInterrupt):
            self.interrupt(KeyboardInterrupt())
        self.assertTrue(self.recovery.is_dir())
        before = {path: inputs.digest_file(path) for path in self.cached.rglob("*") if path.is_file()}
        with self.assertRaisesRegex(inputs.FontError, "更新未完成"):
            inputs.snapshot_cached_source("example", self.source, self.root, self.root / "snapshot")
        self.assertEqual(before, {path: inputs.digest_file(path) for path in self.cached.rglob("*") if path.is_file()})
        self.download(self.assert_originals)
        self.assert_updated()

    def test_abrupt_exit_during_publish_leaves_only_recoverable_files(self):
        archive_path = self.cached / "source.zip"
        with zipfile.ZipFile(archive_path, "w") as archive:
            for name in self.names:
                archive.writestr(name, f"new-{name}")
        self.source["artifacts"] = [{
            "file": archive_path.name, "sha256": inputs.digest_file(archive_path), "extract": self.names,
        }]
        child = """
from pathlib import Path
import json, os, sys
from scripts import downloads

cache = Path(sys.argv[1])
replace = os.replace
def exit_before_license(source, destination):
    if destination == cache / "example/OFL.txt":
        os._exit(73)
    replace(source, destination)

os.replace = exit_before_license
downloads.prepare_source("example", {"example": json.loads(sys.argv[2])}, cache, online=False)
"""
        process = subprocess.run(
            [sys.executable, "-B", "-c", child, self.root, json.dumps(self.source)],
            cwd=inputs.ROOT, timeout=20,
        )
        self.assertEqual(process.returncode, 73)
        self.assertEqual((self.cached / "font.ttf").read_text(), "new-font.ttf")
        self.assertEqual((self.cached / "OFL.txt").read_text(), "old-OFL.txt")
        self.assertTrue(self.recovery.is_dir())
        downloads.prepare_source("example", {"example": self.source}, self.root, online=False)
        self.assertEqual({path.name for path in self.cached.iterdir()}, {*self.names, archive_path.name})
        for name in self.names:
            self.assertEqual((self.cached / name).read_text(), f"new-{name}")

    def test_failed_rollback_keeps_backup_for_retry(self):
        with self.assertRaisesRegex(inputs.FontError, "恢复失败"):
            self.interrupt(OSError("simulated"), break_restore=True)
        self.assertTrue(self.recovery.is_dir())
        self.download(self.assert_originals)
        self.assert_updated()

    def test_recovered_download_can_fail_and_roll_back_again(self):
        with self.assertRaises(KeyboardInterrupt):
            self.interrupt(KeyboardInterrupt())
        with self.assertRaisesRegex(OSError, "second failure"):
            self.interrupt(OSError("second failure"))
        self.assert_originals()
        self.assertFalse(self.recovery.exists())

    def test_corrupt_backup_prevents_any_restore(self):
        with self.assertRaises(KeyboardInterrupt):
            self.interrupt(KeyboardInterrupt())
        backup = self.recovery / "0"
        backup.write_bytes(b"corrupt")
        with self.assertRaisesRegex(inputs.FontError, "备份摘要不符"):
            self.download()
        self.assertEqual((self.cached / "added.txt").read_text(), "new-added.txt")
        self.assertEqual((self.cached / "font.ttf").read_text(), "new-font.ttf")
        self.assertTrue(self.recovery.is_dir())

    def test_recovery_never_overwrites_unrecognized_files(self):
        with self.assertRaises(KeyboardInterrupt):
            self.interrupt(KeyboardInterrupt())
        target = self.cached / "font.ttf"
        target.write_text("outside change")
        with self.assertRaisesRegex(inputs.FontError, "恢复"):
            self.download()
        self.assertEqual(target.read_text(), "outside change")
        self.assertTrue(self.recovery.is_dir())

    def test_untrusted_recovery_record_and_directory_link_are_rejected(self):
        external = self.root / "outside"
        external.mkdir()
        sentinel = external / "keep"
        sentinel.write_text("keep")
        self.recovery.symlink_to(external, target_is_directory=True)
        with self.assertRaisesRegex(inputs.FontError, "恢复"):
            self.download()
        self.recovery.unlink()
        self.recovery.mkdir()
        record = {"path": "../outside/keep", "old": None, "new": inputs.digest_file(sentinel)}
        journal = self.recovery / "manifest.json"
        journal.write_text(json.dumps([record]))
        with self.assertRaisesRegex(inputs.FontError, "恢复"):
            self.download()
        self.assertEqual(sentinel.read_text(), "keep")
        self.assertTrue(journal.is_file())
        self.assert_originals()


class DownloadTests(unittest.TestCase):
    def test_direct_download_requires_valid_digest_before_network(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "font.ttf"
            for digest in (None, "", 0, "g" * 64, "a" * 63):
                artifact = {"url": "https://example.invalid/font.ttf", "sha256": digest}
                with self.subTest(digest=digest), patch.object(
                    downloads.urllib.request, "urlopen", return_value=io.BytesIO(b"unverified")
                ) as request:
                    with self.assertRaisesRegex(inputs.FontError, "sha256"):
                        downloads.fetch(artifact, destination, online=True)
                    request.assert_not_called()
                    self.assertFalse(destination.exists())

    def test_downloads_serialize_by_source_until_extraction_finishes(self):
        packages = {}
        members = ["font.ttf", "OFL.txt"]
        for version in ("first", "second"):
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                for member in members:
                    archive.writestr(member, f"{version}-{member}")
            packages[f"https://example.invalid/{version}"] = buffer.getvalue()

        paused = Event()
        resume = Event()
        write = inputs.write_cache_file

        def pause_first_member(stream, destination, *args, **kwargs):
            if destination.name == members[0] and not paused.is_set():
                paused.set()
                self.assertTrue(resume.wait(5))
            write(stream, destination, *args, **kwargs)

        def download(source_id, version):
            url = f"https://example.invalid/{version}"
            artifact = {
                "url": url, "file": "source.zip", "extract": members,
                "sha256": hashlib.sha256(packages[url]).hexdigest(),
            }
            source = {"artifacts": [artifact], "license_files": ["OFL.txt"]}
            return downloads.prepare_source(source_id, {source_id: source}, Path(temporary), online=True)

        def response(request, timeout):
            return io.BytesIO(packages[request.full_url])

        with (
            tempfile.TemporaryDirectory() as temporary,
            patch.object(downloads.urllib.request, "urlopen", response),
            patch.object(inputs, "write_cache_file", pause_first_member),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            first = pool.submit(download, "example", "first")
            try:
                self.assertTrue(paused.wait(5))
                pool.submit(download, "independent", "second").result(timeout=3)
                second = pool.submit(download, "example", "second")
                with self.assertRaises(TimeoutError):
                    second.result(timeout=0.2)
            finally:
                resume.set()
            directory = first.result(timeout=3)
            self.assertEqual(second.result(timeout=3), directory)
            with zipfile.ZipFile(directory / "source.zip") as archive:
                for member in members:
                    self.assertEqual(archive.read(member), f"second-{member}".encode())
                    self.assertEqual((directory / member).read_bytes(), archive.read(member))

    def test_download_rejects_empty_license_and_allows_retry(self):
        def download(content):
            artifact = {
                "file": "OFL.txt", "url": "https://example.invalid/OFL.txt",
                "sha256": hashlib.sha256(content).hexdigest(),
            }
            source = {"license_files": ["OFL.txt"], "artifacts": [artifact]}
            with patch.object(downloads.urllib.request, "urlopen", return_value=io.BytesIO(content)):
                downloads.prepare_source("example", {"example": source}, temporary, online=True)

        with tempfile.TemporaryDirectory() as temporary:
            notice = Path(temporary) / "example/OFL.txt"
            download(b"original")
            with self.assertRaisesRegex(inputs.FontError, "许可材料"):
                download(b"")
            self.assertEqual(notice.read_bytes(), b"original")
            self.assertEqual(list(notice.parent.iterdir()), [notice])
            download(b"corrected")
            self.assertEqual(notice.read_bytes(), b"corrected")

    def test_cache_directory_conflict_is_detected_before_replacing_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "example"
            (directory / "OFL.txt").mkdir(parents=True)
            first = directory / "font.ttf"
            first.write_bytes(b"original")
            source = {
                "license_files": ["OFL.txt"],
                "artifacts": [
                    {"file": name, "url": f"https://example.invalid/{name}", "sha256": hashlib.sha256(b"new").hexdigest()}
                    for name in ("font.ttf", "OFL.txt")
                ],
            }
            with patch.object(downloads.urllib.request, "urlopen", side_effect=lambda *args, **kwargs: io.BytesIO(b"new")):
                with self.assertRaisesRegex(inputs.FontError, "缓存"):
                    downloads.prepare_source("example", {"example": source}, temporary, online=True)
            self.assertEqual(first.read_bytes(), b"original")
            self.assertTrue((directory / "OFL.txt").is_dir())

    def test_verified_cache_does_not_use_network(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "source.bin"
            destination.write_bytes(b"source")
            artifact = {"url": "https://example.invalid/source", "sha256": hashlib.sha256(b"source").hexdigest()}
            with patch.object(downloads.urllib.request, "urlopen") as request:
                downloads.fetch(artifact, destination, online=True)
            request.assert_not_called()

    def test_bad_download_is_not_published(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "source.bin"
            artifact = {"url": "https://example.invalid/source", "sha256": "0" * 64}
            with patch.object(downloads.urllib.request, "urlopen", return_value=io.BytesIO(b"wrong")):
                with self.assertRaisesRegex(inputs.FontError, "摘要不符"):
                    downloads.fetch(artifact, destination, online=True)
            self.assertFalse(destination.exists())
            self.assertEqual(list(Path(temporary).iterdir()), [])

    def test_offline_download_fails_when_cache_is_missing(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(inputs.FontError, "缓存缺失"):
                downloads.fetch({"sha256": "0" * 64}, Path(temporary) / "missing", online=False)

    def test_download_never_follows_cache_links(self):
        for level in ("cache", "source", "nested", "file"):
            with self.subTest(level=level), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                cache = root / "cache"
                external = root / "external"
                external.mkdir()
                original = external / "font.ttf"
                original.write_bytes(b"original")
                destination = cache / "example/nested/font.ttf"
                link = {
                    "cache": cache, "source": cache / "example",
                    "nested": destination.parent, "file": destination,
                }[level]
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(original if level == "file" else external)
                artifact = {
                    "file": "nested/font.ttf", "url": "https://example.invalid/font.ttf",
                    "sha256": hashlib.sha256(b"updated").hexdigest(),
                }
                with patch.object(downloads.urllib.request, "urlopen", return_value=io.BytesIO(b"updated")) as request:
                    with self.assertRaisesRegex(inputs.FontError, "符号链接"):
                        downloads.prepare_source("example", {"example": {"artifacts": [artifact]}}, cache, online=True)
                request.assert_not_called()
                self.assertEqual(original.read_bytes(), b"original")
                self.assertEqual(list(external.iterdir()), [original])

    def test_extraction_replaces_cached_file_without_mutating_hardlinked_original(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root / "example"
            directory.mkdir()
            original = root / "original.txt"
            original.write_bytes(b"original")
            cached = directory / "terms.txt"
            cached.hardlink_to(original)
            archive_path = directory / "source.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr(cached.name, b"updated")
            artifact = {
                "file": archive_path.name, "sha256": inputs.digest_file(archive_path),
                "extract": [cached.name],
            }
            downloads.prepare_source("example", {"example": {"artifacts": [artifact]}}, root, online=False)
            self.assertEqual(cached.read_bytes(), b"updated")
            self.assertEqual(original.read_bytes(), b"original")

    def test_only_selected_archive_members_are_extracted(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "example"
            directory.mkdir()
            archive_path = directory / "source.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("selected.txt", "selected")
                archive.writestr("unselected.txt", "unselected")
            sources = {
                "example": {"artifacts": [{
                    "file": "source.zip",
                    "sha256": inputs.digest_file(archive_path),
                    "extract": ["selected.txt"],
                }]}
            }
            downloads.prepare_source("example", sources, Path(temporary), online=False)
            self.assertEqual((directory / "selected.txt").read_text(), "selected")
            self.assertFalse((directory / "unselected.txt").exists())

    def test_archive_cannot_traverse_parent(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "example"
            directory.mkdir()
            archive_path = directory / "source.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("../escaped.txt", "escaped")
            sources = {
                "example": {"artifacts": [{
                    "file": "source.zip",
                    "sha256": inputs.digest_file(archive_path),
                    "extract": ["../escaped.txt"],
                }]}
            }
            with self.assertRaisesRegex(inputs.FontError, "不安全"):
                downloads.prepare_source("example", sources, Path(temporary), online=False)
            self.assertFalse((Path(temporary) / "escaped.txt").exists())
