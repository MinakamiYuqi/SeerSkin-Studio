/* SeerSkin Studio v2.0 Unified Feature Studios (Profiles, Batch Import, Replay Analytics & Poster,
 * Weekly Digest Poster, Avatar Dressup/Suits/Mounts/NoNo, Parts Reference Map & Hot Reload) */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const _esc = (s) => (window.esc ? window.esc(s) : String(s ?? "").replace(/[&<>"']/g, (m) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m])));
  const _api = (m, p) => window.api(m, p || {});
  const _toast = (m, err) => (window.toast ? window.toast(m, !!err) : console.log(m));

  function _openLightbox(url, title) {
    if (window.profileRadarStudio && typeof window.profileRadarStudio.openLightbox === "function") {
      window.profileRadarStudio.openLightbox(url, title || "预览图");
      return;
    }
    const m = $("pa-lightbox-modal");
    const img = $("pa-lightbox-img");
    const t = $("pa-lightbox-title");
    if (m && img) {
      if (t) t.textContent = title || "高清预览";
      img.src = url;
      m.classList.add("open");
    } else {
      window.open(url, "_blank");
    }
  }

  /* =========================================================================
   * 1. Local Multi-Profile Switcher (本地多套整装方案一键秒切)
   * ========================================================================= */
  async function loadProfiles() {
    const box = $("v2-profiles-box");
    if (!box) return;
    try {
      const res = await _api("profiles_list");
      const off = res.official_slot || {};
      const list = res.profiles || [];
      let html = `
        <div class="list-item" style="border:1.5px solid ${off.is_active ? "var(--teal)" : "var(--border)"};background:${off.is_active ? "var(--teal-soft)" : "var(--bg-elev)"};margin-bottom:8px;">
          <div style="flex:1;min-width:180px;">
            <div style="font-weight:800;font-size:13.5px;">${_esc(off.icon || "🧼")} ${_esc(off.name || "纯净官版（一键清空）")}
              ${off.is_active ? '<span class="tag tag-teal" style="margin-left:6px">当前激活</span>' : '<span class="tag" style="margin-left:6px">内置槽位</span>'}
            </div>
            <div style="font-size:11.5px;color:var(--text-sec);margin-top:3px;">${_esc(off.note || "")}</div>
          </div>
          <button class="btn btn-sm btn-warn" onclick="V2Studio.switchProfile('${_esc(off.id)}', '纯净官版')">🧼 一键切回纯净官版</button>
        </div>
      `;
      if (!list.length) {
        html += `<div style="font-size:12px;color:var(--text-muted);padding:10px 4px;">暂无已保存的整装方案。先把喜欢的皮肤、背景、P5R 结算框和刻印调好，点击上方「💾 保存当前为新方案」，以后随时 1 秒整套切换！</div>`;
      } else {
        html += `<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(290px,1fr));gap:10px;">`;
        for (const p of list) {
          const kb = Math.max(1, Math.round((p.size_bytes || 0) / 1024));
          const activeCls = p.is_active ? "border:1.5px solid var(--accent);background:var(--accent-soft);" : "border:1px solid var(--border);background:var(--bg-elev);";
          const lines = (p.preview_lines || []).filter((l) => !/：0\s|：无|：否/.test(l)).slice(0, 4);
          html += `
            <div style="border-radius:12px;padding:12px;display:flex;flex-direction:column;gap:8px;${activeCls}">
              <div class="row" style="justify-content:space-between;align-items:flex-start;gap:6px;">
                <div style="min-width:0;flex:1;">
                  <div style="font-weight:800;font-size:13.5px;word-break:break-word;">${_esc(p.icon || "🎭")} ${_esc(p.name)}
                    ${p.is_active ? '<span class="tag tag-ok" style="margin-left:4px">当前方案</span>' : ""}
                  </div>
                  <div style="font-size:11px;color:var(--text-muted);margin-top:2px;">共 ${p.total_items || 0} 项 · ${kb} KB · 更新于 ${_esc(p.updated_at || p.created_at || "")}</div>
                </div>
              </div>
              ${p.note ? `<div style="font-size:11.5px;color:var(--text-sec);line-height:1.45;">${_esc(p.note)}</div>` : ""}
              ${lines.length ? `<div style="font-size:11px;color:var(--text-sec);display:flex;flex-wrap:wrap;gap:4px;">${lines.map((l) => `<span class="tag">${_esc(l)}</span>`).join("")}</div>` : `<div style="font-size:11px;color:var(--text-muted);">空白方案</div>`}
              <div class="row" style="gap:6px;margin-top:auto;flex-wrap:wrap;">
                <button class="btn btn-sm btn-primary" onclick="V2Studio.switchProfile('${_esc(p.id)}', '${_esc(p.name)}')">⚡ 一键切换</button>
                <button class="btn btn-sm" onclick="V2Studio.overwriteProfile('${_esc(p.id)}', '${_esc(p.name)}')">🔄 覆盖保存</button>
                <button class="btn btn-sm" onclick="V2Studio.renameProfile('${_esc(p.id)}', '${_esc(p.name)}', '${_esc(p.note || "")}')">✏️ 改名</button>
                <a class="btn btn-sm" href="/api/profile/download/${encodeURIComponent(p.id)}" download="${_esc(p.name)}.seerskin">📤 导出</a>
                <button class="btn btn-sm btn-danger" onclick="V2Studio.deleteProfile('${_esc(p.id)}', '${_esc(p.name)}')">🗑️</button>
              </div>
            </div>
          `;
        }
        html += `</div>`;
      }
      box.innerHTML = html;
    } catch (e) {
      box.innerHTML = `<div style="font-size:12px;color:var(--danger);">加载整装方案失败：${_esc(e.message)}</div>`;
    }
  }

  async function saveCurrentProfile() {
    const nameEl = $("v2-prof-name");
    const noteEl = $("v2-prof-note");
    const iconEl = $("v2-prof-icon");
    const name = (nameEl && nameEl.value || "").trim();
    if (!name) return _toast("请先输入整装方案名称（如：整活奶龙套）", true);
    try {
      const res = await _api("profile_save", {
        name,
        note: (noteEl && noteEl.value || "").trim(),
        icon: (iconEl && iconEl.value || "🎭").trim() || "🎭",
      });
      if (nameEl) nameEl.value = "";
      if (noteEl) noteEl.value = "";
      _toast(res.warning ? `${res.message}（${res.warning}）` : res.message);
      await loadProfiles();
    } catch (e) {
      _toast("保存方案失败：" + e.message, true);
    }
  }

  async function importProfileFromFile() {
    try {
      const picked = await window.StudioUpload.pickFile({
        title: "导入 .seerskin 整装方案到方案库",
        desc: "选择本地或好友分享的 .seerskin 主题包，导入后可随时一键切换",
        kind: "seerskin",
        accept: ".seerskin,.zip",
      });
      if (!picked || !picked.path) return;
      const res = await _api("profile_import", { path: picked.path });
      _toast(res.message || "已导入方案库");
      await loadProfiles();
    } catch (e) {
      if (e && e.message !== "cancelled") _toast("导入方案失败：" + e.message, true);
    }
  }

  async function switchProfile(profileId, name) {
    if (!confirm(`确定一键切换到「${name}」吗？\n\n软件将先自动清空还原旧修改，再完整应用目标方案（请确保游戏未运行）。`)) return;
    _toast(`正在切换至「${name}」，请稍候…`);
    try {
      const res = await _api("profile_switch", { profile_id: profileId, clean_first: true });
      if (res.state && window.renderState) window.renderState(res.state);
      _toast(res.message || `已切换至「${name}」`);
      await loadProfiles();
    } catch (e) {
      _toast("切换方案失败：" + e.message, true);
    }
  }

  async function overwriteProfile(profileId, name) {
    if (!confirm(`确定用当前生效的换肤配置覆盖更新方案「${name}」吗？`)) return;
    try {
      const res = await _api("profile_save", { name, overwrite_id: profileId });
      _toast(res.message || "已覆盖更新");
      await loadProfiles();
    } catch (e) {
      _toast("覆盖保存失败：" + e.message, true);
    }
  }

  async function renameProfile(profileId, oldName, oldNote) {
    const newName = prompt("请输入新的方案名称：", oldName || "");
    if (!newName || !newName.trim()) return;
    const newNote = prompt("请输入方案备注（可留空）：", oldNote || "");
    try {
      const res = await _api("profile_update", {
        profile_id: profileId,
        name: newName.trim(),
        note: newNote === null ? oldNote : newNote.trim(),
      });
      _toast(res.message || "已更新方案信息");
      await loadProfiles();
    } catch (e) {
      _toast("更新失败：" + e.message, true);
    }
  }

  async function deleteProfile(profileId, name) {
    if (!confirm(`确定删除本地整装方案「${name}」吗？（不会影响当前游戏内已生效的皮肤）`)) return;
    try {
      const res = await _api("profile_delete", { profile_id: profileId });
      _toast(res.message || "已删除");
      await loadProfiles();
    } catch (e) {
      _toast("删除失败：" + e.message, true);
    }
  }

  /* =========================================================================
   * 2. Batch Folder Image Import Modal (按文件名一键批量替换散装图包)
   * ========================================================================= */
  let _batchModalReady = false;
  let _batchState = { targetKind: "pet_type", packId: "", folderPath: "", preview: null };

  function _ensureBatchModal() {
    if (_batchModalReady && $("v2-batch-modal")) return;
    const div = document.createElement("div");
    div.id = "v2-batch-modal";
    div.className = "modal-backdrop";
    div.innerHTML = `
      <div class="modal-box" style="width:min(860px, 95vw); max-height:90vh;">
        <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:10px;">
          <div>
            <div id="v2-batch-title" style="font-size:16px;font-weight:800;">📂 一键批量替换散装图包</div>
            <div id="v2-batch-hint" style="font-size:12px;color:var(--text-sec);margin-top:2px;">选择包含多张 PNG/JPG/WebP 图片的文件夹，自动按文件名或中文名匹配目标槽位，单包一次极速写入！</div>
          </div>
          <button class="btn btn-sm" onclick="V2Studio.closeBatchModal()">✕ 关闭</button>
        </div>
        <div class="row" style="gap:8px;margin-bottom:10px;flex-wrap:wrap;">
          <input id="v2-batch-folder" class="input" style="flex:1;min-width:240px;" placeholder="请选择或粘贴散装图包文件夹路径…" />
          <button class="btn btn-primary btn-sm" onclick="V2Studio.pickBatchFolder()">📁 选择文件夹</button>
          <button class="btn btn-sm" onclick="V2Studio.scanBatchFolder()">🔍 扫描匹配</button>
          <select id="v2-batch-fit" class="input" style="width:auto;">
            <option value="contain">等比完整适应 (contain)</option>
            <option value="stretch">拉伸铺满原槽 (stretch)</option>
            <option value="cover">居中裁切铺满 (cover)</option>
          </select>
        </div>
        <div id="v2-batch-summary" style="font-size:12.5px;color:var(--text-sec);margin-bottom:8px;">尚未扫描文件夹。</div>
        <div id="v2-batch-list" style="max-height:46vh;overflow-y:auto;border:1px solid var(--border);border-radius:10px;padding:8px;background:var(--bg-elev);"></div>
        <div class="row" style="justify-content:flex-end;gap:8px;margin-top:12px;">
          <button class="btn btn-sm" onclick="V2Studio.closeBatchModal()">取消</button>
          <button class="btn btn-teal" id="v2-batch-apply-btn" disabled onclick="V2Studio.applyBatchFolder()">🚀 一键批量写入全部已匹配项</button>
        </div>
      </div>
    `;
    document.body.appendChild(div);
    div.addEventListener("click", (e) => { if (e.target === div) closeBatchModal(); });
    _batchModalReady = true;
  }

  function openBatchModal(targetKind, packId) {
    _ensureBatchModal();
    _batchState = { targetKind: targetKind || "pet_type", packId: packId || "", folderPath: "", preview: null };
    const titles = {
      pet_type: "📂 批量替换 · 属性图标 (142 款)",
      emoticon: "📂 批量替换 · 游戏表情包 (81+ 款)",
      headframe: "📂 批量替换 · 专属战斗头像框 (214+ 款)",
      signbuff: "📂 批量替换 · 战斗印记 / BUFF 图标",
      mintmark: "📂 批量替换 · 刻印图标 (3800+ 枚)",
      ui_pack: `📂 批量替换 · UI 图集包 (${packId || "battle"})`,
    };
    const hints = {
      pet_type: "命名示例：1.png、72.png 或 草.png、圣灵自然.png（自动识别编号与中文属性名）",
      emoticon: "命名示例：表情 ID.png 或 表情中文名.png（先点「全部导出 PNG」拿标准命名模板最省事！）",
      headframe: "命名示例：精灵 ID.png（如 5000.png）或 精灵名.png 或 原贴图名.png",
      signbuff: "命名示例：原印记编号.png 或 原贴图名.png",
      mintmark: "命名示例：刻印 ID.png（如 40001.png）或 刻印中文名.png",
      ui_pack: "命名示例：与该 UI 图集包原始贴图名一致（不含扩展名，大小写不敏感）",
    };
    $("v2-batch-title").textContent = titles[_batchState.targetKind] || "📂 一键批量替换散装图包";
    $("v2-batch-hint").textContent = hints[_batchState.targetKind] || "";
    $("v2-batch-folder").value = "";
    $("v2-batch-summary").textContent = "请选择包含散装图片的文件夹，系统将自动扫描并预览匹配结果。";
    $("v2-batch-list").innerHTML = `<div style="padding:20px;text-align:center;color:var(--text-muted);font-size:12px;">等待选择文件夹…</div>`;
    $("v2-batch-apply-btn").disabled = true;
    $("v2-batch-modal").classList.add("open");
  }

  function closeBatchModal() {
    const m = $("v2-batch-modal");
    if (m) m.classList.remove("open");
  }

  async function pickBatchFolder() {
    try {
      const res = await _api("browse_folder", { title: "选择散装图包所在文件夹" });
      if (res && res.path) {
        $("v2-batch-folder").value = res.path;
        await scanBatchFolder();
      }
    } catch (e) {
      _toast("打开目录选择失败：" + e.message, true);
    }
  }

  async function scanBatchFolder() {
    const folder = ($("v2-batch-folder").value || "").trim();
    if (!folder) return _toast("请先选择或填写文件夹路径", true);
    const listEl = $("v2-batch-list");
    const sumEl = $("v2-batch-summary");
    const btn = $("v2-batch-apply-btn");
    sumEl.textContent = "⏳ 正在扫描并比对槽位…";
    listEl.innerHTML = "";
    btn.disabled = true;
    try {
      const res = await _api("batch_import_preview", {
        target_kind: _batchState.targetKind,
        pack_id: _batchState.packId,
        folder_path: folder,
      });
      _batchState.folderPath = folder;
      _batchState.preview = res;
      sumEl.innerHTML = `共扫描 <b>${res.total_files}</b> 张图片 → <span style="color:var(--ok);font-weight:800;">成功匹配 ${res.matched_count} 项</span>，未匹配 ${res.unmatched_count} 项（目标库共 ${res.catalog_size} 槽位）。`;
      let html = "";
      if (res.matched && res.matched.length) {
        html += `<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:6px;">`;
        for (const m of res.matched) {
          html += `
            <div style="display:flex;align-items:center;gap:8px;padding:6px 8px;border:1px solid var(--border);border-radius:8px;background:var(--bg-card);">
              ${m.preview_url ? `<img src="${_esc(m.preview_url)}" style="width:36px;height:36px;object-fit:contain;border-radius:6px;background:rgba(0,0,0,0.25);flex-shrink:0;" onerror="this.style.display='none'" />` : ""}
              <div style="min-width:0;flex:1;">
                <div style="font-size:12px;font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${_esc(m.filename)}">${_esc(m.filename)}</div>
                <div style="font-size:11px;color:var(--teal);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">→ ${_esc(m.target_label)}</div>
                <div style="font-size:10.5px;color:var(--text-muted);">${m.src_w}×${m.src_h}${m.target_w ? ` (原 ${m.target_w}×${m.target_h})` : ""}</div>
              </div>
            </div>
          `;
        }
        html += `</div>`;
        btn.disabled = false;
        btn.textContent = `🚀 一键批量写入全部 ${res.matched.length} 项`;
      } else {
        html += `<div style="padding:16px;text-align:center;color:var(--warn);font-size:12.5px;">未匹配到任何目标槽位，请检查图片命名是否与目标 ID / 名称对应。</div>`;
      }
      if (res.unmatched && res.unmatched.length) {
        html += `<details style="margin-top:10px;font-size:11.5px;color:var(--text-muted);"><summary style="cursor:pointer;">查看未匹配文件（${res.unmatched_count} 项）</summary><div style="margin-top:6px;display:flex;flex-wrap:wrap;gap:5px;">${res.unmatched.map((u) => `<span class="tag">${_esc(u.filename)} (${_esc(u.reason)})</span>`).join("")}</div></details>`;
      }
      listEl.innerHTML = html;
    } catch (e) {
      sumEl.innerHTML = `<span style="color:var(--danger);">扫描失败：${_esc(e.message)}</span>`;
    }
  }

  async function applyBatchFolder() {
    if (!_batchState.preview || !_batchState.preview.matched_count) return;
    const btn = $("v2-batch-apply-btn");
    const fitMode = ($("v2-batch-fit") && $("v2-batch-fit").value) || "contain";
    btn.disabled = true;
    btn.textContent = "⏳ 正在极速打包写入…";
    try {
      const res = await _api("batch_import_apply", {
        target_kind: _batchState.targetKind,
        pack_id: _batchState.packId,
        folder_path: _batchState.folderPath,
        fit_mode: fitMode,
      });
      if (res.state && window.renderState) window.renderState(res.state);
      _toast(res.message || `已批量替换 ${res.applied_count} 项！`);
      closeBatchModal();
    } catch (e) {
      _toast("批量写入失败：" + e.message, true);
      btn.disabled = false;
      btn.textContent = `🚀 一键批量写入全部 ${_batchState.preview.matched_count} 项`;
    }
  }

  /* =========================================================================
   * 3. Replay Personal Analytics Dashboard & Battle Report Poster PNG
   * ========================================================================= */
  function switchReplaySubtab(tab) {
    const tList = $("rp-subtab-list");
    const tStat = $("rp-subtab-analytics");
    const pList = $("rp-pane-main-list");
    const pStat = $("rp-pane-main-analytics");
    if (tList) tList.classList.toggle("active", tab === "list");
    if (tStat) tStat.classList.toggle("active", tab === "analytics");
    if (pList) pList.style.display = tab === "list" ? "" : "none";
    if (pStat) pStat.style.display = tab === "analytics" ? "" : "none";
    if (tab === "analytics") loadReplayAnalytics();
  }

  async function loadReplayAnalytics(focusUid) {
    const box = $("v2-replay-analytics-box");
    if (!box) return;
    box.innerHTML = `<div style="padding:24px;text-align:center;color:var(--text-sec);">⏳ 正在离线分析本地已留档巅峰对局数据…</div>`;
    try {
      const d = await _api("replay_analytics", { focus_uid: focusUid ? Number(focusUid) : 0 });
      if (!d || !d.total_matches) {
        box.innerHTML = `<div class="card" style="text-align:center;padding:28px;color:var(--text-sec);">本地尚无已留档的巅峰对局回放。<br/>去游戏里点一下任意战绩「回放」（后台静默蹲守会自动留档）或用分享码导入后，这里会自动生成你的个人巅峰数据看板！</div>`;
        return;
      }
      const players = d.players || [];
      const playerOpts = players
        .map((p) => `<option value="${p.uid}" ${Number(p.uid) === Number(d.focus_uid) ? "selected" : ""}>${_esc(p.nick || "UID " + p.uid)} (UID ${p.uid} · ${p.matches}场)</option>`)
        .join("");
      const hs = d.host_stats || {};
      const cs = d.challenger_stats || {};
      const er = d.end_reasons || {};

      let html = `
        <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:12px;flex-wrap:wrap;gap:8px;">
          <div class="row" style="gap:8px;align-items:center;">
            <span style="font-size:12.5px;font-weight:700;color:var(--text-sec);">主视角账号：</span>
            <select class="input" style="width:auto;" onchange="V2Studio.loadReplayAnalytics(this.value)">${playerOpts}</select>
          </div>
          <button class="btn btn-sm" onclick="V2Studio.loadReplayAnalytics(${Number(d.focus_uid || 0)})">🔄 重新统计</button>
        </div>

        <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(175px,1fr));gap:10px;margin-bottom:14px;">
          <div class="card" style="margin:0;padding:14px;">
            <div style="font-size:11.5px;color:var(--text-muted);">已统计对局 / 总胜率</div>
            <div style="font-size:24px;font-weight:900;color:var(--teal);margin-top:4px;">${d.win_rate}%</div>
            <div style="font-size:11.5px;color:var(--text-sec);margin-top:2px;">共 ${d.total_matches} 场 · ${d.wins} 胜 ${d.losses} 负${d.unknown ? ` · ${d.unknown} 未决` : ""}</div>
          </div>
          <div class="card" style="margin:0;padding:14px;">
            <div style="font-size:11.5px;color:var(--text-muted);">🚩 房主（1P）胜率</div>
            <div style="font-size:22px;font-weight:900;color:var(--accent);margin-top:4px;">${hs.win_rate ?? 0}%</div>
            <div style="font-size:11.5px;color:var(--text-sec);margin-top:2px;">${hs.wins || 0} 胜 ${hs.losses || 0} 负（共 ${hs.matches || 0} 场）</div>
          </div>
          <div class="card" style="margin:0;padding:14px;">
            <div style="font-size:11.5px;color:var(--text-muted);">⚔️ 挑战方（2P）胜率</div>
            <div style="font-size:22px;font-weight:900;color:var(--amber);margin-top:4px;">${cs.win_rate ?? 0}%</div>
            <div style="font-size:11.5px;color:var(--text-sec);margin-top:2px;">${cs.wins || 0} 胜 ${cs.losses || 0} 负（共 ${cs.matches || 0} 场）</div>
          </div>
          <div class="card" style="margin:0;padding:14px;">
            <div style="font-size:11.5px;color:var(--text-muted);">平均回合 & 结算方式</div>
            <div style="font-size:22px;font-weight:900;color:var(--text);margin-top:4px;">${d.avg_rounds || 0} 回合</div>
            <div style="font-size:11px;color:var(--text-sec);margin-top:2px;">完胜 ${er.full_ko || 0} · 认输 ${er.surrender || 0} · 50回 ${er.round_limit || 0}</div>
          </div>
        </div>
      `;

      // Recent form bar
      const form = d.recent_form || [];
      if (form.length) {
        html += `<div class="card" style="margin-bottom:14px;padding:12px 14px;">
          <div style="font-size:12.5px;font-weight:800;margin-bottom:8px;">📈 近期战绩走势（最近 ${form.length} 场，点击直达战报）</div>
          <div style="display:flex;flex-wrap:wrap;gap:6px;">`;
        for (const f of form) {
          const col = f.result === "win" ? "background:rgba(16,185,129,0.2);border-color:rgba(16,185,129,0.6);color:#34d399;"
            : f.result === "loss" ? "background:rgba(239,68,68,0.18);border-color:rgba(239,68,68,0.55);color:#f87171;"
            : "background:var(--bg-elev);border-color:var(--border);color:var(--text-sec);";
          const txt = f.result === "win" ? "胜" : f.result === "loss" ? "负" : "平";
          html += `<button class="btn btn-sm" style="${col}font-weight:800;" title="${_esc(f.time_str)} vs ${_esc(f.opp_nick)} (${f.opp_stars}星) · ${f.score_text}" onclick="replayThemeStudio.openDetail('${_esc(f.key)}')">${txt} ${_esc(f.score_text || "")}</button>`;
        }
        html += `</div></div>`;
      }

      // MVP Pet Table
      const mvps = d.my_pet_mvp || [];
      html += `<div class="card" style="margin-bottom:14px;">
        <div style="font-size:13.5px;font-weight:800;margin-bottom:10px;">🏆 我方出战精灵 MVP 排行榜（Top ${mvps.length}）</div>
        <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(265px,1fr));gap:8px;">`;
      for (const p of mvps) {
        html += `
          <div style="display:flex;align-items:center;gap:10px;padding:9px 10px;border:1px solid var(--border);border-radius:10px;background:var(--bg-elev);">
            <img src="/api/head/${p.pid}?fallback=thumb" style="width:44px;height:44px;border-radius:9px;object-fit:cover;background:#0f172a;flex-shrink:0;" />
            <div style="min-width:0;flex:1;">
              <div style="font-weight:800;font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${_esc(p.name)} <span style="font-size:11px;color:var(--text-muted);font-weight:500;">#${p.pid}</span></div>
              <div style="font-size:11.5px;color:var(--text-sec);margin-top:2px;">出场 <b>${p.picks}</b> · 胜率 <b style="color:var(--teal);">${p.win_rate}%</b> · 存活 ${p.survive_rate}%</div>
              <div style="font-size:11px;color:var(--amber);margin-top:1px;">🗡️ 总击杀 ${p.kills}（场均 ${p.avg_kills}）</div>
            </div>
          </div>
        `;
      }
      html += `</div></div>`;

      // Bans & Frequent opponents
      html += `<div class="grid-2" style="gap:12px;">
        <div class="card" style="margin:0;">
          <div style="font-size:13px;font-weight:800;margin-bottom:8px;">🚫 最常被对手禁用的我方精灵</div>
          <div style="display:flex;flex-wrap:wrap;gap:6px;">
            ${(d.my_most_banned || []).map((b) => `<span class="tag tag-warn" style="display:inline-flex;align-items:center;gap:5px;padding:4px 8px;"><img src="/api/head/${b.pid}?fallback=thumb" style="width:20px;height:20px;border-radius:4px;" />${_esc(b.name)} ×${b.count}</span>`).join("") || `<span style="font-size:12px;color:var(--text-muted);">暂无数据</span>`}
          </div>
          <div style="font-size:13px;font-weight:800;margin:12px 0 8px;">🔒 我方最常禁用的对手精灵</div>
          <div style="display:flex;flex-wrap:wrap;gap:6px;">
            ${(d.opp_most_banned || []).map((b) => `<span class="tag" style="display:inline-flex;align-items:center;gap:5px;padding:4px 8px;"><img src="/api/head/${b.pid}?fallback=thumb" style="width:20px;height:20px;border-radius:4px;" />${_esc(b.name)} ×${b.count}</span>`).join("") || `<span style="font-size:12px;color:var(--text-muted);">暂无数据</span>`}
          </div>
        </div>
        <div class="card" style="margin:0;">
          <div style="font-size:13px;font-weight:800;margin-bottom:8px;">👾 高频遭遇对手精灵 & 我方对阵胜率</div>
          <div style="display:flex;flex-direction:column;gap:6px;">
            ${(d.opp_frequent_pets || []).slice(0, 8).map((o) => `
              <div class="row" style="justify-content:space-between;align-items:center;padding:5px 8px;border-radius:8px;background:var(--bg-elev);">
                <div class="row" style="gap:7px;align-items:center;">
                  <img src="/api/head/${o.pid}?fallback=thumb" style="width:26px;height:26px;border-radius:6px;" />
                  <span style="font-size:12.5px;font-weight:700;">${_esc(o.name)}</span>
                </div>
                <span style="font-size:11.5px;color:var(--text-sec);">遭遇 <b>${o.count}</b> 场 · 我方胜率 <b style="color:${o.my_win_rate >= 50 ? "var(--ok)" : "var(--danger)"};">${o.my_win_rate}%</b></span>
              </div>
            `).join("") || `<span style="font-size:12px;color:var(--text-muted);">暂无数据</span>`}
          </div>
        </div>
      </div>`;

      box.innerHTML = html;
    } catch (e) {
      box.innerHTML = `<div style="color:var(--danger);padding:16px;">分析失败：${_esc(e.message)}</div>`;
    }
  }

  async function exportReplayPoster(matchKey, btn) {
    const k = matchKey || (window.replayThemeStudio && window.replayThemeStudio._activeDetailKey) || "";
    if (!k) return _toast("请先打开一场巅峰对局战报", true);
    const oldTxt = btn ? btn.textContent : "";
    if (btn) { btn.disabled = true; btn.textContent = "⏳ 正在渲染战报长图…"; }
    try {
      const res = await _api("replay_export_poster", { key: k });
      _toast(`战报长图已生成：${res.filename}（${res.width}×${res.height}）`);
      const url = `${res.url}?t=${Date.now()}`;
      _openLightbox(url, `巅峰战报长图 · ${res.filename}`);
      const a = document.createElement("a");
      a.href = `${res.url}?download=1`;
      a.download = res.filename;
      a.click();
    } catch (e) {
      _toast("导出战报长图失败：" + e.message, true);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = oldTxt || "🖼️ 导出战报长图"; }
    }
  }

  /* =========================================================================
   * 4. Weekly Update Digest Poster & Next-Week Preview Banners (周更图鉴日报)
   * ========================================================================= */
  async function exportWeeklyDigestPoster(btn) {
    const oldTxt = btn ? btn.textContent : "";
    if (btn) { btn.disabled = true; btn.textContent = "⏳ 正在生成周更图鉴日报…"; }
    try {
      const pkg = ($("radar-pkg-sel") && $("radar-pkg-sel").value) || "";
      const oldVer = ($("radar-old-ver") && $("radar-old-ver").value) || "";
      const newVer = ($("radar-new-ver") && $("radar-new-ver").value) || "";
      const res = await _api("radar_export_digest_poster", {
        include_diff_pkg: pkg,
        old_ver: oldVer,
        new_ver: newVer,
      });
      _toast(`周更图鉴日报已出图：${res.filename}（${res.width}×${res.height}）`);
      _openLightbox(`${res.url}?t=${Date.now()}`, `周更图鉴日报 · ${res.filename}`);
      const a = document.createElement("a");
      a.href = `${res.url}?download=1`;
      a.download = res.filename;
      a.click();
    } catch (e) {
      _toast("生成周更图鉴日报失败：" + e.message, true);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = oldTxt || "📰 一键生成周更图鉴日报"; }
    }
  }

  async function loadWeeklyPreviewBanners() {
    const box = $("v2-radar-banners-box");
    if (!box) return;
    box.innerHTML = `<div style="font-size:12px;color:var(--text-sec);padding:8px;">⏳ 正在扫描本地最新活动封面与预告图…</div>`;
    try {
      const res = await _api("radar_preview_banners", { limit: 16 });
      const items = res.items || [];
      if (!items.length) {
        box.innerHTML = `<div style="font-size:12px;color:var(--text-muted);padding:8px;">当前缓存中未检测到活动预告大图（进入游戏浏览活动页后会自动缓存）。</div>`;
        return;
      }
      box.innerHTML = `
        <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:10px;">
          ${items.map((it) => `
            <div style="border:1px solid var(--border);border-radius:10px;overflow:hidden;background:var(--bg-elev);cursor:pointer;" onclick="V2Studio.openLightbox('${_esc(it.preview_url)}', '${_esc(it.name)}')">
              <img src="${_esc(it.preview_url)}" loading="lazy" style="width:100%;height:112px;object-fit:cover;display:block;background:#0f172a;" />
              <div style="padding:7px 9px;">
                <div style="font-size:12px;font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${_esc(it.asset_path)}">${_esc(it.name)}</div>
                <div style="font-size:10.5px;color:var(--text-muted);">${_esc(it.category || it.bundle || "")}</div>
              </div>
            </div>
          `).join("")}
        </div>
      `;
    } catch (e) {
      box.innerHTML = `<div style="font-size:12px;color:var(--danger);">扫描失败：${_esc(e.message)}</div>`;
    }
  }

  /* =========================================================================
   * 5. Parts Reference Map & PS Ctrl+S Live Hot-Reload Watcher
   * ========================================================================= */
  let _hotTimer = null;
  let _hotLastSig = "";
  let _hotPid = "";

  async function openPartsReferenceMap(pidOverride) {
    const pidEl = $("pt-pid") || $("anim-pid");
    const pid = String(pidOverride || (pidEl && pidEl.value) || "").trim();
    if (!pid) return _toast("请先输入精灵 ID 并拆解部件", true);
    try {
      const res = await _api("parts_reference_map", { pid });
      const url = `${res.url}?t=${Date.now()}`;
      _openLightbox(url, `精灵 #${res.pid} 部件编号对照参考图（共 ${res.parts_count} 件）`);
    } catch (e) {
      _toast("生成编号参考图失败：" + e.message, true);
    }
  }

  function _syncHotButtons(active) {
    ["btn-pt-hotreload", "btn-anim-hotreload"].forEach((id) => {
      const b = $(id);
      if (!b) return;
      b.classList.toggle("btn-teal", active);
      b.textContent = active ? "🔥 热重载监听中（按 Ctrl+S 自动刷新）" : "🔥 开启 PS 热重载监听";
    });
  }

  function stopHotReload() {
    if (_hotTimer) {
      clearInterval(_hotTimer);
      _hotTimer = null;
    }
    _hotLastSig = "";
    _hotPid = "";
    _syncHotButtons(false);
  }

  async function togglePartsHotReload(pidOverride) {
    if (_hotTimer) {
      stopHotReload();
      _toast("已关闭工坊部件热重载监听");
      return;
    }
    const pid = String(
      pidOverride ||
      (window.ANIM_STATE && window.ANIM_STATE.data && window.ANIM_STATE.data.pid) ||
      ($("anim-pid") && $("anim-pid").value) ||
      ($("pt-pid") && $("pt-pid").value) ||
      ""
    ).trim();
    if (!pid) return _toast("请先在工坊或动画预览里加载一只已拆件的精灵", true);

    try {
      const sig0 = await _api("parts_dir_sig", { pid });
      if (!sig0.exists) {
        return _toast(`精灵 #${pid} 尚未拆解部件目录，请先在皮肤工坊点击「拆解部件」`, true);
      }
      _hotPid = sig0.pid;
      _hotLastSig = sig0.sig;
      _syncHotButtons(true);
      _toast(`🔥 已开启精灵 #${_hotPid} 热重载监听！在 PS/SAI 保存部件 PNG 后舞台将在 1 秒内自动刷新。`);

      _hotTimer = setInterval(async () => {
        try {
          const cur = await _api("parts_dir_sig", { pid: _hotPid });
          if (cur.exists && cur.sig && cur.sig !== _hotLastSig) {
            _hotLastSig = cur.sig;
            _toast(`⚡ 检测到部件更新（${cur.latest_file || "PNG"}），正在无缝刷新舞台…`);
            if (typeof window.loadPetAnim === "function" && window.ANIM_STATE && window.ANIM_STATE.data && String(window.ANIM_STATE.data.pid) === String(_hotPid)) {
              const keepSeq = window.ANIM_STATE.seqIdx || 0;
              await window.loadPetAnim("parts");
              if (typeof window.selectAnimSeq === "function") window.selectAnimSeq(keepSeq);
            }
            if (typeof window.refreshPartsView === "function" && $("pt-pid") && String($("pt-pid").value).trim() === String(_hotPid)) {
              window.refreshPartsView();
            }
          }
        } catch (_e) {
          // silent transient poll errors
        }
      }, 900);
    } catch (e) {
      _toast("开启热重载失败：" + e.message, true);
    }
  }

  /* =========================================================================
   * 6. Seer Avatar Dressup Studio (套装 / 装扮翅膀 / 飞行坐骑 & 跟随精灵 / NoNo)
   * ========================================================================= */
  let _avSub = "suits";
  let _avTargetSuit = null;
  let _avTargetCloth = null;
  let _avTargetFly = null;

  function setAvatarSub(sub) {
    _avSub = sub || "suits";
    if (window.V2Studio) window.V2Studio._curAvatarSub = _avSub;
    document.querySelectorAll(".av-subtab").forEach((b) => b.classList.toggle("active", b.dataset.avsub === _avSub));
    ["suits", "cloths", "mounts", "nono"].forEach((k) => {
      const el = $("av-pane-" + k);
      if (el) el.style.display = k === _avSub ? "" : "none";
    });
    if (_avSub === "suits") loadAvatarSuits();
    else if (_avSub === "cloths") loadAvatarCloths();
    else if (_avSub === "mounts") loadAvatarMounts();
    else if (_avSub === "nono") loadAvatarNono();
    loadAvatarActiveList();
  }

  function jumpToFlyMount(id, name) {
    _avSub = "mounts";
    if (window.V2Studio) window.V2Studio._curAvatarSub = "mounts";
    if (typeof window.switchPage === "function") window.switchPage("avatar_dressup");
    const qEl = $("av-fly-q");
    if (qEl) qEl.value = String(id || name || "");
    setAvatarSub("mounts");
    _toast(`已跳转至「赛尔装扮 · 飞行坐骑」，已为你筛选 #${id} ${name || ""}`);
  }

  async function exportAvatarTex(kind, id, label, btn) {
    const oldTxt = btn ? btn.textContent : "";
    if (btn) { btn.disabled = true; btn.textContent = "⏳ 导出中…"; }
    try {
      const res = await _api("avatar_export_tex", { kind, id: String(id), label: label || "", open_folder: true });
      _toast(`✅ ${res.message}（已自动打开导出目录）`);
    } catch (e) {
      _toast("导出原图集失败：" + e.message, true);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = oldTxt || "💾 导出原图集"; }
    }
  }

  async function loadAvatarActiveList() {
    const box = $("av-active-list");
    if (!box) return;
    try {
      const st = await _api("avatar_state");
      const entries = st.entries || [];
      if (!entries.length) {
        box.innerHTML = `<span style="font-size:12px;color:var(--text-muted);">当前没有已生效的赛尔装扮 / 坐骑 / NoNo 修改。</span>`;
        return;
      }
      box.innerHTML = `
        <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:6px;">
          <span style="font-size:12px;font-weight:700;color:var(--teal);">已生效装扮修改（${entries.length} 项）</span>
          <button class="btn btn-sm btn-danger" onclick="V2Studio.restoreAvatarEntry('')">♻️ 一键还原全部装扮</button>
        </div>
        <div style="display:flex;flex-wrap:wrap;gap:6px;">
          ${entries.map((e) => `
            <span class="tag tag-teal" style="display:inline-flex;align-items:center;gap:6px;padding:4px 9px;">
              ${_esc(e.label || e.id)}
              <button style="background:none;border:none;color:inherit;cursor:pointer;font-weight:900;padding:0 2px;" title="还原此项" onclick="V2Studio.restoreAvatarEntry('${_esc(e.id)}')">✕</button>
            </span>
          `).join("")}
        </div>
      `;
    } catch (_e) {}
  }

  async function restoreAvatarEntry(entryId) {
    try {
      const res = await _api("avatar_restore", { entry_id: entryId || null });
      if (res.state && window.renderState) window.renderState(res.state);
      _toast(res.message || "已还原装扮修改");
      loadAvatarActiveList();
    } catch (e) {
      _toast("还原失败：" + e.message, true);
    }
  }

  async function loadAvatarSuits() {
    const grid = $("av-suits-grid");
    if (!grid) return;
    const q = ($("av-suit-q") && $("av-suit-q").value || "").trim();
    grid.innerHTML = `<div style="padding:18px;color:var(--text-sec);font-size:12px;">⏳ 正在加载赛尔套装图鉴…</div>`;
    try {
      const res = await _api("avatar_list_suits", { query: q, limit: 60, offset: 0 });
      const items = res.items || [];
      if ($("av-suit-count")) $("av-suit-count").textContent = `共 ${res.total} 套（显示前 ${items.length} 套）`;
      if (!items.length) {
        grid.innerHTML = `<div style="padding:18px;color:var(--text-muted);font-size:12px;">未搜到匹配套装。</div>`;
        return;
      }
      grid.innerHTML = items.map((s) => {
        const sid = s.suit_id ?? s.id;
        const totalP = s.swf_parts_count ?? (s.cloth_ids ? s.cloth_ids.length : 0);
        const cachedP = s.cached_parts_count ?? totalP;
        return `
        <div style="border:1px solid ${_avTargetSuit && _avTargetSuit.id === sid ? "var(--accent)" : "var(--border)"};border-radius:11px;padding:10px;background:var(--bg-elev);display:flex;flex-direction:column;gap:7px;">
          <div class="row" style="gap:9px;align-items:center;">
            <img src="/api/avatar_dressup/preview?kind=suit_icon&id=${sid}" loading="lazy" style="width:54px;height:54px;object-fit:contain;border-radius:8px;background:rgba(15,23,42,0.45);flex-shrink:0;" onerror="this.style.opacity=0.25" />
            <div style="min-width:0;flex:1;">
              <div style="font-weight:800;font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${_esc(s.name)}">${_esc(s.name)}</div>
              <div style="font-size:11px;color:var(--text-muted);">#${sid} · ${totalP} 件部件 ${cachedP < totalP ? `(缓存 ${cachedP}/${totalP})` : "✅ 已缓存"}${s.modified ? " · 🟢已改" : ""}</div>
            </div>
          </div>
          <div class="row" style="gap:5px;margin-top:auto;">
            <button class="btn btn-sm" style="flex:1;" onclick="V2Studio.selectTargetSuit(${sid}, '${_esc(s.name)}')">🎯 设为被替换</button>
            <button class="btn btn-sm btn-primary" style="flex:1;" onclick="V2Studio.applySwapSuit(${sid}, '${_esc(s.name)}')">✨ 换成这套</button>
          </div>
        </div>
      `;
      }).join("");
    } catch (e) {
      grid.innerHTML = `<div style="color:var(--danger);font-size:12px;">加载套装失败：${_esc(e.message)}</div>`;
    }
  }

  function selectTargetSuit(id, name) {
    _avTargetSuit = { id, name };
    const el = $("av-target-suit-banner");
    if (el) el.innerHTML = `🎯 当前已选被替换套装：<b>#${id} ${_esc(name)}</b>（现在点击任意目标套装的「✨ 换成这套」即可整套按部位 1:1 换装！）`;
    loadAvatarSuits();
  }

  async function applySwapSuit(sourceId, sourceName) {
    if (!_avTargetSuit) return _toast("请先点击你当前穿戴套装的「🎯 设为被替换」", true);
    if (_avTargetSuit.id === sourceId) return _toast("目标与源套装相同", true);
    if (!confirm(`确定将套装「#${_avTargetSuit.id} ${_avTargetSuit.name}」按部位整套换装为「#${sourceId} ${sourceName}」吗？`)) return;
    try {
      const res = await _api("avatar_swap_suit", { target_suit_id: _avTargetSuit.id, source_suit_id: sourceId });
      if (res.state && window.renderState) window.renderState(res.state);
      _toast(res.message || "套装整套换装成功！");
      loadAvatarActiveList();
    } catch (e) {
      _toast("套装换装失败：" + e.message, true);
    }
  }

  async function loadAvatarCloths() {
    const grid = $("av-cloths-grid");
    if (!grid) return;
    const q = ($("av-cloth-q") && $("av-cloth-q").value || "").trim();
    const part = ($("av-cloth-part") && $("av-cloth-part").value || "").trim();
    grid.innerHTML = `<div style="padding:18px;color:var(--text-sec);font-size:12px;">⏳ 正在加载装扮单品与翅膀…</div>`;
    try {
      const res = await _api("avatar_list_cloths", { query: q, part_filter: part, limit: 60, offset: 0 });
      const items = res.items || [];
      if ($("av-cloth-count")) $("av-cloth-count").textContent = `共 ${res.total} 件（显示前 ${items.length} 件）`;
      grid.innerHTML = items.map((c) => {
        const cid = c.id_str || String(c.cloth_id ?? c.id ?? "");
        const numCid = Number(c.cloth_id);
        const canSwap = Number.isFinite(numCid);
        return `
        <div style="border:1px solid ${_avTargetCloth && String(_avTargetCloth.id) === cid ? "var(--accent)" : "var(--border)"};border-radius:10px;padding:9px;background:var(--bg-elev);display:flex;flex-direction:column;gap:6px;">
          <div class="row" style="gap:8px;align-items:center;">
            <img src="/api/avatar_dressup/preview?kind=cloth_icon&id=${encodeURIComponent(cid)}" loading="lazy" style="width:44px;height:44px;object-fit:contain;border-radius:7px;background:rgba(15,23,42,0.45);flex-shrink:0;cursor:pointer;" onclick="V2Studio.openLightbox('/api/avatar_dressup/preview?kind=cloth_tex&id=${encodeURIComponent(cid)}', '${_esc(c.name)} (#${_esc(cid)}) DragonBones 图集')" onerror="this.style.opacity=0.25" />
            <div style="min-width:0;flex:1;">
              <div style="font-weight:700;font-size:12.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${_esc(c.name)}">${_esc(c.name)}${c.modified ? " 🟢" : ""}</div>
              <div style="font-size:11px;color:var(--text-muted);">#${_esc(cid)} · ${_esc(c.part_label || c.part || "部件")}${c.suit_name ? " · " + _esc(c.suit_name) : ""}</div>
            </div>
          </div>
          <div class="row" style="gap:4px;flex-wrap:wrap;margin-top:auto;">
            ${canSwap ? `<button class="btn btn-sm" onclick="V2Studio.selectTargetCloth(${numCid}, '${_esc(c.name)}')">🎯 选中</button>` : ""}
            ${canSwap ? `<button class="btn btn-sm btn-primary" onclick="V2Studio.applySwapCloth(${numCid}, '${_esc(c.name)}')">✨ 换成它</button>` : ""}
            <button class="btn btn-sm btn-teal" onclick="V2Studio.replaceClothTexture('${_esc(cid)}', '${_esc(c.name)}')">🎨 改贴图</button>
            <button class="btn btn-sm" onclick="V2Studio.exportAvatarTex('cloth_tex', '${_esc(cid)}', '${_esc(c.name)}', this)" title="导出完整 DragonBones 高清原图集到 userdata/exports/avatar_dressup/ 并打开文件夹">💾 导出图集</button>
          </div>
        </div>
      `;
      }).join("") || `<div style="padding:18px;color:var(--text-muted);font-size:12px;">未搜到匹配单品。</div>`;
    } catch (e) {
      grid.innerHTML = `<div style="color:var(--danger);font-size:12px;">加载单品失败：${_esc(e.message)}</div>`;
    }
  }

  function selectTargetCloth(id, name) {
    _avTargetCloth = { id, name };
    const el = $("av-target-cloth-banner");
    if (el) el.innerHTML = `🎯 当前已选被替换单品：<b>#${id} ${_esc(name)}</b>（点任意其他单品的「✨ 换成它」即可互换！）`;
    loadAvatarCloths();
  }

  async function applySwapCloth(sourceId, sourceName) {
    if (!_avTargetCloth) return _toast("请先点你要替换掉的那件单品的「🎯 选中」", true);
    if (_avTargetCloth.id === sourceId) return _toast("不能自己换自己", true);
    try {
      const res = await _api("avatar_swap_cloth", { target_cloth_id: _avTargetCloth.id, source_cloth_id: sourceId });
      if (res.state && window.renderState) window.renderState(res.state);
      _toast(res.message || "单件装扮替换成功！");
      loadAvatarActiveList();
    } catch (e) {
      _toast("替换单品失败：" + e.message, true);
    }
  }

  async function replaceClothTexture(clothId, name) {
    try {
      const picked = await window.StudioUpload.pickAndEditImage({
        title: `自定义涂装贴图 · #${clothId} ${name}`,
        desc: "建议先点「💾 图集」导出原 DragonBones 贴图，在 PS 改色后直接导入回写！",
        refImgUrl: `/api/avatar_dressup/preview?kind=cloth_tex&id=${clothId}`,
        defaultFit: "stretch",
      });
      if (!picked || !picked.path) return;
      const res = await _api("avatar_replace_cloth_tex", { target_cloth_id: clothId, image_path: picked.path });
      if (res.state && window.renderState) window.renderState(res.state);
      _toast(res.message || "贴图涂装已写入！");
      loadAvatarActiveList();
    } catch (e) {
      if (e && e.message !== "cancelled") _toast("写入贴图失败：" + e.message, true);
    }
  }

  async function loadAvatarMounts() {
    const grid = $("av-fly-grid");
    if (!grid) return;
    const q = ($("av-fly-q") && $("av-fly-q").value || "").trim();
    grid.innerHTML = `<div style="padding:14px;color:var(--text-sec);font-size:12px;">⏳ 正在加载飞行坐骑…</div>`;
    try {
      const res = await _api("avatar_list_fly_mounts", { query: q });
      const items = res.items || [];
      if ($("av-fly-count")) $("av-fly-count").textContent = `共 ${res.total || items.length} 款（显示 ${items.length} 款）`;
      grid.innerHTML = items.map((m) => `
        <div style="border:1px solid ${_avTargetFly && _avTargetFly.id === m.id ? "var(--accent)" : "var(--border)"};border-radius:10px;padding:9px;background:var(--bg-elev);display:flex;flex-direction:column;gap:6px;">
          <div class="row" style="gap:8px;align-items:center;">
            <img src="/api/avatar_dressup/preview?kind=fly_icon&id=${_esc(m.id)}" loading="lazy" style="width:46px;height:46px;object-fit:contain;border-radius:8px;background:rgba(15,23,42,0.45);cursor:pointer;" onclick="V2Studio.openLightbox('/api/avatar_dressup/preview?kind=fly_tex&id=${_esc(m.id)}', '飞行坐骑 ${_esc(m.name || "")} (#${_esc(m.id)}) DragonBones 完整模型贴图')" onerror="this.style.opacity=0.25" />
            <div style="min-width:0;flex:1;">
              <div style="font-weight:700;font-size:12.5px;">${_esc(m.name || ("飞行坐骑 #" + m.id))}${m.modified ? " 🟢" : ""}</div>
              <div style="font-size:11px;color:var(--text-muted);">#${_esc(m.id)} · ${m.cached ? "✅ 模型已缓存" : "未缓存"}</div>
            </div>
          </div>
          <div class="row" style="gap:4px;flex-wrap:wrap;">
            <button class="btn btn-sm" onclick="V2Studio.selectTargetFly('${_esc(m.id)}')">🎯 选中</button>
            <button class="btn btn-sm btn-primary" onclick="V2Studio.applySwapFly('${_esc(m.id)}')">✨ 换成它</button>
            <button class="btn btn-sm btn-teal" onclick="V2Studio.replaceFlyTex('${_esc(m.id)}')">🎨 改贴图</button>
            <button class="btn btn-sm" onclick="V2Studio.exportAvatarTex('fly_tex', '${_esc(m.id)}', '${_esc(m.name || "")}', this)" title="导出该坐骑 DragonBones 完整动态骨架原图集到文件夹，在 PS 改色后点「改贴图」全局生效">💾 导出原图</button>
          </div>
        </div>
      `).join("") || `<div style="font-size:12px;color:var(--text-muted);">未发现匹配的飞行坐骑。</div>`;
    } catch (e) {
      grid.innerHTML = `<div style="color:var(--danger);font-size:12px;">加载飞行坐骑失败：${_esc(e.message)}</div>`;
    }
  }

  function selectTargetFly(id) {
    _avTargetFly = { id };
    if ($("av-target-fly-banner")) $("av-target-fly-banner").innerHTML = `🎯 当前已选被替换飞行坐骑：<b>#${_esc(id)}</b>`;
    loadAvatarMounts();
  }

  async function applySwapFly(sourceId) {
    if (!_avTargetFly) return _toast("请先点击一个飞行坐骑的「🎯 选中」", true);
    if (_avTargetFly.id === sourceId) return _toast("不能自己换自己", true);
    try {
      const res = await _api("avatar_swap_fly", { target_id: _avTargetFly.id, source_id: sourceId });
      if (res.state && window.renderState) window.renderState(res.state);
      _toast(res.message || "飞行坐骑替换成功！");
      loadAvatarActiveList();
    } catch (e) {
      _toast("飞行坐骑替换失败：" + e.message, true);
    }
  }

  async function replaceFlyTex(targetId) {
    try {
      const picked = await window.StudioUpload.pickAndEditImage({
        title: `自定义飞行坐骑 #${targetId} 贴图`,
        refImgUrl: `/api/avatar_dressup/preview?kind=fly_tex&id=${encodeURIComponent(targetId)}`,
        defaultFit: "stretch",
      });
      if (!picked || !picked.path) return;
      const res = await _api("avatar_replace_fly_tex", { target_id: targetId, image_path: picked.path });
      if (res.state && window.renderState) window.renderState(res.state);
      _toast(res.message || "坐骑贴图已写入！");
      loadAvatarActiveList();
    } catch (e) {
      if (e && e.message !== "cancelled") _toast("写入失败：" + e.message, true);
    }
  }

  async function applySwapFollowPet() {
    const tpid = ($("av-follow-target") && $("av-follow-target").value || "").trim();
    const spid = ($("av-follow-source") && $("av-follow-source").value || "").trim();
    if (!tpid || !spid) return _toast("请填写原跟随精灵 ID 和目标跟随精灵 ID", true);
    try {
      const res = await _api("avatar_swap_follow", { target_pid: tpid, source_pid: spid });
      if (res.state && window.renderState) window.renderState(res.state);
      _toast(res.message || "大地图跟随精灵替换成功！");
      loadAvatarActiveList();
    } catch (e) {
      _toast("替换跟随精灵失败：" + e.message, true);
    }
  }

  async function loadAvatarNono() {
    const grid = $("av-nono-grid");
    if (!grid) return;
    grid.innerHTML = `<div style="padding:14px;color:var(--text-sec);font-size:12px;">⏳ 正在读取主界面 NoNo Spine 资源…</div>`;
    try {
      const res = await _api("avatar_list_nono", {});
      const items = res.items || [];
      grid.innerHTML = `<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(290px,1fr));gap:9px;max-height:540px;overflow-y:auto;padding-right:4px;">` + items.map((n) => {
        const nk = n.target_key || n.key || "";
        const nlbl = n.name || n.label || nk;
        const nbun = n.bundle_name || n.bundle || "";
        return `
        <div style="border:1px solid var(--border);border-radius:10px;padding:10px;background:var(--bg-elev);display:flex;gap:10px;align-items:center;">
          <img src="/api/avatar_dressup/preview?kind=nono_tex&id=${encodeURIComponent(nk)}" loading="lazy" style="width:66px;height:66px;object-fit:contain;border-radius:9px;background:rgba(15,23,42,0.5);cursor:pointer;flex-shrink:0;" onclick="V2Studio.openLightbox('/api/avatar_dressup/preview?kind=nono_tex&id=${encodeURIComponent(nk)}', '${_esc(nlbl)}')" onerror="this.style.opacity=0.25" />
          <div style="flex:1;min-width:0;">
            <div style="font-weight:800;font-size:12.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${_esc(nlbl)}">${_esc(nlbl)}${n.modified ? " 🟢" : ""}</div>
            <div style="font-size:11px;color:var(--text-muted);margin-top:2px;">${_esc(n.category_label || "")} · ${_esc(nbun)}</div>
            <div class="row" style="gap:5px;margin-top:7px;">
              <button class="btn btn-sm btn-teal" onclick="V2Studio.replaceNonoTex('${_esc(nk)}', '${_esc(nlbl)}')">🎨 换贴图</button>
              <button class="btn btn-sm" onclick="V2Studio.exportAvatarTex('nono_tex', '${_esc(nk)}', '${_esc(nlbl)}', this)">💾 导出原图</button>
            </div>
          </div>
        </div>
      `;
      }).join("") + `</div>` || `<div style="font-size:12px;color:var(--text-muted);">未检测到可替换的 NoNo 资源。</div>`;
    } catch (e) {
      grid.innerHTML = `<div style="color:var(--danger);font-size:12px;">加载 NoNo 失败：${_esc(e.message)}</div>`;
    }
  }

  async function replaceNonoTex(key, label) {
    try {
      const picked = await window.StudioUpload.pickAndEditImage({
        title: `替换 ${label} 贴图`,
        desc: "建议先点「💾 导出原图涂装」保持 Spine UV 对齐，在 PS 改色/换图后导入！",
        refImgUrl: `/api/avatar_dressup/preview?kind=nono_tex&id=${encodeURIComponent(key)}`,
        defaultFit: "stretch",
      });
      if (!picked || !picked.path) return;
      const res = await _api("avatar_replace_nono", { target_key: key, image_path: picked.path });
      if (res.state && window.renderState) window.renderState(res.state);
      _toast(res.message || "NoNo 外观已更新！");
      loadAvatarActiveList();
    } catch (e) {
      if (e && e.message !== "cancelled") _toast("替换 NoNo 失败：" + e.message, true);
    }
  }

  window.V2Studio = {
    openLightbox: _openLightbox,
    // Profiles
    loadProfiles,
    saveCurrentProfile,
    importProfileFromFile,
    switchProfile,
    overwriteProfile,
    renameProfile,
    deleteProfile,
    // Batch Import
    openBatchModal,
    closeBatchModal,
    pickBatchFolder,
    scanBatchFolder,
    applyBatchFolder,
    // Replay Analytics & Poster
    switchReplaySubtab,
    loadReplayAnalytics,
    exportReplayPoster,
    // Weekly Digest & Banners
    exportWeeklyDigestPoster,
    loadWeeklyPreviewBanners,
    // Parts Ref Map & Hot Reload
    openPartsReferenceMap,
    togglePartsHotReload,
    stopHotReload,
    // Avatar Dressup
    _curAvatarSub: "suits",
    setAvatarSub,
    jumpToFlyMount,
    exportAvatarTex,
    loadAvatarSuits,
    selectTargetSuit,
    applySwapSuit,
    loadAvatarCloths,
    selectTargetCloth,
    applySwapCloth,
    replaceClothTexture,
    loadAvatarMounts,
    selectTargetFly,
    applySwapFly,
    replaceFlyTex,
    applySwapFollowPet,
    loadAvatarNono,
    replaceNonoTex,
    loadAvatarActiveList,
    restoreAvatarEntry,
  };
})();
