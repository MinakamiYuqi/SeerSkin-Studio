// =========================================================================
// SeerSkin Studio — Somua Studio Module
// Spine 4.0 WebGL Preview + Transparent GIF Exporter + 9-Part DIY Breeding
// Lab (with Preset Vault & Game Writer) + dangoAction/dangoStory Editor
// =========================================================================

(function () {
  "use strict";

  const SUMO_STAGE_SIZE = 440;
  const PART_LABELS = {
    body: "身体",
    expression: "表情",
    hair: "头发",
    topwear: "头饰",
    ear: "耳饰",
    hand: "手持",
    back: "背饰",
    tail: "尾巴",
    surrounding: "光环",
  };

  let MASTER_META = null;
  let MASTER_SKEL_BYTES = null;
  let MASTER_ATLAS_TEXT = null;
  let DIY_PRESETS = [];
  let DLG_DATA = null; // { actions, stories, dango_choices, cond_types, anim_options }
  let DLG_DIRTY_ACTIONS = false;
  let DLG_DIRTY_STORIES = false;
  let DLG_TAB = "actions";
  let LAST_GIF_DIR = "";

  // Dual Spine WebGL stages: one for Action/GIF preview, one for DIY Breeding Lab
  const STAGES = {};

  // -----------------------------------------------------------------------
  // Lightweight Spine 4.0 WebGL Stage with lazy per-page texture loading
  // -----------------------------------------------------------------------
  class SumoSpineStage {
    constructor(canvasId) {
      this.canvasId = canvasId;
      this.canvas = null;
      this.gl = null;
      this.shader = null;
      this.batcher = null;
      this.mvp = null;
      this.renderer = null;
      this.mode = "master"; // "master" | "tuanzi"
      this.atlas = null;
      this.skeletonData = null;
      this.skeleton = null;
      this.state = null;
      this.loadedPages = new Set();
      this.loadingPages = new Set();
      this.placeholderTex = null;
      this.playing = true;
      this.speed = 1.0;
      this.zoom = 1.0;
      this.offsetY = 0;
      this.showShadow = false; // Default clean sticker look (no muddy oval shadow)
      this.curAction = "await";
      this.curExpr = "normal";
      this.curTuanziAnim = "wait";
      this.curTuanziKey = "";
      this.curSomuaId = "";
      this.curParts = null; // { body: "10", ... }
      this.boundsCenter = { x: 0, y: 80, w: 220, h: 220 };
      this.rafId = 0;
      this.lastTime = 0;
      this.bubbleText = "";
      this.onReady = null;
      this.overrideSid = "";
      this.overridePages = new Set();
      this.texBust = 1;
    }

    initGL() {
      if (this.gl) return true;
      const canvas = document.getElementById(this.canvasId);
      if (!canvas) return false;
      if (!window.spine) {
        toast("Spine 4.0 运行时未加载，请检查静态资源", true);
        return false;
      }
      this.canvas = canvas;
      const gl =
        canvas.getContext("webgl", {
          alpha: true,
          premultipliedAlpha: true,
          preserveDrawingBuffer: true,
          antialias: true,
        }) ||
        canvas.getContext("experimental-webgl", {
          alpha: true,
          premultipliedAlpha: true,
          preserveDrawingBuffer: true,
          antialias: true,
        });
      if (!gl) {
        toast("当前 WebView 不支持 WebGL，无法渲染 Spine 4.0 模型", true);
        return false;
      }
      this.gl = gl;
      this.shader = spine.Shader.newTwoColoredTextured(gl);
      this.batcher = new spine.PolygonBatcher(gl);
      this.mvp = new spine.Matrix4();
      this.renderer = new spine.SkeletonRenderer(gl);
      this.renderer.premultipliedAlpha = true;

      // 2x2 transparent WebGL texture handle shared by lightweight per-page sized proxies
      spine.GLTexture.DISABLE_UNPACK_PREMULTIPLIED_ALPHA_WEBGL = true;
      const tiny = document.createElement("canvas");
      tiny.width = 2;
      tiny.height = 2;
      this.placeholderTex = new spine.GLTexture(gl, tiny, false);

      this.startLoop();
      return true;
    }

    _makeSizedPlaceholder(page) {
      const base = this.placeholderTex;
      const w = page.width || 256;
      const h = page.height || 256;
      return {
        getImage: () => ({ width: w, height: h }),
        setFilters: () => {},
        setWraps: () => {},
        bind: (unit) => base.bind(unit),
        unbind: () => base.unbind(),
        dispose: () => {},
        __isPlaceholder: true,
      };
    }

    _refreshMeshUVsForPage(pageName) {
      if (!this.skeletonData) return;
      for (const skin of this.skeletonData.skins) {
        for (const entry of skin.getAttachments()) {
          const att = entry.attachment;
          if (
            att &&
            att instanceof spine.MeshAttachment &&
            att.region &&
            att.region.page &&
            att.region.page.name === pageName
          ) {
            att.updateUVs();
          }
        }
      }
    }

    _disposeCurrentAtlas() {
      if (!this.atlas) return;
      for (const page of this.atlas.pages) {
        if (page.texture && page.texture !== this.placeholderTex && !page.texture.__isPlaceholder) {
          try { page.texture.dispose(); } catch (_) {}
        }
      }
      this.atlas = null;
      this.loadedPages.clear();
      this.loadingPages.clear();
    }

    async loadMasterRig() {
      if (!this.initGL()) return false;
      if (this.mode === "master" && this.skeletonData) return true;

      await ensureMasterAssetsLoaded();
      this._disposeCurrentAtlas();
      this.mode = "master";

      const atlas = new spine.TextureAtlas(MASTER_ATLAS_TEXT);
      for (const page of atlas.pages) {
        page.setTexture(this._makeSizedPlaceholder(page));
      }
      const loader = new spine.AtlasAttachmentLoader(atlas);
      const bin = new spine.SkeletonBinary(loader);
      const data = bin.readSkeletonData(new Uint8Array(MASTER_SKEL_BYTES));

      this.atlas = atlas;
      this.skeletonData = data;
      this.skeleton = new spine.Skeleton(data);
      const stateData = new spine.AnimationStateData(data);
      stateData.defaultMix = 0.15;
      this.state = new spine.AnimationState(stateData);
      return true;
    }

    async ensurePagesLoaded(pageNames, urlBuilder) {
      if (!this.atlas || !this.gl) return;
      const needed = [];
      for (const pn of pageNames) {
        if (!pn || this.loadedPages.has(pn) || this.loadingPages.has(pn)) continue;
        this.loadingPages.add(pn);
        needed.push(pn);
      }
      if (!needed.length) return;

      await Promise.all(
        needed.map(
          (pn) =>
            new Promise((resolve) => {
              const img = new Image();
              img.crossOrigin = "anonymous";
              img.onload = () => {
                try {
                  if (this.atlas) {
                    const page = this.atlas.pages.find((p) => p.name === pn);
                    if (page) {
                      const tex = new spine.GLTexture(this.gl, img, false);
                      if (page.width > 0 && page.height > 0) {
                        const pw = page.width, ph = page.height;
                        tex.getImage = () => ({ width: pw, height: ph });
                      }
                      page.setTexture(tex);
                      this._refreshMeshUVsForPage(pn);
                      this.loadedPages.add(pn);
                    }
                  }
                } catch (e) {
                  console.warn("GLTexture load error", pn, e);
                } finally {
                  this.loadingPages.delete(pn);
                  resolve();
                }
              };
              img.onerror = () => {
                this.loadingPages.delete(pn);
                resolve();
              };
              img.src = urlBuilder(pn);
            })
        )
      );
    }

    async showMasterSomua(somuaId, actionName, exprName) {
      const ok = await this.loadMasterRig();
      if (!ok) return;
      const meta = (MASTER_META?.somuas || []).find((x) => x.id === String(somuaId));
      if (!meta) return;
      this.curSomuaId = String(somuaId);
      const parts = {};
      for (const p of Object.keys(PART_LABELS)) {
        parts[p] = meta.parts_avail[p] ? meta.id : "";
      }
      await this.applyMasterParts(parts, actionName || this.curAction, exprName || this.curExpr);
    }

    async applyMasterParts(partsMap, actionName, exprName) {
      const ok = await this.loadMasterRig();
      if (!ok) return;
      this.curParts = { ...partsMap };
      this.curAction = actionName || this.curAction || "await";
      this.curExpr = exprName || this.curExpr || "normal";

      // Collect minimal set of texture pages required for these 9 parts
      const pagesToLoad = new Set(["somua.png"]);
      const byId = new Map((MASTER_META?.somuas || []).map((s) => [s.id, s]));
      for (const [part, sid] of Object.entries(partsMap)) {
        if (!sid) continue;
        const sm = byId.get(String(sid));
        if (sm && sm.part_pages && sm.part_pages[part]) {
          for (const pg of sm.part_pages[part]) pagesToLoad.add(pg);
        }
      }

      // Build combined Spine Skin (zero misalignment!)
      const combined = new spine.Skin("diy_preview");
      const defSkin = this.skeletonData.defaultSkin;
      if (defSkin) combined.addSkin(defSkin);
      for (const [part, sid] of Object.entries(partsMap)) {
        if (!sid) continue;
        const sk = this.skeletonData.findSkin(`${sid}/${part}`);
        if (sk) combined.addSkin(sk);
      }

      this.skeleton.setSkin(combined);
      this.skeleton.setSlotsToSetupPose();
      this.setMasterAnim(this.curAction, this.curExpr);

      await this.ensurePagesLoaded(Array.from(pagesToLoad), (pn) => {
        if (this.overrideSid && this.overridePages && this.overridePages.has(pn)) {
          return `/api/sumo_master/tex/${encodeURIComponent(pn)}?override_sid=${encodeURIComponent(this.overrideSid)}&t=${this.texBust}`;
        }
        return `/api/sumo_master/tex/${encodeURIComponent(pn)}?v=${MASTER_META?.fhash || 1}&t=${this.texBust}`;
      });
      this.recomputeBounds();
      this.renderOnce();
    }

    forceReloadPages(pageNames) {
      if (!pageNames || !pageNames.length) return;
      for (const pn of pageNames) {
        this.loadedPages.delete(pn);
        this.loadingPages.delete(pn);
      }
      this.texBust++;
    }

    setMasterAnim(actionName, exprName) {
      if (this.mode !== "master" || !this.state || !this.skeletonData) return;
      if (actionName) this.curAction = actionName;
      if (exprName) this.curExpr = exprName;
      const a = this.skeletonData.findAnimation(this.curAction) ? this.curAction : "await";
      const e = this.skeletonData.findAnimation(this.curExpr) ? this.curExpr : "normal";
      this.state.setAnimation(0, a, true);
      this.state.setAnimation(1, e, true);
      this.state.apply(this.skeleton);
      this.skeleton.updateWorldTransform();
    }

    async loadTuanzi(sumoKey, animName) {
      if (!this.initGL()) return [];
      const asset = await api("sumo_tuanzi_asset", { sumo_key: sumoKey });
      this._disposeCurrentAtlas();
      this.mode = "tuanzi";
      this.curTuanziKey = sumoKey;

      const rawStr = atob(asset.skel_b64);
      const bytes = new Uint8Array(rawStr.length);
      for (let i = 0; i < rawStr.length; i++) bytes[i] = rawStr.charCodeAt(i);

      const atlas = new spine.TextureAtlas(asset.atlas_text);
      for (const page of atlas.pages) {
        page.setTexture(this._makeSizedPlaceholder(page));
      }
      const loader = new spine.AtlasAttachmentLoader(atlas);
      const bin = new spine.SkeletonBinary(loader);
      const data = bin.readSkeletonData(bytes);

      this.atlas = atlas;
      this.skeletonData = data;
      this.skeleton = new spine.Skeleton(data);
      const stateData = new spine.AnimationStateData(data);
      stateData.defaultMix = 0.1;
      this.state = new spine.AnimationState(stateData);

      const animNames = data.animations.map((a) => a.name);
      const pick = animName && animNames.includes(animName)
        ? animName
        : (animNames.includes("wait") ? "wait" : (animNames[0] || ""));
      this.curTuanziAnim = pick;
      if (pick) {
        this.state.setAnimation(0, pick, true);
        this.state.apply(this.skeleton);
      }
      this.skeleton.updateWorldTransform();

      await this.ensurePagesLoaded(asset.pages || [], (pn) => `/api/sumo_tuanzi/tex/${encodeURIComponent(sumoKey)}/${encodeURIComponent(pn)}?v=${asset.fhash || 1}`);
      this.recomputeBounds();
      this.renderOnce();
      return animNames;
    }

    setTuanziAnim(animName) {
      if (this.mode !== "tuanzi" || !this.state || !this.skeletonData) return;
      if (!this.skeletonData.findAnimation(animName)) return;
      this.curTuanziAnim = animName;
      this.state.setAnimation(0, animName, true);
      this.state.apply(this.skeleton);
      this.skeleton.updateWorldTransform();
    }

    _applyShadowVisibility() {
      if (!this.skeleton) return;
      for (const slot of this.skeleton.slots) {
        const nm = (slot.data.name || "").toLowerCase();
        if (nm === "ying" || nm === "shadow") {
          slot.color.a = this.showShadow ? 1.0 : 0.0;
        }
      }
    }

    recomputeBounds() {
      if (!this.skeleton) return;
      this.skeleton.setToSetupPose();
      if (this.state) this.state.apply(this.skeleton);
      this.skeleton.updateWorldTransform();
      this._applyShadowVisibility();
      // Compute tight bounds excluding hidden ying/shadow slot so subject fills stage cleanly
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      const tmp = new Float32Array(2048);
      for (const slot of this.skeleton.drawOrder) {
        if (!slot.bone.active || slot.color.a <= 0.01) continue;
        const att = slot.getAttachment();
        if (!att) continue;
        let len = 0;
        if (att instanceof spine.RegionAttachment) {
          att.computeWorldVertices(slot.bone, tmp, 0, 2);
          len = 8;
        } else if (att instanceof spine.MeshAttachment) {
          const need = att.worldVerticesLength;
          const buf = need > tmp.length ? new Float32Array(need) : tmp;
          att.computeWorldVertices(slot, 0, need, buf, 0, 2);
          for (let i = 0; i < need; i += 2) {
            const x = buf[i], y = buf[i + 1];
            if (x < minX) minX = x; if (x > maxX) maxX = x;
            if (y < minY) minY = y; if (y > maxY) maxY = y;
          }
          continue;
        }
        for (let i = 0; i < len; i += 2) {
          const x = tmp[i], y = tmp[i + 1];
          if (x < minX) minX = x; if (x > maxX) maxX = x;
          if (y < minY) minY = y; if (y > maxY) maxY = y;
        }
      }
      if (isFinite(minX) && maxX > minX + 1 && maxY > minY + 1) {
        this.boundsCenter = {
          x: (minX + maxX) * 0.5,
          y: (minY + maxY) * 0.5,
          w: Math.max(maxX - minX, 60),
          h: Math.max(maxY - minY, 60),
        };
      }
    }

    getCurrentAnimDuration() {
      if (!this.skeletonData) return 1.0;
      const nm = this.mode === "master" ? this.curAction : this.curTuanziAnim;
      const anim = this.skeletonData.findAnimation(nm);
      const dur = anim ? anim.duration : 1.0;
      return dur > 0.05 ? dur : 1.0;
    }

    renderOnce() {
      if (!this.gl || !this.skeleton) return;
      this._applyShadowVisibility();
      const gl = this.gl;
      const cw = this.canvas.width;
      const ch = this.canvas.height;
      gl.viewport(0, 0, cw, ch);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT);

      const b = this.boundsCenter;
      const pad = 1.24;
      const viewSize = Math.max(b.w, b.h) * pad / Math.max(0.35, this.zoom);
      const aspect = cw / Math.max(1, ch);
      const vw = viewSize * aspect;
      const vh = viewSize;
      const cx = b.x;
      const cy = b.y - this.offsetY;

      this.mvp.ortho2d(cx - vw * 0.5, cy - vh * 0.5, vw, vh);
      this.shader.bind();
      this.shader.setUniformi(spine.Shader.SAMPLER, 0);
      this.shader.setUniform4x4f(spine.Shader.MVP_MATRIX, this.mvp.values);
      this.batcher.begin(this.shader);
      this.renderer.draw(this.batcher, this.skeleton);
      this.batcher.end();
      this.shader.unbind();
    }

    startLoop() {
      if (this.rafId) return;
      this.lastTime = performance.now();
      const tick = (now) => {
        this.rafId = requestAnimationFrame(tick);
        const dt = Math.min(0.05, Math.max(0, (now - this.lastTime) / 1000));
        this.lastTime = now;
        if (this.skeleton && this.state) {
          if (this.playing) {
            this.state.update(dt * this.speed);
            this.state.apply(this.skeleton);
            this.skeleton.updateWorldTransform();
          }
          this.renderOnce();
        }
      };
      this.rafId = requestAnimationFrame(tick);
    }

    /** Capture pure high-resolution transparent character frame (backend handles auto-crop & crisp bubble). */
    captureHiResFrame(renderDim = 680) {
      const prevW = this.canvas.width;
      const prevH = this.canvas.height;
      const prevZoom = this.zoom;
      try {
        this.canvas.width = renderDim;
        this.canvas.height = renderDim;
        this.zoom = 0.92; // ensure wide swings never clip before backend union auto-crop
        this.renderOnce();
        return this.canvas.toDataURL("image/png");
      } finally {
        this.canvas.width = prevW;
        this.canvas.height = prevH;
        this.zoom = prevZoom;
        this.renderOnce();
      }
    }

    /** Capture current WebGL canvas as PNG at specified dimensions (used for DIY thumbnails / 512x407 portraits). */
    captureCompositeDataUrl(outW, outH) {
      const w = outW || this.canvas.width;
      const h = outH || this.canvas.height;
      const c2 = document.createElement("canvas");
      c2.width = w;
      c2.height = h;
      const ctx = c2.getContext("2d");
      ctx.clearRect(0, 0, w, h);
      const drawH = h;
      const drawW = Math.round((this.canvas.width / Math.max(1, this.canvas.height)) * drawH);
      const dx = Math.round((w - drawW) * 0.5);
      ctx.drawImage(this.canvas, 0, 0, this.canvas.width, this.canvas.height, dx, 0, drawW, drawH);
      return c2.toDataURL("image/png");
    }

    /** Deterministic high-res frame-by-frame capture for crisp auto-cropped looping GIF export. */
    async captureLoopFrames({ fps = 20, renderDim = 680, loops = 1 }) {
      if (!this.skeleton || !this.state) throw new Error("请先加载一只苏摩模型");
      const wasPlaying = this.playing;
      const prevW = this.canvas.width;
      const prevH = this.canvas.height;
      const prevZoom = this.zoom;
      this.playing = false;
      try {
        this.canvas.width = renderDim;
        this.canvas.height = renderDim;
        this.zoom = 0.90; // generous capture room so auto-crop captures full motion cleanly

        const dur = this.getCurrentAnimDuration() * Math.max(1, loops);
        const totalFrames = Math.max(6, Math.min(80, Math.round(dur * fps)));
        const dt = dur / totalFrames;

        if (this.mode === "master") {
          this.state.setAnimation(0, this.curAction, true);
          this.state.setAnimation(1, this.curExpr, true);
        } else {
          this.state.setAnimation(0, this.curTuanziAnim, true);
        }

        const frames = [];
        for (let i = 0; i < totalFrames; i++) {
          if (i > 0) this.state.update(dt);
          else this.state.update(0.0001);
          this.state.apply(this.skeleton);
          this.skeleton.updateWorldTransform();
          this.renderOnce();
          frames.push(this.canvas.toDataURL("image/png"));
          if (i % 5 === 4) await new Promise((r) => setTimeout(r, 0));
        }
        return frames;
      } finally {
        this.canvas.width = prevW;
        this.canvas.height = prevH;
        this.zoom = prevZoom;
        this.playing = wasPlaying;
        this.renderOnce();
      }
    }
  }

  // -----------------------------------------------------------------------
  // Lightweight Searchable Dropdown Widget (enhances native <select> in-place)
  // -----------------------------------------------------------------------
  let OPEN_SEARCH_MENU = null;
  document.addEventListener("click", (ev) => {
    if (OPEN_SEARCH_MENU && !OPEN_SEARCH_MENU.contains(ev.target)) {
      OPEN_SEARCH_MENU.classList.remove("open");
      OPEN_SEARCH_MENU = null;
    }
  });

  function syncSearchSelect(selectEl) {
    if (!selectEl || !selectEl._ssBtnLabel) return;
    const opt = selectEl.options[selectEl.selectedIndex];
    selectEl._ssBtnLabel.textContent = opt ? opt.textContent : "请选择...";
  }

  function attachSearchSelect(selectEl, searchPlaceholder = "输入名称或编号搜索...") {
    if (!selectEl) return;
    // Remove previous wrapper if rebuilding options
    if (selectEl._ssWrap && selectEl._ssWrap.parentNode) {
      selectEl._ssWrap.parentNode.insertBefore(selectEl, selectEl._ssWrap);
      selectEl._ssWrap.remove();
    }
    selectEl.style.display = "none";

    const wrap = document.createElement("div");
    wrap.className = "ss-wrap";
    if (selectEl.style.flex) wrap.style.flex = selectEl.style.flex;
    if (selectEl.style.minWidth) wrap.style.minWidth = selectEl.style.minWidth;
    if (selectEl.style.width) wrap.style.width = selectEl.style.width;
    selectEl.parentNode.insertBefore(wrap, selectEl);
    wrap.appendChild(selectEl);

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "ss-btn input";
    const lbl = document.createElement("span");
    lbl.className = "ss-lbl";
    const arrow = document.createElement("span");
    arrow.className = "ss-arrow";
    arrow.textContent = "▾";
    btn.appendChild(lbl);
    btn.appendChild(arrow);
    wrap.appendChild(btn);

    const pop = document.createElement("div");
    pop.className = "ss-pop";
    const inp = document.createElement("input");
    inp.type = "text";
    inp.className = "ss-search input";
    inp.placeholder = searchPlaceholder;
    const list = document.createElement("div");
    list.className = "ss-list";
    pop.appendChild(inp);
    pop.appendChild(list);
    wrap.appendChild(pop);

    selectEl._ssWrap = wrap;
    selectEl._ssBtnLabel = lbl;

    function renderItems(filterText) {
      const q = (filterText || "").trim().toLowerCase();
      list.innerHTML = "";
      let count = 0;
      const curVal = selectEl.value;
      for (const opt of Array.from(selectEl.options)) {
        const txt = opt.textContent || "";
        const hay = `${txt} ${opt.value}`.toLowerCase();
        if (q && !hay.includes(q)) continue;
        const item = document.createElement("div");
        item.className = "ss-item" + (opt.value === curVal ? " selected" : "");
        item.textContent = txt;
        item.dataset.val = opt.value;
        item.onclick = (e) => {
          e.stopPropagation();
          selectEl.value = opt.value;
          syncSearchSelect(selectEl);
          wrap.classList.remove("open");
          if (OPEN_SEARCH_MENU === wrap) OPEN_SEARCH_MENU = null;
          selectEl.dispatchEvent(new Event("change", { bubbles: true }));
        };
        list.appendChild(item);
        count++;
      }
      if (!count) {
        const emp = document.createElement("div");
        emp.className = "ss-empty";
        emp.textContent = "未找到匹配苏摩";
        list.appendChild(emp);
      }
    }

    btn.onclick = (e) => {
      e.stopPropagation();
      const willOpen = !wrap.classList.contains("open");
      if (OPEN_SEARCH_MENU && OPEN_SEARCH_MENU !== wrap) {
        OPEN_SEARCH_MENU.classList.remove("open");
      }
      if (willOpen) {
        wrap.classList.add("open");
        OPEN_SEARCH_MENU = wrap;
        inp.value = "";
        renderItems("");
        setTimeout(() => inp.focus(), 10);
      } else {
        wrap.classList.remove("open");
        OPEN_SEARCH_MENU = null;
      }
    };

    inp.oninput = () => renderItems(inp.value);
    inp.onkeydown = (e) => {
      if (e.key === "Escape") {
        wrap.classList.remove("open");
        OPEN_SEARCH_MENU = null;
      } else if (e.key === "Enter") {
        e.preventDefault();
        const first = list.querySelector(".ss-item");
        if (first) first.click();
      }
    };

    syncSearchSelect(selectEl);
  }

  async function ensureMasterAssetsLoaded() {
    if (!MASTER_META) {
      MASTER_META = await api("sumo_master_meta");
    }
    if (!MASTER_ATLAS_TEXT) {
      const r = await fetch(`/api/sumo_master/atlas?v=${MASTER_META.fhash || 1}`);
      if (!r.ok) throw new Error("读取 somua.atlas 失败");
      MASTER_ATLAS_TEXT = await r.text();
    }
    if (!MASTER_SKEL_BYTES) {
      const r = await fetch(`/api/sumo_master/skel?v=${MASTER_META.fhash || 1}`);
      if (!r.ok) throw new Error("读取 somua.skel 失败");
      MASTER_SKEL_BYTES = await r.arrayBuffer();
    }
    return MASTER_META;
  }

  function getStage(key, canvasId) {
    if (!STAGES[key]) {
      STAGES[key] = new SumoSpineStage(canvasId);
    }
    return STAGES[key];
  }

  // -----------------------------------------------------------------------
  // TAB 3: Action Preview & Transparent GIF Sticker Exporter
  // -----------------------------------------------------------------------
  let ANIM_TAB_INITED = false;

  async function initSumoAnimTab() {
    const statusEl = document.getElementById("sumo-anim-status");
    try {
      if (!ANIM_TAB_INITED) {
        statusEl.textContent = "正在加载苏摩 Spine 4.0 总骨架（68只·11动作）...";
        await ensureMasterAssetsLoaded();
        if (!window.SUMO_CATALOG && typeof loadSumoCatalog === "function") {
          await loadSumoCatalog(false);
        }
        populateAnimSelectors();
        ANIM_TAB_INITED = true;
      }
      await loadSelectedAnimSumo();
    } catch (e) {
      statusEl.textContent = "加载失败：" + e.message;
      toast(e.message, true);
    }
  }

  function populateAnimSelectors() {
    const selMaster = document.getElementById("sumo-anim-sel-master");
    selMaster.innerHTML = (MASTER_META?.somuas || [])
      .map((s) => `<option value="${esc(s.id)}">${esc(s.name)} (#${esc(s.id)})${s.tag ? " · " + esc(s.tag) : ""}</option>`)
      .join("");
    attachSearchSelect(selMaster, "搜索总骨架苏摩名称或编号...");

    const selTuanzi = document.getElementById("sumo-anim-sel-tuanzi");
    const catalogItems = (window.SUMO_CATALOG?.items || []).filter((x) => x.has_spine);
    selTuanzi.innerHTML = catalogItems
      .map((it) => `<option value="${esc(it.key)}">${esc(it.name)} (${esc(it.key)} · ${esc(it.stage_label)})</option>`)
      .join("");
    attachSearchSelect(selTuanzi, "搜索独立团子名称或编号...");

    // Render master action & expression buttons
    const actBox = document.getElementById("sumo-anim-action-btns");
    actBox.innerHTML = (MASTER_META?.actions || [])
      .map(
        (a, i) =>
          `<button class="tab-chip ${i === 0 ? "active" : ""}" data-mact="${esc(a.id)}" onclick="sumoStudio.pickMasterAction('${esc(a.id)}')">${esc(a.label)}</button>`
      )
      .join("");

    const exprBox = document.getElementById("sumo-anim-expr-btns");
    exprBox.innerHTML = (MASTER_META?.expressions || [])
      .map(
        (e, i) =>
          `<button class="tab-chip ${i === 0 ? "active" : ""}" data-mexpr="${esc(e.id)}" onclick="sumoStudio.pickMasterExpr('${esc(e.id)}')">${esc(e.label)}</button>`
      )
      .join("");
  }

  function onAnimSourceModeChange() {
    const mode = document.getElementById("sumo-anim-mode").value;
    document.getElementById("sumo-anim-master-wrap").style.display = mode === "master" ? "block" : "none";
    document.getElementById("sumo-anim-tuanzi-wrap").style.display = mode === "tuanzi" ? "block" : "none";
    document.getElementById("sumo-anim-master-controls").style.display = mode === "master" ? "block" : "none";
    document.getElementById("sumo-anim-tuanzi-controls").style.display = mode === "tuanzi" ? "block" : "none";
    loadSelectedAnimSumo();
  }

  async function loadSelectedAnimSumo() {
    const mode = document.getElementById("sumo-anim-mode").value;
    const statusEl = document.getElementById("sumo-anim-status");
    const stage = getStage("anim", "sumo-anim-canvas");
    try {
      if (mode === "master") {
        const sid = document.getElementById("sumo-anim-sel-master").value;
        if (!sid) return;
        statusEl.textContent = `正在加载总骨架苏摩 #${sid} 贴图...`;
        await stage.showMasterSomua(sid, stage.curAction, stage.curExpr);
        const sm = (MASTER_META?.somuas || []).find((x) => x.id === sid);
        statusEl.textContent = `已就绪：${sm?.name || sid} · 动作 ${stage.curAction} + 表情 ${stage.curExpr}（总骨架 Spine 4.0）`;
      } else {
        const key = document.getElementById("sumo-anim-sel-tuanzi").value;
        if (!key) return;
        statusEl.textContent = `正在加载独立团子 ${key}...`;
        const anims = await stage.loadTuanzi(key);
        const lblMap = { wait: "待机", walk: "走路", happy: "开心", normal: "平常", sad: "难过", sick: "生病" };
        document.getElementById("sumo-anim-tuanzi-btns").innerHTML = anims
          .map(
            (a) =>
              `<button class="tab-chip ${a === stage.curTuanziAnim ? "active" : ""}" data-tact="${esc(a)}" onclick="sumoStudio.pickTuanziAnim('${esc(a)}')">${esc(lblMap[a] ? `${lblMap[a]} (${a})` : a)}</button>`
          )
          .join("");
        statusEl.textContent = `已就绪：独立团子 ${key} · 共 ${anims.length} 套动画`;
      }
    } catch (e) {
      statusEl.textContent = "加载失败：" + e.message;
      toast(e.message, true);
    }
  }

  function pickMasterAction(act) {
    const stage = getStage("anim", "sumo-anim-canvas");
    stage.setMasterAnim(act, null);
    document.querySelectorAll("#sumo-anim-action-btns .tab-chip").forEach((b) => b.classList.toggle("active", b.dataset.mact === act));
  }

  function pickMasterExpr(expr) {
    const stage = getStage("anim", "sumo-anim-canvas");
    stage.setMasterAnim(null, expr);
    document.querySelectorAll("#sumo-anim-expr-btns .tab-chip").forEach((b) => b.classList.toggle("active", b.dataset.mexpr === expr));
  }

  function pickTuanziAnim(act) {
    const stage = getStage("anim", "sumo-anim-canvas");
    stage.setTuanziAnim(act);
    document.querySelectorAll("#sumo-anim-tuanzi-btns .tab-chip").forEach((b) => b.classList.toggle("active", b.dataset.tact === act));
  }

  function updateStageControls(stageKey) {
    const stage = STAGES[stageKey];
    if (!stage) return;
    const prefix = stageKey === "diy" ? "sumo-diy" : "sumo-anim";
    stage.zoom = parseFloat(document.getElementById(`${prefix}-zoom`)?.value || "1.0");
    stage.speed = parseFloat(document.getElementById(`${prefix}-speed`)?.value || "1.0");
    const shadowChk = document.getElementById(`${prefix}-shadow`);
    if (shadowChk) {
      const nextShadow = !!shadowChk.checked;
      if (stage.showShadow !== nextShadow) {
        stage.showShadow = nextShadow;
        stage.recomputeBounds();
      }
    }
    const bg = document.getElementById(`${prefix}-bg`)?.value || "checker";
    const wrap = document.getElementById(`${prefix}-stage-wrap`);
    if (wrap) {
      wrap.classList.remove("bg-checker", "bg-dark", "bg-light");
      wrap.classList.add(`bg-${bg}`);
    }
    stage.renderOnce();
  }

  function toggleStagePlay(stageKey) {
    const stage = STAGES[stageKey];
    if (!stage) return;
    stage.playing = !stage.playing;
    const btn = document.getElementById(stageKey === "diy" ? "btn-diy-play" : "btn-sumo-anim-play");
    if (btn) btn.textContent = stage.playing ? "⏸ 暂停" : "▶ 播放";
  }

  async function fillRandomBubble(inputId) {
    try {
      if (!DLG_DATA) DLG_DATA = await api("sumo_dialogues_get");
      const list = (DLG_DATA?.actions || []).filter((x) => x.text && x.text.trim());
      if (!list.length) return toast("未读取到台词库", true);
      const pick = list[Math.floor(Math.random() * list.length)];
      document.getElementById(inputId).value = pick.text;
      // Sync live bubble preview
      syncBubbleOverlay(inputId === "sumo-diy-bubble" ? "diy" : "anim");
    } catch (e) {
      toast(e.message, true);
    }
  }

  function syncBubbleOverlay(stageKey) {
    const prefix = stageKey === "diy" ? "sumo-diy" : "sumo-anim";
    const val = (document.getElementById(`${prefix}-bubble`)?.value || "").trim();
    const style = document.getElementById(`${prefix}-bubble-style`)?.value || "cute";
    const ov = document.getElementById(`${prefix}-bubble-preview`);
    if (ov) {
      ov.textContent = val;
      ov.classList.remove("style-cute", "style-meme", "style-cyber");
      ov.classList.add(`style-${style}`);
      ov.style.display = val ? "block" : "none";
    }
  }

  async function exportStageGif(stageKey) {
    const stage = STAGES[stageKey];
    if (!stage || !stage.skeleton) return toast("请先加载苏摩模型再导出 GIF", true);
    const prefix = stageKey === "diy" ? "sumo-diy" : "sumo-anim";
    const btn = document.getElementById(`${prefix}-btn-gif`);
    const fps = parseInt(document.getElementById(`${prefix}-gif-fps`)?.value || "20", 10);
    const targetSize = parseInt(document.getElementById(`${prefix}-gif-size`)?.value || "480", 10);
    const bubble = (document.getElementById(`${prefix}-bubble`)?.value || "").trim();
    const bubbleStyle = document.getElementById(`${prefix}-bubble-style`)?.value || "cute";

    let nameTag = "sumo";
    if (stageKey === "diy") {
      nameTag = (document.getElementById("sumo-diy-name")?.value || "DIY苏摩").trim() + "_" + stage.curAction;
    } else if (stage.mode === "master") {
      const sm = (MASTER_META?.somuas || []).find((x) => x.id === stage.curSomuaId);
      nameTag = `${sm?.name || stage.curSomuaId}_${stage.curAction}_${stage.curExpr}`;
    } else {
      nameTag = `${stage.curTuanziKey}_${stage.curTuanziAnim}`;
    }

    if (btn) {
      btn.disabled = true;
      btn.textContent = "⏳ 正在高清紧裁录制 GIF...";
    }
    try {
      const renderDim = Math.max(640, targetSize + 180);
      const frames = await stage.captureLoopFrames({ fps, renderDim, loops: 1 });
      const res = await api("sumo_export_gif", {
        frames,
        fps,
        filename_prefix: nameTag,
        target_size: targetSize,
        auto_crop: true,
        bubble_text: bubble,
        bubble_style: bubbleStyle,
      });
      LAST_GIF_DIR = res.out_dir;
      const openBtn = document.getElementById(`${prefix}-btn-open-gif`);
      if (openBtn) openBtn.style.display = "inline-flex";
      toast(`高清透明 GIF 导出成功：${res.filename}（${res.width}×${res.height} · ${res.frames}帧 · ${Math.round(res.size_bytes / 1024)} KB）`);
    } catch (e) {
      toast("导出 GIF 失败：" + e.message, true);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "🎞️ 导出透明 GIF 表情包";
      }
      if (typeof pollLogs === "function") pollLogs();
    }
  }

  async function exportStagePng(stageKey) {
    const stage = STAGES[stageKey];
    if (!stage || !stage.skeleton) return toast("请先加载苏摩模型", true);
    const prefix = stageKey === "diy" ? "sumo-diy" : "sumo-anim";
    const bubble = (document.getElementById(`${prefix}-bubble`)?.value || "").trim();
    const bubbleStyle = document.getElementById(`${prefix}-bubble-style`)?.value || "cute";
    const targetSize = Math.max(480, parseInt(document.getElementById(`${prefix}-gif-size`)?.value || "480", 10));
    const frame = stage.captureHiResFrame(Math.max(720, targetSize + 180));
    const nameTag = stageKey === "diy" ? (document.getElementById("sumo-diy-name")?.value || "DIY苏摩") : (stage.curSomuaId || stage.curTuanziKey || "sumo");
    try {
      const res = await api("sumo_export_png", {
        frame,
        filename_prefix: nameTag,
        target_size: targetSize,
        auto_crop: true,
        bubble_text: bubble,
        bubble_style: bubbleStyle,
      });
      LAST_GIF_DIR = res.out_dir;
      const openBtn = document.getElementById(`${prefix}-btn-open-gif`);
      if (openBtn) openBtn.style.display = "inline-flex";
      toast(`高清透明 PNG 导出成功：${res.filename}（${res.width}×${res.height}）`);
    } catch (e) {
      toast("导出 PNG 失败：" + e.message, true);
    }
    if (typeof pollLogs === "function") pollLogs();
  }

  async function openGifDir() {
    if (!LAST_GIF_DIR) return;
    try {
      await api("open_folder", { path: LAST_GIF_DIR });
    } catch (e) {
      toast(e.message, true);
    }
  }

  // -----------------------------------------------------------------------
  // TAB 4: DIY 9-Part Breeding Lab + Preset Vault + Write to Game
  // -----------------------------------------------------------------------
  let DIY_TAB_INITED = false;

  async function initSumoDiyTab() {
    const statusEl = document.getElementById("sumo-diy-status");
    try {
      if (!DIY_TAB_INITED) {
        statusEl.textContent = "正在初始化 9 部件贴贴混血总骨架...";
        await ensureMasterAssetsLoaded();
        buildDiyPartSelectors();
        await loadDiyPresets();
        DIY_TAB_INITED = true;
        // Load first Somua as initial base
        const firstId = MASTER_META?.somuas?.[0]?.id || "10";
        loadBaseIntoDiy(firstId);
      } else {
        await refreshDiyPreview();
      }
    } catch (e) {
      statusEl.textContent = "初始化失败：" + e.message;
      toast(e.message, true);
    }
  }

  function buildDiyPartSelectors() {
    const somuas = MASTER_META?.somuas || [];
    const optHtml = somuas
      .map((s) => `<option value="${esc(s.id)}">${esc(s.name)} (#${esc(s.id)})</option>`)
      .join("");

    // Base loader, Breeding parent A/B, and Write-to-Game target
    ["sumo-diy-base", "sumo-diy-parent-a", "sumo-diy-parent-b", "sumo-diy-write-target"].forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.innerHTML = optHtml;
    });
    if (somuas.length > 1) {
      const pb = document.getElementById("sumo-diy-parent-b");
      if (pb) pb.selectedIndex = Math.min(5, somuas.length - 1);
    }
    ["sumo-diy-base", "sumo-diy-parent-a", "sumo-diy-parent-b", "sumo-diy-write-target"].forEach((id) => {
      attachSearchSelect(document.getElementById(id), "输入名称或编号搜索...");
    });

    // 9 individual part dropdowns (searchable!)
    const grid = document.getElementById("sumo-diy-parts-grid");
    grid.innerHTML = (MASTER_META?.parts || [])
      .map((p) => {
        const withPart = somuas.filter((s) => s.parts_avail[p.key]);
        const options = [];
        if (!p.required) {
          options.push(`<option value="">🚫 无（不佩戴此部件）</option>`);
        }
        withPart.forEach((s) => {
          options.push(`<option value="${esc(s.id)}">${esc(s.name)} (#${esc(s.id)})</option>`);
        });
        return `
          <div class="diy-part-item">
            <label class="field-label">${esc(p.label)}${p.required ? ' <span style="color:var(--accent)">*</span>' : ""} <span style="font-weight:400;opacity:.7">(${withPart.length}款)</span></label>
            <select class="input" id="diy-part-${esc(p.key)}" onchange="sumoStudio.refreshDiyPreview()">${options.join("")}</select>
          </div>`;
      })
      .join("");
    (MASTER_META?.parts || []).forEach((p) => {
      attachSearchSelect(document.getElementById(`diy-part-${p.key}`), `搜索${p.label}来源...`);
    });

    // DIY preview action/expr selectors
    const actSel = document.getElementById("sumo-diy-action");
    actSel.innerHTML = (MASTER_META?.actions || [])
      .map((a) => `<option value="${esc(a.id)}">${esc(a.label)}</option>`)
      .join("");
    const exprSel = document.getElementById("sumo-diy-expr");
    exprSel.innerHTML = (MASTER_META?.expressions || [])
      .map((e) => `<option value="${esc(e.id)}">${esc(e.label)}</option>`)
      .join("");
  }

  function readDiyPartsFromUI() {
    const parts = {};
    for (const pk of Object.keys(PART_LABELS)) {
      const el = document.getElementById(`diy-part-${pk}`);
      parts[pk] = el ? el.value : "";
    }
    return parts;
  }

  function setDiyPartsToUI(parts) {
    for (const pk of Object.keys(PART_LABELS)) {
      const el = document.getElementById(`diy-part-${pk}`);
      if (!el) continue;
      const val = parts[pk] || "";
      const hasOpt = Array.from(el.options).some((o) => o.value === val);
      el.value = hasOpt ? val : (el.options[0]?.value || "");
      syncSearchSelect(el);
    }
  }

  function loadBaseIntoDiy(somuaId) {
    const sid = somuaId || document.getElementById("sumo-diy-base").value;
    const sm = (MASTER_META?.somuas || []).find((x) => x.id === String(sid));
    if (!sm) return;
    const parts = {};
    for (const pk of Object.keys(PART_LABELS)) {
      parts[pk] = sm.parts_avail[pk] ? sm.id : "";
    }
    setDiyPartsToUI(parts);
    refreshDiyPreview();
  }

  function breedFromParents() {
    const idA = document.getElementById("sumo-diy-parent-a").value;
    const idB = document.getElementById("sumo-diy-parent-b").value;
    const smA = (MASTER_META?.somuas || []).find((x) => x.id === idA);
    const smB = (MASTER_META?.somuas || []).find((x) => x.id === idB);
    if (!smA || !smB) return;
    const parts = {};
    for (const pk of Object.keys(PART_LABELS)) {
      const candA = smA.parts_avail[pk] ? smA.id : "";
      const candB = smB.parts_avail[pk] ? smB.id : "";
      if (candA && candB) parts[pk] = Math.random() < 0.5 ? candA : candB;
      else if (candA || candB) parts[pk] = Math.random() < 0.75 ? (candA || candB) : "";
      else parts[pk] = "";
    }
    // Guarantee required parts
    if (!parts.body) parts.body = smA.id;
    if (!parts.expression) parts.expression = smB.id;
    setDiyPartsToUI(parts);
    document.getElementById("sumo-diy-name").value = `${smA.name}×${smB.name}混血`;
    refreshDiyPreview();
    toast(`贴贴成功！已从「${smA.name}」与「${smB.name}」随机遗传 9 大部件`);
  }

  function randomizeAllParts() {
    const somuas = MASTER_META?.somuas || [];
    if (!somuas.length) return;
    const parts = {};
    for (const p of MASTER_META.parts) {
      const cands = somuas.filter((s) => s.parts_avail[p.key]);
      if (!p.required && Math.random() < 0.35) {
        parts[p.key] = "";
      } else if (cands.length) {
        parts[p.key] = cands[Math.floor(Math.random() * cands.length)].id;
      } else {
        parts[p.key] = "";
      }
    }
    setDiyPartsToUI(parts);
    document.getElementById("sumo-diy-name").value = `随机混血团子_${Math.floor(100 + Math.random() * 900)}`;
    refreshDiyPreview();
  }

  async function refreshDiyPreview() {
    const stage = getStage("diy", "sumo-diy-canvas");
    const parts = readDiyPartsFromUI();
    const act = document.getElementById("sumo-diy-action")?.value || "await";
    const expr = document.getElementById("sumo-diy-expr")?.value || "normal";
    const statusEl = document.getElementById("sumo-diy-status");
    try {
      statusEl.textContent = "正在混合 9 部件皮肤并按需加载贴图...";
      await stage.applyMasterParts(parts, act, expr);
      const usedCount = Object.values(parts).filter(Boolean).length;
      statusEl.textContent = `实时 60FPS 混血预览中 · 已装配 ${usedCount}/9 个部件（骨骼精确对齐零错位）`;
    } catch (e) {
      statusEl.textContent = "预览失败：" + e.message;
    }
  }

  async function loadDiyPresets() {
    try {
      const res = await api("sumo_diy_presets_list");
      DIY_PRESETS = res.presets || [];
      renderDiyPresets();
    } catch (e) {
      toast("加载 DIY 预设失败：" + e.message, true);
    }
  }

  function renderDiyPresets() {
    const box = document.getElementById("sumo-diy-preset-list");
    if (!box) return;
    if (!DIY_PRESETS.length) {
      box.innerHTML = `<div style="color:var(--text-muted);font-size:13px;padding:8px 0">还没有保存任何 DIY 苏摩预留方案，捏完团子点上方「💾 保存为 DIY 预留方案」即可珍藏！</div>`;
      return;
    }
    const nameMap = new Map((MASTER_META?.somuas || []).map((s) => [s.id, s.name]));
    box.innerHTML = DIY_PRESETS.map((pr) => {
      const summary = Object.entries(pr.parts || {})
        .filter(([, v]) => v)
        .slice(0, 5)
        .map(([k, v]) => `${PART_LABELS[k] || k}:${nameMap.get(v) || "#" + v}`)
        .join(" · ");
      return `
        <div class="list-item" style="align-items:center">
          <div style="display:flex;align-items:center;gap:12px;min-width:0;flex:1">
            <div style="width:52px;height:52px;border-radius:10px;background:var(--bg);border:1px solid var(--border);display:flex;align-items:center;justify-content:center;overflow:hidden;flex-shrink:0">
              ${pr.thumb ? `<img src="${pr.thumb}" style="width:100%;height:100%;object-fit:contain" />` : "🍡"}
            </div>
            <div style="min-width:0">
              <div style="font-weight:700;font-size:13.5px">${esc(pr.name)}</div>
              <div style="font-size:11.5px;color:var(--text-sec);white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(summary)}</div>
              <div style="font-size:11px;color:var(--text-muted)">${esc(pr.updated_at || "")}</div>
            </div>
          </div>
          <div class="row" style="gap:6px;flex-shrink:0">
            <button class="btn btn-sm btn-primary" onclick="sumoStudio.loadPreset('${esc(pr.id)}')">载入</button>
            <button class="btn btn-sm" onclick="sumoStudio.copyPresetJson('${esc(pr.id)}')">分享码</button>
            <button class="btn btn-sm btn-danger" onclick="sumoStudio.deletePreset('${esc(pr.id)}')">删除</button>
          </div>
        </div>`;
    }).join("");
  }

  async function saveCurrentDiyPreset() {
    const stage = STAGES["diy"];
    const name = (document.getElementById("sumo-diy-name").value || "").trim() || "我的DIY团子";
    const parts = readDiyPartsFromUI();
    const thumb = stage && stage.skeleton ? stage.captureCompositeDataUrl(144, 144, "") : "";
    try {
      const res = await api("sumo_diy_preset_save", { name, parts, thumb });
      DIY_PRESETS = res.presets || [];
      renderDiyPresets();
      toast(`已保存 DIY 预留方案：${res.preset.name}`);
    } catch (e) {
      toast(e.message, true);
    }
    if (typeof pollLogs === "function") pollLogs();
  }

  function loadPreset(pid) {
    const pr = DIY_PRESETS.find((x) => x.id === pid);
    if (!pr) return;
    document.getElementById("sumo-diy-name").value = pr.name || "";
    setDiyPartsToUI(pr.parts || {});
    refreshDiyPreview();
    toast(`已载入方案：${pr.name}`);
  }

  async function deletePreset(pid) {
    if (!confirm("确定删除该 DIY 预留方案吗？")) return;
    try {
      const res = await api("sumo_diy_preset_delete", { id: pid });
      DIY_PRESETS = res.presets || [];
      renderDiyPresets();
      toast("已删除方案");
    } catch (e) {
      toast(e.message, true);
    }
  }

  function copyPresetJson(pid) {
    const pr = DIY_PRESETS.find((x) => x.id === pid);
    if (!pr) return;
    const shareObj = { name: pr.name, parts: pr.parts, note: pr.note || "" };
    const txt = JSON.stringify(shareObj);
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(txt).then(() => toast("已复制 DIY 方案 JSON 分享码！"));
    } else {
      prompt("请复制下方 DIY 方案分享码：", txt);
    }
  }

  async function importPresetJson() {
    const txt = prompt("请粘贴 DIY 苏摩方案 JSON 分享码：");
    if (!txt || !txt.trim()) return;
    try {
      const res = await api("sumo_diy_preset_import", { json_text: txt.trim() });
      DIY_PRESETS = res.presets || [];
      renderDiyPresets();
      toast(`成功导入 ${res.imported} 个 DIY 方案！`);
    } catch (e) {
      toast(e.message, true);
    }
  }

  async function applyDiyToGame() {
    const targetSel = document.getElementById("sumo-diy-write-target");
    const targetId = targetSel.value;
    if (!targetId) return toast("请选择要覆写的游戏内目标苏摩", true);
    const sm = (MASTER_META?.somuas || []).find((x) => x.id === targetId);
    const diyName = (document.getElementById("sumo-diy-name").value || "").trim() || `${sm?.name || "#" + targetId} DIY`;
    const syncPortrait = document.getElementById("sumo-diy-sync-portrait").checked;
    const parts = readDiyPartsFromUI();
    const stage = STAGES["diy"];
    const portraitB64 = syncPortrait && stage && stage.skeleton ? stage.captureHiResFrame(680) : "";

    const btn = document.getElementById("btn-diy-apply-game");
    btn.disabled = true;
    try {
      const res = await api("sumo_diy_apply", {
        target_somua_id: targetId,
        parts,
        display_name: diyName,
        sync_portrait: syncPortrait,
        portrait_b64: portraitB64,
      });
      if (typeof renderState === "function") renderState(res.state);
      // Invalidate cached master skel so next reload reflects latest if needed
      toast(`DIY 混血已写入游戏：目标「${sm?.name || targetId}」，重启游戏生效！`);
    } catch (e) {
      toast("写入失败：" + e.message, true);
    } finally {
      btn.disabled = false;
      if (typeof pollLogs === "function") pollLogs();
    }
  }

  // -----------------------------------------------------------------------
  // TAB 5: Somua Dialogues & Trigger Conditions Editor
  // -----------------------------------------------------------------------
  async function initSumoDialoguesTab(force = false) {
    if (!force && DLG_DATA) {
      renderDialogueTable();
      return;
    }
    const listEl = document.getElementById("sumo-dlg-list");
    listEl.innerHTML = `<div style="color:var(--text-sec);font-size:13px;padding:12px">正在解析 ConfigPackage/dangoAction.bytes 与 dangoStory.bytes...</div>`;
    try {
      DLG_DATA = await api("sumo_dialogues_get");
      DLG_DIRTY_ACTIONS = false;
      DLG_DIRTY_STORIES = false;
      populateDialogueFilters();
      renderDialogueTable();
      updateDialogueDirtyBadge();
    } catch (e) {
      listEl.innerHTML = `<div style="color:var(--danger);font-size:13px">加载失败：${esc(e.message)}</div>`;
    }
  }

  function populateDialogueFilters() {
    const petSel = document.getElementById("sumo-dlg-filter-pet");
    const choices = DLG_DATA?.dango_choices || [];
    petSel.innerHTML =
      `<option value="all">全部角色（通用+专属）</option><option value="0">仅通用台词（所有苏摩）</option><option value="exclusive">仅角色专属台词</option>` +
      choices.map((c) => `<option value="${c.id}">${esc(c.name)} (#${c.id})</option>`).join("");

    // Modal selectors
    const mPet = document.getElementById("dlg-ed-pet");
    mPet.innerHTML =
      `<option value="0">通用（所有苏摩都会说）</option>` +
      choices.map((c) => `<option value="${c.id}">${esc(c.name)} (#${c.id})</option>`).join("");

    const mAnim = document.getElementById("dlg-ed-anim");
    mAnim.innerHTML = (DLG_DATA?.anim_options || [])
      .map((a) => `<option value="${esc(a.id)}">${esc(a.label)}</option>`)
      .join("");

    const mCond = document.getElementById("dlg-ed-cond");
    mCond.innerHTML = (DLG_DATA?.cond_types || [])
      .map((c) => `<option value="${c.id}">${esc(c.label)}</option>`)
      .join("");

    const mRoommate = document.getElementById("dlg-ed-param-add");
    mRoommate.innerHTML =
      `<option value="">+ 添加同屋/关联苏摩条件...</option>` +
      choices.map((c) => `<option value="${c.id}">${esc(c.name)} (#${c.id})</option>`).join("");
  }

  function switchDialogueSub(tab) {
    DLG_TAB = tab;
    document.querySelectorAll("#sumo-dlg-subtabs .tab-chip").forEach((b) => b.classList.toggle("active", b.dataset.dlgtab === tab));
    document.getElementById("sumo-dlg-action-filters").style.display = tab === "actions" ? "flex" : "none";
    document.getElementById("btn-dlg-add-action").style.display = tab === "actions" ? "inline-flex" : "none";
    renderDialogueTable();
  }

  function updateDialogueDirtyBadge() {
    const el = document.getElementById("sumo-dlg-dirty-tip");
    if (!el) return;
    if (DLG_DIRTY_ACTIONS || DLG_DIRTY_STORIES) {
      el.textContent = "● 有未写入游戏的台词修改";
      el.style.color = "var(--warn)";
    } else {
      el.textContent = "已与当前游戏配置同步";
      el.style.color = "var(--text-sec)";
    }
  }

  function recomputeActionSummary(row) {
    const byId = new Map((DLG_DATA?.dango_choices || []).map((c) => [c.id, c.name]));
    const condMap = new Map((DLG_DATA?.cond_types || []).map((c) => [c.id, c.label]));
    const animMap = new Map((DLG_DATA?.anim_options || []).map((c) => [c.id, c.label]));
    row.pet_name = row.pet_id > 0 ? (byId.get(row.pet_id) || `#${row.pet_id}`) : "通用（所有苏摩）";
    row.cond_label = condMap.get(row.cond_type) || `类型 ${row.cond_type}`;
    row.anim_label = animMap.get(row.anim) || (row.anim || "默认");
    row.param_names = (row.cond_params || []).map((p) => byId.get(p) || `#${p}`);
    const who = row.pet_id > 0 ? `专属：${row.pet_name}` : "通用（任意苏摩）";
    if (row.param_names.length) {
      row.cond_summary =
        row.cond_type === 1
          ? `${who} · 同屋包含 [${row.param_names.join(" / ")}] 时触发`
          : `${who} · 遇到/互动对象 [${row.param_names.join(" / ")}] 时触发`;
    } else {
      row.cond_summary = `${who} · ${row.cond_label}${row.stage === 2 ? " · 幼年阶段2" : ""}`;
    }
  }

  function renderDialogueTable() {
    const box = document.getElementById("sumo-dlg-list");
    if (!DLG_DATA) return;

    if (DLG_TAB === "stories") {
      const stories = DLG_DATA.stories || [];
      document.getElementById("sumo-dlg-count").textContent = `共 ${stories.length} 条互动/抱抱事件文案 (dangoStory.bytes)`;
      box.innerHTML = stories
        .map(
          (st, idx) => `
          <div class="dlg-row">
            <div style="flex:1;min-width:0">
              <div style="display:flex;gap:8px;align-items:center;margin-bottom:6px">
                <span class="tag tag-teal">#${st.id}</span>
                <span style="font-size:12px;color:var(--text-sec)">${esc(st.trigger_desc)}</span>
              </div>
              <input class="input" value="${esc(st.desc)}" onchange="sumoStudio.editStoryText(${idx}, this.value)" />
            </div>
          </div>`
        )
        .join("");
      return;
    }

    const q = (document.getElementById("sumo-dlg-search").value || "").trim().toLowerCase();
    const fPet = document.getElementById("sumo-dlg-filter-pet").value;
    const fCond = document.getElementById("sumo-dlg-filter-cond").value;
    const fAnim = document.getElementById("sumo-dlg-filter-anim").value;

    const all = DLG_DATA.actions || [];
    const filtered = all
      .map((row, idx) => ({ row, idx }))
      .filter(({ row }) => {
        if (fPet === "0" && row.pet_id !== 0) return false;
        if (fPet === "exclusive" && row.pet_id === 0) return false;
        if (fPet !== "all" && fPet !== "0" && fPet !== "exclusive" && String(row.pet_id) !== fPet) return false;
        if (fCond !== "all" && String(row.cond_type) !== fCond) return false;
        if (fAnim !== "all" && row.anim !== fAnim) return false;
        if (q) {
          const hay = `${row.text} ${row.pet_name} ${row.cond_summary} ${row.id}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });

    document.getElementById("sumo-dlg-count").textContent = `共 ${all.length} 条随机台词，当前筛选显示 ${filtered.length} 条`;

    if (!filtered.length) {
      box.innerHTML = `<div style="color:var(--text-muted);font-size:13px;padding:12px">没有匹配的台词记录。</div>`;
      return;
    }

    const condClass = { 1: "tag-teal", 2: "tag-skin", 3: "tag-ok" };
    box.innerHTML = filtered
      .slice(0, 150)
      .map(
        ({ row, idx }) => `
        <div class="dlg-row">
          <div style="flex:1;min-width:0">
            <div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-bottom:5px">
              <span class="tag ${condClass[row.cond_type] || "tag-teal"}">${esc(row.cond_label)}</span>
              <span class="tag tag-ok">${esc(row.pet_name)}</span>
              ${row.anim ? `<span class="tag tag-skin">表情:${esc(row.anim)}</span>` : ""}
              <span style="font-size:11.5px;color:var(--text-sec)">权重 ${row.weight} · ID #${row.id}</span>
            </div>
            <div style="font-size:13.5px;font-weight:600;margin-bottom:4px;word-break:break-word">「${esc(row.text)}」</div>
            <div style="font-size:11.5px;color:var(--text-sec)">触发条件：${esc(row.cond_summary)}</div>
          </div>
          <div class="row" style="gap:6px;flex-shrink:0">
            <button class="btn btn-sm" onclick="sumoStudio.openActionEditor(${idx})">✏️ 编辑</button>
            <button class="btn btn-sm btn-danger" onclick="sumoStudio.deleteActionRow(${idx})">删除</button>
          </div>
        </div>`
      )
      .join("") +
      (filtered.length > 150
        ? `<div style="text-align:center;font-size:12px;color:var(--text-sec);padding:10px">仅展示前 150 条，请使用上方搜索或角色筛选快速定位。</div>`
        : "");
  }

  function editStoryText(idx, val) {
    if (!DLG_DATA || !DLG_DATA.stories[idx]) return;
    DLG_DATA.stories[idx].desc = val;
    DLG_DIRTY_STORIES = true;
    updateDialogueDirtyBadge();
  }

  let EDITING_ACTION_IDX = -1;
  let EDITING_PARAMS = [];

  function openActionEditor(idx) {
    EDITING_ACTION_IDX = idx;
    const isNew = idx < 0;
    const row = isNew
      ? {
          id: Math.max(0, ...(DLG_DATA?.actions || []).map((r) => r.id)) + 1,
          pet_id: 0,
          stage: 1,
          cond_type: 1,
          cond_params: [],
          anim: "happy",
          text: "",
          weight: 30,
        }
      : DLG_DATA.actions[idx];

    document.getElementById("dlg-modal-title").textContent = isNew ? "新增苏摩随机台词" : `编辑台词 #${row.id}`;
    document.getElementById("dlg-ed-text").value = row.text || "";
    document.getElementById("dlg-ed-pet").value = String(row.pet_id || 0);
    document.getElementById("dlg-ed-cond").value = String(row.cond_type || 1);
    document.getElementById("dlg-ed-anim").value = row.anim || "";
    document.getElementById("dlg-ed-weight").value = String(row.weight || 30);
    document.getElementById("dlg-ed-stage").value = String(row.stage || 1);
    EDITING_PARAMS = [...(row.cond_params || [])];
    renderEditingParamsChips();
    document.getElementById("dlg-edit-modal").classList.add("open");
  }

  function closeActionEditor() {
    document.getElementById("dlg-edit-modal").classList.remove("open");
  }

  function renderEditingParamsChips() {
    const byId = new Map((DLG_DATA?.dango_choices || []).map((c) => [c.id, c.name]));
    const box = document.getElementById("dlg-ed-params-chips");
    if (!EDITING_PARAMS.length) {
      box.innerHTML = `<span style="font-size:12px;color:var(--text-muted)">无限定（不要求特定同屋/互动对象）</span>`;
      return;
    }
    box.innerHTML = EDITING_PARAMS.map(
      (p, i) =>
        `<span class="tag tag-teal" style="cursor:pointer" title="点击移除" onclick="sumoStudio.removeEditParam(${i})">${esc(byId.get(p) || "#" + p)} ✕</span>`
    ).join("");
  }

  function addEditParam() {
    const sel = document.getElementById("dlg-ed-param-add");
    const v = parseInt(sel.value, 10);
    if (!isNaN(v) && !EDITING_PARAMS.includes(v)) {
      EDITING_PARAMS.push(v);
      renderEditingParamsChips();
    }
    sel.value = "";
  }

  function removeEditParam(i) {
    EDITING_PARAMS.splice(i, 1);
    renderEditingParamsChips();
  }

  function commitActionEditor() {
    const text = document.getElementById("dlg-ed-text").value.trim();
    if (!text) return toast("台词文本不能为空", true);
    const pet_id = parseInt(document.getElementById("dlg-ed-pet").value, 10) || 0;
    const cond_type = parseInt(document.getElementById("dlg-ed-cond").value, 10) || 1;
    const anim = document.getElementById("dlg-ed-anim").value || "";
    const weight = Math.max(1, parseInt(document.getElementById("dlg-ed-weight").value, 10) || 30);
    const stage = parseInt(document.getElementById("dlg-ed-stage").value, 10) || 1;

    if (EDITING_ACTION_IDX < 0) {
      const nextId = Math.max(0, ...(DLG_DATA?.actions || []).map((r) => r.id)) + 1;
      const newRow = { id: nextId, pet_id, stage, cond_type, cond_params: [...EDITING_PARAMS], anim, text, weight };
      recomputeActionSummary(newRow);
      DLG_DATA.actions.unshift(newRow);
    } else {
      const row = DLG_DATA.actions[EDITING_ACTION_IDX];
      Object.assign(row, { pet_id, stage, cond_type, cond_params: [...EDITING_PARAMS], anim, text, weight });
      recomputeActionSummary(row);
    }
    DLG_DIRTY_ACTIONS = true;
    closeActionEditor();
    renderDialogueTable();
    updateDialogueDirtyBadge();
    toast("台词已暂存，请点击「⚡ 写入游戏配置」生效！");
  }

  function deleteActionRow(idx) {
    if (!confirm("确定删除这条台词吗？")) return;
    DLG_DATA.actions.splice(idx, 1);
    DLG_DIRTY_ACTIONS = true;
    renderDialogueTable();
    updateDialogueDirtyBadge();
  }

  async function saveDialoguesToGame() {
    if (!DLG_DATA) return;
    const payload = {};
    if (DLG_DIRTY_ACTIONS || DLG_TAB === "actions") {
      payload.actions = DLG_DATA.actions.map((r) => ({
        id: r.id,
        pet_id: r.pet_id,
        stage: r.stage,
        cond_type: r.cond_type,
        cond_params: r.cond_params || [],
        anim: r.anim || "",
        text: r.text || "",
        weight: r.weight || 30,
      }));
    }
    if (DLG_DIRTY_STORIES || DLG_TAB === "stories") {
      payload.stories = DLG_DATA.stories.map((s) => ({
        id: s.id,
        param1: s.param1,
        param2: s.param2,
        desc: s.desc || "",
      }));
    }
    const btn = document.getElementById("btn-dlg-save");
    btn.disabled = true;
    try {
      const res = await api("sumo_dialogues_save", payload);
      DLG_DIRTY_ACTIONS = false;
      DLG_DIRTY_STORIES = false;
      updateDialogueDirtyBadge();
      if (typeof renderState === "function") renderState(res.state);
      toast("苏摩台词已安全写入 ConfigPackage，重启游戏生效！");
    } catch (e) {
      toast("保存台词失败：" + e.message, true);
    } finally {
      btn.disabled = false;
      if (typeof pollLogs === "function") pollLogs();
    }
  }

  async function restoreDialoguesOfficial() {
    if (!confirm("确定撤销所有自定义苏摩台词，恢复官方原版台词表吗？")) return;
    try {
      await api("extra_restore_one", { entry_id: "sumo_dialogue:dangoAction" });
      const res = await api("extra_restore_one", { entry_id: "sumo_dialogue:dangoStory" });
      if (typeof renderState === "function") renderState(res.state);
      await initSumoDialoguesTab(true);
      toast("已无损恢复官方原版苏摩台词！");
    } catch (e) {
      toast(e.message, true);
    }
    if (typeof pollLogs === "function") pollLogs();
  }

  async function loadActiveDiyIntoWorkshop(entry) {
    if (!entry || !entry.options || !entry.options.parts) return;
    // Switch to Somua page -> DIY subtab
    const navBtn = document.querySelector('.nav-item[data-page="sumo"]');
    if (navBtn) navBtn.click();
    const diyTab = document.querySelector('.sumo-subtab[data-sumosub="diy"]');
    if (diyTab) diyTab.click();
    await initSumoDiyTab();
    setDiyPartsToUI(entry.options.parts);
    const targetSel = document.getElementById("sumo-diy-write-target");
    if (targetSel && entry.target) {
      targetSel.value = String(entry.target);
      syncSearchSelect(targetSel);
    }
    const nameInp = document.getElementById("sumo-diy-name");
    if (nameInp) {
      nameInp.value = (entry.label || "").replace(/^苏摩DIY混血\s*/, "").replace(/\s*\(#\d+\)$/, "") || `DIY_${entry.target}`;
    }
    await refreshDiyPreview();
    toast(`已将「${entry.label || entry.target}」的 9 部件配方载入 DIY 工坊，可继续微调或保存预设！`);
  }

  // -----------------------------------------------------------------------
  // TAB 2 (Top Card): Master Rig 68-Somua Custom Texture & Parts Workshop
  // -----------------------------------------------------------------------
  let MASTER_TEX_INITED = false;
  let MASTER_TEX_EXPORT_DIR = "";
  let MASTER_PARTS_META = null;
  let MASTER_PARTS_MOD_ONLY = false;
  let MASTER_PARTS_BUST = 1;

  function invalidateMasterCache() {
    MASTER_META = null;
    MASTER_SKEL_BYTES = null;
    MASTER_ATLAS_TEXT = null;
    for (const key of Object.keys(STAGES)) {
      const st = STAGES[key];
      if (!st) continue;
      st._disposeCurrentAtlas();
      if (st.mode === "master") {
        st.skeletonData = null;
        st.skeleton = null;
        st.state = null;
      }
      st.texBust = (st.texBust || 1) + 1;
    }
  }

  function _getSelectedMasterTexSomua() {
    const sel = document.getElementById("sumo-master-tex-sel");
    const sid = sel ? String(sel.value || "").trim() : "";
    const meta = (MASTER_META?.somuas || []).find((x) => String(x.id) === sid);
    return { sid, meta };
  }

  function _renderMasterTexPageInputs(meta, prefillByTex = null) {
    const box = document.getElementById("sumo-master-tex-pages-list");
    if (!box) return;
    if (!meta || !(meta.own_pages || []).length) {
      box.innerHTML = `<div style="font-size:12px;color:var(--text-muted)">该苏摩未匹配到专属图集页。</div>`;
      return;
    }
    const pages = meta.own_pages;
    box.innerHTML = pages
      .map((pg) => {
        const stem = pg.replace(/\.png$/i, "");
        const pre = prefillByTex && prefillByTex[stem] ? prefillByTex[stem] : "";
        return `
          <div class="row" style="gap:8px;align-items:center">
            <span class="tag tag-teal" style="min-width:104px;justify-content:center">${esc(stem)}</span>
            <input class="input sumo-mtex-path-in" data-tex-name="${esc(stem)}" style="flex:1" placeholder="选择改好的 ${esc(stem)}.png..." value="${esc(pre)}" />
            <button class="btn btn-sm" onclick="sumoStudio.browseMasterTexFile('${esc(stem)}')">📁 选择 PNG</button>
          </div>`;
      })
      .join("");
  }

  function browseMasterTexFile(texName) {
    const inp = document.querySelector(`.sumo-mtex-path-in[data-tex-name="${texName}"]`);
    if (!inp) return;
    const p = window.StudioUpload
      ? window.StudioUpload.pickFile({
          kind: "png",
          title: `🍡 选择苏摩 Spine 贴图页 (${texName}.png)`,
          subtitle: "拖入精修好的 Spine UV 整页贴图（不裁剪以保护 UV 坐标），或打开文件管理器",
          initialDir: inp.value || MASTER_TEX_EXPORT_DIR || "",
        })
      : api("browse_file", { kind: "png", initial_dir: inp.value || MASTER_TEX_EXPORT_DIR || "" });
    p.then((res) => {
      if (res && !res.cancelled && res.path) inp.value = res.path;
    }).catch((e) => toast(e.message, true));
  }

  async function initSumoCustomMasterUI() {
    const sel = document.getElementById("sumo-master-tex-sel");
    if (!sel) return;
    const infoEl = document.getElementById("sumo-master-tex-info");
    try {
      await ensureMasterAssetsLoaded();
      const prev = sel.value;
      const somuas = MASTER_META?.somuas || [];
      sel.innerHTML = somuas
        .map((s) => {
          const pages = s.own_pages || [];
          const newTag = s.has_tuanzi ? "" : " · [新/仅大作战]";
          const pgTag = pages.length > 1 ? ` · ${pages.length}页` : "";
          return `<option value="${esc(s.id)}" data-name="${esc(s.name)}">${esc(s.name)} (#${esc(s.id)})${newTag}${pgTag}</option>`;
        })
        .join("");
      if (prev && somuas.some((x) => String(x.id) === prev)) {
        sel.value = prev;
      } else if (!MASTER_TEX_INITED) {
        // Default to first battle-only new Somua (e.g. #4554 or first available) for quick discovery
        const firstNew = somuas.find((x) => !x.has_tuanzi) || somuas[0];
        if (firstNew) sel.value = String(firstNew.id);
      }
      attachSearchSelect(sel, "搜索大作战苏摩名称或编号（含新苏摩）...");
      MASTER_TEX_INITED = true;
      await onMasterTexSomuaChange();
    } catch (e) {
      if (infoEl) infoEl.textContent = "加载总骨架失败：" + e.message;
      toast(e.message, true);
    }
  }

  async function onMasterTexSomuaChange() {
    const { sid, meta } = _getSelectedMasterTexSomua();
    const infoEl = document.getElementById("sumo-master-tex-info");
    const openExpBtn = document.getElementById("btn-sumo-master-open-exp");
    MASTER_TEX_EXPORT_DIR = "";
    if (openExpBtn) openExpBtn.style.display = "none";
    if (!meta) {
      if (infoEl) infoEl.textContent = "请选择苏摩";
      _renderMasterTexPageInputs(null);
      _renderMasterPartsGrid(null);
      return;
    }
    const pages = meta.own_pages || [];
    if (infoEl) {
      infoEl.innerHTML = `${meta.has_tuanzi ? "老/新双套" : "<b style='color:#2dd4bf'>大作战专属新苏摩</b>"} · 专属图集页：<code>${esc(pages.join(", "))}</code> · 部件数：<b>${meta.own_region_count || 0}</b>`;
    }
    _renderMasterTexPageInputs(meta);
    // Strictly read-only status load on switch (never auto re-split/overwrite!)
    await refreshMasterParts(true);
  }

  async function exportMasterTex() {
    const { sid, meta } = _getSelectedMasterTexSomua();
    if (!sid || !meta) return toast("请先选择目标大作战苏摩", true);
    try {
      const res = await api("sumo_master_export_tex", { somua_id: sid, unpremultiply: true });
      MASTER_TEX_EXPORT_DIR = res.out_dir || "";
      const openBtn = document.getElementById("btn-sumo-master-open-exp");
      if (openBtn) openBtn.style.display = MASTER_TEX_EXPORT_DIR ? "inline-flex" : "none";
      const prefill = {};
      for (const t of res.textures || []) {
        prefill[t.name] = t.file;
      }
      _renderMasterTexPageInputs(meta, prefill);
      toast(`已导出 ${meta.name}(#${sid}) 的 ${(res.textures || []).length} 张直通 Alpha 图集 PNG，改完直接点回填！`);
    } catch (e) {
      toast(e.message, true);
    }
    if (typeof pollLogs === "function") pollLogs();
  }

  async function openMasterExportDir() {
    if (!MASTER_TEX_EXPORT_DIR) return;
    try {
      await api("open_folder", { path: MASTER_TEX_EXPORT_DIR });
    } catch (e) {
      toast(e.message, true);
    }
  }

  async function applyMasterTex() {
    const { sid, meta } = _getSelectedMasterTexSomua();
    if (!sid || !meta) return toast("请先选择目标大作战苏摩", true);
    const tex_paths = {};
    document.querySelectorAll(".sumo-mtex-path-in").forEach((inp) => {
      const tn = inp.dataset.texName;
      const val = String(inp.value || "").trim();
      if (tn && val) tex_paths[tn] = val;
    });
    if (!Object.keys(tex_paths).length) {
      return toast("请先导出或为至少一张图集页选择改好的 PNG 文件", true);
    }
    const premultiply_alpha = !!document.getElementById("sumo-master-chk-pma")?.checked;
    const btn = document.getElementById("btn-sumo-master-apply-tex");
    if (btn) btn.disabled = true;
    try {
      const res = await api("sumo_master_custom_tex", {
        somua_id: sid,
        display_name: meta.name,
        tex_paths,
        premultiply_alpha,
      });
      invalidateMasterCache();
      if (typeof MODE_IMG_BUST !== "undefined") MODE_IMG_BUST++;
      if (typeof renderState === "function") renderState(res.state);
      toast(`已成功回填 ${meta.name}(#${sid}) 大作战贴图（${Object.keys(tex_paths).length} 页），重启游戏即可生效！`);
    } catch (e) {
      toast(e.message, true);
    } finally {
      if (btn) btn.disabled = false;
      if (typeof pollLogs === "function") pollLogs();
    }
  }

  function _renderMasterPartsGrid(meta) {
    MASTER_PARTS_META = meta || null;
    const grid = document.getElementById("sumo-master-parts-grid");
    const tip = document.getElementById("sumo-master-parts-tip");
    const dirBtn = document.getElementById("btn-sumo-master-parts-dir");
    if (!grid || !tip) return;

    if (!meta || !(meta.parts || []).length) {
      if (dirBtn) dirBtn.style.display = "none";
      tip.textContent = "切换苏摩仅查看已有拆件记录（不会误覆盖已改部件）；首次请点击「一键按 .atlas 拆解部件」。";
      grid.innerHTML = `<div style="grid-column:1/-1;color:var(--text-muted);font-size:12.5px;padding:8px 0">当前苏摩尚未拆解部件。</div>`;
      return;
    }

    if (dirBtn) dirBtn.style.display = "inline-flex";
    const allParts = meta.parts || [];
    const shown = MASTER_PARTS_MOD_ONLY ? allParts.filter((p) => p.changed) : allParts;
    tip.innerHTML = `已加载 <b>${esc(meta.name || meta.somua_id)} (#${esc(meta.somua_id)})</b>：共 <b>${allParts.length}</b> 个部件（已修改 <b style="color:${meta.changed_count ? "#2dd4bf" : "inherit"}">${meta.changed_count || 0}</b> 个，涉及 <code>${esc((meta.textures || []).join(", "))}</code>）`;
    if (!shown.length) {
      grid.innerHTML = `<div style="grid-column:1/-1;color:var(--text-muted);font-size:12.5px;padding:8px 0">暂无已修改部件。可点部件卡「替换 PNG」或直接打开部件目录用 PS 编辑后点「刷新目录变更」。</div>`;
      return;
    }
    grid.innerHTML = shown
      .map((p) => {
        const imgUrl = `/api/sumo_master/part_img/${encodeURIComponent(meta.somua_id)}/${encodeURIComponent(p.filename)}?t=${MASTER_PARTS_BUST}`;
        const border = p.changed ? "border-color:#14b8a6;background:rgba(20,184,166,0.08)" : "";
        const badge = p.changed
          ? `<span class="tag tag-teal" style="font-size:10px;padding:1px 5px">已改</span>`
          : p.rotate
            ? `<span style="font-size:10px;color:var(--text-muted)">已转正 ${p.rotate}°</span>`
            : `<span style="font-size:10px;color:var(--text-muted)">原向</span>`;
        return `
          <div style="border:1px solid var(--border);border-radius:10px;padding:7px;display:flex;flex-direction:column;gap:5px;${border}">
            <div style="height:82px;border-radius:7px;background:repeating-conic-gradient(rgba(148,163,184,0.16) 0% 25%, transparent 0% 50%) 50% / 14px 14px;display:flex;align-items:center;justify-content:center;overflow:hidden">
              <img src="${imgUrl}" loading="lazy" style="max-width:100%;max-height:100%;object-fit:contain" alt="${esc(p.short_name || p.name)}" />
            </div>
            <div style="font-size:11.5px;font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(p.name)}">${esc(p.short_name || p.name)}</div>
            <div class="row" style="justify-content:space-between;font-size:10.5px;color:var(--text-sec)">
              <span>${p.w}×${p.h}</span>
              ${badge}
            </div>
            <button class="btn btn-sm" style="justify-content:center;padding:3px 6px;font-size:11px" onclick="sumoStudio.replaceMasterPart('${esc(p.filename)}')">替换 PNG</button>
          </div>`;
      })
      .join("");
  }

  async function splitMasterParts() {
    const { sid, meta } = _getSelectedMasterTexSomua();
    if (!sid || !meta) return toast("请先选择目标大作战苏摩", true);
    if (MASTER_PARTS_META && String(MASTER_PARTS_META.somua_id) === sid && (MASTER_PARTS_META.changed_count || 0) > 0) {
      if (!confirm(`检测到 ${meta.name}(#${sid}) 已有 ${MASTER_PARTS_META.changed_count} 个已修改部件，重新拆解将覆盖这些文件，确定继续吗？`)) {
        return;
      }
    }
    try {
      const res = await api("sumo_master_split_parts", { somua_id: sid });
      MASTER_PARTS_BUST++;
      _renderMasterPartsGrid(res.meta);
      toast(`已拆解 ${meta.name}(#${sid}) 共 ${(res.meta?.parts || []).length} 个直通 Alpha 转正部件！`);
    } catch (e) {
      toast(e.message, true);
    }
    if (typeof pollLogs === "function") pollLogs();
  }

  async function refreshMasterParts(silent = false) {
    const { sid } = _getSelectedMasterTexSomua();
    if (!sid) return;
    try {
      const res = await api("sumo_master_refresh_parts", { somua_id: sid });
      MASTER_PARTS_BUST++;
      _renderMasterPartsGrid(res.meta);
      if (!silent) {
        if (res.meta) toast(`已刷新：检测到 ${res.meta.changed_count || 0} 个已修改部件`);
        else toast("尚未拆解该苏摩部件", true);
      }
    } catch (e) {
      if (!silent) toast(e.message, true);
    }
  }

  function toggleMasterPartsModOnly() {
    MASTER_PARTS_MOD_ONLY = !MASTER_PARTS_MOD_ONLY;
    const btn = document.getElementById("btn-sumo-master-modonly");
    if (btn) btn.classList.toggle("active", MASTER_PARTS_MOD_ONLY);
    _renderMasterPartsGrid(MASTER_PARTS_META);
  }

  async function replaceMasterPart(filename) {
    const { sid } = _getSelectedMasterTexSomua();
    if (!sid) return;
    try {
      const res = await api("sumo_master_replace_part", { somua_id: sid, filename });
      if (res.cancelled) return;
      MASTER_PARTS_BUST++;
      _renderMasterPartsGrid(res.meta);
      toast(`已替换部件 ${filename}，可点「动画舞台试看已改贴图」预览效果！`);
    } catch (e) {
      toast(e.message, true);
    }
    if (typeof pollLogs === "function") pollLogs();
  }

  async function openMasterPartsDir() {
    if (!MASTER_PARTS_META?.parts_dir) return;
    try {
      await api("open_folder", { path: MASTER_PARTS_META.parts_dir });
    } catch (e) {
      toast(e.message, true);
    }
  }

  function _syncOverrideBar(sid, labelName) {
    const bar = document.getElementById("sumo-anim-override-bar");
    const lbl = document.getElementById("sumo-anim-override-lbl");
    if (!bar) return;
    if (sid) {
      bar.style.display = "flex";
      if (lbl) lbl.textContent = `🎨 正在试看工坊未写入贴图：${labelName || "#" + sid}`;
    } else {
      bar.style.display = "none";
    }
  }

  async function previewMasterPartsInAnim() {
    const { sid, meta } = _getSelectedMasterTexSomua();
    if (!sid || !meta) return toast("请先选择目标大作战苏摩", true);
    try {
      const res = await api("sumo_master_preview_parts", { somua_id: sid });
      const pages = res.pages || [];
      const animTab = document.querySelector('.sumo-subtab[data-sumosub="anim"]');
      if (animTab) animTab.click();
      await initSumoAnimTab();
      const modeSel = document.getElementById("sumo-anim-mode");
      if (modeSel && modeSel.value !== "master") {
        modeSel.value = "master";
      }
      const mSel = document.getElementById("sumo-anim-sel-master");
      if (mSel) {
        mSel.value = sid;
        syncSearchSelect(mSel);
      }
      const stage = getStage("anim", "sumo-anim-canvas");
      stage.overrideSid = sid;
      stage.overridePages = new Set(pages);
      stage.forceReloadPages(pages);
      _syncOverrideBar(sid, meta.name);
      await loadSelectedAnimSumo();
      toast(`已载入 ${meta.name}(#${sid}) 工坊试看贴图（共改 ${(res.changed_parts || []).length} 个部件），可切换动作/表情检查！`);
    } catch (e) {
      toast(e.message, true);
    }
    if (typeof pollLogs === "function") pollLogs();
  }

  async function clearMasterPartsPreview() {
    const stage = getStage("anim", "sumo-anim-canvas");
    const prevPages = Array.from(stage.overridePages || []);
    stage.overrideSid = "";
    stage.overridePages = new Set();
    if (prevPages.length) stage.forceReloadPages(prevPages);
    _syncOverrideBar("", "");
    await loadSelectedAnimSumo();
    toast("已切回游戏实时贴图");
  }

  async function applyMasterPartsToGame() {
    const { sid, meta } = _getSelectedMasterTexSomua();
    if (!sid || !meta) return toast("请先选择目标大作战苏摩", true);
    const premultiply_alpha = !!document.getElementById("sumo-master-chk-pma")?.checked;
    try {
      const res = await api("sumo_master_apply_parts", {
        somua_id: sid,
        display_name: meta.name,
        premultiply_alpha,
      });
      invalidateMasterCache();
      const stage = STAGES["anim"];
      if (stage && stage.overrideSid === sid) {
        stage.overrideSid = "";
        stage.overridePages = new Set();
        _syncOverrideBar("", "");
      }
      if (typeof MODE_IMG_BUST !== "undefined") MODE_IMG_BUST++;
      if (typeof renderState === "function") renderState(res.state);
      const chg = (res.result?.changed_parts || []).length;
      toast(`已将 ${meta.name}(#${sid}) 重拼并写入大作战总骨架（含 ${chg} 个已改部件），重启游戏生效！`);
    } catch (e) {
      toast(e.message, true);
    }
    if (typeof pollLogs === "function") pollLogs();
  }

  // Expose public API for inline onclick handlers
  window.sumoStudio = {
    invalidateMasterCache,
    initSumoCustomMasterUI,
    onMasterTexSomuaChange,
    browseMasterTexFile,
    exportMasterTex,
    openMasterExportDir,
    applyMasterTex,
    splitMasterParts,
    refreshMasterParts,
    toggleMasterPartsModOnly,
    replaceMasterPart,
    openMasterPartsDir,
    previewMasterPartsInAnim,
    clearMasterPartsPreview,
    applyMasterPartsToGame,
    loadActiveDiyIntoWorkshop,
    initSumoAnimTab,
    onAnimSourceModeChange,
    loadSelectedAnimSumo,
    pickMasterAction,
    pickMasterExpr,
    pickTuanziAnim,
    updateStageControls,
    toggleStagePlay,
    fillRandomBubble,
    syncBubbleOverlay,
    exportStageGif,
    exportStagePng,
    openGifDir,
    initSumoDiyTab,
    loadBaseIntoDiy,
    breedFromParents,
    randomizeAllParts,
    refreshDiyPreview,
    saveCurrentDiyPreset,
    loadPreset,
    deletePreset,
    copyPresetJson,
    importPresetJson,
    applyDiyToGame,
    initSumoDialoguesTab,
    switchDialogueSub,
    renderDialogueTable,
    editStoryText,
    openActionEditor,
    closeActionEditor,
    addEditParam,
    removeEditParam,
    commitActionEditor,
    deleteActionRow,
    saveDialoguesToGame,
    restoreDialoguesOfficial,
  };
})();
