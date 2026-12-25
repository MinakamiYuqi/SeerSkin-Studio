/* Skill Exclusive Actions, Voiced Video Ultimates & 5-Slot Auditionable Pet Voice Studio */
window.skillFxStudio = (function () {
  const el = (id) => document.getElementById(id);

  const SLOT_DEFS = [
    { key: "appear", icon: "🌟", title: "登场语音", hint: "精灵上场瞬间自动播放（原生内置在模型包）", cat: 0 },
    { key: "attack", icon: "⚔️", title: "物攻技能语音", hint: "绑定该精灵全部独占物攻技能", cat: 1 },
    { key: "sa", icon: "✨", title: "特攻技能语音", hint: "绑定该精灵全部独占特攻技能", cat: 2 },
    { key: "cp", icon: "🛡️", title: "属性技能语音", hint: "绑定该精灵全部独占属性技能", cat: 4 },
    { key: "fifth", icon: "★", title: "第五技能单独覆盖（可选）", hint: "留空则跟随第五技能所属分类；选定则优先播这句", cat: 99 },
  ];

  const ACT_CN = {
    appear: "登场",
    attack: "物攻",
    sa: "特攻",
    cp: "属性",
    fifth: "第五",
  };

  const SEQ_CN = {
    attack: "物攻动作",
    sa: "特攻动作",
    cp: "属性动作",
    appear: "登场动作",
    standby: "待机动作",
    hited: "受击动作",
    transform: "变形动作",
  };

  function seqLabel(name) {
    const n = String(name || "");
    if (SEQ_CN[n]) return SEQ_CN[n];
    if (n.startsWith("moves_")) return `专属动作 (${n})`;
    return `额外动作 (${n})`;
  }

  function catToSeqName(cat) {
    const c = Number(cat || 0);
    if (c === 1) return "attack";
    if (c === 2) return "sa";
    if (c === 4) return "cp";
    return "";
  }

  function buildVideoAfterOptions(sequences, selectedSkill) {
    const matchSeq = selectedSkill ? catToSeqName(selectedSkill.category) : "";
    const matchCn = matchSeq ? SEQ_CN[matchSeq] : "物攻/特攻";
    const opts = [
      `<option value="__hit_tail__:auto">🎯 衔接命中收尾（优先原版专属第五 / 自动匹配${esc(matchCn)} · 推荐）</option>`,
      `<option value="__instant__">⚡ 极速出伤害（视频完秒出伤害，不播收招）</option>`,
    ];
    const combatSeqs = (sequences || []).filter((s) => {
      const n = String(s.name || "");
      return n && n !== "standby" && n !== "hited" && !n.startsWith("moves_");
    });
    for (const s of combatSeqs) {
      const cn = seqLabel(s.name);
      const star = s.name === matchSeq ? " ★匹配技能" : "";
      opts.push(`<option value="__hit_tail__:${esc(s.name)}">🎯 仅播${esc(cn)}收尾（跳过前摇）${star}</option>`);
    }
    for (const s of combatSeqs) {
      const cn = seqLabel(s.name);
      const star = s.name === matchSeq ? " ★匹配技能" : "";
      opts.push(`<option value="${esc(s.name)}">🎬 完整${esc(cn)}（${s.frames} 帧 · 含前摇）${star}</option>`);
    }
    return opts.join("");
  }

  const state = {
    loaded: false,
    fxState: null,
    petInfo: null,
    swfVoices: [],
    selectedSwfPresetIdx: "",
    slotPaths: { appear: "", attack: "", sa: "", cp: "", fifth: "" },
    playingPath: "",
    audioEl: null,
    innerPane: "voice",
    stTargets: [],
    seerPlanData: null,
    activeSpItem: null,
    signboardData: null,
    spPetInfo: null,
  };

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function withBtnBusy(btnId, busyText, fn) {
    const btn = el(btnId);
    if (btn && btn.dataset.busy === "1") return;
    const origHtml = btn ? btn.innerHTML : "";
    if (btn) {
      btn.dataset.busy = "1";
      btn.disabled = true;
      btn.innerHTML = `<span class="btn-spin"></span>${esc(busyText)}`;
    }
    try {
      return await fn();
    } finally {
      if (btn) {
        btn.dataset.busy = "0";
        btn.disabled = false;
        btn.innerHTML = origHtml;
      }
    }
  }

  function basename(p) {
    return String(p || "").split(/[\\/]/).pop() || "";
  }

  function joinPath(dir, fn) {
    if (!dir || !fn) return "";
    const sep = dir.includes("/") && !dir.includes("\\") ? "/" : "\\";
    return dir.replace(/[\\/]+$/, "") + sep + fn;
  }

  function stopPreview() {
    if (state.audioEl) {
      const old = state.audioEl;
      state.audioEl = null;
      try {
        old.onended = null;
        old.onerror = null;
        old.pause();
        old.removeAttribute("src");
      } catch (_) {}
    }
    state.playingPath = "";
    renderVoiceSlots();
  }

  function playAudioPath(filePath) {
    const p = String(filePath || "").trim();
    if (!p) return toast("当前槽位还没有选择音频", true);
    if (state.playingPath === p) {
      stopPreview();
      return;
    }
    stopPreview();
    const aud = new Audio(`/api/skill_fx/audio_preview?path=${encodeURIComponent(p)}&_t=${Date.now()}`);
    state.audioEl = aud;
    state.playingPath = p;
    renderVoiceSlots();
    aud.onended = () => {
      if (state.audioEl !== aud) return;
      state.audioEl = null;
      state.playingPath = "";
      renderVoiceSlots();
    };
    aud.onerror = () => {
      if (state.audioEl !== aud) return;
      state.audioEl = null;
      state.playingPath = "";
      renderVoiceSlots();
      toast("音频试听失败，请确认文件存在且格式受支持", true);
    };
    aud.play().catch((err) => {
      if (state.audioEl !== aud) return;
      state.audioEl = null;
      state.playingPath = "";
      renderVoiceSlots();
      toast(`试听播放失败：${err.message}`, true);
    });
  }

  function _ensurePetPicker(id, emptyHint, onChange) {
    if (window.PetPicker && !window.PetPicker.get(id)) {
      window.PetPicker.attach(id, {
        mode: "single",
        emptyHint,
        onChange,
      });
    }
  }

  async function onSeerPlanPageOpen() {
    await Promise.all([
      loadSeerPlanTheater(),
      state.fxState ? Promise.resolve() : refreshState(),
    ]);
  }

  async function onSkillFxPageOpen() {
    _ensurePetPicker("sfx-pid", "搜索目标精灵（如 重生之翼 / 2987 / 3740 / 4765）", () => loadPetSkills());
    await Promise.all([refreshState(), loadStTargets()]);
    renderVoiceSlots();
  }

  async function onSignboardPageOpen() {
    _ensurePetPicker("sfx-sb-pid", "搜索看板精灵（如 重生之翼 / 4853 / 4586）");
    await loadSignboardList();
  }

  async function onTabOpen() {
    await onSkillFxPageOpen();
  }

  function switchInnerPane(pane) {
    if (pane === "seerplan" && window.switchPage) window.switchPage("seerplan");
    else if (pane === "signboard" && window.switchPage) window.switchPage("signboard");
    else if (window.switchPage) window.switchPage("skillfx");
  }

  function syncMainState(res) {
    if (res && res.state && typeof window.renderState === "function") {
      window.renderState(res.state);
    }
  }

  function syncAudioFromMainState(va) {
    if (!va) return;
    if (!state.fxState) state.fxState = {};
    state.fxState.battle_video_audio = va;
    renderAudioBanner();
  }

  function playUrlAudio(url, keyTag) {
    if (state.playingPath === keyTag) {
      stopPreview();
      return;
    }
    stopPreview();
    const aud = new Audio(`${url}${url.includes("?") ? "&" : "?"}_t=${Date.now()}`);
    state.audioEl = aud;
    state.playingPath = keyTag;
    renderVoiceSlots();
    aud.onended = () => {
      if (state.audioEl !== aud) return;
      state.audioEl = null;
      state.playingPath = "";
      renderVoiceSlots();
    };
    aud.onerror = () => {
      if (state.audioEl !== aud) return;
      state.audioEl = null;
      state.playingPath = "";
      renderVoiceSlots();
      toast("语音试听失败，请确认资源存在", true);
    };
    aud.play().catch((err) => {
      if (state.audioEl !== aud) return;
      state.audioEl = null;
      state.playingPath = "";
      renderVoiceSlots();
      toast(`试听播放失败：${err.message}`, true);
    });
  }

  async function refreshState() {
    try {
      const res = await api("skill_fx_state", {});
      state.fxState = res;
      state.swfVoices = res.swf_voices || [];
      state.loaded = true;
      renderAudioBanner();
      renderSwfVoiceQuickPicker();
      renderVoiceSlots();
      renderEntries();
    } catch (e) {
      toast(e.message, true);
    }
  }

  function renderAudioBanner() {
    const va = (state.fxState && state.fxState.battle_video_audio) || {};
    const on = !!va.enabled;
    for (const bid of ["sfx-video-audio-badge", "sfx-sp-video-audio-badge"]) {
      const badge = el(bid);
      if (badge) {
        badge.textContent = on ? "🔊 已开启（Direct 直出声音）" : "🔇 官方默认静音（None）";
        badge.className = "tag " + (on ? "tag-teal" : "");
      }
    }
    for (const tid of ["btn-sfx-toggle-audio", "btn-sfx-sp-toggle-audio"]) {
      const btn = el(tid);
      if (btn) {
        btn.textContent = on ? "🔇 还原官方静音" : "🔊 一键开启战斗视频声音";
        btn.className = "btn btn-sm " + (on ? "" : "btn-primary");
      }
    }
  }

  function renderSwfVoiceQuickPicker() {
    const sel = el("sfx-swf-voice-preset");
    if (!sel) return;
    const list = state.swfVoices || [];
    if (!list.length) {
      sel.innerHTML = '<option value="">（暂无已编译含语音 SWF；可先在 SWF 页转换如重生子翼）</option>';
      return;
    }
    sel.innerHTML =
      '<option value="">-- 选择已编译 SWF 语音包一键填充并试听 --</option>' +
      list
        .map((it, idx) => {
          const acts = Object.keys(it.voices || {})
            .map((k) => `${ACT_CN[k] || k}(${it.voices[k].duration}s)`)
            .join(" / ");
          return `<option value="${idx}"${String(idx) === String(state.selectedSwfPresetIdx) ? " selected" : ""}>${esc(it.name)}：${esc(acts)}</option>`;
        })
        .join("");
  }

  function applySwfVoicePreset() {
    const sel = el("sfx-swf-voice-preset");
    if (!sel) return;
    state.selectedSwfPresetIdx = sel.value;
    if (sel.value === "") return;
    const item = state.swfVoices[Number(sel.value)];
    if (!item) return;
    const vs = item.voices || {};
    const baseDir = item.audio_dir || "";
    state.slotPaths.appear = vs.appear ? joinPath(baseDir, vs.appear.wav_filename) : "";
    state.slotPaths.attack = vs.attack ? joinPath(baseDir, vs.attack.wav_filename) : "";
    state.slotPaths.sa = vs.sa ? joinPath(baseDir, vs.sa.wav_filename) : "";
    state.slotPaths.cp = vs.cp ? joinPath(baseDir, vs.cp.wav_filename) : "";
    state.slotPaths.fifth = "";
    renderVoiceSlots();
    toast(`已填充「${item.name}」全部语音！点每行右侧「▶️ 试听」即可听清每句台词，也可自由调换！`);
  }

  function getSelectedPid() {
    if (window.PetPicker) {
      const ids = window.PetPicker.getIds("sfx-pid");
      if (ids.length) return ids[0];
    }
    return String((el("sfx-pid") && el("sfx-pid").value) || "").trim();
  }

  async function loadPetSkills() {
    const pid = getSelectedPid();
    if (!/^\d+$/.test(pid)) return;
    try {
      const info = await api("skill_fx_pet_skills", { pet_id: pid });
      state.petInfo = info;
      renderPetSkills(info);
      renderVoiceSlots();
    } catch (e) {
      toast(e.message, true);
    }
  }

  function getExclusiveSkillsForSlot(slotKey) {
    const info = state.petInfo;
    if (!info || !info.skills) return [];
    const excl = info.skills.filter((s) => s.is_fifth || Number(s.owners ?? 99) <= 4);
    const pool = excl.length ? excl : info.skills.slice(0, 4);
    if (slotKey === "fifth") return pool.filter((s) => s.is_fifth);
    const catMap = { attack: 1, sa: 2, cp: 4 };
    const wantCat = catMap[slotKey];
    if (!wantCat) return [];
    return pool.filter((s) => {
      if (s.is_fifth && state.slotPaths.fifth) return false; // overridden by fifth slot
      return Number(s.category) === wantCat;
    });
  }

  function getAllSwfVoiceChoices() {
    const out = [];
    for (const sw of state.swfVoices || []) {
      for (const [k, v] of Object.entries(sw.voices || {})) {
        const fp = joinPath(sw.audio_dir, v.wav_filename);
        out.push({
          label: `${sw.name} · ${ACT_CN[k] || k} (${v.duration}s · ${v.wav_filename})`,
          path: fp,
        });
      }
    }
    return out;
  }

  function renderVoiceSlots() {
    const box = el("sfx-voice-slots");
    if (!box) return;
    const swfChoices = getAllSwfVoiceChoices();

    box.innerHTML = SLOT_DEFS.map((sd) => {
      const curPath = state.slotPaths[sd.key] || "";
      const isPlaying = !!curPath && state.playingPath === curPath;
      let targetSkillsHtml = `<span style="color:var(--text-sec)">${esc(sd.hint)}</span>`;
      if (sd.key !== "appear" && state.petInfo) {
        const list = getExclusiveSkillsForSlot(sd.key);
        if (list.length) {
          targetSkillsHtml =
            `<span style="color:var(--teal);font-weight:600">将绑定 (${list.length} 招)：</span>` +
            list.map((s) => `<span style="display:inline-block;padding:1px 6px;border-radius:6px;background:var(--bg);border:1px solid var(--border);margin:2px 4px 0 0;font-size:11px">${s.is_fifth ? "★" : ""}#${s.id} ${esc(s.name)}</span>`).join("");
        } else {
          targetSkillsHtml = `<span style="color:var(--text-sec)">${sd.key === "fifth" ? "（留空则按第五技能分类走，选音频可单独覆盖第五）" : "（当前精灵无此类独占技能）"}</span>`;
        }
      }

      const quickSelHtml = swfChoices.length
        ? `<select class="input" style="padding:4px 8px;font-size:11.5px;max-width:210px" onchange="skillFxStudio.setSlotPath('${sd.key}', this.value)">
             <option value="">切换 SWF 语音...</option>
             ${swfChoices.map((c) => `<option value="${esc(c.path)}"${c.path === curPath ? " selected" : ""}>${esc(c.label)}</option>`).join("")}
           </select>`
        : "";

      return `
        <div style="padding:9px 11px;border-radius:10px;background:var(--bg-card);border:1px solid ${curPath ? "rgba(20,184,166,0.45)" : "var(--border)"}">
          <div class="row" style="justify-content:space-between;gap:8px;flex-wrap:wrap;margin-bottom:5px">
            <div style="font-size:12.5px;font-weight:700;color:var(--text)">
              ${sd.icon} ${esc(sd.title)}
              <span style="font-weight:500;font-size:11.5px;color:${curPath ? "var(--teal)" : "var(--text-sec)"};margin-left:6px">
                ${curPath ? `🎵 ${esc(basename(curPath))}` : "（未设置）"}
              </span>
            </div>
            <div class="row" style="gap:5px;flex-wrap:wrap">
              ${quickSelHtml}
              <button class="btn btn-sm ${isPlaying ? "btn-primary" : "btn-teal"}" type="button" ${curPath ? "" : "disabled"} onclick="skillFxStudio.playAudioPath(skillFxStudio.getSlotPath('${sd.key}'))">
                ${isPlaying ? "⏹ 停止" : "▶️ 试听"}
              </button>
              <button class="btn btn-sm" type="button" onclick="skillFxStudio.pickSlotAudio('${sd.key}')">📁 本地选</button>
              ${curPath ? `<button class="btn btn-sm" type="button" onclick="skillFxStudio.setSlotPath('${sd.key}','')">✕</button>` : ""}
            </div>
          </div>
          <div style="font-size:11.5px;line-height:1.5">${targetSkillsHtml}</div>
        </div>`;
    }).join("");
  }

  function getSlotPath(slotKey) {
    return state.slotPaths[slotKey] || "";
  }

  function setSlotPath(slotKey, filePath) {
    state.slotPaths[slotKey] = String(filePath || "").trim();
    renderVoiceSlots();
  }

  async function pickSlotAudio(slotKey) {
    try {
      const res = window.StudioUpload
        ? await window.StudioUpload.pickFile({ kind: "audio", useSkillFxPicker: true, title: "🔊 选择精灵技能 / 登场语音文件" })
        : await api("skill_fx_pick_file", { kind: "audio" });
      if (res && res.path) {
        state.slotPaths[slotKey] = res.path;
        renderVoiceSlots();
      }
    } catch (e) {
      toast(e.message, true);
    }
  }

  function renderPetSkills(info) {
    const sum = el("sfx-pet-summary");
    if (sum) {
      const seqNames = (info.sequences || []).map((s) => `${seqLabel(s.name)}(${s.frames}帧)`).join("、") || "无";
      const fifth = (info.fifth_skill_ids || []).join(", ") || "无";
      sum.innerHTML =
        `<b>#${esc(info.pet_id)} ${esc(info.pet_name)}</b> · 第五技能ID：<code>${esc(fifth)}</code> · ` +
        `出场语音：<b>${info.has_appear_voice ? "🔊 已内置" : "无"}</b><br/>` +
        `<span style="color:var(--text-sec)">当前模型动作序列：${esc(seqNames)}</span>`;
    }

    const skillOpts = (info.skills || [])
      .map((s) => {
        const tag = s.is_fifth ? "★第五" : s.is_extra ? "专属" : "习得";
        const mv = s.has_moves_seq ? " [已有moves]" : "";
        return `<option value="${s.id}">[${tag}] #${s.id} ${esc(s.name)}（${esc(s.category_label)} 威力${s.power}）${mv}</option>`;
      })
      .join("");
    const fallbackOpt = '<option value="">（无技能数据，可在右侧手填技能 ID）</option>';

    for (const selId of ["sfx-vid-skill-sel", "sfx-act-skill-sel"]) {
      const sel = el(selId);
      if (sel) {
        sel.innerHTML = skillOpts || fallbackOpt;
        if (info.skills && info.skills.length) {
          sel.value = String(info.skills[0].id);
        }
      }
    }
    syncSkillInput("sfx-vid-skill-sel", "sfx-vid-skill-id");
    syncSkillInput("sfx-act-skill-sel", "sfx-act-skill-id");

    const firstSkill = (info.skills || [])[0] || null;
    const vidSeqSel = el("sfx-vid-base-seq");
    if (vidSeqSel) {
      vidSeqSel.innerHTML = buildVideoAfterOptions(info.sequences || [], firstSkill);
      vidSeqSel.value = "__hit_tail__:auto";
    }
    const actSeqSel = el("sfx-act-src-seq");
    if (actSeqSel && (info.sequences || []).length) {
      actSeqSel.innerHTML = (info.sequences || [])
        .map((s) => `<option value="${esc(s.name)}">${esc(seqLabel(s.name))}（${s.frames} 帧）</option>`)
        .join("");
      const prefName = catToSeqName(firstSkill && firstSkill.category) || "attack";
      const pref = (info.sequences || []).find((x) => x.name === prefName) || (info.sequences || []).find((x) => x.name === "sa") || info.sequences[0];
      if (pref) actSeqSel.value = pref.name;
    }
  }

  function syncSkillInput(selId, inpId) {
    const sel = el(selId);
    const inp = el(inpId);
    if (sel && inp && sel.value) inp.value = sel.value;
    const sid = Number((sel && sel.value) || 0);
    if (selId === "sfx-vid-skill-sel" && state.petInfo) {
      const sk = (state.petInfo.skills || []).find((x) => Number(x.id) === sid) || null;
      const vidSeqSel = el("sfx-vid-base-seq");
      if (vidSeqSel) {
        const cur = vidSeqSel.value || "__hit_tail__:auto";
        vidSeqSel.innerHTML = buildVideoAfterOptions(state.petInfo.sequences || [], sk);
        if ([...vidSeqSel.options].some((o) => o.value === cur)) vidSeqSel.value = cur;
      }
    } else if (selId === "sfx-sp-bind-skill-sel" && state.spPetInfo) {
      const sk = (state.spPetInfo.skills || []).find((x) => Number(x.id) === sid) || null;
      const spSeqSel = el("sfx-sp-bind-seq");
      if (spSeqSel) {
        const cur = spSeqSel.value || "__hit_tail__:auto";
        spSeqSel.innerHTML = buildVideoAfterOptions(state.spPetInfo.sequences || [], sk);
        if ([...spSeqSel.options].some((o) => o.value === cur)) spSeqSel.value = cur;
      }
    }
  }

  async function toggleVideoAudio() {
    const va = (state.fxState && state.fxState.battle_video_audio) || {};
    const target = !va.enabled;
    try {
      const res = await api("skill_fx_toggle_video_audio", { enabled: target });
      state.fxState = res.skill_fx;
      renderAudioBanner();
      syncMainState(res);
      toast(target ? "已开启战斗视频直出声音（game_ui_battle -> Direct），重启游戏生效！" : "已还原官方静音设置！");
    } catch (e) {
      toast(e.message, true);
    }
    pollLogs();
  }

  async function pickFile(kind, inputId) {
    try {
      const res = window.StudioUpload
        ? await window.StudioUpload.pickFile({ kind, useSkillFxPicker: true })
        : await api("skill_fx_pick_file", { kind });
      if (res && res.path && el(inputId)) {
        el(inputId).value = res.path;
      }
    } catch (e) {
      toast(e.message, true);
    }
  }

  async function installSkillVideo() {
    const pid = getSelectedPid();
    const sid = Number((el("sfx-vid-skill-id") && el("sfx-vid-skill-id").value) || 0);
    const mp4Path = String((el("sfx-vid-mp4-path") && el("sfx-vid-mp4-path").value) || "").trim();
    const srcSeq = String((el("sfx-vid-base-seq") && el("sfx-vid-base-seq").value) || "__hit_tail__:auto");
    const trig = Number((el("sfx-vid-trig-frame") && el("sfx-vid-trig-frame").value) || 0);
    const enableAudio = el("sfx-vid-auto-audio") ? el("sfx-vid-auto-audio").checked : true;
    if (!/^\d+$/.test(pid)) return toast("请先选择目标精灵", true);
    if (!sid) return toast("请选择或输入要绑定的技能 ID", true);
    if (!mp4Path) return toast("请选择本地高清 MP4 视频文件", true);
    await withBtnBusy("btn-sfx-install-vid", "正在打包并写入大招...", async () => {
      try {
        const res = await api("skill_fx_install_video", {
          pet_id: pid,
          skill_id: sid,
          mp4_path: mp4Path,
          source_seq: srcSeq,
          trigger_frame: trig,
          enable_audio: enableAudio,
        });
        state.fxState = res.skill_fx;
        renderAudioBanner();
        renderEntries();
        syncMainState(res);
        await loadPetSkills();
        toast(`已成功为 #${pid} 技能 #${sid} 绑定视频大招，重启游戏生效！`);
      } catch (e) {
        toast(e.message, true);
      }
      pollLogs();
    });
  }

  async function installMultiVoicePack() {
    const pid = getSelectedPid();
    if (!/^\d+$/.test(pid)) return toast("请先在上方选择目标精灵", true);
    const sp = state.slotPaths;
    if (!sp.appear && !sp.attack && !sp.sa && !sp.cp && !sp.fifth) {
      return toast("请至少为一个槽位选择语音（可先在上方一键套用 SWF 语音包）", true);
    }
    const speedGuard = Number((el("sfx-voice-speed-guard") && el("sfx-voice-speed-guard").value) || 2.0);
    const trimSilence = el("sfx-voice-trim") ? el("sfx-voice-trim").checked : true;
    const battleOnlyAppear = el("sfx-voice-battle-only") ? el("sfx-voice-battle-only").checked : true;
    await withBtnBusy("btn-sfx-install-multi-voice", "正在编解码并写入语音...", async () => {
      try {
        const res = await api("skill_fx_install_multi_voice", {
          pet_id: pid,
          appear_audio_path: sp.appear || "",
          attack_audio_path: sp.attack || "",
          sa_audio_path: sp.sa || "",
          cp_audio_path: sp.cp || "",
          fifth_audio_path: sp.fifth || "",
          speed_guard: speedGuard,
          trim_silence: trimSilence,
          battle_only_appear: battleOnlyAppear,
        });
        state.fxState = res.skill_fx;
        renderEntries();
        syncMainState(res);
        await loadPetSkills();
        const boundCnt = ((res.result && res.result.skill_voice && res.result.skill_voice.bound_skills) || []).length;
        toast(`已为 #${pid} 写入原生语音（${res.result.has_appear_voice ? "含登场语音 + " : ""}${boundCnt} 个技能已配音），重启游戏生效！`);
      } catch (e) {
        toast(e.message, true);
      }
      pollLogs();
    });
  }

  async function bindSkillAction() {
    const pid = getSelectedPid();
    const sid = Number((el("sfx-act-skill-id") && el("sfx-act-skill-id").value) || 0);
    const srcSeq = String((el("sfx-act-src-seq") && el("sfx-act-src-seq").value) || "").trim();
    const extraRaw = String((el("sfx-act-extra-seqs") && el("sfx-act-extra-seqs").value) || "").trim();
    const extraSeqs = extraRaw ? extraRaw.split(/[\s,，]+/).filter(Boolean) : [];
    if (!/^\d+$/.test(pid)) return toast("请先选择目标精灵", true);
    if (!sid) return toast("请选择或输入技能 ID", true);
    if (!srcSeq) return toast("请选择源动作序列", true);
    await withBtnBusy("btn-sfx-bind-action", "正在写入动作改绑...", async () => {
      try {
        const res = await api("skill_fx_bind_action", {
          pet_id: pid,
          skill_id: sid,
          source_seq: srcSeq,
          extra_seqs: extraSeqs,
        });
        state.fxState = res.skill_fx;
        renderEntries();
        syncMainState(res);
        await loadPetSkills();
        toast(`已将 #${pid} 技能 #${sid} 绑定动作 ${srcSeq}${extraSeqs.length ? " + 随机轮播" : ""}！`);
      } catch (e) {
        toast(e.message, true);
      }
      pollLogs();
    });
  }

  async function restoreEntry(entryId) {
    const msg = entryId
      ? "确定撤销该条技能大招/语音设置并还原对应文件吗？"
      : "确定一键还原全部技能大招、语音及战斗视频静音开关吗？";
    if (!confirm(msg)) return;
    try {
      const res = await api("skill_fx_restore", { entry_id: entryId || "" });
      state.fxState = res.skill_fx;
      renderAudioBanner();
      renderEntries();
      syncMainState(res);
      if (getSelectedPid()) await loadPetSkills();
      toast(entryId ? "已撤销该条修改！" : "已全部还原至官方原版！");
    } catch (e) {
      toast(e.message, true);
    }
    pollLogs();
  }

  function renderEntries() {
    const box = el("sfx-entries-list");
    if (!box) return;
    const entries = (state.fxState && state.fxState.entries) || [];
    if (!entries.length) {
      box.innerHTML = '<div style="font-size:12.5px;color:var(--text-sec);padding:8px 0">暂无已生效的技能大招、看板或语音条目。</div>';
      return;
    }
    const liveMap = (state.fxState && state.fxState.live_status && state.fxState.live_status.items) || {};
    box.innerHTML = entries
      .map((e) => {
        let title = "";
        let desc = "";
        if (e.kind === "skill_video") {
          title = `🎬 视频大招 · 精灵 #${esc(e.pet_id)} 技能 #${esc(e.skill_id)}`;
          desc = `视频：${esc(e.mp4_name)} → ${esc(e.video_asset)}`;
        } else if (e.kind === "pet_voice") {
          const parts = [];
          if (e.appear_audio) parts.push(`🌟 登场：${e.appear_audio}`);
          if (e.skill_voice) {
            if (e.skill_voice.mode === "multi_category") {
              const bs = e.skill_voice.bound_skills || [];
              const byAct = {};
              for (const b of bs) {
                (byAct[b.action] = byAct[b.action] || []).push(`${b.name}`);
              }
              const detail = Object.entries(byAct)
                .map(([a, names]) => `${ACT_CN[a] || a}[${names.join("/")}]`)
                .join(" · ");
              parts.push(`${detail}（${e.skill_voice.speed_guard || 2}x档）`);
            } else {
              parts.push(`技能 #${e.skill_voice.skill_id}：${e.skill_voice.audio_name} (${e.skill_voice.duration}s)`);
            }
          }
          title = `🎙️ 原生语音 · 精灵 #${esc(e.pet_id)}`;
          desc = parts.join(" ｜ ");
        } else if (e.kind === "signboard_voice") {
          title = `🗣️ 主界面看板语音 · 精灵 #${esc(e.pet_id)}`;
          desc = `「${esc(e.content || "")}」${e.voice_id ? ` · CV=${esc(e.voice_id)}` : ""}`;
        } else if (e.kind === "st_voice") {
          title = `✨ 次世代演出语音 · 精灵 #${esc(e.pet_id)} [${esc(e.action_mode)}]`;
          desc = `音频：${esc(e.audio_name || "")} (${e.duration || 0}s，延时 ${e.delay_sec || 0}s)`;
        } else {
          title = `⚡ 动作改绑 · 精灵 #${esc(e.pet_id)} 技能 #${esc(e.skill_id)}`;
          desc = `绑定序列：${esc((e.source_seqs || []).join(" / "))}`;
        }
        const lv = liveMap[e.id];
        const badgeHtml = lv
          ? lv.live
            ? '<span class="tag tag-ok" style="margin-left:6px">🟢 已生效</span>'
            : `<span class="tag tag-boss" style="margin-left:6px">⚠️ ${esc(lv.reason || "需重载")}</span>`
          : "";
        return `
          <div class="row" style="justify-content:space-between;padding:9px 12px;border-radius:10px;background:var(--bg-card);border:1px solid var(--border);margin-bottom:8px">
            <div style="min-width:0">
              <div style="font-size:13px;font-weight:700;color:var(--text)">${title}${badgeHtml}</div>
              <div style="font-size:12px;color:var(--text-sec);margin-top:2px">${desc} · ${esc(e.updated_at || "")}</div>
            </div>
            <button class="btn btn-sm btn-danger" onclick="skillFxStudio.restoreEntry('${esc(e.id)}')">↩️ 撤销</button>
          </div>`;
      })
      .join("");
  }

  async function reloadInactive() {
    try {
      const res = await api("skill_fx_reload", { force: false });
      state.fxState = res.skill_fx;
      renderAudioBanner();
      renderEntries();
      syncMainState(res);
      const r = res.result || {};
      toast(`已重载 ${r.reloaded || 0} 项大招/语音设置${(r.failed || []).length ? `（${r.failed.length} 项失败）` : ""}`);
    } catch (e) {
      toast(e.message, true);
    }
    pollLogs();
  }

  // ---- Old-F Video-SWF -> Voiced MP4 Extractor ----
  async function extractOldSwfVideo() {
    await withBtnBusy("btn-sfx-extract-swf-vid", "提取转码中...", async () => {
      try {
        toast("请选择含大招视频的旧 F 端 SWF 文件，提取转码约需数秒...");
        const res = await api("swf_extract_video_mp4", {});
        if (res.cancelled) return;
        const r = res.result || {};
        if (r.mp4_path && el("sfx-vid-mp4-path")) {
          el("sfx-vid-mp4-path").value = r.mp4_path;
        }
        toast(
          `提取完成！${r.filename}（${r.width}×${r.height} · ${r.duration}s · ${r.has_audio ? "已合并原声音轨！" : "无音轨"}），已自动填入上方 MP4 路径！`
        );
      } catch (e) {
        toast(e.message, true);
      }
      pollLogs();
    });
  }

  // ---- Next-Gen SkillTimeline Per-Action Voice ----
  async function loadStTargets() {
    try {
      const res = await api("skill_fx_st_targets", {});
      state.stTargets = res.targets || [];
      const psel = el("sfx-st-pet-sel");
      if (!psel) return;
      if (!state.stTargets.length) {
        psel.innerHTML = '<option value="">（本地暂无次世代演出包）</option>';
        return;
      }
      psel.innerHTML = state.stTargets
        .map((t) => `<option value="${esc(t.pet_id)}">#${esc(t.pet_id)} ${esc(t.pet_name)} (${t.modes.length}动作)</option>`)
        .join("");
      onStPetChange();
    } catch (_) {}
  }

  function onStPetChange() {
    const psel = el("sfx-st-pet-sel");
    const msel = el("sfx-st-mode-sel");
    if (!psel || !msel) return;
    const t = state.stTargets.find((x) => x.pet_id === psel.value);
    const modes = (t && t.modes) || [];
    const modeCn = { appear: "登场 (appear)", attack: "物攻 (attack)", sa: "特攻 (sa)", cp: "属性 (cp)", hidemove: "第五/专属 (hidemove)", transform: "变形 (transform)" };
    msel.innerHTML = modes.map((m) => `<option value="${esc(m)}">${esc(modeCn[m] || m)}</option>`).join("");
  }

  async function installStActionVoice() {
    const pid = (el("sfx-st-pet-sel") && el("sfx-st-pet-sel").value) || "";
    const mode = (el("sfx-st-mode-sel") && el("sfx-st-mode-sel").value) || "";
    const ap = String((el("sfx-st-audio-path") && el("sfx-st-audio-path").value) || "").trim();
    const dly = Number((el("sfx-st-delay") && el("sfx-st-delay").value) || 0);
    if (!pid || !mode) return toast("请选择次世代精灵与动作槽位", true);
    if (!ap) return toast("请先选择本地语音音频文件", true);
    await withBtnBusy("btn-sfx-st-install", "正在写入演出语音...", async () => {
      try {
        const res = await api("skill_fx_st_install_voice", {
          pet_id: pid,
          action_mode: mode,
          audio_path: ap,
          delay_sec: dly,
          trim_silence: true,
        });
        state.fxState = res.skill_fx;
        renderEntries();
        syncMainState(res);
        toast(`已为次世代精灵 #${pid} [${mode}] 写入原生语音（零视频遮挡、零延迟出伤害），重启游戏生效！`);
      } catch (e) {
        toast(e.message, true);
      }
      pollLogs();
    });
  }

  // ---- SeerPlan (赛尔计划) 99-Video Ultimate Theater ----
  function _updateSeerPlanPill(res) {
    const pill = el("pill-seerplan");
    if (pill && res) {
      pill.textContent = String(res.cached_count || 0);
      pill.style.display = res.total > 0 ? "inline-block" : "none";
    }
  }

  async function loadSeerPlanTheater() {
    try {
      const res = await api("seerplan_list", {});
      state.seerPlanData = res;
      _updateSeerPlanPill(res);
      const chip = el("sfx-sp-count-chip");
      if (chip) chip.textContent = res.total ? `(${res.cached_count}/${res.total})` : "";
      const st = el("sfx-sp-status");
      if (st) {
        st.textContent = `共收录 ${res.total} 支赛尔计划大招动画，本地已就绪 ${res.cached_count} 支（缓存目录：${res.cache_dir}）`;
      }
      renderSeerPlanGrid();
    } catch (e) {
      toast(e.message, true);
    }
  }

  function renderSeerPlanGrid() {
    const grid = el("sfx-sp-grid");
    if (!grid || !state.seerPlanData) return;
    const q = String((el("sfx-sp-search") && el("sfx-sp-search").value) || "").trim().toLowerCase();
    const items = (state.seerPlanData.items || []).filter((it) => {
      if (!q) return true;
      return (
        String(it.title || "").toLowerCase().includes(q) ||
        String(it.target_pid || "").includes(q) ||
        String(it.target_name || "").toLowerCase().includes(q) ||
        String(it.filename || "").toLowerCase().includes(q)
      );
    });
    if (!items.length) {
      grid.innerHTML = '<div style="font-size:13px;color:var(--text-sec);padding:20px">没有匹配的赛尔计划大招动画，可清空搜索词或点击上方「导入大招包」。</div>';
      return;
    }
    grid.innerHTML = items
      .map((it) => {
        const mb = ((it.size_bytes || 0) / 1048576).toFixed(2);
        const badge = it.cached
          ? '<span class="tag tag-ok">✅ 已就绪</span>'
          : '<span class="tag" style="background:rgba(59,130,246,0.14);color:#60a5fa;border:1px solid rgba(59,130,246,0.32)">☁️ 云端按需</span>';
        const audTag = it.has_audio ? '<span class="tag tag-teal">🔊 含原声</span>' : "";
        const evCnt = Number(it.extra_voices_total || (it.extra_voices || []).length || 0);
        const voiceTag = evCnt ? `<span class="tag tag-skin">🎙️ 附${evCnt}句登场语音</span>` : "";
        const btnHtml = it.cached
          ? `<button class="btn btn-sm btn-primary" style="flex:1;justify-content:center" onclick="skillFxStudio.openSpModal('${esc(it.id)}')">▶️ 试看 &amp; 选精灵装入</button>`
          : `<button class="btn btn-sm btn-teal" style="flex:1;justify-content:center" onclick="skillFxStudio.downloadAndOpenSpModal('${esc(it.id)}', this)">⬇️ 云端下载 (${mb}MB) 并试看</button>`;
        return `
          <div class="builtin-card">
            <div class="builtin-hero" style="background:#0f172a;cursor:pointer" onclick="skillFxStudio.openSpModal('${esc(it.id)}')">
              ${it.preview_url ? `<img class="hero-preview" src="${esc(it.preview_url)}" loading="lazy" alt="${esc(it.title)}" />` : '<div style="height:100%;display:flex;align-items:center;justify-content:center;color:#94a3b8;font-size:28px">🎬</div>'}
            </div>
            <div class="builtin-body">
              <div style="font-weight:700;font-size:14px;color:var(--text)">${esc(it.title)}</div>
              <div class="row" style="gap:5px;flex-wrap:wrap">${badge}${audTag}${voiceTag}<span class="tag">${it.duration || 0}s · ${mb}MB</span></div>
              ${it.source_note ? `<div style="font-size:11.5px;color:var(--teal);line-height:1.4">${esc(it.source_note)}</div>` : ""}
              <div class="row" style="gap:6px;margin-top:auto;padding-top:6px;flex-wrap:wrap">
                ${btnHtml}
              </div>
            </div>
          </div>`;
      })
      .join("");
  }

  async function importSeerPlan(pickKind) {
    try {
      toast("正在选择并导入赛尔计划大招 MP4，请稍候...");
      const res = await api("seerplan_import", { pick_kind: pickKind || "archive" });
      if (res.cancelled) return;
      state.seerPlanData = res.theater;
      _updateSeerPlanPill(res.theater);
      const chip = el("sfx-sp-count-chip");
      if (chip) chip.textContent = `(${res.theater.cached_count}/${res.theater.total})`;
      const st = el("sfx-sp-status");
      if (st) st.textContent = `共收录 ${res.theater.total} 支赛尔计划大招动画，本地已就绪 ${res.theater.cached_count} 支`;
      renderSeerPlanGrid();
      toast(`导入完成！新增 ${res.result.imported} 支，跳过已有 ${res.result.skipped} 支！`);
    } catch (e) {
      toast(e.message, true);
    }
    pollLogs();
  }

  function _ensureSpPicker() {
    if (window.PetPicker && !window.PetPicker.get("sfx-sp-bind-pid")) {
      window.PetPicker.attach("sfx-sp-bind-pid", {
        mode: "multi",
        emptyHint: "搜精灵中文名或序号，可多选多个进化形态/皮肤同装",
        onChange: () => onSpPetsChanged(),
      });
    }
  }

  function _getSpSelectedPids() {
    if (window.PetPicker && window.PetPicker.get("sfx-sp-bind-pid")) {
      return window.PetPicker.getIds("sfx-sp-bind-pid");
    }
    const raw = String((el("sfx-sp-bind-pid") && el("sfx-sp-bind-pid").value) || "").trim();
    return raw ? raw.split(/[\s,，]+/).filter((x) => /^\d+$/.test(x)) : [];
  }

  async function onSpPetsChanged() {
    const pids = _getSpSelectedPids();
    const skillWrap = el("sfx-sp-skill-pick-wrap");
    const multiHint = el("sfx-sp-multi-hint");
    const sel = el("sfx-sp-bind-skill-sel");
    const sidInp = el("sfx-sp-bind-sid");
    const seqSel = el("sfx-sp-bind-seq");

    if (pids.length > 1) {
      state.spPetInfo = null;
      if (skillWrap) skillWrap.style.display = "none";
      if (seqSel) {
        const cur = seqSel.value || "__hit_tail__:auto";
        seqSel.innerHTML = buildVideoAfterOptions([], null);
        if ([...seqSel.options].some((o) => o.value === cur)) seqSel.value = cur;
        else seqSel.value = "__hit_tail__:auto";
      }
      if (multiHint) {
        multiHint.style.display = "block";
        multiHint.textContent = `已多选 ${pids.length} 只精灵（#${pids.join(" / #")}）：确认后将自动分别为每只精灵绑定各自的第五技能！`;
      }
      return;
    }

    if (skillWrap) skillWrap.style.display = "block";
    if (multiHint) multiHint.style.display = "none";

    if (pids.length === 0) {
      state.spPetInfo = null;
      if (sel) sel.innerHTML = '<option value="0">请先在上方搜索并选择目标精灵...</option>';
      if (sidInp) sidInp.value = "0";
      if (seqSel) {
        seqSel.innerHTML = buildVideoAfterOptions([], null);
        seqSel.value = "__hit_tail__:auto";
      }
      return;
    }

    const pid = pids[0];
    if (sel) sel.innerHTML = '<option value="0">正在读取该精灵技能列表...</option>';
    try {
      const info = await api("skill_fx_pet_skills", { pet_id: pid });
      state.spPetInfo = info;
      const skills = info.skills || [];
      if (sel) {
        sel.innerHTML = skills.length
          ? skills
              .map((s) => {
                const tag = s.is_fifth ? "★第五" : s.is_extra ? "专属" : "习得";
                const mv = s.has_moves_seq ? " [已有moves]" : "";
                return `<option value="${s.id}">[${tag}] #${s.id} ${esc(s.name)}（${esc(s.category_label)} 威力${s.power}）${mv}</option>`;
              })
              .join("")
          : '<option value="0">（未读取到技能，可在右侧手填技能 ID）</option>';
        if (skills.length) {
          sel.value = String(skills[0].id);
        }
      }
      if (seqSel) {
        seqSel.innerHTML = buildVideoAfterOptions(info.sequences || [], skills[0] || null);
        seqSel.value = "__hit_tail__:auto";
      }
      syncSkillInput("sfx-sp-bind-skill-sel", "sfx-sp-bind-sid");
    } catch (e) {
      if (sel) sel.innerHTML = `<option value="0">读取技能失败：${esc(e.message)}</option>`;
    }
  }

  function fillSpFamilySearch() {
    const it = state.activeSpItem;
    if (!it) return;
    const baseName = String(it.target_name || it.title || "")
      .replace(/（.*?）|\(.*?\)/g, "")
      .replace(/^.*·/, "")
      .trim();
    const searchInp = el("sfx-sp-bind-pid");
    if (searchInp && baseName) {
      searchInp.value = baseName;
      searchInp.focus();
      searchInp.dispatchEvent(new Event("input", { bubbles: true }));
    }
  }

  async function downloadAndOpenSpModal(itemId, btnEl) {
    const it = ((state.seerPlanData && state.seerPlanData.items) || []).find((x) => x.id === itemId);
    if (!it) return;
    if (it.cached) return openSpModal(itemId);
    const oldHtml = btnEl ? btnEl.innerHTML : "";
    if (btnEl) {
      btnEl.disabled = true;
      btnEl.innerHTML = '<span class="btn-spin"></span>国内直连下载中...';
    }
    try {
      toast(`正在从国内镜像按需下载「${it.title}」...`);
      const res = await api("seerplan_download", { item_id: itemId });
      if (res && res.theater) {
        state.seerPlanData = res.theater;
        _updateSeerPlanPill(res.theater);
        const chip = el("sfx-sp-count-chip");
        if (chip) chip.textContent = `(${res.theater.cached_count}/${res.theater.total})`;
        const st = el("sfx-sp-status");
        if (st) st.textContent = `共收录 ${res.theater.total} 支赛尔计划大招动画，本地已就绪 ${res.theater.cached_count} 支（其余点击即刻国内免梯按需下载）`;
        renderSeerPlanGrid();
      }
      toast(`✅ 「${it.title}」下载完成（${(res.result && res.result.source_label) || "国内镜像"}）`);
      openSpModal(itemId);
    } catch (e) {
      toast("云端下载失败：" + e.message, true);
      if (btnEl) {
        btnEl.disabled = false;
        btnEl.innerHTML = oldHtml;
      }
    }
    pollLogs();
  }

  function openSpModal(itemId) {
    const it = ((state.seerPlanData && state.seerPlanData.items) || []).find((x) => x.id === itemId);
    if (!it) return;
    if (!it.cached) {
      downloadAndOpenSpModal(itemId, null);
      return;
    }
    state.activeSpItem = it;
    _ensureSpPicker();

    if (el("sfx-sp-modal-title")) {
      el("sfx-sp-modal-title").textContent = `🎬 ${it.title}（${it.duration}s · ${it.width}×${it.height}${it.has_audio ? " · 含原声" : ""}）`;
    }

    // Only auto-preselect modern high-ID pets (>= 2500 like #4643/#4644/#3322/#3437/#3673);
    // for classic base forms (#3/#6/#9/#70 etc.), leave empty so user picks their preferred evolved form/skin!
    const pidNum = Number(it.target_pid || 0);
    const autoIds = pidNum >= 2500 ? [String(pidNum)] : [];
    if (window.PetPicker && typeof window.PetPicker.setPids === "function") {
      window.PetPicker.setPids("sfx-sp-bind-pid", autoIds);
    } else if (el("sfx-sp-bind-pid")) {
      el("sfx-sp-bind-pid").value = autoIds.join(",");
    }
    const famBtn = el("btn-sfx-sp-search-family");
    if (famBtn) {
      const baseName = String(it.target_name || "").replace(/^.*·/, "").trim();
      if (baseName) {
        famBtn.style.display = "inline-flex";
        famBtn.textContent = `🔍 搜「${baseName}」历代形态`;
      } else {
        famBtn.style.display = "none";
      }
    }
    onSpPetsChanged();

    // Render sidecar extra appear voices (e.g. 4643 蓓丽安特 / 4644 克雷弗德 3 appear voices!)
    const vBox = el("sfx-sp-voices-box");
    const vList = el("sfx-sp-voices-list");
    const evs = it.extra_voices || [];
    if (vBox && vList) {
      if (evs.length) {
        vBox.style.display = "block";
        vList.innerHTML =
          `<label class="row" style="gap:8px;font-size:12px;cursor:pointer;padding:4px 6px;border-radius:7px;background:var(--bg-card)">
             <input type="radio" name="sfx-sp-appear-choice" value="" /> <span>不改战斗登场语音（仅装大招视频）</span>
           </label>` +
          evs
            .map(
              (ev, idx) => `
              <div class="row" style="justify-content:space-between;gap:8px;padding:5px 8px;border-radius:7px;background:var(--bg-card);border:1px solid var(--border)">
                <label class="row" style="gap:7px;font-size:12px;cursor:pointer;flex:1">
                  <input type="radio" name="sfx-sp-appear-choice" value="${esc(ev.abs_path)}" ${idx === 0 ? "checked" : ""} />
                  <b>${esc(ev.label)}</b>
                  <span style="color:var(--text-sec)">(${ev.duration}s)</span>
                </label>
                <button class="btn btn-sm btn-teal" type="button" onclick="skillFxStudio.playAudioPath('${esc(ev.abs_path).replace(/\\/g, "\\\\")}')">▶️ 试听</button>
              </div>`
            )
            .join("");
      } else {
        vBox.style.display = "none";
        vList.innerHTML = "";
      }
    }

    if (el("sfx-sp-extra-audio")) el("sfx-sp-extra-audio").value = "";
    if (el("sfx-sp-extra-delay")) el("sfx-sp-extra-delay").value = "0";
    const vid = el("sfx-sp-video");
    if (vid) {
      vid.src = `${it.video_url}?_t=${Date.now()}`;
      vid.play().catch(() => {});
    }
    if (el("sfx-sp-modal")) el("sfx-sp-modal").classList.add("open");
  }

  function closeSpModal() {
    stopPreview();
    if (el("sfx-sp-extra-audio")) el("sfx-sp-extra-audio").value = "";
    if (el("sfx-sp-extra-delay")) el("sfx-sp-extra-delay").value = "0";
    const vid = el("sfx-sp-video");
    if (vid) {
      try {
        vid.pause();
        vid.removeAttribute("src");
        vid.load();
      } catch (_) {}
    }
    if (el("sfx-sp-modal")) el("sfx-sp-modal").classList.remove("open");
  }

  async function confirmBindSeerPlan() {
    if (!state.activeSpItem) return;
    const pids = _getSpSelectedPids();
    if (!pids.length) return toast("请先在上方搜索并选择至少 1 只目标精灵", true);
    const sid = Number((el("sfx-sp-bind-sid") && el("sfx-sp-bind-sid").value) || 0);
    const seq = String((el("sfx-sp-bind-seq") && el("sfx-sp-bind-seq").value) || "__hit_tail__:auto");
    const vidSpeed = Number((el("sfx-sp-bind-speed") && el("sfx-sp-bind-speed").value) || 1.0);
    const extraAudioPath = String((el("sfx-sp-extra-audio") && el("sfx-sp-extra-audio").value) || "").trim();
    const audioDelaySec = Number((el("sfx-sp-extra-delay") && el("sfx-sp-extra-delay").value) || 0);

    const evs = state.activeSpItem.extra_voices || [];
    const chosenRadio = document.querySelector('input[name="sfx-sp-appear-choice"]:checked');
    const appearVoicePath = chosenRadio ? String(chosenRadio.value || "") : "";
    const rotateAppear = Boolean(
      appearVoicePath && evs.length >= 2 && el("sfx-sp-rotate-appear") && el("sfx-sp-rotate-appear").checked
    );
    const appearPool = rotateAppear ? evs.map((x) => x.abs_path).filter(Boolean) : [];
    const bindSbAll = evs.length > 0 && el("sfx-sp-bind-signboard-all") && el("sfx-sp-bind-signboard-all").checked;
    const sbVoicePaths = bindSbAll ? evs.map((x) => x.abs_path).filter(Boolean) : [];

    const bar = el("sfx-sp-loading-bar");
    const barTxt = el("sfx-sp-loading-txt");
    const cancelBtn = el("btn-sfx-sp-cancel");
    const stepDesc =
      (Math.abs(vidSpeed - 1.0) >= 0.02 || extraAudioPath
        ? `正在合成 ${vidSpeed}x 大招${extraAudioPath ? " + 自定义叠音" : ""}并`
        : "正在") +
      `写入 ${pids.length} 只精灵${appearVoicePath ? " + 登场语音" : ""}${sbVoicePaths.length ? " + 看板语音" : ""}，请稍候...`;
    if (barTxt) barTxt.textContent = stepDesc;
    if (bar) bar.style.display = "flex";
    if (cancelBtn) cancelBtn.disabled = true;

    await withBtnBusy("btn-sfx-sp-confirm", "正在装入大招...", async () => {
      try {
        const res = await api("seerplan_bind", {
          item_id: state.activeSpItem.id,
          pet_ids: pids,
          skill_id: pids.length === 1 ? sid : 0,
          source_seq: seq,
          video_speed: vidSpeed,
          extra_audio_path: extraAudioPath,
          audio_delay_sec: audioDelaySec,
          keep_orig_audio: true,
          enable_audio: true,
          appear_voice_path: appearVoicePath,
          appear_voice_pool: appearPool,
          rotate_appear_on_startup: rotateAppear,
          bind_signboard_voices: sbVoicePaths,
          signboard_title: state.activeSpItem.target_name || state.activeSpItem.title,
        });
        state.fxState = res.skill_fx;
        renderAudioBanner();
        renderEntries();
        syncMainState(res);
        closeSpModal();
        const items = (res.result && res.result.items) || [];
        const desc = items.map((x) => `#${x.pet_id}${x.pet_name}(技能#${x.skill_id})`).join("、");
        toast(
          `成功为 ${items.length} 只精灵装入「${state.activeSpItem.title}」：${desc}` +
            (appearVoicePath ? " + 战斗登场语音" : "") +
            (sbVoicePaths.length ? ` + 首页${sbVoicePaths.length}句随机看板语音` : "") +
            "，重启游戏生效！"
        );
      } catch (e) {
        toast(e.message, true);
      } finally {
        if (bar) bar.style.display = "none";
        if (cancelBtn) cancelBtn.disabled = false;
      }
      pollLogs();
    });
  }

  // ---- Main-Screen Signboard Voice Studio ----
  async function loadSignboardList() {
    try {
      const res = await api("skill_fx_signboard_list", {});
      state.signboardData = res;
      const ovBox = el("sfx-sb-official-voices");
      if (ovBox) {
        const ovs = res.official_voices || [];
        ovBox.innerHTML = ovs.length
          ? ovs
              .map(
                (v) => `
                <div class="row" style="gap:8px;padding:7px 11px;border-radius:9px;background:var(--bg-card);border:1px solid ${v.in_table ? "var(--border)" : "rgba(245,158,11,0.5)"}">
                  <span style="font-size:12.5px;font-weight:700">${v.in_table ? "🔊" : "🎁"} petSpeaker/${esc(v.voice_id)}.wav</span>
                  <span style="font-size:11.5px;color:var(--text-sec)">${v.duration}s · ${esc(v.note)}</span>
                  <button class="btn btn-sm btn-teal" onclick="skillFxStudio.playUrlAudio('/api/skill_fx/signboard_audio/${encodeURIComponent(v.voice_id)}','sb_${esc(v.voice_id)}')">▶️ 试听</button>
                </div>`
              )
              .join("")
          : '<span style="font-size:12px;color:var(--text-sec)">本地未缓存 game_audios_cv_petspeaker</span>';
      }
      renderSignboardList();
    } catch (e) {
      toast(e.message, true);
    }
  }

  function renderSignboardList() {
    const box = el("sfx-sb-list");
    if (!box || !state.signboardData) return;
    const q = String((el("sfx-sb-search") && el("sfx-sb-search").value) || "").trim().toLowerCase();
    const list = (state.signboardData.entries || []).filter((it) => {
      if (!q) return true;
      return (
        String(it.monid).includes(q) ||
        String(it.pet_name || "").toLowerCase().includes(q) ||
        String(it.content || "").toLowerCase().includes(q) ||
        String(it.voice || "").toLowerCase().includes(q)
      );
    });
    box.innerHTML = list
      .slice(0, 120)
      .map(
        (it) => `
        <div class="row" style="justify-content:space-between;gap:8px;padding:8px 11px;border-radius:9px;background:var(--bg-card);border:1px solid ${it.is_custom ? "rgba(20,184,166,0.5)" : "var(--border)"};margin-bottom:6px">
          <div style="min-width:0">
            <div style="font-size:12.5px;font-weight:700;color:var(--text)">
              #${it.monid} ${esc(it.pet_name)}
              ${it.is_custom ? '<span class="tag tag-teal" style="margin-left:5px">✨ 自定义</span>' : ""}
              ${it.voice ? `<span class="tag tag-ok" style="margin-left:5px">🔊 CV: ${esc(it.voice)}</span>` : '<span class="tag" style="margin-left:5px">纯文字</span>'}
            </div>
            <div style="font-size:12px;color:var(--text-sec);margin-top:2px">「${esc(it.content)}」</div>
          </div>
          <div class="row" style="gap:6px;flex-shrink:0">
            ${it.voice ? `<button class="btn btn-sm btn-teal" onclick="skillFxStudio.playUrlAudio('/api/skill_fx/signboard_audio/${encodeURIComponent(it.voice)}','sb_${esc(it.voice)}')">▶️ 试听</button>` : ""}
            <button class="btn btn-sm" onclick="skillFxStudio.fillSignboardEditor(${it.id},${it.monid})">✏️ 编辑/配音</button>
          </div>
        </div>`
      )
      .join("");
  }

  function fillSignboardEditor(recId, monid) {
    const it = ((state.signboardData && state.signboardData.entries) || []).find((x) => x.id === recId);
    if (!it) return;
    if (el("sfx-sb-rec-id")) el("sfx-sb-rec-id").value = String(recId);
    if (window.PetPicker && typeof window.PetPicker.setPids === "function") {
      window.PetPicker.setPids("sfx-sb-pid", [String(monid)]);
    } else if (el("sfx-sb-pid")) {
      el("sfx-sb-pid").value = String(monid);
    }
    if (el("sfx-sb-content")) el("sfx-sb-content").value = it.content || "";
    if (el("sfx-sb-official-sel") && ["1", "2", "3"].includes(String(it.voice || ""))) {
      el("sfx-sb-official-sel").value = String(it.voice);
    }
    toast(`已载入 #${monid} ${it.pet_name} 的看板台词，选好语音点写入即可生效！`);
  }

  async function saveSignboardVoice() {
    let pid = "";
    if (window.PetPicker && window.PetPicker.get("sfx-sb-pid")) {
      const ids = window.PetPicker.getIds("sfx-sb-pid");
      pid = ids[0] || "";
    } else {
      pid = String((el("sfx-sb-pid") && el("sfx-sb-pid").value) || "").trim();
    }
    const content = String((el("sfx-sb-content") && el("sfx-sb-content").value) || "").trim();
    const audioPath = String((el("sfx-sb-audio-path") && el("sfx-sb-audio-path").value) || "").trim();
    const offVid = String((el("sfx-sb-official-sel") && el("sfx-sb-official-sel").value) || "").trim();
    const recId = String((el("sfx-sb-rec-id") && el("sfx-sb-rec-id").value) || "").trim();
    if (!/^\d+$/.test(pid)) return toast("请先选择要开口说话的看板精灵", true);
    if (!content) return toast("请输入看板气泡台词", true);
    await withBtnBusy("btn-sfx-sb-save", "正在写入看板语音...", async () => {
      try {
        const res = await api("skill_fx_signboard_save", {
          monid: Number(pid),
          content,
          audio_path: audioPath,
          existing_voice_id: audioPath ? "" : offVid,
          rec_id: recId ? Number(recId) : null,
          trim_silence: true,
        });
        state.signboardData = res.signboard;
        state.fxState = res.skill_fx;
        if (el("sfx-sb-rec-id")) el("sfx-sb-rec-id").value = "";
        renderSignboardList();
        renderEntries();
        syncMainState(res);
        toast(`已为 #${pid} 写入主界面看板语音！将该精灵设为首页看板点击即可发声（重启游戏生效）！`);
      } catch (e) {
        toast(e.message, true);
      }
      pollLogs();
    });
  }

  function previewFromSeerPlanModal() {
    if (!state.activeSpItem || !window.battleSimPreview) return;
    const pids = _getSpSelectedPids();
    if (!pids.length) return toast("请先在上方搜索并选择至少 1 只目标精灵再试演", true);
    const pid = pids[0];
    const sid = pids.length === 1 ? Number((el("sfx-sp-bind-sid") && el("sfx-sp-bind-sid").value) || 0) : 0;
    const seq = String((el("sfx-sp-bind-seq") && el("sfx-sp-bind-seq").value) || "__hit_tail__:auto");
    const vidSpeed = Number((el("sfx-sp-bind-speed") && el("sfx-sp-bind-speed").value) || 1.0);
    const extraAudioPath = String((el("sfx-sp-extra-audio") && el("sfx-sp-extra-audio").value) || "").trim();
    const audioDelaySec = Number((el("sfx-sp-extra-delay") && el("sfx-sp-extra-delay").value) || 0);
    const chosenRadio = document.querySelector('input[name="sfx-sp-appear-choice"]:checked');
    const appearVoicePath = chosenRadio ? String(chosenRadio.value || "") : "";
    closeSpModal();
    window.battleSimPreview.open({
      petId: pid,
      returnPage: "seerplan",
      autoTriggerSkillId: sid,
      draft: {
        videoSkillId: sid,
        sourceSeq: seq,
        triggerFrame: 0,
        appearVoicePath,
        videoSpec: {
          url: state.activeSpItem.video_url,
          speed: vidSpeed,
          extraAudioUrl: extraAudioPath ? `/api/skill_fx/audio_preview?path=${encodeURIComponent(extraAudioPath)}` : "",
          extraAudioName: extraAudioPath ? basename(extraAudioPath) : "",
          extraAudioDelay: audioDelaySec,
        },
      },
    });
  }

  function previewFromSkillFxPage() {
    if (!window.battleSimPreview) return;
    const pid = getSelectedPid();
    if (!/^\d+$/.test(pid)) return toast("请先在上方搜索并选择目标精灵，再点实机演出预览", true);
    const mp4Path = String((el("sfx-vid-mp4-path") && el("sfx-vid-mp4-path").value) || "").trim();
    const sid = Number((el("sfx-vid-skill-id") && el("sfx-vid-skill-id").value) || 0);
    const srcSeq = String((el("sfx-vid-base-seq") && el("sfx-vid-base-seq").value) || "__hit_tail__:auto");
    const trig = Number((el("sfx-vid-trig-frame") && el("sfx-vid-trig-frame").value) || 0);
    const sp = state.slotPaths || {};
    const hasDraftSlots = Boolean(sp.appear || sp.attack || sp.sa || sp.cp || sp.fifth);
    const draft = mp4Path || hasDraftSlots
      ? {
          videoSkillId: mp4Path ? sid : -1,
          sourceSeq: srcSeq,
          triggerFrame: trig,
          appearVoicePath: sp.appear || "",
          slotPaths: hasDraftSlots ? { ...sp } : null,
          videoSpec: mp4Path
            ? { url: `/api/skill_fx/local_video?path=${encodeURIComponent(mp4Path)}`, speed: 1.0 }
            : null,
        }
      : null;
    window.battleSimPreview.open({ petId: pid, returnPage: "skillfx", draft });
  }

  function openQuickBattlePreview() {
    if (window.switchPage) window.switchPage("battlesim");
  }

  return {
    onTabOpen,
    onSeerPlanPageOpen,
    onSkillFxPageOpen,
    onSignboardPageOpen,
    syncAudioFromMainState,
    switchInnerPane,
    previewFromSeerPlanModal,
    previewFromSkillFxPage,
    openQuickBattlePreview,
    refreshState,
    loadPetSkills,
    syncSkillInput,
    toggleVideoAudio,
    pickFile,
    applySwfVoicePreset,
    playAudioPath,
    playUrlAudio,
    stopPreview,
    getSlotPath,
    setSlotPath,
    pickSlotAudio,
    installSkillVideo,
    installMultiVoicePack,
    bindSkillAction,
    restoreEntry,
    reloadInactive,
    extractOldSwfVideo,
    loadStTargets,
    onStPetChange,
    installStActionVoice,
    loadSeerPlanTheater,
    renderSeerPlanGrid,
    importSeerPlan,
    downloadAndOpenSpModal,
    openSpModal,
    closeSpModal,
    onSpPetsChanged,
    fillSpFamilySearch,
    confirmBindSeerPlan,
    loadSignboardList,
    renderSignboardList,
    fillSignboardEditor,
    saveSignboardVoice,
  };
})();
