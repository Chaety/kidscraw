"""연결 진단.

키즈노트는 공개 API가 아니라서, 처음 붙일 때 "로그인은 됐는데 사진이 안 받아진다"
같은 일이 생길 수 있습니다. 그때 무엇이 어긋났는지 알려면 서버가 준 JSON의 **키 이름**을
봐야 하는데, 거기엔 아이 이름·알림장 본문 같은 개인정보가 같이 들어 있습니다.

그래서 이 진단은 **값이 아니라 모양만** 출력합니다.
  "content": str(214자)      ← 본문 내용은 찍지 않음
  "attached_images": [2] {id, original, small}
그대로 복사해서 붙여 넣어도 개인정보가 새지 않습니다.
값까지 봐야 할 때만 --show-values 로 여세요.
"""

from __future__ import annotations

import io
from contextlib import redirect_stdout
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urlparse

from kidscraw.client import (
    KIND_PATHS,
    ME_URL_CANDIDATES,
    AuthError,
    KidsnoteClient,
    KidsnoteError,
)
from kidscraw.models import (
    _FILE_LIST_KEYS,
    _IMAGE_LIST_KEYS,
    _VIDEO_LIST_KEYS,
    extract_attachments,
    normalize_child,
    normalize_entry,
)

Reporter = Callable[[str], None]

OK = "✓"
WARN = "△"
BAD = "✗"


@dataclass
class Diagnosis:
    lines: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)

    def say(self, text: str = "") -> None:
        self.lines.append(text)

    def fail(self, text: str, hint: str = "") -> None:
        self.problems.append(text)
        self.say(f"  {BAD} {text}")
        if hint:
            self.hints.append(hint)

    def warn(self, text: str, hint: str = "") -> None:
        self.say(f"  {WARN} {text}")
        if hint:
            self.hints.append(hint)

    def good(self, text: str) -> None:
        self.say(f"  {OK} {text}")

    def text(self) -> str:
        return "\n".join(self.lines)


# ----------------------------------------------------------------------
# 값 가리기
# ----------------------------------------------------------------------


def shape(value: Any, *, show_values: bool = False, depth: int = 0) -> str:
    """값 대신 '모양'을 문자열로. 개인정보가 새지 않게 하는 것이 목적."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, int):
        return f"int({value})" if show_values or abs(value) < 10**9 else "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        if show_values:
            return f'"{value}"' if len(value) <= 80 else f'"{value[:77]}…"'
        if value.startswith("http"):
            parsed = urlparse(value)
            tail = parsed.path.rsplit("/", 1)[-1]
            ext = f".{tail.rsplit('.', 1)[-1]}" if "." in tail else ""
            return f"url({parsed.netloc}{ext})"
        if _looks_like_date(value):
            return f"date({len(value)}자)"
        return f"str({len(value)}자)"
    if isinstance(value, list):
        if not value:
            return "[]"
        if depth >= 2:
            return f"[{len(value)}]"
        inner = value[0]
        if isinstance(inner, dict):
            return f"[{len(value)}] {{{', '.join(sorted(inner)[:8])}}}"
        return f"[{len(value)}] {shape(inner, show_values=show_values, depth=depth + 1)}"
    if isinstance(value, dict):
        if not value:
            return "{}"
        if depth >= 2:
            return f"{{{len(value)} keys}}"
        return "{" + ", ".join(sorted(value)[:8]) + "}"
    return type(value).__name__


def _looks_like_date(value: str) -> bool:
    return len(value) >= 8 and value[:4].isdigit() and value[4] in "-/."


def redact_name(value: str) -> str:
    if not value:
        return "(없음)"
    if value == "이름없음":  # normalize_child 가 못 찾았을 때 넣는 자리표시자
        return "(못 찾음)"
    return value[0] + "○" * max(1, len(value) - 1)


# ----------------------------------------------------------------------
# 진단
# ----------------------------------------------------------------------


def run_doctor(
    client: KidsnoteClient,
    *,
    kinds: list[str] | None = None,
    samples: int = 2,
    show_values: bool = False,
) -> Diagnosis:
    diag = Diagnosis()
    kinds = kinds or ["reports", "albums"]

    diag.say("═══ kidscraw 연결 진단 ═══")
    diag.say()

    # ---- 1. 로그인 / 내 정보 ------------------------------------------
    diag.say("[1] 로그인과 내 정보")
    me: dict[str, Any] | None = None
    for url in ME_URL_CANDIDATES:
        try:
            data = client.get_json(url)
        except AuthError as exc:
            diag.fail(
                f"{_path(url)} → 인증 실패 ({exc})",
                "`kidscraw login` 을 다시 실행하세요. 그래도 안 되면 키즈노트 웹에서 "
                "같은 아이디로 로그인되는지 확인하세요.",
            )
            return diag
        except KidsnoteError as exc:
            diag.say(f"  · {_path(url)} → {_short(exc)}")
            continue
        diag.good(f"{_path(url)} 응답 OK")
        diag.say(f"      최상위 키: {shape(data, show_values=show_values)}")
        me = data
        break

    if me is None:
        # JSON API가 안 되더라도 웹페이지에서 아이 ID만 건지면 수집은 굴러간다.
        salvaged = []
        try:
            salvaged = client.children()
        except KidsnoteError:
            pass
        if salvaged:
            diag.warn(
                f"내 정보 API는 못 찾았지만 웹페이지에서 아이 {len(salvaged)}명을 찾았습니다 "
                "(수집은 가능합니다)",
                "kidscraw/client.py 의 ME_URL_CANDIDATES 에 실제 주소를 넣으면 더 안정적입니다. "
                "브라우저 개발자도구 Network 탭에서 로그인 직후 호출되는 /api/ 주소를 확인해 주세요.",
            )
        else:
            diag.fail(
                "내 정보 엔드포인트를 하나도 못 찾았습니다",
                "kidscraw/client.py 의 ME_URL_CANDIDATES 에 실제 URL을 추가해야 합니다. "
                "브라우저 개발자도구 Network 탭에서 로그인 직후 호출되는 /api/ 주소를 확인해 주세요.",
            )
            return diag

    # ---- 2. 아이 목록 --------------------------------------------------
    diag.say()
    diag.say("[2] 아이 목록")
    children_raw = client.children()
    if not children_raw:
        diag.fail(
            "아이 목록이 비어 있습니다",
            "졸업·퇴소로 연결이 해제되면 서버가 아이를 빼버립니다. "
            "키즈노트 앱에서 아이가 보이는지 확인해 주세요.",
        )
        return diag

    diag.good(f"아이 {len(children_raw)}명")
    for raw in children_raw:
        child = normalize_child(raw)
        marks = []
        if not child.id:
            marks.append("id를 못 찾음")
        if child.name == "이름없음":
            marks.append("이름 키를 못 찾음")
        suffix = f"  ← {', '.join(marks)}" if marks else ""
        diag.say(
            f"      id={child.id or '?'}  이름={redact_name(child.name)}  "
            f"어린이집={redact_name(child.center_name)}  반={redact_name(child.class_name)}{suffix}"
        )
        if marks:
            diag.hints.append(
                "아이 JSON의 키 이름: " + ", ".join(sorted(raw)[:20])
            )

    child_id = str(children_raw[0].get("id") or "")

    # ---- 3. 종류별 목록 ------------------------------------------------
    for kind in kinds:
        diag.say()
        diag.say(f"[3] {kind} 목록")
        if kind not in KIND_PATHS:
            diag.warn(f"{kind} 은(는) 지원 목록에 없습니다")
            continue

        resolver = getattr(client, "resolve_kind_url", None)
        if resolver is not None:
            try:
                diag.good(f"목록 주소: {_path(resolver(child_id, kind))}")
            except KidsnoteError as exc:
                diag.fail(
                    f"{kind} 목록 주소를 찾지 못했습니다",
                    "브라우저에서 알림장 화면을 열고 개발자도구 Network → Fetch/XHR 의 "
                    "/api/ 주소를 확인해 kidscraw/client.py 의 KIND_PATH_CANDIDATES 에 "
                    "추가해 주세요.",
                )
                # 시도한 주소들은 여러 줄 그대로 보여 준다 (한 줄로 뭉개면 못 읽는다)
                for line in str(exc).splitlines()[1:]:
                    if line.strip():
                        diag.say(f"      시도: {line.strip().lstrip('- ')}")
                continue

        items: list[dict[str, Any]] = []
        try:
            for index, raw in enumerate(client.iter_entries(child_id, kind, page_size=5)):
                learn = getattr(client, "learn_child_context", None)
                if learn is not None:
                    learn(child_id, raw)
                items.append(raw)
                if index + 1 >= samples:
                    break
        except KidsnoteError as exc:
            diag.fail(f"{kind} 본문 조회 실패: {_short(exc)}")
            continue

        if not items:
            _report_empty_list(diag, client, child_id, kind)
            continue

        diag.good(f"{len(items)}건 읽어옴")

        _diagnose_items(diag, kind, child_id, items, show_values=show_values)

    # ---- 3.5 '추억보기' 경로 찾기 ---------------------------------------
    if "memories" not in kinds:
        diag.say()
        diag.say("[3+] '추억보기' 경로 탐색")
        _probe_memories(diag, client, child_id)

    # ---- 4. 사진 실제 다운로드 -----------------------------------------
    diag.say()
    diag.say("[4] 사진 다운로드")
    _check_download(diag, client, child_id, kinds)

    return diag


def _probe_memories(diag: Diagnosis, client: Any, child_id: str) -> None:
    """지난 어린이집·학기까지 담긴 목록이 따로 있는지 찔러 본다.

    키즈노트 앱의 '추억보기'가 그런 화면이다. 주소를 몰라 후보를 하나씩
    시도하고, 응답하는 것이 있으면 알려 준다.
    """
    resolver = getattr(client, "resolve_kind_url", None)
    if resolver is None:
        return
    try:
        url = resolver(child_id, "memories")
    except KidsnoteError:
        diag.warn(
            "'추억보기' 전용 주소는 못 찾았습니다 (알림장 목록만으로 수집합니다)",
            "키즈노트 웹에서 '추억보기' 화면을 열고 개발자도구 Network → Fetch/XHR 의 "
            "/api/ 주소를 확인해 kidscraw/client.py 의 "
            'KIND_PATH_CANDIDATES["memories"] 에 넣어 주시면 지난 어린이집 기록까지 '
            "받을 수 있습니다.",
        )
        return
    diag.good(f"'추억보기' 주소를 찾았습니다: {_path(url)}")
    diag.hints.append(
        "config.toml 의 kinds 에 \"memories\" 를 추가하면 이 경로도 함께 수집합니다."
    )


def _report_empty_list(diag: Diagnosis, client: Any, child_id: str, kind: str) -> None:
    """목록이 비어 있을 때, 진짜 없는 건지 뭔가 빠진 건지 구분해 준다."""
    count = None
    try:
        count = client.count_entries(child_id, kind)
    except KidsnoteError:
        pass

    if count:
        diag.warn(
            f"{kind} 목록이 비어 있는데 서버는 count={count} 라고 합니다",
            f"{kind} 목록은 어린이집(center)·반(cls) 값을 함께 보내야 나올 수 있습니다. "
            "알림장을 먼저 수집하면 그 값을 알아내므로, "
            "`kidscraw sync --kinds reports` 를 한 번 돌린 뒤 다시 시도해 보세요.",
        )
    else:
        diag.warn(f"{kind} 이(가) 0건입니다 (원래 없는 것일 수 있습니다)")


def _diagnose_items(
    diag: Diagnosis,
    kind: str,
    child_id: str,
    items: list[dict[str, Any]],
    *,
    show_values: bool,
) -> None:
    first = items[0]
    diag.say(f"      한 건의 키 {len(first)}개: {', '.join(sorted(first))}")
    diag.say("      ─ 주요 필드 모양 ─")
    for key in sorted(first):
        diag.say(f"        {key}: {shape(first[key], show_values=show_values)}")

    diag.say("      ─ kidscraw 해석 결과 ─")
    problems: list[str] = []
    for raw in items:
        entry = normalize_entry(kind, child_id, raw)
        photo_count = sum(1 for a in entry.attachments if a.media_type == "image")
        diag.say(
            f"        id={entry.entry_id or '?'}  날짜={entry.date or '(못 찾음)'}  "
            f"본문={len(entry.content)}자  사진={photo_count}장  "
            f"작성자={'있음' if entry.author else '(못 찾음)'}"
        )
        if not entry.entry_id:
            problems.append("id")
        if not entry.date:
            problems.append("날짜")
        if not entry.content and not entry.title:
            problems.append("본문")

    # 사진 키가 실제로 뭔지 짚어준다
    image_keys = [k for k in _IMAGE_LIST_KEYS if first.get(k)]
    unknown_lists = [
        key
        for key, value in first.items()
        if isinstance(value, list)
        and value
        and isinstance(value[0], dict)
        and key not in _IMAGE_LIST_KEYS + _VIDEO_LIST_KEYS + _FILE_LIST_KEYS
        and any("http" in str(v) for v in value[0].values())
    ]

    attachments = extract_attachments(first)
    if image_keys:
        diag.good(f"사진 키 인식: {', '.join(image_keys)}")
        images = [a for a in attachments if a.media_type == "image"]
        if images:
            diag.say(f"        받게 될 주소: {shape(images[0].source_url, show_values=show_values)}")
            sample = first[image_keys[0]]
            if isinstance(sample, list) and sample and isinstance(sample[0], dict):
                diag.say(
                    "        (한 장에 들어 있는 화질 후보: "
                    + ", ".join(
                        k for k, v in sorted(sample[0].items())
                        if isinstance(v, str) and v.startswith("http")
                    )
                    + ")"
                )
        else:
            diag.warn(
                f"{', '.join(image_keys)} 는 있는데 그 안에서 URL을 못 꺼냈습니다",
                "kidscraw/models.py 의 _IMAGE_URL_KEYS 에 실제 URL 키를 추가하세요.",
            )
    elif not attachments:
        if unknown_lists:
            diag.fail(
                f"사진 키를 못 찾았습니다. 후보로 보이는 키: {', '.join(unknown_lists)}",
                f"kidscraw/models.py 의 _IMAGE_LIST_KEYS 에 {unknown_lists[0]!r} 을 추가한 뒤 "
                "`kidscraw reparse` → `kidscraw sync` 하면 재크롤링 없이 복구됩니다.",
            )
        else:
            diag.warn("첨부 사진이 없는 글일 수 있습니다 (다른 글도 확인해 보세요)")

    if problems:
        missing = ", ".join(sorted(set(problems)))
        diag.fail(
            f"{kind}: {missing} 을(를) 못 읽었습니다",
            f"위 '한 건의 키' 목록을 보고 kidscraw/models.py 의 후보 키에 추가하세요.",
        )


def _check_download(
    diag: Diagnosis, client: KidsnoteClient, child_id: str, kinds: list[str]
) -> None:
    import tempfile
    from pathlib import Path

    for kind in kinds:
        if kind not in KIND_PATHS:
            continue
        try:
            for raw in client.iter_entries(child_id, kind, page_size=10):
                attachments = [
                    a for a in extract_attachments(raw) if a.media_type == "image"
                ]
                if not attachments:
                    continue
                url = attachments[0].source_url
                with tempfile.TemporaryDirectory() as tmp:
                    dest = Path(tmp) / "probe.jpg"
                    size = client.download(url, dest)
                    header = dest.read_bytes()[:4]
                if size < 1000:
                    diag.warn(
                        f"{kind}: 사진을 받았지만 {size}바이트뿐입니다 "
                        "(원본이 아니라 오류 페이지일 수 있음)"
                    )
                elif not header.startswith((b"\xff\xd8", b"\x89PNG", b"RIFF", b"GIF8")):
                    diag.warn(f"{kind}: 받은 파일이 이미지가 아닌 것 같습니다")
                else:
                    diag.good(f"{kind}: 사진 1장 내려받기 성공 ({size:,}바이트, 원본 화질)")
                return
        except AuthError as exc:
            diag.fail(
                f"사진 접근 거부: {_short(exc)}",
                "사진 URL은 로그인 쿠키가 있어야 열립니다. 세션이 만료됐을 수 있습니다.",
            )
            return
        except KidsnoteError as exc:
            diag.fail(f"사진 다운로드 실패: {_short(exc)}")
            return

    diag.warn("사진이 붙은 글을 찾지 못해 다운로드는 확인하지 못했습니다")


def _path(url: str) -> str:
    return urlparse(url).path or url


def _short(exc: object, limit: int = 120) -> str:
    text = str(exc).replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def format_report(diag: Diagnosis) -> str:
    """붙여 넣기 좋은 형태로. 개인정보는 이미 가려져 있습니다."""
    out = io.StringIO()
    with redirect_stdout(out):
        print(diag.text())
        print()
        if diag.problems:
            print("═══ 문제 요약 ═══")
            for item in diag.problems:
                print(f"  {BAD} {item}")
        else:
            print("═══ 전부 정상입니다 ═══")
            print("  이대로 `kidscraw sync --full` 을 실행하면 됩니다.")
        if diag.hints:
            print()
            print("═══ 다음에 할 일 ═══")
            seen = set()
            for hint in diag.hints:
                if hint in seen:
                    continue
                seen.add(hint)
                print(f"  · {hint}")
    return out.getvalue()
