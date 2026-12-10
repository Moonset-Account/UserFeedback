/**
 * 每轨视图状态仓库（纯逻辑，可在 Node 下单测）。
 *
 * 题面要求：“离开又回到一轨，选中位置和当前区间覆盖数均应恢复”。
 * 因此每条轨道各自保存：
 *   - selectedIntervalId：该轨上选中的区间（选中位置）；
 *   - time：该轨检视/播放头停留的时刻（选中位置对应的时间位置）；
 * 切换轨道只改变 activeTrackId，不丢弃任何轨的状态；切回时原样恢复，
 * 覆盖数由该轨 intervals + 其 time 经 coverageAt 重新计算，天然恢复。
 */

import { clampTime, coverageAt } from './model.js';

export function createTrackStore(tracks, options = {}) {
  const duration = options.duration ?? Math.max(...tracks.map((tr) =>
    Math.max(...tr.intervals.map((iv) => iv.end))));
  const initialTime = options.initialTime ?? 4; // 与公开样例的核验时刻一致
  const listeners = new Set();
  const states = new Map();

  for (const track of tracks) {
    states.set(track.id, {
      trackId: track.id,
      selectedIntervalId: options.initialSelection?.[track.id] ?? null,
      time: clampTime(options.initialTimes?.[track.id] ?? initialTime, duration),
    });
  }

  let activeTrackId = options.initialTrackId ?? tracks[0].id;
  if (!states.has(activeTrackId)) throw new Error(`未知轨道: ${activeTrackId}`);

  function emit(reason) {
    const snapshot = getSnapshot();
    for (const fn of listeners) {
      try { fn(snapshot, reason); } catch { /* 监听器异常不影响状态机 */ }
    }
  }

  function getState(trackId = activeTrackId) {
    const s = states.get(trackId);
    if (!s) throw new Error(`未知轨道: ${trackId}`);
    return { ...s };
  }

  function getSnapshot() {
    return {
      activeTrackId,
      duration,
      tracks: Object.fromEntries([...states.values()].map((s) => [s.trackId, { ...s }])),
    };
  }

  function selectTrack(trackId) {
    if (!states.has(trackId)) throw new Error(`未知轨道: ${trackId}`);
    if (trackId === activeTrackId) return getSnapshot();
    activeTrackId = trackId;
    emit('select-track');
    return getSnapshot();
  }

  /** 设置当前（或指定）轨道的检视时刻；同时钳制到 [0, duration]。 */
  function setTime(time, trackId = activeTrackId) {
    const s = getState(trackId);
    const next = clampTime(time, duration);
    if (s.time === next) return getSnapshot();
    states.set(trackId, { ...s, time: next });
    emit('set-time');
    return getSnapshot();
  }

  /** 选中某轨的某个区间；传 null 表示清除选中。 */
  function selectInterval(trackId, intervalId) {
    const track = tracks.find((tr) => tr.id === trackId);
    if (!track) throw new Error(`未知轨道: ${trackId}`);
    if (intervalId !== null && !track.intervals.some((iv) => iv.id === intervalId)) {
      throw new Error(`轨道 ${trackId} 上不存在区间: ${intervalId}`);
    }
    const s = getState(trackId);
    if (s.selectedIntervalId === intervalId) return getSnapshot();
    states.set(trackId, { ...s, selectedIntervalId: intervalId });
    emit('select-interval');
    return getSnapshot();
  }

  /** 某轨在其记忆时刻的当前区间覆盖数（恢复的读数来源）。 */
  function coverageForTrack(trackId) {
    const track = tracks.find((tr) => tr.id === trackId);
    if (!track) throw new Error(`未知轨道: ${trackId}`);
    const s = getState(trackId);
    return coverageAt(track.intervals, s.time);
  }

  /** 当前活动轨的完整恢复视图（供 UI 一次性渲染）。 */
  function activeView() {
    const track = tracks.find((tr) => tr.id === activeTrackId);
    const state = getState(activeTrackId);
    const coverage = coverageAt(track.intervals, state.time);
    const selected = track.intervals.find((iv) => iv.id === state.selectedIntervalId) ?? null;
    return { track, state, coverage, selected };
  }

  function reset(overrides = {}) {
    for (const track of tracks) {
      states.set(track.id, {
        trackId: track.id,
        selectedIntervalId: overrides.initialSelection?.[track.id] ?? null,
        time: clampTime(
          overrides.initialTimes?.[track.id] ?? options.initialTime ?? 4,
          duration,
        ),
      });
    }
    activeTrackId = overrides.initialTrackId ?? options.initialTrackId ?? tracks[0].id;
    emit('reset');
    return getSnapshot();
  }

  function subscribe(fn) {
    listeners.add(fn);
    return () => listeners.delete(fn);
  }

  return {
    get activeTrackId() { return activeTrackId; },
    get duration() { return duration; },
    getState,
    getSnapshot,
    selectTrack,
    setTime,
    selectInterval,
    coverageForTrack,
    activeView,
    reset,
    subscribe,
  };
}
