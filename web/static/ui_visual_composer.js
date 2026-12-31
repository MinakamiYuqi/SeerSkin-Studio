/* SeerSkin Studio — Interactive WYSIWYG Unity UI Visual Composer
 * - 1:1 Unity UGUI layout + exact PixelsPerUnitMultiplier 9-slice + aspect-preserving icons
 * - Real-time WebGL 3D Battle Arena (`Scene_SC_PVE`) renderer from player's own game bundles
 * - Live Spine 4.0 WebGL player (supports both .skel binary & .json for Year VIP & HD Lobby BG1/BG2/BG3)
 * - Live HTML5 looping <video> backdrop for Weekly Login Screen (`game_videos_welcome_loop`)
 * - Click-to-Preview any Slot Variant directly on the canvas (ranks, seals, red/blue restraints, HP frames)
 */
(function () {
  "use strict";

  let _ver = Date.now();
  function bumpVer() { _ver = Date.now(); }

  function esc(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  const _imgCache = new Map();
  function loadImg(url) {
    if (_imgCache.has(url)) return _imgCache.get(url);
    const p = new Promise((resolve) => {
      const im = new Image();
      im.crossOrigin = "anonymous";
      im.onload = () => resolve(im);
      im.onerror = () => resolve(null);
      im.src = url;
    });
    _imgCache.set(url, p);
    return p;
  }

  // Unity 9-slice renderer with accurate PixelsPerUnit * PixelsPerUnitMultiplier border scaling
  function drawNineSlice(ctx, img, dx, dy, dw, dh, border, ppu, ppuMult) {
    const sw = img.naturalWidth || img.width;
    const sh = img.naturalHeight || img.height;
    if (sw <= 0 || sh <= 0 || dw <= 0 || dh <= 0) return;
    let [bl, bb, br, bt] = border || [0, 0, 0, 0];
    if (bl <= 0 && bt <= 0 && br <= 0 && bb <= 0) {
      ctx.drawImage(img, dx, dy, dw, dh);
      return;
    }
    const effPpu = Math.max(10.0, (Number(ppu) || 100.0) * Math.max(0.1, Number(ppuMult) || 1.0));
    const ppuScale = 100.0 / effPpu;
    let dl = bl * ppuScale;
    let dr = br * ppuScale;
    let dt = bt * ppuScale;
    let db = bb * ppuScale;
    const scaleX = (dl + dr) > dw ? dw / (dl + dr) : 1;
    const scaleY = (dt + db) > dh ? dh / (dt + db) : 1;
    dl *= scaleX; dr *= scaleX; dt *= scaleY; db *= scaleY;

    const sxs = [0, bl, Math.max(bl, sw - br), sw];
    const sys = [0, bt, Math.max(bt, sh - bb), sh];
    const dxs = [dx, dx + dl, Math.max(dx + dl, dx + dw - dr), dx + dw];
    const dys = [dy, dy + dt, Math.max(dy + dt, dy + dh - db), dy + dh];
    for (let r = 0; r < 3; r++) {
      const sy0 = sys[r], sy1 = sys[r + 1];
      const dy0 = dys[r], dy1 = dys[r + 1];
      if (sy1 <= sy0 || dy1 <= dy0) continue;
      for (let c = 0; c < 3; c++) {
        const sx0 = sxs[c], sx1 = sxs[c + 1];
        const dx0 = dxs[c], dx1 = dxs[c + 1];
        if (sx1 <= sx0 || dx1 <= dx0) continue;
        ctx.drawImage(img, sx0, sy0, sx1 - sx0, sy1 - sy0, dx0, dy0, dx1 - dx0, dy1 - dy0);
      }
    }
  }

  const _tintCanvas = document.createElement("canvas");
  const _tintCtx = _tintCanvas.getContext("2d");

  function computeFitRect(img, x, y, w, h, preserveAspect) {
    if (!preserveAspect) return { x, y, w, h };
    const nw = img.naturalWidth || img.width || 1;
    const nh = img.naturalHeight || img.height || 1;
    const sc = Math.min(w / nw, h / nh);
    const dw = nw * sc;
    const dh = nh * sc;
    return { x: x + (w - dw) * 0.5, y: y + (h - dh) * 0.5, w: dw, h: dh };
  }

  function drawLayerImage(ctx, img, lyr, forceContain) {
    const [cr, cg, cb, ca] = lyr.color || [1, 1, 1, 1];
    const needTint = cr < 0.98 || cg < 0.98 || cb < 0.98;
    const use9 = !forceContain && lyr.image_type === 1 && lyr.border && lyr.border.some((v) => v > 0);
    const fr = computeFitRect(img, lyr.x, lyr.y, lyr.w, lyr.h, !use9 && (forceContain || !!lyr.preserve_aspect));

    ctx.save();
    ctx.globalAlpha = Math.max(0, Math.min(1, ca));

    const cx = fr.x + fr.w * 0.5;
    const cy = fr.y + fr.h * 0.5;
    const flipX = (lyr.scale_x || 1) < 0 ? -1 : 1;
    const flipY = (lyr.scale_y || 1) < 0 ? -1 : 1;
    const rotRad = -((lyr.rot_deg || 0) * Math.PI) / 180;
    if (rotRad !== 0 || flipX !== 1 || flipY !== 1) {
      ctx.translate(cx, cy);
      if (rotRad !== 0) ctx.rotate(rotRad);
      if (flipX !== 1 || flipY !== 1) ctx.scale(flipX, flipY);
      ctx.translate(-cx, -cy);
    }

    if (!needTint) {
      if (use9) drawNineSlice(ctx, img, fr.x, fr.y, fr.w, fr.h, lyr.border, lyr.ppu, lyr.ppu_mult);
      else ctx.drawImage(img, fr.x, fr.y, fr.w, fr.h);
    } else {
      const tw = Math.max(1, Math.min(2048, Math.round(fr.w)));
      const th = Math.max(1, Math.min(2048, Math.round(fr.h)));
      if (_tintCanvas.width !== tw || _tintCanvas.height !== th) {
        _tintCanvas.width = tw;
        _tintCanvas.height = th;
      }
      _tintCtx.clearRect(0, 0, tw, th);
      _tintCtx.globalCompositeOperation = "source-over";
      if (use9) drawNineSlice(_tintCtx, img, 0, 0, tw, th, lyr.border, lyr.ppu, lyr.ppu_mult);
      else _tintCtx.drawImage(img, 0, 0, tw, th);
      _tintCtx.globalCompositeOperation = "multiply";
      _tintCtx.fillStyle = `rgb(${Math.round(cr * 255)},${Math.round(cg * 255)},${Math.round(cb * 255)})`;
      _tintCtx.fillRect(0, 0, tw, th);
      _tintCtx.globalCompositeOperation = "destination-in";
      if (use9) drawNineSlice(_tintCtx, img, 0, 0, tw, th, lyr.border, lyr.ppu, lyr.ppu_mult);
      else _tintCtx.drawImage(img, 0, 0, tw, th);
      ctx.drawImage(_tintCanvas, fr.x, fr.y, fr.w, fr.h);
    }
    ctx.restore();
  }

  // ---- Offscreen Spine 4.0 WebGL Player (supports BOTH .skel binary & .json skeletons!) ----
  async function startSpinePlayer(inst, cfg, slotProp) {
    if (!window.spine || !cfg || !cfg.bundle) return;
    stopSpineSlot(inst, slotProp);
    try {
      const qPfx = cfg.prefix ? `&prefix=${encodeURIComponent(cfg.prefix)}` : "";
      const base = `/api/media/ui_spine/${encodeURIComponent(cfg.bundle)}`;
      const [skelResp, atlasText, img] = await Promise.all([
        fetch(`${base}/skel?v=${_ver}${qPfx}`),
        fetch(`${base}/atlas?v=${_ver}${qPfx}`).then((r) => (r.ok ? r.text() : "")),
        loadImg(`${base}/png?v=${_ver}${qPfx}`),
      ]);
      if (!skelResp || !skelResp.ok || !atlasText || !img) return;
      const ctype = (skelResp.headers.get("content-type") || "").toLowerCase();
      const isJson = ctype.includes("json");
      const skelPayload = isJson ? await skelResp.text() : new Uint8Array(await skelResp.arrayBuffer());
      if (!inst.scene) return;

      const cv = document.createElement("canvas");
      cv.width = inst.scene.canvas_w;
      cv.height = inst.scene.canvas_h;
      const gl =
        cv.getContext("webgl", { alpha: true, premultipliedAlpha: true, preserveDrawingBuffer: true, antialias: true }) ||
        cv.getContext("experimental-webgl", { alpha: true, premultipliedAlpha: true, preserveDrawingBuffer: true, antialias: true });
      if (!gl) return;

      spine.GLTexture.DISABLE_UNPACK_PREMULTIPLIED_ALPHA_WEBGL = true;
      const shader = spine.Shader.newTwoColoredTextured(gl);
      const batcher = new spine.PolygonBatcher(gl);
      const mvp = new spine.Matrix4();
      const renderer = new spine.SkeletonRenderer(gl);
      renderer.premultipliedAlpha = true;

      const atlas = new spine.TextureAtlas(atlasText);
      const glTexes = [];
      for (const page of atlas.pages) {
        const gt = new spine.GLTexture(gl, img, false);
        const declW = page.width || img.naturalWidth;
        const declH = page.height || img.naturalHeight;
        gt.getImage = () => ({ width: declW, height: declH });
        glTexes.push(gt);
        page.setTexture(gt);
      }
      for (const r of atlas.regions) {
        if (r.degrees === 270) {
          const pw = r.page.width || 1;
          const ph = r.page.height || 1;
          r.u2 = (r.x + r.height) / pw;
          r.v2 = (r.y + r.width) / ph;
        }
      }

      const loader = new spine.AtlasAttachmentLoader(atlas);
      let skelData;
      if (isJson) {
        const jLoader = new spine.SkeletonJson(loader);
        skelData = jLoader.readSkeletonData(skelPayload);
      } else {
        const bLoader = new spine.SkeletonBinary(loader);
        skelData = bLoader.readSkeletonData(skelPayload);
      }
      const skel = new spine.Skeleton(skelData);
      skel.setToSetupPose();
      const stateData = new spine.AnimationStateData(skelData);
      const animState = new spine.AnimationState(stateData);
      const anims = (skelData.animations || []).map((a) => a.name);
      if (anims.length) {
        const prefAnim = anims.find((n) => n.toLowerCase() === "await") || anims[0];
        animState.setAnimation(0, prefAnim, true);
      }
      animState.apply(skel);
      skel.updateWorldTransform();

      const offset = new spine.Vector2();
      const size = new spine.Vector2();
      skel.getBounds(offset, size, []);
      let cx = offset.x + size.x * 0.5;
      let cy = offset.y + size.y * 0.5;
      let fitScale = cfg.scale || 0.45;
      if (cfg.coverMode && size.x > 10 && size.y > 10) {
        // For full-screen animated backgrounds (e.g. 2027yearsbg), particles/fish often fly outside the
        // actual backdrop rect; prefer the `bg` attachment's exact world bounds when present!
        let bgW = 0, bgH = 0, bgCx = cx, bgCy = cy;
        try {
          const verts = new Float32Array(256);
          for (const slot of skel.drawOrder || []) {
            const att = slot && slot.getAttachment && slot.getAttachment();
            if (!att) continue;
            const nm = String((slot.data && slot.data.name) || att.name || "").toLowerCase();
            if (nm === "bg" || nm === "beijing" || nm.endsWith("_bg")) {
              let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
              if (att instanceof spine.RegionAttachment) {
                att.computeWorldVertices(slot, verts, 0, 2);
                for (let k = 0; k < 8; k += 2) {
                  minX = Math.min(minX, verts[k]); maxX = Math.max(maxX, verts[k]);
                  minY = Math.min(minY, verts[k + 1]); maxY = Math.max(maxY, verts[k + 1]);
                }
              } else if (att instanceof spine.MeshAttachment) {
                const nLen = att.worldVerticesLength || 0;
                const mv = nLen > verts.length ? new Float32Array(nLen) : verts;
                att.computeWorldVertices(slot, 0, nLen, mv, 0, 2);
                for (let k = 0; k < nLen; k += 2) {
                  minX = Math.min(minX, mv[k]); maxX = Math.max(maxX, mv[k]);
                  minY = Math.min(minY, mv[k + 1]); maxY = Math.max(maxY, mv[k + 1]);
                }
              }
              if (Number.isFinite(minX) && (maxX - minX) > 200 && (maxY - minY) > 120) {
                bgW = maxX - minX;
                bgH = maxY - minY;
                bgCx = (minX + maxX) * 0.5;
                bgCy = (minY + maxY) * 0.5;
                break;
              }
            }
          }
        } catch (_e) {}
        if (bgW > 200 && bgH > 120) {
          cx = bgCx;
          cy = bgCy;
          fitScale = Math.max(inst.scene.canvas_w / bgW, inst.scene.canvas_h / bgH);
        } else {
          fitScale = Math.max(inst.scene.canvas_w / size.x, inst.scene.canvas_h / size.y);
        }
      } else if (size.y > 10) {
        fitScale = (inst.scene.canvas_h * 1.15) / size.y;
      }

      const spObj = {
        canvas: cv,
        gl,
        shader,
        batcher,
        mvp,
        renderer,
        skel,
        animState,
        cx,
        cy,
        fitScale,
        xRatio: cfg.x_ratio != null ? cfg.x_ratio : 0.5,
        lastTs: performance.now(),
        rafId: 0,
        alive: true,
        glTexes,
      };
      inst[slotProp] = spObj;

      function tick(now) {
        if (!spObj.alive) return;
        const el = document.getElementById(`${inst.containerId}-canvas`);
        if (!el || !el.isConnected) {
          stopSpineSlot(inst, slotProp);
          return;
        }
        const dt = Math.min(0.05, Math.max(0.001, (now - spObj.lastTs) / 1000));
        spObj.lastTs = now;
        const enabled = slotProp === "lobbyBgSpine" ? true : inst.showSpine;
        if (enabled && el.offsetParent !== null) {
          spObj.animState.update(dt);
          spObj.animState.apply(spObj.skel);
          spObj.skel.updateWorldTransform();

          const w = cv.width, h = cv.height;
          gl.viewport(0, 0, w, h);
          gl.clearColor(0, 0, 0, 0);
          gl.clear(gl.COLOR_BUFFER_BIT);
          const worldW = w / spObj.fitScale;
          const worldH = h / spObj.fitScale;
          const ox = spObj.cx - (spObj.xRatio - 0.5) * worldW * 0.35;
          const oy = spObj.cy;
          spObj.mvp.ortho2d(ox - worldW * 0.5, oy - worldH * 0.5, worldW, worldH);
          spObj.shader.bind();
          spObj.shader.setUniformi(spine.Shader.SAMPLER, 0);
          spObj.shader.setUniform4x4f(spine.Shader.MVP_MATRIX, spObj.mvp.values);
          spObj.batcher.begin(spObj.shader);
          spObj.renderer.draw(spObj.batcher, spObj.skel);
          spObj.batcher.end();
          spObj.shader.unbind();
          renderCanvas(inst);
        }
        spObj.rafId = requestAnimationFrame(tick);
      }
      spObj.rafId = requestAnimationFrame(tick);
    } catch (_e) {
      // Non-fatal fallback
    }
  }

  function stopSpineSlot(inst, slotProp) {
    if (inst && inst[slotProp]) {
      inst[slotProp].alive = false;
      if (inst[slotProp].rafId) cancelAnimationFrame(inst[slotProp].rafId);
      inst[slotProp] = null;
    }
  }

  function stopArena3D(inst) {
    if (inst && inst.arena3dPlayer) {
      inst.arena3dPlayer.alive = false;
      if (inst.arena3dPlayer.rafId) cancelAnimationFrame(inst.arena3dPlayer.rafId);
      try {
        const gl = inst.arena3dPlayer.gl;
        if (gl) {
          for (const d of inst.arena3dPlayer.gpuDraws || []) {
            if (d.vb) gl.deleteBuffer(d.vb);
            if (d.ib) gl.deleteBuffer(d.ib);
          }
          for (const t of (inst.arena3dPlayer.glTexes || [])) gl.deleteTexture(t);
        }
      } catch (_e) {}
      inst.arena3dPlayer = null;
    }
    if (inst) inst.arena3dCanvas = null;
  }

  // Auto-detect real inner transparent window of any battle head frame (default 119x119 or 214 exclusive 121~256px)
  const _frameHoleCache = new WeakMap();
  function measureFrameInnerHole(img) {
    if (!img || !img.naturalWidth || !img.naturalHeight) return null;
    const hit = _frameHoleCache.get(img);
    if (hit) return hit;
    const w = img.naturalWidth, h = img.naturalHeight;
    let res = { x0: w * 0.1, y0: h * 0.1, x1: w * 0.9, y1: h * 0.9, w: w * 0.8, h: h * 0.8, cx: w * 0.5, cy: h * 0.5 };
    try {
      const cv = document.createElement("canvas");
      cv.width = w; cv.height = h;
      const c2 = cv.getContext("2d", { willReadFrequently: true });
      c2.drawImage(img, 0, 0);
      const data = c2.getImageData(0, 0, w, h).data;
      const alphaAt = (x, y) => data[(y * w + x) * 4 + 3];
      const cx0 = Math.floor(w * 0.5), cy0 = Math.floor(h * 0.5);
      const median = (arr) => { const s = arr.slice().sort((a, b) => a - b); return s[Math.floor(s.length / 2)]; };
      const offs = [-Math.round(h * 0.12), 0, Math.round(h * 0.12)];
      const xsL = [], xsR = [], ysT = [], ysB = [];
      for (const dy of offs) {
        const y = Math.max(1, Math.min(h - 2, cy0 + dy));
        let lx = 0;
        for (let x = cx0; x >= 0; x--) { if (alphaAt(x, y) > 110) { lx = x; break; } }
        let rx = w - 1;
        for (let x = cx0; x < w; x++) { if (alphaAt(x, y) > 110) { rx = x; break; } }
        xsL.push(lx); xsR.push(rx);
      }
      for (const dx of offs) {
        const x = Math.max(1, Math.min(w - 2, cx0 + dx));
        let ty = 0;
        for (let y = cy0; y >= 0; y--) { if (alphaAt(x, y) > 110) { ty = y; break; } }
        let by = h - 1;
        for (let y = cy0; y < h; y++) { if (alphaAt(x, y) > 110) { by = y; break; } }
        ysT.push(ty); ysB.push(by);
      }
      const x0 = median(xsL), x1 = median(xsR), y0 = median(ysT), y1 = median(ysB);
      const hw = x1 - x0, hh = y1 - y0;
      if (hw > w * 0.35 && hh > h * 0.35) {
        res = { x0, y0, x1, y1, w: hw, h: hh, cx: (x0 + x1) * 0.5, cy: (y0 + y1) * 0.5 };
      }
    } catch (_e) {}
    _frameHoleCache.set(img, res);
    return res;
  }

  // ---- Real-Time WebGL 3D Battle Arena Renderer (`Scene_SC_PVE` + Rotating Planets + Unity Blue Metallic Lighting) ----
  function b64ToBytes(b64) {
    const bin = atob(b64);
    const len = bin.length;
    const out = new Uint8Array(len);
    for (let i = 0; i < len; i++) out[i] = bin.charCodeAt(i);
    return out;
  }

  async function initBattleArena3D(inst) {
    stopArena3D(inst);
    try {
      const data = await api("ui_battle_arena_3d", {});
      if (!inst.scene || inst.sceneId !== "battle_main") return;
      if (!data || data.mode !== "arena_3d" || !(data.draws || []).length) {
        inst.arena3dCanvas = null;
        const im = await loadImg(`/api/media/battle_scene_tex/_current?v=${_ver}`);
        inst.extraBackdropImg = im;
        renderCanvas(inst);
        return;
      }

      const texNames = Array.from(new Set(data.draws.map((d) => d.tex).filter(Boolean)));
      const [skyImg, ...texImgs] = await Promise.all([
        loadImg(`/api/media/battle_scene_tex/${encodeURIComponent(data.skybox_tex || "beijing_02")}?v=${_ver}`),
        ...texNames.map((tn) => loadImg(`/api/media/battle_scene_tex/${encodeURIComponent(tn)}?v=${_ver}`)),
      ]);
      inst.extraBackdropImg = skyImg;
      const texMap = new Map();
      texNames.forEach((tn, idx) => { if (texImgs[idx]) texMap.set(tn, texImgs[idx]); });

      const w = inst.scene.canvas_w;
      const h = inst.scene.canvas_h;
      const cv = document.createElement("canvas");
      cv.width = w;
      cv.height = h;
      const gl =
        cv.getContext("webgl", { alpha: true, antialias: true, preserveDrawingBuffer: true, depth: true }) ||
        cv.getContext("experimental-webgl", { alpha: true, antialias: true, preserveDrawingBuffer: true, depth: true });
      if (!gl) {
        renderCanvas(inst);
        return;
      }

      const vsSrc = `
        precision highp float;
        attribute vec3 aPos;
        attribute vec3 aNorm;
        attribute vec2 aUv;
        uniform mat4 uProj;
        uniform vec3 uCamPos;
        uniform vec3 uPivot;
        uniform vec3 uRotRad;
        varying vec2 vUv;
        varying vec3 vNorm;
        varying vec3 vWorldPos;
        varying float vDist;

        vec3 rotEuler(vec3 p, vec3 r) {
          float cx = cos(r.x), sx = sin(r.x);
          float cy = cos(r.y), sy = sin(r.y);
          // Rotate around Y then X (smooth planet spin)
          vec3 p1 = vec3(p.x * cy + p.z * sy, p.y, -p.x * sy + p.z * cy);
          return vec3(p1.x, p1.y * cx - p1.z * sx, p1.y * sx + p1.z * cx);
        }

        void main() {
          vec3 localP = rotEuler(aPos, uRotRad);
          vec3 worldP = localP + uPivot;
          vec3 worldN = normalize(rotEuler(aNorm, uRotRad));
          vec3 rel = worldP - uCamPos;
          // Unity LH (+Z forward) -> WebGL RH (-Z forward)
          vec4 viewPos = vec4(rel.x, rel.y, -rel.z, 1.0);
          gl_Position = uProj * viewPos;
          vUv = aUv;
          vNorm = worldN;
          vWorldPos = worldP;
          vDist = length(rel);
        }`;

      const fsSrc = `
        precision highp float;
        uniform sampler2D uTex;
        uniform float uHasTex;
        uniform int uMode; // 0=lit, 1=emissive, 2=planet, 3=energy_ring
        uniform vec4 uBaseColor;
        uniform vec3 uEmission;
        uniform vec3 uRimColor;
        uniform vec3 uTintColor;
        uniform vec3 uDeepColor;
        uniform float uRimPower;
        uniform float uSmoothness;
        uniform vec3 uCamPos;
        uniform vec3 uFogColor;
        uniform vec3 uAmbEq;
        uniform vec3 uAmbGr;
        uniform float uHighlight;
        varying vec2 vUv;
        varying vec3 vNorm;
        varying vec3 vWorldPos;
        varying float vDist;

        vec3 softTone(vec3 c) {
          return c / (vec3(1.0) + c * 0.42);
        }

        void main() {
          vec4 tc = uHasTex > 0.5 ? texture2D(uTex, vUv) : vec4(1.0);
          if (uHasTex > 0.5 && tc.a < 0.04) discard;
          vec3 N = normalize(vNorm);
          vec3 V = normalize(uCamPos - vWorldPos);
          float ndotv = max(dot(N, V), 0.0);
          vec3 col = vec3(0.0);
          float outAlpha = tc.a;

          if (uMode == 3) {
            // Scene_SC_PVE_04: central translucent deep-blue energy glass disc
            float rad = clamp(length(vWorldPos.xz) / 5.6, 0.0, 1.0);
            float rimGlow = pow(rad, 2.2) * 0.65 + pow(1.0 - ndotv, 2.0) * 0.35;
            vec3 cBase = uDeepColor * 1.45 + vec3(0.02, 0.22, 0.55) * (0.35 + 0.65 * rad);
            vec3 cEdge = min(uTintColor, vec3(0.3, 0.85, 1.35)) * rimGlow * 0.55;
            col = softTone(cBase + cEdge);
            outAlpha = clamp(0.18 + 0.36 * pow(rad, 1.6), 0.14, 0.58);
          } else if (uMode == 2) {
            // Scene_SC_PVE_06/07/08: ShaderGraph glowing cosmic planets with Fresnel rim
            vec3 tint = mix(vec3(1.0), min(uTintColor, vec3(1.35, 1.55, 2.2)), 0.55);
            vec3 body = tc.rgb * tint * 1.18;
            vec3 rim = uRimColor * pow(1.0 - ndotv, max(1.4, uRimPower * 0.58)) * 0.95;
            col = softTone(body + rim);
            float pfog = clamp((vDist - 120.0) / 1400.0, 0.0, 0.22);
            col = mix(col, uFogColor * 0.95, pfog);
          } else if (uMode == 1) {
            // Scene_SC_PVE_D_01_E / _E_1: bright cyan/ice-blue glowing arena rings & trim strips
            vec3 em = tc.rgb * uEmission * 1.05;
            col = softTone(em + tc.rgb * uBaseColor.rgb * 0.35);
          } else {
            // Scene_SC_PVE_D_01 / _01_1: deep-sea blue metallic arena deck & archway
            vec3 ldir1 = normalize(vec3(-0.25, 0.72, -0.65));
            vec3 ldir2 = normalize(vec3(0.55, 0.45, 0.55));
            float diff1 = max(dot(N, ldir1), 0.0);
            float diff2 = max(dot(N, ldir2), 0.0);
            vec3 amb = mix(uAmbGr, uAmbEq, clamp(N.y * 0.5 + 0.5, 0.0, 1.0)) * 1.15;
            float ringLight = clamp(1.0 - abs(length(vWorldPos.xz) - 4.8) / 8.5, 0.0, 1.0);
            vec3 areaCol = vec3(0.42, 0.68, 1.0) * (0.38 + 0.62 * ringLight) * (0.45 + 0.55 * max(N.y, 0.0));
            vec3 H1 = normalize(ldir1 + V);
            float specPow = mix(10.0, 48.0, clamp(uSmoothness, 0.0, 1.0));
            float spec = pow(max(dot(N, H1), 0.0), specPow) * (0.28 + 0.45 * uSmoothness);
            vec3 baseRgb = tc.rgb * uBaseColor.rgb;
            vec3 litCol = baseRgb * (amb + vec3(0.75, 0.88, 1.0) * diff1 * 0.85 + vec3(0.32, 0.55, 0.92) * diff2 * 0.45 + areaCol);
            vec3 rimSpec = vec3(0.22, 0.62, 0.98) * (spec + pow(1.0 - ndotv, 3.2) * 0.24 * (0.3 + uSmoothness));
            vec3 emitGlow = tc.rgb * uEmission * 1.15;
            col = softTone(litCol + rimSpec + emitGlow);
            float fog = clamp((vDist - 8.0) / 145.0, 0.0, 0.36);
            col = mix(col, uFogColor * 0.72, fog);
          }

          if (uHighlight > 0.01) {
            float rimHi = pow(1.0 - ndotv, 1.8) * 0.65 + 0.35;
            vec3 hiCol = vec3(0.22, 0.92, 1.0) * (0.45 + 0.55 * rimHi);
            col = mix(col, hiCol, clamp(uHighlight * 0.55, 0.0, 0.72)) + vec3(0.08, 0.36, 0.58) * uHighlight;
          }
          gl_FragColor = vec4(clamp(col, 0.0, 1.0), outAlpha);
        }`;

      function compileShader(type, src) {
        const s = gl.createShader(type);
        gl.shaderSource(s, src);
        gl.compileShader(s);
        if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
          throw new Error("Arena3D shader compile error: " + gl.getShaderInfoLog(s));
        }
        return s;
      }
      const prog = gl.createProgram();
      gl.attachShader(prog, compileShader(gl.VERTEX_SHADER, vsSrc));
      gl.attachShader(prog, compileShader(gl.FRAGMENT_SHADER, fsSrc));
      gl.linkProgram(prog);
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
        throw new Error("Arena3D program link error: " + gl.getProgramInfoLog(prog));
      }
      gl.useProgram(prog);

      const fovRad = ((data.camera && data.camera.fov) || 34.86) * Math.PI / 180.0;
      const aspect = w / h;
      const near = 0.3, far = 1400.0;
      const f = 1.0 / Math.tan(fovRad * 0.5);
      const nf = 1.0 / (near - far);
      const proj = new Float32Array([
        f / aspect, 0, 0, 0,
        0, f, 0, 0,
        0, 0, (far + near) * nf, -1,
        0, 0, (2 * far * near) * nf, 0,
      ]);

      const camPos = (data.camera && data.camera.pos) || [0, 2.31, -12.74];
      const lgt = data.lighting || {};
      const fogCol = lgt.fog_color || [0.14, 0.305, 0.368];
      const ambEq = lgt.ambient_equator || [0.252, 0.392, 0.491];
      const ambGr = lgt.ambient_ground || [0.049, 0.049, 0.198];

      gl.uniformMatrix4fv(gl.getUniformLocation(prog, "uProj"), false, proj);
      gl.uniform3f(gl.getUniformLocation(prog, "uCamPos"), camPos[0], camPos[1], camPos[2]);
      gl.uniform3f(gl.getUniformLocation(prog, "uFogColor"), fogCol[0], fogCol[1], fogCol[2]);
      gl.uniform3f(gl.getUniformLocation(prog, "uAmbEq"), ambEq[0], ambEq[1], ambEq[2]);
      gl.uniform3f(gl.getUniformLocation(prog, "uAmbGr"), ambGr[0], ambGr[1], ambGr[2]);
      gl.uniform1i(gl.getUniformLocation(prog, "uTex"), 0);

      // Upload textures once
      const glTexByName = new Map();
      const glTexes = [];
      for (const [tn, im] of texMap.entries()) {
        const t = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, t);
        gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.REPEAT);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, im);
        glTexByName.set(tn, t);
        glTexes.push(t);
      }

      const modeId = (m) => (m === "emissive" ? 1 : m === "planet" ? 2 : m === "energy_ring" ? 3 : 0);
      const drawOrder = (m) => (m === "planet" ? 0 : m === "lit" ? 1 : m === "emissive" ? 2 : 3);
      const sortedDraws = [...data.draws].sort((a, b) => drawOrder(a.mode) - drawOrder(b.mode));

      const gpuDraws = [];
      for (const d of sortedDraws) {
        const glTex = d.tex ? glTexByName.get(d.tex) : null;
        if (d.tex && !glTex) continue;
        const vBytes = b64ToBytes(d.verts_b64);
        const iBytes = b64ToBytes(d.idx_b64);
        const vb = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, vb);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(vBytes.buffer), gl.STATIC_DRAW);
        const ib = gl.createBuffer();
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, ib);
        gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(iBytes.buffer), gl.STATIC_DRAW);
        const rspd = d.rot_speed || [0, 0, 0];
        // Convert Unity per-frame rotation speed into graceful radians/sec matching live in-game spin
        const radPerSec = [
          Math.max(-0.35, Math.min(0.35, rspd[0] * 3.8)),
          Math.max(-0.42, Math.min(0.42, (Math.abs(rspd[1]) > 0.0001 ? Math.sign(rspd[1]) * Math.max(0.015, Math.abs(rspd[1])) : 0) * 5.2)),
          0,
        ];
        gpuDraws.push({
          vb, ib, icount: d.icount, glTex,
          texName: d.tex || "",
          mode: modeId(d.mode),
          isTransparent: d.mode === "energy_ring",
          baseColor: d.base_color || [1, 1, 1, 1],
          emission: d.emission || [0, 0, 0],
          rimColor: d.rim_color || [0, 0, 0],
          tintColor: d.tint_color || [1, 1, 1],
          deepColor: d.deep_color || [0, 0.05, 0.25],
          rimPower: d.rim_power || 3.0,
          smoothness: d.smoothness || 0.2,
          pivot: d.pivot || [0, 0, 0],
          radPerSec,
          hasAnim: Math.abs(radPerSec[0]) + Math.abs(radPerSec[1]) > 1e-5,
        });
      }

      const locPos = gl.getAttribLocation(prog, "aPos");
      const locNorm = gl.getAttribLocation(prog, "aNorm");
      const locUv = gl.getAttribLocation(prog, "aUv");
      const uHasTex = gl.getUniformLocation(prog, "uHasTex");
      const uMode = gl.getUniformLocation(prog, "uMode");
      const uBaseColor = gl.getUniformLocation(prog, "uBaseColor");
      const uEmission = gl.getUniformLocation(prog, "uEmission");
      const uRimColor = gl.getUniformLocation(prog, "uRimColor");
      const uTintColor = gl.getUniformLocation(prog, "uTintColor");
      const uDeepColor = gl.getUniformLocation(prog, "uDeepColor");
      const uRimPower = gl.getUniformLocation(prog, "uRimPower");
      const uSmoothness = gl.getUniformLocation(prog, "uSmoothness");
      const uPivot = gl.getUniformLocation(prog, "uPivot");
      const uRotRad = gl.getUniformLocation(prog, "uRotRad");
      const uHighlight = gl.getUniformLocation(prog, "uHighlight");

      function drawFrame(elapsedSec) {
        gl.viewport(0, 0, w, h);
        gl.clearColor(0, 0, 0, 0);
        gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
        gl.enable(gl.DEPTH_TEST);
        gl.depthFunc(gl.LEQUAL);
        gl.enable(gl.BLEND);
        gl.useProgram(prog);

        const nowMs = performance.now();
        const fcs = inst.arenaFocus;
        const focusActive = !!(fcs && fcs.untilTs > nowMs);
        const pulse = focusActive ? (0.45 + 0.55 * (0.5 + 0.5 * Math.sin(elapsedSec * 7.2))) : 0.0;

        for (const d of gpuDraws) {
          gl.bindBuffer(gl.ARRAY_BUFFER, d.vb);
          gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, d.ib);
          gl.enableVertexAttribArray(locPos);
          gl.vertexAttribPointer(locPos, 3, gl.FLOAT, false, 32, 0);
          gl.enableVertexAttribArray(locNorm);
          gl.vertexAttribPointer(locNorm, 3, gl.FLOAT, false, 32, 12);
          gl.enableVertexAttribArray(locUv);
          gl.vertexAttribPointer(locUv, 2, gl.FLOAT, false, 32, 24);

          if (d.glTex) {
            gl.activeTexture(gl.TEXTURE0);
            gl.bindTexture(gl.TEXTURE_2D, d.glTex);
            gl.uniform1f(uHasTex, 1.0);
          } else {
            gl.uniform1f(uHasTex, 0.0);
          }

          if (d.isTransparent) {
            gl.depthMask(false);
            gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
          } else {
            gl.depthMask(true);
            gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
          }

          const hiVal = (focusActive && fcs.mode === "sky_3d" && fcs.texName && d.texName === fcs.texName) ? pulse : 0.0;
          gl.uniform1i(uMode, d.mode);
          gl.uniform4f(uBaseColor, d.baseColor[0], d.baseColor[1], d.baseColor[2], d.baseColor[3]);
          gl.uniform3f(uEmission, d.emission[0], d.emission[1], d.emission[2]);
          gl.uniform3f(uRimColor, d.rimColor[0], d.rimColor[1], d.rimColor[2]);
          gl.uniform3f(uTintColor, d.tintColor[0], d.tintColor[1], d.tintColor[2]);
          gl.uniform3f(uDeepColor, d.deepColor[0], d.deepColor[1], d.deepColor[2]);
          gl.uniform1f(uRimPower, d.rimPower);
          gl.uniform1f(uSmoothness, d.smoothness);
          gl.uniform3f(uPivot, d.pivot[0], d.pivot[1], d.pivot[2]);
          gl.uniform3f(uRotRad, elapsedSec * d.radPerSec[0], elapsedSec * d.radPerSec[1], 0.0);
          gl.uniform1f(uHighlight, hiVal);

          gl.drawElements(gl.TRIANGLES, d.icount, gl.UNSIGNED_SHORT, 0);
        }
        gl.depthMask(true);
      }

      drawFrame(0);
      inst.arena3dCanvas = cv;
      renderCanvas(inst);

      const hasAnyAnim = gpuDraws.some((d) => d.hasAnim);
      const player = { gl, gpuDraws, glTexes, drawFrame, alive: true, rafId: 0, startTs: performance.now(), lastDrawTs: 0 };
      inst.arena3dPlayer = player;

      if (hasAnyAnim) {
        function tick(now) {
          if (!player.alive) return;
          const el = document.getElementById(`${inst.containerId}-canvas`);
          if (!el || !el.isConnected || inst.sceneId !== "battle_main") {
            stopArena3D(inst);
            return;
          }
          // Smooth ~30fps planet spin when visible (zero cost when hidden/switched tab)
          if (el.offsetParent !== null && !document.hidden && (now - player.lastDrawTs) >= 32) {
            player.lastDrawTs = now;
            drawFrame((now - player.startTs) / 1000.0);
            renderCanvas(inst);
          }
          player.rafId = requestAnimationFrame(tick);
        }
        player.rafId = requestAnimationFrame(tick);
      }
    } catch (_e) {
      console.error("[SeerSkin Arena3D]", _e);
      inst.arena3dCanvas = null;
      const im = await loadImg(`/api/media/battle_scene_tex/_current?v=${_ver}`);
      inst.extraBackdropImg = im;
      renderCanvas(inst);
    }
  }

  const _instances = new Map();

  function spriteUrl(bundle, item) {
    return `/api/media/any_ui_sprite/${encodeURIComponent(bundle)}/${encodeURIComponent(item)}?v=${_ver}`;
  }

  async function mount(containerId, sceneId, opts = {}) {
    const root = document.getElementById(containerId);
    if (!root) return;

    const prev = _instances.get(containerId);
    if (prev) {
      stopSpineSlot(prev, "spinePlayer");
      stopSpineSlot(prev, "lobbyBgSpine");
      stopArena3D(prev);
    }

    const inst = prev || {
      containerId,
      sceneId,
      scene: null,
      bitmaps: new Map(),
      extraBackdropImg: null,
      arena3dCanvas: null,
      arena3dPlayer: null,
      samplePetImg: null,
      battleDemoImgs: { leftBody: null, rightBody: null, leftHead: null, rightHead: null },
      bpHeadImgs: new Map(),
      hpFrameImg: null,
      hpFrameKey: "",
      hpFrameAccImg: null,
      hpFrameAccKey: "",
      showSubHpBar: false,
      subHpImgs: { bg: null, fill: null },
      customHeadFrame: null, // {item, label, img, petId, petName, petHeadImg}
      headFrameDrawerOpen: false,
      headFrameDrawerQuery: "",
      petTypeQuery: "",
      petTypeFilter: "all", // all | single | double | mod
      spinePlayer: null,
      lobbyBgSpine: null,
      lobbyBgPrefix: "",
      variantOverrides: new Map(), // groupId -> {bundle, item, label, img}
      showText: true,
      showPet: true,
      showSpine: true,
      showModOutline: true,
      hoverLayer: null,
      selectedHits: [],
      selectedIndex: 0,
      variantCache: new Map(),
      onChanged: opts.onChanged || null,
    };
    inst.sceneId = sceneId;
    inst.arena3dCanvas = null;
    inst.variantOverrides = new Map();
    if (opts.onChanged) inst.onChanged = opts.onChanged;
    _instances.set(containerId, inst);

    root.innerHTML = `
      <div class="card" style="padding:12px;margin:0 0 12px 0;background:var(--bg);border:1px solid rgba(59,130,246,0.35)">
        <div class="row" style="justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px">
          <div>
            <b style="font-size:13.5px" id="${containerId}-title">🖥️ 正在拼装游戏实机画面...</b>
            <div style="font-size:11.5px;color:var(--text-sec)" id="${containerId}-desc">正在读取 Unity UI Prefab 真实坐标与跨包贴图...</div>
          </div>
          <div class="row" style="gap:6px;flex-wrap:wrap;align-items:center">
            <select class="input" id="${containerId}-hp-sel" style="display:none;width:195px;padding:3px 8px;font-size:11.5px"></select>
            <label id="${containerId}-subhp-wrap" style="font-size:11.5px;display:none;align-items:center;gap:4px;cursor:pointer" title="叠加显示混元天尊等特殊机制精灵的次级黄色血条（兼容全部血条皮肤）">
              <input type="checkbox" id="${containerId}-chk-subhp" ${inst.showSubHpBar ? "checked" : ""} /> 混元次级黄条
            </label>
            <select class="input" id="${containerId}-lbg-sel" style="display:none;width:215px;padding:3px 8px;font-size:11.5px"></select>
            <label style="font-size:11.5px;display:flex;align-items:center;gap:4px;cursor:pointer">
              <input type="checkbox" id="${containerId}-chk-txt" ${inst.showText ? "checked" : ""} /> 显示文字
            </label>
            <label id="${containerId}-pet-wrap" style="font-size:11.5px;display:none;align-items:center;gap:4px;cursor:pointer">
              <input type="checkbox" id="${containerId}-chk-pet" ${inst.showPet ? "checked" : ""} /> 显示示例精灵
            </label>
            <label id="${containerId}-spine-wrap" style="font-size:11.5px;display:none;align-items:center;gap:4px;cursor:pointer">
              <input type="checkbox" id="${containerId}-chk-spine" ${inst.showSpine ? "checked" : ""} /> 动态年费立绘
            </label>
            <label style="font-size:11.5px;display:flex;align-items:center;gap:4px;cursor:pointer">
              <input type="checkbox" id="${containerId}-chk-mod" ${inst.showModOutline ? "checked" : ""} /> 标出已改项
            </label>
            <button class="btn btn-sm btn-teal" id="${containerId}-btn-vid" style="display:none" title="替换该界面的动态循环背景视频 (MP4)">🎬 换动态视频(MP4)</button>
            <button class="btn btn-sm" id="${containerId}-btn-reload" title="刷新实机拼图">🔄 刷新画面</button>
          </div>
        </div>
        <div style="position:relative;width:100%;border-radius:10px;overflow:hidden;border:1px solid var(--border);background:#080e1d">
          <video id="${containerId}-bgvideo" autoplay loop muted playsinline style="display:none;position:absolute;inset:0;width:100%;height:100%;object-fit:cover;pointer-events:none"></video>
          <canvas id="${containerId}-canvas" style="position:relative;z-index:2;width:100%;height:auto;display:block;cursor:crosshair"></canvas>
          <div id="${containerId}-hud" style="position:absolute;z-index:3;left:10px;bottom:10px;padding:4px 10px;border-radius:7px;background:rgba(10,16,32,0.86);color:#e2e8f0;font-size:11.5px;border:1px solid rgba(56,189,248,0.45);pointer-events:none;max-width:42%;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">
            💡 鼠标移到画面上预览各部件，<b>直接点击你想改的位置</b>即可查看同位置全部变体并裁剪替换！
          </div>
        </div>
        <div id="${containerId}-picker" style="margin-top:10px"></div>
      </div>`;

    const canvas = document.getElementById(`${containerId}-canvas`);
    const bgVideo = document.getElementById(`${containerId}-bgvideo`);
    const hud = document.getElementById(`${containerId}-hud`);
    const picker = document.getElementById(`${containerId}-picker`);

    document.getElementById(`${containerId}-chk-txt`).onchange = (e) => { inst.showText = e.target.checked; renderCanvas(inst); };
    document.getElementById(`${containerId}-chk-pet`).onchange = (e) => { inst.showPet = e.target.checked; renderCanvas(inst); };
    document.getElementById(`${containerId}-chk-spine`).onchange = (e) => { inst.showSpine = e.target.checked; renderCanvas(inst); };
    document.getElementById(`${containerId}-chk-mod`).onchange = (e) => { inst.showModOutline = e.target.checked; renderCanvas(inst); };
    document.getElementById(`${containerId}-chk-subhp`).onchange = async (e) => {
      inst.showSubHpBar = e.target.checked;
      if (inst.showSubHpBar && (!inst.subHpImgs || !inst.subHpImgs.fill)) {
        const [bgIm, fillIm] = await Promise.all([
          loadImg(spriteUrl("game_ui_battle", "imgHpdi4")),
          loadImg(spriteUrl("game_ui_battle", "imgHp4 1")),
        ]);
        inst.subHpImgs = { bg: bgIm, fill: fillIm };
      }
      renderCanvas(inst);
      const pk = document.getElementById(`${containerId}-picker`);
      if (pk && inst.selectedHits && inst.selectedHits.length) renderHitPicker(inst, pk);
    };
    document.getElementById(`${containerId}-btn-reload`).onclick = () => {
      bumpVer();
      _imgCache.clear();
      inst.variantCache.clear();
      mount(containerId, inst.sceneId, opts);
    };

    try {
      const scene = await api("ui_visual_scene", { scene_id: sceneId });
      inst.scene = scene;
      inst.bitmaps = new Map();
      inst.hoverLayer = null;
      inst.selectedHits = [];
      inst.variantCache.clear();

      const titleEl = document.getElementById(`${containerId}-title`);
      const descEl = document.getElementById(`${containerId}-desc`);
      if (titleEl) titleEl.textContent = `${scene.title}（可点选 ${scene.editable_unique_count} 个真实部件）`;
      if (descEl) descEl.textContent = scene.desc;

      const petWrap = document.getElementById(`${containerId}-pet-wrap`);
      if (petWrap) petWrap.style.display = (scene.sample_pet_overlay || scene.battle_demo_pets || scene.bp_demo_pets) ? "flex" : "none";

      const spineWrap = document.getElementById(`${containerId}-spine-wrap`);
      if (spineWrap) spineWrap.style.display = scene.spine_overlay ? "flex" : "none";

      const vidBtn = document.getElementById(`${containerId}-btn-vid`);
      if (vidBtn) {
        if (scene.video_backdrop && scene.video_backdrop.slot_id) {
          vidBtn.style.display = "inline-flex";
          vidBtn.onclick = () => replaceVideoBackdrop(scene.video_backdrop.slot_id, scene.video_backdrop.label, vidBtn, containerId);
        } else {
          vidBtn.style.display = "none";
        }
      }

      // Live looping HTML5 <video> backdrop (e.g. Weekly Login Screen `game_videos_welcome_loop`)
      if (bgVideo) {
        if (scene.video_backdrop && scene.video_backdrop.live_play && scene.video_backdrop.slot_id) {
          bgVideo.style.display = "block";
          bgVideo.src = `/api/media/startup_video/${encodeURIComponent(scene.video_backdrop.slot_id)}?v=${_ver}`;
          bgVideo.play().catch(() => {});
        } else {
          bgVideo.pause();
          bgVideo.removeAttribute("src");
          bgVideo.style.display = "none";
        }
      }

      const hpSel = document.getElementById(`${containerId}-hp-sel`);
      const subHpWrap = document.getElementById(`${containerId}-subhp-wrap`);
      if (hpSel) {
        const hpOpts = scene.hp_frame_preview_options || [];
        if (hpOpts.length) {
          hpSel.style.display = "inline-block";
          if (subHpWrap) subHpWrap.style.display = "flex";
          hpSel.innerHTML = hpOpts.map((o) => `<option value="${esc(o.id)}">${esc(o.label)}</option>`).join("");
          hpSel.value = inst.hpFrameKey || "";
          hpSel.onchange = async () => {
            inst.hpFrameKey = hpSel.value;
            inst.hpFrameAccKey = "";
            inst.hpFrameAccImg = null;
            if (!inst.hpFrameKey) {
              inst.hpFrameImg = null;
            } else {
              const [bn, it] = inst.hpFrameKey.split("::");
              inst.hpFrameImg = await loadImg(spriteUrl(bn, it));
            }
            renderCanvas(inst);
          };
        } else {
          hpSel.style.display = "none";
          if (subHpWrap) subHpWrap.style.display = "none";
        }
      }

      // HD Lobby Dynamic Background selector (linked with 主页动态背景 BG1/BG2/BG3 + MP4 Video Wallpaper!)
      const lbgSel = document.getElementById(`${containerId}-lbg-sel`);
      async function applyLobbyBgPreview(prefix, liveInfo) {
        stopSpineSlot(inst, "lobbyBgSpine");
        inst.lobbyBgPrefix = prefix;
        if (prefix === "__VIDEO__" && bgVideo) {
          inst.extraBackdropImg = null;
          inst.lobbyVideoPlaying = true;
          bgVideo.style.display = "block";
          bgVideo.src = `/api/media/lobby_bg_video?v=${_ver}`;
          bgVideo.play().catch(() => {});
          renderCanvas(inst);
          return;
        }
        inst.lobbyVideoPlaying = false;
        if (bgVideo && !(scene.video_backdrop && scene.video_backdrop.live_play)) {
          bgVideo.pause();
          bgVideo.removeAttribute("src");
          bgVideo.style.display = "none";
        }
        if (liveInfo && liveInfo.mode === "custom_image" && prefix === "BG1") {
          inst.extraBackdropImg = await loadImg(`/api/media/lobby_bg_preview/bg1?v=${_ver}`);
          renderCanvas(inst);
        } else {
          inst.extraBackdropImg = null;
          await startSpinePlayer(
            inst,
            { bundle: "game_spine_mainpanel", prefix, coverMode: true, x_ratio: 0.5 },
            "lobbyBgSpine"
          );
          if (!inst.lobbyBgSpine) {
            const slotId = prefix === "BG2" ? "bg2" : prefix === "BG3" ? "bg3" : "bg1";
            inst.extraBackdropImg = await loadImg(`/api/media/lobby_bg_preview/${slotId}?v=${_ver}`);
            renderCanvas(inst);
          }
        }
      }

      if (lbgSel) {
        const linfo = scene.lobby_bg_live_info;
        if (linfo && (linfo.options || []).length) {
          lbgSel.style.display = "inline-block";
          const vidOpt = linfo.video_active
            ? `<option value="__VIDEO__">🎬 MP4 动态视频壁纸 ★当前生效</option>`
            : "";
          lbgSel.innerHTML =
            vidOpt +
            linfo.options
              .map((o) => {
                const tag = !linfo.video_active && o.id === linfo.active_prefix ? " ★当前生效" : "";
                return `<option value="${esc(o.id)}">${esc(o.label)}${tag}</option>`;
              })
              .join("");
          const initPfx = linfo.video_active ? "__VIDEO__" : (linfo.active_prefix || "BG1");
          lbgSel.value = initPfx;
          lbgSel.onchange = () => applyLobbyBgPreview(lbgSel.value, linfo);
          applyLobbyBgPreview(initPfx, linfo);
        } else {
          lbgSel.style.display = "none";
        }
      }

      canvas.width = scene.canvas_w;
      canvas.height = scene.canvas_h;

      inst.extraBackdropImg = null;
      if (scene.battle_arena_3d) {
        initBattleArena3D(inst);
      } else if (scene.battle_scene_backdrop) {
        loadImg(`/api/media/battle_scene_tex/_current?v=${_ver}`).then((im) => { inst.extraBackdropImg = im; renderCanvas(inst); });
      } else if (scene.lobby_bg_backdrop && !scene.lobby_spine_backdrop) {
        loadImg(`/api/media/lobby_bg_preview/bg1?v=${_ver}`).then((im) => { inst.extraBackdropImg = im; renderCanvas(inst); });
      }
      inst.samplePetImg = null;
      if (scene.sample_pet_overlay && scene.sample_pet_overlay.pid) {
        const spid = encodeURIComponent(scene.sample_pet_overlay.pid);
        loadImg(`/api/pet_thumb/${spid}?live=1&v=${_ver}`).then(async (im) => {
          inst.samplePetImg = im || (await loadImg(`/api/pa/pet_art/body/${spid}?v=${_ver}`));
          renderCanvas(inst);
        });
      }
      inst.battleDemoImgs = { leftBody: null, rightBody: null, leftHead: null, rightHead: null };
      if (scene.battle_demo_pets) {
        const lp = scene.battle_demo_pets.left;
        const rp = scene.battle_demo_pets.right;
        if (lp && lp.pid) {
          loadImg(`/api/pet_thumb/${encodeURIComponent(lp.pid)}?live=1&v=${_ver}`).then((im) => { inst.battleDemoImgs.leftBody = im; renderCanvas(inst); });
          loadImg(`/api/head/${encodeURIComponent(lp.pid)}?live=1&v=${_ver}`).then((im) => { inst.battleDemoImgs.leftHead = im; renderCanvas(inst); });
        }
        if (rp && rp.pid) {
          loadImg(`/api/pet_thumb/${encodeURIComponent(rp.pid)}?live=1&v=${_ver}`).then((im) => { inst.battleDemoImgs.rightBody = im; renderCanvas(inst); });
          loadImg(`/api/head/${encodeURIComponent(rp.pid)}?live=1&v=${_ver}`).then((im) => { inst.battleDemoImgs.rightHead = im; renderCanvas(inst); });
        }
      }
      inst.bpHeadImgs = new Map();
      if (scene.bp_demo_pets) {
        const bpPids = new Set();
        for (const arr of [scene.bp_demo_pets.left || [], scene.bp_demo_pets.right || []]) {
          for (const it of arr) {
            if (it && it.pid) bpPids.add(String(it.pid));
          }
        }
        Promise.all(
          Array.from(bpPids).map(async (pid) => {
            const im = await loadImg(`/api/head/${encodeURIComponent(pid)}?live=1&fallback=thumb&v=${_ver}`);
            if (im) inst.bpHeadImgs.set(pid, im);
          })
        ).then(() => renderCanvas(inst));
      }
      if (scene.spine_overlay) {
        startSpinePlayer(inst, scene.spine_overlay, "spinePlayer");
      }

      const uniqueKeys = new Map();
      for (const lyr of scene.layers || []) {
        if (lyr.kind === "image" && lyr.bundle && lyr.item) {
          const k = `${lyr.bundle}::${lyr.item}`;
          if (!uniqueKeys.has(k)) uniqueKeys.set(k, { bundle: lyr.bundle, item: lyr.item });
        }
      }

      renderCanvas(inst);
      let loadedCnt = 0;
      const totalUnique = uniqueKeys.size;
      const entries = Array.from(uniqueKeys.entries());
      const batchSize = 18;
      for (let i = 0; i < entries.length; i += batchSize) {
        if (_instances.get(containerId) !== inst || inst.scene !== scene) return;
        const chunk = entries.slice(i, i + batchSize);
        await Promise.all(
          chunk.map(async ([k, info]) => {
            const im = await loadImg(spriteUrl(info.bundle, info.item));
            if (im) inst.bitmaps.set(k, im);
            loadedCnt++;
          })
        );
        renderCanvas(inst);
      }
      if (hud) {
        hud.innerHTML = `✨ 实机拼图就绪（${loadedCnt}/${totalUnique} 张贴图）· <b>直接点击任意部位，可查看并切换预览同位置全部变体！</b>`;
      }

      function getCanvasPoint(ev) {
        const rect = canvas.getBoundingClientRect();
        return {
          x: ((ev.clientX - rect.left) / rect.width) * canvas.width,
          y: ((ev.clientY - rect.top) / rect.height) * canvas.height,
        };
      }

      function hitTest(x, y) {
        const hits = [];
        const seen = new Set();
        const lyrs = (inst.scene && inst.scene.layers) || [];
        for (let i = lyrs.length - 1; i >= 0; i--) {
          const l = lyrs[i];
          if (l.kind !== "image" || !l.editable) continue;
          if (x >= l.x && x <= l.x + l.w && y >= l.y && y <= l.y + l.h) {
            const key = `${l.bundle}::${l.item}`;
            if (seen.has(key)) continue;
            seen.add(key);
            hits.push(l);
          }
        }
        return hits;
      }

      canvas.onmousemove = (ev) => {
        const pt = getCanvasPoint(ev);
        const hits = hitTest(pt.x, pt.y);
        const top = hits[0] || null;
        if (top !== inst.hoverLayer) {
          inst.hoverLayer = top;
          renderCanvas(inst);
          if (hud) {
            if (top) {
              const vhint = top.variant_group ? " · ✨ 含多款同位置变体（点击展开并切换预览）" : "";
              const more = hits.length > 1 ? `（共叠 ${hits.length} 层）` : "";
              hud.innerHTML = `🎯 <b>${esc(top.label)}</b> · ${top.src_w}×${top.src_h} · <code>${esc(top.bundle)}</code> ${more}${vhint}`;
            } else {
              hud.innerHTML = `💡 鼠标移到画面上预览各部件，<b>直接点击你想改的位置</b>即可查看同位置全部变体并裁剪替换！`;
            }
          }
        }
      };

      canvas.onmouseleave = () => {
        if (inst.hoverLayer) {
          inst.hoverLayer = null;
          renderCanvas(inst);
        }
      };

      canvas.onclick = (ev) => {
        const pt = getCanvasPoint(ev);
        const hits = hitTest(pt.x, pt.y);
        inst.selectedHits = hits;
        inst.selectedIndex = 0;
        renderCanvas(inst);
        renderHitPicker(inst, picker);
      };
    } catch (e) {
      root.innerHTML = `<div class="card" style="padding:12px;color:var(--danger)">加载实机拼图失败：${esc(e.message)}</div>`;
    }
  }

  function renderCanvas(inst) {
    const canvas = document.getElementById(`${inst.containerId}-canvas`);
    if (!canvas || !inst.scene) return;
    const ctx = canvas.getContext("2d");
    const { canvas_w: cw, canvas_h: ch, layers } = inst.scene;
    ctx.clearRect(0, 0, cw, ch);

    const hasLiveVideo = !!(
      (inst.scene.video_backdrop && inst.scene.video_backdrop.live_play) ||
      inst.lobbyVideoPlaying
    );
    if (!hasLiveVideo) {
      const grad = ctx.createLinearGradient(0, 0, 0, ch);
      grad.addColorStop(0, "#0b152b");
      grad.addColorStop(1, "#070c18");
      ctx.fillStyle = grad;
      ctx.fillRect(0, 0, cw, ch);
    }

    // 1. HD Lobby Dynamic Spine Backdrop (`game_spine_mainpanel` BG1/BG2/BG3)
    if (!inst.lobbyVideoPlaying) {
      if (inst.lobbyBgSpine && inst.lobbyBgSpine.alive) {
        ctx.drawImage(inst.lobbyBgSpine.canvas, 0, 0, cw, ch);
      } else if (inst.extraBackdropImg) {
        const im = inst.extraBackdropImg;
        const scale = Math.max(cw / im.naturalWidth, ch / im.naturalHeight);
        const dw = im.naturalWidth * scale;
        const dh = im.naturalHeight * scale;
        ctx.drawImage(im, (cw - dw) * 0.5, (ch - dh) * 0.5, dw, dh);
      }
    }

    // 2. Real-time 3D Battle Arena (`Scene_SC_PVE`) rendered right on top of skybox
    const fcsNow = inst.arenaFocus && inst.arenaFocus.untilTs > performance.now() ? inst.arenaFocus : null;
    if (inst.arena3dCanvas) {
      ctx.save();
      if (fcsNow && fcsNow.mode === "wallpaper_2d") {
        ctx.globalAlpha = 0.22;
      } else if (fcsNow && fcsNow.mode === "sky_3d" && fcsNow.texName === "beijing_02") {
        ctx.globalAlpha = 0.38;
      }
      ctx.drawImage(inst.arena3dCanvas, 0, 0, cw, ch);
      ctx.restore();
      if (fcsNow && (fcsNow.mode === "wallpaper_2d" || fcsNow.texName === "beijing_02")) {
        ctx.save();
        ctx.strokeStyle = "rgba(56, 189, 248, 0.85)";
        ctx.lineWidth = 4;
        ctx.setLineDash([12, 8]);
        ctx.strokeRect(4, 4, cw - 8, ch - 8);
        ctx.restore();
      }
    }

    // 2b. Default Battle Demo Pets (e.g. 牛牛 left vs 吉尔 right) standing on the 3D arena!
    const demoPets = inst.scene.battle_demo_pets;
    if (demoPets && inst.showPet && inst.battleDemoImgs) {
      const pairs = [
        { cfg: demoPets.left, img: inst.battleDemoImgs.leftBody },
        { cfg: demoPets.right, img: inst.battleDemoImgs.rightBody },
      ];
      for (const p of pairs) {
        if (!p.cfg || !p.img) continue;
        const ph = p.cfg.h || 210;
        const pw = ph * (p.img.naturalWidth / Math.max(1, p.img.naturalHeight));
        const px = p.cfg.x || 340;
        const py = p.cfg.y || 390;
        // Soft ground shadow ellipse on the 3D arena deck
        ctx.save();
        ctx.fillStyle = "rgba(4, 10, 24, 0.42)";
        ctx.beginPath();
        ctx.ellipse(px, py + ph * 0.42, pw * 0.34, 14, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.translate(px, py);
        if (p.cfg.flip_x) ctx.scale(-1, 1);
        ctx.drawImage(p.img, -pw * 0.5, -ph * 0.5, pw, ph);
        ctx.restore();
      }
    }

    let petDrawn = false;
    let spineDrawn = false;
    const petOv = inst.scene.sample_pet_overlay;
    const selLayer = inst.selectedHits[inst.selectedIndex] || null;
    const vOvs = inst.variantOverrides || new Map();
    const rstWordL = vOvs.get("battle_restraint_word_left") || null;
    const rstWordR = vOvs.get("battle_restraint_word_right") || null;
    const rstArrowL = vOvs.get("battle_restraint_arrow_left") || null;
    const rstArrowR = vOvs.get("battle_restraint_arrow_right") || null;
    const ov5Cur = vOvs.get("fifth_skill_seal") || null;
    // `Diwumask` = PP-exhausted grey dim mask (keeps yellow icon/attr/text underneath!);
    // `lockskillmask_*` = active seal mask (replaces inner yellow disc with dark backdrop + seal graphic, keeping outer `diwubg` ring!)
    const fifthDimMask = !!(ov5Cur && ov5Cur.item === "Diwumask" && ov5Cur.img);
    const fifthSealed = !!(ov5Cur && ov5Cur.isOverlay && ov5Cur.img && ov5Cur.item !== "Diwumask");
    const ovNCur = vOvs.get("normal_skill_seal") || null;
    const normalSealed = !!(ovNCur && ovNCur.isOverlay && ovNCur.img && ovNCur.item !== "jineng1_Vfx");
    const hfOv = vOvs.get("battle_head_frame") || null;
    const showDefaultGoldFrame = !!(hfOv && hfOv.item === "battle_sp_head_kuang");
    const showDefaultSeffectBadge = !!(hfOv && hfOv.item === "battle_sp_head_kuang 1");
    const postSealOverlays = []; // Draw skill seal masks AFTER all skill text & attribute icons so they truly seal/cover them!

    for (let i = 0; i < layers.length; i++) {
      const l = layers[i];
      if (l.kind === "image") {
        const isRightInfo = (l.node_path || "").includes("OtherInfoPanel");
        const targetRightHf = selLayer && (selLayer.node_path || "").includes("OtherInfoPanel");
        const customHfAppliesHere = !!(
          inst.customHeadFrame &&
          inst.customHeadFrame.img &&
          ((!isRightInfo && !targetRightHf) || (isRightInfo && targetRightHf) || !selLayer)
        );

        // Hide default top-right `波` badge (`seffect_bg` / `imgSEffect`) unless user specifically previews `battle_sp_head_kuang 1`
        // (Normal non-exclusive pets like 可兹 & exclusive-frame pets like 圣光灵神/暴乱·格劳瑞 don't show the placeholder `波` badge covering avatar!)
        if ((l.node_name === "seffect_bg" || l.node_name === "imgSEffect") && !showDefaultSeffectBadge) {
          continue;
        }
        // When fifth skill is sealed (`lockskillmask_*`): hide yellow `diwu 1` & attribute icon while KEEPING outer blue/white tech ring `diwubg`!
        // (`Diwumask` PP-exhausted dim mask does NOT hide yellow icon/attribute/text!)
        if (fifthSealed && (l.node_path || "").includes("FifthSkillItem/content")) {
          continue;
        }
        // When normal skill is sealed: hide inner attribute icon so seal mask sits cleanly on the card
        if (normalSealed && (l.node_path || "").includes("NormalSkillItem") && l.node_name === "type_icon") {
          continue;
        }

        // Pre-compute synchronized avatar + frame rects when exclusive 214 headframe is active (prevents top cut-off & guarantees 0px drift!)
        let exclLayout = null;
        if (l.node_name === "head_frame" && customHfAppliesHere) {
          const frameImg = inst.customHeadFrame.img;
          const hole = measureFrameInnerHole(frameImg);
          const fw = frameImg.naturalWidth || 120;
          const fh = frameImg.naturalHeight || 120;
          const aw = 88, ah = 88;
          let cx = l.x + l.w * 0.5;
          let cy = l.y + l.h * 0.5;
          let dx = l.x, dy = l.y, dw = l.w, dh = l.h;
          if (hole && hole.w > 20 && hole.h > 20) {
            // Tight inner-hole fit (84px inner -> 2px snug overlap over 88x88 avatar, zero gap!)
            const scF = Math.max(84.0 / hole.w, 84.0 / hole.h);
            dw = fw * scF;
            dh = fh * scF;
            // Mirror hole center horizontally for right-side enemy panel (matches in-game OtherInfoPanel scale_x=-1!)
            const holeCx = isRightInfo ? (fw - hole.cx) : hole.cx;
            dx = cx - holeCx * scF;
            dy = cy - hole.cy * scF;
            // Shift BOTH frame and avatar down together if top emblem (e.g. 雷字) would clip above y=0
            if (dy < 1) {
              const shiftY = 1 - dy;
              dy += shiftY;
              cy += shiftY;
            }
          }
          exclLayout = { ax: cx - aw * 0.5, ay: cy - ah * 0.5, aw, ah, dx, dy, dw, dh };
        }

        // Draw avatar inside battle head frame at exact Unity `imgHead` bounds!
        if (demoPets && inst.showPet && inst.battleDemoImgs && l.node_name === "head_frame") {
          const chf = customHfAppliesHere ? inst.customHeadFrame : null;
          const him = (chf && chf.petHeadImg) ? chf.petHeadImg : (isRightInfo ? inst.battleDemoImgs.rightHead : inst.battleDemoImgs.leftHead);
          if (him) {
            const aw = exclLayout ? exclLayout.aw : 92;
            const ah = exclLayout ? exclLayout.ah : 90;
            const ax = exclLayout ? exclLayout.ax : (l.x + l.w * 0.5 - aw * 0.5);
            const ay = exclLayout ? exclLayout.ay : (l.y + l.h * 0.5 - ah * 0.5);
            ctx.save();
            ctx.beginPath();
            ctx.rect(ax, ay, aw, ah);
            ctx.clip();
            const scH = Math.max(aw / Math.max(1, him.naturalWidth), ah / Math.max(1, him.naturalHeight));
            const dw = him.naturalWidth * scH, dh = him.naturalHeight * scH;
            if (isRightInfo) {
              // Flip right-side avatar horizontally so enemy faces left toward player!
              ctx.translate(ax + aw * 0.5, ay + ah * 0.5);
              ctx.scale(-1, 1);
              ctx.drawImage(him, -dw * 0.5, -dh * 0.5, dw, dh);
            } else {
              ctx.drawImage(him, ax + (aw - dw) * 0.5, ay + (ah - dh) * 0.5, dw, dh);
            }
            ctx.restore();
          }
        }

        let im = inst.bitmaps.get(`${l.bundle}::${l.item}`);
        let forceContain = false;
        let skipDefaultDraw = false;

        // When an exclusive 214 headframe is equipped on this side, clip out the default blue avatar square on `petHeadBg 1`
        // so the blue square border never leaks through inside/around exclusive frames (like 狂怒之雷)!
        if (l.item === "petHeadBg 1" && customHfAppliesHere && im) {
          ctx.save();
          ctx.beginPath();
          if (isRightInfo) {
            ctx.rect(l.x, l.y, Math.max(0, l.w - 108), l.h);
          } else {
            ctx.rect(l.x + 108, l.y, Math.max(0, l.w - 108), l.h);
          }
          ctx.clip();
          drawLayerImage(ctx, im, l, false);
          ctx.restore();
          skipDefaultDraw = true;
        }

        // Battle head frame rendering:
        // - Default state (matches real in-game 可兹): clean blue `petHeadBg 1` frame, NO extra yellow `battle_sp_head_kuang` unless explicitly previewed!
        // - Exclusive 214 frame: synchronized tight inner-hole calibration with zero top cut-off & zero blue border leak!
        if (l.node_name === "head_frame") {
          if (customHfAppliesHere && exclLayout) {
            drawLayerImage(
              ctx,
              inst.customHeadFrame.img,
              { ...l, x: exclLayout.dx, y: exclLayout.dy, w: exclLayout.dw, h: exclLayout.dh, scale_x: isRightInfo ? -1 : 1, scale_y: 1, color: [1, 1, 1, 1], image_type: 0, preserve_aspect: false },
              false
            );
            skipDefaultDraw = true;
          } else if (showDefaultGoldFrame && im) {
            const hole = measureFrameInnerHole(im);
            const fw = im.naturalWidth || 119;
            const fh = im.naturalHeight || 119;
            let dx = l.x, dy = l.y, dw = l.w, dh = l.h;
            if (hole && hole.w > 20 && hole.h > 20) {
              const scF = Math.max(91.0 / hole.w, 90.0 / hole.h);
              dw = fw * scF;
              dh = fh * scF;
              const cx = l.x + l.w * 0.5;
              const cy = l.y + l.h * 0.5;
              const effScaleX = l.scale_x || 1;
              const holeCx = effScaleX < 0 ? (fw - hole.cx) : hole.cx;
              dx = cx - holeCx * scF;
              dy = cy - hole.cy * scF;
            }
            drawLayerImage(
              ctx,
              im,
              { ...l, x: dx, y: dy, w: dw, h: dh, scale_y: 1, color: [1, 1, 1, 1], image_type: 0, preserve_aspect: false },
              false
            );
            skipDefaultDraw = true;
          } else {
            // Clean default state (real in-game 可兹): rely on petHeadBg 1's native blue border without extra gold frame
            skipDefaultDraw = true;
          }
        }
        // (Removed distracting amber ring overlay on `battle_sp_head_kuang 1` so preview stays pure & clean!)

        // Draw sample pet AFTER all full-screen backdrop/floor layers (never covered by MainPanel/img/img_1!)
        const isBackdropLike = !!l.is_backdrop || !!l.ground_fade_top || (l.w >= cw * 0.9 && l.h >= ch * 0.9);
        if (!petDrawn && petOv && inst.showPet && inst.samplePetImg && !isBackdropLike) {
          petDrawn = true;
          const pim = inst.samplePetImg;
          const ph = petOv.h || 250;
          const pw = ph * (pim.naturalWidth / Math.max(1, pim.naturalHeight));
          ctx.save();
          ctx.globalAlpha = 0.98;
          ctx.drawImage(pim, petOv.x - pw * 0.5, petOv.y - ph * 0.5, pw, ph);
          ctx.restore();
        }

        // Apply live click-to-preview variant overrides!
        if (l.variant_group === "pet_type_icons" && vOvs.has(`pet_type_slot::${l.id}`)) {
          im = vOvs.get(`pet_type_slot::${l.id}`).img || im;
          forceContain = true;
        } else if (l.variant_group === "battle_host_flag" && vOvs.has(`battle_host_flag_slot::${l.id}`)) {
          im = vOvs.get(`battle_host_flag_slot::${l.id}`).img || im;
          forceContain = true;
        } else if (l.variant_group === "petbag_sex_icons" && vOvs.has("petbag_sex_icons")) {
          im = vOvs.get("petbag_sex_icons").img || im;
          forceContain = true;
        } else if (l.variant_group === "peak_rank_badge" && vOvs.has("peak_rank_badge")) {
          im = vOvs.get("peak_rank_badge").img || im;
          forceContain = true;
        } else if (l.variant_group === "lobby_left_icons" && selLayer && l.id === selLayer.id && vOvs.has("lobby_left_icons")) {
          im = vOvs.get("lobby_left_icons").img || im;
          forceContain = true;
        } else if (l.node_name === "arrowLeft" && rstArrowL && rstArrowL.img) {
          if (rstArrowL.item === "arrow_white") {
            im = rstArrowL.img;
          } else {
            // Draw original subtle track, then draw colored `>>` pointing RIGHT (toward enemy) at inner tip!
            if (im) drawLayerImage(ctx, im, { ...l, color: [1, 1, 1, 0.25] }, false);
            drawLayerImage(
              ctx,
              rstArrowL.img,
              { ...l, x: l.x + l.w - 38, y: l.y + 1, w: 30, h: 30, scale_x: 1, scale_y: 1, color: [1, 1, 1, 1], image_type: 0, preserve_aspect: true },
              true
            );
            skipDefaultDraw = true;
          }
        } else if (l.node_name === "arrowRight" && rstArrowR && rstArrowR.img) {
          if (rstArrowR.item === "arrow_white") {
            im = rstArrowR.img;
          } else {
            // Colored `>>` sprites natively point RIGHT -> flip horizontally (scale_x=-1) so right-side points LEFT (`<<` toward player)!
            if (im) drawLayerImage(ctx, im, { ...l, color: [1, 1, 1, 0.25] }, false);
            drawLayerImage(
              ctx,
              rstArrowR.img,
              { ...l, x: l.x + 8, y: l.y + 1, w: 30, h: 30, scale_x: -1, scale_y: 1, color: [1, 1, 1, 1], image_type: 0, preserve_aspect: true },
              true
            );
            skipDefaultDraw = true;
          }
        } else if (l.variant_group === "fifth_skill_seal" && vOvs.has("fifth_skill_seal")) {
          const ov5 = vOvs.get("fifth_skill_seal");
          if (ov5 && !ov5.isOverlay && ov5.img && l.item === "diwu 1") {
            im = ov5.img;
          }
        } else if (l.variant_group === "normal_skill_seal" && vOvs.has("normal_skill_seal")) {
          const ovN = vOvs.get("normal_skill_seal");
          if (ovN && !ovN.isOverlay && ovN.img && l.item === "jineng 1") {
            im = ovN.img;
          }
        }

        // Draw optional Battle HP-Frame skin UNDERNEATH the bright red HP fill (`imgHp1`) & sub-HP yellow bar so red/yellow bars stay crisp (matches real in-game 混元天尊 / 重生之翼)!
        if (inst.hpFrameImg && l.item === "imgHp1") {
          const him = inst.hpFrameImg;
          const hScale = (l.w * 1.15) / Math.max(1, him.naturalWidth);
          const hw = him.naturalWidth * hScale;
          const hh = him.naturalHeight * hScale;
          ctx.save();
          const cx = l.x + l.w * 0.5;
          const cy = l.y + l.h * 0.5;
          if ((l.scale_x || 1) < 0) {
            ctx.translate(cx, cy);
            ctx.scale(-1, 1);
            ctx.drawImage(him, -hw * 0.5, -hh * 0.45, hw, hh);
          } else {
            ctx.drawImage(him, cx - hw * 0.46, cy - hh * 0.45, hw, hh);
          }
          ctx.restore();
        }

        // Skip 6v6 BP demo pet attribute/cost overlays when user unticks "显示示例精灵"
        if (l.bp_pet_overlay && !inst.showPet) {
          continue;
        }
        if (!skipDefaultDraw && im) {
          if (l.ground_fade_top) {
            // Perspective floor grid (e.g. PetBag bottom ~1/3 floor lines) with smooth top fade-in matching Unity UIDissolve!
            const gw = Math.max(1, Math.round(l.w));
            const gh = Math.max(1, Math.round(l.h));
            if (_tintCanvas.width !== gw || _tintCanvas.height !== gh) {
              _tintCanvas.width = gw;
              _tintCanvas.height = gh;
            }
            _tintCtx.clearRect(0, 0, gw, gh);
            _tintCtx.globalCompositeOperation = "source-over";
            _tintCtx.drawImage(im, 0, 0, gw, gh);
            _tintCtx.globalCompositeOperation = "destination-in";
            const fg = _tintCtx.createLinearGradient(0, 0, 0, gh);
            fg.addColorStop(0.0, "rgba(255,255,255,0.0)");
            fg.addColorStop(0.28, "rgba(255,255,255,0.58)");
            fg.addColorStop(1.0, "rgba(255,255,255,0.92)");
            _tintCtx.fillStyle = fg;
            _tintCtx.fillRect(0, 0, gw, gh);
            ctx.save();
            ctx.globalAlpha = 0.88;
            ctx.drawImage(_tintCanvas, l.x, l.y, l.w, l.h);
            ctx.restore();
          } else {
            // Slightly crisp translucent feel on normal skill card matching real in-game battle HUD glass look
            const drawLyr = (l.item === "jineng 1")
              ? { ...l, color: [l.color[0], l.color[1], l.color[2], (l.color[3] ?? 1) * 0.94] }
              : l;
            drawLayerImage(ctx, im, drawLyr, forceContain);
          }
        }
        // Draw real pet head avatar clipped inside 6v6 BP card frame (`PeakJihadPetHeadItemSkin/showGroup/head`)
        if (l.bp_pet_pid && l.bp_head_rect && inst.showPet && inst.bpHeadImgs) {
          const him = inst.bpHeadImgs.get(String(l.bp_pet_pid));
          if (him && him.naturalWidth > 0) {
            const [hx, hy, hw, hh] = l.bp_head_rect;
            ctx.save();
            ctx.beginPath();
            ctx.rect(hx, hy, hw, hh);
            ctx.clip();
            const scH = Math.max(hw / him.naturalWidth, hh / Math.max(1, him.naturalHeight));
            const dw = him.naturalWidth * scH;
            const dh = him.naturalHeight * scH;
            ctx.drawImage(him, hx + (hw - dw) * 0.5, hy + (hh - dh) * 0.5, dw, dh);
            ctx.restore();
          }
        }

        // Optional Hunyuan-style Secondary Yellow HP Bar (`grpHP2`: `imgHpdi4` + `imgHp4 1`) right underneath `imgHp1`, compatible with ALL HP frame skins!
        if (inst.showSubHpBar && l.item === "imgHp1" && inst.subHpImgs && inst.subHpImgs.fill) {
          const isRev = (l.scale_x || 1) < 0;
          const subW = Math.max(40, l.w - 8);
          const subH = 4.5;
          const subX = isRev ? (l.x + 8) : l.x;
          const subY = l.y + l.h + 1.5;
          if (inst.subHpImgs.bg) {
            drawLayerImage(
              ctx,
              inst.subHpImgs.bg,
              { x: subX - 1, y: subY - 0.5, w: subW + 2, h: subH + 1, scale_x: isRev ? -1 : 1, scale_y: 1, rot_deg: 0, color: [1, 1, 1, 1], image_type: 1, border: [24, 0, 21, 0], ppu: 100, ppu_mult: 2.0 },
              false
            );
          }
          drawLayerImage(
            ctx,
            inst.subHpImgs.fill,
            { x: subX, y: subY, w: subW, h: subH, scale_x: isRev ? -1 : 1, scale_y: 1, rot_deg: 0, color: [1, 1, 1, 1], image_type: 0, border: [0, 0, 0, 0] },
            false
          );
        }

        // Queue Seal / VFX overlays to render ON TOP of all skill names, PP/power text, and attribute icons!
        // 1) Active fifth-skill seal (`lockskillmask_1..6`): fill solid dark circle inside `diwubg` first (so odd-aspect seals like #5 never leak sky/arena!), then draw seal!
        if (l.item === "diwubg" && fifthSealed) {
          const cx5 = l.x + l.w * 0.528;
          const cy5 = l.y + l.h * 0.542;
          const rad5 = Math.min(l.w, l.h) * 0.395;
          const maskW = l.w * 0.81;
          const maskH = l.h * 0.85;
          const mx = cx5 - maskW * 0.5;
          const my = cy5 - maskH * 0.5;
          postSealOverlays.push({
            kind: "dark_disc",
            cx: cx5,
            cy: cy5,
            r: rad5,
          });
          postSealOverlays.push({
            img: ov5Cur.img,
            lyr: { ...l, x: mx, y: my, w: maskW, h: maskH, color: [1, 1, 1, 1], image_type: 0, preserve_aspect: true },
            contain: true,
          });
        }
        // 2) PP-exhausted grey dim mask (`Diwumask`): keep yellow `diwu 1`, attribute icon & text underneath, overlay translucent dim mask on top!
        if (l.item === "diwu 1" && fifthDimMask) {
          postSealOverlays.push({
            img: ov5Cur.img,
            lyr: { ...l, color: [1, 1, 1, 0.72], image_type: 0, preserve_aspect: true },
            contain: true,
          });
        }
        if (l.item === "jineng 1" && ovNCur && ovNCur.isOverlay && ovNCur.img) {
          postSealOverlays.push({
            img: ovNCur.img,
            lyr: { ...l, x: l.x + 10, y: l.y + 10, w: l.w - 20, h: l.h - 20, color: [1, 1, 1, 1], image_type: 0, preserve_aspect: false },
            contain: false,
          });
        }

        // Restraint word badges (independent for Left & Right sides!)
        if (l.node_name === "arrowLeft" && rstWordL && rstWordL.img) {
          drawLayerImage(
            ctx,
            rstWordL.img,
            { ...l, x: l.x - 10, y: l.y - 4, w: 78, h: 42, scale_x: 1, scale_y: 1, color: [1, 1, 1, 1], image_type: 0, preserve_aspect: true },
            true
          );
        }
        if (l.node_name === "arrowRight" && rstWordR && rstWordR.img) {
          drawLayerImage(
            ctx,
            rstWordR.img,
            { ...l, x: l.x + l.w - 68, y: l.y - 4, w: 78, h: 42, scale_x: 1, scale_y: 1, color: [1, 1, 1, 1], image_type: 0, preserve_aspect: true },
            true
          );
        }

        // Draw dynamic Spine overlay right above backdrop (behind UI buttons/right panel)
        if (!spineDrawn && inst.showSpine && inst.spinePlayer && inst.spinePlayer.alive && i >= 1) {
          spineDrawn = true;
          ctx.drawImage(inst.spinePlayer.canvas, 0, 0, cw, ch);
        }

        // Optional HP-Frame wing/tip accessory (`3_1`, `3-2`) drawn at crisp natural scale on the outer tip (never stretched across whole bar!)
        if (inst.hpFrameAccImg && l.item === "imgHp1") {
          const aim = inst.hpFrameAccImg;
          const ah = 46;
          const aw = ah * (aim.naturalWidth / Math.max(1, aim.naturalHeight));
          ctx.save();
          if ((l.scale_x || 1) < 0) {
            const tipX = l.x + 10;
            const tipY = l.y + l.h * 0.5 - 4;
            ctx.translate(tipX, tipY);
            ctx.scale(-1, 1);
            ctx.drawImage(aim, -aw * 0.5, -ah * 0.5, aw, ah);
          } else {
            const tipX = l.x + l.w - 10;
            const tipY = l.y + l.h * 0.5 - 4;
            ctx.drawImage(aim, tipX - aw * 0.5, tipY - ah * 0.5, aw, ah);
          }
          ctx.restore();
        }

        if (inst.showModOutline && l.modified) {
          ctx.save();
          ctx.strokeStyle = "#14b8a6";
          ctx.lineWidth = 2.5;
          ctx.setLineDash([6, 4]);
          ctx.strokeRect(l.x + 1, l.y + 1, Math.max(1, l.w - 2), Math.max(1, l.h - 2));
          ctx.restore();
        }
      } else if (l.kind === "text" && inst.showText) {
        if (l.bp_pet_overlay && !inst.showPet) {
          continue;
        }
        // Hide fifth/normal skill texts when covered by a seal mask (matches real in-game sealed state!)
        if (fifthSealed && (l.node_path || "").includes("FifthSkillItem")) {
          continue;
        }
        if (normalSealed && (l.node_path || "").includes("NormalSkillItem")) {
          continue;
        }
        // Hide placeholder restraint text independently for Left or Right side when previewing graphical badge
        if (rstWordL && (l.node_name === "constraintNameLeft" || l.node_name === "constraintValueLeft")) {
          continue;
        }
        if (rstWordR && (l.node_name === "constraintNameRight" || l.node_name === "constraintValueRight")) {
          continue;
        }
        let dispText = String(l.text || "");
        if (demoPets && inst.showPet) {
          const isOther = (l.node_path || "").includes("OtherInfoPanel");
          const petCfg = isOther ? demoPets.right : demoPets.left;
          if (petCfg) {
            if (l.node_name === "txtPetName") {
              const targetRightHf = selLayer && (selLayer.node_path || "").includes("OtherInfoPanel");
              const customNameApplies = !!(
                inst.customHeadFrame &&
                inst.customHeadFrame.petName &&
                ((!isOther && !targetRightHf) || (isOther && targetRightHf) || !selLayer)
              );
              dispText = customNameApplies ? inst.customHeadFrame.petName : petCfg.name;
            } else if (l.node_name === "txtLv") {
              dispText = petCfg.lv;
            }
          }
        }
        const [r, g, b, a] = l.color || [1, 1, 1, 1];
        ctx.save();
        ctx.globalAlpha = Math.max(0.28, Math.min(1, a));
        const fs = Math.max(11, Math.min(28, Math.round((l.font_size || 16) * 0.88)));
        ctx.font = `600 ${fs}px "Microsoft YaHei", "Segoe UI", sans-serif`;
        ctx.fillStyle = `rgb(${Math.round(r * 255)},${Math.round(g * 255)},${Math.round(b * 255)})`;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.shadowColor = "rgba(0,0,0,0.82)";
        ctx.shadowBlur = 4;
        const cleanDisp = dispText.trim();
        const isVerticalBox = !cleanDisp.includes("\n") && cleanDisp.length >= 2 && l.w < fs * 1.85 && l.h >= fs * 2.1;
        if (isVerticalBox) {
          // Unity narrow vertical text box (e.g. 出战精灵 / 待命精灵 / 交换): render one character per row cleanly!
          const chars = Array.from(cleanDisp);
          const stepY = Math.min(fs * 1.15, Math.max(fs * 0.95, l.h / chars.length));
          const startY = l.y + l.h * 0.5 - ((chars.length - 1) * stepY) * 0.5;
          for (let ci = 0; ci < chars.length; ci++) {
            ctx.fillText(chars[ci], l.x + l.w * 0.5, startY + ci * stepY);
          }
        } else {
          const tAlign = (l.align === "left" || l.align === "right") ? l.align : "center";
          ctx.textAlign = tAlign;
          const drawX = tAlign === "left" ? l.x : (tAlign === "right" ? (l.x + l.w) : (l.x + l.w * 0.5));
          const lines = dispText.split(/\r?\n/);
          const lineH = fs * 1.18;
          const startY = l.y + l.h * 0.5 - ((lines.length - 1) * lineH) * 0.5;
          // Respect Unity HorizontalOverflow=Overflow on compact button labels (e.g. 自动设置 inside 35px box) so short labels never get squashed!
          for (let li = 0; li < lines.length; li++) {
            const ln = lines[li];
            const natW = ctx.measureText(ln).width;
            const allowOverflow = ln.length <= 10 && l.w < natW && l.w < 120;
            const maxW = allowOverflow ? Math.max(l.w, natW) : Math.max(24, l.w);
            ctx.fillText(ln, drawX, startY + li * lineH, maxW);
          }
        }
        ctx.restore();
      }
    }

    // Draw skill seal masks LAST (on top of all skill names, PP/power text, and attribute icons!)
    for (const ov of postSealOverlays) {
      if (ov.kind === "dark_disc") {
        ctx.save();
        ctx.fillStyle = "#080b14";
        ctx.beginPath();
        ctx.arc(ov.cx, ov.cy, ov.r, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      } else {
        drawLayerImage(ctx, ov.img, ov.lyr, ov.contain);
      }
    }

    const sel = inst.selectedHits[inst.selectedIndex];
    if (sel) {
      ctx.save();
      ctx.fillStyle = "rgba(245, 158, 11, 0.16)";
      ctx.fillRect(sel.x, sel.y, sel.w, sel.h);
      ctx.strokeStyle = "#f59e0b";
      ctx.lineWidth = 3;
      ctx.strokeRect(sel.x + 1.5, sel.y + 1.5, Math.max(1, sel.w - 3), Math.max(1, sel.h - 3));
      ctx.restore();
    }
    if (inst.hoverLayer && inst.hoverLayer !== sel) {
      const h = inst.hoverLayer;
      ctx.save();
      ctx.fillStyle = "rgba(56, 189, 248, 0.16)";
      ctx.fillRect(h.x, h.y, h.w, h.h);
      ctx.strokeStyle = "#38bdf8";
      ctx.lineWidth = 2.5;
      ctx.strokeRect(h.x + 1, h.y + 1, Math.max(1, h.w - 2), Math.max(1, h.h - 2));
      ctx.restore();
    }
  }

  function _restraintSide(inst) {
    const sel = inst.selectedHits && inst.selectedHits[inst.selectedIndex];
    return (sel && sel.node_name === "arrowRight") ? "right" : "left";
  }

  function _isVariantActive(inst, gid, bn, it) {
    const vOvs = inst.variantOverrides || new Map();
    if (gid === "battle_hp_frame") {
      if (it === "imgHp4 1" || it === "imgHpdi4") return !!inst.showSubHpBar;
      if (inst.hpFrameAccKey && inst.hpFrameAccKey === `${bn}::${it}`) return true;
      if (bn === "game_ui_battle" && it === "imgHp1") return !inst.hpFrameKey;
      return inst.hpFrameKey === `${bn}::${it}`;
    }
    if (gid === "battle_head_frame") {
      if (inst.customHeadFrame) return false;
      const cur = vOvs.get("battle_head_frame");
      return !!(cur && cur.bundle === bn && cur.item === it);
    }
    if (gid === "battle_restraint") {
      const side = _restraintSide(inst);
      const a = vOvs.get(`battle_restraint_arrow_${side}`);
      const w = vOvs.get(`battle_restraint_word_${side}`);
      return (a && a.bundle === bn && a.item === it) || (w && w.bundle === bn && w.item === it);
    }
    if (gid === "pet_type_icons") {
      const sel = inst.selectedHits && inst.selectedHits[inst.selectedIndex];
      if (!sel) return false;
      const ov = vOvs.get(`pet_type_slot::${sel.id}`);
      if (ov) return ov.bundle === bn && ov.item === it;
      return sel.bundle === bn && sel.item === it;
    }
    if (gid === "battle_host_flag") {
      const sel = inst.selectedHits && inst.selectedHits[inst.selectedIndex];
      if (!sel) return false;
      const ov = vOvs.get(`battle_host_flag_slot::${sel.id}`);
      if (ov) return ov.bundle === bn && ov.item === it;
      return sel.bundle === bn && sel.item === it;
    }
    const cur = vOvs.get(gid);
    return !!(cur && cur.bundle === bn && cur.item === it);
  }

  async function renderHitPicker(inst, box) {
    if (!box) return;
    const hits = inst.selectedHits || [];
    if (!hits.length) {
      box.innerHTML = `<div class="muted" style="font-size:12px;padding:6px 2px">该位置没有可编辑的 UI 贴图，请点击画面中的按钮、卡片、血条、段位徽章或背景区域。</div>`;
      return;
    }

    const vgroups = [];
    const sel = hits[inst.selectedIndex];
    if (sel && sel.variant_group) vgroups.push(sel.variant_group);
    for (const h of hits) {
      if (h.variant_group && !vgroups.includes(h.variant_group)) vgroups.push(h.variant_group);
    }

    const spOv = inst.scene && inst.scene.spine_overlay;

    box.innerHTML = `
      <div style="padding:10px 12px;border-radius:10px;background:var(--bg-card);border:1px solid rgba(245,158,11,0.45)">
        <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:8px;gap:6px">
          <b style="font-size:12.5px">🎯 当前点击位置命中 ${hits.length} 层贴图（从表层到底层，点击任意层即可高亮并替换）</b>
          <button class="btn btn-sm" onclick="uiVisualComposer.clearSelection('${esc(inst.containerId)}')">✕ 收起</button>
        </div>
        <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(275px,1fr));gap:8px">
          ${hits.map((h, idx) => {
            const url = spriteUrl(h.bundle, h.item);
            const active = idx === inst.selectedIndex;
            const fitDefault = h.is_backdrop ? "cover" : "contain";
            return `
            <div style="padding:8px;border-radius:9px;background:var(--bg);border:1.5px solid ${active ? "#f59e0b" : "var(--border)"};display:flex;gap:9px;align-items:center;cursor:pointer"
                 onclick="uiVisualComposer.selectHit('${esc(inst.containerId)}',${idx})">
              <div style="width:68px;height:52px;flex-shrink:0;border-radius:7px;background:repeating-conic-gradient(#1f2937 0% 25%, #111827 0% 50%) 50%/10px 10px;display:grid;place-items:center;overflow:hidden;border:1px solid var(--border)">
                <img src="${url}" style="max-width:94%;max-height:48px;object-fit:contain" />
              </div>
              <div style="flex:1;min-width:0">
                <div style="font-size:12px;font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(h.label)}">${idx === 0 ? "🔝 " : ""}${esc(h.label)}</div>
                <div style="font-size:10.5px;color:var(--text-sec);margin:2px 0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">
                  ${h.src_w}×${h.src_h} · <code>${esc(h.bundle)}</code> ${h.modified ? `<span style="color:var(--teal);font-weight:700">· 已改</span>` : ""}
                </div>
                <div class="row" style="gap:4px;margin-top:4px" onclick="event.stopPropagation()">
                  <button class="btn btn-sm btn-primary" style="padding:2px 8px;font-size:11.5px"
                          onclick="uiVisualComposer.replaceLayerDirect('${esc(inst.containerId)}','${esc(h.bundle)}','${esc(h.item)}','${esc(h.label)}',${h.src_w || 512},${h.src_h || 512},'${fitDefault}',${!!h.is_backdrop},this)">🖼️ 裁剪换图</button>
                  <button class="btn btn-sm" style="padding:2px 7px;font-size:11.5px"
                          onclick="uiVisualComposer.exportLayer('${esc(h.bundle)}','${esc(h.item)}',this)" title="导出原图">⬇️</button>
                  ${h.modified ? `<button class="btn btn-sm btn-teal" style="padding:2px 7px;font-size:11.5px" onclick="window.CompareSlider&&CompareSlider.openModal({title:'↔️ UI 贴图对比 · ${esc(h.label)}',beforeUrl:'/api/media/any_ui_sprite/${encodeURIComponent(h.bundle)}/${encodeURIComponent(h.item)}?orig=1',afterUrl:'/api/media/any_ui_sprite/${encodeURIComponent(h.bundle)}/${encodeURIComponent(h.item)}?v=${_ver}',beforeLabel:'官方原图',afterLabel:'当前魔改图'})" title="滑块对比官方原图与当前魔改图">↔️</button>` : ""}
                  ${h.modified && h.entry_id ? `<button class="btn btn-sm btn-danger" style="padding:2px 7px;font-size:11.5px" onclick="uiVisualComposer.restoreLayer('${esc(inst.containerId)}','${esc(h.entry_id)}',this)" title="还原官方原图">↩️</button>` : ""}
                </div>
              </div>
            </div>`;
          }).join("")}
          ${spOv ? `
            <div style="padding:8px;border-radius:9px;background:var(--bg);border:1.5px dashed rgba(168,85,247,0.55);display:flex;gap:9px;align-items:center">
              <div style="width:68px;height:52px;flex-shrink:0;border-radius:7px;background:#111827;display:grid;place-items:center;overflow:hidden;border:1px solid var(--border)">
                <img src="${spriteUrl(spOv.bundle, spOv.tex_item)}" style="max-width:94%;max-height:48px;object-fit:contain" />
              </div>
              <div style="flex:1;min-width:0">
                <div style="font-size:12px;font-weight:700">✨ ${esc(spOv.label)}</div>
                <div style="font-size:10.5px;color:var(--text-sec);margin:2px 0">动态 Spine 图集 · 2048×2048</div>
                <div class="row" style="gap:4px;margin-top:4px">
                  <button class="btn btn-sm btn-teal" style="padding:2px 8px;font-size:11.5px"
                          onclick="uiVisualComposer.replaceLayerDirect('${esc(inst.containerId)}','${esc(spOv.bundle)}','${esc(spOv.tex_item)}','${esc(spOv.label)}',2048,2048,'stretch',false,this)">🖼️ 换贴图</button>
                  <button class="btn btn-sm" style="padding:2px 7px;font-size:11.5px"
                          onclick="uiVisualComposer.exportLayer('${esc(spOv.bundle)}','${esc(spOv.tex_item)}',this)" title="导出图集原图">⬇️</button>
                </div>
              </div>
            </div>` : ""}
        </div>
        <div id="${inst.containerId}-variants-box" style="margin-top:10px"></div>
      </div>`;

    if (vgroups.length) {
      const vbox = document.getElementById(`${inst.containerId}-variants-box`);
      if (vbox) {
        vbox.innerHTML = `<div class="muted" style="font-size:11.5px;padding:6px 0">✨ 正在加载该位置全部可能出现的变体部件...</div>`;
        const blocks = [];
        for (const gid of vgroups) {
          let vdata = inst.variantCache.get(gid);
          if (!vdata) {
            try {
              vdata = await api("ui_visual_variants", { group_id: gid });
              inst.variantCache.set(gid, vdata);
            } catch (_e) {
              vdata = null;
            }
          }
          if (!vdata || !(vdata.items || []).length) continue;
          const hasOv =
            (gid === "battle_hp_frame" && (!!inst.hpFrameKey || !!inst.hpFrameAccKey || !!inst.showSubHpBar)) ||
            (gid === "battle_head_frame" && (!!inst.customHeadFrame || inst.variantOverrides.has("battle_head_frame"))) ||
            (gid === "pet_type_icons" && !!(sel && inst.variantOverrides.has(`pet_type_slot::${sel.id}`))) ||
            (gid === "battle_host_flag" && !!(sel && inst.variantOverrides.has(`battle_host_flag_slot::${sel.id}`))) ||
            (gid === "battle_restraint" && (
              inst.variantOverrides.has(`battle_restraint_arrow_${_restraintSide(inst)}`) ||
              inst.variantOverrides.has(`battle_restraint_word_${_restraintSide(inst)}`)
            )) ||
            inst.variantOverrides.has(gid);
          const sideHint = gid === "battle_restraint"
            ? (_restraintSide(inst) === "right" ? "（当前预览：右侧 · 敌方对我方）" : "（当前预览：左侧 · 我方对敌方）")
            : ((gid === "pet_type_icons" || gid === "battle_host_flag") && sel ? `（当前点选槽位：${sel.label}）` : "");
          const hasDrawer = !!(vdata.jump_action && vdata.jump_action.has_headframe_drawer);
          const isSearchable = !!vdata.searchable;
          let displayItems = vdata.items || [];
          if (isSearchable) {
            const qLow = (inst.petTypeQuery || "").trim().toLowerCase();
            const fMode = inst.petTypeFilter || "all";
            displayItems = displayItems.filter((vi) => {
              if (fMode === "single" && vi.is_double) return false;
              if (fMode === "double" && !vi.is_double) return false;
              if (fMode === "mod" && !vi.modified) return false;
              if (!qLow) return true;
              return (
                String(vi.label || "").toLowerCase().includes(qLow) ||
                String(vi.item || "").toLowerCase().includes(qLow) ||
                String(vi.type_cn || "").toLowerCase().includes(qLow)
              );
            });
          }
          const renderVarCard = (vi, isToggleSubHp) => {
            const vurl = spriteUrl(vi.bundle, vi.item);
            const isPrev = _isVariantActive(inst, gid, vi.bundle, vi.item);
            const prevBtnText = isToggleSubHp
              ? (isPrev ? "👁️ 已叠加(点关闭)" : "👁️ 叠加预览")
              : (isPrev ? "👁️ 预览中" : "👁️ 预览");
            return `
            <div style="padding:7px;border-radius:8px;background:var(--bg-card);border:1.5px solid ${isPrev ? "#f59e0b" : "var(--border)"};display:flex;gap:8px;align-items:center;cursor:pointer;transition:border-color 0.15s"
                 title="点击卡片或「👁️ 预览」即可在上方画面实时切换展示效果"
                 onclick="uiVisualComposer.previewVariant('${esc(inst.containerId)}','${esc(gid)}','${esc(vi.bundle)}','${esc(vi.item)}','${esc(vi.label)}')">
              <div style="width:58px;height:48px;flex-shrink:0;border-radius:6px;background:repeating-conic-gradient(#1f2937 0% 25%, #111827 0% 50%) 50%/10px 10px;display:grid;place-items:center;overflow:hidden;border:1px solid var(--border)">
                <img loading="lazy" src="${vurl}" style="max-width:94%;max-height:44px;object-fit:contain" />
              </div>
              <div style="flex:1;min-width:0">
                <div style="font-size:11.5px;font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(vi.label)}">${isPrev ? "👁️ " : ""}${esc(vi.label)}</div>
                <div style="font-size:10.5px;color:var(--text-sec);margin:2px 0">
                  ${vi.src_w}×${vi.src_h} ${isPrev ? `<span style="color:#f59e0b;font-weight:700">· ${isToggleSubHp ? "已叠加" : "预览中"}</span>` : ""} ${vi.modified ? `<span style="color:var(--teal);font-weight:700">· 已改</span>` : ""}
                </div>
                <div class="row" style="gap:4px;margin-top:3px;flex-wrap:wrap" onclick="event.stopPropagation()">
                  <button class="btn btn-sm ${isPrev ? "" : "btn-teal"}" style="padding:2px 7px;font-size:11px;${isPrev ? "background:rgba(245,158,11,0.2);color:#f59e0b;border-color:rgba(245,158,11,0.55)" : ""}"
                          onclick="uiVisualComposer.previewVariant('${esc(inst.containerId)}','${esc(gid)}','${esc(vi.bundle)}','${esc(vi.item)}','${esc(vi.label)}')"
                          title="切换到上方画面实时预览">${prevBtnText}</button>
                  <button class="btn btn-sm btn-primary" style="padding:2px 7px;font-size:11px"
                          onclick="uiVisualComposer.replaceLayerDirect('${esc(inst.containerId)}','${esc(vi.bundle)}','${esc(vi.item)}','${esc(vi.label)}',${vi.src_w || 512},${vi.src_h || 512},'contain',false,this)">🖼️ 换图</button>
                  <button class="btn btn-sm" style="padding:2px 6px;font-size:11px"
                          onclick="uiVisualComposer.exportLayer('${esc(vi.bundle)}','${esc(vi.item)}',this)" title="导出原图">⬇️</button>
                  ${vi.modified && vi.entry_id ? `<button class="btn btn-sm btn-danger" style="padding:2px 6px;font-size:11px" onclick="uiVisualComposer.restoreLayer('${esc(inst.containerId)}','${esc(vi.entry_id)}',this)" title="还原">↩️</button>` : ""}
                </div>
              </div>
            </div>`;
          };
          const subGroupHtml = (vdata.sub_groups || []).map((sg) => `
            <div style="margin-top:9px;padding-top:8px;border-top:1px dashed var(--border)">
              <div style="font-size:11.5px;font-weight:700;color:var(--text);margin-bottom:2px">${esc(sg.title)}</div>
              <div style="font-size:10.5px;color:var(--text-sec);margin-bottom:6px">${esc(sg.desc)}</div>
              <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:7px">
                ${(sg.items || []).map((vi) => renderVarCard(vi, sg.sub_id === "sub_hp_bar")).join("")}
              </div>
            </div>`).join("");
          blocks.push(`
            <div style="padding:10px;border-radius:9px;background:var(--bg);border:1px solid rgba(20,184,166,0.42);margin-top:8px">
              <div class="row" style="justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px">
                <div>
                  <b style="font-size:12.5px;color:var(--teal)">${esc(vdata.title)}（共 ${vdata.items.length} 款${hasDrawer ? " + 214 款专属" : ""}）${esc(sideHint)}</b>
                  <div style="font-size:11px;color:var(--text-sec)">${esc(vdata.desc)}</div>
                </div>
                <div class="row" style="gap:6px">
                  ${hasOv ? `<button class="btn btn-sm" onclick="uiVisualComposer.resetVariantPreview('${esc(inst.containerId)}','${esc(gid)}')">↩️ 恢复默认预览</button>` : ""}
                  ${vdata.jump_action ? `<button class="btn btn-sm" onclick="extStudios.battleSetSub('${esc(vdata.jump_action.sub)}')">${esc(vdata.jump_action.label)}</button>` : ""}
                </div>
              </div>
              ${isSearchable ? `
              <div class="row" style="gap:6px;margin-bottom:8px;align-items:center;flex-wrap:wrap">
                <input class="input" id="${esc(inst.containerId)}-pt-q" style="flex:1;min-width:170px;padding:3px 8px;font-size:11.5px"
                       value="${esc(inst.petTypeQuery || "")}"
                       placeholder="搜属性中文名或序号（如 混沌 / 圣灵 / 草 / 火 / 电 / 属性 / 36）..."
                       oninput="uiVisualComposer.setPetTypeQuery('${esc(inst.containerId)}',this.value)" />
                ${[
                  ["all", `全部 (${vdata.items.length})`],
                  ["single", "单属性"],
                  ["double", "双属性"],
                  ["mod", "仅已改"],
                ].map(([fk, fl]) => `<button class="btn btn-sm ${(inst.petTypeFilter || "all") === fk ? "btn-primary" : ""}" style="padding:2px 8px;font-size:11px" onclick="uiVisualComposer.setPetTypeFilter('${esc(inst.containerId)}','${fk}')">${fl}</button>`).join("")}
              </div>` : ""}
              <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(${isSearchable ? "225px" : "250px"},1fr));gap:7px;${isSearchable ? "max-height:295px;overflow-y:auto;padding-right:4px" : ""}">
                ${(isSearchable ? displayItems : vdata.items).length
                  ? (isSearchable ? displayItems : vdata.items).map((vi) => renderVarCard(vi, false)).join("")
                  : `<div class="muted" style="font-size:11.5px;padding:12px;grid-column:1/-1">没有匹配的属性图标，换个关键词或筛选条件试试~</div>`}
                ${hasDrawer ? `
                  <div style="padding:7px;border-radius:8px;background:var(--bg-card);border:1.5px dashed ${inst.customHeadFrame ? "#f59e0b" : "rgba(20,184,166,0.65)"};display:flex;gap:8px;align-items:center;cursor:pointer"
                       onclick="uiVisualComposer.toggleHeadFrameDrawer('${esc(inst.containerId)}')">
                    <div style="width:58px;height:48px;flex-shrink:0;border-radius:6px;background:rgba(20,184,166,0.14);display:grid;place-items:center;overflow:hidden;border:1px solid rgba(20,184,166,0.4);font-size:22px">
                      ${inst.customHeadFrame ? `<img src="/api/media/ui_item/headframe/${encodeURIComponent(inst.customHeadFrame.item)}?v=${_ver}" style="max-width:94%;max-height:44px;object-fit:contain" />` : "✨"}
                    </div>
                    <div style="flex:1;min-width:0">
                      <div style="font-size:11.5px;font-weight:700;color:var(--teal)">${inst.customHeadFrame ? `👁️ 专属：${esc(inst.customHeadFrame.label)}` : "✨ 214 款精灵专属头像框"}</div>
                      <div style="font-size:10.5px;color:var(--text-sec);margin:2px 0">展开二级菜单搜任意精灵试戴预览</div>
                      <div class="row" style="gap:4px;margin-top:3px" onclick="event.stopPropagation()">
                        <button class="btn btn-sm btn-teal" style="padding:2px 8px;font-size:11px"
                                onclick="uiVisualComposer.toggleHeadFrameDrawer('${esc(inst.containerId)}')">${inst.headFrameDrawerOpen ? "▲ 收起选框" : "🔍 选择预览 (214款)"}</button>
                      </div>
                    </div>
                  </div>` : ""}
              </div>
              ${subGroupHtml}
              ${hasDrawer && inst.headFrameDrawerOpen ? `
                <div id="${esc(inst.containerId)}-hf-drawer" style="margin-top:9px;padding:9px;border-radius:8px;background:var(--bg-card);border:1px solid rgba(56,189,248,0.4)">
                  <div class="row" style="gap:6px;margin-bottom:8px;align-items:center;flex-wrap:wrap">
                    <b style="font-size:12px">🔍 挑选 214 款精灵专属战斗头像框实时上身预览：</b>
                    <input class="input" id="${esc(inst.containerId)}-hf-q" style="flex:1;min-width:160px;padding:3px 8px;font-size:11.5px"
                           value="${esc(inst.headFrameDrawerQuery || "")}"
                           placeholder="搜精灵名/印记名/序号（如 暴乱 / 沧岚 / 茉蕊儿 / 234）..."
                           oninput="uiVisualComposer.searchHeadFrameDrawer('${esc(inst.containerId)}',this.value)" />
                  </div>
                  <div id="${esc(inst.containerId)}-hf-grid" style="display:grid;grid-template-columns:repeat(auto-fill,minmax(215px,1fr));gap:6px;max-height:240px;overflow-y:auto;padding-right:3px">
                    <div class="muted" style="font-size:11.5px;padding:10px">正在加载 214 款精灵专属头像框...</div>
                  </div>
                </div>` : ""}
            </div>`);
        }
        vbox.innerHTML = blocks.join("");
        if (inst.headFrameDrawerOpen) {
          loadHeadFrameDrawerItems(inst);
        }
      }
    }
  }

  let _hfSearchTimer = null;
  function toggleHeadFrameDrawer(containerId) {
    const inst = _instances.get(containerId);
    if (!inst) return;
    inst.headFrameDrawerOpen = !inst.headFrameDrawerOpen;
    renderHitPicker(inst, document.getElementById(`${containerId}-picker`));
  }

  function searchHeadFrameDrawer(containerId, q) {
    const inst = _instances.get(containerId);
    if (!inst) return;
    inst.headFrameDrawerQuery = q || "";
    clearTimeout(_hfSearchTimer);
    _hfSearchTimer = setTimeout(() => loadHeadFrameDrawerItems(inst), 160);
  }

  async function loadHeadFrameDrawerItems(inst) {
    const grid = document.getElementById(`${inst.containerId}-hf-grid`);
    if (!grid) return;
    try {
      const data = await api("media_battle_effects_inspect", {
        pack_id: "headframe",
        query: (inst.headFrameDrawerQuery || "").trim(),
        only_with_pet: false,
        only_modified: false,
        limit: 30,
        offset: 0,
      });
      const items = data.items || [];
      if (!items.length) {
        grid.innerHTML = `<div class="muted" style="font-size:11.5px;padding:10px">未找到匹配的专属头像框，换个精灵名试试~</div>`;
        return;
      }
      grid.innerHTML = items.map((it) => {
        const firstPet = (it.pets || [])[0] || null;
        const imgUrl = `/api/media/ui_item/headframe/${encodeURIComponent(it.item)}?v=${_ver}`;
        const active = inst.customHeadFrame && inst.customHeadFrame.item === it.item;
        const subLbl = firstPet ? `${firstPet.name} #${firstPet.id}` : it.item;
        return `
        <div style="padding:6px;border-radius:7px;background:var(--bg);border:1.5px solid ${active ? "#f59e0b" : "var(--border)"};display:flex;gap:7px;align-items:center;cursor:pointer"
             onclick="uiVisualComposer.previewBattleHeadFrame('${esc(it.item)}','${esc(it.sign_name)}','${firstPet ? esc(firstPet.id) : ""}','${firstPet ? esc(firstPet.name) : ""}','${esc(inst.containerId)}')">
          <div style="position:relative;width:46px;height:46px;flex-shrink:0;border-radius:6px;background:#111827;overflow:hidden;border:1px solid var(--border)">
            ${firstPet ? `<img src="/api/avatar/${firstPet.id}" style="position:absolute;inset:5px;width:36px;height:36px;border-radius:4px;object-fit:cover;opacity:0.9" loading="lazy" onerror="this.style.display='none'" />` : ""}
            <img loading="lazy" src="${imgUrl}" style="position:absolute;inset:0;width:46px;height:46px;object-fit:contain" />
          </div>
          <div style="flex:1;min-width:0">
            <div style="font-size:11.5px;font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(it.sign_name)}">${active ? "👁️ " : ""}${esc(it.sign_name)}</div>
            <div style="font-size:10px;color:var(--text-sec);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(subLbl)} ${it.stage_label ? `· ${esc(it.stage_label)}` : ""}</div>
            <div class="row" style="gap:4px;margin-top:3px" onclick="event.stopPropagation()">
              <button class="btn btn-sm ${active ? "" : "btn-teal"}" style="padding:1px 6px;font-size:10.5px;${active ? "background:rgba(245,158,11,0.2);color:#f59e0b" : ""}"
                      onclick="uiVisualComposer.previewBattleHeadFrame('${esc(it.item)}','${esc(it.sign_name)}','${firstPet ? esc(firstPet.id) : ""}','${firstPet ? esc(firstPet.name) : ""}','${esc(inst.containerId)}')">${active ? "👁️ 预览中" : "👁️ 预览"}</button>
              <button class="btn btn-sm btn-primary" style="padding:1px 6px;font-size:10.5px"
                      onclick="uiVisualComposer.replaceLayerDirect('${esc(inst.containerId)}','art_ui_battleeffect_headframe','${esc(it.item)}','${esc(it.sign_name)} (${esc(it.item)})',${it.width || 256},${it.height || 256},'contain',false,this)">🖼️ 换图</button>
            </div>
          </div>
        </div>`;
      }).join("");
    } catch (e) {
      grid.innerHTML = `<div class="muted" style="color:var(--danger);font-size:11.5px">加载失败：${esc(e.message)}</div>`;
    }
  }

  async function previewBattleHeadFrame(item, label, petId, petName, containerId) {
    const cid = containerId || "battle-visual-composer";
    const inst = _instances.get(cid);
    if (!inst) return;
    const im = await loadImg(`/api/media/ui_item/headframe/${encodeURIComponent(item)}?v=${_ver}`);
    if (!im) return;
    let petHeadImg = null;
    if (petId) {
      petHeadImg = await loadImg(`/api/head/${encodeURIComponent(petId)}?live=1&v=${_ver}`);
    }
    inst.customHeadFrame = {
      item,
      label: label || item,
      img: im,
      petId: petId || "",
      petName: petName || "",
      petHeadImg,
    };
    inst.variantOverrides.delete("battle_head_frame");
    // Ensure head_frame layer is selected so the picker stays synced when jumping from the 214 tab
    if (!inst.selectedHits || !inst.selectedHits.some((h) => h.variant_group === "battle_head_frame")) {
      const hfLyr = ((inst.scene && inst.scene.layers) || []).find(
        (l) => l.kind === "image" && l.node_name === "head_frame" && !(l.node_path || "").includes("OtherInfoPanel")
      );
      if (hfLyr) {
        inst.selectedHits = [hfLyr];
        inst.selectedIndex = 0;
      }
    }
    renderCanvas(inst);
    renderHitPicker(inst, document.getElementById(`${cid}-picker`));
  }

  async function previewVariant(containerId, gid, bundle, item, label) {
    const inst = _instances.get(containerId);
    if (!inst) return;
    const im = await loadImg(spriteUrl(bundle, item));
    if (!im) return;

    if (gid === "battle_hp_frame") {
      const hpSel = document.getElementById(`${containerId}-hp-sel`);
      const chkSub = document.getElementById(`${containerId}-chk-subhp`);
      if (item === "imgHp4 1" || item === "imgHpdi4") {
        // Toggle Hunyuan secondary yellow bar on top of ANY currently equipped HP frame skin!
        inst.showSubHpBar = !inst.showSubHpBar;
        if (chkSub) chkSub.checked = inst.showSubHpBar;
        if (inst.showSubHpBar && (!inst.subHpImgs || !inst.subHpImgs.fill)) {
          const [bgIm, fillIm] = await Promise.all([
            loadImg(spriteUrl("game_ui_battle", "imgHpdi4")),
            loadImg(spriteUrl("game_ui_battle", "imgHp4 1")),
          ]);
          inst.subHpImgs = { bg: bgIm, fill: fillIm };
        }
      } else if (bundle.startsWith("art_ui_hpframe_")) {
        const isSmallAccessory = (im.naturalWidth / Math.max(1, im.naturalHeight)) < 2.4;
        if (isSmallAccessory) {
          const mainKey = `${bundle}::3`;
          inst.hpFrameKey = mainKey;
          inst.hpFrameImg = await loadImg(spriteUrl(bundle, "3"));
          inst.hpFrameAccKey = `${bundle}::${item}`;
          inst.hpFrameAccImg = im;
          if (hpSel) hpSel.value = mainKey;
        } else {
          inst.hpFrameKey = `${bundle}::${item}`;
          inst.hpFrameImg = im;
          inst.hpFrameAccKey = "";
          inst.hpFrameAccImg = null;
          if (hpSel) hpSel.value = inst.hpFrameKey;
        }
      } else {
        inst.hpFrameKey = "";
        inst.hpFrameImg = null;
        inst.hpFrameAccKey = "";
        inst.hpFrameAccImg = null;
        if (hpSel) hpSel.value = "";
      }
    } else if (gid === "battle_head_frame") {
      inst.customHeadFrame = null;
      inst.variantOverrides.set("battle_head_frame", { bundle, item, label, img: im });
    } else if (gid === "battle_restraint") {
      const side = _restraintSide(inst);
      if (item.includes("words_imge_")) {
        inst.variantOverrides.set(`battle_restraint_word_${side}`, { bundle, item, label, img: im });
      } else if (item.includes("arrow")) {
        inst.variantOverrides.set(`battle_restraint_arrow_${side}`, { bundle, item, label, img: im });
      }
    } else if (gid === "fifth_skill_seal" || gid === "normal_skill_seal") {
      const isOverlay = item.includes("lockskillmask") || item.includes("Diwumask") || item.includes("Vfx");
      inst.variantOverrides.set(gid, { bundle, item, label, img: im, isOverlay });
    } else if (gid === "pet_type_icons") {
      const sel = inst.selectedHits && inst.selectedHits[inst.selectedIndex];
      if (sel) {
        inst.variantOverrides.set(`pet_type_slot::${sel.id}`, { bundle, item, label, img: im, isOverlay: false });
      }
    } else if (gid === "battle_host_flag") {
      const sel = inst.selectedHits && inst.selectedHits[inst.selectedIndex];
      if (sel) {
        inst.variantOverrides.set(`battle_host_flag_slot::${sel.id}`, { bundle, item, label, img: im, isOverlay: false });
      }
    } else {
      inst.variantOverrides.set(gid, { bundle, item, label, img: im, isOverlay: false });
    }
    renderCanvas(inst);
    renderHitPicker(inst, document.getElementById(`${containerId}-picker`));
  }

  function resetVariantPreview(containerId, gid) {
    const inst = _instances.get(containerId);
    if (!inst) return;
    if (gid === "battle_hp_frame") {
      inst.hpFrameKey = "";
      inst.hpFrameImg = null;
      inst.hpFrameAccKey = "";
      inst.hpFrameAccImg = null;
      inst.showSubHpBar = false;
      const hpSel = document.getElementById(`${containerId}-hp-sel`);
      if (hpSel) hpSel.value = "";
      const chkSub = document.getElementById(`${containerId}-chk-subhp`);
      if (chkSub) chkSub.checked = false;
    } else if (gid === "battle_head_frame") {
      inst.customHeadFrame = null;
      inst.variantOverrides.delete("battle_head_frame");
    } else if (gid === "battle_restraint") {
      const side = _restraintSide(inst);
      inst.variantOverrides.delete(`battle_restraint_arrow_${side}`);
      inst.variantOverrides.delete(`battle_restraint_word_${side}`);
    } else if (gid === "pet_type_icons") {
      const sel = inst.selectedHits && inst.selectedHits[inst.selectedIndex];
      if (sel) inst.variantOverrides.delete(`pet_type_slot::${sel.id}`);
    } else if (gid === "battle_host_flag") {
      const sel = inst.selectedHits && inst.selectedHits[inst.selectedIndex];
      if (sel) inst.variantOverrides.delete(`battle_host_flag_slot::${sel.id}`);
    } else {
      inst.variantOverrides.delete(gid);
    }
    renderCanvas(inst);
    renderHitPicker(inst, document.getElementById(`${containerId}-picker`));
  }

  function selectHit(containerId, idx) {
    const inst = _instances.get(containerId);
    if (!inst) return;
    inst.selectedIndex = idx;
    renderCanvas(inst);
    renderHitPicker(inst, document.getElementById(`${containerId}-picker`));
  }

  function clearSelection(containerId) {
    const inst = _instances.get(containerId);
    if (!inst) return;
    inst.selectedHits = [];
    renderCanvas(inst);
    const box = document.getElementById(`${containerId}-picker`);
    if (box) box.innerHTML = "";
  }

  async function replaceLayerDirect(containerId, bundle, item, label, w, h, defaultFit, isBackdrop, btn) {
    const inst = _instances.get(containerId);
    try {
      const picked = await window.StudioUpload.pickAndEditImage({
        title: `🖼️ 替换实机部件 · ${label}`,
        refImageUrl: spriteUrl(bundle, item),
        refLabel: `${label} (${w}×${h})`,
        targetW: w || 512,
        targetH: h || 512,
        defaultFit: defaultFit || "contain",
        defaultGhost: !isBackdrop,
      });
      if (!picked || !picked.path) return;
      const oldHtml = btn ? btn.innerHTML : null;
      if (btn) { btn.disabled = true; btn.innerHTML = `<span class="btn-spin"></span>写入中...`; }
      try {
        const r = await api("ui_visual_replace", {
          bundle,
          item,
          image_path: picked.path,
          fit_mode: isBackdrop ? "cover" : "stretch",
        });
        bumpVer();
        _imgCache.clear();
        if (r.state) renderState(r.state);
        toast(`已替换「${label}」，画面已实时更新（重启游戏生效）！`, "ok");
        if (inst) {
          inst.variantCache.clear();
          await mount(containerId, inst.sceneId, { onChanged: inst.onChanged });
          if (typeof inst.onChanged === "function") inst.onChanged();
        }
      } finally {
        if (btn) { btn.disabled = false; btn.innerHTML = oldHtml; }
      }
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function exportLayer(bundle, item) {
    try {
      const r = await api("ui_visual_export", { bundle, item });
      toast(`已导出原图：${r.path}`, "ok");
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function restoreLayer(containerId, entryId, btn) {
    const inst = _instances.get(containerId);
    try {
      await extStudios.mediaRestoreOne(entryId, btn);
      bumpVer();
      _imgCache.clear();
      if (inst) {
        inst.variantCache.clear();
        await mount(containerId, inst.sceneId, { onChanged: inst.onChanged });
      }
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function replaceVideoBackdrop(slotId, label, btn, containerId) {
    const inst = containerId ? _instances.get(containerId) : null;
    try {
      const p = (window.StudioUpload && typeof window.StudioUpload.pickFile === "function")
        ? await window.StudioUpload.pickFile({ kind: "mp4" })
        : ((await api("pick_file", { kind: "mp4" })) || {}).path;
      if (!p) return;
      const oldHtml = btn ? btn.innerHTML : null;
      if (btn) { btn.disabled = true; btn.innerHTML = `<span class="btn-spin"></span>写入视频中...`; }
      try {
        const r = await api("media_replace_startup_video", {
          slot_ids: [slotId],
          mp4_path: p,
          enable_audio: true,
        });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`已替换「${label || slotId}」，重启游戏生效！（可在「首页·大厅 & BGM → 首页视频」试看或还原）`, "ok");
        if (inst) {
          await mount(containerId, inst.sceneId, { onChanged: inst.onChanged });
        }
      } finally {
        if (btn) { btn.disabled = false; btn.innerHTML = oldHtml; }
      }
    } catch (e) {
      toast(e.message, "err");
    }
  }

  function refreshAllMounted() {
    bumpVer();
    _imgCache.clear();
    for (const [cid, inst] of _instances.entries()) {
      inst.variantCache.clear();
      const el = document.getElementById(cid);
      if (el && el.offsetParent !== null) {
        mount(cid, inst.sceneId, { onChanged: inst.onChanged });
      }
    }
  }

  let _ptSearchTimer = null;
  function setPetTypeQuery(containerId, q) {
    const inst = _instances.get(containerId);
    if (!inst) return;
    inst.petTypeQuery = q || "";
    clearTimeout(_ptSearchTimer);
    _ptSearchTimer = setTimeout(async () => {
      const picker = document.getElementById(`${containerId}-picker`);
      await renderHitPicker(inst, picker);
      const inp = document.getElementById(`${containerId}-pt-q`);
      if (inp) {
        inp.focus();
        const len = inp.value.length;
        try { inp.setSelectionRange(len, len); } catch (_e) {}
      }
    }, 120);
  }

  function setPetTypeFilter(containerId, mode) {
    const inst = _instances.get(containerId);
    if (!inst) return;
    inst.petTypeFilter = mode || "all";
    renderHitPicker(inst, document.getElementById(`${containerId}-picker`));
  }

  async function previewBattlePetType(item, label, containerId) {
    const cid = containerId || "battle-visual-composer";
    const inst = _instances.get(cid);
    if (!inst || !inst.scene) return;
    const im = await loadImg(spriteUrl("art_ui_pettype", item));
    if (!im) return;
    const lyrs = inst.scene.layers || [];
    // Apply to left pet header type icon (`MyInfoPanel/imgGender`) AND first normal skill slot so user sees both HUD placements clearly!
    const topLyr = lyrs.find((l) => l.kind === "image" && l.node_path === "NewMainFightUI/MyInfoPanel/imgGender");
    const sk0Lyr = lyrs.find((l) => l.kind === "image" && (l.node_path || "").includes("NormalSkillItem_0/content/type_icon"));
    if (topLyr) {
      inst.variantOverrides.set(`pet_type_slot::${topLyr.id}`, { bundle: "art_ui_pettype", item, label: label || item, img: im, isOverlay: false });
      inst.selectedHits = [topLyr];
      inst.selectedIndex = 0;
    }
    if (sk0Lyr) {
      inst.variantOverrides.set(`pet_type_slot::${sk0Lyr.id}`, { bundle: "art_ui_pettype", item, label: label || item, img: im, isOverlay: false });
    }
    renderCanvas(inst);
    renderHitPicker(inst, document.getElementById(`${cid}-picker`));
  }

  function focusBattleArenaSlot(mode, texName, scrollToCanvas) {
    const cid = "battle-visual-composer";
    const inst = _instances.get(cid);
    if (!inst || !inst.scene || inst.sceneId !== "battle_main") return;
    inst.arenaFocus = {
      mode: mode || "sky_3d",
      texName: texName || "beijing_02",
      untilTs: performance.now() + 3400,
    };
    const hud = document.getElementById(`${cid}-hud`);
    if (hud) {
      if (mode === "wallpaper_2d") {
        hud.innerHTML = `🖼️ <b>已联动预览：全屏 2D 壁纸模式</b>（替换后将隐藏半透明化的 3D 金属擂台，直接铺满整屏高清壁纸）`;
      } else if (texName === "Scene_SC_PVE_D_01") {
        hud.innerHTML = `📐 <b>已联动定位：3D 金属擂台地板与立柱（Scene_SC_PVE_D_01）</b>· 上方条纹图即下方高亮闪烁 3D 模型的 UV 展开贴图！`;
      } else if (texName === "Scene_SC_PVE_D_02") {
        hud.innerHTML = `🪐 <b>已联动定位：3D 悬浮旋转星体（Scene_SC_PVE_D_02）</b>· 上方图即下方高亮自转宇宙星球的 UV 展开贴图！`;
      } else {
        hud.innerHTML = `🌌 <b>已联动定位：远景星空天幕（beijing_02）</b>· 已临时淡化前方 3D 擂台以便查看后方完整天幕区域！`;
      }
    }
    if (inst.arena3dPlayer && typeof inst.arena3dPlayer.drawFrame === "function") {
      inst.arena3dPlayer.drawFrame((performance.now() - inst.arena3dPlayer.startTs) / 1000.0);
    }
    renderCanvas(inst);
    if (scrollToCanvas) {
      const el = document.getElementById(cid);
      if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
    }
    // Schedule clean redraw once focus pulse finishes
    setTimeout(() => {
      if (inst.arenaFocus && inst.arenaFocus.untilTs <= performance.now() + 30) {
        if (inst.arena3dPlayer && typeof inst.arena3dPlayer.drawFrame === "function") {
          inst.arena3dPlayer.drawFrame((performance.now() - inst.arena3dPlayer.startTs) / 1000.0);
        }
        renderCanvas(inst);
      }
    }, 3460);
  }

  window.uiVisualComposer = {
    mount,
    selectHit,
    clearSelection,
    previewVariant,
    resetVariantPreview,
    toggleHeadFrameDrawer,
    searchHeadFrameDrawer,
    previewBattleHeadFrame,
    previewBattlePetType,
    focusBattleArenaSlot,
    setPetTypeQuery,
    setPetTypeFilter,
    replaceLayerDirect,
    exportLayer,
    restoreLayer,
    refreshAllMounted,
  };
})();
