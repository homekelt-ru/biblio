/* Главная: блок «Продолжить чтение» из localStorage-позиций. */
(function () {
  "use strict";

  var strip = document.getElementById("continueStrip");
  if (!strip) return;
  var row = document.getElementById("continueRow");

  var items = [];
  try {
    for (var i = 0; i < localStorage.length; i++) {
      var k = localStorage.key(i);
      if (k.indexOf("biblio.pos.") === 0) {
        try {
          var pos = JSON.parse(localStorage.getItem(k));
          if (pos && pos.cfi) items.push({ id: k.slice("biblio.pos.".length), pos: pos });
        } catch (e) { /* пропускаем битую запись */ }
      }
    }
  } catch (e) { return; }

  if (!items.length) return;
  items.sort(function (a, b) { return (b.pos.ts || 0) - (a.pos.ts || 0); });

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  row.innerHTML = items.slice(0, 6).map(function (it) {
    var p = it.pos;
    var pct = p.pct != null ? p.pct : 0;
    return '<a href="/read/' + encodeURIComponent(it.id) + '" ' +
      'class="rounded-xl border border-zinc-800 bg-zinc-900/60 p-3 transition hover:border-violet-500/50">' +
      '<div class="truncate text-sm font-medium">' + esc(p.title) + '</div>' +
      '<div class="mt-0.5 truncate text-xs text-zinc-500">' + esc(p.authors || "") +
      (p.pct != null ? " · " + pct + "%" : "") + '</div>' +
      '<div class="mt-2 h-1 overflow-hidden rounded bg-zinc-800">' +
      '<div class="h-1 rounded bg-violet-500" style="width:' + pct + '%"></div></div>' +
      '</a>';
  }).join("");

  strip.classList.remove("hidden");
})();