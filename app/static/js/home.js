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
    return '<a href="/read/' + encodeURIComponent(it.id) +
      (p.fmt ? '?fmt=' + encodeURIComponent(p.fmt) : '') + '" ' +
      'class="flex items-center gap-3 rounded-xl border border-zinc-800 bg-zinc-900/60 p-3 transition hover:border-brand-500/50 hover:bg-zinc-900">' +
      '<span class="relative h-16 w-11 shrink-0 overflow-hidden rounded-md bg-zinc-800">' +
      '<img src="/cover/' + encodeURIComponent(it.id) + '" alt="" loading="lazy" class="h-full w-full object-cover" onerror="this.remove()">' +
      '</span>' +
      '<span class="min-w-0 flex-1">' +
      '<span class="block truncate text-sm font-medium">' + esc(p.title) + '</span>' +
      '<span class="mt-0.5 block truncate text-xs text-zinc-500">' + esc(p.authors || "") +
      (p.pct != null ? " · " + pct + "%" : "") + '</span>' +
      '<span class="mt-2 block h-1 overflow-hidden rounded bg-zinc-800">' +
      '<span class="block h-1 rounded bg-brand-500" style="width:' + pct + '%"></span></span>' +
      '</span></a>';
  }).join("");

  strip.classList.remove("hidden");
})();