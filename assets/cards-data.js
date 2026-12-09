// assets/cards-data.js
// ---------------------------------------------------------------------------
// Pure synthetic data model for the standalone explanation page.
//
// Every string here is fabricated sample input that accompanies the task
// ("随题合成样例"). Nothing is fetched and no real editorial document content
// is used. The model is shared by the browser page and the Node test suite so
// that the tests verify the exact records the page renders.
// ---------------------------------------------------------------------------

export const MIN_SLOTS = 24;
export const MAX_SLOTS = 37;
export const DEFAULT_SLOTS = 30;

// The two card families. Each family has exactly ONE top-level reusable
// <template> in index.html, identified by `templateId`.
export const KINDS = Object.freeze({
  jia: Object.freeze({
    id: 'jia',
    glyph: '甲',
    family: '甲种卡片',
    titleLead: '甲种规则说明卡',
    kicker: '获准合成样例 · 甲类（规则说明）',
    detailLead: '甲类第二层样板正文',
    templateId: 'tpl-jia',
    versionMajor: 1,
  }),
  yi: Object.freeze({
    id: 'yi',
    glyph: '乙',
    family: '乙种卡片',
    titleLead: '乙种流程说明卡',
    kicker: '获准合成样例 · 乙类（流程说明）',
    detailLead: '乙类第二层样板正文',
    templateId: 'tpl-yi',
    versionMajor: 2,
  }),
});

export const KIND_ORDER = Object.freeze(['jia', 'yi']);

// Interleaving rule: global position 1 is 甲, 2 is 乙, 3 is 甲 ...
export function kindAtPosition(position1) {
  return Number(position1) % 2 === 1 ? 'jia' : 'yi';
}

// Globally unique slot code: J-/Y- prefix plus the global 1-based position.
export function codeFor(position1, kind) {
  const prefix = kind === 'jia' ? 'J' : 'Y';
  return `${prefix}-${String(position1).padStart(2, '0')}`;
}

// Per-card version. The minor segment is the global slot position, so every
// slot in a 24..37 interleaved run carries a distinct, self-identifying
// version that the immediate title and the lazy expanded text must both show.
export function versionFor(position1, kind) {
  const major = kind === 'jia' ? KINDS.jia.versionMajor : KINDS.yi.versionMajor;
  return `v${major}.${position1}.0`;
}

// Build the approved record for every slot in a run of `count` cards.
export function buildCardRecords(count) {
  const n = Number.isInteger(count) && count >= 0 ? count : 0;
  const records = [];
  for (let position = 1; position <= n; position += 1) {
    const kind = kindAtPosition(position);
    const meta = KINDS[kind];
    const code = codeFor(position, kind);
    const version = versionFor(position, kind);
    const ordinalInKind = Math.ceil(position / 2);

    records.push({
      id: `slot-${String(position).padStart(2, '0')}`,
      position,
      kind,
      code,
      version,
      ordinalInKind,
      // Layer 1: the immediately visible title. It names the card's own code
      // and version so a mismatch can be spotted by eye or by test.
      title: `${meta.titleLead} · 卡位 ${String(position).padStart(2, '0')} · ${code}（版本 ${version}）`,
      kicker: meta.kicker,
      // Layer 2: approved text instantiated only when the inner layer opens.
      detailTitle: `${meta.detailLead} · ${code}`,
      paragraphs: [
        `本卡位于甲乙交错卡位的第 ${position} 位，类型为${meta.glyph}类，本卡版本为 ${version}。`,
        `本段是${meta.family}第二层样板在首次展开时实例化的获准正文；标题与本段标注的版本一致，均为 ${version}。`,
        `合成登记信息：${meta.titleLead}第 ${ordinalInKind} 号样例，卡位编号 ${code}，版本 ${version}；仅包含获准对外展示的字段。`,
      ],
      bullets: [
        `版本标识：${version}`,
        `卡位编号：${code}（全局第 ${position} 位）`,
        '内容来源：随题合成样例，经字段白名单投影后进入页面',
      ],
      footer: `核验锚点 ${code} · ${version}`,
    });
  }
  return records;
}

// Accept numeric strings / numbers; fall back to the default; clamp the page
// matrix to the task's 24..37 window.
export function normalizeCount(raw) {
  let n;
  if (typeof raw === 'string') {
    n = Number.parseInt(raw.trim(), 10);
  } else {
    n = raw;
  }
  if (!Number.isFinite(n)) return DEFAULT_SLOTS;
  n = Math.trunc(n);
  if (n < MIN_SLOTS) return MIN_SLOTS;
  if (n > MAX_SLOTS) return MAX_SLOTS;
  return n;
}

// Allowlist projection: only these approved fields may ever be rendered or
// serialized. Any extra field (e.g. an accidentally attached internal note) is
// dropped before it reaches the DOM.
const APPROVED_KEYS = [
  'id',
  'position',
  'kind',
  'code',
  'version',
  'ordinalInKind',
  'title',
  'kicker',
  'detailTitle',
  'paragraphs',
  'bullets',
  'footer',
];

export function pickApprovedView(record) {
  const view = {};
  if (!record || typeof record !== 'object') return view;
  for (const key of APPROVED_KEYS) {
    if (Object.prototype.hasOwnProperty.call(record, key)) {
      view[key] = record[key];
    }
  }
  return view;
}

// Count the two kinds in a run (used by the status bar and tests).
export function summarizeKinds(records) {
  const summary = { jia: 0, yi: 0, total: records.length };
  for (const record of records) {
    if (record.kind === 'jia' || record.kind === 'yi') summary[record.kind] += 1;
  }
  return summary;
}
