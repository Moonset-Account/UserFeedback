// 浏览器端：增量读取 NDJSON 流，换行终止的行立即解析并渲染。
import { createNdjsonParser } from '/ndjson-parser.js';

const $ = (id) => document.getElementById(id);
const scenarioSelect = $('scenario');
const startBtn = $('startBtn');
const resumeBtn = $('resumeBtn');
const clearBtn = $('clearBtn');
const selftestBtn = $('selftestBtn');
const connState = $('connState');
const counterEl = $('counter');
const hitCounterEl = $('hitCounter');
const latencyEl = $('latency');
const recordList = $('recordList');
const testResults = $('testResults');

function setConnState(text, cls) {
  connState.textContent = `连接：${text}`;
  connState.className = `badge ${cls}`;
}

function clearView() {
  recordList.innerHTML = '';
  counterEl.textContent = '已接收记录：0';
  hitCounterEl.textContent = '命中序列：[]';
  latencyEl.textContent = '首条命中可见耗时：—';
  testResults.innerHTML = '';
}

function renderRecord(record, index) {
  const li = document.createElement('li');
  if (record.yes === true) li.classList.add('hit');

  const head = document.createElement('div');
  const title = document.createElement('strong');
  title.textContent = `#${record.id} ${record.title}`; // textContent 天然防止注入
  const meta = document.createElement('span');
  meta.className = 'meta';
  meta.textContent = `yes=${String(record.yes)}，到达序号=${index}`;
  head.append(title, meta);

  const pre = document.createElement('pre');
  pre.textContent = JSON.stringify(record);

  li.append(head, pre);
  recordList.appendChild(li);
}

// 核心：发起流式请求并逐条回调。
// onState('headers', { token }) 在响应头到达时触发（暂停场景此时即可拿到恢复 token）；
// promise 在连接完整结束后 resolve。
function openStream(scenarioName, { onRecord, onError, onState } = {}) {
  const controller = new AbortController();
  const startedAt = performance.now();
  const promise = (async () => {
    const response = await fetch(`/api/stream?scenario=${encodeURIComponent(scenarioName)}`, {
      signal: controller.signal,
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const token = response.headers.get('X-Resume-Token');
    if (onState) onState('headers', { token });

    const parser = createNdjsonParser({ onRecord, onError });
    const reader = response.body.getReader();
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      if (value) parser.push(value);
    }
    parser.flush();
    return { token, elapsedMs: performance.now() - startedAt };
  })();
  return { promise, abort: () => controller.abort() };
}

async function resumeWith(token) {
  const r = await fetch(`/api/resume?token=${encodeURIComponent(token)}`);
  if (!r.ok) throw new Error(`resume failed: HTTP ${r.status}`);
  return r.json();
}

// ---------- 手动演示模式 ----------

async function startManual() {
  clearView();
  startBtn.disabled = true;
  resumeBtn.disabled = true;
  setConnState('读取中…', 'live');

  const startedAt = performance.now();
  let count = 0;
  const hits = [];
  let resolveHeaders;
  const headersPromise = new Promise((resolve) => { resolveHeaders = resolve; });

  const stream = openStream(scenarioSelect.value, {
    onState: (_state, { token }) => {
      if (token) setConnState('暂停中（首条换行终止的命中已可见）', 'live');
      resolveHeaders(token);
    },
    onRecord: (record) => {
      renderRecord(record, count);
      count += 1;
      counterEl.textContent = `已接收记录：${count}`;
      if (record.yes === true) {
        if (hits.length === 0) {
          latencyEl.textContent =
            `首条命中可见耗时：${Math.round(performance.now() - startedAt)} ms（连接尚未结束）`;
        }
        hits.push(record.id);
        hitCounterEl.textContent = `命中序列：[${hits.join(', ')}]`;
      }
    },
    onError: (err, line) => console.error('坏行跳过：', err, line),
  });

  try {
    const resumeToken = await headersPromise;
    if (resumeToken) {
      resumeBtn.disabled = false;
      await new Promise((resolve) => resumeBtn.addEventListener('click', resolve, { once: true }));
      resumeBtn.disabled = true;
      setConnState('尾段读取中…', 'live');
      await resumeWith(resumeToken);
    }
    await stream.promise;
    setConnState('已结束', 'done');
  } catch (err) {
    setConnState(`异常：${err.message}`, 'idle');
  } finally {
    startBtn.disabled = false;
    resumeBtn.disabled = true;
  }
}

// ---------- 浏览器内置自测（真实 fetch + 真实 DOM，全部 localhost 合成数据） ----------

function waitUntil(check, { timeout = 5000, interval = 20 } = {}) {
  return new Promise((resolve, reject) => {
    const deadline = Date.now() + timeout;
    (function tick() {
      let value;
      try { value = check(); } catch { /* 断言尚未满足 */ }
      if (value) return resolve(value);
      if (Date.now() > deadline) return reject(new Error('waitUntil 超时'));
      setTimeout(tick, interval);
    })();
  });
}

const deepEqual = (a, b) => JSON.stringify(a) === JSON.stringify(b);

function report(name, pass, detail) {
  const li = document.createElement('li');
  li.className = pass ? 'pass' : 'fail';
  li.textContent = `${pass ? 'PASS' : 'FAIL'} — ${name}`;
  if (detail) {
    const span = document.createElement('span');
    span.className = 'detail';
    span.textContent = detail;
    li.appendChild(span);
  }
  testResults.appendChild(li);
  return pass;
}

async function collectScenario(name) {
  const records = [];
  const errors = [];
  const stream = openStream(name, {
    onRecord: (r) => records.push(r),
    onError: (e, line) => errors.push({ message: e.message, line }),
  });
  const { token } = await stream.promise;
  return { records, errors, token };
}

async function runSelfTests() {
  testResults.innerHTML = '';
  selftestBtn.disabled = true;
  let passed = 0;
  let total = 0;
  const t = async (name, fn) => {
    total += 1;
    try {
      const detail = await fn();
      if (report(name, true, detail)) passed += 1;
    } catch (err) {
      report(name, false, err.stack || err.message);
    }
  };

  // 1. 题面样例：暂停期间编号0必须已可见，恢复后命中序列为 [0,2]
  await t('sample：暂停时仅编号0可见，恢复后命中 [0,2] 且顺序一致', async () => {
    const seen = [];
    let token = null;
    let domIndex = 0;
    const stream = openStream('sample', {
      onState: (_s, info) => { token = info.token; },
      // 同步渲染到真实 DOM，使“暂停期间第一条命中已可见”成为可观察的 DOM 事实
      onRecord: (r) => { seen.push(r); renderRecord(r, domIndex++); },
    });
    try {
      await waitUntil(() => token !== null && seen.length >= 1);
      // 暂停态宽限观察：确认不会提前出现第二条
      await new Promise((r) => setTimeout(r, 150));
      if (seen.length !== 1 || seen[0].id !== 0 || seen[0].title !== '题名校稿' || seen[0].yes !== true) {
        throw new Error(`暂停态可见内容不符：${JSON.stringify(seen)}`);
      }
      // 关键断言：此时 DOM 中编号0已渲染，而连接仍未结束
      const renderedIds = [...recordList.querySelectorAll('li strong')].map((el) => el.textContent);
      if (!renderedIds.some((txt) => txt.startsWith('#0 '))) {
        throw new Error('编号0未在暂停期间渲染到 DOM');
      }
      await resumeWith(token);
      await stream.promise;
      if (seen.length !== 3) throw new Error(`应收到3条记录，实际 ${seen.length}`);
      const hits = seen.filter((r) => r.yes === true).map((r) => r.id);
      if (!deepEqual(hits, [0, 2])) throw new Error(`命中序列应为 [0,2]，实际 ${JSON.stringify(hits)}`);
      if (!deepEqual(seen.map((r) => r.id), [0, 1, 2])) throw new Error('记录顺序被打乱');
      return '暂停态仅 id=0 可见且已入 DOM → 恢复后 3 条，命中 [0,2]，无换行尾行也已交付';
    } catch (err) {
      stream.abort();
      throw err;
    } finally {
      recordList.innerHTML = ''; // 自测渲染内容与手动演示视图隔离
    }
  });

  // 2. 多字节跨块
  await t('multibyte：中文被从多字节字符内部切开后仍完整无乱码', async () => {
    const { records, errors } = await collectScenario('multibyte');
    if (errors.length) throw new Error(`存在解析错误：${JSON.stringify(errors)}`);
    if (records.length !== 1 || records[0].title !== '中文标题甲乙丙丁' || records[0].yes !== true) {
      throw new Error(`解析结果不符：${JSON.stringify(records)}`);
    }
    return 'TextDecoder stream 模式正确拼接跨块 UTF-8 字节';
  });

  // 3. 转义与行尾
  await t('escapes：转义换行/引号还原、CRLF 与空行不产生多余记录', async () => {
    const { records, errors } = await collectScenario('escapes');
    if (errors.length) throw new Error(`存在解析错误：${JSON.stringify(errors)}`);
    const expected = [
      { id: 0, title: '第一行\n第二行\t带"引号"', yes: true },
      { id: 1, title: '普通', yes: false },
    ];
    if (!deepEqual(records, expected)) throw new Error(`结果不符：${JSON.stringify(records)}`);
    return '字符串内 \\n 转义未被误切，题名中的真实换行/制表符/引号完整还原';
  });

  // 4. 无换行尾行
  await t('unterminated：最后一行没有换行符，flush 时仍交付', async () => {
    const { records } = await collectScenario('unterminated');
    if (!deepEqual(records, [{ id: 7, title: '无换行结尾', yes: true }])) {
      throw new Error(`结果不符：${JSON.stringify(records)}`);
    }
    return 'flush() 正确处理残留缓冲';
  });

  // 5. 空响应
  await t('empty：空响应体不产出记录也不报错', async () => {
    const { records, errors } = await collectScenario('empty');
    if (records.length !== 0 || errors.length !== 0) {
      throw new Error(`结果不符：records=${JSON.stringify(records)} errors=${JSON.stringify(errors)}`);
    }
    return '空流安全结束';
  });

  // 6. 多行顺序
  await t('multi：5 条延迟下发记录顺序一致，命中 [1,3]', async () => {
    const { records, errors } = await collectScenario('multi');
    if (errors.length) throw new Error(`存在解析错误：${JSON.stringify(errors)}`);
    if (records.length !== 5) throw new Error(`应有5条，实际 ${records.length}`);
    if (!deepEqual(records.map((r) => r.id), [0, 1, 2, 3, 4])) throw new Error('顺序不一致');
    const hits = records.filter((r) => r.yes === true).map((r) => r.id);
    if (!deepEqual(hits, [1, 3])) throw new Error(`命中应为 [1,3]，实际 ${JSON.stringify(hits)}`);
    return '分块延迟下逐条到达且顺序稳定';
  });

  const summary = document.createElement('li');
  summary.className = passed === total ? 'pass' : 'fail';
  summary.textContent = `自测汇总：${passed}/${total} 通过`;
  testResults.appendChild(summary);
  selftestBtn.disabled = false;
}

startBtn.addEventListener('click', startManual);
clearBtn.addEventListener('click', () => clearView());
selftestBtn.addEventListener('click', runSelfTests);
