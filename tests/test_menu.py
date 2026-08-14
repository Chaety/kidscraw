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


def test_update_tells_zip_users_where_to_download(monkeypatch, cfg, tmp_path, capsys):
    root = tmp_path / "zipcopy"          # .git 없음
    root.mkdir()
    monkeypatch.setattr(menu, "project_root", lambda: root)

    assert menu._update(cfg) == 1
    out = capsys.readouterr().out
    assert "ZIP" in out
    assert menu.ZIP_URL in out
    assert "data 폴더는 지우지 마세요" in out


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
