// 最小断言与测试报告工具：零依赖，结果同时输出到控制台和页面。

export class Assert {
  constructor(name) {
    this.name = name;
    this.results = []; // { ok, name, detail }
  }

  _record(ok, name, detail = '') {
    this.results.push({ ok: !!ok, name, detail });
  }

  equal(actual, expected, name) {
    const ok = actual === expected;
    this._record(
      ok,
      name,
      ok ? '' : `expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`,
    );
  }

  approxEqual(actual, expected, epsilon, name) {
    const ok = Math.abs(actual - expected) <= epsilon;
    this._record(
      ok,
      name,
      ok ? '' : `expected ~${expected} (±${epsilon}), got ${actual}`,
    );
  }

  truthy(value, name) {
    this._record(!!value, name, value ? '' : `got ${JSON.stringify(value)}`);
  }

  fail(name, detail) {
    this._record(false, name, detail);
  }

  pass(name) {
    this._record(true, name, '');
  }

  get ok() {
    return this.results.every((r) => r.ok);
  }

  get count() {
    return this.results.length;
  }

  get failedCount() {
    return this.results.filter((r) => !r.ok).length;
  }
}

const PALETTE = {
  ok: '#1f9d55',
  bad: '#c0392b',
  muted: '#5b6472',
};

export function renderReport(element, suites) {
  element.innerHTML = '';
  let allOk = true;
  let total = 0;
  let failed = 0;

  for (const suite of suites) {
    allOk = allOk && suite.ok;
    total += suite.count;
    failed += suite.failedCount;

    const card = document.createElement('section');
    card.className = 'suite';
    const head = document.createElement('h3');
    head.textContent = `${suite.ok ? '✔' : '✘'} ${suite.name} （${suite.count - suite.failedCount}/${suite.count} 通过）`;
    head.style.color = suite.ok ? PALETTE.ok : PALETTE.bad;
    card.appendChild(head);

    const ul = document.createElement('ul');
    for (const r of suite.results) {
      const li = document.createElement('li');
      li.className = r.ok ? 'check ok' : 'check bad';
      li.textContent = `${r.ok ? '✔' : '✘'} ${r.name}${r.detail ? ` —— ${r.detail}` : ''}`;
      ul.appendChild(li);
    }
    card.appendChild(ul);
    element.appendChild(card);
  }

  const summary = document.createElement('footer');
  summary.id = 'summary';
  summary.style.borderColor = allOk ? PALETTE.ok : PALETTE.bad;
  summary.innerHTML =
    `<strong style="color:${allOk ? PALETTE.ok : PALETTE.bad}">` +
    (allOk ? '全部通过' : '存在失败项') +
    `</strong> · 断言 ${total} 条 · 失败 ${failed} 条` +
    (allOk ? '' : '（对照实现出现预期内失败属正常，见下方说明）');
  element.appendChild(summary);

  // 控制台镜像，方便用浏览器开发者工具或 headless 抓取
  for (const suite of suites) {
    const tag = `[${suite.ok ? 'PASS' : 'FAIL'}] ${suite.name}`;
    console[suite.ok ? 'log' : 'warn'](tag);
    for (const r of suite.results) {
      if (!r.ok) console.warn(`    - ${r.name} ${r.detail}`);
    }
  }
  return { allOk, total, failed };
}
