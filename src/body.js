// body.js —— 正文（16 KiB）与内容寻址去重
// 规则落实：
//   每份正文固定 16 KiB；
//   同一印次的两次查看与重连，合计只允许传一次完整正文；
//   不同印次标记允许使用相同正文，相同正文在全浏览器内也只上传一次完整字节，
//   之后一律以内容哈希引用方式提交。

export const BODY_BYTES = 16 * 1024; // 16 KiB

const BODY_STORE_PREFIX = 'stamp:body:blob:';
const UPLOADED_SET_KEY = 'stamp:body:uploaded';
const BUDGET_KEY = 'stamp:body:budget'; // 全局正文传输统计

// 生成一份确定的 16 KiB 正文（纯 ASCII，UTF-8 字节数 == 字符数）
export function buildBody(seed) {
  const tag = `SEED:${seed}\n`;
  const filler = 'SAMPLE-BODY-012345'; // 18 个 ASCII 字符，每行连同换行 19 字节
  const lines = [];
  let size = 0;
  lines.push(tag);
  size += tag.length;
  while (size + filler.length + 1 <= BODY_BYTES) {
    lines.push(filler);
    size += filler.length + 1;
  }
  let out = lines.join('\n');
  if (out.length < BODY_BYTES) {
    out += 'Z'.repeat(BODY_BYTES - out.length);
  }
  // 边界核验：精确 16 KiB
  if (byteLength(out) !== BODY_BYTES) {
    throw new Error(`正文长度异常：期望 ${BODY_BYTES}，实际 ${byteLength(out)}`);
  }
  return out;
}

export function byteLength(text) {
  return new TextEncoder().encode(text).length;
}

// SHA-256 内容哈希（localhost 属于安全上下文，crypto.subtle 可用）
export async function hashBody(body) {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(body));
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('');
}

function readSet() {
  try {
    return new Set(JSON.parse(localStorage.getItem(UPLOADED_SET_KEY) || '[]'));
  } catch {
    return new Set();
  }
}

function writeSet(set) {
  localStorage.setItem(UPLOADED_SET_KEY, JSON.stringify([...set]));
}

function readBudget() {
  try {
    return JSON.parse(localStorage.getItem(BUDGET_KEY) || '{}');
  } catch {
    return {};
  }
}

function writeBudget(budget) {
  localStorage.setItem(BUDGET_KEY, JSON.stringify(budget));
}

export const BodyStore = {
  // 本地缓存正文，重连 / 另一窗口查看时无需重新构造或传输
  save(hash, body) {
    localStorage.setItem(BODY_STORE_PREFIX + hash, body);
  },

  load(hash) {
    return localStorage.getItem(BODY_STORE_PREFIX + hash);
  },

  isUploaded(hash) {
    return readSet().has(hash);
  },

  // 印厂登记成功后才标记“已上传”，避免失败请求污染去重缓存
  markUploaded(hash, runId, bodyBytes) {
    const set = readSet();
    const firstUpload = !set.has(hash);
    set.add(hash);
    writeSet(set);

    const budget = readBudget();
    const byRun = budget.byRun || {};
    byRun[runId] = (byRun[runId] || 0) + bodyBytes;
    budget.byRun = byRun;
    budget.fullBodyUploads = (budget.fullBodyUploads || 0) + (firstUpload ? 1 : 0);
    budget.referenceUploads = (budget.referenceUploads || 0) + (firstUpload ? 0 : 1);
    budget.totalBodyBytes = (budget.totalBodyBytes || 0) + bodyBytes;
    writeBudget(budget);
    return { firstUpload, byRun, budget };
  },

  getBudget() {
    return readBudget();
  },

  reset() {
    localStorage.removeItem(UPLOADED_SET_KEY);
    localStorage.removeItem(BUDGET_KEY);
    for (const key of Object.keys(localStorage)) {
      if (key.startsWith(BODY_STORE_PREFIX)) localStorage.removeItem(key);
    }
  },
};
