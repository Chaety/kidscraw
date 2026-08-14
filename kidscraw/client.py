"""키즈노트 웹 클라이언트.

키즈노트 안드로이드 앱과 웹(www.kidsnote.com)은 같은 백엔드를 씁니다.
웹에 로그인하면 Django 세션 쿠키가 생기고, 그 쿠키로 앱이 쓰는 것과 동일한
JSON API(/api/v1_2/...)를 호출할 수 있습니다. 이 모듈은 그 과정을 담당합니다.

설계 원칙: **서버 응답의 필드명을 믿지 않는다.**
키즈노트는 공개 API가 아니라서 필드가 바뀔 수 있습니다. 그래서 이 클라이언트는
원본 JSON을 그대로 돌려주고, 정규화(models.py)는 여러 키 후보를 시도합니다.
"""

from __future__ import annotations

import json
import logging
import re
import time
from urllib.parse import urlsplit
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import requests

log = logging.getLogger(__name__)

BASE_URL = "https://www.kidsnote.com"

# '추억보기'가 쓰는 별도 API 서버.
#   https://kapi.kidsnote.com/v1_2/children/{id}/reports/?page_size=..&tz=..&child=..
# www 쪽 목록은 현재 등록(어린이집·반)에 묶여 있어서 이전 학기·이전 어린이집
# 기록이 아예 안 나온다. kapi 쪽은 아이의 전체 기록을 준다.
# 세션 쿠키가 Domain=.kidsnote.com 이라 같은 로그인으로 그대로 통한다.
KAPI_URL = "https://kapi.kidsnote.com"

# 어느 등록(어린이집 다닌 기간)의 기록을 볼지. -1 = 전부.
# 이 헤더가 없으면 서버가 현재 등록만 돌려줘서 이전 어린이집·학기 기록이
# 통째로 빠진다. 웹의 '추억보기'가 바로 이 값을 쓴다.
ENROLLMENT_ALL = "-1"

# 현재 웹이 쓰는 로그인: JSON 본문을 POST 하면 sessionid 쿠키가 내려온다.
#   POST /api/web/login/   Content-Type: application/json   → 200 + Set-Cookie: sessionid=...
LOGIN_API_URL = f"{BASE_URL}/api/web/login/"

# 예전 방식(Django 폼 + CSRF). JSON 로그인이 막히면 이쪽으로 물러선다.
LOGIN_PAGE_URLS = (f"{BASE_URL}/kr/login", f"{BASE_URL}/login/", f"{BASE_URL}/login")
LOGIN_POST_URL = f"{BASE_URL}/login/"
ROLE_POST_URL = f"{BASE_URL}/accounts/role/name/"

# 아이디를 담는 필드 이름 후보. 서버가 400으로 알려주면 그 이름을 우선 쓴다.
USERNAME_FIELDS = ("username", "user_id", "login_id", "email", "phone")

# 로그인 본문에 더 필요할 수 있는 부수 필드. 서버가 "필수"라고 하면 채워 넣는다.
# (웹 클라이언트가 device=w, country=KR 같은 값을 함께 보내는 것을 관찰)
LOGIN_EXTRA_DEFAULTS = {
    "device": "w",
    "platform": "web",
    "country": "KR",
    "keep_login": False,
    "remember": False,
    "auto_login": False,
}

# 아이 목록/내 정보를 주는 엔드포인트 후보. 위에서부터 시도한다.
# 로그인이 /api/web/ 아래 있으므로 web 계열을 먼저 본다.
ME_URL_CANDIDATES = (
    f"{BASE_URL}/api/web/me/info/",
    f"{BASE_URL}/api/web/me/",
    f"{BASE_URL}/api/v1/me/info/",
    f"{BASE_URL}/api/v1/me/info",
    f"{BASE_URL}/api/v1_2/me/info/",
    f"{BASE_URL}/api/v1/me/",
)

# 종류별 목록 엔드포인트 후보. {child} 자리에 아이 ID가 들어간다.
# 실제로 되는 것 하나를 찾아 기억해 두고 계속 쓴다.
# kapi(추억보기)를 먼저 본다 — 전체 기록이 거기 있다.
KIND_PATH_CANDIDATES = {
    # API 버전이 종류마다 다르다. 알림장은 v1_2, 앨범은 v1_3 을 쓰는 것을 확인했다.
    "reports": (
        KAPI_URL + "/v1_2/children/{child}/reports/",
        KAPI_URL + "/v1_3/children/{child}/reports/",
        KAPI_URL + "/v1/children/{child}/reports/",
        "/api/v1_2/children/{child}/reports/",
        "/api/web/children/{child}/reports/",
        "/api/v1/children/{child}/reports/",
    ),
    "albums": (
        KAPI_URL + "/v1_3/children/{child}/albums/",
        KAPI_URL + "/v1_2/children/{child}/albums/",
        KAPI_URL + "/v1/children/{child}/albums/",
        "/api/v1_2/children/{child}/albums/",
        "/api/web/children/{child}/albums/",
        "/api/v1/children/{child}/albums/",
    ),
    "notices": (
        KAPI_URL + "/v1_2/children/{child}/notices/",
        KAPI_URL + "/v1_3/children/{child}/notices/",
        "/api/v1_2/children/{child}/notices/",
        "/api/web/children/{child}/notices/",
    ),
}
KIND_PATHS = {kind: paths[0] for kind, paths in KIND_PATH_CANDIDATES.items()}

# 다음 페이지를 가리키는 커서를 담는 쿼리 파라미터.
#   ?page=cD0yMDI2LTA3LTMwKzA2JTNBMDIlM0EwNy44Mjc1NDUlMkIwMCUzQTAw&page_size=12&...
# 토큰 자체는 Django REST 커서 형식(p=<시각>)인데 이름은 'cursor' 가 아니라 'page' 다.
# 그래도 서버가 바뀔 수 있으니, 넘어가지 않으면 다른 이름을 시도한다.
CURSOR_PARAM = "page"
CURSOR_PARAM_CANDIDATES = ("page", "cursor", "c", "next", "next_cursor", "offset")

# 어린이집(center)·반(cls) 을 함께 보내면 서버가 '지금 반'으로 걸러 버린다.
# 추억보기(kapi)는 이 값 없이 아이의 전체 기록을 주므로 아무 데도 붙이지 않는다.
KINDS_NEEDING_CONTEXT: set[str] = set()

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)


class KidsnoteError(Exception):
    """키즈노트 통신 중 발생한 일반 오류."""


class AuthError(KidsnoteError):
    """로그인이 안 되었거나 세션이 만료된 상태."""


class NetworkError(KidsnoteError):
    """서버에 닿지도 못한 상태 (연결 끊김, 프록시 차단, DNS 실패 등).

    '주소가 틀렸다'와 '연결이 안 된다'는 원인이 전혀 다르므로 구분한다.
    연결 문제일 때 엉뚱한 폴백을 타면 진짜 원인이 가려진다.
    """


class KidsnoteClient:
    def __init__(
        self,
        *,
        timezone: str = "Asia/Seoul",
        timeout: float = 30.0,
        delay: float = 0.4,
        session: requests.Session | None = None,
    ) -> None:
        self.timezone = timezone
        self.timeout = timeout
        self.delay = delay
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "User-Agent": USER_AGENT,
                "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8",
            }
        )
        self._last_request = 0.0
        self._me_cache: dict[str, Any] | None = None
        self._kind_urls: dict[tuple[str, str], str] = {}
        self._child_context: dict[str, dict[str, Any]] = {}
        self._cursor_param: str | None = None

    # ------------------------------------------------------------------
    # 저수준 요청
    # ------------------------------------------------------------------

    def _throttle(self) -> None:
        if self.delay <= 0:
            return
        elapsed = time.monotonic() - self._last_request
        if elapsed < self.delay:
            time.sleep(self.delay - elapsed)

    def _request(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        self._throttle()
        kwargs.setdefault("timeout", self.timeout)
        try:
            resp = self.session.request(method, url, **kwargs)
        except requests.RequestException as exc:
            raise NetworkError(_network_reason(exc, url)) from exc
        finally:
            self._last_request = time.monotonic()
        return resp

    def get_json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        """JSON을 받아온다. 로그인 페이지 HTML이 오면 AuthError."""
        # kapi 는 다른 출처라 Referer/Origin 을 보고 막는 경우가 있다.
        resp = self._request(
            "GET",
            url,
            params=params,
            headers={
                "Accept": "application/json, text/plain, */*",
                "Referer": f"{BASE_URL}/",
                "Origin": BASE_URL,
                # 전체 기록을 달라는 표시. 빼면 지금 다니는 곳만 나온다.
                "X-Enrollment": ENROLLMENT_ALL,
            },
        )
        if resp.status_code in (401, 403):
            raise AuthError(f"인증 실패 ({resp.status_code}): {url}")
        if resp.status_code == 404:
            raise KidsnoteError(f"엔드포인트를 찾을 수 없습니다 (404): {url}")
        resp.raise_for_status()

        ctype = resp.headers.get("Content-Type", "")
        if "json" not in ctype.lower():
            # 세션이 끊기면 로그인 페이지 HTML로 리다이렉트된다.
            if "login" in resp.url or "<html" in resp.text[:400].lower():
                raise AuthError(
                    "세션이 만료된 것 같습니다. `kidscraw login` 으로 다시 로그인하세요."
                )
            raise KidsnoteError(f"JSON이 아닌 응답: {url} ({ctype})")
        try:
            return resp.json()
        except ValueError as exc:
            raise KidsnoteError(f"JSON 파싱 실패: {url}") from exc

    # ------------------------------------------------------------------
    # 로그인
    # ------------------------------------------------------------------

    def _csrf_token(self) -> str | None:
        return self.session.cookies.get("csrftoken")

    def _load_login_page(self) -> str:
        last_error: Exception | None = None
        for url in LOGIN_PAGE_URLS:
            try:
                resp = self._request("GET", url)
            except KidsnoteError as exc:
                last_error = exc
                continue
            if resp.ok and "<html" in resp.text[:2000].lower():
                return resp.text
            last_error = KidsnoteError(f"{url} → HTTP {resp.status_code}")
        raise KidsnoteError(f"로그인 페이지를 열 수 없습니다: {last_error}")

    def login(self, username: str, password: str, *, role: str | None = None) -> None:
        """JSON API로 로그인하고, 막히면 예전 폼 방식으로 물러선다."""
        try:
            self._login_json(username, password)
        except (AuthError, NetworkError):
            raise  # 자격증명 문제도, 연결 문제도 폼으로 재시도해서 될 일이 아니다
        except KidsnoteError as exc:
            log.info("JSON 로그인 실패(%s), 폼 로그인으로 재시도합니다", exc)
            self._login_form(username, password, role=role)
        else:
            if role:
                self._maybe_select_role(role)

        if not self.is_authenticated():
            raise AuthError(
                "로그인 요청은 통과했지만 아이 정보를 읽지 못했습니다.\n"
                "  · 키즈노트 웹에서 로그인 후 추가 단계(역할 선택 등)가 있는지 확인해 주세요.\n"
                '    있다면 config.toml 에 role = "father" 또는 "mother" 를 넣어 보세요.\n'
                "  · 그래도 안 되면 `kidscraw doctor` 로 어느 단계에서 막히는지 확인할 수 있습니다."
            )

    def _login_json(self, username: str, password: str) -> None:
        """POST /api/web/login/ 에 JSON을 보내고 sessionid 쿠키를 받는다.

        아이디 필드 이름이 확실하지 않아서 'username' 으로 먼저 던지는데,
        Django REST 는 필드가 틀리면 400 응답 본문에 기대하는 필드 이름을 담아 준다.
        그걸 읽어서 한 번 더 시도하므로 대개 두 번 안에 맞는다.
        """
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "Origin": BASE_URL,
            "Referer": f"{BASE_URL}/",
        }
        tried: list[str] = []
        candidates = list(USERNAME_FIELDS)
        extras: dict[str, Any] = {}  # 서버가 필수라고 한 부수 필드

        while candidates:
            field = candidates.pop(0)
            if field in tried:
                continue
            tried.append(field)

            body = {field: username, "password": password, **extras}
            resp = self._request("POST", LOGIN_API_URL, json=body, headers=headers)

            if resp.status_code == 200:
                if not self._session_cookie():
                    raise KidsnoteError(
                        "로그인 응답은 200인데 sessionid 쿠키가 오지 않았습니다."
                    )
                log.debug("JSON 로그인 성공 (아이디 필드: %s)", field)
                self._me_cache = None
                return

            if resp.status_code in (401, 403):
                raise AuthError(
                    f"아이디 또는 비밀번호가 올바르지 않습니다. {_api_message(resp)}".strip()
                )

            if resp.status_code == 400:
                message = _api_message(resp)
                hinted = _missing_field_names(resp)
                learned = False

                for name in hinted:
                    if name == "password":
                        continue
                    if name in LOGIN_EXTRA_DEFAULTS and name not in extras:
                        # device 같은 부수 필드는 기본값을 채워 넣고 같은 이름으로 재시도
                        extras[name] = LOGIN_EXTRA_DEFAULTS[name]
                        tried.remove(field)
                        candidates.insert(0, field)
                        learned = True
                        log.debug("로그인 본문에 %s=%r 를 추가합니다", name, extras[name])
                    elif name not in tried:
                        # 그 외에는 아이디를 담을 필드 이름으로 본다
                        candidates.insert(0, name)
                        learned = True

                if not learned and not candidates:
                    raise AuthError(
                        f"로그인이 거부되었습니다. {message}".strip()
                        or "로그인이 거부되었습니다."
                    )
                continue

            if resp.status_code == 404:
                raise KidsnoteError(f"{LOGIN_API_URL} 가 없습니다 (404)")

            raise KidsnoteError(
                f"로그인 응답이 예상과 다릅니다 (HTTP {resp.status_code}) {_api_message(resp)}".strip()
            )

        raise AuthError(
            "아이디를 담을 필드 이름을 찾지 못했습니다 (시도: " + ", ".join(tried) + ").\n"
            "브라우저 개발자도구 Network → /api/web/login/ → Payload 에서 필드 이름을 확인해 "
            "kidscraw/client.py 의 USERNAME_FIELDS 에 추가해 주세요."
        )

    def _session_cookie(self) -> str | None:
        for name in ("sessionid", "session_id"):
            value = self.session.cookies.get(name)
            if value:
                return value
        return None

    def _login_form(self, username: str, password: str, *, role: str | None = None) -> None:
        html = self._load_login_page()
        token = _extract_csrf(html) or self._csrf_token()
        if not token:
            raise KidsnoteError(
                "로그인 페이지에서 CSRF 토큰을 찾지 못했습니다. "
                "키즈노트 웹 로그인 방식이 바뀌었을 수 있습니다."
            )

        payload = {
            "csrfmiddlewaretoken": token,
            "username": username,
            "password": password,
        }
        resp = self._request(
            "POST",
            LOGIN_POST_URL,
            data=payload,
            headers={"Referer": LOGIN_PAGE_URLS[0], "Origin": BASE_URL},
            allow_redirects=True,
        )
        if not resp.ok:
            raise AuthError(f"로그인 요청 실패 (HTTP {resp.status_code})")

        # 로그인 실패 시 다시 로그인 폼이 내려온다.
        body = resp.text
        if "csrfmiddlewaretoken" in body and _looks_like_login_form(body):
            reason = _extract_error_message(body)
            raise AuthError(f"아이디 또는 비밀번호가 올바르지 않습니다. {reason}".strip())

        # 일부 계정은 로그인 직후 '역할(엄마/아빠)' 선택 화면을 거친다.
        if role and ("/accounts/role" in resp.url or "role" in body[:5000]):
            self._select_role(role, resp.text)

        self._me_cache = None

    def _maybe_select_role(self, nickname: str) -> None:
        """JSON 로그인 뒤에도 역할 선택이 남아 있으면 처리한다."""
        try:
            resp = self._request("GET", f"{BASE_URL}/")
        except KidsnoteError:
            return
        if "/accounts/role" in resp.url:
            self._select_role(nickname, resp.text)

    def _select_role(self, nickname: str, page_html: str) -> None:
        token = _extract_csrf(page_html) or self._csrf_token()
        self._request(
            "POST",
            ROLE_POST_URL,
            data={"csrfmiddlewaretoken": token, "nickname": nickname, "next": "/"},
            headers={"Referer": ROLE_POST_URL, "Origin": BASE_URL},
            allow_redirects=True,
        )

    def login_with_cookies(self, cookie_string: str) -> None:
        """브라우저에서 복사한 쿠키로 로그인 상태를 이어받는다.

        카카오·네이버 소셜 로그인을 쓰는 계정은 아이디/비밀번호 폼이 없어서
        이 방법을 써야 한다. 브라우저에서 이미 로그인한 세션을 그대로 빌려 온다.
        """
        cookies = parse_cookie_string(cookie_string)
        if not cookies:
            raise KidsnoteError(
                "쿠키를 읽지 못했습니다. 'sessionid=값' 형태이거나 개발자도구에서 복사한 "
                "Cookie 헤더 전체여야 합니다."
            )
        if not any(name.lower() in ("sessionid", "session_id") for name in cookies):
            raise KidsnoteError(
                "sessionid 쿠키가 없습니다. 브라우저 개발자도구(F12) → Application →\n"
                "Cookies → https://www.kidsnote.com 에서 sessionid 값을 복사해 주세요."
            )

        for name, value in cookies.items():
            self.session.cookies.set(name, value, domain="www.kidsnote.com", path="/")
        self._me_cache = None

        if not self.is_authenticated():
            raise AuthError(
                "쿠키를 넣었지만 인증되지 않았습니다. 값이 잘렸거나 이미 만료됐을 수 있습니다.\n"
                "브라우저에서 키즈노트에 다시 로그인한 뒤 sessionid 를 새로 복사해 주세요."
            )

    def is_authenticated(self) -> bool:
        """로그인된 상태인지. 연결 자체가 안 되면 '아니오'가 아니라 오류다."""
        try:
            return bool(self.children())
        except NetworkError:
            raise
        except (AuthError, KidsnoteError):
            return False

    # ------------------------------------------------------------------
    # 데이터
    # ------------------------------------------------------------------

    def me(self) -> dict[str, Any]:
        """내 정보 + 아이 목록이 담긴 원본 JSON."""
        if getattr(self, "_me_cache", None):
            return self._me_cache  # type: ignore[return-value]

        errors: list[str] = []
        for url in ME_URL_CANDIDATES:
            try:
                data = self.get_json(url)
            except AuthError:
                raise
            except KidsnoteError as exc:
                errors.append(str(exc))
                continue
            if isinstance(data, dict) and _find_children(data) is not None:
                self._me_cache = data
                return data
            errors.append(f"{url}: 아이 목록이 없는 응답")

        raise KidsnoteError(
            "내 정보/아이 목록을 가져오지 못했습니다.\n  - " + "\n  - ".join(errors)
        )

    def children(self) -> list[dict[str, Any]]:
        """아이 원본 JSON 목록.

        JSON API가 먼저지만, 그 주소가 바뀌었을 때를 대비해 로그인된 웹페이지에서
        아이 ID를 긁어내는 우회로를 둔다. 아이 ID만 얻으면 나머지 수집은 굴러간다.
        """
        try:
            children = _find_children(self.me())
        except NetworkError:
            raise  # 연결이 안 된 것을 '아이가 없다'로 만들면 안 된다
        except KidsnoteError:
            children = None
        if children:
            return list(children)

        fallback = self.children_from_html()
        if fallback:
            log.warning("JSON API 대신 웹페이지에서 아이 정보를 찾았습니다 (%d명)", len(fallback))
        return fallback

    def children_from_html(self) -> list[dict[str, Any]]:
        """로그인된 페이지 HTML에서 아이 정보를 건져낸다."""
        html = ""
        for path in ("/", "/kr/", "/kr/reports/"):
            try:
                resp = self._request("GET", BASE_URL + path)
            except NetworkError:
                raise
            except KidsnoteError:
                continue
            if resp.ok and "<html" in resp.text[:2000].lower():
                html = resp.text
                break
        if not html:
            return []

        # 1순위: 페이지에 통째로 박혀 있는 부트스트랩 JSON
        for match in re.finditer(r'"(?:children|childs)"\s*:\s*\[', html):
            array = _balanced_slice(html, match.end() - 1, "[", "]")
            if not array:
                continue
            try:
                data = json.loads(array)
            except ValueError:
                continue
            if isinstance(data, list) and data and all(isinstance(v, dict) for v in data):
                return data

        # 2순위: 주소나 속성에 남은 아이 ID
        ids: set[str] = set()
        ids.update(re.findall(r"/children/(\d+)", html))
        ids.update(re.findall(r'data-child(?:-id)?=["\'](\d+)["\']', html))
        ids.update(re.findall(r'"child"\s*:\s*(\d+)', html))
        return [{"id": int(value)} for value in sorted(ids, key=int)]

    def resolve_kind_url(self, child_id: str, kind: str) -> str:
        """이 종류의 목록을 실제로 주는 주소를 찾아 기억해 둔다."""
        try:
            candidates = KIND_PATH_CANDIDATES[kind]
        except KeyError:
            raise KidsnoteError(f"지원하지 않는 종류: {kind}") from None

        cache_key = (str(child_id), kind)
        cached = self._kind_urls.get(cache_key)
        if cached:
            return cached

        errors: list[str] = []
        for path in candidates:
            template = path if path.startswith("http") else BASE_URL + path
            url = template.format(child=child_id)
            try:
                data = self.get_json(url, params=self._list_params(child_id, page_size=1, kind=kind))
            except AuthError:
                raise
            except KidsnoteError as exc:
                errors.append(f"{path}: {exc}")
                continue
            if isinstance(data, dict) and ("results" in data or "count" in data):
                self._kind_urls[cache_key] = url
                if path != candidates[0]:
                    log.info("%s 목록은 %s 에서 받습니다", kind, path)
                return url
            errors.append(f"{path}: results/count 가 없는 응답")

        raise KidsnoteError(
            f"{kind} 목록 주소를 찾지 못했습니다.\n  - " + "\n  - ".join(errors)
        )

    def iter_entries(
        self,
        child_id: str,
        kind: str = "reports",
        *,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[dict[str, Any]]:
        """알림장/앨범을 최신순으로 하나씩 내놓는다 (페이지네이션 자동 처리).

        커서를 담는 파라미터 이름이 서버마다 달라서, 넘겨 봤는데 같은 항목이
        또 오면 다른 이름으로 바꿔 시도한다. 한 번 통한 이름은 기억해 둔다.
        """
        base_url = self.resolve_kind_url(child_id, kind)
        base_params = self._list_params(child_id, page_size=page_size, kind=kind)

        url: str | None = base_url
        params: dict[str, Any] | None = base_params
        token: str | None = None
        names = [self._cursor_param] if self._cursor_param else list(CURSOR_PARAM_CANDIDATES)

        seen_ids: set[str] = set()
        seen_tokens: set[str] = set()
        page = 0

        while url:
            data = self.get_json(url, params)
            if not isinstance(data, dict):
                raise KidsnoteError(f"예상과 다른 응답 형식: {type(data).__name__}")

            results = data.get("results")
            if results is None:
                results = data.get("data") or []

            fresh = []
            for item in results:
                if not isinstance(item, dict):
                    continue
                key = str(item.get("id") or item.get("pk") or "")
                if key and key in seen_ids:
                    continue      # 같은 항목을 두 번 세지 않는다
                if key:
                    seen_ids.add(key)
                fresh.append(item)

            if fresh:
                if token is not None and self._cursor_param is None:
                    # 이 이름으로 페이지가 넘어갔다. 기억해 둔다.
                    self._cursor_param = names[0]
                    log.info("%s 목록은 '%s' 로 페이지를 넘깁니다", kind, names[0])
                yield from fresh
            elif token is not None:
                # 넘겼는데 새 항목이 없다 = 이 파라미터 이름으로는 안 넘어간다
                names.pop(0)
                if names and self._cursor_param is None:
                    log.debug("커서 파라미터 '%s' 실패, 다음 후보로", names[0])
                    params = {**base_params, names[0]: token}
                    url = base_url
                    continue
                log.warning(
                    "%s 목록의 페이지를 넘기지 못했습니다 (커서 파라미터 이름을 못 찾음)", kind
                )
                return

            page += 1
            if max_pages is not None and page >= max_pages:
                return

            nxt = data.get("next")
            if not nxt or not isinstance(nxt, str):
                return

            url, params = _next_request(base_url, base_params, nxt, names[0])
            token = (params or {}).get(names[0]) if params else None

            if token:
                if token in seen_tokens:
                    log.warning("같은 커서가 반복되어 %s 수집을 멈춥니다", kind)
                    return
                seen_tokens.add(token)

    def count_entries(self, child_id: str, kind: str = "reports") -> int | None:
        """응답의 count 값.

        주의: 키즈노트의 count 는 '전체 건수'가 아니라 '이 페이지의 건수'다.
        page_size=1 로 물으면 항상 1이 온다. 전체 수를 아는 용도로 쓸 수 없어서
        진행률 표시에는 쓰지 않는다. (남겨 둔 것은 진단 목적)
        """
        if kind not in KIND_PATH_CANDIDATES:
            return None
        data = self.get_json(
            self.resolve_kind_url(child_id, kind),
            params=self._list_params(child_id, page_size=1, kind=kind),
        )
        count = data.get("count") if isinstance(data, dict) else None
        return int(count) if isinstance(count, int) else None

    # ------------------------------------------------------------------
    # 아이별 부가 정보 (center / cls)
    # ------------------------------------------------------------------

    def learn_child_context(self, child_id: str, raw: dict[str, Any]) -> None:
        """알림장 JSON에서 어린이집·반 ID를 주워 둔다.

        앨범 목록은 center 와 cls 를 함께 줘야 결과가 나온다. 그 값은 아이
        정보에는 없고 알림장 항목에 들어 있어서, 지나가는 김에 기억해 둔다.
        """
        context = self._child_context.setdefault(str(child_id), {})
        for key in ("center", "cls"):
            value = raw.get(key)
            if isinstance(value, int):
                context[key] = value
            elif isinstance(value, dict) and isinstance(value.get("id"), int):
                context[key] = value["id"]

    def _list_params(
        self, child_id: str, *, page_size: int, kind: str | None = None
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "page_size": page_size,
            "tz": self.timezone,
            "child": child_id,
        }
        # center/cls 는 꼭 필요한 종류에만 붙인다. 알림장에 붙이면 지금 반의
        # 기록만 돌아와서 예전 학기·예전 어린이집 알림장을 통째로 놓친다.
        if kind in KINDS_NEEDING_CONTEXT:
            params.update(self._child_context.get(str(child_id), {}))
        return params

    # ------------------------------------------------------------------
    # 파일 다운로드
    # ------------------------------------------------------------------

    def download(self, url: str, dest: Path) -> int:
        """이미지/동영상을 내려받아 dest 에 저장하고 바이트 수를 돌려준다."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        resp = self._request("GET", url, stream=True)
        if resp.status_code == 403:
            raise AuthError(f"파일 접근 거부(403): {url}")
        resp.raise_for_status()
        total = 0
        with tmp.open("wb") as fh:
            for chunk in resp.iter_content(chunk_size=64 * 1024):
                if chunk:
                    fh.write(chunk)
                    total += len(chunk)
        tmp.replace(dest)
        return total

    # ------------------------------------------------------------------
    # 세션 저장/복원 (매번 로그인하지 않기 위해)
    # ------------------------------------------------------------------

    def save_session(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        cookies = [
            {
                "name": c.name,
                "value": c.value,
                "domain": c.domain,
                "path": c.path,
                "expires": c.expires,
            }
            for c in self.session.cookies
        ]
        path.write_text(json.dumps({"cookies": cookies}, ensure_ascii=False), encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:  # 윈도우 등
            pass

    def load_session(self, path: Path) -> bool:
        if not path.is_file():
            return False
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        for cookie in data.get("cookies", []):
            self.session.cookies.set(
                cookie["name"],
                cookie["value"],
                domain=cookie.get("domain") or "www.kidsnote.com",
                path=cookie.get("path") or "/",
            )
        self._me_cache = None
        return True


# ----------------------------------------------------------------------
# 파싱 헬퍼
# ----------------------------------------------------------------------

_CSRF_RE = re.compile(
    r"name=[\"']csrfmiddlewaretoken[\"']\s+value=[\"']([^\"']+)[\"']"
    r"|value=[\"']([^\"']+)[\"']\s+name=[\"']csrfmiddlewaretoken[\"']"
)


def _extract_csrf(html: str) -> str | None:
    match = _CSRF_RE.search(html)
    if not match:
        return None
    return match.group(1) or match.group(2)


def _looks_like_login_form(html: str) -> bool:
    lowered = html.lower()
    return 'name="password"' in lowered or "name='password'" in lowered


_ERROR_RE = re.compile(r'class="[^"]*(?:error|alert)[^"]*"[^>]*>\s*([^<]{2,120})', re.I)


def _extract_error_message(html: str) -> str:
    match = _ERROR_RE.search(html)
    return match.group(1).strip() if match else ""


def _next_request(
    base_url: str,
    base_params: dict[str, Any],
    nxt: str,
    cursor_param: str = CURSOR_PARAM,
) -> tuple[str, dict[str, Any] | None]:
    """응답의 `next` 값을 다음 요청(주소, 파라미터)으로 바꾼다.

    키즈노트는 전체 URL이 아니라 **커서 토큰만** 준다.
      "next": "cD0yMDI2LTA3LTAyKzA2JTNBNDAlM0EyNi4z..."
    이걸 그대로 요청하면 'No scheme supplied' 로 터진다. base64를 풀면
    `p=2026-07-02 06:40:26+00:00` — Django REST 커서 페이지네이션 토큰이라
    같은 주소에 ?cursor=<토큰> 으로 붙여야 한다.

    다른 배포본이 전체 URL이나 절대 경로를 줄 수도 있어 셋 다 받아 준다.
    """
    value = nxt.strip()
    if value.startswith(("http://", "https://")):
        return value, None
    if value.startswith("/"):
        return BASE_URL + value, None
    return base_url, {**base_params, cursor_param: value}


def _network_reason(exc: requests.RequestException, url: str) -> str:
    """왜 못 닿았는지 사람 말로. 원인마다 해야 할 일이 다르다."""
    host = urlsplit(url).netloc or url
    text = str(exc)

    if isinstance(exc, requests.exceptions.ProxyError) or "Tunnel connection failed" in text:
        return (
            f"{host} 에 연결하지 못했습니다 — 프록시가 막고 있습니다.\n"
            "회사·학교 네트워크나 방화벽 뒤에 있다면 개인 네트워크에서 다시 시도해 보세요."
        )
    if isinstance(exc, requests.exceptions.SSLError):
        return f"{host} 와의 보안 연결(TLS)에 실패했습니다. 백신·보안 프로그램이 가로채는지 확인해 주세요."
    if isinstance(exc, requests.exceptions.ConnectTimeout):
        return f"{host} 응답이 없습니다 (연결 시간 초과). 잠시 뒤 다시 시도해 주세요."
    if isinstance(exc, requests.exceptions.ReadTimeout):
        return f"{host} 가 응답을 끝내지 못했습니다 (읽기 시간 초과). 다시 시도해 주세요."
    if isinstance(exc, requests.exceptions.ConnectionError):
        return (
            f"{host} 에 연결하지 못했습니다. 인터넷 연결과 "
            "키즈노트 서비스 상태를 확인해 주세요."
        )
    return f"{host} 요청이 실패했습니다: {text[:200]}"


def _api_message(resp: requests.Response) -> str:
    """API 오류 응답에서 사람이 읽을 메시지를 뽑아낸다."""
    try:
        data = resp.json()
    except ValueError:
        return resp.text.strip()[:200]
    if isinstance(data, str):
        return data[:200]
    if isinstance(data, dict):
        for key in ("detail", "message", "error", "msg", "reason"):
            value = data.get(key)
            if isinstance(value, str) and value:
                return value[:200]
        parts = []
        for key, value in data.items():
            if isinstance(value, list) and value and isinstance(value[0], str):
                parts.append(f"{key}: {value[0]}")
            elif isinstance(value, str):
                parts.append(f"{key}: {value}")
        return "; ".join(parts)[:200]
    return ""


def _missing_field_names(resp: requests.Response) -> list[str]:
    """400 응답이 '이 필드가 필요하다'고 알려 주면 그 이름들을 뽑는다.

    Django REST 는 {"username": ["This field is required."]} 처럼 돌려주므로
    이걸 읽으면 아이디 필드 이름을 추측하지 않고 알아낼 수 있다.
    """
    try:
        data = resp.json()
    except ValueError:
        return []
    if not isinstance(data, dict):
        return []
    names: list[str] = []
    for key, value in data.items():
        if not isinstance(key, str) or key.startswith("_"):
            continue
        text = " ".join(value) if isinstance(value, list) else str(value)
        lowered = text.lower()
        if "required" in lowered or "필수" in text or "blank" in lowered or "없습니다" in text:
            names.append(key)
    return names


def _balanced_slice(text: str, start: int, open_ch: str, close_ch: str) -> str | None:
    """text[start] 의 여는 괄호와 짝이 맞는 닫는 괄호까지 잘라낸다.

    정규식으로 중첩된 JSON 배열을 자르면 반드시 틀리므로 직접 센다.
    문자열 안의 괄호와 이스케이프도 건너뛴다.
    """
    if start >= len(text) or text[start] != open_ch:
        return None
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, min(len(text), start + 200_000)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == open_ch:
            depth += 1
        elif char == close_ch:
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return None


def parse_cookie_string(raw: str) -> dict[str, str]:
    """개발자도구에서 복사한 쿠키 문자열을 이름→값으로.

    받아들이는 형태:
      "sessionid=abc123"
      "sessionid=abc123; csrftoken=xyz"
      "Cookie: sessionid=abc123; ..."      (헤더째 복사)
      여러 줄로 붙여넣은 이름/값 표
    """
    text = (raw or "").strip()
    if not text:
        return {}
    if text.lower().startswith("cookie:"):
        text = text.split(":", 1)[1]

    cookies: dict[str, str] = {}
    # 줄바꿈과 세미콜론 둘 다 구분자로 본다.
    for chunk in re.split(r"[;\n]", text):
        chunk = chunk.strip()
        if not chunk or "=" not in chunk:
            continue
        name, _, value = chunk.partition("=")
        name = name.strip()
        value = value.strip().strip('"')
        if name and value:
            cookies[name] = value
    return cookies


def _find_children(payload: Any, _depth: int = 0) -> list[dict[str, Any]] | None:
    """응답 어디에 있든 아이 목록을 찾아낸다.

    키즈노트 응답 구조가 버전마다 조금씩 달라서, 'children' 비슷한 키를 재귀로 찾는다.
    """
    if _depth > 4 or not isinstance(payload, dict):
        return None
    for key in ("children", "childs", "child_list", "kids"):
        value = payload.get(key)
        if isinstance(value, list) and all(isinstance(v, dict) for v in value):
            return value
    for value in payload.values():
        if isinstance(value, dict):
            found = _find_children(value, _depth + 1)
            if found is not None:
                return found
    return None
