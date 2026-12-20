/* Resident DJ visuals: scene pack "worlds". Each scene is { name, soft, energy, code };
 * see dj_scenes.js for the shader header (music uniforms, helpers) every scene gets.
 *
 * 3D worlds and first-person flights: raymarched distance fields and analytic ray
 * tracing (at most 64 steps, 4-tap normals). Where the world repeats along the flight
 * path the camera rides a beat "surge" (beat - sin(2 pi beat)/2 pi): it moves on the
 * tempo, and its 16-beat wrap is a whole number of world periods, so it never jumps. */
(function (root) {
'use strict';
(root.DJScenePacks = root.DJScenePacks || []).push([

{ name: 'Neon corridor', soft: false, energy: 0.8, code: `
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(0.5 + 1.2*u_energy);
  float zc = T + 2.0*(u_beat - sin(6.2831853*u_beat)/6.2831853);
  vec3 ro = vec3(0.3*sin(T*0.37), 0.18*cos(T*0.29), zc);
  vec3 rd = normalize(vec3(p, 0.9 - 0.15*u_pulse));
  rd.xy *= rot(0.25*sin(T*0.21) + 0.08*u_bar);
  vec2 s = sign(rd.xy);
  vec2 tw = (s*vec2(1.0, 0.62) - ro.xy)/(rd.xy + s*1e-4);
  float t = min(tw.x, tw.y);
  vec3 h = ro + rd*t;
  float across = tw.x < tw.y ? h.y/0.62 : h.x;
  float seg = floor(h.z*0.5);
  float fz = fract(h.z*0.5);
  float lev = spec(fract(seg*0.137 + 0.05));
  float frame = exp(-abs(fz - 0.5)*45.0)*(0.6 + 1.8*lev);
  float lane = exp(-abs(abs(across) - 0.55)*70.0)*(0.4 + 0.8*u_mid);
  float tile = smoothstep(0.47, 0.5, max(abs(fract(h.z*2.0) - 0.5), abs(fract(across*2.0) - 0.5)))*0.15;
  float runner = exp(-abs(h.z - (zc + 14.0*(1.0 - fract(u_beat))))*1.5);
  float fog = exp(-t*0.09);
  vec3 c = hsv(u_hue, 0.8 - 0.15*u_minor, 1.0)*frame;
  c += hsv(u_hue + 0.5, 0.75, 1.0)*lane;
  c += hsv(u_hue + 0.62, 0.6, 1.0)*tile*(0.3 + u_bass);
  c += hsv(u_hue + 0.03, 0.7, 0.07);
  c += hsv(u_hue + 0.15, 0.4, 1.0)*runner*(0.6 + u_level);
  c *= fog*(0.6 + 0.7*u_energy);
  c += hsv(u_hue + 0.1, 0.25, 1.0)*0.35*u_bar*frame*fog;
  c += hsv(u_hue + 0.5, 0.7, 0.6)*exp(-length(p)*7.0)*(0.3 + 0.7*u_pulse);
  return c;
}` },

{ name: 'Menger box', soft: false, energy: 0.75, code: `
float mbBox(vec3 q, vec3 b){ vec3 d = abs(q) - b; return length(max(d, 0.0)) + min(max(d.x, max(d.y, d.z)), 0.0); }
float mbMap(vec3 q){
  float d = mbBox(q, vec3(1.0));
  float s = 1.0;
  for (int i = 0; i < 3; i++){
    vec3 a = abs(mod(q*s + 1.0, 2.0) - 1.0);
    float cr = min(max(a.x, a.y), min(max(a.y, a.z), max(a.z, a.x))) - 0.3333 - (i == 0 ? 0.05*u_bass : 0.0);
    d = max(d, -cr/s);
    s *= 3.0;
  }
  return d;
}
vec3 scene(vec2 p, vec2 uv){
  float bb = u_beat*0.25;
  float ang = 0.7853982*(floor(bb) + smoothstep(0.0, 0.35, fract(bb))) + 0.15*u_time*u_speed;
  float tilt = 0.45 + 0.2*sin(u_time*0.13);
  vec3 ro = vec3(0.0, 0.0, -3.4 + 0.35*u_pulse);
  vec3 rd = normalize(vec3(p, 1.5));
  ro.yz *= rot(tilt); rd.yz *= rot(tilt);
  ro.xz *= rot(ang); rd.xz *= rot(ang);
  float t = 0.0, hit = 0.0, glow = 0.0;
  for (int i = 0; i < 60; i++){
    float d = mbMap(ro + rd*t);
    glow += exp(-abs(d)*30.0);
    if (d < 0.0015){ hit = 1.0; break; }
    t += d*0.9;
    if (t > 7.0) break;
  }
  vec3 c = hsv(u_hue + 0.6, 0.7, 0.02 + 0.03*u_level);
  if (hit > 0.5){
    vec3 q = ro + rd*t;
    vec2 e = vec2(0.0015, -0.0015);
    vec3 n = normalize(e.xyy*mbMap(q + e.xyy) + e.yyx*mbMap(q + e.yyx) + e.yxy*mbMap(q + e.yxy) + e.xxx*mbMap(q + e.xxx));
    float core = exp(-length(q)*2.2);
    float dif = clamp(dot(n, normalize(vec3(0.5, 0.8, -0.4))), 0.0, 1.0);
    float edge = pow(1.0 - abs(dot(n, rd)), 4.0);
    vec3 m = abs(q);
    float shell = step(0.995, max(m.x, max(m.y, m.z)));
    c = hsv(u_hue + 0.05*n.x, 0.55, 0.06 + 0.35*dif)*(0.6 + 0.4*shell);
    c += hsv(u_hue + 0.08, 0.85, 1.0)*core*(1.2 + 2.5*u_bass + 1.5*u_pulse);
    c += hsv(u_hue + 0.5, 0.6, 1.0)*edge*(0.3 + 0.8*u_high);
    c *= exp(-t*0.12);
  }
  c += hsv(u_hue + 0.3, 0.7, 1.0)*glow*0.006*(0.5 + u_level);
  c += hsv(u_hue + 0.1, 0.3, 1.0)*0.25*u_bar*exp(-length(p)*3.0);
  return c;
}` },

{ name: 'Gyroid caves', soft: true, energy: 0.35, code: `
float gcField(vec3 q){ return dot(sin(q), cos(q.yzx)); }
float gcMap(vec3 q){
  float g = gcField(q*1.2);
  return (g + 0.55 - 0.12*u_bass)*0.32 + 0.02*sin(q.z*6.0 + q.x*4.0);
}
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(0.25 + 0.4*u_energy);
  vec3 ro = vec3(1.5708/1.2, 0.0, T*1.6);
  vec3 rd = normalize(vec3(p, 1.0));
  rd.xy *= rot(0.3*sin(T*0.2));
  rd.xz *= rot(0.25*sin(T*0.13));
  float t = 0.05, hit = 0.0, glow = 0.0;
  for (int i = 0; i < 56; i++){
    vec3 q = ro + rd*t;
    float d = gcMap(q);
    float vein = abs(gcField(q*3.1 + vec3(0.0, 0.0, T)));
    glow += exp(-vein*9.0)*exp(-abs(d)*12.0);
    if (d < 0.002){ hit = 1.0; break; }
    t += d;
    if (t > 9.0) break;
  }
  vec3 fogc = hsv(u_hue + 0.55 + 0.05*u_minor, 0.7, 0.05 + 0.04*u_level);
  vec3 c = fogc;
  if (hit > 0.5){
    vec3 q = ro + rd*t;
    vec2 e = vec2(0.002, -0.002);
    vec3 n = normalize(e.xyy*gcMap(q + e.xyy) + e.yyx*gcMap(q + e.yyx) + e.yxy*gcMap(q + e.yxy) + e.xxx*gcMap(q + e.xxx));
    float dif = 0.5 + 0.5*dot(n, -rd);
    float band = 0.5 + 0.5*sin(q.z*2.0 + q.y*3.0 - T*2.0);
    vec3 surf = hsv(u_hue + 0.08*sin(q.z*0.5), 0.65 - 0.1*u_minor, 0.1 + 0.5*dif*dif);
    surf += hsv(u_hue + 0.12, 0.8, 1.0)*pow(band, 8.0)*(0.25 + 0.8*spec(0.1 + 0.3*band));
    c = mix(fogc, surf, exp(-t*0.28));
  }
  c += hsv(u_hue + 0.35, 0.6, 1.0)*glow*0.03*(0.4 + 0.6*u_mid + 0.3*u_pulse);
  return c;
}` },

{ name: 'Bulb', soft: false, energy: 0.6, code: `
float bbMap(vec3 q, out float trap){
  vec3 z = q; float dr = 1.0, r = length(z); trap = 10.0;
  float pw = 7.0 + 1.2*sin(u_time*0.17*u_speed) + 0.6*u_bass;
  for (int i = 0; i < 4; i++){
    r = length(z);
    if (r > 2.0) break;
    float th = acos(clamp(z.z/r, -1.0, 1.0))*pw + u_time*0.2;
    float ph = atan(z.y, z.x)*pw;
    dr = pow(r, pw - 1.0)*pw*dr + 1.0;
    z = pow(r, pw)*vec3(sin(th)*cos(ph), sin(th)*sin(ph), cos(th)) + q;
    trap = min(trap, length(z));
  }
  r = length(z);
  return 0.5*log(max(r, 1e-4))*r/dr;
}
vec3 scene(vec2 p, vec2 uv){
  float a = u_time*u_speed*0.18 + 0.3*sin(6.2831853*u_beat/16.0);
  vec3 ro = vec3(0.0, 0.25, -2.6 + 0.25*u_pulse);
  vec3 rd = normalize(vec3(p, 1.6));
  ro.yz *= rot(0.35); rd.yz *= rot(0.35);
  ro.xz *= rot(a); rd.xz *= rot(a);
  float t = 0.0, hit = 0.0, tr = 0.0, glow = 0.0;
  for (int i = 0; i < 48; i++){
    float d = bbMap(ro + rd*t, tr);
    glow += 0.015/(0.015 + abs(d));
    if (d < 0.0015*t + 0.0005){ hit = 1.0; break; }
    t += d;
    if (t > 5.0) break;
  }
  vec3 c = hsv(u_hue + 0.65, 0.8, 0.02 + 0.06*smoothstep(0.8, 0.0, length(p)));
  if (hit > 0.5){
    vec3 q = ro + rd*t; float dum;
    vec2 e = vec2(0.002, -0.002);
    vec3 n = normalize(e.xyy*bbMap(q + e.xyy, dum) + e.yyx*bbMap(q + e.yyx, dum) + e.yxy*bbMap(q + e.yxy, dum) + e.xxx*bbMap(q + e.xxx, dum));
    float dif = clamp(dot(n, normalize(vec3(0.4, 0.7, -0.6))), 0.0, 1.0);
    float fres = pow(1.0 - abs(dot(n, rd)), 3.0);
    float k = clamp(tr*0.8 - 0.2, 0.0, 1.0);
    c = hsv(u_hue + 0.25*k - 0.05, 0.75 - 0.15*u_minor, 0.08 + 0.8*dif)*(0.35 + 0.65*k);
    c += hsv(u_hue + 0.5, 0.5, 1.0)*fres*(0.4 + u_high);
    c += hsv(u_hue + 0.1, 0.9, 1.0)*(1.0 - k)*0.5*(u_pulse + 0.4*u_bass);
  }
  c += hsv(u_hue + 0.2, 0.7, 1.0)*glow*0.006*(0.5 + u_level);
  c += hsv(u_hue + 0.05, 0.3, 1.0)*0.2*u_bar*smoothstep(0.9, 0.0, length(p));
  return c;
}` },

{ name: 'Sphere field', soft: false, energy: 0.85, code: `
float sfH(vec2 id){ return spec(fract(abs(id.x)*0.071 + abs(id.y)*0.029 + 0.03)); }
float sfMap(vec3 q, out float lv){
  vec2 id = floor(q.xz);
  vec2 f = fract(q.xz) - 0.5;
  lv = sfH(id);
  float r = 0.14 + 0.2*lv + 0.05*u_pulse;
  float y = r + 0.6*lv*lv;
  float ds = length(vec3(f.x, q.y - y, f.y)) - r;
  return min(ds, q.y);
}
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(0.4 + 0.8*u_energy);
  float zc = T*1.5 + (u_beat - sin(6.2831853*u_beat)/6.2831853);
  vec3 ro = vec3(0.5 + 0.8*sin(T*0.15), 2.0 + 0.3*sin(T*0.23), zc);
  vec3 rd = normalize(vec3(p, 1.2));
  rd.yz *= rot(0.55);
  rd.xy *= rot(0.12*sin(T*0.31));
  float t = 0.0, lv = 0.0, hit = 0.0;
  for (int i = 0; i < 64; i++){
    vec3 q = ro + rd*t;
    float d = sfMap(q, lv);
    if (d < 0.002){ hit = 1.0; break; }
    t += min(d, 0.45);
    if (t > 22.0) break;
  }
  vec3 c = hsv(u_hue + 0.7, 0.8, 0.02);
  if (hit > 0.5){
    vec3 q = ro + rd*t;
    float fog = exp(-t*0.11);
    if (q.y < 0.003){
      vec2 g = abs(fract(q.xz) - 0.5);
      float line = exp(-min(0.5 - g.x, 0.5 - g.y)*40.0);
      float l2 = sfH(floor(q.xz));
      float pool = exp(-length(fract(q.xz) - 0.5)*7.0)*l2;
      c = hsv(u_hue + 0.55, 0.7, 1.0)*line*(0.15 + 0.6*u_bass) + hsv(u_hue + 0.15*l2, 0.85, 1.0)*pool*0.9;
    } else {
      float dum;
      vec2 e = vec2(0.002, -0.002);
      vec3 n = normalize(e.xyy*sfMap(q + e.xyy, dum) + e.yyx*sfMap(q + e.yyx, dum) + e.yxy*sfMap(q + e.yxy, dum) + e.xxx*sfMap(q + e.xxx, dum));
      float dif = clamp(dot(n, normalize(vec3(0.3, 1.0, -0.5))), 0.0, 1.0);
      float fres = pow(1.0 - abs(dot(n, rd)), 3.0);
      c = hsv(u_hue + 0.2*lv, 0.75 - 0.1*u_minor, 0.1 + 0.6*dif)*(0.4 + 1.1*lv);
      c += hsv(u_hue + 0.5, 0.4, 1.0)*fres*0.6;
    }
    c *= fog;
  }
  c += hsv(u_hue + 0.08, 0.4, 1.0)*0.15*u_bar*smoothstep(0.1, 0.5, uv.y);
  return c;
}` },

{ name: 'Crystal cluster', soft: true, energy: 0.3, code: `
float ccOne(vec3 q, float len, float w){
  q.xz = abs(q.xz);
  float hx = max(q.x*0.866 + q.z*0.5, q.z);
  return max(hx - w, (abs(q.y) - len)*0.75 + hx*0.66);
}
float ccMap(vec3 q){
  float s = 1.0 + 0.06*u_bass;
  q /= s;
  float d = ccOne(q, 1.2, 0.28);
  vec3 a = q; a.xy *= rot(0.9); a.xz *= rot(0.4);
  d = min(d, ccOne(a, 0.95, 0.22));
  a = q; a.xy *= rot(-1.0); a.yz *= rot(0.5);
  d = min(d, ccOne(a, 0.85, 0.2));
  a = q; a.yz *= rot(1.1); a.xy *= rot(0.3);
  d = min(d, ccOne(a, 0.8, 0.18));
  a = q; a.yz *= rot(-0.9); a.xy *= rot(-0.5);
  d = min(d, ccOne(a, 0.7, 0.17));
  return d*s;
}
vec3 ccEnv(vec3 d){
  float b = 0.5 + 0.5*d.y;
  vec3 c = hsv(u_hue + 0.6 - 0.2*b, 0.7 - 0.1*u_minor, 0.04 + 0.25*b*b);
  float az = atan(d.z, d.x)/6.2831853 + 0.5;
  c += hsv(u_hue + 0.1*sin(az*12.0), 0.6, 1.0)*pow(0.5 + 0.5*sin(az*30.0 + d.y*8.0 + u_time*0.3), 12.0)*(0.3 + 1.2*spec(az*0.6));
  return c;
}
vec3 scene(vec2 p, vec2 uv){
  float a = u_time*u_speed*0.12;
  vec3 ro = vec3(0.0, 0.2, -3.3);
  vec3 rd = normalize(vec3(p, 1.4));
  ro.yz *= rot(0.25); rd.yz *= rot(0.25);
  ro.xz *= rot(a); rd.xz *= rot(a);
  float t = 0.0, hit = 0.0, glow = 0.0;
  for (int i = 0; i < 56; i++){
    float d = ccMap(ro + rd*t);
    glow += 0.01/(0.02 + d*d*20.0);
    if (d < 0.0015){ hit = 1.0; break; }
    t += d*0.85;
    if (t > 7.0) break;
  }
  vec3 c = ccEnv(rd)*0.35;
  if (hit > 0.5){
    vec3 q = ro + rd*t;
    vec2 e = vec2(0.0015, -0.0015);
    vec3 n = normalize(e.xyy*ccMap(q + e.xyy) + e.yyx*ccMap(q + e.yyx) + e.yxy*ccMap(q + e.yxy) + e.xxx*ccMap(q + e.xxx));
    float fres = pow(1.0 - abs(dot(n, rd)), 3.0);
    vec3 rr = refract(rd, n, 0.66);
    vec3 inner = ccEnv(rr.xzy*vec3(1.0, -1.0, 1.0));
    float caust = pow(0.5 + 0.5*sin(dot(q, vec3(7.0, 11.0, 5.0)) + u_time*0.6), 6.0);
    c = inner*hsv(u_hue + 0.05, 0.5, 1.0)*0.9;
    c += hsv(u_hue + 0.15, 0.6, 1.0)*caust*(0.15 + 0.5*u_mid);
    c = mix(c, ccEnv(reflect(rd, n))*1.2, fres*0.7);
    c *= 0.7 + 0.6*u_level + 0.25*u_pulse;
  }
  c += hsv(u_hue + 0.45, 0.6, 1.0)*glow*0.01*(0.5 + u_level);
  return c;
}` },

{ name: 'Cube tunnel', soft: false, energy: 0.9, code: `
float ctBox(vec3 q, float b){ vec3 d = abs(q) - b; return length(max(d, 0.0)) + min(max(d.x, max(d.y, d.z)), 0.0); }
float ctMap(vec3 q, out float id){
  id = floor(q.z);
  float lz = fract(q.z) - 0.5;
  vec2 xy = q.xy*rot(id*0.35 + u_time*0.4*u_speed);
  float seg = 6.2831853/8.0;
  float a = atan(xy.y, xy.x);
  a = mod(a + seg*0.5, seg) - seg*0.5;
  vec2 lc = length(xy)*vec2(cos(a), sin(a)) - vec2(1.4, 0.0);
  vec3 c3 = vec3(lc, lz);
  c3.xz *= rot(u_time*1.3 + id);
  c3.xy *= rot(u_time*0.9 + id*0.5);
  float sz = 0.12 + 0.16*spec(fract(abs(id)*0.0625 + 0.04)) + 0.04*u_pulse;
  return ctBox(c3, sz) - 0.01;
}
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(0.8 + 1.5*u_energy);
  float zc = T + 2.0*(u_beat - sin(6.2831853*u_beat)/6.2831853);
  vec3 ro = vec3(0.0, 0.0, zc);
  vec3 rd = normalize(vec3(p, 0.8));
  rd.xy *= rot(u_time*0.15 + 0.3*u_bar);
  float t = 0.0, id = 0.0, hit = 0.0, glow = 0.0;
  for (int i = 0; i < 56; i++){
    float d = ctMap(ro + rd*t, id);
    glow += exp(-d*18.0);
    if (d < 0.002){ hit = 1.0; break; }
    t += min(d*0.8, 0.35);
    if (t > 14.0) break;
  }
  vec3 c = hsv(u_hue + 0.65, 0.8, 0.015);
  float hue = u_hue + 0.08*sin(id*0.5);
  if (hit > 0.5){
    vec3 q = ro + rd*t;
    float dum;
    vec2 e = vec2(0.002, -0.002);
    vec3 n = normalize(e.xyy*ctMap(q + e.xyy, dum) + e.yyx*ctMap(q + e.yyx, dum) + e.yxy*ctMap(q + e.yxy, dum) + e.xxx*ctMap(q + e.xxx, dum));
    float dif = clamp(dot(n, -rd), 0.0, 1.0);
    float rim = pow(1.0 - dif, 4.0);
    c = hsv(hue, 0.7 - 0.1*u_minor, 0.12 + 0.8*dif*dif) + hsv(hue + 0.5, 0.6, 1.0)*rim*(0.4 + u_high);
    c *= exp(-t*0.16);
  }
  c += hsv(hue + 0.2, 0.8, 1.0)*glow*0.012*(0.4 + u_level + 0.6*u_pulse)*exp(-t*0.05);
  c += hsv(u_hue + 0.1, 0.2, 1.0)*0.3*u_bar*exp(-length(p)*5.0);
  return c;
}` },

{ name: 'Morph blob', soft: false, energy: 0.7, code: `
float mpMap(vec3 q){
  float t = u_time*u_speed;
  q.xz *= rot(t*0.4); q.xy *= rot(t*0.27);
  float sph = length(q) - 0.95;
  vec3 b = abs(q) - vec3(0.7); float box = length(max(b, 0.0)) + min(max(b.x, max(b.y, b.z)), 0.0) - 0.08;
  vec2 tq = vec2(length(q.xz) - 0.8, q.y); float tor = length(tq) - 0.3;
  vec3 o = abs(q); float oct = (o.x + o.y + o.z - 1.25)*0.57735;
  float ph = u_beat*0.25;
  float k = floor(ph);
  float f = smoothstep(0.0, 0.25, fract(ph));
  float a = mod(k, 4.0), n = mod(k + 1.0, 4.0);
  float da = a < 0.5 ? box : (a < 1.5 ? tor : (a < 2.5 ? oct : sph));
  float dn = n < 0.5 ? box : (n < 1.5 ? tor : (n < 2.5 ? oct : sph));
  float d = mix(da, dn, f);
  d -= 0.08*u_bass + 0.06*u_pulse;
  d += 0.035*sin(q.x*9.0 + t*3.0)*sin(q.y*8.0 - t*2.0)*sin(q.z*7.0)*(0.3 + 1.2*u_high);
  return d;
}
vec3 scene(vec2 p, vec2 uv){
  vec3 ro = vec3(0.0, 0.0, -3.2);
  vec3 rd = normalize(vec3(p, 1.5));
  float t = 0.0, hit = 0.0;
  for (int i = 0; i < 56; i++){
    float d = mpMap(ro + rd*t);
    if (d < 0.0015){ hit = 1.0; break; }
    t += d*0.8;
    if (t > 6.0) break;
  }
  float r = length(p), ang = atan(p.y, p.x)/6.2831853 + 0.5;
  float bar = spec(abs(ang*2.0 - 1.0)*0.8);
  vec3 c = hsv(u_hue + 0.6, 0.7, 0.025);
  c += hsv(u_hue + 0.4 + 0.2*ang, 0.75, 1.0)*smoothstep(0.012, 0.0, abs(r - 0.42 - 0.12*bar) - 0.004)*(0.4 + bar);
  if (hit > 0.5){
    vec3 q = ro + rd*t;
    vec2 e = vec2(0.0015, -0.0015);
    vec3 n = normalize(e.xyy*mpMap(q + e.xyy) + e.yyx*mpMap(q + e.yyx) + e.yxy*mpMap(q + e.yxy) + e.xxx*mpMap(q + e.xxx));
    vec3 L = normalize(vec3(-0.5, 0.7, -0.6));
    float dif = clamp(dot(n, L), 0.0, 1.0);
    float fres = pow(1.0 - abs(dot(n, rd)), 2.5);
    float spc = pow(clamp(dot(reflect(rd, n), L), 0.0, 1.0), 24.0);
    c = hsv(u_hue + 0.15*n.y + 0.1*n.x, 0.8 - 0.15*u_minor, 0.1 + 0.6*dif);
    c += hsv(u_hue + 0.45 + 0.3*fres, 0.7, 1.0)*fres*0.9;
    c += vec3(spc)*0.8;
  }
  c += hsv(u_hue + 0.1, 0.3, 1.0)*0.3*u_bar*smoothstep(1.0, 0.3, r);
  return c;
}` },

{ name: 'Chrome balls', soft: true, energy: 0.45, code: `
float chMap(vec3 q){
  float t = u_time*u_speed*0.5;
  float k = 0.45 + 0.2*u_bass;
  float d = 10.0;
  for (int i = 0; i < 5; i++){
    float fi = float(i);
    vec3 c = vec3(sin(t*(0.7 + 0.13*fi) + fi*1.7), sin(t*(0.5 + 0.11*fi) + fi*2.9)*0.7, sin(t*(0.6 + 0.07*fi) + fi*0.9)*0.6)*0.85;
    float s = length(q - c) - (0.38 + 0.08*sin(fi + t) + 0.05*u_pulse);
    float h = clamp(0.5 + 0.5*(s - d)/k, 0.0, 1.0);
    d = mix(s, d, h) - k*h*(1.0 - h);
  }
  return d;
}
vec3 chEnv(vec3 d){
  float y = d.y;
  float az = atan(d.z, d.x)/6.2831853 + 0.5;
  float sp = spec(abs(az*2.0 - 1.0)*0.85);
  vec3 sky = hsv(u_hue - 0.05*y, 0.7 - 0.1*u_minor, 0.05 + 0.3*max(y, 0.0));
  float horizon = exp(-abs(y - 0.25*sp)*18.0);
  vec3 c = sky + hsv(u_hue + 0.05 + 0.1*az, 0.8, 1.0)*horizon*(0.4 + 1.4*sp);
  c += hsv(u_hue + 0.5, 0.4, 1.0)*pow(max(dot(d, normalize(vec3(0.4, 0.8, -0.3))), 0.0), 40.0)*1.5;
  c += hsv(u_hue + 0.03, 0.6, 0.15)*step(y, 0.0)*(0.5 + 0.5*sin(az*80.0));
  return c;
}
vec3 scene(vec2 p, vec2 uv){
  vec3 ro = vec3(0.0, 0.3, -3.4);
  vec3 rd = normalize(vec3(p, 1.5));
  rd.yz *= rot(0.08);
  float t = 0.0, hit = 0.0;
  for (int i = 0; i < 48; i++){
    float d = chMap(ro + rd*t);
    if (d < 0.002){ hit = 1.0; break; }
    t += d;
    if (t > 7.0) break;
  }
  vec3 c = chEnv(rd)*0.25;
  if (hit > 0.5){
    vec3 q = ro + rd*t;
    vec2 e = vec2(0.002, -0.002);
    vec3 n = normalize(e.xyy*chMap(q + e.xyy) + e.yyx*chMap(q + e.yyx) + e.yxy*chMap(q + e.yxy) + e.xxx*chMap(q + e.xxx));
    float fres = 0.6 + 0.4*pow(1.0 - abs(dot(n, rd)), 2.0);
    c = chEnv(reflect(rd, n))*fres*(0.8 + 0.4*u_level);
  }
  return c;
}` },

{ name: 'Night terrain', soft: false, energy: 0.75, code: `
float ntH(vec2 x){
  return noise(x*0.35)*1.6 + noise(x*0.9 + 3.1)*0.5 + noise(x*2.1 + 7.3)*0.15 - 0.9;
}
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(0.8 + 1.6*u_energy);
  vec3 ro = vec3(1.8*sin(T*0.07), 0.0, T*1.4);
  ro.y = max(ntH(ro.xz), ntH(ro.xz + vec2(0.0, 1.5))) + 0.9 + 0.12*sin(6.2831853*u_beat*0.25);
  vec3 rd = normalize(vec3(p, 1.1));
  rd.yz *= rot(0.22);
  rd.xy *= rot(0.15*sin(T*0.11));
  float t = 0.05, hit = 0.0;
  for (int i = 0; i < 64; i++){
    vec3 q = ro + rd*t;
    float d = q.y - ntH(q.xz);
    if (d < 0.003*t){ hit = 1.0; break; }
    t += max(0.02, d*0.5);
    if (t > 26.0) break;
  }
  float sy = rd.y;
  vec3 c = hsv(u_hue + 0.04 + 0.03*u_minor, 0.75, 0.02 + 0.18*exp(-max(sy, 0.0)*7.0));
  vec2 sp = vec2(atan(rd.x, rd.z), sy);
  float star = step(0.985, hash(floor(sp*120.0)))*smoothstep(0.0, 0.2, sy)*(0.4 + 0.6*u_high);
  c += vec3(star);
  vec2 mp = rd.xy - vec2(0.25, 0.22);
  c += hsv(u_hue + 0.08, 0.6, 1.0)*(smoothstep(0.075, 0.07, length(mp))*0.9 + exp(-length(mp)*9.0)*0.25)*(0.8 + 0.4*u_pulse);
  if (hit > 0.5){
    vec3 q = ro + rd*t;
    vec2 g = abs(fract(q.xz) - 0.5);
    float w = 0.012*t + 0.01;
    float line = smoothstep(w, 0.0, 0.5 - max(g.x, g.y));
    float lev = spec(fract(floor(q.x)*0.083 + 0.02));
    float wavefront = exp(-abs(q.z - ro.z - 18.0*fract(u_beat))*1.2);
    float fog = exp(-t*0.085);
    float slope = clamp((ntH(q.xz + vec2(0.05, 0.0)) - ntH(q.xz))*20.0, -1.0, 1.0);
    vec3 base = hsv(u_hue + 0.05, 0.8, 0.03 + 0.04*(0.5 + 0.5*slope));
    c = base + hsv(u_hue - 0.08*lev, 0.8, 1.0)*line*(0.35 + 1.2*lev + 0.6*u_bar);
    c += hsv(u_hue + 0.5, 0.6, 1.0)*wavefront*line*1.5*(0.3 + u_pulse);
    c = mix(hsv(u_hue + 0.04, 0.75, 0.12), c, fog);
  }
  return c;
}` },

{ name: 'Light city', soft: false, energy: 0.8, code: `
float lcH(vec2 id){ float h = hash(id + 3.7); return (mod(id.x, 4.0) < 0.5) ? -1.0 : 0.25 + 1.5*h*h; }
float lcMap(vec3 q, vec3 rd, out float stepcap){
  vec2 id = floor(q.xz);
  vec2 f = fract(q.xz) - 0.5;
  float h = lcH(id);
  vec2 sg = sign(rd.xz);
  vec2 tb = (sg*0.5 - f)/(rd.xz + sg*1e-4);
  stepcap = min(tb.x, tb.y) + 0.01;
  vec3 d = vec3(abs(f.x) - 0.33, q.y - h, abs(f.y) - 0.33);
  float bx = length(max(d, 0.0)) + min(max(d.x, max(d.y, d.z)), 0.0);
  return min(bx, q.y);
}
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(0.6 + 1.2*u_energy);
  float zc = T*1.6 + 2.0*(u_beat - sin(6.2831853*u_beat)/6.2831853);
  vec3 ro = vec3(0.3*sin(T*0.2), 2.4 + 0.2*sin(T*0.17), zc);
  vec3 rd = normalize(vec3(p, 1.0));
  rd.yz *= rot(0.45);
  rd.xy *= rot(0.18*sin(T*0.13));
  float t = 0.0, hit = 0.0, cap = 1.0;
  for (int i = 0; i < 64; i++){
    vec3 q = ro + rd*t;
    float d = lcMap(q, rd, cap);
    if (d < 0.002){ hit = 1.0; break; }
    t += min(d, cap);
    if (t > 20.0) break;
  }
  vec3 c = hsv(u_hue + 0.03, 0.8, 0.02 + 0.08*smoothstep(0.0, 0.6, uv.y));
  if (hit > 0.5){
    vec3 q = ro + rd*t;
    vec2 id = floor(q.xz);
    vec2 f = fract(q.xz) - 0.5;
    float h = lcH(id);
    float fog = exp(-t*0.12);
    if (q.y < 0.004){
      float street = mod(id.x, 4.0) < 0.5 ? 1.0 : 0.0;
      float lanes = exp(-abs(abs(f.x) - 0.15)*60.0)*street;
      float cars = step(0.8, fract(q.z*0.7 + sign(f.x)*u_time*u_speed*1.5 + hash(id)*3.0))*lanes;
      float edge = exp(-(0.5 - max(abs(f.x), abs(f.y)))*30.0)*(1.0 - street);
      c = hsv(u_hue + 0.5, 0.7, 1.0)*lanes*0.25 + hsv(u_hue + 0.05, 0.6, 1.0)*cars*1.4;
      c += hsv(u_hue + 0.55, 0.6, 1.0)*edge*0.2*(0.4 + u_bass);
    } else {
      float side = abs(f.x) > abs(f.y) ? f.y : f.x;
      float roof = step(h - 0.004, q.y);
      vec2 win = vec2(side*12.0, q.y*14.0);
      vec2 wi = floor(win);
      float lit = step(0.55 - 0.25*u_high, hash(wi + id*7.1));
      float wmask = step(0.25, fract(win.x))*step(0.3, fract(win.y));
      float strip = exp(-abs(q.y - h + 0.03)*80.0);
      float lev = spec(fract(abs(id.y)*0.05 + abs(id.x)*0.11));
      c = hsv(u_hue, 0.6, 0.04);
      c += hsv(u_hue + 0.1*hash(wi), 0.45, 1.0)*lit*wmask*(1.0 - roof)*(0.25 + 0.6*lev);
      c += hsv(u_hue + 0.5, 0.8, 1.0)*strip*(0.5 + 1.5*lev + u_bar);
      float beacon = roof*exp(-length(f)*14.0)*step(1.2, h);
      c += hsv(u_hue + 0.95, 0.9, 1.0)*beacon*(0.3 + 2.0*u_pulse);
    }
    c *= fog;
    c += hsv(u_hue + 0.03, 0.6, 0.1)*(1.0 - fog);
  }
  return c;
}` },

{ name: 'Ringed planet', soft: true, energy: 0.25, code: `
vec3 scene(vec2 p, vec2 uv){
  float a = u_time*u_speed*0.04;
  vec3 ro = vec3(0.0, 0.0, -5.0);
  vec3 rd = normalize(vec3(p, 1.7));
  mat2 tl = rot(0.42);
  ro.yz *= rot(0.32); rd.yz *= rot(0.32);
  ro.xy *= tl; rd.xy *= tl;
  vec2 sp = vec2(atan(rd.x, rd.z), asin(clamp(rd.y, -1.0, 1.0)))*90.0;
  float st = step(0.992, hash(floor(sp)))*smoothstep(0.5, 0.1, length(fract(sp) - 0.5));
  vec3 c = hsv(u_hue, 0.7, 0.015) + vec3(st)*(0.5 + 0.5*sin(u_time*2.0 + hash(floor(sp))*20.0))*0.6;
  c += hsv(u_hue + 0.08, 0.6, 0.07)*fbm(rd.xy*3.0 + 2.0);
  vec3 L = normalize(vec3(-0.8, 0.35, -0.3));
  float bq = dot(ro, rd), cq = dot(ro, ro) - 1.0;
  float disc = bq*bq - cq;
  float tp = 1e9;
  if (disc > 0.0) tp = -bq - sqrt(disc);
  float tr = -ro.y/(rd.y + 1e-5);
  vec3 rp = ro + rd*tr;
  float rr = length(rp.xz);
  if (disc > 0.0){
    vec3 q = ro + rd*tp;
    vec3 qq = q; qq.xz *= rot(a*3.0);
    float lat = qq.y*6.0 + 0.6*fbm(qq.xz*2.0 + vec2(u_time*0.02, 0.0));
    float bands = 0.5 + 0.5*sin(lat*3.0);
    float dif = clamp(dot(q, L), 0.0, 1.0);
    vec3 pc = mix(hsv(u_hue + 0.05, 0.6 - 0.1*u_minor, 0.5), hsv(u_hue + 0.12, 0.4, 0.9), bands);
    float rs = 1.0;
    float tsh = -q.y/(L.y + 1e-5);
    vec3 sh = q + L*tsh;
    float shr = length(sh.xz);
    if (tsh > 0.0 && shr > 1.35 && shr < 2.3) rs = 0.35;
    c = pc*(0.02 + dif*rs)*(0.75 + 0.35*u_level);
    c += hsv(u_hue + 0.55, 0.6, 1.0)*pow(1.0 - abs(dot(q, rd)), 4.0)*0.6*(0.2 + 0.5*dif);
  }
  if (tr > 0.0 && tr < tp && rr > 1.35 && rr < 2.3){
    float x = (rr - 1.35)/0.95;
    float lev = spec(0.05 + 0.6*x);
    float ring = (0.55 + 0.45*sin(x*60.0)*sin(x*23.0 + 1.0))*smoothstep(0.0, 0.05, x)*smoothstep(1.0, 0.9, x);
    ring *= 1.0 - 0.85*smoothstep(0.03, 0.0, abs(x - 0.62));
    float lit = 1.0;
    float b2 = dot(rp, L), c2 = dot(rp, rp) - 1.0;
    if (b2 < 0.0 && b2*b2 - c2 > 0.0) lit = 0.15;
    vec3 rc = hsv(u_hue + 0.08 + 0.15*x, 0.55, 1.0)*ring*(0.35 + 0.9*lev + 0.25*u_pulse)*lit;
    c = c*(1.0 - 0.6*ring) + rc*0.8;
  }
  return c;
}` },

{ name: 'Wormhole', soft: false, energy: 0.85, code: `
vec2 whPath(float z){ return vec2(sin(z*0.31)*1.6 + sin(z*0.13)*0.8, cos(z*0.23)*1.2); }
float whMap(vec3 q){
  vec2 o = q.xy - whPath(q.z);
  float r = length(o);
  float a = atan(o.y, o.x);
  float rad = 1.0 + 0.12*sin(a*5.0 + q.z*1.5 + u_time) + 0.15*u_bass*sin(q.z*3.0 - u_time*4.0);
  return (rad - r)*0.7;
}
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(1.0 + 2.2*u_energy);
  float z = T*1.2 + 0.4*sin(6.2831853*u_beat)/6.2831853;
  vec3 ro = vec3(whPath(z), z);
  vec3 ta = vec3(whPath(z + 1.5), z + 1.5);
  vec3 fw = normalize(ta - ro);
  vec3 rt = normalize(cross(vec3(0.0, 1.0, 0.0), fw));
  vec3 up = cross(fw, rt);
  vec2 pp = p*rot(u_time*0.2 + 0.4*sin(T*0.1));
  vec3 rd = normalize(pp.x*rt + pp.y*up + (0.75 - 0.15*u_pulse)*fw);
  float t = 0.0;
  for (int i = 0; i < 56; i++){
    float d = whMap(ro + rd*t);
    if (d < 0.002) break;
    t += d;
    if (t > 18.0) break;
  }
  vec3 q = ro + rd*t;
  vec2 o = q.xy - whPath(q.z);
  float a = atan(o.y, o.x)/6.2831853;
  float flow = q.z*0.6 - u_time*u_speed*1.5;
  float s1 = pow(0.5 + 0.5*sin((a*8.0 + flow)*6.2831853), 6.0);
  float rings = pow(0.5 + 0.5*sin(q.z*4.0 - u_time*6.0*u_speed), 10.0);
  float lev = spec(fract(q.z*0.05));
  float fog = exp(-t*0.12);
  vec3 c = hsv(u_hue + 0.1*sin(q.z*0.2), 0.8 - 0.1*u_minor, 1.0)*s1*(0.25 + 0.8*u_mid);
  c += hsv(u_hue + 0.5, 0.7, 1.0)*rings*(0.2 + 1.5*lev);
  c += hsv(u_hue + 0.04, 0.8, 0.08);
  c *= fog;
  c += hsv(u_hue + 0.15, 0.4, 1.0)*exp(-t*0.05)*smoothstep(0.0, 1.0, t/18.0)*0.8*(0.5 + u_level);
  c += hsv(u_hue + 0.05, 0.25, 1.0)*0.35*u_bar*exp(-length(p)*4.0);
  return c;
}` },

{ name: 'Light temple', soft: true, energy: 0.3, code: `
float ltMap(vec3 q){
  vec3 c = q; c.x = abs(c.x) - 1.8; c.z = mod(c.z, 2.0) - 1.0;
  float ang = atan(c.z, c.x);
  float rr = length(c.xz);
  float col = rr - 0.28 - 0.015*cos(ang*14.0);
  float base = max(rr - 0.38, abs(q.y + 1.0) - 0.15);
  float cap = max(rr - 0.38, abs(q.y - 1.6) - 0.1);
  return min(min(col, min(base, cap)), q.y + 1.0);
}
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*0.35;
  vec3 ro = vec3(0.25*sin(T*0.5), -0.1 + 0.1*sin(T*0.4), T*1.2);
  vec3 rd = normalize(vec3(p, 1.1));
  rd.xz *= rot(0.12*sin(T*0.3));
  float t = 0.0, hit = 0.0, beams = 0.0;
  for (int i = 0; i < 56; i++){
    vec3 q = ro + rd*t;
    float d = ltMap(q);
    float bz = mod(q.z + 1.0, 2.0) - 1.0;
    vec2 bc = vec2(q.x + 0.35*(q.y - 2.0), bz);
    float lev = spec(fract(floor((q.z + 1.0)*0.5)*0.09 + 0.04));
    beams += exp(-dot(bc, bc)*6.0)*smoothstep(-1.0, 1.5, q.y)*(0.25 + lev)*min(d, 0.3);
    if (d < 0.002){ hit = 1.0; break; }
    t += d;
    if (t > 18.0) break;
  }
  vec3 c = hsv(u_hue + 0.62, 0.6 - 0.1*u_minor, 0.03 + 0.05*smoothstep(0.0, 0.5, p.y));
  if (hit > 0.5){
    vec3 q = ro + rd*t;
    vec2 e = vec2(0.002, -0.002);
    vec3 n = normalize(e.xyy*ltMap(q + e.xyy) + e.yyx*ltMap(q + e.yyx) + e.yxy*ltMap(q + e.yxy) + e.xxx*ltMap(q + e.xxx));
    vec3 L = normalize(vec3(-0.35, 1.0, 0.0));
    float dif = clamp(dot(n, L), 0.0, 1.0);
    float fog = exp(-t*0.14);
    vec3 m = hsv(u_hue + 0.08, 0.35, 0.12 + 0.45*dif);
    if (q.y < -0.995){
      vec2 tile = abs(fract(q.xz*0.5) - 0.5);
      m = hsv(u_hue + 0.6, 0.4, 0.05) + hsv(u_hue + 0.1, 0.5, 1.0)*exp(-(0.5 - max(tile.x, tile.y))*40.0)*0.25;
      vec2 sp = vec2(q.x + 1.05, mod(q.z + 1.0, 2.0) - 1.0);
      m += hsv(u_hue + 0.1, 0.5, 1.0)*exp(-dot(sp, sp)*4.0)*0.5;
    }
    c = mix(c, m*(0.7 + 0.5*u_level), fog);
  }
  c += hsv(u_hue + 0.1, 0.45, 1.0)*beams*1.6*(0.6 + 0.6*u_mid + 0.25*u_pulse);
  c += hsv(u_hue + 0.15, 0.5, 1.0)*exp(-length(p - vec2(0.0, 0.05))*6.0)*0.35*(0.5 + u_bass);
  return c;
}` },

{ name: 'Geodesic', soft: false, energy: 0.65, code: `
float gdPlanes(vec3 q, out float second, out float idx){
  vec3 a = abs(q);
  float best = -10.0, sec = -10.0, bi = 0.0;
  for (int i = 0; i < 7; i++){
    float fi = float(i);
    vec3 n = vec3(0.57735);
    if (i == 1) n = vec3(0.0, 0.35682, 0.93417);
    else if (i == 2) n = vec3(0.35682, 0.93417, 0.0);
    else if (i == 3) n = vec3(0.93417, 0.0, 0.35682);
    else if (i == 4) n = vec3(0.0, 0.52573, 0.85065)*1.04;
    else if (i == 5) n = vec3(0.52573, 0.85065, 0.0)*1.04;
    else if (i == 6) n = vec3(0.85065, 0.0, 0.52573)*1.04;
    float v = dot(a, n);
    if (v > best){ sec = best; best = v; bi = fi; } else if (v > sec){ sec = v; }
  }
  second = sec; idx = bi;
  return best;
}
float gdMap(vec3 q){ float s, i; return gdPlanes(q, s, i) - (1.0 + 0.1*u_bass + 0.06*u_pulse); }
vec3 scene(vec2 p, vec2 uv){
  float bb = u_beat*0.25;
  float ang = 1.2566371*(floor(bb) + smoothstep(0.0, 0.3, fract(bb))) + 0.2*u_time*u_speed;
  vec3 ro = vec3(0.0, 0.0, -3.6);
  vec3 rd = normalize(vec3(p, 1.5));
  mat2 ra = rot(ang), rb = rot(0.4 + 0.15*u_time*u_speed);
  ro.xz *= ra; rd.xz *= ra; ro.yz *= rb; rd.yz *= rb;
  float t = 0.0, hit = 0.0;
  for (int i = 0; i < 40; i++){
    float d = gdMap(ro + rd*t);
    if (d < 0.0015){ hit = 1.0; break; }
    t += d;
    if (t > 7.0) break;
  }
  float r = length(p);
  vec3 c = hsv(u_hue + 0.62, 0.7, 0.02) + hsv(u_hue + 0.55, 0.7, 1.0)*0.12*exp(-r*3.0)*(0.5 + u_bass);
  float halo = spec(abs(atan(p.y, p.x))/3.14159);
  c += hsv(u_hue + 0.3, 0.7, 1.0)*smoothstep(0.02, 0.0, abs(r - 0.47 - 0.05*halo))*0.5*(0.3 + halo);
  if (hit > 0.5){
    vec3 q = ro + rd*t;
    float sec, idx;
    float best = gdPlanes(q, sec, idx);
    float edge = smoothstep(0.035, 0.0, best - sec);
    vec2 e = vec2(0.0015, -0.0015);
    vec3 n = normalize(e.xyy*gdMap(q + e.xyy) + e.yyx*gdMap(q + e.yyx) + e.yxy*gdMap(q + e.yxy) + e.xxx*gdMap(q + e.xxx));
    vec3 sg = sign(q);
    float fid = idx + dot(sg, vec3(7.0, 13.0, 29.0));
    float lev = spec(fract(abs(fid)*0.037 + 0.03));
    float dif = clamp(dot(n, normalize(vec3(0.4, 0.8, -0.5))), 0.0, 1.0);
    float fres = pow(1.0 - abs(dot(n, rd)), 3.0);
    c = hsv(u_hue + 0.05*idx, 0.7 - 0.1*u_minor, 0.04 + 0.25*dif) + hsv(u_hue + 0.1*idx, 0.8, 1.0)*lev*lev*0.9;
    c += hsv(u_hue + 0.5, 0.5, 1.0)*fres*0.4;
    c = mix(c, hsv(u_hue + 0.5, 0.4, 1.0)*(1.0 + 1.5*u_pulse), edge);
  }
  c += hsv(u_hue + 0.1, 0.25, 1.0)*0.25*u_bar*exp(-r*2.5);
  return c;
}` },

/* First-person flights. */

{ name: 'Earth flyover', soft: true, energy: 0.3, code: `
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(0.03 + 0.03*u_energy);
  vec3 ro = vec3(0.0);
  vec3 rd = normalize(vec3(p, 1.0));
  rd.yz *= rot(0.38);
  rd.xy *= rot(0.12*sin(u_time*0.05));
  vec3 C = vec3(0.0, -3.25, 0.0);
  float R = 3.0;
  vec3 oc = ro - C;
  float b = dot(oc, rd), cc = dot(oc, oc) - R*R;
  float disc = b*b - cc;
  vec3 sun = normalize(vec3(0.9, 0.35, 0.6));
  vec2 sp = vec2(atan(rd.x, rd.z), rd.y)*80.0;
  vec3 c = hsv(u_hue, 0.7, 0.01) + vec3(step(0.993, hash(floor(sp))))*0.5;
  if (disc > 0.0){
    float t = -b - sqrt(disc);
    vec3 q = ro + rd*t;
    vec3 n = normalize(q - C);
    vec3 g = n; g.yz *= rot(T*6.0); g.xz *= rot(0.3);
    vec2 m = vec2(g.x*2.6 + g.y, g.z*2.6 - g.y*0.7);
    float land = fbm(m*1.6 + 4.0);
    float isl = smoothstep(0.5, 0.53, land);
    float cl = smoothstep(0.45, 0.85, fbm(m*3.0 + vec2(T*8.0, 1.0)));
    float day = dot(n, sun);
    float lit = smoothstep(-0.15, 0.25, day);
    vec3 sea = mix(hsv(0.6, 0.8, 0.22), hsv(u_hue, 0.8, 0.22), 0.5);
    vec3 grd = mix(hsv(0.27 + 0.1*(u_hue - 0.5), 0.5, 0.3), hsv(0.09, 0.45, 0.42), smoothstep(0.55, 0.68, land));
    vec3 surf = mix(sea, grd, isl);
    float glint = pow(max(dot(reflect(rd, n), sun), 0.0), 30.0)*(1.0 - isl);
    surf = surf*lit + vec3(glint)*0.6*lit;
    vec2 ci = floor(m*40.0);
    float city = step(0.86, hash(ci))*isl*(1.0 - lit);
    surf += hsv(u_hue + 0.1, 0.7, 1.0)*city*(0.35 + 0.5*u_level + 0.3*u_pulse)*(0.6 + 0.4*hash(ci + 1.0));
    surf = mix(surf, vec3(0.9)*(0.05 + 0.85*lit), cl*0.85);
    float fr = pow(1.0 - max(dot(n, -rd), 0.0), 6.0);
    c = surf + hsv(u_hue, 0.6, 1.0)*fr*(0.08 + 0.3*lit);
  } else {
    float dd = sqrt(max(dot(oc, oc) - b*b, 0.0)) - R;
    c += hsv(u_hue, 0.65, 1.0)*exp(-dd*12.0)*(0.25 + 0.35*u_mid);
  }
  c += hsv(u_hue + 0.1, 0.5, 1.0)*pow(max(dot(rd, sun), 0.0), 200.0)*2.0;
  return c;
}` },

{ name: 'Sunset clouds', soft: true, energy: 0.3, code: `
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(0.4 + 0.6*u_energy);
  vec3 rd = normalize(vec3(p, 1.0));
  rd.xy *= rot(0.1*sin(T*0.15));
  rd.yz *= rot(0.05);
  vec3 sun = normalize(vec3(0.2, 0.06, 1.0));
  float sd = max(dot(rd, sun), 0.0);
  float y = rd.y;
  vec3 c = mix(hsv(u_hue + 0.42, 0.8, 0.9), hsv(u_hue + 0.03*u_minor, 0.7, 0.12), smoothstep(-0.05, 0.45, y));
  c += hsv(u_hue + 0.45, 0.5, 1.0)*(pow(sd, 400.0)*3.0 + pow(sd, 12.0)*0.35)*(0.85 + 0.3*u_pulse);
  if (y < 0.0){
    vec3 acc = vec3(0.0); float tr = 1.0;
    for (int i = 0; i < 4; i++){
      float fi = float(i);
      float h = 0.6 + fi*0.12;
      float t = h/(-y + 0.02);
      vec2 q = rd.xz*t + vec2(0.0, T*1.5);
      float den = smoothstep(0.42, 0.75, fbm(q*0.35 + fi*3.1));
      float edge = smoothstep(0.75, 0.42, fbm(q*0.35 + fi*3.1 + vec2(0.06, 0.12)));
      vec3 cl = mix(hsv(u_hue + 0.05, 0.5, 0.12), hsv(u_hue + 0.45, 0.6, 1.0), 0.25 + 0.75*edge*(1.0 - fi*0.2));
      cl = mix(cl, c, 1.0 - exp(-t*0.06));
      acc += cl*den*tr;
      tr *= 1.0 - den;
    }
    c = acc + hsv(u_hue, 0.6, 0.06)*tr;
  }
  c += hsv(u_hue + 0.1, 0.5, 1.0)*0.12*u_bass*exp(-length(rd.xy - sun.xy/sun.z)*3.0);
  return c;
}` },

{ name: 'Canyon run', soft: false, energy: 0.75, code: `
float cyPath(float z){ return sin(z*0.21)*2.2 + sin(z*0.09)*1.5; }
float cyMap(vec3 q){
  float x = q.x - cyPath(q.z);
  float w = 1.2 + 0.4*sin(q.z*0.17) + 0.25*q.y;
  float wall = w - abs(x) + 0.25*noise(q.yz*vec2(3.0, 1.5)) + 0.1*sin(q.y*9.0);
  return min(wall*0.6, q.y + 1.0 - 0.1*noise(q.xz*2.0));
}
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(1.0 + 2.0*u_energy);
  float z = T*1.5;
  vec3 ro = vec3(cyPath(z), -0.3 + 0.1*sin(6.2831853*u_beat*0.25), z);
  float dx = cyPath(z + 2.0) - cyPath(z);
  vec3 fw = normalize(vec3(dx, -0.05, 2.0));
  vec3 rt = normalize(cross(vec3(0.0, 1.0, 0.0), fw));
  vec3 up = cross(fw, rt);
  vec2 pp = p*rot(-dx*0.25);
  vec3 rd = normalize(pp.x*rt + pp.y*up + 0.9*fw);
  float t = 0.0, hit = 0.0;
  for (int i = 0; i < 60; i++){
    float d = cyMap(ro + rd*t);
    if (d < 0.003*t){ hit = 1.0; break; }
    t += d;
    if (t > 30.0) break;
  }
  vec3 sky = mix(hsv(u_hue + 0.07, 0.7, 0.55), hsv(u_hue + 0.65, 0.6, 0.15), smoothstep(0.0, 0.5, rd.y));
  vec3 c = sky;
  if (hit > 0.5){
    vec3 q = ro + rd*t;
    vec2 e = vec2(0.003, -0.003);
    vec3 n = normalize(e.xyy*cyMap(q + e.xyy) + e.yyx*cyMap(q + e.yyx) + e.yxy*cyMap(q + e.yxy) + e.xxx*cyMap(q + e.xxx));
    vec3 L = normalize(vec3(0.6, 0.7, 0.3));
    float dif = clamp(dot(n, L), 0.0, 1.0);
    float strata = 0.5 + 0.5*sin(q.y*14.0 + noise(q.xz)*2.0);
    vec3 rock = mix(hsv(u_hue + 0.03, 0.7, 0.35), hsv(u_hue + 0.08, 0.5, 0.6), strata);
    c = rock*(0.08 + 0.9*dif);
    if (q.y < -0.85){
      float river = exp(-abs(q.x - cyPath(q.z))*3.0);
      float lev = spec(fract(q.z*0.03));
      c = mix(c*0.5, hsv(u_hue + 0.5, 0.7, 1.0)*(0.25 + 0.9*lev + 0.5*u_bass), river);
    }
    float lamp = exp(-abs(fract(q.z*0.25 - u_beat*0.25) - 0.5)*30.0)*step(-0.85, q.y)*exp(-abs(q.y + 0.2)*4.0);
    c += hsv(u_hue + 0.55, 0.7, 1.0)*lamp*(0.5 + 1.5*u_pulse);
    c = mix(sky, c, exp(-t*0.06));
  }
  c += hsv(u_hue + 0.1, 0.3, 1.0)*0.2*u_bar*smoothstep(0.0, 0.5, uv.y);
  return c;
}` },

{ name: 'Ocean skim', soft: true, energy: 0.45, code: `
float ocH(vec2 x, float t){
  return 0.06*sin(x.x*1.3 + t) + 0.05*sin(x.y*1.7 - t*1.2 + x.x*0.4) + 0.025*sin((x.x + x.y)*3.1 + t*1.7) + 0.012*sin(x.y*7.0 - x.x*5.0 + t*2.5);
}
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(1.2 + 2.5*u_energy);
  vec3 rd = normalize(vec3(p, 1.0));
  rd.xy *= rot(0.08*sin(u_time*0.2));
  rd.yz *= rot(0.06);
  vec3 moon = normalize(vec3(-0.2, 0.12, 1.0));
  vec3 c;
  float y = rd.y;
  vec3 skyH = hsv(u_hue + 0.03*u_minor, 0.6, 0.22);
  vec3 skyT = hsv(u_hue + 0.06, 0.7, 0.03);
  float az = atan(rd.x, rd.z)*0.5 + 0.5;
  if (y > -0.003){
    c = mix(skyH, skyT, smoothstep(0.0, 0.4, y));
    float md = max(dot(rd, moon), 0.0);
    c += hsv(u_hue + 0.1, 0.25, 1.0)*(smoothstep(0.9993, 0.9996, md)*1.2 + pow(md, 60.0)*0.3);
    float lev = spec(clamp(abs(az - 0.5)*2.5, 0.0, 1.0));
    c += hsv(u_hue + 0.5, 0.6, 1.0)*step(y, 0.02 + 0.05*lev)*0.15*(0.5 + lev);
    vec2 sp = vec2(az*400.0, y*200.0);
    c += vec3(step(0.995, hash(floor(sp))))*smoothstep(0.05, 0.3, y)*0.6;
  } else {
    float t = 0.4/(-y);
    vec2 q = rd.xz*t + vec2(0.0, T*2.0);
    float tt = u_time*1.3;
    vec2 e = vec2(0.02, 0.0);
    float h0 = ocH(q, tt);
    vec3 n = normalize(vec3(h0 - ocH(q + e.xy, tt), e.x*(1.0 + t*0.3), h0 - ocH(q + e.yx, tt)));
    vec3 r = reflect(rd, n);
    float fres = 0.04 + 0.96*pow(1.0 - max(dot(n, -rd), 0.0), 5.0);
    vec3 refl = mix(skyH, skyT, smoothstep(0.0, 0.4, abs(r.y)));
    refl += hsv(u_hue + 0.1, 0.3, 1.0)*pow(max(dot(r, moon), 0.0), 300.0)*3.0*(0.8 + 0.5*u_pulse);
    vec3 deep = hsv(u_hue - 0.03, 0.8, 0.03);
    c = mix(deep, refl, fres);
    float foam = smoothstep(0.1, 0.14, h0 + 0.03*u_bass)*0.25;
    c += hsv(u_hue + 0.5, 0.3, 0.8)*foam*exp(-t*0.15);
    c = mix(c, skyH, 1.0 - exp(-t*0.02));
  }
  return c;
}` },

{ name: 'Asteroid field', soft: false, energy: 0.85, code: `
float asMap(vec3 q, out float id){
  vec3 cell = floor(q/3.0);
  vec3 f = mod(q, 3.0) - 1.5;
  float h = hash(cell.xy + cell.z*7.13);
  float h2 = hash(cell.zy + cell.x*3.7);
  id = h;
  vec3 o = (vec3(h, h2, fract(h*7.0 + h2)) - 0.5)*1.2;
  vec3 l = f - o;
  l.xy *= rot(u_time*(h - 0.5)*1.5);
  l.yz *= rot(u_time*(h2 - 0.5));
  float r = 0.25 + 0.4*h2;
  float d = length(l) - r;
  d += 0.06*sin(l.x*9.0 + h*6.0)*sin(l.y*8.0)*sin(l.z*7.0 + h2*5.0);
  return h > 0.35 ? d : 1.2;
}
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(1.0 + 2.0*u_energy);
  float zc = T*2.0 + 3.0*(u_beat - sin(6.2831853*u_beat)/6.2831853);
  vec3 ro = vec3(1.5 + 0.7*sin(T*0.13), 1.5 + 0.5*cos(T*0.11), zc);
  vec3 rd = normalize(vec3(p, 1.0 - 0.15*u_pulse));
  rd.xy *= rot(0.25*sin(T*0.07));
  float t = 0.0, hit = 0.0, id = 0.0;
  for (int i = 0; i < 60; i++){
    float d = asMap(ro + rd*t, id);
    if (d < 0.003){ hit = 1.0; break; }
    t += min(d, 1.0);
    if (t > 30.0) break;
  }
  vec3 c = hsv(u_hue, 0.7, 0.015);
  for (int k = 0; k < 3; k++){
    float fk = float(k);
    vec2 sid = floor(p*(4.0 + fk*3.0)*12.0);
    float sz = fract(hash(sid + fk) - T*0.08*(1.0 + fk));
    c += vec3(step(0.97, hash(sid*1.3 + fk)))*smoothstep(0.9, 1.0, sz)*0.5;
  }
  c += hsv(u_hue + 0.08, 0.7, 0.16)*fbm(p*2.0 + 5.0)*smoothstep(-0.2, 0.5, p.y + p.x*0.3);
  vec3 sun = normalize(vec3(-0.6, 0.5, 0.3));
  if (hit > 0.5){
    vec3 q = ro + rd*t;
    float dum;
    vec2 e = vec2(0.003, -0.003);
    vec3 n = normalize(e.xyy*asMap(q + e.xyy, dum) + e.yyx*asMap(q + e.yyx, dum) + e.yxy*asMap(q + e.yxy, dum) + e.xxx*asMap(q + e.xxx, dum));
    float dif = clamp(dot(n, sun), 0.0, 1.0);
    float rim = pow(1.0 - abs(dot(n, rd)), 3.0);
    c = hsv(u_hue + 0.45 + 0.1*id, 0.35, 0.08 + 1.1*dif);
    c += hsv(u_hue + 0.5, 0.8, 1.0)*rim*(0.25 + 0.8*u_high + 0.8*u_pulse);
    c *= exp(-t*0.06);
  }
  c += hsv(u_hue + 0.1, 0.4, 1.0)*0.3*u_bar*exp(-length(p)*4.0);
  return c;
}` },

{ name: 'Mountain soar', soft: false, energy: 0.55, code: `
float msH(vec2 x){
  float h = 0.0, a = 1.0;
  vec2 q = x*0.25;
  for (int i = 0; i < 4; i++){
    float n = 1.0 - abs(noise(q)*2.0 - 1.0);
    h += a*n*n;
    q = q*2.1 + 9.2; a *= 0.45;
  }
  return h*1.6 - 1.4;
}
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(0.8 + 1.4*u_energy);
  vec3 ro = vec3(2.0*sin(T*0.05), 0.0, T*1.6);
  ro.y = 1.9 + 0.3*sin(T*0.1) + 0.1*sin(6.2831853*u_beat*0.25);
  vec3 rd = normalize(vec3(p, 1.1));
  rd.yz *= rot(0.18);
  rd.xy *= rot(0.2*sin(T*0.05 + 1.0));
  float t = 0.1, hit = 0.0;
  for (int i = 0; i < 64; i++){
    vec3 q = ro + rd*t;
    float d = q.y - msH(q.xz);
    if (d < 0.004*t){ hit = 1.0; break; }
    t += max(0.03, d*0.45);
    if (t > 32.0) break;
  }
  vec3 sun = normalize(vec3(-0.5, 0.18, 1.0));
  float sd = max(dot(rd, sun), 0.0);
  vec3 sky = mix(hsv(u_hue + 0.06, 0.65, 0.75), hsv(u_hue + 0.62 + 0.04*u_minor, 0.6, 0.2), smoothstep(-0.02, 0.4, rd.y));
  sky += hsv(u_hue + 0.08, 0.5, 1.0)*(pow(sd, 300.0)*2.0 + pow(sd, 8.0)*0.25);
  vec3 c = sky;
  if (hit > 0.5){
    vec3 q = ro + rd*t;
    vec2 e = vec2(0.04, 0.0);
    float h0 = msH(q.xz);
    vec3 n = normalize(vec3(h0 - msH(q.xz + e.xy), e.x, h0 - msH(q.xz + e.yx)));
    float dif = clamp(dot(n, sun), 0.0, 1.0);
    float snow = smoothstep(0.55, 0.8, h0 + 0.3*n.y - 0.15*u_bass);
    vec3 forest = hsv(u_hue + 0.3, 0.55, 0.12 + 0.1*noise(q.xz*8.0));
    vec3 rock = hsv(u_hue + 0.05, 0.3, 0.25);
    vec3 m = mix(forest, rock, smoothstep(0.0, 0.5, h0 + 0.3*(1.0 - n.y)));
    m = mix(m, vec3(0.9, 0.92, 1.0), snow);
    c = m*(0.06 + 1.1*dif);
    float spark = step(0.97, hash(floor(q.xz*30.0)))*snow*(0.3 + u_high + u_pulse);
    c += hsv(u_hue + 0.1, 0.3, 1.0)*spark;
    float valley = exp(-max(q.y + 0.6, 0.0)*4.0);
    c = mix(c, hsv(u_hue + 0.6, 0.4, 0.35), valley*0.6);
    c = mix(sky, c, exp(-t*0.06));
  }
  c += hsv(u_hue + 0.08, 0.4, 1.0)*0.18*u_bar*pow(sd, 4.0);
  return c;
}` },

/* Driving and riding POV: road scenes drawn analytically (ground-plane hit plus projected
 * lamps, cars, poles and trees). Curves are a parabola k*dz^2 ahead of the camera; lane
 * changes and leans flip every 8 beats (16-beat safe). */

{ name: 'Street race', soft: false, energy: 0.85, code: `
vec3 srWall(vec3 ro, vec3 rd){
  float sx = rd.x >= 0.0 ? 1.0 : -1.0;
  float tw = (sx*3.4 - ro.x)/(sx*max(abs(rd.x), 1e-4));
  vec3 h = ro + rd*tw;
  vec3 sky = hsv(u_hue + 0.04, 0.7, 0.03 + 0.14*exp(-abs(rd.y)*5.0));
  float seg = floor(h.z/3.0);
  float bh = 3.0 + 10.0*hash(vec2(seg, sx*7.0));
  if (h.y > bh) return sky;
  vec2 w = vec2(h.z*1.6, h.y*2.2);
  vec2 wi = floor(w);
  float lit = step(0.62, hash(wi + vec2(sx*31.0, seg)));
  float win = step(0.25, fract(w.x))*step(0.3, fract(w.y))*step(3.0, h.y);
  vec3 c = hsv(u_hue + 0.03, 0.5, 0.03) + hsv(u_hue + 0.12*hash(wi), 0.35, 0.45)*lit*win;
  float sg = hash(vec2(seg*1.7, sx + 4.0));
  vec2 sl = vec2(fract(h.z/3.0) - 0.5, h.y - 1.9 - sg*0.8);
  vec2 bx = abs(sl) - vec2(0.32, 0.22);
  float bd = max(bx.x, bx.y);
  float neon = (exp(-abs(bd)*80.0) + 0.3*step(bd, 0.0))*step(0.3, sg);
  c += hsv(u_hue + (sg > 0.7 ? 0.5 : 0.0) + 0.08*sg, 0.8, 1.0)*neon*(0.5 + 1.3*spec(sg*0.7) + 0.4*u_pulse);
  return mix(sky, c, exp(-tw*0.015));
}
vec2 srPrj(vec3 L, vec3 ro){ return (L.xy - ro.xy)/max(L.z - ro.z, 0.01) - vec2(0.0, 0.1); }
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(4.0 + 8.0*u_energy);
  float zc = T + 1.5*sin(6.2831853*u_beat)/6.2831853;
  float ph = fract(u_beat/8.0), k = mod(floor(u_beat/8.0), 2.0);
  float sw = smoothstep(0.0, 0.2, ph);
  float lx = k < 0.5 ? mix(1.2, -1.2, sw) : mix(-1.2, 1.2, sw);
  p *= rot((k < 0.5 ? 0.05 : -0.05)*sin(3.14159*clamp(ph*5.0, 0.0, 1.0)));
  vec3 ro = vec3(lx, 0.9, zc);
  vec3 rd = normalize(vec3(p.x, p.y + 0.1, 1.0));
  vec3 c = srWall(ro, rd);
  float ground = 0.0;
  if (rd.y < 0.0){
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    if (abs(g.x) < 3.4){
      ground = 1.0;
      float side = step(2.6, abs(g.x));
      vec3 base = hsv(u_hue + 0.05, 0.3, 0.02 + 0.03*side);
      float w = 0.04 + 0.002*tg;
      float dash = smoothstep(w, 0.0, abs(g.x))*step(fract(g.z*0.25), 0.5);
      float edge = smoothstep(w, 0.0, abs(abs(g.x) - 2.5));
      base += vec3(0.8, 0.8, 0.7)*(dash + edge)*0.35*exp(-tg*0.05);
      vec3 rr = normalize(vec3(rd.x + 0.03*(noise(g.xz*vec2(4.0, 1.0)) - 0.5), -rd.y, rd.z));
      float wet = 0.35 + 0.55*smoothstep(0.35, 0.7, noise(g.xz*0.7));
      float fres = 0.3 + 0.7*pow(1.0 + rd.y, 6.0);
      c = base + srWall(g, rr)*wet*fres*(1.0 - 0.5*side);
    }
  }
  vec3 lampc = hsv(u_hue + 0.1, 0.45, 1.0);
  for (int i = 0; i < 6; i++){
    float zk = (floor(zc/6.0) + float(i) + 1.0)*6.0;
    float dz = zk - zc;
    float r = 0.2/dz;
    for (int j = 0; j < 2; j++){
      float s = j == 0 ? -1.0 : 1.0;
      vec2 sp = srPrj(vec3(s*2.9, 4.2, zk), ro);
      float d = length(p - sp);
      c += lampc*(smoothstep(r, 0.0, d)*1.2 + 0.25*r*r/(d*d + r*r))*(0.6 + 0.4*u_level);
      vec2 sq = srPrj(vec3(s*2.9, -4.2, zk), ro);
      c += lampc*ground*0.18*r/(length((p - sq)*vec2(1.0, 0.2)) + r);
    }
  }
  vec3 tail = hsv(0.99, 0.85, 1.0);
  for (int i = 0; i < 3; i++){
    float fi = float(2 - i);
    float dz = 5.0 + fi*7.0 + 2.0*sin(u_time*0.4 + fi*2.0);
    float lane = fi == 1.0 ? -1.2 : 1.2;
    vec2 a = srPrj(vec3(lane - 0.85, 0.0, zc + dz), ro), b = srPrj(vec3(lane + 0.85, 1.25, zc + dz), ro);
    if (p.x > a.x && p.x < b.x && p.y > a.y && p.y < b.y){
      float vy = (p.y - a.y)/(b.y - a.y);
      c = hsv(u_hue + 0.05, 0.4, 0.025) + hsv(u_hue + 0.1, 0.3, 0.12)*step(0.65, vy)*step(vy, 0.92);
    }
    for (int j = 0; j < 2; j++){
      float s = j == 0 ? -1.0 : 1.0;
      vec2 sp = srPrj(vec3(lane + s*0.6, 0.6, zc + dz), ro);
      float r = 0.12/dz, d = length((p - sp)*vec2(0.6, 1.0));
      c += tail*(smoothstep(r, 0.0, d)*2.0 + 0.4*r*r/(d*d + r*r))*(0.7 + 0.6*u_pulse);
      vec2 sq = srPrj(vec3(lane + s*0.6, -0.6, zc + dz), ro);
      c += tail*ground*0.3*r/(length((p - sq)*vec2(1.0, 0.15)) + r);
    }
  }
  float a = atan(p.y, p.x), rr = length(p);
  float id = floor(a*60.0);
  float st = step(0.88, hash(vec2(id, 3.0)))*pow(fract(rr*2.0 - u_time*4.0*u_speed + hash(vec2(id, 1.0))), 8.0)*smoothstep(0.3, 0.75, rr);
  c += hsv(u_hue + 0.5, 0.3, 1.0)*st*(0.15 + 0.9*u_high);
  c += hsv(u_hue + 0.1, 0.3, 1.0)*0.1*u_bar;
  return c;
}` },

{ name: 'Night highway', soft: false, energy: 0.8, code: `
vec2 nhPrj(vec3 L, vec3 ro){ return (L.xy - ro.xy)/max(L.z - ro.z, 0.01) - vec2(0.0, 0.08); }
vec3 scene(vec2 p, vec2 uv){
  float D = 8.0;
  float zc = u_time*u_speed*(1.0 + 5.0*u_energy) + D*(u_beat + 0.25*sin(6.2831853*u_beat)/6.2831853);
  float ph = fract(u_beat/8.0), k = mod(floor(u_beat/8.0), 2.0);
  float sw = smoothstep(0.0, 0.25, ph);
  float lx = k < 0.5 ? mix(1.5, -1.5, sw) : mix(-1.5, 1.5, sw);
  vec3 ro = vec3(lx, 1.1, zc);
  vec3 rd = normalize(vec3(p.x, p.y + 0.08, 1.0));
  float y = p.y + 0.08;
  vec3 c = hsv(u_hue + 0.05 + 0.03*u_minor, 0.7, 0.02 + 0.12*exp(-max(y, 0.0)*6.0));
  if (y > 0.0){
    float bi = floor(p.x*28.0 + 100.0);
    float bh = 0.012 + 0.07*pow(hash(vec2(bi, 2.0)), 2.0)*smoothstep(0.9, 0.0, abs(p.x));
    if (y < bh) c = hsv(u_hue, 0.5, 0.03) + hsv(u_hue + 0.1, 0.4, 0.8)*step(0.82, hash(floor(vec2(p.x*260.0, y*260.0))))*0.6;
    c += hsv(u_hue + 0.08, 0.6, 1.0)*exp(-y*25.0)*0.25*(0.6 + 0.6*spec(abs(p.x)));
  } else {
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float ax = abs(g.x);
    float w = 0.05 + 0.003*tg;
    vec3 base = ax < 6.5 ? hsv(u_hue + 0.05, 0.2, 0.03) : hsv(u_hue + 0.1, 0.4, 0.01);
    float lines = smoothstep(w, 0.0, abs(ax - 6.0)) + smoothstep(w, 0.0, abs(ax - 0.12));
    lines += smoothstep(w, 0.0, abs(ax - 3.0))*step(fract(g.z*0.5), 0.4);
    float dzm = mod(g.z, D) - D*0.5;
    float pool = exp(-dzm*dzm*0.1)*exp(-pow(ax - 4.5, 2.0)*0.08);
    base += hsv(u_hue + 0.1, 0.45, 1.0)*pool*0.35*(0.6 + 0.6*u_level);
    base += vec3(0.85, 0.85, 0.75)*lines*0.4*(0.4 + pool);
    float fg = exp(-tg*0.012);
    c = base*fg + c*(1.0 - fg);
  }
  vec3 lampc = hsv(u_hue + 0.1, 0.45, 1.0);
  for (int i = 0; i < 6; i++){
    float zk = (floor(zc/D - 0.5) + float(i) + 1.5)*D;
    float dz = zk - zc;
    if (dz < 0.3) continue;
    float r = 0.35/dz;
    for (int j = 0; j < 2; j++){
      float s = j == 0 ? -1.0 : 1.0;
      vec2 sp = nhPrj(vec3(s*5.0, 6.0, zk), ro);
      float d = length((p - sp)*vec2(0.5, 1.4));
      c += lampc*(smoothstep(r, 0.0, d)*1.3 + 0.3*r*r/(d*d + r*r))*(0.6 + 0.5*u_pulse);
    }
  }
  vec3 tail = hsv(0.99, 0.85, 1.0);
  for (int i = 0; i < 4; i++){
    float fi = float(i);
    float dz = 45.0 - mod(u_time*u_speed*(5.0 + 2.0*fi) + fi*11.0, 50.0);
    if (dz < 1.0) continue;
    float lane = i == 0 ? -4.5 : (i == 1 ? 4.5 : (i == 2 ? -lx : -4.5));
    vec2 a = nhPrj(vec3(lane - 0.9, 0.0, zc + dz), ro), b = nhPrj(vec3(lane + 0.9, 1.3, zc + dz), ro);
    if (p.x > a.x && p.x < b.x && p.y > a.y && p.y < b.y) c = hsv(u_hue + 0.05, 0.4, 0.025);
    float fade = smoothstep(45.0, 30.0, dz);
    for (int j = 0; j < 2; j++){
      float s = j == 0 ? -1.0 : 1.0;
      vec2 sp = nhPrj(vec3(lane + s*0.65, 0.65, zc + dz), ro);
      float r = 0.12/dz, d = length((p - sp)*vec2(0.6, 1.0));
      c += tail*(smoothstep(r, 0.0, d)*2.0 + 0.4*r*r/(d*d + r*r))*fade;
    }
  }
  c += lampc*0.12*u_bar*smoothstep(0.0, 0.5, p.y);
  return c;
}` },

{ name: 'Tunnel drive', soft: false, energy: 0.9, code: `
vec3 scene(vec2 p, vec2 uv){
  float D = 4.0;
  float zc = u_time*u_speed*(2.0 + 6.0*u_energy) + D*(u_beat + 0.3*sin(6.2831853*u_beat)/6.2831853);
  float ph = fract(u_beat/8.0), k = mod(floor(u_beat/8.0), 2.0);
  float sw = smoothstep(0.0, 0.25, ph);
  float lx = k < 0.5 ? mix(1.0, -1.0, sw) : mix(-1.0, 1.0, sw);
  p *= rot((k < 0.5 ? 0.04 : -0.04)*sin(3.14159*clamp(ph*4.0, 0.0, 1.0)));
  vec3 ro = vec3(lx, 1.0, zc);
  vec3 rd = normalize(vec3(p.x, p.y + 0.05, 0.9));
  vec2 o = ro.xy - vec2(0.0, 0.4);
  float a = dot(rd.xy, rd.xy), b = dot(o, rd.xy), cc = dot(o, o) - 3.3*3.3;
  float tc = (-b + sqrt(max(b*b - a*cc, 0.0)))/max(a, 1e-5);
  float tf = rd.y < 0.0 ? -ro.y/rd.y : 1e9;
  float t = min(tc, tf);
  vec3 h = ro + rd*t;
  float cell = floor(h.z/D), fz = fract(h.z/D);
  float sharp = mix(30.0, 6.0, u_energy);
  float ring = exp(-abs(fz - 0.5)*sharp);
  float lev = spec(fract(cell*0.11 + 0.05));
  vec3 lc = hsv(u_hue + 0.12*mod(cell, 2.0), 0.7 - 0.1*u_minor, 1.0);
  vec3 c;
  if (tc < tf){
    float ang = atan(h.y - 0.4, h.x);
    float da = abs(ang - 1.5708);
    vec2 tile = abs(fract(vec2(h.z*0.5, ang*3.0)) - 0.5);
    c = hsv(u_hue + 0.05, 0.4, 0.04 + 0.02*step(0.46, max(tile.x, tile.y)));
    c += lc*exp(-da*18.0)*ring*(0.8 + 1.5*lev);
    c += hsv(u_hue + 0.5, 0.7, 1.0)*exp(-abs(da - 1.15)*50.0)*(0.25 + 0.6*u_mid);
    c += lc*ring*0.18*(0.3 + lev);
  } else {
    float w = 0.04 + 0.003*t;
    float lines = smoothstep(w, 0.0, abs(h.x))*step(fract(h.z*0.5), 0.5) + smoothstep(w, 0.0, abs(abs(h.x) - 2.6));
    c = hsv(u_hue + 0.05, 0.2, 0.025) + vec3(0.8)*lines*0.3;
    c += lc*ring*exp(-abs(h.x)*0.8)*0.45*(0.4 + lev);
  }
  c *= exp(-t*0.045);
  c += hsv(u_hue + 0.1, 0.3, 1.0)*exp(-length(p - vec2(0.0, -0.02))*9.0)*(0.3 + 0.4*u_level);
  c += hsv(u_hue + 0.1, 0.3, 1.0)*0.12*u_bar;
  return c;
}` },

{ name: 'Coastal road', soft: true, energy: 0.3, code: `
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(2.5 + 3.0*u_energy);
  float k = 0.012*sin(u_time*0.11) + 0.006*sin(u_time*0.23 + 1.0);
  p *= rot(-k*8.0);
  float H = 0.05;
  vec3 ro = vec3(-1.0, 1.1, T);
  vec3 rd = normalize(vec3(p.x, p.y + H, 1.0));
  float y = p.y + H;
  vec2 sunp = vec2(0.38, 0.06);
  float sd = length(p - sunp);
  vec3 c = mix(hsv(u_hue + 0.45, 0.75, 0.85), hsv(u_hue + 0.02*u_minor, 0.65, 0.12), smoothstep(-0.02, 0.45, y));
  c += hsv(u_hue + 0.47, 0.5, 1.0)*(smoothstep(0.06, 0.055, sd)*1.2 + exp(-sd*5.0)*0.35)*(0.9 + 0.2*u_level);
  if (rd.y < 0.0){
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float dz = g.z - T;
    float u = g.x - k*dz*dz;
    if (u < 4.6){
      float w = 0.04 + 0.002*tg;
      vec3 base = abs(u) < 2.3 ? hsv(u_hue + 0.4, 0.2, 0.09) : hsv(u_hue + 0.3, 0.4, 0.05 + 0.03*noise(g.xz*2.0));
      float lines = smoothstep(w, 0.0, abs(u))*step(fract(g.z*0.3), 0.5) + smoothstep(w, 0.0, abs(abs(u) - 2.2));
      base += hsv(u_hue + 0.45, 0.3, 0.9)*lines*0.5;
      base += hsv(u_hue + 0.47, 0.6, 1.0)*exp(-abs(u - 4.3)*25.0)*0.6;
      base *= 0.6 + 0.6*exp(-abs(p.x - sunp.x)*2.0);
      c = mix(c, base, exp(-tg*0.02));
    } else {
      float ts = -(ro.y + 6.0)/rd.y;
      vec3 s = ro + rd*ts;
      float glit = pow(noise(s.xz*vec2(2.0, 0.6) + vec2(0.0, u_time*0.5)), 6.0)*exp(-abs(p.x - sunp.x)*6.0)*3.0;
      vec3 sea = hsv(u_hue, 0.7, 0.12);
      c = mix(sea + hsv(u_hue + 0.47, 0.5, 1.0)*glit*(0.6 + 0.5*u_mid), c, pow(1.0 + rd.y, 30.0));
    }
  }
  vec3 sil = hsv(u_hue, 0.6, 0.02);
  for (int i = 0; i < 7; i++){
    float fi = float(6 - i);
    float zk = (floor(T/9.0) + 1.0 + fi)*9.0;
    float dz = zk - T;
    if (dz < 0.5) continue;
    float X = k*dz*dz - 3.9 - ro.x;
    vec2 base = vec2(X, -ro.y)/dz - vec2(0.0, H);
    float lean = 0.5*(hash(vec2(zk, 1.0)) - 0.5);
    vec2 top = vec2(X + lean, 4.5 - ro.y)/dz - vec2(0.0, H);
    vec2 pa = p - base, ba = top - base;
    float hh = clamp(dot(pa, ba)/dot(ba, ba), 0.0, 1.0);
    float trunk = step(length(pa - ba*hh), 0.07/dz*(1.0 - 0.4*hh));
    vec2 q = p - top;
    float r = length(q), ang = atan(q.y, q.x);
    float fr = step(r, 1.3/dz*(0.35 + 0.65*pow(abs(sin(ang*3.5 + zk)), 0.6)))*step(-0.6, sin(ang));
    if (trunk + fr > 0.0) c = sil;
  }
  return c;
}` },

{ name: 'Synth highway', soft: false, energy: 0.8, code: `
vec2 shPrj(vec3 L, vec3 ro){ return (L.xy - ro.xy)/max(L.z - ro.z, 0.01) - vec2(0.0, 0.06); }
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(3.0 + 7.0*u_energy);
  float zc = T + 2.0*sin(6.2831853*u_beat)/6.2831853;
  float k = 0.01*sin(u_time*0.15 + u_seed*6.0);
  p *= rot(-k*6.0);
  vec3 ro = vec3(-1.0, 0.9, zc);
  vec3 rd = normalize(vec3(p.x, p.y + 0.06, 1.0));
  float y = p.y + 0.06;
  vec3 c = mix(hsv(u_hue + 0.9, 0.7, 0.35), hsv(u_hue + 0.7 + 0.03*u_minor, 0.8, 0.04), smoothstep(0.0, 0.45, y));
  vec2 sq = p - vec2(0.0, 0.12);
  float sr = length(sq);
  float stripes = step(0.0, sq.y) + step(0.35 + 0.5*clamp(-sq.y*5.0, 0.0, 1.0), fract(sq.y*28.0 - u_time*0.3));
  vec3 sunc = mix(hsv(u_hue + 0.92, 0.85, 1.0), hsv(u_hue + 0.12, 0.8, 1.0), smoothstep(-0.2, 0.2, sq.y));
  c = mix(c, sunc*(0.9 + 0.3*u_pulse), smoothstep(0.215, 0.205, sr)*min(stripes, 1.0));
  c += sunc*exp(-sr*4.0)*0.15;
  float mh = 0.03 + 0.1*noise(vec2(p.x*3.0 + 2.0, 0.0)) + 0.04*noise(vec2(p.x*9.0, 1.0));
  if (y > 0.0 && y < mh) c = hsv(u_hue + 0.75, 0.7, 0.05) + hsv(u_hue + 0.5, 0.7, 1.0)*exp(-(mh - y)*90.0)*0.8;
  if (rd.y < 0.0){
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float dz = g.z - zc;
    float u = g.x - k*dz*dz;
    float w = 0.04 + 0.003*tg;
    vec3 base = hsv(u_hue + 0.75, 0.8, 0.03);
    if (abs(u) < 2.6){
      float lines = smoothstep(w, 0.0, abs(u))*step(fract(g.z*0.25), 0.5);
      float edge = smoothstep(w*2.0, 0.0, abs(abs(u) - 2.5));
      base = hsv(u_hue + 0.75, 0.5, 0.02) + hsv(u_hue + 0.12, 0.7, 1.0)*lines*0.7 + hsv(u_hue + 0.5, 0.8, 1.0)*edge*(0.6 + 0.8*u_bass);
    } else {
      vec2 gl = abs(fract(vec2(u*0.5, g.z*0.5)) - 0.5);
      float grid = smoothstep(w*1.5, 0.0, 0.5 - max(gl.x, gl.y));
      base += hsv(u_hue + 0.9, 0.8, 1.0)*grid*(0.35 + 0.6*u_bass);
    }
    c = mix(c, base, exp(-tg*0.03));
  }
  for (int i = 0; i < 8; i++){
    float fi = float(7 - i);
    float zk = (floor(zc/5.0) + 1.0 + fi)*5.0;
    float dz = zk - zc;
    if (dz < 0.5) continue;
    float lev = spec(fract(zk*0.037 + 0.05));
    float ph = 0.6 + 2.2*lev;
    for (int j = 0; j < 2; j++){
      float s = j == 0 ? -1.0 : 1.0;
      float X = k*dz*dz + s*3.4;
      vec2 a = shPrj(vec3(X, 0.0, zk), ro), b = shPrj(vec3(X, ph, zk), ro);
      float wd = 0.05/dz;
      if (abs(p.x - a.x) < wd && p.y > a.y && p.y < b.y) c = hsv(u_hue + 0.75, 0.6, 0.04) + hsv(u_hue + 0.5, 0.8, 1.0)*0.3*(p.y - a.y)/(b.y - a.y + 1e-4);
      float d = length(p - b), r = 0.12/dz;
      c += hsv(u_hue + 0.5 + 0.1*lev, 0.75, 1.0)*(smoothstep(r, 0.0, d)*1.5 + 0.35*r*r/(d*d + r*r))*(0.5 + lev + 0.5*u_pulse);
    }
  }
  c += hsv(u_hue + 0.9, 0.5, 1.0)*0.1*u_bar;
  return c;
}` },

{ name: 'Mountain pass', soft: false, energy: 0.7, code: `
float mhX(float z){ return 6.0*sin(z*0.09) + 2.5*sin(z*0.23 + 1.0); }
float mhMap(vec3 q){
  float u = q.x - mhX(q.z);
  vec2 g = vec2(q.y, u - 4.0);
  float ground = length(max(g, 0.0)) + min(max(g.x, g.y), 0.0);
  float wall = (u + 4.4 - 0.8*noise(q.yz*vec2(0.9, 0.6)) - 0.3*noise(q.yz*3.0) + 0.15*q.y)*0.6;
  float rail = length(vec2(u - 3.85, q.y - 0.45)) - 0.05;
  return min(min(ground*0.8, wall), rail);
}
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(1.5 + 3.5*u_energy);
  float z = T + 0.8*sin(6.2831853*u_beat)/6.2831853;
  float x0 = mhX(z);
  vec3 ro = vec3(x0 - 1.1, 1.0, z);
  float dx = mhX(z + 3.0) - x0;
  float curv = mhX(z + 3.0) - 2.0*x0 + mhX(z - 3.0);
  vec3 fw = normalize(vec3(dx, -0.12, 3.0));
  vec3 rt = normalize(cross(vec3(0.0, 1.0, 0.0), fw));
  vec3 up = cross(fw, rt);
  vec2 pp = p*rot(-curv*0.15);
  vec3 rd = normalize(pp.x*rt + pp.y*up + fw);
  float t = 0.0, hit = 0.0;
  for (int i = 0; i < 60; i++){
    float d = mhMap(ro + rd*t);
    if (d < 0.002*t + 0.001){ hit = 1.0; break; }
    t += d;
    if (t > 45.0) break;
  }
  float y = rd.y;
  vec3 sky = mix(hsv(u_hue + 0.45, 0.6, 0.55), hsv(u_hue + 0.02*u_minor, 0.65, 0.08), smoothstep(-0.05, 0.35, y));
  vec3 c = sky;
  if (hit < 0.5 && y < 0.0){
    float tv = -(ro.y + 30.0)/y;
    vec3 v = ro + rd*tv;
    float lights = step(0.93, hash(floor(v.xz*0.5)))*(0.5 + 0.5*sin(u_time*3.0 + v.x));
    c = mix(hsv(u_hue, 0.5, 0.06) + hsv(u_hue + 0.1, 0.5, 1.0)*lights*0.6, sky, 1.0 - exp(-tv*0.008));
  }
  if (hit > 0.5){
    vec3 q = ro + rd*t;
    vec2 e = vec2(0.003, -0.003);
    vec3 n = normalize(e.xyy*mhMap(q + e.xyy) + e.yyx*mhMap(q + e.yyx) + e.yxy*mhMap(q + e.yxy) + e.xxx*mhMap(q + e.xxx));
    float u = q.x - mhX(q.z);
    float dif = clamp(dot(n, normalize(vec3(0.6, 0.5, 0.3))), 0.0, 1.0);
    float head = smoothstep(0.93, 0.99, dot(normalize(q - ro), fw))*smoothstep(1.5, 4.0, t)/(1.0 + 0.04*t*t);
    vec3 m;
    if (q.y < 0.01 && u > -3.2 && u < 4.0){
      float w = 0.05 + 0.003*t;
      float lines = smoothstep(w, 0.0, abs(u))*step(fract(q.z*0.3), 0.5) + smoothstep(w, 0.0, abs(u - 3.6)) + smoothstep(w, 0.0, abs(u + 2.9));
      m = hsv(u_hue + 0.05, 0.15, 0.05) + vec3(0.9, 0.85, 0.6)*lines*0.9;
    } else if (abs(u - 3.85) < 0.12 && q.y > 0.3){
      m = hsv(u_hue + 0.5, 0.2, 0.3) + hsv(u_hue + 0.5, 0.6, 1.0)*pow(1.0 - abs(dot(n, rd)), 3.0)*0.8;
    } else {
      m = hsv(u_hue + 0.08, 0.35, 0.12)*(0.5 + 0.5*noise(q.yz*4.0));
    }
    c = m*(0.25 + 0.9*dif) + m*head*2.5 + vec3(1.0, 0.95, 0.8)*head*0.06*(0.8 + 0.4*u_pulse);
    c = mix(sky, c, exp(-t*0.035));
  }
  c += hsv(u_hue + 0.1, 0.3, 1.0)*0.08*u_bar;
  return c;
}` },

{ name: 'Rain drive', soft: false, energy: 0.55, code: `
vec3 rnBokeh(vec2 p){
  vec3 c = hsv(u_hue + 0.04, 0.6, 0.05 + 0.1*smoothstep(0.3, -0.3, p.y));
  for (int i = 0; i < 3; i++){
    float fi = float(i);
    float sc = 4.0 + fi*3.0;
    vec2 q = p*sc + vec2(u_time*u_speed*0.15*(1.0 + fi), fi*3.7);
    vec2 id = floor(q), f = fract(q) - 0.5;
    float h = hash(id + fi*11.0);
    vec2 o = vec2(hash(id + 3.1), hash(id + 7.7)) - 0.5;
    float r = 0.1 + 0.12*hash(id + 5.0);
    float d = length(f - o*0.6);
    float disc = smoothstep(r, r - 0.04, d)*(0.6 + 0.4*smoothstep(r - 0.1, r, d));
    float kind = hash(id + 9.0);
    vec3 col = kind < 0.35 ? hsv(0.99, 0.8, 1.0) : (kind < 0.7 ? hsv(u_hue + 0.1, 0.3, 1.0) : hsv(u_hue + 0.5*step(0.85, kind), 0.7, 1.0));
    c += col*disc*step(0.5, h)*(0.6 + 0.6*spec(kind*0.6) + 0.3*u_pulse)*(0.6 + 0.2*fi);
  }
  return c;
}
vec3 scene(vec2 p, vec2 uv){
  float ang = 0.2 + 2.74*(0.5 - 0.5*cos(6.2831853*u_beat*0.25));
  vec2 piv = vec2(-0.15, -0.55);
  vec2 rp = p - piv;
  float pa = atan(rp.y, rp.x);
  float clear = smoothstep(0.0, 0.9, abs(pa - ang));
  vec2 g = p*vec2(26.0, 18.0);
  vec2 id = floor(g), f = fract(g) - 0.5;
  float h = hash(id);
  vec2 off = vec2(0.0);
  float drop = 0.0;
  if (h > 0.55){
    vec2 o = vec2(hash(id + 1.3), hash(id + 2.9)) - 0.5;
    vec2 dv = f - o*0.5;
    float r = 0.15 + 0.2*hash(id + 4.0);
    drop = smoothstep(r, r*0.7, length(dv*vec2(1.0, 0.8)))*clear;
    off = -dv*0.12*drop;
  }
  float col = floor(p.x*40.0);
  float hc = hash(vec2(col, 7.0));
  float run = fract(p.y*1.5 + u_time*(0.3 + 0.5*hc) + hc*10.0);
  float streak = step(0.75, hc)*smoothstep(0.03, 0.0, abs(fract(p.x*40.0) - 0.5) - 0.05)*smoothstep(0.0, 0.1, run)*smoothstep(0.35, 0.1, run)*clear;
  vec3 c = rnBokeh(p + off + vec2(0.0, streak*0.02));
  c = c*(1.0 - 0.3*drop) + rnBokeh(p + off*3.0)*0.6*drop + vec3(0.6, 0.7, 0.8)*streak*0.1;
  vec2 bd = vec2(cos(ang), sin(ang));
  float along = clamp(dot(rp, bd), 0.0, 1.15);
  float blade = smoothstep(0.012, 0.004, length(rp - bd*along))*step(0.12, along);
  c = mix(c, vec3(0.005), blade);
  float dash = p.y + 0.36 - 0.04*cos(p.x*2.5);
  if (dash < 0.0){
    c = hsv(u_hue + 0.04, 0.4, 0.015);
    for (int j = 0; j < 2; j++){
      float s = j == 0 ? -1.0 : 1.0;
      vec2 gq = p - vec2(s*0.32 - 0.1, -0.47);
      float gr = length(gq), ga = atan(gq.x, gq.y);
      float val = j == 0 ? u_level : u_bass;
      float needle = (val*2.0 - 1.0)*2.0;
      float ringv = smoothstep(0.006, 0.0, abs(gr - 0.08))*step(abs(ga), 2.2);
      c += hsv(u_hue + 0.5*float(j), 0.7, 1.0)*(ringv*0.15 + ringv*step(ga, needle)*0.9);
      vec2 nd = vec2(sin(needle), cos(needle));
      c += hsv(u_hue + 0.08, 0.5, 1.0)*smoothstep(0.004, 0.0, length(gq - nd*clamp(dot(gq, nd), 0.0, 0.075)));
    }
    float bx = (p.x - 0.13)*12.0;
    if (abs(bx) < 1.5 && p.y < -0.42 && p.y > -0.5){
      float bi = floor((bx + 1.5)*5.0);
      float lv = spec(bi/15.0*0.7);
      c += hsv(u_hue + bi*0.02, 0.8, 1.0)*step(p.y, -0.5 + 0.08*lv)*step(0.15, fract((bx + 1.5)*5.0))*0.7;
    }
  }
  float pillar = smoothstep(0.0, 0.02, abs(p.x) - 0.82 + 0.25*p.y);
  return mix(c, vec3(0.008), pillar);
}` },

{ name: 'Forest rally', soft: false, energy: 0.75, code: `
vec2 frPrj(vec3 L, vec3 ro){ return (L.xy - ro.xy)/max(L.z - ro.z, 0.01) - vec2(0.0, 0.1); }
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(3.0 + 6.0*u_energy);
  float zc = T + 1.2*sin(6.2831853*u_beat)/6.2831853;
  float k = 0.015*sin(u_time*0.2) + 0.008*sin(u_time*0.47);
  p += vec2(sin(u_time*41.0), cos(u_time*37.0))*0.004*(0.3 + u_bass);
  p *= rot(-k*5.0);
  vec3 ro = vec3(0.0, 0.8, zc);
  vec3 rd = normalize(vec3(p.x, p.y + 0.1, 1.0));
  vec2 sunp = vec2(0.25 + 0.1*sin(u_time*0.05), 0.25);
  vec3 haze = hsv(u_hue + 0.08, 0.3, 0.35);
  vec3 c = mix(hsv(u_hue + 0.12, 0.35, 0.7), hsv(u_hue + 0.05, 0.4, 0.4), smoothstep(0.0, 0.5, p.y));
  if (rd.y < 0.0){
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float dz = g.z - zc;
    float u = g.x - k*dz*dz;
    float rough = noise(g.xz*vec2(6.0, 3.0));
    vec3 road = hsv(u_hue + 0.1, 0.4, 0.13 + 0.08*rough);
    vec3 floorc = hsv(u_hue + 0.25, 0.5, 0.05 + 0.05*noise(g.xz*1.5));
    float rut = 0.06*smoothstep(0.15, 0.0, abs(abs(u) - 0.7));
    c = mix(road - rut, floorc, smoothstep(1.7, 2.2, abs(u)));
    c = mix(c, haze, 1.0 - exp(-tg*0.06));
  }
  for (int i = 0; i < 10; i++){
    float fi = float(9 - i);
    float zk = (floor(zc/2.0) + 1.0 + fi)*2.0;
    float dz = zk - zc;
    if (dz < 0.4) continue;
    for (int j = 0; j < 2; j++){
      float s = j == 0 ? -1.0 : 1.0;
      float X = k*dz*dz + s*(2.6 + 3.0*hash(vec2(zk, s)));
      vec2 a = frPrj(vec3(X, 0.0, zk), ro);
      float wd = (0.18 + 0.1*hash(vec2(s, zk)))/dz;
      if (abs(p.x - a.x) < wd && p.y > a.y){
        float shade = 0.5 + 0.5*(p.x - a.x)/wd*sign(sunp.x - a.x);
        c = mix(hsv(u_hue + 0.08, 0.5, 0.03 + 0.06*shade), haze, 1.0 - exp(-dz*0.06));
      }
    }
  }
  float can = smoothstep(0.5, 0.6, fbm(p*vec2(5.0, 4.0) + vec2(zc*0.05, 0.0)) + (p.y - 0.15)*1.2);
  c = mix(c, hsv(u_hue + 0.28, 0.6, 0.03), can);
  vec2 sq = p - sunp;
  float sa = atan(sq.y, sq.x);
  float shafts = pow(noise(vec2(sa*9.0, u_time*0.2)), 3.0)*exp(-length(sq)*1.5)*(1.0 - can*0.7);
  c += hsv(u_hue + 0.12, 0.35, 1.0)*(shafts*0.8 + exp(-length(sq)*8.0)*0.6*(1.0 - can))*(0.7 + 0.4*u_mid);
  float dust = fbm(vec2(p.x*3.0, p.y*3.0 - u_time*1.5))*smoothstep(0.0, -0.45, p.y);
  c += hsv(u_hue + 0.1, 0.3, 0.6)*dust*(0.1 + 0.8*u_bass);
  c += hsv(u_hue + 0.12, 0.3, 1.0)*0.1*u_bar;
  return c;
}` },

{ name: 'Moto lean', soft: false, energy: 0.7, code: `
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(3.0 + 6.0*u_energy);
  float zc = T + 1.5*sin(6.2831853*u_beat)/6.2831853;
  float lean = 0.42*sin(3.14159265*u_beat/8.0);
  float k = -lean*0.035;
  vec2 hp = p;
  p *= rot(lean);
  vec3 ro = vec3(-0.9, 1.0, zc);
  vec3 rd = normalize(vec3(p.x, p.y, 1.0));
  float y = p.y;
  vec3 c = mix(hsv(u_hue + 0.42, 0.6, 0.6), hsv(u_hue + 0.02*u_minor, 0.6, 0.12), smoothstep(-0.02, 0.4, y));
  float hill = 0.04 + 0.05*noise(vec2(p.x*2.5 + 7.0, 0.0)) + 0.02*noise(vec2(p.x*8.0, 3.0));
  if (y > 0.0 && y < hill) c = hsv(u_hue + 0.3, 0.4, 0.06);
  if (rd.y < 0.0){
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float dz = g.z - zc;
    float u = g.x - k*dz*dz;
    float w = 0.04 + 0.003*tg;
    vec3 base = abs(u) < 2.0 ? hsv(u_hue + 0.05, 0.15, 0.1) : hsv(u_hue + 0.28, 0.45, 0.08 + 0.04*noise(g.xz));
    float lines = smoothstep(w, 0.0, abs(u))*step(fract(g.z*0.3), 0.5) + smoothstep(w, 0.0, abs(abs(u) - 1.9));
    base += vec3(0.9, 0.9, 0.8)*lines*0.45;
    c = mix(c, base, exp(-tg*0.03));
  }
  for (int i = 0; i < 8; i++){
    float fi = float(7 - i);
    float zk = (floor(zc/4.0) + 1.0 + fi)*4.0;
    float dz = zk - zc;
    if (dz < 0.4) continue;
    for (int j = 0; j < 2; j++){
      float s = j == 0 ? -1.0 : 1.0;
      float X = k*dz*dz + s*2.4 - ro.x;
      vec2 a = vec2(X, -ro.y)/dz, b = vec2(X, 0.8 - ro.y)/dz;
      if (abs(p.x - a.x) < 0.04/dz && p.y > a.y && p.y < b.y){
        c = hsv(u_hue, 0.2, 0.15);
        if (p.y > b.y - (b.y - a.y)*0.15) c = hsv(s > 0.0 ? u_hue + 0.08 : 0.99, 0.8, 1.0)*(0.6 + 0.8*u_pulse);
      }
    }
  }
  float bar = smoothstep(0.012, 0.0, abs(hp.y + 0.4 - 0.12*hp.x*hp.x) - 0.018)*step(0.15, abs(hp.x));
  vec2 gq = hp - vec2(0.0, -0.5);
  float gr = length(gq);
  if (gr < 0.2){
    float ga = atan(gq.x, gq.y);
    float needle = (u_energy*0.6 + u_level*0.6)*3.0 - 1.8;
    c = hsv(u_hue + 0.04, 0.4, 0.02);
    float ringv = smoothstep(0.006, 0.0, abs(gr - 0.14))*step(abs(ga), 2.2);
    c += hsv(u_hue + 0.5, 0.7, 1.0)*ringv*(0.25 + 0.75*step(ga, needle));
    vec2 nd = vec2(sin(needle), cos(needle));
    c += hsv(u_hue + 0.08, 0.6, 1.0)*smoothstep(0.005, 0.0, length(gq - nd*clamp(dot(gq, nd), 0.0, 0.13)));
    c += hsv(u_hue + 0.5, 0.6, 1.0)*0.25*u_bar*smoothstep(0.2, 0.0, gr);
  }
  c = mix(c, vec3(0.01), bar);
  float mir = step(length((hp - vec2(0.62, -0.25))*vec2(1.0, 1.6)), 0.08) + step(length((hp - vec2(-0.62, -0.25))*vec2(1.0, 1.6)), 0.08);
  return mix(c, hsv(u_hue + 0.04, 0.3, 0.05), min(mir, 1.0));
}` },

{ name: 'Lane split', soft: false, energy: 0.85, code: `
vec2 lsPrj(vec3 L, vec3 ro){ return (L.xy - ro.xy)/max(L.z - ro.z, 0.01) - vec2(0.0, 0.08); }
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(2.0 + 4.0*u_energy);
  float zc = T*3.0 + sin(6.2831853*u_beat)/6.2831853;
  float weave = 0.15*sin(3.14159265*u_beat*0.5);
  p *= rot(-weave*0.4);
  vec3 ro = vec3(weave, 1.05, zc);
  vec3 rd = normalize(vec3(p.x, p.y + 0.08, 1.0));
  float y = p.y + 0.08;
  vec3 c = hsv(u_hue + 0.04, 0.7, 0.02 + 0.15*exp(-max(y, 0.0)*5.0));
  float ground = 0.0;
  if (y > 0.0){
    float bi = floor(p.x*14.0 + 50.0);
    float bh = (0.08 + 0.35*hash(vec2(bi, 4.0)))*smoothstep(0.15, 0.6, abs(p.x));
    if (y < bh){
      vec2 wq = vec2(p.x*120.0, y*90.0);
      c = hsv(u_hue, 0.5, 0.03) + hsv(u_hue + 0.1*hash(floor(wq)), 0.4, 0.7)*step(0.7, hash(floor(wq)))*step(0.3, fract(wq.x))*0.5;
    }
  } else {
    ground = 1.0;
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float w = 0.04 + 0.003*tg;
    float ax = abs(g.x);
    float lines = (smoothstep(w, 0.0, ax) + smoothstep(w, 0.0, abs(ax - 3.5)))*step(fract(g.z*0.25), 0.5) + smoothstep(w, 0.0, abs(ax - 5.3));
    c = hsv(u_hue + 0.05, 0.25, 0.025) + vec3(0.8)*lines*0.35*exp(-tg*0.03);
  }
  vec3 lampc = hsv(u_hue + 0.1, 0.5, 1.0);
  for (int i = 0; i < 5; i++){
    float zk = (floor(zc/10.0) + 1.0 + float(i))*10.0;
    float dz = zk - zc;
    float r = 0.3/dz;
    for (int j = 0; j < 2; j++){
      float s = j == 0 ? -1.0 : 1.0;
      float d = length(p - lsPrj(vec3(s*6.0, 5.5, zk), ro));
      c += lampc*(smoothstep(r, 0.0, d) + 0.3*r*r/(d*d + r*r))*(0.6 + 0.4*u_level);
    }
  }
  vec3 tail = hsv(0.99, 0.85, 1.0);
  for (int i = 0; i < 6; i++){
    float fi = float(5 - i);
    float n = floor((zc - T*2.0)/7.0) + 1.0 + fi;
    float zk = n*7.0 + T*2.0;
    float dz = zk - zc;
    if (dz < 0.6) continue;
    for (int j = 0; j < 2; j++){
      float s = j == 0 ? -1.0 : 1.0;
      float hh = hash(vec2(n, s));
      if (hh < 0.2) continue;
      float lane = s*(1.75 + 0.2*(hash(vec2(s, n)) - 0.5));
      float ch = 1.2 + 0.4*hh;
      vec2 a = lsPrj(vec3(lane - 0.9, 0.0, zk), ro), b = lsPrj(vec3(lane + 0.9, ch, zk), ro);
      if (p.x > a.x && p.x < b.x && p.y > a.y && p.y < b.y){
        float vy = (p.y - a.y)/(b.y - a.y), vx = (p.x - a.x)/(b.x - a.x);
        c = hsv(u_hue + 0.6*hh, 0.4, 0.03 + 0.03*hh);
        if (vy > 0.6 && vy < 0.92 && abs(vx - 0.5) < 0.38) c = hsv(u_hue + 0.05, 0.3, 0.07);
        c += tail*step(abs(vy - 0.45), 0.05)*step(0.36, abs(vx - 0.5))*(1.2 + u_pulse);
      }
      for (int m = 0; m < 2; m++){
        float sm = m == 0 ? -1.0 : 1.0;
        vec2 sp = lsPrj(vec3(lane + sm*0.75, 0.45*ch, zk), ro);
        float r = 0.15/dz, d = length((p - sp)*vec2(0.5, 1.0));
        c += tail*0.4*r*r/(d*d + r*r)*(0.6 + 0.8*u_pulse);
        vec2 sq = lsPrj(vec3(lane + sm*0.75, -0.45*ch, zk), ro);
        c += tail*ground*0.15*r/(length((p - sq)*vec2(1.0, 0.15)) + r);
      }
    }
  }
  float a = atan(p.y, p.x), rr = length(p);
  float id = floor(a*60.0);
  float st = step(0.88, hash(vec2(id, 3.0)))*pow(fract(rr*2.0 - u_time*4.0*u_speed + hash(vec2(id, 1.0))), 8.0)*smoothstep(0.3, 0.75, rr);
  c += hsv(u_hue + 0.5, 0.3, 1.0)*st*(0.15 + 0.9*u_high);
  c += lampc*0.08*u_bar;
  return c;
}` },

{ name: 'Track day', soft: false, energy: 0.9, code: `
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(5.0 + 8.0*u_energy);
  float zc = T + 2.0*sin(6.2831853*u_beat)/6.2831853;
  float sl = sin(3.14159265*u_beat/8.0);
  float lean = 0.55*sign(sl)*pow(abs(sl), 0.6);
  float k = -lean*0.05;
  vec2 hp = p;
  p *= rot(lean);
  vec3 ro = vec3(0.0, 0.9 - 0.25*abs(lean), zc);
  vec3 rd = normalize(vec3(p.x, p.y + 0.05, 0.9));
  float y = p.y + 0.05;
  vec3 c = mix(hsv(u_hue + 0.02, 0.35, 0.75), hsv(u_hue + 0.03*u_minor, 0.65, 0.3), smoothstep(0.0, 0.5, y));
  float gs = 0.05 + 0.03*step(0.5, fract(p.x*3.0));
  if (y > 0.0 && y < gs && abs(p.x) < 1.2){
    vec2 cq = floor(vec2(p.x*200.0, y*200.0));
    c = hsv(u_hue + 0.05, 0.3, 0.08) + hsv(hash(cq), 0.6, 0.7)*step(0.6, hash(cq + floor(u_time*8.0)*u_high))*0.25;
  }
  if (rd.y < 0.0){
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float dz = g.z - zc;
    float u = g.x - k*dz*dz;
    float au = abs(u);
    float wb = 0.05 + 0.4*u_bass*exp(-tg*0.15);
    float tri = abs(fract(g.z*0.8) - 0.5)*2.0;
    float stripe = smoothstep(0.5 - wb, 0.5 + wb, tri);
    vec3 asph = hsv(u_hue + 0.05, 0.1, 0.12 + 0.03*noise(g.xz*3.0));
    vec3 grass = hsv(u_hue + 0.3, 0.5, 0.15 + 0.05*noise(g.xz*2.0));
    vec3 m = au < 5.0 ? asph : (au < 5.9 ? mix(vec3(0.85), hsv(u_hue + 0.5, 0.85, 0.85), stripe) : grass);
    float w = 0.04 + 0.003*tg;
    m += vec3(0.8)*smoothstep(w, 0.0, abs(au - 4.9))*0.6;
    c = mix(c, m, exp(-tg*0.02));
  }
  float a = atan(hp.y, hp.x), rr = length(hp);
  float id = floor(a*50.0);
  float st = step(0.8, hash(vec2(id, 5.0)))*pow(fract(rr*1.5 - u_time*5.0*u_speed + hash(vec2(id, 2.0))), 6.0)*smoothstep(0.25, 0.7, rr);
  c = mix(c, c*0.6 + vec3(0.4), st*(0.15 + 0.6*u_bass));
  float scr = length((hp - vec2(0.0, -0.62))*vec2(0.9, 1.6));
  if (scr < 0.3){
    c = hsv(u_hue + 0.04, 0.4, 0.02);
    float leds = step(abs(hp.y + 0.4), 0.012)*step(abs(hp.x), 0.16)*step(0.3, fract(hp.x*40.0));
    float lit = step((hp.x + 0.16)/0.32, u_level*1.2);
    c += hsv(u_hue + 0.3*(hp.x + 0.16)/0.32, 0.8, 1.0)*leds*(0.15 + 0.85*lit);
    c += hsv(u_hue + 0.5, 0.8, 1.0)*step(length(hp - vec2(0.0, -0.36)), 0.012)*u_bar*2.0;
  }
  return c;
}` },

{ name: 'Dawn ride', soft: true, energy: 0.35, code: `
vec3 scene(vec2 p, vec2 uv){
  float T = u_time*u_speed*(2.0 + 3.0*u_energy);
  float lean = 0.3*sin(6.2831853*u_beat/16.0);
  float k = -lean*0.03;
  vec2 hp = p;
  p *= rot(lean);
  vec3 ro = vec3(-0.8, 1.0, T);
  float y = p.y + 0.04;
  p.x += 0.003*sin(y*300.0 + u_time*6.0)*exp(-abs(y)*30.0);
  vec3 rd = normalize(vec3(p.x, y, 1.0));
  vec2 sunp = vec2(-0.3, 0.02);
  float sd = length(p - sunp);
  vec3 c = mix(hsv(u_hue + 0.45, 0.65, 0.8), hsv(u_hue + 0.02*u_minor, 0.55, 0.2), smoothstep(-0.02, 0.5, y));
  c += hsv(u_hue + 0.47, 0.5, 1.0)*(smoothstep(0.07, 0.065, sd)*1.1 + exp(-sd*4.0)*0.3)*(0.9 + 0.2*u_level);
  float mx = p.x*1.6 + 3.0;
  float mi = floor(mx), fx = fract(mx);
  float mesa = step(0.45, hash(vec2(mi, 2.0)))*(0.03 + 0.07*hash(vec2(mi, 5.0)))*smoothstep(0.0, 0.15, fx)*smoothstep(1.0, 0.85, fx);
  if (y > 0.0 && y < mesa) c = mix(hsv(u_hue + 0.42, 0.5, 0.12), c, 0.35);
  if (rd.y < 0.0){
    float tg = -ro.y/rd.y;
    vec3 g = ro + rd*tg;
    float dz = g.z - T;
    float u = g.x - k*dz*dz;
    float w = 0.04 + 0.003*tg;
    vec3 base = abs(u) < 1.9 ? hsv(u_hue + 0.42, 0.15, 0.1) : hsv(u_hue + 0.44, 0.45, 0.22 + 0.06*noise(g.xz*vec2(0.5, 2.0)));
    float lines = smoothstep(w, 0.0, abs(u))*step(fract(g.z*0.2), 0.45) + smoothstep(w, 0.0, abs(abs(u) - 1.8));
    base += hsv(u_hue + 0.45, 0.3, 0.9)*lines*0.5;
    base *= 0.7 + 0.5*exp(-abs(p.x - sunp.x)*2.0)*(0.8 + 0.3*u_bass);
    c = mix(c, base, exp(-tg*0.015));
  }
  float bar = smoothstep(0.012, 0.0, abs(hp.y + 0.42 - 0.1*hp.x*hp.x) - 0.016)*step(0.12, abs(hp.x));
  return mix(c, vec3(0.01), bar);
}` },

]);
})(typeof window !== 'undefined' ? window : globalThis);
