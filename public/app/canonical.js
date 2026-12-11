// 规范化签名载荷：键排序、无空白、UTF-8。
// 便笺签名绑定以下字段；消息编号相同但正文不同时，载荷必然不同。
export function canonicalJson(value) {
  if (value === null || typeof value !== 'object') return JSON.stringify(value);
  if (Array.isArray(value)) return '[' + value.map(canonicalJson).join(',') + ']';
  const keys = Object.keys(value).sort();
  return '{' + keys.map((k) => JSON.stringify(k) + ':' + canonicalJson(value[k])).join(',') + '}';
}

export const NOTE_PAYLOAD_FIELDS = Object.freeze([
  'v',
  'institution',
  'edition',
  'messageNo',
  'body',
  'keyFingerprint',
]);

export const NOTE_ALLOWED_FIELDS = Object.freeze([
  'id',
  'v',
  'institution',
  'edition',
  'messageNo',
  'body',
  'keyFingerprint',
  'signature',
]);

export function notePayload(note) {
  return canonicalJson({
    v: note.v,
    institution: note.institution,
    edition: note.edition,
    messageNo: note.messageNo,
    body: note.body,
    keyFingerprint: note.keyFingerprint,
  });
}
