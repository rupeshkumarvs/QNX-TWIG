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

// Voice agent: record, send to the server's speech-to-text, the same assistant as typing, and play the spoken reply.
export async function voiceView(api, speak) {
  const st = await api('/api/voice/status'), el = (...a) => h(...a);
  const out = h('div', { class: 'wb-out', 'aria-live': 'polite' }, h('p', { class: 'muted' }, 'Press Record, speak, press Stop. Nothing is stored; an approval still needs your explicit "confirm".'));
  const lang = h('select', { 'aria-label': 'Language', title: 'language hint; Auto lets the model detect it' }, h('option', { value: '' }, 'Auto-detect'),
    ...Object.entries(st.stt_languages).map(([c, n]) => h('option', { value: c }, `${n} (${c})`)));
  const eng = Object.entries(st.engines).map(([k, v]) => h('li', {}, h('b', {}, k), ` · ${v.role} · `, h('span', { class: v.available ? 'ok' : 'warn' }, v.available ? 'available' : `not installed — ${v.install}`)));
  const inst = Object.entries(st.installed);
  let rec = null, chunks = [], stream = null;
  const show = (r) => {
    const rows = [];
    if (r.blocked) rows.push(h('p', { class: 'warn', role: 'alert' }, `Blocked at ${r.stage || 'speech'}: ${r.blocked}`));
    if (r.heard) rows.push(h('p', {}, h('b', {}, 'Heard: '), r.heard.text || '(nothing recognised)', h('span', { class: 'muted small' }, `  · ${r.heard.engine}${r.heard.model ? ' / ' + r.heard.model : ''} · ${r.lang || r.heard.lang || '?'}${r.heard.seconds ? ' · ' + r.heard.seconds + ' s' : ''}`)));
    if (r.reply) rows.push(h('p', {}, h('b', {}, 'Assistant: '), r.reply.say, h('span', { class: 'muted small' }, `  · intent ${r.reply.intent}`)));
    if (r.note) rows.push(h('p', { class: 'muted small' }, r.note));
    if (r.speech) { const a = h('audio', { controls: true, src: `data:${r.speech.mime};base64,${r.speech.audio_b64}` }); rows.push(a, h('p', { class: 'muted small' }, `Spoken by ${r.speech.engine} · ${r.speech.voice} · ${r.speech.seconds} s to synthesise`)); a.play().catch(() => {}); }
    else if (r.reply && r.reply.say && speechSynthesis) { const u = new SpeechSynthesisUtterance(r.reply.say); u.lang = r.lang || 'en'; speechSynthesis.speak(u); rows.push(h('p', { class: 'muted small' }, 'No installed server voice for this language: spoken with the browser voice instead.')); }
    out.replaceChildren(...rows);
  };
  const turn = async (body) => { try { show(await api('/api/voice/turn', { method: 'POST', body: JSON.stringify({ ...body, lang: lang.value || undefined }) }).catch(async (e) => { throw e; })); } catch (e) { out.replaceChildren(h('p', { class: 'err', role: 'alert' }, e.message)); } };
  const btn = h('button', { type: 'button', 'aria-pressed': 'false', onclick: async () => {
    if (rec) { rec.stop(); return; }
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); } catch { out.replaceChildren(h('p', { class: 'err', role: 'alert' }, 'The microphone is blocked or unavailable. You can type below instead.')); return; }
    chunks = []; rec = new MediaRecorder(stream); rec.ondataavailable = (e) => chunks.push(e.data);
    rec.onstop = async () => { stream.getTracks().forEach((t) => t.stop()); btn.textContent = 'Record'; btn.setAttribute('aria-pressed', 'false'); const blob = new Blob(chunks, { type: rec.mimeType }); rec = null;
      out.replaceChildren(h('p', { class: 'muted' }, 'Listening to what you said…'));
      const b64 = await new Promise((res) => { const f = new FileReader(); f.onload = () => res(String(f.result).split(',')[1]); f.readAsDataURL(blob); }); await turn({ audio_b64: b64 }); };
    rec.start(); btn.textContent = 'Stop'; btn.setAttribute('aria-pressed', 'true'); out.replaceChildren(h('p', { class: 'muted' }, 'Recording… press Stop when done.'));
  } }, 'Record');
  const q = h('input', { placeholder: 'or type a sentence and hear the answer spoken', 'aria-label': 'Type instead' });
  const say = h('button', { type: 'button', class: 'ghost', onclick: () => q.value.trim() && turn({ text: q.value }) }, 'Send');
  const models = h('details', {}, h('summary', {}, `Models (${inst.length} installed) and how to add more`),
    h('ul', {}, ...(inst.length ? inst.map(([k, v]) => h('li', {}, h('code', {}, k), ` · ${v.kind} · ${v.engine} · ${v.repo} · licence ${v.license}`)) : [h('li', { class: 'muted' }, 'None yet.')])),
    h('p', { class: 'muted small' }, 'Models come from Hugging Face and are downloaded on the server, verified against the hub\'s SHA-256, never committed to git:'),
    h('pre', {}, 'twig voice models --lang hi\ntwig voice pull whisper-small-ct2\ntwig voice pull piper-hi_IN-pratham-medium'));
  return h('section', { class: 'card wb', 'aria-label': 'Voice agent' },
    h('span', { class: 'kicker' }, '// Voice agent · speech in, the same assistant, speech out'), h('h2', {}, 'Talk to the console.'),
    h('div', { class: 'row' }, btn, lang), h('div', { class: 'row' }, q, say), out,
    h('p', { class: 'muted small' }, `Speech recognition: ${Object.keys(st.stt_languages).length} languages (Whisper). Spoken replies: ${st.tts_languages.join(', ') || 'no voice installed yet'}. The assistant understands intents in English, Hindi and Tamil; other languages are transcribed and answered in English. Runs on this host, not on a QNX target.`),
    h('ul', { class: 'small' }, ...eng), models);
}
