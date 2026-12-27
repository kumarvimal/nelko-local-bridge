"""Bounded image transport shared by the server and dependency-light stool tasks."""

import base64
import binascii
from pathlib import Path

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000
MAX_ENCODED_IMAGE_CHARS = 4 * ((MAX_IMAGE_BYTES + 2) // 3)
IMAGE_LIMIT_MESSAGE = "Choose an image no larger than 5 MiB."


def decode_image(value):
    if not isinstance(value, str) or not value:
        raise ValueError("Choose a PNG, JPEG, WebP, or GIF image.")
    if len(value) > MAX_ENCODED_IMAGE_CHARS + 64:
        raise ValueError(IMAGE_LIMIT_MESSAGE)
    if value.startswith("data:"):
        header, separator, value = value.partition(",")
        if not separator or header.lower() not in {
            "data:image/png;base64", "data:image/jpeg;base64",
            "data:image/webp;base64", "data:image/gif;base64",
        }:
            raise ValueError("Choose a PNG, JPEG, WebP, or GIF image.")
    if len(value) > MAX_ENCODED_IMAGE_CHARS:
        raise ValueError(IMAGE_LIMIT_MESSAGE)
    try:
        data = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError("The image is not valid base64 data.") from error
    if not data:
        raise ValueError("The image is empty.")
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError(IMAGE_LIMIT_MESSAGE)
    return data


def encode_image_file(path):
    with Path(path).expanduser().open("rb") as source:
        data = source.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError(IMAGE_LIMIT_MESSAGE)
    if not data:
        raise ValueError("The image file is empty.")
    return base64.b64encode(data).decode("ascii")
