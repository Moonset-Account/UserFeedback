// 内部审阅状态机 + 公开出版者。
//
// 内部状态快速经过：待接受(pending) -> 撤回(withdrawn) -> 重新接受。
// “排版”是异步的：接受时只生成一个待回执任务，回执可能乱序/延迟到达。
// 出版者在回执到达时再次校验，任何过时回执都不得把旧正文推进公开通道。

import { toPublicEnvelope } from './model.js';

export class ReviewStateError extends Error {}

export class ReviewState {
  constructor(roundId) {
    this.roundId = String(roundId);
    this.state = 'idle'; // idle | pending | withdrawn | accepted
    this.currentRevision = null; // { id, root }
    this.history = [];
  }

  #transition(action, expected, next, revision = this.currentRevision) {
    if (!expected.includes(this.state)) {
      throw new ReviewStateError(
        `非法流转 ${action}：当前状态=${this.state}，允许的前置状态=${expected.join('/')}`,
      );
    }
    this.history.push({ action, from: this.state, to: next, revisionId: revision && revision.id });
    this.state = next;
    this.currentRevision = revision;
  }

  /** 提交/重新提交草稿 -> 待接受。不会触发任何对外发送。 */
  submitDraft(revision) {
    if (!revision || !revision.id || !revision.root) {
      throw new ReviewStateError('草稿必须包含 id 与 root');
    }
    if (this.state === 'idle' || this.state === 'withdrawn') {
      this.#transition('submit', ['idle', 'withdrawn'], 'pending', revision);
    } else if (this.state === 'pending') {
      // 待接受状态下被新草稿替换：旧草稿仍只是草稿，从未进入公开通道。
      this.history.push({ action: 'replace-draft', from: 'pending', to: 'pending', revisionId: revision.id });
      this.currentRevision = revision;
    } else {
      throw new ReviewStateError(`已接受的轮次不能再提交草稿：当前状态=${this.state}`);
    }
    return this.snapshot();
  }

  withdrawCurrent() {
    // 既支持撤回“待接受”草稿，也支持撤回“已接受”版本（退稿）。
    // 退稿后，此前接受时排队的排版回执将在到达时被出版者丢弃。
    this.#transition('withdraw', ['pending', 'accepted'], 'withdrawn');
    return this.snapshot();
  }

  acceptCurrent() {
    this.#transition('accept', ['pending'], 'accepted');
    return this.snapshot();
  }

  get isAccepted() {
    return this.state === 'accepted';
  }

  snapshot() {
    return {
      roundId: this.roundId,
      state: this.state,
      currentRevisionId: this.currentRevision ? this.currentRevision.id : null,
    };
  }
}

let jobCounter = 0;

export class PublicPublisher {
  #transport;
  #review;
  #clock;
  #acceptSeq = 0; // 每次“接受”递增；只有最新一次接受的回执可出版
  #jobs = new Map();
  #latestEnvelope = null;
  #unbind = null;

  constructor(transport, { roundId, clock = () => Date.now() } = {}) {
    if (!transport || typeof transport.post !== 'function') {
      throw new Error('PublicPublisher 需要实现 post/onMessage 的传输端口');
    }
    this.#transport = transport;
    this.#review = new ReviewState(roundId);
    this.#clock = clock;

    this.#unbind = transport.onMessage((message) => {
      if (message && message.kind === 'snapshot-request' && message.roundId === this.#review.roundId) {
        transport.post({
          kind: 'snapshot',
          roundId: this.#review.roundId,
          reqId: message.reqId,
          envelope: this.#latestEnvelope,
        });
      }
    });
  }

  get review() {
    return this.#review;
  }

  get latestEnvelope() {
    return this.#latestEnvelope;
  }

  submitDraft(revision) {
    return this.#review.submitDraft(revision);
  }

  withdrawCurrent() {
    return this.#review.withdrawCurrent();
  }

  /**
   * 接受当前草稿：状态机切到 accepted，并创建一个“排版回执任务”。
   * 这里不发送任何消息——发送只可能发生在回执到达且校验通过之后。
   */
  acceptCurrent() {
    this.#review.acceptCurrent();
    this.#acceptSeq += 1;
    const job = {
      jobId: `typeset-${++jobCounter}`,
      acceptSeq: this.#acceptSeq,
      revisionId: this.#review.currentRevision.id,
      root: this.#review.currentRevision.root,
      settled: false,
      published: false,
      droppedReason: null,
    };
    this.#jobs.set(job.jobId, job);
    return { jobId: job.jobId, review: this.#review.snapshot() };
  }

  /**
   * 模拟排版回执到达（可按任意顺序调用）。
   * 返回 { published, reason }，便于测试断言每条回执的处置。
   */
  deliverReceipt(jobId) {
    const job = this.#jobs.get(jobId);
    if (!job) throw new Error(`未知排版任务 ${jobId}`);
    if (job.settled) throw new Error(`排版任务 ${jobId} 已回执，不能重复结算`);
    job.settled = true;

    // 三重校验：轮次仍处于接受态、没有更新的接受、修订仍是当前修订。
    if (this.#review.state !== 'accepted') {
      job.droppedReason = 'review-not-accepted';
      return { published: false, reason: job.droppedReason };
    }
    if (job.acceptSeq !== this.#acceptSeq) {
      job.droppedReason = 'stale-accept-seq';
      return { published: false, reason: job.droppedReason };
    }
    if (job.revisionId !== this.#review.currentRevision.id) {
      job.droppedReason = 'revision-superseded';
      return { published: false, reason: job.droppedReason };
    }

    const envelope = toPublicEnvelope({
      roundId: this.#review.roundId,
      seq: job.acceptSeq,
      revisionId: job.revisionId,
      root: job.root,
      issuedAt: this.#clock(),
    });
    this.#latestEnvelope = envelope;
    this.#transport.post({ kind: 'public-body', roundId: this.#review.roundId, envelope });
    job.published = true;
    return { published: true, reason: null, envelope };
  }

  getJobs() {
    return [...this.#jobs.values()].map((j) => ({ ...j }));
  }

  dispose() {
    if (this.#unbind) this.#unbind();
  }
}
