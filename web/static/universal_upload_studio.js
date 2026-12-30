/* SeerSkin Studio — Universal Drag-and-Drop File Uploader & Secondary Interactive Image Cropper */
(function () {
  "use strict";

  const KIND_META = {
    png: { label: "图片文件 (PNG / JPG / WebP)", accept: "image/*,.png,.jpg,.jpeg,.webp,.bmp" },
    mp4: { label: "MP4 视频文件", accept: ".mp4,video/mp4" },
    audio: { label: "音频文件 (WAV / MP3 / OGG / FLAC)", accept: ".wav,.mp3,.ogg,.flac,.m4a,audio/*" },
    wav: { label: "音频文件 (WAV / MP3 / OGG)", accept: ".wav,.mp3,.ogg,.flac,audio/*" },
    swf: { label: "Flash SWF 文件", accept: ".swf" },
    bundle: { label: "Unity .bundle 模型文件", accept: ".bundle,*" },
    zip: { label: "压缩包 (.zip / .rar / .7z)", accept: ".zip,.rar,.7z" },
    archive: { label: "压缩包或 MP4 (.rar / .zip / .7z / .mp4)", accept: ".rar,.zip,.7z,.mp4" },
    any: { label: "任意本地文件", accept: "*/*" },
  };

  function getToken() {
    return (typeof window.__STUDIO_TOKEN__ === "string" && window.__STUDIO_TOKEN__)
      || (typeof TOKEN === "string" && TOKEN)
      || (typeof window.STUDIO_TOKEN === "string" && window.STUDIO_TOKEN)
      || "";
  }

  function esc(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtBytes(n) {
    const v = Number(n) || 0;
    if (v >= 1024 * 1024) return (v / (1024 * 1024)).toFixed(2) + " MB";
    if (v >= 1024) return (v / 1024).toFixed(1) + " KB";
    return v + " B";
  }

  async function uploadRawBinary(blobOrFile, filename, onProgressText) {
    if (onProgressText) onProgressText(`正在接收文件：${filename} (${fmtBytes(blobOrFile.size)})...`);
    const resp = await fetch("/api/upload_temp_file", {
      method: "POST",
      headers: {
        "Content-Type": "application/octet-stream",
        "X-Studio-Token": getToken(),
        "X-Filename": encodeURIComponent(filename || "upload.bin"),
      },
      body: blobOrFile,
    });
    const data = await resp.json().catch(() => ({ ok: false, error: "服务器响应异常" }));
    if (!resp.ok || !data.ok) {
      throw new Error(data.error || `上传失败 (HTTP ${resp.status})`);
    }
    return data.result;
  }

  // ---- Prevent accidental WebView2 navigation when dropping files anywhere ----
  window.addEventListener("dragover", (e) => {
    e.preventDefault();
  });
  window.addEventListener("drop", (e) => {
    e.preventDefault();
    if (modalState.open && e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
      handleDroppedFile(e.dataTransfer.files[0]);
    }
  });

  // ---- Modal state ----
  const modalState = {
    open: false,
    mode: "file", // "file" | "image"
    stage: "pick", // "pick" | "crop"
    opts: {},
    resolve: null,
    // Crop editor state
    srcImg: null,
    srcInfo: null, // { path, orig_name, width, height, preview_url }
    refImg: null,
    refW: 0,
    refH: 0,
    targetW: 512,
    targetH: 512,
    scale: 1.0,
    minScale: 0.05,
    maxScale: 6.0,
    tx: 0, // offset in target-pixel coordinates relative to viewport center
    ty: 0,
    stretchMode: false,
    flipX: false,
    showGhost: false,
    ghostAlpha: 0.38,
    // Canvas interaction
    dragging: false,
    dragStartX: 0,
    dragStartY: 0,
    dragStartTx: 0,
    dragStartTy: 0,
    stageViewScale: 1.0, // canvas px per target px
    vpX: 0,
    vpY: 0,
    vpW: 0,
    vpH: 0,
  };

  function ensureModalDOM() {
    if (document.getElementById("studio-upload-modal")) return;
    const div = document.createElement("div");
    div.id = "studio-upload-modal";
    div.className = "modal-backdrop";
    div.style.zIndex = "10080";
    div.innerHTML = `
      <div class="modal-box" style="width:min(940px,95vw);max-width:95vw;max-height:92vh;display:flex;flex-direction:column;padding:0;overflow:hidden">
        <div class="row" style="justify-content:space-between;align-items:center;padding:13px 18px;border-bottom:1px solid var(--border);background:var(--bg)">
          <div>
            <div id="su-title" style="font-size:15px;font-weight:800;color:var(--text)">📂 上传文件</div>
            <div id="su-subtitle" style="font-size:11.5px;color:var(--text-sec);margin-top:2px"></div>
          </div>
          <button class="btn btn-sm" type="button" onclick="StudioUpload.close()">✕ 关闭</button>
        </div>

        <div style="padding:16px 18px;overflow-y:auto;flex:1">
          <!-- STAGE 1: PICK / DRAG-DROP / PASTE / PATH -->
          <div id="su-stage-pick">
            <div id="su-ref-banner" style="display:none;margin-bottom:12px;padding:9px 12px;border-radius:9px;background:rgba(20,184,166,0.09);border:1px solid rgba(20,184,166,0.28);font-size:12px;align-items:center;gap:10px">
              <img id="su-ref-mini" src="" style="width:44px;height:44px;object-fit:contain;border-radius:6px;background:#0f172a;border:1px solid rgba(255,255,255,0.14);display:none;flex-shrink:0" />
              <div id="su-ref-text" style="line-height:1.45"></div>
            </div>

            <div id="su-dropzone" style="border:2px dashed var(--accent);border-radius:14px;padding:34px 20px;text-align:center;background:rgba(59,130,246,0.05);cursor:pointer;transition:all .16s">
              <div style="font-size:38px;margin-bottom:8px" id="su-drop-icon">📥</div>
              <div style="font-size:15px;font-weight:700;color:var(--text);margin-bottom:6px" id="su-drop-title">把文件直接拖进这里上传</div>
              <div style="font-size:12px;color:var(--text-sec);margin-bottom:14px" id="su-drop-hint">支持从文件夹 / QQ / 桌面直接拖入 · 支持点击本区域选取 · 图片支持 Ctrl+V 粘贴剪贴板</div>
              <div class="row" style="justify-content:center;gap:8px;flex-wrap:wrap">
                <button type="button" class="btn btn-primary btn-sm" id="su-btn-native" onclick="event.stopPropagation();StudioUpload._openNativeExplorer()">📂 打开文件管理器选择</button>
                <button type="button" class="btn btn-sm" onclick="event.stopPropagation();document.getElementById('su-hidden-input').click()">📎 浏览器快捷选文件</button>
              </div>
              <input type="file" id="su-hidden-input" style="display:none" />
            </div>

            <div style="margin-top:14px;padding:10px 12px;border-radius:10px;background:var(--bg);border:1px solid var(--border)">
              <div style="font-size:11.5px;font-weight:700;color:var(--text-sec);margin-bottom:6px">📋 或直接粘贴本地文件完整路径（例如 G:\\QQ_file\\xxx.png）：</div>
              <div class="row" style="gap:8px">
                <input class="input" id="su-path-input" style="flex:1;padding:6px 10px;font-size:12.5px" placeholder="粘贴本地路径后点右侧「使用此路径」或按回车..." />
                <button type="button" class="btn btn-sm btn-teal" onclick="StudioUpload._submitManualPath()">✅ 使用此路径</button>
              </div>
            </div>

            <div id="su-pick-status" style="margin-top:10px;font-size:12px;color:var(--text-sec);min-height:18px"></div>
          </div>

          <!-- STAGE 2: SECONDARY INTERACTIVE IMAGE CROPPER & SIZE REFERENCE -->
          <div id="su-stage-crop" style="display:none">
            <div style="display:grid;grid-template-columns:minmax(0,1.65fr) minmax(240px,1fr);gap:14px;align-items:start">
              <div>
                <div style="position:relative;border-radius:12px;overflow:hidden;border:1px solid var(--border);background:#0b1120">
                  <canvas id="su-crop-canvas" width="560" height="440" style="width:100%;height:auto;display:block;cursor:grab;user-select:none"></canvas>
                </div>
                <div style="margin-top:7px;font-size:11.5px;color:var(--text-sec);display:flex;justify-content:space-between;flex-wrap:wrap;gap:6px">
                  <span>💡 <b>左键拖动</b>平移构图 · <b>滚轮</b>无损缩放（绝不压扁原图）· 亮框内即为最终写入范围</span>
                  <span id="su-crop-zoom-txt" style="font-weight:700;color:var(--accent)">100%</span>
                </div>
              </div>

              <div style="display:flex;flex-direction:column;gap:10px;padding:12px;border-radius:10px;background:var(--bg);border:1px solid var(--border)">
                <div style="font-size:12px;line-height:1.5;padding:8px 10px;border-radius:8px;background:var(--card);border:1px solid var(--border)">
                  <div>🎯 <b>目标参考尺寸：</b><span id="su-dim-target" style="color:var(--teal);font-weight:700">—</span></div>
                  <div>🖼️ <b>当前原图尺寸：</b><span id="su-dim-src" style="color:var(--text-sec)">—</span></div>
                  <div id="su-dim-ratio-warn" style="font-size:11px;color:#f59e0b;margin-top:3px;display:none"></div>
                </div>

                <div>
                  <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:4px">
                    <label class="field-label" style="margin:0">缩放倍率</label>
                    <button type="button" class="btn btn-sm" style="padding:2px 7px;font-size:11px" onclick="StudioUpload._resetView()">🔄 重置</button>
                  </div>
                  <input type="range" id="su-zoom-slider" min="10" max="400" step="1" value="100" style="width:100%" oninput="StudioUpload._onZoomSlider(this.value)" />
                </div>

                <div>
                  <label class="field-label">快捷构图适配</label>
                  <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px">
                    <button type="button" class="btn btn-sm btn-teal" style="justify-content:center" onclick="StudioUpload._applyFit('cover')" title="按原比例铺满裁切框，绝不压扁，拖动微调人物位置">📐 等比铺满裁切</button>
                    <button type="button" class="btn btn-sm" style="justify-content:center" onclick="StudioUpload._applyFit('contain')" title="完整保留全图不裁边，多余处透明留白">🖼️ 完整留边居中</button>
                    <button type="button" class="btn btn-sm" style="justify-content:center" onclick="StudioUpload._applyFit('stretch')" title="强制拉伸铺满目标框">↔️ 拉伸铺满</button>
                    <button type="button" class="btn btn-sm" style="justify-content:center" onclick="StudioUpload._toggleFlipX()" id="su-btn-flipx">🪞 水平镜像</button>
                  </div>
                </div>

                <div id="su-bgrm-wrap" style="padding:8px 10px;border-radius:8px;background:var(--card);border:1px solid var(--border)">
                  <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:5px">
                    <span style="font-size:12px;font-weight:700;color:var(--text-primary)">✂️ 纯本地一键去背（抠图）</span>
                    <button type="button" class="btn btn-sm" id="su-btn-bgrm-reset" style="display:none;padding:2px 7px;font-size:11px" onclick="StudioUpload._restoreOrigImg()">↩️ 还原原图</button>
                  </div>
                  <div class="row" style="gap:6px;align-items:center;margin-bottom:6px;font-size:11px;color:var(--text-sec)">
                    <span>容差</span>
                    <input type="range" id="su-bgrm-tol" min="10" max="95" value="34" style="flex:1" />
                    <span id="su-bgrm-tol-val" style="min-width:22px;text-align:right;font-family:monospace">34</span>
                    <span>羽化</span>
                    <input type="range" id="su-bgrm-feather" min="0" max="3" value="1" style="width:48px" />
                  </div>
                  <button type="button" class="btn btn-sm btn-teal" style="width:100%;justify-content:center" onclick="StudioUpload._applySmartBgRemove()">✨ 一键去除纯色/边缘背景</button>
                </div>

                <div id="su-ghost-wrap" style="display:none;padding:8px 10px;border-radius:8px;background:var(--card);border:1px solid var(--border)">
                  <label style="display:flex;align-items:center;gap:6px;font-size:12px;font-weight:600;cursor:pointer">
                    <input type="checkbox" id="su-chk-ghost" onchange="StudioUpload._onGhostToggle(this.checked)" />
                    👻 叠加游戏原图参考轮廓
                  </label>
                  <div id="su-ghost-op-wrap" style="display:none;margin-top:6px;align-items:center;gap:8px;font-size:11px;color:var(--text-sec)">
                    <span>轮廓透明度</span>
                    <input type="range" id="su-ghost-alpha" min="10" max="80" value="38" style="flex:1" oninput="StudioUpload._onGhostAlpha(this.value)" />
                  </div>
                </div>

                <div>
                  <label class="field-label">成品实机预览（按目标比例呈现）</label>
                  <div style="height:132px;border-radius:8px;background:repeating-conic-gradient(#1e293b 0% 25%,#0f172a 0% 50%) 50%/14px 14px;border:1px solid var(--border);display:grid;place-items:center;overflow:hidden;padding:6px">
                    <canvas id="su-preview-canvas" width="220" height="120" style="max-width:100%;max-height:118px;border-radius:4px;box-shadow:0 2px 10px rgba(0,0,0,0.45)"></canvas>
                  </div>
                </div>

                <div id="su-crop-status" style="font-size:11.5px;color:var(--text-sec);min-height:16px"></div>

                <div class="row" style="gap:6px;margin-top:auto">
                  <button type="button" class="btn btn-sm" onclick="StudioUpload._backToPick()">← 换图</button>
                  <button type="button" class="btn btn-primary" style="flex:1;justify-content:center" id="su-btn-confirm" onclick="StudioUpload._confirmCrop()">✅ 确认裁剪并使用</button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    `;
    document.body.appendChild(div);

    // Wire dropzone events
    const dz = document.getElementById("su-dropzone");
    const hin = document.getElementById("su-hidden-input");
    dz.addEventListener("click", () => hin.click());
    dz.addEventListener("dragenter", (e) => {
      e.preventDefault();
      dz.style.background = "rgba(59,130,246,0.16)";
      dz.style.borderColor = "var(--teal)";
    });
    dz.addEventListener("dragover", (e) => {
      e.preventDefault();
      dz.style.background = "rgba(59,130,246,0.16)";
    });
    dz.addEventListener("dragleave", () => {
      dz.style.background = "rgba(59,130,246,0.05)";
      dz.style.borderColor = "var(--accent)";
    });
    dz.addEventListener("drop", (e) => {
      e.preventDefault();
      e.stopPropagation();
      dz.style.background = "rgba(59,130,246,0.05)";
      dz.style.borderColor = "var(--accent)";
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
        handleDroppedFile(e.dataTransfer.files[0]);
      }
    });
    hin.addEventListener("change", () => {
      if (hin.files && hin.files[0]) {
        handleDroppedFile(hin.files[0]);
        hin.value = "";
      }
    });

    // Manual path enter key
    document.getElementById("su-path-input").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        window.StudioUpload._submitManualPath();
      }
    });

    // Global Ctrl+V paste support while modal is open in image mode
    window.addEventListener("paste", (e) => {
      if (!modalState.open || modalState.mode !== "image") return;
      const activeTag = (document.activeElement && document.activeElement.tagName) || "";
      if (activeTag === "INPUT" || activeTag === "TEXTAREA") return;
      const items = e.clipboardData && e.clipboardData.items;
      if (!items) return;
      for (const it of items) {
        if (it.type && it.type.startsWith("image/")) {
          const blob = it.getAsFile();
          if (blob) {
            e.preventDefault();
            handleDroppedFile(blob, "clipboard_image.png");
            return;
          }
        }
      }
    });

    // Tol slider display
    const tolEl = document.getElementById("su-bgrm-tol");
    if (tolEl) {
      tolEl.addEventListener("input", () => {
        const v = document.getElementById("su-bgrm-tol-val");
        if (v) v.textContent = String(tolEl.value);
      });
    }

    // Escape closes modal
    window.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && modalState.open) {
        window.StudioUpload.close();
      }
    });

    // Crop canvas pointer + wheel interaction
    const cv = document.getElementById("su-crop-canvas");
    cv.addEventListener("mousedown", (e) => {
      if (modalState.stage !== "crop" || !modalState.srcImg) return;
      modalState.dragging = true;
      modalState.dragStartX = e.clientX;
      modalState.dragStartY = e.clientY;
      modalState.dragStartTx = modalState.tx;
      modalState.dragStartTy = modalState.ty;
      cv.style.cursor = "grabbing";
    });
    window.addEventListener("mousemove", (e) => {
      if (!modalState.dragging) return;
      const rect = cv.getBoundingClientRect();
      const canvasPxPerCss = cv.width / Math.max(1, rect.width);
      const dxCanvas = (e.clientX - modalState.dragStartX) * canvasPxPerCss;
      const dyCanvas = (e.clientY - modalState.dragStartY) * canvasPxPerCss;
      const vs = Math.max(1e-4, modalState.stageViewScale);
      modalState.tx = modalState.dragStartTx + dxCanvas / vs;
      modalState.ty = modalState.dragStartTy + dyCanvas / vs;
      modalState.stretchMode = false;
      renderCropStage();
    });
    window.addEventListener("mouseup", () => {
      if (modalState.dragging) {
        modalState.dragging = false;
        cv.style.cursor = "grab";
      }
    });
    cv.addEventListener(
      "wheel",
      (e) => {
        if (modalState.stage !== "crop" || !modalState.srcImg) return;
        e.preventDefault();
        const factor = e.deltaY < 0 ? 1.08 : 1 / 1.08;
        setZoomScale(modalState.scale * factor);
      },
      { passive: false }
    );
  }

  function setPickStatus(msg, isErr) {
    const el = document.getElementById("su-pick-status");
    if (!el) return;
    el.style.color = isErr ? "var(--danger)" : "var(--text-sec)";
    el.textContent = msg || "";
  }

  function setCropStatus(msg, isErr) {
    const el = document.getElementById("su-crop-status");
    if (!el) return;
    el.style.color = isErr ? "var(--danger)" : "var(--text-sec)";
    el.textContent = msg || "";
  }

  async function handleDroppedFile(file, overrideName) {
    if (!modalState.open || !file) return;
    const fname = overrideName || file.name || "upload.bin";
    try {
      setPickStatus(`正在上传 ${fname} (${fmtBytes(file.size)})...`, false);
      const info = await uploadRawBinary(file, fname, (m) => setPickStatus(m, false));
      await onFileReady(info);
    } catch (e) {
      setPickStatus("上传失败：" + e.message, true);
    }
  }

  async function onFileReady(info) {
    if (modalState.mode === "image") {
      if (!info.is_image || !info.preview_url) {
        setPickStatus("所选文件不是有效的图片格式（支持 PNG / JPG / WebP / BMP）", true);
        return;
      }
      setPickStatus("正在载入二级图片裁剪编辑器...", false);
      await enterCropStage(info);
    } else {
      finishModal(info);
    }
  }

  function loadImg(url) {
    return new Promise((resolve, reject) => {
      const im = new Image();
      im.onload = () => resolve(im);
      im.onerror = () => reject(new Error("图片加载失败"));
      im.src = url;
    });
  }

  async function enterCropStage(info) {
    const im = await loadImg(info.preview_url);
    modalState.origSrcImg = im;
    modalState.srcImg = im;
    modalState.srcInfo = info;
    modalState.bgRemoved = false;
    const rstBtn = document.getElementById("su-btn-bgrm-reset");
    if (rstBtn) rstBtn.style.display = "none";
    modalState.stage = "crop";
    modalState.stretchMode = false;
    modalState.flipX = false;

    // Resolve final target dimensions: live reference image dims > explicit opts > source image dims
    const tw = Math.max(16, Math.round(modalState.refW || modalState.opts.targetW || im.naturalWidth));
    const th = Math.max(16, Math.round(modalState.refH || modalState.opts.targetH || im.naturalHeight));
    modalState.targetW = tw;
    modalState.targetH = th;

    document.getElementById("su-stage-pick").style.display = "none";
    document.getElementById("su-stage-crop").style.display = "block";
    document.getElementById("su-dim-target").textContent = `${tw} × ${th} px` + (modalState.opts.refLabel ? `（${modalState.opts.refLabel}）` : "");
    document.getElementById("su-dim-src").textContent = `${im.naturalWidth} × ${im.naturalHeight} px`;

    // Show helpful aspect-ratio difference notice when user drops e.g. 16:9 wallpaper into vertical pet_half!
    const rSrc = im.naturalWidth / Math.max(1, im.naturalHeight);
    const rTgt = tw / Math.max(1, th);
    const warnEl = document.getElementById("su-dim-ratio-warn");
    if (Math.abs(rSrc - rTgt) / Math.max(rSrc, rTgt) > 0.25) {
      warnEl.style.display = "block";
      warnEl.textContent = "✨ 检测到源图与目标宽高比差异较大，已自动按等比例无压扁适配，拖动即可挑选最帅构图区域！";
    } else {
      warnEl.style.display = "none";
    }

    // Ghost reference toggle
    const ghostWrap = document.getElementById("su-ghost-wrap");
    const chkGhost = document.getElementById("su-chk-ghost");
    const opWrap = document.getElementById("su-ghost-op-wrap");
    if (modalState.refImg) {
      ghostWrap.style.display = "block";
      modalState.showGhost = !!modalState.opts.defaultGhost;
      chkGhost.checked = modalState.showGhost;
      opWrap.style.display = modalState.showGhost ? "flex" : "none";
    } else {
      ghostWrap.style.display = "none";
      modalState.showGhost = false;
    }

    const fit = modalState.opts.defaultFit || "cover";
    applyFitMode(fit);
    setCropStatus("", false);
  }

  function applyFitMode(mode) {
    if (!modalState.srcImg) return;
    const sw = modalState.srcImg.naturalWidth;
    const sh = modalState.srcImg.naturalHeight;
    const tw = modalState.targetW;
    const th = modalState.targetH;
    modalState.tx = 0;
    modalState.ty = 0;
    if (mode === "stretch") {
      modalState.stretchMode = true;
      modalState.scale = Math.max(tw / sw, th / sh);
    } else if (mode === "contain") {
      modalState.stretchMode = false;
      modalState.scale = Math.min(tw / sw, th / sh);
    } else {
      modalState.stretchMode = false;
      modalState.scale = Math.max(tw / sw, th / sh);
    }
    syncZoomUI();
    renderCropStage();
  }

  function setZoomScale(newScale) {
    if (!modalState.srcImg) return;
    const sw = modalState.srcImg.naturalWidth;
    const sh = modalState.srcImg.naturalHeight;
    const baseCover = Math.max(modalState.targetW / sw, modalState.targetH / sh);
    const minS = Math.min(0.08, baseCover * 0.15);
    const maxS = Math.max(4.5, baseCover * 5.0);
    modalState.scale = Math.max(minS, Math.min(maxS, newScale));
    modalState.stretchMode = false;
    syncZoomUI();
    renderCropStage();
  }

  function syncZoomUI() {
    if (!modalState.srcImg) return;
    const sw = modalState.srcImg.naturalWidth;
    const sh = modalState.srcImg.naturalHeight;
    const baseFit = Math.min(modalState.targetW / sw, modalState.targetH / sh);
    const pct = Math.round((modalState.scale / Math.max(1e-4, baseFit)) * 100);
    const sl = document.getElementById("su-zoom-slider");
    const txt = document.getElementById("su-crop-zoom-txt");
    if (sl) {
      sl.min = "20";
      sl.max = String(Math.max(400, pct + 80));
      sl.value = String(Math.max(20, pct));
    }
    if (txt) {
      txt.textContent = modalState.stretchMode ? "拉伸模式" : `${pct}%`;
    }
  }

  function renderCropStage() {
    const cv = document.getElementById("su-crop-canvas");
    if (!cv || !modalState.srcImg) return;
    const ctx = cv.getContext("2d");
    const CW = cv.width;
    const CH = cv.height;
    const tw = modalState.targetW;
    const th = modalState.targetH;
    const im = modalState.srcImg;

    // Fit target viewport inside canvas with comfortable margin so user sees surrounding image context
    const maxVpW = CW - 84;
    const maxVpH = CH - 64;
    const vs = Math.min(maxVpW / tw, maxVpH / th);
    const vpW = tw * vs;
    const vpH = th * vs;
    const vpX = (CW - vpW) * 0.5;
    const vpY = (CH - vpH) * 0.5;
    modalState.stageViewScale = vs;
    modalState.vpX = vpX;
    modalState.vpY = vpY;
    modalState.vpW = vpW;
    modalState.vpH = vpH;

    // 1. Dark checkerboard backdrop
    ctx.fillStyle = "#0b1120";
    ctx.fillRect(0, 0, CW, CH);
    const sq = 16;
    ctx.fillStyle = "#131c31";
    for (let y = 0; y < CH; y += sq) {
      for (let x = ((y / sq) % 2) * sq; x < CW; x += sq * 2) {
        ctx.fillRect(x, y, sq, sq);
      }
    }

    // 2. Draw full source image positioned relative to viewport center
    ctx.save();
    ctx.translate(vpX + vpW * 0.5 + modalState.tx * vs, vpY + vpH * 0.5 + modalState.ty * vs);
    if (modalState.flipX) ctx.scale(-1, 1);
    if (modalState.stretchMode) {
      ctx.drawImage(im, -vpW * 0.5, -vpH * 0.5, vpW, vpH);
    } else {
      const dw = im.naturalWidth * modalState.scale * vs;
      const dh = im.naturalHeight * modalState.scale * vs;
      ctx.drawImage(im, -dw * 0.5, -dh * 0.5, dw, dh);
    }
    ctx.restore();

    // 3. Dim area outside target crop viewport
    ctx.save();
    ctx.fillStyle = "rgba(2, 6, 23, 0.68)";
    ctx.fillRect(0, 0, CW, vpY);
    ctx.fillRect(0, vpY + vpH, CW, CH - (vpY + vpH));
    ctx.fillRect(0, vpY, vpX, vpH);
    ctx.fillRect(vpX + vpW, vpY, CW - (vpX + vpW), vpH);
    ctx.restore();

    // 4. Optional original reference image ghost overlay inside viewport
    if (modalState.showGhost && modalState.refImg) {
      ctx.save();
      ctx.beginPath();
      ctx.rect(vpX, vpY, vpW, vpH);
      ctx.clip();
      ctx.globalAlpha = modalState.ghostAlpha;
      ctx.drawImage(modalState.refImg, vpX, vpY, vpW, vpH);
      ctx.restore();
    }

    // 5. Crisp viewport frame + rule-of-thirds guides + pixel size badge
    ctx.save();
    ctx.strokeStyle = "#14b8a6";
    ctx.lineWidth = 2;
    ctx.strokeRect(vpX, vpY, vpW, vpH);
    ctx.strokeStyle = "rgba(255,255,255,0.22)";
    ctx.lineWidth = 1;
    ctx.setLineDash([4, 4]);
    ctx.beginPath();
    ctx.moveTo(vpX + vpW / 3, vpY);
    ctx.lineTo(vpX + vpW / 3, vpY + vpH);
    ctx.moveTo(vpX + (vpW * 2) / 3, vpY);
    ctx.lineTo(vpX + (vpW * 2) / 3, vpY + vpH);
    ctx.moveTo(vpX, vpY + vpH / 3);
    ctx.lineTo(vpX + vpW, vpY + vpH / 3);
    ctx.moveTo(vpX, vpY + (vpH * 2) / 3);
    ctx.lineTo(vpX + vpW, vpY + (vpH * 2) / 3);
    ctx.stroke();
    ctx.setLineDash([]);

    // Top-left dimension pill
    const lbl = `${tw} × ${th} px`;
    ctx.font = "bold 11px sans-serif";
    const lw = ctx.measureText(lbl).width + 12;
    ctx.fillStyle = "rgba(13, 148, 136, 0.92)";
    ctx.fillRect(vpX, Math.max(2, vpY - 21), lw, 19);
    ctx.fillStyle = "#ffffff";
    ctx.fillText(lbl, vpX + 6, Math.max(15, vpY - 8));
    ctx.restore();

    renderMiniPreview();
  }

  function renderMiniPreview() {
    const pv = document.getElementById("su-preview-canvas");
    if (!pv || !modalState.srcImg) return;
    const tw = modalState.targetW;
    const th = modalState.targetH;
    const sc = Math.min(220 / tw, 118 / th);
    pv.width = Math.max(24, Math.round(tw * sc));
    pv.height = Math.max(24, Math.round(th * sc));
    const ctx = pv.getContext("2d");
    ctx.clearRect(0, 0, pv.width, pv.height);
    const im = modalState.srcImg;
    ctx.save();
    ctx.translate(pv.width * 0.5 + modalState.tx * sc, pv.height * 0.5 + modalState.ty * sc);
    if (modalState.flipX) ctx.scale(-1, 1);
    if (modalState.stretchMode) {
      ctx.drawImage(im, -pv.width * 0.5, -pv.height * 0.5, pv.width, pv.height);
    } else {
      const dw = im.naturalWidth * modalState.scale * sc;
      const dh = im.naturalHeight * modalState.scale * sc;
      ctx.drawImage(im, -dw * 0.5, -dh * 0.5, dw, dh);
    }
    ctx.restore();
  }

  function finishModal(result) {
    const resFn = modalState.resolve;
    modalState.open = false;
    modalState.resolve = null;
    const m = document.getElementById("studio-upload-modal");
    if (m) m.classList.remove("open");
    if (typeof resFn === "function") resFn(result);
  }

  function openModal(mode, opts) {
    ensureModalDOM();
    return new Promise((resolve) => {
      modalState.open = true;
      modalState.mode = mode;
      modalState.stage = "pick";
      modalState.opts = opts || {};
      modalState.resolve = resolve;
      modalState.srcImg = null;
      modalState.srcInfo = null;
      modalState.refImg = null;
      modalState.refW = Number(opts && opts.targetW) || 0;
      modalState.refH = Number(opts && opts.targetH) || 0;

      const kind = (opts && opts.kind) || (mode === "image" ? "png" : "any");
      const km = KIND_META[kind] || KIND_META.any;

      document.getElementById("su-title").textContent = (opts && opts.title) || (mode === "image" ? "🖼️ 上传并裁剪替换图片" : `📂 上传${km.label}`);
      document.getElementById("su-subtitle").textContent =
        (opts && opts.subtitle) ||
        (mode === "image" ? "直接拖入图片或 Ctrl+V 粘贴，选完后自动进入二级裁剪与参考尺寸微调" : "支持直接拖入窗口、粘贴文件路径或打开系统文件管理器");
      document.getElementById("su-drop-icon").textContent = mode === "image" ? "🖼️" : "📥";
      document.getElementById("su-drop-title").textContent = mode === "image" ? "把图片直接拖进这里，或 Ctrl+V 粘贴" : `把${km.label}直接拖进这里`;
      document.getElementById("su-drop-hint").textContent =
        mode === "image"
          ? "支持 PNG / JPG / WebP · 拖入或选图后将进入二级尺寸裁剪微调（不会压扁）"
          : `支持 ${km.label} · 拖入后立刻读取，也可在下方粘贴路径或打开文件管理器`;
      document.getElementById("su-hidden-input").accept = (opts && opts.accept) || km.accept;
      document.getElementById("su-path-input").value = (opts && opts.initialPath) || "";
      document.getElementById("su-stage-pick").style.display = "block";
      document.getElementById("su-stage-crop").style.display = "none";
      setPickStatus("", false);

      // Load optional original reference image to display true native size & ghost overlay
      const refBanner = document.getElementById("su-ref-banner");
      const refMini = document.getElementById("su-ref-mini");
      const refTxt = document.getElementById("su-ref-text");
      if (mode === "image" && (opts.refImageUrl || (opts.targetW && opts.targetH))) {
        refBanner.style.display = "flex";
        refMini.style.display = "none";
        const baseLbl = opts.refLabel || "游戏原图";
        if (opts.targetW && opts.targetH) {
          refTxt.innerHTML = `🎯 <b>${esc(baseLbl)}参考尺寸：</b><code>${opts.targetW} × ${opts.targetH} px</code>（选完图片后自动进入二级裁剪，支持平移缩放与原图参考对照）`;
        } else {
          refTxt.innerHTML = `🎯 正在读取 <b>${esc(baseLbl)}</b> 的真实尺寸作为裁剪参考...`;
        }
        if (opts.refImageUrl) {
          loadImg(opts.refImageUrl)
            .then((rim) => {
              if (!modalState.open) return;
              modalState.refImg = rim;
              if (!opts.forceTargetSize && rim.naturalWidth >= 16 && rim.naturalHeight >= 16) {
                modalState.refW = rim.naturalWidth;
                modalState.refH = rim.naturalHeight;
              }
              refMini.src = opts.refImageUrl;
              refMini.style.display = "block";
              const rw = modalState.refW || rim.naturalWidth;
              const rh = modalState.refH || rim.naturalHeight;
              refTxt.innerHTML = `🎯 <b>${esc(baseLbl)}真实参考尺寸：</b><code>${rw} × ${rh} px</code>（宽:高 = ${(rw / Math.max(1, rh)).toFixed(2)}）· 选完图片后进入二级裁剪，可叠加此原图轮廓对齐！`;
            })
            .catch(() => {
              if (!modalState.open) return;
              if (!opts.targetW || !opts.targetH) {
                refBanner.style.display = "none";
              }
            });
        }
      } else {
        refBanner.style.display = "none";
      }

      document.getElementById("studio-upload-modal").classList.add("open");
    });
  }

  window.StudioUpload = {
    pickFile(opts) {
      return openModal("file", opts || {});
    },
    pickAndEditImage(opts) {
      return openModal("image", opts || {});
    },
    close() {
      if (modalState.open) finishModal(null);
    },
    async _openNativeExplorer() {
      const opts = modalState.opts || {};
      const kind = opts.browseKind || opts.kind || (modalState.mode === "image" ? "png" : "any");
      try {
        setPickStatus("正在打开系统文件管理器...", false);
        let chosen = "";
        if (opts.useSkillFxPicker) {
          const r = await api("skill_fx_pick_file", { kind });
          chosen = (r && !r.cancelled && r.path) ? r.path : "";
        } else {
          const payload = { kind };
          if (opts.initialDir) payload.initial_dir = opts.initialDir;
          const r = await api("browse_file", payload);
          chosen = (r && r.path) ? r.path : "";
        }
        if (!chosen) {
          setPickStatus("已取消文件选择", false);
          return;
        }
        const info = await api("stage_local_file", { path: chosen });
        await onFileReady(info);
      } catch (e) {
        setPickStatus("打开失败：" + e.message, true);
      }
    },
    async _submitManualPath() {
      const raw = (document.getElementById("su-path-input")?.value || "").trim().replace(/^["']|["']$/g, "");
      if (!raw) {
        setPickStatus("请先粘贴完整文件路径", true);
        return;
      }
      try {
        setPickStatus("正在校验本地文件路径...", false);
        const info = await api("stage_local_file", { path: raw });
        await onFileReady(info);
      } catch (e) {
        setPickStatus(e.message, true);
      }
    },
    _backToPick() {
      modalState.stage = "pick";
      document.getElementById("su-stage-crop").style.display = "none";
      document.getElementById("su-stage-pick").style.display = "block";
      setPickStatus("", false);
    },
    _applyFit(mode) {
      applyFitMode(mode);
    },
    _resetView() {
      modalState.flipX = false;
      applyFitMode(modalState.opts.defaultFit || "cover");
    },
    _toggleFlipX() {
      modalState.flipX = !modalState.flipX;
      renderCropStage();
    },
    _onZoomSlider(val) {
      if (!modalState.srcImg) return;
      const baseFit = Math.min(modalState.targetW / modalState.srcImg.naturalWidth, modalState.targetH / modalState.srcImg.naturalHeight);
      setZoomScale(baseFit * (parseFloat(val) / 100));
    },
    _onGhostToggle(checked) {
      modalState.showGhost = !!checked;
      const opWrap = document.getElementById("su-ghost-op-wrap");
      if (opWrap) opWrap.style.display = modalState.showGhost ? "flex" : "none";
      renderCropStage();
    },
    _onGhostAlpha(val) {
      modalState.ghostAlpha = Math.max(0.05, Math.min(0.95, (parseFloat(val) || 38) / 100));
      renderCropStage();
    },
    async _applySmartBgRemove() {
      const baseImg = modalState.origSrcImg || modalState.srcImg;
      if (!baseImg) return;
      const tol = Math.max(8, Math.min(110, parseInt((document.getElementById("su-bgrm-tol") || {}).value || "34", 10)));
      const feather = Math.max(0, Math.min(3, parseInt((document.getElementById("su-bgrm-feather") || {}).value || "1", 10)));
      setCropStatus("正在执行本地智能边缘去背...", false);
      try {
        const w = baseImg.naturalWidth;
        const h = baseImg.naturalHeight;
        const cv = document.createElement("canvas");
        cv.width = w;
        cv.height = h;
        const ctx = cv.getContext("2d");
        ctx.drawImage(baseImg, 0, 0, w, h);
        const imgData = ctx.getImageData(0, 0, w, h);
        const d = imgData.data;

        // Sample 4 corners & border midpoints to identify dominant background colors
        const seeds = [
          [0, 0], [w - 1, 0], [0, h - 1], [w - 1, h - 1],
          [w >> 1, 0], [w >> 1, h - 1], [0, h >> 1], [w - 1, h >> 1],
        ];
        const bgColors = [];
        for (const [sx, sy] of seeds) {
          const p = (sy * w + sx) * 4;
          if (d[p + 3] > 20) bgColors.push([d[p], d[p + 1], d[p + 2]]);
        }
        if (!bgColors.length) {
          setCropStatus("图片四周已是透明背景，无需去背。", false);
          return;
        }
        const tolSq = tol * tol * 3;
        const isBgPixel = (idx) => {
          const p = idx * 4;
          if (d[p + 3] <= 12) return true;
          const r = d[p], g = d[p + 1], b = d[p + 2];
          for (let i = 0; i < bgColors.length; i++) {
            const dr = r - bgColors[i][0];
            const dg = g - bgColors[i][1];
            const db = b - bgColors[i][2];
            if (dr * dr + dg * dg + db * db <= tolSq) return true;
          }
          return false;
        };

        // Flood-fill from all 4 borders so foreground interior pixels of similar color stay protected!
        const n = w * h;
        const visited = new Uint8Array(n);
        const bgMask = new Uint8Array(n);
        const queue = new Int32Array(n);
        let qh = 0, qt = 0;
        const pushSeed = (x, y) => {
          const idx = y * w + x;
          if (visited[idx]) return;
          visited[idx] = 1;
          if (isBgPixel(idx)) {
            bgMask[idx] = 1;
            queue[qt++] = idx;
          }
        };
        for (let x = 0; x < w; x++) { pushSeed(x, 0); pushSeed(x, h - 1); }
        for (let y = 1; y < h - 1; y++) { pushSeed(0, y); pushSeed(w - 1, y); }

        while (qh < qt) {
          const cur = queue[qh++];
          const cx = cur % w;
          const cy = (cur - cx) / w;
          if (cx > 0) pushSeed(cx - 1, cy);
          if (cx + 1 < w) pushSeed(cx + 1, cy);
          if (cy > 0) pushSeed(cx, cy - 1);
          if (cy + 1 < h) pushSeed(cx, cy + 1);
        }

        let removedCnt = 0;
        for (let i = 0; i < n; i++) {
          if (bgMask[i]) {
            d[i * 4 + 3] = 0;
            removedCnt++;
          }
        }
        // Optional soft edge feathering on boundary pixels touching removed background
        if (feather > 0 && removedCnt > 0) {
          const alphaCopy = new Uint8Array(n);
          for (let i = 0; i < n; i++) alphaCopy[i] = d[i * 4 + 3];
          for (let pass = 0; pass < feather; pass++) {
            const nextA = new Uint8Array(alphaCopy);
            for (let y = 1; y < h - 1; y++) {
              for (let x = 1; x < w - 1; x++) {
                const i = y * w + x;
                if (alphaCopy[i] > 0 && (alphaCopy[i - 1] === 0 || alphaCopy[i + 1] === 0 || alphaCopy[i - w] === 0 || alphaCopy[i + w] === 0)) {
                  const avg = (alphaCopy[i] * 2 + alphaCopy[i - 1] + alphaCopy[i + 1] + alphaCopy[i - w] + alphaCopy[i + w]) / 6;
                  nextA[i] = Math.round(avg * 0.72);
                }
              }
            }
            alphaCopy.set(nextA);
          }
          for (let i = 0; i < n; i++) d[i * 4 + 3] = alphaCopy[i];
        }

        ctx.putImageData(imgData, 0, 0);
        const cutoutImg = await loadImg(cv.toDataURL("image/png"));
        modalState.srcImg = cutoutImg;
        modalState.bgRemoved = true;
        const rstBtn = document.getElementById("su-btn-bgrm-reset");
        if (rstBtn) rstBtn.style.display = "inline-flex";
        renderCropStage();
        const pct = Math.round((removedCnt * 100) / Math.max(1, n));
        setCropStatus(`✅ 已去除 ${pct}% 背景像素（容差 ${tol} / 羽化 ${feather}px），不满意可调容差重试或点「还原原图」`, false);
      } catch (e) {
        setCropStatus("去背失败：" + e.message, true);
      }
    },
    _restoreOrigImg() {
      if (!modalState.origSrcImg) return;
      modalState.srcImg = modalState.origSrcImg;
      modalState.bgRemoved = false;
      const rstBtn = document.getElementById("su-btn-bgrm-reset");
      if (rstBtn) rstBtn.style.display = "none";
      renderCropStage();
      setCropStatus("已还原原始图片", false);
    },
    async _confirmCrop() {
      if (!modalState.srcImg) return;
      const btn = document.getElementById("su-btn-confirm");
      const origHtml = btn ? btn.innerHTML : "";
      if (btn) {
        btn.disabled = true;
        btn.innerHTML = `<span class="btn-spin"></span> 导出裁剪图...`;
      }
      try {
        const tw = modalState.targetW;
        const th = modalState.targetH;
        const outCv = document.createElement("canvas");
        outCv.width = tw;
        outCv.height = th;
        const ctx = outCv.getContext("2d");
        ctx.imageSmoothingEnabled = true;
        ctx.imageSmoothingQuality = "high";
        const im = modalState.srcImg;
        ctx.save();
        ctx.translate(tw * 0.5 + modalState.tx, th * 0.5 + modalState.ty);
        if (modalState.flipX) ctx.scale(-1, 1);
        if (modalState.stretchMode) {
          ctx.drawImage(im, -tw * 0.5, -th * 0.5, tw, th);
        } else {
          const dw = im.naturalWidth * modalState.scale;
          const dh = im.naturalHeight * modalState.scale;
          ctx.drawImage(im, -dw * 0.5, -dh * 0.5, dw, dh);
        }
        ctx.restore();

        setCropStatus(`正在生成 ${tw}×${th} 无损 PNG...`, false);
        const blob = await new Promise((res) => outCv.toBlob(res, "image/png"));
        if (!blob) throw new Error("画布导出 PNG 失败");
        const baseNm = ((modalState.srcInfo && modalState.srcInfo.orig_name) || "cropped").replace(/\.[^.]+$/, "");
        const uploaded = await uploadRawBinary(blob, `${baseNm}_${tw}x${th}.png`, (m) => setCropStatus(m, false));
        uploaded.fit_mode = "stretch"; // Already cropped to exact targetW x targetH!
        finishModal(uploaded);
      } catch (e) {
        setCropStatus("导出失败：" + e.message, true);
      } finally {
        if (btn) {
          btn.disabled = false;
          btn.innerHTML = origHtml;
        }
      }
    },
  };
})();
