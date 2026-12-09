import { UNIT_A_TEXT, UNIT_B_TEXT } from '../js/samples.js';

for (const [tag, text] of [['A', UNIT_A_TEXT], ['B', UNIT_B_TEXT]]) {
  const lines = text.split('\n');
  lines.forEach((line, i) => {
    const cps = Array.from(line);
    console.log(`${tag}${i + 1} cpLen=${cps.length} utf16Len=${line.length}`);
    cps.forEach((ch, col) => {
      if (ch.codePointAt(0) >= 0x10000) {
        console.log(`   astral col=${col} ${ch} U+${ch.codePointAt(0).toString(16).toUpperCase()} utf16idx=${line.indexOf(ch)}`);
      }
    });
  });
}

const a1 = Array.from(UNIT_A_TEXT.split('\n')[0]);
console.log('A1 col15 =', a1[15], '| col19 =', a1[19]);
const a5 = Array.from(UNIT_A_TEXT.split('\n')[4]);
console.log('A5 cols15-20 =', JSON.stringify(a5.slice(15, 21)));
const a4 = Array.from(UNIT_A_TEXT.split('\n')[3]);
console.log('A4 last =', a4[a4.length - 1], 'cpLen =', a4.length);
