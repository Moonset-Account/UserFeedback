// subtitle-player.mjs — 字幕播放器。
// 职责：
//  1. 用 SelectionCoordinator 保证乱序回执下阅读区始终对应最后选中的句子；
//  2. 普通模式下通过动态 import 按需加载 src/anim-pack.mjs（仅一次），
//     渐变可中断、可反向且无透明度跳变；
//  3. 系统开启“减少动态效果”时直接写入目标透明度，即时显示，
//     全程不请求动效包。
import { SelectionCoordinator } from './selection-coordinator.mjs';

const ANIM_PACK_URL = new URL('./anim-pack.mjs', import.meta.url);

function readOpacity(el) {
  const raw = el?.style?.opacity;
  const n = raw === '' || raw == null ? 1 : Number(raw);
  return Number.isFinite(n) ? n : 1;
}

function writeOpacity(el, value) {
  el.style.opacity = String(value);
}

export class SubtitlePlayer {
  #coordinator;
  #el;
  #readerEl;
  #matchMedia;
  #duration;
  #onLog;

  #enginePromise = null; // 动态 import 的 Promise 缓存：最多加载一次
  #engine = null;

  constructor({
    element,
    readerElement = null,
    matchMedia = (q) => globalThis.matchMedia?.(q) ?? { matches: false },
    duration = 240,
    onLog = null,
  } = {}) {
    if (!element) throw new Error('SubtitlePlayer: 缺少 element');
    this.#el = element;
    this.#readerEl = readerElement;
    this.#matchMedia = matchMedia;
    this.#duration = duration;
    this.#onLog = onLog;
    this.#coordinator = new SelectionCoordinator({
      onCommit: (selected) => this.#renderReader(selected.value),
    });
  }

  get reducedMotion() {
    return Boolean(this.#matchMedia('(prefers-reduced-motion: reduce)')?.matches);
  }

  /** 阅读区只渲染被确认且仍为最新的句子 */
  #renderReader(sentence) {
    if (this.#readerEl) this.#readerEl.textContent = sentence.text;
    this.#onLog?.(`阅读区已提交：${sentence.id}`);
  }

  /** 普通模式第一次播放时才加载动效内核；Promise 缓存保证最多一次请求 */
  async #ensureEngine() {
    if (this.#engine) return this.#engine;
    if (!this.#enginePromise) {
      this.#enginePromise = import(ANIM_PACK_URL.href).then((mod) => {
        this.#onLog?.('动效包已加载（本次会话仅一次）');
        this.#engine = mod.createFadeEngine({
          getOpacity: () => readOpacity(this.#el),
          setOpacity: (v) => writeOpacity(this.#el, v),
        });
        return this.#engine;
      });
    }
    return this.#enginePromise;
  }

  /**
   * 选中一句字幕。
   * @param {{id:string,text:string}} sentence
   * @param {{onComplete?:Function, duration?:number}} [opts]
   *   onComplete 模拟异步“完成回执”；可通过返回的 handle.release() 控制回执时机，
   *   也可由测试直接调用 request.confirm。
   * @returns {{token:number, confirm:() => boolean, isCurrent:() => boolean}}
   */
  select(sentence, { onComplete = null, duration = this.#duration } = {}) {
    // 主字幕立即反映最后选中的句子（视觉与数据同源）
    this.#el.textContent = sentence.text;
    const request = this.#coordinator.select(sentence);
    this.#onLog?.(`选择 ${sentence.id}（token ${request.token}）`);

    const confirm = () => {
      const accepted = request.confirm();
      this.#onLog?.(
        accepted
          ? `回执确认 ${sentence.id}（token ${request.token}）`
          : `丢弃过期回执 ${sentence.id}（token ${request.token}）`,
      );
      onComplete?.(accepted, sentence);
      return accepted;
    };

    if (this.reducedMotion) {
      // 减少动态效果：目标状态即时呈现，绝不触碰动效包
      writeOpacity(this.#el, 1);
      confirm();
      return { ...request, confirm };
    }

    // 引擎已加载时同步启动，保证渐变起点时间与当前时钟对齐；
    // 首次播放走动态 import，完成后仅当请求仍为最新才播放并确认。
    if (this.#engine) {
      this.#engine
        .fadeTo(1, duration)
        .then(() => request.isCurrent() && confirm())
        .catch((err) => this.#onLog?.(`动效失败：${err?.message ?? err}`));
    } else {
      this.#ensureEngine()
        .then((engine) => {
          // 加载期间用户可能又选了别的句子：只处理仍是最新的请求
          if (!request.isCurrent()) return;
          return engine.fadeTo(1, duration);
        })
        .then(() => {
          if (request.isCurrent()) confirm();
        })
        .catch((err) => this.#onLog?.(`动效失败：${err?.message ?? err}`));
    }

    return { ...request, confirm };
  }

  /** 淡出（用于演示渐变中途反向）；减少动态效果下即时隐藏 */
  hide(duration = this.#duration) {
    if (this.reducedMotion) {
      writeOpacity(this.#el, 0);
      return Promise.resolve(0);
    }
    // 引擎已加载时同步启动渐变，保证 start 时间与当前时钟对齐，
    // 中断/反向时不会因额外微任务造成时长错位。
    if (this.#engine) return Promise.resolve(this.#engine.fadeTo(0, duration));
    return this.#ensureEngine().then((engine) => engine.fadeTo(0, duration));
  }

  /** 淡入 */
  show(duration = this.#duration) {
    if (this.reducedMotion) {
      writeOpacity(this.#el, 1);
      return Promise.resolve(1);
    }
    if (this.#engine) return Promise.resolve(this.#engine.fadeTo(1, duration));
    return this.#ensureEngine().then((engine) => engine.fadeTo(1, duration));
  }

  get currentOpacity() {
    return readOpacity(this.#el);
  }

  get engineLoaded() {
    return this.#engine !== null;
  }

  get engineLoading() {
    return this.#enginePromise !== null && this.#engine === null;
  }

  get latest() {
    return this.#coordinator.latest;
  }

  get committed() {
    return this.#coordinator.committed;
  }
}
