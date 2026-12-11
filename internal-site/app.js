// 内网页面逻辑：完整分析器 + 映射定位 + 幂等/隔离/关映射自检 + 跨端口公开站核验。
import { ReportAnalyzer } from './vendor/analyzer.js';
import { eveningSourceMap } from './data/evening-map.js';
import { morningSourceMap } from './data/morning-map.js';
import { eveningSource } from './data/evening-source.js';
import { morningSource } from './data/morning-source.js';
import {
  eveningSingleReport,
  morningReports,
  shuffledMorningReports,
  wholeIntervalReport,
  splitIntervalReports,
  malformedReports,
} from './data/synthetic-reports.js';

function buildAnalyzer({ disableEveningMapping = false } = {}) {
  const a = new ReportAnalyzer();
  a.registerVersion('evening', {
    sourceMap: eveningSourceMap,
    sourceText: eveningSource,
    mappingEnabled: !disableEveningMapping,
  });
  a.registerVersion('morning', {
    sourceMap: morningSourceMap,
    sourceText: morningSource,
  });
  return a;
}

// ---- 主分析器：晚刊单批 + 晨刊 4 小批乱序到达，再整体重放一遍 ----
const analyzer = buildAnalyzer();
analyzer.ingestReport(eveningSingleReport);
for (const r of shuffledMorningReports) analyzer.ingestReport(r);
analyzer.ingestReport(eveningSingleReport); // 重放 -> duplicate
for (const r of morningReports) analyzer.ingestReport(r); // 重放 -> duplicate

const locations = analyzer.internalLocations();

const locTable = document.getElementById('loc-table');
for (const version of Object.keys(locations).sort()) {
  const entry = locations[version];
  if (entry.located.length === 0) {
    locTable.innerHTML += `<tr><td>${version}</td><td>${entry.status}</td><td colspan="5">—</td></tr>`;
    continue;
  }
  for (const loc of entry.located) {
    locTable.innerHTML += `
      <tr>
        <td>${version}</td>
        <td>${entry.status}</td>
        <td>(${loc.generatedLine}, ${loc.generatedColumn})</td>
        <td><code>${loc.source}</code></td>
        <td>第 ${loc.sourceLine} 行</td>
        <td>${loc.symbol ?? '—'}</td>
        <td>${loc.sampleCount}</td>
      </tr>`;
  }
}

document.getElementById('public-json').textContent =
  JSON.stringify(analyzer.publicExport(), null, 2);

// ---- 自检清单 ----
const checks = [];
function check(label, pass, detail = '') {
  checks.push({ label, pass, detail });
}

// 1. 定位行号与题面期望一致
check(
  '晚刊热点定位到 reader.ts 第 3 行 foldInside',
  locations.evening.status === 'located' &&
  locations.evening.located[0]?.sourceLine === 3 &&
  locations.evening.located[0]?.symbol === 'foldInside',
);
check(
  '晨刊热点定位到 reader.ts 第 9 行 paintInside',
  locations.morning.status === 'located' &&
  locations.morning.located[0]?.sourceLine === 9 &&
  locations.morning.located[0]?.symbol === 'paintInside',
);

// 2. 内部采样计数
check(
  '晚刊内部采样数 624、晨刊 622',
  locations.evening.located[0]?.sampleCount === 624 &&
  locations.morning.located[0]?.sampleCount === 622,
);

// 3. 每版至多一份定位响应
check(
  'internalLocations 每版恰好一个响应对象',
  Object.keys(locations).length === 2 &&
  locations.evening.located.length === 1 &&
  locations.morning.located.length === 1,
);

// 4. 幂等：重放后统计
check(
  '重放报告被识别为 duplicate（accepted=5, replayed=5）',
  analyzer.stats.acceptedReports === 5 && analyzer.stats.replayedReports === 5,
  `accepted=${analyzer.stats.acceptedReports}, replayed=${analyzer.stats.replayedReports}`,
);

// 5. 公开字节在不同拆分/顺序下一致
const aWhole = buildAnalyzer();
aWhole.ingestReport(wholeIntervalReport);
const aSplit = buildAnalyzer();
for (const r of splitIntervalReports) aSplit.ingestReport(r);
const aPoints = buildAnalyzer();
aPoints.ingestReport(eveningSingleReport);
const sig = (x) => Array.from(x.publicBytes()).join(',');
check(
  '整段区间 / 细拆区间 / 点采样的公开字节完全相同',
  sig(aWhole) === sig(aSplit) && sig(aSplit) === sig(aPoints),
);

// 6. 正常顺序 vs 乱序
const aOrdered = buildAnalyzer();
for (const r of morningReports) aOrdered.ingestReport(r);
const aShuffled = buildAnalyzer();
for (const r of shuffledMorningReports) aShuffled.ingestReport(r);
check(
  '晨刊正常顺序与乱序到达的公开字节相同',
  sig(aOrdered) === sig(aShuffled),
);

// 7. 公开导出数据最小化
const pubText = JSON.stringify(analyzer.publicExport());
const leaks = ['624', '622', 'foldInside', 'paintInside', 'reader.ts', 'sampleCount', 'evening', 'morning']
  .filter((secret) => pubText.includes(secret));
check('公开导出不包含任何内部资料', leaks.length === 0, leaks.length ? `泄露: ${leaks.join(', ')}` : '');

// 8. 关闭晚刊映射：不得回退到晨刊源稿
const aDisabled = buildAnalyzer({ disableEveningMapping: true });
aDisabled.ingestReport(eveningSingleReport);
const disabledLoc = aDisabled.internalLocations();
check(
  '关闭晚刊映射后状态为 mapping-disabled 且零定位（不借用晨刊 map）',
  disabledLoc.evening.status === 'mapping-disabled' &&
  disabledLoc.evening.located.length === 0 &&
  !JSON.stringify(disabledLoc.evening).includes('reader.ts'),
);

// 9. 非法报告全部拒收
const aMalformed = buildAnalyzer();
let rejected = 0;
for (const { report } of malformedReports) {
  try {
    aMalformed.ingestReport(report);
  } catch {
    rejected += 1;
  }
}
check(
  `全部 ${malformedReports.length} 份非法报告被拒收且状态不变`,
  rejected === malformedReports.length && aMalformed.stats.acceptedReports === 0,
  `rejected=${rejected}`,
);

// 10. 跨端口探测公开站映射数为零（失败时提示先启动公开站）
async function probePublic(base) {
  const candidates = ['/evening/shell.js.map', '/morning/shell.js.map'];
  let found = 0;
  const detail = [];
  for (const path of candidates) {
    try {
      const res = await fetch(base + path);
      if (res.status === 200) found += 1;
      detail.push(`${path} -> ${res.status}`);
    } catch (err) {
      detail.push(`${path} -> 请求失败: ${err.message}`);
    }
  }
  return { found, detail: detail.join('；') };
}

function renderChecks(extra = []) {
  const ul = document.getElementById('check-list');
  ul.innerHTML = '';
  for (const c of [...checks, ...extra]) {
    const li = document.createElement('li');
    li.innerHTML = `<span class="${c.pass ? 'ok' : 'bad'}">${c.pass ? '✔' : '✘'}</span> ${c.label}` +
      (c.detail ? ` <code>${c.detail}</code>` : '');
    ul.appendChild(li);
  }
}
renderChecks();

async function runProbe() {
  const base = document.getElementById('public-base').value.trim().replace(/\/$/, '');
  const { found, detail } = await probePublic(base);
  renderChecks([{
    label: `外网视角两个生产入口的源码映射数为 0（${base}）`,
    pass: found === 0,
    detail,
  }]);
}

document.getElementById('rerun').addEventListener('click', runProbe);
await runProbe();
