/* Resident DJ visuals: scene pack "wonder". Each scene is { name, soft, energy, code };
 * see dj_scenes.js for the shader header (music uniforms, helpers) every scene gets.
 *
 * Natural and cosmic spectacle: a black hole with a lensed accretion disk, a lightning storm
 * over the sea, glowing plankton surf, a supernova and a solar flare on the sun's limb.
 * All shaders written for this pack. Helper names start with "wo" (unique across packs). */
(function (root) {
'use strict';
(root.DJScenePacks = root.DJScenePacks || []).push([
{ name: 'Black hole', soft: false, energy: 0.55, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  vec2 d = rot(0.18 + 0.06*sin(t*0.05))*(p - vec2(0.0, 0.02));
  float rs = 0.085*(1.0 + 0.05*u_bass + 0.03*u_pulse);
  float r = length(d);
  vec2 dir = d/max(r, 1e-4);
  vec2 L = d - dir*rs*rs*2.4/max(r, rs*0.9) + vec2(t*0.004, 0.0);
  vec3 col = hsv(u_hue + 0.62, 0.6, 0.015) + hsv(u_hue + 0.55, 0.6, 0.2)*pow(noise(L*2.5 + 3.0)*0.65 + noise(L*6.0)*0.35, 3.0);
  vec2 sg = L*55.0, si = floor(sg);
  float sh = hash(si);
  float star = step(0.982, sh)*smoothstep(0.22, 0.0, length(fract(sg) - 0.5 - (vec2(hash(si + 1.7), hash(si + 3.1)) - 0.5)*0.5));
  col += vec3(0.85, 0.9, 1.0)*star*(0.6 + 0.4*sin(t*2.0 + sh*40.0));
  vec2 dp = vec2(d.x, d.y/0.2);
  float dr = length(dp), x = dr/rs;
  vec2 dq = rot(t*1.1/pow(max(x, 1.0), 1.5))*dp/rs;
  float band = smoothstep(1.5, 2.0, x)*smoothstep(5.6, 3.0, x);
  float tex = 0.0;
  if (band > 0.0){ float f1 = fbm(dq*1.4); tex = f1*0.6 + 0.4*(0.5 + 0.5*sin(x*13.0 + 5.0*f1)); }
  float dop = 1.0 + 0.75*(-dp.x/max(dr, 1e-4));
  float spx = spec(clamp((x - 1.5)/4.0, 0.0, 1.0)*0.7);
  vec3 dc = mix(hsv(u_hue + 0.08, 0.3, 1.0), hsv(u_hue - 0.02, 0.85, 0.8), smoothstep(1.8, 5.0, x));
  float dI = band*(0.25 + 0.9*tex)*dop*(0.45 + 0.8*spx + 0.35*u_pulse);
  float hr = r/rs;
  float hb = smoothstep(1.1, 1.28, hr)*smoothstep(2.6, 1.5, hr);
  vec2 hq = rot(t*0.8)*dir*hr*1.5;
  float hI = hb <= 0.0 ? 0.0 : hb*(0.25 + 0.8*fbm(hq*1.3 + 5.0))*(0.5 + 0.7*max(dir.y, 0.0) + 0.3*max(-dir.x, 0.0))*(0.5 + 0.6*spx + 0.3*u_pulse);
  col += dc*hI*1.6;
  col += dc*dI*step(0.0, dp.y);
  col *= 1.0 - smoothstep(rs*1.03, rs*0.97, r);
  col += dc*dI*step(dp.y, 0.0);
  col += hsv(u_hue + 0.1, 0.3, 1.0)*exp(-abs(hr - 1.06)*45.0)*(0.35 + 0.9*u_bar);
  return col;
}` },
{ name: 'Lightning sea', soft: false, energy: 0.85, code: `
float woBolt(vec2 p, float x0, float y0, float y1, float sd){
  float y = clamp(p.y, y1, y0);
  float k = (y0 - y)/(y0 - y1);
  float x = x0 + 0.13*(noise(vec2(y*7.0, sd)) - 0.5) + 0.045*(noise(vec2(y*33.0, sd + 4.0)) - 0.5) + 0.08*k*(hash(vec2(sd, 1.0)) - 0.5);
  return length(vec2(p.x - x, p.y - y));
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  float hor = -0.06;
  float bi = floor(u_beat);
  float fires = max(step(0.62 - 0.35*u_energy, hash(vec2(bi, u_seed*7.0 + 1.0))), step(mod(bi, 4.0), 0.5));
  float fl = fires*pow(u_pulse, 0.8);
  float x0 = (hash(vec2(bi, 2.0 + u_seed)) - 0.5)*1.2;
  vec2 q = p;
  float below = step(p.y, hor);
  if (below > 0.5) q = vec2(p.x + 0.012*sin(p.y*140.0 + t*2.5) + 0.006*sin(p.x*60.0 - t), 2.0*hor - p.y);
  vec3 col = mix(hsv(u_hue, 0.35, 0.13), hsv(u_hue + 0.04, 0.45, 0.025), clamp((q.y - hor)*2.0, 0.0, 1.0));
  float cl = fbm(vec2(q.x*2.2 + t*0.03, q.y*4.5));
  float cloud = smoothstep(0.05, 0.3, q.y)*smoothstep(0.3, 0.7, cl);
  float lit = fl*exp(-length((q - vec2(x0, 0.3))*vec2(1.0, 1.6))*2.8);
  float far = 0.5 + 0.5*sin(t*1.7 + q.x*3.0)*sin(t*2.9 - q.x*1.3);
  col = mix(col, hsv(u_hue, 0.25 - 0.1*lit, 0.1 + 0.9*lit + (0.08 + 0.14*u_mid)*far*cl)*(0.7 + 0.6*cl), cloud);
  col += hsv(u_hue, 0.2, 1.0)*0.16*fl*smoothstep(-0.1, 0.4, q.y);
  float db = woBolt(q, x0, 0.3, hor, bi + u_seed*3.0);
  float ym = 0.12 + 0.08*hash(vec2(bi, 5.0));
  vec2 qb = vec2(q.x - (ym - q.y)*(hash(vec2(bi, 6.0)) - 0.5)*2.2, q.y);
  db = min(db, woBolt(qb, x0 + 0.13*(noise(vec2(ym*7.0, bi + u_seed*3.0)) - 0.5), ym, ym - 0.14, bi + 9.0) + 0.002);
  vec3 bc = hsv(u_hue - 0.04 + 0.05*u_minor, 0.22, 1.0);
  col += bc*fl*(smoothstep(0.0035, 0.0, db)*1.6 + 0.006/(db + 0.006)*0.45)*step(hor, q.y);
  if (below > 0.5){
    col *= 0.45;
    float zs = 0.1/(hor - p.y + 0.004);
    float glint = smoothstep(0.68, 1.0, noise(vec2(p.x*zs*35.0, zs*70.0 + t*1.2)))*exp(-(hor - p.y)*3.0);
    col += hsv(u_hue, 0.25, 1.0)*glint*(0.05 + 0.5*fl);
    col += hsv(u_hue + 0.04, 0.5, 0.025);
  }
  vec2 rg = vec2(p.x*90.0 + p.y*18.0, p.y*5.0 + t*9.0);
  float rain = step(0.93, hash(floor(rg)))*smoothstep(0.5, 0.0, abs(fract(rg.x) - 0.5));
  col += hsv(u_hue, 0.15, 1.0)*rain*(0.015 + 0.12*fl)*(0.5 + u_high);
  return col;
}` },
{ name: 'Glowing surf', soft: true, energy: 0.3, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.45;
  float hor = 0.14;
  vec3 col = mix(hsv(u_hue + 0.03, 0.5, 0.07), hsv(u_hue + 0.08, 0.6, 0.01), clamp((p.y - hor)*2.5, 0.0, 1.0));
  if (p.y > hor){
    vec2 sg = p*vec2(90.0, 90.0), si = floor(sg);
    col += vec3(0.8, 0.85, 1.0)*step(0.988, hash(si))*smoothstep(0.3, 0.0, length(fract(sg) - 0.5))*(0.5 + 0.3*sin(t*3.0 + hash(si)*30.0));
    vec2 mp = p - vec2(0.45, 0.33);
    col += hsv(u_hue + 0.1, 0.15, 1.0)*(smoothstep(0.045, 0.04, length(mp))*0.8 + 0.05*exp(-length(mp)*6.0));
  } else {
    float z = 0.2/(hor - p.y);
    vec2 wp = vec2(p.x*z, z);
    float ph = z*3.2 + t + 0.15*sin(p.x*z*2.5 + floor(z*3.2 + t)*2.3);
    float w = fract(ph), id = floor(ph);
    float n = noise(vec2(wp.x*1.6, id*7.3 + t*0.2));
    float crest = smoothstep(0.0, 0.03, w)*smoothstep(0.28, 0.04, w)*smoothstep(0.2, 0.65, n);
    vec2 fg = vec2(wp.x*14.0, z*40.0);
    float foam = exp(-w*5.0)*step(0.86, hash(floor(fg)))*smoothstep(0.4, 0.0, length(fract(fg) - 0.5))*smoothstep(0.2, 0.6, n);
    float face = smoothstep(0.75, 1.0, w)*smoothstep(0.2, 0.6, n);
    float fade = exp(-z*0.35);
    float lift = 0.45 + 0.6*u_mid + 0.25*u_level;
    vec3 gc = hsv(u_hue + 0.03*sin(id), 0.75 - 0.1*u_minor, 1.0);
    col = hsv(u_hue + 0.6, 0.6, 0.012 + 0.02*smoothstep(1.0, 0.3, w));
    col += gc*(crest*1.1 + foam*0.8 + face*0.12)*fade*lift;
    col += gc*0.05*exp(-w*3.0)*fade*lift;
    float moon = exp(-abs(p.x - 0.45)*18.0)*smoothstep(0.6, 1.0, sin(wp.y*40.0 + wp.x*4.0 - t*3.0));
    col += hsv(u_hue + 0.1, 0.15, 1.0)*moon*0.12*fade;
  }
  return col;
}` },
{ name: 'Supernova', soft: false, energy: 0.9, code: `
vec3 scene(vec2 p, vec2 uv){
  float r = length(p);
  vec2 dir = p/max(r, 1e-4);
  float t = u_time*u_speed;
  float age0 = fract(u_beat/4.0), bar = floor(u_beat/4.0);
  vec2 sp = p*(1.0 - 0.07*exp(-abs(r - 0.05 - age0*0.4)*12.0));
  vec2 sg = sp*60.0, si = floor(sg);
  vec3 col = hsv(u_hue + 0.62, 0.6, 0.015) + hsv(u_hue + 0.7, 0.5, 0.1)*pow(fbm(p*1.8 + 11.0), 2.5);
  col += vec3(0.85, 0.9, 1.0)*step(0.985, hash(si))*smoothstep(0.25, 0.0, length(fract(sg) - 0.5));
  for (int i = 0; i < 3; i++){
    float fi = float(i);
    float age = age0 + fi;
    float R = 0.05 + age*0.4*(0.8 + 0.4*u_energy);
    float n = fbm(dir*2.6 + vec2(fi*5.1 + bar*1.7, bar*0.9));
    float shell = exp(-abs(r - R*(0.82 + 0.36*n))*(42.0/(1.0 + age)))*exp(-age*0.85);
    float fil = pow(noise(dir*18.0 + vec2(fi*3.0 + bar, 0.0)), 4.0)*smoothstep(R*1.05, R*0.25, r)*smoothstep(0.0, R*0.3, r)*exp(-age*1.1);
    col += hsv(u_hue + 0.07*fi + 0.18*n - 0.04*u_minor, 0.7, 1.0)*(shell*1.3 + fil*1.6)*(0.7 + 0.5*spec(0.1 + 0.25*fi));
  }
  float core = 0.018/(r + 0.018);
  col += hsv(u_hue + 0.1, 0.3, 1.0)*core*(0.25 + 0.7*u_bar + 0.25*u_pulse);
  float spikes = exp(-abs(p.x)*260.0)*exp(-abs(p.y)*7.0) + exp(-abs(p.y)*260.0)*exp(-abs(p.x)*7.0);
  col += hsv(u_hue + 0.05, 0.2, 1.0)*spikes*(0.2 + 0.8*u_bar);
  return col;
}` },
{ name: 'Solar flare', soft: false, energy: 0.7, code: `
float woLoop(vec2 lp, float w, float hgt){
  vec2 e = lp/vec2(w, hgt);
  return abs(length(e) - 1.0)*min(w, hgt) + step(lp.y, 0.0)*10.0;
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  vec2 sc = vec2(0.0, -1.22);
  float R = 1.0;
  vec2 d = p - sc;
  float r = length(d), a = atan(d.x, d.y), h = r - R;
  vec2 sg = p*70.0, si = floor(sg);
  vec3 col = hsv(u_hue + 0.65, 0.5, 0.012) + vec3(0.8, 0.85, 1.0)*step(0.99, hash(si))*smoothstep(0.25, 0.0, length(fract(sg) - 0.5))*0.6;
  vec3 hot = hsv(u_hue + 0.04, 0.85 - 0.1*u_minor, 1.0);
  col += hot*0.6*exp(-max(h, 0.0)*5.5)*(0.55 + 0.45*u_level);
  float s = spec(clamp(abs(a)*0.7, 0.0, 1.0));
  float spk = step(0.0, h)*smoothstep(0.015 + 0.16*s*(0.6 + 0.6*u_pulse), 0.0, h)*(0.4 + 0.6*noise(vec2(a*140.0, t*0.6)));
  col += hot*spk*0.55;
  for (int i = 0; i < 3; i++){
    float fi = float(i);
    float a0 = (fi - 1.0)*0.38 + 0.08*sin(t*0.05 + fi*2.0);
    float w = 0.07 + 0.03*fi;
    float hgt = (0.1 + 0.07*hash(vec2(fi, 3.0)))*(0.7 + 0.6*u_bass);
    vec2 lp = vec2((a - a0)*R, h);
    float ld = woLoop(lp, w, hgt);
    float strand = 0.5 + 0.5*noise(vec2(atan(lp.y/hgt, lp.x/w)*12.0 + fi*7.0, t*0.5));
    col += hsv(u_hue + 0.01 + 0.03*fi, 0.8, 1.0)*(0.006/(ld + 0.006))*(0.35 + 0.65*strand)*0.55*step(-0.01, h);
  }
  float age = fract(u_beat/4.0);
  float a1 = (hash(vec2(floor(u_beat/4.0), u_seed)) - 0.5)*0.9;
  vec2 bp = sc + R*(1.0 + age*0.75)*vec2(sin(a1), cos(a1));
  float bd = length(p - bp);
  col += hsv(u_hue + 0.08, 0.5, 1.0)*(0.02/(bd + 0.02))*exp(-age*2.0)*(0.3 + 0.5*u_bar);
  if (h < 0.0){
    float mu = sqrt(clamp(1.0 - (r/R)*(r/R), 0.0, 1.0));
    float g = noise(d*42.0 + vec2(t*0.15, 0.0))*0.6 + noise(d*13.0 - vec2(0.0, t*0.08))*0.4;
    vec3 surf = hsv(u_hue + 0.03 + 0.04*g, 0.8, 0.4 + 0.7*pow(mu, 0.4))*(0.65 + 0.55*g)*(0.85 + 0.2*u_pulse);
    col = mix(col, surf, smoothstep(0.0, -0.004, h));
  }
  return col;
}` },
]);
})(typeof window !== 'undefined' ? window : globalThis);
