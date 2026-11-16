from __future__ import annotations

from pathlib import Path

import pytest

from kidscraw.pdf import PdfError, build_pdf, register_fonts
from kidscraw.storage import Storage

pytest.importorskip("reportlab")


def _has_korean_font() -> bool:
    try:
        register_fonts()
    except PdfError:
        return False
    return True


korean_font = pytest.mark.skipif(
    not _has_korean_font(), reason="이 시스템에 한글 폰트가 없습니다"
)


@korean_font
def test_build_pdf(populated_store: Storage, tmp_path: Path):
    out = tmp_path / "album.pdf"
    result = build_pdf(populated_store, out, report=lambda _: None)

    assert out.is_file()
    assert out.stat().st_size > 2000
    assert result.entries == 5
    assert result.photos == 9
    assert result.pages > 5
    assert out.read_bytes().startswith(b"%PDF-")


@korean_font
def test_build_pdf_respects_filters(populated_store: Storage, tmp_path: Path):
    out = tmp_path / "2025.pdf"
    result = build_pdf(
        populated_store, out, since="2025-01-01", kinds=["reports"], report=lambda _: None
    )
    assert result.entries == 2


def test_build_pdf_without_data(tmp_path: Path):
    store = Storage(tmp_path / "empty.db", tmp_path / "media")
    with pytest.raises(PdfError, match="내보낼 알림장이 없습니다"):
        build_pdf(store, tmp_path / "x.pdf", report=lambda _: None)
    store.close()


@korean_font
def test_long_note_is_never_cut_off(populated_store: Storage, tmp_path: Path):
    """인쇄본에서 선생님 글이 잘려 사라지면 안 된다. 넘치면 다음 쪽으로."""
    short = build_pdf(populated_store, tmp_path / "short.pdf", report=lambda _: None)

    populated_store.conn.execute(
        "UPDATE entries SET content = ? WHERE uid = 'reports:1000'",
        ("오늘의 이야기입니다. " * 900,),
    )
    populated_store.conn.commit()
    long_book = build_pdf(populated_store, tmp_path / "long.pdf", report=lambda _: None)

    assert long_book.pages > short.pages, "긴 글이 이어지는 쪽 없이 잘렸습니다"


@korean_font
@pytest.mark.parametrize("theme", ["linen", "white", "slate", "night"])
def test_every_theme_prints(populated_store: Storage, tmp_path: Path, theme: str):
    result = build_pdf(populated_store, tmp_path / f"{theme}.pdf", theme=theme, report=lambda _: None)
    assert result.entries == 5
    assert (tmp_path / f"{theme}.pdf").read_bytes().startswith(b"%PDF-")


@korean_font
def test_pdf_follows_the_same_plan_as_the_book(populated_store: Storage, tmp_path: Path):
    """표지·속표지·쪽 구성이 웹 뷰어와 같다 (글이 짧아 넘칠 일이 없는 경우)."""
    from kidscraw.book import plan_book

    plan = plan_book(populated_store, videos=False)
    result = build_pdf(populated_store, tmp_path / "same.pdf", report=lambda _: None)
    assert result.pages == len(plan.pages)


def test_pdf_uses_the_bundled_pretendard_by_default():
    from reportlab.pdfbase import pdfmetrics

    regular, bold = register_fonts()
    assert pdfmetrics.getFont(regular).face.name == b"Pretendard-Regular"
    assert pdfmetrics.getFont(bold).face.name == b"Pretendard-Bold"


def test_note_paragraphs_are_separate_with_a_gap():
    """빈 줄로 나뉜 문단은 문단마다 따로, 그 사이는 반 줄쯤 띄운다 (빈 줄 통째 X)."""
    from reportlab.lib.styles import ParagraphStyle

    from kidscraw.pdf import _note_story, _space

    styles = tuple(ParagraphStyle(name, fontSize=10, leading=17, spaceAfter=6) for name in "abc")
    story = _note_story("", "첫 문단\n둘째 줄\n\n둘째 문단\n\n\n셋째 문단", {}, styles)
    assert len(story) == 3
    assert _space(story[0], "After") == 6
