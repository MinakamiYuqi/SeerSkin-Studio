/* SeerSkin Studio — In-Game Battle Skill & Voice Simulator Preview Modal */
window.battleSimPreview = (function () {
  const el = (id) => document.getElementById(id);

  const CAT_ICON = { 1: "⚔️", 2: "✨", 4: "🛡️" };
  const CAT_SEQ = { 1: "attack", 2: "sa", 4: "cp" };

  const sim = {
    open: false,
    petId: "",
    petName: "",
    returnPage: "",
    officialMode: false,
    loadGen: 0,
    _syncingPicker: false,
    _opening: false,
    draft: null, // optional unsaved config from SeerPlan modal or SkillFX studio
    profile: null,
    animData: null,
    atlasImg: null,
    glRenderer: null,
    ctx2d: null,
    battleSpeed: 1, // 1 or 2 (matches in-game x1 / x2)
    rafId: 0,
    lastTs: 0,

    // Playback state machine: 'idle' | 'playing_seq' | 'playing_video' | 'post_video_seq' | 'voice_hold'
    isSpine: false,
    spineHitFired: false,
    phase: "idle",
    activeSeq: null,
    activeFrames: [], // array of { frameIdxInSeq, hit, end, videoEvent }
    frameCursor: 0,
    frameAcc: 0,
    pendingAfterVideo: null,
    activeAudio: null,
    activeExtraAudio: null,
    extraAudioTimer: 0,
    dmgTimer: 0,
  };

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function stopAllMedia() {
    if (sim.extraAudioTimer) {
      clearTimeout(sim.extraAudioTimer);
      sim.extraAudioTimer = 0;
    }
    for (const key of ["activeAudio", "activeExtraAudio"]) {
      if (sim[key]) {
        const a = sim[key];
        sim[key] = null;
        try {
          a.onended = null;
          a.onerror = null;
          a.pause();
          a.removeAttribute("src");
        } catch (_) {}
      }
    }
    const vid = el("sfx-sim-video");
    if (vid) {
      try {
        vid.onended = null;
        vid.onerror = null;
        vid.pause();
        vid.removeAttribute("src");
        vid.load();
      } catch (_) {}
      vid.style.display = "none";
    }
    const sub = el("sfx-sim-voice-pill");
    if (sub) sub.style.display = "none";
  }

  function setStatus(txt, tone = "") {
    const pill = el("sfx-sim-phase-pill");
    if (!pill) return;
    pill.textContent = txt;
    pill.style.borderColor =
      tone === "video"
        ? "rgba(59,130,246,0.7)"
        : tone === "hit"
        ? "rgba(245,158,11,0.8)"
        : tone === "done"
        ? "rgba(16,185,129,0.7)"
        : "rgba(148,163,184,0.35)";
  }

  function showDamagePopup(label) {
    const pop = el("sfx-sim-dmg-pop");
    if (!pop) return;
    const dmg = 3800 + Math.floor(Math.random() * 4500);
    pop.textContent = label || `💥 -${dmg.toLocaleString()} 致命一击！`;
    pop.classList.remove("show");
    void pop.offsetWidth;
    pop.classList.add("show");
    clearTimeout(sim.dmgTimer);
    sim.dmgTimer = setTimeout(() => pop.classList.remove("show"), 1100);
  }

  function playVoiceUrl(url, labelText, delayMs = 0, slotKey = "activeAudio") {
    if (!url) return;
    const run = () => {
      if (!sim.open) return;
      if (sim[slotKey]) {
        try {
          sim[slotKey].pause();
        } catch (_) {}
      }
      const aud = new Audio(`${url}${url.includes("?") ? "&" : "?"}_t=${Date.now()}`);
      sim[slotKey] = aud;
      const pill = el("sfx-sim-voice-pill");
      if (pill && labelText) {
        pill.textContent = `🔊 ${labelText}`;
        pill.style.display = "inline-flex";
      }
      aud.onended = () => {
        if (sim[slotKey] === aud) sim[slotKey] = null;
        if (!sim.activeAudio && !sim.activeExtraAudio && pill) pill.style.display = "none";
      };
      aud.onerror = () => {
        if (sim[slotKey] === aud) sim[slotKey] = null;
      };
      aud.play().catch(() => {});
    };
    if (delayMs > 0) {
      sim.extraAudioTimer = setTimeout(run, delayMs);
    } else {
      run();
    }
  }

  function audioUrlForLocalPath(p) {
    if (!p) return "";
    if (p.startsWith("/api/")) return p;
    return `/api/skill_fx/audio_preview?path=${encodeURIComponent(p)}`;
  }

  function videoUrlForDraft(d) {
    if (!d) return "";
    if (d.videoUrl) return d.videoUrl;
    if (d.mp4Path) return `/api/skill_fx/local_video?path=${encodeURIComponent(d.mp4Path)}`;
    return "";
  }

  // Dedicated Spine 4.0 + Dual-Companion WebGL Renderer for Battle Simulator Stage (e.g. #1400901 Shenliu, #1400871, #4000)
  const simSpine = {
    gl: null,
    canvas: null,
    shader: null,
    batcher: null,
    mvp: null,
    renderer: null,
    placeholderTex: null,
    atlas: null,
    skeletonData: null,
    skeleton: null,
    state: null,
    companions: {},
    activeCompanionId: null,
    curSpec: null,
    curTime: 0,
    curDuration: 1.0,
    bounds: { x: 0, y: 180, w: 420, h: 420 },
    loadSeq: 0,

    initGL() {
      if (this.gl) return true;
      const canvas = el("sfx-sim-spine-canvas");
      if (!canvas || !window.spine) return false;
      this.canvas = canvas;
      const gl =
        canvas.getContext("webgl", { alpha: true, premultipliedAlpha: true, antialias: true }) ||
        canvas.getContext("experimental-webgl", { alpha: true, premultipliedAlpha: true, antialias: true });
      if (!gl) return false;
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
      return true;
    },

    _makePlaceholder(page) {
      const base = this.placeholderTex;
      const w = page.width || 256, h = page.height || 256;
      return {
        getImage: () => ({ width: w, height: h }),
        setFilters: () => {},
        setWraps: () => {},
        bind: (u) => base.bind(u),
        unbind: () => base.unbind(),
        dispose: () => {},
        __isPlaceholder: true,
      };
    },

    _disposeOneAtlas(atlas) {
      if (!atlas) return;
      for (const p of atlas.pages) {
        if (p.texture && p.texture !== this.placeholderTex && !p.texture.__isPlaceholder) {
          try { p.texture.dispose(); } catch (_) {}
        }
      }
    },

    dispose() {
      this._disposeOneAtlas(this.atlas);
      this.atlas = null;
      this.skeletonData = null;
      this.skeleton = null;
      this.state = null;
      for (const k of Object.keys(this.companions || {})) {
        this._disposeOneAtlas(this.companions[k]?.atlas);
      }
      this.companions = {};
      this.activeCompanionId = null;
      this.curSpec = null;
    },

    _buildInst(skelB64, atlasText) {
      const rawStr = atob(skelB64);
      const bytes = new Uint8Array(rawStr.length);
      for (let i = 0; i < rawStr.length; i++) bytes[i] = rawStr.charCodeAt(i);
      const atlas = new spine.TextureAtlas(atlasText);
      for (const reg of atlas.regions) {
        if (reg.degrees === 270 && reg.page && reg.page.width > 0 && reg.page.height > 0) {
          reg.u2 = (reg.x + reg.height) / reg.page.width;
          reg.v2 = (reg.y + reg.width) / reg.page.height;
        }
      }
      for (const page of atlas.pages) page.setTexture(this._makePlaceholder(page));
      const bin = new spine.SkeletonBinary(new spine.AtlasAttachmentLoader(atlas));
      const skData = bin.readSkeletonData(bytes);
      const skeleton = new spine.Skeleton(skData);
      const sd = new spine.AnimationStateData(skData);
      sd.defaultMix = 0.08;
      const state = new spine.AnimationState(sd);
      return { atlas, skeletonData: skData, skeleton, state };
    },

    _refreshMeshUVs(skData, pageName) {
      if (!skData) return;
      for (const skin of skData.skins) {
        for (const entry of skin.getAttachments()) {
          const att = entry.attachment;
          if (att && att instanceof spine.MeshAttachment && att.region && att.region.page && att.region.page.name === pageName) {
            att.updateUVs();
          }
        }
      }
    },

    async _loadPages(inst, pid, pages, bundleName, seq, bust) {
      await Promise.all(
        (pages || []).map(
          (pn) =>
            new Promise((resolve) => {
              const img = new Image();
              img.crossOrigin = "anonymous";
              img.onload = () => {
                if (seq !== this.loadSeq) return resolve();
                try {
                  const page = inst.atlas && inst.atlas.pages.find((p) => p.name === pn);
                  if (page) {
                    const canMip = (img.naturalWidth & (img.naturalWidth - 1)) === 0 && (img.naturalHeight & (img.naturalHeight - 1)) === 0;
                    const tex = new spine.GLTexture(this.gl, img, canMip);
                    if (page.width > 0 && page.height > 0) {
                      const pw = page.width, ph = page.height;
                      tex.getImage = () => ({ width: pw, height: ph });
                    }
                    page.setTexture(tex);
                    if (window.PetAnimHD && window.PetAnimHD.boostSpineTexture) {
                      window.PetAnimHD.boostSpineTexture(this.gl, tex, img);
                    }
                    this._refreshMeshUVs(inst.skeletonData, pn);
                  }
                } catch (_) {}
                resolve();
              };
              img.onerror = () => resolve();
              const bq = bundleName ? `&bundle=${encodeURIComponent(bundleName)}` : "";
              img.src = `/api/pet_spine_tex/${encodeURIComponent(pid)}/${encodeURIComponent(pn)}?mode=live${bq}&v=${bust}`;
            })
        )
      );
    },

    _measureOne(sk, acc) {
      if (!sk) return;
      const tmp = new Float32Array(2048);
      for (const slot of sk.drawOrder) {
        if (!slot.bone.active || slot.color.a <= 0.01) continue;
        const att = slot.getAttachment();
        if (!att) continue;
        if (att instanceof spine.RegionAttachment) {
          att.computeWorldVertices(slot.bone, tmp, 0, 2);
          for (let i = 0; i < 8; i += 2) {
            const x = tmp[i], y = tmp[i + 1];
            if (x < acc.minX) acc.minX = x;
            if (x > acc.maxX) acc.maxX = x;
            if (y < acc.minY) acc.minY = y;
            if (y > acc.maxY) acc.maxY = y;
          }
        } else if (att instanceof spine.MeshAttachment) {
          const need = att.worldVerticesLength;
          const buf = need > tmp.length ? new Float32Array(need) : tmp;
          att.computeWorldVertices(slot, 0, need, buf, 0, 2);
          for (let i = 0; i < need; i += 2) {
            const x = buf[i], y = buf[i + 1];
            if (x < acc.minX) acc.minX = x;
            if (x > acc.maxX) acc.maxX = x;
            if (y < acc.minY) acc.minY = y;
            if (y > acc.maxY) acc.maxY = y;
          }
        }
      }
    },

    _sampleBounds() {
      if (!this.skeleton || !this.curSpec) return;
      const acc = { minX: Infinity, minY: Infinity, maxX: -Infinity, maxY: -Infinity };
      const comp = this.activeCompanionId ? this.companions[this.activeCompanionId] : null;
      if (!comp) {
        this._measureOne(this.skeleton, acc);
      } else {
        const dur = Math.max(0.1, this.curDuration || 1.0);
        const steps = 8;
        for (let i = 0; i <= steps; i++) {
          const tt = (i / steps) * dur;
          this.skeleton.setToSetupPose();
          const mName = this.curSpec.main_anim || this.curSpec.name;
          if (mName && this.skeletonData.findAnimation(mName)) {
            const tr = this.state.setAnimation(0, mName, false);
            tr.mixDuration = 0;
            tr.trackTime = tt;
            this.state.apply(this.skeleton);
            this.skeleton.updateWorldTransform();
          }
          comp.skeleton.setToSetupPose();
          if (this.curSpec.companion_anim && comp.skeletonData.findAnimation(this.curSpec.companion_anim)) {
            const ctr = comp.state.setAnimation(0, this.curSpec.companion_anim, false);
            ctr.mixDuration = 0;
            ctr.trackTime = tt;
            comp.state.apply(comp.skeleton);
            comp.skeleton.updateWorldTransform();
          }
          this._measureOne(this.skeleton, acc);
          this._measureOne(comp.skeleton, acc);
        }
      }
      if (isFinite(acc.minX) && acc.maxX > acc.minX + 1 && acc.maxY > acc.minY + 1) {
        this.bounds = {
          x: (acc.minX + acc.maxX) * 0.5,
          y: (acc.minY + acc.maxY) * 0.5,
          w: Math.max(acc.maxX - acc.minX, 80),
          h: Math.max(acc.maxY - acc.minY, 80),
        };
      }
    },

    async load(data) {
      if (!this.initGL()) return false;
      const seq = ++this.loadSeq;
      this.dispose();
      const main = this._buildInst(data.skel_b64, data.atlas_text);
      this.atlas = main.atlas;
      this.skeletonData = main.skeletonData;
      this.skeleton = main.skeleton;
      this.state = main.state;
      const compList = data.companion_spines || [];
      for (const c of compList) {
        try {
          const ci = this._buildInst(c.skel_b64, c.atlas_text);
          ci.bundleName = c.bundle_name;
          ci.pages = c.pages || ci.atlas.pages.map((p) => p.name);
          this.companions[c.id] = ci;
        } catch (_) {}
      }
      const bust = Date.now();
      const pages = data.pages || this.atlas.pages.map((p) => p.name);
      const tasks = [this._loadPages(main, data.pid, pages, "", seq, bust)];
      for (const c of compList) {
        const ci = this.companions[c.id];
        if (ci) tasks.push(this._loadPages(ci, data.pid, ci.pages, c.bundle_name, seq, bust));
      }
      await Promise.all(tasks);
      return seq === this.loadSeq;
    },

    playSpec(spec, loop = false) {
      if (!this.skeleton || !this.state || !spec) return;
      const sObj = typeof spec === "string" ? { name: spec, main_anim: spec } : spec;
      const mName = sObj.main_anim || sObj.name;
      const mAnim = mName ? this.skeletonData.findAnimation(mName) : null;
      let dur = mAnim ? Math.max(0.1, mAnim.duration || 0.5) : 0.5;
      this.activeCompanionId = null;
      if (sObj.companion_id && sObj.companion_anim && this.companions[sObj.companion_id]) {
        const comp = this.companions[sObj.companion_id];
        const cAnim = comp.skeletonData.findAnimation(sObj.companion_anim);
        if (cAnim) {
          this.activeCompanionId = sObj.companion_id;
          dur = Math.max(dur, cAnim.duration || 0.5);
        }
      }
      this.curSpec = sObj;
      this.curDuration = dur;
      this.curTime = 0;
      this._sampleBounds();

      // Set up zero-allocation incremental playback tracks
      this.skeleton.setToSetupPose();
      this.state.clearTracks();
      if (mAnim) {
        const tr = this.state.setAnimation(0, mName, loop && !sObj.main_after);
        tr.mixDuration = 0;
        if (sObj.main_after && this.skeletonData.findAnimation(sObj.main_after)) {
          const tr2 = this.state.addAnimation(0, sObj.main_after, true, 0);
          tr2.mixDuration = 0.08;
        }
      }
      this.state.apply(this.skeleton);
      this.skeleton.updateWorldTransform();
      if (this.activeCompanionId) {
        const comp = this.companions[this.activeCompanionId];
        comp.skeleton.setToSetupPose();
        comp.state.clearTracks();
        const ctr = comp.state.setAnimation(0, sObj.companion_anim, loop);
        ctr.mixDuration = 0;
        comp.state.apply(comp.skeleton);
        comp.skeleton.updateWorldTransform();
      }
      this.render();
    },

    update(dt) {
      if (!this.skeleton || !this.state || !this.curSpec) return false;
      this.curTime += dt;
      this.state.update(dt);
      this.state.apply(this.skeleton);
      this.skeleton.updateWorldTransform();
      const comp = this.activeCompanionId ? this.companions[this.activeCompanionId] : null;
      if (comp) {
        comp.state.update(dt);
        comp.state.apply(comp.skeleton);
        comp.skeleton.updateWorldTransform();
      }
      this.render();
      return this.curTime >= this.curDuration;
    },

    render() {
      if (!this.gl || !this.canvas || !this.skeleton) return;
      const gl = this.gl;
      const W = this.canvas.width, H = this.canvas.height;
      gl.viewport(0, 0, W, H);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT);
      const { x, y, w, h } = this.bounds;
      const aspect = W / Math.max(1, H);
      const pad = 1.24;
      const viewH = Math.max(h * pad, (w * pad) / aspect);
      const viewW = viewH * aspect;
      this.mvp.ortho2d(x - viewW * 0.5, y - viewH * 0.5, viewW, viewH);
      this.shader.bind();
      this.shader.setUniformi(spine.Shader.SAMPLER, 0);
      this.shader.setUniform4x4f(spine.Shader.MVP_MATRIX, this.mvp.values);
      this.batcher.begin(this.shader);
      this.renderer.draw(this.batcher, this.skeleton);
      const comp = this.activeCompanionId ? this.companions[this.activeCompanionId] : null;
      if (comp && comp.skeleton) this.renderer.draw(this.batcher, comp.skeleton);
      this.batcher.end();
      this.shader.unbind();
    },
  };

  function findSpineSpec(kind) {
    const anims = (sim.animData && sim.animData.animations) || [];
    if (!anims.length) return null;
    const k = String(kind || "").toLowerCase();
    if (k === "idle" || k === "standby" || k === "await") {
      return anims.find((a) => ["await", "standby", "idle"].includes(String(a.name || "").toLowerCase())) || anims[0];
    }
    if (k === "appear") {
      return anims.find((a) => String(a.name || "").toLowerCase() === "appear") || findSpineSpec("idle");
    }
    // Prefer companion combo animation when matching skill category (attack -> attack1, sa -> sa1, cp -> cp1)
    const comboHit = anims.find((a) => a.companion_anim && String(a.companion_anim).toLowerCase().startsWith(k));
    if (comboHit) return comboHit;
    return anims.find((a) => String(a.name || "").toLowerCase() === k || String(a.main_anim || "").toLowerCase() === k) || anims[0];
  }

  function findSeq(name) {
    const seqs = (sim.animData && sim.animData.sequences) || [];
    return seqs.find((s) => s.name === name) || null;
  }

  function enterStandby() {
    sim.phase = "idle";
    sim.pendingAfterVideo = null;
    sim.spineHitFired = false;
    if (sim.isSpine) {
      const idleSpec = findSpineSpec("idle");
      if (idleSpec) simSpine.playSpec(idleSpec, true);
      setStatus("Spine 4.0 待机中 · 点击下方技能体验实机演出");
      return;
    }
    const sb = findSeq("standby") || findSeq("idle") || ((sim.animData && sim.animData.sequences) || [])[0];
    sim.activeSeq = sb;
    sim.activeFrames = sb ? sb.frames.map((_, i) => ({ idx: i, hit: false, end: false, vid: null })) : [];
    sim.frameCursor = 0;
    sim.frameAcc = 0;
    setStatus("待机中 · 点击下方技能体验实机演出");
  }

  function buildSeqFramePlan(seq, opts = {}) {
    if (!seq || !seq.frames || !seq.frames.length) return [];
    const total = seq.frames.length;
    const hitSet = new Set(seq.hit_frames || []);
    const vidMap = {};
    for (const ve of seq.video_events || []) {
      vidMap[ve.frame] = ve.name;
    }
    const mode = opts.mode || "full";
    if (mode === "instant") {
      // 8-frame clean instant finisher: 0=video, 1=hit, 7=end
      const out = [];
      for (let i = 0; i < 8; i++) {
        out.push({
          idx: Math.min(i, total - 1),
          hit: i === 1,
          end: i === 7,
          vid: i === 0 ? opts.videoSpec || null : null,
        });
      }
      return out;
    }
    if (mode === "hit_tail") {
      const hitIdx = seq.hit_frames && seq.hit_frames.length ? seq.hit_frames[0] : Math.floor(total / 2);
      const start = Math.max(0, hitIdx - 5);
      const out = [];
      for (let i = start; i < total; i++) {
        out.push({
          idx: i,
          hit: hitSet.has(i) || (hitSet.size === 0 && i === Math.min(start + 2, total - 1)),
          end: i === total - 1,
          vid: i === start ? opts.videoSpec || null : null,
        });
      }
      if (!out.some((x) => x.hit) && out.length > 1) out[1].hit = true;
      return out;
    }
    // Full sequence
    const trig = Math.max(0, Math.min(total - 1, Number(opts.triggerFrame || 0)));
    const out = [];
    for (let i = 0; i < total; i++) {
      let vid = null;
      if (opts.skipVideo) {
        vid = null;
      } else if (opts.overrideVideo) {
        if (i === trig) vid = opts.videoSpec || null;
      } else if (vidMap[i]) {
        vid = {
          url: `/api/skill_fx/live_video/${encodeURIComponent(sim.petId)}/${encodeURIComponent(vidMap[i])}`,
          speed: 1.0,
          label: `已装视频 ${vidMap[i]}`,
        };
      }
      out.push({
        idx: i,
        hit: hitSet.has(i),
        end: i === total - 1,
        vid,
      });
    }
    return out;
  }

  function startVideoOverlay(vidSpec, resumeSeq, resumeFrames, nextCursor) {
    const vid = el("sfx-sim-video");
    if (!vid || !vidSpec || !vidSpec.url) {
      sim.phase = "post_video_seq";
      sim.activeSeq = resumeSeq;
      sim.activeFrames = resumeFrames;
      sim.frameCursor = nextCursor;
      return;
    }
    sim.phase = "playing_video";
    sim.pendingAfterVideo = { seq: resumeSeq, frames: resumeFrames, cursor: nextCursor };
    const spd = Math.max(0.5, Math.min(2.5, Number(vidSpec.speed || 1.0)));
    setStatus(`🎬 正在播放全屏大招视频 (${spd}x)${vidSpec.extraAudioName ? ` + 叠音 ${vidSpec.extraAudioName}` : ""}...`, "video");

    vid.style.display = "block";
    vid.muted = false;
    vid.playbackRate = spd;
    vid.src = `${vidSpec.url}${vidSpec.url.includes("?") ? "&" : "?"}_t=${Date.now()}`;
    vid.onloadedmetadata = () => {
      try {
        vid.playbackRate = spd;
      } catch (_) {}
    };
    const finishVideo = () => {
      if (!sim.open || sim.phase !== "playing_video") return;
      vid.onended = null;
      vid.onerror = null;
      vid.style.display = "none";
      const pend = sim.pendingAfterVideo;
      sim.pendingAfterVideo = null;
      if (pend && pend.frames && pend.cursor < pend.frames.length) {
        sim.phase = "post_video_seq";
        sim.activeSeq = pend.seq;
        sim.activeFrames = pend.frames;
        sim.frameCursor = pend.cursor;
        sim.frameAcc = 0;
        setStatus(`⚔️ 视频结束，衔接收招中...`);
      } else {
        showDamagePopup();
        setStatus("✅ 演出结束，进入下回合", "done");
        setTimeout(() => {
          if (sim.open && sim.phase !== "playing_video") enterStandby();
        }, 700);
      }
    };
    vid.onended = finishVideo;
    vid.onerror = () => {
      toast("预览视频加载失败，将直接衔接动作演示", true);
      finishVideo();
    };
    vid.play().catch(() => {
      // Fallback muted autoplay if browser policy blocks
      vid.muted = true;
      vid.play().catch(finishVideo);
    });
    if (vidSpec.extraAudioUrl) {
      playVoiceUrl(
        vidSpec.extraAudioUrl,
        `叠音：${vidSpec.extraAudioName || "自定义音频"}`,
        Math.max(0, Math.round(Number(vidSpec.extraAudioDelay || 0) * 1000)),
        "activeExtraAudio"
      );
    }
  }

  function voiceDisplayLabel(pathOrUrl, fallback) {
    if (!pathOrUrl) return fallback;
    if (pathOrUrl.startsWith("/api/")) return fallback;
    return pathOrUrl.split(/[\\/]/).pop() || fallback;
  }

  function triggerAppear() {
    if (!sim.animData) return;
    stopAllMedia();
    const appearPath =
      (sim.draft && sim.draft.appearVoicePath) ||
      (sim.profile && sim.profile.installed_voices && sim.profile.installed_voices.appear) ||
      "";
    if (!sim.officialMode && appearPath) {
      playVoiceUrl(audioUrlForLocalPath(appearPath), `登场语音：${voiceDisplayLabel(appearPath, "已生效登场语音")}`);
    }
    if (sim.isSpine) {
      const sp = findSpineSpec("appear");
      sim.phase = "playing_seq";
      sim.spineHitFired = true;
      if (sp) simSpine.playSpec(sp, false);
      setStatus(`🌟 Spine 4.0 登场演出${!sim.officialMode && appearPath ? " + 播放登场语音" : ""}`, "video");
      return;
    }
    const seq = findSeq("appear") || findSeq("standby") || ((sim.animData.sequences || [])[0]);
    sim.phase = "playing_seq";
    sim.activeSeq = seq;
    sim.activeFrames = buildSeqFramePlan(seq, { mode: "full", skipVideo: sim.officialMode });
    sim.frameCursor = 0;
    sim.frameAcc = 0;
    setStatus(`🌟 ${sim.officialMode ? "官方原版" : "精灵"}登场演出${!sim.officialMode && appearPath ? " + 播放登场语音" : ""}`, "video");
  }

  function triggerSkill(skill) {
    if (!sim.animData || !skill) return;
    stopAllMedia();
    const sid = Number(skill.id || 0);
    const sidStr = String(sid);
    const catSeqName = CAT_SEQ[Number(skill.category || 0)] || "attack";

    // 1. Check if draft overrides video for this skill
    const d = sim.draft || {};
    const draftMatchesVideo =
      d.videoSpec &&
      (!d.videoSkillId || Number(d.videoSkillId) === sid || (Number(d.videoSkillId) === 0 && skill.is_fifth));

    // 2. Check if draft or live profile has voice for this skill
    let voicePath = "";
    if (d.slotPaths) {
      if (skill.is_fifth && d.slotPaths.fifth) voicePath = d.slotPaths.fifth;
      else if (d.slotPaths[catSeqName]) voicePath = d.slotPaths[catSeqName];
      else if (skill.is_fifth) voicePath = d.slotPaths.attack || d.slotPaths.sa || d.slotPaths.cp || "";
    } else if (sim.profile && sim.profile.installed_voices) {
      const iv = sim.profile.installed_voices;
      voicePath = (iv.by_skill && iv.by_skill[sidStr]) || (iv.by_action && iv.by_action[catSeqName]) || "";
    }

    // Spine 4.0 + Dual-Companion SkillTimeline path!
    if (sim.isSpine) {
      if (!sim.officialMode && voicePath) {
        playVoiceUrl(audioUrlForLocalPath(voicePath), `技能语音：${voiceDisplayLabel(voicePath, skill.name)}`);
      }
      if (draftMatchesVideo) {
        startVideoOverlay(d.videoSpec, null, [], 0);
        return;
      }
      if (skill.is_fifth && sim.animData.video && sim.animData.video.cached) {
        startVideoOverlay(
          {
            url: `/api/pet_video/${encodeURIComponent(sim.petId)}`,
            speed: Number(sim.animData.video.speed || 1.0),
            label: "专属 1080p 大招视频",
          },
          null,
          [],
          0
        );
        return;
      }
      const sp = findSpineSpec(catSeqName) || findSpineSpec("attack");
      sim.phase = "playing_seq";
      sim.spineHitFired = false;
      if (sp) simSpine.playSpec(sp, false);
      setStatus(`⚔️ 施放「${skill.name}」(${sp ? sp.label || sp.name : ""})`, "video");
      return;
    }

    if (draftMatchesVideo) {
      const srcSeqVal = String(d.sourceSeq || "__hit_tail__:auto");
      let baseSeq = null;
      let planMode = "full";
      if (srcSeqVal === "__instant__") {
        baseSeq = findSeq("standby") || findSeq(catSeqName) || sim.animData.sequences[0];
        planMode = "instant";
      } else if (srcSeqVal.startsWith("__hit_tail__:")) {
        const tgt = srcSeqVal.slice("__hit_tail__:".length);
        if (!tgt || tgt === "auto" || tgt === "native_moves") {
          const nativeMoves = findSeq(`moves_${sid}`);
          const isCleanNative = nativeMoves && !(nativeMoves.video_events && nativeMoves.video_events.length);
          baseSeq = isCleanNative ? nativeMoves : findSeq(catSeqName) || findSeq("attack") || findSeq("sa");
        } else {
          baseSeq = findSeq(tgt) || findSeq(catSeqName);
        }
        planMode = "hit_tail";
      } else {
        baseSeq = findSeq(srcSeqVal) || findSeq(catSeqName) || sim.animData.sequences[0];
        planMode = "full";
      }
      const frames = buildSeqFramePlan(baseSeq, {
        mode: planMode,
        overrideVideo: true,
        triggerFrame: d.triggerFrame || 0,
        videoSpec: d.videoSpec,
      });
      sim.phase = "playing_seq";
      sim.activeSeq = baseSeq;
      sim.activeFrames = frames;
      sim.frameCursor = 0;
      sim.frameAcc = 0;
      setStatus(`🎬 施放「${skill.name}」...`, "video");
      if (voicePath) {
        playVoiceUrl(audioUrlForLocalPath(voicePath), `技能语音：${voiceDisplayLabel(voicePath, skill.name)}`);
      }
      return;
    }

    // Otherwise check live moves_<sid> (which may contain live event_video_s<sid> or official moves!)
    const movesSeq = findSeq(`moves_${sid}`) || findSeq(catSeqName) || findSeq("attack") || findSeq("sa") || sim.animData.sequences[0];
    const frames = buildSeqFramePlan(movesSeq, { mode: "full", overrideVideo: false, skipVideo: sim.officialMode });
    sim.phase = "playing_seq";
    sim.activeSeq = movesSeq;
    sim.activeFrames = frames;
    sim.frameCursor = 0;
    sim.frameAcc = 0;
    setStatus(`⚔️ ${sim.officialMode ? "[官方原版] " : ""}施放「${skill.name}」(${movesSeq ? movesSeq.label || movesSeq.name : ""})`, "video");
    if (!sim.officialMode && voicePath) {
      playVoiceUrl(audioUrlForLocalPath(voicePath), `技能语音：${voiceDisplayLabel(voicePath, skill.name)}`);
    }
  }

  function triggerRawSeq(seqName) {
    if (sim.isSpine) {
      const anims = (sim.animData && sim.animData.animations) || [];
      const sp = anims.find((a) => a.name === seqName);
      if (!sp) return;
      stopAllMedia();
      sim.phase = "playing_seq";
      sim.spineHitFired = false;
      simSpine.playSpec(sp, false);
      setStatus(`🎞️ Spine 4.0 动作：${sp.label || sp.name}`);
      return;
    }
    const seq = findSeq(seqName);
    if (!seq) return;
    stopAllMedia();
    sim.phase = "playing_seq";
    sim.activeSeq = seq;
    sim.activeFrames = buildSeqFramePlan(seq, { mode: "full", skipVideo: true });
    sim.frameCursor = 0;
    sim.frameAcc = 0;
    setStatus(`🎞️ 纯模型动作（不播视频）：${seq.label || seq.name} (${seq.frame_count} 帧)`);
  }

  function renderFrameNow() {
    const canvas = el("sfx-sim-canvas");
    if (!canvas || !sim.animData || !sim.activeSeq || !sim.activeFrames.length) return;
    const item = sim.activeFrames[Math.min(sim.frameCursor, sim.activeFrames.length - 1)];
    const quads = sim.activeSeq.frames[item.idx] || [];
    const W = canvas.width;
    const H = canvas.height;
    const bounds = sim.animData.bounds || [-2, 0, 2, 4];
    const bw = Math.max(0.5, bounds[2] - bounds[0]);
    const bh = Math.max(0.5, bounds[3] - bounds[1]);
    const cx = (bounds[0] + bounds[2]) * 0.5;
    const cy = (bounds[1] + bounds[3]) * 0.5;
    const scale = Math.min((W * 0.52) / bw, (H * 0.68) / bh);
    // Position pet slightly left-of-center like in-game battle screen!
    const camX = W * 0.42 - cx * scale;
    const camY = H * 0.56 + cy * scale;

    if (sim.glRenderer && sim.glRenderer.ready) {
      sim.glRenderer.renderFrame(sim.animData, quads, scale, camX, camY);
    } else if (sim.ctx2d && sim.atlasImg) {
      const ctx = sim.ctx2d;
      ctx.clearRect(0, 0, W, H);
      const sx = (sim.atlasImg.naturalWidth || sim.atlasImg.width) / (sim.animData.tex_width || 2048);
      const sy = (sim.atlasImg.naturalHeight || sim.atlasImg.height) / (sim.animData.tex_height || 2048);
      for (const q of quads) {
        const sw = q[8], sh = q[9], alpha = q[10];
        if (Math.abs(sw) < 0.2 || Math.abs(sh) < 0.2 || alpha <= 0.004) continue;
        const v0x = q[0] * scale + camX, v0y = -q[1] * scale + camY;
        const v1x = q[2] * scale + camX, v1y = -q[3] * scale + camY;
        const v3x = q[4] * scale + camX, v3y = -q[5] * scale + camY;
        ctx.save();
        ctx.globalAlpha = Math.max(0, Math.min(1, alpha));
        ctx.transform((v1x - v0x) / sw, (v1y - v0y) / sw, (v0x - v3x) / sh, (v0y - v3y) / sh, v3x, v3y);
        ctx.drawImage(sim.atlasImg, q[6] * sx, q[7] * sy, sw * sx, sh * sy, 0, 0, sw, sh);
        ctx.restore();
      }
    }
  }

  function tick(ts) {
    if (!sim.open) return;
    sim.rafId = requestAnimationFrame(tick);
    if (!sim.lastTs) sim.lastTs = ts;
    const dt = Math.min(0.1, (ts - sim.lastTs) / 1000);
    sim.lastTs = ts;

    if (sim.phase === "playing_video") return;
    if (!sim.animData) return;
    if (sim.isSpine) {
      const spd = sim.phase === "idle" ? 1 : sim.battleSpeed;
      const finished = simSpine.update(dt * spd);
      if (sim.phase === "playing_seq") {
        if (!sim.spineHitFired && simSpine.curTime >= simSpine.curDuration * 0.52) {
          sim.spineHitFired = true;
          showDamagePopup();
          setStatus(`💥 命中触发伤害！`, "hit");
        }
        if (finished) {
          setStatus(`✅ Spine 4.0 演出完成 · 回归待机`, "done");
          enterStandby();
        }
      }
      return;
    }
    if (!sim.activeFrames.length) return;

    const baseFps = Number(sim.animData.fps || 24);
    const spd = sim.phase === "idle" ? 1 : sim.battleSpeed;
    sim.frameAcc += dt * baseFps * spd;

    while (sim.frameAcc >= 1) {
      sim.frameAcc -= 1;
      const curItem = sim.activeFrames[sim.frameCursor];
      if (sim.phase === "playing_seq" && curItem && curItem.vid) {
        renderFrameNow();
        startVideoOverlay(curItem.vid, sim.activeSeq, sim.activeFrames, sim.frameCursor + 1);
        return;
      }
      if (curItem && curItem.hit && sim.phase !== "idle") {
        showDamagePopup();
        setStatus(`💥 命中触发伤害！（帧 ${sim.frameCursor + 1}/${sim.activeFrames.length}）`, "hit");
      }
      if (curItem && curItem.end && sim.phase !== "idle") {
        setStatus(`✅ 演出完成（共 ${sim.activeFrames.length} 帧）· 回归待机`, "done");
        enterStandby();
        break;
      }
      sim.frameCursor++;
      if (sim.frameCursor >= sim.activeFrames.length) {
        if (sim.phase === "idle") {
          sim.frameCursor = 0;
        } else {
          enterStandby();
          break;
        }
      }
    }
    renderFrameNow();
  }

  function renderSkillBar() {
    const bar = el("sfx-sim-skill-bar");
    const seqStrip = el("sfx-sim-seq-strip");
    if (!bar || !sim.profile) return;

    const skills = sim.profile.skills || [];
    const fifth = skills.find((s) => s.is_fifth) || skills[0] || null;
    const picks = [];
    const used = new Set(fifth ? [fifth.id] : []);
    // Pick up to 1 attack, 1 sa, 1 cp, plus 1 more so user can test every voice slot!
    for (const wantCat of [1, 2, 4]) {
      const hit = skills.find((s) => !used.has(s.id) && Number(s.category) === wantCat);
      if (hit) {
        picks.push(hit);
        used.add(hit.id);
      }
    }
    for (const s of skills) {
      if (picks.length >= 4) break;
      if (!used.has(s.id)) {
        picks.push(s);
        used.add(s.id);
      }
    }

    const d = sim.draft || {};
    const hasAppear = Boolean(
      d.appearVoicePath || (sim.profile.installed_voices && sim.profile.installed_voices.appear)
    );

    function skillBadges(s) {
      const sid = Number(s.id);
      const catKey = CAT_SEQ[Number(s.category)] || "attack";
      const hasDraftVid =
        d.videoSpec && (!d.videoSkillId || Number(d.videoSkillId) === sid || (Number(d.videoSkillId) === 0 && s.is_fifth));
      const liveSeq = findSeq(`moves_${sid}`);
      const hasLiveVid = Boolean(
        (liveSeq && liveSeq.video_events && liveSeq.video_events.length) ||
          (sim.isSpine && s.is_fifth && sim.animData && sim.animData.video && sim.animData.video.cached)
      );
      const hasVoice = Boolean(
        (d.slotPaths && ((s.is_fifth && d.slotPaths.fifth) || d.slotPaths[catKey])) ||
          (sim.profile.installed_voices &&
            ((sim.profile.installed_voices.by_skill && sim.profile.installed_voices.by_skill[String(sid)]) ||
              (sim.profile.installed_voices.by_action && sim.profile.installed_voices.by_action[catKey])))
      );
      let out = "";
      if (hasDraftVid || hasLiveVid) out += '<span class="tag tag-skin" style="font-size:10px">🎬大招</span>';
      if (hasVoice) out += '<span class="tag tag-teal" style="font-size:10px">🎙️语音</span>';
      return out;
    }

    sim._barSkills = {};
    let html = `
      <button type="button" class="sim-skill-btn sim-appear-btn" onclick="battleSimPreview.triggerAppear()">
        <div style="font-weight:700;font-size:12.5px">🌟 登场演出</div>
        <div style="font-size:11px;opacity:.85">${hasAppear ? "🎙️ 含登场语音" : "原版出场"}</div>
      </button>`;
    if (fifth) {
      sim._barSkills[fifth.id] = fifth;
      html += `
        <button type="button" class="sim-skill-btn sim-fifth-btn" onclick="battleSimPreview.triggerSkillById(${fifth.id})">
          <div style="font-weight:800;font-size:13px">★ ${esc(fifth.name)}</div>
          <div style="font-size:11px;opacity:.9;display:flex;gap:4px;align-items:center;justify-content:center;flex-wrap:wrap">
            <span>${esc(fifth.category_label)} 威力${fifth.power}</span>${skillBadges(fifth)}
          </div>
        </button>`;
    }
    for (const s of picks) {
      sim._barSkills[s.id] = s;
      html += `
        <button type="button" class="sim-skill-btn" onclick="battleSimPreview.triggerSkillById(${s.id})">
          <div style="font-weight:700;font-size:12.5px">${CAT_ICON[s.category] || "⚡"} ${esc(s.name)}</div>
          <div style="font-size:11px;color:var(--text-sec);display:flex;gap:4px;align-items:center;justify-content:center;flex-wrap:wrap">
            <span>${esc(s.category_label)} 威力${s.power}</span>${skillBadges(s)}
          </div>
        </button>`;
    }
    // Also surface conditional follow-up attacks (add1 / add2 / add3, e.g. #4644 克雷弗德's two follow-ups!)
    const addSeqs = ((sim.animData && sim.animData.sequences) || []).filter((sq) => /^add\d+$/i.test(sq.name));
    for (const aq of addSeqs) {
      html += `
        <button type="button" class="sim-skill-btn" style="border-color:rgba(139,92,246,0.5)" onclick="battleSimPreview.triggerRawSeq('${esc(aq.name)}')">
          <div style="font-weight:700;font-size:12.5px">⚡ ${esc(aq.label || aq.name)}</div>
          <div style="font-size:11px;color:var(--text-sec)">条件追击演出（${aq.frame_count}帧）</div>
        </button>`;
    }
    bar.innerHTML = html;

    if (seqStrip && sim.isSpine && sim.animData && sim.animData.animations) {
      seqStrip.innerHTML =
        `<span style="font-size:11px;color:var(--text-sec)">Spine 4.0 全动作（含伴生合体）：</span>` +
        sim.animData.animations
          .map(
            (a) =>
              `<button type="button" class="btn btn-sm" style="padding:2px 8px;font-size:11px" onclick="battleSimPreview.triggerRawSeq('${esc(a.name)}')">${esc(a.label || a.name)}</button>`
          )
          .join("");
    } else if (seqStrip && sim.animData && sim.animData.sequences) {
      const stripLabel = sim.officialMode ? "官方原版动作（未改）：" : "当前包内纯动作（不播视频）：";
      seqStrip.innerHTML =
        `<span style="font-size:11px;color:var(--text-sec)">${stripLabel}</span>` +
        sim.animData.sequences
          .map(
            (s) =>
              `<button type="button" class="btn btn-sm" style="padding:2px 8px;font-size:11px" onclick="battleSimPreview.triggerRawSeq('${esc(s.name)}')">${esc(s.label || s.name)} (${s.frame_count}帧)</button>`
          )
          .join("");
    }
  }

  function setBattleSpeed(spd) {
    sim.battleSpeed = spd === 2 ? 2 : 1;
    const b1 = el("btn-sim-spd-1");
    const b2 = el("btn-sim-spd-2");
    if (b1) b1.className = "btn btn-sm " + (sim.battleSpeed === 1 ? "btn-primary" : "");
    if (b2) b2.className = "btn btn-sm " + (sim.battleSpeed === 2 ? "btn-primary" : "");
  }

  function _ensureSimPicker() {
    if (window.PetPicker && !window.PetPicker.get("sfx-sim-pid")) {
      window.PetPicker.attach("sfx-sim-pid", {
        mode: "single",
        emptyHint: "搜精灵名或序号，如 星光·艾欧丽娅 / 4911 / 1400588 / 2987",
        onSelectSingle: (item) => {
          if (item && item.id) open({ petId: String(item.id), draft: null, fromNav: true });
        },
      });
    }
  }

  function renderQuickChips() {
    const box = el("sfx-sim-quick-chips");
    if (!box) return;
    const entries = (window.STATE && window.STATE.skill_fx_entries) || [];
    const seen = new Set();
    const pets = [];
    for (const e of entries) {
      if (e.kind === "signboard_voice") continue;
      const pid = String(e.pet_id || "");
      if (!pid || seen.has(pid)) continue;
      seen.add(pid);
      pets.push({ pid, name: e.pet_name || `#${pid}`, kind: e.kind });
    }
    if (!pets.length) {
      box.innerHTML = '<span style="font-size:12px;color:var(--text-sec)">💡 在上方搜索任意精灵，或从「赛尔计划大招影院 / 技能大招与配音台」点「⚔️ 实机试演」直达！</span>';
      return;
    }
    box.innerHTML =
      '<span style="font-size:12px;color:var(--text-sec);align-self:center">已装大招/语音快捷切换：</span>' +
      pets
        .map(
          (p) =>
            `<button type="button" class="btn btn-sm ${p.pid === sim.petId ? "btn-primary" : ""}" onclick="battleSimPreview.open({petId:'${esc(p.pid)}'})">${p.kind === "skill_video" ? "🎬" : "🎙️"} #${esc(p.pid)} ${esc(p.name)}</button>`
        )
        .join("");
  }

  function loadFromPicker() {
    let pid = "";
    if (window.PetPicker && window.PetPicker.get("sfx-sim-pid")) {
      const ids = window.PetPicker.getIds("sfx-sim-pid");
      pid = ids[0] || "";
    } else {
      pid = String((el("sfx-sim-pid") && el("sfx-sim-pid").value) || "").trim().replace(/^#/, "");
    }
    if (!/^\d+$/.test(pid)) return toast("请先搜索并选择一只精灵或皮肤", true);
    open({ petId: pid, draft: null, fromNav: true });
  }

  function onPageOpen() {
    _ensureSimPicker();
    renderQuickChips();
    if (sim._opening) return;
    // If no pet loaded yet, auto-load first active video/voice pet for instant gratification!
    if (!sim.petId) {
      const entries = (window.STATE && window.STATE.skill_fx_entries) || [];
      const hit = entries.find((e) => e.kind === "skill_video" || e.kind === "pet_voice");
      if (hit && hit.pet_id) {
        open({ petId: String(hit.pet_id), draft: null, fromNav: true });
      }
    } else if (!sim.open) {
      // Resume animation loop when switching back to battlesim tab
      sim.open = true;
      sim.lastTs = 0;
      cancelAnimationFrame(sim.rafId);
      sim.rafId = requestAnimationFrame(tick);
    }
  }

  function onLeave() {
    sim.open = false;
    cancelAnimationFrame(sim.rafId);
    stopAllMedia();
  }

  function goBack() {
    const target = sim.returnPage || "skillfx";
    sim.returnPage = "";
    if (window.switchPage) window.switchPage(target);
  }

  function switchToLiveMode() {
    if (!sim.petId) return;
    open({ petId: sim.petId, draft: null, officialMode: false, fromNav: true });
  }

  function toggleOfficialBackup() {
    if (!sim.petId) return;
    open({ petId: sim.petId, draft: null, officialMode: !sim.officialMode, fromNav: true });
  }

  async function open(opts = {}) {
    const pid = String(opts.petId || "").trim();
    if (!/^\d+$/.test(pid)) return toast("请先选择要预览的精灵", true);

    const myGen = ++sim.loadGen;
    stopAllMedia();
    if (opts.returnPage) sim.returnPage = opts.returnPage;
    else if (opts.fromNav) sim.returnPage = "";

    sim.petId = pid;
    sim.draft = opts.draft || null;
    sim.officialMode = Boolean(opts.officialMode && !sim.draft);
    sim.animData = null;
    sim.atlasImg = null;
    sim.profile = null;
    sim.lastTs = 0;
    setBattleSpeed(opts.battleSpeed === 2 ? 2 : 1);

    // Switch to the dedicated full-page sidebar tab!
    const pageEl = el("page-battlesim");
    if (pageEl && !pageEl.classList.contains("active") && typeof window.switchPage === "function") {
      sim._opening = true;
      try { window.switchPage("battlesim"); } finally { sim._opening = false; }
    }
    sim.open = true;
    _ensureSimPicker();
    if (el("sfx-sim-pid")) {
      el("sfx-sim-pid").value = pid;
    }
    renderQuickChips();

    const backBtn = el("btn-sim-back");
    if (backBtn) backBtn.style.display = sim.returnPage ? "inline-flex" : "none";
    const toLiveBtn = el("btn-sim-to-live");
    if (toLiveBtn) toLiveBtn.style.display = sim.draft ? "inline-flex" : "none";
    const offBtn = el("btn-sim-official");
    if (offBtn) offBtn.style.display = "none";

    if (el("sfx-sim-title")) {
      el("sfx-sim-title").textContent = `⚔️ 技能实机演出预览台 · 正在加载 #${pid}...`;
    }
    if (el("sfx-sim-mode-badge")) {
      el("sfx-sim-mode-badge").textContent = sim.draft
        ? "🧪 试演未写入配置（不改游戏）"
        : sim.officialMode
        ? "📜 官方原版对比（未改原包）"
        : "🟢 预览游戏当前已生效效果";
    }
    if (el("sfx-sim-skill-bar")) {
      el("sfx-sim-skill-bar").innerHTML = '<div style="font-size:12.5px;color:var(--text-sec);padding:8px"><span class="btn-spin"></span>正在加载精灵 4K 骨骼模型与技能数据...</div>';
    }
    setStatus("正在加载精灵 4K 骨骼模型...");

    // Resize canvas after page is visible
    await new Promise((r) => requestAnimationFrame(r));
    const canvas = el("sfx-sim-canvas");
    if (canvas) {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(2, Math.max(1.5, window.devicePixelRatio || 1));
      canvas.width = Math.max(760, Math.round((rect.width || 820) * dpr));
      canvas.height = Math.max(420, Math.round((rect.height || 450) * dpr));
      if (!sim.glRenderer && window.PetAnimHD && window.PetAnimHD.FTRuntimeWebGLRenderer) {
        sim.glRenderer = new window.PetAnimHD.FTRuntimeWebGLRenderer(canvas);
      }
      if (!sim.glRenderer || !sim.glRenderer.ready) {
        sim.ctx2d = canvas.getContext("2d");
      }
    }

    try {
      const [profile, animData] = await Promise.all([
        api("skill_fx_preview_profile", { pet_id: pid }),
        api("pet_anim_data", { pid, official_backup: sim.officialMode }),
      ]);
      if (!sim.open || myGen !== sim.loadGen) return;
      sim.profile = profile;
      sim.petName = profile.pet_name || `#${pid}`;
      if (offBtn && profile.has_official_backup && !sim.draft) {
        offBtn.style.display = "inline-flex";
        offBtn.textContent = sim.officialMode ? "🟢 切回已生效修改版" : "📜 切看官方原版动作";
        offBtn.className = "btn btn-sm " + (sim.officialMode ? "btn-teal" : "");
      }
      if (el("sfx-sim-title")) {
        el("sfx-sim-title").textContent = `⚔️ 实机技能演出预览台 · #${pid} ${sim.petName}`;
      }

      sim.isSpine = false;
      const ftCanvas = el("sfx-sim-canvas");
      const spCanvas = el("sfx-sim-spine-canvas");

      if (animData && animData.supported && animData.kind === "SPINE4") {
        sim.animData = animData;
        sim.isSpine = true;
        if (ftCanvas) ftCanvas.style.display = "none";
        if (spCanvas) {
          spCanvas.style.display = "block";
          const rect = spCanvas.getBoundingClientRect();
          const dpr = Math.min(1.5, Math.max(1, window.devicePixelRatio || 1));
          spCanvas.width = Math.max(760, Math.round((rect.width || 820) * dpr));
          spCanvas.height = Math.max(420, Math.round((rect.height || 450) * dpr));
        }
        const okSp = await simSpine.load(animData);
        if (!okSp || !sim.open || myGen !== sim.loadGen) return;
        renderSkillBar();
        enterStandby();
        cancelAnimationFrame(sim.rafId);
        sim.lastTs = 0;
        sim.rafId = requestAnimationFrame(tick);
        if (opts.autoTriggerSkillId !== undefined && opts.autoTriggerSkillId !== null) {
          const targetSid = Number(opts.autoTriggerSkillId || 0);
          const sk =
            (targetSid > 0 && (profile.skills || []).find((s) => Number(s.id) === targetSid)) ||
            (profile.skills || []).find((s) => s.is_fifth) ||
            (profile.skills || [])[0];
          if (sk) setTimeout(() => { if (sim.open) triggerSkill(sk); }, 260);
        }
        return;
      }

      if (spCanvas) spCanvas.style.display = "none";
      if (ftCanvas) ftCanvas.style.display = "block";

      if (!animData || !animData.supported || animData.kind !== "FTRUNTIME") {
        setStatus("当前精灵暂不支持本地模型渲染（仅支持大招视频与语音试播）");
        renderSkillBar();
        if (opts.autoTriggerSkillId) {
          const sk = (profile.skills || []).find((s) => Number(s.id) === Number(opts.autoTriggerSkillId)) || (profile.skills || [])[0];
          if (sk && sim.draft && sim.draft.videoSpec) {
            startVideoOverlay(sim.draft.videoSpec, null, [], 0);
          }
        }
        return;
      }

      sim.animData = animData;
      // Load atlas PNG (2048px is plenty crisp for the battle stage and decodes 4x faster than 8K!)
      const img = new Image();
      img.crossOrigin = "anonymous";
      await new Promise((resolve, reject) => {
        img.onload = resolve;
        img.onerror = () => reject(new Error("精灵贴图加载失败"));
        img.src = `/api/pet_atlas/${encodeURIComponent(pid)}?mode=live&max_dim=2048&_t=${Date.now()}`;
      });
      if (!sim.open || myGen !== sim.loadGen) return;
      sim.atlasImg = img;
      if (sim.glRenderer && sim.glRenderer.ready) {
        sim.glRenderer.uploadAtlas(img);
      }

      renderSkillBar();
      enterStandby();
      cancelAnimationFrame(sim.rafId);
      sim.rafId = requestAnimationFrame(tick);

      // Optional auto-trigger (e.g. from SeerPlan modal "⚔️ 实机试演" button!)
      if (opts.autoTriggerSkillId !== undefined && opts.autoTriggerSkillId !== null) {
        const targetSid = Number(opts.autoTriggerSkillId || 0);
        const sk =
          (targetSid > 0 && (profile.skills || []).find((s) => Number(s.id) === targetSid)) ||
          (profile.skills || []).find((s) => s.is_fifth) ||
          (profile.skills || [])[0];
        if (sk) {
          setTimeout(() => {
            if (sim.open) triggerSkill(sk);
          }, 260);
        }
      }
    } catch (e) {
      setStatus(`加载失败：${e.message}`);
      toast(`实机预览加载失败：${e.message}`, true);
    }
  }

  function close() {
    onLeave();
  }

  function triggerSkillById(sid) {
    const sk = sim._barSkills && sim._barSkills[sid];
    if (sk) triggerSkill(sk);
  }

  return {
    open,
    close,
    onPageOpen,
    onLeave,
    loadFromPicker,
    goBack,
    switchToLiveMode,
    toggleOfficialBackup,
    setBattleSpeed,
    triggerAppear,
    triggerSkillById,
    triggerRawSeq,
  };
})();
