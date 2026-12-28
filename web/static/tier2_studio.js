/* SeerSkin Studio — Tier-2 PC Studio (101 System/Battle SFX, Peak Jihad, PetBag UI, 36 Base Rooms, 506 Furnitures, Map Trail & Chat Bubbles) */
(function () {
  "use strict";

  let _verBump = Date.now();
  function bumpVer() { _verBump = Date.now(); }

  function esc(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  async function pickLocalFile(kind) {
    if (window.StudioUpload && typeof window.StudioUpload.pickFile === "function") {
      return await window.StudioUpload.pickFile({ kind });
    }
    const r = await api("pick_file", { kind });
    return (r && r.path) ? r.path : "";
  }

  async function withBusy(btn, msg, fn) {
    const oldHtml = btn ? btn.innerHTML : null;
    if (btn) {
      btn.disabled = true;
      btn.innerHTML = `<span class="btn-spin"></span>处理中...`;
    }
    try {
      if (msg) toast(msg, "info");
      return await fn();
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.innerHTML = oldHtml;
      }
    }
  }

  // =========================================================================
  // 1. 101 System & Battle SFX Studio (inside page-mediaui -> med-sub-sfx)
  // =========================================================================
  const sfxState = {
    bundle: "",
    onlyMod: false,
    timer: null,
    bundlesLoaded: false,
  };

  function sfxSearchInput() {
    clearTimeout(sfxState.timer);
    sfxState.timer = setTimeout(() => loadSfx(), 180);
  }

  function sfxSetBundle(b) {
    sfxState.bundle = b || "";
    loadSfx();
  }

  function sfxToggleMod(btn) {
    sfxState.onlyMod = !sfxState.onlyMod;
    if (btn) btn.classList.toggle("active", sfxState.onlyMod);
    loadSfx();
  }

  async function loadSfx() {
    const list = document.getElementById("med-sfx-list");
    const qEl = document.getElementById("med-sfx-search");
    const selEl = document.getElementById("med-sfx-bundle-sel");
    const cntEl = document.getElementById("med-sfx-count");
    if (!list) return;
    try {
      const data = await api("media_sfx_list", {
        query: qEl ? qEl.value.trim() : "",
        bundle: sfxState.bundle,
        only_modified: sfxState.onlyMod,
      });
      if (selEl && !sfxState.bundlesLoaded && (data.bundles || []).length) {
        sfxState.bundlesLoaded = true;
        const opts = [`<option value="">全部音效包 (${data.total_all || 0} 个)</option>`]
          .concat((data.bundles || []).map((b) => `<option value="${esc(b.bundle)}">${esc(b.label)} (${b.count})</option>`));
        selEl.innerHTML = opts.join("");
        selEl.value = sfxState.bundle;
      }
      if (cntEl) cntEl.textContent = `匹配 ${data.matched} / ${data.total_all} 个音效`;
      const items = data.items || [];
      if (!items.length) {
        list.innerHTML = `<div class="muted" style="padding:18px;text-align:center">未找到匹配的音效条目</div>`;
        return;
      }
      list.innerHTML = items.map((it) => `
        <div class="row" style="justify-content:space-between;padding:8px 11px;border-radius:9px;background:var(--bg);border:1px solid var(--border);margin-bottom:6px;gap:8px;flex-wrap:wrap">
          <div style="flex:1;min-width:210px">
            <div class="row" style="gap:6px;flex-wrap:wrap;align-items:center">
              <span class="tag ${it.is_core ? "tag-teal" : ""}" style="font-size:10.5px;padding:1px 6px">${esc(it.bundle_label)}</span>
              <b style="font-size:13px">${esc(it.title)}</b>
              ${it.modified ? `<span class="tag tag-teal" style="font-size:10.5px">已改: ${esc(it.mod_desc)}</span>` : ""}
            </div>
            <div style="font-size:11px;color:var(--text-muted);margin-top:2px">
              <code>${esc(it.clip)}</code> · ${it.duration}s · ${it.frequency}Hz · <code>${esc(it.bundle)}</code>
            </div>
          </div>
          <div class="row" style="gap:6px">
            <button class="btn btn-sm btn-teal" onclick="tier2Studio.playSfx('${esc(it.bundle)}','${esc(it.clip)}','${esc(it.title)}')">▶️ 试听</button>
            <button class="btn btn-sm" onclick="tier2Studio.exportSfx('${esc(it.bundle)}','${esc(it.clip)}',this)">⬇️ 导出</button>
            <button class="btn btn-sm btn-primary" onclick="tier2Studio.replaceSfx('${esc(it.bundle)}','${esc(it.clip)}','${esc(it.title)}',this)">🔊 替换音效</button>
            ${it.modified ? `<button class="btn btn-sm btn-danger" onclick="extStudios.mediaRestoreOne('${esc(it.entry_id)}',this)">↩️ 还原</button>` : ""}
          </div>
        </div>`).join("");
    } catch (e) {
      list.innerHTML = `<div class="muted" style="color:var(--danger)">加载音效失败：${esc(e.message)}</div>`;
    }
  }

  function playSfx(bundle, clip, title) {
    const aud = document.getElementById("med-sfx-player");
    const cap = document.getElementById("med-sfx-now-playing");
    if (!aud) return;
    aud.src = `/api/media/sfx_audio/${encodeURIComponent(bundle)}/${encodeURIComponent(clip)}?v=${_verBump}`;
    aud.play().catch(() => {});
    if (cap) cap.textContent = `正在试听：${title} (${clip})`;
  }

  async function exportSfx(bundle, clip, btn) {
    try {
      await withBusy(btn, `正在导出音效 ${clip}...`, async () => {
        const r = await api("media_sfx_export", { bundle, clip });
        toast(`已导出音效：${r.path}`, "ok");
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function replaceSfx(bundle, clip, title, btn) {
    try {
      const p = await pickLocalFile("audio");
      if (!p) return;
      await withBusy(btn, `正在无损重组音效包并替换「${title}」...`, async () => {
        const r = await api("media_sfx_replace", { bundle, clip, audio_path: p });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`已将「${title}」替换为 ${r.result.audio_name} (${r.result.duration}s)，重启游戏生效！`, "ok");
        await loadSfx();
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  // =========================================================================
  // 2. Tier-2 Workbench Page: Peak Jihad / PetBag / Base Rooms & Furniture / Trail & Bubbles
  // =========================================================================
  const t2State = {
    sub: "peak", // peak | petbag | room | trail
    peakMode: "visual_peak_first", // visual_peak_first | visual_peak_bp | sbg | peak_first | peak_bp
    petbagScene: "petbag_main", // petbag_main | petbag_storage
    petbagPack: "petbag_main", // petbag_main | petbag_modules
    roomMode: "room_bg", // room_bg | fitment
    sbgTimer: null,
    packGroup: {},
    packTimer: {},
  };

  function setSub(sub) {
    t2State.sub = sub;
    document.querySelectorAll(".t2-subtab").forEach((b) => b.classList.toggle("active", b.dataset.sub === sub));
    document.querySelectorAll(".t2-subpanel").forEach((p) => p.classList.toggle("active", p.id === "t2-sub-" + sub));
    if (sub === "peak") loadPeakView();
    else if (sub === "petbag") loadPetBagView();
    else if (sub === "room") loadRoomView();
    else if (sub === "trail") loadTrailView();
  }

  function setPeakMode(mode) {
    t2State.peakMode = mode;
    document.querySelectorAll(".t2-peak-mode-btn").forEach((b) => {
      const act = b.dataset.mode === mode;
      b.classList.toggle("active", act);
      b.classList.toggle("btn-primary", act);
    });
    loadPeakView();
  }

  function setPetBagScene(sceneId) {
    t2State.petbagScene = sceneId;
    document.querySelectorAll(".t2-petbag-scene-btn").forEach((b) => {
      const act = b.dataset.scene === sceneId;
      b.classList.toggle("active", act);
      b.classList.toggle("btn-primary", act);
    });
    if (window.uiVisualComposer) {
      window.uiVisualComposer.mount("t2-petbag-visual", sceneId, {
        onChanged: () => loadPetBagPackList(),
      });
    }
  }

  function setPetBagPack(packId) {
    t2State.petbagPack = packId;
    document.querySelectorAll(".t2-petbag-pack-btn").forEach((b) => {
      const act = b.dataset.pack === packId;
      b.classList.toggle("active", act);
      b.classList.toggle("btn-primary", act);
    });
    t2State.packGroup[packId] = "";
    loadPetBagPackList();
  }

  function setRoomMode(mode) {
    t2State.roomMode = mode;
    document.querySelectorAll(".t2-room-mode-btn").forEach((b) => {
      const act = b.dataset.mode === mode;
      b.classList.toggle("active", act);
      b.classList.toggle("btn-primary", act);
    });
    loadRoomView();
  }

  function onSearchInput(area) {
    clearTimeout(t2State.packTimer[area]);
    t2State.packTimer[area] = setTimeout(() => {
      if (area === "peak") loadPeakView();
      else if (area === "petbag") loadPetBagView();
      else if (area === "room") loadRoomView();
    }, 200);
  }

  // ---- Standalone Wallpaper Grid Renderer (`peak_bg` or `room_bg`) ----
  async function loadStandaloneBgGrid(category, queryElId, countElId, gridElId, extraHideIds) {
    for (const hid of extraHideIds || []) {
      const el = document.getElementById(hid);
      if (el) el.innerHTML = "";
    }
    const grid = document.getElementById(gridElId);
    const qEl = document.getElementById(queryElId);
    const cntEl = document.getElementById(countElId);
    if (!grid) return;
    grid.innerHTML = `<div class="muted" style="padding:18px;grid-column:1/-1;text-align:center">正在加载高清背景预览...</div>`;
    try {
      const data = await api("media_sbg_list", {
        category,
        query: qEl ? qEl.value.trim() : "",
      });
      const items = data.items || [];
      if (cntEl) cntEl.textContent = `共 ${data.total} 张`;
      if (!items.length) {
        grid.innerHTML = `<div class="muted" style="padding:18px;grid-column:1/-1;text-align:center">未找到匹配的背景壁纸</div>`;
        return;
      }
      grid.innerHTML = items.map((it) => {
        const imgUrl = `/api/media/sbg_preview/${encodeURIComponent(it.bundle)}?v=${_verBump}`;
        const dimTxt = (it.width && it.height) ? `${it.width}×${it.height}` : "";
        return `
        <div class="card" style="padding:10px;margin:0;background:var(--bg);display:flex;flex-direction:column;gap:6px">
          <div style="aspect-ratio:16/9;border-radius:8px;background:#0b1020;overflow:hidden;border:1px solid var(--border);display:grid;place-items:center">
            <img loading="lazy" src="${imgUrl}" style="width:100%;height:100%;object-fit:contain" />
          </div>
          <div class="row" style="justify-content:space-between;align-items:center;gap:6px">
            <b style="font-size:12.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(it.title)}">${esc(it.title)}</b>
            ${it.modified ? `<span class="tag tag-teal" style="font-size:10px;flex-shrink:0">已改</span>` : `<span class="tag" style="font-size:10px;flex-shrink:0">${esc(dimTxt || it.group)}</span>`}
          </div>
          <div style="font-size:11px;color:var(--text-sec);line-height:1.4">${esc(it.desc)}</div>
          <div class="row" style="gap:5px;margin-top:auto">
            <button class="btn btn-sm btn-primary" style="flex:1;justify-content:center" onclick="tier2Studio.replaceSbg('${esc(it.bundle)}','${esc(it.title)}',${it.width || 1920},${it.height || 1080},this)">🖼️ 裁剪换图</button>
            <button class="btn btn-sm" onclick="tier2Studio.exportSbg('${esc(it.bundle)}',this)" title="导出原图">⬇️</button>
            ${it.modified ? `<button class="btn btn-sm btn-danger" onclick="extStudios.mediaRestoreOne('${esc(it.entry_id)}',this)" title="还原官方原图">↩️</button>` : ""}
          </div>
        </div>`;
      }).join("");
    } catch (e) {
      grid.innerHTML = `<div class="muted" style="color:var(--danger);grid-column:1/-1">加载失败：${esc(e.message)}</div>`;
    }
  }

  async function replaceSbg(bundle, title, w, h, btn) {
    try {
      const picked = await window.StudioUpload.pickAndEditImage({
        title: `🖼️ 替换高清背景 · ${title}`,
        refImageUrl: `/api/media/sbg_preview/${encodeURIComponent(bundle)}?v=${_verBump}`,
        refLabel: `${title} (${w}×${h})`,
        targetW: w || 1920,
        targetH: h || 1080,
        defaultFit: "cover",
        defaultGhost: false,
      });
      if (!picked || !picked.path) return;
      await withBusy(btn, `正在写入新背景「${title}」...`, async () => {
        const r = await api("media_sbg_replace", { bundle, image_path: picked.path, fit_mode: "cover" });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`「${title}」替换成功，重启游戏生效！`, "ok");
        refreshActiveIfOpen();
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function exportSbg(bundle, btn) {
    try {
      await withBusy(btn, `正在导出背景原图...`, async () => {
        const r = await api("media_sbg_export", { bundle });
        toast(`已导出原图：${r.path}`, "ok");
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  // ---- Generic UI Pack Renderer for Tier-2 Packs ----
  async function loadTier2UiPack(packId, ids) {
    const quickEl = ids.quick ? document.getElementById(ids.quick) : null;
    const grpEl = ids.groups ? document.getElementById(ids.groups) : null;
    const gridEl = document.getElementById(ids.grid);
    const qEl = ids.search ? document.getElementById(ids.search) : null;
    const cntEl = ids.count ? document.getElementById(ids.count) : null;
    if (!gridEl) return;
    gridEl.innerHTML = `<div class="muted" style="padding:18px;grid-column:1/-1;text-align:center">正在加载界面图集部件...</div>`;
    try {
      const curGroup = t2State.packGroup[packId] || "";
      const data = await api("media_ui_inspect", {
        pack_id: packId,
        query: qEl ? qEl.value.trim() : "",
        group: curGroup,
      });
      if (cntEl) cntEl.textContent = `${data.matched} / ${data.total} 部件`;
      if (quickEl) {
        const qis = data.quick_items || [];
        quickEl.innerHTML = qis.map((qi) => {
          const url = `/api/media/ui_item/${encodeURIComponent(packId)}/${encodeURIComponent(qi.item)}?v=${_verBump}`;
          return `
          <div class="card" style="padding:10px;margin:0;background:var(--bg);display:flex;flex-direction:column;gap:5px">
            <div style="height:96px;border-radius:8px;background:repeating-conic-gradient(#1f2937 0% 25%, #111827 0% 50%) 50%/14px 14px;display:grid;place-items:center;overflow:hidden;border:1px solid var(--border)">
              <img loading="lazy" src="${url}" style="max-width:94%;max-height:90px;object-fit:contain" />
            </div>
            <div class="row" style="justify-content:space-between;align-items:center;gap:4px">
              <b style="font-size:12.5px">${esc(qi.label)}</b>
              ${qi.modified ? `<span class="tag tag-teal" style="font-size:10px">已改</span>` : `<span class="tag" style="font-size:10px">${qi.width}×${qi.height}</span>`}
            </div>
            <div style="font-size:11px;color:var(--text-sec)">${esc(qi.desc || qi.item)}</div>
            <div class="row" style="gap:5px;margin-top:auto">
              <button class="btn btn-sm btn-primary" style="flex:1;justify-content:center" onclick="tier2Studio.replacePackItem('${esc(packId)}','${esc(qi.item)}','${esc(qi.label)}',this)">🖼️ 裁剪换图</button>
              <button class="btn btn-sm" onclick="extStudios.exportUiItem('${esc(packId)}','${esc(qi.item)}',this)" title="导出原图">⬇️</button>
              ${qi.modified ? `<button class="btn btn-sm btn-danger" onclick="extStudios.mediaRestoreOne('ui_${esc(packId)}_${esc(qi.item)}',this)" title="还原">↩️</button>` : ""}
            </div>
          </div>`;
        }).join("");
      }
      if (grpEl) {
        const gs = data.groups || [];
        if (gs.length > 1) {
          grpEl.innerHTML = [`<button class="btn btn-sm ${!curGroup ? "btn-primary" : ""}" onclick="tier2Studio.setPackGroup('${esc(packId)}','')">全部分组 (${data.total})</button>`]
            .concat(gs.map((g) => `<button class="btn btn-sm ${curGroup === g.name ? "btn-primary" : ""}" onclick="tier2Studio.setPackGroup('${esc(packId)}','${esc(g.name)}')">${esc(g.name)} (${g.count})</button>`))
            .join("");
        } else {
          grpEl.innerHTML = "";
        }
      }
      const items = data.items || [];
      if (!items.length) {
        gridEl.innerHTML = `<div class="muted" style="padding:18px;grid-column:1/-1;text-align:center">未找到匹配的界面部件</div>`;
        return;
      }
      gridEl.innerHTML = items.map((it) => {
        const url = `/api/media/ui_item/${encodeURIComponent(packId)}/${encodeURIComponent(it.item)}?v=${_verBump}`;
        const label = it.display_name || it.item;
        return `
        <div class="card" style="padding:8px;margin:0;background:var(--bg);display:flex;flex-direction:column;gap:5px">
          <div style="height:82px;border-radius:7px;background:repeating-conic-gradient(#1f2937 0% 25%, #111827 0% 50%) 50%/12px 12px;display:grid;place-items:center;overflow:hidden;border:1px solid var(--border)">
            <img loading="lazy" src="${url}" style="max-width:94%;max-height:76px;object-fit:contain" />
          </div>
          <div style="font-size:11.5px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(label)}">${esc(label)}</div>
          <div class="row" style="justify-content:space-between;font-size:10.5px;color:var(--text-sec)">
            <span>${it.width}×${it.height}</span>
            ${it.modified ? `<span style="color:var(--teal);font-weight:700">已修改</span>` : `<span>${esc(it.group)}</span>`}
          </div>
          <div class="row" style="gap:4px;margin-top:auto">
            <button class="btn btn-sm btn-primary" style="flex:1;justify-content:center;padding:3px 6px" onclick="tier2Studio.replacePackItem('${esc(packId)}','${esc(it.item)}','${esc(label)}',this)">换图</button>
            <button class="btn btn-sm" style="padding:3px 6px" onclick="extStudios.exportUiItem('${esc(packId)}','${esc(it.item)}',this)" title="导出原图">⬇️</button>
            ${it.modified ? `<button class="btn btn-sm btn-danger" style="padding:3px 6px" onclick="extStudios.mediaRestoreOne('ui_${esc(packId)}_${esc(it.item)}',this)" title="还原">↩️</button>` : ""}
          </div>
        </div>`;
      }).join("");
    } catch (e) {
      gridEl.innerHTML = `<div class="muted" style="color:var(--danger);grid-column:1/-1">加载失败：${esc(e.message)}</div>`;
    }
  }

  function setPackGroup(packId, grp) {
    t2State.packGroup[packId] = grp || "";
    refreshActiveIfOpen();
  }

  async function replacePackItem(packId, item, label, btn) {
    try {
      const picked = await window.StudioUpload.pickAndEditImage({
        title: `🧩 替换部件 · ${label || item}`,
        refImageUrl: `/api/media/ui_item/${encodeURIComponent(packId)}/${encodeURIComponent(item)}?v=${_verBump}`,
        refLabel: `${label || item}`,
        defaultFit: "contain",
        defaultGhost: true,
      });
      if (!picked || !picked.path) return;
      await withBusy(btn, `正在写入部件 ${label || item}...`, async () => {
        const r = await api("media_ui_replace", { pack_id: packId, item, image_path: picked.path, fit_mode: "stretch" });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`部件「${label || item}」替换成功，重启游戏生效！`, "ok");
        refreshActiveIfOpen();
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  function loadPeakView() {
    const visBox = document.getElementById("t2-peak-visual");
    const qBox = document.getElementById("t2-peak-quick");
    const gBox = document.getElementById("t2-peak-groups");
    const gridBox = document.getElementById("t2-peak-grid");
    const cntEl = document.getElementById("t2-peak-count");
    const visualMap = {
      visual_peak_first: "peak_first",
      visual_peak_sports: "peak_sports",
      visual_peak_6v6_bp: "peak_6v6_bp",
      visual_peak_bp: "peak_bp",
    };
    if (visualMap[t2State.peakMode]) {
      if (qBox) qBox.innerHTML = "";
      if (gBox) gBox.innerHTML = "";
      if (gridBox) gridBox.innerHTML = "";
      if (cntEl) cntEl.textContent = "实机拼图模式";
      if (window.uiVisualComposer) window.uiVisualComposer.mount("t2-peak-visual", visualMap[t2State.peakMode]);
      return;
    }
    if (visBox) visBox.innerHTML = "";
    if (t2State.peakMode === "sbg") {
      loadStandaloneBgGrid("peak_bg", "t2-peak-search", "t2-peak-count", "t2-peak-grid", ["t2-peak-quick", "t2-peak-groups"]);
    } else {
      loadTier2UiPack(t2State.peakMode, {
        search: "t2-peak-search",
        count: "t2-peak-count",
        quick: "t2-peak-quick",
        groups: "t2-peak-groups",
        grid: "t2-peak-grid",
      });
    }
  }

  function loadPetBagPackList() {
    loadTier2UiPack(t2State.petbagPack, {
      search: "t2-petbag-search",
      count: "t2-petbag-count",
      quick: "t2-petbag-quick",
      groups: "t2-petbag-groups",
      grid: "t2-petbag-grid",
    });
  }

  function loadPetBagView() {
    if (window.uiVisualComposer) {
      window.uiVisualComposer.mount("t2-petbag-visual", t2State.petbagScene, {
        onChanged: () => loadPetBagPackList(),
      });
    }
    loadPetBagPackList();
  }

  function loadRoomView() {
    if (t2State.roomMode === "room_bg") {
      loadStandaloneBgGrid("room_bg", "t2-room-search", "t2-room-count", "t2-room-grid", ["t2-room-quick", "t2-room-groups"]);
    } else {
      loadTier2UiPack("fitment", {
        search: "t2-room-search",
        count: "t2-room-count",
        quick: "t2-room-quick",
        groups: "t2-room-groups",
        grid: "t2-room-grid",
      });
    }
  }

  async function loadTrailView() {
    await Promise.all([
      loadTier2UiPack("scene_fx", { quick: "t2-trail-quick", grid: "t2-trail-grid" }),
      loadTier2UiPack("chat_bubble", { quick: "t2-bubble-quick", grid: "t2-bubble-grid" }),
    ]);
  }

  function refreshActiveIfOpen() {
    if (document.getElementById("page-tier2ui")?.classList.contains("active")) {
      setSub(t2State.sub);
    }
    if (document.getElementById("med-sub-sfx")?.classList.contains("active")) {
      loadSfx();
    }
  }

  window.tier2Studio = {
    onPageOpen: () => setSub(t2State.sub),
    refreshActiveIfOpen,
    loadSfx,
    sfxSearchInput,
    sfxSetBundle,
    sfxToggleMod,
    playSfx,
    exportSfx,
    replaceSfx,
    setSub,
    setPeakMode,
    setPetBagScene,
    setPetBagPack,
    setRoomMode,
    onSearchInput,
    setPackGroup,
    replaceSbg,
    exportSbg,
    replacePackItem,
  };
})();
