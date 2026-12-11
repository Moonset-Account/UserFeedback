// 窄屏（360px）专项：晚一帧成形、24/48 版面与控制条位移
import { assert, eq, approx, launchApp, wait, nextFrame } from './framework.js';

const SLOT = '[data-testid="subtitle-slot"]';
const BAR = '[data-testid="control-bar"]';
const STAGE = '[data-testid="stage"]';

export const narrowSuite = {
  name: '窄屏晚帧与版面稳定',
  tests: [
    {
      name: 'N01 窄屏 360px：短句 24px / 长句 48px 版面仍成立',
      async fn() {
        const app = await launchApp({ width: 360, height: 640 });
        try {
          app.api.loader.flush('theatrical');
          await wait(20);
          app.api.seek(1.0);
          const shortCue = app.q(`${SLOT} .cue`);
          const shortH = shortCue.getBoundingClientRect().height;
          assert(shortH >= 23.5 && shortH <= 24.5, `窄屏短句应为 24px，实际 ${shortH}`);

          const p = app.api.selectVersion('director');
          app.api.loader.flush('director');
          await p;
          app.api.seek(1.0);
          const longCue = app.q(`${SLOT} .cue`);
          const longH = longCue.getBoundingClientRect().height;
          assert(longH >= 47.5 && longH <= 48.5, `窄屏长句应为 48px，实际 ${longH}`);
          eq(longCue.getClientRects().length, 2, '长句按两行渲染（两个行盒）');
        } finally { app.destroy(); }
      }
    },
    {
      name: 'N02 窄屏 等待→就绪 全周期：控制条位移 ≤ 1px、舞台不跳',
      async fn() {
        const app = await launchApp({ width: 360, height: 640 });
        try {
          await nextFrame();
          const samples = [];
          const sample = (label) => samples.push({
            label,
            bar: app.rect(BAR),
            stage: app.rect(STAGE),
            slot: app.rect(SLOT)
          });
          sample('等待-院线');
          app.api.loader.flush('theatrical');
          await wait(30);
          sample('院线就绪');
          app.api.seek(1.0);
          await nextFrame();
          sample('短句上屏');
          const p = app.api.selectVersion('director');
          sample('导演等待');
          app.api.loader.flush('director');
          await p;
          sample('导演就绪');
          app.api.seek(1.0);
          await nextFrame();
          sample('长句上屏');

          const barDrift = Math.max(...samples.map((s) => s.bar.top))
            - Math.min(...samples.map((s) => s.bar.top));
          assert(barDrift <= 1, `窄屏控制条位移 ${barDrift}px > 1px`);
          const stageDrift = Math.max(...samples.map((s) => s.stage.top))
            - Math.min(...samples.map((s) => s.stage.top));
          assert(stageDrift <= 1, `窄屏舞台上沿跳动 ${stageDrift}px > 1px`);
          const slotHeights = samples.map((s) => s.slot.height);
          assert(Math.max(...slotHeights) - Math.min(...slotHeights) <= 1,
            '字幕槽高度在等待/24px/48px 间保持 48px 不变');
        } finally { app.destroy(); }
      }
    },
    {
      name: 'N03 窄屏反复在长短句间切换：无晚帧跳动、无旧版残留',
      async fn() {
        const app = await launchApp({ width: 360, height: 640 });
        try {
          app.api.loader.flush('theatrical');
          app.api.loader.flush('director');
          await wait(30);
          await nextFrame();
          const barTops = [];
          const stageTops = [];
          for (let i = 0; i < 6; i += 1) {
            const version = i % 2 === 0 ? 'theatrical' : 'director';
            await app.api.selectVersion(version); // 均已缓存：模拟反复换版
            app.api.seek(1.0);
            await nextFrame();
            barTops.push(app.rect(BAR).top);
            stageTops.push(app.rect(STAGE).top);
            const cue = app.q(`${SLOT} .cue`);
            assert(cue, `第 ${i + 1} 次切换后仍有当前版本台词`);
            if (version === 'theatrical') {
              assert(cue.textContent.includes('院线'), '偶数轮为院线短句');
            } else {
              assert(cue.textContent.includes('导演'), '奇数轮为导演长句');
            }
          }
          const barDrift = Math.max(...barTops) - Math.min(...barTops);
          assert(barDrift <= 1, `反复换版控制条位移 ${barDrift}px > 1px`);
          const stageDrift = Math.max(...stageTops) - Math.min(...stageTops);
          assert(stageDrift <= 1, `反复换版舞台跳动 ${stageDrift}px > 1px`);
          eq(app.qa(`${SLOT} .cue`).length, 1, '任何时刻槽内仅一条活跃 cue');
        } finally { app.destroy(); }
      }
    },
    {
      name: 'N04 窄屏等待态本身保留完整槽位，就绪瞬间无高度突变',
      async fn() {
        const app = await launchApp({ width: 360, height: 640 });
        try {
          await nextFrame();
          const waiting = app.rect(SLOT);
          assert(waiting.height >= 47.5 && waiting.height <= 48.5,
            `等待态槽位应为 48px，实际 ${waiting.height}`);
          app.api.loader.flush('theatrical');
          await wait(30);
          app.api.seek(1.0);
          const ready = app.rect(SLOT);
          approx(ready.height, waiting.height, 1, '就绪前后槽位高度一致');
          approx(ready.top, waiting.top, 1, '就绪前后槽位位置一致');
        } finally { app.destroy(); }
      }
    }
  ]
};
