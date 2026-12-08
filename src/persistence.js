// src/persistence.js
// Persistence for the close-and-recover requirement.
//
// Two logical pieces are stored:
//   ARCHIVE_KEY  -> the undo archive (FTU1/FTUZ1 text), the data bounded by 16 KiB
//   CURRENT_KEY  -> JSON {rows, cols, cells} of the current (latest) table anchor
// Recovery after closing the page = TableHistory.fromTexts({archiveText,
// currentText}). Nothing else is required.

import { TableHistory, utf8Bytes } from './core.js';

export const ARCHIVE_KEY = 'feishu-table-undo:archive:v1';
export const CURRENT_KEY = 'feishu-table-undo:current:v1';
export const META_KEY = 'feishu-table-undo:meta:v1';

export function memoryStorage(initial = {}) {
  const map = new Map(Object.entries(initial));
  return {
    getItem(key) {
      return map.has(key) ? map.get(key) : null;
    },
    setItem(key, value) {
      map.set(key, String(value));
    },
    removeItem(key) {
      map.delete(key);
    },
    clear() {
      map.clear();
    },
    _map: map,
  };
}

export function getDefaultStorage() {
  if (typeof localStorage !== 'undefined') return localStorage;
  return null;
}

export function storageAvailable(storage) {
  const s = storage || getDefaultStorage();
  if (!s) return false;
  try {
    const probe = '__ftu_probe__';
    s.setItem(probe, '1');
    s.removeItem(probe);
    return true;
  } catch {
    return false;
  }
}

export function saveHistory(history, storage) {
  const s = storage || getDefaultStorage();
  if (!s) throw new Error('persistence: no storage available');
  const archiveText = history.toArchiveText();
  const currentText = history.toCurrentText();
  s.setItem(ARCHIVE_KEY, archiveText);
  s.setItem(CURRENT_KEY, currentText);
  const meta = {
    format: 'feishu-table-undo-meta/1',
    rows: history.rows,
    cols: history.cols,
    rounds: history.length,
    archiveBytes: utf8Bytes(archiveText),
    currentBytes: utf8Bytes(currentText),
    savedAt: new Date().toISOString(),
  };
  s.setItem(META_KEY, JSON.stringify(meta));
  return {
    archiveBytes: utf8Bytes(archiveText),
    currentBytes: utf8Bytes(currentText),
    totalBytes: utf8Bytes(archiveText) + utf8Bytes(currentText) + utf8Bytes(JSON.stringify(meta)),
  };
}

export function loadHistory(storage) {
  const s = storage || getDefaultStorage();
  if (!s) return null;
  const archiveText = s.getItem(ARCHIVE_KEY);
  const currentText = s.getItem(CURRENT_KEY);
  if (archiveText == null || currentText == null) return null;
  return TableHistory.fromTexts({ archiveText, currentText });
}

export function clearHistory(storage) {
  const s = storage || getDefaultStorage();
  if (!s) return;
  s.removeItem(ARCHIVE_KEY);
  s.removeItem(CURRENT_KEY);
  s.removeItem(META_KEY);
}

export function readMeta(storage) {
  const s = storage || getDefaultStorage();
  if (!s) return null;
  const raw = s.getItem(META_KEY);
  return raw ? JSON.parse(raw) : null;
}

// One-file recovery bundle used by export/import (archive + current together).
export function buildBundle(history) {
  return {
    format: 'ftu-recovery-bundle/1',
    rows: history.rows,
    cols: history.cols,
    archive: history.toArchiveText(),
    current: JSON.parse(history.toCurrentText()),
  };
}

export function historyFromBundle(bundle) {
  if (!bundle || bundle.format !== 'ftu-recovery-bundle/1' || typeof bundle.archive !== 'string') {
    throw new Error('recovery bundle: unsupported format');
  }
  const currentText = bundle.current ? JSON.stringify(bundle.current) : null;
  return TableHistory.fromTexts({ archiveText: bundle.archive, currentText });
}

export function downloadText(filename, text, mime = 'text/plain;charset=utf-8') {
  if (typeof document === 'undefined' || typeof Blob === 'undefined') {
    throw new Error('downloadText requires a browser DOM');
  }
  const blob = new Blob([text], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}
