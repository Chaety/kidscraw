"""사진 비율에 맞춘 쪽 짜기."""

from __future__ import annotations

import itertools
import random

import pytest

from kidscraw.layouts import (
    BOARD_ASPECT,
    MAX_PHOTOS,
    Box,
    layout_page,
    lines_needed,
    ratio_of,
    split_counts,
    text_capacity,
)

LANDSCAPE, PORTRAIT, SQUARE, WIDE = 4 / 3, 3 / 4, 1.0, 16 / 9

SHAPES = [LANDSCAPE, PORTRAIT, SQUARE, WIDE, 9 / 16]


def _mixes():
    rnd = random.Random(7)
    for count in range(1, MAX_PHOTOS + 1):
        yield [LANDSCAPE] * count
        yield [PORTRAIT] * count
        for _ in range(4):
            yield [rnd.choice(SHAPES) for _ in range(count)]


MIXES = list(_mixes())


def _overlaps(a: Box, b: Box, eps: float = 1e-6) -> bool:
    return (
        a.x + a.w > b.x + eps
        and b.x + b.w > a.x + eps
        and a.y + a.h > b.y + eps
        and b.y + b.h > a.y + eps
    )


@pytest.mark.parametrize("ratios", MIXES)
@pytest.mark.parametrize("want_text", [True, False])
def test_every_photo_gets_a_box_inside_the_board(ratios, want_text):
    page = layout_page(ratios, text="오늘은 즐거운 하루였어요. " * 5, want_text=want_text)
    assert len(page.photos) == len(ratios)
    for box in page.photos + ((page.text,) if page.text else ()):
        assert box.x >= -1e-6 and box.y >= -1e-6
        assert box.x + box.w <= 1 + 1e-6
        assert box.y + box.h <= 1 + 1e-6


@pytest.mark.parametrize("ratios", MIXES)
def test_photos_keep_their_shape(ratios):
    """칸을 사진 비율대로 만들기 때문에, 잘리지도 늘어나지도 않는다."""
    page = layout_page(ratios, text="글" * 80)
    for box, ratio in zip(page.photos, ratios):
        shape = box.w * BOARD_ASPECT / box.h
        assert shape == pytest.approx(ratio, rel=1e-3)


@pytest.mark.parametrize("ratios", MIXES)
def test_nothing_overlaps(ratios):
    page = layout_page(ratios, text="글" * 80)
    boxes = list(page.photos) + ([page.text] if page.text else [])
    for a, b in itertools.combinations(boxes, 2):
        assert not _overlaps(a, b), f"{a} 와 {b} 가 겹칩니다"


@pytest.mark.parametrize("ratios", MIXES)
def test_page_is_well_used(ratios):
    """사진이 우표처럼 작게 뜨거나 쪽이 텅 비지 않는다."""
    page = layout_page(ratios, text="글" * 120)
    photo_area = sum(b.area for b in page.photos)
    assert photo_area > 0.35
    assert photo_area + page.text.area > 0.7


def test_text_box_is_wide_enough_to_read():
    for ratios in MIXES:
        page = layout_page(ratios, text="글" * 300)
        chars, lines = text_capacity(page.text)
        assert chars >= 14 and lines >= 4


def test_long_text_gets_more_room_than_short_text():
    short = layout_page([LANDSCAPE, LANDSCAPE], text="짧은 글")
    long = layout_page([LANDSCAPE, LANDSCAPE], text="긴 글입니다. " * 120)
    assert long.text.area > short.text.area


def test_text_only_page_uses_the_whole_board():
    page = layout_page([], text="글만 있는 날")
    assert page.photos == ()
    assert page.text == Box(0, 0, 1, 1)


def test_flip_moves_the_text_column_to_the_other_side():
    left = layout_page([PORTRAIT], text="글" * 200, flip=True)
    right = layout_page([PORTRAIT], text="글" * 200, flip=False)
    assert left.text.x < left.photos[0].x
    assert right.text.x > right.photos[0].x


def test_unknown_sizes_fall_back_to_a_landscape_shape():
    assert ratio_of(None, None) == pytest.approx(1.4)
    assert ratio_of(0, 100) == pytest.approx(1.4)
    assert ratio_of(1600, 1200) == pytest.approx(4 / 3)
    # 파노라마처럼 극단적인 비율은 묶어 둔다
    assert ratio_of(10000, 100) <= 4.5


def test_lines_needed_counts_paragraphs():
    assert lines_needed("", 10) == 0
    assert lines_needed("가" * 10, 10) == 1
    assert lines_needed("가" * 11, 10) == 2
    assert lines_needed("가\n\n나", 10) == 3


# ----------------------------------------------------------------------
# 항목 하나를 몇 쪽으로 나눌 것인가
# ----------------------------------------------------------------------


@pytest.mark.parametrize("count", range(0, 61))
def test_every_photo_lands_on_a_page(count: int):
    counts = split_counts(count)
    assert sum(counts) == count
    assert all(c <= MAX_PHOTOS for c in counts)


@pytest.mark.parametrize("count", range(1, 61))
def test_no_page_is_left_without_photos(count: int):
    assert all(c > 0 for c in split_counts(count))


@pytest.mark.parametrize("count", range(1, 61))
def test_pages_are_balanced(count: int):
    """6장 + 1장처럼 끝 쪽만 허전해지지 않게 고르게 나눈다."""
    counts = split_counts(count)
    if len(counts) > 1:
        assert max(counts[1:]) - min(counts[1:]) <= 1
        assert min(counts) >= 2


def test_few_photos_stay_on_one_page():
    assert split_counts(1) == [1]
    assert split_counts(5) == [5]
    assert len(split_counts(12)) >= 2
