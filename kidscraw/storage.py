"""SQLite 기반 저장소.

원칙:
  * 서버가 준 원본 JSON을 `raw` 컬럼에 그대로 보관한다.
    → 나중에 파싱 로직이 바뀌어도 재크롤링 없이 `kidscraw reparse` 로 복구 가능.
  * 사진은 파일로 저장하고 DB에는 경로/해시만 둔다.
    → 같은 사진이 여러 번 올라와도 한 번만 저장.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from kidscraw.models import Attachment, Child, Entry

SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS children (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL DEFAULT '',
    center_name TEXT NOT NULL DEFAULT '',
    class_name  TEXT NOT NULL DEFAULT '',
    raw         TEXT NOT NULL DEFAULT '{}',
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS entries (
    uid        TEXT PRIMARY KEY,
    kind       TEXT NOT NULL,
    entry_id   TEXT NOT NULL,
    child_id   TEXT NOT NULL,
    date       TEXT NOT NULL DEFAULT '',
    created    TEXT NOT NULL DEFAULT '',
    modified   TEXT NOT NULL DEFAULT '',
    title      TEXT NOT NULL DEFAULT '',
    content    TEXT NOT NULL DEFAULT '',
    author     TEXT NOT NULL DEFAULT '',
    class_name TEXT NOT NULL DEFAULT '',
    raw        TEXT NOT NULL DEFAULT '{}',
    fetched_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS entries_by_date  ON entries (child_id, date DESC);
CREATE INDEX IF NOT EXISTS entries_by_kind  ON entries (kind, child_id);

CREATE TABLE IF NOT EXISTS media (
    entry_uid  TEXT NOT NULL,
    idx        INTEGER NOT NULL,
    media_type TEXT NOT NULL DEFAULT 'image',
    source_url TEXT NOT NULL,
    path       TEXT,
    sha256     TEXT,
    bytes      INTEGER,
    width      INTEGER,
    height     INTEGER,
    status     TEXT NOT NULL DEFAULT 'pending',
    error      TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (entry_uid, idx)
);

CREATE INDEX IF NOT EXISTS media_by_hash   ON media (sha256);
CREATE INDEX IF NOT EXISTS media_by_status ON media (status);

-- 사진 등급. 원본은 건드리지 않고 '어느 것이 잘 나왔는지'만 적어 둔다.
CREATE TABLE IF NOT EXISTS photo_grade (
    entry_uid  TEXT NOT NULL,
    idx        INTEGER NOT NULL,
    sha256     TEXT,                     -- 사진이 바뀌면 다시 매기기 위해
    phash      TEXT NOT NULL DEFAULT '',
    sharpness  REAL,
    brightness REAL,
    contrast   REAL,
    faces      INTEGER NOT NULL DEFAULT -1,   -- -1 = 얼굴 찾기를 하지 않음
    face_area  REAL NOT NULL DEFAULT 0,
    subject    INTEGER NOT NULL DEFAULT -1,   -- 우리 아이가 나왔는지 (-1 = 모름)
    score      REAL NOT NULL DEFAULT 0,
    grade      TEXT NOT NULL DEFAULT '',
    group_no   INTEGER NOT NULL DEFAULT 0,
    pick       INTEGER NOT NULL DEFAULT 0,
    graded_at  TEXT NOT NULL,
    PRIMARY KEY (entry_uid, idx)
);

CREATE INDEX IF NOT EXISTS photo_grade_by_grade ON photo_grade (grade);

-- 사진에서 찾은 얼굴. person 은 '같은 사람끼리 묶은 번호'(-1 = 아직 안 묶음).
CREATE TABLE IF NOT EXISTS face (
    entry_uid  TEXT NOT NULL,
    idx        INTEGER NOT NULL,
    face_no    INTEGER NOT NULL,
    x          INTEGER NOT NULL DEFAULT 0,
    y          INTEGER NOT NULL DEFAULT 0,
    w          INTEGER NOT NULL DEFAULT 0,
    h          INTEGER NOT NULL DEFAULT 0,
    score      REAL NOT NULL DEFAULT 0,
    embedding  BLOB,
    person     INTEGER NOT NULL DEFAULT -1,
    found_at   TEXT NOT NULL,
    PRIMARY KEY (entry_uid, idx, face_no)
);

CREATE INDEX IF NOT EXISTS face_by_person ON face (person);

-- 얼굴을 찾아 본 사진. 한 명도 없었던 사진도 여기에는 남는다.
-- (남기지 않으면 '얼굴 없는 사진'을 볼 때마다 다시 열게 된다)
CREATE TABLE IF NOT EXISTS face_scan (
    entry_uid  TEXT NOT NULL,
    idx        INTEGER NOT NULL,
    faces      INTEGER NOT NULL DEFAULT 0,
    scanned_at TEXT NOT NULL,
    PRIMARY KEY (entry_uid, idx)
);

CREATE TABLE IF NOT EXISTS sync_state (
    child_id     TEXT NOT NULL,
    kind         TEXT NOT NULL,
    last_run     TEXT,
    newest_entry TEXT,
    oldest_entry TEXT,
    complete     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (child_id, kind)
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Storage:
    def __init__(self, db_path: Path, media_dir: Path) -> None:
        self.db_path = Path(db_path)
        self.media_dir = Path(media_dir)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.media_dir.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)
        self.conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES ('schema_version', ?)",
            (str(SCHEMA_VERSION),),
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> Storage:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    # ------------------------------------------------------------------
    # 아이
    # ------------------------------------------------------------------

    def upsert_child(self, child: Child) -> None:
        self.conn.execute(
            """
            INSERT INTO children (id, name, center_name, class_name, raw, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                center_name = excluded.center_name,
                class_name = excluded.class_name,
                raw = excluded.raw,
                updated_at = excluded.updated_at
            """,
            (
                child.id,
                child.name,
                child.center_name,
                child.class_name,
                json.dumps(child.raw, ensure_ascii=False),
                _now(),
            ),
        )
        self.conn.commit()

    def get_children(self) -> list[Child]:
        rows = self.conn.execute("SELECT * FROM children ORDER BY name").fetchall()
        return [
            Child(
                id=row["id"],
                name=row["name"],
                center_name=row["center_name"],
                class_name=row["class_name"],
                raw=json.loads(row["raw"] or "{}"),
            )
            for row in rows
        ]

    # ------------------------------------------------------------------
    # 알림장 / 앨범
    # ------------------------------------------------------------------

    def has_entry(self, uid: str) -> bool:
        row = self.conn.execute("SELECT 1 FROM entries WHERE uid = ?", (uid,)).fetchone()
        return row is not None

    def entry_signature(self, uid: str) -> str | None:
        """이미 저장된 항목의 수정 시각. 글이 수정되면 값이 달라진다."""
        row = self.conn.execute("SELECT modified FROM entries WHERE uid = ?", (uid,)).fetchone()
        return row["modified"] if row else None

    def upsert_entry(self, entry: Entry) -> bool:
        """저장하고 '새로 들어왔거나 내용이 바뀐 항목인지'를 돌려준다."""
        previous = self.conn.execute(
            "SELECT modified, content FROM entries WHERE uid = ?", (entry.uid,)
        ).fetchone()
        changed = previous is None or (
            previous["modified"] != entry.modified or previous["content"] != entry.content
        )
        self.conn.execute(
            """
            INSERT INTO entries (uid, kind, entry_id, child_id, date, created, modified,
                                 title, content, author, class_name, raw, fetched_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(uid) DO UPDATE SET
                date = excluded.date,
                created = excluded.created,
                modified = excluded.modified,
                title = excluded.title,
                content = excluded.content,
                author = excluded.author,
                class_name = excluded.class_name,
                raw = excluded.raw,
                fetched_at = excluded.fetched_at
            """,
            (
                entry.uid,
                entry.kind,
                entry.entry_id,
                entry.child_id,
                entry.date,
                entry.created,
                entry.modified,
                entry.title,
                entry.content,
                entry.author,
                entry.class_name,
                json.dumps(entry.raw, ensure_ascii=False),
                _now(),
            ),
        )
        self.register_attachments(entry.uid, entry.attachments)
        return changed

    def register_attachments(self, entry_uid: str, attachments: Iterable[Attachment]) -> None:
        for item in attachments:
            self.conn.execute(
                """
                INSERT INTO media (entry_uid, idx, media_type, source_url, status, updated_at)
                VALUES (?, ?, ?, ?, 'pending', ?)
                ON CONFLICT(entry_uid, idx) DO UPDATE SET
                    media_type = excluded.media_type,
                    source_url = excluded.source_url,
                    updated_at = excluded.updated_at
                WHERE media.source_url <> excluded.source_url
                """,
                (entry_uid, item.index, item.media_type, item.source_url, _now()),
            )

    def iter_entries(
        self,
        *,
        child_id: str | None = None,
        kinds: Iterable[str] | None = None,
        since: str | None = None,
        until: str | None = None,
        ascending: bool = True,
    ) -> Iterator[sqlite3.Row]:
        clauses: list[str] = []
        params: list[Any] = []
        if child_id:
            clauses.append("child_id = ?")
            params.append(child_id)
        kinds = list(kinds or [])
        if kinds:
            clauses.append(f"kind IN ({','.join('?' * len(kinds))})")
            params.extend(kinds)
        if since:
            clauses.append("date >= ?")
            params.append(since)
        if until:
            clauses.append("date <= ?")
            params.append(until)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order = "ASC" if ascending else "DESC"
        sql = f"SELECT * FROM entries {where} ORDER BY date {order}, created {order}, uid {order}"
        yield from self.conn.execute(sql, params)

    def get_media(self, entry_uid: str) -> list[sqlite3.Row]:
        """이 항목의 사진·동영상. 매겨 둔 등급(grade/pick/score)도 함께 준다."""
        return self.conn.execute(
            """
            SELECT m.*, g.grade AS grade, g.pick AS pick, g.score AS score,
                   g.group_no AS group_no, g.subject AS subject
            FROM media m
            LEFT JOIN photo_grade g ON g.entry_uid = m.entry_uid AND g.idx = m.idx
            WHERE m.entry_uid = ?
            ORDER BY m.idx
            """,
            (entry_uid,),
        ).fetchall()

    # ------------------------------------------------------------------
    # 사진 등급
    # ------------------------------------------------------------------

    def gradable_media(self, child_id: str | None = None) -> list[sqlite3.Row]:
        """등급을 매길 수 있는(받아 둔) 사진 목록."""
        sql = """
            SELECT m.entry_uid, m.idx, m.path, m.sha256, e.date, e.child_id,
                   g.sha256 AS graded_sha
            FROM media m
            JOIN entries e ON e.uid = m.entry_uid
            LEFT JOIN photo_grade g ON g.entry_uid = m.entry_uid AND g.idx = m.idx
            WHERE m.media_type = 'image' AND m.status = 'done' AND m.path IS NOT NULL
        """
        params: list[Any] = []
        if child_id:
            sql += " AND e.child_id = ?"
            params.append(child_id)
        sql += " ORDER BY e.date, m.entry_uid, m.idx"
        return self.conn.execute(sql, params).fetchall()

    def set_photo_grade(
        self,
        entry_uid: str,
        idx: int,
        *,
        sha256: str | None,
        phash: int,
        sharpness: float,
        brightness: float,
        contrast: float,
        faces: int,
        face_area: float,
        score: float,
        subject: int = -1,
        grade: str,
        group_no: int,
        pick: bool,
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO photo_grade (entry_uid, idx, sha256, phash, sharpness, brightness,
                                     contrast, faces, face_area, subject, score, grade,
                                     group_no, pick, graded_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(entry_uid, idx) DO UPDATE SET
                sha256 = excluded.sha256,
                phash = excluded.phash,
                sharpness = excluded.sharpness,
                brightness = excluded.brightness,
                contrast = excluded.contrast,
                faces = excluded.faces,
                face_area = excluded.face_area,
                subject = excluded.subject,
                score = excluded.score,
                grade = excluded.grade,
                group_no = excluded.group_no,
                pick = excluded.pick,
                graded_at = excluded.graded_at
            """,
            (
                entry_uid,
                idx,
                sha256,
                f"{phash:016x}",
                sharpness,
                brightness,
                contrast,
                faces,
                face_area,
                subject,
                score,
                grade,
                group_no,
                int(pick),
                _now(),
            ),
        )

    # ------------------------------------------------------------------
    # 얼굴
    # ------------------------------------------------------------------

    def replace_faces(self, entry_uid: str, idx: int, faces: list[dict[str, Any]]) -> None:
        """한 사진의 얼굴 기록을 통째로 갈아 끼운다."""
        self.conn.execute(
            "DELETE FROM face WHERE entry_uid = ? AND idx = ?", (entry_uid, idx)
        )
        for face_no, face in enumerate(faces):
            self.conn.execute(
                """
                INSERT INTO face (entry_uid, idx, face_no, x, y, w, h, score,
                                  embedding, person, found_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, -1, ?)
                """,
                (
                    entry_uid,
                    idx,
                    face_no,
                    face["x"],
                    face["y"],
                    face["w"],
                    face["h"],
                    face["score"],
                    face["embedding"],
                    _now(),
                ),
            )

    def mark_face_scan(self, entry_uid: str, idx: int, faces: int) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO face_scan (entry_uid, idx, faces, scanned_at) "
            "VALUES (?, ?, ?, ?)",
            (entry_uid, idx, faces, _now()),
        )

    def scanned_photos(self) -> set[tuple[str, int]]:
        """이미 얼굴을 찾아 본 사진들 (한 명도 없었던 사진 포함)."""
        return {
            (row["entry_uid"], row["idx"])
            for row in self.conn.execute("SELECT entry_uid, idx FROM face_scan")
        }

    def all_faces(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT f.*, e.date AS date
            FROM face f JOIN entries e ON e.uid = f.entry_uid
            ORDER BY e.date, f.entry_uid, f.idx, f.face_no
            """
        ).fetchall()

    def set_face_person(self, entry_uid: str, idx: int, face_no: int, person: int) -> None:
        self.conn.execute(
            "UPDATE face SET person = ? WHERE entry_uid = ? AND idx = ? AND face_no = ?",
            (person, entry_uid, idx, face_no),
        )

    def faces_of(self, entry_uid: str, idx: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM face WHERE entry_uid = ? AND idx = ? ORDER BY face_no",
            (entry_uid, idx),
        ).fetchall()

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value)
        )
        self.conn.commit()

    def get_meta(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def grade_counts(self) -> dict[str, int]:
        rows = self.conn.execute(
            "SELECT grade, COUNT(*) AS n FROM photo_grade GROUP BY grade"
        ).fetchall()
        return {row["grade"]: row["n"] for row in rows}

    def pending_media(self, limit: int | None = None) -> list[sqlite3.Row]:
        sql = "SELECT * FROM media WHERE status != 'done' ORDER BY entry_uid, idx"
        if limit:
            sql += f" LIMIT {int(limit)}"
        return self.conn.execute(sql).fetchall()

    def find_media_by_hash(self, sha256: str) -> str | None:
        row = self.conn.execute(
            "SELECT path FROM media WHERE sha256 = ? AND status = 'done' LIMIT 1", (sha256,)
        ).fetchone()
        return row["path"] if row else None

    def mark_media_done(
        self,
        entry_uid: str,
        idx: int,
        *,
        path: str,
        sha256: str,
        size: int,
        width: int | None = None,
        height: int | None = None,
    ) -> None:
        self.conn.execute(
            """
            UPDATE media SET path = ?, sha256 = ?, bytes = ?, width = ?, height = ?,
                             status = 'done', error = NULL, updated_at = ?
            WHERE entry_uid = ? AND idx = ?
            """,
            (path, sha256, size, width, height, _now(), entry_uid, idx),
        )

    def mark_media_failed(self, entry_uid: str, idx: int, error: str) -> None:
        self.conn.execute(
            "UPDATE media SET status = 'failed', error = ?, updated_at = ? "
            "WHERE entry_uid = ? AND idx = ?",
            (error[:500], _now(), entry_uid, idx),
        )

    # ------------------------------------------------------------------
    # 동기화 상태
    # ------------------------------------------------------------------

    def get_sync_state(self, child_id: str, kind: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM sync_state WHERE child_id = ? AND kind = ?", (child_id, kind)
        ).fetchone()

    def set_sync_state(
        self,
        child_id: str,
        kind: str,
        *,
        newest: str | None = None,
        oldest: str | None = None,
        complete: bool | None = None,
    ) -> None:
        current = self.get_sync_state(child_id, kind)
        merged_newest = newest or (current["newest_entry"] if current else None)
        merged_oldest = oldest or (current["oldest_entry"] if current else None)
        merged_complete = (
            int(complete) if complete is not None else (current["complete"] if current else 0)
        )
        self.conn.execute(
            """
            INSERT INTO sync_state (child_id, kind, last_run, newest_entry, oldest_entry, complete)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(child_id, kind) DO UPDATE SET
                last_run = excluded.last_run,
                newest_entry = excluded.newest_entry,
                oldest_entry = excluded.oldest_entry,
                complete = excluded.complete
            """,
            (child_id, kind, _now(), merged_newest, merged_oldest, merged_complete),
        )
        self.conn.commit()

    # ------------------------------------------------------------------
    # 통계
    # ------------------------------------------------------------------

    def stats(self) -> dict[str, Any]:
        cur = self.conn.execute(
            "SELECT kind, COUNT(*) AS n, MIN(NULLIF(date, '')) AS first, "
            "MAX(date) AS last FROM entries GROUP BY kind"
        )
        by_kind = {
            row["kind"]: {"count": row["n"], "first": row["first"], "last": row["last"]}
            for row in cur
        }
        media = self.conn.execute(
            "SELECT status, COUNT(*) AS n, COALESCE(SUM(bytes), 0) AS total "
            "FROM media GROUP BY status"
        ).fetchall()
        return {
            "children": len(self.get_children()),
            "entries": by_kind,
            "media": {row["status"]: {"count": row["n"], "bytes": row["total"]} for row in media},
        }


# ----------------------------------------------------------------------
# 파일 저장 헬퍼
# ----------------------------------------------------------------------

_EXT_BY_TYPE = {"image": ".jpg", "video": ".mp4", "file": ".bin"}


def media_relative_path(child_id: str, date: str, entry_uid: str, idx: int, url: str) -> Path:
    """media/ 아래 상대 경로. 연-월 폴더로 나눠 탐색기에서도 보기 좋게."""
    bucket = date[:7] if len(date) >= 7 else "unknown"
    kind, _, entry_id = entry_uid.partition(":")
    ext = _extension_from_url(url)
    return Path(str(child_id)) / bucket / f"{kind}_{entry_id}_{idx:02d}{ext}"


def _extension_from_url(url: str) -> str:
    tail = url.split("?", 1)[0].rsplit("/", 1)[-1]
    if "." in tail:
        ext = "." + tail.rsplit(".", 1)[-1].lower()
        if 2 <= len(ext) <= 6 and ext[1:].isalnum():
            return ext
    return ".jpg"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 256), b""):
            digest.update(chunk)
    return digest.hexdigest()


def image_size(path: Path) -> tuple[int | None, int | None]:
    """**보이는** 크기를 돌려준다.

    폰 사진은 픽셀을 가로로 저장하고 "90도 돌려서 보여줘"라는 EXIF 태그를 따로
    붙이는 경우가 많다. 그래서 원시 크기를 그대로 쓰면 세로 사진이 가로로 기록된다.
    EXIF 회전을 반영한 크기를 기록해야 조판이 맞는다.
    """
    try:
        from PIL import Image  # 지연 import: PDF/책 생성 없이도 동작하도록
    except ImportError:
        return None, None
    try:
        with Image.open(path) as img:
            width, height = img.size
            if exif_rotates_quarter_turn(img):
                width, height = height, width
            return width, height
    except Exception:
        return None, None


# EXIF Orientation 태그 번호와, 가로/세로가 바뀌는 값들
_EXIF_ORIENTATION_TAG = 274
_QUARTER_TURN_ORIENTATIONS = {5, 6, 7, 8}


def exif_orientation(img: object) -> int | None:
    """EXIF 방향 표시 (1 = 그대로, 3 = 180도, 6·8 = 90도 등). 없으면 None."""
    try:
        exif = img.getexif()  # type: ignore[attr-defined]
    except Exception:
        return None
    if not exif:
        return None
    value = exif.get(_EXIF_ORIENTATION_TAG)
    return value if isinstance(value, int) else None


def exif_rotates_quarter_turn(img: object) -> bool:
    """이 사진이 90도(또는 270도) 돌려서 보여야 하는지."""
    return exif_orientation(img) in _QUARTER_TURN_ORIENTATIONS
