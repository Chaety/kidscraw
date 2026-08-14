from __future__ import annotations

from pathlib import Path

from kidscraw.models import normalize_entry
from kidscraw.storage import Storage, media_relative_path


def test_upsert_reports_new_then_unchanged(tmp_path: Path):
    store = Storage(tmp_path / "db.sqlite", tmp_path / "media")
    raw = {"id": 1, "date_written": "2025-01-01", "modified": "a", "content": "안녕"}
    entry = normalize_entry("reports", "9", raw)

    assert store.upsert_entry(entry) is True  # 새 글
    assert store.upsert_entry(entry) is False  # 그대로

    raw["modified"] = "b"
    raw["content"] = "안녕하세요"
    assert store.upsert_entry(normalize_entry("reports", "9", raw)) is True  # 수정됨
    store.close()


def test_attachments_registered_as_pending(populated_store: Storage):
    rows = populated_store.get_media("reports:1000")
    assert len(rows) == 2
    assert all(row["status"] == "done" for row in rows)


def test_iter_entries_filters(populated_store: Storage):
    all_rows = list(populated_store.iter_entries())
    assert len(all_rows) == 5

    reports = list(populated_store.iter_entries(kinds=["reports"]))
    assert len(reports) == 4
    assert [r["date"] for r in reports] == sorted(r["date"] for r in reports)

    ranged = list(populated_store.iter_entries(since="2025-01-01", until="2025-03-31"))
    assert [r["date"] for r in ranged] == ["2025-01-09", "2025-03-04"]


def test_stats(populated_store: Storage):
    stats = populated_store.stats()
    assert stats["children"] == 1
    assert stats["entries"]["reports"]["count"] == 4
    assert stats["entries"]["reports"]["first"] == "2024-11-20"
    assert stats["media"]["done"]["count"] == 9


def test_sync_state_roundtrip(populated_store: Storage):
    populated_store.set_sync_state("777", "reports", newest="2025-03-04", complete=True)
    state = populated_store.get_sync_state("777", "reports")
    assert state["newest_entry"] == "2025-03-04"
    assert state["complete"] == 1


def test_media_relative_path():
    path = media_relative_path("777", "2025-03-04", "reports:42", 3, "https://x/a.png?sig=1")
    assert path.as_posix() == "777/2025-03/reports_42_03.png"


def test_media_relative_path_without_extension():
    path = media_relative_path("777", "", "albums:7", 0, "https://x/download")
    assert path.as_posix() == "777/unknown/albums_7_00.jpg"
