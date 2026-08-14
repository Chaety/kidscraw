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

  /* 모바일에서는 한 쪽씩, 데스크톱에서는 펼침면 단위로 넘긴다. */
  var singleViews = null;
  function views() {
    if (!narrow.matches) return spreads;
    if (!singleViews) {
      // 한 쪽씩 볼 때는 조판용 빈 쪽을 건너뛴다.
      singleViews = [];
      pages.forEach(function (page, index) {
        if (page.type !== "blank") singleViews.push([index]);
      });
    }
    return singleViews;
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
      '<span class="page-kind">' + esc(page.kindLabel || "") + "</span>" +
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

  function renderPhotos(page) {
    var count = Math.min(page.images.length, 6);
    var html = '<div class="photos" data-count="' + count + '">';
    page.images.forEach(function (image) {
      html +=
        '<figure class="photo"><img loading="lazy" src="' +
        esc(image.src) +
        '" alt="' +
        esc(page.dateLabel || "사진") +
        '"></figure>';
    });
    return html + "</div>";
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

  /* 사진의 실제 비율에 맞춰 칸을 다듬는다.
     브라우저는 EXIF 회전을 이미 적용해서 그리므로, naturalWidth/Height 가
     '보이는 그대로'의 크기다. DB에 잘못 기록된 값이 있어도 여기서 바로잡힌다. */
  function tunePhotos(root) {
    var groups = root.querySelectorAll(".photos");
    for (var g = 0; g < groups.length; g += 1) tuneGroup(groups[g]);
  }

  function tuneGroup(group) {
    var figures = group.querySelectorAll(".photo");
    var settled = 0;

    for (var i = 0; i < figures.length; i += 1) {
      (function (figure) {
        var img = figure.querySelector("img");
        if (!img) return;

        function apply() {
          if (!img.naturalWidth || !img.naturalHeight) return;
          var ratio = img.naturalWidth / img.naturalHeight;
          figure.dataset.orient =
            ratio < 0.95 ? "portrait" : ratio > 1.05 ? "landscape" : "square";
          if (figures.length === 1) figure.style.aspectRatio = String(ratio);

          settled += 1;
          if (settled === figures.length) applyGroupOrientation(group, figures);
        }

        if (img.complete) apply();
        else img.addEventListener("load", apply, { once: true });
      })(figures[i]);
    }
  }

  /* 세로 사진이 많은 쪽은 위아래가 아니라 좌우로 늘어놓아야 크게 보인다. */
  function applyGroupOrientation(group, figures) {
    var portrait = 0;
    for (var i = 0; i < figures.length; i += 1) {
      if (figures[i].dataset.orient === "portrait") portrait += 1;
    }
    group.dataset.orient = portrait > figures.length / 2 ? "portrait" : "landscape";
  }

  function renderPage(page, side) {
    var cls = "page " + side + " " + page.type;
    var inner = "";

    switch (page.type) {
      case "cover":
        inner =
          '<h2 class="cover-title">' + esc(page.title) + "</h2>" +
          '<div class="cover-rule"></div>' +
          '<div class="cover-sub">' + esc(page.subtitle || "") + "</div>" +
          (page.center ? '<div class="cover-center">' + esc(page.center) + "</div>" : "");
        break;
      case "chapter":
        inner = '<div class="chapter-year">' + esc(page.year) + "</div>";
        break;
      case "blank":
        inner = "";
        break;
      case "quiet":
        inner = pageHead(page) + '<div class="quiet-mark">❦</div>' + pageFoot(page);
        break;
      case "photo":
        inner = pageHead(page) + renderPhotos(page) + pageFoot(page);
        break;
      case "text":
      default:
        inner =
          pageHead(page) +
          (page.title ? '<h2 class="entry-title">' + highlight(page.title) + "</h2>" : "") +
          '<div class="entry-text">' + highlight(page.text || "") + "</div>" +
          renderDetails(page.details) +
          pageFoot(page);
        break;
    }
    return '<section class="' + cls + '" data-page="' + page.n + '">' + inner + "</section>";
  }

  function render(direction) {
    var view = views()[current] || [];

    // 연도 속표지는 펼침면 전체를 쓴다 (뒤에 붙는 빈 쪽은 그리지 않는다).
    if (view.length === 2 && pages[view[0]].type === "chapter") {
      view = [view[0]];
    }

    var single = view.length === 1;
    bookEl.className = "book" + (single ? " single" : "");
    if (single && pages[view[0]] && pages[view[0]].type === "chapter") {
      bookEl.className = "book wide";
    }

    bookEl.innerHTML = view
      .map(function (pageIndex, position) {
        var side = single ? "solo" : position === 0 ? "left" : "right";
        return renderPage(pages[pageIndex], side);
      })
      .join("");

    tunePhotos(bookEl);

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
    pagenoEl.textContent = view.length
      ? (view[0] + 1) + (view.length > 1 ? "–" + (view[view.length - 1] + 1) : "") +
        " / " + pages.length
      : "";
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

  function printAll() {
    var restore = bookEl.innerHTML;
    var restoreClass = bookEl.className;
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

    window.setTimeout(function () {
      window.print();
      window.setTimeout(function () {
        bookEl.className = restoreClass;
        bookEl.innerHTML = restore;
      }, 400);
    }, 350);
  }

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
    current = clamp(current);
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
