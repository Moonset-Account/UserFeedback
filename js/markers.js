// markers.js — 私密标记词族与“外发字节”扫描器（零依赖，浏览器 / Node 共用同一份实现）
//
// 本题全部数据均为随题合成的本地样例，不连接飞书、不访问任何外部服务。
// 题面口径：导出 HTML 与打印所用外发字节中，“私密标记”出现次数必须始终为 0。
// 屏幕稿（含内部批注、隐藏补充区、<template> 与 HTML 注释）允许保留这些标记，
// 但它们只能存在于“屏幕源数据”一侧，永远不能进入导出/打印字节。

// 标准私密标记：每个内部批注组恰好携带 1 个；隐藏补充区与模板/注释各有独立编号。
// 形如：[[私密标记:PRIV-20261108-0001]]、[[私密标记:PRIV-SUP-20261108-01]]
// 编号段允许 3 位以上字母数字（如 SUP/TPL/COMMENT 与日期数字段）。
export const PRIVATE_MARKER_RE = /\[\[私密标记:PRIV-[0-9A-Z]{3,}(?:-[0-9A-Z]+)*\]\]/g;

// 题面使用的中文标记词面。标准标记内部包含该词，因此统计该子串即可得到题面口径的次数。
export const PRIVATE_LABEL = '私密标记';

// 防御性词表：除标准标记外，外发产物中也不得出现这些内部通道痕迹。
// 注意：核验面板、测试与文档中可以出现这些词（它们不属于外发导出通道）。
export const FORBIDDEN_PATTERNS = [
  { id: 'canonical-marker', re: PRIVATE_MARKER_RE },
  { id: 'internal-ascii-token', re: /INTERNAL-ONLY-MARKER/g },
  { id: 'private-attr-token', re: /data-private-marker/g },
];

/**
 * 统计 needle 在 haystack 中的出现次数（重叠不计，needle 为空返回 0）。
 * 用 indexOf 而不是正则，保证中文词面统计不受正则状态影响。
 * @param {string} haystack
 * @param {string} needle
 * @returns {number}
 */
export function countSubstring(haystack, needle) {
  if (!needle) return 0;
  let count = 0;
  let index = haystack.indexOf(needle);
  while (index !== -1) {
    count += 1;
    index = haystack.indexOf(needle, index + needle.length);
  }
  return count;
}

/**
 * 扫描一段外发字节（字符串或 UTF-8 字节），返回可序列化的核验报告。
 * 该函数是纯函数：不触碰 DOM、不发起网络请求。
 *
 * @param {string|Uint8Array|ArrayBuffer} input
 * @returns {{
 *   clean: boolean,
 *   markerCount: number,
 *   labelCount: number,
 *   byteLength: number,
 *   forbiddenHits: Array<{id:string,count:number,samples:string[]}>,
 *   scannedAt: string
 * }}
 */
export function scanOutboundBytes(input) {
  let text;
  let byteLength;
  if (typeof input === 'string') {
    text = input;
    byteLength = new TextEncoder().encode(text).length;
  } else {
    const bytes = input instanceof ArrayBuffer ? new Uint8Array(input) : input;
    byteLength = bytes.byteLength;
    text = new TextDecoder('utf-8', { fatal: false }).decode(bytes);
  }

  PRIVATE_MARKER_RE.lastIndex = 0;
  const markerMatches = Array.from(text.matchAll(PRIVATE_MARKER_RE), (m) => m[0]);
  const markerCount = markerMatches.length;
  const labelCount = countSubstring(text, PRIVATE_LABEL);

  const forbiddenHits = [];
  for (const pattern of FORBIDDEN_PATTERNS) {
    pattern.re.lastIndex = 0;
    const hits = Array.from(text.matchAll(pattern.re), (m) => m[0]);
    if (hits.length > 0) {
      forbiddenHits.push({
        id: pattern.id,
        count: hits.length,
        samples: hits.slice(0, 3),
      });
    }
  }

  const clean = markerCount === 0 && labelCount === 0 && forbiddenHits.length === 0;

  return {
    clean,
    markerCount,
    labelCount,
    byteLength,
    forbiddenHits,
    scannedAt: new Date().toISOString(),
  };
}

/**
 *  fail-closed 守卫：公开导出构建完成后调用；一旦发现任何私密痕迹立即抛错，
 *  绝不让污染字节进入下载或打印通道。
 * @param {string} html
 * @returns {{clean:true, markerCount:0, labelCount:0, byteLength:number}}
 */
export function assertPublicBytesClean(html) {
  const report = scanOutboundBytes(html);
  if (!report.clean) {
    const detail = report.forbiddenHits
      .map((h) => `${h.id}×${h.count}`)
      .concat(report.labelCount > 0 ? [`${PRIVATE_LABEL}×${report.labelCount}`] : [])
      .join(', ');
    throw new Error(`公开导出字节未通过数据最小化核验，已中止外发（${detail}）`);
  }
  return report;
}
