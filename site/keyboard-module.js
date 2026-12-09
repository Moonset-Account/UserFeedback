/* 键盘空间导航模块（懒加载，正文预算 <=2048B） */
(function () {
  var H = window.__gridKbd;
  if (!H) { window.__gridLegacyLoaded = (window.__gridLegacyLoaded || 0) + 1; return; }
  if (H.flushed) return;
  window.__gridModuleLoaded = true;
  H.phase = 'ready';
  function cells() { return Array.prototype.slice.call(document.querySelectorAll('[data-cell]')); }
  function ctr(el) {
    var r = el.getBoundingClientRect();
    return { x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height };
  }
  /* 屏幕几何为准：同轴同排/同列、物理方向最近；无候选则停住 */
  function move(key) {
    var cur = document.activeElement;
    if (!cur || !cur.hasAttribute('data-cell')) return false;
    var a = ctr(cur), best = null, bd = Infinity;
    cells().forEach(function (el) {
      if (el === cur) return;
      var b = ctr(el), dx = b.x - a.x, dy = b.y - a.y, ok;
      if (key === 'ArrowRight') ok = dx > 1 && Math.abs(dy) < a.h / 2;
      else if (key === 'ArrowLeft') ok = dx < -1 && Math.abs(dy) < a.h / 2;
      else if (key === 'ArrowDown') ok = dy > 1 && Math.abs(dx) < a.w / 2;
      else ok = dy < -1 && Math.abs(dx) < a.w / 2;
      if (!ok) return;
      var d = Math.abs(dx) + Math.abs(dy);
      if (d < bd) { bd = d; best = el; }
    });
    if (best) best.focus();
    return !!best;
  }
  H.move = move;
  var seq = H.buffer.splice(0, H.buffer.length); /* 完整重放缓冲串 */
  H.replayed = seq.length;
  seq.forEach(move);
  document.addEventListener('keydown', function (e) {
    if (e.key.indexOf('Arrow') === 0) { e.preventDefault(); move(e.key); }
  }, true);
  H.flushed = true;
})();
