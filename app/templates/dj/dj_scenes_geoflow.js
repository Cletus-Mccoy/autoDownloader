/* Resident DJ visuals: scene pack "geoflow". Each scene is { name, soft, energy, code };
 * see dj_scenes.js for the shader header (music uniforms, helpers) every scene gets.
 *
 * Geometric, flowing scenes: morphing platonic solids, a vector field, tubes along curves,
 * tilting hexes, Islamic star straps, a quasicrystal, a rotating lattice, a 4D hypercube,
 * a harmonograph, contour metaballs, origami folds, wireframe waves, bevelled Voronoi cells,
 * a particle swarm that forms shapes on the downbeat, a geometry kaleidoscope and Truchet flow.
 *
 * Motion follows the set: GF below gives every scene
 *   gfCrisp()  0 on calm parts .. 1 on drops (set energy): lines get sharper, motion faster
 *   gfDrive()  a speed factor, slow and fluid when calm, quicker on drops
 *   gfMorph()  0..1 on the beat grid: a morph lands on bar 3 of each 4-bar block and goes back
 *              into the next block's downbeat (u_beat runs mod 16), quicker on drops.
 * All shaders written for this pack. Helper names start with "gf". */
(function (root) {
'use strict';

const GF = `
float gfCrisp(){ return smoothstep(0.45, 0.9, u_energy); }
float gfDrive(){ return u_speed*mix(0.35, 1.25, gfCrisp()); }
float gfMorph(){ float w = mix(2.0, 0.5, gfCrisp()); return smoothstep(8.0 - w, 8.0, u_beat) - smoothstep(16.0 - w, 16.0, u_beat); }
float gfSeg(vec2 p, vec2 a, vec2 b){ vec2 pa = p - a, ba = b - a; float h = clamp(dot(pa, ba)/max(dot(ba, ba), 1e-6), 0.0, 1.0); return length(pa - ba*h); }
`;

(root.DJScenePacks = root.DJScenePacks || []).push([

/* Platonic solids that morph into each other (octahedron, cube, dodecahedron, icosahedron, star),
 * faceted and lit; the morph moves on the 4-bar grid, it breathes on the beat. */
{ name: 'Platonic morph', soft: true, energy: 0.5, code: GF + `
float gfSolid(vec3 q, float i){
  vec3 a = abs(q);
  if (i < 0.5) return (a.x + a.y + a.z - 0.95)*0.57735;
  if (i < 1.5) return max(a.x, max(a.y, a.z)) - 0.58;
  if (i < 2.5){ vec3 n = normalize(vec3(0.0, 1.0, 1.618)); return max(max(dot(a, n), dot(a, n.yzx)), dot(a, n.zxy)) - 0.6; }
  if (i < 3.5){ vec3 n = normalize(vec3(0.0, 0.618, 1.618)); return max(max(max(dot(a, n), dot(a, n.yzx)), dot(a, n.zxy)), dot(a, vec3(0.57735))) - 0.62; }
  float t1 = max(max(-q.x - q.y - q.z, q.x + q.y - q.z), max(-q.x + q.y + q.z, q.x - q.y + q.z))*0.57735 - 0.3;
  float t2 = max(max(q.x + q.y + q.z, -q.x - q.y + q.z), max(q.x - q.y - q.z, -q.x + q.y - q.z))*0.57735 - 0.3;
  return min(t1, t2);
}
float gfMap(vec3 q, float k, float t){
  q.xz = rot(t*0.6)*q.xz; q.xy = rot(t*0.37)*q.xy;
  q /= 1.0 + 0.07*u_pulse;
  float i0 = mod(floor(k), 5.0), f = smoothstep(0.0, 1.0, fract(k));
  return mix(gfSolid(q, i0), gfSolid(q, mod(i0 + 1.0, 5.0)), f);
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*gfDrive()*0.5;
  float k = u_time*u_speed*0.02 + u_seed*5.0 + gfMorph();
  vec3 ro = vec3(0.0, 0.0, -3.0), rd = normalize(vec3(p, 1.5));
  float d = 0.0, hit = 0.0, near = 9.0;
  for (int i = 0; i < 48; i++){
    float s = gfMap(ro + rd*d, k, t);
    near = min(near, s);
    if (s < 0.002){ hit = 1.0; break; }
    d += s;
    if (d > 6.0) break;
  }
  float r = length(p);
  vec3 c = hsv(u_hue + 0.6 - 0.05*u_minor, 0.6, 0.02 + 0.03*(1.0 - r));
  c += hsv(u_hue + 0.1, 0.5, 1.0)*smoothstep(0.03, 0.0, abs(fract(r*5.0 - u_beat*0.25) - 0.5) - 0.45)*0.06*(0.4 + u_bass);
  if (hit > 0.5){
    vec3 pos = ro + rd*d; vec2 e = vec2(0.003, -0.003);
    vec3 n = normalize(e.xyy*gfMap(pos + e.xyy, k, t) + e.yyx*gfMap(pos + e.yyx, k, t) + e.yxy*gfMap(pos + e.yxy, k, t) + e.xxx*gfMap(pos + e.xxx, k, t));
    float facet = hash(floor(n.xy*2.5 + 3.0) + floor(n.z*2.5));
    float dif = clamp(dot(n, normalize(vec3(0.5, 0.7, -0.6))), 0.0, 1.0);
    float fres = pow(1.0 - abs(dot(n, rd)), 3.0);
    c = hsv(u_hue + 0.12*facet - 0.05*u_minor, 0.65, 0.08 + 0.7*dif)*(0.7 + 0.4*u_level);
    c += hsv(u_hue + 0.5, 0.4, 1.0)*fres*(0.35 + 0.5*u_high);
    c += pow(clamp(dot(reflect(rd, n), normalize(vec3(0.5, 0.7, -0.6))), 0.0, 1.0), 24.0)*0.6*(0.5 + gfCrisp());
  } else {
    c += hsv(u_hue + 0.08, 0.6, 1.0)*exp(-near*9.0)*0.25*(0.6 + u_pulse);
  }
  return c;
}` },

/* A flowing vector field: streamlines around drifting vortices with bright dashes running along them. */
{ name: 'Vector field', soft: true, energy: 0.35, code: GF + `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*gfDrive()*0.15;
  float psi = 0.0, phi = 0.0, dmin = 9.0;
  for (int i = 0; i < 4; i++){
    float fi = float(i);
    vec2 cen = 0.42*vec2(1.4*sin(t*(0.7 + 0.2*fi) + fi*2.1 + u_seed*6.0), cos(t*(0.5 + 0.17*fi) + fi*1.3));
    float s = mod(fi, 2.0) < 0.5 ? 1.0 : -1.0;
    vec2 d = p - cen;
    psi += s*0.5*log(dot(d, d) + 0.003);
    phi += s*atan(d.y, d.x);
    dmin = min(dmin, length(d));
  }
  float drift = 1.2*sin(t*0.4);
  psi += p.y*drift; phi += p.x*drift;
  float w = mix(0.16, 0.06, gfCrisp());
  float line = smoothstep(w, w*0.3, 0.5 - abs(fract(psi*2.2) - 0.5));
  float dash = pow(fract(phi*3.0/6.2831853 - u_time*gfDrive()*0.4), 3.0);
  float fade = smoothstep(0.02, 0.12, dmin);
  vec3 c = hsv(u_hue + 0.62 - 0.05*u_minor, 0.7, 0.025);
  c += hsv(u_hue + 0.08*sin(psi), 0.65, 1.0)*line*fade*(0.12 + dash*(0.6 + 0.6*u_mid + 0.4*u_pulse));
  c += hsv(u_hue + 0.5, 0.5, 1.0)*exp(-dmin*14.0)*0.3*(0.5 + u_bass);
  return c;
}` },

/* Two shaded tubes travelling along slowly turning 3D Lissajous loops, stripes flowing along them. */
{ name: 'Curve tubes', soft: true, energy: 0.45, code: GF + `
vec3 gfCurve(float s, float k, float t){
  float a = s*6.2831853;
  vec3 q = vec3(0.7*sin(a*2.0 + k*1.3), 0.38*sin(a*3.0 + k*2.1 + t*0.3), 0.5*cos(a*2.0 + k));
  q.xz = rot(t*0.4 + k)*q.xz;
  return q;
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*gfDrive()*0.5;
  float rad = 0.035 + 0.015*u_bass;
  float best = -9.0, nx = 0.0, sp = 0.0, tube = 0.0;
  for (int j = 0; j < 2; j++){
    float fj = float(j);
    float k = fj*1.7 + u_seed*3.0 + 0.5*gfMorph();
    vec3 a3 = gfCurve(0.0, k, t);
    vec2 a = a3.xy/(1.6 - a3.z*0.5);
    for (int i = 1; i <= 40; i++){
      float s = float(i)/40.0;
      vec3 b3 = gfCurve(s, k, t);
      vec2 b = b3.xy/(1.6 - b3.z*0.5);
      vec2 pa = p - a, ba = b - a;
      float h = clamp(dot(pa, ba)/max(dot(ba, ba), 1e-6), 0.0, 1.0);
      vec2 off = pa - ba*h;
      float d = length(off);
      if (d < rad){
        float z = mix(a3.z, b3.z, h) + sqrt(rad*rad - d*d)*4.0;
        if (z > best){ best = z; nx = sign(off.x*ba.y - off.y*ba.x)*d/rad; sp = s - h/40.0; tube = fj; }
      }
      a = b; a3 = b3;
    }
  }
  vec3 c = hsv(u_hue + 0.6, 0.6, 0.02 + 0.03*uv.y);
  if (best > -8.0){
    float nz = sqrt(max(1.0 - nx*nx, 0.0));
    float dif = 0.25 + 0.75*clamp(nz*0.8 + nx*0.4, 0.0, 1.0);
    float stripe = smoothstep(0.5, 0.42, abs(fract(sp*24.0 - u_time*gfDrive()*0.6) - 0.5));
    vec3 col = hsv(u_hue + 0.13*tube - 0.04*u_minor, 0.65, 1.0)*(0.15 + 0.6*dif)*(0.75 + 0.35*u_level);
    col *= 0.7 + 0.5*stripe*(0.5 + u_pulse);
    col += pow(nz, 30.0)*0.5*(0.5 + u_high);
    c = col*(0.6 + 0.25*best);
  }
  return c;
}` },

/* A hexagon floor whose tiles tilt, shrink and light up as ripples roll out from the centre on the beat. */
{ name: 'Hex tilt', soft: false, energy: 0.6, code: GF + `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*gfDrive();
  vec2 q = rot(t*0.05)*p*(6.0 + 2.0*u_seed);
  vec2 r = vec2(1.0, 1.7320508), h = r*0.5;
  vec2 a = mod(q, r) - h, b = mod(q - h, r) - h;
  vec2 g = dot(a, a) < dot(b, b) ? a : b;
  vec2 id = q - g;
  float wv = sin(length(id)*0.55 - u_beat*1.5707963);
  float lift = smoothstep(0.2, 1.0, wv);
  g = rot(lift*1.0471976*gfMorph() + lift*0.4*gfCrisp())*g;
  float sc = 0.78 + 0.17*wv;
  vec2 ga = abs(g)/sc;
  float hd = max(dot(ga, vec2(0.5, 0.8660254)), ga.x);
  float tile = smoothstep(0.5, 0.47, hd);
  float bevel = smoothstep(0.38, 0.5, hd)*tile;
  float light = dot(normalize(g + 1e-4), normalize(vec2(-0.6, 0.8)));
  float tri = min(min(abs(g.x), abs(dot(g, vec2(0.5, 0.8660254)))), abs(dot(g, vec2(-0.5, 0.8660254))));
  float spokes = smoothstep(0.02, 0.0, tri)*tile*(0.3 + 0.7*lift);
  float hh = hash(id);
  vec3 col = hsv(u_hue + 0.08*wv + 0.06*hh - 0.04*u_minor, 0.7, 0.1 + 0.55*lift*(0.6 + 0.5*u_bass));
  col += hsv(u_hue + 0.5, 0.35, 1.0)*bevel*(0.12 + 0.25*light)*(0.6 + u_pulse);
  col += hsv(u_hue + 0.15, 0.5, 1.0)*spokes*0.3*(0.5 + spec(hh*0.7));
  return mix(hsv(u_hue + 0.6, 0.6, 0.015), col, tile);
}` },

/* Islamic star pattern: interlaced straps of two square grids form eight-point stars that breathe and ripple. */
{ name: 'Girih stars', soft: true, energy: 0.4, code: GF + `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*gfDrive()*0.2;
  vec2 q0 = rot(t*0.15)*p*(3.0 + u_seed);
  vec2 cell = floor(q0 + 0.5), q = q0 - cell;
  float rr = 0.18 + 0.08*gfMorph() + 0.025*u_pulse + 0.02*sin(length(cell)*0.9 - u_beat*0.7853982);
  float d1 = abs(abs(q.x) - rr), d2 = abs(abs(q.y) - rr);
  float d3 = abs(abs(q.x + q.y)*0.7071068 - rr), d4 = abs(abs(q.x - q.y)*0.7071068 - rr);
  float dA = min(d1, d2), dB = min(d3, d4);
  float w = 0.03 + 0.01*u_bass;
  float over = mod(cell.x + cell.y, 2.0);
  float top = over < 0.5 ? dA : dB, under = over < 0.5 ? dB : dA;
  float region = step(abs(q.x), rr) + step(abs(q.y), rr) + step(abs(q.x + q.y)*0.7071068, rr) + step(abs(q.x - q.y)*0.7071068, rr);
  vec3 c = hsv(u_hue + 0.06*region - 0.04*u_minor, 0.7, 0.03 + 0.06*region*(0.6 + 0.6*spec(0.1 + 0.15*region)));
  float edge = mix(0.012, 0.005, gfCrisp());
  float sU = smoothstep(w + edge, w, under), sT = smoothstep(w + edge, w, top);
  vec3 strapU = hsv(u_hue + 0.1, 0.6, 0.55)*(0.7 + 0.3*u_level);
  vec3 strapT = hsv(u_hue + 0.16, 0.55, 0.8)*(0.7 + 0.3*u_level);
  c = mix(c, vec3(0.0), smoothstep(w + 0.025, w, under));
  c = mix(c, strapU*(0.6 + 0.4*smoothstep(w, 0.0, under)), sU);
  c = mix(c, vec3(0.0), smoothstep(w + 0.025, w, top)*0.9);
  c = mix(c, strapT*(0.6 + 0.4*smoothstep(w, 0.0, top)), sT);
  return c*0.8;
}` },

/* A quasicrystal tessellation from five line families (a de Bruijn pentagrid): tiles shimmer as the grids drift. */
{ name: 'Quasicrystal', soft: true, energy: 0.4, code: GF + `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*gfDrive()*0.15;
  vec2 q = p*(4.5 + 1.5*gfMorph())*(1.0 + 0.04*sin(length(p)*9.0 - u_beat*1.5707963));
  float k = 0.0, edge = 1.0, hsum = 0.0;
  for (int j = 0; j < 5; j++){
    float fj = float(j);
    float an = fj*1.2566371 + 0.05*sin(t + fj);
    float v = dot(q, vec2(cos(an), sin(an))) + 0.2 + 0.35*sin(t*0.6 + fj*1.7 + u_seed*6.0);
    float fl = floor(v), f = fract(v);
    k += fl; hsum += fl*(fj + 1.3);
    edge = min(edge, min(f, 1.0 - f));
  }
  float tone = fract(k/5.0);
  float hh = hash(vec2(k, hsum));
  float w = mix(0.07, 0.035, gfCrisp());
  float line = smoothstep(w, 0.0, edge);
  vec3 c = hsv(u_hue + 0.15*tone - 0.04*u_minor, 0.65, 0.05 + 0.3*tone*(0.6 + 0.8*spec(hh*0.8)));
  c *= 0.75 + 0.5*u_level;
  c += hsv(u_hue + 0.5, 0.35, 1.0)*line*(0.2 + 0.3*u_pulse);
  return c*smoothstep(1.3, 0.2, length(p));
}` },

/* Flying through a rotating 3D lattice of rods and glowing nodes; faster and harder-edged on drops. */
{ name: 'Lattice spin', soft: false, energy: 0.65, code: GF + `
float gfLat(vec3 q, out float node){
  vec3 c = mod(q + 1.0, 2.0) - 1.0;
  float rods = min(min(length(c.xy), length(c.yz)), length(c.zx)) - (0.05 + 0.03*u_bass);
  float nd = length(c) - (0.15 + 0.08*u_pulse);
  node = step(nd, rods);
  return min(rods, nd);
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*gfDrive();
  vec3 ro = vec3(0.3*sin(t*0.2), 0.3*cos(t*0.17), t*1.2);
  vec3 rd = normalize(vec3(p, 1.2));
  rd.xy = rot(t*0.15 + 0.6*gfMorph())*rd.xy;
  rd.xz = rot(0.3*sin(t*0.1))*rd.xz;
  float d = 0.0, node = 0.0, glow = 0.0, hit = 0.0;
  for (int i = 0; i < 44; i++){
    float s = gfLat(ro + rd*d, node);
    glow += 0.01/(0.02 + s*s*40.0);
    if (s < 0.002){ hit = 1.0; break; }
    d += s;
    if (d > 14.0) break;
  }
  float fog = exp(-d*0.18);
  vec3 c = hsv(u_hue + 0.6, 0.6, 0.02);
  if (hit > 0.5){
    vec3 col = node > 0.5 ? hsv(u_hue + 0.1, 0.5, 1.0)*(0.6 + 0.8*u_pulse) : hsv(u_hue - 0.04*u_minor, 0.7, 0.5)*(0.6 + 0.4*u_level);
    c = mix(c, col, fog);
  }
  c += hsv(u_hue + 0.5, 0.5, 1.0)*glow*0.004*(0.5 + u_high + gfCrisp());
  return c;
}` },

/* A tesseract (4D hypercube) turning through the fourth dimension, projected to glowing edges; inner and outer cube swap. */
{ name: 'Tesseract', soft: true, energy: 0.55, code: GF + `
vec4 gfV(float i){ return vec4(mod(i, 2.0), mod(floor(i/2.0), 2.0), mod(floor(i/4.0), 2.0), floor(i/8.0))*2.0 - 1.0; }
vec3 gfP(vec4 v, float a, float b, float c){
  v.xw = rot(a)*v.xw; v.yz = rot(b)*v.yz; v.zw = rot(c)*v.zw;
  float s = 1.0/(2.6 - v.w);
  vec3 q = v.xyz*s;
  q.xz = rot(0.5*b)*q.xz;
  return vec3(q.xy*1.7/(3.0 - q.z), v.w);
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*gfDrive()*0.4;
  float a = t + 1.5707963*gfMorph(), b = t*0.6 + u_seed*3.0, cc = t*0.3;
  p /= 1.0 + 0.08*u_pulse;
  vec3 c = hsv(u_hue + 0.62 - 0.05*u_minor, 0.6, 0.02 + 0.02*(1.0 - length(p)));
  float w = mix(0.006, 0.003, gfCrisp());
  vec3 dotC = hsv(u_hue + 0.1, 0.4, 1.0)*(0.5 + u_bass);
  vec3 eA = hsv(u_hue - 0.04*u_minor, 0.6, 1.0), eB = hsv(u_hue + 0.24 - 0.04*u_minor, 0.6, 1.0);
  float eg = 0.13*w*(0.7 + 0.5*u_level + 0.3*spec(0.3));
  for (int ii = 0; ii < 16; ii++){
    float i = float(ii);
    vec4 vi = gfV(i);
    vec3 A = gfP(vi, a, b, cc);
    c += dotC*0.00012/(dot(p - A.xy, p - A.xy) + 0.0002);
    for (int kk = 0; kk < 4; kk++){
      float k = float(kk);
      float pw = k < 0.5 ? 1.0 : (k < 1.5 ? 2.0 : (k < 2.5 ? 4.0 : 8.0));
      if (mod(floor(i/pw), 2.0) < 0.5){
        vec3 B = gfP(gfV(i + pw), a, b, cc);
        float d = gfSeg(p, A.xy, B.xy);
        float depth = 0.5 + 0.25*(A.z + B.z);
        c += mix(eA, eB, k/3.0)*(eg/(d + w))*(0.4 + depth);
      }
    }
  }
  return c;
}` },

/* A harmonograph: a pendulum pen's decaying, precessing ellipses, fine lines building a woven rosette. */
{ name: 'Harmonograph', soft: true, energy: 0.25, code: GF + `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*gfDrive()*0.08;
  float prec = 0.13 + 0.05*sin(t*0.7 + u_seed*6.0) + 0.04*gfMorph();
  float ecc = 0.55 + 0.3*sin(t*0.5);
  vec3 c = hsv(u_hue + 0.6, 0.55, 0.02);
  float w = mix(0.004, 0.0022, gfCrisp());
  vec3 hA = hsv(u_hue - 0.04*u_minor, 0.6, 1.0), hB = hsv(u_hue + 0.33 - 0.04*u_minor, 0.6, 1.0);
  for (int n = 0; n < 28; n++){
    float fn = float(n);
    float sc = 0.46*exp(-fn*0.06);
    vec2 q = rot(fn*prec + t)*p;
    q.x += 0.03*sin(fn*0.7 + t*2.0);
    float d = abs(length(q/vec2(sc, sc*ecc)) - 1.0)*sc*ecc;
    float bright = exp(-fn*0.05)*(0.55 + 0.6*spec(fn/28.0));
    c += mix(hA, hB, fn/28.0)*(w/(d + w))*0.16*bright*(0.7 + 0.4*u_level);
  }
  float ang = u_time*gfDrive()*1.3;
  vec2 pen = rot(t)*vec2(0.46*cos(ang), 0.46*ecc*sin(ang));
  c += hsv(u_hue + 0.1, 0.3, 1.0)*0.0004/(dot(p - pen, p - pen) + 0.0004)*(0.5 + u_pulse);
  return c;
}` },

/* Metaballs drawn as a topographic map: crisp iso lines and banded fills, a bright rim where they meet. */
{ name: 'Contour blobs', soft: true, energy: 0.4, code: GF + `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*gfDrive()*0.25;
  float f = 0.0;
  for (int i = 0; i < 6; i++){
    float fi = float(i);
    vec2 cen = vec2(0.7*sin(t*(0.5 + 0.13*fi) + fi*1.9 + u_seed*5.0), 0.38*cos(t*(0.4 + 0.11*fi) + fi*2.7));
    float r = 0.11 + 0.03*sin(fi*3.1) + 0.02*u_bass + 0.015*u_pulse;
    f += r*r/(dot(p - cen, p - cen) + 1e-4);
  }
  float v = log(f + 1e-4)*(2.5 + 1.5*gfMorph());
  float band = floor(v);
  float w = mix(0.1, 0.05, gfCrisp());
  float line = smoothstep(w, w*0.3, 0.5 - abs(fract(v) - 0.5));
  float inside = smoothstep(-0.02, 0.02, log(f));
  vec3 c = hsv(u_hue + 0.03*clamp(band, -4.0, 8.0) - 0.04*u_minor, 0.7, clamp(0.02 + 0.03*(band + 4.0), 0.01, 0.3)*(0.6 + 0.6*u_level));
  c = mix(c, c*1.6 + hsv(u_hue + 0.08, 0.5, 0.1), inside);
  c += hsv(u_hue + 0.5, 0.35, 1.0)*line*0.2*smoothstep(-4.0, -1.0, band);
  c += hsv(u_hue + 0.12, 0.4, 1.0)*smoothstep(0.08, 0.0, abs(log(f)))*(0.4 + 0.5*u_pulse);
  return c;
}` },

/* Origami: the plane is folded along moving creases, two-tone paper facets catch the light; folds shift on the bar grid. */
{ name: 'Origami fold', soft: true, energy: 0.45, code: GF + `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*gfDrive()*0.2;
  float m = gfMorph();
  vec2 q = p;
  float par = 0.0, crease = 9.0;
  for (int i = 0; i < 6; i++){
    float fi = float(i);
    float an = fi*1.0472 + 0.5*sin(t*0.6 + fi*1.3 + u_seed*6.0) + 0.6*m*mod(fi, 2.0);
    vec2 n = vec2(cos(an), sin(an));
    float off = 0.12*sin(t*0.4 + fi*2.0) + 0.04*u_pulse;
    float d = dot(q, n) - off;
    crease = min(crease, abs(d));
    if (d < 0.0){ q -= 2.0*d*n; par += 1.0; }
  }
  float side = mod(par, 2.0);
  float light = 0.55 + 0.45*dot(normalize(q + vec2(0.001)), normalize(vec2(0.6, 0.8)));
  float print = smoothstep(0.42, 0.5, abs(fract(q.x*7.0 + q.y*3.0) - 0.5));
  vec3 paper = side < 0.5 ? hsv(u_hue - 0.04*u_minor, 0.55, 0.32) : hsv(u_hue + 0.86, 0.5, 0.24);
  paper *= (0.45 + 0.55*light)*(0.8 + 0.3*u_level);
  paper += hsv(u_hue + 0.1, 0.4, 0.08)*print*(0.5 + spec(0.3));
  float cw = mix(0.012, 0.005, gfCrisp());
  paper *= 0.55 + 0.45*smoothstep(0.0, cw*3.0, crease);
  paper += hsv(u_hue + 0.12, 0.3, 1.0)*smoothstep(cw, 0.0, crease)*0.2*(0.5 + u_bass);
  paper += 0.02*noise(uv*vec2(300.0, 170.0));
  return paper;
}` },

/* A wireframe landscape of rolling waves seen from low above, the grid glowing, a geometric sun on the horizon. */
{ name: 'Wire waves', soft: false, energy: 0.55, code: GF + `
float gfH(vec2 x, float t){
  return 0.35*sin(x.x*0.55 + sin(x.y*0.31))*sin(x.y*0.43 + t*0.3) + 0.18*sin(x.x*1.3 - x.y*0.9 + t)
       + (0.12 + 0.25*u_bass)*sin(length(x - vec2(0.0, t*2.0 + 6.0))*1.6 - u_beat*1.5707963);
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*gfDrive();
  vec3 ro = vec3(0.0, 1.25, t*1.6);
  vec3 rd = normalize(vec3(p.x, p.y - 0.22, 1.0));
  vec3 sky = mix(hsv(u_hue + 0.02, 0.7, 0.2), hsv(u_hue + 0.65 - 0.04*u_minor, 0.7, 0.015), clamp(p.y*2.2, 0.0, 1.0));
  vec2 sp = p - vec2(0.0, 0.12);
  float sun = smoothstep(0.2, 0.195, length(sp))*step(0.3, fract(sp.y*18.0 + u_time*0.3) + step(0.06, sp.y));
  sky += hsv(u_hue + 0.08, 0.7, 1.0)*sun*0.6*(0.8 + 0.3*u_pulse);
  float d = 0.2, hit = 0.0;
  vec3 pos = ro;
  for (int i = 0; i < 48; i++){
    pos = ro + rd*d;
    float h = pos.y - gfH(pos.xz, t);
    if (h < 0.0){ hit = 1.0; break; }
    d += max(0.04, h*0.45)*(1.0 + d*0.03);
    if (d > 30.0) break;
  }
  if (hit < 0.5) return sky;
  float d0 = d - 0.02, d1 = d;
  for (int j = 0; j < 4; j++){ float dm = 0.5*(d0 + d1); vec3 pm = ro + rd*dm; if (pm.y < gfH(pm.xz, t)) d1 = dm; else d0 = dm; }
  pos = ro + rd*d1;
  vec2 f = fract(pos.xz*vec2(1.0, 1.0));
  float g = min(min(f.x, 1.0 - f.x), min(f.y, 1.0 - f.y));
  float w = mix(0.05, 0.025, gfCrisp()) + 0.004*d1;
  float line = smoothstep(w, 0.0, g);
  float ht = gfH(pos.xz, t);
  vec3 c = hsv(u_hue + 0.62, 0.6, 0.015) + hsv(u_hue + 0.12*ht - 0.04*u_minor, 0.65, 1.0)*line*(0.5 + 0.6*u_level + 0.3*spec(0.2));
  return mix(sky, c, exp(-d1*0.07));
}` },

/* Bevelled Voronoi cells flowing in a slow swirl, each cell lit by its own band of the spectrum. */
{ name: 'Voronoi bevel', soft: true, energy: 0.35, code: GF + `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*gfDrive()*0.3;
  vec2 q = p*(3.5 + 1.0*gfMorph()) + 0.35*vec2(sin(p.y*2.0 + t), cos(p.x*2.0 - t*0.8)) + u_seed*10.0;
  vec2 id = floor(q), f = fract(q);
  float d1 = 8.0, d2 = 8.0; vec2 best = id, bo = vec2(0.0);
  for (int j = -1; j <= 1; j++) for (int i = -1; i <= 1; i++){
    vec2 g = vec2(float(i), float(j));
    vec2 o = g + 0.5 + 0.4*sin(t + 6.2831*vec2(hash(id + g), hash(id + g + 4.1)));
    float d = length(o - f);
    if (d < d1){ d2 = d1; d1 = d; best = id + g; bo = o; } else if (d < d2){ d2 = d; }
  }
  float e = d2 - d1;
  float hh = hash(best);
  float w = mix(0.07, 0.035, gfCrisp());
  vec3 fill = hsv(u_hue + 0.18*hh - 0.06 - 0.04*u_minor, 0.65, 0.08 + 0.5*spec(0.05 + hh*0.7)*(0.6 + 0.5*u_pulse));
  fill *= 0.6 + 0.6*(1.0 - d1);
  float bev = smoothstep(0.2, 0.0, e);
  float lit = dot(normalize(f - bo + 1e-4), normalize(vec2(-0.6, 0.8)));
  vec3 c = fill + hsv(u_hue + 0.1, 0.35, 1.0)*bev*max(lit, 0.0)*0.18 - fill*bev*max(-lit, 0.0)*0.6;
  c = mix(hsv(u_hue + 0.6, 0.5, 0.01), c, smoothstep(0.0, w, e));
  c += hsv(u_hue + 0.5, 0.4, 1.0)*smoothstep(w*0.6, 0.0, e)*0.15*(0.4 + u_bass);
  return c;
}` },

/* A swarm of particles that gathers into a polygon and star on each downbeat, then scatters through the bar. */
{ name: 'Swarm forms', soft: false, energy: 0.7, code: GF + `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*gfDrive();
  float bp = fract(u_beat/4.0);
  float form = max(smoothstep(0.55, 0.98, bp), 1.0 - smoothstep(0.0, 0.45, bp));
  float bar = floor(u_beat/4.0) + (bp > 0.5 ? 1.0 : 0.0);
  float n = 3.0 + mod(bar + floor(u_seed*4.0), 4.0);
  float rotA = bar*0.6 + t*0.1;
  vec3 c = hsv(u_hue + 0.62, 0.6, 0.015);
  float R = 0.34*(1.0 + 0.1*u_bass);
  vec3 colO = hsv(u_hue - 0.04*u_minor, 0.6, 1.0), colI = hsv(u_hue + 0.1 - 0.04*u_minor, 0.6, 1.0);
  float gain = 0.5 + 0.4*u_level + 0.6*form*u_pulse;
  for (int i = 0; i < 48; i++){
    float fi = float(i);
    float s = fi/48.0;
    float inner = mod(fi, 2.0);
    float side = floor(s*n), f = fract(s*n);
    float rr = inner > 0.5 ? R*0.5 : R;
    float ro2 = rotA + (inner > 0.5 ? 3.14159/n : 0.0);
    vec2 va = rr*vec2(cos(side*6.2831853/n + ro2), sin(side*6.2831853/n + ro2));
    vec2 vb = rr*vec2(cos((side + 1.0)*6.2831853/n + ro2), sin((side + 1.0)*6.2831853/n + ro2));
    vec2 tgt = mix(va, vb, f);
    float h = hash(vec2(fi, 3.7));
    vec2 free = vec2(0.8*sin(t*(0.21 + 0.2*h) + fi*1.3), 0.42*cos(t*(0.17 + 0.25*h) + fi*2.1));
    vec2 pos = mix(free, tgt, form);
    float d = length(p - pos);
    c += (inner > 0.5 ? colI : colO)*(0.00022/(d*d + 0.00025))*gain;
  }
  vec2 a = p;
  float ang = atan(a.y, a.x) - rotA, seg = 6.2831853/n;
  float poly = length(a)*cos(mod(ang, seg) - seg*0.5) - R*cos(seg*0.5);
  c += hsv(u_hue + 0.5, 0.4, 1.0)*smoothstep(0.006, 0.0, abs(poly))*form*form*0.25;
  return c;
}` },

/* A geometry kaleidoscope: mirrored triangles and squares slide outward through six or eight mirrors. */
{ name: 'Mirror prism', soft: false, energy: 0.65, code: GF + `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*gfDrive();
  p *= rot(t*0.08);
  p /= 1.0 + 0.06*u_pulse;
  float n = 6.0 + 2.0*step(0.5, u_seed);
  float a = atan(p.y, p.x), r = length(p);
  float seg = 6.2831853/n;
  a = mod(a, seg); a = abs(a - seg*0.5);
  vec2 q = r*vec2(cos(a), sin(a));
  vec2 g = q*4.0 - vec2(t*0.5, 0.0);
  vec2 id = floor(g), f = fract(g) - 0.5;
  float hh = hash(id);
  f = rot(t*0.4*(hh - 0.5) + 1.5707963*gfMorph()*step(0.5, hh))*f;
  float tri = max(abs(f.x)*0.8660254 + f.y*0.5, -f.y) - 0.22;
  float sq = max(abs(f.x), abs(f.y)) - 0.24;
  float sd = hh < 0.5 ? tri : sq;
  float w = mix(0.04, 0.018, gfCrisp());
  float edge = smoothstep(w, 0.0, abs(sd));
  float fill = smoothstep(0.01, -0.01, sd);
  vec3 c = hsv(u_hue + 0.6, 0.6, 0.02);
  c += hsv(u_hue + 0.2*hh + 0.15*r - 0.04*u_minor, 0.7, 1.0)*fill*(0.08 + 0.35*spec(hh*0.8))*(0.6 + 0.5*u_level);
  c += hsv(u_hue + 0.5 + 0.1*hh, 0.5, 1.0)*edge*(0.35 + 0.4*u_bass);
  c *= smoothstep(1.2, 0.1, r);
  return c;
}` },

/* Truchet tiles of quarter-circle tubes with light flowing through them; some tiles turn on the bar grid. */
{ name: 'Truchet flow', soft: true, energy: 0.4, code: GF + `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*gfDrive();
  vec2 q = p*(5.0 + u_seed*2.0) + vec2(t*0.1, t*0.05);
  vec2 id = floor(q), f = fract(q) - 0.5;
  float hh = hash(id);
  f = rot(1.5707963*gfMorph()*step(0.7, hash(id + 9.3)))*f;
  if (hh < 0.5) f.x = -f.x;
  vec2 c1 = f - vec2(0.5), c2 = f + vec2(0.5);
  float d1 = abs(length(c1) - 0.5), d2 = abs(length(c2) - 0.5);
  float d = min(d1, d2);
  float ang = d1 < d2 ? atan(c1.y, c1.x) : atan(c2.y, c2.x);
  float dir = mod(id.x + id.y, 2.0) < 0.5 ? 1.0 : -1.0;
  float w = 0.13 + 0.03*u_bass;
  float tube = smoothstep(w, w - mix(0.03, 0.01, gfCrisp()), d);
  float prof = sqrt(max(1.0 - (d/w)*(d/w), 0.0));
  float flow = pow(fract(ang*2.0/3.14159*dir + t*0.5), 4.0);
  vec3 c = hsv(u_hue + 0.62, 0.6, 0.02);
  vec3 col = hsv(u_hue + 0.1*hh - 0.04*u_minor, 0.65, 0.12 + 0.4*prof)*(0.7 + 0.4*u_level);
  col += hsv(u_hue + 0.12, 0.4, 1.0)*flow*prof*(0.3 + 0.5*u_mid + 0.3*u_pulse);
  return mix(c, col, tube);
}` },

]);
})(typeof window !== 'undefined' ? window : globalThis);
