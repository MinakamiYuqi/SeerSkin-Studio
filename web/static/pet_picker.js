/* SeerSkin Studio - Universal Searchable Single/Multi Pet Picker Component */
(function () {
  "use strict";

  const REGISTRY = new Map();
  const QUERY_CACHE = new Map(); // key -> { ts, items }
  const CACHE_TTL_MS = 15000;
  let ACTIVE_POP = null; // { inst, menuEl }

  function escHtml(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function parseRawPids(text) {
    if (!text) return [];
    const tokens = String(text).split(/[\s,，、;；]+/).filter(Boolean);
    const out = [];
    const seen = new Set();
    for (const t of tokens) {
      const m = t.match(/^#?(\d{1,10})$/);
      if (m && !seen.has(m[1])) {
        seen.add(m[1]);
        out.push(m[1]);
      }
    }
    return out;
  }

  async function queryCatalog(q, filter = "all", limit = 24) {
    const key = `${filter}::${(q || "").trim().toLowerCase()}::${limit}`;
    const cached = QUERY_CACHE.get(key);
    if (cached && Date.now() - cached.ts < CACHE_TTL_MS) {
      return cached.items;
    }
    if (typeof window.api !== "function") return [];
    const res = await window.api("catalog", {
      query: (q || "").trim(),
      filter: filter || "all",
      order: "desc",
      limit,
      offset: 0,
    });
    const items = (res && res.items) || [];
    // Populate global lookup maps for instant reuse across the app
    if (window.NAME_MAP || typeof NAME_MAP !== "undefined") {
      const nm = window.NAME_MAP || NAME_MAP;
      const tm = window.TRANSFORM_MAP || (typeof TRANSFORM_MAP !== "undefined" ? TRANSFORM_MAP : null);
      const im = (window.PET_ITEM_MAP = window.PET_ITEM_MAP || {});
      for (const it of items) {
        if (nm) nm[it.id] = it.name;
        if (tm && it.transform) tm[it.id] = it.transform;
        im[it.id] = it;
      }
    }
    QUERY_CACHE.set(key, { ts: Date.now(), items });
    return items;
  }

  async function lookupPidMeta(pid) {
    const pidStr = String(pid || "").trim();
    if (!/^\d+$/.test(pidStr)) return null;
    const im = window.PET_ITEM_MAP || {};
    if (im[pidStr]) return im[pidStr];
    try {
      const items = await queryCatalog(pidStr, "all", 12);
      const exact = items.find(x => String(x.id) === pidStr);
      if (exact) return exact;
    } catch (_) {}
    const nm = (window.NAME_MAP && window.NAME_MAP[pidStr]) || "";
    return {
      id: pidStr,
      name: nm || `精灵 #${pidStr}`,
      avatar_src: `/api/head/${encodeURIComponent(pidStr)}`,
    };
  }

  function closeActiveMenu() {
    if (ACTIVE_POP) {
      if (ACTIVE_POP.menuEl && ACTIVE_POP.menuEl.parentNode) {
        ACTIVE_POP.menuEl.parentNode.removeChild(ACTIVE_POP.menuEl);
      }
      ACTIVE_POP = null;
    }
  }

  function positionMenu(inputEl, menuEl) {
    const rect = inputEl.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const width = Math.min(Math.max(rect.width, 310), Math.min(440, vw - 24));
    let left = rect.left;
    if (left + width > vw - 12) left = Math.max(12, vw - width - 12);
    const spaceBelow = vh - rect.bottom - 14;
    const spaceAbove = rect.top - 14;
    const maxH = Math.min(320, Math.max(180, Math.max(spaceBelow, spaceAbove)));
    menuEl.style.width = `${Math.round(width)}px`;
    menuEl.style.left = `${Math.round(left)}px`;
    menuEl.style.maxHeight = `${Math.round(maxH)}px`;
    if (spaceBelow >= 210 || spaceBelow >= spaceAbove) {
      menuEl.style.top = `${Math.round(rect.bottom + 5)}px`;
      menuEl.style.bottom = "auto";
    } else {
      menuEl.style.top = "auto";
      menuEl.style.bottom = `${Math.round(vh - rect.top + 5)}px`;
    }
  }

  function statusBadgesHtml(p) {
    const tags = [];
    if (p.remaster_recommended) {
      tags.push(`<span class="tag tag-warn">建议SWF重制</span>`);
    }
    if (p.model_kind === "skilltimeline") {
      tags.push(`<span class="tag tag-teal">Spine</span>`);
    } else if (p.has_model) {
      tags.push(`<span class="tag tag-ok">已缓存</span>`);
    } else if (p.model_kind === "real_id" && p.real_id) {
      tags.push(`<span class="tag tag-teal">复用#${escHtml(p.real_id)}</span>`);
    } else if (p.is_empty_shell) {
      tags.push(`<span class="tag tag-err">无演出</span>`);
    } else if (p.is_config_only) {
      tags.push(`<span class="tag tag-warn">仅配置</span>`);
    } else {
      tags.push(`<span class="tag">未缓存</span>`);
    }
    if (p.kind_tag === "skin") tags.push(`<span class="tag tag-skin">皮肤</span>`);
    else if (p.kind_tag === "special") tags.push(`<span class="tag tag-special">特殊</span>`);
    else if (p.kind_tag === "transform") tags.push(`<span class="tag tag-teal">变形</span>`);
    return tags.join("");
  }

  class PickerInstance {
    constructor(inputEl, opts) {
      this.inputEl = inputEl;
      this.id = inputEl.id;
      this.mode = opts.mode === "multi" ? "multi" : "single";
      this.filter = opts.filter || "all";
      this.onChange = opts.onChange || null;
      this.onSelectSingle = opts.onSelectSingle || opts.onSelect || null;
      this.emptyHint = opts.emptyHint || "";
      this.selected = []; // [{ id, name, avatar_src, ... }]
      this.lastResults = [];
      this.highlightIdx = 0;
      this.debounceTimer = null;
      this.chipsBox = null;

      if (opts.placeholder) {
        this.inputEl.placeholder = opts.placeholder;
      }
      this.inputEl.setAttribute("autocomplete", "off");
      this._buildDom();
      this._bindEvents();
    }

    _buildDom() {
      if (this.mode === "multi") {
        const box = document.createElement("div");
        box.className = "pet-picker-chips";
        box.dataset.pickerFor = this.id;
        this.inputEl.insertAdjacentElement("afterend", box);
        this.chipsBox = box;
        this._renderChips();
      }
    }

    _renderChips() {
      if (!this.chipsBox) return;
      if (!this.selected.length) {
        this.chipsBox.innerHTML = this.emptyHint
          ? `<span class="pet-picker-empty">${escHtml(this.emptyHint)}</span>`
          : "";
        return;
      }
      const chips = this.selected.map(item => {
        const ava = item.avatar_src
          ? `<img src="${escHtml(item.avatar_src)}" alt="" onerror="this.style.display='none'" />`
          : `<img src="/api/head/${encodeURIComponent(item.id)}" alt="" onerror="this.style.display='none'" />`;
        return `
          <span class="pet-chip" title="${escHtml(item.name)} (#${escHtml(item.id)})">
            <span class="pet-chip-ava">${ava}</span>
            <span class="pet-chip-txt">${escHtml(item.name)} <em>#${escHtml(item.id)}</em></span>
            <button type="button" class="pet-chip-x" data-rm-pid="${escHtml(item.id)}" title="移除">×</button>
          </span>`;
      }).join("");
      const clearBtn = this.selected.length >= 2
        ? `<button type="button" class="pet-chip-clear" data-clear-all="1">清空(${this.selected.length})</button>`
        : "";
      this.chipsBox.innerHTML = chips + clearBtn;
      this.chipsBox.querySelectorAll("[data-rm-pid]").forEach(btn => {
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          this.removePid(btn.getAttribute("data-rm-pid"));
        });
      });
      const clr = this.chipsBox.querySelector("[data-clear-all]");
      if (clr) {
        clr.addEventListener("click", (e) => {
          e.stopPropagation();
          this.clear();
        });
      }
    }

    _notifyChange() {
      if (this.mode === "multi") {
        this._renderChips();
      }
      if (typeof this.onChange === "function") {
        try { this.onChange(this.selected.slice(), this); } catch (e) { console.warn(e); }
      }
    }

    addItem(item) {
      if (!item || !item.id) return;
      const pid = String(item.id).trim();
      if (!pid) return;
      const norm = {
        ...item,
        id: pid,
        name: item.name || (window.NAME_MAP && window.NAME_MAP[pid]) || `精灵 #${pid}`,
        avatar_src: item.avatar_src || `/api/head/${encodeURIComponent(pid)}`,
      };
      if (window.NAME_MAP) window.NAME_MAP[pid] = norm.name;
      if (window.TRANSFORM_MAP && norm.transform) window.TRANSFORM_MAP[pid] = norm.transform;
      window.PET_ITEM_MAP = window.PET_ITEM_MAP || {};
      if (item.model_kind || item.has_model !== undefined) {
        window.PET_ITEM_MAP[pid] = norm;
      }

      if (this.mode === "single") {
        this.selected = [norm];
        this.inputEl.value = pid;
        this.inputEl.dispatchEvent(new Event("input", { bubbles: true }));
        closeActiveMenu();
        this._notifyChange();
        if (typeof this.onSelectSingle === "function") {
          try { this.onSelectSingle(norm, this); } catch (e) { console.warn(e); }
        }
        return;
      }

      const idx = this.selected.findIndex(x => x.id === pid);
      if (idx >= 0) {
        // Toggle off if already selected when clicking in menu? Keep add idempotent; toggle handled in menu click.
        return;
      }
      this.selected.push(norm);
      this.inputEl.value = "";
      this._notifyChange();
      if (ACTIVE_POP && ACTIVE_POP.inst === this) {
        this._renderMenu(this.lastResults);
      }
    }

    toggleItem(item) {
      if (!item || !item.id) return;
      const pid = String(item.id).trim();
      if (this.mode === "single") {
        this.addItem(item);
        return;
      }
      const idx = this.selected.findIndex(x => x.id === pid);
      if (idx >= 0) {
        this.selected.splice(idx, 1);
        this._notifyChange();
        if (ACTIVE_POP && ACTIVE_POP.inst === this) {
          this._renderMenu(this.lastResults);
        }
      } else {
        this.addItem(item);
      }
    }

    removePid(pid) {
      const s = String(pid || "").trim();
      const before = this.selected.length;
      this.selected = this.selected.filter(x => x.id !== s);
      if (this.selected.length !== before) {
        this._notifyChange();
        if (ACTIVE_POP && ACTIVE_POP.inst === this) {
          this._renderMenu(this.lastResults);
        }
      }
    }

    async addPid(pid, knownMeta = null) {
      const pidStr = String(pid || "").trim();
      if (!/^\d+$/.test(pidStr)) return;
      const meta = knownMeta && knownMeta.name
        ? { ...knownMeta, id: pidStr }
        : (await lookupPidMeta(pidStr)) || { id: pidStr, name: `精灵 #${pidStr}` };
      this.addItem(meta);
    }

    async setPids(pids) {
      const list = Array.isArray(pids) ? pids : parseRawPids(pids);
      this.selected = [];
      if (this.mode === "single") {
        const first = list[0] || "";
        this.inputEl.value = first;
        if (first) {
          const meta = await lookupPidMeta(first);
          if (meta) this.selected = [meta];
        }
        this.inputEl.dispatchEvent(new Event("input", { bubbles: true }));
        this._notifyChange();
        return;
      }
      this.inputEl.value = "";
      for (const p of list) {
        const meta = await lookupPidMeta(p);
        if (meta && !this.selected.some(x => x.id === meta.id)) {
          this.selected.push(meta);
        }
      }
      this._notifyChange();
    }

    clear() {
      this.selected = [];
      this.inputEl.value = "";
      if (this.mode === "single") {
        this.inputEl.dispatchEvent(new Event("input", { bubbles: true }));
      }
      this._notifyChange();
    }

    getIds() {
      const rawIds = parseRawPids(this.inputEl.value);
      if (this.mode === "single") {
        if (rawIds.length) return rawIds;
        if (this.selected.length) return [this.selected[0].id];
        return [];
      }
      const out = this.selected.map(x => x.id);
      const seen = new Set(out);
      for (const r of rawIds) {
        if (!seen.has(r)) {
          seen.add(r);
          out.push(r);
        }
      }
      return out;
    }

    _openMenu() {
      if (ACTIVE_POP && ACTIVE_POP.inst !== this) {
        closeActiveMenu();
      }
      if (!ACTIVE_POP) {
        const menu = document.createElement("div");
        menu.className = "pet-picker-menu";
        menu.addEventListener("mousedown", (e) => {
          // Keep input focus so multi-select stays open seamlessly
          e.preventDefault();
        });
        document.body.appendChild(menu);
        ACTIVE_POP = { inst: this, menuEl: menu };
      }
      positionMenu(this.inputEl, ACTIVE_POP.menuEl);
      this._triggerSearch();
    }

    _triggerSearch() {
      clearTimeout(this.debounceTimer);
      const q = this.inputEl.value.trim();
      this.debounceTimer = setTimeout(async () => {
        if (!ACTIVE_POP || ACTIVE_POP.inst !== this) return;
        const menu = ACTIVE_POP.menuEl;
        if (!this.lastResults.length) {
          menu.innerHTML = `<div class="pet-picker-status">🔍 正在检索本地图鉴...</div>`;
        }
        try {
          const items = await queryCatalog(q, this.filter, 24);
          if (!ACTIVE_POP || ACTIVE_POP.inst !== this) return;
          this.lastResults = items;
          this.highlightIdx = 0;
          this._renderMenu(items, q);
        } catch (e) {
          if (ACTIVE_POP && ACTIVE_POP.inst === this) {
            menu.innerHTML = `<div class="pet-picker-status">检索失败：${escHtml(e.message)}</div>`;
          }
        }
      }, q ? 140 : 40);
    }

    _renderMenu(items, q = "") {
      if (!ACTIVE_POP || ACTIVE_POP.inst !== this) return;
      const menu = ACTIVE_POP.menuEl;
      positionMenu(this.inputEl, menu);
      const selSet = new Set(this.selected.map(x => x.id));
      const headTip = this.mode === "multi"
        ? `点击可多选加入（已选 ${this.selected.length} 只），支持搜中文名 / 序号 / 备注`
        : `点击选择精灵，支持搜中文名 / 序号 / 备注`;
      const rawTyped = parseRawPids(q);
      let directHtml = "";
      if (this.mode === "multi" && rawTyped.length && !items.some(x => rawTyped.includes(String(x.id)))) {
        directHtml = `
          <div class="pet-picker-opt pet-picker-direct" data-direct-add="1">
            <div class="pet-picker-opt-info">
              <div class="pet-picker-opt-name">➕ 直接添加输入的序号：${escHtml(rawTyped.map(x => "#" + x).join("、"))}</div>
              <div class="pet-picker-opt-sub">支持隐藏/测试序号，可直接加入批量列表</div>
            </div>
          </div>`;
      }
      if (!items.length && !directHtml) {
        menu.innerHTML = `
          <div class="pet-picker-head">${headTip}</div>
          <div class="pet-picker-status">未匹配到「${escHtml(q)}」，换个关键词或直接输入纯数字序号试试</div>`;
        return;
      }
      const rows = items.map((p, idx) => {
        const isSel = selSet.has(String(p.id));
        const isHi = idx === this.highlightIdx;
        const ava = p.avatar_src
          ? `<img src="${escHtml(p.avatar_src)}" loading="lazy" alt="" onerror="this.style.display='none'" />`
          : `<span>#${escHtml(p.id)}</span>`;
        const note = p.special_note ? `<div class="pet-picker-opt-note">💡 ${escHtml(p.special_note)}</div>` : "";
        return `
          <div class="pet-picker-opt${isHi ? " hi" : ""}${isSel ? " sel" : ""}" data-opt-idx="${idx}">
            <div class="pet-picker-opt-ava">${ava}</div>
            <div class="pet-picker-opt-info">
              <div class="pet-picker-opt-top">
                <span class="pet-picker-opt-name">${escHtml(p.name)}</span>
                <span class="pet-picker-opt-id">#${escHtml(p.id)}</span>
                ${statusBadgesHtml(p)}
              </div>
              ${note}
            </div>
            ${this.mode === "multi" ? `<span class="pet-picker-opt-chk">${isSel ? "✓ 已选" : "+ 选用"}</span>` : ""}
          </div>`;
      }).join("");

      menu.innerHTML = `<div class="pet-picker-head">${headTip}</div>${directHtml}<div class="pet-picker-list">${rows}</div>`;
      const dirEl = menu.querySelector("[data-direct-add]");
      if (dirEl) {
        dirEl.addEventListener("click", async () => {
          for (const pid of rawTyped) await this.addPid(pid);
          this._renderMenu(this.lastResults, "");
        });
      }
      menu.querySelectorAll("[data-opt-idx]").forEach(el => {
        el.addEventListener("click", () => {
          const i = parseInt(el.getAttribute("data-opt-idx"), 10);
          const item = this.lastResults[i];
          if (item) this.toggleItem(item);
        });
      });
    }

    _bindEvents() {
      this.inputEl.addEventListener("focus", () => {
        this._openMenu();
      });
      this.inputEl.addEventListener("input", () => {
        if (this.mode === "single") {
          const v = this.inputEl.value.trim();
          if (!v) this.selected = [];
        }
        if (document.activeElement === this.inputEl) {
          this._openMenu();
        }
      });
      this.inputEl.addEventListener("keydown", async (e) => {
        if (e.key === "Escape") {
          closeActiveMenu();
          return;
        }
        if (e.key === "ArrowDown") {
          if (!ACTIVE_POP || ACTIVE_POP.inst !== this) {
            this._openMenu();
            return;
          }
          if (this.lastResults.length) {
            e.preventDefault();
            this.highlightIdx = (this.highlightIdx + 1) % this.lastResults.length;
            this._renderMenu(this.lastResults, this.inputEl.value.trim());
          }
          return;
        }
        if (e.key === "ArrowUp") {
          if (ACTIVE_POP && ACTIVE_POP.inst === this && this.lastResults.length) {
            e.preventDefault();
            this.highlightIdx = (this.highlightIdx - 1 + this.lastResults.length) % this.lastResults.length;
            this._renderMenu(this.lastResults, this.inputEl.value.trim());
          }
          return;
        }
        if (e.key === "Enter") {
          const v = this.inputEl.value.trim();
          if (this.mode === "multi") {
            const rawIds = parseRawPids(v);
            if (rawIds.length && (!ACTIVE_POP || !this.lastResults.length || rawIds.length > 1)) {
              e.preventDefault();
              for (const pid of rawIds) await this.addPid(pid);
              this._triggerSearch();
              return;
            }
            if (ACTIVE_POP && ACTIVE_POP.inst === this && this.lastResults[this.highlightIdx]) {
              e.preventDefault();
              this.toggleItem(this.lastResults[this.highlightIdx]);
              return;
            }
          } else {
            // Single mode: if user typed non-numeric Chinese query and hits Enter, pick top match
            if (v && !/^\d+$/.test(v) && ACTIVE_POP && ACTIVE_POP.inst === this && this.lastResults[this.highlightIdx]) {
              e.preventDefault();
              this.addItem(this.lastResults[this.highlightIdx]);
            }
          }
        }
      });
    }
  }

  document.addEventListener("mousedown", (e) => {
    if (!ACTIVE_POP) return;
    if (ACTIVE_POP.menuEl.contains(e.target) || ACTIVE_POP.inst.inputEl.contains(e.target)) {
      return;
    }
    closeActiveMenu();
  });
  window.addEventListener("scroll", () => {
    if (ACTIVE_POP) positionMenu(ACTIVE_POP.inst.inputEl, ACTIVE_POP.menuEl);
  }, true);
  window.addEventListener("resize", () => {
    if (ACTIVE_POP) positionMenu(ACTIVE_POP.inst.inputEl, ACTIVE_POP.menuEl);
  });

  window.PetPicker = {
    attach(inputId, opts = {}) {
      const el = document.getElementById(inputId);
      if (!el) return null;
      if (REGISTRY.has(inputId)) return REGISTRY.get(inputId);
      const inst = new PickerInstance(el, opts);
      REGISTRY.set(inputId, inst);
      return inst;
    },
    get(inputId) {
      return REGISTRY.get(inputId) || null;
    },
    getIds(inputId) {
      const inst = REGISTRY.get(inputId);
      if (inst) return inst.getIds();
      const el = document.getElementById(inputId);
      return el ? parseRawPids(el.value) : [];
    },
    addPid(inputId, pid, meta) {
      const inst = REGISTRY.get(inputId);
      if (inst) return inst.addPid(pid, meta);
      const el = document.getElementById(inputId);
      if (el) {
        el.value = String(pid || "");
        el.dispatchEvent(new Event("input", { bubbles: true }));
      }
    },
    setPids(inputId, pids) {
      const inst = REGISTRY.get(inputId);
      if (inst) return inst.setPids(pids);
      const el = document.getElementById(inputId);
      if (el) {
        el.value = Array.isArray(pids) ? pids.join(",") : String(pids || "");
        el.dispatchEvent(new Event("input", { bubbles: true }));
      }
    },
    clear(inputId) {
      const inst = REGISTRY.get(inputId);
      if (inst) inst.clear();
    },
    clearCache() {
      QUERY_CACHE.clear();
    },
    closeAll: closeActiveMenu,
  };
})();
