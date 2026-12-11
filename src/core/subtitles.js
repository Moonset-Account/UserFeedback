// 字幕分片合并、名单应用、重叠计算与播放时刻选取。
// 关键边界：名单只作用于结构化的 speaker 字段；cue.text 原样不动，
// 因此台词中与配音者同名的字面词（如正文里的“林岚”）不会被替换。

import { renderInlineHtml } from './markup.js';

export function normalizeCue(raw, sourceUrl) {
  if (!raw || typeof raw !== 'object') {
    throw new Error(`字幕条目不是对象：${sourceUrl}`);
  }
  const id = String(raw.id ?? '').trim();
  const speaker = String(raw.speaker ?? '').trim();
  const text = String(raw.text ?? '');
  const startMs = Number(raw.startMs);
  const endMs = Number(raw.endMs);
  if (!id) throw new Error(`字幕缺少 id：${sourceUrl}`);
  if (!speaker) throw new Error(`字幕 ${id} 缺少结构化 speaker`);
  if (text === '') throw new Error(`字幕 ${id} 正文为空`);
  if (!Number.isFinite(startMs) || !Number.isFinite(endMs) || endMs <= startMs) {
    throw new Error(`字幕 ${id} 时间区间非法：${raw.startMs} -> ${raw.endMs}`);
  }
  return { id, startMs, endMs, speaker, text, source: sourceUrl };
}

// parts: [{ url, cues: rawCues[] }]；合并后按开始时间、结束时间、id 稳定排序。
// 重叠条目全部保留，不做裁剪或合并。
export function mergeCueParts(parts) {
  const cues = [];
  const seenIds = new Set();
  for (const part of parts || []) {
    for (const raw of part.cues || []) {
      const cue = normalizeCue(raw, part.url);
      if (seenIds.has(cue.id)) {
        throw new Error(`字幕 id 重复：${cue.id}`);
      }
      seenIds.add(cue.id);
      cues.push(cue);
    }
  }
  cues.sort((a, b) => a.startMs - b.startMs || a.endMs - b.endMs || a.id.localeCompare(b.id, 'zh-Hans-CN'));
  return cues;
}

// roster: [{ realName, alias, voiceKey? }]。返回带署名代号与安全 HTML 的播放/下载共用视图。
export function applyRoster(cues, roster) {
  const byRealName = new Map();
  for (const entry of roster || []) {
    if (!entry || !entry.realName || !entry.alias) {
      throw new Error('名单条目必须包含 realName 与 alias');
    }
    byRealName.set(String(entry.realName), String(entry.alias));
  }
  const warnings = [];
  const viewCues = (cues || []).map((cue) => {
    const alias = byRealName.get(cue.speaker);
    if (alias === undefined) {
      warnings.push({ cueId: cue.id, speaker: cue.speaker, reason: 'roster-miss' });
      return { ...cue, speakerAlias: '未署名', rosterMatched: false, inlineHtml: renderInlineHtml(cue.text) };
    }
    return { ...cue, speakerAlias: alias, rosterMatched: true, inlineHtml: renderInlineHtml(cue.text) };
  });
  return { cues: viewCues, warnings };
}

// 严格重叠（端点相接不算重叠）。返回所有重叠对及其交集区间。
export function findOverlaps(cues) {
  const pairs = [];
  const list = cues || [];
  for (let i = 0; i < list.length; i += 1) {
    for (let j = i + 1; j < list.length; j += 1) {
      const a = list[i];
      const b = list[j];
      const overlapStart = Math.max(a.startMs, b.startMs);
      const overlapEnd = Math.min(a.endMs, b.endMs);
      if (overlapStart < overlapEnd) {
        pairs.push({ aId: a.id, bId: b.id, overlapStartMs: overlapStart, overlapEndMs: overlapEnd });
      }
    }
  }
  return pairs;
}

// 某播放时刻应当同时显示的字幕（左闭右开）；重叠时返回多条。
export function activeCuesAt(cues, timeMs) {
  const t = Number(timeMs);
  return (cues || []).filter((c) => c.startMs <= t && t < c.endMs);
}

// 数据最小化统计：冷启动外放路径实际拿到的响应字节数（UTF-8）。
export function sumResponseBytes(entries) {
  return (entries || []).reduce((sum, e) => sum + (Number(e.bytes) || 0), 0);
}
