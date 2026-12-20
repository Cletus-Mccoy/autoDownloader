/* Resident DJ visuals: scene pack "trippy". Each scene is { name, soft, energy, code };
 * see dj_scenes.js for the shader header (music uniforms, helpers) every scene gets.
 *
 * Psychedelic scenes: a looping Mandelbrot dive, a Droste spiral, breathing walls, a mandala
 * that grows on the beat, a hyperbolic Poincare disk, flame-like orbit glow, melting colour,
 * a third eye, impossible cubes, a chromatic tunnel, a 90s rave pattern, a mushroom glow forest,
 * the flower of life, liquid chrome and a hyperspace of light facets.
 * All shaders written for this pack. Helper names start with "tr" (unique across packs). */
(function (root) {
'use strict';
(root.DJScenePacks = root.DJScenePacks || []).push([

{ name: 'Deep zoom', soft: false, energy: 0.7, code: `
vec3 scene(vec2 p, vec2 uv){
  // one dive per 16 beats: the cut back to the wide view lands on the downbeat
  float ph = u_beat/16.0;
  float k = floor(u_seed*3.0);
  vec2 tgt = k < 0.5 ? vec2(-0.743643, 0.131826) : (k < 1.5 ? vec2(-0.101096, 0.956286) : vec2(-1.250660, 0.020120));
  float zoom = 1.6*exp(-ph*5.2);
  vec2 c = tgt + rot(ph*2.5 + u_time*0.04)*p*zoom;
  vec2 z = vec2(0.0); float it = 0.0, m2 = 0.0;
  for (int i = 0; i < 64; i++){
    z = vec2(z.x*z.x - z.y*z.y, 2.0*z.x*z.y) + c;
    m2 = dot(z, z);
    if (m2 > 256.0) break;
    it += 1.0;
  }
  float sm = it - log2(max(log2(max(m2, 1.0001)), 0.0001));
  float band = 0.5 + 0.5*cos(sm*0.45 - u_beat*1.5707963);
  vec3 col = hsv(u_hue + 0.04*sm - u_beat*0.03125 - 0.05*u_minor, 0.8, 1.0)*(0.08 + 0.95*pow(band, 1.6));
  col *= smoothstep(0.0, 6.0, sm)*(0.6 + 0.6*u_level + 0.3*u_pulse);
  if (it > 63.5) col = hsv(u_hue + 0.5, 0.6, 0.015 + 0.04*u_bass);
  return col + hsv(u_hue + 0.1, 0.4, 1.0)*0.25*u_bar*(1.0 - ph);
}` },

{ name: 'Droste spiral', soft: false, energy: 0.6, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.35 + 0.15*u_pulse;
  float r = length(p) + 1e-4, a = atan(p.y, p.x);
  float ls = log(4.0);
  float al = atan(ls/6.2831853);
  vec2 z = rot(al)*vec2(log(r), a)/cos(al);
  z.x -= t*ls;
  float n = floor(z.x/ls);
  float u = z.x - n*ls;
  vec2 q = exp(u)*vec2(cos(z.y), sin(z.y));
  float sq = max(abs(q.x), abs(q.y));
  float frame = smoothstep(0.08, 0.0, abs(sq - 2.0));
  float inner = 0.5 + 0.5*cos(atan(q.y, q.x)*10.0 + t*2.0 + n);
  float outer = 0.5 + 0.5*cos(length(q)*9.0 - t*3.0);
  float pat = sq < 2.0 ? pow(inner, 3.0) : pow(outer, 4.0)*0.8;
  vec3 c = hsv(u_hue + n*0.11 - 0.05*u_minor, 0.8, 1.0)*pat*(0.3 + 0.5*spec(fract(n*0.17)*0.8));
  c += hsv(u_hue + 0.5 + n*0.11, 0.6, 1.0)*frame*(0.6 + 0.6*u_bass);
  c *= (0.6 + 0.5*u_level)*smoothstep(0.0, 0.08, r);
  return c + hsv(u_hue, 0.3, 1.0)*0.2*u_bar*frame;
}` },

{ name: 'Breathing walls', soft: true, energy: 0.35, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.12;
  float br = 1.0 - 0.1*u_bass - 0.04*u_level;
  vec2 q = p*br*2.2;
  vec2 w = vec2(fbm(q + t), fbm(q + vec2(5.2, 1.3) - t));
  vec2 w2 = vec2(fbm(q + 3.0*w + vec2(1.7, 9.2) + t*0.5), fbm(q + 3.0*w + vec2(8.3, 2.8) - t*0.4));
  float v = fbm(q + 2.5*w2);
  float veins = pow(0.5 + 0.5*sin(v*30.0 + t*3.0), 6.0);
  vec3 c = hsv(u_hue + 0.35*(v - 0.5) + 0.15*w.x - 0.04*u_minor, 0.75, 0.05 + 0.65*smoothstep(0.35, 0.75, v));
  c += hsv(u_hue + 0.45 + 0.2*w2.y, 0.6, 1.0)*veins*0.5*(0.5 + 0.6*u_level);
  return c*(0.75 + 0.35*u_level)*smoothstep(1.1, 0.3, length(p));
}` },

{ name: 'Mandala bloom', soft: false, energy: 0.75, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.2;
  float r = length(p), a = atan(p.y, p.x);
  float n = 6.0 + 2.0*mod(floor(u_beat/4.0), 4.0);
  float grow = floor(u_beat) + smoothstep(0.0, 0.35, fract(u_beat));
  float L = r*8.0 - grow;
  float li = floor(L), lf = fract(L);
  float nn = n*(1.0 + mod(li, 2.0));
  float petal = abs(cos(a*nn*0.5 + li*0.7 + t*(mod(li, 2.0) - 0.5)));
  float shape = 0.25 + 0.7*pow(petal, 1.5);
  float fill = smoothstep(shape, shape - 0.06, lf);
  float rim = smoothstep(0.05, 0.0, abs(lf - shape));
  vec3 c = hsv(u_hue + li*0.09 - 0.05*u_minor, 0.85, 1.0)*fill*(0.25 + 0.6*petal)*(0.6 + 0.7*spec(fract(li*0.11)*0.8));
  c += hsv(u_hue + li*0.09 + 0.5, 0.5, 1.0)*rim*0.7;
  c *= (0.6 + 0.5*u_level)*smoothstep(0.85, 0.15, r);
  c += hsv(u_hue + 0.1, 0.4, 1.0)*(0.6 + 0.8*u_pulse)*smoothstep(0.06, 0.0, r);
  return c + hsv(u_hue + 0.5, 0.4, 1.0)*0.15*u_bar;
}` },

{ name: 'Poincare disk', soft: false, energy: 0.55, code: `
vec2 trCdiv(vec2 a, vec2 b){ return vec2(a.x*b.x + a.y*b.y, a.y*b.x - a.x*b.y)/dot(b, b); }
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.2;
  vec2 z = p*2.15;
  float r0 = length(z);
  vec3 c = hsv(u_hue + 0.6, 0.6, 0.015);
  c += hsv(u_hue + 0.5, 0.6, 1.0)*0.004/(abs(r0 - 1.0) + 0.004)*0.3*(0.6 + u_bass);
  if (r0 >= 1.0) return c;
  float A = 3.14159265/(5.0 + floor(u_seed*3.0)), B = 3.14159265/4.0;
  float cc = cos(B)/sqrt(cos(A)*cos(A) - sin(B)*sin(B)), rc = sqrt(cc*cc - 1.0);
  vec2 w = (0.32 + 0.12*u_bass)*vec2(cos(t*1.3), sin(t*0.9));
  z = rot(t*0.6)*z;
  z = trCdiv(z - w, vec2(1.0, 0.0) - vec2(w.x*z.x + w.y*z.y, w.x*z.y - w.y*z.x));
  vec2 nrm = vec2(-sin(A), cos(A));
  float flips = 0.0, inv = 0.0;
  for (int i = 0; i < 40; i++){
    bool ch = false;
    if (z.y < 0.0){ z.y = -z.y; flips += 1.0; ch = true; }
    float dn = dot(z, nrm);
    if (dn > 0.0){ z -= 2.0*dn*nrm; flips += 1.0; ch = true; }
    vec2 dc = z - vec2(cc, 0.0);
    float l2 = dot(dc, dc);
    if (l2 < rc*rc){ z = vec2(cc, 0.0) + dc*rc*rc/l2; flips += 1.0; inv += 1.0; ch = true; }
    if (!ch) break;
  }
  float par = mod(flips, 2.0);
  float scale = 1.0 - r0*r0;
  float edge = abs(length(z - vec2(cc, 0.0)) - rc);
  float sub = min(z.y, abs(dot(z, nrm)));
  vec3 tc = hsv(u_hue + 0.07*inv + 0.12*par - 0.05*u_minor, 0.75, 0.2 + 0.55*par);
  tc *= 0.6 + 0.6*spec(fract(inv*0.13)*0.8);
  tc += hsv(u_hue + 0.5, 0.4, 1.0)*smoothstep(0.03, 0.0, edge)*(0.6 + 0.8*u_pulse);
  tc += hsv(u_hue + 0.25, 0.5, 1.0)*smoothstep(0.012, 0.0, sub)*0.3;
  return c + tc*smoothstep(0.0, 0.08, scale)*(0.6 + 0.5*u_level);
}` },

{ name: 'Fractal flame', soft: false, energy: 0.65, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.15;
  vec2 z = p*1.8;
  vec2 cst = vec2(0.35*sin(t*1.3), 0.3*cos(t*0.9)) + 0.08*u_bass;
  vec3 acc = vec3(0.0);
  for (int i = 0; i < 9; i++){
    float fi = float(i);
    float r2 = dot(z, z);
    float s = sin(r2*0.5 + t), co = cos(r2*0.5 + t);
    z = vec2(z.x*s - z.y*co, z.x*co + z.y*s);
    z = sin(z*1.3 + vec2(t*0.7, -t*0.5))*1.2;
    z = rot(0.7 + 0.25*sin(t*0.4) + 0.15*u_pulse)*z + cst;
    float d = abs(z.y - 0.3*sin(z.x*2.5 + fi));
    acc += hsv(u_hue + fi*0.035 + 0.15*z.x - 0.05*u_minor, 0.75, 1.0)*exp(-d*14.0)*0.2;
  }
  vec3 c = log(1.0 + acc*2.2)*0.9;
  c *= 0.6 + 0.6*u_level + 0.3*u_pulse;
  return c + hsv(u_hue + 0.5, 0.4, 1.0)*0.12*u_bar*smoothstep(0.8, 0.0, length(p));
}` },

{ name: 'Melting colour', soft: true, energy: 0.3, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.08;
  vec2 q = p*1.5;
  vec2 w = vec2(fbm(q*1.2 + t), fbm(q*1.2 - t + 4.0));
  q += 1.5*w + vec2(0.0, -t*2.0);
  vec2 w2 = vec2(fbm(q + vec2(t*0.7, 2.0)), fbm(q + vec2(7.0, -t*0.5)));
  q += 1.2*w2;
  float v = fbm(q*0.8 + t*0.3);
  float hue = u_hue + 0.8*(v - 0.5) + 0.25*(w.x - 0.5) + 0.08*sin(t*3.0) - 0.04*u_minor;
  vec3 c = hsv(hue, 0.85, 0.08 + 0.7*smoothstep(0.3, 0.75, v));
  c += hsv(hue + 0.1, 0.3, 1.0)*smoothstep(0.02, 0.0, abs(v - 0.62))*0.25;
  return c*(0.7 + 0.4*u_level);
}` },

{ name: 'Third eye', soft: false, energy: 0.7, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  float r = length(p), a = atan(p.y, p.x);
  vec3 c = hsv(u_hue + 0.62, 0.7, 0.015);
  c += hsv(u_hue + 0.5, 0.7, 1.0)*pow(0.5 + 0.5*cos(a*12.0 + t*0.4), 10.0)*exp(-r*2.5)*0.35;
  float rings = smoothstep(0.08, 0.0, abs(fract(r*5.0 - u_beat*0.5) - 0.5) - 0.4);
  c += hsv(u_hue + r*0.6 - 0.05*u_minor, 0.8, 1.0)*rings*0.25*smoothstep(0.25, 0.4, r)*(0.5 + u_bass);
  // the lid closes once every 8 beats
  float mb = mod(u_beat, 8.0);
  float db = min(mb, 8.0 - mb);
  float op = 1.0 - 0.95*exp(-db*db*18.0);
  float ex = p.x/0.55;
  float lidh = 0.24*max(1.0 - ex*ex, 0.0)*op;
  float inEye = smoothstep(0.0, 0.008, lidh - abs(p.y));
  vec2 ic = vec2(0.08*sin(t*0.7), 0.03*sin(t*1.1));
  vec2 d = p - ic;
  float ri = length(d), ai = atan(d.y, d.x);
  float ir = 0.155, pr = 0.035 + 0.04*u_bass + 0.01*u_pulse;
  vec3 eye = hsv(u_hue + 0.5, 0.15, 0.55)*(1.0 - r*1.2);
  float fib = fbm(vec2(cos(ai), sin(ai))*3.0 + vec2(ri*14.0 - t*0.5, 0.0));
  float kal = 0.5 + 0.5*cos(ai*16.0 + sin(ri*40.0 - t*3.0)*2.0);
  vec3 iris = hsv(u_hue + ri*2.5 + fib*0.25, 0.85, 0.25 + 0.75*fib*kal)*(0.7 + 0.5*u_level);
  iris *= smoothstep(ir, ir - 0.02, ri)*0.85 + 0.15;
  eye = mix(eye, iris, smoothstep(ir + 0.004, ir - 0.004, ri));
  eye = mix(eye, vec3(0.0), smoothstep(pr + 0.004, pr - 0.004, ri));
  eye += vec3(0.8)*smoothstep(0.018, 0.012, length(d - vec2(-0.04, 0.04)));
  c = mix(c, eye, inEye);
  c += hsv(u_hue + 0.15, 0.6, 1.0)*0.003/(abs(abs(p.y) - lidh) + 0.003)*0.5*step(abs(ex), 1.0);
  return c + hsv(u_hue + 0.3, 0.5, 1.0)*0.15*u_bar;
}` },

{ name: 'Impossible cubes', soft: false, energy: 0.6, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.25;
  vec2 q = p*6.0 + vec2(t*1.3, t*0.75);
  vec2 rr = vec2(1.0, 1.7320508), hh = rr*0.5;
  vec2 ga = mod(q, rr) - hh, gb = mod(q - hh, rr) - hh;
  vec2 g = dot(ga, ga) < dot(gb, gb) ? ga : gb;
  vec2 id = q - g;
  float ang = atan(g.y, g.x);
  float face = ang > 0.5235988 && ang < 2.6179939 ? 0.0 : (ang >= 2.6179939 || ang < -1.5707963 ? 1.0 : 2.0);
  // the shading rotates every 4 beats, so the cubes flip between up and down
  float flip = mod(floor(u_beat/4.0), 3.0);
  float sh = mod(face + flip, 3.0);
  float lum = sh < 0.5 ? 0.85 : (sh < 1.5 ? 0.45 : 0.16);
  float h = hash(floor(id*2.0 + 0.5));
  vec3 c = hsv(u_hue + 0.04*(id.x + id.y) + 0.1*h - 0.05*u_minor, 0.7, lum)*(0.55 + 0.5*u_level);
  float on = step(0.82, fract(h + floor(u_beat)*0.618));
  c += hsv(u_hue + 0.5, 0.6, 1.0)*on*u_pulse*0.6*lum;
  float hexd = max(abs(g.x), dot(abs(g), vec2(0.5, 0.8660254)));
  float e1 = abs(dot(g, vec2(-0.5, 0.8660254))) + step(dot(g, vec2(0.8660254, 0.5)), 0.0);
  float e2 = abs(dot(g, vec2(0.5, 0.8660254))) + step(dot(g, vec2(-0.8660254, 0.5)), 0.0);
  float e3 = abs(g.x) + step(0.0, g.y);
  float ed = min(min(e1, e2), min(e3, abs(hexd - 0.5)));
  c = mix(c, hsv(u_hue + 0.15, 0.4, 1.0)*(0.5 + 0.6*u_bass), smoothstep(0.035, 0.0, ed));
  return c*smoothstep(1.2, 0.3, length(p)) + hsv(u_hue, 0.3, 1.0)*0.12*u_bar;
}` },

{ name: 'Chroma tunnel', soft: false, energy: 0.85, code: `
float trTun(vec2 p, float off, float t){
  float r = length(p), a = atan(p.y, p.x);
  float seg = 6.2831853/6.0;
  float ap = mod(a + t*0.2, seg) - seg*0.5;
  float rp = r*cos(ap)/cos(seg*0.5);
  float rr = mix(r, rp, 0.5 + 0.5*sin(t*0.3));
  float depth = 0.45/(rr + 0.02) + t*(1.0 + 2.0*u_energy) + u_beat*0.5 + off;
  float ring = smoothstep(0.41 - 0.06*u_bass, 0.49, abs(fract(depth) - 0.5));
  float sp = spec(fract(depth*0.1)*0.8);
  return ring*(0.3 + 1.2*sp)*smoothstep(0.0, 0.3, r);
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  float off = 0.04 + 0.12*u_pulse + 0.06*u_bar;
  vec2 pr = rot(0.15*sin(t*0.4))*p;
  float k1 = trTun(pr*(1.0 + off*0.3), -off, t);
  float k2 = trTun(pr, 0.0, t);
  float k3 = trTun(pr*(1.0 - off*0.3), off, t);
  vec3 c = hsv(u_hue - 0.05*u_minor, 0.85, 1.0)*k1 + hsv(u_hue + 0.333, 0.85, 1.0)*k2 + hsv(u_hue + 0.667, 0.85, 1.0)*k3;
  c *= 0.4 + 0.5*u_level;
  return c + hsv(u_hue + 0.5, 0.3, 1.0)*0.3*u_bar*smoothstep(0.5, 0.0, length(p));
}` },

{ name: 'Rave acid', soft: false, energy: 0.9, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  float bt = floor(u_beat);
  float sh = mod(bt, 3.0)*0.333;
  vec3 ca = hsv(u_hue + sh - 0.04*u_minor, 0.9, 0.7), cb = hsv(u_hue + sh + 0.5, 0.9, 0.06);
  float zz = fract((p.y + abs(fract(p.x*4.0) - 0.5)*0.3)*6.0 - u_beat*0.5);
  float zs = smoothstep(0.47, 0.53, zz);
  float r = length(p), a = atan(p.y, p.x);
  float sr = 0.34 + 0.05*u_pulse + 0.03*u_bass;
  float sp = smoothstep(0.45, 0.55, fract(a/6.2831853*3.0 + log(r + 0.001)*1.8 - t*0.8 - u_beat*0.25));
  float inS = smoothstep(sr + 0.005, sr - 0.005, r);
  vec3 c = mix(mix(cb, ca*0.6, zs), mix(ca, cb, sp), inS);
  vec2 hq = p*22.0;
  float dd = length(fract(hq) - 0.5);
  float hd = smoothstep(0.02, 0.0, dd - 0.35*spec(fract(abs(floor(hq.x))*0.045)));
  c = mix(c, hsv(u_hue + sh + 0.25, 0.8, 0.8), hd*(1.0 - inS)*step(0.5, mod(bt, 2.0))*0.7);
  c += hsv(u_hue + sh + 0.15, 0.6, 1.0)*smoothstep(0.012, 0.0, abs(r - sr))*0.9;
  c *= 0.65 + 0.4*u_level;
  return c + vec3(0.25)*u_bar;
}` },

{ name: 'Shroom glow', soft: true, energy: 0.35, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.15;
  vec3 c = mix(hsv(u_hue + 0.7, 0.7, 0.07), hsv(u_hue + 0.62, 0.8, 0.01), uv.y);
  vec2 sg = p*40.0;
  c += vec3(0.5)*step(0.985, hash(floor(sg)))*smoothstep(0.2, 0.0, length(fract(sg) - 0.5))*smoothstep(-0.1, 0.3, p.y);
  float breathe = 0.5 + 0.5*sin(u_time*u_speed*0.6);
  for (int L = 0; L < 3; L++){
    float fl = float(L);
    float sc = 2.6 - fl*0.8;
    float x = p.x*sc + t*(0.3 + fl*0.25) + fl*13.0;
    float cell = floor(x);
    float lx = fract(x) - 0.5;
    float h = hash(vec2(cell, fl));
    float ly = (p.y + 0.5 - 0.16 + fl*0.07)*sc;
    float fog = 0.35 + 0.32*fl;
    float lift = 0.05*sin(u_time*0.5 + h*6.0);
    if (h > 0.2){
      float sh = 0.3 + 0.45*h;
      float sw = 0.045*(0.6 + 0.6*h);
      float stem = step(abs(lx - 0.04*sin(ly*4.0 + h*6.0)), sw)*step(0.0, ly)*step(ly, sh);
      vec2 rad = vec2(0.26 + 0.14*h, 0.15 + 0.07*h);
      vec2 cq = vec2(lx, ly - sh)/rad;
      float cl = length(cq);
      float cap = step(cl, 1.0)*step(-0.25, cq.y);
      vec3 capc = hsv(u_hue + h*0.35 + fl*0.06 - 0.04*u_minor, 0.75, 0.3 + 0.35*(0.5*breathe + 0.5*u_bass));
      float spots = smoothstep(0.17, 0.12, length(fract(cq*2.2 + h*3.0) - 0.5));
      capc += hsv(u_hue + h*0.35 + 0.5, 0.4, 1.0)*spots*0.3*(0.6 + 0.5*spec(h*0.7));
      c += capc*0.25*exp(-max(cl - 1.0, 0.0)*4.0)*fog;
      if (stem > 0.5) c = hsv(u_hue + 0.1, 0.25, 0.18)*fog;
      if (cap > 0.5) c = capc*fog*(1.0 - 0.4*smoothstep(0.0, -0.25, cq.y));
    }
    if (ly < 0.0) c = hsv(u_hue + 0.6, 0.6, 0.02 + 0.02*fl);
  }
  c += hsv(u_hue + 0.5, 0.4, 0.2)*exp(-(p.y + 0.42)*7.0)*(0.6 + 0.4*breathe);
  vec2 spg = vec2(p.x*9.0, p.y*9.0 - u_time*u_speed*0.4);
  float spore = step(0.9, hash(floor(spg)))*smoothstep(0.15, 0.0, length(fract(spg) - 0.5 - 0.2*sin(spg.y + floor(spg.x))));
  return c + hsv(u_hue + 0.3, 0.5, 1.0)*spore*0.5;
}` },

{ name: 'Flower of life', soft: true, energy: 0.4, code: `
float trLifeD(vec2 p, float R){
  float d = 10.0;
  for (int j = -2; j <= 2; j++) for (int i = -2; i <= 2; i++){
    vec2 cc = R*vec2(float(i) + float(j)*0.5, float(j)*0.8660254);
    if (length(cc) < 2.05*R) d = min(d, abs(length(p - cc) - R));
  }
  return min(d, abs(length(p) - 3.0*R));
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.1;
  float R = 0.12*(1.0 + 0.05*sin(t*2.0) + 0.04*u_level);
  vec3 c = hsv(u_hue + 0.6, 0.6, 0.012);
  float d1 = trLifeD(rot(t)*p, R);
  float d2 = trLifeD(rot(-t*1.3 + 0.5236)*p, R*0.62);
  float d3 = trLifeD(rot(t*0.6)*p, R*1.55);
  c += hsv(u_hue - 0.04*u_minor, 0.7, 1.0)*(0.0022/(d1 + 0.0022)*0.5 + smoothstep(0.003, 0.0, d1)*0.6);
  c += hsv(u_hue + 0.33, 0.6, 1.0)*0.0016/(d2 + 0.0016)*0.35*(0.6 + 0.6*u_mid);
  c += hsv(u_hue + 0.66, 0.6, 1.0)*0.002/(d3 + 0.002)*0.25*(0.6 + 0.6*u_bass);
  c += hsv(u_hue + 0.1, 0.5, 1.0)*0.12*exp(-length(p)*6.0);
  return c*(0.7 + 0.4*u_level);
}` },

{ name: 'Liquid chrome', soft: false, energy: 0.6, code: `
float trChromeH(vec2 q, float t){
  float r = length(q);
  float h = 0.05*sin(q.x*5.0 + t)*sin(q.y*4.0 - t*0.8) + 0.035*noise(q*3.0 + t*0.5);
  float rr = fract(u_beat)*0.9;
  h += 0.05*(0.3 + u_pulse)*exp(-abs(r - rr)*14.0)*sin((r - rr)*55.0);
  h += 0.02*u_bass*sin(r*20.0 - t*3.0);
  return h;
}
vec3 trEnv(vec3 d, float t){
  vec3 e = mix(hsv(u_hue + 0.6, 0.7, 0.02), hsv(u_hue - 0.04*u_minor, 0.65, 0.6), smoothstep(-0.2, 0.9, d.y));
  e += hsv(u_hue + 0.5, 0.35, 1.0)*smoothstep(0.42, 0.48, abs(fract(d.x*1.5 + t*0.05) - 0.5))*0.8;
  e += hsv(u_hue + 0.1, 0.8, 1.0)*smoothstep(0.08, 0.0, abs(d.y + 0.05))*(0.3 + 0.8*spec(abs(d.x)*0.6));
  return e;
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.6;
  float e = 0.01;
  float h0 = trChromeH(p, t), hx = trChromeH(p + vec2(e, 0.0), t), hy = trChromeH(p + vec2(0.0, e), t);
  vec3 n = normalize(vec3((h0 - hx)/e, (h0 - hy)/e, 1.0));
  vec3 v = normalize(vec3(p, -1.3));
  vec3 rf = reflect(v, n);
  float fres = 0.35 + 0.65*pow(1.0 - max(n.z, 0.0), 2.0);
  vec3 c = trEnv(vec3(rf.x, -rf.y*0.8 + 0.2, rf.z), t)*(0.5 + 0.5*fres);
  c *= (0.45 + 0.4*u_level);
  return c + hsv(u_hue, 0.3, 1.0)*0.12*u_bar;
}` },

{ name: 'Hyperspace', soft: false, energy: 0.85, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  float r = length(p), a = atan(p.y, p.x);
  float seg = 6.2831853/8.0;
  float ka = abs(mod(a + t*0.1, seg) - seg*0.5);
  float depth = 0.22/(r + 0.02);
  vec2 q = vec2(ka/seg*4.0, depth + t*(0.8 + 1.5*u_energy) + u_beat*0.25);
  vec2 g = vec2(q.x - q.y*0.57735, q.y*1.1547)*1.5;
  vec2 id = floor(g), f = fract(g);
  float tri = step(1.0, f.x + f.y);
  float h = hash(id + tri*17.3);
  float ed = tri > 0.5 ? min(min(1.0 - f.x, 1.0 - f.y), f.x + f.y - 1.0) : min(min(f.x, f.y), 1.0 - f.x - f.y);
  float lit = step(0.55, fract(h + floor(u_beat)*0.37));
  float facet = 0.35 + 0.65*sqrt(clamp(ed*3.0, 0.0, 1.0));
  vec3 c = hsv(u_hue + h*0.4 + depth*0.02 - 0.05*u_minor, 0.8, 1.0)*(0.08 + 0.7*lit*(0.6 + 0.6*u_pulse))*facet;
  c += hsv(u_hue + 0.5 + h*0.2, 0.5, 1.0)*smoothstep(0.05, 0.0, ed)*(0.4 + 0.7*u_high);
  c *= smoothstep(0.02, 0.25, r)*(0.6 + 0.5*u_level);
  c += hsv(u_hue + 0.1, 0.3, 1.0)*(0.4 + 0.6*u_bass)*exp(-r*14.0);
  return c + hsv(u_hue + 0.3, 0.4, 1.0)*0.2*u_bar*smoothstep(0.6, 0.0, r);
}` },

]);
})(typeof window !== 'undefined' ? window : globalThis);
