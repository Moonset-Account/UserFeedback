/**
 * src/engine.js
 * 确定性回放引擎：按脚本逐轮把“输入状态 + 列表顺序/焦点”应用到真实组件。
 * 同步 step() 供自动化测试与即时回放使用；playPaced() 供页面人工观看。
 */

export class ScenarioEngine {
  /**
   * @param {object} options
   * @param {import('./candidate-list.js').KeyedCandidateList|import('./rebuild-list.js').RebuildCandidateList} options.list
   * @param {import('./composition.js').CompositionInput} options.composition
   * @param {import('./metrics.js').InsertionMeter} [options.meter]
   * @param {{rounds: Array}} options.script
   */
  constructor({ list, composition, meter = null, script }) {
    this.list = list;
    this.composition = composition;
    this.meter = meter;
    this.script = script;
    this.cursor = 0;
    this.lastReport = null;
  }

  get totalRounds() {
    return this.script.rounds.length;
  }

  get finished() {
    return this.cursor >= this.script.rounds.length;
  }

  resetCursor() {
    this.cursor = 0;
    this.lastReport = null;
  }

  /** 应用下一轮；已播完时返回 null。 */
  step() {
    const round = this.script.rounds[this.cursor];
    if (!round) {
      return null;
    }

    this.meter?.setRound(round.round);
    this.composition.apply(round);
    const syncResult = this.list.sync(round.orderAfter, round.focusId);

    const insertCount = this.meter
      ? this.meter.apiByRound[round.round - 1] ?? syncResult.moves
      : syncResult.moves;

    this.cursor += 1;
    this.lastReport = {
      round: round.round,
      moverId: round.moverId,
      focusId: round.focusId,
      moves: syncResult.moves,
      insertCount,
      draft: round.draft,
      selection: { ...round.selection },
    };
    return this.lastReport;
  }

  /** 一次性同步播完所有轮次，返回每轮报告。 */
  playInstant() {
    const reports = [];
    while (!this.finished) {
      reports.push(this.step());
    }
    return reports;
  }

  /**
   * 带节奏的播放（页面人工观看）。token 变化可中止。
   * @param {{delay?:number, isCancelled?:()=>boolean, onRound?:(report:object)=>void}} options
   */
  async playPaced({ delay = 90, isCancelled = () => false, onRound = null } = {}) {
    const reports = [];
    while (!this.finished) {
      if (isCancelled()) {
        break;
      }
      const report = this.step();
      reports.push(report);
      onRound?.(report);
      await new Promise((resolve) => setTimeout(resolve, delay));
    }
    return reports;
  }
}
