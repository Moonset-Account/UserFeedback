// 二级组页：按 URL 参数（group、mode）渲染本级内页 iframe。
// 本级 allow 声明由共享配置给出；silent 模式下不写 allow 属性。
import { GROUP_ORDER, LEAF_MODES, getGroup, normalizeMode } from '/shared/embed-config.js';
import {
  onChildMessage,
  permissionReport as readPermission,
  sendToParent,
  signatureReport,
} from '/shared/exhibit.js';

const params = new URLSearchParams(window.location.search);
const requestedGroup = params.get('group') ?? '';
const group = getGroup(requestedGroup);
const mode = normalizeMode(params.get('mode'));

const leavesContainer = document.getElementById('leaves');
const titleEl = document.getElementById('group-title');
const policyEl = document.getElementById('group-policy');

if (!group) {
  titleEl.textContent = '未知分组';
  policyEl.textContent = `group=${JSON.stringify(requestedGroup)} 不是已知分组`;
  document.documentElement.dataset.groupError = 'unknown-group';
  sendToParent({ type: 'exhibit:group-error', reason: 'unknown-group' });
} else {
  render(group, mode);
}

function render(activeGroup, activeMode) {
  document.body.dataset.groupId = activeGroup.id;
  document.body.dataset.mode = activeMode;
  document.title = `${activeGroup.label} · 二级组页`;

  titleEl.textContent = activeGroup.label;

  const silent = activeMode === LEAF_MODES.SILENT;
  const localAllow = silent ? null : activeGroup.localAllow;
  policyEl.textContent = silent
    ? '本轮：本级不再申请权限（内页 iframe 不写 allow）'
    : `本轮：本级声明 allow="${activeGroup.localAllow}"`;
  document.documentElement.dataset.localAllow = localAllow ?? '(none)';

  leavesContainer.replaceChildren();

  for (const leaf of activeGroup.leaves) {
    const card = document.createElement('article');
    card.className = 'leaf';
    card.dataset.leafId = leaf.id;

    const head = document.createElement('header');
    const name = document.createElement('span');
    name.textContent = leaf.label;
    const code = document.createElement('code');
    code.textContent = leaf.src;
    const pill = document.createElement('span');
    pill.className = 'pill';
    pill.id = `pill-${leaf.id}`;
    pill.textContent = '读取中';
    head.append(name, code, pill);

    const frame = document.createElement('iframe');
    frame.id = `frame-${leaf.id}`;
    frame.title = leaf.label;
    frame.dataset.leafId = leaf.id;
    frame.dataset.allowMode = localAllow ?? '(none)';
    if (localAllow !== null) frame.setAttribute('allow', localAllow);
    frame.src = leaf.src;

    const stateEl = document.createElement('p');
    stateEl.className = 'state';
    stateEl.id = `state-${leaf.id}`;
    stateEl.dataset.effective = 'unknown';
    stateEl.textContent = '等待内页回报…';

    card.append(head, frame, stateEl);
    leavesContainer.append(card);
  }

  sendToParent({
    type: 'exhibit:group-state',
    groupId: activeGroup.id,
    mode: activeMode,
    localAllow,
    groupPermission: readPermission(),
  });
}

onChildMessage((message) => {
  if (!group) return;
  if (message.type !== 'exhibit:leaf-state') return;
  if (message.groupId !== group.id) return;
  const { leafId, state } = message;
  if (typeof leafId !== 'string' || !state) return;

  const stateEl = document.getElementById(`state-${leafId}`);
  const pill = document.getElementById(`pill-${leafId}`);
  if (!stateEl) return;

  const enabled = state.permission?.fullscreenEnabled === true;
  stateEl.dataset.effective = enabled ? 'on' : 'off';
  stateEl.textContent = [
    `有效全屏 ${enabled ? '开启' : '关闭'}`,
    `fullscreenEnabled=${String(state.permission?.fullscreenEnabled)}`,
    `allowsFeature=${String(state.permission?.allowsFeature)}`,
    state.signature?.visible ? `签名可见：${state.signature.text}` : '签名不可见',
  ].join(' · ');
  if (pill) {
    pill.className = `pill ${enabled ? 'on' : 'off'}`;
    pill.textContent = enabled ? '全屏：开启' : '全屏：关闭';
  }

  sendToParent({
    type: 'exhibit:leaf-state',
    groupId: group.id,
    mode,
    leafId,
    state,
  });
});

// 供测试读取（仅同源）。
window.__exhibitGroup = {
  groupId: group?.id ?? null,
  mode,
  localAllow: group ? (mode === LEAF_MODES.SILENT ? null : group.localAllow) : null,
  permission: () => readPermission(),
  groupOrder: GROUP_ORDER,
  leaves: () =>
    group
      ? group.leaves.map((leaf) => {
          const frame = document.getElementById(`frame-${leaf.id}`);
          const stateEl = document.getElementById(`state-${leaf.id}`);
          return {
            id: leaf.id,
            src: leaf.src,
            frameAllow: frame ? frame.getAttribute('allow') : null,
            cardSignature: signatureReport(stateEl),
            stateText: stateEl?.textContent ?? null,
          };
        })
      : [],
};
