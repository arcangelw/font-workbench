import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_fonts import make_test_font
else:
    from test_fonts import make_test_font


ROOT = Path(__file__).resolve().parents[1]
OFFLINE_RUNNER = """
import runpy, sys
from pathlib import Path

blocked = []
def guard(event, args):
    if event.startswith(('socket.', 'urllib.', 'http.client.', 'subprocess.', 'os.exec',
                         'os.spawn', 'os.system', 'os.posix_spawn')):
        blocked.append(event)
        raise AssertionError(event)

sys.addaudithook(guard)
sys.argv = sys.argv[1:]
sys.path.insert(0, str(Path(sys.argv[0]).parent))
try:
    runpy.run_path(sys.argv[0], run_name='__main__')
finally:
    assert not blocked, blocked
"""


class OfflineCliTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        shutil.copytree(ROOT / "scripts", self.repo / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        self.home = self.root / "home"
        self.home.mkdir()
        self.inputs = self.root / "本地 字体"
        self.inputs.mkdir()
        self.latin = self.inputs / "Latin Regular.ttf"
        self.cjk = self.inputs / "中文.ttf"
        make_test_font(self.latin, set(range(32, 127)) | {0xE001, 0xF0001}, 600, True)
        make_test_font(self.cjk, {0x4E2D, 0xFF01, 0xFFA1}, 1000)
        self.manifest = self.inputs / "DeskMono.json"
        self.document = {
            "recipe": {
                "family": "DeskMono", "postscript_prefix": "DeskMono",
                "latin": "latin", "cjk": "cjk", "styles": {"Regular": {}},
                "cjk_ranges": [[11904, 40959], [63744, 64255], [65040, 65055],
                               [65072, 65103], [65280, 65519], [131072, 205743]],
            },
            "sources": {
                "latin": {"fonts": {"Regular": self.latin.name}},
                "cjk": {"fonts": {"Regular": self.cjk.name}},
            },
        }
        self.manifest.write_text(json.dumps(self.document))
        self.local = ["--recipe-file", self.manifest]
        self.pair = ["--latin", self.latin.relative_to(self.root), "--cjk", self.cjk, "--name", "DeskMono"]
        self.output = self.root / "new" / "result"

    def start(self, *arguments):
        return subprocess.Popen(
            [sys.executable, "-B", "-I", "-c", OFFLINE_RUNNER, self.repo / "scripts/fonts.py", "build", *arguments],
            cwd=self.root, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env={"HOME": str(self.home), "PATH": "", "SOURCE_DATE_EPOCH": "1740000000"},
        )

    def run_build(self, *arguments, expected=0):
        with self.start(*arguments) as process:
            stdout, stderr = process.communicate(timeout=30)
            self.assertEqual(process.returncode, expected, (stdout, stderr))
            self.assertNotIn("Traceback", stderr)
            return stderr if expected else stdout

    def test_local_ignores_missing_or_broken_catalogs_and_cache(self):
        self.run_build(*self.local)
        self.assertTrue((self.home / "font-builds/DeskMono/build.json").is_file())
        (self.repo / "catalog").mkdir()
        for name in ("recipes", "sources"):
            (self.repo / "catalog" / f"{name}.json").write_text("{")
        self.run_build(*self.local, "--output", self.output)
        self.assertTrue((self.output / "build.json").is_file())
        self.assertFalse((self.home / ".cache").exists())

    def test_output_link_never_redirects_a_build(self):
        shutil.copytree(ROOT / "catalog", self.repo / "catalog")
        self.output.parent.mkdir()
        target = self.root / "elsewhere"
        self.output.symlink_to(target, target_is_directory=True)
        self.assertIn("符号链接", self.run_build(*self.local, "--output", self.output, expected=1))
        self.assertTrue(self.output.is_symlink())
        self.assertFalse(target.exists())

    def test_existing_outputs_and_concurrent_publishers(self):
        shutil.copytree(ROOT / "catalog", self.repo / "catalog")
        self.output.mkdir(parents=True)
        self.run_build(*self.local, "--output", self.output, expected=1)
        self.assertEqual(list(self.output.iterdir()), [])
        self.output.rmdir()
        self.output.write_text("keep")
        self.run_build(*self.local, "--output", self.output, expected=1)
        self.assertEqual(self.output.read_text(), "keep")
        self.output.unlink()
        with self.start(*self.local, "--output", self.output) as first, self.start(
            *self.local, "--output", self.output
        ) as second:
            results = [process.communicate(timeout=30) for process in (first, second)]
            self.assertEqual(sorted([first.returncode, second.returncode]), [0, 1], results)
            self.assertIn("已存在", "".join(stderr for stdout, stderr in results))
        self.assertTrue((self.output / "DeskMono-Regular.ttf").is_file())
        self.assertEqual(list(self.output.parent.iterdir()), [self.output])

    def test_builtin_missing_cache_names_source_without_fetching(self):
        shutil.copytree(ROOT / "catalog", self.repo / "catalog")
        cache = self.root / "empty cache"
        message = self.run_build("personal-cjk-mono", "--cache-dir", cache, "--output", self.output, expected=1)
        self.assertIn("download jetbrains-mono", message)
        self.assertIn("--cache-dir", message)
        self.assertFalse(cache.exists())
        self.assertFalse(self.output.exists())

    def test_builtin_and_local_previews_agree_without_writing_cache(self):
        cache = self.root / "read only"
        catalog = self.repo / "catalog"
        catalog.mkdir()
        sources = self.document["sources"]
        for role, path in (("latin", self.latin), ("cjk", self.cjk)):
            directory = cache / role
            directory.mkdir(parents=True)
            copy = directory / path.name
            shutil.copyfile(path, copy)
            sources[role]["artifacts"] = [{"file": path.name, "sha256": hashlib.sha256(copy.read_bytes()).hexdigest()}]
        (catalog / "sources.json").write_text(json.dumps(sources))
        (catalog / "recipes.json").write_text(json.dumps({"demo": self.document["recipe"]}))
        arguments = ["--dry-run", "--output", self.output]
        local = self.run_build(*self.local, *arguments)
        before = {path: path.stat().st_mtime_ns for path in cache.rglob("*")}
        self.assertEqual(self.run_build("demo", "--cache-dir", cache, *arguments), local)
        self.assertEqual(before, {path: path.stat().st_mtime_ns for path in cache.rglob("*")})
        (cache / "latin" / self.latin.name).write_bytes(b"changed")
        message = self.run_build("demo", "--cache-dir", cache, *arguments, expected=1)
        self.assertIn("摘要不符", message)
        self.assertIn("download latin", message)
        self.assertFalse(self.output.parent.exists())

    def test_preview_checks_coverage_licenses_and_optional_digests(self):
        for field, value, message in (
            ("cjk_ranges", [[0x3400, 0x3401]], "不包含"),
            ("license_files", ["missing.txt"], "不存在"),
            ("fonts", {"Regular": {"file": self.latin.name, "sha256": None}}, "sha256"),
        ):
            with self.subTest(field=field):
                document = json.loads(json.dumps(self.document))
                section = document["recipe"] if field == "cjk_ranges" else document["sources"]["latin"]
                section[field] = value
                self.manifest.write_text(json.dumps(document))
                for flags in (["--dry-run"], []):
                    failure = self.run_build(*self.local, "--output", self.output, *flags, expected=1)
                    self.assertIn(message, failure)
                    self.assertFalse(self.output.parent.exists())

    def test_dry_run_validates_the_inputs_without_publishing(self):
        summary = self.run_build(*self.local, "--output", self.output, "--dry-run")
        for item in ("预检", "Regular", "400", self.latin.name, self.cjk.name, "CJK 3", str(self.output)):
            self.assertIn(item, summary)
        self.assertFalse(self.output.parent.exists())
        self.assertFalse((self.home / ".cache").exists())
        self.document["recipe"]["styles"]["Regular"]["latin_axes"] = {"wght": 450}
        self.manifest.write_text(json.dumps(self.document))
        message = self.run_build(*self.local, "--dry-run", expected=1)
        self.assertIn("静态字体", message)
        self.assertFalse((self.home / "font-builds").exists())

    def test_pair_and_equivalent_json_produce_identical_results(self):
        self.run_build(*self.local, "--output", self.output)
        expected = json.loads((self.output / "build.json").read_text())
        self.assertEqual(expected["license"], "NOASSERTION")
        self.assertEqual(expected["outputs"][0]["private_use_characters"], 2)
        self.run_build(*self.pair, "--dry-run")
        self.assertFalse((self.home / "font-builds").exists())
        for count in (1, 2):
            self.run_build(*self.pair)
            results = list((self.home / "font-builds").glob("DeskMono-*/build.json"))
            self.assertEqual(len(results), count)
            for report in results:
                self.assertEqual(json.loads(report.read_text()), expected)
                self.assertNotIn(str(self.root), report.read_text())
        self.run_build(*self.pair, "--output", self.output, expected=1)

    def test_incomplete_or_mixed_modes_are_usage_errors(self):
        for arguments in ([], self.pair[:-2], self.pair[2:], self.local + self.pair,
                          ["personal-cjk-mono", *self.pair], ["personal-cjk-mono", *self.local]):
            with self.subTest(arguments=arguments):
                self.run_build(*arguments, expected=2)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_pair_requires_regular_fonts_and_valid_name(self):
        from fontTools.ttLib import TTFont

        self.assertIn("postscript_prefix", self.run_build(*self.pair[:-1], "../unsafe", expected=1))
        for weight, italic in ((700, False), (400, True)):
            with TTFont(self.latin) as font:
                font["OS/2"].usWeightClass = weight
                font["OS/2"].fsSelection = 1 if italic else 32
                font["head"].macStyle = 2 if italic else 1
                font.save(self.latin)
            self.assertIn("--recipe-file", self.run_build(*self.pair, "--dry-run", expected=1))
            self.assertIn("--recipe-file", self.run_build(*self.pair, expected=1))
        self.assertFalse((self.home / "font-builds").exists())
