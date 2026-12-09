// Deterministic synthetic stress-sample factory for performance checks.
// Not part of the shipped canonical 37-paragraph sample; used only by
// scripts/test/perf.test.mjs to exercise build/render/browser scaling.

export function makeStressSample(totalEntries = 3700) {
  const volumes = [
    { key: 'v1', name: '卷一', title: '灯窗校语' },
    { key: 'v2', name: '卷二', title: '河干漫稿' },
    { key: 'v3', name: '卷三', title: '芸台杂缀' },
  ];
  const perVolume = Math.floor(totalEntries / 3);
  const entries = [];
  let global = 0;
  volumes.forEach((volume, volumeIndex) => {
    const count =
      volumeIndex === 0 ? totalEntries - perVolume * 2 : perVolume;
    for (let seq = 1; seq <= count; seq += 1) {
      global += 1;
      const code = String(global).padStart(4, '0');
      entries.push({
        volumeKey: volume.key,
        seq,
        defaultOpen: seq === 1,
        sameName: null,
        fragmentHtml:
          `<h3 class='proof-heading'>压测条目 ${code} · <em>强调 ${seq}</em></h3>` +
          `<!-- 内部题签 STRESS-TQ-${code} -->` +
          `<div class='internal-ticket' data-ticket='STRESS-TQ-${code}'>内部题签 STRESS-TQ-${code}</div>` +
          `<aside class='margin-note' data-note='STRESS-PN-${code}'>旁批 STRESS-PN-${code} 的合成批注文字。</aside>` +
          `<div class='proof-body'><p>这是第 ${global} 段合成获准正文，` +
          `用于核验大规模交错页面的构建与开合性能。关键词 <em>压测</em>。</p></div>`,
      });
    }
  });

  return {
    meta: {
      title: `压测合订本（${totalEntries} 段合成）`,
      subtitle: '仅用于本地性能核验。',
      footerNote: '压测合成样本。',
    },
    volumes,
    entries,
  };
}
