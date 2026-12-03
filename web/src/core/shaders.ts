// GLSL for the Living Core. Geometry is computed on the GPU from per-line parameters, so the field can
// breathe, drift and react every frame without touching buffers.

const COMMON = /* glsl */ `#version 300 es
precision highp float;
uniform vec2 uRes;      // render target size (px)
uniform vec2 uCenter;   // core centre (px, y down)
uniform float uR;       // shell radius (px)
uniform float uStretch; // horizontal stretch of the shell
uniform float uTime, uSpin, uFlow, uTurb, uSpread, uRipple, uPulse, uLevel, uBright, uAmber, uOpen, uHeart, uHeartScale;

float hash11(float n) { return fract(sin(n * 12.9898) * 43758.5453); }
float hash13(vec3 p) { p = fract(p * 0.1031); p += dot(p, p.zyx + 31.32); return fract((p.x + p.y) * p.z); }
float vnoise(vec3 x) {
  vec3 i = floor(x), f = fract(x);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(mix(hash13(i), hash13(i + vec3(1, 0, 0)), f.x), mix(hash13(i + vec3(0, 1, 0)), hash13(i + vec3(1, 1, 0)), f.x), f.y),
             mix(mix(hash13(i + vec3(0, 0, 1)), hash13(i + vec3(1, 0, 1)), f.x), mix(hash13(i + vec3(0, 1, 1)), hash13(i + vec3(1, 1, 1)), f.x), f.y), f.z);
}

const vec3 CYAN = vec3(0.24, 0.76, 1.00);
const vec3 ICE = vec3(0.70, 0.93, 1.00);
const vec3 AMBER = vec3(1.00, 0.60, 0.20);

// A point on field line (family, phi, radius jitter) at t in 0..1 from pole to pole.
vec3 fieldPoint(float fam, float phi, float rj, float seed, float t) {
  float th = clamp(t, 0.0, 1.0) * 3.14159265;
  float ph = phi + uSpin * (fam > 0.5 ? -0.8 : 1.0) + 0.18 * sin(uTime * 0.07 + seed * 6.2831);
  vec3 p = fam < 0.5 ? vec3(sin(th) * cos(ph), cos(th), sin(th) * sin(ph))
                     : vec3(cos(th), sin(th) * cos(ph), sin(th) * sin(ph));
  float n = vnoise(p * 2.4 + vec3(seed * 7.1, uTime * 0.11, seed * 3.7)) - 0.5;
  float wave = sin(th * 7.0 + uTime * 7.0 + seed * 19.0) * uLevel * uPulse;
  float ripple = sin(th * 10.0 + ph * 3.0 + uTime * 2.2) * uRipple;
  float r = 1.0 + (rj - 1.0) * uSpread + n * 0.12 * uTurb + wave * 0.04 + ripple * 0.022;
  return p * r;
}

vec4 toClip(vec2 unit) {
  vec2 s = uCenter + vec2(unit.x * uStretch, -unit.y) * uR;
  return vec4(s.x / uRes.x * 2.0 - 1.0, 1.0 - s.y / uRes.y * 2.0, 0.0, 1.0);
}

// Bright on the shell's silhouette and where lines converge; dark in the interior, where the reading happens.
float shellLight(vec3 p) {
  float rr = clamp(length(p.xy), 0.0, 1.2);
  return 0.025 + pow(min(rr, 1.0), 4.6) * 0.975;
}
`;

export const SHELL_VS = COMMON + /* glsl */ `
layout(location = 0) in float aT;
layout(location = 1) in vec4 aLine; // family, phi, radius jitter, weight
layout(location = 2) in float aSeed;
out vec3 vColor;
void main() {
  vec3 p = fieldPoint(aLine.x, aLine.y, aLine.z, aSeed, aT);
  gl_Position = toClip(p.xy);
  float back = p.z < 0.0 ? 0.55 : 1.0;
  float amberLine = step(hash11(aSeed * 91.7), uAmber * 0.5);
  vec3 c = mix(CYAN, ICE, hash11(aSeed * 13.3) * 0.6);
  float light = shellLight(p);
  light = mix(light, max(light, uAmber * (0.3 + 0.3 * (1.0 - abs(p.z)))), amberLine);
  vColor = mix(c, AMBER, amberLine) * light * back * aLine.w * uBright;
}`;

// Open filaments: field lines leaving the shell (negative length = an inward plume at a pole).
const FILAMENT = /* glsl */ `
vec2 filament(vec4 fil, float seed, float t, out float plume) {
  plume = step(fil.z, 0.0);
  float a = fil.x;
  vec2 node = vec2(cos(a), sin(a));
  float oa = a + fil.y;
  vec2 dir = vec2(cos(oa), sin(oa));
  float len = abs(fil.z) * (plume > 0.5 ? mix(0.55, 1.0, uOpen) : uOpen);
  vec2 end = node + dir * len;
  vec2 ctrl = node + dir * len * 0.45 + vec2(-dir.y, dir.x) * fil.w * len;
  vec2 q = mix(mix(node, ctrl, t), mix(ctrl, end, t), t);
  q += (vec2(vnoise(vec3(q * 3.0, uTime * 0.2 + seed)), vnoise(vec3(q * 3.0 + 9.0, uTime * 0.2 + seed))) - 0.5) * 0.05 * uTurb * t;
  return q;
}
`;

export const OPEN_VS = COMMON + FILAMENT + /* glsl */ `
layout(location = 0) in float aT;
layout(location = 1) in vec4 aFil; // origin angle on the shell, outward angle offset, length, bend
layout(location = 2) in float aSeed;
out vec3 vColor;
void main() {
  float plume;
  vec2 q = filament(aFil, aSeed, aT, plume);
  gl_Position = toClip(q);
  float fade = pow(1.0 - aT, plume > 0.5 ? 1.0 : 1.35) * (plume > 0.5 ? 1.0 : smoothstep(0.0, 0.08, uOpen));
  float w = 0.35 + 0.65 * hash11(aSeed * 3.1);
  vColor = mix(CYAN, ICE, plume > 0.5 ? 0.8 : 0.35) * fade * w * uBright * (plume > 0.5 ? 8.0 : 2.1);
}`;

export const OPEN_PARTICLE_VS = COMMON + FILAMENT + /* glsl */ `
layout(location = 0) in vec4 aFil;
layout(location = 1) in vec4 aMove; // phase, speed, size, seed
out vec3 vColor;
void main() {
  float t = fract(aMove.x + uFlow * aMove.y * 1.6);
  float plume;
  vec2 q = filament(aFil, aMove.w, t, plume);
  gl_Position = toClip(q);
  float tw = 0.6 + 0.4 * sin(uTime * (2.0 + aMove.w) + aMove.w * 31.0);
  gl_PointSize = aMove.z * clamp(uR / 420.0, 0.45, 2.4);
  float vis = (plume > 0.5 ? 0.7 : 1.0) * smoothstep(0.0, 0.1, uOpen) * pow(1.0 - t, 0.8);
  vColor = ICE * vis * tw * uBright * 2.2;
}`;

export const HEART_VS = COMMON + /* glsl */ `
layout(location = 0) in float aT;
layout(location = 1) in vec3 aRay; // angle, length, weight
layout(location = 2) in float aSeed;
out vec3 vColor;
void main() {
  float wob = 0.06 * sin(uTime * 0.8 + aSeed * 30.0);
  float reach = mix(1.0, 1.45, uAmber);
  vec2 q = vec2(cos(aRay.x + wob), sin(aRay.x + wob)) * aT * min(aRay.y * reach, 0.94) * uHeartScale * (1.0 + 0.08 * uLevel * uPulse);
  gl_Position = toClip(q);
  vec3 c = mix(ICE, AMBER, clamp(uAmber * 1.2, 0.0, 1.0));
  vColor = c * pow(1.0 - aT, mix(2.2, 0.9, uAmber)) * aRay.z * uHeart * uBright * mix(1.0, 1.6, uAmber);
}`;

export const PARTICLE_VS = COMMON + /* glsl */ `
layout(location = 0) in vec4 aLine;  // family, phi, radius jitter, phase
layout(location = 1) in vec3 aMove;  // speed, size, seed
out vec3 vColor;
void main() {
  float t = fract(aLine.w + uFlow * aMove.x);
  vec3 p = fieldPoint(aLine.x, aLine.y, aLine.z, aMove.z, t);
  gl_Position = toClip(p.xy);
  float tw = 0.55 + 0.45 * sin(uTime * (1.5 + aMove.z * 3.0) + aMove.z * 40.0);
  float light = shellLight(p) * (p.z < 0.0 ? 0.45 : 1.0);
  gl_PointSize = aMove.y * (0.7 + 0.6 * light) * clamp(uR / 420.0, 0.45, 2.4);
  float amberDot = step(hash11(aMove.z * 51.3), uAmber * 0.5);
  vColor = mix(ICE, AMBER, amberDot) * light * tw * uBright * 2.6;
}`;

export const LINE_FS = /* glsl */ `#version 300 es
precision mediump float;
in vec3 vColor;
uniform float uGain;
out vec4 o;
void main() { o = vec4(vColor * uGain, 1.0); }`;

export const POINT_FS = /* glsl */ `#version 300 es
precision mediump float;
in vec3 vColor;
uniform float uGain;
out vec4 o;
void main() {
  vec2 d = gl_PointCoord - 0.5;
  float a = smoothstep(0.5, 0.0, length(d));
  o = vec4(vColor * a * uGain, 1.0);
}`;

// Full-screen triangle; no vertex buffer needed.
export const QUAD_VS = /* glsl */ `#version 300 es
out vec2 vUv;
void main() {
  vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
  vUv = p;
  gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}`;

export const COPY_FS = /* glsl */ `#version 300 es
precision mediump float;
in vec2 vUv;
uniform sampler2D uTex;
out vec4 o;
void main() { o = texture(uTex, vUv); }`;

export const BLUR_FS = /* glsl */ `#version 300 es
precision mediump float;
in vec2 vUv;
uniform sampler2D uTex;
uniform vec2 uDir; // one texel along the blur axis
out vec4 o;
void main() {
  vec4 c = texture(uTex, vUv) * 0.2270270270;
  c += (texture(uTex, vUv + uDir * 1.3846153846) + texture(uTex, vUv - uDir * 1.3846153846)) * 0.3162162162;
  c += (texture(uTex, vUv + uDir * 3.2307692308) + texture(uTex, vUv - uDir * 3.2307692308)) * 0.0702702703;
  o = c;
}`;

export const COMPOSITE_FS = /* glsl */ `#version 300 es
precision highp float;
in vec2 vUv;
uniform sampler2D uScene, uBloom;
uniform vec2 uRes;
uniform vec3 uGround;
uniform float uExposure, uBloomGain, uDesat, uCoral, uTime, uDim;
uniform vec2 uFade; // light fades out between these y positions (px from the top); x = 0 means no fade
out vec4 o;
float h(float n) { return fract(sin(n * 78.233) * 43758.5453); }
void main() {
  vec3 hdr = texture(uScene, vUv).rgb * uExposure + texture(uBloom, vUv).rgb * uBloomGain;
  // Hue-preserving tone curve, partly mixed with per-channel saturation: the brightest light reads as icy
  // cyan-white, never a blown-out white.
  float m = max(max(hdr.r, hdr.g), max(hdr.b, 1e-4));
  vec3 keep = hdr * (1.0 - exp(-m)) / m;
  vec3 light = mix(keep, 1.0 - exp(-hdr), 0.5);
  float l = dot(light, vec3(0.299, 0.587, 0.114));
  light = mix(light, vec3(l) * vec3(0.72, 0.82, 0.92), uDesat * 0.85);
  float flick = 0.6 + 0.4 * sin(uTime * 41.0) * sin(uTime * 23.0);
  light = mix(light, light * vec3(1.55, 0.55, 0.45), uCoral * 0.7 * flick);
  light *= uDim;
  if (uFade.x > 0.0) light *= 1.0 - smoothstep(uFade.x, uFade.y, uRes.y - gl_FragCoord.y);
  // The ground: a charcoal continuum with faint vertical spectral banding and a soft vignette.
  float x = gl_FragCoord.x;
  float band = (h(floor(x * 0.5)) - 0.5) * 0.006 + sin(vUv.x * 310.0 + 1.7) * 0.0018;
  vec2 c = (vUv - 0.5) * vec2(uRes.x / uRes.y, 1.0);
  float vig = smoothstep(1.25, 0.15, length(c));
  vec3 ground = uGround * mix(0.78, 1.0, vig) + band;
  o = vec4(ground + light, 1.0);
}`;
