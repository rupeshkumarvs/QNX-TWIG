// The workbench views inside the console: Flight Deck (embedded), Portability Doctor, Fault laboratory.
// Built with textContent only. The Flight Deck page stays at /flightdeck and is embedded here with ?embed=1.
import { h } from './dom.js';

export function deckView() {
  return h('section', { class: 'card wb', 'aria-label': 'Flight Deck' },
    h('span', { class: 'kicker' }, '// Flight Deck · replay, explain, what-if'),
    h('iframe', { class: 'deckframe', src: '/flightdeck?embed=1', title: 'Flight Deck: 3D replay of a QNX system with its causal chain' }));
}

export function portView(api) {
  const out = h('div', { class: 'wb-out', 'aria-live': 'polite' }, h('p', { class: 'muted' }, 'Paste C/C++ source or a makefile. Nothing is saved or run.'));
  const ta = h('textarea', { rows: 12, spellcheck: 'false', placeholder: '#include <sys/neutrino.h>\n…', 'aria-label': 'Source to check' });
  const kind = h('select', { 'aria-label': 'Kind' }, h('option', { value: 'c' }, 'C / C++'), h('option', { value: 'build' }, 'Makefile / build'));
  const run = h('button', { type: 'button', onclick: async () => {
    run.disabled = true;
    try {
      const r = await api('/api/deck/port', { method: 'POST', body: JSON.stringify({ text: ta.value, kind: kind.value }) });
      out.replaceChildren(h('p', {}, `${r.findings.length} finding${r.findings.length === 1 ? '' : 's'} against ${r.rules} QNX portability and real-time rules. Unverified until built with qcc.`),
        h('table', {}, h('thead', {}, h('tr', {}, ...['line', 'rule', 'severity', 'finding', 'QNX fix'].map((x) => h('th', {}, x)))),
          h('tbody', {}, ...r.findings.map((f) => h('tr', {}, h('td', {}, f.line), h('td', {}, f.rule), h('td', {}, f.severity), h('td', {}, f.title, h('br'), h('code', {}, f.snippet)), h('td', {}, f.qnx_fix))))));
    } catch (e) { out.replaceChildren(h('p', { class: 'err', role: 'alert' }, e.message)); }
    run.disabled = false;
  } }, 'Check');
  return h('section', { class: 'card wb', 'aria-label': 'Portability Doctor' },
    h('span', { class: 'kicker' }, '// Portability Doctor · QNX and real-time rules'), h('h2', {}, 'Is this code ready for QNX?'),
    ta, h('div', { class: 'row' }, kind, run), out);
}

export async function faultsView(api) {
  const r = await api('/api/deck/faults'), s = r.supervisor, ok = s.verdict === 'PASS';
  return h('section', { class: 'card wb', 'aria-label': 'Fault laboratory' },
    h('span', { class: 'kicker' }, '// Fault laboratory · deterministic faults, model-checked supervisor'),
    h('h2', {}, 'What breaks, and does the supervisor hold?'),
    h('p', { class: ok ? 'ok' : 'err', role: 'status' }, ok ? `PASS · ${s.steps_checked} steps checked, ${s.independent_implementations} independent implementations agree.` : `FAIL · ${s.violation}`),
    h('p', { class: 'muted small' }, s.scope || 'Counterexample: ' + JSON.stringify(s.counterexample)),
    h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'fault'), h('th', {}, 'what it does'))),
      h('tbody', {}, ...Object.entries(r.catalog).map(([k, v]) => h('tr', {}, h('td', {}, h('code', {}, k)), h('td', {}, v))))),
    h('p', { class: 'muted small' }, 'A model of the supervisor state machine, not the target. Faults are applied to a model configuration; replay them in the Flight Deck.'));
}
