from __future__ import annotations

from pathlib import Path

import pytest

from kidscraw.client import ME_URL_CANDIDATES, KidsnoteError
from kidscraw.doctor import format_report, redact_name, run_doctor, shape

CHILD_NAME = "하늘"
SECRET_TEXT = "오늘 하늘이가 친구를 물었습니다. 부모님께만 조용히 전합니다."


class FakeServer:
    """진단 대상이 되는 가짜 키즈노트."""

    def __init__(self, entries: dict[str, list[dict]], *, me: dict | None = None):
        self.entries = entries
        self.me_payload = me if me is not None else {
            "user": {"id": 1},
            "children": [
                {
                    "id": 777,
                    "name": CHILD_NAME,
                    "center": {"name": "행복어린이집"},
                    "cls": {"name": "햇님반"},
                }
            ],
        }
        self.downloaded: list[str] = []

    def get_json(self, url, params=None):
        if url == ME_URL_CANDIDATES[0]:
            return self.me_payload
        raise KidsnoteError("404")

    def children(self):
        from kidscraw.client import _find_children

        return _find_children(self.me_payload) or []

    def count_entries(self, child_id, kind="reports"):
        return len(self.entries.get(kind, []))

    def iter_entries(self, child_id, kind="reports", *, page_size=30, max_pages=None):
        yield from self.entries.get(kind, [])

    def download(self, url, dest: Path):
        self.downloaded.append(url)
        body = b"\xff\xd8" + b"x" * 40_000
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(body)
        return len(body)


def healthy_report() -> dict:
    return {
        "id": 1234,
        "date_written": "2025-03-04",
        "created": "2025-03-04T09:00:00+09:00",
        "modified": "2025-03-04T09:10:00+09:00",
        "content": SECRET_TEXT,
        "author": {"name": "김민지"},
        "cls": {"name": "햇님반"},
        "attached_images": [
            {"id": 1, "original": "https://img.kidsnote.com/a.jpg", "small": "https://i/s.jpg"}
        ],
    }


# ----------------------------------------------------------------------


def test_healthy_server_has_no_problems():
    server = FakeServer({"reports": [healthy_report()], "albums": []})
    diag = run_doctor(server, samples=1)

    assert diag.problems == []
    report = format_report(diag)
    assert "전부 정상입니다" in report
    assert "사진 키 인식: attached_images" in report
    assert "원본 화질" in report


def test_report_hides_personal_information():
    server = FakeServer({"reports": [healthy_report()]})
    report = format_report(run_doctor(server, samples=1))

    assert SECRET_TEXT not in report
    assert CHILD_NAME not in report
    assert "행복어린이집" not in report
    assert "하○" in report          # 이름은 첫 글자만
    assert "str(" in report          # 본문은 길이만
    assert "url(img.kidsnote.com.jpg)" in report


def test_show_values_opt_in_reveals_content():
    server = FakeServer({"reports": [healthy_report()]})
    report = format_report(run_doctor(server, samples=1, show_values=True))
    assert SECRET_TEXT[:20] in report


def test_renamed_image_key_is_detected_and_suggested():
    renamed = healthy_report()
    renamed["photo_list"] = renamed.pop("attached_images")

    diag = run_doctor(FakeServer({"reports": [renamed]}), samples=1)
    report = format_report(diag)

    assert any("사진 키를 못 찾았습니다" in problem for problem in diag.problems)
    assert "photo_list" in report
    assert "_IMAGE_LIST_KEYS" in report
    assert "reparse" in report


def test_date_falls_back_to_another_key():
    """date_written 이 사라져도 created 로 날짜를 건진다."""
    partial = healthy_report()
    partial.pop("date_written")

    diag = run_doctor(FakeServer({"reports": [partial]}), samples=1)
    assert diag.problems == []
    assert "날짜=2025-03-04" in diag.text()


def test_missing_date_is_reported():
    broken = healthy_report()
    for key in ("date_written", "created", "modified"):
        broken.pop(key)

    diag = run_doctor(FakeServer({"reports": [broken]}), samples=1)
    assert any("날짜" in problem for problem in diag.problems)


def test_image_key_present_but_url_key_unknown():
    broken = healthy_report()
    broken["attached_images"] = [{"id": 1, "hires_link": "https://img.kidsnote.com/a.jpg"}]

    diag = run_doctor(FakeServer({"reports": [broken]}), samples=1)
    assert any("_IMAGE_URL_KEYS" in hint for hint in diag.hints)


def test_no_children_stops_early_with_hint():
    server = FakeServer({}, me={"children": []})
    diag = run_doctor(server, samples=1)

    assert any("아이 목록이 비어" in problem for problem in diag.problems)
    assert any("졸업" in hint for hint in diag.hints)


def test_unknown_me_endpoint_is_reported():
    """API도 안 되고 웹페이지에서도 못 건지면 거기서 멈춘다."""

    class NoMe(FakeServer):
        def get_json(self, url, params=None):
            raise KidsnoteError("404")

        def children(self):
            return []

    diag = run_doctor(NoMe({}), samples=1)
    assert any("내 정보 엔드포인트" in problem for problem in diag.problems)
    assert any("ME_URL_CANDIDATES" in hint for hint in diag.hints)


# ----------------------------------------------------------------------
# shape()
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "value,expected",
    [
        (None, "null"),
        (True, "true"),
        ("안녕하세요", "str(5자)"),
        ("2025-03-04", "date(10자)"),
        ("https://img.kidsnote.com/photo/a.jpg", "url(img.kidsnote.com.jpg)"),
        ([], "[]"),
        ({}, "{}"),
    ],
)
def test_shape_masks_values(value, expected):
    assert shape(value) == expected


def test_shape_of_list_of_dicts_shows_keys_only():
    assert shape([{"original": "https://x/a.jpg", "id": 1}]) == "[1] {id, original}"


def test_redact_name():
    assert redact_name("하늘") == "하○"
    assert redact_name("김민지") == "김○○"
    assert redact_name("") == "(없음)"


def test_doctor_continues_when_only_html_fallback_works():
    """me API가 죽어도 아이를 찾았으면 진단을 계속한다."""

    class NoMeApi(FakeServer):
        def get_json(self, url, params=None):
            raise KidsnoteError("404")

    server = NoMeApi({"reports": [healthy_report()]})
    diag = run_doctor(server, samples=1)
    report = format_report(diag)

    assert "웹페이지에서 아이 1명을 찾았습니다" in report
    assert "reports 목록" in report          # 진단이 멈추지 않았다
    assert any("ME_URL_CANDIDATES" in hint for hint in diag.hints)
    assert diag.problems == []


def test_missing_list_endpoint_shows_every_url_it_tried():
    class NoList(FakeServer):
        def resolve_kind_url(self, child_id, kind):
            raise KidsnoteError(
                f"{kind} 목록 주소를 찾지 못했습니다.\n"
                f"  - /api/v1_2/children/{{child}}/{kind}/: 404\n"
                f"  - /api/web/children/{{child}}/{kind}/: 404"
            )

        def iter_entries(self, child_id, kind="reports", *, page_size=30, max_pages=None):
            raise KidsnoteError("목록 주소를 찾지 못했습니다")

    diag = run_doctor(NoList({}), kinds=["reports"], samples=1)
    report = format_report(diag)

    # 시도한 주소가 한 줄로 뭉개지지 않고 각각 보여야 한다
    assert "시도: /api/v1_2/children/{child}/reports/: 404" in report
    assert "시도: /api/web/children/{child}/reports/: 404" in report
    assert any("KIND_PATH_CANDIDATES" in hint for hint in diag.hints)


def test_resolved_list_url_is_reported():
    class WithUrl(FakeServer):
        def resolve_kind_url(self, child_id, kind):
            return f"https://www.kidsnote.com/api/v1_2/children/{child_id}/{kind}/"

    diag = run_doctor(WithUrl({"reports": [healthy_report()]}), kinds=["reports"], samples=1)
    assert "목록 주소: /api/v1_2/children/777/reports/" in diag.text()


def test_child_without_name_is_not_shown_as_a_fake_name():
    server = FakeServer({}, me={"children": [{"id": 777}]})
    report = format_report(run_doctor(server, samples=1))

    assert "이름=(못 찾음)" in report
    assert "이○○○" not in report      # '이름없음' 자리표시자가 이름처럼 보이면 안 된다


def test_empty_album_list_with_nonzero_count_explains_why():
    """count 는 있는데 목록이 비면, center/cls 가 빠졌을 가능성을 알려 준다."""

    class EmptyAlbums(FakeServer):
        def count_entries(self, child_id, kind="reports"):
            return 1

        def iter_entries(self, child_id, kind="reports", *, page_size=30, max_pages=None):
            return iter(())

    diag = run_doctor(EmptyAlbums({}), kinds=["albums"], samples=1)
    report = format_report(diag)

    assert "count=1" in report
    assert any("center" in hint and "cls" in hint for hint in diag.hints)


def test_genuinely_empty_list_is_not_alarming():
    class NoAlbums(FakeServer):
        def count_entries(self, child_id, kind="reports"):
            return 0

        def iter_entries(self, child_id, kind="reports", *, page_size=30, max_pages=None):
            return iter(())

    diag = run_doctor(NoAlbums({}), kinds=["albums"], samples=1)
    assert "원래 없는 것일 수 있습니다" in diag.text()
    assert diag.problems == []


def test_doctor_teaches_the_client_center_and_class():
    """알림장을 훑으면서 배운 center/cls 가 뒤의 앨범 요청에 쓰여야 한다."""
    learned: list[tuple[str, dict]] = []

    class Learning(FakeServer):
        def learn_child_context(self, child_id, raw):
            learned.append((child_id, raw))

    report = healthy_report() | {"center": 51043, "cls": 386170}
    run_doctor(Learning({"reports": [report]}), kinds=["reports"], samples=1)

    assert learned and learned[0][1]["center"] == 51043
