// src/sim.js
// 确定性的本地链路模拟与题面场景编排。
// 不使用定时器/网络：每一步 send/ack 都是同步可重放的，
// 浏览器 UI 与 Node 测试驱动同一套状态机。

import {
  CHUNK_SIZE,
  INCIDENT_EXTRA_BYTES,
  REPLAY45_SEGMENT_COUNT,
  TWO_VERSIONS_BUDGET_BYTES,
  PreviewReceiver,
  encodeFrame,
  frameKey,
  splitIntoSegments,
} from './protocol.js';
import { SAMPLE_A_TEXT, SAMPLE_B_TEXT, SAMPLE_45_TEXT } from './samples.js';

/**
 * 模拟 localhost 链路。
 * breakAtAckEvents：在“第 N 次成功确认（ACK 事件，从 1 计）”之后断开。
 *   断开发生在接收端已确认且发送方已拿到 ACK 之后，符合题面时序。
 * corruptKeys：第一次投递指定 `versionId#index` 时翻转载荷一个字节，
 *   用于校验和拒绝 + 重发的边界测试（只损坏一次）。
 */
export class SimLink {
  constructor({ breakAtAckEvents = [], corruptKeys = [] } = {}) {
    this.breakSet = new Set(breakAtAckEvents);
    this.corruptKeys = new Set(corruptKeys);
    this.ackEvents = 0;
    this.deliveries = 0;
    this.broken = false;
    this.corruptionsApplied = [];
  }

  reconnect() {
    this.broken = false;
  }

  deliver(frame, receiver) {
    if (this.broken) return { linkDown: true };
    this.deliveries += 1;

    const key = frameKey(frame.v, frame.i);
    if (this.corruptKeys.has(key)) {
      this.corruptKeys.delete(key);
      frame.data[0] = frame.data[0] ^ 0xff; // 帧载荷是 encodeFrame 复制的副本
      this.corruptionsApplied.push(key);
    }

    const result = receiver.ingest(frame);
    if (result.accepted) {
      this.ackEvents += 1;
      if (this.breakSet.has(this.ackEvents)) this.broken = true;
    }
    return result;
  }
}

/**
 * 分段投递状态机。
 * strategy:
 *   'checkpoint'      —— 每次（重）连先向接收端同步 checkpoint，从首个缺失段续传（正式实现）。
 *   'naive-restart'   —— 缺陷对照：每次重连都从 #00 整版重发，不看确认位图。
 */
export class TransferDriver {
  constructor({
    receiver,
    versionId,
    text,
    chunkSize = CHUNK_SIZE,
    strategy = 'checkpoint',
    breaks = [],
    corruptKeys = [],
  }) {
    if (!receiver) throw new Error('TransferDriver 需要 receiver');
    this.receiver = receiver;
    this.versionId = versionId;
    this.plan = splitIntoSegments(text, chunkSize);
    this.strategy = strategy;
    receiver.beginVersion?.(this.versionId, this.plan.segmentCount);
    this.link = new SimLink({ breakAtAckEvents: breaks, corruptKeys });
    this.cursor = 0;
    this.phase = this.plan.segmentCount === 0 ? 'done' : 'idle'; // idle | running | broken | done
    this.leg = 0;
    this.events = [];
    this.framesSent = 0; // 实际上线的帧尝试数（含重发/重复）
    this.wireBodyBytes = 0; // 上线帧载荷正文字节总量
    this.retransmissions = 0;
    this.interruptions = 0;
    this.resumes = 0;
    this.legRecords = [];
  }

  _emit(event) {
    this.events.push(event);
    return event;
  }

  _beginLeg(reason) {
    this.leg += 1;
    if (this.strategy === 'checkpoint') {
      const cp = this.receiver.checkpoint(this.versionId);
      const firstMissing = cp.missing.length > 0 ? cp.missing[0] : this.plan.segmentCount;
      this.cursor = firstMissing;
      this.legRecords.push({
        leg: this.leg,
        mode: 'checkpoint',
        reason,
        cursor: this.cursor,
        received: cp.received.length,
      });
      return this._emit({
        type: 'leg-start',
        leg: this.leg,
        mode: 'checkpoint',
        reason,
        cursor: this.cursor,
        checkpoint: cp,
      });
    }
    this.cursor = 0;
    this.legRecords.push({ leg: this.leg, mode: 'naive-restart', reason, cursor: 0 });
    return this._emit({ type: 'leg-start', leg: this.leg, mode: 'naive-restart', reason, cursor: 0 });
  }

  start() {
    if (this.phase === 'idle') {
      this.phase = 'running';
      this._beginLeg('initial');
    }
    return this;
  }

  /** 中断后恢复：重建链路并按策略确定起点。 */
  reconnect() {
    this.link.reconnect();
    this.resumes += 1;
    this.phase = 'running';
    this._beginLeg('reconnect');
    return this;
  }

  /** 发送恰好一帧并处理 ACK/NAK/中断。返回该步事件摘要。 */
  step() {
    if (this.phase === 'done') return { type: 'done' };
    if (this.link.broken || this.phase === 'broken') {
      this.phase = 'broken';
      return { type: 'blocked-broken' };
    }

    const total = this.plan.segmentCount;
    if (this.cursor >= total) {
      this.phase = 'done';
      return this._emit({
        type: 'complete',
        versionId: this.versionId,
        framesSent: this.framesSent,
        wireBodyBytes: this.wireBodyBytes,
      });
    }

    const index = this.cursor;
    const frame = encodeFrame({
      versionId: this.versionId,
      index,
      total,
      data: this.plan.segments[index],
    });
    const result = this.link.deliver(frame, this.receiver);
    this.framesSent += 1;
    this.wireBodyBytes += frame.len;

    if (result.linkDown) {
      this.phase = 'broken';
      return this._emit({ type: 'link-down', index });
    }

    if (!result.accepted) {
      this.retransmissions += 1; // 校验失败：游标不动，下一步重发同序段
      return this._emit({ type: 'nak', index, reason: result.reason, attempt: this.framesSent });
    }

    this._emit({
      type: 'ack',
      index,
      duplicate: Boolean(result.duplicate),
      reason: result.reason,
      ackEvents: this.link.ackEvents,
      frameLen: frame.len,
    });
    this.cursor += 1;

    if (this.link.broken) {
      this.phase = 'broken';
      this.interruptions += 1;
      const cp = this.receiver.checkpoint(this.versionId);
      return this._emit({
        type: 'interrupted',
        index,
        afterAckEvents: this.link.ackEvents,
        lastConfirmedIndex: index,
        receivedCount: cp.received.length,
        nextMissing: cp.missing.slice(0, 12),
      });
    }

    if (this.cursor >= total) {
      this.phase = 'done';
      return this._emit({
        type: 'complete',
        versionId: this.versionId,
        framesSent: this.framesSent,
        wireBodyBytes: this.wireBodyBytes,
      });
    }
    return { type: 'ack', index };
  }

  /** 一直步进直到中断或完成。 */
  runUntilBreakOrDone(maxSteps = 1_000_000) {
    let guard = 0;
    while (this.phase === 'running' && guard < maxSteps) {
      this.step();
      guard += 1;
    }
    if (guard >= maxSteps) throw new Error('TransferDriver 步进超过上限，疑似死循环');
    return this.phase;
  }
}

export function summarizeDriver(driver) {
  const version = driver.receiver.versions.get(driver.versionId);
  const complete = driver.receiver.isComplete(driver.versionId);
  let reassembled = null;
  let roundTripOk = false;
  if (complete) {
    reassembled = driver.receiver.assembleText(driver.versionId);
    roundTripOk = reassembled === driver.plan.text;
  }
  return {
    versionId: driver.versionId,
    strategy: driver.strategy,
    segmentCount: driver.plan.segmentCount,
    originalBytes: driver.plan.totalBytes,
    framesSent: driver.framesSent,
    wireBodyBytes: driver.wireBodyBytes,
    uniqueAcceptedBodyBytes: driver.receiver.uniqueBodyBytes(driver.versionId),
    duplicateFrames: version?.duplicates ?? 0,
    rejectedFrames: version?.rejected ?? 0,
    storedFrames: version?.chunks.size ?? 0,
    retransmissions: driver.retransmissions,
    interruptions: driver.interruptions,
    resumes: driver.resumes,
    legRecords: driver.legRecords,
    complete,
    roundTripOk,
    reassembled,
    extraWireBytes: driver.wireBodyBytes - driver.plan.totalBytes,
  };
}

/**
 * 通用场景：一个版本按给定中断 ACK 事件序列跑完（可多次中断）。
 * 每个断点后自动 reconnect 并由 checkpoint 决定起点。
 */
export function runSessionScenario({
  receiver,
  versionId,
  text,
  strategy = 'checkpoint',
  breaks = [],
  corruptKeys = [],
}) {
  const ownReceiver = receiver ?? new PreviewReceiver();
  const driver = new TransferDriver({ receiver: ownReceiver, versionId, text, strategy, breaks, corruptKeys });
  driver.start();
  const breakMilestones = [];
  let guard = 0;
  while (driver.phase !== 'done' && guard < 100) {
    const phase = driver.runUntilBreakOrDone();
    if (phase === 'broken') {
      breakMilestones.push(driver.link.ackEvents);
      driver.reconnect();
    } else {
      break;
    }
    guard += 1;
  }
  return { driver, receiver: ownReceiver, breakMilestones, summary: summarizeDriver(driver) };
}

/**
 * 题面事故基线的合成复现：
 * 朴素“每次重连从 #00 整版重发”策略，在 32 段样本上经历
 *   第 1 段链路：确认 20 段后中断（20 帧）
 *   第 2 段链路：从 #00 重发，确认 18 段后再次中断（18 帧）
 *   第 3 段链路：从 #00 完整发送 32 段（32 帧）
 * 上线帧合计 20 + 18 + 32 = 70 帧 = 3360 B；
 * 相对原文 1536 B 多传 38 帧 = 1824 B，与题面数字一致。
 * 接收端按版本去重后仍能拼回正确原文。
 */
export function runIncidentReplay({ receiver = new PreviewReceiver() } = {}) {
  const scenario = runSessionScenario({
    receiver,
    versionId: 'incident-naive-a',
    text: SAMPLE_A_TEXT,
    strategy: 'naive-restart',
    breaks: [20, 38], // 全局 ACK 事件序号：第 20 与第 38 次确认后断开
  });
  const summary = scenario.summary;
  return {
    ...summary,
    breakMilestones: scenario.breakMilestones,
    incidentExtraBytes: INCIDENT_EXTRA_BYTES,
    matchesIncidentNumber: summary.extraWireBytes === INCIDENT_EXTRA_BYTES,
    uniqueBodyAtReceiver: receiver.uniqueBodyBytes('incident-naive-a'),
  };
}

/** 同一故障脚本（[20,26] 两次中断）下，正式检查点策略只发 32 帧、零额外正文。 */
export function runCheckpointCounterpart() {
  const scenario = runSessionScenario({
    versionId: 'incident-fixed-a',
    text: SAMPLE_A_TEXT,
    strategy: 'checkpoint',
    breaks: [20, 26],
  });
  return scenario.summary;
}

/**
 * 两版本验收：A、B 各 32 段，各自中断一次（A 在确认 12 段后，B 在 27 段后），
 * 共用同一个接收端但版本标识不同。返回正文总量预算核验。
 */
export function runTwoVersionAcceptance() {
  const receiver = new PreviewReceiver();
  const v1 = runSessionScenario({
    receiver,
    versionId: 'draft-v1',
    text: SAMPLE_A_TEXT,
    strategy: 'checkpoint',
    breaks: [12],
  });
  const v2 = runSessionScenario({
    receiver,
    versionId: 'draft-v2',
    text: SAMPLE_B_TEXT,
    strategy: 'checkpoint',
    breaks: [27],
  });

  const s1 = v1.summary;
  const s2 = v2.summary;
  const totalUnique = receiver.allUniqueBodyBytes();
  const totalWire = s1.wireBodyBytes + s2.wireBodyBytes;
  const isolationOk =
    s1.roundTripOk &&
    s2.roundTripOk &&
    receiver.assembleText('draft-v1') === SAMPLE_A_TEXT &&
    receiver.assembleText('draft-v2') === SAMPLE_B_TEXT &&
    receiver.versionIds().length === 2;

  return {
    receiver,
    versions: { 'draft-v1': s1, 'draft-v2': s2 },
    namespaceReport: receiver.namespaceReport(),
    totalUniqueBodyBytes: totalUnique,
    totalWireBodyBytes: totalWire,
    budgetBytes: TWO_VERSIONS_BUDGET_BYTES,
    withinBudget: totalUnique <= TWO_VERSIONS_BUDGET_BYTES,
    atMostTwoOriginals: totalUnique <= TWO_VERSIONS_BUDGET_BYTES,
    isolationOk,
    pass: isolationOk && totalUnique === TWO_VERSIONS_BUDGET_BYTES && totalWire === TWO_VERSIONS_BUDGET_BYTES,
  };
}

/** 构造“45 段回放”录制事件流：前 20 帧 → 中断标记 → 后 25 帧。 */
export function buildReplay45Trace() {
  const plan = splitIntoSegments(SAMPLE_45_TEXT, CHUNK_SIZE);
  if (plan.segmentCount !== REPLAY45_SEGMENT_COUNT) {
    throw new Error(`45 段样本构造异常：实际 ${plan.segmentCount} 段`);
  }
  const frames = plan.segments.map((data, index) =>
    encodeFrame({ versionId: 'replay-45', index, total: REPLAY45_SEGMENT_COUNT, data }),
  );
  const log = [];
  for (let i = 0; i < 20; i += 1) log.push({ kind: 'frame', frame: frames[i] });
  log.push({
    kind: 'break',
    afterIndex: 19,
    afterAckEvents: 20,
    note: '接收端已确认 20 段后连接中断，恢复后逐段回放剩余 25 段',
  });
  for (let i = 20; i < REPLAY45_SEGMENT_COUNT; i += 1) log.push({ kind: 'frame', frame: frames[i] });
  return {
    versionId: 'replay-45',
    text: SAMPLE_45_TEXT,
    plan,
    frames,
    log,
    breakAfterIndex: 19,
  };
}

/** 重放一段录制事件流（frame/break 条目），返回统计。 */
export function replayFrameLog(receiver, log, { onEvent } = {}) {
  const stats = { frameEntries: 0, breakEntries: 0, wireBodyBytes: 0, accepted: 0, duplicates: 0, rejected: 0 };
  for (const entry of log) {
    if (entry.kind === 'break') {
      stats.breakEntries += 1;
      onEvent?.({ type: 'replay-break', ...entry });
      continue;
    }
    stats.frameEntries += 1;
    stats.wireBodyBytes += entry.frame.len;
    const result = receiver.ingest(entry.frame);
    if (result.accepted) {
      if (result.duplicate) stats.duplicates += 1;
      else stats.accepted += 1;
    } else {
      stats.rejected += 1;
    }
    onEvent?.({ type: 'replay-frame', index: entry.frame.i, result });
  }
  return stats;
}

/** 45 段回放的同步验收入口（Node 测试与浏览器自测共用）。 */
export function verifyReplay45() {
  const trace = buildReplay45Trace();
  const receiver = new PreviewReceiver();
  const stats = replayFrameLog(receiver, trace.log);
  const complete = receiver.isComplete('replay-45');
  const reassembled = complete ? receiver.assembleText('replay-45') : null;
  return {
    frameEntries: stats.frameEntries,
    breakEntries: stats.breakEntries,
    wireBodyBytes: stats.wireBodyBytes,
    uniqueBodyBytes: receiver.uniqueBodyBytes('replay-45'),
    accepted: stats.accepted,
    duplicates: stats.duplicates,
    rejected: stats.rejected,
    complete,
    roundTripOk: reassembled === trace.text,
    pass:
      stats.frameEntries === REPLAY45_SEGMENT_COUNT &&
      stats.breakEntries === 1 &&
      stats.wireBodyBytes === REPLAY45_BODY_BYTES &&
      receiver.uniqueBodyBytes('replay-45') === REPLAY45_BODY_BYTES &&
      complete &&
      reassembled === trace.text,
  };
}

/** 题面三大数字场景的一键核验，供浏览器入口与无头测试调用。 */
export function verifyHeadlineScenarios() {
  const incident = runIncidentReplay();
  const counterpart = runCheckpointCounterpart();
  const twoVersion = runTwoVersionAcceptance();
  const replay45 = verifyReplay45();
  return {
    incident: {
      pass: incident.matchesIncidentNumber && incident.roundTripOk && incident.framesSent === 70,
      framesSent: incident.framesSent,
      wireBodyBytes: incident.wireBodyBytes,
      extraWireBytes: incident.extraWireBytes,
      incidentExtraBytes: INCIDENT_EXTRA_BYTES,
      uniqueBodyBytes: incident.uniqueBodyAtReceiver,
      duplicates: incident.duplicateFrames,
      roundTripOk: incident.roundTripOk,
    },
    checkpointCounterpart: {
      pass: counterpart.roundTripOk && counterpart.framesSent === 32 && counterpart.extraWireBytes === 0,
      framesSent: counterpart.framesSent,
      wireBodyBytes: counterpart.wireBodyBytes,
      extraWireBytes: counterpart.extraWireBytes,
    },
    twoVersion: {
      pass: twoVersion.pass,
      totalUniqueBodyBytes: twoVersion.totalUniqueBodyBytes,
      totalWireBodyBytes: twoVersion.totalWireBodyBytes,
      budgetBytes: twoVersion.budgetBytes,
      isolationOk: twoVersion.isolationOk,
    },
    replay45: {
      pass: replay45.pass,
      frameEntries: replay45.frameEntries,
      wireBodyBytes: replay45.wireBodyBytes,
      uniqueBodyBytes: replay45.uniqueBodyBytes,
      roundTripOk: replay45.roundTripOk,
    },
  };
}
