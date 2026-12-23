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

  function findSeq(name) {
    const seqs = (sim.animData && sim.animData.sequences) || [];
    return seqs.find((s) => s.name === name) || null;
  }

  function enterStandby() {
    sim.phase = "idle";
    sim.pendingAfterVideo = null;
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
    const seq = findSeq("appear") || findSeq("standby") || ((sim.animData.sequences || [])[0]);
    const appearPath =
      (sim.draft && sim.draft.appearVoicePath) ||
      (sim.profile && sim.profile.installed_voices && sim.profile.installed_voices.appear) ||
      "";
    if (!sim.officialMode && appearPath) {
      playVoiceUrl(audioUrlForLocalPath(appearPath), `登场语音：${voiceDisplayLabel(appearPath, "已生效登场语音")}`);
    }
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
    if (!sim.animData || !sim.activeFrames.length) return;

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
      const hasLiveVid = Boolean(liveSeq && liveSeq.video_events && liveSeq.video_events.length);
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

    if (seqStrip && sim.animData && sim.animData.sequences) {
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

      if (!animData || !animData.supported || animData.kind !== "FTRUNTIME") {
        setStatus("当前精灵非传统 FTRuntime 模型（仅支持大招视频与语音试播）");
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
