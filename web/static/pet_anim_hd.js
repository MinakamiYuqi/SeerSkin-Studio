/* SeerSkin Studio - HD WebGL FTRuntime Renderer, Spine 4.0 Mipmap Booster & Pet GIF/PNG Exporter */
(function () {
  "use strict";

  function isPowerOf2(v) {
    return v > 0 && (v & (v - 1)) === 0;
  }

  function getRenderScale() {
    const dpr = window.devicePixelRatio || 1;
    // Enforce >= 2x internal supersampling even on 100% 1080p displays for razor-sharp edges
    return Math.min(3.0, Math.max(dpr, 2.0));
  }

  /** Enable trilinear mipmaps + anisotropic filtering on any Spine 4.0 GLTexture after page.setTexture(). */
  function boostSpineTexture(gl, spineTex, img) {
    if (!gl || !spineTex || !spineTex.texture) return false;
    const isWebGL2 = typeof WebGL2RenderingContext !== "undefined" && gl instanceof WebGL2RenderingContext;
    const w = (img && (img.naturalWidth || img.width)) || 0;
    const h = (img && (img.naturalHeight || img.height)) || 0;
    const canMip = isWebGL2 || (isPowerOf2(w) && isPowerOf2(h));
    gl.bindTexture(gl.TEXTURE_2D, spineTex.texture);
    if (canMip) {
      try {
        gl.generateMipmap(gl.TEXTURE_2D);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
      } catch (_) {
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      }
    } else {
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    }
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    const aniso =
      gl.getExtension("EXT_texture_filter_anisotropic") ||
      gl.getExtension("MOZ_EXT_texture_filter_anisotropic") ||
      gl.getExtension("WEBKIT_EXT_texture_filter_anisotropic");
    if (aniso) {
      const maxA = Math.min(16, gl.getParameter(aniso.MAX_TEXTURE_MAX_ANISOTROPY_EXT) || 1);
      if (maxA > 1) {
        gl.texParameterf(gl.TEXTURE_2D, aniso.TEXTURE_MAX_ANISOTROPY_EXT, maxA);
      }
    }
    return canMip;
  }

  // =========================================================================
  // WebGL GPU FTRuntime SwfClipAsset Renderer
  // Matches Unity in-game pipeline: native 4K/8K atlas + trilinear mipmaps +
  // 16x anisotropic filtering + MSAA + Stencil Mask + MulColors/AddColors!
  // =========================================================================
  const FT_VS = `
    attribute vec2 a_pos;
    attribute vec2 a_uv;
    attribute vec4 a_mul;
    attribute vec3 a_add;
    uniform vec2 u_res;
    uniform vec3 u_cam; // (scale, camX, camY)
    varying vec2 v_uv;
    varying vec4 v_mul;
    varying vec3 v_add;
    void main() {
      float px = a_pos.x * u_cam.x + u_cam.y;
      float py = -a_pos.y * u_cam.x + u_cam.z;
      float nx = (px / u_res.x) * 2.0 - 1.0;
      float ny = 1.0 - (py / u_res.y) * 2.0;
      gl_Position = vec4(nx, ny, 0.0, 1.0);
      v_uv = a_uv;
      v_mul = a_mul;
      v_add = a_add;
    }
  `;

  const FT_FS = `
    precision highp float;
    uniform sampler2D u_tex;
    uniform int u_isMask;
    varying vec2 v_uv;
    varying vec4 v_mul;
    varying vec3 v_add;
    void main() {
      vec4 tex = texture2D(u_tex, v_uv);
      if (u_isMask == 1) {
        if (tex.a < 0.02) discard;
        gl_FragColor = vec4(1.0);
        return;
      }
      float a = clamp(tex.a * v_mul.a, 0.0, 1.0);
      if (a <= 0.002) discard;
      vec3 rgb = clamp(tex.rgb * v_mul.rgb + v_add, 0.0, 1.0);
      gl_FragColor = vec4(rgb * a, a);
    }
  `;

  const FLOATS_PER_VERT = 11; // pos(2) + uv(2) + mul(4) + add(3)
  const VERTS_PER_QUAD = 6;
  const FLOATS_PER_QUAD = FLOATS_PER_VERT * VERTS_PER_QUAD;

  class FTRuntimeWebGLRenderer {
    constructor(canvas) {
      this.canvas = canvas;
      this.gl = null;
      this.isWebGL2 = false;
      this.program = null;
      this.vbo = null;
      this.tex = null;
      this.texW = 0;
      this.texH = 0;
      this.maxTextureSize = 4096;
      this.anisoExt = null;
      this.maxAniso = 0;
      this.blendMinMax = null;
      this.hasMipmaps = false;
      this.loc = {};
      this.vertBuf = new Float32Array(256 * FLOATS_PER_QUAD);
      this.ready = this._init();
    }

    _compile(gl, type, src) {
      const sh = gl.createShader(type);
      gl.shaderSource(sh, src);
      gl.compileShader(sh);
      if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
        const err = gl.getShaderInfoLog(sh);
        gl.deleteShader(sh);
        throw new Error("Shader compile error: " + err);
      }
      return sh;
    }

    _init() {
      if (!this.canvas) return false;
      const opts = {
        alpha: true,
        premultipliedAlpha: true,
        antialias: true,
        stencil: true,
        preserveDrawingBuffer: true,
        powerPreference: "high-performance",
      };
      let gl = this.canvas.getContext("webgl2", opts);
      if (gl) {
        this.isWebGL2 = true;
      } else {
        gl = this.canvas.getContext("webgl", opts) || this.canvas.getContext("experimental-webgl", opts);
      }
      if (!gl) return false;
      this.gl = gl;
      this.maxTextureSize = gl.getParameter(gl.MAX_TEXTURE_SIZE) || 4096;
      this.anisoExt =
        gl.getExtension("EXT_texture_filter_anisotropic") ||
        gl.getExtension("MOZ_EXT_texture_filter_anisotropic") ||
        gl.getExtension("WEBKIT_EXT_texture_filter_anisotropic");
      this.maxAniso = this.anisoExt
        ? Math.min(16, gl.getParameter(this.anisoExt.MAX_TEXTURE_MAX_ANISOTROPY_EXT) || 0)
        : 0;
      this.blendMinMax = this.isWebGL2
        ? { MIN_EXT: gl.MIN, MAX_EXT: gl.MAX }
        : gl.getExtension("EXT_blend_minmax");

      try {
        const vs = this._compile(gl, gl.VERTEX_SHADER, FT_VS);
        const fs = this._compile(gl, gl.FRAGMENT_SHADER, FT_FS);
        const prog = gl.createProgram();
        gl.attachShader(prog, vs);
        gl.attachShader(prog, fs);
        gl.linkProgram(prog);
        if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
          throw new Error(gl.getProgramInfoLog(prog));
        }
        gl.deleteShader(vs);
        gl.deleteShader(fs);
        this.program = prog;
        this.vbo = gl.createBuffer();
        this.loc = {
          a_pos: gl.getAttribLocation(prog, "a_pos"),
          a_uv: gl.getAttribLocation(prog, "a_uv"),
          a_mul: gl.getAttribLocation(prog, "a_mul"),
          a_add: gl.getAttribLocation(prog, "a_add"),
          u_res: gl.getUniformLocation(prog, "u_res"),
          u_cam: gl.getUniformLocation(prog, "u_cam"),
          u_tex: gl.getUniformLocation(prog, "u_tex"),
          u_isMask: gl.getUniformLocation(prog, "u_isMask"),
        };
        return true;
      } catch (e) {
        console.warn("[PetAnimHD] WebGL init failed, falling back to 2D Canvas:", e);
        this.gl = null;
        return false;
      }
    }

    uploadAtlas(img) {
      if (!this.gl || !img) return false;
      const gl = this.gl;
      if (this.tex) {
        gl.deleteTexture(this.tex);
        this.tex = null;
      }
      const tex = gl.createTexture();
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
      gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);

      const w = img.naturalWidth || img.width;
      const h = img.naturalHeight || img.height;
      this.texW = w;
      this.texH = h;
      const canMip = this.isWebGL2 || (isPowerOf2(w) && isPowerOf2(h));
      this.hasMipmaps = false;
      if (canMip) {
        try {
          gl.generateMipmap(gl.TEXTURE_2D);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
          this.hasMipmaps = true;
        } catch (_) {
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        }
      } else {
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      }
      if (this.anisoExt && this.maxAniso > 1) {
        gl.texParameterf(gl.TEXTURE_2D, this.anisoExt.TEXTURE_MAX_ANISOTROPY_EXT, this.maxAniso);
      }
      this.tex = tex;
      return true;
    }

    _ensureCapacity(quadCount) {
      const need = quadCount * FLOATS_PER_QUAD;
      if (this.vertBuf.length < need) {
        let cap = this.vertBuf.length;
        while (cap < need) cap *= 2;
        this.vertBuf = new Float32Array(cap);
      }
    }

    _applyBlendState(gl, blend, maskRef) {
      if (blend === "mask_incr" || blend === "mask_decr") {
        gl.colorMask(false, false, false, false);
        gl.disable(gl.BLEND);
        gl.enable(gl.STENCIL_TEST);
        gl.stencilMask(0xff);
        gl.stencilFunc(gl.ALWAYS, 0, 0xff);
        gl.stencilOp(gl.KEEP, gl.KEEP, blend === "mask_incr" ? gl.INCR : gl.DECR);
        gl.uniform1i(this.loc.u_isMask, 1);
        return;
      }

      gl.colorMask(true, true, true, true);
      gl.uniform1i(this.loc.u_isMask, 0);
      if (maskRef > 0) {
        gl.enable(gl.STENCIL_TEST);
        gl.stencilMask(0x00);
        gl.stencilFunc(gl.EQUAL, maskRef, 0xff);
        gl.stencilOp(gl.KEEP, gl.KEEP, gl.KEEP);
      } else {
        gl.disable(gl.STENCIL_TEST);
      }

      gl.enable(gl.BLEND);
      switch (blend) {
        case "add":
          gl.blendEquation(gl.FUNC_ADD);
          gl.blendFunc(gl.ONE, gl.ONE);
          break;
        case "screen":
          gl.blendEquation(gl.FUNC_ADD);
          gl.blendFuncSeparate(gl.ONE, gl.ONE_MINUS_SRC_COLOR, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
          break;
        case "multiply":
          gl.blendEquation(gl.FUNC_ADD);
          gl.blendFuncSeparate(gl.DST_COLOR, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
          break;
        case "subtract":
          gl.blendEquationSeparate(gl.FUNC_REVERSE_SUBTRACT, gl.FUNC_ADD);
          gl.blendFuncSeparate(gl.ONE, gl.ONE, gl.ZERO, gl.ONE);
          break;
        case "lighten":
          if (this.blendMinMax) {
            gl.blendEquationSeparate(this.blendMinMax.MAX_EXT, gl.FUNC_ADD);
            gl.blendFuncSeparate(gl.ONE, gl.ONE, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
          } else {
            gl.blendEquation(gl.FUNC_ADD);
            gl.blendFuncSeparate(gl.ONE, gl.ONE_MINUS_SRC_COLOR, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
          }
          break;
        case "darken":
          if (this.blendMinMax) {
            gl.blendEquationSeparate(this.blendMinMax.MIN_EXT, gl.FUNC_ADD);
            gl.blendFuncSeparate(gl.ONE, gl.ONE, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
          } else {
            gl.blendEquation(gl.FUNC_ADD);
            gl.blendFuncSeparate(gl.DST_COLOR, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
          }
          break;
        case "overlay":
        case "hard-light":
          gl.blendEquation(gl.FUNC_ADD);
          gl.blendFuncSeparate(gl.ONE, gl.ONE_MINUS_SRC_COLOR, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
          break;
        default:
          gl.blendEquation(gl.FUNC_ADD);
          gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
          break;
      }
    }

    renderFrame(data, quads, scale, camX, camY) {
      if (!this.gl || !this.tex || !quads) return;
      const gl = this.gl;
      const W = this.canvas.width;
      const H = this.canvas.height;
      if (W <= 0 || H <= 0) return;

      gl.viewport(0, 0, W, H);
      gl.colorMask(true, true, true, true);
      gl.stencilMask(0xff);
      gl.clearColor(0, 0, 0, 0);
      gl.clearStencil(0);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.STENCIL_BUFFER_BIT);
      if (!quads.length) return;

      const invTW = 1.0 / (data.tex_width || 2048);
      const invTH = 1.0 / (data.tex_height || 2048);

      this._ensureCapacity(quads.length);
      const buf = this.vertBuf;
      const batches = [];
      let vCursor = 0;
      let curKey = "";
      let curBlend = "normal";
      let curMask = 0;
      let batchStart = 0;
      let batchVerts = 0;

      for (let i = 0; i < quads.length; i++) {
        const q = quads[i];
        const blend = q[11] || "normal";
        const alpha = q[10];
        const sw = q[8], sh = q[9];
        if (Math.abs(sw) < 0.2 || Math.abs(sh) < 0.2) continue;
        if (alpha <= 0.004 && blend !== "mask_incr" && blend !== "mask_decr") continue;

        const maskRef = q.length > 12 ? (q[12] || 0) : 0;
        const cx = q.length > 13 ? q[13] : null;
        const mr = cx ? cx[0] : 1.0;
        const mg = cx ? cx[1] : 1.0;
        const mb = cx ? cx[2] : 1.0;
        const ar = cx ? cx[3] : 0.0;
        const ag = cx ? cx[4] : 0.0;
        const ab = cx ? cx[5] : 0.0;

        const key = blend + "#" + maskRef;
        if (batchVerts > 0 && key !== curKey) {
          batches.push({ blend: curBlend, maskRef: curMask, start: batchStart, count: batchVerts });
          batchStart = vCursor / FLOATS_PER_VERT;
          batchVerts = 0;
        }
        curKey = key;
        curBlend = blend;
        curMask = maskRef;

        const v0x = q[0], v0y = q[1];
        const v1x = q[2], v1y = q[3];
        const v3x = q[4], v3y = q[5];
        const v2x = v1x + v3x - v0x;
        const v2y = v1y + v3y - v0y;

        const u0 = q[6] * invTW;
        const vTop = q[7] * invTH;
        const u1 = (q[6] + sw) * invTW;
        const vBot = (q[7] + sh) * invTH;

        // Triangle 1: v0 (BL), v1 (BR), v2 (TR)
        // Triangle 2: v0 (BL), v2 (TR), v3 (TL)
        let o = vCursor;
        // v0
        buf[o] = v0x; buf[o + 1] = v0y; buf[o + 2] = u0; buf[o + 3] = vBot;
        buf[o + 4] = mr; buf[o + 5] = mg; buf[o + 6] = mb; buf[o + 7] = alpha;
        buf[o + 8] = ar; buf[o + 9] = ag; buf[o + 10] = ab; o += 11;
        // v1
        buf[o] = v1x; buf[o + 1] = v1y; buf[o + 2] = u1; buf[o + 3] = vBot;
        buf[o + 4] = mr; buf[o + 5] = mg; buf[o + 6] = mb; buf[o + 7] = alpha;
        buf[o + 8] = ar; buf[o + 9] = ag; buf[o + 10] = ab; o += 11;
        // v2
        buf[o] = v2x; buf[o + 1] = v2y; buf[o + 2] = u1; buf[o + 3] = vTop;
        buf[o + 4] = mr; buf[o + 5] = mg; buf[o + 6] = mb; buf[o + 7] = alpha;
        buf[o + 8] = ar; buf[o + 9] = ag; buf[o + 10] = ab; o += 11;
        // v0
        buf[o] = v0x; buf[o + 1] = v0y; buf[o + 2] = u0; buf[o + 3] = vBot;
        buf[o + 4] = mr; buf[o + 5] = mg; buf[o + 6] = mb; buf[o + 7] = alpha;
        buf[o + 8] = ar; buf[o + 9] = ag; buf[o + 10] = ab; o += 11;
        // v2
        buf[o] = v2x; buf[o + 1] = v2y; buf[o + 2] = u1; buf[o + 3] = vTop;
        buf[o + 4] = mr; buf[o + 5] = mg; buf[o + 6] = mb; buf[o + 7] = alpha;
        buf[o + 8] = ar; buf[o + 9] = ag; buf[o + 10] = ab; o += 11;
        // v3
        buf[o] = v3x; buf[o + 1] = v3y; buf[o + 2] = u0; buf[o + 3] = vTop;
        buf[o + 4] = mr; buf[o + 5] = mg; buf[o + 6] = mb; buf[o + 7] = alpha;
        buf[o + 8] = ar; buf[o + 9] = ag; buf[o + 10] = ab; o += 11;

        vCursor = o;
        batchVerts += 6;
      }
      if (batchVerts > 0) {
        batches.push({ blend: curBlend, maskRef: curMask, start: batchStart, count: batchVerts });
      }
      if (!batches.length) return;

      gl.useProgram(this.program);
      gl.uniform2f(this.loc.u_res, W, H);
      gl.uniform3f(this.loc.u_cam, scale, camX, camY);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, this.tex);
      gl.uniform1i(this.loc.u_tex, 0);

      gl.bindBuffer(gl.ARRAY_BUFFER, this.vbo);
      gl.bufferData(gl.ARRAY_BUFFER, buf.subarray(0, vCursor), gl.STREAM_DRAW);

      const stride = FLOATS_PER_VERT * 4;
      gl.enableVertexAttribArray(this.loc.a_pos);
      gl.vertexAttribPointer(this.loc.a_pos, 2, gl.FLOAT, false, stride, 0);
      gl.enableVertexAttribArray(this.loc.a_uv);
      gl.vertexAttribPointer(this.loc.a_uv, 2, gl.FLOAT, false, stride, 8);
      gl.enableVertexAttribArray(this.loc.a_mul);
      gl.vertexAttribPointer(this.loc.a_mul, 4, gl.FLOAT, false, stride, 16);
      gl.enableVertexAttribArray(this.loc.a_add);
      gl.vertexAttribPointer(this.loc.a_add, 3, gl.FLOAT, false, stride, 32);

      for (let i = 0; i < batches.length; i++) {
        const b = batches[i];
        this._applyBlendState(gl, b.blend, b.maskRef);
        gl.drawArrays(gl.TRIANGLES, b.start, b.count);
      }

      gl.disable(gl.STENCIL_TEST);
      gl.colorMask(true, true, true, true);
    }

    getStatusTag() {
      if (!this.ready) return "Canvas 2D";
      const ver = this.isWebGL2 ? "WebGL2" : "WebGL";
      const mip = this.hasMipmaps ? "Mipmap" : "Linear";
      const aniso = this.maxAniso > 1 ? `·${this.maxAniso}xAF` : "";
      const dim = this.texW > 0 ? `${this.texW}×${this.texH}·` : "";
      return `${ver}·${dim}${mip}${aniso}`;
    }
  }

  // =========================================================================
  // Unified HD GIF & PNG Exporter for both FTRuntime & Spine 4.0 Pet Preview
  // =========================================================================
  let LAST_EXPORT_DIR = "";

  function computeFullSpineBounds(petSpine, duration) {
    if (!petSpine || !petSpine.skeleton || !petSpine.state) return null;
    const savedT = typeof petSpine.getCurTime === "function" ? petSpine.getCurTime() : ((petSpine.state.getCurrent(0) || {}).trackTime || 0);
    const steps = 16;
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (let i = 0; i <= steps; i++) {
      const t = (i / steps) * duration;
      if (typeof petSpine.seekTime === "function") {
        petSpine.seekTime(t, false);
      } else {
        const tr = petSpine.state.getCurrent(0);
        if (tr) tr.trackTime = t;
        petSpine.state.apply(petSpine.skeleton);
        petSpine.skeleton.updateWorldTransform();
      }
      petSpine.recomputeBounds(true);
      const b = petSpine.bounds;
      if (b && b.w > 0 && b.h > 0) {
        minX = Math.min(minX, b.x - b.w * 0.5);
        maxX = Math.max(maxX, b.x + b.w * 0.5);
        minY = Math.min(minY, b.y - b.h * 0.5);
        maxY = Math.max(maxY, b.y + b.h * 0.5);
      }
    }
    if (typeof petSpine.seekTime === "function") {
      petSpine.seekTime(savedT, false);
    } else {
      const tr = petSpine.state.getCurrent(0);
      if (tr) {
        tr.trackTime = savedT;
        petSpine.state.apply(petSpine.skeleton);
        petSpine.skeleton.updateWorldTransform();
      }
    }
    if (isFinite(minX) && maxX > minX + 1 && maxY > minY + 1) {
      return {
        x: (minX + maxX) * 0.5,
        y: (minY + maxY) * 0.5,
        w: Math.max(60, maxX - minX),
        h: Math.max(60, maxY - minY),
      };
    }
    return null;
  }

  function renderFTFrameOnCanvas(ftGL, canvas2d, data, img, quads, bounds, W, H) {
    const [minX, minY, maxX, maxY] = bounds;
    const bw = Math.max(0.5, maxX - minX);
    const bh = Math.max(0.5, maxY - minY);
    const cx = (minX + maxX) * 0.5;
    const cy = (minY + maxY) * 0.5;
    const scale = Math.min((W * 0.86) / bw, (H * 0.86) / bh);
    const camX = W * 0.5 - cx * scale;
    const camY = H * 0.5 + cy * scale;

    if (ftGL && ftGL.ready && ftGL.tex) {
      ftGL.renderFrame(data, quads, scale, camX, camY);
      return ftGL.canvas.toDataURL("image/png");
    }

    // 2D Canvas fallback
    const ctx = canvas2d.getContext("2d");
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, W, H);
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    const sScale = img.naturalWidth / data.tex_width;
    const blendMap = window.BLEND_TO_CANVAS || { normal: "source-over", add: "lighter", screen: "screen", multiply: "multiply" };
    for (let i = 0; i < quads.length; i++) {
      const q = quads[i];
      const blend = q[11];
      if (blend === "mask_incr" || blend === "mask_decr") continue;
      const v0x = q[0], v0y = q[1], v1x = q[2], v1y = q[3], v3x = q[4], v3y = q[5];
      const sx = q[6] * sScale, sy = q[7] * sScale, sw = q[8] * sScale, sh = q[9] * sScale;
      const alpha = q[10];
      if (Math.abs(sw) < 0.2 || Math.abs(sh) < 0.2 || alpha <= 0.004) continue;
      const rx = sw >= 0 ? sx : sx + sw;
      const ry = sh >= 0 ? sy : sy + sh;
      const rw = Math.abs(sw), rh = Math.abs(sh);
      const a = (v1x - v0x) / sw, b = -(v1y - v0y) / sw;
      const c = (v0x - v3x) / sh, d = -(v0y - v3y) / sh;
      let e = v3x, f = -v3y;
      if (sw < 0) { e += a * sw; f += b * sw; }
      if (sh < 0) { e += c * sh; f += d * sh; }
      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.globalCompositeOperation = blendMap[blend] || "source-over";
      ctx.setTransform(a * scale, b * scale, c * scale, d * scale, e * scale + camX, f * scale + camY);
      ctx.drawImage(img, rx, ry, rw, rh, 0, 0, rw, rh);
      ctx.restore();
    }
    return canvas2d.toDataURL("image/png");
  }

  function showExportResult(res, kindLabel) {
    LAST_EXPORT_DIR = res.out_dir || "";
    const bar = document.getElementById("anim-export-result");
    if (!bar) return;
    const kb = Math.max(1, Math.round((res.size_bytes || 0) / 1024));
    const isSeq = kindLabel === "GIF" || kindLabel === "透明 WebP" || kindLabel === "PNG 序列 ZIP";
    const meta = isSeq
      ? `${res.width}×${res.height} · ${res.frames} 帧 · ${res.fps} FPS · ${kb} KB`
      : `${res.width}×${res.height} · ${kb} KB`;
    const dlUrl = res.url ? `${res.url}?download=1&t=${Date.now()}` : "";
    const isImg = kindLabel !== "PNG 序列 ZIP";
    const previewUrl = (res.url && isImg) ? `${res.url}?t=${Date.now()}` : "";
    bar.style.display = "flex";
    bar.innerHTML = `
      ${previewUrl ? `<img src="${previewUrl}" alt="preview" style="width:46px;height:46px;object-fit:contain;border-radius:8px;background:rgba(15,23,42,0.55);border:1px solid var(--border);flex-shrink:0" />` : `<div style="width:46px;height:46px;border-radius:8px;background:rgba(37,99,235,0.2);border:1px solid var(--border);display:flex;align-items:center;justify-content:center;font-size:20px;flex-shrink:0">📦</div>`}
      <div style="flex:1;min-width:160px">
        <div style="font-size:12.5px;font-weight:700;color:var(--text)">✅ ${kindLabel} 导出完成：<code>${window.esc ? window.esc(res.filename) : res.filename}</code></div>
        <div style="font-size:11.5px;color:var(--text-sec);margin-top:2px">${meta} · 已保存至 <code>userdata/exports/pet_gifs/</code></div>
      </div>
      <div class="row" style="gap:6px;flex-shrink:0">
        ${dlUrl ? `<a class="btn btn-sm" href="${dlUrl}" download="${res.filename}">💾 另存/下载</a>` : ""}
        <button class="btn btn-sm btn-teal" onclick="PetAnimHD.openExportFolder()">📂 打开文件夹</button>
      </div>
    `;
  }

  async function openExportFolder() {
    if (!LAST_EXPORT_DIR) return;
    try {
      await window.api("open_folder", { path: LAST_EXPORT_DIR });
    } catch (e) {
      if (window.toast) window.toast(e.message, true);
    }
  }

  async function _exportSequence({ animState, petSpine, ftGL, nameMap, api, toast, format = "gif" }) {
    const cfg = {
      gif: {
        btnId: "btn-anim-export-gif",
        idleText: "🎞️ 导出当前动作 GIF",
        apiName: "pet_export_gif",
        kindLabel: "GIF",
      },
      webp: {
        btnId: "btn-anim-export-webp",
        idleText: "✨ 透明 WebP 动图",
        apiName: "pet_export_webp",
        kindLabel: "透明 WebP",
      },
      png_zip: {
        btnId: "btn-anim-export-pngzip",
        idleText: "📦 PNG 透明序列 .zip",
        apiName: "pet_export_png_zip",
        kindLabel: "PNG 序列 ZIP",
      },
    }[format] || {
      btnId: "btn-anim-export-gif",
      idleText: "🎞️ 导出当前动作 GIF",
      apiName: "pet_export_gif",
      kindLabel: "GIF",
    };

    if (!animState || !animState.data) {
      return toast(`请先加载一只精灵的动画后再导出 ${cfg.kindLabel}`, true);
    }
    const btn = document.getElementById(cfg.btnId);
    const sizeSel = document.getElementById("anim-gif-size");
    const fpsSel = document.getElementById("anim-gif-fps");
    const bgSel = document.getElementById("anim-gif-bg");

    const targetSize = parseInt((sizeSel && sizeSel.value) || "512", 10) || 512;
    const reqFps = parseInt((fpsSel && fpsSel.value) || "24", 10) || 24;
    const bgMode = (bgSel && bgSel.value) || "transparent";

    const data = animState.data;
    const mappedName = nameMap && nameMap[data.pid];
    const filePrefix = mappedName ? `${mappedName}_${data.pid}` : `pet_${data.pid}`;
    const wasPlaying = animState.playing;
    animState.playing = false;

    if (btn) {
      btn.disabled = true;
      btn.textContent = "⏳ 准备高清渲染...";
    }

    try {
      const renderDim = Math.max(targetSize, Math.min(960, Math.round(targetSize * 1.4)));
      const frames = [];
      let actualFps = reqFps;
      let seqLabel = "anim";

      if (animState.kind === "SPINE4" && petSpine && petSpine.skeleton && petSpine.state) {
        const aObj = (data.animations || [])[animState.seqIdx];
        seqLabel = (aObj && aObj.label) || petSpine.curAnim || "spine";
        const canvas = petSpine.canvas;
        const prevW = canvas.width, prevH = canvas.height;
        const prevZoom = animState.zoom, prevPanX = animState.panX, prevPanY = animState.panY;
        const prevBounds = { ...petSpine.bounds };
        const tr0 = petSpine.state.getCurrent(0);
        const savedTrackTime = typeof petSpine.getCurTime === "function" ? petSpine.getCurTime() : ((tr0 && tr0.trackTime) || 0);

        try {
          const dur = Math.max(0.1, petSpine.curDuration || 1.0);
          const totalFrames = Math.max(6, Math.min(120, Math.round(dur * reqFps)));
          actualFps = Math.max(5, Math.min(50, Math.round(totalFrames / dur)));
          const fullB = computeFullSpineBounds(petSpine, dur);
          if (fullB) petSpine.bounds = fullB;

          canvas.width = renderDim;
          canvas.height = renderDim;
          animState.zoom = 0.92;
          animState.panX = 0;
          animState.panY = 0;

          const tr = petSpine.state.getCurrent(0);
          for (let i = 0; i < totalFrames; i++) {
            const t = (i / totalFrames) * dur;
            if (typeof petSpine.seekTime === "function") {
              petSpine.seekTime(t, false);
            } else {
              if (tr) tr.trackTime = t;
              petSpine.state.apply(petSpine.skeleton);
              petSpine.skeleton.updateWorldTransform();
            }
            petSpine.render();
            frames.push(canvas.toDataURL("image/png"));
            if (btn && (i % 4 === 0 || i === totalFrames - 1)) {
              btn.textContent = `⏳ 渲染 ${i + 1}/${totalFrames} 帧...`;
              await new Promise((r) => setTimeout(r, 0));
            }
          }
        } finally {
          canvas.width = prevW;
          canvas.height = prevH;
          animState.zoom = prevZoom;
          animState.panX = prevPanX;
          animState.panY = prevPanY;
          petSpine.bounds = prevBounds;
          if (typeof petSpine.seekTime === "function") {
            petSpine.seekTime(savedTrackTime, false);
          } else {
            const tr = petSpine.state.getCurrent(0);
            if (tr) {
              tr.trackTime = savedTrackTime;
              petSpine.state.apply(petSpine.skeleton);
              petSpine.skeleton.updateWorldTransform();
            }
          }
          petSpine.render();
        }
      } else {
        const seq = data.sequences && data.sequences[animState.seqIdx];
        if (!seq || !seq.frames || !seq.frames.length) {
          throw new Error("当前动作没有可导出的动画帧");
        }
        seqLabel = seq.label || seq.name || "anim";
        const nativeFps = Math.max(1, data.fps || 24);
        const fc = seq.frames.length;
        const dur = fc / nativeFps;

        const maxFrames = 140;
        let sampleIndices = [];
        if (fc === 1) {
          sampleIndices = [0];
          actualFps = 10;
        } else if (reqFps >= nativeFps - 0.5 && fc <= maxFrames) {
          for (let i = 0; i < fc; i++) sampleIndices.push(i);
          actualFps = Math.round(nativeFps);
        } else {
          const targetCount = Math.max(2, Math.min(maxFrames, Math.round(dur * reqFps)));
          for (let i = 0; i < targetCount; i++) {
            const idx = Math.min(fc - 1, Math.floor((i * fc) / targetCount));
            sampleIndices.push(idx);
          }
          actualFps = Math.max(5, Math.min(50, Math.round(targetCount / Math.max(0.05, dur))));
        }

        const bounds = seq.bounds || data.bounds;
        const useGL = ftGL && ftGL.ready && ftGL.tex;
        const targetCanvas = useGL ? ftGL.canvas : document.getElementById("anim-canvas");
        const prevW = targetCanvas.width, prevH = targetCanvas.height;

        try {
          targetCanvas.width = renderDim;
          targetCanvas.height = renderDim;
          for (let i = 0; i < sampleIndices.length; i++) {
            const fi = sampleIndices[i];
            frames.push(
              renderFTFrameOnCanvas(ftGL, targetCanvas, data, animState.atlasImg, seq.frames[fi], bounds, renderDim, renderDim)
            );
            if (btn && (i % 4 === 0 || i === sampleIndices.length - 1)) {
              btn.textContent = `⏳ 渲染 ${i + 1}/${sampleIndices.length} 帧...`;
              await new Promise((r) => setTimeout(r, 0));
            }
          }
        } finally {
          targetCanvas.width = prevW;
          targetCanvas.height = prevH;
        }
      }

      if (btn) btn.textContent = `⏳ 正在封装 ${cfg.kindLabel}（${frames.length} 帧）...`;
      const res = await api(cfg.apiName, {
        frames,
        fps: actualFps,
        filename_prefix: `${filePrefix}_${seqLabel}`,
        target_size: targetSize,
        bg_mode: bgMode,
        auto_crop: true,
      });
      showExportResult(res, cfg.kindLabel);
      toast(`${cfg.kindLabel} 导出成功：${res.filename}（${res.width}×${res.height} · ${res.frames}帧 · ${Math.max(1, Math.round(res.size_bytes / 1024))} KB）`);
    } catch (e) {
      toast(`导出 ${cfg.kindLabel} 失败：` + e.message, true);
    } finally {
      animState.playing = wasPlaying;
      if (btn) {
        btn.disabled = false;
        btn.textContent = cfg.idleText;
      }
      if (typeof window.drawAnimFrame === "function") window.drawAnimFrame();
      if (typeof window.pollLogs === "function") window.pollLogs();
    }
  }

  async function exportGif(opts) {
    return _exportSequence({ ...opts, format: "gif" });
  }

  async function exportWebp(opts) {
    return _exportSequence({ ...opts, format: "webp" });
  }

  async function exportPngZip(opts) {
    return _exportSequence({ ...opts, format: "png_zip" });
  }

  async function exportPng({ animState, petSpine, ftGL, nameMap, api, toast }) {
    if (!animState || !animState.data) {
      return toast("请先加载一只精灵的动画后再导出快照", true);
    }
    const btn = document.getElementById("btn-anim-export-png");
    const sizeSel = document.getElementById("anim-gif-size");
    const bgSel = document.getElementById("anim-gif-bg");
    const targetSize = Math.max(512, parseInt((sizeSel && sizeSel.value) || "640", 10) || 640);
    const bgMode = (bgSel && bgSel.value) || "transparent";
    const data = animState.data;
    const mappedName = nameMap && nameMap[data.pid];
    const filePrefix = mappedName ? `${mappedName}_${data.pid}` : `pet_${data.pid}`;

    if (btn) {
      btn.disabled = true;
      btn.textContent = "⏳ 正在导出...";
    }
    try {
      const renderDim = Math.max(targetSize, Math.min(1024, Math.round(targetSize * 1.4)));
      let frameUrl = "";
      let seqLabel = "frame";
      if (animState.kind === "SPINE4" && petSpine && petSpine.skeleton) {
        const aObj = (data.animations || [])[animState.seqIdx];
        seqLabel = (aObj && aObj.label) || petSpine.curAnim || "spine";
        const canvas = petSpine.canvas;
        const prevW = canvas.width, prevH = canvas.height;
        const prevZoom = animState.zoom, prevPanX = animState.panX, prevPanY = animState.panY;
        try {
          canvas.width = renderDim;
          canvas.height = renderDim;
          animState.zoom = 0.94;
          animState.panX = 0;
          animState.panY = 0;
          petSpine.render();
          frameUrl = canvas.toDataURL("image/png");
        } finally {
          canvas.width = prevW;
          canvas.height = prevH;
          animState.zoom = prevZoom;
          animState.panX = prevPanX;
          animState.panY = prevPanY;
          petSpine.render();
        }
      } else {
        const seq = data.sequences && data.sequences[animState.seqIdx];
        if (!seq || !seq.frames || !seq.frames.length) throw new Error("当前动作无有效帧");
        seqLabel = seq.label || seq.name || "frame";
        const fi = Math.min(seq.frames.length - 1, Math.max(0, Math.floor(animState.frameFloat)));
        const bounds = seq.bounds || data.bounds;
        const useGL = ftGL && ftGL.ready && ftGL.tex;
        const targetCanvas = useGL ? ftGL.canvas : document.getElementById("anim-canvas");
        const prevW = targetCanvas.width, prevH = targetCanvas.height;
        try {
          targetCanvas.width = renderDim;
          targetCanvas.height = renderDim;
          frameUrl = renderFTFrameOnCanvas(ftGL, targetCanvas, data, animState.atlasImg, seq.frames[fi], bounds, renderDim, renderDim);
        } finally {
          targetCanvas.width = prevW;
          targetCanvas.height = prevH;
        }
      }

      const res = await api("pet_export_png", {
        frame: frameUrl,
        filename_prefix: `${filePrefix}_${seqLabel}`,
        target_size: targetSize,
        bg_mode: bgMode,
        auto_crop: true,
      });
      showExportResult(res, "PNG");
      toast(`高清快照已导出：${res.filename}（${res.width}×${res.height}）`);
    } catch (e) {
      toast("导出快照失败：" + e.message, true);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "📸 当前帧 PNG";
      }
      if (typeof window.drawAnimFrame === "function") window.drawAnimFrame();
      if (typeof window.pollLogs === "function") window.pollLogs();
    }
  }

  window.PetAnimHD = {
    FTRuntimeWebGLRenderer,
    getRenderScale,
    boostSpineTexture,
    exportGif,
    exportWebp,
    exportPngZip,
    exportPng,
    openExportFolder,
  };
})();
