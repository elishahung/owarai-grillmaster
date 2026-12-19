"""Every path inside a project directory, and nothing else.

Deliverables live at the root (`video.mp4` with its `video.cht.srt` /
`video.cht.ass` and the optional `video.xml` beside it, `poster.jpg`, `cover.png`, `.subs/`); each stage keeps its intermediates in its own `.work/NN_<stage>/`
(`NN` = `StageKey.number`); side tasks and packaging get unnumbered
`.work/side/<task>/` and `.work/package/`. No other module spells a project
path: stages and the pipeline ask this class and hand the paths on (to
packaging, the tool manifest and other domain code).

Everything but the deliverables sits in dot directories (`.subs/`, `.logs/`,
`.work/`), which media servers (Plex, Infuse) skip, so their intermediate
videos and clips are never scanned as episodes.

`ProjectLayout` is a pure path calculator. It never creates directories; the
only filesystem reads are the `effective_*` / `briefing_before` existence
checks and the `archive_discards` listing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from grillmaster.core.srt import chunk_range_name
from grillmaster.core.stage_key import SideTaskKey, StageKey
from grillmaster.core.tool_session import WATCH_MEDIA_FILES

if TYPE_CHECKING:
    from datetime import datetime
    from pathlib import Path

_SESSION_DIR_NAME = "session"
# The pre-pass writes the briefing; these stages may each write a corrected
# copy under the same name in their own directory. Newest first.
_BRIEFING_FILE_NAME = "briefing.json"
_BRIEFING_CORRECTORS = (StageKey.PROOFREAD, StageKey.GLOSSARY)


def session_dir(parent: Path, *, label: str = "") -> Path:
    """Session record directory under `parent` for one agent task's first
    attempt; the agent runner puts retries beside it
    (`core.paths.attempt_path`: `session.2/`, `session.3/`) and a handoff's
    sessions next to that (`core.paths.handoff_path`: `session_fix/`).

    `label` tells apart several tasks sharing one parent (chat translation
    labels batches by their file stem, `ProjectLayout.chat_batch(i).stem`,
    and the polish pass `polish`): `session_<label>/`. Names stay short for
    the MAX_PATH budget.
    """
    name = f"{_SESSION_DIR_NAME}_{label}" if label else _SESSION_DIR_NAME
    return parent / name


def _stamp(at: datetime) -> str:
    return f"{at:%Y%m%d-%H%M%S}"


@dataclass(frozen=True, slots=True)
class ProjectLayout:
    root: Path

    @classmethod
    def for_id(cls, projects_root: Path, video_id: str) -> ProjectLayout:
        """The layout of project `video_id` under `projects_root`."""
        return cls(projects_root / video_id)

    # --- root deliverables --------------------------------------------------

    @property
    def project_json(self) -> Path:
        return self.root / "project.json"

    @property
    def video(self) -> Path:
        """The video every stage processes (cut to the section, if any)."""
        return self.root / "video.mp4"

    @property
    def poster(self) -> Path:
        """The platform thumbnail yt-dlp downloads."""
        return self.root / "poster.jpg"

    @property
    def cover(self) -> Path:
        """The generated cover image (side task)."""
        return self.root / "cover.png"

    @property
    def subs_dir(self) -> Path:
        return self.root / ".subs"

    @property
    def ja_srt(self) -> Path:
        """Japanese SRT built from ASR (transcript stage)."""
        return self.subs_dir / "ja.srt"

    @property
    def ja_voiced_srt(self) -> Path:
        """`ja_srt` with diarized voice tags (`[V2] `) for the agents
        (transcript stage)."""
        return self.subs_dir / "ja.voiced.srt"

    @property
    def ja_official_srt(self) -> Path:
        """Normalized platform closed captions (combine stage; often absent)."""
        return self.subs_dir / "ja.official.srt"

    @property
    def cht_srt(self) -> Path:
        """Finalized Traditional Chinese SRT, beside `video` and sharing its
        stem, so players load it automatically."""
        return self._beside_video("cht.srt")

    @property
    def cht_ass(self) -> Path:
        """Styled Traditional Chinese ASS, beside `video` like `cht_srt`: the
        dialogue with the translated telops and the notes (the compose
        delivery step), one track for players."""
        return self._beside_video("cht.ass")

    @property
    def infuse_metadata(self) -> Path:
        """Infuse's metadata sidecar, beside `video` like `cht_srt` (written
        on archive when `[features] infuse_metadata` is on)."""
        return self._beside_video("xml")

    def _beside_video(self, suffix: str) -> Path:
        video = self.video
        return video.with_name(f"{video.stem}.{suffix}")

    @property
    def chat_cht_json(self) -> Path:
        """Translated live chat (`--chat` only)."""
        return self.subs_dir / "chat.cht.json"

    @property
    def notes_cht_json(self) -> Path:
        """Translator's notes (notes stage); burned in at package time."""
        return self.subs_dir / "notes.cht.json"

    @property
    def logs_dir(self) -> Path:
        return self.root / ".logs"

    def run_log(self, started_at: datetime) -> Path:
        return self.logs_dir / f"run-{_stamp(started_at)}.log"

    def events_log(self, started_at: datetime) -> Path:
        return self.logs_dir / f"events-{_stamp(started_at)}.jsonl"

    # --- work directories ---------------------------------------------------

    @property
    def work_root(self) -> Path:
        return self.root / ".work"

    def work_dir(self, key: StageKey) -> Path:
        """`.work/NN_<stage>/`, the only directory stage `key` writes into
        besides its declared deliverables."""
        return self.work_root / f"{key.number:02d}_{key.value}"

    def side_dir(self, key: SideTaskKey) -> Path:
        return self.work_root / "side" / key.value

    @property
    def package_work_dir(self) -> Path:
        return self.work_root / "package"

    @property
    def agent_workspaces(self) -> tuple[Path, ...]:
        """Directories where agents create files of their own choosing.

        Refine and glossary agents edit SRTs and write reports in their stage
        directory; the cover agent works in its side directory. The MAX_PATH
        budget (`project.naming`) leaves extra room under these.
        """
        return (
            self.work_dir(StageKey.REFINE),
            self.work_dir(StageKey.GLOSSARY),
            self.side_dir(SideTaskKey.COVER),
        )

    def session_parents(self, chunk: tuple[int, int]) -> tuple[Path, ...]:
        """Directories that hold agent session records (`session_dir`).

        `chunk` (an inclusive SRT index range) stands for every chunk
        directory.
        """
        return (
            self.work_dir(StageKey.REVEALS),
            self.work_dir(StageKey.PREPASS),
            self.chunk_dir(*chunk),
            self.work_dir(StageKey.REFINE),
            self.work_dir(StageKey.GLOSSARY),
            self.work_dir(StageKey.PROOFREAD),
            self.work_dir(StageKey.CHAT_TRANSLATE),
            self.work_dir(StageKey.TELOP),
            self.work_dir(StageKey.NOTES),
            self.side_dir(SideTaskKey.COVER),
            self.side_dir(SideTaskKey.DATE_RESEARCH),
            self.package_work_dir,
        )

    def frames_dirs(self, chunk: tuple[int, int]) -> tuple[Path, ...]:
        """Directories the frame tools save extracted frames into.

        `chunk` stands for every chunk directory, as in `session_parents`.
        """
        return (
            self.reveals_frames_dir,
            self.prepass_frames_dir,
            self.chunk_frames_dir(*chunk),
            self.refine_frames_dir,
            self.glossary_frames_dir,
            self.proofread_frames_dir,
            self.telop_frames_dir,
            self.notes_frames_dir,
        )

    # --- per-stage artifacts ------------------------------------------------

    @property
    def metadata_info(self) -> Path:
        """yt-dlp's info JSON."""
        return self.work_dir(StageKey.METADATA) / "info.json"

    def metadata_entry_info(self, entry: int) -> Path:
        """yt-dlp's info JSON of a compilation's `entry` (1-based)."""
        return self.work_dir(StageKey.METADATA) / "entries" / f"{entry:02d}.json"

    @property
    def download_parts_dir(self) -> Path:
        """Numbered video parts and the raw platform caption files yt-dlp
        writes next to them (`<part>.<lang>.srt`)."""
        return self.work_dir(StageKey.DOWNLOAD) / "parts"

    def download_entry_dir(self, entry: int) -> Path:
        """A compilation `entry`'s numbered parts (1-based), and its
        thumbnail (`thumbnail.jpg`) after the first entry's `poster`."""
        return self.download_parts_dir / f"{entry:02d}"

    @property
    def full_video(self) -> Path:
        """The downloaded parts joined, uncut; combine cuts it (keeping it)
        or moves it to `video`."""
        return self.work_dir(StageKey.DOWNLOAD) / "full.mp4"

    @property
    def chat_raw(self) -> Path:
        """yt-dlp's live-chat replay (JSON lines)."""
        return self.work_dir(StageKey.CHAT_FETCH) / "live_chat.jsonl"

    @property
    def chat_messages(self) -> Path:
        """Normalized, section-rebased chat messages."""
        return self.work_dir(StageKey.CHAT_FETCH) / "messages.json"

    @property
    def audio(self) -> Path:
        return self.work_dir(StageKey.AUDIO) / "audio.ogg"

    @property
    def asr_json(self) -> Path:
        return self.work_dir(StageKey.ASR) / "asr.json"

    @property
    def asr_upload(self) -> Path:
        """MAI's FLAC upload: made per request and deleted after it."""
        return self.work_dir(StageKey.ASR) / "upload.flac"

    @property
    def reveals_json(self) -> Path:
        """The reveal cuts the transcript opens blocks at."""
        return self.work_dir(StageKey.REVEALS) / "reveals.json"

    @property
    def reveals_frames_dir(self) -> Path:
        return self.work_dir(StageKey.REVEALS) / "frames"

    @property
    def prepass_briefing(self) -> Path:
        return self.work_dir(StageKey.PREPASS) / _BRIEFING_FILE_NAME

    @property
    def prepass_frames_dir(self) -> Path:
        return self.work_dir(StageKey.PREPASS) / "frames"

    def chunk_dir(self, from_index: int, to_index: int) -> Path:
        return self.work_dir(StageKey.CHUNKS) / chunk_range_name(from_index, to_index)

    def chunk_frames_dir(self, from_index: int, to_index: int) -> Path:
        return self.chunk_dir(from_index, to_index) / "frames"

    def chunk_audio(self, from_index: int, to_index: int) -> Path:
        return self.chunk_dir(from_index, to_index) / "audio.ogg"

    def chunk_translation(self, from_index: int, to_index: int) -> Path:
        """The chunk's `{blocks: [{index, text}]}` output (fixed-name cache)."""
        return self.chunk_dir(from_index, to_index) / "translation.json"

    @property
    def merged_srt(self) -> Path:
        """All chunk translations merged back onto the Japanese timecodes."""
        return self.work_dir(StageKey.CHUNKS) / "merged.srt"

    @property
    def refined_srt(self) -> Path:
        return self.work_dir(StageKey.REFINE) / "refined.srt"

    @property
    def refine_report(self) -> Path:
        return self.work_dir(StageKey.REFINE) / "report.md"

    @property
    def refine_frames_dir(self) -> Path:
        return self.work_dir(StageKey.REFINE) / "frames"

    @property
    def glossary_checked_srt(self) -> Path:
        return self.work_dir(StageKey.GLOSSARY) / "checked.srt"

    @property
    def glossary_briefing(self) -> Path:
        """The glossary check's corrected briefing; written only when an
        accepted run fixed the pre-pass one."""
        return self.work_dir(StageKey.GLOSSARY) / _BRIEFING_FILE_NAME

    @property
    def glossary_briefing_candidate(self) -> Path:
        """The agent's correction before acceptance; never read downstream."""
        return self.work_dir(StageKey.GLOSSARY) / "briefing.candidate.json"

    @property
    def glossary_report(self) -> Path:
        return self.work_dir(StageKey.GLOSSARY) / "report.md"

    @property
    def glossary_frames_dir(self) -> Path:
        return self.work_dir(StageKey.GLOSSARY) / "frames"

    @property
    def proofread_aligned(self) -> Path:
        """Dossier: every block's Japanese and current Chinese, one row each."""
        return self.work_dir(StageKey.PROOFREAD) / "aligned.tsv"

    @property
    def proofread_history(self) -> Path:
        """Dossier: the blocks earlier passes changed, the chunk seams."""
        return self.work_dir(StageKey.PROOFREAD) / "history.md"

    @property
    def proofread_srt(self) -> Path:
        """`glossary_checked_srt` with the accepted proofread fixes applied."""
        return self.work_dir(StageKey.PROOFREAD) / "proofread.srt"

    @property
    def proofread_briefing(self) -> Path:
        """The proofread's corrected briefing; written only when an accepted
        run changed it."""
        return self.work_dir(StageKey.PROOFREAD) / _BRIEFING_FILE_NAME

    @property
    def proofread_answer(self) -> Path:
        """The proofread agent's accepted answer, as returned."""
        return self.work_dir(StageKey.PROOFREAD) / "answer.json"

    @property
    def proofread_report(self) -> Path:
        return self.work_dir(StageKey.PROOFREAD) / "report.md"

    @property
    def proofread_frames_dir(self) -> Path:
        return self.work_dir(StageKey.PROOFREAD) / "frames"

    @property
    def proofread_watch_clip_dir(self) -> Path:
        """The `watch_clip` tool's clips and records, one dir per span."""
        return self.work_dir(StageKey.PROOFREAD) / "watch_clip"

    def archive_discards(self) -> tuple[Path, ...]:
        """Existing files the archive move drops: the `watch_clip` tool's
        clips and audio, which nothing reads once their span's records are
        kept, and an ASR upload a killed run left behind."""
        spans = self.proofread_watch_clip_dir
        media = (path for name in WATCH_MEDIA_FILES for path in spans.glob(f"*/{name}"))
        upload = (self.asr_upload,) if self.asr_upload.is_file() else ()
        return tuple(sorted((*media, *upload)))

    @property
    def chat_batches_dir(self) -> Path:
        return self.work_dir(StageKey.CHAT_TRANSLATE) / "batches"

    def chat_batch(self, index: int) -> Path:
        """One translated chat batch (fixed-name cache)."""
        return self.chat_batches_dir / f"batch_{index:04d}.json"

    @property
    def chat_polish(self) -> Path:
        """Whole-stream polish corrections (fixed-name cache)."""
        return self.work_dir(StageKey.CHAT_TRANSLATE) / "polish.json"

    # --- side tasks and packaging -------------------------------------------

    @property
    def date_research_result(self) -> Path:
        """The research agent's full verdict and evidence."""
        return self.side_dir(SideTaskKey.DATE_RESEARCH) / "result.json"

    @property
    def telop_scan(self) -> Path:
        """Per-frame OCR reads of the telop scan (fixed-name cache)."""
        return self.side_dir(SideTaskKey.TELOP_SCAN) / "scan.json"

    @property
    def telop_scan_batches(self) -> Path:
        """OCR reads saved batch by batch while the scan runs, so a scan cut
        short resumes; removed once `telop_scan` is written."""
        return self.side_dir(SideTaskKey.TELOP_SCAN) / "batches"

    def telop_scan_batch(self, index: int) -> Path:
        """One batch of the telop scan's OCR reads."""
        return self.telop_scan_batches / f"batch_{index:04d}.json"

    @property
    def telop_cards(self) -> Path:
        """Telop cards after the rule pre-filter, the selector's input."""
        return self.work_dir(StageKey.TELOP) / "cards.json"

    @property
    def telop_frames_dir(self) -> Path:
        """Stills the telop selector fetched with `get_frames`."""
        return self.work_dir(StageKey.TELOP) / "frames"

    @property
    def telop_previews_dir(self) -> Path:
        """Drafts of boards the telop selector drew with `preview_board`."""
        return self.work_dir(StageKey.TELOP) / "previews"

    @property
    def telop_cht_json(self) -> Path:
        """Selected, translated telops; burned in at package time."""
        return self.subs_dir / "telop.cht.json"

    @property
    def telop_ass(self) -> Path:
        """Telop ASS layer rendered at package time."""
        return self.package_work_dir / "telop.ass"

    @property
    def notes_frames_dir(self) -> Path:
        """Stills the notes agent fetched with `get_frames`."""
        return self.work_dir(StageKey.NOTES) / "frames"

    @property
    def notes_probe(self) -> Path:
        """`grill notes --probe`'s answer: the candidates the agent weighed
        and whether it would note each (rewritten every probe)."""
        return self.work_dir(StageKey.NOTES) / "probe.json"

    @property
    def notes_probe_report(self) -> Path:
        """`notes_probe` as a table to read."""
        return self.work_dir(StageKey.NOTES) / "probe.md"

    @property
    def notes_ass(self) -> Path:
        """Notes ASS layer rendered at package time."""
        return self.package_work_dir / "notes.ass"

    @property
    def dialogue_ass(self) -> Path:
        """Dialogue ASS layer rendered at package time from `cht_srt`."""
        return self.package_work_dir / "dialogue.ass"

    @property
    def chat_panel_ass(self) -> Path:
        """Chat-panel ASS rendered at package time for the chosen layout."""
        return self.package_work_dir / "chat.ass"

    # --- derived ------------------------------------------------------------

    def effective_briefing(self) -> Path:
        """The briefing downstream stages read: `briefing_before()` every
        stage."""
        return self.briefing_before()

    def briefing_before(self, stage: StageKey | None = None) -> Path:
        """The newest briefing written before `stage` (before none: the
        newest of all).

        No stage touches an earlier one's briefing; a stage that corrects it
        writes its own `briefing.json`, which then wins over the earlier ones,
        so a correcting stage reads `briefing_before(itself)`, never a
        leftover copy of its own.
        """
        for key in _BRIEFING_CORRECTORS:
            path = self.work_dir(key) / _BRIEFING_FILE_NAME
            if (stage is None or key.number < stage.number) and path.exists():
                return path
        return self.prepass_briefing

    def effective_subtitles(self) -> Path:
        """The checked subtitles finalize reads: the proofread's copy once that
        optional stage has run, else the glossary check's."""
        if self.proofread_srt.exists():
            return self.proofread_srt
        return self.glossary_checked_srt
