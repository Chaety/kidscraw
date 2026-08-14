/* kidscraw — 알림장 책 뷰어 (의존성 없음, file:// 로 열어도 동작) */
(function () {
  "use strict";

  var DATA = JSON.parse(document.getElementById("kidscraw-data").textContent);
  var pages = DATA.pages || [];
  var spreads = DATA.spreads || [];
  var toc = DATA.toc || [];

  var bookEl = document.getElementById("book");
  var stageEl = document.getElementById("stage");
  var prevBtn = document.getElementById("btn-prev");
  var nextBtn = document.getElementById("btn-next");
  var slider = document.getElementById("slider");
  var pagenoEl = document.getElementById("pageno");
  var tocEl = document.getElementById("toc");
  var tocBody = document.getElementById("toc-body");
  var searchInput = document.getElementById("search-input");
  var lightbox = document.getElementById("lightbox");
  var lightboxImg = document.getElementById("lightbox-img");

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
    var pattern = query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    return safe.replace(new RegExp(pattern, "gi"), function (hit) {
      return "<mark>" + hit + "</mark>";
    });
  }

  /* 가로 단면 포토북이라 언제나 한 쪽씩 넘긴다. */
  function views() {
    return spreads;
  }

  function clamp(index) {
    var total = views().length;
    return Math.max(0, Math.min(index, total - 1));
  }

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
    var left = page.author ? esc(page.author) + " 선생님" : "";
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

  function renderMosaic(page) {
    var html = '<div class="mosaic" style="grid-template-areas: ' + esc(page.areas) + '">';

    var tiles = page.tiles || [];
    for (var i = 0; i < tiles.length; i += 1) {
      var image = tiles[i].image;
      var area = 'style="grid-area: ' + esc(tiles[i].slot) + '"';
      if (image.video) {
        html +=
          '<figure class="tile photo video" ' + area + '>' +
          '<video preload="metadata" controls playsinline src="' + esc(image.src) + '"></video>' +
          '<span class="play" aria-hidden="true"></span></figure>';
      } else {
        html +=
          '<figure class="tile photo" ' + area + '>' +
          '<img loading="lazy" src="' + esc(image.src) + '" alt="' +
          esc(page.dateLabel || "사진") + '"></figure>';
      }
    }

    if (page.text != null) {
      html +=
        '<div class="tile note" style="grid-area: T">' +
        (page.title ? '<h2 class="entry-title">' + highlight(page.title) + "</h2>" : "") +
        '<div class="entry-text">' + highlight(page.text || "") + "</div>" +
        renderDetails(page.details) +
        "</div>";
    }
    return html + "</div>";
  }

  function renderPage(page, side) {
    var cls = "page " + side + " " + page.type;
    var inner = "";

    switch (page.type) {
      case "cover":
        inner =
          '<div class="cover-inner">' +
          '<h2 class="cover-title">' + esc(page.title) + "</h2>" +
          '<div class="cover-rule"></div>' +
          '<div class="cover-sub">' + esc(page.subtitle || "") + "</div>" +
          (page.center ? '<div class="cover-center">' + esc(page.center) + "</div>" : "") +
          "</div>";
        break;
      case "chapter":
        inner =
          '<div><div class="chapter-year">' + esc(page.year) + "</div>" +
          '<div class="chapter-rule"></div></div>';
        break;
      case "blank":
        inner = "";
        break;
      default:
        inner = pageHead(page) + renderMosaic(page) + pageFoot(page);
        break;
    }
    return '<section class="' + cls + '" data-page="' + page.n + '">' + inner + "</section>";
  }

  /* 글이 칸을 넘치면 스크롤을 만들지 말고 글자를 조금 줄인다.
     쪽을 나눌 때 이미 들어갈 만큼만 담아 두므로 여기서 줄어드는 일은 드물다.
     화면 크기·글꼴에 따라 한두 줄 모자랄 때를 위한 안전장치다. */
  function fitNotes(root) {
    var notes = root.querySelectorAll(".entry-text");
    for (var i = 0; i < notes.length; i += 1) {
      var el = notes[i];
      el.style.fontSize = "";
      var size = parseFloat(window.getComputedStyle(el).fontSize) || 12.5;
      var floor = size * 0.7;
      var guard = 0;
      while (el.scrollHeight > el.clientHeight + 1 && size > floor && guard < 30) {
        size -= 0.4;
        el.style.fontSize = size + "px";
        guard += 1;
      }
    }
  }

  function render(direction) {
    var view = views()[current] || [];
    bookEl.className = "book";
    bookEl.innerHTML = view
      .map(function (pageIndex) {
        return renderPage(pages[pageIndex], "solo");
      })
      .join("");
    fitNotes(bookEl);

    if (direction) {
      var cls = direction > 0 ? "turn-next" : "turn-prev";
      bookEl.classList.add(cls);
      window.setTimeout(function () {
        bookEl.classList.remove(cls);
      }, 230);
    }

    var total = views().length;
    prevBtn.disabled = current === 0;
    nextBtn.disabled = current >= total - 1;
    slider.max = String(Math.max(0, total - 1));
    slider.value = String(current);
    pagenoEl.textContent = view.length ? (view[0] + 1) + " / " + pages.length : "";
    markActiveToc();
  }

  function go(delta) {
    var next = clamp(current + delta);
    if (next === current) return;
    current = next;
    render(delta);
  }

  function goToPage(pageIndex) {
    var list = views();
    for (var i = 0; i < list.length; i += 1) {
      if (list[i].indexOf(pageIndex) !== -1) {
        var delta = i > current ? 1 : -1;
        current = i;
        render(delta);
        return;
      }
    }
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
      html +=
        '<button class="toc-item" data-page="' + item.page + '">' +
        '<span class="toc-date">' + esc((item.date || "").slice(5)) + "</span>" +
        esc(item.label || "") +
        "</button>";
    });
    tocBody.innerHTML = html;
  }

  function matchesQuery(item) {
    var haystack = (item.label + " " + item.preview + " " + item.date).toLowerCase();
    if (haystack.indexOf(query) !== -1) return true;
    // 본문 전체도 확인 (글 쪽에 search 필드가 있다)
    for (var i = item.page; i < pages.length; i += 1) {
      var page = pages[i];
      if (page.uid !== item.uid) {
        if (page.uid) break;
        continue;
      }
      if (page.search && page.search.indexOf(query) !== -1) return true;
    }
    return false;
  }

  function markActiveToc() {
    var view = views()[current] || [];
    var buttons = tocBody.querySelectorAll(".toc-item");
    for (var i = 0; i < buttons.length; i += 1) {
      var target = parseInt(buttons[i].dataset.page, 10);
      var active = view.some(function (pageIndex) {
        return pages[pageIndex] && pages[target] && pages[pageIndex].uid === pages[target].uid;
      });
      buttons[i].classList.toggle("active", Boolean(active));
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
      .filter(function (page) {
        return page.type !== "blank";
      })
      .map(function (page) {
        return renderPage(page, "solo");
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

  document.getElementById("btn-toc").addEventListener("click", function () { toggleToc(); });
  document.getElementById("btn-toc-close").addEventListener("click", function () { toggleToc(false); });
  document.getElementById("btn-print").addEventListener("click", printAll);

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
    var tile = event.target.closest(".tile.video");
    if (tile) {
      tile.classList.add("playing");   // 재생 표시를 감춘다
      return;
    }
    var photo = event.target.closest(".photo img");
    if (!photo) return;
    lightboxImg.src = photo.src;
    lightbox.hidden = false;
  });

  function closeLightbox() {
    lightbox.hidden = true;
    lightboxImg.src = "";
  }
  lightbox.addEventListener("click", closeLightbox);
  document.getElementById("lightbox-close").addEventListener("click", closeLightbox);

  document.addEventListener("keydown", function (event) {
    if (event.target === searchInput) return;
    switch (event.key) {
      case "ArrowRight": case "PageDown": case " ": go(1); event.preventDefault(); break;
      case "ArrowLeft": case "PageUp": go(-1); event.preventDefault(); break;
      case "Home": current = 0; render(-1); break;
      case "End": current = views().length - 1; render(1); break;
      case "t": case "ㅅ": toggleToc(); break;
      case "p": case "ㅔ": if (!event.metaKey && !event.ctrlKey) { printAll(); event.preventDefault(); } break;
      case "/": searchInput.focus(); event.preventDefault(); break;
      case "Escape": closeLightbox(); toggleToc(false); break;
      default: break;
    }
  });

  /* 모바일 스와이프 */
  var touchStartX = 0;
  var touchStartY = 0;
  stageEl.addEventListener("touchstart", function (event) {
    touchStartX = event.changedTouches[0].clientX;
    touchStartY = event.changedTouches[0].clientY;
  }, { passive: true });
  stageEl.addEventListener("touchend", function (event) {
    var dx = event.changedTouches[0].clientX - touchStartX;
    var dy = event.changedTouches[0].clientY - touchStartY;
    if (Math.abs(dx) > 55 && Math.abs(dx) > Math.abs(dy) * 1.6) go(dx < 0 ? 1 : -1);
  }, { passive: true });

  narrow.addEventListener("change", function () {
    render(0);
  });

  /* 새로고침해도 보던 쪽 유지 */
  window.addEventListener("beforeunload", function () {
    try { localStorage.setItem("kidscraw:view", String(current)); } catch (e) {}
  });
  try {
    var saved = parseInt(localStorage.getItem("kidscraw:view") || "0", 10);
    if (!isNaN(saved)) current = clamp(saved);
  } catch (e) {}

  buildToc();
  render(0);
})();
