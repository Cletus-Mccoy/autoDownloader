/* Resident DJ visuals: scene pack "club". Each scene is { name, soft, energy, code };
 * see dj_scenes.js for the shader header (music uniforms, helpers) every scene gets.
 * Club and festival looks: lasers, LED walls, strobes, meters, moving heads. Hard on the beat. */
(function (root) {
'use strict';
(root.DJScenePacks = root.DJScenePacks || []).push([
{ name: 'Laser fans', soft: false, energy: 0.85, code: `
vec3 scene(vec2 p, vec2 uv){
  vec3 c = vec3(0.0);
  float bar = floor(u_beat/4.0);
  float mode = mod(bar + floor(u_seed*3.0), 3.0);
  float swing = mode < 0.5 ? 1.0 : (mode < 1.5 ? -1.0 : 0.0);
  for (int k = 0; k < 3; k++){
    float fk = float(k);
    vec2 o = vec2((fk - 1.0)*0.6, -0.56);
    float side = fk - 1.0;
    for (int i = 0; i < 9; i++){
      float fi = float(i);
      float spread = 0.7 + 0.5*u_bass + 0.3*u_energy;
      float a = (fi/8.0 - 0.5)*spread*1.5 + 0.45*sin(u_time*u_speed*0.8 + fk*2.1)*(swing + side*(1.0 - abs(swing)));
      vec2 d = p - o, dir = vec2(sin(a), cos(a));
      float al = dot(d, dir), ac = abs(d.x*dir.y - d.y*dir.x);
      float s = spec(0.05 + fi/9.0*0.75);
      float b = step(0.0, al)*(0.0012/(ac + 0.0012) + 0.2*exp(-ac*50.0))*exp(-al*0.9);
      c += hsv(u_hue + 0.08*fk + 0.015*fi + 0.1*mode, 0.85 - 0.1*u_minor, 1.0)*b*(0.08 + 0.9*s)*(0.5 + 0.9*u_pulse);
    }
    c += hsv(u_hue + 0.08*fk, 0.5, 1.0)*0.004/(length(p - o) + 0.004)*(0.5 + u_pulse);
  }
  c += hsv(u_hue + 0.6, 0.7, 1.0)*0.08*u_bar*smoothstep(0.2, -0.6, p.y);
  return c*1.1;
}` },
{ name: 'LED wall', soft: false, energy: 0.75, code: `
vec3 scene(vec2 p, vec2 uv){
  vec2 cells = vec2(40.0, 22.0);
  vec2 g = uv*cells, id = floor(g), f = fract(g) - 0.5;
  vec2 n = (id + 0.5)/cells;
  float pat = mod(floor(u_beat/4.0) + floor(u_seed*4.0), 4.0);
  float v = 0.0;
  if (pat < 0.5){
    float s = spec(abs(n.x - 0.5)*1.7);
    v = step(abs(n.y - 0.5)*2.0, s*1.15);
  } else if (pat < 1.5){
    float r = length((n - 0.5)*vec2(1.8, 1.0));
    v = step(0.55, 0.5 + 0.5*sin(r*28.0 - u_beat*3.1415927*1.5))*(0.4 + 0.8*u_bass);
  } else if (pat < 2.5){
    v = step(0.5, fract((id.x + id.y*(mod(floor(u_beat), 2.0)*2.0 - 1.0))/10.0 + u_beat*0.25));
    v *= 0.5 + 0.6*u_mid;
  } else {
    float w = wave(n.x*0.95);
    v = step(abs(n.y - 0.5 - w*0.38), 0.07 + 0.05*u_level);
  }
  float spark = step(0.985 - 0.03*u_high, hash(id + floor(u_time*12.0)));
  float led = smoothstep(0.46, 0.28, length(f));
  vec3 col = hsv(u_hue + n.x*0.2 + pat*0.13, 0.85, 1.0)*v*(0.55 + 0.6*u_level + 0.45*u_pulse);
  col += hsv(u_hue + 0.5, 0.2, 1.0)*spark*0.6;
  return col*led + hsv(u_hue + 0.6, 0.6, 0.035)*led;
}` },
{ name: 'Strobe grid', soft: false, energy: 0.9, code: `
vec3 scene(vec2 p, vec2 uv){
  vec2 cells = vec2(8.0, 5.0);
  vec2 g = uv*cells, id = floor(g), f = fract(g);
  float bt = floor(u_beat);
  float h = hash(id + bt*1.37 + u_seed*9.0);
  float on = step(0.78 - 0.25*u_energy, h);
  float flash = on*pow(u_pulse, 1.5);
  float row = step(abs(id.y - mod(bt, cells.y)), 0.5)*u_bar;
  vec2 e = min(f, 1.0 - f);
  float inner = smoothstep(0.0, 0.08, min(e.x, e.y));
  float panel = 1.0 - 0.6*length(f - 0.5);
  vec3 tint = hsv(u_hue + 0.07*floor(h*4.0) + 0.5*step(0.9, h), 0.6 - 0.15*u_minor, 1.0);
  vec3 c = tint*(flash*1.1 + row*0.6)*panel*inner;
  c += hsv(u_hue + 0.55, 0.7, 1.0)*0.12*spec(id.x/cells.x)*inner*panel;
  c += hsv(u_hue, 0.6, 1.0)*0.35*smoothstep(0.03, 0.0, min(e.x, e.y))*(0.2 + 0.8*u_level);
  return c;
}` },
{ name: 'VU bank', soft: false, energy: 0.7, code: `
vec3 scene(vec2 p, vec2 uv){
  float cols = 24.0, segs = 22.0;
  float x = abs(uv.x - 0.5)*2.0;
  float ci = floor(x*cols*0.999);
  float fx = fract(x*cols);
  float y = uv.y*1.08 - 0.04;
  float si = floor(y*segs), fy = fract(y*segs);
  float lvl = clamp(spec(ci/cols*0.85)*1.15 + 0.08*u_pulse, 0.0, 1.0);
  float pos = (si + 0.5)/segs;
  float inb = step(0.0, y)*step(y, 1.0);
  float lit = step(pos, lvl)*inb;
  float peak = step(abs(pos - min(lvl + 0.09 + 0.05*u_bass, 0.98)), 0.5/segs)*inb;
  float hz = pos < 0.6 ? 0.0 : (pos < 0.85 ? 0.12 : -0.1);
  float shape = step(0.15, fx)*step(fx, 0.85)*step(0.22, fy)*step(fy, 0.82);
  vec3 col = hsv(u_hue + hz, 0.85 - 0.1*u_minor, 1.0);
  vec3 c = col*shape*(lit*(0.6 + 0.6*u_level) + peak*0.9 + 0.05*inb);
  c += hsv(u_hue + 0.5, 0.5, 1.0)*0.25*u_bar*shape*step(0.9, pos)*inb;
  return c;
}` },
{ name: 'Skyline', soft: false, energy: 0.65, code: `
float clTower(float x, float seed, out float id){
  id = floor(x);
  float h = hash(vec2(id, seed));
  return 0.12 + 0.18*h + 0.55*spec(fract(h*7.3)*0.8)*(0.6 + 0.6*u_energy);
}
vec3 scene(vec2 p, vec2 uv){
  float hor = -0.2;
  float t = u_time*u_speed*0.05;
  float y = p.y >= hor ? p.y : 2.0*hor - p.y;
  float refl = p.y >= hor ? 1.0 : 0.35;
  vec3 c = mix(hsv(u_hue + 0.85, 0.75, 0.3), hsv(u_hue + 0.6, 0.8, 0.015), clamp((y - hor)*2.2, 0.0, 1.0));
  c += hsv(u_hue + 0.05, 0.6, 1.0)*0.15*exp(-abs(y - hor)*8.0)*(0.6 + u_bass);
  float idb; float hb = clTower(p.x*7.0 + t*3.0 + 40.0, 2.0, idb);
  if (y - hor < hb*0.8) c = hsv(u_hue + 0.8, 0.6, 0.05) + hsv(u_hue + 0.85, 0.7, 1.0)*0.25*smoothstep(0.004, 0.0, abs(y - hor - hb*0.8))*(0.4 + u_pulse);
  float id; float xs = p.x*11.0 + t*6.0;
  float h = clTower(xs, 1.0, id);
  float fxs = fract(xs);
  if (y - hor < h && fxs > 0.08 && fxs < 0.92){
    c = hsv(u_hue + 0.62, 0.5, 0.03);
    vec2 w = vec2(fxs*4.0, (y - hor)*34.0);
    vec2 wf = fract(w), wi = floor(w);
    float win = step(0.25, wf.x)*step(wf.x, 0.75)*step(0.3, wf.y)*step(wf.y, 0.8);
    float on = step(0.68 - 0.15*u_level, hash(wi + id*13.1 + floor(u_beat/2.0)*3.7));
    c += hsv(u_hue + 0.12 + 0.5*step(0.75, hash(wi + id + 9.0)) + 0.1*hash(wi + id), 0.6, 1.0)*win*on*(0.8 + 0.6*u_pulse);
    float top = smoothstep(0.006, 0.0, abs(y - hor - h));
    c += hsv(u_hue + 0.5, 0.8, 1.0)*top*(0.6 + 1.2*u_pulse);
  }
  c *= refl;
  if (p.y < hor) c *= 0.7 + 0.3*sin(p.y*300.0 + u_time*4.0);
  return c;
}` },
{ name: 'Shockwave', soft: false, energy: 0.85, code: `
vec3 scene(vec2 p, vec2 uv){
  float r = length(p), a = atan(p.y, p.x);
  vec3 c = vec3(0.0);
  float wob = wave(a/6.2831853 + 0.5)*0.025*(0.5 + u_level);
  for (int i = 0; i < 4; i++){
    float fi = float(i);
    float age = fract(u_beat/4.0) + fi;
    float rad = 0.04 + age*0.32*(0.8 + 0.4*u_energy);
    float ring = exp(-abs(r + wob - rad)*(90.0 - 15.0*fi))*exp(-age*0.9);
    c += hsv(u_hue + fi*0.07, 0.75 - 0.1*u_minor, 1.0)*ring*1.4;
  }
  for (int j = 0; j < 3; j++){
    float fj = float(j);
    float age = fract(u_beat) + fj;
    float rad = age*0.18;
    c += hsv(u_hue + 0.5, 0.6, 1.0)*exp(-abs(r - rad)*160.0)*exp(-age*2.0)*0.8;
  }
  float s = spec(r*1.4);
  c += hsv(u_hue + 0.15, 0.7, 1.0)*0.18*s*step(0.6, fract(a*24.0/6.2831853 + r*2.0));
  c += hsv(u_hue, 0.4, 1.0)*(0.25 + 0.9*u_bar)*exp(-r*14.0);
  return c;
}` },
{ name: 'Radar', soft: false, energy: 0.6, code: `
vec3 scene(vec2 p, vec2 uv){
  float r = length(p), a = atan(p.y, p.x);
  float R = 0.42;
  float sweep = -u_beat/4.0*6.2831853;
  float lag = fract((a - sweep)/6.2831853);
  vec3 base = hsv(u_hue + 0.3*(1.0 - u_minor) - 0.05, 0.8, 1.0);
  float inside = smoothstep(R + 0.003, R, r);
  vec3 c = base*inside*(0.02 + 0.5*exp(-lag*7.0)*(0.4 + 0.6*u_level));
  float rings = smoothstep(0.004, 0.0, abs(fract(r/R*4.0 + 0.5) - 0.5)*R/4.0)*inside;
  float crs = smoothstep(0.002, 0.0, min(abs(p.x), abs(p.y)))*inside;
  c += base*0.18*(rings + crs);
  c += base*smoothstep(0.004, 0.0, abs(r - R))*0.8;
  float bars = floor(u_beat/4.0);
  for (int i = 0; i < 12; i++){
    float fi = float(i);
    vec2 h = vec2(hash(vec2(fi, bars + u_seed)), hash(vec2(fi + 7.0, bars)));
    float ba = h.x*6.2831853 - 3.1415927, br = (0.08 + 0.85*h.y)*R;
    vec2 bp = br*vec2(cos(ba), sin(ba));
    float bl = fract((ba - sweep)/6.2831853);
    float glow = exp(-bl*5.0)*(0.5 + 1.2*u_pulse);
    c += hsv(u_hue + 0.08*h.y, 0.6, 1.0)*glow*0.0025/(length(p - bp) + 0.0025);
  }
  float ra = fract(a/6.2831853 + 0.5);
  float s = spec(abs(ra*2.0 - 1.0)*0.85);
  float rim = step(R + 0.015, r)*step(r, R + 0.02 + 0.12*s)*step(0.4, fract(ra*96.0));
  c += hsv(u_hue + 0.5 + 0.2*s, 0.8, 1.0)*rim*(0.5 + 0.6*u_pulse);
  return c;
}` },
{ name: 'Glitch tiles', soft: false, energy: 0.85, code: `
float clGlPat(vec2 q, float h){
  if (h < 0.3) return step(0.5, fract(q.y*40.0 + q.x*2.0));
  if (h < 0.55) return smoothstep(0.02, 0.0, abs(q.y - 0.5 - wave(q.x)*0.4));
  if (h < 0.8) return step(1.0 - spec(q.x*0.9)*1.2, q.y);
  return step(0.5, fract(q.x*8.0 + q.y*8.0));
}
vec3 scene(vec2 p, vec2 uv){
  float tick = floor(u_beat*2.0);
  vec2 cells = vec2(10.0, 6.0);
  vec2 id = floor(uv*cells);
  float rh = hash(vec2(id.y, tick + u_seed*5.0));
  vec2 q = uv;
  q.x += (rh - 0.5)*0.25*step(0.7, rh)*(0.4 + u_pulse);
  id = floor(q*cells);
  vec2 f = fract(q*cells);
  float h = hash(id + tick*0.73);
  float lit = step(0.75 - 0.35*u_energy, hash(id + tick*1.91 + 3.3));
  float off = 0.01 + 0.04*u_high + 0.03*u_pulse;
  float rr = clGlPat(f + vec2(off*8.0, 0.0), h);
  float gg = clGlPat(f, h);
  float bb = clGlPat(f - vec2(off*8.0, 0.0), h);
  vec3 tc = hsv(u_hue + 0.25*floor(h*4.0)/4.0 + 0.5*step(0.9, h), 0.85 - 0.1*u_minor, 1.0);
  vec3 c = tc*gg*0.7 + hsv(u_hue + 0.33, 0.9, 1.0)*max(rr - gg, 0.0)*0.6 + hsv(u_hue - 0.33, 0.9, 1.0)*max(bb - gg, 0.0)*0.6;
  c *= lit*(0.6 + 0.8*u_level);
  vec2 e = min(f, 1.0 - f);
  c += hsv(u_hue + 0.5, 0.4, 1.0)*0.12*smoothstep(0.03, 0.0, min(e.x, e.y))*u_pulse;
  c *= 0.85 + 0.15*sin(uv.y*u_res.y*1.5);
  return c;
}` },
{ name: 'Neon shapes', soft: false, energy: 0.75, code: `
float clPoly(vec2 p, float n, float star){
  float seg = 6.2831853/n;
  float a = atan(p.y, p.x), r = length(p);
  float m = mod(a, seg) - seg*0.5;
  float k = cos(m)/cos(seg*0.5);
  float st = 1.0 - star*0.45*abs(sin(a*n*0.5));
  return r*mix(k, 1.0, step(20.0, n))/st;
}
vec3 scene(vec2 p, vec2 uv){
  float bar = floor(u_beat/4.0) + floor(u_seed*5.0);
  float kind = mod(bar, 5.0);
  float n = kind < 0.5 ? 3.0 : (kind < 1.5 ? 4.0 : (kind < 2.5 ? 6.0 : (kind < 3.5 ? 5.0 : 32.0)));
  float star = step(3.0, kind)*step(kind, 3.5);
  float bf = fract(u_beat);
  float snap = floor(u_beat) + smoothstep(0.0, 0.25, bf);
  p *= rot(snap*3.1415927/n*0.5);
  vec3 c = vec3(0.0);
  for (int i = 0; i < 6; i++){
    float fi = float(i);
    float z = fract(u_beat*0.25 + fi/6.0);
    float rad = 0.05 + z*z*0.9;
    float d = abs(clPoly(p, n, star) - rad);
    float fade = smoothstep(0.0, 0.15, z)*smoothstep(1.0, 0.7, z);
    c += hsv(u_hue + fi*0.06 + 0.12*kind, 0.8 - 0.1*u_minor, 1.0)*(0.0035/(d + 0.0035))*fade*(0.35 + 0.5*spec(fi/6.0 + 0.05));
  }
  float d0 = abs(clPoly(p, n, star) - (0.16 + 0.05*u_bass + 0.04*u_pulse));
  c += hsv(u_hue + 0.5, 0.6, 1.0)*(0.006/(d0 + 0.006))*(0.5 + u_pulse);
  return c*0.8;
}` },
{ name: 'Op-art', soft: false, energy: 0.7, code: `
vec3 scene(vec2 p, vec2 uv){
  float bar = floor(u_beat/4.0);
  float ang = (hash(vec2(bar, u_seed)) - 0.5)*1.2;
  vec2 q = rot(ang)*p;
  float t = u_time*u_speed*0.4;
  vec2 b1 = 0.3*vec2(sin(t*0.9), cos(t*0.7));
  vec2 b2 = 0.3*vec2(cos(t*0.6 + 2.0), sin(t*0.8 + 1.0));
  float g1 = exp(-dot(q - b1, q - b1)*12.0), g2 = exp(-dot(q - b2, q - b2)*14.0);
  float warp = (g1 - g2)*(0.08 + 0.12*u_bass + 0.05*u_pulse);
  float freq = 34.0 + 10.0*u_energy;
  float s = sin((q.y + warp + 0.02*wave(uv.x))*freq*3.1415927*0.5 + u_beat*1.5707963);
  float m = smoothstep(-0.15, 0.15, s);
  float inv = step(0.0, sin((length(q - b1) - u_beat*0.06)*40.0))*smoothstep(0.35, 0.3, length(q - b1));
  m = abs(m - inv);
  vec3 ca = hsv(u_hue, 0.85 - 0.1*u_minor, 0.9 + 0.3*u_pulse);
  vec3 cb = hsv(u_hue + 0.5, 0.8, 0.03);
  return mix(cb, ca, m)*(0.5 + 0.4*u_level);
}` },
{ name: 'Light tunnel', soft: false, energy: 0.9, code: `
vec3 scene(vec2 p, vec2 uv){
  vec2 q = rot(0.15*sin(u_time*u_speed*0.3))*p;
  float m = max(abs(q.x)*0.8, abs(q.y));
  float z = 0.12/(m + 0.01);
  float frames = fract(z - u_beat*0.5);
  float fr = smoothstep(0.43, 0.49, abs(frames - 0.5))*exp(-z*0.08);
  float a = atan(q.y, q.x)/6.2831853 + 0.5;
  float nb = 24.0;
  float bi = floor(a*nb);
  float bf = fract(a*nb);
  float s = spec(abs(bi/nb*2.0 - 1.0)*0.9);
  float beam = smoothstep(0.3, 0.0, abs(bf - 0.5))*step(0.4, hash(vec2(bi, floor(u_beat))))*s;
  vec3 c = hsv(u_hue + 0.04*z, 0.75 - 0.1*u_minor, 1.0)*fr*(0.4 + 1.2*u_bass + 0.6*u_pulse);
  c += hsv(u_hue + 0.45 + 0.1*bi/nb, 0.6, 1.0)*pow(beam, 2.0)*smoothstep(0.02, 0.45, m)*(0.25 + 0.6*u_pulse);
  c += hsv(u_hue + 0.1, 0.3, 1.0)*(0.15 + 0.6*u_bar)*exp(-m*18.0);
  return c*smoothstep(0.0, 0.05, m + 0.02);
}` },
{ name: 'Disco ball', soft: false, energy: 0.6, code: `
vec3 scene(vec2 p, vec2 uv){
  vec2 bc = vec2(0.0, 0.22);
  float br = 0.13 + 0.01*u_pulse;
  vec2 d = p - bc;
  float t = u_time*u_speed*0.35;
  vec3 c = hsv(u_hue + 0.65, 0.6, 0.02 + 0.03*uv.y);
  float ang = atan(d.y, d.x), rr = length(d);
  vec2 sp = vec2(ang*6.0 + t*3.0, log(rr + 0.02)*7.0 - t*0.4);
  vec2 sid = floor(sp), sf = fract(sp) - 0.5;
  float h = hash(sid);
  float spot = smoothstep(0.3, 0.18, length(sf)*(1.0 + rr))*step(0.4, h);
  float sv = spot*(0.3 + 0.9*spec(h*0.8))*(0.6 + 0.8*u_pulse)*smoothstep(br, br + 0.05, rr);
  c += hsv(u_hue + floor(h*4.0)*0.1 - 0.15 + 0.5*step(0.85, h), 0.5, 1.0)*sv*1.6;
  if (rr < br){
    float zz = sqrt(br*br - rr*rr)/br;
    vec2 sph = vec2(atan(d.x/br, zz) + t, asin(clamp(d.y/br, -1.0, 1.0)));
    vec2 fid = floor(sph*vec2(10.0, 9.0)), ff = fract(sph*vec2(10.0, 9.0));
    float edge = step(0.1, ff.x)*step(0.1, ff.y);
    float glint = pow(hash(fid + floor(u_time*6.0)*0.1), 8.0);
    c = vec3(0.12 + 0.25*zz)*edge*hsv(u_hue, 0.2, 1.0) + hsv(u_hue + 0.1, 0.2, 1.0)*glint*edge*(1.0 + 2.0*u_high);
  }
  float beamx = abs(p.x - bc.x + (p.y - 0.5)*0.15);
  c += hsv(u_hue, 0.3, 1.0)*0.12*smoothstep(0.03, 0.0, beamx)*step(bc.y + br, p.y);
  c += hsv(u_hue + 0.5, 0.5, 1.0)*0.15*u_bar*exp(-abs(rr - br)*30.0);
  return c;
}` },
{ name: 'Burst', soft: false, energy: 0.9, code: `
float clSeg(vec2 p, vec2 a, vec2 b){ vec2 pa = p - a, ba = b - a; float h = clamp(dot(pa, ba)/max(dot(ba, ba), 1e-6), 0.0, 1.0); return length(pa - ba*h); }
vec3 scene(vec2 p, vec2 uv){
  vec3 c = vec3(0.0);
  float bar = floor(u_beat/4.0);
  float age = fract(u_beat/4.0);
  float ease = 1.0 - exp(-age*5.0);
  vec2 org = 0.15*vec2(hash(vec2(bar, 1.0 + u_seed)) - 0.5, hash(vec2(bar, 2.0)) - 0.5);
  for (int i = 0; i < 40; i++){
    float fi = float(i);
    float h1 = hash(vec2(fi, bar)), h2 = hash(vec2(fi + 31.0, bar));
    float a = h1*6.2831853;
    float spd = 0.25 + 0.55*h2*(0.7 + 0.5*u_energy);
    vec2 dir = vec2(cos(a), sin(a));
    vec2 pos = org + dir*spd*ease - vec2(0.0, 0.12*age*age);
    vec2 tail = org + dir*spd*max(ease - 0.12*(1.0 - age), 0.0) - vec2(0.0, 0.12*age*age*0.9);
    float dd = clSeg(p, tail, pos);
    float life = exp(-age*2.2);
    c += hsv(u_hue + 0.12*h2 - 0.04, 0.7 - 0.1*u_minor, 1.0)*life*(0.0022/(dd + 0.0022))*0.9;
  }
  float ba = fract(u_beat);
  float r = length(p - org);
  for (int j = 0; j < 16; j++){
    float fj = float(j);
    float a = fj/16.0*6.2831853 + floor(u_beat)*0.4;
    vec2 sp = org + vec2(cos(a), sin(a))*(0.05 + ba*0.25*(0.6 + spec(fj/16.0)));
    c += hsv(u_hue + 0.5, 0.6, 1.0)*exp(-ba*3.0)*0.0015/(length(p - sp) + 0.0015);
  }
  c += hsv(u_hue + 0.05, 0.4, 1.0)*(0.1 + 0.8*u_bar)*exp(-r*20.0);
  return c;
}` },
{ name: 'Halftone', soft: true, energy: 0.35, code: `
float clDots(vec2 p, float ang, float cell, float t, float lvl){
  vec2 q = rot(ang)*p/cell;
  vec2 id = floor(q) + 0.5, f = q - id;
  vec2 cp = rot(-ang)*id*cell;
  float field = 0.5 + 0.25*sin(length(cp - vec2(0.3*sin(t*0.5), 0.2*cos(t*0.4)))*9.0 - t*1.2)
              + 0.25*sin(cp.x*5.0 + cp.y*3.0 + t*0.7);
  float rad = 0.5*clamp(field*(0.45 + 0.55*lvl), 0.0, 1.0);
  return smoothstep(rad + 0.06, rad - 0.06, length(f));
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.35;
  float lvl = 0.5 + 0.5*u_level + 0.15*u_bass;
  float a = clDots(p, 0.26, 0.034, t, lvl);
  float b = clDots(p + 0.008, 1.31, 0.034, t + 1.7, lvl);
  vec3 c = hsv(u_hue + 0.62, 0.6, 0.02);
  c += hsv(u_hue, 0.75 - 0.1*u_minor, 0.75)*a;
  c += hsv(u_hue + 0.45, 0.7, 0.6)*b*(0.6 + 0.3*spec(0.1));
  return c*(0.6 + 0.25*smoothstep(0.9, 0.0, length(p)));
}` },
{ name: 'Moving heads', soft: false, energy: 0.8, code: `
vec3 scene(vec2 p, vec2 uv){
  float ty = 0.4;
  vec3 c = hsv(u_hue + 0.65, 0.6, 0.015 + 0.02*(1.0 - uv.y));
  float bar = floor(u_beat/4.0);
  float mode = mod(bar + floor(u_seed*4.0), 4.0);
  float t = u_time*u_speed*(0.6 + 0.6*u_energy);
  float haze = 0.55 + 0.45*noise(p*5.0 + vec2(t*0.3, -t*0.1));
  for (int i = 0; i < 6; i++){
    float fi = float(i);
    float hx = (fi - 2.5)*0.27;
    vec2 o = vec2(hx, ty - 0.03);
    float side = sign(hx);
    float a;
    if (mode < 0.5) a = 0.5*sin(t + fi*0.6);
    else if (mode < 1.5) a = side*(0.15 + 0.35*(0.5 + 0.5*sin(t*1.3)));
    else if (mode < 2.5) a = -side*(0.2 + 0.3*(0.5 + 0.5*sin(t*1.1)));
    else a = 0.45*sin(t*1.6 + fi*3.1415927);
    vec2 dir = vec2(sin(a), -cos(a));
    vec2 d = p - o;
    float al = dot(d, dir), ac = abs(d.x*dir.y - d.y*dir.x);
    float w = 0.01 + al*0.09;
    float cone = step(0.0, al)*smoothstep(w, w*0.2, ac)*exp(-al*1.1);
    float s = spec(0.05 + fi*0.13);
    vec3 col = hsv(u_hue + 0.5*mod(fi + bar, 2.0) + 0.04*fi, 0.75 - 0.1*u_minor, 1.0);
    float k = (0.35 + 1.1*s)*(0.6 + 0.7*u_pulse);
    c += col*cone*haze*k*0.55;
    vec2 hit = o + dir*((o.y + 0.45)/max(-dir.y, 0.2));
    c += col*k*0.35*exp(-length((p - hit)*vec2(1.0, 3.0))*30.0)*step(p.y, -0.38);
    c += col*0.004/(length(d) + 0.004)*(0.4 + u_pulse);
  }
  float tr = step(abs(p.y - ty), 0.025);
  float lat = smoothstep(0.004, 0.0, abs(fract((p.x + (p.y - ty))*20.0) - 0.5) - 0.42);
  float rails = smoothstep(0.004, 0.0, abs(abs(p.y - ty) - 0.022));
  c = mix(c, vec3(0.12, 0.12, 0.13)*(0.5 + 0.5*u_bar), tr*max(lat, rails));
  c += hsv(u_hue, 0.3, 1.0)*0.05*smoothstep(-0.3, -0.5, p.y)*(0.5 + u_bass);
  return c;
}` },
]);
})(typeof window !== 'undefined' ? window : globalThis);
