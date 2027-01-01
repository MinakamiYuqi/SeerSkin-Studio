/* SeerSkin Studio — Extended Studios:
 * 1. Mintmark Studio (Icons, Quality/Rarity Tiers Modal + Same-Name Sync, Quality Frames)
 * 2. Media & Lobby Studio (Startup/Login Video, Loading Art, 970+ BGM Replacement, Lobby/Login UI)
 * 3. Battle UI Theme Studio (battle_bg, VS Loading, 302 Battle UI Sprites)
 */
(function () {
  "use strict";

  const esc = (s) =>
    String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");

  let _verBump = Date.now();
  const bumpVer = () => {
    _verBump = Date.now();
  };

  // Unified busy spinner helper (shows spinner on clicked button + page busy banner, prevents double-click)
  async function withBusy(btn, busyMsg, fn) {
    const banner = document.getElementById("ext-busy-toast");
    const bannerTxt = document.getElementById("ext-busy-toast-txt");
    let origHtml = "";
    let origDis = false;
    if (btn && btn.tagName === "BUTTON") {
      origHtml = btn.innerHTML;
      origDis = !!btn.disabled;
      btn.disabled = true;
      btn.innerHTML = `<span class="btn-spin"></span> 处理中...`;
    }
    if (banner && bannerTxt) {
      bannerTxt.textContent = busyMsg || "正在写入游戏资源包，请稍候...";
      banner.style.display = "flex";
    }
    try {
      return await fn();
    } finally {
      if (btn && btn.tagName === "BUTTON") {
        btn.disabled = origDis;
        btn.innerHTML = origHtml;
      }
      if (banner) banner.style.display = "none";
    }
  }

  async function pickLocalFile(kind) {
    if (window.StudioUpload) {
      const r = await window.StudioUpload.pickFile({
        kind,
        useSkillFxPicker: kind === "audio",
      });
      return r && r.path ? r.path : "";
    }
    if (kind === "audio") {
      const r = await api("skill_fx_pick_file", { kind: "audio" });
      return r && !r.cancelled && r.path ? r.path : "";
    }
    const r = await api("browse_file", { kind });
    return r && !r.cancelled && r.path ? r.path : "";
  }

  // =========================================================================
  // 1. MINTMARK STUDIO
  // =========================================================================
  const RARITY_OPTIONS = [
    { val: 5, label: "金色（传说最高档）", short: "金·传说", color: "#f59e0b", sprite: "rarity_item_5" },
    { val: 4, label: "紫色（史诗次高档）", short: "紫·史诗", color: "#a855f7", sprite: "rarity_item_4" },
    { val: 3, label: "蓝色（稀有档）", short: "蓝·稀有", color: "#3b82f6", sprite: "rarity_item_3" },
    { val: 2, label: "绿色（精良档）", short: "绿·精良", color: "#10b981", sprite: "rarity_item_2" },
    { val: 1, label: "灰白（普通基础档）", short: "灰·普通", color: "#94a3b8", sprite: "rarity_item_1" },
    { val: 6, label: "绯红（隐藏神框）", short: "红·隐藏", color: "#ef4444", sprite: "rarity_item_6" },
  ];

  const mmState = {
    sub: "catalog",
    rarity: "",
    typeCode: "",
    onlyMod: false,
    offset: 0,
    limit: 60,
    selectedIds: new Set(),
    lastData: null,
    itemsById: {},
    searchTimer: null,
    modalMarkId: 0,
    modalSiblings: [],
  };

  function mmSetSub(sub) {
    mmState.sub = sub;
    document.querySelectorAll(".mm-subtab").forEach((b) => b.classList.toggle("active", b.dataset.sub === sub));
    document.querySelectorAll(".mm-subpanel").forEach((p) => p.classList.toggle("active", p.id === "mm-sub-" + sub));
    if (!mmState.lastData) mmLoadCatalog(true);
    else if (sub === "frames") mmRenderFrames(mmState.lastData.frames || []);
  }

  function mmOnSearchInput() {
    clearTimeout(mmState.searchTimer);
    mmState.searchTimer = setTimeout(() => {
      mmState.offset = 0;
      mmLoadCatalog(false);
    }, 220);
  }

  function mmSetRarityFilter(val) {
    mmState.rarity = val;
    mmState.offset = 0;
    document.querySelectorAll(".mm-rar-chip").forEach((b) => b.classList.toggle("active", b.dataset.rar === String(val)));
    mmLoadCatalog(false);
  }

  function mmToggleOnlyMod(chk) {
    mmState.onlyMod = !!chk;
    mmState.offset = 0;
    mmLoadCatalog(false);
  }

  function mmSetTypeFilter(val) {
    mmState.typeCode = val;
    mmState.offset = 0;
    mmLoadCatalog(false);
  }

  async function mmLoadCatalog(keepScroll) {
    const grid = document.getElementById("mm-grid");
    const qEl = document.getElementById("mm-search");
    if (!grid) return;
    if (!keepScroll) {
      grid.innerHTML = `<div class="muted row" style="padding:20px;gap:8px"><span class="btn-spin"></span> 正在读取本地 3,848 枚刻印图鉴...</div>`;
    }
    try {
      const data = await api("mm_list", {
        query: qEl ? qEl.value.trim() : "",
        rarity: mmState.rarity === "" ? null : Number(mmState.rarity),
        type_code: mmState.typeCode === "" ? null : Number(mmState.typeCode),
        only_modified: mmState.onlyMod,
        limit: mmState.limit,
        offset: mmState.offset,
      });
      mmState.lastData = data;
      mmState.itemsById = {};
      (data.items || []).forEach((it) => {
        mmState.itemsById[it.id] = it;
      });
      const statEl = document.getElementById("mm-stats");
      if (statEl) {
        statEl.textContent = `总计 ${data.total_catalog} 枚 · 当前匹配 ${data.matched} 枚（已改 ${(data.entries || []).length} 项）`;
      }
      const rCounts = data.rarity_counts || {};
      document.querySelectorAll(".mm-rar-chip").forEach((b) => {
        const base = b.dataset.label || b.textContent.replace(/\s*\(\d+\)$/, "");
        const rar = b.dataset.rar;
        const cnt = rar === "" ? Number(data.total_catalog || 0) : Number(rCounts[rar] || 0);
        b.textContent = `${base} (${cnt})`;
      });
      mmRenderGrid(data);
      mmRenderFrames(data.frames || []);
      mmUpdateBatchBar();
    } catch (e) {
      grid.innerHTML = `<div class="muted" style="padding:18px;color:var(--danger)">加载失败：${esc(e.message)}</div>`;
    }
  }

  function mmRenderGrid(data) {
    const grid = document.getElementById("mm-grid");
    const pager = document.getElementById("mm-pager");
    if (!grid) return;
    const items = data.items || [];
    if (!items.length) {
      grid.innerHTML = `<div class="muted" style="padding:24px;text-align:center">没有匹配的刻印，试试清空筛选条件~</div>`;
      if (pager) pager.innerHTML = "";
      return;
    }
    grid.innerHTML = items
      .map((it) => {
        const checked = mmState.selectedIds.has(it.id);
        const sibs = it.sibling_ids || [it.id];
        const modBadges = [];
        if (sibs.length > 1) {
          modBadges.push(
            `<span class="tag" style="font-size:10px;padding:1px 5px;background:rgba(59,130,246,0.14);color:#60a5fa" title="游戏存在多个同名同款序号：${sibs.map((x) => "#" + x).join(", ")}；改品/换图时默认自动同步全改！">同名×${sibs.length}</span>`
          );
        }
        if (it.icon_modified) modBadges.push(`<span class="tag tag-teal" style="font-size:10px;padding:1px 5px">已改图</span>`);
        if (it.rarity_modified) modBadges.push(`<span class="tag" style="font-size:10px;padding:1px 5px;background:rgba(245,158,11,0.18);color:#f59e0b">已改品</span>`);
        const iconUrl = `/api/mm/icon/${it.id}?v=${_verBump}`;
        const frameUrl = `/api/mm/frame/${it.rarity_sprite}?v=${_verBump}`;
        return `
        <div class="card" style="padding:10px;margin:0;border:1px solid ${checked ? "var(--accent)" : "var(--border)"};background:${checked ? "var(--accent-soft)" : "var(--bg)"}">
          <div class="row" style="gap:10px;align-items:flex-start">
            <div style="position:relative;width:64px;height:64px;flex-shrink:0;cursor:pointer" onclick="extStudios.mmToggleSelect(${it.id})" title="点击勾选批量改品质">
              <img src="${frameUrl}" style="position:absolute;inset:0;width:64px;height:64px;border-radius:10px;object-fit:cover" loading="lazy" />
              ${it.has_icon ? `<img src="${iconUrl}" style="position:absolute;inset:5px;width:54px;height:54px;object-fit:contain" loading="lazy" onerror="this.style.display='none'" />` : ""}
              <input type="checkbox" ${checked ? "checked" : ""} style="position:absolute;top:2px;left:2px;pointer-events:none;accent-color:var(--accent)" />
            </div>
            <div style="flex:1;min-width:0">
              <div class="row" style="gap:5px;flex-wrap:wrap;align-items:center">
                <b style="font-size:13px;color:var(--text);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:165px" title="${esc(it.name)}">${esc(it.name)}</b>
                <span style="font-size:11px;color:var(--text-muted)">#${it.id}</span>
              </div>
              <div class="row" style="gap:4px;margin-top:3px;flex-wrap:wrap">
                <span class="tag" style="font-size:10.5px;padding:1px 6px;background:${it.rarity_color}22;color:${it.rarity_color};border:1px solid ${it.rarity_color}55">${esc(it.rarity_label)}</span>
                <span class="tag" style="font-size:10.5px;padding:1px 6px">${esc(it.type_label)}</span>
                ${modBadges.join("")}
              </div>
              <div style="font-size:11px;color:var(--text-sec);margin-top:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis" title="${esc(it.effect)}">${esc(it.effect || "无属性描述")}</div>
            </div>
          </div>
          <div class="row" style="gap:5px;margin-top:8px;flex-wrap:wrap">
            <button class="btn btn-sm btn-primary" style="flex:1;justify-content:center" onclick="extStudios.mmReplaceIconFile(${it.id}, this)">🖼️ 换图</button>
            <button class="btn btn-sm" onclick="extStudios.mmSwapIconPrompt(${it.id}, '${esc(it.name)}', this)" title="换成另一枚官方刻印图标">🔁 互换</button>
            <button class="btn btn-sm" onclick="extStudios.mmOpenRarityModal(${it.id})" title="打开品质选择弹窗修改该刻印底色">✨ 改品</button>
            <button class="btn btn-sm" onclick="extStudios.mmExportIcon(${it.id}, this)" title="导出原图PNG">⬇️</button>
            ${it.icon_modified ? `<button class="btn btn-sm btn-danger" onclick="extStudios.mmRestoreOne('mm_icon_${it.id}', this)" title="还原图标">↩️图</button>` : ""}
            ${it.rarity_modified ? `<button class="btn btn-sm btn-danger" onclick="extStudios.mmRestoreOne('mm_rarity_${it.id}', this)" title="还原品质">↩️品</button>` : ""}
          </div>
        </div>`;
      })
      .join("");

    if (pager) {
      const pageIdx = Math.floor(data.offset / data.limit) + 1;
      const totalPages = Math.max(1, Math.ceil(data.matched / data.limit));
      pager.innerHTML = `
        <button class="btn btn-sm" ${data.offset <= 0 ? "disabled" : ""} onclick="extStudios.mmPage(-1)">◀ 上一页</button>
        <span style="font-size:12px;color:var(--text-sec)">第 ${pageIdx} / ${totalPages} 页（共 ${data.matched} 枚）</span>
        <button class="btn btn-sm" ${data.offset + data.limit >= data.matched ? "disabled" : ""} onclick="extStudios.mmPage(1)">下一页 ▶</button>
      `;
    }
  }

  function mmPage(delta) {
    mmState.offset = Math.max(0, mmState.offset + delta * mmState.limit);
    mmLoadCatalog(false);
  }

  function mmToggleSelect(id) {
    if (mmState.selectedIds.has(id)) mmState.selectedIds.delete(id);
    else mmState.selectedIds.add(id);
    if (mmState.lastData) mmRenderGrid(mmState.lastData);
    mmUpdateBatchBar();
  }

  function mmSelectVisible() {
    const items = (mmState.lastData && mmState.lastData.items) || [];
    items.forEach((it) => mmState.selectedIds.add(it.id));
    if (mmState.lastData) mmRenderGrid(mmState.lastData);
    mmUpdateBatchBar();
  }

  function mmClearSelect() {
    mmState.selectedIds.clear();
    if (mmState.lastData) mmRenderGrid(mmState.lastData);
    mmUpdateBatchBar();
  }

  function mmUpdateBatchBar() {
    const bar = document.getElementById("mm-batch-bar");
    const cnt = document.getElementById("mm-batch-cnt");
    if (!bar || !cnt) return;
    cnt.textContent = String(mmState.selectedIds.size);
    bar.style.display = mmState.selectedIds.size > 0 ? "flex" : "none";
  }

  // --- Quality Picker Modal (replaces counter-intuitive direct-click rarity change!) ---
  function mmOpenRarityModal(markId) {
    const it = mmState.itemsById[markId];
    if (!it) return;
    mmState.modalMarkId = markId;
    mmState.modalSiblings = it.sibling_ids || [markId];

    const modal = document.getElementById("mm-rarity-modal");
    const hdr = document.getElementById("mm-rar-modal-header");
    const sibWrap = document.getElementById("mm-rar-modal-sib-wrap");
    const sibTxt = document.getElementById("mm-rar-modal-sib-txt");
    const sibChk = document.getElementById("mm-rar-modal-sync-sibs");
    const grid = document.getElementById("mm-rar-modal-options");
    if (!modal || !grid) return;

    if (hdr) {
      hdr.innerHTML = `
        <div class="row" style="gap:10px;align-items:center">
          <div style="position:relative;width:54px;height:54px;flex-shrink:0">
            <img src="/api/mm/frame/${it.rarity_sprite}?v=${_verBump}" style="position:absolute;inset:0;width:54px;height:54px;border-radius:9px" />
            <img src="/api/mm/icon/${it.id}?v=${_verBump}" style="position:absolute;inset:4px;width:46px;height:46px;object-fit:contain" />
          </div>
          <div>
            <div style="font-weight:700;font-size:14px">${esc(it.name)} <span style="font-size:12px;color:var(--text-muted)">#${it.id}</span></div>
            <div style="font-size:12px;color:var(--text-sec);margin-top:2px">当前品质：<b style="color:${it.rarity_color}">${esc(it.rarity_label)}</b>（官方原档：${it.orig_rarity}）</div>
          </div>
        </div>`;
    }
    if (sibWrap && sibTxt && sibChk) {
      if (mmState.modalSiblings.length > 1) {
        sibWrap.style.display = "block";
        sibChk.checked = true;
        sibTxt.textContent = `同时修改全部 ${mmState.modalSiblings.length} 个同名同款序号（${mmState.modalSiblings.map((x) => "#" + x).join("、")}），避免游戏里改到未装备的副本！`;
      } else {
        sibWrap.style.display = "none";
        sibChk.checked = false;
      }
    }
    grid.innerHTML = RARITY_OPTIONS.map((opt) => {
      const isCur = Number(it.rarity) === opt.val;
      return `
        <button type="button" class="btn" style="display:flex;align-items:center;gap:10px;padding:10px 12px;justify-content:flex-start;border:1.5px solid ${isCur ? opt.color : "var(--border)"};background:${isCur ? opt.color + "1c" : "var(--bg)"}"
          onclick="extStudios.mmConfirmRarityFromModal(${opt.val}, this)">
          <div style="position:relative;width:44px;height:44px;flex-shrink:0">
            <img src="/api/mm/frame/${opt.sprite}?v=${_verBump}" style="position:absolute;inset:0;width:44px;height:44px;border-radius:8px" />
            <img src="/api/mm/icon/${it.id}?v=${_verBump}" style="position:absolute;inset:4px;width:36px;height:36px;object-fit:contain" />
          </div>
          <div style="text-align:left">
            <div style="font-weight:700;font-size:13px;color:${opt.color}">${esc(opt.label)}</div>
            <div style="font-size:11px;color:var(--text-sec)">${isCur ? "当前已选" : "点击立刻设为该底色"}</div>
          </div>
        </button>`;
    }).join("");
    modal.classList.add("open");
  }

  function mmCloseRarityModal() {
    const modal = document.getElementById("mm-rarity-modal");
    if (modal) modal.classList.remove("open");
  }

  async function mmConfirmRarityFromModal(tierVal, btn) {
    const sibChk = document.getElementById("mm-rar-modal-sync-sibs");
    const ids = sibChk && sibChk.checked && mmState.modalSiblings.length > 1
      ? mmState.modalSiblings.slice()
      : [mmState.modalMarkId];
    const loadBar = document.getElementById("mm-rar-modal-loading");
    if (loadBar) loadBar.style.display = "flex";
    try {
      await withBusy(btn, `正在写入 ${ids.length} 枚刻印品质...`, async () => {
        const r = await api("mm_set_rarity", { mark_ids: ids, new_rarity: Number(tierVal) });
        if (r.state) renderState(r.state);
        mmCloseRarityModal();
        toast(
          ids.length > 1
            ? `已同步将 ${ids.length} 枚同名刻印（${ids.map((x) => "#" + x).join("、")}）设为「${r.result.rarity_label}」，重启游戏生效！`
            : `刻印 #${ids[0]} 品质已设为「${r.result.rarity_label}」，重启游戏生效！`,
          "ok"
        );
        await mmLoadCatalog(true);
      });
    } catch (e) {
      toast(e.message, "err");
    } finally {
      if (loadBar) loadBar.style.display = "none";
    }
  }

  async function mmApplyBatchRarity(tierVal, btn) {
    const baseIds = Array.from(mmState.selectedIds);
    if (!baseIds.length) return toast("请先点击刻印卡片左侧勾选要改品质的刻印", "err");
    // Auto-include same-name siblings for checked items so duplicate IDs stay in sync
    const fullSet = new Set(baseIds);
    baseIds.forEach((id) => {
      const it = mmState.itemsById[id];
      if (it && Array.isArray(it.sibling_ids)) it.sibling_ids.forEach((s) => fullSet.add(s));
    });
    const ids = Array.from(fullSet);
    try {
      await withBusy(btn, `正在批量写入 ${ids.length} 枚刻印品质...`, async () => {
        const r = await api("mm_set_rarity", { mark_ids: ids, new_rarity: Number(tierVal) });
        if (r.state) renderState(r.state);
        toast(`已将 ${ids.length} 枚刻印（含同名同款）品质设为「${r.result.rarity_label}」，重启游戏生效！`, "ok");
        mmState.selectedIds.clear();
        await mmLoadCatalog(true);
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function mmReplaceIconFile(markId, btn) {
    try {
      const picked = await window.StudioUpload.pickAndEditImage({
        title: `🟣 替换刻印 #${markId} 贴图`,
        refImageUrl: `/api/mm/icon/${encodeURIComponent(markId)}?v=${_verBump}`,
        refLabel: `刻印 #${markId}`,
        defaultFit: "contain",
        defaultGhost: false,
      });
      if (!picked || !picked.path) return;
      const p = picked.path;
      const it = mmState.itemsById[markId];
      const sibs = it && Array.isArray(it.sibling_ids) && it.sibling_ids.length > 1 ? it.sibling_ids : [];
      await withBusy(btn, `正在写入刻印 #${markId} 贴图...`, async () => {
        const r = await api("mm_replace_icon", {
          target_mark_id: markId,
          extra_mark_ids: sibs,
          image_path: p,
        });
        bumpVer();
        if (r.state) renderState(r.state);
        const cnt = (r.result.applied_ids || [markId]).length;
        toast(
          cnt > 1
            ? `已同步替换 ${cnt} 枚同名刻印贴图，重启游戏生效！`
            : `刻印 #${markId} 贴图替换成功，重启游戏生效！`,
          "ok"
        );
        await mmLoadCatalog(true);
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function mmSwapIconPrompt(markId, name, btn) {
    const srcStr = window.prompt(`将「${name} (#${markId})」的图标替换成哪枚官方刻印的图标？\n请输入来源刻印 ID（例如 41534）：`);
    if (!srcStr) return;
    const sid = Number(srcStr.trim());
    if (!sid || sid <= 0) return toast("请输入有效的数字刻印 ID", "err");
    const it = mmState.itemsById[markId];
    const sibs = it && Array.isArray(it.sibling_ids) && it.sibling_ids.length > 1 ? it.sibling_ids : [];
    try {
      await withBusy(btn, `正在互换刻印 #${markId} 贴图...`, async () => {
        const r = await api("mm_replace_icon", {
          target_mark_id: markId,
          extra_mark_ids: sibs,
          source_mark_id: sid,
        });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`已将图标互换为「${r.result.source_desc}」！`, "ok");
        await mmLoadCatalog(true);
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function mmExportIcon(markId, btn) {
    try {
      await withBusy(btn, `正在导出刻印 #${markId} 原图...`, async () => {
        const r = await api("mm_export_icon", { mark_id: markId });
        toast(`已导出刻印原图：${r.path}`, "ok");
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  function mmRenderFrames(frames) {
    const box = document.getElementById("mm-frames-grid");
    if (!box) return;
    box.innerHTML = (frames || [])
      .map((fr) => {
        const imgUrl = `/api/mm/frame/${encodeURIComponent(fr.sprite)}?v=${_verBump}`;
        return `
        <div class="card" style="padding:12px;margin:0;background:var(--bg)">
          <div class="row" style="gap:10px;align-items:center">
            <div style="width:74px;height:74px;border-radius:10px;background:rgba(15,23,42,0.55);display:grid;place-items:center;flex-shrink:0;border:1px solid var(--border)">
              <img src="${imgUrl}" style="max-width:68px;max-height:68px;object-fit:contain" />
            </div>
            <div style="flex:1;min-width:0">
              <div style="font-weight:700;font-size:13px">${esc(fr.label)}</div>
              <div style="font-size:11px;color:var(--text-muted);margin-top:2px"><code>${esc(fr.sprite)}</code> · ${esc(fr.group)}</div>
              ${fr.modified ? `<span class="tag tag-teal" style="margin-top:4px;font-size:10.5px">已自定义替换</span>` : ""}
            </div>
          </div>
          <div class="row" style="gap:6px;margin-top:10px">
            <button class="btn btn-sm btn-primary" style="flex:1;justify-content:center" onclick="extStudios.mmReplaceFrame('${esc(fr.sprite)}', this)">🖼️ 换自定义图</button>
            <button class="btn btn-sm" onclick="extStudios.mmExportFrame('${esc(fr.sprite)}', this)">⬇️ 导出原图</button>
            ${fr.modified ? `<button class="btn btn-sm btn-danger" onclick="extStudios.mmRestoreOne('mm_frame_${esc(fr.sprite)}', this)">↩️ 还原</button>` : ""}
          </div>
        </div>`;
      })
      .join("");
  }

  async function mmReplaceFrame(sprite, btn) {
    try {
      const picked = await window.StudioUpload.pickAndEditImage({
        title: `✨ 替换刻印品质底框 (${sprite})`,
        refImageUrl: `/api/mm/frame/${encodeURIComponent(sprite)}?v=${_verBump}`,
        refLabel: `品质底框 ${sprite}`,
        defaultFit: "contain",
        defaultGhost: true,
      });
      if (!picked || !picked.path) return;
      const p = picked.path;
      await withBusy(btn, `正在回填品质底框 ${sprite}...`, async () => {
        const r = await api("mm_replace_frame", { sprite, image_path: p });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`品质底框「${r.result.frame_label}」替换成功！`, "ok");
        await mmLoadCatalog(true);
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function mmExportFrame(sprite, btn) {
    try {
      await withBusy(btn, `正在导出品质底框 ${sprite}...`, async () => {
        const r = await api("mm_export_frame", { sprite });
        toast(`已导出品质底框：${r.path}`, "ok");
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function mmRestoreOne(entryId, btn) {
    try {
      await withBusy(btn, entryId ? "正在精准还原该项刻印..." : "正在还原全部刻印修改...", async () => {
        const r = await api("mm_restore", { entry_id: entryId || null });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(entryId ? "已精准还原该项刻印修改！" : "已一键还原全部刻印贴图与品质！", "ok");
        if (mmState.lastData) await mmLoadCatalog(true);
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  // =========================================================================
  // 2. MEDIA, STARTUP/LOGIN, BGM & LOBBY UI STUDIO
  // =========================================================================
  const mediaState = {
    sub: "startup",
    bgmOnlyFeat: true,
    bgmOnlyMod: false,
    bgmSceneFilter: "",
    bgmTimer: null,
    lobbyPack: "mainpanel",
    lobbyGroup: "",
    lobbyTimer: null,
  };

  function mediaSetSub(sub) {
    mediaState.sub = sub;
    document.querySelectorAll(".med-subtab").forEach((b) => b.classList.toggle("active", b.dataset.sub === sub));
    document.querySelectorAll(".med-subpanel").forEach((p) => p.classList.toggle("active", p.id === "med-sub-" + sub));
    if (sub === "startup") mediaLoadStartup();
    else if (sub === "lobbybg") mediaLoadLobbyBgs();
    else if (sub === "bgm") mediaLoadBgms();
    else if (sub === "sfx" && window.tier2Studio) window.tier2Studio.loadSfx();
    else if (sub === "lobby") {
      if (window.uiVisualComposer) {
        window.uiVisualComposer.mount(
          "lobby-visual-composer",
          mediaState.lobbyPack === "login" ? "login_screen" : "mainpanel"
        );
      }
      mediaLoadUiPack("lobby", mediaState.lobbyPack);
    }
  }

  async function mediaLoadLobbyBgs() {
    const grid = document.getElementById("med-lobbybg-grid");
    if (!grid) return;
    try {
      const data = await api("media_lobby_bgs_overview", {});
      // Hydrate top Lobby MP4 Video Wallpaper card
      const vw = data.video_wallpaper || {};
      const vTag = document.getElementById("med-lbg-vid-status-tag");
      const vPlay = document.getElementById("med-lbg-vid-player");
      const vEmpty = document.getElementById("med-lbg-vid-empty");
      const vCap = document.getElementById("med-lbg-vid-caption");
      const vRes = document.getElementById("btn-med-lbg-vid-restore");
      const vFit = document.getElementById("med-lbg-vid-fit");
      if (vTag) {
        vTag.className = vw.active ? "tag tag-teal" : "tag";
        vTag.textContent = vw.active ? `🎬 已生效：${vw.source_desc || "MP4"}` : "未启用";
      }
      if (vFit && vw.active && vw.fit_mode) vFit.value = vw.fit_mode;
      if (vRes) vRes.style.display = vw.active ? "" : "none";
      if (vPlay && vEmpty) {
        if (vw.active) {
          vEmpty.style.display = "none";
          vPlay.style.display = "block";
          const nextSrc = `/api/media/lobby_bg_video?v=${_verBump}`;
          if (vPlay.getAttribute("data-src") !== nextSrc) {
            vPlay.setAttribute("data-src", nextSrc);
            vPlay.src = nextSrc;
            vPlay.play().catch(() => {});
          }
        } else {
          vPlay.pause();
          vPlay.removeAttribute("src");
          vPlay.removeAttribute("data-src");
          vPlay.style.display = "none";
          vEmpty.style.display = "block";
        }
      }
      if (vCap) {
        vCap.textContent = vw.active
          ? `当前主页视频壁纸：${vw.source_desc}（${vw.width}×${vw.height} · ${vw.size_mb} MB · 更新于 ${vw.updated_at}）· 重启游戏进大厅即全屏循环播放！`
          : "直接将本地 MP4 注入 MainPanel 原生 VideoPlayer，可与自定义大厅 UI 按钮和平共存，随时一键无损还原。";
      }

      const slots = data.slots || [];
      grid.innerHTML = slots
        .map((sl) => {
          const imgUrl = `/api/media/lobby_bg_preview/${encodeURIComponent(sl.id)}?v=${_verBump}`;
          const others = slots.filter((o) => o.id !== sl.id);
          const swapOpts = others.map((o) => `<option value="${esc(o.id)}">换成「${esc(o.name)}」</option>`).join("");
          return `
          <div class="card" style="padding:12px;margin:0;background:var(--bg)">
            <div style="aspect-ratio:16/9;border-radius:9px;background:#0b1020;overflow:hidden;border:1px solid var(--border);margin-bottom:9px;display:grid;place-items:center">
              <img src="${imgUrl}" style="width:100%;height:100%;object-fit:cover" />
            </div>
            <div class="row" style="justify-content:space-between;align-items:center;gap:6px;margin-bottom:4px">
              <b style="font-size:13.5px">${esc(sl.name)}</b>
              ${sl.modified ? `<span class="tag tag-teal" style="font-size:10.5px">已改：${esc(sl.source_desc)}</span>` : `<span class="tag" style="font-size:10.5px">${esc(sl.prefix)} 官方动态</span>`}
            </div>
            <div style="font-size:11.5px;color:var(--text-sec);margin-bottom:8px">${esc(sl.desc)}</div>

            <div style="padding:7px 9px;border-radius:8px;background:var(--bg-card);border:1px solid var(--border);margin-bottom:9px">
              <div class="row" style="justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap">
                <span style="font-size:11.5px;font-weight:600">🎵 ${esc(sl.bgm_title)} ${sl.bgm_modified ? `<span class="tag tag-teal" style="font-size:10px">已换曲</span>` : ""}</span>
                <div class="row" style="gap:4px">
                  <button class="btn btn-sm btn-teal" style="padding:2px 7px" onclick="extStudios.mediaPlayLobbyBgBgm('${esc(sl.bgm_bundle)}','${esc(sl.bgm_title)}')">▶️ 试听</button>
                  <button class="btn btn-sm btn-primary" style="padding:2px 7px" onclick="extStudios.mediaReplaceBgm('${esc(sl.bgm_bundle)}','${esc(sl.bgm_title)}',this)">🎶 换曲</button>
                  ${sl.bgm_modified ? `<button class="btn btn-sm btn-danger" style="padding:2px 6px" onclick="extStudios.mediaRestoreOne('bgm_${esc(sl.bgm_bundle)}',this)" title="还原此BGM">↩️</button>` : ""}
                </div>
              </div>
            </div>

            <div class="row" style="gap:6px;margin-bottom:8px;flex-wrap:wrap">
              <button class="btn btn-sm btn-primary" style="flex:1;justify-content:center" onclick="extStudios.mediaReplaceLobbyBgCustom('${esc(sl.id)}',this)">🖼️ 换自定义图片壁纸</button>
              <button class="btn btn-sm" onclick="extStudios.mediaExportLobbyBg('${esc(sl.id)}',this)" title="导出当前背景预览图">⬇️</button>
              ${sl.modified ? `<button class="btn btn-sm btn-danger" onclick="extStudios.mediaRestoreOne('lobby_bg_${esc(sl.id)}',this)">↩️ 还原</button>` : ""}
            </div>

            <div class="row" style="gap:5px;align-items:center;flex-wrap:wrap;padding-top:7px;border-top:1px dashed var(--border)">
              <select class="input" id="lbg-swap-sel-${esc(sl.id)}" style="flex:1;min-width:130px;padding:3px 7px;font-size:11.5px">${swapOpts}</select>
              <label style="font-size:11px;display:flex;align-items:center;gap:3px;cursor:pointer" title="互换主页背景时同时把对方的专属 BGM 也同步过来">
                <input type="checkbox" id="lbg-swap-bgm-${esc(sl.id)}" checked /> 同步BGM
              </label>
              <button class="btn btn-sm btn-teal" onclick="extStudios.mediaSwapLobbyBg('${esc(sl.id)}',this)">🔁 动态互换</button>
            </div>
          </div>`;
        })
        .join("");
    } catch (e) {
      grid.innerHTML = `<div class="muted" style="color:var(--danger);padding:14px">加载主页背景失败：${esc(e.message)}</div>`;
    }
  }

  function mediaPlayLobbyBgBgm(bundle, title) {
    const aud = document.getElementById("med-lbg-player");
    const cap = document.getElementById("med-lbg-now-playing");
    if (!aud) return;
    aud.src = `/api/media/bgm_audio/${encodeURIComponent(bundle)}?v=${_verBump}`;
    aud.play().catch(() => {});
    if (cap) cap.textContent = `正在试听：${title}`;
  }

  async function mediaPickAndReplaceLobbyVideo(btn) {
    try {
      const mp4 = await pickLocalFile("mp4");
      if (!mp4) return;
      const fitMode = document.getElementById("med-lbg-vid-fit")?.value || "cover";
      const syncBgm = !!document.getElementById("med-lbg-vid-sync-bgm")?.checked;
      await withBusy(btn, "正在将 MP4 注入大厅 MainPanel 原生视频播放器并同步大厅 BGM...", async () => {
        const r = await api("media_lobby_bg_replace_video", {
          mp4_path: mp4,
          fit_mode: fitMode,
          sync_bgm: syncBgm,
        });
        bumpVer();
        if (r.state) renderState(r.state);
        const res = r.result || {};
        const bgmHint = res.synced_bgm_count > 0
          ? `（已同步提取原声替换 ${res.synced_bgm_count} 套大厅 BGM！）`
          : (res.bgm_note || "");
        toast(`主页全屏 MP4 动态视频壁纸已写入「${res.source_desc || ""}」${bgmHint}，重启游戏生效！`, "ok");
        await mediaLoadLobbyBgs();
        if (window.uiVisualComposer) window.uiVisualComposer.refreshAllMounted();
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function mediaReplaceLobbyBgCustom(slotId, btn) {
    try {
      const picked = await window.StudioUpload.pickAndEditImage({
        title: `🏠 替换主页动态背景 (${slotId})`,
        targetW: 1920,
        targetH: 1080,
        forceTargetSize: true,
        refImageUrl: `/api/media/lobby_bg_preview/${encodeURIComponent(slotId)}?v=${_verBump}`,
        refLabel: "主页壁纸 1920×1080",
        defaultFit: "cover",
      });
      if (!picked || !picked.path) return;
      const p = picked.path;
      const fitMode = document.getElementById("med-lbg-fit")?.value || "pc_16_9";
      await withBusy(btn, "正在封装高清壁纸并写入 game_spine_mainpanel...", async () => {
        const r = await api("media_lobby_bg_replace_custom", { slot_id: slotId, image_path: p, fit_mode: fitMode });
        bumpVer();
        if (r.state) renderState(r.state);
        toast("主页动态背景已替换为自定义高清壁纸，重启游戏生效！", "ok");
        await mediaLoadLobbyBgs();
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function mediaSwapLobbyBg(targetSlot, btn) {
    const srcSel = document.getElementById(`lbg-swap-sel-${targetSlot}`);
    const bgmChk = document.getElementById(`lbg-swap-bgm-${targetSlot}`);
    const sourceSlot = srcSel ? srcSel.value : "";
    if (!sourceSlot || sourceSlot === targetSlot) return;
    try {
      await withBusy(btn, "正在动态互换主页 Spine 舞台与专属 BGM...", async () => {
        const r = await api("media_lobby_bg_swap", {
          target_slot: targetSlot,
          source_slot: sourceSlot,
          sync_bgm: bgmChk ? !!bgmChk.checked : true,
        });
        bumpVer();
        if (r.state) renderState(r.state);
        toast("官方主页动态背景互换成功，重启游戏即可体验！", "ok");
        await mediaLoadLobbyBgs();
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function mediaExportLobbyBg(slotId, btn) {
    try {
      await withBusy(btn, "正在导出主页背景图...", async () => {
        const r = await api("media_lobby_bg_export", { slot_id: slotId });
        toast(`已导出主页背景：${r.path}`, "ok");
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function mediaLoadStartup() {
    const vBox = document.getElementById("med-startup-videos");
    const iBox = document.getElementById("med-startup-images");
    if (!vBox || !iBox) return;
    try {
      const data = await api("media_startup_overview", {});
      const vids = data.videos || [];
      const imgs = data.images || [];
      const overwrittenVids = vids.filter((v) => v.modified && v.live === false);
      const reloadableIds = overwrittenVids.filter((v) => v.can_reload).map((v) => v.entry_id);
      const bannerHtml = overwrittenVids.length
        ? `<div class="row" style="justify-content:space-between;align-items:center;padding:9px 12px;border-radius:10px;background:rgba(245,158,11,0.13);border:1px solid rgba(245,158,11,0.45);margin-bottom:8px;gap:10px">
            <div style="font-size:12px;color:#fbbf24;line-height:1.5">
              ⚠️ 检测到 <b>${overwrittenVids.length} 项</b> 启动视频已被官服更新覆盖（当前游戏内已恢复官版）。可一键重新应用你的原定视频，或点「清除记录」保留当前官版。
            </div>
            ${reloadableIds.length ? `<button class="btn btn-sm btn-primary" style="flex-shrink:0" onclick="extStudios.mediaReloadEntries(${esc(JSON.stringify(reloadableIds))}, this)">⚡ 一键重新生效 (${reloadableIds.length})</button>` : ""}
          </div>`
        : "";
      vBox.innerHTML =
        bannerHtml +
        vids
          .map((v) => {
            // Only pre-check the live weekly login cover (`welcome_loop`) by default so users never accidentally overwrite Peak Jihad or fallback slots!
            const chk = v.id === "welcome_loop" ? "checked" : "";
            let statusHtml = "";
            if (v.modified && v.live === false) {
              statusHtml = `<div style="margin-top:3px;max-width:100%"><span class="tag" style="font-size:10px;display:inline-block;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;vertical-align:middle;background:rgba(245,158,11,0.18);color:#fbbf24;border-color:rgba(245,158,11,0.45)" title="已被官服更新覆盖（未生效）· 原设: ${esc(v.mod_desc)}">⚠️ 已被官服覆盖（未生效）· 原设: ${esc(v.mod_desc)}</span></div>`;
            } else if (v.modified) {
              statusHtml = `<div style="margin-top:3px;max-width:100%"><span class="tag tag-teal" style="font-size:10px;display:inline-block;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;vertical-align:middle" title="已生效: ${esc(v.mod_desc)}">🟢 已生效: ${esc(v.mod_desc)}</span></div>`;
            }
            const eid = v.entry_id || `startup_vid_${v.id}`;
            return `
          <div class="row" style="justify-content:space-between;align-items:center;padding:8px 10px;border-radius:9px;background:var(--bg);border:1px solid ${v.modified && v.live === false ? "rgba(245,158,11,0.45)" : "var(--border)"};gap:10px;flex-wrap:nowrap">
            <label style="display:flex;align-items:flex-start;gap:8px;cursor:pointer;flex:1;min-width:0;overflow:hidden">
              <input type="checkbox" class="med-vid-slot-chk" value="${esc(v.id)}" style="margin-top:3px;flex-shrink:0" ${v.cached ? chk : "disabled"} />
              <div style="flex:1;min-width:0;overflow:hidden">
                <div style="font-size:12.5px;font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(v.label)}">${esc(v.label)}</div>
                ${statusHtml}
                <div style="font-size:11px;color:var(--text-sec);margin-top:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(v.desc)}">${esc(v.desc)} · ${(v.fsize / 1048576).toFixed(2)} MB ${v.cached ? "" : "（未缓存）"}</div>
              </div>
            </label>
            <div class="row" style="gap:5px;flex-shrink:0">
              ${v.cached ? `<button class="btn btn-sm btn-teal" onclick="extStudios.mediaPreviewStartupVideo('${esc(v.id)}', '${esc(v.label)}')">▶️ 试看</button>` : ""}
              ${v.modified && v.live === false && v.can_reload ? `<button class="btn btn-sm btn-primary" onclick="extStudios.mediaReloadEntries(['${esc(eid)}'], this)">🔄 重新生效</button>` : ""}
              ${v.modified ? `<button class="btn btn-sm btn-danger" onclick="extStudios.mediaRestoreOne('${esc(eid)}', this)">${v.live === false ? "🗑️ 清除记录" : "↩️ 还原"}</button>` : ""}
            </div>
          </div>`;
          })
          .join("");

      iBox.innerHTML = imgs
        .map((im) => {
          const url = `/api/media/startup_image/${encodeURIComponent(im.id)}?v=${_verBump}`;
          const eid = im.entry_id || `startup_img_${im.id}`;
          const imBadge = im.modified
            ? im.live === false
              ? `<span class="tag" style="font-size:10px;background:rgba(245,158,11,0.18);color:#fbbf24;border-color:rgba(245,158,11,0.45)">⚠️ 已被覆盖</span>`
              : `<span class="tag tag-teal" style="font-size:10px">🟢 已生效</span>`
            : "";
          return `
          <div class="card" style="padding:12px;margin:0;background:var(--bg)">
            <div style="height:108px;border-radius:9px;background:rgba(15,23,42,0.55);display:grid;place-items:center;margin-bottom:8px;overflow:hidden;border:1px solid var(--border)">
              <img src="${url}" style="max-width:100%;max-height:104px;object-fit:contain" onerror="this.alt='暂未缓存'" />
            </div>
            <div style="font-weight:700;font-size:13px">${esc(im.label)} ${imBadge}</div>
            <div style="font-size:11px;color:var(--text-sec);margin:3px 0 8px">${esc(im.desc)}</div>
            <div class="row" style="gap:6px">
              <button class="btn btn-sm btn-primary" style="flex:1;justify-content:center" onclick="extStudios.mediaReplaceStartupImg('${esc(im.id)}', this)">🖼️ 换图</button>
              ${im.modified && im.live === false && im.can_reload ? `<button class="btn btn-sm btn-teal" onclick="extStudios.mediaReloadEntries(['${esc(eid)}'], this)">🔄 重生效</button>` : ""}
              <button class="btn btn-sm" onclick="extStudios.mediaExportStartupImg('${esc(im.id)}', this)">⬇️ 导出原图</button>
              ${im.modified ? `<button class="btn btn-sm btn-danger" onclick="extStudios.mediaRestoreOne('${esc(eid)}', this)">↩️</button>` : ""}
            </div>
          </div>`;
        })
        .join("");
    } catch (e) {
      vBox.innerHTML = `<div class="muted" style="color:var(--danger)">加载失败：${esc(e.message)}</div>`;
    }
  }

  function mediaPreviewStartupVideo(slotId, label) {
    const vid = document.getElementById("med-startup-video-player");
    const cap = document.getElementById("med-startup-video-caption");
    if (!vid) return;
    vid.src = `/api/media/startup_video/${encodeURIComponent(slotId)}?v=${_verBump}`;
    vid.play().catch(() => {});
    if (cap) cap.textContent = `当前正在预览：${label}`;
  }

  async function mediaPickAndReplaceStartupVideo(btn) {
    const slots = Array.from(document.querySelectorAll(".med-vid-slot-chk:checked")).map((x) => x.value);
    if (!slots.length) return toast("请先勾选至少一个登录视频槽位", "err");
    try {
      const mp4 = await pickLocalFile("mp4");
      if (!mp4) return;
      const audChk = document.getElementById("med-startup-vid-audio");
      await withBusy(btn, "正在封装 MP4 视频并同步提取登录原声...", async () => {
        const r = await api("media_replace_startup_video", {
          slot_ids: slots,
          mp4_path: mp4,
          enable_audio: audChk ? !!audChk.checked : true,
        });
        bumpVer();
        if (r.state) renderState(r.state);
        const bgmHint = r.result?.synced_login_bgm ? "（已同步替换为该视频原声！）" : "";
        toast(`已将 ${r.result.applied.length} 个首页视频槽位替换为「${r.result.mp4_name}」${bgmHint}，重启游戏生效！`, "ok");
        await mediaLoadStartup();
        mediaPreviewStartupVideo(slots[0], r.result.mp4_name);
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function mediaReplaceStartupImg(slotId, btn) {
    try {
      const picked = await window.StudioUpload.pickAndEditImage({
        title: `🎬 替换启动 / 加载界面图片 (${slotId})`,
        refImageUrl: `/api/media/startup_image/${encodeURIComponent(slotId)}?v=${_verBump}`,
        refLabel: `启动图 ${slotId}`,
        defaultFit: "contain",
        defaultGhost: true,
      });
      if (!picked || !picked.path) return;
      const p = picked.path;
      await withBusy(btn, "正在替换启动/加载图片...", async () => {
        const r = await api("media_replace_startup_image", { slot_id: slotId, image_path: p });
        bumpVer();
        if (r.state) renderState(r.state);
        toast("启动/加载图片替换成功，重启游戏生效！", "ok");
        await mediaLoadStartup();
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function mediaExportStartupImg(slotId, btn) {
    try {
      await withBusy(btn, "正在导出原图...", async () => {
        const r = await api("media_export_startup_image", { slot_id: slotId });
        toast(`已导出原图：${r.path}`, "ok");
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  // --- BGM Studio ---
  function mediaBgmSearchInput() {
    clearTimeout(mediaState.bgmTimer);
    mediaState.bgmTimer = setTimeout(() => mediaLoadBgms(), 200);
  }

  function mediaBgmFilter(mode) {
    mediaState.bgmOnlyFeat = mode === "featured";
    mediaState.bgmOnlyMod = mode === "modified";
    mediaState.bgmSceneFilter = mode === "classic_map" ? "经典地图" : mode === "battle" ? "对战音乐" : "";
    document.querySelectorAll(".med-bgm-flt").forEach((b) => b.classList.toggle("active", b.dataset.flt === mode));
    mediaLoadBgms();
  }

  async function mediaLoadBgms() {
    const list = document.getElementById("med-bgm-list");
    const qEl = document.getElementById("med-bgm-search");
    if (!list) return;
    try {
      const data = await api("media_bgm_list", {
        query: qEl ? qEl.value.trim() : "",
        scene_filter: mediaState.bgmSceneFilter || "",
        only_featured: mediaState.bgmOnlyFeat,
        only_modified: mediaState.bgmOnlyMod,
        limit: 150,
      });
      const cntEl = document.getElementById("med-bgm-count");
      if (cntEl) cntEl.textContent = `匹配 ${data.total} 首 BGM`;
      const items = data.items || [];
      if (!items.length) {
        list.innerHTML = `<div class="muted" style="padding:18px;text-align:center">未找到匹配的 BGM</div>`;
        return;
      }
      list.innerHTML = items
        .map((it) => {
          return `
          <div class="row" style="justify-content:space-between;padding:8px 11px;border-radius:9px;background:var(--bg);border:1px solid var(--border);margin-bottom:6px;gap:8px;flex-wrap:wrap">
            <div style="flex:1;min-width:200px">
              <div class="row" style="gap:6px;flex-wrap:wrap;align-items:center">
                <span class="tag" style="font-size:10.5px;padding:1px 6px">${esc(it.scene)}</span>
                <b style="font-size:13px">${esc(it.title)}</b>
                ${it.modified ? `<span class="tag tag-teal" style="font-size:10.5px">已改: ${esc(it.mod_desc)}</span>` : ""}
              </div>
              <div style="font-size:11px;color:var(--text-muted);margin-top:2px"><code>${esc(it.bundle)}</code> · ${(it.fsize / 1024).toFixed(0)} KB</div>
            </div>
            <div class="row" style="gap:6px">
              <button class="btn btn-sm btn-teal" onclick="extStudios.mediaPlayBgm('${esc(it.bundle)}', '${esc(it.title)}')">▶️ 试听</button>
              <button class="btn btn-sm" onclick="extStudios.mediaExportBgm('${esc(it.bundle)}', this)" title="导出 WAV 原声">⬇️ 导出</button>
              <button class="btn btn-sm btn-primary" onclick="extStudios.mediaReplaceBgm('${esc(it.bundle)}', '${esc(it.title)}', this)">🎵 换本地歌曲</button>
              ${it.modified ? `<button class="btn btn-sm btn-danger" onclick="extStudios.mediaRestoreOne('bgm_${esc(it.bundle)}', this)">↩️ 还原</button>` : ""}
            </div>
          </div>`;
        })
        .join("");
    } catch (e) {
      list.innerHTML = `<div class="muted" style="color:var(--danger)">加载失败：${esc(e.message)}</div>`;
    }
  }

  async function mediaExportBgm(bundle, btn) {
    try {
      await withBusy(btn, `正在导出 BGM 原声 (${bundle})...`, async () => {
        const r = await api("media_bgm_export", { bundle });
        toast(`已导出原声 WAV：${r.path}`, "ok");
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  function mediaPlayBgm(bundle, title) {
    const aud = document.getElementById("med-bgm-player");
    const cap = document.getElementById("med-bgm-now-playing");
    if (!aud) return;
    aud.src = `/api/media/bgm_audio/${encodeURIComponent(bundle)}?v=${_verBump}`;
    aud.play().catch(() => {});
    if (cap) cap.textContent = `正在试听：${title} (${bundle})`;
  }

  async function mediaReplaceBgm(bundle, title, btn) {
    try {
      const p = await pickLocalFile("audio");
      if (!p) return;
      const targets = [bundle];
      if (bundle === "game_audios_bgm_bgm_login") targets.push("game_audios_bgm_sound_bgm_login");
      else if (bundle === "game_audios_bgm_bgm_001") targets.push("game_audios_bgm_sound_bgm_001");
      await withBusy(btn, `正在解码并写入新 BGM「${title}」...`, async () => {
        const r = await api("media_replace_bgm", { bundles: targets, audio_path: p });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`已将「${title}」替换为 ${r.result.audio_name} (${r.result.duration}s)，重启游戏生效！`, "ok");
        await mediaLoadBgms();
        if (mediaState.sub === "lobbybg") await mediaLoadLobbyBgs();
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  // =========================================================================
  // 3. SHARED UI PACK INSPECTOR & REAL BATTLE SCENE BG (`Scene_SC_PVE`)
  // =========================================================================
  const battleState = {
    sub: "main",
    group: "",
    timer: null,
    bfxPack: "headframe",
    bfxGenPack: "buff",
    bfxOffset: 0,
    bfxLimit: 60,
    bfxTimer: null,
    bfxLastData: null,
    ptFilter: "all",
    ptItems: null,
  };

  function battleSetSub(sub) {
    battleState.sub = sub;
    // If invoked from another top-level page (e.g. clicking "打开属性图标专页" inside Peak 6v6 / PetBag), switch to Battle UI page first!
    const batPage = document.getElementById("page-battleui");
    if (batPage && !batPage.classList.contains("active") && typeof window.switchPage === "function") {
      window.switchPage("battleui");
      try {
        const sc = document.querySelector(".main") || window;
        if (sc && typeof sc.scrollTo === "function") sc.scrollTo({ top: 0, behavior: "smooth" });
      } catch (_e) {}
    }
    document.querySelectorAll(".bat-subtab").forEach((b) => b.classList.toggle("active", b.dataset.sub === sub));
    const mainPanel = document.getElementById("bat-sub-main");
    const fxPanel = document.getElementById("bat-sub-effects");
    const resPanel = document.getElementById("bat-sub-result_layout");
    const ptPanel = document.getElementById("bat-sub-pettype");
    if (mainPanel) mainPanel.classList.toggle("active", sub === "main");
    if (resPanel) resPanel.classList.toggle("active", sub === "result_layout");
    if (ptPanel) ptPanel.classList.toggle("active", sub === "pettype");
    if (fxPanel) fxPanel.classList.toggle("active", sub !== "main" && sub !== "result_layout" && sub !== "pettype");
    if (sub === "main") {
      battleLoadSceneBg();
      if (window.uiVisualComposer) {
        return window.uiVisualComposer.mount("battle-visual-composer", "battle_main").then(() => {
          mediaLoadUiPack("battle", "battle");
        });
      }
      mediaLoadUiPack("battle", "battle");
      return;
    }
    if (sub === "result_layout") {
      if (window.battleResultStudio) window.battleResultStudio.onOpen();
      return;
    }
    if (sub === "pettype") {
      ptPageLoad(false);
      return;
    }
    const genBar = document.getElementById("bfx-general-bar");
    const onlyPetWrap = document.getElementById("bfx-only-pet-wrap");
    const titleEl = document.getElementById("bfx-title");
    const descEl = document.getElementById("bfx-desc");
    if (sub === "headframe") {
      battleState.bfxPack = "headframe";
      if (genBar) genBar.style.display = "none";
      if (onlyPetWrap) onlyPetWrap.style.display = "flex";
      if (titleEl) titleEl.textContent = "🖼️ 精灵专属战斗头像框（214 款 · 关联具体精灵与阶段）";
      if (descEl) descEl.innerHTML = "来自 <code>art_ui_battleeffect_headframe</code>，已自动结合 <code>signIcon_fight.bytes</code> 精准标注每套头像框所属精灵与层数阶段。卡片左侧直接叠加对应精灵头像预览实机佩戴效果，支持单阶段替换或一键同步替换同精灵全阶段头像框！";
    } else if (sub === "signbuff") {
      battleState.bfxPack = "signbuff";
      if (genBar) genBar.style.display = "none";
      if (onlyPetWrap) onlyPetWrap.style.display = "flex";
      if (titleEl) titleEl.textContent = "✨ 精灵专属印记 / BUFF 图标（346 款 · 关联魂印与精灵）";
      if (descEl) descEl.innerHTML = "来自 <code>art_ui_battleeffect_signbuff</code>，已交叉解析 <code>signIcon_fight.bytes</code> 与 <code>effectIcon.bytes</code> 魂印表，精准显示如「芳馨·茉蕊儿 · 灵茉之芯」等专属 BUFF 对应的精灵与详细效果说明！";
    } else {
      battleState.bfxPack = battleState.bfxGenPack || "buff";
      if (genBar) genBar.style.display = "flex";
      if (onlyPetWrap) onlyPetWrap.style.display = "none";
      if (titleEl) titleEl.textContent = "🔥 通用战斗状态 · 异常状态 · BOSS 特性 & 能力强弱化图标";
      if (descEl) descEl.innerHTML = "支持自定义常规 BUFF、烧伤/冻伤/害怕等异常状态、BOSS 特性及攻防强化弱化图标，全部支持一键导出原图与无损还原。";
    }
    bfxLoad(true);
  }

  function bfxSetGeneralPack(packId) {
    battleState.bfxGenPack = packId;
    battleState.bfxPack = packId;
    document.querySelectorAll(".bfx-gen-btn").forEach((b) => {
      const act = b.dataset.pack === packId;
      b.classList.toggle("active", act);
      b.classList.toggle("btn-primary", act);
    });
    bfxLoad(true);
  }

  function bfxOnSearch() {
    clearTimeout(battleState.bfxTimer);
    battleState.bfxTimer = setTimeout(() => bfxLoad(true), 220);
  }

  function bfxPage(delta) {
    battleState.bfxOffset = Math.max(0, battleState.bfxOffset + delta * battleState.bfxLimit);
    bfxLoad(false);
  }

  async function bfxLoad(resetPage) {
    if (resetPage) battleState.bfxOffset = 0;
    const grid = document.getElementById("bfx-grid");
    const pager = document.getElementById("bfx-pager");
    const stats = document.getElementById("bfx-stats");
    if (!grid) return;
    const q = (document.getElementById("bfx-search")?.value || "").trim();
    const onlyPet = battleState.sub !== "general" && !!document.getElementById("bfx-only-pet")?.checked;
    const onlyMod = !!document.getElementById("bfx-only-mod")?.checked;
    try {
      const data = await api("media_battle_effects_inspect", {
        pack_id: battleState.bfxPack,
        query: q,
        only_with_pet: onlyPet,
        only_modified: onlyMod,
        limit: battleState.bfxLimit,
        offset: battleState.bfxOffset,
      });
      battleState.bfxLastData = data;
      if (stats) {
        stats.textContent =
          battleState.sub === "general"
            ? `共 ${data.total} 个图标 · 匹配 ${data.matched} 个`
            : `共 ${data.total} 项（已关联精灵 ${data.with_pet_total} 项）· 匹配 ${data.matched} 项`;
      }
      const items = data.items || [];
      if (!items.length) {
        grid.innerHTML = `<div class="muted" style="padding:24px;text-align:center">没有找到匹配的专属头像框或 BUFF，试试换个精灵名/关键词~</div>`;
        if (pager) pager.innerHTML = "";
        return;
      }
      const isFrame = data.pack_id === "headframe";
      grid.innerHTML = items
        .map((it) => {
          const imgUrl = `/api/media/ui_item/${encodeURIComponent(data.pack_id)}/${encodeURIComponent(it.item)}?v=${_verBump}`;
          const pets = it.pets || [];
          const firstPet = pets[0] || null;
          const sibs = it.sibling_items || [it.item];
          const previewHtml = isFrame
            ? `<div style="position:relative;width:72px;height:72px;flex-shrink:0;border-radius:10px;background:rgba(15,23,42,0.55);border:1px solid var(--border);overflow:hidden">
                 ${firstPet ? `<img src="/api/avatar/${firstPet.id}" style="position:absolute;inset:7px;width:58px;height:58px;border-radius:7px;object-fit:cover;opacity:0.9" loading="lazy" onerror="this.style.display='none'" />` : ""}
                 <img src="${imgUrl}" style="position:absolute;inset:0;width:72px;height:72px;object-fit:contain" loading="lazy" />
               </div>`
            : `<div style="width:64px;height:64px;flex-shrink:0;border-radius:10px;background:rgba(15,23,42,0.55);border:1px solid var(--border);display:grid;place-items:center;overflow:hidden">
                 <img src="${imgUrl}" style="max-width:56px;max-height:56px;object-fit:contain" loading="lazy" />
               </div>`;

          const petTagsHtml = pets.length
            ? pets
                .slice(0, 3)
                .map(
                  (p) =>
                    `<span class="tag" style="font-size:10.5px;padding:1px 6px;display:inline-flex;align-items:center;gap:4px;background:rgba(59,130,246,0.14);color:var(--accent);border:1px solid rgba(59,130,246,0.28)"><img src="/api/avatar/${p.id}" style="width:15px;height:15px;border-radius:50%;object-fit:cover" onerror="this.style.display='none'" />${esc(p.name)} #${p.id}</span>`
                )
                .join("") + (pets.length > 3 ? `<span class="tag" style="font-size:10px;padding:1px 5px">+${pets.length - 3}只</span>` : "")
            : `<span class="tag" style="font-size:10px;padding:1px 5px;color:var(--text-muted)">通用 / 未绑定单只精灵</span>`;

          return `
          <div class="card" style="padding:10px;margin:0;background:var(--bg)">
            <div class="row" style="gap:10px;align-items:flex-start">
              ${previewHtml}
              <div style="flex:1;min-width:0">
                <div class="row" style="gap:5px;flex-wrap:wrap;align-items:center">
                  <b style="font-size:13px;color:var(--text)">${esc(it.sign_name)}</b>
                  ${it.stage_label ? `<span class="tag tag-teal" style="font-size:10px;padding:1px 5px">${esc(it.stage_label)}</span>` : ""}
                  <span style="font-size:10.5px;color:var(--text-muted)">${esc(it.item)} · ${it.width}×${it.height}</span>
                  ${it.modified ? `<span class="tag" style="font-size:10px;padding:1px 5px;background:rgba(20,184,166,0.2);color:var(--teal)">已改</span>` : ""}
                </div>
                <div class="row" style="gap:4px;margin-top:4px;flex-wrap:wrap">${petTagsHtml}</div>
                ${it.desc ? `<div style="font-size:11px;color:var(--text-sec);margin-top:4px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden" title="${esc(it.desc)}">${esc(it.desc)}</div>` : ""}
              </div>
            </div>
            <div class="row" style="gap:5px;margin-top:8px;flex-wrap:wrap">
              ${isFrame ? `<button class="btn btn-sm btn-teal" onclick="extStudios.bfxPreviewInBattle('${esc(it.item)}','${esc(it.sign_name)}','${firstPet ? esc(firstPet.id) : ""}','${firstPet ? esc(firstPet.name) : ""}')" title="跳转到对战实机拼图上实时预览佩戴效果">👁️ 实机预览</button>` : ""}
              <button class="btn btn-sm btn-primary" style="flex:1;justify-content:center" onclick="extStudios.bfxReplace('${esc(data.pack_id)}','${esc(it.item)}',false,this)">🖼️ 换此图</button>
              ${sibs.length > 1 ? `<button class="btn btn-sm btn-teal" onclick="extStudios.bfxReplace('${esc(data.pack_id)}','${esc(it.item)}',true,this)" title="一键把该印记全部 ${sibs.length} 个阶段贴图（${sibs.join(", ")}）同步替换成同一张图">✨ 全阶段(${sibs.length})</button>` : ""}
              <button class="btn btn-sm" onclick="extStudios.exportUiItem('${esc(data.pack_id)}','${esc(it.item)}',this)" title="导出原图PNG">⬇️</button>
              ${it.modified ? `<button class="btn btn-sm btn-danger" onclick="extStudios.mediaRestoreOne('ui_${esc(data.pack_id)}_${esc(it.item)}',this)" title="还原">↩️</button>` : ""}
            </div>
          </div>`;
        })
        .join("");

      if (pager) {
        const curP = Math.floor(data.offset / data.limit) + 1;
        const maxP = Math.max(1, Math.ceil(data.matched / data.limit));
        pager.innerHTML = `
          <button class="btn btn-sm" ${data.offset <= 0 ? "disabled" : ""} onclick="extStudios.bfxPage(-1)">◀ 上一页</button>
          <span style="font-size:12px;color:var(--text-sec)">第 ${curP} / ${maxP} 页（共 ${data.matched} 项）</span>
          <button class="btn btn-sm" ${data.offset + data.limit >= data.matched ? "disabled" : ""} onclick="extStudios.bfxPage(1)">下一页 ▶</button>
        `;
      }
    } catch (e) {
      grid.innerHTML = `<div class="muted" style="padding:18px;color:var(--danger)">加载失败：${esc(e.message)}</div>`;
    }
  }

  async function ptPageLoad(forceReload) {
    const grid = document.getElementById("pt-page-grid");
    const stats = document.getElementById("pt-page-stats");
    if (!grid) return;
    try {
      if (forceReload || !battleState.ptItems) {
        grid.innerHTML = `<div class="muted" style="padding:18px">正在加载全部 142 款精灵与技能属性图标...</div>`;
        const data = await api("ui_visual_variants", { group_id: "pet_type_icons" });
        battleState.ptItems = data.items || [];
      }
      const all = battleState.ptItems || [];
      const q = (document.getElementById("pt-page-search")?.value || "").trim().toLowerCase();
      const flt = battleState.ptFilter || "all";
      const filtered = all.filter((it) => {
        if (flt === "single" && it.is_double) return false;
        if (flt === "double" && !it.is_double) return false;
        if (flt === "mod" && !it.modified) return false;
        if (!q) return true;
        return (
          String(it.label || "").toLowerCase().includes(q) ||
          String(it.item || "").toLowerCase().includes(q) ||
          String(it.type_cn || "").toLowerCase().includes(q)
        );
      });
      if (stats) stats.textContent = `共 ${all.length} 款属性 · 匹配 ${filtered.length} 款`;
      if (!filtered.length) {
        grid.innerHTML = `<div class="muted" style="padding:24px;text-align:center;grid-column:1/-1">没有匹配的属性图标，换个关键词或筛选条件试试~</div>`;
        return;
      }
      grid.innerHTML = filtered
        .map((it) => {
          const url = `/api/media/any_ui_sprite/art_ui_pettype/${encodeURIComponent(it.item)}?v=${_verBump}`;
          const kindTag = it.item === "prop" ? "属性技能" : it.is_double ? "双属性" : "单属性";
          return `
          <div class="card" style="padding:10px;margin:0;background:var(--bg)">
            <div class="row" style="gap:10px;align-items:center">
              <div style="width:52px;height:52px;flex-shrink:0;border-radius:10px;background:rgba(15,23,42,0.55);border:1px solid var(--border);display:grid;place-items:center;overflow:hidden">
                <img src="${url}" style="max-width:44px;max-height:44px;object-fit:contain" loading="lazy" />
              </div>
              <div style="flex:1;min-width:0">
                <div style="font-size:13px;font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(it.label)}">${esc(it.type_cn || it.label)}</div>
                <div class="row" style="gap:4px;margin-top:3px;flex-wrap:wrap;align-items:center">
                  <span class="tag" style="font-size:10px;padding:1px 5px">${kindTag}</span>
                  <span style="font-size:10.5px;color:var(--text-muted)">#${esc(it.item)} · ${it.src_w}×${it.src_h}</span>
                  ${it.modified ? `<span class="tag tag-teal" style="font-size:10px;padding:1px 5px">已改</span>` : ""}
                </div>
              </div>
            </div>
            <div class="row" style="gap:5px;margin-top:8px;flex-wrap:wrap">
              <button class="btn btn-sm btn-teal" onclick="extStudios.ptPreviewInBattle('${esc(it.item)}','${esc(it.label)}')" title="跳转到对战实机拼图上实时预览该属性图标">👁️ 实机预览</button>
              <button class="btn btn-sm btn-primary" style="flex:1;justify-content:center" onclick="extStudios.ptReplaceIcon('${esc(it.item)}','${esc(it.label)}',${it.src_w || 40},${it.src_h || 40},this)">🖼️ 换此图</button>
              <button class="btn btn-sm" onclick="uiVisualComposer.exportLayer('art_ui_pettype','${esc(it.item)}')" title="导出原图PNG">⬇️</button>
              ${it.modified && it.entry_id ? `<button class="btn btn-sm btn-danger" onclick="extStudios.mediaRestoreOne('${esc(it.entry_id)}',this)" title="还原">↩️</button>` : ""}
            </div>
          </div>`;
        })
        .join("");
    } catch (e) {
      grid.innerHTML = `<div class="muted" style="padding:18px;color:var(--danger)">加载失败：${esc(e.message)}</div>`;
    }
  }

  function ptPageOnSearch() {
    ptPageLoad(false);
  }

  function ptPageSetFilter(mode) {
    battleState.ptFilter = mode || "all";
    document.querySelectorAll(".pt-flt-btn").forEach((b) => {
      const on = b.dataset.flt === battleState.ptFilter;
      b.classList.toggle("active", on);
      b.classList.toggle("btn-primary", on);
    });
    ptPageLoad(false);
  }

  async function ptPreviewInBattle(item, label) {
    try {
      await battleSetSub("main");
      if (window.uiVisualComposer && typeof window.uiVisualComposer.previewBattlePetType === "function") {
        await window.uiVisualComposer.previewBattlePetType(item, label);
      }
      const el = document.getElementById("battle-visual-composer");
      if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
      toast(`已在对战实机拼图上切换预览属性「${label || item}」！`, "ok");
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function ptReplaceIcon(item, label, w, h, btn) {
    try {
      const picked = await window.StudioUpload.pickAndEditImage({
        title: `⚡ 替换属性图标 · ${label}`,
        refImageUrl: `/api/media/any_ui_sprite/art_ui_pettype/${encodeURIComponent(item)}?v=${_verBump}`,
        refLabel: `${label} (${w}×${h})`,
        targetW: w || 40,
        targetH: h || 40,
        defaultFit: "contain",
        defaultGhost: true,
      });
      if (!picked || !picked.path) return;
      await withBusy(btn, `正在替换属性图标 ${label}...`, async () => {
        const r = await api("ui_visual_replace", {
          bundle: "art_ui_pettype",
          item,
          image_path: picked.path,
          fit_mode: "stretch",
        });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`已替换属性图标「${label}」（对战顶栏/技能/背包同步生效，重启游戏生效）！`, "ok");
        await ptPageLoad(true);
        if (window.uiVisualComposer) window.uiVisualComposer.refreshAllMounted();
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function bfxPreviewInBattle(item, signName, petId, petName) {
    try {
      await battleSetSub("main");
      if (window.uiVisualComposer && typeof window.uiVisualComposer.previewBattleHeadFrame === "function") {
        await window.uiVisualComposer.previewBattleHeadFrame(item, signName, petId, petName);
      }
      const el = document.getElementById("battle-visual-composer");
      if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
      toast(`已在对战实机拼图上套用「${signName || item}」专属头像框预览！`, "ok");
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function bfxReplace(packId, item, syncSibs, btn) {
    try {
      const picked = await window.StudioUpload.pickAndEditImage({
        title: `✨ 替换精灵头像框 / 印记贴图 (${item})`,
        refImageUrl: `/api/media/ui_item/${encodeURIComponent(packId)}/${encodeURIComponent(item)}?v=${_verBump}`,
        refLabel: `原贴图 ${item}`,
        defaultFit: "contain",
        defaultGhost: true,
      });
      if (!picked || !picked.path) return;
      const p = picked.path;
      let extra = [];
      if (syncSibs && battleState.bfxLastData) {
        const hit = (battleState.bfxLastData.items || []).find((x) => x.item === item);
        if (hit && Array.isArray(hit.sibling_items)) {
          extra = hit.sibling_items.filter((x) => x !== item);
        }
      }
      const msg = extra.length
        ? `正在同步替换 ${item} 及同组共 ${extra.length + 1} 个阶段贴图...`
        : `正在替换贴图 ${item}...`;
      await withBusy(btn, msg, async () => {
        const r = await api("media_ui_replace", {
          pack_id: packId,
          item,
          extra_items: extra,
          image_path: p,
          fit_mode: "stretch",
        });
        bumpVer();
        if (r.state) renderState(r.state);
        const cnt = (r.result?.patched || [item]).length;
        toast(cnt > 1 ? `已同步替换全阶段共 ${cnt} 张贴图，重启游戏生效！` : `贴图 ${item} 替换成功，重启游戏生效！`, "ok");
        await bfxLoad(false);
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  let _battleSceneLastData = null;

  function _updateBattleScenePreviewMeta(mode, tex) {
    const badge = document.getElementById("bat-scene-preview-badge");
    const box = document.getElementById("bat-scene-preview-box");
    const cap = document.getElementById("bat-scene-caption");
    const data = _battleSceneLastData || {};
    const isUv = mode === "sky_3d" && (tex === "Scene_SC_PVE_D_01" || tex === "Scene_SC_PVE_D_02");
    if (box) {
      box.style.background = isUv
        ? "repeating-conic-gradient(#111827 0% 25%, #192338 0% 50%) 50% / 16px 16px"
        : "#0b1020";
    }
    if (badge) {
      if (mode === "wallpaper_2d") {
        badge.textContent = "🖼️ 全屏 2D 壁纸画布 (beijing_02)";
        badge.style.color = "#6ee7b7";
      } else if (tex === "Scene_SC_PVE_D_01") {
        badge.textContent = "📐 3D 金属擂台 UV 展开贴图（非平面背景）";
        badge.style.color = "#fde68a";
      } else if (tex === "Scene_SC_PVE_D_02") {
        badge.textContent = "🪐 3D 悬浮星体 UV 展开贴图（非平面背景）";
        badge.style.color = "#c4b5fd";
      } else {
        badge.textContent = "🌌 2D 远景星空天幕 (beijing_02)";
        badge.style.color = "#7dd3fc";
      }
    }
    if (cap) {
      const liveHint = data.modified
        ? (data.source_desc
            ? `已生效：${data.source_desc}（${data.updated_at || ""}）`
            : "已生效自定义对战背景（支持一键无损还原）")
        : "当前为官方默认 3D 星空擂台";
      if (mode === "sky_3d" && tex === "Scene_SC_PVE_D_01") {
        cap.innerHTML = `${esc(liveHint)} · <b style="color:var(--accent)">说明</b>：上方不是乱拼的平面背景，而是 3D 金属擂台地板/拱门/灯带的 <b>UV 展开贴图集</b>，实际贴合效果请直接看下方已高亮联动的 <b>3D 实机预览</b>！`;
      } else if (mode === "sky_3d" && tex === "Scene_SC_PVE_D_02") {
        cap.innerHTML = `${esc(liveHint)} · <b style="color:var(--accent)">说明</b>：上方为远景 3 颗自转宇宙星体的 <b>3D UV 球面展开贴图</b>，已自动高亮下方 3D 实机预览中的对应星体！`;
      } else if (mode === "sky_3d") {
        cap.innerHTML = `${esc(liveHint)} · 上方预览为铺在 3D 金属擂台后方的远景星空天幕 <code>beijing_02</code>（替换后保留完整 3D 擂台与星体自转）。`;
      } else {
        cap.innerHTML = `${esc(liveHint)} · 全屏 2D 壁纸模式会隐藏 3D 金属立柱，将你的 16:9 图片直接铺满战斗背景层（精灵与 HUD 完美浮于前方）。`;
      }
    }
  }

  function battleFocusArenaPreview(scrollToCanvas) {
    const mode = document.getElementById("bat-scene-mode")?.value || "wallpaper_2d";
    const tex = mode === "sky_3d" ? (document.getElementById("bat-scene-tex-slot")?.value || "beijing_02") : "beijing_02";
    if (window.uiVisualComposer && typeof window.uiVisualComposer.focusBattleArenaSlot === "function") {
      window.uiVisualComposer.focusBattleArenaSlot(mode, tex, !!scrollToCanvas);
    }
  }

  function battleOnSceneModeChange(userAction) {
    const mode = document.getElementById("bat-scene-mode")?.value || "wallpaper_2d";
    const wrap = document.getElementById("bat-scene-tex-wrap");
    if (wrap) wrap.style.display = mode === "sky_3d" ? "" : "none";
    battleRefreshScenePreview(!!userAction);
  }

  function battleRefreshScenePreview(userAction) {
    const mode = document.getElementById("bat-scene-mode")?.value || "wallpaper_2d";
    const tex = mode === "sky_3d" ? (document.getElementById("bat-scene-tex-slot")?.value || "beijing_02") : "beijing_02";
    const img = document.getElementById("bat-scene-preview-img");
    if (img) img.src = `/api/media/battle_scene_tex/${encodeURIComponent(tex)}?v=${_verBump}`;
    _updateBattleScenePreviewMeta(mode, tex);
    if (userAction) {
      battleFocusArenaPreview(false);
    }
  }

  async function battleLoadSceneBg() {
    const tag = document.getElementById("bat-scene-status-tag");
    const cap = document.getElementById("bat-scene-caption");
    const btnRes = document.getElementById("btn-bat-scene-restore");
    try {
      const data = await api("media_battle_scene_status", {});
      _battleSceneLastData = data;
      const modeSel = document.getElementById("bat-scene-mode");
      const fitSel = document.getElementById("bat-scene-fit");
      const texSel = document.getElementById("bat-scene-tex-slot");
      if (data.modified) {
        if (modeSel && (data.mode === "wallpaper_2d" || data.mode === "sky_3d")) modeSel.value = data.mode;
        if (fitSel && data.fit_mode) fitSel.value = data.fit_mode;
        if (texSel && data.tex_name) texSel.value = data.tex_name;
      }
      battleOnSceneModeChange(false);
      if (tag) {
        if (!data.modified) {
          tag.className = "tag tag-teal";
          tag.textContent = "默认 3D 擂台";
        } else {
          tag.className = "tag tag-ok";
          tag.textContent = data.mode === "wallpaper_2d" ? "🖼️ 已生效：全屏 2D 壁纸" : `🌌 已生效：3D 擂台 (${data.tex_name})`;
        }
      }
      if (btnRes) btnRes.style.display = data.modified || data.has_orig_backup ? "" : "none";
    } catch (e) {
      if (cap) cap.textContent = `加载对战场景状态失败：${e.message}`;
    }
  }

  async function battleReplaceSceneBg(btn) {
    try {
      const mode = document.getElementById("bat-scene-mode")?.value || "wallpaper_2d";
      const texName = mode === "sky_3d" ? (document.getElementById("bat-scene-tex-slot")?.value || "beijing_02") : "beijing_02";
      const isUv = mode === "sky_3d" && (texName === "Scene_SC_PVE_D_01" || texName === "Scene_SC_PVE_D_02");
      const picked = await window.StudioUpload.pickAndEditImage({
        title: isUv ? `📐 替换 3D 模型 UV 贴图 (${texName})` : "🏟️ 替换实机对战擂台背景",
        targetW: isUv ? (texName === "Scene_SC_PVE_D_02" ? 1024 : 2048) : 1920,
        targetH: isUv ? (texName === "Scene_SC_PVE_D_02" ? 1024 : 2048) : 1080,
        forceTargetSize: true,
        refImageUrl: `/api/media/battle_scene_tex/${encodeURIComponent(texName)}?v=${_verBump}`,
        refLabel: isUv ? `${texName} UV 贴图原图` : "对战背景 1920×1080",
        defaultFit: isUv ? "stretch" : "cover",
        defaultGhost: isUv,
      });
      if (!picked || !picked.path) return;
      const p = picked.path;
      const fitMode = "stretch";
      await withBusy(btn, "正在封装高清贴图并写入 Scene_SC_PVE 战斗场景...", async () => {
        const r = await api("media_battle_scene_replace", {
          image_path: p,
          mode,
          fit_mode: fitMode,
          tex_name: texName,
        });
        bumpVer();
        if (r.state) renderState(r.state);
        toast("实机对战擂台背景已替换成功！下方实机画面已同步刷新，重启游戏即可生效～", "ok");
        await battleLoadSceneBg();
        if (window.uiVisualComposer) window.uiVisualComposer.refreshAllMounted();
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function battleExportSceneBg(btn) {
    try {
      const mode = document.getElementById("bat-scene-mode")?.value || "wallpaper_2d";
      const texName = mode === "sky_3d" ? (document.getElementById("bat-scene-tex-slot")?.value || "beijing_02") : "beijing_02";
      await withBusy(btn, `正在导出战斗场景贴图 ${texName}...`, async () => {
        const r = await api("media_battle_scene_export", { tex_name: texName });
        toast(`已导出当前战斗背景贴图：${r.path}`, "ok");
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  function uiSearchInput(area) {
    const st = area === "battle" ? battleState : mediaState;
    const key = area === "battle" ? "timer" : "lobbyTimer";
    clearTimeout(st[key]);
    st[key] = setTimeout(() => {
      mediaLoadUiPack(area, area === "battle" ? "battle" : mediaState.lobbyPack);
    }, 200);
  }

  function setLobbyPack(packId) {
    mediaState.lobbyPack = packId;
    mediaState.lobbyGroup = "";
    document.querySelectorAll(".med-lobby-pack-btn").forEach((b) => {
      const on = b.dataset.pack === packId;
      b.classList.toggle("active", on);
      b.classList.toggle("btn-primary", on);
    });
    if (window.uiVisualComposer) {
      window.uiVisualComposer.mount(
        "lobby-visual-composer",
        packId === "login" ? "login_screen" : "mainpanel"
      );
    }
    mediaLoadUiPack("lobby", packId);
  }

  function setUiGroup(area, grp) {
    if (area === "battle") battleState.group = grp;
    else mediaState.lobbyGroup = grp;
    mediaLoadUiPack(area, area === "battle" ? "battle" : mediaState.lobbyPack);
  }

  async function mediaLoadUiPack(area, packId) {
    const qEl = document.getElementById(area === "battle" ? "bat-ui-search" : "lob-ui-search");
    const grpBox = document.getElementById(area === "battle" ? "bat-ui-groups" : "lob-ui-groups");
    const quickBox = document.getElementById(area === "battle" ? "bat-ui-quick" : "lob-ui-quick");
    const grid = document.getElementById(area === "battle" ? "bat-ui-grid" : "lob-ui-grid");
    const cntEl = document.getElementById(area === "battle" ? "bat-ui-count" : "lob-ui-count");
    if (!grid) return;

    const curGrp = area === "battle" ? battleState.group : mediaState.lobbyGroup;
    try {
      const data = await api("media_ui_inspect", {
        pack_id: packId,
        query: qEl ? qEl.value.trim() : "",
        group: curGrp,
      });
      if (cntEl) cntEl.textContent = `共 ${data.total} 个部件 · 当前显示 ${data.items.length} / ${data.matched}`;
      if (grpBox) {
        const allBtn = `<button class="btn btn-sm ${curGrp === "" ? "btn-primary" : ""}" onclick="extStudios.setUiGroup('${area}','')">全部 (${data.total})</button>`;
        grpBox.innerHTML =
          allBtn +
          (data.groups || [])
            .map(
              (g) =>
                `<button class="btn btn-sm ${curGrp === g.name ? "btn-primary" : ""}" onclick="extStudios.setUiGroup('${area}','${esc(g.name)}')">${esc(g.name)} (${g.count})</button>`
            )
            .join("");
      }
      if (quickBox) {
        const qItems = data.quick_items || [];
        if (!qItems.length) {
          quickBox.innerHTML = "";
        } else {
          quickBox.innerHTML = qItems
            .map((it) => {
              const url = `/api/media/ui_item/${encodeURIComponent(packId)}/${encodeURIComponent(it.item)}?v=${_verBump}`;
              return `
              <div class="card" style="padding:10px;margin:0;background:var(--bg)">
                <div style="height:88px;border-radius:8px;background:rgba(15,23,42,0.55);display:grid;place-items:center;margin-bottom:7px;overflow:hidden;border:1px solid var(--border)">
                  <img src="${url}" style="max-width:100%;max-height:84px;object-fit:contain" loading="lazy" />
                </div>
                <div style="font-weight:700;font-size:12.5px">${esc(it.label)} ${it.modified ? `<span class="tag tag-teal" style="font-size:10px">已改</span>` : ""}</div>
                <div style="font-size:11px;color:var(--text-sec);margin:2px 0 7px">${esc(it.desc)} · ${it.width}×${it.height}</div>
                <div class="row" style="gap:5px">
                  <button class="btn btn-sm btn-primary" style="flex:1;justify-content:center" onclick="extStudios.replaceUiItem('${esc(area)}','${esc(packId)}','${esc(it.item)}', this)">🖼️ 替换</button>
                  <button class="btn btn-sm" onclick="extStudios.exportUiItem('${esc(packId)}','${esc(it.item)}', this)">⬇️</button>
                  ${it.modified ? `<button class="btn btn-sm btn-danger" onclick="extStudios.mediaRestoreOne('ui_${esc(packId)}_${esc(it.item)}', this)">↩️</button>` : ""}
                </div>
              </div>`;
            })
            .join("");
        }
      }

      grid.innerHTML = (data.items || [])
        .map((it) => {
          const url = `/api/media/ui_item/${encodeURIComponent(packId)}/${encodeURIComponent(it.item)}?v=${_verBump}`;
          return `
          <div class="card" style="padding:9px;margin:0;background:var(--bg)">
            <div style="height:74px;border-radius:8px;background:rgba(15,23,42,0.55);display:grid;place-items:center;margin-bottom:6px;overflow:hidden;border:1px solid var(--border)">
              <img src="${url}" style="max-width:100%;max-height:70px;object-fit:contain" loading="lazy" />
            </div>
            <div style="font-size:12px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis" title="${esc(it.item)}">${esc(it.item)}</div>
            <div style="font-size:10.5px;color:var(--text-muted);margin:2px 0 6px">${it.width}×${it.height} · ${esc(it.group)} ${it.modified ? `<span style="color:var(--teal);font-weight:700">· 已改</span>` : ""}</div>
            <div class="row" style="gap:4px">
              <button class="btn btn-sm btn-primary" style="flex:1;justify-content:center;padding:3px 6px" onclick="extStudios.replaceUiItem('${esc(area)}','${esc(packId)}','${esc(it.item)}', this)">🖼️ 换</button>
              <button class="btn btn-sm" style="padding:3px 6px" onclick="extStudios.exportUiItem('${esc(packId)}','${esc(it.item)}', this)" title="导出原图">⬇️</button>
              ${it.modified ? `<button class="btn btn-sm btn-danger" style="padding:3px 6px" onclick="extStudios.mediaRestoreOne('ui_${esc(packId)}_${esc(it.item)}', this)" title="还原">↩️</button>` : ""}
            </div>
          </div>`;
        })
        .join("");
    } catch (e) {
      grid.innerHTML = `<div class="muted" style="color:var(--danger);padding:16px">加载失败：${esc(e.message)}</div>`;
    }
  }

  async function replaceUiItem(area, packId, item, btn) {
    try {
      const picked = await window.StudioUpload.pickAndEditImage({
        title: `🧩 替换界面 UI 部件 (${item})`,
        refImageUrl: `/api/media/ui_item/${encodeURIComponent(packId)}/${encodeURIComponent(item)}?v=${_verBump}`,
        refLabel: `UI 部件 ${item}`,
        defaultFit: "contain",
        defaultGhost: true,
      });
      if (!picked || !picked.path) return;
      const p = picked.path;
      await withBusy(btn, `正在回填界面部件 ${item}...`, async () => {
        const r = await api("media_ui_replace", { pack_id: packId, item, image_path: p, fit_mode: "stretch" });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(`部件 ${item} 替换成功，重启游戏生效！`, "ok");
        await mediaLoadUiPack(area, packId);
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function exportUiItem(packId, item, btn) {
    try {
      await withBusy(btn, `正在导出部件 ${item}...`, async () => {
        const r = await api("media_ui_export", { pack_id: packId, item });
        toast(`已导出部件原图：${r.path}`, "ok");
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function mediaReloadEntries(entryIds, btn) {
    try {
      const ids = Array.isArray(entryIds) ? entryIds : entryIds ? [entryIds] : [];
      await withBusy(btn, "正在重新生效...", async () => {
        const r = await api("media_reload", { entry_ids: ids });
        bumpVer();
        if (r.state) renderState(r.state);
        const res = r.result || {};
        if ((res.failed || []).length) {
          toast(`已重生效 ${res.reloaded || 0} 项，失败 ${res.failed.length} 项：${res.failed[0]}`, "err");
        } else {
          toast(`已重新生效 ${res.reloaded || 0} 项影音/界面定制！`, "ok");
        }
        if (document.getElementById("page-mediaui")?.classList.contains("active")) {
          mediaSetSub(mediaState.sub);
        }
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function mediaRestoreOne(entryId, btn) {
    try {
      await withBusy(btn, entryId ? "正在精准还原该项定制..." : "正在还原全部影音与界面定制...", async () => {
        const r = await api("media_restore", { entry_id: entryId || null });
        bumpVer();
        if (r.state) renderState(r.state);
        toast(entryId ? "已精准还原该项定制修改！" : "已一键还原全部影音与界面定制！", "ok");
        if (document.getElementById("page-mediaui")?.classList.contains("active")) {
          mediaSetSub(mediaState.sub);
        }
        if (document.getElementById("page-battleui")?.classList.contains("active")) {
          if (battleState.sub === "main") {
            await battleLoadSceneBg();
            await mediaLoadUiPack("battle", "battle");
          } else if (battleState.sub === "pettype") {
            await ptPageLoad(true);
          } else {
            await bfxLoad(false);
          }
        }
        if (window.tier2Studio) window.tier2Studio.refreshActiveIfOpen();
        if (window.uiVisualComposer) window.uiVisualComposer.refreshAllMounted();
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  // =========================================================================
  // 4. UNIFIED ACTIVE LIST RENDERER (in `page-active`)
  // =========================================================================
  function renderActiveEntries(mmEntries, mediaEntries, paEntries, brState) {
    const box = document.getElementById("ext-active-list-main");
    const tag = document.getElementById("ext-active-count-tag");
    const allMm = mmEntries || [];
    const allMed = mediaEntries || [];
    const allPa = paEntries || [];
    const brActive = !!(brState && brState.active);
    const total = allMm.length + allMed.length + allPa.length + (brActive ? 1 : 0);
    if (tag) tag.textContent = `${total} 项`;
    if (!box) return;
    if (!total) {
      box.innerHTML = `<div class="muted" style="font-size:12.5px">暂无生效的刻印、名片/立绘或影音界面自定义项。</div>`;
      return;
    }
    const rows = [];
    for (const e of allMm) {
      let title = "";
      let badge = "刻印";
      if (e.kind === "mintmark_icon") {
        badge = "刻印贴图";
        title = `#${e.mark_id} ${e.mark_name || ""} ← ${e.source_desc || ""}`;
      } else if (e.kind === "mintmark_rarity") {
        badge = "刻印品质";
        title = `#${e.mark_id} ${e.mark_name || ""} → ${e.rarity_label || e.new_rarity}`;
      } else if (e.kind === "mintmark_frame") {
        badge = "品质底框";
        title = `${e.frame_label || e.sprite} ← ${e.source_desc || ""}`;
      }
      rows.push(`
        <div class="row" style="justify-content:space-between;padding:7px 10px;border-radius:8px;background:var(--bg);border:1px solid var(--border);margin-bottom:6px;gap:8px">
          <div class="row" style="gap:7px;flex-wrap:wrap;min-width:0">
            <span class="tag tag-teal" style="font-size:10.5px">${badge}</span>
            <span style="font-size:12.5px;font-weight:600">${esc(title)}</span>
          </div>
          <button class="btn btn-sm btn-danger" onclick="extStudios.mmRestoreOne('${esc(e.id)}', this)">↩️ 还原</button>
        </div>`);
    }
    for (const e of allMed) {
      const uiPackBadge = {
        battle: "对战UI",
        headframe: "专属头像框",
        signbuff: "专属印记/BUFF",
        buff: "常规BUFF",
        abnormal: "异常状态",
        bosseffect: "BOSS特性",
        ability: "能力强弱化",
        peak_first: "巅峰首页UI",
        peak_bp: "巅峰禁选BP",
        petbag_main: "精灵背包UI",
        petbag_modules: "背包模块UI",
        fitment: "基地家具",
        scene_fx: "地图脚印拖尾",
        chat_bubble: "聊天气泡",
      };
      const badgeMap = {
        startup_video: "首页视频",
        startup_image: "启动/加载图",
        lobby_bg: "主页动态背景",
        lobby_bg_video: "主页视频壁纸",
        game_bgm: "游戏BGM",
        game_sfx: "系统/战斗音效",
        standalone_bg: e.category === "room_bg" ? "基地小屋壁纸" : "巅峰全景背景",
        battle_scene_bg: "实机对战背景",
        ui_canvas_sprite: "界面实机拼图",
        ui_any_sprite: "✨ AI 万能贴图",
        ui_sprite: uiPackBadge[e.pack_id] || "大厅/登录UI",
      };
      const badge = badgeMap[e.kind] || "界面定制";
      const isOverwritten = e.live === false;
      const liveTag = isOverwritten
        ? `<span class="tag" style="font-size:10px;background:rgba(245,158,11,0.18);color:#fbbf24;border-color:rgba(245,158,11,0.45)">⚠️ 已被官服覆盖</span>`
        : `<span class="tag tag-ok" style="font-size:10px">🟢 已生效</span>`;
      rows.push(`
        <div class="row" style="justify-content:space-between;padding:7px 10px;border-radius:8px;background:var(--bg);border:1px solid ${isOverwritten ? "rgba(245,158,11,0.45)" : "var(--border)"};margin-bottom:6px;gap:8px">
          <div class="row" style="gap:7px;flex-wrap:wrap;min-width:0">
            <span class="tag" style="font-size:10.5px">${badge}</span>
            ${liveTag}
            <span style="font-size:12.5px;font-weight:600">${esc(e.label || e.id)} ← ${esc(e.source_desc || "")}</span>
          </div>
          <div class="row" style="gap:5px;flex-shrink:0">
            ${isOverwritten && e.can_reload ? `<button class="btn btn-sm btn-primary" onclick="extStudios.mediaReloadEntries(['${esc(e.id)}'], this)">🔄 重生效</button>` : ""}
            <button class="btn btn-sm btn-danger" onclick="extStudios.mediaRestoreOne('${esc(e.id)}', this)">${isOverwritten ? "🗑️ 清除记录" : "↩️ 还原"}</button>
          </div>
        </div>`);
    }
    const paBadgeMap = {
      namecard: "个人名片",
      avatar_head: "玩家头像",
      avatar_frame: "玩家头像框",
      pet_half: "精灵半身像",
      pet_body: "精灵全身立绘",
    };
    for (const e of allPa) {
      const badge = paBadgeMap[e.kind] || "名片/立绘";
      rows.push(`
        <div class="row" style="justify-content:space-between;padding:7px 10px;border-radius:8px;background:var(--bg);border:1px solid var(--border);margin-bottom:6px;gap:8px">
          <div class="row" style="gap:7px;flex-wrap:wrap;min-width:0">
            <span class="tag tag-teal" style="font-size:10.5px">${badge}</span>
            <span style="font-size:12.5px;font-weight:600">${esc(e.label || e.id)} ← ${esc(e.source_desc || "")}</span>
          </div>
          <button class="btn btn-sm btn-danger" onclick="profileRadarStudio.paRestoreEntry('${esc(e.id)}', this)">↩️ 还原</button>
        </div>`);
    }
    if (brActive) {
      const brLay = brState.layout || {};
      const brTitle = `${brLay.name || "自定义 6 槽战斗结算"}` + (brLay.overlay_png_path ? "（含全屏透明前景 PNG）" : "");
      rows.push(`
        <div class="row" style="justify-content:space-between;padding:7px 10px;border-radius:8px;background:var(--bg);border:1px solid var(--border);margin-bottom:6px;gap:8px">
          <div class="row" style="gap:7px;flex-wrap:wrap;min-width:0">
            <span class="tag tag-teal" style="font-size:10.5px">战斗结算版式</span>
            <span style="font-size:12.5px;font-weight:600">${esc(brTitle)}</span>
          </div>
          <button class="btn btn-sm btn-danger" onclick="battleResultStudio.restoreOfficial(this)">↩️ 还原</button>
        </div>`);
    }
    box.innerHTML = rows.join("");
  }

  window.extStudios = {
    onMintmarkPageOpen: () => mmLoadCatalog(false),
    onMediaUiPageOpen: () => mediaSetSub(mediaState.sub),
    onBattleUiPageOpen: () => battleSetSub(battleState.sub),
    battleSetSub,
    bfxSetGeneralPack,
    bfxOnSearch,
    bfxPage,
    bfxLoad,
    bfxPreviewInBattle,
    bfxReplace,
    ptPageLoad,
    ptPageOnSearch,
    ptPageSetFilter,
    ptPreviewInBattle,
    ptReplaceIcon,
    battleOnSceneModeChange,
    battleRefreshScenePreview,
    battleFocusArenaPreview,
    battleLoadSceneBg,
    battleReplaceSceneBg,
    battleExportSceneBg,
    renderActiveEntries,
    mmSetSub,
    mmOnSearchInput,
    mmSetRarityFilter,
    mmToggleOnlyMod,
    mmSetTypeFilter,
    mmLoadCatalog,
    mmPage,
    mmToggleSelect,
    mmSelectVisible,
    mmClearSelect,
    mmOpenRarityModal,
    mmCloseRarityModal,
    mmConfirmRarityFromModal,
    mmApplyBatchRarity,
    mmReplaceIconFile,
    mmSwapIconPrompt,
    mmExportIcon,
    mmReplaceFrame,
    mmExportFrame,
    mmRestoreOne,
    mediaSetSub,
    mediaLoadStartup,
    mediaLoadLobbyBgs,
    mediaPlayLobbyBgBgm,
    mediaPickAndReplaceLobbyVideo,
    mediaReplaceLobbyBgCustom,
    mediaSwapLobbyBg,
    mediaExportLobbyBg,
    mediaPreviewStartupVideo,
    mediaPickAndReplaceStartupVideo,
    mediaReplaceStartupImg,
    mediaExportStartupImg,
    mediaBgmSearchInput,
    mediaBgmFilter,
    mediaLoadBgms,
    mediaPlayBgm,
    mediaExportBgm,
    mediaReplaceBgm,
    uiSearchInput,
    setLobbyPack,
    setUiGroup,
    replaceUiItem,
    exportUiItem,
    mediaReloadEntries,
    mediaRestoreOne,
  };

  // CRITICAL FIX: index.html inline script may finish initial refreshState() BEFORE ext_studios.js loads!
  // Immediately hydrate the "已生效 & 还原" list from window.STATE on script boot!
  if (window.STATE) {
    renderActiveEntries(
      window.STATE.mintmark_entries || [],
      window.STATE.media_ui_entries || [],
      window.STATE.profile_art_entries || [],
      window.STATE.battle_result_active || null
    );
  }
})();
