// 单个页签的增量解析管线（无 DOM 依赖）。
// 关键不变量：
//   1) 未收齐 3 字节前缀 -> phase='awaiting-prefix'，绝不产生 kind / 行；
//   2) 第三字节非法 -> phase='error'（unknown-kind），不猜测、不请求任何阅读包；
//   3) 只有确认 A/B 后才通过 packageProvider 取对应格式包（A 永不触发 B）；
//   4) 包到达前已到的正文字节入队，包就绪后按顺序续解，不丢字节；
//   5) 每条行事件只属于本管线（即只属于本页签），由浏览器层写入专属纸面节点。

import {
  MAGIC_BYTES,
  PREFIX_LENGTH,
  concatBytes,
  createLineDecoder,
  kindByteToKind,
} from './protocol.js';

export const PHASE = Object.freeze({
  AWAITING_PREFIX: 'awaiting-prefix',
  LOADING_PACKAGE: 'loading-package',
  DECODING: 'decoding',
  DONE: 'done',
  ERROR: 'error',
});

export class ManuscriptPipeline {
  /**
   * @param {object} deps
   * @param {(kind:'A'|'B')=>Promise<object>} deps.packageProvider 阅读包获取（带缓存/去重）
   * @param {(snapshot:object)=>void} [deps.onPhase]
   * @param {(line:{index:number,text:string,kind:string})=>void} [deps.onLine]
   * @param {(err:Error)=>void} [deps.onError]
   */
  constructor(deps = {}) {
    this.packageProvider = deps.packageProvider || (async () => {
      throw new Error('未配置阅读包提供者');
    });
    this.onPhase = deps.onPhase || (() => {});
    this.onLine = deps.onLine || (() => {});
    this.onError = deps.onError || (() => {});

    this.phase = PHASE.AWAITING_PREFIX;
    this.prefixBuf = new Uint8Array(0);
    this.prefixBytes = 0;
    this.kind = null;

    this.pkg = null;
    this.decoder = null;

    this.bodyChunks = [];
    this.bodyBytes = 0;
    this.lines = [];

    this.streamEnded = false;
    this.packageLoading = false;
    this.closed = false;
    this.error = null;
  }

  snapshot(extra = {}) {
    return {
      phase: this.phase,
      kind: this.kind,
      prefixBytes: this.prefixBytes,
      lineCount: this.lines.length,
      lines: this.lines.slice(),
      bodyBytes: this.bodyBytes,
      streamEnded: this.streamEnded,
      error: this.error ? { message: this.error.message, code: this.error.code || 'error' } : null,
      ...extra,
    };
  }

  emitPhase(extra) {
    this.onPhase(this.snapshot(extra));
  }

  /** 喂入任意大小的网络块（可能只含 1 字节，也可能一次含完整稿）。 */
  feed(chunk) {
    if (this.closed || !(chunk instanceof Uint8Array) || chunk.length === 0) return;
    if (this.phase === PHASE.AWAITING_PREFIX) return this._feedPrefix(chunk);
    if (this.phase === PHASE.LOADING_PACKAGE) {
      this.bodyChunks.push(chunk); // 包就绪后统一在 _pushBody 计数与解码
      return;
    }
    if (this.phase === PHASE.DECODING) return this._pushBody(chunk);
    // done / error：迟到块一律忽略（页签已结束或已失败）
  }

  _feedPrefix(chunk) {
    this.prefixBuf = concatBytes([this.prefixBuf, chunk]);

    if (this.prefixBuf.length < PREFIX_LENGTH) {
      this.prefixBytes = this.prefixBuf.length;
      this.emitPhase();
      return;
    }

    const b0 = this.prefixBuf[0];
    const b1 = this.prefixBuf[1];
    const b2 = this.prefixBuf[2];

    if (b0 !== MAGIC_BYTES[0] || b1 !== MAGIC_BYTES[1]) {
      return this.fail(new Error(`前缀魔数错误：收到 0x${b0.toString(16).padStart(2, '0')} 0x${b1.toString(16).padStart(2, '0')}，应为 50 51`), 'bad-magic');
    }

    const kind = kindByteToKind(b2);
    if (!kind) {
      return this.fail(
        new Error(`第三字节 0x${b2.toString(16).toUpperCase().padStart(2, '0')} 既不是 0x41(A) 也不是 0x42(B)，按约定不做猜测`),
        'unknown-kind',
      );
    }

    this.kind = kind;
    this.prefixBytes = PREFIX_LENGTH;
    // 第三字节之后可能已有正文同块到达，保留为待解码字节（字节数在进入解码器时统一计数）。
    const rest = this.prefixBuf.subarray(PREFIX_LENGTH).slice();
    this.prefixBuf = new Uint8Array(0);

    this.phase = PHASE.LOADING_PACKAGE;
    if (rest.length > 0) this.bodyChunks.push(rest);
    this.emitPhase();
    this._loadPackage();
  }

  async _loadPackage() {
    if (this.packageLoading) return;
    this.packageLoading = true;
    const kind = this.kind;

    let pkg;
    try {
      pkg = await this.packageProvider(kind);
    } catch (err) {
      this.packageLoading = false;
      if (!this.closed) this.fail(err && err.message ? err : new Error(String(err)), 'package-load-failed');
      return;
    }
    if (this.closed) return;

    this.pkg = pkg;
    this.decoder = createLineDecoder(pkg);
    this.packageLoading = false;
    this.phase = PHASE.DECODING;

    const queued = this.bodyChunks.length > 0 ? concatBytes(this.bodyChunks) : new Uint8Array(0);
    this.bodyChunks = [];
    if (queued.length > 0) this._pushBody(queued);

    if (this.streamEnded) this._flush();
    else this.emitPhase();
  }

  _pushBody(bytes) {
    this.bodyBytes += bytes.length; // 所有正文（含包就绪前排队的部分）在此唯一计数
    let lines;
    try {
      lines = this.decoder.push(bytes);
    } catch (err) {
      return this.fail(err, 'decode-error');
    }
    for (const text of lines) this._addLine(text);
    this.emitPhase();
  }

  _addLine(text) {
    const index = this.lines.length;
    this.lines.push(text);
    this.onLine({ index, text, kind: this.kind });
  }

  /** 传输流结束（fetch reader done / 节拍流 close）。 */
  end() {
    this.streamEnded = true;
    if (this.phase === PHASE.AWAITING_PREFIX) {
      if (this.prefixBuf.length < PREFIX_LENGTH) {
        return this.fail(
          new Error(`前缀不完整：流结束时仅收到 ${this.prefixBuf.length}/${PREFIX_LENGTH} 字节，纸面保持空白`),
          'prefix-incomplete',
        );
      }
      return; // 理论上收齐即已迁移
    }
    if (this.phase === PHASE.DECODING) return this._flush();
    // loading-package：包就绪后 _loadPackage 会代为 flush
    this.emitPhase();
  }

  _flush() {
    if (!this.decoder) return;
    let rest = [];
    try {
      rest = this.decoder.flush() || [];
    } catch (err) {
      return this.fail(err, 'decode-flush-error');
    }
    for (const text of rest) {
      if (text.length > 0) this._addLine(text);
    }
    this.phase = PHASE.DONE;
    this.emitPhase();
  }

  fail(err, code = 'pipeline-error') {
    this.phase = PHASE.ERROR;
    this.error = err;
    if (err && typeof err === 'object') err.code = code;
    this.emitPhase({ error: { message: err.message || String(err), code } });
    this.onError(err);
  }

  close() {
    this.closed = true;
  }
}
