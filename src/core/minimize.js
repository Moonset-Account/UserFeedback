// 防御性数据最小化：跨信任边界（界面、日志、测试快照）只暴露允许字段，
// 持久化内容再做外部引用与体积检查。所有数据均为本地合成数据。
import { containsExternalReference } from './synthetic.js';
import { ExternalReferenceError, OversizePayloadError } from './errors.js';

const PUBLIC_RESOURCE_FIELDS = ['version', 'id', 'kind', 'sizeBytes'];
const PUBLIC_UNIT_FIELDS = ['version', 'id', 'sourceFile', 'private', 'mappingCount'];
const PUBLIC_MAPPING_FIELDS = ['generated', 'original', 'symbol'];
const PUBLIC_LOCATION_FIELDS = ['unitId', 'version', 'exact', 'generated', 'original', 'symbol'];

export function pick(record, allowedFields) {
  const out = {};
  for (const field of allowedFields) {
    if (Object.prototype.hasOwnProperty.call(record, field)) {
      out[field] = record[field];
    }
  }
  return out;
}

export function sanitizeResource(resource) {
  return pick(resource, PUBLIC_RESOURCE_FIELDS);
}

export function sanitizeUnit(unit) {
  const meta = pick(unit, PUBLIC_UNIT_FIELDS);
  // 定位表本体属于私有诊断数据：元数据可展示，完整映射不进入通用日志/快照。
  return meta;
}

export function sanitizeLocation(location) {
  return pick(location, PUBLIC_LOCATION_FIELDS);
}

export function sanitizeMapping(mapping) {
  return pick(mapping, PUBLIC_MAPPING_FIELDS);
}

// 持久化前的最小化校验：拒绝外部引用、拒绝超大体，保证缓存只存合成小记录。
export function assertMinimalRecord(record, maxBytes = 4096) {
  const text = JSON.stringify(record);
  if (text.length > maxBytes) {
    throw new OversizePayloadError(`记录体积 ${text.length} 超过上限 ${maxBytes} 字节`);
  }
  if (containsExternalReference(text)) {
    throw new ExternalReferenceError('记录中检测到禁止的外部引用');
  }
  return text.length;
}

// 日志/界面对外状态：只保留计数与版本归属，不含任何资料正文或映射细节。
export function minimalSnapshot(stats) {
  return {
    resources: stats.resources.map((entry) => pick(entry, ['version', 'id', 'sizeBytes'])),
    units: stats.units.map((entry) => pick(entry, ['version', 'id', 'mappingCount', 'private'])),
    totals: {
      resourceCount: stats.resources.length,
      unitCount: stats.units.length,
      maxLocationTables: stats.maxLocationTables,
      heldVersions: stats.heldVersions,
    },
  };
}
