"""세로 사진이 가로로 나오던 문제 (EXIF Orientation)."""

from __future__ import annotations

from pathlib import Path

import pytest

from kidscraw.storage import Storage, exif_rotates_quarter_turn, image_size

Image = pytest.importorskip("PIL.Image")
ImageOps = pytest.importorskip("PIL.ImageOps")


def write_photo(path: Path, size: tuple[int, int], orientation: int | None = None) -> Path:
    """픽셀 크기와 EXIF 회전값을 지정해 사진 파일을 만든다."""
    from PIL import Image as PILImage

    img = PILImage.new("RGB", size, (200, 120, 90))
    kwargs = {}
    if orientation is not None:
        exif = PILImage.Exif()
        exif[274] = orientation
        kwargs["exif"] = exif
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "JPEG", **kwargs)
    return path


# ----------------------------------------------------------------------
# 크기 측정
# ----------------------------------------------------------------------


def test_plain_photo_keeps_its_size(tmp_path: Path):
    photo = write_photo(tmp_path / "a.jpg", (900, 600))
    assert image_size(photo) == (900, 600)


@pytest.mark.parametrize("orientation", [5, 6, 7, 8])
def test_quarter_turn_photos_report_swapped_size(tmp_path: Path, orientation: int):
    """폰 세로 사진: 픽셀은 900x600 가로, EXIF 는 '90도 돌려라'."""
    photo = write_photo(tmp_path / f"r{orientation}.jpg", (900, 600), orientation)
    assert image_size(photo) == (600, 900), "세로 사진이 가로로 기록되고 있습니다"


@pytest.mark.parametrize("orientation", [1, 2, 3, 4])
def test_non_rotating_orientations_are_left_alone(tmp_path: Path, orientation: int):
    photo = write_photo(tmp_path / f"f{orientation}.jpg", (900, 600), orientation)
    assert image_size(photo) == (900, 600)


def test_missing_or_broken_file_is_not_fatal(tmp_path: Path):
    assert image_size(tmp_path / "없음.jpg") == (None, None)
    broken = tmp_path / "broken.jpg"
    broken.write_bytes(b"not an image")
    assert image_size(broken) == (None, None)


def test_exif_helper_detects_rotation(tmp_path: Path):
    from PIL import Image as PILImage

    with PILImage.open(write_photo(tmp_path / "rot.jpg", (900, 600), 6)) as img:
        assert exif_rotates_quarter_turn(img) is True
    with PILImage.open(write_photo(tmp_path / "flat.jpg", (900, 600))) as img:
        assert exif_rotates_quarter_turn(img) is False


# ----------------------------------------------------------------------
# 이미 저장된 데이터 고치기
# ----------------------------------------------------------------------


def test_repair_fixes_previously_recorded_sizes(tmp_path: Path):
    from kidscraw.cli import repair_media_dimensions

    store = Storage(tmp_path / "db.sqlite", tmp_path / "media")
    rel = "777/2025-03/reports_1_00.jpg"
    write_photo(store.media_dir / rel, (900, 600), 6)

    store.conn.execute(
        "INSERT INTO entries (uid, kind, entry_id, child_id, fetched_at) "
        "VALUES ('reports:1', 'reports', '1', '777', 'now')"
    )
    store.conn.execute(
        "INSERT INTO media (entry_uid, idx, media_type, source_url, path, "
        "width, height, status, updated_at) "
        "VALUES ('reports:1', 0, 'image', 'https://x/a.jpg', ?, 900, 600, 'done', 'now')",
        (rel,),
    )
    store.conn.commit()

    assert repair_media_dimensions(store) == 1

    row = store.conn.execute("SELECT width, height FROM media").fetchone()
    assert (row["width"], row["height"]) == (600, 900)

    # 두 번 돌려도 더 고칠 것이 없다
    assert repair_media_dimensions(store) == 0
    store.close()


def test_repair_skips_missing_files(tmp_path: Path):
    from kidscraw.cli import repair_media_dimensions

    store = Storage(tmp_path / "db.sqlite", tmp_path / "media")
    store.conn.execute(
        "INSERT INTO media (entry_uid, idx, media_type, source_url, path, "
        "status, updated_at) VALUES ('reports:1', 0, 'image', 'u', '없는파일.jpg', 'done', 'now')"
    )
    store.conn.commit()
    assert repair_media_dimensions(store) == 0
    store.close()


# ----------------------------------------------------------------------
# PDF
# ----------------------------------------------------------------------


def test_pdf_rotates_photos_that_need_it(tmp_path: Path):
    pytest.importorskip("reportlab")
    from kidscraw.pdf import _upright

    rotated = write_photo(tmp_path / "rot.jpg", (900, 600), 6)
    result = _upright(rotated)
    assert not isinstance(result, str), "회전이 필요한 사진인데 원본 경로를 그대로 줬습니다"
    assert result.getSize() == (600, 900)


def test_pdf_passes_through_photos_that_do_not_need_rotation(tmp_path: Path):
    pytest.importorskip("reportlab")
    from kidscraw.pdf import _upright

    plain = write_photo(tmp_path / "flat.jpg", (900, 600))
    assert _upright(plain) == str(plain)
