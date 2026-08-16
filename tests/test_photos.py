"""사진 고르기 — 비슷한 사진 묶기와 등급."""

from __future__ import annotations

from pathlib import Path

import pytest

from kidscraw import photos
from kidscraw.photos import Measure

pytest.importorskip("PIL")


# ----------------------------------------------------------------------
# 시험용 사진 만들기
# ----------------------------------------------------------------------


def _sharp(path: Path, *, seed: int = 0, brightness: int = 128, size=(600, 400)) -> Path:
    """또렷한 무늬가 있는 사진."""
    from PIL import Image, ImageDraw

    image = Image.new("RGB", size, (brightness, brightness, brightness))
    draw = ImageDraw.Draw(image)
    for i in range(12):
        x = (i * 47 + seed * 31) % size[0]
        y = (i * 29 + seed * 17) % size[1]
        shade = 20 if i % 2 else 235
        draw.rectangle([x, y, x + 40, y + 40], fill=(shade, shade, shade))
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, "JPEG", quality=90)
    return path


def _blurred(path: Path, *, seed: int = 0, radius: int = 8) -> Path:
    """같은 장면인데 흔들린 사진."""
    from PIL import Image, ImageFilter

    source = _sharp(path.with_name("tmp_source.jpg"), seed=seed)
    with Image.open(source) as image:
        image.filter(ImageFilter.GaussianBlur(radius)).save(path, "JPEG", quality=90)
    source.unlink()
    return path


def _dark(path: Path, *, seed: int = 0) -> Path:
    from PIL import Image, ImageEnhance

    source = _sharp(path.with_name("tmp_dark_source.jpg"), seed=seed)
    with Image.open(source) as image:
        ImageEnhance.Brightness(image).enhance(0.12).save(path, "JPEG", quality=90)
    source.unlink()
    return path


# ----------------------------------------------------------------------
# 재기
# ----------------------------------------------------------------------


def test_sharp_photo_scores_higher_than_a_blurred_one(tmp_path: Path):
    sharp = photos.measure(_sharp(tmp_path / "a.jpg", seed=1))
    blurred = photos.measure(_blurred(tmp_path / "b.jpg", seed=1))

    assert sharp.ok and blurred.ok
    assert sharp.sharpness > blurred.sharpness
    assert sharp.score > blurred.score


def test_dark_photo_is_penalised(tmp_path: Path):
    normal = photos.measure(_sharp(tmp_path / "n.jpg", seed=2))
    dark = photos.measure(_dark(tmp_path / "d.jpg", seed=2))

    assert dark.brightness < normal.brightness
    assert dark.score < normal.score


def test_unreadable_file_does_not_raise(tmp_path: Path):
    broken = tmp_path / "broken.jpg"
    broken.write_bytes(b"this is not a photo")

    result = photos.measure(broken)
    assert result.ok is False
    assert result.score == 0.0


# ----------------------------------------------------------------------
# 묶기
# ----------------------------------------------------------------------


def test_similar_photos_land_in_one_group(tmp_path: Path):
    """같은 장면을 연달아 찍은 사진(하나는 흔들림)은 한 묶음이어야 한다."""
    first = photos.measure(_sharp(tmp_path / "1.jpg", seed=5))
    shaken = photos.measure(_blurred(tmp_path / "2.jpg", seed=5, radius=3))
    other = photos.measure(_sharp(tmp_path / "3.jpg", seed=99))

    groups = photos.group_similar([first.phash, shaken.phash, other.phash])
    assert groups[0] == groups[1], "같은 장면인데 따로 묶였습니다"
    assert groups[2] != groups[0], "다른 장면이 같이 묶였습니다"


def test_grouping_is_stable_regardless_of_order():
    hashes = [0b1010, 0b1011, 0xFFFF_0000_FFFF_0000]
    assert photos.group_similar(hashes, threshold=2)[:2] == [0, 0]
    assert photos.group_similar(list(reversed(hashes)), threshold=2)[1:] == [1, 1]


def test_distance_counts_differing_bits():
    assert photos.distance(0b1111, 0b1111) == 0
    assert photos.distance(0b1111, 0b1010) == 2


# ----------------------------------------------------------------------
# 등급
# ----------------------------------------------------------------------


def _measure(score_sharp: float, *, phash: int = 0) -> Measure:
    return Measure(
        phash=phash,
        sharpness=score_sharp,
        brightness=130,
        contrast=60,
        width=1200,
        height=900,
        ok=True,
    )


def test_best_of_a_group_gets_grade_a(tmp_path: Path):
    graded = photos.grade_entry(
        {0: _measure(400, phash=0b1010), 1: _measure(3, phash=0b1011)}
    )
    by_idx = {item.idx: item for item in graded}

    assert by_idx[0].grade == "A"
    assert by_idx[0].pick is True
    assert by_idx[1].pick is False
    assert by_idx[1].grade in ("B", "C")


def test_every_photo_of_a_blurry_burst_is_c():
    graded = photos.grade_entry({0: _measure(0.4, phash=1), 1: _measure(0.3, phash=1)})
    assert {item.grade for item in graded} == {"C"}


def test_a_single_good_photo_is_grade_a():
    graded = photos.grade_entry({7: _measure(400, phash=42)})
    assert graded[0].grade == "A"
    assert graded[0].pick is True


def test_photos_of_different_scenes_each_get_a_representative():
    graded = photos.grade_entry(
        {
            0: _measure(400, phash=0x0000_0000_0000_0000),
            1: _measure(300, phash=0x0000_0000_0000_0001),
            2: _measure(400, phash=0xFFFF_FFFF_FFFF_FFFF),
        }
    )
    picks = [item.idx for item in graded if item.pick]
    assert picks == [0, 2]


# ----------------------------------------------------------------------
# 고르기
# ----------------------------------------------------------------------


def test_ungraded_photos_are_always_kept():
    """등급을 안 매겼다고 책에서 사진이 사라지면 안 된다."""
    row = {"grade": None, "pick": 0}
    assert photos.keep(row, grades="a") is True
    assert photos.keep(row, best_only=True) is True


def test_grade_filter_selects():
    a = {"grade": "A", "pick": 1}
    b = {"grade": "B", "pick": 0}
    c = {"grade": "C", "pick": 0}

    assert [photos.keep(row, grades="a") for row in (a, b, c)] == [True, False, False]
    assert [photos.keep(row, grades="ab") for row in (a, b, c)] == [True, True, False]
    assert [photos.keep(row, grades="all") for row in (a, b, c)] == [True, True, True]
    assert [photos.keep(row) for row in (a, b, c)] == [True, True, True]


def test_best_only_keeps_one_per_group():
    assert photos.keep({"grade": "B", "pick": 1}, best_only=True) is True
    assert photos.keep({"grade": "A", "pick": 0}, best_only=True) is False


def test_unknown_grade_spec_is_rejected():
    with pytest.raises(ValueError, match="모르는 등급"):
        photos.allowed_grades("s")


# ----------------------------------------------------------------------
# 얼굴 (opencv 가 있을 때만 실제로 찾는다)
# ----------------------------------------------------------------------


def _with_face(**kwargs) -> Measure:
    base = dict(
        phash=0,
        sharpness=200.0,
        brightness=130,
        contrast=60,
        width=1200,
        height=900,
        ok=True,
        looked_for_faces=True,
    )
    base.update(kwargs)
    return Measure(**base)


def test_a_sharp_face_beats_a_sharp_background(tmp_path: Path):
    """배경만 또렷하고 아이 얼굴이 흐린 사진이 위로 올라오면 안 된다."""
    face_sharp = _with_face(faces=1, face_area=0.08, face_sharpness=250.0, sharpness=250.0)
    face_blurred = _with_face(faces=1, face_area=0.08, face_sharpness=3.0, sharpness=250.0)

    assert face_sharp.score > face_blurred.score
    assert face_blurred.score < photos.B_SCORE, "얼굴이 흐린데 B급을 받았습니다"


def test_a_closer_face_scores_higher():
    near = _with_face(faces=1, face_area=0.10, face_sharpness=60.0)
    far = _with_face(faces=1, face_area=0.004, face_sharpness=60.0)
    assert near.score > far.score


def test_photos_without_a_face_are_pushed_down():
    """교구·배경만 찍힌 사진보다 아이가 나온 사진이 먼저다."""
    with_face = _with_face(faces=1, face_area=0.06, face_sharpness=200.0)
    without = _with_face(faces=0, face_area=0.0, face_sharpness=0.0, sharpness=200.0)
    assert with_face.score > without.score


def test_face_scoring_is_off_when_it_could_not_look():
    """opencv 가 없으면 얼굴 때문에 점수가 깎이지 않아야 한다."""
    looked = _with_face(faces=0, sharpness=200.0)
    never_looked = Measure(
        sharpness=200.0, brightness=130, contrast=60, width=1200, height=900, ok=True
    )
    assert never_looked.score > looked.score


def test_measure_skips_faces_when_asked(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(photos, "face_finder_available", lambda: True)
    monkeypatch.setattr(photos, "find_faces", lambda image: [(10, 10, 40, 40)])

    result = photos.measure(_sharp(tmp_path / "f.jpg", seed=4), faces=False)
    assert result.looked_for_faces is False
    assert result.faces == 0


def test_measure_records_the_biggest_face(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(photos, "face_finder_available", lambda: True)
    monkeypatch.setattr(
        photos, "find_faces", lambda image: [(5, 5, 20, 20), (40, 40, 120, 120)]
    )

    result = photos.measure(_sharp(tmp_path / "g.jpg", seed=6))
    assert result.looked_for_faces is True
    assert result.faces == 2
    assert result.face_area > 0
    assert result.face_sharpness > 0


def test_find_faces_without_opencv_returns_nothing(monkeypatch):
    monkeypatch.setattr(photos, "_cascades", lambda: None)
    assert photos.find_faces(object()) == []
    assert photos.face_finder_available() is False
