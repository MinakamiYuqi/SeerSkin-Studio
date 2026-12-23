/* QQ-style Dual-Source 200x200 Avatar Chooser & Cropper (PC v1.5.4 parity with Android v1.5.0) */
(function () {
  const MODAL_ID = "avatar-crop-modal";
  let mounted = false;

  const st = {
    onConfirm: null,
    sources: { official_head: "", official_label: "", model_full: "", model_label: "" },
    imgs: { official: null, model: null, local: null },
    mode: "official", // official | model | local
    scale: 1.0,
    panX: 0.0, // normalized by box size
    panY: 0.0,
    bgMode: 0, // 0=transparent, 1=#0b1324, 2=#000000
    dragging: false,
    dragStartX: 0,
    dragStartY: 0,
    dragOrigPanX: 0,
    dragOrigPanY: 0,
  };

  function ensureModal() {
    if (mounted) return;
    mounted = true;
    const div = document.createElement("div");
    div.className = "modal-backdrop";
    div.id = MODAL_ID;
    div.innerHTML = `
      <div class="modal-box" style="max-width:520px;width:94%">
        <div class="card-title" style="margin-bottom:8px">
          <span id="ac-title">✂️ 选头像 / 微调</span>
          <button class="btn btn-sm" id="ac-close">✕</button>
        </div>
        <div style="font-size:12px;color:var(--text-sec);margin-bottom:10px">
          自由对比官方头像 / 512px 模型缩略图 / 本地图片，鼠标拖动 + 滚轮缩放精准框选 200×200 头像
        </div>

        <div id="ac-loading" style="display:none;text-align:center;padding:42px 12px;color:var(--text-sec);font-size:13px">
          ⏳ 正在加载官方头像与 512px 实机模型预览...
        </div>

        <div id="ac-body">
          <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-bottom:12px">
            <div id="ac-card-official" style="border:1.5px solid var(--border);border-radius:10px;padding:7px;text-align:center;cursor:pointer;background:var(--bg)">
              <div style="width:54px;height:54px;margin:0 auto 5px;border-radius:8px;background:#0e1627;border:1px solid var(--border);display:flex;align-items:center;justify-content:center;overflow:hidden" id="ac-thumb-official"><span style="font-size:11px;color:var(--text-muted)">无</span></div>
              <div style="font-size:12px;font-weight:700">官方头像</div>
              <div id="ac-sub-official" style="font-size:10.5px;color:var(--text-muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis">官方未制作</div>
            </div>
            <div id="ac-card-model" style="border:1.5px solid var(--border);border-radius:10px;padding:7px;text-align:center;cursor:pointer;background:var(--bg)">
              <div style="width:54px;height:54px;margin:0 auto 5px;border-radius:8px;background:#0e1627;border:1px solid var(--border);display:flex;align-items:center;justify-content:center;overflow:hidden" id="ac-thumb-model"><span style="font-size:11px;color:var(--text-muted)">无</span></div>
              <div style="font-size:12px;font-weight:700">模型缩略图</div>
              <div id="ac-sub-model" style="font-size:10.5px;color:var(--text-muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis">可放大调大头</div>
            </div>
            <div id="ac-card-local" style="border:1.5px solid var(--border);border-radius:10px;padding:7px;text-align:center;cursor:pointer;background:var(--bg)">
              <div style="width:54px;height:54px;margin:0 auto 5px;border-radius:8px;background:#0e1627;border:1px solid var(--border);display:flex;align-items:center;justify-content:center;overflow:hidden" id="ac-thumb-local"><span style="font-size:20px">🖼️</span></div>
              <div style="font-size:12px;font-weight:700">本地选图</div>
              <div id="ac-sub-local" style="font-size:10.5px;color:var(--text-muted)">点此选图片</div>
            </div>
          </div>
          <input type="file" id="ac-file-input" accept="image/*" style="display:none" />

          <div style="display:flex;justify-content:center;margin-bottom:10px">
            <canvas id="ac-canvas" width="248" height="248" style="width:248px;height:248px;border-radius:12px;cursor:grab;user-select:none;touch-action:none;border:1px solid var(--border)"></canvas>
          </div>

          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:4px;font-size:12px;color:var(--text-sec)">
            <span>缩放倍率：<b id="ac-scale-lbl">1.00x</b></span>
            <div class="row" style="gap:6px">
              <button class="btn btn-sm btn-teal" id="ac-btn-autoface" type="button" style="display:none">✨ 自动特写</button>
              <button class="btn btn-sm" id="ac-btn-reset" type="button">🎯 居中复位</button>
            </div>
          </div>
          <input type="range" id="ac-scale-slider" min="0.5" max="5.0" step="0.02" value="1.0" style="width:100%;margin-bottom:8px" />

          <div class="row" style="gap:6px;margin-bottom:12px;font-size:12px;color:var(--text-sec)">
            <span>背景底色：</span>
            <button class="tab-chip active" data-ac-bg="0" type="button">透明底</button>
            <button class="tab-chip" data-ac-bg="1" type="button">深蓝底</button>
            <button class="tab-chip" data-ac-bg="2" type="button">纯黑底</button>
          </div>

          <div class="row" style="justify-content:flex-end;gap:8px">
            <button class="btn" id="ac-cancel" type="button">取消</button>
            <button class="btn btn-primary" id="ac-confirm" type="button">✅ 确认使用此头像</button>
          </div>
        </div>
      </div>
    `;
    document.body.appendChild(div);

    div.addEventListener("click", (e) => {
      if (e.target === div) close();
    });
    document.getElementById("ac-close").onclick = close;
    document.getElementById("ac-cancel").onclick = close;

    document.getElementById("ac-card-official").onclick = () => {
      if (!st.imgs.official) return;
      st.mode = "official";
      st.scale = 1.0;
      st.panX = 0;
      st.panY = 0;
      syncUi();
    };
    document.getElementById("ac-card-model").onclick = () => {
      if (!st.imgs.model) return;
      st.mode = "model";
      applyAutoFaceFraming(st.imgs.model);
      syncUi();
    };
    document.getElementById("ac-card-local").onclick = () => {
      document.getElementById("ac-file-input").click();
    };
    document.getElementById("ac-file-input").onchange = (ev) => {
      const f = ev.target.files && ev.target.files[0];
      if (!f) return;
      const reader = new FileReader();
      reader.onload = () => {
        loadImage(String(reader.result || "")).then((img) => {
          st.imgs.local = img;
          st.mode = "local";
          const aspect = Math.max(img.width, img.height) / Math.max(1, Math.min(img.width, img.height));
          st.scale = Math.min(2.2, Math.max(1.0, aspect));
          st.panX = 0;
          st.panY = 0;
          const th = document.getElementById("ac-thumb-local");
          th.innerHTML = `<img src="${reader.result}" style="width:100%;height:100%;object-fit:cover" />`;
          document.getElementById("ac-sub-local").textContent = "点击重选";
          syncUi();
        });
      };
      reader.readAsDataURL(f);
      ev.target.value = "";
    };

    const slider = document.getElementById("ac-scale-slider");
    slider.oninput = () => {
      st.scale = parseFloat(slider.value) || 1.0;
      syncUi();
    };
    document.getElementById("ac-btn-reset").onclick = () => {
      st.scale = 1.0;
      st.panX = 0;
      st.panY = 0;
      syncUi();
    };
    document.getElementById("ac-btn-autoface").onclick = () => {
      if (st.imgs.model) {
        applyAutoFaceFraming(st.imgs.model);
        syncUi();
      }
    };
    div.querySelectorAll("[data-ac-bg]").forEach((btn) => {
      btn.onclick = () => {
        st.bgMode = parseInt(btn.getAttribute("data-ac-bg") || "0", 10) || 0;
        div.querySelectorAll("[data-ac-bg]").forEach((b) => b.classList.toggle("active", b === btn));
        drawPreview();
      };
    });

    const cvs = document.getElementById("ac-canvas");
    cvs.addEventListener("mousedown", (e) => {
      st.dragging = true;
      st.dragStartX = e.clientX;
      st.dragStartY = e.clientY;
      st.dragOrigPanX = st.panX;
      st.dragOrigPanY = st.panY;
      cvs.style.cursor = "grabbing";
    });
    window.addEventListener("mousemove", (e) => {
      if (!st.dragging) return;
      const dx = (e.clientX - st.dragStartX) / 248.0;
      const dy = (e.clientY - st.dragStartY) / 248.0;
      st.panX = Math.max(-3, Math.min(3, st.dragOrigPanX + dx));
      st.panY = Math.max(-3, Math.min(3, st.dragOrigPanY + dy));
      drawPreview();
    });
    window.addEventListener("mouseup", () => {
      if (!st.dragging) return;
      st.dragging = false;
      cvs.style.cursor = "grab";
    });
    cvs.addEventListener("wheel", (e) => {
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.08 : 0.92;
      st.scale = Math.max(0.5, Math.min(6.0, st.scale * factor));
      syncUi();
    }, { passive: false });

    document.getElementById("ac-confirm").onclick = () => {
      const img = activeImage();
      if (!img) return;
      const out = render200DataUrl(img);
      const cb = st.onConfirm;
      close();
      if (cb) cb(out);
    };
  }

  function loadImage(src) {
    return new Promise((resolve, reject) => {
      const im = new Image();
      im.onload = () => resolve(im);
      im.onerror = reject;
      im.src = src;
    });
  }

  function activeImage() {
    if (st.mode === "official") return st.imgs.official;
    if (st.mode === "model") return st.imgs.model;
    return st.imgs.local;
  }

  function computeRect(imgW, imgH, box) {
    const base = Math.min(box / Math.max(1, imgW), box / Math.max(1, imgH));
    const eff = base * Math.max(0.4, Math.min(8.0, st.scale));
    const dw = imgW * eff;
    const dh = imgH * eff;
    const cx = box * 0.5 + st.panX * box;
    const cy = box * 0.5 + st.panY * box;
    return [cx - dw * 0.5, cy - dh * 0.5, dw, dh];
  }

  function applyAutoFaceFraming(img) {
    try {
      const c = document.createElement("canvas");
      c.width = img.width;
      c.height = img.height;
      const ctx = c.getContext("2d");
      ctx.drawImage(img, 0, 0);
      const d = ctx.getImageData(0, 0, img.width, img.height).data;
      let minX = img.width, minY = img.height, maxX = -1, maxY = -1;
      for (let y = 0; y < img.height; y++) {
        for (let x = 0; x < img.width; x++) {
          if (d[(y * img.width + x) * 4 + 3] > 12) {
            if (x < minX) minX = x;
            if (x > maxX) maxX = x;
            if (y < minY) minY = y;
            if (y > maxY) maxY = y;
          }
        }
      }
      if (maxX >= minX && maxY >= minY) {
        const bw = maxX - minX + 1;
        const bh = maxY - minY + 1;
        const cx = (minX + maxX + 1) * 0.5 / img.width;
        const cy = (minY + bh * 0.36) / img.height;
        const frac = Math.max(0.28, Math.min(0.95, Math.max(bw / img.width, bh / img.height) * 0.72));
        st.scale = Math.max(1.1, Math.min(3.2, 1.0 / frac));
        st.panX = Math.max(-1.5, Math.min(1.5, (0.5 - cx) * st.scale));
        st.panY = Math.max(-1.5, Math.min(1.5, (0.5 - cy) * st.scale));
        return;
      }
    } catch (_) {}
    st.scale = 1.4;
    st.panX = 0;
    st.panY = 0;
  }

  function drawPreview() {
    const cvs = document.getElementById("ac-canvas");
    if (!cvs) return;
    const ctx = cvs.getContext("2d");
    const sz = cvs.width;
    ctx.clearRect(0, 0, sz, sz);

    if (st.bgMode === 1) {
      ctx.fillStyle = "#0b1324";
      ctx.fillRect(0, 0, sz, sz);
    } else if (st.bgMode === 2) {
      ctx.fillStyle = "#000000";
      ctx.fillRect(0, 0, sz, sz);
    } else {
      const tile = 16;
      for (let y = 0; y < sz; y += tile) {
        for (let x = 0; x < sz; x += tile) {
          ctx.fillStyle = ((x / tile + y / tile) % 2 === 0) ? "#1d2940" : "#151e30";
          ctx.fillRect(x, y, tile, tile);
        }
      }
    }

    const img = activeImage();
    if (img) {
      const [x, y, w, h] = computeRect(img.width, img.height, sz);
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = "high";
      ctx.drawImage(img, x, y, w, h);
    } else {
      ctx.fillStyle = "#94a3b8";
      ctx.font = "13px sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("点击上方「本地选图」载入图片", sz / 2, sz / 2);
    }

    // QQ-style corner brackets + circle guide
    ctx.strokeStyle = "rgba(20, 184, 166, 0.75)";
    ctx.lineWidth = 2;
    ctx.strokeRect(1, 1, sz - 2, sz - 2);

    ctx.strokeStyle = "#5eead4";
    ctx.lineWidth = 3.5;
    const cl = 18;
    const drawCorner = (x1, y1, x2, y2, x3, y3) => {
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x2, y2);
      ctx.lineTo(x3, y3);
      ctx.stroke();
    };
    drawCorner(2, cl, 2, 2, cl, 2);
    drawCorner(sz - cl, 2, sz - 2, 2, sz - 2, cl);
    drawCorner(2, sz - cl, 2, sz - 2, cl, sz - 2);
    drawCorner(sz - cl, sz - 2, sz - 2, sz - 2, sz - 2, sz - cl);

    ctx.save();
    ctx.setLineDash([8, 6]);
    ctx.strokeStyle = "rgba(255,255,255,0.38)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.arc(sz / 2, sz / 2, sz * 0.47, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();
  }

  function render200DataUrl(img) {
    const out = document.createElement("canvas");
    out.width = 200;
    out.height = 200;
    const ctx = out.getContext("2d");
    if (st.bgMode === 1) {
      ctx.fillStyle = "#0b1324";
      ctx.fillRect(0, 0, 200, 200);
    } else if (st.bgMode === 2) {
      ctx.fillStyle = "#000000";
      ctx.fillRect(0, 0, 200, 200);
    }
    const [x, y, w, h] = computeRect(img.width, img.height, 200);
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(img, x, y, w, h);
    return out.toDataURL("image/png");
  }

  function syncUi() {
    const modes = ["official", "model", "local"];
    for (const m of modes) {
      const card = document.getElementById(`ac-card-${m}`);
      if (!card) continue;
      const active = st.mode === m && !!st.imgs[m];
      const enabled = m === "local" || !!st.imgs[m];
      card.style.borderColor = active ? "var(--teal)" : "var(--border)";
      card.style.opacity = enabled ? "1" : "0.48";
      card.style.background = active ? "rgba(20,184,166,0.12)" : "var(--bg)";
    }
    document.getElementById("ac-scale-lbl").textContent = `${st.scale.toFixed(2)}x`;
    document.getElementById("ac-scale-slider").value = String(Math.max(0.5, Math.min(5.0, st.scale)));
    document.getElementById("ac-btn-autoface").style.display = st.mode === "model" && st.imgs.model ? "inline-flex" : "none";
    document.getElementById("ac-confirm").disabled = !activeImage();
    drawPreview();
  }

  function close() {
    const el = document.getElementById(MODAL_ID);
    if (el) el.classList.remove("open");
  }

  async function open(opts) {
    ensureModal();
    st.onConfirm = opts.onConfirm || null;
    st.imgs = { official: null, model: null, local: null };
    st.scale = 1.0;
    st.panX = 0;
    st.panY = 0;
    st.bgMode = 0;

    document.getElementById("ac-title").textContent = opts.title || "✂️ 选头像 / 微调";
    document.getElementById("ac-confirm").textContent = opts.confirmLabel || "✅ 确认使用此头像";
    document.getElementById("ac-thumb-local").innerHTML = `<span style="font-size:20px">🖼️</span>`;
    document.getElementById("ac-sub-local").textContent = "点此选图片";
    const modal = document.getElementById(MODAL_ID);
    modal.querySelectorAll("[data-ac-bg]").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-ac-bg") === "0");
    });
    modal.classList.add("open");

    const loading = document.getElementById("ac-loading");
    const body = document.getElementById("ac-body");
    loading.style.display = "block";
    body.style.display = "none";

    try {
      const res = await api("avatar_sources", {
        target_pid: opts.targetPid || "",
        skin_pid: opts.skinPid || "",
        bundle_name: opts.bundleName || "",
      });
      st.sources = res || {};
      if (res && res.official_head) {
        st.imgs.official = await loadImage(res.official_head);
        document.getElementById("ac-thumb-official").innerHTML = `<img src="${res.official_head}" style="width:100%;height:100%;object-fit:cover" />`;
        document.getElementById("ac-sub-official").textContent = res.official_label || "官方头像";
      } else {
        document.getElementById("ac-thumb-official").innerHTML = `<span style="font-size:11px;color:var(--text-muted)">无</span>`;
        document.getElementById("ac-sub-official").textContent = "官方未制作";
      }
      if (res && res.model_full) {
        st.imgs.model = await loadImage(res.model_full);
        document.getElementById("ac-thumb-model").innerHTML = `<img src="${res.model_full}" style="width:100%;height:100%;object-fit:contain" />`;
        document.getElementById("ac-sub-model").textContent = "可放大调大头";
      } else {
        document.getElementById("ac-thumb-model").innerHTML = `<span style="font-size:11px;color:var(--text-muted)">无</span>`;
        document.getElementById("ac-sub-model").textContent = "无可用模型";
      }

      if (st.imgs.official) {
        st.mode = "official";
        st.scale = 1.0;
        st.panX = 0;
        st.panY = 0;
      } else if (st.imgs.model) {
        st.mode = "model";
        applyAutoFaceFraming(st.imgs.model);
      } else {
        st.mode = "local";
      }
    } catch (e) {
      toast("加载头像预览失败：" + e.message, true);
      st.mode = "local";
    } finally {
      loading.style.display = "none";
      body.style.display = "block";
      syncUi();
    }
  }

  window.AvatarCropper = { open, close };
})();
