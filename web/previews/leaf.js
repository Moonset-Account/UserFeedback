// 单个预览内页（最内一级）的脚本：报告浏览器给出的有效权限，
// 并在本页按钮被点击（真实用户手势）时尝试申请全屏。
import { sendToParent, permissionReport, signatureReport, describeError } from '/shared/exhibit.js';

const body = document.body;
const leafId = body.dataset.leafId ?? 'unknown';
const groupId = body.dataset.groupId ?? 'unknown';
const signatureEl = document.getElementById('signature');
const button = document.getElementById('request');
const statusEl = document.getElementById('status');

let lastAttempt = null;

function state() {
  return {
    groupId,
    leafId,
    permission: permissionReport(),
    signature: signatureReport(signatureEl),
    fullscreenElement: document.fullscreenElement ? document.fullscreenElement.id || 'element' : null,
    lastAttempt,
    ready: true,
  };
}

function broadcast() {
  sendToParent({ type: 'exhibit:leaf-state', groupId, leafId, state: state() });
}

async function attempt() {
  const before = permissionReport();
  if (!before.fullscreenEnabled) {
    lastAttempt = {
      at: Date.now(),
      requested: false,
      granted: false,
      reason: 'document.fullscreenEnabled=false',
    };
    render();
    broadcast();
    return lastAttempt;
  }
  lastAttempt = { at: Date.now(), requested: true, granted: false, reason: 'pending' };
  render();
  try {
    const promise = document.documentElement.requestFullscreen();
    if (promise && typeof promise.then === 'function') await promise;
    lastAttempt = {
      at: Date.now(),
      requested: true,
      granted: document.fullscreenElement !== null,
      reason: 'resolved',
    };
  } catch (error) {
    lastAttempt = { at: Date.now(), requested: true, granted: false, reason: describeError(error) };
  }
  render();
  broadcast();
  return lastAttempt;
}

function render() {
  const report = permissionReport();
  const sig = signatureReport(signatureEl);
  const granted = report.fullscreenEnabled === true;
  if (statusEl) {
    const parts = [
      `有效全屏：${granted ? '开启' : '关闭'}`,
      `fullscreenEnabled=${String(report.fullscreenEnabled)}`,
      `allowsFeature=${String(report.allowsFeature)}`,
    ];
    if (lastAttempt) {
      const outcome = lastAttempt.granted ? '已获准' : '未获准';
      const reason =
        typeof lastAttempt.reason === 'string'
          ? lastAttempt.reason
          : `${lastAttempt.reason.name}: ${lastAttempt.reason.message}`;
      parts.push(`申请：${outcome}（${reason}）`);
    }
    statusEl.textContent = parts.join(' · ');
  }
  if (button) {
    button.disabled = !granted;
    button.textContent = granted ? '在本页申请全屏' : '本页不可申请全屏';
  }
  if (sig.present && !sig.visible) {
    // 防御性：签名不应被隐藏，若被隐藏则显式记录。
    statusEl?.setAttribute('data-signature-visible', 'false');
  }
}

button?.addEventListener('click', () => {
  attempt();
});

document.addEventListener('fullscreenchange', () => {
  render();
  broadcast();
});

render();
broadcast();

// 便于自动化测试读取，不额外暴露任何跨文档能力。
window.__exhibitLeaf = {
  state,
  attempt,
  signature: () => signatureReport(signatureEl),
  permission: permissionReport,
};
