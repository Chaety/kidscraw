@echo off
rem ===========================================================
rem  kidscraw - 윈도우용 실행기
rem  이 파일을 더블클릭하면 됩니다. 명령어를 외울 필요 없습니다.
rem ===========================================================
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1

set VENV_PY=.venv\Scripts\python.exe

echo.
echo   ==========================================
echo      kidscraw - 키즈노트 알림장 모으기
echo   ==========================================
echo.

rem ---- 파이썬 확인 -------------------------------------------------
where python >nul 2>nul
if errorlevel 1 (
    echo   [!] 파이썬이 설치되어 있지 않습니다.
    echo.
    echo       https://www.python.org/downloads/ 에서 받아 설치하세요.
    echo       설치 화면 맨 아래 "Add python.exe to PATH" 를 꼭 체크하세요.
    echo.
    pause
    exit /b 1
)

rem ---- 가상환경 준비 -----------------------------------------------
if not exist "%VENV_PY%" (
    echo   처음 실행이라 준비를 좀 하겠습니다. 1~2분 걸립니다...
    echo.
    python -m venv .venv
    if errorlevel 1 (
        echo   [!] 가상환경을 만들지 못했습니다.
        pause
        exit /b 1
    )
    "%VENV_PY%" -m pip install --upgrade pip --quiet
    echo   필요한 것들을 설치하는 중...
    "%VENV_PY%" -m pip install -e ".[pdf]" --quiet
    if errorlevel 1 (
        echo   [!] 설치에 실패했습니다. 위 메시지를 확인해 주세요.
        pause
        exit /b 1
    )
    echo   준비 끝!
    echo.
)

rem ---- 설정 파일 ---------------------------------------------------
if not exist "config.toml" (
    "%VENV_PY%" -m kidscraw init >nul 2>nul
    echo   config.toml 을 만들었습니다.
    echo   메모장으로 열어 키즈노트 아이디(휴대폰 번호)를 적어 주세요.
    echo.
    choice /c YN /n /m "   지금 메모장으로 열까요? (Y/N) "
    if !errorlevel! equ 1 notepad config.toml
    echo.
)

:menu
echo.
echo   ------------------------------------------
echo     1  로그인
echo     2  연결 진단  (처음이라면 여기부터)
echo     3  전부 수집  (첫 알림장까지 - 처음 한 번)
echo     4  새 글만 수집
echo     5  책 만들기 + 열기
echo     6  PDF 만들기
echo     7  지금까지 모은 현황
echo     8  설정 파일 열기
echo     9  최신 버전으로 업데이트
echo     0  끝내기
echo   ------------------------------------------
echo.
set "choice="
set /p choice="   번호를 고르세요: "

if "%choice%"=="1" goto login
if "%choice%"=="2" goto doctor
if "%choice%"=="3" goto syncfull
if "%choice%"=="4" goto sync
if "%choice%"=="5" goto book
if "%choice%"=="6" goto pdf
if "%choice%"=="7" goto stats
if "%choice%"=="8" goto config
if "%choice%"=="9" goto update
if "%choice%"=="0" goto end
echo   그런 번호는 없습니다.
goto menu

:login
echo.
echo   로그인 방법을 고르세요.
echo     1  아이디 / 비밀번호   (키즈노트 자체 계정)
echo     2  브라우저 쿠키       (카카오, 네이버 계정이거나 1번이 안 될 때)
echo.
set "how="
set /p how="   번호: "
if "%how%"=="2" goto cookie
echo.
"%VENV_PY%" -m kidscraw login
goto after

:cookie
echo.
echo   크롬에서 https://www.kidsnote.com 에 로그인한 뒤,
echo   F12 - Application 탭 - 왼쪽 Cookies - https://www.kidsnote.com
echo   에서 sessionid 의 Value 를 복사해 아래에 붙여넣으세요.
echo   (붙여넣기는 마우스 오른쪽 클릭)
echo.
set "sid="
set /p sid="   sessionid: "
if "%sid%"=="" (
    echo   아무것도 입력하지 않으셨습니다.
    goto after
)
"%VENV_PY%" -m kidscraw login --cookie "sessionid=%sid%"
goto after

:doctor
echo.
"%VENV_PY%" -m kidscraw doctor --out 진단.txt
echo.
echo   진단.txt 에도 저장했습니다.
choice /c YN /n /m "   메모장으로 열까요? (Y/N) "
if !errorlevel! equ 1 notepad 진단.txt
goto after

:syncfull
echo.
echo   첫 알림장까지 전부 받습니다. 양이 많으면 오래 걸립니다.
echo   중간에 끊겨도 다시 실행하면 이어받으니 안심하세요.
echo.
"%VENV_PY%" -m kidscraw sync --full
goto after

:sync
echo.
"%VENV_PY%" -m kidscraw sync
goto after

:book
echo.
"%VENV_PY%" -m kidscraw book --open
goto after

:pdf
echo.
"%VENV_PY%" -m kidscraw pdf --out 우리아이_알림장.pdf
goto after

:stats
echo.
"%VENV_PY%" -m kidscraw stats
goto after

:config
notepad config.toml
goto menu

:update
echo.
where git >nul 2>nul
if errorlevel 1 (
    echo   git 이 없어서 업데이트할 수 없습니다.
    goto after
)
git pull
"%VENV_PY%" -m pip install -e ".[pdf]" --quiet
echo   최신 버전으로 맞췄습니다.
goto after

:after
echo.
pause
cls
goto menu

:end
endlocal
