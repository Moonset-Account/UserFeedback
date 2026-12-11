// 一键启动四个本地监听：
//   9200 静态核验入口 web/（浏览器入口）
//   9201 素材源     /media/frame.png（合成 2px PNG，修订控制）
//   9202 制作席     /frame.png（带 Timing-Allow-Origin: *）+ /studio.html
//   9203 普通席     /frame.png（不发 TAO）           + /reader.html
// 端口均可通过环境变量覆盖；全部仅绑定 127.0.0.1，不访问任何外部目标。
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createState } from './state.mjs';
import { createSourceServer } from './source.mjs';
import { createSeatServer } from './seat.mjs';
import { createPortalServer } from './portal.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..');
const webDir = path.join(root, 'web');

const host = process.env.HOST || '127.0.0.1';
const ports = {
  portal: Number(process.env.PORT_PORTAL || 9200),
  source: Number(process.env.PORT_SOURCE || 9201),
  studio: Number(process.env.PORT_STUDIO || 9202),
  reader: Number(process.env.PORT_READER || 9203),
};

const state = createState();
const sourceBase = `http://${host}:${ports.source}`;

const services = [
  ['portal-static', createPortalServer({ webDir, host, port: ports.portal })],
  ['material-source', createSourceServer({ state, host, port: ports.source })],
  ['studio-seat', createSeatServer({
    role: 'studio', taoEnabled: true, state, webDir, host, port: ports.studio, sourceBase,
  })],
  ['reader-seat', createSeatServer({
    role: 'reader', taoEnabled: false, state, webDir, host, port: ports.reader, sourceBase,
  })],
];

const shuttingDown = { value: false };
async function shutdown(signal) {
  if (shuttingDown.value) return;
  shuttingDown.value = true;
  console.log(`[launch] 收到 ${signal}，关闭全部本地服务…`);
  await Promise.allSettled(services.map(([, svc]) => new Promise((resolve) => svc.server.close(() => resolve()))));
  process.exit(0);
}
process.on('SIGINT', () => shutdown('SIGINT'));
process.on('SIGTERM', () => shutdown('SIGTERM'));

try {
  for (const [name, svc] of services) {
    await svc.listen();
    console.log(`[launch] ${name.padEnd(15)} http://${host}:${svc.port}`);
  }
} catch (err) {
  console.error('[launch] 端口监听失败（可能已有实例在运行，可用 ./run.sh stop 或修改 PORT_* 环境变量）：');
  console.error(err);
  process.exit(1);
}

console.log('');
console.log('浏览器核验入口:  http://127.0.0.1:9200/index.html');
console.log('制作席页面:      http://127.0.0.1:9202/studio.html');
console.log('普通席页面:      http://127.0.0.1:9203/reader.html');
console.log('素材源当前修订:  POST http://127.0.0.1:9201/control/revision  {"rev":2}');
console.log('按 Ctrl+C 停止（或执行 ./run.sh stop）。');

// 供测试脚本读取的机器可读就绪标记。
if (process.env.LAUNCH_READY_FILE) {
  const fs = await import('node:fs');
  fs.writeFileSync(process.env.LAUNCH_READY_FILE, JSON.stringify({ host, ports, pid: process.pid }));
}
