// Shared synthetic schema and messages for the test suite.
import { defineSchema, encodePath } from '../src/index.js';

export const schema = defineSchema({
  name: 'OrderEvent',
  fields: {
    eventId: { type: 'string' },
    version: { type: 'number' },
    active: { type: 'boolean' },
    remark: { type: 'string', nullable: true },
    customer: {
      type: 'record',
      fields: {
        name: { type: 'string' },
        age: { type: 'number' },
        address: {
          type: 'record',
          fields: { city: { type: 'string' }, zip: { type: 'string' } },
        },
      },
      extensions: { 201: { type: 'string' } },
    },
    labels: { type: 'map', value: { type: 'string' } },
    items: {
      type: 'map',
      value: {
        type: 'record',
        fields: { sku: { type: 'string' }, qty: { type: 'number' } },
      },
    },
    payload: {
      type: 'oneof',
      branches: {
        text: { fields: { content: { type: 'string' }, lang: { type: 'string' } } },
        image: {
          fields: { url: { type: 'string' }, width: { type: 'number' }, height: { type: 'number' } },
        },
        file: { fields: { name: { type: 'string' }, size: { type: 'number' } } },
      },
    },
  },
  extensions: {
    101: { type: 'string' },
    102: { type: 'number' },
  },
});

export function baseMessage() {
  return {
    eventId: 'evt-1',
    version: 1,
    active: true,
    remark: null,
    customer: {
      name: 'Ada',
      age: 36,
      address: { city: 'Shanghai', zip: '200000' },
      201: 'cust-ext',
    },
    labels: { env: 'prod', 'a.b': 'dot-key', 'back\\slash': 'bs-key' },
    items: {
      sku1: { sku: 'A-1', qty: 2 },
      'weird.key': { sku: 'W-1', qty: 1 },
    },
    payload: { text: { content: 'hello', lang: 'en' } },
    101: 'top-ext',
    102: 42,
    // Undeclared numbered extension: opaque, must survive every patch.
    999: { opaque: true, nested: [1, 'x', { keep: true }] },
  };
}

// Canonical encoded paths for frequently used addresses.
export const P = {
  eventId: 'eventId',
  version: 'version',
  active: 'active',
  remark: 'remark',
  customerName: 'customer.name',
  customerAge: 'customer.age',
  city: 'customer.address.city',
  zip: 'customer.address.zip',
  customerExt: 'customer.#201',
  labelsEnv: 'labels.env',
  labelsDot: String.raw`labels.a\.b`, // key "a.b"
  labelsBackslash: encodePath([
    { t: 'n', n: 'labels' },
    { t: 'n', n: 'back\\slash' }, // key contains one backslash
  ]),
  itemsSku1Qty: 'items.sku1.qty',
  itemsWeirdQty: encodePath([
    { t: 'n', n: 'items' },
    { t: 'n', n: 'weird.key' },
    { t: 'n', n: 'qty' },
  ]),
  textContent: 'payload.text.content',
  textLang: 'payload.text.lang',
  textBranch: 'payload.text',
  imageUrl: 'payload.image.url',
  imageWidth: 'payload.image.width',
  imageHeight: 'payload.image.height',
  imageBranch: 'payload.image',
  fileName: 'payload.file.name',
  fileSize: 'payload.file.size',
  fileBranch: 'payload.file',
  ext101: '#101',
  ext102: '#102',
  ext999: '#999',
};

/** Build a patch from [encodedPath, valueOrMissing] entries. */
export function makePatch(entries) {
  const mask = [];
  const values = {};
  for (const [path, value, hasValue = true] of entries) {
    mask.push(path);
    if (hasValue) values[path] = value;
  }
  return { mask, values };
}

/** Entries helper: delete op. */
export const del = (path) => [path, undefined, false];
/** Entries helper: set op. */
export const set = (path, value) => [path, value, true];

export function clone(value) {
  return structuredClone(value);
}
