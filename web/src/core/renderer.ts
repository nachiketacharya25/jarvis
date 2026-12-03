// WebGL2 renderer for the Living Core: additive hairline geometry → bloom → tone-mapped composite on the ground.
import type { Params } from "./coreState";
import * as S from "./shaders";

export type Frame = Params & {
  time: number;
  spinAngle: number;
  flowTime: number;
  level: number;
  cx: number; // CSS px
  cy: number;
  r: number;
  stretch: number;
  heartScale: number;
  dim: number;
  fadeY: number; // CSS px from the top; light fades out below it (0 = no fade)
};

const SHELL_V = 230; // meridians around the vertical axis
const SHELL_H = 170; // meridians around the horizontal axis
const SEG = 112;
const OPEN = 420;
const OPEN_SEG = 40;
const HEART = 220;
const HEART_SEG = 14;
const PARTICLES = 1600;
const OPEN_PARTICLES = 900;

function rng(seed: number) {
  return () => {
    seed |= 0; seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

type Target = { fb: WebGLFramebuffer; tex: WebGLTexture; w: number; h: number };

export class CoreRenderer {
  private gl: WebGL2RenderingContext;
  private progs: Record<string, WebGLProgram> = {};
  private loc: Record<string, Record<string, WebGLUniformLocation | null>> = {};
  private vaos: Record<string, WebGLVertexArrayObject> = {};
  private scene!: Target;
  private bloomA!: Target;
  private bloomB!: Target;
  private float: boolean;
  width = 0;
  height = 0;
  private cssW = 0;
  private cssH = 0;
  private scale = 1;

  static create(canvas: HTMLCanvasElement): CoreRenderer | null {
    const gl = canvas.getContext("webgl2", { antialias: false, alpha: false, depth: false, stencil: false, premultipliedAlpha: false, powerPreference: "default" });
    if (!gl) return null;
    try { return new CoreRenderer(gl); } catch (err) { console.warn("Living Core: WebGL setup failed", err); return null; }
  }

  private constructor(gl: WebGL2RenderingContext) {
    this.gl = gl;
    this.float = !!gl.getExtension("EXT_color_buffer_float") || !!gl.getExtension("EXT_color_buffer_half_float");
    const lineU = ["uRes", "uCenter", "uR", "uStretch", "uTime", "uSpin", "uFlow", "uTurb", "uSpread", "uRipple", "uPulse", "uLevel", "uBright", "uAmber", "uOpen", "uHeart", "uHeartScale", "uGain"];
    this.program("shell", S.SHELL_VS, S.LINE_FS, lineU);
    this.program("open", S.OPEN_VS, S.LINE_FS, lineU);
    this.program("heart", S.HEART_VS, S.LINE_FS, lineU);
    this.program("particles", S.PARTICLE_VS, S.POINT_FS, lineU);
    this.program("openParticles", S.OPEN_PARTICLE_VS, S.POINT_FS, lineU);
    this.program("copy", S.QUAD_VS, S.COPY_FS, ["uTex"]);
    this.program("blur", S.QUAD_VS, S.BLUR_FS, ["uTex", "uDir"]);
    this.program("composite", S.QUAD_VS, S.COMPOSITE_FS, ["uScene", "uBloom", "uRes", "uGround", "uExposure", "uBloomGain", "uDesat", "uCoral", "uTime", "uDim", "uFade"]);
    this.buildGeometry();
    this.vaos.quad = gl.createVertexArray()!;
  }

  private program(name: string, vs: string, fs: string, uniforms: string[]) {
    const gl = this.gl;
    const sh = (type: number, src: string) => {
      const s = gl.createShader(type)!;
      gl.shaderSource(s, src);
      gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(`${name}: ${gl.getShaderInfoLog(s)}`);
      return s;
    };
    const p = gl.createProgram()!;
    gl.attachShader(p, sh(gl.VERTEX_SHADER, vs));
    gl.attachShader(p, sh(gl.FRAGMENT_SHADER, fs));
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(`${name}: ${gl.getProgramInfoLog(p)}`);
    this.progs[name] = p;
    this.loc[name] = Object.fromEntries(uniforms.map((u) => [u, gl.getUniformLocation(p, u)]));
  }

  private buffer(data: Float32Array) {
    const gl = this.gl;
    const b = gl.createBuffer()!;
    gl.bindBuffer(gl.ARRAY_BUFFER, b);
    gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
    return b;
  }

  private attr(loc: number, size: number, stride: number, offset: number, divisor = 0) {
    const gl = this.gl;
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, size, gl.FLOAT, false, stride * 4, offset * 4);
    gl.vertexAttribDivisor(loc, divisor);
  }

  private strip(name: string, segs: number, inst: Float32Array, instSize: number) {
    const gl = this.gl;
    const t = new Float32Array(segs + 1).map((_, i) => i / segs);
    const vao = gl.createVertexArray()!;
    gl.bindVertexArray(vao);
    this.buffer(t);
    this.attr(0, 1, 1, 0);
    this.buffer(inst);
    const stride = instSize + 1; // params + seed
    this.attr(1, instSize, stride, 0, 1);
    this.attr(2, 1, stride, instSize, 1);
    gl.bindVertexArray(null);
    this.vaos[name] = vao;
  }

  private buildGeometry() {
    const r = rng(20261006);
    // Shell meridians: family 0 (vertical axis) and 1 (horizontal axis).
    const shell: number[] = [];
    for (let i = 0; i < SHELL_V + SHELL_H; i++) {
      const fam = i < SHELL_V ? 0 : 1;
      shell.push(fam, r() * Math.PI * 2, 0.975 + r() * 0.05, 0.35 + r() * 0.65, r() * 100);
    }
    this.strip("shell", SEG, new Float32Array(shell), 4);

    // Field lines: plumes fanning inward from the poles, and lines fanning outward from the equatorial nodes and the
    // poles. Each curves away from its own axis (bend follows the fan angle), so the field spreads and never tangles.
    const open: number[] = [];
    for (let i = 0; i < OPEN; i++) {
      const pick = r();
      if (pick < 0.32) {
        const a = (r() < 0.5 ? 0.5 : 1.5) * Math.PI + (r() - 0.5) * 0.22;
        open.push(a, Math.PI + (r() - 0.5) * 1.1, -(0.2 + r() * 0.4), (r() - 0.5) * 0.3, r() * 100);
      } else if (pick < 0.74) {
        const a = (r() < 0.5 ? 0 : Math.PI) + (r() - 0.5) * 0.2;
        const fan = (r() - 0.5) * 2.8;
        open.push(a, fan, 0.35 + r() * r() * 1.6, fan * (0.28 + r() * 0.26), r() * 100);
      } else {
        const a = (r() < 0.5 ? 0.5 : 1.5) * Math.PI + (r() - 0.5) * 0.3;
        const fan = (r() - 0.5) * 2.6;
        open.push(a, fan, 0.3 + r() * r() * 1.4, fan * (0.3 + r() * 0.3), r() * 100);
      }
    }
    this.strip("open", OPEN_SEG, new Float32Array(open), 4);
    const op: number[] = [];
    for (let i = 0; i < OPEN_PARTICLES; i++) {
      const j = Math.floor(r() * OPEN) * 5;
      op.push(open[j], open[j + 1], open[j + 2], open[j + 3], r(), 0.05 + r() * 0.2, 1.4 + r() * r() * 3.4, r() * 100);
    }
    {
      const gl = this.gl;
      const vao = gl.createVertexArray()!;
      gl.bindVertexArray(vao);
      this.buffer(new Float32Array(op));
      this.attr(0, 4, 8, 0);
      this.attr(1, 4, 8, 4);
      gl.bindVertexArray(null);
      this.vaos.openParticles = vao;
    }

    const heart: number[] = [];
    for (let i = 0; i < HEART; i++) heart.push(r() * Math.PI * 2, 0.15 + r() * r() * 0.55, 0.3 + r() * 0.7, r() * 100);
    this.strip("heart", HEART_SEG, new Float32Array(heart), 3);

    const parts: number[] = [];
    for (let i = 0; i < PARTICLES; i++) {
      parts.push(r() < 0.55 ? 0 : 1, r() * Math.PI * 2, 0.97 + r() * 0.06, r(), 0.04 + r() * 0.16, 1.3 + r() * r() * 3.2, r() * 100);
    }
    const gl = this.gl;
    const vao = gl.createVertexArray()!;
    gl.bindVertexArray(vao);
    this.buffer(new Float32Array(parts));
    this.attr(0, 4, 7, 0);
    this.attr(1, 3, 7, 4);
    gl.bindVertexArray(null);
    this.vaos.particles = vao;
  }

  private target(w: number, h: number, old?: Target): Target {
    const gl = this.gl;
    if (old) { gl.deleteFramebuffer(old.fb); gl.deleteTexture(old.tex); }
    const tex = gl.createTexture()!;
    gl.bindTexture(gl.TEXTURE_2D, tex);
    if (this.float) gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, w, h, 0, gl.RGBA, gl.HALF_FLOAT, null);
    else gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    const fb = gl.createFramebuffer()!;
    gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
    if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE && this.float) {
      this.float = false; // half-float not renderable here: fall back to 8-bit
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      gl.deleteFramebuffer(fb); gl.deleteTexture(tex);
      return this.target(w, h);
    }
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    return { fb, tex, w, h };
  }

  /** cssW/cssH: canvas size in CSS px. The backing store renders at a capped DPR × render scale. */
  resize(cssW: number, cssH: number, dpr: number, renderScale = 0.8) {
    const canvas = this.gl.canvas as HTMLCanvasElement;
    this.scale = Math.min(dpr, 2) * renderScale;
    const w = Math.max(2, Math.round(cssW * this.scale));
    const h = Math.max(2, Math.round(cssH * this.scale));
    if (w === this.width && h === this.height) return;
    this.width = w; this.height = h; this.cssW = cssW; this.cssH = cssH;
    canvas.width = w; canvas.height = h;
    this.scene = this.target(w, h, this.scene);
    const bw = Math.max(2, Math.round(w / 4)), bh = Math.max(2, Math.round(h / 4));
    this.bloomA = this.target(bw, bh, this.bloomA);
    this.bloomB = this.target(bw, bh, this.bloomB);
  }

  render(f: Frame) {
    const gl = this.gl;
    if (!this.width) return;
    const s = this.scale;
    // 1. Light: additive hairlines into the scene target.
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.scene.fb);
    gl.viewport(0, 0, this.width, this.height);
    gl.clearColor(0, 0, 0, 1);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE);
    const lineGain = this.float ? 0.34 : 0.22;
    const set = (name: string, gain: number) => {
      const L = this.loc[name];
      gl.useProgram(this.progs[name]);
      gl.uniform2f(L.uRes, this.width, this.height);
      gl.uniform2f(L.uCenter, f.cx * s, f.cy * s);
      gl.uniform1f(L.uR, f.r * s);
      gl.uniform1f(L.uStretch, f.stretch);
      gl.uniform1f(L.uTime, f.time);
      gl.uniform1f(L.uSpin, f.spinAngle);
      gl.uniform1f(L.uFlow, f.flowTime);
      gl.uniform1f(L.uTurb, f.turb);
      gl.uniform1f(L.uSpread, f.spread);
      gl.uniform1f(L.uRipple, f.ripple);
      gl.uniform1f(L.uPulse, f.pulse);
      gl.uniform1f(L.uLevel, f.level);
      gl.uniform1f(L.uBright, f.bright);
      gl.uniform1f(L.uAmber, f.amber);
      gl.uniform1f(L.uOpen, f.open);
      gl.uniform1f(L.uHeart, f.heart);
      gl.uniform1f(L.uHeartScale, f.heartScale);
      gl.uniform1f(L.uGain, gain);
    };
    set("shell", lineGain);
    gl.bindVertexArray(this.vaos.shell);
    gl.drawArraysInstanced(gl.LINE_STRIP, 0, SEG + 1, SHELL_V + SHELL_H);
    if (f.open > 0.01) {
      set("open", lineGain * 1.15);
      gl.bindVertexArray(this.vaos.open);
      gl.drawArraysInstanced(gl.LINE_STRIP, 0, OPEN_SEG + 1, OPEN);
    }
    if (f.heart > 0.01) {
      set("heart", lineGain * 1.1);
      gl.bindVertexArray(this.vaos.heart);
      gl.drawArraysInstanced(gl.LINE_STRIP, 0, HEART_SEG + 1, HEART);
    }
    set("particles", 0.9);
    gl.bindVertexArray(this.vaos.particles);
    gl.drawArrays(gl.POINTS, 0, PARTICLES);
    if (f.open > 0.01) {
      set("openParticles", 0.9);
      gl.bindVertexArray(this.vaos.openParticles);
      gl.drawArrays(gl.POINTS, 0, OPEN_PARTICLES);
    }
    gl.disable(gl.BLEND);

    // 2. Bloom: quarter-res copy, two separable blur passes.
    gl.bindVertexArray(this.vaos.quad);
    const pass = (prog: string, src: WebGLTexture, dst: Target, dir?: [number, number]) => {
      gl.bindFramebuffer(gl.FRAMEBUFFER, dst.fb);
      gl.viewport(0, 0, dst.w, dst.h);
      gl.useProgram(this.progs[prog]);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, src);
      gl.uniform1i(this.loc[prog].uTex, 0);
      if (dir) gl.uniform2f(this.loc[prog].uDir, dir[0] / dst.w, dir[1] / dst.h);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    };
    pass("copy", this.scene.tex, this.bloomA);
    for (let i = 0; i < 2; i++) {
      pass("blur", this.bloomA.tex, this.bloomB, [1.1, 0]);
      pass("blur", this.bloomB.tex, this.bloomA, [0, 1.1]);
    }

    // 3. Composite onto the ground.
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, this.width, this.height);
    const C = this.loc.composite;
    gl.useProgram(this.progs.composite);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, this.scene.tex);
    gl.uniform1i(C.uScene, 0);
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, this.bloomA.tex);
    gl.uniform1i(C.uBloom, 1);
    gl.uniform2f(C.uRes, this.width, this.height);
    gl.uniform3f(C.uGround, 0.024, 0.082, 0.126);
    gl.uniform1f(C.uExposure, 3.0);
    gl.uniform1f(C.uBloomGain, 2.1);
    gl.uniform1f(C.uDesat, f.desat);
    gl.uniform1f(C.uCoral, f.coral);
    gl.uniform1f(C.uTime, f.time);
    gl.uniform1f(C.uDim, f.dim);
    gl.uniform2f(C.uFade, f.fadeY * s, (f.fadeY + 40) * s);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    gl.bindVertexArray(null);
  }

  get cssSize() { return [this.cssW, this.cssH] as const; }

  /** Stop using the context. It isn't force-lost: React StrictMode remounts reuse the same canvas. */
  dispose() {
    this.width = 0;
  }
}
