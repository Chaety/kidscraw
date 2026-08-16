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
from typing import Callable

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

    result.faces_used = faces and photos.face_finder_available()
    if result.faces_used:
        report("얼굴을 찾아 '얼굴이 또렷한 사진'을 위로 올립니다.")
    elif faces:
        report(
            "얼굴 찾기는 꺼져 있습니다 (opencv 없음). 사진 전체의 선명도로만 매깁니다.\n"
            "  얼굴 기준으로 고르려면:  pip install opencv-python-headless"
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
            found = photos.measure(store.media_dir / row["path"], faces=faces)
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
                score=item.score,
                grade=item.grade,
                group_no=item.group,
                pick=item.pick,
            )
            result.photos += 1
            result.add_grade(item.grade)
            if item.measure.faces:
                result.with_faces += 1

        store.conn.commit()
        done += len(items)
        if done % 200 < len(items):
            report(f"  {done}/{len(rows)}장...")

    return result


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
               g.faces, m.path, e.date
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
            f'{_face_note(row["faces"])}'
            f'{" · 대표" if row["pick"] else ""}</figcaption></figure>'
        )

    if open_group:
        blocks.append("</div></section>")

    counts = store.grade_counts()
    summary = " · ".join(f"{grade}급 {counts.get(grade, 0)}장" for grade in photos.GRADES)
    html = REPORT_TEMPLATE.replace("__SUMMARY__", summary).replace(
        "__BODY__", "\n".join(blocks) or "<p>아직 매긴 등급이 없습니다.</p>"
    )
    out_path.write_text(html, encoding="utf-8")
    return shown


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
__BODY__
</body></html>
"""
