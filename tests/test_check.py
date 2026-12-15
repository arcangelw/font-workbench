import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent.parent


class RepositoryCheckTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "scripts").mkdir()
        for script in (ROOT / "scripts").glob("*.py"):
            shutil.copyfile(script, self.root / "scripts" / script.name)
        shutil.copytree(ROOT / "catalog", self.root / "catalog")
        self.example = self.root / "example.md"
        self.example.write_text("使用 ~/font-recipes/personal.json", encoding="utf-8")
        self.environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        self.environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        self.git("init", "--quiet")
        self.git("add", "scripts", "catalog", "example.md")

    def git(self, *arguments):
        subprocess.run(["git", *arguments], cwd=self.root, env=self.environment, check=True)

    def check(self, mode):
        return subprocess.run(
            [sys.executable, "-B", "scripts/check.py", mode],
            cwd=self.root, env=self.environment, text=True, capture_output=True,
        )

    def test_home_paths_are_detected_without_printing_them(self):
        for prefix in ("/" + "Users/", "/" + "home/", "C:" + "\\Users\\", "D:" + "\\\\Users\\\\", "c:" + "/users/"):
            with self.subTest(prefix=prefix):
                separator = prefix[-1]
                self.example.write_text(f"{prefix}示例 User{separator}font.ttf", encoding="utf-8")
                result = self.check("--worktree")
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("包含个人绝对路径：example.md", result.stderr)
                self.assertNotIn("示例 User", result.stderr)

    def test_check_reads_the_requested_revision(self):
        self.example.write_text("/" + "home/" + "example/fonts", encoding="utf-8")
        self.git("add", "example.md")
        self.example.write_text("~/fonts", encoding="utf-8")
        staged = self.check("--staged")
        self.assertEqual(staged.returncode, 1)
        self.assertIn("包含个人绝对路径", staged.stderr)
        working = self.check("--worktree")
        self.assertEqual(working.returncode, 0, working.stderr)
        self.assertIn("未检测到", working.stdout)

    def test_path_patterns_and_url_segments_are_not_home_directories(self):
        self.example.write_text(
            "/" + "Users/" + "[A-Za-z0-9_.-]+/\nhttps://example.org/users/public/list\n"
            "https://example.org/中文/users/public\nhttps://example.org/api/home/fonts"
        )
        result = self.check("--worktree")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_personal_paths_next_to_chinese_text_are_rejected(self):
        for prefix in ("/" + "Users/", "/" + "home/", "C:" + "\\Users\\"):
            with self.subTest(prefix=prefix):
                self.example.write_text(f"保存在{prefix}example{prefix[-1]}font.ttf")
                self.git("add", "example.md")
                for mode in ("--worktree", "--staged"):
                    result = self.check(mode)
                    self.assertEqual(result.returncode, 1, result.stdout)
                    self.assertIn("包含个人绝对路径：example.md", result.stderr)

    def test_json_escaped_path_is_rejected(self):
        path = "/" + "Users/example/font.ttf"
        self.example.write_text(json.dumps({"file": path}).replace("/", "\\/"))
        self.assertIn("包含个人绝对路径", self.check("--worktree").stderr)

    def test_worktree_checks_link_text_without_reading_target(self):
        link = self.root / "reference"
        link.symlink_to("/" + "home/" + "example/missing")
        result = self.check("--worktree")
        self.assertEqual(result.returncode, 1)
        self.assertIn("包含个人绝对路径：reference", result.stderr)

    def test_worktree_never_reads_tracked_children_through_directory_link(self):
        group = self.root / "examples"
        group.mkdir()
        (group / "example.md").write_text("tracked")
        self.git("add", "examples")
        with tempfile.TemporaryDirectory() as target:
            (group / "example.md").unlink()
            group.rmdir()
            group.symlink_to(target, target_is_directory=True)
            (Path(target) / "example.md").write_bytes(b"\x00")
            result = self.check("--worktree")
            self.assertEqual(result.returncode, 1)
            self.assertIn("父目录是符号链接", result.stderr)
            self.assertNotIn("二进制", result.stderr)

    def test_public_catalog_requires_complete_download_and_recipe_inputs(self):
        path = self.root / "catalog/sources.json"
        valid = path.read_text()
        for field, value in (
            ("version", ""), ("license", None), ("license_files", []),
            ("license_files", ["missing.txt"]), ("artifacts", []), ("fonts", {}),
            ("fonts", {"Regular": "missing.ttf"}), ("homepage", "https://"),
        ):
            with self.subTest(field=field, value=value):
                sources = json.loads(valid)
                sources["jetbrains-mono"][field] = value
                path.write_text(json.dumps(sources))
                result = self.check("--worktree")
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("清单", result.stderr)
        path.write_text("[]")
        self.assertNotIn("Traceback", self.check("--worktree").stderr)

    def test_public_recipes_require_all_referenced_styles(self):
        path = self.root / "catalog/sources.json"
        sources = json.loads(path.read_text())
        del sources["jetbrains-mono"]["fonts"]["Bold"]
        path.write_text(json.dumps(sources))
        self.git("add", "catalog")
        self.assertIn("Bold", self.check("--staged").stderr)

    def test_public_font_mappings_reject_collections(self):
        path = self.root / "catalog/sources.json"
        sources = json.loads(path.read_text())
        source = sources["jetbrains-mono"]
        for name in ("input.ttc", "input.OTC"):
            with self.subTest(name=name):
                source["artifacts"][0]["extract"].append(name)
                source["fonts"]["Regular"] = name
                path.write_text(json.dumps(sources))
                result = self.check("--worktree")
                self.assertEqual(result.returncode, 1)
                self.assertIn("字体集合", result.stderr)

    def test_public_catalog_rejects_known_empty_license_digest(self):
        path = self.root / "catalog/sources.json"
        sources = json.loads(path.read_text())
        source = sources["noto-sans-sc"]
        for artifact in source["artifacts"]:
            if artifact["file"] in source["license_files"]:
                artifact["sha256"] = hashlib.sha256(b"").hexdigest()
        path.write_text(json.dumps(sources))
        result = self.check("--worktree")
        self.assertEqual(result.returncode, 1)
        self.assertIn("许可材料", result.stderr)

    def test_public_catalog_separates_fonts_archives_and_licenses(self):
        path = self.root / "catalog/sources.json"
        valid = path.read_text()
        for mistake in ("font-as-license", "archive-as-license", "license-as-font", "archive-as-font"):
            with self.subTest(mistake=mistake):
                sources = json.loads(valid)
                source = sources["jetbrains-mono"]
                archive = source["artifacts"][0]
                if mistake == "font-as-license":
                    archive["extract"].remove("OFL.txt")
                    source["license_files"] = [source["fonts"]["Regular"]]
                elif mistake == "archive-as-license":
                    archive["file"] = "download"
                    source["license_files"] = [archive["file"]]
                elif mistake == "license-as-font":
                    source["fonts"]["Regular"] = "OFL.txt"
                else:
                    source["fonts"]["Regular"] = archive["file"]
                path.write_text(json.dumps(sources))
                result = self.check("--worktree")
                self.assertEqual(result.returncode, 1)
                self.assertIn("来源清单错误", result.stderr)

    def test_private_documents_and_lfs_pointers_are_detected_by_content(self):
        recipe = {"latin": "local", "cjk": "local", "family": "Example"}
        sources = {"local": {"fonts": {"Regular": "inputs/local.ttf"}}}
        for label, text in (
            ("个人配方", json.dumps({"recipe": recipe, "sources": sources})),
            ("构建报告", json.dumps({"recipe": "example", "sources": sources, "outputs": []})),
            ("安装记录", json.dumps({"format": "font-workbench-install-v1", "installations": {}})),
            ("Git LFS", "version https://git-lfs.github.com/spec/v1\noid sha256:" + "a" * 64 + "\nsize 12\n"),
        ):
            with self.subTest(label=label):
                path = self.root / "example.bin"
                path.write_text(text)
                self.git("add", path.name)
                for mode in ("--worktree", "--staged"):
                    result = self.check(mode)
                    self.assertEqual(result.returncode, 1, result.stdout)
                    self.assertIn(label, result.stderr)
                    self.assertNotIn("local.ttf", result.stderr)

    def test_examples_in_docs_and_unrelated_json_are_allowed(self):
        self.example.write_text('```json\n{"recipe": {}, "sources": {}}\n```')
        (self.root / "lfs.md").write_text("version https://git-lfs.github.com/spec/v1\n")
        (self.root / "other.json").write_text('{"sources": {}, "outputs": [], "title": "example"}')
        result = self.check("--worktree")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_standalone_generated_and_cached_materials_are_rejected(self):
        notice = (
            "本工具不授予字体的修改或分发权限。各输入的声明见随附许可材料和 build.json。\n"
            "许可字段仅记录输入或配方的声明，不代表工具已核查授权或兼容性。\n"
        )
        paths = (
            "licenses/0-0-OFL.txt", "output/licenses/1-12-custom-terms",
            "jetbrains-mono/OFL.txt", "cache/helix-mono/HelixMono/OFL.txt",
            "NOTICE.txt", "output/renamed.txt",
        )
        for name in paths:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(notice if path.name in ("NOTICE.txt", "renamed.txt") else "terms")
        self.git("add", *paths)
        for mode in ("--worktree", "--staged"):
            with self.subTest(mode=mode):
                result = self.check(mode)
                self.assertEqual(result.returncode, 1, result.stdout)
                for name in paths:
                    self.assertIn(f"：{name}\n", result.stderr)
        for name in paths:
            (self.root / name).unlink()
        self.assertEqual(self.check("--worktree").returncode, 0)
        self.assertEqual(self.check("--staged").returncode, 1)

    def test_unrelated_project_licenses_and_notice_are_allowed(self):
        for name in ("LICENSE", "NOTICE.txt", "OFL.txt", "licenses/third-party.txt", "other/0-0-OFL.txt"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("Project documentation")
        self.git("add", ".")
        for mode in ("--worktree", "--staged"):
            result = self.check(mode)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_catalog_does_not_impose_a_license_whitelist(self):
        path = self.root / "catalog/sources.json"
        sources = json.loads(path.read_text())
        sources["helix-mono"]["license"] = "LicenseRef-Example"
        path.write_text(json.dumps(sources))
        result = self.check("--worktree")
        self.assertEqual(result.returncode, 0, result.stderr)
