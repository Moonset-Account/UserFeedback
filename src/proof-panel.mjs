// 制作席校对面板：仅在制作席点击“展开校对”后动态 import，
// 只读观众永远不会拉取本文件与 worker。
import {
  initialRevisionState,
  applyRevision,
  completeRevision,
  makeRevision
} from './proof-core.mjs';

const RENDER_CHUNK = 128;          // 分批渲染，单批远小于 50ms 预算
const workerURL = new URL('./proof-worker.mjs', import.meta.url);

export function mountProof(slot) {
  slot.hidden = false;
  slot.innerHTML =
    '<div class="proof-head">' +
    '<button id="proofRevA" type="button">推送修订 A（预组 é，偏移 0）</button>' +
    '<button id="proofRevB" type="button">推送修订 B（组合 e+◌́，偏移 337）</button>' +
    '<span id="proofStatus">校对未启动</span></div>' +
    '<ol id="proofList"></ol>';

  const statusEl = slot.querySelector('#proofStatus');
  const listEl = slot.querySelector('#proofList');
  const btnA = slot.querySelector('#proofRevA');
  const btnB = slot.querySelector('#proofRevB');

  const worker = new Worker(workerURL, { type: 'module' });
  let state = { ...initialRevisionState };
  let seqCounter = 0;
  let idleResolvers = [];
  let renderToken = 0;

  function whenIdle() {
    if (!state.busy && !state.pending) return Promise.resolve();
    return new Promise((resolve) => idleResolvers.push(resolve));
  }
  function notifyIdle() {
    const rs = idleResolvers;
    idleResolvers = [];
    rs.forEach((r) => r());
  }
  const setStatus = (text) => { statusEl.textContent = text; };

  // 分批渲染命中编号；每批之间让出主线程，杜绝单任务逼近 50ms。
  async function renderHits(seq, meta, hits) {
    const token = ++renderToken;
    listEl.textContent = '';
    for (let start = 0; start < hits.length; start += RENDER_CHUNK) {
      if (token !== renderToken) return;          // 已有更新版本，放弃本次渲染
      const end = Math.min(start + RENDER_CHUNK, hits.length);
      const frag = document.createDocumentFragment();
      for (let i = start; i < end; i++) {
        const li = document.createElement('li');
        li.textContent = '词条 #' + hits[i] + '（句 ' + i + '）';
        frag.appendChild(li);
      }
      listEl.appendChild(frag);
      await new Promise((resolve) => setTimeout(resolve, 0));
    }
    if (token !== renderToken) return;
    setStatus(
      '已渲染修订 seq=' + seq + ' 的 ' + hits.length + ' 条命中（偏移 ' +
      meta.roundOffset + '，形态 ' + meta.form + '）；丢弃中间修订 ' +
      state.dropped + ' 次'
    );
  }

  function dispatch(revision) {
    const next = applyRevision(state, revision);
    if (next === state) return;                  // 旧序号，忽略
    state = next;
    if (state.busy) {
      setStatus('修订 seq=' + revision.seq + ' 排队中，仅最新一版会被展示');
      return;
    }
    setStatus('修订 seq=' + revision.seq + ' 匹配中（worker）…');
    worker.postMessage({ type: 'revision', revision });
  }

  worker.onmessage = async (event) => {
    const msg = event.data;
    if (!msg || msg.type !== 'result') return;

    const outcome = completeRevision(state, msg.seq);
    state = outcome.state;

    if (!outcome.superseded && outcome.render !== null) {
      await renderHits(msg.seq, msg, msg.hits);
    }
    if (outcome.next) {
      // 待处理槽里的最新修订立即续跑（completeRevision 已置 busy/currentSeq）
      setStatus('切换到最新修订 seq=' + outcome.next.seq + ' 匹配中（worker）…');
      worker.postMessage({ type: 'revision', revision: outcome.next });
    } else if (!state.busy && !state.pending) {
      notifyIdle();
    }
  };

  function push(roundOffset, form) {
    seqCounter += 1;
    dispatch(makeRevision(seqCounter, roundOffset, form));
  }

  btnA.addEventListener('click', () => push(0, 'nfc'));
  btnB.addEventListener('click', () => push(337, 'nfd'));

  const api = {
    /** 测试/外部修订通道：注入一次修订，返回其序号 */
    sendRevision(roundOffset, form = 'nfc') {
      seqCounter += 1;
      const revision = makeRevision(seqCounter, roundOffset, form);
      dispatch(revision);
      return revision.seq;
    },
    whenIdle,
    getState() {
      return { ...state, renderedCount: listEl.children.length };
    }
  };
  window.subtitleProof = api;
  return api;
}
