from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from tests.fakes import EPISODE
from tests.package.conftest import PackageFfmpeg

from grillmaster.config import model as config_model
from grillmaster.config.model import RESERVED_INSERT_STEMS
from grillmaster.core.briefing import Briefing, TermMapping
from grillmaster.core.paths import measure
from grillmaster.core.srt import SrtBlock
from grillmaster.core.timecode import format_timecode_line
from grillmaster.live_chat.layout import ChatLayout
from grillmaster.live_chat.schema import TranslatedChatLog, TranslatedChatMessage
from grillmaster.package import assemble
from grillmaster.package.assemble import (
    FIXED_ENTRY_NAMES,
    PACKAGE_INNER_PATH_RESERVE,
    build_burn_plan,
    copy_reports,
    deliverable_dir,
    deliverable_titles,
    require_inputs,
    with_telops,
    write_info,
)
from grillmaster.package.errors import PackageError
from grillmaster.package.inserts import (
    INSERT_OUTPUT_MAX_LENGTH,
    INSERT_SUFFIX_ALLOWANCE,
)
from grillmaster.package.render import (
    PACKAGE_LOOK,
    BurnPlan,
    FrameCrop,
    package_video_chain,
)
from grillmaster.subtitles.ass import PictureBox
from grillmaster.telop.screen import Screen, TelopLayer
from grillmaster.telop.select import TelopSubtitle, TelopSubtitles

if TYPE_CHECKING:
    from collections.abc import Sequence

BRIEFING = Briefing(
    summary="demo",
    characters=[],
    proper_nouns=[TermMapping(source="松本", target="松本")],
    glossary=[],
    catchphrases=[],
    tone_notes="",
    segment_summaries=[],
    episode=EPISODE,
)


def test_info_puts_titles_then_the_episode_then_the_briefing_view(tmp_path: Path):
    target = write_info(tmp_path, BRIEFING, nickname=None, aired=None)

    info = json.loads(target.read_text(encoding="utf-8"))
    assert target == tmp_path / "info.json"
    assert list(info)[:3] == ["titles", "episode", "summary"]
    assert info == {
        "titles": deliverable_titles(EPISODE, nickname=None, aired=None),
        "episode": EPISODE.model_dump(),
        **BRIEFING.prompt_dict(),
    }


def test_titles_are_the_full_translation_then_the_project():
    titles = deliverable_titles(EPISODE, nickname=None, aired=date(2026, 12, 1))

    assert titles == [
        {
            "kind": "完整翻譯",
            "title": "節目全名:官方集名的完整翻譯 261201",
            "content": "官方集名的完整翻譯",
        },
        {"kind": "企劃", "title": "節目全名:企劃名 261201", "content": "企劃名"},
    ]


def test_titles_lead_with_the_nickname_and_skip_a_missing_project():
    episode = EPISODE.model_copy(update={"project": None})

    titles = deliverable_titles(episode, nickname="暱稱", aired=None)

    assert titles == [
        {
            "kind": "完整翻譯",
            "title": "暱稱:官方集名的完整翻譯",
            "content": "官方集名的完整翻譯",
        }
    ]


def test_reports_copy_only_what_exists(tmp_path: Path):
    source = tmp_path / "refine.md"
    source.write_text("refine report", encoding="utf-8")
    target = tmp_path / "target"
    target.mkdir()

    copies = copy_reports(
        target, {"refine.md": source, "glossary_check.md": tmp_path / "missing.md"}
    )

    assert copies == [target / "refine.md"]
    assert (target / "refine.md").read_text(encoding="utf-8") == "refine report"


def test_deliverable_dir_replaces_an_old_folder(tmp_path: Path):
    destination = tmp_path / "package" / "demo"
    destination.mkdir(parents=True)
    (destination / "stale.mp4").write_bytes(b"old")

    with deliverable_dir(destination) as target:
        (target / "video.mp4").write_bytes(b"new")

    assert sorted(path.name for path in destination.iterdir()) == ["video.mp4"]


def test_deliverable_dir_is_removed_when_the_body_fails(tmp_path: Path):
    destination = tmp_path / "package" / "demo"

    def fill_then_fail() -> None:
        with deliverable_dir(destination) as target:
            (target / "cover.png").write_bytes(b"cover")
            raise RuntimeError("render failed")

    with pytest.raises(RuntimeError):
        fill_then_fail()
    assert not destination.exists()
    assert list(destination.parent.iterdir()) == []


def test_deliverable_dir_builds_under_a_staging_name(tmp_path: Path):
    destination = tmp_path / "package" / "demo"

    with deliverable_dir(destination) as target:
        assert target == tmp_path / "package" / "demo.partial"
        assert not destination.exists()
        (target / "video.mp4").write_bytes(b"new")

    assert sorted(path.name for path in destination.parent.iterdir()) == ["demo"]


def test_a_failed_repackage_keeps_the_previous_deliverable(tmp_path: Path):
    destination = tmp_path / "package" / "demo"
    destination.mkdir(parents=True)
    (destination / "video.mp4").write_bytes(b"old")

    def interrupted() -> None:
        with deliverable_dir(destination) as target:
            (target / "video.mp4").write_bytes(b"half")
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        interrupted()

    assert (destination / "video.mp4").read_bytes() == b"old"
    assert sorted(path.name for path in destination.parent.iterdir()) == ["demo"]


def test_a_stale_staging_folder_is_cleared_first(tmp_path: Path):
    destination = tmp_path / "package" / "demo"
    stale = tmp_path / "package" / "demo.partial"
    stale.mkdir(parents=True)
    (stale / "leftover.mp4").write_bytes(b"crash")

    with deliverable_dir(destination) as target:
        assert list(target.iterdir()) == []


def test_require_inputs_names_the_missing_file(tmp_path: Path):
    present = tmp_path / "video.mp4"
    present.write_bytes(b"video")
    with pytest.raises(PackageError, match=r"cht\.ass"):
        require_inputs(present, tmp_path / "cht.ass")


# --- path reserve ----------------------------------------------------------------


def test_reserve_fits_every_fixed_entry_and_the_longest_insert():
    longest_insert = (
        "x" * INSERT_OUTPUT_MAX_LENGTH + "." + "x" * (INSERT_SUFFIX_ALLOWANCE - 1)
    )
    for name in (*FIXED_ENTRY_NAMES, "99.mp4", longest_insert):
        assert 1 + measure(name) <= PACKAGE_INNER_PATH_RESERVE


def test_config_keeps_inserts_off_the_fixed_entries():
    # `config` cannot import `package`, so the shared names are checked here.
    stems = {Path(name).stem for name in FIXED_ENTRY_NAMES}
    assert stems <= RESERVED_INSERT_STEMS
    assert config_model.INSERT_OUTPUT_MAX_LENGTH == INSERT_OUTPUT_MAX_LENGTH


# --- burn plan -----------------------------------------------------------------


def write_chat(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    log = TranslatedChatLog(
        messages=[
            TranslatedChatMessage(
                id=0, seconds=1.0, author="@a", text="池田", translation="池田"
            )
        ]
    )
    path.write_text(log.model_dump_json(), encoding="utf-8")


def plan_for(
    project: Path, layout: ChatLayout, crop: FrameCrop | None = None
) -> BurnPlan:
    return build_burn_plan(
        PackageFfmpeg({project / "video.mp4": 4.0}),
        video=project / "video.mp4",
        dialogue=project / "video.cht.ass",
        chat=project / "subs" / "chat.cht.json",
        chat_ass=project / "work" / "package" / "chat.ass",
        layout=layout,
        crop=crop,
    )


TELOPS = TelopSubtitles(
    items=[
        TelopSubtitle(
            id=3, start=2.0, end=3.5, ja="唐突チェーン", zh="突然的鏈條",
            boxes=[(0.0, 0.8, 0.5, 0.9)], beside=[],
        )
    ]
)  # fmt: skip


def telop_plan_for(
    project: Path, layout: ChatLayout, dialogue: Sequence[SrtBlock] = ()
) -> BurnPlan:
    video = project / "video.mp4"
    return with_telops(
        plan_for(project, layout),
        TelopLayer(TELOPS, Screen([], PackageFfmpeg({video: 4.0}), video)),
        project / "work" / "package" / "telop.ass",
        dialogue,
    )


def test_dialogue_alone_without_chat_or_with_layout_none(project: Path):
    dialogue_only = BurnPlan.dialogue(project / "video.cht.ass")
    assert plan_for(project, ChatLayout.SIDE) == dialogue_only
    write_chat(project / "subs" / "chat.cht.json")
    assert plan_for(project, ChatLayout.NONE) == dialogue_only
    assert not (project / "work" / "package" / "chat.ass").exists()


def test_side_layout_letterboxes_the_picture_beside_the_chat(project: Path):
    write_chat(project / "subs" / "chat.cht.json")

    plan = plan_for(project, ChatLayout.SIDE)

    assert plan.picture == PictureBox(x=0, y=108, width=1536, height=864)
    # Chat under the dialogue; the dialogue sits in the bottom bar, centred
    # over the picture.
    assert plan.filters(project) == [
        "subtitles=work/package/chat.ass",
        "subtitles=video.cht.ass:force_style='MarginL=10,MarginR=394,MarginV=24'",
    ]
    ass = (project / "work" / "package" / "chat.ass").read_text(encoding="utf-8-sig")
    # Messages sit straight on the black column: no panel background.
    assert "Dialogue: 0," not in ass
    assert r"\pos(1550," in ass


def test_overlay_layout_keeps_the_full_frame(project: Path):
    write_chat(project / "subs" / "chat.cht.json")

    plan = plan_for(project, ChatLayout.OVERLAY)

    assert plan.canvas_filter is None
    assert plan.filters(project) == [
        "subtitles=work/package/chat.ass",
        "subtitles=video.cht.ass",
    ]


def test_a_crop_goes_with_the_full_frame_layouts_only(project: Path):
    crop = FrameCrop(1600, 900)
    write_chat(project / "subs" / "chat.cht.json")

    with pytest.raises(PackageError, match="crop"):
        plan_for(project, ChatLayout.SIDE, crop)
    assert plan_for(project, ChatLayout.OVERLAY, crop).crop == crop
    assert plan_for(project, ChatLayout.NONE, crop) == BurnPlan.dialogue(
        project / "video.cht.ass", crop
    )


def test_a_crop_with_an_unreadable_chat_still_falls_back_to_dialogue_only(
    project: Path,
):
    (project / "subs" / "chat.cht.json").write_text("not json", encoding="utf-8")
    crop = FrameCrop(1600, 900)

    assert plan_for(project, ChatLayout.SIDE, crop) == BurnPlan.dialogue(
        project / "video.cht.ass", crop
    )


def test_unreadable_chat_falls_back_to_dialogue_only(project: Path):
    chat = project / "subs" / "chat.cht.json"
    chat.write_text("not json", encoding="utf-8")
    assert plan_for(project, ChatLayout.SIDE) == BurnPlan.dialogue(
        project / "video.cht.ass"
    )


def test_undecodable_chat_falls_back_to_dialogue_only(project: Path):
    chat = project / "subs" / "chat.cht.json"
    chat.write_bytes(b'{"messages": ["\xff\xfe"]}')
    assert plan_for(project, ChatLayout.SIDE) == BurnPlan.dialogue(
        project / "video.cht.ass"
    )


def test_telops_burn_under_the_dialogue_on_the_full_frame(project: Path):
    plan = telop_plan_for(project, ChatLayout.SIDE)

    # The dialogue stays the top layer.
    assert plan.filters(project) == [
        "subtitles=work/package/telop.ass",
        "subtitles=video.cht.ass",
    ]
    ass = (project / "work" / "package" / "telop.ass").read_text(encoding="utf-8")
    assert "Dialogue: 0,0:00:02.00,0:00:03.50,Telop,,60,60,28,," in ass
    assert ass.rstrip().endswith("突然的鏈條")


def test_plates_are_read_from_the_picture_as_the_look_leaves_it(
    project: Path, monkeypatch: pytest.MonkeyPatch
):
    looks: list[object] = []
    monkeypatch.setattr(
        assemble, "write_telop_ass", lambda *_, screen, **__: looks.append(screen.look)
    )

    telop_plan_for(project, ChatLayout.SIDE)

    assert looks == [PACKAGE_LOOK]
    # The whole look but the grain.
    assert package_video_chain(
        BurnPlan.dialogue(project / "video.cht.ass"), "trim=start=0", project
    ).startswith(PACKAGE_LOOK.filters + ",noise=")


def test_telops_stay_over_a_shrunk_picture_under_chat_and_dialogue(project: Path):
    write_chat(project / "subs" / "chat.cht.json")
    plan = telop_plan_for(project, ChatLayout.SIDE)

    assert plan.filters(project)[:2] == [
        "subtitles=work/package/chat.ass",
        "subtitles=work/package/telop.ass",
    ]
    assert plan.layers[-1].path == project / "video.cht.ass"
    ass = (project / "work" / "package" / "telop.ass").read_text(encoding="utf-8")
    # Inside the picture box (x 0..1536, y 108..972): under the card at
    # x 0.0-0.5, y 0.8-0.9 of it, less the OCR margin (`ocr.text_box`).
    assert ",Telop,,60,444,136,,{\\an8\\pos(382,891)}突然的鏈條" in ass


def test_telops_keep_off_the_dialogue_where_the_layout_sets_it(project: Path):
    write_chat(project / "subs" / "chat.cht.json")
    # Three rows in the bottom bar reach up into the picture; centred over
    # it (not the whole canvas), the long top one covers the spot under the
    # card (x 287-477, y 891-941).
    long = "一二三四五六七八九十一二三四五六七"
    dialogue = [SrtBlock(1, format_timecode_line(2.0, 3.5), f"{long}\n第二行\n第三行")]

    telop_plan_for(project, ChatLayout.SIDE, dialogue)

    ass = (project / "work" / "package" / "telop.ass").read_text(encoding="utf-8")
    assert "{\\an8\\pos(382,891)}" not in ass
    assert "突然的鏈條" in ass
