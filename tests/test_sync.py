from __future__ import annotations

from pathlib import Path

import pytest

from kidscraw.client import KidsnoteError
from kidscraw.storage import Storage
from kidscraw.sync import STOP_AFTER_SEEN, download_media, run_sync, sync_entries

PIXEL = b"\xff\xd8\xff\xe0fake-jpeg-bytes"


class FakeClient:
    """네트워크 없이 sync 로직만 검증하기 위한 가짜 클라이언트."""

    def __init__(self, entries: dict[str, list[dict]], *, fail_urls: set[str] | None = None):
        self.entries = entries
        self.fail_urls = fail_urls or set()
        self.pages_fetched = 0
        self.downloads: list[str] = []

    def children(self):
        return [{"id": 777, "name": "하늘", "center": {"name": "행복어린이집"}}]

    def count_entries(self, child_id, kind="reports"):
        return len(self.entries.get(kind, []))

    def iter_entries(self, child_id, kind="reports", *, page_size=30, max_pages=None):
        items = self.entries.get(kind, [])
        for index, item in enumerate(items):
            if index % page_size == 0:
                self.pages_fetched += 1
            yield item

    def download(self, url, dest: Path):
        if url in self.fail_urls:
            raise KidsnoteError("403")
        dest.parent.mkdir(parents=True, exist_ok=True)
        body = PIXEL + url.encode()
        dest.write_bytes(body)
        self.downloads.append(url)
        return len(body)


def make_report(index: int, *, images: int = 1, modified: str = "v1") -> dict:
    date = f"2025-{(index % 12) + 1:02d}-{(index % 27) + 1:02d}"
    return {
        "id": 500 + index,
        "date_written": date,
        "created": f"{date}T09:00:00+09:00",
        "modified": modified,
        "content": f"{index}번째 알림장입니다.",
        "attached_images": [
            {"original": f"https://img.example/{index}_{i}.jpg"} for i in range(images)
        ],
    }


@pytest.fixture()
def store(tmp_path: Path) -> Storage:
    s = Storage(tmp_path / "db.sqlite", tmp_path / "media")
    yield s
    s.close()


def test_first_sync_collects_everything(store: Storage):
    client = FakeClient({"reports": [make_report(i) for i in range(5)]})
    result = run_sync(client, store, kinds=["reports"], report=lambda _: None)

    assert result.new_entries == 5
    assert result.reached_beginning is True
    assert result.media_done == 5
    assert len(list(store.iter_entries())) == 5

    state = store.get_sync_state("777", "reports")
    assert state["complete"] == 1


def test_second_sync_is_incremental(store: Storage):
    reports = [make_report(i) for i in range(5)]
    client = FakeClient({"reports": reports})
    run_sync(client, store, kinds=["reports"], report=lambda _: None)

    reports.insert(0, make_report(99))
    again = FakeClient({"reports": reports})
    result = run_sync(again, store, kinds=["reports"], report=lambda _: None)

    assert result.new_entries == 1
    assert result.seen_entries == 5
    assert again.downloads == ["https://img.example/99_0.jpg"]


def test_incremental_stops_after_enough_known_entries(store: Storage):
    total = STOP_AFTER_SEEN + 20
    reports = [make_report(i) for i in range(total)]
    run_sync(FakeClient({"reports": reports}), store, kinds=["reports"], report=lambda _: None)

    client = FakeClient({"reports": reports})
    result = sync_entries(client, store, "777", "reports", report=lambda _: None)

    assert result.seen_entries == STOP_AFTER_SEEN
    assert result.reached_beginning is False


def test_full_sync_walks_to_the_very_first_entry(store: Storage):
    total = STOP_AFTER_SEEN + 20
    reports = [make_report(i) for i in range(total)]
    run_sync(FakeClient({"reports": reports}), store, kinds=["reports"], report=lambda _: None)

    client = FakeClient({"reports": reports})
    result = sync_entries(client, store, "777", "reports", full=True, report=lambda _: None)

    assert result.seen_entries == total
    assert result.reached_beginning is True


def test_edited_entry_is_updated(store: Storage):
    reports = [make_report(0)]
    run_sync(FakeClient({"reports": reports}), store, kinds=["reports"], report=lambda _: None)

    edited = make_report(0, modified="v2")
    edited["content"] = "선생님이 내용을 고쳤어요."
    result = run_sync(
        FakeClient({"reports": [edited]}), store, kinds=["reports"], report=lambda _: None
    )

    assert result.updated_entries == 1
    row = next(store.iter_entries())
    assert row["content"] == "선생님이 내용을 고쳤어요."


def test_since_stops_early(store: Storage):
    reports = [
        make_report(0) | {"date_written": "2025-06-01"},
        make_report(1) | {"date_written": "2025-05-01"},
        make_report(2) | {"date_written": "2024-01-01"},
    ]
    result = sync_entries(
        FakeClient({"reports": reports}),
        store,
        "777",
        "reports",
        since="2025-01-01",
        report=lambda _: None,
    )
    assert result.new_entries == 2


def test_duplicate_photos_stored_once(store: Storage):
    shared = "https://img.example/same.jpg"
    reports = [
        {
            "id": 1,
            "date_written": "2025-01-01",
            "content": "a",
            "attached_images": [{"original": shared}],
        },
        {
            "id": 2,
            "date_written": "2025-01-02",
            "content": "b",
            "attached_images": [{"original": shared}],
        },
    ]
    result = run_sync(
        FakeClient({"reports": reports}), store, kinds=["reports"], report=lambda _: None
    )

    assert result.media_done == 1
    assert result.media_skipped == 1
    files = list(store.media_dir.rglob("*.jpg"))
    assert len(files) == 1

    paths = {row["path"] for row in store.conn.execute("SELECT path FROM media")}
    assert len(paths) == 1


def test_failed_download_is_retried_next_time(store: Storage):
    url = "https://img.example/0_0.jpg"
    client = FakeClient({"reports": [make_report(0)]}, fail_urls={url})
    result = run_sync(client, store, kinds=["reports"], report=lambda _: None)
    assert result.media_failed == 1

    row = store.conn.execute("SELECT status, error FROM media").fetchone()
    assert row["status"] == "failed"

    retry = download_media(FakeClient({}), store, report=lambda _: None)
    assert retry.media_done == 1


def test_no_media_flag_defers_downloads(store: Storage):
    client = FakeClient({"reports": [make_report(0, images=3)]})
    result = run_sync(
        client, store, kinds=["reports"], skip_media=True, report=lambda _: None
    )

    assert result.media_done == 0
    assert client.downloads == []
    assert len(store.pending_media()) == 3


def test_child_filter(store: Storage):
    client = FakeClient({"reports": [make_report(0)]})
    run_sync(
        client, store, kinds=["reports"], children=["999"], report=lambda _: None
    )
    assert list(store.iter_entries()) == []


# ----------------------------------------------------------------------
# 동영상
# ----------------------------------------------------------------------


def test_videos_are_downloaded_like_photos(store: Storage):
    raw = {
        "id": 700,
        "date_written": "2025-05-05",
        "content": "재롱잔치 영상입니다",
        "attached_images": [{"original": "https://img.example/a.jpg"}],
        "attached_video": {"original": "https://vid.example/movie.mp4"},
    }
    client = FakeClient({"reports": [raw]})
    result = run_sync(client, store, kinds=["reports"], report=lambda _: None)

    assert result.media_done == 2
    assert "https://vid.example/movie.mp4" in client.downloads

    kinds = {
        row["media_type"]: row["path"]
        for row in store.conn.execute("SELECT media_type, path FROM media")
    }
    assert kinds["image"].endswith(".jpg")
    assert kinds["video"].endswith(".mp4"), "동영상 확장자가 유지되어야 합니다"
    assert (store.media_dir / kinds["video"]).is_file()


def test_video_without_a_url_is_skipped(store: Storage):
    raw = {
        "id": 701,
        "date_written": "2025-05-06",
        "content": "영상 없음",
        "attached_video": None,
        "attached_images": [{"original": "https://img.example/b.jpg"}],
    }
    result = run_sync(
        FakeClient({"reports": [raw]}), store, kinds=["reports"], report=lambda _: None
    )
    assert result.media_done == 1
