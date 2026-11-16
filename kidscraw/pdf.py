"""수집한 알림장을 인쇄용 PDF 포토북으로 내보낸다.

브라우저 없이 reportlab 으로 직접 조판한다. 쪽 구성은 웹 뷰어와 **같은 계획**
(book.plan_book)을 그대로 그린다. 그래서 화면에서 본 책과 인쇄본이 같다.
글이 칸에 다 안 들어가면 다음 쪽 글 칸으로, 그래도 남으면 글 쪽을 더 붙인다.
"""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from kidscraw.book import DEFAULT_THEME, THEMES, plan_book
from kidscraw.layouts import BOARD_ASPECT
from kidscraw.storage import Storage

Reporter = Callable[[str], None]


class PdfError(Exception):
    pass


# 함께 들어 있는 글꼴 (Pretendard, SIL OFL 1.1). 웹 뷰어와 같은 글꼴로 찍는다.
BUNDLED_FONTS = Path(__file__).parent / "assets" / "fonts"
BUNDLED_REGULAR = BUNDLED_FONTS / "Pretendard-Regular.ttf"
BUNDLED_BOLD = BUNDLED_FONTS / "Pretendard-Bold.ttf"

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
    candidates.append((str(BUNDLED_REGULAR), None))
    candidates.extend(FONT_CANDIDATES)
    candidates.extend(_scan_font_dirs())

    regular: str | None = None
    regular_path = ""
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
        regular_path = path
        break

    if regular is None:
        raise PdfError(
            "한글을 그릴 수 있는 폰트를 찾지 못했습니다.\n"
            "  · 우분투/데비안: sudo apt install fonts-nanum\n"
            "  · 또는 --font 로 TTF 경로를 직접 지정하세요 "
            "(예: --font ~/Downloads/NanumGothic.ttf)"
        )

    bold = regular
    # 본문을 함께 든 Pretendard 로 찍으면 굵은 글씨도 같은 가족으로
    bold_candidates = list(BOLD_CANDIDATES)
    if Path(regular_path) == BUNDLED_REGULAR:
        bold_candidates.insert(0, (str(BUNDLED_BOLD), None))
    for path, index in bold_candidates:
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
    child_name: str = "",
    center_name: str = "",
    theme: str = DEFAULT_THEME,
    report: Reporter = print,
) -> PdfResult:
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, LETTER
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.pdfgen import canvas as pdfcanvas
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

    # 동영상은 종이에 실을 수 없으니 빼고 짠다
    plan = plan_book(
        store,
        child_id=child_id, kinds=kinds, since=since, until=until, title=title,
        child_name=child_name, center_name=center_name, videos=False, grades=grades,
        best_only=best_only, subject_only=subject_only,
    )
    if not plan.result.entries:
        raise PdfError("내보낼 알림장이 없습니다. 먼저 `kidscraw sync` 를 실행하세요.")

    result = PdfResult(
        output=out_path, entries=plan.result.entries, photos=plan.result.photos
    )
    palette = {k: v for k, v in THEMES.get(theme, THEMES[DEFAULT_THEME]).items() if k != "label"}
    color = {k: colors.HexColor(v) for k, v in palette.items()}

    # 웹 뷰어(book.css)와 같은 비율로 여백을 잡는다
    pad_top, pad_side, pad_bottom = page_w * 0.032, page_w * 0.04, page_w * 0.022
    head_h, foot_h = page_w * 0.05, page_w * 0.022

    def board_in(left: float, bottom: float, width: float, height: float):
        """주어진 자리에 들어가는 가장 큰 판 (가운데 맞춤)."""
        board_w = min(width, height * BOARD_ASPECT)
        board_h = board_w / BOARD_ASPECT
        return (
            left + (width - board_w) / 2,
            bottom + (height - board_h) / 2,
            board_w,
            board_h,
        )

    inner_w = page_w - pad_side * 2
    spread_board = board_in(
        pad_side, pad_bottom + foot_h, inner_w,
        page_h - pad_top - head_h - pad_bottom - foot_h,
    )
    open_board = board_in(pad_side, pad_bottom, inner_w, page_h - pad_top - pad_bottom)

    em = spread_board[2] / 60          # book.css 의 .tile.note 글자 크기와 같은 비율
    styles = (
        ParagraphStyle("note-title", fontName=bold, fontSize=em * 1.45, leading=em * 1.8,
                       textColor=color["ink"], spaceAfter=em * 0.45),
        ParagraphStyle("body", fontName=regular, fontSize=em, leading=em * 1.72,
                       textColor=color["ink"], spaceAfter=em * 0.6),
        ParagraphStyle("detail", fontName=regular, fontSize=em * 0.85, leading=em * 1.4,
                       textColor=color["soft"], spaceBefore=em * 0.6),
    )

    canvas = pdfcanvas.Canvas(str(out_path), pagesize=size)
    canvas.setTitle(plan.title)
    canvas.setAuthor("kidscraw")
    started = {"value": False}

    def start_page(background) -> None:
        if started["value"]:
            canvas.showPage()
        started["value"] = True
        result.pages += 1
        canvas.setFillColor(background)
        canvas.rect(0, 0, page_w, page_h, stroke=0, fill=1)

    def board_of(page: dict):
        return open_board if page["type"] in ("cover", "chapter") else spread_board

    # 사진 줄이기는 여러 장을 한꺼번에 미리 해 둔다 (그리는 동안 다음 사진 준비)
    prepared = _Prefetch(
        [
            (id(tile), tile["image"]["path"], *_place(tile["box"], board_of(page))[2:])
            for page in plan.pages
            for tile in page.get("tiles", [])
        ]
    )

    def draw_tiles(page: dict, board) -> None:
        for tile in page.get("tiles", []):
            _draw_photo(canvas, tile["image"], _place(tile["box"], board),
                        frame=theme == "linen", drawable=prepared.take(id(tile)))

    def draw_head(page: dict, label: str | None = None) -> None:
        top = page_h - pad_top
        date_size = page_w * 0.021
        canvas.setFillColor(color["ink"])
        canvas.setFont(bold, date_size)
        canvas.drawString(pad_side, top - date_size, page["dateLabel"])

        chip = label or ("이어서" if page.get("continued") else page["kindLabel"])
        chip_size = page_w * 0.0095
        chip_x = pad_side + canvas.stringWidth(page["dateLabel"], bold, date_size) + page_w * 0.011
        chip_w = canvas.stringWidth(chip, regular, chip_size) + chip_size * 1.6
        canvas.setFillColor(color["accent"])
        canvas.roundRect(chip_x, top - date_size - chip_size * 0.35, chip_w, chip_size * 1.75,
                         chip_size * 0.85, stroke=0, fill=1)
        canvas.setFillColor(color["chip_ink"])
        canvas.setFont(regular, chip_size)
        canvas.drawString(chip_x + chip_size * 0.8, top - date_size + chip_size * 0.15, chip)

        if page.get("className"):
            canvas.setFillColor(color["soft"])
            canvas.setFont(regular, page_w * 0.0105)
            canvas.drawRightString(page_w - pad_side, top - date_size, page["className"])

        rule_y = top - date_size - page_w * 0.011
        canvas.setStrokeColor(color["rule"])
        canvas.setLineWidth(0.6)
        canvas.line(pad_side, rule_y, page_w - pad_side, rule_y)

    def draw_foot(page: dict) -> None:
        canvas.setFillColor(color["soft"])
        canvas.setFont(regular, page_w * 0.0095)
        if page.get("byline"):
            canvas.drawString(pad_side, pad_bottom, page["byline"])
        canvas.drawRightString(page_w - pad_side, pad_bottom, str(result.pages))

    pages = plan.pages
    report(
        f"  PDF 를 그립니다: {len(pages):,}쪽 · 사진 {result.photos:,}장"
        + (" (사진이 많아 몇 분 걸립니다)" if result.photos > 300 else "")
    )
    step = 50 if len(pages) > 100 else 0
    carry: list = []          # 칸에 다 못 담고 넘어온 글
    for index, page in enumerate(pages):
        if step and index and index % step == 0:
            report(f"    {index:,} / {len(pages):,}쪽")
        kind = page["type"]
        if kind == "cover":
            start_page(color["cover"])
            draw_tiles(page, open_board)
            _draw_title_block(
                canvas, _place(page["textBox"], open_board), em, regular, bold, color,
                big=page["title"], lines=[page.get("subtitle", ""), page.get("center", "")],
            )
            continue
        if kind == "chapter":
            start_page(color["chapter"])
            draw_tiles(page, open_board)
            _draw_title_block(
                canvas, _place(page["textBox"], open_board), em, regular, bold, color,
                big=page["title"], lines=[page.get("stats", "")], big_scale=4.2,
            )
            continue

        start_page(color["paper"])
        draw_head(page)
        draw_tiles(page, spread_board)
        if _is_quote(page):
            # 사진 없는 날의 짧은 글은 쪽 가운데에 조금 크게 (웹 뷰어와 같게)
            _draw_quote(canvas, page, _place(page["textBox"], spread_board), em, styles)
        elif page.get("textBox") is not None and ("text" in page or carry):
            story = list(carry)
            if not page.get("continued"):
                story = _note_story(page.get("title", ""), page.get("text", ""),
                                    page.get("details") or {}, styles)
            else:
                story += _note_story("", page.get("text", ""), {}, styles)
            carry = _flow_into(canvas, story, _note_box(page["textBox"], spread_board, em))
        draw_foot(page)

        # 이 항목의 마지막 쪽인데 글이 남았으면 글 쪽을 더 붙인다 (잘리면 안 된다)
        last_of_entry = index + 1 >= len(pages) or pages[index + 1].get("uid") != page.get("uid")
        guard = 0
        while carry and last_of_entry and guard < 100:
            guard += 1
            start_page(color["paper"])
            draw_head(page, label="이어서")
            before = len(carry)
            carry = _flow_into(canvas, carry, _note_box(None, spread_board, em))
            draw_foot(page)
            if carry and len(carry) == before and guard > 3:
                break
        if last_of_entry:
            carry = []

    prepared.pool.shutdown(wait=True)
    canvas.save()
    return result


def _is_quote(page: dict) -> bool:
    return (
        not page.get("tiles")
        and not page.get("continued")
        and len(page.get("text") or "") < 320
    )


def _draw_quote(canvas, page: dict, box, em: float, styles) -> None:
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.styles import ParagraphStyle

    title_style, body_style, detail_style = styles
    center = {"alignment": TA_CENTER}
    story = _note_story(
        page.get("title", ""),
        page.get("text", ""),
        page.get("details") or {},
        (
            ParagraphStyle("q-title", parent=title_style, fontSize=em * 1.7, leading=em * 2.2, **center),
            ParagraphStyle("q-body", parent=body_style, fontSize=em * 1.35, leading=em * 2.4, **center),
            ParagraphStyle("q-detail", parent=detail_style, **center),
        ),
    )
    x, y, w, h = box
    inner_x, inner_w = x + w * 0.12, w * 0.76
    heights = [f.wrapOn(canvas, inner_w, h)[1] + _space(f, "Before") for f in story]
    total = sum(heights)
    if total > h:          # 혹시 안 들어가면 평소처럼 위에서부터 흘린다
        _flow_into(canvas, story, (x, y, w, h))
        return
    cursor = y + h / 2 + total / 2
    for flowable, height in zip(story, heights):
        cursor -= height
        flowable.drawOn(canvas, inner_x, cursor)


def _place(box: dict | None, board) -> tuple[float, float, float, float]:
    """판 위의 비율 좌표를 PDF 좌표로. (PDF 는 아래가 원점이라 y 를 뒤집는다)"""
    bx, by, bw, bh = board
    if not box:
        return board
    width, height = box["w"] * bw, box["h"] * bh
    return bx + box["x"] * bw, by + bh - box["y"] * bh - height, width, height


def _note_box(box: dict | None, board, em: float) -> tuple[float, float, float, float]:
    x, y, w, h = _place(box, board)
    pad = em * 0.5
    top_pad = em * (0.6 if box and box["y"] > 0.01 else 0.2)
    return x + pad, y, max(1.0, w - pad * 2), max(1.0, h - top_pad)


def _draw_title_block(canvas, box, em, regular, bold, color, *, big, lines, big_scale=3.4) -> None:
    """표지·속표지 제목. 칸 가운데에 큰 제목과 작은 줄 몇 개."""
    x, y, w, h = box
    size = em * big_scale
    while size > em * 1.5 and canvas.stringWidth(big, bold, size) > w * 0.92:
        size -= em * 0.1
    small = em * 1.05
    rows = [line for line in lines if line]
    block = size + em * 2.2 + len(rows) * small * 1.7
    top = y + h / 2 + block / 2
    cx = x + w / 2

    canvas.setFillColor(color["ink"])
    canvas.setFont(bold, size)
    canvas.drawCentredString(cx, top - size * 0.85, big)
    rule_y = top - size - em * 1.1
    canvas.setStrokeColor(color["accent"])
    canvas.setLineWidth(1.2)
    canvas.line(cx - em * 2, rule_y, cx + em * 2, rule_y)
    canvas.setFillColor(color["soft"])
    canvas.setFont(regular, small)
    line_y = rule_y - em * 1.1 - small
    for line in rows:
        canvas.drawCentredString(cx, line_y, line)
        line_y -= small * 1.7


class _Prefetch:
    """사진 준비(_print_ready)를 일꾼 몇 명이 앞질러 해 둔다.

    사진 줄이기는 대부분 JPEG 풀고 다시 묶는 일이라 여러 장을 동시에 하면
    그만큼 빨라진다. 메모리가 넘치지 않게 앞으로 WINDOW 장까지만 미리 한다.
    """

    WINDOW = 48

    def __init__(self, jobs: list[tuple[int, Path, float, float]]) -> None:
        import os
        from concurrent.futures import ThreadPoolExecutor

        self.jobs = jobs
        self.order = {key: index for index, (key, *_rest) in enumerate(jobs)}
        self.futures: dict[int, Any] = {}
        self.next = 0
        self.pool = ThreadPoolExecutor(max_workers=max(1, min(4, (os.cpu_count() or 2))))

    def _fill(self, upto: int) -> None:
        while self.next < len(self.jobs) and self.next <= upto:
            key, path, width, height = self.jobs[self.next]
            self.futures[key] = self.pool.submit(_safe_print_ready, path, width, height)
            self.next += 1

    def take(self, key: int) -> Any:
        index = self.order.get(key)
        if index is None:
            return None
        self._fill(index + self.WINDOW)
        future = self.futures.pop(key, None)
        result = future.result() if future is not None else None
        if self.next >= len(self.jobs) and not self.futures:
            self.pool.shutdown(wait=False)
        return result


def _safe_print_ready(path: Path, width: float, height: float) -> Any:
    try:
        return _print_ready(path, width, height)
    except Exception:
        return None


def _draw_photo(canvas, image: dict, box, *, frame: bool = False, drawable: Any = None) -> None:
    """사진 한 장을 자리에 그린다. 자리가 사진 비율대로라 꽉 맞고, 잘리지 않는다."""
    x, y, width, height = box
    if width <= 1 or height <= 1:
        return
    if drawable is None:
        drawable = _safe_print_ready(image["path"], width, height)
    if drawable is None:
        return

    # 크기 정보가 틀린 사진이 와도 잘리지 않도록 자리 안에 원본 비율로 맞춘다
    ratio = _drawable_ratio(drawable, image)
    if ratio >= width / height:
        draw_w, draw_h = width, width / ratio
    else:
        draw_w, draw_h = height * ratio, height
    left = x + (width - draw_w) / 2
    bottom = y + (height - draw_h) / 2

    try:
        canvas.drawImage(
            drawable, left, bottom, width=draw_w, height=draw_h,
            preserveAspectRatio=True, anchor="c", mask="auto",
        )
    except Exception:
        return
    if frame:
        # 인화한 사진처럼 얇은 흰 테두리 (리넨 색에서만)
        edge = max(1.2, min(draw_w, draw_h) * 0.012)
        canvas.setStrokeColorRGB(1, 1, 1)
        canvas.setLineWidth(edge)
        # 사진 가장자리 위에 걸쳐 그려야 안티앨리어싱 틈(가는 회색 줄)이 안 보인다
        canvas.rect(left, bottom, draw_w, draw_h, stroke=1, fill=0)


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
    # 빈 줄로 나뉜 곳마다 문단을 따로 — 문단 사이는 빈 줄 대신 반 줄쯤 (웹 뷰어와 같게)
    for part in re.split(r"\n\s*\n+", text or ""):
        part = part.strip("\n")
        if part.strip():
            story.append(Paragraph(_xml(part).replace("\n", "<br/>"), body_style))
    if details:
        joined = "   ".join(f"<b>{_xml(k)}</b> {_xml(v)}" for k, v in details.items())
        story.append(Paragraph(joined, detail_style))
    return story


def _space(flowable: Any, side: str) -> float:
    """문단 앞뒤 간격. reportlab 문단은 속성이 아니라 getSpaceAfter() 로 준다."""
    getter = getattr(flowable, f"getSpace{side}", None)
    try:
        return float(getter()) if getter else 0.0
    except Exception:
        return 0.0


def _flow_into(canvas, story: list, box: tuple[float, float, float, float]) -> list:
    """상자에 넣을 수 있는 만큼 그리고 남은 것을 돌려준다.

    reportlab 의 Frame.addFromList 는 한 문단이 통째로 안 들어가면 아무것도
    넣지 않는다. 그러면 '새 쪽 → 또 안 들어감' 이 되풀이되므로 split() 을 직접
    불러 문단을 쪼갠다.
    """
    x, y, width, height = box
    if width <= 8 or height <= 8:
        return list(story)

    remaining = list(story)
    cursor = y + height

    while remaining:
        available = cursor - y
        if available <= 8:
            break
        flowable = remaining[0]
        cursor -= _space(flowable, "Before") if cursor < y + height else 0
        available = cursor - y
        _, drawn = flowable.wrapOn(canvas, width, available)
        if drawn <= available:
            remaining.pop(0)
            flowable.drawOn(canvas, x, cursor - drawn)
            cursor -= drawn + _space(flowable, "After")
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


PRINT_DPI = 250          # 포토북 인쇄에 충분한 해상도


def _print_ready(path: Path, width_pt: float, height_pt: float, dpi: int = PRINT_DPI) -> Any:
    """사진을 **찍힐 크기에 맞게 줄이고 바로 세운 JPEG** 으로 준다.

    원본(폰 사진 4000×3000, 장당 3~5MB)을 그대로 넣으면 PDF 가 수십 GB 가 된다.
    특히 돌려야 하는 사진은 reportlab 이 압축 없이 픽셀을 통째로 넣어서 장당
    3초·18MB 가 들었다 (사진 3천 장이면 몇 시간). 인쇄 크기 × 250dpi 로 줄여
    JPEG 으로 넣으면 장당 0.1초 안팎, 수백 KB 다.
    """
    from io import BytesIO

    from PIL import Image, ImageOps
    from reportlab.lib.utils import ImageReader

    target = (
        max(64, int(width_pt / 72 * dpi)),
        max(64, int(height_pt / 72 * dpi)),
    )
    with Image.open(path) as img:
        # JPEG 은 읽을 때부터 줄여 읽을 수 있다 (훨씬 빠르다). 돌리기 전이라 가로세로
        # 어느 쪽이 될지 모르니 긴 쪽 기준으로 넉넉히.
        longest = max(target)
        img.draft("RGB", (longest, longest))
        upright = ImageOps.exif_transpose(img)
        if upright.mode not in ("RGB", "L"):
            upright = upright.convert("RGB")
        # 자리 안에 들어가는 크기로 (비율 유지). 원본보다 키우지는 않는다.
        upright.thumbnail(target, Image.Resampling.BICUBIC)
        buffer = BytesIO()
        upright.save(buffer, "JPEG", quality=88)
    buffer.seek(0)
    return ImageReader(buffer)


def _upright(path: Path) -> Any:
    """EXIF 회전을 적용한 이미지를 준다.

    reportlab 은 EXIF Orientation 을 보지 않고 픽셀을 그대로 그린다. 폰으로 찍은
    세로 사진은 픽셀이 가로로 저장돼 있어서, 그냥 그리면 눕혀서 나온다.
    폰을 거꾸로 들고 찍으면 '180도 돌려서 보여 줘'(방향 3)가 붙는데, 이것도
    돌리지 않으면 위아래가 뒤집혀 나온다. 그래서 90도만이 아니라 **방향 표시가
    있는 사진은 전부** PIL 로 바로 세워 넘기고, 나머지는 경로를 그대로 준다
    (파일 경로를 주면 reportlab 이 더 빠르게 처리한다).
    """
    try:
        from PIL import Image, ImageOps
        from reportlab.lib.utils import ImageReader
    except ImportError:
        return str(path)

    try:
        with Image.open(path) as img:
            from kidscraw.storage import exif_orientation

            if exif_orientation(img) in (None, 1):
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
