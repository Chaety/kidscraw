"""포토북 쪽 짜기 — 사진 비율에 맞춘 조판.

예전에는 12칸 × 8줄 템플릿에 칸을 미리 정해 두고 사진을 끼워 넣었다. 그런데
사진은 자르지 않기 때문에(얼굴이 날아가므로), 칸 비율과 사진 비율이 다르면
사진이 칸 안에서 작게 떠 버리고 쪽마다 들쭉날쭉한 빈틈이 생겼다. 시중 포토북이
'잘 짜여 보이는' 이유는 칸을 사진에 맞추기 때문이다.

그래서 이제는 **사진의 실제 비율로 칸을 계산한다.**

  * 사진들을 순서대로 몇 줄(또는 몇 단)로 나누는 모든 경우를 따져 보고,
  * 줄마다 높이를 맞추면 사진이 잘리지 않고 빈틈 없이 한 줄을 채운다
    (구글 포토·플리커가 쓰는 'justified' 배치와 같은 원리).
  * 선생님 글은 사진 옆 단이나 아래 띠로 들어가며, 사진이 차지하고 남은
    자리를 모두 글 칸으로 쓴다.
  * 그중 사진이 가장 크게 앉고, 글이 들어갈 자리가 넉넉한 구성을 고른다.

결과는 '판(board)' 위의 비율 좌표(0~1)로 내보낸다. 웹 뷰어와 PDF 가 같은 판
비율(BOARD_ASPECT)을 쓰므로 둘 다 같은 그림이 된다.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from typing import Iterable, Sequence

# 사진·글이 앉는 판의 가로/세로 비율. 웹과 PDF 가 이 비율로 판을 잡는다.
BOARD_ASPECT = 1.62
# 칸 사이 간격 (판 높이를 1로 볼 때)
GAP = 0.022

MAX_PHOTOS = 6               # 한 쪽에 싣는 사진 최대 장수
MIN_PHOTO_AREA = 0.045       # 이보다 작은 사진은 우표 같아서 감점 (판 넓이 대비)
UNKNOWN_RATIO = 1.4          # 크기를 모르는 사진은 흔한 가로 사진으로 본다


@dataclass(frozen=True)
class Box:
    """판 위의 사각형. 모두 0~1 비율 (x·w 는 판 너비, y·h 는 판 높이 기준)."""

    x: float
    y: float
    w: float
    h: float

    def as_dict(self) -> dict[str, float]:
        return {k: round(v, 5) for k, v in (("x", self.x), ("y", self.y), ("w", self.w), ("h", self.h))}

    @property
    def area(self) -> float:
        return self.w * self.h


@dataclass(frozen=True)
class PageLayout:
    photos: tuple[Box, ...]        # 입력 순서 그대로
    text: Box | None               # 글 칸 (없으면 None)
    score: float = 0.0


# ----------------------------------------------------------------------
# 글이 몇 자나 들어가는가
# ----------------------------------------------------------------------
#
# 글 칸에 안 들어가는 글은 **잘라내지 않고 다음 쪽으로 넘긴다.** 그러려면
# 조판 전에 '이 칸에 몇 줄이 들어가는지'를 알아야 한다. 웹 뷰어와 PDF 가
# 판 크기 대비 같은 글자 밀도를 쓰도록 맞춰 두었다. 넉넉하게 잡으면 잘리는
# 대신 여백이 조금 남을 뿐이라, 일부러 보수적으로 센다.

FULL_PAGE_CHARS_PER_LINE = 66   # 판 전체 폭에 들어가는 글자 수 (띄어쓰기 섞인 한글 기준)
FULL_PAGE_LINES = 21            # 판 전체 높이에 들어가는 줄 수
TITLE_LINES = 2                 # 제목이 차지하는 줄 수(대략)
DETAIL_LINES = 2                # 아래 정보 줄(식사·낮잠 등)


def text_capacity(box: Box | None) -> tuple[int, int]:
    """글 칸에 들어가는 (한 줄 글자 수, 줄 수)."""
    if box is None or box.w <= 0 or box.h <= 0:
        return 0, 0
    chars = max(8, int(FULL_PAGE_CHARS_PER_LINE * box.w))
    lines = max(1, int(FULL_PAGE_LINES * box.h))
    return chars, lines


FULL_BOX = Box(0.0, 0.0, 1.0, 1.0)


def lines_needed(text: str, chars_per_line: int) -> int:
    """이 폭으로 쓰면 몇 줄이 되는지. 문단(줄바꿈)마다 새 줄."""
    if not text or chars_per_line <= 0:
        return 0
    return sum(max(1, -(-len(p) // chars_per_line)) for p in text.split("\n"))


# ----------------------------------------------------------------------
# 사진 배치
# ----------------------------------------------------------------------


def ratio_of(width: object, height: object) -> float:
    if isinstance(width, (int, float)) and isinstance(height, (int, float)) and width > 0 and height > 0:
        # 너무 극단적인 비율(파노라마 등)은 배치를 망치므로 범위를 묶는다
        return min(4.5, max(0.25, width / height))
    return UNKNOWN_RATIO


def _compositions(n: int) -> Iterable[tuple[int, ...]]:
    """n 장을 순서대로 여러 묶음으로 나누는 모든 방법. (2, 1) = 앞 2장, 뒤 1장."""
    for k in range(1, n + 1):
        for cuts in combinations(range(1, n), k - 1):
            bounds = (0, *cuts, n)
            yield tuple(bounds[i + 1] - bounds[i] for i in range(k))


def _rows(ratios: Sequence[float], groups: tuple[int, ...], width: float, height: float, gap: float):
    """사진을 groups 대로 줄지어 놓을 때 각 사진의 (x, y, w, h). 판 단위(가로=비율)."""
    sums, counts, start = [], [], 0
    for size in groups:
        sums.append(sum(ratios[start : start + size]))
        counts.append(size)
        start += size
    k = len(groups)
    inv = sum(1 / s for s in sums)
    # 쓰는 폭 w 에 대해 전체 높이 = w*Σ(1/A) - gap*Σ((m-1)/A) + gap*(k-1)
    fixed = -gap * sum((m - 1) / s for m, s in zip(counts, sums)) + gap * (k - 1)
    used_w = min(width, (height - fixed) / inv)
    row_heights = [(used_w - gap * (m - 1)) / s for m, s in zip(counts, sums)]
    if min(row_heights) <= 0:
        return None
    total_h = sum(row_heights) + gap * (k - 1)

    boxes = []
    top = (height - total_h) / 2
    start = 0
    for size, row_h in zip(groups, row_heights):
        left = (width - used_w) / 2
        for ratio in ratios[start : start + size]:
            w = row_h * ratio
            boxes.append((left, top, w, row_h))
            left += w + gap
        top += row_h + gap
        start += size
    return boxes


def _columns(ratios: Sequence[float], groups: tuple[int, ...], width: float, height: float, gap: float):
    """줄 대신 세로 단으로 쌓는 배치. 가로·세로를 바꿔 _rows 를 쓴다."""
    flipped = _rows([1 / r for r in ratios], groups, height, width, gap)
    if flipped is None:
        return None
    return [(y, x, h, w) for x, y, w, h in flipped]


def arrange(
    ratios: Sequence[float], width: float, height: float, gap: float = GAP
) -> tuple[list[tuple[float, float, float, float]], float]:
    """사진들을 width × height 영역에 잘리지 않게 가장 크게 앉힌다.

    돌려주는 값: (사진마다 (x, y, w, h), 점수). 영역이 없으면 ([], -1).
    """
    n = len(ratios)
    if n == 0 or width <= 0 or height <= 0:
        return [], -1.0

    best: list[tuple[float, float, float, float]] = []
    best_score = -1e9
    for groups in _compositions(n):
        for layout in (_rows, _columns):
            if layout is _columns and len(groups) == 1 and n == 1:
                continue        # 한 장은 줄이나 단이나 같다
            boxes = layout(ratios, groups, width, height, gap)
            if not boxes:
                continue
            score = _photo_score(boxes)
            if score > best_score:
                best, best_score = boxes, score
    return best, best_score


def _photo_score(boxes: list[tuple[float, float, float, float]]) -> float:
    board = BOARD_ASPECT
    areas = [w * h / board for _, _, w, h in boxes]
    score = sum(areas)
    for area in areas:
        if area < MIN_PHOTO_AREA:
            score -= (MIN_PHOTO_AREA - area) * 3
    # 한 쪽 안에서 사진 크기가 너무 차이 나면 어수선하다 (큰 한 장 + 작은 여럿은 괜찮게 느슨히)
    if len(areas) > 1 and max(areas) > min(areas) * 9:
        score -= 0.05
    return score


# ----------------------------------------------------------------------
# 쪽 하나 짜기
# ----------------------------------------------------------------------

# 글 칸 후보: 옆 단(너비 비율) / 아래 띠(높이 비율)
SIDE_WIDTHS = (0.30, 0.36, 0.42, 0.5)
BAND_HEIGHTS = (0.24, 0.32, 0.42)


def layout_page(
    ratios: Sequence[float],
    *,
    text: str = "",
    reserve_lines: int = 0,
    want_text: bool = True,
    flip: bool = False,
) -> PageLayout:
    """사진(비율 목록)과 글로 쪽 하나를 짠다.

    want_text 가 False 면 사진만 있는 쪽이다. flip 은 글 단을 왼쪽에 두는지
    (쪽마다 바꿔 주면 책장 넘기는 맛이 산다).
    """
    W, H, g = BOARD_ASPECT, 1.0, GAP
    n = len(ratios)

    if not want_text:
        if n == 0:
            return PageLayout((), None, 0.0)
        boxes, score = arrange(ratios, W, H, g)
        return PageLayout(tuple(_norm(b) for b in boxes), None, score)

    if n == 0:
        return PageLayout((), FULL_BOX, 0.0)

    candidates: list[PageLayout] = []

    # 옆 단에 글
    for frac in SIDE_WIDTHS:
        text_w = W * frac
        area_w = W - text_w - g
        boxes, _ = arrange(ratios, area_w, H, g)
        if not boxes:
            continue
        # 사진을 글 반대쪽으로 붙이고, 남는 폭은 모두 글 칸으로 준다
        right = max(x + w for x, _, w, _ in boxes)
        left = min(x for x, _, _, _ in boxes)
        shift = -left
        boxes = [(x + shift, y, w, h) for x, y, w, h in boxes]
        used = right - left
        text_box = (used + g, 0.0, W - used - g, H)
        if flip:
            boxes = [(W - x - w, y, w, h) for x, y, w, h in boxes]
            text_box = (0.0, 0.0, W - used - g, H)
        candidates.append(_finish(boxes, text_box, text, reserve_lines))

    # 아래 띠에 글
    for frac in BAND_HEIGHTS:
        text_h = H * frac
        area_h = H - text_h - g
        boxes, _ = arrange(ratios, W, area_h, g)
        if not boxes:
            continue
        top = min(y for _, y, _, _ in boxes)
        bottom = max(y + h for _, y, _, h in boxes)
        boxes = [(x, y - top, w, h) for x, y, w, h in boxes]
        used = bottom - top
        text_box = (0.0, used + g, W, H - used - g)
        candidates.append(_finish(boxes, text_box, text, reserve_lines))

    return max(candidates, key=lambda c: c.score)


def _finish(boxes, text_box, text: str, reserve_lines: int) -> PageLayout:
    photos = tuple(_norm(b) for b in boxes)
    note = _norm(text_box)
    chars, lines = text_capacity(note)
    if chars < 14 or lines < 4:
        return PageLayout(photos, note, -1e6)        # 글 칸이 너무 좁다

    score = _photo_score(boxes)
    # 글이 들어갈 자리: 필요한 만큼만 점수로 친다 (빈 글 칸은 점수가 안 된다)
    needed = lines_needed(text, chars) + reserve_lines
    used_frac = min(1.0, needed / lines) if lines else 0.0
    score += note.area * used_frac * 0.85
    # 글이 넘쳐서 다음 쪽으로 가면 아쉽다 — 그만큼 감점
    if needed > lines:
        score -= 0.12 + min(0.3, (needed - lines) / max(lines, 1) * 0.1)
    # 한 줄이 너무 길면 읽기 힘들다
    if chars > 54:
        score -= (chars - 54) * 0.004
    return PageLayout(photos, note, score)


def _norm(box: tuple[float, float, float, float]) -> Box:
    x, y, w, h = box
    return Box(x / BOARD_ASPECT, y, w / BOARD_ASPECT, h)


# ----------------------------------------------------------------------
# 항목 하나를 몇 쪽으로 나눌 것인가
# ----------------------------------------------------------------------


def split_counts(photo_count: int, *, with_text: bool = True) -> list[int]:
    """사진을 쪽마다 몇 장씩 실을지. 첫 쪽은 글과 함께 앉는다.

    6장 + 2장처럼 끝 쪽이 허전해지지 않도록 고르게 나눈다.
    """
    if photo_count <= 0:
        return [0]
    weight = 1 if with_text else 0             # 글 칸은 사진 한 장쯤 자리를 차지한다
    pages = -(-(photo_count + weight) // MAX_PHOTOS)
    if pages == 1:
        return [photo_count]
    per = (photo_count + weight) / pages
    first = max(1, min(MAX_PHOTOS - weight, int(per - weight + 0.5)))
    rest = photo_count - first
    others = pages - 1
    base, extra = divmod(rest, others)
    counts = [first] + [base + (1 if i < extra else 0) for i in range(others)]
    # 혹시 한 쪽이 최대를 넘으면 쪽을 하나 더 쓴다
    while max(counts[1:]) > MAX_PHOTOS:
        others += 1
        base, extra = divmod(rest, others)
        counts = [first] + [base + (1 if i < extra else 0) for i in range(others)]
    return counts
