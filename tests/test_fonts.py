import bz2
import gzip
import io
import json
import lzma
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts import downloads, fonts, inputs


ROOT = Path(__file__).resolve().parent.parent


class BoundaryTests(unittest.TestCase):
    def test_repository_and_children_cannot_hold_fonts(self):
        for path in (ROOT, ROOT / "ignored-font-cache"):
            with self.subTest(path=path):
                with self.assertRaisesRegex(fonts.FontError, "仓库外"):
                    inputs.outside_repository(path)

    def test_symlink_into_repository_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            link = Path(temporary) / "linked"
            link.symlink_to(ROOT, target_is_directory=True)
            with self.assertRaisesRegex(fonts.FontError, "仓库外"):
                inputs.outside_repository(link / "cache")

    def test_directory_identity_controls_repository_boundary(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve() / "Workbench"
            root.mkdir()
            alias = root.with_name("WORKBENCH")
            with patch.object(inputs, "ROOT", root):
                if alias.exists() and alias.samefile(root):
                    with self.assertRaisesRegex(fonts.FontError, "仓库外"):
                        inputs.outside_repository(alias / "missing" / "build")
                else:
                    alias.mkdir()
                    self.assertEqual(inputs.outside_repository(alias / "build"), alias / "build")

    def test_unsafe_member_names_are_rejected(self):
        for name in ("../file", "/absolute", "nested/../../file", "nested\\file"):
            with self.subTest(name=name):
                with self.assertRaises(fonts.FontError):
                    inputs.safe_relative(name)

    def test_unknown_source_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(fonts.FontError, "未知来源"):
                downloads.prepare_source("unknown-source", fonts.catalog("sources"), Path(temporary), online=False)

    def test_unknown_recipe_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(fonts.FontError, "未知配方"):
                fonts.build("unknown-recipe", fonts.catalog("recipes"), fonts.catalog("sources"), Path(temporary), Path(temporary) / "result")

    def test_existing_output_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "result"
            output.mkdir()
            sentinel = output / "keep.txt"
            sentinel.write_text("keep")
            with self.assertRaisesRegex(fonts.FontError, "已存在"):
                fonts.build("personal-cjk-mono", fonts.catalog("recipes"), fonts.catalog("sources"), Path(temporary), output)
            self.assertEqual(sentinel.read_text(), "keep")


class GlyphTests(unittest.TestCase):
    def test_shared_fullwidth_and_halfwidth_glyphs_are_separated(self):
        from fontTools.fontBuilder import FontBuilder
        from fontTools.pens.ttGlyphPen import TTGlyphPen

        builder = FontBuilder(1000, isTTF=True)
        builder.setupGlyphOrder([".notdef", "shared"])
        builder.setupCharacterMap({0x3131: "shared", 0xFFA1: "shared"})
        empty = TTGlyphPen(None)
        outline = TTGlyphPen(None)
        outline.moveTo((0, 0))
        outline.lineTo((1000, 0))
        outline.lineTo((1000, 700))
        outline.lineTo((0, 700))
        outline.closePath()
        builder.setupGlyf({".notdef": empty.glyph(), "shared": outline.glyph()})
        builder.setupHorizontalMetrics({".notdef": (1000, 0), "shared": (1000, 0)})
        fonts.center_cjk(builder.font, 600)
        cmap = builder.font.getBestCmap()
        self.assertEqual(len(builder.font["glyf"]), 3)
        self.assertNotEqual(cmap[0x3131], cmap[0xFFA1])
        self.assertEqual(builder.font["hmtx"][cmap[0x3131]][0], 1200)
        self.assertEqual(builder.font["hmtx"][cmap[0xFFA1]][0], 600)
        self.assertEqual(builder.font["glyf"][cmap[0x3131]].xMin, 100)
        self.assertEqual(builder.font["glyf"][cmap[0xFFA1]].xMin, 0)
        self.assertEqual(builder.font["glyf"][cmap[0xFFA1]].xMax, 600)


def make_test_font(path, codepoints, advance, ligatures=False):
    from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    cmap = {codepoint: f"uni{codepoint:04X}" for codepoint in sorted(codepoints)}
    glyph_order = [".notdef", *cmap.values()]
    if ligatures:
        glyph_order.append("f_i")
    outlines = {}
    for index, name in enumerate(glyph_order):
        pen = TTGlyphPen(None)
        if name != ".notdef":
            pen.moveTo((20 + index, 0))
            pen.lineTo((advance - 20, 0))
            pen.lineTo((advance - 20, 700))
            pen.lineTo((20 + index, 700))
            pen.closePath()
        outlines[name] = pen.glyph()
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(glyph_order)
    builder.setupCharacterMap(cmap)
    builder.setupGlyf(outlines)
    builder.setupHorizontalMetrics({name: (advance, 0) for name in glyph_order})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({
        "familyName": "Synthetic Input",
        "styleName": "Regular",
        "uniqueFontIdentifier": "SyntheticInput-Regular",
        "fullName": "Synthetic Input Regular",
        "psName": "SyntheticInput-Regular",
        "copyright": "Synthetic test fixture",
        "licenseDescription": "Synthetic source notice",
    })
    builder.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
    builder.setupPost()
    builder.setupMaxp()
    if ligatures:
        addOpenTypeFeaturesFromString(builder.font, "feature liga { sub uni0066 uni0069 by f_i; } liga;")
    builder.save(path)


class CompositionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.icons = {0xE001, 0xF0001, 0x100001}
        make_test_font(self.directory / "latin.ttf", set(range(32, 127)) | self.icons | {0xFF01}, 600, True)
        make_test_font(self.directory / "cjk.ttf", {0x4E2D, 0xFF01, 0xFFA1}, 1000)
        self.recipe = {
            "family": "Synthetic Composite",
            "postscript_prefix": "SyntheticComposite",
            "latin": "latin",
            "cjk": "cjk",
            "cjk_ranges": [[0x4E00, 0x4EFF], [0xFF00, 0xFFFF]],
        }
        self.sources = {
            "latin": {
                "license": "LicenseRef-Synthetic",
                "metadata": {"modification": "unresolved"},
                "fonts": {style: "latin.ttf" for style in fonts.STYLES},
            },
            "cjk": {"fonts": {style: "cjk.ttf" for style in fonts.STYLES}},
        }
        self.manifest = self.directory / "recipe.json"
        self.output = self.directory / "result"

    def build(self):
        self.manifest.write_text(json.dumps({
            "recipe": self.recipe, "sources": self.sources,
        }), encoding="utf-8")
        with patch.object(downloads.urllib.request, "urlopen") as request:
            report = fonts.build_local(self.manifest, self.output)
        request.assert_not_called()
        return report

    def test_local_build_preserves_icons_ligatures_and_notices_without_license_gate(self):
        from fontTools.ttLib import TTFont

        notice = self.directory / "terms.txt"
        notice.write_text("Synthetic terms", encoding="utf-8")
        self.sources["latin"]["license_files"] = [{
            "file": notice.name, "sha256": fonts.digest_file(notice),
        }]
        report = self.build()
        self.assertEqual(len(report["outputs"]), 4)
        self.assertEqual(report["license"], "NOASSERTION")
        self.assertFalse(report["license_checked"])
        self.assertEqual(report["sources"]["cjk"]["license"], "NOASSERTION")
        self.assertEqual(report["sources"]["latin"]["metadata"]["modification"], "unresolved")
        for result in report["outputs"]:
            self.assertEqual(result["private_use_characters"], 3)
            self.assertIn("liga", result["features"]["GSUB"])
            with TTFont(self.output / result["file"]) as font:
                cmap = font.getBestCmap()
                self.assertEqual(font["hmtx"][cmap[0x4E2D]][0], 1200)
                self.assertEqual(font["hmtx"][cmap[0xFF01]][0], 1200)
                self.assertEqual(font["hmtx"][cmap[0xFFA1]][0], 600)
                self.assertIn("Synthetic test fixture", font["name"].getDebugName(0))
                self.assertNotIn("Open Font License", font["name"].getDebugName(13))
                self.assertIsNone(font["name"].getDebugName(14))
                ligatures = font["GSUB"].table.LookupList.Lookup[0].SubTable[0].ligatures
                self.assertEqual(ligatures[cmap[ord("f")]][0].Component, [cmap[ord("i")]])
        copied = report["sources"]["latin"]["license_files"][0]["copied_as"]
        self.assertEqual((self.output / "licenses" / copied).read_text(), "Synthetic terms")
        recorded = json.loads((self.output / "build.json").read_text())
        self.assertEqual(recorded, report)
        self.assertNotIn(str(self.directory), json.dumps(recorded))
        self.assertIn("Synthetic source notice", recorded["sources"]["latin"]["fonts"]["Regular"]["notices"]["13"])

    def test_explicit_output_license_requires_both_fields(self):
        for declaration in ({}, {"id": "OFL-1.1"}, {"notice": "Custom terms"}, {"url": "https://example.org"}):
            with self.subTest(declaration=declaration):
                self.output = self.directory / f"result-{next(iter(declaration), 'empty')}"
                self.recipe["output_license"] = declaration
                with self.assertRaisesRegex(fonts.FontError, "output_license"):
                    self.build()
                self.assertFalse(self.output.exists())

    def test_custom_output_license_matches_embedded_notice(self):
        from fontTools.ttLib import TTFont

        self.recipe["styles"] = {"Regular": {}}
        declaration = {"id": "LicenseRef-Custom", "notice": "Custom terms", "url": "https://example.org"}
        self.recipe["output_license"] = declaration
        report = self.build()
        self.assertEqual(report["license"], declaration["id"])
        self.assertEqual(report["license_declaration"], declaration)
        with TTFont(self.output / report["outputs"][0]["file"]) as font:
            self.assertEqual(font["name"].getDebugName(13), declaration["notice"])
            self.assertEqual(font["name"].getDebugName(14), declaration["url"])

    def test_each_style_uses_only_its_own_copyrights_and_embedding_flags(self):
        from fontTools.ttLib import TTFont

        self.recipe["styles"] = {"Regular": {}, "Bold": {}}
        for role, style, flags in (
            ("latin", "Regular", 0x0104), ("cjk", "Regular", 0x0208),
            ("latin", "Bold", 8), ("cjk", "Bold", 2),
        ):
            name = f"{role}-{style}.ttf"
            with TTFont(self.directory / f"{role}.ttf") as font:
                font["name"].removeNames(nameID=0)
                font["name"].setName(f"{role} {style}", 0, 3, 1, 0x409)
                font["OS/2"].fsType = flags
                font.save(self.directory / name)
            self.sources[role]["fonts"][style] = name
            self.sources[role]["fonts"]["Italic"] = "missing.ttf"
        report = self.build()
        for source in report["sources"].values():
            self.assertEqual(set(source["fonts"]), {"Regular", "Bold"})
        for style, expected in (("Regular", 0x0304), ("Bold", 2)):
            with TTFont(self.output / f"SyntheticComposite-{style}.ttf") as font:
                self.assertEqual(font["name"].getDebugName(0), f"cjk {style}\nlatin {style}")
                self.assertEqual(font["OS/2"].fsType, expected)

    def test_embedding_permissions_across_table_versions(self):
        from fontTools.ttLib import TTFont

        self.recipe["styles"] = {"Regular": {}}
        for latin, cjk, version, expected in (
            (4, 8, 3, 4), (8, 4, 3, 4), (8, 0, 3, 8), (0, 0, 3, 0),
            (0x0100, 8, 3, 0x0108), (0x010C, 0, 2, 0x0108), (0x010C, 0, 1, 8),
        ):
            with self.subTest(latin=latin, cjk=cjk, version=version):
                self.output = self.directory / f"result-{latin}-{cjk}-{version}"
                for role, flags in (("latin", latin), ("cjk", cjk)):
                    path = self.directory / f"{role}.ttf"
                    with TTFont(path) as font:
                        font["OS/2"].version = version
                        font["OS/2"].fsType = flags
                        font.save(path)
                report = self.build()
                entry = report["outputs"][0]
                self.assertEqual(entry["fsType"], expected)
                with TTFont(self.output / entry["file"]) as font:
                    self.assertEqual(font["OS/2"].fsType, expected)

    def test_embedding_flag_change_before_validation_discards_output(self):
        from fontTools.ttLib import TTFont

        self.recipe["styles"] = {"Regular": {}}
        validate = fonts.validate_output

        def change_flags(path, *args, **kwargs):
            with TTFont(path) as font:
                font["OS/2"].fsType ^= 0x0100
                font.save(path)
            return validate(path, *args, **kwargs)

        with patch.object(fonts, "validate_output", change_flags):
            with self.assertRaisesRegex(fonts.FontError, "fsType"):
                self.build()
        self.assertFalse(self.output.exists())

    def test_shared_source_keeps_both_roles_and_skips_other_inputs(self):
        self.recipe["styles"] = {"Regular": {"latin": "Latin", "cjk": "Chinese"}}
        self.recipe["cjk"] = "latin"
        self.sources["latin"]["fonts"] = {"Latin": "latin.ttf", "Chinese": "cjk.ttf", "Unused": "absent.ttf"}
        report = self.build()
        self.assertEqual(set(report["sources"]["latin"]["fonts"]), {"Latin", "Chinese"})

    def test_fonts_and_archives_are_not_license_materials(self):
        self.recipe["styles"] = {"Regular": {}}
        (self.directory / "terms.txt").write_bytes((self.directory / "latin.ttf").read_bytes())
        with zipfile.ZipFile(self.directory / "archive.txt", "w") as archive:
            archive.writestr("notice", b"notice")
        for name in ("latin.ttf", "terms.txt", "archive.txt"):
            with self.subTest(name=name):
                self.output = self.directory / f"result-{name}"
                self.sources["latin"]["license_files"] = [name]
                with self.assertRaisesRegex(fonts.FontError, "许可材料"):
                    self.build()
                self.assertFalse(self.output.exists())

    def test_license_material_rejects_empty_files_and_disguised_archives(self):
        self.recipe["styles"] = {"Regular": {}}
        notice = self.directory / "terms.txt"
        self.sources["latin"]["license_files"] = [notice.name]
        original = self.directory / "latin.ttf"
        data = original.read_bytes()
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as archive:
            archive.add(original, arcname=original.name)
        for kind, content in (
            ("empty", b""), ("gzip", gzip.compress(data)), ("bzip2", bz2.compress(data)),
            ("xz", lzma.compress(data)), ("tar", buffer.getvalue()),
            ("7z", b"7z\xbc\xaf\x27\x1c\x00\x04"), ("rar", b"Rar!\x1a\x07\x01\x00"),
        ):
            with self.subTest(kind=kind):
                self.output = self.directory / f"result-{kind}"
                notice.write_bytes(content)
                with self.assertRaisesRegex(fonts.FontError, "许可材料"):
                    self.build()
                self.assertFalse(self.output.exists())
                self.assertFalse(list(self.directory.glob(".font-build-*")))

    def test_text_and_pdf_notices_are_preserved(self):
        self.recipe["styles"] = {"Regular": {}}
        materials = {"terms.txt": b"BZh license terms", "notice.pdf": b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n%%EOF\n"}
        for name, content in materials.items():
            (self.directory / name).write_bytes(content)
        self.sources["latin"]["license_files"] = list(materials)
        report = self.build()
        for entry in report["sources"]["latin"]["license_files"]:
            self.assertEqual((self.output / "licenses" / entry["copied_as"]).read_bytes(), materials[entry["file"]])

    def test_builtin_rejects_empty_license_inside_verified_package(self):
        self.recipe["styles"] = {"Regular": {}}
        for role, source in self.sources.items():
            directory = self.directory / role
            directory.mkdir()
            path = self.directory / f"{role}.ttf"
            package = directory / "inputs.zip"
            with zipfile.ZipFile(package, "w") as archive:
                archive.write(path, path.name)
                archive.writestr("OFL.txt", b"")
            source["license_files"] = ["OFL.txt"]
            source["artifacts"] = [{
                "file": package.name, "sha256": fonts.digest_file(package), "extract": [path.name, "OFL.txt"],
            }]
        with self.assertRaisesRegex(fonts.FontError, "许可材料"):
            fonts.build("example", {"example": self.recipe}, self.sources, self.directory, self.output)
        self.assertFalse(self.output.exists())

    def test_font_collections_are_rejected_even_when_renamed(self):
        from fontTools.ttLib import TTCollection, TTFont

        self.recipe["styles"] = {"Regular": {}}
        with TTFont(self.directory / "latin.ttf") as font:
            collection = TTCollection()
            collection.fonts = [font]
            for name in ("latin.ttc", "latin.OTC", "renamed.ttf"):
                with self.subTest(name=name):
                    collection.save(self.directory / name)
                    self.sources["latin"]["fonts"]["Regular"] = name
                    with self.assertRaisesRegex(fonts.FontError, "字体集合") as error:
                        self.build()
                    self.assertIn(name, str(error.exception))
                    self.assertFalse(self.output.exists())

    @patch.dict("os.environ", SOURCE_DATE_EPOCH="1740000000")
    def test_builtin_and_local_inputs_use_the_same_composition_core(self):
        local = self.build()
        for role, source in self.sources.items():
            directory = self.directory / role
            directory.mkdir()
            path = directory / f"{role}.ttf"
            path.write_bytes((self.directory / path.name).read_bytes())
            source["artifacts"] = [{"file": path.name, "sha256": fonts.digest_file(path)}]
        builtin = fonts.build(
            "example", {"example": self.recipe}, self.sources,
            self.directory, self.directory / "builtin-result",
        )
        self.assertEqual(local["outputs"], builtin["outputs"])
        self.assertEqual(local["sources"], builtin["sources"])

    def test_builtin_only_reads_selected_artifacts_and_archive_members(self):
        self.recipe["styles"] = {"Regular": {}}
        for role, source in self.sources.items():
            directory = self.directory / role
            directory.mkdir()
            source["fonts"]["Bold"] = "absent.ttf"
            path = self.directory / f"{role}.ttf"
            package = directory / "fonts.zip"
            with zipfile.ZipFile(package, "w") as archive:
                archive.write(path, path.name)
            source["artifacts"] = [
                {"file": package.name, "sha256": fonts.digest_file(package), "extract": [path.name, "absent.ttf"]},
                {"file": "unused.ttf", "sha256": "0" * 64},
            ]
        report = fonts.build("example", {"example": self.recipe}, self.sources, self.directory, self.output)
        for source in report["sources"].values():
            self.assertEqual(list(source["fonts"]), ["Regular"])

    def test_builtin_build_is_pinned_across_cache_replacement(self):
        self.recipe["styles"] = {"Regular": {}}
        for role, source in self.sources.items():
            directory = self.directory / role
            directory.mkdir()
            name = f"{role}.ttf"
            path = directory / name
            path.write_bytes((self.directory / name).read_bytes())
            notice = directory / "terms.txt"
            notice.write_bytes(b"version one")
            source["version"] = "1"
            source["license_files"] = [notice.name]
            if role == "latin":
                archive = directory / "original.zip"
                with zipfile.ZipFile(archive, "w") as package:
                    package.write(path, path.name)
                    package.write(notice, notice.name)
                source["artifacts"] = [{
                    "file": archive.name, "sha256": fonts.digest_file(archive),
                    "extract": [path.name, notice.name],
                }]
            else:
                source["artifacts"] = [
                    {"file": item.name, "sha256": fonts.digest_file(item)} for item in (path, notice)
                ]
        prepare = inputs.snapshot_cached_source

        def refresh_cache(source_id, *args, **kwargs):
            prepared = prepare(source_id, *args, **kwargs)
            directory = self.directory / source_id
            (directory / "terms.txt").write_bytes(b"version two")
            if source_id == "cjk":
                make_test_font(directory / "cjk.ttf", {0x4E01}, 1000)
            return prepared

        with patch.object(inputs, "snapshot_cached_source", refresh_cache):
            report = fonts.build("example", {"example": self.recipe}, self.sources, self.directory, self.output)
        for role, source in report["sources"].items():
            original = self.directory / f"{role}.ttf"
            self.assertEqual(source["fonts"]["Regular"]["sha256"], fonts.digest_file(original))
            copied = self.output / "licenses" / source["license_files"][0]["copied_as"]
            self.assertEqual(copied.read_bytes(), b"version one")
        self.assertFalse(list(self.directory.glob(".font-build-*")))

    def test_builtin_rejects_external_inputs_before_digest(self):
        original = self.directory / "latin.ttf"
        self.recipe["styles"] = {"Regular": {}}
        self.sources["latin"]["artifacts"] = []
        self.sources["latin"]["fonts"] = {"Regular": str(original)}
        with patch.object(inputs, "digest_file", wraps=fonts.digest_file) as digest:
            with self.assertRaisesRegex(fonts.FontError, "不安全"):
                fonts.build("example", {"example": self.recipe}, self.sources, self.directory, self.output)
            digest.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_builtin_checks_copied_bytes_against_catalog(self):
        directory = self.directory / "latin"
        directory.mkdir()
        original = directory / "latin.ttf"
        original.write_bytes((self.directory / original.name).read_bytes())
        self.sources["latin"]["artifacts"] = [{"file": original.name, "sha256": fonts.digest_file(original)}]
        copyfile = inputs.shutil.copyfile

        def interrupted_copy(source, destination):
            copyfile(source, destination)
            if source == original.resolve():
                destination.write_bytes(b"changed")

        with patch.object(inputs.shutil, "copyfile", interrupted_copy):
            with self.assertRaisesRegex(fonts.FontError, "摘要不符"):
                fonts.build("example", {"example": self.recipe}, self.sources, self.directory, self.output)
        self.assertFalse(self.output.exists())
        self.assertFalse(list(self.directory.glob(".font-build-*")))

    def test_latin_priority_keeps_overlapping_character_at_single_width(self):
        from fontTools.ttLib import TTFont

        self.recipe["conflict_priority"] = "latin"
        self.recipe["styles"] = {"Regular": {}}
        self.build()
        with TTFont(self.output / "SyntheticComposite-Regular.ttf") as font:
            self.assertEqual(font["hmtx"][font.getBestCmap()[0xFF01]][0], 600)
            self.assertEqual(font["hmtx"][font.getBestCmap()[0x4E2D]][0], 1200)

    def test_bad_input_digest_does_not_create_output(self):
        self.sources["latin"]["fonts"]["Regular"] = {"file": "latin.ttf", "sha256": "0" * 64}
        with self.assertRaisesRegex(fonts.FontError, "摘要不符"):
            self.build()
        self.assertFalse(self.output.exists())

    def test_explicit_digest_must_be_valid_for_fonts_and_licenses(self):
        self.recipe["styles"] = {"Regular": {}}
        notice = self.directory / "terms.txt"
        notice.write_text("Synthetic license")
        source = self.sources["latin"]
        for field, path in (("fonts", self.directory / "latin.ttf"), ("license_files", notice)):
            specification = {"file": path.name}
            if field == "fonts":
                source["fonts"]["Regular"] = specification
            else:
                source[field] = [specification]
            for value in (None, "", "a" * 63, "a" * 65, "g" * 64, 42, False, "0" * 64):
                with self.subTest(field=field, value=value):
                    specification["sha256"] = value
                    self.output = self.directory / f"bad-{field}-{value}"
                    with self.assertRaisesRegex(fonts.FontError, "摘要不符" if value == "0" * 64 else "sha256"):
                        self.build()
                    self.assertFalse(self.output.exists())
            specification["sha256"] = fonts.digest_file(path).upper()
        self.output = self.directory / "valid"
        report = self.build()["sources"]["latin"]
        self.assertEqual(report["fonts"]["Regular"]["sha256"], fonts.digest_file(self.directory / "latin.ttf"))
        self.assertEqual(report["license_files"][0]["sha256"], fonts.digest_file(notice))

    def test_build_uses_one_snapshot_for_fonts_and_notices(self):
        from fontTools.ttLib import TTFont

        notice = self.directory / "terms.txt"
        notice.write_bytes(b"initial")
        chinese = self.directory / "cjk.ttf"
        initial_digest = fonts.digest_file(chinese)
        self.sources["cjk"]["license_files"] = [{"file": notice.name, "sha256": fonts.digest_file(notice)}]
        self.sources["cjk"]["fonts"] = {"Variable": {"file": chinese.name, "sha256": initial_digest}}
        self.recipe["styles"] = {"Regular": {}, "Bold": {}}
        open_instance = fonts.open_instance

        def update_originals(*args, **kwargs):
            if notice.read_bytes() == b"initial":
                notice.write_bytes(b"updated")
                make_test_font(chinese, {0x4E01}, 1000)
            return open_instance(*args, **kwargs)

        with patch.object(fonts, "open_instance", side_effect=update_originals):
            report = self.build()
        source = report["sources"]["cjk"]
        self.assertNotEqual(fonts.digest_file(chinese), initial_digest)
        self.assertEqual(source["fonts"]["Variable"]["sha256"], initial_digest)
        record = source["license_files"][0]
        copied = self.output / "licenses" / record["copied_as"]
        self.assertEqual(fonts.digest_file(copied), record["sha256"])
        self.assertEqual(copied.read_bytes(), b"initial")
        for entry in report["outputs"]:
            with TTFont(self.output / entry["file"]) as font:
                self.assertIn(0x4E2D, font.getBestCmap())
                self.assertNotIn(0x4E01, font.getBestCmap())
        self.assertFalse(list(self.directory.glob(".font-build-*")))

    def test_input_change_during_snapshot_discards_build(self):
        original = self.directory / "cjk.ttf"
        copyfile = inputs.shutil.copyfile

        def interrupted_copy(source, destination):
            if source == original.resolve():
                original.write_bytes(b"changed during copy")
            return copyfile(source, destination)

        with patch.object(inputs.shutil, "copyfile", side_effect=interrupted_copy):
            with self.assertRaisesRegex(fonts.FontError, "建立快照时输入已变化"):
                self.build()
        self.assertFalse(self.output.exists())
        self.assertFalse(list(self.directory.glob(".font-build-*")))

    def test_latin_variable_weight_rounds_to_truetype_coordinates(self):
        from fontTools.fontBuilder import FontBuilder
        from fontTools.ttLib import TTFont
        from fontTools.ttLib.tables.TupleVariation import TupleVariation

        path = self.directory / "latin.ttf"
        with TTFont(path) as latin:
            builder = FontBuilder(font=latin)
            builder.setupFvar([("wght", 400, 400, 800, "Weight")], [])
            deltas = [(0, 0), (13, 0), (13, 0)] + [(0, 0)] * 5
            builder.setupGvar({"uni0041": [TupleVariation({"wght": (0, 1, 1)}, deltas)]})
            builder.save(path)
        self.recipe["styles"] = {"Regular": {"latin_axes": {"wght": 500}}, "Bold": {}}
        self.build()
        for style, expected_maximum in (("Regular", 583), ("Bold", 590)):
            with TTFont(self.output / f"SyntheticComposite-{style}.ttf") as font:
                self.assertNotIn("fvar", font)
                self.assertEqual(font["OS/2"].usWeightClass, fonts.STYLES[style])
                self.assertEqual(font["glyf"][font.getBestCmap()[65]].xMax, expected_maximum)

    def test_changed_ascii_outline_still_fails_after_merging(self):
        from fontTools.merge import Merger

        original = Merger.merge

        def change_outline(merger, paths):
            font = original(merger, paths)
            glyph = font["glyf"][font.getBestCmap()[65]]
            glyph.coordinates[1] = (500, 100)
            return font

        with patch.object(Merger, "merge", change_outline):
            with self.assertRaisesRegex(fonts.FontError, "轮廓发生变化"):
                self.build()
        self.assertFalse(self.output.exists())

    def test_nonspacing_marks_do_not_advance_the_text_cursor(self):
        from fontTools.ttLib import TTFont

        marks = {0x302A, 0x302B, 0x3099, 0x309A}
        path = self.directory / "cjk.ttf"
        make_test_font(path, marks | {0x4E2D, 0xFFA1}, 1000)
        with TTFont(path) as font:
            for codepoint in marks:
                font["hmtx"][font.getBestCmap()[codepoint]] = (0, 0)
            font.save(path)
        self.recipe["cjk_ranges"].append([0x3000, 0x30FF])
        self.recipe["styles"] = {"Regular": {}}
        self.build()
        with TTFont(self.output / "SyntheticComposite-Regular.ttf") as font:
            cmap = font.getBestCmap()
            for codepoint in marks:
                self.assertEqual(font["hmtx"][cmap[codepoint]], (0, 0))
            self.assertEqual(font["hmtx"][cmap[0x4E2D]][0], 1200)
            self.assertEqual(font["hmtx"][cmap[0xFFA1]][0], 600)

    def test_unencoded_mark_ligature_inherits_base_width(self):
        from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
        from fontTools.ttLib import TTFont

        path = self.directory / "cjk.ttf"
        make_test_font(path, {0x3042, 0x3099, 0x4E01}, 1000)
        with TTFont(path) as font:
            for table in font["cmap"].tables:
                table.cmap.pop(0x4E01, None)
            font["hmtx"]["uni3099"] = (0, 0)
            addOpenTypeFeaturesFromString(font, "feature ccmp { sub uni3042 uni3099 by uni4E01; } ccmp;")
            font.save(path)
        self.recipe["cjk_ranges"] = [[0x3000, 0x30FF]]
        self.recipe["styles"] = {"Regular": {}}
        self.build()
        with TTFont(self.output / "SyntheticComposite-Regular.ttf") as font:
            base = font.getBestCmap()[0x3042]
            ligatures = [
                entry.LigGlyph for lookup in font["GSUB"].table.LookupList.Lookup
                for subtable in lookup.SubTable
                for entry in getattr(subtable, "ligatures", {}).get(base, [])
            ]
            self.assertEqual(len(ligatures), 1)
            self.assertEqual(font["hmtx"][ligatures[0]][0], 1200)

    def set_up_cjk_substitutions(self):
        from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
        from fontTools.ttLib import TTFont

        path = self.directory / "cjk.ttf"
        make_test_font(path, {0x4E2D, 0xFFA1, 0x4E01, 0x4E02, 0x4E03, 0x4E04}, 1000)
        with TTFont(path) as font:
            for table in font["cmap"].tables:
                for codepoint in range(0x4E01, 0x4E05):
                    table.cmap.pop(codepoint, None)
            addOpenTypeFeaturesFromString(font, """
                languagesystem DFLT dflt;
                languagesystem hani dflt;
                lookup regional useExtension { sub uni4E01 by uni4E02; } regional;
                feature ccmp { sub uni4E2D by uni4E01; } ccmp;
                feature locl { lookup regional; sub uniFFA1 by uni4E03; } locl;
                feature pwid { sub uni4E2D by uni4E04; } pwid;
            """)
            font.save(path)
        self.recipe["styles"] = {"Regular": {}}

    def single_substitutions(self, font, tag):
        table = font["GSUB"].table
        return {
            base: target
            for record in table.FeatureList.FeatureRecord if record.FeatureTag == tag
            for index in record.Feature.LookupListIndex
            for subtable in table.LookupList.Lookup[index].SubTable
            for base, target in getattr(subtable, "ExtSubTable", subtable).mapping.items()
        }

    def test_default_cjk_substitutions_inherit_cells_but_optional_widths_do_not(self):
        from fontTools.ttLib import TTFont

        self.set_up_cjk_substitutions()
        self.build()
        with TTFont(self.output / "SyntheticComposite-Regular.ttf") as font:
            cmap = font.getBestCmap()
            first = self.single_substitutions(font, "ccmp")[cmap[0x4E2D]]
            local = self.single_substitutions(font, "locl")
            proportional = self.single_substitutions(font, "pwid")[cmap[0x4E2D]]
            self.assertEqual(font["hmtx"][proportional][0], 1000)
            self.assertEqual(font["hmtx"][local[cmap[0xFFA1]]][0], 600)
            self.assertEqual(font["hmtx"][first][0], 1200)
            self.assertEqual(font["hmtx"][local[first]][0], 1200)

    def test_changed_substitute_advance_is_detected_after_merging(self):
        from fontTools.merge import Merger

        self.set_up_cjk_substitutions()
        original = Merger.merge

        def change_advance(merger, paths):
            font = original(merger, paths)
            target = self.single_substitutions(font, "ccmp")[font.getBestCmap()[0x4E2D]]
            font["hmtx"][target] = (999, 0)
            return font

        with patch.object(Merger, "merge", change_advance):
            with self.assertRaisesRegex(fonts.FontError, "替换字形"):
                self.build()
        self.assertFalse(self.output.exists())

    def test_substitution_cannot_merge_full_and_half_width_cells(self):
        from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
        from fontTools.ttLib import TTFont

        path = self.directory / "cjk.ttf"
        with TTFont(path) as font:
            addOpenTypeFeaturesFromString(font, "feature locl { sub uniFFA1 by uni4E2D; } locl;")
            font.save(path)
        self.recipe["styles"] = {"Regular": {}}
        with self.assertRaisesRegex(fonts.FontError, "替换字形对应多个不同字宽"):
            self.build()
        self.assertFalse(self.output.exists())

    def test_local_input_symlink_into_repository_is_rejected(self):
        link = self.directory / "linked.ttf"
        link.symlink_to(ROOT / "requirements.txt")
        self.sources["latin"]["fonts"]["Regular"] = link.name
        with self.assertRaisesRegex(fonts.FontError, "仓库外"):
            self.build()
        self.assertFalse(self.output.exists())

    def test_unsafe_postscript_name_does_not_create_output(self):
        self.recipe["postscript_prefix"] = "../escape"
        with self.assertRaisesRegex(fonts.FontError, "postscript_prefix"):
            self.build()
        self.assertFalse(self.output.exists())

    def test_static_input_rejects_axis_request_without_publishing_partial_output(self):
        self.recipe["styles"] = {"Regular": {}, "Bold": {"cjk_axes": {"wght": 700}}}
        with self.assertRaisesRegex(fonts.FontError, "静态字体"):
            self.build()
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.directory.glob(".font-build-*")), [])

    def test_invalid_icon_width_is_detected(self):
        from fontTools.ttLib import TTFont

        with TTFont(self.directory / "latin.ttf") as font:
            glyph = font.getBestCmap()[0x100001]
            font["hmtx"][glyph] = (1200, 0)
            font.save(self.directory / "latin.ttf")
        with self.assertRaisesRegex(fonts.FontError, "图标不再占单列"):
            self.build()
        self.assertFalse(self.output.exists())

    def test_serializing_loose_input_bounds_preserves_icon_position(self):
        from fontTools.pens.recordingPen import DecomposingRecordingPen
        from fontTools.ttLib import TTFont

        with TTFont(self.directory / "latin.ttf", recalcBBoxes=False) as font:
            glyph = font["glyf"][font.getBestCmap()[0xF0001]]
            glyph.xMin -= 1
            glyph.xMax += 1
            font.save(self.directory / "latin.ttf")
        with TTFont(self.directory / "latin.ttf") as font:
            expected = DecomposingRecordingPen(font.getGlyphSet())
            font.getGlyphSet()[font.getBestCmap()[0xF0001]].draw(expected)
        self.recipe["styles"] = {"Regular": {}}
        self.build()
        with TTFont(self.output / "SyntheticComposite-Regular.ttf") as font:
            actual = DecomposingRecordingPen(font.getGlyphSet())
            font.getGlyphSet()[font.getBestCmap()[0xF0001]].draw(actual)
        self.assertEqual(actual.value, expected.value)


if __name__ == "__main__":
    unittest.main()
