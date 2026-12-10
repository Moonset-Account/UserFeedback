import { createDial } from './dial.js';
import { norm360 } from './geometry.js';

const stage = document.getElementById('dial-stage');
const dial = createDial(stage, {
  radius: 80,
  onTickClick: (index) => {
    setPick(index, true);
  },
  onBackgroundPick: (index, point) => {
    setPick(index, false, point);
  },
});

const angleEl = document.getElementById('read-angle');
const pickEl = document.getElementById('read-pick');
const focusEl = document.getElementById('read-focus');
const writesEl = document.getElementById('read-writes');
const coalescedEl = document.getElementById('read-coalesced');
const noopEl = document.getElementById('read-noop');
const logEl = document.getElementById('event-log');

function log(line, cls = '') {
  const span = document.createElement('div');
  span.className = cls;
  span.textContent = line;
  logEl.appendChild(span);
  logEl.scrollTop = logEl.scrollHeight;
}

function refresh() {
  angleEl.textContent = `${dial.getRotation().toFixed(1)}°（模360 = ${norm360(dial.getRotation()).toFixed(1)}°）`;
  const focused = dial.getFocusedTickIndex();
  focusEl.textContent = focused === null ? '（无）' : `${focused} 号刻线`;
  const stats = dial.writeStats();
  writesEl.textContent = String(stats.writeCount);
  coalescedEl.textContent = String(stats.skippedCoalesced);
  noopEl.textContent = String(stats.skippedNoop);
}

function setPick(index, fromTick, point) {
  if (index === null) {
    pickEl.innerHTML = '<span class="badge">未命中刻线</span>';
    log(
      `点选 (${point.x.toFixed(1)}, ${point.y.toFixed(1)}) → 未命中（盘面角 ${dial.getRotation().toFixed(1)}°）`,
      'entry-miss',
    );
  } else {
    pickEl.innerHTML = `<span class="badge ok">${index} 号刻线</span>`;
    log(
      `点选 → 读数 ${index}${fromTick ? '（点击刻线元素）' : '（按屏幕坐标命中）'}，盘面角 ${dial.getRotation().toFixed(1)}°`,
      'entry-ok',
    );
  }
  refresh();
}

async function doRotate(delta, label) {
  const before = dial.getRotation();
  await dial.rotateBy(delta);
  log(`${label}：${before}° → ${dial.getRotation()}°`);
  refresh();
}

document.getElementById('btn-cw90').addEventListener('click', () => doRotate(90, '顺时针 90°'));
document.getElementById('btn-ccw90').addEventListener('click', () => doRotate(-90, '逆时针 90°'));
document.getElementById('btn-cw360').addEventListener('click', () => doRotate(360, '顺时针一圈'));
document.getElementById('btn-reset').addEventListener('click', () => dial.rotateTo(0).then(refresh));

// 连续转动压测：同一任务中连续发起多次请求，验证同帧合并、只写一次
document.getElementById('btn-burst').addEventListener('click', async () => {
  const before = dial.getRotation();
  const p1 = dial.rotateBy(90);
  const p2 = dial.rotateBy(90);   // 与上一请求同帧，目标被取代
  const p3 = dial.rotateBy(-90);  // 仍同帧，最终目标 = before + 90
  await Promise.all([p1, p2, p3]);
  log(`同帧连发三请求：${before}° → ${dial.getRotation()}°（仅一次样式写入）`);
  refresh();
});

document.addEventListener('keydown', (event) => {
  if (event.target.closest('.dial-tick') || event.target.closest('button.action')) {
    if (event.key === '[') {
      event.preventDefault();
      doRotate(-90, '快捷键逆时针 90°');
    } else if (event.key === ']') {
      event.preventDefault();
      doRotate(90, '快捷键顺时针 90°');
    }
  }
});

// 暴露给手工/控制台核验
window.dial = dial;
refresh();
log('仪器就绪：先点击任一刻线取得键盘焦点，再转动，观察焦点身份是否保持。');
