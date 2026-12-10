// ruler.js - shared ruler module (4 KiB, lazily imported once by both views)
export const NAME = 'shared-ruler';

// Mount a 0-100mm scale ruler inside the container.
// Front and back surfaces share this single DOM construction.
export function mountRuler(container, label = 'Ruler 0-100 mm') {
  const ruler = document.createElement('div');
  ruler.className = 'ruler';
  ruler.setAttribute('role', 'img');
  ruler.setAttribute('aria-label', label);

  const name = document.createElement('span');
  name.className = 'ruler-name';
  name.textContent = label;
  ruler.append(name);

  for (let mm = 0; mm <= 100; mm += 5) {
    const tick = document.createElement('span');
    const major = mm % 10 === 0;
    tick.className = 'tick ' + (major ? 'major' : 'minor');
    tick.style.left = mm + '%';
    if (major) {
      const num = document.createElement('span');
      num.className = 'num';
      num.textContent = String(mm);
      tick.append(num);
    }
    ruler.append(tick);
  }
  container.append(ruler);
  return ruler;
}

// Switch group: key distinguishes front/back; onChange is injected only
// for editable views, overlay passes a read-only flag instead.
export function mountSwitchGroup(container, key, value, onChange, readonly) {
  const bar = document.createElement('div');
  bar.className = 'switchbar';

  const label = document.createElement('span');
  label.className = 'switch-label';
  label.textContent = key === 'front' ? 'Front switch' : 'Back switch';
  bar.append(label);

  const group = document.createElement('div');
  group.className = 'switch-group';
  group.setAttribute('role', 'group');
  group.setAttribute('aria-label', key === 'front' ? 'Front switch' : 'Back switch');

  for (let n = 1; n <= 9; n++) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'switch-btn';
    btn.dataset.switch = key;
    btn.dataset.value = String(n);
    btn.textContent = String(n);
    btn.setAttribute('aria-pressed', String(n === value));
    if (readonly) {
      btn.disabled = true;
    } else {
      btn.addEventListener('click', () => onChange(key, n));
    }
    group.append(btn);
  }
  bar.append(group);
  container.append(bar);
  return bar;
}
/* SIZE-PAD-BEGIN deterministic alignment padding */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING.............................................. */
/* PADDING........................................ */
/* SIZE-PAD-END */
