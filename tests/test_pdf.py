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
def test_long_text_flows_to_next_page(populated_store: Storage, tmp_path: Path):
    populated_store.conn.execute(
        "UPDATE entries SET content = ? WHERE uid = 'reports:1000'",
        ("오늘의 이야기입니다.\n" * 400,),
    )
    populated_store.conn.commit()
    result = build_pdf(populated_store, tmp_path / "long.pdf", report=lambda _: None)
    assert result.pages > 10
