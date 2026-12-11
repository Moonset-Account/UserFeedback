import { test } from 'node:test';
import assert from 'node:assert/strict';
import { connect } from 'node:net';

import { startServer, HEAD_BYTES, TAIL_BYTES } from '../server.mjs';

/** A tiny HTTP/1.1 client: one request, one connection, streamed by hand. */
function openRequest(port, path) {
  return new Promise((resolve, reject) => {
    const socket = connect(port, '127.0.0.1');
    const state = {
      socket,
      chunks: [],
      status: null,
      headers: null,
      closed: false,
    };
    let headerBuffer = Buffer.alloc(0);
    let headersSeen = false;

    socket.on('connect', () => {
      socket.write(
        `GET ${path} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\nAccept: text/plain\r\n\r\n`,
      );
    });

    socket.on('data', (buffer) => {
      if (headersSeen) {
        state.chunks.push(buffer);
        return;
      }
      headerBuffer = Buffer.concat([headerBuffer, buffer]);
      const index = headerBuffer.indexOf('\r\n\r\n');
      if (index === -1) return;
      headersSeen = true;
      state.headers = headerBuffer.subarray(0, index).toString();
      const statusLine = headerBuffer.subarray(0, headerBuffer.indexOf('\r\n')).toString();
      state.status = Number(statusLine.split(' ')[1]);
      const rest = headerBuffer.subarray(index + 4);
      if (rest.length) state.chunks.push(rest);
      resolve(state);
    });

    socket.on('close', () => {
      state.closed = true;
    });
    socket.on('error', (error) => {
      if (!headersSeen) reject(error);
      else state.closed = true;
    });
  });
}

/** Decode a chunked HTTP body held as an array of raw socket buffers. */
function decodeChunked(chunks) {
  const raw = Buffer.concat(chunks);
  const out = [];
  let cursor = 0;
  while (cursor < raw.length) {
    const lineEnd = raw.indexOf('\r\n', cursor);
    if (lineEnd === -1) break;
    const size = parseInt(raw.subarray(cursor, lineEnd).toString(), 16);
    if (!Number.isFinite(size)) break;
    cursor = lineEnd + 2;
    if (size === 0) break;
    out.push(raw.subarray(cursor, cursor + size));
    cursor += size + 2;
  }
  return Buffer.concat(out);
}

const bodyOf = (state) => decodeChunked(state.chunks);

const wait = (ms) => new Promise((r) => setTimeout(r, ms));

test('annotation endpoint sends 512 bytes first and holds the tail until released', async () => {
  const app = await startServer({ port: 0 });
  try {
    const first = await openRequest(app.port, '/api/commentary/old-slide');
    assert.equal(first.status, 200);
    await wait(60);

    const received = bodyOf(first);
    assert.equal(received.length, HEAD_BYTES, 'exactly the first segment arrived');
    assert.equal(received.toString(), app.annotations['old-slide'].head);

    const before = app.stats();
    const oldRecord = before.requests.find((r) => r.slide === 'old-slide');
    assert.equal(oldRecord.headBytes, 512);
    assert.equal(oldRecord.tailBytes, 0);
    assert.equal(oldRecord.completed, false);

    // The tail is still held: waiting longer must not move the byte count.
    await wait(60);
    assert.equal(bodyOf(first).length, HEAD_BYTES, 'no tail bytes before the release event');

    first.socket.destroy();
    await wait(30);
  } finally {
    await app.close();
  }
});

test('a released tail is written only to a still-open connection', async () => {
  const app = await startServer({ port: 0 });
  try {
    const held = await openRequest(app.port, '/api/commentary/old-slide');
    await wait(40);
    assert.equal(bodyOf(held).length, HEAD_BYTES);

    // The browser reads the head, then flips; the connection is dropped first.
    held.socket.destroy();
    await wait(30);

    const release = app.release('old-slide');
    assert.equal(release.status, 200);
    assert.equal(release.body.released, 0, 'no live handler remained after the client left');

    const record = app.stats().requests.find((r) => r.slide === 'old-slide');
    assert.equal(record.headBytes, 512);
    assert.equal(record.tailBytes, 0, 'tail was never written to the dead connection');
    assert.equal(record.closed, true);
  } finally {
    await app.close();
  }
});

test('a reader that left after 512 bytes never receives the released tail', async () => {
  const app = await startServer({ port: 0 });
  try {
    const held = await openRequest(app.port, '/api/commentary/old-slide');
    await wait(40);
    // What the browser's reader actually got before it flipped away.
    assert.equal(bodyOf(held).length, HEAD_BYTES);

    // Client flips after reading the head; then the source is allowed to send
    // the tail. Dropping the connection models the browser aborting the read.
    held.socket.destroy();
    await wait(30);
    app.release('old-slide');
    await wait(40);

    // No further bytes can reach the reader: the connection is gone.
    assert.equal(bodyOf(held).length, HEAD_BYTES, 'reader stayed at 512 bytes');
    const record = app.stats().requests.find((r) => r.slide === 'old-slide');
    assert.equal(record.headBytes, 512);
    assert.equal(
      record.tailSuppressed || record.closed,
      true,
      'server did not keep the stream open for a departed reader',
    );
  } finally {
    await app.close();
  }
});

test('new slide streams independently and completes before the old tail is released', async () => {
  const app = await startServer({ port: 0 });
  try {
    const newRes = await openRequest(app.port, '/api/commentary/new-slide');
    await wait(80);
    const newBody = bodyOf(newRes);
    assert.equal(newBody.length, HEAD_BYTES + TAIL_BYTES, 'new slide body is complete');
    assert.ok(newBody.toString().startsWith(app.annotations['new-slide'].head));
    assert.ok(newBody.toString().endsWith(app.annotations['new-slide'].lastSentence));

    const stats = app.stats();
    const newRecord = stats.requests.find((r) => r.slide === 'new-slide');
    assert.equal(newRecord.completed, true);
    assert.equal(newRecord.headBytes + newRecord.tailBytes, HEAD_BYTES + TAIL_BYTES);
    assert.equal(stats.gates['old-slide'], false, 'old tail still gated after new slide finished');
  } finally {
    await app.close();
  }
});

test('reset drops a held tail instead of sending it', async () => {
  const app = await startServer({ port: 0 });
  try {
    const held = await openRequest(app.port, '/api/commentary/old-slide');
    await wait(40);
    assert.equal(bodyOf(held).length, HEAD_BYTES);

    const response = await fetch(`${app.url}/api/reset`, { method: 'POST' });
    assert.equal(response.status, 200);
    await wait(50);

    assert.equal(bodyOf(held).length, HEAD_BYTES, 'reset did not push the held tail');
    assert.equal(held.closed, true, 'reset closed the held connection');
    const stats = app.stats();
    assert.equal(stats.gates['old-slide'], false);
    assert.equal(stats.requests.length, 0);
    assert.equal(stats.held.length, 0);
  } finally {
    await app.close();
  }
});

test('reset restores the two-segment protocol for both slides', async () => {
  const app = await startServer({ port: 0 });
  try {
    app.release('old-slide');
    assert.equal(app.stats().gates['old-slide'], true);
    const response = await fetch(`${app.url}/api/reset`, { method: 'POST' });
    assert.equal(response.status, 200);
    assert.equal(app.stats().gates['old-slide'], false);
    assert.equal(app.stats().requests.length, 0);
  } finally {
    await app.close();
  }
});

test('static page and annotation metadata are served locally', async () => {
  const app = await startServer({ port: 0 });
  try {
    const index = await fetch(`${app.url}/`);
    assert.equal(index.status, 200);
    assert.match(index.headers.get('content-type'), /text\/html/);
    const html = await index.text();
    assert.ok(html.includes('基础图'), 'index carries the projector heading');
    assert.ok(html.includes('/main.js'), 'index loads the browser entry point');

    const meta = await (await fetch(`${app.url}/api/annotations`)).json();
    assert.equal(meta['old-slide'].headBytes, 512);
    assert.equal(meta['old-slide'].tailBytes, 32 * 1024);
    assert.equal(meta['new-slide'].headBytes, 512);
  } finally {
    await app.close();
  }
});
