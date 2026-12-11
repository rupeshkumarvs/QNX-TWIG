// Cinematic rendering for the Flight Deck, with core three.js only (no addons): HDR bloom, filmic tone mapping,
// vignette, a little chromatic aberration and film grain; plus a planar mirror for the wet road.
import * as THREE from './three.module.min.js';

const VS = 'varying vec2 vUv; void main(){ vUv = position.xy * .5 + .5; gl_Position = vec4(position.xy, 0., 1.); }';
const tri = new THREE.BufferGeometry(); tri.setAttribute('position', new THREE.Float32BufferAttribute([-1, -1, 0, 3, -1, 0, -1, 3, 0], 3));
const mat = (fs, u) => new THREE.ShaderMaterial({ vertexShader: VS, fragmentShader: fs, uniforms: u, depthTest: false, depthWrite: false });
const opts = { type: THREE.HalfFloatType, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter, depthBuffer: false };

export class Post {
  constructor(renderer) {
    this.r = renderer; this.scene = new THREE.Scene(); this.cam = new THREE.Camera(); this.quad = new THREE.Mesh(tri, null); this.quad.frustumCulled = false; this.scene.add(this.quad);
    this.rt = new THREE.WebGLRenderTarget(4, 4, { ...opts, depthBuffer: true, samples: 4 });
    this.A = [0, 1, 2, 3].map(() => new THREE.WebGLRenderTarget(4, 4, opts)); this.B = [0, 1, 2, 3].map(() => new THREE.WebGLRenderTarget(4, 4, opts));
    this.bright = mat('uniform sampler2D t; uniform float exposure, th; varying vec2 vUv; void main(){ vec3 c = texture2D(t, vUv).rgb * exposure; float l = max(c.r, max(c.g, c.b)); gl_FragColor = vec4(c * (max(l - th, 0.) / max(l, 1e-4)), 1.); }', { t: { value: null }, exposure: { value: 1 }, th: { value: 1 } });
    this.blur = mat('uniform sampler2D t; uniform vec2 d; varying vec2 vUv; void main(){ vec3 c = texture2D(t, vUv).rgb * .227027; c += (texture2D(t, vUv + d * 1.3846).rgb + texture2D(t, vUv - d * 1.3846).rgb) * .3162162; c += (texture2D(t, vUv + d * 3.2308).rgb + texture2D(t, vUv - d * 3.2308).rgb) * .0702703; gl_FragColor = vec4(c, 1.); }', { t: { value: null }, d: { value: new THREE.Vector2() } });
    this.comp = mat(`uniform sampler2D tS, b0, b1, b2, b3; uniform float exposure, bloom, time; uniform vec2 res; varying vec2 vUv;
      vec3 aces(vec3 x){ return clamp((x * (2.51 * x + .03)) / (x * (2.43 * x + .59) + .14), 0., 1.); }
      vec3 oetf(vec3 c){ return mix(c * 12.92, 1.055 * pow(c, vec3(1. / 2.4)) - .055, step(.0031308, c)); }
      void main(){
        vec2 d = vUv - .5; float ca = dot(d, d) * .012;
        vec3 c = vec3(texture2D(tS, vUv - d * ca).r, texture2D(tS, vUv).g, texture2D(tS, vUv + d * ca).b);
        vec3 b = texture2D(b0, vUv).rgb * .5 + texture2D(b1, vUv).rgb * .6 + texture2D(b2, vUv).rgb * .7 + texture2D(b3, vUv).rgb * .8;
        c = aces((c + b * bloom) * exposure);
        c *= 1. - .42 * smoothstep(.32, .95, length(d) * 1.35);
        float n = fract(sin(dot(vUv * res + time, vec2(12.9898, 78.233))) * 43758.5453); c += (n - .5) * .008;
        gl_FragColor = vec4(oetf(max(c, 0.)), 1.); }`,
      { tS: { value: null }, b0: { value: null }, b1: { value: null }, b2: { value: null }, b3: { value: null }, exposure: { value: 1 }, bloom: { value: .8 }, time: { value: 0 }, res: { value: new THREE.Vector2(1, 1) } });
  }
  setSize(w, h) {
    this.rt.setSize(w, h); this.comp.uniforms.res.value.set(w, h);
    this.A.forEach((a, i) => { const sw = Math.max(2, w >> (i + 1)), sh = Math.max(2, h >> (i + 1)); a.setSize(sw, sh); this.B[i].setSize(sw, sh); });
  }
  run(m, target) { this.quad.material = m; this.r.setRenderTarget(target); this.r.render(this.scene, this.cam); }
  render(scene, camera, { exposure = 1, bloom = .8 } = {}) {
    const r = this.r; r.setRenderTarget(this.rt); r.render(scene, camera);
    this.bright.uniforms.t.value = this.rt.texture; this.bright.uniforms.exposure.value = exposure; this.bright.uniforms.th.value = 1.0; this.run(this.bright, this.A[0]);
    for (let i = 0; i < 4; i++) {
      if (i > 0) { this.blur.uniforms.t.value = this.A[i - 1].texture; this.blur.uniforms.d.value.set(1 / this.A[i].width, 0); this.run(this.blur, this.A[i]); }
      this.blur.uniforms.t.value = this.A[i].texture; this.blur.uniforms.d.value.set(1 / this.A[i].width, 0); this.run(this.blur, this.B[i]);
      this.blur.uniforms.t.value = this.B[i].texture; this.blur.uniforms.d.value.set(0, 1 / this.A[i].height); this.run(this.blur, this.A[i]);
    }
    const u = this.comp.uniforms; u.tS.value = this.rt.texture; this.A.forEach((a, i) => { u['b' + i].value = a.texture; }); u.exposure.value = exposure; u.bloom.value = bloom; u.time.value = (performance.now() % 1000) / 1000;
    this.run(this.comp, null);
  }
}

// Planar mirror for y = 0: renders the scene from the camera reflected in the road, at half resolution.
export class Mirror {
  constructor() { this.rt = new THREE.WebGLRenderTarget(4, 4, { type: THREE.HalfFloatType, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter, depthBuffer: true }); this.cam = new THREE.PerspectiveCamera(); this.tex = new THREE.Matrix4(); this.bias = new THREE.Matrix4().set(.5, 0, 0, .5, 0, .5, 0, .5, 0, 0, .5, .5, 0, 0, 0, 1); }
  setSize(w, h) { this.rt.setSize(Math.max(2, w >> 1), Math.max(2, h >> 1)); }
  render(renderer, scene, camera, target, hide) {
    const c = this.cam; c.projectionMatrix.copy(camera.projectionMatrix); c.projectionMatrixInverse.copy(camera.projectionMatrixInverse);
    c.position.set(camera.position.x, -camera.position.y, camera.position.z); c.up.set(0, -1, 0); c.lookAt(target.x, -target.y, target.z); c.updateMatrixWorld();
    this.tex.copy(this.bias).multiply(c.projectionMatrix).multiply(c.matrixWorldInverse);
    const vis = hide.map((o) => o.visible); hide.forEach((o) => { o.visible = false; });
    const au = renderer.shadowMap.autoUpdate; renderer.shadowMap.autoUpdate = false;
    renderer.setRenderTarget(this.rt); renderer.clear(); renderer.render(scene, c);
    renderer.shadowMap.autoUpdate = au; hide.forEach((o, i) => { o.visible = vis[i]; });
  }
  // wire a MeshStandardMaterial so it blends the mirror in by Fresnel; `k` is the mirror strength (uniform, live)
  attach(material, k) {
    const me = this; material.userData.mirrorK = k;
    material.onBeforeCompile = (sh) => {
      sh.uniforms.tMirror = { value: me.rt.texture }; sh.uniforms.texMat = { value: me.tex }; sh.uniforms.mirrorK = k; material.userData.shader = sh;
      sh.vertexShader = sh.vertexShader.replace('#include <common>', '#include <common>\nvarying vec4 vMir; uniform mat4 texMat;')
        .replace('#include <project_vertex>', '#include <project_vertex>\nvMir = texMat * modelMatrix * vec4(transformed, 1.0);');
      sh.fragmentShader = sh.fragmentShader.replace('#include <common>', '#include <common>\nvarying vec4 vMir; uniform sampler2D tMirror; uniform float mirrorK;')
        .replace('#include <opaque_fragment>', `vec2 mu = vMir.xy / vMir.w; mu += (texture2D(map, vMapUv * 9.).rg - .5) * .018;
          vec3 mc = texture2D(tMirror, mu).rgb; float fr = .18 + .82 * pow(1. - max(dot(normalize(vViewPosition), normal), 0.), 4.);
          outgoingLight = mix(outgoingLight, mc, clamp(mirrorK * fr, 0., 1.));\n#include <opaque_fragment>`);
    };
    material.needsUpdate = true;
  }
}
