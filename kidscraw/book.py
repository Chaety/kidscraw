"""수집한 알림장을 '책'으로 조판해서 정적 HTML로 내보낸다.

조판 규칙
  * 표지(대표 사진 한 장) → 연도 속표지(그해 사진 콜라주) → 하루치씩.
  * 하루치는 사진 비율에 맞춰 짠 쪽(layouts.layout_page)에 사진과 선생님 글이
    함께 앉는다. 사진이 많으면 쪽을 고르게 나누고, 글이 길면 다음 쪽 글 칸으로
    이어진다. 사진도 글도 자르지 않는다.
  * 쪽 계획(plan_book)은 웹 뷰어와 PDF 가 **같이** 쓴다. 그래서 화면에서 본 책과
    인쇄본의 쪽 구성이 같다.

결과물은 data/book/index.html 하나로 열린다 (서버 없이 더블클릭 가능).
"""

from __future__ import annotations

import json
import shutil
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from kidscraw.layouts import (
    DETAIL_LINES,
    FULL_BOX,
    FULL_PAGE_CHARS_PER_LINE,
    FULL_PAGE_LINES,
    TITLE_LINES,
    Box,
    layout_page,
    ratio_of,
    split_counts,
    text_capacity,
)
from kidscraw.models import clean_text, report_details, strip_unprintable, unprintable_chars
from kidscraw.photos import keep as keep_photo
from kidscraw.storage import Storage, image_size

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

# 책 색 구성. 웹 뷰어(book.css 의 data-theme)와 PDF 가 같은 이름을 쓴다.
THEMES = {
    "slate": {"label": "슬레이트", "paper": "#5c6478", "chapter": "#666e83", "cover": "#6f5348",
              "ink": "#fdfaf6", "soft": "#d9d3cb", "accent": "#e2bdb4", "rule": "#8d94a6",
              "chip_ink": "#4a5163"},
    "linen": {"label": "리넨", "paper": "#f6f1e9", "chapter": "#ece4d7", "cover": "#e9dfcf",
              "ink": "#3b332c", "soft": "#7a6e62", "accent": "#b5776a", "rule": "#d8cdbd",
              "chip_ink": "#ffffff"},
    "white": {"label": "화이트", "paper": "#ffffff", "chapter": "#f4f4f2", "cover": "#f4f4f2",
              "ink": "#222222", "soft": "#6b6b6b", "accent": "#3d7a6e", "rule": "#e3e3e0",
              "chip_ink": "#ffffff"},
    "night": {"label": "나이트", "paper": "#1f2124", "chapter": "#26292d", "cover": "#17181a",
              "ink": "#f1ede6", "soft": "#a8a39b", "accent": "#d8b26e", "rule": "#3a3d42",
              "chip_ink": "#1f2124"},
}
DEFAULT_THEME = "linen"


@dataclass
class BuildResult:
    output: Path
    pages: int = 0
    entries: int = 0
    photos: int = 0
    videos: int = 0
    left_out: int = 0          # 등급 때문에 빼 둔 사진
    missing_media: int = 0
    duplicates: int = 0        # 같은 글이 또 있어 한 번만 실은 것
    # 어떤 글꼴로도 못 그려서 뺀 글자 {글자: 개수}
    dropped_chars: Counter = field(default_factory=Counter)
    warnings: list[str] = field(default_factory=list)


@dataclass
class BookPlan:
    """웹 뷰어와 PDF 가 함께 쓰는 쪽 계획."""

    title: str
    pages: list[dict[str, Any]]
    toc: list[dict[str, Any]]
    result: BuildResult
    child_name: str = ""
    center: str = ""


def plan_book(
    store: Storage,
    *,
    child_id: str | None = None,
    kinds: list[str] | None = None,
    since: str | None = None,
    until: str | None = None,
    title: str = "",
    child_name: str = "",
    center_name: str = "",
    videos: bool = True,
    grades: str = "",
    best_only: bool = False,
    subject_only: bool = False,
    output: Path | None = None,
) -> BookPlan:
    """표지부터 마지막 쪽까지 무엇을 어디에 앉힐지 정한다.

    사진은 {"path": 파일 경로, "rel": media 폴더 기준 경로, "w", "h", "video", ...}
    로 들어가고, 쪽마다 판 위의 자리(box, 0~1 비율)가 붙는다.
    """
    children = {c.id: c for c in store.get_children()}
    kinds = kinds or ["reports", "albums"]
    result = BuildResult(output=output or Path("."))

    subject = children.get(child_id) if child_id else next(iter(children.values()), None)
    # 설정에 적어 둔 값이 있으면 그것을 쓴다. 아이 정보에 어린이집 이름이
    # 없는 계정이 있어서, 표지가 허전해지지 않도록 직접 넣을 수 있게 했다.
    name = child_name or (subject.name if subject else "") or "우리 아이"
    center = center_name or (subject.center_name if subject else "")
    book_title = title or f"{name}의 알림장"

    rows = list(
        store.iter_entries(
            child_id=child_id, kinds=kinds, since=since, until=until, ascending=True
        )
    )

    # 1) 항목마다 쪽을 짠다. 연도 속표지와 표지는 사진을 다 모은 뒤에 고른다.
    pages: list[dict[str, Any]] = []
    toc: list[dict[str, Any]] = []
    years: dict[str, dict[str, Any]] = {}
    all_images: list[dict[str, Any]] = []
    current_year = ""

    seen_notes: dict[str, list[tuple[str, set[str]]]] = {}
    for row in rows:
        images = _entry_images(
            store, row, result, videos=videos, grades=grades,
            best_only=best_only, subject_only=subject_only,
        )
        if _is_repeat(row, images, seen_notes):
            result.duplicates += 1
            continue
        for field_name in ("content", "title"):
            result.dropped_chars.update(unprintable_chars(row[field_name] or ""))
        entry_pages = _entry_pages(row, images, flip=result.entries % 2 == 1)
        if not entry_pages:
            continue

        year = (row["date"] or "")[:4]
        if year and year != current_year:
            current_year = year
            chapter = {"type": "chapter", "year": year, "title": f"{year}년"}
            years[year] = {"page": chapter, "images": [], "entries": 0}
            pages.append(chapter)
        if year in years:
            years[year]["entries"] += 1
            years[year]["images"].extend(images)
        all_images.extend(images)

        start_index = len(pages)
        pages.extend(entry_pages)
        result.entries += 1
        # '사진' 수에는 동영상도 함께 센다 (쪽에 앉는 칸 수)
        result.photos += len(images)
        result.videos += sum(1 for im in images if im["video"])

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

    # 2) 연도 속표지: 그해 대표 사진 몇 장으로 콜라주
    for year, info in years.items():
        stills = [im for im in info["images"] if not im["video"]]
        picks = pick_highlights(stills, 5)
        page = info["page"]
        page["stats"] = f"알림장·앨범 {info['entries']}편 · 사진 {len(stills)}장"
        layout = layout_page(
            [ratio_of(im["w"], im["h"]) for im in picks],
            text="가" * 90,
        )
        page["tiles"] = [
            {"box": box.as_dict(), "image": im} for box, im in zip(layout.photos, picks)
        ]
        page["textBox"] = (layout.text or FULL_BOX).as_dict()

    # 3) 표지: 대표 사진 한 장
    stills = [im for im in all_images if not im["video"]]
    cover_pick = pick_highlights(stills, 1, prefer_landscape=True)
    cover: dict[str, Any] = {
        "type": "cover",
        "title": book_title,
        "subtitle": _cover_subtitle(rows),
        "center": center or _class_from_entries(rows),
        "tiles": [],
    }
    if cover_pick:
        layout = layout_page(
            [ratio_of(cover_pick[0]["w"], cover_pick[0]["h"])], text="가" * 160
        )
        cover["tiles"] = [{"box": layout.photos[0].as_dict(), "image": cover_pick[0]}]
        cover["textBox"] = (layout.text or FULL_BOX).as_dict()
    else:
        cover["textBox"] = FULL_BOX.as_dict()
    pages.insert(0, cover)
    for item in toc:
        item["page"] += 1

    # 사진 확대 보기에서 '몇 번째 사진'인지 알 수 있게 번호를 매긴다
    for index, page in enumerate(pages):
        page["n"] = index

    result.pages = len(pages)
    return BookPlan(
        title=book_title, pages=pages, toc=toc, result=result,
        child_name=name, center=cover["center"],
    )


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
    theme: str = DEFAULT_THEME,
    thumbnails: bool = True,
    report: Callable[[str], None] | None = None,
) -> BuildResult:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    plan = plan_book(
        store,
        child_id=child_id, kinds=kinds, since=since, until=until, title=title,
        child_name=child_name, center_name=center_name, videos=videos, grades=grades,
        best_only=best_only, subject_only=subject_only, output=out_dir / "index.html",
    )
    result = plan.result

    media_root = _relative_media_root(out_dir, store.media_dir)
    thumbs = (
        _make_thumbnails(plan.pages, store.media_dir, out_dir, report=report)
        if thumbnails
        else {}
    )

    seen: set[int] = set()
    for page in plan.pages:
        for tile in page.get("tiles", []):
            image = tile["image"]
            if id(image) in seen:
                continue
            seen.add(id(image))
            rel = image.pop("rel")
            image.pop("path", None)
            for key in ("grade", "score", "pick", "subject", "sha"):
                image.pop(key, None)
            image["src"] = f"{media_root}/{rel}"
            if rel in thumbs:
                image["thumb"] = thumbs[rel]

    data = {
        "title": plan.title,
        "childName": child_name,
        "generatedAt": _now_iso(),
        "pages": plan.pages,
        "toc": plan.toc,
        "monthLabels": MONTH_LABEL,
        "theme": theme if theme in THEMES else DEFAULT_THEME,
        "themes": {key: value["label"] for key, value in THEMES.items()},
    }

    _write_assets(out_dir)
    _write_index(out_dir, data)
    return result


# ----------------------------------------------------------------------
# 조판
# ----------------------------------------------------------------------


def _entry_images(
    store: Storage,
    row: Any,
    result: BuildResult,
    *,
    videos: bool = True,
    grades: str = "",
    best_only: bool = False,
    subject_only: bool = False,
) -> list[dict[str, Any]]:
    """이 항목에 실을 사진·동영상."""
    images: list[dict[str, Any]] = []
    for item in store.get_media(row["uid"]):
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
        rel = str(item["path"]).replace("\\", "/")
        width, height = item["width"], item["height"]
        if not is_video:
            # 크기는 **책을 만들 때 파일에서 다시 잰다** (파일 머리만 읽어서 빠르다).
            # 예전 버전이 받은 사진은 폰의 회전 표시를 무시한 크기가 DB 에 적혀 있어,
            # 세로 사진에 가로로 긴 칸이 잡히고 사진이 그 안에 작게 떠 버렸다.
            measured = image_size(store.media_dir / rel)
            if measured[0] and measured[1]:
                width, height = measured
        images.append(
            {
                "rel": rel,
                "path": store.media_dir / rel,
                # 동영상은 크기를 모르니 가로 화면 비율로 자리를 잡는다
                "w": width or (16 if is_video else None),
                "h": height or (9 if is_video else None),
                "video": is_video,
                "date": row["date"],
                "sha": _get(item, "sha256"),
                "grade": _get(item, "grade"),
                "score": _get(item, "score"),
                "pick": _get(item, "pick"),
                "subject": _get(item, "subject"),
            }
        )
    return images


REPEAT_DAYS = 3          # 이 안에 같은 글이 또 나오면 같은 글로 본다
REPEAT_MIN_CHARS = 20    # '감사합니다' 같은 짧은 글은 날마다 같을 수 있어 빼고 본다


def _is_repeat(
    row: Any, images: list[dict[str, Any]], seen: dict[str, list[tuple[str, set[str]]]]
) -> bool:
    """같은 글이 책에 두 번 실리지 않게 한다.

    키즈노트에서 같은 글이 두 번 넘어오는 경우가 있다(같은 내용이 다른 번호로).
    글이 똑같고, 며칠 안이고, 새 사진도 없으면 이미 실은 것으로 본다.
    사진이 하나라도 새로 있으면 다른 글로 보고 그대로 싣는다.
    """
    key = " ".join(clean_text(row["content"] or "").split())
    if len(key) < REPEAT_MIN_CHARS:
        return False
    shas = {im["sha"] for im in images if im.get("sha")}
    date = row["date"] or ""
    for earlier_date, earlier_shas in seen.get(key, []):
        if _days_apart(date, earlier_date) <= REPEAT_DAYS and shas <= earlier_shas:
            return True
    seen.setdefault(key, []).append((date, shas))
    return False


def _days_apart(a: str, b: str) -> int:
    from datetime import date as date_cls

    try:
        return abs((date_cls.fromisoformat(a[:10]) - date_cls.fromisoformat(b[:10])).days)
    except ValueError:
        return 0 if a == b else 10_000


def _get(row: Any, key: str) -> Any:
    try:
        return row[key]
    except (IndexError, KeyError):
        return None


def _entry_pages(row: Any, images: list[dict[str, Any]], *, flip: bool = False) -> list[dict[str, Any]]:
    text = clean_text(row["content"] or "")
    try:
        raw = json.loads(row["raw"] or "{}")
    except ValueError:
        raw = {}
    details = report_details(raw) if row["kind"] == "reports" else {}

    if not images and not text and not row["title"]:
        return []

    header = {
        "date": row["date"],
        "dateLabel": date_label(row["date"]),
        "kind": row["kind"],
        "kindLabel": KIND_LABEL.get(row["kind"], row["kind"]),
        "uid": row["uid"],
        "title": strip_unprintable(row["title"] or ""),
        "author": strip_unprintable(row["author"] or ""),
        "byline": byline(strip_unprintable(row["author"] or "")),
        "className": row["class_name"] or "",
    }

    has_note = bool(text or header["title"] or details)
    reserve = (TITLE_LINES if header["title"] else 0) + (DETAIL_LINES if details else 0)
    counts = split_counts(len(images), with_text=has_note)

    pages: list[dict[str, Any]] = []
    rest = text
    start = 0
    for position, count in enumerate(counts):
        chunk = images[start : start + count]
        start += count
        first = position == 0
        want_text = (first and has_note) or bool(rest)
        layout = layout_page(
            [ratio_of(im["w"], im["h"]) for im in chunk],
            text=rest,
            reserve_lines=reserve if first else 0,
            want_text=want_text,
            # 쪽마다 글 단을 좌우로 바꿔 준다
            flip=flip != (position % 2 == 1),
        )
        page: dict[str, Any] = {
            "type": "spread",
            **header,
            "tiles": [
                {"box": box.as_dict(), "image": im} for box, im in zip(layout.photos, chunk)
            ],
        }
        if want_text and layout.text is not None:
            chars, lines = text_capacity(layout.text)
            piece, rest = fit_text(rest, chars, max(1, lines - (reserve if first else 0)))
            page["textBox"] = layout.text.as_dict()
            page["text"] = piece
            if first:
                page["details"] = details
                # 검색은 잘린 조각이 아니라 글 전체를 대상으로 한다
                page["search"] = f"{row['title']} {text} {row['author']}".lower()
            else:
                page["continued"] = True
        pages.append(page)

    # 사진 쪽을 다 쓰고도 남은 글은 **잘라내지 않고** 글만 있는 쪽으로 넘긴다.
    guard = 0
    while rest and guard < 200:
        guard += 1
        piece, rest = fit_text(rest, FULL_PAGE_CHARS_PER_LINE, FULL_PAGE_LINES)
        if not piece:            # 더 못 나누면 남은 것을 통째로 (무한루프 방지)
            piece, rest = rest, ""
        pages.append(
            {
                "type": "spread",
                **header,
                "tiles": [],
                "textBox": FULL_BOX.as_dict(),
                "text": piece,
                "continued": True,
            }
        )

    for position, page in enumerate(pages, start=1):
        page["part"] = position
        page["parts"] = len(pages)
    return pages


def pick_highlights(
    images: list[dict[str, Any]], count: int, *, prefer_landscape: bool = False
) -> list[dict[str, Any]]:
    """표지·속표지에 쓸 사진을 고른다. 고른 사진은 원래 순서(날짜순)로 돌려준다.

    등급을 매겨 뒀다면 우리 아이가 나온 A급 대표 사진부터, 아니면 기간 전체에
    고르게 퍼지도록 고른다.
    """
    if not images or count <= 0:
        return []
    order = {id(im): i for i, im in enumerate(images)}

    def landscape(im: dict[str, Any]) -> bool:
        return ratio_of(im["w"], im["h"]) >= 1.15

    graded = [im for im in images if im.get("grade")]
    if graded:
        def rank(im: dict[str, Any]) -> tuple:
            return (
                1 if im.get("subject") == 1 else 0,
                1 if im.get("grade") == "a" or im.get("grade") == "A" else 0,
                1 if im.get("pick") else 0,
                1 if (prefer_landscape and landscape(im)) else 0,
                float(im.get("score") or 0),
            )

        chosen = sorted(graded, key=rank, reverse=True)
        # 같은 날 사진만 몰리지 않게 날짜마다 한 장씩 먼저
        picked, days = [], set()
        for im in chosen:
            if im["date"] in days:
                continue
            picked.append(im)
            days.add(im["date"])
            if len(picked) == count:
                break
        for im in chosen:
            if len(picked) == count:
                break
            if im not in picked:
                picked.append(im)
        return sorted(picked, key=lambda im: order[id(im)])

    pool = [im for im in images if landscape(im)] if prefer_landscape else []
    pool = pool or images
    if count == 1:
        # 기간의 3/4 쯤 — 아이가 자란 모습이면서 너무 끝은 아닌 자리
        return [pool[min(len(pool) - 1, (len(pool) * 3) // 4)]]
    step = len(pool) / count
    picked = [pool[min(len(pool) - 1, int(step * i + step / 2))] for i in range(count)]
    unique = []
    for im in picked:
        if im not in unique:
            unique.append(im)
    return sorted(unique, key=lambda im: order[id(im)])


# ----------------------------------------------------------------------
# 긴 글 나누기
# ----------------------------------------------------------------------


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
    text: str, box: Box, *, has_title: bool = False, has_details: bool = False
) -> list[str]:
    """글을 [글 칸 하나, 이어지는 전면 쪽들] 로 나눈다."""
    chars, lines = text_capacity(box)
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


# ----------------------------------------------------------------------
# 미리보기용 작은 사진
# ----------------------------------------------------------------------

THUMB_SIZE = 480


def _make_thumbnails(
    pages: list[dict[str, Any]],
    media_dir: Path,
    out_dir: Path,
    *,
    report: Callable[[str], None] | None = None,
) -> dict[str, str]:
    """모아보기용 작은 사진을 만든다. {rel: 'thumbs/…jpg'}

    원본은 장당 수 MB 라서, 수백 장을 한 화면에 띄우면 브라우저가 버거워한다.
    한 번 만든 것은 다시 만들지 않는다. (처음 한 번은 사진 1000장에 1분쯤)
    """
    try:
        from PIL import Image, ImageOps
    except ImportError:          # pragma: no cover - pillow 는 기본 의존성
        return {}

    folder = out_dir / "thumbs"
    todo: dict[str, tuple[Path, Path]] = {}
    for page in pages:
        for tile in page.get("tiles", []):
            image = tile["image"]
            rel = image.get("rel")
            if not rel or image.get("video") or rel in todo:
                continue
            name = rel.replace("/", "_").rsplit(".", 1)[0] + ".jpg"
            todo[rel] = (media_dir / rel, folder / name)

    def stale(source: Path, target: Path) -> bool:
        try:
            return not target.is_file() or target.stat().st_mtime < source.stat().st_mtime
        except OSError:
            return True

    pending = sum(1 for source, target in todo.values() if stale(source, target))
    if report and pending > 50:
        report(f"  모아보기용 작은 사진 {pending:,}장을 만듭니다 (처음 한 번만, 잠시 걸립니다)")

    made: dict[str, str] = {}
    done = 0
    for rel, (source, target) in todo.items():
        try:
            if stale(source, target):
                done += 1
                if report and pending > 50 and done % 250 == 0:
                    report(f"    {done:,} / {pending:,}")
                folder.mkdir(parents=True, exist_ok=True)
                with Image.open(source) as img:
                    img.draft("RGB", (THUMB_SIZE, THUMB_SIZE))
                    img = ImageOps.exif_transpose(img)
                    img.thumbnail((THUMB_SIZE, THUMB_SIZE))
                    if img.mode not in ("RGB", "L"):
                        img = img.convert("RGB")
                    img.save(target, "JPEG", quality=78)
            made[rel] = f"thumbs/{target.name}"
        except Exception:
            continue
    return made


# ----------------------------------------------------------------------
# 라벨
# ----------------------------------------------------------------------


# 이미 누구인지 드러나는 이름에는 '선생님'을 붙이지 않는다
# ('채유담 엄마 선생님', '보늬반 교사 선생님' 이 되지 않게)
ROLE_WORDS = (
    "선생님", "교사", "원장", "원감", "주임", "엄마", "아빠", "어머니", "아버지", "부모",
    "보호자", "할머니", "할아버지", "이모", "고모", "삼촌",
)


def byline(author: str) -> str:
    """쪽 아래에 적을 글쓴이."""
    author = author.strip()
    if not author:
        return ""
    if any(word in author for word in ROLE_WORDS):
        return author
    return f"{author} 선생님"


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
    title = strip_unprintable(row["title"] or "").strip()
    if title:
        return title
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
    # 글꼴 (Pretendard). 크니까 이미 같은 것이 있으면 다시 복사하지 않는다.
    fonts = ASSETS_DIR / "fonts"
    if fonts.is_dir():
        target = out_dir / "fonts"
        target.mkdir(exist_ok=True)
        for source in fonts.iterdir():
            dest = target / source.name
            if not dest.is_file() or dest.stat().st_size != source.stat().st_size:
                shutil.copyfile(source, dest)


def _write_index(out_dir: Path, data: dict[str, Any]) -> None:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    # </script> 가 데이터 안에 있으면 태그가 깨지므로 escape
    payload = payload.replace("</", "<\\/")
    html = (
        INDEX_TEMPLATE.replace("__TITLE__", _escape(data["title"]))
        .replace("__THEME__", _escape(data.get("theme", DEFAULT_THEME)))
        .replace("__DATA__", payload)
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
<html lang="ko" data-theme="__THEME__">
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
      <button class="icon-btn" id="btn-overview" title="모아보기 (g)">모아보기</button>
      <button class="icon-btn" id="btn-theme" title="책 색 바꾸기 (c)">색</button>
      <button class="icon-btn wide-only" id="btn-full" title="전체 화면 (f)">전체화면</button>
      <button class="icon-btn wide-only" id="btn-print" title="인쇄 (p)">인쇄</button>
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
    <button class="nav prev" id="btn-prev" aria-label="이전 쪽">‹</button>
    <div class="book" id="book"></div>
    <button class="nav next" id="btn-next" aria-label="다음 쪽">›</button>
  </main>

  <footer class="bottombar">
    <span class="where" id="where"></span>
    <input type="range" id="slider" min="0" value="0" step="1" aria-label="쪽 이동">
    <span class="pageno" id="pageno"></span>
  </footer>
</div>

<div class="overview" id="overview" hidden>
  <div class="overview-head">
    <strong>모아보기</strong>
    <span class="overview-hint">쪽을 누르면 그 쪽으로 갑니다</span>
    <button class="icon-btn" id="overview-close" aria-label="닫기">✕</button>
  </div>
  <div class="overview-grid" id="overview-grid"></div>
</div>

<div class="reader" id="reader" hidden>
  <div class="reader-sheet">
    <button class="icon-btn reader-close" id="reader-close" aria-label="닫기">✕</button>
    <div id="reader-body"></div>
  </div>
</div>

<div class="lightbox" id="lightbox" hidden>
  <button class="lightbox-close" id="lightbox-close" aria-label="닫기">✕</button>
  <button class="lightbox-nav prev" id="lightbox-prev" aria-label="이전 사진">‹</button>
  <figure class="lightbox-figure">
    <img id="lightbox-img" alt="">
    <figcaption id="lightbox-caption"></figcaption>
  </figure>
  <button class="lightbox-nav next" id="lightbox-next" aria-label="다음 사진">›</button>
</div>

<div class="toast" id="toast" hidden></div>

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
