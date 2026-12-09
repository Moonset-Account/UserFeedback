// 场次数据模型与解析（纯逻辑，无 DOM 依赖，可直接被 Node 单元测试导入）。
// 所有数据均为合成数据，仅用于本地功能与性能核验。

export const DEFAULT_SESSION_ID = 'S-2026-01';

/**
 * 场次目录：场次编号 -> 名称 / 发行标签 / 就绪状态。
 * 不同场次的发行标签必须各自准确，任何展示都只能从这里取数。
 */
export const SESSIONS = [
  {
    id: 'S-2026-01',
    sequence: 1,
    name: '2026 合成发行场 · 第 1 场',
    releaseCode: 'REL-2026-A01',
    releaseLabel: 'REL-2026-A01 · 2026 春季第一发行（正式标签）',
    readiness: 'ready',
    readySummary: '场次编号、发行标签与就绪检查均已匹配，可开始本场工作。',
  },
  {
    id: 'S-2026-02',
    sequence: 2,
    name: '2026 合成发行场 · 第 2 场',
    releaseCode: 'REL-2026-B02',
    releaseLabel: 'REL-2026-B02 · 2026 春季第二发行（灰度标签）',
    readiness: 'ready',
    readySummary: '场次编号、发行标签与就绪检查均已匹配，可开始本场工作。',
  },
  {
    id: 'S-2026-03',
    sequence: 3,
    name: '2026 合成发行场 · 第 3 场（长标签边界）',
    releaseCode: 'REL-2026-C03-LONG',
    releaseLabel: 'REL-2026-C03-LONG · 2026 秋季第三发行（长标签＋中文与符号 ③·—）',
    readiness: 'ready',
    readySummary: '长发行标签完整绑定，未发生截断或错配。',
  },
];

const SESSION_INDEX = new Map(SESSIONS.map((session) => [session.id.toLowerCase(), session]));

/** 归一化场次编号：去首尾空白；空值保持为空串（由上层回退默认场次）。 */
export function normalizeSessionId(raw) {
  if (raw === null || raw === undefined) return '';
  return String(raw).trim();
}

/**
 * 从 location 读取当前场次：
 *   - 优先 query:  index.html?session=S-2026-02
 *   - 其次 hash:   index.html#session=S-2026-02
 *   - 都没有时返回默认场次。
 */
export function readSessionIdFromLocation(loc) {
  const locationLike = loc === undefined ? globalThis.location : loc;
  if (!locationLike) return DEFAULT_SESSION_ID;

  try {
    const params = new URLSearchParams(locationLike.search || '');
    if (params.has('session')) {
      return normalizeSessionId(params.get('session'));
    }
  } catch {
    // 某些受限环境下 URLSearchParams 不可用，继续尝试 hash。
  }

  const hash = String(locationLike.hash || '');
  const match = hash.match(/[?#&]session=([^&]+)/);
  if (match) {
    try {
      return normalizeSessionId(decodeURIComponent(match[1]));
    } catch {
      return normalizeSessionId(match[1]);
    }
  }

  return DEFAULT_SESSION_ID;
}

/** 按编号查找场次；支持首尾空白与大小写归一；空值回退默认场次。 */
export function findSession(rawId) {
  const id = normalizeSessionId(rawId);
  if (!id) return SESSION_INDEX.get(DEFAULT_SESSION_ID.toLowerCase()) ?? null;
  return SESSION_INDEX.get(id.toLowerCase()) ?? null;
}

/** 解析场次：成功返回规范场次，失败返回原始请求编号供边界提示。 */
export function resolveSession(rawId) {
  const requestedId = normalizeSessionId(rawId);
  const session = findSession(requestedId);
  if (session) {
    return { ok: true, requestedId: session.id, session };
  }
  return { ok: false, requestedId, session: null };
}

/** 构造就绪结果视图模型（确定性，便于测试断言）。 */
export function buildReadyView(session) {
  if (!session) return null;
  return {
    sessionId: session.id,
    sessionName: session.name,
    sequence: session.sequence,
    releaseCode: session.releaseCode,
    releaseLabel: session.releaseLabel,
    readiness: session.readiness,
    statusText: session.readiness === 'ready' ? '就绪' : '未就绪',
    summary: session.readySummary,
  };
}
