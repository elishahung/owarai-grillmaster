"""GPU OCR of the sampled frames: PP-OCRv5 server detection with PP-OCRv6
medium Japanese recognition, through RapidOCR on onnxruntime's CUDA provider.

The pair won a 2026-10 benchmark on 44 hand-labelled variety-show frames:
1.5 % character error on content cards, no line missed, and the only
detector whose boxes stay put (1 to 3 px of jitter) on a static card, which the
tracking relies on; about 6 frames/s on an RTX 5090. LLM-backed OCR models
read a little better but cost seconds per frame; the telop skill keeps the
comparison.

The packages are an optional extra (`uv sync --extra telop`) and are
imported on first use; a missing package or CUDA provider fails loudly
rather than falling back to the CPU.
"""

from __future__ import annotations

import importlib
import importlib.util
from functools import partial
from typing import TYPE_CHECKING, Any

from loguru import logger

from grillmaster.core.json_artifact import load_model, write_model
from grillmaster.core.models import StrictModel
from grillmaster.telop.errors import TelopError
from grillmaster.telop.scan import SAMPLE_FPS, TelopScan, TextRead, char_size

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from grillmaster.telop.scan import Box

# Frames are sampled at exactly this size, so boxes divide by it.
SAMPLE_SIZE = (1920, 1080)
# Reads are saved every this many frames (about 30 s of OCR), so an
# interrupted scan loses at most that much.
BATCH_FRAMES = 200
_CUDA = "CUDAExecutionProvider"
# The detector's box reaches past the text it reads, outline and shadow
# included, the more the bigger the text: by about this share of the
# character size less these pixels on every side (fitted on 83 cards of 13
# episodes, 2026-10-28; 10 px or more into the text on 4 % of the edges).
_MARGIN_SHARE = 0.22
_MARGIN_LESS_PX = 20.0


def text_box(box: Box) -> Box:
    """`box` without the detector's margin: the text's own extent, so what
    is set against it sits against the card. An edge the frame cut keeps
    its place: the margin past it was never in the box."""
    width, height = SAMPLE_SIZE
    margin = max(0.0, _MARGIN_SHARE * char_size(box) * height - _MARGIN_LESS_PX)

    def inward(low: float, high: float, pixels: int) -> tuple[float, float]:
        cut_low, cut_high = low * pixels < 1, high * pixels > pixels - 1
        return (
            low if cut_low else low + margin / pixels,
            high if cut_high else high - margin / pixels,
        )

    x0, x1 = inward(box[0], box[2], width)
    y0, y1 = inward(box[1], box[3], height)
    return (x0, y0, x1, y1)


# Every text box OCR finds in one `SAMPLE_SIZE` frame.
type OcrEngine = Callable[[Path], list[TextRead]]


def _reads(result: Any) -> list[TextRead]:
    """A RapidOCR result as reads, boxes as fractions of the frame."""
    if not result.txts:
        return []
    width, height = SAMPLE_SIZE
    reads: list[TextRead] = []
    for polygon, text, score in zip(
        result.boxes, result.txts, result.scores, strict=True
    ):
        xs = [float(point[0]) for point in polygon]
        ys = [float(point[1]) for point in polygon]
        box = (min(xs) / width, min(ys) / height, max(xs) / width, max(ys) / height)
        reads.append(TextRead(box=box, text=str(text), score=float(score)))
    return reads


_PACKAGES = ("onnxruntime", "rapidocr")


def _missing(name: str) -> TelopError:
    return TelopError(
        f"Telop OCR needs the optional packages ({name} is missing): "
        "run `uv sync --extra telop`"
    )


def require_packages() -> None:
    """`TelopError` unless the optional extra is installed; cheap (nothing
    is imported), for a check before a run starts."""
    for name in _PACKAGES:
        if importlib.util.find_spec(name) is None:
            raise _missing(name)


# onnxruntime's CUDA provider: the default EXHAUSTIVE search re-tunes for every crop
# shape, and an arena grown by request, not by doubling, takes ~5.7 GB instead of ~7.4.
_CUDA_OPTIONS = {
    "cudnn_conv_algo_search": "HEURISTIC",
    "arena_extend_strategy": "kSameAsRequested",
}


def _package(name: str) -> Any:
    try:
        return importlib.import_module(name)
    except ImportError as error:
        raise _missing(error.name or name) from error


def load_onnxruntime() -> Any:
    """onnxruntime with its CUDA provider; `TelopError` without."""
    onnxruntime = _package("onnxruntime")
    onnxruntime.preload_dlls()
    if _CUDA not in onnxruntime.get_available_providers():
        raise TelopError(
            f"onnxruntime has no {_CUDA}; telop OCR runs on the GPU only "
            "(install onnxruntime-gpu through `uv sync --extra telop`)"
        )
    return onnxruntime


def cuda_session(model: Path) -> Any:
    """An onnxruntime session of a `model` on CUDA; `TelopError` without the extra or
    CUDA."""
    onnxruntime = load_onnxruntime()
    options = onnxruntime.SessionOptions()
    options.log_severity_level = 3  # Not the operators it leaves on the CPU.
    try:
        # Its fallback is the CPU, with a notice on stdout: a tool server's channel.
        return onnxruntime.InferenceSession(
            str(model),
            options,
            providers=[(_CUDA, _CUDA_OPTIONS)],
            enable_fallback=False,
        )
    except RuntimeError as error:
        raise TelopError(f"CUDA did not take {model.name}: {error}") from error


def gpu_engine() -> OcrEngine:
    """The RapidOCR engine on CUDA; `TelopError` without the extra or CUDA."""
    load_onnxruntime()
    rapidocr = _package("rapidocr")
    engine = rapidocr.RapidOCR(
        params={
            "Global.use_cls": False,
            "Det.ocr_version": rapidocr.OCRVersion.PPOCRV5,
            "Det.model_type": rapidocr.ModelType.SERVER,
            "Det.lang_type": rapidocr.LangDet.CH,
            "Rec.ocr_version": rapidocr.OCRVersion.PPOCRV6,
            "Rec.model_type": rapidocr.ModelType("medium"),
            "Rec.lang_type": rapidocr.LangRec("japan"),
            "EngineConfig.onnxruntime.use_cuda": True,
            **{
                f"EngineConfig.onnxruntime.cuda_ep_cfg.{name}": value
                for name, value in _CUDA_OPTIONS.items()
            },
        }
    )
    # Not a closure: a failed read's frames would keep the engine, and its
    # VRAM, past `traceback.clear_frames` (`stages._telop.scan`).
    return partial(_read_image, engine)


def _read_image(engine: Any, image: Path) -> list[TextRead]:
    return _reads(engine(str(image)))


class _Batch(StrictModel):
    """`BATCH_FRAMES` consecutive frames' reads, saved as the scan runs."""

    frames: list[list[TextRead]]


def read_frames(
    engine: OcrEngine,
    frames: Sequence[Path],
    batch_cache: Callable[[int], Path],
    *,
    advance: Callable[[float], None],
) -> TelopScan:
    """OCR every frame of a `SAMPLE_FPS` sampling, in order.

    Every `BATCH_FRAMES` reads are saved to `batch_cache(n)`, and the batches
    already saved (a scan cut short), up to the first missing one, stand for
    the first frames, which are not read again: the sampling is the same
    every run.
    """
    reads: list[list[TextRead]] = []
    # Counted, not derived from the reads: a batch saved under another
    # `BATCH_FRAMES` keeps its own length.
    batches = 0
    while (saved := load_model(batch_cache(batches), _Batch)) is not None:
        reads.extend(saved.frames)
        batches += 1
    if reads:
        logger.info(f"Telop OCR resumes at frame {len(reads)} of {len(frames)}")
        advance(len(reads))
    batch: list[list[TextRead]] = []
    for frame in frames[len(reads) :]:
        batch.append(engine(frame))
        advance(1)
        if len(batch) == BATCH_FRAMES:
            write_model(batch_cache(batches), _Batch(frames=batch))
            reads.extend(batch)
            batches += 1
            batch = []
    reads.extend(batch)
    return TelopScan(fps=SAMPLE_FPS, frames=reads)
