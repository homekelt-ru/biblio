/* Biblio reader: EPUB через epub.js. Позиция чтения — в localStorage. */
(function () {
  "use strict";

  var cfg = window.BIBLIO_READER;
  if (!cfg) return;

  function $(id) { return document.getElementById(id); }
  function save(extra) {
    try {
      localStorage.setItem("biblio.pos." + cfg.bookId, JSON.stringify(
        Object.assign({ title: cfg.title, authors: cfg.authors, fmt: cfg.fmt, ts: Date.now() }, extra)));
    } catch (e) { /* localStorage может быть недоступен */ }
  }
  function readSaved() {
    try { return JSON.parse(localStorage.getItem("biblio.pos." + cfg.bookId)); } catch (e) { return null; }
  }
  function cfiOf(x) {
    if (!x) return null;
    if (typeof x === "string") return x;
    return x.cfi || null;
  }

  function showError(detail) {
    var spinner = $("loading");
    if (spinner) spinner.remove();
    var v = $("viewer");
    if (!v) return;
    v.innerHTML =
      '<div class="flex h-full flex-col items-center justify-center gap-2 p-6 text-center text-sm text-zinc-400">' +
      '<span>Не удалось открыть книгу.</span>' +
      (detail ? '<span class="max-w-md break-words text-xs text-zinc-600">' + String(detail).replace(/</g, "&lt;") + '</span>' : '') +
      '<a class="mt-1 text-violet-400 underline" href="/book/' + cfg.bookId + '">← К книге</a></div>';
  }

  /* PDF обрабатывает iframe браузера — здесь делать нечего */
  if (!cfg.reader) return;
  var SRC_URL = cfg.src || ("/file/" + cfg.bookId + "/EPUB");

  var FONT_STEPS = ["80%", "90%", "100%", "115%", "135%"];
  var fontIdx = Math.max(0, FONT_STEPS.indexOf(localStorage.getItem("biblio.font") || "100%"));

  var book = null, rendition = null;

  function prev() { if (rendition) rendition.prev(); }
  function next() { if (rendition) rendition.next(); }

  function toggleToc(force) {
    var toc = $("toc");
    if (!toc) return;
    var open = force !== undefined ? force : toc.classList.contains("-translate-x-full");
    toc.classList.toggle("-translate-x-full", !open);
  }

  function setThemeUi(theme) {
    var sel = $("themeSel");
    if (sel && sel.value !== theme) sel.value = theme;
  }

  function buildToc(items, depth) {
    var ul = document.createElement("ul");
    ul.className = depth ? "pl-4" : "";
    items.forEach(function (item) {
      var li = document.createElement("li");
      var btn = document.createElement("button");
      btn.className = "block w-full truncate rounded px-2 py-1 text-left text-sm text-zinc-300 hover:bg-zinc-800 hover:text-white";
      btn.textContent = item.label || "(без названия)";
      btn.addEventListener("click", function () {
        if (rendition) rendition.display(item.href);
        toggleToc(false);
      });
      li.appendChild(btn);
      if (item.subitems && item.subitems.length) li.appendChild(buildToc(item.subitems, depth + 1));
      ul.appendChild(li);
    });
    return ul;
  }

  async function init() {
    var data;
    try {
      var resp = await fetch(SRC_URL);
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      data = await resp.arrayBuffer();
    } catch (e) {
      showError("Файл не загружен");
      return;
    }

    try {
      book = ePub(data);
      rendition = book.renderTo("viewer", { width: "100%", height: "100%", spread: "none" });

      rendition.themes.register("dark", { body: { background: "#18181b !important", color: "#e4e4e7 !important" } });
      rendition.themes.register("light", { body: { background: "#ffffff !important", color: "#111111 !important" } });
      rendition.themes.register("sepia", { body: { background: "#fbf0d8 !important", color: "#5b4636 !important" } });
      var theme = localStorage.getItem("biblio.theme") || "dark";
      rendition.themes.select(theme);
      setThemeUi(theme);

      await book.ready;
      rendition.themes.fontSize(FONT_STEPS[fontIdx]);

      book.loaded.navigation.then(function (nav) {
        var box = $("tocContent");
        if (box) box.appendChild(buildToc(nav.toc || [], 0));
      }).catch(function () { /* оглавление может отсутствовать */ });

      // epub.js считает проценты только после генерации locations
      book.locations.generate(1200).then(function () {
        updateProgress();
      }).catch(function () { /* проценты необязательны */ });

      function showPct(pct) {
        if (pct == null || isNaN(pct)) return;
        var p = $("progress");
        if (p) p.textContent = pct + "%";
      }

      function updateProgress() {
        var curLoc = rendition.currentLocation();
        Promise.resolve(curLoc).then(function (cur) {
          if (!cur || !cur.start) return;
          var cfi = cfiOf(cur.start);
          if (!cfi) return;
          var pct = cur.start.percentage != null ? cur.start.percentage : null;
          if ((pct == null || pct === 0) && book.locations && book.locations.length() > 0) {
            pct = book.locations.percentageFromCfi(cfi);
          }
          if (pct != null) showPct(Math.round(pct * 100));
        }).catch(function () {});
      }

      rendition.on("relocated", function (loc) {
        var pb = $("prevBtn"), nb = $("nextBtn");
        if (pb) pb.disabled = !!loc.atStart;
        if (nb) nb.disabled = !!loc.atEnd;
        var start = loc.start || {};
        var cfi = cfiOf(start);
        var pct = null;
        if (start.percentage != null) {
          pct = start.percentage;
        }
        if (cfi && (pct == null || pct === 0) && book.locations && book.locations.length() > 0) {
          var lp = book.locations.percentageFromCfi(cfi);
          if (lp != null) pct = lp;
        }
        if (pct != null) pct = Math.round(pct * 100);
        showPct(pct);
        save({ cfi: cfi, pct: pct });
      });

      // Показываем книгу: с сохранённого места, либо с начала
      var saved = readSaved();
      var displayed = false;
      if (saved && saved.cfi) {
        try {
          await rendition.display(saved.cfi);
          displayed = true;
        } catch (e) { displayed = false; }
      }
      if (!displayed) {
        await rendition.display();
      }

      var spinner = $("loading");
      if (spinner) spinner.remove();
    } catch (e) {
      showError(e && e.message ? e.message : e);
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    var zp = $("zonePrev"), zn = $("zoneNext");
    if (zp) zp.addEventListener("click", prev);
    if (zn) zn.addEventListener("click", next);
    var bp = $("prevBtn"), bn = $("nextBtn");
    if (bp) bp.addEventListener("click", prev);
    if (bn) bn.addEventListener("click", next);

    document.addEventListener("keydown", function (e) {
      if (e.key === "ArrowLeft") prev();
      if (e.key === "ArrowRight") next();
    });

    var tocBtn = $("tocBtn");
    if (tocBtn) tocBtn.addEventListener("click", function () { toggleToc(); });

    var themeSel = $("themeSel");
    if (themeSel) themeSel.addEventListener("change", function () {
      if (rendition) rendition.themes.select(themeSel.value);
      localStorage.setItem("biblio.theme", themeSel.value);
    });

    var fm = $("fontMinus"), fp = $("fontPlus");
    if (fm) fm.addEventListener("click", function () {
      fontIdx = Math.max(0, fontIdx - 1);
      if (rendition) rendition.themes.fontSize(FONT_STEPS[fontIdx]);
      localStorage.setItem("biblio.font", FONT_STEPS[fontIdx]);
    });
    if (fp) fp.addEventListener("click", function () {
      fontIdx = Math.min(FONT_STEPS.length - 1, fontIdx + 1);
      if (rendition) rendition.themes.fontSize(FONT_STEPS[fontIdx]);
      localStorage.setItem("biblio.font", FONT_STEPS[fontIdx]);
    });

    init();
  });
})();