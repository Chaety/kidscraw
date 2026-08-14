from __future__ import annotations

import json
from pathlib import Path

import pytest
import requests
from requests.cookies import RequestsCookieJar

from kidscraw.client import (
    BASE_URL,
    LOGIN_API_URL,
    AuthError,
    KidsnoteClient,
    KidsnoteError,
    _extract_csrf,
    _find_children,
)

LOGIN_HTML = """
<html><body><form method="post" action="/login/">
<input type="hidden" name="csrfmiddlewaretoken" value="TOKEN123">
<input name="username"><input type="password" name="password">
</form></body></html>
"""


def make_response(
    *, url: str, status: int = 200, body: str = "", content_type: str = "application/json"
) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response.url = url
    response.headers["Content-Type"] = content_type
    response._content = body.encode("utf-8")
    return response


class FakeSession:
    """요청 URL에 따라 미리 정해둔 응답을 돌려주는 가짜 세션."""

    def __init__(self, routes: dict, cookies: dict | None = None):
        self.routes = routes
        self.headers: dict[str, str] = {}
        self.cookies = RequestsCookieJar()
        for name, value in (cookies or {}).items():
            self.cookies.set(name, value, domain="www.kidsnote.com", path="/")
        self.calls: list[tuple[str, str, dict]] = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        for pattern, handler in self.routes.items():
            if pattern in url:
                return handler(url, kwargs) if callable(handler) else handler
        return make_response(url=url, status=404, body="{}")


# ----------------------------------------------------------------------
# 파싱 헬퍼
# ----------------------------------------------------------------------


def test_extract_csrf_both_attribute_orders():
    assert _extract_csrf(LOGIN_HTML) == "TOKEN123"
    reversed_html = '<input value="ABC" name="csrfmiddlewaretoken">'
    assert _extract_csrf(reversed_html) == "ABC"
    assert _extract_csrf("<html></html>") is None


def test_find_children_at_various_depths():
    assert _find_children({"children": [{"id": 1}]}) == [{"id": 1}]
    assert _find_children({"user": {"children": [{"id": 2}]}}) == [{"id": 2}]
    assert _find_children({"a": {"b": {"childs": [{"id": 3}]}}}) == [{"id": 3}]
    assert _find_children({"nope": 1}) is None


# ----------------------------------------------------------------------
# 로그인
# ----------------------------------------------------------------------


ME_JSON = json.dumps({"children": [{"id": 777, "name": "하늘"}]})


def _login_session(login_response, *, me: str = ME_JSON) -> FakeSession:
    """/api/web/login/ 과 me 엔드포인트만 있는 세션."""
    return FakeSession(
        {
            "/api/web/login/": login_response,
            "/me/": make_response(url=f"{BASE_URL}/api/web/me/info/", body=me),
        }
    )


def test_login_posts_json_and_keeps_session_cookie():
    session = _login_session(
        make_response(url=LOGIN_API_URL, body=json.dumps({"success": True}))
    )
    session.cookies.set("sessionid", "abc123", domain="www.kidsnote.com", path="/")

    client = KidsnoteClient(session=session, delay=0)
    client.login("01012345678", "secret")

    post = next(call for call in session.calls if call[0] == "POST")
    assert post[1] == LOGIN_API_URL
    assert post[2]["json"] == {"username": "01012345678", "password": "secret"}
    assert post[2]["headers"]["Content-Type"] == "application/json"
    assert post[2]["headers"]["Origin"] == BASE_URL
    assert client.children()[0]["name"] == "하늘"


def test_login_learns_username_field_from_400_response():
    """서버가 '이 필드가 필요하다'고 알려 주면 그 이름으로 다시 시도한다."""
    calls: list[dict] = []

    def handler(url, kwargs):
        payload = kwargs.get("json") or {}
        calls.append(payload)
        if "user_id" in payload:
            return make_response(url=url, body=json.dumps({"success": True}))
        return make_response(
            url=url,
            status=400,
            body=json.dumps({"user_id": ["This field is required."]}),
        )

    session = _login_session(handler)
    session.cookies.set("sessionid", "abc", domain="www.kidsnote.com", path="/")

    client = KidsnoteClient(session=session, delay=0)
    client.login("01012345678", "secret")

    assert list(calls[0]) == ["username", "password"]      # 먼저 username 으로
    assert calls[1] == {"user_id": "01012345678", "password": "secret"}


def test_login_with_wrong_password_raises_auth_error():
    session = _login_session(
        make_response(
            url=LOGIN_API_URL,
            status=401,
            body=json.dumps({"detail": "아이디 또는 비밀번호를 확인해 주세요."}),
        )
    )
    client = KidsnoteClient(session=session, delay=0)
    with pytest.raises(AuthError, match="확인해 주세요"):
        client.login("01012345678", "wrong")


def test_login_200_without_session_cookie_falls_back_to_form():
    """JSON 로그인이 쿠키를 안 주면 예전 폼 방식으로 물러선다."""
    session = FakeSession(
        {
            "/api/web/login/": make_response(url=LOGIN_API_URL, body="{}"),
            "/kr/login": make_response(
                url=f"{BASE_URL}/kr/login", body=LOGIN_HTML, content_type="text/html"
            ),
            "/login/": make_response(
                url=f"{BASE_URL}/", body="<html>환영합니다</html>", content_type="text/html"
            ),
            "/me/": make_response(url=f"{BASE_URL}/api/web/me/info/", body=ME_JSON),
        }
    )
    client = KidsnoteClient(session=session, delay=0)
    client.login("parent", "secret")

    form_post = next(
        call for call in session.calls if call[0] == "POST" and "data" in call[2]
    )
    assert form_post[2]["data"] == {
        "csrfmiddlewaretoken": "TOKEN123",
        "username": "parent",
        "password": "secret",
    }


def test_login_reports_when_endpoint_is_gone():
    session = FakeSession(
        {
            "/api/web/login/": make_response(url=LOGIN_API_URL, status=404, body="{}"),
            "/login": make_response(
                url=f"{BASE_URL}/kr/login",
                body="<html><body>점검 중</body></html>",
                content_type="text/html",
            ),
        }
    )
    client = KidsnoteClient(session=session, delay=0)
    with pytest.raises(KidsnoteError, match="CSRF"):
        client.login("parent", "secret")


# ----------------------------------------------------------------------
# 데이터 조회
# ----------------------------------------------------------------------


def test_expired_session_is_detected_as_auth_error():
    session = FakeSession(
        {
            "/api/": make_response(
                url=f"{BASE_URL}/kr/login?next=/api/",
                body="<html><body>로그인</body></html>",
                content_type="text/html",
            )
        }
    )
    client = KidsnoteClient(session=session, delay=0)
    with pytest.raises(AuthError, match="세션이 만료"):
        client.get_json(f"{BASE_URL}/api/v1/me/info/")


def test_me_tries_next_endpoint_when_first_is_missing():
    me = json.dumps({"user": {"children": [{"id": 1}]}})
    session = FakeSession(
        {
            "/api/web/me/info/": make_response(
                url=f"{BASE_URL}/api/web/me/info/", status=404, body="{}"
            ),
            "/api/web/me/": make_response(url=f"{BASE_URL}/api/web/me/", body=me),
        }
    )
    client = KidsnoteClient(session=session, delay=0)
    assert client.children() == [{"id": 1}]


def test_iter_entries_follows_pagination():
    page2 = f"{BASE_URL}/api/v1_2/children/777/reports/?page=2"
    responses = {
        "reports/?page=2": make_response(
            url=page2,
            body=json.dumps({"count": 3, "next": None, "results": [{"id": 3}]}),
        ),
        "reports/": make_response(
            url=f"{BASE_URL}/api/v1_2/children/777/reports/",
            body=json.dumps({"count": 3, "next": page2, "results": [{"id": 1}, {"id": 2}]}),
        ),
    }
    session = FakeSession(responses)
    client = KidsnoteClient(session=session, delay=0)

    ids = [item["id"] for item in client.iter_entries("777", "reports", page_size=2)]
    assert ids == [1, 2, 3]

    # 첫 요청은 '이 주소가 맞나' 확인용 (page_size=1), 그다음이 실제 수집
    probe, listing = session.calls[0], session.calls[1]
    assert probe[2]["params"]["page_size"] == 1
    assert listing[2]["params"]["tz"] == "Asia/Seoul"
    assert listing[2]["params"]["page_size"] == 2

    # 한 번 찾은 주소는 기억해 두고 다시 탐색하지 않는다
    before = len(session.calls)
    list(client.iter_entries("777", "reports", page_size=2))
    assert session.calls[before][2]["params"]["page_size"] == 2


def test_iter_entries_stops_at_max_pages():
    url = f"{BASE_URL}/api/v1_2/children/777/reports/"
    counter = {"n": 0}

    def handler(_url, kwargs):
        counter["n"] += 1
        return make_response(
            url=url,
            body=json.dumps({"count": 99, "next": url, "results": [{"id": counter["n"]}]}),
        )

    client = KidsnoteClient(session=FakeSession({"reports/": handler}), delay=0)
    items = list(client.iter_entries("777", "reports", max_pages=3))
    assert len(items) == 3
    assert len({i["id"] for i in items}) == 3


def test_unknown_kind_is_rejected():
    client = KidsnoteClient(session=FakeSession({}), delay=0)
    with pytest.raises(KidsnoteError, match="지원하지 않는 종류"):
        list(client.iter_entries("777", "diaries"))


# ----------------------------------------------------------------------
# 세션 저장
# ----------------------------------------------------------------------


def test_session_roundtrip(tmp_path: Path):
    session = FakeSession({}, cookies={"sessionid": "abc", "csrftoken": "xyz"})
    client = KidsnoteClient(session=session, delay=0)
    path = tmp_path / "session.json"
    client.save_session(path)

    assert json.loads(path.read_text())["cookies"]

    restored = KidsnoteClient(session=FakeSession({}), delay=0)
    assert restored.load_session(path) is True
    assert restored.session.cookies.get("sessionid") == "abc"


def test_load_session_missing_file(tmp_path: Path):
    client = KidsnoteClient(session=FakeSession({}), delay=0)
    assert client.load_session(tmp_path / "nope.json") is False


def test_download_writes_file(tmp_path: Path):
    body = b"\xff\xd8jpeg"
    response = requests.Response()
    response.status_code = 200
    response.url = "https://img.example/a.jpg"
    response._content = body
    response._content_consumed = True
    session = FakeSession({"img.example": response})

    client = KidsnoteClient(session=session, delay=0)
    dest = tmp_path / "a.jpg"
    assert client.download("https://img.example/a.jpg", dest) == len(body)
    assert dest.read_bytes() == body
    assert not (tmp_path / "a.jpg.part").exists()


# ----------------------------------------------------------------------
# 쿠키 로그인 (카카오·네이버 계정용)
# ----------------------------------------------------------------------


def test_parse_cookie_string_accepts_common_shapes():
    from kidscraw.client import parse_cookie_string

    assert parse_cookie_string("sessionid=abc123") == {"sessionid": "abc123"}
    assert parse_cookie_string("sessionid=abc; csrftoken=xyz") == {
        "sessionid": "abc",
        "csrftoken": "xyz",
    }
    assert parse_cookie_string("Cookie: sessionid=abc; foo=bar")["sessionid"] == "abc"
    assert parse_cookie_string(' sessionid = "abc" ') == {"sessionid": "abc"}
    assert parse_cookie_string("sessionid=abc\ncsrftoken=xyz") == {
        "sessionid": "abc",
        "csrftoken": "xyz",
    }
    assert parse_cookie_string("") == {}
    assert parse_cookie_string("쓰레기값") == {}


def test_login_with_cookies_authenticates():
    me = json.dumps({"children": [{"id": 777, "name": "하늘"}]})
    session = FakeSession(
        {"/api/v1/me/info/": make_response(url=f"{BASE_URL}/api/v1/me/info/", body=me)}
    )
    client = KidsnoteClient(session=session, delay=0)
    client.login_with_cookies("sessionid=abc123; csrftoken=xyz")

    assert session.cookies.get("sessionid") == "abc123"
    assert client.children()[0]["id"] == 777


def test_login_with_cookies_requires_sessionid():
    client = KidsnoteClient(session=FakeSession({}), delay=0)
    with pytest.raises(KidsnoteError, match="sessionid"):
        client.login_with_cookies("csrftoken=xyz")


def test_login_with_cookies_rejects_garbage():
    client = KidsnoteClient(session=FakeSession({}), delay=0)
    with pytest.raises(KidsnoteError, match="쿠키를 읽지 못했습니다"):
        client.login_with_cookies("   ")


def test_expired_cookie_gives_actionable_error():
    session = FakeSession(
        {
            "/api/": make_response(
                url=f"{BASE_URL}/kr/login",
                body="<html>로그인</html>",
                content_type="text/html",
            )
        }
    )
    client = KidsnoteClient(session=session, delay=0)
    with pytest.raises(AuthError, match="다시 로그인한 뒤 sessionid"):
        client.login_with_cookies("sessionid=stale")


# ----------------------------------------------------------------------
# JSON API가 안 될 때의 우회로 (로그인된 HTML에서 아이 찾기)
# ----------------------------------------------------------------------

HOME_HTML_WITH_JSON = """
<html><body><script>
window.__BOOTSTRAP__ = {"user":{"id":1},"children":[
  {"id":777,"name":"하늘","cls":{"name":"햇님반"},"tags":["a","b"]},
  {"id":778,"name":"바다","cls":{"name":"달님반"}}
]};
</script></body></html>
"""

HOME_HTML_LINKS_ONLY = """
<html><body>
  <a href="/kr/children/777/reports/">알림장</a>
  <a href="/kr/children/778/albums/">앨범</a>
  <div data-child-id="777"></div>
</body></html>
"""


def _home(html: str) -> FakeSession:
    return FakeSession(
        {
            "/api/": make_response(url=f"{BASE_URL}/api/x", status=404, body="{}"),
            BASE_URL: make_response(url=f"{BASE_URL}/", body=html, content_type="text/html"),
        }
    )


def test_children_fall_back_to_embedded_json():
    client = KidsnoteClient(session=_home(HOME_HTML_WITH_JSON), delay=0)
    children = client.children()

    assert [c["id"] for c in children] == [777, 778]
    assert children[0]["name"] == "하늘"
    assert children[0]["cls"]["name"] == "햇님반"


def test_children_fall_back_to_ids_in_links():
    client = KidsnoteClient(session=_home(HOME_HTML_LINKS_ONLY), delay=0)
    assert client.children() == [{"id": 777}, {"id": 778}]


def test_json_api_wins_over_html_fallback():
    me = json.dumps({"children": [{"id": 1, "name": "API에서옴"}]})
    session = FakeSession(
        {
            "/me/": make_response(url=f"{BASE_URL}/api/web/me/info/", body=me),
            BASE_URL: make_response(
                url=f"{BASE_URL}/", body=HOME_HTML_WITH_JSON, content_type="text/html"
            ),
        }
    )
    client = KidsnoteClient(session=session, delay=0)
    assert client.children()[0]["name"] == "API에서옴"


def test_logged_out_page_yields_no_children():
    client = KidsnoteClient(session=_home(LOGIN_HTML), delay=0)
    assert client.children() == []
    assert client.is_authenticated() is False


def test_balanced_slice_handles_nesting_and_strings():
    from kidscraw.client import _balanced_slice

    text = '{"children":[{"a":[1,2]},{"b":"]잘못된괄호["}]}'
    start = text.index("[")
    assert _balanced_slice(text, start, "[", "]") == '[{"a":[1,2]},{"b":"]잘못된괄호["}]'
    assert _balanced_slice(text, 0, "[", "]") is None
    assert _balanced_slice("[1,2", 0, "[", "]") is None


def test_login_fills_in_required_extra_field():
    """서버가 device 같은 부수 필드를 요구하면 기본값을 채워 재시도한다."""
    bodies: list[dict] = []

    def handler(url, kwargs):
        payload = kwargs.get("json") or {}
        bodies.append(payload)
        if "device" not in payload:
            return make_response(
                url=url, status=400, body=json.dumps({"device": ["This field is required."]})
            )
        return make_response(url=url, body=json.dumps({"success": True}))

    session = _login_session(handler)
    session.cookies.set("sessionid", "abc", domain="www.kidsnote.com", path="/")

    client = KidsnoteClient(session=session, delay=0)
    client.login("01012345678", "secret")

    assert bodies[0] == {"username": "01012345678", "password": "secret"}
    assert bodies[1] == {"username": "01012345678", "password": "secret", "device": "w"}


def test_resolve_kind_url_falls_back_to_next_candidate():
    web_url = f"{BASE_URL}/api/web/children/777/reports/"
    session = FakeSession(
        {
            "/api/v1_2/children/777/reports/": make_response(
                url=f"{BASE_URL}/api/v1_2/children/777/reports/", status=404, body="{}"
            ),
            "/api/web/children/777/reports/": make_response(
                url=web_url, body=json.dumps({"count": 1, "next": None, "results": [{"id": 1}]})
            ),
        }
    )
    client = KidsnoteClient(session=session, delay=0)

    assert client.resolve_kind_url("777", "reports") == web_url
    assert [item["id"] for item in client.iter_entries("777", "reports")] == [1]


def test_resolve_kind_url_reports_every_attempt():
    client = KidsnoteClient(session=FakeSession({}), delay=0)
    with pytest.raises(KidsnoteError) as excinfo:
        client.resolve_kind_url("777", "reports")

    message = str(excinfo.value)
    assert "/api/v1_2/children/{child}/reports/" in message
    assert "/api/web/children/{child}/reports/" in message


# ----------------------------------------------------------------------
# 연결 실패는 '주소가 틀렸다'와 구분한다
# ----------------------------------------------------------------------


class FailingSession(FakeSession):
    def __init__(self, exc: Exception):
        super().__init__({})
        self.exc = exc

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        raise self.exc


def test_proxy_block_is_reported_as_network_error():
    from kidscraw.client import NetworkError

    session = FailingSession(
        requests.exceptions.ProxyError("Tunnel connection failed: 403 Forbidden")
    )
    client = KidsnoteClient(session=session, delay=0)

    with pytest.raises(NetworkError, match="프록시가 막고 있습니다"):
        client.login("01012345678", "secret")

    # 연결이 안 되는데 폼 로그인으로 헛되이 재시도하지 않는다
    assert all(call[1] == LOGIN_API_URL for call in session.calls)


def test_connection_error_mentions_the_host():
    from kidscraw.client import NetworkError

    client = KidsnoteClient(
        session=FailingSession(requests.exceptions.ConnectionError("nope")), delay=0
    )
    with pytest.raises(NetworkError, match="www.kidsnote.com 에 연결하지 못했습니다"):
        client.login("01012345678", "secret")


def test_timeout_is_distinguished():
    from kidscraw.client import NetworkError

    client = KidsnoteClient(
        session=FailingSession(requests.exceptions.ConnectTimeout("slow")), delay=0
    )
    with pytest.raises(NetworkError, match="시간 초과"):
        client.children()


def test_network_error_is_still_a_kidsnote_error():
    """기존 except KidsnoteError 처리 경로가 계속 동작해야 한다."""
    from kidscraw.client import NetworkError

    assert issubclass(NetworkError, KidsnoteError)


# ----------------------------------------------------------------------
# 목록은 '추억보기' 서버(kapi)에서, 반·어린이집 필터 없이
# ----------------------------------------------------------------------

REPORT_WITH_CONTEXT = {
    "id": 1436052366,
    "date_written": "2026-08-14",
    "content": "오늘의 알림장",
    "center": 51043,
    "cls": 386170,
    "child": 5174226,
    "attached_images": [{"id": 1, "original": "https://up-kids-kage.kakao.com/a.jpg"}],
}


def test_kapi_is_tried_first():
    """www 쪽 목록은 현재 반에 묶여 있어 예전 기록이 안 나온다."""
    from kidscraw.client import KAPI_URL

    tried: list[str] = []

    def handler(url, kwargs):
        tried.append(url)
        return make_response(
            url=url, body=json.dumps({"next": None, "results": [REPORT_WITH_CONTEXT]})
        )

    client = KidsnoteClient(session=FakeSession({"/reports/": handler}), delay=0)
    resolved = client.resolve_kind_url("5174226", "reports")

    assert resolved.startswith(KAPI_URL)
    assert resolved == f"{KAPI_URL}/v1_2/children/5174226/reports/"


def test_requests_ask_for_every_enrollment():
    """x-enrollment: -1 이 없으면 지금 다니는 어린이집 기록만 돌아온다."""
    from kidscraw.client import ENROLLMENT_ALL

    session = FakeSession(
        {"/reports/": make_response(url="https://kapi.kidsnote.com/x",
                                    body=json.dumps({"next": None, "results": []}))}
    )
    client = KidsnoteClient(session=session, delay=0)
    list(client.iter_entries("5174226", "reports"))

    for call in session.calls:
        assert call[2]["headers"]["X-Enrollment"] == ENROLLMENT_ALL


def test_requests_carry_a_referer_for_the_other_host():
    session = FakeSession(
        {"/reports/": make_response(url="https://kapi.kidsnote.com/x",
                                    body=json.dumps({"next": None, "results": []}))}
    )
    client = KidsnoteClient(session=session, delay=0)
    client.resolve_kind_url("777", "reports")

    headers = session.calls[0][2]["headers"]
    assert headers["Referer"] == f"{BASE_URL}/"
    assert headers["Origin"] == BASE_URL


def test_class_and_center_are_never_sent():
    """cls/center_id 를 보내면 서버가 '지금 반'만 돌려준다."""
    client = KidsnoteClient(session=FakeSession({}), delay=0)
    client.learn_child_context("5174226", REPORT_WITH_CONTEXT)

    for kind in ("reports", "albums"):
        params = client._list_params("5174226", page_size=30, kind=kind)
        assert "cls" not in params, f"{kind} 요청에 반 필터가 붙었습니다"
        assert "center" not in params, f"{kind} 요청에 어린이집 필터가 붙었습니다"
        assert params["child"] == "5174226"


def test_falls_back_to_www_when_kapi_is_unavailable():
    from kidscraw.client import KAPI_URL

    def handler(url, kwargs):
        if url.startswith(KAPI_URL):
            return make_response(url=url, status=404, body="{}")
        return make_response(url=url, body=json.dumps({"next": None, "results": []}))

    client = KidsnoteClient(session=FakeSession({"/reports/": handler}), delay=0)
    assert client.resolve_kind_url("777", "reports").startswith(BASE_URL)


# ----------------------------------------------------------------------
# 페이지 넘기기: next 는 URL 이 아니라 커서 토큰이다
# ----------------------------------------------------------------------


def test_cursor_token_is_sent_as_a_query_parameter():
    """실전에서 터진 케이스: next 가 base64 커서 토큰으로 온다."""
    token = "cD0yMDI2LTA3LTAyKzA2JTNBNDAlM0EyNi4zOTY2MTMlMkIwMCUzQTAw"
    requests_seen: list[dict] = []

    def handler(url, kwargs):
        params = dict(kwargs.get("params") or {})
        requests_seen.append(params)
        if params.get("page") == token:
            return make_response(
                url=url, body=json.dumps({"next": None, "results": [{"id": 2}]})
            )
        return make_response(
            url=url, body=json.dumps({"next": token, "results": [{"id": 1}]})
        )

    session = FakeSession({"/reports/": handler})
    client = KidsnoteClient(session=session, delay=0)

    ids = [item["id"] for item in client.iter_entries("777", "reports", page_size=20)]
    assert ids == [1, 2]

    second = requests_seen[-1]
    assert second["page"] == token
    assert second["page_size"] == 20        # 나머지 파라미터도 유지되어야 한다
    assert second["tz"] == "Asia/Seoul"
    assert second["child"] == "777"


def test_absolute_next_url_is_still_supported():
    page2 = f"{BASE_URL}/api/v1_2/children/777/reports/?page=2"
    session = FakeSession(
        {
            "page=2": make_response(url=page2, body=json.dumps({"next": None, "results": [{"id": 2}]})),
            "/reports/": make_response(
                url=f"{BASE_URL}/api/v1_2/children/777/reports/",
                body=json.dumps({"next": page2, "results": [{"id": 1}]}),
            ),
        }
    )
    client = KidsnoteClient(session=session, delay=0)
    assert [i["id"] for i in client.iter_entries("777", "reports")] == [1, 2]


def test_relative_next_path_is_supported():
    session = FakeSession(
        {
            "cursor=abc": make_response(
                url=f"{BASE_URL}/x", body=json.dumps({"next": None, "results": [{"id": 2}]})
            ),
            "/reports/": make_response(
                url=f"{BASE_URL}/api/v1_2/children/777/reports/",
                body=json.dumps(
                    {"next": "/api/v1_2/children/777/reports/?cursor=abc", "results": [{"id": 1}]}
                ),
            ),
        }
    )
    client = KidsnoteClient(session=session, delay=0)
    assert [i["id"] for i in client.iter_entries("777", "reports")] == [1, 2]


def test_repeating_cursor_does_not_loop_forever():
    """서버가 같은 커서를 계속 주더라도 멈춰야 한다."""
    calls = {"n": 0}

    def handler(url, kwargs):
        calls["n"] += 1
        assert calls["n"] < 20, "무한 루프에 빠졌습니다"
        return make_response(
            url=url, body=json.dumps({"next": "SAME", "results": [{"id": calls["n"]}]})
        )

    client = KidsnoteClient(session=FakeSession({"/reports/": handler}), delay=0)
    items = list(client.iter_entries("777", "reports"))
    assert len(items) == 2  # 첫 페이지 + 커서로 한 번 더, 그다음 중단


def test_next_request_forms():
    from kidscraw.client import _next_request

    base = f"{BASE_URL}/api/v1_2/children/777/reports/"
    params = {"page_size": 30}

    assert _next_request(base, params, "https://x/y") == ("https://x/y", None)
    assert _next_request(base, params, "/a/b") == (f"{BASE_URL}/a/b", None)
    assert _next_request(base, params, "TOKEN") == (base, {"page_size": 30, "page": "TOKEN"})
    assert _next_request(base, params, "TOKEN", "cursor")[1]["cursor"] == "TOKEN"


def test_albums_use_their_own_api_version():
    """종류마다 API 버전이 다르다 — 알림장 v1_2, 앨범 v1_3."""
    from kidscraw.client import KAPI_URL, KIND_PATH_CANDIDATES

    assert KIND_PATH_CANDIDATES["albums"][0] == KAPI_URL + "/v1_3/children/{child}/albums/"
    assert KIND_PATH_CANDIDATES["reports"][0] == KAPI_URL + "/v1_2/children/{child}/reports/"


def test_album_resolution_picks_v1_3():
    from kidscraw.client import KAPI_URL

    def handler(url, kwargs):
        if "/v1_3/" not in url:
            return make_response(url=url, status=404, body="{}")
        return make_response(url=url, body=json.dumps({"next": None, "results": []}))

    client = KidsnoteClient(session=FakeSession({"/albums/": handler}), delay=0)
    assert client.resolve_kind_url("5174226", "albums") == (
        f"{KAPI_URL}/v1_3/children/5174226/albums/"
    )


# ----------------------------------------------------------------------
# 커서 파라미터 이름 찾아내기
# ----------------------------------------------------------------------


def paged_server(param: str, pages: list[list[int]], token: str = "TOK"):
    """`param` 이라는 이름으로만 페이지가 넘어가는 가짜 서버."""

    def handler(url, kwargs):
        params = dict(kwargs.get("params") or {})
        index = 0
        if params.get(param) == token:
            index = 1
        ids = pages[index]
        nxt = token if index + 1 < len(pages) else None
        return make_response(
            url=url,
            body=json.dumps({"next": nxt, "results": [{"id": i} for i in ids]}),
        )

    return handler


def test_page_is_the_default_cursor_param():
    """실제 키즈노트가 쓰는 이름. 첫 시도에 맞아야 헛걸음이 없다."""
    from kidscraw.client import CURSOR_PARAM

    assert CURSOR_PARAM == "page"


def test_cursor_param_name_is_discovered_when_the_default_fails():
    """서버가 다른 이름을 쓰면 찾아낸다."""
    session = FakeSession({"/reports/": paged_server("c", [[1, 2], [3, 4]])})
    client = KidsnoteClient(session=session, delay=0)

    ids = [item["id"] for item in client.iter_entries("777", "reports")]
    assert ids == [1, 2, 3, 4]
    assert client._cursor_param == "c"


def test_discovered_name_is_reused():
    session = FakeSession({"/reports/": paged_server("c", [[1, 2], [3, 4]])})
    client = KidsnoteClient(session=session, delay=0)
    list(client.iter_entries("777", "reports"))

    session.calls.clear()
    list(client.iter_entries("777", "reports"))
    used = [dict(call[2].get("params") or {}) for call in session.calls]
    assert not any("page" in p and p.get("page") for p in used), "찾은 이름을 두고 또 헤맵니다"


def test_repeated_items_are_never_yielded_twice():
    """서버가 같은 페이지를 또 줘도 같은 글을 두 번 세지 않는다."""

    def stuck(url, kwargs):
        return make_response(
            url=url, body=json.dumps({"next": "TOK", "results": [{"id": 1}, {"id": 2}]})
        )

    client = KidsnoteClient(session=FakeSession({"/reports/": stuck}), delay=0)
    ids = [item["id"] for item in client.iter_entries("777", "reports")]
    assert ids == [1, 2], f"중복이 나왔습니다: {ids}"


def test_gives_up_cleanly_when_no_name_works():
    def stuck(url, kwargs):
        return make_response(
            url=url, body=json.dumps({"next": "TOK", "results": [{"id": 1}]})
        )

    client = KidsnoteClient(session=FakeSession({"/reports/": stuck}), delay=0)
    assert [i["id"] for i in client.iter_entries("777", "reports")] == [1]
