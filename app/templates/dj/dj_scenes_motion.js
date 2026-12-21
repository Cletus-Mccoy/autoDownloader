/* Resident DJ visuals: scene pack "motion". Each scene is { name, soft, energy, kind, code };
 * see dj_scenes.js for the shader header (music uniforms, helpers) every scene gets.
 *
 * Low-to-the-ground racing POV: bumper and hood cams a hand above the road, an open-wheel
 * cockpit, rally, drift, a motorbike knee down and an anti-gravity hover racer; night city,
 * neon circuit, desert, coast, mountain hairpins, rain, a strobe tunnel, ice, a bridge,
 * light trails and a salt flat. All drawn analytically (a ground-plane hit plus objects
 * projected into the view), no raymarching, so they stay cheap.
 *
 * The music: the camera covers a fixed distance per beat (speed follows the BPM, with a
 * surge on each beat); the world repeats every 16 beats of travel, so the beat clock's wrap
 * never jumps. Curves and banking follow the 16-beat phrase, a gear-shift jolt lands on each
 * bar start, a FOV punch and boost flames come on the downbeat when the energy is high, the
 * speed streaks follow the highs. kind: 'race' lets the director keep these for the fast,
 * high-energy moods (techno, hard techno, drum and bass).
 * All shaders written for this pack. Helper names start with "rc" or the scene's own prefix. */
(function (root) {
'use strict';

const KIT = `
#define RC_TAU 6.2831853
float rcSurge(float D){ return D*(u_beat + 0.18*sin(RC_TAU*u_beat)/RC_TAU); }
float rcPhrase(float a){ return sin(RC_TAU*u_beat/16.0 + a); }
float rcDrop(){ return u_bar*smoothstep(0.55, 0.9, u_energy); }
float rcJolt(){ return u_bar*u_bar*u_bar; }
vec2 rcPrj(vec3 L, vec3 ro, float pitch, float f){ float dz = max(L.z - ro.z, 0.02); return (L.xy - ro.xy)/dz*f - vec2(0.0, pitch); }
float rcPt(vec2 p, vec2 c, float r){ float d = length(p - c); return smoothstep(r, 0.0, d) + 0.3*r*r/(d*d + r*r); }
float rcLine(float x, float w){ return smoothstep(w, 0.0, abs(x)); }
float rcDash(float z, float len, float duty, float blur){ float q = fract(z/len); return smoothstep(-blur, blur, max(min(q, duty - q), q - 1.0)); }
float rcAsph(vec2 g, float s){ return 0.6*noise(vec2(g.x*40.0, g.y*40.0/(1.0 + 8.0*s))) + 0.4*noise(vec2(g.x*7.0, g.y*7.0/(1.0 + 4.0*s))); }
vec3 rcStreaks(vec2 p, vec3 col, float amt){
  float a = atan(p.y, p.x), r = length(p);
  float id = floor(a*55.0);
  float s = step(0.8, hash(vec2(id, 3.0)))*pow(fract(r*1.6 - u_time*(3.0 + 3.0*u_energy)*u_speed + hash(vec2(id, 9.0))), 7.0)*smoothstep(0.25, 0.8, r);
  return col*s*amt;
}
vec3 rcBoost(vec2 p, float amt){
  vec3 c = vec3(0.0);
  if (amt < 0.01) return c;
  for (int j = 0; j < 2; j++){
    float s = j == 0 ? -1.0 : 1.0;
    vec2 q = p - vec2(s*0.9, -0.56);
    vec2 dir = normalize(vec2(-s*0.75, 0.45));
    float al = dot(q, dir), ac = dot(q, vec2(-dir.y, dir.x));
    float len = 0.6*amt;
    float wd = (0.015 + 0.16*al)*(0.6 + 0.8*noise(vec2(al*14.0 - u_time*40.0, s*7.0)));
    float fl = step(0.0, al)*smoothstep(wd, 0.0, abs(ac))*smoothstep(len, len*0.3, al);
    c += mix(hsv(u_hue + 0.5, 0.25, 1.4), hsv(u_hue + 0.08, 0.9, 1.0), clamp(abs(ac)/max(wd, 1e-3) + al*1.5, 0.0, 1.0))*fl;
  }
  return c*amt;
}
vec3 rcPost(vec3 c, vec2 p, float drop){
  c += rcStreaks(p, hsv(u_hue + 0.5, 0.3, 1.0), 0.04 + 0.55*u_high);
  c += rcBoost(p, drop);
  return c*(1.0 - 0.35*smoothstep(0.45, 0.95, length(p)));
}
`;

(root.DJScenePacks = root.DJScenePacks || []).push([

{ name: 'Bumper city', soft: false, energy: 0.85, kind: 'race', code: KIT + `
vec3 bcWall(vec3 ro, vec3 rd){
  float sx = rd.x >= 0.0 ? 1.0 : -1.0;
  float tw = (sx*3.6 - ro.x)/(sx*max(abs(rd.x), 1e-4));
  vec3 h = ro + rd*tw;
  vec3 sky = hsv(u_hue + 0.04, 0.7, 0.03 + 0.16*exp(-abs(rd.y)*5.0));
  float z = mod(h.z, 96.0);
  float seg = floor(z/4.0);
  float bh = 2.5 + 9.0*hash(vec2(seg, sx*7.0));
  if (h.y > bh) return sky;
  vec2 w = vec2(z*1.5, h.y*2.0);
  vec2 wi = floor(w);
  float lit = step(0.6, hash(wi + vec2(sx*31.0, 0.0)));
  float win = step(0.25, fract(w.x))*step(0.3, fract(w.y))*step(2.0, h.y);
  vec3 c = hsv(u_hue + 0.03, 0.5, 0.03) + hsv(u_hue + 0.12*hash(wi), 0.35, 0.5)*lit*win;
  float sg = hash(vec2(seg*1.7, sx + 4.0));
  vec2 sl = vec2(fract(z/4.0) - 0.5, h.y - 1.4 - sg);
  vec2 bx = abs(sl) - vec2(0.3, 0.18);
  float bd = max(bx.x, bx.y);
  c += hsv(u_hue + (sg > 0.7 ? 0.5 : 0.0) + 0.08*sg, 0.8, 1.0)*(exp(-abs(bd)*70.0) + 0.3*step(bd, 0.0))*step(0.3, sg)*(0.5 + 1.3*spec(sg*0.7) + 0.4*u_pulse);
  return mix(sky, c, exp(-tw*0.02));
}
vec3 scene(vec2 p, vec2 uv){
  float drop = rcDrop();
  float f = 0.9 - 0.3*drop;
  float zc = rcSurge(6.0);
  float sway = 0.35*rcPhrase(u_seed*6.0);
  p *= rot(-0.04*rcPhrase(u_seed*6.0 + 1.0));
  float pitch = 0.07 + 0.04*rcJolt();
  vec3 ro = vec3(0.9 + sway, 0.16, zc);
  vec3 rd = normalize(vec3(p.x, p.y + pitch, f));
  vec3 c = bcWall(ro, rd);
  float ground = 0.0;
  if (rd.y < 0.0){
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    if (abs(g.x) < 3.6){
      ground = 1.0;
      float z = mod(g.z, 96.0), sp = 0.5 + u_energy, w = 0.02 + 0.002*tg;
      vec3 base = hsv(u_hue + 0.05, 0.25, 0.03)*(0.6 + 0.8*rcAsph(vec2(g.x, z), sp));
      float lines = rcLine(g.x, w)*rcDash(z, 4.0, 0.5, 0.05 + 0.1*sp/tg) + rcLine(abs(g.x) - 2.7, w);
      base += vec3(0.85, 0.85, 0.75)*lines*0.5;
      vec3 rr = normalize(vec3(rd.x + 0.03*(noise(vec2(g.x*4.0, z)) - 0.5), -rd.y, rd.z));
      float wet = 0.4 + 0.5*smoothstep(0.35, 0.7, noise(vec2(g.x, z)*0.6));
      c = base + bcWall(g, rr)*wet*(0.3 + 0.7*pow(1.0 + rd.y, 8.0));
    }
  }
  vec3 lampc = hsv(u_hue + 0.1, 0.45, 1.0);
  for (int i = 0; i < 6; i++){
    float zk = (floor(zc/6.0) + float(i) + 1.0)*6.0;
    float dz = max(zk - zc, 0.3);
    for (int j = 0; j < 2; j++){
      float s = j == 0 ? -1.0 : 1.0;
      c += lampc*rcPt(p, rcPrj(vec3(s*3.1, 4.5, zk), ro, pitch, f), 0.2*f/dz)*(0.6 + 0.4*u_level);
      c += lampc*ground*0.25*rcPt(p*vec2(1.0, 0.25), rcPrj(vec3(s*3.1, -4.5, zk), ro, pitch, f)*vec2(1.0, 0.25), 0.15*f/dz);
    }
  }
  float dz = 5.0 + 2.5*sin(u_time*0.3);
  vec3 tail = hsv(0.99, 0.85, 1.0);
  vec2 a = rcPrj(vec3(0.05, 0.0, zc + dz), ro, pitch, f), b = rcPrj(vec3(1.75, 1.2, zc + dz), ro, pitch, f);
  if (p.x > a.x && p.x < b.x && p.y > a.y && p.y < b.y) c = hsv(u_hue + 0.05, 0.4, 0.025) + c*0.15;
  for (int j = 0; j < 2; j++){
    float s = j == 0 ? -1.0 : 1.0;
    c += tail*rcPt(p, rcPrj(vec3(0.9 + s*0.6, 0.6, zc + dz), ro, pitch, f), 0.1*f/dz)*(1.0 + 0.8*u_pulse);
    c += tail*ground*0.4*rcPt(p*vec2(1.0, 0.2), rcPrj(vec3(0.9 + s*0.6, -0.6, zc + dz), ro, pitch, f)*vec2(1.0, 0.2), 0.08*f/dz);
  }
  return rcPost(c, p, drop);
}` },

{ name: 'Neon circuit', soft: false, energy: 0.9, kind: 'race', code: KIT + `
vec3 scene(vec2 p, vec2 uv){
  float drop = rcDrop();
  float f = 0.9 - 0.3*drop;
  float zc = rcSurge(6.0);
  float k = 0.018*rcPhrase(u_seed*6.0);
  p *= rot(-k*7.0);
  float pitch = 0.06 + 0.04*rcJolt();
  vec3 ro = vec3(0.0, 0.3, zc);
  vec3 rd = normalize(vec3(p.x, p.y + pitch, f));
  float y = p.y + pitch;
  vec3 c = hsv(u_hue + 0.7, 0.7, 0.015 + 0.06*exp(-max(y, 0.0)*8.0));
  c += hsv(u_hue + 0.5, 0.7, 1.0)*0.15*exp(-abs(y)*30.0)*(0.5 + spec(abs(p.x)));
  float ground = 0.0;
  if (rd.y < 0.0){
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float dz = g.z - zc, u = g.x - k*dz*dz, z = mod(g.z, 96.0);
    float w = 0.02 + 0.002*tg, sp = 0.5 + u_energy, au = abs(u);
    vec3 base = hsv(u_hue + 0.7, 0.3, 0.02)*(0.6 + 0.8*rcAsph(vec2(u, z), sp));
    if (au > 6.0 && au < 7.0){
      float st = rcDash(z, 2.0, 0.5, 0.04 + 0.2*sp/tg);
      base = mix(hsv(u_hue, 0.85, 0.9), hsv(u_hue + 0.5, 0.85, 0.9), st)*(0.5 + 0.6*u_bass);
    } else if (au >= 7.0) base = hsv(u_hue + 0.7, 0.5, 0.015);
    base += hsv(u_hue + 0.15, 0.4, 1.0)*rcLine(au - 5.8, w)*0.6;
    ground = 1.0;
    c = mix(c, base, exp(-tg*0.02));
  }
  for (int i = 0; i < 8; i++){
    float fi = float(7 - i);
    float zk = (floor(zc/6.0) + 1.0 + fi)*6.0;
    float dz = zk - zc;
    if (dz < 0.3) continue;
    float cx = k*dz*dz;
    vec2 a = rcPrj(vec3(cx - 6.6, 0.0, zk), ro, pitch, f), b = rcPrj(vec3(cx + 6.6, 4.0, zk), ro, pitch, f);
    vec2 cen = (a + b)*0.5, hs = (b - a)*0.5;
    vec2 q = abs(p - cen) - hs;
    float d = abs(max(q.x, q.y));
    float gid = mod(floor(zk/6.0), 16.0);
    float lev = spec(fract(gid*0.0625 + 0.03));
    float th = 0.08*f/dz;
    vec3 gc = hsv(u_hue + 0.5*mod(gid, 2.0) + 0.05*lev, 0.8, 1.0);
    c += gc*(smoothstep(th, 0.0, d) + 0.25*th/(d + th))*(0.4 + 1.2*lev + 0.5*u_pulse);
    vec2 am = rcPrj(vec3(cx - 6.6, -4.0, zk), ro, pitch, f);
    vec2 qm = abs(p - vec2(cen.x, (a.y + am.y)*0.5)) - vec2(hs.x, (a.y - am.y)*0.5);
    c += gc*ground*0.2*th/(abs(max(qm.x, qm.y)) + th)*(0.4 + lev);
  }
  return rcPost(c, p, drop);
}` },

{ name: 'Desert blast', soft: false, energy: 0.75, kind: 'race', code: KIT + `
vec3 scene(vec2 p, vec2 uv){
  float drop = rcDrop();
  float f = 0.95 - 0.3*drop;
  float zc = rcSurge(8.0);
  float k = 0.006*rcPhrase(u_seed*6.0);
  p *= rot(-k*8.0);
  float pitch = 0.05 + 0.04*rcJolt();
  vec3 ro = vec3(-1.6, 0.18, zc);
  float y = p.y + pitch;
  p.x += 0.004*sin(y*260.0 + u_time*9.0)*exp(-abs(y)*35.0);
  vec3 rd = normalize(vec3(p.x, y, f));
  vec2 sunp = vec2(0.45, 0.12 - pitch);
  float sd = length(p - sunp);
  vec3 c = mix(hsv(u_hue + 0.43, 0.6, 0.9), hsv(u_hue + 0.02*u_minor, 0.55, 0.3), smoothstep(-0.02, 0.5, y));
  c += hsv(u_hue + 0.47, 0.35, 1.0)*(smoothstep(0.05, 0.045, sd)*1.3 + exp(-sd*5.0)*0.3);
  float mx = p.x*2.0 + 5.0, mi = floor(mx), fx = fract(mx);
  float mesa = step(0.4, hash(vec2(mi, 2.0)))*(0.02 + 0.06*hash(vec2(mi, 5.0)))*smoothstep(0.0, 0.12, fx)*smoothstep(1.0, 0.88, fx);
  if (y > 0.0 && y < mesa) c = mix(hsv(u_hue + 0.42, 0.5, 0.18), c, 0.3);
  if (rd.y < 0.0){
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float dz = g.z - zc, u = g.x - k*dz*dz, z = mod(g.z, 128.0);
    float w = 0.02 + 0.002*tg, sp = 0.5 + u_energy;
    vec3 base;
    if (abs(u) < 3.6){
      base = hsv(u_hue + 0.42, 0.12, 0.12)*(0.65 + 0.7*rcAsph(vec2(u, z), sp));
      base += hsv(0.13, 0.85, 0.9)*(rcLine(u - 0.08, w) + rcLine(u + 0.08, w))*0.6;
      base += vec3(0.9)*rcLine(abs(u) - 3.4, w)*0.5;
      base += vec3(0.9)*rcLine(abs(u) - 1.75, w)*rcDash(z, 6.0, 0.4, 0.04 + 0.2*sp/tg)*0.5;
    } else base = hsv(u_hue + 0.44, 0.45, 0.3 + 0.08*noise(vec2(u*2.0, z*0.5)));
    base *= 0.75 + 0.4*exp(-abs(p.x - sunp.x)*2.0);
    c = mix(c, base, exp(-tg*0.012));
  }
  vec3 dark = hsv(u_hue + 0.42, 0.4, 0.05);
  vec2 prevTop = vec2(0.0);
  float havePrev = 0.0;
  for (int i = 0; i < 9; i++){
    float fi = float(8 - i);
    float zk = (floor(zc/8.0) + 1.0 + fi)*8.0;
    float dz = zk - zc;
    if (dz < 0.4){ havePrev = 0.0; continue; }
    float X = k*dz*dz - 5.0;
    vec2 a = rcPrj(vec3(X, 0.0, zk), ro, pitch, f), b = rcPrj(vec3(X, 5.0, zk), ro, pitch, f);
    float wd = 0.09*f/dz;
    if (abs(p.x - a.x) < wd && p.y > a.y && p.y < b.y) c = dark;
    if (abs(p.y - b.y + 1.5*wd) < wd*0.6 && abs(p.x - b.x) < wd*6.0) c = dark;
    if (havePrev > 0.5){
      vec2 pa = p - prevTop, ba = b - prevTop;
      float hh = clamp(dot(pa, ba)/dot(ba, ba), 0.0, 1.0);
      vec2 cp = prevTop + ba*hh - vec2(0.0, 0.25*hh*(1.0 - hh)*length(ba));
      if (length(p - cp) < 0.002 + 0.15*wd) c = mix(c, dark, 0.8);
    }
    prevTop = b; havePrev = 1.0;
  }
  return rcPost(c, p, drop);
}` },

{ name: 'Cliff coast', soft: false, energy: 0.8, kind: 'race', code: KIT + `
vec3 scene(vec2 p, vec2 uv){
  float drop = rcDrop();
  float f = 0.9 - 0.3*drop;
  float zc = rcSurge(6.0);
  float k = 0.016*rcPhrase(u_seed*6.0);
  p *= rot(-k*9.0);
  float pitch = 0.04 + 0.04*rcJolt();
  vec3 ro = vec3(1.0, 0.2, zc);
  vec3 rd = normalize(vec3(p.x, p.y + pitch, f));
  float y = p.y + pitch;
  vec2 sunp = vec2(0.5, 0.05 - pitch);
  float sd = length(p - sunp);
  vec3 c = mix(hsv(u_hue + 0.45, 0.75, 0.9), hsv(u_hue + 0.02*u_minor, 0.65, 0.14), smoothstep(-0.02, 0.45, y));
  c += hsv(u_hue + 0.47, 0.45, 1.0)*(smoothstep(0.06, 0.055, sd)*1.2 + exp(-sd*5.0)*0.35);
  if (rd.y < 0.0){
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float dz = g.z - zc, u = g.x - k*dz*dz, z = mod(g.z, 96.0);
    if (u < 4.4){
      float w = 0.02 + 0.002*tg, sp = 0.5 + u_energy;
      vec3 base = u > -2.4 ? hsv(u_hue + 0.42, 0.18, 0.11)*(0.6 + 0.8*rcAsph(vec2(u, z), sp)) : hsv(u_hue + 0.3, 0.45, 0.06 + 0.04*noise(vec2(u, z)*1.5));
      base += hsv(u_hue + 0.45, 0.25, 0.9)*(rcLine(u, w)*rcDash(z, 4.0, 0.5, 0.04 + 0.2*sp/tg) + rcLine(u - 2.2, w) + rcLine(u + 2.2, w))*0.55;
      base *= 0.6 + 0.6*exp(-abs(p.x - sunp.x)*2.0);
      c = mix(c, base, exp(-tg*0.02));
    } else {
      float ts = -(ro.y + 8.0)/rd.y;
      vec3 s = ro + rd*ts;
      float glit = pow(noise(vec2(s.x*2.0, mod(s.z, 96.0)*0.6) + vec2(0.0, u_time*0.6)), 6.0)*exp(-abs(p.x - sunp.x)*6.0)*3.0;
      c = mix(hsv(u_hue, 0.7, 0.12) + hsv(u_hue + 0.47, 0.5, 1.0)*glit*(0.6 + 0.5*u_mid), c, pow(1.0 + rd.y, 30.0));
    }
  }
  for (int i = 0; i < 12; i++){
    float fi = float(11 - i);
    float zk = (floor(zc/3.0) + 1.0 + fi)*3.0;
    float dz = zk - zc;
    if (dz < 0.3) continue;
    float X = k*dz*dz + 4.3;
    vec2 a = rcPrj(vec3(X, 0.0, zk), ro, pitch, f), b = rcPrj(vec3(X, 0.7, zk), ro, pitch, f);
    if (abs(p.x - a.x) < 0.06*f/dz && p.y > a.y && p.y < b.y) c = hsv(u_hue + 0.45, 0.3, 0.12);
    c += hsv(0.99, 0.8, 1.0)*rcPt(p, mix(a, b, 0.8), 0.04*f/dz)*(0.4 + 0.8*u_pulse);
  }
  return rcPost(c, p, drop);
}` },

{ name: 'Hairpin run', soft: false, energy: 0.8, kind: 'race', code: KIT + `
vec3 scene(vec2 p, vec2 uv){
  float drop = rcDrop();
  float f = 0.9 - 0.3*drop;
  float zc = rcSurge(5.0);
  float ph = rcPhrase(u_seed*6.0);
  float k = 0.05*sign(ph)*pow(abs(ph), 0.7);
  p *= rot(-k*5.0);
  float pitch = 0.03 + 0.04*rcJolt();
  vec3 ro = vec3(-0.9, 0.22, zc);
  vec3 rd = normalize(vec3(p.x, p.y + pitch, f));
  float y = p.y + pitch;
  vec3 c = mix(hsv(u_hue + 0.4, 0.5, 0.55), hsv(u_hue + 0.03*u_minor, 0.6, 0.1), smoothstep(-0.02, 0.5, y));
  float sx = p.x + k*6.0;
  for (int i = 0; i < 3; i++){
    float fi = float(2 - i);
    float amp = 0.22 - 0.05*fi;
    float rh = 0.03 + amp*(0.5*noise(vec2(sx*(1.5 + fi) + fi*7.0, fi)) + 0.5*abs(sin(sx*(2.0 + fi*1.7) + fi)));
    if (y > 0.0 && y < rh){
      c = hsv(u_hue + 0.05*fi, 0.4, 0.05 + 0.06*fi);
      if (rh - y < 0.015 && fi > 0.5) c = mix(c, vec3(0.85, 0.88, 0.95), 0.7);
    }
  }
  if (rd.y < 0.0){
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float dz = g.z - zc, u = g.x - k*dz*dz, z = mod(g.z, 80.0);
    float w = 0.02 + 0.002*tg, sp = 0.5 + u_energy;
    vec3 base;
    if (abs(u) < 3.2){
      base = hsv(u_hue + 0.05, 0.12, 0.08)*(0.6 + 0.8*rcAsph(vec2(u, z), sp));
      base += hsv(0.13, 0.8, 0.9)*rcLine(u, w)*0.5 + vec3(0.9)*rcLine(abs(u) - 3.0, w)*0.5;
    } else base = hsv(u_hue + 0.28, 0.4, 0.05 + 0.03*noise(vec2(u, z)));
    c = mix(c, base, exp(-tg*0.03));
  }
  for (int i = 0; i < 10; i++){
    float fi = float(9 - i);
    float zk = (floor(zc/2.5) + 1.0 + fi)*2.5;
    float dz = zk - zc;
    if (dz < 0.3) continue;
    for (int j = 0; j < 2; j++){
      float s = j == 0 ? -1.0 : 1.0;
      float X = k*dz*dz + s*3.5;
      vec2 a = rcPrj(vec3(X, 0.0, zk), ro, pitch, f), b = rcPrj(vec3(X, 0.8, zk), ro, pitch, f);
      if (abs(p.x - a.x) < 0.05*f/dz && p.y > a.y && p.y < b.y) c = vec3(0.75);
      c += hsv(s > 0.0 ? 0.08 : 0.99, 0.85, 1.0)*rcPt(p, mix(a, b, 0.82), 0.035*f/dz)*(0.5 + 0.9*u_pulse);
    }
  }
  return rcPost(c, p, drop);
}` },

{ name: 'Wet asphalt', soft: false, energy: 0.85, kind: 'race', code: KIT + `
vec3 scene(vec2 p, vec2 uv){
  float drop = rcDrop();
  float f = 0.9 - 0.3*drop;
  float zc = rcSurge(6.0);
  float k = 0.01*rcPhrase(u_seed*6.0);
  p *= rot(-k*6.0);
  float pitch = 0.05 + 0.03*rcJolt();
  vec3 ro = vec3(1.7, 0.12, zc);
  vec3 rd = normalize(vec3(p.x, p.y + pitch, f));
  float y = p.y + pitch;
  vec3 c = hsv(u_hue + 0.04, 0.6, 0.03 + 0.1*exp(-abs(y)*9.0));
  float bid = floor(p.x*25.0), bh = hash(vec2(bid, 4.0));
  vec2 bc = vec2((bid + 0.5)/25.0, 0.01 + 0.05*bh - pitch);
  float br = 0.012 + 0.01*bh;
  c += hsv(u_hue + 0.15*bh + 0.5*step(0.75, bh), 0.6, 1.0)*smoothstep(br, br*0.5, length(p - bc))*step(0.35, bh)*(0.4 + 0.4*spec(bh));
  float ground = 0.0;
  if (rd.y < 0.0){
    ground = 1.0;
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float dz = g.z - zc, u = g.x - k*dz*dz, z = mod(g.z, 96.0);
    float w = 0.02 + 0.002*tg, sp = 0.5 + u_energy;
    vec3 base = hsv(u_hue + 0.05, 0.2, 0.025)*(0.6 + 0.8*rcAsph(vec2(u, z), sp));
    base += vec3(0.8)*(rcLine(abs(u) - 1.75, w)*rcDash(z, 4.0, 0.45, 0.04 + 0.2*sp/tg) + rcLine(abs(u) - 5.25, w))*0.35;
    base += hsv(u_hue + 0.04, 0.5, 0.25)*pow(1.0 + rd.y, 10.0);
    c = mix(c, base, exp(-tg*0.015));
  }
  vec3 tail = hsv(0.99, 0.85, 1.0);
  for (int i = 0; i < 6; i++){
    float fi = float(5 - i);
    float dz = 4.0 + fi*6.0 + 3.0*sin(u_time*0.25 + fi*1.7);
    float lane = mod(fi, 3.0)*3.5 - 3.5 + 1.75;
    float cx = lane + k*dz*dz;
    vec2 a = rcPrj(vec3(cx - 0.85, 0.0, zc + dz), ro, pitch, f), b = rcPrj(vec3(cx + 0.85, 1.25, zc + dz), ro, pitch, f);
    vec2 cen = (a + b)*0.5;
    float mist = fbm(vec2((p.x - cen.x)/(b.x - a.x)*3.0, (p.y - a.y)/(b.y - a.y)*2.0 - u_time*2.0))*smoothstep(1.6, 0.0, length((p - vec2(cen.x, a.y))/(b - a + 1e-4)));
    if (p.x > a.x && p.x < b.x && p.y > a.y && p.y < b.y) c = hsv(u_hue + 0.05, 0.4, 0.02);
    c += hsv(0.99, 0.4, 0.5)*mist*0.35;
    for (int j = 0; j < 2; j++){
      float s = j == 0 ? -1.0 : 1.0;
      c += tail*rcPt(p, rcPrj(vec3(cx + s*0.6, 0.6, zc + dz), ro, pitch, f), 0.1*f/dz)*(0.9 + 0.8*u_pulse);
      vec2 rq = rcPrj(vec3(cx + s*0.6, -0.6, zc + dz), ro, pitch, f);
      c += tail*ground*0.5*rcPt(vec2(p.x, p.y*0.15), vec2(rq.x, rq.y*0.15), 0.06*f/dz);
    }
  }
  vec2 rq = p*vec2(70.0, 2.5) + vec2(0.0, u_time*9.0);
  float rain = step(0.94, hash(vec2(floor(rq.x), 1.0)))*smoothstep(0.3, 0.0, abs(fract(rq.y + hash(vec2(floor(rq.x), 2.0))) - 0.5));
  c += hsv(u_hue + 0.05, 0.2, 0.6)*rain*0.25;
  vec2 dq = p*vec2(14.0, 10.0);
  vec2 did = floor(dq), dfr = fract(dq) - 0.5;
  float dh = hash(did + 7.0);
  float ring = smoothstep(0.03, 0.0, abs(length(dfr - (vec2(hash(did), hash(did + 3.0)) - 0.5)*0.5) - 0.1 - 0.12*dh))*step(0.8, dh);
  c += hsv(u_hue + 0.1, 0.3, 0.8)*ring*0.2;
  return rcPost(c, p, drop);
}` },

{ name: 'Strobe tunnel', soft: false, energy: 0.95, kind: 'race', code: KIT + `
vec3 scene(vec2 p, vec2 uv){
  float drop = rcDrop();
  float f = 0.85 - 0.3*drop;
  float zc = rcSurge(6.0);
  float ph = fract(u_beat/8.0), kk = mod(floor(u_beat/8.0), 2.0);
  float sw = smoothstep(0.0, 0.25, ph);
  float lx = kk < 0.5 ? mix(1.4, -1.4, sw) : mix(-1.4, 1.4, sw);
  p *= rot((kk < 0.5 ? 0.05 : -0.05)*sin(3.14159*clamp(ph*4.0, 0.0, 1.0)));
  float pitch = 0.08 + 0.04*rcJolt();
  vec3 ro = vec3(lx, 0.15, zc);
  vec3 rd = normalize(vec3(p.x, p.y + pitch, f));
  float sgx = rd.x >= 0.0 ? 1.0 : -1.0;
  float tx = (sgx*3.2 - ro.x)/(sgx*max(abs(rd.x), 1e-4));
  float ty = rd.y > 0.0 ? (3.0 - ro.y)/rd.y : -ro.y/max(-rd.y, 1e-4);
  float t = min(tx, ty);
  vec3 h = ro + rd*t;
  float z = mod(h.z, 96.0);
  float cell = floor(z/6.0), fz = fract(z/6.0);
  float ring = exp(-abs(fz - 0.5)*mix(40.0, 8.0, u_energy));
  float lev = spec(fract(cell*0.0625 + 0.03));
  vec3 lc = hsv(u_hue + 0.1*mod(cell, 2.0), 0.6 - 0.1*u_minor, 1.0);
  vec3 c;
  if (tx < ty){
    vec2 tile = abs(fract(vec2(z*0.5, h.y*1.5)) - 0.5);
    c = hsv(u_hue + 0.05, 0.25, 0.1 + 0.06*step(0.45, max(tile.x, tile.y)));
    c += lc*exp(-abs(h.y - 2.3)*25.0)*(0.25 + ring*(0.8 + 1.4*lev));
    c += lc*ring*0.25*(0.5 + lev);
    c += hsv(u_hue + 0.5, 0.8, 1.0)*exp(-abs(h.y - 0.6)*60.0)*(0.3 + 0.8*u_mid);
  } else if (rd.y > 0.0){
    c = hsv(u_hue + 0.05, 0.2, 0.07);
    c += lc*exp(-abs(h.x)*2.5)*(0.15 + ring*(0.8 + 1.4*lev));
    float fan = step(fract(z/24.0), 0.06)*step(abs(abs(h.x) - 1.2), 0.5);
    c = mix(c, vec3(0.01), fan);
  } else {
    float w = 0.02 + 0.002*t, sp = 0.5 + u_energy;
    c = hsv(u_hue + 0.05, 0.15, 0.08)*(0.6 + 0.8*rcAsph(vec2(h.x, z), sp));
    c += vec3(0.85)*(rcLine(h.x, w)*rcDash(z, 3.0, 0.5, 0.05 + 0.2*sp/t) + rcLine(abs(h.x) - 3.0, w))*0.4;
    c += lc*ring*0.35*(0.4 + lev);
  }
  c *= exp(-t*0.03);
  c += hsv(u_hue + 0.1, 0.3, 1.0)*exp(-length(p - vec2(0.0, -0.02))*10.0)*(0.3 + 0.4*u_level);
  c += lc*0.3*u_pulse*smoothstep(0.7, 0.95, u_energy);
  return rcPost(c, p, drop);
}` },

{ name: 'Open wheel', soft: false, energy: 0.9, kind: 'race', code: KIT + `
vec3 scene(vec2 p, vec2 uv){
  float drop = rcDrop();
  float f = 0.85 - 0.25*drop;
  float zc = rcSurge(7.0);
  float k = 0.02*rcPhrase(u_seed*6.0);
  vec2 hp = p;
  p *= rot(-k*3.0);
  float pitch = 0.0 + 0.03*rcJolt();
  vec3 ro = vec3(0.0, 0.45, zc);
  vec3 rd = normalize(vec3(p.x, p.y + pitch, f));
  float y = p.y + pitch;
  vec3 c = mix(hsv(u_hue + 0.02, 0.3, 0.7), hsv(u_hue + 0.03*u_minor, 0.6, 0.3), smoothstep(0.0, 0.5, y));
  float gs = 0.04 + 0.03*step(0.5, fract(p.x*2.5 + k*20.0));
  if (y > 0.0 && y < gs){
    vec2 cq = floor(vec2(p.x*180.0, y*180.0));
    c = hsv(u_hue + 0.05, 0.3, 0.1) + hsv(hash(cq), 0.6, 0.7)*step(0.65, hash(cq))*0.25;
  }
  if (rd.y < 0.0){
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float dz = g.z - zc, u = g.x - k*dz*dz, z = mod(g.z, 112.0);
    float au = abs(u), sp = 0.5 + u_energy, w = 0.02 + 0.002*tg;
    vec3 m;
    if (au < 6.0) m = hsv(u_hue + 0.05, 0.1, 0.11)*(0.6 + 0.8*rcAsph(vec2(u, z), sp));
    else if (au < 7.0) m = mix(vec3(0.85), hsv(u_hue + 0.5, 0.85, 0.85), rcDash(z, 1.4, 0.5, 0.05 + 0.3*sp/tg));
    else m = hsv(u_hue + 0.3, 0.5, 0.15 + 0.05*noise(vec2(u, z)*2.0));
    m += vec3(0.85)*rcLine(au - 5.9, w)*0.6;
    c = mix(c, m, exp(-tg*0.015));
  }
  c = rcPost(c, p, drop);
  vec3 body = hsv(u_hue + 0.04, 0.5, 0.03);
  vec3 trim = hsv(u_hue, 0.8, 0.9);
  for (int j = 0; j < 2; j++){
    float s = j == 0 ? -1.0 : 1.0;
    vec2 q = hp - vec2(s*0.6, -0.42);
    vec2 e = abs(q) - vec2(0.13, 0.16);
    float wd = length(max(e, 0.0)) + min(max(e.x, e.y), 0.0) - 0.04;
    if (wd < 0.0){
      float tread = 0.5 + 0.5*sin(hp.y*60.0 + u_beat*60.0);
      c = vec3(0.02 + 0.02*tread*(1.0 - u_energy*0.7));
      c += trim*0.5*smoothstep(0.02, 0.0, abs(q.x + s*0.1))*step(abs(q.y), 0.12);
    }
    c += trim*0.4*smoothstep(0.006, 0.0, abs(wd));
    vec2 a1 = vec2(s*0.12, -0.32), b1 = vec2(s*0.47, -0.36);
    vec2 pa = hp - a1, ba = b1 - a1;
    float hh = clamp(dot(pa, ba)/dot(ba, ba), 0.0, 1.0);
    if (length(pa - ba*hh) < 0.008) c = body;
    a1 = vec2(s*0.1, -0.44); b1 = vec2(s*0.47, -0.47);
    pa = hp - a1; ba = b1 - a1;
    hh = clamp(dot(pa, ba)/dot(ba, ba), 0.0, 1.0);
    if (length(pa - ba*hh) < 0.008) c = body;
  }
  float nose = 0.05 + (-0.3 - hp.y)*0.45;
  if (hp.y < -0.3 && abs(hp.x) < nose){
    c = body + trim*0.6*smoothstep(0.012, 0.0, abs(abs(hp.x) - nose*0.5));
  }
  if (abs(hp.x) < 0.012 && hp.y > 0.22) c = body;
  float halo = abs(length((hp - vec2(0.0, -0.4))*vec2(0.55, 1.0)) - 0.88);
  if (halo < 0.018 && hp.y > 0.2) c = body + trim*0.2*smoothstep(0.018, 0.0, halo);
  return c;
}` },

{ name: 'Gravel rally', soft: false, energy: 0.8, kind: 'race', code: KIT + `
vec3 scene(vec2 p, vec2 uv){
  float drop = rcDrop();
  float f = 0.9 - 0.3*drop;
  float zc = rcSurge(5.0);
  float k = 0.03*rcPhrase(u_seed*6.0) + 0.012*sin(RC_TAU*u_beat/8.0);
  vec2 hp = p;
  p += vec2(sin(u_time*43.0), cos(u_time*37.0))*0.005*(0.3 + u_bass);
  p *= rot(-k*5.0);
  float pitch = 0.04 + 0.05*rcJolt();
  vec3 ro = vec3(0.0, 0.45, zc);
  vec3 rd = normalize(vec3(p.x, p.y + pitch, f));
  float y = p.y + pitch;
  vec3 haze = hsv(u_hue + 0.08, 0.3, 0.4);
  vec3 c = mix(hsv(u_hue + 0.1, 0.35, 0.75), hsv(u_hue + 0.03*u_minor, 0.45, 0.35), smoothstep(0.0, 0.5, y));
  if (rd.y < 0.0){
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float dz = g.z - zc, u = g.x - k*dz*dz, z = mod(g.z, 80.0);
    float sp = 0.5 + u_energy;
    float grav = 0.5*noise(vec2(u*30.0, z*30.0/(1.0 + 6.0*sp))) + 0.5*noise(vec2(u*5.0, z*2.0));
    vec3 road = hsv(u_hue + 0.09, 0.4, 0.14 + 0.12*grav);
    road -= 0.05*smoothstep(0.2, 0.0, abs(abs(u) - 0.75));
    vec3 verge = hsv(u_hue + 0.25, 0.45, 0.06 + 0.05*noise(vec2(u, z)*1.5));
    c = mix(road, verge, smoothstep(1.9, 2.5, abs(u)));
    c = mix(c, haze, 1.0 - exp(-tg*0.05));
  }
  for (int i = 0; i < 10; i++){
    float fi = float(9 - i);
    float zk = (floor(zc/2.5) + 1.0 + fi)*2.5;
    float dz = zk - zc;
    if (dz < 0.4) continue;
    for (int j = 0; j < 2; j++){
      float s = j == 0 ? -1.0 : 1.0;
      float zi = mod(zk, 80.0);
      float X = k*dz*dz + s*(2.8 + 3.0*hash(vec2(zi, s)));
      vec2 a = rcPrj(vec3(X, 0.0, zk), ro, pitch, f);
      float wd = (0.18 + 0.12*hash(vec2(s, zi)))*f/dz;
      if (abs(p.x - a.x) < wd && p.y > a.y) c = mix(hsv(u_hue + 0.1, 0.4, 0.04 + 0.04*(p.x - a.x)/wd), haze, 1.0 - exp(-dz*0.05));
      vec2 b = rcPrj(vec3(X, 3.0, zk), ro, pitch, f);
      float crown = length((p - b)/vec2(5.0*wd, 3.0*wd));
      if (crown < 1.0 + 0.3*noise((p - b)*40.0/max(wd*40.0, 1e-3))) c = mix(hsv(u_hue + 0.28, 0.5, 0.05), haze, 1.0 - exp(-dz*0.05));
    }
  }
  float dzc = 9.0 + 2.0*sin(u_time*0.4);
  vec2 car = rcPrj(vec3(k*dzc*dzc + 0.2*sin(u_time*1.3), 0.4, zc + dzc), ro, pitch, f);
  vec2 cq = (p - car)/vec2(0.12, 0.06)*dzc*0.1;
  if (abs(cq.x) < 1.0 && abs(cq.y) < 1.0) c = hsv(u_hue + 0.5, 0.5, 0.06);
  float dust = fbm(vec2((p.x - car.x)*4.0, (p.y - car.y)*5.0 - u_time*1.5))*exp(-length((p - car - vec2(0.0, 0.03))*vec2(2.5, 4.0)));
  c = mix(c, hsv(u_hue + 0.1, 0.25, 0.65), clamp(dust*1.6*(0.5 + 0.8*u_bass), 0.0, 0.9));
  float kick = fbm(vec2(hp.x*3.0, hp.y*4.0 - u_time*2.5))*smoothstep(-0.1, -0.45, hp.y);
  c = mix(c, hsv(u_hue + 0.1, 0.25, 0.55), clamp(kick*u_bass*1.2, 0.0, 0.7));
  c = rcPost(c, p, drop);
  float hood = -0.38 + 0.06*(1.0 - hp.x*hp.x);
  if (hp.y < hood){
    c = hsv(u_hue + 0.5, 0.5, 0.05) + hsv(u_hue + 0.1, 0.3, 0.6)*smoothstep(0.03, 0.0, hood - hp.y)*0.5;
    c += hsv(u_hue, 0.8, 0.8)*smoothstep(0.012, 0.0, abs(hp.x))*0.4;
  }
  return c;
}` },

{ name: 'Drift smoke', soft: false, energy: 0.85, kind: 'race', code: KIT + `
vec2 dsPrj(vec3 L, vec3 ro, float yaw, float pitch, float f){
  vec3 v = L - ro; v.xz *= rot(-yaw);
  return v.xy/max(v.z, 0.02)*f - vec2(0.0, pitch);
}
vec3 scene(vec2 p, vec2 uv){
  float drop = rcDrop();
  float f = 0.85 - 0.25*drop;
  float zc = rcSurge(5.0);
  float ph = rcPhrase(u_seed*6.0);
  float k = 0.025*ph;
  float yaw = 0.5*ph;
  vec2 hp = p;
  p *= rot(0.06*ph);
  float pitch = 0.06 + 0.04*rcJolt();
  vec3 ro = vec3(0.0, 0.3, zc);
  vec3 rd = normalize(vec3(p.x, p.y + pitch, f));
  rd.xz *= rot(yaw);
  float y = p.y + pitch;
  vec3 c = hsv(u_hue + 0.04, 0.6, 0.04 + 0.2*exp(-abs(y)*7.0));
  if (rd.y < 0.0){
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float dz = g.z - zc, u = g.x - k*dz*dz, z = mod(g.z, 80.0);
    float au = abs(u), sp = 0.5 + u_energy, w = 0.03 + 0.002*tg;
    vec3 m = hsv(u_hue + 0.05, 0.15, 0.11)*(0.6 + 0.8*rcAsph(vec2(u, z), sp));
    float marks = smoothstep(0.12, 0.0, abs(fract(u*0.35 + 0.4*sin(z*0.21)) - 0.5) - 0.38);
    m *= 1.0 - 0.6*marks;
    if (au > 5.0 && au < 5.8) m = mix(hsv(u_hue, 0.85, 0.8), hsv(u_hue + 0.5, 0.85, 0.8), rcDash(z, 1.5, 0.5, 0.05 + 0.2*sp/tg))*(0.6 + 0.5*u_bass);
    else if (au >= 5.8) m = hsv(u_hue + 0.04, 0.4, 0.015);
    m += vec3(0.8)*rcLine(au - 4.9, w)*0.4;
    c = mix(c, m, exp(-tg*0.03));
  }
  for (int i = 0; i < 8; i++){
    float fi = float(7 - i);
    float zk = (floor(zc/5.0) + 1.0 + fi)*5.0;
    float dz = zk - zc;
    for (int j = 0; j < 2; j++){
      float s = j == 0 ? -1.0 : 1.0;
      vec3 L = vec3(k*dz*dz + s*7.0, 6.0, zk);
      vec3 v = L - ro; v.xz *= rot(-yaw);
      if (v.z < 0.3) continue;
      c += hsv(u_hue + 0.1 + 0.4*step(0.0, s), 0.5, 1.0)*rcPt(p, dsPrj(L, ro, yaw, pitch, f), 0.25*f/v.z)*(0.5 + 0.5*u_level);
    }
  }
  float side = sign(ph);
  float smoke = fbm(vec2(hp.x*2.2 + side*u_time*1.2, hp.y*3.0 + u_time*0.4));
  smoke *= smoothstep(0.25, -0.35, hp.y)*(0.35 + 0.65*smoothstep(0.0, 0.6, abs(ph)))*smoothstep(-0.9, 0.3, hp.x*side);
  vec3 sc = mix(hsv(u_hue + 0.05, 0.2, 0.25), hsv(u_hue + 0.5, 0.5, 0.6), 0.5 + 0.5*sin(hp.x*3.0 + u_time));
  c = mix(c, sc*(0.7 + 0.5*u_pulse), clamp(smoke*smoke*2.2, 0.0, 0.85));
  return rcPost(c, p, drop);
}` },

{ name: 'Knee down', soft: false, energy: 0.9, kind: 'race', code: KIT + `
vec3 scene(vec2 p, vec2 uv){
  float drop = rcDrop();
  float f = 0.85 - 0.25*drop;
  float zc = rcSurge(7.0);
  float sl = sin(3.14159265*u_beat/8.0);
  float lean = 0.75*sign(sl)*pow(abs(sl), 0.5);
  float k = -lean*0.05;
  vec2 hp = p;
  p *= rot(lean);
  float pitch = 0.05 + 0.04*rcJolt();
  vec3 ro = vec3(0.0, 0.5 - 0.3*abs(lean), zc);
  vec3 rd = normalize(vec3(p.x, p.y + pitch, f));
  float y = p.y + pitch;
  vec3 c = hsv(u_hue + 0.03*u_minor, 0.6, 0.05 + 0.2*exp(-max(y, 0.0)*5.0));
  for (int j = 0; j < 4; j++){
    float fj = float(j);
    c += hsv(u_hue + 0.1, 0.3, 1.0)*rcPt(p, vec2(-0.9 + fj*0.6, 0.18 - pitch), 0.03)*(0.6 + 0.4*u_level);
  }
  if (rd.y < 0.0){
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float dz = g.z - zc, u = g.x - k*dz*dz, z = mod(g.z, 112.0);
    float au = abs(u), sp = 0.5 + u_energy;
    vec3 m;
    if (au < 5.0) m = hsv(u_hue + 0.05, 0.12, 0.15)*(0.6 + 0.8*rcAsph(vec2(u, z), sp));
    else if (au < 6.0) m = mix(vec3(0.85), hsv(u_hue + 0.5, 0.85, 0.85), rcDash(z, 1.2, 0.5, 0.05 + 0.4*u_bass*exp(-tg*0.15)));
    else m = hsv(u_hue + 0.3, 0.4, 0.1 + 0.05*noise(vec2(u, z)));
    m *= 0.6 + 0.6*exp(-pow(mod(g.z, 14.0) - 7.0, 2.0)*0.02);
    c = mix(c, m, exp(-tg*0.02));
  }
  c = rcPost(c, p, drop);
  float side = -sign(lean);
  float sparkAmt = smoothstep(0.35, 0.65, abs(lean));
  vec2 org = vec2(side*0.62, -0.5);
  for (int i = 0; i < 14; i++){
    float fi = float(i);
    float h = hash(vec2(fi, 11.0));
    float life = fract(u_time*(2.5 + h) + h*7.0);
    vec2 dir = normalize(vec2(side*(0.3 + 0.8*h), 0.2 + 0.6*hash(vec2(fi, 4.0))));
    vec2 sp2 = org + dir*life*0.45 - vec2(0.0, 0.25*life*life);
    vec2 q = hp - sp2;
    float along = dot(q, dir), across = dot(q, vec2(-dir.y, dir.x));
    float st = smoothstep(0.004, 0.0, abs(across))*smoothstep(0.04, 0.0, abs(along + 0.02))*(1.0 - life);
    c += hsv(0.08, 0.7, 1.0)*st*sparkAmt*2.0;
  }
  float scr = length((hp - vec2(0.0, -0.66))*vec2(0.85, 1.6));
  if (scr < 0.3){
    c = hsv(u_hue + 0.04, 0.4, 0.02);
    float leds = step(abs(hp.y + 0.43), 0.012)*step(abs(hp.x), 0.16)*step(0.3, fract(hp.x*40.0));
    c += hsv(u_hue + 0.3*(hp.x + 0.16)/0.32, 0.8, 1.0)*leds*(0.15 + 0.85*step((hp.x + 0.16)/0.32, u_level*1.2));
    c += hsv(u_hue + 0.5, 0.8, 1.0)*step(length(hp - vec2(0.0, -0.39)), 0.012)*u_bar*2.0;
  }
  return c;
}` },

{ name: 'Hover racer', soft: false, energy: 0.9, kind: 'race', code: KIT + `
vec3 scene(vec2 p, vec2 uv){
  float drop = rcDrop();
  float f = 0.85 - 0.3*drop;
  float zc = rcSurge(8.0);
  float th = 0.95*rcPhrase(u_seed*6.0);
  float pitch = 0.07 + 0.04*rcJolt();
  float R = 5.0;
  float hov = 0.55 + 0.05*sin(u_time*3.0) + 0.08*u_bass;
  vec2 cen = vec2(0.0, R);
  vec3 ro = vec3((R - hov)*sin(th), R - (R - hov)*cos(th), zc);
  vec3 rd = normalize(vec3(p.x, p.y + pitch, f));
  rd.xy *= rot(th);
  vec2 o = ro.xy - cen;
  float a = dot(rd.xy, rd.xy), b = dot(o, rd.xy), cc = dot(o, o) - R*R;
  float t = (-b + sqrt(max(b*b - a*cc, 0.0)))/max(a, 1e-5);
  vec3 h = ro + rd*t;
  float ang = atan(h.x, -(h.y - R));
  vec3 c;
  vec3 sky = hsv(u_hue + 0.65, 0.6, 0.02 + 0.06*smoothstep(0.0, 0.5, rd.y));
  vec2 sq = vec2(atan(rd.x, rd.z), rd.y);
  sky += vec3(step(0.993, hash(floor(sq*140.0))))*0.6;
  float tower = step(0.0, rd.y)*step(rd.y, 0.04 + 0.12*hash(vec2(floor(sq.x*20.0), 3.0)));
  sky = mix(sky, hsv(u_hue + 0.6, 0.5, 0.05) + hsv(u_hue + 0.1, 0.5, 1.0)*step(0.85, hash(floor(sq*vec2(300.0, 400.0))))*0.4, tower);
  if (abs(ang) < 1.65 && t < 200.0){
    float z = mod(h.z, 128.0);
    float s = ang*R;
    float chev = fract(z/8.0 - abs(s)*0.08);
    float pad = smoothstep(0.08, 0.0, abs(chev - 0.5) - 0.02)*step(abs(s), 2.5);
    float cell = mod(floor(z/8.0), 16.0);
    float lev = spec(fract(cell*0.0625 + 0.03));
    vec2 gq = abs(fract(vec2(s*0.5, z*0.5)) - 0.5);
    c = hsv(u_hue + 0.62, 0.4, 0.03 + 0.02*step(0.47, max(gq.x, gq.y)));
    c += hsv(u_hue + 0.1*cell*0.1, 0.8, 1.0)*pad*(0.4 + 1.3*lev + 0.5*u_pulse);
    c += hsv(u_hue + 0.5, 0.8, 1.0)*rcLine(abs(s) - 4.2, 0.08 + 0.003*t)*(0.4 + 0.8*u_mid);
    c += hsv(u_hue + 0.85, 0.8, 1.0)*rcLine(abs(ang) - 1.6, 0.02)*(0.8 + 0.5*u_bass);
    c = mix(sky, c, exp(-t*0.02));
  } else c = sky;
  vec2 hp = p;
  c = rcPost(c, hp, drop);
  return c;
}` },

{ name: 'Ice road', soft: false, energy: 0.75, kind: 'race', code: KIT + `
vec3 scene(vec2 p, vec2 uv){
  float drop = rcDrop();
  float f = 0.9 - 0.3*drop;
  float zc = rcSurge(5.0);
  float k = 0.015*rcPhrase(u_seed*6.0);
  p *= rot(-k*6.0);
  float pitch = 0.05 + 0.04*rcJolt();
  vec3 ro = vec3(-0.9, 0.2, zc);
  vec3 rd = normalize(vec3(p.x, p.y + pitch, f));
  float y = p.y + pitch;
  vec3 c = hsv(u_hue - 0.02 + 0.03*u_minor, 0.6, 0.02 + 0.09*exp(-max(y, 0.0)*7.0));
  float aur = exp(-pow((y - 0.28 - 0.05*sin(p.x*3.0 + u_time*0.3))*9.0, 2.0))*(0.5 + 0.5*sin(p.x*12.0 + u_time));
  c += hsv(u_hue + 0.35, 0.6, 0.35)*aur*0.4*(0.5 + u_mid);
  if (rd.y < 0.0){
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float dz = g.z - zc, u = g.x - k*dz*dz, z = mod(g.z, 80.0);
    float au = abs(u), sp = 0.5 + u_energy, w = 0.02 + 0.002*tg;
    float head = exp(-pow(u - ro.x, 2.0)*0.12)*smoothstep(35.0, 1.0, tg);
    vec3 m;
    if (au < 2.8){
      m = hsv(u_hue - 0.02, 0.35, 0.06)*(0.6 + 0.8*rcAsph(vec2(u, z), sp));
      m += hsv(u_hue, 0.25, 0.8)*head*(0.25 + 0.6*pow(1.0 + rd.y, 6.0));
      m += vec3(0.8)*rcLine(u, w)*rcDash(z, 4.0, 0.4, 0.04 + 0.2*sp/tg)*0.25;
    } else {
      float mound = noise(vec2(u*0.8, z*0.5));
      m = vec3(0.6, 0.65, 0.75)*(0.25 + 0.35*mound)*(0.4 + 1.2*head + 0.25*smoothstep(3.5, 2.8, au));
    }
    c = mix(c, m, exp(-tg*0.035));
  }
  for (int i = 0; i < 10; i++){
    float fi = float(9 - i);
    float zk = (floor(zc/4.0) + 1.0 + fi)*4.0;
    float dz = zk - zc;
    if (dz < 0.4) continue;
    for (int j = 0; j < 2; j++){
      float s = j == 0 ? -1.0 : 1.0;
      float zi = mod(zk, 80.0);
      float X = k*dz*dz + s*(4.5 + 3.0*hash(vec2(zi, s + 2.0)));
      vec2 a = rcPrj(vec3(X, 0.0, zk), ro, pitch, f), b = rcPrj(vec3(X, 3.5, zk), ro, pitch, f);
      float hh = (p.y - a.y)/max(b.y - a.y, 1e-4);
      float wd = (1.1*(1.0 - hh))*f/dz;
      if (hh > 0.0 && hh < 1.0 && abs(p.x - a.x) < wd){
        float snowy = step(0.5, fract(hh*5.0 + 0.3));
        c = mix(hsv(u_hue + 0.3, 0.4, 0.03), vec3(0.55, 0.6, 0.7)*0.5, snowy*0.6)*exp(-dz*0.03);
      }
    }
  }
  for (int l = 0; l < 3; l++){
    float fl = float(l);
    float sc = 6.0 + fl*5.0;
    vec2 q = p*sc;
    float r = length(q);
    float an = atan(q.y, q.x);
    float aid = floor(an*12.0 + fl*3.0);
    float h = hash(vec2(aid, fl));
    float rr = fract(h*7.0 + u_time*(0.6 + fl*0.3 + u_energy)*u_speed);
    float dd = abs(r/sc - rr*0.9) + abs(fract(an*12.0 + fl*3.0) - 0.5)*r/sc*0.25;
    c += vec3(0.85, 0.9, 1.0)*smoothstep(0.012*rr + 0.002, 0.0, dd)*step(0.5, h)*0.8;
  }
  return rcPost(c, p, drop);
}` },

{ name: 'Light trails', soft: false, energy: 0.85, kind: 'race', code: KIT + `
float ltRibbon(vec3 ro, vec3 rd, float hy, float lane, float k, float W, float sp, float ofs){
  float t = (hy - ro.y)/rd.y;
  if (t <= 0.0) return 0.0;
  vec3 q = ro + rd*t;
  float dz = q.z - ro.z;
  float u = q.x - k*dz*dz - lane;
  float gap = smoothstep(0.1, 0.25, fract((mod(q.z, W) - u_time*sp)/9.0 + ofs));
  return rcLine(u, 0.03 + 0.004*t)*gap*exp(-t*0.01);
}
vec3 scene(vec2 p, vec2 uv){
  float drop = rcDrop();
  float f = 0.9 - 0.3*drop;
  float zc = rcSurge(6.0);
  float k = 0.012*rcPhrase(u_seed*6.0);
  p *= rot(-k*6.0);
  float pitch = 0.05 + 0.03*rcJolt();
  vec3 ro = vec3(1.75, 0.3, zc);
  vec3 rd = normalize(vec3(p.x, p.y + pitch, f));
  float y = p.y + pitch;
  vec3 c = hsv(u_hue + 0.05, 0.6, 0.04 + 0.22*exp(-abs(y)*6.0));
  vec3 red = hsv(0.99, 0.85, 1.0), white = hsv(u_hue + 0.1, 0.2, 1.0), lamp = hsv(u_hue + 0.08, 0.5, 1.0);
  if (rd.y > 0.0){
    for (int i = 0; i < 3; i++){
      float fi = float(i);
      float lane = 1.75 + 3.5*(fi - 1.0);
      c += red*ltRibbon(ro, rd, 0.55, lane - 0.6, k, 96.0, 4.0 + fi, fi*0.37)*(0.6 + 0.6*spec(0.1 + fi*0.2));
      c += red*ltRibbon(ro, rd, 0.55, lane + 0.6, k, 96.0, 4.0 + fi, fi*0.37)*(0.6 + 0.6*spec(0.1 + fi*0.2));
      c += white*ltRibbon(ro, rd, 0.65, -lane - 0.6, k, 96.0, -14.0 - fi*2.0, fi*0.53)*(0.5 + 0.5*u_high);
      c += white*ltRibbon(ro, rd, 0.65, -lane + 0.6, k, 96.0, -14.0 - fi*2.0, fi*0.53)*(0.5 + 0.5*u_high);
    }
    c += lamp*(ltRibbon(ro, rd, 7.0, 7.5, k, 96.0, 0.0, 0.0) + ltRibbon(ro, rd, 7.0, -7.5, k, 96.0, 0.0, 0.0))*1.5*(0.5 + 0.5*u_pulse);
  } else {
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float dz = g.z - zc, u = g.x - k*dz*dz, z = mod(g.z, 96.0);
    float w = 0.02 + 0.002*tg, sp = 0.5 + u_energy;
    vec3 m = hsv(u_hue + 0.05, 0.2, 0.07)*(0.6 + 0.8*rcAsph(vec2(u, z), sp));
    m += vec3(0.8)*(rcLine(abs(u) - 3.5, w)*rcDash(z, 4.0, 0.4, 0.04 + 0.2*sp/tg) + rcLine(abs(u) - 0.1, w) + rcLine(abs(u) - 7.0, w))*0.3;
    float refl = 0.0;
    for (int i = 0; i < 3; i++){
      float fi = float(i);
      float lane = 1.75 + 3.5*(fi - 1.0);
      refl += ltRibbon(ro, rd, -0.55, lane, k, 96.0, 4.0 + fi, fi*0.37);
    }
    m += red*refl*0.5;
    c = mix(c, m, exp(-tg*0.015));
  }
  return rcPost(c, p, drop);
}` },

{ name: 'Bridge sprint', soft: false, energy: 0.8, kind: 'race', code: KIT + `
vec3 scene(vec2 p, vec2 uv){
  float drop = rcDrop();
  float f = 0.9 - 0.3*drop;
  float zc = rcSurge(6.0);
  p *= rot(-0.03*rcPhrase(u_seed*6.0));
  float pitch = 0.0 + 0.04*rcJolt();
  vec3 ro = vec3(1.8, 0.25, zc);
  vec3 rd = normalize(vec3(p.x, p.y + pitch, f));
  float y = p.y + pitch;
  vec3 c = mix(hsv(u_hue + 0.05, 0.6, 0.12), hsv(u_hue + 0.03*u_minor, 0.7, 0.02), smoothstep(0.0, 0.4, y));
  float bi = floor(p.x*30.0 + 70.0);
  float bh = 0.015 + 0.06*pow(hash(vec2(bi, 5.0)), 2.0);
  if (y > 0.0 && y < bh) c = hsv(u_hue, 0.5, 0.03) + hsv(u_hue + 0.1, 0.4, 0.8)*step(0.8, hash(floor(vec2(p.x*300.0, y*300.0))))*0.6;
  if (rd.y < 0.0){
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float z = mod(g.z, 96.0);
    if (abs(g.x) < 5.2){
      float w = 0.02 + 0.002*tg, sp = 0.5 + u_energy;
      vec3 m = hsv(u_hue + 0.05, 0.15, 0.05)*(0.6 + 0.8*rcAsph(vec2(g.x, z), sp));
      m += vec3(0.85)*(rcLine(abs(g.x) - 1.75, w)*rcDash(z, 4.0, 0.45, 0.04 + 0.2*sp/tg) + rcLine(abs(g.x) - 4.9, w))*0.4;
      m += hsv(u_hue + 0.1, 0.5, 1.0)*exp(-pow(mod(g.z, 12.0) - 6.0, 2.0)*0.15)*exp(-pow(abs(g.x) - 4.5, 2.0)*0.3)*0.3;
      c = mix(c, m, exp(-tg*0.02));
    } else {
      float ts = -(ro.y + 25.0)/rd.y;
      vec3 s = ro + rd*ts;
      float sh = pow(noise(vec2(s.x*0.4, mod(s.z, 96.0)*0.15) + vec2(0.0, u_time*0.2)), 4.0);
      vec3 water = hsv(u_hue, 0.6, 0.02) + hsv(u_hue + 0.1, 0.5, 1.0)*sh*exp(-abs(p.x - 0.3)*3.0)*0.6;
      c = mix(water, c, pow(1.0 + rd.y, 20.0));
    }
  }
  vec3 steel = hsv(u_hue + 0.5, 0.25, 0.3);
  for (int i = 0; i < 16; i++){
    float fi = float(15 - i);
    float zk = (floor(zc/2.0) + 1.0 + fi)*2.0;
    float dz = zk - zc;
    if (dz < 0.4) continue;
    float cz = fract(zk/48.0) - 0.5;
    float hgt = 1.5 + 14.0*cz*cz*4.0;
    for (int j = 0; j < 2; j++){
      float s = j == 0 ? -1.0 : 1.0;
      vec2 a = rcPrj(vec3(s*5.6, 0.0, zk), ro, pitch, f), b = rcPrj(vec3(s*5.6, hgt, zk), ro, pitch, f);
      if (abs(p.x - a.x) < 0.02*f/dz && p.y > a.y && p.y < b.y) c = steel*exp(-dz*0.02);
      c += hsv(u_hue + 0.1, 0.4, 1.0)*rcPt(p, b, 0.05*f/dz)*0.5;
    }
  }
  for (int i = 0; i < 2; i++){
    float zk = (floor(zc/48.0) + 1.0 + float(i))*48.0;
    float dz = zk - zc;
    if (dz < 0.5) continue;
    for (int j = 0; j < 2; j++){
      float s = j == 0 ? -1.0 : 1.0;
      vec2 a = rcPrj(vec3(s*6.2, 0.0, zk), ro, pitch, f), b = rcPrj(vec3(s*6.2, 16.0, zk), ro, pitch, f);
      if (abs(p.x - a.x) < 0.6*f/dz && p.y > a.y && p.y < b.y) c = hsv(u_hue + 0.5, 0.3, 0.06 + 0.06*step(0.5, fract((p.y - a.y)/(b.y - a.y)*8.0)));
      c += hsv(0.99, 0.8, 1.0)*rcPt(p, b, 0.25*f/dz)*(0.5 + 0.8*u_pulse);
    }
    vec2 l = rcPrj(vec3(-6.2, 14.0, zk), ro, pitch, f), r = rcPrj(vec3(6.2, 14.8, zk), ro, pitch, f);
    if (p.x > l.x && p.x < r.x && p.y > l.y && p.y < r.y) c = hsv(u_hue + 0.5, 0.3, 0.06);
  }
  return rcPost(c, p, drop);
}` },

{ name: 'Salt flat', soft: false, energy: 0.7, kind: 'race', code: KIT + `
vec3 sfSky(vec3 d){
  float y = d.y;
  vec3 c = mix(hsv(u_hue + 0.45, 0.75, 0.95), hsv(u_hue + 0.02*u_minor, 0.6, 0.18), smoothstep(-0.02, 0.45, abs(y)));
  float sd = length(vec2(d.x/d.z - 0.15, abs(y)/d.z - 0.04));
  c += hsv(u_hue + 0.47, 0.4, 1.0)*(smoothstep(0.05, 0.045, sd)*1.3 + exp(-sd*5.0)*0.35)*(0.9 + 0.3*u_level);
  return c;
}
vec3 scene(vec2 p, vec2 uv){
  float drop = rcDrop();
  float f = 0.9 - 0.3*drop;
  float zc = rcSurge(6.0);
  float yaw = 0.08*rcPhrase(u_seed*6.0);
  p *= rot(-yaw*0.8);
  float pitch = 0.04 + 0.03*rcJolt();
  vec3 ro = vec3(0.0, 0.1, zc);
  vec3 rd = normalize(vec3(p.x, p.y + pitch, f));
  rd.xz *= rot(yaw);
  vec3 c = sfSky(rd);
  float y = p.y + pitch;
  float mnt = 0.012 + 0.02*noise(vec2(p.x*4.0 + 3.0, 0.0));
  if (y > 0.0 && y < mnt) c = mix(c, hsv(u_hue + 0.5, 0.3, 0.25), 0.6);
  if (rd.y < 0.0){
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float z = mod(g.z, 96.0);
    float sp = 0.5 + u_energy;
    vec2 q = vec2(g.x, z/(1.0 + 1.5*sp))*0.9 + 0.3*vec2(noise(vec2(g.x, z)*0.7), noise(vec2(z, g.x)*0.7));
    float l1 = abs(fract(q.x) - 0.5);
    float l2 = abs(fract(dot(q, vec2(0.5, 0.866))) - 0.5);
    float l3 = abs(fract(dot(q, vec2(-0.5, 0.866))) - 0.5);
    float crack = smoothstep(0.47, 0.5, max(l1, max(l2, l3)));
    vec3 salt = vec3(0.85, 0.82, 0.78)*hsv(u_hue + 0.45, 0.15, 1.0)*(0.55 + 0.25*noise(vec2(g.x*3.0, z*3.0)));
    salt *= 1.0 - 0.45*crack;
    float tracks = smoothstep(0.2, 0.0, abs(abs(g.x - 0.6*sin(z*0.05)) - 0.9))*0.3;
    salt *= 1.0 - tracks;
    float wet = smoothstep(0.45, 0.7, noise(vec2(g.x*0.3, z*0.2)));
    vec3 refl = sfSky(vec3(rd.x, -rd.y, rd.z));
    float fres = 0.2 + 0.8*pow(1.0 + rd.y, 8.0);
    vec3 m = mix(salt*0.8, refl, wet*fres);
    c = mix(c, m, exp(-tg*0.01));
  }
  return rcPost(c, p, drop);
}` },

]);
})(typeof window !== 'undefined' ? window : globalThis);
