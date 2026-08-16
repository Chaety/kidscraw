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
    assert any("--people" in message for message in messages)


# ----------------------------------------------------------------------
# 우리 아이 얼굴로 고르기
# ----------------------------------------------------------------------


class FakeEngine:
    """진짜 모델 없이 얼굴 인식 흐름만 시험한다.

    파일 이름에 'mine' 이 들어가면 우리 아이, 'pal' 이면 친구 얼굴을 준다.
    """

    def __init__(self):
        self.seen: list[str] = []

    def faces(self, path):
        from kidscraw.faces import FaceRecord

        name = Path(path).name
        self.seen.append(name)
        out = []
        if "mine" in name:
            out.append(FaceRecord(box=(50, 40, 120, 120), score=0.99, embedding=[1.0, 0.0, 0.0]))
        if "pal" in name:
            out.append(FaceRecord(box=(300, 60, 60, 60), score=0.95, embedding=[0.0, 1.0, 0.0]))
        return out


def _add_named_photo(store: Storage, uid: str, idx: int, name: str, *, seed: int, blur=0.0):
    rel = f"777/2025-03/{name}_{idx:02d}.jpg"
    _paint(store.media_dir / rel, seed=seed, blur=blur)
    store.conn.execute(
        "INSERT OR REPLACE INTO media (entry_uid, idx, media_type, source_url, path, "
        "sha256, status, width, height, updated_at) VALUES (?, ?, 'image', ?, ?, ?, "
        "'done', 600, 400, 'now')",
        (uid, idx, f"https://img/{name}{idx}", rel, f"sha-{name}-{idx}"),
    )
    store.conn.commit()


def _spread_dates(store: Storage) -> None:
    """알림장마다 날짜가 달라야 '여러 날 나오는 사람'을 가릴 수 있다."""
    for number, row in enumerate(store.conn.execute("SELECT uid FROM entries").fetchall()):
        store.conn.execute(
            "UPDATE entries SET date = ? WHERE uid = ?",
            (f"2025-03-{number + 1:02d}", row["uid"]),
        )
    store.conn.commit()


def test_the_face_that_recurs_is_taken_as_our_child(populated_store: Storage):
    from kidscraw.grading import find_people

    _spread_dates(populated_store)
    populated_store.conn.execute("DELETE FROM media")
    uids = [row["uid"] for row in populated_store.conn.execute("SELECT uid FROM entries")]

    # 우리 아이는 여러 날에 걸쳐, 친구는 하루에 여러 번
    for number, uid in enumerate(uids[:3]):
        _add_named_photo(populated_store, uid, 0, "mine", seed=number)
    for idx in range(4):
        _add_named_photo(populated_store, uids[3], idx, "pal", seed=idx + 10)

    engine = FakeEngine()
    result = find_people(populated_store, engine=engine, report=lambda _: None)

    assert result.faces == 7
    assert result.people == 2
    assert result.subject_days == 3

    subject_rows = populated_store.conn.execute(
        "SELECT entry_uid FROM face WHERE person = ?", (result.subject,)
    ).fetchall()
    assert len(subject_rows) == 3, "매일 나오는 얼굴이 우리 아이여야 합니다"


def test_photos_without_our_child_score_lower(populated_store: Storage):
    from kidscraw.grading import find_people, grade_library

    _spread_dates(populated_store)
    populated_store.conn.execute("DELETE FROM media")
    uids = [row["uid"] for row in populated_store.conn.execute("SELECT uid FROM entries")]
    for number, uid in enumerate(uids[:3]):
        _add_named_photo(populated_store, uid, 0, "mine", seed=number)
    _add_named_photo(populated_store, uids[0], 1, "pal", seed=30)

    find_people(populated_store, engine=FakeEngine(), report=lambda _: None)
    grade_library(populated_store, force=True, report=lambda _: None)

    rows = {
        (row["entry_uid"], row["idx"]): row
        for row in populated_store.conn.execute("SELECT * FROM photo_grade")
    }
    mine = rows[(uids[0], 0)]
    friend = rows[(uids[0], 1)]

    assert mine["subject"] == 1
    assert friend["subject"] == 0
    assert mine["score"] > friend["score"], "우리 아이가 나온 사진이 앞서야 합니다"


def test_only_child_leaves_friends_out_of_the_book(populated_store: Storage, tmp_path: Path):
    from kidscraw.book import build_book
    from kidscraw.grading import find_people, grade_library

    _spread_dates(populated_store)
    populated_store.conn.execute("DELETE FROM media")
    uids = [row["uid"] for row in populated_store.conn.execute("SELECT uid FROM entries")]
    for number, uid in enumerate(uids[:3]):
        _add_named_photo(populated_store, uid, 0, "mine", seed=number)
    _add_named_photo(populated_store, uids[0], 1, "pal", seed=31)

    find_people(populated_store, engine=FakeEngine(), report=lambda _: None)
    grade_library(populated_store, force=True, report=lambda _: None)

    everything = build_book(populated_store, tmp_path / "all")
    only_child = build_book(populated_store, tmp_path / "mine", subject_only=True)

    assert only_child.photos == everything.photos - 1
    assert only_child.left_out == 1


def test_choosing_a_different_person(populated_store: Storage):
    from kidscraw.grading import find_people, subject_person

    _spread_dates(populated_store)
    populated_store.conn.execute("DELETE FROM media")
    uids = [row["uid"] for row in populated_store.conn.execute("SELECT uid FROM entries")]
    for number, uid in enumerate(uids[:2]):
        _add_named_photo(populated_store, uid, 0, "mine", seed=number)
    _add_named_photo(populated_store, uids[2], 0, "pal", seed=40)

    automatic = find_people(populated_store, engine=FakeEngine(), report=lambda _: None)
    other = 1 - automatic.subject

    chosen = find_people(
        populated_store, engine=FakeEngine(), who=other, report=lambda _: None
    )
    assert chosen.subject == other
    assert subject_person(populated_store) == other


def test_faces_are_not_looked_for_twice(populated_store: Storage):
    from kidscraw.grading import find_people

    _add_named_photo(populated_store, "reports:1000", 0, "mine", seed=1)
    engine = FakeEngine()
    find_people(populated_store, engine=engine, report=lambda _: None)
    first = len(engine.seen)

    find_people(populated_store, engine=engine, report=lambda _: None)
    assert len(engine.seen) == first, "이미 본 사진을 다시 열었습니다"

    find_people(populated_store, engine=engine, force=True, report=lambda _: None)
    assert len(engine.seen) > first


def test_report_shows_who_is_who(populated_store: Storage, tmp_path: Path):
    from kidscraw.grading import find_people, grade_library, write_report

    _spread_dates(populated_store)
    _add_named_photo(populated_store, "reports:1000", 0, "mine", seed=2)
    find_people(populated_store, engine=FakeEngine(), report=lambda _: None)
    grade_library(populated_store, force=True, report=lambda _: None)

    out = tmp_path / "grades.html"
    write_report(populated_store, out)
    text = out.read_text(encoding="utf-8")

    assert "사람별 얼굴" in text
    assert "우리 아이" in text
    assert "--who" in text
    # 사람 칸에는 사진 전체가 아니라 **얼굴만 오려서** 보여 준다
    assert "data:image/jpeg;base64," in text


def test_face_thumbnail_survives_a_bad_box(populated_store: Storage):
    from kidscraw.grading import _face_thumb

    _add_named_photo(populated_store, "reports:1000", 0, "mine", seed=2)
    path = populated_store.conn.execute(
        "SELECT path FROM media WHERE entry_uid='reports:1000' AND idx=0"
    ).fetchone()["path"]

    tiny = {"path": path, "x": 0, "y": 0, "w": 2, "h": 2}
    assert _face_thumb(populated_store, tiny) == ""

    missing = {"path": "없는파일.jpg", "x": 0, "y": 0, "w": 100, "h": 100}
    assert _face_thumb(populated_store, missing) == ""

    good = {"path": path, "x": 40, "y": 30, "w": 150, "h": 150}
    assert _face_thumb(populated_store, good).startswith("data:image/jpeg;base64,")


def test_missing_opencv_is_caught_before_the_long_scan(populated_store, tmp_path, monkeypatch, capsys):
    """40MB 받고 사진 수천 장을 훑은 뒤에 'opencv 없음' 이라고 하면 안 된다."""
    from types import SimpleNamespace

    import kidscraw.cli as cli
    from kidscraw import faces as faces_mod
    from kidscraw.config import Config

    monkeypatch.setattr(faces_mod, "opencv_available", lambda: False)
    monkeypatch.setattr(faces_mod, "install_opencv", lambda *a, **k: False)

    downloaded: list[str] = []
    monkeypatch.setattr(
        faces_mod, "download_models", lambda *a, **k: downloaded.append("받음")
    )

    cfg = Config()
    cfg.data_dir = tmp_path
    args = SimpleNamespace(child=None, force=False, who=None)

    assert cli._find_our_child(populated_store, cfg, args) == 1
    assert downloaded == [], "opencv 도 없는데 모델부터 받았습니다"
    assert "opencv" in capsys.readouterr().err


def test_progress_tells_how_long_is_left(populated_store: Storage):
    from kidscraw.grading import _eta

    assert "초" in _eta(0.0, 1, 10) or "분" in _eta(0.0, 1, 10)
    assert _eta(0.0, 0, 10) == "..."
    assert _eta(0.0, 10, 10) == "..."


def test_scanning_saves_often_enough_to_resume(populated_store: Storage, monkeypatch):
    """중간에 멈춰도 본 만큼은 남아 있어야 한다."""
    from kidscraw.grading import find_people

    for idx in range(30):
        _add_named_photo(populated_store, "reports:1000", idx, "mine", seed=idx)

    class Stops(FakeEngine):
        def faces(self, path):
            if len(self.seen) >= 25:
                raise KeyboardInterrupt
            return super().faces(path)

    with pytest.raises(KeyboardInterrupt):
        find_people(populated_store, engine=Stops(), report=lambda _: None)

    saved = populated_store.conn.execute("SELECT COUNT(*) AS n FROM face_scan").fetchone()["n"]
    assert saved >= 20, f"저장된 게 {saved}장뿐입니다 (다시 다 봐야 합니다)"
