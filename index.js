// Public entry point for the shared Braille terminal display module.
//
// Quick start:
//   import { BrailleDisplay, convertToBraille } from './index.js';
//
//   const display = new BrailleDisplay({
//     text: 'Call Alice at 555-0100',
//     fields: [{ id: 'phone', start: 14, end: 22 }],
//     abbreviations: [{ pattern: 'Call', cells: [0x01, 0x03] }],
//   });
//   display.render('public'); // braille glyphs, phone -> one "⠿" placeholder

export {
  PLACEHOLDER_MASK,
  DOT_BITS,
  maskFromDots,
  glyphForMask,
  maskFromGlyph,
  defaultAlphabet,
  normalizeAlphabet,
} from './src/braille.js';

export {
  AbbreviationTable,
  convertToBraille,
  defaultIsPunctuation,
  normalizePunctuation,
} from './src/abbreviations.js';

export {
  BrailleDisplay,
  View,
  createBrailleDisplay,
  MODE_PUBLIC,
  MODE_PRIVATE,
} from './src/display.js';

export { BrailleDisplay as default } from './src/display.js';
