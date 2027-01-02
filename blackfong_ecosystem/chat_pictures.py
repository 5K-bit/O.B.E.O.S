"""Pictures sent in chat: checked, shrunk, kept on this PC, and shown to the local model."""

from __future__ import annotations

import base64
import binascii
import io
import time
import uuid
import warnings
from pathlib import Path
from typing import Any, Iterable, List

MAX_PICTURE_BYTES = 8 * 1024 * 1024
MAX_PICTURE_PIXELS = 40_000_000
MAX_SIDE = 1024
PICTURE_NOTE = "[photo attached]"
NOT_A_PICTURE = "That picture couldn't be opened. Send a JPEG, PNG or WebP picture."
DEFAULT_QUESTION = "What do you see in this picture?"


def save_chat_picture(image_base64: Any, folder: Path) -> Path:
    """Check a picture sent as text inside JSON, and keep a smaller copy."""
    if not isinstance(image_base64, str) or len(image_base64) > MAX_PICTURE_BYTES * 4 // 3 + 4:
        raise ValueError("That picture is too large. Try a smaller one.")
    try:
        raw = base64.b64decode(image_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(NOT_A_PICTURE) from exc
    return save_picture_bytes(raw, folder)


def save_picture_bytes(raw: bytes, folder: Path) -> Path:
    """Check a picture and keep a smaller copy. Saving it afresh drops details such as where it was taken."""
    from PIL import Image, ImageOps

    if len(raw) > MAX_PICTURE_BYTES:
        raise ValueError("That picture is too large. Try a smaller one.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as opened:
                if opened.width * opened.height > MAX_PICTURE_PIXELS:
                    raise ValueError("too many pixels")
                picture = ImageOps.exif_transpose(opened).convert("RGB")
    except (ValueError, OSError, SyntaxError, Image.DecompressionBombError,
            Image.DecompressionBombWarning) as exc:
        raise ValueError(NOT_A_PICTURE) from exc
    picture.thumbnail((MAX_SIDE, MAX_SIDE))
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}.jpg"
    picture.info.clear()
    picture.save(path, "JPEG", quality=88)
    return path


def pictures_for_model(paths: Iterable[Any]) -> List[str]:
    return [base64.b64encode(Path(path).read_bytes()).decode("ascii") for path in paths]
