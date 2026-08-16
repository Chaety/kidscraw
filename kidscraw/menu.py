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
        Item("5", "책 만들기 + 열기", "전체를 한 권으로", argv=["book", "--open"]),
        Item("6", "PDF 만들기", "", argv=["pdf", "--out", "우리아이_알림장.pdf"]),
        Item("A", "기간별로 나눠 만들기", "연도·학기·월 단위로 여러 권", action=_split_books),
        Item("B", "사진 고르기", "잘 나온 사진 A급·B급으로 나누기", action=_grade_photos),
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
        code = 1
        try:
            if item.action is not None:
                code = item.action(cfg) or 0
            elif item.argv:
                code = _run(item.argv)
        except KeyboardInterrupt:
            print("\n  중단했습니다.")
        except Exception as exc:  # 메뉴가 통째로 죽지 않도록
            print(f"  오류: {exc}")

        # 업데이트 뒤에는 **반드시 새로 실행해야 한다.** 파이썬은 이미 읽어 둔
        # 옛 코드를 메모리에 그대로 들고 있어서, 같은 창에서 이어 쓰면 새 파일과
        # 옛 파일이 섞인다 ("cannot import name ..."). 그래서 여기서 끝낸다.
        if item.key == "9" and code == 0:
            print()
            print("  이 창을 닫고 다시 실행해 주세요. (지금 이어서 쓰면 옛 코드가 섞입니다)")
            _pause()
            return 0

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


REPO_URL = "https://github.com/Chaety/kidscraw.git"
BRANCH = "claude/kiznote-album-book-app-xiyr95"

ZIP_URL = (
    "https://github.com/Chaety/kidscraw/archive/refs/heads/"
    "claude/kiznote-album-book-app-xiyr95.zip"
)
ZIP_URLS = (
    ZIP_URL,
    f"https://codeload.github.com/Chaety/kidscraw/zip/refs/heads/{BRANCH}",
)


def project_root() -> Path:
    return Path(__file__).resolve().parent.parent


# 업데이트가 건드리면 안 되는 것들. 내 데이터와 설정, 그리고 지금 실행 중인 것들.
PROTECTED = {
    "data",          # 모아 놓은 알림장과 사진
    "config.toml",   # 내 아이디
    ".venv",         # 파이썬 환경
    ".git",
    # 윈도우 cmd 는 배치 파일을 실행하는 도중에도 읽는다. 지금 이 메뉴를 띄운
    # 그 파일을 덮어쓰면 실행이 깨지므로 건드리지 않는다.
    "kidscraw-windows.bat",
}


def _update(cfg: Config) -> int:
    """최신 버전으로 맞춘다. git 이 있으면 pull, 없으면 ZIP 을 받아 덮어쓴다."""
    import shutil
    import subprocess

    root = project_root()

    has_git = shutil.which("git") is not None

    if (root / ".git").is_dir() and has_git:
        print(f"  {root} 를 최신으로 맞추는 중...")
        pull = subprocess.run(["git", "pull"], cwd=root)
        if pull.returncode != 0:
            print("  업데이트에 실패했습니다. 위 메시지를 확인해 주세요.")
            return 1
    elif _update_from_zip(root) != 0:
        # 비공개 저장소는 익명으로 받을 수 없다. git 으로 갈아타면
        # 윈도우 자격 증명 관리자가 인증을 대신해 주므로 이후로는 잘 된다.
        if not has_git:
            print()
            print("  git 을 설치하면 다음부터 자동으로 업데이트할 수 있습니다:")
            print("    https://git-scm.com/download/win")
            return 1
        print()
        print("  git 으로 받아 보겠습니다. (비공개 저장소라면 GitHub 로그인 창이 뜹니다)")
        if _adopt_git(root) != 0:
            return 1

    print("  필요한 것들을 맞추는 중...")
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "-e", ".[pdf]", "--quiet"],
        cwd=root,
    )

    # 새 파일과 옛 파일이 섞이면 'cannot import name ...' 같은 오류가 난다.
    # 덮어쓰기가 한 파일이라도 빠졌는지 여기서 확인하고, 그러면 통째로 다시 받는다.
    _clear_pycache(root)
    problem = _verify_install(root)
    if problem:
        print()
        print(f"  받은 코드가 온전하지 않습니다:\n    {problem}")
        if has_git:
            print("  코드를 통째로 다시 받아 맞추겠습니다...")
            if _adopt_git(root) == 0:
                _clear_pycache(root)
                problem = _verify_install(root)
        if problem:
            print()
            print("  자동으로 고치지 못했습니다. 폴더를 새로 받아 주세요:")
            print(f"    {ZIP_URL}")
            return 1
        print("  고쳤습니다.")

    print()
    print(f"  버전: {_version_line(root)}")
    print("  업데이트했습니다. 바뀐 내용을 적용하려면 이 창을 닫고 다시 실행해 주세요.")
    return 0


def _clear_pycache(root: Path) -> None:
    """파이썬이 캐시해 둔 옛 바이트코드를 지운다."""
    import shutil

    for path in root.rglob("__pycache__"):
        if ".venv" in path.parts or ".git" in path.parts:
            continue
        shutil.rmtree(path, ignore_errors=True)


def _verify_install(root: Path) -> str:
    """받은 코드가 실제로 불러와지는지 확인. 문제가 있으면 그 내용을 돌려준다."""
    import subprocess

    check = subprocess.run(
        [sys.executable, "-c", "import kidscraw.cli, kidscraw.book, kidscraw.pdf"],
        cwd=root,
        capture_output=True,
        text=True,
    )
    if check.returncode == 0:
        return ""
    lines = [line for line in (check.stderr or "").strip().splitlines() if line.strip()]
    return lines[-1] if lines else "알 수 없는 오류"


def _version_line(root: Path) -> str:
    """지금 쓰고 있는 코드가 언제 것인지."""
    import subprocess

    try:
        result = subprocess.run(
            ["git", "log", "-1", "--format=%h  %ad  %s", "--date=short"],
            cwd=root,
            capture_output=True,
            text=True,
        )
        stdout = (getattr(result, "stdout", "") or "").strip()
        if result.returncode == 0 and stdout:
            return stdout
    except OSError:
        pass

    newest = max(
        (path.stat().st_mtime for path in (root / "kidscraw").glob("*.py")), default=0
    )
    if not newest:
        return "알 수 없음"
    from datetime import datetime

    return datetime.fromtimestamp(newest).strftime("%Y-%m-%d %H:%M 파일 기준")


def _update_from_zip(root: Path) -> int:
    """GitHub 에서 ZIP 을 받아 제자리에 덮어쓴다 (git 없이도 되도록)."""
    import io
    import shutil
    import tempfile
    import urllib.error
    import urllib.request
    import zipfile

    print("  최신 버전을 내려받는 중...")
    payload = None
    last_error: Exception | None = None
    for url in ZIP_URLS:
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "kidscraw"})
            with urllib.request.urlopen(request, timeout=60) as response:
                payload = response.read()
            break
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            last_error = exc

    if payload is None:
        print(f"  내려받지 못했습니다: {last_error}")
        if "404" in str(last_error):
            print("  저장소가 비공개라 익명으로는 받을 수 없습니다.")
        print(f"  브라우저로 직접 받으실 수도 있습니다:\n    {ZIP_URL}")
        return 1

    with tempfile.TemporaryDirectory() as tmp:
        staging = Path(tmp)
        try:
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                _safe_extract(archive, staging)
        except zipfile.BadZipFile:
            print("  받은 파일이 손상되었습니다. 잠시 뒤 다시 시도해 주세요.")
            return 1

        # GitHub ZIP 은 'kidscraw-<브랜치>/' 폴더 하나로 감싸져 있다
        tops = [p for p in staging.iterdir() if p.is_dir()]
        source = tops[0] if len(tops) == 1 else staging

        if not (source / "kidscraw" / "__init__.py").is_file():
            print("  받은 내용이 kidscraw 가 아닌 것 같아 중단합니다.")
            return 1

        copied, launcher_changed, failed = _overlay(source, root)

    print(f"  파일 {copied}개를 갱신했습니다.")
    if failed:
        print(f"  ! {len(failed)}개는 덮어쓰지 못했습니다:")
        for name in failed[:5]:
            print(f"      {name}")
        print("    (다른 프로그램이 파일을 열고 있으면 그렇습니다)")
        return 1
    if launcher_changed:
        print()
        print("  ! 실행기(kidscraw-windows.bat) 자체가 바뀌었습니다.")
        print("    실행 중이라 덮어쓰지 못했으니, 이번만 ZIP 을 직접 받아")
        print("    kidscraw-windows.bat 파일만 덮어써 주세요:")
        print(f"    {ZIP_URL}")
    return 0


def _adopt_git(root: Path) -> int:
    """이 폴더를 **제자리에서** git 체크아웃으로 만든다.

    임시 폴더에 clone 한 뒤 .git 을 옮기는 방식은 윈도우에서 막힌다. git 이
    pack 파일을 읽기 전용으로 만들어 두기 때문에 이동·삭제가 거부된다
    (WinError 5). 그래서 옮기지 않고 여기서 바로 init·fetch 한다.

    data/ 와 config.toml 은 .gitignore 에 있어 checkout 이 건드리지 않는다.
    """
    import subprocess

    launcher = root / "kidscraw-windows.bat"
    before = launcher.read_bytes() if launcher.is_file() else None

    def run(*args: str, check: bool = True) -> bool:
        result = subprocess.run(["git", *args], cwd=root)
        if result.returncode != 0 and check:
            return False
        return True

    if not (root / ".git").is_dir() and not run("init", "-q"):
        print("  git 저장소로 만들지 못했습니다.")
        return 1

    run("remote", "add", "origin", REPO_URL, check=False)
    run("remote", "set-url", "origin", REPO_URL, check=False)

    print("  최신 코드를 받는 중... (비공개 저장소라면 GitHub 로그인 창이 뜹니다)")
    if not run("fetch", "--depth", "1", "origin", BRANCH):
        print()
        print("  받지 못했습니다. GitHub 에 로그인한 브라우저로 ZIP 을 받아")
        print(f"  덮어써 주세요:\n    {ZIP_URL}")
        return 1

    # -f 로 덮어써야 ZIP 으로 풀어 둔 파일들 위에 올라간다.
    # .gitignore 에 있는 data/, config.toml 은 그대로 남는다.
    if not run("checkout", "-f", "-B", BRANCH, "FETCH_HEAD"):
        print("  코드를 갈아 끼우지 못했습니다.")
        return 1

    print("  이제 이 폴더가 git 저장소라, 다음부터는 9번만 누르면 됩니다.")
    if before is not None and launcher.is_file() and launcher.read_bytes() != before:
        print()
        print("  ! 실행기(kidscraw-windows.bat) 도 바뀌었습니다.")
        print("    지금 창을 닫고 새로 실행해 주세요.")
    return 0


def _safe_extract(archive: "zipfile.ZipFile", dest: Path) -> None:  # noqa: F821
    """압축을 푼다. 바깥 경로로 빠져나가는 항목은 무시한다."""
    for member in archive.infolist():
        name = member.filename
        if name.startswith("/") or ".." in Path(name).parts:
            continue
        archive.extract(member, dest)


def _overlay(source: Path, root: Path) -> tuple[int, bool, list[str]]:
    """새 파일들을 기존 폴더에 덮어쓴다. 내 데이터는 건드리지 않는다.

    한 파일에서 막혔다고 도중에 멈추면 새 파일과 옛 파일이 섞인 채로 남는다
    (그러면 'cannot import name ...' 같은 오류가 난다). 막힌 파일은 적어 두고
    나머지는 끝까지 덮어쓴 뒤, 무엇이 안 됐는지 알려 준다.
    """
    import shutil

    copied = 0
    launcher_changed = False
    failed: list[str] = []

    for item in sorted(source.rglob("*")):
        if item.is_dir():
            continue
        relative = item.relative_to(source)
        if relative.parts[0] in PROTECTED or relative.name in PROTECTED:
            if relative.name == "kidscraw-windows.bat":
                target = root / relative
                if not target.is_file() or target.read_bytes() != item.read_bytes():
                    launcher_changed = True
            continue

        target = root / relative
        try:
            if target.is_file() and target.read_bytes() == item.read_bytes():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(item, target)
        except OSError as exc:
            failed.append(f"{relative.as_posix()} ({exc.strerror or exc})")
            continue
        copied += 1

    return copied, launcher_changed, failed


def _split_books(cfg: Config) -> int:
    print("  어떤 단위로 나눌까요?")
    print("    1  연도별   (2024년, 2025년 …)")
    print("    2  학기별   (2025년 1학기, 2025년 2학기 …)")
    print("    3  월별     (2025년 3월, 4월 …)")
    print()
    choice = input("  번호: ").strip()
    split = {"1": "year", "2": "semester", "3": "month"}.get(choice)
    if split is None:
        print("  그런 번호는 없습니다.")
        return 1

    print()
    print("  무엇으로 만들까요?")
    print("    1  책 뷰어(HTML)      — 넘겨 보기·검색")
    print("    2  PDF               — 인쇄·보관용 (묶음마다 파일 하나)")
    print("    3  둘 다")
    print()
    what = input("  번호: ").strip() or "1"
    if what not in ("1", "2", "3"):
        print("  그런 번호는 없습니다.")
        return 1

    code = 0
    if what in ("1", "3"):
        code |= _run(["book", "--split", split, "--open"])
    if what in ("2", "3"):
        print()
        print("  PDF 를 만드는 중입니다. 사진이 많으면 몇 분 걸립니다...")
        code |= _run(["pdf", "--split", split])
    return code


def _grade_photos(cfg: Config) -> int:
    """비슷한 사진을 묶어 등급을 매기고, 원하면 A급만으로 책을 만든다."""
    print("  무엇을 기준으로 고를까요?")
    print("    1  사진 상태만        (흔들림·밝기·비슷한 사진 묶기)")
    print("    2  우리 아이 얼굴까지  (아이가 크고 또렷하게 나온 사진을 위로)")
    print()
    print("  2번은 처음 한 번 필요한 것들을 자동으로 받습니다 (opencv + 모델, 약 80MB).")
    print("  아이 사진을 미리 고를 필요는 없습니다. 사진 전체에서 가장 자주")
    print("  나오는 얼굴을 우리 아이로 봅니다. (사진은 밖으로 나가지 않습니다)")
    print()
    how = input("  번호: ").strip() or "1"
    if how not in ("1", "2"):
        print("  그런 번호는 없습니다.")
        return 1

    print()
    print("  사진을 하나씩 열어 재고, 비슷한 것끼리 묶습니다.")
    print("  사진이 많으면 몇 분 걸립니다. (원본은 건드리지 않습니다)")
    print()
    argv = ["grade", "--open"] + (["--people"] if how == "2" else [])
    if _run(argv) != 0:
        return 1

    print()
    print("  이 등급으로 책을 만들까요?")
    print("    1  아니요 (표만 보고 나중에)")
    print("    2  A급만으로 책 만들기")
    print("    3  A급 + B급으로 책 만들기")
    print("    4  비슷한 사진 묶음마다 한 장만")
    if how == "2":
        print("    5  우리 아이가 나온 A급 사진만")
    print()
    choice = input("  번호: ").strip() or "1"
    argv = {
        "2": ["book", "--grade", "a", "--open"],
        "3": ["book", "--grade", "ab", "--open"],
        "4": ["book", "--best", "--open"],
        "5": ["book", "--grade", "a", "--only-child", "--open"],
    }.get(choice)
    if argv is None:
        return 0
    return _run(argv)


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
