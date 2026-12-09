// 可选刻度面板模块（懒加载）。
// 自包含：刻度标识目录内联在本文件中，不静态依赖其它 scale 资源，
// 因此“可选刻度脚本”在一次访问中对应唯一一个网络资源 /src/scale-panel.js，
// 由浏览器 ES 模块图与 scale-loader 的记忆化共同保证最多下载一次。
//
// 本文件顶层不访问 document/window，getScaleInfo 等纯函数可被 Node 单元测试直接导入。

export const SCALE_MODULE_VERSION = '1.0.0';

/**
 * 场次 -> 刻度信息（合成数据）。
 * 刻度标识与场次一一对应；切换场次时必须给出该场次自己的标识，不能串场。
 */
const SCALE_CATALOG = {
  'S-2026-01': {
    scaleId: 'SCALE-2026-A01-7F3A',
    axisName: 'A01 刻度轴',
    unit: '格',
    ticks: [
      { value: 0, label: '起点 0' },
      { value: 25, label: '25' },
      { value: 50, label: '中线 50' },
      { value: 75, label: '75' },
      { value: 100, label: '满程 100' },
    ],
  },
  'S-2026-02': {
    scaleId: 'SCALE-2026-B02-2B91',
    axisName: 'B02 刻度轴',
    unit: '格',
    ticks: [
      { value: 0, label: '起点 0' },
      { value: 20, label: '20' },
      { value: 40, label: '40' },
      { value: 60, label: '60' },
      { value: 80, label: '80' },
      { value: 100, label: '满程 100' },
    ],
  },
  'S-2026-03': {
    scaleId: 'SCALE-2026-C03-C5D8',
    axisName: 'C03 长程刻度轴',
    unit: '刻度单位',
    ticks: [
      { value: 0, label: '零点' },
      { value: 33, label: '三分之一' },
      { value: 66, label: '三分之二' },
      { value: 100, label: '终点' },
    ],
  },
};

const SCALE_INDEX = new Map(
  Object.entries(SCALE_CATALOG).map(([id, info]) => [id.toLowerCase(), { id, ...info }]),
);

/** 按场次编号取刻度信息；大小写/空白归一；未知场次返回 null。 */
export function getScaleInfo(sessionId) {
  if (sessionId === null || sessionId === undefined) return null;
  const key = String(sessionId).trim().toLowerCase();
  return SCALE_INDEX.get(key) ?? null;
}

/** 供测试/调试读取完整目录的只读快照。 */
export function listScaleCatalog() {
  return Object.freeze(
    Object.values(SCALE_CATALOG).map((info) => Object.freeze({ ...info, ticks: Object.freeze(info.ticks.map((t) => ({ ...t }))) })),
  );
}

function createElement(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/**
 * 把某场次的刻度内容渲染进 mount 节点（由 app 在模块加载完成后调用）。
 * @returns {{ ok: boolean, scaleId?: string, reason?: string }}
 */
export function renderScaleContent(mount, session) {
  if (!mount) return { ok: false, reason: 'NO_MOUNT' };

  const info = getScaleInfo(session?.id);
  mount.textContent = '';

  if (!info) {
    const error = createElement('div', 'scale-error');
    error.setAttribute('role', 'alert');
    error.appendChild(createElement('p', '', `未找到场次 ${session?.id ?? '（空）'} 的刻度标识。`));
    mount.appendChild(error);
    return { ok: false, reason: 'UNKNOWN_SESSION' };
  }

  const content = createElement('div', 'scale-content');
  content.id = 'scale-content';
  content.dataset.testid = 'scale-content';
  content.dataset.sessionId = session.id;

  const idRow = createElement('p', 'scale-id-row scale-id');
  idRow.appendChild(createElement('span', '', '本场刻度标识：'));
  const code = createElement('code', 'scale-identifier', info.scaleId);
  code.id = 'scale-identifier';
  code.dataset.testid = 'scale-identifier';
  code.dataset.scaleId = info.scaleId;
  idRow.appendChild(code);
  content.appendChild(idRow);

  const axisLine = createElement('p', 'scale-axis');
  axisLine.textContent = `${info.axisName}（单位：${info.unit}）`;
  content.appendChild(axisLine);

  const list = createElement('ol', 'scale-ticks');
  list.id = 'scale-ticks';
  list.dataset.testid = 'scale-ticks';
  for (const tick of info.ticks) {
    const item = createElement('li', 'scale-tick');
    item.dataset.value = String(tick.value);
    const label = createElement('span', 'tick-label', tick.label);
    const value = createElement('span', 'tick-value', String(tick.value));
    item.append(label, value);
    list.appendChild(item);
  }
  content.appendChild(list);

  const footnote = createElement('p', 'scale-footnote');
  footnote.textContent = `刻度模块 v${SCALE_MODULE_VERSION} · 同一次访问内脚本只下载一次，重复打开面板直接复用已加载模块。`;
  content.appendChild(footnote);

  mount.appendChild(content);
  return { ok: true, scaleId: info.scaleId };
}
