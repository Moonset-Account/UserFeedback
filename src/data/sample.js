// =============================================================================
// 随题合成样例数据（纯本地、人工编造，不含任何真实读物 / 外部数据 / 凭据）
//
// 领域模型（对应题面）：
//  - internalTable：内部音表，同一复词同时登记“整词读音”和“两个单字各自读音”，
//    另含仅供校对员参考的异读与备注；该表只允许出现在“校对员视图”，
//    绝不参与公开排版计划，也不得进入下载片段。
//  - excerpt：日语读本节选，按阅读顺序分为 4 段；每个复词是一个 word 片段，
//    用 occ（出现位置 id，o01..o24）定位。
//  - grants：公开授权，严格按出现位置给出。mode='whole' 表示该位置只准整词注音；
//    mode='split' 表示该位置只准两个单字分别注音。
//
// 关键样例（题面指定）：o01 的“生物”授权整词读 せいぶつ；
// 后文 o14 的“生物”只准分读 生=せい / 物=ぶつ。
// 全节选 24 个复词出现位置，其中恰好 8 个为分读（o05,o08,o11,o14,o17,o19,o21,o23）。
// =============================================================================

export const SAMPLE_META = {
  id: 'synthetic-jp-reader-round001',
  title: '春の学校（合成日语读本节选）',
  description: '24 个复词出现位置 · 8 个分读 · 公开授权按出现位置生效',
  origin: '随题合成样例（仅用于本地前端功能、性能与数据最小化核验）',
  expectedOccurrences: 24,
  expectedSplit: 8
};

// 内部音表：key 与节选 word 片段的 key 对应。
// whole：整词读音；chars：两个单字各自的读音（顺序与 surface 逐字一致）。
// altReadings / internalNote：内部异读与校对备注，属于未获准公开的内容。
export const INTERNAL_TABLE = {
  seibutsu: {
    surface: '生物',
    whole: 'せいぶつ',
    chars: [
      { char: '生', reading: 'せい' },
      { char: '物', reading: 'ぶつ' }
    ],
    altReadings: ['なまもの'],
    internalNote: '校对备注：せいぶつ 为本文唯一公开整词音；なまもの 为内部异读，禁止外传。'
  },
  sensei: {
    surface: '先生',
    whole: 'せんせい',
    chars: [
      { char: '先', reading: 'せん' },
      { char: '生', reading: 'せい' }
    ],
    altReadings: [],
    internalNote: '校对备注：本文 o02 仅授权整词。'
  },
  gakusei: {
    surface: '学生',
    whole: 'がくせい',
    chars: [
      { char: '学', reading: 'がく' },
      { char: '生', reading: 'せい' }
    ],
    altReadings: [],
    internalNote: '校对备注：本文 o03 仅授权整词。'
  },
  jikan: {
    surface: '時間',
    whole: 'じかん',
    chars: [
      { char: '時', reading: 'じ' },
      { char: '間', reading: 'かん' }
    ],
    altReadings: [],
    internalNote: '校对备注：本文 o04 仅授权整词。'
  },
  gakkou: {
    surface: '学校',
    whole: 'がっこう',
    chars: [
      { char: '学', reading: 'がく' },
      { char: '校', reading: 'こう' }
    ],
    altReadings: [],
    internalNote: '校对备注：o05 分读时各跟各字，整词的促音不进入分读注音。'
  },
  kaisha: {
    surface: '会社',
    whole: 'かいしゃ',
    chars: [
      { char: '会', reading: 'かい' },
      { char: '社', reading: 'しゃ' }
    ],
    altReadings: [],
    internalNote: '校对备注：本文 o06 仅授权整词。'
  },
  shitsumon: {
    surface: '質問',
    whole: 'しつもん',
    chars: [
      { char: '質', reading: 'しつ' },
      { char: '問', reading: 'もん' }
    ],
    altReadings: [],
    internalNote: '校对备注：本文 o07 仅授权整词。'
  },
  nihon: {
    surface: '日本',
    whole: 'にほん',
    chars: [
      { char: '日', reading: 'にち' },
      { char: '本', reading: 'ほん' }
    ],
    altReadings: ['にっぽん'],
    internalNote: '校对备注：にっぽん 为内部正式异读，本文未授权，不得出现在下载片段。'
  },
  kyoushitsu: {
    surface: '教室',
    whole: 'きょうしつ',
    chars: [
      { char: '教', reading: 'きょう' },
      { char: '室', reading: 'しつ' }
    ],
    altReadings: [],
    internalNote: '校对备注：本文 o09 仅授权整词。'
  },
  benkyou: {
    surface: '勉強',
    whole: 'べんきょう',
    chars: [
      { char: '勉', reading: 'べん' },
      { char: '強', reading: 'きょう' }
    ],
    altReadings: [],
    internalNote: '校对备注：本文 o10 仅授权整词。'
  },
  shinbun: {
    surface: '新聞',
    whole: 'しんぶん',
    chars: [
      { char: '新', reading: 'しん' },
      { char: '聞', reading: 'ぶん' }
    ],
    altReadings: [],
    internalNote: '校对备注：o11 分读时 聞 按单字音 ぶん 标注。'
  },
  dokusho: {
    surface: '読書',
    whole: 'どくしょ',
    chars: [
      { char: '読', reading: 'どく' },
      { char: '書', reading: 'しょ' }
    ],
    altReadings: [],
    internalNote: '校对备注：本文 o12 仅授权整词。'
  },
  bunka: {
    surface: '文化',
    whole: 'ぶんか',
    chars: [
      { char: '文', reading: 'ぶん' },
      { char: '化', reading: 'か' }
    ],
    altReadings: [],
    internalNote: '校对备注：本文 o13 仅授权整词。'
  },
  doubutsu: {
    surface: '動物',
    whole: 'どうぶつ',
    chars: [
      { char: '動', reading: 'どう' },
      { char: '物', reading: 'ぶつ' }
    ],
    altReadings: [],
    internalNote: '校对备注：本文 o15 仅授权整词。'
  },
  shokubutsu: {
    surface: '植物',
    whole: 'しょくぶつ',
    chars: [
      { char: '植', reading: 'しょく' },
      { char: '物', reading: 'ぶつ' }
    ],
    altReadings: [],
    internalNote: '校对备注：本文 o16 仅授权整词。'
  },
  kagaku: {
    surface: '科学',
    whole: 'かがく',
    chars: [
      { char: '科', reading: 'か' },
      { char: '学', reading: 'がく' }
    ],
    altReadings: [],
    internalNote: '校对备注：o17 分读时 学 按单字音 がく 标注，整词浊化音 かがく 不附加。'
  },
  kankyou: {
    surface: '環境',
    whole: 'かんきょう',
    chars: [
      { char: '環', reading: 'かん' },
      { char: '境', reading: 'きょう' }
    ],
    altReadings: [],
    internalNote: '校对备注：本文 o18 仅授权整词。'
  },
  densha: {
    surface: '電車',
    whole: 'でんしゃ',
    chars: [
      { char: '電', reading: 'でん' },
      { char: '車', reading: 'しゃ' }
    ],
    altReadings: [],
    internalNote: '校对备注：o19 分读时各跟各字。'
  },
  shizen: {
    surface: '自然',
    whole: 'しぜん',
    chars: [
      { char: '自', reading: 'じ' },
      { char: '然', reading: 'ぜん' }
    ],
    altReadings: [],
    internalNote: '校对备注：本文 o20 仅授权整词。'
  },
  tosho: {
    surface: '図書',
    whole: 'としょ',
    chars: [
      { char: '図', reading: 'と' },
      { char: '書', reading: 'しょ' }
    ],
    altReadings: [],
    internalNote: '校对备注：o21 分读时各跟各字。'
  },
  mondai: {
    surface: '問題',
    whole: 'もんだい',
    chars: [
      { char: '問', reading: 'もん' },
      { char: '題', reading: 'だい' }
    ],
    altReadings: [],
    internalNote: '校对备注：本文 o22 仅授权整词。'
  },
  tenki: {
    surface: '天気',
    whole: 'てんき',
    chars: [
      { char: '天', reading: 'てん' },
      { char: '気', reading: 'き' }
    ],
    altReadings: [],
    internalNote: '校对备注：o23 分读时各跟各字。'
  },
  shiken: {
    surface: '試験',
    whole: 'しけん',
    chars: [
      { char: '試', reading: 'し' },
      { char: '験', reading: 'けん' }
    ],
    altReadings: [],
    internalNote: '校对备注：本文 o24 仅授权整词。'
  }
};

// 节选正文：段落数组；每段是片段数组。
// text 片段为普通文本（渲染为文本节点，绝不解释为 HTML）；
// word 片段是一个复词出现位置，occ 即公开授权的定位键。
export const EXCERPT = [
  [
    { kind: 'text', text: '朝、わたしは' },
    { kind: 'word', occ: 'o01', key: 'seibutsu' },
    { kind: 'text', text: 'の教科書をかばんに入れました。' },
    { kind: 'word', occ: 'o02', key: 'sensei' },
    { kind: 'text', text: 'はやさしく、' },
    { kind: 'word', occ: 'o03', key: 'gakusei' },
    { kind: 'text', text: 'たちに' },
    { kind: 'word', occ: 'o04', key: 'jikan' },
    { kind: 'text', text: 'の大切さを教えます。きょうは' },
    { kind: 'word', occ: 'o05', key: 'gakkou' },
    { kind: 'text', text: 'へ行く日です。' }
  ],
  [
    { kind: 'word', occ: 'o06', key: 'kaisha' },
    { kind: 'text', text: 'に勤める父は、' },
    { kind: 'word', occ: 'o07', key: 'shitsumon' },
    { kind: 'text', text: 'にていねいに答えます。' },
    { kind: 'word', occ: 'o08', key: 'nihon' },
    { kind: 'text', text: 'の秋は、' },
    { kind: 'word', occ: 'o09', key: 'kyoushitsu' },
    { kind: 'text', text: 'の窓から見える木々がきれいです。わたしは' },
    { kind: 'word', occ: 'o10', key: 'benkyou' },
    { kind: 'text', text: 'のあと、' },
    { kind: 'word', occ: 'o11', key: 'shinbun' },
    { kind: 'text', text: 'を読みます。' }
  ],
  [
    { kind: 'text', text: '静かな部屋では、' },
    { kind: 'word', occ: 'o12', key: 'dokusho' },
    { kind: 'text', text: 'をする人が本をめくります。' },
    { kind: 'word', occ: 'o13', key: 'bunka' },
    { kind: 'text', text: '祭の準備で、' },
    { kind: 'word', occ: 'o14', key: 'seibutsu' },
    { kind: 'text', text: 'のクラスは標本を作りました。' },
    { kind: 'word', occ: 'o15', key: 'doubutsu' },
    { kind: 'text', text: '園で見た' },
    { kind: 'word', occ: 'o16', key: 'shokubutsu' },
    { kind: 'text', text: 'の名前を、' },
    { kind: 'word', occ: 'o17', key: 'kagaku' },
    { kind: 'text', text: 'のノートに書き留めます。' },
    { kind: 'word', occ: 'o18', key: 'kankyou' },
    { kind: 'text', text: 'を守るために、' },
    { kind: 'word', occ: 'o19', key: 'densha' },
    { kind: 'text', text: 'やバスを使いましょう。' }
  ],
  [
    { kind: 'text', text: '週末は' },
    { kind: 'word', occ: 'o20', key: 'shizen' },
    { kind: 'text', text: 'の中を歩きます。' },
    { kind: 'word', occ: 'o21', key: 'tosho' },
    { kind: 'text', text: 'を読む余裕も大切です。' },
    { kind: 'word', occ: 'o22', key: 'mondai' },
    { kind: 'text', text: 'を一つずつ解き、' },
    { kind: 'word', occ: 'o23', key: 'tenki' },
    { kind: 'text', text: 'がよければ' },
    { kind: 'word', occ: 'o24', key: 'shiken' },
    { kind: 'text', text: 'の前に公園で休みましょう。' }
  ]
];

// 公开授权：按出现位置逐条给出。顺序即阅读顺序，便于校对核对。
export const PUBLIC_GRANTS = [
  { occ: 'o01', mode: 'whole' }, // 前一处“生物”：整词 せいぶつ
  { occ: 'o02', mode: 'whole' },
  { occ: 'o03', mode: 'whole' },
  { occ: 'o04', mode: 'whole' },
  { occ: 'o05', mode: 'split' }, // 学校：学=がく / 校=こう
  { occ: 'o06', mode: 'whole' },
  { occ: 'o07', mode: 'whole' },
  { occ: 'o08', mode: 'split' }, // 日本：日=にち / 本=ほん
  { occ: 'o09', mode: 'whole' },
  { occ: 'o10', mode: 'whole' },
  { occ: 'o11', mode: 'split' }, // 新聞：新=しん / 聞=ぶん
  { occ: 'o12', mode: 'whole' },
  { occ: 'o13', mode: 'whole' },
  { occ: 'o14', mode: 'split' }, // 后一处“生物”：只准 生=せい / 物=ぶつ
  { occ: 'o15', mode: 'whole' },
  { occ: 'o16', mode: 'whole' },
  { occ: 'o17', mode: 'split' }, // 科学：科=か / 学=がく
  { occ: 'o18', mode: 'whole' },
  { occ: 'o19', mode: 'split' }, // 電車：電=でん / 車=しゃ
  { occ: 'o20', mode: 'whole' },
  { occ: 'o21', mode: 'split' }, // 図書：図=と / 書=しょ
  { occ: 'o22', mode: 'whole' },
  { occ: 'o23', mode: 'split' }, // 天気：天=てん / 気=き
  { occ: 'o24', mode: 'whole' }
];

// 内部专用标记串：只用于自动化数据最小化核验（确认导出物中不含任何内部字段值）。
export const INTERNAL_CANARIES = {
  marker: 'INTERNAL-ONLY-CANARY-校内音表-7F3A9C',
  proofreaderOnly: '校对员专用内部字段-不得进入公开下载片段'
};

export const SAMPLE_DATA = Object.freeze({
  meta: SAMPLE_META,
  internalTable: INTERNAL_TABLE,
  excerpt: EXCERPT,
  grants: PUBLIC_GRANTS,
  internalCanaries: INTERNAL_CANARIES
});
