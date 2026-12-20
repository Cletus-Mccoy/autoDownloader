/* Resident DJ visuals: scene pack "retro". Each scene is { name, soft, energy, code };
 * see dj_scenes.js for the shader header (music uniforms, helpers) every scene gets.
 *
 * Demoscene and old media-player classics, rebuilt for the music uniforms: copper bars,
 * rotozoomer, twister, vector objects, chessboard hall, fire, dot tunnel, bobs... and a
 * 70s corner: lava lamps, groovy stripes, flower power, disco floor, op-art, liquid light.
 * All shaders written for this pack. Helper names start with "retro" (unique across packs). */
(function (root) {
'use strict';
(root.DJScenePacks = root.DJScenePacks || []).push([

{ name: 'Copper bars', soft: false, energy: 0.7, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  vec3 c = hsv(u_hue + 0.62, 0.8 - 0.2*u_minor, 0.015 + 0.03*(1.0 - abs(p.y)*2.0));
  // dim spectrum columns behind the bars
  float col = floor(uv.x*40.0)/40.0;
  float sv = spec(abs(col - 0.5)*1.9);
  c += hsv(u_hue + 0.5 + col*0.2, 0.7, 0.16)*step(abs(p.y), sv*0.42)*step(0.18, fract(uv.x*40.0));
  for (int i = 0; i < 7; i++){
    float fi = float(i);
    float ph = t*0.9 + fi*0.55 + 0.5*sin(t*0.37 + fi);
    float y = 0.36*sin(ph) + 0.05*u_pulse*sin(fi*2.3);
    float w = 0.028 + 0.025*u_bass + 0.02*spec(0.05 + fi*0.1);
    float d = (p.y - y)/w;
    float prof = 1.0 - d*d;
    if (prof > 0.0){
      float s = sqrt(prof);
      vec3 bc = hsv(u_hue + fi*0.06 + 0.05*sin(t*0.2), 0.9 - 0.65*pow(s, 6.0), s);
      bc *= (0.55 + 0.45*cos(ph))*(0.6 + 0.6*u_level + 0.4*u_pulse);
      c = mix(c, bc, smoothstep(0.0, 0.12, prof));
    }
  }
  // sine scroller line riding the waveform
  float wy = 0.06*wave(uv.x*0.5 + t*0.05)*(0.5 + u_mid);
  c += hsv(u_hue + 0.45, 0.4, 1.0)*0.0025/(abs(p.y - wy) + 0.0025)*0.35;
  c += hsv(u_hue + 0.1, 0.5, 1.0)*0.18*u_bar;
  return c*(0.8 + 0.2*sin(gl_FragCoord.y*3.14159));
}` },

{ name: 'Rotozoomer', soft: false, energy: 0.6, code: `
vec3 retroRotoTex(vec2 q){
  vec2 cell = floor(q), f = fract(q) - 0.5;
  float chk = mod(cell.x + cell.y, 2.0);
  float ring = smoothstep(0.05, 0.0, abs(length(f) - 0.3));
  float dia = smoothstep(0.2, 0.17, abs(f.x) + abs(f.y));
  return vec3(chk, ring, dia);
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.4;
  float ang = t*0.6 + 0.4*sin(t*0.7);
  float zm = 3.0 + 2.0*sin(t*0.5) - 0.8*u_bass - 0.6*u_pulse;
  vec2 q = rot(ang)*p*zm + vec2(t*1.3, t*0.7);
  vec3 L = retroRotoTex(q);
  float h = hash(floor(q));
  vec3 c = mix(hsv(u_hue + 0.55, 0.7, 0.03), hsv(u_hue, 0.8 - 0.15*u_minor, 0.38), L.x);
  c += hsv(u_hue + 0.15 + 0.2*h, 0.6, 1.0)*L.y*(0.25 + 1.3*spec(h*0.7));
  c += hsv(u_hue + 0.5, 0.55, 1.0)*L.z*(1.0 - L.x)*(0.15 + 0.9*u_pulse);
  // a second, finer layer turning the other way, see-through
  vec2 q2 = rot(-ang*1.7)*p*zm*2.3 - vec2(t*0.5, t*1.1);
  float r2 = retroRotoTex(q2).y;
  c += hsv(u_hue + 0.33, 0.5, 1.0)*r2*0.12*(0.4 + u_high);
  c *= 0.7 + 0.5*u_level;
  c += hsv(u_hue + 0.1, 0.4, 1.0)*0.25*u_bar*(1.0 - L.x);
  return c*smoothstep(1.15, 0.2, length(p));
}` },

{ name: 'Twister', soft: false, energy: 0.65, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  float y = p.y;
  float a = t*0.8 + sin(y*2.5 + t*0.9)*(1.0 + 1.4*u_bass) + u_beat*0.3926991;
  float cx = 0.14*sin(y*1.7 + t*0.6);
  float r = 0.15 + 0.04*u_pulse + 0.05*spec(abs(y)*1.4);
  float x = p.x - cx;
  vec3 c = hsv(u_hue + 0.6, 0.7, 0.02 + 0.03*smoothstep(0.6, 0.0, abs(p.x)));
  c += hsv(u_hue + 0.55, 0.6, 0.05)*step(0.5, fract(y*20.0 - t*0.3))*smoothstep(0.3, 0.9, abs(p.x));
  // soft shadow next to the column
  c *= 1.0 - 0.6*smoothstep(r*1.6, 0.0, abs(x - 0.05));
  for (int i = 0; i < 4; i++){
    float fi = float(i);
    float x1 = r*sin(a + fi*1.5707963);
    float x2 = r*sin(a + (fi + 1.0)*1.5707963);
    if (x2 > x1 && x > x1 && x < x2){
      float u = (x - x1)/(x2 - x1);
      float shade = (x2 - x1)/(1.4142*r);
      float edge = smoothstep(0.0, 0.07, u)*smoothstep(1.0, 0.93, u);
      float stripe = step(0.5, fract(y*8.0 + fi*0.25 - t*0.4));
      vec3 fc = hsv(u_hue + fi*0.09 - 0.05*u_minor, 0.8 - 0.3*shade*shade, 1.0);
      c = fc*(0.12 + 0.95*pow(shade, 1.5))*(0.75 + 0.25*stripe)*(0.3 + 0.7*edge)*(0.7 + 0.5*u_level);
      c += hsv(u_hue + 0.5, 0.3, 1.0)*pow(shade, 12.0)*0.35*(0.4 + u_high);
    }
  }
  c += hsv(u_hue + 0.2, 0.5, 1.0)*0.2*u_bar*smoothstep(0.5, 0.0, abs(x));
  return c;
}` },

{ name: 'Dot globe', soft: true, energy: 0.4, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.3;
  vec3 c = hsv(u_hue + 0.6, 0.6 - 0.1*u_minor, 0.015 + 0.03*(0.5 - p.y));
  mat2 ry = rot(t), rx = rot(0.45 + 0.25*sin(t*0.7));
  for (int i = 0; i < 64; i++){
    float fi = float(i);
    float z = 1.0 - (fi + 0.5)/32.0;
    float rr = sqrt(max(1.0 - z*z, 0.0));
    float ph = fi*2.3999632;
    vec3 v = vec3(rr*cos(ph), z, rr*sin(ph));
    float s = spec(fract(fi*0.618034)*0.8);
    v *= 0.27*(1.0 + 0.4*s + 0.06*u_pulse);
    v.xz = ry*v.xz; v.yz = rx*v.yz;
    float persp = 1.0/(1.4 - v.z);
    vec2 sp = v.xy*persp*1.3;
    float sz = 0.011*persp*(1.0 + 0.5*s);
    float d = length(p - sp);
    float depth = clamp(0.5 + v.z*1.6, 0.12, 1.0);
    vec3 dc = hsv(u_hue + 0.12*s + 0.1*v.y, 0.5 + 0.3*s, 1.0);
    c += dc*depth*(exp(-d*d/(sz*sz))*1.4 + 0.22*exp(-d/(sz*2.5)))*(0.7 + 0.6*u_level);
  }
  c += hsv(u_hue + 0.05, 0.6, 1.0)*0.06*exp(-length(p)*5.0);
  // waveform halo around the globe
  float a = atan(p.y, p.x)/6.2831853;
  float hr = 0.42 + 0.025*wave(a)*(0.5 + u_mid);
  c += hsv(u_hue + 0.5, 0.5, 1.0)*0.002/(abs(length(p) - hr) + 0.002)*0.25;
  return c;
}` },

{ name: 'Vector duo', soft: false, energy: 0.75, code: `
float retroSeg(vec2 p, vec2 a, vec2 b){ vec2 pa = p - a, ba = b - a; float h = clamp(dot(pa, ba)/dot(ba, ba), 0.0, 1.0); return length(pa - ba*h); }
vec2 retroProj(vec3 v, float t){ v.xz *= rot(t); v.yz *= rot(t*0.7); v.xy *= rot(t*0.3); return v.xy*(1.1/(3.4 - v.z)); }
vec3 retroAxis(float k){ return vec3(1.0 - step(0.5, abs(k)), 1.0 - step(0.5, abs(k - 1.0)), 1.0 - step(0.5, abs(k - 2.0))); }
float retroCube(vec2 p, float sc, float t){
  float dc = 10.0;
  for (int i = 0; i < 8; i++){
    float fi = float(i);
    vec3 a = vec3(mod(fi, 2.0), mod(floor(fi/2.0), 2.0), floor(fi/4.0))*2.0 - 1.0;
    vec2 pa = retroProj(a*sc, t);
    for (int k = 0; k < 3; k++){
      vec3 e = retroAxis(float(k));
      if (dot(a, e) < 0.0) dc = min(dc, retroSeg(p, pa, retroProj((a + 2.0*e)*sc, t)));
    }
  }
  return dc;
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.6 + 0.35*u_pulse;
  float sc = 0.75 + 0.2*u_bass + 0.12*u_pulse;
  float dc = retroCube(p, sc, t);
  float de = retroCube(p, sc, t - 0.12);
  float doc = 10.0, so = 0.55 + 0.35*u_mid;
  for (int a = 0; a < 3; a++) for (int s = 0; s < 4; s++){
    float fs = float(s);
    vec3 ea = retroAxis(float(a)), eb = retroAxis(mod(float(a) + 1.0, 3.0));
    float sa = mod(fs, 2.0)*2.0 - 1.0, sb = floor(fs/2.0)*2.0 - 1.0;
    doc = min(doc, retroSeg(p, retroProj(ea*sa*so, -t*1.3), retroProj(eb*sb*so, -t*1.3)));
  }
  // faint perspective floor grid
  vec3 c = vec3(0.0);
  if (p.y < -0.2){
    float z = 0.3/(-0.2 - p.y + 0.01);
    vec2 g = abs(fract(vec2(p.x*z, z + u_time*u_speed*0.8)) - 0.5);
    c += hsv(u_hue + 0.8, 0.7, 1.0)*smoothstep(0.04, 0.0, min(g.x, g.y))*0.25*exp(-0.08*z)*(0.5 + u_bass);
  }
  float th = 0.0025 + 0.003*u_bar;
  c += hsv(u_hue, 0.75 - 0.15*u_minor, 1.0)*(th/(dc + th) + 0.6*smoothstep(0.004, 0.0, dc))*(0.6 + 0.8*u_level);
  c += hsv(u_hue + 0.05, 0.8, 1.0)*0.25*th/(de + th);
  c += hsv(u_hue + 0.5, 0.65, 1.0)*(0.8*th/(doc + th) + 0.5*smoothstep(0.003, 0.0, doc))*(0.4 + 0.9*u_high + 0.3*u_pulse);
  return c;
}` },

{ name: 'Chess hall', soft: false, energy: 0.7, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  p *= rot(0.3*sin(t*0.27));
  float ay = abs(p.y);
  float top = step(0.0, p.y);
  float z = 0.22/(ay + 0.002);
  float spd = t*(0.8 + 1.8*u_energy) + u_beat*0.5;
  vec2 g = vec2(p.x*z + 0.8*sin(t*0.31) + top*0.5, z + spd);
  vec2 cell = floor(g);
  float chk = mix(mod(cell.x + cell.y, 2.0), 0.5, smoothstep(6.0, 30.0, z));
  float fog = exp(-0.07*z);
  vec3 ca = hsv(u_hue + 0.06*top, 0.75 - 0.15*u_minor, 0.7);
  vec3 cb = hsv(u_hue + 0.5 + 0.06*top, 0.6, 0.06);
  vec3 c = mix(cb, ca, chk)*fog*(0.45 + 0.6*u_level);
  // a row of tiles lights up on every beat and runs away from you
  float lit = smoothstep(1.5, 0.0, abs(cell.y - floor(spd) - 2.0 - 3.0*(1.0 - u_pulse)));
  c += hsv(u_hue + 0.33, 0.7, 1.0)*lit*u_pulse*fog*0.8*(1.0 - chk*0.5);
  c *= 0.7 + 0.6*spec(fract(abs(cell.x)*0.071)*0.8);
  c += hsv(u_hue + 0.1, 0.6, 1.0)*exp(-ay*28.0)*(0.25 + 0.8*u_bass);
  c += hsv(u_hue + 0.5, 0.3, 1.0)*u_bar*0.3*fog;
  return c;
}` },

{ name: 'Demo fire', soft: false, energy: 0.6, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  vec2 px = (floor(uv*vec2(200.0, 112.0)) + 0.5)/vec2(200.0, 112.0);
  vec2 pp = (px - 0.5)*vec2(u_res.x/u_res.y, 1.0);
  vec2 q = vec2(pp.x*3.2, pp.y*2.2 - t*1.7);
  float n = fbm(q + vec2(0.0, 0.9*fbm(q*0.6 + vec2(t*0.2, 0.0))));
  float colh = spec(abs(pp.x)*1.1);
  float height = 0.3 + 0.35*u_bass + 0.35*colh + 0.12*u_pulse + 0.15*u_bar;
  float heat = clamp((n*1.35 - px.y/height*0.85)*1.7, 0.0, 1.0);
  float hb = u_hue - 0.06 - 0.06*u_minor;
  heat *= 0.85;
  vec3 c = hsv(hb + 0.13*heat, 1.0 - 0.45*heat*heat*heat, 1.0)*pow(heat, 2.0)*1.15;
  // embers
  vec2 eg = vec2(pp.x*14.0, pp.y*14.0 - t*3.0);
  vec2 ec = floor(eg);
  float eh = hash(ec);
  float ember = step(0.93, eh)*smoothstep(0.25, 0.0, length(fract(eg) - 0.5))*smoothstep(0.9, 0.1, px.y);
  c += hsv(hb + 0.1, 0.7, 1.0)*ember*(0.4 + 0.8*u_high);
  return c + hsv(hb, 0.9, 0.04);
}` },

{ name: 'Dot tunnel', soft: false, energy: 0.8, code: `
vec2 retroPath(float z){ return vec2(sin(z*0.17) + 0.4*sin(z*0.41), cos(z*0.13) + 0.3*sin(z*0.29))*0.9; }
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*(1.0 + 2.5*u_energy);
  vec3 c = hsv(u_hue + 0.6, 0.7, 0.01);
  float fz = fract(t), it = floor(t);
  vec2 cam = retroPath(t + 0.6);
  for (int i = 0; i < 24; i++){
    float fi = float(i);
    float z = fi + 1.0 - fz;
    float zw = fi + it;
    vec2 cen = (retroPath(zw) - cam)*0.5/z;
    float rad = 0.55/z*(1.0 + 0.25*spec(fract(zw*0.07)*0.7));
    vec2 d = p - cen;
    float tw = zw*0.12 + t*0.1;
    float a = atan(d.y, d.x) - tw;
    float k = floor(a*16.0/6.2831853 + 0.5);
    float da = k*6.2831853/16.0 + tw;
    vec2 dp = cen + rad*vec2(cos(da), sin(da));
    float sz = 0.05/z*(1.0 + 0.6*u_pulse*step(mod(zw, 4.0), 0.5));
    float dd = length(p - dp);
    float fog = smoothstep(24.0, 5.0, z)*smoothstep(0.4, 1.4, z);
    float accent = step(mod(zw, 4.0), 0.5);
    vec3 dc = hsv(u_hue + zw*0.025 + 0.4*accent, 0.7 - 0.15*u_minor, 1.0);
    float ringl = 0.0015/(abs(length(d) - rad) + 0.0015)*0.12;
    c += dc*fog*(smoothstep(sz, sz*0.4, dd)*1.3 + 0.4*exp(-dd/sz) + ringl)*(0.6 + 0.6*u_level + accent*u_bar);
  }
  return c;
}` },

{ name: 'Sine ribbons', soft: true, energy: 0.35, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.4;
  vec3 c = hsv(u_hue + 0.62, 0.6 - 0.1*u_minor, 0.02 + 0.02*uv.y);
  for (int i = 0; i < 6; i++){
    float fi = float(i);
    float y = 0.2*sin(p.x*(2.0 + fi*0.35) + t*(1.0 + 0.2*fi) + fi*1.3) + 0.07*sin(p.x*4.6 - t*1.7 + fi);
    y += 0.04*wave(uv.x*0.4 + fi*0.13)*(0.4 + u_mid) + (fi - 2.5)*0.045;
    float w = 0.008 + 0.035*(0.5 + 0.5*sin(p.x*3.0 + t*1.3 + fi*2.0))*(0.6 + 0.8*u_bass);
    float d = abs(p.y - y);
    float body = smoothstep(w, w*0.2, d);
    float rim = 0.0018/(abs(d - w) + 0.0018);
    vec3 rc = hsv(u_hue + fi*0.06 + 0.04*sin(t + fi), 0.65, 1.0);
    c += rc*(body*0.22 + rim*0.18 + 0.004/(d + 0.004)*0.12)*(0.55 + 0.6*u_level + 0.15*u_pulse);
  }
  return c;
}` },

{ name: 'Moire', soft: true, energy: 0.3, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.2;
  vec2 a = 0.28*vec2(sin(t*1.1), cos(t*0.8));
  vec2 b = 0.28*vec2(sin(t*0.7 + 2.0), cos(t*1.3 + 1.0));
  float fr = 70.0 + 20.0*u_energy;
  float d1 = length(p - a), d2 = length(p - b);
  float r1 = sin(d1*fr - t*3.0), r2 = sin(d2*fr + t*2.0);
  float x = abs(smoothstep(-0.25, 0.25, r1) - smoothstep(-0.25, 0.25, r2));
  float env = 0.5 + 0.5*cos((d1 - d2)*fr*0.5 + t);
  vec3 c = hsv(u_hue + 0.15*env + 0.05*sin(t), 0.7 - 0.15*u_minor, 1.0)*x*(0.2 + 0.4*env)*(0.6 + 0.6*u_level);
  c += hsv(u_hue + 0.5, 0.5, 1.0)*0.12*smoothstep(0.5, 0.0, min(d1, d2))*(0.3 + 0.7*u_bass);
  return c*smoothstep(1.0, 0.25, length(p));
}` },

{ name: 'Interference', soft: false, energy: 0.6, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.6;
  vec2 px = (floor(uv*vec2(256.0, 144.0)) + 0.5)/vec2(256.0, 144.0);
  vec2 pp = (px - 0.5)*vec2(u_res.x/u_res.y, 1.0);
  float v = 0.0;
  for (int i = 0; i < 3; i++){
    float fi = float(i);
    vec2 s = 0.4*vec2(sin(t*(0.5 + 0.17*fi) + fi*2.1), cos(t*(0.43 + 0.11*fi) + fi*1.3));
    v += sin(length(pp - s)*(28.0 + 8.0*u_bass) - t*4.0 - u_pulse*1.5 + fi);
  }
  v = v/3.0*0.5 + 0.5;
  float lv = floor(v*7.0)/6.0;
  float band = fract(v*7.0);
  vec3 c = hsv(u_hue + lv*0.35 - 0.05*u_minor, 0.75, 1.0)*pow(lv, 1.6)*(0.5 + 0.7*u_level);
  c *= 0.85 + 0.15*smoothstep(0.0, 0.1, band);
  c += hsv(u_hue + 0.5, 0.4, 1.0)*0.3*u_bar*step(0.85, lv);
  c += hsv(u_hue + 0.2, 0.5, 1.0)*spec(lv*0.8)*0.25*step(0.5, lv);
  return c;
}` },

{ name: 'Bump lens', soft: false, energy: 0.55, code: `
float retroBumpH(vec2 q){ vec2 f = abs(fract(q) - 0.5); float tile = clamp((0.5 - max(f.x, f.y))*6.0, 0.0, 1.0); return tile*0.6 + 0.4*noise(q*3.0); }
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.5;
  vec2 lc = vec2(0.45*sin(t*0.9), 0.22*sin(t*1.3) + 0.05*u_pulse);
  float lr = 0.17 + 0.04*u_pulse + 0.03*u_bass;
  vec2 d = p - lc; float r = length(d)/lr;
  vec2 pp = p;
  if (r < 1.0) pp = lc + d*(0.4 + 0.6*r*r);
  vec2 q = pp*5.0 + vec2(t*0.4, 0.1*t);
  float e = 0.02;
  float h0 = retroBumpH(q), hx = retroBumpH(q + vec2(e, 0.0)), hy = retroBumpH(q + vec2(0.0, e));
  vec3 n = normalize(vec3((h0 - hx)/e*0.12, (h0 - hy)/e*0.12, 1.0));
  vec2 lp = vec2(0.6*cos(t*1.7), 0.33*sin(t*1.1));
  vec3 ld = normalize(vec3(lp - p, 0.22));
  float dif = max(dot(n, ld), 0.0);
  float spc = pow(max(dot(reflect(-ld, n), vec3(0.0, 0.0, 1.0)), 0.0), 24.0);
  float fall = 1.0/(1.0 + 7.0*dot(lp - p, lp - p));
  float th = hash(floor(q));
  vec3 base = hsv(u_hue + 0.06*h0 + 0.12*th - 0.04*u_minor, 0.65, 1.0);
  vec3 c = base*dif*fall*(0.3 + 0.6*u_level)*(0.6 + 0.9*spec(th*0.8));
  c += hsv(u_hue + 0.15, 0.3, 1.0)*spc*fall*(0.4 + u_high);
  c += hsv(u_hue + 0.5, 0.5, 1.0)*smoothstep(0.1, 0.0, abs(r - 1.0))*(0.35 + 0.5*u_pulse);
  c += base*0.25*u_bar*dif;
  return c;
}` },

{ name: 'Checker plasma', soft: false, energy: 0.55, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.5;
  float v = sin(p.x*3.0 + t) + sin(p.y*3.7 - t*1.2) + sin((p.x + p.y)*2.3 + t*0.8) + sin(length(p - vec2(0.3*sin(t), 0.2*cos(t*0.7)))*6.0 - t);
  v *= 0.25;
  vec2 q = p*(7.0 + 3.0*v + 2.0*u_bass) + 0.8*vec2(sin(v*3.0 + t), cos(v*2.5 - t));
  q = rot(0.3*v)*q;
  vec2 cell = floor(q);
  float chk = mod(cell.x + cell.y, 2.0);
  vec2 f = abs(fract(q) - 0.5);
  float bevel = smoothstep(0.5, 0.42, max(f.x, f.y));
  float b = 0.5 + 0.5*sin(v*6.2831 + t*0.7);
  vec3 c1 = hsv(u_hue + 0.15*v, 0.8 - 0.15*u_minor, 0.15 + 0.75*b);
  vec3 c2 = hsv(u_hue + 0.5 + 0.1*v, 0.7, 0.05 + 0.25*(1.0 - b));
  vec3 c = mix(c2, c1, abs(chk - u_bar*0.8))*(0.55 + 0.6*bevel)*(0.6 + 0.6*u_level);
  c += hsv(u_hue + 0.3, 0.5, 1.0)*chk*spec(fract(hash(cell))*0.8)*0.3*bevel;
  return c + hsv(u_hue, 0.4, 1.0)*0.15*u_pulse*smoothstep(0.6, 0.0, length(p));
}` },

{ name: 'Sine hills', soft: true, energy: 0.4, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*(0.6 + 1.2*u_energy);
  float hor = 0.12;
  vec3 c = mix(hsv(u_hue + 0.75, 0.7, 0.14), hsv(u_hue + 0.62, 0.8 - 0.1*u_minor, 0.02), clamp((p.y - hor)*2.5, 0.0, 1.0));
  vec2 mc = vec2(0.35, 0.28);
  float md = length(p - mc);
  c += hsv(u_hue + 0.08, 0.5, 1.0)*(smoothstep(0.09, 0.085, md)*0.55 + 0.15*exp(-md*7.0))*(0.8 + 0.3*u_bass);
  c += hsv(u_hue + 0.5, 0.4, 1.0)*0.0015/(abs(md - 0.12 - 0.02*u_pulse) + 0.0015)*0.2;
  for (int i = 0; i < 40; i++){
    float fi = float(i);
    float z = 0.3 + (fi + 1.0 - fract(t))*0.1;
    float zw = z + t*0.1;
    float xw = p.x*z;
    float H = 0.13*sin(xw*3.0 + zw*2.0)*sin(zw*0.7 + 1.0) + 0.06*sin(xw*7.0 - zw*4.0);
    H += 0.18*spec(fract(abs(xw)*0.25)*0.7)*smoothstep(1.2, 0.0, abs(xw));
    float top = hor + (H - 0.36)/z*0.35;
    if (p.y < top){
      float fog = exp(-fi*0.06);
      float line = smoothstep(0.009, 0.0, top - p.y) + 0.3*smoothstep(0.03, 0.0, top - p.y);
      c = hsv(u_hue + fi*0.012 + 0.05*sin(zw), 0.7, 1.0)*line*fog*(0.55 + 0.6*u_level) + hsv(u_hue + 0.62, 0.7, 0.02)*fog;
      break;
    }
  }
  return c;
}` },

{ name: 'Bob swarm', soft: false, energy: 0.7, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.7;
  float best = 1e3, bi = 0.0; vec2 bd = vec2(0.0);
  float shadow = 0.0;
  for (int i = 0; i < 48; i++){
    float fi = float(i);
    vec3 v = vec3(sin(t*1.1 + fi*0.39)*0.9, sin(t*1.3 + fi*0.27 + sin(t*0.3))*0.5, cos(t*0.9 + fi*0.33));
    v.xy *= 1.0 + 0.25*u_bass;
    float persp = 1.0/(1.8 - v.z*0.8);
    vec2 sp = v.xy*persp*0.55;
    float rad = 0.042*persp*(1.0 + 0.5*u_pulse*step(0.5, fract(fi*0.5)));
    vec2 d = (p - sp)/rad;
    float dd = dot(d, d);
    if (dd < 1.0 && -v.z < best){ best = -v.z; bd = d; bi = fi; }
    vec2 sd = (p - sp - vec2(0.02, -0.03))/rad;
    shadow = max(shadow, smoothstep(1.2, 0.6, length(sd)));
  }
  vec3 c = hsv(u_hue + 0.6, 0.7, 0.03 + 0.04*smoothstep(0.5, -0.5, p.y));
  float col = floor(uv.x*32.0)/32.0;
  c += hsv(u_hue + 0.5, 0.6, 0.1)*step(uv.y, spec(abs(col - 0.5)*1.9)*0.5)*step(0.2, fract(uv.x*32.0));
  c *= 1.0 - 0.6*shadow;
  if (best < 1e2){
    vec3 n = vec3(bd, sqrt(max(1.0 - dot(bd, bd), 0.0)));
    float dif = floor(max(dot(n, normalize(vec3(-0.5, 0.6, 0.8))), 0.0)*6.0)/6.0;
    float hl = step(0.93, dot(n, normalize(vec3(-0.35, 0.45, 0.82))));
    vec3 bc = hsv(u_hue + bi*0.012 + 0.05*sin(t) - 0.04*u_minor, 0.75, 1.0);
    float depth = 0.55 + 0.45*clamp(-best, -1.0, 1.0);
    c = bc*(0.12 + 0.9*dif)*depth*(0.65 + 0.5*u_level + 0.3*spec(fract(bi/48.0)*0.8)) + vec3(0.9)*hl*(0.6 + 0.4*u_high);
  }
  return c + hsv(u_hue + 0.2, 0.4, 1.0)*0.15*u_bar;
}` },

/* ---- 70s corner ---- */

{ name: 'Lava lamps', soft: true, energy: 0.3, code: `
float retroLampW(float y){
  float k = clamp((y + 0.3)/0.58, 0.0, 1.0);
  return mix(0.085, 0.04, k) + 0.02*sin(k*3.14159);
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.35;
  vec3 c = hsv(u_hue + 0.02, 0.7, 0.02 + 0.02*uv.y);
  float sp = 0.42;
  float k = clamp(floor((p.x + sp*1.5)/sp), 0.0, 2.0);
  float lx = p.x - (k - 1.0)*sp;
  float bob = 0.015*sin(t*2.0 + k*2.1) + 0.02*u_bass*sin(k*1.7 + 1.0);
  float y = p.y - bob;
  float lh = u_hue + (k - 1.0)*0.06 - 0.03*u_minor;
  // warm halo of each lamp on the wall
  for (int j = 0; j < 3; j++){
    float fj = float(j);
    vec2 hc = vec2((fj - 1.0)*sp, -0.05);
    c += hsv(u_hue + (fj - 1.0)*0.06, 0.8, 1.0)*0.06*exp(-length(p - hc)*4.0)*(0.7 + 0.4*u_level);
  }
  float w = retroLampW(y);
  if (y > -0.3 && y < 0.28 && abs(lx) < w){
    float field = 0.0;
    for (int i = 0; i < 6; i++){
      float fi = float(i);
      float ph = t*(0.35 + 0.08*fi) + fi*1.7 + k*3.1;
      float by = -0.26 + 0.5*(0.5 - 0.5*cos(ph));
      float bx = 0.5*retroLampW(by)*sin(ph*1.3 + fi);
      float br = 0.032 + 0.012*sin(fi*2.3 + k) + 0.01*u_bass;
      vec2 dd = vec2(lx - bx, (y - by)*0.8);
      field += br*br/dot(dd, dd);
    }
    float puddle = smoothstep(-0.24, -0.3, y);
    float wax = smoothstep(0.9, 1.2, field + puddle*1.5);
    float glow = smoothstep(0.28, -0.3, y);
    vec3 liquid = hsv(lh + 0.5, 0.45, 0.05 + 0.1*glow);
    vec3 wc = hsv(lh + 0.04*field, 0.85, 0.4 + 0.65*glow)*(0.8 + 0.3*u_level);
    c = mix(liquid, wc, wax);
    c += hsv(lh + 0.1, 0.5, 1.0)*smoothstep(0.4, 0.0, abs(field - 1.05))*0.15;
    // glass shine
    c += vec3(0.25)*smoothstep(0.012, 0.0, abs(lx + w*0.55))*0.5;
    c *= smoothstep(w, w*0.85, abs(lx))*0.6 + 0.4;
  }
  // metal base and cap
  float bw = mix(0.06, 0.09, clamp((-0.3 - y)/0.15, 0.0, 1.0));
  if (y < -0.3 && y > -0.45 && abs(lx) < bw) c = hsv(u_hue + 0.08, 0.35, 0.12 + 0.12*smoothstep(bw, 0.0, abs(lx + 0.02)));
  if (y > 0.28 && y < 0.34 && abs(lx) < 0.035) c = hsv(u_hue + 0.08, 0.35, 0.1 + 0.1*smoothstep(0.035, 0.0, abs(lx + 0.01)));
  return c;
}` },

{ name: 'Groovy stripes', soft: false, energy: 0.5, code: `
vec3 retroPal70(float j){
  // orange, brown, mustard, teal, cream: offsets from the key colour
  if (j < 0.5) return hsv(u_hue + 0.0, 0.85, 0.95);
  if (j < 1.5) return hsv(u_hue - 0.02, 0.75, 0.32);
  if (j < 2.5) return hsv(u_hue + 0.07, 0.85, 0.85);
  if (j < 3.5) return hsv(u_hue + 0.45 - 0.05*u_minor, 0.7, 0.55);
  return hsv(u_hue + 0.08, 0.3, 0.95);
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.3;
  vec2 c0 = vec2(-0.55 + 0.1*sin(t), -0.5);
  vec2 q = p - c0;
  q.x += 0.04*sin(q.y*6.0 + t*2.0)*(0.5 + u_mid);
  float d = pow(pow(abs(q.x), 3.0) + pow(abs(q.y), 3.0), 1.0/3.0);
  float s = d*9.0 - u_beat*0.3125 - t*0.6;
  float j = mod(floor(s), 5.0);
  float f = fract(s);
  vec3 c = retroPal70(j);
  c *= 0.8 + 0.2*smoothstep(0.0, 0.08, f)*smoothstep(1.0, 0.92, f);
  // a second set of arcs from the other corner, cutting through
  vec2 q2 = p - vec2(0.7, 0.55);
  float s2 = length(q2)*7.0 + t*0.5;
  float m = step(length(q2), 0.55 + 0.05*u_bass);
  c = mix(c, retroPal70(mod(floor(s2), 5.0))*0.9, m*step(0.5, mod(floor(s2), 2.0) + 0.5));
  c *= 0.55 + 0.45*u_level + 0.25*u_pulse;
  c += hsv(u_hue + 0.08, 0.3, 1.0)*0.15*u_bar;
  return c*0.68;
}` },

{ name: 'Flower power', soft: false, energy: 0.6, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.4;
  float r = length(p), a = atan(p.y, p.x);
  float n = 5.0 + floor(u_seed*4.0);
  a += r*(2.5 + 1.5*sin(t*0.6)) - t*0.8;
  float petal = 0.5 + 0.5*cos(a*n);
  float layer = r*(7.0 - 2.0*u_bass) - pow(petal, 0.7)*1.3 - t*1.2 - u_beat*0.25;
  float li = floor(layer);
  float lf = fract(layer);
  float h = mod(li, 4.0);
  vec3 c = hsv(u_hue + h*0.12 + 0.05*sin(li), 0.85 - 0.15*u_minor, 0.85);
  if (h > 2.5) c = hsv(u_hue + 0.45, 0.4, 0.12);
  c *= 0.65 + 0.35*smoothstep(0.0, 0.15, lf)*smoothstep(1.0, 0.85, lf);
  // daisy in the middle that blooms on the beat
  float cr = 0.07 + 0.04*u_pulse;
  float dp = 0.5 + 0.5*cos(atan(p.y, p.x)*8.0 + t);
  float daisy = smoothstep(cr*(0.8 + 0.6*dp), cr*(0.8 + 0.6*dp) - 0.01, r);
  c = mix(c, hsv(u_hue + 0.1, 0.15, 1.0), daisy);
  c = mix(c, hsv(u_hue + 0.08, 0.9, 1.0), smoothstep(cr*0.45, cr*0.4, r));
  c *= (0.55 + 0.6*u_level)*(0.7 + 0.5*spec(fract(li*0.13)*0.8));
  return c*smoothstep(1.1, 0.3, r) + hsv(u_hue + 0.5, 0.4, 1.0)*0.15*u_bar;
}` },

{ name: 'Disco floor', soft: false, energy: 0.85, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  float hor = 0.05;
  vec3 c = vec3(0.0);
  float bt = floor(u_beat);
  if (p.y < hor){
    float z = 0.3/(hor - p.y + 0.003);
    vec2 g = vec2(p.x*z, z + t*0.3)*2.2;
    vec2 cell = floor(g), f = abs(fract(g) - 0.5);
    float h = hash(cell + bt*7.31);
    float on = step(0.55 - 0.25*u_energy, h);
    float edge = smoothstep(0.5, 0.44, max(f.x, f.y));
    float fog = exp(-0.08*z);
    vec3 tc = hsv(u_hue + floor(h*5.0)*0.17 - 0.04*u_minor, 0.8, 1.0);
    c = tc*on*edge*fog*(0.35 + 0.9*u_pulse)*(0.6 + 0.6*u_level);
    c += hsv(u_hue + 0.6, 0.5, 0.05)*edge*fog;
    // the mirror ball's spots sweeping the floor
    vec2 sg = vec2(g.x*0.7 + t*0.4, g.y*0.7);
    float spot = smoothstep(0.12, 0.0, length(fract(sg) - 0.5))*step(0.6, hash(floor(sg)));
    c += vec3(0.8)*spot*fog*0.5;
  } else {
    // mirror ball hanging above, sparkles on the wall
    vec2 bc = vec2(0.0, 0.33);
    float br = 0.1;
    float d = length(p - bc);
    vec2 w = vec2(p.x*3.0 + t*0.6, p.y*3.0);
    float sp = smoothstep(0.1, 0.0, length(fract(w*2.0) - 0.5))*step(0.7, hash(floor(w*2.0)));
    c = hsv(u_hue + 0.6, 0.6, 0.02) + hsv(u_hue + hash(floor(w*2.0))*0.5, 0.4, 1.0)*sp*(0.3 + 0.7*u_high);
    if (d < br){
      vec2 q = (p - bc)/br;
      float lon = atan(q.x, sqrt(max(1.0 - dot(q, q), 0.0))) + t*0.8;
      vec2 fac = vec2(floor(lon*6.0), floor(q.y*8.0));
      float fh = hash(fac);
      c = vec3(0.12 + 0.6*step(0.8, fh)*(0.5 + u_pulse))*sqrt(max(1.0 - dot(q, q), 0.0)) + hsv(u_hue, 0.5, 0.1);
    }
    c += hsv(u_hue + 0.1, 0.4, 1.0)*0.25*exp(-d*12.0)*u_pulse;
    c += vec3(0.5)*smoothstep(0.003, 0.0, abs(p.x))*step(bc.y + br, p.y)*0.4;
  }
  c += hsv(u_hue + 0.3, 0.5, 1.0)*0.15*u_bar;
  return c;
}` },

{ name: 'Op-art melt', soft: false, energy: 0.6, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.4;
  vec2 q = p;
  float drip = pow(noise(vec2(q.x*4.0, t*0.3)), 3.0)*(0.25 + 0.3*u_bass);
  q.y += drip*smoothstep(0.5, -0.4, q.y);
  q.x += 0.06*sin(q.y*7.0 + t*1.5)*(1.0 + 0.6*u_mid);
  float r = length(q - vec2(0.2*sin(t*0.5), 0.1*cos(t*0.4)));
  float bulge = 1.0 + 0.6*exp(-r*r*8.0)*(1.0 + 0.6*u_pulse);
  float s = sin(q.x*38.0*bulge + 3.0*sin(q.y*3.0 - t))*sin(q.y*38.0/bulge + u_beat*0.392699);
  float m = smoothstep(-0.08, 0.08, s);
  vec3 dark = hsv(u_hue + 0.55, 0.7 - 0.15*u_minor, 0.03);
  vec3 light = hsv(u_hue, 0.25, 0.85);
  vec3 c = mix(dark, light, m);
  float acc = step(0.75, noise(q*3.0 + t*0.2));
  c = mix(c, hsv(u_hue + 0.08, 0.9, 0.9)*m, acc*0.85);
  c *= 0.6 + 0.4*u_level + 0.2*u_pulse;
  return c*0.75 + hsv(u_hue + 0.5, 0.5, 1.0)*0.12*u_bar;
}` },

{ name: 'Liquid light', soft: true, energy: 0.3, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.12;
  vec2 q = p*(1.0 - 0.05*u_pulse);
  q *= rot(t*0.5);
  float n1 = fbm(q*2.0 + vec2(t, -t*0.7));
  float n2 = fbm(q*2.6 - vec2(t*0.8, t*0.3) + 2.2*n1 + 0.3*u_bass);
  float n3 = noise(q*5.0 + n2*3.0 - t);
  // three dyes (water drops, oil bubbles, a third colour) mixed like on a projector glass
  float dA = smoothstep(0.5, 0.56, n2);
  float dB = smoothstep(0.48, 0.42, n1);
  float dC = smoothstep(0.6, 0.7, n3)*(1.0 - dA);
  vec3 lamp = vec3(1.0);
  lamp *= mix(vec3(1.0), hsv(u_hue, 0.9 - 0.15*u_minor, 1.0), dA);
  lamp *= mix(vec3(1.0), hsv(u_hue + 0.33, 0.85, 1.0), dB);
  lamp *= mix(vec3(1.0), hsv(u_hue + 0.66, 0.8, 1.0), dC);
  float rim = smoothstep(0.03, 0.0, abs(n2 - 0.53)) + 0.7*smoothstep(0.025, 0.0, abs(n1 - 0.45));
  vec3 c = lamp*(0.12 + 0.6*max(max(dA, dB), dC))*(1.0 - 0.75*min(rim, 1.0));
  c += hsv(u_hue + 0.15, 0.4, 1.0)*0.06*smoothstep(0.012, 0.0, abs(n2 - 0.565));
  // the round light of the projector
  float disc = smoothstep(0.62, 0.45, length(p));
  return c*disc*(0.6 + 0.6*u_level);
}` },

]);
})(typeof window !== 'undefined' ? window : globalThis);
