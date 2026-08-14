from __future__ import annotations

import json
from pathlib import Path

import pytest
import requests
from requests.cookies import RequestsCookieJar

from kidscraw.client import (
    BASE_URL,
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


def test_login_posts_csrf_token_and_credentials():
    me = json.dumps({"children": [{"id": 777, "name": "하늘"}]})
    session = FakeSession(
        {
            "/kr/login": make_response(
                url=f"{BASE_URL}/kr/login", body=LOGIN_HTML, content_type="text/html"
            ),
            "/login/": make_response(
                url=f"{BASE_URL}/", body="<html>환영합니다</html>", content_type="text/html"
            ),
            "/api/v1/me/info/": make_response(url=f"{BASE_URL}/api/v1/me/info/", body=me),
        }
    )
    client = KidsnoteClient(session=session, delay=0)
    client.login("parent", "secret")

    post = next(call for call in session.calls if call[0] == "POST")
    assert post[2]["data"] == {
        "csrfmiddlewaretoken": "TOKEN123",
        "username": "parent",
        "password": "secret",
    }
    assert client.children()[0]["name"] == "하늘"


def test_login_with_wrong_password_raises_auth_error():
    session = FakeSession(
        {
            "/kr/login": make_response(
                url=f"{BASE_URL}/kr/login", body=LOGIN_HTML, content_type="text/html"
            ),
            "/login/": make_response(
                url=f"{BASE_URL}/login/",
                body=LOGIN_HTML + '<p class="error">비밀번호가 올바르지 않습니다</p>',
                content_type="text/html",
            ),
        }
    )
    client = KidsnoteClient(session=session, delay=0)
    with pytest.raises(AuthError, match="아이디 또는 비밀번호"):
        client.login("parent", "wrong")


def test_login_without_csrf_token_is_reported_clearly():
    session = FakeSession(
        {
            "/login": make_response(
                url=f"{BASE_URL}/kr/login",
                body="<html><body>점검 중</body></html>",
                content_type="text/html",
            )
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
            "/api/v1/me/info/": make_response(
                url=f"{BASE_URL}/api/v1/me/info/", status=404, body="{}"
            ),
            "/api/v1/me/info": make_response(url=f"{BASE_URL}/api/v1/me/info", body=me),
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

    first_call = session.calls[0]
    assert first_call[2]["params"]["tz"] == "Asia/Seoul"
    assert first_call[2]["params"]["page_size"] == 2


def test_iter_entries_stops_at_max_pages():
    url = f"{BASE_URL}/api/v1_2/children/777/reports/"
    session = FakeSession(
        {
            "reports/": make_response(
                url=url, body=json.dumps({"count": 99, "next": url, "results": [{"id": 1}]})
            )
        }
    )
    client = KidsnoteClient(session=session, delay=0)
    items = list(client.iter_entries("777", "reports", max_pages=3))
    assert len(items) == 3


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
            "/api/v1/me/info/": make_response(url=f"{BASE_URL}/api/v1/me/info/", body=me),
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
