/* core.js — 拼版夹的清单校验、地址解析、资源去重与会话状态机。
 * 浏览器页面与 Node 测试共用这一份实现（UMD，无第三方依赖）。
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.PasteCore = factory();
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  var COVER_BUDGET = 6144; // 三次 2048 字节封面
  var BODY_BUDGET = 6144;  // 三份 2048 字节正文

  /* ---------------- 字节与哈希 ---------------- */

  var encoder = typeof TextEncoder !== 'undefined' ? new TextEncoder() : null;
  var decoder = typeof TextDecoder !== 'undefined' ? new TextDecoder() : null;

  function utf8Bytes(str) {
    if (encoder) return encoder.encode(str);
    var out = [];
    for (var i = 0; i < str.length; i++) {
      var c = str.charCodeAt(i);
      if (c < 0x80) out.push(c);
      else if (c < 0x800) out.push(0xc0 | (c >> 6), 0x80 | (c & 63));
      else out.push(0xe0 | (c >> 12), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63));
    }
    return new Uint8Array(out);
  }

  function decodeUtf8(buffer) {
    if (decoder) return decoder.decode(buffer);
    var bytes = new Uint8Array(buffer);
    var s = '';
    for (var i = 0; i < bytes.length; i++) s += String.fromCharCode(bytes[i]);
    return s;
  }

  /* FNV-1a 32 位，仅用于前端展示与测试断言，不作为安全校验 */
  function hashBytes(bytes) {
    var h = 0x811c9dc5;
    for (var i = 0; i < bytes.length; i++) {
      h ^= bytes[i];
      h = (h + ((h << 1) + (h << 4) + (h << 7) + (h << 8) + (h << 24))) >>> 0;
    }
    return ('0000000' + h.toString(16)).slice(-8);
  }

  function formatBytes(n) {
    if (n < 1024) return n + ' B';
    return (n / 1024).toFixed(2) + ' KiB';
  }

  /* 内容自带的修订标记：正文首行「修订 rN」、封面 <title>「rN · …」。
   * 即使地址索引声称的 rev 正确，正文/封面错配也会被这一步拦下。
   */
  function extractRevMarkers(bodyText, coverBytes) {
    var bodyRev = null;
    var coverRev = null;
    var m = /^修订\s+(r[1-9]\d*)/.exec(String(bodyText || ''));
    if (m) bodyRev = m[1];
    if (coverBytes) {
      var svg = decodeUtf8(coverBytes);
      var t = /<title>\s*(r[1-9]\d*)\s*·/.exec(svg);
      if (t) coverRev = t[1];
    }
    return { bodyRev: bodyRev, coverRev: coverRev };
  }

  /* ---------------- 清单校验 ---------------- */

  var ADDR_RE = /^c[0-9a-f]{6,12}-\d{4}$/;
  var REV_RE = /^r[1-9]\d*$/;
  var SAFE_FILE_RE = /^[A-Za-z0-9._-]+$/;

  function validateManifest(manifest) {
    var errors = [];
    if (!manifest || typeof manifest !== 'object') return ['清单不是对象'];
    if (!Array.isArray(manifest.revisions)) errors.push('revisions 必须是数组');
    if (!Array.isArray(manifest.slots)) errors.push('slots 必须是数组');
    if (errors.length) return errors;

    var revSeen = Object.create(null);
    var addrSeen = Object.create(null);
    manifest.revisions.forEach(function (r, i) {
      if (!r || typeof r.rev !== 'string' || !REV_RE.test(r.rev)) {
        errors.push('revisions[' + i + '].rev 非法');
        return;
      }
      if (typeof r.addr !== 'string' || !ADDR_RE.test(r.addr)) {
        errors.push(r.rev + ': addr 非法');
        return;
      }
      if (typeof r.label !== 'string' || !r.label) errors.push(r.rev + ': 缺少 label');
      if (revSeen[r.rev]) errors.push('修订重复: ' + r.rev);
      if (addrSeen[r.addr]) errors.push('内容地址被多版共用: ' + r.addr);
      revSeen[r.rev] = true;
      addrSeen[r.addr] = true;
    });

    var idSeen = Object.create(null);
    manifest.slots.forEach(function (s, i) {
      var at = 'slots[' + i + ']';
      if (!s || typeof s.id !== 'string' || !s.id) errors.push(at + '.id 非法');
      else if (idSeen[s.id]) errors.push('印位重复: ' + s.id);
      else idSeen[s.id] = true;
      if (!s || typeof s.name !== 'string' || !s.name) errors.push(at + ': 缺少显示名');
      if (!s || typeof s.addr !== 'string') errors.push(at + ': 缺少内容地址');
      else if (!addrSeen[s.addr]) errors.push(at + ': 地址不在 revisions 中 ' + s.addr);
    });

    return errors;
  }

  function manifestMaps(manifest) {
    var revByAddr = Object.create(null);
    var revRecord = Object.create(null);
    manifest.revisions.forEach(function (r) {
      revByAddr[r.addr] = r.rev;
      revRecord[r.rev] = r;
    });
    return { revByAddr: revByAddr, revRecord: revRecord };
  }

  /* ---------------- 资源缓存：同一 URL 只下载一次 ---------------- */

  function BudgetError(message, info) {
    var err = new Error(message);
    err.code = 'budget';
    err.info = info || null;
    return err;
  }

  function createAssetCache(fetchImpl, options) {
    options = options || {};
    var emit = options.onEvent || function () {};
    var limits = {
      cover: options.coverBudget == null ? COVER_BUDGET : options.coverBudget,
      body: options.bodyBudget == null ? BODY_BUDGET : options.bodyBudget
    };
    var done = new Map();
    var inflight = new Map();
    var used = { cover: 0, body: 0 };
    var reserved = { cover: 0, body: 0 };
    var seq = 0;
    var closed = false;
    var stats = { index: newStats(), cover: newStats(), body: newStats() };

    function newStats() { return { requests: 0, bytes: 0, dedupHits: 0, errors: 0, rejected: 0 }; }
    function limitOf(kind) { return Object.prototype.hasOwnProperty.call(limits, kind) ? limits[kind] : null; }

    function record(url, kind) {
      return { url: url, kind: kind, buffer: null, bytes: 0, text: null };
    }

    function download(url, kind) {
      var id = ++seq;
      var st = stats[kind];
      st.requests++;
      var reservedFor = 0;
      emit({ type: 'request', id: id, url: url, kind: kind });
      return Promise.resolve()
        .then(function () { return fetchImpl(url, { cache: 'no-store' }); })
        .then(function (res) {
          if (!res || !res.ok) {
            var status = res ? res.status : '无响应';
            throw new Error('HTTP ' + status + '（' + url + '）');
          }
          var limit = limitOf(kind);
          var declared = null;
          try {
            var h = res.headers && res.headers.get && res.headers.get('content-length');
            if (h != null && h !== '') declared = Number(h);
            if (!isFinite(declared) || declared < 0) declared = null;
          } catch (e) { declared = null; }

          if (limit != null && declared != null && used[kind] + reserved[kind] + declared > limit) {
            st.rejected++;
            if (res.body && typeof res.body.cancel === 'function') {
              try { res.body.cancel(); } catch (e) { /* 忽略取消异常 */ }
            }
            throw BudgetError('封面/正文预算将超出 ' + limit + ' 字节：' + kind + ' 已接收 ' +
              used[kind] + ' B，预留 ' + reserved[kind] + ' B，新响应 ' + declared + ' B（' + url + '）',
              { kind: kind, limit: limit, used: used[kind], reserved: reserved[kind], declared: declared });
          }
          if (limit != null && declared != null) {
            reserved[kind] += declared;
            reservedFor = declared;
          }
          function releaseReservation() {
            if (reservedFor) {
              reserved[kind] -= reservedFor;
              reservedFor = 0;
            }
          }
          return res.arrayBuffer().then(function (buffer) {
            releaseReservation();
            if (closed) throw new Error('资源缓存已关闭');
            var bytes = buffer.byteLength;
            if (limit != null) {
              used[kind] += bytes;
              st.bytes += bytes;
              if (used[kind] > limit) {
                st.rejected++;
                throw BudgetError('实际响应正文超出 ' + limit + ' 字节预算：' + kind + ' 共 ' +
                  used[kind] + ' B（' + url + '）', { kind: kind, limit: limit, used: used[kind] });
              }
            } else {
              st.bytes += bytes;
            }
            var rec = record(url, kind);
            rec.buffer = buffer;
            rec.bytes = bytes;
            done.set(url, rec);
            emit({ type: 'response', id: id, url: url, kind: kind, bytes: bytes });
            return rec;
          }, function (err) {
            releaseReservation();
            throw err;
          });
        })
        .catch(function (err) {
          /* 预算拒绝在抛出前已计数，不重复累加 */
          if (!(err && err.code === 'budget')) st.errors++;
          emit({ type: 'error', id: id, url: url, kind: kind, message: String(err && err.message || err),
            code: err && err.code || null });
          throw err;
        });
    }

    return {
      get: function (url, kind) {
        if (closed) return Promise.reject(new Error('资源缓存已关闭'));
        if (done.has(url)) {
          stats[kind].dedupHits++;
          emit({ type: 'hit', url: url, kind: kind });
          return Promise.resolve(done.get(url));
        }
        if (inflight.has(url)) {
          stats[kind].dedupHits++;
          emit({ type: 'join', url: url, kind: kind });
          return inflight.get(url);
        }
        var p = download(url, kind);
        inflight.set(url, p);
        p.catch(function () { /* 调用方处理 */ }).then(function () { inflight.delete(url); });
        return p;
      },
      has: function (url) { return done.has(url); },
      stats: function () {
        return {
          index: clone(stats.index),
          cover: clone(stats.cover),
          body: clone(stats.body),
          limits: { cover: limits.cover, body: limits.body },
          used: { cover: used.cover, body: used.body }
        };
      },
      close: function () { closed = true; }
    };

    function clone(o) {
      var out = {};
      Object.keys(o).forEach(function (k) { out[k] = o[k]; });
      return out;
    }
  }

  /* ---------------- 会话 ---------------- */

  function createSession(options) {
    options = options || {};
    if (options.fetchImpl !== undefined && typeof options.fetchImpl !== 'function') {
      throw new Error('需要 fetch 实现（fetchImpl 必须是函数）');
    }
    var fetchImpl = options.fetchImpl || (typeof fetch === 'function' ? fetch : null);
    if (!fetchImpl) throw new Error('需要 fetch 实现');
    var contentBase = (options.contentBase == null ? 'content' : options.contentBase).replace(/\/+$/, '');
    var now = options.now || function () { return new Date().toISOString(); };
    var maxLog = options.maxLog || 500;
    var listeners = [];
    var log = [];
    var staleIgnored = 0;
    var pending = 0;
    var idleWaiters = [];
    var current = null;
    var revByAddr = Object.create(null);
    var revRecord = Object.create(null);
    var slots = [];
    var byId = Object.create(null);
    var tokenSeq = 0;
    var closed = false;
    var startedAt = null;
    var settledAt = null;

    var cache = createAssetCache(fetchImpl, {
      coverBudget: options.coverBudget,
      bodyBudget: options.bodyBudget,
      onEvent: function (ev) { emit({ type: 'asset', event: ev }); }
    });

    function emit(ev) {
      if (closed && ev.type !== 'disposed') return;
      listeners.slice().forEach(function (fn) {
        try { fn(ev); } catch (e) { /* 监听器互不干扰 */ }
      });
    }

    function pushLog(level, message, extra) {
      var entry = Object.assign({ at: now(), level: level, message: message }, extra || {});
      log.push(entry);
      if (log.length > maxLog) log.shift();
      emit({ type: 'log', entry: entry });
    }

    function snapshot() {
      return {
        manifestRev: current ? (current.manifestRev || null) : null,
        slots: slots.map(function (s) {
          return {
            id: s.id,
            index: s.index,
            name: s.name,
            addr: s.addr,
            rev: s.rev,
            revLabel: s.revLabel,
            phase: s.phase,
            coverBytes: s.coverBytes,
            coverHash: s.coverHash,
            coverSize: s.coverBytes ? s.coverBytes.byteLength : 0,
            coverFile: s.coverFile || null,
            bodyFile: s.bodyFile || null,
            body: s.body,
            error: s.error,
            token: s.token
          };
        }),
        staleIgnored: staleIgnored,
        pending: pending,
        stats: cache.stats(),
        budgets: { cover: COVER_BUDGET, body: BODY_BUDGET },
        log: log.slice(),
        startedAt: startedAt,
        settledAt: settledAt
      };
    }

    function notify() { emit({ type: 'state', state: snapshot() }); }

    function flushIdle() {
      if (pending !== 0 || closed) return;
      settledAt = now();
      var state = snapshot();
      var waiters = idleWaiters.splice(0);
      waiters.forEach(function (fn) { fn(state); });
    }

    function track(promise) {
      pending++;
      return promise.then(function (v) {
        pending--;
        if (pending === 0) flushIdle();
        return v;
      }, function (err) {
        pending--;
        if (pending === 0) flushIdle();
        throw err;
      });
    }

    function whenIdle() {
      if (pending === 0) return Promise.resolve(snapshot());
      return new Promise(function (resolve) { idleWaiters.push(resolve); });
    }

    function indexPath(addr) { return contentBase + '/' + addr + '/index.json'; }
    function assetPath(addr, file) { return contentBase + '/' + addr + '/' + file; }

    function markStale(slot, detail) {
      staleIgnored++;
      pushLog('warn', '丢弃陈旧响应 · ' + slot.id + '（' + detail + '）', { slotId: slot.id, kind: 'stale' });
      notify();
    }

    function failSlot(slot, token, message) {
      if (closed || slot.token !== token) return;
      slot.phase = 'error';
      slot.error = message;
      slot.coverBytes = null;
      slot.coverHash = null;
      slot.coverFile = null;
      slot.bodyFile = null;
      slot.body = null;
      pushLog('error', slot.id + ' 未稳定：' + message, { slotId: slot.id, kind: 'error' });
      notify();
    }

    function applyIndex(slot, addr, expectedRev, token) {
      return cache.get(indexPath(addr), 'index').then(function (rec) {
        if (closed || slot.token !== token || slot.addr !== addr) {
          if (!closed) markStale(slot, '索引返回时印位已换址');
          return null;
        }
        var idx;
        try {
          idx = JSON.parse(decodeUtf8(rec.buffer));
        } catch (e) {
          failSlot(slot, token, '内容地址索引不是合法 JSON');
          return null;
        }
        if (!idx || typeof idx.rev !== 'string' || typeof idx.cover !== 'string' || typeof idx.body !== 'string') {
          failSlot(slot, token, '内容地址索引字段不完整');
          return null;
        }
        if (!SAFE_FILE_RE.test(idx.cover) || !SAFE_FILE_RE.test(idx.body)) {
          failSlot(slot, token, '内容地址索引包含非法文件名');
          return null;
        }
        if (idx.rev !== expectedRev) {
          failSlot(slot, token, '地址内容与清单修订不一致（清单 ' + expectedRev + '，地址 ' + idx.rev + '）');
          return null;
        }
        return Promise.all([
          cache.get(assetPath(addr, idx.cover), 'cover'),
          cache.get(assetPath(addr, idx.body), 'body')
        ]).then(function (pair) {
          if (closed || slot.token !== token || slot.addr !== addr) {
            if (!closed) markStale(slot, '封面/正文返回时印位已换址');
            return;
          }
          var coverBytes = new Uint8Array(pair[0].buffer);
          var bodyStr = decodeUtf8(pair[1].buffer);
          var markers = extractRevMarkers(bodyStr, coverBytes);
          if (markers.bodyRev !== expectedRev || markers.coverRev !== expectedRev) {
            failSlot(slot, token, '内容自述修订与清单不一致（正文 ' + (markers.bodyRev || '无') +
              '，封面 ' + (markers.coverRev || '无') + '，清单 ' + expectedRev + '）');
            return;
          }
          slot.coverBytes = coverBytes;
          slot.coverHash = hashBytes(coverBytes);
          slot.coverFile = idx.cover;
          slot.bodyFile = idx.body;
          slot.body = bodyStr;
          slot.phase = 'stable';
          slot.error = null;
          pushLog('info', slot.id + ' 稳定 · ' + slot.rev + ' · ' + slot.name, { slotId: slot.id, kind: 'stable' });
          notify();
        });
      });
    }

    function startSlot(slot, addr, rev, revLabel, reason) {
      var token = ++tokenSeq;
      slot.token = token;
      slot.addr = addr;
      slot.rev = rev;
      slot.revLabel = revLabel;
      slot.phase = 'pending';
      slot.error = null;
      slot.coverBytes = null;
      slot.coverHash = null;
      slot.coverFile = null;
      slot.bodyFile = null;
      slot.body = null;
      pushLog('info', slot.id + ' 取件 · ' + rev + ' · ' + addr + (reason ? '（' + reason + '）' : ''),
        { slotId: slot.id, kind: 'dispatch' });
      track(Promise.resolve().then(function () {
        return applyIndex(slot, addr, rev, token);
      }).catch(function (err) {
        if (closed) return;
        failSlot(slot, token, String(err && err.message || err));
      }));
      notify();
    }

    function setManifest(manifest, meta) {
      if (closed) return Promise.reject(new Error('会话已关闭'));
      var errors = validateManifest(manifest);
      if (errors.length) {
        var msg = '清单校验失败：' + errors.join('；');
        pushLog('error', msg, { kind: 'manifest' });
        var err = new Error(msg);
        err.errors = errors;
        return Promise.reject(err);
      }

      var maps = manifestMaps(manifest);
      revByAddr = maps.revByAddr;
      revRecord = maps.revRecord;
      var previous = current;
      current = manifest;

      var nextSlots = [];
      var started = 0;
      var reused = 0;
      manifest.slots.forEach(function (s, i) {
        var slot = byId[s.id];
        if (!slot) {
          slot = { id: s.id, index: i, name: s.name, addr: null, rev: null, revLabel: null,
            phase: 'idle', token: 0, coverBytes: null, coverHash: null, body: null, error: null };
          byId[s.id] = slot;
        }
        slot.index = i;
        slot.name = s.name;
        var rev = revByAddr[s.addr];
        var revLabel = revRecord[rev] && revRecord[rev].label || '';
        slot.revLabel = revLabel;
        var changed = slot.addr !== s.addr;
        var revChanged = slot.phase !== 'idle' && slot.rev != null && slot.rev !== rev;
        slot.rev = rev;
        nextSlots.push(slot);
        if (changed || revChanged || slot.phase === 'idle' || slot.token === 0) {
          if (slot.token) slot.token = 0; // 旧请求立即失效
          startSlot(slot, s.addr, rev, revLabel, changed && previous ? '换址' : (revChanged ? '换修订' : '首次'));
          started++;
        } else {
          reused++;
        }
      });

      var kept = Object.create(null);
      nextSlots.forEach(function (s) { kept[s.id] = true; });
      Object.keys(byId).forEach(function (id) {
        if (!kept[id]) {
          if (byId[id].token) byId[id].token = 0;
          delete byId[id];
        }
      });

      slots = nextSlots;
      if (startedAt === null) startedAt = now();
      settledAt = null;
      pushLog('info', '载入清单 ' + (manifest.manifestRev || '?') + ' · ' + manifest.slots.length +
        ' 印位 · 新取件 ' + started + ' · 沿用 ' + reused + (meta && meta.reason ? '（' + meta.reason + '）' : ''),
        { kind: 'manifest' });
      notify();
      return whenIdle();
    }

    function retryFailed() {
      var failed = slots.filter(function (s) { return s.phase === 'error'; });
      failed.forEach(function (s) {
        startSlot(s, s.addr, s.rev, s.revLabel, '重试');
      });
      if (failed.length) {
        settledAt = null;
        pushLog('info', '重试失败印位 ' + failed.length + ' 个', { kind: 'retry' });
        notify();
      }
      return whenIdle();
    }

    function dispose() {
      if (closed) return;
      closed = true;
      slots.forEach(function (s) { s.token = 0; });
      cache.close();
      var waiters = idleWaiters.splice(0);
      var finalState = {
        manifestRev: current ? (current.manifestRev || null) : null,
        slots: slots.map(function (s) {
          return { id: s.id, index: s.index, name: s.name, addr: s.addr, rev: s.rev, phase: s.phase };
        }),
        staleIgnored: staleIgnored,
        stats: cache.stats(),
        disposed: true
      };
      waiters.forEach(function (fn) { fn(finalState); });
      emit({ type: 'disposed', state: finalState });
      listeners.length = 0;
    }

    return {
      setManifest: setManifest,
      whenIdle: whenIdle,
      retryFailed: retryFailed,
      snapshot: snapshot,
      subscribe: function (fn) {
        listeners.push(fn);
        return function () {
          var i = listeners.indexOf(fn);
          if (i >= 0) listeners.splice(i, 1);
        };
      },
      dispose: dispose,
      get stats() { return cache.stats(); }
    };
  }

  return {
    COVER_BUDGET: COVER_BUDGET,
    BODY_BUDGET: BODY_BUDGET,
    utf8Bytes: utf8Bytes,
    decodeUtf8: decodeUtf8,
    hashBytes: hashBytes,
    formatBytes: formatBytes,
    extractRevMarkers: extractRevMarkers,
    validateManifest: validateManifest,
    createAssetCache: createAssetCache,
    createSession: createSession,
    indexPath: function (base, addr) { return (base || 'content').replace(/\/+$/, '') + '/' + addr + '/index.json'; },
    ADDR_RE: ADDR_RE
  };
});
