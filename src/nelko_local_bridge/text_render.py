"""Text formatting and layout shared by previews and physical labels."""

from functools import lru_cache
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .emoji_art import split_emoji

FONT_FAMILIES = {"sans": ("Arial", "DejaVuSans"),
                 "serif": ("Times New Roman", "DejaVuSerif"),
                 "mono": ("Courier New", "DejaVuSansMono")}


def text_settings(data):
    result = {}
    for key, default, choices in (
        ("font_family", "sans", FONT_FAMILIES),
        ("text_align", "center", ("left", "center", "right")),
    ):
        value = data.get(key, default)
        if not isinstance(value, str) or value not in choices:
            raise ValueError(f"{key} must be one of: {', '.join(choices)}.")
        result[key] = value
    size = data.get("font_size", 0)
    if (type(size) not in (int, float) or not math.isfinite(size)
            or not (size == 0 or 6 <= size <= 72)):
        raise ValueError("font_size must be 0 (automatic) or between 6 and 72 points.")
    result["font_size"] = size
    spacing = data.get("line_spacing", 3)
    if type(spacing) not in (int, float) or not math.isfinite(spacing) or not 0 <= spacing <= 20 or int(spacing) != spacing:
        raise ValueError("line_spacing must be a whole number between 0 and 20 dots.")
    result["line_spacing"] = int(spacing)
    for key in ("bold", "italic", "underline"):
        value = data.get(key, False)
        if type(value) is not bool:
            raise ValueError(f"{key} must be true or false.")
        result[key] = value
    return result


@lru_cache(maxsize=256)
def font(size, family="sans", bold=False, italic=False):
    mac, linux = FONT_FAMILIES[family]
    style = (" Bold" if bold else "") + (" Italic" if italic else "")
    linux_style = ("Bold" if bold else "") + (("Italic" if family == "serif" else "Oblique") if italic else "")
    filename = linux + ("-" + linux_style if linux_style else "") + ".ttf"
    for path in (
        Path("/System/Library/Fonts/Supplemental") / (mac + style + ".ttf"),
        Path("/Library/Fonts") / (mac + style + ".ttf"),
        Path("/usr/share/fonts/truetype/dejavu") / filename,
        Path("/usr/share/fonts/dejavu") / filename,
    ):
        if path.is_file():
            return ImageFont.truetype(str(path), size)
    if family == "sans" and not bold and not italic:
        return ImageFont.load_default(size=size)
    raise ValueError("This font is unavailable. On Linux, install fonts-dejavu-core; on macOS, enable Arial, Times New Roman and Courier New in Font Book.")


def layout(draw, text, face, spacing, align, underline):
    """Measure glyph overhangs and underlines before deciding if a size fits."""
    ascent, descent = face.getmetrics()
    advance = ascent + descent + spacing
    thickness = max(1, round(face.size / 16))
    underline_offset = max(1, round(descent * .6))
    lines = []
    top, bottom, width = math.inf, -math.inf, 0
    for index, line in enumerate(text.split("\n")):
        baseline = index * advance
        box = draw.textbbox((0, baseline), line, font=face, anchor="ls") if line else (0, baseline - ascent, 0, baseline + descent)
        line_width = box[2] - box[0]
        top, bottom = min(top, box[1]), max(bottom, box[3])
        if underline and line.strip():
            bottom = max(bottom, baseline + underline_offset + thickness)
        width = max(width, line_width)
        lines.append((line, baseline, box[0], line_width))
    factor = {"left": 0, "center": .5, "right": 1}[align]
    positioned = []
    for line, baseline, bearing, line_width in lines:
        offset = (width - line_width) * factor
        rule = None
        if underline and line.strip():
            rule = (offset, baseline + underline_offset - top,
                    offset + max(0, line_width - 1), baseline + underline_offset + thickness - 1 - top)
        positioned.append((line, offset - bearing, baseline - top, rule))
    return width, bottom - top, positioned


def render_text(label, size, dpi):
    if any(asset for _, asset in split_emoji(label["text"])):
        # Share inline layout with the web editor, including legacy CLI labels.
        from .rich_text import render_document
        document = {"type": "doc", "content": [{"type": "paragraph", "content": [
            {"type": "text", "text": label["text"]}]}]}
        return render_document({**label, "document": document}, size, dpi)
    image = Image.new("L", size, 255)
    draw = ImageDraw.Draw(image)
    options = text_settings(label)
    sizes = [round(options["font_size"] * dpi / 72)] if options["font_size"] else range(72, 7, -1)
    for pixels in sizes:
        face = font(pixels, options["font_family"], options["bold"], options["italic"])
        width, height, lines = layout(draw, label["text"], face, options["line_spacing"],
                                     options["text_align"], options["underline"])
        if width > image.width - 12 or height > image.height - 12:
            continue
        x = {"left": 6, "center": (image.width - width) / 2,
             "right": image.width - 6 - width}[options["text_align"]]
        y = (image.height - height) / 2
        for line, left, baseline, rule in lines:
            draw.text((x + left, y + baseline), line, font=face, fill=0, anchor="ls")
            if rule:
                draw.rectangle((x + rule[0], y + rule[1], x + rule[2], y + rule[3]), fill=0)
        return image.point(lambda p: 255 if p >= 128 else 0, mode="1")
    if options["font_size"]:
        raise ValueError("Text does not fit at this font size. Reduce the font size, shorten it, or use a longer label.")
    raise ValueError("Text does not fit. Shorten it, reduce line spacing, or use a longer label.")
