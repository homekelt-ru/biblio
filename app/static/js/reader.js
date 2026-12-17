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

  /* PDF обрабатывает iframe браузера — здесь делать нечего */
  if (cfg.fmt !== "EPUB") return;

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
      var resp = await fetch("/file/" + cfg.bookId + "/EPUB");
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      data = await resp.arrayBuffer();
    } catch (e) {
      var loading = $("loading");
      if (loading) loading.remove();
      var v = $("viewer");
      if (v) v.innerHTML =
        '<div class="flex h-full items-center justify-center p-6 text-center text-sm text-zinc-400">' +
        'Не удалось загрузить файл EPUB.<br>' +
        '<a class="mt-2 text-violet-400 underline" href="/book/' + cfg.bookId + '">← К книге</a></div>';
      return;
    }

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
    var spinner = $("loading");
    if (spinner) spinner.remove();

    book.loaded.navigation.then(function (nav) {
      var box = $("tocContent");
      if (box) box.appendChild(buildToc(nav.toc || [], 0));
    }).catch(function () { /* оглавление может отсутствовать */ });

    var saved = readSaved();
    if (saved && saved.cfi) rendition.display(saved.cfi);

    book.on("relocated", function (loc) {
      var start = loc.start || {};
      var cfi = cfiOf(start);
      var pct = (start.percentage != null) ? Math.round(start.percentage * 100) : null;
      if (pct != null) {
        var p = $("progress");
        if (p) p.textContent = pct + "%";
      }
      save({ cfi: cfi, pct: pct });
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    var zp = $("zonePrev"), zn = $("zoneNext");
    if (zp) zp.addEventListener("click", prev);
    if (zn) zn.addEventListener("click", next);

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