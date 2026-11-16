"""설정 로딩.

우선순위: CLI 인자 > 환경변수 > config.toml > 기본값
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_CONFIG_NAMES = ("config.toml", "kidscraw.toml")


class ConfigError(Exception):
    pass


@dataclass
class Config:
    username: str | None = None
    password: str | None = None
    role: str | None = None

    data_dir: Path = Path("./data")

    timezone: str = "Asia/Seoul"
    kinds: list[str] = field(default_factory=lambda: ["reports", "albums"])
    page_size: int = 30
    delay: float = 0.4
    children: list[str] = field(default_factory=list)

    photos_per_page: int = 4
    book_title: str = ""
    child_name: str = ""
    center_name: str = ""
    book_videos: bool = True
    book_theme: str = "linen"
    photo_grade: str = ""      # "" / "all" / "a" / "ab"
    best_only: bool = False    # 비슷한 사진 묶음마다 한 장만
    only_child: bool = False   # 우리 아이가 나온 사진만

    source_path: Path | None = None

    # ---- 파생 경로 -------------------------------------------------------

    @property
    def db_path(self) -> Path:
        return self.data_dir / "kidscraw.db"

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"

    @property
    def book_dir(self) -> Path:
        return self.data_dir / "book"

    @property
    def session_path(self) -> Path:
        return self.data_dir / "session.json"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.media_dir.mkdir(parents=True, exist_ok=True)

    def require_credentials(self, prompt: bool = True) -> tuple[str, str]:
        """아이디/비밀번호를 확정한다. 없으면 물어보거나 에러."""
        username = self.username
        password = self.password
        if not username and prompt:
            username = input("키즈노트 아이디: ").strip()
        if not username:
            raise ConfigError(
                "키즈노트 아이디가 없습니다. config.toml 의 [auth].username 또는 "
                "환경변수 KIDSNOTE_USERNAME 을 설정하세요."
            )
        if not password and prompt:
            import getpass

            password = getpass.getpass("키즈노트 비밀번호: ")
        if not password:
            raise ConfigError(
                "키즈노트 비밀번호가 없습니다. 환경변수 KIDSNOTE_PASSWORD 를 설정하거나 "
                "config.toml 의 [auth].password 를 채우세요."
            )
        return username, password


def find_config(explicit: str | os.PathLike[str] | None = None) -> Path | None:
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise ConfigError(f"설정 파일을 찾을 수 없습니다: {path}")
        return path
    for name in DEFAULT_CONFIG_NAMES:
        candidate = Path.cwd() / name
        if candidate.is_file():
            return candidate
    home = Path.home() / ".config" / "kidscraw" / "config.toml"
    if home.is_file():
        return home
    return None


def load_config(
    explicit: str | os.PathLike[str] | None = None,
    *,
    data_dir: str | os.PathLike[str] | None = None,
) -> Config:
    cfg = Config()
    path = find_config(explicit)

    if path is not None:
        with path.open("rb") as fh:
            raw = tomllib.load(fh)
        cfg.source_path = path
        base = path.parent

        auth = raw.get("auth", {})
        cfg.username = auth.get("username") or None
        cfg.password = auth.get("password") or None
        cfg.role = auth.get("role") or None

        storage = raw.get("storage", {})
        if storage.get("data_dir"):
            cfg.data_dir = _resolve(base, storage["data_dir"])

        crawl = raw.get("crawl", {})
        cfg.timezone = crawl.get("timezone", cfg.timezone)
        if crawl.get("kinds"):
            cfg.kinds = [str(k) for k in crawl["kinds"]]
        cfg.page_size = int(crawl.get("page_size", cfg.page_size))
        cfg.delay = float(crawl.get("delay", cfg.delay))
        cfg.children = [str(c) for c in crawl.get("children", [])]

        book = raw.get("book", {})
        cfg.photos_per_page = int(book.get("photos_per_page", cfg.photos_per_page))
        cfg.book_title = book.get("title", "") or ""
        cfg.child_name = book.get("child_name", "") or ""
        cfg.center_name = book.get("center_name", "") or ""
        cfg.book_videos = bool(book.get("videos", True))
        cfg.book_theme = str(book.get("theme", cfg.book_theme) or cfg.book_theme).strip().lower()
        cfg.photo_grade = str(book.get("photo_grade", "") or "").strip().lower()
        cfg.best_only = bool(book.get("best_only", False))
        cfg.only_child = bool(book.get("only_child", False))
    else:
        cfg.data_dir = Path.cwd() / "data"

    # 환경변수가 파일 값을 덮어쓴다.
    cfg.username = os.environ.get("KIDSNOTE_USERNAME") or cfg.username
    cfg.password = os.environ.get("KIDSNOTE_PASSWORD") or cfg.password
    if os.environ.get("KIDSCRAW_DATA_DIR"):
        cfg.data_dir = Path(os.environ["KIDSCRAW_DATA_DIR"]).expanduser()

    # CLI 인자가 가장 우선.
    if data_dir:
        cfg.data_dir = Path(data_dir).expanduser()

    cfg.data_dir = cfg.data_dir.expanduser().resolve()
    cfg.page_size = max(1, min(cfg.page_size, 100))
    cfg.delay = max(0.0, cfg.delay)
    cfg.photos_per_page = max(1, min(cfg.photos_per_page, 6))
    return cfg


def _resolve(base: Path, value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else (base / path)
