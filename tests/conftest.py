from __future__ import annotations

import json
from pathlib import Path

import pytest

from kidscraw.models import normalize_child, normalize_entry
from kidscraw.storage import Storage

PIXEL = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300ffffffffffffffffffffffffffffff"
    "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"
    "ffffffffffffffffffffffffffc00011080001000103012200021101031101ffc4001f0000010501"
    "010101010100000000000000000102030405060708090a0bffc400b5100002010303020403050504"
    "0400000178010203000411051221314106135161072271143281914223a1b1c109233352f0156272"
    "d10a162434e125f11718191a262728292a35363738393a434445464748494a535455565758595a63"
    "6465666768696a737475767778797a838485868788898a92939495969798999aa2a3a4a5a6a7a8a9"
    "aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2"
    "f3f4f5f6f7f8f9faffda0008010100003f00fbfa8a28a2803fffd9"
)


def _fake_report(index: int, date: str, images: int = 2) -> dict:
    return {
        "id": 1000 + index,
        "date_written": date,
        "created": f"{date}T09:00:00+09:00",
        "modified": f"{date}T09:05:00+09:00",
        "content": f"<p>{date} 오늘은 즐거운 하루였어요.<br/>친구들과 블록놀이를 했습니다.</p>",
        "author": {"name": "김선생"},
        "cls": {"name": "햇님반"},
        "weather": "맑음",
        "sleeping_hours": [{"start_time": "13:00:00", "end_time": "14:30:00"}],
        "attached_images": [
            {"id": index * 10 + i, "original": f"https://img.example/{index}_{i}.jpg"}
            for i in range(images)
        ],
    }


@pytest.fixture()
def populated_store(tmp_path: Path) -> Storage:
    """실제 크롤링 없이 DB와 사진 파일이 채워진 저장소."""
    store = Storage(tmp_path / "kidscraw.db", tmp_path / "media")
    store.upsert_child(
        normalize_child(
            {"id": 777, "name": "하늘", "center": {"name": "행복어린이집"}, "cls": {"name": "햇님반"}}
        )
    )

    dates = ["2024-11-20", "2024-12-05", "2025-01-09", "2025-03-04"]
    for index, date in enumerate(dates):
        entry = normalize_entry("reports", "777", _fake_report(index, date))
        store.upsert_entry(entry)
        for attachment in entry.attachments:
            rel = Path("777") / date[:7] / f"reports_{entry.entry_id}_{attachment.index:02d}.jpg"
            path = store.media_dir / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(PIXEL)
            store.mark_media_done(
                entry.uid,
                attachment.index,
                path=str(rel).replace("\\", "/"),
                sha256=f"hash{index}{attachment.index}",
                size=len(PIXEL),
                width=1,
                height=1,
            )

    album = normalize_entry(
        "albums",
        "777",
        {
            "id": 5001,
            "title": "봄 소풍",
            "created": "2025-04-11T10:00:00+09:00",
            "date_created": "2025-04-11",
            "content": "벚꽃이 예뻤어요.",
            "attached_images": [{"original": "https://img.example/album_0.jpg"}],
        },
    )
    store.upsert_entry(album)
    rel = Path("777") / "2025-04" / "albums_5001_00.jpg"
    (store.media_dir / rel).parent.mkdir(parents=True, exist_ok=True)
    (store.media_dir / rel).write_bytes(PIXEL)
    store.mark_media_done(
        album.uid, 0, path=str(rel).replace("\\", "/"), sha256="albumhash", size=len(PIXEL)
    )

    store.conn.commit()
    yield store
    store.close()


@pytest.fixture()
def fake_reports() -> list[dict]:
    return [_fake_report(i, f"2025-0{i + 1}-01") for i in range(3)]


@pytest.fixture()
def dump_json():
    return lambda value: json.dumps(value, ensure_ascii=False)
