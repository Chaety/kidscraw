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

from kidscraw.book import KIND_LABEL, date_label
from kidscraw.models import clean_text, report_details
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
    size = {"A4": A4, "LETTER": LETTER}.get(page_size.upper(), A4)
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

    margin = 16 * mm
    content_w = page_w - margin * 2
    ink = colors.HexColor("#2f2a24")
    soft = colors.HexColor("#6d6459")
    accent = colors.HexColor("#b3714a")
    rule = colors.HexColor("#e6d3c3")
    paper = colors.HexColor("#fbf7ef")

    body_style = ParagraphStyle(
        "body",
        fontName=regular,
        fontSize=10.5,
        leading=18,
        textColor=ink,
        spaceAfter=4,
    )
    detail_style = ParagraphStyle(
        "detail", fontName=regular, fontSize=8.5, leading=13, textColor=soft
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
    paint_background()
    result.pages += 1
    canvas.setFillColor(colors.HexColor("#7a4a30"))
    canvas.rect(0, page_h * 0.30, page_w, page_h * 0.40, stroke=0, fill=1)
    canvas.setFillColor(colors.HexColor("#fdf6ec"))
    canvas.setFont(bold, 26)
    canvas.drawCentredString(page_w / 2, page_h * 0.56, book_title)
    canvas.setStrokeColor(colors.HexColor("#fdf6ec"))
    canvas.setLineWidth(0.6)
    canvas.line(page_w / 2 - 26, page_h * 0.525, page_w / 2 + 26, page_h * 0.525)
    canvas.setFont(regular, 10.5)
    span = f"{rows[0]['date']} — {rows[-1]['date']}  ·  {len(rows)}편"
    canvas.drawCentredString(page_w / 2, page_h * 0.485, span)
    if subject and subject.center_name:
        canvas.drawCentredString(page_w / 2, page_h * 0.455, subject.center_name)

    current_year = ""

    for position, row in enumerate(rows, start=1):
        images = [
            store.media_dir / item["path"]
            for item in store.get_media(row["uid"])
            if item["media_type"] == "image" and item["status"] == "done" and item["path"]
        ]
        images = [p for p in images if p.is_file()]
        text = clean_text(row["content"] or "")
        if not images and not text and not row["title"]:
            continue

        result.entries += 1
        result.photos += len(images)

        year = (row["date"] or "")[:4]
        if year and year != current_year:
            current_year = year
            new_page(number=False)
            canvas.setFillColor(accent)
            canvas.setFont(bold, 40)
            canvas.drawCentredString(page_w / 2, page_h / 2, f"{year}년")
            canvas.setFillColor(ink)

        new_page()

        # ---- 머리말 -------------------------------------------------
        y = page_h - margin
        canvas.setFillColor(ink)
        canvas.setFont(bold, 13)
        canvas.drawString(margin, y - 13, date_label(row["date"]))
        canvas.setFont(regular, 8.5)
        canvas.setFillColor(accent)
        canvas.drawRightString(
            page_w - margin, y - 12, KIND_LABEL.get(row["kind"], row["kind"])
        )
        canvas.setFillColor(soft)
        meta = " · ".join(filter(None, [row["class_name"], row["author"]]))
        if meta:
            canvas.drawString(margin, y - 27, meta)
        canvas.setStrokeColor(rule)
        canvas.setLineWidth(0.7)
        canvas.line(margin, y - 34, page_w - margin, y - 34)
        cursor = y - 46

        # ---- 사진 ---------------------------------------------------
        chunks = [
            images[i : i + photos_per_page]
            for i in range(0, len(images), photos_per_page)
        ]
        first_chunk = chunks[0] if chunks else []
        if first_chunk:
            block_h = min(page_h * 0.52, content_w * 0.95)
            _draw_photo_grid(
                canvas, first_chunk, margin, cursor - block_h, content_w, block_h
            )
            cursor -= block_h + 12

        # ---- 본문 ---------------------------------------------------
        story: list[Any] = []
        if row["title"]:
            story.append(
                Paragraph(
                    _xml(row["title"]),
                    ParagraphStyle(
                        "title", parent=body_style, fontName=bold, fontSize=13, leading=20
                    ),
                )
            )
        if text:
            story.append(Paragraph(_xml(text).replace("\n", "<br/>"), body_style))

        details = report_details(_raw(row)) if row["kind"] == "reports" else {}
        if details:
            joined = "   ".join(f"<b>{_xml(k)}</b> {_xml(v)}" for k, v in details.items())
            story.append(Paragraph(joined, detail_style))

        bottom = margin + 14
        _flow(
            canvas,
            story,
            x=margin,
            width=content_w,
            top=cursor,
            bottom=bottom,
            page_top=page_h - margin,
            new_page=new_page,
        )

        # ---- 남은 사진 ----------------------------------------------
        for chunk in chunks[1:]:
            new_page()
            canvas.setFillColor(soft)
            canvas.setFont(regular, 8.5)
            canvas.drawString(margin, page_h - margin - 10, date_label(row["date"]))
            block_h = page_h - margin * 2 - 30
            _draw_photo_grid(
                canvas, chunk, margin, margin + 14, content_w, block_h
            )

        if position % 25 == 0:
            report(f"  · {position}/{len(rows)}편 조판")

    stamp_page_number()
    canvas.save()
    return result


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
