// 印版回执领取台前端逻辑（零依赖，原生 ESM 风格脚本）。
// 核心：两类领取请求分别使用不同的 referrerPolicy，
// 由浏览器在发起请求时据此生成 Referer 头，页面自身不手工设置 Referer（也无法手工设置）。

const FALLBACK_ENDPOINTS = [
  {
    id: 'plate',
    name: '印版端',
    description: '登记在本地的印版回执收件方；要求来源凭据只包含源站（origin）并带末尾斜杠。',
    path: '/api/receipts/plate/claim',
    referrerPolicy: 'origin',
    refererContract: 'origin-with-trailing-slash',
    refererRequired: true
  },
  {
    id: 'anonymous',
    name: '匿名领取端',
    description: '匿名回执收件方；要求请求中完全不出现 Referer 头，页面路径与查询均不得带出。',
    path: '/api/receipts/anonymous/claim',
    referrerPolicy: 'no-referrer',
    refererContract: 'absent',
    refererRequired: false
  }
];

const SYNTHETIC_DRAFT = 'SYN-DRAFT-20261211-001';

const state = {
  endpoints: FALLBACK_ENDPOINTS,
  context: null,
  receipts: [], // 成功回执对象（按完成顺序）
  latest: { plate: null, anonymous: null }, // 每个端点卡片的最新结果
  burstRunning: false
};

function $(selector, root = document) {
  return root.querySelector(selector);
}

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === undefined || value === null) continue;
    if (key === 'class') node.className = value;
    else if (key === 'text') node.textContent = value;
    else if (key === 'disabled') node.disabled = Boolean(value);
    else node.setAttribute(key, String(value));
  }
  for (const child of [].concat(children)) {
    if (child == null) continue;
    node.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
  }
  return node;
}

function parseContext() {
  const u = new URL(window.location.href);
  const seatRaw = u.searchParams.get('seat');
  let seat = null;
  let seatInvalid = false;
  if (seatRaw !== null && seatRaw.trim() !== '') {
    const trimmed = seatRaw.trim();
    if (/^\d{1,4}$/.test(trimmed)) {
      const n = Number(trimmed);
      if (n >= 1 && n <= 9999) seat = n;
      else seatInvalid = true;
    } else {
      seatInvalid = true;
    }
  }
  const draftParam = u.searchParams.get('draft') || u.searchParams.get('manuscript');
  let draftId = SYNTHETIC_DRAFT;
  let draftExplicit = false;
  if (draftParam) {
    const clean = draftParam.trim().replace(/[^\w.\-一-龥]/g, '').slice(0, 64);
    if (clean) {
      draftId = clean;
      draftExplicit = true;
    }
  }
  return { pathname: u.pathname, search: u.search || '', seat, seatRaw, seatInvalid, draftId, draftExplicit };
}

function renderContext(ctx) {
  $('#page-path').textContent = ctx.pathname;
  $('#page-search').textContent = ctx.search || '（无查询串）';
  $('#seat-value').textContent = ctx.seat === null ? (ctx.seatInvalid ? `非法值：${ctx.seatRaw}` : '未提供') : String(ctx.seat);
  $('#draft-value').textContent = ctx.draftId + (ctx.draftExplicit ? '' : '（合成默认稿号，地址未显式携带 draft）');
  if (ctx.seatInvalid) {
    $('#context-note').textContent =
      `检测到 seat 参数「${ctx.seatRaw}」超出 1–9999 的整数范围；领取请求将不绑定席号，服务端对非法字段返回 400 的契约由测试覆盖。`;
  }
}

function setStatus(type, message) {
  const box = $('#app-status');
  box.className = 'app-status' + (type ? ` ${type}` : '');
  box.textContent = message || '';
}

function setBurstStatus(type, message) {
  const box = $('#burst-status');
  box.className = 'burst-status' + (type ? ` ${type}` : '');
  box.textContent = message || '';
}

function renderEndpointCards(endpoints) {
  const grid = $('#endpoint-cards');
  grid.replaceChildren();
  for (const ep of endpoints) {
    const isPlate = ep.id === 'plate';
    const card = el('article', { class: `endpoint-card ${ep.id}`, 'data-endpoint': ep.id });
    const head = el('div', { class: 'endpoint-title-row' }, [
      el('h3', { class: 'endpoint-name', text: ep.name }),
      el('span', { class: 'policy-badge', text: `referrerPolicy: "${ep.referrerPolicy}"` })
    ]);
    const desc = el('p', { class: 'endpoint-desc', text: ep.description });
    const contract = el('p', { class: 'contract-line' });
    contract.appendChild(document.createTextNode('来源凭据契约：'));
    contract.appendChild(el('code', { text: isPlate ? `${window.location.origin}/` : '（无 Referer 头）' }));
    const button = el('button', {
      type: 'button',
      class: `btn ${isPlate ? 'btn-plate' : 'btn-anon'}`,
      'data-action': `claim-${ep.id}`,
      'data-testid': `claim-${ep.id}`,
      text: isPlate ? '领取印版回执' : '匿名领取回执'
    });
    const resultSlot = el('div', { class: 'card-result', 'data-result-for': ep.id });
    card.append(head, desc, contract, button, resultSlot);
    grid.appendChild(card);
    renderCardResult(ep.id, state.latest[ep.id]);
  }
}

function renderCardResult(kind, latest) {
  const slot = $(`[data-result-for="${kind}"]`);
  if (!slot) return;
  slot.replaceChildren();
  if (!latest) {
    slot.appendChild(el('p', { class: 'result-empty', text: '尚未领取。' }));
    return;
  }
  if (latest.error) {
    slot.appendChild(el('p', { class: 'result-error', text: `领取失败：${latest.error}` }));
    return;
  }
  slot.appendChild(buildReceiptMini(latest.receipt));
}

function buildReceiptMini(receipt) {
  const isPlate = receipt.kind === 'plate';
  const box = el('div', { class: 'receipt-mini' });
  const line1 = el('div', {}, [
    el('span', { class: 'rid', text: receipt.receiptId }),
    el('span', { class: `pill ${receipt.source?.contractMet ? 'ok' : 'bad'}`,
      text: receipt.source?.contractMet ? '来源契约符合' : '来源契约不符' })
  ]);
  const line2 = el('div', { text: `收件方：${receipt.recipient} · 席号：${receipt.seat == null ? '—' : receipt.seat}` });
  const src = el('div', { class: 'src' });
  if (isPlate) {
    src.appendChild(document.createTextNode('服务端收到 Referer：'));
    src.appendChild(el('code', { text: receipt.source?.referer ?? '（缺失）' }));
  } else {
    src.appendChild(document.createTextNode('服务端收到 Referer：'));
    src.appendChild(el('code', { text: receipt.source?.referer ? receipt.source.referer : '（头不存在）' }));
  }
  box.append(line1, line2, src);
  return box;
}

function buildReceiptItem(receipt) {
  const isPlate = receipt.kind === 'plate';
  const item = el('li', {
    class: 'receipt-item',
    'data-kind': receipt.kind,
    'data-receipt-id': receipt.receiptId,
    'data-claim-id': receipt.claimId || ''
  });
  const head = el('div', { class: 'receipt-item-head' }, [
    el('span', { class: `recipient-tag ${receipt.kind}`, text: receipt.recipient }),
    el('span', { class: 'rid', text: receipt.receiptId }),
    el('span', { class: `pill ${receipt.source?.contractMet ? 'ok' : 'bad'}`,
      text: receipt.source?.contractMet ? 'Referer 契约符合' : 'Referer 契约不符' })
  ]);
  const meta = el('div', { class: 'receipt-meta' }, [
    el('span', { text: `领取编号 claimId：${receipt.claimId || '—'}` }),
    el('span', { text: `稿号：${receipt.draftId || '—'}` }),
    el('span', { text: `校对席：${receipt.seat == null ? '—' : String(receipt.seat)}` }),
    el('span', { text: `签发时间：${new Date(receipt.issuedAt).toLocaleString('zh-CN', { hour12: false })}` })
  ]);
  const source = el('div', { class: 'receipt-source' });
  source.appendChild(document.createTextNode('服务端观察到的来源凭据：'));
  source.appendChild(el('code', {
    text: receipt.source?.referer ? receipt.source.referer : '（请求中没有 Referer 头）'
  }));
  item.append(head, meta, source);
  return item;
}

// 核心领取函数：一次调用 = 一次 fetch = 一次 HTTP 领取请求。
// referrerPolicy 在此按收件方契约显式指定，覆盖页面默认策略。
async function claim(kind) {
  const endpoint = state.endpoints.find((e) => e.id === kind);
  if (!endpoint) throw new Error(`unknown_endpoint:${kind}`);

  const claimId = (globalThis.crypto && typeof globalThis.crypto.randomUUID === 'function')
    ? globalThis.crypto.randomUUID()
    : `claim-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;

  let response;
  try {
    response = await fetch(endpoint.path, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({
        claimId,
        draftId: state.context.draftId,
        seat: state.context.seat
      }),
      // 关键：印版端 'origin'（仅源站+斜杠）；匿名端 'no-referrer'（无头）。
      referrerPolicy: endpoint.referrerPolicy,
      // 不跟随任何重定向；若服务端错误地 3xx，直接失败而不是补发。
      redirect: 'error',
      cache: 'no-store',
      credentials: 'omit'
    });
  } catch (networkErr) {
    const message = `网络或重定向异常：${networkErr && networkErr.message ? networkErr.message : networkErr}`;
    state.latest[kind] = { ok: false, error: message };
    renderCardResult(kind, state.latest[kind]);
    throw new Error(message);
  }

  let data = null;
  try {
    data = await response.json();
  } catch {
    // fallthrough
  }
  if (!response.ok || !data || !data.ok || !data.receipt) {
    const message = `HTTP ${response.status}${data && data.error ? ` / ${data.error}` : ''}`;
    state.latest[kind] = { ok: false, error: message };
    renderCardResult(kind, state.latest[kind]);
    throw new Error(message);
  }

  const receipt = data.receipt;
  state.receipts.push(receipt);
  state.latest[kind] = { ok: true, receipt };
  renderCardResult(kind, state.latest[kind]);
  $('#receipt-list').prepend(buildReceiptItem(receipt));
  return receipt;
}

async function runBurst(cycles) {
  if (state.burstRunning) return [];
  state.burstRunning = true;
  const burstBtn = document.querySelector('[data-action="burst"]');
  if (burstBtn) burstBtn.disabled = true;
  document.querySelectorAll('[data-action^="claim-"]').forEach((b) => { b.disabled = true; });
  setBurstStatus('info', `正在交错领取 ${cycles * 2} 次…`);
  setStatus('info', `交错领取开始：${cycles} 轮（印版/匿名交替，并发发出）。`);

  // 按交替顺序同步发起，形成线上交错；每个 claim 各自独立结算，绝不共用请求。
  const plan = [];
  for (let i = 0; i < cycles; i += 1) plan.push('plate', 'anonymous');
  const jobs = plan.map((kind) => claim(kind).then((r) => ({ kind, ok: true, receipt: r }))
    .catch((err) => ({ kind, ok: false, error: String(err && err.message || err) })));

  const results = await Promise.all(jobs);
  state.burstRunning = false;
  if (burstBtn) burstBtn.disabled = false;
  document.querySelectorAll('[data-action^="claim-"]').forEach((b) => { b.disabled = false; });

  const okCount = results.filter((r) => r.ok).length;
  const failCount = results.length - okCount;
  if (failCount === 0) {
    setBurstStatus('ok', `完成：${okCount}/${results.length} 张回执均已按对应收件方签发。`);
    setStatus('info', `交错领取完成：${okCount} 张回执全部正确对应收件方。`);
  } else {
    setBurstStatus('err', `完成但有失败：成功 ${okCount}，失败 ${failCount}。`);
    setStatus('error', `交错领取存在 ${failCount} 次失败，请查看卡片与控制台。`);
  }
  return results;
}

function contractMetForRecord(r) {
  if (r.kind === 'plate') return r.referer === `${window.location.origin}/`;
  if (r.kind === 'anonymous') return r.referer === null || r.referer === undefined;
  return false;
}

async function refreshLedger() {
  const btn = document.querySelector('[data-action="refresh-ledger"]');
  if (btn) btn.disabled = true;
  try {
    const res = await fetch('/api/ledger', { cache: 'no-store' });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(`HTTP ${res.status}`);
    renderLedger(data);
    setStatus('info', `台账已刷新：共 ${data.counts.total} 条领取记录（印版 ${data.counts.plate} / 匿名 ${data.counts.anonymous}）。`);
  } catch (err) {
    setStatus('error', `读取台账失败：${err.message}`);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function renderLedger(data) {
  $('#ledger-summary').replaceChildren(
    el('span', { class: 'stat-chip', html: undefined }, [
      document.createTextNode('总请求 '), el('strong', { text: String(data.counts.total) })
    ]),
    el('span', { class: 'stat-chip' }, [
      document.createTextNode('印版端 '), el('strong', { text: String(data.counts.plate) })
    ]),
    el('span', { class: 'stat-chip' }, [
      document.createTextNode('匿名端 '), el('strong', { text: String(data.counts.anonymous) })
    ])
  );
  const tbody = $('#ledger-table-body');
  tbody.replaceChildren();
  if (!data.records.length) {
    const tr = el('tr', { class: 'placeholder-row' }, [el('td', { colspan: '7', text: '台账为空：先点击任一领取按钮。' })]);
    tbody.appendChild(tr);
    return;
  }
  for (const r of data.records) {
    const met = contractMetForRecord(r);
    const tr = el('tr', { 'data-seq': String(r.seq) });
    tr.append(
      el('td', { text: String(r.seq) }),
      el('td', {}, [el('span', { class: `recipient-tag ${r.kind}`, style: 'font-size:.74rem;padding:1px 9px;', text: r.kind === 'plate' ? '印版端' : '匿名端' })]),
      el('td', {}, [el('code', { text: r.claimId ? r.claimId.slice(0, 8) + '…' : '—' })]),
      el('td', { text: r.seat == null ? '—' : String(r.seat) }),
      el('td', {}, [r.referer ? el('code', { text: r.referer }) : el('span', { class: 'pill muted', text: '无 Referer 头' })]),
      el('td', {}, [el('span', { class: `pill ${met ? 'ok' : 'bad'}`, text: met ? '符合契约' : '不符合' })]),
      el('td', { text: new Date(r.at).toLocaleTimeString('zh-CN', { hour12: false }) })
    );
    tbody.appendChild(tr);
  }
}

function bindEvents() {
  document.addEventListener('click', (event) => {
    const trigger = event.target.closest('[data-action]');
    if (!trigger) return;
    const action = trigger.dataset.action;
    if (action === 'claim-plate' || action === 'claim-anonymous') {
      const kind = action.replace('claim-', '');
      if (trigger.disabled) return;
      trigger.disabled = true;
      setStatus('info', `正在向${kind === 'plate' ? '印版端' : '匿名领取端'}发起一次领取请求…`);
      claim(kind)
        .then((receipt) => {
          setStatus('info', `已收到${receipt.recipient}回执 ${receipt.receiptId}（本次仅 1 次请求，无重定向）。`);
        })
        .catch(() => { /* 错误已渲染到卡片与状态区 */ })
        .finally(() => { trigger.disabled = false; });
    } else if (action === 'burst') {
      const cycles = Number($('#burst-cycles').value || '2');
      runBurst(cycles).catch(() => {});
    } else if (action === 'refresh-ledger') {
      refreshLedger();
    }
  });
}

async function init() {
  state.context = parseContext();
  renderContext(state.context);
  renderEndpointCards(state.endpoints);
  bindEvents();
  try {
    const res = await fetch('/api/registry', { cache: 'no-store' });
    const data = await res.json();
    if (res.ok && data && data.ok && Array.isArray(data.endpoints)) {
      state.endpoints = data.endpoints;
      renderEndpointCards(state.endpoints);
    }
  } catch {
    // 离线/非本服务器打开时使用内置登记副本，领取仍会因无 API 而明确报错。
  }
  window.__receiptDesk = {
    claim,
    burst: (cycles = 2) => runBurst(cycles),
    refreshLedger,
    getState: () => ({
      ready: true,
      context: { ...state.context },
      endpoints: state.endpoints.map((e) => ({ id: e.id, path: e.path, referrerPolicy: e.referrerPolicy })),
      receipts: state.receipts.map((r) => ({
        receiptId: r.receiptId, kind: r.kind, claimId: r.claimId,
        draftId: r.draftId, seat: r.seat, source: r.source
      }))
    })
  };
  window.__RECEIPT_APP_READY__ = true;
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init, { once: true });
} else {
  init();
}
