// 极简 CDP 客户端：仅用于本地无头浏览器端到端测试，不访问外部网络。
import { spawn } from 'node:child_process';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';

export const CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';

export async function launchChrome({ userDataDir } = {}) {
  const dir = userDataDir ?? path.join(os.tmpdir(), `cdp-${process.pid}-${Date.now()}`);
  await fs.mkdir(dir, { recursive: true });
  const child = spawn(CHROME, [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    `--user-data-dir=${dir}`,
    '--remote-debugging-port=0',
    '--no-proxy-server',
    '--disable-background-networking',
    '--disable-component-update',
    '--disable-sync',
    '--disable-extensions',
    '--disable-features=Translate,OptimizationHints',
    '--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1',
    'about:blank',
  ], { stdio: ['ignore', 'ignore', 'pipe'] });

  let stderr = '';
  child.stderr.on('data', (d) => { stderr += d.toString(); });

  const portFile = path.join(dir, 'DevToolsActivePort');
  const deadline = Date.now() + 20000;
  let content = null;
  while (Date.now() < deadline) {
    try { content = await fs.readFile(portFile, 'utf8'); break; } catch { await new Promise((r) => setTimeout(r, 80)); }
  }
  if (!content) {
    child.kill('SIGKILL');
    throw new Error(`Chrome 未能启动：${stderr.slice(0, 500)}`);
  }
  const [port, wsPath] = content.trim().split('\n');
  const client = await connect(`ws://127.0.0.1:${port}${wsPath}`);

  const target = await client.send('Target.createTarget', { url: 'about:blank' });
  const targetId = target.result.targetId;
  const attached = await client.send('Target.attachToTarget', { targetId, flatten: true });
  const sessionId = attached.result.sessionId;

  const close = async () => {
    try { client.close(); } catch {}
    child.kill('SIGKILL');
    await new Promise((resolve) => child.once('exit', resolve));
    await fs.rm(dir, { recursive: true, force: true }).catch(() => {});
  };

  return { client, sessionId, targetId, close };
}

function connect(url) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(url);
    const pending = new Map();
    let nextId = 1;
    const events = [];
    ws.onopen = () => resolve({
      send(method, params = {}, sessionId) {
        return new Promise((res, rej) => {
          const id = nextId++;
          pending.set(id, { res, rej });
          ws.send(JSON.stringify({ id, method, params, sessionId }));
        });
      },
      onEvent(fn) { events.push(fn); },
      close() { ws.close(); },
      events,
    });
    ws.onerror = () => reject(new Error('CDP WebSocket 连接失败'));
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.id && pending.has(msg.id)) {
        const { res, rej } = pending.get(msg.id);
        pending.delete(msg.id);
        if (msg.error) rej(new Error(`${msg.error.code}: ${msg.error.message}`));
        else res(msg);
      } else if (msg.method) {
        for (const fn of events) fn(msg);
      }
    };
  });
}
