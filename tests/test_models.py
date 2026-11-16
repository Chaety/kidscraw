from kidscraw.models import (
    clean_text,
    extract_attachments,
    normalize_child,
    normalize_entry,
    report_details,
)


def test_clean_text_keeps_line_breaks():
    raw = "<p>오늘은 <b>미술</b> 시간이었어요.<br/>즐거웠습니다.</p><p>내일 봐요&amp;</p>"
    assert clean_text(raw) == "오늘은 미술 시간이었어요.\n즐거웠습니다.\n\n내일 봐요&"


def test_clean_text_plain_passthrough():
    assert clean_text("  안녕하세요  \n\n\n반가워요 ") == "안녕하세요\n\n반가워요"


def test_normalize_entry_typical_report():
    raw = {
        "id": 12345,
        "date_written": "2025-03-04",
        "created": "2025-03-04T09:11:00+09:00",
        "modified": "2025-03-04T09:20:00+09:00",
        "content": "블록놀이를 했어요.",
        "author": {"name": "김선생"},
        "cls": {"name": "햇님반"},
        "attached_images": [
            {"id": 1, "original": "https://img.kidsnote.com/a.jpg", "small": "https://x/s.jpg"},
            {"id": 2, "original": "https://img.kidsnote.com/b.jpg"},
        ],
    }
    entry = normalize_entry("reports", "777", raw)
    assert entry.uid == "reports:12345"
    assert entry.date == "2025-03-04"
    assert entry.author == "김선생"
    assert entry.class_name == "햇님반"
    assert [a.source_url for a in entry.attachments] == [
        "https://img.kidsnote.com/a.jpg",
        "https://img.kidsnote.com/b.jpg",
    ]


def test_normalize_entry_tolerates_alternative_keys():
    raw = {"pk": 9, "date": "2024/12/01", "body": "앨범입니다", "images": ["https://x/1.jpg"]}
    entry = normalize_entry("albums", "1", raw)
    assert entry.entry_id == "9"
    assert entry.date == "2024-12-01"
    assert entry.content == "앨범입니다"
    assert entry.attachments[0].source_url == "https://x/1.jpg"


def test_normalize_entry_survives_empty_payload():
    entry = normalize_entry("reports", "1", {"id": 5})
    assert entry.date == ""
    assert entry.content == ""
    assert entry.attachments == []


def test_attachments_deduplicate_same_url():
    raw = {
        "attached_images": [
            {"original": "https://x/a.jpg"},
            {"original": "https://x/a.jpg"},
        ]
    }
    assert len(extract_attachments(raw)) == 1


def test_attachments_pick_best_quality():
    raw = {"attached_images": [{"small": "https://x/s.jpg", "original": "https://x/o.jpg"}]}
    assert extract_attachments(raw)[0].source_url == "https://x/o.jpg"


def test_report_details():
    raw = {
        "weather": "맑음",
        "sleeping_hours": [{"start_time": "13:00:00", "end_time": "14:30:00"}],
        "emergency_dosage": {"content": "해열제 1회"},
    }
    details = report_details(raw)
    assert details["날씨"] == "맑음"
    assert details["수면"] == "13:00~14:30"
    assert details["투약"] == "해열제 1회"


def test_normalize_child():
    child = normalize_child(
        {"id": 42, "name": "하늘", "center": {"name": "행복어린이집"}, "cls": {"name": "별님반"}}
    )
    assert (child.id, child.name) == ("42", "하늘")
    assert child.center_name == "행복어린이집"
    assert child.class_name == "별님반"


def test_weather_codes_are_korean():
    from kidscraw.models import report_details, weather_label

    assert weather_label("sunny") == "맑음"
    assert weather_label("mostly_cloudy") == "구름 많음"
    assert weather_label("overcast") == "흐림"
    assert weather_label("맑음") == "맑음"
    assert weather_label("strange_code") == "strange code"
    assert report_details({"weather": "partly_cloudy"})["날씨"] == "구름 조금"


def test_characters_no_font_can_draw_are_removed():
    """사용자 정의 영역·미지정 번호·짝 잃은 서로게이트는 '글자 없음' 표시(≣)로 그려진다."""
    from kidscraw.models import clean_text, unprintable_chars

    text = "했습니다. 좋겠습니다.\U000f0001 끝\ud83d"
    assert clean_text(text) == "했습니다. 좋겠습니다. 끝"
    assert len(unprintable_chars(text)) == 3


def test_split_emoji_halves_are_joined_back():
    from kidscraw.models import clean_text

    assert clean_text("웃었어요😊") == "웃었어요\U0001F60A"


def test_ordinary_emoji_and_symbols_are_kept():
    from kidscraw.models import clean_text

    text = "사랑해 ♡ 별 ★ 하트 ❤️ 웃음 😊 ^^"
    assert clean_text(text) == text
