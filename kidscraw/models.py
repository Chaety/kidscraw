"""서버 응답 → 내부 표현 정규화.

키즈노트는 공개 API가 아니라서 필드명이 바뀔 수 있습니다. 그래서 여기서는
"이 키가 없으면 저 키" 식으로 여러 후보를 훑고, 못 찾아도 예외를 던지지 않습니다.
원본 JSON은 storage 에 통째로 남기므로 나중에 재크롤링 없이 다시 파싱할 수 있습니다.
"""

from __future__ import annotations

import html as html_module
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

# ----------------------------------------------------------------------
# 키 후보들
# ----------------------------------------------------------------------

_DATE_KEYS = ("date_written", "date", "created", "date_created", "modified")
_CONTENT_KEYS = ("content", "body", "text", "memo", "description")
_TITLE_KEYS = ("title", "subject", "name")
_IMAGE_LIST_KEYS = ("attached_images", "attached_pictures", "images", "pictures", "photos")
_VIDEO_LIST_KEYS = ("attached_video", "attached_videos", "videos")
_FILE_LIST_KEYS = ("attached_files", "files", "attachments")
_IMAGE_URL_KEYS = ("original", "large", "big", "medium", "url", "src", "small", "thumbnail")
_VIDEO_URL_KEYS = ("original", "high", "url", "src", "video")


@dataclass
class Child:
    id: str
    name: str
    center_name: str = ""
    class_name: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class Attachment:
    index: int
    media_type: str  # image | video | file
    source_url: str
    filename: str = ""


@dataclass
class Entry:
    uid: str  # "reports:12345"
    kind: str
    entry_id: str
    child_id: str
    date: str  # YYYY-MM-DD
    created: str
    modified: str
    title: str
    content: str
    author: str
    class_name: str
    attachments: list[Attachment] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)


# ----------------------------------------------------------------------
# 정규화
# ----------------------------------------------------------------------


def normalize_child(raw: dict[str, Any]) -> Child:
    return Child(
        id=str(_first(raw, ("id", "child_id", "pk")) or ""),
        name=str(_first(raw, ("name", "nickname", "child_name")) or "이름없음"),
        center_name=_nested_name(raw, ("center", "enrollment", "kindergarten")),
        class_name=_nested_name(raw, ("cls", "class", "class_name")),
        raw=raw,
    )


def normalize_entry(kind: str, child_id: str, raw: dict[str, Any]) -> Entry:
    entry_id = str(_first(raw, ("id", "pk")) or "")
    created = _as_text(_first(raw, ("created", "date_created", "created_at")))
    modified = _as_text(_first(raw, ("modified", "modified_at", "updated")))
    date = _to_date(_first(raw, _DATE_KEYS)) or _to_date(created) or ""

    return Entry(
        uid=f"{kind}:{entry_id}",
        kind=kind,
        entry_id=entry_id,
        child_id=str(child_id),
        date=date,
        created=created,
        modified=modified,
        title=_as_text(_first(raw, _TITLE_KEYS)),
        content=clean_text(_as_text(_first(raw, _CONTENT_KEYS))),
        author=_author_name(raw),
        class_name=_nested_name(raw, ("cls", "class", "class_name")),
        attachments=extract_attachments(raw),
        raw=raw,
    )


def extract_attachments(raw: dict[str, Any]) -> list[Attachment]:
    items: list[Attachment] = []

    for key in _IMAGE_LIST_KEYS:
        for entry in _as_list(raw.get(key)):
            url = _pick_url(entry, _IMAGE_URL_KEYS)
            if url:
                items.append(Attachment(len(items), "image", url, _filename_of(entry)))
        if items:
            break

    for key in _VIDEO_LIST_KEYS:
        for entry in _as_list(raw.get(key)):
            url = _pick_url(entry, _VIDEO_URL_KEYS)
            if url:
                items.append(Attachment(len(items), "video", url, _filename_of(entry)))

    for key in _FILE_LIST_KEYS:
        for entry in _as_list(raw.get(key)):
            url = _pick_url(entry, ("source", "url", "file", "original"))
            if url:
                items.append(Attachment(len(items), "file", url, _filename_of(entry)))

    # 같은 URL이 두 번 잡히는 경우 제거 (순서 유지)
    seen: set[str] = set()
    deduped: list[Attachment] = []
    for item in items:
        if item.source_url in seen:
            continue
        seen.add(item.source_url)
        item.index = len(deduped)
        deduped.append(item)
    return deduped


def report_details(raw: dict[str, Any]) -> dict[str, str]:
    """알림장의 부가 정보(날씨, 수면, 식사, 투약 등)를 사람이 읽을 형태로."""
    out: dict[str, str] = {}
    weather = _as_text(raw.get("weather"))
    if weather:
        out["날씨"] = weather_label(weather)

    sleeping = raw.get("sleeping_hours") or raw.get("sleeping")
    text = _summarize_periods(sleeping)
    if text:
        out["수면"] = text

    for key, label in (
        ("meals", "식사"),
        ("meal", "식사"),
        ("bowel", "배변"),
        ("bowel_movements", "배변"),
    ):
        text = _summarize_periods(raw.get(key))
        if text:
            out.setdefault(label, text)

    dosage = raw.get("emergency_dosage") or raw.get("dosage")
    text = _as_text(dosage if not isinstance(dosage, dict) else dosage.get("content"))
    if text:
        out["투약"] = text

    return out


# 키즈노트는 날씨를 영어 코드로 준다 (sunny, mostly_cloudy ...)
WEATHER_LABELS = {
    "sunny": "맑음",
    "clear": "맑음",
    "partly_cloudy": "구름 조금",
    "mostly_cloudy": "구름 많음",
    "cloudy": "흐림",
    "overcast": "흐림",
    "rain": "비",
    "rainy": "비",
    "shower": "소나기",
    "showers": "소나기",
    "snow": "눈",
    "snowy": "눈",
    "sleet": "진눈깨비",
    "fog": "안개",
    "foggy": "안개",
    "dust": "황사",
    "yellow_dust": "황사",
    "fine_dust": "미세먼지",
    "windy": "바람",
    "thunder": "천둥번개",
    "thunderstorm": "천둥번개",
    "hot": "더움",
    "cold": "추움",
}


def weather_label(value: str) -> str:
    """날씨 코드를 한국어로. 모르는 코드는 밑줄만 띄어 그대로 둔다."""
    key = value.strip().lower().replace("-", "_").replace(" ", "_")
    return WEATHER_LABELS.get(key, value.replace("_", " "))


# ----------------------------------------------------------------------
# 텍스트 유틸
# ----------------------------------------------------------------------

_BR_RE = re.compile(r"<\s*br\s*/?\s*>", re.I)
_PARA_END_RE = re.compile(r"</\s*(p|div|h[1-6]|blockquote)\s*>", re.I)
_BLOCK_END_RE = re.compile(r"</\s*(li|tr|ul|ol)\s*>", re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_MULTI_BLANK_RE = re.compile(r"\n{3,}")


# 어떤 글꼴로도 그릴 수 없는 글자: 사용자 정의 영역(Co), 아직 정해지지 않은
# 번호(Cn), 짝 잃은 서로게이트(Cs). 이런 글자는 브라우저·PDF 가 '글자 없음'
# 표시(Pretendard 에서는 가로줄 몇 개 ≣)를 그려 버린다.
_UNPRINTABLE = {"Co", "Cn", "Cs"}


def _repair_surrogates(text: str) -> str:
    """이모지가 반쪽 둘(서로게이트 짝)로 쪼개져 오면 다시 한 글자로 붙인다."""
    if not any("\ud800" <= ch <= "\udfff" for ch in text):
        return text
    try:
        return text.encode("utf-16", "surrogatepass").decode("utf-16")
    except UnicodeError:
        return text


def unprintable_chars(value: str) -> list[str]:
    """그릴 수 없어서 빼게 될 글자들 (진단·안내용)."""
    text = _repair_surrogates(value or "")
    return [ch for ch in text if unicodedata.category(ch) in _UNPRINTABLE]


def strip_unprintable(value: str) -> str:
    text = _repair_surrogates(value or "")
    return "".join(ch for ch in text if unicodedata.category(ch) not in _UNPRINTABLE)


def clean_text(value: str) -> str:
    """알림장 본문에서 HTML 흔적을 걷어내되 줄바꿈은 살린다."""
    if not value:
        return ""
    text = strip_unprintable(value)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if "<" in text:
        text = _BR_RE.sub("\n", text)
        text = _PARA_END_RE.sub("\n\n", text)
        text = _BLOCK_END_RE.sub("\n", text)
        text = _TAG_RE.sub("", text)
    text = html_module.unescape(text)
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return _MULTI_BLANK_RE.sub("\n\n", text).strip()


def _first(raw: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = raw.get(key)
        if value not in (None, "", [], {}):
            return value
    return None


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        for key in ("name", "title", "content", "text"):
            if isinstance(value.get(key), str):
                return value[key].strip()
    return ""


def _as_list(value: Any) -> list[Any]:
    if value in (None, "", [], {}):
        return []
    if isinstance(value, list):
        return value
    return [value]


def _pick_url(entry: Any, keys: tuple[str, ...]) -> str:
    if isinstance(entry, str):
        return entry if entry.startswith("http") else ""
    if not isinstance(entry, dict):
        return ""
    for key in keys:
        value = entry.get(key)
        if isinstance(value, str) and value.startswith("http"):
            return value
        if isinstance(value, dict):
            nested = _pick_url(value, keys)
            if nested:
                return nested
    return ""


def _filename_of(entry: Any) -> str:
    if isinstance(entry, dict):
        for key in ("filename", "name", "original_filename", "title"):
            value = entry.get(key)
            if isinstance(value, str) and value:
                return value
    return ""


def _nested_name(raw: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = raw.get(key)
        if isinstance(value, str) and value:
            return value
        if isinstance(value, dict):
            name = _as_text(value)
            if name:
                return name
    # {..._name: "..."} 형태도 훑는다.
    for key in keys:
        value = raw.get(f"{key}_name")
        if isinstance(value, str) and value:
            return value
    return ""


def _author_name(raw: dict[str, Any]) -> str:
    for key in ("author_name", "teacher_name", "writer_name"):
        value = raw.get(key)
        if isinstance(value, str) and value:
            return value
    for key in ("author", "teacher", "writer", "user"):
        value = raw.get(key)
        if isinstance(value, dict):
            name = _as_text(value)
            if name:
                return name
        elif isinstance(value, str) and value and not value.isdigit():
            return value
    return ""


def _summarize_periods(value: Any) -> str:
    """[{start_time, end_time}] / [{name, ...}] 같은 목록을 한 줄로 요약."""
    entries = _as_list(value)
    parts: list[str] = []
    for entry in entries:
        if isinstance(entry, str):
            if entry.strip():
                parts.append(entry.strip())
            continue
        if not isinstance(entry, dict):
            continue
        start = _as_text(entry.get("start_time") or entry.get("start"))
        end = _as_text(entry.get("end_time") or entry.get("end"))
        if start or end:
            parts.append(f"{start[:5]}~{end[:5]}".strip("~"))
            continue
        text = _as_text(entry)
        if text:
            parts.append(text)
    return ", ".join(parts)


def to_date_string(value: Any) -> str:
    return _to_date(value) or ""


def _to_date(value: Any) -> str:
    text = _as_text(value)
    if not text:
        return ""
    match = re.search(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", text)
    if match:
        year, month, day = match.groups()
        return f"{year}-{int(month):02d}-{int(day):02d}"
    return ""
