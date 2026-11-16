/* kidscraw — 알림장 책 뷰어 (의존성 없음, file:// 로 열어도 동작) */
(function () {
  "use strict";

  var DATA = JSON.parse(document.getElementById("kidscraw-data").textContent);
  var pages = DATA.pages || [];
  var toc = DATA.toc || [];
  var themes = Object.keys(DATA.themes || { linen: "리넨" });

  var $ = function (id) { return document.getElementById(id); };
  var bookEl = $("book");
  var stageEl = $("stage");
  var prevBtn = $("btn-prev");
  var nextBtn = $("btn-next");
  var slider = $("slider");
  var pagenoEl = $("pageno");
  var whereEl = $("where");
  var tocEl = $("toc");
  var tocBody = $("toc-body");
  var searchInput = $("search-input");
  var lightbox = $("lightbox");
  var lightboxImg = $("lightbox-img");
  var lightboxCaption = $("lightbox-caption");
  var overviewEl = $("overview");
  var overviewGrid = $("overview-grid");
  var readerEl = $("reader");
  var readerBody = $("reader-body");
  var toastEl = $("toast");

  var current = 0;
  var query = "";
  var narrow = window.matchMedia("(max-width: 820px)");

  // ---------------------------------------------------------------- 유틸

  function esc(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function highlight(text) {
    var safe = esc(text);
    if (!query) return safe;
    var pattern = esc(query).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    return safe.replace(new RegExp(pattern, "gi"), function (hit) {
      return "<mark>" + hit + "</mark>";
    });
  }

  /* 글을 문단(<p>)으로. 빈 줄로 나뉜 곳이 문단 경계다 */
  function paragraphs(text) {
    var parts = String(text || "").split(/\n\s*\n+/);
    return parts
      .filter(function (part) { return part.trim(); })
      .map(function (part) { return "<p>" + highlight(part.replace(/^\n+|\n+$/g, "")) + "</p>"; })
      .join("");
  }

  function pct(value) {
    return (value * 100).toFixed(3) + "%";
  }

  function boxStyle(box) {
    if (!box) return "";
    return "left:" + pct(box.x) + ";top:" + pct(box.y) +
      ";width:" + pct(box.w) + ";height:" + pct(box.h);
  }

  function clamp(index) {
    return Math.max(0, Math.min(index, pages.length - 1));
  }

  function store(key, value) {
    try {
      if (value === undefined) return localStorage.getItem(key);
      localStorage.setItem(key, value);
    } catch (e) {}
    return null;
  }

  var toastTimer = null;
  function toast(message, ms) {
    toastEl.textContent = message;
    toastEl.hidden = false;
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () { toastEl.hidden = true; }, ms || 1400);
  }

  // ---------------------------------------------------------------- 사진 목록 (크게 보기용)

  var gallery = [];
  var gallerySpot = {};      // src → 몇 번째 사진 (표지·속표지 사진도 같은 자리를 가리킨다)
  pages.forEach(function (page) {
    (page.tiles || []).forEach(function (tile) {
      var image = tile.image;
      if (page.type !== "spread" || image.video || gallerySpot[image.src] != null) return;
      gallerySpot[image.src] = gallery.length;
      gallery.push({ src: image.src, date: page.dateLabel || "", page: page.n });
    });
  });

  // ---------------------------------------------------------------- 렌더링

  function pageHead(page) {
    return (
      '<div class="page-head">' +
      '<span class="page-date">' + esc(page.dateLabel || "") + "</span>" +
      '<span class="page-kind">' +
      esc(page.continued ? "이어서" : page.kindLabel || "") + "</span>" +
      '<span class="page-class">' + esc(page.className || "") + "</span>" +
      "</div>"
    );
  }

  function pageFoot(page) {
    var left = esc(page.byline || "");
    var right = page.n != null ? page.n + 1 : "";
    return (
      '<div class="page-foot"><span>' + left + "</span><span>" + right + "</span></div>"
    );
  }

  function renderDetails(details) {
    var keys = Object.keys(details || {});
    if (!keys.length) return "";
    return (
      '<div class="details">' +
      keys
        .map(function (key) {
          return "<span><b>" + esc(key) + "</b>" + esc(details[key]) + "</span>";
        })
        .join("") +
      "</div>"
    );
  }

  function renderTiles(page, mini) {
    var html = "";
    var tiles = page.tiles || [];
    for (var i = 0; i < tiles.length; i += 1) {
      var image = tiles[i].image;
      var style = 'style="' + boxStyle(tiles[i].box) + '"';
      if (image.video) {
        html += mini
          ? '<figure class="tile photo video" ' + style + '><video preload="none" muted></video>' +
            '<span class="play" aria-hidden="true"></span></figure>'
          : '<figure class="tile photo video" ' + style + '>' +
            '<video preload="metadata" controls playsinline src="' + esc(image.src) + '"></video>' +
            '<span class="play" aria-hidden="true"></span></figure>';
      } else {
        var src = mini && image.thumb ? image.thumb : image.src;
        html +=
          '<figure class="tile photo" ' + style + ' data-g="' +
          (gallerySpot[image.src] == null ? "" : gallerySpot[image.src]) + '">' +
          '<img loading="lazy" decoding="async" src="' + esc(src) + '" alt="' +
          esc(page.dateLabel || "사진") + '"></figure>';
      }
    }
    return html;
  }

  function renderBoard(page, mini) {
    var html = '<div class="board-wrap"><div class="board">' + renderTiles(page, mini);

    if (page.type === "cover") {
      html +=
        '<div class="title-block" style="' + boxStyle(page.textBox) + '">' +
        '<h2 class="cover-title">' + esc(page.title) + "</h2>" +
        '<div class="cover-rule"></div>' +
        '<div class="cover-sub">' + esc(page.subtitle || "") + "</div>" +
        (page.center ? '<div class="cover-center">' + esc(page.center) + "</div>" : "") +
        "</div>";
    } else if (page.type === "chapter") {
      html +=
        '<div class="title-block" style="' + boxStyle(page.textBox) + '">' +
        '<div class="chapter-year">' + esc(page.year) + "<small>년</small></div>" +
        '<div class="chapter-rule"></div>' +
        '<div class="chapter-stats">' + esc(page.stats || "") + "</div>" +
        "</div>";
    } else if (page.text != null && page.textBox) {
      var fromTop = page.textBox.y > 0.01 ? " from-top" : "";
      // 사진 없는 날의 짧은 글은 쪽 가운데에 조금 크게 — 빈 쪽처럼 보이지 않게
      var quote = !(page.tiles || []).length && !page.continued && (page.text || "").length < 320
        ? " quote" : "";
      html +=
        '<div class="tile note' + fromTop + quote + '" style="' + boxStyle(page.textBox) + '">' +
        (page.title && !page.continued ? '<h2 class="entry-title">' + highlight(page.title) + "</h2>" : "") +
        '<div class="entry-text">' + paragraphs(page.text) + "</div>" +
        renderDetails(page.details) +
        "</div>";
    }
    return html + "</div></div>";
  }

  function renderPage(page, mini) {
    var inner = page.type === "spread"
      ? pageHead(page) + renderBoard(page, mini) + pageFoot(page)
      : renderBoard(page, mini);
    return (
      '<section class="page ' + page.type + '" data-page="' + page.n + '">' +
      '<div class="page-inner">' + inner + "</div></section>"
    );
  }

  /* 글이 칸을 넘치면 스크롤을 만들지 말고 글자를 조금 줄인다.
     쪽을 나눌 때 이미 들어갈 만큼만 담아 두므로 여기서 줄어드는 일은 드물다.
     글꼴에 따라 한두 줄 모자랄 때를 위한 안전장치다. */
  function fitNotes(root) {
    var notes = root.querySelectorAll(".entry-text");
    for (var i = 0; i < notes.length; i += 1) {
      var el = notes[i];
      el.style.fontSize = "";
      var scale = 1;
      var guard = 0;
      while (el.scrollHeight > el.clientHeight + 1 && scale > 0.72 && guard < 30) {
        scale -= 0.03;
        el.style.fontSize = scale + "em";
        guard += 1;
      }
    }
  }

  function render(direction) {
    var page = pages[current];
    bookEl.className = "book";
    bookEl.innerHTML = page ? renderPage(page, false) : "";
    fitNotes(bookEl);

    if (direction) {
      var cls = direction > 0 ? "turn-next" : "turn-prev";
      bookEl.classList.add(cls);
      window.setTimeout(function () {
        bookEl.classList.remove(cls);
      }, 230);
    }

    prevBtn.disabled = current === 0;
    nextBtn.disabled = current >= pages.length - 1;
    slider.max = String(Math.max(0, pages.length - 1));
    slider.value = String(current);
    pagenoEl.textContent = pages.length ? (current + 1) + " / " + pages.length : "";
    whereEl.textContent = whereLabel(page);
    markActiveToc();
    preload(current + 1);
  }

  function whereLabel(page) {
    if (!page) return "";
    if (page.type === "cover") return "표지";
    if (page.type === "chapter") return page.year + "년";
    var date = page.date || "";
    return date.length >= 7 ? date.slice(0, 4) + "년 " + parseInt(date.slice(5, 7), 10) + "월" : "";
  }

  /* 다음 쪽 사진을 미리 받아 두면 넘길 때 빈 칸이 덜 보인다 */
  function preload(index) {
    var page = pages[index];
    if (!page) return;
    (page.tiles || []).forEach(function (tile) {
      if (tile.image.video) return;
      var img = new Image();
      img.decoding = "async";
      img.src = tile.image.src;
    });
  }

  function go(delta) {
    var next = clamp(current + delta);
    if (next === current) return;
    current = next;
    render(delta);
  }

  function goToPage(pageIndex) {
    var target = clamp(pageIndex);
    var delta = target > current ? 1 : -1;
    current = target;
    render(delta);
  }

  // ---------------------------------------------------------------- 목차

  function buildToc() {
    var items = query ? toc.filter(matchesQuery) : toc;

    if (!items.length) {
      tocBody.innerHTML = '<p class="toc-empty">' +
        (query ? "‘" + esc(query) + "’ 검색 결과가 없습니다." : "내용이 없습니다.") +
        "</p>";
      return;
    }

    var html = "";
    var year = null;
    var month = null;
    items.forEach(function (item) {
      if (item.year !== year) {
        year = item.year;
        month = null;
        html += '<div class="toc-year">' + esc(year || "날짜 미상") + "년</div>";
      }
      if (item.month !== month) {
        month = item.month;
        html += '<div class="toc-month">' + esc(DATA.monthLabels[parseInt(month, 10)] || "") + "</div>";
      }
      var count = photoCount(item);
      html +=
        '<button class="toc-item" data-page="' + item.page + '">' +
        '<span class="toc-date">' + esc((item.date || "").slice(5)) + "</span>" +
        esc(item.label || "") +
        (count ? '<span class="toc-count">사진 ' + count + "</span>" : "") +
        "</button>";
    });
    tocBody.innerHTML = html;
  }

  function photoCount(item) {
    var count = 0;
    for (var i = item.page; i < pages.length && pages[i].uid === item.uid; i += 1) {
      count += (pages[i].tiles || []).length;
    }
    return count;
  }

  function matchesQuery(item) {
    var haystack = (item.label + " " + item.preview + " " + item.date).toLowerCase();
    if (haystack.indexOf(query) !== -1) return true;
    // 본문 전체도 확인 (첫 쪽에 search 필드가 있다)
    var page = pages[item.page];
    return Boolean(page && page.search && page.search.indexOf(query) !== -1);
  }

  function markActiveToc() {
    var page = pages[current];
    var buttons = tocBody.querySelectorAll(".toc-item");
    for (var i = 0; i < buttons.length; i += 1) {
      var target = pages[parseInt(buttons[i].dataset.page, 10)];
      var active = Boolean(page && target && page.uid && page.uid === target.uid);
      buttons[i].classList.toggle("active", active);
      if (active && !tocEl.hidden) buttons[i].scrollIntoView({ block: "nearest" });
    }
  }

  function toggleToc(force) {
    var show = force != null ? force : tocEl.hidden;
    tocEl.hidden = !show;
    if (show) markActiveToc();
  }

  // ---------------------------------------------------------------- 검색

  var searchTimer = null;
  function onSearch() {
    window.clearTimeout(searchTimer);
    searchTimer = window.setTimeout(function () {
      query = searchInput.value.trim().toLowerCase();
      buildToc();
      render(0);
      if (query) toggleToc(true);
    }, 180);
  }

  function jumpToFirstMatch() {
    if (!query) return;
    var first = toc.filter(matchesQuery)[0];
    if (first) {
      goToPage(first.page);
      toggleToc(false);
    }
  }

  // ---------------------------------------------------------------- 모아보기

  var overviewBuilt = false;
  var observer = null;

  function buildOverview() {
    var html = "";
    var lastMonth = null;
    pages.forEach(function (page) {
      var month = page.type === "spread" ? (page.date || "").slice(0, 7) : null;
      if (month && month !== lastMonth) {
        lastMonth = month;
        html += '<div class="overview-month">' + esc(month.slice(0, 4)) + "년 " +
          esc(DATA.monthLabels[parseInt(month.slice(5, 7), 10)] || "") + "</div>";
      }
      var label = page.type === "cover" ? "표지" : page.type === "chapter" ? page.year + "년" :
        (page.date || "").slice(5).replace("-", ".") + (page.continued ? " 이어서" : "");
      html +=
        '<button class="mini" data-page="' + page.n + '">' +
        '<div class="mini-page" data-page="' + page.n + '"></div>' +
        '<span class="mini-label">' + (page.n + 1) + " · " + esc(label) + "</span></button>";
    });
    overviewGrid.innerHTML = html;
    overviewBuilt = true;

    // 화면에 들어온 쪽만 그린다 (쪽이 수천 장이어도 가볍게)
    var holders = overviewGrid.querySelectorAll(".mini-page");
    if ("IntersectionObserver" in window) {
      observer = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          drawMini(entry.target);
          observer.unobserve(entry.target);
        });
      }, { root: overviewGrid, rootMargin: "400px 0px" });
      for (var i = 0; i < holders.length; i += 1) observer.observe(holders[i]);
    } else {
      for (var j = 0; j < holders.length; j += 1) drawMini(holders[j]);
    }
  }

  function drawMini(holder) {
    var page = pages[parseInt(holder.dataset.page, 10)];
    if (!page || holder.childElementCount) return;
    holder.innerHTML = renderPage(page, true);
  }

  function toggleOverview(force) {
    var show = force != null ? force : overviewEl.hidden;
    overviewEl.hidden = !show;
    if (!show) return;
    if (!overviewBuilt) buildOverview();
    var marks = overviewGrid.querySelectorAll(".mini.current");
    for (var i = 0; i < marks.length; i += 1) marks[i].classList.remove("current");
    var here = overviewGrid.querySelector('.mini[data-page="' + current + '"]');
    if (here) {
      here.classList.add("current");
      here.scrollIntoView({ block: "center" });
    }
  }

  // ---------------------------------------------------------------- 글 크게 읽기

  function openReader(pageIndex) {
    var page = pages[pageIndex];
    if (!page || !page.uid) return;
    var first = pageIndex;
    while (first > 0 && pages[first - 1].uid === page.uid) first -= 1;
    var text = [];
    var head = pages[first];
    for (var i = first; i < pages.length && pages[i].uid === page.uid; i += 1) {
      if (pages[i].text) text.push(pages[i].text);
    }
    readerBody.innerHTML =
      '<p class="reader-date">' + esc(head.dateLabel || "") + "</p>" +
      (head.title ? '<p class="reader-title">' + esc(head.title) + "</p>" : "") +
      '<div class="reader-text">' + paragraphs(text.join("\n\n")) + "</div>" +
      renderDetails(head.details) +
      (head.byline ? '<p class="details">' + esc(head.byline) + "</p>" : "");
    readerEl.hidden = false;
  }

  function closeReader() {
    readerEl.hidden = true;
  }

  // ---------------------------------------------------------------- 사진 크게 보기

  var lightboxIndex = -1;

  function openLightbox(index) {
    if (index < 0 || index >= gallery.length) return;
    lightboxIndex = index;
    var item = gallery[index];
    lightboxImg.src = item.src;
    lightboxCaption.textContent = item.date + "   ·   " + (index + 1) + " / " + gallery.length;
    $("lightbox-prev").disabled = index === 0;
    $("lightbox-next").disabled = index === gallery.length - 1;
    lightbox.hidden = false;
    if (gallery[index + 1]) new Image().src = gallery[index + 1].src;
  }

  function stepLightbox(delta) {
    var next = lightboxIndex + delta;
    if (next < 0 || next >= gallery.length) return;
    openLightbox(next);
  }

  function closeLightbox() {
    if (lightbox.hidden) return;
    lightbox.hidden = true;
    lightboxImg.src = "";
    // 보던 사진이 있는 쪽으로 책을 맞춰 둔다
    var item = gallery[lightboxIndex];
    if (item && item.page !== current) goToPage(item.page);
  }

  // ---------------------------------------------------------------- 테마 · 전체화면

  function applyTheme(name) {
    if (themes.indexOf(name) === -1) name = DATA.theme || themes[0];
    document.documentElement.setAttribute("data-theme", name);
  }

  /* 직접 고른 색만 기억한다. (처음 열 때 기억해 버리면, 나중에 설정의 theme 를
     바꿔 책을 다시 만들어도 예전 색으로 열린다) */
  function cycleTheme() {
    var now = document.documentElement.getAttribute("data-theme");
    var next = themes[(themes.indexOf(now) + 1) % themes.length];
    applyTheme(next);
    store("kidscraw:theme", next);
    toast("책 색: " + (DATA.themes[next] || next));
  }

  function toggleFullscreen() {
    var doc = document;
    if (doc.fullscreenElement) {
      if (doc.exitFullscreen) doc.exitFullscreen();
    } else if (doc.documentElement.requestFullscreen) {
      doc.documentElement.requestFullscreen().catch(function () {});
    }
  }

  // ---------------------------------------------------------------- 인쇄

  /* 인쇄할 때는 **책 전체**를 펼쳐 놓는다.
     화면에는 지금 보는 쪽 하나만 그려 두기 때문에, 이걸 하지 않으면
     브라우저 인쇄(Ctrl+P)로 PDF 를 만들 때 한 쪽만 나온다. 인쇄 단추뿐
     아니라 Ctrl+P 로 들어와도 같도록 beforeprint 에서도 펼친다. */
  var expanded = null;

  function expandForPrint() {
    if (expanded) return;
    expanded = { html: bookEl.innerHTML, cls: bookEl.className };
    bookEl.className = "book print-all";
    bookEl.innerHTML = pages
      .map(function (page) {
        return renderPage(page, false);
      })
      .join("");

    var images = bookEl.querySelectorAll("img");
    for (var i = 0; i < images.length; i += 1) images[i].loading = "eager";
    fitNotes(bookEl);
  }

  function collapseAfterPrint() {
    if (!expanded) return;
    bookEl.className = expanded.cls;
    bookEl.innerHTML = expanded.html;
    expanded = null;
    render(0);
  }

  function printAll() {
    expandForPrint();
    window.setTimeout(function () {
      window.print();
      window.setTimeout(collapseAfterPrint, 400);
    }, 350);
  }

  window.addEventListener("beforeprint", expandForPrint);
  window.addEventListener("afterprint", collapseAfterPrint);

  // ---------------------------------------------------------------- 이벤트

  prevBtn.addEventListener("click", function () { go(-1); });
  nextBtn.addEventListener("click", function () { go(1); });
  slider.addEventListener("input", function () {
    var value = parseInt(slider.value, 10);
    var delta = value > current ? 1 : -1;
    current = clamp(value);
    render(delta);
  });

  $("btn-toc").addEventListener("click", function () { toggleToc(); });
  $("btn-toc-close").addEventListener("click", function () { toggleToc(false); });
  $("btn-print").addEventListener("click", printAll);
  $("btn-overview").addEventListener("click", function () { toggleOverview(); });
  $("overview-close").addEventListener("click", function () { toggleOverview(false); });
  $("btn-theme").addEventListener("click", cycleTheme);
  $("btn-full").addEventListener("click", toggleFullscreen);
  if (!document.documentElement.requestFullscreen) $("btn-full").hidden = true;

  overviewGrid.addEventListener("click", function (event) {
    var mini = event.target.closest(".mini");
    if (!mini) return;
    goToPage(parseInt(mini.dataset.page, 10));
    toggleOverview(false);
  });

  tocBody.addEventListener("click", function (event) {
    var button = event.target.closest(".toc-item");
    if (!button) return;
    goToPage(parseInt(button.dataset.page, 10));
    if (narrow.matches) toggleToc(false);
  });

  searchInput.addEventListener("input", onSearch);
  searchInput.addEventListener("keydown", function (event) {
    if (event.key === "Enter") {
      event.preventDefault();
      query = searchInput.value.trim().toLowerCase();
      buildToc();
      jumpToFirstMatch();
      render(0);
    }
  });

  bookEl.addEventListener("click", function (event) {
    var video = event.target.closest(".tile.video");
    if (video) {
      video.classList.add("playing");   // 재생 표시를 감춘다
      return;
    }
    var photo = event.target.closest(".tile.photo");
    if (photo && photo.dataset.g !== "") {
      openLightbox(parseInt(photo.dataset.g, 10));
      return;
    }
    // 좁은 화면에서는 글이 작으니, 누르면 크게 읽는 창을 띄운다
    if (narrow.matches && event.target.closest(".tile.note")) openReader(current);
  });

  lightbox.addEventListener("click", function (event) {
    if (event.target === lightbox || event.target === lightboxImg) closeLightbox();
  });
  $("lightbox-close").addEventListener("click", closeLightbox);
  $("lightbox-prev").addEventListener("click", function () { stepLightbox(-1); });
  $("lightbox-next").addEventListener("click", function () { stepLightbox(1); });
  $("reader-close").addEventListener("click", closeReader);
  readerEl.addEventListener("click", function (event) {
    if (event.target === readerEl) closeReader();
  });

  function closeAll() {
    closeLightbox();
    closeReader();
    toggleToc(false);
    toggleOverview(false);
  }

  document.addEventListener("keydown", function (event) {
    if (event.target === searchInput) {
      if (event.key === "Escape") searchInput.blur();
      return;
    }
    if (event.metaKey || event.ctrlKey || event.altKey) return;

    if (!lightbox.hidden) {
      if (event.key === "ArrowRight" || event.key === " ") { stepLightbox(1); event.preventDefault(); }
      else if (event.key === "ArrowLeft") { stepLightbox(-1); event.preventDefault(); }
      else if (event.key === "Escape") closeLightbox();
      return;
    }

    switch (event.key) {
      case "ArrowRight": case "PageDown": case " ": go(1); event.preventDefault(); break;
      case "ArrowLeft": case "PageUp": go(-1); event.preventDefault(); break;
      case "Home": goToPage(0); break;
      case "End": goToPage(pages.length - 1); break;
      case "t": case "ㅅ": toggleToc(); break;
      case "g": case "ㅎ": toggleOverview(); break;
      case "c": case "ㅊ": cycleTheme(); break;
      case "f": case "ㄹ": toggleFullscreen(); break;
      case "p": case "ㅔ": printAll(); event.preventDefault(); break;
      case "/": searchInput.focus(); event.preventDefault(); break;
      case "Escape": closeAll(); break;
      default: break;
    }
  });

  /* 밀어서 넘기기 (책과 사진 크게 보기 모두) */
  function swipe(element, onLeft, onRight) {
    var startX = 0;
    var startY = 0;
    element.addEventListener("touchstart", function (event) {
      startX = event.changedTouches[0].clientX;
      startY = event.changedTouches[0].clientY;
    }, { passive: true });
    element.addEventListener("touchend", function (event) {
      var dx = event.changedTouches[0].clientX - startX;
      var dy = event.changedTouches[0].clientY - startY;
      if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy) * 1.5) (dx < 0 ? onLeft : onRight)();
    }, { passive: true });
  }
  swipe(stageEl, function () { go(1); }, function () { go(-1); });
  swipe(lightbox, function () { stepLightbox(1); }, function () { stepLightbox(-1); });

  narrow.addEventListener("change", function () {
    render(0);
  });

  /* 새로고침해도 보던 쪽·고른 색 유지 */
  window.addEventListener("beforeunload", function () {
    store("kidscraw:view:" + DATA.title, String(current));
  });
  var saved = parseInt(store("kidscraw:view:" + DATA.title) || "0", 10);
  if (!isNaN(saved)) current = clamp(saved);
  applyTheme(store("kidscraw:theme") || DATA.theme);

  buildToc();
  render(0);

  /* 폰을 세로로 들고 처음 열었을 때 한 번만 알려 준다 */
  if (narrow.matches && window.innerHeight > window.innerWidth && !store("kidscraw:hinted")) {
    store("kidscraw:hinted", "1");
    toast("글을 누르면 크게 읽을 수 있어요 · 가로로 돌리면 사진이 더 커요", 3500);
  }
})();
