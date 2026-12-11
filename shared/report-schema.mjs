// 外发故障报告的最小契约（同构模块：浏览器与 Node 测试共用）。
// 题面：报告只带【本次构建指纹】【线程入口】【真实生成行号】，
// 绝不携带源稿正文、映射表内容、堆栈全文或任何额外字段。

export const WIRE_REPORT_KEYS = Object.freeze(['fp', 'entry', 'line']);

export function isPositiveGeneratedLine(value) {
  return Number.isInteger(value) && value >= 1;
}

/**
 * 构造一份合法的外发报告（返回冻结对象，仅含三个白名单字段）。
 * @param {{fp:string, entry:string, line:number}} input
 */
export function createWireReport(input = {}) {
  if (input === null || typeof input !== 'object') {
    throw new TypeError('report must be an object');
  }
  const fp = input.fp;
  const entry = input.entry;
  const line = input.line;
  if (typeof fp !== 'string' || fp.trim().length === 0) {
    throw new TypeError('report.fp must be a non-empty string');
  }
  if (typeof entry !== 'string' || entry.trim().length === 0) {
    throw new TypeError('report.entry must be a non-empty string');
  }
  if (!isPositiveGeneratedLine(line)) {
    throw new TypeError('report.line must be a positive integer (real generated line)');
  }
  return Object.freeze({ fp, entry, line });
}

/**
 * 防御性白名单提取：即使上游误把 source/stack/draftBody 等字段塞进事件，
 * 外发载荷也只保留三个契约字段。返回 { report, droppedKeys } 或 { ok:false, issues }。
 */
export function pickWireReport(raw) {
  if (raw === null || typeof raw !== 'object') {
    return { ok: false, issues: ['report payload is not an object'] };
  }
  const droppedKeys = Object.keys(raw).filter((k) => !WIRE_REPORT_KEYS.includes(k));
  const picked = { fp: raw.fp, entry: raw.entry, line: raw.line };

  // 容忍来自事件/夹具的数字字符串行号，但不接受浮点、0、负数。
  if (typeof picked.line === 'string' && /^\d+$/.test(picked.line.trim())) {
    picked.line = Number(picked.line.trim());
  }

  try {
    const report = createWireReport(picked);
    return { ok: true, report, droppedKeys };
  } catch (err) {
    return { ok: false, issues: [err.message], droppedKeys };
  }
}

/** 序列化为实际外发的 JSON 文本（键顺序固定，便于字节级核验）。 */
export function serializeWireReport(report) {
  return JSON.stringify(createWireReport(report));
}

/** 文本中是否出现任一禁止外泄的合成私有标记。 */
export function findForbiddenSecrets(text, canaries) {
  const haystack = String(text ?? '');
  return canaries.filter((secret) => haystack.includes(secret));
}

/**
 * 对一组外发载荷做数据最小化核验：
 * 1) 每条载荷反序列化后键集合必须恰为三个白名单键；
 * 2) 序列化文本不得包含任何私有标记/源稿行内容。
 */
export function auditOutboundPayloads(payloads, canaries, draftTexts = []) {
  const violations = [];
  const parsed = [];
  payloads.forEach((payload, index) => {
    const text = typeof payload === 'string' ? payload : JSON.stringify(payload);
    let obj;
    try {
      obj = JSON.parse(text);
    } catch {
      violations.push({ index, kind: 'invalid-json' });
      return;
    }
    const keys = Object.keys(obj).sort();
    const expected = [...WIRE_REPORT_KEYS].sort();
    if (keys.length !== expected.length || keys.some((k, i) => k !== expected[i])) {
      violations.push({ index, kind: 'keys-not-minimal', keys });
    }
    const leakedCanaries = findForbiddenSecrets(text, canaries);
    if (leakedCanaries.length > 0) {
      violations.push({ index, kind: 'canary-leak', secrets: leakedCanaries });
    }
    for (const draft of draftTexts) {
      // 源稿按行检查：任何非空、长度>=8 的源稿行都不得整行出现在报告里。
      const lines = String(draft).split('\n').map((l) => l.trim()).filter((l) => l.length >= 8);
      const hit = lines.find((line) => text.includes(line));
      if (hit) violations.push({ index, kind: 'draft-body-leak', line: hit.slice(0, 48) });
    }
    const picked = pickWireReport(obj);
    if (picked.ok) parsed.push(picked.report);
  });
  return {
    ok: violations.length === 0,
    count: payloads.length,
    violations,
    reports: parsed,
  };
}
