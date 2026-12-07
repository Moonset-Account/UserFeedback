// Runnable synthetic demonstration of the shared Braille terminal module.
// Run: node examples/quickstart.mjs
// All data here is local, synthetic and offline.

import { BrailleDisplay, glyphForMask } from '../index.js';

const text = 'Call Ada at 555-0100 about the plan, please.';
// Locate protected fields by their synthetic contents (offset convention is
// UTF-16 code-unit index, half-open [start, end)).
const phone = '555-0100';
const contact = 'Ada';
const fields = [
  { id: 'contact', start: text.indexOf(contact), end: text.indexOf(contact) + contact.length },
  { id: 'phone', start: text.indexOf(phone), end: text.indexOf(phone) + phone.length },
];

// Synthetic abbreviation table: entries map a source pattern to explicit
// 6-dot masks. Patterns may contain spaces (cross-word); longest wins and
// punctuation is always a match boundary.
const abbreviations = [
  { pattern: 'Call', cells: [0x17, 0x13] },       // r-like + h-like markers
  { pattern: 'the plan', cells: [0x1e, 0x0f] },   // cross-word contraction
  { pattern: 'plan', cells: [0x0f] },            // shorter alternative (loses where 'the plan' matches)
  { pattern: 'please', cells: [0x0f, 0x13] },
];

const terminal = new BrailleDisplay({ text, fields, abbreviations, mode: 'public' });

const show = (label, value) => console.log(`${label}: ${value}`);

console.log('=== 1. Public mode (shared terminal surface) ===');
show('source text      ', text);
show('public braille   ', terminal.render('public'));
show('public cell count', terminal.publicView.length);
console.log('placeholder facts (one cell per field, length hidden):');
for (const report of terminal.privacyReport()) {
  console.log(
    `  - ${report.fieldId}: placeholder cell #${report.placeholderCellIndex} `
    + `glyph=${glyphForMask(report.placeholderMask)} displayedCells=${report.displayedCells} `
    + `(internal sourceLength=${report.sourceLength} is never encoded on screen)`,
  );
}

console.log('\n=== 2. Routing keys ===');
for (const cell of terminal.publicView.cells) {
  const selection = terminal.routeCell(cell.index, 'public');
  const where = selection.type === 'field'
    ? `FIELD ${selection.fieldId} -> whole range [${selection.range.start},${selection.range.end})`
    : `text ${selection.pattern ? `abbrev=${JSON.stringify(selection.pattern)}` : selection.cellKind} -> [${selection.range.start},${selection.range.end})`;
  console.log(`  route key above cell ${String(cell.index).padStart(2)} ${cell.glyph}  ${where}`);
}
const phonePlaceholder = terminal.publicView.cells.find((c) => c.fieldId === 'phone');
console.log('pressing the route key on the phone placeholder yields only:',
  JSON.stringify(terminal.pressRouteKey(phonePlaceholder.index)));

console.log('\n=== 3. Switch to private display ===');
terminal.setMode('private');
show('private braille  ', terminal.render('private'));
console.log('public map still locates the phone field:',
  JSON.stringify(terminal.routeCell(phonePlaceholder.index, 'public').range));

console.log('\n=== 4. Insert a character, then undo one edit ===');
const insertAt = text.indexOf('about'); // insert just before the public word 'about'
terminal.insertText(insertAt, 'Z');
console.log(`after inserting 'Z' at offset ${insertAt}: ${terminal.text}`);
console.log(`  public glyph: ${terminal.render('public')}`);
console.log(`  inserted char maps to public cell #${terminal.publicView.offsetToCell(insertAt)}`);
console.log(`  phone placeholder now at cell #${terminal.publicView.cells.find((c) => c.fieldId === 'phone').index}`);
terminal.undo();
console.log(`after undo: ${terminal.text}`);
console.log(`  public glyph restored: ${terminal.render('public')}`);
console.log('DONE');
