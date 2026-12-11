#!/usr/bin/env node
// 生成随题合成样例：两机构各一把 P-256 钥（旧钥轮出、新钥轮入），
// 便笺的机构/版次/消息编号完全重合，仅签名钥指纹不同；两份公开验证资料各 2048 字节证书正文。
// 发签资料（私钥）写入 fixtures/internal/，绝不进入 public/。
import { writeFile, mkdir, rm } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { canonicalJson, notePayload } from '../public/app/canonical.js';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const publicDir = path.join(root, 'public');
const internalDir = path.join(root, 'fixtures', 'internal');

const INSTITUTION = 'joint-editorial';
const EDITION = '2026-winter';
const MESSAGE_NO = '10427';
const BODY = '轮换窗口内，两机构各自以在册钥独立签署同一条消息。';

function bytesToBase64Url(bytes) {
  let binary = '';
  for (const b of bytes) binary += String.fromCharCode(b);
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

async function fingerprintOfJwk(jwk) {
  const toBytes = (s) => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0));
  const x = toBytes(jwk.x);
  const y = toBytes(jwk.y);
  const point = new Uint8Array(65);
  point[0] = 4;
  point.set(x, 1);
  point.set(y, 33);
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', point));
  return bytesToBase64Url(digest.slice(0, 16));
}

async function makeKey(label) {
  const pair = await crypto.subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, true, ['sign', 'verify']);
  const priv = await crypto.subtle.exportKey('jwk', pair.privateKey);
  const pub = await crypto.subtle.exportKey('jwk', pair.publicKey);
  const fingerprint = await fingerprintOfJwk(pub);
  return { label, pair, privateJwk: priv, publicJwk: { kty: pub.kty, crv: pub.crv, x: pub.x, y: pub.y }, fingerprint };
}

async function signNote(key, note) {
  const payload = new TextEncoder().encode(notePayload(note));
  const sig = new Uint8Array(await crypto.subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, key.pair.privateKey, payload));
  return { ...note, signature: bytesToBase64Url(sig) };
}

function makeCertificate(fillByte) {
  // 合成 DER 形状的 2048 字节证书正文；仅用于本地样例的体积核算。
  const bytes = new Uint8Array(2048);
  bytes[0] = 0x30;
  bytes[1] = 0x82;
  bytes[2] = 0x07;
  bytes[3] = 0xfe;
  for (let i = 4; i < bytes.length; i += 1) {
    bytes[i] = (fillByte * 31 + i * 17) % 256;
  }
  // 内嵌一段可识别的合成颁发者串，便于人工核对。
  const issuer = new TextEncoder().encode('CN=LOCAL-SYNTHETIC-ONLY');
  bytes.set(issuer, 16);
  return bytesToBase64Url(bytes);
}

export async function main({ quiet = false } = {}) {
  await rm(path.join(publicDir, 'pub'), { recursive: true, force: true });
  await rm(path.join(publicDir, 'data'), { recursive: true, force: true });
  await rm(internalDir, { recursive: true, force: true });
  await mkdir(path.join(publicDir, 'pub', INSTITUTION), { recursive: true });
  await mkdir(path.join(publicDir, 'data'), { recursive: true });
  await mkdir(internalDir, { recursive: true });

  const outgoing = await makeKey('outgoing');
  const incoming = await makeKey('incoming');

  const baseNote = {
    v: '1',
    institution: INSTITUTION,
    edition: EDITION,
    messageNo: MESSAGE_NO,
    body: BODY,
  };

  const outgoingNote = await signNote(outgoing, { ...baseNote, keyFingerprint: outgoing.fingerprint });
  const incomingNote = await signNote(incoming, { ...baseNote, keyFingerprint: incoming.fingerprint });
  const tamperedNote = {
    ...outgoingNote,
    id: 'note-tampered',
    // 只改一个字，编号/机构/版次与指纹全部保持不变。
    body: BODY.replace('同一条消息', '同一条讯息'),
  };

  const packages = [
    { key: outgoing, certFill: 7 },
    { key: incoming, certFill: 11 },
  ];
  for (const { key, certFill } of packages) {
    const pkg = {
      institution: INSTITUTION,
      keyFingerprint: key.fingerprint,
      jwk: key.publicJwk,
      certificate: makeCertificate(certFill),
    };
    await writeFile(
      path.join(publicDir, 'pub', INSTITUTION, `${key.fingerprint}.json`),
      JSON.stringify(pkg, null, 2) + '\n',
      'utf8',
    );
  }

  const notes = [
    { ...outgoingNote, id: 'note-outgoing' },
    { ...incomingNote, id: 'note-incoming' },
    { ...tamperedNote },
  ];

  const manifest = {
    institution: INSTITUTION,
    edition: EDITION,
    messageNo: MESSAGE_NO,
    keys: [
      { role: 'outgoing', fingerprint: outgoing.fingerprint },
      { role: 'incoming', fingerprint: incoming.fingerprint },
    ],
    notes: [
      { id: 'note-outgoing', pane: 'outgoing', expected: 'accepted' },
      { id: 'note-incoming', pane: 'incoming', expected: 'accepted' },
      { id: 'note-tampered', pane: 'outgoing', expected: 'rejected' },
    ],
  };
  await writeFile(path.join(publicDir, 'data', 'manifest.json'), JSON.stringify(manifest, null, 2) + '\n');
  await writeFile(path.join(publicDir, 'data', 'notes.json'), JSON.stringify({ notes }, null, 2) + '\n');

  await writeFile(
    path.join(internalDir, 'signing-material.json'),
    JSON.stringify(
      {
        warning: '内部发签资料，仅存于 fixtures/internal，禁止发布到 public/。',
        keys: [
          { role: 'outgoing', fingerprint: outgoing.fingerprint, privateJwk: outgoing.privateJwk },
          { role: 'incoming', fingerprint: incoming.fingerprint, privateJwk: incoming.privateJwk },
        ],
      },
      null,
      2,
    ) + '\n',
  );

  // 便于人工核对的摘要。
  const summary = {
    institution: INSTITUTION,
    fingerprints: { outgoing: outgoing.fingerprint, incoming: incoming.fingerprint },
    certificateBytes: packages.map(({ key, certFill }) => {
      const cert = makeCertificate(certFill);
      return { role: key.label, fingerprint: key.fingerprint, bytes: Buffer.from(cert.replace(/-/g, '+').replace(/_/g, '/'), 'base64').length };
    }),
    canonicalSample: canonicalJson({ b: 2, a: 1 }),
  };
  if (!quiet) console.log(JSON.stringify(summary, null, 2));
  return summary;
}

export { fingerprintOfJwk, bytesToBase64Url, makeKey, signNote, makeCertificate, INSTITUTION, EDITION, MESSAGE_NO, BODY };

if (process.argv[1] && import.meta.url === new URL(`file://${process.argv[1]}`).href) {
  main().catch((err) => {
    console.error(err);
    process.exitCode = 1;
  });
}
