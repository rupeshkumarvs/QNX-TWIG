// Procedural vehicles for the Flight Deck's physical view: a full-size pickup, a dump truck and a fire truck.
// Built from three.js primitives only (no downloaded models). Clear-coat paint, glass, chunky tyres, LED lights that glow.
// Every vehicle carries the same TWIG sensor suite and a status colour (underglow + roof beacon) driven by the guardrail state.
import * as THREE from './three.module.min.js';

const std = (o) => new THREE.MeshStandardMaterial(o);
export const KINDS = [['raptor', 'Raptor pickup (white)'], ['pickup', 'Pickup 4x4 (grey)'], ['classic', "'70s stake-bed pickup"], ['tow', 'Tow truck'], ['dump', 'Dump truck'], ['fire', 'Fire truck']];

let glowTex;
const glowTexture = () => {
  if (glowTex) return glowTex;
  const c = document.createElement('canvas'); c.width = c.height = 128; const g = c.getContext('2d'), r = g.createRadialGradient(64, 64, 0, 64, 64, 64);
  r.addColorStop(0, 'rgba(255,255,255,1)'); r.addColorStop(.25, 'rgba(255,255,255,.55)'); r.addColorStop(1, 'rgba(255,255,255,0)');
  g.fillStyle = r; g.fillRect(0, 0, 128, 128); return (glowTex = new THREE.CanvasTexture(c));
};
export const glow = (col, size, op = .9) => {
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: glowTexture(), color: col, blending: THREE.AdditiveBlending, depthWrite: false, transparent: true, opacity: op }));
  s.scale.set(size, size, 1); return s;
};
const shade = (m) => { m.castShadow = true; m.receiveShadow = true; return m; };

function mats(paintHex, paintRough = .28) {
  return {
    paint: new THREE.MeshPhysicalMaterial({ color: paintHex, metalness: .6, roughness: paintRough, clearcoat: 1, clearcoatRoughness: .05, envMapIntensity: 1.35 }),
    dark: std({ color: 0x0c0d0f, roughness: .7, metalness: .25 }),
    trim: std({ color: 0x1a1c1f, roughness: .45, metalness: .6 }),
    glass: new THREE.MeshPhysicalMaterial({ side: THREE.DoubleSide, color: 0x05080c, metalness: .95, roughness: .03, clearcoat: 1, envMapIntensity: 1.9 }),
    chrome: std({ color: 0xdde1e6, metalness: 1, roughness: .12 }),
    rubber: std({ color: 0x0a0a0b, roughness: .95 }),
    steel: std({ color: 0x5b6168, metalness: .9, roughness: .4 }),
  };
}
const lightMat = (col, k = 3) => std({ color: col, emissive: col, emissiveIntensity: k, roughness: .2 });

// polygon with rounded corners (quadratic arcs), so silhouettes read as sheet metal instead of folded paper
function rounded(pts, r) {
  const n = pts.length, sh = new THREE.Shape(), P = pts.map(([x, y]) => new THREE.Vector2(x, y));
  const corner = (i) => { const c = P[i], p = P[(i + n - 1) % n], q = P[(i + 1) % n], lp = c.distanceTo(p), lq = c.distanceTo(q);
    return [c.clone().lerp(p, Math.min(.45, r / lp)), c, c.clone().lerp(q, Math.min(.45, r / lq))]; };
  for (let i = 0; i < n; i++) { const [a, c, b] = corner(i); if (i) sh.lineTo(a.x, a.y); else sh.moveTo(a.x, a.y); sh.quadraticCurveTo(c.x, c.y, b.x, b.y); }
  sh.closePath(); return sh;
}
// extrude a side profile [[x,y],...] across the width, with softened edges
function profile(pts, width, mat, bevel = .09, r = .3) {
  const sh = rounded(pts, r);
  const g = new THREE.ExtrudeGeometry(sh, { depth: width - bevel * 2, bevelEnabled: true, bevelSize: bevel, bevelThickness: bevel, bevelSegments: 4, curveSegments: 10 });
  g.translate(0, 0, -(width - bevel * 2) / 2); return shade(new THREE.Mesh(g, mat));
}
function panel(pts, mat) { const sh = rounded(pts, .1); return new THREE.Mesh(new THREE.ShapeGeometry(sh), mat); }
function box(w, h, d, mat, x, y, z) { const m = shade(new THREE.Mesh(new THREE.BoxGeometry(w, h, d), mat)); m.position.set(x, y, z); return m; }

// wheel with tread lugs, dark beadlock rim, bolts and a hub; `side` is +1 / -1 (which way is outward)
function wheel(M, r, wd, side) {
  const w = new THREE.Group(), tyre = shade(new THREE.Mesh(new THREE.CylinderGeometry(r - .05, r - .05, wd, 40), M.rubber)); tyre.rotation.x = Math.PI / 2; w.add(tyre);
  const lugs = Math.round(r * 46);
  for (let i = 0; i < lugs; i++) { const a = (i / lugs) * Math.PI * 2, l = shade(new THREE.Mesh(new THREE.BoxGeometry(.1, (Math.PI * 2 * r) / lugs * .55, wd * .94), M.rubber)); l.position.set(Math.cos(a) * (r - .035), Math.sin(a) * (r - .035), 0); l.rotation.z = a; w.add(l); }
  const rim = new THREE.Mesh(new THREE.CylinderGeometry(r * .6, r * .6, wd * 1.02, 32), M.trim); rim.rotation.x = Math.PI / 2; w.add(rim);
  const ring = new THREE.Mesh(new THREE.TorusGeometry(r * .6, .035, 8, 40), M.chrome); ring.position.z = side * wd * .52; w.add(ring);
  for (let i = 0; i < 8; i++) { const a = (i / 8) * Math.PI * 2, b = new THREE.Mesh(new THREE.CylinderGeometry(.03, .03, .05, 8), M.chrome); b.rotation.x = Math.PI / 2; b.position.set(Math.cos(a) * r * .3, Math.sin(a) * r * .3, side * wd * .52); w.add(b); }
  const hub = new THREE.Mesh(new THREE.CylinderGeometry(r * .14, r * .14, wd * 1.04, 16), M.chrome); hub.rotation.x = Math.PI / 2; w.add(hub);
  w.userData.r = r; return w;
}
function wheelAt(g, wheels, M, x, y, z, r, wd, dual) {
  const side = z > 0 ? 1 : -1, w = wheel(M, r, wd, side); w.position.set(x, y, z); g.add(w); wheels.push(w);
  if (dual) { const w2 = wheel(M, r, wd, side); w2.position.set(x, y, z - side * (wd + .06)); g.add(w2); wheels.push(w2); }
  const arch = new THREE.Mesh(new THREE.CylinderGeometry(r + .14, r + .14, .12, 36), M.dark); arch.rotation.x = Math.PI / 2; arch.position.set(x, y + .05, z - side * (dual ? wd * 1.2 : wd * .9)); g.add(arch);
}

function sensors(g, M, o) {
  // spinning lidar on a roof mast, forward camera, radar and IMU, each with a status light
  const out = { sensors: {}, led: [] };
  const mast = new THREE.Mesh(new THREE.CylinderGeometry(.05, .05, .4, 12), M.chrome); mast.position.set(o.lidar[0], o.lidar[1] - .22, o.lidar[2]); g.add(mast);
  out.lidar = shade(new THREE.Mesh(new THREE.CylinderGeometry(.2, .23, .22, 32), M.dark)); out.lidar.position.set(...o.lidar); g.add(out.lidar);
  const ringM = lightMat(0xff443a, 3), ring = new THREE.Mesh(new THREE.TorusGeometry(.222, .022, 8, 40), ringM); ring.rotation.x = Math.PI / 2; ring.position.set(...o.lidar); g.add(ring); out.led.push(ringM);
  const cb = box(.22, .14, .4, M.dark, ...o.camera); g.add(cb); const rb = box(.07, .18, .75, M.dark, ...o.radar); g.add(rb);
  for (const n of ['camera', 'radar', 'imu']) {
    const m = lightMat(0xff8a6b, 3.5), d = new THREE.Mesh(new THREE.SphereGeometry(.065, 16, 12), m), p = o[n]; d.position.set(p[0] + (n === 'camera' ? .12 : n === 'radar' ? .05 : 0), p[1], p[2]); g.add(d);
    const gl = glow(0xff8a6b, .55, .7); gl.position.copy(d.position); g.add(gl); out.sensors[n] = d; out.led.push(m);
  }
  return out;
}

function lamp(g, x, y, z, w, h, d, col, k, size) { const m = shade(new THREE.Mesh(new THREE.BoxGeometry(w, h, d), lightMat(col, k))); m.position.set(x, y, z); g.add(m); if (size) { const s = glow(col, size, .65); s.position.set(x + (x > 0 ? .08 : -.08), y, z); g.add(s); } return m; }
// a soft additive cone of light in the air in front of a lamp; fades to nothing along its length
function beamMesh() {
  const geo = new THREE.ConeGeometry(2.1, 11, 28, 1, true); geo.translate(0, -5.5, 0); geo.rotateZ(Math.PI / 2);
  const pos = geo.attributes.position, col = new Float32Array(pos.count * 3);
  for (let i = 0; i < pos.count; i++) { const k = Math.max(0, 1 - pos.getX(i) / 11) ** 1.6; col.set([k, k * .93, k * .8], i * 3); }
  geo.setAttribute('color', new THREE.BufferAttribute(col, 3));
  const m = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ vertexColors: true, transparent: true, opacity: .05, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide, fog: false }));
  m.userData.beam = .05; m.renderOrder = 2; return m;
}
function headlights(g, x, ys, zs, power = 70) {
  const out = [];
  for (const z of zs) { const beam = beamMesh(); beam.position.set(x, ys, z); g.add(beam); const sp = new THREE.SpotLight(0xfff0d8, power, 28, .5, .7, 1.4); sp.position.set(x, ys, z); sp.userData.base = power; sp.target.position.set(x + 12, 0, z * .6); g.add(sp, sp.target); out.push(sp); }
  return out;
}

// ---------------------------------------------------------------- pickup (F-series style, off-road package) --
function pickup(hex = 0x7b838c) {
  const g = new THREE.Group(), M = mats(hex, .26), wheels = [], extra = { flash: [] };
  g.add(box(5.7, .35, 1.9, M.dark, 0, .62, 0));
  g.add(profile([[-2.95, .62], [-2.95, 1.66], [-.95, 1.66], [-.85, 1.72], [-.55, 2.5], [1.0, 2.55], [1.62, 1.8], [2.85, 1.84], [3.0, 1.62], [3.0, .62]], 2.04, M.paint));
  // windows: side glass, windscreen, rear glass
  const win = [[-.52, 1.8], [-.35, 2.42], [1.0, 2.46], [1.5, 1.8]];
  for (const z of [1.032, -1.032]) { const p = panel(win, M.glass); p.position.z = z; g.add(p); }
  for (const z of [1.034, -1.034]) g.add(box(.05, .72, .03, M.trim, .22, 2.12, z));    // B-pillar
  const ws = new THREE.Mesh(new THREE.PlaneGeometry(1.86, 1.06), M.glass); ws.rotation.order = 'ZYX'; ws.rotation.set(0, Math.PI / 2, .6); ws.position.set(1.34, 2.2, 0); g.add(ws);
  const rg = new THREE.Mesh(new THREE.PlaneGeometry(1.5, .6), M.glass); rg.rotation.order = 'ZYX'; rg.rotation.set(0, -Math.PI / 2, -.18); rg.position.set(-.7, 2.12, 0); g.add(rg);
  // bed: liner, rails, tailgate
  g.add(box(1.9, .05, 1.74, M.dark, -1.95, 1.7, 0));
  for (const z of [.96, -.96]) g.add(box(1.95, .1, .12, M.trim, -1.95, 1.72, z));
  g.add(box(.08, .5, 2.0, M.trim, -2.97, 1.4, 0));
  for (const z of [.55, -.55]) lamp(g, -2.99, 1.38, z, .06, .46, .16, 0xff1c10, 3, 1.1);
  // front end: grille with slats, LED bar, C-shaped headlights, bumper with skid plate, hood vents
  g.add(box(.1, .62, 1.5, M.dark, 3.02, 1.24, 0)); for (let i = 0; i < 4; i++) g.add(box(.12, .05, 1.42, M.chrome, 3.04, 1.06 + i * .15, 0));
  lamp(g, 3.06, 1.62, 0, .05, .06, 1.9, 0xffffff, 4, 0);
  const hl = (z) => { lamp(g, 3.04, 1.46, z, .06, .2, .5, 0xfff4e2, 4, 1.7); lamp(g, 3.04, 1.2, z * .97, .06, .06, .5, 0xff9a40, 3, 0); };
  hl(.78); hl(-.78);
  g.add(box(.3, .3, 2.14, M.dark, 3.1, .78, 0)); g.add(box(.08, .16, 1.2, M.steel, 3.24, .6, 0));
  for (const z of [.38, -.38]) { const v = box(.8, .04, .26, M.dark, 2.15, 1.87, z); g.add(v); }
  g.add(box(1.0, .08, .9, M.dark, 2.2, 1.9, 0));   // hood scoop
  // flares, running boards, mirrors, roof clearance lights, door lines
  for (const [x, z] of [[1.95, 1.0], [1.95, -1.0], [-1.7, 1.0], [-1.7, -1.0]]) { const f = new THREE.Mesh(new THREE.TorusGeometry(.8, .1, 8, 28, Math.PI), M.dark); f.position.set(x, .7, z * 1.07); g.add(f); }
  for (const z of [1.1, -1.1]) { g.add(box(2.2, .09, .22, M.trim, .35, .66, z)); g.add(box(.14, .22, .3, M.paint, 1.25, 2.0, z * 1.08)); g.add(box(.05, .6, .02, M.dark, -.15, 1.5, z * .98)); g.add(box(.05, .6, .02, M.dark, .7, 1.5, z * .98)); }
  for (let i = -2; i <= 2; i++) lamp(g, .0, 2.6, i * .22, .06, .05, .1, 0xff9a20, 3, 0);
  for (const [x, z] of [[1.95, 1.0], [1.95, -1.0], [-1.7, 1.0], [-1.7, -1.0]]) wheelAt(g, wheels, M, x, .66, z, .66, .56, false);
  // beacon + sensors
  const beaconM = lightMat(0xff443a, 3), bar = shade(new THREE.Mesh(new THREE.BoxGeometry(.12, .1, 1.5), beaconM)); bar.position.set(.9, 2.64, 0); g.add(bar);
  const sn = sensors(g, M, { lidar: [.3, 3.0, 0], camera: [1.55, 2.45, 0], radar: [3.1, .8, 0], imu: [-1.4, 1.78, 0] });
  return { g, wheels, paint: M.paint, beaconM, height: 3.4, headlights: headlights(g, 3.1, 1.3, [.78, -.78]), underglowW: [5.6, 2.0], ...sn, ...extra };
}

// ---------------------------------------------------------------- dump truck (cab-over, tipper body, 3 axles) --
function dump() {
  const g = new THREE.Group(), M = mats(0xf0b100, .34), wheels = [];
  g.add(box(8.0, .32, 1.1, M.dark, -.3, .95, 0)); g.add(box(7.6, .1, 1.5, M.trim, -.3, 1.0, 0));
  // cab-over: tall front with big glass and a chrome grille
  g.add(profile([[1.2, 1.05], [1.2, 3.1], [2.5, 3.2], [3.2, 2.6], [3.3, 1.05]], 2.3, M.paint, .12));
  const win = [[1.45, 1.9], [1.45, 3.0], [2.45, 3.08], [3.05, 2.5], [3.05, 1.9]];
  for (const z of [1.16, -1.16]) { const p = panel(win, M.glass); p.position.z = z; g.add(p); }
  const ws = new THREE.Mesh(new THREE.PlaneGeometry(2.0, 1.1), M.glass); ws.rotation.order = 'ZYX'; ws.rotation.set(0, Math.PI / 2, .48); ws.position.set(3.0, 2.55, 0); g.add(ws);
  g.add(box(.1, 1.0, 1.7, M.dark, 3.38, 1.55, 0)); for (let i = 0; i < 6; i++) g.add(box(.12, .04, 1.62, M.chrome, 3.4, 1.18 + i * .15, 0));
  g.add(box(.12, .34, 2.1, M.trim, 3.34, 2.7, 0));
  for (const z of [.85, -.85]) { lamp(g, 3.38, 1.1, z, .06, .26, .4, 0xfff4e2, 4, 1.9); lamp(g, 3.38, 2.62, z * 1.1, .06, .1, .26, 0xff9a40, 3, 0); }
  g.add(box(.3, .34, 2.4, M.trim, 3.45, .78, 0));
  for (const z of [1.3, -1.3]) { g.add(box(.14, .5, .12, M.dark, 2.85, 2.5, z)); g.add(box(.05, .4, .02, M.dark, 1.9, 1.7, z * .9)); }
  g.add(box(.5, .07, 2.1, M.trim, 3.0, 2.95, 0));
  // tipper body: ribbed steel box, raised at the front, load of gravel
  const tip = new THREE.Group(); tip.position.set(-1.6, 1.4, 0); tip.rotation.z = .06; g.add(tip);
  const bodyM = std({ color: 0x6d737a, metalness: .75, roughness: .5 });
  tip.add(box(5.4, .14, 2.5, bodyM, 0, 0, 0));
  for (const z of [1.2, -1.2]) { tip.add(box(5.4, 1.5, .12, bodyM, 0, .75, z)); for (let i = 0; i < 9; i++) tip.add(box(.12, 1.5, .1, M.steel, -2.4 + i * .6, .75, z * 1.04)); tip.add(box(5.5, .1, .2, M.steel, 0, 1.52, z)); }
  tip.add(box(.14, 1.7, 2.5, bodyM, 2.75, .85, 0)); tip.add(box(.12, 1.5, 2.5, bodyM, -2.7, .75, 0));
  const pile = shade(new THREE.Mesh(new THREE.IcosahedronGeometry(1.2, 2), std({ color: 0x2b2c2e, roughness: 1 }))); pile.scale.set(2.0, .62, .95); pile.position.set(.1, 1.0, 0); tip.add(pile);
  const ram = new THREE.Mesh(new THREE.CylinderGeometry(.12, .12, 1.2, 12), M.chrome); ram.position.set(1.0, -.2, 0); ram.rotation.z = .5; g.add(ram);
  for (const z of [1.2, -1.2]) lamp(g, -4.32, 1.55, z * .88, .06, .22, .3, 0xff1c10, 3, 1.4);
  for (const x of [2.3]) for (const z of [1.2, -1.2]) wheelAt(g, wheels, M, x, .78, z, .78, .46, false);
  for (const x of [-.9, -2.5]) for (const z of [1.18, -1.18]) wheelAt(g, wheels, M, x, .78, z, .78, .42, true);
  const beaconM = lightMat(0xff443a, 3), bar = shade(new THREE.Mesh(new THREE.BoxGeometry(.2, .12, 1.5), beaconM)); bar.position.set(2.3, 3.34, 0); g.add(bar);
  const sn = sensors(g, M, { lidar: [1.7, 3.55, 0], camera: [3.0, 3.0, 0], radar: [3.55, .75, 0], imu: [-.5, 1.3, 0] });
  return { g, wheels, paint: M.paint, beaconM, height: 4.6, headlights: headlights(g, 3.45, 1.1, [.85, -.85], 90), underglowW: [8.0, 2.6], ...sn };
}

// ---------------------------------------------------------------- fire truck (lime livery, ladder, strobing light bar) --
function fire() {
  const g = new THREE.Group(), M = mats(0xb4e21c, .3), wheels = [], flash = [];
  g.add(box(8.6, .32, 1.1, M.dark, -.2, .92, 0));
  g.add(profile([[1.4, 1.0], [1.4, 2.9], [2.6, 3.0], [3.3, 2.4], [3.4, 1.0]], 2.4, M.paint, .12));
  const win = [[1.6, 1.85], [1.6, 2.8], [2.55, 2.88], [3.1, 2.35], [3.1, 1.85]];
  for (const z of [1.21, -1.21]) { const p = panel(win, M.glass); p.position.z = z; g.add(p); }
  const ws = new THREE.Mesh(new THREE.PlaneGeometry(2.1, 1.0), M.glass); ws.rotation.order = 'ZYX'; ws.rotation.set(0, Math.PI / 2, .5); ws.position.set(3.05, 2.4, 0); g.add(ws);
  g.add(box(.1, .9, 1.8, M.dark, 3.46, 1.45, 0)); for (let i = 0; i < 5; i++) g.add(box(.12, .05, 1.7, M.chrome, 3.48, 1.1 + i * .16, 0));
  g.add(box(.35, .36, 2.5, M.chrome, 3.55, .74, 0));
  for (const z of [.9, -.9]) { lamp(g, 3.48, 1.05, z, .06, .26, .42, 0xfff4e2, 4, 1.9); lamp(g, 3.48, 2.2, z * 1.1, .06, .1, .5, 0xff2a20, 3, 1.1); }
  // equipment body with roller shutters and a ladder rack
  const eq = profile([[-4.2, 1.0], [-4.2, 3.1], [1.3, 3.1], [1.3, 1.0]], 2.4, M.paint, .1); g.add(eq);
  for (const z of [1.215, -1.215]) for (let i = 0; i < 4; i++) { g.add(box(.95, 1.55, .04, std({ color: 0x8a9096, metalness: .8, roughness: .45 }), -3.3 + i * 1.25, 1.95, z)); for (let k = 0; k < 7; k++) g.add(box(.9, .015, .045, M.dark, -3.3 + i * 1.25, 1.35 + k * .2, z)); }
  g.add(box(.05, .18, 2.3, M.chrome, -1.4, 1.08, 0));
  for (const z of [.55, -.55]) { g.add(box(5.6, .09, .1, M.steel, -1.4, 3.3, z)); }
  for (let i = 0; i < 22; i++) g.add(box(.05, .05, 1.1, M.steel, -4.1 + i * .25, 3.3, 0));
  for (const z of [.55, -.55]) g.add(box(.06, .22, .06, M.steel, -2.0 + (z > 0 ? 0 : 1.5), 3.2, z));
  // roof light bar: red and blue strobes
  const mkStrobe = (x, z, col) => { const m = lightMat(col, 2.5); const b = shade(new THREE.Mesh(new THREE.BoxGeometry(.2, .14, .5), m)); b.position.set(x, 3.08, z); g.add(b); const s = glow(col, 1.8, .0); s.position.set(x, 3.2, z); g.add(s); flash.push({ m, s, ph: z > 0 ? 0 : Math.PI, col }); };
  mkStrobe(2.2, .85, 0xff2a20); mkStrobe(2.2, -.85, 0x2f6bff); mkStrobe(2.2, .3, 0xff2a20); mkStrobe(2.2, -.3, 0x2f6bff);
  for (const z of [1.22, -1.22]) lamp(g, -4.22, 1.5, z * .9, .06, .26, .3, 0xff1c10, 3, 1.4);
  for (const z of [1.2, -1.2]) wheelAt(g, wheels, M, 2.4, .8, z, .8, .5, false);
  for (const x of [-1.2, -3.1]) for (const z of [1.2, -1.2]) wheelAt(g, wheels, M, x, .8, z, .8, .44, true);
  const beaconM = lightMat(0xff443a, 3), bar = shade(new THREE.Mesh(new THREE.BoxGeometry(.2, .1, 1.2), beaconM)); bar.position.set(.6, 3.2, 0); g.add(bar);
  const sn = sensors(g, M, { lidar: [.6, 3.55, 0], camera: [3.0, 2.95, 0], radar: [3.75, .74, 0], imu: [-1.6, 1.3, 0] });
  return { g, wheels, paint: M.paint, beaconM, height: 4.6, headlights: headlights(g, 3.5, 1.1, [.9, -.9], 90), underglowW: [8.8, 2.8], ...sn, flash };
}

// ---------------------------------------------------------------- '70s stake-bed pickup (red, chrome, round headlamps) --
function classic() {
  const g = new THREE.Group(), M = mats(0xb3201a, .38), wheels = [], wood = std({ color: 0x8a5a33, roughness: .8 });
  g.add(box(5.2, .3, 1.7, M.dark, 0, .72, 0));
  g.add(profile([[-.45, .75], [-.45, 2.18], [-.1, 2.28], [.85, 2.28], [1.2, 1.78], [1.4, 1.72], [2.7, 1.72], [2.82, 1.55], [2.82, .75]], 1.94, M.paint, .1));
  const win = [[-.22, 1.8], [-.06, 2.18], [.82, 2.2], [1.08, 1.8]];
  for (const z of [.98, -.98]) { const p = panel(win, M.glass); p.position.z = z; g.add(p); }
  const ws = new THREE.Mesh(new THREE.PlaneGeometry(1.8, 1.0), M.glass); ws.rotation.order = 'ZYX'; ws.rotation.set(0, Math.PI / 2, .36); ws.position.set(1.12, 2.0, 0); g.add(ws);
  // wooden stake bed: deck, side planks, stakes, headboard, tailgate
  g.add(box(2.9, .14, 1.9, wood, -1.95, 1.2, 0));
  for (const z of [.95, -.95]) { for (let i = 0; i < 3; i++) g.add(box(2.9, .16, .06, wood, -1.95, 1.4 + i * .22, z)); for (let i = 0; i < 6; i++) g.add(box(.1, .76, .1, M.steel, -3.3 + i * .55, 1.55, z)); }
  g.add(box(.08, .78, 1.9, wood, -.5, 1.58, 0)); for (let i = 0; i < 3; i++) g.add(box(.06, .16, 1.9, wood, -3.4, 1.4 + i * .22, 0));
  // front: chrome grille bars, round headlamps in chrome rings, big bumper
  g.add(box(.1, .7, 1.5, M.dark, 2.85, 1.15, 0)); for (let i = 0; i < 5; i++) g.add(box(.12, .05, 1.46, M.chrome, 2.88, .92 + i * .14, 0));
  for (const z of [.72, -.72]) { const ring = new THREE.Mesh(new THREE.TorusGeometry(.17, .035, 10, 28), M.chrome); ring.rotation.y = Math.PI / 2; ring.position.set(2.86, 1.42, z); g.add(ring);
    const d = new THREE.Mesh(new THREE.CircleGeometry(.15, 24), lightMat(0xfff1d8, 3.4)); d.rotation.y = Math.PI / 2; d.position.set(2.87, 1.42, z); g.add(d); const gl = glow(0xfff1d8, 1.6, .7); gl.position.set(2.96, 1.42, z); g.add(gl); }
  g.add(box(.22, .22, 2.1, M.chrome, 2.98, .72, 0)); g.add(box(.2, .2, 2.1, M.chrome, -3.5, .8, 0));
  for (const z of [.7, -.7]) lamp(g, -3.5, 1.28, z, .05, .18, .22, 0xff1c10, 2.6, .9);
  for (const z of [1.05, -1.05]) { g.add(box(.1, .26, .4, M.chrome, 1.2, 1.95, z * 1.04)); }
  for (const [x, z] of [[1.75, .98], [1.75, -.98], [-1.5, .98], [-1.5, -.98]]) wheelAt(g, wheels, M, x, .56, z, .56, .46, false);
  const beaconM = lightMat(0xff443a, 3), bar = shade(new THREE.Mesh(new THREE.BoxGeometry(.12, .08, 1.2), beaconM)); bar.position.set(.4, 2.34, 0); g.add(bar);
  const sn = sensors(g, M, { lidar: [.3, 2.75, 0], camera: [1.25, 2.2, 0], radar: [3.05, .72, 0], imu: [-1.5, 1.4, 0] });
  return { g, wheels, paint: M.paint, beaconM, height: 3.3, headlights: headlights(g, 2.95, 1.42, [.72, -.72], 55), underglowW: [5.2, 1.9], ...sn };
}

// ---------------------------------------------------------------- tow truck (white, service body, boom and hook) --
function tow() {
  const g = new THREE.Group(), M = mats(0xeceff2, .3), wheels = [], flash = [];
  g.add(box(7.0, .32, 1.1, M.dark, -.3, .9, 0));
  g.add(profile([[1.0, .98], [1.0, 2.1], [1.3, 2.7], [2.2, 2.74], [2.7, 1.9], [3.35, 1.84], [3.45, 1.6], [3.45, .98]], 2.2, M.paint, .1));
  const win = [[1.12, 1.9], [1.35, 2.6], [2.15, 2.62], [2.55, 1.9]];
  for (const z of [1.12, -1.12]) { const p = panel(win, M.glass); p.position.z = z; g.add(p); }
  const ws = new THREE.Mesh(new THREE.PlaneGeometry(2.0, 1.0), M.glass); ws.rotation.order = 'ZYX'; ws.rotation.set(0, Math.PI / 2, .55); ws.position.set(2.47, 2.3, 0); g.add(ws);
  g.add(box(.1, .7, 1.7, M.dark, 3.5, 1.3, 0)); for (let i = 0; i < 4; i++) g.add(box(.12, .05, 1.62, M.chrome, 3.52, 1.06 + i * .15, 0));
  g.add(box(.28, .32, 2.3, M.chrome, 3.6, .78, 0));
  for (const z of [.82, -.82]) { lamp(g, 3.5, 1.5, z, .06, .22, .5, 0xfff4e2, 4, 1.8); }
  // service body with grey compartment doors
  g.add(profile([[-3.4, .98], [-3.4, 2.1], [.9, 2.1], [.9, .98]], 2.3, M.paint, .08));
  const doorM = std({ color: 0x8c9298, metalness: .8, roughness: .45 });
  for (const z of [1.17, -1.17]) for (let i = 0; i < 3; i++) { g.add(box(.95, .85, .04, doorM, -2.7 + i * 1.15, 1.45, z)); g.add(box(.2, .05, .06, M.chrome, -2.7 + i * 1.15, 1.45, z * 1.01)); }
  // boom: two A-frame struts, a main arm tilted back, sheave and hook on a chain
  g.add(box(2.2, .16, 1.6, M.steel, -1.2, 2.2, 0));
  for (const z of [.55, -.55]) { const st = new THREE.Mesh(new THREE.BoxGeometry(.14, 2.6, .14), M.steel); st.position.set(-2.5, 3.3, z); st.rotation.z = .55; g.add(st); }
  const arm = shade(new THREE.Mesh(new THREE.BoxGeometry(.2, 3.0, .24), std({ color: 0xff7a1a, metalness: .6, roughness: .4 }))); arm.position.set(-3.2, 3.5, 0); arm.rotation.z = .85; g.add(arm);
  const sheave = new THREE.Mesh(new THREE.CylinderGeometry(.16, .16, .1, 20), M.chrome); sheave.rotation.x = Math.PI / 2; sheave.position.set(-4.3, 4.7, 0); g.add(sheave);
  const chain = new THREE.Mesh(new THREE.CylinderGeometry(.02, .02, 1.7, 8), M.chrome); chain.position.set(-4.3, 3.8, 0); g.add(chain);
  const hook = new THREE.Mesh(new THREE.TorusGeometry(.14, .035, 8, 20, Math.PI * 1.4), M.chrome); hook.position.set(-4.3, 2.92, 0); hook.rotation.z = Math.PI; g.add(hook);
  // roof light bar: amber strobes
  g.add(box(.3, .1, 1.7, M.trim, 1.75, 2.82, 0));
  for (let i = 0; i < 4; i++) { const m = lightMat(0xffa21a, 2.5), b = shade(new THREE.Mesh(new THREE.BoxGeometry(.24, .14, .36), m)); b.position.set(1.75, 2.92, -.6 + i * .4); g.add(b); const s = glow(0xffa21a, 1.6, 0); s.position.set(1.75, 3.0, -.6 + i * .4); g.add(s); flash.push({ m, s, ph: i % 2 ? 0 : Math.PI }); }
  for (const z of [.9, -.9]) lamp(g, -3.42, 1.4, z, .06, .26, .3, 0xff1c10, 3, 1.3);
  for (const z of [1.1, -1.1]) wheelAt(g, wheels, M, 2.35, .72, z, .72, .46, false);
  for (const x of [-.8, -2.4]) for (const z of [1.1, -1.1]) wheelAt(g, wheels, M, x, .72, z, .72, .42, true);
  const beaconM = lightMat(0xff443a, 3), bar = shade(new THREE.Mesh(new THREE.BoxGeometry(.2, .1, 1.1), beaconM)); bar.position.set(.6, 2.2, 0); g.add(bar);
  const sn = sensors(g, M, { lidar: [.4, 2.55, 0], camera: [2.5, 2.7, 0], radar: [3.75, .72, 0], imu: [-.5, 2.3, 0] });
  return { g, wheels, paint: M.paint, beaconM, height: 5.4, headlights: headlights(g, 3.55, 1.5, [.82, -.82], 85), underglowW: [7.6, 2.6], ...sn, flash };
}

const BUILD = { pickup, raptor: () => pickup(0xeef0f2), classic, tow, dump, fire };

// Returns { group, tick(dt, speed, clock), setState(cls), height }. `T` holds the console's theme colours as numbers.
export function buildVehicle(kind, T) {
  const v = (BUILD[kind] || pickup)();
  const [uw, ud] = v.underglowW, ugM = new THREE.MeshBasicMaterial({ map: glowTexture(), color: T.coral, blending: THREE.AdditiveBlending, transparent: true, depthWrite: false, opacity: .95 });
  const ug = new THREE.Mesh(new THREE.PlaneGeometry(uw * 1.5, ud * 1.9), ugM); ug.rotation.x = -Math.PI / 2; ug.position.set(0, .03, 0); v.g.add(ug);
  const sc = document.createElement('canvas'); sc.width = sc.height = 128; const sg = sc.getContext('2d'), sr = sg.createRadialGradient(64, 64, 8, 64, 64, 64);
  sr.addColorStop(0, 'rgba(0,0,0,.85)'); sr.addColorStop(.6, 'rgba(0,0,0,.45)'); sr.addColorStop(1, 'rgba(0,0,0,0)'); sg.fillStyle = sr; sg.fillRect(0, 0, 128, 128);
  const cs = new THREE.Mesh(new THREE.PlaneGeometry(uw * 1.18, ud * 1.5), new THREE.MeshBasicMaterial({ map: new THREE.CanvasTexture(sc), transparent: true, depthWrite: false, polygonOffset: true, polygonOffsetFactor: -2 }));
  cs.rotation.x = -Math.PI / 2; cs.position.y = .02; cs.renderOrder = 1; v.g.add(cs);   // contact shadow: grounds the wheels and body
  const pl = new THREE.PointLight(T.coral, 7, 7, 1.6); pl.position.set(0, .35, 0); v.g.add(pl);
  const state = { ok: T.coral, warn: T.warn, bad: T.bad }; let lvl = 1;
  v.g.traverse((o) => { if (o.isSpotLight) o.intensity = o.userData.base * lvl; if (o.userData.beam) o.material.opacity = o.userData.beam * Math.min(1, lvl); });
  return {
    group: v.g, height: v.height, wheels: v.wheels, lidar: v.lidar,
    setState(cls) {
      const c = state[cls] ?? T.coral; ugM.color.setHex(c); pl.color.setHex(c); v.beaconM.color.setHex(c); v.beaconM.emissive.setHex(c);
      v.led.forEach((m) => { m.color.setHex(c); m.emissive.setHex(c); });
    },
    setLevel(k) {   // 0 = full daylight (lamps barely visible), 1 = dusk, 1.4 = night
      lvl = k; v.g.traverse((o) => { if (o.isSpotLight) o.intensity = o.userData.base * (.15 + .85 * k); if (o.userData.beam) o.material.opacity = o.userData.beam * Math.min(1, k); }); ugM.userData.k = k;
    },
    tick(dt, sp, clock) {
      v.wheels.forEach((w) => { w.rotation.z -= (dt * 6 * sp) / w.userData.r; });
      if (v.lidar) v.lidar.rotation.y += dt * 9;
      const kk = .35 + .65 * Math.min(1, lvl); ugM.opacity = kk * (.8 + .15 * Math.sin(clock * 2.2)); pl.intensity = kk * (6 + 1.6 * Math.sin(clock * 2.2));
      for (const f of v.flash || []) { const on = Math.sin(clock * 9 + f.ph) > .35 ? 1 : 0; f.m.emissiveIntensity = .3 + on * 5; f.s.material.opacity = on * .9; }
    },
  };
}
