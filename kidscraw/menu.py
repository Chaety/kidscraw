"""번호를 골라 쓰는 대화형 메뉴.

명령어를 외우지 않아도 되도록, 그리고 배치 파일에 한글을 넣지 않아도 되도록
메뉴를 파이썬 쪽에 둔다. 윈도우 cmd 의 코드페이지 문제를 피하는 목적도 있다.

각 항목은 결국 같은 CLI 명령을 부른다. 메뉴 전용 경로를 따로 만들지 않으므로
`kidscraw sync --full` 을 직접 치는 것과 결과가 같다.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from kidscraw.config import Config

BANNER = """
  ══════════════════════════════════════════
     kidscraw — 키즈노트 알림장 모으기
  ══════════════════════════════════════════
"""


@dataclass
class Item:
    key: str
    label: str
    hint: str = ""
    argv: list[str] | None = None
    action: Callable[[Config], int] | None = None


def build_items() -> list[Item]:
    return [
        Item("1", "로그인", "처음 한 번, 또는 세션이 만료됐을 때", action=_login),
        Item("2", "연결 진단", "처음이라면 여기부터", argv=["doctor", "--out", "진단.txt"]),
        Item("3", "전부 수집", "첫 알림장까지 — 처음 한 번만", argv=["sync", "--full"]),
        Item("4", "새 글만 수집", "평소에는 이걸로", argv=["sync"]),
        Item("5", "책 만들기 + 열기", "", argv=["book", "--open"]),
        Item("6", "PDF 만들기", "", argv=["pdf", "--out", "우리아이_알림장.pdf"]),
        Item("7", "지금까지 모은 현황", "", argv=["stats"]),
        Item("8", "설정 파일 열기", "아이디 등을 고칠 때", action=_open_config),
        Item("9", "최신 버전으로 업데이트", "고쳐진 게 있을 때", action=_update),
        Item("0", "끝내기", ""),
    ]


def run_menu(cfg: Config) -> int:
    _force_utf8()
    items = {item.key: item for item in build_items()}

    print(BANNER)
    if cfg.source_path:
        print(f"  설정: {cfg.source_path}")
    print(f"  저장 위치: {cfg.data_dir}")

    while True:
        print()
        print("  ------------------------------------------")
        for item in build_items():
            hint = f"   ({item.hint})" if item.hint else ""
            print(f"    {item.key}  {item.label}{hint}")
        print("  ------------------------------------------")
        print()

        try:
            choice = input("  번호를 고르세요: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0

        item = items.get(choice)
        if item is None:
            print("  그런 번호는 없습니다.")
            continue
        if item.key == "0":
            return 0

        print()
        try:
            if item.action is not None:
                item.action(cfg)
            elif item.argv:
                _run(item.argv)
        except KeyboardInterrupt:
            print("\n  중단했습니다.")
        except Exception as exc:  # 메뉴가 통째로 죽지 않도록
            print(f"  오류: {exc}")

        _pause()


# ----------------------------------------------------------------------
# 항목별 동작
# ----------------------------------------------------------------------


def _login(cfg: Config) -> int:
    print("  로그인 방법을 고르세요.")
    print("    1  아이디 / 비밀번호   (키즈노트 자체 계정)")
    print("    2  브라우저 쿠키       (카카오·네이버 계정이거나 1번이 안 될 때)")
    print()
    how = input("  번호: ").strip()

    if how != "2":
        return _run(["login"])

    print()
    print("  크롬에서 https://www.kidsnote.com 에 로그인한 뒤,")
    print("  F12 → Application 탭 → 왼쪽 Cookies → https://www.kidsnote.com")
    print("  에서 sessionid 의 Value 를 복사해 아래에 붙여넣으세요.")
    print()
    value = input("  sessionid: ").strip()
    if not value:
        print("  아무것도 입력하지 않으셨습니다.")
        return 1
    if "=" not in value:
        value = f"sessionid={value}"
    return _run(["login", "--cookie", value])


ZIP_URL = (
    "https://github.com/Chaety/kidscraw/archive/refs/heads/"
    "claude/kiznote-album-book-app-xiyr95.zip"
)


def project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _update(cfg: Config) -> int:
    """git 으로 받았으면 당겨오고, ZIP 으로 받았으면 다시 받는 법을 알려 준다."""
    import shutil
    import subprocess

    root = project_root()

    if not (root / ".git").is_dir() or shutil.which("git") is None:
        print("  ZIP 으로 받으신 것 같습니다. 새 ZIP 을 받아 덮어써 주세요.")
        print()
        print(f"  {ZIP_URL}")
        print()
        print("  data 폴더는 지우지 마세요. 지금까지 모은 것이 들어 있습니다.")
        return 1

    print(f"  {root} 를 최신으로 맞추는 중...")
    pull = subprocess.run(["git", "pull"], cwd=root)
    if pull.returncode != 0:
        print("  업데이트에 실패했습니다. 위 메시지를 확인해 주세요.")
        return 1

    subprocess.run(
        [sys.executable, "-m", "pip", "install", "-e", ".[pdf]", "--quiet"],
        cwd=root,
    )
    print()
    print("  업데이트했습니다. 바뀐 내용을 적용하려면 이 창을 닫고 다시 실행해 주세요.")
    return 0


def _open_config(cfg: Config) -> int:
    path = cfg.source_path or Path("config.toml")
    if not path.is_file():
        _run(["init"])
        path = Path("config.toml")
    _open_in_editor(path)
    print(f"  {path} 를 열었습니다. 고친 뒤 저장하고 돌아오세요.")
    return 0


# ----------------------------------------------------------------------
# 도우미
# ----------------------------------------------------------------------


def _run(argv: list[str]) -> int:
    from kidscraw.cli import main  # 순환 import 방지

    return main(argv)


def _pause() -> None:
    print()
    try:
        input("  엔터를 누르면 메뉴로 돌아갑니다... ")
    except (EOFError, KeyboardInterrupt):
        pass


def _force_utf8() -> None:
    """윈도우 콘솔에서 한글이 깨지지 않도록."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def _open_in_editor(path: Path) -> None:
    import subprocess

    try:
        if sys.platform == "win32":
            subprocess.Popen(["notepad.exe", str(path)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-t", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except OSError:
        print(f"  편집기를 열지 못했습니다. 직접 열어 주세요: {path}")
