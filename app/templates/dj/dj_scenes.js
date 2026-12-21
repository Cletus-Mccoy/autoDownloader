/* Resident DJ visuals, the WebGL part: a library of scenes, the transitions
 * between them and a post pass (trails, colour split, flash, zoom).
 *
 * Every scene is a small fragment shader `vec3 scene(vec2 p, vec2 uv)` on a
 * shared header of music uniforms: the beat clock, the pulse on each beat, the
 * downbeat flash, bass/mid/high, the energy, the key's colour and the spectrum
 * and waveform as textures. A frame renders the current scene (and during a
 * transition the next one) into textures, then one composite pass blends them
 * with the chosen transition, mixes in the previous frame for trails and adds
 * the post effects. dj_visual.js decides what plays when; this file only draws.
 *
 *   const r = DJScenes.createRenderer(canvas);   // null without WebGL
 *   r.render({ a, b, prog, trans, fx, music });
 */
(function (root) {
'use strict';

const HEADER = `
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
uniform vec2 u_res;
uniform float u_time, u_beat, u_pulse, u_bar, u_bass, u_mid, u_high, u_level, u_energy, u_hue, u_minor, u_seed, u_speed;
uniform sampler2D u_spec, u_wave;
vec3 hsv(float h, float s, float v){ vec3 k = clamp(abs(mod(h*6.0 + vec3(0.0,4.0,2.0), 6.0) - 3.0) - 1.0, 0.0, 1.0); return v*mix(vec3(1.0), k, s); }
mat2 rot(float a){ float c = cos(a), s = sin(a); return mat2(c, -s, s, c); }
float hash(vec2 p){ p = fract(p*vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x*p.y); }
float noise(vec2 p){ vec2 i = floor(p), f = fract(p); f = f*f*(3.0 - 2.0*f);
  return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), f.x), mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), f.x), f.y); }
float fbm(vec2 p){ float v = 0.0, a = 0.5; for (int i = 0; i < 4; i++){ v += a*noise(p); p = p*2.03 + 17.1; a *= 0.5; } return v; }
float spec(float x){ return texture2D(u_spec, vec2(clamp(x, 0.0, 1.0), 0.5)).r; }
float wave(float x){ return texture2D(u_wave, vec2(fract(x), 0.5)).r*2.0 - 1.0; }
`;
const MAIN = `
void main(){
  vec2 uv = gl_FragCoord.xy/u_res;
  vec2 p = (gl_FragCoord.xy - 0.5*u_res)/u_res.y;
  gl_FragColor = vec4(max(scene(p, uv), 0.0), 1.0);
}`;

/* soft: fits the calm Flow pool too. All of them play in Upgraded.
 * energy (0..1, optional): the energy a scene suits best; the director leans on it.
 * Scene packs (dj_scenes_*.js, loaded before this file) add more through
 * window.DJScenePacks: arrays of the same { name, soft, energy, code } objects. */
const BUILTIN = [
{ name: 'Plasma', soft: true, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*(0.15 + 0.6*u_energy);
  p /= 1.0 + 0.08*u_pulse;
  vec2 q = p + 0.35*vec2(sin(p.y*2.3 + t*0.9), cos(p.x*2.1 - t*0.7));
  q += 0.2*vec2(sin(q.y*4.0 - t*1.3), cos(q.x*3.7 + t*1.1))*(0.5 + u_bass);
  float v = 0.25*(sin(q.x*3.0 + t) + sin(q.y*3.4 - t*1.3) + sin((q.x + q.y)*2.6 + t*0.7) + sin(length(q*4.0)*3.0 - t*1.5));
  float band = 0.5 + 0.5*sin(v*9.42 + t*0.5);
  vec3 c = hsv(u_hue + 0.12*v + 0.05*sin(t*0.3), 0.65 + 0.25*u_energy - 0.1*u_minor, 0.1 + 0.75*pow(band, 1.5)*(0.55 + 0.8*u_level));
  c += hsv(u_hue + 0.15, 0.5, 1.0)*0.18*smoothstep(0.92, 1.0, band);
  return c + 0.25*u_pulse*hsv(u_hue + 0.5, 0.35, 1.0)*smoothstep(0.9, 0.0, length(p));
}` },
{ name: 'Tunnel', soft: false, code: `
vec3 scene(vec2 p, vec2 uv){
  float r = length(p), a = atan(p.y, p.x), seg = 6.2831853/6.0;
  a = abs(mod(a + 0.4*sin(u_time*0.3*u_speed), seg) - seg*0.5);
  vec2 q = r*vec2(cos(a), sin(a));
  float depth = 0.32/(r + 0.04) + u_beat;
  float ring = smoothstep(0.1, 0.0, abs(fract(depth) - 0.5) - 0.36 + 0.1*u_bass);
  float s = spec(r*1.1);
  float rays = pow(abs(sin(q.y*11.0 + u_time*0.5)), 16.0 - 10.0*u_high);
  vec3 c = hsv(u_hue + depth*0.04, 0.75 - 0.15*u_minor, 1.0)*ring*(0.25 + 1.3*s)*(0.5 + u_energy);
  c += hsv(u_hue + 0.33, 0.55, 1.0)*rays*0.3*(0.3 + u_mid);
  c += hsv(u_hue + 0.5, 0.2, 1.0)*0.5*u_bar*smoothstep(0.7, 0.0, r);
  return c*(0.35 + 0.65*smoothstep(0.0, 0.35, r));
}` },
{ name: 'Kaleido', soft: false, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.2;
  p *= rot(t*0.3);
  float n = 6.0 + 2.0*floor(u_seed*4.0);
  float a = atan(p.y, p.x), r = length(p);
  a = mod(a, 6.2831853/n); a = abs(a - 3.14159265/n);
  vec2 z = r*vec2(cos(a), sin(a))*(1.4 - 0.2*u_pulse);
  vec3 c = vec3(0.0);
  for (int i = 0; i < 7; i++){
    z = abs(z)/dot(z, z) - vec2(0.85 + 0.12*sin(t), 0.55 + 0.15*u_bass);
    c += hsv(u_hue + float(i)*0.09 + 0.15*r, 0.85, 1.0)*exp(-length(z)*3.2)*0.55;
  }
  c = pow(c, vec3(1.7))*1.8;                                   // deep blacks, bright filaments
  return c*(0.5 + 0.9*u_level + 0.5*u_pulse);
}` },
{ name: 'Warp', soft: true, code: `
vec3 scene(vec2 p, vec2 uv){
  vec3 c = vec3(0.0);
  float sp = u_time*u_speed*(0.25 + 0.9*u_energy) + u_beat*0.05;
  for (int i = 0; i < 5; i++){
    float fi = float(i);
    float z = fract(sp*0.2 + fi*0.2);
    float sc = mix(24.0, 0.6, z);
    vec2 q = p*sc + fi*7.31;
    vec2 id = floor(q), f = fract(q) - 0.5;
    float h = hash(id + fi);
    vec2 o = vec2(hash(id + 1.3), hash(id + 2.7)) - 0.5;
    vec2 d = f - o*0.6;
    vec2 dir = normalize(p + 1e-4);
    float along = dot(d, dir), across = dot(d, vec2(-dir.y, dir.x));
    float star = smoothstep(0.05, 0.0, length(vec2(along*(0.4 - 0.3*z), across)))*step(0.72, h);
    c += hsv(u_hue + h*0.25, 0.35, 1.0)*star*smoothstep(0.0, 0.3, z)*smoothstep(1.0, 0.7, z)*2.5;
  }
  c += hsv(u_hue + 0.5, 0.6, 1.0)*0.12*u_pulse*smoothstep(1.0, 0.0, length(p));
  return c;
}` },
{ name: 'Outrun', soft: false, code: `
vec3 scene(vec2 p, vec2 uv){
  float hor = -0.08;
  vec3 c;
  if (p.y > hor){
    vec2 s = p - vec2(0.0, 0.2);
    float d = length(s);
    float stripes = step(0.45, fract(p.y*24.0 - u_time*0.4));
    float sun = smoothstep(0.31, 0.29, d)*(p.y > 0.22 ? 1.0 : stripes);
    c = mix(hsv(u_hue + 0.78, 0.75, 0.28), hsv(u_hue + 0.62, 0.8, 0.04), clamp((p.y - hor)*1.6, 0.0, 1.0));
    c += hsv(u_hue + 0.06, 0.75, 1.0)*sun*(0.85 + 0.4*u_pulse);
    c += hsv(u_hue + 0.06, 0.7, 1.0)*0.25*exp(-d*4.0);
    float m = spec(abs(uv.x - 0.5)*1.8)*0.3;
    c = mix(c, hsv(u_hue + 0.55, 0.5, 0.35), step(p.y, hor + m)*0.85);
  } else {
    float z = 0.35/(hor - p.y + 0.002);
    vec2 g = vec2(p.x*z, z + u_time*u_speed*(1.0 + 2.5*u_energy) + u_beat*0.25);
    vec2 gl = abs(fract(g) - 0.5);
    float w = 0.02 + 0.01*z;
    float line = smoothstep(w, 0.0, min(gl.x, gl.y*0.8));
    c = hsv(u_hue + 0.85, 0.75, 1.0)*line*(0.55 + 0.9*u_bass)*exp(-0.04*z) + hsv(u_hue + 0.75, 0.8, 0.08);
    c += hsv(u_hue + 0.9, 0.5, 1.0)*u_bar*0.35*exp(-z*0.3);
  }
  return c;
}` },
{ name: 'Spectrum ring', soft: false, code: `
vec3 scene(vec2 p, vec2 uv){
  p *= rot(u_time*0.1*u_speed);
  float r = length(p), a = atan(p.y, p.x)/6.2831853 + 0.5;
  float ax = abs(a*2.0 - 1.0);
  float s = spec(ax*0.9);
  float r0 = 0.2 + 0.04*u_pulse;
  float bar = step(r0, r)*step(r, r0 + 0.04 + s*0.4)*step(0.35, fract(a*120.0));
  vec3 c = hsv(u_hue + ax*0.35, 0.8, 1.0)*bar;
  float w = wave(a);
  c += hsv(u_hue + 0.5, 0.6, 1.0)*0.006/(abs(r - (0.13 + w*0.05)) + 0.006);
  c += hsv(u_hue, 0.5, 1.0)*0.1*(1.0 + 2.0*u_bass)*smoothstep(r0, 0.0, r);
  c += hsv(u_hue + 0.2, 0.6, 1.0)*0.25*u_bar*smoothstep(0.02, 0.0, abs(r - r0 - 0.5*u_bar));
  return c;
}` },
{ name: 'Lava', soft: true, code: `
vec3 scene(vec2 p, vec2 uv){
  float f = 0.0;
  for (int i = 0; i < 7; i++){
    float fi = float(i);
    vec2 c = vec2(0.75*sin(u_time*u_speed*(0.21 + fi*0.05) + fi*1.7), 0.42*cos(u_time*u_speed*(0.17 + fi*0.04) + fi*2.3));
    f += (0.025 + 0.025*u_bass + 0.01*u_pulse)/dot(p - c, p - c);
  }
  float m = smoothstep(0.85, 1.15, f);
  vec3 c = mix(hsv(u_hue + 0.55, 0.6, 0.06 + 0.05*uv.y), hsv(u_hue + 0.03*f, 0.75, 1.0)*(0.6 + 0.5*u_level), m);
  return c + hsv(u_hue + 0.12, 0.5, 1.0)*smoothstep(0.35, 0.0, abs(f - 1.0))*0.35;
}` },
{ name: 'Cells', soft: true, code: `
vec3 scene(vec2 p, vec2 uv){
  vec2 q = p*(3.0 + 2.0*u_seed) + u_time*0.05*u_speed;
  vec2 id = floor(q), f = fract(q);
  float d1 = 8.0, d2 = 8.0; vec2 best = id;
  for (int j = -1; j <= 1; j++) for (int i = -1; i <= 1; i++){
    vec2 g = vec2(float(i), float(j));
    vec2 o = vec2(hash(id + g), hash(id + g + 5.1));
    o = 0.5 + 0.45*sin(u_time*u_speed*0.6 + 6.2831*o);
    float d = length(g + o - f);
    if (d < d1){ d2 = d1; d1 = d; best = id + g; } else if (d < d2){ d2 = d; }
  }
  float edge = smoothstep(0.07, 0.0, d2 - d1);
  float h = hash(best);
  float lit = spec(h*0.8)*1.3;
  vec3 c = hsv(u_hue + h*0.25, 0.6, 0.08 + 0.75*lit*(0.55 + 0.45*u_pulse));
  return c + hsv(u_hue + 0.5, 0.4, 1.0)*edge*(0.35 + u_bass);
}` },
{ name: 'Julia', soft: true, code: `
vec3 scene(vec2 p, vec2 uv){
  vec2 z = rot(u_time*0.05*u_speed)*p*(1.7 - 0.15*u_pulse);
  vec2 c = vec2(-0.76 + 0.18*sin(u_time*u_speed*0.11), 0.12 + 0.14*cos(u_time*u_speed*0.09) + 0.04*u_bass);
  float it = 0.0;
  for (int i = 0; i < 64; i++){
    z = vec2(z.x*z.x - z.y*z.y, 2.0*z.x*z.y) + c;
    if (dot(z, z) > 16.0) break;
    it += 1.0;
  }
  float s = it/64.0;
  return hsv(u_hue + s*0.6 + u_time*0.01, 0.7, sqrt(s))*(0.7 + 0.6*u_level) + hsv(u_hue, 0.3, 1.0)*u_pulse*s*0.35;
}` },
{ name: 'Torus', soft: false, code: `
float sdTorus(vec3 q, vec2 t){ vec2 d = vec2(length(q.xz) - t.x, q.y); return length(d) - t.y; }
float sdOcta(vec3 q, float s){ q = abs(q); return (q.x + q.y + q.z - s)*0.57735; }
float map(vec3 q, float t){
  q.xy *= rot(t*0.7); q.yz *= rot(t*0.5);
  float a = sdTorus(q, vec2(1.0 + 0.2*u_bass, 0.22 + 0.05*u_pulse));
  float b = sdOcta(q, 0.55 + 0.25*u_pulse + 0.2*u_mid);
  float k = 0.35;
  float h = clamp(0.5 + 0.5*(b - a)/k, 0.0, 1.0);
  return mix(b, a, h) - k*h*(1.0 - h);
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.5;
  vec3 ro = vec3(0.0, 0.0, -3.2), rd = normalize(vec3(p, 1.4));
  float d = 0.0, glow = 0.0, hit = 0.0;
  for (int i = 0; i < 56; i++){
    float s = map(ro + rd*d, t);
    glow += 0.02/(0.02 + abs(s));
    if (s < 0.002){ hit = 1.0; break; }
    d += s;
    if (d > 8.0) break;
  }
  vec3 c = hsv(u_hue + 0.6, 0.6, 0.03);
  if (hit > 0.5){
    vec3 pos = ro + rd*d; vec2 e = vec2(0.002, 0.0);
    vec3 n = normalize(vec3(map(pos + e.xyy, t) - map(pos - e.xyy, t), map(pos + e.yxy, t) - map(pos - e.yxy, t), map(pos + e.yyx, t) - map(pos - e.yyx, t)));
    float dif = clamp(dot(n, normalize(vec3(0.6, 0.8, -0.5))), 0.0, 1.0);
    float fres = pow(1.0 - abs(dot(n, rd)), 3.0);
    c = hsv(u_hue + 0.1*n.y, 0.7, 0.25 + 0.75*dif) + hsv(u_hue + 0.5, 0.5, 1.0)*fres*(0.6 + u_high);
  }
  return c + hsv(u_hue + 0.3, 0.6, 1.0)*glow*0.012*(0.6 + u_level);
}` },
{ name: 'Aurora', soft: true, code: `
vec3 scene(vec2 p, vec2 uv){
  vec3 c = hsv(u_hue + 0.62, 0.6, 0.03 + 0.08*uv.y);
  for (int i = 0; i < 5; i++){
    float fi = float(i);
    float y = 0.09*fi - 0.22 + 0.13*sin(p.x*(1.4 + fi*0.3) + u_time*u_speed*(0.18 + fi*0.05)) + 0.12*fbm(vec2(p.x*1.8 + fi*3.0, u_time*0.08*u_speed));
    float d = p.y - y;
    float band = exp(-abs(d)*(7.0 + fi*2.0))*smoothstep(-0.35, 0.15, d + 0.25);
    c += hsv(u_hue + fi*0.07, 0.6, 1.0)*band*0.33*(0.6 + spec(0.08 + fi*0.15)*1.6);
  }
  float star = step(0.995, hash(floor(uv*vec2(320.0, 180.0))))*smoothstep(0.0, 0.4, p.y);
  return c + star*0.6*(0.5 + 0.5*sin(u_time*3.0 + uv.x*50.0));
}` },
{ name: 'Hex grid', soft: false, code: `
float hexd(vec2 g){ g = abs(g); return max(dot(g, normalize(vec2(1.0, 1.7320508))), g.x); }
vec3 scene(vec2 p, vec2 uv){
  vec2 q = p*(4.0 + 3.0*u_seed);
  q.y += u_time*u_speed*0.25;
  vec2 r = vec2(1.0, 1.7320508), h = r*0.5;
  vec2 a = mod(q, r) - h, b = mod(q - h, r) - h;
  vec2 g = dot(a, a) < dot(b, b) ? a : b;
  vec2 id = q - g;
  float d = hexd(g);
  float wv = sin(length(id)*0.8 - u_beat*1.5707963);
  float lit = smoothstep(0.55, 1.0, wv)*(0.35 + u_bass);
  vec3 c = hsv(u_hue + 0.4*hash(id), 0.7, 1.0)*lit*0.7;
  c += hsv(u_hue, 0.5, 1.0)*smoothstep(0.035, 0.0, 0.5 - d)*(0.35 + u_pulse);
  return c;
}` },
{ name: 'Neon scope', soft: true, code: `
vec3 scene(vec2 p, vec2 uv){
  vec3 c = vec3(0.0);
  for (int i = 0; i < 4; i++){
    float fi = float(i);
    float y = wave(uv.x*0.9 + fi*0.11)*(0.22 + 0.2*u_level) + (fi - 1.5)*0.06*(0.3 + u_pulse);
    float d = abs(p.y - y);
    c += hsv(u_hue + fi*0.1, 0.7, 1.0)*(0.0035/(d + 0.0035))*0.45;
  }
  vec2 g = abs(fract(p*8.0) - 0.5);
  c += hsv(u_hue + 0.5, 0.5, 1.0)*0.05*smoothstep(0.02, 0.0, min(g.x, g.y));
  return c*(0.8 + 0.4*u_pulse);
}` },
{ name: 'Ink', soft: true, code: `
vec3 scene(vec2 p, vec2 uv){
  vec2 q = p*1.6;
  float t = u_time*u_speed*0.12;
  vec2 w = vec2(fbm(q + t), fbm(q + vec2(5.2, 1.3) - t));
  vec2 w2 = vec2(fbm(q + 3.0*w + vec2(1.7, 9.2) + t*0.5), fbm(q + 3.0*w + vec2(8.3, 2.8)));
  float f = fbm(q + 3.0*w2 + u_bass*0.6);
  vec3 c = mix(hsv(u_hue + 0.6, 0.6, 0.04), hsv(u_hue, 0.7, 0.95), clamp(f*f*2.2, 0.0, 1.0));
  c = mix(c, hsv(u_hue + 0.15, 0.5, 1.0), clamp(length(w2)*0.5, 0.0, 1.0)*0.45);
  return c*(0.55 + 0.8*u_level + 0.25*u_pulse);
}` },
{ name: 'Strobe bars', soft: false, code: `
vec3 scene(vec2 p, vec2 uv){
  float n = 16.0;
  float x = floor(uv.x*n);
  float h = hash(vec2(x, floor(u_beat)));
  float s = spec(x/n);
  float on = step(1.0 - s*1.1, uv.y)*step(uv.y, s*1.1) + step(0.82, h)*u_pulse;
  vec3 c = hsv(u_hue + x/n*0.4 + 0.1*floor(u_beat/4.0), 0.75, 1.0)*clamp(on, 0.0, 1.0)*(0.4 + 0.8*u_level);
  float gap = smoothstep(0.0, 0.08, fract(uv.x*n))*smoothstep(1.0, 0.92, fract(uv.x*n));
  return c*gap + hsv(u_hue, 0.3, 1.0)*0.25*u_bar;
}` },
{ name: 'Rings', soft: true, code: `
vec3 scene(vec2 p, vec2 uv){
  vec3 c = vec3(0.0);
  for (int i = 0; i < 6; i++){
    float fi = float(i);
    vec2 o = 0.35*vec2(sin(u_time*u_speed*(0.13 + fi*0.03) + fi*2.1), cos(u_time*u_speed*(0.11 + fi*0.04) + fi*1.3));
    float r = length(p - o);
    float rr = fract(r*3.0 - u_beat*0.25 - fi*0.17);
    c += hsv(u_hue + fi*0.06, 0.6, 1.0)*smoothstep(0.06, 0.0, abs(rr - 0.5))*exp(-r*2.0)*(0.35 + 0.6*spec(fi/6.0));
  }
  return c*(0.7 + 0.5*u_pulse);
}` },
];
const SCENES = BUILTIN.concat(...((root.DJScenePacks || []).map(p => (Array.isArray(p) ? p : (p && p.scenes) || []))))
    .filter((s, i, all) => s && s.name && s.code && all.findIndex(x => x.name === s.name) === i);

// Index 0 must stay the crossfade (Flow uses only that one); the order matches u_type in COMPOSITE.
const TRANSITIONS = ['Crossfade', 'Dissolve', 'Clock wipe', 'Iris', 'Swirl', 'Pixel glitch', 'Zoom punch', 'Shutter', 'Ripple', 'Kaleido fold',
    'Smear warp', 'Burn', 'Displace morph', 'Tile flip', 'Doorway', 'Liquid drip', 'Static burst', 'RGB slide', 'Spiral wipe', 'Zoom blur', 'Beat steps'];

const COMPOSITE = `
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
uniform sampler2D u_a, u_b, u_prev;
uniform vec2 u_res;
uniform float u_prog, u_type, u_fb, u_zoom, u_rot, u_chroma, u_flash, u_time, u_seed, u_glitch, u_mirror, u_beat, u_pulse;
uniform float u_quad, u_kal, u_kaln, u_hue, u_huerot, u_bloom, u_vhs, u_edge, u_poster, u_grain, u_vig;
mat2 rot(float a){ float c = cos(a), s = sin(a); return mat2(c, -s, s, c); }
float hash(vec2 p){ p = fract(p*vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x*p.y); }
float noise(vec2 p){ vec2 i = floor(p), f = fract(p); f = f*f*(3.0 - 2.0*f);
  return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), f.x), mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), f.x), f.y); }
vec3 A(vec2 uv){ return texture2D(u_a, uv).rgb; }
vec3 B(vec2 uv){ return texture2D(u_b, uv).rgb; }
float luma(vec3 c){ return dot(c, vec3(0.299, 0.587, 0.114)); }
vec2 aspect(){ return vec2(u_res.x/u_res.y, 1.0); }
// TTYPE (0..20) is set per compiled program (#define in front), so a frame only runs its own transition.
vec3 trans(vec2 uv){
  float t = u_prog;
  if (t <= 0.0) return A(uv);
  if (t >= 1.0) return B(uv);
  vec2 c = (uv - 0.5)*aspect();
#if TTYPE == 0
  { return mix(A(uv), B(uv), t); }
#elif TTYPE == 1
  { float n = noise(uv*9.0 + u_seed*40.0)*0.7 + noise(uv*31.0)*0.3; return mix(A(uv), B(uv), smoothstep(t - 0.08, t + 0.08, 1.0 - n)); }
#elif TTYPE == 2
  { float a = fract(atan(c.y, c.x)/6.2831853 + 0.25 + u_seed); return mix(A(uv), B(uv), smoothstep(t + 0.01, t - 0.01, a)); }
#elif TTYPE == 3
  { float r = length(c); return mix(A(uv), B(uv), smoothstep(t*1.1 + 0.01, t*1.1 - 0.01, r)); }
#elif TTYPE == 4
  { float s = sin(t*3.1415927); vec2 ca = rot(t*6.0*(1.0 - length(c)))*c, cb = rot(-(1.0 - t)*6.0*(1.0 - length(c)))*c;
    vec2 ua = ca/aspect() + 0.5, ub = cb/aspect() + 0.5; return mix(A(mix(uv, ua, s)), B(mix(uv, ub, s)), t); }
#elif TTYPE == 5
  { float s = sin(t*3.1415927); float cells = mix(400.0, 18.0, s); vec2 q = (floor(uv*cells*aspect()) + 0.5)/(cells*aspect());
    float row = hash(vec2(floor(uv.y*40.0), floor(t*20.0))); q.x += (row - 0.5)*0.15*s*step(0.7, row);
    return mix(A(q), B(q), step(hash(floor(q*30.0) + u_seed), t)); }
#elif TTYPE == 6
  { vec2 za = (uv - 0.5)/(1.0 + t*2.5) + 0.5, zb = (uv - 0.5)/(0.4 + 0.6*t) + 0.5; return mix(A(za), B(zb), smoothstep(0.35, 0.65, t)); }
#elif TTYPE == 7
  { float k = floor(uv.y*14.0); float dir = mod(k, 2.0) < 1.0 ? uv.x : 1.0 - uv.x; return mix(A(uv), B(uv), step(dir, t*1.25 - 0.12*hash(vec2(k, u_seed)))); }
#elif TTYPE == 8
  { float s = sin(t*3.1415927); float r = length(c); vec2 off = c/(r + 1e-4)*sin(r*45.0 - t*25.0)*0.025*s; return mix(A(uv + off), B(uv + off), t); }
#elif TTYPE == 9
  { float s = sin(t*3.1415927); float n = 6.0; float a = atan(c.y, c.x), r = length(c);
  a = mod(a, 6.2831853/n); a = abs(a - 3.1415927/n); vec2 k = r*vec2(cos(a), sin(a))/aspect() + 0.5;
  vec2 q = mix(uv, k, s); return mix(A(q), B(q), smoothstep(0.3, 0.7, t)); }
#elif TTYPE == 10
  { // Smear warp: a front sweeps across, both pictures stretched along it
    float s = sin(t*3.1415927);
    float ang = floor(u_seed*4.0)*1.5707963 + 0.35;
    vec2 dir = vec2(cos(ang), sin(ang)), per = vec2(-dir.y, dir.x);
    float x = dot(c, dir)/0.9 + 0.5, front = t*1.5 - 0.25 + 0.08*(noise(vec2(dot(c, per)*14.0, u_seed*20.0)) - 0.5);
    float m = smoothstep(front + 0.12, front - 0.12, x);
    vec2 da = dir/aspect()*0.22*smoothstep(front + 0.45, front, x)*s, db = dir/aspect()*0.22*smoothstep(front - 0.45, front, x)*s;
    return mix(A(uv - da), B(uv + db), m); }
#elif TTYPE == 11
  { // Burn: the old picture chars away along a glowing edge
    float s = sin(t*3.1415927);
    float n = noise(uv*5.0*aspect() + u_seed*30.0)*0.65 + noise(uv*17.0*aspect())*0.35;
    float e = t*1.2 - 0.1, d = n - e;
    vec3 col = mix(B(uv), A(uv)*smoothstep(0.0, 0.08, d), step(0.0, d));
    float g = exp(-abs(d)*38.0)*s;
    return col + (vec3(1.6, 0.55, 0.12)*g + vec3(1.0, 0.9, 0.6)*exp(-abs(d)*120.0)*s)*1.2; }
#elif TTYPE == 12
  { // Displace morph: each picture's light pushes the other one around
    float s = sin(t*3.1415927);
    float la = luma(A(uv)), lb = luma(B(uv));
    vec2 oa = vec2(la - 0.4, lb - 0.4)*0.16*t, ob = vec2(lb - 0.4, la - 0.4)*0.16*(1.0 - t);
    return mix(A(uv + oa*vec2(1.0, -1.0)), B(uv - ob), smoothstep(0.25, 0.75, t + 0.25*(lb - la))); }
#elif TTYPE == 13
  { // Tile flip: tiles turn over in a wave
    float s = sin(t*3.1415927);
    vec2 g = uv*vec2(10.0*u_res.x/u_res.y, 10.0); vec2 cell = floor(g), f = fract(g) - 0.5;
    float wave = (cell.x + cell.y)/(10.0*u_res.x/u_res.y + 10.0);
    if (u_seed > 0.5) wave = length(cell - vec2(5.0*u_res.x/u_res.y, 5.0))/9.0;
    float ph = clamp(t*1.7 - wave*0.7 + 0.05*hash(cell + u_seed), 0.0, 1.0);
    float w = abs(cos(ph*3.1415927));
    vec3 back = mix(A(uv), B(uv), ph)*0.22*(1.0 - w);   // a dim glimpse behind a tile that stands on its edge
    if (abs(f.x) > 0.5*w + 0.02) return back;
    vec2 q = (cell + 0.5 + vec2(f.x/max(w, 0.04), f.y))/vec2(10.0*u_res.x/u_res.y, 10.0);
    vec3 col = ph < 0.5 ? A(q) : B(q);
    return mix(back, col*(0.5 + 0.5*w), smoothstep(0.5*w + 0.02, 0.5*w - 0.02, abs(f.x)))
      + vec3(0.6, 0.7, 1.0)*exp(-abs(abs(f.x) - 0.5*w)*120.0)*(1.0 - w)*0.6; }
#elif TTYPE == 14
  { // Doorway: the old picture splits from the centre and slides away
    float s = sin(t*3.1415927);
    float open = t*t*(3.0 - 2.0*t)*0.52;
    float x = u_seed < 0.5 ? uv.x - 0.5 : uv.y - 0.5;
    vec2 sh = u_seed < 0.5 ? vec2(open*sign(x), 0.0) : vec2(0.0, open*sign(x));
    vec2 zb = (uv - 0.5)/(0.82 + 0.18*t) + 0.5;
    float seam = exp(-abs(abs(x) - open)*90.0)*s;
    vec3 col = abs(x) < open ? B(zb)*(0.6 + 0.4*t) : A(uv - sh);
    return col + vec3(0.9, 0.95, 1.0)*seam*0.9; }
#elif TTYPE == 15
  { // Liquid drip: the new picture runs down from the top in drops
    float s = sin(t*3.1415927);
    float col1 = noise(vec2(uv.x*9.0, u_seed*17.0))*0.55 + noise(vec2(uv.x*31.0, u_seed*5.0))*0.25;
    float h = t*1.55 - col1*0.6;
    float edge = (1.0 - uv.y) - h;
    float m = smoothstep(0.012, -0.012, edge);
    vec2 wob = vec2(0.0, 0.03*s*smoothstep(0.15, 0.0, abs(edge)));
    vec3 col = mix(A(uv), B(uv + wob), m);
    return col + vec3(0.7, 0.85, 1.0)*exp(-abs(edge + 0.012)*160.0)*s*0.8; }
#elif TTYPE == 16
  { // Static burst: snow and rolling bars at the cut
    float s = sin(t*3.1415927);
    float k = s*s; float row = floor(uv.y*u_res.y*0.5);
    float j = (hash(vec2(row, floor(u_time*30.0))) - 0.5)*0.06*k;
    vec3 col = mix(A(uv + vec2(j, 0.0)), B(uv + vec2(j, 0.0)), smoothstep(0.45, 0.55, t));
    float snow = hash(floor(uv*u_res*0.5) + fract(u_time*13.7)*91.0);
    float bars = 0.6 + 0.4*sin(uv.y*18.0 - u_time*14.0);
    return mix(col, vec3(snow)*bars*0.9, smoothstep(0.15, 0.9, k)*0.85); }
#elif TTYPE == 17
  { // RGB slide: the new picture slides in, its colours a little apart
    float s = sin(t*3.1415927);
    float dir = u_seed < 0.5 ? 1.0 : -1.0;
    float x = dir > 0.0 ? uv.x : 1.0 - uv.x;
    vec3 pos = clamp(vec3(t*1.15, t*1.15 - 0.07, t*1.15 - 0.14), 0.0, 1.0);
    pos = pos*pos*(3.0 - 2.0*pos);
    vec3 o = vec3(0.0);
    vec3 pa = A(uv + vec2(dir*0.3*t, 0.0));
    o.r = x < pos.r ? B(uv + vec2(dir*(1.0 - pos.r)*0.25, 0.0)).r : pa.r;
    o.g = x < pos.g ? B(uv + vec2(dir*(1.0 - pos.g)*0.25, 0.0)).g : pa.g;
    o.b = x < pos.b ? B(uv + vec2(dir*(1.0 - pos.b)*0.25, 0.0)).b : pa.b;
    return o; }
#elif TTYPE == 18
  { // Spiral wipe
    float s = sin(t*3.1415927);
    float a = fract(atan(c.y, c.x)/6.2831853 + u_seed), r = length(c)/0.95;
    float v = (a + 3.0*r)/4.0;
    return mix(A(uv), B(uv), smoothstep(t + 0.015, t - 0.015, v*1.0 - 0.05)); }
#elif TTYPE == 19
  { // Zoom blur: rushes into the centre and out the other side
    float s = sin(t*3.1415927);
    vec2 d = (uv - 0.5); vec3 a = vec3(0.0), b = vec3(0.0);
    for (int i = 0; i < 6; i++){ float k = float(i)/6.0; a += A(0.5 + d*(1.0 - 0.35*s*k)); b += B(0.5 + d*(1.0 - 0.35*s*k)); }
    return mix(a/6.0, b/6.0, smoothstep(0.35, 0.65, t))*(1.0 + 0.4*s); }
#else
  { float s = sin(t*3.1415927);
// Beat steps: four strips flip one per quarter of the change (on the beat), each with a flash
  float q4 = t*4.0, st = floor(q4), fr = smoothstep(0.0, 0.22, fract(q4));
  float axis = u_seed < 0.5 ? uv.x : uv.y;
  float k = floor(axis*4.0);
  float rank = mod(k*(u_seed < 0.25 || u_seed > 0.75 ? 1.0 : 3.0) + floor(u_seed*8.0), 4.0);
  float on = step(rank, st - 1.0) + step(abs(rank - st), 0.5)*fr;
  float flash = step(abs(rank - st), 0.5)*(1.0 - fr)*0.5 + 0.15*u_pulse*step(abs(rank - st), 0.5);
  return mix(A(uv), B(uv), clamp(on, 0.0, 1.0)) + flash; }
#endif
}
vec3 hueRot(vec3 c, float a){ vec3 k = vec3(0.57735); float co = cos(a);
  return c*co + cross(k, c)*sin(a) + k*dot(k, c)*(1.0 - co); }
// bloom and edge glow sample the scenes 8 times each, so they are compiled in only when in use (POST_BLOOM, POST_EDGE)
vec3 mixAB(vec2 uv){ return u_prog <= 0.0 ? A(uv) : mix(A(uv), B(uv), clamp(u_prog, 0.0, 1.0)); }
void main(){
  vec2 uv = gl_FragCoord.xy/u_res;
  if (u_mirror > 0.5) uv.x = 0.5 - abs(uv.x - 0.5);
  // geometric post: mirror quad and kaleidoscope
  if (u_quad > 0.0) uv = mix(uv, 0.25 + abs(uv - 0.5), u_quad);
  if (u_kal > 0.0){ vec2 c = (uv - 0.5)*aspect(); float seg = 6.2831853/max(u_kaln, 2.0);
    float a = mod(atan(c.y, c.x) + u_time*0.08, seg); a = abs(a - 0.5*seg); float r = length(c);
    uv = mix(uv, r*vec2(cos(a), sin(a))/aspect() + 0.5, u_kal); }
  if (u_vhs > 0.0){ float roll = fract(u_time*0.13);
    uv.x += u_vhs*(0.003*sin(uv.y*40.0 + u_time*5.0) + 0.04*exp(-abs(uv.y - roll)*60.0)*(hash(vec2(floor(uv.y*90.0), floor(u_time*20.0))) - 0.5)); }
  if (u_glitch > 0.0){ float row = hash(vec2(floor(uv.y*60.0), floor(u_time*24.0))); uv.x += (row - 0.5)*0.08*u_glitch*step(0.85, row); }
  vec2 d = (uv - 0.5)*u_chroma + vec2(0.006*u_vhs, 0.0);
  vec3 col = vec3(trans(uv + d).r, trans(uv).g, trans(uv - d).b);
  vec2 pc = rot(u_rot)*((uv - 0.5)*aspect())/u_zoom;
  vec3 prev = texture2D(u_prev, pc/aspect() + 0.5).rgb;
  col = max(col, max(prev*u_fb - 0.025, 0.0));      // trails fade to black, no haze
  col += u_flash;
  vec2 v = (uv - 0.5)*aspect();
  // colour post
  if (u_hue > 0.0) col = mix(col, max(hueRot(col, u_huerot), 0.0), u_hue);
#if POST_BLOOM
  if (u_bloom > 0.0){ vec3 g = vec3(0.0); vec2 px = 1.0/aspect();
    for (int i = 0; i < 8; i++){ float a = float(i)*0.785398 + 0.3; float r = mod(float(i), 2.0) < 0.5 ? 0.018 : 0.04;
      g += max(mixAB(uv + vec2(cos(a), sin(a))*r*px) - 0.5, 0.0); }
    col += g*0.22*u_bloom; }
#endif
#if POST_EDGE
  if (u_edge > 0.0){ vec2 e = 1.5/u_res;
    float gx = luma(mixAB(uv + vec2(e.x, 0.0))) - luma(mixAB(uv - vec2(e.x, 0.0)));
    float gy = luma(mixAB(uv + vec2(0.0, e.y))) - luma(mixAB(uv - vec2(0.0, e.y)));
    float ed = smoothstep(0.03, 0.25, length(vec2(gx, gy)));
    vec3 tint = normalize(col + 0.08)*1.7;
    col = col*(1.0 - 0.55*u_edge) + tint*ed*u_edge; }
#endif
  if (u_poster > 0.0){ vec3 p = floor(col*5.0 + 0.5)/5.0; col = mix(col, p, u_poster); }
  if (u_vhs > 0.0){ float sl = 0.5 + 0.5*sin(gl_FragCoord.y*3.1415927);
    col = mix(col, vec3(luma(col))*vec3(1.05, 0.95, 1.1), 0.18*u_vhs)*(1.0 - 0.28*u_vhs*sl);
    col += (hash(gl_FragCoord.xy*0.5 + fract(u_time*9.0)*50.0) - 0.5)*0.05*u_vhs; }
  if (u_grain > 0.0){ float g = hash(gl_FragCoord.xy + fract(u_time*7.13)*113.0) - 0.5; col += g*0.13*u_grain*(0.4 + luma(col)); }
  float vig = 0.3 + u_vig*(0.5 + 0.9*u_pulse);
  col *= max(1.0 - vig*dot(v, v), 0.0);
  gl_FragColor = vec4(col, 1.0);
}`;
const COPY = `precision mediump float; uniform sampler2D u_src; uniform vec2 u_res;
void main(){ vec3 c = texture2D(u_src, gl_FragCoord.xy/u_res).rgb; gl_FragColor = vec4(1.0 - exp(-c*1.6), 1.0); }`;
const VERT = 'attribute vec2 p; void main(){ gl_Position = vec4(p, 0.0, 1.0); }';

function createRenderer(canvas) {
    let gl = null;
    try { gl = canvas.getContext('webgl', { antialias: false, alpha: false, preserveDrawingBuffer: true }); } catch (e) { gl = null; }
    if (!gl) return null;
    const compile = (type, src) => {
        const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
        if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) { const m = gl.getShaderInfoLog(s); gl.deleteShader(s); throw new Error(m); }
        return s;
    };
    const vs = compile(gl.VERTEX_SHADER, VERT);
    const program = (fsrc, names) => {
        const prog = gl.createProgram();
        gl.attachShader(prog, vs); gl.attachShader(prog, compile(gl.FRAGMENT_SHADER, fsrc));
        gl.bindAttribLocation(prog, 0, 'p');
        gl.linkProgram(prog);
        if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog));
        const u = {};
        for (const n of names) u[n] = gl.getUniformLocation(prog, 'u_' + n);
        return { prog, u };
    };
    const SCENE_U = ['res', 'time', 'beat', 'pulse', 'bar', 'bass', 'mid', 'high', 'level', 'energy', 'hue', 'minor', 'seed', 'speed', 'spec', 'wave'];
    let copy;
    // Composite programs: one per transition (bloom/edge as cheap runtime switches) and four for the time between
    // changes (crossfade code, bloom and edge compiled in only when used). All are compiled and drawn once in the
    // background over the first seconds (warmStep), so a first change never stalls a frame; warmAll does it at once.
    const COMP_U = ['a', 'b', 'prev', 'res', 'prog', 'type', 'fb', 'zoom', 'rot', 'chroma', 'flash', 'time', 'seed', 'glitch', 'mirror', 'beat', 'pulse',
        'quad', 'kal', 'kaln', 'hue', 'huerot', 'bloom', 'vhs', 'edge', 'poster', 'grain', 'vig'];
    const comps = {};
    const compFor = (type, bloom, edge) => {
        const key = type + ':' + (bloom ? 1 : 0) + (edge ? 1 : 0);
        if (comps[key] !== undefined) return comps[key];
        try { comps[key] = program(`#define TTYPE ${type}\n#define POST_BLOOM ${bloom ? 1 : 0}\n#define POST_EDGE ${edge ? 1 : 0}\n` + COMPOSITE, COMP_U); }
        catch (e) {
            comps[key] = null; failed.push('transition ' + TRANSITIONS[type] + (bloom ? '+bloom' : '') + (edge ? '+edge' : ''));
            if (root.console) console.warn('DJ visuals: transition', TRANSITIONS[type], 'off:', e.message || e);
        }
        return comps[key];
    };
    const compKeys = [[0, false, false], [0, true, false], [0, false, true], [0, true, true]].concat(TRANSITIONS.map((t, i) => [i, true, true]));
    let warmed = 1, frameNo = 0;
    const warmStep = () => {             // compile + one 1x1 draw (some drivers finish compiling at the first draw)
        if (warmed >= compKeys.length || !fbos) return;
        const c = compFor(...compKeys[warmed++]);
        if (!c) return;
        gl.bindFramebuffer(gl.FRAMEBUFFER, fbos.b.f); gl.viewport(0, 0, 1, 1); gl.useProgram(c.prog);
        gl.uniform2f(c.u.res, w, h); gl.uniform1f(c.u.prog, 0.5); gl.uniform1f(c.u.zoom, 1);
        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
        gl.bindFramebuffer(gl.FRAMEBUFFER, null); gl.viewport(0, 0, canvas.width, canvas.height);   // leave the canvas bound for readPixels
    };
    const scenes = [];
    const failed = [];
    try {
        comps['0:00'] = program('#define TTYPE 0\n#define POST_BLOOM 0\n#define POST_EDGE 0\n' + COMPOSITE, COMP_U);
        copy = program(COPY, ['src', 'res']);
    } catch (e) {
        if (root.console) console.warn('DJ visuals: WebGL off,', e.message || e);
        return null;
    }
    // Scenes compile on first use, so opening the window stays quick.
    const sceneProgram = i => {
        if (scenes[i] !== undefined) return scenes[i];
        try { scenes[i] = program(HEADER + SCENES[i].code + MAIN, SCENE_U); }
        catch (e) { scenes[i] = null; failed.push(SCENES[i].name); if (root.console) console.warn('DJ visuals: scene', SCENES[i].name, 'off:', e.message || e); }
        return scenes[i];
    };
    const buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    const tex1d = () => {
        const t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.LUMINANCE, 1, 1, 0, gl.LUMINANCE, gl.UNSIGNED_BYTE, new Uint8Array([0]));
        return t;
    };
    const specTex = tex1d(), waveTex = tex1d();
    let w = 0, h = 0, fbos = null;
    const target = () => {
        const t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        const f = gl.createFramebuffer(); gl.bindFramebuffer(gl.FRAMEBUFFER, f);
        gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t, 0);
        return { t, f };
    };
    const ensure = () => {
        if (fbos && w === canvas.width && h === canvas.height) return;
        if (fbos) for (const x of Object.values(fbos)) { gl.deleteTexture(x.t); gl.deleteFramebuffer(x.f); }
        w = canvas.width; h = canvas.height;
        fbos = { a: target(), b: target(), p0: target(), p1: target() };
        for (const k of ['p0', 'p1']) { gl.bindFramebuffer(gl.FRAMEBUFFER, fbos[k].f); gl.clearColor(0, 0, 0, 1); gl.clear(gl.COLOR_BUFFER_BIT); }
    };
    let flip = false;
    const drawScene = (i, into, m, seed) => {
        const s = sceneProgram(i);
        gl.bindFramebuffer(gl.FRAMEBUFFER, into.f); gl.viewport(0, 0, w, h);
        if (!s) { gl.clearColor(0, 0, 0, 1); gl.clear(gl.COLOR_BUFFER_BIT); return; }
        gl.useProgram(s.prog);
        const u = s.u;
        gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, specTex); gl.uniform1i(u.spec, 0);
        gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, waveTex); gl.uniform1i(u.wave, 1);
        gl.uniform2f(u.res, w, h);
        gl.uniform1f(u.time, m.time); gl.uniform1f(u.beat, m.beat); gl.uniform1f(u.pulse, m.pulse); gl.uniform1f(u.bar, m.bar);
        gl.uniform1f(u.bass, m.bass); gl.uniform1f(u.mid, m.mid); gl.uniform1f(u.high, m.high); gl.uniform1f(u.level, m.level);
        gl.uniform1f(u.energy, m.energy); gl.uniform1f(u.hue, m.hue); gl.uniform1f(u.minor, m.minor);
        gl.uniform1f(u.seed, seed); gl.uniform1f(u.speed, m.speed);
        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    };
    return {
        gl, scenes: SCENES.map((s, i) => ({ index: i, name: s.name, soft: !!s.soft, energy: s.energy == null ? 0.5 : s.energy, kind: s.kind || null })), transitions: TRANSITIONS.slice(), failed,
        /** f: { a, seedA, b, seedB, prog, trans, transSeed, fx: { fb, zoom, rot, chroma, flash, glitch, mirror,
         *  quad, kal, kalN, hue, hueRot, bloom, vhs, edge, poster, grain, vig (optional post effects) }, music, spec, wave } */
        render(f) {
            ensure();
            const m = f.music;
            gl.bindTexture(gl.TEXTURE_2D, specTex);
            if (f.spec) gl.texImage2D(gl.TEXTURE_2D, 0, gl.LUMINANCE, f.spec.length, 1, 0, gl.LUMINANCE, gl.UNSIGNED_BYTE, f.spec);
            gl.bindTexture(gl.TEXTURE_2D, waveTex);
            if (f.wave) gl.texImage2D(gl.TEXTURE_2D, 0, gl.LUMINANCE, f.wave.length, 1, 0, gl.LUMINANCE, gl.UNSIGNED_BYTE, f.wave);
            const inTrans = f.b != null && f.prog > 0 && f.prog < 1;
            drawScene(f.prog >= 1 && f.b != null ? f.b : f.a, fbos.a, m, f.prog >= 1 && f.b != null ? f.seedB : f.seedA);
            if (inTrans) drawScene(f.b, fbos.b, m, f.seedB);
            const prev = flip ? fbos.p1 : fbos.p0, out = flip ? fbos.p0 : fbos.p1;
            flip = !flip;
            gl.bindFramebuffer(gl.FRAMEBUFFER, out.f); gl.viewport(0, 0, w, h);
            const fx = f.fx, bl = (fx.bloom || 0) > 0, ed = (fx.edge || 0) > 0;
            const comp = (inTrans ? compFor(f.trans | 0, true, true) : compFor(0, bl, ed)) || comps['0:00'];
            gl.useProgram(comp.prog);
            const u = comp.u;
            gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, fbos.a.t); gl.uniform1i(u.a, 0);
            gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, inTrans ? fbos.b.t : fbos.a.t); gl.uniform1i(u.b, 1);
            gl.activeTexture(gl.TEXTURE2); gl.bindTexture(gl.TEXTURE_2D, prev.t); gl.uniform1i(u.prev, 2);
            gl.uniform2f(u.res, w, h);
            gl.uniform1f(u.prog, inTrans ? f.prog : 0); gl.uniform1f(u.type, f.trans || 0);
            gl.uniform1f(u.fb, fx.fb); gl.uniform1f(u.zoom, fx.zoom); gl.uniform1f(u.rot, fx.rot); gl.uniform1f(u.chroma, fx.chroma);
            gl.uniform1f(u.flash, fx.flash); gl.uniform1f(u.time, m.time); gl.uniform1f(u.seed, f.transSeed || 0);
            gl.uniform1f(u.glitch, fx.glitch || 0); gl.uniform1f(u.mirror, fx.mirror ? 1 : 0);
            gl.uniform1f(u.beat, m.beat || 0); gl.uniform1f(u.pulse, m.pulse || 0);
            // post effects (Upgraded; Flow only a whisper of grain or bloom), each 0..1, eased by the director
            gl.uniform1f(u.quad, fx.quad || 0); gl.uniform1f(u.kal, fx.kal || 0); gl.uniform1f(u.kaln, fx.kalN || 6);
            gl.uniform1f(u.hue, fx.hue || 0); gl.uniform1f(u.huerot, fx.hueRot || 0); gl.uniform1f(u.bloom, fx.bloom || 0);
            gl.uniform1f(u.vhs, fx.vhs || 0); gl.uniform1f(u.edge, fx.edge || 0); gl.uniform1f(u.poster, fx.poster || 0);
            gl.uniform1f(u.grain, fx.grain || 0); gl.uniform1f(u.vig, fx.vig || 0);
            gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
            gl.bindFramebuffer(gl.FRAMEBUFFER, null); gl.viewport(0, 0, canvas.width, canvas.height);
            gl.useProgram(copy.prog);
            gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, out.t); gl.uniform1i(copy.u.src, 0);
            gl.uniform2f(copy.u.res, canvas.width, canvas.height);
            gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
            if (++frameNo > 20 && frameNo % 4 === 0) warmStep();
        },
        /** Compile every scene now (tests, and to report the ones a GPU refuses). */
        warmAll() { SCENES.forEach((s, i) => sceneProgram(i)); ensure(); while (warmed < compKeys.length) warmStep(); return failed.slice(); },
    };
}

root.DJScenes = { createRenderer, HEADER, MAIN, SCENES: SCENES.map(s => ({ name: s.name, soft: !!s.soft, energy: s.energy == null ? 0.5 : s.energy, kind: s.kind || null })), TRANSITIONS: TRANSITIONS.slice() };
})(typeof window !== 'undefined' ? window : globalThis);
