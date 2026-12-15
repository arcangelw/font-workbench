import argparse
import copy
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import secrets
import shutil
import sys
import tempfile
import unicodedata
import zipfile

if __package__:
    from . import inputs, recipes
    from .inputs import FontError, digest_file
    from .recipes import catalog, output_license
else:
    import inputs, recipes
    from inputs import FontError, digest_file
    from recipes import catalog, output_license


STYLES = recipes.STYLES
EMBEDDING_PRIORITY = (2, 4, 8)


def subset_font(font, codepoints):
    from fontTools import subset

    options = subset.Options()
    options.layout_features = ["*"]
    options.name_IDs = ["*"]
    options.name_legacy = True
    options.name_languages = ["*"]
    worker = subset.Subsetter(options=options)
    worker.populate(unicodes=codepoints)
    worker.subset(font)


def cjk_width(codepoint, cell_width):
    if unicodedata.category(chr(codepoint)) in ("Mn", "Me"):
        return 0
    if 0xFF61 <= codepoint <= 0xFFDC or 0xFFE8 <= codepoint <= 0xFFEE:
        return cell_width
    return cell_width * 2


def include_substitution_widths(font, widths):
    from fontTools import subset
    from fontTools.ttLib.tables.otTables import SingleSubst

    if "GSUB" not in font or font["GSUB"].table.LookupList is None:
        return
    table = font["GSUB"].table
    features = table.FeatureList.FeatureRecord if table.FeatureList is not None else []
    indices = [
        index for record in features if record.FeatureTag in ("ccmp", "locl")
        for index in record.Feature.LookupListIndex
    ]
    single_indices = set(table.LookupList.closure_lookups(indices))
    rules = []
    for index, lookup in enumerate(table.LookupList.Lookup):
        for subtable in lookup.SubTable:
            substitution = getattr(subtable, "ExtSubTable", subtable)
            if index in single_indices and isinstance(substitution, SingleSubst):
                rules.extend((base, (), target) for base, target in substitution.mapping.items())
            for base, ligatures in getattr(substitution, "ligatures", {}).items():
                rules.extend((base, entry.Component, entry.LigGlyph) for entry in ligatures if entry.Component)
    while True:
        previous_count = len(widths)
        for base, marks, target in rules:
            if base not in widths or any(widths.get(mark) != 0 for mark in marks):
                continue
            if widths.setdefault(target, widths[base]) != widths[base]:
                raise FontError(f"替换字形对应多个不同字宽：{target}")
        if len(widths) == previous_count:
            break


def center_cjk(font, cell_width):
    from fontTools.pens.recordingPen import DecomposingRecordingPen
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    widths = {}
    assignments = {}
    glyph_order = list(font.getGlyphOrder())
    for codepoint, glyph in list(font.getBestCmap().items()):
        target = cjk_width(codepoint, cell_width)
        key = (glyph, target)
        if key not in assignments:
            variant = glyph
            if glyph in widths:
                variant = f"{glyph}.cell{target}"
                while variant in glyph_order:
                    variant += "_"
                font["glyf"][variant] = copy.deepcopy(font["glyf"][glyph])
                font["hmtx"][variant] = font["hmtx"][glyph]
                if "vmtx" in font:
                    font["vmtx"][variant] = font["vmtx"][glyph]
                glyph_order.append(variant)
            assignments[key] = variant
            widths[variant] = target
        variant = assignments[key]
        for subtable in font["cmap"].tables:
            if subtable.isUnicode() and subtable.cmap.get(codepoint) == glyph:
                subtable.cmap[codepoint] = variant
    font.setGlyphOrder(glyph_order)
    include_substitution_widths(font, widths)
    glyphset = font.getGlyphSet()
    flattened = {}
    for glyph in widths:
        if font["glyf"][glyph].isComposite():
            recording = DecomposingRecordingPen(glyphset)
            glyphset[glyph].draw(recording)
            pen = TTGlyphPen(None)
            recording.replay(pen)
            flattened[glyph] = pen.glyph()
    for glyph, outline in flattened.items():
        font["glyf"][glyph] = outline
    for glyph, target in widths.items():
        advance, bearing = font["hmtx"][glyph]
        outline = font["glyf"][glyph]
        if target == cell_width and advance > target and outline.numberOfContours > 0:
            scale = target / advance
            for index, (horizontal, vertical) in enumerate(outline.coordinates):
                outline.coordinates[index] = (round(horizontal * scale), vertical)
            bearing = round(bearing * scale)
            advance = target
        shift = round((target - advance) / 2) if target else 0
        if outline.numberOfContours > 0:
            outline.coordinates.translate((shift, 0))
        outline.recalcBounds(font["glyf"])
        font["hmtx"][glyph] = (target, bearing + shift)


def font_notices(font):
    return {
        str(name_id): sorted({
            record.toUnicode() for record in font["name"].names
            if record.nameID == name_id
        })
        for name_id in (0, 7, 8, 9, 13, 14)
    }


def open_font(path, *, name=None):
    from fontTools.ttLib import TTFont, TTLibError, TTLibFileIsCollectionError

    name = name or Path(path).name
    inputs.validate_font_name(name)
    try:
        return TTFont(path, recalcTimestamp=False)
    except TTLibFileIsCollectionError as error:
        raise FontError(f"不支持 TTC/OTC 字体集合，请使用单字体文件：{name}") from error
    except TTLibError as error:
        raise FontError(f"无法读取字体 {name}：{error}") from error


def merged_fs_type(inputs):
    restrictions = 0
    permissions = set()
    for record in inputs:
        flags = record["fsType"]
        if record["os2_version"] >= 2:
            restrictions |= flags & 0x0300
        order = reversed(EMBEDDING_PRIORITY) if record["os2_version"] < 3 else EMBEDDING_PRIORITY
        permissions.add(next((bit for bit in order if flags & bit), 0))
    return restrictions | next((bit for bit in EMBEDDING_PRIORITY if bit in permissions), 0)


def rename_font(font, recipe, style, weight, copyrights):
    family = recipe["family"]
    declaration = output_license(recipe)
    subfamily = "Bold Italic" if style == "BoldItalic" else style
    names = font["name"]
    for name_id in (0, 1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 12, 13, 14, 16, 17, 18, 21, 22, 25):
        names.removeNames(nameID=name_id)
    values = {
        0: "\n".join(sorted(copyrights)),
        1: family,
        2: subfamily,
        3: f"{family};1.000;{style}",
        4: f"{family} {subfamily}",
        5: "Version 1.000",
        6: f"{recipe['postscript_prefix']}-{style}",
        8: "Font Workbench",
        10: "Local composite; see accompanying source licenses and build.json.",
        13: declaration["notice"],
        16: family,
        17: subfamily,
    }
    if declaration["url"]:
        values[14] = declaration["url"]
    for name_id, value in values.items():
        names.setName(value, name_id, 3, 1, 0x409)
    font["OS/2"].usWeightClass = weight
    font["OS/2"].fsSelection &= ~((1 << 0) | (1 << 5) | (1 << 6))
    font["OS/2"].fsSelection |= (1 if "Italic" in style else 0) | (32 if "Bold" in style else 0)
    if style == "Regular":
        font["OS/2"].fsSelection |= 64
    font["head"].macStyle = (1 if "Bold" in style else 0) | (2 if "Italic" in style else 0)
    font["head"].fontRevision = 1.0
    font["post"].isFixedPitch = 1


def private_use(codepoint):
    return any(start <= codepoint <= end for start, end in (
        (0xE000, 0xF8FF), (0xF0000, 0xFFFFD), (0x100000, 0x10FFFD),
    ))


def layout_features(font):
    return {
        tag: sorted({
            record.FeatureTag for record in font[tag].table.FeatureList.FeatureRecord
        }) if tag in font and font[tag].table.FeatureList is not None else []
        for tag in ("GSUB", "GPOS")
    }


def glyph_signatures(font, codepoints):
    from fontTools.pens.recordingPen import DecomposingRecordingPen

    glyphset = font.getGlyphSet()
    cmap = font.getBestCmap()
    signatures = {}
    for codepoint in codepoints:
        recording = DecomposingRecordingPen(glyphset)
        glyphset[cmap[codepoint]].draw(recording)
        signatures[codepoint] = recording.value
    return signatures


def normalize_bounds(font):
    bounds = {
        name: getattr(font["glyf"][name], "xMin", 0)
        for name in font.getGlyphOrder()
    }
    for name, previous_minimum in bounds.items():
        glyph = font["glyf"][name]
        glyph.recalcBounds(font["glyf"])
        advance, bearing = font["hmtx"][name]
        font["hmtx"][name] = (advance, bearing + getattr(glyph, "xMin", 0) - previous_minimum)


def validate_output(path, family, cell_width, cjk_codes, latin_codes, features, signatures, fs_type):
    from fontTools.ttLib import TTFont

    with TTFont(path) as font:
        cmap = font.getBestCmap()
        if font["name"].getDebugName(16) != family:
            raise FontError("输出字体族名称不符")
        if font["OS/2"].fsType != fs_type:
            raise FontError("输出字体嵌入标记 fsType 不符")
        for codepoint in range(32, 127):
            if codepoint not in cmap or font["hmtx"][cmap[codepoint]][0] != cell_width:
                raise FontError("输出 ASCII 等宽检查失败")
        if not cjk_codes.issubset(cmap):
            raise FontError("输出缺少选定的 CJK 字符")
        widths = {}
        for codepoint in cjk_codes:
            glyph = cmap[codepoint]
            widths[glyph] = cjk_width(codepoint, cell_width)
            if font["hmtx"][glyph][0] != widths[glyph]:
                raise FontError(f"输出 CJK 字宽检查失败：U+{codepoint:04X}")
        include_substitution_widths(font, widths)
        for glyph, expected in widths.items():
            if font["hmtx"][glyph][0] != expected:
                raise FontError(f"输出 CJK 替换字形宽度不符：{glyph}")
        if set(cmap) != latin_codes | cjk_codes:
            raise FontError("合成后字符覆盖不完整")
        actual_features = layout_features(font)
        for tag, expected in features.items():
            if not set(expected).issubset(actual_features[tag]):
                raise FontError(f"合成后缺少西文排版特性：{tag}")
        icons = {codepoint for codepoint in latin_codes if private_use(codepoint)}
        for codepoint in icons:
            if font["hmtx"][cmap[codepoint]][0] != cell_width:
                raise FontError(f"私用区图标不再占单列：U+{codepoint:04X}")
        actual_signatures = glyph_signatures(font, signatures)
        for codepoint, expected in signatures.items():
            if actual_signatures[codepoint] != expected:
                raise FontError(f"合成后 ASCII 或私用区图标轮廓发生变化：U+{codepoint:04X}")
        return {
            "fsType": fs_type,
            "characters": len(cmap),
            "cjk_characters": len(cjk_codes),
            "private_use_characters": len(icons),
            "features": actual_features,
        }


def resolve_axes(available, axes, weight):
    if not available and axes:
        raise FontError("静态字体不能指定可变轴")
    coordinates = {tag: bounds[1] for tag, bounds in available.items()}
    if "wght" in available:
        coordinates["wght"] = weight
    for tag, value in axes.items():
        if (tag not in available or type(value) not in (int, float)
                or not available[tag][0] <= value <= available[tag][2]):
            raise FontError(f"不支持的可变轴或轴值：{tag}={value}")
        coordinates[tag] = value
    for tag, value in coordinates.items():
        if not available[tag][0] <= value <= available[tag][2]:
            raise FontError(f"输入不支持要求的字重：{weight}")
    return coordinates


def open_instance(path, coordinates):
    from fontTools.varLib.instancer import instantiateVariableFont

    font = open_font(path)
    try:
        if coordinates:
            instantiateVariableFont(font, coordinates, inplace=True)
        return font
    except Exception:
        font.close()
        raise


def build(recipe_id, recipes, sources, cache, output, *, dry_run=False):
    if recipe_id not in recipes:
        raise FontError("未知配方，请运行 list 查看可用配方")
    return compose(recipe_id, recipes[recipe_id], sources, output, cache=cache, dry_run=dry_run)


def build_local(recipe_file, output, *, dry_run=False):
    recipe_file = inputs.outside_repository(recipe_file)
    document = json.loads(recipe_file.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or not isinstance(document.get("sources"), dict):
        raise FontError("个人配方必须包含 recipe 对象和 sources 对象")
    return compose(
        recipe_file.stem, document.get("recipe"), document["sources"], output,
        local_directory=recipe_file.parent, dry_run=dry_run,
    )


@dataclass(frozen=True)
class Face:
    path: Path
    name: str
    codes: frozenset[int]
    axes: dict
    weight: int
    italic: bool
    report: dict


@dataclass(frozen=True)
class StylePlan:
    style: str
    weight: int
    latin: Face
    cjk: Face
    latin_axes: dict
    cjk_axes: dict
    cjk_codes: frozenset[int]


def inspect_face(record):
    with open_font(record["path"], name=record["file"]) as font:
        if "glyf" not in font:
            raise FontError(f"当前合成器只支持 TrueType 轮廓：{record['file']}")
        axes = {
            axis.axisTag: (axis.minValue, axis.defaultValue, axis.maxValue)
            for axis in font["fvar"].axes
        } if "fvar" in font else {}
        table = font["OS/2"]
        report = {
            "file": record["file"], "sha256": record["sha256"], "notices": font_notices(font),
            "os2_version": table.version, "fsType": table.fsType,
        }
        italic = bool(table.fsSelection & 0x201 or font["head"].macStyle & 2 or font["post"].italicAngle)
        return Face(record["path"], record["file"], frozenset(font.getBestCmap() or {}),
                    axes, table.usWeightClass, italic, report)


def describe_sources(sources):
    source_reports = {}
    faces = {}
    inspected = {}
    for source_id, source in sources.items():
        for record in source["license_files"]:
            inputs.validate_license_material(record)
        report = {key: source[key] for key in ("version", "license", "metadata")}
        report["fonts"] = {}
        for name, record in source["fonts"].items():
            if record["path"] not in inspected:
                inspected[record["path"]] = inspect_face(record)
            face = inspected[record["path"]]
            report["fonts"][name] = face.report
            faces[source_id, name] = face
        report["license_files"] = [
            {"file": record["file"], "sha256": record["sha256"]}
            for record in source["license_files"]
        ]
        source_reports[source_id] = report
    return source_reports, faces


def plan_styles(recipe, styles, faces, *, pair):
    plans = []
    selected = {}
    metrics = None
    for style, settings in styles.items():
        weight = settings["weight"]
        latin = faces[recipe["latin"], settings["latin"]]
        cjk = faces[recipe["cjk"], settings["cjk"]]
        latin_axes = resolve_axes(latin.axes, settings["latin_axes"], weight)
        cjk_axes = resolve_axes(cjk.axes, settings["cjk_axes"], weight)
        if pair:
            for face, axes in ((latin, latin_axes), (cjk, cjk_axes)):
                if (face.italic or axes.get("ital", 0) or axes.get("slnt", 0)
                        or axes.get("wght", face.weight) != 400):
                    raise FontError(f"{face.name} 不是常规字重的直立字体，请使用 --recipe-file 指定样式")
        if cjk.path not in selected:
            selected[cjk.path] = frozenset(
                code for code in cjk.codes
                if any(start <= code <= end for start, end in recipe["cjk_ranges"])
            )
        codes = selected[cjk.path]
        if recipe.get("conflict_priority", "cjk") == "latin":
            codes = codes - latin.codes
        if not codes:
            raise FontError("中文输入不包含所选 CJK 字符，或全部被西文优先规则排除")
        if any(code not in latin.codes or code in codes for code in range(32, 127)):
            raise FontError(f"{style} 西文输入缺少 ASCII 字符或所选 CJK 范围覆盖了 ASCII")
        with open_instance(latin.path, latin_axes) as font:
            cmap = font.getBestCmap()
            widths = {font["hmtx"][cmap[code]][0] for code in range(32, 127)}
            if len(widths) != 1 or min(widths) <= 0:
                raise FontError(f"{style} 西文 ASCII 须为正等宽")
            upem = font["head"].unitsPerEm
            if metrics is None:
                metrics = upem, min(widths)
            if round(min(widths) * metrics[0] / upem) != metrics[1]:
                raise FontError(f"{style} 西文字宽与首个样式不一致")
        plans.append(StylePlan(style, weight, latin, cjk, latin_axes, cjk_axes, codes))
    return plans, metrics


def prepare_cjk(plan, workspace, prepared_cjk, upem, cell_width):
    from fontTools.ttLib.scaleUpem import scale_upem

    key = (plan.cjk.path, tuple(sorted(plan.cjk_axes.items())), plan.cjk_codes)
    if key in prepared_cjk:
        return prepared_cjk[key]
    with open_instance(plan.cjk.path, plan.cjk_axes) as chinese:
        if chinese["head"].unitsPerEm != upem:
            scale_upem(chinese, upem)
        subset_font(chinese, plan.cjk_codes)
        center_cjk(chinese, cell_width)
        for tag in ("vhea", "vmtx", "VORG", "STAT", "DSIG"):
            if tag in chinese:
                del chinese[tag]
        prepared_path = workspace / f"cjk-{len(prepared_cjk)}.ttf"
        chinese.save(prepared_path)
    prepared_cjk[key] = prepared_path
    return prepared_path


def compose_style(plan, recipe, workspace, result, metrics, prepared_cjk):
    from fontTools.merge import Merger
    from fontTools.ttLib import TTFont
    from fontTools.ttLib.scaleUpem import scale_upem

    style, weight = plan.style, plan.weight
    print(f"正在合成：{style}", flush=True)
    records = (plan.latin.report, plan.cjk.report)
    copyrights = {notice for record in records for notice in record["notices"]["0"]}
    fs_type = merged_fs_type(records)
    upem, cell_width = metrics
    cjk_codes = plan.cjk_codes
    prepared_path = prepare_cjk(plan, workspace, prepared_cjk, upem, cell_width)
    with open_instance(plan.latin.path, plan.latin_axes) as latin:
        if latin["head"].unitsPerEm != upem:
            scale_upem(latin, upem)
        if "PfEd" in latin:
            del latin["PfEd"]
        subset_font(latin, set(latin.getBestCmap()) - cjk_codes)
        latin_codes = set(latin.getBestCmap())
        features = layout_features(latin)
        normalize_bounds(latin)
        latin.save(workspace / "latin.ttf")
    with open_font(workspace / "latin.ttf") as serialized:
        signatures = glyph_signatures(serialized, {
            codepoint for codepoint in latin_codes
            if 32 <= codepoint < 127 or private_use(codepoint)
        })
    merged = Merger().merge([str(workspace / "latin.ttf"), str(prepared_path)])
    try:
        merged.recalcTimestamp = False
        rename_font(merged, recipe, style, weight, copyrights)
        merged["OS/2"].fsType = fs_type
        merged["OS/2"].xAvgCharWidth = cell_width
        path = result / f"{recipe['postscript_prefix']}-{style}.ttf"
        merged.save(path)
        with TTFont(path, recalcTimestamp=False) as checked:
            checked["OS/2"].usWinAscent = max(checked["OS/2"].usWinAscent, checked["head"].yMax)
            checked["OS/2"].usWinDescent = max(checked["OS/2"].usWinDescent, -checked["head"].yMin)
            checked.save(path)
        validation = validate_output(
            path, recipe["family"], cell_width, cjk_codes, latin_codes, features, signatures, fs_type,
        )
        return {"file": path.name, "sha256": digest_file(path), **validation}
    finally:
        merged.close()


def write_report(result, recipe_id, recipe, source_ids, sources, source_reports, generated):
    from fontTools import version as fonttools_version

    notices = result / "licenses"
    notices.mkdir()
    for source_index, source_id in enumerate(source_ids):
        for index, record in enumerate(sources[source_id]["license_files"]):
            notice_name = f"{source_index}-{index}-{record['file']}"
            shutil.copyfile(
                record["path"], notices / notice_name,
            )
            source_reports[source_id]["license_files"][index]["copied_as"] = notice_name
    (result / "NOTICE.txt").write_text(recipes.BUILD_NOTICE, encoding="utf-8")
    report = {
        "recipe": recipe_id,
        "family": recipe["family"],
        "fonttools": fonttools_version,
        "license": output_license(recipe)["id"],
        "license_declaration": output_license(recipe),
        "license_checked": False,
        "recipe_parameters": recipe,
        "sources": source_reports,
        "outputs": generated,
    }
    (result / "build.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


def preview(plans, output):
    def describe(face, axes):
        values = ", ".join(f"{tag}={value:g}" for tag, value in sorted(axes.items()))
        return f"{face.name}（{values or '静态'}）"

    print(f"离线预检通过，未合成或写入输出。目标目录：{output}")
    summary = []
    for plan in plans:
        item = {
            "style": plan.style, "weight": plan.weight,
            "latin": plan.latin.name, "latin_axes": plan.latin_axes,
            "cjk": plan.cjk.name, "cjk_axes": plan.cjk_axes,
            "cjk_characters": len(plan.cjk_codes),
        }
        summary.append(item)
        print(f"{plan.style} | 字重 {plan.weight} | 西文 {describe(plan.latin, plan.latin_axes)}"
              f" | 中文 {describe(plan.cjk, plan.cjk_axes)} | CJK {len(plan.cjk_codes)} 个码位")
    return {"dry_run": True, "styles": summary}


def compose(recipe_id, recipe, sources, output, *, cache=None, local_directory=None, dry_run=False, pair=False):
    source_ids = recipes.recipe_sources(recipe, sources)
    styles = recipes.recipe_styles(recipe, sources)
    output = inputs.checked_output(output)
    if dry_run:
        parent = inputs.outside_repository(tempfile.gettempdir())
    else:
        parent = next(candidate for candidate in output.parents if candidate.exists())
    with tempfile.TemporaryDirectory(prefix=".font-build-", dir=parent) as temporary:
        workspace = Path(temporary)
        sources = inputs.prepare_inputs(recipe, styles, sources, workspace, cache, local_directory)
        source_reports, faces = describe_sources(sources)
        plans, metrics = plan_styles(recipe, styles, faces, pair=pair)
        if dry_run:
            return preview(plans, output)
        result = workspace / "result"
        result.mkdir()
        prepared_cjk = {}
        generated = [compose_style(plan, recipe, workspace, result, metrics, prepared_cjk) for plan in plans]
        report = write_report(result, recipe_id, recipe, source_ids, sources, source_reports, generated)
        if inputs.checked_output(output) != output:
            raise FontError("输出目录已变化，请重新合成")
        output.parent.mkdir(parents=True, exist_ok=True)
        with inputs.directory_lock(output.parent):
            if inputs.checked_output(output) != output:
                raise FontError("输出目录已变化，请重新合成")
            result.rename(output)
    print(f"已生成 {len(generated)} 种样式：{output}")
    return report


def run_build(arguments, parser):
    pair_fields = (arguments.latin, arguments.cjk, arguments.name)
    pair = any(field is not None for field in pair_fields)
    if pair and not all(pair_fields):
        parser.error("快捷合成须同时提供 --latin、--cjk 和 --name")
    if sum((bool(arguments.recipe), bool(arguments.recipe_file), pair)) != 1:
        parser.error("请选择内置配方名、--recipe-file 或双文件快捷合成中的一种")
    root = Path.home() / "font-builds"
    if pair:
        recipe, sources = recipes.local_pair(arguments.name, arguments.latin, arguments.cjk)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        output = arguments.output or root / f"{arguments.name}-{stamp}-{secrets.token_hex(4)}"
        return compose(arguments.name, recipe, sources, output, local_directory=Path.cwd(),
                       dry_run=arguments.dry_run, pair=True)
    if arguments.recipe_file:
        output = arguments.output or root / arguments.recipe_file.stem
        return build_local(arguments.recipe_file, output, dry_run=arguments.dry_run)
    output = arguments.output or root / arguments.recipe
    return build(arguments.recipe, catalog("recipes"), catalog("sources"), arguments.cache_dir, output,
                 dry_run=arguments.dry_run)


def main():
    parser = argparse.ArgumentParser(description="下载原版字体、离线合成和管理当前用户的字体")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="列出来源和配方")
    download = commands.add_parser("download", help="下载并校验固定上游字体")
    download.add_argument("source")
    build_command = commands.add_parser("build", help="使用本地字体或预下载缓存离线合成", allow_abbrev=False)
    build_command.add_argument("recipe", nargs="?", help="使用缓存的内置配方名")
    build_command.add_argument("--recipe-file", type=Path, help="仓库外的个人 JSON 配方")
    build_command.add_argument("--latin", type=Path, help="快捷合成的西文等宽字体")
    build_command.add_argument("--cjk", type=Path, help="快捷合成的中文字体")
    build_command.add_argument("--name", help="快捷合成的字体族名和 PostScript 前缀，只生成 Regular")
    build_command.add_argument("--dry-run", action="store_true", help="仅预检输入和样式，不写入输出目录")
    build_command.add_argument("--output", type=Path, help="仓库外的新目录，不覆盖已有内容")
    install = commands.add_parser("install", help="从已下载的来源或合成目录离线安装", allow_abbrev=False)
    install.add_argument("target", help="来源名、合成目录路径或 ~/font-builds 下的目录名")
    status = commands.add_parser("status", help="核对安装记录和用户字体文件", allow_abbrev=False)
    status.add_argument("target", nargs="?", help="安装名、来源名或合成目录，省略时列出全部已管理项目")
    uninstall = commands.add_parser("uninstall", help="卸载本工具安装的用户字体", allow_abbrev=False)
    uninstall.add_argument("target", help="status 列出的安装名")
    uninstall.add_argument("--forget", action="store_true", help="只移除安装记录，保留所有字体文件")
    for command in (install, uninstall):
        command.add_argument("--dry-run", action="store_true", help="仅预览，不改动字体或安装记录")
    for command in (download, build_command, install):
        command.add_argument("--cache-dir", type=Path, default=Path.home() / ".cache/font-workbench",
                             help="原版字体的缓存目录")
    arguments = parser.parse_args()
    try:
        if arguments.command == "list":
            for source_id, source in catalog("sources").items():
                print(f"来源：{source_id} | {source['version']} | {source['license']}")
            for recipe_id, recipe in catalog("recipes").items():
                print(f"配方：{recipe_id} | {recipe['family']}")
        elif arguments.command == "download":
            if __package__:
                from .downloads import prepare_source
            else:
                from downloads import prepare_source
            directory = prepare_source(arguments.source, catalog("sources"), arguments.cache_dir, online=True)
            print(f"已下载并校验：{directory}")
        elif arguments.command == "build":
            run_build(arguments, parser)
        else:
            if __package__:
                from . import installations
            else:
                import installations
            return installations.run(arguments)
    except ImportError:
        print("合成需要 fontTools，请先安装 requirements.txt 中的依赖。", file=sys.stderr)
        return 1
    except (ValueError, OSError, KeyError, TypeError, zipfile.BadZipFile) as error:
        print(f"失败：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
