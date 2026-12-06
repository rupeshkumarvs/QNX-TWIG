// TWIG Flight Deck: renders a replay document produced by the server (twig/deck.py).
// Every number shown comes from that document; the document says where it came from (provenance).
// Decorative motion (truck wheels, IPC particles) is labelled illustrative and never carries data.
import * as THREE from './three.module.min.js';
if (new URLSearchParams(location.search).get('embed') === '1') document.body.classList.add('embed');
import { token, toLogin, initContrast } from './session.js';
import { mountNav, mountHealth } from './shell.js';

const $ = (id) => document.getElementById(id);
const tok = token();
if (!tok) toLogin('/flightdeck');
const api = async (p) => { const r = await fetch(p, { headers: { Authorization: `Bearer ${tok}` } }); if (!r.ok) { if (r.status === 401) toLogin('/flightdeck'); throw new Error((await r.json().catch(() => ({}))).error || r.status); } return r.json(); };
const PROV = { 'qnx-qemu': 'QNX 8.0 IN QEMU (not hardware)', 'qnx-target': 'QNX TARGET DATA', 'linux-sim': 'LINUX-SIM (not QNX)', model: 'MODEL (simulation, not target)', unknown: 'UNKNOWN SOURCE' };
const css = (n) => { const v = getComputedStyle(document.documentElement).getPropertyValue(n).trim(); return parseInt(v.replace('#', ''), 16); };
let T = {};   // theme colours, read from app.css so the scene matches the console
const themeColours = () => { T = { ok: css('--ok'), warn: css('--warn'), bad: css('--qnx-purple'), coral: css('--qnx-coral'), ember: css('--qnx-ember'), s1: css('--s1'), s3: css('--s3'), grey: css('--qnx-grey-2'), line: css('--line-2'), bg: css('--bg') };
  COL = { critical: T.s1, advisory: T.bad, infra: T.grey, observed: T.s3 }; };
let COL = {};
const VIEWS = [['A', 'Physical'], ['B', 'Architecture'], ['C', 'CPU / sched'], ['D', 'IPC'], ['E', 'Safety / rollback']];
const SPEEDS = [0.25, 1, 4, 16];
const S = { doc: null, t: 0, tmax: 1, playing: false, speed: 1, view: 'A', flat: false, sel: null, compare: false, filter: '' };
let renderer, scene, camera, groups = {}, nodes = {}, edges = [], particles = [], labels = [], truck = {}, bars = {}, cpuRows = {}, glOK = true;
const cam = { th: 0.55, ph: 1.12, r: 11 };

// ---------------------------------------------------------------- data ---
const upTo = (arr, t) => arr.filter((x) => x.t_ms <= t);
function status(t) {
  const m = upTo(S.doc.markers, t), has = (k) => m.some((x) => x.kind === k);
  if (has('rollback_applied')) return ['SAFE CONFIGURATION RESTORED', 'ok'];
  if (has('rollback') || has('rollback_requested')) return ['ROLLBACK REQUESTED', 'warn'];
  if (has('deadline_miss')) return ['DEADLINE MISS', 'bad'];
  if (has('set')) return ['TREATMENT ACTIVE', 'warn'];
  return ['NOMINAL', 'ok'];
}
const ratio = (f) => (f.max_ns != null ? f.max_ns / (S.doc.budget[f.app]?.budget_ns || 1) : f.response_us != null ? f.response_us / f.deadline_us : 0);
const missMarks = () => S.doc.markers.filter((m) => m.kind === 'deadline_miss');

// ------------------------------------------------------------- 3D scene ---
function sprite(text, scale = 1.6, color = '#d7e2ef') {
  const c = document.createElement('canvas'); c.width = 512; c.height = 64; const g = c.getContext('2d');
  g.font = '600 26px system-ui'; g.fillStyle = color; g.textAlign = 'center'; g.fillText(text.slice(0, 44), 256, 40);
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: new THREE.CanvasTexture(c), transparent: true, depthTest: false }));
  s.scale.set(scale * 4, scale * 0.5, 1); return s;
}
const box = (w, h, d, col, x = 0, y = 0, z = 0) => { const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), new THREE.MeshStandardMaterial({ color: col, roughness: .55, metalness: .3 })); m.position.set(x, y, z); m.castShadow = true; m.receiveShadow = true; return m; };

function initGL() {
  try { renderer = new THREE.WebGLRenderer({ canvas: $('gl'), antialias: true }); } catch { glOK = false; return; }
  renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.toneMappingExposure = 1.05;
  renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  scene = new THREE.Scene(); scene.background = new THREE.Color(T.bg); scene.fog = new THREE.Fog(T.bg, 30, 70);
  camera = new THREE.PerspectiveCamera(50, 1, .1, 200);
  scene.environment = skyEnvironment();
  scene.add(new THREE.HemisphereLight(0xbfd8ff, 0x1a1512, .35)); const d = new THREE.DirectionalLight(0xfff1e0, 2.4); d.position.set(9, 13, 7);
  d.castShadow = true; d.shadow.mapSize.set(2048, 2048); Object.assign(d.shadow.camera, { left: -14, right: 14, top: 10, bottom: -10, near: 1, far: 40 }); d.shadow.bias = -.0004; d.shadow.normalBias = .03; scene.add(d);
  const rim = new THREE.DirectionalLight(0xff6a4a, .9); rim.position.set(-8, 5, -9); scene.add(rim);   // coral rim light, the console's accent
  const grid = new THREE.GridHelper(80, 80, T.line, 0x15181a); grid.material.transparent = true; grid.material.opacity = .45; scene.add(grid);
  for (const k of 'ABCDE') { groups[k] = new THREE.Group(); scene.add(groups[k]); }
  buildTruck(); const cv = $('gl');
  let drag = null;
  cv.addEventListener('pointerdown', (e) => { drag = { x: e.clientX, y: e.clientY, moved: false }; cv.setPointerCapture(e.pointerId); });
  cv.addEventListener('pointermove', (e) => { if (!drag) return; const dx = e.clientX - drag.x, dy = e.clientY - drag.y; if (Math.abs(dx) + Math.abs(dy) > 2) drag.moved = true; cam.th -= dx * .007; cam.ph = Math.min(1.5, Math.max(.2, cam.ph - dy * .007)); drag.x = e.clientX; drag.y = e.clientY; });
  cv.addEventListener('pointerup', (e) => { if (drag && !drag.moved) pick(e); drag = null; });
  cv.addEventListener('wheel', (e) => { e.preventDefault(); cam.r = Math.min(45, Math.max(5, cam.r * (1 + Math.sign(e.deltaY) * .08))); }, { passive: false });
}
// A procedural environment map (dusk sky, warm horizon, dark ground) so metal and glass have something to reflect.
function skyEnvironment() {
  const c = document.createElement('canvas'); c.width = 512; c.height = 256; const g = c.getContext('2d');
  const gr = g.createLinearGradient(0, 0, 0, 256); gr.addColorStop(0, '#1b2a44'); gr.addColorStop(.42, '#8a8f9c'); gr.addColorStop(.5, '#ffb48a'); gr.addColorStop(.52, '#2a2420'); gr.addColorStop(1, '#0c0d0e');
  g.fillStyle = gr; g.fillRect(0, 0, 512, 256); g.fillStyle = '#fff6ea'; g.fillRect(90, 40, 60, 14); g.fillRect(330, 52, 90, 10);   // soft-box reflections
  const tex = new THREE.CanvasTexture(c); tex.mapping = THREE.EquirectangularReflectionMapping; tex.colorSpace = THREE.SRGBColorSpace;
  const pm = new THREE.PMREMGenerator(renderer), env = pm.fromEquirectangular(tex).texture; tex.dispose(); pm.dispose(); return env;
}
function noiseTexture(w, h, base, spread) {
  const c = document.createElement('canvas'); c.width = w; c.height = h; const g = c.getContext('2d'), im = g.createImageData(w, h);
  for (let i = 0; i < im.data.length; i += 4) { const v = base + (Math.random() - .5) * spread; im.data[i] = v; im.data[i + 1] = v; im.data[i + 2] = v + 2; im.data[i + 3] = 255; }
  g.putImageData(im, 0, 0); const t = new THREE.CanvasTexture(c); t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(24, 2); t.colorSpace = THREE.SRGBColorSpace; return t;
}
const shade = (m) => { m.castShadow = true; m.receiveShadow = true; return m; };
function buildTruck() {
  const g = groups.A; truck.wheels = []; truck.sensors = {}; truck.dash = [];
  const paint = new THREE.MeshPhysicalMaterial({ color: T.s1, metalness: .55, roughness: .32, clearcoat: 1, clearcoatRoughness: .06, envMapIntensity: 1.2 });
  const dark = new THREE.MeshStandardMaterial({ color: 0x0d0f10, roughness: .75, metalness: .2 });
  const glass = new THREE.MeshPhysicalMaterial({ side: THREE.DoubleSide, color: 0x06090d, metalness: .9, roughness: .04, clearcoat: 1, envMapIntensity: 1.6 });
  const chrome = new THREE.MeshStandardMaterial({ color: 0xcfd3d8, metalness: 1, roughness: .18 });
  // body: side profile extruded across the width, bevelled edges so light rolls off them
  const sp = new THREE.Shape(); [[-2.7, .5], [-2.7, 1.55], [-.35, 1.55], [-.2, 2.0], [.15, 2.55], [1.45, 2.58], [2.05, 1.72], [2.75, 1.55], [2.9, 1.35], [2.9, .5]].forEach(([x, y], i) => (i ? sp.lineTo(x, y) : sp.moveTo(x, y)));
  const bg = new THREE.ExtrudeGeometry(sp, { depth: 1.8, bevelEnabled: true, bevelSize: .1, bevelThickness: .1, bevelSegments: 4, curveSegments: 8 }); bg.translate(0, 0, -.9);
  const body = shade(new THREE.Mesh(bg, paint)); truck.body = body; g.add(body);
  // glass: side windows and a raked windscreen
  const win = new THREE.Shape(); [[-.05, 1.78], [.25, 2.45], [1.4, 2.47], [1.85, 1.78]].forEach(([x, y], i) => (i ? win.lineTo(x, y) : win.moveTo(x, y)));
  for (const z of [1.012, -1.012]) { const m = new THREE.Mesh(new THREE.ShapeGeometry(win), glass); m.position.z = z; g.add(m); }
  const ws = new THREE.Mesh(new THREE.PlaneGeometry(1.7, 1.08), glass); ws.rotation.order = 'ZYX'; ws.rotation.set(0, Math.PI / 2, .61); ws.position.set(1.8, 2.16, 0); g.add(ws);
  // bed liner, grille, bumpers, lights
  g.add(shade(new THREE.Mesh(new THREE.BoxGeometry(2.3, .04, 1.62), dark)).translateX(-1.55).translateY(1.66));
  g.add(shade(new THREE.Mesh(new THREE.BoxGeometry(.06, .34, 1.4), dark)).translateX(2.98).translateY(1.0));
  for (const x of [3.0, -2.82]) g.add(shade(new THREE.Mesh(new THREE.BoxGeometry(.28, .3, 2.1), dark)).translateX(x).translateY(.62));
  const lamp = (x, z, col, em) => { const m = new THREE.Mesh(new THREE.BoxGeometry(.06, .16, .46), new THREE.MeshStandardMaterial({ color: col, emissive: em, emissiveIntensity: 2.2, roughness: .2 })); m.position.set(x, 1.22, z); g.add(m); };
  lamp(2.99, .66, 0xfff4e0, 0xfff0d0); lamp(2.99, -.66, 0xfff4e0, 0xfff0d0); lamp(-2.8, .7, 0xff2a20, 0xff1208); lamp(-2.8, -.7, 0xff2a20, 0xff1208);
  for (const z of [1.2, -1.2]) { const m = shade(new THREE.Mesh(new THREE.BoxGeometry(.12, .2, .28), paint)); m.position.set(1.7, 2.0, z); g.add(m); }
  // wheels: tyre, rim, spokes, hub, brake disc; a dark arch behind each
  for (const [x, z] of [[1.75, 1.0], [1.75, -1.0], [-1.6, 1.0], [-1.6, -1.0]]) {
    const w = new THREE.Group(); w.position.set(x, .62, z);
    const tyre = shade(new THREE.Mesh(new THREE.CylinderGeometry(.62, .62, .46, 36), new THREE.MeshStandardMaterial({ color: 0x0b0b0c, roughness: .92 }))); tyre.rotation.x = Math.PI / 2; w.add(tyre);
    const rimM = new THREE.Mesh(new THREE.CylinderGeometry(.4, .4, .48, 28), chrome); rimM.rotation.x = Math.PI / 2; w.add(rimM);
    for (let i = 0; i < 5; i++) { const sk = new THREE.Mesh(new THREE.BoxGeometry(.08, .78, .06), dark); sk.rotation.z = (i / 5) * Math.PI; sk.position.z = z > 0 ? .25 : -.25; w.add(sk); }
    const hub = new THREE.Mesh(new THREE.CylinderGeometry(.09, .09, .52, 16), dark); hub.rotation.x = Math.PI / 2; w.add(hub);
    g.add(w); truck.wheels.push(w);
    const arch = new THREE.Mesh(new THREE.CylinderGeometry(.74, .74, .1, 32), dark); arch.rotation.x = Math.PI / 2; arch.position.set(x, .72, z > 0 ? 0.93 : -.93); g.add(arch);
  }
  // sensor suite: spinning lidar on a roof mast, forward camera, front radar, IMU. The glowing dot is the status light.
  const led = (col) => new THREE.MeshStandardMaterial({ color: col, emissive: col, emissiveIntensity: 2.5 });
  const mast = new THREE.Mesh(new THREE.CylinderGeometry(.05, .05, .35, 12), chrome); mast.position.set(.8, 2.8, 0); g.add(mast);
  truck.lidar = shade(new THREE.Mesh(new THREE.CylinderGeometry(.2, .22, .2, 28), dark)); truck.lidar.position.set(.8, 3.05, 0); g.add(truck.lidar);
  const ring = new THREE.Mesh(new THREE.TorusGeometry(.215, .02, 8, 36), led(T.coral)); ring.rotation.x = Math.PI / 2; ring.position.set(.8, 3.05, 0); g.add(ring);
  const camBox = shade(new THREE.Mesh(new THREE.BoxGeometry(.22, .14, .4), dark)); camBox.position.set(1.9, 2.5, 0); g.add(camBox);
  const rad = shade(new THREE.Mesh(new THREE.BoxGeometry(.06, .16, .7), dark)); rad.position.set(3.05, .78, 0); g.add(rad);
  for (const [n, p] of [['camera', [2.02, 2.5, 0]], ['radar', [3.1, .78, 0]], ['imu', [-1.2, 1.7, 0]]]) {
    const sdot = new THREE.Mesh(new THREE.SphereGeometry(.07, 16, 12), led(T.ok)); sdot.position.set(...p); g.add(sdot); truck.sensors[n] = sdot;
    const l = sprite(n, .6); l.position.set(p[0], p[1] + .55, p[2]); g.add(l);
  }
  // road: asphalt with grain, kerbs, worn lane markings that scroll under the wheels
  const road = new THREE.Mesh(new THREE.PlaneGeometry(90, 6.4), new THREE.MeshStandardMaterial({ map: noiseTexture(256, 64, 34, 22), roughness: .88, metalness: .05, envMapIntensity: .35 }));
  road.rotation.x = -Math.PI / 2; road.receiveShadow = true; g.add(road);
  for (const z of [3.35, -3.35]) g.add(shade(new THREE.Mesh(new THREE.BoxGeometry(90, .14, .3), new THREE.MeshStandardMaterial({ color: 0x3a3b3c, roughness: .9 }))).translateY(.07).translateZ(z));
  for (const z of [2.7, -2.7]) { const e = new THREE.Mesh(new THREE.PlaneGeometry(90, .12), new THREE.MeshStandardMaterial({ color: 0xe8e2d6, roughness: .7 })); e.rotation.x = -Math.PI / 2; e.position.set(0, .012, z); g.add(e); }
  for (let i = 0; i < 12; i++) { const d = new THREE.Mesh(new THREE.PlaneGeometry(2.2, .16), new THREE.MeshStandardMaterial({ color: 0xf3ecdc, roughness: .6 })); d.rotation.x = -Math.PI / 2; d.position.set(i * 7.5 - 45, .014, 0); g.add(d); truck.dash.push(d); }
  truck.title = null;
}
function setTitle(text) {
  if (!groups.A) return; if (truck.title) groups.A.remove(truck.title);
  truck.title = sprite(text, 1.1, '#9aa3ad'); truck.title.position.set(0, 4.2, 0); groups.A.add(truck.title);
}
function layout(procs) {
  const crit = procs.filter((p) => p.role !== 'advisory'), adv = procs.filter((p) => p.role === 'advisory');
  const pos = {}; crit.forEach((p, i) => { const a = (i / Math.max(1, crit.length)) * Math.PI * 2; const r = 3 + Math.min(5, crit.length * .35); pos[p.name] = new THREE.Vector3(Math.cos(a) * r, 1 + (i % 3) * .5, Math.sin(a) * r); });
  adv.forEach((p, i) => { pos[p.name] = new THREE.Vector3(13 + i * 2, 1.2, 0); });
  return pos;
}
function buildArch() {
  for (const k of 'BCD') groups[k].clear(); nodes = {}; edges = []; particles = []; if (!scene) return;
  const procs = S.doc.architecture.processes, pos = layout(procs), deg = {};
  for (const e of S.doc.architecture.edges) { deg[e.from] = (deg[e.from] || 0) + (e.n || 1); deg[e.to] = (deg[e.to] || 0) + (e.n || 1); }
  const top = new Set(Object.keys(deg).sort((a, b) => deg[b] - deg[a]).slice(0, 14));
  setTitle(S.doc.architecture.name ? `${S.doc.architecture.name} (virtual)` : `illustrative plant · ${Object.keys(S.doc.budget || {}).join(', ') || 'observed system'}`);
  for (const p of procs) {
    const m = box(1.5, .8, 1.1, COL[p.role] || COL.observed, pos[p.name].x, pos[p.name].y, pos[p.name].z); m.userData = { kind: 'process', p };
    const l = sprite(p.label || p.name, 1.2); l.position.copy(pos[p.name]).add(new THREE.Vector3(0, 1, 0)); l.visible = procs.length <= 14 || top.has(p.name);
    groups.B.add(m, l); m.userData.label = l; nodes[p.name] = m;
  }
  if (procs.some((p) => p.role === 'advisory')) { const w = box(.08, 3, 9, T.bad, 11.5, 1.5, 0); w.material.transparent = true; w.material.opacity = .35; groups.B.add(w); const l = sprite('trust boundary', 1.2, '#b79cff'); l.position.set(11.5, 3.4, 0); groups.B.add(l); }
  const E = S.doc.architecture.edges.filter((e) => nodes[e.from] && nodes[e.to]).sort((a, b) => (b.max_us || 0) - (a.max_us || 0)).slice(0, 60);
  for (const e of E) {
    const a = pos[e.from], b = pos[e.to], slow = e.budget_us ? (e.max_us || 0) > e.budget_us : false;
    const ln = new THREE.Line(new THREE.BufferGeometry().setFromPoints([a, b]), new THREE.LineBasicMaterial({ color: slow ? T.bad : T.s1 })); ln.userData = { kind: 'edge', e };
    groups.D.add(ln); edges.push({ e, ln, a, b });
    const n = Math.min(4, 1 + Math.floor(Math.log10((e.n || 1) + 1) * 1.5));
    for (let i = 0; i < n; i++) { const pt = new THREE.Mesh(new THREE.SphereGeometry(.1), new THREE.MeshBasicMaterial({ color: slow ? T.bad : T.ember })); groups.D.add(pt); particles.push({ pt, a, b, o: i / n, s: .25 + .1 * i }); }
  }
  // C: CPU slabs (model docs carry a per-thread trace; evidence docs carry per-app window data)
  const ncpu = Math.max(1, ...((S.doc.threads || []).map((x) => (x.cpu ?? 0) + 1)), (S.doc.lanes?.cpus || []).length, 1);
  cpuRows = {};
  for (let c = 0; c < ncpu; c++) { const s = box(7, .2, 2, 0x1d2a3a, c * 8 - (ncpu - 1) * 4, 0.1, 0); groups.C.add(s); const l = sprite(`CPU ${c}`, 1.2); l.position.set(c * 8 - (ncpu - 1) * 4, 2.2, 1.6); groups.C.add(l); }
  bars = {}; const apps = Object.keys(S.doc.budget || {}); apps.forEach((a, i) => { const b = box(1, 1, 1, T.s3, i * 2.5 - apps.length * 1.25, .5, -5); groups.C.add(b); bars[a] = b; const l = sprite(a, 1); l.position.set(b.position.x, 3.5, -5); groups.C.add(l); });
  // E: guardrail gauges
  groups.E.clear(); bars.E = {};
  for (const [i, [k, c]] of [['budget', T.grey], ['measured', T.s3]].entries()) { const b = box(1.2, 1, 1.2, c, -2 + i * 3, .5, 0); groups.E.add(b); bars.E[k] = b; const l = sprite(k, 1.1); l.position.set(-2 + i * 3, 4.6, 0); groups.E.add(l); }
  bars.E.cfg = box(2, .4, 2, T.ok, 0, .2, 5); groups.E.add(bars.E.cfg); bars.E.cfgL = sprite('config', 1.3); bars.E.cfgL.position.set(0, 1.4, 5); groups.E.add(bars.E.cfgL);
}
function pick(e) {
  const r = $('gl').getBoundingClientRect(), v = new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
  const rc = new THREE.Raycaster(); rc.setFromCamera(v, camera); rc.params.Line.threshold = .3;
  const hit = rc.intersectObjects([...Object.values(nodes), ...edges.map((x) => x.ln)], false)[0];
  if (hit) select(hit.object.userData);
}
function frame(dt) {
  const t = S.t, st = status(t);
  for (const k of 'ABCDE') groups[k].visible = k === S.view || (k === 'D' && S.view === 'B');
  const [txt, cls] = st; truck.body?.material.color.setHex(cls === 'bad' ? T.bad : cls === 'warn' ? T.warn : T.s1);
  const sp = cls === 'ok' ? 1 : cls === 'warn' ? .4 : .1;
  truck.wheels?.forEach((w) => { w.rotation.z -= dt * 10 * sp; }); if (truck.lidar) truck.lidar.rotation.y += dt * 9;
  truck.dash?.forEach((d) => { d.position.x -= dt * 6 * sp; if (d.position.x < -45) d.position.x += 90; });
  const f = [...S.doc.frames].filter((x) => x.t_ms <= t), last = {}; f.forEach((x) => (last[x.app] = x));
  for (const [a, b] of Object.entries(bars)) { if (a === 'E') continue; const r = last[a] ? ratio(last[a]) : 0; b.scale.y = Math.max(.05, r * 3); b.position.y = b.scale.y / 2; b.material.color.setHex(r > 1 ? T.bad : T.s3); }
  const E = bars.E; if (E) { const worst = Object.values(last).sort((x, y) => ratio(y) - ratio(x))[0], r = worst ? ratio(worst) : 0; E.budget.scale.y = 3; E.budget.position.y = 1.5; E.measured.scale.y = Math.max(.05, r * 3); E.measured.position.y = E.measured.scale.y / 2; E.measured.material.color.setHex(r > 1 ? T.bad : T.s3); E.cfg.material.color.setHex(cls === 'ok' ? T.ok : cls === 'warn' ? T.warn : T.bad); }
  cpuThreads(t);
  for (const p of particles) { const u = (p.o + performance.now() / 1000 * p.s) % 1; p.pt.position.lerpVectors(p.a, p.b, u); }
  const sel = S.sel?.p?.name; for (const [n, m] of Object.entries(nodes)) m.material.emissive.setHex(n === sel ? 0x444444 : 0);
  const lg = { A: 'Wheels/road motion is illustrative (not telemetry). Truck colour = TWIG guardrail state from the ledger/markers.', B: 'Blue = critical · purple = advisory (untrusted) · teal = observed from the trace · purple wall = trust boundary.',
    C: S.doc.lanes?.available ? `Kernel-trace lanes: the thread RUNNING on each CPU at the playhead (trace covers ±${S.doc.lanes.window_ms} ms around each miss; READY/blocked states are not shown). Columns: window max ÷ budget (ledger).` : S.doc.threads ? 'MODEL thread trace: cubes on CPU slabs are RUNNING threads at the playhead.' : 'Columns: last window max ÷ budget per app (ledger). Purple > 1.', D: 'Particle rate ∝ log(real transaction count). Purple = reply latency over budget.',
    E: 'Budget vs last measured window; platform colour shows guardrail state.' };
  $('legend').textContent = lg[S.view]; const b = $('banner'); b.textContent = txt; b.className = 'banner ' + cls;
  const w = $('stage').clientWidth, h = $('stage').clientHeight; if (renderer.domElement.width !== w * devicePixelRatio) { renderer.setPixelRatio(devicePixelRatio); renderer.setSize(w, h, false); camera.aspect = w / h; camera.updateProjectionMatrix(); }
  const tgt = S.view === 'A' ? new THREE.Vector3(0, 1.5, 0) : S.view === 'E' ? new THREE.Vector3(0, 1.5, 2) : S.view === 'C' ? new THREE.Vector3(0, 1, -2) : new THREE.Vector3(5, 1, 0);
  camera.position.set(tgt.x + cam.r * Math.sin(cam.ph) * Math.cos(cam.th), tgt.y + cam.r * Math.cos(cam.ph), tgt.z + cam.r * Math.sin(cam.ph) * Math.sin(cam.th)); camera.lookAt(tgt);
  renderer.render(scene, camera);
}
function cpuThreads(t) {
  groups.C.children.filter((c) => c.userData.th).forEach((c) => groups.C.remove(c));
  if (S.doc.lanes?.available) {
    const L = S.doc.lanes, n = Math.max(1, L.cpus.length);
    for (const c of L.cpus) { const sg = L.segments.find((x) => x.cpu === c && x.t0 <= t && t <= x.t1); if (!sg) continue;
      const x = L.cpus.indexOf(c) * 8 - (n - 1) * 4, m = box(1.4, .6 + (sg.prio || 0) / 100, 1.1, sg.prio >= 100 ? T.ember : T.ok, x, .5, 0); m.userData = { th: true, kind: 'thread', n: sg.name, e: sg }; groups.C.add(m);
      const l = sprite(`${sg.name} p${sg.prio}`, .9); l.position.set(x, 1.7, 0); l.userData = { th: true }; groups.C.add(l); }
    return;
  }
  if (!S.doc.threads) return; const cur = {}; for (const e of S.doc.threads) { if (e.t_us / 1000 > t) break; cur[e.thread] = e; }
  const ncpu = Math.max(1, ...S.doc.threads.map((x) => (x.cpu ?? 0) + 1)); let ready = 0, blocked = 0;
  for (const [n, e] of Object.entries(cur)) {
    let x, z; if (e.state === 'RUNNING') { x = (e.cpu ?? 0) * 8 - (ncpu - 1) * 4; z = 0; } else if (e.state === 'READY') { x = -6 + ready++ * 1.4; z = 3.5; } else if (e.state === 'REPLY') { x = -6 + blocked++ * 1.4; z = 5.5; } else continue;
    const m = box(1.1, .6 + e.prio / 100, .9, e.state === 'RUNNING' ? T.ok : e.state === 'READY' ? T.warn : T.ember, x, .5, z); m.userData = { th: true, kind: 'thread', n, e }; groups.C.add(m);
    const l = sprite(`${n} p${e.prio}`, .9); l.position.set(x, 1.6, z); l.userData = { th: true }; groups.C.add(l);
  }
}

// ----------------------------------------------------------- 2D fallback ---
function flat() {
  const c = $('flat'), w = c.width = c.clientWidth, h = c.height = c.clientHeight, g = c.getContext('2d'); g.fillStyle = '#0d0f10'; g.fillRect(0, 0, w, h);
  const P = S.doc.architecture.processes, pos = {}; P.forEach((p, i) => { const a = (i / P.length) * 6.283; pos[p.name] = [w / 2 + Math.cos(a) * w * .33, h / 2 + Math.sin(a) * h * .36]; });
  for (const e of S.doc.architecture.edges) { if (!pos[e.from] || !pos[e.to]) continue; g.strokeStyle = e.budget_us && (e.max_us || 0) > e.budget_us ? '#8c62ff' : '#4a5a6a'; g.beginPath(); g.moveTo(...pos[e.from]); g.lineTo(...pos[e.to]); g.stroke(); }
  g.font = '12px system-ui'; for (const p of P) { const [x, y] = pos[p.name]; g.fillStyle = '#' + (COL[p.role] || COL.observed).toString(16).padStart(6, '0'); g.fillRect(x - 6, y - 6, 12, 12); g.fillStyle = '#d7e2ef'; g.fillText(p.name, x + 9, y + 4); }
  $('banner').textContent = status(S.t)[0]; $('banner').className = 'banner ' + status(S.t)[1];
}

// ------------------------------------------------- detail, chain, timeline ---
function select(u) {
  S.sel = u; if (u.p && nodes[u.p.name]?.userData.label) nodes[u.p.name].userData.label.visible = true; const d = $('detail'); d.textContent = '';
  const pre = document.createElement('pre'); pre.textContent = JSON.stringify(u.p || u.e || u.m || u, null, 2); d.append(pre);
  if (u.p) { const rel = S.doc.architecture.edges.filter((e) => e.from === u.p.name || e.to === u.p.name); const p2 = document.createElement('pre'); p2.textContent = rel.map((e) => `${e.from} → ${e.to}` + (e.max_us != null ? `  max ${e.max_us} us n=${e.n}` : e.budget_us ? `  budget ${e.budget_us} us` : '')).join('\n') || 'no IPC edges'; d.append(p2); }
}
function chain(m) {
  const ol = $('chain'); ol.textContent = ''; const add = (txt, ref) => { const li = document.createElement('li'); li.textContent = txt; if (ref) { const s = document.createElement('div'); s.className = 'ref'; s.textContent = ref; li.append(s); } ol.append(li); };
  const D = S.doc, idx = missMarks().indexOf(m), w = D.why?.misses?.[idx];
  add(`Deadline miss: ${m.app} at ${m.t_ms} ms ${JSON.stringify(m.detail)}`, m.ref);
  const iv = D.investigation?.misses?.[idx];
  if (iv) { add(`Investigator verdict: ${iv.verdict}${iv.primary ? ' · ' + iv.primary : ''}`, `${D.investigation.analysis_version} · deterministic, no language model`);
    for (const c of iv.causes) { add(`${c.kind} (${Math.round(c.share * 100)} % of the excess): ${c.text}`, (c.evidence || []).join(' · ')); if (c.config_hint) add(`Configuration question: ${c.config_hint}`, ''); }
    if (iv.reason) add(`INCONCLUSIVE: ${iv.reason}`, ''); }
  else if (w) { const c = w.cause || {}; add(`Kernel trace: ${c.kind || c.summary || JSON.stringify(c).slice(0, 160)}`, `${D.why.file} miss #${idx + 1} (cycle ${w.cyc})`); for (const o of (w.others || []).slice(0, 2)) add(`${o.name} (prio ${o.prio}) ran ${(o.ran_ns / 1e6).toFixed(2)} ms while the loop was READY`, `${D.why.file}`); }
  if (!iv && !w && D.provenance !== 'model') add('No kernel-trace explanation attached for this miss: INCONCLUSIVE (no evidence, no guess).', '');
  const slow = D.architecture.edges.filter((e) => e.max_us != null).sort((a, b) => b.max_us - a.max_us)[0]; if (slow) add(`Slowest IPC path in trace: ${slow.from} → ${slow.to}, max ${slow.max_us} us over ${slow.n} transactions`, D.ipc?.trace_file);
  if (D.audit) for (const f of D.audit.findings) add(`Model audit: ${f.rule} ${f.thread || ''}`, 'schedmodel (not target)');
  const rb = D.markers.find((x) => x.t_ms >= m.t_ms && (x.kind === 'rollback' || x.kind === 'rollback_requested')); if (rb) add(`TWIG rollback: ${JSON.stringify(rb.detail).slice(0, 140)}`, rb.ref || 'model');
  const ap = D.markers.find((x) => x.t_ms >= m.t_ms && x.kind === 'rollback_applied'); if (ap) add(`Rollback applied: ${JSON.stringify(ap.detail).slice(0, 140)}`, ap.ref || 'model');
  if (D.ledger) add(`Ledger hash chain ${D.ledger.ok ? 'verified' : 'FAILED'} (${D.ledger.events} events)`, `head ${String(D.ledger.head).slice(0, 16)}…`);
}
function timeline() {
  const c = $('tl'), w = c.width = c.clientWidth * devicePixelRatio, h = c.height = 70 * devicePixelRatio, g = c.getContext('2d'); g.scale(devicePixelRatio, devicePixelRatio);
  const W = c.clientWidth, X = (t) => (t / S.tmax) * W; g.fillStyle = '#0d0f10'; g.fillRect(0, 0, W, 70);
  for (const f of S.doc.frames) { const r = Math.min(1.6, ratio(f)); g.fillStyle = r > 1 || f.misses ? '#8c62ff' : '#6fb2ff'; g.fillRect(X(f.t_ms), 62 - r * 34, 3, r * 34); }
  const col = { deadline_miss: '#8c62ff', rollback: '#f3b13c', rollback_requested: '#f3b13c', rollback_applied: '#ff8a6b', set: '#f4ebe1' };
  for (const m of S.doc.markers) { if (!col[m.kind]) continue; g.strokeStyle = col[m.kind]; g.beginPath(); g.moveTo(X(m.t_ms), 4); g.lineTo(X(m.t_ms), 66); g.stroke(); }
  g.strokeStyle = '#fff'; g.lineWidth = 2; g.beginPath(); g.moveTo(X(S.t), 0); g.lineTo(X(S.t), 70); g.stroke(); g.lineWidth = 1;
  if (S.compare) { const ap = S.doc.markers.find((m) => m.kind === 'rollback_applied'); if (ap) { g.fillStyle = '#ffffff12'; g.fillRect(X(ap.t_ms), 0, W - X(ap.t_ms), 70); } }
  $('clock').textContent = `${S.t.toFixed(1)} / ${S.tmax.toFixed(1)} ms`;
}
function compare() {
  const ap = S.doc.markers.find((m) => m.kind === 'rollback_applied'); const d = $('detail'); d.textContent = '';
  if (!ap) { d.textContent = 'No rollback_applied marker in this replay: nothing to compare.'; return; }
  const k = (fs) => ({ windows: fs.length, misses: fs.reduce((s, x) => s + (x.misses || 0), 0), worst_ratio: +Math.max(0, ...fs.map(ratio)).toFixed(2) });
  const pre = document.createElement('pre'); pre.textContent = JSON.stringify({ before_rollback: k(S.doc.frames.filter((f) => f.t_ms <= ap.t_ms)), after_rollback: k(S.doc.frames.filter((f) => f.t_ms > ap.t_ms)) }, null, 2); d.append(pre);
}

// ---------------------------------------------------------------- control ---
const seek = (t) => { S.t = Math.min(S.tmax, Math.max(0, t)); document.body.dataset.t = S.t.toFixed(1); };
function jump(kinds, dir) {
  const ms = S.doc.markers.filter((m) => kinds.includes(m.kind)).sort((a, b) => a.t_ms - b.t_ms);
  const m = dir > 0 ? ms.find((x) => x.t_ms > S.t + .01) : [...ms].reverse().find((x) => x.t_ms < S.t - .01); if (!m) return;
  seek(m.t_ms); if (m.kind === 'deadline_miss') chain(m);
}
async function load(id) {
  S.doc = await api('/api/deck/replay?source=' + encodeURIComponent(id)); const d = S.doc;
  S.tmax = Math.max(1, ...d.frames.map((f) => f.t_ms), ...d.markers.map((m) => m.t_ms)) * 1.02; seek(0); S.sel = null;
  const p = $('prov'); p.textContent = PROV[d.provenance] || d.provenance; p.className = 'prov ' + d.provenance; p.title = d.disclaimer || d.source;
  $('ledger').textContent = d.ledger ? `ledger ${d.ledger.ok ? '✓ chain verified' : '✗ CHAIN BROKEN'} · ${d.ledger.events} events` : 'no ledger (model)';
  document.body.dataset.provenance = d.provenance; document.body.dataset.frames = d.frames.length; document.body.dataset.misses = missMarks().length;
  runInfo(); if (glOK) buildArch(); $('chain').innerHTML = '<li class="muted">Select a deadline miss (“miss ▶”).</li>';
}
function runInfo() {
  const m = S.doc.manifest, d = $('detail'); d.textContent = ''; if (!m) { d.textContent = S.doc.disclaimer || 'Click a process, thread or marker.'; return; }
  const pre = document.createElement('pre'); pre.textContent = [`run ${m.run_id}`, `class ${m.provenance_class} · QNX ${m.target.qnx_release || '?'} ${m.target.arch || ''} · ${m.target.execution}`, `commit ${(m.source.commit || '').slice(0, 10) || 'n/a'}${m.source.dirty_files ? ' (dirty)' : ''}`, `compiler ${m.toolchain.compiler || 'n/a'}`, ...m.limitations.map((x) => `! ${x}`)].join('\n'); d.append(pre);
}
function tick(now) {
  const dt = Math.min(.1, (now - (tick.l || now)) / 1000); tick.l = now;
  if (S.playing) { seek(S.t + dt * 1000 * S.speed * (S.tmax / 10000)); if (S.t >= S.tmax) { S.playing = false; $('play').textContent = 'Play'; } }
  if (S.doc) { timeline(); S.flat || !glOK ? flat() : frame(dt); }
  requestAnimationFrame(tick);
}
function wire() {
  $('views').addEventListener('click', (e) => { const b = e.target.closest('button[data-v]'); if (!b) return; S.view = b.dataset.v; document.body.dataset.view = S.view; for (const x of $('views').querySelectorAll('button[data-v]')) x.setAttribute('aria-pressed', x === b); });
  $('mode2d').onclick = (e) => { S.flat = !S.flat; e.currentTarget.setAttribute('aria-pressed', S.flat); $('gl').hidden = S.flat || !glOK; $('flat').hidden = !(S.flat || !glOK); };
  $('play').onclick = () => { S.playing = !S.playing; if (S.playing && S.t >= S.tmax) seek(0); $('play').textContent = S.playing ? 'Pause' : 'Play'; };
  $('speed').onchange = (e) => (S.speed = +e.target.value); $('back').onclick = () => seek(S.t - S.tmax / 200); $('fwd').onclick = () => seek(S.t + S.tmax / 200);
  $('pmiss').onclick = () => jump(['deadline_miss'], -1); $('nmiss').onclick = () => jump(['deadline_miss'], 1); $('nroll').onclick = () => jump(['rollback', 'rollback_requested', 'rollback_applied'], 1);
  $('whatif').onclick = async () => {
    const d = $('detail'); d.textContent = ''; const src = $('source').value;
    if (!src.startsWith('ev:')) { d.textContent = 'What-if needs a target run (ev:) with a measured preemption; model sources are already model.'; return; }
    const idx = Math.max(0, missMarks().findIndex((m) => m.t_ms >= S.t - .01)); d.textContent = 'running the model…';
    try { const r = await api(`/api/deck/whatif?source=${encodeURIComponent(src)}&miss=${idx}`); d.textContent = '';
      const h = document.createElement('p'); h.textContent = `${r.verdict} · ${r.status}`; h.className = r.verdict === 'PROPOSAL' ? 'ok' : 'warn'; d.append(h);
      const pre = document.createElement('pre'); pre.textContent = JSON.stringify(r.options ? { observed_cycle_us: r.observed_cycle_us, model_response_us: r.model_response_us, options: r.options, recommended: r.recommended, note: r.note } : r, null, 2); d.append(pre);
    } catch (e) { d.textContent = String(e.message || e); } };
  $('dossier').onclick = async () => {
    const src = $('source').value, f = $('fmt').value; if (!src.startsWith('ev:')) { $('detail').textContent = 'Export needs a recorded run (ev:).'; return; }
    const ext = { text: 'txt', json: 'json', md: 'md', html: 'html', sarif: 'sarif', junit: 'xml' }[f] || 'txt';
    try { const r = await api(`/api/deck/explain?source=${encodeURIComponent(src)}&format=${f}`); const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([r.body], { type: 'text/plain' })); a.download = `twig-explain.${ext}`; a.click(); URL.revokeObjectURL(a.href); } catch (e) { $('detail').textContent = String(e.message || e); } };
  $('cmp').onclick = (e) => { S.compare = !S.compare; e.target.setAttribute('aria-pressed', S.compare); if (S.compare) compare(); };
  $('tl').onclick = (e) => { const r = e.target.getBoundingClientRect(); seek(((e.clientX - r.left) / r.width) * S.tmax); const m = S.doc.markers.filter((x) => x.kind === 'deadline_miss').find((x) => Math.abs(x.t_ms - S.t) < S.tmax / 80); if (m) chain(m); };
  $('filter').oninput = (e) => { const q = e.target.value.toLowerCase(); for (const [n, m] of Object.entries(nodes)) m.visible = !q || n.toLowerCase().includes(q); for (const x of edges) x.ln.visible = !q || x.e.from.toLowerCase().includes(q) || x.e.to.toLowerCase().includes(q); };
  $('flat').onclick = (e) => { const r = e.target.getBoundingClientRect(), P = S.doc.architecture.processes; P.forEach((p, i) => { const a = (i / P.length) * 6.283, x = r.width / 2 + Math.cos(a) * r.width * .33, y = r.height / 2 + Math.sin(a) * r.height * .36; if (Math.hypot(e.clientX - r.left - x, e.clientY - r.top - y) < 14) select({ p }); }); };
  addEventListener('keydown', (e) => { if (e.target.tagName === 'INPUT') return; if (e.key === ' ') { e.preventDefault(); $('play').click(); } if (e.key === 'j') $('nmiss').click(); if (e.key === 'ArrowRight') $('fwd').click(); if (e.key === 'ArrowLeft') $('back').click(); });
}
(async () => {
  themeColours(); initContrast($('contrast')); mountHealth($('health'));
  mountNav($('topnav'), 'flightdeck').then((m) => { for (const f of m.modules.find((x) => x.id === 'explain')?.facts.formats || []) { const o = document.createElement('option'); o.value = f; o.textContent = f; $('fmt').append(o); } });
  for (const [k, t] of VIEWS) { const b = document.createElement('button'); b.className = 'ghost'; b.dataset.v = k; b.textContent = `${k} ${t}`; b.setAttribute('aria-pressed', k === S.view); $('views').append(b); }
  for (const v of SPEEDS) { const o = document.createElement('option'); o.value = v; o.textContent = `${v}×`; o.selected = v === 1; $('speed').append(o); }
  initGL(); wire(); if (!glOK) { $('gl').hidden = true; $('flat').hidden = false; }
  const src = await api('/api/deck/sources'), sel = $('source'); for (const s of src) { const o = document.createElement('option'); o.value = s.id; o.textContent = `[${s.kind}] ${s.label}`; sel.append(o); }
  sel.onchange = () => load(sel.value); const first = new URLSearchParams(location.search).get('source'); if (first) sel.value = first;
  await load(sel.value); requestAnimationFrame(tick);
})();
