// Synthetic fixtures. Two release batches (A = 2026-12-05, B = 2026-12-11)
// for the same public event series. Every record mixes public fields with an
// internal organiser dossier that must never reach the exported bytes.
//
// The dossier of the internal-review draft is deliberately multi-line and one
// of its lines is shaped like a public session heading, so that a naive
// "concatenate everything then fold" implementation would leak it.

const ZONE = "+08:00";

export const BATCH_A = {
  id: "batch-2026-12-05",
  label: "发行批次 A（2026-12-05）",
  revision: 1,
  fetchedAt: "2026-12-05T10:00:00",
  events: [
    {
      uid: "public-2026-12-12-a1@example.local",
      dtstamp: "2026-12-05T10:00:00Z",
      start: "2026-12-11T22:30:00" + ZONE,
      end: "2026-12-12T01:10:00" + ZONE,
      summary: "跨年夜场次·午夜回声",
      location: "市民文化中心 一号厅",
      status: "CONFIRMED",
      sequence: 1,
      organizerDossier: {
        privateMarker: "INT-A-DO-NOT-EXPORT",
        author: "筹备人甲",
        note: [
          "内审稿：场地合同尚未盖章。",
          "SUMMARY:内部彩排（非公开）",
          "出席名单见附件，勿外发。",
        ].join("\n"),
      },
    },
    {
      uid: "public-2026-12-13-a2@example.local",
      dtstamp: "2026-12-05T10:00:00Z",
      start: "2026-12-13T09:00:00" + ZONE,
      end: "2026-12-13T11:30:00" + ZONE,
      summary: "晨间放映🙂与座谈",
      location: "旧仓库 二层",
      status: "TENTATIVE",
      sequence: 1,
      organizerDossier: {
        privateMarker: "INT-A-BUDGET",
        author: "筹备人乙",
        note: ["预算待批。", "联系人电话仅内网可见。"].join("\n"),
      },
    },
  ],
};

export const BATCH_B = {
  id: "batch-2026-12-11",
  label: "发行批次 B（2026-12-11）",
  revision: 2,
  fetchedAt: "2026-12-11T08:00:00",
  events: [
    {
      uid: "public-2026-12-12-b1@example.local",
      dtstamp: "2026-12-11T08:00:00Z",
      start: "2026-12-11T23:30:00" + ZONE,
      end: "2026-12-12T02:15:00" + ZONE,
      // Chinese, astral-plane emoji, then a long run of narrow Latin: this is
      // the mixed-width title that used to overflow one physical line.
      summary: "冬季公开夜谈🙂MidnightEchoSessionWithGuestsAndLongTitlesAcrossTheClock",
      location: "滨江剧场 主厅",
      status: "CONFIRMED",
      sequence: 2,
      organizerDossier: {
        privateMarker: "INT-B-REVIEW-ONLY",
        author: "筹备人丙",
        note: [
          "内审稿第二版：需再核对跨日时段。",
          "SUMMARY:场次标题（内部占位，不得外发）",
          "该行只是筹备人手记的一部分，不是场次标题。",
          "补充：场务对讲机频点仅内部可见。",
        ].join("\n"),
      },
    },
    {
      uid: "public-2026-12-14-b2@example.local",
      dtstamp: "2026-12-11T08:00:00Z",
      start: "2026-12-14T00:05:00" + ZONE,
      end: "2026-12-14T03:40:00" + ZONE,
      summary: "凌晨场🙂A🙂B🙂C🙂D🙂E🙂最晚一班",
      location: "地下放映室",
      status: "CONFIRMED",
      sequence: 2,
      organizerDossier: {
        privateMarker: "INT-B-CATERING",
        author: "筹备人丁",
        note: ["餐饮报价单见内部盘。", "SUMMARY:备选场次（仅内审）"].join("\n"),
      },
    },
  ],
};

export const BATCHES = [BATCH_A, BATCH_B];

export function getBatch(id) {
  return BATCHES.find((batch) => batch.id === id) ?? null;
}

// Public, minimal view of a batch: ids, labels, timing and the public
// summaries only. Internal dossiers are intentionally absent.
export function batchPublicSummary(batch) {
  return {
    id: batch.id,
    label: batch.label,
    revision: batch.revision,
    fetchedAt: batch.fetchedAt,
    events: batch.events.map((event) => ({
      uid: event.uid,
      start: event.start,
      end: event.end,
      summary: event.summary,
    })),
  };
}
