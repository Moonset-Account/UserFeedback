/**
 * 浏览器浮窗运行时（DOM 部分）。
 *
 * 固定版（fixed，默认）：
 *   - 宿主页一帧内多次改外框，只保留最后一次；
 *   - 帧末按最终外框宽选版，设置四边内边距；
 *   - 实测内容盒尺寸作为回执内容宽高（实际值）；
 *   - 同一稳定外框签名只发一份。
 *
 * 旧版（legacy，仅用于复现问题）：
 *   - 每次外框消息都立即生成回执；
 *   - 版别按「内容宽」反推（错误的旧模板逻辑）；
 *   - 内边距随版别变化会改变内容宽，进而再次触发选版，
 *     在 216 宽这类外框上出现紧凑/宽版交替。
 */

import { computeLayout, selectTier, PADDING_BY_TIER } from '../shared/sizing.js';
import { PanelEngine } from '../shared/panel-engine.js';

const LEGACY_EMIT_CAP = 10;

export class PanelRuntime {
  constructor({ panelEl, contentEl, send, clock = () => performance.now() }) {
    this.panelEl = panelEl;
    this.contentEl = contentEl;
    this.send = send;
    this.clock = clock;

    this.engine = new PanelEngine();
    this.mode = 'fixed';
    this.seq = 0;
    this.frame = { w: 192, h: 60 };
    this.tier = 'compact';
    this.padding = PADDING_BY_TIER.compact;
    this.legacyTarget = null;
    this.legacyEmits = 0;
    this.emissions = 0;
    this.rafScheduled = false;

    this.applyPadding(this.padding);
    this.resizeObserver = new ResizeObserver(() => this.onContentResize());
    this.resizeObserver.observe(contentEl);
  }

  setMode(mode) {
    if (mode !== 'fixed' && mode !== 'legacy') throw new Error(`未知模式: ${mode}`);
    this.mode = mode;
    this.engine = new PanelEngine({ seqStart: this.seq });
    this.emissions = 0;
    this.legacyTarget = null;
    this.legacyEmits = 0;
    this.applyPadding(PADDING_BY_TIER.compact);
    this.tier = 'compact';
  }

  applyPadding(padding) {
    this.padding = padding;
    this.panelEl.style.padding = `${padding}px`;
  }

  setFrame(width, height) {
    const w = Math.max(0, Math.round(Number(width)) || 0);
    const h = Math.max(0, Math.round(Number(height)) || 0);
    this.frame = { w, h };
    this.panelEl.style.width = `${w}px`;
    this.panelEl.style.height = `${h}px`;

    if (this.mode === 'legacy') {
      // 旧模板：收到外框就立即算一遍并发回执，不等帧末。
      this.legacyTarget = { w, h };
      this.legacyStep();
      return;
    }

    this.engine.pushFrame(w, h);
    // 同一帧内的多次 pushFrame 会在引擎里合并，帧末只按最后一次结算。
    if (!this.rafScheduled) {
      this.rafScheduled = true;
      requestAnimationFrame(() => {
        this.rafScheduled = false;
        this.flushFixed();
      });
    }
  }

  measureContent() {
    const rect = this.contentEl.getBoundingClientRect();
    return {
      contentW: Math.max(0, Math.round(rect.width)),
      contentH: Math.max(0, Math.round(rect.height)),
    };
  }

  flushFixed() {
    const receipt = this.engine.flushFrame(this.clock());
    if (!receipt) return null;

    this.tier = receipt.tier;
    this.applyPadding(receipt.padding);
    const { contentW, contentH } = this.measureContent();
    this.seq = receipt.seq;

    const final = { ...receipt, contentW, contentH };
    this.emissions += 1;
    this.send(final);
    return final;
  }

  /**
   * 旧模板行为：只跑「一次」按内容宽选版的逻辑，生成一份回执。
   * 关键在于选出宽版后把内边距改成 16，内容宽变成 184；
   * 内边距占掉宽度后，下一次外框消息或 resize 又会按 184 选出紧凑版。
   * demo 通过按帧重复调用 setFrame 来复现交替。
   */
  legacyStep() {
    if (this.mode !== 'legacy' || !this.legacyTarget) return null;
    // 交替档位会经由 ResizeObserver 自我触发，这里限流以免页面失控。
    if (this.legacyEmits >= LEGACY_EMIT_CAP) return null;
    const { w, h } = this.legacyTarget;

    // 旧模板：拿「外框宽减去当前内边距」当内容宽去反推版别。
    // 216 外框：当前 8px → 内容 200 → 选宽版 → 内边距改 16；
    // 下一轮：当前 16px → 内容 184 → 选紧凑 → 内边距改 8 —— 于是来回切换。
    const contentWNow = Math.max(0, w - this.padding * 2);
    const tier = selectTier(contentWNow);
    const padding = PADDING_BY_TIER[tier];
    this.tier = tier;
    this.applyPadding(padding);

    const measured = this.measureContent();
    this.seq += 1;
    this.emissions += 1;
    this.legacyEmits += 1;
    const receipt = {
      type: 'panel-receipt',
      seq: this.seq,
      outerW: w,
      outerH: h,
      tier,
      padding,
      // 旧模板回报的是「改内边距之前算出的内容宽」，与实际渲染不符。
      contentW: contentWNow,
      contentH: measured.contentH,
      emittedAt: this.clock(),
      legacy: true,
    };
    this.send(receipt);
    return receipt;
  }

  onContentResize() {
    if (this.mode !== 'legacy') return;
    if (this.legacyEmits >= LEGACY_EMIT_CAP) return;
    requestAnimationFrame(() => this.legacyStep());
  }

  currentSignature() {
    return computeLayout(this.frame.w, this.frame.h).signature;
  }

  dispose() {
    this.resizeObserver.disconnect();
  }
}
