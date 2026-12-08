// 边界条件演练脚本（纯合成输入）：
// 用一串精心构造的 16 字节帧覆盖正常开代、重复、跳号、补齐、半程换号、
// 旧代迟到尾数、CRC 损坏、非法长度、批量多记录帧、坏起点、乱序等边界。
// 浏览器“边界演练”与 Node/浏览器测试共用同一份脚本和期望值，不编造测试。

import { encodeReading, concatBytes } from './codec.js';
import { REJECT_REASON } from './tracker.js';

const rec = (gen, seq, value = 12.5, extra = {}) =>
  encodeReading({ gen, seq, tick: gen * 10000 + seq * 100, value, ...extra });

/** 制造一个 CRC 必然失败的 16 字节帧（翻转测量值首字节，不重算 CRC）。 */
function corruptCrc(frame) {
  const bad = new Uint8Array(frame);
  bad[10] ^= 0xff;
  return bad;
}

/**
 * @returns {Array<{id:string,title:string,frame:Uint8Array,wireBytes:number,
 *   expectAccepted:number, expectReasons:string[], expectFrameOk?:boolean}>}
 * 每一步喂给 IngestTracker.ingestFrame 后的预期。
 */
export function buildBoundaryScript() {
  const steps = [
    {
      id: 'b01-open-g1',
      title: 'G1 首条 seq=1：正常开代',
      frame: rec(1, 1, 21.0),
      expectAccepted: 1,
      expectReasons: [],
    },
    {
      id: 'b02-g1-seq2',
      title: 'G1 seq=2：连续接收',
      frame: rec(1, 2, 21.4),
      expectAccepted: 1,
      expectReasons: [],
    },
    {
      id: 'b03-duplicate',
      title: 'G1 seq=2 重复到达：拒绝 duplicate，游标不推进',
      frame: rec(1, 2, 21.4),
      expectAccepted: 0,
      expectReasons: [REJECT_REASON.DUPLICATE],
    },
    {
      id: 'b04-gap',
      title: 'G1 seq=4 跳号（缺 3）：拒绝 gap',
      frame: rec(1, 4, 22.2),
      expectAccepted: 0,
      expectReasons: [REJECT_REASON.GAP],
    },
    {
      id: 'b05-fill-gap',
      title: 'G1 seq=3 补齐缺口：接受，后续恢复连续',
      frame: rec(1, 3, 21.8),
      expectAccepted: 1,
      expectReasons: [],
    },
    {
      id: 'b06-g1-seq5',
      title: 'G1 seq=5：接受，旧代序列 1–5 完整',
      frame: rec(1, 5, 22.6),
      expectAccepted: 1,
      expectReasons: [],
    },
    {
      id: 'b07-renumber',
      title: '半程设备重新编号：G2 seq=1 开新代，G1 封存',
      frame: rec(2, 1, 30.1),
      expectAccepted: 1,
      expectReasons: [],
      expectSwitch: { from: 1, to: 2, atUpdate: 7 },
    },
    {
      id: 'b08-stale-tail',
      title: '旧一代尾数迟到：G1 seq=6 → stale-generation，不得混入 G2',
      frame: rec(1, 6, 23.0),
      expectAccepted: 0,
      expectReasons: [REJECT_REASON.STALE_GENERATION],
    },
    {
      id: 'b09-g2-seq2',
      title: 'G2 seq=2：新代内连续接收',
      frame: rec(2, 2, 30.6),
      expectAccepted: 1,
      expectReasons: [],
    },
    {
      id: 'b10-g2-gap',
      title: 'G2 seq=4 跳号（缺 3）：拒绝 gap',
      frame: rec(2, 4, 31.2),
      expectAccepted: 0,
      expectReasons: [REJECT_REASON.GAP],
    },
    {
      id: 'b11-g2-seq3',
      title: 'G2 seq=3：补齐，G2 现为 1–3',
      frame: rec(2, 3, 30.9),
      expectAccepted: 1,
      expectReasons: [],
    },
    {
      id: 'b12-bad-crc',
      title: 'CRC 损坏帧（翻转载荷字节）：拒绝 checksum',
      frame: corruptCrc(rec(2, 4, 31.2)),
      expectAccepted: 0,
      expectReasons: [REJECT_REASON.CHECKSUM],
    },
    {
      id: 'b13-batch',
      title: '批量更新：一帧内含 G2 seq=4、seq=5 两条 16 字节记录：均接受',
      frame: concatBytes([rec(2, 4, 31.5), rec(2, 5, 31.9)]),
      expectAccepted: 2,
      expectReasons: [],
    },
    {
      id: 'b14-g2-seq6',
      title: 'G2 seq=6：连续接受，G2 完整序列 1–6',
      frame: rec(2, 6, 32.3),
      expectAccepted: 1,
      expectReasons: [],
    },
    {
      id: 'b15-bad-length',
      title: '15 字节非法长度帧：整帧拒绝 malformed-length，状态不变',
      frame: new Uint8Array(15),
      expectAccepted: 0,
      expectReasons: [REJECT_REASON.MALFORMED_LENGTH],
      expectFrameOk: false,
    },
    {
      id: 'b16-bad-start',
      title: '未知新代 G3 首条 seq=2（未从 1 编号）：拒绝 bad-generation-start，当前仍为 G2',
      frame: rec(3, 2, 99.0),
      expectAccepted: 0,
      expectReasons: [REJECT_REASON.BAD_START],
    },
    {
      id: 'b17-g2-seq7',
      title: 'G2 seq=7：仍与当前序列连续，接受',
      frame: rec(2, 7, 32.7),
      expectAccepted: 1,
      expectReasons: [],
    },
    {
      id: 'b18-out-of-order',
      title: 'G2 seq=5 回退到达（当前末序号 7）：拒绝 out-of-order',
      frame: rec(2, 5, 31.9),
      expectAccepted: 0,
      expectReasons: [REJECT_REASON.OUT_OF_ORDER],
    },
  ];

  return steps.map((s, i) => ({ ...s, index: i + 1, wireBytes: s.frame.length }));
}

/** 运行边界脚本并返回每一步的实际报告（测试与界面共用）。 */
export function runBoundaryScript(tracker, script = buildBoundaryScript()) {
  const reports = [];
  for (const step of script) {
    const before = tracker.accepted;
    const frameReport = tracker.ingestFrame(step.frame, { updateIndex: step.index, title: step.title });
    const reasons = frameReport.results
      .map((r) => (r.rejection ? r.rejection.reason : null))
      .filter(Boolean);
    reports.push({
      step,
      frameReport,
      acceptedDelta: tracker.accepted - before,
      reasons,
      matched:
        tracker.accepted - before === step.expectAccepted &&
        reasons.length === step.expectReasons.length &&
        step.expectReasons.every((r, i) => reasons[i] === r) &&
        (step.expectFrameOk == null || frameReport.frameOk === step.expectFrameOk),
    });
  }
  return reports;
}

/** 边界脚本的汇总数字（供界面与文档核验）。 */
export function boundaryTotals(script = buildBoundaryScript()) {
  return {
    steps: script.length,
    wireBytes: script.reduce((sum, s) => sum + s.wireBytes, 0),
    expectedAccepted: script.reduce((sum, s) => sum + s.expectAccepted, 0),
    expectedRejections: script.reduce((sum, s) => sum + s.expectReasons.length, 0),
  };
}
