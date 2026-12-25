// =========================================================================
// SeerSkin Studio — LittleHero Full-Spec Studio (小小精灵工坊)
// 1. Dossier & UI 4-Slot Editor
// 2. 60FPS Spine 4.0 Action Preview & Transparent HD GIF/PNG Sticker Exporter
// 3. Atlas Part Splitter & Live Texture Override Preview
// 4. CV Voice Studio (WAV export / PCM16 FSB5 inject / Subtitle edit) & Video Cinema
// 5. Full-Spec DIY Assembler (Model × VFX Shell × Anim Clone × Video × CV) + Presets
// =========================================================================

(function () {
  "use strict";

  let DOSSIER = null; // { players, videos, roles, cv_sources, shell_presets, sfx_diduo }
  let CUR_SUB = "dossier";
  let DOSSIER_SEL_ID = "";
  let ANIM_POOL = "player"; // "player" | "role"
  let ANIM_SEL_KEY = ""; // player res (or "lingshenSPcelebrate") or role id
  let ANIM_SEL_LABEL = "";
  let PARTS_RES_KEY = "";
  let PARTS_META = null;
  let PARTS_FILTER_MOD = false;
  let PARTS_PREVIEW_ON = false;
  let PARTS_BUST = 1;
  let MEDIA_CV_FILTER = "4"; // "4" | "13" | "20" | "sfx_4"
  let MEDIA_CV_EDITED = new Map(); // `${player_id}::${id}` -> text
  let DIY_PRESETS = [];
  let DIY_CUSTOM_VIDEO_PATH = "";
  let DIY_ANIM_TARGETS = ["spact_1", "spact_2", "spact_3", "attack_sp", "enter", "upgrade"];
  let LAST_GIF_DIR = "";
  let MEDIA_BUST = 1;

  const STAGES = {};

  const ANIM_CN = {
    stay: "待机",
    idle: "待机",
    walk: "原地跑步",
    run: "奔跑",
    attack: "攻击",
    attack_sp: "淘汰大招",
    injured: "受击",
    defeated: "淘汰/倒地",
    enter: "入场",
    win: "胜利",
    upgrade: "升级",
    spact_1: "特殊动作1",
    spact_2: "特殊动作2",
    spact_3: "特殊动作3",
    action: "动作",
    celebrate: "庆祝",
  };

  function _animBadge(name) {
    const k = String(name || "").toLowerCase();
    return ANIM_CN[k] ? `${name}（${ANIM_CN[k]}）` : name;
  }

  function _hasActiveExtra(entryId) {
    const st = typeof STATE !== "undefined" ? STATE : window.STATE;
    return Boolean(st && Array.isArray(st.extra_swaps) && st.extra_swaps.some((e) => e.id === entryId));
  }

  function isLoaded() {
    return Boolean(DOSSIER);
  }

  async function syncAfterStateChange(forceReloadDossier = true) {
    _pauseAllMedia();
    MEDIA_BUST++;
    PARTS_BUST++;
    if (DOSSIER && forceReloadDossier) {
      await ensureLoaded(true);
    }
  }

  async function restoreEntry(entryId, label) {
    try {
      _pauseAllMedia();
      const res = await api("extra_restore_one", { entry_id: entryId });
      MEDIA_BUST++;
      if (window.renderState) renderState(res.state);
      await ensureLoaded(true);
      toast(`已还原原版${label || ""}`);
    } catch (e) { toast(e.message, true); }
    pollLogs();
  }

  function _pauseAllMedia() {
    document.querySelectorAll("#page-littlehero video, #page-littlehero audio").forEach((el) => {
      try { el.pause(); } catch (_) {}
    });
  }

  // -----------------------------------------------------------------------
  // Reusable Spine 4.0 WebGL Stage (PMA + transparent preserveDrawingBuffer)
  // -----------------------------------------------------------------------
  class LhSpineStage {
    constructor(canvasId) {
      this.canvasId = canvasId;
      this.canvas = null;
      this.gl = null;
      this.shader = null;
      this.batcher = null;
      this.mvp = null;
      this.renderer = null;
      this.atlas = null;
      this.skeletonData = null;
      this.skeleton = null;
      this.state = null;
      this.loadedPages = new Set();
      this.placeholderTex = null;
      this.playing = true;
      this.speed = 1.0;
      this.zoom = 1.0;
      this.offsetY = 0;
      this.curAnim = "";
      this.curKind = "";
      this.curKey = "";
      this.curOverride = false;
      this.boundsCenter = { x: 0, y: 80, w: 220, h: 220 };
      this.rafId = 0;
      this.lastTime = 0;
      this.loadSeq = 0;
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
    }

    async loadCharacter(kind, key, { preferredAnim = "", useOverride = false } = {}) {
      if (!this.initGL()) return [];
      const seq = ++this.loadSeq;
      const asset = await api("lh_spine_asset", {
        kind,
        key,
        use_parts_override: Boolean(useOverride),
      });
      if (seq !== this.loadSeq) return [];

      this._disposeCurrentAtlas();
      this.curKind = kind;
      this.curKey = key;
      this.curOverride = Boolean(useOverride);

      const rawStr = atob(asset.skel_b64);
      const bytes = new Uint8Array(rawStr.length);
      for (let i = 0; i < rawStr.length; i++) bytes[i] = rawStr.charCodeAt(i);

      const atlas = new spine.TextureAtlas(asset.atlas_text);
      for (const reg of atlas.regions) {
        if (reg.degrees === 270 && reg.page && reg.page.width > 0 && reg.page.height > 0) {
          reg.u2 = (reg.x + reg.height) / reg.page.width;
          reg.v2 = (reg.y + reg.width) / reg.page.height;
        }
      }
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
      let pick = "";
      if (preferredAnim && animNames.includes(preferredAnim)) pick = preferredAnim;
      else if (animNames.includes("stay")) pick = "stay";
      else if (animNames.includes("idle")) pick = "idle";
      else if (animNames.includes("walk")) pick = "walk";
      else pick = animNames[0] || "";
      this.curAnim = pick;
      if (pick) {
        this.state.setAnimation(0, pick, true);
        this.state.apply(this.skeleton);
      }
      this.skeleton.updateWorldTransform();

      const ovFlag = useOverride ? "1" : "0";
      const bust = `${asset.fhash || 1}_${PARTS_BUST}_${Date.now()}`;
      const pages = asset.pages || atlas.pages.map((p) => p.name);
      await Promise.all(
        pages.map(
          (pn) =>
            new Promise((resolve) => {
              const img = new Image();
              img.crossOrigin = "anonymous";
              img.onload = () => {
                if (seq !== this.loadSeq) { resolve(); return; }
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
                  console.warn("LH GLTexture error", pn, e);
                }
                resolve();
              };
              img.onerror = () => resolve();
              img.src = `/api/lh/spine_tex/${encodeURIComponent(kind)}/${encodeURIComponent(key)}/${encodeURIComponent(pn)}?override=${ovFlag}&v=${bust}`;
            })
        )
      );
      if (seq !== this.loadSeq) return animNames;
      this.recomputeBounds();
      this.renderOnce();
      return animNames;
    }

    setAnim(animName) {
      if (!this.state || !this.skeletonData) return;
      if (!this.skeletonData.findAnimation(animName)) return;
      this.curAnim = animName;
      this.state.setAnimation(0, animName, true);
      this.state.apply(this.skeleton);
      this.skeleton.updateWorldTransform();
      this.recomputeBounds();
      this.renderOnce();
    }

    recomputeBounds() {
      if (!this.skeleton) return;
      const tmp = new Float32Array(2048);
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      for (const slot of this.skeleton.drawOrder) {
        if (!slot.bone.active || slot.color.a <= 0.01) continue;
        const att = slot.getAttachment();
        if (!att) continue;
        if (att instanceof spine.RegionAttachment) {
          att.computeWorldVertices(slot.bone, tmp, 0, 2);
          for (let i = 0; i < 8; i += 2) {
            const x = tmp[i], y = tmp[i + 1];
            if (x < minX) minX = x; if (x > maxX) maxX = x;
            if (y < minY) minY = y; if (y > maxY) maxY = y;
          }
        } else if (att instanceof spine.MeshAttachment) {
          const need = att.worldVerticesLength;
          const buf = need > tmp.length ? new Float32Array(need) : tmp;
          att.computeWorldVertices(slot, 0, need, buf, 0, 2);
          for (let i = 0; i < need; i += 2) {
            const x = buf[i], y = buf[i + 1];
            if (x < minX) minX = x; if (x > maxX) maxX = x;
            if (y < minY) minY = y; if (y > maxY) maxY = y;
          }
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
      if (!this.skeletonData || !this.curAnim) return 1.0;
      const anim = this.skeletonData.findAnimation(this.curAnim);
      const dur = anim ? anim.duration : 1.0;
      return dur > 0.08 ? dur : 1.0;
    }

    renderOnce() {
      if (!this.gl || !this.skeleton) return;
      const gl = this.gl;
      const cw = this.canvas.width;
      const ch = this.canvas.height;
      gl.viewport(0, 0, cw, ch);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT);

      const b = this.boundsCenter;
      const pad = 1.25;
      const viewSize = (Math.max(b.w, b.h) * pad) / Math.max(0.35, this.zoom);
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

    captureHiResFrame(renderDim = 680) {
      const prevW = this.canvas.width, prevH = this.canvas.height, prevZ = this.zoom;
      try {
        this.canvas.width = renderDim;
        this.canvas.height = renderDim;
        this.zoom = 0.88;
        this.renderOnce();
        return this.canvas.toDataURL("image/png");
      } finally {
        this.canvas.width = prevW;
        this.canvas.height = prevH;
        this.zoom = prevZ;
        this.renderOnce();
      }
    }

    async captureLoopFrames({ fps = 20, renderDim = 640 }) {
      if (!this.skeleton || !this.state || !this.curAnim) throw new Error("请先选择角色并加载动画");
      const wasPlaying = this.playing;
      const prevW = this.canvas.width, prevH = this.canvas.height, prevZ = this.zoom;
      this.playing = false;
      try {
        this.canvas.width = renderDim;
        this.canvas.height = renderDim;
        this.zoom = 0.88;

        const dur = this.getCurrentAnimDuration();
        const totalFrames = Math.max(6, Math.min(72, Math.round(dur * fps)));
        const dt = dur / totalFrames;
        this.state.setAnimation(0, this.curAnim, true);

        const frames = [];
        for (let i = 0; i < totalFrames; i++) {
          this.state.update(i === 0 ? 0.0001 : dt);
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
        this.zoom = prevZ;
        this.playing = wasPlaying;
        this.renderOnce();
      }
    }
  }

  function _getStage(key, canvasId) {
    if (!STAGES[key]) STAGES[key] = new LhSpineStage(canvasId);
    return STAGES[key];
  }

  // -----------------------------------------------------------------------
  // Bootstrap & Subtab Switching
  // -----------------------------------------------------------------------
  async function ensureLoaded(force = false) {
    if (DOSSIER && !force) return;
    try {
      const tip = document.getElementById("lh-top-stats");
      if (tip) tip.textContent = "正在扫描小小精灵档案...";
      DOSSIER = await api("lh_dossier");
      const pCount = (DOSSIER.players || []).length;
      const vCount = (DOSSIER.videos || []).length;
      const rCount = (DOSSIER.roles || []).length;
      if (tip) tip.textContent = `${pCount} 位小小精灵 · ${vCount} 支大招视频 · ${rCount} 款群星牌赛尔动态 Spine`;
      const pill = document.getElementById("pill-lh");
      if (pill) pill.textContent = String(pCount);

      if (!DOSSIER_SEL_ID && pCount) DOSSIER_SEL_ID = DOSSIER.players[0].id;
      renderDossierList();
      renderDossierDetail();
      _populatePartsSelect();
      _populateDiySelects();
      renderMediaCinema();
      renderMediaCvList();
      await loadDiyPresets();

      if (CUR_SUB === "anim") await initAnimTab();
      else if (CUR_SUB === "diy") await refreshDiyPreview();
    } catch (e) {
      toast("加载小小精灵工坊失败：" + e.message, true);
    }
  }

  function switchSub(sub) {
    _pauseAllMedia();
    CUR_SUB = sub;
    document.querySelectorAll(".lh-subtab").forEach((b) => b.classList.toggle("active", b.dataset.lhsub === sub));
    document.querySelectorAll(".lh-subpanel").forEach((p) => p.classList.toggle("active", p.id === "lh-sub-" + sub));
    if (!DOSSIER) { ensureLoaded(); return; }
    if (sub === "anim") initAnimTab();
    else if (sub === "parts") {
      if (!PARTS_RES_KEY && DOSSIER_SEL_ID) {
        const p = DOSSIER.players.find((x) => x.id === DOSSIER_SEL_ID);
        if (p) PARTS_RES_KEY = p.res;
      }
      _populatePartsSelect();
      if (PARTS_RES_KEY) refreshParts(true);
    } else if (sub === "media") {
      renderMediaCinema();
      renderMediaCvList();
    } else if (sub === "diy") {
      _populateDiySelects();
      refreshDiyPreview();
    }
  }

  // -----------------------------------------------------------------------
  // Subtab 1: Dossier & UI 4-Slot Editor
  // -----------------------------------------------------------------------
  function renderDossierList() {
    const el = document.getElementById("lh-dossier-list");
    if (!el || !DOSSIER) return;
    const q = (document.getElementById("lh-dossier-search")?.value || "").trim().toLowerCase();
    const list = (DOSSIER.players || []).filter(
      (p) => !q || p.name.toLowerCase().includes(q) || p.res.toLowerCase().includes(q) || String(p.id).includes(q)
    );
    el.innerHTML = list
      .map((p) => {
        const active = String(p.id) === String(DOSSIER_SEL_ID);
        const badges = [];
        if (p.video_clip_name) badges.push("🎬");
        if (p.cv_count > 0) badges.push("🎙️");
        if (p.has_celebrate_spine) badges.push("🎉");
        return `
          <div class="list-item" style="cursor:pointer;padding:9px 10px;border-color:${active ? "var(--accent)" : "var(--border)"};background:${active ? "rgba(99,102,241,0.12)" : "var(--bg)"}" onclick="lhStudio.selectDossierPlayer('${esc(p.id)}')">
            <div class="row" style="gap:9px;min-width:0">
              <div class="pet-mini-ava" style="width:40px;height:40px"><img src="/api/mode_img/ac_player_head/${encodeURIComponent(p.id)}?v=${MEDIA_BUST}" loading="lazy" onerror="this.style.display='none'" /></div>
              <div style="min-width:0">
                <div style="font-weight:700;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(p.name)} <span style="font-size:11px;color:var(--text-muted)">#${esc(p.id)}</span></div>
                <div style="font-size:11.5px;color:var(--text-sec)">${esc(p.rarity)} · ${(p.animations || []).length} 动作 ${badges.join("")}</div>
              </div>
            </div>
          </div>`;
      })
      .join("");
  }

  function selectDossierPlayer(id) {
    DOSSIER_SEL_ID = String(id);
    renderDossierList();
    renderDossierDetail();
  }

  function renderDossierDetail() {
    const el = document.getElementById("lh-dossier-detail");
    if (!el || !DOSSIER) return;
    const p = (DOSSIER.players || []).find((x) => String(x.id) === String(DOSSIER_SEL_ID));
    if (!p) {
      el.innerHTML = `<div style="color:var(--text-muted)">请在左侧选择一位小小精灵</div>`;
      return;
    }
    const uiMapKind = {
      miniPet: "ac_player_art",
      miniPet_Bg: "ac_player_bg",
      minPet_item: "ac_player_item",
      minpet_collection: "ac_player_head",
    };
    const uiHtml = (p.ui_textures || [])
      .map((t) => {
        const eid = `ac_player_ui:${p.id}:${t.slot}`;
        const isMod = _hasActiveExtra(eid);
        return `
      <div style="background:var(--bg);border:1px solid ${isMod ? "var(--accent)" : "var(--border)"};border-radius:10px;padding:10px;display:flex;flex-direction:column;gap:7px">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px">
          <div style="font-weight:700;font-size:12.5px">${esc(t.label)} ${isMod ? '<span class="tag tag-skin">已替换</span>' : ""}</div>
          <span class="tag tag-ok">${t.width}×${t.height}</span>
        </div>
        <div style="height:112px;border-radius:8px;overflow:hidden;background:repeating-conic-gradient(#1f2937 0% 25%, #111827 0% 50%) 50% / 14px 14px;display:flex;align-items:center;justify-content:center">
          <img src="/api/mode_img/${uiMapKind[t.slot] || "ac_player_head"}/${encodeURIComponent(p.id)}?live=1&v=${MEDIA_BUST}" style="max-width:100%;max-height:100%;object-fit:contain" onerror="this.style.opacity='0.25'" />
        </div>
        <div style="font-size:11px;color:var(--text-muted)"><code>${esc(t.tex_name)}</code> · 自适应 ${esc(t.fit_mode)}</div>
        <div class="row" style="gap:5px">
          <button class="btn btn-sm" style="flex:1;justify-content:center" onclick="lhStudio.replaceUiSlot('${esc(p.id)}','${esc(t.slot)}','${esc(p.name)}')">🖼️ 替换此槽位</button>
          ${isMod ? `<button class="btn btn-sm btn-danger" onclick="lhStudio.restoreEntry('${esc(eid)}','UI 图')">↩️ 还原</button>` : ""}
        </div>
      </div>`;
      })
      .join("");

    const animChips = (p.animations || [])
      .map(
        (a) =>
          `<button class="btn btn-sm" style="padding:3px 9px;font-size:11.5px" onclick="lhStudio.jumpAnim('${esc(p.res)}','${esc(a)}')">${esc(_animBadge(a))}</button>`
      )
      .join("");

    const fxChips = (p.effect_prefabs || []).length
      ? (p.effect_prefabs || []).map((f) => `<span class="tag tag-teal">${esc(f)}</span>`).join(" ")
      : `<span style="color:var(--text-muted);font-size:12px">无独立特效包（可在顶配 DIY 中挂载任意传说/史诗特效壳）</span>`;

    el.innerHTML = `
      <div class="row" style="justify-content:space-between;flex-wrap:wrap;gap:10px;margin-bottom:12px">
        <div class="row" style="gap:12px">
          <div class="avatar-box" style="width:62px;height:62px;border-radius:14px">
            <img src="/api/mode_img/ac_player_head/${encodeURIComponent(p.id)}?live=1&v=${MEDIA_BUST}" onerror="this.style.display='none'" />
          </div>
          <div>
            <div style="font-size:19px;font-weight:800">${esc(p.name)} <span style="font-size:13px;color:var(--text-muted)">#${esc(p.id)} · ${esc(p.res)}</span></div>
            <div style="font-size:12.5px;color:var(--text-sec);margin-top:3px">
              品质：<span class="tag tag-skin">${esc(p.rarity)}</span>
              · 偏移：<code>${esc(p.offset || "0,0")}</code>
              · 语音：${p.cv_count > 0 ? `<span class="tag tag-ok">${p.cv_count} 条</span>` : `<span class="tag">无</span>`}
              · 大招视频：${p.video_clip_name ? `<span class="tag tag-skin">${esc(p.video_clip_name)}</span>` : `<span class="tag">无</span>`}
            </div>
          </div>
        </div>
        <div class="row" style="gap:6px;flex-wrap:wrap">
          <button class="btn btn-sm" onclick="lhStudio.exportUiAll('${esc(p.id)}')">📤 导出 UI 4 原图</button>
          <button class="btn btn-sm btn-teal" onclick="lhStudio.jumpAnim('${esc(p.res)}','')">🎬 去录 GIF</button>
          <button class="btn btn-sm" onclick="lhStudio.jumpParts('${esc(p.res)}')">🎨 去拆图魔改</button>
          <button class="btn btn-sm btn-primary" onclick="lhStudio.jumpDiy('${esc(p.id)}')">🧩 送入顶配 DIY</button>
        </div>
      </div>

      <div style="font-weight:700;font-size:13px;margin:10px 0 8px">① 4 张 UI 贴图槽位（<code>art_autocard_minipet</code> · 支持单图直替）</div>
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(175px,1fr));gap:10px;margin-bottom:14px">${uiHtml}</div>

      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px">
        <div style="background:var(--bg);border:1px solid var(--border);border-radius:10px;padding:11px">
          <div style="font-weight:700;font-size:12.5px;margin-bottom:6px">② Spine 4.0 骨骼动作（点任意动作直接跳转预览）</div>
          <div style="font-size:11.5px;color:var(--text-muted);margin-bottom:6px">资源包：<code>${esc(p.spine_bundle_share)}</code></div>
          <div style="display:flex;flex-wrap:wrap;gap:5px">${animChips || '<span style="color:var(--text-muted)">未缓存</span>'}</div>
          ${p.has_celebrate_spine ? `<div style="margin-top:8px"><button class="btn btn-sm btn-teal" onclick="lhStudio.jumpAnim('lingshenSPcelebrate','')">🎉 预览胜利演出 Skeleton（lingshenSPcelebrate）</button></div>` : ""}
        </div>
        <div style="background:var(--bg);border:1px solid var(--border);border-radius:10px;padding:11px">
          <div style="font-weight:700;font-size:12.5px;margin-bottom:6px">③ 特效母板 / ④ 大招视频 / ⑤ 语音 / ⑥ 配置参数</div>
          <div style="font-size:12px;color:var(--text-sec);line-height:1.7">
            <div>特殊动作配置：<code>${esc(p.acts || "无")}</code></div>
            <div>普攻 / 淘汰动作：<code>${esc(p.atk || "attack")}</code> / <code>${esc(p.atk_sp || "无")}</code></div>
            <div>独立配音包：<code>${esc(p.cv_bundle || "无（可 DIY 克隆）")}</code></div>
            <div>音效包：<code>${esc(p.sfx_bundle || "无")}</code>${p.sfx_count ? ` (${p.sfx_count} 条)` : ""}</div>
            <div>专属特效 Prefab：</div>
            <div style="display:flex;flex-wrap:wrap;gap:4px;margin-top:4px">${fxChips}</div>
          </div>
        </div>
      </div>`;
  }

  async function replaceUiSlot(playerId, slot, name) {
    try {
      const picked = window.StudioUpload
        ? await window.StudioUpload.pickAndEditImage({
            title: `🖼️ 替换小小精灵 UI 槽位 (${name || slot})`,
            defaultFit: "contain",
          })
        : await api("browse_file", { kind: "png" });
      if (!picked || picked.cancelled || !picked.path) return;
      const res = await api("lh_ui_custom", {
        player_id: String(playerId),
        slot,
        image_path: picked.path,
        display_name: name || "",
      });
      MEDIA_BUST++;
      if (window.renderState) renderState(res.state);
      await ensureLoaded(true);
      toast(`已替换 UI 槽位 ${slot}，重启游戏生效！`);
    } catch (e) { toast(e.message, true); }
    pollLogs();
  }

  async function exportUiAll(playerId) {
    try {
      const res = await api("lh_ui_export", { player_id: String(playerId) });
      toast(`已导出 ${res.files.length} 张 UI 原图`);
      if (res.out_dir) api("open_folder", { path: res.out_dir }).catch(() => {});
    } catch (e) { toast(e.message, true); }
    pollLogs();
  }

  // -----------------------------------------------------------------------
  // Subtab 2: 60FPS Spine 4.0 Preview & Transparent GIF/PNG Sticker Exporter
  // -----------------------------------------------------------------------
  async function initAnimTab() {
    if (!DOSSIER) return;
    _renderAnimCharSelect();
    if (!ANIM_SEL_KEY) {
      const xhh = (DOSSIER.players || []).find((x) => x.res === "xiaohuohou") || DOSSIER.players[0];
      if (xhh) {
        ANIM_POOL = "player";
        ANIM_SEL_KEY = xhh.res;
        ANIM_SEL_LABEL = xhh.name;
      }
    }
    await selectAnimChar(ANIM_SEL_KEY, "");
  }

  function setAnimPool(pool) {
    ANIM_POOL = pool === "role" ? "role" : "player";
    document.querySelectorAll(".lh-pool-btn").forEach((b) => b.classList.toggle("active", b.dataset.pool === ANIM_POOL));
    _renderAnimCharSelect();
    if (ANIM_POOL === "player" && DOSSIER?.players?.length) {
      const xhh = DOSSIER.players.find((x) => x.res === "xiaohuohou") || DOSSIER.players[0];
      selectAnimChar(xhh.res, "");
    } else if (ANIM_POOL === "role" && DOSSIER?.roles?.length) {
      const first = DOSSIER.roles.find((r) => r.spine_cached) || DOSSIER.roles[0];
      selectAnimChar(first.id, "");
    }
  }

  function _renderAnimCharSelect() {
    const sel = document.getElementById("lh-anim-char-select");
    if (!sel || !DOSSIER) return;
    const q = (document.getElementById("lh-anim-char-search")?.value || "").trim().toLowerCase();
    let html = "";
    if (ANIM_POOL === "player") {
      const items = (DOSSIER.players || []).filter(
        (p) => !q || p.name.toLowerCase().includes(q) || p.res.toLowerCase().includes(q) || String(p.id).includes(q)
      );
      html = items
        .map((p) => `<option value="${esc(p.res)}">${esc(p.name)} (#${esc(p.id)} · ${esc(p.res)})</option>`)
        .join("");
      if (!q || "lingshenspcelebrate".includes(q) || "灵神".includes(q) || "胜利".includes(q)) {
        html += `<option value="lingshenSPcelebrate">🎉 圣光灵神SP · 胜利演出 (lingshenSPcelebrate)</option>`;
      }
    } else {
      const items = (DOSSIER.roles || []).filter(
        (r) => r.spine_cached && (!q || r.name.toLowerCase().includes(q) || String(r.id).includes(q))
      );
      html = items
        .map((r) => `<option value="${esc(r.id)}">${esc(r.name)} (#${esc(r.id)} · ${esc(r.skill_name || "")})</option>`)
        .join("");
    }
    sel.innerHTML = html;
    if (ANIM_SEL_KEY) sel.value = ANIM_SEL_KEY;
  }

  async function selectAnimChar(key, preferredAnim) {
    if (!key) return;
    ANIM_SEL_KEY = String(key);
    if (ANIM_POOL === "player") {
      if (key === "lingshenSPcelebrate") ANIM_SEL_LABEL = "圣光灵神SP_胜利演出";
      else {
        const p = (DOSSIER?.players || []).find((x) => x.res === key);
        ANIM_SEL_LABEL = p ? p.name : key;
      }
    } else {
      const r = (DOSSIER?.roles || []).find((x) => String(x.id) === String(key));
      ANIM_SEL_LABEL = r ? r.name : `role_${key}`;
    }
    const sel = document.getElementById("lh-anim-char-select");
    if (sel && sel.value !== ANIM_SEL_KEY) sel.value = ANIM_SEL_KEY;

    const status = document.getElementById("lh-anim-status");
    if (status) status.textContent = `正在加载 ${ANIM_SEL_LABEL} 的 Spine 4.0 模型...`;
    try {
      const stg = _getStage("anim", "lh-anim-canvas");
      const kind = ANIM_POOL === "player" ? "player" : "role";
      const anims = await stg.loadCharacter(kind, ANIM_SEL_KEY, { preferredAnim });
      const btnBox = document.getElementById("lh-anim-buttons");
      if (btnBox) {
        btnBox.innerHTML = anims
          .map((a) => {
            const hi = a === "walk" ? "border-color:#14b8a6;" : "";
            return `<button class="btn btn-sm lh-act-btn ${a === stg.curAnim ? "btn-primary" : ""}" style="${hi}" data-act="${esc(a)}" onclick="lhStudio.playAnim('${esc(a)}')">${esc(_animBadge(a))}</button>`;
          })
          .join("");
      }
      if (status) status.textContent = `实时 60FPS · ${ANIM_SEL_LABEL} · 当前动作：${stg.curAnim} (${stg.getCurrentAnimDuration().toFixed(2)}s)`;
    } catch (e) {
      if (status) status.textContent = "加载失败：" + e.message;
      toast(e.message, true);
    }
  }

  function playAnim(animName) {
    const stg = _getStage("anim", "lh-anim-canvas");
    stg.setAnim(animName);
    document.querySelectorAll(".lh-act-btn").forEach((b) => b.classList.toggle("btn-primary", b.dataset.act === animName));
    const status = document.getElementById("lh-anim-status");
    if (status) status.textContent = `实时 60FPS · ${ANIM_SEL_LABEL} · 当前动作：${animName} (${stg.getCurrentAnimDuration().toFixed(2)}s)`;
  }

  function setStageBg(cls) {
    const wrap = document.getElementById("lh-anim-stage-wrap");
    if (wrap) wrap.className = "sumo-stage-wrap " + (cls || "bg-checker");
  }

  function togglePlay() {
    const stg = _getStage("anim", "lh-anim-canvas");
    stg.playing = !stg.playing;
    const btn = document.getElementById("btn-lh-play");
    if (btn) btn.textContent = stg.playing ? "⏸ 暂停" : "▶ 播放";
  }

  function setZoom(val) {
    const stg = _getStage("anim", "lh-anim-canvas");
    stg.zoom = parseFloat(val) || 1.0;
    stg.renderOnce();
  }

  function setSpeed(val) {
    const stg = _getStage("anim", "lh-anim-canvas");
    stg.speed = parseFloat(val) || 1.0;
  }

  function updateBubblePreview() {
    const txt = (document.getElementById("lh-gif-bubble")?.value || "").trim();
    const style = document.getElementById("lh-gif-style")?.value || "cute";
    const el = document.getElementById("lh-bubble-preview");
    if (!el) return;
    if (!txt) { el.style.display = "none"; return; }
    el.textContent = txt;
    el.className = "sumo-bubble-preview style-" + style;
    el.style.display = "block";
  }

  function randomQuote() {
    if (!DOSSIER) return;
    const pool = [];
    for (const p of DOSSIER.players || []) {
      for (const r of p.cv_rows || []) {
        if (r.text && r.text.trim()) pool.push(r.text.trim());
      }
    }
    if (!pool.length) return toast("当前未读取到小小精灵语音台词", true);
    const pick = pool[Math.floor(Math.random() * pool.length)];
    const inp = document.getElementById("lh-gif-bubble");
    if (inp) inp.value = pick;
    updateBubblePreview();
  }

  async function exportGif() {
    const btn = document.getElementById("btn-lh-export-gif");
    const stg = _getStage("anim", "lh-anim-canvas");
    if (btn) { btn.disabled = true; btn.textContent = "⏳ 逐帧采集中..."; }
    try {
      const fps = parseInt(document.getElementById("lh-gif-fps")?.value || "20", 10) || 20;
      const targetSize = parseInt(document.getElementById("lh-gif-size")?.value || "480", 10) || 480;
      const bubbleText = (document.getElementById("lh-gif-bubble")?.value || "").trim();
      const bubbleStyle = document.getElementById("lh-gif-style")?.value || "cute";
      const frames = await stg.captureLoopFrames({ fps, renderDim: 640 });
      if (btn) btn.textContent = "⏳ 合成透明高清 GIF...";
      const res = await api("lh_export_gif", {
        frames,
        fps,
        target_size: targetSize,
        auto_crop: true,
        bubble_text: bubbleText,
        bubble_style: bubbleStyle,
        prefix: `${ANIM_SEL_LABEL}_${stg.curAnim}`,
      });
      LAST_GIF_DIR = res.out_dir || "";
      toast(`🎉 已导出 ${res.filename}（${res.width}×${res.height}，${Math.round(res.size_bytes / 1024)} KB）`);
      const tip = document.getElementById("lh-gif-result");
      if (tip) {
        tip.innerHTML = `✅ 已保存：<code>${esc(res.filename)}</code> (${res.width}×${res.height} · ${res.frames} 帧 · ${Math.round(res.size_bytes / 1024)} KB) <button class="btn btn-sm" style="margin-left:8px" onclick="lhStudio.openGifDir()">📂 打开文件夹</button>`;
      }
    } catch (e) {
      toast("导出 GIF 失败：" + e.message, true);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "🎬 导出透明高清 GIF（QQ 表情包）"; }
      pollLogs();
    }
  }

  async function exportPng() {
    const stg = _getStage("anim", "lh-anim-canvas");
    try {
      const bubbleText = (document.getElementById("lh-gif-bubble")?.value || "").trim();
      const bubbleStyle = document.getElementById("lh-gif-style")?.value || "cute";
      const frame = stg.captureHiResFrame(720);
      const res = await api("lh_export_png", {
        frame,
        target_size: 600,
        auto_crop: true,
        bubble_text: bubbleText,
        bubble_style: bubbleStyle,
        prefix: `${ANIM_SEL_LABEL}_${stg.curAnim}`,
      });
      LAST_GIF_DIR = res.out_dir || "";
      toast(`📸 已导出透明 PNG：${res.filename}`);
    } catch (e) { toast(e.message, true); }
    pollLogs();
  }

  function openGifDir() {
    if (LAST_GIF_DIR) api("open_folder", { path: LAST_GIF_DIR }).catch((e) => toast(e.message, true));
  }

  function jumpAnim(resKey, animName) {
    ANIM_POOL = "player";
    ANIM_SEL_KEY = resKey;
    switchSub("anim");
    setTimeout(() => selectAnimChar(resKey, animName || ""), 60);
  }

  // -----------------------------------------------------------------------
  // Subtab 3: Atlas Part Splitter & Live Override Preview
  // -----------------------------------------------------------------------
  function _populatePartsSelect() {
    const sel = document.getElementById("lh-parts-res-select");
    if (!sel || !DOSSIER) return;
    sel.innerHTML = (DOSSIER.players || [])
      .map((p) => `<option value="${esc(p.res)}">${esc(p.name)} (#${esc(p.id)} · ${esc(p.res)})</option>`)
      .join("");
    if (PARTS_RES_KEY) sel.value = PARTS_RES_KEY;
    else if (DOSSIER.players?.length) {
      PARTS_RES_KEY = DOSSIER.players[0].res;
      sel.value = PARTS_RES_KEY;
    }
  }

  function onPartsCharChange() {
    const sel = document.getElementById("lh-parts-res-select");
    PARTS_RES_KEY = sel ? sel.value : "";
    PARTS_PREVIEW_ON = false;
    refreshParts(true);
  }

  async function splitParts() {
    if (!PARTS_RES_KEY) return toast("请先选择一位小小精灵", true);
    try {
      toast(`正在按 .atlas 拆解 ${PARTS_RES_KEY} 的部件...`);
      const res = await api("lh_split_parts", { res_key: PARTS_RES_KEY });
      PARTS_META = res.meta;
      PARTS_BUST++;
      renderPartsGrid();
      toast(`拆解完成：共 ${PARTS_META?.parts?.length || 0} 个独立部件！`);
    } catch (e) { toast(e.message, true); }
    pollLogs();
  }

  async function refreshParts(silent = false) {
    if (!PARTS_RES_KEY) return;
    try {
      const res = await api("lh_refresh_parts", { res_key: PARTS_RES_KEY });
      PARTS_META = res.meta;
      PARTS_BUST++;
      renderPartsGrid();
      if (!silent) toast("已刷新部件状态");
    } catch (e) { if (!silent) toast(e.message, true); }
  }

  function togglePartsModFilter() {
    PARTS_FILTER_MOD = !PARTS_FILTER_MOD;
    const btn = document.getElementById("btn-lh-parts-modonly");
    if (btn) btn.classList.toggle("btn-primary", PARTS_FILTER_MOD);
    renderPartsGrid();
  }

  function renderPartsGrid() {
    const box = document.getElementById("lh-parts-grid");
    const tip = document.getElementById("lh-parts-tip");
    if (!box) return;
    if (!PARTS_META || !(PARTS_META.parts || []).length) {
      if (tip) tip.textContent = "尚未拆解该小小精灵的 Spine 部件，请点击「✂️ 一键按 .atlas 拆解部件」。";
      box.innerHTML = "";
      return;
    }
    const all = PARTS_META.parts || [];
    const modCount = all.filter((x) => x.changed).length;
    if (tip) tip.textContent = `共 ${all.length} 个部件 · 已修改 ${modCount} 个 · 输出目录：${PARTS_META.parts_dir || ""}`;
    const list = PARTS_FILTER_MOD ? all.filter((x) => x.changed) : all;
    box.innerHTML = list
      .map(
        (pt) => `
      <div style="background:var(--bg);border:1px solid ${pt.changed ? "#14b8a6" : "var(--border)"};border-radius:10px;padding:8px;display:flex;flex-direction:column;gap:5px">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:4px">
          <div style="font-size:11.5px;font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(pt.name)}">${esc(pt.name)}</div>
          ${pt.changed ? `<span class="tag tag-teal">已改</span>` : pt.rotate ? `<span class="tag">${pt.rotate}°</span>` : ""}
        </div>
        <div style="height:82px;border-radius:7px;background:repeating-conic-gradient(#1f2937 0% 25%, #111827 0% 50%) 50% / 12px 12px;display:flex;align-items:center;justify-content:center;overflow:hidden">
          <img src="/api/lh/part_img/${encodeURIComponent(PARTS_RES_KEY)}/${encodeURIComponent(pt.filename)}?v=${PARTS_BUST}" loading="lazy" style="max-width:100%;max-height:100%;object-fit:contain" />
        </div>
        <div style="font-size:10.5px;color:var(--text-muted)">${pt.w}×${pt.h}</div>
        <button class="btn btn-sm" style="justify-content:center;padding:4px 6px;font-size:11.5px" onclick="lhStudio.replacePart('${esc(pt.filename)}')">替换部件</button>
      </div>`
      )
      .join("");
  }

  async function replacePart(filename) {
    try {
      const res = await api("lh_replace_part", { res_key: PARTS_RES_KEY, filename });
      if (res.cancelled) return;
      PARTS_META = res.meta;
      PARTS_BUST++;
      renderPartsGrid();
      toast(`已替换部件 ${filename}，可点「试看已改部件」检视`);
    } catch (e) { toast(e.message, true); }
    pollLogs();
  }

  function openPartsFolder() {
    if (!PARTS_META?.parts_dir) return toast("请先拆解部件", true);
    api("open_folder", { path: PARTS_META.parts_dir }).catch((e) => toast(e.message, true));
  }

  async function togglePartsPreview() {
    if (!PARTS_RES_KEY) return;
    PARTS_PREVIEW_ON = true;
    ANIM_POOL = "player";
    ANIM_SEL_KEY = PARTS_RES_KEY;
    switchSub("anim");
    const status = document.getElementById("lh-anim-status");
    if (status) status.textContent = `🧪 正在试看 ${PARTS_RES_KEY} 的工坊已改部件（不写入游戏）...`;
    try {
      const stg = _getStage("anim", "lh-anim-canvas");
      const anims = await stg.loadCharacter("player", PARTS_RES_KEY, { useOverride: true });
      const btnBox = document.getElementById("lh-anim-buttons");
      if (btnBox) {
        btnBox.innerHTML = anims
          .map((a) => `<button class="btn btn-sm lh-act-btn ${a === stg.curAnim ? "btn-primary" : ""}" data-act="${esc(a)}" onclick="lhStudio.playAnim('${esc(a)}')">${esc(_animBadge(a))}</button>`)
          .join("");
      }
      if (status) status.textContent = `🧪 试看已改部件（不写游戏）· ${PARTS_RES_KEY} · 动作：${stg.curAnim}`;
    } catch (e) { toast(e.message, true); }
  }

  async function applyParts() {
    if (!PARTS_RES_KEY) return;
    const p = (DOSSIER?.players || []).find((x) => x.res === PARTS_RES_KEY);
    try {
      toast("正在拼回图集并写入游戏...");
      const res = await api("lh_apply_parts", {
        res_key: PARTS_RES_KEY,
        display_name: p ? p.name : PARTS_RES_KEY,
        premultiply_alpha: true,
      });
      PARTS_BUST++;
      if (window.renderState) renderState(res.state);
      toast(`已将 ${res.result.changed_parts?.length || 0} 个改动部件拼回并写入游戏！`);
    } catch (e) { toast(e.message, true); }
    pollLogs();
  }

  async function exportSpineAtlas() {
    if (!PARTS_RES_KEY) return;
    try {
      const res = await api("lh_export_spine", { res_key: PARTS_RES_KEY });
      toast(`已导出 ${res.textures?.length || 0} 张整张图集`);
      if (res.out_dir) api("open_folder", { path: res.out_dir }).catch(() => {});
    } catch (e) { toast(e.message, true); }
    pollLogs();
  }

  async function injectCustomSpine() {
    if (!PARTS_RES_KEY) return;
    const path = document.getElementById("lh-whole-spine-path")?.value.trim();
    if (!path) return toast("请先选择整张修改后的 PNG 图集文件", true);
    const p = (DOSSIER?.players || []).find((x) => x.res === PARTS_RES_KEY);
    try {
      const res = await api("lh_custom_spine", {
        res_key: PARTS_RES_KEY,
        image_path: path,
        display_name: p ? p.name : PARTS_RES_KEY,
        premultiply_alpha: true,
      });
      PARTS_BUST++;
      if (window.renderState) renderState(res.state);
      toast(`已直替整张 Spine 图集：${p ? p.name : PARTS_RES_KEY}`);
    } catch (e) { toast(e.message, true); }
    pollLogs();
  }

  function jumpParts(resKey) {
    PARTS_RES_KEY = resKey;
    switchSub("parts");
  }

  // -----------------------------------------------------------------------
  // Subtab 4: CV Voice Studio & Video Cinema
  // -----------------------------------------------------------------------
  function renderMediaCinema() {
    _pauseAllMedia();
    const box = document.getElementById("lh-video-grid");
    if (!box || !DOSSIER) return;
    box.innerHTML = (DOSSIER.videos || [])
      .map((v) => {
        const eid = `ac_video:${v.name}`;
        const isMod = _hasActiveExtra(eid);
        return `
      <div style="background:var(--bg);border:1px solid ${isMod ? "var(--accent)" : "var(--border)"};border-radius:12px;padding:12px;display:flex;flex-direction:column;gap:8px">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
          <div style="font-weight:700;font-size:13px">${esc(v.label || v.name)} ${isMod ? '<span class="tag tag-skin">已替换</span>' : ""}</div>
          <span class="tag">${v.width}×${v.height} · ${v.duration_sec}s</span>
        </div>
        <video controls preload="metadata" style="width:100%;max-height:210px;border-radius:8px;background:#000" src="/api/lh/video/${encodeURIComponent(v.name)}?v=${MEDIA_BUST}"></video>
        <div style="font-size:11.5px;color:var(--text-muted)"><code>${esc(v.name)}</code> · ${(v.size_bytes / 1048576).toFixed(2)} MB · ${v.fps} fps</div>
        <div class="row" style="gap:6px;flex-wrap:wrap">
          <button class="btn btn-sm" onclick="lhStudio.exportVideo('${esc(v.name)}')">📤 导出当前 .mp4</button>
          <button class="btn btn-sm btn-teal" onclick="lhStudio.replaceVideo('${esc(v.name)}','${esc(v.label || v.name)}')">🎬 替换自定义 .mp4</button>
          ${isMod ? `<button class="btn btn-sm btn-danger" onclick="lhStudio.restoreEntry('${esc(eid)}','视频')">↩️ 还原原版</button>` : ""}
        </div>
      </div>`;
      })
      .join("");
  }

  async function exportVideo(clipName) {
    try {
      const res = await api("lh_video_export", { clip_name: clipName });
      toast(`已导出视频：${res.filename}`);
      if (res.out_dir) api("open_folder", { path: res.out_dir }).catch(() => {});
    } catch (e) { toast(e.message, true); }
    pollLogs();
  }

  async function replaceVideo(clipName, label) {
    try {
      const picked = window.StudioUpload
        ? await window.StudioUpload.pickFile({ kind: "mp4", title: `🎬 替换小小精灵动画视频 (${label})` })
        : await api("browse_file", { kind: "mp4" });
      if (!picked || picked.cancelled || !picked.path) return;
      toast("正在打包替换视频（约 44MB，请稍候数秒）...");
      const res = await api("lh_video_custom", { clip_name: clipName, mp4_path: picked.path, display_name: label });
      MEDIA_BUST++;
      if (window.renderState) renderState(res.state);
      await ensureLoaded(true);
      toast(`已替换视频：${label}`);
    } catch (e) { toast(e.message, true); }
    pollLogs();
  }

  function setCvFilter(key) {
    MEDIA_CV_FILTER = key;
    document.querySelectorAll(".lh-cv-chip").forEach((b) => b.classList.toggle("active", b.dataset.cv === key));
    renderMediaCvList();
  }

  function renderMediaCvList() {
    const box = document.getElementById("lh-cv-list");
    if (!box || !DOSSIER) return;
    const q = (document.getElementById("lh-cv-search")?.value || "").trim().toLowerCase();

    if (MEDIA_CV_FILTER === "sfx_4") {
      const sfx = (DOSSIER.sfx_diduo || []).filter((c) => !q || c.toLowerCase().includes(q));
      const bn = "art_autocard_audio_sfx_diduo";
      box.innerHTML = sfx
        .map((clip) => {
          const eid = `ac_cv_audio:${bn}:${clip}`;
          const isMod = _hasActiveExtra(eid);
          return `
        <div class="list-item" style="flex-wrap:wrap;gap:10px;border-color:${isMod ? "var(--accent)" : "var(--border)"}">
          <div style="flex:1;min-width:220px">
            <div style="font-weight:700;font-size:13px">🔊 ${esc(clip)} <span class="tag tag-teal">蒂朵 SFX</span> ${isMod ? '<span class="tag tag-skin">已替换</span>' : ""}</div>
            <audio controls preload="none" style="width:100%;height:32px;margin-top:6px" src="/api/lh/audio/${encodeURIComponent(bn)}/${encodeURIComponent(clip)}?v=${MEDIA_BUST}"></audio>
          </div>
          <div class="row" style="gap:6px">
            <button class="btn btn-sm" onclick="lhStudio.exportAudio('${bn}','${esc(clip)}')">导出 .wav</button>
            <button class="btn btn-sm btn-teal" onclick="lhStudio.replaceAudio('${bn}','${esc(clip)}','${esc(clip)}')">替换 .wav</button>
            ${isMod ? `<button class="btn btn-sm btn-danger" onclick="lhStudio.restoreEntry('${esc(eid)}','音效')">↩️ 还原原版</button>` : ""}
          </div>
        </div>`;
        })
        .join("");
      return;
    }

    const p = (DOSSIER.players || []).find((x) => String(x.id) === String(MEDIA_CV_FILTER));
    if (!p || !p.cv_bundle) {
      box.innerHTML = `<div style="color:var(--text-muted)">未找到该小小精灵配音包</div>`;
      return;
    }
    const rows = (p.cv_rows || []).filter(
      (r) =>
        !q ||
        (r.text || "").toLowerCase().includes(q) ||
        (r.voice_key || "").toLowerCase().includes(q) ||
        (r.audio_clip || "").toLowerCase().includes(q) ||
        (r.trigger_desc || "").toLowerCase().includes(q)
    );
    const extras = (p.cv_extra_clips || []).filter(
      (ex) =>
        !q ||
        (ex.audio_clip || "").toLowerCase().includes(q) ||
        (ex.trigger_desc || "").toLowerCase().includes(q)
    );
    const rowsHtml = rows
      .map((r) => {
        const ek = `${r.player_id}::${r.id}`;
        const curText = MEDIA_CV_EDITED.has(ek) ? MEDIA_CV_EDITED.get(ek) : r.text || "";
        const clipName = r.audio_clip || r.voice_key;
        const eid = `ac_cv_audio:${p.cv_bundle}:${clipName}`;
        const isMod = _hasActiveExtra(eid);
        const mappedBadge =
          clipName && clipName !== r.voice_key
            ? `<span class="tag tag-teal" style="margin-left:6px" title="官方配置表键名与音频文件名不同，已自动纠正匹配">音频: ${esc(clipName)}</span>`
            : "";
        return `
      <div class="list-item" style="flex-direction:column;align-items:stretch;gap:7px;border-color:${isMod ? "var(--accent)" : "var(--border)"}">
        <div class="row" style="justify-content:space-between;flex-wrap:wrap;gap:6px">
          <div>
            <span style="font-weight:700;font-size:13px">${esc(p.name)} · <code>${esc(r.voice_key)}</code></span>
            ${r.trigger_desc ? `<span class="tag tag-skin" style="margin-left:6px">${esc(r.trigger_desc)}</span>` : ""}
            ${mappedBadge}
            ${isMod ? `<span class="tag tag-skin" style="margin-left:6px">已替换</span>` : ""}
          </div>
          <div class="row" style="gap:6px">
            <button class="btn btn-sm" onclick="lhStudio.exportAudio('${esc(p.cv_bundle)}','${esc(clipName)}')">导出 .wav</button>
            <button class="btn btn-sm btn-teal" onclick="lhStudio.replaceAudio('${esc(p.cv_bundle)}','${esc(clipName)}','${esc(p.name + " " + clipName)}')">替换 .wav</button>
            ${isMod ? `<button class="btn btn-sm btn-danger" onclick="lhStudio.restoreEntry('${esc(eid)}','语音')">↩️ 还原原版</button>` : ""}
          </div>
        </div>
        <audio controls preload="none" style="width:100%;height:32px" src="/api/lh/audio/${encodeURIComponent(p.cv_bundle)}/${encodeURIComponent(clipName)}?v=${MEDIA_BUST}"></audio>
        <input class="input" style="font-size:12.5px" value="${esc(curText)}" oninput="lhStudio.editSubtitle('${esc(r.player_id)}','${esc(r.id)}',this.value)" placeholder="官方配音台词备注（局内不显示字幕，可供表情包抽取）..." />
      </div>`;
      })
      .join("");
    const extrasHtml = extras
      .map((ex) => {
        const clipName = ex.audio_clip;
        const eid = `ac_cv_audio:${p.cv_bundle}:${clipName}`;
        const isMod = _hasActiveExtra(eid);
        return `
      <div class="list-item" style="flex-direction:column;align-items:stretch;gap:7px;border-color:${isMod ? "var(--accent)" : "rgba(20,184,166,0.45)"}">
        <div class="row" style="justify-content:space-between;flex-wrap:wrap;gap:6px">
          <div>
            <span style="font-weight:700;font-size:13px">✨ ${esc(p.name)} · <code>${esc(clipName)}</code></span>
            <span class="tag tag-teal" style="margin-left:6px">${esc(ex.trigger_desc || "隐藏彩蛋")}</span>
            ${isMod ? `<span class="tag tag-skin" style="margin-left:6px">已替换</span>` : ""}
          </div>
          <div class="row" style="gap:6px">
            <button class="btn btn-sm" onclick="lhStudio.exportAudio('${esc(p.cv_bundle)}','${esc(clipName)}')">导出 .wav</button>
            <button class="btn btn-sm btn-teal" onclick="lhStudio.replaceAudio('${esc(p.cv_bundle)}','${esc(clipName)}','${esc(p.name + " " + clipName)}')">替换 .wav</button>
            ${isMod ? `<button class="btn btn-sm btn-danger" onclick="lhStudio.restoreEntry('${esc(eid)}','语音')">↩️ 还原原版</button>` : ""}
          </div>
        </div>
        <audio controls preload="none" style="width:100%;height:32px" src="/api/lh/audio/${encodeURIComponent(p.cv_bundle)}/${encodeURIComponent(clipName)}?v=${MEDIA_BUST}"></audio>
      </div>`;
      })
      .join("");
    box.innerHTML = rowsHtml + extrasHtml;
  }

  function editSubtitle(pid, rowId, text) {
    MEDIA_CV_EDITED.set(`${pid}::${rowId}`, text);
  }

  async function saveSubtitles() {
    if (!DOSSIER) return;
    const allRows = [];
    for (const p of DOSSIER.players || []) {
      for (const r of p.cv_rows || []) {
        const ek = `${r.player_id}::${r.id}`;
        allRows.push({
          voice_key: r.voice_key,
          id: r.id,
          player_id: r.player_id,
          text: MEDIA_CV_EDITED.has(ek) ? MEDIA_CV_EDITED.get(ek) : r.text,
          trigger_desc: r.trigger_desc,
        });
      }
    }
    try {
      const res = await api("lh_cv_subtitles_save", { rows: allRows });
      if (window.renderState) renderState(res.state);
      // Sync local cache
      for (const p of DOSSIER.players || []) {
        for (const r of p.cv_rows || []) {
          const ek = `${r.player_id}::${r.id}`;
          if (MEDIA_CV_EDITED.has(ek)) r.text = MEDIA_CV_EDITED.get(ek);
        }
      }
      MEDIA_CV_EDITED.clear();
      toast(`已保存全部 ${allRows.length} 条台词备注到游戏！`);
    } catch (e) { toast(e.message, true); }
    pollLogs();
  }

  async function exportAudio(bundleName, clipName) {
    try {
      const res = await api("lh_audio_export", { bundle_name: bundleName, clip_name: clipName });
      toast(`已导出 WAV：${res.filename}`);
      if (res.out_dir) api("open_folder", { path: res.out_dir }).catch(() => {});
    } catch (e) { toast(e.message, true); }
    pollLogs();
  }

  async function replaceAudio(bundleName, clipName, label) {
    try {
      const picked = window.StudioUpload
        ? await window.StudioUpload.pickFile({ kind: "wav", title: `🔊 替换小小精灵配音 (${label})` })
        : await api("browse_file", { kind: "wav" });
      if (!picked || picked.cancelled || !picked.path) return;
      const res = await api("lh_audio_custom", {
        bundle_name: bundleName,
        clip_name: clipName,
        wav_path: picked.path,
        display_name: label,
      });
      MEDIA_BUST++;
      if (window.renderState) renderState(res.state);
      await ensureLoaded(true);
      toast(`已注入自定义语音（PCM16 FSB5）：${label}`);
    } catch (e) { toast(e.message, true); }
    pollLogs();
  }

  // -----------------------------------------------------------------------
  // Subtab 5: Full-Spec DIY Assembler & Preset Vault
  // -----------------------------------------------------------------------
  function _populateDiySelects() {
    if (!DOSSIER) return;
    const players = DOSSIER.players || [];
    const fill = (id, optsHtml, fallbackVal) => {
      const el = document.getElementById(id);
      if (!el) return;
      const prev = el.value;
      el.innerHTML = optsHtml;
      if (prev && Array.from(el.options).some((o) => o.value === prev)) el.value = prev;
      else if (fallbackVal && Array.from(el.options).some((o) => o.value === fallbackVal)) el.value = fallbackVal;
    };
    const pOpts = players.map((p) => `<option value="${esc(p.id)}">${esc(p.name)} (#${esc(p.id)} · ${esc(p.rarity)})</option>`).join("");
    fill("lh-diy-target", pOpts, "1");
    fill("lh-diy-model", pOpts, "1");

    const shOpts = (DOSSIER.shell_presets || [])
      .map((s) => `<option value="${esc(s.id)}">${esc(s.name)}（${esc(s.rarity)}${s.has_video ? "·含视频" : ""}${s.has_cv ? "·含CV" : ""}）</option>`)
      .join("");
    fill("lh-diy-shell", shOpts, "4");

    const vOpts =
      `<option value="shell">跟随所选特效壳默认视频</option>` +
      `<option value="none">不绑定视频</option>` +
      (DOSSIER.videos || []).map((v) => `<option value="preset:${esc(v.name)}">官方预设：${esc(v.label || v.name)}</option>`).join("") +
      `<option value="custom">📁 本地自定义 .mp4 视频</option>`;
    fill("lh-diy-video-mode", vOpts, "shell");

    const cvOpts =
      `<option value="">无（不额外克隆语音包）</option>` +
      (DOSSIER.cv_sources || []).map((c) => `<option value="${esc(c.id)}">克隆 ${esc(c.name)}（${c.count} 条语音 + 备注）</option>`).join("");
    fill("lh-diy-cv", cvOpts, "");

    rebuildDiyAliasRows();
  }

  function rebuildDiyAliasRows(explicitMap = null) {
    const box = document.getElementById("lh-diy-aliases");
    if (!box || !DOSSIER) return;
    const mId = document.getElementById("lh-diy-model")?.value || "1";
    const mPlayer = (DOSSIER.players || []).find((x) => String(x.id) === String(mId));
    const avail = (mPlayer && (mPlayer.native_animations || mPlayer.animations)) || ["stay", "walk", "attack", "injured", "defeated"];
    const pickDefault = (target) => {
      if (avail.includes(target)) return target;
      const fb = {
        spact_1: ["walk", "stay", "attack"],
        spact_2: ["attack", "walk", "stay"],
        spact_3: ["win", "attack", "walk", "stay"],
        attack_sp: ["attack", "stay"],
        enter: ["stay", "walk"],
        upgrade: ["win", "attack", "walk", "stay"],
      };
      for (const c of fb[target] || ["stay"]) {
        if (avail.includes(c)) return c;
      }
      return avail[0] || "";
    };

    box.innerHTML = DIY_ANIM_TARGETS.map((t) => {
      const hasNative = avail.includes(t);
      const val = explicitMap && explicitMap[t] ? explicitMap[t] : pickDefault(t);
      const opts = `<option value="">（不克隆）</option>` + avail.map((a) => `<option value="${esc(a)}" ${a === val ? "selected" : ""}>${esc(_animBadge(a))}</option>`).join("");
      return `
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;background:var(--bg);border:1px solid var(--border);border-radius:8px;padding:6px 10px">
          <div style="font-size:12px;font-weight:600"><code>${t}</code> <span style="color:var(--text-muted);font-weight:400">${hasNative ? "已有" : "需补齐"}</span></div>
          <select class="input lh-alias-sel" data-dst="${t}" style="max-width:170px;padding:4px 8px;font-size:12px">${opts}</select>
        </div>`;
    }).join("");
  }

  function onDiyVideoModeChange() {
    const mode = document.getElementById("lh-diy-video-mode")?.value || "shell";
    const row = document.getElementById("lh-diy-custom-vid-row");
    if (row) row.style.display = mode === "custom" ? "flex" : "none";
  }

  async function pickDiyCustomVideo() {
    try {
      const picked = window.StudioUpload
        ? await window.StudioUpload.pickFile({ kind: "mp4", title: "🎬 选择 DIY 自定义动画 MP4 视频" })
        : await api("browse_file", { kind: "mp4" });
      if (!picked || picked.cancelled || !picked.path) return;
      DIY_CUSTOM_VIDEO_PATH = picked.path;
      const inp = document.getElementById("lh-diy-custom-vid-path");
      if (inp) inp.value = picked.path;
    } catch (e) { toast(e.message, true); }
  }

  async function refreshDiyPreview() {
    if (!DOSSIER) return;
    const mId = document.getElementById("lh-diy-model")?.value || "1";
    const useOv = Boolean(document.getElementById("lh-diy-use-parts")?.checked);
    const mPlayer = (DOSSIER.players || []).find((x) => String(x.id) === String(mId));
    if (!mPlayer) return;
    const tip = document.getElementById("lh-diy-preview-tip");
    if (tip) tip.textContent = `实时 60FPS 预览：${mPlayer.name} (${mPlayer.res})${useOv ? " · 已叠加工坊部件" : ""}`;
    try {
      const stg = _getStage("diy", "lh-diy-canvas");
      await stg.loadCharacter("player", mPlayer.res, { useOverride: useOv });
    } catch (e) {
      if (tip) tip.textContent = "预览加载失败：" + e.message;
    }
    updateDiySpecSummary();
  }

  function updateDiySpecSummary() {
    const box = document.getElementById("lh-diy-summary");
    if (!box || !DOSSIER) return;
    const tId = document.getElementById("lh-diy-target")?.value || "1";
    const mId = document.getElementById("lh-diy-model")?.value || "1";
    const shId = document.getElementById("lh-diy-shell")?.value || "4";
    const vMode = document.getElementById("lh-diy-video-mode")?.value || "shell";
    const cvId = document.getElementById("lh-diy-cv")?.value || "";
    const byId = new Map((DOSSIER.players || []).map((x) => [String(x.id), x]));
    const t = byId.get(String(tId));
    const m = byId.get(String(mId));
    const sh = byId.get(String(shId));
    const warn =
      sh && t && String(sh.id) !== String(t.id)
        ? `<div style="margin-top:8px;padding:7px 10px;border-radius:8px;background:rgba(245,158,11,0.12);border:1px solid rgba(245,158,11,0.35);font-size:11.5px;color:#f59e0b">💡 提示：本方案复用了 <strong>${esc(sh.name)}</strong> 的特效母板壳，对局中如果对手恰好也使用 ${esc(sh.name)}，也会同步显示为这套 DIY 造型与特效；随时撤销即可无损复原。</div>`
        : "";
    box.innerHTML = `
      <div style="font-size:12px;color:var(--text-sec);line-height:1.7">
        目标槽位：<strong>${esc(t?.name || tId)}</strong> · 外观骨骼：<strong>${esc(m?.name || mId)}</strong> · 特效壳：<strong>${esc(sh?.name || shId)}</strong><br/>
        视频模式：<code>${esc(vMode)}</code> · 配音克隆：<code>${cvId ? "player_" + cvId : "无"}</code>
      </div>${warn}`;
  }

  function _collectDiyRecipe() {
    const tId = document.getElementById("lh-diy-target")?.value || "1";
    const mId = document.getElementById("lh-diy-model")?.value || "1";
    const shId = document.getElementById("lh-diy-shell")?.value || "4";
    const vMode = document.getElementById("lh-diy-video-mode")?.value || "shell";
    const cvId = document.getElementById("lh-diy-cv")?.value || "";
    const uiMode = document.getElementById("lh-diy-ui-mode")?.value || "keep";
    const useParts = Boolean(document.getElementById("lh-diy-use-parts")?.checked);
    const animAliases = {};
    document.querySelectorAll(".lh-alias-sel").forEach((sel) => {
      if (sel.dataset.dst && sel.value) animAliases[sel.dataset.dst] = sel.value;
    });
    const uiSrc = uiMode === "model" ? mId : uiMode === "shell" ? shId : "";
    return {
      target_id: tId,
      model_id: mId,
      shell_id: shId,
      anim_aliases: animAliases,
      video_mode: vMode,
      cv_source_id: cvId,
      ui_source_id: uiSrc,
      use_parts_override: useParts,
    };
  }

  async function applyDiy() {
    const btn = document.getElementById("btn-lh-diy-apply");
    const recipe = _collectDiyRecipe();
    const label = (document.getElementById("lh-diy-name")?.value || "").trim();
    if (recipe.video_mode === "custom" && !DIY_CUSTOM_VIDEO_PATH) {
      return toast("请先选择自定义 .mp4 视频文件", true);
    }
    if (btn) { btn.disabled = true; btn.textContent = "⏳ 正在编译并写入游戏..."; }
    try {
      const res = await api("lh_diy_apply", {
        target_id: recipe.target_id,
        recipe,
        display_name: label,
        custom_video_path: recipe.video_mode === "custom" ? DIY_CUSTOM_VIDEO_PATH : "",
      });
      MEDIA_BUST++;
      if (window.renderState) renderState(res.state);
      toast(`🎉 顶配 DIY 已写入游戏：${res.result.entry.label}`);
    } catch (e) {
      toast("写入顶配 DIY 失败：" + e.message, true);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "⚡ 写入游戏（顶配生效）"; }
      pollLogs();
    }
  }

  async function loadDiyPresets() {
    try {
      const res = await api("lh_diy_presets_list");
      DIY_PRESETS = res.items || [];
      renderDiyPresets();
    } catch (_) {}
  }

  function renderDiyPresets() {
    const box = document.getElementById("lh-diy-presets-list");
    if (!box) return;
    if (!DIY_PRESETS.length) {
      box.innerHTML = `<div style="color:var(--text-muted);font-size:12.5px">暂无已保存的顶配 DIY 预设，配好一套后可点「💾 存为预设」。</div>`;
      return;
    }
    box.innerHTML = DIY_PRESETS.map(
      (pr) => `
      <div class="list-item" style="padding:9px 11px">
        <div style="min-width:0">
          <div style="font-weight:700;font-size:13px">${esc(pr.name)}</div>
          <div style="font-size:11.5px;color:var(--text-sec)">目标 #${esc(pr.recipe?.target_id || "-")} · 外观 #${esc(pr.recipe?.model_id || "-")} · 壳 #${esc(pr.recipe?.shell_id || "-")} · ${esc(pr.updated_at || "")}</div>
        </div>
        <div class="row" style="gap:5px;flex-shrink:0">
          <button class="btn btn-sm btn-primary" onclick="lhStudio.loadPresetIntoForm('${esc(pr.id)}')">载入</button>
          <button class="btn btn-sm" onclick="lhStudio.copyPresetCode('${esc(pr.id)}')">分享码</button>
          <button class="btn btn-sm btn-danger" onclick="lhStudio.deletePreset('${esc(pr.id)}')">删</button>
        </div>
      </div>`
    ).join("");
  }

  async function savePreset() {
    const recipe = _collectDiyRecipe();
    const name = (document.getElementById("lh-diy-name")?.value || "").trim() || `顶配DIY_${recipe.target_id}x${recipe.shell_id}`;
    try {
      const res = await api("lh_diy_preset_save", { name, recipe });
      DIY_PRESETS = res.items || [];
      renderDiyPresets();
      toast(`已保存预设：${name}`);
    } catch (e) { toast(e.message, true); }
  }

  async function deletePreset(id) {
    try {
      const res = await api("lh_diy_preset_delete", { id });
      DIY_PRESETS = res.items || [];
      renderDiyPresets();
      toast("已删除预设");
    } catch (e) { toast(e.message, true); }
  }

  function copyPresetCode(id) {
    const pr = DIY_PRESETS.find((x) => x.id === id);
    if (!pr) return;
    const code = JSON.stringify({ name: pr.name, recipe: pr.recipe }, null, 0);
    navigator.clipboard?.writeText(code).then(
      () => toast("已复制预设分享码 JSON 到剪贴板！"),
      () => prompt("请手动复制以下分享码：", code)
    );
  }

  async function importPreset() {
    const raw = prompt("请粘贴顶配 DIY 预设分享码（JSON）：");
    if (!raw || !raw.trim()) return;
    try {
      const res = await api("lh_diy_preset_import", { json_text: raw.trim() });
      DIY_PRESETS = res.items || [];
      renderDiyPresets();
      toast(`成功导入 ${res.imported} 个预设！`);
    } catch (e) { toast(e.message, true); }
  }

  function _applyRecipeToForm(recipe, name = "") {
    if (!recipe) return;
    const setVal = (id, v) => {
      const el = document.getElementById(id);
      if (el && v !== undefined && v !== null) el.value = String(v);
    };
    setVal("lh-diy-target", recipe.target_id || recipe.target);
    setVal("lh-diy-model", recipe.model_id);
    setVal("lh-diy-shell", recipe.shell_id);
    setVal("lh-diy-video-mode", recipe.video_mode || "shell");
    setVal("lh-diy-cv", recipe.cv_source_id || "");
    if (recipe.ui_source_id && String(recipe.ui_source_id) === String(recipe.model_id)) setVal("lh-diy-ui-mode", "model");
    else if (recipe.ui_source_id && String(recipe.ui_source_id) === String(recipe.shell_id)) setVal("lh-diy-ui-mode", "shell");
    else setVal("lh-diy-ui-mode", "keep");
    const chk = document.getElementById("lh-diy-use-parts");
    if (chk) chk.checked = Boolean(recipe.use_parts_override);
    if (name) setVal("lh-diy-name", name);
    onDiyVideoModeChange();
    rebuildDiyAliasRows(recipe.anim_aliases || null);
    refreshDiyPreview();
  }

  function loadPresetIntoForm(id) {
    const pr = DIY_PRESETS.find((x) => x.id === id);
    if (!pr) return;
    _applyRecipeToForm(pr.recipe, pr.name);
    toast(`已载入预设「${pr.name}」`);
  }

  async function loadActiveDiyIntoWorkshop(ent) {
    if (!ent) return;
    if (window.switchPage) switchPage("littlehero");
    await ensureLoaded();
    switchSub("diy");
    setTimeout(() => {
      _applyRecipeToForm(ent.options || {}, ent.label || "");
      toast(`已将生效方案「${ent.label || ent.id}」载入组装台`);
    }, 80);
  }

  function jumpDiy(playerId) {
    switchSub("diy");
    setTimeout(() => {
      const t = document.getElementById("lh-diy-target");
      const m = document.getElementById("lh-diy-model");
      if (t) t.value = String(playerId);
      if (m) m.value = String(playerId);
      rebuildDiyAliasRows();
      refreshDiyPreview();
    }, 60);
  }

  window.lhStudio = {
    isLoaded,
    syncAfterStateChange,
    restoreEntry,
    ensureLoaded,
    switchSub,
    renderDossierList,
    selectDossierPlayer,
    replaceUiSlot,
    exportUiAll,
    setAnimPool,
    _renderAnimCharSelect,
    selectAnimChar,
    playAnim,
    setStageBg,
    togglePlay,
    setZoom,
    setSpeed,
    updateBubblePreview,
    randomQuote,
    exportGif,
    exportPng,
    openGifDir,
    jumpAnim,
    onPartsCharChange,
    splitParts,
    refreshParts,
    togglePartsModFilter,
    replacePart,
    openPartsFolder,
    togglePartsPreview,
    applyParts,
    exportSpineAtlas,
    injectCustomSpine,
    jumpParts,
    exportVideo,
    replaceVideo,
    setCvFilter,
    renderMediaCvList,
    editSubtitle,
    saveSubtitles,
    exportAudio,
    replaceAudio,
    rebuildDiyAliasRows,
    onDiyVideoModeChange,
    pickDiyCustomVideo,
    refreshDiyPreview,
    updateDiySpecSummary,
    applyDiy,
    savePreset,
    deletePreset,
    copyPresetCode,
    importPreset,
    loadPresetIntoForm,
    loadActiveDiyIntoWorkshop,
    jumpDiy,
  };
})();
