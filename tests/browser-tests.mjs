// 真实 DOM 测试：浏览器打开 tests/browser-tests.html 即自动运行。
// 这里验证的是 Node 纯逻辑测试无法覆盖的部分：真实 HTML 解析器对 textarea
// 首个换行的吞除、readonly 框的选择/取值语义、以及编辑后旧底稿是否经
// outerHTML/默认值路径泄漏。
import {
  BOX_COUNT,
  INTERNAL_DRAFTS,
  INTERNAL_MARKERS,
  APPROVED_PROOF,
  APPROVED_TEXTS,
} from '../js/proof-data.js';
import {
  buildPublicFragment,
  utf8ByteLength,
} from '../js/fragment.js';

const results = [];
function check(name, fn) {
  try {
    fn();
    results.push({ name, ok: true });
  } catch (err) {
    results.push({ name, ok: false, detail: err.message });
  }
}
function assert(condition, message) {
  if (!condition) throw new Error(message);
}

// 把片段写入独立文档解析，模拟“读者下载后再打开”。
function parseFragment(fragment) {
  const doc = document.implementation.createHTMLDocument('');
  doc.open();
  doc.write(fragment);
  doc.close();
  return doc;
}

const approvedFragment = buildPublicFragment(APPROVED_TEXTS);
const readerDoc = parseFragment(approvedFragment);
const boxes = readerDoc.querySelectorAll('textarea');

check('片段含 24 个只读文本框', () => {
  assert(boxes.length === BOX_COUNT, `实际框数：${boxes.length}`);
  boxes.forEach((b) => assert(b.hasAttribute('readonly'), '缺少 readonly'));
  assert(!boxes[0].hasAttribute('disabled'), '不得使用 disabled（会禁止选择）');
});

check('真实解析器还原屏上校样：首/末空行、空格、emoji、&、<', () => {
  boxes.forEach((b) => assert(b.value === APPROVED_PROOF,
    `value 与校样不符：${JSON.stringify(b.value)}`));
  const first = boxes[0];
  assert(first.value.startsWith('\n'), '首行空行丢失');
  assert(first.value.endsWith('\n'), '末尾换行丢失');
  assert(first.value.includes('<  😀'), '连续空格或 emoji 丢失');
});

check('只读框中字面 & 可被浏览器选择 API 准确选中并复制', () => {
  const target = boxes[0];
  const ampIndex = target.value.indexOf('&');
  target.setSelectionRange(ampIndex, ampIndex + 1);
  assert(target.selectionStart === ampIndex, '选区起点错误');
  assert(target.selectionEnd === ampIndex + 1, '选区终点错误');
  const selected = target.value.slice(target.selectionStart,
    target.selectionEnd);
  assert(selected === '&', `选中的不是字面 &：${JSON.stringify(selected)}`);
  assert(target.readOnly === true, '只读状态应为 true');
});

check('HTML 源码无底稿残留（含 outerHTML 默认值泄漏路径）', () => {
  // 场景复现：编辑器 textarea 的 value 已改成公开稿，但其初始子节点/默认值
  // 仍是底稿。用真实 DOM 构造这一状态，确认片段构建器不克隆节点源码。
  const live = document.createElement('textarea');
  live.textContent = INTERNAL_DRAFTS[0]; // 元素默认值 = 旧底稿
  live.value = APPROVED_PROOF;           // 脏值 = 屏上公开稿
  assert(live.defaultValue !== APPROVED_PROOF,
    '测试前置：默认值应仍为旧底稿');
  assert(live.outerHTML.includes(INTERNAL_MARKERS[0]),
    '测试前置：outerHTML 应仍能看到旧底稿（这正是泄漏风险点）');

  const rebuilt = buildPublicFragment(Array(BOX_COUNT).fill(live.value));
  for (const marker of INTERNAL_MARKERS) {
    assert(!rebuilt.includes(marker), `片段残留底稿标记：${marker}`);
  }
  assert(!rebuilt.includes('SECRET-'), '片段残留机密编号');
});

check('片段字节体积满足 1274 上限', () => {
  const bytes = utf8ByteLength(approvedFragment);
  assert(bytes <= 1274, `实际 ${bytes} 字节`);
});

check('CRLF 输入经规范化后与 LF 校样片段逐字节相同', () => {
  const crlf = APPROVED_PROOF.replace(/\n/g, '\r\n');
  const fromCrlf = buildPublicFragment(Array(BOX_COUNT).fill(crlf));
  assert(fromCrlf === approvedFragment, '换行规范化结果不一致');
});

check('闭合标签/脚本注入在片段中保持惰性文本', () => {
  const hostile = '</textarea><script>alert(1)</script>';
  const frag = buildPublicFragment([hostile]);
  const doc = parseFragment(frag);
  assert(doc.querySelectorAll('script').length === 0, '片段中出现脚本');
  assert(doc.querySelectorAll('textarea').length === 1, '框结构被破坏');
  assert(doc.querySelector('textarea').value === hostile,
    '注入文本未逐字保留');
});

check('构建耗时符合性能预算', () => {
  const start = performance.now();
  for (let i = 0; i < 100; i += 1) buildPublicFragment(APPROVED_TEXTS);
  const perCall = (performance.now() - start) / 100;
  assert(perCall < 5, `单均耗时 ${perCall.toFixed(3)}ms 超 5ms`);
});

check('连续空格经真实解析器原样保留', () => {
  const frag = buildPublicFragment(['前   后    尾  ']);
  const doc = parseFragment(frag);
  assert(doc.querySelector('textarea').value === '前   后    尾  ',
    '连续空格未保留');
});

// 渲染结果
const list = document.getElementById('results');
let passed = 0;
for (const r of results) {
  const li = document.createElement('li');
  li.className = r.ok ? 'pass' : 'fail';
  li.textContent = `${r.ok ? 'PASS' : 'FAIL'} — ${r.name}` +
    (r.detail ? `：${r.detail}` : '');
  list.append(li);
  if (r.ok) passed += 1;
}
const summary = document.getElementById('summary');
summary.textContent = `${passed}/${results.length} 项通过`;
summary.className = passed === results.length ? 'pass' : 'fail';
window.__browserTestResults = results; // 供无头运行器读取。
