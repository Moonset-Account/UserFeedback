// WebVTT 风格字幕的时间戳与“署名 + 正文”载荷编解码。
// 导出格式：
//   WEBVTT
//   NOTE 场次 ...
//   00:00:00.500 --> 00:00:04.000
//   <v 甲>原始正文（含 <i> 斜体标记与合法姓名字面词）</v>
// 播放模型与下载文件共用同一批 viewCues，解析回读用于一致性核验。

export function pad2(n) {
  return String(n).padStart(2, '0');
}

export function pad3(n) {
  return String(n).padStart(3, '0');
}

export function msToVttTimestamp(ms) {
  const value = Math.max(0, Math.round(Number(ms) || 0));
  const hours = Math.floor(value / 3_600_000);
  const minutes = Math.floor((value % 3_600_000) / 60_000);
  const seconds = Math.floor((value % 60_000) / 1000);
  const millis = value % 1000;
  return `${pad2(hours)}:${pad2(minutes)}:${pad2(seconds)}.${pad3(millis)}`;
}

export function parseTimestamp(input) {
  const raw = String(input ?? '').trim();
  const match = raw.match(/^(?:(\d{1,3}):)?(\d{1,2}):(\d{1,2})[.,](\d{1,3})$/);
  if (!match) {
    throw new Error(`无法解析字幕时间戳：${JSON.stringify(raw)}`);
  }
  const hours = match[1] ? Number(match[1]) : 0;
  const minutes = Number(match[2]);
  const seconds = Number(match[3]);
  const millis = Number(match[4].padEnd(3, '0'));
  if (minutes > 59 || seconds > 59) {
    throw new Error(`字幕时间戳分量越界：${JSON.stringify(raw)}`);
  }
  return ((hours * 60 + minutes) * 60 + seconds) * 1000 + millis;
}

export function buildVtt({ sessionId = '', sessionLabel = '', cues = [] } = {}) {
  const header = [
    'WEBVTT',
    `NOTE session=${sessionId} label=${sessionLabel}`,
    'NOTE 外放署名（甲/乙）由浏览器按最近场次名单解析；正文与斜体原样保留。',
    ''
  ];
  const blocks = [];
  for (const cue of cues) {
    if (!cue || cue.speakerAlias == null) {
      throw new Error('导出失败：存在缺少署名的字幕条目');
    }
    blocks.push(
      `${msToVttTimestamp(cue.startMs)} --> ${msToVttTimestamp(cue.endMs)}`,
      `<v ${cue.speakerAlias}>${cue.text}</v>`,
      ''
    );
  }
  // 头部与第一条 cue 之间必须有空行，否则分块解析会把首条 cue 并入 WEBVTT 头块。
  return `${header.join('\n')}\n${blocks.join('\n')}`;
}

// 解析我们自己导出的 VTT（也兼容普通 VTT 的时间轴与 <v> 署名）。
export function parseVtt(vttText) {
  const text = String(vttText ?? '').replace(/^﻿/, '');
  const blocks = text.split(/\r?\n[ \t]*\r?\n/);
  const cues = [];
  for (const block of blocks) {
    const lines = block.split(/\r?\n/).map((l) => l.trim()).filter((l) => l.length > 0);
    if (lines.length === 0) continue;
    // 先定位时间轴；纯 WEBVTT/NOTE 块没有时间轴，自然跳过（头部与首条粘连时也能正确解析）。
    const timingIndex = lines.findIndex((line) => line.includes('-->'));
    if (timingIndex === -1) continue;
    const [startToken, endToken] = lines[timingIndex].split('-->');
    const startMs = parseTimestamp(startToken.trim().split(/\s+/)[0]);
    const endMs = parseTimestamp(endToken.trim().split(/\s+/)[0]);
    const payload = lines.slice(timingIndex + 1).join('\n');
    const voice = payload.match(/^<v\s+([^>]+)>([\s\S]*)<\/v>$/);
    if (!voice) {
      throw new Error('VTT 载荷缺少 <v 署名> 包裹，无法核验署名一致性');
    }
    cues.push({
      startMs,
      endMs,
      speakerAlias: voice[1].trim(),
      text: voice[2]
    });
  }
  return cues;
}

// 播放视图模型与下载文件回读结果的逐字段一致性。
export function roundTripConsistency(viewCues, vttText) {
  const parsed = parseVtt(vttText);
  const expected = (viewCues || []).map((c) => ({
    startMs: c.startMs,
    endMs: c.endMs,
    speakerAlias: c.speakerAlias,
    text: c.text
  }));
  const mismatches = [];
  if (parsed.length !== expected.length) {
    mismatches.push({ field: 'count', expected: expected.length, actual: parsed.length });
  }
  const count = Math.min(parsed.length, expected.length);
  for (let i = 0; i < count; i += 1) {
    for (const field of ['startMs', 'endMs', 'speakerAlias', 'text']) {
      if (parsed[i][field] !== expected[i][field]) {
        mismatches.push({ index: i, cueId: viewCues[i]?.id, field, expected: expected[i][field], actual: parsed[i][field] });
      }
    }
  }
  return { ok: mismatches.length === 0, mismatches, parsed };
}
