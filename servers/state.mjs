// 三个 HTTP 来源共享的运行时状态：当前修订、配额计数、按修订的代理缓存。
// 所有计数只来自本机合成流量，不包含任何外部数据。
import { REVISION_IDS, revisionPng } from '../lib/png.mjs';

const ROLES = ['studio', 'reader'];

function zeroByRevision() {
  return Object.fromEntries(REVISION_IDS.map((rev) => [rev, 0]));
}

export function createState() {
  const state = {
    revision: 1,
    // 素材源 /media/frame.png 收到的请求数（含席位代理回源与核验脚本直连）。
    sourceAssetHits: zeroByRevision(),
    // 每个席位的浏览器对 /frame.png 的请求数 —— 配额核验的核心指标。
    seatBrowserHits: {
      studio: zeroByRevision(),
      reader: zeroByRevision(),
    },
    // 每个席位代理向素材源发起的回源请求数（单飞 + 按修订缓存）。
    seatUpstreamHits: {
      studio: zeroByRevision(),
      reader: zeroByRevision(),
    },
    // role -> Map(rev -> Buffer)，仅缓存合成 PNG 的极小字节。
    seatCache: { studio: new Map(), reader: new Map() },
    // role -> Map(rev -> Promise)，合并同一修订的并发回源。
    inflight: { studio: new Map(), reader: new Map() },

    setRevision(rev) {
      const next = Number(rev);
      if (!REVISION_IDS.includes(next)) {
        const err = new Error(`不支持的修订号: ${rev}（仅支持 ${REVISION_IDS.join(', ')}）`);
        err.statusCode = 400;
        throw err;
      }
      this.revision = next;
      return this.revision;
    },

    resetCounters({ keepRevision = false } = {}) {
      if (!keepRevision) this.revision = 1;
      this.sourceAssetHits = zeroByRevision();
      for (const role of ROLES) {
        this.seatBrowserHits[role] = zeroByRevision();
        this.seatUpstreamHits[role] = zeroByRevision();
        this.seatCache[role].clear();
        this.inflight[role].clear();
      }
      return this.snapshot();
    },

    snapshot() {
      return {
        revision: this.revision,
        sourceAssetHits: { ...this.sourceAssetHits },
        seatBrowserHits: {
          studio: { ...this.seatBrowserHits.studio },
          reader: { ...this.seatBrowserHits.reader },
        },
        seatUpstreamHits: {
          studio: { ...this.seatUpstreamHits.studio },
          reader: { ...this.seatUpstreamHits.reader },
        },
        seatCacheRevisions: {
          studio: [...this.seatCache.studio.keys()],
          reader: [...this.seatCache.reader.keys()],
        },
        assetBytes: Object.fromEntries(REVISION_IDS.map((rev) => [rev, revisionPng(rev).length])),
      };
    },
  };
  return state;
}

export { ROLES };
