"""Allow-listed subtitle appearance values shared by preview and rendering."""

import math
import os
import re


DEFAULT_SUBTITLE_FONT = "leelawadee-ui"
SUBTITLE_FONTS = {
    "leelawadee-ui": {"label": "Leelawadee UI", "family": "Leelawadee UI", "css_stack": "'Leelawadee UI', Tahoma, sans-serif"},
    "tahoma": {"label": "Tahoma", "family": "Tahoma", "css_stack": "Tahoma, sans-serif"},
    "segoe-ui": {"label": "Segoe UI", "family": "Segoe UI", "css_stack": "'Segoe UI', sans-serif"},
    "arial": {"label": "Arial", "family": "Arial", "css_stack": "Arial, sans-serif"},
}
DEFAULT_SUBTITLE_STYLE = {
    "font_size": 36, "outline_width": 2, "background": True,
    "shadow_depth": 0, "position": "bottom", "margin_v": 48,
}
SUBTITLE_STYLE_LIMITS = {
    "font_size": {"min": 0.5},
    "outline_width": {"min": 0, "max": 6},
    "shadow_depth": {"min": 0, "max": 6},
    "margin_v": {"min": 0, "max": 240},
}
_LIMIT_ERRORS = {
    "font_size": "ขนาดตัวอักษรต้องไม่น้อยกว่า {min}",
    "outline_width": "ความหนาเส้นขอบต้องอยู่ระหว่าง {min} ถึง {max}",
    "shadow_depth": "ความลึกเงาต้องอยู่ระหว่าง {min} ถึง {max}",
    "margin_v": "ระยะห่างจากขอบต้องอยู่ระหว่าง {min} ถึง {max}",
}


def normalize_subtitle_style(
    font_key, font_size=DEFAULT_SUBTITLE_STYLE["font_size"],
    outline_width=DEFAULT_SUBTITLE_STYLE["outline_width"], background=DEFAULT_SUBTITLE_STYLE["background"],
    shadow_depth=DEFAULT_SUBTITLE_STYLE["shadow_depth"], position=DEFAULT_SUBTITLE_STYLE["position"],
    margin_v=DEFAULT_SUBTITLE_STYLE["margin_v"],
):
    if font_key not in SUBTITLE_FONTS:
        raise ValueError("ไม่รองรับฟอนต์คำบรรยายที่เลือก")
    try:
        values = {
            "font_size": float(font_size), "outline_width": float(outline_width),
            "shadow_depth": float(shadow_depth), "margin_v": float(margin_v),
        }
    except (TypeError, ValueError) as error:
        raise ValueError("ค่ารูปแบบคำบรรยายต้องเป็นตัวเลข") from error
    for name, value in values.items():
        limits = SUBTITLE_STYLE_LIMITS[name]
        if not (math.isfinite(value) and limits["min"] <= value <= limits.get("max", math.inf)):
            raise ValueError(_LIMIT_ERRORS[name].format(**limits))
    font_size, outline_width, shadow_depth, margin_v = (round(value, 2) for value in values.values())
    if position not in {"top", "middle", "bottom"}:
        raise ValueError("ตำแหน่งคำบรรยายไม่ถูกต้อง")
    if isinstance(background, str):
        background = background.strip().lower() in {"1", "true", "yes", "on"}
    else:
        background = bool(background)
    return {
        "font_key": font_key, "font_size": font_size, "outline_width": outline_width,
        "background": background, "shadow_depth": shadow_depth,
        "position": position, "margin_v": margin_v,
    }


def format_ass_number(value):
    return f"{value:.2f}".rstrip("0").rstrip(".")


def build_subtitle_filter(srt_filename, font_key, font_size, **style):
    if os.path.basename(srt_filename) != srt_filename or not re.fullmatch(r"[A-Za-z0-9._-]+", srt_filename):
        raise ValueError("Invalid subtitle filename")
    options = normalize_subtitle_style(font_key, font_size, **style)
    font = SUBTITLE_FONTS[font_key]
    alignment = {"bottom": 2, "middle": 10, "top": 6}[options["position"]]
    border_style = 3 if options["background"] else 1
    back_colour = "&H4D000000" if options["background"] else "&H00000000"
    style = (
        f"FontName={font['family']},FontSize={format_ass_number(options['font_size'])},PrimaryColour=&H00FFFFFF,"
        f"OutlineColour=&H00000000,BackColour={back_colour},BorderStyle={border_style},"
        f"Outline={format_ass_number(options['outline_width'])},Shadow={format_ass_number(options['shadow_depth'])},"
        f"Alignment={alignment},MarginV={format_ass_number(options['margin_v'])}"
    )
    return f"subtitles=filename='{srt_filename}':force_style='{style}'"
