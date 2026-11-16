"""폰 사진의 EXIF 방향 표시(1~8)를 어디서나 똑같이 따르는지.

방향 3(폰을 거꾸로 들고 찍은 사진)을 PDF 가 무시해서 위아래가 뒤집혀 나온
적이 있다. 웹 뷰어는 브라우저가 알아서 돌리지만, PDF·등급·얼굴 자르기는
우리가 직접 돌려야 한다.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageOps

T = Image.Transpose
# 바로 선 사진을 이렇게 저장해 두면, 그 방향 값으로 돌렸을 때 다시 바로 선다
STORE_AS = {1: None, 2: T.FLIP_LEFT_RIGHT, 3: T.ROTATE_180, 4: T.FLIP_TOP_BOTTOM,
            5: T.TRANSPOSE, 6: T.ROTATE_90, 7: T.TRANSVERSE, 8: T.ROTATE_270}


def _upright_picture() -> Image.Image:
    """세로 사진. 왼쪽 위는 빨강, 오른쪽 아래는 초록."""
    im = Image.new("RGB", (60, 80), (90, 140, 200))
    draw = ImageDraw.Draw(im)
    draw.rectangle([0, 0, 19, 19], fill=(230, 20, 20))
    draw.rectangle([40, 60, 59, 79], fill=(20, 200, 60))
    return im


def _save(tmp_path: Path, orientation: int, picture: Image.Image | None = None) -> Path:
    im = picture or _upright_picture()
    # FLIP_LEFT_RIGHT 의 값이 0 이라 'if 값' 으로 쓰면 안 된다
    transform = STORE_AS[orientation]
    stored = im.transpose(transform) if transform is not None else im
    exif = stored.getexif()
    exif[0x0112] = orientation
    path = tmp_path / f"o{orientation}.png"
    stored.save(path, exif=exif)
    return path


def _is_upright(im: Image.Image) -> bool:
    im = im.convert("RGB")
    top_left = im.getpixel((5, 5))
    bottom_right = im.getpixel((im.width - 5, im.height - 5))
    return im.size == (60, 80) and top_left[0] > 180 and bottom_right[1] > 160


@pytest.mark.parametrize("orientation", range(1, 9))
def test_pdf_draws_every_orientation_upright(tmp_path: Path, orientation: int):
    pytest.importorskip("reportlab")
    from kidscraw.pdf import _upright

    drawable = _upright(_save(tmp_path, orientation))
    if isinstance(drawable, str):
        with Image.open(drawable) as img:
            assert _is_upright(img)
    else:
        assert _is_upright(drawable._image)


@pytest.mark.parametrize("orientation", range(1, 9))
def test_grading_measures_the_face_where_the_face_is(tmp_path: Path, orientation: int):
    """얼굴 자리(바로 세운 사진 기준)의 선명도를 재야 한다. 눕힌 채로 재면 엉뚱한 곳을 잰다."""
    from kidscraw.photos import measure

    # 바로 선 사진 기준 왼쪽 위만 자글자글(선명), 나머지는 밋밋
    im = Image.new("L", (600, 800), 128)
    draw = ImageDraw.Draw(im)
    for x in range(0, 200, 4):
        draw.line([(x, 0), (x, 199)], fill=0 if x % 8 else 255, width=2)
    path = _save(tmp_path, orientation, im.convert("RGB"))

    sharp = measure(path, faces=False, boxes=[(0, 0, 200, 200)])
    flat = measure(path, faces=False, boxes=[(380, 580, 200, 200)])
    assert (sharp.width, sharp.height) == (600, 800)
    assert sharp.face_sharpness > flat.face_sharpness * 10


@pytest.mark.parametrize("orientation", [1, 3, 6, 8])
def test_book_thumbnails_are_upright(tmp_path: Path, orientation: int):
    from kidscraw.book import _make_thumbnails

    media = tmp_path / "media"
    media.mkdir()
    _save(media, orientation).rename(media / "p.jpg")
    made = _make_thumbnails([{"tiles": [{"image": {"rel": "p.jpg"}}]}], media, tmp_path / "book")
    with Image.open(tmp_path / "book" / made["p.jpg"]) as thumb:
        assert _is_upright(ImageOps.exif_transpose(thumb))


@pytest.mark.parametrize("orientation", range(1, 9))
def test_pdf_photos_are_upright_and_small(tmp_path: Path, orientation: int):
    """PDF 에 넣는 사진은 바로 세우고, 찍힐 크기에 맞게 줄인 JPEG 이다 (원본 통째로 X)."""
    pytest.importorskip("reportlab")
    from kidscraw.pdf import PRINT_DPI, _print_ready

    big = _upright_picture().resize((600, 800), Image.Resampling.NEAREST)
    path = _save(tmp_path, orientation, big)
    reader = _print_ready(path, 72, 96)          # 1 x 1.33 인치 자리
    image = reader._image
    assert image.format == "JPEG"
    assert max(image.size) <= int(96 / 72 * PRINT_DPI)
    assert image.size[0] < image.size[1]          # 세로 사진은 세로로
    im = image.convert("RGB")
    assert im.getpixel((5, 5))[0] > 160           # 빨강이 왼쪽 위
