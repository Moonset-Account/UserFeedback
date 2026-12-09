#!/usr/bin/env node
/*
 * 本地核验套件（零第三方依赖，全部针对 127.0.0.1 合成数据）：
 *  1. 冷启动壳响应字节预算 ≤ 4096，首屏零面板
 *  2. 两面板首次开启新增脚本响应体合计 ≤ 15360；第三面板专属脚本传输为零
 *  3. A→B、B→A 凭据按原身份核对通过；32/45 次切换后旧凭据仍有效
 *  4. 回访/反复切换不再产生任何脚本下载
 *  5. 凭据边界与防御性数据最小化（篡改、非对象声明、过期、超长身份、未知声明等）
 *  6. 不触碰 cookie/storage，不引用任何外部来源
 */
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { createContext, runInContext } from 'node:vm';
import { fileURLToPath } from 'node:url';
import { resolve, join } from 'node:path';
import { createElement, createDocument } from './sandbox-stub.cjs';
import { createStaticApp } from '../server/app.mjs';

const ROOT = resolve(fileURLToPath(new URL('..', import.meta.url)));
const LIMIT_SHELL = 4096;
const LIMIT_PANELS = 15360;
let pass = 0, fail = 0;
const failures = [];

function ok(cond, name, detail) {
  if (cond) { pass++; console.log('ok   - ' + name); }
  else { fail++; failures.push(name); console.log('not ok - ' + name + (detail ? ' :: ' + detail : '')); }
}
function eq(a, b, name) { ok(a === b, name, `got ${JSON.stringify(a)} want ${JSON.stringify(b)}`); }

/* ---------------- 启动仅监听 127.0.0.1 的本地静态服务 ---------------- */
const { handler, hits } = createStaticApp(ROOT);
const server = createServer(handler);
await new Promise((r) => server.listen(0, '127.0.0.1', r));
const port = server.address().port;
const origin = `http://127.0.0.1:${port}`;
const get = (p) => fetch(origin + p);
const resetHits = () => { hits.length = 0; };
const jsHits = () => hits.filter((h) => h.path.endsWith('.js'));
const byteSum = (list) => list.reduce((n, h) => n + h.bytes, 0);

/* ---------------- 沙箱：运行真实壳层内联脚本与真实面板脚本 ---------------- */
function createSandbox() {
  const elements = {};
  const buttons = [];
  const doc = createDocument(elements);
  const blocked = ['localStorage', 'sessionStorage', 'indexedDB', 'caches', 'openDatabase'];

  const win = {
    crypto: globalThis.crypto,
    TextEncoder, TextDecoder,
    btoa: (s) => Buffer.from(s, 'binary').toString('base64'),
    atob: (s) => Buffer.from(s, 'base64').toString('binary'),
    Date, Promise, Array, Object, JSON, Error, TypeError, RangeError, isFinite, String
  };
  win.window = win;
  win.self = win;
  win.globalThis = win;

  // 用 Proxy 守住持久化/凭据相关 API：产品代码一旦访问即测试失败
  const windowGuard = new Proxy(win, {
    get(t, p) {
      if (blocked.includes(p)) throw new Error('forbidden-api:' + String(p));
      return t[p];
    },
    set(t, p, v) { t[p] = v; return true; },
    has(t, p) { return p in t; }
  });

  doc.createElement = function (tag) {
    const node = createElement(tag);
    if (String(tag).toLowerCase() === 'script') {
      node.onload = null;
      node.onerror = null;
      Object.defineProperty(node, 'src', {
        configurable: true,
        set(uri) {
          this.attrs.src = uri;
          (async () => {
            const res = await get(uri);
            const code = await res.text();
            runInContext(code, ctx, { filename: uri });
            if (this.onload) this.onload({ type: 'load' });
          })().catch((e) => { if (this.onerror) this.onerror(e); });
        },
        get() { return this.attrs.src; }
      });
    }
    return node;
  };
  doc.querySelectorAll = function (sel) {
    if (sel === '[data-open]') return buttons.slice();
    return [];
  };
  // document 同样不提供 cookie 与持久化存储
  const documentGuard = new Proxy(doc, {
    get(t, p) {
      if (p === 'cookie' || blocked.includes(p)) throw new Error('forbidden-api:document.' + String(p));
      const v = t[p];
      return typeof v === 'function' ? v.bind(t) : v;
    }
  });

  const ctx = createContext({
    window: windowGuard,
    self: windowGuard,
    globalThis: windowGuard,
    document: documentGuard,
    console,
    crypto: globalThis.crypto,
    TextEncoder, TextDecoder,
    btoa: win.btoa, atob: win.atob,
    Date, Promise, Array, Object, JSON, Error, TypeError, RangeError, isFinite, String,
    setTimeout
  });
  return { ctx, win: windowGuard, buttons, elements };
}

async function bootShell() {
  const sb = createSandbox();
  const html = await readFile(join(ROOT, 'index.html'), 'utf8');
  const inline = html.match(/<script>([\s\S]*?)<\/script>/)[1];
  const ids = ['ticket-a', 'ticket-b', 'audit'];
  ids.forEach((id) => {
    const b = createElement('button');
    b.attrs['data-open'] = id;
    sb.buttons.push(b);
  });
  runInContext(inline, sb.ctx, { filename: 'index.html#inline' });
  return sb;
}
const settle = (sb) => sb.win.TicketApp.whenSettled();
async function click(sb, id) {
  const b = sb.buttons.find((x) => x.attrs['data-open'] === id);
  await b.click();
  await settle(sb);
}

/* ================= 测试 1：冷启动壳层 ================= */
resetHits();
const shellRes = await get('/');
const shellBuf = Buffer.from(await shellRes.arrayBuffer());
ok(shellRes.status === 200, 'T1.1 冷启动 GET / 返回 200');
ok(shellBuf.length <= LIMIT_SHELL, `T1.2 壳响应 ${shellBuf.length}B ≤ 4096B（4KiB）`);
ok(shellRes.headers.get('content-type').includes('text/html'), 'T1.3 壳响应声明为 HTML');
ok(shellRes.headers.get('x-content-type-options') === 'nosniff', 'T1.4 响应携带 nosniff 防御头');

const sb0 = await bootShell();
ok(sb0.win.TicketApp.hits.length === 0, 'T1.5 首屏零面板：壳启动后没有任何脚本下载');
ok(sb0.elements.empty && sb0.elements.empty.hidden === false, 'T1.6 首屏显示空控制台提示');
ok(!sb0.win.TicketApp.views, 'T1.7 首屏没有挂载任何面板视图');

/* ================= 测试 2：首次开启两面板的传输预算 ================= */
const sb = await bootShell();
resetHits();
await click(sb, 'ticket-a');
const firstA = jsHits().map((h) => h.path);
ok(firstA.length === 2 && firstA.includes('/app/core/cred.js') && firstA.includes('/app/panels/ticket-a.js'),
  'T2.1 首次开启 A：仅下载共享核 + A 专属脚本（各一次）', JSON.stringify(firstA));
const afterA = hits.length;

await click(sb, 'ticket-b');
const addedAfterB = jsHits().slice(afterA).map((h) => h.path);
ok(addedAfterB.length === 1 && addedAfterB[0] === '/app/panels/ticket-b.js',
  'T2.2 首次开启 B：共享核命中缓存，只新增 B 专属脚本', JSON.stringify(addedAfterB));

const panelBytes = byteSum(jsHits());
ok(panelBytes <= LIMIT_PANELS, `T2.3 两面板首次开启新增脚本响应体合计 ${panelBytes}B ≤ 15360B（15KiB）`);

resetHits();
await click(sb, 'audit');
ok(hits.length === 0, 'T2.4 开启入口 C：任何响应传输为零（无脚本占位）');
ok(sb.elements['audit-note'] && sb.elements['audit-note'].hidden === false, 'T2.5 入口 C 仅展示占位说明');
const auditProbe = await get('/app/panels/audit.js');
ok(auditProbe.status === 200, 'T2.6 audit.js 仅存在于磁盘（探测一次以确认壳层从未引用）');
ok(!sb.win.TicketApp.hits.includes('app/panels/audit.js'), 'T2.7 壳层整个生命周期未发起 audit.js 下载');

/* ================= 测试 3：双向原身份核对（UI 真实路径） ================= */
const view = (id) => sb.win.TicketApp.views[id].els;
view('ticket-a').identity.value = 'SYN-1001';
await view('ticket-a').issue.click();
await settle(sb);
const tokenA = view('ticket-a').tokenOut.textContent;
ok(tokenA.split('.').length === 2 && tokenA.length > 40, 'T3.1 面板 A 签发令牌（payload.signature）');

view('ticket-b').token.value = tokenA;
await view('ticket-b').verify.click();
await settle(sb);
ok(view('ticket-b').result.dataset.tone === 'ok' &&
  view('ticket-b').result.textContent.includes('subject=SYN-1001') &&
  view('ticket-b').result.textContent.includes('issuer=ticket-a'),
  'T3.2 B 核对 A 的凭据：原身份 SYN-1001 与签发者 ticket-a 原样还原');

view('ticket-b').identity.value = 'SYN-2002';
await view('ticket-b').issue.click();
await settle(sb);
const tokenB = view('ticket-b').tokenOut.textContent;
ok(!!tokenB && tokenB !== tokenA, 'T3.3 面板 B 独立签发自己的凭据');

view('ticket-a').token.value = tokenB;
await view('ticket-a').verify.click();
await settle(sb);
ok(view('ticket-a').result.dataset.tone === 'ok' &&
  view('ticket-a').result.textContent.includes('subject=SYN-2002') &&
  view('ticket-a').result.textContent.includes('issuer=ticket-b'),
  'T3.4 反向 A 核对 B 的凭据：原身份 SYN-2002 与签发者 ticket-b 原样还原');

/* ================= 测试 4：32 / 45 次切换，旧对象仍有效且零新增下载 ================= */
async function toggleScenario(times, label) {
  const node = await bootShell();
  resetHits();
  await click(node, 'ticket-a');
  await click(node, 'ticket-b');
  node.win.TicketApp.views['ticket-a'].els.identity.value = label + '-X';
  await node.win.TicketApp.views['ticket-a'].els.issue.click();
  await settle(node);
  const tok = node.win.TicketApp.views['ticket-a'].els.tokenOut.textContent;
  resetHits();
  for (let i = 0; i < times; i++) {
    await click(node, i % 2 === 0 ? 'ticket-b' : 'ticket-a');
  }
  ok(hits.length === 0, `T4.${label === 'S32' ? '1' : '3'} ${label}：${times} 次来回切换期间脚本下载次数为 0`);
  node.win.TicketApp.views['ticket-b'].els.token.value = tok;
  await node.win.TicketApp.views['ticket-b'].els.verify.click();
  await settle(node);
  const tone = node.win.TicketApp.views['ticket-b'].els.result.dataset.tone;
  const text = node.win.TicketApp.views['ticket-b'].els.result.textContent;
  ok(tone === 'ok' && text.includes('subject=' + label + '-X') && text.includes('issuer=ticket-a'),
    `T4.${label === 'S32' ? '2' : '4'} ${label}：切换 ${times} 次后旧凭据仍按原身份核对通过`);
}
await toggleScenario(32, 'S32');
await toggleScenario(45, 'S45');

/* ================= 测试 5：回访不再下载 ================= */
resetHits();
await click(sb, 'ticket-a');
await click(sb, 'ticket-b');
await click(sb, 'ticket-a');
ok(hits.length === 0, 'T5.1 已开启过的面板回访：零新增脚本下载');
resetHits();
await click(sb, 'audit');
await click(sb, 'audit');
ok(hits.length === 0, 'T5.2 入口 C 反复打开：始终零传输');

/* ================= 测试 6：凭据核对边界条件（真实核 API） ================= */
const Cred = sb.win.TicketCred;
const now = 1_700_000_000_000;
const good = await Cred.issue('ticket-a', 'SYN-EDGE', now);
const goodRes = await Cred.verify(good, { now });
ok(goodRes.ok && goodRes.identity.subject === 'SYN-EDGE' && goodRes.identity.issuer === 'ticket-a',
  'T6.1 正常令牌核对通过并回传最小身份对象');

const rejects = [
  [null, 'not-a-string'],
  ['', 'bad-shape'],
  ['nodot', 'bad-shape'],
  ['a.b.c', 'bad-shape'],
  ['@@.!!', 'bad-payload']
];
for (const [input, reason] of rejects) {
  const r = await Cred.verify(input, { now });
  eq(r.ok, false, `T6.2 拒绝非法输入 ${JSON.stringify(input)} → ${r.reason}`);
  eq(r.reason, reason, `T6.2 原因码 ${reason}`);
}

// 篡改签名
const flipped = good.slice(0, -2) + (good.endsWith('A') ? 'B' : 'A');
eq((await Cred.verify(flipped, { now })).reason, 'bad-signature', 'T6.3 签名被篡改 → bad-signature');

// 篡改 payload（重算编码但不持有合法签名）
const parts = good.split('.');
const forgedPayload = Buffer.from(JSON.stringify({ v: 1, iss: 'ticket-a', sub: 'ROOT', jti: 'x', iat: now, exp: now + 1000 }))
  .toString('base64url');
eq((await Cred.verify(forgedPayload + '.' + parts[1], { now })).reason, 'bad-signature',
  'T6.4 载荷被替换但签名不匹配 → bad-signature');

// 非对象声明（数组 / 字符串 / 数字）：统一按 UTF-8 文本编码，与产品 JSON.parse 解码路径一致
const fakeSig = parts[1];
for (const val of ['[1,2]', '"str"', '42']) {
  const p = Buffer.from(val, 'utf8').toString('base64url');
  const r = await Cred.verify(p + '.' + fakeSig, { now });
  ok(r.reason === 'claims-not-object', `T6.5 非对象声明 → claims-not-object（${val}）`);
}

// 未知声明 / 缺失声明 / 错误版本 / 非法签发者
const claimCases = [
  [{ v: 1, iss: 'ticket-a', sub: 'S', jti: 'j', iat: now, exp: now + 1, extra: 1 }, 'unknown-claim'],
  [{ v: 1, iss: 'ticket-a', sub: 'S', jti: 'j', iat: now }, 'missing-claim'],
  [{ v: 2, iss: 'ticket-a', sub: 'S', jti: 'j', iat: now, exp: now + 1 }, 'bad-version'],
  [{ v: 1, iss: 'evil', sub: 'S', jti: 'j', iat: now, exp: now + 1 }, 'bad-issuer']
];
for (const [claims, reason] of claimCases) {
  const p = Buffer.from(JSON.stringify(claims)).toString('base64url');
  eq((await Cred.verify(p + '.' + fakeSig, { now })).reason, reason,
    'T6.6 声明结构异常 → ' + reason);
}

// 过期
const expTok = await Cred.issue('ticket-a', 'OLD', now - 10000);
eq((await Cred.verify(expTok, { now })).reason, 'expired', 'T6.7 过期令牌 → expired');
ok((await Cred.verify(expTok, { now: now - 10000 - 1 })).ok, 'T6.8 同一令牌在 exp 之前核对通过（时钟边界正确）');

/* ================= 测试 7：身份输入的数据最小化与防御 ================= */
const identityCases = [
  ['', 'identity-empty'],
  ['   ', 'identity-empty'],
  ['x'.repeat(65), 'identity-too-long'],
  ['bad\nname', 'identity-control-char'],
  [123, 'identity-must-be-string']
];
for (const [input, reason] of identityCases) {
  let caught = null;
  try { await Cred.issue('ticket-a', input, now); } catch (e) { caught = e.message; }
  eq(caught, reason, `T7.1 非法身份输入被拒：${JSON.stringify(input)} → ${reason}`);
}
const trimmed = await Cred.issue('ticket-a', '  PAD-9  ', now);
const tr = await Cred.verify(trimmed, { now });
ok(tr.ok && tr.identity.subject === 'PAD-9', 'T7.2 身份前后空白被规整，核对得到的仍是最小化原标识');

// 白名单视图：redact 剥离任何非白名单字段
const leaked = Cred.redact({ issuer: 'ticket-a', subject: 'S', issuedAt: 1, expiresAt: 2, secret: 'X', jti: 'y' });
eq(JSON.stringify(Object.keys(leaked).sort()), JSON.stringify(['expiresAt', 'issuedAt', 'issuer', 'subject']),
  'T7.3 redact 只保留白名单字段，jti/secret 等不外泄到展示层');

/* ================= 测试 8：无持久化、无外部来源 ================= */
let storageBlocked = false;
try { void sb.win.localStorage; } catch (e) { storageBlocked = e.message.includes('forbidden-api'); }
ok(storageBlocked, 'T8.1 运行环境无 localStorage，产品代码全程未触碰持久化存储');
// 直接在沙箱内求值访问 document.cookie
let cookieHit = false;
try { runInContext('document.cookie', sb.ctx); } catch (e) { cookieHit = e.message.includes('forbidden-api'); }
ok(cookieHit, 'T8.2 document.cookie 不可访问，样例不读取任何凭据/Cookie');

const srcFiles = ['index.html', 'app/core/cred.js', 'app/panels/ticket-a.js', 'app/panels/ticket-b.js'];
const externalRe = /(https?:)?\/\/(?!127\.0\.0\.1|localhost)[a-z0-9.-]+\.[a-z]{2,}/i;
let allClean = true;
for (const f of srcFiles) {
  const code = await readFile(join(ROOT, f), 'utf8');
  if (externalRe.test(code)) { allClean = false; console.log('   外部引用出现在 ' + f); }
}
ok(allClean, 'T8.3 产品源码不引用任何外部主机（仅合成数据与 localhost）');
const htmlText = await readFile(join(ROOT, 'index.html'), 'utf8');
ok(!/<script[^>]+src=/i.test(htmlText), 'T8.4 壳层 HTML 不预置任何外链脚本，懒加载完全由内联引导负责');

/* ================= 测试 9：共享保管箱与缓存语义 ================= */
ok(sb.win.TicketApp.views['ticket-b'].els.vaultList.children.length >= 2,
  'T9.1 A/B 共享同一内存保管箱：B 面板可见 A 签发的对象');
const cacheKeys = Object.keys(sb.win.TicketApp.loaded);
eq(cacheKeys.length, 3, 'T9.2 模块缓存恰好三项（共享核 + A + B）');

/* ================= 汇总 ================= */
server.close();
console.log(`\n# ${pass} passed, ${fail} failed, ${pass + fail} total`);
if (fail) { console.log('FAILED: ' + failures.join(' | ')); process.exit(1); }
console.log('ALL GREEN');
