/* app.js — 浏览器录入回执前端（仅访问 localhost，纯合成数据） */
(function () {
  'use strict';
  const { collectReceipt, makeClientToken, buildSubmission } = window.ReceiptCore;

  const els = {
    groupCount: document.getElementById('group-count'),
    rebuild: document.getElementById('rebuild'),
    formHost: document.getElementById('form-host'),
    mode: document.getElementById('entry-mode'),
    toggleMode: document.getElementById('toggle-mode'),
    send: document.getElementById('send'),
    resend: document.getElementById('resend'),
    armFault: document.getElementById('arm-fault'),
    result: document.getElementById('result'),
    log: document.getElementById('log'),
  };

  let currentToken = null;
  let lastEntries = [];
  let requestCount = 0;

  function logLine(msg) {
    const li = document.createElement('li');
    li.textContent = '[' + new Date().toLocaleTimeString() + '] ' + msg;
    els.log.appendChild(li);
  }

  function renderForm() {
    const n = parseInt(els.groupCount.value, 10);
    els.formHost.innerHTML = '';
    const form = window.Fixtures.buildForm(document, n);
    els.formHost.appendChild(form);
    els.mode.textContent = '录入中';
    logLine('已重建表单：' + n + ' 组合成输入');
  }

  function snapshot() {
    const form = document.getElementById('entry-form');
    if (!form) throw new Error('表单尚未生成');
    const entries = collectReceipt(form);
    lastEntries = entries;
    return entries;
  }

  /* 切换录入状态：表单可被修改，但已收集的回执快照不变 */
  function toggleEntryMode() {
    const form = document.getElementById('entry-form');
    if (!form) return;
    const done = els.mode.textContent === '录入中';
    form.dataset.entryDone = done ? '1' : '0';
    els.mode.textContent = done ? '已完成（只读核对）' : '录入中';
    // 切换后篡改公开文本，验证服务端读回依据的是提交时快照而非当前表单；切回时还原原值
    const publicTexts = form.querySelectorAll('input[type="text"]:not(:disabled)');
    for (const input of publicTexts) {
      if (input.closest('fieldset[disabled]') || input.hasAttribute('data-internal')) continue;
      if (done) {
        input.dataset.originalValue = input.value;
        input.value = 'TAMPERED-AFTER-SNAPSHOT';
      } else if (input.dataset.originalValue !== undefined) {
        input.value = input.dataset.originalValue;
        delete input.dataset.originalValue;
      }
    }
    logLine('录入状态切换为：' + els.mode.textContent + '（服务端仍按提交时原顺序读回）');
  }

  async function postReceipt(token, entries) {
    requestCount++;
    const resp = await fetch('/api/receipts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(buildSubmission(entries, token)),
    });
    if (!resp.ok) throw new Error('HTTP ' + resp.status);
    return (await resp.json()).receipt;
  }

  async function getReceipt(token) {
    requestCount++;
    const resp = await fetch('/api/receipts/' + encodeURIComponent(token));
    if (!resp.ok) throw new Error('HTTP ' + resp.status);
    return (await resp.json()).receipt;
  }

  /* 发送（含“确认前断连”恢复：同一 token 最多一次额外 GET 取回原编号） */
  async function sendReceipt() {
    const entries = snapshot();
    currentToken = makeClientToken();
    requestCount = 0;
    let receipt;
    try {
      receipt = await postReceipt(currentToken, entries);
      logLine('首次 POST 成功，回执编号 ' + receipt.receiptId + '，请求数 ' + requestCount);
    } catch (err) {
      logLine('首次 POST 在收到确认前失败（' + err.message + '），按同一 token 恢复，最多一次额外请求…');
      receipt = await getReceipt(currentToken);
      logLine('恢复 GET 取回原回执编号 ' + receipt.receiptId + '，总请求数 ' + requestCount);
    }
    renderReceipt(receipt);
    els.resend.disabled = false;
    return receipt;
  }

  /* 用户主动再次发送完全相同内容 → 新 token → 第二个独立编号 */
  async function resendSameContent() {
    if (!currentToken) return;
    const newToken = makeClientToken();
    requestCount = 0;
    const receipt = await postReceipt(newToken, lastEntries);
    logLine('主动再发送（相同内容、新 token）→ 新回执编号 ' + receipt.receiptId);
    renderReceipt(receipt);
  }

  function renderReceipt(receipt) {
    const dupBeta = receipt.entries.filter((p) => p.value === 'beta').length;
    const internalCount = receipt.entries.filter((p) => p.name.startsWith('internal.')).length;
    const leak = receipt.entries.some((p) => p.value.indexOf(window.Fixtures.SECRET_MARKER) !== -1);
    els.result.innerHTML =
      '<p><strong>回执编号：</strong>' + receipt.receiptId + '</p>' +
      '<p><strong>幂等键：</strong>' + receipt.clientToken + '</p>' +
      '<p><strong>键值对数：</strong>' + receipt.entries.length +
      '（其中 beta 重复值 ' + dupBeta + ' 个；内部项 ' + internalCount + ' 个；不可外发值泄漏：' + (leak ? '是 ❌' : '否 ✅') + '）</p>' +
      '<ol class="entries">' + receipt.entries.map((p) => '<li><code>' + escapeHtml(p.name) + ' = ' + escapeHtml(p.value) + '</code></li>').join('') + '</ol>';
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  els.rebuild.addEventListener('click', renderForm);
  els.toggleMode.addEventListener('click', toggleEntryMode);
  els.send.addEventListener('click', () => sendReceipt().catch((e) => logLine('发送失败：' + e.message)));
  els.resend.addEventListener('click', () => resendSameContent().catch((e) => logLine('再发送失败：' + e.message)));
  els.armFault.addEventListener('click', async () => {
    await fetch('/api/fault/next', { method: 'POST' });
    logLine('已武装故障：下一次 POST 将在保存后、确认前断开连接');
  });

  renderForm();
})();
