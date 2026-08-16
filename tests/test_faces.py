"""얼굴 알아보기 — 누가 우리 아이인지 찾기."""

from __future__ import annotations

from pathlib import Path

import pytest

from kidscraw import faces


# ----------------------------------------------------------------------
# 닮음 재기
# ----------------------------------------------------------------------


def test_same_face_is_similar():
    a = [1.0, 0.0, 0.0]
    b = [0.9, 0.1, 0.0]
    assert faces.similarity(a, a) == pytest.approx(1.0)
    assert faces.similarity(a, b) > faces.SAME_PERSON


def test_different_faces_are_not_similar():
    assert faces.similarity([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)
    assert faces.similarity([1.0, 0.0], [0.0, 1.0]) < faces.SAME_PERSON


def test_similarity_handles_empty_or_mismatched():
    assert faces.similarity([], [1.0]) == 0.0
    assert faces.similarity([1.0, 2.0], [1.0]) == 0.0
    assert faces.similarity([0.0, 0.0], [0.0, 0.0]) == 0.0


def test_pack_and_unpack_round_trip():
    values = [0.25, -1.5, 3.0]
    assert faces.unpack(faces.pack(values)) == pytest.approx(values)
    assert faces.unpack(b"") == []


# ----------------------------------------------------------------------
# 사람별로 묶기
# ----------------------------------------------------------------------


def _face(x: float, y: float) -> list[float]:
    return [x, y, 0.0]


def test_clustering_groups_the_same_person():
    items = [
        ("a", "2025-03-01", _face(1.0, 0.05)),
        ("b", "2025-03-02", _face(0.98, 0.1)),
        ("c", "2025-03-02", _face(0.0, 1.0)),
    ]
    people = faces.cluster_faces(items)

    assert len(people) == 2
    first = next(p for p in people if "a" in p.faces)
    assert "b" in first.faces
    assert first.days == {"2025-03-01", "2025-03-02"}


def test_our_child_is_the_face_that_shows_up_on_the_most_days():
    """단체 사진에 여러 번 나온 친구가 아니라, 매일 나오는 아이가 우리 아이다."""
    items = [
        # 우리 아이: 세 날짜에 한 번씩
        ("mine-1", "2025-03-01", _face(1.0, 0.0)),
        ("mine-2", "2025-03-02", _face(0.99, 0.02)),
        ("mine-3", "2025-03-03", _face(0.98, 0.05)),
        # 친구: 하루에 네 번 (단체 사진)
        ("pal-1", "2025-03-05", _face(0.0, 1.0)),
        ("pal-2", "2025-03-05", _face(0.02, 0.99)),
        ("pal-3", "2025-03-05", _face(0.05, 0.98)),
        ("pal-4", "2025-03-05", _face(0.01, 1.0)),
    ]
    people = faces.cluster_faces(items)
    subject = faces.main_person(people)

    assert subject is not None
    assert "mine-1" in subject.faces, "얼굴 수가 아니라 나온 날 수로 뽑아야 합니다"
    assert len(subject.days) == 3


def test_main_person_of_nothing_is_none():
    assert faces.main_person([]) is None


# ----------------------------------------------------------------------
# 모델 파일 챙기기
# ----------------------------------------------------------------------


def _fake_model(path: Path, size: int) -> None:
    """크기만 맞춘 빈 파일 (내용까지 만들 필요는 없다)."""
    with path.open("wb") as fh:
        fh.truncate(size)


def test_models_ready_needs_both_files(tmp_path: Path):
    assert faces.models_ready(tmp_path) is False

    _fake_model(tmp_path / faces.DETECTOR.name, faces.DETECTOR.size)
    assert faces.models_ready(tmp_path) is False

    _fake_model(tmp_path / faces.RECOGNIZER.name, faces.RECOGNIZER.size)
    assert faces.models_ready(tmp_path) is True


def test_a_truncated_model_does_not_count(tmp_path: Path):
    _fake_model(tmp_path / faces.DETECTOR.name, faces.DETECTOR.size - 1)
    _fake_model(tmp_path / faces.RECOGNIZER.name, faces.RECOGNIZER.size)
    assert faces.models_ready(tmp_path) is False


def test_a_wrong_file_of_the_right_size_is_rejected(tmp_path: Path, monkeypatch):
    """크기만 맞고 내용이 다른 파일(오류 페이지 등)을 모델로 쓰면 안 된다."""
    target = tmp_path / faces.DETECTOR.name

    class Response:
        def __init__(self): self.left = 1
        def read(self, *_):
            if not self.left:
                return b""
            self.left = 0
            return b"\x00" * faces.DETECTOR.size
        def __enter__(self): return self
        def __exit__(self, *a): return False

    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: Response())
    assert faces._download_one(faces.DETECTOR, target) is False
    assert not target.exists()


def test_the_pinned_hashes_are_the_ones_from_opencv_zoo():
    """opencv_zoo 의 git-lfs 기록에 적힌 값. 바뀌면 확인이 필요하다."""
    assert faces.DETECTOR.size == 232_589
    assert faces.DETECTOR.sha256.startswith("8f2383e4")
    assert faces.RECOGNIZER.size == 38_696_353
    assert faces.RECOGNIZER.sha256.startswith("0ba9fbfa")


def test_git_lfs_pointer_is_rejected(tmp_path: Path, monkeypatch):
    """github 이 모델 대신 안내문을 주는 경우가 있다. 그걸 모델로 착각하면 안 된다."""
    pointer = b"version https://git-lfs.github.com/spec/v1\noid sha256:abc\nsize 1\n"

    class Response:
        def __init__(self, data): self.data = [data, b""]
        def read(self, *_): return self.data.pop(0)
        def __enter__(self): return self
        def __exit__(self, *a): return False

    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: Response(pointer))
    assert faces._download_one(faces.DETECTOR, tmp_path / "m.onnx") is False
    assert not (tmp_path / "m.onnx").exists()


def test_download_explains_how_to_do_it_by_hand(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(faces, "_download_one", lambda model, target: False)
    with pytest.raises(faces.FaceError, match="브라우저로"):
        faces.download_models(tmp_path, report=lambda _: None)


def test_engine_without_models_is_not_available(tmp_path: Path):
    engine = faces.FaceEngine(tmp_path)
    assert engine.available is False


# ----------------------------------------------------------------------
# 필요한 것 먼저 챙기기
# ----------------------------------------------------------------------


def test_install_opencv_reports_success(monkeypatch):
    class Done:
        returncode = 0

    monkeypatch.setattr("subprocess.run", lambda *a, **k: Done())
    monkeypatch.setattr(faces, "opencv_available", lambda: True)

    messages: list[str] = []
    assert faces.install_opencv(messages.append) is True
    assert any("설치했습니다" in message for message in messages)


def test_install_opencv_reports_failure(monkeypatch):
    class Failed:
        returncode = 1

    monkeypatch.setattr("subprocess.run", lambda *a, **k: Failed())
    monkeypatch.setattr(faces, "opencv_available", lambda: False)

    messages: list[str] = []
    assert faces.install_opencv(messages.append) is False
    assert any("설치하지 못했습니다" in message for message in messages)
