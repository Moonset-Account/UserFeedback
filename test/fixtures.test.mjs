// 正常 + 边界测试之一：合成语言包文件的精确字节契约与脚本可求值性。
import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';

import { PACKAGE_SPECS, BUDGET_MAX_BYTES, buildPackageScript } from '../web/i18n-package-manifest.mjs';
import { parsePackageScript } from '../web/i18n-runtime.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const webRoot = join(here, '..', 'web');

const BY_ID = new Map(PACKAGE_SPECS.map((spec) => [spec.id, spec]));

describe('语言包精确字节契约（题面数字）', () => {
  test('四个法语包的声明字节与题面完全一致', () => {
    assert.equal(BY_ID.get('fr-CA.common').targetBytes, 384);
    assert.equal(BY_ID.get('fr-CA.supplement').targetBytes, 768);
    assert.equal(BY_ID.get('fr-CA.hall1.main').targetBytes, 512);
    assert.equal(BY_ID.get('fr-CA.hall2.main').targetBytes, 512);
    assert.equal(
      PACKAGE_SPECS.filter((s) => s.lang === 'fr-CA').reduce((n, s) => n + s.targetBytes, 0),
      BUDGET_MAX_BYTES
    );
    assert.equal(BUDGET_MAX_BYTES, 2176);
  });

  for (const spec of PACKAGE_SPECS) {
    test(`磁盘文件 ${spec.file} 恰好 ${spec.targetBytes} 字节（UTF-8）`, async () => {
      const raw = await readFile(join(webRoot, spec.file));
      assert.equal(raw.length, spec.targetBytes,
        `${spec.file} 实际 ${raw.length} B，应为 ${spec.targetBytes} B`);
      // 多字节法语字符也必须按 UTF-8 字节而非字符数计量。
      const text = raw.toString('utf8');
      assert.equal(Buffer.byteLength(text, 'utf8'), spec.targetBytes);
    });

    test(`${spec.file} 是可注册的语言脚本且 id/messages 完整`, async () => {
      const text = await readFile(join(webRoot, spec.file), 'utf8');
      const pkg = parsePackageScript(text);
      assert.equal(pkg.id, spec.id);
      assert.equal(pkg.lang, spec.lang);
      assert.equal(pkg.layer, spec.layer);
      assert.ok(pkg.messages && typeof pkg.messages === 'object');
      for (const [key, value] of Object.entries(spec.messages)) {
        assert.equal(pkg.messages[key], value, `消息 ${spec.id}.${key} 与清单一致`);
      }
    });

    test(`生成器对 ${spec.id} 的确定性产物与磁盘文件逐字节一致`, async () => {
      const onDisk = await readFile(join(webRoot, spec.file), 'utf8');
      assert.equal(buildPackageScript(spec), onDisk);
    });
  }

  test('关键路由的内容前提成立：h1 主包无 a，h2 主包有 a，补充包有 a', () => {
    assert.equal(Object.hasOwn(BY_ID.get('fr-CA.hall1.main').messages, 'a'), false);
    assert.equal(Object.hasOwn(BY_ID.get('fr-CA.hall2.main').messages, 'a'), true);
    assert.equal(Object.hasOwn(BY_ID.get('fr-CA.supplement').messages, 'a'), true);
    assert.equal(Object.hasOwn(BY_ID.get('fr-CA.common').messages, 'c'), true);
    assert.equal(Object.hasOwn(BY_ID.get('fr-CA.hall1.main').messages, 'b'), true);
    assert.equal(Object.hasOwn(BY_ID.get('fr-CA.hall2.main').messages, 'b'), true);
  });
});
