"""기간별로 나누기."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from kidscraw.book import list_periods, period_bounds, period_of
from kidscraw.storage import Storage


# ----------------------------------------------------------------------
# 어느 묶음에 속하는가
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "date,expected",
    [
        ("2025-01-15", ("2025", "2025년")),
        ("2025-12-31", ("2025", "2025년")),
        ("2024-03-01", ("2024", "2024년")),
    ],
)
def test_year(date, expected):
    assert period_of(date, "year") == expected


@pytest.mark.parametrize(
    "date,expected",
    [
        ("2025-01-15", ("2025-01", "2025년 1월")),
        ("2025-11-02", ("2025-11", "2025년 11월")),
    ],
)
def test_month(date, expected):
    assert period_of(date, "month") == expected


@pytest.mark.parametrize(
    "date,key,label",
    [
        ("2025-03-01", "2025-1", "2025년 1학기"),   # 1학기 시작
        ("2025-08-31", "2025-1", "2025년 1학기"),   # 1학기 끝
        ("2025-09-01", "2025-2", "2025년 2학기"),   # 2학기 시작
        ("2025-12-20", "2025-2", "2025년 2학기"),
        ("2026-01-10", "2025-2", "2025년 2학기"),   # 해를 넘겨도 같은 학기
        ("2026-02-28", "2025-2", "2025년 2학기"),
        ("2026-03-02", "2026-1", "2026년 1학기"),
    ],
)
def test_semester_follows_the_school_year(date, key, label):
    assert period_of(date, "semester") == (key, label)


def test_bad_dates_are_skipped():
    assert period_of("", "year") is None
    assert period_of("2025", "year") is None


def test_unknown_split_is_rejected():
    with pytest.raises(ValueError, match="모르는 나누기 단위"):
        period_of("2025-01-01", "week")


# ----------------------------------------------------------------------
# 묶음의 시작과 끝
# ----------------------------------------------------------------------


def test_year_bounds():
    assert period_bounds("2025", "year") == ("2025-01-01", "2025-12-31")


@pytest.mark.parametrize(
    "key,expected",
    [
        ("2025-02", ("2025-02-01", "2025-02-28")),
        ("2024-02", ("2024-02-01", "2024-02-29")),   # 윤년
        ("2025-04", ("2025-04-01", "2025-04-30")),
        ("2025-12", ("2025-12-01", "2025-12-31")),
    ],
)
def test_month_bounds_respect_the_calendar(key, expected):
    assert period_bounds(key, "month") == expected


def test_semester_bounds():
    assert period_bounds("2025-1", "semester") == ("2025-03-01", "2025-08-31")
    assert period_bounds("2025-2", "semester") == ("2025-09-01", "2026-02-28")


def test_bounds_round_trip():
    """묶음에 속한 날짜는 그 묶음의 시작~끝 안에 있어야 한다."""
    for split in ("year", "month", "semester"):
        for date in ("2024-02-29", "2025-01-01", "2025-06-15", "2025-09-01", "2025-12-31"):
            key, _ = period_of(date, split)
            since, until = period_bounds(key, split)
            assert since <= date <= until, f"{split}: {date} 가 {since}~{until} 밖입니다"


# ----------------------------------------------------------------------
# 실제 데이터로 묶기
# ----------------------------------------------------------------------


def test_list_periods_groups_and_counts(populated_store: Storage):
    years = list_periods(populated_store, "year")
    assert [p["key"] for p in years] == ["2024", "2025"]
    assert sum(p["entries"] for p in years) == 5

    y2024 = years[0]
    assert y2024["entries"] == 2
    assert y2024["first"] == "2024-11-20"
    assert y2024["last"] == "2024-12-05"


def test_list_periods_by_semester(populated_store: Storage):
    periods = list_periods(populated_store, "semester")
    # 2024-11, 2024-12 → 2024년 2학기 / 2025-01 → 같은 학기 / 2025-03, 04 → 2025년 1학기
    assert [p["key"] for p in periods] == ["2024-2", "2025-1"]
    assert periods[0]["entries"] == 3


def test_list_periods_respects_kind_filter(populated_store: Storage):
    periods = list_periods(populated_store, "year", kinds=["albums"])
    assert [p["key"] for p in periods] == ["2025"]
    assert periods[0]["entries"] == 1


def test_split_build_makes_one_book_per_period(populated_store: Storage, tmp_path: Path):
    from kidscraw.book import build_book

    base = tmp_path / "books"
    made = []
    for period in list_periods(populated_store, "year"):
        since, until = period_bounds(period["key"], "year")
        result = build_book(
            populated_store, base / period["key"], since=since, until=until,
            title=period["label"],
        )
        made.append((period, result))

    assert [p["key"] for p, _ in made] == ["2024", "2025"]
    for period, result in made:
        assert result.output.is_file()
        assert result.entries == period["entries"]
    # 나눠 만든 책의 글 수 합계가 전체와 같아야 한다 (새거나 겹치지 않는다)
    assert sum(r.entries for _, r in made) == 5


def test_split_pdf_makes_one_file_per_period(populated_store: Storage, tmp_path: Path, monkeypatch):
    """학기별 PDF. 브라우저 인쇄로 한 쪽씩 뽑을 필요가 없어야 한다."""
    pytest.importorskip("reportlab")

    from kidscraw.cli import _build_split_pdfs
    from kidscraw.config import Config
    from kidscraw.pdf import PdfError, register_fonts

    try:
        register_fonts()
    except PdfError:
        pytest.skip("이 시스템에 한글 폰트가 없습니다")

    cfg = Config()
    cfg.data_dir = tmp_path / "data"

    import kidscraw.cli as cli

    monkeypatch.setattr(cli, "open_store", lambda _cfg: _keep(populated_store))

    args = SimpleNamespace(
        out=str(tmp_path / "pdfs"), child=None, kinds=None, since=None, until=None,
        photos_per_page=None, title=None, font=None, page_size="A4", split="year",
    )
    assert _build_split_pdfs(args, cfg) == 0

    made = sorted(p.name for p in (tmp_path / "pdfs").glob("*.pdf"))
    assert made == ["2024년.pdf", "2025년.pdf"]
    for path in (tmp_path / "pdfs").glob("*.pdf"):
        assert path.read_bytes().startswith(b"%PDF-")


class _keep:
    """with 문에서 store 가 닫히지 않도록 감싼다."""

    def __init__(self, store):
        self.store = store

    def __enter__(self):
        return self.store

    def __exit__(self, *exc):
        return False
