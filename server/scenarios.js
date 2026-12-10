// 全部输入均为本地合成的 NDJSON 数据，不访问任何外部目标。
// 每个场景描述服务端应如何分块发送：
//   initialChunks: 建立连接后立即发送的 Uint8Array 分块
//   pauseAfterInitial: 发送完初始分块后是否暂停，等待 /api/resume?token=...
//   tailChunks: 恢复后发送的分块（可带每块延迟）
//   expectedRecords: 测试用的期望解析结果
//   expectedHits: yes === true 的记录编号序列

const encoder = new TextEncoder();

function record(id, title, yes) {
  // JSON.stringify 会把 title 内的真实换行转义为 \n（两个字符），不影响按行切分
  return encoder.encode(JSON.stringify({ id, title, yes }));
}

function concat(...arrays) {
  const total = arrays.reduce((sum, a) => sum + a.length, 0);
  const out = new Uint8Array(total);
  let offset = 0;
  for (const a of arrays) {
    // 必须从 a.buffer 的 byteOffset 处拷贝：slice() 产生的视图可能共享底层缓冲
    out.set(new Uint8Array(a.buffer, a.byteOffset, a.length), offset);
    offset += a.length;
  }
  return out;
}

// 在一个 Uint8Array 的指定字节位置切成两块
function splitAt(bytes, at) {
  return [bytes.slice(0, at), bytes.slice(at)];
}

// 题面公开样例：
// 编号0《题名校稿》yes=true 的完整 JSON 行（带换行）+ 编号1行的开头，随后服务端暂停；
// 尾段编号2命中，且末尾不换行。期望：暂停时可读编号0，结束命中序列 [0, 2]。
function sampleScenario() {
  const line0 = record(0, '题名校稿', true);
  const line1Full = record(1, '普通题名', false);
  const line2 = record(2, '尾段命中', true); // 末尾刻意不加换行

  // 初始块 = 编号0整行（含换行） + 编号1行的前若干字节（不完整行）
  const line1PrefixLen = Math.max(1, Math.floor(line1Full.length / 2));
  const initial = concat(
    line0, encoder.encode('\n'),
    line1Full.slice(0, line1PrefixLen),
  );

  return {
    name: 'sample',
    pauseAfterInitial: true,
    initialChunks: [initial],
    tailChunks: [
      { bytes: line1Full.slice(line1PrefixLen), delayMs: 30 },
      { bytes: encoder.encode('\n'), delayMs: 30 },
      { bytes: line2, delayMs: 30 }, // 无换行尾行
    ],
    expectedRecords: [
      { id: 0, title: '题名校稿', yes: true },
      { id: 1, title: '普通题名', yes: false },
      { id: 2, title: '尾段命中', yes: true },
    ],
    expectedHits: [0, 2],
  };
}

// UTF-8 多字节边界：一个含中文的 JSON 行被从多字节字符内部连续切开，
// 且块之间带延迟，验证 TextDecoder stream 模式不产生乱码。
function multibyteScenario() {
  const line0 = record(0, '中文标题甲乙丙丁', true);
  const newline = encoder.encode('\n');
  const whole = concat(line0, newline);
  // 取两个相邻的切割点，保证至少一次切在 3 字节中文字符内部
  const cut1 = 4;
  const cut2 = 5;
  const [a, rest1] = splitAt(whole, cut1);
  const [b, rest2] = splitAt(rest1, cut2 - cut1);
  const c = rest2;
  return {
    name: 'multibyte',
    pauseAfterInitial: false,
    initialChunks: [a],
    tailChunks: [
      { bytes: b, delayMs: 40 },
      { bytes: c, delayMs: 40 },
    ],
    expectedRecords: [{ id: 0, title: '中文标题甲乙丙丁', yes: true }],
    expectedHits: [0],
  };
}

// 转义换行：题名里包含真实换行、制表符和引号，序列化后是 \n \t \" 转义序列；
// 同时混入 CRLF 行尾与空行。解析后题名必须还原为原始字符，且记录数不被转义序列影响。
function escapesScenario() {
  const r0 = record(0, '第一行\n第二行\t带"引号"', true);
  const r1 = record(1, '普通', false);
  return {
    name: 'escapes',
    pauseAfterInitial: false,
    initialChunks: [
      r0, encoder.encode('\r\n'),       // CRLF 行尾
      encoder.encode('\n'),             // 空行，应被跳过
    ],
    tailChunks: [
      { bytes: r1, delayMs: 25 },
      { bytes: encoder.encode('\n'), delayMs: 25 },
    ],
    expectedRecords: [
      { id: 0, title: '第一行\n第二行\t带"引号"', yes: true },
      { id: 1, title: '普通', yes: false },
    ],
    expectedHits: [0],
  };
}

// 只有一条不带换行的记录，且连接立即结束
function unterminatedScenario() {
  return {
    name: 'unterminated',
    pauseAfterInitial: false,
    initialChunks: [record(7, '无换行结尾', true)],
    tailChunks: [],
    expectedRecords: [{ id: 7, title: '无换行结尾', yes: true }],
    expectedHits: [7],
  };
}

// 空响应体
function emptyScenario() {
  return {
    name: 'empty',
    pauseAfterInitial: false,
    initialChunks: [],
    tailChunks: [],
    expectedRecords: [],
    expectedHits: [],
  };
}

// 多条记录、每块延迟下发，验证顺序一致性与逐条到达
function multiScenario() {
  const lines = [];
  const expectedRecords = [];
  const expectedHits = [];
  const titles = [' Alpha ', '题名二', 'title three', '题名四', '题名五'];
  for (let id = 0; id < 5; id++) {
    const yes = id === 1 || id === 3;
    const title = titles[id];
    lines.push(record(id, title, yes));
    expectedRecords.push({ id, title, yes });
    if (yes) expectedHits.push(id);
  }
  const tailChunks = [];
  lines.forEach((line, i) => {
    tailChunks.push({ bytes: line, delayMs: 20 });
    if (i < lines.length - 1) {
      tailChunks.push({ bytes: encoder.encode('\n'), delayMs: 20 });
    } else {
      tailChunks.push({ bytes: encoder.encode('\n'), delayMs: 20 });
    }
  });
  return {
    name: 'multi',
    pauseAfterInitial: false,
    initialChunks: [],
    tailChunks,
    expectedRecords,
    expectedHits,
  };
}

export const SCENARIOS = {
  sample: sampleScenario,
  multibyte: multibyteScenario,
  escapes: escapesScenario,
  unterminated: unterminatedScenario,
  empty: emptyScenario,
  multi: multiScenario,
};

export function buildScenario(name) {
  const builder = SCENARIOS[name];
  if (!builder) return null;
  return builder();
}
