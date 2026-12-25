# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Render the Arabic interface strings into the atlas momoui blits.

The boot image has no font engine and no shaping library: it draws the shell
from a bitmap atlas that this script generates at build time. Text is laid out
right-to-left by HarfBuzz through Pillow's Raqm support, so joined Arabic
letters come out joined, which a naive bitmap font cannot do.

    python3 board/momo/x86_64/ui/render_strings.py --out build/ui

Writes ``atlas.bin`` (8-bit alpha, ``ATLAS_W`` wide) and ``atlas.h`` (the boxes
and the ASCII glyph metrics momoui reads).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ATLAS_W = 720

# size, weight, direction. Sizes are pixels of the rendered line box.
STRINGS: dict[str, tuple[str, int, str, str]] = {
    # First screen.
    "splash_title": ("MOMO OS", 56, "bold", "ltr"),
    "splash_sub": ("نظام تشغيل للهواتف", 30, "medium", "rtl"),
    "splash_starting": ("جارٍ تشغيل خدمات النظام", 24, "regular", "rtl"),
    # Chrome shared by every screen.
    "brand": ("MOMO", 26, "bold", "ltr"),
    "nav_hint": ("استخدم الأسهم للتنقل بين الشاشات", 22, "regular", "rtl"),
    "back": ("رجوع", 24, "medium", "rtl"),
    # Home.
    "home_title": ("الرئيسية", 34, "bold", "rtl"),
    "search_placeholder": ("ابحث في التطبيقات والملفات", 24, "regular", "rtl"),
    "apps_section": ("التطبيقات", 28, "medium", "rtl"),
    "app_files": ("الملفات", 24, "regular", "rtl"),
    "app_clock": ("الوقت", 24, "regular", "rtl"),
    "app_browser": ("المتصفح", 24, "regular", "rtl"),
    "app_terminal": ("التيرمينال", 24, "regular", "rtl"),
    "app_settings": ("الإعدادات", 24, "regular", "rtl"),
    "app_notices": ("الإشعارات", 24, "regular", "rtl"),
    "app_camera": ("الكاميرا", 24, "regular", "rtl"),
    "app_notes": ("الملاحظات", 24, "regular", "rtl"),
    "app_calculator": ("الحاسبة", 24, "regular", "rtl"),
    "app_music": ("الموسيقى", 24, "regular", "rtl"),
    "app_contacts": ("جهات الاتصال", 24, "regular", "rtl"),
    "app_mail": ("البريد", 24, "regular", "rtl"),
    "app_android": ("أندرويد", 24, "regular", "rtl"),
    # System status.
    "status_title": ("حالة النظام", 34, "bold", "rtl"),
    "row_kernel": ("النواة", 24, "regular", "rtl"),
    "row_uptime": ("مدة التشغيل", 24, "regular", "rtl"),
    "row_memory": ("الذاكرة", 24, "regular", "rtl"),
    "row_cpu": ("المعالج", 24, "regular", "rtl"),
    "row_filesystem": ("نظام الملفات", 24, "regular", "rtl"),
    "row_display": ("الشاشة", 24, "regular", "rtl"),
    "row_modules": ("الوحدات المحمّلة", 24, "regular", "rtl"),
    "row_boot_check": ("فحص الإقلاع", 24, "regular", "rtl"),
    "value_healthy": ("سليم", 24, "medium", "rtl"),
    "value_unavailable": ("غير متاح", 24, "regular", "rtl"),
    # About.
    "about_title": ("حول النظام", 34, "bold", "rtl"),
    "row_name": ("الاسم", 24, "regular", "rtl"),
    "row_version": ("الإصدار", 24, "regular", "rtl"),
    "row_track": ("القناة", 24, "regular", "rtl"),
    "row_license": ("الترخيص", 24, "regular", "rtl"),
    "row_build": ("البناء", 24, "regular", "rtl"),
    "about_note_one": ("صورة تجريبية للاختبار على المحاكي", 22, "regular", "rtl"),
    "about_note_two": ("مش صورة لهاتف حقيقي", 22, "regular", "rtl"),
}

# Noto Kufi Arabic carries Arabic and digits but no Latin letters, so Latin text
# is set in DejaVu, which covers both.
FONT_CANDIDATES = {
    "regular": [
        "/usr/share/fonts/truetype/noto/NotoKufiArabic-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ],
    "medium": [
        "/usr/share/fonts/truetype/noto/NotoKufiArabic-Medium.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansArabic-Medium.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ],
    "bold": [
        "/usr/share/fonts/truetype/noto/NotoKufiArabic-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ],
}

LATIN_CANDIDATES = {
    "regular": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    ],
    "medium": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    ],
    "bold": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    ],
}

ASCII_FIRST = 32
ASCII_LAST = 126


def _font_path(weight: str, latin: bool = False) -> Path:
    table = LATIN_CANDIDATES if latin else FONT_CANDIDATES
    for candidate in table[weight]:
        path = Path(candidate)
        if path.is_file():
            return path
    family = "fonts-dejavu-core" if latin else "fonts-noto-core (Noto Kufi Arabic)"
    raise SystemExit(f"no {weight} font found; install {family}")


def _missing_glyphs(text: str, path: Path) -> list[str]:
    """Characters the font cannot draw, so tofu never reaches the image."""
    try:
        from fontTools.ttLib import TTFont
    except ImportError:
        return []
    cmap = TTFont(str(path)).getBestCmap()
    return [character for character in text if not character.isspace() and ord(character) not in cmap]


def _render(text: str, font, direction: str):
    from PIL import Image, ImageDraw

    kwargs = {"direction": direction}
    if direction == "rtl":
        kwargs["language"] = "ar"
    left, top, right, bottom = font.getbbox(text, **kwargs)
    width = max(1, right - left)
    height = max(1, bottom - top)
    image = Image.new("L", (width, height), 0)
    ImageDraw.Draw(image).text((-left, -top), text, font=font, fill=255, **kwargs)
    # ``top`` is where the ink starts below the font's ascender line. Keeping it
    # lets momoui put every string and every digit on one baseline instead of
    # stacking them by their own ink box.
    return image, top


def build(out_dir: Path) -> dict:
    from PIL import Image, ImageFont, features

    if not features.check("raqm"):
        raise SystemExit("Pillow was built without Raqm; Arabic shaping would be wrong")

    fonts = {weight: ImageFont.truetype(str(_font_path(weight)), 24) for weight in FONT_CANDIDATES}
    del fonts  # only the paths are reused below

    boxes: list[tuple[str, int, int, int, int, int]] = []
    images: list[tuple[int, int, "Image.Image"]] = []
    x = y = row_height = 0

    def place(image):
        nonlocal x, y, row_height
        if x + image.width > ATLAS_W:
            x = 0
            y += row_height + 2
            row_height = 0
        at = (x, y)
        x += image.width + 2
        row_height = max(row_height, image.height)
        return at

    for key, (text, size, weight, direction) in STRINGS.items():
        path = _font_path(weight, latin=direction == "ltr")
        missing = _missing_glyphs(text, path)
        if missing:
            raise SystemExit(f"{key}: {path.name} has no glyph for {missing!r}")
        font = ImageFont.truetype(str(path), size)
        image, ink_top = _render(text, font, direction)
        px, py = place(image)
        boxes.append((key, px, py, image.width, image.height, ink_top))
        images.append((px, py, image))

    ascii_boxes: list[tuple[int, int, int, int, int, int]] = []
    ascii_font = ImageFont.truetype(str(_font_path("regular", latin=True)), 24)
    for code in range(ASCII_FIRST, ASCII_LAST + 1):
        glyph, ink_top = _render(chr(code), ascii_font, "ltr")
        px, py = place(glyph)
        advance = int(round(ascii_font.getlength(chr(code)))) or glyph.width
        ascii_boxes.append((px, py, glyph.width, glyph.height, advance, ink_top))
        images.append((px, py, glyph))

    height = y + row_height + 2
    height += (-height) % 4
    atlas = Image.new("L", (ATLAS_W, height), 0)
    for px, py, image in images:
        atlas.paste(image, (px, py))

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "atlas.bin").write_bytes(atlas.tobytes())

    lines = [
        "/* Generated by board/momo/x86_64/ui/render_strings.py - do not edit. */",
        "#ifndef MOMO_UI_ATLAS_H",
        "#define MOMO_UI_ATLAS_H",
        "",
        f"#define MOMO_ATLAS_W {ATLAS_W}",
        f"#define MOMO_ATLAS_H {height}",
        "",
        "typedef struct { const char *key; short x, y, w, h, dy; } momo_text_box;",
        "typedef struct { short x, y, w, h, advance, dy; } momo_glyph;",
        "",
        "static const momo_text_box momo_texts[] = {",
    ]
    for key, px, py, w, h, dy in boxes:
        lines.append(f'    {{"{key}", {px}, {py}, {w}, {h}, {dy}}},')
    lines += ["};", "", "static const momo_glyph momo_glyphs[] = {"]
    for px, py, w, h, advance, dy in ascii_boxes:
        lines.append(f"    {{{px}, {py}, {w}, {h}, {advance}, {dy}}},")
    lines += ["};", "", "#endif", ""]
    (out_dir / "atlas.h").write_text("\n".join(lines), encoding="utf-8")

    manifest = {
        "atlas_width": ATLAS_W,
        "atlas_height": height,
        "strings": {key: {"text": STRINGS[key][0], "size": STRINGS[key][1], "weight": STRINGS[key][2]}
                    for key in STRINGS},
        "boxes": {key: {"x": px, "y": py, "w": w, "h": h, "dy": dy} for key, px, py, w, h, dy in boxes},
    }
    (out_dir / "atlas.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="build/ui", help="directory for atlas.bin and atlas.h")
    args = parser.parse_args(argv)
    manifest = build(Path(args.out))
    print(f"atlas {manifest['atlas_width']}x{manifest['atlas_height']}, {len(manifest['boxes'])} strings")
    return 0


if __name__ == "__main__":
    sys.exit(main())
