"""What the speech recognizer hands back: `WordToken`s for the SRT builder
and, priced per audio length, a `TranscriptionCost`."""

from __future__ import annotations

from dataclasses import dataclass

_SECONDS_PER_HOUR = 3600


@dataclass(frozen=True)
class WordToken:
    """One timed word (in Japanese mostly one character or a punctuation
    mark); `speaker_id` is the provider's diarized label."""

    text: str
    start: float
    end: float
    speaker_id: str | None


@dataclass(frozen=True, slots=True)
class TranscriptionCost:
    """Billed audio length and its price."""

    audio_duration_s: float
    total_usd: float

    @classmethod
    def priced(cls, audio_duration_s: float, usd_per_hour: float) -> TranscriptionCost:
        duration = max(0.0, audio_duration_s)
        return cls(duration, duration / _SECONDS_PER_HOUR * usd_per_hour)


def split_leading_mark(token: WordToken, marks: str) -> list[WordToken]:
    """`token` with a leading mark from `marks` split off as its own
    zero-length token (`。1934` → `。` + `1934`), else `[token]`."""
    if len(token.text) <= 1 or token.text[0] not in marks:
        return [token]
    return [
        WordToken(token.text[0], token.start, token.start, token.speaker_id),
        WordToken(token.text[1:], token.start, token.end, token.speaker_id),
    ]
