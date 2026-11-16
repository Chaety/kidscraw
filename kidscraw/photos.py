"""사진 고르기 — 비슷한 사진을 묶고, 잘 나온 것에 높은 등급을 준다.

어린이집 알림장에는 같은 장면을 연달아 찍은 사진이 많다. 그중 한 장은 잘
나왔고 나머지는 흔들렸거나 눈을 감았거나 하는 식이다. 사람이 수백 장을
넘겨 보며 고르는 대신, 여기서 두 가지를 한다.

  1. **묶기** — 사진의 생김새를 64비트로 요약(dHash)해서, 비슷한 것끼리 묶는다.
  2. **점수** — 선명도·밝기·대비·해상도를 재서 0~100점을 준다.
     묶음마다 가장 높은 점수를 '대표'로 삼는다.

등급은 이렇게 준다.
  A급  묶음의 대표이면서 점수도 충분히 높은 사진 (책에 싣기 좋은 것)
  B급  쓸 만하지만 대표는 아닌 사진
  C급  흔들렸거나 너무 어둡거나 밝아서 빼도 되는 사진

**원본은 절대 건드리지 않는다.** 등급은 DB에만 적히고, 책을 만들 때
`--grade a` 처럼 골라 싣는 데 쓰인다. 언제든 다시 매길 수 있다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

from kidscraw.storage import exif_rotates_quarter_turn

# 얼마나 닮아야 '같은 장면'으로 볼지. 64비트 중 다른 비트 수.
SIMILAR_DISTANCE = 12

# 등급 경계 (100점 만점). 또렷하게 잘 나온 사진은 80점대가 나온다.
A_SCORE = 60.0
B_SCORE = 40.0

GRADES = ("A", "B", "C")


@dataclass
class Measure:
    """사진 한 장을 재어 본 결과."""

    phash: int = 0
    sharpness: float = 0.0     # 선명도(라플라시안 분산)
    brightness: float = 0.0    # 평균 밝기 0~255
    contrast: float = 0.0      # 밝기 표준편차
    width: int = 0
    height: int = 0
    ok: bool = False           # 사진을 열어 잴 수 있었는지

    # 얼굴 (얼굴 찾기를 쓸 수 있을 때만)
    looked_for_faces: bool = False
    faces: int = 0
    face_area: float = 0.0        # 사진 넓이 대비 기준이 되는 얼굴 (0~1)
    face_sharpness: float = 0.0   # 그 얼굴 부분의 선명도

    # 우리 아이 (얼굴 알아보기를 돌렸을 때만)
    subject_known: bool = False   # 누가 우리 아이인지 알고 보는 중인지
    has_subject: bool = False     # 이 사진에 우리 아이가 있는지

    @property
    def score(self) -> float:
        return score_of(self)


# ----------------------------------------------------------------------
# 재기
# ----------------------------------------------------------------------


def measure(
    path: Path,
    *,
    faces: bool = True,
    boxes: Sequence[tuple[int, int, int, int]] | None = None,
    subject_box: tuple[int, int, int, int] | None = None,
) -> Measure:
    """사진 한 장을 연다. 열지 못하면 ok=False 인 빈 결과.

    boxes 를 주면(이미 찾아 둔 얼굴 자리) 다시 찾지 않고 그대로 쓴다.
    subject_box 는 그중 '우리 아이' 얼굴이다. 있으면 그 얼굴을 기준으로 잰다.
    """
    try:
        from PIL import Image, ImageFilter, ImageOps, ImageStat
    except ImportError:      # pragma: no cover - PIL 없이 쓰는 경우
        return Measure()

    try:
        with Image.open(path) as img:
            width, height = img.size
            if exif_rotates_quarter_turn(img):
                width, height = height, width
            # JPEG 은 디코딩 단계에서 줄여 읽을 수 있다. 수천 장을 재야 하므로
            # 이 한 줄이 속도를 크게 좌우한다.
            img.draft("L", (512, 512))
            # 사진을 **바로 세워서** 잰다. 얼굴 자리(faces.py, opencv)는 바로 세운
            # 사진 기준이라, 눕힌 채로 재면 얼굴이 아닌 엉뚱한 곳의 선명도를 잰다.
            gray = ImageOps.exif_transpose(img).convert("L")

        result = Measure(width=width, height=height, ok=True)
        result.phash = dhash(gray)

        small = gray.copy()
        small.thumbnail((480, 480))
        stat = ImageStat.Stat(small)
        result.brightness = stat.mean[0]
        result.contrast = stat.stddev[0]

        # 라플라시안 분산 — 초점이 나가거나 흔들린 사진일수록 낮다.
        laplacian = small.filter(
            ImageFilter.Kernel((3, 3), (0, 1, 0, 1, -4, 1, 0, 1, 0), scale=1, offset=128)
        )
        # 가장자리 몇 픽셀은 필터 자국이라 뺀다
        if laplacian.width > 8 and laplacian.height > 8:
            trimmed = laplacian.crop((2, 2, laplacian.width - 2, laplacian.height - 2))
        else:
            trimmed = laplacian
        result.sharpness = ImageStat.Stat(trimmed).var[0]

        if boxes is not None:
            # 이미 찾아 둔 얼굴 자리는 **원본 크기 기준**이라 줄인 만큼 맞춰 준다
            ratio = small.width / width if width else 1.0
            _use_faces(
                result,
                small,
                laplacian,
                ImageStat,
                [_scale_box(box, ratio) for box in boxes],
                _scale_box(subject_box, ratio) if subject_box else None,
            )
        elif faces and face_finder_available():
            _use_faces(result, small, laplacian, ImageStat, find_faces(small), None)
        return result
    except Exception:
        return Measure()


def _scale_box(box: Sequence[int], ratio: float) -> tuple[int, int, int, int]:
    return tuple(int(round(value * ratio)) for value in box[:4])  # type: ignore[return-value]


def _use_faces(
    result: Measure,
    small: Any,
    laplacian: Any,
    ImageStat: Any,
    boxes: Sequence[tuple[int, int, int, int]],
    subject_box: tuple[int, int, int, int] | None,
) -> None:
    """**얼굴 자리가** 얼마나 또렷한지 잰다.

    책에 싣고 싶은 건 배경이 또렷한 사진이 아니라 아이 얼굴이 또렷한 사진이다.
    사진 전체의 선명도만 보면, 뒤쪽 교구는 선명하고 아이는 흐린 사진이 높은
    점수를 받는다. 누가 우리 아이인지 아는 경우에는 **그 아이 얼굴**을 잰다.
    """
    result.looked_for_faces = True
    result.faces = len(boxes)
    if not boxes and subject_box is None:
        return

    target = subject_box or max(boxes, key=lambda box: box[2] * box[3])
    result.has_subject = subject_box is not None

    area = small.width * small.height
    left, top, width, height = target
    result.face_area = (width * height) / area if area else 0.0

    patch = laplacian.crop((left, top, left + width, top + height))
    if patch.width > 4 and patch.height > 4:
        result.face_sharpness = ImageStat.Stat(patch).var[0]


# ----------------------------------------------------------------------
# 얼굴 찾기 (opencv 가 있을 때만)
# ----------------------------------------------------------------------

_CASCADES: list[Any] | None = None


def face_finder_available() -> bool:
    return _cascades() is not None


def _cascades() -> list[Any] | None:
    """정면·측면 얼굴 검출기.

    opencv 4.x 에 딸려 오던 것으로, 5.0 부터는 빠졌다. 없으면 None 이고,
    그때는 `kidscraw grade --people` (모델 내려받기) 쪽을 쓰면 된다.
    """
    global _CASCADES
    if _CASCADES is not None:
        return _CASCADES or None
    try:
        import cv2
    except ImportError:
        _CASCADES = []
        return None

    loaded = []
    for name in ("haarcascade_frontalface_default.xml", "haarcascade_profileface.xml"):
        try:
            found = cv2.CascadeClassifier(cv2.data.haarcascades + name)
            if not found.empty():
                loaded.append(found)
        except Exception:
            continue
    _CASCADES = loaded
    return loaded or None


def find_faces(gray: Any) -> list[tuple[int, int, int, int]]:
    """회색 사진에서 얼굴 자리를 찾는다. (x, y, 너비, 높이) 목록."""
    cascades = _cascades()
    if not cascades:
        return []
    try:
        import numpy
    except ImportError:      # pragma: no cover - opencv 가 있으면 numpy 도 있다
        return []

    array = numpy.array(gray)
    smallest = max(24, int(min(gray.width, gray.height) * 0.08))
    for cascade in cascades:
        try:
            found = cascade.detectMultiScale(
                array, scaleFactor=1.15, minNeighbors=5, minSize=(smallest, smallest)
            )
        except Exception:
            continue
        if len(found):
            return [tuple(int(v) for v in box) for box in found]
    return []


def dhash(gray: Any) -> int:
    """사진의 생김새를 64비트로 요약한다.

    가로로 이웃한 밝기를 비교한 결과만 남기므로, 밝기나 크기가 조금 달라도
    같은 장면이면 비슷한 값이 나온다.
    """
    small = gray.convert("L").resize((9, 8))
    pixels = list(small.tobytes())
    bits = 0
    for row in range(8):
        base = row * 9
        for col in range(8):
            bits = (bits << 1) | int(pixels[base + col] > pixels[base + col + 1])
    return bits


def distance(left: int, right: int) -> int:
    """두 요약값이 얼마나 다른지 (0 이면 사실상 같은 사진)."""
    return bin(left ^ right).count("1")


# 선명도가 이 정도면 만점 (라플라시안 분산). 실제 사진은 100 언저리가 또렷한 편.
SHARP_FULL_MARKS = 200.0


# 얼굴이 사진의 이 정도를 차지하면 '얼굴 사진'으로 친다 (넓이 비율).
FACE_FULL_MARKS = 0.06
# 얼굴을 찾았는데 한 명도 없는 사진에 곱하는 값 (배경·교구 사진은 뒤로)
NO_FACE_PENALTY = 0.72
# 우리 아이가 안 나온 사진에 곱하는 값 (친구들만 나온 사진은 더 뒤로)
NO_SUBJECT_PENALTY = 0.5


def score_of(m: Measure) -> float:
    """0~100점.

    선명도는 **더하는 점수가 아니라 곱하는 값**이다. 초점이 나갔거나 흔들린
    사진은 아무리 밝고 색이 고와도 쓸 수 없기 때문이다. 나머지(밝기·대비·
    해상도)는 그 위에서 조금씩 깎거나 더한다.

    얼굴을 찾을 수 있으면 **얼굴 자리의 선명도**를 본다. 배경만 또렷하고
    아이는 흐린 사진이 위로 올라오면 안 되기 때문이다. 얼굴이 크게 나온
    사진에는 가산점을 준다.
    """
    if not m.ok:
        return 0.0

    # 얼굴을 찾았으면 얼굴 자리의 선명도로 판단한다
    measured_sharpness = m.face_sharpness if m.faces else m.sharpness

    # 선명도는 값의 폭이 커서 로그로 눌러 준다.
    sharp = min(
        1.0,
        math.log10(1 + max(0.0, measured_sharpness)) / math.log10(1 + SHARP_FULL_MARKS),
    )

    # 밝기는 90~175 사이면 만점, 벗어날수록 깎는다.
    if 90 <= m.brightness <= 175:
        exposure = 1.0
    else:
        off = 90 - m.brightness if m.brightness < 90 else m.brightness - 175
        exposure = max(0.0, 1.0 - off / 80)

    contrast = min(1.0, m.contrast / 55)
    shorter = min(m.width, m.height)
    resolution = min(1.0, shorter / 900) if shorter else 0.0

    quality = 0.5 * exposure + 0.3 * contrast + 0.2 * resolution
    value = 100 * sharp * (0.6 + 0.4 * quality)

    if m.looked_for_faces:
        if not m.faces:
            value *= NO_FACE_PENALTY
        else:
            # 얼굴이 클수록(가까이 찍혔을수록) 최대 15% 가산
            closeness = min(1.0, m.face_area / FACE_FULL_MARKS)
            value *= 1 + 0.15 * closeness

    # 누가 우리 아이인지 아는 경우, 아이가 없는 사진은 크게 내린다.
    # 친구들만 나온 사진이 A급이 되면 안 된다.
    if m.subject_known and not m.has_subject:
        value *= NO_SUBJECT_PENALTY

    return round(min(100.0, value), 1)


# ----------------------------------------------------------------------
# 묶기
# ----------------------------------------------------------------------


def group_similar(
    hashes: Sequence[int], *, threshold: int = SIMILAR_DISTANCE
) -> list[int]:
    """비슷한 사진끼리 같은 묶음 번호를 준다. 결과는 입력과 같은 길이."""
    count = len(hashes)
    parent = list(range(count))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for i in range(count):
        for j in range(i + 1, count):
            if distance(hashes[i], hashes[j]) <= threshold:
                a, b = find(i), find(j)
                if a != b:
                    parent[max(a, b)] = min(a, b)

    # 묶음 번호를 0부터 차례로 다시 매긴다
    renumber: dict[int, int] = {}
    groups = []
    for index in range(count):
        root = find(index)
        if root not in renumber:
            renumber[root] = len(renumber)
        groups.append(renumber[root])
    return groups


# ----------------------------------------------------------------------
# 등급
# ----------------------------------------------------------------------


@dataclass
class Graded:
    idx: int
    group: int
    score: float
    grade: str
    pick: bool
    measure: Measure


def grade_group(items: Iterable[tuple[int, Measure]]) -> list[Graded]:
    """한 묶음(같은 장면) 안에서 등급을 나눈다."""
    listed = list(items)
    if not listed:
        return []

    best_idx = max(listed, key=lambda pair: pair[1].score)[0]
    out: list[Graded] = []
    for idx, m in listed:
        value = m.score
        pick = idx == best_idx
        if not m.ok:
            grade = "C"
        elif pick and value >= A_SCORE:
            grade = "A"
        elif value >= A_SCORE and len(listed) == 1:
            grade = "A"
        elif value >= B_SCORE:
            grade = "B"
        else:
            grade = "C"
        out.append(Graded(idx=idx, group=0, score=value, grade=grade, pick=pick, measure=m))
    return out


def grade_entry(measures: dict[int, Measure], *, threshold: int = SIMILAR_DISTANCE) -> list[Graded]:
    """알림장 한 편에 실린 사진들을 묶고 등급을 매긴다."""
    if not measures:
        return []

    order = sorted(measures)
    groups = group_similar([measures[idx].phash for idx in order], threshold=threshold)

    by_group: dict[int, list[tuple[int, Measure]]] = {}
    for position, idx in enumerate(order):
        by_group.setdefault(groups[position], []).append((idx, measures[idx]))

    out: list[Graded] = []
    for group_no, items in by_group.items():
        for graded in grade_group(items):
            graded.group = group_no
            out.append(graded)
    out.sort(key=lambda g: g.idx)
    return out


# ----------------------------------------------------------------------
# 고르기 (책·PDF에서 쓴다)
# ----------------------------------------------------------------------

GRADE_SETS = {
    "": set(GRADES),
    "all": set(GRADES),
    "a": {"A"},
    "ab": {"A", "B"},
    "b": {"A", "B"},
}


def allowed_grades(spec: str) -> set[str]:
    key = (spec or "").strip().lower()
    if key not in GRADE_SETS:
        raise ValueError(f"모르는 등급: {spec} (all / a / ab 중에서)")
    return GRADE_SETS[key]


def keep(
    row: Any, *, grades: str = "", best_only: bool = False, subject_only: bool = False
) -> bool:
    """이 사진을 책에 실을지.

    아직 등급을 매기지 않은 사진은 **그대로 싣는다.** 등급 매기기를 돌리지
    않았다고 해서 책에서 사진이 사라지면 안 된다.
    """
    if not grades and not best_only and not subject_only:
        return True
    grade = _column(row, "grade")
    if not grade:
        return True
    if subject_only and _column(row, "subject") == 0:
        return False
    if best_only and not _column(row, "pick"):
        return False
    return grade in allowed_grades(grades)


def _column(row: Any, name: str) -> Any:
    try:
        return row[name]
    except (KeyError, IndexError, TypeError):
        return None
