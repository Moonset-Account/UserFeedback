/*
 * side-core.mjs —— 副页模型：只关心每次确认后 A、B 的最终值
 *
 * 副页不解析编辑过程。它按顺序收到存储事件：
 *  - 值事件（A / B 实际变更，removeItem 时 newValue 为 null）：计一次“实际更改事件”
 *  - 确认结束标记事件：把当前共享存储里的 A、B 读成这一轮的最终状态并归档
 *
 * 由于主校样页“先写值、后写确认结束标记”，确认事件到达时存储已是本轮最终状态，
 * 因此即使某个值事件丢失，副页据确认标记也能读到正确最终值（含 B 缺席 = null）。
 */

import {
  MARKER_A_KEY,
  MARKER_B_KEY,
  classifyStorageEvent,
  parseConfirmRecord,
} from './core.mjs';

export function createSideCore({ storage }) {
  if (!storage) throw new TypeError('createSideCore 需要 storage');

  const rounds = [];
  let receivedValueEvents = 0;
  let pendingValueEvents = 0;
  const lastValueEvents = [];
  let live = readLive();

  function readLive() {
    return { a: storage.getItem(MARKER_A_KEY), b: storage.getItem(MARKER_B_KEY) };
  }

  /** 处理一个存储事件；返回该事件的归档结果（若有）。 */
  function handleEvent(event) {
    const kind = classifyStorageEvent(event);
    if (kind === 'value') {
      receivedValueEvents += 1;
      pendingValueEvents += 1;
      lastValueEvents.push({
        key: event.key,
        newValue: event.newValue === undefined ? null : event.newValue,
      });
      live = readLive();
      return null;
    }
    if (kind === 'confirm') {
      const record = parseConfirmRecord(event.newValue);
      if (!record) return null;
      const final = readLive(); // 以确认时刻的存储为准，天然包含“缺席 = null”
      const entry = {
        round: record.round,
        final: { a: final.a, b: final.b },
        valueEvents: pendingValueEvents,
        txId: record.txId,
        at: record.at,
      };
      rounds.push(entry);
      pendingValueEvents = 0;
      lastValueEvents.length = 0;
      return entry;
    }
    return null;
  }

  /** 重新从存储同步（例如页面刚打开或刷新）。不产生伪轮次。 */
  function resync() {
    live = readLive();
  }

  /** 只清空本页归档列表与计数，不触碰共享存储。 */
  function resetView() {
    rounds.length = 0;
    receivedValueEvents = 0;
    pendingValueEvents = 0;
    lastValueEvents.length = 0;
    live = readLive();
  }

  function snapshot() {
    return {
      rounds: rounds.map((r) => ({ ...r, final: { ...r.final } })),
      totalValueEvents: receivedValueEvents,
      totalConfirmEvents: rounds.length,
      pendingValueEvents,
      live: { ...live },
    };
  }

  return { handleEvent, resync, resetView, snapshot };
}
