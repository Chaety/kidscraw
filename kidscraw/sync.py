"""수집 오케스트레이션.

`sync` 는 두 단계로 돈다.
  1) 목록 수집: 최신순으로 페이지를 넘기며 알림장/앨범 본문을 DB에 넣는다.
  2) 미디어 수집: DB에 pending 으로 남은 사진/영상을 내려받는다.

두 단계를 나눈 이유는 중간에 끊겨도 다시 `sync` 를 돌리면 이어받기 때문이다.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from kidscraw.client import AuthError, KidsnoteClient, KidsnoteError
from kidscraw.models import normalize_child, normalize_entry
from kidscraw.storage import (
    Storage,
    image_size,
    media_relative_path,
    sha256_file,
)

log = logging.getLogger(__name__)

Reporter = Callable[[str], None]

# 증분 모드에서 "이미 받은 항목"이 이만큼 연속으로 나오면 그만 내려간다.
STOP_AFTER_SEEN = 30


@dataclass
class SyncResult:
    new_entries: int = 0
    oldest_date: str = ""
    newest_date: str = ""
    updated_entries: int = 0
    seen_entries: int = 0
    media_done: int = 0
    media_skipped: int = 0
    media_failed: int = 0
    reached_beginning: bool = False
    errors: list[str] = field(default_factory=list)

    def merge(self, other: SyncResult) -> None:
        for attribute in ("oldest_date", "newest_date"):
            mine, theirs = getattr(self, attribute), getattr(other, attribute)
            if theirs and (not mine or (theirs < mine) == (attribute == "oldest_date")):
                setattr(self, attribute, theirs)
        self.new_entries += other.new_entries
        self.updated_entries += other.updated_entries
        self.seen_entries += other.seen_entries
        self.media_done += other.media_done
        self.media_skipped += other.media_skipped
        self.media_failed += other.media_failed
        self.reached_beginning = self.reached_beginning or other.reached_beginning
        self.errors.extend(other.errors)


def sync_children(
    client: KidsnoteClient,
    store: Storage,
    *,
    report: Reporter = print,
) -> list:
    """아이 목록을 서버에서 받아 DB에 갱신하고 돌려준다."""
    raw_children = client.children()
    children = [normalize_child(raw) for raw in raw_children]
    for child in children:
        if not child.id:
            continue
        store.upsert_child(child)
    if children:
        names = ", ".join(f"{c.name}({c.id})" for c in children)
        report(f"아이 {len(children)}명 확인: {names}")
    else:
        report("계정에 연결된 아이가 없습니다.")
    return children


def sync_entries(
    client: KidsnoteClient,
    store: Storage,
    child_id: str,
    kind: str,
    *,
    page_size: int = 30,
    full: bool = False,
    since: str | None = None,
    report: Reporter = print,
) -> SyncResult:
    """한 아이의 한 종류(알림장/앨범)를 수집한다.

    full=True 면 첫 글까지 끝까지 내려간다. 기본(증분)은 이미 받은 항목이
    연속으로 나오면 멈춘다.
    """
    result = SyncResult()
    consecutive_seen = 0
    newest_seen: str | None = None
    oldest_seen: str | None = None

    processed = 0
    try:
        for raw in client.iter_entries(child_id, kind, page_size=page_size):
            # 알림장에 들어 있는 어린이집·반 ID를 주워 둔다.
            # 앨범 목록은 이 값들을 함께 보내야 결과가 나온다.
            learn = getattr(client, "learn_child_context", None)
            if learn is not None:
                learn(child_id, raw)

            entry = normalize_entry(kind, child_id, raw)
            if not entry.entry_id:
                continue
            processed += 1

            if since and entry.date and entry.date < since:
                report(f"  · {since} 이전 항목에 도달, {kind} 수집 종료")
                result.reached_beginning = True
                break

            existed = store.has_entry(entry.uid)
            changed = store.upsert_entry(entry)

            if not existed:
                result.new_entries += 1
                consecutive_seen = 0
            elif changed:
                result.updated_entries += 1
                consecutive_seen = 0
            else:
                result.seen_entries += 1
                consecutive_seen += 1

            if entry.date:
                newest_seen = max(newest_seen or entry.date, entry.date)
                oldest_seen = min(oldest_seen or entry.date, entry.date)

            if processed % 20 == 0:
                store.conn.commit()
                report(
                    f"  · {kind} {processed}건 처리 "
                    f"(신규 {result.new_entries}, 갱신 {result.updated_entries})"
                )

            if not full and consecutive_seen >= STOP_AFTER_SEEN:
                report(f"  · 이미 받은 {kind}가 계속 나와 여기서 멈춥니다 (전체는 --full)")
                break
        else:
            # for 문이 끝까지 돌았다 = 첫 글까지 도달
            result.reached_beginning = True
    except AuthError:
        raise
    except KidsnoteError as exc:
        result.errors.append(f"{kind} 수집 중 오류: {exc}")
        report(f"  ! {kind} 수집 중 오류: {exc}")

    result.oldest_date = oldest_seen or ""
    result.newest_date = newest_seen or ""

    store.conn.commit()
    store.set_sync_state(
        child_id,
        kind,
        newest=newest_seen,
        oldest=oldest_seen,
        complete=result.reached_beginning or None,
    )
    return result


def download_media(
    client: KidsnoteClient,
    store: Storage,
    *,
    limit: int | None = None,
    report: Reporter = print,
) -> SyncResult:
    """아직 못 받은 사진/영상을 내려받는다. 같은 파일은 한 번만 저장."""
    result = SyncResult()
    pending = store.pending_media(limit=limit)
    if not pending:
        return result

    report(f"사진/영상 {len(pending)}개 내려받는 중…")
    entry_meta: dict[str, tuple[str, str]] = {}

    for position, row in enumerate(pending, start=1):
        uid = row["entry_uid"]
        if uid not in entry_meta:
            meta = store.conn.execute(
                "SELECT child_id, date FROM entries WHERE uid = ?", (uid,)
            ).fetchone()
            entry_meta[uid] = (meta["child_id"], meta["date"]) if meta else ("unknown", "")
        child_id, date = entry_meta[uid]

        rel = media_relative_path(child_id, date, uid, row["idx"], row["source_url"])
        dest = store.media_dir / rel

        if dest.exists() and dest.stat().st_size > 0 and row["status"] != "done":
            # 이전 실행에서 파일은 받았는데 DB 기록이 안 된 경우
            _finalize(store, uid, row["idx"], dest, rel)
            result.media_done += 1
            continue

        try:
            client.download(row["source_url"], dest)
        except (KidsnoteError, OSError) as exc:
            store.mark_media_failed(uid, row["idx"], str(exc))
            result.media_failed += 1
            log.warning("다운로드 실패 %s#%s: %s", uid, row["idx"], exc)
            continue

        digest = sha256_file(dest)
        existing = store.find_media_by_hash(digest)
        if existing and existing != str(rel) and (store.media_dir / existing).exists():
            # 똑같은 사진이 이미 있다 → 새로 받은 건 버리고 기존 파일을 가리킨다
            dest.unlink(missing_ok=True)
            width, height = image_size(store.media_dir / existing)
            store.mark_media_done(
                uid,
                row["idx"],
                path=existing,
                sha256=digest,
                size=(store.media_dir / existing).stat().st_size,
                width=width,
                height=height,
            )
            result.media_skipped += 1
        else:
            _finalize(store, uid, row["idx"], dest, rel, digest=digest)
            result.media_done += 1

        if position % 20 == 0:
            store.conn.commit()
            report(f"  · {position}/{len(pending)} 완료")

    store.conn.commit()
    return result


def _finalize(
    store: Storage,
    uid: str,
    idx: int,
    dest: Path,
    rel: Path,
    *,
    digest: str | None = None,
) -> None:
    digest = digest or sha256_file(dest)
    width, height = image_size(dest)
    store.mark_media_done(
        uid,
        idx,
        path=str(rel).replace("\\", "/"),
        sha256=digest,
        size=dest.stat().st_size,
        width=width,
        height=height,
    )


def run_sync(
    client: KidsnoteClient,
    store: Storage,
    *,
    kinds: list[str],
    children: list[str] | None = None,
    page_size: int = 30,
    full: bool = False,
    since: str | None = None,
    skip_media: bool = False,
    report: Reporter = print,
) -> SyncResult:
    overall = SyncResult()
    child_objs = sync_children(client, store, report=report)
    wanted = set(children or [])
    targets = [c for c in child_objs if not wanted or c.id in wanted]

    if wanted and not targets:
        report(f"지정한 아이 ID({', '.join(wanted)})를 계정에서 찾지 못했습니다.")

    for child in targets:
        report(f"\n[{child.name}] 수집 시작")
        for kind in kinds:
            per_kind = sync_entries(
                client,
                store,
                child.id,
                kind,
                page_size=page_size,
                full=full,
                since=since,
                report=report,
            )
            if per_kind.oldest_date:
                report(
                    f"  · {kind}: {per_kind.oldest_date} ~ {per_kind.newest_date} 까지 확인"
                    + ("  (첫 글까지 도달)" if per_kind.reached_beginning else "")
                )
            overall.merge(per_kind)

    if not skip_media:
        report("")
        overall.merge(download_media(client, store, report=report))

    return overall
