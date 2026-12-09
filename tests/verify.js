// tests/verify.js
// ---------------------------------------------------------------------------
// Real-browser verification runner for the standalone explanation page.
// It drives the actual ../index.html inside a same-origin iframe and asserts
// the task's invariants with genuine DOM interactions (real summary clicks,
// URL entry, toolbar events, API growth). Runs under Chrome via
// scripts/run-browser-tests.mjs or directly in any browser over HTTP.
// ---------------------------------------------------------------------------

import {
  MIN_SLOTS,
  MAX_SLOTS,
  buildCardRecords,
  pickApprovedView,
} from '../assets/cards-data.js';
import { RESTRICTED_MARKERS, auditSerialized, scanHtml, versionTokens } from '../assets/safety.js';

const iframe = document.getElementById('stage');
const resultsEl = document.getElementById('results');
const statusEl = document.getElementById('runner-status');
const jsonEl = document.getElementById('report-json');

const results = [];
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function assert(condition, message) {
  if (!condition) throw new Error(message || 'assertion failed');
}

function renderResult(record) {
  const li = document.createElement('li');
  li.className = 'result-item';

  const badge = document.createElement('span');
  badge.className = `result-badge result-badge--${record.pass ? 'pass' : 'fail'}`;
  badge.textContent = record.pass ? 'PASS' : 'FAIL';

  const body = document.createElement('div');
  const name = document.createElement('div');
  name.className = 'result-name';
  name.textContent = record.name;
  const detail = document.createElement('div');
  detail.className = 'result-detail';
  detail.textContent = record.detail || (record.pass ? '通过' : '');
  body.append(name, detail);

  const ms = document.createElement('span');
  ms.className = 'result-ms';
  ms.textContent = `${record.ms} ms`;

  li.append(badge, body, ms);
  resultsEl.appendChild(li);
}

async function runCheck(name, fn) {
  const started = performance.now();
  try {
    await fn();
    const record = { name, pass: true, detail: '', ms: Math.round(performance.now() - started) };
    results.push(record);
    renderResult(record);
    return record;
  } catch (error) {
    const detail = error && error.message ? error.message : String(error);
    const record = {
      name,
      pass: false,
      detail,
      ms: Math.round(performance.now() - started),
    };
    results.push(record);
    renderResult(record);
    return record;
  }
}

function waitForReady(win, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolve, reject) => {
    const tick = () => {
      try {
        if (
          win
          && win.CardPage
          && win.document
          && win.document.documentElement.dataset.cardPageReady === 'true'
        ) {
          resolve(win);
          return;
        }
      } catch {
        // Cross-origin or about-to-navigate frame: keep polling.
      }
      if (Date.now() > deadline) {
        reject(new Error('被核验页面 CardPage 未在超时内就绪'));
        return;
      }
      setTimeout(tick, 60);
    };
    tick();
  });
}

function goto(src) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`iframe 加载超时: ${src}`)), 20000);
    iframe.addEventListener(
      'load',
      async () => {
        try {
          const win = iframe.contentWindow;
          await waitForReady(win);
          clearTimeout(timer);
          resolve(win);
        } catch (error) {
          clearTimeout(timer);
          reject(error);
        }
      },
      { once: true },
    );
    iframe.src = src;
  });
}

function finishReport(fatalMessage) {
  const report = {
    ok: results.length > 0 && results.every((r) => r.pass) && !fatalMessage,
    total: results.length,
    passed: results.filter((r) => r.pass).length,
    failed: results.filter((r) => !r.pass).length,
    fatal: fatalMessage || null,
    userAgent: navigator.userAgent,
    runnerUrl: location.href,
    finishedAt: new Date().toISOString(),
    results: results.map(({ name, pass, detail, ms }) => ({ name, pass, detail, ms })),
  };
  window.__VERIFY_REPORT__ = report;
  document.body.dataset.status = report.ok ? 'pass' : 'fail';
  statusEl.dataset.state = report.ok ? 'pass' : 'fail';
  statusEl.textContent = report.ok
    ? `全部通过：${report.passed}/${report.total} 个用例`
    : `存在失败：${report.failed}/${report.total} 个用例${fatalMessage ? `；致命错误：${fatalMessage}` : ''}`;
  jsonEl.textContent = JSON.stringify(report, null, 2);
  document.title = report.ok ? 'VERIFY_PASS' : 'VERIFY_FAIL';
  return report;
}

async function main() {
  statusEl.textContent = '核验运行中…';
  let win;
  let doc;

  win = await goto('../index.html?count=30');
  doc = win.document;

  await runCheck('正常入口：默认 30 个卡位渲染，CardPage API 与就绪标记可用', () => {
    assert(win.CardPage && typeof win.CardPage.render === 'function', 'window.CardPage 缺失');
    const cards = doc.querySelectorAll('#card-board .card');
    assert(cards.length === 30, `期望 30 张卡，实际 ${cards.length}`);
    assert(doc.documentElement.dataset.cardPageReady === 'true', '缺少 ready 标记');
    const summary = doc.getElementById('board-summary').textContent;
    assert(summary.includes('甲 15') && summary.includes('乙 15'), `状态栏计数异常：${summary}`);
  });

  await runCheck('样板约束：整页恰好 2 个 template，且都是 body 顶层样板', () => {
    const all = doc.querySelectorAll('template');
    const topLevel = doc.body.querySelectorAll(':scope > template');
    assert(all.length === 2, `document.querySelectorAll('template') = ${all.length}`);
    assert(topLevel.length === 2, `body 顶层 template = ${topLevel.length}`);
    assert(!!doc.getElementById('tpl-jia'), '缺少 #tpl-jia');
    assert(!!doc.getElementById('tpl-yi'), '缺少 #tpl-yi');
    assert(win.CardPage.TEMPLATE_IDS.join('|') === 'tpl-jia|tpl-yi', 'TEMPLATE_IDS 不符');
    // Template contents must themselves be serialization-clean at rest.
    for (const id of win.CardPage.TEMPLATE_IDS) {
      const audit = auditSerialized(doc.getElementById(id).innerHTML);
      assert(audit.ok, `样板 ${id} 序列化含受限内容 ${audit.hitCount} 处`);
    }
  });

  win = await goto('../index.html?count=24');
  doc = win.document;
  await runCheck('边界条件 ?count=24：24 卡位、甲 12 / 乙 12、末位为乙', () => {
    assert(doc.querySelectorAll('#card-board .card').length === 24, '卡位总数');
    assert(doc.querySelectorAll('.card--jia').length === 12, '甲数量');
    assert(doc.querySelectorAll('.card--yi').length === 12, '乙数量');
    assert(doc.getElementById('slot-24').classList.contains('card--yi'), '第 24 位应为乙');
    assert(doc.getElementById('slot-01').classList.contains('card--jia'), '第 1 位应为甲');
  });

  win = await goto('../index.html?count=37');
  doc = win.document;
  await runCheck('边界条件 ?count=37：37 卡位、甲 19 / 乙 18、末位为甲', () => {
    assert(doc.querySelectorAll('#card-board .card').length === 37, '卡位总数');
    assert(doc.querySelectorAll('.card--jia').length === 19, `甲数量 ${doc.querySelectorAll('.card--jia').length}`);
    assert(doc.querySelectorAll('.card--yi').length === 18, `乙数量 ${doc.querySelectorAll('.card--yi').length}`);
    assert(doc.getElementById('slot-37').classList.contains('card--jia'), '第 37 位应为甲');
    assert(doc.getElementById('slot-36').classList.contains('card--yi'), '第 36 位应为乙');
  });

  win = await goto('../index.html?count=99');
  doc = win.document;
  await runCheck('防御边界：?count=99 越界钳制为 37 并给出提示', () => {
    assert(doc.querySelectorAll('#card-board .card').length === 37, '应钳制到 37');
    const notice = doc.getElementById('notice').textContent;
    assert(notice.includes('37'), `提示未说明边界值：${notice}`);
  });

  win = await goto('../index.html?count=5');
  doc = win.document;
  await runCheck('防御边界：?count=5 越界钳制为 24 并给出提示', () => {
    assert(doc.querySelectorAll('#card-board .card').length === 24, '应钳制到 24');
    const notice = doc.getElementById('notice').textContent;
    assert(notice.includes('24'), `提示未说明边界值：${notice}`);
  });

  win = await goto('../index.html?count=30');
  doc = win.document;

  await runCheck(
    '24–37 全矩阵：交错顺序、标题逐字对应、惰性实例化、展开版本唯一对应、各层序列化干净',
    () => {
      for (let n = MIN_SLOTS; n <= MAX_SLOTS; n += 1) {
        const records = buildCardRecords(n);
        win.CardPage.render({ count: n });

        const cards = doc.querySelectorAll('#card-board .card');
        assert(cards.length === n, `n=${n}：卡片数 ${cards.length}`);
        assert(doc.querySelectorAll('template').length === 2, `n=${n}：样板数量异常`);

        for (let p = 1; p <= n; p += 1) {
          const rec = records[p - 1];
          const card = doc.getElementById(rec.id);
          assert(card, `n=${n}：缺少卡片 ${rec.id}`);
          assert(card.classList.contains(`card--${rec.kind}`), `n=${n} p=${p}：类型样式不符`);
          assert(card.dataset.kind === rec.kind, `n=${n} p=${p}：data-kind 不符`);
          assert(card.dataset.version === rec.version,
            `n=${n} p=${p}：data-version ${card.dataset.version} !== ${rec.version}`);

          const titleText = card.querySelector('[data-role="title-text"]');
          assert(titleText.textContent === rec.title,
            `n=${n} p=${p}：立即标题与本卡记录不一致\n实际：${titleText.textContent}\n期望：${rec.title}`);
          assert(titleText.textContent.includes(rec.code), `n=${n} p=${p}：标题缺编号 ${rec.code}`);
          assert(titleText.textContent.includes(rec.version), `n=${n} p=${p}：标题缺版本 ${rec.version}`);

          const inner = card.querySelector('.layer--inner');
          const detail = card.querySelector('[data-role="detail"]');
          assert(detail.textContent.trim() === '', `n=${n} p=${p}：第二层在展开前不应有实例化正文`);
          assert(card.dataset.instantiated === 'false', `n=${n} p=${p}：初始实例化标记错误`);

          // Real user activation: clicking the native inner <summary>.
          inner.querySelector('summary').click();

          assert(card.dataset.instantiated === 'true', `n=${n} p=${p}：点击后未标记实例化`);
          const detailText = detail.textContent;
          assert(detailText.includes(rec.version), `n=${n} p=${p}：展开文字缺本卡版本 ${rec.version}`);
          assert(detailText.includes(rec.code), `n=${n} p=${p}：展开文字缺本卡编号 ${rec.code}`);

          const tokens = versionTokens(detailText);
          assert(tokens.length >= 1, `n=${n} p=${p}：展开文字未找到版本令牌`);
          assert(tokens.every((token) => token === rec.version),
            `n=${n} p=${p}：展开文字出现异卡版本令牌 ${tokens.join(', ')}（本卡应为 ${rec.version}）`);

          const layers = [
            ['template-jia', doc.getElementById('tpl-jia').innerHTML],
            ['template-yi', doc.getElementById('tpl-yi').innerHTML],
            ['card', card.outerHTML],
            ['title-layer', card.querySelector('.card__title').outerHTML],
            ['inner-layer', inner.outerHTML],
          ];
          for (const [layerName, serialized] of layers) {
            const audit = auditSerialized(serialized);
            assert(audit.ok, `n=${n} p=${p}：${layerName} 序列化发现受限内容 ${audit.hitCount} 处`);
          }
        }
      }
    },
  );

  await runCheck('惰性实例化幂等：重复点击第二层不会重复生成正文', () => {
    const card = doc.getElementById('slot-01');
    const detail = card.querySelector('[data-role="detail"]');
    const childCount = detail.children.length;
    const summary = card.querySelector('.layer--inner summary');
    summary.click();
    summary.click();
    assert(detail.children.length === childCount, '重复实例化导致正文节点重复');
    assert(card.dataset.instantiated === 'true', '实例化标记丢失');
  });

  await runCheck('防串卡回归：首卡 v1.1.0 与第 37 卡 v1.37.0 标题/展开各自对应', () => {
    const first = doc.getElementById('slot-01');
    const last = doc.getElementById('slot-37');
    assert(first.querySelector('.card__title-text').textContent.includes('v1.1.0'), '首卡标题版本');
    assert(first.querySelector('[data-role="detail"]').textContent.includes('v1.1.0'), '首卡展开版本');
    assert(last.querySelector('.card__title-text').textContent.includes('v1.37.0'), '末卡标题版本');
    assert(last.querySelector('[data-role="detail"]').textContent.includes('v1.37.0'), '末卡展开版本');
    assert(!last.querySelector('[data-role="detail"]').textContent.includes('v1.1.0'), '末卡正文混入首卡版本');
    assert(!first.querySelector('[data-role="detail"]').textContent.includes('v1.37.0'), '首卡正文混入末卡版本');
  });

  await runCheck('样板复用增长：24 → 39 卡后仍是同一对 2 个样板节点，新卡版本正确', () => {
    win.CardPage.render({ count: 24 });
    const tplJia = doc.getElementById('tpl-jia');
    const tplYi = doc.getElementById('tpl-yi');

    for (let i = 0; i < 15; i += 1) win.CardPage.addSlot();

    assert(doc.querySelectorAll('#card-board .card').length === 39, '增长后卡片数应为 39');
    assert(doc.querySelectorAll('template').length === 2, '增长后 template 数量必须仍为 2');
    assert(doc.getElementById('tpl-jia') === tplJia && doc.getElementById('tpl-yi') === tplYi,
      '顶层样板节点被替换/重建');
    assert(doc.querySelectorAll('#card-board template').length === 0, '卡位列表内不应出现新样板');

    win.CardPage.instantiateAll();
    const records = win.CardPage.getRecords();
    assert(records.length === 39, 'API 记录数');
    for (const record of records) {
      const card = doc.getElementById(record.id);
      assert(card, `增长后缺少卡片 ${record.id}`);
      const expectedTemplate = record.kind === 'jia' ? 'tpl-jia' : 'tpl-yi';
      assert(card.dataset.template === expectedTemplate, `${record.id} 未引用正确样板`);
      const text = card.querySelector('[data-role="detail"]').textContent;
      assert(text.includes(record.version), `增长卡 ${record.code} 展开文字缺版本 ${record.version}`);
      assert(versionTokens(text).every((t) => t === record.version), `增长卡 ${record.code} 版本令牌串卡`);
    }
  });

  await runCheck('页面自检 API：37 卡全部展开后 audit() 与整页序列化均通过', () => {
    win.CardPage.render({ count: 37 });
    win.CardPage.instantiateAll();
    const report = win.CardPage.audit();
    assert(report.ok === true, `audit 未通过：${JSON.stringify({
      violations: report.violations,
      versionMismatches: report.versionMismatches,
      fullDocumentClean: report.fullDocumentClean,
    })}`);
    assert(report.templateCount === 2, 'report.templateCount');
    assert(report.topLevelTemplateCount === 2, 'report.topLevelTemplateCount');
    assert(report.cardCount === 37, 'report.cardCount');
    assert(report.violations.length === 0, 'violations 非空');
    assert(report.versionMismatches.length === 0, 'versionMismatches 非空');
    assert(report.fullDocumentClean === true, '整页序列化扫描未通过');
    assert(win.__CARD_AUDIT__ && win.__CARD_AUDIT__.ok === true, 'window.__CARD_AUDIT__ 缺失或失败');

    // Independent re-scan of the live iframe document after the report rendered.
    const fullScan = auditSerialized(doc.documentElement.outerHTML);
    assert(fullScan.ok, `runner 独立整页扫描命中 ${fullScan.hitCount} 处`);
  });

  await runCheck('阴性对照：合成受限探针能被检出；白名单投影丢弃额外字段', () => {
    const marker = RESTRICTED_MARKERS[0];
    assert(marker.length > 0, '探针为空（码点构造失败）');
    const dirtySample = `合成阴性对照片段 ${marker} 不得进入任何层`;
    assert(scanHtml(dirtySample).length >= 1, '扫描器未检出已知探针（测试本身失效）');
    assert(auditSerialized(dirtySample).ok === false, '含探针样本应判为不通过');
    assert(auditSerialized('全部为获准合成文字，版本 v1.2.0 与编号 J-02').ok === true, '干净样本误报');

    const record = buildCardRecords(1)[0];
    record.secretInternalNote = `${marker} 额外未获准字段`;
    const view = pickApprovedView(record);
    assert(!Object.prototype.hasOwnProperty.call(view, 'secretInternalNote'), '白名单投影未丢弃额外字段');
    assert(auditSerialized(JSON.stringify(view)).ok, '投影后的视图序列化仍含受限内容');
  });

  await runCheck('工具栏真实交互：下拉切换、全部展开/收起、追加卡位', () => {
    const select = doc.getElementById('count-select');
    assert(select.options.length === MAX_SLOTS - MIN_SLOTS + 1, '下拉选项数应为 14');

    select.value = '24';
    select.dispatchEvent(new win.Event('change', { bubbles: true }));
    assert(doc.querySelectorAll('#card-board .card').length === 24, '下拉切到 24 失败');
    assert(win.location.search.includes('count=24'), `URL 未同步：${win.location.search}`);

    doc.getElementById('expand-all-btn').click();
    const inners = Array.from(doc.querySelectorAll('.layer--inner'));
    assert(inners.length === 24, '内层数量');
    for (const inner of inners) {
      assert(inner.open === true, '全部展开后仍有内层关闭');
      assert(inner.querySelector('[data-role="detail"]').textContent.trim().length > 0, '展开后正文为空');
    }

    doc.getElementById('collapse-all-btn').click();
    for (const inner of inners) assert(inner.open === false, '全部收起后仍有内层打开');

    doc.getElementById('add-slot-btn').click();
    assert(doc.querySelectorAll('#card-board .card').length === 25, '追加按钮未增加卡位');
    assert(doc.querySelectorAll('template').length === 2, '追加后样板数量变化');

    select.value = '30';
    select.dispatchEvent(new win.Event('change', { bubbles: true }));
    assert(doc.querySelectorAll('#card-board .card').length === 30, '下拉切回 30 失败');
  });

  await runCheck('程序化打开：直接设置 inner.open=true（无点击）同样惰性实例化且版本正确', async () => {
    win.CardPage.render({ count: 24 });
    const card = doc.getElementById('slot-12'); // 第 12 位为乙，版本 v2.12.0
    assert(card.dataset.version === 'v2.12.0', `前置版本异常：${card.dataset.version}`);
    const inner = card.querySelector('.layer--inner');
    const detail = card.querySelector('[data-role="detail"]');
    assert(detail.textContent.trim() === '', '新渲染卡片第二层应为空');

    inner.open = true;
    // MutationObserver / toggle 回调可能在当前同步栈之后投递，等待一个事件循环。
    await sleep(100);

    assert(card.dataset.instantiated === 'true', '程序化 open 后未实例化');
    const text = detail.textContent;
    assert(text.includes('v2.12.0') && text.includes('Y-12'), '程序化展开的内容版本/编号不符');
    assert(versionTokens(text).every((token) => token === 'v2.12.0'), '程序化展开出现异卡版本令牌');
    assert(auditSerialized(card.outerHTML).ok, '程序化展开后整卡序列化不干净');
  });

  finishReport();
}

main().catch((error) => {
  // If the runner itself failed before finishing, still expose a report so the
  // CDP driver can report the fatal error instead of timing out.
  console.error('[verify] fatal', error);
  try {
    finishReport(error && error.message ? error.message : String(error));
  } catch {
    window.__VERIFY_REPORT__ = { ok: false, fatal: String(error), results };
    document.title = 'VERIFY_FAIL';
  }
});
