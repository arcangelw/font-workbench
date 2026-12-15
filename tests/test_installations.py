import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts import installations

if __package__:
    from .test_cli import OFFLINE_RUNNER
    from .test_fonts import make_test_font
else:
    from test_cli import OFFLINE_RUNNER
    from test_fonts import make_test_font


ROOT = Path(__file__).resolve().parents[1]


class InstallationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.repo = self.root / "repo"
        shutil.copytree(ROOT / "scripts", self.repo / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        self.catalog = self.repo / "catalog"
        self.catalog.mkdir()
        self.fonts = self.home / ("Library/Fonts" if sys.platform == "darwin" else ".local/share/fonts")
        self.state = self.home / ".local/state/font-workbench/installations.json"
        self.output = self.home / "font-builds/desk"
        self.output.mkdir(parents=True)
        self.report = self.output / "build.json"
        self.names = ["Desk-Regular.ttf", "Desk-Bold.ttf"]
        self.files = [self.fonts / name for name in self.names]
        outputs = []
        for name in self.names:
            path = self.output / name
            make_test_font(path, set(range(32, 127)), 600)
            outputs.append({"file": name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
        self.document = {"recipe": "example", "family": "Desk", "outputs": outputs}
        self.report.write_text(json.dumps(self.document))

    def start(self, *arguments, runner=OFFLINE_RUNNER):
        return subprocess.Popen(
            [sys.executable, "-B", "-I", "-S", "-c", runner,
             self.repo / "scripts/fonts.py", *arguments],
            env={"HOME": str(self.home), "PATH": "", "TMPDIR": str(self.root)}, cwd=self.root,
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )

    def cli(self, *arguments, expected=0):
        with self.start(*arguments) as process:
            stdout, stderr = process.communicate(timeout=30)
            self.assertEqual(process.returncode, expected, (arguments, stdout, stderr))
            self.assertNotIn("Traceback", stderr)
            return stdout + stderr

    def test_build_lifecycle_without_sources_or_catalog(self):
        (self.output / "extra.ttf").write_bytes(b"extra")
        self.assertIn("暂无", self.cli("status"))
        preview = self.cli("install", self.output, "--dry-run")
        for name in self.names:
            self.assertIn(name, preview)
        self.assertFalse(self.state.parent.exists())
        self.assertFalse(self.fonts.exists())
        self.cli("install", self.output)
        self.assertEqual(sorted(self.fonts.iterdir()), sorted(self.files))
        before = self.state.read_bytes()
        for target in self.files:
            self.assertEqual(target.read_bytes(), (self.output / target.name).read_bytes())
        self.assertIn("已安装", self.cli("install", self.output))
        self.assertEqual(before, self.state.read_bytes())
        self.assertIn("desk", self.cli("status"))
        shutil.rmtree(self.output)
        self.assertIn("正常", self.cli("status", "desk"))
        preview = self.cli("uninstall", "desk", "--dry-run")
        self.assertIn(self.names[0], preview)
        self.assertTrue(all(path.is_file() for path in self.files))
        self.assertEqual(before, self.state.read_bytes())
        self.cli("uninstall", "desk")
        self.assertEqual(list(self.fonts.iterdir()), [])
        self.assertIn("暂无", self.cli("status"))
        self.cli("uninstall", "desk", expected=1)

    def test_source_uses_pinned_cache_not_unverified_extraction(self):
        cache = self.root / "custom cache"
        directory = cache / "sample"
        directory.mkdir(parents=True)
        archive = directory / "source.zip"
        member = "ttf/Desk-Regular.ttf"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.write(self.output / self.names[0], member)
            bundle.writestr("license.txt", "notice")
            bundle.writestr("Other.ttf", "not selected")
        (directory / "ttf").mkdir()
        (directory / member).write_bytes(b"stale")
        source = {
            "license_files": ["license.txt"],
            "artifacts": [{"file": archive.name, "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
                           "extract": [member, "license.txt"]}],
        }
        (self.catalog / "sources.json").write_text(json.dumps({"sample": source}))
        self.assertIn("download sample", self.cli("install", "sample", expected=1))
        arguments = ["install", "sample", "--cache-dir", cache]
        self.cli(*arguments)
        self.assertEqual(self.files[0].read_bytes(), (self.output / self.names[0]).read_bytes())
        self.assertEqual(list(self.fonts.iterdir()), [self.files[0]])
        self.assertEqual((directory / member).read_bytes(), b"stale")
        archive.write_bytes(b"changed")
        self.assertIn("摘要不符", self.cli(*arguments, expected=1))
        self.cli("uninstall", "sample")
        self.assertTrue(archive.is_file())

    def test_direct_source_and_default_build_keep_separate_records(self):
        cache = self.home / ".cache/font-workbench/sample"
        cache.mkdir(parents=True)
        path = cache / "Original.ttf"
        shutil.copyfile(self.output / self.names[0], path)
        source = {"artifacts": [{"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}]}
        (self.catalog / "sources.json").write_text(json.dumps({"sample": source}))
        self.assertIn("未安装", self.cli("status", "sample", expected=1))
        self.cli("install", "sample")
        self.cli("install", "desk")
        self.assertIn("正常 1/1", self.cli("status"))
        self.assertIn("正常 2/2", self.cli("status"))
        self.cli("uninstall", "desk")
        self.assertEqual(list(self.fonts.iterdir()), [self.fonts / path.name])
        self.assertEqual(path.read_bytes(), (self.fonts / path.name).read_bytes())
        self.cli("uninstall", "sample", "--forget", "--dry-run")
        self.cli("status", "sample")
        self.cli("uninstall", "sample")
        self.assertTrue(path.is_file())

    def test_external_file_is_never_adopted_even_with_matching_bytes(self):
        self.fonts.mkdir(parents=True)
        shutil.copyfile(self.output / self.names[1], self.files[1])
        self.assertIn("未接管", self.cli("status", self.output, expected=1))
        for flags in (["--dry-run"], []):
            self.assertIn("未接管", self.cli("install", self.output, *flags, expected=1))
        self.cli("uninstall", "desk", expected=1)
        self.assertEqual(list(self.fonts.iterdir()), [self.files[1]])
        self.assertFalse(self.state.exists())

    def test_missing_files_can_be_repaired_or_forgotten_on_removal(self):
        self.cli("install", self.output)
        self.files[0].unlink()
        self.assertIn("缺失", self.cli("status", expected=1))
        self.cli("install", self.output)
        self.assertTrue(self.files[0].exists())
        self.files[1].unlink()
        self.cli("uninstall", "desk")
        self.assertEqual(list(self.fonts.iterdir()), [])
        self.assertTrue(self.report.is_file())

    def test_changed_or_replaced_file_stops_whole_group(self):
        self.cli("install", self.output)
        before = self.state.read_bytes()
        for change in ("内容", "同内容替换", "符号链接"):
            with self.subTest(change=change):
                target = self.files[1]
                if change == "内容":
                    target.write_bytes(b"external")
                elif change == "同内容替换":
                    other = self.root / "replacement"
                    shutil.copyfile(self.output / target.name, other)
                    other.replace(target)
                else:
                    target.unlink()
                    target.symlink_to(self.output / target.name)
                external = target.read_bytes()
                self.assertIn(target.name, self.cli("status", "desk", expected=1))
                self.cli("uninstall", "desk", expected=1)
                self.cli("install", self.output, expected=1)
                self.assertTrue(self.files[0].is_file())
                self.assertEqual(target.read_bytes(), external)
                self.assertEqual(before, self.state.read_bytes())
        self.cli("uninstall", "desk", "--forget")
        self.assertTrue(self.files[0].is_file())
        self.assertTrue(self.files[1].is_symlink())
        self.assertIn("暂无", self.cli("status"))

    def test_manifest_rejects_paths_duplicates_and_bad_digests(self):
        for bad in ("../other.ttf", "/tmp/other.ttf", "wrong.txt", "Desk-regular.TTF", "", None):
            with self.subTest(name=bad):
                self.document["outputs"][1]["file"] = bad
                self.report.write_text(json.dumps(self.document))
                self.cli("install", self.output, expected=1)
        self.document["outputs"][1]["file"] = self.names[1]
        self.report.write_text(json.dumps(self.document))
        (self.output / self.names[1]).write_bytes(b"changed")
        self.assertIn("摘要不符", self.cli("install", self.output, expected=1))
        self.assertFalse(self.state.exists())
        self.assertFalse(self.files[0].exists())

    def test_links_in_target_state_and_input_are_rejected(self):
        redirected = self.root / "redirected"
        redirected.mkdir()
        for path in (self.fonts, self.state.parent, self.state):
            with self.subTest(path=path):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.symlink_to(redirected)
                self.cli("install", self.output, expected=1)
                self.assertEqual(list(redirected.iterdir()), [])
                path.unlink()
        target = self.output / self.names[1]
        target.rename(redirected / target.name)
        target.symlink_to(redirected / target.name)
        self.cli("install", self.output, expected=1)
        self.assertFalse(self.files[0].exists())

    def test_invalid_registry_cannot_redirect_uninstall(self):
        self.cli("install", self.output)
        original = self.state.read_text()
        outside = self.fonts.parent / "other.ttf"
        self.files[0].rename(outside)
        self.state.write_text(original.replace(self.names[0], "../other.ttf"))
        self.cli("uninstall", "desk", expected=1)
        self.assertTrue(outside.is_file())
        self.assertTrue(self.files[1].is_file())
        self.state.write_text("{")
        self.cli("status", expected=1)
        self.cli("install", self.output, expected=1)
        self.assertEqual(self.state.read_text(), "{")

    def test_concurrent_groups_cannot_claim_the_same_target(self):
        second = self.output.with_name("other")
        shutil.copytree(self.output, second)
        with self.start("install", self.output) as first, self.start("install", second) as other:
            results = [process.communicate(timeout=30) for process in (first, other)]
            self.assertEqual(sorted([first.returncode, other.returncode]), [0, 1], results)
        winner = "desk" if first.returncode == 0 else "other"
        self.cli("status", winner)
        self.cli("uninstall", winner)
        self.assertEqual(list(self.fonts.iterdir()), [])

    def test_install_rolls_back_if_an_external_file_appears_during_publish(self):
        link = os.link

        def collide(staged, destination):
            if destination == self.files[1]:
                destination.write_bytes(b"external")
            link(staged, destination)

        with patch.object(Path, "home", return_value=self.home), patch.object(os, "link", side_effect=collide):
            with self.assertRaises(FileExistsError):
                installations.run(Command("install", str(self.output)))
        self.assertFalse(self.files[0].exists())
        self.assertEqual(self.files[1].read_bytes(), b"external")
        self.assertIn("暂无", self.cli("status"))

    def test_interrupted_publication_can_resume_without_adopting_external_fonts(self):
        runner = """
import os, sys
def interrupt(event, args):
    if event == 'os.link' and str(args[1]).endswith('Desk-Bold.ttf'):
        os._exit(77)
sys.addaudithook(interrupt)
""" + OFFLINE_RUNNER
        with self.start("install", self.output, runner=runner) as process:
            result = process.communicate(timeout=30)
            self.assertEqual(process.returncode, 77, result)
        self.assertTrue(self.files[0].exists())
        self.assertFalse(self.files[1].exists())
        self.assertIn("缺失", self.cli("status", expected=1))
        self.cli("install", self.output)
        self.assertIn("正常 2/2", self.cli("status"))
        self.cli("uninstall", "desk")
        self.assertFalse(any(path.exists() for path in self.files))

    def test_registry_failure_rolls_back_install_and_uninstall(self):
        with patch.object(Path, "home", return_value=self.home), patch.object(os, "replace", side_effect=OSError):
            with self.assertRaises(OSError):
                installations.run(Command("install", str(self.output)))
        self.assertFalse(any(path.exists() for path in self.files))
        self.assertFalse(self.state.exists())
        self.cli("install", self.output)
        receipt = self.state.read_bytes()
        with patch.object(Path, "home", return_value=self.home), patch.object(os, "replace", side_effect=OSError):
            with self.assertRaises(OSError):
                installations.run(Command("uninstall", "desk"))
        self.assertEqual(self.state.read_bytes(), receipt)
        self.assertIn("正常 2/2", self.cli("status", "desk"))
        self.assertEqual(sorted(self.fonts.iterdir()), sorted(self.files))

    def test_another_build_cannot_overwrite_an_installed_group(self):
        self.cli("install", self.output)
        saved = self.files[0].read_bytes()
        source = self.output / self.names[0]
        make_test_font(source, {0x4E2D}, 1000)
        self.document["outputs"][0]["sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
        self.report.write_text(json.dumps(self.document))
        self.assertIn("旧版本", self.cli("install", self.output, expected=1))
        self.assertEqual(self.files[0].read_bytes(), saved)
        self.cli("uninstall", "desk")
        self.cli("install", self.output)
        self.assertEqual(self.files[0].read_bytes(), source.read_bytes())

    def test_user_directories_and_repository_are_separate(self):
        with patch.object(Path, "home", return_value=self.home):
            for platform, relative in (("darwin", "Library/Fonts"), ("linux", ".local/share/fonts")):
                with self.subTest(platform=platform), patch.object(sys, "platform", platform):
                    installations.run(Command("install", str(self.output)))
                    for name in self.names:
                        self.assertTrue((self.home / relative / name).is_file())
                    installations.run(Command("uninstall", "desk"))
                    self.state.unlink()
        self.output.rename(self.repo / "inside")
        self.assertIn("仓库外", self.cli("install", self.repo / "inside", expected=1))


class Command:
    dry_run = False
    forget = False
    cache_dir = None

    def __init__(self, command, target):
        self.command = command
        self.target = target
