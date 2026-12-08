// scripts/measure.mjs — 本地尺寸/关系快速测量（开发期校准用）。
import { buildRound32, buildRound45 } from '../src/dataset.js';
import { exportGraph } from '../src/export-core.js';
import { naiveExport } from '../src/naive.js';
import { utf8Bytes } from '../src/protocol.js';

const g32 = buildRound32();
const r32 = exportGraph(g32, { budgetLimit: 6144 });
console.log('round32 fdc bytes =', r32.bytes, '| budget ok =', r32.budget.ok, '| leaks =', r32.leaks.length);
console.log('stats =', JSON.stringify(r32.stats));
const naive = naiveExport(g32);
console.log('naive verbose bytes =', utf8Bytes(naive));

const a = buildRound45();
const b = buildRound45({ swapTwins: true });
const ra = exportGraph(a);
const rb = exportGraph(b);
console.log('round45 fdc A =', ra.bytes, ' B =', rb.bytes, ' leaksA =', ra.leaks.length, ' leaksB =', rb.leaks.length);
console.log('cause order A =', a.causes.map((c) => c.id).join(','));
console.log('cause order B =', b.causes.map((c) => c.id).join(','));
console.log('--- round32 package head ---');
console.log(r32.text.split('\n').slice(0, 8).join('\n'));
