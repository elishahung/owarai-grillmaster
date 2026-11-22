"""What every source platform provides: the `SourcePlatform` protocol.

A platform turns a video ID into the URL yt-dlp is given, says whether
downloads send the configured cookies, fetches the metadata yt-dlp does not
read (talents, the raw on-air label, the original air time, the titles and
lengths a flat playlist listing lacks) and resolves the broadcast date
announcements use. Extras and dates are best-effort: a
platform API failure is logged and yields nothing, so missing metadata never
blocks a run.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol

from grillmaster.core.source_id import source_url

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import date

    from grillmaster.core.source_id import Platform
    from grillmaster.core.talent import Talent
    from grillmaster.sources.http import JsonHttp
    from grillmaster.sources.ytdlp import VideoInfo


class CookiePolicy(StrEnum):
    # Send `paths.cookies` (TVer/ABEMA/YouTube may need a signed-in session).
    CONFIGURED = "configured"
    # Never send cookies: some accounts get a restricted format list.
    ANONYMOUS = "anonymous"


@dataclass(frozen=True, slots=True)
class SourceExtras:
    """Platform metadata beyond yt-dlp's info.

    `broadcast_label` is the raw on-air label (e.g. "7月8日(火)放送分",
    "2018年放送"); `on_air_epoch` is an original air time the platform API
    reported (Unix seconds).
    """

    talents: tuple[Talent, ...] = ()
    broadcast_label: str | None = None
    on_air_epoch: int | None = None


@dataclass(frozen=True, slots=True)
class ListedVideo:
    """A playlist video's title and length (seconds) from the platform API."""

    title: str
    duration: float


class SourcePlatform(Protocol):
    """Implementations subclass this protocol explicitly (one instance each)."""

    platform: Platform
    cookie_policy: CookiePolicy
    # Whether yt-dlp's description is program information rather than
    # uploader notes.
    describes_program: bool
    # Bytes per ranged HTTP request; None leaves the choice to yt-dlp.
    http_chunk_size: int | None = None

    def url(self, video_id: str) -> str:
        """The watch URL yt-dlp is given."""
        return source_url(self.platform, video_id)

    def fetch_extras(self, video_id: str, http: JsonHttp) -> SourceExtras:
        """Talents, on-air label and air time; never raises."""
        ...

    def resolve_broadcast_date(
        self, info: VideoInfo, extras: SourceExtras
    ) -> date | None:
        """The platform-local date the show was announced as aired/published."""
        ...

    def describe_playlist(
        self,
        url: str,  # noqa: ARG002 - the default describes nothing
        http: JsonHttp,  # noqa: ARG002
    ) -> Mapping[str, ListedVideo]:
        """Titles and lengths by video ID for a playlist whose flat yt-dlp
        listing leaves them out (default: none); never raises."""
        return {}

    def before_download(self) -> None:
        """Prepare yt-dlp's process-wide state for a download (default: nothing)."""
        return
