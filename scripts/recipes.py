import json
import re

if __package__:
    from .inputs import FontError, ROOT
else:
    from inputs import FontError, ROOT


STYLES = {"Regular": 400, "Bold": 700, "Italic": 400, "BoldItalic": 700}
PAIR_RANGES = (
    (11904, 40959), (63744, 64255), (65040, 65055),
    (65072, 65103), (65280, 65519), (131072, 205743),
)
LICENSE_NOTICE = "本工具不授予字体的修改或分发权限。各输入的声明见随附许可材料和 build.json。"
BUILD_NOTICE = LICENSE_NOTICE + "\n许可字段仅记录输入或配方的声明，不代表工具已核查授权或兼容性。\n"


def catalog(name):
    return json.loads((ROOT / "catalog" / f"{name}.json").read_text(encoding="utf-8"))


def local_pair(name, latin, cjk):
    recipe = {
        "family": name, "postscript_prefix": name, "latin": "latin", "cjk": "cjk",
        "styles": {"Regular": {}}, "cjk_ranges": [list(interval) for interval in PAIR_RANGES],
    }
    sources = {
        "latin": {"fonts": {"Regular": str(latin)}},
        "cjk": {"fonts": {"Regular": str(cjk)}},
    }
    return recipe, sources


def output_license(recipe):
    if "output_license" not in recipe:
        return {"id": "NOASSERTION", "notice": LICENSE_NOTICE, "url": None}
    declaration = recipe["output_license"]
    if not isinstance(declaration, dict):
        raise FontError("output_license 必须是包含 id、notice 和可选 url 的对象")
    result = {key: declaration.get(key) for key in ("id", "notice", "url")}
    if any(not isinstance(result[key], str) or not result[key].strip() for key in ("id", "notice")):
        raise FontError("output_license 的 id 和 notice 须为非空字符串")
    if result["url"] is not None and not isinstance(result["url"], str):
        raise FontError("output_license 的 url 须为字符串")
    return result


def recipe_sources(recipe, sources):
    if not isinstance(recipe, dict):
        raise FontError("配方必须是对象")
    source_ids = [recipe.get("latin"), recipe.get("cjk")]
    if any(not isinstance(source_id, str) or source_id not in sources for source_id in source_ids):
        raise FontError("配方引用了未知来源")
    family = recipe.get("family")
    prefix = recipe.get("postscript_prefix")
    if not isinstance(family, str) or not family.strip():
        raise FontError("配方必须提供非空 family")
    if not isinstance(prefix, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]{0,47}", prefix):
        raise FontError("postscript_prefix 须为字母开头的 ASCII 字母、数字或连字符，最多 48 字符")
    ranges = recipe.get("cjk_ranges")
    if not isinstance(ranges, list) or not ranges:
        raise FontError("配方必须提供非空 cjk_ranges")
    for interval in ranges:
        if (
            not isinstance(interval, list) or len(interval) != 2
            or any(type(value) is not int for value in interval)
            or not 0 <= interval[0] <= interval[1] <= 0x10FFFF
        ):
            raise FontError("cjk_ranges 须为有效 Unicode 闭区间")
    if recipe.get("conflict_priority", "cjk") not in ("latin", "cjk"):
        raise FontError("conflict_priority 只能为 latin 或 cjk")
    output_license(recipe)
    return list(dict.fromkeys(source_ids))


def recipe_styles(recipe, sources):
    for role in ("latin", "cjk"):
        source = sources[recipe[role]]
        if not isinstance(source, dict) or not isinstance(source.get("fonts"), dict):
            raise FontError("合成来源必须提供 fonts 映射")
        if not isinstance(source.get("license_files", []), list):
            raise FontError("license_files 须为列表")
    styles = recipe.get("styles", {style: {} for style in STYLES})
    if not isinstance(styles, dict) or not styles:
        raise FontError("styles 必须是非空对象")
    specifications = {}
    for style, settings in styles.items():
        if style not in STYLES or not isinstance(settings, dict):
            raise FontError("styles 支持 Regular、Bold、Italic、BoldItalic")
        weight = settings.get("weight", STYLES[style])
        if type(weight) is not int or not 1 <= weight <= 1000:
            raise FontError("字重须为 1 到 1000 的整数")
        cjk_fonts = sources[recipe["cjk"]]["fonts"]
        specification = {
            "weight": weight,
            "latin": settings.get("latin", style),
            "cjk": settings.get("cjk", "Variable" if "Variable" in cjk_fonts else style),
            "latin_axes": settings.get("latin_axes", {}),
            "cjk_axes": settings.get("cjk_axes", {}),
        }
        for role in ("latin", "cjk"):
            if not isinstance(specification[role], str) or specification[role] not in sources[recipe[role]]["fonts"]:
                raise FontError(f"{style} 缺少 {role} 输入：{specification[role]}")
            if not isinstance(specification[f"{role}_axes"], dict):
                raise FontError(f"{role}_axes 必须是轴标签到数值的对象")
        specifications[style] = specification
    return specifications
