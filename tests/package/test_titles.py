from __future__ import annotations

from datetime import date

import pytest
from tests.fakes import EPISODE

from grillmaster.package.titles import (
    TITLE_MAX_LENGTH,
    deliverable_titles,
    fit_content,
)

AIRED = date(2026, 12, 1)


def test_titles_are_the_full_translation_then_the_project():
    titles = deliverable_titles(EPISODE, nickname=None, aired=AIRED)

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


def test_only_the_title_is_shortened_program_and_date_included():
    episode = EPISODE.model_copy(update={"title": "字" * 100})

    title = deliverable_titles(episode, nickname="暱稱", aired=AIRED)[0]

    assert len(title["title"]) == TITLE_MAX_LENGTH
    assert title["title"].startswith("暱稱:字")
    assert title["title"].endswith("字… 261201")
    assert title["content"] == "字" * 100


@pytest.mark.parametrize(
    ("content", "room", "expected"),
    [
        ("字" * 9, 9, "字" * 9),
        # Without a phrase boundary the cut falls at the limit.
        ("字" * 10, 9, "字" * 8 + "…"),
        # A program name can leave no room at all.
        ("字" * 10, 1, "…"),
        ("字" * 10, 0, "…"),
        # Hashtags go one by one from the end, before any of the title.
        ("神速搞笑GP！ #每日賞 #藝人 #搞笑", 18, "神速搞笑GP！ #每日賞 #藝人"),
        ("神速搞笑GP！ #每日賞 #藝人 #搞笑", 10, "神速搞笑GP！"),
        ("恩怨GP #每日賞＃藝人＃搞笑", 14, "恩怨GP #每日賞＃藝人"),  # noqa: RUF001
        # An episode number is not a hashtag.
        ("#380：棒球段子的甲子園！第二屆開幕", 16, "#380：棒球段子的甲子園！…"),
        ("深夜#349正篇的幕後秘辛！後半戰", 14, "深夜#349正篇的幕後秘辛…"),
        ("第三回戰段子集第三回戰 #12", 12, "第三回戰段子集第三回戰…"),
        # The cut falls between phrases, not in one, nor in a run of marks.
        ("加油大會！！主持人登場", 9, "加油大會！！…"),
        ("青木×上田航平×渡邊×沖繩", 9, "青木×上田航平…"),  # noqa: RUF001
        # A name keeps its space.
        ("決賽選手大集合＆Long Coat Daddy", 13, "決賽選手大集合…"),  # noqa: RUF001
        # An ellipsis already there is not doubled.
        ("迎戰的是前輩……支撐初期的男人們", 10, "迎戰的是前輩…"),
        ("兩人獨處的話【真空豪快】", 10, "兩人獨處的話…"),
        ("獨處【真空／豪快隊長／親身】", 13, "獨處【真空／豪快隊長…"),  # noqa: RUF001
    ],
)
def test_long_content_is_shortened_where_it_reads_whole(
    content: str, room: int, expected: str
):
    assert fit_content(content, room) == expected
