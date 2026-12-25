/* SeerSkin Studio — WYSIWYG Battle Result 6-Slot Layout & Transparent PNG Overlay Editor (P5R-style) */
(function () {
  "use strict";

  const CW = 1136;
  const CH = 640;

  const esc = (s) =>
    String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");

  const state = {
    loaded: false,
    active: false,
    presets: [],
    layout: null,
    selectedIdx: 0,
    showGuides: true,
    overlayAlphaPreview: 1.0,
    // Image caches
    petImgs: {}, // pid -> Image (half -> body -> avatar fallback)
    overlayImg: null,
    overlaySrcKey: "",
    // Drag interaction
    dragMode: null, // "move" | "resize_tl" | "resize_tr" | "resize_bl" | "resize_br" | "rotate"
    dragStart: null,
    slotSnapshot: null,
    dragPreLayout: null,
    slotOrder: [0, 1, 2, 3, 4, 5],
    tabDrag: null,
    pidInputTimer: null,
    undoStack: [],
    verBump: 1,
  };

  const SLOT_FRAME_KEYS = [
    "x",
    "y",
    "w",
    "h",
    "rot",
    "pet_scale",
    "pet_ox",
    "pet_oy",
    "upright_pet",
    "z_order",
    "visible",
  ];

  function cloneLayout(lay) {
    return lay ? JSON.parse(JSON.stringify(lay)) : null;
  }

  function makeUndoSnap() {
    if (!state.layout) return null;
    return {
      layout: cloneLayout(state.layout),
      slotOrder: [...state.slotOrder],
    };
  }

  function pushUndo(customSnap) {
    let snap = customSnap || makeUndoSnap();
    if (!snap) return;
    if (!snap.layout) {
      snap = { layout: snap, slotOrder: [...state.slotOrder] };
    }
    state.undoStack.push(snap);
    if (state.undoStack.length > 30) state.undoStack.shift();
    updateUndoBtn();
  }

  function updateUndoBtn() {
    const btn = document.getElementById("btn-br-undo");
    if (!btn) return;
    btn.disabled = state.undoStack.length === 0;
    btn.textContent = state.undoStack.length > 0 ? `↩️ 撤销 (${state.undoStack.length})` : "↩️ 撤销";
  }

  function undo() {
    if (!state.undoStack.length) {
      toast("没有可撤销的步骤了", "info");
      return;
    }
    const snap = state.undoStack.pop();
    state.layout = snap.layout || snap;
    state.slotOrder =
      Array.isArray(snap.slotOrder) && snap.slotOrder.length === 6
        ? [...snap.slotOrder]
        : [0, 1, 2, 3, 4, 5];
    state.verBump++;
    loadOverlayPreview(state.layout.overlay_png_path);
    (state.layout.preview_pids || []).forEach((p) => loadPetPreviewImage(p, false));
    updateUndoBtn();
    syncInspectorUI({ forcePidInput: true });
    drawCanvas();
    toast("已撤销上一步改动", "ok");
  }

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
      toastTxt.textContent = busyText || "正在写入战斗结算资源包，请稍候...";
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

  function loadPetPreviewImage(pid, forceReload = false) {
    const pidS = String(pid || "").trim();
    if (!pidS || !/^\d+$/.test(pidS)) return null;
    if (!forceReload && state.petImgs[pidS]) return state.petImgs[pidS];
    const entry = { img: null, ready: false, kind: "loading" };
    state.petImgs[pidS] = entry;

    const vq = state.verBump || 1;
    const tryUrls = [
      { url: `/api/pa/pet_art_preview/pet_half/${pidS}?full=1&v=${vq}`, kind: "half" },
      { url: `/api/pa/pet_art_preview/pet_body/${pidS}?v=${vq}`, kind: "body" },
      { url: `/api/head/${pidS}?v=${vq}`, kind: "avatar" },
      { url: `/api/avatar/${pidS}?v=${vq}`, kind: "avatar" },
    ];
    let idx = 0;
    const next = () => {
      // Ignore stale loader if another forceReload replaced this entry
      if (state.petImgs[pidS] !== entry) return;
      if (idx >= tryUrls.length) {
        entry.kind = "none";
        updateSlotArtHint();
        drawCanvas();
        return;
      }
      const cur = tryUrls[idx++];
      const im = new Image();
      im.onload = () => {
        if (state.petImgs[pidS] !== entry) return;
        entry.img = im;
        entry.ready = true;
        entry.kind = cur.kind;
        updateSlotArtHint();
        drawCanvas();
      };
      im.onerror = next;
      im.src = cur.url;
    };
    next();
    return entry;
  }

  function loadOverlayPreview(path) {
    const p = String(path || "").trim();
    const key = p + "#" + state.verBump;
    if (!p) {
      state.overlayImg = null;
      state.overlaySrcKey = "";
      drawCanvas();
      return;
    }
    if (state.overlaySrcKey === key && state.overlayImg) return;
    state.overlaySrcKey = key;
    const im = new Image();
    im.onload = () => {
      if (state.overlaySrcKey === key) {
        state.overlayImg = im;
        drawCanvas();
      }
    };
    im.onerror = () => {
      if (state.overlaySrcKey === key) {
        state.overlayImg = null;
        drawCanvas();
      }
    };
    im.src = `/api/bresult/overlay_preview?path=${encodeURIComponent(p)}&v=${state.verBump}`;
  }

  // ---- Coordinate helpers ----
  function canvasPointFromEvent(e) {
    const cv = document.getElementById("bresult-canvas");
    if (!cv) return { x: 0, y: 0 };
    const r = cv.getBoundingClientRect();
    return {
      x: ((e.clientX - r.left) / Math.max(1, r.width)) * CW,
      y: ((e.clientY - r.top) / Math.max(1, r.height)) * CH,
    };
  }

  function toSlotLocal(slot, px, py) {
    const dx = px - slot.x;
    const dy = py - slot.y;
    const rad = (-slot.rot * Math.PI) / 180;
    const cos = Math.cos(rad);
    const sin = Math.sin(rad);
    return { x: dx * cos - dy * sin, y: dx * sin + dy * cos };
  }

  function toCanvasWorld(slot, lx, ly) {
    const rad = (slot.rot * Math.PI) / 180;
    const cos = Math.cos(rad);
    const sin = Math.sin(rad);
    return { x: slot.x + lx * cos - ly * sin, y: slot.y + lx * sin + ly * cos };
  }

  // ---- Draw full 1136x640 BattleResultPVE preview ----
  function drawCanvas() {
    const cv = document.getElementById("bresult-canvas");
    if (!cv || !state.layout) return;
    const ctx = cv.getContext("2d");
    const lay = state.layout;

    // 1. Dark studio backdrop
    const grad = ctx.createLinearGradient(0, 0, CW, CH);
    grad.addColorStop(0, "#090f1d");
    grad.addColorStop(0.6, "#101b30");
    grad.addColorStop(1, "#0b1324");
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, CW, CH);

    // Subtle alignment grid when guides enabled
    if (state.showGuides) {
      ctx.save();
      ctx.strokeStyle = "rgba(148,163,184,0.08)";
      ctx.lineWidth = 1;
      for (let gx = 80; gx < CW; gx += 80) {
        ctx.beginPath();
        ctx.moveTo(gx, 0);
        ctx.lineTo(gx, CH);
        ctx.stroke();
      }
      for (let gy = 80; gy < CH; gy += 80) {
        ctx.beginPath();
        ctx.moveTo(0, gy);
        ctx.lineTo(CW, gy);
        ctx.stroke();
      }
      ctx.restore();
    }

    // 2. Draw 6 pet slots sorted by z_order
    const ordered = [...lay.slots].sort((a, b) => (a.z_order - b.z_order) || (a.index - b.index));
    const pids = lay.preview_pids || [];

    for (const s of ordered) {
      if (!s.visible) continue;
      ctx.save();
      ctx.translate(s.x, s.y);
      ctx.rotate((s.rot * Math.PI) / 180);

      // Clip to viewport rectangle
      ctx.beginPath();
      ctx.rect(-s.w / 2, -s.h / 2, s.w, s.h);
      ctx.clip();

      // Original dark slot card background
      if (!lay.hide_slot_bg) {
        const sg = ctx.createLinearGradient(0, -s.h / 2, 0, s.h / 2);
        sg.addColorStop(0, "rgba(30,41,59,0.78)");
        sg.addColorStop(1, "rgba(15,23,42,0.88)");
        ctx.fillStyle = sg;
        ctx.fillRect(-s.w / 2, -s.h / 2, s.w, s.h);
      }

      // Draw pet portrait inside grpPetContainer
      const pid = pids[s.index] || "";
      const pEntry = loadPetPreviewImage(pid);
      if (pEntry && pEntry.ready && pEntry.img) {
        ctx.save();
        ctx.translate(s.pet_ox || 0, s.pet_oy || 0);
        if (s.upright_pet && Math.abs(s.rot) > 0.01) {
          ctx.rotate((-s.rot * Math.PI) / 180);
        }
        const sc = s.pet_scale || 1.0;
        ctx.scale(sc, sc);
        const im = pEntry.img;
        // Approximate Unity BattleResultPVEPetItem sizing: half fills height, body fits width/height
        let dw, dh;
        if (pEntry.kind === "half") {
          const baseScale = Math.max(s.w / im.width, s.h / im.height);
          dw = im.width * baseScale;
          dh = im.height * baseScale;
        } else {
          const baseScale = Math.min((s.w * 1.35) / im.width, (s.h * 0.72) / im.height);
          dw = im.width * baseScale;
          dh = im.height * baseScale;
        }
        ctx.drawImage(im, -dw / 2, -dh / 2, dw, dh);
        ctx.restore();
      } else {
        ctx.fillStyle = "rgba(148,163,184,0.45)";
        ctx.font = "bold 18px sans-serif";
        ctx.textAlign = "center";
        const loadingTxt = pEntry && pEntry.kind === "loading" && pid ? `加载立绘 #${pid}...` : `槽位 ${s.index + 1}`;
        ctx.fillText(loadingTxt, 0, 0);
      }

      // Original top/bottom dark vignette
      if (!lay.hide_slot_vignette) {
        const tg = ctx.createLinearGradient(0, -s.h / 2, 0, -s.h / 2 + 160);
        tg.addColorStop(0, "rgba(2,6,23,0.72)");
        tg.addColorStop(1, "rgba(2,6,23,0)");
        ctx.fillStyle = tg;
        ctx.fillRect(-s.w / 2, -s.h / 2, s.w, 160);

        const bg = ctx.createLinearGradient(0, s.h / 2 - 170, 0, s.h / 2);
        bg.addColorStop(0, "rgba(2,6,23,0)");
        bg.addColorStop(1, "rgba(2,6,23,0.82)");
        ctx.fillStyle = bg;
        ctx.fillRect(-s.w / 2, s.h / 2 - 170, s.w, 170);
      }

      // Original Lv.100 & yellow exp bar preview
      if (!lay.hide_slot_stats) {
        const by = s.h / 2 - 58;
        ctx.fillStyle = "#facc15";
        ctx.fillRect(-s.w / 2, by, s.w, 4);
        ctx.fillStyle = "#f8fafc";
        ctx.font = "bold 14px sans-serif";
        ctx.textAlign = "left";
        ctx.fillText("Lv.100", -s.w / 2 + 6, by - 6);
      }

      ctx.restore();

      // Subtle slot border & slot number badge when guides enabled
      if (state.showGuides) {
        ctx.save();
        ctx.translate(s.x, s.y);
        ctx.rotate((s.rot * Math.PI) / 180);
        ctx.strokeStyle = s.index === state.selectedIdx ? "#22d3ee" : "rgba(148,163,184,0.4)";
        ctx.lineWidth = s.index === state.selectedIdx ? 2.5 : 1;
        ctx.strokeRect(-s.w / 2, -s.h / 2, s.w, s.h);
        // Slot badge
        ctx.fillStyle = s.index === state.selectedIdx ? "#0891b2" : "rgba(15,23,42,0.82)";
        ctx.fillRect(-s.w / 2 + 4, -s.h / 2 + 4, 28, 22);
        ctx.fillStyle = "#ffffff";
        ctx.font = "bold 13px sans-serif";
        ctx.textAlign = "center";
        ctx.fillText(`${s.index + 1}`, -s.w / 2 + 18, -s.h / 2 + 20);
        ctx.restore();
      }
    }

    // 3. Full-screen transparent foreground PNG overlay (drawn ABOVE the 6 pets!)
    if (state.overlayImg) {
      ctx.save();
      ctx.globalAlpha = state.overlayAlphaPreview;
      const im = state.overlayImg;
      const fit = lay.overlay_fit || "stretch";
      if (fit === "stretch") {
        ctx.drawImage(im, 0, 0, CW, CH);
      } else if (fit === "cover") {
        const sc = Math.max(CW / im.width, CH / im.height);
        const dw = im.width * sc;
        const dh = im.height * sc;
        ctx.drawImage(im, (CW - dw) / 2, (CH - dh) / 2, dw, dh);
      } else {
        const sc = Math.min(CW / im.width, CH / im.height);
        const dw = im.width * sc;
        const dh = im.height * sc;
        ctx.drawImage(im, (CW - dw) / 2, (CH - dh) / 2, dw, dh);
      }
      ctx.restore();
    } else if (!lay.hide_right_shade) {
      // Original right-side dark panel gradient hint
      const rg = ctx.createLinearGradient(730, 0, CW, 0);
      rg.addColorStop(0, "rgba(9,15,29,0.2)");
      rg.addColorStop(0.25, "rgba(9,15,29,0.75)");
      rg.addColorStop(1, "rgba(9,15,29,0.88)");
      ctx.fillStyle = rg;
      ctx.fillRect(738, 0, CW - 738, CH);
    }

    // 4. Right-side Victory/Defeat UI ghost reference (above overlay, just like in-game!)
    if (state.showGuides) {
      ctx.save();
      ctx.strokeStyle = "rgba(248,250,252,0.22)";
      ctx.setLineDash([6, 4]);
      ctx.strokeRect(755, 36, 355, 560);
      ctx.setLineDash([]);
      ctx.fillStyle = "rgba(248,250,252,0.55)";
      ctx.font = "bold 36px sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("胜 利 / 失 败", 935, 160);
      ctx.font = "13px sans-serif";
      ctx.fillStyle = "rgba(148,163,184,0.72)";
      ctx.fillText("（游戏原生结算文字与奖励区 · 自动浮于前景 PNG 之上）", 935, 200);
      ctx.fillText("点击任意位置继续", 935, 578);
      ctx.restore();
    }

    // 5. Interactive handles for selected slot
    const sel = lay.slots[state.selectedIdx];
    if (sel && sel.visible) {
      ctx.save();
      ctx.translate(sel.x, sel.y);
      ctx.rotate((sel.rot * Math.PI) / 180);
      ctx.strokeStyle = "#38bdf8";
      ctx.lineWidth = 2.5;
      ctx.strokeRect(-sel.w / 2, -sel.h / 2, sel.w, sel.h);

      // 4 corner resize handles
      const corners = [
        [-sel.w / 2, -sel.h / 2],
        [sel.w / 2, -sel.h / 2],
        [-sel.w / 2, sel.h / 2],
        [sel.w / 2, sel.h / 2],
      ];
      ctx.fillStyle = "#38bdf8";
      ctx.strokeStyle = "#0f172a";
      ctx.lineWidth = 2;
      for (const [hx, hy] of corners) {
        ctx.beginPath();
        ctx.arc(hx, hy, 7, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
      }
      // Top rotation handle
      const rotY = -sel.h / 2 - 28;
      ctx.beginPath();
      ctx.moveTo(0, -sel.h / 2);
      ctx.lineTo(0, rotY);
      ctx.strokeStyle = "#34d399";
      ctx.lineWidth = 2;
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(0, rotY, 8, 0, Math.PI * 2);
      ctx.fillStyle = "#10b981";
      ctx.fill();
      ctx.strokeStyle = "#0f172a";
      ctx.stroke();
      ctx.restore();
    }
  }

  // ---- Mouse interaction on Canvas ----
  function bindCanvasEvents() {
    const cv = document.getElementById("bresult-canvas");
    if (!cv || cv._bresultBound) return;
    cv._bresultBound = true;

    cv.addEventListener("mousedown", (e) => {
      if (!state.layout) return;
      const pt = canvasPointFromEvent(e);
      const sel = state.layout.slots[state.selectedIdx];

      // 1. Check handles of currently selected slot first
      if (sel && sel.visible) {
        const loc = toSlotLocal(sel, pt.x, pt.y);
        const rotHandleDist = Math.hypot(loc.x, loc.y - (-sel.h / 2 - 28));
        if (rotHandleDist <= 16) {
          state.dragMode = "rotate";
          state.dragStart = pt;
          state.slotSnapshot = { ...sel };
          state.dragPreLayout = makeUndoSnap();
          return;
        }
        const cornerDefs = [
          { mode: "resize_tl", x: -sel.w / 2, y: -sel.h / 2 },
          { mode: "resize_tr", x: sel.w / 2, y: -sel.h / 2 },
          { mode: "resize_bl", x: -sel.w / 2, y: sel.h / 2 },
          { mode: "resize_br", x: sel.w / 2, y: sel.h / 2 },
        ];
        for (const c of cornerDefs) {
          if (Math.hypot(loc.x - c.x, loc.y - c.y) <= 14) {
            state.dragMode = c.mode;
            state.dragStart = pt;
            state.slotSnapshot = { ...sel };
            state.dragPreLayout = makeUndoSnap();
            return;
          }
        }
      }

      // 2. Hit test slots from topmost z_order downward
      const desc = [...state.layout.slots].sort((a, b) => (b.z_order - a.z_order) || (b.index - a.index));
      for (const s of desc) {
        if (!s.visible) continue;
        const loc = toSlotLocal(s, pt.x, pt.y);
        if (Math.abs(loc.x) <= s.w / 2 && Math.abs(loc.y) <= s.h / 2) {
          state.selectedIdx = s.index;
          state.dragMode = "move";
          state.dragStart = pt;
          state.slotSnapshot = { ...s };
          state.dragPreLayout = makeUndoSnap();
          syncInspectorUI({ forcePidInput: true });
          drawCanvas();
          return;
        }
      }
    });

    window.addEventListener("mousemove", (e) => {
      if (!state.dragMode || !state.layout) return;
      const pt = canvasPointFromEvent(e);
      const s = state.layout.slots[state.selectedIdx];
      const snap = state.slotSnapshot;
      if (!s || !snap) return;

      if (state.dragMode === "move") {
        s.x = Math.round((snap.x + (pt.x - state.dragStart.x)) * 2) / 2;
        s.y = Math.round((snap.y + (pt.y - state.dragStart.y)) * 2) / 2;
      } else if (state.dragMode === "rotate") {
        const ang = (Math.atan2(pt.y - snap.y, pt.x - snap.x) * 180) / Math.PI + 90;
        let norm = ((ang + 180) % 360) - 180;
        if (e.shiftKey) norm = Math.round(norm / 5) * 5;
        s.rot = Math.round(norm * 2) / 2;
      } else if (state.dragMode.startsWith("resize_")) {
        const loc = toSlotLocal(snap, pt.x, pt.y);
        const dirX = state.dragMode.endsWith("r") ? 1 : -1;
        const dirY = state.dragMode.includes("_b") ? 1 : -1;
        const oppX = -dirX * (snap.w / 2);
        const oppY = -dirY * (snap.h / 2);
        const newW = Math.max(36, Math.min(1100, (loc.x - oppX) * dirX));
        const newH = Math.max(36, Math.min(800, (loc.y - oppY) * dirY));
        const newMidLocalX = oppX + (dirX * newW) / 2;
        const newMidLocalY = oppY + (dirY * newH) / 2;
        const newWorld = toCanvasWorld(snap, newMidLocalX, newMidLocalY);
        s.w = Math.round(newW);
        s.h = Math.round(newH);
        s.x = Math.round(newWorld.x * 2) / 2;
        s.y = Math.round(newWorld.y * 2) / 2;
      }
      syncInspectorUI();
      drawCanvas();
    });

    window.addEventListener("mouseup", () => {
      if (state.dragMode && state.dragPreLayout && state.layout) {
        const cur = state.layout.slots[state.selectedIdx];
        const pre = state.slotSnapshot;
        if (cur && pre && (cur.x !== pre.x || cur.y !== pre.y || cur.w !== pre.w || cur.h !== pre.h || cur.rot !== pre.rot)) {
          pushUndo(state.dragPreLayout);
        }
      }
      state.dragMode = null;
      state.dragStart = null;
      state.slotSnapshot = null;
      state.dragPreLayout = null;
    });

    window.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z" && !e.shiftKey) {
        const panel = document.getElementById("bat-sub-result_layout");
        if (panel && panel.classList.contains("active")) {
          const tag = (document.activeElement && document.activeElement.tagName) || "";
          if (tag !== "INPUT" && tag !== "TEXTAREA") {
            e.preventDefault();
            undo();
          }
        }
      }
    });

    cv.addEventListener(
      "wheel",
      (e) => {
        if (!state.layout) return;
        e.preventDefault();
        const s = state.layout.slots[state.selectedIdx];
        if (!s) return;
        const delta = e.deltaY < 0 ? 0.05 : -0.05;
        s.pet_scale = Math.max(0.25, Math.min(3.5, Math.round((s.pet_scale + delta) * 100) / 100));
        syncInspectorUI();
        drawCanvas();
      },
      { passive: false }
    );
  }

  function renderPresetGallery() {
    const box = document.getElementById("br-preset-gallery");
    if (!box || !state.presets || !state.presets.length) return;
    const curOv = String((state.layout && state.layout.overlay_png_path) || "");
    const curName = String((state.layout && state.layout.name) || "");
    box.innerHTML = state.presets
      .map((p) => {
        const hasBuiltin = !!(p.overlay_png_path && String(p.overlay_png_path).startsWith("builtin://"));
        const isSel = hasBuiltin ? curOv === p.overlay_png_path : !curOv && curName === p.name;
        const borderCss = isSel
          ? "border:1.5px solid var(--accent);background:rgba(59,130,246,0.12);box-shadow:0 0 0 2px rgba(59,130,246,0.16)"
          : "border:1px solid var(--border);background:var(--bg)";
        const thumbHtml = hasBuiltin
          ? `<img src="/api/bresult/overlay_preview?path=${encodeURIComponent(p.overlay_png_path)}" alt="" style="width:56px;height:32px;border-radius:5px;object-fit:cover;background:#0b1120;border:1px solid rgba(255,255,255,0.14);flex-shrink:0" />`
          : `<div style="width:36px;height:32px;border-radius:5px;background:rgba(148,163,184,0.14);display:flex;align-items:center;justify-content:center;font-size:15px;flex-shrink:0">${esc((p.name || "").split(" ")[0] || "📐")}</div>`;
        const tagText = p.short_tag || (hasBuiltin ? "内置透明框" : "无框底板");
        const tagCls = hasBuiltin ? "color:#0d9488" : "color:var(--text-sec)";
        return `<button type="button" onclick="battleResultStudio.applyPreset('${esc(p.id)}')" title="${esc(p.desc || p.name)}" style="display:flex;align-items:center;gap:8px;padding:5px 9px;border-radius:9px;cursor:pointer;text-align:left;transition:all .15s;${borderCss}">
          ${thumbHtml}
          <div style="line-height:1.25">
            <div style="font-size:12px;font-weight:700;color:var(--text)">${esc(p.name)}</div>
            <div style="font-size:10.5px;${tagCls}">${esc(tagText)}</div>
          </div>
        </button>`;
      })
      .join("");
  }

  // ---- Slot tabs rendering & smooth pointer-slide reordering ----
  function swapSlotPositions(idxA, idxB) {
    if (!state.layout || idxA === idxB) return false;
    const sA = state.layout.slots[idxA];
    const sB = state.layout.slots[idxB];
    if (!sA || !sB) return false;

    // 1. Swap visual layout box geometry between the two backpack slots so the two pets
    //    immediately trade frames on canvas AND in-game BattleResultPVE!
    for (const k of SLOT_FRAME_KEYS) {
      const tmp = sA[k];
      sA[k] = sB[k];
      sB[k] = tmp;
    }

    // 2. Swap their visual order in the slot-pill strip
    const posA = state.slotOrder.indexOf(idxA);
    const posB = state.slotOrder.indexOf(idxB);
    if (posA >= 0 && posB >= 0) {
      state.slotOrder[posA] = idxB;
      state.slotOrder[posB] = idxA;
    }
    return true;
  }

  function renderSlotTabs() {
    const tabsEl = document.getElementById("br-slot-tabs");
    const lay = state.layout;
    if (!tabsEl || !lay) return;
    if (!Array.isArray(state.slotOrder) || state.slotOrder.length !== 6) {
      state.slotOrder = [0, 1, 2, 3, 4, 5];
    }
    const draggingIdx = state.tabDrag && state.tabDrag.moved ? state.tabDrag.slotIdx : -1;
    const vq = state.verBump || 1;
    const nm = window.NAME_MAP || {};
    tabsEl.innerHTML = state.slotOrder
      .map((slotIdx, visualPos) => {
        const s = lay.slots[slotIdx];
        if (!s) return "";
        const pid = String((lay.preview_pids || [])[s.index] || "").trim();
        const petName = pid && nm[pid] ? nm[pid] : "";
        const active = s.index === state.selectedIdx;
        const isDragging = s.index === draggingIdx;
        const dragStyle = isDragging
          ? "transform:scale(1.06);box-shadow:0 6px 16px rgba(59,130,246,0.38);z-index:5;cursor:grabbing;outline:2px solid var(--accent);"
          : "cursor:grab;";
        const tip = `第 ${visualPos + 1} 格 · 背包 ${s.index + 1}号位${petName ? "（" + petName + "）" : ""} · 点选编辑 / 按住滑动调换框位`;
        const avaHtml = pid
          ? `<img src="/api/head/${esc(pid)}?v=${vq}" style="width:19px;height:19px;border-radius:4px;object-fit:cover;pointer-events:none;flex-shrink:0" onerror="if(!this.dataset.fb){this.dataset.fb='1';this.src='/api/avatar/${esc(pid)}?v=${vq}';}else{this.style.display='none';}" />`
          : "";
        return `<button type="button" class="btn btn-sm br-slot-pill ${active ? "btn-primary" : ""}" data-slot-idx="${s.index}" title="${esc(tip)}" style="gap:5px;padding:4px 8px;user-select:none;touch-action:none;transition:transform .12s,box-shadow .12s;${dragStyle}">
            <span style="opacity:.45;font-size:11px;letter-spacing:-1px;pointer-events:none">⋮⋮</span>
            ${avaHtml}
            <span style="pointer-events:none">${s.index + 1}号位</span>
          </button>`;
      })
      .join("");
  }

  function bindSlotTabsDrag() {
    const tabsEl = document.getElementById("br-slot-tabs");
    if (!tabsEl || tabsEl._brDragBound) return;
    tabsEl._brDragBound = true;

    tabsEl.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || !state.layout) return;
      const btn = e.target.closest(".br-slot-pill");
      if (!btn) return;
      const slotIdx = parseInt(btn.getAttribute("data-slot-idx"), 10);
      if (Number.isNaN(slotIdx)) return;
      e.preventDefault();
      state.tabDrag = {
        slotIdx,
        pointerId: e.pointerId,
        startX: e.clientX,
        startY: e.clientY,
        moved: false,
        swapped: false,
        preSnap: makeUndoSnap(),
        lastSwapTarget: -1,
        lastSwapAt: 0,
      };
    });

    window.addEventListener("pointermove", (e) => {
      const td = state.tabDrag;
      if (!td || !state.layout) return;
      if (!td.moved) {
        if (Math.hypot(e.clientX - td.startX, e.clientY - td.startY) < 6) return;
        td.moved = true;
        state.selectedIdx = td.slotIdx;
        document.body.style.cursor = "grabbing";
        syncInspectorUI({ forcePidInput: true });
        drawCanvas();
      }
      const tabs = document.getElementById("br-slot-tabs");
      if (!tabs) return;
      const pills = Array.from(tabs.querySelectorAll(".br-slot-pill"));
      const now = Date.now();
      let hoveredIdx = -1;
      for (const el of pills) {
        const idx = parseInt(el.getAttribute("data-slot-idx"), 10);
        if (idx === td.slotIdx) continue;
        const r = el.getBoundingClientRect();
        if (e.clientX >= r.left - 3 && e.clientX <= r.right + 3 && e.clientY >= r.top - 3 && e.clientY <= r.bottom + 3) {
          hoveredIdx = idx;
          break;
        }
      }
      if (hoveredIdx < 0) {
        td.lastSwapTarget = -1;
        return;
      }
      if (hoveredIdx === td.lastSwapTarget && now - td.lastSwapAt < 260) {
        return;
      }
      if (swapSlotPositions(td.slotIdx, hoveredIdx)) {
        td.swapped = true;
        td.lastSwapTarget = hoveredIdx;
        td.lastSwapAt = now;
        syncInspectorUI({ forcePidInput: false });
        drawCanvas();
      }
    });

    const finishTabDrag = () => {
      const td = state.tabDrag;
      if (!td) return;
      state.tabDrag = null;
      document.body.style.cursor = "";
      if (!td.moved) {
        selectSlot(td.slotIdx);
        return;
      }
      if (td.swapped && td.preSnap) {
        pushUndo(td.preSnap);
        toast("已滑动调换槽位版面位置（可点「↩️ 撤销」或 Ctrl+Z 还原）", "ok");
      }
      syncInspectorUI({ forcePidInput: true });
      drawCanvas();
    };

    window.addEventListener("pointerup", finishTabDrag);
    window.addEventListener("pointercancel", finishTabDrag);
  }

  // ---- Inspector & UI sync ----
  function syncInspectorUI(opts = {}) {
    const lay = state.layout;
    if (!lay) return;
    renderPresetGallery();
    renderSlotTabs();

    const s = lay.slots[state.selectedIdx];
    if (!s) return;
    const setVal = (id, v) => {
      const el = document.getElementById(id);
      if (el) el.value = v;
    };
    const setChk = (id, v) => {
      const el = document.getElementById(id);
      if (el) el.checked = !!v;
    };
    const nameEl = document.getElementById("br-layout-name");
    if (nameEl && document.activeElement !== nameEl) {
      nameEl.value = lay.name || "";
    }
    const pidEl = document.getElementById("br-slot-pid");
    if (pidEl && (opts.forcePidInput || document.activeElement !== pidEl)) {
      pidEl.value = (lay.preview_pids || [])[s.index] || "";
    }
    setVal("br-s-x", s.x);
    setVal("br-s-y", s.y);
    setVal("br-s-w", s.w);
    setVal("br-s-h", s.h);
    setVal("br-s-rot", s.rot);
    setVal("br-s-rot-rng", s.rot);
    setVal("br-s-pscale", s.pet_scale);
    setVal("br-s-pscale-rng", s.pet_scale);
    setVal("br-s-pox", s.pet_ox);
    setVal("br-s-poy", s.pet_oy);
    setChk("br-s-upright", s.upright_pet);
    setChk("br-s-visible", s.visible);

    const zTag = document.getElementById("br-s-ztag");
    if (zTag) zTag.textContent = `层级 z=${s.z_order}`;

    setChk("br-hide-bg", lay.hide_slot_bg);
    setChk("br-hide-vig", lay.hide_slot_vignette);
    setChk("br-hide-stats", lay.hide_slot_stats);
    setChk("br-hide-rshade", lay.hide_right_shade);
    setVal("br-ov-fit", lay.overlay_fit || "stretch");

    const ovBadge = document.getElementById("br-ov-status");
    const clrBtn = document.getElementById("btn-br-clear-ov");
    if (ovBadge) {
      ovBadge.textContent = lay.overlay_png_path ? "已加载全屏透明前景 PNG ✓" : "未上传透明前景 PNG";
      ovBadge.className = "tag " + (lay.overlay_png_path ? "tag-teal" : "");
    }
    if (clrBtn) clrBtn.style.display = lay.overlay_png_path ? "" : "none";

    const stTag = document.getElementById("br-live-tag");
    const restBtn = document.getElementById("btn-br-restore");
    if (stTag) {
      stTag.textContent = state.active ? "🟢 自定义结算版式已生效" : "官方默认结算版式";
      stTag.className = "tag " + (state.active ? "tag-teal" : "");
    }
    if (restBtn) restBtn.style.display = state.active ? "" : "none";
    updateSlotArtHint();
  }

  function updateSlotArtHint() {
    const el = document.getElementById("br-slot-art-hint");
    if (!el || !state.layout) return;
    const pid = String((state.layout.preview_pids || [])[state.selectedIdx] || "").trim();
    if (!pid) {
      el.textContent = "💡 结算优先调用精灵半身图 (pet_half)，点右侧按钮可换成自定义插画。";
      return;
    }
    const nm = (window.NAME_MAP && window.NAME_MAP[pid]) || "";
    const label = nm ? `#${esc(pid)} ${esc(nm)}` : `#${esc(pid)}`;
    const pEntry = state.petImgs[pid];
    if (pEntry && pEntry.ready && pEntry.kind === "half") {
      el.innerHTML = `✨ <b>${label}</b> 拥有专属半身图 (<code>pet_half</code>)，结算优先展示此图；点右侧「改半身图」可换成自定义插画！`;
    } else if (pEntry && pEntry.ready && pEntry.kind === "body") {
      el.innerHTML = `💡 <b>${label}</b> 暂无半身图，结算回退展示全身立绘 (<code>pet_body</code>)；点右侧按钮可直接去替换立绘！`;
    } else if (pEntry && pEntry.kind === "loading") {
      el.innerHTML = `⏳ 正在加载 <b>${label}</b> 的半身像与头像...`;
    } else {
      el.innerHTML = `💡 点右侧「改半身图」可直接为 <b>${label}</b> 替换更贴合当前主题框的自定义插画。`;
    }
  }

  function applySlotPreviewPid(rawVal, opts = {}) {
    if (!state.layout) return;
    const s = state.layout.slots[state.selectedIdx];
    if (!s) return;
    const clean = String(rawVal || "").replace(/\D+/g, "");
    if (!clean) return;
    if (opts.petName && window.NAME_MAP) {
      window.NAME_MAP[clean] = opts.petName;
    }
    const prev = String((state.layout.preview_pids || [])[s.index] || "");
    if (prev === clean && !opts.forceRefresh) return;
    if (!Array.isArray(state.layout.preview_pids)) {
      state.layout.preview_pids = ["", "", "", "", "", ""];
    }
    state.layout.preview_pids[s.index] = clean;
    state.verBump++;
    // Always force fresh fetch so newly replaced pet_half / avatar reflects immediately
    loadPetPreviewImage(clean, true);
    renderSlotTabs();
    if (opts.syncInput) {
      const pidEl = document.getElementById("br-slot-pid");
      if (pidEl) pidEl.value = clean;
    }
    updateSlotArtHint();
    drawCanvas();
  }

  function jumpToEditPetHalf(forSelectedSlot) {
    const pid = forSelectedSlot && state.layout
      ? String((state.layout.preview_pids || [])[state.selectedIdx] || "").trim()
      : "";
    if (typeof window.switchPage === "function") {
      window.switchPage("profile_art");
    }
    if (window.profileRadarStudio && typeof window.profileRadarStudio.paJumpToPetArt === "function") {
      window.profileRadarStudio.paJumpToPetArt(pid);
    }
  }

  function selectSlot(idx) {
    state.selectedIdx = Math.max(0, Math.min(5, Number(idx) || 0));
    syncInspectorUI({ forcePidInput: true });
    drawCanvas();
  }

  function updateSlotField(field, val) {
    if (!state.layout) return;
    const s = state.layout.slots[state.selectedIdx];
    if (!s) return;
    if (field === "upright_pet" || field === "visible") {
      s[field] = !!val;
    } else if (field === "pid") {
      applySlotPreviewPid(val, { forceRefresh: true, syncInput: false });
      return;
    } else {
      const num = parseFloat(val);
      if (!Number.isNaN(num)) s[field] = num;
    }
    syncInspectorUI();
    drawCanvas();
  }

  function moveSlotZ(dir) {
    if (!state.layout) return;
    pushUndo();
    const ordered = [...state.layout.slots].sort((a, b) => (a.z_order - b.z_order) || (a.index - b.index));
    const pos = ordered.findIndex((s) => s.index === state.selectedIdx);
    if (pos < 0) return;
    if (dir === "top") {
      const [item] = ordered.splice(pos, 1);
      ordered.push(item);
    } else if (dir === "bottom") {
      const [item] = ordered.splice(pos, 1);
      ordered.unshift(item);
    } else if (dir === "up" && pos < ordered.length - 1) {
      [ordered[pos], ordered[pos + 1]] = [ordered[pos + 1], ordered[pos]];
    } else if (dir === "down" && pos > 0) {
      [ordered[pos], ordered[pos - 1]] = [ordered[pos - 1], ordered[pos]];
    }
    ordered.forEach((s, i) => (s.z_order = i));
    syncInspectorUI();
    drawCanvas();
  }

  function updateGlobalField(field, val) {
    if (!state.layout) return;
    state.layout[field] = val;
    syncInspectorUI();
    drawCanvas();
  }

  function setShowGuides(checked) {
    state.showGuides = !!checked;
    drawCanvas();
  }

  function setOverlayPreviewAlpha(val) {
    state.overlayAlphaPreview = Math.max(0.1, Math.min(1.0, parseFloat(val) || 1.0));
    drawCanvas();
  }

  function applyPreset(presetId) {
    const p = (state.presets || []).find((x) => x.id === presetId);
    if (!p) return;
    pushUndo();
    const prevOv = state.layout ? String(state.layout.overlay_png_path || "") : "";
    const prevPids = state.layout ? [...(state.layout.preview_pids || [])] : [...p.preview_pids];
    state.layout = cloneLayout(p);
    // Smart overlay handling:
    // - If the preset carries its own builtin:// frame (e.g. P5R 6-panel), load it directly.
    // - If switching to a frame-less preset (e.g. default 6 columns) while using a builtin:// preset frame,
    //   clear the mismatched frame so slots don't clash visually (user can click Undo anytime!).
    if (p.overlay_png_path) {
      state.layout.overlay_png_path = p.overlay_png_path;
    } else if (prevOv && !prevOv.startsWith("builtin://")) {
      state.layout.overlay_png_path = prevOv;
    } else {
      state.layout.overlay_png_path = "";
    }
    if (prevPids.length === 6) state.layout.preview_pids = prevPids;
    state.slotOrder = [0, 1, 2, 3, 4, 5];
    state.verBump++;
    loadOverlayPreview(state.layout.overlay_png_path);
    syncInspectorUI({ forcePidInput: true });
    drawCanvas();
    toast(`已载入预设「${p.name}」（点「↩️ 撤销」可随时回到上一步）`, "ok");
  }

  async function reloadSaved(btn) {
    try {
      const r = await api("bresult_state", {});
      if (state.layout) pushUndo();
      state.active = !!r.active;
      state.layout = r.layout;
      state.presets = r.presets || state.presets;
      state.slotOrder = [0, 1, 2, 3, 4, 5];
      state.verBump++;
      loadOverlayPreview(state.layout.overlay_png_path);
      (state.layout.preview_pids || []).forEach((p) => loadPetPreviewImage(p, true));
      syncInspectorUI({ forcePidInput: true });
      drawCanvas();
      toast("已恢复为上次保存/生效的排版！", "ok");
    } catch (e) {
      toast("恢复失败：" + e.message, "err");
    }
  }

  async function pickOverlayPng(btn) {
    try {
      const picked = await window.StudioUpload.pickAndEditImage({
        title: "🖼️ 上传全屏透明底结算前景 PNG 框 (1920×1080)",
        subtitle: "拖入任意透明底前景框 PNG 后，可微调缩放/偏移或直接按 1920×1080 居中输出",
        targetW: 1920,
        targetH: 1080,
        forceTargetSize: true,
        refLabel: "全屏 16:9 结算前景框",
        defaultFit: "contain",
      });
      if (!picked || !picked.path) return;
      const r = await api("bresult_pick_overlay", { image_path: picked.path });
      if (r.cancelled || !r.path) return;
      pushUndo();
      state.layout.overlay_png_path = r.path;
      state.verBump++;
      loadOverlayPreview(r.path);
      syncInspectorUI();
      toast(`已加载透明前景图：${r.orig_name} (${r.width}×${r.height})，可拖动 6 个精灵对齐镂空窗口！`, "ok");
    } catch (e) {
      toast(e.message, "err");
    }
  }

  function clearOverlayPng() {
    if (!state.layout) return;
    pushUndo();
    state.layout.overlay_png_path = "";
    state.overlayImg = null;
    state.overlaySrcKey = "";
    syncInspectorUI();
    drawCanvas();
    toast("已移除透明前景图（可点「↩️ 撤销」恢复）", "ok");
  }

  async function applyToGame(btn) {
    if (!state.layout) return;
    try {
      await withBusy(btn, "正在将自定义 6 槽排版与透明前景图写入游戏...", async () => {
        const r = await api("bresult_apply", {
          layout: state.layout,
          overlay_image_path: state.layout.overlay_png_path || "",
          clear_overlay: !state.layout.overlay_png_path,
        });
        if (r.bresult) {
          state.active = !!r.bresult.active;
          state.layout = r.bresult.layout;
        }
        if (r.state) renderState(r.state);
        syncInspectorUI();
        drawCanvas();
        toast("战斗结算自定义版式已写入游戏！以后任意背包队伍都会按此格式自动结算～", "ok");
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function restoreOfficial(btn) {
    try {
      await withBusy(btn, "正在还原官方原版战斗结算界面...", async () => {
        const r = await api("bresult_restore", {});
        if (r.bresult) state.active = !!r.bresult.active;
        if (r.state) renderState(r.state);
        syncInspectorUI();
        drawCanvas();
        toast("已 100% 还原官方原版战斗结算界面！", "ok");
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function exportTemplateZip(btn) {
    if (!state.layout) return;
    try {
      await withBusy(btn, "正在打包分享模板...", async () => {
        const r = await api("bresult_export_zip", { layout: state.layout });
        toast(`模板包已导出，可直接发水友群分享：${r.path}`, "ok");
      });
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function importTemplateZip(btn) {
    try {
      const picked = await window.StudioUpload.pickFile({
        kind: "zip",
        title: "📂 导入战斗结算模板包 (.seerskin_result.zip)",
        subtitle: "直接把群友分享的 .seerskin_result.zip 拖进窗口，或点击打开文件管理器",
      });
      if (!picked || !picked.path) return;
      const r = await api("bresult_import_zip", { zip_path: picked.path });
      if (r.cancelled || !r.layout) return;
      pushUndo();
      state.layout = r.layout;
      state.slotOrder = [0, 1, 2, 3, 4, 5];
      state.verBump++;
      loadOverlayPreview(state.layout.overlay_png_path);
      (state.layout.preview_pids || []).forEach((p) => loadPetPreviewImage(p, true));
      syncInspectorUI({ forcePidInput: true });
      drawCanvas();
      toast(`已导入结算模板「${state.layout.name}」，确认效果后点「⚡ 写入游戏」即可生效！`, "ok");
    } catch (e) {
      toast(e.message, "err");
    }
  }

  function bindPidInputEvents() {
    const pidEl = document.getElementById("br-slot-pid");
    if (!pidEl || pidEl._brPidBound) return;
    pidEl._brPidBound = true;

    if (window.PetPicker) {
      window.PetPicker.attach("br-slot-pid", {
        mode: "single",
        onSelectSingle: (it) => {
          if (it && it.id) {
            applySlotPreviewPid(it.id, { forceRefresh: true, syncInput: true, petName: it.name || "" });
          }
        },
      });
    }

    pidEl.addEventListener("input", () => {
      clearTimeout(state.pidInputTimer);
      const raw = pidEl.value.trim();
      // Only live-preview on pure numeric ID while user is typing (never interrupt Chinese search text)
      if (/^#?\d{2,10}$/.test(raw)) {
        state.pidInputTimer = setTimeout(() => {
          applySlotPreviewPid(raw, { forceRefresh: false, syncInput: false });
        }, 200);
      }
    });

    pidEl.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        const raw = pidEl.value.trim();
        if (/^#?\d{1,10}$/.test(raw)) {
          clearTimeout(state.pidInputTimer);
          applySlotPreviewPid(raw, { forceRefresh: true, syncInput: false });
          if (window.PetPicker && typeof window.PetPicker.closeAll === "function") {
            window.PetPicker.closeAll();
          }
        }
      }
    });
  }

  async function onOpen() {
    bindCanvasEvents();
    bindSlotTabsDrag();
    bindPidInputEvents();
    if (!state.loaded) {
      try {
        const r = await api("bresult_state", {});
        state.loaded = true;
        state.active = !!r.active;
        state.layout = r.layout;
        state.presets = r.presets || [];
        state.slotOrder = [0, 1, 2, 3, 4, 5];
        loadOverlayPreview(state.layout.overlay_png_path);
        (state.layout.preview_pids || []).forEach((p) => loadPetPreviewImage(p, false));
      } catch (e) {
        toast("加载战斗结算编辑器失败：" + e.message, "err");
        return;
      }
    } else if (state.layout) {
      // Refresh preview pet portraits on return so newly replaced pet_half illustrations appear immediately!
      state.verBump++;
      state.petImgs = {};
      (state.layout.preview_pids || []).forEach((p) => loadPetPreviewImage(p, true));
    }
    syncInspectorUI({ forcePidInput: true });
    drawCanvas();
  }

  window.battleResultStudio = {
    onOpen,
    selectSlot,
    updateSlotField,
    moveSlotZ,
    updateGlobalField,
    setShowGuides,
    setOverlayPreviewAlpha,
    applyPreset,
    undo,
    reloadSaved,
    jumpToEditPetHalf,
    pickOverlayPng,
    clearOverlayPng,
    applyToGame,
    restoreOfficial,
    exportTemplateZip,
    importTemplateZip,
  };
})();
