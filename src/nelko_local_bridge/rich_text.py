"""Validate and rasterize the editor's limited inline document format."""

import math
import re

from PIL import Image, ImageDraw, ImageOps

from . import library
from .emoji_art import artwork as emoji_artwork, split_emoji
from .text_render import font, text_settings

MARKS = {"bold", "italic", "underline"}
MAX_CHARACTERS = 500
MAX_IMAGES = 8
MAX_PARAGRAPHS = 50


def document_settings(data):
    document = data["document"]
    if not isinstance(document, dict) or document.get("type") != "doc":
        raise ValueError("Send a label document.")
    paragraphs = document.get("content")
    if not isinstance(paragraphs, list) or not 1 <= len(paragraphs) <= MAX_PARAGRAPHS:
        raise ValueError("A label must have between 1 and 50 paragraphs.")
    normalized, characters, images, nodes = [], 0, 0, 0
    has_content = False
    for paragraph in paragraphs:
        if not isinstance(paragraph, dict) or paragraph.get("type") != "paragraph":
            raise ValueError("Only text paragraphs and inline library images are supported.")
        content = paragraph.get("content", [])
        if not isinstance(content, list):
            raise ValueError("Paragraph content must be a list.")
        children = []
        for node in content:
            nodes += 1
            if nodes > 1000 or not isinstance(node, dict):
                raise ValueError("The label document is too complex.")
            kind = node.get("type")
            if kind == "text":
                text = node.get("text")
                if not isinstance(text, str) or not text:
                    raise ValueError("Text nodes must contain text.")
                characters += len(text)
                has_content |= bool(text.strip())
                marks = node.get("marks", [])
                if not isinstance(marks, list) or len(marks) > 3:
                    raise ValueError("Use only bold, italic, or underline text styles.")
                selected = set()
                for mark in marks:
                    if not isinstance(mark, dict) or not isinstance(mark.get("type"), str) or mark["type"] not in MARKS:
                        raise ValueError("Use only bold, italic, or underline text styles.")
                    selected.add(mark["type"])
                child = {"type": "text", "text": text}
                if selected:
                    child["marks"] = [{"type": mark} for mark in sorted(selected)]
                children.append(child)
            elif kind == "libraryImage":
                attrs = node.get("attrs")
                if not isinstance(attrs, dict):
                    raise ValueError("Choose a library image.")
                artwork = library.item(attrs.get("libraryId"))
                size = attrs.get("sizeMm", 6)
                if type(size) not in (int, float) or not math.isfinite(size) or not 3 <= size <= 10:
                    raise ValueError("Image size must be between 3 and 10 mm.")
                children.append({"type": "libraryImage", "attrs": {"libraryId": artwork["id"], "sizeMm": size}})
                images += 1
                has_content = True
            elif kind == "hardBreak":
                children.append({"type": "hardBreak"})
            else:
                raise ValueError("Only text, line breaks, and library images are supported.")
            if characters > MAX_CHARACTERS or images > MAX_IMAGES:
                raise ValueError("Use at most 500 text characters and 8 library images per label.")
        normalized.append({"type": "paragraph", "content": children})
    if not has_content:
        raise ValueError("Type some text or insert a library image.")
    return {"document": {"type": "doc", "content": normalized}, **text_settings(data)}


def document_title(document):
    names = []
    for paragraph in document["content"]:
        for node in paragraph["content"]:
            if node["type"] == "text":
                names.append(node["text"])
            elif node["type"] == "libraryImage":
                names.append(" " + library.item(node["attrs"]["libraryId"])["name"] + " ")
            else:
                names.append(" ")
        names.append(" ")
    return " ".join("".join(names).split())[:80]


def _tokens(document, options, pixels, dpi, draw):
    for pindex, paragraph in enumerate(document["content"]):
        if pindex:
            yield None
        for node in paragraph["content"]:
            if node["type"] == "hardBreak":
                yield None
            elif node["type"] == "libraryImage":
                dots = round(node["attrs"]["sizeMm"] * dpi / 25.4)
                yield {"node": node, "width": dots, "top": -dots, "bottom": 0}
            else:
                marks = {mark["type"] for mark in node.get("marks", [])}
                face = font(pixels, options["font_family"], options["bold"] or "bold" in marks,
                            options["italic"] or "italic" in marks)
                underline = options["underline"] or "underline" in marks
                for span, emoji_asset in split_emoji(node["text"]):
                    if emoji_asset:
                        rule_y = max(1, round(face.getmetrics()[1] * .6)) if underline else None
                        thickness = max(1, round(pixels / 16))
                        yield {"emoji": emoji_asset, "width": pixels, "top": -pixels,
                               "bottom": rule_y + thickness if rule_y is not None else 0,
                               "rule_y": rule_y, "thickness": thickness}
                        continue
                    for text in re.findall(r"\n|[^\S\n]+|[^\s]+", span):
                        if text == "\n":
                            yield None
                            continue
                        text = text.replace("\t", "    ").replace("\r", "")
                        if not text:
                            continue
                        box = draw.textbbox((0, 0), text, font=face, anchor="ls")
                        rule_y = max(1, round(face.getmetrics()[1] * .6)) if underline and text.strip() else None
                        thickness = max(1, round(pixels / 16))
                        yield {"text": text, "face": face, "width": max(math.ceil(face.getlength(text)), box[2]) - min(0, box[0]),
                               "bearing": min(0, box[0]), "top": box[1],
                               "bottom": max(box[3], rule_y + thickness if rule_y is not None else box[3]),
                               "rule_y": rule_y, "thickness": thickness}


def _layout(tokens, max_width, base, spacing, wrap):
    rows, row, width = [], [], 0
    ascent, descent = base.getmetrics()

    def finish():
        nonlocal row, width
        visible = any("node" in token or "emoji" in token or token.get("text", "").strip() for token in row)
        top = min(token["top"] for token in row) if visible else -ascent
        bottom = max(token["bottom"] for token in row) if visible else descent
        rows.append((row, width, top, bottom))
        row, width = [], 0

    for token in tokens:
        if token is None:
            finish()
            continue
        if token["width"] > max_width:
            return None
        if wrap and row and width + token["width"] > max_width:
            finish()
            if token.get("text", "").isspace():
                continue
        row.append(token)
        width += token["width"]
        if width > max_width:
            return None
    finish()
    return rows, sum(bottom - top for _, _, top, bottom in rows) + spacing * (len(rows) - 1)


def render_document(label, size, dpi):
    options = text_settings(label)
    canvas = Image.new("L", size, 255)
    draw = ImageDraw.Draw(canvas)
    max_width, max_height = size[0] - 12, size[1] - 12
    fixed = options["font_size"]
    sizes = [round(fixed * dpi / 72)] if fixed else range(72, 7, -1)
    chosen = None
    # Auto fit first preserves paragraphs as entered. A fixed size may wrap words.
    for wrap in ([True] if fixed else [False, True]):
        for pixels in sizes:
            tokens = list(_tokens(label["document"], options, pixels, dpi, draw))
            measured = _layout(tokens, max_width, font(pixels, options["font_family"]), options["line_spacing"], wrap)
            if measured is not None and measured[1] <= max_height:
                chosen = measured
                break
        if chosen:
            break
    if not chosen:
        raise ValueError("This label does not fit. Reduce font or image size, shorten the content, or use a longer label.")
    rows, height = chosen
    y = (size[1] - height) / 2
    for tokens, width, top, bottom in rows:
        x = {"left": 6, "center": (size[0] - width) / 2, "right": size[0] - 6 - width}[options["text_align"]]
        baseline = y - top
        for token in tokens:
            if "node" in token:
                attrs = token["node"]["attrs"]
                artwork = library.item(attrs["libraryId"])
                with Image.open(library.ASSETS / artwork["filename"]) as source:
                    picture = ImageOps.contain(source.convert("RGBA"), (token["width"], token["width"]), Image.Resampling.LANCZOS)
                    tile = Image.new("RGBA", (token["width"], token["width"]), "white")
                    tile.alpha_composite(picture, ((tile.width - picture.width) // 2, (tile.height - picture.height) // 2))
                    canvas.paste(tile.convert("L"), (round(x), round(baseline - token["width"])))
            elif "emoji" in token:
                canvas.paste(emoji_artwork(token["emoji"], token["width"]), (round(x), round(baseline - token["width"])))
            else:
                draw.text((x - token["bearing"], baseline), token["text"], font=token["face"], fill=0, anchor="ls")
            if token.get("rule_y") is not None:
                line_y = baseline + token["rule_y"]
                draw.rectangle((x, line_y, x + max(0, token["width"] - 1), line_y + token["thickness"] - 1), fill=0)
            x += token["width"]
        y += bottom - top + options["line_spacing"]
    return canvas.point(lambda p: 255 if p >= 128 else 0, mode="1")
