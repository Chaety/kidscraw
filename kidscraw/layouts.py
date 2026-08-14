"""포토북 쪽 짜기.

레퍼런스 포토북들이 쓰는 방식은 '사진 칸을 미리 정해 놓고 채우기'가 아니라
**쪽마다 구성을 바꾸는 것**이다. 어떤 쪽은 큰 사진 한 장이 전면을 덮고, 어떤
쪽은 작은 사진 여섯 장이 모자이크로 깔리고, 글은 사진과 나란히 한 칸을 차지한다.

여기서 중요한 결정 하나: **선생님 글도 하나의 타일이다.** 글을 별도의 쪽으로
빼면 항목마다 쪽수가 어긋나 빈 쪽이 생기고, 사진과 글이 서로 떨어져 읽기도
나빠진다. 글을 타일로 두면 빈 쪽이 아예 생기지 않고 레퍼런스의 짜임새도 살아난다.

각 템플릿은 CSS grid-template-areas 문자열이다. 12칸 × 8줄 위에
  T = 글 타일, A~F = 사진 타일
로 자리를 잡는다. PDF 조판기도 같은 정의를 읽어 같은 그림을 그린다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

COLUMNS = 12
ROWS = 8


@dataclass(frozen=True)
class Template:
    """쪽 하나의 구성."""

    name: str
    photos: int
    areas: tuple[str, ...]      # 줄마다 COLUMNS 글자
    text: bool = True           # 글 타일(T)이 있는지
    portrait_friendly: bool = True   # 세로 사진이 많아도 잘 맞는지

    @property
    def slots(self) -> tuple[str, ...]:
        """사진 타일 이름을 왼쪽 위부터 순서대로."""
        seen: list[str] = []
        for row in self.areas:
            for cell in row:
                if cell not in seen and cell not in (".", "T"):
                    seen.append(cell)
        return tuple(seen)

    def rect(self, slot: str) -> tuple[int, int, int, int]:
        """타일이 차지하는 (col, row, colspan, rowspan). 0부터 셈."""
        cols = [c for r in self.areas for c in r]
        positions = [
            (i % COLUMNS, i // COLUMNS) for i, cell in enumerate(cols) if cell == slot
        ]
        if not positions:
            raise KeyError(slot)
        left = min(x for x, _ in positions)
        top = min(y for _, y in positions)
        right = max(x for x, _ in positions)
        bottom = max(y for _, y in positions)
        return left, top, right - left + 1, bottom - top + 1

    def css(self) -> str:
        """CSS grid-template-areas 값.

        주의: CSS 는 칸 이름을 **공백으로** 나눈다. "AAAABBBB..." 처럼 붙여 쓰면
        12칸이 아니라 'AAAABBBB...' 라는 이름 하나로 읽혀 배치가 통째로 무너진다.
        그래서 한 글자씩 띄워 내보낸다.
        """
        return " ".join('"' + " ".join(row) + '"' for row in self.areas)


def _t(*rows: str) -> tuple[str, ...]:
    for row in rows:
        assert len(row) == COLUMNS, f"{row!r} 는 {COLUMNS}칸이 아닙니다"
    assert len(rows) == ROWS, f"{len(rows)}줄입니다. {ROWS}줄이어야 합니다"
    return rows


# ----------------------------------------------------------------------
# 템플릿들 — 사진 장수별로 여러 개를 두고 돌려 쓴다.
# 같은 장수라도 쪽마다 다른 구성을 써야 책장이 넘어가는 맛이 산다.
# ----------------------------------------------------------------------

TEMPLATES: tuple[Template, ...] = (
    # ---- 사진 1장 -----------------------------------------------------
    Template(
        "hero",
        1,
        _t(
            "AAAAAAAAAAAA",
            "AAAAAAAAAAAA",
            "AAAAAAAAAAAA",
            "AAAAAAAAAAAA",
            "AAAAAAAAAAAA",
            "TTTTTTTTTTTT",
            "TTTTTTTTTTTT",
            "TTTTTTTTTTTT",
        ),
    ),
    Template(
        "portrait-beside-text",
        1,
        _t(
            "AAAAAAA.TTTT",
            "AAAAAAA.TTTT",
            "AAAAAAA.TTTT",
            "AAAAAAA.TTTT",
            "AAAAAAA.TTTT",
            "AAAAAAA.TTTT",
            "AAAAAAA.TTTT",
            "AAAAAAA.TTTT",
        ),
    ),
    # ---- 사진 2장 -----------------------------------------------------
    Template(
        "pair-over-text",
        2,
        _t(
            "AAAAAABBBBBB",
            "AAAAAABBBBBB",
            "AAAAAABBBBBB",
            "AAAAAABBBBBB",
            "AAAAAABBBBBB",
            "TTTTTTTTTTTT",
            "TTTTTTTTTTTT",
            "TTTTTTTTTTTT",
        ),
    ),
    Template(
        "tall-pair-text-right",
        2,
        _t(
            "AAAAABBBBTTT",
            "AAAAABBBBTTT",
            "AAAAABBBBTTT",
            "AAAAABBBBTTT",
            "AAAAABBBBTTT",
            "AAAAABBBBTTT",
            "AAAAABBBBTTT",
            "AAAAABBBBTTT",
        ),
    ),
    # ---- 사진 3장 -----------------------------------------------------
    Template(
        "big-left-two-right",
        3,
        _t(
            "AAAAAAABBBBB",
            "AAAAAAABBBBB",
            "AAAAAAABBBBB",
            "AAAAAAACCCCC",
            "AAAAAAACCCCC",
            "AAAAAAACCCCC",
            "TTTTTTTTTTTT",
            "TTTTTTTTTTTT",
        ),
    ),
    Template(
        "three-across",
        3,
        _t(
            "AAAABBBBCCCC",
            "AAAABBBBCCCC",
            "AAAABBBBCCCC",
            "AAAABBBBCCCC",
            "AAAABBBBCCCC",
            "TTTTTTTTTTTT",
            "TTTTTTTTTTTT",
            "TTTTTTTTTTTT",
        ),
    ),
    # ---- 사진 4장 -----------------------------------------------------
    Template(
        "quad-text-corner",
        4,
        _t(
            "AAAAAABBBBBB",
            "AAAAAABBBBBB",
            "AAAAAABBBBBB",
            "AAAAAABBBBBB",
            "CCCCCCDDDDDD",
            "CCCCCCDDDDDD",
            "TTTTTTTTTTTT",
            "TTTTTTTTTTTT",
        ),
    ),
    Template(
        "text-tile-in-quad",
        4,
        _t(
            "AAAAAABBBBBB",
            "AAAAAABBBBBB",
            "AAAAAABBBBBB",
            "AAAAAABBBBBB",
            "TTTTTTCCCCCC",
            "TTTTTTCCCCCC",
            "TTTTTTDDDDDD",
            "TTTTTTDDDDDD",
        ),
    ),
    # ---- 사진 5장 -----------------------------------------------------
    Template(
        "hero-with-strip",
        5,
        _t(
            "AAAAAAAAATTT",
            "AAAAAAAAATTT",
            "AAAAAAAAATTT",
            "AAAAAAAAATTT",
            "AAAAAAAAATTT",
            "BBBCCCDDDEEE",
            "BBBCCCDDDEEE",
            "BBBCCCDDDEEE",
        ),
    ),
    Template(
        "mosaic-five",
        5,
        _t(
            "AAAAAABBBCCC",
            "AAAAAABBBCCC",
            "AAAAAABBBCCC",
            "AAAAAADDDEEE",
            "AAAAAADDDEEE",
            "AAAAAADDDEEE",
            "TTTTTTTTTTTT",
            "TTTTTTTTTTTT",
        ),
    ),
    # ---- 사진 6장 -----------------------------------------------------
    Template(
        "six-grid",
        6,
        _t(
            "AAAABBBBCCCC",
            "AAAABBBBCCCC",
            "AAAABBBBCCCC",
            "DDDDEEEEFFFF",
            "DDDDEEEEFFFF",
            "DDDDEEEEFFFF",
            "TTTTTTTTTTTT",
            "TTTTTTTTTTTT",
        ),
    ),
    Template(
        "six-with-text-cell",
        6,
        _t(
            "AAAABBBBCCCC",
            "AAAABBBBCCCC",
            "AAAABBBBCCCC",
            "AAAABBBBCCCC",
            "TTTTDDDDEEEE",
            "TTTTDDDDEEEE",
            "TTTTFFFFEEEE",
            "TTTTFFFFEEEE",
        ),
    ),
)

# 글 없이 사진만 있는 이어지는 쪽 (사진이 많은 날의 두 번째 쪽부터).
# 1~6장을 모두 받을 수 있어야 사진이 남아 버려지는 일이 없다.
CONTINUATION: tuple[Template, ...] = (
    Template(
        "cont-one",
        1,
        _t(
            "AAAAAAAAAAAA",
            "AAAAAAAAAAAA",
            "AAAAAAAAAAAA",
            "AAAAAAAAAAAA",
            "AAAAAAAAAAAA",
            "AAAAAAAAAAAA",
            "AAAAAAAAAAAA",
            "AAAAAAAAAAAA",
        ),
        text=False,
    ),
    Template(
        "cont-five",
        5,
        _t(
            "AAAAAAAABBBB",
            "AAAAAAAABBBB",
            "AAAAAAAABBBB",
            "AAAAAAAACCCC",
            "AAAAAAAACCCC",
            "DDDDDDEEEEEE",
            "DDDDDDEEEEEE",
            "DDDDDDEEEEEE",
        ),
        text=False,
    ),
    Template(
        "cont-two",
        2,
        _t(
            "AAAAAABBBBBB",
            "AAAAAABBBBBB",
            "AAAAAABBBBBB",
            "AAAAAABBBBBB",
            "AAAAAABBBBBB",
            "AAAAAABBBBBB",
            "AAAAAABBBBBB",
            "AAAAAABBBBBB",
        ),
        text=False,
    ),
    Template(
        "cont-three",
        3,
        _t(
            "AAAAAAAABBBB",
            "AAAAAAAABBBB",
            "AAAAAAAABBBB",
            "AAAAAAAABBBB",
            "AAAAAAAACCCC",
            "AAAAAAAACCCC",
            "AAAAAAAACCCC",
            "AAAAAAAACCCC",
        ),
        text=False,
    ),
    Template(
        "cont-four",
        4,
        _t(
            "AAAAAABBBBBB",
            "AAAAAABBBBBB",
            "AAAAAABBBBBB",
            "AAAAAABBBBBB",
            "CCCCCCDDDDDD",
            "CCCCCCDDDDDD",
            "CCCCCCDDDDDD",
            "CCCCCCDDDDDD",
        ),
        text=False,
    ),
    Template(
        "cont-six",
        6,
        _t(
            "AAAABBBBCCCC",
            "AAAABBBBCCCC",
            "AAAABBBBCCCC",
            "AAAABBBBCCCC",
            "DDDDEEEEFFFF",
            "DDDDEEEEFFFF",
            "DDDDEEEEFFFF",
            "DDDDEEEEFFFF",
        ),
        text=False,
    ),
)

MAX_PHOTOS = max(t.photos for t in TEMPLATES)
MAX_CONTINUATION = max(t.photos for t in CONTINUATION)


def _by_photos(pool: tuple[Template, ...], count: int) -> list[Template]:
    return [t for t in pool if t.photos == count]


def plan_entry(photo_count: int, *, seed: int = 0) -> list[Template]:
    """한 항목을 어떤 템플릿들로 짤지 정한다.

    첫 쪽에는 반드시 글 타일이 들어간다. 사진이 첫 쪽에 다 안 들어가면
    글 없는 '이어지는 쪽'을 붙인다.

    seed 는 같은 장수라도 쪽마다 다른 구성이 나오도록 돌려 쓰기 위한 것.
    """
    if photo_count <= 0:
        return [_text_only()]

    first_count = min(photo_count, MAX_PHOTOS)
    candidates = _by_photos(TEMPLATES, first_count)
    while not candidates and first_count > 1:
        first_count -= 1
        candidates = _by_photos(TEMPLATES, first_count)
    if not candidates:
        return [_text_only()]

    pages = [candidates[seed % len(candidates)]]
    remaining = photo_count - first_count

    step = 1
    while remaining > 0:
        take = min(remaining, MAX_CONTINUATION)
        options = _by_photos(CONTINUATION, take)
        while not options and take > 1:
            take -= 1
            options = _by_photos(CONTINUATION, take)
        if not options:
            break
        pages.append(options[(seed + step) % len(options)])
        remaining -= take
        step += 1

    return pages


def _text_only() -> Template:
    return Template(
        "text-only",
        0,
        _t(
            "TTTTTTTTTTTT",
            "TTTTTTTTTTTT",
            "TTTTTTTTTTTT",
            "TTTTTTTTTTTT",
            "TTTTTTTTTTTT",
            "TTTTTTTTTTTT",
            "TTTTTTTTTTTT",
            "TTTTTTTTTTTT",
        ),
    )


TEXT_ONLY = _text_only()


# ----------------------------------------------------------------------
# 글이 몇 자나 들어가는가
# ----------------------------------------------------------------------
#
# 글 타일에 안 들어가는 글은 **잘라내지 않고 다음 쪽으로 넘긴다.** 그러려면
# 조판 전에 '이 칸에 몇 줄이 들어가는지'를 알아야 한다. 웹 뷰어(12.5px/1.75)와
# PDF(9pt/15pt)가 거의 같은 밀도라서 아래 한 쌍의 숫자로 둘 다 맞는다.
# 넉넉하게 잡아 두면 잘리는 대신 여백이 조금 남을 뿐이라, 일부러 보수적으로 센다.

FULL_PAGE_CHARS_PER_LINE = 74   # 전면 폭에 들어가는 한글 글자 수
FULL_PAGE_LINES = 28            # 전면 높이에 들어가는 줄 수


def text_box(template: Template) -> tuple[int, int]:
    """글 타일에 들어가는 (한 줄 글자 수, 줄 수)."""
    try:
        _, _, colspan, rowspan = template.rect("T")
    except KeyError:
        return 0, 0
    chars = max(8, int(FULL_PAGE_CHARS_PER_LINE * colspan / COLUMNS))
    lines = max(1, int(FULL_PAGE_LINES * rowspan / ROWS))
    return chars, lines


def distribute(photo_count: int, pages: list[Template]) -> Iterator[tuple[Template, int, int]]:
    """각 쪽에 사진을 몇 장씩 나눠 담을지. (템플릿, 시작index, 장수)"""
    start = 0
    for template in pages:
        take = min(template.photos, photo_count - start)
        yield template, start, max(0, take)
        start += take
