"""등급 매기기 — 실제 저장소를 거치는 흐름."""

from __future__ import annotations

from pathlib import Path

import pytest

from kidscraw import photos
from kidscraw.grading import grade_library, write_report
from kidscraw.storage import Storage

pytest.importorskip("PIL")


def _paint(path: Path, *, seed: int, blur: float = 0.0) -> None:
    from PIL import Image, ImageDraw, ImageFilter

    image = Image.new("RGB", (600, 400), (140, 140, 140))
    draw = ImageDraw.Draw(image)
    for i in range(12):
        x = (i * 47 + seed * 31) % 600
        y = (i * 29 + seed * 17) % 400
        shade = 20 if i % 2 else 235
        draw.ellipse([x, y, x + 60, y + 60], fill=(shade, shade, shade))
    if blur:
        image = image.filter(ImageFilter.GaussianBlur(blur))
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, "JPEG", quality=90)


def _add_photo(store: Storage, uid: str, idx: int, *, seed: int, blur: float = 0.0) -> None:
    rel = f"777/2025-03/{uid.replace(':', '_')}_{idx:02d}.jpg"
    _paint(store.media_dir / rel, seed=seed, blur=blur)
    store.conn.execute(
        "INSERT OR REPLACE INTO media (entry_uid, idx, media_type, source_url, path, "
        "sha256, status, width, height, updated_at) VALUES (?, ?, 'image', ?, ?, ?, "
        "'done', 600, 400, 'now')",
        (uid, idx, f"https://img/{idx}", rel, f"sha-{uid}-{idx}"),
    )
    store.conn.commit()


def test_burst_gets_one_representative(populated_store: Storage):
    uid = "reports:1000"
    populated_store.conn.execute("DELETE FROM media WHERE entry_uid = ?", (uid,))
    _add_photo(populated_store, uid, 0, seed=3)             # 또렷
    _add_photo(populated_store, uid, 1, seed=3, blur=6)     # 같은 장면, 흔들림
    _add_photo(populated_store, uid, 2, seed=77)            # 다른 장면

    result = grade_library(populated_store, report=lambda _: None)
    assert result.photos >= 3

    rows = {
        row["idx"]: row
        for row in populated_store.conn.execute(
            "SELECT * FROM photo_grade WHERE entry_uid = ?", (uid,)
        )
    }
    assert rows[0]["group_no"] == rows[1]["group_no"], "같은 장면인데 따로 묶였습니다"
    assert rows[0]["pick"] == 1 and rows[1]["pick"] == 0
    assert rows[0]["score"] > rows[1]["score"]
    assert rows[2]["group_no"] != rows[0]["group_no"]


def test_second_run_skips_already_graded(populated_store: Storage):
    _add_photo(populated_store, "reports:1000", 0, seed=4)
    grade_library(populated_store, report=lambda _: None)

    again = grade_library(populated_store, report=lambda _: None)
    assert again.photos == 0
    assert again.skipped >= 1

    forced = grade_library(populated_store, force=True, report=lambda _: None)
    assert forced.photos >= 1


def test_grades_survive_into_the_book(populated_store: Storage, tmp_path: Path):
    """A급만 고르면 흔들린 사진은 책에서 빠져야 한다."""
    import json
    import re

    from kidscraw.book import build_book

    uid = "reports:1000"
    populated_store.conn.execute("DELETE FROM media WHERE entry_uid = ?", (uid,))
    _add_photo(populated_store, uid, 0, seed=5)
    _add_photo(populated_store, uid, 1, seed=5, blur=8)
    grade_library(populated_store, report=lambda _: None)

    everything = build_book(populated_store, tmp_path / "all")
    picked = build_book(populated_store, tmp_path / "best", grades="a")

    assert picked.photos < everything.photos
    assert picked.left_out > 0

    html = (tmp_path / "best" / "index.html").read_text(encoding="utf-8")
    data = json.loads(
        re.search(
            r'<script type="application/json" id="kidscraw-data">(.*?)</script>', html, re.S
        )
        .group(1)
        .replace("<\\/", "</")
    )
    sources = [
        tile["image"]["src"]
        for page in data["pages"] if page["type"] == "spread"
        for tile in page["tiles"]
    ]
    assert not any(src.endswith("_01.jpg") for src in sources), "흔들린 사진이 실렸습니다"


def test_best_only_keeps_one_photo_per_scene(populated_store: Storage, tmp_path: Path):
    from kidscraw.book import build_book

    uid = "reports:1000"
    populated_store.conn.execute("DELETE FROM media WHERE entry_uid = ?", (uid,))
    for idx in range(3):
        _add_photo(populated_store, uid, idx, seed=9, blur=idx)
    grade_library(populated_store, report=lambda _: None)

    build_book(populated_store, tmp_path / "one", best_only=True)
    picked = populated_store.conn.execute(
        "SELECT COUNT(*) AS n FROM photo_grade WHERE entry_uid = ? AND pick = 1", (uid,)
    ).fetchone()["n"]
    assert picked == 1, "같은 장면 3장에서 대표가 하나여야 합니다"


def test_report_lists_every_group(populated_store: Storage, tmp_path: Path):
    _add_photo(populated_store, "reports:1000", 0, seed=11)
    _add_photo(populated_store, "reports:1000", 1, seed=88)
    grade_library(populated_store, report=lambda _: None)

    out = tmp_path / "grades.html"
    groups = write_report(populated_store, out)

    assert groups >= 2
    text = out.read_text(encoding="utf-8")
    assert "사진 등급" in text
    assert text.count("<figure") >= 2


def test_grading_an_empty_library_is_harmless(tmp_path: Path):
    store = Storage(tmp_path / "empty.db", tmp_path / "media")
    result = grade_library(store, report=lambda _: None)
    assert result.photos == 0
    store.close()


def test_broken_file_is_counted_not_crashed(populated_store: Storage):
    rel = "777/2025-03/broken.jpg"
    (populated_store.media_dir / rel).parent.mkdir(parents=True, exist_ok=True)
    (populated_store.media_dir / rel).write_bytes(b"not an image")
    populated_store.conn.execute(
        "INSERT OR REPLACE INTO media (entry_uid, idx, media_type, source_url, path, "
        "sha256, status, updated_at) VALUES ('reports:1000', 50, 'image', 'x', ?, 'z', "
        "'done', 'now')",
        (rel,),
    )
    populated_store.conn.commit()

    result = grade_library(populated_store, report=lambda _: None)
    assert result.unreadable >= 1
    row = populated_store.conn.execute(
        "SELECT grade FROM photo_grade WHERE entry_uid='reports:1000' AND idx=50"
    ).fetchone()
    assert row["grade"] == "C"


def test_faces_flag_is_reported(populated_store: Storage, monkeypatch):
    _add_photo(populated_store, "reports:1000", 0, seed=12)
    monkeypatch.setattr(photos, "face_finder_available", lambda: False)

    messages: list[str] = []
    grade_library(populated_store, report=messages.append)
    assert any("opencv" in message for message in messages)
