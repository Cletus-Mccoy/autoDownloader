/* Resident DJ visuals: scene pack "organic". Each scene is { name, soft, energy, code };
 * see dj_scenes.js for the shader header (music uniforms, helpers) every scene gets.
 * Organic, flowing looks for the calm Flow mode: fluids, smoke, water, sky, sand, space,
 * and an aquarium set (jellyfish, fish, reef, bubbles, deep sea, manta).
 * They breathe and glow on the beat instead of strobing. */
(function (root) {
'use strict';
(root.DJScenePacks = root.DJScenePacks || []).push([

/* Dye carried along a curl-noise flow: streaks follow the current, the bass stirs harder. */
{ name: 'Curl fluid', soft: true, energy: 0.35, code: `
vec2 cfCurl(vec2 q, float t){
  float e = 0.06;
  float n1 = noise(q + vec2(t, e)), n2 = noise(q + vec2(t, -e));
  float n3 = noise(q + vec2(t + e, 0.0)), n4 = noise(q + vec2(t - e, 0.0));
  return vec2(n1 - n2, n4 - n3)/(2.0*e);
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.07;
  vec2 q = p*3.0 + u_seed*13.0, o = q;
  float stir = 0.055*(1.0 + 0.7*u_bass);
  for (int i = 0; i < 8; i++) q += stir*cfCurl(q*0.8, t);
  float run = length(q - o);
  float dye = noise(q*1.4 + 4.0);
  float streak = pow(0.5 + 0.5*sin(q.x*9.0 - q.y*5.0 + t*3.0), 6.0);
  vec3 c = hsv(u_hue + 0.62 - 0.05*u_minor, 0.7, 0.03);
  c = mix(c, hsv(u_hue + 0.08*run, 0.75 - 0.1*u_minor, 0.55), smoothstep(0.3, 0.75, dye));
  c = mix(c, hsv(u_hue + 0.5, 0.6, 0.45), smoothstep(0.62, 0.9, noise(q*0.9 - 7.0))*0.7);
  c += hsv(u_hue + 0.12, 0.45, 1.0)*streak*smoothstep(0.1, 0.6, run)*0.35*(0.5 + u_mid);
  return c*(0.6 + 0.6*u_level + 0.25*u_pulse);
}` },

/* A plume of smoke rising and swaying, lit from below by an ember glow that breathes on the beat. */
{ name: 'Rising smoke', soft: true, energy: 0.25, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.12;
  float y = p.y + 0.5;
  float h = clamp(y, 0.0, 1.2);
  float sway = (0.13*sin(y*2.6 - t*1.7 + u_seed*6.0) + 0.05*sin(y*6.5 - t*2.9))*h;
  float x = p.x - sway;
  vec2 w = vec2(x*2.6/(0.35 + h), y*2.2 - t*1.6);
  float n = fbm(w + vec2(1.6*fbm(w*1.3 + vec2(0.0, -t)), 0.0));
  float width = 0.03 + 0.42*h*h + 0.06*u_bass;
  float plume = exp(-x*x/(width*width));
  float dens = smoothstep(0.25, 0.85, n*plume*1.5)*smoothstep(1.15, 0.45, y);
  vec3 bg = mix(hsv(u_hue + 0.6, 0.5, 0.06), hsv(u_hue + 0.66, 0.6, 0.01), uv.y);
  float ember = exp(-length(vec2(p.x*1.5, y))*5.0)*(0.5 + 0.5*u_pulse + 0.4*u_bass);
  vec3 lit = mix(hsv(u_hue + 0.04, 0.75, 1.0), hsv(u_hue + 0.55 - 0.05*u_minor, 0.25, 0.7), smoothstep(0.0, 0.8, y));
  vec3 c = bg + hsv(u_hue + 0.03, 0.8, 1.0)*ember*0.5;
  c = mix(c, lit*(0.25 + 0.5*n + 0.3*u_level), dens*0.85);
  c += hsv(u_hue + 0.1, 0.5, 1.0)*pow(dens, 3.0)*0.12*(1.0 + spec(0.3 + 0.4*uv.y));
  return c;
}` },

/* Night ocean under the moon: rolling swells, a shimmering moon path, stars; swell height follows the bass. */
{ name: 'Moon tide', soft: true, energy: 0.25, code: `
float mtSea(vec2 w, float t){
  return 0.5*sin(w.x*0.9 + w.y*1.6 - t) + 0.3*sin(w.x*1.7 - w.y*2.3 - t*1.3) + 0.2*sin(w.x*3.1 + w.y*3.7 - t*1.9) + 0.35*noise(w*1.3 + t*0.3);
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.5;
  float hor = -0.04;
  vec2 mp = vec2(0.32 - 0.64*u_seed, 0.24);
  vec3 c;
  if (p.y > hor){
    float ys = p.y - hor;
    c = mix(hsv(u_hue - 0.02, 0.6, 0.16), hsv(u_hue + 0.06 - 0.04*u_minor, 0.75, 0.012), clamp(ys*2.2, 0.0, 1.0));
    float md = length(p - mp);
    float crater = 0.75 + 0.25*noise((p - mp)*55.0);
    c += hsv(u_hue + 0.12, 0.12, 1.0)*smoothstep(0.072, 0.066, md)*crater*(0.95 + 0.25*u_pulse);
    c += hsv(u_hue + 0.1, 0.3, 1.0)*exp(-md*7.0)*(0.28 + 0.15*u_pulse);
    float st = step(0.996, hash(floor(uv*vec2(360.0, 200.0))));
    c += st*smoothstep(0.02, 0.25, ys)*(0.4 + 0.4*sin(u_time*2.0 + uv.x*90.0) + 0.5*u_high);
  } else {
    float dy = hor - p.y;
    float z = 0.06/dy;
    vec2 w = vec2(p.x*z*2.0, z*3.0);
    float amp = 0.6 + 0.9*u_bass;
    float h0 = mtSea(w, t), hx = mtSea(w + vec2(0.05, 0.0), t);
    float slope = (hx - h0)*amp;
    c = mix(hsv(u_hue, 0.65, 0.07), hsv(u_hue + 0.03, 0.75, 0.01), clamp(dy*3.0, 0.0, 1.0));
    c += hsv(u_hue - 0.03, 0.5, 0.08)*smoothstep(0.3, 1.0, h0)*amp;
    float path = exp(-pow((p.x - mp.x - slope*0.6*dy)/(0.012 + 0.32*dy), 2.0));
    float glint = pow(clamp(0.5 + 0.5*sin(h0*7.0 + w.x*3.0), 0.0, 1.0), 6.0);
    c += hsv(u_hue + 0.12, 0.2, 1.0)*path*(0.15 + 1.1*glint)*(0.6 + 0.3*u_level + 0.3*u_pulse)*smoothstep(0.0, 0.03, dy);
    c *= 0.4 + 0.6*smoothstep(0.55, 0.0, dy);
  }
  return c;
}` },

/* A slow sky of rolling clouds lit from within: soft light blooms behind them on the beat, the bar moves the light. */
{ name: 'Cloud drift', soft: true, energy: 0.3, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.04;
  vec2 q = p*vec2(1.4, 2.4) + vec2(t, 0.3*t) + u_seed*9.0;
  float d = fbm(q + 0.9*fbm(q*0.6 - vec2(t*0.7, 0.0)));
  float cov = smoothstep(0.38, 0.72, d);
  float rim = smoothstep(0.36, 0.48, d) - smoothstep(0.5, 0.7, d);
  float k = floor(u_beat/4.0);
  vec2 L = vec2(0.6*(hash(vec2(k, 3.1)) - 0.5), 0.35*(hash(vec2(k, 7.7)) - 0.5));
  float glow = exp(-length(p - L)*3.5)*(0.25 + 0.6*u_pulse + 0.5*u_bass);
  vec3 sky = mix(hsv(u_hue - 0.02 - 0.05*u_minor, 0.7, 0.07), hsv(u_hue + 0.05, 0.75, 0.01), uv.y);
  vec3 cloud = hsv(u_hue + 0.03, 0.4, 0.02 + 0.06*(1.0 - d));
  cloud += hsv(u_hue + 0.9 + 0.05*d, 0.65, 1.0)*glow*pow(1.1 - d, 2.0)*1.1;
  vec3 c = mix(sky, cloud, cov);
  c += hsv(u_hue + 0.08, 0.35, 1.0)*rim*(0.06 + glow*0.9 + 0.08*spec(0.5));
  return c;
}` },

/* Dark sea full of glowing plankton drifting in a slow current; rings of light ripple through them on the beat. */
{ name: 'Plankton', soft: true, energy: 0.3, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.08;
  vec2 fl = p + 0.06*vec2(sin(p.y*3.0 + t*2.0), cos(p.x*2.5 - t*1.6));
  vec3 c = mix(hsv(u_hue + 0.02, 0.85, 0.012), hsv(u_hue - 0.02, 0.75, 0.07), uv.y);
  float ring = fract(length(p)*1.3 - u_beat*0.25);
  float wv = smoothstep(0.2, 0.0, abs(ring - 0.5))*(0.4 + u_bass);
  for (int i = 0; i < 3; i++){
    float fi = float(i);
    float sc = 8.0 + fi*6.0;
    vec2 q = fl*sc + vec2(t*(1.0 + fi)*1.5, -t*(2.0 + fi)) + fi*17.0;
    vec2 id = floor(q), f = fract(q) - 0.5;
    float h = hash(id + fi*3.3);
    vec2 o = (vec2(hash(id + 1.7), hash(id + 9.2)) - 0.5)*0.55 + 0.12*vec2(sin(t*6.0 + h*20.0), cos(t*5.0 + h*30.0));
    float d = length(f - o);
    float lit = 0.25 + 1.4*spec(0.1 + h*0.6) + wv;
    float core = exp(-d*d*(260.0 - fi*50.0));
    float halo = exp(-d*9.0)*0.18;
    c += hsv(u_hue + 0.42 + 0.18*h, 0.65, 1.0)*(core + halo)*lit*step(0.35, h)*(0.5 + 0.25*fi);
  }
  return c*(0.8 + 0.3*u_pulse);
}` },

/* Fireflies over a dark meadow with a treeline; they wander, blink, and a few flash together on the beat. */
{ name: 'Fireflies', soft: true, energy: 0.2, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  vec3 c = mix(hsv(u_hue - 0.02, 0.6, 0.16), hsv(u_hue + 0.06 - 0.05*u_minor, 0.75, 0.02), clamp(p.y + 0.4, 0.0, 1.0));
  float st = step(0.997, hash(floor(uv*vec2(340.0, 190.0))))*smoothstep(0.1, 0.35, p.y);
  c += st*(0.35 + 0.3*sin(t*1.7 + uv.y*70.0));
  float trees = -0.02 + 0.13*fbm(vec2(p.x*3.0 + u_seed*10.0, 1.0)) + 0.05*noise(vec2(p.x*22.0, 3.0));
  c = mix(c, hsv(u_hue + 0.05, 0.5, 0.012), smoothstep(0.004, 0.0, p.y - trees));
  float g = sin(p.x*140.0 + 2.0*sin(p.x*13.0) + 0.4*sin(t*0.8 + p.x*5.0)*(1.0 + p.y));
  float grass = -0.36 + 0.05*noise(vec2(p.x*40.0, 0.0)) + 0.025*g;
  c = mix(c, vec3(0.0), smoothstep(0.004, 0.0, p.y - grass));
  for (int i = 0; i < 24; i++){
    float fi = float(i);
    float h = hash(vec2(fi, 4.2 + u_seed));
    vec2 o = vec2(0.85*sin(t*0.07*(0.6 + h) + fi*2.4) + 0.1*sin(t*0.5 + fi), -0.18 + 0.2*sin(t*0.09*(0.5 + h) + fi*1.3) + 0.05*cos(t*0.7 + fi*3.0));
    float blink = pow(0.5 + 0.5*sin(t*(0.7 + h) + fi*5.0), 6.0);
    blink = max(blink, u_pulse*step(0.66, h));
    float d = length(p - o);
    c += hsv(u_hue + 0.45 + 0.08*h, 0.65, 1.0)*(0.0005/(d*d + 0.0004) + 0.12*exp(-d*12.0))*(0.15 + blink)*(0.7 + 0.6*u_level);
  }
  return c;
}` },

/* Drops of ink landing in dark water and blooming outward in tendrils; colours from the key, each drop its own shade. */
{ name: 'Ink bloom', soft: true, energy: 0.3, code: `
vec3 scene(vec2 p, vec2 uv){
  vec3 c = mix(hsv(u_hue + 0.6, 0.6, 0.02), hsv(u_hue + 0.62, 0.5, 0.05), uv.y);
  for (int i = 0; i < 5; i++){
    float fi = float(i);
    float cyc = u_time*u_speed*0.055 + fi*0.2 + u_seed;
    float age = fract(cyc), id = floor(cyc);
    vec2 cen = vec2(1.2*(hash(vec2(id, fi)) - 0.5), 0.7*(hash(vec2(fi, id + 3.0)) - 0.5));
    vec2 d = p - cen;
    float rad = 0.05 + 0.42*sqrt(age)*(1.0 + 0.12*u_bass);
    float n = fbm(d*(0.75/rad) + fi*7.0 + age*1.5);
    float r = length(d)/rad + 0.55*(n - 0.5);
    float body = smoothstep(1.0, 0.35, r);
    float edge = smoothstep(0.25, 0.0, abs(r - 0.85));
    float fade = smoothstep(0.0, 0.05, age)*(1.0 - age);
    vec3 ink = hsv(u_hue + fi*0.07 - 0.05*u_minor, 0.8, 1.0);
    c += ink*(body*(0.12 + 0.35*n) + edge*0.25)*fade*(0.6 + 0.4*u_level + 0.25*u_pulse);
  }
  return c;
}` },

/* Desert dunes at dusk, layered ridges with lit and shadow faces, sand blowing off the crests in the wind. */
{ name: 'Dunes', soft: true, energy: 0.3, code: `
float duRidge(float f){ float a = f < 0.68 ? f/0.68 : (1.0 - f)/0.32; return a*a*(3.0 - 2.0*a); }
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.03;
  vec2 sun = vec2(-0.35 + 0.7*u_seed, 0.12);
  vec3 c = mix(hsv(u_hue + 0.04, 0.75, 0.42), hsv(u_hue + 0.68 - 0.04*u_minor, 0.7, 0.05), clamp((p.y + 0.05)*1.8, 0.0, 1.0));
  float sd = length(p - sun);
  c += hsv(u_hue + 0.06, 0.6, 1.0)*(smoothstep(0.06, 0.055, sd)*0.9 + exp(-sd*6.0)*(0.25 + 0.15*u_pulse));
  for (int i = 0; i < 4; i++){
    float fi = float(i);
    float sc = 0.9 + fi*0.35;
    float x = p.x*sc + t*(1.0 + fi*1.5) + fi*3.7 + u_seed*5.0;
    float amp = (0.06 + 0.025*fi)*(0.6 + 0.6*noise(vec2(x*0.4, fi)));
    float f = fract(x + 0.2*noise(vec2(x*0.7, fi + 2.0)));
    float h = -0.02 - fi*0.1 + amp*duRidge(f);
    if (p.y < h){
      float litf = mix(0.45, 1.0, smoothstep(0.73, 0.6, f - 0.6*(h - p.y)));
      float depth = 1.0 - fi*0.22;
      vec3 sand = hsv(u_hue + 0.05 + 0.02*fi, 0.7 - 0.1*fi, (0.04 + 0.22*litf*(0.5 + 0.5*clamp((h - p.y)/amp, 0.0, 1.0)))*(1.2 - 0.25*fi));
      float rip = 0.5 + 0.5*sin(p.x*sc*40.0 + p.y*90.0 + noise(p*20.0)*3.0);
      sand *= 0.85 + 0.15*rip*litf;
      c = sand*(0.5 + 0.5*depth) + hsv(u_hue + 0.6, 0.5, 0.03)*(1.0 - depth);
      c += hsv(u_hue + 0.08, 0.4, 1.0)*exp(-(h - p.y)*60.0)*0.2*litf*(0.5 + u_high);
    } else {
      float blow = exp(-(p.y - h)*28.0)*fbm(vec2(p.x*6.0 - t*40.0, p.y*30.0 + fi));
      c += hsv(u_hue + 0.07, 0.45, 1.0)*blow*0.1*(0.4 + u_mid + 0.5*u_pulse);
    }
  }
  return c;
}` },

/* Deep-space nebula: warped clouds of glowing gas with dark dust lanes and twinkling stars; it breathes with the level. */
{ name: 'Nebula', soft: true, energy: 0.3, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.02;
  vec2 q = rot(t*0.5)*p*1.7 + u_seed*20.0;
  vec2 w = vec2(fbm(q + t), fbm(q + vec2(4.1, 1.7) - t));
  float gas = fbm(q + 2.2*w + 0.25*u_bass);
  float dust = smoothstep(0.45, 0.7, fbm(q*1.9 - 1.5*w + 8.0));
  vec3 c = hsv(u_hue + 0.65 - 0.05*u_minor, 0.7, 0.012);
  c += hsv(u_hue + 0.25*w.x, 0.75, 1.0)*pow(gas, 3.0)*1.4;
  c += hsv(u_hue + 0.5 + 0.2*w.y, 0.6, 1.0)*pow(gas*length(w)*0.8, 4.0)*1.2;
  c *= 1.0 - 0.8*dust;
  c *= 0.7 + 0.5*u_level + 0.2*u_pulse;
  vec2 g = uv*vec2(240.0, 135.0);
  vec2 id = floor(g), f = fract(g) - 0.5;
  float h = hash(id);
  float tw = 0.6 + 0.4*sin(u_time*(1.0 + 3.0*h) + h*40.0);
  c += hsv(u_hue + h*0.3, 0.25, 1.0)*step(0.985, h)*exp(-dot(f, f)*30.0)*tw*(0.8 + 0.8*u_high);
  return c;
}` },

/* A tilted spiral galaxy turning slowly: winding arms with dust, a glowing core that swells on the beat, field stars. */
{ name: 'Spiral galaxy', soft: true, energy: 0.35, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.05;
  vec2 q = rot(0.5 + u_seed)*p;
  q.y /= 0.55;
  float r = length(q) + 1e-4, a = atan(q.y, q.x);
  float arms = 2.0 + floor(u_seed*2.0);
  float wind = arms*(a - log(r)*1.6) + t*2.0;
  float arm = pow(0.5 + 0.5*cos(wind), 3.0);
  float dustn = fbm(vec2(a*3.0 + log(r)*5.0, r*8.0) + t);
  float disc = exp(-r*3.2);
  vec3 c = hsv(u_hue + 0.65, 0.6, 0.012);
  c += hsv(u_hue - 0.05*u_minor + 0.15*r, 0.6, 1.0)*arm*disc*(0.6 + 0.8*dustn)*(0.8 + 0.4*u_level);
  c *= 1.0 - 0.6*smoothstep(0.5, 0.75, dustn)*smoothstep(0.05, 0.2, r);
  float knots = step(0.93, hash(floor(vec2(wind*3.0, r*40.0))))*arm*disc*3.0;
  c += hsv(u_hue + 0.9, 0.5, 1.0)*knots*0.4*(0.6 + spec(0.6));
  c += hsv(u_hue + 0.1, 0.45, 1.0)*exp(-r*14.0)*(0.9 + 0.7*u_pulse + 0.4*u_bass);
  float st = step(0.996, hash(floor(uv*vec2(320.0, 180.0))));
  c += st*(0.3 + 0.3*sin(u_time*2.3 + uv.x*60.0));
  return c;
}` },

/* A living labyrinth of spots and stripes, like reaction-diffusion patterns on a shell, slowly crawling and growing. */
{ name: 'Turing bloom', soft: true, energy: 0.45, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.05;
  vec2 q = p*(15.0 + 2.0*u_pulse) + u_seed*30.0;
  q += 2.5*vec2(noise(p*2.0 + t), noise(p*2.0 + 9.0 - t));
  float v = 0.0;
  for (int i = 0; i < 6; i++){
    float an = float(i)*0.5235988 + 0.15*sin(t + float(i));
    v += cos(dot(q, vec2(cos(an), sin(an))) + t*(1.0 + 0.3*float(i)));
  }
  v /= 6.0;
  float bias = 0.45*(noise(p*1.5 - t*0.5) - 0.5) + 0.1*(u_bass - 0.5);
  float m = v + bias;
  float fill = smoothstep(-0.04, 0.04, m);
  float edge = smoothstep(0.08, 0.0, abs(m));
  vec3 c = mix(hsv(u_hue + 0.6 - 0.05*u_minor, 0.7, 0.03), hsv(u_hue + 0.1*v, 0.75, 0.45 + 0.25*u_level), fill);
  c += hsv(u_hue + 0.15, 0.5, 1.0)*edge*(0.2 + 0.4*spec(uv.x*0.8));
  c *= 0.6 + 0.6*smoothstep(1.0, 0.1, length(p));
  return c;
}` },

/* Watercolour on dark paper: pools of pigment bleed into each other with vivid edges and paper grain. */
{ name: 'Watercolour', soft: true, energy: 0.25, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.03;
  float grain = noise(uv*vec2(420.0, 240.0))*0.5 + noise(uv*vec2(90.0, 60.0))*0.5;
  vec3 paper = hsv(u_hue + 0.62, 0.35, 0.05 + 0.03*grain);
  float shared = fbm(p*2.5 + t);
  vec3 c = paper;
  for (int i = 0; i < 4; i++){
    float fi = float(i);
    vec2 cen = 0.42*vec2(sin(t*(0.7 + 0.2*fi) + fi*2.2 + u_seed*6.0)*1.4, cos(t*(0.5 + 0.15*fi) + fi*1.7));
    float rad = 0.28 + 0.06*sin(t*2.0 + fi) + 0.04*u_bass;
    float r = length(p - cen)/rad + 0.6*(shared - 0.5) + 0.35*(noise(p*5.0 + fi*11.0) - 0.5);
    float wash = smoothstep(1.0, 0.55, r);
    float edge = smoothstep(0.16, 0.0, abs(r - 0.95));
    vec3 pig = hsv(u_hue + fi*0.09 - 0.04*u_minor, 0.75, 1.0);
    float a = (wash*(0.22 + 0.12*grain) + edge*0.35)*(0.7 + 0.3*u_level + 0.2*u_pulse);
    c = c*(1.0 - 0.35*a) + pig*a*0.6;
  }
  return c;
}` },

/* Silk ribbons floating and twisting on a dark ground, sheen running along their folds; the waveform ripples them. */
{ name: 'Silk', soft: true, energy: 0.4, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.25;
  vec3 c = mix(hsv(u_hue + 0.62, 0.6, 0.015), hsv(u_hue + 0.6, 0.5, 0.06), uv.y);
  for (int i = 0; i < 4; i++){
    float fi = float(i);
    float x = p.x;
    float y0 = -0.27 + fi*0.18 + 0.12*sin(x*1.8 + t*(0.6 + 0.15*fi) + fi*2.0) + 0.05*sin(x*4.3 - t*0.9 + fi) + 0.03*wave(uv.x*0.5 + fi*0.2)*u_level;
    float tw = x*(2.2 + 0.4*fi) - t*(0.8 + 0.2*fi) + fi*1.3;
    float wid = (0.03 + 0.02*u_bass + 0.02*fi)*(0.15 + 0.85*abs(cos(tw)));
    float v = (p.y - y0)/wid;
    float inside = smoothstep(1.0, 0.85, abs(v));
    float sheen = pow(abs(sin(tw)), 4.0)*0.8 + 0.25;
    float fold = 0.6 + 0.4*(1.0 - min(v*v, 1.0));
    vec3 col = hsv(u_hue + fi*0.08 - 0.04*u_minor, 0.7, 1.0)*(0.15 + 0.55*sheen*fold)*(0.7 + 0.4*u_level + 0.2*u_pulse);
    col += hsv(u_hue + fi*0.08 + 0.1, 0.3, 1.0)*pow(sheen*fold, 6.0)*0.4;
    c = mix(c, col, inside);
    c += hsv(u_hue + fi*0.08, 0.6, 1.0)*exp(-abs(p.y - y0)*25.0)*0.03;
  }
  return c;
}` },

/* Under water: a web of caustic light dancing on the sea floor, shafts of light from the surface, depth haze. */
{ name: 'Caustics', soft: true, energy: 0.35, code: `
float caWeb(vec2 q, float t){
  vec2 id = floor(q), f = fract(q);
  float d1 = 8.0, d2 = 8.0;
  for (int j = -1; j <= 1; j++) for (int i = -1; i <= 1; i++){
    vec2 g = vec2(float(i), float(j));
    vec2 o = 0.5 + 0.42*sin(t + 6.2831*vec2(hash(id + g), hash(id + g + 3.7)));
    float d = length(g + o - f);
    if (d < d1){ d2 = d1; d1 = d; } else if (d < d2){ d2 = d; }
  }
  return d2 - d1;
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.35;
  vec2 q = p*4.0 + 0.35*vec2(noise(p*3.0 + t*0.3), noise(p*3.0 - t*0.3 + 5.0));
  float w1 = caWeb(q, t), w2 = caWeb(q*1.3 + 4.0, t*1.2);
  float caus = pow(smoothstep(0.22, 0.0, w1), 2.0) + 0.6*pow(smoothstep(0.18, 0.0, w2), 2.0);
  vec3 floorc = hsv(u_hue + 0.06, 0.55, 0.05 + 0.04*noise(p*30.0));
  vec3 c = floorc + hsv(u_hue - 0.06 - 0.05*u_minor, 0.35, 1.0)*caus*(0.25 + 0.3*u_level + 0.2*u_pulse);
  float shafts = pow(0.5 + 0.5*sin(p.x*9.0/(1.2 - p.y) + 0.6*sin(t*0.5) + p.x*3.0), 8.0);
  c += hsv(u_hue - 0.04, 0.3, 1.0)*shafts*0.12*smoothstep(-0.5, 0.5, p.y)*(0.6 + spec(0.15));
  vec3 haze = hsv(u_hue, 0.8, 0.06 + 0.08*uv.y);
  c = mix(c, haze, 0.35 + 0.25*uv.y);
  return c;
}` },

/* Aurora curtains seen from the ground: vertical rays hanging from a waving hem over mountains, mirrored in a lake. */
{ name: 'Northern veil', soft: true, energy: 0.3, code: `
vec3 nvSky(vec2 p, vec2 uv, float t){
  vec3 c = mix(hsv(u_hue + 0.62, 0.6, 0.06), hsv(u_hue + 0.68 - 0.04*u_minor, 0.7, 0.008), clamp(p.y*1.6 + 0.2, 0.0, 1.0));
  for (int i = 0; i < 3; i++){
    float fi = float(i);
    float hem = -0.02 + fi*0.09 + 0.08*sin(p.x*(1.6 + 0.5*fi) + t*(0.5 + 0.2*fi) + fi*2.0) + 0.04*sin(p.x*4.1 - t*0.7 + fi);
    float dy = p.y - hem;
    float up = step(0.0, dy)*exp(-dy*(4.0 + 2.0*fi)) + smoothstep(-0.02, 0.0, dy)*step(dy, 0.0);
    float rays = noise(vec2(p.x*(38.0 + 10.0*fi) + 3.0*sin(p.x*3.0 + t + fi), t*0.6 + fi*5.0));
    rays = 0.25 + 0.75*rays*rays;
    float hemGlow = exp(-abs(dy)*40.0);
    vec3 col = mix(hsv(u_hue + 0.33 + 0.05*fi, 0.75, 1.0), hsv(u_hue + 0.8, 0.6, 1.0), smoothstep(0.0, 0.3, dy));
    c += col*(up*rays*0.5 + hemGlow*0.25)*(0.55 + 0.9*spec(0.1 + fi*0.2) + 0.25*u_pulse);
  }
  float st = step(0.996, hash(floor(uv*vec2(330.0, 190.0))));
  c += st*smoothstep(-0.1, 0.2, p.y)*(0.3 + 0.3*sin(u_time*2.0 + uv.x*80.0));
  return c;
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.15;
  float lake = -0.3;
  vec2 sp = p;
  float refl = 0.0;
  if (p.y < lake){
    sp.y = 2.0*lake - p.y;
    sp.x += 0.006*sin(p.y*160.0 + u_time*2.0)*(1.0 + u_bass);
    refl = 1.0;
  }
  float mount = -0.2 + 0.18*fbm(vec2(sp.x*2.2 + u_seed*7.0, 0.5)) - 0.06*abs(sin(sp.x*1.3));
  vec3 c = nvSky(sp, vec2(uv.x, sp.y + 0.5), t);
  c = mix(c, hsv(u_hue + 0.62, 0.5, 0.012), smoothstep(0.003, 0.0, sp.y - mount));
  if (refl > 0.5) c *= 0.45*smoothstep(-0.55, lake, p.y) + 0.1;
  return c;
}` },

/* ---- Aquarium ---- */

/* Jellyfish drifting upward: the bells contract on each beat and glide, trailing glowing tentacles. */
{ name: 'Jellyfish', soft: true, energy: 0.3, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  vec3 c = mix(hsv(u_hue + 0.03, 0.85, 0.01), hsv(u_hue - 0.02, 0.75, 0.11), uv.y);
  c += hsv(u_hue - 0.04, 0.4, 1.0)*0.05*pow(0.5 + 0.5*sin(p.x*7.0 + p.y*2.0 + t*0.2), 6.0)*uv.y;
  for (int k = 0; k < 4; k++){
    float fk = float(k);
    float h = hash(vec2(fk, 1.3 + u_seed));
    float sz = 0.09 + 0.07*h;
    float cyc = fract(t*0.02*(0.7 + h) + h);
    vec2 cen = vec2(-0.7 + 1.4*fract(h*7.3 + fk*0.29) + 0.05*sin(t*0.3 + fk), -0.75 + 1.5*cyc);
    float squeeze = u_pulse*(0.6 + 0.4*h);
    vec2 q = (p - cen)/sz;
    q.x *= 1.0 + 0.25*squeeze;
    q.y *= 1.0 - 0.2*squeeze;
    float rim = -0.25 + 0.08*sin(q.x*12.0 + t*2.0);
    float dome = length(vec2(q.x, max(q.y - rim, 0.0)*1.25 + min(q.y - rim, 0.0)*4.0));
    float bell = smoothstep(1.0, 0.9, dome);
    float shell = smoothstep(0.18, 0.0, abs(dome - 0.92));
    vec3 col = hsv(u_hue + 0.85 + 0.1*fk - 0.05*u_minor, 0.55, 1.0);
    float glow = 0.6 + 0.5*u_level + 0.5*squeeze;
    c += col*(bell*(0.12 + 0.18*(1.0 - dome)) + shell*0.45)*glow;
    c += col*exp(-length(q)*1.6)*0.05*glow;
    for (int j = 0; j < 5; j++){
      float fj = float(j);
      float x0 = (fj - 2.0)*0.32;
      float yy = rim - q.y;
      float tx = x0*(1.0 + 0.1*yy) + 0.25*sin(yy*1.3 - t*1.5 + fj + fk)*min(yy, 3.0)*0.5;
      float tent = smoothstep(0.09, 0.0, abs(q.x - tx))*step(0.0, yy)*exp(-yy*0.5)*step(yy, 6.0);
      c += hsv(u_hue + 0.92 + 0.1*fk, 0.45, 1.0)*tent*0.2*glow;
    }
  }
  float mote = step(0.993, hash(floor(uv*vec2(200.0, 120.0) + vec2(0.0, -t*2.0))));
  return c + hsv(u_hue - 0.05, 0.3, 1.0)*mote*0.25;
}` },

/* A school of fish swirling in a slow ring through blue water; silver glints flash as they turn. */
{ name: 'Fish school', soft: true, energy: 0.45, code: `
vec2 fsPos(float fi, float h, float t){
  float a = t*(0.25 + 0.1*h) + fi*0.21;
  float r = 0.28 + 0.12*sin(fi*1.7 + t*0.3) + 0.06*h;
  return vec2(0.15*sin(t*0.13) + r*cos(a)*1.6, 0.05*cos(t*0.11) + r*sin(a)*0.75 + 0.05*sin(a*3.0 + fi));
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed*0.6 + u_seed*30.0;
  vec3 c = mix(hsv(u_hue + 0.03, 0.85, 0.02), hsv(u_hue - 0.03 - 0.04*u_minor, 0.7, 0.2), uv.y);
  float rays = pow(0.5 + 0.5*sin(p.x*6.0 - p.y*2.0 + 0.5*sin(u_time*0.2)), 10.0);
  c += hsv(u_hue - 0.05, 0.3, 1.0)*rays*0.08*uv.y;
  for (int i = 0; i < 40; i++){
    float fi = float(i);
    float h = hash(vec2(fi, 9.1));
    vec2 o = fsPos(fi, h, t);
    vec2 v = fsPos(fi, h, t + 0.05) - o;
    vec2 dir = normalize(v + 1e-5);
    vec2 d = p - o;
    vec2 l = vec2(dot(d, dir), dot(d, vec2(-dir.y, dir.x)));
    float s = 0.022 + 0.008*h;
    l /= s;
    float wig = 0.15*sin(l.x*3.0 - u_time*8.0*u_speed + fi);
    l.y += wig*step(l.x, 0.0);
    float body = length(vec2(l.x*0.55, l.y*1.25));
    float tail = step(l.x, -1.4)*step(-2.3, l.x)*step(abs(l.y), (-1.4 - l.x)*0.7);
    float fish = max(smoothstep(1.0, 0.85, body), tail);
    float glint = pow(abs(dir.y), 3.0)*(0.4 + 0.8*u_pulse);
    vec3 fc = mix(hsv(u_hue + 0.04, 0.6, 0.02), hsv(u_hue + 0.15*h, 0.35, 0.9), glint*smoothstep(0.9, 0.0, body));
    c = mix(c, fc, fish);
  }
  return c*(0.85 + 0.3*u_level);
}` },

/* A coral reef at dusk: mounds of coral with glowing polyps that light with the spectrum, seaweed swaying in the swell. */
{ name: 'Coral reef', soft: true, energy: 0.35, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  vec3 c = mix(hsv(u_hue + 0.03, 0.85, 0.02), hsv(u_hue - 0.03 - 0.04*u_minor, 0.7, 0.2), uv.y);
  c += hsv(u_hue - 0.05, 0.3, 1.0)*0.07*pow(0.5 + 0.5*sin((p.x - 0.3*p.y)*5.0 + 0.4*sin(t*0.3)), 8.0)*smoothstep(-0.2, 0.5, p.y);
  for (int i = 0; i < 3; i++){
    float fi = float(i);
    float sc = 1.6 + fi*0.9;
    float x = p.x*sc + fi*5.3 + u_seed*9.0;
    float top = -0.1 - fi*0.11 + 0.2*fbm(vec2(x*0.9, fi*3.0)) + 0.04*sin(x*2.3);
    float depth = 0.45 + 0.27*fi;
    if (p.y < top){
      vec2 g = vec2(x*7.0, p.y*sc*7.0);
      vec2 id = floor(g), f = fract(g) - 0.5;
      float hh = hash(id + fi);
      vec2 jit = (vec2(hash(id + 3.1), hash(id + 7.9)) - 0.5)*0.5;
      float lit = spec(0.05 + hh*0.7)*1.3*(0.6 + 0.6*u_pulse*step(0.7, hh));
      float polyp = exp(-dot(f - jit, f - jit)*30.0)*step(0.4, hh);
      float tex = noise(g*0.6);
      vec3 rock = hsv(u_hue + 0.9 + 0.15*tex + 0.1*fi, 0.55, (0.02 + 0.06*tex)*depth*1.6);
      c = rock + hsv(u_hue + 0.75 + 0.4*hh, 0.7, 1.0)*polyp*(0.15 + lit*0.6)*depth;
      c += hsv(u_hue - 0.05, 0.4, 1.0)*exp(-(top - p.y)*35.0)*0.08*depth;
    }
  }
  for (int k = 0; k < 2; k++){
    float fk = float(k);
    float fr = 7.0 + 5.0*fk;
    float cell = floor(p.x*fr + fk*0.5);
    float h = hash(vec2(cell, fk + 2.0));
    float rootY = -0.42 + 0.06*h - 0.05*fk;
    float len = 0.25 + 0.3*h;
    float yy = p.y - rootY;
    float bend = 0.06*sin(t*0.7 + h*6.0 + yy*5.0)*yy/len + 0.02*u_bass*yy;
    float lx = fract(p.x*fr + fk*0.5) - 0.5 - bend*fr;
    float w = 0.22*(1.0 - 0.7*yy/len);
    float weed = smoothstep(w, w*0.5, abs(lx))*step(0.0, yy)*step(yy, len)*step(0.35, h);
    vec3 wc = hsv(u_hue + 0.25 + 0.1*h, 0.6, (0.06 + 0.12*fk)*(0.5 + 0.8*yy/len));
    c = mix(c, wc, weed);
  }
  return c;
}` },

/* Columns of bubbles wobbling up through deep water with shafts of light from the surface; the bass sends bigger ones. */
{ name: 'Bubble rise', soft: true, energy: 0.35, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  vec3 c = mix(hsv(u_hue + 0.03, 0.85, 0.015), hsv(u_hue - 0.03 - 0.04*u_minor, 0.7, 0.18), uv.y);
  float sh = 0.0;
  for (int k = 0; k < 3; k++){
    float fk = float(k);
    sh += pow(0.5 + 0.5*sin((p.x + 0.25*p.y)*(4.0 + 2.0*fk) + fk*2.0 + sin(t*0.15 + fk)*0.8), 12.0);
  }
  c += hsv(u_hue - 0.05, 0.3, 1.0)*sh*0.07*smoothstep(-0.5, 0.5, p.y)*(0.7 + 0.5*u_level);
  for (int i = 0; i < 3; i++){
    float fi = float(i);
    float sc = 5.0 + fi*4.0;
    vec2 q = p*sc;
    q.y -= t*(0.6 + 0.25*fi)*sc*0.25;
    q.x += 0.2*sin(q.y*1.5 + fi*3.0 + t);
    vec2 id = floor(q), f = fract(q) - 0.5;
    float h = hash(id + fi*5.1);
    float r = (0.12 + 0.18*hash(id + 2.2))*(1.0 + 0.4*u_bass*step(0.6, h));
    vec2 b = f - vec2(0.15*sin(t*2.0 + h*20.0), 0.0);
    float d = length(b);
    float on = step(0.7, h);
    float ringB = smoothstep(0.05, 0.0, abs(d - r))*on;
    float hl = exp(-length(b - vec2(-0.4*r, 0.4*r))*40.0)*on;
    float depth = 0.45 + 0.3*fi;
    c += hsv(u_hue - 0.06 + 0.1*h, 0.25, 1.0)*(ringB*0.45 + hl*0.6)*depth*(0.8 + 0.3*u_pulse);
  }
  return c;
}` },

/* The deep sea: near-black water with bioluminescent creatures, lures that pulse with the beat and glowing chains drifting. */
{ name: 'Abyss lights', soft: true, energy: 0.25, code: `
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  vec3 c = hsv(u_hue + 0.03, 0.85, 0.008 + 0.012*uv.y);
  for (int i = 0; i < 4; i++){
    float fi = float(i);
    float h = hash(vec2(fi, 2.7 + u_seed));
    float ph = t*0.05*(0.6 + h) + fi*1.9;
    vec2 cen = vec2(0.75*sin(ph), 0.32*sin(t*0.07*(0.5 + h) + fi*2.6));
    float dirx = cos(ph) > 0.0 ? 1.0 : -1.0;
    vec2 lure = cen + vec2(0.09*dirx, 0.06 + 0.01*sin(t*2.0 + fi));
    float beatOn = 0.5 + 0.5*u_pulse + 0.4*spec(0.1 + 0.2*fi);
    float dl = length(p - lure);
    vec3 lc = hsv(u_hue + 0.45 + 0.12*fi - 0.05*u_minor, 0.6, 1.0);
    c += lc*(0.0003/(dl*dl + 0.0003) + 0.25*exp(-dl*10.0))*beatOn*0.6;
    vec2 b = (p - cen)*vec2(dirx, 1.0);
    float body = length(vec2(b.x*0.9, b.y*1.6)) - 0.07;
    float lit = exp(-dl*9.0)*beatOn;
    c += lc*smoothstep(0.012, 0.0, abs(body))*lit*0.5;
    float teeth = step(0.03, b.x)*step(b.x, 0.065)*smoothstep(0.004, 0.0, abs(b.y + 0.005 - 0.008*abs(sin(b.x*150.0))));
    c += vec3(1.0)*teeth*lit*0.4;
  }
  for (int k = 0; k < 2; k++){
    float fk = float(k);
    for (int j = 0; j < 14; j++){
      float fj = float(j);
      float s = fj/14.0;
      vec2 o = vec2(-0.8 + 1.6*fract(s*0.7 + t*0.01 + fk*0.5), 0.3*sin(s*5.0 + t*0.2 + fk*3.0) + (fk - 0.5)*0.4);
      float d = length(p - o);
      float wv = 0.5 + 0.5*sin(fj*0.9 - t*3.0);
      c += hsv(u_hue + 0.2 + 0.5*s, 0.7, 1.0)*(0.00008/(d*d + 0.0001))*(0.3 + wv)*(0.5 + u_level);
    }
  }
  return c;
}` },

/* A manta ray gliding slowly overhead through shafts of light, wings beating to the bar, silhouetted against the surface. */
{ name: 'Manta glide', soft: true, energy: 0.3, code: `
float mgShape(vec2 q, float flap){
  float u = abs(q.x)/(0.7*(0.85 + 0.15*flap));
  float x = abs(q.x);
  float y = q.y;
  float front = 0.18 - 0.38*u*u;
  float back = -0.2 + 0.42*u - 0.22*u*u;
  float wing = step(u, 1.0)*smoothstep(-0.006, 0.006, front - y)*smoothstep(-0.006, 0.006, y - back);
  float tail = step(abs(q.x), 0.006)*step(q.y, -0.1)*step(-0.6, q.y);
  float horn = smoothstep(0.022, 0.012, length(vec2(x - 0.07, (q.y - 0.17)*0.5)));
  return max(max(wing, tail), horn);
}
vec3 scene(vec2 p, vec2 uv){
  float t = u_time*u_speed;
  vec3 c = mix(hsv(u_hue + 0.03, 0.85, 0.02), hsv(u_hue - 0.04 - 0.04*u_minor, 0.6, 0.32), smoothstep(-0.5, 0.5, p.y));
  float sh = pow(0.5 + 0.5*sin((p.x - 0.35*p.y)*7.0 + 0.6*sin(t*0.2)), 9.0) + 0.6*pow(0.5 + 0.5*sin((p.x - 0.3*p.y)*13.0 + 2.0 + t*0.1), 14.0);
  c += hsv(u_hue - 0.05, 0.3, 1.0)*sh*0.1*smoothstep(-0.6, 0.5, p.y)*(0.7 + 0.4*u_level);
  float surf = noise(vec2(p.x*8.0 + t*0.3, t*0.2))*smoothstep(0.35, 0.5, p.y);
  c += hsv(u_hue - 0.05, 0.25, 1.0)*surf*0.15;
  float lap = fract(t*0.025 + u_seed);
  vec2 cen = vec2(-1.1 + 2.2*lap, 0.05 + 0.12*sin(lap*6.2831));
  float flap = 0.7*sin(t*1.2 + u_beat*0.3927) + 0.3*u_pulse;
  vec2 q = rot(-1.5708 + 0.15*sin(lap*6.2831))*(p - cen)/0.42;
  float m = mgShape(q, flap);
  vec3 body = hsv(u_hue + 0.04, 0.7, 0.01) + hsv(u_hue, 0.4, 1.0)*0.03*sh;
  c = mix(c, body, m);
  vec2 mq = p + vec2(0.02*sin(p.y*30.0 + t), 0.0);
  float mote = step(0.992, hash(floor(mq*110.0 + vec2(t*0.5, 0.0))));
  c += hsv(u_hue - 0.05, 0.2, 1.0)*mote*0.15;
  return c;
}` },

]);
})(typeof window !== 'undefined' ? window : globalThis);
