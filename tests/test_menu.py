from __future__ import annotations

from pathlib import Path

import pytest

from kidscraw import menu
from kidscraw.config import Config


@pytest.fixture()
def cfg(tmp_path: Path) -> Config:
    config = Config()
    config.data_dir = tmp_path / "data"
    return config


def feed(monkeypatch, answers: list[str]) -> list[str]:
    """input() 을 미리 준비한 답으로 대체한다."""
    remaining = list(answers)

    def fake_input(prompt: str = "") -> str:
        if not remaining:
            raise EOFError
        return remaining.pop(0)

    monkeypatch.setattr("builtins.input", fake_input)
    return remaining


@pytest.fixture()
def recorded(monkeypatch) -> list[list[str]]:
    """메뉴가 실제로 어떤 CLI 명령을 부르는지 기록한다."""
    calls: list[list[str]] = []
    monkeypatch.setattr(menu, "_run", lambda argv: calls.append(argv) or 0)
    return calls


def test_menu_maps_numbers_to_commands(monkeypatch, cfg, recorded):
    feed(monkeypatch, ["2", "", "3", "", "4", "", "5", "", "6", "", "7", "", "0"])
    assert menu.run_menu(cfg) == 0
    assert recorded == [
        ["doctor", "--out", "진단.txt"],
        ["sync", "--full"],
        ["sync"],
        ["book", "--open"],
        ["pdf", "--out", "우리아이_알림장.pdf"],
        ["stats"],
    ]


def test_unknown_number_does_not_run_anything(monkeypatch, cfg, recorded):
    feed(monkeypatch, ["99", "0"])
    assert menu.run_menu(cfg) == 0
    assert recorded == []


def test_login_password_route(monkeypatch, cfg, recorded):
    feed(monkeypatch, ["1", "1", "", "0"])
    menu.run_menu(cfg)
    assert recorded == [["login"]]


def test_login_cookie_route_adds_prefix(monkeypatch, cfg, recorded):
    feed(monkeypatch, ["1", "2", "abc123", "", "0"])
    menu.run_menu(cfg)
    assert recorded == [["login", "--cookie", "sessionid=abc123"]]


def test_login_cookie_route_keeps_full_pair(monkeypatch, cfg, recorded):
    feed(monkeypatch, ["1", "2", "sessionid=abc; csrftoken=x", "", "0"])
    menu.run_menu(cfg)
    assert recorded == [["login", "--cookie", "sessionid=abc; csrftoken=x"]]


def test_empty_cookie_is_rejected(monkeypatch, cfg, recorded):
    feed(monkeypatch, ["1", "2", "  ", "", "0"])
    menu.run_menu(cfg)
    assert recorded == []


def test_command_failure_does_not_kill_the_menu(monkeypatch, cfg):
    calls: list[list[str]] = []

    def boom(argv):
        calls.append(argv)
        raise RuntimeError("연결 오류")

    monkeypatch.setattr(menu, "_run", boom)
    feed(monkeypatch, ["4", "", "7", "", "0"])

    assert menu.run_menu(cfg) == 0
    assert calls == [["sync"], ["stats"]]  # 첫 명령이 터져도 메뉴가 계속된다


def test_ctrl_c_at_the_prompt_exits_cleanly(monkeypatch, cfg, recorded):
    def interrupt(prompt: str = "") -> str:
        raise KeyboardInterrupt

    monkeypatch.setattr("builtins.input", interrupt)
    assert menu.run_menu(cfg) == 0


def test_every_menu_item_is_wired(cfg):
    for item in menu.build_items():
        if item.key == "0":
            continue
        assert item.argv or item.action, f"{item.key} {item.label} 이 아무것도 안 합니다"


def test_menu_labels_are_unique():
    keys = [item.key for item in menu.build_items()]
    assert len(keys) == len(set(keys))


# ----------------------------------------------------------------------
# 윈도우 실행기 (.bat) — 한 번 깨진 적이 있어 형식을 못 박아 둔다
# ----------------------------------------------------------------------

BAT = Path(__file__).resolve().parent.parent / "kidscraw-windows.bat"


def test_launcher_exists():
    assert BAT.is_file()


def test_launcher_is_ascii_only():
    """한글이 들어가면 cmd 코드페이지에 따라 통째로 깨진다."""
    data = BAT.read_bytes()
    non_ascii = [(i, b) for i, b in enumerate(data) if b > 127]
    assert not non_ascii, f"비ASCII 바이트가 있습니다: {non_ascii[:5]}"


def test_launcher_uses_crlf():
    """LF 로만 저장되면 goto 와 괄호 블록이 오작동한다."""
    data = BAT.read_bytes()
    assert data.count(b"\r\n") > 0
    assert data.count(b"\n") == data.count(b"\r\n"), "CRLF 가 아닌 줄이 있습니다"


def test_launcher_never_switches_code_page():
    """실행 중 chcp 를 부르면 cmd 가 파일 읽는 위치를 잃는다."""
    for line in BAT.read_text(encoding="ascii").splitlines():
        stripped = line.strip().lower()
        if stripped.startswith("rem"):
            continue
        assert "chcp" not in stripped, f"chcp 를 호출합니다: {line}"


def test_launcher_handles_network_paths():
    """UNC 경로에서는 cd /d 가 실패한다. pushd 를 써야 한다."""
    text = BAT.read_text(encoding="ascii")
    assert 'pushd "%~dp0"' in text
    assert "cd /d" not in text


def test_launcher_calls_the_menu():
    text = BAT.read_text(encoding="ascii")
    assert "-m kidscraw menu" in text
    # 가상환경을 활성화하지 않고 직접 실행해야 PowerShell 실행 정책을 피한다
    assert "activate" not in text.lower()


# ----------------------------------------------------------------------
# 업데이트
# ----------------------------------------------------------------------


def test_update_is_on_the_menu():
    """한 번 빠뜨린 적이 있어 고정해 둔다."""
    labels = {item.key: item.label for item in menu.build_items()}
    assert "9" in labels
    assert "업데이트" in labels["9"]


def test_update_pulls_when_it_is_a_git_checkout(monkeypatch, cfg, tmp_path, capsys):
    root = tmp_path / "repo"
    (root / ".git").mkdir(parents=True)
    monkeypatch.setattr(menu, "project_root", lambda: root)
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/git")

    ran: list[list[str]] = []

    class Done:
        returncode = 0

    monkeypatch.setattr("subprocess.run", lambda cmd, **kw: ran.append(cmd) or Done())

    assert menu._update(cfg) == 0
    assert ran[0] == ["git", "pull"]
    assert "install" in ran[1]
    assert "다시 실행" in capsys.readouterr().out


def test_update_downloads_zip_when_there_is_no_git(monkeypatch, cfg, tmp_path, capsys):
    """git 없이 ZIP 으로 받은 경우에도 스스로 최신으로 맞춘다."""
    root = tmp_path / "zipcopy"          # .git 없음
    root.mkdir()
    monkeypatch.setattr(menu, "project_root", lambda: root)
    monkeypatch.setattr("shutil.which", lambda name: None)
    monkeypatch.setattr(menu, "_update_from_zip", lambda r: 0)

    ran: list[list[str]] = []
    monkeypatch.setattr("subprocess.run", lambda cmd, **kw: ran.append(cmd) or type("R", (), {"returncode": 0})())

    assert menu._update(cfg) == 0
    assert ran and "install" in ran[0]
    assert "다시 실행" in capsys.readouterr().out


def test_update_reports_a_failed_pull(monkeypatch, cfg, tmp_path, capsys):
    root = tmp_path / "repo"
    (root / ".git").mkdir(parents=True)
    monkeypatch.setattr(menu, "project_root", lambda: root)
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/git")

    class Failed:
        returncode = 1

    monkeypatch.setattr("subprocess.run", lambda cmd, **kw: Failed())

    assert menu._update(cfg) == 1
    assert "실패" in capsys.readouterr().out


# ----------------------------------------------------------------------
# ZIP 자동 업데이트
# ----------------------------------------------------------------------


def make_zip(files: dict[str, bytes], top: str = "kidscraw-branch") -> bytes:
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, body in files.items():
            archive.writestr(f"{top}/{name}", body)
    return buffer.getvalue()


def serve_zip(monkeypatch, payload: bytes):
    class Response:
        def read(self):
            return payload

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **kw: Response())


NEW_TREE = {
    "kidscraw/__init__.py": b'__version__ = "9.9.9"\n',
    "kidscraw/client.py": b"# new client\n",
    "README.md": b"# new readme\n",
}


def test_zip_update_overwrites_code(monkeypatch, tmp_path):
    root = tmp_path / "install"
    (root / "kidscraw").mkdir(parents=True)
    (root / "kidscraw" / "__init__.py").write_bytes(b'__version__ = "0.0.1"\n')

    serve_zip(monkeypatch, make_zip(NEW_TREE))
    assert menu._update_from_zip(root) == 0

    assert (root / "kidscraw" / "__init__.py").read_bytes() == b'__version__ = "9.9.9"\n'
    assert (root / "kidscraw" / "client.py").read_bytes() == b"# new client\n"
    assert (root / "README.md").read_bytes() == b"# new readme\n"


def test_zip_update_never_touches_my_data(monkeypatch, tmp_path):
    root = tmp_path / "install"
    (root / "kidscraw").mkdir(parents=True)
    (root / "data" / "media").mkdir(parents=True)
    (root / "data" / "kidscraw.db").write_bytes("소중한 데이터".encode())
    (root / "data" / "media" / "a.jpg").write_bytes("사진".encode())
    (root / "config.toml").write_bytes(b'username = "01012345678"')

    payload = make_zip(
        NEW_TREE
        | {
            "data/kidscraw.db": "덮어쓰면 안 됨".encode(),
            "config.toml": b"username = \"\"",
        }
    )
    serve_zip(monkeypatch, payload)
    assert menu._update_from_zip(root) == 0

    assert (root / "data" / "kidscraw.db").read_bytes() == "소중한 데이터".encode()
    assert (root / "data" / "media" / "a.jpg").read_bytes() == "사진".encode()
    assert (root / "config.toml").read_bytes() == b'username = "01012345678"'


def test_zip_update_does_not_overwrite_the_running_launcher(monkeypatch, tmp_path, capsys):
    """실행 중인 배치 파일을 덮어쓰면 cmd 가 깨진다."""
    root = tmp_path / "install"
    (root / "kidscraw").mkdir(parents=True)
    (root / "kidscraw-windows.bat").write_bytes(b"@echo off\r\nold\r\n")

    serve_zip(monkeypatch, make_zip(NEW_TREE | {"kidscraw-windows.bat": b"@echo off\r\nnew\r\n"}))
    assert menu._update_from_zip(root) == 0

    assert (root / "kidscraw-windows.bat").read_bytes() == b"@echo off\r\nold\r\n"
    assert "실행기" in capsys.readouterr().out


def test_zip_update_stays_quiet_when_launcher_is_unchanged(monkeypatch, tmp_path, capsys):
    root = tmp_path / "install"
    (root / "kidscraw").mkdir(parents=True)
    same = b"@echo off\r\nsame\r\n"
    (root / "kidscraw-windows.bat").write_bytes(same)

    serve_zip(monkeypatch, make_zip(NEW_TREE | {"kidscraw-windows.bat": same}))
    menu._update_from_zip(root)
    assert "실행기" not in capsys.readouterr().out


def test_zip_update_rejects_something_that_is_not_kidscraw(monkeypatch, tmp_path, capsys):
    root = tmp_path / "install"
    root.mkdir()
    serve_zip(monkeypatch, make_zip({"other/thing.txt": b"nope"}))

    assert menu._update_from_zip(root) == 1
    assert "kidscraw 가 아닌" in capsys.readouterr().out
    assert not (root / "other").exists()


def test_zip_update_reports_a_download_failure(monkeypatch, tmp_path, capsys):
    import urllib.error

    def boom(*a, **kw):
        raise urllib.error.URLError("인터넷 없음")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    root = tmp_path / "install"
    root.mkdir()

    assert menu._update_from_zip(root) == 1
    out = capsys.readouterr().out
    assert "내려받지 못했습니다" in out
    assert menu.ZIP_URL in out


def test_zip_update_ignores_path_traversal(monkeypatch, tmp_path):
    root = tmp_path / "install"
    (root / "kidscraw").mkdir(parents=True)
    outside = tmp_path / "evil.txt"

    serve_zip(monkeypatch, make_zip(NEW_TREE | {"../../evil.txt": "해킹".encode()}))
    menu._update_from_zip(root)

    assert not outside.exists()


# ----------------------------------------------------------------------
# 기간별로 나눠 만들기
# ----------------------------------------------------------------------


def test_split_menu_item_exists():
    keys = {item.key for item in menu.build_items()}
    assert "A" in keys


@pytest.mark.parametrize(
    "answer,split",
    [("1", "year"), ("2", "semester"), ("3", "month")],
)
def test_split_choices(monkeypatch, cfg, recorded, answer, split):
    feed(monkeypatch, ["A", answer, "1", "", "0"])
    menu.run_menu(cfg)
    assert recorded == [["book", "--split", split, "--open"]]


def test_split_can_make_pdfs(monkeypatch, cfg, recorded):
    """학기별 책을 브라우저로 인쇄하지 않고 바로 PDF 로 뽑을 수 있어야 한다."""
    feed(monkeypatch, ["A", "2", "2", "", "0"])
    menu.run_menu(cfg)
    assert recorded == [["pdf", "--split", "semester"]]


def test_split_can_make_both(monkeypatch, cfg, recorded):
    feed(monkeypatch, ["A", "2", "3", "", "0"])
    menu.run_menu(cfg)
    assert recorded == [
        ["book", "--split", "semester", "--open"],
        ["pdf", "--split", "semester"],
    ]


def test_bad_split_choice_does_nothing(monkeypatch, cfg, recorded):
    feed(monkeypatch, ["A", "9", "", "0"])
    menu.run_menu(cfg)
    assert recorded == []


def test_bad_format_choice_does_nothing(monkeypatch, cfg, recorded):
    feed(monkeypatch, ["A", "2", "9", "", "0"])
    menu.run_menu(cfg)
    assert recorded == []


# ----------------------------------------------------------------------
# 비공개 저장소 — ZIP 이 막히면 git 으로 갈아탄다
# ----------------------------------------------------------------------


def test_zip_update_tries_both_urls(monkeypatch, tmp_path):
    root = tmp_path / "install"
    (root / "kidscraw").mkdir(parents=True)
    tried: list[str] = []
    payload = make_zip(NEW_TREE)

    class Response:
        def read(self): return payload
        def __enter__(self): return self
        def __exit__(self, *exc): return False

    import urllib.error

    def urlopen(request, *a, **kw):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        tried.append(url)
        if "codeload" not in url:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        return Response()

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    assert menu._update_from_zip(root) == 0
    assert len(tried) == 2 and "codeload" in tried[1]


def test_private_repo_message_is_specific(monkeypatch, tmp_path, capsys):
    import urllib.error

    def boom(request, *a, **kw):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", boom)
    root = tmp_path / "install"
    root.mkdir()

    assert menu._update_from_zip(root) == 1
    assert "비공개" in capsys.readouterr().out


def test_update_falls_back_to_git_clone(monkeypatch, cfg, tmp_path, capsys):
    """ZIP 이 404 여도 git 이 있으면 그쪽으로 받아 폴더를 git 저장소로 바꾼다."""
    root = tmp_path / "install"
    (root / "kidscraw").mkdir(parents=True)
    monkeypatch.setattr(menu, "project_root", lambda: root)
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/git")
    monkeypatch.setattr(menu, "_update_from_zip", lambda r: 1)

    adopted: list[Path] = []
    monkeypatch.setattr(menu, "_adopt_git", lambda r: adopted.append(r) or 0)
    monkeypatch.setattr(
        "subprocess.run", lambda cmd, **kw: type("R", (), {"returncode": 0})()
    )

    assert menu._update(cfg) == 0
    assert adopted == [root]
    assert "git 으로 받아" in capsys.readouterr().out


def test_update_without_git_points_to_the_installer(monkeypatch, cfg, tmp_path, capsys):
    root = tmp_path / "install"
    root.mkdir()
    monkeypatch.setattr(menu, "project_root", lambda: root)
    monkeypatch.setattr("shutil.which", lambda name: None)
    monkeypatch.setattr(menu, "_update_from_zip", lambda r: 1)

    assert menu._update(cfg) == 1
    assert "git-scm.com" in capsys.readouterr().out


def test_adopt_git_sets_up_the_repo_in_place(monkeypatch, tmp_path, capsys):
    """임시 폴더에 clone 후 .git 을 옮기면 윈도우에서 막힌다. 제자리에서 해야 한다."""
    root = tmp_path / "install"
    (root / "kidscraw").mkdir(parents=True)

    ran: list[list[str]] = []

    def fake_git(cmd, **kw):
        ran.append(cmd)
        assert kw.get("cwd") == root, "git 을 설치 폴더에서 돌려야 합니다"
        return type("R", (), {"returncode": 0})()

    monkeypatch.setattr("subprocess.run", fake_git)
    assert menu._adopt_git(root) == 0

    verbs = [cmd[1] for cmd in ran]
    assert verbs[0] == "init"
    assert "fetch" in verbs and "checkout" in verbs
    # 임시 폴더로 clone 하지 않는다 (.git 이동이 윈도우에서 거부되므로)
    assert not any(cmd[1] == "clone" for cmd in ran)

    checkout = next(cmd for cmd in ran if cmd[1] == "checkout")
    assert "-f" in checkout, "ZIP 으로 풀어 둔 파일 위에 덮어쓰려면 -f 가 필요합니다"
    assert "다음부터는 9번만" in capsys.readouterr().out


def test_adopt_git_skips_init_when_already_a_repo(monkeypatch, tmp_path):
    root = tmp_path / "install"
    (root / ".git").mkdir(parents=True)

    ran: list[list[str]] = []
    monkeypatch.setattr(
        "subprocess.run",
        lambda cmd, **kw: ran.append(cmd) or type("R", (), {"returncode": 0})(),
    )
    menu._adopt_git(root)
    assert not any(cmd[1] == "init" for cmd in ran)


def test_adopt_git_warns_when_the_launcher_changed(monkeypatch, tmp_path, capsys):
    root = tmp_path / "install"
    root.mkdir()
    launcher = root / "kidscraw-windows.bat"
    launcher.write_bytes(b"old\r\n")

    def fake_git(cmd, **kw):
        if cmd[1] == "checkout":
            launcher.write_bytes(b"new\r\n")
        return type("R", (), {"returncode": 0})()

    monkeypatch.setattr("subprocess.run", fake_git)
    menu._adopt_git(root)
    assert "새로 실행" in capsys.readouterr().out


def test_adopt_git_reports_a_failed_fetch(monkeypatch, tmp_path, capsys):
    root = tmp_path / "install"
    root.mkdir()

    def fake_git(cmd, **kw):
        code = 128 if cmd[1] == "fetch" else 0
        return type("R", (), {"returncode": code})()

    monkeypatch.setattr("subprocess.run", fake_git)
    assert menu._adopt_git(root) == 1
    assert menu.ZIP_URL in capsys.readouterr().out


# ----------------------------------------------------------------------
# 업데이트 뒤에는 반드시 새로 실행해야 한다
# ----------------------------------------------------------------------


def test_menu_quits_after_a_successful_update(monkeypatch, cfg, recorded, capsys):
    """같은 창에서 이어 쓰면 파이썬이 들고 있던 옛 코드가 새 코드와 섞인다.

    (실제로 'cannot import name split_note' 오류로 나타났다.)
    """
    monkeypatch.setattr(menu, "_update", lambda cfg: 0)
    feed(monkeypatch, ["9", "", "5", "", "0"])

    assert menu.run_menu(cfg) == 0
    assert recorded == [], "업데이트 뒤에 같은 창에서 다른 명령이 실행됐습니다"
    assert "다시 실행" in capsys.readouterr().out


def test_menu_keeps_going_when_the_update_failed(monkeypatch, cfg, recorded):
    monkeypatch.setattr(menu, "_update", lambda cfg: 1)
    feed(monkeypatch, ["9", "", "7", "", "0"])

    menu.run_menu(cfg)
    assert recorded == [["stats"]]


def test_overlay_finishes_even_if_one_file_is_locked(monkeypatch, tmp_path):
    """한 파일에서 막혔다고 멈추면 새 파일과 옛 파일이 섞인 채로 남는다."""
    source = tmp_path / "new"
    (source / "kidscraw").mkdir(parents=True)
    for name in ("book.py", "cli.py", "pdf.py"):
        (source / "kidscraw" / name).write_bytes(b"new " + name.encode())

    root = tmp_path / "here"
    (root / "kidscraw").mkdir(parents=True)
    for name in ("book.py", "cli.py", "pdf.py"):
        (root / "kidscraw" / name).write_bytes(b"old")

    def copy(src, dst):
        if str(src).endswith("cli.py"):
            raise PermissionError(5, "액세스가 거부되었습니다")
        Path(dst).write_bytes(Path(src).read_bytes())

    monkeypatch.setattr("shutil.copyfile", copy)

    copied, _, failed = menu._overlay(source, root)

    assert copied == 2
    assert failed and "cli.py" in failed[0]
    # 막힌 파일 뒤에 오는 것들도 끝까지 덮어써야 한다
    assert (root / "kidscraw" / "pdf.py").read_bytes() == b"new pdf.py"


def test_zip_update_reports_files_it_could_not_replace(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(
        menu, "_overlay", lambda s, r: (3, False, ["kidscraw/book.py (사용 중)"])
    )
    payload = make_zip({"kidscraw/__init__.py": b"x"})

    class Response:
        def __init__(self, data): self.data = data
        def read(self): return self.data
        def __enter__(self): return self
        def __exit__(self, *a): return False

    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: Response(payload))

    assert menu._update_from_zip(tmp_path) == 1
    out = capsys.readouterr().out
    assert "덮어쓰지 못했습니다" in out


def test_verify_install_reports_the_import_error(monkeypatch, tmp_path):
    class Broken:
        returncode = 1
        stdout = ""
        stderr = "Traceback ...\nImportError: cannot import name 'split_note'\n"

    monkeypatch.setattr("subprocess.run", lambda *a, **k: Broken())
    assert "split_note" in menu._verify_install(tmp_path)


def test_verify_install_is_quiet_when_everything_imports(monkeypatch, tmp_path):
    class Fine:
        returncode = 0
        stdout = ""
        stderr = ""

    monkeypatch.setattr("subprocess.run", lambda *a, **k: Fine())
    assert menu._verify_install(tmp_path) == ""
