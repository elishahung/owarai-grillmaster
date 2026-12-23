"""Reads the colour of every letter of a text on the picture, and of its outline, with
the recognizer of manga-image-translator, which was trained to tell both.

It is asked one thing, on onnxruntime like the OCR (`ocr.py`): the text being what the
scan read, what is each of its letters in? A rule of ours had counted the colours in a
text's box and took the glow of neon letters for the letters; one that looked for the
strokes was as good as this model and four times the code (2026-12-23 report).

The model is not in this repository, for its licence (GPL-3.0) and its size:
`uv run scripts/build_telop_colours.py` makes it.
"""

from __future__ import annotations

import importlib
import json
import unicodedata
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from grillmaster.telop.colours import Letter, Reading
from grillmaster.telop.errors import TelopError
from grillmaster.telop.ocr import cuda_session, load_onnxruntime

if TYPE_CHECKING:
    from collections.abc import Sequence

    from grillmaster.telop.colours import Colour
    from grillmaster.telop.scan import Box

# Where the script puts it: one for every checkout, and for the tool servers.
MODEL = Path.home() / ".cache" / "grillmaster" / "telop-colours.onnx"
# A still is read at its full size: small letters keep their colour only there.
STILL = (1920, 1080)
# The model takes rows of letters this high; a column is laid on its side.
_HEIGHT = 48
_COLUMN = 1.5
# Lines read at once, alike in length, and how wide they may be together: the memory a
# reading takes on the GPU is that of its widest batch (2026-12-23 report on the GPU).
_BATCH = 16
_BATCH_WIDTH = 8000
# Of what is not letters in a line's box, this share in one colour makes it a plate, the
# rest being the edges of the letters; less is the picture. A colour is what is this near
# in every channel.
_PLATE = 0.55
_NEAR = 36
# Pixels this near a letter's colour are its own.
_LETTERS = 70
_START, _UNKNOWN, _SPACE = "<S>", "<UNK>", "<SP>"


class ColourReader(Protocol):
    """Cuts the lines out of stills, then reads all of them at once."""

    def strip(self, still: bytes, box: Box) -> Any:
        """The line in `box` of a `still` (RGB, `STILL` pixels)."""
        ...

    def read(self, lines: Sequence[tuple[Any, str]]) -> list[Reading]:
        """What each line is in, a strip with the text it says."""
        ...


def require_model() -> None:
    """`TelopError` unless the model was built; nothing is loaded."""
    if not MODEL.is_file():
        raise TelopError(
            f"No model to read the colours of telops with at {MODEL}: run "
            "`uv run scripts/build_telop_colours.py` in the grillmaster repository"
        )


def preload() -> None:
    """Import what the model runs on, not the model. A tool server does before it serves:
    on Windows numpy's DLLs do not load while another thread waits on stdin, and the call
    that needed them never came back."""
    for name in ("numpy", "cv2"):
        importlib.import_module(name)
    load_onnxruntime()


class ColourModel:
    """The model at `MODEL`, on the GPU only while it reads."""

    def strip(self, still: bytes, box: Box) -> Any:
        width, height = STILL
        x0, x1 = (min(max(round(x * width), 0), width) for x in (box[0], box[2]))
        y0, y1 = (min(max(round(y * height), 0), height) for y in (box[1], box[3]))
        np = _numpy()
        picture = np.frombuffer(still, np.uint8)
        line = picture.reshape(height, width, 3)[y0:y1, x0:x1]
        if not line.size:  # off the picture
            return None
        if line.shape[0] >= _COLUMN * line.shape[1]:
            line = np.rot90(line)
        cv2 = importlib.import_module("cv2")
        size = (max(8, round(line.shape[1] * _HEIGHT / line.shape[0])), _HEIGHT)
        smaller = line.shape[0] > _HEIGHT
        how = cv2.INTER_AREA if smaller else cv2.INTER_CUBIC
        return cv2.resize(line.copy(), size, interpolation=how)

    def read(self, lines: Sequence[tuple[Any, str]]) -> list[Reading]:
        found = [Reading((), None)] * len(lines)
        readable = [
            n for n, (strip, text) in enumerate(lines) if strip is not None and text
        ]
        if not readable:
            return found
        # The model is gone once it has answered: a tool server lives as long as its
        # agent's session, and past the GPU's memory every scan running slows to a crawl.
        letters = _Loaded().letters([lines[n] for n in readable])
        for n, each in zip(readable, letters, strict=True):
            found[n] = Reading(each, self._ground(lines[n][0], each))
        return found

    def _ground(self, strip: Any, letters: Sequence[Letter]) -> Colour | None:
        """The one colour the letters are on, `None` when that is the picture."""
        np = _numpy()
        pixels = strip.reshape(-1, 3).astype(int)
        for colour in {each.colour for each in letters if each.tells}:
            pixels = pixels[abs(pixels - np.array(colour)).max(1) > _LETTERS]
        if not len(pixels):
            return None
        middle = np.median(pixels, axis=0)
        near = pixels[abs(pixels - middle).max(1) <= _NEAR]
        if len(near) < _PLATE * len(pixels):
            return None
        red, green, blue = np.median(near, axis=0).round().astype(int).tolist()
        return (red, green, blue)


class _Loaded:
    """The model on the GPU, for as long as this is kept."""

    def __init__(self) -> None:
        require_model()
        self._session = cuda_session(MODEL)
        words = self._session.get_modelmeta().custom_metadata_map["alphabet"]
        self._alphabet = {letter: n for n, letter in enumerate(json.loads(words))}

    def letters(self, lines: Sequence[tuple[Any, str]]) -> list[list[Letter]]:
        """The letters of each of the `lines`, a strip with its text."""
        widths = [strip.shape[1] for strip, _ in lines]
        # The widest first: it sizes its batch, and the memory it takes on the GPU serves
        # all the others.
        left = sorted(range(len(lines)), key=lambda n: -widths[n])
        found: dict[int, list[Letter]] = {}
        while left:
            size = min(_BATCH, max(1, _BATCH_WIDTH // widths[left[0]]))
            batch, left = left[:size], left[size:]
            found.update(
                zip(batch, self._batch([lines[n] for n in batch]), strict=True)
            )
        return [found[n] for n in range(len(lines))]

    def _batch(self, lines: Sequence[tuple[Any, str]]) -> list[list[Letter]]:
        np = _numpy()
        widths = [strip.shape[1] for strip, _ in lines]
        image = np.zeros((len(lines), 3, _HEIGHT, 4 * -(-max(widths) // 4)), np.uint8)
        tokens = np.zeros(
            (len(lines), 1 + max(len(text) for _, text in lines)), np.int64
        )
        tokens[:, 0] = self._alphabet[_START]
        for n, (strip, text) in enumerate(lines):
            image[n, :, :, : widths[n]] = strip.transpose(2, 0, 1)
            tokens[n, 1 : 1 + len(text)] = [self._token(letter) for letter in text]
        found, outlined = self._session.run(
            None, {"image": image, "widths": np.array(widths), "tokens": tokens}
        )
        values = (found.clip(0, 1) * 255).round().astype(int).tolist()
        return [
            [
                Letter(
                    letter,
                    tuple(values[n][at][:3]),
                    tuple(values[n][at][3:]) if outlined[n, at] > 0 else None,
                )
                for at, letter in enumerate(text)
            ]
            for n, (_, text) in enumerate(lines)
        ]

    def _token(self, letter: str) -> int:
        """The number of a `letter`, or of the plain form of it the model knows."""
        for each in (letter, unicodedata.normalize("NFKC", letter)):
            if each in self._alphabet:
                return self._alphabet[each]
        return self._alphabet[_SPACE if letter.isspace() else _UNKNOWN]


def _numpy() -> Any:
    return importlib.import_module("numpy")
