"""Offline Unicode emoji artwork, including variation, flag and ZWJ sequences."""

from functools import lru_cache
import io
from pathlib import Path
import re
import zipfile

from PIL import Image, ImageOps

ARCHIVE = Path(__file__).parent / "assets/openmoji-emoji-72.zip"
VARIATIONS = {"\ufe0e", "\ufe0f"}


@lru_cache(maxsize=1)
def _trie():
    root = {}
    with zipfile.ZipFile(ARCHIVE) as archive:
        for name in sorted(archive.namelist()):
            if not re.fullmatch(r"[0-9A-F]+(?:-[0-9A-F]+)*\.png", name):
                continue
            points = [int(value, 16) for value in name[:-4].split("-")]
            # OpenMoji's private-use extras are not standard keyboard emoji.
            if any(0xE000 <= point <= 0xF8FF or 0xF0000 <= point <= 0x10FFFD for point in points):
                continue
            sequence = "".join(chr(point) for point in points if chr(point) not in VARIATIONS)
            if not sequence or len(sequence) == 1 and ord(sequence) < 128:
                continue
            node = root
            for character in sequence:
                node = node.setdefault(character, {})
            node[None] = name
    return root


@lru_cache(maxsize=512)
def split_emoji(text):
    """Return (literal text, asset name or None) spans; prefer the longest emoji."""
    root = _trie()
    spans, plain, index = [], 0, 0
    while index < len(text):
        node, cursor, best = root, index, None
        while cursor < len(text):
            character = text[cursor]
            if cursor > index and character in VARIATIONS:
                cursor += 1
                if None in node:
                    best = (cursor, node[None])
                continue
            if character not in node:
                break
            node = node[character]
            cursor += 1
            if None in node:
                best = (cursor, node[None])
        if best:
            end, name = best
            if plain < index:
                spans.append((text[plain:index], None))
            spans.append((text[index:end], name))
            index = plain = end
        else:
            index += 1
    if plain < len(text):
        spans.append((text[plain:], None))
    return tuple(spans)


@lru_cache(maxsize=256)
def artwork(name, pixels):
    """Decode only a matched, bundled PNG; no network or font shaping needed."""
    with zipfile.ZipFile(ARCHIVE) as archive:
        with Image.open(io.BytesIO(archive.read(name))) as source:
            picture = ImageOps.contain(source.convert("RGBA"), (pixels, pixels), Image.Resampling.LANCZOS)
            tile = Image.new("RGBA", (pixels, pixels), "white")
            tile.alpha_composite(picture, ((pixels - picture.width) // 2, (pixels - picture.height) // 2))
            return tile.convert("L")
