/* Resident DJ visuals: scene pack "curio" (surprising and playful machines and physics).
 * Each scene is { name, soft, energy, code }; see dj_scenes.js for the shader header
 * (music uniforms, helpers) every scene gets.
 *
 * A Chladni plate whose sand finds new figures every bar, ferrofluid spikes standing up on
 * the bass, an XY oscilloscope drawing the waveform against itself, a marble run that drops
 * a marble every other beat, and a clockwork of meshing gears that ticks on the beat.
 * All shaders written for this pack. Helper names start with "cu" (unique across packs). */
(function (root) {
'use strict';
(root.DJScenePacks = root.DJScenePacks || []).push([

{ name: 'Chladni plate', soft: true, energy: 0.35, code: `
float cuChl(vec2 q, vec2 nm){
  return cos(nm.x*3.14159265*q.x)*cos(nm.y*3.14159265*q.y) - cos(nm.y*3.14159265*q.x)*cos(nm.x*3.14159265*q.y);
}
vec2 cuMode(float k){
  k = mod(k, 6.0);
  if (k < 0.5) return vec2(2.0, 5.0);
  if (k < 1.5) return vec2(3.0, 7.0);
  if (k < 2.5) return vec2(1.0, 4.0);
  if (k < 3.5) return vec2(4.0, 7.0);
  if (k < 4.5) return vec2(2.0, 7.0);
  return vec2(3.0, 5.0);
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  vec3 c = hsv(u_hue + 0.6, 0.5 - 0.1*u_minor, 0.025 + 0.02*uv.y);
  vec2 q = p/0.44;
  vec2 aq = abs(q);
  // soft shadow under the plate
  c *= 1.0 - 0.6*smoothstep(1.25, 0.95, max(aq.x, aq.y + 0.05));
  if (max(aq.x, aq.y) > 1.0) return c;
  // a new figure every bar: the sand slides from the old nodal lines to the new ones
  float bar = floor(u_beat/4.0) + floor(u_seed*6.0);
  float f = smoothstep(0.0, 0.7, fract(u_beat/4.0));
  float F = mix(cuChl(q, cuMode(bar - 1.0)), cuChl(q, cuMode(bar)), f);
  float sharp = 7.0 + 18.0*(1.0 - 0.6*u_bass)*(0.4 + 0.6*abs(f*2.0 - 1.0));
  vec2 gq = floor((q + 1.0)*120.0);
  float gh = hash(gq);
  float dens = exp(-abs(F)*sharp);
  float sand = smoothstep(1.0 - dens - 0.02, 1.0 - dens + 0.02, gh);
  vec3 plate = hsv(u_hue + 0.55, 0.35, 0.08 + 0.06*smoothstep(1.2, 0.0, length(q - vec2(-0.4, 0.5))));
  vec3 grain = hsv(u_hue + 0.08 + 0.05*gh, 0.35, 0.65 + 0.35*gh)*(0.7 + 0.4*u_level);
  c = mix(plate, grain, sand);
  // the bow / driver in the middle glows with the bass
  c += hsv(u_hue + 0.1, 0.6, 1.0)*smoothstep(0.08, 0.0, length(q))*(0.3 + 0.6*u_bass);
  float rim = smoothstep(0.02, 0.0, 1.0 - max(aq.x, aq.y));
  return c + hsv(u_hue + 0.5, 0.3, 0.6)*rim*0.4;
}` },

{ name: 'Ferrofluid', soft: false, energy: 0.7, code: `
float cuFerroH(vec2 xz){
  float r = length(xz);
  float pud = smoothstep(1.0, 0.0, r);
  vec2 q = xz*5.0;
  vec2 rr = vec2(1.0, 1.7320508), hh = rr*0.5;
  vec2 ga = mod(q, rr) - hh, gb = mod(q - hh, rr) - hh;
  vec2 g = dot(ga, ga) < dot(gb, gb) ? ga : gb;
  vec2 id = q - g;
  float amp = (0.15 + 0.55*u_bass + 0.25*u_pulse)*(0.45 + spec(hash(id)*0.6))*smoothstep(0.95, 0.1, r);
  float spike = pow(max(1.0 - length(g)*2.0, 0.0), 2.2)*amp;
  return pud*0.16 + spike*0.55;
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.15;
  vec3 ro = vec3(2.1*sin(t), 1.0, -2.1*cos(t));
  vec3 ta = vec3(0.0, 0.12, 0.0);
  vec3 fw = normalize(ta - ro), rt = normalize(cross(vec3(0.0, 1.0, 0.0), fw)), up = cross(fw, rt);
  vec3 rd = normalize(fw*1.6 + rt*p.x + up*p.y);
  vec3 bg = hsv(u_hue + 0.6, 0.6, 0.02 + 0.04*max(rd.y + 0.2, 0.0));
  float tt = 0.5;
  bool hit = false;
  for (int i = 0; i < 64; i++){
    vec3 pos = ro + rd*tt;
    float d = pos.y - cuFerroH(pos.xz);
    if (d < 0.002){ hit = true; break; }
    tt += max(d*0.35, 0.004);
    if (tt > 6.0) break;
  }
  if (!hit) return bg;
  vec3 pos = ro + rd*tt;
  float e = 0.01;
  float h0 = cuFerroH(pos.xz);
  vec3 n = normalize(vec3(h0 - cuFerroH(pos.xz + vec2(e, 0.0)), e, h0 - cuFerroH(pos.xz + vec2(0.0, e))));
  vec3 rf = reflect(rd, n);
  float fres = 0.05 + 0.95*pow(1.0 - max(dot(-rd, n), 0.0), 5.0);
  vec3 env = hsv(u_hue - 0.04*u_minor, 0.7, 1.0)*pow(max(rf.y, 0.0), 1.5)*0.9;
  env += hsv(u_hue + 0.15, 0.8, 1.0)*pow(max(dot(rf, normalize(vec3(-0.6, 0.3, 0.7))), 0.0), 6.0)*(0.4 + 0.6*u_mid);
  env += hsv(u_hue + 0.5, 0.4, 1.0)*smoothstep(0.85, 0.97, sin(atan(rf.z, rf.x)*4.0 + t*2.0))*max(rf.y, 0.0)*0.9;
  vec3 L = normalize(vec3(0.5, 0.9, -0.4));
  float sp = pow(max(dot(rf, L), 0.0), 60.0);
  float ferro = smoothstep(0.0, 0.02, h0);
  vec3 col = env*(0.25 + 0.75*fres) + vec3(1.0)*sp*(0.6 + 0.6*u_high);
  vec3 floorc = hsv(u_hue + 0.6, 0.4, 0.04)*(1.0 + 2.0*smoothstep(1.6, 0.9, length(pos.xz))*u_bass) + env*0.15;
  col = mix(floorc, col*(0.7 + 0.5*u_level), ferro);
  col = mix(col, bg, smoothstep(3.0, 6.0, tt));
  return col + hsv(u_hue + 0.1, 0.5, 1.0)*0.12*u_bar*ferro;
}` },

{ name: 'XY scope', soft: false, energy: 0.6, code: `
float cuSeg(vec2 p, vec2 a, vec2 b){ vec2 pa = p - a, ba = b - a; float h = clamp(dot(pa, ba)/max(dot(ba, ba), 1e-6), 0.0, 1.0); return length(pa - ba*h); }
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  vec3 c = hsv(u_hue + 0.45, 0.6, 0.02);
  // graticule
  vec2 gl = abs(fract(p*10.0) - 0.5);
  c += hsv(u_hue + 0.45, 0.4, 0.06)*smoothstep(0.03, 0.0, 0.5 - max(gl.x, gl.y))*step(max(abs(p.x), abs(p.y)), 0.45);
  c += hsv(u_hue + 0.45, 0.4, 0.1)*smoothstep(0.003, 0.0, min(abs(p.x), abs(p.y)))*step(max(abs(p.x), abs(p.y)), 0.45);
  // the waveform plotted against itself a little later (X = now, Y = delayed): a new delay every bar
  float dl = 0.04 + 0.03*mod(floor(u_beat/4.0) + floor(u_seed*4.0), 4.0) + 0.01*sin(t*0.13);
  float sc = 0.34*(0.6 + 0.5*u_level + 0.15*u_pulse);
  mat2 R = rot(t*0.12);
  float d = 1e3;
  vec2 prev = vec2(0.0);
  for (int i = 0; i < 48; i++){
    float s = float(i)/47.0*0.4;
    vec2 pt = R*vec2(wave(s), wave(s + dl))*sc;
    if (i > 0){
      d = min(d, cuSeg(p, prev, pt));
      d = min(d, cuSeg(p*vec2(-1.0, 1.0), prev, pt));
    }
    prev = pt;
  }
  float beam = 0.0025 + 0.002*u_bass;
  c += hsv(u_hue + 0.05, 0.8, 1.0)*0.05*exp(-d*12.0)*(0.5 + u_bass);
  c += hsv(u_hue - 0.04*u_minor, 0.7, 1.0)*(beam/(d + beam)*0.9 + smoothstep(0.004, 0.0, d)*0.9)*(0.6 + 0.6*u_level + 0.4*u_pulse);
  c += hsv(u_hue + 0.1, 0.5, 1.0)*0.15*u_bar*exp(-d*30.0);
  // bezel
  float bz = max(abs(p.x), abs(p.y));
  return c*smoothstep(0.62, 0.45, bz) + hsv(u_hue + 0.6, 0.2, 0.05)*smoothstep(0.47, 0.5, bz);
}` },

{ name: 'Marble run', soft: false, energy: 0.6, code: `
float cuSegM(vec2 p, vec2 a, vec2 b){ vec2 pa = p - a, ba = b - a; float h = clamp(dot(pa, ba)/dot(ba, ba), 0.0, 1.0); return length(pa - ba*h); }
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  vec3 c = hsv(u_hue + 0.6, 0.45, 0.035 + 0.02*uv.y);
  // pegboard behind the machine
  vec2 pg = fract(p*16.0) - 0.5;
  c += hsv(u_hue + 0.6, 0.3, 0.05)*smoothstep(0.12, 0.08, length(pg));
  float mr = 0.026;
  float rd = 1e3;
  for (int i = 0; i < 5; i++){
    float fi = float(i);
    float dir = 1.0 - 2.0*mod(fi, 2.0);
    float ya = 0.33 - fi*0.15;
    rd = min(rd, cuSegM(p, vec2(-0.5*dir, ya), vec2(0.5*dir, ya - 0.05)));
  }
  c += hsv(u_hue + 0.08, 0.5, 0.55)*smoothstep(0.009, 0.004, rd) + hsv(u_hue + 0.08, 0.6, 1.0)*0.004/(rd + 0.004)*0.25*(0.5 + u_pulse);
  // chime bars at the bottom, lit by the spectrum
  float bx = floor((p.x + 0.5)*8.0);
  float inb = step(abs(p.x), 0.5)*step(0.2, fract((p.x + 0.5)*8.0))*step(abs(p.y + 0.43), 0.012 + 0.01*(7.0 - bx)*0.15);
  c = mix(c, hsv(u_hue + bx*0.06, 0.7, 0.25 + 0.9*spec(bx/8.0*0.8)), inb);
  // eight marbles, one released every other beat, sixteen beats from top to bottom
  for (int j = 0; j < 8; j++){
    float fj = float(j);
    float ph = fract((u_beat + fj*2.0)/16.0);
    float s = ph*5.0;
    float ri = floor(s), f = fract(s);
    float dir = 1.0 - 2.0*mod(ri, 2.0);
    float ya = 0.33 - ri*0.15;
    vec2 a = vec2(-0.5*dir, ya), b = vec2(0.5*dir, ya - 0.05);
    vec2 pos;
    float roll;
    if (f < 0.8){
      float g = f/0.8; g = g*g*0.55 + g*0.45;
      pos = mix(a, b, g) + vec2(0.0, mr + 0.006);
      roll = (pos.x - a.x)/mr*dir;
    } else {
      float g = (f - 0.8)/0.2;
      float ny = ri > 3.5 ? -0.40 : ya - 0.15;
      pos = vec2(b.x + dir*0.035, mix(b.y + mr + 0.006, ny + mr + 0.006, g*g));
      roll = 0.5/mr;
    }
    vec2 d = (p - pos)/mr;
    float dd = dot(d, d);
    if (dd < 1.0){
      vec3 n = vec3(d, sqrt(1.0 - dd));
      vec2 ld = rot(roll)*d;
      float swirl = 0.5 + 0.5*sin(ld.x*5.0 + ld.y*3.0);
      vec3 mc = hsv(u_hue + fj*0.08 - 0.04*u_minor, 0.75, 0.35 + 0.5*swirl);
      float dif = max(dot(n, normalize(vec3(-0.4, 0.6, 0.7))), 0.0);
      c = mc*(0.25 + 0.8*dif)*(0.7 + 0.4*u_level) + vec3(0.9)*pow(max(dot(n, normalize(vec3(-0.3, 0.4, 0.9))), 0.0), 40.0);
    }
    c += hsv(u_hue + fj*0.08, 0.6, 1.0)*0.02*exp(-length(p - pos)*30.0)*(0.5 + u_pulse);
  }
  return c + hsv(u_hue + 0.1, 0.4, 1.0)*0.1*u_bar;
}` },

{ name: 'Clockwork gears', soft: false, energy: 0.55, code: `
float cuGearN(float i){ return i < 0.5 ? 24.0 : (i < 1.5 ? 12.0 : (i < 2.5 ? 20.0 : (i < 3.5 ? 16.0 : (i < 4.5 ? 32.0 : 12.0)))); }
float cuGearS(float i){ return i < 0.5 ? 6.0 : (i < 1.5 ? 3.0 : (i < 2.5 ? 5.0 : (i < 3.5 ? 4.0 : (i < 4.5 ? 4.0 : 3.0)))); }
vec3 scene(vec2 p, vec2 uv){
  vec3 c = hsv(u_hue + 0.58, 0.55, 0.03 + 0.02*uv.y);
  vec2 bg = abs(fract(p*8.0) - 0.5);
  c += hsv(u_hue + 0.58, 0.4, 0.04)*smoothstep(0.02, 0.0, 0.5 - max(bg.x, bg.y));
  // one tooth per beat, with a small escapement bounce (16 beats = whole teeth, so the clock wraps unseen)
  float fb = fract(u_beat);
  float tick = floor(u_beat) + smoothstep(0.0, 0.18, fb) + 0.06*sin(fb*25.0)*exp(-fb*9.0);
  float k = 0.0068;
  vec2 cen = vec2(-0.62, 0.12);
  float n0 = cuGearN(0.0);
  float th = tick*6.2831853/n0;
  for (int i = 0; i < 6; i++){
    float fi = float(i);
    float N = cuGearN(fi), S = cuGearS(fi);
    float R = N*k;
    if (i > 0){
      float Np = cuGearN(fi - 1.0);
      float phi = 0.85*sin(fi*2.4 + 0.6) - 0.15;
      cen += vec2(cos(phi), sin(phi))*(Np + N)*k;
      th = phi + 3.14159265 - (3.14159265 - Np*(phi - th))/N;
    }
    vec2 d = p - cen;
    float r = length(d);
    if (r > R + 0.03) continue;
    float a = atan(d.y, d.x) - th;
    float tooth = clamp(cos(a*N)*2.2, -1.0, 1.0);
    float ro = R + 0.012*tooth;
    float body = smoothstep(0.003, 0.0, r - ro);
    float rim = step(R - 0.035, r);
    float hub = step(r, max(R*0.28, 0.025));
    float spoke = step(abs(sin(a*S*0.5))*r, 0.012 + 0.04*R)*step(r, R);
    float hole = smoothstep(0.012, 0.009, r);
    float fill = body*max(max(rim, hub), spoke)*(1.0 - hole);
    float bevel = smoothstep(0.0, 0.02, ro - r);
    float metal = 0.5 + 0.5*sin(a*1.0 + 1.0 + r*30.0);
    vec3 gc = hsv(u_hue + 0.08 + 0.06*mod(fi, 2.0) - 0.04*u_minor, 0.55 + 0.15*metal, 0.3 + 0.45*metal)*(0.55 + 0.5*u_level);
    gc *= 0.55 + 0.45*bevel;
    gc += hsv(u_hue + 0.12, 0.4, 1.0)*smoothstep(0.006, 0.0, abs(r - ro))*step(0.0, tooth)*0.35*(0.4 + u_pulse);
    gc *= 0.75 + 0.5*spec(fi/6.0*0.8);
    c = mix(c*(1.0 - 0.5*smoothstep(R + 0.03, R, r)), gc, fill);
  }
  return c + hsv(u_hue + 0.1, 0.4, 1.0)*0.1*u_bar;
}` },

]);
})(typeof window !== 'undefined' ? window : globalThis);
