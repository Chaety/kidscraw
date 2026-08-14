from __future__ import annotations

import json
import re
from pathlib import Path

from kidscraw.book import _spreads, build_book, date_label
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


def test_entries_start_on_left_page(populated_store: Storage, tmp_path: Path):
    data = _payload(
        build_book(populated_store, tmp_path / "book").output.read_text(encoding="utf-8")
    )
    for item in data["toc"]:
        # 표지(0쪽) 다음부터 펼침면 왼쪽은 홀수 인덱스여야 한다
        assert item["page"] % 2 == 1, f"{item['date']} 항목이 오른쪽에서 시작합니다"


def test_photo_and_text_share_a_spread(populated_store: Storage, tmp_path: Path):
    data = _payload(
        build_book(populated_store, tmp_path / "book", photos_per_page=4).output.read_text(
            encoding="utf-8"
        )
    )
    pages = data["pages"]
    for item in data["toc"]:
        first = pages[item["page"]]
        second = pages[item["page"] + 1]
        assert first["type"] in {"photo", "quiet"}
        assert second["type"] == "text"
        assert first["uid"] == second["uid"] == item["uid"]


def test_year_chapters_inserted(populated_store: Storage, tmp_path: Path):
    data = _payload(
        build_book(populated_store, tmp_path / "book").output.read_text(encoding="utf-8")
    )
    years = [page["year"] for page in data["pages"] if page["type"] == "chapter"]
    assert years == ["2024", "2025"]


def test_media_paths_are_relative_to_book_dir(populated_store: Storage, tmp_path: Path):
    out = tmp_path / "book"
    data = _payload(build_book(populated_store, out).output.read_text(encoding="utf-8"))
    photo_pages = [p for p in data["pages"] if p["type"] == "photo"]
    assert photo_pages
    for page in photo_pages:
        for image in page["images"]:
            assert not image["src"].startswith("/")
            assert (out / image["src"]).resolve().is_file()


def test_photos_split_across_pages(populated_store: Storage, tmp_path: Path):
    data = _payload(
        build_book(populated_store, tmp_path / "book", photos_per_page=1).output.read_text(
            encoding="utf-8"
        )
    )
    photo_pages = [p for p in data["pages"] if p["type"] == "photo"]
    assert len(photo_pages) == 9
    assert all(len(p["images"]) == 1 for p in photo_pages)


def test_filters_narrow_the_book(populated_store: Storage, tmp_path: Path):
    result = build_book(
        populated_store, tmp_path / "b2", kinds=["albums"], since="2025-01-01"
    )
    data = _payload(result.output.read_text(encoding="utf-8"))
    assert result.entries == 1
    assert data["toc"][0]["kind"] == "albums"


def test_spread_pagination():
    assert _spreads(0) == []
    assert _spreads(1) == [[0]]
    assert _spreads(5) == [[0], [1, 2], [3, 4]]
    assert _spreads(6) == [[0], [1, 2], [3, 4], [5]]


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
