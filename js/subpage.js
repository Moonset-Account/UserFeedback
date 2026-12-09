/*!
 * 校样台 · 同源子文档 subpage.html 的行为
 * 每张子页：
 *  1) 自身就是一张可缩放/可直接编辑的“缩略原稿”（文本框即本页草稿）；
 *  2) 草稿按 id 独立写入 localStorage（proofstation:draft:v1:<id>）；
 *  3) 每次（重新）载入都会向父台发送一次 proof:sub-ready，
 *     父台据此统计“首次载入后的额外子文档导航数”；
 *  4) 暴露 window.__SUBPAGE__ 供自动化核验读取/写入草稿与载入信息。
 */
(function () {
  'use strict';

  var Core = globalThis.ProofCore;
  var params = new URLSearchParams(location.search);
  var id = params.get('id') || '';
  var def = Core.PAGE_BY_ID[id];

  var box = document.getElementById('draft-box');
  var pageIdEl = document.getElementById('page-id');
  var titleEl = document.getElementById('page-title');
  var stateEl = document.getElementById('draft-state');
  var savedAtEl = document.getElementById('saved-at');
  var saveBtn = document.getElementById('save-now');

  var NONCE =
    Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10);
  var navEntry =
    (performance.getEntriesByType('navigation') || [])[0] || {};

  /* 本窗口/本文档的自检信息：若子文档被重新导航，脚本会重新执行、nonce 变化。 */
  window.__SUBPAGE__ = {
    id: id,
    nonce: NONCE,
    getText: function () { return box ? box.value : null; },
    setText: function (text, saveNow) {
      if (!box) return false;
      box.value = String(text == null ? '' : text);
      box.dispatchEvent(new Event('input', { bubbles: true }));
      if (saveNow) saveDraft(true);
      return box.value;
    },
    saveNow: function () { return saveDraft(true); },
    getLoadInfo: function () {
      return {
        id: id,
        nonce: NONCE,
        navType: navEntry.type || 'unknown',
        redirectCount: navEntry.redirectCount || 0,
        startTime: navEntry.startTime || 0,
        href: location.href
      };
    }
  };
  window.__docNonce = NONCE;

  function clockText(d) {
    var p = function (n) { return String(n).padStart(2, '0'); };
    return p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
  }

  function postToParent(message) {
    try {
      if (window.parent && window.parent !== window) {
        window.parent.postMessage(message, location.origin);
      } else {
        /* 子页被单独直接打开时，也向自身派发一份，便于手动调试。 */
        window.postMessage(message, location.origin);
      }
    } catch (_) { /* 跨源等异常时静默：父台还有 iframe load 口径计数 */ }
  }

  var readySent = false;
  function announceReady() {
    /* 同一文档实例只报一次；若子文档被重新导航，脚本整体重跑、守卫复位。 */
    if (readySent) return;
    readySent = true;
    postToParent({
      source: 'proof-sub',
      type: 'proof:sub-ready',
      id: id,
      nonce: NONCE,
      navType: navEntry.type || 'unknown',
      href: location.href,
      at: Date.now()
    });
  }

  function announceDraft(state) {
    postToParent({
      source: 'proof-sub',
      type: 'proof:draft-state',
      id: id,
      state: state, // 'editing' | 'saved'
      at: Date.now()
    });
  }

  function setDraftState(text, kind) {
    if (stateEl) {
      stateEl.textContent = text;
      stateEl.dataset.kind = kind || 'idle';
    }
  }

  function storageKey() { return Core.draftKey(id); }

  function readStoredDraft() {
    try {
      var raw = localStorage.getItem(storageKey());
      return raw == null ? null : raw;
    } catch (_) {
      return null;
    }
  }

  function saveDraft(immediate) {
    if (!box || !def) return false;
    try {
      localStorage.setItem(storageKey(), box.value);
    } catch (e) {
      setDraftState('草稿保存失败：本地存储不可用', 'bad');
      announceDraft('error');
      return false;
    }
    var now = new Date();
    if (savedAtEl) savedAtEl.textContent = '最近保存 ' + clockText(now);
    setDraftState('草稿已自动保存', 'ok');
    announceDraft('saved');
    return true;
  }

  var debounceTimer = null;
  function scheduleSave() {
    setDraftState('编辑中…', 'editing');
    announceDraft('editing');
    if (debounceTimer) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(function () { saveDraft(false); }, 250);
  }

  /* ---- 初始化本页 ---- */
  if (!def) {
    if (pageIdEl) pageIdEl.textContent = id || '(缺少 id)';
    if (titleEl) titleEl.textContent = '未知子页';
    if (box) {
      box.value = '未识别的子页 id：' + String(id) + '。请通过校样台打开 subpage.html?id=p1..p7。';
      box.readOnly = true;
    }
    setDraftState('未知子页', 'bad');
    document.documentElement.dataset.subpageId = id || 'unknown';
    /* 仍然发送 ready，让父台统计口径完整（该卡片会在核验中暴露异常）。 */
    setTimeout(announceReady, 0);
    return;
  }

  document.documentElement.dataset.subpageId = id;
  document.title = def.label + ' · ' + def.title;
  if (pageIdEl) pageIdEl.textContent = def.label + ' / ' + def.short;
  if (titleEl) titleEl.textContent = def.title;

  var stored = readStoredDraft();
  if (stored != null) {
    box.value = stored;
    if (savedAtEl) savedAtEl.textContent = '已恢复本地草稿';
    setDraftState('草稿已恢复（来自本页本地存储）', 'ok');
  } else {
    box.value = def.seed;
    saveDraft(false); // 首次打开写入合成初始草稿
    if (savedAtEl) savedAtEl.textContent = '已生成合成初稿';
  }

  box.addEventListener('input', scheduleSave);
  if (saveBtn) {
    saveBtn.addEventListener('click', function () {
      if (debounceTimer) { clearTimeout(debounceTimer); debounceTimer = null; }
      saveDraft(true);
      box.focus();
    });
  }

  /* 页面隐藏 / 关闭前尽量把防抖中的草稿落盘（文本本身始终在 textarea 中）。 */
  function flush() {
    if (debounceTimer) { clearTimeout(debounceTimer); debounceTimer = null; }
    saveDraft(false);
  }
  window.addEventListener('pagehide', flush);
  window.addEventListener('beforeunload', flush);
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'hidden') flush();
  });

  /* 字体/布局稳定后再报 ready，父台等待的是“可交互的子文档”。 */
  if (document.readyState === 'complete') {
    announceReady();
  } else {
    window.addEventListener('load', announceReady, { once: true });
    /* 兜底：load 因任何资源异常未触发时，DOMContentLoaded 后也报一次。 */
    document.addEventListener('DOMContentLoaded', function () {
      setTimeout(announceReady, 0);
    });
  }
})();
