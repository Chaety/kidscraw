"""수집한 알림장을 인쇄용 PDF 포토북으로 내보낸다.

브라우저 없이 reportlab 으로 직접 조판한다. 한 항목당 한 쪽을 기본으로 하고,
사진이 많거나 글이 길면 다음 쪽으로 이어진다.
"""

from __future__ import annotations

import functools
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from kidscraw.book import KIND_LABEL, assign_to_slots, date_label, split_note
from kidscraw.layouts import COLUMNS, ROWS, Template, distribute, plan_entry
from kidscraw.models import clean_text, report_details
from kidscraw.photos import keep as keep_photo
from kidscraw.storage import Storage

Reporter = Callable[[str], None]


class PdfError(Exception):
    pass


# 한글이 나오는 폰트를 순서대로 찾는다. (경로, ttc 안의 몇 번째 폰트인지)
FONT_CANDIDATES: tuple[tuple[str, int | None], ...] = (
    ("/usr/share/fonts/truetype/nanum/NanumGothic.ttf", None),
    ("/usr/share/fonts/truetype/nanum/NanumBarunGothic.ttf", None),
    ("/usr/share/fonts/truetype/noto/NotoSansKR-Regular.ttf", None),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 1),
    ("/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc", 1),
    ("/System/Library/Fonts/AppleSDGothicNeo.ttc", 0),
    ("/Library/Fonts/AppleGothic.ttf", None),
    ("/System/Library/Fonts/Supplemental/AppleGothic.ttf", None),
    ("C:/Windows/Fonts/malgun.ttf", None),
    ("C:/Windows/Fonts/NanumGothic.ttf", None),
    ("C:/Windows/Fonts/batang.ttc", 0),
    # 한글 전용 폰트가 없을 때의 최후 수단 (한중일 통합 폰트)
    ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 0),
)

# 위 목록에 없더라도 시스템 폰트 폴더에서 이런 이름을 찾아본다.
FONT_DIRS = (
    "/usr/share/fonts",
    "/usr/local/share/fonts",
    "~/.fonts",
    "~/.local/share/fonts",
    "/Library/Fonts",
    "~/Library/Fonts",
    "C:/Windows/Fonts",
)
FONT_NAME_HINTS = (
    "nanum",
    "notosanskr",
    "notoserifkr",
    "notosanscjk",
    "malgun",
    "applesdgothic",
    "gulim",
    "dotum",
    "batang",
    "spoqa",
    "pretendard",
)

FONT_NAME = "KidsCrawKR"
FONT_NAME_BOLD = "KidsCrawKR-Bold"

BOLD_CANDIDATES: tuple[tuple[str, int | None], ...] = (
    ("/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf", None),
    ("/usr/share/fonts/truetype/noto/NotoSansKR-Bold.ttf", None),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 1),
    ("/System/Library/Fonts/AppleSDGothicNeo.ttc", 2),
    ("C:/Windows/Fonts/malgunbd.ttf", None),
)


@dataclass
class PdfResult:
    output: Path
    pages: int = 0
    entries: int = 0
    photos: int = 0
    warnings: list[str] = field(default_factory=list)


@functools.lru_cache(maxsize=1)
def _scan_font_dirs() -> tuple[tuple[str, int | None], ...]:
    """시스템 폰트 폴더에서 한글 폰트로 보이는 파일을 긁어온다."""
    found: list[tuple[str, int | None]] = []
    for base in FONT_DIRS:
        root = Path(base).expanduser()
        if not root.is_dir():
            continue
        try:
            entries = list(root.rglob("*.tt*"))
        except OSError:
            continue
        for path in entries:
            lowered = path.name.lower().replace("-", "").replace("_", "").replace(" ", "")
            if not any(hint in lowered for hint in FONT_NAME_HINTS):
                continue
            if "bold" in lowered or "italic" in lowered:
                continue
            found.append((str(path), 0 if path.suffix.lower() == ".ttc" else None))
    return tuple(found)  # lru_cache 를 위해 불변으로


def _supports_hangul(font_name: str) -> bool:
    """등록한 폰트에 한글 글리프가 실제로 있는지 확인."""
    try:
        from reportlab.pdfbase import pdfmetrics

        face = pdfmetrics.getFont(font_name).face
        mapping = getattr(face, "charToGlyph", None)
        if not mapping:
            return True  # 확인할 수 없으면 통과시킨다
        return all(ord(ch) in mapping for ch in "가알림장")
    except Exception:
        return True


def register_fonts(explicit: str | None = None) -> tuple[str, str]:
    """한글 폰트를 등록하고 (본문, 굵게) 폰트 이름을 돌려준다."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    candidates: list[tuple[str, int | None]] = []
    if explicit:
        suffix = Path(explicit).suffix.lower()
        candidates.append((explicit, 0 if suffix == ".ttc" else None))
    candidates.extend(FONT_CANDIDATES)
    candidates.extend(_scan_font_dirs())

    regular: str | None = None
    for path, index in candidates:
        if not Path(path).is_file():
            continue
        try:
            kwargs = {"subfontIndex": index} if index is not None else {}
            pdfmetrics.registerFont(TTFont(FONT_NAME, path, **kwargs))
        except Exception:
            continue
        if not _supports_hangul(FONT_NAME):
            continue
        regular = FONT_NAME
        break

    if regular is None:
        raise PdfError(
            "한글을 그릴 수 있는 폰트를 찾지 못했습니다.\n"
            "  · 우분투/데비안: sudo apt install fonts-nanum\n"
            "  · 또는 --font 로 TTF 경로를 직접 지정하세요 "
            "(예: --font ~/Downloads/NanumGothic.ttf)"
        )

    bold = regular
    for path, index in BOLD_CANDIDATES:
        if not Path(path).is_file():
            continue
        try:
            kwargs = {"subfontIndex": index} if index is not None else {}
            pdfmetrics.registerFont(TTFont(FONT_NAME_BOLD, path, **kwargs))
        except Exception:
            continue
        bold = FONT_NAME_BOLD
        break

    # <b> 태그가 실제로 굵게 나오도록 가족 관계를 등록한다.
    pdfmetrics.registerFontFamily(regular, normal=regular, bold=bold, italic=regular,
                                  boldItalic=bold)
    return regular, bold


def build_pdf(
    store: Storage,
    out_path: Path,
    *,
    child_id: str | None = None,
    kinds: list[str] | None = None,
    since: str | None = None,
    until: str | None = None,
    photos_per_page: int = 4,
    title: str = "",
    font_path: str | None = None,
    page_size: str = "A4",
    grades: str = "",
    best_only: bool = False,
    subject_only: bool = False,
    report: Reporter = print,
) -> PdfResult:
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, LETTER
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.pdfgen import canvas as pdfcanvas
        from reportlab.platypus import Paragraph
    except ImportError as exc:  # pragma: no cover
        raise PdfError(
            "PDF 내보내기에는 reportlab 이 필요합니다.  pip install reportlab"
        ) from exc

    regular, bold = register_fonts(font_path)
    base = {"A4": A4, "LETTER": LETTER}.get(page_size.upper(), A4)
    # 포토북은 가로로 편다. 사진이 크게 앉고 펼쳤을 때 보기 좋다.
    size = (max(base), min(base))
    page_w, page_h = size

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    children = {c.id: c for c in store.get_children()}
    subject = children.get(child_id) if child_id else next(iter(children.values()), None)
    child_name = subject.name if subject else "우리 아이"
    book_title = title or f"{child_name}의 알림장"

    rows = list(
        store.iter_entries(
            child_id=child_id,
            kinds=kinds or ["reports", "albums"],
            since=since,
            until=until,
            ascending=True,
        )
    )
    if not rows:
        raise PdfError("내보낼 알림장이 없습니다. 먼저 `kidscraw sync` 를 실행하세요.")

    result = PdfResult(output=out_path)

    margin = 13 * mm
    content_w = page_w - margin * 2

    # 레퍼런스 포토북과 같은 슬레이트 바탕. 사진이 밝게 떠 보인다.
    paper = colors.HexColor("#5c6478")
    chapter_bg = colors.HexColor("#666e83")
    cover_bg = colors.HexColor("#6f5348")
    ink = colors.HexColor("#fdfaf6")
    soft = colors.HexColor("#d9d3cb")
    rose = colors.HexColor("#c9a49c")
    cream = colors.HexColor("#f3ece4")
    accent = rose
    rule = colors.HexColor("#8d94a6")

    title_style = ParagraphStyle(
        "note-title", fontName=bold, fontSize=15, leading=21, textColor=ink, spaceAfter=5
    )
    body_style = ParagraphStyle(
        "body", fontName=regular, fontSize=9, leading=15, textColor=ink, spaceAfter=3
    )
    detail_style = ParagraphStyle(
        "detail", fontName=regular, fontSize=7.5, leading=12, textColor=soft
    )

    canvas = pdfcanvas.Canvas(str(out_path), pagesize=size)
    canvas.setTitle(book_title)
    canvas.setAuthor("kidscraw")

    def paint_background() -> None:
        canvas.setFillColor(paper)
        canvas.rect(0, 0, page_w, page_h, stroke=0, fill=1)
        canvas.setFillColor(ink)

    # 쪽 번호는 '지금 쪽을 닫기 직전'에 찍는다. 그래야 한 항목이 여러 쪽으로
    # 늘어나도 모든 쪽에 번호가 들어간다. 표지와 연도 속표지는 번호를 뺀다.
    numbered = {"value": False}

    def stamp_page_number() -> None:
        if not numbered["value"]:
            return
        canvas.setFillColor(colors.HexColor("#a2988a"))
        canvas.setFont(regular, 8)
        canvas.drawCentredString(page_w / 2, margin - 6, str(result.pages))
        canvas.setFillColor(ink)

    def new_page(number: bool = True) -> None:
        stamp_page_number()
        canvas.showPage()
        result.pages += 1
        numbered["value"] = number
        paint_background()

    # ---- 표지 -------------------------------------------------------
    canvas.setFillColor(cover_bg)
    canvas.rect(0, 0, page_w, page_h, stroke=0, fill=1)
    result.pages += 1
    inset = page_w * 0.13
    canvas.setStrokeColor(colors.Color(1, 1, 1, alpha=0.42))
    canvas.setLineWidth(0.8)
    canvas.rect(inset, page_h * 0.2, page_w - inset * 2, page_h * 0.6, stroke=1, fill=0)
    canvas.setFillColor(cream)
    canvas.setFont(bold, 34)
    canvas.drawCentredString(page_w / 2, page_h * 0.55, book_title)
    canvas.setStrokeColor(rose)
    canvas.setLineWidth(1.4)
    canvas.line(page_w / 2 - 30, page_h * 0.50, page_w / 2 + 30, page_h * 0.50)
    canvas.setFont(regular, 10.5)
    span = f"{rows[0]['date']}  —  {rows[-1]['date']}   ·   {len(rows)}편"
    canvas.drawCentredString(page_w / 2, page_h * 0.44, span)
    if subject and subject.center_name:
        canvas.drawCentredString(page_w / 2, page_h * 0.40, subject.center_name)

    current_year = ""

    for position, row in enumerate(rows, start=1):
        images = [
            {
                "path": store.media_dir / item["path"],
                "w": item["width"],
                "h": item["height"],
            }
            for item in store.get_media(row["uid"])
            if item["media_type"] == "image"
            and item["status"] == "done"
            and item["path"]
            # 등급을 매겨 뒀다면 고른 것만 (매기지 않은 사진은 그대로 싣는다)
            and keep_photo(
                item, grades=grades, best_only=best_only, subject_only=subject_only
            )
        ]
        images = [im for im in images if im["path"].is_file()]
        text = clean_text(row["content"] or "")
        if not images and not text and not row["title"]:
            continue

        result.entries += 1
        result.photos += len(images)

        year = (row["date"] or "")[:4]
        if year and year != current_year:
            current_year = year
            new_page(number=False)
            canvas.setFillColor(chapter_bg)
            canvas.rect(0, 0, page_w, page_h, stroke=0, fill=1)
            canvas.setFillColor(cream)
            canvas.setFont(bold, 64)
            canvas.drawCentredString(page_w / 2, page_h / 2 - 10, f"{year}년")
            canvas.setStrokeColor(rose)
            canvas.setLineWidth(2)
            canvas.line(page_w / 2 - 45, page_h / 2 - 34, page_w / 2 + 45, page_h / 2 - 34)

        details = report_details(_raw(row)) if row["kind"] == "reports" else {}
        seed = abs(hash(row["uid"])) % 7
        templates = plan_entry(len(images), seed=seed)

        for part, (template, start_index, take) in enumerate(
            distribute(len(images), templates)
        ):
            new_page()
            _draw_head(canvas, row, page_w, page_h, margin, bold, regular, ink, rose, soft)

            board_top = page_h - margin - 34
            board_bottom = margin + 12
            board = (margin, board_bottom, content_w, board_top - board_bottom)

            chunk = images[start_index : start_index + take]
            tiles = assign_to_slots(template, chunk)

            for tile in tiles:
                _draw_tile(canvas, template, tile["slot"], tile["image"], board)

            if template.text and part == 0:
                # 웹 뷰어와 **같은 자리에서** 글을 끊는다 (book.split_note).
                # 그래야 화면에서 본 책과 인쇄본의 쪽이 어긋나지 않는다.
                chunks = split_note(
                    text,
                    template,
                    has_title=bool(row["title"]),
                    has_details=bool(details),
                )
                pending = list(chunks[1:])
                leftover = _draw_note(
                    canvas,
                    template,
                    board,
                    title=row["title"] or "",
                    text=chunks[0],
                    details=details,
                    styles=(title_style, body_style, detail_style),
                )
                # 그래도 남으면 다음 쪽에 이어 적는다 (글이 잘리면 안 된다)
                while leftover or pending:
                    new_page()
                    _draw_head(
                        canvas, row, page_w, page_h, margin, bold, regular, ink, rose,
                        soft, label="이어서",
                    )
                    story = leftover or _note_story(
                        "", pending.pop(0), {}, (title_style, body_style, detail_style)
                    )
                    before = len(story)
                    leftover = _flow_into(canvas, story, board)
                    if leftover and len(leftover) == before:
                        break

    stamp_page_number()
    canvas.save()
    return result


def _draw_head(
    canvas, row, page_w, page_h, margin, bold, regular, ink, rose, soft, label=None
) -> None:
    """쪽 머리말: 날짜, 종류, 반. label 로 '이어서' 같은 표시를 바꿀 수 있다."""
    top = page_h - margin
    canvas.setFillColor(ink)
    canvas.setFont(bold, 16)
    canvas.drawString(margin, top - 15, date_label(row["date"]))

    label = label or KIND_LABEL.get(row["kind"], row["kind"])
    canvas.setFont(regular, 8)
    width = canvas.stringWidth(label, regular, 8)
    chip_x = margin + canvas.stringWidth(date_label(row["date"]), bold, 16) + 8
    canvas.setFillColor(rose)
    canvas.roundRect(chip_x, top - 16, width + 12, 13, 6, stroke=0, fill=1)
    canvas.setFillColor(colors_of(canvas, "#5c6478"))
    canvas.drawString(chip_x + 6, top - 12.5, label)

    meta = " · ".join(filter(None, [row["class_name"], row["author"]]))
    if meta:
        canvas.setFillColor(soft)
        canvas.setFont(regular, 8)
        canvas.drawRightString(page_w - margin, top - 12.5, meta)

    canvas.setStrokeColor(colors_of(canvas, "#8d94a6"))
    canvas.setLineWidth(0.6)
    canvas.line(margin, top - 25, page_w - margin, top - 25)
    canvas.setFillColor(ink)


def colors_of(canvas, hexcode: str):
    from reportlab.lib import colors

    return colors.HexColor(hexcode)


def _tile_box(
    template: Template, slot: str, board: tuple[float, float, float, float], gap: float = 6.0
) -> tuple[float, float, float, float]:
    """템플릿 칸이 쪽 위에서 차지하는 실제 사각형."""
    x, y, width, height = board
    left, top, colspan, rowspan = template.rect(slot)

    cell_w = (width - gap * (COLUMNS - 1)) / COLUMNS
    cell_h = (height - gap * (ROWS - 1)) / ROWS

    tile_x = x + left * (cell_w + gap)
    tile_w = colspan * cell_w + (colspan - 1) * gap
    tile_h = rowspan * cell_h + (rowspan - 1) * gap
    # PDF 는 아래가 원점이라 위에서부터 센 top 을 뒤집는다
    tile_y = y + height - top * (cell_h + gap) - tile_h
    return tile_x, tile_y, tile_w, tile_h


def _draw_tile(canvas, template: Template, slot: str, image: dict, board) -> None:
    """사진 한 장을 칸에 꽉 차게 그린다 (넘치는 부분은 잘라냄)."""
    x, y, width, height = _tile_box(template, slot, board)
    if width <= 1 or height <= 1:
        return
    try:
        drawable = _upright(image["path"])
    except Exception:
        return

    # 사진은 자르지 않는다. 칸 안에 원본 비율 그대로 넣고 가운데 맞춘다.
    ratio = _drawable_ratio(drawable, image)
    if ratio >= width / height:
        draw_w = width
        draw_h = width / ratio
    else:
        draw_h = height
        draw_w = height * ratio

    offset_x = x + (width - draw_w) / 2
    offset_y = y + (height - draw_h) / 2

    try:
        canvas.drawImage(
            drawable, offset_x, offset_y, width=draw_w, height=draw_h,
            preserveAspectRatio=True, anchor="c", mask="auto",
        )
    except Exception:
        pass


def _drawable_ratio(drawable: Any, image: dict) -> float:
    """그릴 이미지의 가로/세로 비율."""
    getter = getattr(drawable, "getSize", None)
    if getter is not None:
        try:
            width, height = getter()
            if height:
                return width / height
        except Exception:
            pass
    width, height = image.get("w"), image.get("h")
    if isinstance(width, int) and isinstance(height, int) and height:
        return width / height
    try:
        from PIL import Image as PILImage

        with PILImage.open(image["path"]) as img:
            from kidscraw.storage import exif_rotates_quarter_turn

            size = img.size[::-1] if exif_rotates_quarter_turn(img) else img.size
            return size[0] / size[1] if size[1] else 1.4
    except Exception:
        return 1.4


def _note_story(title: str, text: str, details: dict, styles) -> list:
    from reportlab.platypus import Paragraph

    title_style, body_style, detail_style = styles
    story = []
    if title:
        story.append(Paragraph(_xml(title), title_style))
    if text:
        story.append(Paragraph(_xml(text).replace("\n", "<br/>"), body_style))
    if details:
        joined = "   ".join(f"<b>{_xml(k)}</b> {_xml(v)}" for k, v in details.items())
        story.append(Paragraph(joined, detail_style))
    return story


def _draw_note(canvas, template: Template, board, *, title, text, details, styles) -> list:
    """선생님 글을 T 칸에 흘려 넣고, **못 담은 나머지를 돌려준다.**

    인쇄본에서 글이 잘려 사라지면 안 되므로, 남은 부분은 부르는 쪽에서
    다음 쪽에 이어 그린다.
    """
    try:
        box = _tile_box(template, "T", board)
    except KeyError:
        return []
    return _flow_into(canvas, _note_story(title, text, details, styles), box)


def _flow_into(canvas, story: list, box: tuple[float, float, float, float]) -> list:
    """상자에 넣을 수 있는 만큼 그리고 남은 것을 돌려준다."""
    x, y, width, height = box
    if width <= 8 or height <= 8:
        return list(story)

    remaining = list(story)
    cursor = y + height

    while remaining:
        available = cursor - y
        if available <= 12:
            break
        flowable = remaining[0]
        _, drawn = flowable.wrapOn(canvas, width, available)
        if drawn <= available:
            remaining.pop(0)
            flowable.drawOn(canvas, x, cursor - drawn)
            cursor -= drawn + getattr(flowable, "spaceAfter", 0)
            continue

        parts = flowable.split(width, available)
        if not parts:
            break
        head, *tail = parts
        _, head_height = head.wrapOn(canvas, width, available)
        head.drawOn(canvas, x, cursor - head_height)
        remaining[0:1] = tail
        break

    return remaining


def _flow(
    canvas: Any,
    story: list[Any],
    *,
    x: float,
    width: float,
    top: float,
    bottom: float,
    page_top: float,
    new_page: Callable[[], None],
) -> float:
    """긴 글을 쪽 경계에서 잘라가며 흘려 넣는다.

    reportlab 의 Frame.addFromList 는 한 문단이 통째로 안 들어가면 아무것도
    넣지 않고 그대로 둔다. 그러면 '새 쪽 → 또 안 들어감' 무한루프가 나므로
    split() 을 직접 호출해서 문단을 쪼갠다.
    """
    y = top
    fresh_page = False

    while story:
        available = y - bottom
        if available <= 14:
            new_page()
            y = page_top
            fresh_page = True
            continue

        flowable = story[0]
        _, height = flowable.wrapOn(canvas, width, available)

        if height <= available:
            story.pop(0)
            flowable.drawOn(canvas, x, y - height)
            y -= height + getattr(flowable, "spaceAfter", 0)
            fresh_page = False
            continue

        parts = flowable.split(width, available)
        if parts:
            head, *tail = parts
            _, head_height = head.wrapOn(canvas, width, available)
            head.drawOn(canvas, x, y - head_height)
            story[0:1] = tail
            new_page()
            y = page_top
            fresh_page = True
            continue

        if not fresh_page:
            # 쪽 위쪽에서 다시 시도
            new_page()
            y = page_top
            fresh_page = True
            continue

        # 빈 쪽에서도 안 들어가는 조각은 건너뛴다 (무한루프 방지)
        story.pop(0)

    return y


def _draw_photo_grid(
    canvas: Any,
    images: list[Path],
    x: float,
    y: float,
    width: float,
    height: float,
) -> None:
    """사진을 격자로 배치. 비율은 유지하고 셀 안에 맞춘다."""
    count = len(images)
    if count == 0:
        return
    cols = 1 if count == 1 else 2
    rows = (count + cols - 1) // cols
    gap = 5
    cell_w = (width - gap * (cols - 1)) / cols
    cell_h = (height - gap * (rows - 1)) / rows

    for index, path in enumerate(images):
        col = index % cols
        row = index // cols
        cx = x + col * (cell_w + gap)
        cy = y + height - (row + 1) * cell_h - row * gap
        try:
            canvas.drawImage(
                _upright(path),
                cx,
                cy,
                width=cell_w,
                height=cell_h,
                preserveAspectRatio=True,
                anchor="c",
                mask="auto",
            )
        except Exception:
            continue


def _upright(path: Path) -> Any:
    """EXIF 회전을 적용한 이미지를 준다.

    reportlab 은 EXIF Orientation 을 보지 않고 픽셀을 그대로 그린다. 폰으로 찍은
    세로 사진은 픽셀이 가로로 저장돼 있어서, 그냥 그리면 눕혀서 나온다.
    회전이 필요한 사진만 PIL 로 돌려서 넘기고, 나머지는 경로를 그대로 준다
    (파일 경로를 주면 reportlab 이 더 빠르게 처리한다).
    """
    try:
        from PIL import Image, ImageOps
        from reportlab.lib.utils import ImageReader
    except ImportError:
        return str(path)

    try:
        with Image.open(path) as img:
            from kidscraw.storage import exif_rotates_quarter_turn

            needs_rotation = exif_rotates_quarter_turn(img)
            if not needs_rotation:
                return str(path)
            upright = ImageOps.exif_transpose(img)
            if upright.mode not in ("RGB", "L"):
                upright = upright.convert("RGB")
            return ImageReader(upright)
    except Exception:
        return str(path)


def _xml(value: str) -> str:
    return (
        (value or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _raw(row: Any) -> dict[str, Any]:
    try:
        return json.loads(row["raw"] or "{}")
    except (ValueError, TypeError):
        return {}
