/* SeerSkin Studio — AI 副驾驶悬浮抽屉 & API/MCP 配置面板
 * 独立零侵入前端模块，自动复用主界面 CSS 主题变量与全局 api() / toast() / switchPage() / renderState()
 * 全局暴露: window.AiCopilot = { open, close, toggle, openSettings, sendPrompt }
 */
(function () {
  "use strict";

  if (window.AiCopilot) return;

  const LS_WIDE_KEY = "seerskin_ai_copilot_wide";

  // 后端未返回预设时的兜底预设表
  const FALLBACK_LLM_PRESETS = [
    {
      id: "deepseek",
      name: "DeepSeek",
      base_url: "https://api.deepseek.com/v1",
      default_model: "deepseek-chat",
      note: "国内直连稳定，性价比高，原生支持 Function Calling",
    },
    {
      id: "openai",
      name: "OpenAI",
      base_url: "https://api.openai.com/v1",
      default_model: "gpt-4o-mini",
      note: "官方 OpenAI 接口，国内网络建议开启自动代理",
    },
    {
      id: "gemini",
      name: "Gemini (OpenAI兼容)",
      base_url: "https://generativelanguage.googleapis.com/v1beta/openai",
      default_model: "gemini-2.5-flash",
      note: "Google Gemini 官方 OpenAI 兼容端点",
    },
    {
      id: "siliconflow",
      name: "硅基流动",
      base_url: "https://api.siliconflow.cn/v1",
      default_model: "Qwen/Qwen2.5-72B-Instruct",
      note: "国内免梯高速，聚合多款开源大模型",
    },
    {
      id: "openrouter",
      name: "OpenRouter",
      base_url: "https://openrouter.ai/api/v1",
      default_model: "google/gemini-2.5-flash",
      note: "一站聚合多家顶级模型",
    },
    {
      id: "ollama",
      name: "本地 Ollama",
      base_url: "http://127.0.0.1:11434/v1",
      default_model: "qwen2.5:14b",
      note: "本机部署免 API Key，自动直连不走代理",
    },
    {
      id: "custom",
      name: "自定义中转",
      base_url: "",
      default_model: "",
      note: "兼容任意 OpenAI Chat Completions 协议服务商",
    },
  ];

  const FALLBACK_IMAGE_PRESETS = [
    {
      id: "gemini_native",
      name: "Gemini 原生生图",
      base_url: "https://generativelanguage.googleapis.com/v1beta",
      protocol: "gemini_native",
      default_model: "gemini-2.5-flash-image",
      note: "Google Nano Banana / Gemini 原生图像生成与改图",
    },
    {
      id: "openai_images",
      name: "OpenAI Images",
      base_url: "https://api.openai.com/v1",
      protocol: "openai_images",
      default_model: "gpt-image-1",
      note: "标准 /images/generations 协议",
    },
    {
      id: "siliconflow_flux",
      name: "硅基流动 Flux",
      base_url: "https://api.siliconflow.cn/v1",
      protocol: "openai_images",
      default_model: "black-forest-labs/FLUX.1-schnell",
      note: "国内免梯高速生图，支持 Flux / Kolors 等模型",
    },
    {
      id: "openrouter_image",
      name: "OpenRouter 生图",
      base_url: "https://openrouter.ai/api/v1",
      protocol: "openai_chat_image",
      default_model: "google/gemini-2.5-flash-image-preview",
      note: "通过多模态 Chat 接口返回图像",
    },
    {
      id: "relay",
      name: "第三方中转",
      base_url: "",
      protocol: "auto",
      default_model: "gemini-2.5-flash-image",
      note: "自动识别原生生图、Images 或 Chat 多模态接口",
    },
    {
      id: "custom",
      name: "自定义",
      base_url: "",
      protocol: "auto",
      default_model: "",
      note: "自由填写任意兼容生图端点与模型名",
    },
  ];

  const QUICK_PROMPTS = [
    {
      label: "🔍 查一下本地有哪些带变形的 Spine 精灵",
      prompt: "查一下本地有哪些带变形的 Spine 精灵",
    },
    {
      label: "⚡ 把所有精灵大招视频一键开 3 倍速",
      prompt: "把所有精灵大招视频一键开 3 倍速",
    },
    {
      label: "📦 查看当前所有已生效修改与方案",
      prompt: "查看当前所有已生效修改与方案",
    },
    {
      label: "🎭 帮我搜一下赛尔套装里带「暗」或「星」字的套装",
      prompt: "帮我搜一下赛尔套装里带「暗」或「星」字的套装",
    },
    {
      label: "🖼️ 渲染一张 #1400901 神流的高清待机预览图",
      prompt: "渲染一张 #1400901 神流的高清待机预览图",
    },
    {
      label: "🎨 帮我画一张赛博霓虹风格精灵头像（需配置生图模型）",
      prompt: "帮我画一张赛博霓虹风格精灵头像",
    },
  ];

  const PAGE_ALIAS = {
    videos: "petvideos",
    pet_videos: "petvideos",
    petvideo: "petvideos",
    anim: "preview",
    animation: "preview",
    swf: "workshop",
    skin: "swap",
    catalog: "swap",
    avatar: "avatar_dressup",
    dressup: "avatar_dressup",
    suits: "avatar_dressup",
    profile: "profile_art",
    tier2: "tier2ui",
    media: "mediaui",
    bgm: "mediaui",
    battle: "battleui",
    sim: "battlesim",
    voice: "skillfx",
    replay: "replays",
    log: "logs",
    setting: "settings",
  };

  function newSessionId() {
    return "aic_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2, 8);
  }

  function escHtml(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (m) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m];
    });
  }

  function escAttr(s) {
    return escHtml(s).replace(/`/g, "&#96;");
  }

  function isLocalUrl(url) {
    const u = String(url || "").trim().toLowerCase();
    return (
      u.startsWith("http://127.0.0.1") ||
      u.startsWith("http://localhost") ||
      u.startsWith("http://[::1]") ||
      u.startsWith("http://0.0.0.0")
    );
  }

  async function callApi(method, body) {
    if (typeof window.api === "function") {
      return await window.api(method, body || {});
    }
    const headers = { "Content-Type": "application/json" };
    if (typeof window.TOKEN === "string" && window.TOKEN) {
      headers["X-Studio-Token"] = window.TOKEN;
    }
    const resp = await fetch("/api/" + method, {
      method: "POST",
      headers: headers,
      body: JSON.stringify(body || {}),
    });
    const data = await resp.json();
    if (!data.ok) throw new Error(data.error || "请求失败");
    return data.result;
  }

  function showToast(msg, isErr) {
    if (typeof window.toast === "function") {
      window.toast(msg, !!isErr);
    }
  }

  async function copyText(text) {
    const str = String(text == null ? "" : text);
    if (!str) return false;
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(str);
        return true;
      }
    } catch (_) {
      // Fallback below
    }
    try {
      const ta = document.createElement("textarea");
      ta.value = str;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.left = "-9999px";
      ta.style.top = "-9999px";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      ta.remove();
      return ok;
    } catch (_) {
      return false;
    }
  }

  // 轻量安全 Markdown 渲染（先转义，再做结构化排版）
  function renderMarkdown(raw) {
    const src = String(raw == null ? "" : raw).replace(/\r\n/g, "\n");
    if (!src.trim()) return "";

    const codeBlocks = [];
    const withCodeTokens = src.replace(/```([a-zA-Z0-9_+-]*)\n?([\s\S]*?)```/g, function (_, lang, code) {
      const idx = codeBlocks.length;
      const cleanCode = code.replace(/\n$/, "");
      codeBlocks.push({ lang: (lang || "").trim(), code: cleanCode });
      return "\u0000CODEBLOCK_" + idx + "\u0000";
    });

    function formatInline(line) {
      const inlineCodes = [];
      let s = escHtml(line).replace(/`([^`\n]+)`/g, function (_, c) {
        const idx = inlineCodes.length;
        inlineCodes.push(c);
        return "\u0001IC_" + idx + "\u0001";
      });
      s = s.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
      s = s.replace(/__([^_\n]+)__/g, "<strong>$1</strong>");
      s = s.replace(/(^|[^\*])\*([^*\n]+)\*(?!\*)/g, "$1<em>$2</em>");
      s = s.replace(/\u0001IC_(\d+)\u0001/g, function (_, i) {
        return '<code class="aic-inline-code">' + inlineCodes[Number(i)] + "</code>";
      });
      return s;
    }

    const lines = withCodeTokens.split("\n");
    const out = [];
    let inUl = false;
    let inOl = false;

    function closeLists() {
      if (inUl) {
        out.push("</ul>");
        inUl = false;
      }
      if (inOl) {
        out.push("</ol>");
        inOl = false;
      }
    }

    function parseTableRow(rowStr) {
      let t = rowStr.trim();
      if (t.startsWith("|")) t = t.slice(1);
      if (t.endsWith("|")) t = t.slice(0, -1);
      return t.split("|").map(function (c) { return c.trim(); });
    }

    function isTableSep(rowStr) {
      const cells = parseTableRow(rowStr);
      return cells.length >= 1 && cells.every(function (c) { return /^:?-{2,}:?$/.test(c); });
    }

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];

      // GFM 表格检测：当前行含 | 且下一行为 |---|---| 分隔行
      if (
        line.indexOf("|") !== -1 &&
        i + 1 < lines.length &&
        lines[i + 1].indexOf("|") !== -1 &&
        isTableSep(lines[i + 1])
      ) {
        closeLists();
        const headers = parseTableRow(line);
        const bodyRows = [];
        let j = i + 2;
        while (j < lines.length && lines[j].trim() && lines[j].indexOf("|") !== -1) {
          bodyRows.push(parseTableRow(lines[j]));
          j++;
        }
        let tbl = '<div class="aic-md-table-wrap"><table class="aic-md-table"><thead><tr>';
        headers.forEach(function (h) {
          tbl += "<th>" + formatInline(h) + "</th>";
        });
        tbl += "</tr></thead><tbody>";
        bodyRows.forEach(function (r) {
          tbl += "<tr>";
          for (let c = 0; c < headers.length; c++) {
            tbl += "<td>" + formatInline(r[c] != null ? r[c] : "") + "</td>";
          }
          tbl += "</tr>";
        });
        tbl += "</tbody></table></div>";
        out.push(tbl);
        i = j - 1;
        continue;
      }

      const cbMatch = line.match(/^\s*\u0000CODEBLOCK_(\d+)\u0000\s*$/);
      if (cbMatch) {
        closeLists();
        const block = codeBlocks[Number(cbMatch[1])];
        const langTag = block.lang ? '<span class="aic-code-lang">' + escHtml(block.lang) + "</span>" : "<span>code</span>";
        out.push(
          '<div class="aic-code-wrap">' +
            '<div class="aic-code-head">' +
              langTag +
              '<button type="button" class="aic-mini-btn aic-copy-code-btn">📋 复制</button>' +
            "</div>" +
            '<pre class="aic-code-pre"><code>' + escHtml(block.code) + "</code></pre>" +
          "</div>"
        );
        continue;
      }

      if (/^\s*---+\s*$/.test(line)) {
        closeLists();
        out.push('<hr class="aic-hr" />');
        continue;
      }

      const hMatch = line.match(/^\s*(#{1,4})\s+(.+)$/);
      if (hMatch) {
        closeLists();
        const lvl = Math.min(4, Math.max(2, hMatch[1].length + 1));
        out.push('<div class="aic-md-h aic-md-h' + lvl + '">' + formatInline(hMatch[2]) + "</div>");
        continue;
      }

      const bqMatch = line.match(/^\s*>\s?(.*)$/);
      if (bqMatch) {
        closeLists();
        out.push('<blockquote class="aic-bq">' + formatInline(bqMatch[1]) + "</blockquote>");
        continue;
      }

      const ulMatch = line.match(/^\s*[-*•]\s+(.+)$/);
      if (ulMatch) {
        if (inOl) {
          out.push("</ol>");
          inOl = false;
        }
        if (!inUl) {
          out.push('<ul class="aic-md-list">');
          inUl = true;
        }
        out.push("<li>" + formatInline(ulMatch[1]) + "</li>");
        continue;
      }

      const olMatch = line.match(/^\s*(\d+)\.\s+(.+)$/);
      if (olMatch) {
        if (inUl) {
          out.push("</ul>");
          inUl = false;
        }
        if (!inOl) {
          const startNum = Number(olMatch[1]) || 1;
          out.push(startNum > 1 ? '<ol class="aic-md-list" start="' + startNum + '">' : '<ol class="aic-md-list">');
          inOl = true;
        }
        out.push("<li>" + formatInline(olMatch[2]) + "</li>");
        continue;
      }

      if (!line.trim()) {
        closeLists();
        out.push('<div class="aic-md-gap"></div>');
        continue;
      }

      closeLists();
      // 支持一行中混排了代码块占位符的情况
      const replaced = line.replace(/\u0000CODEBLOCK_(\d+)\u0000/g, function (_, idx) {
        const block = codeBlocks[Number(idx)];
        return '<pre class="aic-code-pre"><code>' + escHtml(block.code) + "</code></pre>";
      });
      if (replaced.indexOf('<pre class="aic-code-pre">') !== -1) {
        out.push('<div class="aic-md-p">' + replaced + "</div>");
      } else {
        out.push('<div class="aic-md-p">' + formatInline(line) + "</div>");
      }
    }

    closeLists();
    return out.join("");
  }

  // ==================== 状态容器 ====================
  const state = {
    open: false,
    wide: false,
    tab: "chat", // "chat" | "settings"
    sessionId: newSessionId(),
    sending: false,
    guideDismissed: false,
    configLoaded: false,
    config: {
      llm: {
        preset: "deepseek",
        base_url: "https://api.deepseek.com/v1",
        api_key: "",
        has_key: false,
        model: "deepseek-chat",
        temperature: 0.3,
        max_tokens: 2048,
        use_proxy: "auto",
      },
      image: {
        enabled: false,
        preset: "gemini_native",
        protocol: "auto",
        base_url: "https://generativelanguage.googleapis.com/v1beta",
        api_key: "",
        has_key: false,
        model: "gemini-2.5-flash-image",
        size: "1024x1024",
        use_proxy: "auto",
      },
      stickers: {
        enabled: true,
        source: "auto",
        custom_dir: "",
        custom_count: 0,
        official_count: 28,
      },
      llm_presets: FALLBACK_LLM_PRESETS,
      image_presets: FALLBACK_IMAGE_PRESETS,
    },
    formState: {
      llmClearKey: false,
      imageClearKey: false,
      llmModels: [],
      llmModelsOpen: false,
      llmModelsQuery: "",
      llmModelsEndpoint: "",
      imageModels: [],
      imageModelsOpen: false,
      imageModelsQuery: "",
      imageModelsEndpoint: "",
    },
    mcpInfo: null,
    mcpLoaded: false,
    autoApprove: false,
    pendingAttachments: [], // [{ id, path, url, filename, orig_name, width, height }]
    uploadingAtts: false,
    messages: [], // { id, role: "user"|"assistant"|"error", text, attachments, model, tool_traces, preview_images, pending_approval, approvalState }
    msgSeq: 1,
    lightbox: {
      open: false,
      url: "",
      label: "",
      path: "",
      bg: "checker",
    },
  };

  try {
    state.wide = localStorage.getItem(LS_WIDE_KEY) === "1";
  } catch (_) {}

  // ==================== 样式注入 ====================
  function injectStyles() {
    if (document.getElementById("aic-styles")) return;
    const style = document.createElement("style");
    style.id = "aic-styles";
    style.textContent = `
/* ===== SeerSkin AI Copilot Styles ===== */
#aic-fab {
  position: fixed;
  right: 22px;
  bottom: 22px;
  z-index: 950;
  display: inline-flex;
  align-items: center;
  gap: 9px;
  padding: 11px 18px;
  border-radius: 999px;
  border: 1px solid rgba(255, 255, 255, 0.22);
  background: linear-gradient(135deg, #3b82f6 0%, #6366f1 55%, #14b8a6 100%);
  color: #ffffff;
  font-family: inherit;
  font-size: 13.5px;
  font-weight: 700;
  letter-spacing: 0.2px;
  cursor: pointer;
  box-shadow: 0 10px 28px rgba(59, 130, 246, 0.38), 0 2px 8px rgba(0, 0, 0, 0.28);
  transition: transform 0.2s cubic-bezier(0.2, 0.8, 0.2, 1), box-shadow 0.2s, opacity 0.2s;
  user-select: none;
}
#aic-fab:hover {
  transform: translateY(-2px) scale(1.02);
  box-shadow: 0 14px 34px rgba(59, 130, 246, 0.48), 0 4px 12px rgba(0, 0, 0, 0.32);
}
#aic-fab:active {
  transform: translateY(0) scale(0.98);
}
#aic-fab.hidden {
  opacity: 0;
  transform: translateY(14px) scale(0.9);
  pointer-events: none;
}
.aic-fab-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #cbd5e1;
  box-shadow: 0 0 0 0 rgba(203, 213, 225, 0.65);
  flex-shrink: 0;
  animation: aicPulse 2.4s ease-in-out infinite;
}
.aic-fab-dot.ready {
  background: #4ade80;
  box-shadow: 0 0 0 0 rgba(74, 222, 128, 0.75);
}
@keyframes aicPulse {
  0% { box-shadow: 0 0 0 0 rgba(74, 222, 128, 0.55); }
  70% { box-shadow: 0 0 0 7px rgba(74, 222, 128, 0); }
  100% { box-shadow: 0 0 0 0 rgba(74, 222, 128, 0); }
}

/* Drawer Shell */
#aic-drawer {
  position: fixed;
  top: 0;
  right: 0;
  bottom: 0;
  width: 470px;
  max-width: 96vw;
  z-index: 1050;
  display: flex;
  flex-direction: column;
  background: var(--bg-elev);
  border-left: 1px solid var(--border);
  box-shadow: -12px 0 42px rgba(0, 0, 0, 0.42);
  transform: translateX(104%);
  transition: transform 0.24s cubic-bezier(0.22, 1, 0.36, 1), width 0.22s ease;
  color: var(--text);
  overflow: hidden;
}
[data-theme="light"] #aic-drawer {
  box-shadow: -10px 0 36px rgba(15, 23, 42, 0.16);
}
#aic-drawer.open {
  transform: translateX(0);
}
#aic-drawer.wide {
  width: 680px;
  max-width: 96vw;
}

/* Header */
.aic-header {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 12px 14px 10px;
  border-bottom: 1px solid var(--border);
  background: var(--bg-elev);
}
.aic-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.aic-title-icon {
  width: 28px;
  height: 28px;
  border-radius: 9px;
  background: linear-gradient(135deg, #3b82f6, #6366f1 60%, #14b8a6);
  display: grid;
  place-items: center;
  font-size: 14px;
  color: #fff;
  flex-shrink: 0;
  box-shadow: 0 3px 10px rgba(59, 130, 246, 0.3);
}
.aic-title-text {
  font-size: 14.5px;
  font-weight: 800;
  letter-spacing: 0.2px;
  white-space: nowrap;
}
.aic-title-badge {
  font-size: 10.5px;
  font-weight: 700;
  padding: 2px 7px;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
}
.aic-head-actions {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-shrink: 0;
}
.aic-icon-btn {
  width: 30px;
  height: 30px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--bg-card);
  color: var(--text-sec);
  font-size: 13.5px;
  cursor: pointer;
  display: grid;
  place-items: center;
  transition: 0.14s;
}
.aic-icon-btn:hover {
  background: var(--bg-hover);
  color: var(--text);
  border-color: var(--accent);
}
.aic-icon-btn.active {
  background: var(--accent-soft);
  color: var(--accent);
  border-color: rgba(59, 130, 246, 0.45);
}

/* Tabs */
.aic-tabs {
  flex-shrink: 0;
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px;
  padding: 8px 14px;
  border-bottom: 1px solid var(--border);
  background: var(--bg);
}
.aic-tab-btn {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 7px 10px;
  border-radius: 9px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-sec);
  font-family: inherit;
  font-size: 12.5px;
  font-weight: 700;
  cursor: pointer;
  transition: 0.15s;
}
.aic-tab-btn:hover {
  background: var(--bg-hover);
  color: var(--text);
}
.aic-tab-btn.active {
  background: var(--bg-card);
  color: var(--accent);
  border-color: rgba(59, 130, 246, 0.35);
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.12);
}
.aic-tab-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--amber);
  display: none;
}
.aic-tab-dot.show {
  display: inline-block;
}

/* Panels */
.aic-panel {
  display: none;
  flex: 1;
  min-height: 0;
  flex-direction: column;
  overflow: hidden;
}
.aic-panel.active {
  display: flex;
}

/* Status Strip */
.aic-status-bar {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 14px;
  background: var(--bg-elev);
  border-bottom: 1px solid var(--border);
  font-size: 11.5px;
}
.aic-status-pills {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  min-width: 0;
}
.aic-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 8px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--bg-card);
  color: var(--text-sec);
  font-size: 11px;
  font-weight: 600;
  max-width: 190px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  cursor: pointer;
  transition: 0.14s;
}
.aic-pill:hover {
  border-color: var(--accent);
  color: var(--text);
}
.aic-pill.ok {
  border-color: rgba(34, 197, 94, 0.4);
  background: var(--ok-soft);
  color: var(--ok);
}
.aic-pill.teal {
  border-color: rgba(20, 184, 166, 0.4);
  background: var(--teal-soft);
  color: var(--teal);
}
.aic-pill.warn {
  border-color: rgba(245, 158, 11, 0.4);
  background: var(--amber-soft);
  color: var(--amber);
}

/* Unconfigured Guide Banner */
.aic-guide-card {
  margin: 10px 14px 0;
  padding: 11px 13px;
  border-radius: 11px;
  background: linear-gradient(135deg, var(--accent-soft), var(--teal-soft));
  border: 1px solid rgba(59, 130, 246, 0.35);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-shrink: 0;
}
.aic-guide-card.hidden {
  display: none;
}
.aic-guide-text {
  font-size: 12px;
  line-height: 1.5;
  color: var(--text);
}
.aic-guide-text small {
  display: block;
  color: var(--text-sec);
  font-size: 11px;
  margin-top: 2px;
}

/* Chat Messages Area */
.aic-chat-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  background: var(--bg);
  scrollbar-width: thin;
  scrollbar-color: var(--border) transparent;
}
.aic-chat-scroll::-webkit-scrollbar { width: 6px; }
.aic-chat-scroll::-webkit-scrollbar-thumb { background: var(--border); border-radius: 99px; }

/* Welcome Empty State */
.aic-welcome {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin: auto 0;
  padding: 6px 2px;
}
.aic-welcome-hero {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 16px;
  box-shadow: var(--shadow);
}
.aic-welcome-title {
  font-size: 15px;
  font-weight: 800;
  margin: 0 0 6px;
  display: flex;
  align-items: center;
  gap: 7px;
}
.aic-welcome-desc {
  font-size: 12.5px;
  color: var(--text-sec);
  line-height: 1.6;
  margin: 0;
}
.aic-chips-title {
  font-size: 11.5px;
  font-weight: 700;
  color: var(--text-muted);
  padding: 0 2px;
}
.aic-chips {
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.aic-chip {
  text-align: left;
  padding: 9px 12px;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: var(--bg-card);
  color: var(--text);
  font-family: inherit;
  font-size: 12.5px;
  font-weight: 500;
  line-height: 1.4;
  cursor: pointer;
  transition: 0.14s;
}
.aic-chip:hover {
  border-color: var(--accent);
  background: var(--bg-hover);
  transform: translateX(2px);
}

/* Message Row */
.aic-msg-row {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-width: 100%;
}
.aic-msg-row.user {
  align-items: flex-end;
}
.aic-msg-row.assistant,
.aic-msg-row.error {
  align-items: flex-start;
}
.aic-bubble {
  max-width: 92%;
  padding: 10px 13px;
  border-radius: 13px;
  font-size: 13px;
  line-height: 1.6;
  word-break: break-word;
  user-select: text;
}
.aic-msg-row.user .aic-bubble {
  background: var(--accent);
  color: #ffffff;
  border-bottom-right-radius: 4px;
  white-space: pre-wrap;
}
.aic-msg-row.assistant .aic-bubble {
  background: var(--bg-card);
  color: var(--text);
  border: 1px solid var(--border);
  border-bottom-left-radius: 4px;
}
.aic-msg-row.error .aic-bubble {
  background: var(--danger-soft);
  color: var(--danger);
  border: 1px solid rgba(239, 68, 68, 0.4);
  border-bottom-left-radius: 4px;
}
.aic-msg-meta {
  font-size: 10.5px;
  color: var(--text-muted);
  padding: 0 4px;
  display: flex;
  align-items: center;
  gap: 8px;
}

/* Markdown inside bubble */
.aic-md-p { margin: 2px 0; }
.aic-md-gap { height: 6px; }
.aic-md-h { font-weight: 800; margin: 8px 0 4px; color: var(--text); }
.aic-md-h2 { font-size: 14.5px; }
.aic-md-h3 { font-size: 13.5px; }
.aic-md-h4 { font-size: 13px; }
.aic-md-list { margin: 4px 0 6px; padding-left: 19px; }
.aic-md-list li { margin: 2px 0; }
.aic-bq {
  margin: 6px 0;
  padding: 5px 10px;
  border-left: 3px solid var(--accent);
  background: var(--accent-soft);
  border-radius: 0 6px 6px 0;
  color: var(--text-sec);
  font-size: 12.5px;
}
.aic-hr {
  border: none;
  border-top: 1px solid var(--border);
  margin: 8px 0;
}
.aic-md-table-wrap {
  margin: 7px 0;
  overflow-x: auto;
  border-radius: 9px;
  border: 1px solid var(--border);
  background: var(--bg);
}
.aic-md-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
  line-height: 1.45;
}
.aic-md-table th,
.aic-md-table td {
  padding: 6px 9px;
  text-align: left;
  border-bottom: 1px solid var(--border);
  border-right: 1px solid var(--border);
}
.aic-md-table th {
  white-space: nowrap;
}
.aic-md-table td {
  word-break: break-word;
}
.aic-md-table th:last-child,
.aic-md-table td:last-child {
  border-right: none;
}
.aic-md-table tbody tr:last-child td {
  border-bottom: none;
}
.aic-md-table thead th {
  background: var(--bg-hover);
  color: var(--text);
  font-weight: 700;
}
.aic-md-table tbody tr:nth-child(even) {
  background: rgba(148, 163, 184, 0.05);
}
.aic-inline-code {
  font-family: Consolas, "Cascadia Mono", monospace;
  font-size: 12px;
  padding: 1px 5px;
  border-radius: 5px;
  background: var(--bg-hover);
  border: 1px solid var(--border);
  color: var(--teal);
}
.aic-code-wrap {
  margin: 7px 0;
  border-radius: 9px;
  overflow: hidden;
  border: 1px solid var(--border);
  background: var(--bg);
}
.aic-code-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 4px 9px;
  background: var(--bg-hover);
  border-bottom: 1px solid var(--border);
  font-size: 11px;
  color: var(--text-sec);
}
.aic-code-pre {
  margin: 0;
  padding: 9px 11px;
  overflow-x: auto;
  font-family: Consolas, "Cascadia Mono", monospace;
  font-size: 11.8px;
  line-height: 1.5;
  color: var(--text);
  user-select: text;
}
.aic-mini-btn {
  border: 1px solid var(--border);
  background: var(--bg-card);
  color: var(--text-sec);
  border-radius: 6px;
  padding: 2px 7px;
  font-family: inherit;
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
  transition: 0.12s;
}
.aic-mini-btn:hover {
  border-color: var(--accent);
  color: var(--text);
}

/* Tool Traces */
.aic-traces {
  width: 92%;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: var(--bg-card);
  font-size: 12px;
  overflow: hidden;
}
.aic-traces summary {
  padding: 7px 11px;
  cursor: pointer;
  list-style: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-weight: 600;
  color: var(--text-sec);
  user-select: none;
}
.aic-traces summary::-webkit-details-marker { display: none; }
.aic-traces[open] summary {
  border-bottom: 1px solid var(--border);
  color: var(--text);
}
.aic-traces-list {
  padding: 6px 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  background: var(--bg);
}
.aic-trace-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 8px;
  border-radius: 7px;
  background: var(--bg-card);
  border: 1px solid var(--border);
}
.aic-trace-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-weight: 700;
  font-size: 11.8px;
}
.aic-trace-name {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
}
.aic-trace-ms {
  font-size: 10.5px;
  color: var(--text-muted);
  font-weight: 600;
  flex-shrink: 0;
}
.aic-trace-sum {
  font-size: 11.5px;
  color: var(--text-sec);
  user-select: text;
}

/* Preview Images */
.aic-img-grid {
  width: 92%;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
  gap: 8px;
}
.aic-img-grid.single {
  grid-template-columns: minmax(240px, 320px);
}
/* User Uploaded Attachment Preview */
.aic-att-bar {
  display: none;
  flex-wrap: wrap;
  gap: 7px;
  margin-bottom: 8px;
}
.aic-att-bar.show {
  display: flex;
}
.aic-att-chip {
  position: relative;
  width: 60px;
  height: 60px;
  border-radius: 9px;
  border: 1px solid var(--border);
  overflow: hidden;
  background: var(--bg);
  flex-shrink: 0;
}
.aic-att-chip img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
  cursor: zoom-in;
}
.aic-att-rm {
  position: absolute;
  top: 2px;
  right: 2px;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  border: none;
  background: rgba(15, 23, 42, 0.82);
  color: #fff;
  font-size: 12px;
  line-height: 1;
  cursor: pointer;
  display: grid;
  place-items: center;
}
.aic-att-rm:hover {
  background: var(--danger);
}
.aic-user-atts {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  justify-content: flex-end;
  max-width: 88%;
}
.aic-att-chip.file-chip {
  width: auto;
  max-width: 210px;
  height: auto;
  padding: 6px 26px 6px 9px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  background: var(--bg-card);
  font-size: 11.8px;
  color: var(--text);
}
.aic-att-file-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 600;
}
.aic-att-file-size {
  font-size: 10.5px;
  color: var(--text-muted);
  flex-shrink: 0;
}
.aic-user-file-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 10px;
  border-radius: 9px;
  background: var(--bg-card);
  border: 1px solid var(--border);
  font-size: 12px;
  color: var(--text);
  max-width: 260px;
}
.aic-user-att-thumb {
  width: 92px;
  height: 92px;
  border-radius: 10px;
  border: 1px solid var(--border);
  overflow: hidden;
  cursor: zoom-in;
  background: var(--bg-card);
}
.aic-user-att-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}
.aic-composer.dragover .aic-composer-box {
  border-color: var(--accent);
  background: var(--accent-soft);
  box-shadow: 0 0 0 2px var(--accent-soft);
}
.aic-attach-btn {
  width: 32px;
  height: 32px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--bg-card);
  color: var(--text-sec);
  cursor: pointer;
  display: grid;
  place-items: center;
  font-size: 15px;
  flex-shrink: 0;
  transition: 0.14s;
}
.aic-attach-btn:hover:not(:disabled) {
  border-color: var(--accent);
  color: var(--accent);
  background: var(--accent-soft);
}
.aic-attach-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.aic-img-card {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 10px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}
.aic-checker {
  background-color: #232936;
  background-image:
    linear-gradient(45deg, #2f3749 25%, transparent 25%),
    linear-gradient(-45deg, #2f3749 25%, transparent 25%),
    linear-gradient(45deg, transparent 75%, #2f3749 75%),
    linear-gradient(-45deg, transparent 75%, #2f3749 75%);
  background-size: 16px 16px;
  background-position: 0 0, 0 8px, 8px -8px, -8px 0;
}
[data-theme="light"] .aic-checker {
  background-color: #e2e8f0;
  background-image:
    linear-gradient(45deg, #f8fafc 25%, transparent 25%),
    linear-gradient(-45deg, #f8fafc 25%, transparent 25%),
    linear-gradient(45deg, transparent 75%, #f8fafc 75%),
    linear-gradient(-45deg, transparent 75%, #f8fafc 75%);
}
.aic-img-thumb {
  height: 150px;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 6px;
  cursor: zoom-in;
  overflow: hidden;
}
.aic-img-thumb img {
  max-width: 100%;
  max-height: 100%;
  object-fit: contain;
  display: block;
}
.aic-img-foot {
  padding: 7px 9px;
  border-top: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.aic-img-label {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* Inline BGM Audio Cards */
.aic-audio-list {
  width: 92%;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.aic-audio-card {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 11px;
  padding: 9px 11px;
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.aic-audio-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.aic-audio-title {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.aic-audio-scene {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--teal-soft);
  color: var(--teal);
  flex-shrink: 0;
}
.aic-audio-el {
  width: 100%;
  height: 34px;
  outline: none;
}

/* Friendly Sticker Bubble */
.aic-sticker-wrap {
  display: inline-flex;
  align-items: flex-end;
  gap: 8px;
  margin-top: 2px;
}
.aic-sticker-img {
  width: 88px;
  height: 88px;
  object-fit: contain;
  border-radius: 12px;
  cursor: zoom-in;
  display: block;
  filter: drop-shadow(0 3px 8px rgba(0, 0, 0, 0.22));
  transition: transform 0.16s ease;
}
.aic-sticker-img:hover {
  transform: scale(1.06);
}

/* HITL Approval Card */
.aic-approval {
  width: 94%;
  border-radius: 12px;
  border: 1.5px solid rgba(245, 158, 11, 0.65);
  background: linear-gradient(180deg, rgba(245, 158, 11, 0.12), var(--bg-card) 58px);
  padding: 12px 13px;
  display: flex;
  flex-direction: column;
  gap: 9px;
  box-shadow: 0 6px 20px rgba(245, 158, 11, 0.12);
}
.aic-approval.risk-high {
  border-color: rgba(239, 68, 68, 0.72);
  background: linear-gradient(180deg, rgba(239, 68, 68, 0.13), var(--bg-card) 58px);
  box-shadow: 0 6px 20px rgba(239, 68, 68, 0.14);
}
.aic-approval.resolved {
  opacity: 0.78;
  border-color: var(--border);
  background: var(--bg-card);
  box-shadow: none;
}
.aic-approval-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 13px;
  font-weight: 800;
  color: var(--amber);
}
.aic-approval.risk-high .aic-approval-head {
  color: var(--danger);
}
.aic-approval.resolved .aic-approval-head {
  color: var(--text-sec);
}
.aic-approval-list {
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.aic-approval-item {
  padding: 8px 10px;
  border-radius: 9px;
  background: var(--bg);
  border: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.aic-approval-item-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.aic-approval-title {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--text);
}
.aic-risk-badge {
  font-size: 10.5px;
  font-weight: 800;
  padding: 1px 7px;
  border-radius: 999px;
  flex-shrink: 0;
}
.aic-risk-low { background: var(--ok-soft); color: var(--ok); }
.aic-risk-medium { background: var(--amber-soft); color: var(--amber); }
.aic-risk-high { background: var(--danger-soft); color: var(--danger); }
.aic-approval-sum {
  font-size: 12px;
  color: var(--text-sec);
  line-height: 1.5;
  user-select: text;
}
.aic-approval-args summary {
  font-size: 11px;
  color: var(--text-muted);
  cursor: pointer;
}
.aic-approval-args pre {
  margin: 5px 0 0;
  padding: 6px 8px;
  border-radius: 6px;
  background: var(--bg-card);
  border: 1px solid var(--border);
  font-size: 11px;
  overflow-x: auto;
  color: var(--text-sec);
  user-select: text;
}
.aic-approval-btns {
  display: grid;
  grid-template-columns: 1.3fr 1fr;
  gap: 8px;
  padding-top: 2px;
}
.aic-approval-status {
  font-size: 12px;
  font-weight: 700;
  padding: 6px 10px;
  border-radius: 8px;
  text-align: center;
}
.aic-approval-status.approved {
  background: var(--ok-soft);
  color: var(--ok);
}
.aic-approval-status.rejected {
  background: var(--bg-hover);
  color: var(--text-sec);
}

/* Thinking Bubble */
.aic-thinking {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  padding: 10px 14px;
  border-radius: 13px;
  border-bottom-left-radius: 4px;
  background: var(--bg-card);
  border: 1px solid var(--border);
  color: var(--text-sec);
  font-size: 12.5px;
}
.aic-dots {
  display: inline-flex;
  gap: 4px;
}
.aic-dots span {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--accent);
  animation: aicBounce 1.2s infinite ease-in-out;
}
.aic-dots span:nth-child(2) { animation-delay: 0.16s; }
.aic-dots span:nth-child(3) { animation-delay: 0.32s; }
@keyframes aicBounce {
  0%, 80%, 100% { transform: scale(0.65); opacity: 0.45; }
  40% { transform: scale(1.1); opacity: 1; }
}

/* Composer */
.aic-composer {
  flex-shrink: 0;
  padding: 10px 12px 12px;
  border-top: 1px solid var(--border);
  background: var(--bg-elev);
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.aic-composer-box {
  display: flex;
  align-items: flex-end;
  gap: 8px;
  padding: 7px 8px 7px 11px;
  border-radius: 12px;
  border: 1px solid var(--border);
  background: var(--bg);
  transition: border-color 0.15s;
}
.aic-composer-box:focus-within {
  border-color: var(--accent);
}
#aic-input {
  flex: 1;
  border: none;
  outline: none;
  background: transparent;
  color: var(--text);
  font-family: inherit;
  font-size: 13px;
  line-height: 1.5;
  resize: none;
  min-height: 22px;
  max-height: 128px;
  padding: 2px 0;
  user-select: text;
}
#aic-input::placeholder {
  color: var(--text-muted);
}
.aic-composer-hint {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11px;
  color: var(--text-muted);
  padding: 0 2px;
}

/* Settings Panel */
.aic-settings-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  background: var(--bg);
  scrollbar-width: thin;
  scrollbar-color: var(--border) transparent;
}
.aic-settings-scroll::-webkit-scrollbar { width: 6px; }
.aic-settings-scroll::-webkit-scrollbar-thumb { background: var(--border); border-radius: 99px; }

.aic-card {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 13px;
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 11px;
}
.aic-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.aic-card-title {
  font-size: 14px;
  font-weight: 800;
  margin: 0;
  display: flex;
  align-items: center;
  gap: 6px;
}
.aic-card-desc {
  font-size: 12px;
  color: var(--text-sec);
  line-height: 1.55;
  margin: 0;
}
.aic-presets {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.aic-preset-pill {
  padding: 5px 10px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--bg);
  color: var(--text-sec);
  font-family: inherit;
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
  transition: 0.14s;
}
.aic-preset-pill:hover {
  border-color: var(--accent);
  color: var(--text);
}
.aic-preset-pill.active {
  background: var(--accent-soft);
  border-color: rgba(59, 130, 246, 0.55);
  color: var(--accent);
}
.aic-preset-note {
  font-size: 11.5px;
  color: var(--teal);
  background: var(--teal-soft);
  border: 1px solid rgba(20, 184, 166, 0.28);
  padding: 6px 9px;
  border-radius: 8px;
  line-height: 1.45;
}
.aic-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.aic-label-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}
.aic-label {
  font-size: 12px;
  font-weight: 700;
  color: var(--text-sec);
}
.aic-input,
.aic-select {
  width: 100%;
  background: var(--bg);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 9px;
  padding: 8px 10px;
  font-family: inherit;
  font-size: 12.8px;
  outline: none;
  transition: border-color 0.15s;
  user-select: text;
}
.aic-input:focus,
.aic-select:focus {
  border-color: var(--accent);
}
.aic-row {
  display: flex;
  align-items: center;
  gap: 7px;
}
.aic-grid-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}
.aic-key-badge {
  font-size: 11px;
  font-weight: 700;
  padding: 2px 7px;
  border-radius: 999px;
}
.aic-key-badge.saved {
  background: var(--ok-soft);
  color: var(--ok);
}
.aic-key-badge.empty {
  background: var(--bg-hover);
  color: var(--text-muted);
}
.aic-key-badge.cleared {
  background: var(--danger-soft);
  color: var(--danger);
}

/* Searchable Model Picker */
.aic-model-picker {
  margin-top: 6px;
  border-radius: 10px;
  border: 1px solid rgba(59, 130, 246, 0.45);
  background: var(--bg);
  overflow: hidden;
  display: none;
  flex-direction: column;
}
.aic-model-picker.open {
  display: flex;
}
.aic-model-picker-head {
  padding: 7px 8px;
  border-bottom: 1px solid var(--border);
  display: flex;
  align-items: center;
  gap: 6px;
  background: var(--bg-elev);
}
.aic-model-list {
  max-height: 210px;
  overflow-y: auto;
  padding: 5px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.aic-model-opt {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 9px;
  border-radius: 7px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--text);
  font-family: Consolas, "Cascadia Mono", monospace;
  font-size: 12px;
  text-align: left;
  cursor: pointer;
  width: 100%;
}
.aic-model-opt:hover {
  background: var(--bg-hover);
}
.aic-model-opt.selected {
  background: var(--accent-soft);
  border-color: rgba(59, 130, 246, 0.4);
  color: var(--accent);
  font-weight: 700;
}
.aic-rec-tag {
  font-family: "Microsoft YaHei UI", "Segoe UI", system-ui, sans-serif;
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--amber-soft);
  color: var(--amber);
  flex-shrink: 0;
}

/* Test Result Bar */
.aic-test-result {
  display: none;
  padding: 7px 10px;
  border-radius: 8px;
  font-size: 12px;
  line-height: 1.45;
  user-select: text;
}
.aic-test-result.show {
  display: block;
}
.aic-test-result.ok {
  background: var(--ok-soft);
  border: 1px solid rgba(34, 197, 94, 0.35);
  color: var(--ok);
}
.aic-test-result.err {
  background: var(--danger-soft);
  border: 1px solid rgba(239, 68, 68, 0.35);
  color: var(--danger);
}

/* Disabled Section Wrapper */
.aic-dimmed {
  opacity: 0.56;
  transition: opacity 0.16s;
}

/* Save Bar */
.aic-save-bar {
  background: linear-gradient(135deg, var(--accent-soft), var(--bg-card));
  border: 1px solid rgba(59, 130, 246, 0.4);
  border-radius: 13px;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.aic-save-note {
  font-size: 11.5px;
  color: var(--text-sec);
  line-height: 1.5;
}

/* MCP Box */
.aic-mcp-pre {
  margin: 0;
  padding: 10px 11px;
  border-radius: 9px;
  border: 1px solid var(--border);
  background: var(--bg);
  color: var(--text);
  font-family: Consolas, "Cascadia Mono", monospace;
  font-size: 11.5px;
  line-height: 1.5;
  max-height: 190px;
  overflow: auto;
  white-space: pre;
  user-select: text;
}
.aic-mcp-tools-fold {
  border-radius: 9px;
  border: 1px solid var(--border);
  background: var(--bg);
  padding: 8px 10px;
}
.aic-mcp-tools-fold summary {
  cursor: pointer;
  font-size: 12.2px;
  font-weight: 700;
  color: var(--text-sec);
  list-style: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.aic-mcp-tools-fold summary::-webkit-details-marker { display: none; }
.aic-mcp-tools-fold[open] summary {
  color: var(--text);
  margin-bottom: 8px;
}
.aic-mcp-cat {
  font-size: 11px;
  font-weight: 800;
  color: var(--accent);
  margin: 8px 0 4px;
  padding-bottom: 3px;
  border-bottom: 1px dashed var(--border);
}
.aic-mcp-tool-item {
  padding: 5px 7px;
  border-radius: 7px;
  background: var(--bg-card);
  border: 1px solid var(--border);
  margin-bottom: 5px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.aic-mcp-tool-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.aic-mcp-tool-title {
  font-size: 12px;
  font-weight: 700;
  color: var(--text);
}
.aic-mcp-tool-desc {
  font-size: 11.2px;
  color: var(--text-sec);
  line-height: 1.4;
}

/* Lightbox */
#aic-lightbox {
  position: fixed;
  inset: 0;
  z-index: 1250;
  background: rgba(6, 10, 20, 0.82);
  backdrop-filter: blur(5px);
  display: none;
  align-items: center;
  justify-content: center;
  padding: 20px;
}
#aic-lightbox.open {
  display: flex;
}
.aic-lb-box {
  width: min(860px, 94vw);
  max-height: 90vh;
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 15px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  box-shadow: 0 24px 64px rgba(0, 0, 0, 0.55);
}
.aic-lb-head {
  padding: 10px 14px;
  border-bottom: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.aic-lb-stage {
  flex: 1;
  min-height: 260px;
  max-height: 68vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
  overflow: auto;
}
.aic-lb-stage.bg-dark { background: #0f172a; }
.aic-lb-stage.bg-light { background: #f8fafc; }
.aic-lb-stage img {
  max-width: 100%;
  max-height: 62vh;
  object-fit: contain;
  display: block;
}
.aic-lb-foot {
  padding: 9px 14px;
  border-top: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--text-sec);
}
.aic-lb-path {
  font-family: Consolas, "Cascadia Mono", monospace;
  font-size: 11.5px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 520px;
  user-select: text;
}
`;
    document.head.appendChild(style);
  }

  // ==================== DOM 构建 ====================
  function buildDom() {
    if (document.getElementById("aic-drawer")) return;

    // 1. 悬浮入口胶囊
    const fab = document.createElement("button");
    fab.id = "aic-fab";
    fab.type = "button";
    fab.title = "打开 AI 副驾驶";
    fab.innerHTML =
      '<span class="aic-fab-dot" id="aic-fab-dot"></span>' +
      '<span>✨ AI 副驾驶</span>';
    fab.addEventListener("click", open);
    document.body.appendChild(fab);

    // 2. 右侧抽屉
    const drawer = document.createElement("aside");
    drawer.id = "aic-drawer";
    if (state.wide) drawer.classList.add("wide");
    drawer.innerHTML = `
      <div class="aic-header">
        <div class="aic-title-wrap">
          <span class="aic-title-icon">✨</span>
          <span class="aic-title-text">AI 副驾驶</span>
          <span class="aic-title-badge">Copilot</span>
        </div>
        <div class="aic-head-actions">
          <button type="button" class="aic-icon-btn ${state.wide ? "active" : ""}" id="aic-btn-wide" title="宽屏切换 (680px)">↔</button>
          <button type="button" class="aic-icon-btn" id="aic-btn-reset" title="清空当前对话">🗑️</button>
          <button type="button" class="aic-icon-btn" id="aic-btn-close" title="关闭 (Esc)">×</button>
        </div>
      </div>

      <div class="aic-tabs">
        <button type="button" class="aic-tab-btn active" data-tab="chat">💬 对话操作台</button>
        <button type="button" class="aic-tab-btn" data-tab="settings">
          <span>⚙️ API 与 MCP 配置</span>
          <span class="aic-tab-dot" id="aic-settings-dot"></span>
        </button>
      </div>

      <!-- Tab 1: Chat -->
      <div class="aic-panel active" id="aic-panel-chat">
        <div class="aic-status-bar">
          <div class="aic-status-pills">
            <button type="button" class="aic-pill" id="aic-pill-llm" title="点击配置对话大模型">🧠 未配置 LLM</button>
            <button type="button" class="aic-pill" id="aic-pill-img" title="点击配置独立生图模型">🎨 生图未启用</button>
            <button type="button" class="aic-pill" id="aic-pill-perm" title="切换本次对话的写入确认策略（仅当前会话有效，清空对话或重启自动恢复安全确认）">🛡️ 每次确认</button>
          </div>
          <button type="button" class="aic-mini-btn" id="aic-quick-cfg">⚙️ 配置</button>
        </div>

        <div class="aic-guide-card hidden" id="aic-guide-card">
          <div class="aic-guide-text">
            <b>尚未配置 AI 大模型接口</b>
            <small>支持 DeepSeek / OpenAI / Gemini / 硅基流动 / 本地 Ollama 等，1 分钟配好即可自然语言控全站。</small>
          </div>
          <div class="aic-row" style="flex-shrink:0">
            <button type="button" class="btn btn-sm btn-primary" id="aic-guide-go">去配置 →</button>
            <button type="button" class="aic-mini-btn" id="aic-guide-hide" title="本次暂不显示">忽略</button>
          </div>
        </div>

        <div class="aic-chat-scroll" id="aic-chat-scroll"></div>

        <div class="aic-composer" id="aic-composer">
          <div class="aic-att-bar" id="aic-att-bar"></div>
          <div class="aic-composer-box">
            <input type="file" id="aic-file-input" accept=".png,.jpg,.jpeg,.webp,.gif,.bmp,.swf,.bundle,.seerskin,.zip,.mp4,.mp3,.wav,.ogg,.flac" multiple style="display:none" />
            <button type="button" class="aic-attach-btn" id="aic-btn-attach" title="上传文件：支持图片、.swf、.bundle、.seerskin、.mp4 等（也支持 Ctrl+V 粘贴或直接拖入）">📎</button>
            <textarea id="aic-input" rows="1" placeholder="输入指令，或点 📎 / 拖入图片、.swf、.bundle、.seerskin、.mp4 让 AI 处理..."></textarea>
            <button type="button" class="btn btn-sm btn-primary" id="aic-btn-send">发送</button>
          </div>
          <div class="aic-composer-hint">
            <span>Enter 发送 · Shift+Enter 换行 · 支持拖入任意素材文件</span>
            <span>涉及游戏写入前均会弹窗二次确认</span>
          </div>
        </div>
      </div>

      <!-- Tab 2: Settings & MCP -->
      <div class="aic-panel" id="aic-panel-settings">
        <div class="aic-settings-scroll" id="aic-settings-scroll">

          <!-- Card 1: LLM -->
          <div class="aic-card" id="aic-card-llm">
            <div class="aic-card-head">
              <h4 class="aic-card-title">🧠 文本 / 工具调用模型（LLM）</h4>
              <span class="aic-key-badge empty" id="aic-llm-key-badge">未配置</span>
            </div>
            <p class="aic-card-desc">负责理解你的指令、查询本地图鉴与编排换肤工具调用。点选厂商预设会自动填充地址与推荐模型（不覆盖已填 Key）。</p>

            <div class="aic-presets" id="aic-llm-presets"></div>
            <div class="aic-preset-note" id="aic-llm-preset-note" style="display:none"></div>

            <div class="aic-field">
              <label class="aic-label" for="aic-llm-url">Base URL（OpenAI 兼容接口地址）</label>
              <input class="aic-input" id="aic-llm-url" placeholder="https://api.deepseek.com/v1" autocomplete="off" />
            </div>

            <div class="aic-field">
              <div class="aic-label-row">
                <label class="aic-label" for="aic-llm-key">API Key（留空保持当前已保存密钥不变）</label>
                <button type="button" class="aic-mini-btn" id="aic-llm-clear-key">清除密钥</button>
              </div>
              <div class="aic-row">
                <input class="aic-input" id="aic-llm-key" type="password" placeholder="粘贴新的 sk-... 密钥（已保存时留空即可）" autocomplete="new-password" style="flex:1" />
                <button type="button" class="aic-icon-btn" id="aic-llm-eye" title="显示/隐藏密钥">👁️</button>
              </div>
            </div>

            <div class="aic-field">
              <label class="aic-label" for="aic-llm-model">Model（可手动输入任意模型名，或点击右侧拉取列表）</label>
              <div class="aic-row">
                <input class="aic-input" id="aic-llm-model" placeholder="deepseek-chat" autocomplete="off" style="flex:1" />
                <button type="button" class="btn btn-sm btn-teal" id="aic-llm-fetch-models">🔍 获取模型列表</button>
              </div>
              <div class="aic-model-picker" id="aic-llm-model-picker">
                <div class="aic-model-picker-head">
                  <input class="aic-input" id="aic-llm-model-search" placeholder="搜索过滤模型名..." style="padding:5px 8px;font-size:12px;flex:1" />
                  <span style="font-size:11px;color:var(--text-muted);flex-shrink:0" id="aic-llm-model-count">0 个</span>
                  <button type="button" class="aic-mini-btn" id="aic-llm-model-close">收起</button>
                </div>
                <div class="aic-model-list" id="aic-llm-model-list"></div>
              </div>
            </div>

            <div class="aic-field">
              <label class="aic-label" for="aic-llm-proxy">网络代理模式</label>
              <select class="aic-select" id="aic-llm-proxy">
                <option value="auto">自动跟随系统代理（本地地址自动直连）</option>
                <option value="system">始终使用系统代理</option>
                <option value="direct">强制直连（不走代理）</option>
              </select>
            </div>

            <div class="aic-grid-2">
              <div class="aic-field">
                <label class="aic-label" for="aic-llm-temp">Temperature（温度 0~2）</label>
                <input class="aic-input" id="aic-llm-temp" type="number" step="0.1" min="0" max="2" value="0.3" />
              </div>
              <div class="aic-field">
                <label class="aic-label" for="aic-llm-maxtok">Max Tokens（回复上限）</label>
                <input class="aic-input" id="aic-llm-maxtok" type="number" step="256" min="256" max="32768" value="2048" />
              </div>
            </div>

            <div class="aic-row" style="justify-content:space-between;flex-wrap:wrap">
              <button type="button" class="btn btn-sm" id="aic-llm-test">⚡ 测试 LLM 连通</button>
              <span style="font-size:11px;color:var(--text-muted)">测试前无需保存，直接验证当前表单参数</span>
            </div>
            <div class="aic-test-result" id="aic-llm-test-res"></div>
          </div>

          <!-- Card 2: Image Gen -->
          <div class="aic-card" id="aic-card-image">
            <div class="aic-card-head">
              <h4 class="aic-card-title">🎨 独立生图 / 改图模型（Image Gen）</h4>
              <span class="aic-key-badge empty" id="aic-img-key-badge">未配置</span>
            </div>

            <div class="aic-row" style="justify-content:space-between;flex-wrap:wrap;gap:8px">
              <label style="display:inline-flex;align-items:center;gap:7px;font-size:12.8px;font-weight:700;cursor:pointer">
                <input type="checkbox" id="aic-img-enabled" />
                <span>启用独立 AI 生图 / 改图能力</span>
              </label>
              <button type="button" class="aic-mini-btn" id="aic-img-reuse-llm">📋 复用上方 LLM 的 Base URL 和 Key</button>
            </div>

            <div id="aic-img-body" style="display:flex;flex-direction:column;gap:11px">
              <div class="aic-presets" id="aic-img-presets"></div>
              <div class="aic-preset-note" id="aic-img-preset-note" style="display:none"></div>

              <div class="aic-field">
                <label class="aic-label" for="aic-img-protocol">生图协议模式</label>
                <select class="aic-select" id="aic-img-protocol">
                  <option value="auto">自动识别 (推荐)</option>
                  <option value="gemini_native">Gemini 原生 generateContent</option>
                  <option value="openai_images">OpenAI Images (/images/generations)</option>
                  <option value="openai_chat_image">多模态 Chat 生图</option>
                </select>
              </div>

              <div class="aic-field">
                <label class="aic-label" for="aic-img-url">独立 Base URL</label>
                <input class="aic-input" id="aic-img-url" placeholder="https://generativelanguage.googleapis.com/v1beta" autocomplete="off" />
              </div>

              <div class="aic-field">
                <div class="aic-label-row">
                  <label class="aic-label" for="aic-img-key">独立 API Key（可与 LLM 用完全不同服务商）</label>
                  <button type="button" class="aic-mini-btn" id="aic-img-clear-key">清除密钥</button>
                </div>
                <div class="aic-row">
                  <input class="aic-input" id="aic-img-key" type="password" placeholder="粘贴生图接口密钥（已保存时留空即可）" autocomplete="new-password" style="flex:1" />
                  <button type="button" class="aic-icon-btn" id="aic-img-eye" title="显示/隐藏密钥">👁️</button>
                </div>
              </div>

              <div class="aic-field">
                <label class="aic-label" for="aic-img-model">生图 Model（支持手动填写或点击拉取列表）</label>
                <div class="aic-row">
                  <input class="aic-input" id="aic-img-model" placeholder="gemini-2.5-flash-image" autocomplete="off" style="flex:1" />
                  <button type="button" class="btn btn-sm btn-teal" id="aic-img-fetch-models">🔍 获取模型列表</button>
                </div>
                <div class="aic-model-picker" id="aic-img-model-picker">
                  <div class="aic-model-picker-head">
                    <input class="aic-input" id="aic-img-model-search" placeholder="搜索过滤生图模型..." style="padding:5px 8px;font-size:12px;flex:1" />
                    <span style="font-size:11px;color:var(--text-muted);flex-shrink:0" id="aic-img-model-count">0 个</span>
                    <button type="button" class="aic-mini-btn" id="aic-img-model-close">收起</button>
                  </div>
                  <div class="aic-model-list" id="aic-img-model-list"></div>
                </div>
              </div>

              <div class="aic-grid-2">
                <div class="aic-field">
                  <label class="aic-label" for="aic-img-size">默认生成尺寸</label>
                  <select class="aic-select" id="aic-img-size">
                    <option value="1024x1024">1024x1024（方图）</option>
                    <option value="1536x1024">1536x1024（横版）</option>
                    <option value="1024x1536">1024x1536（竖版）</option>
                    <option value="512x512">512x512（轻量头像）</option>
                  </select>
                </div>
                <div class="aic-field">
                  <label class="aic-label" for="aic-img-proxy">独立代理模式</label>
                  <select class="aic-select" id="aic-img-proxy">
                    <option value="auto">自动跟随系统代理</option>
                    <option value="system">始终使用系统代理</option>
                    <option value="direct">强制直连（不走代理）</option>
                  </select>
                </div>
              </div>

              <div class="aic-row" style="justify-content:space-between;flex-wrap:wrap">
                <button type="button" class="btn btn-sm" id="aic-img-test">🎨 测试生图配置</button>
                <span style="font-size:11px;color:var(--text-muted)">将校验生图接口可用性与鉴权状态</span>
              </div>
              <div class="aic-test-result" id="aic-img-test-res"></div>
            </div>
          </div>

          <!-- Card 2.5: Friendly Stickers -->
          <div class="aic-card" id="aic-card-stickers">
            <div class="aic-card-head">
              <h4 class="aic-card-title">😸 副驾驶互动表情包（友善白名单 + 自定义目录）</h4>
              <label class="aic-switch-label" style="font-size:12px">
                <input type="checkbox" id="aic-stk-enabled" checked />
                <span>启用</span>
              </label>
            </div>
            <p class="aic-card-desc">默认内置 <b>28 张</b>已人工审定剔除阴阳怪气梗的赛尔号官方友善表情（100% 离线零流量）；也可指向本地自定义表情包文件夹（如 GIF / PNG 动图库，自动识别标签）。</p>
            <div class="aic-field">
              <label class="aic-label">表情来源模式</label>
              <select class="aic-select" id="aic-stk-source">
                <option value="auto">智能优先（有自定义文件夹用自定义，否则用赛尔官方友善表情）</option>
                <option value="official">仅使用 28 张赛尔号官方友善表情（100% 离线）</option>
                <option value="custom">仅使用下方自定义本地表情包目录</option>
              </select>
            </div>
            <div class="aic-field">
              <label class="aic-label">
                <span>自定义本地表情包文件夹（可选）</span>
                <span id="aic-stk-count-badge" style="font-size:11px;color:var(--teal);font-weight:700"></span>
              </label>
              <div class="aic-input-row">
                <input class="aic-input" id="aic-stk-dir" placeholder="留空则默认使用赛尔号官方友善表情，也可点右侧选择本地 GIF/PNG 文件夹" />
                <button type="button" class="btn btn-sm" id="aic-stk-browse">📂 选择文件夹</button>
              </div>
            </div>
          </div>

          <!-- Save Bar -->
          <div class="aic-save-bar">
            <button type="button" class="btn btn-primary" id="aic-btn-save" style="width:100%;justify-content:center">💾 保存全部 AI 配置</button>
            <div class="aic-save-note">🔒 安全说明：所有 API 密钥仅保存在本机 <code>userdata/studio_config.json</code>，永不上传，也绝不会打包进 <code>.seerskin</code> 主题分享包。</div>
          </div>

          <!-- Card 3: External MCP Server -->
          <div class="aic-card" id="aic-card-mcp">
            <div class="aic-card-head">
              <h4 class="aic-card-title">🔌 对外 MCP Server（外部 AI 客户端接入）</h4>
              <button type="button" class="aic-mini-btn" id="aic-mcp-refresh">🔄 刷新</button>
            </div>
            <p class="aic-card-desc"><code>SeerSkin Studio</code> 内置标准 JSON-RPC 2.0 <code>stdio</code> MCP Server，可将下方配置直接粘入 Antigravity / Claude Desktop / Cursor / dsh 等任意 MCP 客户端，让外部大模型直接操控本地换肤引擎。</p>

            <pre class="aic-mcp-pre" id="aic-mcp-json">正在加载 MCP Server 配置...</pre>
            <div id="aic-mcp-cli-hint" style="font-size:11.5px;color:var(--text-sec);display:none;user-select:text"></div>

            <div class="aic-row" style="justify-content:space-between;flex-wrap:wrap">
              <button type="button" class="btn btn-sm btn-teal" id="aic-mcp-copy">📋 一键复制 MCP JSON 配置</button>
              <span style="font-size:11px;color:var(--text-muted)" id="aic-mcp-mode-tag">stdio · JSON-RPC 2.0</span>
            </div>

            <details class="aic-mcp-tools-fold" id="aic-mcp-tools-fold">
              <summary>
                <span id="aic-mcp-tools-summary">🧰 查看全部已暴露 MCP 工具</span>
                <span style="font-size:11px;color:var(--text-muted)">点击展开 ▾</span>
              </summary>
              <div id="aic-mcp-tools-list"></div>
            </details>
          </div>

        </div>
      </div>
    `;
    document.body.appendChild(drawer);

    // 3. 图片预览灯箱
    const lb = document.createElement("div");
    lb.id = "aic-lightbox";
    lb.innerHTML = `
      <div class="aic-lb-box">
        <div class="aic-lb-head">
          <span style="font-weight:700;font-size:13.5px" id="aic-lb-title">图片预览</span>
          <div class="aic-row">
            <button type="button" class="aic-mini-btn" data-lbbg="checker">棋盘底</button>
            <button type="button" class="aic-mini-btn" data-lbbg="dark">深色底</button>
            <button type="button" class="aic-mini-btn" data-lbbg="light">浅色底</button>
            <button type="button" class="aic-icon-btn" id="aic-lb-close" title="关闭">×</button>
          </div>
        </div>
        <div class="aic-lb-stage aic-checker" id="aic-lb-stage">
          <img id="aic-lb-img" alt="预览图" />
        </div>
        <div class="aic-lb-foot">
          <span class="aic-lb-path" id="aic-lb-path"></span>
          <button type="button" class="btn btn-sm btn-teal" id="aic-lb-copy-path">📋 复制本地路径</button>
        </div>
      </div>
    `;
    document.body.appendChild(lb);

    bindEvents();
    renderChat();
  }

  // ==================== 事件绑定 ====================
  function bindEvents() {
    document.getElementById("aic-btn-close").addEventListener("click", close);
    document.getElementById("aic-btn-wide").addEventListener("click", toggleWide);
    document.getElementById("aic-btn-reset").addEventListener("click", resetChat);

    document.querySelectorAll(".aic-tab-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        switchTab(btn.dataset.tab);
      });
    });

    document.getElementById("aic-pill-llm").addEventListener("click", function () {
      openSettings("llm");
    });
    document.getElementById("aic-pill-img").addEventListener("click", function () {
      openSettings("image");
    });
    document.getElementById("aic-pill-perm").addEventListener("click", function () {
      state.autoApprove = !state.autoApprove;
      updatePermPillUI();
      showToast(
        state.autoApprove
          ? "⚡ 已开启本次会话自动通过写入（仍受游戏运行拦截与原包备份保护）"
          : "🛡️ 已恢复每次写入前弹窗二次确认"
      );
    });
    document.getElementById("aic-quick-cfg").addEventListener("click", function () {
      openSettings();
    });
    document.getElementById("aic-guide-go").addEventListener("click", function () {
      openSettings("llm");
    });
    document.getElementById("aic-guide-hide").addEventListener("click", function () {
      state.guideDismissed = true;
      updateStatusUI();
    });

    // Composer & Image Attachments (click / paste / drag-drop)
    const input = document.getElementById("aic-input");
    const sendBtn = document.getElementById("aic-btn-send");
    const attachBtn = document.getElementById("aic-btn-attach");
    const fileInput = document.getElementById("aic-file-input");
    const composerEl = document.getElementById("aic-composer");
    const chatPanelEl = document.getElementById("aic-panel-chat");

    attachBtn.addEventListener("click", async function () {
      if (state.sending || state.uploadingAtts) return;
      if (state.pendingAttachments.length >= 4) {
        showToast("单次最多附带 4 个文件", true);
        return;
      }
      if (window.StudioUpload && typeof window.StudioUpload.pickFile === "function") {
        try {
          const picked = await window.StudioUpload.pickFile({
            title: "添加文件给 AI 副驾驶处理",
            desc: "支持拖入、浏览选择或粘贴路径：图片 (.png/.jpg/.webp)、Flash 皮肤 (.swf)、模型包 (.bundle)、主题包 (.seerskin)、大招视频 (.mp4) 或音频",
            accept: ".png,.jpg,.jpeg,.webp,.gif,.bmp,.swf,.bundle,.seerskin,.zip,.mp4,.mp3,.wav,.ogg,.flac",
            filters: [
              "SeerSkin 素材 (*.png;*.jpg;*.jpeg;*.webp;*.swf;*.bundle;*.seerskin;*.mp4;*.mp3;*.wav)",
              "所有文件 (*.*)",
            ],
          });
          if (picked && picked.path) {
            state.pendingAttachments.push({
              path: picked.path,
              filename: picked.orig_name || picked.path.split(/[\\/]/).pop(),
              orig_name: picked.orig_name || picked.path.split(/[\\/]/).pop(),
              url: picked.preview_url || "",
              is_image: !!picked.is_image,
              width: picked.width || 0,
              height: picked.height || 0,
              size_bytes: picked.size || 0,
            });
            renderAttachmentBar();
            showToast("✅ 已添加文件，可直接发送给 AI");
          }
          return;
        } catch (e) {
          showToast("选择文件失败：" + e.message, true);
          return;
        }
      }
      fileInput.value = "";
      fileInput.click();
    });
    fileInput.addEventListener("change", function () {
      if (fileInput.files && fileInput.files.length) {
        uploadDroppedFiles(Array.from(fileInput.files));
      }
    });
    input.addEventListener("paste", function (e) {
      const items = (e.clipboardData && e.clipboardData.items) ? Array.from(e.clipboardData.items) : [];
      const files = items
        .filter(function (it) { return it.kind === "file"; })
        .map(function (it) { return it.getAsFile(); })
        .filter(Boolean);
      if (files.length) {
        e.preventDefault();
        uploadDroppedFiles(files);
      }
    });
    if (chatPanelEl && composerEl) {
      ["dragenter", "dragover"].forEach(function (evName) {
        chatPanelEl.addEventListener(evName, function (e) {
          if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files")) {
            e.preventDefault();
            composerEl.classList.add("dragover");
          }
        });
      });
      ["dragleave", "drop"].forEach(function (evName) {
        chatPanelEl.addEventListener(evName, function (e) {
          if (evName === "drop") {
            e.preventDefault();
            composerEl.classList.remove("dragover");
            const files = (e.dataTransfer && e.dataTransfer.files) ? Array.from(e.dataTransfer.files) : [];
            if (files.length) uploadDroppedFiles(files);
          } else if (e.target === chatPanelEl) {
            composerEl.classList.remove("dragover");
          }
        });
      });
    }

    input.addEventListener("input", autoGrowInput);
    input.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        handleSendFromInput();
      }
    });
    sendBtn.addEventListener("click", handleSendFromInput);

    // Settings: Key eye & clear
    bindKeyToggle("aic-llm-key", "aic-llm-eye");
    bindKeyToggle("aic-img-key", "aic-img-eye");

    document.getElementById("aic-llm-clear-key").addEventListener("click", function () {
      state.formState.llmClearKey = true;
      const el = document.getElementById("aic-llm-key");
      el.value = "";
      updateKeyBadges();
      showToast("已标记清除 LLM 密钥，点击「保存全部 AI 配置」生效");
    });
    document.getElementById("aic-img-clear-key").addEventListener("click", function () {
      state.formState.imageClearKey = true;
      const el = document.getElementById("aic-img-key");
      el.value = "";
      updateKeyBadges();
      showToast("已标记清除生图密钥，点击「保存全部 AI 配置」生效");
    });
    document.getElementById("aic-llm-key").addEventListener("input", function () {
      if (this.value.trim()) state.formState.llmClearKey = false;
      updateKeyBadges();
    });
    document.getElementById("aic-img-key").addEventListener("input", function () {
      if (this.value.trim()) state.formState.imageClearKey = false;
      updateKeyBadges();
    });

    // Model fetch & search
    document.getElementById("aic-llm-fetch-models").addEventListener("click", function () {
      fetchModels("llm");
    });
    document.getElementById("aic-img-fetch-models").addEventListener("click", function () {
      fetchModels("image");
    });
    document.getElementById("aic-llm-model-search").addEventListener("input", function () {
      state.formState.llmModelsQuery = this.value;
      renderModelPicker("llm");
    });
    document.getElementById("aic-img-model-search").addEventListener("input", function () {
      state.formState.imageModelsQuery = this.value;
      renderModelPicker("image");
    });
    document.getElementById("aic-llm-model-close").addEventListener("click", function () {
      state.formState.llmModelsOpen = false;
      renderModelPicker("llm");
    });
    document.getElementById("aic-img-model-close").addEventListener("click", function () {
      state.formState.imageModelsOpen = false;
      renderModelPicker("image");
    });
    document.getElementById("aic-llm-model").addEventListener("input", function () {
      if (state.formState.llmModelsOpen) renderModelPicker("llm");
    });
    document.getElementById("aic-img-model").addEventListener("input", function () {
      if (state.formState.imageModelsOpen) renderModelPicker("image");
    });

    // Image enable toggle & reuse LLM
    document.getElementById("aic-img-enabled").addEventListener("change", syncImageEnabledDim);
    document.getElementById("aic-img-reuse-llm").addEventListener("click", reuseLlmForImage);

    // Test & Save
    document.getElementById("aic-llm-test").addEventListener("click", function () {
      testConnection("llm");
    });
    document.getElementById("aic-img-test").addEventListener("click", function () {
      testConnection("image");
    });
    document.getElementById("aic-btn-save").addEventListener("click", saveConfig);
    const stkBrowseBtn = document.getElementById("aic-stk-browse");
    if (stkBrowseBtn) {
      stkBrowseBtn.addEventListener("click", async function () {
        try {
          const r = await callApi("ai_pick_sticker_dir", {});
          if (r && !r.cancelled && r.custom_dir) {
            document.getElementById("aic-stk-dir").value = r.custom_dir;
            const b = document.getElementById("aic-stk-count-badge");
            if (b) b.textContent = "已扫描到 " + (r.count || 0) + " 张表情";
            showToast("✅ 已选择目录（发现 " + (r.count || 0) + " 张表情），记得点下方「保存全部 AI 配置」");
          }
        } catch (e) {
          showToast("选择文件夹失败：" + e.message, true);
        }
      });
    }

    // MCP actions
    document.getElementById("aic-mcp-refresh").addEventListener("click", function () {
      loadMcpInfo(true);
    });
    document.getElementById("aic-mcp-copy").addEventListener("click", async function () {
      const txt = (state.mcpInfo && state.mcpInfo.mcp_json_text) || document.getElementById("aic-mcp-json").textContent;
      if (!txt || txt.indexOf("正在加载") === 0) return;
      const ok = await copyText(txt);
      showToast(ok ? "✅ 已复制 MCP JSON 配置，可直接粘入客户端！" : "复制失败，请手动选中复制", !ok);
    });

    // Lightbox events
    const lb = document.getElementById("aic-lightbox");
    lb.addEventListener("click", function (e) {
      if (e.target === lb) closeLightbox();
    });
    document.getElementById("aic-lb-close").addEventListener("click", closeLightbox);
    document.getElementById("aic-lb-copy-path").addEventListener("click", async function () {
      if (!state.lightbox.path) {
        showToast("当前图片未提供本地路径", true);
        return;
      }
      const ok = await copyText(state.lightbox.path);
      showToast(ok ? "✅ 已复制图片本地路径" : "复制失败", !ok);
    });
    lb.querySelectorAll("[data-lbbg]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        setLightboxBg(btn.dataset.lbbg);
      });
    });

    // Global Esc key
    document.addEventListener("keydown", function (e) {
      if (e.key !== "Escape") return;
      if (state.lightbox.open) {
        e.stopPropagation();
        closeLightbox();
      } else if (state.open) {
        close();
      }
    });
  }

  function bindKeyToggle(inputId, btnId) {
    const input = document.getElementById(inputId);
    const btn = document.getElementById(btnId);
    btn.addEventListener("click", function () {
      const isPwd = input.type === "password";
      input.type = isPwd ? "text" : "password";
      btn.textContent = isPwd ? "🙈" : "👁️";
    });
  }

  function autoGrowInput() {
    const el = document.getElementById("aic-input");
    if (!el) return;
    el.style.height = "auto";
    el.style.height = Math.min(128, Math.max(22, el.scrollHeight)) + "px";
  }

  // ==================== 抽屉控制 ====================
  function open() {
    buildDom();
    state.open = true;
    document.getElementById("aic-drawer").classList.add("open");
    document.getElementById("aic-fab").classList.add("hidden");
    if (!state.configLoaded) {
      loadConfig(false);
    } else {
      updateStatusUI();
    }
    if (state.tab === "chat") {
      setTimeout(function () {
        const el = document.getElementById("aic-input");
        if (el) el.focus();
      }, 200);
    } else if (!state.mcpLoaded) {
      loadMcpInfo(false);
    }
  }

  function close() {
    state.open = false;
    const drawer = document.getElementById("aic-drawer");
    const fab = document.getElementById("aic-fab");
    if (drawer) drawer.classList.remove("open");
    if (fab) fab.classList.remove("hidden");
  }

  function toggle() {
    if (state.open) close();
    else open();
  }

  function toggleWide() {
    state.wide = !state.wide;
    const drawer = document.getElementById("aic-drawer");
    const btn = document.getElementById("aic-btn-wide");
    if (drawer) drawer.classList.toggle("wide", state.wide);
    if (btn) btn.classList.toggle("active", state.wide);
    try {
      localStorage.setItem(LS_WIDE_KEY, state.wide ? "1" : "0");
    } catch (_) {}
  }

  function switchTab(tabName) {
    state.tab = tabName === "settings" ? "settings" : "chat";
    document.querySelectorAll(".aic-tab-btn").forEach(function (b) {
      b.classList.toggle("active", b.dataset.tab === state.tab);
    });
    document.getElementById("aic-panel-chat").classList.toggle("active", state.tab === "chat");
    document.getElementById("aic-panel-settings").classList.toggle("active", state.tab === "settings");
    if (state.tab === "settings") {
      if (!state.configLoaded) loadConfig(false);
      if (!state.mcpLoaded) loadMcpInfo(false);
    }
  }

  function openSettings(section) {
    if (!state.open) open();
    switchTab("settings");
    if (section === "image" || section === "llm" || section === "mcp") {
      setTimeout(function () {
        const target = document.getElementById("aic-card-" + section);
        if (target && typeof target.scrollIntoView === "function") {
          target.scrollIntoView({ behavior: "smooth", block: "start" });
        }
      }, 120);
    }
  }

  // ==================== 配置读写 & UI 同步 ====================
  function isLlmReady() {
    const llm = state.config.llm || {};
    const url = String(llm.base_url || "").trim();
    const model = String(llm.model || "").trim();
    if (!url || !model) return false;
    return !!(llm.has_key || isLocalUrl(url));
  }

  function isImageReady() {
    const img = state.config.image || {};
    if (!img.enabled) return false;
    const url = String(img.base_url || "").trim();
    const model = String(img.model || "").trim();
    if (!url || !model) return false;
    return !!(img.has_key || isLocalUrl(url));
  }

  function updatePermPillUI() {
    const pill = document.getElementById("aic-pill-perm");
    if (!pill) return;
    if (state.autoApprove) {
      pill.textContent = "⚡ 本会话自动通过";
      pill.classList.add("warn");
    } else {
      pill.textContent = "🛡️ 每次确认";
      pill.classList.remove("warn");
    }
  }

  function updateStatusUI() {
    updatePermPillUI();
    const llm = state.config.llm || {};
    const img = state.config.image || {};
    const llmReady = isLlmReady();
    const imgReady = isImageReady();

    const fabDot = document.getElementById("aic-fab-dot");
    if (fabDot) fabDot.classList.toggle("ready", llmReady);

    const setDot = document.getElementById("aic-settings-dot");
    if (setDot) setDot.classList.toggle("show", !llmReady);

    const pillLlm = document.getElementById("aic-pill-llm");
    if (pillLlm) {
      if (llmReady) {
        pillLlm.className = "aic-pill ok";
        pillLlm.textContent = "🧠 " + (llm.model || "已就绪");
      } else {
        pillLlm.className = "aic-pill warn";
        pillLlm.textContent = "🧠 未配置 LLM";
      }
    }

    const pillImg = document.getElementById("aic-pill-img");
    if (pillImg) {
      if (imgReady) {
        pillImg.className = "aic-pill teal";
        pillImg.textContent = "🎨 " + (img.model || "生图已就绪");
      } else if (img.enabled) {
        pillImg.className = "aic-pill warn";
        pillImg.textContent = "🎨 生图待完善";
      } else {
        pillImg.className = "aic-pill";
        pillImg.textContent = "🎨 生图未启用";
      }
    }

    const guide = document.getElementById("aic-guide-card");
    if (guide) {
      guide.classList.toggle("hidden", llmReady || state.guideDismissed);
    }
  }

  function updateKeyBadges() {
    const llm = state.config.llm || {};
    const img = state.config.image || {};
    const llmBadge = document.getElementById("aic-llm-key-badge");
    const imgBadge = document.getElementById("aic-img-key-badge");
    const llmInput = document.getElementById("aic-llm-key");
    const imgInput = document.getElementById("aic-img-key");

    if (llmBadge) {
      if (state.formState.llmClearKey) {
        llmBadge.className = "aic-key-badge cleared";
        llmBadge.textContent = "保存后清除";
      } else if (llmInput && llmInput.value.trim()) {
        llmBadge.className = "aic-key-badge saved";
        llmBadge.textContent = "待保存新密钥";
      } else if (llm.has_key) {
        llmBadge.className = "aic-key-badge saved";
        llmBadge.textContent = "已保存 " + (llm.api_key || "****");
      } else if (isLocalUrl(document.getElementById("aic-llm-url")?.value || llm.base_url)) {
        llmBadge.className = "aic-key-badge saved";
        llmBadge.textContent = "本地免密";
      } else {
        llmBadge.className = "aic-key-badge empty";
        llmBadge.textContent = "未配置";
      }
    }

    if (imgBadge) {
      if (state.formState.imageClearKey) {
        imgBadge.className = "aic-key-badge cleared";
        imgBadge.textContent = "保存后清除";
      } else if (imgInput && imgInput.value.trim()) {
        imgBadge.className = "aic-key-badge saved";
        imgBadge.textContent = "待保存新密钥";
      } else if (img.has_key) {
        imgBadge.className = "aic-key-badge saved";
        imgBadge.textContent = "已保存 " + (img.api_key || "****");
      } else if (isLocalUrl(document.getElementById("aic-img-url")?.value || img.base_url)) {
        imgBadge.className = "aic-key-badge saved";
        imgBadge.textContent = "本地免密";
      } else {
        imgBadge.className = "aic-key-badge empty";
        imgBadge.textContent = "未配置";
      }
    }
  }

  function syncImageEnabledDim() {
    const enabled = !!document.getElementById("aic-img-enabled")?.checked;
    const body = document.getElementById("aic-img-body");
    if (body) body.classList.toggle("aic-dimmed", !enabled);
  }

  function renderPresetPills(role) {
    const isLlm = role === "llm";
    const container = document.getElementById(isLlm ? "aic-llm-presets" : "aic-img-presets");
    const noteEl = document.getElementById(isLlm ? "aic-llm-preset-note" : "aic-img-preset-note");
    if (!container) return;

    const presets = isLlm
      ? (state.config.llm_presets && state.config.llm_presets.length ? state.config.llm_presets : FALLBACK_LLM_PRESETS)
      : (state.config.image_presets && state.config.image_presets.length ? state.config.image_presets : FALLBACK_IMAGE_PRESETS);

    const activeId = isLlm ? state.config.llm.preset : state.config.image.preset;
    container.innerHTML = "";

    let activeNote = "";
    presets.forEach(function (p) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "aic-preset-pill" + (p.id === activeId ? " active" : "");
      btn.textContent = p.name || p.id;
      btn.title = p.note || "";
      if (p.id === activeId && p.note) activeNote = p.note;

      btn.addEventListener("click", function () {
        if (isLlm) {
          state.config.llm.preset = p.id;
          if (p.base_url !== undefined && p.base_url !== "") {
            document.getElementById("aic-llm-url").value = p.base_url;
          }
          if (p.default_model) {
            document.getElementById("aic-llm-model").value = p.default_model;
          }
        } else {
          state.config.image.preset = p.id;
          if (p.base_url !== undefined && p.base_url !== "") {
            document.getElementById("aic-img-url").value = p.base_url;
          }
          if (p.protocol) {
            document.getElementById("aic-img-protocol").value = p.protocol;
          }
          if (p.default_model) {
            document.getElementById("aic-img-model").value = p.default_model;
          }
        }
        renderPresetPills(role);
        updateKeyBadges();
      });
      container.appendChild(btn);
    });

    if (noteEl) {
      if (activeNote) {
        noteEl.textContent = "💡 " + activeNote;
        noteEl.style.display = "block";
      } else {
        noteEl.style.display = "none";
      }
    }
  }

  function populateConfigForm() {
    const llm = state.config.llm || {};
    const img = state.config.image || {};

    document.getElementById("aic-llm-url").value = llm.base_url || "";
    document.getElementById("aic-llm-key").value = "";
    document.getElementById("aic-llm-model").value = llm.model || "";
    document.getElementById("aic-llm-proxy").value = llm.use_proxy || "auto";
    document.getElementById("aic-llm-temp").value = llm.temperature != null ? llm.temperature : 0.3;
    document.getElementById("aic-llm-maxtok").value = llm.max_tokens != null ? llm.max_tokens : 2048;

    document.getElementById("aic-img-enabled").checked = !!img.enabled;
    document.getElementById("aic-img-protocol").value = img.protocol || "auto";
    document.getElementById("aic-img-url").value = img.base_url || "";
    document.getElementById("aic-img-key").value = "";
    document.getElementById("aic-img-model").value = img.model || "";
    document.getElementById("aic-img-size").value = img.size || "1024x1024";
    document.getElementById("aic-img-proxy").value = img.use_proxy || "auto";

    const stk = state.config.stickers || {};
    const stkEn = document.getElementById("aic-stk-enabled");
    const stkSrc = document.getElementById("aic-stk-source");
    const stkDir = document.getElementById("aic-stk-dir");
    const stkBadge = document.getElementById("aic-stk-count-badge");
    if (stkEn) stkEn.checked = stk.enabled !== false;
    if (stkSrc) stkSrc.value = stk.source || "auto";
    if (stkDir) stkDir.value = stk.custom_dir || "";
    if (stkBadge) {
      stkBadge.textContent = stk.custom_dir
        ? ("自定义 " + (stk.custom_count || 0) + " 张")
        : ("官方友善池 " + (stk.official_count || 28) + " 张");
    }

    state.formState.llmClearKey = false;
    state.formState.imageClearKey = false;

    renderPresetPills("llm");
    renderPresetPills("image");
    syncImageEnabledDim();
    updateKeyBadges();
    updateStatusUI();
  }

  async function loadConfig(silent) {
    try {
      const res = await callApi("ai_config_get", {});
      if (res && typeof res === "object") {
        state.config.llm = Object.assign({}, state.config.llm, res.llm || {});
        state.config.image = Object.assign({}, state.config.image, res.image || {});
        if (res.stickers && typeof res.stickers === "object") {
          state.config.stickers = Object.assign({}, state.config.stickers, res.stickers);
        }
        if (Array.isArray(res.llm_presets) && res.llm_presets.length) {
          state.config.llm_presets = res.llm_presets;
        }
        if (Array.isArray(res.image_presets) && res.image_presets.length) {
          state.config.image_presets = res.image_presets;
        }
        state.configLoaded = true;
        if (document.getElementById("aic-llm-url")) {
          populateConfigForm();
        } else {
          updateStatusUI();
        }
      }
    } catch (e) {
      if (!silent) {
        updateStatusUI();
      }
    }
  }

  function collectRolePayload(role, forTestOrFetch) {
    const isLlm = role === "llm";
    if (isLlm) {
      const rawKey = document.getElementById("aic-llm-key").value.trim();
      const obj = {
        preset: state.config.llm.preset || "custom",
        base_url: document.getElementById("aic-llm-url").value.trim(),
        model: document.getElementById("aic-llm-model").value.trim(),
        temperature: Number(document.getElementById("aic-llm-temp").value || 0.3),
        max_tokens: parseInt(document.getElementById("aic-llm-maxtok").value || "2048", 10) || 2048,
        use_proxy: document.getElementById("aic-llm-proxy").value || "auto",
      };
      if (state.formState.llmClearKey) {
        obj.clear_key = true;
        obj.api_key = "";
      } else if (rawKey) {
        obj.api_key = rawKey;
      } else if (forTestOrFetch) {
        obj.api_key = state.config.llm.has_key ? "__SAVED__" : "";
      } else {
        obj.api_key = "__KEEP__";
      }
      return obj;
    } else {
      const rawKey = document.getElementById("aic-img-key").value.trim();
      const obj = {
        enabled: !!document.getElementById("aic-img-enabled").checked,
        preset: state.config.image.preset || "custom",
        protocol: document.getElementById("aic-img-protocol").value || "auto",
        base_url: document.getElementById("aic-img-url").value.trim(),
        model: document.getElementById("aic-img-model").value.trim(),
        size: document.getElementById("aic-img-size").value || "1024x1024",
        use_proxy: document.getElementById("aic-img-proxy").value || "auto",
      };
      if (state.formState.imageClearKey) {
        obj.clear_key = true;
        obj.api_key = "";
      } else if (rawKey) {
        obj.api_key = rawKey;
      } else if (forTestOrFetch) {
        obj.api_key = state.config.image.has_key ? "__SAVED__" : "";
      } else {
        obj.api_key = "__KEEP__";
      }
      return obj;
    }
  }

  function reuseLlmForImage() {
    const llmUrl = document.getElementById("aic-llm-url").value.trim();
    const llmKey = document.getElementById("aic-llm-key").value.trim();
    const llmProxy = document.getElementById("aic-llm-proxy").value;
    document.getElementById("aic-img-enabled").checked = true;
    syncImageEnabledDim();
    if (llmUrl) document.getElementById("aic-img-url").value = llmUrl;
    if (llmProxy) document.getElementById("aic-img-proxy").value = llmProxy;
    if (llmKey) {
      document.getElementById("aic-img-key").value = llmKey;
      state.formState.imageClearKey = false;
      updateKeyBadges();
      showToast("✅ 已复用上方 LLM 的 Base URL、代理设置与明文 Key");
    } else if (state.config.llm.has_key) {
      showToast("已复用 Base URL 与代理；上方 LLM 密钥已加密隐藏，请粘贴同款 Key 到生图输入框");
    } else {
      showToast("已复用上方 LLM 的 Base URL 与代理设置");
    }
  }

  async function fetchModels(role) {
    const isLlm = role === "llm";
    const btn = document.getElementById(isLlm ? "aic-llm-fetch-models" : "aic-img-fetch-models");
    const cfg = collectRolePayload(role, true);
    if (!cfg.base_url) {
      showToast("请先填写 Base URL 再获取模型列表", true);
      return;
    }
    const oldText = btn.textContent;
    btn.disabled = true;
    btn.textContent = "⏳ 拉取中...";
    try {
      const res = await callApi("ai_fetch_models", {
        role: role,
        base_url: cfg.base_url,
        api_key: cfg.api_key,
        protocol: isLlm ? "openai" : cfg.protocol,
        use_proxy: cfg.use_proxy,
      });
      const list = Array.isArray(res.models) ? res.models : [];
      if (isLlm) {
        state.formState.llmModels = list;
        state.formState.llmModelsOpen = true;
        state.formState.llmModelsQuery = "";
        state.formState.llmModelsEndpoint = res.endpoint || "";
        document.getElementById("aic-llm-model-search").value = "";
      } else {
        state.formState.imageModels = list;
        state.formState.imageModelsOpen = true;
        state.formState.imageModelsQuery = "";
        state.formState.imageModelsEndpoint = res.endpoint || "";
        document.getElementById("aic-img-model-search").value = "";
      }
      renderModelPicker(role);
      showToast("✅ 拉取成功，共找到 " + (res.count != null ? res.count : list.length) + " 个可用模型");
    } catch (e) {
      showToast("获取模型列表失败：" + e.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = oldText;
    }
  }

  function renderModelPicker(role) {
    const isLlm = role === "llm";
    const picker = document.getElementById(isLlm ? "aic-llm-model-picker" : "aic-img-model-picker");
    const listEl = document.getElementById(isLlm ? "aic-llm-model-list" : "aic-img-model-list");
    const countEl = document.getElementById(isLlm ? "aic-llm-model-count" : "aic-img-model-count");
    const modelInput = document.getElementById(isLlm ? "aic-llm-model" : "aic-img-model");
    if (!picker || !listEl) return;

    const isOpen = isLlm ? state.formState.llmModelsOpen : state.formState.imageModelsOpen;
    picker.classList.toggle("open", isOpen);
    if (!isOpen) return;

    const rawModels = isLlm ? state.formState.llmModels : state.formState.imageModels;
    const q = String(isLlm ? state.formState.llmModelsQuery : state.formState.imageModelsQuery).trim().toLowerCase();
    const curVal = modelInput.value.trim();

    const filtered = rawModels
      .filter(function (m) {
        const id = typeof m === "string" ? m : String(m.id || "");
        if (!q) return true;
        const tag = typeof m === "object" && m.tag ? String(m.tag).toLowerCase() : "";
        return id.toLowerCase().indexOf(q) !== -1 || tag.indexOf(q) !== -1;
      })
      .sort(function (a, b) {
        const ra = typeof a === "object" && a.recommended ? 1 : 0;
        const rb = typeof b === "object" && b.recommended ? 1 : 0;
        if (ra !== rb) return rb - ra;
        const ia = typeof a === "string" ? a : String(a.id || "");
        const ib = typeof b === "string" ? b : String(b.id || "");
        return ia.localeCompare(ib);
      });

    countEl.textContent = filtered.length + " / " + rawModels.length + " 个";
    listEl.innerHTML = "";

    if (!filtered.length) {
      listEl.innerHTML = '<div style="padding:12px;text-align:center;font-size:12px;color:var(--text-muted)">未匹配到模型，也可直接在上方输入框手动输入模型名</div>';
      return;
    }

    filtered.forEach(function (m) {
      const id = typeof m === "string" ? m : String(m.id || "");
      const rec = typeof m === "object" && !!m.recommended;
      const tag = typeof m === "object" && m.tag ? String(m.tag) : (rec ? "推荐" : "");

      const opt = document.createElement("button");
      opt.type = "button";
      opt.className = "aic-model-opt" + (id === curVal ? " selected" : "");
      opt.innerHTML =
        '<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">' + escHtml(id) + "</span>" +
        (rec || tag ? '<span class="aic-rec-tag">⭐ ' + escHtml(tag || "推荐") + "</span>" : "");
      opt.addEventListener("click", function () {
        modelInput.value = id;
        renderModelPicker(role);
      });
      listEl.appendChild(opt);
    });
  }

  async function testConnection(role) {
    const isLlm = role === "llm";
    const btn = document.getElementById(isLlm ? "aic-llm-test" : "aic-img-test");
    const resEl = document.getElementById(isLlm ? "aic-llm-test-res" : "aic-img-test-res");
    const cfg = collectRolePayload(role, true);

    if (!cfg.base_url) {
      showToast("请先填写 Base URL", true);
      return;
    }
    const oldText = btn.textContent;
    btn.disabled = true;
    btn.textContent = "⏳ 测试中...";
    resEl.className = "aic-test-result";
    resEl.textContent = "";

    try {
      const res = await callApi("ai_test_connection", { role: role, config: cfg });
      const ok = res && res.ok !== false;
      const ms = res && res.latency_ms != null ? "（" + res.latency_ms + " ms）" : "";
      resEl.className = "aic-test-result show " + (ok ? "ok" : "err");
      resEl.textContent = (ok ? "✅ " : "❌ ") + (res.message || (ok ? "连通正常" : "连通失败")) + ms;
    } catch (e) {
      resEl.className = "aic-test-result show err";
      resEl.textContent = "❌ " + e.message;
    } finally {
      btn.disabled = false;
      btn.textContent = oldText;
    }
  }

  async function saveConfig() {
    const btn = document.getElementById("aic-btn-save");
    const oldText = btn.textContent;
    btn.disabled = true;
    btn.textContent = "⏳ 保存中...";
    try {
      const payload = {
        llm: collectRolePayload("llm", false),
        image: collectRolePayload("image", false),
        stickers: {
          enabled: !!document.getElementById("aic-stk-enabled")?.checked,
          source: document.getElementById("aic-stk-source")?.value || "auto",
          custom_dir: (document.getElementById("aic-stk-dir")?.value || "").trim(),
        },
      };
      const res = await callApi("ai_config_save", payload);
      if (res && typeof res === "object") {
        state.config.llm = Object.assign({}, state.config.llm, res.llm || {});
        state.config.image = Object.assign({}, state.config.image, res.image || {});
        if (res.stickers && typeof res.stickers === "object") {
          state.config.stickers = Object.assign({}, state.config.stickers, res.stickers);
        }
        if (Array.isArray(res.llm_presets) && res.llm_presets.length) state.config.llm_presets = res.llm_presets;
        if (Array.isArray(res.image_presets) && res.image_presets.length) state.config.image_presets = res.image_presets;
      }
      state.configLoaded = true;
      populateConfigForm();
      showToast("✅ AI 配置已保存至本地！");
    } catch (e) {
      showToast("保存失败：" + e.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = oldText;
    }
  }

  // ==================== MCP 信息展示 ====================
  async function loadMcpInfo(forceToast) {
    const pre = document.getElementById("aic-mcp-json");
    const hintEl = document.getElementById("aic-mcp-cli-hint");
    const sumEl = document.getElementById("aic-mcp-tools-summary");
    const listEl = document.getElementById("aic-mcp-tools-list");
    if (!pre) return;

    pre.textContent = "正在加载 MCP Server 配置...";
    try {
      const info = await callApi("ai_mcp_info", {});
      state.mcpInfo = info;
      state.mcpLoaded = true;

      pre.textContent = info.mcp_json_text || JSON.stringify({ command: info.command, args: info.args }, null, 2);
      if (info.cli_hint) {
        hintEl.innerHTML = '命令行直启：<code>' + escHtml(info.cli_hint) + "</code>";
        hintEl.style.display = "block";
      } else {
        hintEl.style.display = "none";
      }

      const tools = Array.isArray(info.tools) ? info.tools : [];
      sumEl.textContent = "🧰 查看全部已暴露 MCP 工具（" + tools.length + " 个）";

      const groups = {};
      tools.forEach(function (t) {
        const cat = t.category || "通用工具";
        if (!groups[cat]) groups[cat] = [];
        groups[cat].push(t);
      });

      const cats = Object.keys(groups);
      if (!cats.length) {
        listEl.innerHTML = '<div style="font-size:12px;color:var(--text-muted);padding:6px">暂无工具元数据</div>';
      } else {
        listEl.innerHTML = cats
          .map(function (cat) {
            const itemsHtml = groups[cat]
              .map(function (t) {
                const badge = t.mutating
                  ? '<span class="aic-risk-badge aic-risk-medium">需写入</span>'
                  : '<span class="aic-risk-badge aic-risk-low">只读</span>';
                return (
                  '<div class="aic-mcp-tool-item">' +
                    '<div class="aic-mcp-tool-top">' +
                      '<span class="aic-mcp-tool-title">' + escHtml(t.title || t.name) + ' <code class="aic-inline-code">' + escHtml(t.name) + "</code></span>" +
                      badge +
                    "</div>" +
                    (t.description ? '<div class="aic-mcp-tool-desc">' + escHtml(t.description) + "</div>" : "") +
                  "</div>"
                );
              })
              .join("");
            return '<div class="aic-mcp-cat">' + escHtml(cat) + "（" + groups[cat].length + "）</div>" + itemsHtml;
          })
          .join("");
      }

      if (forceToast) showToast("已刷新 MCP Server 信息");
    } catch (e) {
      pre.textContent = "加载 MCP 配置失败：" + e.message;
      if (forceToast) showToast("加载 MCP 信息失败：" + e.message, true);
    }
  }

  // ==================== 对话 & 工具轨迹 & HITL 确认 ====================
  function scrollChatBottom() {
    const el = document.getElementById("aic-chat-scroll");
    if (!el) return;
    requestAnimationFrame(function () {
      el.scrollTop = el.scrollHeight;
    });
  }

  function renderChat() {
    const scroll = document.getElementById("aic-chat-scroll");
    if (!scroll) return;
    scroll.innerHTML = "";

    if (!state.messages.length && !state.sending) {
      const wrap = document.createElement("div");
      wrap.className = "aic-welcome";
      wrap.innerHTML =
        '<div class="aic-welcome-hero">' +
          '<div class="aic-welcome-title">✨ 你好！我是 SeerSkin Studio AI 副驾驶</div>' +
          '<p class="aic-welcome-desc">你可以直接用自然语言查本地图鉴、搜赛尔套装、预览高清动画、批量调大招倍速，或调用独立生图模型绘制自制头像与贴图。所有涉及游戏写入的操作，都会在执行前请你二次确认。</p>' +
        "</div>" +
        '<div class="aic-chips-title">⚡ 点一下直接试试：</div>' +
        '<div class="aic-chips" id="aic-quick-chips"></div>';
      const chipsWrap = wrap.querySelector("#aic-quick-chips");
      QUICK_PROMPTS.forEach(function (item) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "aic-chip";
        btn.textContent = item.label;
        btn.addEventListener("click", function () {
          sendPrompt(item.prompt);
        });
        chipsWrap.appendChild(btn);
      });
      scroll.appendChild(wrap);
      return;
    }

    state.messages.forEach(function (msg) {
      scroll.appendChild(createMessageNode(msg));
    });

    if (state.sending) {
      const thinking = document.createElement("div");
      thinking.className = "aic-msg-row assistant";
      thinking.innerHTML =
        '<div class="aic-thinking">' +
          '<span class="aic-dots"><span></span><span></span><span></span></span>' +
          "<span>AI 正在思考并调用本地工具...</span>" +
        "</div>";
      scroll.appendChild(thinking);
    }

    scrollChatBottom();
  }

  function createMessageNode(msg) {
    const row = document.createElement("div");
    row.className = "aic-msg-row " + msg.role;

    // 1. 工具执行轨迹（助手消息优先置于气泡上方，一目了然）
    if (msg.role === "assistant" && Array.isArray(msg.tool_traces) && msg.tool_traces.length) {
      const totalMs = msg.tool_traces.reduce(function (acc, t) {
        return acc + (Number(t.elapsed_ms) || 0);
      }, 0);
      const hasErr = msg.tool_traces.some(function (t) { return t.ok === false; });
      const details = document.createElement("details");
      details.className = "aic-traces";
      details.innerHTML =
        "<summary>" +
          "<span>🛠️ 执行轨迹 · " + msg.tool_traces.length + " 步" + (hasErr ? "（含异常）" : "") + "</span>" +
          '<span style="font-size:11px;color:var(--text-muted)">' + totalMs + " ms ▾</span>" +
        "</summary>" +
        '<div class="aic-traces-list">' +
          msg.tool_traces
            .map(function (t) {
              const icon = t.ok === false ? "❌" : "✅";
              return (
                '<div class="aic-trace-item">' +
                  '<div class="aic-trace-top">' +
                    '<span class="aic-trace-name">' + icon + " " + escHtml(t.title || t.name) + ' <code class="aic-inline-code">' + escHtml(t.name) + "</code></span>" +
                    '<span class="aic-trace-ms">' + (t.elapsed_ms != null ? t.elapsed_ms + " ms" : "") + "</span>" +
                  "</div>" +
                  (t.summary ? '<div class="aic-trace-sum">' + escHtml(t.summary) + "</div>" : "") +
                "</div>"
              );
            })
            .join("") +
        "</div>";
      row.appendChild(details);
    }

    // 1.5 用户随消息上传的附件（图片缩略图 + .swf/.bundle/.seerskin/.mp4 文件芯片）
    if (msg.role === "user" && Array.isArray(msg.attachments) && msg.attachments.length) {
      const attWrap = document.createElement("div");
      attWrap.className = "aic-user-atts";
      msg.attachments.forEach(function (att) {
        if (att.is_image && att.url) {
          const box = document.createElement("div");
          box.className = "aic-user-att-thumb aic-checker";
          box.title = (att.orig_name || att.filename || "上传图片") + "（点击查看大图）";
          box.innerHTML = '<img src="' + escAttr(att.url || "") + '" alt="附件图片" />';
          box.addEventListener("click", function () {
            openLightbox(att.url || "", att.orig_name || att.filename || "上传图片", att.path || "");
          });
          attWrap.appendChild(box);
        } else {
          const pill = document.createElement("div");
          pill.className = "aic-user-file-pill";
          const fn = att.orig_name || att.filename || "文件";
          pill.title = att.path || fn;
          pill.innerHTML =
            "<span>" + fileExtIcon(fn) + "</span>" +
            '<span class="aic-att-file-name">' + escHtml(fn) + "</span>" +
            (att.size_bytes ? '<span class="aic-att-file-size">' + formatFileSize(att.size_bytes) + "</span>" : "");
          attWrap.appendChild(pill);
        }
      });
      row.appendChild(attWrap);
    }

    // 2. 正文气泡
    if (msg.text || msg.role === "user") {
      const bubble = document.createElement("div");
      bubble.className = "aic-bubble";
      if (msg.role === "user") {
        bubble.textContent = msg.text;
      } else if (msg.role === "error") {
        bubble.textContent = "❌ " + msg.text;
      } else {
        bubble.innerHTML = renderMarkdown(msg.text);
        bubble.querySelectorAll(".aic-copy-code-btn").forEach(function (btn) {
          btn.addEventListener("click", async function () {
            const pre = btn.closest(".aic-code-wrap")?.querySelector("pre");
            const ok = await copyText(pre ? pre.textContent : "");
            showToast(ok ? "✅ 已复制代码片段" : "复制失败", !ok);
          });
        });
      }
      row.appendChild(bubble);
    }

    // 3. 内联图片预览卡
    if (Array.isArray(msg.preview_images) && msg.preview_images.length) {
      const grid = document.createElement("div");
      grid.className = "aic-img-grid" + (msg.preview_images.length === 1 ? " single" : "");
      msg.preview_images.forEach(function (img) {
        const card = document.createElement("div");
        card.className = "aic-img-card";
        const label = img.label || "预览图片";
        const url = img.url || "";
        const localPath = img.path || "";
        card.innerHTML =
          '<div class="aic-img-thumb aic-checker" title="点击查看大图">' +
            '<img src="' + escAttr(url) + '" alt="' + escAttr(label) + '" loading="lazy" />' +
          "</div>" +
          '<div class="aic-img-foot">' +
            '<span class="aic-img-label" title="' + escAttr(label) + '">' + escHtml(label) + "</span>" +
            '<div class="aic-row" style="gap:4px;flex-shrink:0">' +
              (localPath ? '<button type="button" class="aic-mini-btn aic-copy-path-btn" title="复制本地路径">📋 路径</button>' : "") +
            "</div>" +
          "</div>";
        card.querySelector(".aic-img-thumb").addEventListener("click", function () {
          openLightbox(url, label, localPath);
        });
        const copyBtn = card.querySelector(".aic-copy-path-btn");
        if (copyBtn) {
          copyBtn.addEventListener("click", async function () {
            const ok = await copyText(localPath);
            showToast(ok ? "✅ 已复制图片本地路径" : "复制失败", !ok);
          });
        }
        grid.appendChild(card);
      });
      row.appendChild(grid);
    }

    // 3.5 内联 BGM 音乐播放器卡片
    if (Array.isArray(msg.preview_audio) && msg.preview_audio.length) {
      const aList = document.createElement("div");
      aList.className = "aic-audio-list";
      msg.preview_audio.forEach(function (trk) {
        const card = document.createElement("div");
        card.className = "aic-audio-card";
        card.innerHTML =
          '<div class="aic-audio-head">' +
            '<span class="aic-audio-title" title="' + escAttr(trk.title || "") + '">🎵 ' + escHtml(trk.title || "游戏 BGM") + "</span>" +
            (trk.scene ? '<span class="aic-audio-scene">' + escHtml(trk.scene) + "</span>" : "") +
          "</div>" +
          '<audio class="aic-audio-el" controls preload="metadata"></audio>';
        const audioEl = card.querySelector("audio");
        audioEl.src = trk.url || "";
        audioEl.addEventListener("play", function () {
          document.querySelectorAll("#aic-drawer audio.aic-audio-el").forEach(function (other) {
            if (other !== audioEl && !other.paused) {
              try { other.pause(); } catch (_) {}
            }
          });
        });
        if (trk.autoplay && !trk._playedOnce) {
          trk._playedOnce = true;
          setTimeout(function () {
            audioEl.play().catch(function () {});
          }, 80);
        }
        aList.appendChild(card);
      });
      row.appendChild(aList);
    }

    // 3.8 友善互动表情贴纸
    if (msg.sticker && msg.sticker.url) {
      const sWrap = document.createElement("div");
      sWrap.className = "aic-sticker-wrap";
      const sImg = document.createElement("img");
      sImg.className = "aic-sticker-img";
      sImg.src = msg.sticker.url;
      sImg.alt = msg.sticker.name || "表情";
      sImg.title = (msg.sticker.name || "表情") + (msg.sticker.emotion ? " · " + msg.sticker.emotion : "");
      sImg.addEventListener("click", function () {
        openLightbox(msg.sticker.url, msg.sticker.name || "互动表情", "");
      });
      sWrap.appendChild(sImg);
      row.appendChild(sWrap);
    }

    // 4. HITL 写入二次确认卡
    if (msg.pending_approval && Array.isArray(msg.pending_approval.actions) && msg.pending_approval.actions.length) {
      const pa = msg.pending_approval;
      const actions = pa.actions;
      const hasHigh = actions.some(function (a) { return String(a.risk || "").toLowerCase() === "high"; });
      const st = msg.approvalState || "pending"; // "pending" | "loading" | "approved" | "rejected" | "voided"

      const card = document.createElement("div");
      card.className = "aic-approval" + (hasHigh ? " risk-high" : "") + (st === "approved" || st === "rejected" || st === "voided" ? " resolved" : "");

      const itemsHtml = actions
        .map(function (act) {
          const r = String(act.risk || "medium").toLowerCase();
          const riskCls = r === "high" ? "aic-risk-high" : (r === "low" ? "aic-risk-low" : "aic-risk-medium");
          const riskTxt = r === "high" ? "高风险" : (r === "low" ? "低风险" : "中风险");
          const hasArgs = act.arguments && Object.keys(act.arguments).length > 0;
          return (
            '<div class="aic-approval-item">' +
              '<div class="aic-approval-item-top">' +
                '<span class="aic-approval-title">' + escHtml(act.title || act.name) + "</span>" +
                '<span class="aic-risk-badge ' + riskCls + '">' + riskTxt + "</span>" +
              "</div>" +
              '<div class="aic-approval-sum">' + escHtml(act.summary || "准备执行写入操作") + "</div>" +
              (hasArgs
                ? '<details class="aic-approval-args"><summary>查看调用参数</summary><pre>' + escHtml(JSON.stringify(act.arguments, null, 2)) + "</pre></details>"
                : "") +
            "</div>"
          );
        })
        .join("");

      let footHtml = "";
      if (st === "approved") {
        footHtml = '<div class="aic-approval-status approved">✅ 已确认并提交执行</div>';
      } else if (st === "rejected") {
        footHtml = '<div class="aic-approval-status rejected">❌ 已取消本次写入操作</div>';
      } else if (st === "voided") {
        footHtml = '<div class="aic-approval-status rejected">⏹️ 已因发送新消息自动作废</div>';
      } else {
        const disabled = st === "loading" ? "disabled" : "";
        footHtml =
          '<div class="aic-approval-btns" style="flex-wrap:wrap">' +
            '<button type="button" class="btn btn-sm btn-primary aic-act-approve" ' + disabled + ">" + (st === "loading" ? "⏳ 正在执行..." : "✅ 确认本次") + "</button>" +
            '<button type="button" class="btn btn-sm btn-teal aic-act-approve-all" ' + disabled + ' title="确认执行本次，并在当前对话中后续写入全部自动通过（清空或重启后自动恢复）">⚡ 本会话全部通过</button>' +
            '<button type="button" class="btn btn-sm btn-danger aic-act-reject" ' + disabled + ">❌ 取消</button>" +
          "</div>";
      }

      card.innerHTML =
        '<div class="aic-approval-head">' +
          "<span>" + (hasHigh ? "🚨 高风险写入确认" : "⚠️ 写入操作二次确认") + "</span>" +
          '<span style="font-size:11px;opacity:0.85">共 ' + actions.length + " 项修改</span>" +
        "</div>" +
        '<div class="aic-approval-list">' + itemsHtml + "</div>" +
        footHtml;

      const btnOk = card.querySelector(".aic-act-approve");
      const btnOkAll = card.querySelector(".aic-act-approve-all");
      const btnNo = card.querySelector(".aic-act-reject");
      if (btnOk) {
        btnOk.addEventListener("click", function () {
          handleApproval(msg, true, false);
        });
      }
      if (btnOkAll) {
        btnOkAll.addEventListener("click", function () {
          handleApproval(msg, true, true);
        });
      }
      if (btnNo) {
        btnNo.addEventListener("click", function () {
          handleApproval(msg, false, false);
        });
      }
      row.appendChild(card);
    }

    // 5. 模型元信息
    if (msg.role === "assistant" && msg.model) {
      const meta = document.createElement("div");
      meta.className = "aic-msg-meta";
      meta.textContent = "由 " + msg.model + " 生成";
      row.appendChild(meta);
    }

    return row;
  }

  function fileExtIcon(filename) {
    const fn = String(filename || "").toLowerCase();
    if (fn.endsWith(".swf")) return "⚡";
    if (fn.endsWith(".bundle")) return "📦";
    if (fn.endsWith(".seerskin")) return "🎭";
    if (fn.endsWith(".mp4") || fn.endsWith(".webm") || fn.endsWith(".mov")) return "🎬";
    if (fn.endsWith(".mp3") || fn.endsWith(".wav") || fn.endsWith(".ogg") || fn.endsWith(".flac")) return "🎵";
    if (fn.endsWith(".zip")) return "🗜️";
    return "📄";
  }

  function formatFileSize(bytes) {
    const n = Number(bytes) || 0;
    if (n < 1024) return n + " B";
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
    return (n / (1024 * 1024)).toFixed(2) + " MB";
  }

  function renderAttachmentBar() {
    const bar = document.getElementById("aic-att-bar");
    if (!bar) return;
    if (!state.pendingAttachments.length) {
      bar.classList.remove("show");
      bar.innerHTML = "";
      return;
    }
    bar.classList.add("show");
    bar.innerHTML = "";
    state.pendingAttachments.forEach(function (att, idx) {
      const chip = document.createElement("div");
      const fn = att.orig_name || att.filename || "文件";
      if (att.is_image && att.url) {
        chip.className = "aic-att-chip aic-checker";
        chip.title = fn + (att.width ? " (" + att.width + "×" + att.height + ")" : "");
        chip.innerHTML =
          '<img src="' + escAttr(att.url) + '" alt="待发图片" />' +
          '<button type="button" class="aic-att-rm" title="移除">×</button>';
        chip.querySelector("img").addEventListener("click", function () {
          openLightbox(att.url, fn, att.path || "");
        });
      } else {
        chip.className = "aic-att-chip file-chip";
        chip.title = att.path || fn;
        chip.innerHTML =
          "<span>" + fileExtIcon(fn) + "</span>" +
          '<span class="aic-att-file-name">' + escHtml(fn) + "</span>" +
          (att.size_bytes ? '<span class="aic-att-file-size">' + formatFileSize(att.size_bytes) + "</span>" : "") +
          '<button type="button" class="aic-att-rm" title="移除">×</button>';
      }
      chip.querySelector(".aic-att-rm").addEventListener("click", function (e) {
        e.stopPropagation();
        state.pendingAttachments.splice(idx, 1);
        renderAttachmentBar();
      });
      bar.appendChild(chip);
    });
  }

  async function uploadDroppedFiles(files) {
    const remain = Math.max(0, 4 - state.pendingAttachments.length);
    if (remain <= 0) {
      showToast("单次最多附带 4 个文件", true);
      return;
    }
    const batch = files.slice(0, remain);
    state.uploadingAtts = true;
    const attachBtn = document.getElementById("aic-btn-attach");
    if (attachBtn) attachBtn.disabled = true;
    try {
      for (let i = 0; i < batch.length; i++) {
        const f = batch[i];
        if (f.size > 512 * 1024 * 1024) {
          showToast("文件过大（最大支持 512MB）：" + (f.name || ""), true);
          continue;
        }
        const headers = { "X-Filename": encodeURIComponent(f.name || "upload.bin") };
        if (window.__STUDIO_TOKEN__) headers["X-Studio-Token"] = window.__STUDIO_TOKEN__;
        const resp = await fetch("/api/upload_temp_file", {
          method: "POST",
          headers: headers,
          body: f,
        });
        const data = await resp.json().catch(function () { return {}; });
        if (!resp.ok || data.ok === false) {
          throw new Error(data.error || "上传失败 (HTTP " + resp.status + ")");
        }
        const info = data.result || {};
        state.pendingAttachments.push({
          path: info.path || "",
          filename: info.orig_name || f.name || "upload",
          orig_name: info.orig_name || f.name || "upload",
          url: info.preview_url || "",
          is_image: !!info.is_image,
          width: info.width || 0,
          height: info.height || 0,
          size_bytes: info.size || f.size || 0,
        });
        renderAttachmentBar();
      }
      showToast("✅ 文件已就绪，可直接发送给 AI");
    } catch (e) {
      showToast("上传文件失败：" + e.message, true);
    } finally {
      state.uploadingAtts = false;
      if (attachBtn) attachBtn.disabled = state.sending;
    }
  }

  function handleSendFromInput() {
    const el = document.getElementById("aic-input");
    if (!el) return;
    const text = el.value.trim();
    if ((!text && !state.pendingAttachments.length) || state.sending || state.uploadingAtts) return;
    const atts = state.pendingAttachments.slice();
    state.pendingAttachments = [];
    renderAttachmentBar();
    el.value = "";
    autoGrowInput();
    sendPrompt(text, atts);
  }

  async function sendPrompt(text, attachments) {
    const prompt = String(text == null ? "" : text).trim();
    const atts = Array.isArray(attachments) ? attachments : [];
    if (!prompt && !atts.length) return;
    if (!state.open) open();
    if (state.tab !== "chat") switchTab("chat");
    if (state.sending) {
      showToast("上一条指令还在处理中，请稍候...", true);
      return;
    }

    // 发送新消息时，前端同步将尚未点击的旧待确认卡片置灰作废（与后端 _void_pending_state 保持一致）
    state.messages.forEach(function (m) {
      if (m && m.pending_approval && m.approvalState === "pending") {
        m.approvalState = "voided";
      }
    });

    state.messages.push({
      id: state.msgSeq++,
      role: "user",
      text: prompt || (atts.some(function (a) { return !a.is_image; }) ? "（已发送文件）" : "（已发送图片）"),
      attachments: atts,
    });
    state.sending = true;
    syncComposerBusy();
    renderChat();

    try {
      const res = await callApi("ai_chat_send", {
        session_id: state.sessionId,
        message: prompt,
        attachments: atts,
        auto_approve: state.autoApprove,
      });
      consumeChatResponse(res);
    } catch (e) {
      state.messages.push({
        id: state.msgSeq++,
        role: "error",
        text: e.message || "对话请求失败",
      });
    } finally {
      state.sending = false;
      syncComposerBusy();
      renderChat();
    }
  }

  async function handleApproval(msg, approved, approveAll) {
    if (!msg || !msg.pending_approval || msg.approvalState === "loading" || msg.approvalState === "approved" || msg.approvalState === "rejected" || msg.approvalState === "voided") {
      return;
    }
    msg.approvalState = "loading";
    state.sending = true;
    syncComposerBusy();
    renderChat();

    try {
      if (approved && approveAll) {
        state.autoApprove = true;
        updatePermPillUI();
      }
      const res = await callApi("ai_chat_approve", {
        session_id: state.sessionId,
        approval_id: msg.pending_approval.approval_id,
        approved: !!approved,
        approve_all: !!(approved && approveAll),
      });
      msg.approvalState = approved ? "approved" : "rejected";
      if (typeof res.auto_approve === "boolean") {
        state.autoApprove = res.auto_approve;
        updatePermPillUI();
      }
      consumeChatResponse(res, approved);
    } catch (e) {
      msg.approvalState = "pending";
      state.messages.push({
        id: state.msgSeq++,
        role: "error",
        text: "审批执行失败：" + e.message,
      });
      showToast("审批执行失败：" + e.message, true);
    } finally {
      state.sending = false;
      syncComposerBusy();
      renderChat();
    }
  }

  function consumeChatResponse(res, forceRefreshState) {
    if (!res || typeof res !== "object") return;
    if (res.session_id) state.sessionId = res.session_id;

    const audioTracks = [];
    let pickedSticker = null;
    if (Array.isArray(res.ui_actions)) {
      res.ui_actions.forEach(function (act) {
        if (act && Array.isArray(act.audio_tracks)) {
          act.audio_tracks.forEach(function (t) { if (t && t.url) audioTracks.push(t); });
        }
        if (act && act.sticker && act.sticker.url) {
          pickedSticker = act.sticker;
        }
      });
    }
    state.messages.push({
      id: state.msgSeq++,
      role: "assistant",
      text: res.reply || (res.pending_approval ? "请核对以下写入操作并确认是否执行：" : "已完成。"),
      model: res.model || "",
      tool_traces: Array.isArray(res.tool_traces) ? res.tool_traces : [],
      preview_images: Array.isArray(res.preview_images) ? res.preview_images : [],
      preview_audio: audioTracks,
      sticker: pickedSticker,
      pending_approval: res.pending_approval || null,
      approvalState: res.pending_approval ? "pending" : "",
    });

    let needRefresh = !!forceRefreshState;
    if (res.state && typeof window.renderState === "function") {
      try {
        window.renderState(res.state);
        needRefresh = false;
      } catch (_) {}
    }

    if (Array.isArray(res.ui_actions) && res.ui_actions.length) {
      executeUiActions(res.ui_actions, needRefresh);
    } else if (needRefresh) {
      refreshMainState();
    }
  }

  function executeUiActions(actions, extraRefresh) {
    let wantRefresh = !!extraRefresh;
    actions.forEach(function (act) {
      if (!act || typeof act !== "object") return;
      if (act.refresh_state) wantRefresh = true;
      if (act.navigate) {
        const raw = String(act.navigate).trim();
        const page = PAGE_ALIAS[raw] || raw;
        if (page === "preview" && act.pid && typeof window.jumpToAnimPreview === "function") {
          try {
            window.jumpToAnimPreview(String(act.pid));
          } catch (_) {
            navigateToPage(page);
          }
        } else {
          navigateToPage(page);
          if (act.pid && page === "preview") {
            const inp = document.getElementById("anim-pid");
            if (inp) inp.value = String(act.pid);
          }
        }
      }
      if (act.subtab) {
        const subBtn = document.querySelector('.subtab[data-sub="' + CSS.escape(String(act.subtab)) + '"]');
        if (subBtn) subBtn.click();
      }
    });
    if (wantRefresh) {
      refreshMainState();
    }
  }

  function navigateToPage(page) {
    if (!page) return;
    if (typeof window.switchPage === "function") {
      const hasSection = document.getElementById("page-" + page);
      if (hasSection) {
        window.switchPage(page);
        return;
      }
    }
    const navBtn = document.querySelector('.nav-btn[data-page="' + page + '"]');
    if (navBtn) navBtn.click();
  }

  async function refreshMainState() {
    try {
      if (typeof window.refreshState === "function") {
        await window.refreshState();
        return;
      }
      const st = await callApi("state", {});
      if (typeof window.renderState === "function") {
        window.renderState(st);
      }
    } catch (_) {
      // 静默忽略，不打断用户阅读 AI 回复
    }
  }

  function syncComposerBusy() {
    const btn = document.getElementById("aic-btn-send");
    const inp = document.getElementById("aic-input");
    if (btn) {
      btn.disabled = state.sending;
      btn.textContent = state.sending ? "思考中..." : "发送";
    }
    if (inp) {
      inp.disabled = state.sending;
    }
  }

  async function resetChat() {
    if (state.sending) {
      showToast("正在等待回复，请稍后再清空", true);
      return;
    }
    const oldSid = state.sessionId;
    state.messages = [];
    state.autoApprove = false;
    updatePermPillUI();
    state.sessionId = newSessionId();
    renderChat();
    try {
      await callApi("ai_chat_reset", { session_id: oldSid });
    } catch (_) {
      // 即使后端已过期也无需报错
    }
    showToast("对话已清空");
  }

  // ==================== 灯箱预览 ====================
  function openLightbox(url, label, path) {
    state.lightbox.open = true;
    state.lightbox.url = url;
    state.lightbox.label = label || "图片预览";
    state.lightbox.path = path || "";

    document.getElementById("aic-lb-title").textContent = state.lightbox.label;
    document.getElementById("aic-lb-img").src = url;
    document.getElementById("aic-lb-path").textContent = path || "内存预览图";
    document.getElementById("aic-lb-copy-path").style.display = path ? "inline-flex" : "none";
    setLightboxBg("checker");
    document.getElementById("aic-lightbox").classList.add("open");
  }

  function closeLightbox() {
    state.lightbox.open = false;
    const lb = document.getElementById("aic-lightbox");
    if (lb) lb.classList.remove("open");
  }

  function setLightboxBg(mode) {
    state.lightbox.bg = mode;
    const stage = document.getElementById("aic-lb-stage");
    if (!stage) return;
    stage.classList.remove("aic-checker", "bg-dark", "bg-light");
    if (mode === "dark") stage.classList.add("bg-dark");
    else if (mode === "light") stage.classList.add("bg-light");
    else stage.classList.add("aic-checker");
  }

  // ==================== 初始化与全局导出 ====================
  function init() {
    injectStyles();
    buildDom();
    // 静默检查一次配置以点亮右下角悬浮胶囊呼吸灯
    loadConfig(true);
  }

  window.AiCopilot = {
    open: open,
    close: close,
    toggle: toggle,
    openSettings: openSettings,
    sendPrompt: sendPrompt,
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
