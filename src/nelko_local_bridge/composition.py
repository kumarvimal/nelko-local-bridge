"""Combine offline library artwork and formatted text into one print bitmap."""

import math

from PIL import Image, ImageOps

from . import library
from .text_render import render_text, text_settings

MAX_LABEL_IMAGES = 8
POSITIONS = ("before", "after", "above", "below")
MARGIN = 6
IMAGE_GAP = 4
TEXT_GAP = 6


def composition_settings(data):
    identifiers = data["library_ids"]
    if not isinstance(identifiers, list) or not 1 <= len(identifiers) <= MAX_LABEL_IMAGES:
        raise ValueError(f"Choose between 1 and {MAX_LABEL_IMAGES} library images.")
    for identifier in identifiers:
        library.item(identifier)
    text = data.get("text", "")
    if not isinstance(text, str) or len(text) > 500:
        raise ValueError("Label text must be a string of at most 500 characters.")
    position = data.get("image_position", "before")
    if not isinstance(position, str) or position not in POSITIONS:
        raise ValueError("image_position must be one of: " + ", ".join(POSITIONS) + ".")
    size = data.get("icon_size_mm", 6)
    if type(size) not in (int, float) or not math.isfinite(size) or not 3 <= size <= 10:
        raise ValueError("icon_size_mm must be between 3 and 10 mm.")
    return {"text": text.strip(), "library_ids": list(identifiers),
            "image_position": position, "icon_size_mm": size, **text_settings(data)}


def render_composition(label, size, dpi):
    """Keep image sizes fixed and reject overflow before connecting the printer."""
    canvas = Image.new("1", size, 255)
    width, height = size[0] - 2 * MARGIN, size[1] - 2 * MARGIN
    icon_size = round(label["icon_size_mm"] * dpi / 25.4)
    count = len(label["library_ids"])
    strip_width = count * icon_size + (count - 1) * IMAGE_GAP
    if strip_width > width or icon_size > height:
        raise ValueError("Images do not fit. Reduce image size, remove an image, or use a longer label.")

    strip = Image.new("L", (strip_width, icon_size), 255)
    for index, identifier in enumerate(label["library_ids"]):
        artwork = library.item(identifier)
        with Image.open(library.ASSETS / artwork["filename"]) as source:
            picture = ImageOps.contain(source.convert("RGBA"), (icon_size, icon_size),
                                       method=Image.Resampling.LANCZOS)
            tile = Image.new("RGBA", (icon_size, icon_size), "white")
            tile.alpha_composite(picture, ((icon_size - picture.width) // 2,
                                           (icon_size - picture.height) // 2))
            strip.paste(tile.convert("L"), (index * (icon_size + IMAGE_GAP), 0))
    strip = strip.point(lambda p: 255 if p >= 128 else 0, mode="1")

    if not label["text"]:
        x = {"left": MARGIN, "center": (size[0] - strip_width) // 2,
             "right": size[0] - MARGIN - strip_width}[label["text_align"]]
        canvas.paste(strip, (x, (size[1] - icon_size) // 2))
        return canvas

    position = label["image_position"]
    text_width = width - strip_width - TEXT_GAP if position in ("before", "after") else width
    text_height = height - icon_size - TEXT_GAP if position in ("above", "below") else height
    if min(text_width, text_height) < 1:
        raise ValueError("Text and images do not fit together. Reduce image size or use a longer label.")
    try:
        text = render_text(label, (text_width + 2 * MARGIN, text_height + 2 * MARGIN), dpi)
    except ValueError as error:
        if "does not fit" not in str(error):
            raise
        raise ValueError("Text and images do not fit together. Reduce font or image size, shorten the text, or use a longer label.") from error
    text = text.crop((MARGIN, MARGIN, text_width + MARGIN, text_height + MARGIN))
    text_xy = [MARGIN, MARGIN]
    strip_xy = [(size[0] - strip_width) // 2, (size[1] - icon_size) // 2]
    if position == "before":
        strip_xy[0] = MARGIN
        text_xy[0] += strip_width + TEXT_GAP
    elif position == "after":
        strip_xy[0] = MARGIN + text_width + TEXT_GAP
    elif position == "above":
        strip_xy[1] = MARGIN
        text_xy[1] += icon_size + TEXT_GAP
    else:
        strip_xy[1] = MARGIN + text_height + TEXT_GAP
    canvas.paste(text, tuple(text_xy))
    canvas.paste(strip, tuple(strip_xy))
    return canvas
