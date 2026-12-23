"""ASR failures."""

from __future__ import annotations


class AsrError(Exception):
    """The speech recognizer could not be called, or its response is
    unusable."""
