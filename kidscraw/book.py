"""수집한 알림장을 '책'으로 조판해서 정적 HTML로 내보낸다.

조판 규칙
  * 표지 1장 → 그 뒤로는 두 쪽씩 펼침면(spread).
  * 한 항목(알림장/앨범)은 왼쪽 사진면 + 오른쪽 글면이 같은 펼침면에 오도록
    필요하면 빈 쪽을 끼워 넣는다.
  * 사진이 많으면 사진면을 여러 장으로 나눈다.
  * 연도가 바뀌면 속표지를 한 장 넣는다.

결과물은 data/book/index.html 하나로 열린다 (서버 없이 더블클릭 가능).
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kidscraw.models import clean_text, report_details
from kidscraw.storage import Storage

ASSETS_DIR = Path(__file__).parent / "assets"

KIND_LABEL = {"reports": "알림장", "albums": "앨범", "notices": "공지"}
MONTH_LABEL = [
    "",
    "1월",
    "2월",
    "3월",
    "4월",
    "5월",
    "6월",
    "7월",
    "8월",
    "9월",
    "10월",
    "11월",
    "12월",
]
WEEKDAYS = ["월", "화", "수", "목", "금", "토", "일"]


@dataclass
class BuildResult:
    output: Path
    pages: int = 0
    entries: int = 0
    photos: int = 0
    missing_media: int = 0
    warnings: list[str] = field(default_factory=list)


def build_book(
    store: Storage,
    out_dir: Path,
    *,
    child_id: str | None = None,
    kinds: list[str] | None = None,
    since: str | None = None,
    until: str | None = None,
    photos_per_page: int = 4,
    title: str = "",
) -> BuildResult:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    children = {c.id: c for c in store.get_children()}
    kinds = kinds or ["reports", "albums"]

    pages: list[dict[str, Any]] = []
    toc: list[dict[str, Any]] = []
    result = BuildResult(output=out_dir / "index.html")

    subject = children.get(child_id) if child_id else next(iter(children.values()), None)
    child_name = subject.name if subject else "우리 아이"
    book_title = title or f"{child_name}의 알림장"

    media_root = _relative_media_root(out_dir, store.media_dir)

    rows = list(
        store.iter_entries(
            child_id=child_id, kinds=kinds, since=since, until=until, ascending=True
        )
    )

    pages.append(
        {
            "type": "cover",
            "title": book_title,
            "subtitle": _cover_subtitle(rows),
            "center": subject.center_name if subject else "",
        }
    )

    current_year = ""
    for row in rows:
        entry_pages = _entry_pages(store, row, media_root, photos_per_page, result)
        if not entry_pages:
            continue

        year = (row["date"] or "")[:4]
        if year and year != current_year:
            current_year = year
            _pad_to_left_page(pages)
            pages.append({"type": "chapter", "year": year, "title": f"{year}년"})
            # 속표지 다음 쪽은 비워서 다음 항목이 왼쪽에서 시작하게 한다
            pages.append({"type": "blank"})

        _pad_to_left_page(pages)
        start_index = len(pages)
        pages.extend(entry_pages)

        result.entries += 1
        toc.append(
            {
                "page": start_index,
                "uid": row["uid"],
                "date": row["date"],
                "year": year,
                "month": (row["date"] or "")[5:7],
                "kind": row["kind"],
                "label": _entry_label(row),
                "preview": (entry_pages[-1].get("text") or "")[:60],
            }
        )

    for index, page in enumerate(pages):
        page["n"] = index

    result.pages = len(pages)

    data = {
        "title": book_title,
        "childName": child_name,
        "generatedAt": _now_iso(),
        "pages": pages,
        "toc": toc,
        "spreads": _spreads(len(pages)),
        "monthLabels": MONTH_LABEL,
    }

    _write_assets(out_dir)
    _write_index(out_dir, data)
    return result


# ----------------------------------------------------------------------
# 조판
# ----------------------------------------------------------------------


def _entry_pages(
    store: Storage,
    row: Any,
    media_root: str,
    photos_per_page: int,
    result: BuildResult,
) -> list[dict[str, Any]]:
    media = store.get_media(row["uid"])
    images: list[dict[str, Any]] = []
    for item in media:
        if item["media_type"] != "image":
            continue
        if item["status"] != "done" or not item["path"]:
            result.missing_media += 1
            continue
        images.append(
            {
                "src": f"{media_root}/{item['path']}",
                "w": item["width"],
                "h": item["height"],
            }
        )

    text = clean_text(row["content"] or "")
    try:
        raw = json.loads(row["raw"] or "{}")
    except ValueError:
        raw = {}
    details = report_details(raw) if row["kind"] == "reports" else {}

    if not images and not text and not row["title"]:
        return []

    result.photos += len(images)

    header = {
        "date": row["date"],
        "dateLabel": date_label(row["date"]),
        "kind": row["kind"],
        "kindLabel": KIND_LABEL.get(row["kind"], row["kind"]),
        "uid": row["uid"],
        "title": row["title"] or "",
        "author": row["author"] or "",
        "className": row["class_name"] or "",
    }

    chunks = chunk_photos(images, photos_per_page)

    def photo_page(chunk: list[dict[str, Any]], position: int) -> dict[str, Any]:
        return {
            "type": "photo",
            **header,
            "images": chunk,
            "part": position + 1,
            "parts": len(chunks),
        }

    text_page = {
        "type": "text",
        **header,
        "text": text,
        "details": details,
        "search": f"{row['title']} {text} {row['author']}".lower(),
    }

    # 첫 펼침면은 항상 '왼쪽 사진 + 오른쪽 글'. 남은 사진은 그 뒤로 이어 붙인다.
    # 사진이 없으면 왼쪽에 여백 쪽을 둬서 펼침면 균형을 맞춘다.
    first = photo_page(chunks[0], 0) if chunks else {"type": "quiet", **header}
    pages: list[dict[str, Any]] = [first, text_page]
    pages.extend(photo_page(chunk, index + 1) for index, chunk in enumerate(chunks[1:]))
    return pages


MAX_PHOTOS_PER_PAGE = 6


def chunk_photos(
    images: list[dict[str, Any]], preferred: int
) -> list[list[dict[str, Any]]]:
    """사진을 쪽 단위로 나눈다. **빈 쪽이 생기지 않는 나누기**를 고른다.

    한 항목은 '사진 쪽들 + 글 쪽 1장'으로 이뤄진다. 항목의 총 쪽수가 홀수면
    다음 항목을 왼쪽에서 시작시키기 위해 빈 쪽을 끼워야 한다. 그러니 사진
    쪽수를 홀수로 맞추면(홀수 + 글 1장 = 짝수) 빈 쪽이 아예 안 생긴다.

    예) 사진 13장, 선호 4장 → 4장씩이면 4쪽(짝수)이라 빈 쪽이 생긴다.
        5장씩 3쪽(홀수)으로 나누면 빈 쪽 없이 딱 떨어진다.
    """
    count = len(images)
    if count == 0:
        return []

    best: tuple[tuple[int, int], int] | None = None
    for per in range(1, MAX_PHOTOS_PER_PAGE + 1):
        pages = -(-count // per)  # 올림 나눗셈
        if pages % 2 == 0:
            continue
        # 선호 장수에 가깝고, 쪽수가 적은 쪽을 고른다
        score = (abs(per - preferred), pages)
        if best is None or score < best[0]:
            best = (score, per)

    per = best[1] if best else preferred
    return [images[i : i + per] for i in range(0, count, per)]


def _pad_to_left_page(pages: list[dict[str, Any]]) -> None:
    """다음 쪽이 펼침면의 왼쪽(홀수 인덱스)이 되도록 빈 쪽을 채운다."""
    if len(pages) % 2 == 0:
        pages.append({"type": "blank"})


def _spreads(page_count: int) -> list[list[int]]:
    """표지는 한 장, 그 뒤로는 두 장씩 묶는다."""
    if page_count == 0:
        return []
    spreads: list[list[int]] = [[0]]
    index = 1
    while index < page_count:
        spreads.append([i for i in (index, index + 1) if i < page_count])
        index += 2
    return spreads


# ----------------------------------------------------------------------
# 라벨
# ----------------------------------------------------------------------


def date_label(date: str) -> str:
    if not date or len(date) < 10:
        return date or "날짜 미상"
    year, month, day = date[:4], date[5:7], date[8:10]
    weekday = _weekday(date)
    suffix = f" ({weekday})" if weekday else ""
    return f"{year}년 {int(month)}월 {int(day)}일{suffix}"


def _weekday(date: str) -> str:
    from datetime import date as date_cls

    try:
        parsed = date_cls.fromisoformat(date[:10])
    except ValueError:
        return ""
    return WEEKDAYS[parsed.weekday()]


def _entry_label(row: Any) -> str:
    if row["title"]:
        return row["title"]
    text = clean_text(row["content"] or "")
    first_line = text.split("\n", 1)[0] if text else ""
    return first_line[:40] or KIND_LABEL.get(row["kind"], row["kind"])


def _cover_subtitle(rows: list[Any]) -> str:
    dates = [r["date"] for r in rows if r["date"]]
    if not dates:
        return ""
    return f"{dates[0]} — {dates[-1]}  ·  {len(rows)}편"


def _now_iso() -> str:
    from datetime import datetime

    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _relative_media_root(out_dir: Path, media_dir: Path) -> str:
    """book/ 에서 media/ 로 가는 상대경로. file:// 로 열어도 사진이 보이게."""
    import os

    try:
        rel = os.path.relpath(media_dir.resolve(), out_dir.resolve())
    except ValueError:  # 윈도우에서 드라이브가 다른 경우
        return media_dir.resolve().as_uri()
    return rel.replace("\\", "/")


# ----------------------------------------------------------------------
# 출력
# ----------------------------------------------------------------------


def _write_assets(out_dir: Path) -> None:
    for name in ("book.css", "book.js"):
        source = ASSETS_DIR / name
        if source.is_file():
            shutil.copyfile(source, out_dir / name)


def _write_index(out_dir: Path, data: dict[str, Any]) -> None:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    # </script> 가 데이터 안에 있으면 태그가 깨지므로 escape
    payload = payload.replace("</", "<\\/")
    html = INDEX_TEMPLATE.replace("__TITLE__", _escape(data["title"])).replace(
        "__DATA__", payload
    )
    (out_dir / "index.html").write_text(html, encoding="utf-8")


def _escape(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


INDEX_TEMPLATE = """<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>__TITLE__</title>
<link rel="stylesheet" href="book.css">
</head>
<body>
<div id="app" class="app">
  <header class="topbar">
    <button class="icon-btn" id="btn-toc" aria-label="목차" title="목차 (t)">
      <span class="bars"></span>
    </button>
    <h1 class="book-title">__TITLE__</h1>
    <div class="topbar-right">
      <label class="search">
        <input id="search-input" type="search" placeholder="본문 검색" autocomplete="off">
      </label>
      <button class="icon-btn" id="btn-print" aria-label="인쇄 / PDF" title="인쇄 (p)">인쇄</button>
    </div>
  </header>

  <aside class="toc" id="toc" hidden>
    <div class="toc-head">
      <strong>목차</strong>
      <button class="icon-btn" id="btn-toc-close" aria-label="닫기">✕</button>
    </div>
    <div class="toc-body" id="toc-body"></div>
  </aside>

  <main class="stage" id="stage">
    <button class="nav prev" id="btn-prev" aria-label="이전 장">‹</button>
    <div class="book" id="book"></div>
    <button class="nav next" id="btn-next" aria-label="다음 장">›</button>
  </main>

  <footer class="bottombar">
    <input type="range" id="slider" min="0" value="0" step="1" aria-label="쪽 이동">
    <span class="pageno" id="pageno"></span>
  </footer>
</div>

<div class="lightbox" id="lightbox" hidden>
  <button class="lightbox-close" id="lightbox-close" aria-label="닫기">✕</button>
  <img id="lightbox-img" alt="">
</div>

<script type="application/json" id="kidscraw-data">__DATA__</script>
<script src="book.js"></script>
</body>
</html>
"""
