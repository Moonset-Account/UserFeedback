// 集成测试：真实 HTTP 服务（localhost）+ 真实定时器，端到端验证。
// 运行：node test/integration.test.mjs
import http from 'node:http';
import { createServer } from '../server.mjs';
import { createSuggestController } from '../public/suggest-controller.js';

let failures = 0;
function check(name, cond, detail = '') {
  if (cond) {
    console.log(`✓ ${name}`);
  } else {
    failures++;
    console.error(`✗ ${name}${detail ? ` —— ${detail}` : ''}`);
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function getJson(port, path) {
  return new Promise((resolve, reject) => {
    http
      .get({ host: '127.0.0.1', port, path }, (res) => {
        let body = '';
        res.on('data', (c) => (body += c));
        res.on('end', () => {
          try {
            resolve(JSON.parse(body));
          } catch (e) {
            reject(e);
          }
        });
      })
      .on('error', reject);
  });
}

const server = createServer();
await new Promise((r) => server.listen(0, '127.0.0.1', r));
const port = server.address().port;

try {
  // A. 服务端可模拟乱序：慢请求先发、快请求后发，快者先完成
  {
    const order = [];
    const slow = getJson(port, '/api/suggest?q=slow&delay=300').then((d) => order.push(['slow', d]));
    const fast = getJson(port, '/api/suggest?q=fast&delay=10').then((d) => order.push(['fast', d]));
    await Promise.all([slow, fast]);
    check('服务端支持乱序响应（快请求先完成）', order[0][0] === 'fast');
    check('响应携带原查询文本', order[0][1].query === 'fast' && order[1][1].query === 'slow');
  }

  // B. 完整场景：三个窗口 × 32 段输入（共 96 段），窗口 3 末尾清空再重输
  {
    await getJson(port, '/api/reset');
    const controller = createSuggestController({
      debounceMs: 60,
      fetchSuggestions: (q) =>
        getJson(port, `/api/suggest?q=${encodeURIComponent(q)}`).then((d) => d.suggestions),
    });
    const burst = (prefix, segments = 32) => {
      for (let i = 1; i <= segments; i++) {
        controller.onInput(`${prefix}-${String(i).padStart(2, '0')}`);
      }
    };

    burst('w1');
    await sleep(150);
    burst('w2');
    await sleep(150);
    burst('w3', 31);
    controller.onInput(''); // 清空
    const afterClear = controller.getState();
    check('清空后候选立即为空', afterClear.suggestions.length === 0);
    controller.onInput('w3-final'); // 同帧重新输入
    await sleep(800); // 等待全部在途响应落地

    const stats = await getJson(port, '/api/stats');
    check(
      '96 段输入远端最多收到 3 次查询',
      stats.count <= 3,
      `实际 ${stats.count} 次`
    );
    check(
      '远端收到的恰为三个窗口的最终值',
      JSON.stringify(stats.log.map((e) => e.query)) ===
        JSON.stringify(['w1-32', 'w2-32', 'w3-final']),
      JSON.stringify(stats.log.map((e) => e.query))
    );

    const st = controller.getState();
    check('仅当前输入的结果可见', st.committedQuery === 'w3-final');
    check(
      '候选全部属于当前输入',
      st.suggestions.length === 5 && st.suggestions.every((s) => s.startsWith('w3-final ·'))
    );
  }

  // C. 跨窗口在途响应（真实网络）：窗口 1 慢响应在窗口 2 期间到达，不得覆盖
  {
    await getJson(port, '/api/reset');
    const controller = createSuggestController({
      debounceMs: 60,
      fetchSuggestions: (q) => {
        const delay = q === 'old-32' ? 400 : 30; // 窗口 1 的响应必然跨窗口迟到
        return getJson(port, `/api/suggest?q=${encodeURIComponent(q)}&delay=${delay}`).then(
          (d) => d.suggestions
        );
      },
    });
    for (let i = 1; i <= 32; i++) controller.onInput(`old-${String(i).padStart(2, '0')}`);
    await sleep(150); // old-32 已派发，在途 400ms
    for (let i = 1; i <= 32; i++) controller.onInput(`new-${String(i).padStart(2, '0')}`);
    await sleep(150); // new-32 已派发并返回
    check(
      '跨窗口迟到响应到达前展示新结果',
      controller.getState().committedQuery === 'new-32'
    );
    await sleep(500); // old-32 迟到到达
    check(
      '跨窗口迟到响应不覆盖新结果',
      controller.getState().committedQuery === 'new-32'
    );
  }
} finally {
  server.close();
}

console.log(failures === 0 ? '\n全部通过' : `\n${failures} 项失败`);
process.exit(failures === 0 ? 0 : 1);
