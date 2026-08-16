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

from kidscraw.layouts import (
    COLUMNS,
    FULL_PAGE_CHARS_PER_LINE,
    FULL_PAGE_LINES,
    ROWS,
    TEXT_ONLY,
    Template,
    distribute,
    plan_entry,
    text_box,
)
from kidscraw.models import clean_text, report_details
from kidscraw.photos import keep as keep_photo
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
    videos: int = 0
    left_out: int = 0          # 등급 때문에 빼 둔 사진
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
    child_name: str = "",
    center_name: str = "",
    videos: bool = True,
    grades: str = "",
    best_only: bool = False,
    subject_only: bool = False,
) -> BuildResult:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    children = {c.id: c for c in store.get_children()}
    kinds = kinds or ["reports", "albums"]

    pages: list[dict[str, Any]] = []
    toc: list[dict[str, Any]] = []
    result = BuildResult(output=out_dir / "index.html")

    subject = children.get(child_id) if child_id else next(iter(children.values()), None)
    # 설정에 적어 둔 값이 있으면 그것을 쓴다. 아이 정보에 어린이집 이름이
    # 없는 계정이 있어서, 표지가 허전해지지 않도록 직접 넣을 수 있게 했다.
    name = child_name or (subject.name if subject else "") or "우리 아이"
    center = center_name or (subject.center_name if subject else "")
    book_title = title or f"{name}의 알림장"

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
            "center": center or _class_from_entries(rows),
        }
    )

    current_year = ""
    for row in rows:
        entry_pages = _entry_pages(
            store,
            row,
            media_root,
            photos_per_page,
            result,
            videos=videos,
            grades=grades,
            best_only=best_only,
            subject_only=subject_only,
        )
        if not entry_pages:
            continue

        year = (row["date"] or "")[:4]
        if year and year != current_year:
            current_year = year
            pages.append({"type": "chapter", "year": year, "title": f"{year}년"})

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
                "preview": (entry_pages[0].get("text") or "")[:60],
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
    *,
    videos: bool = True,
    grades: str = "",
    best_only: bool = False,
    subject_only: bool = False,
) -> list[dict[str, Any]]:
    media = store.get_media(row["uid"])
    images: list[dict[str, Any]] = []
    for item in media:
        if item["media_type"] not in ("image", "video"):
            continue
        if item["media_type"] == "video" and not videos:
            continue
        # 등급을 매겨 뒀다면 고른 것만 싣는다 (매기지 않은 사진은 그대로)
        if item["media_type"] == "image" and not keep_photo(
            item, grades=grades, best_only=best_only, subject_only=subject_only
        ):
            result.left_out += 1
            continue
        if item["status"] != "done" or not item["path"]:
            result.missing_media += 1
            continue
        is_video = item["media_type"] == "video"
        images.append(
            {
                "src": f"{media_root}/{item['path']}",
                # 동영상은 크기를 모르니 가로 화면 비율로 자리를 잡는다
                "w": item["width"] or (16 if is_video else None),
                "h": item["height"] or (9 if is_video else None),
                "video": is_video,
            }
        )
        if is_video:
            result.videos += 1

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

    # 레퍼런스 포토북처럼 '쪽마다 구성이 바뀌는' 모자이크로 짠다.
    # 글은 별도 쪽이 아니라 타일 하나로 들어가므로 빈 쪽이 생기지 않는다.
    seed = abs(hash(row["uid"])) % 7
    templates = plan_entry(len(images), seed=seed)

    pages: list[dict[str, Any]] = []
    chunks: list[str] = []
    for position, (template, start, take) in enumerate(distribute(len(images), templates)):
        tiles = assign_to_slots(template, images[start : start + take])
        page: dict[str, Any] = {
            "type": "spread",
            **header,
            "template": template.name,
            "areas": template.css(),
            "tiles": tiles,
            "part": position + 1,
            "parts": len(templates),
        }
        if template.text and position == 0:
            chunks = split_note(
                text, template, has_title=bool(header["title"]), has_details=bool(details)
            )
            page["text"] = chunks[0]
            page["details"] = details
            # 검색은 잘린 조각이 아니라 글 전체를 대상으로 한다
            page["search"] = f"{row['title']} {text} {row['author']}".lower()
        pages.append(page)

    # 한 칸에 다 못 담은 글은 **잘라내지 않고** 이어지는 쪽으로 넘긴다.
    for chunk in chunks[1:]:
        pages.append(
            {
                "type": "spread",
                **header,
                "template": TEXT_ONLY.name,
                "areas": TEXT_ONLY.css(),
                "tiles": [],
                "text": chunk,
                "continued": True,
            }
        )

    for position, page in enumerate(pages, start=1):
        page["part"] = position
        page["parts"] = len(pages)

    return pages


# ----------------------------------------------------------------------
# 긴 글 나누기
# ----------------------------------------------------------------------

TITLE_LINES = 2         # 제목이 차지하는 줄 수(대략)
DETAIL_LINES = 2        # 아래 정보 줄(식사·낮잠 등)이 차지하는 줄 수


def fit_text(text: str, chars_per_line: int, lines: int) -> tuple[str, str]:
    """상자에 들어갈 만큼과 남는 만큼으로 글을 자른다.

    한글은 어디서든 줄이 바뀌므로 글자 수로 줄 수를 세도 충분히 맞는다.
    문단(줄바꿈)은 그대로 유지한다.
    """
    if not text:
        return "", ""
    if chars_per_line <= 0 or lines <= 0:
        return "", text

    budget = lines
    taken: list[str] = []
    paragraphs = text.split("\n")

    for index, paragraph in enumerate(paragraphs):
        needed = max(1, -(-len(paragraph) // chars_per_line))
        if needed <= budget:
            taken.append(paragraph)
            budget -= needed
            continue
        if budget <= 0:
            return "\n".join(taken), "\n".join(paragraphs[index:])
        cut = _nice_cut(paragraph, budget * chars_per_line)
        taken.append(paragraph[:cut].rstrip())
        rest = "\n".join([paragraph[cut:].lstrip(), *paragraphs[index + 1 :]])
        return "\n".join(taken), rest

    return "\n".join(taken), ""


def _nice_cut(paragraph: str, cut: int) -> int:
    """말이 끊기지 않도록 끊는 자리를 문장·낱말 끝으로 당긴다."""
    window_start = max(0, cut - 24)
    window = paragraph[window_start:cut]
    for mark in ("다. ", "요. ", ". ", "! ", "? ", " "):
        found = window.rfind(mark)
        if found != -1:
            return window_start + found + len(mark)
    return cut


def split_note(
    text: str, template: Template, *, has_title: bool = False, has_details: bool = False
) -> list[str]:
    """글을 [첫 쪽 글 타일, 이어지는 전면 쪽들] 로 나눈다."""
    chars, lines = text_box(template)
    reserve = (TITLE_LINES if has_title else 0) + (DETAIL_LINES if has_details else 0)
    head, rest = fit_text(text, chars, max(1, lines - reserve))

    chunks = [head]
    while rest:
        piece, rest = fit_text(rest, FULL_PAGE_CHARS_PER_LINE, FULL_PAGE_LINES)
        if not piece:            # 더 못 나누면 남은 것을 통째로 (무한루프 방지)
            chunks.append(rest)
            break
        chunks.append(piece)
    return chunks


PAGE_ASPECT = 4 / 3        # 레퍼런스 포토북과 같은 가로 단면


def assign_to_slots(
    template: Template, images: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """사진을 '비율이 가장 비슷한 칸'에 넣는다.

    세로 사진을 가로로 긴 칸에 넣으면 위아래가 크게 잘린다. 칸마다 비율을
    미리 재 두고, 세로 사진은 세로로 긴 칸에 가도록 짝을 지어 준다.
    """
    slots = list(template.slots)[: len(images)]
    if not slots:
        return []

    slot_shapes = []
    for slot in slots:
        _, _, colspan, rowspan = template.rect(slot)
        width = colspan / COLUMNS * PAGE_ASPECT
        height = rowspan / ROWS
        slot_shapes.append((slot, width / height if height else 1.0))

    remaining = list(enumerate(images))
    tiles: list[dict[str, Any]] = []

    # 칸을 세로로 긴 것부터 채우면서, 남은 사진 중 가장 어울리는 것을 고른다
    for slot, slot_ratio in sorted(slot_shapes, key=lambda s: s[1]):
        if not remaining:
            break
        best = min(
            remaining,
            key=lambda pair: abs(_ratio_of(pair[1]) - slot_ratio),
        )
        remaining.remove(best)
        tiles.append({"slot": slot, "image": best[1], "order": best[0]})

    tiles.sort(key=lambda tile: tile["order"])
    return [{"slot": t["slot"], "image": t["image"]} for t in tiles]


def _ratio_of(image: dict[str, Any]) -> float:
    width, height = image.get("w"), image.get("h")
    if isinstance(width, int) and isinstance(height, int) and height:
        return width / height
    return 1.4      # 모르면 흔한 가로 사진으로 본다


def _spreads(page_count: int) -> list[list[int]]:
    """가로 단면 책이라 한 번에 한 쪽씩 본다."""
    return [[i] for i in range(page_count)]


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


def _class_from_entries(rows: list[Any]) -> str:
    """아이 정보에 없는 어린이집·반 이름을 알림장에서 주워 온다."""
    names = [row["class_name"] for row in rows if row["class_name"]]
    if not names:
        return ""
    # 여러 반을 거쳤으면 처음과 마지막을 함께 보여 준다
    first, last = names[0], names[-1]
    return first if first == last else f"{first} → {last}"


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


# ----------------------------------------------------------------------
# 기간별로 나누기
# ----------------------------------------------------------------------

SEMESTER_LABELS = {1: "1학기", 2: "2학기"}


def period_of(date: str, split: str) -> tuple[str, str] | None:
    """날짜가 어느 묶음에 속하는지. (키, 사람이 읽을 이름)

    학기는 한국 어린이집 기준으로 3~8월을 1학기, 9~2월을 2학기로 본다.
    2학기는 해를 넘기므로 시작 연도를 키로 쓴다.
    """
    if not date or len(date) < 7:
        return None
    year, month = int(date[:4]), int(date[5:7])

    if split == "year":
        return f"{year}", f"{year}년"
    if split == "month":
        return f"{year}-{month:02d}", f"{year}년 {month}월"
    if split == "semester":
        if 3 <= month <= 8:
            return f"{year}-1", f"{year}년 1학기"
        start = year if month >= 9 else year - 1
        return f"{start}-2", f"{start}년 2학기"
    raise ValueError(f"모르는 나누기 단위: {split}")


def period_bounds(key: str, split: str) -> tuple[str, str]:
    """묶음 키를 (시작일, 끝일) 로."""
    if split == "year":
        return f"{key}-01-01", f"{key}-12-31"
    if split == "month":
        year, month = key.split("-")
        last = _last_day(int(year), int(month))
        return f"{key}-01", f"{key}-{last:02d}"
    if split == "semester":
        year, half = key.split("-")
        year = int(year)
        if half == "1":
            return f"{year}-03-01", f"{year}-08-31"
        return f"{year}-09-01", f"{year + 1}-02-{_last_day(year + 1, 2):02d}"
    raise ValueError(f"모르는 나누기 단위: {split}")


def _last_day(year: int, month: int) -> int:
    import calendar

    return calendar.monthrange(year, month)[1]


def list_periods(
    store: Storage,
    split: str,
    *,
    child_id: str | None = None,
    kinds: list[str] | None = None,
) -> list[dict[str, Any]]:
    """모아 둔 기록을 기간별로 묶어 목록을 만든다."""
    buckets: dict[str, dict[str, Any]] = {}
    for row in store.iter_entries(
        child_id=child_id, kinds=kinds or ["reports", "albums"], ascending=True
    ):
        found = period_of(row["date"], split)
        if not found:
            continue
        key, label = found
        bucket = buckets.setdefault(
            key, {"key": key, "label": label, "entries": 0, "first": row["date"], "last": row["date"]}
        )
        bucket["entries"] += 1
        bucket["last"] = row["date"]
    return [buckets[key] for key in sorted(buckets)]
