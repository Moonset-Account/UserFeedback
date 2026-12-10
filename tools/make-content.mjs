#!/usr/bin/env node
/* 生成确定性的合成内容：3 个修订、每个含 2048 字节封面与 2048 字节正文，
 * 以及两份发布清单（demo = 37 印位冷开；swap = 其中一处改版换址）。
 * 只写本地文件，不联网。
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..');
const SITE = path.join(ROOT, 'site');

export const REVISIONS = [
  { rev: 'r3', addr: 'c1a2b3c4-0317', code: '青', label: '青版 · 第 3 次改版', cover: 'cover-r03.svg', body: 'body-r03.txt' },
  { rev: 'r7', addr: 'c5d6e7f8-0711', code: '赭', label: '赭版 · 第 7 次改版', cover: 'cover-r07.svg', body: 'body-r07.txt' },
  { rev: 'r12', addr: 'c9a0b1c2-1207', code: '黛', label: '黛版 · 第 12 次改版', cover: 'cover-r12.svg', body: 'body-r12.txt' },
];

const PAD = 'A';

function utf8(s) { return Buffer.byteLength(s, 'utf8'); }

function padTo(s, size, fill) {
  const need = size - utf8(s);
  if (need < 0) throw new Error('超出字节预算: ' + utf8(s));
  return s + fill.repeat(need);
}

function coverSvg(rev, label, addr, i) {
  const hue = [198, 28, 268][i];
  const ink = ['#bfe3f2', '#f3d9b0', '#d8c7f0'][i];
  const lines = [];
  for (let k = 0; k < 5; k++) {
    const a = (i * 37 + k * 53) % 120;
    lines.push(`<path d="M0 ${70 + k * 84} L512 ${140 + k * 72}" stroke="${ink}" stroke-width="${10 + k * 3}" opacity="0.${28 + (a % 40)}"/>`);
  }
  const head =
    `<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="0 0 512 512">` +
    `<title>${rev} · ${label}</title>` +
    `<rect width="512" height="512" fill="hsl(${hue},44%,26%)"/>` +
    lines.join('') +
    `<circle cx="${96 + i * 90}" cy="${300 + i * 30}" r="${74 + i * 12}" fill="${ink}" opacity="0.35"/>` +
    `<text x="24" y="60" fill="${ink}" font-family="monospace" font-size="26">${rev} · ${label}</text>` +
    `<text x="24" y="94" fill="${ink}" font-family="monospace" font-size="16">${addr}</text>` +
    `<text x="24" y="470" fill="${ink}" font-family="monospace" font-size="15">2048-byte cover · synthetic</text>` +
    `<metadata>合成封面，仅用于本地功能与性能验证</metadata>` +
    `<!--pad:`;
  const tail = '--></svg>';
  const cap = 2048;
  const fixed = head + tail;
  if (utf8(fixed) > cap) throw new Error('封面模板超长: ' + utf8(fixed));
  const fill = cap - utf8(fixed);
  return head + PAD.repeat(fill) + tail;
}

function bodyText(rev, label, i) {
  const header = `修订 ${rev} · ${label}\n合成正文 · 2048 字节定长 · 印位顺序与文件名不得串位\n`;
  const words = ['拼版', '印位', '修订', '封面', '台账', '顺序', '显示名', '地址'];
  let s = header;
  let n = 0;
  while (true) {
    const line = `${String(n + 1).padStart(3, '0')} ${words[(n + i) % words.length]}·${words[(n * 3 + i) % words.length]} ` +
      `address=${REVISIONS[i].addr} rev=${rev} file=${REVISIONS[i].body}\n`;
    if (utf8(s + line) > 2048) break;
    s += line;
    n++;
  }
  return padTo(s, 2048, ' ');
}

function writeFile(p, data) {
  fs.mkdirSync(path.dirname(p), { recursive: true });
  fs.writeFileSync(p, data);
}

export function build() {
  const manifestRevs = [];
  REVISIONS.forEach((r, i) => {
    const cover = coverSvg(r.rev, r.label, r.addr, i);
    const body = bodyText(r.rev, r.label, i);
    if (Buffer.byteLength(cover) !== 2048) throw new Error('封面不是 2048 字节: ' + r.rev);
    if (Buffer.byteLength(body) !== 2048) throw new Error('正文不是 2048 字节: ' + r.rev);
    const dir = path.join(SITE, 'content', r.addr);
    writeFile(path.join(dir, r.cover), cover);
    writeFile(path.join(dir, r.body), body);
    writeFile(path.join(dir, 'index.json'), JSON.stringify({
      rev: r.rev,
      label: r.label,
      cover: r.cover,
      body: r.body,
      bytes: { cover: 2048, body: 2048 },
    }, null, 2) + '\n');
    manifestRevs.push({ rev: r.rev, addr: r.addr, label: r.label });
  });

  const names = [];
  const numerals = ['壹', '贰', '叁', '肆', '伍', '陆', '柒', '捌', '玖', '拾', '拾壹', '拾贰'];
  for (const n of numerals) {
    names.push(`卷${n}·扉页`, `卷${n}·内页`, `卷${n}·折页`);
  }
  names.push('附·版权页');
  if (names.length !== 37) throw new Error('印位名称应为 37 个，实际 ' + names.length);

  // 同名不同修订：三处刻意重名，且分配到与首次出现不同的修订
  names[24] = names[0];   // 第 25 位与第 1 位同名
  names[29] = names[8];   // 第 30 位与第 9 位同名
  names[35] = names[0];   // 第 36 位与第 1 位同名

  const addrFor = (i) => {
    if (i === 24) return REVISIONS[1].addr; // 第 25 位 · r7
    if (i === 29) return REVISIONS[0].addr; // 第 30 位 · r3
    if (i === 35) return REVISIONS[2].addr; // 第 36 位 · r12
    return REVISIONS[(i * 2) % 3].addr;
  };

  const slots = names.map((name, i) => ({
    id: `slot-${String(i + 1).padStart(2, '0')}`,
    name,
    addr: addrFor(i),
  }));

  const demo = {
    manifestRev: 'pub-2026-12-11-a',
    note: '冷开 37 个印位；三份内容地址交错引用。',
    revisions: manifestRevs,
    slots,
  };

  const swapSlotIndex = 17; // 第 18 位「卷陆·折页」，旧地址 r7，改到已被大量印位使用的 r3 地址
  const swapSlots = slots.map((s, i) => {
    if (i !== swapSlotIndex) return { ...s };
    return { ...s, addr: REVISIONS[0].addr };
  });
  const swap = {
    manifestRev: 'pub-2026-12-11-b',
    note: '一处改版：第 18 位从旧地址（r7，慢速仍在服务）切到另一已在使用的地址（r3）。',
    switched: {
      slotId: slots[swapSlotIndex].id,
      name: slots[swapSlotIndex].name,
      fromAddr: slots[swapSlotIndex].addr,
      fromRev: 'r7',
      toAddr: REVISIONS[0].addr,
      toRev: 'r3',
    },
    revisions: manifestRevs,
    slots: swapSlots,
  };

  writeFile(path.join(SITE, 'data', 'demo.json'), JSON.stringify(demo, null, 2) + '\n');
  writeFile(path.join(SITE, 'data', 'swap.json'), JSON.stringify(swap, null, 2) + '\n');

  // 验证用清单：同一批印位倒序排列，用于确认 DOM 顺序随清单重排
  const reorder = {
    manifestRev: 'pub-2026-12-11-reorder',
    note: '验证用：与 demo 相同的印位与内容，仅顺序反转。',
    revisions: manifestRevs,
    slots: slots.slice().reverse(),
  };
  writeFile(path.join(SITE, 'data', 'reorder.json'), JSON.stringify(reorder, null, 2) + '\n');

  return { demo, swap, reorder };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const { demo, swap } = build();
  console.log('已生成内容与清单：');
  console.log('  demo.json  ' + demo.slots.length + ' 印位 / ' + demo.revisions.length + ' 修订');
  console.log('  swap.json  改版印位 ' + swap.switched.slotId + ' ' + swap.switched.name);
  REVISIONS.forEach((r) => console.log('  ' + r.addr + '  cover 2048 B / body 2048 B'));
}
