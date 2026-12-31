/* The stage: one 3D product that travels with the visitor from the first screen to the buy button.
   Reads <script id="model"> (format: model-guide.md), builds the product from code, lights it like a studio, and moves it by scroll.
   When studio.py has rendered the product in Blender, the same scroll plays those frames instead; if they fail to load, the live 3D takes over.
   Plain script, no modules, so the page also works when opened from a folder. Any failure leaves the flat page as it was. */
(() => {
const T = window.THREE, root = document.documentElement, $ = (s, e = document) => e.querySelector(s), $$ = (s, e = document) => [...e.querySelectorAll(s)];
const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x)), mix = (a, b, t) => a + (b - a) * t, ease = t => t * t * (3 - 2 * t), RAD = Math.PI / 180;
const calm = matchMedia('(prefers-reduced-motion:reduce)').matches, fine = matchMedia('(hover:hover) and (pointer:fine)').matches;

/* ---------- page behaviour that does not need 3D ---------- */
let lenis = null;
if (T && !calm) { lenis = new T.Lenis({lerp: .1, anchors: {offset: 0}}); window.lenis = lenis; }
if (fine && !calm) for (const b of $$('.btn')) {                      // magnetic button
  let on = false;
  addEventListener('pointermove', e => {
    const r = b.getBoundingClientRect(), x = e.clientX - (r.left + r.width / 2), y = e.clientY - (r.top + r.height / 2);
    const near = r.width && Math.abs(x) < r.width / 2 + 70 && Math.abs(y) < r.height / 2 + 60;
    if (near) { on = true; b.style.translate = clamp(x * .22, -26, 26) + 'px ' + clamp(y * .3, -16, 16) + 'px';
      b.style.setProperty('--mx', (x / r.width + .5) * 100 + '%'); b.style.setProperty('--my', (y / r.height + .5) * 100 + '%'); }
    else if (on) { on = false; b.style.translate = ''; }
  }, {passive: true});
}
const tones = $$('[data-tone]'), bar = $('header.top');
const tone = () => { let t = tones[0]; for (const s of tones) if (s.getBoundingClientRect().top <= 40) t = s; if (t && bar) bar.dataset.on = t.dataset.tone; };
const seen = new IntersectionObserver(es => es.forEach(e => {
  if (!e.isIntersecting) return;
  seen.unobserve(e.target); e.target.classList.add('in');
  const n = $('[data-count]', e.target); if (!n || calm) return;
  const to = +n.dataset.count, t0 = performance.now();
  const step = t => { const k = clamp((t - t0) / 1100); n.textContent = Math.round(to * (1 - (1 - k) ** 3)); if (k < 1) requestAnimationFrame(step); };
  requestAnimationFrame(step);
}), {threshold: .25});
$$('.card').forEach(c => seen.observe(c));

/* ---------- geometry: every shape is Y-up and its UVs are in the product's own units ---------- */
const V = (x, y) => new T.Vector2(x, y);
function lathe(points, o = {}) {
  let pts = points.map(p => V(Math.max(0, p[0]), p[1]));
  if (o.smooth && pts.length > 2) pts = new T.SplineCurve(pts).getPoints(Math.min(160, pts.length * 14)).map(p => V(Math.max(0, p.x), p.y));
  const fl = o.flutes, seg = fl ? Math.min(960, fl.n * 8) : 128, g = new T.LatheGeometry(pts, seg), P = g.attributes.position, U = g.attributes.uv;
  const R = Math.max(...pts.map(p => p.x)), len = pts.reduce((s, p, i) => i ? s + p.distanceTo(pts[i - 1]) : 0, 0);
  for (let i = 0; i < U.count; i++) U.setXY(i, U.getX(i) * Math.round(2 * Math.PI * R * 1e3) / 1e3, U.getY(i) * len);
  if (fl) {                                                          // knurling: coin edges, grips, caps
    for (let i = 0; i < P.count; i++) {
      const x = P.getX(i), z = P.getZ(i), r = Math.hypot(x, z), a = Math.atan2(z, x), k = clamp((r - R * (fl.from ?? .86)) / (R * .06));
      if (r > 1e-6) { const q = 1 - k * fl.depth / r * (.5 + .5 * Math.cos(a * fl.n)); P.setXYZ(i, x * q, P.getY(i) - k * fl.depth * .5 * (.5 + .5 * Math.cos(a * fl.n)), z * q); }
    }
    g.computeVertexNormals();
  }
  return g;
}
function cylinder(p) {
  const h = p.h, a = p.r2 ?? p.r, b = p.r, e = Math.min(p.bevel ?? Math.min(h, b) * .12, h / 2, Math.min(a, b) || h / 2), pts = [[0, -h / 2]];
  const arc = (cx, cy, from) => { for (let i = 0; i <= 5; i++) { const t = (from + 90 * i / 5) * RAD; pts.push([cx + e * Math.cos(t), cy + e * Math.sin(t)]); } };
  arc(b - e, -h / 2 + e, -90); if (a > e) arc(a - e, h / 2 - e, 0); pts.push([0, h / 2]);
  return lathe(pts, {flutes: p.flutes});
}
function ring(p) {                                                   // r: outer radius, t: width of the band, h: height
  const pts = [], w = p.t / 2, h = (p.h ?? p.t) / 2, sq = p.square ? .35 : 1;
  for (let i = 0; i <= 40; i++) { const a = -i / 40 * 2 * Math.PI, c = Math.cos(a), s = Math.sin(a);
    pts.push([p.r - w + w * Math.sign(c) * Math.abs(c) ** sq, -h * Math.sign(s) * Math.abs(s) ** sq]); }
  return lathe(pts, {flutes: p.flutes});
}
function cushion(p) {                                                // superellipsoid: pillows, mats, soap, pebbles
  const [a, b, c] = p.size.map(v => v / 2), e1 = p.puff ?? .5, e2 = p.corner ?? .3, g = new T.SphereGeometry(1, 160, 72), P = g.attributes.position, U = g.attributes.uv;
  const f = (v, e) => Math.sign(v) * Math.abs(v) ** e, N = [];
  for (let i = 0; i < P.count; i++) {
    const x = P.getX(i), y = P.getY(i), z = P.getZ(i), r = Math.hypot(x, z) || 1e-9, cr = Math.min(1, r);
    const X = a * f(cr, e1) * f(x / r, e2), Z = c * f(cr, e1) * f(z / r, e2), Y = b * f(y, e1);
    P.setXYZ(i, X, Y, Z);
    const n = new T.Vector3(f(cr, 2 - e1) * f(x / r, 2 - e2) / a, f(y, 2 - e1) / b, f(cr, 2 - e1) * f(z / r, 2 - e2) / c).normalize(); N.push(n.x, n.y, n.z); U.setXY(i, X + n.x * (b - Y), Z + n.z * (b - Y)); // keep texture density on the sides
  }
  g.setAttribute('normal', new T.Float32BufferAttribute(N, 3));
  return g;
}
function strap(p) {                                                  // a band of width w that follows path [[y,z],...]: watch bands, handles, belts
  const c = new T.SplineCurve(p.path.map(q => V(q[0], q[1]))), n = 90, pos = [], uv = [], idx = [], K = 20, L = c.getLength();
  for (let i = 0; i <= n; i++) {
    const t = i / n, q = c.getPoint(t), d = c.getTangent(t), w = mix(p.w, p.w2 ?? p.w, t) / 2, h = p.t / 2;
    for (let k = 0; k <= K; k++) {
      const a = k / K * 2 * Math.PI, x = w * Math.sign(Math.cos(a)) * Math.abs(Math.cos(a)) ** .12, y = h * Math.sin(a);
      pos.push(x, q.x - d.y * y, q.y + d.x * y); uv.push(x, t * L);
    }
  }
  for (let i = 0; i < n; i++) for (let k = 0; k < K; k++) { const a = i * (K + 1) + k, b = a + K + 1; idx.push(a, a + 1, b, a + 1, b + 1, b); }
  const g = new T.BufferGeometry(); g.setAttribute('position', new T.Float32BufferAttribute(pos, 3)); g.setAttribute('uv', new T.Float32BufferAttribute(uv, 2)); g.setIndex(idx); g.computeVertexNormals();
  return g;
}
function flat(shape, h, bevel) {
  const b = Math.min(bevel, h / 2.2), g = new T.ExtrudeGeometry(shape, {depth: h - 2 * b, bevelEnabled: b > 0, bevelSize: b, bevelThickness: b, bevelOffset: -b, bevelSegments: 4, curveSegments: 24});
  return g.translate(0, 0, -(h - 2 * b) / 2).rotateX(-Math.PI / 2);
}
function outline(p) {
  const pts = p.outline.map(q => V(q[0], q[1]));
  const s = new T.Shape(p.smooth ? new T.CatmullRomCurve3(pts.map(q => new T.Vector3(q.x, q.y, 0)), true).getPoints(pts.length * 12).map(q => V(q.x, q.y)) : pts);
  for (const [x, y, r] of p.holes || []) s.holes.push(new T.Path().absarc(x, y, r, 0, 2 * Math.PI, true));
  return flat(s, p.h, p.bevel ?? p.h * .15);
}
function gear(p) {
  const s = new T.Shape(), n = p.n, d = p.depth ?? p.r * .13, r = p.r, pt = (a, q) => [Math.cos(a) * q, Math.sin(a) * q];
  for (let i = 0; i < n; i++) { const a = i / n * 2 * Math.PI, w = 2 * Math.PI / n;
    [[0, r - d], [.22, r - d], [.36, r], [.62, r], [.76, r - d]].forEach(([f, q], j) => s[i || j ? 'lineTo' : 'moveTo'](...pt(a + f * w, q))); }
  const hole = (x, y, q) => s.holes.push(new T.Path().absarc(x, y, q, 0, 2 * Math.PI, true));
  hole(0, 0, r * .1);
  const k = p.spokes ?? 5, in0 = r * .24, in1 = (r - d) * .8;
  for (let i = 0; i < k; i++) { const a = i / k * 2 * Math.PI, w = 2 * Math.PI / k, g = .16; const h = new T.Path();
    h.absarc(0, 0, in1, a + g, a + w - g, false); h.absarc(0, 0, in0, a + w - g * 2, a + g * 2, true); h.closePath(); s.holes.push(h); }
  return flat(s, p.h, p.h * .16);
}
const SHAPES = {
  box: p => { const [x, y, z] = p.size, g = new T.RoundedBoxGeometry(x, y, z, 5, Math.min(p.bevel ?? Math.min(x, y, z) * .12, Math.min(x, y, z) / 2.01));
    const P = g.attributes.position, N = g.attributes.normal, U = g.attributes.uv;
    for (let i = 0; i < P.count; i++) { const a = Math.abs(N.getX(i)), b = Math.abs(N.getY(i)), c = Math.abs(N.getZ(i)); U.setXY(i, a > b && a > c ? P.getZ(i) : P.getX(i), b >= a && b >= c ? P.getZ(i) : P.getY(i)); }
    return g; },
  cylinder, ring, cushion, strap, gear, outline,
  lathe: p => lathe(p.points, p),
  sphere: p => { const g = new T.SphereGeometry(p.r, 96, 64), U = g.attributes.uv; for (let i = 0; i < U.count; i++) U.setXY(i, U.getX(i) * 6.28 * p.r, U.getY(i) * 3.14 * p.r); return g.scale(1, p.squash ?? 1, 1); },
  tube: p => { const c = new T.CatmullRomCurve3(p.path.map(q => new T.Vector3(...q)), !!p.closed), L = c.getLength(), g = new T.TubeGeometry(c, Math.min(400, p.path.length * 24), p.r, 20, !!p.closed), U = g.attributes.uv;
    for (let i = 0; i < U.count; i++) U.setXY(i, U.getY(i) * 6.28 * p.r, U.getX(i) * L); return g; },
  text: p => new T.PlaneGeometry(p.size * 4, p.size).rotateX(-Math.PI / 2),
};

/* ---------- materials ---------- */
function rng(s) { return () => (s = Math.imul(s ^ s >>> 15, 1 | s) + 0x6D2B79F5 | 0, ((s ^ s >>> 14) >>> 0) / 4294967296); }
const cache = {};
function bump(kind) {                                                // small tiling height maps, drawn once
  if (cache[kind]) return cache[kind];
  const n = 256, c = document.createElement('canvas'), x = c.getContext('2d'), r = rng(7); c.width = c.height = n;
  x.fillStyle = '#808080'; x.fillRect(0, 0, n, n);
  const wrap = f => { for (const a of [-n, 0, n]) for (const b of [-n, 0, n]) { x.save(); x.translate(a, b); f(); x.restore(); } };
  if (kind === 'leather') { x.fillStyle = '#5a5a5a'; x.fillRect(0, 0, n, n); for (let i = 0; i < 900; i++) { const a = r() * n, b = r() * n, q = 4 + r() * 6, v = 120 + r() * 90 | 0; x.globalAlpha = .75; wrap(() => { x.fillStyle = `rgb(${v},${v},${v})`; x.beginPath(); x.ellipse(a, b, q, q * .7, i, 0, 7); x.fill(); }); } }
  if (kind === 'weave') { const m = 16; for (let i = 0; i < n; i += m) for (let j = 0; j < n; j += m) { const o = (i + j) / m % 2, g = o ? x.createLinearGradient(i, 0, i + m, 0) : x.createLinearGradient(0, j, 0, j + m); g.addColorStop(0, '#222'); g.addColorStop(.5, '#eee'); g.addColorStop(1, '#222'); x.fillStyle = g; x.fillRect(i, j, m, m); } }
  if (kind === 'crumple') {                                          // ridges in many directions: creased foil
    const w = Array.from({length: 9}, () => [Math.round(r() * 8 - 4) || 1, Math.round(r() * 8 - 4), r() * 7, .4 + r()]), d = x.getImageData(0, 0, n, n);
    for (let i = 0; i < n * n; i++) { let v = 0, q = 0; for (const [a, b, f, g] of w) { v += g * Math.abs(Math.sin(Math.PI * (a * (i % n) + b * (i / n | 0)) / n + f)); q += g; } d.data[i * 4] = d.data[i * 4 + 1] = d.data[i * 4 + 2] = 255 * v / q; }
    x.putImageData(d, 0, 0);
  }
  if (kind === 'grain') for (let i = 0; i < 9000; i++) { const v = r() * 255 | 0; x.fillStyle = `rgba(${v},${v},${v},.35)`; x.fillRect(r() * n, r() * n, 2, 2); }
  if (kind === 'wood') for (let i = 0; i < n; i++) { const v = 128 + 60 * Math.sin(i * .39) * Math.sin(i * .073) + r() * 50 | 0; x.fillStyle = `rgb(${v},${v},${v})`; x.fillRect(i, 0, 1, n); }
  const t = new T.CanvasTexture(c); t.wrapS = t.wrapT = T.RepeatWrapping; t.anisotropy = 8;
  return cache[kind] = t;
}
/* color, roughness, metalness, extras. tile: how many bump tiles across the whole product */
const KINDS = {
  gold: ['#e2b25c', .2, 1], brass: ['#c9a04e', .3, 1], steel: ['#cfd3d6', .24, 1], copper: ['#d08058', .26, 1], blackmetal: ['#24262a', .34, 1], paintedmetal: ['#888888', .38, .35, {clearcoat: .6, clearcoatRoughness: .25}],
  brushed: ['#c4c8cb', .34, 1, {anisotropy: .85}], sunburst: ['#14603f', .3, .88, {anisotropy: .9, clearcoat: 1, clearcoatRoughness: .04}], foil: ['#e6e9ec', .36, 1, {bump: 'crumple', bumpScale: 9, tile: 2.6}],
  leather: ['#6b3f24', .56, 0, {bump: 'leather', bumpScale: 1.1, tile: 15, sheen: .35, sheenRoughness: .5}], fabric: ['#b9a893', .92, 0, {bump: 'weave', bumpScale: 4, tile: 12, sheen: 1, sheenRoughness: .6}],
  fur: ['#e9dccb', .95, 0], plastic: ['#e8e8e6', .36, 0, {clearcoat: .25, clearcoatRoughness: .3}], gloss: ['#d8d8d8', .16, 0, {clearcoat: 1, clearcoatRoughness: .05}], matte: ['#d5d0c8', .82, 0, {bump: 'grain', bumpScale: .5, tile: 5}],
  silicone: ['#e58f7b', .5, 0, {sheen: .6, sheenRoughness: .4, clearcoat: .15, clearcoatRoughness: .5}], rubber: ['#1f2124', .78, 0, {bump: 'grain', bumpScale: .8, tile: 6}], ceramic: ['#f3efe8', .22, 0, {clearcoat: .8, clearcoatRoughness: .1}],
  wood: ['#a8713f', .55, 0, {bump: 'wood', bumpScale: 1.2, tile: 2, map: 1, clearcoat: .2, clearcoatRoughness: .4}], paper: ['#f3efe6', .95, 0, {bump: 'grain', bumpScale: .4, tile: 6}],
  glass: ['#ffffff', .03, 0, {opacity: .16, transparent: true, clearcoat: 1, clearcoatRoughness: 0, envMapIntensity: 1.6}], liquid: ['#d99a3a', .05, 0, {opacity: .72, transparent: true, clearcoat: 1, clearcoatRoughness: 0}], gem: ['#b01030', .04, .1, {clearcoat: 1, clearcoatRoughness: 0, emissive: .25}],
  glow: ['#ffd9a0', .5, 0, {emissive: 1.6}],
};
function material(m, k) {
  const [c0, rough, metal, x = {}] = KINDS[m.kind] || KINDS.plastic, color = new T.Color(m.color || c0), {bump: b, bumpScale, tile, map, emissive, ...rest} = x;
  const o = new T.MeshPhysicalMaterial({color, roughness: m.rough ?? rough, metalness: metal, side: T.DoubleSide, ...rest});
  if (rest.transparent) { o.depthWrite = false; o.side = T.FrontSide; }
  if (rest.sheen) o.sheenColor = color.clone().lerp(new T.Color('#fff'), .35);
  if (emissive) { o.emissive = color; o.emissiveIntensity = emissive; }
  if (b) { const t = bump(b).clone(); t.repeat.setScalar(k * tile * (m.tile ?? 1) / 2.4); o.bumpMap = t; o.bumpScale = bumpScale; if (map) { o.map = t; o.color.multiplyScalar(1.7); } }
  return o;
}
function sunray(geo) {                                           // a dial: bright rays in two directions, falling to dark at the rim
  geo.computeBoundingBox(); const P = geo.attributes.position, R = geo.boundingBox.max.x, c = [];
  for (let i = 0; i < P.count; i++) { const x = P.getX(i), z = P.getZ(i), r = Math.hypot(x, z) / R, a = Math.atan2(z, x), ray = Math.abs(Math.cos(a + .75)) ** 5, v = mix(.7, .1 + .95 * ray, clamp(r * 1.25)); c.push(v, v, v); }
  geo.setAttribute('color', new T.Float32BufferAttribute(c, 3));
}
function fur(geo, m, k, small) {                                     // shells: each layer keeps only the strands that are still tall enough
  const n = small ? 20 : 34, len = (m.length ?? .07) / k, mat = new T.MeshStandardMaterial({color: m.color || KINDS.fur[0], roughness: 1});
  mat.onBeforeCompile = s => {
    s.uniforms.uLen = {value: len}; s.uniforms.uDen = {value: k * (m.density ?? 78)};
    s.vertexShader = 'attribute float aH;varying float vH;varying vec2 vF;uniform float uLen;\n' + s.vertexShader.replace('#include <begin_vertex>',
      'vH=aH;vF=uv;vec3 curl=vec3(sin(uv.x*uLen*9.+uv.y*3.),0.,cos(uv.y*4.));vec3 transformed=position+normal*uLen*aH+normalize(vec3(.6,-.35,.5)+curl*.45)*uLen*.55*aH*aH;');
    s.fragmentShader = `varying float vH;varying vec2 vF;uniform float uDen;
      float h1(vec2 p){p=fract(p*vec2(123.34,456.21));p+=dot(p,p+45.32);return fract(p.x*p.y);}
      float n1(vec2 p){vec2 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);return mix(mix(h1(i),h1(i+vec2(1,0)),f.x),mix(h1(i+vec2(0,1)),h1(i+vec2(1,1)),f.x),f.y);}\n` + s.fragmentShader.replace('#include <color_fragment>', `#include <color_fragment>
      vec2 g=vF*uDen,c=floor(g),o=vec2(h1(c),h1(c+7.7))-.5;float clump=n1(vF*uDen*.11),tall=(.45+.55*h1(c+3.1))*(.62+.5*clump);
      if(vH>0.){if(vH>tall)discard;if(length(fract(g)-.5-o*.45)>.62*(1.-vH/tall*.85))discard;}
      diffuseColor.rgb*=mix(.42,1.08,vH)*(.86+.26*clump);`);
  };
  const im = new T.InstancedMesh(geo.clone(), mat, n), I = new T.Matrix4();
  im.geometry.setAttribute('aH', new T.InstancedBufferAttribute(new Float32Array(n).map((_, i) => i / (n - 1)), 1));
  for (let i = 0; i < n; i++) im.setMatrixAt(i, I);
  im.frustumCulled = false; im.receiveShadow = true;
  return im;
}
function print(p) {
  const c = document.createElement('canvas'), x = c.getContext('2d'); c.width = 1024; c.height = 256; x.fillRect(0, 0, 1024, 256);
  x.font = `${p.weight ?? 500} 190px ${getComputedStyle($('h1')).fontFamily}`; x.textAlign = 'center'; x.textBaseline = 'middle'; x.direction = 'rtl'; x.fillStyle = '#fff'; x.fillText(p.text, 512, 136, 1000);
  const t = new T.CanvasTexture(c); t.anisotropy = 8; return t;
}

/* ---------- build ---------- */
function build(spec, small) {
  const raw = [], box = new T.Box3(), t = new T.Object3D();
  for (const L of spec.layers) for (const p of L.parts) { const g = SHAPES[p.shape](p); raw.push(g); }
  let i = 0; const place = (p, n) => { const r = p.repeat, a = ((r?.from ?? 0) + (r ? (r.arc ?? 360) / r.n * n : 0)) * RAD, at = p.at || [0, 0, 0], e = (p.rot || [0, 0, 0]).map(v => v * RAD);
    t.position.set(...at); t.rotation.set(...e); t.scale.setScalar(p.scale ?? 1);
    if (r) { t.position.x += r.r ?? 0; t.position.applyAxisAngle(new T.Vector3(0, 1, 0), -a); const q = new T.Quaternion().setFromAxisAngle(new T.Vector3(0, 1, 0), -a); t.quaternion.premultiply(q);
      if (r.center) t.position.add(new T.Vector3(...r.center)); }
    t.updateMatrix(); return t.matrix.clone(); };
  for (const L of spec.layers) for (const p of L.parts) { const g = raw[i++]; g.computeBoundingBox(); for (let n = 0; n < (p.repeat?.n ?? 1); n++) box.union(g.boundingBox.clone().applyMatrix4(place(p, n))); }
  const size = box.getSize(new T.Vector3()), k = 2 / Math.max(size.x, size.y, size.z), mid = box.getCenter(new T.Vector3()), mats = {}, group = new T.Group(), spins = [];
  i = 0;
  const layers = spec.layers.map(L => {
    const g = new T.Group(), inner = new T.Group(); inner.scale.setScalar(k); inner.position.copy(mid).multiplyScalar(-k); g.add(inner); group.add(g);
    for (const p of L.parts) {
      const geo = raw[i++], def = spec.materials[p.mat] || {kind: 'plastic'}, n = p.repeat?.n ?? 1; let m;
      const mat = mats[p.mat] ||= material(def, k); if (def.kind === 'sunburst') { mat.vertexColors = true; sunray(geo); }
      if (p.shape === 'text') { const x = mat.clone(); x.alphaMap = print(p); x.transparent = true; x.side = T.FrontSide; x.polygonOffset = true; x.polygonOffsetFactor = -4; m = new T.Mesh(geo, x); m.applyMatrix4(place(p, 0)); }
      else if (n > 1) { m = new T.InstancedMesh(geo, mat, n); for (let j = 0; j < n; j++) m.setMatrixAt(j, place(p, j)); m.frustumCulled = false; }
      else { m = new T.Mesh(geo, mat); m.applyMatrix4(place(p, 0)); }
      const clear = mat.transparent || p.shape === 'text';
      m.castShadow = !clear; m.receiveShadow = !clear; inner.add(m);
      if (def.kind === 'fur') { const f = fur(geo, def, k, small); f.applyMatrix4(place(p, 0)); inner.add(f); }
      if (p.spin) spins.push([m, p.spin * RAD]);
    }
    return {g, label: L.label};
  });
  return {group, layers, spins};
}
async function fromFile(url) {                                       // a real GLB: its top-level nodes become the layers
  const {scene: s} = await new T.GLTFLoader().loadAsync(url); let n = s; while (n.children.length === 1 && !n.isMesh) n = n.children[0];
  s.updateMatrixWorld(true);
  const box = new T.Box3().setFromObject(s), size = box.getSize(new T.Vector3()), k = 2 / Math.max(size.x, size.y, size.z), mid = box.getCenter(new T.Vector3()), group = new T.Group();
  const kids = (n.isMesh || !n.children.length ? [n] : [...n.children]).map(c => [c, new T.Box3().setFromObject(c).getCenter(new T.Vector3()).y]).sort((a, b) => b[1] - a[1]);
  const layers = kids.map(([c]) => { const g = new T.Group(), inner = new T.Group(), m = c.matrixWorld.clone(); c.removeFromParent(); m.decompose(c.position, c.quaternion, c.scale); inner.add(c); inner.scale.setScalar(k); inner.position.copy(mid).multiplyScalar(-k); g.add(inner); group.add(g); return {g, label: ''}; });
  group.traverse(o => { if (o.isMesh) o.castShadow = o.receiveShadow = true; });
  return {group, layers, spins: []};
}
function cutout(img) {                                               // supplier photo on white: remove only the white that touches the edges
  const s = Math.min(1, 1400 / Math.max(img.width, img.height)), c = document.createElement('canvas'), w = c.width = img.width * s | 0, h = c.height = img.height * s | 0, x = c.getContext('2d', {willReadFrequently: true});
  x.drawImage(img, 0, 0, w, h); const d = x.getImageData(0, 0, w, h), p = d.data, lum = i => Math.min(p[i * 4], p[i * 4 + 1], p[i * 4 + 2]), q = [], hit = new Uint8Array(w * h); let edge = 0, white = 0;
  const add = i => { if (!hit[i] && lum(i) > 236) { hit[i] = 1; q.push(i); } };
  for (let i = 0; i < w; i++) for (const j of [i, (h - 1) * w + i]) { edge++; white += lum(j) > 236; }
  for (let i = 0; i < h; i++) for (const j of [i * w, i * w + w - 1]) { edge++; white += lum(j) > 236; }
  if (white / edge < .9) return {c, cut: false};
  for (let i = 0; i < w; i++) add(i), add((h - 1) * w + i); for (let i = 0; i < h; i++) add(i * w), add(i * w + w - 1);
  while (q.length) { const i = q.pop(), a = i % w; if (a) add(i - 1); if (a < w - 1) add(i + 1); if (i >= w) add(i - w); if (i < w * (h - 1)) add(i + w); }
  for (let i = 0; i < w * h; i++) if (hit[i]) p[i * 4 + 3] = 0; else if (hit[i - 1] || hit[i + 1] || hit[i - w] || hit[i + w]) p[i * 4 + 3] = 130;
  x.putImageData(d, 0, 0); return {c, cut: true};
}
async function fromPhotos(urls) {                                    // no model: the real photos stand in the studio as physical objects
  const group = new T.Group(), layers = [];
  for (const u of urls) {
    const img = new Image(); img.src = u; await img.decode();
    const {c, cut} = cutout(img), t = new T.CanvasTexture(c); t.colorSpace = T.SRGBColorSpace; t.anisotropy = 8;
    const r = c.width / c.height, w = r > 1 ? 2 : 2 * r, h = w / r, g = new T.Group(), m = new T.Mesh(new T.PlaneGeometry(w, h).rotateX(-Math.PI / 2), new T.MeshBasicMaterial({map: t, transparent: cut, alphaTest: cut ? .3 : 0, toneMapped: false, side: T.DoubleSide}));
    if (!cut) { const b = new T.Mesh(new T.RoundedBoxGeometry(w + .09, .06, h + .09, 5, .03), new T.MeshPhysicalMaterial({color: '#fff', roughness: .4, clearcoat: .6})); b.position.y = -.035; b.castShadow = b.receiveShadow = true; g.add(b); }
    m.castShadow = cut; g.add(m); g.position.y = -.12 * layers.length; group.add(g); layers.push({g, label: ''});
  }
  return {group, layers, spins: []};
}

/* ---------- studio ---------- */
function studio(renderer, tint) {                                    // softboxes in a dark room: this is what makes metal look like metal
  const s = new T.Scene(), add = (w, h, x, y, z, v, c = '#fff') => { const m = new T.Mesh(new T.PlaneGeometry(w, h), new T.MeshBasicMaterial({color: new T.Color(c).multiplyScalar(v), side: T.DoubleSide})); m.position.set(x, y, z); m.lookAt(0, 0, 0); s.add(m); };
  s.add(new T.Mesh(new T.SphereGeometry(20, 32, 16), new T.MeshBasicMaterial({color: new T.Color(tint).lerp(new T.Color('#8a8a8a'), .4).multiplyScalar(.2), side: T.BackSide})));
  add(8, 3.4, 0, 9, 2, 8); add(2, 10, -9, 2, 3, 10); add(1.2, 9, 9, 1, 2, 7, '#ffe9cf'); add(4, .9, 4, 6, 8, 5); add(8, 3, 0, -9, 4, .7); add(3, 7, -6, 0, -8, 5, '#dfeaff'); add(9, 3, 2, 5, -9, 3.4);
  const p = new T.PMREMGenerator(renderer), t = p.fromScene(s, .025).texture; p.dispose(); return t;
}

/* ---------- film: frames rendered in Blender. film.json says where the product is in each one ---------- */
async function reel(film, small) {
  const n = film.frames.length, img = [], lite = small || navigator.connection?.saveData, order = [];
  const get = (i, again = 1) => new Promise((ok, no) => { const m = new Image(); m.onload = () => { img[i] = m; ok(); }; m.onerror = () => again ? get(i, 0).then(ok, no) : no(Error('film ' + i)); m.src = `film/${lite ? 's/' : ''}${String(i).padStart(3, '0')}.webp?v=${film.v}`; });
  await get(0);
  for (const gap of [8, 4, 2, 1]) for (let i = gap; i < n; i += gap) if (!order.includes(i)) order.push(i);   // the whole story first, then the frames in between
  const out = {near: null, frame(f) { const k = Math.round(f); for (let d = 0; d < n; d++) for (const i of [k - d, k + d]) if (img[i]) return [img[i], film.frames[i]]; }};
  const next = async () => { while (order.length) { const i = order.shift(); await get(i).then(() => out.near?.(i), () => 0); } };
  out.load = () => { for (let i = 0; i < 5; i++) next(); };
  return out;
}

function lights(canvas, small) {
  const renderer = new T.WebGLRenderer({canvas, alpha: true, antialias: true, powerPreference: 'high-performance'});
  renderer.toneMapping = T.ACESFilmicToneMapping; renderer.shadowMap.enabled = true; renderer.shadowMap.type = T.PCFShadowMap;
  const scene = new T.Scene(), cam = new T.PerspectiveCamera(24, 1, .1, 60), css = getComputedStyle(root); cam.position.z = 9;
  scene.environment = studio(renderer, css.getPropertyValue('--deep').trim() || '#222');
  const key = new T.DirectionalLight('#fff4e4', 1.9); key.position.set(-3.2, 5.2, 5.5); key.castShadow = true; key.shadow.mapSize.setScalar(small ? 1024 : 2048); key.shadow.radius = small ? 6 : 9; key.shadow.bias = -.0004; key.shadow.normalBias = .035;
  Object.assign(key.shadow.camera, {left: -3.4, right: 3.4, top: 3.4, bottom: -3.4, near: .5, far: 18});
  const rim = new T.DirectionalLight(new T.Color(css.getPropertyValue('--accent').trim() || '#fff').lerp(new T.Color('#fff'), .6), 1); rim.position.set(5, 2.5, -4); scene.add(key, key.target, rim);
  return {renderer, scene, cam, key};
}

async function start(live) {
  const spec = JSON.parse($('#model').textContent), story = $('.story'), canvas = $('#stage'), small = Math.min(innerWidth, innerHeight) < 700;
  const film = live ? null : spec.film, tape = film && await reel(film, small);
  const {renderer, scene, cam, key} = film ? {cam: {aspect: 1, position: {z: 9}}} : lights(canvas, small);
  if (document.fonts && !film) await Promise.race([document.fonts.load(`500 40px ${getComputedStyle($('h1')).fontFamily}`, 'א'), new Promise(r => setTimeout(r, 1500))]);

  const made = film ? {layers: film.boxes, spins: []} : spec.file ? await fromFile(spec.file) : spec.photos ? await fromPhotos(spec.photos) : build(spec, small), {group, layers, spins} = made;
  const holder = new T.Group(); scene?.add(holder);

  /* explode: layers spread along the product's own axis, top one first */
  const N = layers.length, B = layers.map(l => film ? new T.Box3(new T.Vector3(...l[0]), new T.Vector3(...l[1])) : new T.Box3().setFromObject(l.g)), all = B.reduce((a, b) => a.clone().union(b)), H = B.map(b => b.max.y - b.min.y);
  const gap = clamp((2 - H.reduce((a, b) => a + b, 0)) / Math.max(1, N - 1), .17, .6), off = []; let y = 0;
  for (let i = 0; i < N; i++) { y -= H[i] / 2; off.push(y - (B[i].max.y + B[i].min.y) / 2); y -= H[i] / 2 + gap; }
  const mean = -(y + gap) / 2; for (let i = 0; i < N; i++) off[i] += mean;
  const floor = new T.Mesh(new T.PlaneGeometry(9, 9).rotateX(-Math.PI / 2), new T.ShadowMaterial({opacity: .3, color: '#000', depthWrite: false})); floor.position.y = all.min.y - .012; floor.receiveShadow = true;
  const units = [new T.Group()]; if (!film) units[0].add(group, floor); holder.add(units[0]);
  const most = Math.max(1, ...$$('#order [name=opt]').map(o => +o.dataset.units || 1));
  for (let i = 1; i < Math.min(most, 4); i++) { const u = new T.Group(); if (!film) u.add(group.clone(true)); u.visible = false; units.push(u); holder.add(u); }

  /* poses. rot: degrees [x, y, z]. box: centre x, centre y, width, height as part of the screen (x from the left) */
  const pose = spec.pose || (spec.photos ? 'face' : all.max.y > .75 ? 'stand' : 'lie');
  const R = {lie: {hero: [38, -28, 6], steps: [[46, -20, 0], [32, 24, 0], [62, -8, 0]], open: [20, -30, 0], dive: [16, -40, 4], buy: [40, -24, 0]},
    stand: {hero: [12, -28, 10], steps: [[8, -22, 0], [14, 26, 0], [4, -50, 0]], open: [14, -28, 0], dive: [18, -60, 12], buy: [8, -20, 0]},
    face: {hero: [76, -4, 24], steps: [[84, 0, 4], [80, 0, -12], [86, 0, 14]], open: [24, -30, 8], dive: [40, -40, 22], buy: [86, 0, 0]}}[pose];
  if (spec.photos) Object.assign(R, {hero: [82, -4, 7], steps: [[86, 0, -3], [80, 0, 4], [88, 0, -2]], open: [80, -6, 0], dive: [70, -8, 8]});
  Object.assign(R, spec.views || {});
  const cut = [0]; if (film) for (const c of film.counts) cut.push(cut.at(-1) + c);   // which frame each scroll stop shows
  let W = 1, Hh = 1, keys = [], vh = 1, last = -1, dirty = true, tall = false;
  const E = new T.Euler(), v3 = new T.Vector3(), Q = r => new T.Quaternion().setFromEuler(E.set(r[0] * RAD, r[1] * RAD, r[2] * RAD, 'ZXY'));
  const slide = i => spec.photos ? (i - (N - 1) / 2) * 1.75 : 0;        // photos spread sideways, parts along their axis
  const fit = (rot, ex, n) => {                                      // the true outline of the product in this pose, so any shape is framed well
    const q = Q(rot), lo = V(1e9, 1e9), hi = V(-1e9, -1e9);
    B.forEach((b, i) => { for (let c = 0; c < 8; c++) { v3.set((c & 1 ? b.max.x : b.min.x) + slide(i) * ex, (c & 2 ? b.max.y : b.min.y) + off[i] * ex * (spec.photos ? 0 : 1), c & 4 ? b.max.z : b.min.z).applyQuaternion(q); lo.min(v3); hi.max(v3); } });
    return {w: (hi.x - lo.x) * (1 + .42 * (n - 1)), h: (hi.y - lo.y) * (1 + .12 * (n - 1)), cx: (hi.x + lo.x) / 2, cy: (hi.y + lo.y) / 2, q};
  };
  const at = (y, name, rot, ex, box, o = {}) => keys.push({zoom: name === 'hero' || name === 'step' ? spec.zoom || 1 : name === 'buy' ? Math.sqrt(spec.zoom || 1) : 1, y, name, rot, ex, box, blur: 0, light: 1, turn: 0, cover: 0, ...o});
  function layout() {
    const w = canvas.clientWidth, h = canvas.clientHeight; if (!w || !h) return;
    tall = w / h < .9; const deepIn = pose === 'face' ? [2.6, 3.4] : [1.35, 1.7]; vh = innerHeight; cam.aspect = w / h;
    if (film) { const d = Math.min(devicePixelRatio, 2); canvas.width = w * d; canvas.height = h * d; } else { renderer.setPixelRatio(Math.min(devicePixelRatio, small ? 1.75 : 2)); renderer.setSize(w, h, false); cam.updateProjectionMatrix(); }
    Hh = 2 * cam.position.z * Math.tan(12 * RAD); W = Hh * cam.aspect; keys = [];
    const box = s => { const e = $(s); if (!e) return null; const r = e.getBoundingClientRect(), t = r.top + scrollY; return {top: t, h: r.height}; };
    const how = box('.steps'), open = box('.open'), dive = box('.dive'), bento = box('.bento'), buy = box('.buy'), n = units.length;
    at(0, 'hero', R.hero, 0, tall ? [.4, .66, 1.25, .66] : [.27, .6, .74, 1.12], {cover: .5, f: 0});
    if (how) { const s = R.steps, m = s.length, b = tall ? [.5, .33, .86, .46] : [.28, .53, .46, .74]; s.forEach((r, i) => at(how.top + i / m * (how.h - vh * .4), 'step', r, 0, b, {turn: .5 + i * .35, f: 1 + i})); at(how.top + how.h - vh * .8, 'step', s[m - 1], 0, b, {turn: 1.4, f: m}); }
    if (open && N > 1) { const b = tall ? [.5, .5, .44, .6] : spec.photos ? [.5, .52, .8, .6] : [.5, .5, .42, .69]; at(open.top + vh * .05, 'open', R.open, .0, b, {turn: 1.6, f: 4}); at(open.top + (open.h - vh) * .6, 'open', R.open, 1, b, {turn: 2.2, f: 5}); at(open.top + (open.h - vh), 'open', R.open, 1, b, {turn: 2.4, f: 5}); }
    if (dive) { const ex = N > 1 && !spec.photos ? .62 : 0; at(dive.top + vh * .1, 'dive', R.dive, ex, [.42, .55, deepIn[0], deepIn[0]], {light: .6, turn: 3.2, cover: 1, f: 6}); at(dive.top + Math.max(vh * .5, dive.h - vh), 'dive', [R.dive[0] + 8, R.dive[1] - 16, R.dive[2]], ex * 1.1, [.36, .46, deepIn[1], deepIn[1]], {light: .45, blur: 4, turn: 3.6, cover: 1, f: 7}); }
    if (bento) at(bento.top + bento.h - vh * .75, 'dive', [R.dive[0] + 14, R.dive[1] - 30, R.dive[2]], N > 1 && !spec.photos ? .75 : 0, [.6, .44, deepIn[1], deepIn[1]], {light: .42, blur: 9, turn: 4.2, cover: 1, f: 8});
    if (buy) { const b = tall ? [.5, .3, .84, .4] : [.27, .54, .44, .68]; at(buy.top - vh * .06, 'buy', R.buy, 0, b, {turn: 5, units: 1, f: 9}); at(buy.top + buy.h, 'buy', R.buy, 0, b, {turn: 5.4, units: 1, f: 9}); }
    keys.sort((a, b) => a.y - b.y); dirty = true;
  }

  const lines = $('.leads'), labels = $$('.parts li'); let px = 0, py = 0, sx = 0, sy = 0, want = 1, shown = 1, view = scrollY;
  const pickUnits = () => { want = clamp(+($('#order [name=opt]:checked')?.dataset.units || 1), 1, units.length); dirty = true; };
  $('#order')?.addEventListener('change', pickUnits); pickUnits(); shown = want;
  if (fine && !calm) addEventListener('pointermove', e => { px = e.clientX / innerWidth - .5; py = e.clientY / innerHeight - .5; dirty = true; }, {passive: true});

  function draw(now) {
    const sc = scrollY; let i = 0; while (i < keys.length - 2 && keys[i + 1].y <= sc) i++;
    const a = keys[i], b = keys[Math.min(i + 1, keys.length - 1)]; let t = b.y > a.y ? clamp((sc - a.y) / (b.y - a.y)) : 0; t = calm ? Math.round(t) : ease(t);
    sx += (px - sx) * .07; sy += (py - sy) * .07; shown += (want - shown) * (calm ? 1 : .12); if (Math.abs(want - shown) < .004) shown = want;
    const F = mix(a.units || 0, b.units || 0, t), ex = mix(a.ex, b.ex, t), cnt = 1 + (shown - 1) * F;
    const fa = fit(a.rot, a.ex, a.units ? shown : 1), fb = fit(b.rot, b.ex, b.units ? shown : 1), size = (k, f) => { const s = [k.box[2] * W / f.w, k.box[3] * Hh / f.h].sort((p, q) => p - q); return mix(s[0], s[1], k.cover * .5) * k.zoom; };
    const S = Math.exp(mix(Math.log(size(a, fa)), Math.log(size(b, fb)), t)), q = fa.q.clone().slerp(fb.q, t);
    holder.quaternion.copy(q).premultiply(new T.Quaternion().setFromEuler(E.set(film ? 0 : sy * .16, film ? 0 : sx * .26, 0))); holder.scale.setScalar(S);
    const X = k => (k.box[0] - .5) * W, Y = k => (.5 - k.box[1]) * Hh;
    holder.position.set(mix(X(a) - fa.cx * S * (1 - a.cover), X(b) - fb.cx * S * (1 - b.cover), t), mix(Y(a) - fa.cy * S * (1 - a.cover), Y(b) - fb.cy * S * (1 - b.cover), t), 0);
    if (film) { paint(mix(cut[a.f], cut[b.f], t), S, cnt, F * .42 * fb.w / (1 + .42 * (shown - 1)), mix(a.light, b.light, t), mix(a.blur, b.blur, t)); return label(ex, a.name === 'open' || b.name === 'open' ? 1 : 0); }
    layers.forEach((l, n) => { if (!spec.photos) l.g.position.y = off[n] * ex; else { l.g.position.x = slide(n) * ex; l.g.position.y = -.12 * n * (1 - ex); l.g.visible = !n || ex > .02; l.g.scale.setScalar(n ? Math.max(.01, Math.min(1, ex * 1.6)) : 1); } });
    units.forEach((u, n) => { const k = clamp(cnt - n); u.visible = n === 0 || k > .01; const c = n - (cnt - 1) / 2, s = n ? ease(k) : 1; u.scale.setScalar(Math.max(.001, s));
      v3.set(c * .42 * fb.w / (1 + .42 * (shown - 1)) * F, 0, 0).applyQuaternion(q.clone().invert()); u.position.copy(v3); if (n) { v3.set(0, -.1 * n, -.5 * n).applyQuaternion(q.clone().invert()); u.position.addScaledVector(v3, F); if (ex > .01) u.visible = false; } });
    floor.visible = ex < .24; floor.material.opacity = .3 * clamp(1 - ex * 4) * clamp(1.6 - S * .3);
    const light = mix(a.light, b.light, t), turn = mix(a.turn, b.turn, t), blur = mix(a.blur, b.blur, t); renderer.toneMappingExposure = 1.02 * light;
    scene.environmentRotation.set(0, turn * .55 + sx * .7, 0); key.position.x = -3.2 + sx * 3;
    if (!calm) for (const [m, s] of spins) { m.rotateY(-s * Math.min(.05, (now - last) / 1000)); }
    canvas.style.filter = blur > .3 ? `blur(${blur.toFixed(1)}px)` : '';
    renderer.render(scene, cam); label(ex, a.name === 'open' || b.name === 'open' ? 1 : 0);
  }
  const ink = film && canvas.getContext('2d'); let shot = null;
  function paint(f, S, cnt, step, light, blur) {                       // the frame is drawn exactly where the 3D product would stand
    shot = tape.frame(f); const [img, [cx, cy, , , side]] = shot, k = canvas.height / Hh, d = side * S * k, x = canvas.width / 2 + (holder.position.x + cx * S + sx * .16) * k, y = canvas.height / 2 - (holder.position.y + cy * S - sy * .1) * k;
    ink.clearRect(0, 0, canvas.width, canvas.height); ink.imageSmoothingQuality = 'high';
    for (let n = units.length - 1; n >= 0; n--) { const z = n ? clamp(cnt - n) : 1, w = d * ease(z) * (1 - .05 * n); if (z > .01) ink.drawImage(img, x + (n - (cnt - 1) / 2) * step * S * k - w / 2, y - .1 * n * S * k - w / 2, w, w); }
    canvas.style.filter = (light < .99 ? `brightness(${light.toFixed(2)}) ` : '') + (blur > .3 ? `blur(${blur.toFixed(1)}px)` : '');
  }
  const project = v => { if (!film) return v.project(cam); v.applyQuaternion(holder.quaternion); const z = 8.2 / (8.2 - v.z), [cx, cy] = shot[1], S = holder.scale.x;   // the camera that took the frames
    v.set(((cx + (v.x - cx) * z) * S + holder.position.x + sx * .16) / W * 2, ((cy + (v.y - cy) * z) * S + holder.position.y - sy * .1) / Hh * 2, 0); return v; };
  function label(ex, on) {                                           // names of the layers, tied to the real parts
    if (!lines || !labels.length) return;
    const cw = canvas.clientWidth, ch = canvas.clientHeight, vis = $('.open').getBoundingClientRect(), show = on && vis.top < ch * .3 && vis.bottom > ch * .8; let d = '';
    lines.setAttribute('viewBox', `0 0 ${cw} ${ch}`); let prev = {l: -99, r: tall ? -99 : $('.open h2').getBoundingClientRect().bottom - 20};
    labels.forEach((li, n) => {
      const L = layers[+li.dataset.layer], k = show ? clamp((ex - .35 - n * .06) * 3.2) : 0; li.style.opacity = k; if (!L || !k) return;
      const right = n % 2 === 0, side = right ? 'r' : 'l', b = B[+li.dataset.layer]; let best = null;
      for (let c = 0; c < 8; c++) { v3.set(c & 1 ? b.max.x : b.min.x, (b.max.y + b.min.y) / 2, c & 4 ? b.max.z : b.min.z).multiplyScalar(.8).setY((b.max.y + b.min.y) / 2 + off[+li.dataset.layer] * ex); if (!film) holder.localToWorld(v3); project(v3); const p = [(v3.x + 1) / 2 * cw, (1 - v3.y) / 2 * ch]; if (!best || (right ? p[0] > best[0] : p[0] < best[0])) best = p; }
      const y = Math.max(best[1], prev[side] + (tall ? 46 : 58)); prev[side] = y; const w = li.offsetWidth, m = tall ? 14 : cw * .08, x = right ? cw - m - w : m;
      li.style.transform = `translate(${x}px,${y - li.offsetHeight - 5}px)`; const from = right ? cw - m : m, end = mix(from, best[0], k);
      d += `M${from} ${y}H${end}`; if (k > .97) d += `M${best[0]} ${best[1]}m-3 0a3 3 0 1 0 6 0a3 3 0 1 0-6 0`; if (Math.abs(y - best[1]) > 1 && k > .97) d += `M${best[0]} ${y}V${best[1]}`;
    });
    $('path', lines).setAttribute('d', d);
  }

  story.classList.add('live'); layout();
  if (film) { tape.near = () => { dirty = true; }; tape.load(); } else if (renderer.compileAsync) await renderer.compileAsync(scene, cam);
  draw(performance.now()); canvas.classList.add('on');
  new ResizeObserver(layout).observe(story); addEventListener('resize', layout);
  let slow = 0, frames = 0, prev = 0;
  const steps = $$('.steps li').map(li => [li, $('.num', li)]);
  return now => {
    const r = story.getBoundingClientRect(), vis = r.bottom > 0 && !document.hidden, moving = view !== scrollY || Math.abs(px - sx) + Math.abs(py - sy) > .002 || want !== shown;
    if (tall) for (const [li, n] of steps) li.style.opacity = clamp((n.getBoundingClientRect().top / vh - .46) * 8); else for (const [li] of steps) li.style.opacity = '';
    if (vis && (dirty || moving || (spins.length && !calm))) { draw(now); dirty = false; view = scrollY;
      if (!film && moving && now - prev < 200 && frames < 60) { slow += now - prev; if (++frames === 60 && slow / 60 > 32) { renderer.setPixelRatio(1); renderer.setSize(canvas.clientWidth, canvas.clientHeight, false); key.shadow.mapSize.setScalar(512); key.shadow.map?.dispose(); key.shadow.map = null; } } }
    last = prev = now;
  };
}

let tick = null;
const loop = t => { lenis?.raf(t); tone(); tick?.(t); requestAnimationFrame(loop); };
requestAnimationFrame(loop);
if (T && $('#model') && root.classList.contains('gl')) start().catch(e => { console.warn('film:', e); return start(true); }).then(f => { tick = f; root.dataset.stage = 'on'; }).catch(e => { console.warn('stage:', e); $('.story').classList.remove('live'); root.classList.remove('gl'); root.dataset.stage = 'off'; });
})();
