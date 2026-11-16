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
        assert first["textBox"]["w"] > 0 and first["textBox"]["h"] > 0
        for tile in first["tiles"]:
            assert set(tile["box"]) == {"x", "y", "w", "h"}


def test_no_blank_pages_at_all(populated_store: Storage, tmp_path: Path):
    """글이 타일로 들어가므로 조판용 빈 쪽이 필요 없다."""
    data = _payload(
        build_book(populated_store, tmp_path / "book").output.read_text(encoding="utf-8")
    )
    assert not [p for p in data["pages"] if p["type"] == "blank"]


def test_book_carries_the_theme(populated_store: Storage, tmp_path: Path):
    result = build_book(populated_store, tmp_path / "book", theme="night")
    html = result.output.read_text(encoding="utf-8")
    data = _payload(html)
    assert data["theme"] == "night"
    assert set(data["themes"]) >= {"linen", "slate", "white", "night"}
    assert 'data-theme="night"' in html


def test_unknown_theme_falls_back(populated_store: Storage, tmp_path: Path):
    data = _payload(
        build_book(populated_store, tmp_path / "book", theme="rainbow")
        .output.read_text(encoding="utf-8")
    )
    assert data["theme"] == "linen"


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


def _set_size(store: Storage, uid: str, idx: int, width: int, height: int) -> None:
    store.conn.execute(
        "UPDATE media SET width = ?, height = ? WHERE entry_uid = ? AND idx = ?",
        (width, height, uid, idx),
    )
    store.conn.commit()


def test_photo_boxes_follow_the_photo_shape(populated_store: Storage, tmp_path: Path):
    """칸을 사진 비율대로 잡으므로 세로 사진은 세로로 긴 칸에 앉는다 (잘리지 않음)."""
    from kidscraw.layouts import BOARD_ASPECT

    from PIL import Image

    # 크기는 책을 만들 때 파일에서 잰다 — 진짜 가로·세로 사진을 넣어 둔다
    for idx, size in ((0, (160, 90)), (1, (90, 160))):
        row = populated_store.conn.execute(
            "SELECT path FROM media WHERE entry_uid = 'reports:1000' AND idx = ?", (idx,)
        ).fetchone()
        Image.new("RGB", size, (120, 160, 200)).save(
            populated_store.media_dir / row["path"], format="JPEG"
        )
    data = _payload(
        build_book(populated_store, tmp_path / "book").output.read_text(encoding="utf-8")
    )
    first = next(p for p in data["pages"] if p.get("uid") == "reports:1000")
    wide, tall = (t["box"] for t in first["tiles"])
    assert wide["w"] * BOARD_ASPECT / wide["h"] == pytest.approx(16 / 9, rel=1e-3)
    assert tall["w"] * BOARD_ASPECT / tall["h"] == pytest.approx(9 / 16, rel=1e-3)


def test_photo_order_is_preserved(populated_store: Storage, tmp_path: Path):
    data = _payload(
        build_book(populated_store, tmp_path / "book").output.read_text(encoding="utf-8")
    )
    entry = [p for p in data["pages"] if p.get("uid") == "reports:1000"]
    sources = [t["image"]["src"] for p in entry for t in p["tiles"]]
    assert sources == sorted(sources)


def test_same_book_every_time(populated_store: Storage, tmp_path: Path):
    """다시 만들어도 쪽 구성이 바뀌지 않는다 (웹과 PDF 가 어긋나지 않게)."""
    first = _payload(build_book(populated_store, tmp_path / "a").output.read_text(encoding="utf-8"))
    second = _payload(build_book(populated_store, tmp_path / "b").output.read_text(encoding="utf-8"))
    assert first["pages"] == second["pages"]


def test_cover_and_chapters_show_photos(populated_store: Storage, tmp_path: Path):
    data = _payload(
        build_book(populated_store, tmp_path / "book").output.read_text(encoding="utf-8")
    )
    cover = data["pages"][0]
    assert len(cover["tiles"]) == 1
    assert cover["textBox"]["w"] > 0
    chapters = [p for p in data["pages"] if p["type"] == "chapter"]
    assert all(p["tiles"] for p in chapters)
    assert all("사진" in p["stats"] for p in chapters)


def test_cover_prefers_the_best_graded_photo(populated_store: Storage, tmp_path: Path):
    from kidscraw.book import pick_highlights

    images = [
        {"w": 4, "h": 3, "date": "2025-01-01", "grade": "b", "score": 0.9, "subject": 1},
        {"w": 4, "h": 3, "date": "2025-01-02", "grade": "a", "score": 0.5, "subject": 1},
        {"w": 4, "h": 3, "date": "2025-01-03", "grade": "a", "score": 0.99, "subject": 0},
    ]
    assert pick_highlights(images, 1, prefer_landscape=True) == [images[1]]


def test_highlights_spread_over_the_period():
    from kidscraw.book import pick_highlights

    images = [{"w": 4, "h": 3, "date": f"2025-01-{i:02d}"} for i in range(1, 31)]
    picks = pick_highlights(images, 5)
    assert len(picks) == 5
    assert picks == sorted(picks, key=lambda im: im["date"])
    assert picks[0]["date"] < "2025-01-08" and picks[-1]["date"] > "2025-01-22"


def test_thumbnails_are_made_for_the_overview(populated_store: Storage, tmp_path: Path):
    from PIL import Image

    # 픽스처의 1픽셀 사진은 디코딩이 안 되므로, 진짜 사진 한 장으로 바꿔 둔다
    row = populated_store.conn.execute(
        "SELECT path FROM media WHERE entry_uid = 'reports:1000' AND idx = 0"
    ).fetchone()
    Image.new("RGB", (1600, 1200), (200, 120, 90)).save(populated_store.media_dir / row["path"])

    out = tmp_path / "book"
    data = _payload(build_book(populated_store, out).output.read_text(encoding="utf-8"))
    thumbs = [
        t["image"]["thumb"] for p in data["pages"] for t in p.get("tiles", [])
        if t["image"].get("thumb")
    ]
    assert thumbs
    assert all((out / thumb).is_file() for thumb in thumbs)
    with Image.open(out / thumbs[0]) as small:
        assert max(small.size) <= 480


def test_book_without_thumbnails(populated_store: Storage, tmp_path: Path):
    out = tmp_path / "book"
    build_book(populated_store, out, thumbnails=False)
    assert not (out / "thumbs").exists()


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


# ----------------------------------------------------------------------
# 긴 글은 잘리지 않고 다음 쪽으로
# ----------------------------------------------------------------------

LONG_NOTE = "오늘은 아이들과 숲으로 산책을 다녀왔습니다. " * 60


def test_long_note_flows_onto_extra_pages(populated_store: Storage, tmp_path: Path):
    """글 타일에 안 들어가는 글은 스크롤이 아니라 '이어지는 쪽'으로 넘어간다."""
    populated_store.conn.execute(
        "UPDATE entries SET content = ? WHERE uid = 'reports:1000'", (LONG_NOTE,)
    )
    populated_store.conn.commit()

    data = _payload(
        build_book(populated_store, tmp_path / "book").output.read_text(encoding="utf-8")
    )
    entry = [p for p in data["pages"] if p.get("uid") == "reports:1000"]
    joined = " ".join(p.get("text", "") for p in entry)

    from kidscraw.models import clean_text

    assert len([p for p in entry if p.get("continued")]) >= 1
    # 쪽이 갈리는 자리의 공백만 다를 뿐, 글자는 하나도 사라지지 않아야 한다
    assert _words(joined) == _words(clean_text(LONG_NOTE))


def _words(text: str) -> list[str]:
    return text.split()


def test_note_chunks_fit_their_tile(populated_store: Storage, tmp_path: Path):
    from kidscraw.book import split_note
    from kidscraw.layouts import FULL_PAGE_CHARS_PER_LINE, FULL_PAGE_LINES, Box, text_capacity

    box = Box(0.0, 0.6, 1.0, 0.4)
    chunks = split_note(LONG_NOTE, box, has_title=True, has_details=True)

    chars, lines = text_capacity(box)
    assert len(chunks[0]) <= chars * lines
    for chunk in chunks[1:]:
        assert len(chunk) <= FULL_PAGE_CHARS_PER_LINE * FULL_PAGE_LINES


def test_long_note_continues_beside_the_next_photos(populated_store: Storage, tmp_path: Path):
    """사진이 여러 쪽이면, 넘친 글은 다음 사진 쪽의 글 칸으로 이어진다."""
    populated_store.conn.execute(
        "UPDATE entries SET content = ? WHERE uid = 'reports:1000'", (LONG_NOTE,)
    )
    for idx in range(2, 9):
        populated_store.conn.execute(
            "INSERT INTO media (entry_uid, idx, media_type, source_url, path, sha256, status,"
            " width, height, updated_at) SELECT entry_uid, ?, media_type, source_url, path,"
            " sha256 || ?, status, 4, 3, updated_at FROM media"
            " WHERE entry_uid = 'reports:1000' AND idx = 0",
            (idx, str(idx)),
        )
    populated_store.conn.commit()
    data = _payload(
        build_book(populated_store, tmp_path / "book").output.read_text(encoding="utf-8")
    )
    entry = [p for p in data["pages"] if p.get("uid") == "reports:1000"]
    assert entry[1]["tiles"] and entry[1].get("continued") and entry[1]["text"]


def test_short_note_stays_on_one_page(populated_store: Storage, tmp_path: Path):
    data = _payload(
        build_book(populated_store, tmp_path / "book").output.read_text(encoding="utf-8")
    )
    assert not [p for p in data["pages"] if p.get("continued")]


def test_fit_text_keeps_paragraphs(populated_store: Storage):
    from kidscraw.book import fit_text

    head, rest = fit_text("첫 줄\n둘째 줄\n셋째 줄", 20, 2)
    assert head == "첫 줄\n둘째 줄"
    assert rest == "셋째 줄"


def test_fit_text_handles_empty_and_tiny_boxes():
    from kidscraw.book import fit_text

    assert fit_text("", 20, 3) == ("", "")
    assert fit_text("가나다", 20, 0) == ("", "가나다")


def test_text_breaks_at_a_sentence_not_mid_word():
    """쪽이 넘어가는 자리가 낱말 한가운데면 읽기 나쁘다."""
    from kidscraw.book import fit_text

    text = "오늘은 숲으로 산책을 다녀왔습니다. 도토리를 주웠어요. 낙엽도 밟았습니다."
    head, rest = fit_text(text, 20, 1)

    assert head.endswith("."), f"문장 끝이 아닌 곳에서 끊겼습니다: {head!r}"
    assert rest.startswith("도토리")
    assert _words(head) + _words(rest) == _words(text)


# ----------------------------------------------------------------------
# 실제 책에서 나온 문제들
# ----------------------------------------------------------------------


def test_sizes_are_measured_from_the_file_not_trusted_from_the_db(
    populated_store: Storage, tmp_path: Path
):
    """예전 버전이 회전 표시를 무시하고 적은 크기 때문에, 세로 사진에 가로 칸이 잡히던 문제."""
    from PIL import Image

    from kidscraw.layouts import BOARD_ASPECT

    row = populated_store.conn.execute(
        "SELECT path FROM media WHERE entry_uid = 'reports:1000' AND idx = 0"
    ).fetchone()
    # 픽셀은 가로(400x300)로 눕혀 저장하고 '90도 돌려 보여 줘'(방향 6)를 붙인 폰 사진
    picture = Image.new("RGB", (400, 300), (200, 100, 80))
    exif = picture.getexif()
    exif[0x0112] = 6
    picture.save(populated_store.media_dir / row["path"], format="JPEG", exif=exif)
    # DB 에는 눕힌 크기가 잘못 적혀 있다
    _set_size(populated_store, "reports:1000", 0, 400, 300)

    data = _payload(
        build_book(populated_store, tmp_path / "book").output.read_text(encoding="utf-8")
    )
    first = next(p for p in data["pages"] if p.get("uid") == "reports:1000")
    box = first["tiles"][0]["box"]
    assert box["w"] * BOARD_ASPECT / box["h"] == pytest.approx(300 / 400, rel=1e-3)


def test_the_same_note_is_printed_once(populated_store: Storage, tmp_path: Path):
    """키즈노트에서 같은 글이 번호만 달리 두 번 넘어와도 책에는 한 번만."""
    from kidscraw.models import normalize_entry

    message = "선생님, 안녕하세요? 유담이가 토요일에 장염 진단을 받았어요. 오늘은 가정에서 지켜보려합니다."
    for entry_id in (7001, 7002):
        populated_store.upsert_entry(
            normalize_entry(
                "reports", "777",
                {"id": entry_id, "date_written": "2025-03-04", "content": message,
                 "author": {"name": "유담 엄마"}},
            )
        )
    populated_store.conn.commit()

    result = build_book(populated_store, tmp_path / "book")
    data = _payload(result.output.read_text(encoding="utf-8"))
    notes = [p for p in data["pages"] if (p.get("text") or "").startswith("선생님, 안녕하세요?")]
    assert len(notes) == 1
    assert result.duplicates == 1


def test_same_words_with_new_photos_are_kept(populated_store: Storage, tmp_path: Path):
    """글이 같아도 새 사진이 있으면 다른 날의 기록이다."""
    populated_store.conn.execute(
        "UPDATE entries SET content = ? WHERE uid IN ('reports:1000', 'reports:1001')",
        ("오늘도 친구들과 즐겁게 놀이했어요. 사진 함께 보내드립니다.",),
    )
    populated_store.conn.execute(
        "UPDATE entries SET date = '2024-11-21' WHERE uid = 'reports:1001'"
    )
    populated_store.conn.commit()
    result = build_book(populated_store, tmp_path / "book")
    assert result.duplicates == 0
    assert result.entries == 5


def test_byline_does_not_call_parents_teacher():
    from kidscraw.book import byline

    assert byline("김민지") == "김민지 선생님"
    assert byline("채유담 엄마") == "채유담 엄마"
    assert byline("보늬1.2반 교사") == "보늬1.2반 교사"
    assert byline("박선생님") == "박선생님"
    assert byline("") == ""


def test_book_ships_its_own_font(populated_store: Storage, tmp_path: Path):
    """PC 에 Pretendard 가 없어도 같은 글꼴로 보이게 책 폴더에 넣어 둔다."""
    out = tmp_path / "book"
    build_book(populated_store, out)
    assert (out / "fonts" / "Pretendard-Regular.ttf").stat().st_size > 1_000_000
    assert (out / "fonts" / "Pretendard-Bold.ttf").is_file()
    assert (out / "fonts" / "LICENSE-Pretendard.txt").is_file()
    assert 'url("fonts/Pretendard-Regular.ttf")' in (out / "book.css").read_text(encoding="utf-8")


def test_book_reports_the_characters_it_dropped(populated_store: Storage, tmp_path: Path):
    populated_store.conn.execute(
        "UPDATE entries SET content = ? WHERE uid = 'reports:1000'",
        ("소꿉놀이를 즐기기도 했습니다. 즐거운 하루",),
    )
    populated_store.conn.commit()
    result = build_book(populated_store, tmp_path / "book")
    html = result.output.read_text(encoding="utf-8")
    assert "" not in html
    assert result.dropped_chars == {"": 2}
