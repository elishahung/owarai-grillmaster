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
from functools import cached_property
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
# Lines read at once, alike in length.
_BATCH = 16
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
    """The model at `MODEL`, loaded when it is first used."""

    def strip(self, still: bytes, box: Box) -> Any:
        width, height = STILL
        x0, x1 = (min(max(round(x * width), 0), width) for x in (box[0], box[2]))
        y0, y1 = (min(max(round(y * height), 0), height) for y in (box[1], box[3]))
        picture = self._numpy.frombuffer(still, self._numpy.uint8)
        line = picture.reshape(height, width, 3)[y0:y1, x0:x1]
        if not line.size:  # off the picture
            return None
        if line.shape[0] >= _COLUMN * line.shape[1]:
            line = self._numpy.rot90(line)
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
        # The longest first: the memory it takes on the GPU serves all the others, while
        # ever longer ones took three times as much (6 GB for 900 lines).
        readable.sort(key=lambda n: -lines[n][0].shape[1])
        for first in range(0, len(readable), _BATCH):
            batch = readable[first : first + _BATCH]
            letters = self._letters([lines[n] for n in batch])
            for n, each in zip(batch, letters, strict=True):
                found[n] = Reading(each, self._ground(lines[n][0], each))
        return found

    def _letters(self, lines: Sequence[tuple[Any, str]]) -> list[list[Letter]]:
        np = self._numpy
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

    def _ground(self, strip: Any, letters: Sequence[Letter]) -> Colour | None:
        """The one colour the letters are on, `None` when that is the picture."""
        np = self._numpy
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

    def _token(self, letter: str) -> int:
        """The number of a `letter`, or of the plain form of it the model knows."""
        for each in (letter, unicodedata.normalize("NFKC", letter)):
            if each in self._alphabet:
                return self._alphabet[each]
        return self._alphabet[_SPACE if letter.isspace() else _UNKNOWN]

    @cached_property
    def _numpy(self) -> Any:
        return importlib.import_module("numpy")

    @cached_property
    def _session(self) -> Any:
        require_model()
        return cuda_session(MODEL)

    @cached_property
    def _alphabet(self) -> dict[str, int]:
        words = self._session.get_modelmeta().custom_metadata_map["alphabet"]
        return {letter: n for n, letter in enumerate(json.loads(words))}
