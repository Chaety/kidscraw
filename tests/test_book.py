from __future__ import annotations

import json
import re

import pytest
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
    """장당 1쪽을 요청하면 최대한 그렇게 나눈다.

    다만 그 나누기가 빈 쪽을 만드는 항목(사진 2장 → 2쪽 + 글 1쪽 = 홀수)에서는
    빈 쪽을 넣느니 한 쪽에 모은다. 빈 쪽이 더 눈에 거슬리기 때문이다.
    """
    data = _payload(
        build_book(populated_store, tmp_path / "book", photos_per_page=1).output.read_text(
            encoding="utf-8"
        )
    )
    photo_pages = [p for p in data["pages"] if p["type"] == "photo"]
    assert photo_pages
    assert sum(len(p["images"]) for p in photo_pages) == 9   # 사진은 하나도 안 샌다
    assert max(len(p["images"]) for p in photo_pages) <= 2   # 크게 벗어나지 않는다
    # 연도 속표지 짝으로 붙는 빈 쪽(뷰어가 감춤) 외에는 없어야 한다
    blanks = [p for p in data["pages"] if p["type"] == "blank"]
    chapters = [p for p in data["pages"] if p["type"] == "chapter"]
    assert len(blanks) == len(chapters)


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


# ----------------------------------------------------------------------
# 빈 쪽 없애기
# ----------------------------------------------------------------------


def _pages_for(count: int, preferred: int = 4) -> int:
    from kidscraw.book import chunk_photos

    images = [{"src": f"{i}.jpg"} for i in range(count)]
    chunks = chunk_photos(images, preferred)
    assert sum(len(c) for c in chunks) == count, "사진이 새거나 중복됐습니다"
    return len(chunks)


@pytest.mark.parametrize("count", range(1, 41))
def test_photo_pages_are_always_odd_so_no_blank_is_needed(count: int):
    """사진 쪽수(홀수) + 글 쪽 1장 = 짝수 → 빈 쪽이 필요 없다."""
    assert _pages_for(count) % 2 == 1


def test_chunking_prefers_the_configured_size_when_it_works():
    assert _pages_for(12, preferred=4) == 3      # 4장씩 3쪽
    assert _pages_for(4, preferred=4) == 1


def test_chunking_adjusts_when_the_preferred_size_would_leave_a_blank():
    # 13장을 4장씩 나누면 4쪽(짝수) → 빈 쪽이 생긴다. 5장씩 3쪽으로 바꾼다.
    from kidscraw.book import chunk_photos

    chunks = chunk_photos([{"src": f"{i}"} for i in range(13)], 4)
    assert len(chunks) == 3
    assert [len(c) for c in chunks] == [5, 5, 3]


def test_no_photos_means_no_chunks():
    from kidscraw.book import chunk_photos

    assert chunk_photos([], 4) == []


def test_book_has_no_blank_pages_for_typical_entries(populated_store: Storage, tmp_path: Path):
    data = _payload(
        build_book(populated_store, tmp_path / "book").output.read_text(encoding="utf-8")
    )
    blanks = [p for p in data["pages"] if p["type"] == "blank"]
    # 연도 속표지 뒤의 빈 쪽(뷰어가 감춤)만 남아야 한다
    chapters = [p for p in data["pages"] if p["type"] == "chapter"]
    assert len(blanks) <= len(chapters), f"불필요한 빈 쪽이 {len(blanks)}장 있습니다"


def test_many_photos_still_produce_no_blank(populated_store: Storage, tmp_path: Path):
    """사진이 많은 날이 섞여도 빈 쪽이 늘어나지 않아야 한다."""
    import json as _json

    row = next(populated_store.iter_entries(kinds=["reports"]))
    raw = _json.loads(row["raw"])
    raw["attached_images"] = [
        {"original": f"https://x/many_{i}.jpg"} for i in range(13)
    ]
    populated_store.conn.execute(
        "UPDATE entries SET raw = ? WHERE uid = ?", (_json.dumps(raw), row["uid"])
    )
    for i in range(13):
        populated_store.conn.execute(
            "INSERT OR REPLACE INTO media (entry_uid, idx, media_type, source_url, "
            "path, sha256, status, updated_at) VALUES (?, ?, 'image', ?, ?, ?, 'done', 'now')",
            (row["uid"], i, f"https://x/many_{i}.jpg", "777/2024-11/reports_1000_00.jpg",
             f"many{i}"),
        )
    populated_store.conn.commit()

    data = _payload(
        build_book(populated_store, tmp_path / "b3").output.read_text(encoding="utf-8")
    )
    chapters = [p for p in data["pages"] if p["type"] == "chapter"]
    blanks = [p for p in data["pages"] if p["type"] == "blank"]
    assert len(blanks) <= len(chapters)
