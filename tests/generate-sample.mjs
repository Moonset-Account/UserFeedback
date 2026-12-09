// 生成随题合成样例：tests/sample-public-excerpt.html 与对应校样。
// 仅写工作区内的合成文件，供 Python 独立核验与浏览器直接打开。
import { writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { buildPublicFragment } from '../js/fragment.js';
import { APPROVED_TEXTS, APPROVED_PROOF } from '../js/proof-data.js';

const here = dirname(fileURLToPath(import.meta.url));
const fragment = buildPublicFragment(APPROVED_TEXTS);

writeFileSync(join(here, 'sample-public-excerpt.html'), fragment, 'utf8');
writeFileSync(join(here, 'sample-proof.txt'), APPROVED_PROOF, 'utf8');
console.log('已生成 tests/sample-public-excerpt.html 与 tests/sample-proof.txt');
