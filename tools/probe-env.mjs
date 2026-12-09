// 环境探测：确认 Node 可运行脚本、可派生 Chrome、可监听 localhost。
import { spawnSync } from 'node:child_process';
import { createServer } from 'node:net';

console.log('node', process.version);

const chromeCandidates = [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
];
for (const bin of chromeCandidates) {
  const r = spawnSync(bin, ['--version'], { encoding: 'utf8', timeout: 10000 });
  if (r.status === 0) {
    console.log('CHROME_OK', bin, r.stdout.trim());
  } else {
    console.log('CHROME_MISSING', bin, 'status=', r.status, (r.error?.message || r.stderr || '').slice(0, 160));
  }
}

await new Promise((resolve) => {
  const s = createServer();
  s.listen(0, '127.0.0.1', () => {
    console.log('NET_OK ephemeral port', s.address().port);
    s.close(resolve);
  });
  s.on('error', (e) => {
    console.log('NET_FAIL', e.message);
    resolve();
  });
});
