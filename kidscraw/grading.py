"""모아 둔 사진에 등급을 매긴다 (photos.py 의 잣대를 실제 자료에 적용).

알림장 한 편을 한 덩어리로 본다. 같은 날 같은 글에 올라온 사진들이 대개
연달아 찍은 것이기 때문이다. 그 안에서 비슷한 것끼리 묶고, 묶음마다 가장
잘 나온 한 장을 대표로 뽑는다.

한 번 매긴 사진은 다시 열지 않는다(사진이 바뀌면 다시 잰다). 수천 장이라도
두 번째 실행부터는 금방 끝난다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from kidscraw import photos
from kidscraw.photos import Measure
from kidscraw.storage import Storage

Reporter = Callable[[str], None]


@dataclass
class GradeResult:
    photos: int = 0            # 등급을 매긴 사진 수
    skipped: int = 0           # 이미 매겨 둬서 건너뛴 수
    with_faces: int = 0        # 얼굴이 보이는 사진
    faces_used: bool = False   # 얼굴 찾기를 실제로 썼는지
    unreadable: int = 0        # 열지 못한 사진
    subject: int | None = None # 우리 아이로 정한 사람 번호
    with_subject: int = 0      # 우리 아이가 나온 사진
    groups: int = 0            # 비슷한 사진 묶음 수
    duplicates: int = 0        # 묶음 때문에 뒤로 밀린 사진 수 (대표가 아닌 것)
    counts: dict[str, int] = field(default_factory=dict)

    def add_grade(self, grade: str) -> None:
        self.counts[grade] = self.counts.get(grade, 0) + 1


def grade_library(
    store: Storage,
    *,
    child_id: str | None = None,
    force: bool = False,
    threshold: int = photos.SIMILAR_DISTANCE,
    faces: bool = True,
    report: Reporter = print,
) -> GradeResult:
    """받아 둔 사진 전체에 등급을 매긴다."""
    rows = store.gradable_media(child_id)
    result = GradeResult()
    if not rows:
        return result

    by_entry: dict[str, list] = {}
    for row in rows:
        by_entry.setdefault(row["entry_uid"], []).append(row)

    subject = subject_person(store)
    result.subject = subject
    known_faces = store.scanned_photos() if subject is not None else set()

    result.faces_used = bool(known_faces) or (faces and photos.face_finder_available())
    if subject is not None:
        report("우리 아이 얼굴을 기준으로 매깁니다.")
    elif result.faces_used:
        report("얼굴을 찾아 '얼굴이 또렷한 사진'을 위로 올립니다.")
    elif faces:
        report(
            "얼굴은 보지 않고 사진 상태(흔들림·밝기)로만 매깁니다.\n"
            "  우리 아이 얼굴이 잘 나온 것으로 고르려면:  kidscraw grade --people"
        )
    report(f"사진 {len(rows)}장을 살펴봅니다...")
    done = 0

    for entry_uid, items in by_entry.items():
        measures: dict[int, Measure] = {}
        for row in items:
            # 이미 매겨 뒀고 사진도 그대로면 다시 열지 않는다
            if not force and row["graded_sha"] and row["graded_sha"] == row["sha256"]:
                result.skipped += 1
                continue
            boxes, subject_box = _face_boxes(store, row, subject, known_faces)
            found = photos.measure(
                store.media_dir / row["path"],
                faces=faces,
                boxes=boxes,
                subject_box=subject_box,
            )
            if subject is not None:
                found.subject_known = True
            if not found.ok:
                result.unreadable += 1
            measures[row["idx"]] = found

        if not measures:
            continue

        # 묶기는 그 항목의 사진 전체를 봐야 맞다. 이번에 잰 것만으로 묶으면
        # 새로 받은 사진이 옛 사진과 같은 장면인 걸 놓친다.
        for row in items:
            if row["idx"] in measures:
                continue
            stored = _stored_measure(store, entry_uid, row["idx"])
            if stored is not None:
                measures[row["idx"]] = stored

        graded = photos.grade_entry(measures, threshold=threshold)
        sha_by_idx = {row["idx"]: row["sha256"] for row in items}
        groups = {item.group for item in graded}
        result.groups += len(groups)
        result.duplicates += sum(1 for item in graded if not item.pick)

        for item in graded:
            store.set_photo_grade(
                entry_uid,
                item.idx,
                sha256=sha_by_idx.get(item.idx),
                phash=item.measure.phash,
                sharpness=item.measure.sharpness,
                brightness=item.measure.brightness,
                contrast=item.measure.contrast,
                faces=item.measure.faces if item.measure.looked_for_faces else -1,
                face_area=item.measure.face_area,
                subject=_subject_flag(item.measure),
                score=item.score,
                grade=item.grade,
                group_no=item.group,
                pick=item.pick,
            )
            result.photos += 1
            result.add_grade(item.grade)
            if item.measure.faces:
                result.with_faces += 1
            if item.measure.has_subject:
                result.with_subject += 1

        store.conn.commit()
        done += len(items)
        if done % 200 < len(items):
            report(f"  {done}/{len(rows)}장...")

    return result


# ----------------------------------------------------------------------
# 우리 아이 찾기 (얼굴 알아보기)
# ----------------------------------------------------------------------

SUBJECT_KEY = "subject_person"


@dataclass
class PeopleResult:
    scanned: int = 0        # 얼굴을 새로 찾은 사진 수
    faces: int = 0          # 찾은 얼굴 수
    people: int = 0         # 서로 다른 사람 수
    subject: int = -1       # 우리 아이로 정한 사람 번호
    subject_days: int = 0   # 그 사람이 나온 날 수
    subject_photos: int = 0


def find_people(
    store: Storage,
    *,
    engine: Any,
    child_id: str | None = None,
    force: bool = False,
    who: int | None = None,
    report: Reporter = print,
) -> PeopleResult:
    """사진마다 얼굴을 찾아 사람별로 묶고, **우리 아이**를 정한다.

    아이 사진을 미리 골라 줄 필요가 없다. 알림장에는 우리 아이가 거의 매번
    나오므로, 가장 여러 날에 걸쳐 나오는 사람이 우리 아이다.
    """
    from kidscraw import faces as faces_mod

    rows = store.gradable_media(child_id)
    result = PeopleResult()
    if not rows:
        return result

    already = set() if force else store.scanned_photos()
    todo = [row for row in rows if (row["entry_uid"], row["idx"]) not in already]
    if todo:
        done_before = len(rows) - len(todo)
        if done_before:
            report(f"이미 본 사진 {done_before}장은 건너뜁니다.")
        report(f"사진 {len(todo)}장에서 얼굴을 찾습니다... (중간에 멈춰도 이어서 합니다)")

    import time

    started = time.monotonic()

    for position, row in enumerate(todo, start=1):
        found = engine.faces(store.media_dir / row["path"])
        store.replace_faces(
            row["entry_uid"],
            row["idx"],
            [
                {
                    "x": face.box[0],
                    "y": face.box[1],
                    "w": face.box[2],
                    "h": face.box[3],
                    "score": face.score,
                    "embedding": faces_mod.pack(face.embedding),
                }
                for face in found
            ],
        )
        store.mark_face_scan(row["entry_uid"], row["idx"], len(found))
        result.scanned += 1
        # 자주 저장해 둔다. 중간에 멈추면 여기까지는 다시 안 봐도 된다.
        if position % 20 == 0:
            store.conn.commit()
        if position % 100 == 0:
            report(f"  {position}/{len(todo)}장{_eta(started, position, len(todo))}")
    store.conn.commit()

    all_faces = store.all_faces()
    result.faces = len(all_faces)
    if not all_faces:
        report("얼굴을 하나도 찾지 못했습니다.")
        return result

    report("같은 사람끼리 묶는 중...")
    people = faces_mod.cluster_faces(
        (
            ((row["entry_uid"], row["idx"], row["face_no"]), row["date"] or "",
             faces_mod.unpack(row["embedding"]))
            for row in all_faces
        )
    )
    result.people = len(people)

    for person in people:
        for entry_uid, idx, face_no in person.faces:
            store.set_face_person(entry_uid, idx, face_no, person.id)
    store.conn.commit()

    chosen = None
    if who is not None:
        chosen = next((person for person in people if person.id == who), None)
        if chosen is None:
            report(f"{who}번 사람이 없습니다. 가장 자주 나오는 사람으로 정합니다.")
    if chosen is None:
        chosen = faces_mod.main_person(people)

    if chosen is None:
        return result

    result.subject = chosen.id
    result.subject_days = len(chosen.days)
    result.subject_photos = len({(uid, idx) for uid, idx, _ in chosen.faces})
    store.set_meta(SUBJECT_KEY, str(chosen.id))
    return result


def _eta(started: float, done: int, total: int) -> str:
    """남은 시간을 어림해 준다. 수천 장이면 얼마나 기다려야 하는지 알아야 한다."""
    import time

    if done <= 0 or done >= total:
        return "..."
    spent = time.monotonic() - started
    remaining = spent / done * (total - done)
    if remaining < 90:
        return f"...  (남은 시간 약 {round(remaining)}초)"
    return f"...  (남은 시간 약 {round(remaining / 60)}분)"


def subject_person(store: Storage) -> int | None:
    value = store.get_meta(SUBJECT_KEY, "")
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _face_boxes(
    store: Storage, row: Any, subject: int | None, known: set
) -> tuple[list[tuple[int, int, int, int]] | None, tuple[int, int, int, int] | None]:
    """이미 찾아 둔 얼굴 자리와, 그중 우리 아이 얼굴."""
    if subject is None or (row["entry_uid"], row["idx"]) not in known:
        return None, None

    boxes: list[tuple[int, int, int, int]] = []
    subject_box = None
    for face in store.faces_of(row["entry_uid"], row["idx"]):
        box = (face["x"], face["y"], face["w"], face["h"])
        boxes.append(box)
        if face["person"] == subject:
            # 여러 번 나오면 가장 크게 잡힌 것을 쓴다
            if subject_box is None or box[2] * box[3] > subject_box[2] * subject_box[3]:
                subject_box = box
    return boxes, subject_box


def _subject_flag(measure: Measure) -> int:
    """우리 아이가 나왔는지. 얼굴 알아보기를 안 했으면 -1."""
    if not measure.subject_known:
        return -1
    return 1 if measure.has_subject else 0


def _stored_measure(store: Storage, entry_uid: str, idx: int) -> Measure | None:
    """전에 재 둔 값을 되살린다 (사진을 다시 열지 않기 위해)."""
    row = store.conn.execute(
        "SELECT phash, sharpness, brightness, contrast, faces, face_area "
        "FROM photo_grade WHERE entry_uid = ? AND idx = ?",
        (entry_uid, idx),
    ).fetchone()
    if row is None:
        return None
    try:
        phash = int(row["phash"] or "0", 16)
    except ValueError:
        return None
    faces = row["faces"] if row["faces"] is not None else -1
    return Measure(
        phash=phash,
        sharpness=row["sharpness"] or 0.0,
        brightness=row["brightness"] or 0.0,
        contrast=row["contrast"] or 0.0,
        looked_for_faces=faces >= 0,
        faces=max(0, faces),
        face_area=row["face_area"] or 0.0,
        # 얼굴 선명도는 따로 두지 않는다. 되살릴 때는 이미 매겨 둔 점수를
        # 그대로 쓰는 셈이라, 묶기(대표 뽑기)에만 영향을 준다.
        face_sharpness=row["sharpness"] or 0.0,
        width=900,
        height=900,
        ok=True,
    )


# ----------------------------------------------------------------------
# 눈으로 확인하는 표
# ----------------------------------------------------------------------


def write_report(store: Storage, out_path: Path, *, limit_groups: int = 400) -> int:
    """등급 결과를 한눈에 보는 HTML 표를 만든다.

    자동으로 매긴 등급을 사람이 훑어보고 '이건 아닌데' 싶은 게 있는지
    확인할 수 있어야 한다. 묶음별로 대표를 큰 자리에 두고 나머지를 옆에 붙인다.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    rows = store.conn.execute(
        """
        SELECT g.entry_uid, g.idx, g.grade, g.score, g.group_no, g.pick,
               g.faces, g.subject, m.path, e.date
        FROM photo_grade g
        JOIN media m ON m.entry_uid = g.entry_uid AND m.idx = g.idx
        JOIN entries e ON e.uid = g.entry_uid
        WHERE m.path IS NOT NULL
        ORDER BY e.date DESC, g.entry_uid, g.group_no, g.pick DESC, g.score DESC
        """
    ).fetchall()

    import os

    media_root = os.path.relpath(store.media_dir.resolve(), out_path.parent.resolve())
    media_root = media_root.replace("\\", "/")

    blocks: list[str] = []
    current: tuple[str, int] | None = None
    open_group = False
    shown = 0

    for row in rows:
        key = (row["entry_uid"], row["group_no"])
        if key != current:
            if open_group:
                blocks.append("</div></section>")
            if shown >= limit_groups:
                open_group = False
                break
            current = key
            shown += 1
            blocks.append(
                f'<section class="group"><h2>{_escape(row["date"])}'
                f'<span class="uid">{_escape(row["entry_uid"])}</span></h2><div class="shots">'
            )
            open_group = True

        blocks.append(
            f'<figure class="shot {row["grade"]}{" pick" if row["pick"] else ""}">'
            f'<img loading="lazy" src="{_escape(media_root)}/{_escape(row["path"])}" alt="">'
            f'<figcaption><b>{row["grade"]}</b> {row["score"]:.0f}점'
            f'{_face_note(row["faces"])}{_subject_note(row["subject"])}'
            f'{" · 대표" if row["pick"] else ""}</figcaption></figure>'
        )

    if open_group:
        blocks.append("</div></section>")

    counts = store.grade_counts()
    summary = " · ".join(f"{grade}급 {counts.get(grade, 0)}장" for grade in photos.GRADES)
    html = (
        REPORT_TEMPLATE.replace("__SUMMARY__", summary)
        .replace("__PEOPLE__", _people_block(store, media_root))
        .replace("__BODY__", "\n".join(blocks) or "<p>아직 매긴 등급이 없습니다.</p>")
    )
    out_path.write_text(html, encoding="utf-8")
    return shown


def _subject_note(subject: object) -> str:
    """우리 아이가 나왔는지. 얼굴 알아보기를 안 했으면 아무것도 안 적는다."""
    try:
        flag = int(subject)
    except (TypeError, ValueError):
        return ""
    if flag < 0:
        return ""
    return " · <u>우리 아이</u>" if flag else " · 다른 사람"


def _face_note(faces: object) -> str:
    """얼굴이 몇 명 보이는지. 얼굴 찾기를 안 했으면 아무것도 안 적는다."""
    try:
        count = int(faces)
    except (TypeError, ValueError):
        return ""
    if count < 0:
        return ""
    return " · 얼굴 없음" if count == 0 else f" · 얼굴 {count}"


def _escape(value: object) -> str:
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _people_block(store: Storage, media_root: str) -> str:
    """사람별로 얼굴을 몇 장씩 보여 준다.

    '가장 자주 나오는 사람 = 우리 아이' 라고 자동으로 정하지만, 틀릴 수 있다.
    여기서 번호를 확인하고 `kidscraw grade --people --who <번호>` 로 바꾼다.
    """
    rows = store.conn.execute(
        """
        SELECT f.person, COUNT(*) AS faces, COUNT(DISTINCT e.date) AS days
        FROM face f JOIN entries e ON e.uid = f.entry_uid
        WHERE f.person >= 0
        GROUP BY f.person ORDER BY days DESC, faces DESC LIMIT 8
        """
    ).fetchall()
    if not rows:
        return ""

    subject = subject_person(store)
    blocks = ["<section class=\"people\"><h2>사람별 얼굴</h2><div class=\"folks\">"]
    for row in rows:
        samples = store.conn.execute(
            """
            SELECT f.x, f.y, f.w, f.h, m.path
            FROM face f JOIN media m ON m.entry_uid = f.entry_uid AND m.idx = f.idx
            WHERE f.person = ? AND m.path IS NOT NULL
            ORDER BY f.score DESC LIMIT 4
            """,
            (row["person"],),
        ).fetchall()
        mine = row["person"] == subject
        thumbs = "".join(
            f'<img loading="lazy" src="{thumb}" alt="">'
            for thumb in (_face_thumb(store, sample) for sample in samples)
            if thumb
        )
        blocks.append(
            f'<div class="folk{" mine" if mine else ""}">'
            f'<div class="who">{row["person"]}번'
            f'{" · <b>우리 아이</b>" if mine else ""}</div>'
            f'<div class="thumbs">{thumbs}</div>'
            f'<div class="meta">{row["days"]}일 · 얼굴 {row["faces"]}개</div></div>'
        )
    blocks.append(
        "</div><p class=\"hint\">우리 아이가 아니면: "
        "<code>kidscraw grade --people --who &lt;번호&gt;</code></p></section>"
    )
    return "".join(blocks)


def _face_thumb(store: Storage, row: Any, size: int = 96) -> str:
    """얼굴만 잘라 낸 작은 그림 (HTML 안에 그대로 박아 넣는다).

    사진 전체를 보여 주면 '누가 우리 아이인지' 확인이 안 된다. 얼굴만
    오려서 나란히 놓아야 사람을 가릴 수 있다.
    """
    import base64
    import io

    try:
        from PIL import Image, ImageOps
    except ImportError:      # pragma: no cover - PIL 은 기본 의존성
        return ""

    try:
        with Image.open(store.media_dir / row["path"]) as image:
            # 얼굴 자리는 바로 세운 사진 기준이다 (opencv 가 EXIF 방향을 따른다)
            image = ImageOps.exif_transpose(image).convert("RGB")
            margin = int(max(row["w"], row["h"]) * 0.3)
            box = (
                max(0, row["x"] - margin),
                max(0, row["y"] - margin),
                min(image.width, row["x"] + row["w"] + margin),
                min(image.height, row["y"] + row["h"] + margin),
            )
            if box[2] - box[0] < 8 or box[3] - box[1] < 8:
                return ""
            face = image.crop(box)
            face.thumbnail((size, size))
            buffer = io.BytesIO()
            face.save(buffer, "JPEG", quality=75)
    except Exception:
        return ""

    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


REPORT_TEMPLATE = """<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>사진 등급</title>
<style>
  body { margin:0; padding:28px 20px 60px; background:#2a2724; color:#f3ece4;
         font-family:"Pretendard","Apple SD Gothic Neo","Malgun Gothic",system-ui,sans-serif; }
  h1 { font-size:20px; margin:0 0 6px; }
  .summary { color:#c9a49c; font-size:13px; margin-bottom:22px; }
  .legend { font-size:12px; color:#a99f92; margin-bottom:26px; line-height:1.7; }
  .group { margin:0 0 26px; padding:14px 16px; background:#33302c; border-radius:8px; }
  .group h2 { font-size:14px; font-weight:600; margin:0 0 10px; color:#e6ded4; }
  .uid { font-size:11px; color:#8d8478; margin-left:10px; font-weight:400; }
  .shots { display:flex; flex-wrap:wrap; gap:10px; align-items:flex-start; }
  .shot { margin:0; width:190px; }
  .shot img { width:100%; height:140px; object-fit:contain; background:#22201d;
              border-radius:5px; display:block; }
  .shot figcaption { font-size:11.5px; padding-top:5px; color:#a99f92; }
  .shot b { display:inline-block; min-width:18px; margin-right:4px; font-size:12px; }
  .shot.A b { color:#8fd19e; } .shot.B b { color:#e3c777; } .shot.C b { color:#d78b8b; }
  .shot.pick { outline:2px solid #c9a49c; outline-offset:3px; border-radius:5px; }
  .shot.pick img { height:220px; }
  .shot.pick { width:300px; }
  .people { margin:0 0 30px; }
  .people h2 { font-size:15px; margin:0 0 10px; }
  .folks { display:flex; flex-wrap:wrap; gap:12px; }
  .folk { background:#33302c; border-radius:8px; padding:10px 12px; width:250px; }
  .folk.mine { outline:2px solid #8fd19e; }
  .folk .who { font-size:13px; margin-bottom:6px; }
  .folk .thumbs { display:flex; gap:4px; }
  .folk .thumbs img { width:56px; height:56px; object-fit:cover; border-radius:4px; }
  .folk .meta { font-size:11.5px; color:#a99f92; padding-top:6px; }
  .hint { font-size:12px; color:#a99f92; margin-top:10px; }
  code { background:#22201d; padding:1px 5px; border-radius:3px; }
</style></head>
<body>
<h1>사진 등급</h1>
<div class="summary">__SUMMARY__</div>
<div class="legend">
  같은 장면끼리 묶고, 묶음마다 가장 잘 나온 한 장을 <b>대표</b>(테두리)로 뽑았습니다.<br>
  A급 = 대표이면서 점수도 높은 사진 · B급 = 쓸 만한 사진 · C급 = 흔들렸거나 어두운 사진<br>
  얼굴을 찾을 수 있으면 <b>얼굴 자리가 또렷한지</b>를 봅니다 (배경만 선명한 사진은 내려갑니다)<br>
  책에 A급만 싣기: <code>kidscraw book --grade a</code> · 묶음마다 한 장만: <code>--best</code>
</div>
__PEOPLE__
__BODY__
</body></html>
"""
