# /// script
# requires-python = ">=3.13,<3.15"
# dependencies = ["torch>=2.9", "onnx>=1.19", "onnxscript>=0.5", "einops>=0.8", "numpy>=2"]
# ///
"""Build the model `telop/colour_model.py` reads the colours of on-screen text with:
`uv run scripts/build_telop_colours.py` (once, about a minute; the packages it needs go
to a cache of their own, not into the project).

It writes `~/.cache/grillmaster/telop-colours.onnx`. The model is the 48 px text recognizer of manga-image-translator
(https://github.com/zyddnys/manga-image-translator), which was trained to tell the colour
of each letter and of its outline too. Its code and weights are GPL-3.0, so neither is in
this repository: both are fetched from there, pinned by hash, and stay on this machine.

What is exported is not the recognizer but one question to it: given a line's picture and
the text it is known to say, what are the colours of each letter? (`tokens` in, colours
out, one pass; the recognizer itself goes letter by letter.)
"""

from __future__ import annotations

import hashlib
import json
import math
import tempfile
import urllib.request
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional, Union

import einops
import numpy as np
import onnx
import torch
from torch import nn
from torch.nn import functional

_SOURCE = "https://raw.githubusercontent.com/zyddnys/manga-image-translator"
_COMMIT = "d7ede06e605a52a8918929c13ae8b24a719ec3ba"
_RELEASE = (
    "https://github.com/zyddnys/manga-image-translator/releases/download/beta-0.3"
)
_FILES = {
    "network.py": (
        f"{_SOURCE}/{_COMMIT}/manga_translator/ocr/model_48px.py",
        "6f5a8aee4af67223f2b11a9421dd873a18ce78d2deebd6a75be81b5db18ae453",
    ),
    "positions.py": (
        f"{_SOURCE}/{_COMMIT}/manga_translator/ocr/xpos_relative_position.py",
        "27420e6068ab687a084878a4be6c59a245290927fd51057dc9f65838e24e694f",
    ),
    "weights.ckpt": (
        f"{_RELEASE}/ocr_ar_48px.ckpt",
        "29daa46d080818bb4ab239a518a88338cbccff8f901bef8c9db191a7cb97671d",
    ),
    "alphabet.txt": (
        f"{_RELEASE}/alphabet-all-v7.txt",
        "f5722368146aa0fbcc9f4726866e4efc3203318ebb66c811d8cbbe915576538a",
    ),
}
# `telop.colour_model.MODEL`, which this script's own environment cannot import.
_OUT = Path.home() / ".cache" / "grillmaster" / "telop-colours.onnx"
_LONGEST = 768
_OPSET = 18


def _fetch(folder: Path) -> None:
    for name, (url, digest) in _FILES.items():
        print(f"Fetching {url}")
        with urllib.request.urlopen(url) as response:  # noqa: S310 - https, pinned
            data = response.read()
        found = hashlib.sha256(data).hexdigest()
        if found != digest:
            raise SystemExit(f"{url} has changed: SHA-256 {found}, not {digest}")
        (folder / name).write_bytes(data)


def _network(folder: Path) -> tuple[Any, list[str]]:
    """The recognizer with its weights, and its alphabet."""
    names: dict[str, Any] = {
        "math": math,
        "defaultdict": defaultdict,
        "Callable": Callable,
        "List": list,
        "Optional": Optional,
        "Tuple": tuple,
        "Union": Union,
        "einops": einops,
        "np": np,
        "torch": torch,
        "nn": nn,
        "F": functional,
    }
    exec((folder / "positions.py").read_text("utf-8"), names)  # noqa: S102 - pinned
    # The network alone: what is before it belongs to that project's own pipeline.
    code = (folder / "network.py").read_text("utf-8")
    exec(code[code.index("class ConvNeXtBlock") :], names)  # noqa: S102 - pinned
    # Not `splitlines`: some of its letters are line breaks to that.
    alphabet = (folder / "alphabet.txt").read_text("utf-8").split("\n")[:-1]
    network = names["OCR"](alphabet, _LONGEST)
    weights = torch.load(folder / "weights.ckpt", weights_only=True, map_location="cpu")
    network.load_state_dict(weights)
    return network, alphabet


class LetterColours(nn.Module):
    """`image` (N, 3, 48, W; RGB bytes, lines padded on the right), the `widths` of its
    lines (N) and the `tokens` of their texts (N, L; the start token first) -> `colours`
    (N, L, 6; letters then outline, 0 to 1) and `outlined` (N, L; above 0 where a letter
    has an outline), each at the letter's place in the text."""

    def __init__(self, network: Any) -> None:
        super().__init__()
        self.network = network

    def forward(
        self, image: torch.Tensor, widths: torch.Tensor, tokens: torch.Tensor
    ) -> tuple[torch.Tensor, torch.Tensor]:
        network = self.network
        pixels = (image.to(torch.float32) - 127.5) / 127.5
        seen = network.backbone(pixels).squeeze(2).permute(0, 2, 1)
        # A line's own feature columns: one for 4 pixels, and the two at its end.
        columns = (widths + 3) // 4 + 2
        padding = torch.arange(seen.shape[1])[None, :] >= columns[:, None]
        for layer in network.encoders:
            own = layer.norm1(seen)
            seen = seen + layer.self_attn(own, own, own, key_padding_mask=padding)[0]
            seen = seen + layer.linear2(
                layer.activation(layer.linear1(layer.norm2(seen)))
            )
        length = tokens.shape[1]
        later = torch.triu(torch.full((length, length), float("-inf")), 1)
        told = network.embd(tokens)
        for layer in network.decoders:
            own = layer.norm1(told)
            told = told + layer.self_attn(own, own, own, attn_mask=later)[0]
            told = (
                told
                + layer.multihead_attn(
                    layer.norm2(told), seen, seen, key_padding_mask=padding
                )[0]
            )
            told = told + layer.linear2(
                layer.activation(layer.linear1(layer.norm3(told)))
            )
        found = network.color_pred1(told)
        outline = network.color_pred_bg_ind(found)
        colours = torch.cat(
            [network.color_pred_fg(found), network.color_pred_bg(found)], 2
        )
        return colours, outline[..., 1] - outline[..., 0]


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="grill-telop-colours-") as scratch:
        folder = Path(scratch)
        _fetch(folder)
        network, alphabet = _network(folder)
    model = LetterColours(network).eval()
    example = (
        torch.zeros(2, 3, 48, 256, dtype=torch.uint8),
        torch.tensor([256, 150]),
        torch.ones(2, 9, dtype=torch.long),
    )
    lines, width, length = "lines", "width", "length"
    _OUT.parent.mkdir(parents=True, exist_ok=True)
    partial = _OUT.with_suffix(".partial")
    torch.onnx.export(
        model,
        example,
        partial,
        input_names=["image", "widths", "tokens"],
        output_names=["colours", "outlined"],
        dynamic_axes={
            "image": {0: lines, 3: width},
            "widths": {0: lines},
            "tokens": {0: lines, 1: length},
            "colours": {0: lines, 1: length},
            "outlined": {0: lines, 1: length},
        },
        opset_version=_OPSET,
        dynamo=False,
    )
    exported = onnx.load(partial)
    # The numbers of its tokens, with the model: one is no use without the other.
    onnx.helper.set_model_props(
        exported, {"alphabet": json.dumps(alphabet, ensure_ascii=False)}
    )
    onnx.save(exported, partial)
    partial.replace(_OUT)
    print(f"Wrote {_OUT} ({_OUT.stat().st_size / 1e6:.0f} MB)")


if __name__ == "__main__":
    main()
