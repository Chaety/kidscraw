"""쪽 구성 템플릿."""

from __future__ import annotations

import pytest

from kidscraw.layouts import (
    COLUMNS,
    CONTINUATION,
    ROWS,
    TEMPLATES,
    distribute,
    plan_entry,
)

ALL = TEMPLATES + CONTINUATION


@pytest.mark.parametrize("template", ALL, ids=lambda t: t.name)
def test_grid_is_the_right_shape(template):
    assert len(template.areas) == ROWS
    for row in template.areas:
        assert len(row) == COLUMNS


@pytest.mark.parametrize("template", ALL, ids=lambda t: t.name)
def test_slot_count_matches_declared_photos(template):
    assert len(template.slots) == template.photos


@pytest.mark.parametrize("template", ALL, ids=lambda t: t.name)
def test_every_tile_is_a_solid_rectangle(template):
    """CSS grid-template-areas 는 직사각형이 아니면 통째로 무시된다."""
    for slot in template.slots + (("T",) if template.text else ()):
        left, top, width, height = template.rect(slot)
        cells = sum(row[left : left + width].count(slot) for row in template.areas[top : top + height])
        assert cells == width * height, f"{template.name} 의 {slot} 칸이 직사각형이 아닙니다"


@pytest.mark.parametrize("template", ALL, ids=lambda t: t.name)
def test_text_tile_exists_exactly_when_declared(template):
    has_text = any("T" in row for row in template.areas)
    assert has_text == template.text


@pytest.mark.parametrize("template", ALL, ids=lambda t: t.name)
def test_page_is_mostly_filled(template):
    """빈칸(.)이 너무 많으면 허전해 보인다."""
    empty = sum(row.count(".") for row in template.areas)
    assert empty / (ROWS * COLUMNS) < 0.12


def test_css_areas_string():
    template = TEMPLATES[0]
    css = template.css()
    assert css.startswith('"') and css.endswith('"')
    assert css.count('"') == ROWS * 2


# ----------------------------------------------------------------------
# 항목 하나를 몇 쪽으로 짤 것인가
# ----------------------------------------------------------------------


@pytest.mark.parametrize("count", range(0, 41))
def test_every_photo_lands_on_a_page(count: int):
    pages = plan_entry(count)
    placed = sum(take for _, _, take in distribute(count, pages))
    assert placed == count, f"사진 {count}장 중 {placed}장만 배치됐습니다"


@pytest.mark.parametrize("count", range(0, 41))
def test_first_page_always_carries_the_note(count: int):
    pages = plan_entry(count)
    assert pages[0].text is True
    for page in pages[1:]:
        assert page.text is False, "글 타일이 두 번 나오면 안 됩니다"


@pytest.mark.parametrize("count", range(1, 41))
def test_no_page_is_left_empty(count: int):
    for template, _, take in distribute(count, plan_entry(count)):
        assert take > 0, "사진이 하나도 안 들어간 쪽이 생겼습니다"


def test_no_photos_still_gives_a_readable_page():
    pages = plan_entry(0)
    assert len(pages) == 1
    assert pages[0].photos == 0
    assert pages[0].text is True


def test_few_photos_use_few_pages():
    assert len(plan_entry(1)) == 1
    assert len(plan_entry(4)) == 1
    assert len(plan_entry(6)) == 1


def test_many_photos_spill_onto_continuation_pages():
    pages = plan_entry(13)
    assert len(pages) > 1
    assert sum(p.photos for p in pages) >= 13


def test_seed_varies_the_composition():
    """같은 장수라도 쪽마다 구성이 달라야 책장 넘기는 맛이 산다."""
    names = {plan_entry(4, seed=s)[0].name for s in range(5)}
    assert len(names) > 1


@pytest.mark.parametrize("template", ALL, ids=lambda t: t.name)
def test_css_separates_cell_names_with_spaces(template):
    """CSS 는 칸 이름을 공백으로 나눈다. 붙여 쓰면 이름 하나로 읽혀 배치가 무너진다."""
    css = template.css()
    for row in css.split('" "'):
        cells = row.strip('"').split()
        assert len(cells) == COLUMNS, f"{template.name}: 한 줄이 {len(cells)}칸입니다"
        assert all(len(cell) == 1 for cell in cells)


def test_css_matches_the_declared_grid():
    template = TEMPLATES[0]
    rows = template.css().split('" "')
    assert len(rows) == ROWS
