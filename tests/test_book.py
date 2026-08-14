from __future__ import annotations

import json
import re

import pytest
from pathlib import Path

from kidscraw.book import build_book, date_label
from kidscraw.storage import Storage


def _payload(html: str) -> dict:
    match = re.search(
        r'<script type="application/json" id="kidscraw-data">(.*?)</script>', html, re.S
    )
    assert match, "데이터 스크립트를 찾지 못했습니다"
    return json.loads(match.group(1).replace("<\\/", "</"))


def test_build_book_writes_self_contained_page(populated_store: Storage, tmp_path: Path):
    out = tmp_path / "book"
    result = build_book(populated_store, out)

    assert result.output.is_file()
    assert (out / "book.css").is_file()
    assert (out / "book.js").is_file()
    assert result.entries == 5
    assert result.photos == 9

    data = _payload(result.output.read_text(encoding="utf-8"))
    assert data["pages"][0]["type"] == "cover"
    assert len(data["toc"]) == 5
    assert data["pages"][-1]["n"] == len(data["pages"]) - 1


def test_entry_pages_are_mosaics_with_the_note_on_the_first(
    populated_store: Storage, tmp_path: Path
):
    data = _payload(
        build_book(populated_store, tmp_path / "book").output.read_text(encoding="utf-8")
    )
    pages = data["pages"]
    for item in data["toc"]:
        first = pages[item["page"]]
        assert first["type"] == "spread"
        assert first["uid"] == item["uid"]
        assert "text" in first, "첫 쪽에 선생님 글이 없습니다"
        assert first["areas"].count('"') >= 2


def test_no_blank_pages_at_all(populated_store: Storage, tmp_path: Path):
    """글이 타일로 들어가므로 조판용 빈 쪽이 필요 없다."""
    data = _payload(
        build_book(populated_store, tmp_path / "book").output.read_text(encoding="utf-8")
    )
    assert not [p for p in data["pages"] if p["type"] == "blank"]


def test_one_view_per_page(populated_store: Storage, tmp_path: Path):
    data = _payload(
        build_book(populated_store, tmp_path / "book").output.read_text(encoding="utf-8")
    )
    assert data["spreads"] == [[i] for i in range(len(data["pages"]))]


def test_year_chapters_inserted(populated_store: Storage, tmp_path: Path):
    data = _payload(
        build_book(populated_store, tmp_path / "book").output.read_text(encoding="utf-8")
    )
    years = [page["year"] for page in data["pages"] if page["type"] == "chapter"]
    assert years == ["2024", "2025"]


def test_media_paths_are_relative_to_book_dir(populated_store: Storage, tmp_path: Path):
    out = tmp_path / "book"
    data = _payload(build_book(populated_store, out).output.read_text(encoding="utf-8"))
    tiles = [t for p in data["pages"] if p["type"] == "spread" for t in p["tiles"]]
    assert tiles
    for tile in tiles:
        src = tile["image"]["src"]
        assert not src.startswith("/")
        assert (out / src).resolve().is_file()


def test_every_photo_appears_somewhere(populated_store: Storage, tmp_path: Path):
    result = build_book(populated_store, tmp_path / "book")
    data = _payload(result.output.read_text(encoding="utf-8"))
    placed = sum(len(p["tiles"]) for p in data["pages"] if p["type"] == "spread")
    assert placed == result.photos == 9


def test_portrait_photos_go_into_tall_tiles(populated_store: Storage, tmp_path: Path):
    """세로 사진을 가로로 긴 칸에 넣으면 얼굴이 잘린다."""
    from kidscraw.book import assign_to_slots
    from kidscraw.layouts import TEMPLATES

    template = next(t for t in TEMPLATES if t.name == "tall-pair-text-right")
    wide = {"src": "w.jpg", "w": 1600, "h": 900}
    tall = {"src": "t.jpg", "w": 900, "h": 1600}

    tiles = assign_to_slots(template, [wide, tall])
    placed = {tile["image"]["src"]: tile["slot"] for tile in tiles}

    def aspect(slot):
        _, _, colspan, rowspan = template.rect(slot)
        return (colspan / 12 * 4 / 3) / (rowspan / 8)

    assert aspect(placed["t.jpg"]) < aspect(placed["w.jpg"])


def test_photo_order_is_preserved(populated_store: Storage, tmp_path: Path):
    from kidscraw.book import assign_to_slots
    from kidscraw.layouts import TEMPLATES

    template = next(t for t in TEMPLATES if t.name == "six-grid")
    images = [{"src": f"{i}.jpg", "w": 1600, "h": 900} for i in range(6)]
    tiles = assign_to_slots(template, images)
    assert [t["image"]["src"] for t in tiles] == [f"{i}.jpg" for i in range(6)]


def test_filters_narrow_the_book(populated_store: Storage, tmp_path: Path):
    result = build_book(
        populated_store, tmp_path / "b2", kinds=["albums"], since="2025-01-01"
    )
    data = _payload(result.output.read_text(encoding="utf-8"))
    assert result.entries == 1
    assert data["toc"][0]["kind"] == "albums"


def test_date_label():
    assert date_label("2025-03-04") == "2025년 3월 4일 (화)"
    assert date_label("") == "날짜 미상"


def test_script_tag_is_not_broken_by_content(populated_store: Storage, tmp_path: Path):
    populated_store.conn.execute(
        "UPDATE entries SET content = ? WHERE uid = 'reports:1000'",
        ("악의 없는 </script> 문자열",),
    )
    populated_store.conn.commit()
    html = build_book(populated_store, tmp_path / "book").output.read_text(encoding="utf-8")
    assert html.count("</script>") == 2  # 데이터 태그 1개 + book.js 태그 1개
    assert _payload(html)


# ----------------------------------------------------------------------
# 동영상과 표지 정보
# ----------------------------------------------------------------------


def _add_video(store: Storage, uid: str) -> None:
    rel = "777/2024-11/reports_1000_video.mp4"
    (store.media_dir / rel).parent.mkdir(parents=True, exist_ok=True)
    (store.media_dir / rel).write_bytes(b"\x00\x00\x00 ftypmp42")
    store.conn.execute(
        "INSERT OR REPLACE INTO media (entry_uid, idx, media_type, source_url, path, "
        "sha256, status, updated_at) VALUES (?, 90, 'video', 'https://x/v.mp4', ?, 'v1', "
        "'done', 'now')",
        (uid, rel),
    )
    store.conn.commit()


def test_videos_become_tiles(populated_store: Storage, tmp_path: Path):
    _add_video(populated_store, "reports:1000")
    result = build_book(populated_store, tmp_path / "book")
    data = _payload(result.output.read_text(encoding="utf-8"))

    videos = [
        tile
        for page in data["pages"] if page["type"] == "spread"
        for tile in page["tiles"] if tile["image"].get("video")
    ]
    assert len(videos) == 1
    assert result.videos == 1
    assert videos[0]["image"]["src"].endswith(".mp4")


def test_videos_can_be_left_out_of_the_book(populated_store: Storage, tmp_path: Path):
    _add_video(populated_store, "reports:1000")
    result = build_book(populated_store, tmp_path / "book", videos=False)
    data = _payload(result.output.read_text(encoding="utf-8"))

    assert result.videos == 0
    assert not [
        tile
        for page in data["pages"] if page["type"] == "spread"
        for tile in page["tiles"] if tile["image"].get("video")
    ]


def test_cover_uses_the_names_from_settings(populated_store: Storage, tmp_path: Path):
    result = build_book(
        populated_store, tmp_path / "book", child_name="유담", center_name="행복어린이집"
    )
    data = _payload(result.output.read_text(encoding="utf-8"))
    cover = data["pages"][0]
    assert cover["title"] == "유담의 알림장"
    assert cover["center"] == "행복어린이집"


def test_cover_falls_back_to_the_class_from_entries(populated_store: Storage, tmp_path: Path):
    """아이 정보에 어린이집 이름이 없는 계정이 있다. 알림장에서 반 이름을 줍는다."""
    populated_store.conn.execute("UPDATE children SET center_name = ''")
    populated_store.conn.commit()

    data = _payload(
        build_book(populated_store, tmp_path / "book").output.read_text(encoding="utf-8")
    )
    assert data["pages"][0]["center"] == "햇님반"


def test_explicit_title_wins(populated_store: Storage, tmp_path: Path):
    data = _payload(
        build_book(
            populated_store, tmp_path / "book", title="우리 하늘이", child_name="유담"
        ).output.read_text(encoding="utf-8")
    )
    assert data["pages"][0]["title"] == "우리 하늘이"
