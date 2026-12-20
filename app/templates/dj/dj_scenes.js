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

/* soft: fits the calm Flow pool too. All of them play in Upgraded. */
const SCENES = [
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

const TRANSITIONS = ['Crossfade', 'Dissolve', 'Clock wipe', 'Iris', 'Swirl', 'Pixel glitch', 'Zoom punch', 'Shutter', 'Ripple', 'Kaleido fold'];

const COMPOSITE = `
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
uniform sampler2D u_a, u_b, u_prev;
uniform vec2 u_res;
uniform float u_prog, u_type, u_fb, u_zoom, u_rot, u_chroma, u_flash, u_time, u_seed, u_glitch, u_mirror;
mat2 rot(float a){ float c = cos(a), s = sin(a); return mat2(c, -s, s, c); }
float hash(vec2 p){ p = fract(p*vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x*p.y); }
float noise(vec2 p){ vec2 i = floor(p), f = fract(p); f = f*f*(3.0 - 2.0*f);
  return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), f.x), mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), f.x), f.y); }
vec3 A(vec2 uv){ return texture2D(u_a, uv).rgb; }
vec3 B(vec2 uv){ return texture2D(u_b, uv).rgb; }
vec2 aspect(){ return vec2(u_res.x/u_res.y, 1.0); }
vec3 trans(vec2 uv){
  float t = u_prog;
  if (t <= 0.0) return A(uv);
  if (t >= 1.0) return B(uv);
  vec2 c = (uv - 0.5)*aspect();
  if (u_type < 0.5) return mix(A(uv), B(uv), t);
  if (u_type < 1.5){ float n = noise(uv*9.0 + u_seed*40.0)*0.7 + noise(uv*31.0)*0.3; return mix(A(uv), B(uv), smoothstep(t - 0.08, t + 0.08, 1.0 - n)); }
  if (u_type < 2.5){ float a = fract(atan(c.y, c.x)/6.2831853 + 0.25 + u_seed); return mix(A(uv), B(uv), smoothstep(t + 0.01, t - 0.01, a)); }
  if (u_type < 3.5){ float r = length(c); return mix(A(uv), B(uv), smoothstep(t*1.1 + 0.01, t*1.1 - 0.01, r)); }
  if (u_type < 4.5){ float s = sin(t*3.1415927); vec2 ca = rot(t*6.0*(1.0 - length(c)))*c, cb = rot(-(1.0 - t)*6.0*(1.0 - length(c)))*c;
    vec2 ua = ca/aspect() + 0.5, ub = cb/aspect() + 0.5; return mix(A(mix(uv, ua, s)), B(mix(uv, ub, s)), t); }
  if (u_type < 5.5){ float s = sin(t*3.1415927); float cells = mix(400.0, 18.0, s); vec2 q = (floor(uv*cells*aspect()) + 0.5)/(cells*aspect());
    float row = hash(vec2(floor(uv.y*40.0), floor(t*20.0))); q.x += (row - 0.5)*0.15*s*step(0.7, row);
    return mix(A(q), B(q), step(hash(floor(q*30.0) + u_seed), t)); }
  if (u_type < 6.5){ vec2 za = (uv - 0.5)/(1.0 + t*2.5) + 0.5, zb = (uv - 0.5)/(0.4 + 0.6*t) + 0.5; return mix(A(za), B(zb), smoothstep(0.35, 0.65, t)); }
  if (u_type < 7.5){ float k = floor(uv.y*14.0); float dir = mod(k, 2.0) < 1.0 ? uv.x : 1.0 - uv.x; return mix(A(uv), B(uv), step(dir, t*1.25 - 0.12*hash(vec2(k, u_seed)))); }
  if (u_type < 8.5){ float s = sin(t*3.1415927); float r = length(c); vec2 off = c/(r + 1e-4)*sin(r*45.0 - t*25.0)*0.025*s; return mix(A(uv + off), B(uv + off), t); }
  float s = sin(t*3.1415927); float n = 6.0; float a = atan(c.y, c.x), r = length(c);
  a = mod(a, 6.2831853/n); a = abs(a - 3.1415927/n); vec2 k = r*vec2(cos(a), sin(a))/aspect() + 0.5;
  vec2 q = mix(uv, k, s); return mix(A(q), B(q), smoothstep(0.3, 0.7, t));
}
void main(){
  vec2 uv = gl_FragCoord.xy/u_res;
  if (u_mirror > 0.5) uv.x = 0.5 - abs(uv.x - 0.5);
  if (u_glitch > 0.0){ float row = hash(vec2(floor(uv.y*60.0), floor(u_time*24.0))); uv.x += (row - 0.5)*0.08*u_glitch*step(0.85, row); }
  vec2 d = (uv - 0.5)*u_chroma;
  vec3 col = vec3(trans(uv + d).r, trans(uv).g, trans(uv - d).b);
  vec2 pc = rot(u_rot)*((uv - 0.5)*aspect())/u_zoom;
  vec3 prev = texture2D(u_prev, pc/aspect() + 0.5).rgb;
  col = max(col, max(prev*u_fb - 0.025, 0.0));      // trails fade to black, no haze
  col += u_flash;
  vec2 v = (uv - 0.5)*aspect();
  col *= 1.0 - 0.3*dot(v, v);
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
    let comp, copy;
    const scenes = [];
    const failed = [];
    try {
        comp = program(COMPOSITE, ['a', 'b', 'prev', 'res', 'prog', 'type', 'fb', 'zoom', 'rot', 'chroma', 'flash', 'time', 'seed', 'glitch', 'mirror']);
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
        gl, scenes: SCENES.map((s, i) => ({ index: i, name: s.name, soft: s.soft })), transitions: TRANSITIONS.slice(), failed,
        /** f: { a, seedA, b, seedB, prog, trans, transSeed, fx: { fb, zoom, rot, chroma, flash, glitch, mirror }, music, spec, wave } */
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
            gl.useProgram(comp.prog);
            const u = comp.u, fx = f.fx;
            gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, fbos.a.t); gl.uniform1i(u.a, 0);
            gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, inTrans ? fbos.b.t : fbos.a.t); gl.uniform1i(u.b, 1);
            gl.activeTexture(gl.TEXTURE2); gl.bindTexture(gl.TEXTURE_2D, prev.t); gl.uniform1i(u.prev, 2);
            gl.uniform2f(u.res, w, h);
            gl.uniform1f(u.prog, inTrans ? f.prog : 0); gl.uniform1f(u.type, f.trans || 0);
            gl.uniform1f(u.fb, fx.fb); gl.uniform1f(u.zoom, fx.zoom); gl.uniform1f(u.rot, fx.rot); gl.uniform1f(u.chroma, fx.chroma);
            gl.uniform1f(u.flash, fx.flash); gl.uniform1f(u.time, m.time); gl.uniform1f(u.seed, f.transSeed || 0);
            gl.uniform1f(u.glitch, fx.glitch || 0); gl.uniform1f(u.mirror, fx.mirror ? 1 : 0);
            gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
            gl.bindFramebuffer(gl.FRAMEBUFFER, null); gl.viewport(0, 0, canvas.width, canvas.height);
            gl.useProgram(copy.prog);
            gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, out.t); gl.uniform1i(copy.u.src, 0);
            gl.uniform2f(copy.u.res, canvas.width, canvas.height);
            gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
        },
        /** Compile every scene now (tests, and to report the ones a GPU refuses). */
        warmAll() { SCENES.forEach((s, i) => sceneProgram(i)); return failed.slice(); },
    };
}

root.DJScenes = { createRenderer, SCENES: SCENES.map(s => ({ name: s.name, soft: s.soft })), TRANSITIONS: TRANSITIONS.slice() };
})(typeof window !== 'undefined' ? window : globalThis);
