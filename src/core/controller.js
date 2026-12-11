// 试映页控制器（ isomorphic：浏览器与 Node 测试共用）。
//
// 针对题面竞态的不变量：
// 1. 每次换场递增 generation；任何名单回执兑现前校验 generation，
//    旧场次的晚到回执只记录 stale-receipt-discarded，绝不覆盖当前场次。
// 2. 共享字幕正文分片只加载一次并跨场次复用（正文不变）。
// 3. 播放器渲染与公开下载都消费同一个 state.viewCues（由 当前已提交名单 + 共享正文 经
//    applyRoster 构建）；下载不是另一条闭包/缓存路径，因此署名、起止、正文必然一致，
//    且归属最近一次“已提交”的场次。
// 4. 内审专用字幕只有显式调用 enterInternalReview() 才会请求；冷启动/换场路径不触碰。

import { applyRoster, findOverlaps, mergeCueParts } from './subtitles.js';
import { buildVtt, roundTripConsistency } from './vtt.js';
import { bodyHasInternalMarker } from './transport.js';
import { internalRouteFor } from './config.js';

function freshState() {
  return {
    phase: 'idle', // idle | loading | ready | error
    bootError: null,
    manifest: null,
    activeSessionId: null, // 用户最近选择的场次（意图）
    viewSessionId: null, // 当前视图（播放+下载）实际归属的已提交场次
    session: null, // 已提交的场次名单对象
    roster: null,
    generation: 0,
    rosterPending: false,
    sourceCues: [],
    viewCues: [],
    warnings: [],
    overlaps: [],
    consistency: null,
    bundleReady: false,
    bundleError: null,
    staleRejections: 0,
    events: [],
    internal: null, // { url, data, markerHit } | null；退出内审席时清空引用
    internalLoading: false,
    lastExport: null
  };
}

function summarizeRoster(roster) {
  return (roster || []).map((r) => `${r.realName}→${r.alias}`).join('，');
}

export function createController(deps = {}) {
  const transport = deps.transport;
  if (!transport || typeof transport.getJson !== 'function') {
    throw new Error('createController 需要注入 transport（含 getJson）');
  }
  const now = deps.now ?? (() => Date.now());
  const listeners = new Set();
  const eventListeners = new Set();

  let state = freshState();
  let generation = 0;
  let bundlePromise = null;
  const inflight = new Set();

  function subscribe(fn) {
    listeners.add(fn);
    return () => listeners.delete(fn);
  }
  function onEvent(fn) {
    eventListeners.add(fn);
    return () => eventListeners.delete(fn);
  }
  function getState() {
    return state;
  }
  function notify() {
    for (const fn of [...listeners]) {
      try {
        fn(state);
      } catch (error) {
        // 单个 UI 订阅者异常不应打断状态机
        console.error('[controller] listener error', error);
      }
    }
  }
  function emit(type, detail = {}) {
    const event = { seq: state.events.length + 1, at: now(), type, ...detail };
    state.events.push(event);
    if (state.events.length > 300) state.events.shift();
    for (const fn of [...eventListeners]) {
      try {
        fn(event);
      } catch (error) {
        console.error('[controller] event listener error', error);
      }
    }
    notify();
    return event;
  }

  function track(promise) {
    inflight.add(promise);
    promise.finally(() => inflight.delete(promise)).catch(() => {});
    return promise;
  }

  // 等待所有在途请求（包括将被世代守卫丢弃的旧回执）兑现，测试/场景脚本用。
  async function whenIdle(timeoutMs = 5000) {
    const started = now();
    // eslint-disable-next-line no-constant-condition
    while (inflight.size > 0) {
      if (timeoutMs != null && now() - started > timeoutMs) {
        throw new Error(`whenIdle 超时（仍有 ${inflight.size} 个在途请求）`);
      }
      const waiter = new Promise((resolve) => setTimeout(resolve, 10));
      await Promise.race([...inflight, waiter]);
    }
    await Promise.resolve();
    return state;
  }

  async function boot(manifestUrl) {
    state.phase = 'loading';
    state.bootError = null;
    notify();
    try {
      const result = await transport.getJson(manifestUrl);
      state.manifest = result.data;
      if (!state.manifest?.sessions?.length || !state.manifest.external?.sharedCueParts?.length) {
        throw new Error('manifest 缺少 sessions 或 external.sharedCueParts');
      }
      emit('manifest-loaded', {
        url: manifestUrl,
        sessions: state.manifest.sessions.map((s) => s.id)
      });
      const firstId = state.manifest.sessions[0].id;
      // 不 await 名单/字幕完成：场景需要在首份名单回执前换场。
      selectSession(firstId);
      ensureBundle();
      state.phase = 'ready'; // 控制器已启动；具体数据就绪看 bundleReady / rosterPending
      notify();
      return state;
    } catch (error) {
      state.phase = 'error';
      state.bootError = error.message;
      emit('boot-error', { message: error.message });
      notify();
      throw error;
    }
  }

  function findSession(sessionId) {
    return state.manifest?.sessions?.find((s) => s.id === sessionId) ?? null;
  }

  // 换场：只推进“意图世代”，并为目标场次发起名单请求；旧请求回执按世代丢弃。
  function selectSession(sessionId) {
    const sessionRef = findSession(sessionId);
    if (!sessionRef) {
      throw new Error(`未知场次：${sessionId}`);
    }
    generation += 1;
    const myGeneration = generation;
    state.generation = myGeneration;
    state.activeSessionId = sessionId;
    state.rosterPending = true;
    emit('session-switch', { sessionId, generation: myGeneration, label: sessionRef.label });
    notify();
    ensureBundle();
    const rosterPromise = loadRoster(sessionRef, myGeneration);
    track(rosterPromise);
    return rosterPromise;
  }

  const switchSession = selectSession;

  async function loadRoster(sessionRef, myGeneration) {
    try {
      const result = await transport.getJson(sessionRef.rosterUrl);
      const rosterData = result.data;
      if (myGeneration !== generation) {
        state.staleRejections += 1;
        emit('stale-receipt-discarded', {
          sessionId: rosterData?.id ?? sessionRef.id,
          url: sessionRef.rosterUrl,
          receivedGeneration: myGeneration,
          currentGeneration: generation,
          mapping: summarizeRoster(rosterData?.roster)
        });
        return { stale: true, data: rosterData };
      }
      commitRoster(sessionRef, rosterData);
      return { stale: false, data: rosterData };
    } catch (error) {
      if (myGeneration === generation) {
        state.phase = 'error';
        state.bootError = `名单加载失败：${error.message}`;
        emit('roster-error', { sessionId: sessionRef.id, message: error.message });
      }
      throw error;
    } finally {
      if (myGeneration === generation) {
        state.rosterPending = false;
        notify();
      }
    }
  }

  function commitRoster(sessionRef, rosterData) {
    if (!rosterData || !Array.isArray(rosterData.roster)) {
      throw new Error(`场次名单格式非法：${sessionRef.rosterUrl}`);
    }
    state.session = rosterData;
    state.viewSessionId = rosterData.id ?? sessionRef.id;
    state.roster = rosterData.roster;
    emit('roster-committed', {
      sessionId: state.viewSessionId,
      label: rosterData.label ?? sessionRef.label,
      mapping: summarizeRoster(state.roster)
    });
    rebuildView();
  }

  function ensureBundle() {
    if (bundlePromise) return bundlePromise;
    bundlePromise = loadBundle();
    track(bundlePromise);
    return bundlePromise;
  }

  async function loadBundle() {
    const urls = state.manifest.external.sharedCueParts;
    emit('bundle-start', { partCount: urls.length });
    const outcomes = await Promise.allSettled(urls.map((url) => transport.getJson(url)));
    const failure = outcomes.find((o) => o.status === 'rejected');
    if (failure) {
      state.bundleError = failure.reason?.message ?? String(failure.reason);
      state.bundleReady = false;
      bundlePromise = null; // 允许 retryBundle 重新加载
      emit('bundle-error', { message: state.bundleError });
      notify();
      throw failure.reason;
    }
    const parts = outcomes.map((outcome, index) => ({
      url: urls[index],
      cues: outcome.value.data.cues
    }));
    state.sourceCues = mergeCueParts(parts);
    state.overlaps = findOverlaps(state.sourceCues);
    state.bundleReady = true;
    state.bundleError = null;
    emit('bundle-ready', {
      cueCount: state.sourceCues.length,
      overlapPairs: state.overlaps.length,
      partUrls: urls
    });
    rebuildView();
    notify();
    return state.sourceCues;
  }

  function retryBundle() {
    bundlePromise = null;
    return ensureBundle();
  }

  function retryCurrentRoster() {
    const id = state.activeSessionId;
    if (!id) throw new Error('尚无选择的场次');
    state.phase = 'loading';
    state.bootError = null;
    return selectSession(id);
  }

  // 唯一的视图构建点：播放器与下载都从这里取数。
  function rebuildView() {
    if (!state.roster || state.sourceCues.length === 0) {
      state.viewCues = [];
      state.warnings = [];
      state.consistency = null;
      return;
    }
    const { cues, warnings } = applyRoster(state.sourceCues, state.roster);
    state.viewCues = cues;
    state.warnings = warnings;
    const vtt = buildVtt({
      sessionId: state.viewSessionId,
      sessionLabel: state.session?.label ?? '',
      cues
    });
    state.consistency = roundTripConsistency(cues, vtt);
    emit('view-rebuilt', {
      sessionId: state.viewSessionId,
      cueCount: cues.length,
      warnings: warnings.length,
      consistencyOk: state.consistency.ok
    });
  }

  // 公开下载的唯一出口：实时从当前已提交视图生成，不缓存旧场次结果。
  // silent=true 仅供页面预览面板同步内容，不写事件、不触发通知（避免渲染回路）。
  function buildExport(options = {}) {
    const { silent = false } = options;
    if (state.viewCues.length === 0) {
      throw new Error('当前没有可导出的外放字幕（名单或字幕正文尚未就绪）');
    }
    if (state.warnings.length > 0) {
      throw new Error(`存在名单未覆盖的配音者：${state.warnings.map((w) => w.speaker).join('、')}`);
    }
    const content = buildVtt({
      sessionId: state.viewSessionId,
      sessionLabel: state.session?.label ?? '',
      cues: state.viewCues
    });
    const consistency = roundTripConsistency(state.viewCues, content);
    const exportModel = {
      sessionId: state.viewSessionId,
      sessionLabel: state.session?.label ?? '',
      cues: state.viewCues.map((c) => ({
        id: c.id,
        startMs: c.startMs,
        endMs: c.endMs,
        speaker: c.speaker,
        speakerAlias: c.speakerAlias,
        text: c.text
      }))
    };
    state.lastExport = {
      filename: `yuye-xinhao_external_${state.viewSessionId}.vtt`,
      mime: 'text/vtt;charset=utf-8',
      content,
      model: exportModel,
      consistency
    };
    if (!silent) {
      emit('export-built', {
        filename: state.lastExport.filename,
        sessionId: state.viewSessionId,
        cueCount: state.viewCues.length,
        consistencyOk: consistency.ok
      });
    }
    return state.lastExport;
  }

  // 内审席：唯一会请求内审专用字幕的入口，必须由显式 UI 动作/测试调用。
  async function enterInternalReview(sessionId = state.activeSessionId) {
    if (!sessionId) throw new Error('尚未选择场次，无法进入内审席');
    const url = internalRouteFor(sessionId);
    state.internalLoading = true;
    notify();
    try {
      const result = await transport.getJson(url);
      state.internal = {
        url,
        data: result.data,
        markerHit: bodyHasInternalMarker(result.text)
      };
      state.internalLoading = false;
      emit('internal-loaded', {
        sessionId,
        url,
        markerHit: state.internal.markerHit,
        annotations: result.data?.annotations?.length ?? 0
      });
      notify();
      return state.internal;
    } catch (error) {
      state.internalLoading = false;
      emit('internal-error', { sessionId, url, message: error.message });
      notify();
      throw error;
    }
  }

  function exitInternalReview() {
    if (!state.internal) return;
    state.internal = null; // 释放含实名注解的副本引用
    emit('internal-exited');
    notify();
  }

  return {
    subscribe,
    onEvent,
    getState,
    boot,
    selectSession,
    switchSession,
    ensureBundle,
    retryBundle,
    retryCurrentRoster,
    rebuildView,
    buildExport,
    enterInternalReview,
    exitInternalReview,
    whenIdle,
    // 测试/场景辅助
    _internals: { get generation() { return generation; }, inflightCount: () => inflight.size }
  };
}
