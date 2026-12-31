/* Flash .swf -> UnityFS .bundle studio controller (window.swfStudio) */
(function () {
  "use strict";

  const state = {
    env: null,
    inspect: null,
    officialMeta: null,
    community: { catalog: null, filter: "all", loaded: false, busyId: "", selectedFormByGroup: {}, expandedSummaries: {} },
    job: null,
    pollTimer: null,
    bundles: [],
    applyTargetBundle: "",
  };

  function el(id) {
    return document.getElementById(id);
  }

  function formatBytes(n) {
    const v = Number(n || 0);
    if (v >= 1048576) return (v / 1048576).toFixed(2) + " MB";
    if (v >= 1024) return (v / 1024).toFixed(1) + " KB";
    return v + " B";
  }

  function switchToSwfTab() {
    const btn = document.querySelector('#page-workshop .subtab[data-sub="swf"]');
    if (btn) btn.click();
  }

  async function onTabOpen() {
    await refreshEnv();
  }

  async function refreshEnv() {
    try {
      const env = await api("swf_env", {});
      state.env = env;
      state.bundles = env.bundles || [];
      renderEnvStatus();
      renderBundlesLibrary();
      if (env.job && env.job.status === "running") {
        state.job = env.job;
        renderJobProgress();
        ensurePolling();
      } else if (env.job) {
        state.job = env.job;
        renderJobProgress();
      }
    } catch (e) {
      toast(e.message, true);
    }
  }

  function renderEnvStatus() {
    const env = state.env;
    const dotF = el("swf-ffdec-dot");
    const lblF = el("swf-ffdec-status");
    const dotT = el("swf-tpl-dot");
    const lblT = el("swf-tpl-status");
    if (!env) return;

    if (dotF && lblF) {
      if (env.ffdec_ok) {
        dotF.className = "dot ok";
        lblF.innerHTML = `JPEXS FFDec 已就绪：<code style="font-size:11.5px">${esc(env.ffdec_path)}</code>`;
      } else {
        dotF.className = "dot err";
        lblF.innerHTML = `未检测到 <b>ffdec-cli.exe</b>（Flash 渲染引擎），请先安装 JPEXS FFDec 或点击右侧指定路径`;
      }
    }
    if (dotT && lblT) {
      if (env.template_ok) {
        dotT.className = "dot ok";
        lblT.textContent = "官方 FTRuntime 模型模板壳已就绪";
      } else {
        dotT.className = "dot warn";
        lblT.textContent = env.template_error || "未找到模型模板";
      }
    }
  }

  async function pickFfdec() {
    try {
      const res = await api("browse_file", {
        kind: "ffdec",
        initial_dir: (state.env && state.env.ffdec_path) || "",
      });
      if (res.cancelled || !res.path) return;
      const env = await api("swf_set_ffdec", { path: res.path });
      state.env = env;
      renderEnvStatus();
      toast("已保存 JPEXS FFDec 路径");
      if (el("swf-file-path") && el("swf-file-path").value.trim()) {
        await inspectCurrentSwf(true);
      }
    } catch (e) {
      toast(e.message, true);
    }
    pollLogs();
  }

  function setAlignOfficialOption(visible, pidLabel = "", checked = false) {
    const wrap = el("swf-opt-align-wrap");
    const chk = el("swf-chk-align-official");
    const lbl = el("swf-align-pid-label");
    if (lbl) lbl.textContent = pidLabel ? `#${pidLabel}` : "";
    if (chk) chk.checked = !!checked;
    if (wrap) wrap.style.display = visible ? "inline-flex" : "none";
  }

  function applyPreset(kind) {
    const modeSel = el("swf-compile-mode");
    const zoomSel = el("swf-zoom");
    if (modeSel) modeSel.value = "vector_parts";
    onCompileModeChange();
    if (kind === "remaster") {
      if (zoomSel) zoomSel.value = "2.0";
      toast("已应用 💎 8K 重制预设（部件引擎 · 2.0x · 宽屏幕布）");
    } else {
      if (zoomSel) zoomSel.value = "1.5";
      toast("已应用 ⚡ 标准超清预设（部件引擎 · 1.5x · 宽屏幕布）");
    }
    const wsChk = el("swf-chk-widescreen");
    if (wsChk) wsChk.checked = true;
  }

  async function pickSwf() {
    try {
      const cur = (el("swf-file-path") && el("swf-file-path").value.trim()) || "";
      const res = window.StudioUpload
        ? await window.StudioUpload.pickFile({ kind: "swf", title: "⚡ 选择玩家自制 Flash SWF 文件", initialDir: cur })
        : await api("browse_file", { kind: "swf", initial_dir: cur });
      if (!res || res.cancelled || !res.path) return;
      state.officialMeta = null;
      setAlignOfficialOption(false);
      el("swf-file-path").value = res.path;
      await inspectCurrentSwf(true);
    } catch (e) {
      toast(e.message, true);
    }
  }

  async function fetchOfficialSwf(pidOverride = "", kindOverride = "", presetOverride = "") {
    const kindEl = el("swf-official-kind");
    const pidEl = el("swf-official-pid");
    if (kindOverride && kindEl) kindEl.value = kindOverride;
    if (pidOverride && pidEl) pidEl.value = String(pidOverride);

    let rawPid = "";
    if (pidOverride) {
      rawPid = String(pidOverride).trim();
    } else if (window.PetPicker && window.PetPicker.get("swf-official-pid")) {
      const ids = window.PetPicker.getIds("swf-official-pid");
      rawPid = ids[0] || (pidEl && pidEl.value.trim()) || "";
    } else {
      rawPid = (pidEl && pidEl.value.trim()) || "";
    }
    if (!rawPid || !/^\d+$/.test(rawPid)) {
      return toast("请在下拉列表中选择一只精灵，或输入有效序号", true);
    }
    const numPid = parseInt(rawPid, 10);
    if (!kindOverride && kindEl && numPid >= 1400000 && numPid < 1500000) {
      kindEl.value = "skin";
    }
    const isSkin = !!(kindEl && kindEl.value === "skin");
    const preset = presetOverride || "";

    const btn = el("btn-swf-fetch-official");
    if (btn) btn.disabled = true;
    const summaryEl = el("swf-inspect-summary");
    if (summaryEl) summaryEl.textContent = `正在直连官服 F 端拉取 #${rawPid}.swf 并解析...`;
    try {
      const info = await api("swf_fetch_official", {
        pid: rawPid,
        is_skin: isSkin,
        preset,
      });
      state.officialMeta = {
        official_pid: info.official_pid || "",
        can_align_official: !!info.can_align_official,
        pet_name: info.pet_name || "",
        preset: preset || info.preset || "",
      };
      state.inspect = info;
      if (el("swf-file-path")) el("swf-file-path").value = info.swf_path || "";
      if (el("swf-out-name")) el("swf-out-name").value = info.recommended_output_name || info.default_name || "";

      const modeSel = el("swf-compile-mode");
      const zoomSel = el("swf-zoom");
      if (modeSel) modeSel.value = "vector_parts";
      onCompileModeChange();
      if (zoomSel) {
        zoomSel.value = (preset === "revive" || info.is_bitmap_heavy) ? "1.5" : "2.0";
      }
      setAlignOfficialOption(
        !!info.can_align_official,
        info.official_pid || "",
        !!info.can_align_official
      );
      renderInspectResult();
      const cacheTxt = info.from_cache ? "命中本地缓存" : "已下载";
      toast(`官服 #${info.official_pid}${info.pet_name ? " " + info.pet_name : ""} ${cacheTxt}，识别 ${info.sequences.length} 个动作`);
    } catch (e) {
      state.officialMeta = null;
      setAlignOfficialOption(false);
      if (summaryEl) summaryEl.innerHTML = `<span style="color:var(--danger)">拉取/解析失败：${esc(e.message)}</span>`;
      toast(e.message, true);
    } finally {
      if (btn) btn.disabled = false;
      pollLogs();
    }
  }

  function openFromCatalog(pid, mode = "remaster") {
    const num = parseInt(String(pid || "").trim(), 10);
    const kind = (!isNaN(num) && num >= 1400000 && num < 1500000) ? "skin" : "pet";
    onTabOpen().then(() => fetchOfficialSwf(String(pid || ""), kind, mode));
  }

  async function inspectCurrentSwf(parseScripts = true) {
    const swfPath = (el("swf-file-path") && el("swf-file-path").value.trim()) || "";
    if (!swfPath) return toast("请先选择 Flash .swf 文件", true);
    const btn = el("btn-swf-inspect");
    if (btn) btn.disabled = true;
    const summaryEl = el("swf-inspect-summary");
    if (summaryEl) summaryEl.textContent = parseScripts ? "正在解析 SWF 时间轴与 AS3 命中帧脚本..." : "正在解析 SWF 结构...";
    try {
      const info = await api("swf_inspect", { swf_path: swfPath, parse_scripts: !!parseScripts });
      state.inspect = info;
      const outNameEl = el("swf-out-name");
      if (outNameEl) outNameEl.value = info.default_name || "";
      renderInspectResult();
      toast(`已识别 ${info.sequences.length} 个动作（共 ${info.total_frames} 帧）`);
    } catch (e) {
      state.inspect = null;
      if (summaryEl) summaryEl.innerHTML = `<span style="color:var(--danger)">解析失败：${esc(e.message)}</span>`;
      const tbody = el("swf-seq-tbody");
      if (tbody) tbody.innerHTML = "";
      toast(e.message, true);
    } finally {
      if (btn) btn.disabled = false;
      pollLogs();
    }
  }

  function renderInspectResult() {
    const info = state.inspect;
    const summaryEl = el("swf-inspect-summary");
    const box = el("swf-inspect-box");
    const tbody = el("swf-seq-tbody");
    const soundOpt = el("swf-opt-sounds-wrap");
    if (!info) {
      if (box) box.style.display = "none";
      return;
    }
    if (box) box.style.display = "block";
    const fpsEl = el("swf-fps-override");
    if (fpsEl) fpsEl.placeholder = `默认 ${info.fps || 25} FPS`;

    const hitSrcTip = info.hit_source === "as3"
      ? `<span class="tag tag-teal">AS3 命中帧已自动识别</span>`
      : `<span class="tag tag-boss">按帧比例预估 / 留空自动识别</span>`;
    const sndTip = info.sound_count > 0
      ? `<span class="tag tag-skin">含 ${info.sound_count} 段内置语音</span>`
      : `<span class="tag">无内置音频</span>`;
    const isCommunity = !!(state.officialMeta && state.officialMeta.community_id);
    const isOfficialFetch = !!(state.officialMeta && state.officialMeta.official_pid && !isCommunity);
    const vecTip = info.is_bitmap_heavy
      ? (isOfficialFetch
          ? `<span class="tag tag-warn">⚠️ 位图偏多 (${info.bitmap_count || 0})</span>`
          : `<span class="tag">含 ${info.bitmap_count || 0} 张位图</span>`)
      : `<span class="tag tag-ok">✅ 纯矢量 (${info.shape_count || 0} 曲线) · 极适合 8K 重制</span>`;
    const offTag = (isCommunity && state.officialMeta.official_pid)
      ? `<span class="tag tag-teal">🎭 玩家自制 · 适配 #${esc(state.officialMeta.official_pid)}${state.officialMeta.pet_name ? " " + esc(state.officialMeta.pet_name) : ""}</span>`
      : (isOfficialFetch
          ? `<span class="tag tag-teal">🌐 官服 #${esc(state.officialMeta.official_pid)}${state.officialMeta.pet_name ? " " + esc(state.officialMeta.pet_name) : ""}</span>`
          : "");
    const showHint = !!(info.remaster_hint && !(info.is_bitmap_heavy && !isOfficialFetch));
    const hintHtml = showHint
      ? `<div style="margin-top:6px;padding:6px 10px;border-radius:8px;background:${info.is_bitmap_heavy ? "var(--amber-soft)" : "var(--teal-soft)"};color:${info.is_bitmap_heavy ? "var(--amber)" : "var(--teal)"};font-size:12px">${info.is_bitmap_heavy ? "⚠️" : "💎"} ${esc(info.remaster_hint)}</div>`
      : "";
    const warnHtml = info.filter_warning
      ? `<div style="margin-top:6px;padding:6px 10px;border-radius:8px;background:var(--amber-soft);color:var(--amber);font-size:12px">⚠️ ${esc(info.filter_warning)}</div>`
      : "";

    if (summaryEl) {
      summaryEl.innerHTML =
        `<div class="row" style="gap:8px;flex-wrap:wrap">` +
        `<span><b>${esc(info.filename)}</b> (${esc(info.sig)} v${info.swf_version} · ${info.fps} FPS · 共 <b>${info.total_frames}</b> 帧)</span>` +
        `${offTag}${hitSrcTip}${vecTip}${sndTip}` +
        `</div>${hintHtml}${warnHtml}`;
    }

    if (soundOpt) {
      soundOpt.style.display = info.sound_count > 0 ? "inline-flex" : "none";
    }

    if (tbody) {
      tbody.innerHTML = (info.sequences || []).map(s => {
        const isStandby = s.name === "standby";
        const hitStr = (s.hit_frames || []).join(", ");
        const ancTxt = s.anchor_frame === -1 ? "尾帧 (-1)" : `第 ${s.anchor_frame + 1} 帧`;
        return `
          <tr>
            <td>
              <input type="checkbox" class="swf-seq-chk" data-seq="${esc(s.name)}" checked ${isStandby ? "disabled title='待机动作必须包含以建立坐标系'" : ""} />
            </td>
            <td><b>${esc(s.label)}</b> <span style="color:var(--text-muted);font-size:11.5px">(${esc(s.name)})</span></td>
            <td><code>#${esc(s.cid)}</code></td>
            <td>${s.frame_count} 帧</td>
            <td style="font-size:12px;color:var(--text-sec)">${ancTxt}</td>
            <td>
              <input class="input swf-hit-in" data-seq="${esc(s.name)}" value="${esc(hitStr)}"
                placeholder="${isStandby ? "待机无需命中帧" : "例 123（留空自动识别）"}"
                ${isStandby ? "disabled" : ""}
                style="padding:4px 8px;font-size:12px;min-width:130px" />
            </td>
          </tr>`;
      }).join("");
    }
  }

  function onCompileModeChange() {
    const mode = (el("swf-compile-mode") && el("swf-compile-mode").value) || "vector_parts";
    const zoomSel = el("swf-zoom");
    const zoomLbl = el("swf-zoom-label");
    if (mode === "vector_parts") {
      if (zoomLbl) zoomLbl.textContent = "部件清晰度（部件引擎下 1.5x 也极快）";
      if (zoomSel && zoomSel.value === "1.0") zoomSel.value = "1.5";
    } else {
      if (zoomLbl) zoomLbl.textContent = "渲染清晰度（逐帧烘焙建议选 1.0x 防耗时）";
      if (zoomSel && (zoomSel.value === "1.5" || zoomSel.value === "2.0")) zoomSel.value = "1.0";
    }
  }

  function collectCompilePayload() {
    const swfPath = (el("swf-file-path") && el("swf-file-path").value.trim()) || "";
    if (!swfPath) throw new Error("请先选择 Flash .swf 文件");

    const selected_seqs = [];
    const hit_overrides = {};
    document.querySelectorAll(".swf-seq-chk").forEach(chk => {
      if (chk.checked) selected_seqs.push(chk.dataset.seq);
    });
    document.querySelectorAll(".swf-hit-in").forEach(inp => {
      const seq = inp.dataset.seq;
      const raw = inp.value.trim();
      if (raw) {
        const nums = raw.split(/[,，\s]+/).map(x => parseInt(x, 10)).filter(n => !isNaN(n) && n >= 0);
        hit_overrides[seq] = nums;
      }
    });

    const compile_mode = (el("swf-compile-mode") && el("swf-compile-mode").value) || "vector_parts";
    const alignWrap = el("swf-opt-align-wrap");
    const alignChk = el("swf-chk-align-official");
    const offPid = (state.officialMeta && state.officialMeta.official_pid) ? String(state.officialMeta.official_pid) : "";
    const commId = (state.officialMeta && state.officialMeta.community_id) ? String(state.officialMeta.community_id) : "";
    const alignPid = (offPid && alignWrap && alignWrap.style.display !== "none" && alignChk && alignChk.checked) ? offPid : "";
    return {
      swf_path: swfPath,
      output_name: (el("swf-out-name") && el("swf-out-name").value.trim()) || "",
      compile_mode,
      zoom: parseFloat((el("swf-zoom") && el("swf-zoom").value) || (compile_mode === "vector_parts" ? "1.5" : "1.0")) || 1.5,
      tex_format: (el("swf-tex-fmt") && el("swf-tex-fmt").value) || "dxt5",
      fps_override: parseFloat((el("swf-fps-override") && el("swf-fps-override").value) || "0") || 0,
      scale_adjust: parseFloat((el("swf-scale-adjust") && el("swf-scale-adjust").value) || "1.0") || 1.0,
      offset_x: parseFloat((el("swf-offset-x") && el("swf-offset-x").value) || "0") || 0,
      offset_y: parseFloat((el("swf-offset-y") && el("swf-offset-y").value) || "0") || 0,
      export_head: el("swf-chk-head") ? el("swf-chk-head").checked : true,
      export_sounds: el("swf-chk-sounds") ? el("swf-chk-sounds").checked : false,
      widescreen_curtain: el("swf-chk-widescreen") ? el("swf-chk-widescreen").checked : true,
      align_official_pid: alignPid,
      source_pid: offPid,
      source_community_id: commId,
      selected_seqs: selected_seqs.length ? selected_seqs : null,
      hit_overrides: Object.keys(hit_overrides).length ? hit_overrides : null,
    };
  }

  async function startCompile() {
    let payload;
    try {
      payload = collectCompilePayload();
    } catch (e) {
      return toast(e.message, true);
    }
    const btnStart = el("btn-swf-start");
    const btnCancel = el("btn-swf-cancel");
    if (btnStart) btnStart.disabled = true;
    try {
      const res = await api("swf_compile_start", payload);
      state.job = res.job;
      renderJobProgress();
      ensurePolling();
      if (btnCancel) btnCancel.style.display = "inline-flex";
      toast("已开始后台转换，请留意下方实时进度");
    } catch (e) {
      if (btnStart) btnStart.disabled = false;
      toast(e.message, true);
    }
    pollLogs();
  }

  async function cancelCompile() {
    try {
      await api("swf_compile_cancel", {});
      toast("已发送取消请求...");
    } catch (e) {
      toast(e.message, true);
    }
  }

  function ensurePolling() {
    if (state.pollTimer) return;
    state.pollTimer = setInterval(pollStatus, 550);
  }

  function stopPolling() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  async function pollStatus() {
    try {
      const res = await api("swf_compile_status", {});
      state.job = res.job;
      renderJobProgress();
      if (!res.job || res.job.status !== "running") {
        stopPolling();
        if (res.job && res.job.status === "done") {
          toast(`转换完成：${res.job.result ? res.job.result.bundle_filename : ""}`);
          await refreshLibrary();
          if (state.community.loaded) await loadCommunityList(false);
        } else if (res.job && res.job.status === "error") {
          toast(`转换失败：${res.job.error}`, true);
        } else if (res.job && res.job.status === "cancelled") {
          toast("SWF 转换已取消");
        }
        pollLogs();
      }
    } catch (e) {
      stopPolling();
    }
  }

  function renderJobProgress() {
    const job = state.job;
    const box = el("swf-progress-box");
    const bar = el("swf-progress-fill");
    const txt = el("swf-progress-text");
    const meta = el("swf-progress-meta");
    const btnStart = el("btn-swf-start");
    const btnCancel = el("btn-swf-cancel");
    if (!box) return;

    if (!job) {
      box.style.display = "none";
      if (btnStart) btnStart.disabled = false;
      if (btnCancel) btnCancel.style.display = "none";
      return;
    }

    box.style.display = "block";
    const pct = Math.max(0, Math.min(100, Number(job.percent || 0)));
    if (bar) {
      bar.style.width = pct + "%";
      bar.style.background =
        job.status === "error" ? "var(--danger)" :
        job.status === "cancelled" ? "var(--amber)" :
        job.status === "done" ? "var(--ok)" : "var(--teal)";
    }
    if (txt) txt.textContent = job.message || "";
    const parts = [`${pct}%`];
    if (job.overall_total > 0) parts.push(`${job.overall_done || 0}/${job.overall_total} 帧`);
    if (job.elapsed_sec != null) parts.push(`耗时 ${job.elapsed_sec}s`);
    if (meta) meta.textContent = parts.join(" · ");

    const running = job.status === "running";
    if (btnStart) btnStart.disabled = running;
    if (btnCancel) btnCancel.style.display = running ? "inline-flex" : "none";
  }

  async function refreshLibrary() {
    try {
      const res = await api("swf_list", {});
      state.bundles = res.items || [];
      renderBundlesLibrary();
    } catch (e) {
      toast(e.message, true);
    }
  }

  function renderBundlesLibrary() {
    const grid = el("swf-lib-grid");
    const cntEl = el("swf-lib-count");
    if (!grid) return;
    const list = state.bundles || [];
    if (cntEl) cntEl.textContent = `${list.length} 个成品`;
    if (!list.length) {
      grid.innerHTML = `<div style="color:var(--text-muted);font-size:13px;padding:10px">暂无已转换的 .bundle，选中上方 .swf 文件即可一键编译。</div>`;
      return;
    }
    const bust = Date.now();
    grid.innerHTML = list.map(b => {
      const bn = b.bundle_filename;
      const avaHtml = b.head_filename
        ? `<img src="/api/swf/head/${encodeURIComponent(b.head_filename)}?v=${bust}" alt="" style="width:100%;height:100%;object-fit:cover;border-radius:10px" />`
        : `<span style="font-size:20px">📦</span>`;
      const seqNames = (b.sequences || []).map(s => s.label || s.name).join(" / ");
      const infoLine = [
        formatBytes(b.size_bytes),
        b.atlas_size ? `${b.atlas_size}px` : "",
        b.tex_format ? String(b.tex_format).toUpperCase() : "",
        b.total_frames ? `${b.total_frames}帧` : "",
      ].filter(Boolean).join(" · ");
      const audioTag = (b.audio_files && b.audio_files.length)
        ? `<span class="tag tag-skin">${b.audio_files.length} 语音</span>`
        : "";
      const headTag = b.head_filename ? `<span class="tag tag-teal">含头像</span>` : "";
      const modeTag = b.compile_mode === "vector_parts"
        ? `<span class="tag tag-ok">⚡部件超清</span>`
        : `<span class="tag tag-boss">逐帧烘焙</span>`;
      return `
        <div class="swf-lib-card">
          <div class="row" style="gap:10px;align-items:center;flex-wrap:nowrap">
            <div class="avatar-box" style="width:52px;height:52px;flex-shrink:0">${avaHtml}</div>
            <div style="min-width:0;flex:1">
              <div style="font-weight:700;font-size:13.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis" title="${esc(bn)}">${esc(b.name || bn)}</div>
              <div style="font-size:11.5px;color:var(--text-sec);margin-top:2px">${esc(infoLine)}</div>
              <div class="row" style="gap:5px;margin-top:4px">${modeTag}${headTag}${audioTag}</div>
            </div>
          </div>
          ${seqNames ? `<div style="font-size:11.5px;color:var(--text-muted);margin-top:6px">动作：${esc(seqNames)}</div>` : ""}
          <div style="font-size:11px;color:var(--text-muted);margin-top:3px">${esc(b.created_at || "")}</div>
          <div class="row" style="gap:6px;margin-top:10px;flex-wrap:wrap">
            <button class="btn btn-sm btn-teal" style="flex:1;justify-content:center" onclick="swfStudio.previewBundle('${esc(bn)}','${esc(b.name || bn)}')">🎬 预览动作</button>
            <button class="btn btn-sm btn-primary" style="flex:1;justify-content:center" onclick="swfStudio.openApplyModal('${esc(bn)}')">🚀 装到精灵</button>
            <button class="btn btn-sm btn-danger" title="删除此成品" onclick="swfStudio.deleteBundle('${esc(bn)}')">🗑️ 删除</button>
          </div>
        </div>`;
    }).join("");
  }

  function previewBundle(bundleName, title) {
    if (typeof window.loadCustomBundleAnim === "function") {
      window.loadCustomBundleAnim(bundleName, title);
    } else {
      toast("动画预览模块尚未就绪", true);
    }
  }

  function openApplyModal(bundleName, preferredPid = "") {
    state.applyTargetBundle = bundleName;
    const item = (state.bundles || []).find(x => x.bundle_filename === bundleName);
    const modal = el("swf-apply-modal");
    if (!modal) return;
    const lblB = el("swf-apply-bundle-name");
    if (lblB) lblB.textContent = bundleName;
    const inpLbl = el("swf-apply-label");
    if (inpLbl) inpLbl.value = `SWF自制：${item ? (item.name || bundleName) : bundleName}`;
    const chkHead = el("swf-apply-use-head");
    const headRow = el("swf-apply-head-row");
    if (chkHead && headRow) {
      const hasHead = !!(item && item.head_filename);
      headRow.style.display = hasHead ? "flex" : "none";
      chkHead.checked = hasHead;
    }
    const voiceRow = el("swf-apply-voice-row");
    const voiceInfo = el("swf-apply-voice-info");
    const voiceChips = el("swf-apply-voice-chips");
    const chkVoice = el("swf-apply-use-voice");
    if (voiceRow && voiceInfo && chkVoice) {
      const ev = (item && item.embedded_voices) || {};
      const keys = Object.keys(ev);
      if (keys.length) {
        const cnMap = { appear: "🌟登场", attack: "⚔️物攻", sa: "✨特攻", cp: "🛡️属性" };
        const appearTip = item.has_embedded_appear_voice ? "（登场语音已内置在模型包中；点胶囊可先试听）" : "";
        voiceInfo.textContent = `🎙️ 检测到 ${keys.length} 条内嵌语音${appearTip}`;
        if (voiceChips) {
          const bdir = item.bundle_path ? item.bundle_path.replace(/[\\/][^\\/]+$/, "") : "";
          const sep = bdir.includes("/") && !bdir.includes("\\") ? "/" : "\\";
          const audDir = bdir && item.audio_dir ? bdir + sep + item.audio_dir : "";
          voiceChips.innerHTML = keys
            .map((k) => {
              const v = ev[k];
              const fp = audDir && v.wav_filename ? audDir + sep + v.wav_filename : "";
              const lbl = `${cnMap[k] || k} ${v.duration}s`;
              return fp
                ? `<button type="button" class="btn btn-sm" style="padding:3px 9px;font-size:11.5px" onclick="window.skillFxStudio && skillFxStudio.playAudioPath(${JSON.stringify(fp).replace(/"/g, '&quot;')})">▶️ ${lbl}</button>`
                : `<span class="tag">${lbl}</span>`;
            })
            .join("");
        }
        voiceRow.style.display = "block";
        chkVoice.checked = true;
      } else {
        voiceRow.style.display = "none";
        if (voiceChips) voiceChips.innerHTML = "";
        chkVoice.checked = false;
      }
    }
    modal.classList.add("open");
    const initPid = String(preferredPid || (item && item.source_pid) || "").trim();
    const pidEl = el("swf-apply-pid");
    if (window.PetPicker) {
      if (!window.PetPicker.get("swf-apply-pid")) {
        window.PetPicker.attach("swf-apply-pid", {
          mode: "multi",
          emptyHint: "可搜索中文名或序号连续点选多只精灵，一次同时写入",
        });
      }
      window.PetPicker.setPids("swf-apply-pid", initPid ? [initPid] : []);
    } else if (pidEl) {
      pidEl.value = initPid;
    }
    if (pidEl) setTimeout(() => pidEl.focus(), 50);
  }

  function closeApplyModal() {
    state.applyCustomHeadB64 = "";
    const cropBtn = el("btn-swf-apply-crop");
    if (cropBtn) cropBtn.textContent = "✂️ 微调头像";
    if (window.PetPicker) window.PetPicker.closeAll();
    const modal = el("swf-apply-modal");
    if (modal) modal.classList.remove("open");
  }

  function openApplyAvatarCrop() {
    if (!window.AvatarCropper) return;
    const pids = window.PetPicker
      ? window.PetPicker.getIds("swf-apply-pid")
      : String((el("swf-apply-pid") && el("swf-apply-pid").value) || "").split(/[\s,，、]+/).filter(x => /^\d+$/.test(x));
    window.AvatarCropper.open({
      title: `✂️ 微调成品头像 · ${state.applyTargetBundle || ""}`,
      targetPid: pids[0] || "",
      bundleName: state.applyTargetBundle || "",
      confirmLabel: "✅ 使用此微调头像",
      onConfirm: (dataUrl) => {
        state.applyCustomHeadB64 = dataUrl || "";
        const chk = el("swf-apply-use-head");
        if (chk) chk.checked = true;
        const cropBtn = el("btn-swf-apply-crop");
        if (cropBtn) cropBtn.textContent = "✂️ 已微调·重调";
        toast("已选定微调头像，点击「确认写入游戏」一并生效！");
      },
    });
  }

  async function confirmApplyBundle() {
    const pids = window.PetPicker
      ? window.PetPicker.getIds("swf-apply-pid")
      : String((el("swf-apply-pid") && el("swf-apply-pid").value) || "").split(/[\s,，、]+/).filter(x => /^\d+$/.test(x));
    if (!pids.length) return toast("请搜索并选择至少一只目标精灵（支持多选）", true);
    const useHead = el("swf-apply-use-head") ? el("swf-apply-use-head").checked : true;
    const sourceLabel = (el("swf-apply-label") && el("swf-apply-label").value.trim()) || "";
    const btn = el("btn-swf-apply-confirm");
    if (btn) btn.disabled = true;
    const okPids = [];
    const failMsgs = [];
    let lastState = null;
    try {
      for (let i = 0; i < pids.length; i++) {
        const pid = pids[i];
        if (btn) btn.textContent = pids.length > 1 ? `⏳ 写入中 (${i + 1}/${pids.length})...` : "⏳ 正在写入...";
        try {
          const useVoice = el("swf-apply-use-voice") ? el("swf-apply-use-voice").checked : false;
          const voiceSpeed = Number((el("swf-apply-voice-speed") && el("swf-apply-voice-speed").value) || 2.0);
          const res = await api("swf_apply_bundle", {
            target_pid: pid,
            bundle_name: state.applyTargetBundle,
            use_head: useHead,
            source_label: sourceLabel,
            custom_head_b64: useHead ? (state.applyCustomHeadB64 || "") : "",
            apply_embedded_skill_voice: useVoice,
            skill_voice_speed_guard: voiceSpeed,
          });
          lastState = res.state;
          okPids.push(pid);
        } catch (err) {
          failMsgs.push(`#${pid}: ${err.message}`);
        }
      }
      if (lastState) renderState(lastState);
      if (okPids.length && !failMsgs.length) {
        closeApplyModal();
        toast(
          okPids.length === 1
            ? `已将 ${state.applyTargetBundle} 安装到精灵 #${okPids[0]}，重启游戏生效！`
            : `批量安装成功！已将 ${state.applyTargetBundle} 同时装入 ${okPids.length} 只精灵（${okPids.map(x => "#" + x).join("、")}），重启游戏生效！`
        );
      } else if (okPids.length) {
        toast(`成功装入 ${okPids.length} 只，失败 ${failMsgs.length} 只：${failMsgs.join("；")}`, true);
      } else {
        toast(`安装失败：${failMsgs.join("；")}`, true);
      }
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "⚡ 确认写入游戏";
      }
      pollLogs();
    }
  }

  async function deleteBundle(bundleName) {
    if (!confirm(`确定删除已转换的成品「${bundleName}」及配套头像/元信息吗？`)) return;
    try {
      const res = await api("swf_delete", { bundle_name: bundleName });
      state.bundles = res.items || [];
      renderBundlesLibrary();
      if (state.community.loaded) await loadCommunityList(false);
      toast(`已删除 ${bundleName}`);
    } catch (e) {
      toast(e.message, true);
    }
    pollLogs();
  }

  // -------------------------------------------------------------------------
  // Tab 7: Cloud Player-made Flash .swf Showcase (community_swf)
  // -------------------------------------------------------------------------
  async function onCommunityTabOpen() {
    if (!state.community.loaded) {
      await loadCommunityList(false);
    } else {
      await loadCommunityList(false);
    }
  }

  async function loadCommunityList(refreshRemote = false) {
    const btn = el("btn-cswf-refresh-remote");
    if (refreshRemote && btn) btn.disabled = true;
    try {
      const cat = await api("community_swf_list", { refresh_remote: !!refreshRemote });
      state.community.catalog = cat;
      state.community.loaded = true;
      updateCommunityStats(cat);
      renderCommunityGrid();
      if (refreshRemote) {
        if (cat.remote_error) {
          toast(`云端同步失败，沿用本地基线：${cat.remote_error}`, true);
        } else {
          toast(`已同步云端皮肤目录（共 ${(cat.items || []).length} 款）`);
        }
      }
    } catch (e) {
      toast(e.message, true);
    } finally {
      if (refreshRemote && btn) btn.disabled = false;
      if (refreshRemote) pollLogs();
    }
  }

  function buildCommunityCards(items) {
    const cards = [];
    const groupMap = new Map();
    for (const rawIt of items || []) {
      const gid = String(rawIt.group_id || "").trim();
      if (!gid) {
        cards.push({ key: rawIt.id, isMultiForm: false, groupId: "", forms: [rawIt] });
      } else {
        let g = groupMap.get(gid);
        if (!g) {
          g = { key: gid, isMultiForm: true, groupId: gid, forms: [] };
          groupMap.set(gid, g);
          cards.push(g);
        }
        g.forms.push(rawIt);
      }
    }
    const selMap = state.community.selectedFormByGroup || {};
    return cards.map(g => {
      const forms = [...g.forms].sort((a, b) => (a.form_order ?? 0) - (b.form_order ?? 0));
      const isMulti = forms.length > 1;
      const pickedId = isMulti ? selMap[g.groupId] : forms[0].id;
      const active = forms.find(f => f.id === pickedId) || forms[0];
      return {
        isMultiForm: isMulti,
        groupId: g.groupId,
        cardTitle: isMulti ? (active.group_title || active.title) : active.title,
        category: forms[0].category,
        forms,
        active,
        downloadedAny: forms.some(f => !!f.downloaded),
        downloadedAll: forms.every(f => !!f.downloaded),
        compiledCount: forms.filter(f => !!f.compiled_bundle).length,
      };
    });
  }

  function updateCommunityStats(cat) {
    if (!cat) return;
    const cards = buildCommunityCards(cat.items || []);
    const c = { all: cards.length, downloaded: 0 };
    cards.forEach(card => {
      if (card.category) c[card.category] = (c[card.category] || 0) + 1;
      if (card.downloadedAny) c.downloaded += 1;
    });
    ["all", "taiwan", "fanmade_epic", "classic_team", "puni_hamo", "downloaded"].forEach(k => {
      const sp = el(`cnt-cswf-${k}`);
      if (sp) sp.textContent = String(c[k] || 0);
    });
    const st = el("cswf-stats");
    if (st) {
      const rawCnt = cat.counts || {};
      const totalMb = ((cat.total_bytes || 0) / 1048576).toFixed(1);
      const dlMb = ((cat.downloaded_bytes || 0) / 1048576).toFixed(2);
      const compiledCnt = (cat.items || []).filter(x => !!x.compiled_bundle).length;
      st.innerHTML =
        `共收录 <b>${cards.length}</b> 款（${(cat.items || []).length} 个 SWF，云端总计 ${totalMb} MB，不占 EXE 体积） · 已缓存 <b>${rawCnt.downloaded || 0}</b> 个 SWF（${dlMb} MB） · 已转制入库 <b>${compiledCnt}</b> 个`;
    }
  }

  function setCommunityFilter(cat) {
    state.community.filter = cat || "all";
    document.querySelectorAll("#cswf-filter-tabs .tab-chip").forEach(b => {
      b.classList.toggle("active", b.dataset.cswfCat === state.community.filter);
    });
    renderCommunityGrid();
  }

  function selectCommunityForm(groupId, formId) {
    if (!state.community.selectedFormByGroup) state.community.selectedFormByGroup = {};
    state.community.selectedFormByGroup[groupId] = formId;
    renderCommunityGrid();
  }

  function toggleCommunitySummary(itemId) {
    if (!itemId) return;
    state.community.expandedSummaries[itemId] = !state.community.expandedSummaries[itemId];
    renderCommunityGrid();
  }

  function renderCommunityGrid() {
    const grid = el("cswf-grid");
    const cat = state.community.catalog;
    if (!grid) return;
    if (!cat || !(cat.items || []).length) {
      grid.innerHTML = `<div style="color:var(--text-muted);font-size:13px;padding:12px">正在加载玩家自制 SWF 目录...</div>`;
      return;
    }
    const q = ((el("cswf-search") && el("cswf-search").value) || "").trim().toLowerCase();
    const flt = state.community.filter || "all";
    const cards = buildCommunityCards(cat.items || []).filter(card => {
      if (flt === "downloaded" && !card.downloadedAny) return false;
      if (flt !== "all" && flt !== "downloaded" && card.category !== flt) return false;
      if (q) {
        const hay = (
          `${card.cardTitle || ""} ` +
          card.forms.map(f => `${f.title || ""} ${f.form_label || ""} ${f.author || ""} ${f.target_name || ""} ${f.target_pid || ""} ${f.category_label || ""} ${(f.tags || []).join(" ")} ${f.summary || ""}`).join(" ")
        ).toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    if (!cards.length) {
      grid.innerHTML = `<div style="color:var(--text-muted);font-size:13px;padding:12px">当前筛选下没有匹配的 SWF 皮肤，请换个关键词或分类试试。</div>`;
      return;
    }

    grid.innerHTML = cards.map(card => {
      const it = card.active;
      const groupBusy = card.isMultiForm && state.community.busyId === card.groupId;
      const busy = state.community.busyId === it.id || groupBusy;
      let statusBadge = "";
      if (it.compiled_bundle) {
        statusBadge = `<span class="builtin-cache-badge" style="color:var(--ok);border:1px solid rgba(34,197,94,0.45)">✅ 已转制</span>`;
      } else if (it.downloaded) {
        statusBadge = `<span class="builtin-cache-badge" style="color:var(--teal);border:1px solid rgba(20,184,166,0.45)">💾 已下载 SWF</span>`;
      } else {
        statusBadge = `<span class="builtin-cache-badge" style="color:#93c5fd;border:1px solid rgba(59,130,246,0.35)">☁️ ${formatBytes(it.size_bytes)}</span>`;
      }
      const dualBadge = card.isMultiForm
        ? `<span class="cswf-dual-badge">✨ 双形态</span>`
        : "";
      const formTabsHtml = card.isMultiForm
        ? `<div class="cswf-form-tabs">${card.forms.map(f => {
            const prefix = f.compiled_bundle ? "✅ " : (f.downloaded ? "💾 " : "");
            const lbl = `${prefix}${esc(f.form_label || f.title)} (#${esc(f.target_pid)})`;
            return `<button type="button" class="cswf-form-tab${f.id === it.id ? " active" : ""}" onclick="swfStudio.selectCommunityForm('${esc(card.groupId)}','${esc(f.id)}')">${lbl}</button>`;
          }).join("")}</div>`
        : "";
      const authorBadge = it.author
        ? `<span class="tag tag-teal" title="皮肤原作者">🎬 ${esc(it.author)}</span>`
        : "";
      const tgtBadge = it.target_pid
        ? `<span class="tag tag-skin" title="List.ini 适配目标">适配 #${esc(it.target_pid)} ${esc(it.target_name || "")}</span>`
        : "";
      const vecBadge = it.is_bitmap_heavy
        ? `<span class="tag tag-boss">体积较大</span>`
        : `<span class="tag tag-ok">纯矢量 · ${it.shape_count || 0}部件</span>`;
      const sndBadge = it.sound_count > 0
        ? `<span class="tag tag-teal">含 ${it.sound_count} 语音</span>`
        : "";
      const tagsHtml = (it.tags || []).slice(0, 3).map(t => `<span class="tag">${esc(t)}</span>`).join("");

      const mainBtnTxt = busy
        ? "⏳ 正在拉取..."
        : (it.downloaded ? "⚡ 载入工坊转换" : `⬇️ 下载 (${formatBytes(it.size_bytes)}) 并转换`);

      const rawSummary = String(it.summary || "");
      const isLongSummary = rawSummary.length > 56;
      const isSummaryExp = !!(state.community.expandedSummaries && state.community.expandedSummaries[it.id]);
      const summaryHtml = rawSummary
        ? (isLongSummary
          ? `<div class="cswf-summary-wrap"><div class="cswf-summary-text expandable${isSummaryExp ? "" : " clamped"}" onclick="swfStudio.toggleCommunitySummary('${esc(it.id)}')" title="${isSummaryExp ? "点击收起简介" : "点击展开完整设定"}">${esc(rawSummary)}</div><button type="button" class="cswf-summary-toggle" onclick="swfStudio.toggleCommunitySummary('${esc(it.id)}')">${isSummaryExp ? "收起简介 ▴" : "展开完整设定 ▾"}</button></div>`
          : `<div class="cswf-summary-wrap">${esc(rawSummary)}</div>`)
        : "";

      return `
        <div class="builtin-card">
          <div class="builtin-hero">
            <img class="hero-preview" src="${esc(it.preview_url)}" loading="lazy" alt="${esc(it.title)}" />
            ${dualBadge}
            ${statusBadge}
          </div>
          <div class="builtin-body">
            <div style="font-weight:700;font-size:14.5px;color:var(--text-primary)">${esc(card.cardTitle)}</div>
            ${formTabsHtml}
            <div class="row" style="gap:5px;flex-wrap:wrap">${authorBadge}${tgtBadge}${vecBadge}${sndBadge}</div>
            ${summaryHtml}
            <div class="row" style="gap:4px;flex-wrap:wrap">${tagsHtml} · <span style="font-size:11px;color:var(--text-muted)">${(it.sequences || []).length}动作 / ${it.total_frames || 0}帧</span></div>
            <div class="row" style="gap:6px;margin-top:auto;padding-top:6px;flex-wrap:wrap">
              <button class="btn btn-sm btn-primary" style="flex:1;justify-content:center" ${busy ? "disabled" : ""} onclick="swfStudio.downloadAndOpenCommunity('${esc(it.id)}')">${mainBtnTxt}</button>
              ${it.target_pid ? `<button class="btn btn-sm" onclick="window.CompareSlider&&CompareSlider.openModal({title:'↔️ SWF 换肤对比 · ${esc(it.title)}',beforeUrl:'/api/pet_thumb/${esc(it.target_pid)}?orig=1&size=512',afterUrl:'${esc(it.preview_url)}',beforeLabel:'官方原版 #${esc(it.target_pid)} ${esc(it.target_name || "")}',afterLabel:'${esc(it.title)}'})" title="左右拖动滑块对比官方原版与该自制皮肤">↔️ 对比</button>` : ""}
              ${card.isMultiForm && !card.downloadedAll ? `<button class="btn btn-sm btn-teal" ${busy ? "disabled" : ""} onclick="swfStudio.downloadCommunityGroup('${esc(card.groupId)}')" title="一次性缓存原形态与变形后两份 SWF">${groupBusy ? "⏳ 下载中..." : "⬇️ 连下双形态"}</button>` : ""}
              ${it.compiled_bundle ? `<button class="btn btn-sm btn-teal" onclick="swfStudio.previewBundle('${esc(it.compiled_bundle)}','${esc(it.title)}')" title="预览已转换动画">🎬 预览</button>` : ""}
              ${it.compiled_bundle ? `<button class="btn btn-sm btn-ok" onclick="swfStudio.openApplyModal('${esc(it.compiled_bundle)}','${esc(it.target_pid || "")}')" title="支持搜索并多选精灵同时装入">🚀 装入精灵</button>` : ""}
              ${it.downloaded ? `<button class="btn btn-sm" onclick="swfStudio.deleteCommunityCache('${esc(it.id)}')" title="清理此 SWF 下载缓存">🗑️ 清理</button>` : ""}
            </div>
          </div>
        </div>`;
    }).join("");
  }

  let cswfDlTimer = null;

  function _fmtBytes(n) {
    if (n >= 1048576) return (n / 1048576).toFixed(2) + " MB";
    if (n >= 1024) return Math.round(n / 1024) + " KB";
    return (n || 0) + " B";
  }

  function renderCommunityDlBar(job) {
    const bar = el("cswf-dl-bar");
    if (!bar) return;
    if (!job || job.status === "idle" || job.status === "cancelled" || job.status === "done") {
      bar.style.display = "none";
      return;
    }
    bar.style.display = "block";
    const paused = !!job.paused || job.status === "paused";
    const qTag = (job.queue_total || 1) > 1 ? ` [${job.queue_index || 1}/${job.queue_total}]` : "";
    if (el("cswf-dl-title")) el("cswf-dl-title").textContent = `${paused ? "⏸" : "⬇️"} ${job.title || job.item_id || ""}${qTag}`;
    if (el("cswf-dl-node")) el("cswf-dl-node").textContent = job.source_id || "gh_proxy";
    if (el("btn-cswf-dl-pause")) el("btn-cswf-dl-pause").style.display = paused ? "none" : "inline-flex";
    if (el("btn-cswf-dl-resume")) el("btn-cswf-dl-resume").style.display = paused ? "inline-flex" : "none";
    const tot = job.total_bytes || 0;
    const dl = job.downloaded_bytes || 0;
    const pct = tot > 0 ? Math.min(100, Math.round((dl * 100) / tot)) : 0;
    if (el("cswf-dl-fill")) {
      el("cswf-dl-fill").style.width = `${pct}%`;
      el("cswf-dl-fill").style.background = paused ? "#f59e0b" : "var(--teal)";
    }
    if (el("cswf-dl-status")) el("cswf-dl-status").textContent = job.status_text || (paused ? "已暂停" : "下载中...");
    const spd = job.speed_bps > 0 ? ` · ${_fmtBytes(job.speed_bps)}/s` : "";
    if (el("cswf-dl-stats")) {
      el("cswf-dl-stats").textContent = tot > 0 ? `${_fmtBytes(dl)} / ${_fmtBytes(tot)} (${pct}%)${spd}` : `${_fmtBytes(dl)}${spd}`;
    }
  }

  async function _finishCommunityOpen(res, fallbackId) {
    const it = (res && res.item) || {};
    const info = (res && res.inspect) || {};
    state.officialMeta = {
      official_pid: it.target_pid ? String(it.target_pid) : "",
      can_align_official: false,
      pet_name: it.target_name || "",
      community_id: it.id || fallbackId || "",
    };
    state.inspect = info;
    setAlignOfficialOption(false);
    switchToSwfTab();
    await onTabOpen();

    if (el("swf-file-path")) el("swf-file-path").value = (res && res.swf_path) || "";
    if (el("swf-out-name")) el("swf-out-name").value = it.title || info.default_name || "";
    const modeSel = el("swf-compile-mode");
    const zoomSel = el("swf-zoom");
    if (modeSel) modeSel.value = "vector_parts";
    onCompileModeChange();
    if (zoomSel && it.recommended_zoom) zoomSel.value = String(it.recommended_zoom);
    const sndChk = el("swf-chk-sounds");
    if (sndChk) sndChk.checked = (info.sound_count || 0) > 0;

    renderInspectResult();
    await loadCommunityList(false);
    const srcTip = res && res.from_cache ? "命中本地缓存" : `已从云端下载（${(res && res.source) || "mirror"}）`;
    toast(`${it.title || fallbackId} ${srcTip}，点击「⚡ 开始转换为 .bundle」即可生成！`);
  }

  function startCommunityDlPoller(fallbackId) {
    if (cswfDlTimer) clearInterval(cswfDlTimer);
    cswfDlTimer = setInterval(async () => {
      try {
        const resp = await api("community_swf_download_status", {});
        const job = resp && resp.job;
        renderCommunityDlBar(job);
        if (!job || job.status === "idle" || job.status === "cancelled") {
          clearInterval(cswfDlTimer);
          cswfDlTimer = null;
          state.community.busyId = "";
          renderCommunityGrid();
        } else if (job.status === "done") {
          clearInterval(cswfDlTimer);
          cswfDlTimer = null;
          state.community.busyId = "";
          if (job.send_to_workshop && job.result && job.result.inspect) {
            await _finishCommunityOpen(job.result, fallbackId);
          } else {
            await loadCommunityList(false);
            toast("SWF 下载完成并已校验通过！");
          }
          renderCommunityGrid();
          pollLogs();
        }
      } catch (_) {}
    }, 250);
  }

  async function controlCommunityDownload(action) {
    try {
      const resp = await api("community_swf_download_control", { action });
      const job = resp && resp.job;
      renderCommunityDlBar(job);
      if (action === "cancel") {
        if (cswfDlTimer) { clearInterval(cswfDlTimer); cswfDlTimer = null; }
        state.community.busyId = "";
        renderCommunityGrid();
        toast("已取消下载并清理断点");
      } else if (action === "pause") {
        toast("已暂停下载，点「继续」可断点续传");
      } else if (action === "resume") {
        startCommunityDlPoller(job && job.item_id);
      }
    } catch (e) {
      toast(e.message, true);
    }
  }

  async function downloadCommunityGroup(groupId) {
    const cat = state.community.catalog;
    const cards = buildCommunityCards((cat && cat.items) || []);
    const card = cards.find(c => c.groupId === groupId);
    if (!card) return;
    const active = card.active;
    const ids = card.forms.filter(f => !f.downloaded).map(f => f.id);
    if (!ids.includes(active.id)) ids.push(active.id);
    state.community.busyId = groupId;
    renderCommunityGrid();
    try {
      const resp = await api("community_swf_download_start", { ids, send_to_workshop: true });
      renderCommunityDlBar(resp && resp.job);
      startCommunityDlPoller(active.id);
    } catch (e) {
      state.community.busyId = "";
      renderCommunityGrid();
      toast(e.message, true);
    }
  }

  async function downloadAndOpenCommunity(itemId) {
    state.community.busyId = itemId;
    renderCommunityGrid();
    try {
      const resp = await api("community_swf_download_start", { id: itemId, send_to_workshop: true });
      renderCommunityDlBar(resp && resp.job);
      startCommunityDlPoller(itemId);
    } catch (e) {
      state.community.busyId = "";
      renderCommunityGrid();
      toast(e.message, true);
    }
  }

  async function deleteCommunityCache(itemId) {
    try {
      const res = await api("community_swf_delete_cache", { id: itemId });
      if (res.catalog) {
        state.community.catalog = res.catalog;
        updateCommunityStats(res.catalog);
        renderCommunityGrid();
      }
      toast(`已清理缓存：${res.filename || itemId}`);
    } catch (e) {
      toast(e.message, true);
    }
    pollLogs();
  }

  async function openOutDir() {
    const dir = (state.env && state.env.out_dir) || "";
    if (!dir) return toast("目录尚未初始化", true);
    try {
      await api("open_folder", { path: dir });
    } catch (e) {
      toast(e.message, true);
    }
  }

  window.swfStudio = {
    switchToSwfTab,
    onTabOpen,
    refreshEnv,
    onCompileModeChange,
    applyPreset,
    pickFfdec,
    pickSwf,
    fetchOfficialSwf,
    openFromCatalog,
    inspectCurrentSwf,
    startCompile,
    cancelCompile,
    refreshLibrary,
    previewBundle,
    openApplyModal,
    closeApplyModal,
    openApplyAvatarCrop,
    confirmApplyBundle,
    deleteBundle,
    openOutDir,
    onCommunityTabOpen,
    loadCommunityList,
    setCommunityFilter,
    selectCommunityForm,
    toggleCommunitySummary,
    renderCommunityGrid,
    downloadAndOpenCommunity,
    downloadCommunityGroup,
    controlCommunityDownload,
    deleteCommunityCache,
  };
})();
