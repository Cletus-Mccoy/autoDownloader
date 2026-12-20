/* Resident DJ visuals: scene pack "dancers". Each scene is { name, soft, energy, code };
 * see dj_scenes.js for the shader header (music uniforms, helpers) every scene gets.
 *
 * Every scene shares one procedural dancer (DN below): a skeleton of hips, spine, neck, head,
 * arms (shoulder, elbow, hand) and legs (hip, knee, ankle, foot). A pose is 12 numbers:
 *   bd = hip x, hip y offset, spine lean, head tilt
 *   hd = left/right hand targets (relative to the chest), ft = left/right foot targets (ground = 0)
 * Elbows and knees come from two-bone IK, so feet stay planted and knees bend when the hips drop.
 * Moves are functions of the beat clock (hips lowest on each beat, head bob a bit behind it,
 * depth from bass, size from energy); a dancer switches move every bar (or 2) and blends into it.
 * Figure units: about 1.0 tall, feet at y = 0. All shapes are original. */
(function (root) {
'use strict';

const DN = `
float dnCap(vec2 p, vec2 a, vec2 b, float r){ vec2 pa = p - a, ba = b - a; float h = clamp(dot(pa, ba)/max(dot(ba, ba), 1e-6), 0.0, 1.0); return length(pa - ba*h) - r; }
float dnSmin(float a, float b, float k){ float h = clamp(0.5 + 0.5*(b - a)/k, 0.0, 1.0); return mix(b, a, h) - k*h*(1.0 - h); }
vec2 dnBend(vec2 a, vec2 t, float l1, float l2, vec2 pref){
  vec2 d = t - a;
  float len = max(length(d), 1e-4);
  float L = clamp(len, 0.02, l1 + l2 - 0.002);
  vec2 dir = d/len;
  float an = acos(clamp((l1*l1 + L*L - l2*l2)/(2.0*l1*L), -1.0, 1.0));
  vec2 j1 = a + rot(an)*dir*l1, j2 = a + rot(-an)*dir*l1;
  return mix(j2, j1, smoothstep(-0.01, 0.01, dot(j1 - j2, pref)));
}
vec2 dnReach(vec2 j, vec2 t, float l2){ vec2 d = t - j; return j + d/max(length(d), 1e-4)*l2; }
float dnPick(float h, float style){
  float i = floor(h*4.0);
  if (style < 0.5) return floor(h*8.99);
  if (style < 1.5) return i < 0.5 ? 4.0 : (i < 1.5 ? 6.0 : (i < 2.5 ? 0.0 : 8.0));
  if (style < 3.5) return i < 0.5 ? 5.0 : (i < 1.5 ? 6.0 : (i < 2.5 ? 5.0 : 1.0));
  if (style < 4.5) return i < 0.5 ? 6.0 : (i < 1.5 ? 8.0 : (i < 2.5 ? 6.0 : 0.0));
  if (style < 5.5) return i < 0.5 ? 0.0 : (i < 1.5 ? 1.0 : (i < 2.5 ? 3.0 : 7.0));
  return i < 1.5 ? 2.0 : 0.0;
}
vec4 dnRobo(float k){
  k = mod(k, 16.0);
  return vec4(-(0.08 + 0.2*hash(vec2(k, 1.0))), -0.24 + 0.5*hash(vec2(k, 2.0)), 0.08 + 0.2*hash(vec2(k, 3.0)), -0.24 + 0.5*hash(vec2(k, 4.0)));
}
// m: 0 two-step, 1 arm pump, 2 side step + clap, 3 running man, 4 disco point, 5 robot, 6 body wave, 7 jump, 8 spin, 9 toprock, 10 freeze
void dnMove(float m, float beat, float E, out vec4 bd, out vec4 hd, out vec4 ft, out float sx){
  float ph = fract(beat), k = floor(beat);
  float down = 0.5 + 0.5*cos(6.2831853*beat);
  float alt = cos(3.1415927*beat);
  float sn = sin(3.1415927*beat);
  float D = (0.014 + 0.03*u_bass)*(0.5 + 0.6*E);
  float head = 0.13*cos(6.2831853*(beat - 0.18));
  bd = vec4(0.0, -D*down, 0.0, head);
  hd = vec4(-0.15, -0.2, 0.15, -0.2);
  ft = vec4(-0.1, 0.0, 0.1, 0.0);
  sx = 1.0;
  if (m < 0.5){
    bd.x = 0.045*alt; bd.z = -0.07*alt;
    ft = vec4(-0.09 - 0.05*max(-alt, 0.0), 0.06*E*max(sn, 0.0), 0.09 + 0.05*max(alt, 0.0), 0.06*E*max(-sn, 0.0));
    hd = vec4(-0.15 + 0.05*alt, -0.12 + 0.08*down, 0.15 + 0.05*alt, -0.12 + 0.08*(1.0 - down));
  } else if (m < 1.5){
    float pump = down*down;
    bd.z = 0.05*alt; bd.y *= 1.5;
    float sideR = step(0.0, alt);
    hd = vec4(-0.13 - 0.02*pump, mix(-0.02 + 0.36*pump*(0.6 + 0.5*E), -0.17, sideR), 0.1 + 0.02*pump, mix(-0.17, -0.02 + 0.36*pump*(0.6 + 0.5*E), sideR));
    hd = mix(hd, vec4(-0.12, -0.02 + 0.36*pump, 0.12, -0.02 + 0.36*pump), smoothstep(0.7, 0.9, E));
    ft = vec4(-0.13, 0.0, 0.13, 0.0);
  } else if (m < 2.5){
    float s4 = sin(1.5707963*beat);
    bd.x = 0.07*s4; bd.z = -0.05*s4;
    ft = vec4(-0.09 + 0.08*sin(1.5707963*beat - 0.5), 0.035*max(0.0, cos(1.5707963*beat - 0.5)), 0.09 + 0.08*sin(1.5707963*beat + 0.5), 0.035*max(0.0, -cos(1.5707963*beat + 0.5)));
    float cl = pow(down, 3.0);
    hd = vec4(-(0.02 + 0.14*(1.0 - cl)), 0.02 - 0.06*(1.0 - cl), 0.02 + 0.14*(1.0 - cl), 0.02 - 0.06*(1.0 - cl));
  } else if (m < 3.5){
    bd.y *= 1.7; bd.z = 0.05*alt;
    ft = vec4(-0.05, 0.19*(0.5 + 0.6*E)*max(sn, 0.0), 0.05, 0.19*(0.5 + 0.6*E)*max(-sn, 0.0));
    hd = vec4(-0.15, -0.16 + 0.24*max(-sn, 0.0), 0.15, -0.16 + 0.24*max(sn, 0.0));
  } else if (m < 4.5){
    float pt = 0.5 + 0.5*alt;
    bd.x = 0.05*alt; bd.z = 0.11*alt;
    hd = vec4(-0.12, -0.15, mix(-0.07, 0.3, pt), mix(-0.3, 0.42, pt));
    ft = vec4(-0.1, 0.0, 0.13 + 0.05*pt, 0.03*pt);
  } else if (m < 5.5){
    float t = smoothstep(0.0, 0.1, ph);
    hd = mix(dnRobo(k - 1.0), dnRobo(k), t);
    bd.y = -0.02*(1.0 - t);
    bd.z = 0.0;
    bd.w = mix(0.4*(hash(vec2(mod(k - 1.0, 16.0), 7.0)) - 0.5), 0.4*(hash(vec2(mod(k, 16.0), 7.0)) - 0.5), t);
    ft = vec4(-0.11, 0.0, 0.11, 0.0);
  } else if (m < 6.5){
    bd.x = 0.06*sn; bd.z = -0.2*sin(3.1415927*beat - 0.9); bd.w = 0.22*sin(3.1415927*beat - 1.8);
    float wv = sin(3.1415927*beat - 0.4);
    hd = vec4(-0.14 + 0.1*wv, 0.27 + 0.04*cos(3.1415927*beat), 0.14 + 0.1*wv, 0.27 - 0.04*cos(3.1415927*beat));
    ft = vec4(-0.12, 0.0, 0.12, 0.0);
  } else if (m < 7.5){
    float j = 4.0*ph*(1.0 - ph)*(0.5 + 0.6*E);
    float hgt = 0.13*j;
    float cr = exp(-ph*9.0) + exp(-(1.0 - ph)*9.0);
    bd.y = hgt - 2.2*D*cr;
    ft = vec4(-0.08, hgt*1.25, 0.08, hgt*1.25);
    hd = vec4(-0.18, 0.28 + 0.05*j, 0.18, 0.28 + 0.05*j);
  } else if (m < 8.5){
    float sp = fract(beat/4.0);
    sx = cos(6.2831853*smoothstep(0.15, 0.85, sp));
    hd = vec4(-0.28, 0.04 + 0.04*sn, 0.28, 0.04 - 0.04*sn);
    ft = vec4(-0.05, 0.0, 0.05, 0.0);
    bd.y *= 0.6;
  } else if (m < 9.5){
    bd.y *= 1.3; bd.x = 0.03*alt; bd.z = 0.1*alt;
    ft = vec4(-0.1 + 0.17*max(sn, 0.0), 0.04*max(sn, 0.0), 0.1 - 0.17*max(-sn, 0.0), 0.04*max(-sn, 0.0));
    hd = vec4(-0.08 + 0.03*alt, 0.03, 0.1 + 0.03*alt, 0.06);
  } else {
    bd = vec4(-0.05, -0.25, -1.15, 0.35);
    hd = vec4(0.02, -0.34, 0.16, 0.18);
    ft = vec4(0.25, 0.42, 0.38, 0.24);
  }
}
void dnPoseAt(float beat, float seed, float E, float per, float style, float ep, out vec4 bd, out vec4 hd, out vec4 ft, out float sx){
  vec4 b1, h1, f1; float s1;
  if (style > 1.5 && style < 2.5){
    float ib = mod(beat, 8.0);
    float wf = 1.0 - smoothstep(0.8, 1.4, ib) + smoothstep(7.6, 8.0, ib);
    dnMove(9.0, beat, E, bd, hd, ft, sx);
    if (wf > 0.0){ dnMove(10.0, beat, E, b1, h1, f1, s1); bd = mix(bd, b1, wf); hd = mix(hd, h1, wf); ft = mix(ft, f1, wf); }
    return;
  }
  float n = 16.0/per;
  float seg = floor(beat/per);
  float into = beat - seg*per;
  float m1 = dnPick(hash(vec2(seg + seed*13.7, ep + seed*3.1)), style);
  dnMove(m1, beat, E, bd, hd, ft, sx);
  float w = smoothstep(0.0, 0.8, into);
  if (w < 1.0){
    float m0 = dnPick(hash(vec2(mod(seg - 1.0, n) + seed*13.7, ep + seed*3.1)), style);
    dnMove(m0, beat, E, b1, h1, f1, s1);
    bd = mix(b1, bd, w); hd = mix(h1, hd, w); ft = mix(f1, ft, w); sx = mix(s1, sx, w);
  }
}
void dnPoseFull(float beat, float seed, float E, float per, float style, float up, out vec4 bd, out vec4 hd, out vec4 ft, out float sx){
  float ep = floor(u_time/48.0);
  dnPoseAt(beat, seed, E, per, style, ep, bd, hd, ft, sx);
  float we = smoothstep(46.8, 48.0, mod(u_time, 48.0));
  if (we > 0.0){
    vec4 b2, h2, f2; float s2;
    dnPoseAt(beat, seed, E, per, style, ep + 1.0, b2, h2, f2, s2);
    bd = mix(bd, b2, we); hd = mix(hd, h2, we); ft = mix(ft, f2, we); sx = mix(sx, s2, we);
  }
  if (up > 0.0){
    float wv = 0.05*sin(3.1415927*beat + seed*6.0);
    hd = mix(hd, vec4(-0.1 + wv, 0.34, 0.1 + wv, 0.34), up);
  }
}
float dnFig(vec2 q, vec4 bd, vec4 hd, vec4 ft, float sx, float th){
  q.x /= max(abs(sx), 0.35);
  vec2 H = vec2(bd.x, 0.48 + bd.y);
  vec2 up = vec2(sin(bd.z), cos(bd.z));
  vec2 rt = vec2(up.y, -up.x);
  vec2 C = H + up*0.27;
  vec2 N = C + up*0.055;
  vec2 Hd = N + vec2(sin(bd.z + bd.w), cos(bd.z + bd.w))*0.075;
  vec2 SL = C - rt*0.095 - up*0.012, SR = C + rt*0.095 - up*0.012;
  vec2 PL = H - rt*0.055, PR = H + rt*0.055;
  vec2 tL = C + hd.xy, tR = C + hd.zw;
  vec2 eL = dnBend(SL, tL, 0.14, 0.14, vec2(-0.5, -1.0)), eR = dnBend(SR, tR, 0.14, 0.14, vec2(0.5, -1.0));
  vec2 wL = dnReach(eL, tL, 0.14), wR = dnReach(eR, tR, 0.14);
  vec2 aLt = ft.xy + vec2(0.0, 0.03), aRt = ft.zw + vec2(0.0, 0.03);
  vec2 kL = dnBend(PL, aLt, 0.24, 0.24, vec2(-1.0, 0.15)), kR = dnBend(PR, aRt, 0.24, 0.24, vec2(1.0, 0.15));
  vec2 aL = dnReach(kL, aLt, 0.24), aR = dnReach(kR, aRt, 0.24);
  float k = 0.03*th;
  float d = dnCap(q, H + up*0.03, C, 0.062*th);
  d = dnSmin(d, dnCap(q, SL, SR, 0.042*th), k);
  d = dnSmin(d, dnCap(q, PL, PR, 0.05*th), k);
  d = dnSmin(d, dnCap(q, C, N, 0.027*th), k*0.6);
  d = min(d, length(q - Hd) - 0.064*th);
  d = dnSmin(d, dnCap(q, SL, eL, 0.033*th), k*0.5);
  d = dnSmin(d, dnCap(q, eL, wL, 0.027*th), k*0.5);
  d = dnSmin(d, dnCap(q, SR, eR, 0.033*th), k*0.5);
  d = dnSmin(d, dnCap(q, eR, wR, 0.027*th), k*0.5);
  d = min(d, length(q - wL) - 0.032*th);
  d = min(d, length(q - wR) - 0.032*th);
  d = dnSmin(d, dnCap(q, PL, kL, 0.048*th), k*0.5);
  d = dnSmin(d, dnCap(q, kL, aL, 0.037*th), k*0.5);
  d = dnSmin(d, dnCap(q, PR, kR, 0.048*th), k*0.5);
  d = dnSmin(d, dnCap(q, kR, aR, 0.037*th), k*0.5);
  d = dnSmin(d, dnCap(q, aL, aL + vec2(-0.05, -0.022), 0.024*th), k*0.4);
  d = dnSmin(d, dnCap(q, aR, aR + vec2(0.05, -0.022), 0.024*th), k*0.4);
  return d*max(abs(sx), 0.35);
}
float dnDance(vec2 q, float beat, float seed, float E, float th, float per, float style, float up){
  vec4 bd, hd, ft; float sx;
  dnPoseFull(beat, seed, E, per, style, up, bd, hd, ft, sx);
  return dnFig(q, bd, hd, ft, sx, th);
}
bool dnIn(vec2 q){ return abs(q.x) < 0.56 && q.y > -0.08 && q.y < 1.22; }
`;

(root.DJScenePacks = root.DJScenePacks || []).push([
{ name: 'Solo dancer', soft: false, energy: 0.7, code: DN + `
vec3 scene(vec2 p, vec2 uv){
  float bar = floor(u_beat/4.0);
  vec3 bg = hsv(u_hue + 0.13*mod(bar + floor(u_seed*4.0), 4.0), 0.75 - 0.12*u_minor, 0.5 + 0.3*u_bar);
  vec2 cc = p - vec2(0.0, 0.08);
  float r = length(cc), a = atan(cc.y, cc.x);
  bg *= 0.3 + 0.7*exp(-r*1.7);
  bg += hsv(u_hue + 0.5, 0.45, 1.0)*0.1*step(0.5, fract(a*1.9099 + u_beat*0.125))*exp(-r*1.4)*(0.4 + u_pulse);
  float S = 0.8;
  vec2 q = (p - vec2(0.0, -0.43))/S;
  float d = 10.0;
  if (dnIn(q)) d = dnDance(q, u_beat, u_seed, u_energy, 1.0, 4.0, 0.0, 0.0)*S;
  float aa = 1.5/u_res.y;
  float sil = smoothstep(aa, -aa, d);
  vec3 c = bg;
  if (p.y < -0.43) c = hsv(u_hue + 0.6, 0.5, 0.05) + bg*0.25*smoothstep(-0.6, -0.43, p.y);
  float sh = exp(-pow(length((p - vec2(0.0, -0.435))*vec2(1.0, 7.0))*3.5, 2.0));
  c *= 1.0 - 0.7*sh;
  c = mix(c, hsv(u_hue + 0.6, 0.5, 0.015), sil);
  c += hsv(u_hue + 0.5, 0.55, 1.0)*smoothstep(0.005, 0.0, abs(d))*(0.5 + 0.8*u_pulse);
  return c;
}` },
{ name: 'Line dance', soft: false, energy: 0.65, code: DN + `
vec3 scene(vec2 p, vec2 uv){
  float fl = -0.3, sp = 0.35, S = 0.4;
  vec3 c = hsv(u_hue + 0.65, 0.7, 0.03 + 0.05*uv.y);
  float id = clamp(floor(p.x/sp + 0.5), -2.0, 2.0);
  float lx = p.x - id*sp;
  float cone = smoothstep(0.03 + 0.2*(0.5 - p.y), 0.0, abs(lx))*step(fl, p.y)*smoothstep(0.55, -0.1, p.y);
  vec3 col = hsv(u_hue + 0.06*id, 0.7 - 0.1*u_minor, 1.0);
  c += col*cone*0.22*(0.5 + 0.8*spec(0.1 + 0.15*(id + 2.0)) + 0.5*u_pulse);
  float y = p.y >= fl ? p.y : 2.0*fl - p.y;
  vec2 q = vec2(lx, y - fl)/S;
  float aa = 1.5/u_res.y;
  if (dnIn(q) && abs(p.x) < 2.6*sp){
    float d = dnDance(q, u_beat, u_seed, u_energy, 1.0, 4.0, 0.0, 0.0)*S;
    float sil = smoothstep(aa, -aa, d);
    vec3 body = mix(col*0.9, hsv(u_hue + 0.06*id + 0.1, 0.5, 1.0), q.y)*(0.55 + 0.5*u_pulse);
    vec3 fig = body*sil + col*smoothstep(0.006, 0.0, abs(d))*0.6;
    c += p.y >= fl ? fig : fig*0.25;
  }
  if (p.y < fl) c *= 0.8 + 0.2*sin(p.y*260.0);
  c += col*0.3*smoothstep(0.003, 0.0, abs(p.y - fl))*(0.5 + u_bar);
  return c;
}` },
{ name: 'Crowd', soft: false, energy: 0.85, code: DN + `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  vec3 c = hsv(u_hue + 0.65, 0.7, 0.03 + 0.1*uv.y);
  for (int i = 0; i < 5; i++){
    float fi = float(i);
    vec2 o = vec2((fi - 2.0)*0.42, 0.56);
    float a = 0.5*sin(t*0.6 + fi*1.3);
    vec2 dir = vec2(sin(a), -cos(a)), d = p - o;
    float al = dot(d, dir), ac = abs(d.x*dir.y - d.y*dir.x);
    c += hsv(u_hue + 0.1*fi - 0.05*u_minor, 0.6, 1.0)*step(0.0, al)*smoothstep(0.02 + 0.09*al, 0.0, ac)*exp(-al*1.1)*(0.25 + 0.9*spec(0.05 + fi*0.15))*(0.5 + 0.7*u_pulse);
  }
  c += hsv(u_hue + 0.05, 0.5, 1.0)*0.2*exp(-abs(p.y + 0.02)*4.0)*(0.4 + 0.8*u_bar);
  float up = smoothstep(0.65, 0.9, u_energy)*(0.75 + 0.25*u_bar);
  float aa = 1.5/u_res.y;
  for (int r = 0; r < 3; r++){
    float fr = float(r);
    float S = fr < 0.5 ? 0.2 : (fr < 1.5 ? 0.3 : 0.48);
    float sp = fr < 0.5 ? 0.24 : (fr < 1.5 ? 0.36 : 0.56);
    float fy = fr < 0.5 ? -0.2 : (fr < 1.5 ? -0.4 : -0.74);
    float off = fr*0.13 + 0.05;
    float id = floor((p.x + off)/sp + 0.5);
    vec2 q = vec2(p.x + off - id*sp, p.y - fy)/S;
    if (dnIn(q)){
      float h = hash(vec2(id, fr + 3.0));
      float b = mod(u_beat + (h - 0.5)*0.14, 16.0);
      float d = dnDance(q, b, h, u_energy*(0.6 + 0.6*h), 1.0 + 0.2*(h - 0.5), 4.0, 5.0, up*step(0.25, h))*S;
      float sil = smoothstep(aa, -aa, d);
      c = mix(c, hsv(u_hue + 0.6, 0.5, 0.05*(2.0 - fr)), sil);
      c += hsv(u_hue + 0.12*h, 0.45, 1.0)*smoothstep(0.004, 0.0, abs(d))*(0.5 - 0.12*fr)*(0.6 + 0.6*u_pulse);
    }
  }
  return c;
}` },
{ name: 'Disco dancer', soft: false, energy: 0.65, code: DN + `
vec3 scene(vec2 p, vec2 uv){
  float hor = 0.02, fl = -0.36;
  vec3 c = hsv(u_hue + 0.7, 0.6, 0.02 + 0.04*uv.y);
  float bt = floor(u_beat);
  if (p.y < hor){
    float z = 0.25/(hor - p.y);
    vec2 g = vec2(p.x*z*2.2, z*2.0);
    vec2 id = floor(g), f = fract(g);
    float h = hash(id + bt*0.917);
    float lit = step(0.5, h)*(0.55 + 0.6*u_pulse);
    vec2 e = min(f, 1.0 - f);
    float tile = smoothstep(0.0, 0.08, min(e.x, e.y));
    c = hsv(u_hue + 0.25*floor(h*4.0)/4.0 + 0.5*step(0.88, h), 0.8 - 0.1*u_minor, 1.0)*lit*tile*exp(-z*0.12)*0.8 + hsv(u_hue + 0.6, 0.5, 0.02);
  } else {
    vec2 s = vec2(p.x*24.0, p.y*24.0 + u_time*0.3);
    float st = step(0.97, hash(floor(s)))*smoothstep(0.35, 0.1, length(fract(s) - 0.5));
    c += hsv(u_hue + 0.1, 0.3, 1.0)*st*(0.3 + 0.7*u_high);
  }
  float S = 0.62;
  vec2 q = (p - vec2(0.0, fl))/S;
  float aa = 1.5/u_res.y;
  if (dnIn(q)){
    float d = dnDance(q, u_beat, u_seed, u_energy, 1.0, 4.0, 1.0, 0.0)*S;
    float sil = smoothstep(aa, -aa, d);
    vec3 body = hsv(u_hue + 0.08 - 0.12*q.y, 0.55, 0.12 + 0.75*(1.0 - q.y)*(0.7 + 0.5*u_pulse));
    c = mix(c, body, sil);
    c += hsv(u_hue + 0.5, 0.6, 1.0)*smoothstep(0.005, 0.0, abs(d))*0.6;
  }
  c += hsv(u_hue + 0.1, 0.4, 1.0)*0.25*exp(-length((p - vec2(0.0, fl))*vec2(1.0, 5.0))*5.0)*(0.5 + u_bar);
  return c;
}` },
{ name: 'Breakdancer', soft: false, energy: 0.85, code: DN + `
vec3 scene(vec2 p, vec2 uv){
  float fl = -0.38;
  float ib = mod(u_beat, 8.0);
  float frz = 1.0 - smoothstep(0.8, 1.4, ib) + smoothstep(7.6, 8.0, ib);
  vec3 c = hsv(u_hue + 0.62, 0.35, 0.04 + 0.05*noise(p*30.0));
  vec2 sp = (p - vec2(0.0, fl))*vec2(1.0, 4.0);
  c += hsv(u_hue + 0.08, 0.5, 1.0)*0.35*exp(-dot(sp, sp)*3.0)*(0.6 + 0.8*frz);
  c += hsv(u_hue, 0.6, 1.0)*0.08*exp(-length(p - vec2(0.0, 0.1))*2.5)*(0.6 + u_bass);
  float a = atan(p.y - 0.0, p.x);
  float rays = step(0.6, fract(a*3.8197 + 0.3*floor(u_beat/8.0)))*smoothstep(0.15, 0.6, length(p));
  c += hsv(u_hue + 0.5, 0.7, 1.0)*0.25*rays*frz*u_bar;
  float S = 0.66;
  vec2 q = (p - vec2(0.05, fl))/S;
  float aa = 1.5/u_res.y;
  if (dnIn(q)){
    float d = dnDance(q, u_beat, u_seed, u_energy, 1.0, 4.0, 2.0, 0.0)*S;
    float sil = smoothstep(aa, -aa, d);
    c = mix(c, hsv(u_hue + 0.6, 0.4, 0.02), sil);
    c += hsv(u_hue + 0.1*frz, 0.7 - 0.1*u_minor, 1.0)*smoothstep(0.006, 0.0, abs(d))*(0.7 + 0.7*u_pulse);
    c += hsv(u_hue + 0.5, 0.6, 1.0)*0.25*exp(-abs(d)*40.0)*frz;
  }
  return c;
}` },
{ name: 'Popper', soft: false, energy: 0.75, code: DN + `
vec3 scene(vec2 p, vec2 uv){
  float hor = -0.05, fl = -0.38;
  vec3 c = vec3(0.0);
  if (p.y < hor){
    float z = 0.3/(hor - p.y + 0.002);
    vec2 g = vec2(p.x*z, z + u_beat*0.25);
    vec2 gl = abs(fract(g) - 0.5);
    c += hsv(u_hue + 0.55, 0.8, 1.0)*smoothstep(0.03 + 0.01*z, 0.0, min(gl.x, gl.y*0.8))*exp(-0.08*z)*(0.3 + 0.5*u_bass);
  }
  c += hsv(u_hue + 0.6, 0.7, 0.05)*smoothstep(0.6, -0.2, abs(p.y - hor));
  float S = 0.64;
  vec2 q = (p - vec2(0.0, fl))/S;
  if (dnIn(q)){
    float d = dnDance(q, u_beat, u_seed, u_energy, 1.0, 4.0, 3.0, 0.0)*S;
    float hit = pow(u_pulse, 2.0);
    c = mix(c, vec3(0.0), smoothstep(0.002, -0.002, d));
    c += hsv(u_hue + 0.05*q.y - 0.05*u_minor, 0.8, 1.0)*(0.005/(abs(d) + 0.005))*smoothstep(0.12, 0.0, abs(d))*(0.7 + 0.8*hit);
  }
  return c;
}` },
{ name: 'Shadow screen', soft: false, energy: 0.55, code: DN + `
vec3 scene(vec2 p, vec2 uv){
  float fl = -0.42;
  vec3 la = hsv(u_hue + 0.05, 0.7 - 0.1*u_minor, 1.0), lb = hsv(u_hue + 0.5, 0.6, 1.0);
  float glow = 0.35 + 0.65*exp(-length(p - vec2(0.0, 0.05))*1.6);
  float fabric = 0.93 + 0.07*sin(p.x*900.0)*sin(p.y*900.0);
  float zz = 0.06*sin(3.1415927*u_beat/8.0);
  float S = 0.78 + zz;
  vec2 q1 = (p - vec2(-0.025, fl))/S, q2 = (p - vec2(0.025, fl))/S;
  float d1 = 10.0, d2 = 10.0;
  vec4 bd, hd, ft; float sx;
  dnPoseFull(u_beat, u_seed, u_energy, 4.0, 0.0, 0.0, bd, hd, ft, sx);
  if (dnIn(q1)) d1 = dnFig(q1, bd, hd, ft, sx, 1.0)*S;
  if (dnIn(q2)) d2 = dnFig(q2, bd, hd, ft, sx, 1.0)*S;
  float blur = 0.006 + 0.025*(0.5 + 0.5*sin(3.1415927*u_beat/8.0 + 1.5));
  float sa = smoothstep(-blur, blur, d1), sb = smoothstep(-blur, blur, d2);
  vec3 c = (la*sa*0.5 + lb*sb*0.35)*glow*fabric*(0.55 + 0.35*u_level + 0.25*u_pulse);
  vec2 fr = abs(p) - vec2(0.8, 0.46);
  c *= smoothstep(0.0, -0.02, max(fr.x, fr.y));
  c += hsv(u_hue + 0.08, 0.5, 1.0)*0.15*u_bar*glow;
  return c;
}` },
{ name: 'Glow sticks', soft: false, energy: 0.8, code: DN + `
vec3 scene(vec2 p, vec2 uv){
  float fl = -0.36, sp = 0.56, S = 0.58;
  vec3 c = hsv(u_hue + 0.65, 0.6, 0.015 + 0.02*uv.y);
  float id = clamp(floor(p.x/sp + 0.5), -1.0, 1.0);
  vec2 q = vec2(p.x - id*sp, p.y - fl)/S;
  if (dnIn(q)){
    float h = hash(vec2(id, 9.0 + floor(u_seed*7.0)));
    vec3 col = hsv(u_hue + 0.3*id - 0.05*u_minor, 0.8, 1.0);
    for (int i = 0; i < 4; i++){
      float fi = float(i);
      float b = mod(u_beat - fi*0.06 + id*0.02, 16.0);
      float d = dnDance(q, b, h + id, u_energy, 0.28, 4.0, 0.0, 0.0)*S;
      float g = 0.0035/(abs(d) + 0.0035)*smoothstep(0.1, 0.0, abs(d));
      c += col*g*(fi < 0.5 ? 0.55*(0.7 + 0.6*u_pulse) : 0.16*(1.0 - fi*0.25));
    }
  }
  c += hsv(u_hue, 0.6, 1.0)*0.25*smoothstep(0.003, 0.0, abs(p.y - fl + 0.01))*(0.4 + u_bar);
  return c;
}` },
{ name: 'Dance-off', soft: false, energy: 0.8, code: DN + `
vec3 scene(vec2 p, vec2 uv){
  float fl = -0.4, S = 0.6;
  float k = floor(u_beat/8.0), t = u_beat - k*8.0;
  float sw = smoothstep(7.5, 8.0, t);
  float leftLeads = mod(k, 2.0) < 0.5 ? 1.0 : 0.0;
  float wl = mix(leftLeads, 1.0 - leftLeads, sw);
  float side = p.x < 0.0 ? -1.0 : 1.0;
  float lead = side < 0.0 ? wl : 1.0 - wl;
  vec3 col = hsv(u_hue + (side < 0.0 ? 0.0 : 0.5) - 0.05*u_minor, 0.75, 1.0);
  vec3 c = col*(0.03 + 0.1*lead*(0.6 + 0.6*u_pulse))*smoothstep(1.2, 0.0, length(p - vec2(side*0.42, 0.0)));
  vec2 lp = p - vec2(side*0.42, fl);
  c += col*0.25*lead*smoothstep(0.06 + 0.2*(0.5 - p.y), 0.0, abs(lp.x))*step(fl, p.y);
  vec2 q = lp/S;
  float aa = 1.5/u_res.y;
  if (dnIn(q)){
    vec4 bd, hd, ft; float sx;
    float seed = u_seed + side*0.3;
    dnPoseFull(u_beat, seed, u_energy, 4.0, lead > 0.5 ? 0.0 : 6.0, 0.0, bd, hd, ft, sx);
    if (lead > 0.01 && lead < 0.99){
      vec4 b2, h2, f2; float s2;
      dnPoseFull(u_beat, seed, u_energy, 4.0, lead > 0.5 ? 6.0 : 0.0, 0.0, b2, h2, f2, s2);
      float w = lead > 0.5 ? 1.0 - lead : lead;
      bd = mix(bd, b2, w); hd = mix(hd, h2, w); ft = mix(ft, f2, w); sx = mix(sx, s2, w);
    }
    if (side < 0.0){ q.x = -q.x; }
    float d = dnFig(q, bd, hd, ft, sx, 1.0)*S;
    float sil = smoothstep(aa, -aa, d);
    c = mix(c, col*(0.05 + 0.25*lead)*(1.2 - q.y*0.6), sil);
    c += col*smoothstep(0.005, 0.0, abs(d))*(0.25 + 0.7*lead*(0.6 + 0.6*u_pulse));
  }
  c += hsv(u_hue + 0.25, 0.4, 1.0)*0.2*smoothstep(0.003, 0.0, abs(p.x))*smoothstep(0.5, -0.4, p.y)*(0.3 + u_bar);
  return c;
}` },
{ name: 'Mirror room', soft: false, energy: 0.7, code: DN + `
vec3 scene(vec2 p, vec2 uv){
  float n = 6.0;
  float r = length(p), a = atan(p.y, p.x) + 0.15*sin(u_time*u_speed*0.2);
  float seg = 6.2831853/n;
  float ai = floor(a/seg + 0.5);
  float af = a - ai*seg;
  float mirror = mod(ai, 2.0) < 0.5 ? 1.0 : -1.0;
  vec3 c = hsv(u_hue + 0.62 + 0.05*ai, 0.6, 0.04);
  float st = spec(clamp(r*1.6, 0.0, 1.0));
  c += hsv(u_hue + 0.15 + 0.1*mirror, 0.7, 1.0)*0.12*st*step(0.75, fract(r*14.0 - u_beat*0.5));
  float S = 0.34*(1.0 + 0.05*u_pulse);
  vec2 q = vec2(af*r*mirror, r - 0.11)/S;
  float aa = 1.5/u_res.y;
  if (dnIn(q)){
    float d = dnDance(q, u_beat, u_seed, u_energy, 1.0, 4.0, 0.0, 0.0)*S;
    float sil = smoothstep(aa, -aa, d);
    vec3 body = hsv(u_hue + 0.08*ai - 0.05*u_minor, 0.7, 0.3 + 0.6*q.y)*(0.6 + 0.5*u_pulse);
    c = mix(c, body, sil);
    c += hsv(u_hue + 0.5, 0.5, 1.0)*smoothstep(0.004, 0.0, abs(d))*0.5;
  }
  c += hsv(u_hue + 0.1, 0.4, 1.0)*(0.15 + 0.6*u_bar)*exp(-r*16.0);
  c *= smoothstep(0.0, 0.004, abs(abs(af) - seg*0.5)*r + 0.002);
  return c;
}` },
{ name: 'Flow dancer', soft: true, energy: 0.3, code: DN + `
vec3 scene(vec2 p, vec2 uv){
  float tl = u_time*u_speed*0.55;
  vec3 c = mix(hsv(u_hue + 0.62, 0.6, 0.02), hsv(u_hue + 0.7, 0.5, 0.12), uv.y);
  c += hsv(u_hue + 0.1, 0.4, 1.0)*0.06*exp(-length(p - vec2(0.0, 0.1))*2.0)*(0.6 + 0.6*u_level);
  float S = 0.74;
  vec2 q = (p - vec2(0.0, -0.42))/S;
  float E = 0.35 + 0.5*u_mid;
  if (dnIn(q)){
    for (int i = 0; i < 4; i++){
      float fi = float(i);
      float b = mod(tl - fi*0.12, 16.0);
      float d = dnDance(q, b, u_seed, E, 1.0, 8.0, 4.0, 0.0)*S;
      vec3 col = hsv(u_hue + 0.06*fi - 0.05*u_minor, 0.55, 1.0);
      if (i == 0){
        c = mix(c, col*(0.18 + 0.3*q.y)*(0.7 + 0.4*u_mid), smoothstep(0.004, -0.004, d));
        c += col*0.4*smoothstep(0.006, 0.0, abs(d));
      } else {
        c += col*(0.1 - 0.025*fi)*smoothstep(0.02, -0.01, d)*smoothstep(-0.03, 0.0, d)*2.0;
        c += col*0.06*exp(-abs(d)*60.0)*(1.0 - 0.25*fi);
      }
    }
  }
  return c;
}` },
{ name: 'Pixel dancer', soft: false, energy: 0.6, code: DN + `
vec3 scene(vec2 p, vec2 uv){
  float px = 72.0;
  vec2 g = (floor(p*px) + 0.5)/px;
  float bq = floor(u_beat*4.0)/4.0;
  vec2 cell = floor(p*px*0.125);
  vec3 c = hsv(u_hue + 0.62, 0.6, 0.06 + 0.04*mod(cell.x + cell.y, 2.0));
  float bx = floor((uv.x)*20.0);
  float s = floor(spec(bx/20.0*0.8)*8.0)/8.0;
  float bar = step(uv.y, s*0.3)*step(0.15, fract(uv.x*20.0));
  c = mix(c, hsv(u_hue + 0.4 + 0.2*step(0.2, uv.y), 0.8, 0.6), bar*step(fract(uv.y*px*0.5), 0.6));
  float S = 0.7;
  vec2 q = (g - vec2(0.0, -0.42))/S;
  if (dnIn(q)){
    float d = dnDance(q, bq, u_seed, u_energy, 1.1, 4.0, 0.0, 0.0)*S;
    float o = 1.0/px;
    if (d < 0.0) c = hsv(u_hue + 0.08 - 0.05*u_minor, 0.85, 0.95)*(0.8 + 0.3*u_pulse)*(q.y > 0.82 ? 1.15 : 1.0);
    else if (d < o*1.2) c = hsv(u_hue + 0.55, 0.9, 0.25);
  }
  c *= 0.82 + 0.18*step(0.5, fract(gl_FragCoord.y*0.5));
  return c;
}` },
]);
})(typeof window !== 'undefined' ? window : globalThis);
