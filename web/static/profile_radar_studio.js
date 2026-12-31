/* SeerSkin Studio — Profile (NameCard / Avatar / Frame), Pet Half/Body Art & Weekly Update Radar */
(function () {
  "use strict";

  const esc = (s) =>
    String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");

  let _verBump = 1;
  const bumpVer = () => ++_verBump;

  async function withBusy(btn, busyText, fn) {
    const toastBar = document.getElementById("ext-busy-toast");
    const toastTxt = document.getElementById("ext-busy-toast-txt");
    let origHtml = "";
    let origDis = false;
    if (btn && btn.tagName) {
      origHtml = btn.innerHTML;
      origDis = !!btn.disabled;
      btn.disabled = true;
      btn.innerHTML = `<span class="btn-spin"></span> 处理中...`;
    }
    if (toastBar && toastTxt) {
      toastTxt.textContent = busyText || "正在写入游戏资源包，请稍候...";
      toastBar.style.display = "flex";
    }
    try {
      return await fn();
    } finally {
      if (btn && btn.tagName) {
        btn.disabled = origDis;
        btn.innerHTML = origHtml;
      }
      if (toastBar) toastBar.style.display = "none";
    }
  }

  async function pickLocalFile(kind) {
    const r = await api("browse_file", { kind });
    if (r.cancelled || !r.path) return "";
    return r.path;
  }

  // =========================================================================
  // 1. PROFILE (NAMECARD / AVATAR HEAD & FRAME) & PET HALF/BODY ART STUDIO
  // =========================================================================
  const paState = {
    sub: "namecards", // namecards | avatar_head | avatar_frame | dynamic_spines | emojis | pet_art
    ncQuery: "",
    ncOnlyMod: false,
    avQuery: "",
    avOnlyMod: false,
    dynCat: "",
    emoQuery: "",
    emoFilter: "all",
    artQuery: "",
    artFilter: "all",
    artOffset: 0,
    artLimit: 36,
    artTotal: 0,
    searchTimer: null,
    dynCache: {}, // category -> items[]
    bindCtx: null,
  };

  function paSetSub(sub) {
    paState.sub = sub;
    document.querySelectorAll(".pa-subtab").forEach((b) => b.classList.toggle("active", b.dataset.sub === sub));
    document.querySelectorAll(".pa-subpanel").forEach((p) => (p.style.display = p.id === "pa-sub-" + sub ? "block" : "none"));
    if (sub === "namecards") paLoadNamecards();
    else if (sub === "avatar_head") paLoadAvatars("avatar_head");
    else if (sub === "avatar_frame") paLoadAvatars("avatar_frame");
    else if (sub === "dynamic_spines") paLoadDynamicSpines();
    else if (sub === "emojis") paLoadEmojis();
    else if (sub === "pet_art") paLoadPetArt(true);
  }

  function paOnSearch(scope) {
    if (paState.searchTimer) clearTimeout(paState.searchTimer);
    paState.searchTimer = setTimeout(() => {
      if (scope === "nc") {
        paState.ncQuery = document.getElementById("pa-nc-search")?.value || "";
        paLoadNamecards();
      } else if (scope === "av_head") {
        paState.avQuery = document.getElementById("pa-ah-search")?.value || "";
        paLoadAvatars("avatar_head");
      } else if (scope === "av_frame") {
        paState.avQuery = document.getElementById("pa-af-search")?.value || "";
        paLoadAvatars("avatar_frame");
      } else if (scope === "emoji") {
        paState.emoQuery = document.getElementById("pa-emo-search")?.value || "";
        paLoadEmojis();
      } else if (scope === "pet_art") {
        paState.artQuery = document.getElementById("pa-art-search")?.value || "";
        paLoadPetArt(true);
      }
    }, 220);
  }

  async function paLoadNamecards() {
    const grid = document.getElementById("pa-nc-grid");
    const stats = document.getElementById("pa-nc-stats");
    if (!grid) return;
    grid.innerHTML = `<div class="muted" style="padding:20px"><span class="btn-spin"></span> 正在加载个人名片目录...</div>`;
    try {
      const onlyMod = !!document.getElementById("pa-nc-onlymod")?.checked;
      const data = await api("pa_list_namecards", { query: paState.ncQuery, only_modified: onlyMod });
      if (stats) {
        stats.textContent = `共 ${data.total} 套个人名片 · 匹配 ${data.matched} 套` + (data.modified_count ? ` · 已自定义 ${data.modified_count} 套` : "");
      }
      if (!data.items || !data.items.length) {
        grid.innerHTML = `<div class="muted" style="padding:24px;text-align:center">没有找到匹配的名片。</div>`;
        return;
      }
      grid.innerHTML = data.items
        .map((it) => {
          const img = `${it.preview_url}?v=${_verBump}`;
          const dynSk = it.spine_res || "";
          return `
          <div class="card" style="padding:10px;margin:0;background:var(--bg)">
            <div style="width:100%;aspect-ratio:1488/808;border-radius:9px;overflow:hidden;background:rgba(15,23,42,0.7);border:1px solid var(--border);position:relative;cursor:pointer" onclick="profileRadarStudio.openLightbox('${img}&full=1','${esc(it.name)} (#${it.id})')">
              <img src="${img}" style="width:100%;height:100%;object-fit:cover;display:block" loading="lazy" />
              <span class="tag" style="position:absolute;left:7px;top:7px;font-size:10.5px;background:rgba(15,23,42,0.82);color:#e2e8f0">#${it.id}</span>
              ${dynSk ? `<span class="tag" style="position:absolute;left:54px;top:7px;font-size:10.5px;background:rgba(168,85,247,0.9);color:#faf5ff;font-weight:700">✨ ${it.dynamic_bound ? "已升动态" : "动态"}</span>` : ""}
              ${it.modified ? `<span class="tag" style="position:absolute;right:7px;top:7px;font-size:10.5px;background:rgba(20,184,166,0.9);color:#042f2e;font-weight:700">已改</span>` : ""}
            </div>
            <div style="margin-top:8px">
              <div style="font-size:13px;font-weight:700;color:var(--text)">${esc(it.name)}</div>
              <div style="font-size:11px;color:var(--text-sec);margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis" title="${esc(it.desc)}">${esc(it.desc || "1488×808 名片底图" + (it.has_small ? " · 含小卡同步" : ""))}</div>
            </div>
            <div class="row" style="gap:5px;margin-top:8px;flex-wrap:wrap">
              <button class="btn btn-sm btn-primary" style="flex:1;justify-content:center" onclick="profileRadarStudio.paReplaceNamecard('${it.id}', this)">🖼️ 换壁纸</button>
              <button class="btn btn-sm" style="background:rgba(168,85,247,0.16);border-color:rgba(168,85,247,0.4);color:var(--text)" onclick="profileRadarStudio.openDynBindModal('namecard','${it.id}','${esc(it.name)}')" title="把这张普通名片一键升级为官方动态 Spine 名片">✨ 升动态</button>
              ${dynSk ? `<button class="btn btn-sm btn-teal" onclick="profileRadarStudio.openDynamicSpinePreview('namecard','${esc(dynSk)}','${esc(it.name)}')" title="播放 60FPS 动态名片演出">🎬</button>` : ""}
              <button class="btn btn-sm" onclick="profileRadarStudio.paSwapNamecard('${it.id}', this)" title="换成其他官方名片">🔁</button>
              <button class="btn btn-sm" onclick="profileRadarStudio.paExportNamecard('${it.id}', this)" title="导出 1488×808 原图">⬇️</button>
              ${it.modified ? `<button class="btn btn-sm btn-danger" onclick="profileRadarStudio.paRestoreNamecard('${it.id}', this)" title="还原原版">↩️</button>` : ""}
            </div>
          </div>`;
        })
        .join("");
    } catch (e) {
      grid.innerHTML = `<div class="muted" style="padding:18px;color:var(--danger)">加载失败：${esc(e.message)}</div>`;
    }
  }

  async function paReplaceNamecard(cardId, btn) {
    try {
      const picked = await window.StudioUpload.pickAndEditImage({
        title: `🃏 替换个人名片 #${cardId}`,
        subtitle: "支持拖入 / Ctrl+V 粘贴 / 打开管理器，选图后可自由平移缩放裁切 1488×808 名片",
        targetW: 1488,
        targetH: 808,
        forceTargetSize: true,
        refImageUrl: `/api/pa/namecard_preview/${encodeURIComponent(cardId)}?full=1&v=${_verBump}`,
        refLabel: `名片 #${cardId}`,
        defaultFit: "cover",
      });
      if (!picked || !picked.path) return;
      await withBusy(btn, `正在替换名片 #${cardId}（同步更新小卡）...`, async () => {
        const r = await api("pa_replace_namecard", { card_id: cardId, image_path: picked.path, fit_mode: "stretch", sync_small: true });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`名片 #${cardId} 替换成功` + (r.result?.small_synced ? "（已同步小卡）" : "") + "，重启游戏生效！", "ok");
        await paLoadNamecards();
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function paSwapNamecard(cardId, btn) {
    const src = prompt(`要把名片 #${cardId} 替换成哪张官方名片？\n请输入源名片编号（例如 3 沧吟星海名片 / 60 等）：`, "");
    if (!src || !src.trim()) return;
    try {
      await withBusy(btn, `正在将名片 #${cardId} 互换为 #${src.trim()}...`, async () => {
        const r = await api("pa_replace_namecard", { card_id: cardId, source_card_id: src.trim(), sync_small: true });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`名片 #${cardId} 已互换为 #${src.trim()}！`, "ok");
        await paLoadNamecards();
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function paRestoreNamecard(cardId, btn) {
    try {
      await withBusy(btn, `正在还原名片 #${cardId}...`, async () => {
        const r = await api("pa_restore_namecard", { card_id: cardId });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`名片 #${cardId} 已还原原版！`, "ok");
        await paLoadNamecards();
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function paExportNamecard(cardId, btn) {
    try {
      await withBusy(btn, `正在导出名片 #${cardId} 原图...`, async () => {
        const r = await api("pa_export_namecard", { card_id: cardId });
        toast(`已导出原图：${r.path}`, "ok");
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  // ---- Player Avatar Heads & Frames ----
  async function paLoadAvatars(kind) {
    const isHead = kind === "avatar_head";
    const grid = document.getElementById(isHead ? "pa-ah-grid" : "pa-af-grid");
    const stats = document.getElementById(isHead ? "pa-ah-stats" : "pa-af-stats");
    if (!grid) return;
    grid.innerHTML = `<div class="muted" style="padding:20px"><span class="btn-spin"></span> 正在加载${isHead ? "玩家头像" : "玩家头像框"}图集...</div>`;
    try {
      const q = document.getElementById(isHead ? "pa-ah-search" : "pa-af-search")?.value || "";
      const onlyMod = !!document.getElementById(isHead ? "pa-ah-onlymod" : "pa-af-onlymod")?.checked;
      const data = await api("pa_list_avatars", { kind, query: q, only_modified: onlyMod });
      if (stats) {
        stats.textContent = `共 ${data.total} 款 · 匹配 ${data.matched} 款` + (data.modified_count ? ` · 已自定义 ${data.modified_count} 款` : "");
      }
      if (!data.items || !data.items.length) {
        grid.innerHTML = `<div class="muted" style="padding:24px;text-align:center">没有找到匹配项。</div>`;
        return;
      }
      grid.innerHTML = data.items
        .map((it) => {
          const img = `${it.preview_url}?v=${_verBump}`;
          const dynSk = it.spine_res || "";
          return `
          <div class="card" style="padding:10px;margin:0;background:var(--bg)">
            <div class="row" style="gap:10px;align-items:center">
              <div style="width:68px;height:68px;flex-shrink:0;border-radius:10px;background:rgba(15,23,42,0.55);border:1px solid var(--border);display:grid;place-items:center;overflow:hidden;cursor:pointer" onclick="profileRadarStudio.openLightbox('${img}','${esc(it.name)} (#${it.id})')">
                <img src="${img}" style="max-width:62px;max-height:62px;object-fit:contain" loading="lazy" />
              </div>
              <div style="flex:1;min-width:0">
                <div class="row" style="gap:5px;flex-wrap:wrap;align-items:center">
                  <b style="font-size:13px">${esc(it.name)}</b>
                  <span style="font-size:11px;color:var(--text-muted)">#${esc(it.id)}</span>
                  ${dynSk ? `<span class="tag" style="font-size:10px;padding:1px 5px;background:rgba(168,85,247,0.22);color:#c084fc">✨ ${it.dynamic_bound ? "已升动态" : "动态"}</span>` : ""}
                  ${it.modified ? `<span class="tag" style="font-size:10px;padding:1px 5px;background:rgba(20,184,166,0.2);color:var(--teal)">已改</span>` : ""}
                </div>
                <div style="font-size:11px;color:var(--text-sec);margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis" title="${esc(it.desc)}">${esc(it.desc || `${it.width}×${it.height}`)}</div>
              </div>
            </div>
            <div class="row" style="gap:5px;margin-top:8px;flex-wrap:wrap">
              <button class="btn btn-sm btn-primary" style="flex:1;justify-content:center" onclick="profileRadarStudio.paReplaceAvatar('${kind}','${esc(it.id)}',this)">🖼️ 换图</button>
              <button class="btn btn-sm" style="background:rgba(168,85,247,0.16);border-color:rgba(168,85,247,0.4);color:var(--text)" onclick="profileRadarStudio.openDynBindModal('${kind}','${esc(it.id)}','${esc(it.name)}')" title="一键升级为官方动态 Spine">✨ 升动态</button>
              ${dynSk ? `<button class="btn btn-sm btn-teal" onclick="profileRadarStudio.openDynamicSpinePreview('${kind}','${esc(dynSk)}','${esc(it.name)}')" title="播放 60FPS 动态演出">🎬</button>` : ""}
              <button class="btn btn-sm" onclick="profileRadarStudio.paSwapAvatar('${kind}','${esc(it.id)}',this)" title="官方互换">🔁</button>
              <button class="btn btn-sm" onclick="profileRadarStudio.paExportAvatar('${kind}','${esc(it.id)}',this)" title="导出原图">⬇️</button>
              ${it.modified ? `<button class="btn btn-sm btn-danger" onclick="profileRadarStudio.paRestoreAvatar('${kind}','${esc(it.id)}',this)" title="还原">↩️</button>` : ""}
            </div>
          </div>`;
        })
        .join("");
    } catch (e) {
      grid.innerHTML = `<div class="muted" style="padding:18px;color:var(--danger)">加载失败：${esc(e.message)}</div>`;
    }
  }

  async function paReplaceAvatar(kind, itemId, btn) {
    try {
      const isHead = kind === "avatar_head";
      const picked = await window.StudioUpload.pickAndEditImage({
        title: isHead ? `🪪 替换玩家头像 #${itemId}` : `🖼️ 替换玩家头像框 #${itemId}`,
        refImageUrl: `/api/pa/avatar_preview/${encodeURIComponent(kind)}/${encodeURIComponent(itemId)}?v=${_verBump}`,
        refLabel: isHead ? `玩家头像 #${itemId}` : `玩家头像框 #${itemId}`,
        defaultFit: isHead ? "cover" : "contain",
        defaultGhost: !isHead,
      });
      if (!picked || !picked.path) return;
      await withBusy(btn, `正在写入图集 ${itemId}...`, async () => {
        const r = await api("pa_replace_avatar", { kind, item_id: itemId, image_path: picked.path, fit_mode: "stretch" });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`已替换 #${itemId}，重启游戏生效！`, "ok");
        await paLoadAvatars(kind);
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function paSwapAvatar(kind, itemId, btn) {
    const label = kind === "avatar_head" ? "玩家头像" : "玩家头像框";
    const src = prompt(`要把${label} #${itemId} 替换成哪款官方${label}？\n请输入源编号：`, "");
    if (!src || !src.trim()) return;
    try {
      await withBusy(btn, `正在将${label} #${itemId} 互换为 #${src.trim()}...`, async () => {
        const r = await api("pa_replace_avatar", { kind, item_id: itemId, source_item_id: src.trim() });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`已互换为 #${src.trim()}！`, "ok");
        await paLoadAvatars(kind);
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function paRestoreAvatar(kind, itemId, btn) {
    try {
      await withBusy(btn, `正在还原 #${itemId}...`, async () => {
        const r = await api("pa_restore_avatar", { kind, item_id: itemId });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`#${itemId} 已还原原版！`, "ok");
        await paLoadAvatars(kind);
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function paExportAvatar(kind, itemId, btn) {
    try {
      await withBusy(btn, `正在导出 #${itemId} 原图...`, async () => {
        const r = await api("pa_export_avatar", { kind, item_id: itemId });
        toast(`已导出原图：${r.path}`, "ok");
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  // ---- Pet Half Portraits & Full Body Art ----
  function paSetArtFilter(f) {
    paState.artFilter = f;
    document.querySelectorAll(".pa-art-chip").forEach((b) => b.classList.toggle("active", b.dataset.f === f));
    paLoadPetArt(true);
  }

  function paArtPage(delta) {
    const next = Math.max(0, paState.artOffset + delta * paState.artLimit);
    if (next < paState.artTotal) {
      paState.artOffset = next;
      paLoadPetArt(false);
    }
  }

  async function paLoadPetArt(resetOffset) {
    const grid = document.getElementById("pa-art-grid");
    const stats = document.getElementById("pa-art-stats");
    const pager = document.getElementById("pa-art-pager");
    if (!grid) return;
    if (resetOffset) paState.artOffset = 0;
    grid.innerHTML = `<div class="muted" style="padding:20px"><span class="btn-spin"></span> 正在加载精灵半身像与全身立绘索引...</div>`;
    try {
      const data = await api("pa_list_pet_art", {
        query: paState.artQuery,
        art_filter: paState.artFilter,
        offset: paState.artOffset,
        limit: paState.artLimit,
      });
      paState.artTotal = data.matched || 0;
      if (stats) {
        stats.textContent = `全游戏 ${data.total} 只（半身像 ${data.half_total} · 全身立绘 ${data.body_total}）· 匹配 ${data.matched} 只` + (data.modified_count ? ` · 已改 ${data.modified_count} 只` : "");
      }
      if (!data.items || !data.items.length) {
        grid.innerHTML = `<div class="muted" style="padding:24px;text-align:center">没有找到匹配的精灵立绘。</div>`;
        if (pager) pager.innerHTML = "";
        return;
      }
      grid.innerHTML = data.items
        .map((it) => {
          const halfImg = it.half_url ? `${it.half_url}?v=${_verBump}` : "";
          const bodyImg = it.body_url ? `${it.body_url}?v=${_verBump}` : "";
          return `
          <div class="card" style="padding:10px;margin:0;background:var(--bg)">
            <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:8px;gap:6px">
              <div style="font-size:13px;font-weight:700;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(it.name)} <span style="font-size:11px;color:var(--text-muted);font-weight:400">#${it.pid}</span></div>
              <div class="row" style="gap:4px">
                ${it.half_modified ? `<span class="tag" style="font-size:10px;padding:1px 5px;background:rgba(20,184,166,0.2);color:var(--teal)">已改半身</span>` : ""}
                ${it.body_modified ? `<span class="tag" style="font-size:10px;padding:1px 5px;background:rgba(59,130,246,0.2);color:var(--accent)">已改全身</span>` : ""}
              </div>
            </div>
            <div style="display:grid;grid-template-columns:1fr 1.35fr;gap:8px">
              <div style="display:flex;flex-direction:column;gap:5px">
                <div style="height:132px;border-radius:8px;background:rgba(15,23,42,0.55);border:1px solid var(--border);display:grid;place-items:center;overflow:hidden;position:relative;cursor:${halfImg ? "pointer" : "default"}" ${halfImg ? `onclick="profileRadarStudio.openLightbox('${halfImg}&full=1','${esc(it.name)} 半身像 #${it.pid}')"` : ""}>
                  ${halfImg ? `<img src="${halfImg}" style="width:100%;height:100%;object-fit:cover" loading="lazy" />` : `<span class="muted" style="font-size:11px">无半身像</span>`}
                  <span style="position:absolute;left:4px;bottom:4px;font-size:10px;padding:1px 5px;border-radius:4px;background:rgba(15,23,42,0.8);color:#cbd5e1">半身像</span>
                </div>
                ${it.has_half ? `
                <div class="row" style="gap:4px">
                  <button class="btn btn-sm btn-primary" style="flex:1;padding:4px 6px;font-size:11px;justify-content:center" onclick="profileRadarStudio.paReplacePetArt('pet_half','${it.pid}',this)">换图</button>
                  <button class="btn btn-sm" style="padding:4px 6px;font-size:11px" onclick="profileRadarStudio.paExportPetArt('pet_half','${it.pid}',this)" title="导出原图">⬇️</button>
                  ${it.half_modified ? `<button class="btn btn-sm btn-danger" style="padding:4px 6px;font-size:11px" onclick="profileRadarStudio.paRestorePetArt('pet_half','${it.pid}',this)" title="还原">↩️</button>` : ""}
                </div>` : ""}
              </div>
              <div style="display:flex;flex-direction:column;gap:5px">
                <div style="height:132px;border-radius:8px;background:rgba(15,23,42,0.55);border:1px solid var(--border);display:grid;place-items:center;overflow:hidden;position:relative;cursor:${bodyImg ? "pointer" : "default"}" ${bodyImg ? `onclick="profileRadarStudio.openLightbox('${bodyImg}&full=1','${esc(it.name)} 全身立绘 #${it.pid}')"` : ""}>
                  ${bodyImg ? `<img src="${bodyImg}" style="max-width:100%;max-height:100%;object-fit:contain" loading="lazy" />` : `<span class="muted" style="font-size:11px">无全身立绘</span>`}
                  <span style="position:absolute;left:4px;bottom:4px;font-size:10px;padding:1px 5px;border-radius:4px;background:rgba(15,23,42,0.8);color:#cbd5e1">全身立绘</span>
                </div>
                ${it.has_body ? `
                <div class="row" style="gap:4px">
                  <button class="btn btn-sm btn-teal" style="flex:1;padding:4px 6px;font-size:11px;justify-content:center" onclick="profileRadarStudio.paReplacePetArt('pet_body','${it.pid}',this)">换立绘</button>
                  <button class="btn btn-sm" style="padding:4px 6px;font-size:11px" onclick="profileRadarStudio.paExportPetArt('pet_body','${it.pid}',this)" title="导出原图">⬇️</button>
                  ${it.body_modified ? `<button class="btn btn-sm btn-danger" style="padding:4px 6px;font-size:11px" onclick="profileRadarStudio.paRestorePetArt('pet_body','${it.pid}',this)" title="还原">↩️</button>` : ""}
                </div>` : ""}
              </div>
            </div>
          </div>`;
        })
        .join("");

      if (pager) {
        const curP = Math.floor(data.offset / data.limit) + 1;
        const maxP = Math.max(1, Math.ceil(data.matched / data.limit));
        pager.innerHTML = `
          <button class="btn btn-sm" ${data.offset <= 0 ? "disabled" : ""} onclick="profileRadarStudio.paArtPage(-1)">◀ 上一页</button>
          <span style="font-size:12px;color:var(--text-sec)">第 ${curP} / ${maxP} 页（共 ${data.matched} 只）</span>
          <button class="btn btn-sm" ${data.offset + data.limit >= data.matched ? "disabled" : ""} onclick="profileRadarStudio.paArtPage(1)">下一页 ▶</button>
        `;
      }
    } catch (e) {
      grid.innerHTML = `<div class="muted" style="padding:18px;color:var(--danger)">加载失败：${esc(e.message)}</div>`;
    }
  }

  async function paReplacePetArt(artKind, pid, btn) {
    try {
      const isHalf = artKind === "pet_half";
      const cn = isHalf ? "半身像" : "全身立绘";
      const picked = await window.StudioUpload.pickAndEditImage({
        title: `🎨 替换 #${pid} 的${cn}（自动读取原图尺寸防压扁）`,
        subtitle: isHalf
          ? "拖入任意插画/名片/同人图后，在二级裁剪界面拖动选区并缩放，绝不压扁！"
          : "拖入任意高清立绘后，可自由微调缩放、位置或叠加原图轮廓对齐",
        refImageUrl: `/api/pa/pet_art_preview/${encodeURIComponent(artKind)}/${encodeURIComponent(pid)}?full=1&v=${_verBump}`,
        refLabel: `#${pid} 原版${cn}`,
        defaultFit: isHalf ? "cover" : "contain",
        defaultGhost: false,
      });
      if (!picked || !picked.path) return;
      await withBusy(btn, `正在替换 #${pid} 的${cn}...`, async () => {
        const r = await api("pa_replace_pet_art", { art_kind: artKind, pid, image_path: picked.path, fit_mode: "stretch" });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`#${pid} ${cn}替换成功，重启游戏生效！`, "ok");
        await paLoadPetArt(false);
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function paSwapPetArtPair(btn) {
    const tPid = (document.getElementById("pa-art-swap-target")?.value || "").replace(/\D+/g, "");
    const sPid = (document.getElementById("pa-art-swap-source")?.value || "").replace(/\D+/g, "");
    if (!tPid || !sPid) {
      toast("请填写目标精灵序号和来源精灵序号（如把 #4422 换成 #1400871）", "warn");
      return;
    }
    try {
      await withBusy(btn, `正在同步互换 #${tPid} ← #${sPid} 的半身像与全身立绘...`, async () => {
        const r = await api("pa_swap_pet_art_pair", { target_pid: tPid, source_pid: sPid });
        bumpVer();
        if (r.state) renderState(r.state);
        const done = (r.result?.swapped || []).map((x) => (x === "pet_half" ? "半身像" : "全身立绘")).join(" + ");
        toast(`已将 #${tPid} 的 ${done} 同步替换为 #${sPid}！`, "ok");
        await paLoadPetArt(false);
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function paRestorePetArt(artKind, pid, btn) {
    try {
      await withBusy(btn, `正在还原 #${pid}...`, async () => {
        const r = await api("pa_restore_pet_art", { art_kind: artKind, pid });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`#${pid} 已还原原版！`, "ok");
        await paLoadPetArt(false);
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function paExportPetArt(artKind, pid, btn) {
    try {
      await withBusy(btn, `正在导出 #${pid} 原图...`, async () => {
        const r = await api("pa_export_pet_art", { art_kind: artKind, pid });
        toast(`已导出原图：${r.path}`, "ok");
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function paRestoreEntry(entryId, btn) {
    try {
      await withBusy(btn, entryId ? "正在还原该项..." : "正在还原全部名片/表情/立绘...", async () => {
        const r = await api("pa_restore", { entry_id: entryId || "" });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(entryId ? "已精准还原！" : "已一键还原全部名片、动态装扮、表情与立绘！", "ok");
        if (document.getElementById("page-profile_art")?.classList.contains("active")) {
          paSetSub(paState.sub);
        }
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  // ---- Dynamic Spine NameCards / Avatar Heads / Avatar Frames Gallery ----
  function paSetDynFilter(cat) {
    paState.dynCat = cat || "";
    document.querySelectorAll(".pa-dyn-chip").forEach((b) => b.classList.toggle("active", (b.dataset.cat || "") === paState.dynCat));
    paLoadDynamicSpines();
  }

  async function paLoadDynamicSpines() {
    const grid = document.getElementById("pa-dyn-grid");
    const stats = document.getElementById("pa-dyn-stats");
    if (!grid) return;
    grid.innerHTML = `<div class="muted" style="padding:20px"><span class="btn-spin"></span> 正在扫描动态 Spine 名片与头像框...</div>`;
    try {
      const data = await api("pa_list_dynamic_spines", { category: paState.dynCat });
      const items = (data.items || []).filter((x) => x.category !== "emoji");
      if (stats) {
        const c = data.counts || {};
        stats.textContent = `动态名片 ${c.namecard || 0} 套 · 动态头像 ${c.avatar_head || 0} 套 · 动态头像框 ${c.avatar_frame || 0} 套`;
      }
      if (!items.length) {
        grid.innerHTML = `<div class="muted" style="padding:24px;text-align:center">当前分类下暂未发现动态 Spine 资源。</div>`;
        return;
      }
      grid.innerHTML = items
        .map((it) => {
          const cover = `${it.cover_url}${it.cover_url.includes("?") ? "&" : "?"}v=${_verBump}`;
          const texOptions = (it.textures || [])
            .map((t) => `<option value="${esc(t.name)}">${esc(t.name)} (${t.width}×${t.height})</option>`)
            .join("");
          const selId = `pa-dyn-texsel-${it.category}-${it.spine_key}`;
          const isCard = it.category === "namecard";
          return `
          <div class="card" style="padding:11px;margin:0;background:var(--bg)">
            <div style="width:100%;height:${isCard ? "155px" : "136px"};border-radius:9px;overflow:hidden;background:rgba(15,23,42,0.75);border:1px solid var(--border);position:relative;display:grid;place-items:center;cursor:pointer" onclick="profileRadarStudio.openDynamicSpinePreview('${esc(it.category)}','${esc(it.spine_key)}','${esc(it.name)}')">
              <img src="${cover}" style="${isCard ? "width:100%;height:100%;object-fit:cover" : "max-width:116px;max-height:116px;object-fit:contain"}" loading="lazy" />
              <span class="tag" style="position:absolute;left:7px;top:7px;font-size:10.5px;background:rgba(168,85,247,0.9);color:#faf5ff;font-weight:700">✨ ${esc(it.category_label)}</span>
              ${it.modified ? `<span class="tag" style="position:absolute;right:7px;top:7px;font-size:10.5px;background:rgba(20,184,166,0.9);color:#042f2e;font-weight:700">已改图集</span>` : ""}
              <span style="position:absolute;right:7px;bottom:7px;padding:2px 7px;border-radius:6px;background:rgba(15,23,42,0.82);color:#e2e8f0;font-size:10.5px">▶ 点此看 60FPS 动效</span>
            </div>
            <div style="margin-top:8px">
              <div class="row" style="justify-content:space-between;align-items:center;gap:6px">
                <b style="font-size:13.5px">${esc(it.name)}</b>
                <span style="font-size:11px;color:var(--text-muted)">${esc(it.spine_key)} · ${(it.size_bytes / 1024).toFixed(0)} KB</span>
              </div>
              <div style="font-size:11px;color:var(--text-sec);margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis" title="${esc(it.desc)}">${esc(it.desc)}</div>
            </div>
            ${
              (it.textures || []).length > 1
                ? `<div style="margin-top:7px"><select class="input" id="${esc(selId)}" style="width:100%;padding:4px 7px;font-size:11.5px">${texOptions}</select></div>`
                : `<input type="hidden" id="${esc(selId)}" value="${esc((it.textures && it.textures[0] && it.textures[0].name) || "")}" />`
            }
            <div class="row" style="gap:5px;margin-top:8px;flex-wrap:wrap">
              <button class="btn btn-sm btn-teal" style="flex:1;justify-content:center" onclick="profileRadarStudio.openDynamicSpinePreview('${esc(it.category)}','${esc(it.spine_key)}','${esc(it.name)}')">🎬 动态预览 / GIF</button>
              <button class="btn btn-sm btn-primary" onclick="profileRadarStudio.paReplaceDynamicTex('${esc(it.category)}','${esc(it.spine_key)}','${esc(selId)}',this)" title="替换选中的 Spine 图集页（自动处理 PMA）">🖼️ 换图集</button>
              <button class="btn btn-sm" onclick="profileRadarStudio.paExportDynamicTex('${esc(it.category)}','${esc(it.spine_key)}',this)" title="导出全部无黑边高清图集 PNG">⬇️</button>
              ${it.modified ? `<button class="btn btn-sm btn-danger" onclick="profileRadarStudio.paRestoreDynamicTex('${esc(it.category)}','${esc(it.spine_key)}',this)" title="还原动态图集">↩️</button>` : ""}
            </div>
          </div>`;
        })
        .join("");
    } catch (e) {
      grid.innerHTML = `<div class="muted" style="padding:18px;color:var(--danger)">加载失败：${esc(e.message)}</div>`;
    }
  }

  async function paExportDynamicTex(category, spineKey, btn) {
    try {
      await withBusy(btn, `正在导出 ${spineKey} 全部高清图集...`, async () => {
        const r = await api("pa_export_dynamic_spine_tex", { category, spine_key: spineKey });
        toast(`已导出 ${r.count} 页高清直通图集至：${r.dir}`, "ok");
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function paReplaceDynamicTex(category, spineKey, selId, btn) {
    const texName = document.getElementById(selId)?.value || "";
    if (!texName) {
      toast("未找到可替换的图集页名", "warn");
      return;
    }
    try {
      const picked = await window.StudioUpload.pickAndEditImage({
        title: `✨ 替换动态图集 ${spineKey} / ${texName}`,
        subtitle: "先点「⬇️」导出原图集改色后，拖入此处保持原分辨率回填（自动转预乘 Alpha 防黑边）",
        refImageUrl: `/api/pa/dynamic_spine_tex/${encodeURIComponent(category)}/${encodeURIComponent(spineKey)}/${encodeURIComponent(texName)}?unpma=1&v=${_verBump}`,
        refLabel: `${spineKey}/${texName}`,
        defaultFit: "stretch",
        defaultGhost: true,
      });
      if (!picked || !picked.path) return;
      await withBusy(btn, `正在写回动态 Spine 图集 ${spineKey}/${texName}...`, async () => {
        const r = await api("pa_replace_dynamic_spine_tex", {
          category,
          spine_key: spineKey,
          tex_name: texName,
          image_path: picked.path,
        });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`动态图集 ${spineKey}/${texName} 替换成功，重启游戏生效！`, "ok");
        if (paState.sub === "emojis") await paLoadEmojis();
        else await paLoadDynamicSpines();
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function paRestoreDynamicTex(category, spineKey, btn) {
    try {
      await withBusy(btn, `正在还原动态 Spine ${spineKey}...`, async () => {
        const r = await api("pa_restore_dynamic_spine_tex", { category, spine_key: spineKey });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`动态 Spine ${spineKey} 已还原原版！`, "ok");
        if (paState.sub === "emojis") await paLoadEmojis();
        else await paLoadDynamicSpines();
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  // ---- Static -> Dynamic Spine Upgrade Modal ----
  async function openDynBindModal(category, itemId, itemName) {
    const modal = document.getElementById("pa-dynbind-modal");
    const ttl = document.getElementById("pa-dynbind-title");
    const box = document.getElementById("pa-dynbind-list");
    if (!modal || !box) return;
    paState.bindCtx = { category, itemId, itemName };
    if (ttl) ttl.textContent = `✨ 将「${itemName} (#${itemId})」升级为官方动态 Spine`;
    box.innerHTML = `<div class="muted" style="padding:18px"><span class="btn-spin"></span> 正在加载可用的动态 Spine 样式...</div>`;
    modal.classList.add("open");
    try {
      const data = await api("pa_list_dynamic_spines", { category });
      const items = data.items || [];
      if (!items.length) {
        box.innerHTML = `<div class="muted" style="padding:18px">该分类暂未找到官方动态 Spine 样式。</div>`;
        return;
      }
      box.innerHTML = items
        .map((it) => {
          const cover = `${it.cover_url}${it.cover_url.includes("?") ? "&" : "?"}v=${_verBump}`;
          const isCard = category === "namecard";
          return `
          <div class="card" style="padding:10px;margin:0;background:var(--bg)">
            <div style="width:100%;height:${isCard ? "115px" : "96px"};border-radius:8px;overflow:hidden;background:rgba(15,23,42,0.75);border:1px solid var(--border);display:grid;place-items:center">
              <img src="${cover}" style="${isCard ? "width:100%;height:100%;object-fit:cover" : "max-width:84px;max-height:84px;object-fit:contain"}" />
            </div>
            <div style="margin-top:7px">
              <b style="font-size:13px">${esc(it.name)}</b>
              <div style="font-size:11px;color:var(--text-sec);margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis" title="${esc(it.desc)}">${esc(it.desc)}</div>
            </div>
            <div class="row" style="gap:5px;margin-top:8px">
              <button class="btn btn-sm btn-primary" style="flex:1;justify-content:center" onclick="profileRadarStudio.confirmDynBind('${esc(it.spine_key)}', this)">⚡ 选这款升级</button>
              <button class="btn btn-sm btn-teal" onclick="profileRadarStudio.openDynamicSpinePreview('${esc(category)}','${esc(it.spine_key)}','${esc(it.name)}')" title="先试看 60FPS 动态效果">🎬 试看</button>
            </div>
          </div>`;
        })
        .join("");
    } catch (e) {
      box.innerHTML = `<div class="muted" style="padding:18px;color:var(--danger)">加载失败：${esc(e.message)}</div>`;
    }
  }

  function closeDynBindModal() {
    const modal = document.getElementById("pa-dynbind-modal");
    if (modal) modal.classList.remove("open");
    paState.bindCtx = null;
  }

  async function confirmDynBind(spineKey, btn) {
    const ctx = paState.bindCtx;
    if (!ctx) return;
    const syncCover = !!document.getElementById("pa-dynbind-sync-cover")?.checked;
    try {
      await withBusy(btn, `正在将 #${ctx.itemId} 升级为动态 Spine (${spineKey})...`, async () => {
        const r = await api("pa_bind_dynamic_spine", {
          category: ctx.category,
          item_id: ctx.itemId,
          spine_key: spineKey,
          sync_cover: syncCover,
        });
        bumpVer();
        if (r.state) renderState(r.state);
        closeDynBindModal();
        toast(`✨ 已将「${ctx.itemName}」升级为动态 Spine「${r.result?.spine_name || spineKey}」，重启游戏生效！`, "ok");
        paSetSub(paState.sub);
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  // ---- Game Emojis Studio (81 Static + 6 Dynamic Spine Emojis) ----
  function paSetEmojiFilter(f) {
    paState.emoFilter = f || "all";
    document.querySelectorAll(".pa-emo-chip").forEach((b) => b.classList.toggle("active", b.dataset.f === paState.emoFilter));
    paLoadEmojis();
  }

  async function paLoadEmojis() {
    const dynGrid = document.getElementById("pa-emo-dyn-grid");
    const dynStats = document.getElementById("pa-emo-dyn-stats");
    const grid = document.getElementById("pa-emo-grid");
    const stats = document.getElementById("pa-emo-stats");
    if (!grid) return;
    grid.innerHTML = `<div class="muted" style="padding:20px"><span class="btn-spin"></span> 正在加载全游戏表情包图集...</div>`;
    try {
      const data = await api("pa_list_emojis", { query: paState.emoQuery, filter_mode: paState.emoFilter });
      const dyns = data.dynamic_spines || [];
      if (dynStats) dynStats.textContent = `共发现 ${dyns.length} 套动态 Spine 表情`;
      if (dynGrid) {
        dynGrid.innerHTML = dyns
          .map((it) => {
            const cover = `${it.cover_url}${it.cover_url.includes("?") ? "&" : "?"}v=${_verBump}`;
            const selId = `pa-emo-dyntex-${it.spine_key}`;
            const t0 = (it.textures && it.textures[0] && it.textures[0].name) || "";
            return `
            <div style="padding:8px;border-radius:9px;background:var(--bg-card);border:1px solid var(--border);display:flex;flex-direction:column;gap:7px">
              <div class="row" style="gap:9px;align-items:center">
                <div style="width:52px;height:52px;flex-shrink:0;border-radius:8px;background:rgba(15,23,42,0.65);border:1px solid var(--border);display:grid;place-items:center;overflow:hidden;cursor:pointer" onclick="profileRadarStudio.openDynamicSpinePreview('emoji','${esc(it.spine_key)}','${esc(it.name)}')">
                  <img src="${cover}" style="max-width:48px;max-height:48px;object-fit:contain" loading="lazy" />
                </div>
                <div style="flex:1;min-width:0">
                  <div style="font-size:12.5px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(it.name)}</div>
                  <div style="font-size:10.5px;color:var(--text-muted)">${esc(it.spine_key)}${it.modified ? " · 已改图集" : ""}</div>
                </div>
              </div>
              <input type="hidden" id="${esc(selId)}" value="${esc(t0)}" />
              <div class="row" style="gap:4px">
                <button class="btn btn-sm btn-teal" style="flex:1;padding:4px 6px;font-size:11px;justify-content:center" onclick="profileRadarStudio.openDynamicSpinePreview('emoji','${esc(it.spine_key)}','${esc(it.name)}')">🎬 试看 / GIF</button>
                <button class="btn btn-sm btn-primary" style="padding:4px 6px;font-size:11px" onclick="profileRadarStudio.paReplaceDynamicTex('emoji','${esc(it.spine_key)}','${esc(selId)}',this)" title="替换动态表情图集">🖼️</button>
                <button class="btn btn-sm" style="padding:4px 6px;font-size:11px" onclick="profileRadarStudio.paExportDynamicTex('emoji','${esc(it.spine_key)}',this)" title="导出原图集">⬇️</button>
                ${it.modified ? `<button class="btn btn-sm btn-danger" style="padding:4px 6px;font-size:11px" onclick="profileRadarStudio.paRestoreDynamicTex('emoji','${esc(it.spine_key)}',this)" title="还原">↩️</button>` : ""}
              </div>
            </div>`;
          })
          .join("");
      }

      if (stats) {
        stats.textContent =
          `全游戏共 ${data.total} 枚静态表情 · 匹配 ${data.matched} 枚` +
          (data.modified_count ? ` · 已自定义 ${data.modified_count} 枚` : "");
      }
      if (!data.items || !data.items.length) {
        grid.innerHTML = `<div class="muted" style="padding:24px;text-align:center">没有找到匹配的表情。</div>`;
        return;
      }
      grid.innerHTML = data.items
        .map((it) => {
          const img = `${it.preview_url}?v=${_verBump}`;
          const dynSk = it.spine_res || "";
          return `
          <div class="card" style="padding:9px;margin:0;background:var(--bg)">
            <div class="row" style="gap:9px;align-items:center">
              <div style="width:60px;height:60px;flex-shrink:0;border-radius:9px;background:rgba(15,23,42,0.55);border:1px solid var(--border);display:grid;place-items:center;overflow:hidden;cursor:pointer" onclick="profileRadarStudio.openLightbox('${img}','${esc(it.name)} (#${esc(it.id)})')">
                <img src="${img}" style="max-width:56px;max-height:56px;object-fit:contain" loading="lazy" />
              </div>
              <div style="flex:1;min-width:0">
                <div class="row" style="gap:4px;flex-wrap:wrap;align-items:center">
                  <b style="font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:110px" title="${esc(it.name)}">${esc(it.name)}</b>
                  <span style="font-size:10.5px;color:var(--text-muted)">#${esc(it.id)}</span>
                </div>
                <div class="row" style="gap:4px;margin-top:3px;flex-wrap:wrap">
                  ${dynSk ? `<span class="tag" style="font-size:9.5px;padding:1px 4px;background:rgba(168,85,247,0.22);color:#c084fc">✨ 动态</span>` : ""}
                  ${it.modified ? `<span class="tag" style="font-size:9.5px;padding:1px 4px;background:rgba(20,184,166,0.22);color:var(--teal)">已改</span>` : ""}
                </div>
                <div style="font-size:10.5px;color:var(--text-sec);margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis" title="${esc(it.desc)}">${esc(it.desc || `${it.width}×${it.height}`)}</div>
              </div>
            </div>
            <div class="row" style="gap:4px;margin-top:8px;flex-wrap:wrap">
              <button class="btn btn-sm btn-primary" style="flex:1;padding:4px 6px;font-size:11px;justify-content:center" onclick="profileRadarStudio.paReplaceEmoji('${esc(it.id)}',this)">🖼️ 换图</button>
              ${it.in_profilephoto ? `<button class="btn btn-sm" style="padding:4px 6px;font-size:11px;background:rgba(168,85,247,0.16);border-color:rgba(168,85,247,0.4);color:var(--text)" onclick="profileRadarStudio.openDynBindModal('emoji','${esc(it.id)}','${esc(it.name)}')" title="把这枚表情升级成官方动态 Spine 表情">✨</button>` : ""}
              ${dynSk ? `<button class="btn btn-sm btn-teal" style="padding:4px 6px;font-size:11px" onclick="profileRadarStudio.openDynamicSpinePreview('emoji','${esc(dynSk)}','${esc(it.name)}')" title="试看动态表情 / 导出 GIF">🎬</button>` : ""}
              <button class="btn btn-sm" style="padding:4px 6px;font-size:11px" onclick="profileRadarStudio.paSwapEmoji('${esc(it.id)}',this)" title="与其他官方表情互换">🔁</button>
              <button class="btn btn-sm" style="padding:4px 6px;font-size:11px" onclick="profileRadarStudio.paExportEmoji('${esc(it.id)}',this)" title="导出高清 PNG 当 QQ/微信表情">⬇️</button>
              ${it.modified ? `<button class="btn btn-sm btn-danger" style="padding:4px 6px;font-size:11px" onclick="profileRadarStudio.paRestoreEmoji('${esc(it.id)}',this)" title="还原原版">↩️</button>` : ""}
            </div>
          </div>`;
        })
        .join("");
    } catch (e) {
      grid.innerHTML = `<div class="muted" style="padding:18px;color:var(--danger)">加载失败：${esc(e.message)}</div>`;
    }
  }

  async function paReplaceEmoji(itemId, btn) {
    try {
      const picked = await window.StudioUpload.pickAndEditImage({
        title: `😜 替换游戏表情 #${itemId}`,
        subtitle: "拖入任意表情包/大肥鱼/二次元贴纸后，在二级裁剪框调整构图（默认保留透明底居中）",
        refImageUrl: `/api/pa/emoji_preview/${encodeURIComponent(itemId)}?v=${_verBump}`,
        refLabel: `游戏表情 #${itemId}`,
        defaultFit: "contain",
        defaultGhost: false,
      });
      if (!picked || !picked.path) return;
      await withBusy(btn, `正在替换游戏表情 #${itemId}...`, async () => {
        const r = await api("pa_replace_emoji", { item_id: itemId, image_path: picked.path, fit_mode: "stretch" });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`表情 #${itemId} 替换成功，重启游戏生效！`, "ok");
        await paLoadEmojis();
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function paSwapEmoji(itemId, btn) {
    const src = prompt(`要把表情 #${itemId} 换成哪枚官方表情？\n请输入源表情编号（如 1_1 / 158 / 208 / 329）：`, "");
    if (!src || !src.trim()) return;
    try {
      await withBusy(btn, `正在将表情 #${itemId} 互换为 #${src.trim()}...`, async () => {
        const r = await api("pa_replace_emoji", { item_id: itemId, source_id: src.trim() });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`表情 #${itemId} 已互换为 #${src.trim()}！`, "ok");
        await paLoadEmojis();
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function paRestoreEmoji(itemId, btn) {
    try {
      await withBusy(btn, `正在还原表情 #${itemId}...`, async () => {
        const r = await api("pa_restore_emoji", { item_id: itemId });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`表情 #${itemId} 已还原原版！`, "ok");
        await paLoadEmojis();
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function paExportEmoji(itemId, btn) {
    try {
      await withBusy(btn, `正在导出表情 #${itemId}...`, async () => {
        const r = await api("pa_export_emoji", { item_id: itemId });
        toast(`已导出高清表情 PNG：${r.path}`, "ok");
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function paExportAllEmojis(btn) {
    try {
      await withBusy(btn, "正在批量导出全部 81 枚游戏表情 PNG...", async () => {
        const r = await api("pa_export_all_emojis", {});
        toast(`已一键导出全部 ${r.exported} 枚游戏表情至 ${r.dir}`, "ok");
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  // ---- Built-in Spine 4.0 WebGL Dynamic Preview & Transparent GIF Exporter ----
  const dynPlayer = {
    raf: 0,
    gl: null,
    ctx: null,
    shader: null,
    batcher: null,
    mvp: null,
    skeletonRenderer: null,
    skeleton: null,
    animState: null,
    bounds: { cx: 0, cy: 0, w: 400, h: 400, pad: 1.12, clip: false },
    prefabVp: null,
    zoom: 1.0,
    panX: 0,
    panY: 0,
    clipToViewport: false,
    interactionsBound: false,
    lastTs: 0,
    bg: "dark",
    meta: null,
    textures: [],
  };

  function _b64ToUint8(b64) {
    const bin = atob(b64);
    const arr = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
    return arr;
  }

  function _syncClipBtnUi() {
    const btn = document.getElementById("btn-pa-spine-clip");
    if (!btn) return;
    if (dynPlayer.clipToViewport) {
      btn.classList.add("btn-primary");
      btn.textContent = "✂️ 官方画幅裁切：开";
    } else {
      btn.classList.remove("btn-primary");
      btn.textContent = "✂️ 官方画幅裁切：关";
    }
  }

  function _bindDynStageInteractions() {
    if (dynPlayer.interactionsBound) return;
    const cv = document.getElementById("pa-spine-canvas");
    if (!cv) return;
    dynPlayer.interactionsBound = true;
    let dragging = false;
    let lastX = 0;
    let lastY = 0;

    cv.addEventListener(
      "wheel",
      (ev) => {
        if (!dynPlayer.skeleton) return;
        ev.preventDefault();
        const factor = ev.deltaY < 0 ? 1.14 : 1 / 1.14;
        dynPlayer.zoom = Math.max(0.15, Math.min(8.0, dynPlayer.zoom * factor));
      },
      { passive: false }
    );
    cv.addEventListener("pointerdown", (ev) => {
      if (!dynPlayer.skeleton || ev.button !== 0) return;
      dragging = true;
      lastX = ev.clientX;
      lastY = ev.clientY;
      cv.style.cursor = "grabbing";
      try { cv.setPointerCapture(ev.pointerId); } catch (_) {}
    });
    cv.addEventListener("pointermove", (ev) => {
      if (!dragging || !dynPlayer.skeleton) return;
      const rect = cv.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const b = dynPlayer.bounds;
      const baseScale = Math.min(cv.width / (b.w * (b.pad || 1.1)), cv.height / (b.h * (b.pad || 1.1))) * dynPlayer.zoom;
      const dxCanvas = (ev.clientX - lastX) * (cv.width / rect.width);
      const dyCanvas = (ev.clientY - lastY) * (cv.height / rect.height);
      dynPlayer.panX -= dxCanvas / Math.max(1e-5, baseScale);
      dynPlayer.panY += dyCanvas / Math.max(1e-5, baseScale);
      lastX = ev.clientX;
      lastY = ev.clientY;
    });
    const endDrag = () => {
      if (!dragging) return;
      dragging = false;
      cv.style.cursor = "grab";
    };
    cv.addEventListener("pointerup", endDrag);
    cv.addEventListener("pointercancel", endDrag);
    cv.addEventListener("dblclick", () => resetDynamicSpineView());
  }

  function resetDynamicSpineView() {
    dynPlayer.zoom = 1.0;
    dynPlayer.panX = 0;
    dynPlayer.panY = 0;
  }

  function toggleDynamicSpineClip() {
    dynPlayer.clipToViewport = !dynPlayer.clipToViewport;
    _syncClipBtnUi();
  }

  function _computeDynBounds(skel, meta, prefabVp) {
    const cat = (meta && meta.category) || "";
    // 1. Official Unity Prefab viewport for dynamic namecards (exact 1344x736 mask framing)
    if (cat === "namecard" && prefabVp && prefabVp.vp_w > 100 && prefabVp.vp_h > 100) {
      return {
        cx: Number(prefabVp.vp_cx || 0),
        cy: Number(prefabVp.vp_cy || 0),
        w: Number(prefabVp.vp_w),
        h: Number(prefabVp.vp_h),
        pad: 1.04,
        clip: true,
        source: "prefab_mask",
      };
    }

    // 2. Spine ClippingAttachment bounding box (e.g. dynamic emojis emo_2_101..emo_4_101)
    let cMinX = Infinity, cMinY = Infinity, cMaxX = -Infinity, cMaxY = -Infinity;
    const verts = new Float32Array(2048);
    for (const slot of skel.drawOrder) {
      const att = slot.getAttachment();
      if (att && att instanceof spine.ClippingAttachment) {
        const n = att.worldVerticesLength;
        const buf = n <= verts.length ? verts : new Float32Array(n);
        att.computeWorldVertices(slot, 0, n, buf, 0, 2);
        for (let i = 0; i < n; i += 2) {
          if (buf[i] < cMinX) cMinX = buf[i];
          if (buf[i] > cMaxX) cMaxX = buf[i];
          if (buf[i + 1] < cMinY) cMinY = buf[i + 1];
          if (buf[i + 1] > cMaxY) cMaxY = buf[i + 1];
        }
      }
    }
    if (Number.isFinite(cMinX) && cMaxX - cMinX > 20 && cMaxY - cMinY > 20) {
      return {
        cx: (cMinX + cMaxX) / 2,
        cy: (cMinY + cMaxY) / 2,
        w: cMaxX - cMinX,
        h: cMaxY - cMinY,
        pad: 1.14,
        clip: false,
        source: "clip_attachment",
      };
    }

    // 3. Official SkeletonData design viewport (avatars, frames, unclipped emojis)
    const sd = skel.data;
    if (
      sd &&
      Number.isFinite(sd.width) &&
      Number.isFinite(sd.height) &&
      sd.width >= 20 &&
      sd.height >= 20 &&
      sd.width <= 3600 &&
      sd.height <= 3600
    ) {
      const isAvatar = cat === "avatar_head";
      return {
        cx: (sd.x || 0) + sd.width / 2,
        cy: (sd.y || 0) + sd.height / 2,
        w: sd.width,
        h: sd.height,
        pad: isAvatar ? 1.08 : 1.18,
        clip: isAvatar,
        source: "skel_data",
      };
    }

    // 4. Robust outlier-resistant visible-slot bounding box (ignore alpha<=0.05 & far off-screen VFX)
    const boxes = [];
    for (const slot of skel.drawOrder) {
      const att = slot.getAttachment();
      if (!att || (slot.color && slot.color.a <= 0.05)) continue;
      let sx0 = Infinity, sy0 = Infinity, sx1 = -Infinity, sy1 = -Infinity;
      if (att instanceof spine.RegionAttachment) {
        att.computeWorldVertices(slot.bone, verts, 0, 2);
        for (let i = 0; i < 8; i += 2) {
          if (verts[i] < sx0) sx0 = verts[i];
          if (verts[i] > sx1) sx1 = verts[i];
          if (verts[i + 1] < sy0) sy0 = verts[i + 1];
          if (verts[i + 1] > sy1) sy1 = verts[i + 1];
        }
      } else if (att instanceof spine.MeshAttachment) {
        const n = att.worldVerticesLength;
        const buf = n <= verts.length ? verts : new Float32Array(n);
        att.computeWorldVertices(slot, 0, n, buf, 0, 2);
        for (let i = 0; i < n; i += 2) {
          if (buf[i] < sx0) sx0 = buf[i];
          if (buf[i] > sx1) sx1 = buf[i];
          if (buf[i + 1] < sy0) sy0 = buf[i + 1];
          if (buf[i + 1] > sy1) sy1 = buf[i + 1];
        }
      } else {
        continue;
      }
      if (Number.isFinite(sx0)) {
        boxes.push({ x0: sx0, y0: sy0, x1: sx1, y1: sy1, cx: (sx0 + sx1) / 2, cy: (sy0 + sy1) / 2, sz: Math.max(sx1 - sx0, sy1 - sy0) });
      }
    }
    if (!boxes.length) {
      return { cx: 0, cy: 0, w: 500, h: 500, pad: 1.15, clip: false, source: "fallback" };
    }
    const cxs = boxes.map((b) => b.cx).sort((a, b) => a - b);
    const cys = boxes.map((b) => b.cy).sort((a, b) => a - b);
    const szs = boxes.map((b) => b.sz).sort((a, b) => a - b);
    const medX = cxs[Math.floor(cxs.length / 2)];
    const medY = cys[Math.floor(cys.length / 2)];
    const medSz = Math.max(40, szs[Math.floor(szs.length / 2)]);
    const iqrX = Math.max(medSz * 1.5, cxs[Math.floor(cxs.length * 0.75)] - cxs[Math.floor(cxs.length * 0.25)]);
    const iqrY = Math.max(medSz * 1.5, cys[Math.floor(cys.length * 0.75)] - cys[Math.floor(cys.length * 0.25)]);

    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const bx of boxes) {
      if (bx.sz > medSz * 8) continue;
      if (Math.abs(bx.cx - medX) > iqrX * 3.5 || Math.abs(bx.cy - medY) > iqrY * 3.5) continue;
      if (bx.x0 < minX) minX = bx.x0;
      if (bx.x1 > maxX) maxX = bx.x1;
      if (bx.y0 < minY) minY = bx.y0;
      if (bx.y1 > maxY) maxY = bx.y1;
    }
    if (!Number.isFinite(minX) || maxX - minX < 10) {
      minX = Math.min(...boxes.map((b) => b.x0));
      maxX = Math.max(...boxes.map((b) => b.x1));
      minY = Math.min(...boxes.map((b) => b.y0));
      maxY = Math.max(...boxes.map((b) => b.y1));
    }
    return {
      cx: (minX + maxX) / 2,
      cy: (minY + maxY) / 2,
      w: Math.max(40, maxX - minX),
      h: Math.max(40, maxY - minY),
      pad: 1.15,
      clip: false,
      source: "robust_cluster",
    };
  }

  function _drawDynSpineFrame(transparentBg) {
    const cv = document.getElementById("pa-spine-canvas");
    if (!cv || !dynPlayer.gl || !dynPlayer.skeleton) return;
    const gl = dynPlayer.gl;
    gl.disable(gl.SCISSOR_TEST);
    gl.viewport(0, 0, cv.width, cv.height);
    if (transparentBg || dynPlayer.bg === "checker") {
      gl.clearColor(0, 0, 0, 0);
    } else if (dynPlayer.bg === "light") {
      gl.clearColor(0.95, 0.97, 1.0, 1);
    } else {
      gl.clearColor(0.043, 0.067, 0.125, 1);
    }
    gl.clear(gl.COLOR_BUFFER_BIT);

    const b = dynPlayer.bounds;
    const pad = b.pad || 1.12;
    const baseScale = Math.min(cv.width / (b.w * pad), cv.height / (b.h * pad));
    const scale = baseScale * (dynPlayer.zoom || 1.0);
    const vw = cv.width / scale;
    const vh = cv.height / scale;
    const camCx = b.cx + (dynPlayer.panX || 0);
    const camCy = b.cy + (dynPlayer.panY || 0);
    const left = camCx - vw / 2;
    const bottom = camCy - vh / 2;
    dynPlayer.mvp.ortho2d(left, bottom, vw, vh);

    // Optional official UI viewport scissor mask (clips off-screen standby slots & oversized BG rays)
    if (dynPlayer.clipToViewport) {
      const vpLeft = b.cx - b.w / 2;
      const vpBottom = b.cy - b.h / 2;
      const sx = Math.round((vpLeft - left) * scale);
      const sy = Math.round((vpBottom - bottom) * scale);
      const sw = Math.round(b.w * scale);
      const sh = Math.round(b.h * scale);
      const cx0 = Math.max(0, Math.min(cv.width, sx));
      const cy0 = Math.max(0, Math.min(cv.height, sy));
      const cx1 = Math.max(cx0, Math.min(cv.width, sx + sw));
      const cy1 = Math.max(cy0, Math.min(cv.height, sy + sh));
      gl.enable(gl.SCISSOR_TEST);
      gl.scissor(cx0, cy0, Math.max(0, cx1 - cx0), Math.max(0, cy1 - cy0));
    }

    dynPlayer.shader.bind();
    dynPlayer.shader.setUniformi(spine.Shader.SAMPLER, 0);
    dynPlayer.shader.setUniform4x4f(spine.Shader.MVP_MATRIX, dynPlayer.mvp.values);
    dynPlayer.batcher.begin(dynPlayer.shader);
    dynPlayer.skeletonRenderer.premultipliedAlpha = true;
    dynPlayer.skeletonRenderer.draw(dynPlayer.batcher, dynPlayer.skeleton);
    dynPlayer.batcher.end();
    dynPlayer.shader.unbind();
    if (dynPlayer.clipToViewport) {
      gl.disable(gl.SCISSOR_TEST);
    }
  }

  function _dynLoop(ts) {
    if (!dynPlayer.skeleton) return;
    const dt = dynPlayer.lastTs ? Math.min(0.05, (ts - dynPlayer.lastTs) / 1000) : 0.016;
    dynPlayer.lastTs = ts;
    dynPlayer.animState.update(dt);
    dynPlayer.animState.apply(dynPlayer.skeleton);
    dynPlayer.skeleton.updateWorldTransform();
    _drawDynSpineFrame(false);
    dynPlayer.raf = requestAnimationFrame(_dynLoop);
  }

  function _disposeDynSpine() {
    if (dynPlayer.raf) cancelAnimationFrame(dynPlayer.raf);
    dynPlayer.raf = 0;
    dynPlayer.skeleton = null;
    dynPlayer.animState = null;
    dynPlayer.lastTs = 0;
    if (dynPlayer.textures.length && dynPlayer.gl) {
      for (const t of dynPlayer.textures) {
        try { t.dispose(); } catch (_) {}
      }
      dynPlayer.textures = [];
    }
  }

  function setDynamicSpineBg(bg) {
    dynPlayer.bg = bg || "dark";
    const st = document.getElementById("pa-spine-stage");
    if (st) {
      if (bg === "checker") {
        st.style.background = "repeating-conic-gradient(#1e293b 0% 25%, #0f172a 0% 50%) 50% / 20px 20px";
      } else if (bg === "light") {
        st.style.background = "#f1f5f9";
      } else {
        st.style.background = "#0b1120";
      }
    }
  }

  function setDynamicSpineAnim(animName) {
    if (!dynPlayer.animState || !dynPlayer.skeleton || !animName) return;
    dynPlayer.skeleton.setToSetupPose();
    dynPlayer.animState.setAnimation(0, animName, true);
    dynPlayer.animState.apply(dynPlayer.skeleton);
    dynPlayer.skeleton.updateWorldTransform();
    dynPlayer.bounds = _computeDynBounds(dynPlayer.skeleton, dynPlayer.meta, dynPlayer.prefabVp);
  }

  async function openDynamicSpinePreview(category, spineKey, title) {
    const modal = document.getElementById("pa-spine-modal");
    const ttl = document.getElementById("pa-spine-title");
    const hud = document.getElementById("pa-spine-hud");
    const sel = document.getElementById("pa-spine-anim-sel");
    const cv = document.getElementById("pa-spine-canvas");
    if (!modal || !cv) return;
    if (!window.spine) {
      toast("未加载 Spine 4.0 WebGL 运行时，请刷新页面", "err");
      return;
    }

    _disposeDynSpine();
    _bindDynStageInteractions();
    setDynamicSpineBg("dark");
    // Adjust canvas internal resolution for crisp aspect ratio
    if (category === "namecard") {
      cv.width = 880;
      cv.height = 482;
    } else {
      cv.width = 840;
      cv.height = 450;
    }
    resetDynamicSpineView();
    if (ttl) ttl.textContent = `✨ 动态 Spine 预览 · ${title || spineKey} (${spineKey})`;
    if (hud) hud.textContent = "⏳ 正在解析 Spine 4.0 骨骼与高清图集...";
    if (sel) sel.innerHTML = "";
    modal.classList.add("open");

    try {
      const data = await api("pa_dynamic_spine_bundle", { category, spine_key: spineKey });
      dynPlayer.meta = { category, spineKey, title: title || spineKey };
      dynPlayer.prefabVp = data.prefab_viewport || null;
      if (!dynPlayer.gl) {
        const gl =
          cv.getContext("webgl", { alpha: true, premultipliedAlpha: true, preserveDrawingBuffer: true, antialias: true }) ||
          cv.getContext("experimental-webgl", { alpha: true, premultipliedAlpha: true, preserveDrawingBuffer: true, antialias: true });
        if (!gl) throw new Error("浏览器 WebGL 初始化失败");
        spine.GLTexture.DISABLE_UNPACK_PREMULTIPLIED_ALPHA_WEBGL = true;
        dynPlayer.gl = gl;
        dynPlayer.shader = spine.Shader.newTwoColoredTextured(gl);
        dynPlayer.batcher = new spine.PolygonBatcher(gl);
        dynPlayer.mvp = new spine.Matrix4();
        dynPlayer.skeletonRenderer = new spine.SkeletonRenderer(gl);
        dynPlayer.skeletonRenderer.premultipliedAlpha = true;
      }

      // Load all atlas page images first
      const pageNames = Array.from(new Set(data.textures || []));
      const loadedImgs = {};
      await Promise.all(
        pageNames.map(
          (tn) =>
            new Promise((resolve, reject) => {
              const im = new Image();
              im.crossOrigin = "anonymous";
              im.onload = () => {
                loadedImgs[tn] = im;
                loadedImgs[tn + ".png"] = im;
                resolve();
              };
              im.onerror = () => reject(new Error(`加载图集页失败: ${tn}`));
              im.src = `${data.tex_url_prefix}${encodeURIComponent(tn)}?v=${_verBump}`;
            })
        )
      );

      // Build TextureAtlas with declared-space getImage guard (same as v1.3.3 fix)
      const atlas = new spine.TextureAtlas(data.atlas_text);
      for (const page of atlas.pages) {
        const stem = page.name.replace(/\.png$/i, "");
        const img = loadedImgs[page.name] || loadedImgs[stem] || loadedImgs[pageNames[0]];
        const glTex = new spine.GLTexture(dynPlayer.gl, img, false);
        const declW = page.width || img.width;
        const declH = page.height || img.height;
        glTex.getImage = () => ({ width: declW, height: declH });
        dynPlayer.textures.push(glTex);
        page.setTexture(glTex);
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
      const bin = new spine.SkeletonBinary(loader);
      const skelData = bin.readSkeletonData(_b64ToUint8(data.skel_b64));
      const skel = new spine.Skeleton(skelData);
      skel.setToSetupPose();
      const stateData = new spine.AnimationStateData(skelData);
      const animState = new spine.AnimationState(stateData);
      const anims = (skelData.animations || []).map((a) => a.name);
      const prefAnim = dynPlayer.prefabVp && dynPlayer.prefabVp.starting_animation;
      const initAnim = prefAnim && anims.includes(prefAnim) ? prefAnim : anims[0] || "";
      if (sel) {
        sel.innerHTML = anims
          .map((a) => `<option value="${esc(a)}"${a === initAnim ? " selected" : ""}>动作：${esc(a)}</option>`)
          .join("");
      }
      if (initAnim) {
        animState.setAnimation(0, initAnim, true);
      }
      animState.apply(skel);
      skel.updateWorldTransform();
      dynPlayer.skeleton = skel;
      dynPlayer.animState = animState;
      dynPlayer.bounds = _computeDynBounds(skel, dynPlayer.meta, dynPlayer.prefabVp);
      dynPlayer.clipToViewport = Boolean(dynPlayer.bounds.clip);
      _syncClipBtnUi();

      if (hud) {
        const curAnimObj = (skelData.animations || []).find((a) => a.name === initAnim) || skelData.animations[0];
        const durStr = curAnimObj ? `${(curAnimObj.duration || 0).toFixed(2)}s` : "静态";
        const vpTag =
          dynPlayer.bounds.source === "prefab_mask"
            ? " · 官方名片视口"
            : dynPlayer.bounds.source === "clip_attachment"
            ? " · 官方遮罩视口"
            : dynPlayer.bounds.source === "skel_data"
            ? " · 官方设计视口"
            : "";
        hud.textContent = `Spine 4.0 · ${anims.length} 条动画 · 周期 ${durStr} · ${pageNames.length} 页图集${vpTag}`;
      }
      dynPlayer.lastTs = 0;
      dynPlayer.raf = requestAnimationFrame(_dynLoop);
    } catch (e) {
      if (hud) hud.textContent = "加载失败：" + e.message;
      toast("动态 Spine 预览失败：" + e.message, "err");
    }
  }

  function closeDynamicSpinePreview() {
    _disposeDynSpine();
    const modal = document.getElementById("pa-spine-modal");
    if (modal) modal.classList.remove("open");
  }

  async function exportDynamicSpineGif(btn) {
    if (!dynPlayer.skeleton || !dynPlayer.animState) return;
    const cv = document.getElementById("pa-spine-canvas");
    if (!cv) return;
    const curTrack = dynPlayer.animState.getCurrent(0);
    const animName = curTrack && curTrack.animation ? curTrack.animation.name : "";
    const dur = Math.max(0.6, Math.min(4.0, (curTrack && curTrack.animation && curTrack.animation.duration) || 1.6));
    const fps = 16;
    const frameCount = Math.max(10, Math.min(64, Math.round(dur * fps)));
    const dt = dur / frameCount;
    const isCard = dynPlayer.meta && dynPlayer.meta.category === "namecard";
    const outW = isCard ? 480 : 320;
    const outH = isCard ? 280 : 320;
    const off = document.createElement("canvas");
    off.width = outW;
    off.height = outH;
    const octx = off.getContext("2d");

    await withBusy(btn, `正在录制 ${frameCount} 帧透明循环 GIF...`, async () => {
      if (dynPlayer.raf) cancelAnimationFrame(dynPlayer.raf);
      dynPlayer.raf = 0;
      const frames = [];
      try {
        if (animName) dynPlayer.animState.setAnimation(0, animName, true);
        for (let i = 0; i < frameCount; i++) {
          if (i > 0) dynPlayer.animState.update(dt);
          dynPlayer.animState.apply(dynPlayer.skeleton);
          dynPlayer.skeleton.updateWorldTransform();
          _drawDynSpineFrame(true);
          octx.clearRect(0, 0, outW, outH);
          // Center-fit canvas onto export canvas
          const sc = Math.min(outW / cv.width, outH / cv.height);
          const dw = cv.width * sc;
          const dh = cv.height * sc;
          octx.drawImage(cv, (outW - dw) / 2, (outH - dh) / 2, dw, dh);
          frames.push(off.toDataURL("image/png"));
        }
        const r = await api("pa_export_dynamic_gif", {
          frames,
          fps,
          name: `${(dynPlayer.meta && dynPlayer.meta.title) || "dynamic"}_${(dynPlayer.meta && dynPlayer.meta.spineKey) || "spine"}`,
        });
        toast(`🎞️ 透明循环 GIF 导出成功（${r.frames} 帧，${(r.size / 1024).toFixed(0)} KB）：${r.path}`, "ok");
      } finally {
        dynPlayer.lastTs = 0;
        dynPlayer.raf = requestAnimationFrame(_dynLoop);
      }
    });
  }

  function exportDynamicSpinePng() {
    if (!dynPlayer.skeleton) return;
    const cv = document.getElementById("pa-spine-canvas");
    if (!cv) return;
    _drawDynSpineFrame(true);
    const url = cv.toDataURL("image/png");
    const a = document.createElement("a");
    a.href = url;
    a.download = `${(dynPlayer.meta && dynPlayer.meta.spineKey) || "dynamic_spine"}.png`;
    a.click();
    _drawDynSpineFrame(false);
    toast("已保存当前帧透明 PNG！", "ok");
  }

  // =========================================================================
  // 2. WEEKLY UPDATE RADAR 2.0 (周更透视镜 + 配置表深度解包)
  // =========================================================================
  const radarState = {
    sub: "config", // config | diff | latest
    snapshots: null,
    cfgSnapshots: [],
    cfgMode: "latest", // latest | diff
    cfgCat: "skill_effects",
    cfgQuery: "",
    cfgSearchTimer: null,
    cfgLatestData: null,
    cfgDiffData: null,
    lastMarkdown: "",
  };

  function radarSetSub(sub) {
    radarState.sub = sub;
    document.querySelectorAll(".radar-subtab").forEach((b) => b.classList.toggle("active", b.dataset.sub === sub));
    document.querySelectorAll(".radar-subpanel").forEach((p) => (p.style.display = p.id === "radar-sub-" + sub ? "block" : "none"));
    if (sub === "config") radarInitConfigTab();
    else if (sub === "diff") radarLoadSnapshots();
    else {
      radarLoadLatest();
      if (window.V2Studio) window.V2Studio.loadWeeklyPreviewBanners();
    }
  }

  async function radarInitConfigTab() {
    try {
      const data = await api("radar_config_snapshots", {});
      radarState.cfgSnapshots = data.snapshots || [];
      const opts = radarState.cfgSnapshots
        .map((s) => `<option value="${esc(s.version)}">${esc(s.label)} (${esc(s.source)})</option>`)
        .join("");
      const selVer = document.getElementById("radar-cfg-ver");
      const selOld = document.getElementById("radar-cfg-old");
      const selNew = document.getElementById("radar-cfg-new");
      if (selVer) selVer.innerHTML = opts || `<option value="">暂无配置表</option>`;
      if (selOld) selOld.innerHTML = opts || `<option value="">暂无配置表</option>`;
      if (selNew) selNew.innerHTML = opts || `<option value="">暂无配置表</option>`;
      if (radarState.cfgSnapshots.length >= 2) {
        if (selNew) selNew.value = radarState.cfgSnapshots[0].version;
        if (selOld) selOld.value = radarState.cfgSnapshots[1].version;
      }
      if (radarState.cfgMode === "diff" && radarState.cfgSnapshots.length >= 2) {
        await radarRunConfigDiff();
      } else {
        radarSetCfgMode("latest", true);
      }
    } catch (e) {
      const box = document.getElementById("radar-cfg-result");
      if (box) box.innerHTML = `<div class="muted" style="color:var(--danger)">加载配置表快照失败：${esc(e.message)}</div>`;
    }
  }

  function radarSetCfgMode(mode, skipRefresh) {
    radarState.cfgMode = mode === "diff" ? "diff" : "latest";
    document.querySelectorAll(".radar-cfg-mode").forEach((b) => b.classList.toggle("active", b.dataset.m === radarState.cfgMode));
    const diffBar = document.getElementById("radar-cfg-diff-bar");
    const latBar = document.getElementById("radar-cfg-latest-bar");
    if (diffBar) diffBar.style.display = radarState.cfgMode === "diff" ? "flex" : "none";
    if (latBar) latBar.style.display = radarState.cfgMode === "latest" ? "flex" : "none";
    if (radarState.cfgMode === "diff") {
      if (radarState.cfgSnapshots.length < 2) {
        const box = document.getElementById("radar-cfg-result");
        if (box) {
          box.innerHTML = `<div class="card" style="background:var(--bg);padding:16px">
            <div style="font-size:13.5px;font-weight:700;margin-bottom:6px">📸 已自动保存当前配置表深度基线（${esc((radarState.cfgSnapshots[0] && radarState.cfgSnapshots[0].label) || "")}）</div>
            <div class="muted" style="font-size:12.5px;line-height:1.6">
              目前本地仅有 1 份 <code>ConfigPackage</code> 深度快照。等游戏下一次更新后再打开此处，就会自动列出全部新增/暗改的<b>技能词条、完整技能、战斗印记、魂印、精灵种族值与刻印</b>！<br/>
              现在可以先切换左侧 <b>「🆕 最新入库 / 全表搜索」</b>，实时浏览并检索当前包内最新一批词条、年费占位技能与战斗印记～
            </div>
          </div>`;
        }
      } else if (!skipRefresh) {
        radarRunConfigDiff();
      }
    } else {
      radarLoadConfigLatest();
    }
  }

  function radarSetCfgCat(cat) {
    radarState.cfgCat = cat;
    document.querySelectorAll(".radar-cfg-cat").forEach((b) => b.classList.toggle("active", b.dataset.c === cat));
    radarRenderConfigView();
  }

  function radarOnCfgSearch(val) {
    radarState.cfgQuery = String(val || "").trim();
    clearTimeout(radarState.cfgSearchTimer);
    radarState.cfgSearchTimer = setTimeout(() => {
      if (radarState.cfgMode === "latest") radarLoadConfigLatest();
      else radarRenderConfigView();
    }, 240);
  }

  async function radarLoadConfigLatest() {
    const box = document.getElementById("radar-cfg-result");
    const ver = document.getElementById("radar-cfg-ver")?.value || "";
    if (box) box.innerHTML = `<div class="muted" style="padding:18px"><span class="btn-spin"></span> 正在深度解包 ConfigPackage 配置表...</div>`;
    try {
      const data = await api("radar_config_latest", { ver, limit: 60, query: radarState.cfgQuery });
      radarState.cfgLatestData = data;
      _updateCfgPillCounts(data.counts || {}, false);
      radarRenderConfigView();
    } catch (e) {
      if (box) box.innerHTML = `<div class="muted" style="color:var(--danger)">解析失败：${esc(e.message)}</div>`;
    }
  }

  async function radarRunConfigDiff(btn) {
    const oldVer = document.getElementById("radar-cfg-old")?.value || "";
    const newVer = document.getElementById("radar-cfg-new")?.value || "";
    const box = document.getElementById("radar-cfg-result");
    if (!oldVer || !newVer || oldVer === newVer) {
      toast("请选择两个不同的配置表版本进行对比", "warn");
      return;
    }
    if (box) box.innerHTML = `<div class="muted" style="padding:18px"><span class="btn-spin"></span> 正在深度对比两版 ConfigPackage 全表数据...</div>`;
    try {
      const run = async () => {
        const diff = await api("radar_config_diff", { old_ver: oldVer, new_ver: newVer });
        radarState.cfgDiffData = diff;
        radarState.lastMarkdown = diff.markdown || "";
        const s = diff.summary || {};
        _updateCfgPillCounts(
          {
            skill_effects: (s.skill_effects_added || 0) + (s.skill_effects_changed || 0),
            moves: (s.moves_added || 0) + (s.moves_changed || 0),
            sign_icons: (s.sign_icons_added || 0) + (s.sign_icons_changed || 0),
            effect_des: s.effect_des_added || 0,
            pet_effects: (s.pet_effects_added || 0) + (s.pet_effects_changed || 0),
            monsters: (s.monsters_added || 0) + (s.monsters_changed || 0),
            mintmarks: s.mintmarks_added || 0,
          },
          true
        );
        radarRenderConfigView();
      };
      if (btn) await withBusy(btn, "正在深度对比配置表...", run);
      else await run();
    } catch (e) {
      if (box) box.innerHTML = `<div class="muted" style="color:var(--danger)">对比失败：${esc(e.message)}</div>`;
    }
  }

  function _updateCfgPillCounts(counts, isDiff) {
    const labels = {
      skill_effects: "📝 技能词条",
      moves: "⚡ 完整技能",
      sign_icons: "🔖 战斗印记",
      effect_des: "📘 效果词典",
      pet_effects: "✨ 精灵魂印",
      monsters: "🧬 精灵种族",
      mintmarks: "🔮 刻印表",
    };
    document.querySelectorAll(".radar-cfg-cat").forEach((b) => {
      const c = b.dataset.c;
      const n = counts[c];
      const suf = n !== undefined ? (isDiff ? (n > 0 ? ` (+${n})` : " (0)") : ` (${n})`) : "";
      b.textContent = (labels[c] || c) + suf;
    });
  }

  function _renderCfgItemCard(cat, item, badgeHtml) {
    if (cat === "skill_effects") {
      const stripped = String(item.desc || "").replace(/\[(?:命中|固有|先手|Boss有效)\]/g, "").trim();
      let emptyHint = `🔒 官方未启用空白占坑词条（官方原文留空 · 含 ${item.arg_cnt || 0} 个参数）`;
      if (item.test_only && item.sample_ref) {
        emptyHint = `🧪 官方内部测试空壳词条（仅绑定 ${esc(item.sample_ref)}，官方原文留空 · 含 ${item.arg_cnt || 0} 个参数）`;
      } else if (item.ref_count === 0) {
        emptyHint = `🔒 官方预留未启用空词条（当前 0 技能引用，官方原文留空 · 含 ${item.arg_cnt || 0} 个参数）`;
      }
      const bodyHtml = stripped
        ? (item.html || esc(item.desc || ""))
        : `${item.html || ""} <span style="color:var(--text-muted);font-style:italic">${emptyHint}</span>`;
      return `
        <div class="row" style="gap:10px;padding:9px 12px;border-radius:10px;background:var(--bg);border:1px solid var(--border);align-items:flex-start">
          <div style="flex-shrink:0;display:flex;align-items:center;gap:6px;min-width:92px">
            ${badgeHtml || '<span class="cfg-new-tag">词条</span>'}
            <span style="font-family:monospace;font-size:12px;font-weight:700;color:var(--teal)">#${item.id}</span>
          </div>
          <div style="flex:1;min-width:0;font-size:12.5px;line-height:1.55;color:var(--text)">
            ${bodyHtml}
          </div>
          ${item.tag ? `<span class="tag" style="flex-shrink:0;font-size:11px">${esc(item.tag)}</span>` : ""}
        </div>`;
    }
    if (cat === "moves") {
      const prio = item.prio ? `<span class="tag" style="font-size:10.5px;background:rgba(245,158,11,0.18);color:#fbbf24">先制 ${item.prio > 0 ? "+" + item.prio : item.prio}</span>` : "";
      const mh = item.must_hit ? `<span class="tag" style="font-size:10.5px;background:rgba(16,185,129,0.18);color:#34d399">必中</span>` : "";
      const effHtml = (item.effects || []).length
        ? item.effects.map((ef) => `<div style="margin-top:4px;font-size:12.5px;line-height:1.55">• ${ef.html || esc(ef.plain || "")}</div>`).join("")
        : `<div style="margin-top:4px;font-size:12px;color:var(--text-sec)">${esc(item.info || "无附加效果")}</div>`;
      return `
        <div style="padding:10px 13px;border-radius:10px;background:var(--bg);border:1px solid var(--border)">
          <div class="row" style="gap:7px;flex-wrap:wrap;align-items:center">
            ${badgeHtml || ""}
            <b style="font-size:13.5px">${esc(item.name || "(未命名)")}</b>
            <span style="font-family:monospace;font-size:11.5px;color:var(--text-muted)">#${item.id}</span>
            <span class="tag tag-teal" style="font-size:10.5px">${esc(item.type_name || "")} · ${esc(item.cat_label || "")}</span>
            <span class="tag" style="font-size:10.5px">威力 ${item.power} · PP ${item.max_pp}</span>
            ${prio}${mh}
          </div>
          ${effHtml}
        </div>`;
    }
    if (cat === "sign_icons") {
      const pills = (item.tags || []).map((t, idx) => {
        const cls = idx === 0 ? "pill-gen" : t === "tips" ? "pill-tip" : "pill-num";
        return `<span class="cfg-sign-pill ${cls}">${esc(t)}</span>`;
      }).join(" ");
      const pets = (item.pet_names || []).length ? `<div style="font-size:11px;color:var(--teal);margin-top:3px">关联精灵：${esc(item.pet_names.join(" / "))}</div>` : "";
      return `
        <div class="row" style="gap:12px;padding:10px 13px;border-radius:10px;background:var(--bg);border:1px solid var(--border);align-items:center">
          <div style="min-width:60px;font-family:monospace;font-size:12.5px;font-weight:700;color:var(--accent)">#${item.id}</div>
          <div style="min-width:110px;font-weight:700;font-size:13.5px">${badgeHtml || ""} ${esc(item.name || "")}</div>
          <div style="flex:1;min-width:0;font-size:12.5px;color:var(--text-sec);line-height:1.5">
            ${esc(item.des || "(暂无描述)")}
            ${pets}
          </div>
          <div style="display:flex;flex-direction:column;gap:4px;align-items:flex-end;flex-shrink:0">${pills}</div>
        </div>`;
    }
    if (cat === "effect_des") {
      return `
        <div class="row" style="gap:10px;padding:9px 12px;border-radius:10px;background:var(--bg);border:1px solid var(--border);align-items:flex-start">
          <span style="font-family:monospace;font-size:12px;color:var(--accent);min-width:54px">#${item.id}</span>
          <b style="min-width:110px;font-size:13px">${badgeHtml || ""} ${esc(item.name || "")}</b>
          <div style="flex:1;font-size:12.5px;color:var(--text-sec);line-height:1.5">${esc(item.desc || "")}${item.monsters ? ` <span class="tag" style="font-size:10.5px">精灵:${esc(item.monsters)}</span>` : ""}</div>
        </div>`;
    }
    if (cat === "pet_effects") {
      return `
        <div style="padding:10px 13px;border-radius:10px;background:var(--bg);border:1px solid var(--border)">
          <div class="row" style="gap:9px;align-items:center;margin-bottom:6px">
            <img src="/api/avatar/${item.pet_id}" style="width:36px;height:36px;border-radius:7px;object-fit:cover;background:var(--bg-card)" onerror="this.style.display='none'" />
            ${badgeHtml || ""}
            <b style="font-size:13.5px">${esc(item.pet_name || ("#" + item.pet_id))}</b>
            <span style="font-size:11.5px;color:var(--text-muted)">精灵 #${item.pet_id} · 魂印 #${item.id}</span>
          </div>
          <div style="font-size:12px;line-height:1.6;color:var(--text-sec);white-space:pre-line">${esc(item.plain || "")}</div>
        </div>`;
    }
    if (cat === "monsters") {
      return `
        <div class="row" style="gap:10px;padding:9px 12px;border-radius:10px;background:var(--bg);border:1px solid var(--border);align-items:center">
          <img src="/api/avatar/${item.id}" style="width:42px;height:42px;border-radius:8px;object-fit:cover;background:var(--bg-card)" onerror="this.style.display='none'" />
          <div style="flex:1;min-width:0">
            <div class="row" style="gap:6px;align-items:center">
              ${badgeHtml || ""}
              <b style="font-size:13.5px">${esc(item.name)}</b>
              <span style="font-size:11.5px;color:var(--text-muted)">#${item.id}</span>
              <span class="tag tag-teal" style="font-size:10.5px">${esc(item.type_name || "")}</span>
              <span class="tag" style="font-size:10.5px">总和 ${item.total}</span>
            </div>
            <div style="font-size:11.5px;color:var(--text-sec);margin-top:3px">
              体力 ${item.hp} · 攻击 ${item.atk} · 防御 ${item.def} · 特攻 ${item.spatk} · 特防 ${item.spdef} · 速度 ${item.spd}
            </div>
          </div>
          <button class="btn btn-sm" onclick="if(window.jumpToAnimPreview){jumpToAnimPreview('${item.id}');}" title="查看动画预览">🎬</button>
        </div>`;
    }
    // mintmarks
    const rColors = { 1: "#94a3b8", 2: "#22c55e", 3: "#3b82f6", 4: "#a855f7", 5: "#f59e0b", 6: "#ef4444" };
    const rc = rColors[item.rarity] || "#94a3b8";
    return `
      <div class="row" style="gap:10px;padding:9px 12px;border-radius:10px;background:var(--bg);border:1px solid ${rc}55;align-items:center">
        <img src="/api/mm/icon/${item.id}" style="width:38px;height:38px;border-radius:7px;object-fit:contain;background:rgba(15,23,42,0.5);border:1px solid ${rc}" onerror="this.style.display='none'" />
        <div style="flex:1;min-width:0">
          <div class="row" style="gap:6px;align-items:center">
            ${badgeHtml || ""}
            <b style="font-size:13px">${esc(item.name)}</b>
            <span style="font-size:11px;color:var(--text-muted)">#${item.id}</span>
            <span class="tag" style="font-size:10.5px;color:${rc};border-color:${rc}66">${esc(item.rarity_label || "")}</span>
          </div>
          ${item.effect ? `<div style="font-size:11.5px;color:var(--text-sec);margin-top:2px">${esc(item.effect)}</div>` : ""}
        </div>
      </div>`;
  }

  function radarRenderConfigView() {
    const box = document.getElementById("radar-cfg-result");
    if (!box) return;
    const cat = radarState.cfgCat;
    if (radarState.cfgMode === "latest") {
      const data = radarState.cfgLatestData;
      if (!data || !data.ok) {
        box.innerHTML = `<div class="muted" style="padding:18px">暂无可解析的配置表数据。</div>`;
        return;
      }
      const list = data[cat] || [];
      if (!list.length) {
        box.innerHTML = `<div class="muted" style="padding:20px;text-align:center">当前条件下没有匹配的条目。</div>`;
        return;
      }
      // Build copyable markdown for current latest view
      radarState.lastMarkdown =
        `## 📜 赛尔号配置表速览（${data.label || data.version}）\n` +
        list
          .slice(0, 30)
          .map((it) => `- \`#${it.id}\` **${it.name || it.tag || ""}** ${it.effects_plain || it.desc || it.des || it.plain || ""}`.trim())
          .join("\n");
      box.innerHTML = `
        <div class="muted" style="font-size:11.5px;margin-bottom:8px">
          当前版本 <b>${esc(data.label || data.version)}</b> · 展示 ${list.length} 条${data.query ? `（关键词「${esc(data.query)}」）` : "（按最新编号倒序）"}
        </div>
        <div style="display:flex;flex-direction:column;gap:7px">
          ${list.map((it) => _renderCfgItemCard(cat, it, "")).join("")}
        </div>`;
      return;
    }

    // Diff mode
    const diff = radarState.cfgDiffData;
    if (!diff) {
      box.innerHTML = `<div class="muted" style="padding:18px">请选择两个版本并点击「🔍 对比配置」。</div>`;
      return;
    }
    const sec = diff[cat] || { added: [], changed: [], removed: [] };
    const added = sec.added || [];
    const changed = sec.changed || [];
    let html = `<div class="muted" style="font-size:12px;margin-bottom:10px">
      对比 <b>${esc(diff.old_label)}</b> → <b>${esc(diff.new_label)}</b> · 新增 <b style="color:#34d399">${added.length}</b> 条 · 改动 <b style="color:#fbbf24">${changed.length}</b> 条
    </div>`;
    if (!added.length && !changed.length) {
      html += `<div class="muted" style="padding:22px;text-align:center">该表在两版之间无新增或改动。</div>`;
      box.innerHTML = html;
      return;
    }
    html += `<div style="display:flex;flex-direction:column;gap:7px">`;
    for (const it of added) {
      html += _renderCfgItemCard(cat, it, `<span class="cfg-new-tag">新</span>`);
    }
    for (const ch of changed) {
      const diffNotes = Object.entries(ch.diffs || {})
        .slice(0, 4)
        .map(([k, v]) => `<div style="font-size:11px;color:#fbbf24;margin-top:3px">↳ <b>${esc(k)}</b>：<span style="text-decoration:line-through;opacity:0.65">${esc(String(v.old ?? "").slice(0, 80))}</span> → <span>${esc(String(v.new ?? "").slice(0, 120))}</span></div>`)
        .join("");
      html += `<div>${_renderCfgItemCard(cat, ch.new, `<span class="cfg-chg-tag">改</span>`)}${diffNotes}</div>`;
    }
    html += `</div>`;
    box.innerHTML = html;
  }

  function radarExportLongPng() {
    // Pure Canvas crisp shareable report card image of current config items
    const cat = radarState.cfgCat;
    let title = "赛尔号配置表深度解包速报";
    let items = [];
    if (radarState.cfgMode === "diff" && radarState.cfgDiffData) {
      const d = radarState.cfgDiffData;
      title = `配置表 Diff · ${d.old_label} → ${d.new_label}`;
      const sec = d[cat] || {};
      items = [
        ...(sec.added || []).map((x) => ({ tag: "新", item: x })),
        ...(sec.changed || []).map((x) => ({ tag: "改", item: x.new })),
      ].slice(0, 24);
    } else if (radarState.cfgLatestData) {
      const d = radarState.cfgLatestData;
      title = `配置表速览 · ${d.label || d.version}`;
      items = (d[cat] || []).slice(0, 24).map((x) => ({ tag: "最新", item: x }));
    }
    if (!items.length) {
      toast("当前标签暂无可导出的配置条目", "warn");
      return;
    }
    const W = 980;
    const pad = 28;
    const cv = document.createElement("canvas");
    const ctx = cv.getContext("2d");
    ctx.font = "14px 'Microsoft YaHei', sans-serif";

    const wrapLines = (txt, maxW) => {
      const lines = [];
      for (const para of String(txt || "").split("\n")) {
        let cur = "";
        for (const ch of para) {
          if (ctx.measureText(cur + ch).width > maxW) {
            lines.push(cur);
            cur = ch;
          } else cur += ch;
        }
        if (cur) lines.push(cur);
      }
      return lines.length ? lines : ["(无内容)"];
    };

    const blocks = items.map(({ tag, item }) => {
      let head = `#${item.id} ${item.name || item.pet_name || item.tag || ""}`.trim();
      let body = item.effects_plain || item.desc || item.des || item.plain || item.effect || "";
      if (cat === "monsters") {
        head = `#${item.id} ${item.name}（${item.type_name} · 总和 ${item.total}）`;
        body = `体力 ${item.hp} / 攻击 ${item.atk} / 防御 ${item.def} / 特攻 ${item.spatk} / 特防 ${item.spdef} / 速度 ${item.spd}`;
      } else if (cat === "moves") {
        head = `#${item.id} ${item.name}（${item.type_name}·${item.cat_label} 威力${item.power} PP${item.max_pp}${item.prio ? ` 先制${item.prio > 0 ? "+" + item.prio : item.prio}` : ""}）`;
      }
      const lines = wrapLines(body, W - pad * 2 - 32).slice(0, 6);
      const h = 34 + lines.length * 22 + 12;
      return { tag, head, lines, h };
    });

    const H = 86 + blocks.reduce((a, b) => a + b.h + 10, 0) + 42;
    cv.width = W;
    cv.height = H;
    ctx.fillStyle = "#f8fafc";
    ctx.fillRect(0, 0, W, H);
    // Header
    ctx.fillStyle = "#0f172a";
    ctx.font = "bold 20px 'Microsoft YaHei', sans-serif";
    ctx.fillText(title, pad, 42);
    ctx.fillStyle = "#64748b";
    ctx.font = "12px 'Microsoft YaHei', sans-serif";
    ctx.fillText("Generated by SeerSkin Studio · Minakami佑栖 & 哈基米 (Gemini) · 100% 本地只读解包", pad, 64);

    let y = 84;
    for (const blk of blocks) {
      ctx.fillStyle = "#ffffff";
      ctx.strokeStyle = "#e2e8f0";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.roundRect(pad, y, W - pad * 2, blk.h, 10);
      ctx.fill();
      ctx.stroke();

      ctx.fillStyle = blk.tag === "改" ? "#fef3c7" : "#d1fae5";
      ctx.beginPath();
      ctx.roundRect(pad + 12, y + 10, 38, 20, 5);
      ctx.fill();
      ctx.fillStyle = blk.tag === "改" ? "#b45309" : "#047857";
      ctx.font = "bold 11px 'Microsoft YaHei', sans-serif";
      ctx.fillText(blk.tag, pad + 18, y + 24);

      ctx.fillStyle = "#0f172a";
      ctx.font = "bold 14px 'Microsoft YaHei', sans-serif";
      ctx.fillText(blk.head.slice(0, 68), pad + 58, y + 25);

      ctx.fillStyle = "#334155";
      ctx.font = "13.5px 'Microsoft YaHei', sans-serif";
      blk.lines.forEach((ln, li) => {
        ctx.fillText(ln, pad + 16, y + 48 + li * 22);
      });
      y += blk.h + 10;
    }

    const a = document.createElement("a");
    a.href = cv.toDataURL("image/png");
    a.download = `seerskin_config_${cat}_${Date.now()}.png`;
    a.click();
    toast(`已导出配置表高清速报长图（共 ${blocks.length} 条）！`, "ok");
  }

  async function radarLoadSnapshots() {
    try {
      const data = await api("radar_snapshots", {});
      radarState.snapshots = data.packages || {};
      radarOnPkgChange(true);
    } catch (e) {
      const box = document.getElementById("radar-diff-result");
      if (box) box.innerHTML = `<div class="muted" style="color:var(--danger)">加载快照失败：${esc(e.message)}</div>`;
    }
  }

  function radarOnPkgChange(autoRun) {
    const pkg = document.getElementById("radar-pkg-sel")?.value || "DefaultPackage";
    const selOld = document.getElementById("radar-old-ver");
    const selNew = document.getElementById("radar-new-ver");
    const vers = (radarState.snapshots && radarState.snapshots[pkg]) || [];
    if (!selOld || !selNew) return;
    if (!vers.length) {
      selOld.innerHTML = `<option value="">暂无快照</option>`;
      selNew.innerHTML = `<option value="">暂无快照</option>`;
      return;
    }
    const opts = vers.map((v) => `<option value="${esc(v.version)}">${esc(v.label)} (${esc(v.source)})</option>`).join("");
    selNew.innerHTML = opts;
    selOld.innerHTML = opts;
    selNew.value = vers[0].version;
    selOld.value = vers.length >= 2 ? vers[1].version : vers[0].version;
    if (autoRun && vers.length >= 2) {
      radarRunDiff();
    } else if (vers.length < 2) {
      const box = document.getElementById("radar-diff-result");
      if (box) {
        box.innerHTML = `
        <div class="card" style="background:var(--bg);padding:16px">
          <div style="font-size:13.5px;font-weight:700;margin-bottom:6px">📸 已自动记录当前版本基线快照（${esc(vers[0].label)}）</div>
          <div class="muted" style="font-size:12.5px;line-height:1.6">
            当前 <code>${esc(pkg)}</code> 本地只有这 1 个版本快照。等下一次赛尔号每周更新完再打开本页，就会自动抓出两次周更之间的全部新增精灵、活动 UI、剧情 CG、印记和 BGM！<br/>
            你现在可以先点上方 <b>「🆕 当期最新编号速览」</b>，立刻查看当前客户端最新一批精灵、皮肤、刻印和名片～
          </div>
        </div>`;
      }
    }
  }

  async function radarCaptureNow(btn) {
    try {
      await withBusy(btn, "正在拍摄当前官方清单基线快照...", async () => {
        const r = await api("radar_capture", {});
        radarState.snapshots = r.packages || {};
        toast("已保存当前官方清单基线快照！", "ok");
        radarOnPkgChange(false);
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function radarRunDiff(btn) {
    const pkg = document.getElementById("radar-pkg-sel")?.value || "DefaultPackage";
    const oldVer = document.getElementById("radar-old-ver")?.value || "";
    const newVer = document.getElementById("radar-new-ver")?.value || "";
    const box = document.getElementById("radar-diff-result");
    if (!oldVer || !newVer) return;
    if (oldVer === newVer) {
      toast("请选择两个不同的版本进行对比", "warn");
      return;
    }
    if (box) box.innerHTML = `<div class="muted" style="padding:20px"><span class="btn-spin"></span> 正在对比两版官方清单...</div>`;
    try {
      const diff = await api("radar_diff", { pkg, old_ver: oldVer, new_ver: newVer });
      radarState.lastMarkdown = diff.markdown || "";
      const s = diff.summary || {};

      let html = `
      <div class="row" style="gap:10px;flex-wrap:wrap;margin-bottom:14px">
        <div class="card" style="flex:1;min-width:130px;margin:0;padding:12px;background:var(--bg);text-align:center">
          <div style="font-size:22px;font-weight:800;color:var(--teal)">+${s.added_bundles || 0}</div>
          <div style="font-size:11.5px;color:var(--text-sec)">新增资源包</div>
        </div>
        <div class="card" style="flex:1;min-width:130px;margin:0;padding:12px;background:var(--bg);text-align:center">
          <div style="font-size:22px;font-weight:800;color:var(--accent)">~${s.changed_bundles || 0}</div>
          <div style="font-size:11.5px;color:var(--text-sec)">更新变动包</div>
        </div>
        <div class="card" style="flex:1;min-width:130px;margin:0;padding:12px;background:var(--bg);text-align:center">
          <div style="font-size:22px;font-weight:800;color:#f59e0b">+${s.added_assets || 0}</div>
          <div style="font-size:11.5px;color:var(--text-sec)">新增文件数</div>
        </div>
        <div class="card" style="flex:1;min-width:130px;margin:0;padding:12px;background:var(--bg);text-align:center">
          <div style="font-size:22px;font-weight:800;color:var(--text-muted)">-${s.removed_bundles || 0}</div>
          <div style="font-size:11.5px;color:var(--text-sec)">移除资源包</div>
        </div>
      </div>`;

      if (diff.new_pets && diff.new_pets.length) {
        html += `<div class="card" style="background:var(--bg);margin-bottom:12px">
          <div style="font-size:13.5px;font-weight:700;margin-bottom:10px">🧬 本期新增精灵 / 皮肤模型 (${diff.new_pets.length})</div>
          <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:8px">
            ${diff.new_pets
              .map(
                (p) => `
              <div class="row" style="gap:9px;padding:8px 10px;border-radius:10px;background:var(--bg-card);border:1px solid var(--border)">
                <img src="/api/avatar/${p.pid}" style="width:44px;height:44px;border-radius:8px;object-fit:cover;background:var(--bg)" onerror="this.style.display='none'" />
                <div style="flex:1;min-width:0">
                  <div style="font-size:13px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(p.name)}</div>
                  <div style="font-size:11px;color:var(--text-muted)">#${p.pid} · ${(p.size_bytes / 1024).toFixed(0)} KB</div>
                </div>
                <button class="btn btn-sm btn-teal" onclick="if(window.jumpToAnimPreview){jumpToAnimPreview('${p.pid}');}" title="查看动画预览">🎬</button>
              </div>`
              )
              .join("")}
          </div>
        </div>`;
      }

      if (diff.categories && diff.categories.length) {
        html += diff.categories
          .map(
            (c, idx) => `
          <details ${idx < 3 ? "open" : ""} style="border:1px solid var(--border);border-radius:10px;padding:10px 12px;background:var(--bg);margin-bottom:10px">
            <summary style="cursor:pointer;font-size:13px;font-weight:700;color:var(--text)">${esc(c.label)} <span class="tag tag-teal" style="margin-left:6px">${c.items.length} 项</span></summary>
            <div style="margin-top:10px;display:flex;flex-direction:column;gap:5px;max-height:320px;overflow-y:auto">
              ${c.items
                .slice(0, 120)
                .map(
                  (it) => `
                <div class="row" style="justify-content:space-between;padding:5px 8px;border-radius:7px;background:var(--bg-card);border:1px solid var(--border);gap:8px">
                  <div style="min-width:0;flex:1">
                    <span style="font-size:12px;font-weight:600">${esc(it.name)}</span>
                    ${it.extra ? `<span class="tag" style="margin-left:5px;font-size:10.5px">${esc(it.extra)}</span>` : ""}
                    <div style="font-size:10.5px;color:var(--text-muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis" title="${esc(it.path)}">${esc(it.path)}</div>
                  </div>
                  ${
                    it.can_preview
                      ? `<button class="btn btn-sm btn-primary" onclick="profileRadarStudio.openLightbox('/api/radar/asset_preview?path=${encodeURIComponent(it.path)}','${esc(it.name)}')">👁️ 预览</button>`
                      : ""
                  }
                </div>`
                )
                .join("")}
              ${c.items.length > 120 ? `<div class="muted" style="font-size:11.5px;text-align:center">仅展示前 120 条（共 ${c.items.length} 条）</div>` : ""}
            </div>
          </details>`
          )
          .join("");
      } else {
        html += `<div class="muted" style="padding:18px;text-align:center">这两版之间暂无新增文件差异。</div>`;
      }

      if (box) box.innerHTML = html;
    } catch (e) {
      if (box) box.innerHTML = `<div class="muted" style="padding:18px;color:var(--danger)">对比失败：${esc(e.message)}</div>`;
    }
  }

  function radarCopyMarkdown() {
    if (!radarState.lastMarkdown) {
      toast("请先执行一次版本对比", "warn");
      return;
    }
    navigator.clipboard
      ?.writeText(radarState.lastMarkdown)
      .then(() => toast("已复制 Markdown 周更透视速报，可以直接发群啦！", "ok"))
      .catch(() => toast("复制失败，请手动复制", "warn"));
  }

  async function radarLoadLatest() {
    const box = document.getElementById("radar-latest-box");
    if (!box) return;
    box.innerHTML = `<div class="muted" style="padding:20px"><span class="btn-spin"></span> 正在扫描当前客户端最新编号资源...</div>`;
    try {
      const data = await api("radar_latest", {});
      const renderPetChips = (arr, title) => `
        <div class="card" style="background:var(--bg);margin-bottom:12px">
          <div style="font-size:13.5px;font-weight:700;margin-bottom:10px">${title}</div>
          <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:8px">
            ${(arr || [])
              .map(
                (p) => `
              <div class="row" style="gap:8px;padding:7px 9px;border-radius:9px;background:var(--bg-card);border:1px solid var(--border)">
                <img src="/api/avatar/${p.pid}" style="width:40px;height:40px;border-radius:8px;object-fit:cover;background:var(--bg)" onerror="this.style.display='none'" />
                <div style="flex:1;min-width:0">
                  <div style="font-size:12.5px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(p.name)}</div>
                  <div style="font-size:11px;color:var(--text-muted)">#${p.pid}</div>
                </div>
                <button class="btn btn-sm" onclick="if(window.jumpToAnimPreview){jumpToAnimPreview('${p.pid}');}" title="试看动画">🎬</button>
              </div>`
              )
              .join("")}
          </div>
        </div>`;

      const ncHtml = `
        <div class="card" style="background:var(--bg);margin-bottom:12px">
          <div style="font-size:13.5px;font-weight:700;margin-bottom:10px">🃏 最新个人名片 (Top 12)</div>
          <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:8px">
            ${(data.latest_namecards || [])
              .map(
                (nc) => `
              <div style="border-radius:9px;overflow:hidden;border:1px solid var(--border);background:var(--bg-card);cursor:pointer" onclick="profileRadarStudio.openLightbox('${nc.preview_url}?full=1','${esc(nc.name)} (#${nc.id})')">
                <img src="${nc.preview_url}" style="width:100%;aspect-ratio:1488/808;object-fit:cover;display:block" loading="lazy" />
                <div style="padding:6px 8px;font-size:12px;font-weight:700">${esc(nc.name)} <span style="color:var(--text-muted);font-weight:400">#${nc.id}</span></div>
              </div>`
              )
              .join("")}
          </div>
        </div>`;

      const mmHtml = `
        <div class="card" style="background:var(--bg);margin-bottom:0">
          <div style="font-size:13.5px;font-weight:700;margin-bottom:10px">🔮 最新编号刻印 (Top 18)</div>
          <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:8px">
            ${(data.latest_mintmarks || [])
              .map(
                (m) => `
              <div class="row" style="gap:8px;padding:7px 9px;border-radius:9px;background:var(--bg-card);border:1px solid var(--border)">
                <img src="/api/mm/icon/${m.id}" style="width:40px;height:40px;border-radius:8px;object-fit:contain;background:rgba(15,23,42,0.5)" loading="lazy" />
                <div style="flex:1;min-width:0">
                  <div style="font-size:12.5px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(m.name)}</div>
                  <div style="font-size:11px;color:var(--text-muted)">#${m.id} · ${esc(m.rarity_short || "")}</div>
                </div>
              </div>`
              )
              .join("")}
          </div>
        </div>`;

      box.innerHTML =
        renderPetChips(data.latest_pets, "🧬 最新编号精灵 (Top 20)") +
        renderPetChips(data.latest_skins, "✨ 最新编号皮肤 (Top 20)") +
        ncHtml +
        mmHtml;
    } catch (e) {
      box.innerHTML = `<div class="muted" style="padding:18px;color:var(--danger)">加载失败：${esc(e.message)}</div>`;
    }
  }

  // ---- Simple Image Lightbox ----
  function openLightbox(url, title) {
    const modal = document.getElementById("pa-lightbox-modal");
    const img = document.getElementById("pa-lightbox-img");
    const ttl = document.getElementById("pa-lightbox-title");
    const st = document.getElementById("pa-lightbox-status");
    if (!modal || !img) return;
    if (ttl) ttl.textContent = title || "原图预览";
    if (st) { st.textContent = "加载原图中..."; st.style.display = "block"; }
    img.style.display = "none";
    img.onload = () => {
      if (st) st.style.display = "none";
      img.style.display = "block";
    };
    img.onerror = () => {
      if (st) { st.textContent = "⚠️ 该资源尚未缓存到本地游戏目录，或不是标准单图格式（可先在游戏内浏览对应活动后再试）"; st.style.display = "block"; }
      img.style.display = "none";
    };
    img.src = url;
    modal.classList.add("open");
  }

  function closeLightbox() {
    const modal = document.getElementById("pa-lightbox-modal");
    if (modal) modal.classList.remove("open");
  }

  function paJumpToPetArt(pid) {
    const cleanPid = String(pid || "").replace(/\D+/g, "");
    paState.sub = "pet_art";
    document.querySelectorAll(".pa-subtab").forEach((b) => b.classList.toggle("active", b.dataset.sub === "pet_art"));
    document.querySelectorAll(".pa-subpanel").forEach((p) => {
      p.style.display = p.id === "pa-sub-pet_art" ? "block" : "none";
    });
    const inp = document.getElementById("pa-art-search");
    if (inp) inp.value = cleanPid;
    paState.artQuery = cleanPid;
    paState.artFilter = cleanPid ? "all" : "half";
    document.querySelectorAll(".pa-art-chip").forEach((b) => b.classList.toggle("active", b.dataset.f === paState.artFilter));
    paLoadPetArt(true);
    if (cleanPid) {
      toast(`已定位精灵 #${cleanPid}，点击「换图」即可替换结算优先展示的半身插画！`, "ok");
    }
  }

  function jumpBackToBattleResult() {
    if (typeof window.switchPage === "function") {
      window.switchPage("battleui");
    }
    if (window.extStudios && typeof window.extStudios.battleSetSub === "function") {
      window.extStudios.battleSetSub("result_layout");
    }
  }

  window.profileRadarStudio = {
    onProfileArtPageOpen: () => paSetSub(paState.sub),
    onRadarPageOpen: () => radarSetSub(radarState.sub),
    paSetSub,
    paJumpToPetArt,
    jumpBackToBattleResult,
    paOnSearch,
    paLoadNamecards,
    paReplaceNamecard,
    paSwapNamecard,
    paRestoreNamecard,
    paExportNamecard,
    paLoadAvatars,
    paReplaceAvatar,
    paSwapAvatar,
    paRestoreAvatar,
    paExportAvatar,
    paSetArtFilter,
    paArtPage,
    paLoadPetArt,
    paReplacePetArt,
    paSwapPetArtPair,
    paRestorePetArt,
    paExportPetArt,
    paRestoreEntry,
    paSetDynFilter,
    paLoadDynamicSpines,
    paExportDynamicTex,
    paReplaceDynamicTex,
    paRestoreDynamicTex,
    openDynBindModal,
    closeDynBindModal,
    confirmDynBind,
    paSetEmojiFilter,
    paLoadEmojis,
    paReplaceEmoji,
    paSwapEmoji,
    paRestoreEmoji,
    paExportEmoji,
    paExportAllEmojis,
    openDynamicSpinePreview,
    closeDynamicSpinePreview,
    setDynamicSpineBg,
    setDynamicSpineAnim,
    toggleDynamicSpineClip,
    resetDynamicSpineView,
    exportDynamicSpineGif,
    exportDynamicSpinePng,
    radarSetSub,
    radarInitConfigTab,
    radarSetCfgMode,
    radarSetCfgCat,
    radarOnCfgSearch,
    radarLoadConfigLatest,
    radarRunConfigDiff,
    radarExportLongPng,
    radarLoadSnapshots,
    radarOnPkgChange,
    radarCaptureNow,
    radarRunDiff,
    radarCopyMarkdown,
    radarLoadLatest,
    openLightbox,
    closeLightbox,
  };
})();
