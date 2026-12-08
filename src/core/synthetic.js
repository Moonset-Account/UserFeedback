// 合成数据域：题面中的两个版本、每版四份资料、四个私有诊断单元全部在此生成。
// 仅使用合成输入，所有内容由版本号经确定性 PRNG 派生，可重复、可核验，无任何外部数据。
import { hashString, mulberry32 } from './prng.js';
import {
  ExternalReferenceError,
  InvalidKeyError,
  OversizePayloadError,
  UnknownVersionError,
} from './errors.js';

export const VERSIONS = Object.freeze(['old-1.0', 'new-2.0']);
export const RESOURCE_COUNT = 4;
export const UNIT_COUNT = 4;
export const MAPPINGS_PER_UNIT = 8;
export const MAX_BODY_BYTES = 2048;

// 键名仅允许小写字母、数字、点与连字符；命名空间/主键一律先过该校验。
const KEY_PATTERN = /^[a-z0-9][a-z0-9.-]{0,63}$/;

export function assertKnownVersion(version) {
  if (typeof version !== 'string' || !VERSIONS.includes(version)) {
    throw new UnknownVersionError(`未知版本: ${String(version)}`);
  }
}

export function assertSafeKey(key) {
  if (typeof key !== 'string' || !KEY_PATTERN.test(key)) {
    throw new InvalidKeyError(`非法键名: ${String(key)}`);
  }
}

// 复合键（存储适配器使用）：两段分别校验后拼接，杜绝注入式键名跨域读取。
export function compoundKey(version, id) {
  assertKnownVersion(version);
  assertSafeKey(id);
  return `${version}:${id}`;
}

export function splitCompoundKey(key) {
  const sep = key.indexOf(':');
  if (sep < 0) throw new InvalidKeyError(`缺少版本前缀: ${key}`);
  const version = key.slice(0, sep);
  const id = key.slice(sep + 1);
  assertKnownVersion(version);
  assertSafeKey(id);
  return { version, id };
}

// 外部引用探测：持久化内容必须保持同源、合成、最小化。
const EXTERNAL_PATTERN =
  /(?:https?:)?\/\/[^\s"']+|wss?:\/\/[^\s"']+|@import|url\(\s*['"]?https?:|fetch\(\s*['"]https?:/i;

export function containsExternalReference(text) {
  if (typeof text !== 'string') return false;
  return EXTERNAL_PATTERN.test(text);
}

function assertNoExternalReference(text, label) {
  if (containsExternalReference(text)) {
    throw new ExternalReferenceError(`${label} 含有禁止的外部引用`);
  }
}

// 资料内容刻意保持短小并带上限，体现数据最小化与体积防御。
function makeResourceBody(version, index, rnd) {
  const lines = [
    `// synthetic build artifact v=${version} file=${index}`,
    `const SYNTHETIC_FLAG_${index} = ${Math.floor(rnd() * 100000)};`,
    `export function synthetic_${version.replace(/[.]/g, '_')}_${index}() {`,
    `  return ${JSON.stringify(`local-only-${version}-${index}`)};`,
    '}',
  ];
  const body = lines.join('\n');
  if (body.length > MAX_BODY_BYTES) {
    throw new OversizePayloadError(`资料体积超过上限 ${MAX_BODY_BYTES} 字节`);
  }
  return body;
}

export function makeResource(version, index) {
  assertKnownVersion(version);
  const rnd = mulberry32(hashString(`${version}|resource|${index}`));
  const id = `resource-${index + 1}`;
  const body = makeResourceBody(version, index, rnd);
  assertNoExternalReference(body, `资料 ${version}/${id}`);
  return {
    version,
    id,
    kind: 'build-artifact',
    sizeBytes: body.length,
    body,
  };
}

export function makeResources(version) {
  assertKnownVersion(version);
  const out = [];
  for (let i = 0; i < RESOURCE_COUNT; i++) out.push(makeResource(version, i));
  return out;
}

// 私有诊断单元：每个单元持有一份生成代码 -> 源码位置的映射表。
// 坐标全部为合成文件内的确定性位置，不涉及任何真实源码或凭据。
export function makeLocationTable(version, index) {
  assertKnownVersion(version);
  const unitId = `diag-unit-${index + 1}`;
  const sourceFile = `synthetic-src/${unitId}.ts`;
  const rnd = mulberry32(hashString(`${version}|unit|${index}`));
  const mappings = [];
  let generatedLine = 1;
  for (let m = 0; m < MAPPINGS_PER_UNIT; m++) {
    generatedLine += 1 + Math.floor(rnd() * 3);
    const generatedColumn = Math.floor(rnd() * 80);
    const originalLine = 1 + Math.floor(rnd() * 200);
    const originalColumn = Math.floor(rnd() * 80);
    const symbol = `symbol_${index + 1}_${m + 1}`;
    mappings.push({
      generated: { line: generatedLine, column: generatedColumn },
      original: { file: sourceFile, line: originalLine, column: originalColumn },
      symbol,
    });
  }
  return {
    version,
    id: unitId,
    sourceFile,
    private: true,
    mappingCount: mappings.length,
    mappings,
  };
}

export function makeUnits(version) {
  assertKnownVersion(version);
  const out = [];
  for (let i = 0; i < UNIT_COUNT; i++) out.push(makeLocationTable(version, i));
  return out;
}

// 在一份定位表内定位报错：先精确匹配，再取最近的不晚于该位置的映射（边界条件）。
export function locateInTable(table, generatedLine, generatedColumn) {
  if (!table || !Array.isArray(table.mappings)) return null;
  let exact = null;
  let floor = null;
  for (const mapping of table.mappings) {
    if (
      mapping.generated.line === generatedLine &&
      mapping.generated.column === generatedColumn
    ) {
      exact = mapping;
      break;
    }
    const notAfter =
      mapping.generated.line < generatedLine ||
      (mapping.generated.line === generatedLine &&
        mapping.generated.column <= generatedColumn);
    if (notAfter) {
      if (
        !floor ||
        mapping.generated.line > floor.generated.line ||
        (mapping.generated.line === floor.generated.line &&
          mapping.generated.column > floor.generated.column)
      ) {
        floor = mapping;
      }
    }
  }
  const chosen = exact || floor;
  if (!chosen) return null;
  return {
    unitId: table.id,
    version: table.version,
    exact: Boolean(exact),
    generated: chosen.generated,
    original: chosen.original,
    symbol: chosen.symbol,
  };
}

// 供页面“定位报错”按钮与测试使用的确定性查询样例（含精确点与边界点）。
export function sampleQueries(version) {
  const units = makeUnits(version);
  const first = units[0].mappings[0];
  const last = units[UNIT_COUNT - 1].mappings[MAPPINGS_PER_UNIT - 1];
  return [
    {
      label: '精确命中（首条映射）',
      unitId: units[0].id,
      line: first.generated.line,
      column: first.generated.column,
      expectExact: true,
    },
    {
      label: '边界回退（映射点之后一列）',
      unitId: units[0].id,
      line: first.generated.line,
      column: first.generated.column + 1,
      expectExact: false,
    },
    {
      label: '末单元末条映射精确命中',
      unitId: last.id,
      line: last.generated.line,
      column: last.generated.column,
      expectExact: true,
    },
  ];
}
