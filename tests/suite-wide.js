// 宽屏（900px）常规与竞态/边界测试
import { assert, eq, approx, launchApp, wait, nextFrame } from './framework.js';

const SLOT = '[data-testid="subtitle-slot"]';
const BAR = '[data-testid="control-bar"]';
const STAGE = '[data-testid="stage"]';

export const wideSuite = {
  name: '宽屏功能与竞态',
  tests: [
    {
      name: 'T01 冷页：默认选院线版且等待态不留任何台词',
      async fn() {
        const app = await launchApp();
        try {
          const st = app.api.getState();
          eq(st.activeVersion, 'theatrical', '默认版本');
          assert(st.activeCues === null, '初始应为等待态');
          assert(app.q(SLOT).classList.contains('is-waiting'), '字幕槽处于等待样式');
          eq(app.q(SLOT).textContent, '', '等待态无残留文本');
          assert(app.rect(SLOT).height >= 47.5 && app.rect(SLOT).height <= 48.5,
            '字幕槽固定预留 48px');
        } finally { app.destroy(); }
      }
    },
    {
      name: 'T02 就绪后 1s 处显示院线短句，版面为 24px',
      async fn() {
        const app = await launchApp();
        try {
          app.api.loader.flush('theatrical');
          await wait(30);
          app.api.seek(1.0);
          const cue = app.q(`${SLOT} .cue`);
          assert(cue, '应渲染一条台词');
          eq(cue.textContent, '开场第一句（院线短句）', '台词内容');
          const lineH = parseFloat(app.win.getComputedStyle(cue).lineHeight);
          approx(lineH, 24, 0.5, '行高 24px');
          const h = cue.getBoundingClientRect().height;
          assert(h >= 23.5 && h <= 24.5, `短句元素高度应为 24px，实际 ${h}`);
        } finally { app.destroy(); }
      }
    },
    {
      name: 'T03 切导演版并就绪：1s 处为两行长句，版面 48px',
      async fn() {
        const app = await launchApp();
        try {
          app.api.loader.flush('theatrical');
          await wait(20);
          const pDirector = app.api.selectVersion('director');
          await wait(20);
          // 等待期间必须清空旧短句
          eq(app.q(SLOT).textContent, '', '等待期间不残留上一版台词');
          app.api.loader.flush('director');
          await pDirector;
          app.api.seek(1.0);
          const cue = app.q(`${SLOT} .cue`);
          assert(cue, '应渲染导演版台词');
          eq(cue.textContent.split('\n').length, 2, '导演版为两行');
          const h = cue.getBoundingClientRect().height;
          assert(h >= 47.5 && h <= 48.5, `长句元素高度应为 48px，实际 ${h}`);
        } finally { app.destroy(); }
      }
    },
    {
      name: 'T04 旧轨后到：先选导演版再选院线版，导演响应晚到也不覆盖',
      async fn() {
        const app = await launchApp();
        try {
          app.api.loader.flush('theatrical');
          await wait(20);
          // 第一步：选导演版（其文件保持在途）
          const pDirector = app.api.selectVersion('director');
          await wait(20);
          // 第二步：改选院线版（已缓存，立即就绪）
          await app.api.selectVersion('theatrical');
          // 第三步：导演版文件此时才“后到”
          const token = app.api.loader.flush('director');
          assert(token !== null, '导演版响应确实在途并被投递');
          await pDirector;
          await wait(20);
          const st = app.api.getState();
          eq(st.activeVersion, 'theatrical', '最近选择仍是院线版');
          assert(st.activeCues !== null, '院线版保持就绪');
          app.api.seek(1.0);
          eq(app.q(`${SLOT} .cue`).textContent, '开场第一句（院线短句）',
            '后到的导演版未覆盖当前字幕');
        } finally { app.destroy(); }
      }
    },
    {
      name: 'T05 反向后到：院线文件晚于导演版到达，画面仍只显示导演版',
      async fn() {
        const app = await launchApp();
        try {
          // 冷页即占用院线在途请求；立刻改选导演版
          const pTheatrical = app.api.selectVersion('theatrical');
          await wait(10);
          const pDirector = app.api.selectVersion('director');
          // 导演文件先到
          app.api.loader.flush('director');
          await pDirector;
          // 院线文件后到
          app.api.loader.flush('theatrical');
          await pTheatrical;
          await wait(20);
          eq(app.api.getState().activeVersion, 'director', '最近选择为导演版');
          app.api.seek(1.0);
          eq(app.q(`${SLOT} .cue`).textContent.split('\n').length, 2,
            '展示的是导演版两行长句');
        } finally { app.destroy(); }
      }
    },
    {
      name: 'T06 冷页连续来回换版，最终只呈现最近所选版本',
      async fn() {
        const app = await launchApp();
        try {
          const p1 = app.api.selectVersion('director');
          const p2 = app.api.selectVersion('theatrical');
          const p3 = app.api.selectVersion('director');
          const p4 = app.api.selectVersion('theatrical');
          const p5 = app.api.selectVersion('director'); // 最近选择
          // 两个文件以任意顺序到达（先院线后导演）
          app.api.loader.flush('theatrical');
          app.api.loader.flush('director');
          await Promise.allSettled([p1, p2, p3, p4, p5]);
          await wait(20);
          eq(app.api.getState().activeVersion, 'director', '最近选择为导演版');
          app.api.seek(1.0);
          const cue = app.q(`${SLOT} .cue`);
          assert(cue && cue.textContent.includes('导演'), '只显示导演版台词');
          eq(app.qa(`${SLOT} .cue`).length, 1, '字幕槽内只有一条 cue 元素');
        } finally { app.destroy(); }
      }
    },
    {
      name: 'T07 切换瞬间旧台词立即消失，不留上一版文本',
      async fn() {
        const app = await launchApp();
        try {
          app.api.loader.flush('theatrical');
          await wait(20);
          app.api.seek(1.0);
          assert(app.q(`${SLOT} .cue`), '前置：已有院线台词');
          app.api.selectVersion('director');
          // 同一轮同步任务内（无任何 flush / 延时）立即检查
          eq(app.q(SLOT).textContent, '', '切换同步清空旧台词');
          assert(app.q(SLOT).classList.contains('is-waiting'), '进入等待态');
        } finally { app.destroy(); }
      }
    },
    {
      name: 'T08 边界时刻：cue 区间半开 [start,end)，3s/5s/7s/8s 归属正确',
      async fn() {
        const app = await launchApp();
        try {
          app.api.loader.flush('theatrical');
          await wait(20);
          const textAt = (t) => {
            app.api.seek(t);
            const cue = app.q(`${SLOT} .cue`);
            return cue ? cue.textContent : null;
          };
          assert(textAt(1.0).includes('开场'), 't=1.0 命中第一条');
          assert(textAt(2.999).includes('开场'), 't=2.999 仍在第一条');
          assert(textAt(3.0).includes('中段'), 't=3.0 属于第二条');
          assert(textAt(5.0).includes('尾声'), 't=5.0 属于第三条');
          eq(textAt(7.0), null, 't=7.0 区间结束，无台词且无残留');
          eq(textAt(8.0), null, 't=8.0 片尾无台词');
          eq(textAt(0), null, 't=0 第一条开始前无台词');
        } finally { app.destroy(); }
      }
    },
    {
      name: 'T09 隐藏轨编辑提示可用：可打开、可见全部 cue、可保存',
      async fn() {
        const app = await launchApp();
        try {
          app.api.loader.flush('theatrical');
          await wait(20);
          eq(app.api.getState().activeVersion, 'theatrical', '当前为院线版');
          const hiddenEditBtn = app.q('[data-testid="edit-btn-director"]');
          assert(!hiddenEditBtn.disabled, '隐藏轨（导演版）编辑按钮未禁用');
          hiddenEditBtn.click();
          assert(!app.q('[data-testid="editor-root"]').hidden, '编辑弹层打开');
          eq(app.qa('[data-testid="editor-cues"] li').length, 3, '列出导演版 3 条 cue');
          app.q('[data-testid="editor-note"]').value = '导演注释：第三句补留白';
          app.q('[data-testid="editor-save"]').click();
          eq(app.api.getNotes('director'), '导演注释：第三句补留白', '备注已保存');
          assert(app.q('[data-testid="editor-saved"]').textContent.includes('已保存'),
            '展示已保存状态');
          app.q('[data-testid="editor-close"]').click();
          assert(app.q('[data-testid="editor-root"]').hidden, '弹层可关闭');
          // 反向验证：活跃轨之外，院线版自身的提示也独立可用
          app.q('[data-testid="edit-btn-theatrical"]').click();
          eq(app.qa('[data-testid="editor-cues"] li').length, 3, '院线版同样 3 条 cue');
          app.q('[data-testid="editor-close"]').click();
        } finally { app.destroy(); }
      }
    },
    {
      name: 'T10 多次 等待→就绪：控制条相对视口位移 ≤ 1 CSS 像素',
      async fn() {
        const app = await launchApp();
        try {
          await nextFrame();
          const samples = [];
          const sample = (label) => samples.push({ label, ...app.rect(BAR) });
          sample('初始等待');
          app.api.loader.flush('theatrical');
          await wait(30);
          sample('院线就绪');
          app.api.seek(1.0);
          await nextFrame();
          sample('短句上屏(24px)');
          const p1 = app.api.selectVersion('director');
          sample('导演等待');
          app.api.loader.flush('director');
          await p1;
          sample('导演就绪');
          app.api.seek(1.0);
          await nextFrame();
          sample('长句上屏(48px)');
          const p2 = app.api.selectVersion('theatrical');
          sample('切回院线等待');
          await p2; // 已缓存，立即就绪
          sample('切回院线就绪');
          app.api.seek(5.0);
          sample('5s 处换句');

          const tops = samples.map((s) => s.top);
          const drift = Math.max(...tops) - Math.min(...tops);
          assert(drift <= 1,
            `控制条最大位移 ${drift}px 超过 1px；采样=${JSON.stringify(samples.map((s) => [s.label, s.top]))}`);
          const lefts = samples.map((s) => s.left);
          const driftX = Math.max(...lefts) - Math.min(...lefts);
          assert(driftX <= 1, `控制条水平位移 ${driftX}px 超过 1px`);
          const heights = samples.map((s) => s.height);
          assert(Math.max(...heights) - Math.min(...heights) <= 1, '控制条自身高度稳定');
        } finally { app.destroy(); }
      }
    },
    {
      name: 'T11 就绪后无台词时刻字幕槽为空且无旧文本，随后下一条可正常上屏',
      async fn() {
        const app = await launchApp();
        try {
          app.api.loader.flush('theatrical');
          await wait(20);
          app.api.seek(1.0);
          assert(app.q(`${SLOT} .cue`), '先让台词上屏');
          app.api.seek(3.5);
          assert(app.q(`${SLOT} .cue`), '3.5s 有第二条台词');
          app.api.seek(7.5);
          eq(app.q(SLOT).textContent, '', '7.5s 无台词且槽内清空');
          eq(app.qa(`${SLOT} .cue`).length, 0, '不存在残留 cue 元素');
          app.api.seek(1.0);
          eq(app.q(`${SLOT} .cue`).textContent, '开场第一句（院线短句）', '重新进入区间可再上屏');
        } finally { app.destroy(); }
      }
    },
    {
      name: 'T12 timed 模式（真实定时器加载）端到端可用且控制条不动',
      async fn() {
        const app = await launchApp({ loadMode: 'timed' });
        try {
          await nextFrame();
          const before = app.rect(BAR);
          // 默认加载约 320ms
          await wait(500);
          app.api.seek(1.0);
          assert(app.q(`${SLOT} .cue`), '定时加载完成后台词上屏');
          const after = app.rect(BAR);
          assert(Math.abs(after.top - before.top) <= 1, '定时加载前后控制条位移 ≤1px');
        } finally { app.destroy(); }
      }
    },
    {
      name: 'T13 播放/暂停推进合成时钟，台词随时间自动切换',
      async fn() {
        const app = await launchApp();
        try {
          app.api.loader.flush('theatrical');
          await wait(20);
          app.api.seek(0.9);
          app.api.play();
          await wait(450); // 两个 200ms tick：越过 1.0
          assert(app.q(`${SLOT} .cue`), '播放到 1s 后自动出现台词');
          assert(app.api.getState().playing, '处于播放态');
          app.api.pause();
          const frozen = app.api.getState().currentTime;
          await wait(450);
          eq(app.api.getState().currentTime, frozen, '暂停后时间不再推进');
        } finally { app.destroy(); }
      }
    }
  ]
};
