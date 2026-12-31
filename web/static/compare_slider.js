/* Interactive Before / After Comparison Slider (↔️ 换前/换后左右对比滑块) for SeerSkin Studio v2.0 */
(function () {
  "use strict";

  let _modalInjected = false;
  let _pos = 50;
  let _dragging = false;

  function _injectStyles() {
    if (document.getElementById("cs-slider-styles")) return;
    const style = document.createElement("style");
    style.id = "cs-slider-styles";
    style.textContent = `
      .cs-stage-wrap {
        position: relative;
        width: 100%;
        height: min(62vh, 520px);
        min-height: 300px;
        border-radius: 12px;
        overflow: hidden;
        user-select: none;
        touch-action: none;
        border: 1px solid var(--border);
        cursor: ew-resize;
      }
      .cs-stage-wrap.bg-checker {
        background-color: #161d2e;
        background-image:
          linear-gradient(45deg, #212c44 25%, transparent 25%),
          linear-gradient(-45deg, #212c44 25%, transparent 25%),
          linear-gradient(45deg, transparent 75%, #212c44 75%),
          linear-gradient(-45deg, transparent 75%, #212c44 75%);
        background-size: 24px 24px;
        background-position: 0 0, 0 12px, 12px -12px, -12px 0;
      }
      .cs-stage-wrap.bg-dark { background: #0b101c; }
      .cs-stage-wrap.bg-light { background: #eef3fb; }
      .cs-layer {
        position: absolute;
        inset: 0;
        display: flex;
        align-items: center;
        justify-content: center;
        overflow: hidden;
        pointer-events: none;
      }
      .cs-layer img {
        width: 90%;
        height: 90%;
        max-width: 90%;
        max-height: 90%;
        object-fit: contain;
        display: block;
        user-select: none;
        -webkit-user-drag: none;
      }
      .cs-badge {
        position: absolute;
        top: 12px;
        padding: 5px 11px;
        border-radius: 999px;
        font-size: 12px;
        font-weight: 700;
        letter-spacing: 0.3px;
        backdrop-filter: blur(8px);
        pointer-events: none;
        z-index: 6;
        box-shadow: 0 4px 12px rgba(0, 0, 0, 0.28);
      }
      .cs-badge-left {
        left: 14px;
        background: rgba(15, 23, 42, 0.78);
        color: #dbeafe;
        border: 1px solid rgba(96, 165, 250, 0.45);
      }
      .cs-badge-right {
        right: 14px;
        background: rgba(13, 148, 136, 0.85);
        color: #ffffff;
        border: 1px solid rgba(94, 234, 212, 0.6);
      }
      .cs-divider {
        position: absolute;
        top: 0;
        bottom: 0;
        width: 3px;
        background: linear-gradient(180deg, #38bdf8, #818cf8, #2dd4bf);
        box-shadow: 0 0 14px rgba(56, 189, 248, 0.85);
        transform: translateX(-1.5px);
        z-index: 8;
        pointer-events: none;
      }
      .cs-handle {
        position: absolute;
        top: 50%;
        left: 50%;
        transform: translate(-50%, -50%);
        width: 42px;
        height: 42px;
        border-radius: 50%;
        background: linear-gradient(135deg, #2563eb, #0d9488);
        border: 2.5px solid #ffffff;
        color: #ffffff;
        display: flex;
        align-items: center;
        justify-content: center;
        font-size: 16px;
        font-weight: 900;
        box-shadow: 0 6px 20px rgba(0, 0, 0, 0.45);
        pointer-events: none;
      }
      .cs-controls {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        justify-content: space-between;
        gap: 10px;
        margin-top: 12px;
      }
      .cs-pct {
        font-family: ui-monospace, Consolas, monospace;
        font-size: 12px;
        color: var(--text-sec);
        min-width: 90px;
      }
    `;
    document.head.appendChild(style);
  }

  function _ensureModal() {
    _injectStyles();
    if (_modalInjected && document.getElementById("cs-compare-modal")) return;
    const div = document.createElement("div");
    div.id = "cs-compare-modal";
    div.className = "modal-backdrop";
    div.innerHTML = `
      <div class="modal-box" style="width:min(940px, 95vw); max-height:92vh;">
        <div class="row" style="justify-content:space-between; align-items:center; margin-bottom:10px;">
          <div>
            <div id="cs-title" style="font-size:16px; font-weight:800;">↔️ 换前 / 换后交互对比</div>
            <div id="cs-note" style="font-size:12px; color:var(--text-sec); margin-top:2px;">左右拖动分割线，直观对比官方原版与换肤效果（支持键盘 ← / → 微调）</div>
          </div>
          <button class="btn btn-sm" id="cs-close-btn">✕ 关闭</button>
        </div>
        <div class="cs-stage-wrap bg-checker" id="cs-stage">
          <div class="cs-layer" id="cs-after-layer">
            <img id="cs-after-img" alt="换肤效果" />
          </div>
          <div class="cs-layer" id="cs-before-layer" style="clip-path: inset(0 50% 0 0);">
            <img id="cs-before-img" alt="官方原版" />
          </div>
          <div class="cs-badge cs-badge-left" id="cs-before-label">官方原版</div>
          <div class="cs-badge cs-badge-right" id="cs-after-label">换肤效果</div>
          <div class="cs-divider" id="cs-divider" style="left:50%;">
            <div class="cs-handle">↔</div>
          </div>
        </div>
        <div class="cs-controls">
          <div class="row" style="gap:6px;">
            <button class="btn btn-sm" data-cs-jump="100">◀ 100% 原版</button>
            <button class="btn btn-sm btn-primary" data-cs-jump="50">↔ 50% 对半</button>
            <button class="btn btn-sm btn-teal" data-cs-jump="0">100% 换肤 ▶</button>
            <span class="cs-pct" id="cs-pct-label">分割线：50%</span>
          </div>
          <div class="row" style="gap:6px;">
            <button class="btn btn-sm" data-cs-bg="bg-checker">网格底</button>
            <button class="btn btn-sm" data-cs-bg="bg-dark">深色底</button>
            <button class="btn btn-sm" data-cs-bg="bg-light">浅色底</button>
          </div>
        </div>
      </div>
    `;
    document.body.appendChild(div);
    _modalInjected = true;

    const stage = div.querySelector("#cs-stage");
    const closeBtn = div.querySelector("#cs-close-btn");
    closeBtn.addEventListener("click", closeModal);
    div.addEventListener("click", (e) => {
      if (e.target === div) closeModal();
    });

    function updateFromClientX(clientX) {
      const rect = stage.getBoundingClientRect();
      if (!rect.width) return;
      const pct = Math.max(0, Math.min(100, ((clientX - rect.left) / rect.width) * 100));
      setPosition(pct);
    }

    stage.addEventListener("pointerdown", (e) => {
      _dragging = true;
      stage.setPointerCapture(e.pointerId);
      updateFromClientX(e.clientX);
    });
    stage.addEventListener("pointermove", (e) => {
      if (!_dragging) return;
      updateFromClientX(e.clientX);
    });
    stage.addEventListener("pointerup", () => {
      _dragging = false;
    });
    stage.addEventListener("pointercancel", () => {
      _dragging = false;
    });

    div.querySelectorAll("[data-cs-jump]").forEach((btn) => {
      btn.addEventListener("click", () => setPosition(Number(btn.getAttribute("data-cs-jump"))));
    });
    div.querySelectorAll("[data-cs-bg]").forEach((btn) => {
      btn.addEventListener("click", () => {
        stage.classList.remove("bg-checker", "bg-dark", "bg-light");
        stage.classList.add(btn.getAttribute("data-cs-bg"));
      });
    });

    document.addEventListener("keydown", (e) => {
      const m = document.getElementById("cs-compare-modal");
      if (!m || !m.classList.contains("open")) return;
      if (e.key === "Escape") closeModal();
      else if (e.key === "ArrowLeft") setPosition(Math.max(0, _pos - 3));
      else if (e.key === "ArrowRight") setPosition(Math.min(100, _pos + 3));
    });
  }

  function setPosition(pct) {
    _pos = Math.max(0, Math.min(100, Number(pct) || 0));
    const beforeLayer = document.getElementById("cs-before-layer");
    const divider = document.getElementById("cs-divider");
    const pctLabel = document.getElementById("cs-pct-label");
    if (beforeLayer) beforeLayer.style.clipPath = `inset(0 ${(100 - _pos).toFixed(2)}% 0 0)`;
    if (divider) divider.style.left = `${_pos.toFixed(2)}%`;
    if (pctLabel) pctLabel.textContent = `分割线：${Math.round(_pos)}%`;
  }

  function openModal(opts) {
    _ensureModal();
    const o = opts || {};
    const m = document.getElementById("cs-compare-modal");
    document.getElementById("cs-title").textContent = o.title || "↔️ 换前 / 换后交互对比";
    document.getElementById("cs-note").textContent =
      o.note || "左右拖动分割线，直观对比官方原版与换肤效果（支持键盘 ← / → 微调）";
    document.getElementById("cs-before-label").textContent = o.beforeLabel || "官方原版";
    document.getElementById("cs-after-label").textContent = o.afterLabel || "换肤效果";

    const bImg = document.getElementById("cs-before-img");
    const aImg = document.getElementById("cs-after-img");
    bImg.src = o.beforeUrl || "";
    aImg.src = o.afterUrl || "";

    const stage = document.getElementById("cs-stage");
    stage.classList.remove("bg-checker", "bg-dark", "bg-light");
    stage.classList.add(o.bgMode || "bg-checker");

    setPosition(typeof o.initialPct === "number" ? o.initialPct : 50);
    m.classList.add("open");
  }

  function closeModal() {
    const m = document.getElementById("cs-compare-modal");
    if (m) m.classList.remove("open");
  }

  window.CompareSlider = {
    openModal,
    closeModal,
    setPosition,
  };
})();
