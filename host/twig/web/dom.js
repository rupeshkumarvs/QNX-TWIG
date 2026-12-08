// The one way pages build DOM: textContent only, never innerHTML, so every
// value from the server stays text. Shared by the landing, sign-in and console pages.
export const $ = (s) => document.querySelector(s);
export const h = (tag, attrs = {}, ...kids) => {
  const e = tag === 'svg' || ['g', 'circle', 'line', 'text', 'title'].includes(tag)
    ? document.createElementNS('http://www.w3.org/2000/svg', tag) : document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith('on')) e.addEventListener(k.slice(2), v); else e.setAttribute(k, v === true ? '' : v);
  }
  for (const k of kids.flat(Infinity)) if (k !== null && k !== undefined && k !== false) e.append(k instanceof Node ? k : String(k));
  return e;
};
// A view that is still loading: the label is real text (read by screen readers
// and by tests); the bars are decoration that shimmers until the view replaces
// the card. It keeps the class "muted" that a plain loading card had.
export const skeleton = (label, rows = 3) => h('div', { class: 'card skel muted', role: 'status' },
  h('p', { class: 'skel-label', 'data-still': '' }, label),
  h('span', { class: 'bar h', 'aria-hidden': 'true' }),
  ...Array.from({ length: rows }, (_, i) => h('span', { class: `bar ${['m', 'l', 's'][i % 3]}`, 'aria-hidden': 'true' })));
