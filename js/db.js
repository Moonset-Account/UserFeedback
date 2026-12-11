// IndexedDB 层。钥匙以不可导出的 CryptoKey 对象存储，结构化克隆后重新读回仍不可导出。
const DB_NAME = 'hmac-seat-desk';
// v2：便笺改用复合主键（席位::编号），两席可用相同编号而不互相覆盖。
const DB_VERSION = 2;
const SEAT_STORE = 'seats';
const NOTE_STORE = 'notes';
export const NOTE_KEY_SEP = '::';
// 复合主键字段命名为 recordKey，避免与“钥匙/密钥”语义混淆（也避免导出时误读）。
export const noteKeyOf = (seatId, noteId) => `${seatId}${NOTE_KEY_SEP}${noteId}`;

let dbPromise = null;

function requestToPromise(req) {
  return new Promise((resolve, reject) => {
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

function transactionDone(tx) {
  return new Promise((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error || new Error('transaction aborted'));
  });
}

export function openDB() {
  if (dbPromise) return dbPromise;
  dbPromise = new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      const tx = req.transaction;
      if (!db.objectStoreNames.contains(SEAT_STORE)) {
        db.createObjectStore(SEAT_STORE, { keyPath: 'seatId' });
      }
      if (db.objectStoreNames.contains(NOTE_STORE) && req.oldVersion < 2) {
        // v1 以 note.id 为主键；v2 改为复合键。旧库整体重建以避免编号冲突歧义。
        db.deleteObjectStore(NOTE_STORE);
      }
      if (!db.objectStoreNames.contains(NOTE_STORE)) {
        db.createObjectStore(NOTE_STORE, { keyPath: 'recordKey' });
      }
      // 保证升级事务被引用，避免某些实现提前收尾。
      void tx;
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
    req.onblocked = () => reject(new Error('IndexedDB blocked by another connection'));
  });
  return dbPromise;
}

export async function closeDB() {
  if (!dbPromise) return;
  try {
    const db = await dbPromise;
    db.close();
  } finally {
    dbPromise = null;
  }
}

export async function reopenDB() {
  await closeDB();
  return openDB();
}

export async function getSeat(seatId) {
  const db = await openDB();
  const tx = db.transaction(SEAT_STORE, 'readonly');
  const result = await requestToPromise(tx.objectStore(SEAT_STORE).get(seatId));
  await transactionDone(tx);
  return result || null;
}

export async function putSeat(record) {
  const db = await openDB();
  const tx = db.transaction(SEAT_STORE, 'readwrite');
  tx.objectStore(SEAT_STORE).put(record);
  await transactionDone(tx);
  return record;
}

export async function deleteSeat(seatId) {
  const db = await openDB();
  const tx = db.transaction(SEAT_STORE, 'readwrite');
  tx.objectStore(SEAT_STORE).delete(seatId);
  await transactionDone(tx);
}

export async function putNote(note) {
  if (!note || typeof note.seatId !== 'string' || typeof note.id !== 'string') {
    throw new TypeError('note must carry seatId and id');
  }
  const record = { ...note, recordKey: noteKeyOf(note.seatId, note.id) };
  const db = await openDB();
  const tx = db.transaction(NOTE_STORE, 'readwrite');
  tx.objectStore(NOTE_STORE).put(record);
  await transactionDone(tx);
  return record;
}

export async function getNote(seatId, noteId) {
  const db = await openDB();
  const tx = db.transaction(NOTE_STORE, 'readonly');
  const result = await requestToPromise(tx.objectStore(NOTE_STORE).get(noteKeyOf(seatId, noteId)));
  await transactionDone(tx);
  return result || null;
}

export async function findNoteByKey(compositeKey) {
  const db = await openDB();
  const tx = db.transaction(NOTE_STORE, 'readonly');
  const result = await requestToPromise(tx.objectStore(NOTE_STORE).get(compositeKey));
  await transactionDone(tx);
  return result || null;
}

export async function listNotes() {
  const db = await openDB();
  const tx = db.transaction(NOTE_STORE, 'readonly');
  const result = await requestToPromise(tx.objectStore(NOTE_STORE).getAll());
  await transactionDone(tx);
  return result || [];
}
