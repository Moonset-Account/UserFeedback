// 展陈壳：按共享配置渲染两组二级页 iframe（祖先声明），并汇总内页回报。
import {
  GROUPS,
  LAYOUTS,
  LEAF_MODES,
  normalizeLayout,
  normalizeMode,
  orderedGroups,
} from '/shared/embed-config.js';
import { onChildMessage } from '/shared/exhibit.js';

const stage = document.getElementById('stage');
const controls = document.getElementById('controls');
const summaryVerdict = document.getElementById('summary-verdict');
const countNarration = document.getElementById('count-narration');
const countAttribution = document.getElementById('count-attribution');

const state = {
  layout: LAYOUTS.SIDE_BY_SIDE,
  mode: LEAF_MODES.DECLARED,
  groups: new Map(), // groupId -> { localAllow, permission }
  leaves: new Map(), // `${groupId}/${leafId}` -> { groupId, leafId, state }
};

const LEAF_TOTAL = GROUPS.reduce((total, group) => total + group.leaves.length, 0);

function readControls() {
  const form = new FormData(controls);
  state.layout = normalizeLayout(String(form.get('layout') ?? ''));
  state.mode = normalizeMode(String(form.get('mode') ?? ''));
}

function buildStage() {
  readControls();
  stage.dataset.layout = state.layout;
  stage.dataset.mode = state.mode;
  stage.replaceChildren();
  state.groups.clear();
  state.leaves.clear();

  const ordered = orderedGroups(state.layout);
  ordered.forEach((group, orderIndex) => {
    const article = document.createElement('article');
    article.className = 'exhibit-group';
    article.dataset.groupId = group.id;
    article.dataset.order = String(orderIndex);

    const heading = document.createElement('h2');
    heading.textContent = group.label;

    const summary = document.createElement('p');
    summary.className = 'group-summary';
    summary.textContent = group.summary;

    const badges = document.createElement('div');
    badges.className = 'badge-row';
    const silent = state.mode === LEAF_MODES.SILENT;
    badges.append(
      makeBadge(`祖先声明：${group.ancestorAllow}`, group.ancestorAllows),
      makeBadge(
        silent ? '本级本轮不再申请权限' : `本级声明：${group.localAllow}`,
        silent ? true : group.localAllows,
      ),
    );

    const groupFrame = document.createElement('iframe');
    groupFrame.id = `group-frame-${group.id}`;
    groupFrame.title = `${group.label}二级页`;
    groupFrame.className = 'group-frame';
    groupFrame.dataset.groupId = group.id;
    groupFrame.dataset.ancestorAllow = group.ancestorAllow;
    groupFrame.setAttribute('allow', group.ancestorAllow);
    groupFrame.src = `/group.html?group=${encodeURIComponent(group.id)}&mode=${encodeURIComponent(state.mode)}`;
    groupFrame.style.width = '100%';
    groupFrame.style.height = '470px';
    groupFrame.style.border = '0';
    groupFrame.style.borderRadius = '8px';
    groupFrame.style.background = '#fbf8f2';

    article.append(heading, summary, badges, groupFrame);
    stage.append(article);
    state.groups.set(group.id, { localAllow: null, permission: null });
  });

  renderSummary();
}

function makeBadge(text, allowed) {
  const span = document.createElement('span');
  span.className = `badge ${allowed ? 'allow' : 'deny'}`;
  span.textContent = text;
  return span;
}

onChildMessage((message) => {
  if (message.type === 'exhibit:leaf-state') {
    const { groupId, leafId, state: leafState } = message;
    if (typeof groupId !== 'string' || typeof leafId !== 'string' || !leafState) return;
    state.leaves.set(`${groupId}/${leafId}`, { groupId, leafId, state: leafState });
    renderSummary();
    return;
  }
  if (message.type === 'exhibit:group-state') {
    const entry = state.groups.get(message.groupId);
    if (!entry) return;
    entry.localAllow = message.localAllow ?? null;
    entry.permission = message.groupPermission ?? null;
    renderSummary();
  }
});

function countGranted(groupId) {
  let count = 0;
  for (const record of state.leaves.values()) {
    if (record.groupId !== groupId) continue;
    if (record.state.permission?.fullscreenEnabled === true) count += 1;
  }
  return count;
}

function renderSummary() {
  const narration = countGranted('narration');
  const attribution = countGranted('attribution');
  countNarration.textContent = String(narration);
  countNarration.dataset.count = String(narration);
  countAttribution.textContent = String(attribution);
  countAttribution.dataset.count = String(attribution);

  const signatureOk =
    state.leaves.size >= LEAF_TOTAL &&
    Array.from(state.leaves.values()).every((record) => record.state.signature?.visible === true);
  summaryVerdict.textContent = signatureOk
    ? `全部 ${LEAF_TOTAL} 个内页已回报，签名均可见。`
    : `等待内页回报（${state.leaves.size}/${LEAF_TOTAL}）…`;
  summaryVerdict.dataset.signaturesVisible = String(signatureOk);

  const root = document.documentElement;
  root.dataset.narrationGranted = String(narration);
  root.dataset.attributionGranted = String(attribution);
  root.dataset.reportedLeaves = String(state.leaves.size);
  root.dataset.signaturesVisible = String(signatureOk);
  root.dataset.mode = state.mode;
  root.dataset.layout = state.layout;
  root.dataset.leafTotal = String(LEAF_TOTAL);
}

controls?.addEventListener('change', () => buildStage());

// 仅同源 shell 内部使用的只读快照，供自动化测试断言。
window.__exhibitShell = {
  rebuild: buildStage,
  leafTotal: LEAF_TOTAL,
  snapshot: () => ({
    layout: state.layout,
    mode: state.mode,
    groups: Object.fromEntries(
      Array.from(state.groups.entries()).map(([id, entry]) => [
        id,
        { localAllow: entry.localAllow, permission: entry.permission },
      ]),
    ),
    leaves: Object.fromEntries(
      Array.from(state.leaves.entries()).map(([key, record]) => [key, record.state]),
    ),
    counts: {
      narration: countGranted('narration'),
      attribution: countGranted('attribution'),
    },
  }),
};

buildStage();
