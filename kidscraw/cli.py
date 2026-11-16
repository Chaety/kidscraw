"""kidscraw 명령줄 인터페이스."""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import sys
import webbrowser
from pathlib import Path

from kidscraw import __version__
from kidscraw.client import AuthError, KidsnoteClient, KidsnoteError, NetworkError
from kidscraw.config import Config, ConfigError, load_config
from kidscraw.storage import Storage

log = logging.getLogger("kidscraw")


# ----------------------------------------------------------------------
# 공통 헬퍼
# ----------------------------------------------------------------------


SOCIAL_LOGIN_HELP = """
카카오·네이버 계정으로 키즈노트를 쓰신다면 아이디/비밀번호 로그인이 안 됩니다.
브라우저에서 이미 로그인한 세션을 빌려 오세요:

  1. 크롬에서 https://www.kidsnote.com 에 로그인
  2. F12 → Application 탭 → 왼쪽 Cookies → https://www.kidsnote.com
  3. sessionid 의 Value 를 복사
  4. kidscraw login --cookie "sessionid=붙여넣기"
"""


def make_client(
    cfg: Config,
    *,
    login: bool = True,
    force_login: bool = False,
    cookie: str | None = None,
) -> KidsnoteClient:
    """저장된 세션 → 쿠키 → 아이디/비밀번호 순으로 인증을 시도한다."""
    client = KidsnoteClient(timezone=cfg.timezone, delay=cfg.delay)

    if cookie:
        client.login_with_cookies(cookie)
        client.save_session(cfg.session_path)
        print("브라우저 세션을 이어받았습니다. 세션을 저장했습니다.")
        return client

    if not force_login and client.load_session(cfg.session_path):
        if client.is_authenticated():
            return client
        print("저장된 세션이 만료되어 다시 로그인합니다.")
        client = KidsnoteClient(timezone=cfg.timezone, delay=cfg.delay)

    if not login:
        raise AuthError("로그인이 필요합니다. `kidscraw login` 을 먼저 실행하세요.")

    username, password = cfg.require_credentials()
    try:
        client.login(username, password, role=cfg.role)
    except NetworkError:
        raise  # 연결 문제에 로그인 방식 안내를 덧붙이면 원인을 가린다
    except (AuthError, KidsnoteError) as exc:
        raise type(exc)(f"{exc}\n{SOCIAL_LOGIN_HELP}") from exc
    client.save_session(cfg.session_path)
    print("로그인 성공. 세션을 저장했습니다.")
    return client


def open_store(cfg: Config) -> Storage:
    cfg.ensure_dirs()
    return Storage(cfg.db_path, cfg.media_dir)


def parse_kinds(value: str | None, cfg: Config) -> list[str]:
    if not value:
        return list(cfg.kinds)
    return [item.strip() for item in value.split(",") if item.strip()]


def human_bytes(n: int) -> str:
    step = 1024.0
    for unit in ("B", "KB", "MB", "GB"):
        if n < step:
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= step
    return f"{n:.1f}TB"


# ----------------------------------------------------------------------
# 명령들
# ----------------------------------------------------------------------


def cmd_init(args: argparse.Namespace, cfg: Config) -> int:
    target = Path(args.path or "config.toml")
    if target.exists() and not args.force:
        print(f"{target} 이 이미 있습니다. 덮어쓰려면 --force")
        return 1
    here = Path(__file__).resolve().parent
    for candidate in (here / "assets" / "config.example.toml", here.parent / "config.example.toml"):
        if candidate.is_file():
            sample = candidate
            break
    else:
        print("config.example.toml 을 찾을 수 없습니다.")
        return 1
    shutil.copyfile(sample, target)
    try:
        target.chmod(0o600)
    except OSError:
        pass
    print(f"{target} 을 만들었습니다. 아이디/비밀번호를 채운 뒤 `kidscraw login` 을 실행하세요.")
    return 0


def cmd_login(args: argparse.Namespace, cfg: Config) -> int:
    cfg.ensure_dirs()
    cookie = args.cookie
    if cookie == "-":  # 파이프로 넘길 때: echo "sessionid=..." | kidscraw login --cookie -
        cookie = sys.stdin.read()
    client = make_client(cfg, force_login=True, cookie=cookie)
    children = client.children()
    if not children:
        print("로그인은 됐지만 연결된 아이가 없습니다.")
        return 1
    print(f"연결된 아이 {len(children)}명:")
    for raw in children:
        print(f"  · {raw.get('name', '?')}  (id={raw.get('id')})")
    return 0


def cmd_children(args: argparse.Namespace, cfg: Config) -> int:
    with open_store(cfg) as store:
        if args.remote:
            client = make_client(cfg)
            from kidscraw.sync import sync_children

            sync_children(client, store)
        children = store.get_children()
        if not children:
            print("아직 아이 정보가 없습니다. `kidscraw children --remote` 또는 `kidscraw sync` 를 실행하세요.")
            return 1
        for child in children:
            extras = " · ".join(filter(None, [child.center_name, child.class_name]))
            print(f"{child.id}\t{child.name}\t{extras}")
    return 0


def cmd_sync(args: argparse.Namespace, cfg: Config) -> int:
    from kidscraw.sync import run_sync

    kinds = parse_kinds(args.kinds, cfg)
    children = [args.child] if args.child else list(cfg.children)

    with open_store(cfg) as store:
        client = make_client(cfg)
        result = run_sync(
            client,
            store,
            kinds=kinds,
            children=children,
            page_size=cfg.page_size,
            full=args.full,
            since=args.since,
            skip_media=args.no_media,
        )

    print("\n─ 수집 결과 ─────────────────────────────")
    if result.oldest_date:
        span = f"{result.oldest_date} ~ {result.newest_date}"
        done = "첫 글까지 받았습니다" if result.reached_beginning else "아직 더 남았을 수 있습니다"
        print(f"  기간       {span}  ({done})")
    print(f"  새 글      {result.new_entries}")
    print(f"  수정 반영  {result.updated_entries}")
    print(f"  그대로     {result.seen_entries}")
    print(f"  사진 저장  {result.media_done} (중복 건너뜀 {result.media_skipped})")
    if result.media_failed:
        print(f"  사진 실패  {result.media_failed}  → 다시 `kidscraw sync` 하면 재시도합니다")
    if result.errors:
        print("  경고:")
        for message in result.errors:
            print(f"    - {message}")
    if not args.full and not result.reached_beginning:
        print("\n  과거 글까지 전부 받으려면: kidscraw sync --full")
    return 0


def cmd_book(args: argparse.Namespace, cfg: Config) -> int:
    from kidscraw.book import build_book, list_periods, period_bounds

    if getattr(args, "split", None):
        return _build_split_books(args, cfg, build_book, list_periods, period_bounds)

    out_dir = Path(args.out) if args.out else cfg.book_dir
    with open_store(cfg) as store:
        result = build_book(
            store,
            out_dir,
            child_id=args.child,
            kinds=parse_kinds(args.kinds, cfg),
            since=args.since,
            until=args.until,
            photos_per_page=args.photos_per_page or cfg.photos_per_page,
            title=args.title or cfg.book_title,
            child_name=cfg.child_name,
            center_name=cfg.center_name,
            videos=cfg.book_videos,
            theme=cfg.book_theme,
            report=print,
            grades=getattr(args, "grade", "") or cfg.photo_grade,
            best_only=getattr(args, "best", False) or cfg.best_only,
            subject_only=getattr(args, "only_child", False) or cfg.only_child,
        )

    print(f"책을 만들었습니다: {result.output}")
    videos = f" · 동영상 {result.videos}개" if result.videos else ""
    print(f"  글 {result.entries}편 · 사진 {result.photos}장{videos} · 총 {result.pages}쪽")
    if result.left_out:
        print(f"  등급에 따라 뺀 사진 {result.left_out}장")
    if result.duplicates:
        print(f"  같은 글이 두 번 있어 한 번만 실은 것 {result.duplicates}편")
    if result.dropped_chars:
        top = ", ".join(
            f"U+{ord(ch):04X} ×{count}" for ch, count in result.dropped_chars.most_common(6)
        )
        total = sum(result.dropped_chars.values())
        print(f"  어떤 글꼴로도 그릴 수 없는 글자 {total}개를 뺐습니다 ({top})")
    if result.missing_media:
        print(f"  아직 못 받은 사진 {result.missing_media}장 → `kidscraw sync` 로 마저 받으세요")
    if args.open:
        webbrowser.open(result.output.resolve().as_uri())
    return 0


def _build_split_books(args, cfg: Config, build_book, list_periods, period_bounds) -> int:
    """기간별로 책을 따로 만든다."""
    base = Path(args.out) if args.out else cfg.book_dir
    kinds = parse_kinds(args.kinds, cfg)

    with open_store(cfg) as store:
        periods = list_periods(store, args.split, child_id=args.child, kinds=kinds)
        if not periods:
            print("나눌 기록이 없습니다.")
            return 1

        print(f"{len(periods)}개 묶음으로 나눕니다 ({args.split})")
        made = []
        for period in periods:
            since, until = period_bounds(period["key"], args.split)
            out_dir = base / period["key"]
            result = build_book(
                store,
                out_dir,
                child_id=args.child,
                kinds=kinds,
                since=max(since, args.since) if args.since else since,
                until=min(until, args.until) if args.until else until,
                photos_per_page=args.photos_per_page or cfg.photos_per_page,
                title=args.title or f"{period['label']}",
                child_name=cfg.child_name,
                center_name=cfg.center_name,
                videos=cfg.book_videos,
                theme=cfg.book_theme,
                report=print,
                grades=getattr(args, "grade", "") or cfg.photo_grade,
                best_only=getattr(args, "best", False) or cfg.best_only,
                subject_only=getattr(args, "only_child", False) or cfg.only_child,
            )
            made.append((period, result))
            print(f"  · {period['label']:<14} 글 {result.entries}편 · {result.pages}쪽  → {out_dir}")

    _write_period_index(base, made)
    print(f"\n전체 목차: {base / 'index.html'}")
    if args.open:
        webbrowser.open((base / "index.html").resolve().as_uri())
    return 0


def _write_period_index(base: Path, made: list) -> None:
    """묶음들을 한눈에 보고 골라 들어가는 표지 페이지."""
    cards = "\n".join(
        f'<a class="card" href="{period["key"]}/index.html">'
        f'<span class="label">{period["label"]}</span>'
        f'<span class="meta">글 {result.entries}편 · 사진 {result.photos}장 · {result.pages}쪽</span>'
        f'<span class="span">{period["first"]} ~ {period["last"]}</span></a>'
        for period, result in made
    )
    (base / "index.html").write_text(
        PERIOD_INDEX_TEMPLATE.replace("__CARDS__", cards), encoding="utf-8"
    )


PERIOD_INDEX_TEMPLATE = """<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>알림장 포토북</title>
<style>
  :root { --page:#5c6478; --rose:#c9a49c; --cream:#f3ece4; }
  body { margin:0; padding:40px 24px; background:#2a2724; color:var(--cream);
         font-family:"Pretendard","Apple SD Gothic Neo","Malgun Gothic",system-ui,sans-serif; }
  h1 { font-size:22px; font-weight:600; margin:0 0 24px; text-align:center; letter-spacing:.02em; }
  .grid { display:grid; gap:14px; max-width:900px; margin:0 auto;
          grid-template-columns:repeat(auto-fill,minmax(240px,1fr)); }
  .card { display:flex; flex-direction:column; gap:6px; padding:20px;
          background:var(--page); border-radius:6px; text-decoration:none; color:inherit;
          transition:transform .15s ease, box-shadow .15s ease; }
  .card:hover { transform:translateY(-2px); box-shadow:0 8px 20px rgba(0,0,0,.35); }
  .label { font-size:19px; font-weight:600; }
  .meta { font-size:12.5px; opacity:.8; }
  .span { font-size:11.5px; color:var(--rose); font-variant-numeric:tabular-nums; }
</style></head>
<body><h1>알림장 포토북</h1><div class="grid">
__CARDS__
</div></body></html>
"""


def cmd_pdf(args: argparse.Namespace, cfg: Config) -> int:
    from kidscraw.pdf import PdfError, build_pdf

    if getattr(args, "split", None):
        return _build_split_pdfs(args, cfg)

    out_path = Path(args.out) if args.out else cfg.data_dir / "kidscraw.pdf"
    with open_store(cfg) as store:
        try:
            result = build_pdf(
                store,
                out_path,
                child_id=args.child,
                kinds=parse_kinds(args.kinds, cfg),
                since=args.since,
                until=args.until,
                photos_per_page=args.photos_per_page or cfg.photos_per_page,
                title=args.title or cfg.book_title,
                font_path=args.font,
                page_size=args.page_size,
                child_name=cfg.child_name,
                center_name=cfg.center_name,
                theme=cfg.book_theme,
                grades=getattr(args, "grade", "") or cfg.photo_grade,
                best_only=getattr(args, "best", False) or cfg.best_only,
                subject_only=getattr(args, "only_child", False) or cfg.only_child,
            )
        except PdfError as exc:
            print(f"오류: {exc}", file=sys.stderr)
            return 1

    print(f"PDF를 만들었습니다: {result.output}")
    print(f"  글 {result.entries}편 · 사진 {result.photos}장 · {result.pages}쪽")
    return 0


def _build_split_pdfs(args, cfg: Config) -> int:
    """기간별로 PDF 를 따로 만든다.

    브라우저 인쇄로는 한 쪽씩밖에 안 나오는 경우가 있어서, 학기별 책도
    여기서 통째로 PDF 로 뽑을 수 있게 한다.
    """
    from kidscraw.book import list_periods, period_bounds
    from kidscraw.pdf import PdfError, build_pdf

    base = Path(args.out) if args.out else cfg.data_dir / "pdf"
    if base.suffix.lower() == ".pdf":       # 파일 이름을 줬으면 그 폴더에 모은다
        base = base.parent / base.stem
    base.mkdir(parents=True, exist_ok=True)
    kinds = parse_kinds(args.kinds, cfg)

    with open_store(cfg) as store:
        periods = list_periods(store, args.split, child_id=args.child, kinds=kinds)
        if not periods:
            print("나눌 기록이 없습니다.")
            return 1

        print(f"{len(periods)}개 묶음으로 나눕니다 ({args.split})")
        failed = 0
        for period in periods:
            since, until = period_bounds(period["key"], args.split)
            out_path = base / f"{_safe_name(period['label'])}.pdf"
            try:
                result = build_pdf(
                    store,
                    out_path,
                    child_id=args.child,
                    kinds=kinds,
                    since=max(since, args.since) if args.since else since,
                    until=min(until, args.until) if args.until else until,
                    photos_per_page=args.photos_per_page or cfg.photos_per_page,
                    title=args.title or period["label"],
                    font_path=args.font,
                    page_size=args.page_size,
                    child_name=cfg.child_name,
                    center_name=cfg.center_name,
                    theme=cfg.book_theme,
                    grades=getattr(args, "grade", "") or cfg.photo_grade,
                    best_only=getattr(args, "best", False) or cfg.best_only,
                    subject_only=getattr(args, "only_child", False) or cfg.only_child,
                )
            except PdfError as exc:
                failed += 1
                print(f"  · {period['label']:<14} 실패: {exc}")
                continue
            print(
                f"  · {period['label']:<14} 글 {result.entries}편 · "
                f"{result.pages}쪽  → {out_path.name}"
            )

    print(f"\nPDF 폴더: {base}")
    return 1 if failed else 0


def _safe_name(label: str) -> str:
    """파일 이름에 못 쓰는 글자를 뺀다."""
    out = "".join("_" if ch in '\\/:*?"<>|' else ch for ch in label)
    return out.strip().replace(" ", "_") or "book"


def cmd_grade(args: argparse.Namespace, cfg: Config) -> int:
    """사진에 등급을 매긴다 (비슷한 사진 묶고, 잘 나온 것 고르기)."""
    from kidscraw.grading import find_people, grade_library, write_report

    with open_store(cfg) as store:
        if args.people:
            if _find_our_child(store, cfg, args) != 0:
                return 1

        result = grade_library(
            store,
            child_id=args.child,
            force=args.force,
            threshold=args.similarity,
        )

        if not result.photos and not result.skipped:
            print("등급을 매길 사진이 없습니다. 먼저 `kidscraw sync` 로 사진을 받으세요.")
            return 1

        counts = result.counts
        print()
        print(f"사진 {result.photos}장에 등급을 매겼습니다.")
        if result.skipped:
            print(f"  이미 매겨 둔 {result.skipped}장은 건너뛰었습니다 (--force 로 다시)")
        print(
            f"  A급 {counts.get('A', 0)}장 · B급 {counts.get('B', 0)}장 · "
            f"C급 {counts.get('C', 0)}장"
        )
        print(f"  비슷한 사진 묶음 {result.groups}개 · 대표가 아닌 사진 {result.duplicates}장")
        if result.unreadable:
            print(f"  열지 못한 사진 {result.unreadable}장")

        if result.subject is not None:
            print(
                f"  우리 아이가 나온 사진 {result.with_subject}장 "
                f"(사람 번호 {result.subject})"
            )
        elif result.with_faces:
            print(f"  얼굴이 보이는 사진 {result.with_faces}장")

        out_path = Path(args.out) if args.out else cfg.data_dir / "사진등급.html"
        shown = write_report(store, out_path)

    print()
    print(f"확인용 표: {out_path}  (묶음 {shown}개)")
    print("책에 A급만 싣기:  kidscraw book --grade a")
    print("묶음마다 한 장만:  kidscraw book --best")
    if args.open:
        webbrowser.open(out_path.resolve().as_uri())
    return 0


def _find_our_child(store, cfg: Config, args) -> int:
    """얼굴을 알아보고 '우리 아이'를 정한다. 모델이 없으면 내려받는다."""
    from kidscraw.faces import (
        FaceEngine,
        FaceError,
        download_models,
        install_opencv,
        models_ready,
        opencv_available,
    )
    from kidscraw.grading import find_people

    # 없는 걸 먼저 챙긴다. 40MB 받고 사진 수천 장을 훑은 뒤에
    # "opencv 가 없습니다" 라고 하면 그 시간이 통째로 헛수고가 된다.
    if not opencv_available() and not install_opencv():
        print(
            "\n얼굴 알아보기에는 opencv 가 필요합니다.\n"
            "  명령 창에서 직접 설치해 보세요:\n"
            "    pip install opencv-python-headless",
            file=sys.stderr,
        )
        return 1

    model_dir = cfg.data_dir / "models"
    if not models_ready(model_dir):
        print("얼굴을 알아보려면 모델 파일이 필요합니다 (처음 한 번, 약 40MB).")
        print(f"  저장 위치: {model_dir}")
        try:
            download_models(model_dir)
        except FaceError as exc:
            print(f"\n{exc}", file=sys.stderr)
            return 1

    engine = FaceEngine(model_dir)
    if not engine.available:
        print("얼굴 모델을 열지 못했습니다. 모델 파일을 지우고 다시 시도해 보세요:")
        print(f"  {model_dir}")
        return 1

    try:
        people = find_people(
            store, engine=engine, child_id=args.child, force=args.force,
            who=args.who,
        )
    except FaceError as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1

    if people.subject < 0:
        print("얼굴을 찾지 못해 우리 아이를 정하지 못했습니다.")
        return 0

    print()
    print(f"얼굴 {people.faces}개 · 서로 다른 사람 {people.people}명")
    print(
        f"  우리 아이 = {people.subject}번 "
        f"({people.subject_days}일 · 사진 {people.subject_photos}장에 등장)"
    )
    print("  다른 사람이면:  kidscraw grade --people --who <번호>  (표에서 번호 확인)")
    return 0


def cmd_serve(args: argparse.Namespace, cfg: Config) -> int:
    import functools
    import http.server
    import socketserver

    root = cfg.data_dir
    index = cfg.book_dir / "index.html"
    if not index.is_file():
        print("책이 아직 없습니다. `kidscraw book` 을 먼저 실행하세요.")
        return 1

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    with socketserver.TCPServer(("127.0.0.1", args.port), handler) as httpd:
        url = f"http://127.0.0.1:{args.port}/{cfg.book_dir.name}/"
        print(f"{url} 에서 열립니다. 종료는 Ctrl+C")
        if args.open:
            webbrowser.open(url)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n종료했습니다.")
    return 0


def cmd_stats(args: argparse.Namespace, cfg: Config) -> int:
    with open_store(cfg) as store:
        stats = store.stats()
        print(f"데이터 폴더: {cfg.data_dir}")
        print(f"아이: {stats['children']}명")
        for kind, info in sorted(stats["entries"].items()):
            span = f"{info['first']} ~ {info['last']}" if info["first"] else "-"
            print(f"  {kind:<8} {info['count']:>5}편   {span}")
        for status, info in sorted(stats["media"].items()):
            print(f"  사진({status})  {info['count']:>5}개  {human_bytes(info['bytes'] or 0)}")
        for child in store.get_children():
            for kind in ("reports", "albums"):
                state = store.get_sync_state(child.id, kind)
                if state:
                    done = "처음까지 받음" if state["complete"] else "일부만 받음"
                    print(f"  [{child.name}/{kind}] {done}, 마지막 실행 {state['last_run']}")
    return 0


def cmd_probe(args: argparse.Namespace, cfg: Config) -> int:
    """서버가 실제로 주는 원본 JSON을 눈으로 확인한다 (필드명 검증용)."""
    client = make_client(cfg)
    if args.what == "me":
        print(json.dumps(client.me(), ensure_ascii=False, indent=2)[: args.chars])
        return 0

    children = client.children()
    if not children:
        print("아이가 없습니다.")
        return 1
    child_id = args.child or str(children[0].get("id"))
    for index, raw in enumerate(client.iter_entries(child_id, args.what, page_size=5)):
        print(json.dumps(raw, ensure_ascii=False, indent=2)[: args.chars])
        if index + 1 >= args.count:
            break
    return 0


def cmd_doctor(args: argparse.Namespace, cfg: Config) -> int:
    """계정을 처음 붙일 때 무엇이 되고 무엇이 안 되는지 한 번에 확인한다."""
    from kidscraw.doctor import format_report, run_doctor

    cfg.ensure_dirs()
    client = make_client(cfg)
    diag = run_doctor(
        client,
        kinds=parse_kinds(args.kinds, cfg),
        samples=args.samples,
        show_values=args.show_values,
    )
    report = format_report(diag)
    print(report)

    if args.out:
        out = Path(args.out)
        out.write_text(report, encoding="utf-8")
        print(f"\n진단 결과를 {out} 에 저장했습니다.")
        if not args.show_values:
            print("아이 이름과 본문 내용은 가려져 있으니 그대로 공유하셔도 됩니다.")

    return 1 if diag.problems else 0


def cmd_menu(args: argparse.Namespace, cfg: Config) -> int:
    """번호를 골라 쓰는 대화형 메뉴 (윈도우 실행기가 이걸 띄운다)."""
    from kidscraw.menu import run_menu

    return run_menu(cfg)


def cmd_reparse(args: argparse.Namespace, cfg: Config) -> int:
    """저장된 원본 JSON으로 본문/첨부를 다시 파싱한다 (재크롤링 없이)."""
    from kidscraw.models import normalize_entry

    with open_store(cfg) as store:
        rows = store.conn.execute("SELECT uid, kind, child_id, raw FROM entries").fetchall()
        changed = 0
        for row in rows:
            try:
                raw = json.loads(row["raw"] or "{}")
            except ValueError:
                continue
            if not raw:
                continue
            entry = normalize_entry(row["kind"], row["child_id"], raw)
            if store.upsert_entry(entry):
                changed += 1
        store.conn.commit()

        fixed = repair_media_dimensions(store)

    print(f"{len(rows)}편 중 {changed}편을 다시 파싱했습니다.")
    if fixed:
        print(f"사진 {fixed}장의 가로·세로를 바로잡았습니다 (EXIF 회전 반영).")
    print("사진이 새로 발견됐다면 `kidscraw sync --no-media` 없이 한 번 더 sync 하세요.")
    return 0


def repair_media_dimensions(store: Storage) -> int:
    """저장된 사진의 가로·세로를 다시 재서 고친다.

    예전 버전은 EXIF 회전을 무시하고 원시 픽셀 크기를 기록해서, 세로 사진이
    가로로 적혀 있었다. 파일은 멀쩡하므로 다시 재기만 하면 된다.
    """
    from kidscraw.storage import image_size

    rows = store.conn.execute(
        "SELECT entry_uid, idx, path, width, height FROM media "
        "WHERE status = 'done' AND path IS NOT NULL AND media_type = 'image'"
    ).fetchall()

    fixed = 0
    for row in rows:
        path = store.media_dir / row["path"]
        if not path.is_file():
            continue
        width, height = image_size(path)
        if width is None or (width == row["width"] and height == row["height"]):
            continue
        store.conn.execute(
            "UPDATE media SET width = ?, height = ? WHERE entry_uid = ? AND idx = ?",
            (width, height, row["entry_uid"], row["idx"]),
        )
        fixed += 1
    store.conn.commit()
    return fixed


# ----------------------------------------------------------------------
# 파서
# ----------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kidscraw",
        description="키즈노트 알림장/앨범을 내 PC에 모아 책처럼 넘겨봅니다.",
    )
    parser.add_argument("--version", action="version", version=f"kidscraw {__version__}")
    parser.add_argument("-c", "--config", help="설정 파일 경로 (기본: ./config.toml)")
    parser.add_argument("--data-dir", help="데이터 폴더 (설정 파일보다 우선)")
    parser.add_argument("-v", "--verbose", action="store_true", help="자세한 로그")

    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="설정 파일 만들기")
    p.add_argument("path", nargs="?", help="만들 경로 (기본: ./config.toml)")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("login", help="로그인하고 세션 저장")
    p.add_argument(
        "--cookie",
        help='카카오·네이버 로그인 계정용. 브라우저에서 복사한 "sessionid=..." '
        "(- 를 주면 표준입력에서 읽습니다)",
    )
    p.set_defaults(func=cmd_login)

    p = sub.add_parser("children", help="아이 목록 보기")
    p.add_argument("--remote", action="store_true", help="서버에서 새로 받아오기")
    p.set_defaults(func=cmd_children)

    p = sub.add_parser("sync", help="알림장/앨범/사진 수집")
    p.add_argument("--full", action="store_true", help="첫 글까지 전부 (기본은 새 글만)")
    p.add_argument("--child", help="특정 아이 ID만")
    p.add_argument("--kinds", help="reports,albums 처럼 지정")
    p.add_argument("--since", help="이 날짜 이후만 (YYYY-MM-DD)")
    p.add_argument("--no-media", action="store_true", help="사진은 받지 않고 글만")
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("book", help="책 뷰어(HTML) 만들기")
    p.add_argument("--out", help="출력 폴더 (기본: <데이터폴더>/book)")
    p.add_argument("--child", help="특정 아이 ID만")
    p.add_argument("--kinds", help="reports,albums")
    p.add_argument("--since", help="YYYY-MM-DD")
    p.add_argument("--until", help="YYYY-MM-DD")
    p.add_argument("--photos-per-page", type=int, help="한 쪽에 넣을 사진 수")
    p.add_argument("--title", help="책 제목")
    p.add_argument(
        "--split",
        choices=["year", "semester", "month"],
        help="기간별로 나눠 여러 권으로 (연도/학기/월)",
    )
    p.add_argument(
        "--grade",
        choices=["all", "a", "ab"],
        help="어떤 등급의 사진을 실을지 (기본: 전부). 먼저 `kidscraw grade` 를 실행하세요",
    )
    p.add_argument(
        "--best", action="store_true", help="비슷한 사진 묶음마다 가장 잘 나온 한 장만"
    )
    p.add_argument(
        "--only-child",
        action="store_true",
        help="우리 아이가 나온 사진만 (먼저 `kidscraw grade --people`)",
    )
    p.add_argument("--open", action="store_true", help="만든 뒤 브라우저로 열기")
    p.set_defaults(func=cmd_book)

    p = sub.add_parser("pdf", help="인쇄용 PDF 만들기")
    p.add_argument("--out", help="출력 파일 (기본: <데이터폴더>/kidscraw.pdf)")
    p.add_argument("--child", help="특정 아이 ID만")
    p.add_argument("--kinds", help="reports,albums")
    p.add_argument("--since", help="YYYY-MM-DD")
    p.add_argument("--until", help="YYYY-MM-DD")
    p.add_argument("--photos-per-page", type=int)
    p.add_argument("--title", help="책 제목")
    p.add_argument("--font", help="한글 TTF 폰트 경로")
    p.add_argument("--page-size", default="A4", choices=["A4", "LETTER"])
    p.add_argument(
        "--split",
        choices=["year", "semester", "month"],
        help="기간별로 나눠 여러 권으로 (연도/학기/월)",
    )
    p.add_argument(
        "--grade",
        choices=["all", "a", "ab"],
        help="어떤 등급의 사진을 실을지 (기본: 전부). 먼저 `kidscraw grade` 를 실행하세요",
    )
    p.add_argument(
        "--best", action="store_true", help="비슷한 사진 묶음마다 가장 잘 나온 한 장만"
    )
    p.add_argument(
        "--only-child",
        action="store_true",
        help="우리 아이가 나온 사진만 (먼저 `kidscraw grade --people`)",
    )
    p.set_defaults(func=cmd_pdf)

    p = sub.add_parser(
        "grade", help="사진 등급 매기기 (비슷한 사진 묶고 잘 나온 것 고르기)"
    )
    p.add_argument("--child", help="특정 아이 ID만")
    p.add_argument("--force", action="store_true", help="이미 매긴 것도 다시 매기기")
    p.add_argument(
        "--similarity",
        type=int,
        default=12,
        help="얼마나 닮아야 같은 장면으로 볼지 0~64 (작을수록 엄격, 기본 12)",
    )
    p.add_argument("--out", help="확인용 표를 저장할 파일 (기본: <데이터폴더>/사진등급.html)")
    p.add_argument(
        "--people",
        action="store_true",
        help="얼굴을 알아봐서 '우리 아이가 잘 나온 사진'을 고른다 "
        "(처음 한 번 모델 약 40MB 내려받음)",
    )
    p.add_argument(
        "--who", type=int, help="우리 아이의 사람 번호를 직접 지정 (표에서 확인)"
    )
    p.add_argument("--open", action="store_true", help="만든 뒤 브라우저로 열기")
    p.set_defaults(func=cmd_grade)

    p = sub.add_parser("serve", help="책을 로컬 웹서버로 열기")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--open", action="store_true")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("stats", help="지금까지 모은 현황")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("probe", help="서버 원본 JSON 확인 (필드 검증용)")
    p.add_argument("what", nargs="?", default="reports", choices=["me", "reports", "albums", "notices"])
    p.add_argument("--child", help="아이 ID")
    p.add_argument("--count", type=int, default=1, help="출력할 개수")
    p.add_argument("--chars", type=int, default=4000, help="항목당 최대 글자 수")
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("doctor", help="계정 연결 진단 (처음 붙일 때 여기부터)")
    p.add_argument("--kinds", help="reports,albums")
    p.add_argument("--samples", type=int, default=2, help="종류별로 살펴볼 글 수")
    p.add_argument(
        "--show-values",
        action="store_true",
        help="값까지 그대로 출력 (개인정보 포함 — 공유하지 마세요)",
    )
    p.add_argument("--out", help="진단 결과를 파일로 저장")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("menu", help="번호를 골라 쓰는 대화형 메뉴")
    p.set_defaults(func=cmd_menu)

    p = sub.add_parser("reparse", help="저장된 원본 JSON으로 다시 파싱")
    p.set_defaults(func=cmd_reparse)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )

    try:
        cfg = load_config(args.config, data_dir=args.data_dir)
    except ConfigError as exc:
        print(f"설정 오류: {exc}", file=sys.stderr)
        return 2

    try:
        return args.func(args, cfg)
    except NetworkError as exc:
        print(f"연결 오류: {exc}", file=sys.stderr)
        return 4
    except AuthError as exc:
        print(f"인증 오류: {exc}", file=sys.stderr)
        return 3
    except (KidsnoteError, ConfigError) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n중단했습니다. 다시 실행하면 이어서 받습니다.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
