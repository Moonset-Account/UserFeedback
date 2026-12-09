import { RESOURCE_KINDS, KIND_IDS } from './config.js';
import { ResourceStore } from './resource-store.js';
import { planWaves, buildWaveJobs, normalizeEntry, safeFetch } from './wave-runner.js';

/**
 * 实验编排器：
 *  - 主文档与工作线程在每一波各自独立请求同样的底图/图例/标尺（同 URL、独立响应）；
 *  - 两个环境的 PerformanceResourceTiming 条目都会被计入；
 *  - 每波先快照、再清空主文档的 resource timing buffer，
 *    所以清空动作不会丢掉任何已记录的重复地址；
 *  - 每波线程在回传计时条目后即终止，已入账的贡献不会被带走。
 */
export class Experiment {
  constructor(maxPerWave) {
    this.store = new ResourceStore(maxPerWave);
    this.workerUrl = new URL('../worker.js', import.meta.url).href;
  }

  setMaxPerWave(k) {
    this.store.setMaxPerWave(k);
  }

  async run(totalItems, maxPerWave, { onWave = null, missingKinds = null } = {}) {
    if (maxPerWave) this.setMaxPerWave(maxPerWave);
    const plan = planWaves(totalItems, this.store.maxPerWave);
    for (const step of plan) {
      // eslint-disable-next-line no-await-in-loop
      await this.runWave(step.wave, step.startIndex, step.itemCount, {
        onWave,
        missingKinds,
      });
    }
    return this.store;
  }

  async runWave(waveNo, startIndex, itemCount, { onWave = null, missingKinds = null } = {}) {
    const jobs = buildWaveJobs(waveNo, startIndex, itemCount);

    // 1) 工作线程独立请求（独立线程、独立 timing 集合）
    const workerOutcome = await this._runWorker(waveNo, jobs.worker, missingKinds);

    // 2) 主文档独立请求同样的地址；先记录已有条目名，便于精确取本波新条目
    const beforeNames = new Set(
      performance.getEntriesByType('resource').map((e) => e.name),
    );
    const mainResults = [];
    for (const job of jobs.main) {
      const url = missingKinds && missingKinds.has(job.kind)
        ? `${job.url}&missing=1`
        : job.url;
      // eslint-disable-next-line no-await-in-loop
      const r = await safeFetch(url);
      mainResults.push({ kind: job.kind, url, ...r });
    }

    // 404 边界地址是原地址加参数后的变体，因此按「实际请求 URL → 类别」匹配
    const urlToKind = new Map(mainResults.map((r) => [r.url, r.kind]));
    const mainEntries = performance
      .getEntriesByType('resource')
      .filter((e) => !beforeNames.has(e.name) && urlToKind.has(e.name))
      .map((e) => normalizeEntry(e, urlToKind.get(e.name), 'main', waveNo));

    // 3) 两个环境的真实响应都计入分类总次数与解码字节（同地址不去重）
    this.store.addEntries(workerOutcome.entries);
    this.store.addEntries(mainEntries);

    // 4) 先冻结截至本波的累计快照，再清空主文档的计时记录
    const snapshot = this.store.snapshotWave(waveNo, itemCount);
    const clearedCount = performance.getEntriesByType('resource').length;
    performance.clearResourceTimings();

    const waveRecord = {
      wave: waveNo,
      startIndex,
      itemCount,
      isHalfWave: itemCount < this.store.maxPerWave,
      mainEntries,
      workerEntries: workerOutcome.entries,
      mainResults,
      workerResults: workerOutcome.results,
      mainBufferCleared: clearedCount,
      mainBufferAfterClear: performance.getEntriesByType('resource').length,
      snapshot,
    };

    if (typeof onWave === 'function') onWave(waveRecord);
    return waveRecord;
  }

  _runWorker(waveNo, jobs, missingKinds) {
    return new Promise((resolve, reject) => {
      const worker = new Worker(this.workerUrl);
      let settled = false;
      const timer = setTimeout(() => {
        if (settled) return;
        settled = true;
        worker.terminate();
        reject(new Error(`工作线程第 ${waveNo} 波响应超时`));
      }, 30000);

      worker.onmessage = (event) => {
        const msg = event.data;
        if (msg.type !== 'wave-complete' || msg.wave !== waveNo) return;
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        // 线程的贡献已在消息中回传；终止线程不能带走这些贡献。
        worker.terminate();
        resolve({ entries: msg.entries, results: msg.results });
      };
      worker.onerror = (err) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        worker.terminate();
        reject(err);
      };
      worker.postMessage({
        wave: waveNo,
        jobs,
        missingKinds: missingKinds ? [...missingKinds] : [],
      });
    });
  }
}

export { RESOURCE_KINDS, KIND_IDS };
