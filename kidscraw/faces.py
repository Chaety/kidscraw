"""얼굴 알아보기 — 우리 아이가 나온 사진 찾기.

원리는 **아이 얼굴을 미리 알려 주지 않아도 된다**는 데 있다. 알림장 사진에는
우리 아이가 거의 매번 나오고 다른 친구들은 가끔 나온다. 그래서

  1. 모든 사진에서 얼굴을 찾아 '얼굴의 생김새'를 숫자 128개로 바꾸고,
  2. 비슷한 얼굴끼리 묶은 뒤,
  3. **가장 여러 날에 걸쳐 나오는 묶음**을 우리 아이로 본다.

이러면 사진을 한 장도 고르지 않아도 아이가 정해진다. 물론 틀릴 수 있으니
확인용 표에서 사람별 얼굴을 보여 주고, 아니면 `--who` 로 바꿀 수 있게 한다.

얼굴 비교에는 opencv 와 모델 파일 두 개가 필요하다. 모델은 처음 한 번만
내려받아 data/models/ 에 둔다. 없으면 이 기능만 꺼지고 나머지는 그대로 돈다.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

Reporter = Callable[[str], None]

# 같은 사람으로 볼 최소 닮음 (SFace 권장값). 1에 가까울수록 똑같은 얼굴.
SAME_PERSON = 0.363

# 이보다 확신이 낮은 얼굴은 버린다 (뒤통수, 인형, 그림 등)
MIN_DETECTION_SCORE = 0.75


@dataclass(frozen=True)
class ModelFile:
    """내려받아야 하는 모델 파일 하나.

    크기와 sha256 은 opencv_zoo 저장소의 git-lfs 기록에서 가져온 값이다.
    받은 파일이 이것과 다르면 쓰지 않는다 (중간에 끊겼거나 엉뚱한 게 왔거나).
    """

    name: str
    urls: tuple[str, ...]
    size: int
    sha256: str

    def path(self, model_dir: Path) -> Path:
        return Path(model_dir) / self.name

    def matches(self, path: Path) -> bool:
        try:
            if path.stat().st_size != self.size:
                return False
        except OSError:
            return False
        return _sha256(path) == self.sha256


_ZOO = "opencv/opencv_zoo"
_BRANCH = "main"


def _zoo_urls(folder: str, name: str) -> tuple[str, ...]:
    # github.com/.../raw/ 는 git-lfs 로 올라간 파일도 실제 내용을 준다.
    # raw.githubusercontent.com 은 lfs 인 경우 안내문(포인터)만 주므로 뒤에 둔다.
    return (
        f"https://github.com/{_ZOO}/raw/{_BRANCH}/models/{folder}/{name}",
        f"https://raw.githubusercontent.com/{_ZOO}/{_BRANCH}/models/{folder}/{name}",
        f"https://cdn.jsdelivr.net/gh/{_ZOO}@{_BRANCH}/models/{folder}/{name}",
    )


DETECTOR = ModelFile(
    "face_detection_yunet_2023mar.onnx",
    _zoo_urls("face_detection_yunet", "face_detection_yunet_2023mar.onnx"),
    size=232_589,
    sha256="8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
)
RECOGNIZER = ModelFile(
    "face_recognition_sface_2021dec.onnx",
    _zoo_urls("face_recognition_sface", "face_recognition_sface_2021dec.onnx"),
    size=38_696_353,
    sha256="0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
)
MODELS = (DETECTOR, RECOGNIZER)


class FaceError(Exception):
    pass


# ----------------------------------------------------------------------
# opencv 챙기기
# ----------------------------------------------------------------------

OPENCV_PACKAGE = "opencv-python-headless"


def opencv_available() -> bool:
    try:
        import cv2  # noqa: F401
    except ImportError:
        return False
    return True


def install_opencv(report: Reporter = print) -> bool:
    """얼굴 알아보기에 필요한 opencv 를 대신 설치한다.

    "pip install 하세요" 라고 알려 주고 끝내면, 배치 파일을 더블클릭해서 쓰는
    분에게는 막다른 길이다. 어차피 이 기능을 켠 김에 여기서 깔아 준다.
    """
    import importlib
    import subprocess
    import sys

    report(f"  {OPENCV_PACKAGE} 를 설치합니다... (약 40MB, 1~2분)")
    result = subprocess.run(
        [sys.executable, "-m", "pip", "install", "--quiet", OPENCV_PACKAGE]
    )
    importlib.invalidate_caches()
    if result.returncode == 0 and opencv_available():
        report("  설치했습니다.")
        return True
    report("  설치하지 못했습니다.")
    return False


# ----------------------------------------------------------------------
# 모델 파일 챙기기
# ----------------------------------------------------------------------


def models_ready(model_dir: Path) -> bool:
    """모델이 갖춰졌는지. 크기만 빠르게 본다 (내용 검사는 받을 때 한 번)."""
    return all(_right_size(model.path(model_dir), model) for model in MODELS)


def _right_size(path: Path, model: ModelFile) -> bool:
    try:
        return path.is_file() and path.stat().st_size == model.size
    except OSError:
        return False


def _sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 256), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_models(model_dir: Path, *, report: Reporter = print) -> None:
    """없는 모델만 내려받는다. 실패하면 손으로 받는 방법을 알려 준다."""
    model_dir = Path(model_dir)
    model_dir.mkdir(parents=True, exist_ok=True)

    for model in MODELS:
        target = model.path(model_dir)
        if _right_size(target, model):
            continue
        megabytes = max(1, round(model.size / 1_000_000))
        report(f"  {model.name} 내려받는 중... (약 {megabytes}MB)")
        if not _download_one(model, target):
            raise FaceError(
                f"{model.name} 을 내려받지 못했습니다.\n"
                f"  브라우저로 아래 주소를 열어 파일을 받은 뒤,\n"
                f"    {model.urls[0]}\n"
                f"  이 폴더에 넣어 주세요:\n    {model_dir}\n"
                f"  (받은 파일 크기가 {model.size:,}바이트여야 합니다)"
            )
        report(f"  {model.name} 준비됨")


def _download_one(model: ModelFile, target: Path) -> bool:
    import urllib.error
    import urllib.request

    partial = target.with_suffix(target.suffix + ".part")
    for url in model.urls:
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "kidscraw"})
            with urllib.request.urlopen(request, timeout=180) as response:
                with partial.open("wb") as out:
                    while chunk := response.read(1024 * 256):
                        out.write(chunk)
        except (urllib.error.URLError, OSError, TimeoutError):
            partial.unlink(missing_ok=True)
            continue

        # git-lfs 안내문이 대신 오거나, 중간에 끊겼거나, 엉뚱한 파일일 수 있다.
        if _is_lfs_pointer(partial) or not model.matches(partial):
            partial.unlink(missing_ok=True)
            continue

        partial.replace(target)
        return True
    return False


def _is_lfs_pointer(path: Path) -> bool:
    """git-lfs 안내문이 대신 내려온 경우 (진짜 모델이 아니다)."""
    try:
        with path.open("rb") as fh:
            return fh.read(40).startswith(b"version https://git-lfs")
    except OSError:
        return False


# ----------------------------------------------------------------------
# 얼굴 찾고 숫자로 바꾸기
# ----------------------------------------------------------------------


@dataclass
class FaceRecord:
    """사진 한 장에서 찾은 얼굴 하나."""

    box: tuple[int, int, int, int]      # x, y, 너비, 높이 (원본 크기 기준)
    score: float                        # 얼굴이 맞다는 확신 0~1
    embedding: Sequence[float]          # 생김새 숫자 (128개)


class FaceEngine:
    """opencv 의 YuNet(찾기) + SFace(알아보기) 를 감싼다."""

    def __init__(self, model_dir: Path) -> None:
        self.model_dir = Path(model_dir)
        self._detector: Any = None
        self._recognizer: Any = None
        self._cv2: Any = None

    @property
    def available(self) -> bool:
        try:
            self._load()
        except FaceError:
            return False
        return True

    def _load(self) -> None:
        if self._recognizer is not None:
            return
        try:
            import cv2
        except ImportError as exc:
            raise FaceError(
                "얼굴 알아보기에는 opencv 가 필요합니다.\n"
                "  pip install opencv-python-headless"
            ) from exc

        if not models_ready(self.model_dir):
            raise FaceError("얼굴 모델 파일이 아직 없습니다.")

        _quiet_opencv(cv2)

        try:
            detector = cv2.FaceDetectorYN.create(
                str(DETECTOR.path(self.model_dir)), "", (320, 320),
                score_threshold=MIN_DETECTION_SCORE,
            )
            recognizer = cv2.FaceRecognizerSF.create(
                str(RECOGNIZER.path(self.model_dir)), ""
            )
        except Exception as exc:  # 모델이 깨졌거나 opencv 가 너무 낡음
            raise FaceError(f"얼굴 모델을 여는 데 실패했습니다: {exc}") from exc

        self._cv2 = cv2
        self._detector = detector
        self._recognizer = recognizer

    def faces(self, image_path: Path, *, max_side: int = 1024) -> list[FaceRecord]:  # noqa: D401
        """사진 한 장에서 얼굴들을 찾아 생김새 숫자로 바꾼다."""
        self._load()
        cv2 = self._cv2

        image = cv2.imread(str(image_path))
        if image is None:
            return []

        height, width = image.shape[:2]
        scale = 1.0
        if max(height, width) > max_side:
            scale = max_side / max(height, width)
            image = cv2.resize(image, (int(width * scale), int(height * scale)))
            height, width = image.shape[:2]

        self._detector.setInputSize((width, height))
        found, detections = self._detector.detect(image)
        if detections is None or not len(detections):
            return []

        out: list[FaceRecord] = []
        for row in detections:
            try:
                aligned = self._recognizer.alignCrop(image, row)
                feature = self._recognizer.feature(aligned)
            except Exception:
                continue
            x, y, w, h = (float(v) / scale for v in row[:4])
            out.append(
                FaceRecord(
                    box=(int(x), int(y), int(w), int(h)),
                    score=float(row[-1]),
                    embedding=[float(v) for v in feature.flatten()],
                )
            )
        return out


def _quiet_opencv(cv2: Any) -> None:
    """opencv 5 가 모델을 열 때마다 찍는 안내문을 지운다.

    "Targets are not supported by the new graph engine for now" 는 가속 타깃
    지정이 무시된다는 뜻일 뿐, 결과에는 영향이 없다. 사용자에게는 오류처럼
    보이므로 조용히 시킨다.
    """
    try:
        cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
    except Exception:
        pass


# ----------------------------------------------------------------------
# 같은 사람끼리 묶기
# ----------------------------------------------------------------------


def similarity(left: Sequence[float], right: Sequence[float]) -> float:
    """두 얼굴이 얼마나 닮았는지 (-1 ~ 1). 같은 사람이면 0.363 이상."""
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    norm_left = sum(a * a for a in left) ** 0.5
    norm_right = sum(b * b for b in right) ** 0.5
    if not norm_left or not norm_right:
        return 0.0
    return dot / (norm_left * norm_right)


@dataclass
class Person:
    """같은 사람으로 묶인 얼굴들."""

    id: int
    center: list[float]
    faces: list[Any]                     # 묶인 얼굴 키(호출한 쪽이 정한다)
    days: set[str]

    def absorb(self, embedding: Sequence[float], key: Any, day: str) -> None:
        count = len(self.faces)
        self.center = [
            (old * count + new) / (count + 1) for old, new in zip(self.center, embedding)
        ]
        self.faces.append(key)
        if day:
            self.days.add(day)


def cluster_faces(
    items: Iterable[tuple[Any, str, Sequence[float]]], *, threshold: float = SAME_PERSON
) -> list[Person]:
    """(키, 날짜, 생김새) 들을 사람별로 묶는다.

    한 번 훑으면서 이미 만든 사람과 닮았으면 그쪽에 넣고, 아니면 새 사람을
    만든다. 얼굴 수천 개까지는 이 단순한 방법으로 충분하다.
    """
    people: list[Person] = []
    for key, day, embedding in items:
        best: Person | None = None
        best_score = threshold
        for person in people:
            score = similarity(person.center, embedding)
            if score >= best_score:
                best, best_score = person, score
        if best is None:
            people.append(
                Person(
                    id=len(people),
                    center=list(embedding),
                    faces=[key],
                    days={day} if day else set(),
                )
            )
        else:
            best.absorb(embedding, key, day)
    return people


def main_person(people: Sequence[Person]) -> Person | None:
    """우리 아이 = **가장 여러 날에 나오는 사람.**

    얼굴 개수로 뽑으면 단체 사진에 여러 번 나온 친구가 이길 수 있다. 날짜 수로
    세면 '매일 나오는 사람'이 뽑히고, 그게 우리 아이다.
    """
    if not people:
        return None
    return max(people, key=lambda person: (len(person.days), len(person.faces)))


# ----------------------------------------------------------------------
# 저장 형식
# ----------------------------------------------------------------------


def pack(embedding: Sequence[float]) -> bytes:
    return struct.pack(f"<{len(embedding)}f", *embedding)


def unpack(blob: bytes) -> list[float]:
    if not blob:
        return []
    return list(struct.unpack(f"<{len(blob) // 4}f", blob))
