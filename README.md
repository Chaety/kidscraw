# kidscraw

키즈노트 알림장·앨범을 내 컴퓨터로 모아서 **책처럼 넘겨보는** 도구입니다.

어린이집을 옮기거나 아이가 졸업하면 앱에서 예전 글이 안 보이게 됩니다.
그 전에 사진과 글을 통째로 내려받아 두고, 연도별 목차가 있는 책 한 권으로 만들어 둡니다.

- **수집** — 키즈노트 웹에 내 계정으로 로그인해서 앱이 쓰는 것과 같은 JSON API로 글·사진을 받아옵니다
- **보관** — 글은 SQLite에, 사진은 원본 화질 그대로 폴더에 저장합니다 (전부 내 PC 안에만)
- **읽기** — 좌우로 넘기는 책 뷰어(HTML), 연/월 목차, 본문 검색
- **인쇄** — A4 포토북 PDF로 내보내기

```
알림장 22편 · 사진 71장  →  book/index.html (61쪽)  ·  album.pdf (31쪽)
```

---

## 설치

Python 3.11 이상이 필요합니다. ([python.org](https://www.python.org/downloads/) —
윈도우는 설치 화면의 **"Add python.exe to PATH"** 를 꼭 체크하세요.)

### 윈도우: 더블클릭으로

명령어를 몰라도 됩니다.

1. GitHub 저장소에서 **Code → Download ZIP** 으로 내려받고 압축을 풉니다
2. 폴더 안의 **`kidscraw-windows.bat`** 을 더블클릭합니다

처음 한 번은 알아서 준비(가상환경 생성·설치)를 하고, 그다음부터는 메뉴가 뜹니다.

```
  1  로그인
  2  연결 진단  (처음이라면 여기부터)
  3  전부 수집  (첫 알림장까지 - 처음 한 번)
  4  새 글만 수집
  5  책 만들기 + 열기
  6  PDF 만들기
  A  기간별로 나눠 만들기  (연도·학기·월 단위로 여러 권, HTML/PDF)
  B  사진 고르기          (잘 나온 사진 A급·B급으로 나누기)
```

번호만 고르면 됩니다. **9번(업데이트)** 은 최신 코드를 받아 덮어씁니다.
`data` 폴더와 `config.toml` 은 건드리지 않습니다.

> 저장소가 **비공개**면 ZIP 을 익명으로 받을 수 없어 404 가 납니다. 이때 9번은
> `git clone` 으로 갈아탑니다(한 번 로그인하면 자격 증명이 저장됩니다).
> 그 뒤로는 `git pull` 로 조용히 업데이트됩니다.

### 직접 설치 (macOS · Linux · 명령줄이 편한 경우)

```bash
git clone https://github.com/chaety/kidscraw.git
cd kidscraw
python -m venv .venv && source .venv/bin/activate     # 윈도우: .venv\Scripts\Activate.ps1
pip install -e .          # PDF까지 쓰려면:  pip install -e ".[pdf]"
```

> 윈도우 PowerShell에서 `.venv\Scripts\Activate.ps1` 이 실행 정책 때문에 막히면,
> 활성화를 건너뛰고 `.venv\Scripts\python.exe -m kidscraw ...` 로 바로 실행하면 됩니다.

## 5분 만에 시작하기

```bash
kidscraw init                 # config.toml 만들기 → 아이디 입력
kidscraw login                # 로그인하고 세션 저장, 아이 목록 확인
kidscraw doctor               # ★ 수집 전에 무엇이 되고 안 되는지 확인
kidscraw sync --full          # 첫 글부터 전부 수집 (처음 한 번만 오래 걸립니다)
kidscraw book --open          # 책 뷰어를 만들고 브라우저로 열기
kidscraw pdf --out 우리아이.pdf  # 인쇄용 PDF
```

그 다음부터는 `kidscraw sync` 만 실행하면 **새로 올라온 글만** 이어서 받습니다.

> **본인 PC에서 실행하세요.** 키즈노트 비밀번호가 필요하고, 사진에는 다른 아이가 함께 찍혀
> 있을 수 있습니다. 공용 서버나 임시 클라우드 환경에 계정을 붙이지 마세요.

### 카카오·네이버 계정으로 쓰신다면

키즈노트 로그인은 세 갈래입니다 — 자체 계정(휴대폰번호+비밀번호), 카카오, 네이버.
소셜 로그인 계정은 아이디/비밀번호 폼이 없으므로, **브라우저에서 이미 로그인한 세션을
빌려 옵니다.**

1. 크롬에서 https://www.kidsnote.com 에 평소처럼 로그인
2. `F12` → **Application** 탭 → 왼쪽 **Cookies** → `https://www.kidsnote.com`
3. `sessionid` 의 **Value** 를 복사
4. 아래 명령 실행

```bash
kidscraw login --cookie "sessionid=여기에붙여넣기"
```

한 번만 하면 `data/session.json` 에 저장돼서 다음부터는 `kidscraw sync` 만 하면 됩니다.
세션이 만료되면 같은 방법으로 다시 넣으세요. 명령 기록에 남기기 싫으면
`--cookie -` 로 표준입력에서 읽힐 수도 있습니다.

### `kidscraw doctor` — 계정을 처음 붙일 때

키즈노트는 공개 API가 아니라서 필드 이름이 바뀔 수 있습니다. `doctor` 는 로그인부터 사진
1장 실제 다운로드까지 한 번에 훑고, 어긋난 곳이 있으면 **어느 파일의 어느 목록에 무엇을
추가하면 되는지**까지 알려줍니다.

```
[3] reports 목록
  ✓ 서버에 총 412건
      한 건의 키 8개: attached_images, author, cls, content, created, date_written, id, modified
      ─ 주요 필드 모양 ─
        attached_images: [1] {id, original, small}
        content: str(34자)
        date_written: date(10자)
      ─ kidscraw 해석 결과 ─
        id=1234  날짜=2025-03-04  본문=34자  사진=1장  작성자=있음
  ✓ 사진 키 인식: attached_images
        받게 될 주소: url(img.kidsnote.com.jpg)
[4] 사진 다운로드
  ✓ reports: 사진 1장 내려받기 성공 (2,481,053바이트, 원본 화질)

═══ 전부 정상입니다 ═══
```

출력에는 **값이 아니라 모양만** 찍힙니다. 아이 이름은 `하○`, 본문은 `str(34자)`, 사진 주소는
`url(호스트.확장자)` 로만 나오므로 그대로 복사해 공유해도 개인정보가 새지 않습니다.
값까지 봐야 하면 `--show-values` 를 붙이세요 (그 출력은 공유하지 마세요).

```bash
kidscraw doctor --out 진단.txt     # 파일로 저장해서 공유
```

---

## 명령어

| 명령 | 하는 일 |
|---|---|
| `kidscraw init` | 설정 파일(`config.toml`) 생성 |
| `kidscraw login` | 로그인 후 세션 저장 (소셜 로그인은 `--cookie`) |
| `kidscraw doctor` | 계정 연결 진단 (처음 붙일 때 여기부터) |
| `kidscraw children` | 계정에 연결된 아이와 ID 확인 |
| `kidscraw sync` | 새 글·사진 수집 (증분) |
| `kidscraw sync --full` | 첫 글까지 전부 수집 |
| `kidscraw book` | 책 뷰어(HTML) 생성 |
| `kidscraw pdf` | 인쇄용 PDF 생성 (`--split year/semester/month` 로 나눠 뽑기) |
| `kidscraw grade` | 사진 등급 매기기 (`--people` 로 우리 아이 얼굴까지 보기) |
| `kidscraw serve` | 책을 로컬 웹서버로 열기 (`http://127.0.0.1:8765`) |
| `kidscraw stats` | 지금까지 모은 현황 |
| `kidscraw probe` | 서버 원본 JSON 확인 (문제 진단용) |
| `kidscraw reparse` | 재크롤링 없이 저장된 원본 JSON으로 다시 파싱 |

자주 쓰는 옵션:

```bash
kidscraw sync --kinds reports          # 알림장만 (앨범 제외)
kidscraw sync --since 2024-03-01       # 이 날짜 이후만
kidscraw sync --no-media               # 글만 먼저 받고 사진은 나중에
kidscraw book --child 12345 --title "하늘이 다섯 살"
kidscraw pdf --since 2025-01-01 --until 2025-12-31 --out 2025.pdf
```

### 과거 데이터는 어디까지 받을 수 있나요?

`--full` 을 쓰면 **가장 오래된 첫 알림장까지** 되감아 받습니다. 목록 API가 페이지 커서로
계속 이어지기 때문에 연 단위 기록도 전부 가져옵니다.

다만 한 가지 한계가 있습니다. **키즈노트 계정에서 아이 연결이 끊기면**(졸업·퇴소 후
어린이집이 연결을 해제한 경우) 서버가 그 아이를 아예 목록에서 빼기 때문에 접근할 수
없습니다. `kidscraw children` 에 보이는 아이는 전부 처음부터 받을 수 있으니,
**아직 보일 때 미리 받아 두는 것**이 안전합니다.

중간에 끊겨도 괜찮습니다. 글과 사진 수집이 분리돼 있어서 다시 `kidscraw sync` 를 실행하면
받다 만 지점부터 이어집니다.

---

## 책 뷰어 사용법

`kidscraw book` 을 실행하면 `data/book/index.html` 이 만들어집니다. 더블클릭으로 바로 열립니다
(서버 필요 없음).

| 조작 | |
|---|---|
| `←` `→` / 스페이스 | 쪽 넘기기 |
| 화면 밀기 | 모바일에서 쪽 넘기기 |
| `t` | 목차 열기/닫기 (날짜별, 사진 장수 표시) |
| `g` | **모아보기** — 모든 쪽을 작은 그림으로 한눈에, 누르면 그 쪽으로 |
| `c` | **책 색 바꾸기** — 리넨 · 화이트 · 슬레이트 · 나이트 |
| `f` | 전체 화면 |
| `/` | 검색창으로 이동 |
| `p` | 인쇄(브라우저에서 PDF로 저장) |
| 사진 클릭 | 크게 보기 — `←` `→` 나 밀어서 **앞뒤 사진으로 넘기기** |
| 글 누르기 (폰) | 글을 크게 읽는 창 |
| `Esc` | 닫기 |

조판은 시중 포토북처럼 짭니다. 표지(대표 사진) → 연도 속표지(그해 사진 콜라주) →
하루치씩.

- **칸을 사진에 맞춥니다.** 정해진 칸에 사진을 끼우면 비율이 안 맞는 사진이 칸 안에서
  작게 떠서 빈틈이 들쭉날쭉해집니다. kidscraw 는 사진들의 실제 가로·세로 비율로 줄과 단을
  계산해서(구글 포토 같은 'justified' 배치), **잘라내지 않고도 빈틈 없이** 크게 앉힙니다.
- **선생님 글도 사진 옆에 함께** 앉습니다. 글이 짧으면 좁은 띠로, 길면 넓은 단으로 —
  남는 자리를 글 칸으로 씁니다. 사진이 없는 날의 짧은 글은 쪽 가운데에 편지처럼 놓습니다.
- **사진이 많은 날**은 쪽을 고르게 나눕니다 (13장이면 6+6+1 이 아니라 4+5+4).
- **사진도 글도 자르지 않습니다.** 글 칸에 다 안 들어가는 글은 다음 사진 쪽의 글 칸으로,
  그래도 남으면 글만 있는 '이어서' 쪽으로 넘어갑니다.
- **표지·속표지 사진**은 `kidscraw grade` 로 등급을 매겨 두면 우리 아이가 나온 A급 사진에서
  고릅니다. 등급이 없으면 기간 전체에서 고르게 고릅니다.

책 색은 `config.toml` 의 `[book] theme` 으로 기본값을 정합니다(PDF 도 이 색으로 나옵니다).
뷰어에서 고른 색은 그 브라우저에 기억됩니다.

`p` 를 누르거나 인쇄 단추를 누르면 **책 전체**를 펼쳐서 인쇄합니다(Ctrl+P 도 같습니다).
다만 브라우저마다 결과가 달라서, 인쇄본이 필요하면 아래 `kidscraw pdf` 쪽이 확실합니다.

## PDF 내보내기

```bash
kidscraw pdf --out 우리아이.pdf
```

A4 **가로**로 눕힌 포토북입니다. 웹 뷰어와 **같은 쪽 계획**을 그대로 그리므로 표지·속표지·
사진 배치가 화면과 같습니다(동영상은 빠지므로 그날 쪽 구성만 조금 달라질 수 있습니다).
글이 길면 '이어서' 쪽으로 넘어가고, 잘려 사라지는 부분은 없습니다.

기간별로 나눠 뽑을 수도 있습니다 (묶음마다 파일 하나):

```bash
kidscraw pdf --split semester      # 학기별 (3~8월 / 9~2월)
kidscraw pdf --split year          # 연도별
kidscraw pdf --split month         # 월별
kidscraw book --split semester     # 책 뷰어도 같은 방식으로
```

글꼴은 **Pretendard** 를 함께 넣어 두었습니다(SIL OFL 1.1, `kidscraw/assets/fonts/`).
PC 에 따로 설치하지 않아도, 인터넷이 없어도 웹 뷰어와 PDF 가 같은 글꼴로 나옵니다.
다른 글꼴로 찍고 싶으면 직접 지정하세요.

```bash
kidscraw pdf --font ~/Downloads/NanumGothic.ttf   # 폰트를 직접 지정
```

---

## 사진 고르기 (A급 · B급)

사진이 수백·수천 장이면 다 싣기도, 고르기도 어렵습니다. `kidscraw grade` 가 대신 골라 줍니다.

```bash
kidscraw grade            # 등급 매기기 + 확인용 표(사진등급.html) 만들기
kidscraw book --grade a   # A급만 실어서 책 만들기
kidscraw book --grade ab  # A급 + B급
kidscraw book --best      # 비슷한 사진 묶음마다 가장 잘 나온 한 장만
kidscraw pdf  --grade a   # PDF 도 같은 방식
```

무엇을 보고 고르나요?

1. **비슷한 사진 묶기** — 사진의 생김새를 64비트로 요약(dHash)해 같은 장면끼리 묶습니다.
   연달아 찍은 사진 중 한 장만 남기고 싶을 때 쓰는 기준입니다.
2. **점수** — 선명도(흔들림)를 가장 크게 보고, 밝기·대비·해상도를 함께 봅니다.
   초점이 나간 사진은 아무리 밝아도 점수가 높을 수 없도록 선명도를 **곱셈**으로 씁니다.
3. **얼굴** — `--people` 을 붙이면 얼굴을 찾아 **얼굴 자리가 또렷한지**를 봅니다.
   배경만 선명하고 아이가 흐린 사진은 내려갑니다. 얼굴이 크게 나온 사진에는
   가산점이 붙고, 아무도 안 찍힌 사진은 뒤로 밀립니다.

### 우리 아이 얼굴로 고르기

```bash
kidscraw grade --people          # 얼굴을 알아보고, 우리 아이가 잘 나온 사진을 위로
kidscraw book --grade a --only-child   # 우리 아이가 나온 A급 사진만
```

**아이 사진을 미리 골라 줄 필요가 없습니다.** 알림장에는 우리 아이가 거의 매번 나오고
다른 친구들은 가끔 나옵니다. 그래서 모든 사진에서 얼굴을 찾아 비슷한 얼굴끼리 묶은 뒤,
**가장 여러 날에 걸쳐 나오는 사람**을 우리 아이로 봅니다. (얼굴 개수가 아니라 '나온 날 수'로
세는 이유는, 단체 사진에 여러 번 찍힌 친구가 이기지 않게 하기 위해서입니다.)

- 처음 한 번 얼굴 인식 모델 두 개(약 40MB)를 내려받아 `data/models/` 에 둡니다.
  받는 곳은 OpenCV 공식 모델 저장소(opencv_zoo)이고, **사진은 PC 밖으로 나가지 않습니다.**
- `opencv-python-headless` 도 필요한데, 없으면 **자동으로 설치합니다**
  (직접 하시려면 `pip install "kidscraw[faces]"`)
- 자동으로 정한 아이가 틀렸으면 `data/사진등급.html` 의 **사람별 얼굴**에서 번호를 확인해
  `kidscraw grade --people --who 3` 처럼 바꿉니다.
- 다시 매기기: `kidscraw grade --people --force`

| 등급 | 뜻 |
|---|---|
| A급 | 묶음의 대표이면서 점수도 높은 사진 |
| B급 | 쓸 만하지만 대표는 아닌 사진 |
| C급 | 흔들렸거나 너무 어둡거나 얼굴이 안 보이는 사진 |

**원본은 건드리지 않습니다.** 등급은 DB에만 적히고, 책을 만들 때 골라 싣는 데만 씁니다.
마음에 안 들면 `kidscraw grade --force` 로 다시 매기거나, 그냥 등급 없이 전부 실으면 됩니다.
자동으로 매긴 결과는 `data/사진등급.html` 에서 묶음별로 눈으로 확인할 수 있습니다.

---

## 설정 파일

`config.toml` (`.gitignore` 에 들어 있습니다):

```toml
[auth]
username = "01012345678"   # 어린이집에서 안내받은 휴대폰 번호(또는 이메일)가 아이디
# password = "..."         # 비워두면 환경변수 KIDSNOTE_PASSWORD 또는 실행 시 입력
                           # 카카오·네이버 계정이면 둘 다 비우고 login --cookie 를 쓰세요

[storage]
data_dir = "./data"

[crawl]
timezone = "Asia/Seoul"
kinds = ["reports", "albums"]
page_size = 30
delay = 0.4              # 요청 사이 대기(초). 서버 부담을 줄입니다
children = []            # 비우면 전체

[book]
photos_per_page = 4
title = ""            # 비우면 "<아이 이름>의 알림장"
child_name = ""       # 표지에 넣을 이름. 비우면 키즈노트에서 가져온 값
center_name = ""      # 어린이집 이름이 안 넘어오는 계정이 있어 직접 넣을 수 있게
videos = true         # 동영상을 책에 넣을지 (PDF는 항상 사진만)
theme = "linen"       # 책 색: linen(밝은 종이) · white · slate · night
```

환경변수 `KIDSNOTE_USERNAME` / `KIDSNOTE_PASSWORD` 가 파일 값보다 우선합니다.

## 저장 구조

```
data/
├── kidscraw.db          # 알림장 본문 + 서버 원본 JSON + 사진 메타
├── media/777/2025-03/reports_1234_00.jpg
├── session.json         # 로그인 쿠키 (0600)
└── book/index.html      # 책 뷰어 (book/thumbs/ 에 모아보기용 작은 사진)
```

핵심 설계 하나: **서버가 준 JSON을 통째로 DB에 보관합니다.** 키즈노트는 공개 API가 아니라서
필드 이름이 바뀔 수 있는데, 원본이 남아 있으면 `kidscraw reparse` 로 재크롤링 없이 다시 해석할 수
있습니다. 사진은 SHA-256으로 중복을 걸러 같은 사진을 두 번 저장하지 않습니다.

---

## 문제가 생기면

**로그인이 안 돼요** — 키즈노트 웹(https://www.kidsnote.com)에서 같은 아이디로 로그인되는지
먼저 확인하세요. 카카오·네이버로 가입하셨다면 위의 `--cookie` 방법을 쓰세요.
로그인 후 역할(엄마/아빠) 선택 화면이 뜬다면 `config.toml` 에
`role = "father"` (또는 `"mother"`)를 추가하세요.

**글은 받아지는데 사진이 비어요** — `kidscraw doctor` 를 먼저 실행하세요. 사진 키가 바뀌었다면
후보 키 이름과 고칠 위치를 바로 알려줍니다. `kidscraw/models.py` 의 `_IMAGE_LIST_KEYS` 에
키를 추가한 뒤 `kidscraw reparse` → `kidscraw sync` 하면 재크롤링 없이 복구됩니다.

**세션이 만료됐대요** — `kidscraw login` 을 다시 실행하세요.

**사진 몇 장이 실패했어요** — `kidscraw sync` 를 한 번 더 돌리면 실패한 것만 재시도합니다.

**동영상은요?** — 사진과 함께 자동으로 받습니다. 웹 뷰어에서는 그 자리에서 재생되고,
인쇄용 PDF에는 (당연히) 사진만 들어갑니다. 책에 넣기 싫으면 `[book] videos = false`.

**세로 사진이 눕혀서 나와요** — 예전 버전에서 받은 사진은 크기가 잘못 기록돼 있을 수 있습니다.
`kidscraw reparse` 를 한 번 실행하면 저장된 파일을 다시 재서 바로잡습니다 (재다운로드 없음).

## 개발

```bash
pip install -e ".[dev,pdf]"
pytest            # 네트워크 없이 도는 691개 테스트
```

`tests/` 는 가짜 클라이언트로 로그인·페이지네이션·증분 수집·사진 중복 제거·조판·PDF 생성을
전부 오프라인에서 검증합니다. `doctor` 는 필드명이 바뀐 서버까지 흉내 내서 확인합니다.

## 참고

- 키즈노트가 공개한 API가 아니라 웹에서 쓰는 내부 엔드포인트를 이용합니다. 서비스가 바뀌면
  동작하지 않을 수 있습니다.
- **본인 계정으로 본인 아이의 기록만** 내려받는 용도입니다. 받은 사진에는 다른 아이가 함께 찍혀
  있을 수 있으니 외부에 공유하지 마세요.
- `delay` 를 0으로 낮추지 마세요. 서버에 부담을 줍니다.

MIT License.
