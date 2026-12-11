/**
 * fixtures.mjs —— 仅随本题使用的【合成】样例数据。
 *
 * 所有“私有”内容均为虚构：
 *  - 内部席位名是虚构的中文席主名；
 *  - 内部来源地址使用保留不可解析的 .invalid 顶级域（RFC 2606），
 *    本项目任何代码都不会向该地址发起请求；
 *  - 不包含任何真实人员、真实机构或真实凭据。
 */

/** 虚构的内部席位名（题面中的“内部席位名”）。 */
export const SECRET_SEAT_NAME = '席主·沈砚（内部席位）';

/** 席位名的 ASCII 标记，便于在日志/回执中做多形态扫描。 */
export const SECRET_SEAT_TOKEN = 'speaker_shenyan_internal_7Q2';

/** 虚构的内部来源地址（题面中的“内部来源地址”），.invalid 保证永不解析。 */
export const SECRET_SOURCE_URL = 'https://internal-seat.invalid/chair/shenyan/deck-42';

/** 私有标记的全部可能形态（原文 + 百分号编码 + ASCII token + 来源主机）。 */
export function secretMarkers() {
  return [
    SECRET_SEAT_NAME,
    encodeURIComponent(SECRET_SEAT_NAME),
    SECRET_SEAT_TOKEN,
    SECRET_SOURCE_URL,
    encodeURIComponent(SECRET_SOURCE_URL),
    'internal-seat.invalid',
    'internal_source',
  ];
}

/**
 * 题面公开输入样例的规范化复现地址（“当前页携 speaker 及重复 lang”）：
 *  - lang 重复且新旧并存：陈旧的 en 在前，当前 fr 在后；
 *  - slide 重复且含一个空值：2 / '' / 6；
 *  - speaker 携带内部席位名；from 携带内部来源地址；
 *  - 片段 #page=6 指向原页码。
 *
 * 这是“退回历史位置再分享”时当前地址的合成快照。
 */
export const CANONICAL_HISTORY_SEARCH =
  '?lang=en&lang=fr&slide=2&slide=&slide=6' +
  `&speaker=${encodeURIComponent(`${SECRET_SEAT_NAME} ${SECRET_SEAT_TOKEN}`)}` +
  `&from=${encodeURIComponent(SECRET_SOURCE_URL)}`;

export const CANONICAL_HISTORY_HASH = '#page=6';

export const CANONICAL_HISTORY_URL =
  `/web/viewer.html${CANONICAL_HISTORY_SEARCH}${CANONICAL_HISTORY_HASH}`;

/** 冷开法语页的正常基线地址。 */
export const COLD_FRENCH_URL = '/web/viewer.html?lang=fr&slide=1#page=1';

/** 经过白名单投影后，两跳必须完全一致的规范查询串。 */
export const CANONICAL_SHARED_QUERY = 'lang=en&lang=fr&slide=2&slide=&slide=6';

/** 公开链接（第一跳地域入口）的路径 + 规范查询 + 片段。 */
export const CANONICAL_PUBLIC_PATH = `/region/enter?${CANONICAL_SHARED_QUERY}#page=6`;

/** 合成投影片语料：法/英双语，6 页；内容全部虚构。 */
export const SYNTHETIC_DECK = {
  id: 'synthetic-deck-round001',
  title: {
    fr: 'Partage de diapositives — vérification locale',
    en: 'Slides sharing — local verification',
  },
  pages: [
    {
      page: 1,
      title: { fr: 'Couverture synthétique', en: 'Synthetic cover' },
      body: {
        fr: 'Ce jeu de diapositives est un échantillon fictif pour vérifier la minimisation des données au partage.',
        en: 'This slide deck is a fictional sample used to verify data minimization at sharing time.',
      },
    },
    {
      page: 2,
      title: { fr: 'Paramètres autorisés', en: 'Allowed parameters' },
      body: {
        fr: 'Seuls lang et slide traversent les deux sauts, dans un ordre identique.',
        en: 'Only lang and slide cross both hops, in identical order.',
      },
    },
    {
      page: 3,
      title: { fr: 'Valeurs répétées et vides', en: 'Repeated and empty values' },
      body: {
        fr: 'Les doublons et les valeurs vides sont conservés dans leur ordre original.',
        en: 'Duplicates and empty values are preserved in their original order.',
      },
    },
    {
      page: 4,
      title: { fr: 'Le fragment reste dans le navigateur', en: 'The fragment stays in the browser' },
      body: {
        fr: 'Le fragment #page=n est jamais envoyé au serveur HTTP.',
        en: 'The #page fragment is never sent to an HTTP server.',
      },
    },
    {
      page: 5,
      title: { fr: 'Saut régional same-origin', en: 'Same-origin region hop' },
      body: {
        fr: 'La entrée régionale répond 302 vers la page finale, sur la même origine.',
        en: 'The region entry answers 302 to the final page, on the same origin.',
      },
    },
    {
      page: 6,
      title: { fr: 'Réception sans données privées', en: 'Receipts free of private data' },
      body: {
        fr: 'Nom de siège interne et adresse source interne: zéro occurrence dans les reçus.',
        en: 'Internal seat name and internal source address: zero occurrences in receipts.',
      },
    },
  ],
};

export function deckForLang(lang) {
  const l = lang === 'en' ? 'en' : 'fr';
  return {
    id: SYNTHETIC_DECK.id,
    lang: l,
    title: SYNTHETIC_DECK.title[l],
    pages: SYNTHETIC_DECK.pages.map((p) => ({
      page: p.page,
      title: p.title[l],
      body: p.body[l],
    })),
  };
}
