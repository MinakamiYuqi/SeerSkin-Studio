"""AI Provider Configuration, Model Discovery, OpenAI-Compatible LLM Chat & Multi-Protocol Image Generation.

Zero third-party pip dependencies: uses Python 3.13 stdlib + Pillow (already bundled).
Supports independent LLM and Image provider configurations persisted in `studio_config.json["ai_config"]`.
"""

from __future__ import annotations

import base64
from collections import deque
import copy
import datetime
import io
import ipaddress
import json
import mimetypes
import os
import re
import ssl
import time
from typing import Any, Dict, List, Optional, Tuple
import urllib.error
import urllib.parse
import urllib.request
import uuid

from PIL import Image

from . import game_env as ge

try:
    import winreg  # type: ignore[import-not-found]
except Exception:
    winreg = None  # type: ignore[assignment]


class AIProviderError(RuntimeError):
    """Domain error raised on AI provider configuration, network, or protocol issues."""


# ---------------------------------------------------------------------------
# Built-in Provider Presets
# ---------------------------------------------------------------------------
LLM_PRESETS: List[Dict[str, str]] = [
    {
        "id": "deepseek",
        "name": "DeepSeek 官方",
        "base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "note": "国内直连稳定、中文理解与工具调用性价比高",
    },
    {
        "id": "gemini_openai",
        "name": "Google Gemini (OpenAI 兼容)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "default_model": "gemini-2.5-flash",
        "note": "Google 官方 OpenAI 兼容端点，速度快、工具调用强",
    },
    {
        "id": "openai",
        "name": "OpenAI 官方",
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4.1-mini",
        "note": "OpenAI 官方接口，工具调用稳定可靠",
    },
    {
        "id": "siliconflow",
        "name": "硅基流动 SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1",
        "default_model": "Qwen/Qwen2.5-72B-Instruct",
        "note": "国内高速聚合平台，支持 Qwen / DeepSeek 等多款模型",
    },
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "google/gemini-2.5-flash",
        "note": "海外聚合路由，一个 Key 可切换 Gemini / Claude / GPT / DeepSeek",
    },
    {
        "id": "dashscope",
        "name": "阿里云百炼 DashScope",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
        "note": "阿里云通义千问 OpenAI 兼容模式，国内直连低延迟",
    },
    {
        "id": "zhipu",
        "name": "智谱 GLM",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "default_model": "glm-4-plus",
        "note": "智谱官方开放平台，国内直连支持 Function Calling",
    },
    {
        "id": "ollama",
        "name": "本地 Ollama",
        "base_url": "http://127.0.0.1:11434/v1",
        "default_model": "qwen2.5:14b",
        "note": "完全离线本地运行（无需 API Key，自动强制直连不走代理）",
    },
    {
        "id": "custom",
        "name": "自定义 OpenAI 兼容接口",
        "base_url": "",
        "default_model": "",
        "note": "填写任意兼容 /chat/completions 与 /models 的中转站或私有服务",
    },
]

IMAGE_PRESETS: List[Dict[str, str]] = [
    {
        "id": "gemini_native",
        "name": "Google Gemini 原生生图",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "protocol": "gemini_native",
        "default_model": "gemini-2.5-flash-image",
        "note": "原生文生图 + 参考图精修改色，角色一致性极佳",
    },
    {
        "id": "openai_images",
        "name": "OpenAI Images",
        "base_url": "https://api.openai.com/v1",
        "protocol": "openai_images",
        "default_model": "gpt-image-1",
        "note": "OpenAI 官方 /images/generations 与 /images/edits 接口",
    },
    {
        "id": "siliconflow_flux",
        "name": "硅基流动 Flux / Kolors",
        "base_url": "https://api.siliconflow.cn/v1",
        "protocol": "openai_images",
        "default_model": "black-forest-labs/FLUX.1-schnell",
        "note": "国内直连生图接口，Flux / Kolors 出图速度快",
    },
    {
        "id": "openrouter_image",
        "name": "OpenRouter 生图",
        "base_url": "https://openrouter.ai/api/v1",
        "protocol": "openai_chat_image",
        "default_model": "google/gemini-2.5-flash-image-preview",
        "note": "通过 OpenRouter 对话多模态端点生图与改图",
    },
    {
        "id": "relay_openai",
        "name": "第三方中转站 OpenAI Images",
        "base_url": "",
        "protocol": "auto",
        "default_model": "gpt-image-1",
        "note": "兼容常见中转站（自动识别 Images 接口或对话多模态生图）",
    },
    {
        "id": "custom",
        "name": "自定义生图接口",
        "base_url": "",
        "protocol": "auto",
        "default_model": "",
        "note": "可手动选择 gemini_native / openai_images / openai_chat_image 或 auto 自动识别",
    },
]

_LLM_RECOMMENDED_TOKENS = (
    "gemini-2.5",
    "gemini-2.0",
    "gpt-4",
    "gpt-5",
    "claude",
    "deepseek",
    "qwen",
    "glm-4",
    "kimi",
    "o3",
    "o4",
)
_LLM_NOISE_TOKENS = (
    "embedding",
    "whisper",
    "tts",
    "moderation",
    "rerank",
    "bge-",
    "audio-preview",
    "realtime",
    "transcribe",
    "speech",
    "dall-e",
    "imagen",
    "flux",
    "kolors",
    "sdxl",
    "stable-diffusion",
    "sora",
    "veo",
)
_IMAGE_RECOMMENDED_TOKENS = (
    "image",
    "imagen",
    "dall-e",
    "flux",
    "kolors",
    "seedream",
    "ideogram",
    "sdxl",
    "stable-diffusion",
    "wanx",
    "cogview",
    "nano-banana",
    "midjourney",
    "recraft",
    "gpt-image",
)


# ---------------------------------------------------------------------------
# Configuration Helpers
# ---------------------------------------------------------------------------
def default_ai_config() -> Dict[str, Any]:
    """Return default dual-provider (LLM + Image) configuration."""
    return {
        "llm": {
            "preset": "deepseek",
            "base_url": "https://api.deepseek.com/v1",
            "api_key": "",
            "model": "deepseek-chat",
            "temperature": 0.3,
            "max_tokens": 2048,
            "use_proxy": "auto",  # "auto" | "system" | "direct"
        },
        "image": {
            "enabled": False,
            "preset": "gemini_native",
            "protocol": "auto",  # "auto" | "gemini_native" | "openai_images" | "openai_chat_image"
            "base_url": "https://generativelanguage.googleapis.com/v1beta",
            "api_key": "",
            "model": "gemini-2.5-flash-image",
            "size": "1024x1024",
            "use_proxy": "auto",
        },
        "stickers": {
            "enabled": True,
            "source": "auto",  # "auto" | "official" | "custom"
            "custom_dir": "",
        },
    }


def mask_api_key(key: str) -> str:
    """Mask an API key for safe display in UI/API responses."""
    k = str(key or "").strip()
    if not k:
        return ""
    if len(k) <= 8:
        return "****"
    return f"{k[:4]}****{k[-4:]}"


def _normalize_proxy_mode(val: Any) -> str:
    s = str(val or "auto").strip().lower()
    return s if s in ("auto", "system", "direct") else "auto"


def _normalize_image_protocol(val: Any) -> str:
    s = str(val or "auto").strip().lower()
    return s if s in ("auto", "gemini_native", "openai_images", "openai_chat_image") else "auto"


def _normalize_raw_config(raw_ai_cfg: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    base = default_ai_config()
    if not isinstance(raw_ai_cfg, dict):
        return base

    raw_llm = raw_ai_cfg.get("llm")
    if isinstance(raw_llm, dict):
        llm = base["llm"]
        for k in ("preset", "base_url", "api_key", "model"):
            if k in raw_llm and raw_llm[k] is not None:
                llm[k] = str(raw_llm[k]).strip()
        if "temperature" in raw_llm and raw_llm["temperature"] is not None:
            try:
                llm["temperature"] = max(0.0, min(2.0, float(raw_llm["temperature"])))
            except Exception:
                pass
        if "max_tokens" in raw_llm and raw_llm["max_tokens"] is not None:
            try:
                llm["max_tokens"] = max(64, min(32768, int(raw_llm["max_tokens"])))
            except Exception:
                pass
        if "use_proxy" in raw_llm:
            llm["use_proxy"] = _normalize_proxy_mode(raw_llm["use_proxy"])

    raw_img = raw_ai_cfg.get("image")
    if isinstance(raw_img, dict):
        img = base["image"]
        if "enabled" in raw_img:
            img["enabled"] = bool(raw_img["enabled"])
        for k in ("preset", "base_url", "api_key", "model", "size"):
            if k in raw_img and raw_img[k] is not None:
                img[k] = str(raw_img[k]).strip()
        if "protocol" in raw_img:
            img["protocol"] = _normalize_image_protocol(raw_img["protocol"])
        if "use_proxy" in raw_img:
            img["use_proxy"] = _normalize_proxy_mode(raw_img["use_proxy"])

    raw_stk = raw_ai_cfg.get("stickers")
    if isinstance(raw_stk, dict):
        stk = base["stickers"]
        if "enabled" in raw_stk:
            stk["enabled"] = bool(raw_stk["enabled"])
        if "source" in raw_stk and raw_stk["source"] is not None:
            s_val = str(raw_stk["source"]).strip().lower()
            stk["source"] = s_val if s_val in ("auto", "official", "custom") else "auto"
        if "custom_dir" in raw_stk and raw_stk["custom_dir"] is not None:
            stk["custom_dir"] = str(raw_stk["custom_dir"]).strip()

    return base


def get_ai_config(raw_ai_cfg: Optional[Dict[str, Any]], *, mask_keys: bool = True) -> Dict[str, Any]:
    """Return normalized AI config with preset catalogs; masks API keys when mask_keys=True."""
    cfg = _normalize_raw_config(raw_ai_cfg)
    for sec_name in ("llm", "image"):
        sec = cfg[sec_name]
        raw_key = str(sec.get("api_key") or "").strip()
        sec["has_key"] = bool(raw_key)
        if mask_keys:
            sec["api_key"] = mask_api_key(raw_key)
    try:
        from . import ai_stickers as astk

        cdir = str((cfg.get("stickers") or {}).get("custom_dir") or "").strip()
        cfg["stickers"]["custom_count"] = len(astk.scan_custom_sticker_dir(cdir)) if cdir else 0
        cfg["stickers"]["official_count"] = len(astk.OFFICIAL_FRIENDLY_STICKERS)
    except Exception:
        cfg["stickers"]["custom_count"] = 0
        cfg["stickers"]["official_count"] = 28
    cfg["llm_presets"] = copy.deepcopy(LLM_PRESETS)
    cfg["image_presets"] = copy.deepcopy(IMAGE_PRESETS)
    return cfg


def merge_ai_config(existing: Optional[Dict[str, Any]], patch: Dict[str, Any]) -> Dict[str, Any]:
    """Safely merge partial config updates without accidentally wiping saved plaintext API keys."""
    cur = _normalize_raw_config(existing)
    if not isinstance(patch, dict):
        return cur

    def _merge_key(sec_cur: Dict[str, Any], sec_patch: Dict[str, Any]) -> None:
        if bool(sec_patch.get("clear_key")):
            sec_cur["api_key"] = ""
            return
        if "api_key" not in sec_patch or sec_patch["api_key"] is None:
            return
        candidate = str(sec_patch["api_key"]).strip()
        if not candidate or candidate == "__KEEP__" or "****" in candidate:
            return
        sec_cur["api_key"] = candidate

    llm_patch = patch.get("llm")
    if isinstance(llm_patch, dict):
        llm = cur["llm"]
        for k in ("preset", "base_url", "model"):
            if k in llm_patch and llm_patch[k] is not None:
                llm[k] = str(llm_patch[k]).strip()
        if "temperature" in llm_patch and llm_patch["temperature"] is not None:
            try:
                llm["temperature"] = max(0.0, min(2.0, float(llm_patch["temperature"])))
            except Exception:
                pass
        if "max_tokens" in llm_patch and llm_patch["max_tokens"] is not None:
            try:
                llm["max_tokens"] = max(64, min(32768, int(llm_patch["max_tokens"])))
            except Exception:
                pass
        if "use_proxy" in llm_patch and llm_patch["use_proxy"] is not None:
            llm["use_proxy"] = _normalize_proxy_mode(llm_patch["use_proxy"])
        _merge_key(llm, llm_patch)

    img_patch = patch.get("image")
    if isinstance(img_patch, dict):
        img = cur["image"]
        if "enabled" in img_patch and img_patch["enabled"] is not None:
            img["enabled"] = bool(img_patch["enabled"])
        for k in ("preset", "base_url", "model", "size"):
            if k in img_patch and img_patch[k] is not None:
                img[k] = str(img_patch[k]).strip()
        if "protocol" in img_patch and img_patch["protocol"] is not None:
            img["protocol"] = _normalize_image_protocol(img_patch["protocol"])
        if "use_proxy" in img_patch and img_patch["use_proxy"] is not None:
            img["use_proxy"] = _normalize_proxy_mode(img_patch["use_proxy"])
        _merge_key(img, img_patch)

    stk_patch = patch.get("stickers")
    if isinstance(stk_patch, dict):
        stk = cur["stickers"]
        if "enabled" in stk_patch and stk_patch["enabled"] is not None:
            stk["enabled"] = bool(stk_patch["enabled"])
        if "source" in stk_patch and stk_patch["source"] is not None:
            s_val = str(stk_patch["source"]).strip().lower()
            stk["source"] = s_val if s_val in ("auto", "official", "custom") else "auto"
        if "custom_dir" in stk_patch and stk_patch["custom_dir"] is not None:
            stk["custom_dir"] = str(stk_patch["custom_dir"]).strip()

    return cur


# ---------------------------------------------------------------------------
# Smart Proxy & HTTP Helpers
# ---------------------------------------------------------------------------
def _is_local_or_lan_host(hostname: Optional[str]) -> bool:
    if not hostname:
        return False
    h = hostname.strip().lower().strip("[]")
    if h in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        return True
    try:
        ip = ipaddress.ip_address(h)
        if ip.is_loopback or ip.is_private or ip.is_link_local:
            return True
    except ValueError:
        pass
    if h.startswith(("127.", "192.168.", "10.")):
        return True
    if h.startswith("172."):
        parts = h.split(".")
        if len(parts) >= 2 and parts[1].isdigit() and 16 <= int(parts[1]) <= 31:
            return True
    return False


def _read_windows_system_proxies() -> Dict[str, str]:
    """Read Windows Internet Settings proxy (supports `host:port` and `http=...;https=...`)."""
    if os.name != "nt" or winreg is None:
        return {}
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ) as key:
            enable, _ = winreg.QueryValueEx(key, "ProxyEnable")
            if not int(enable or 0):
                return {}
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
            raw = str(server or "").strip()
            if not raw:
                return {}
    except Exception:
        return {}

    proxies: Dict[str, str] = {}
    if "=" in raw:
        for seg in raw.split(";"):
            seg = seg.strip()
            if "=" not in seg:
                continue
            scheme, addr = seg.split("=", 1)
            scheme = scheme.strip().lower()
            addr = addr.strip()
            if scheme in ("http", "https") and addr:
                if "://" not in addr:
                    addr = f"http://{addr}"
                proxies[scheme] = addr
        if "http" in proxies and "https" not in proxies:
            proxies["https"] = proxies["http"]
        elif "https" in proxies and "http" not in proxies:
            proxies["http"] = proxies["https"]
    else:
        addr = raw if "://" in raw else f"http://{raw}"
        if not addr.lower().startswith("socks"):
            proxies["http"] = addr
            proxies["https"] = addr
    return proxies


def _read_env_proxies() -> Dict[str, str]:
    proxies: Dict[str, str] = {}
    hp = os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy") or ""
    hsp = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or ""
    if hp.strip():
        proxies["http"] = hp.strip() if "://" in hp else f"http://{hp.strip()}"
    if hsp.strip():
        proxies["https"] = hsp.strip() if "://" in hsp else f"http://{hsp.strip()}"
    if "https" in proxies and "http" not in proxies:
        proxies["http"] = proxies["https"]
    elif "http" in proxies and "https" not in proxies:
        proxies["https"] = proxies["http"]
    return proxies


def _build_opener(url: str, use_proxy: str = "auto") -> urllib.request.OpenerDirector:
    """Build a urllib opener with smart local/LAN bypass and Windows registry proxy detection."""
    parsed = urllib.parse.urlparse(url)
    mode = _normalize_proxy_mode(use_proxy)
    ssl_ctx = ssl.create_default_context()
    https_handler = urllib.request.HTTPSHandler(context=ssl_ctx)

    if _is_local_or_lan_host(parsed.hostname) or mode == "direct":
        return urllib.request.build_opener(urllib.request.ProxyHandler({}), https_handler)

    proxies = _read_windows_system_proxies()
    if not proxies:
        proxies = _read_env_proxies()
    if proxies:
        return urllib.request.build_opener(urllib.request.ProxyHandler(proxies), https_handler)
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), https_handler)


def _extract_error_detail(body_text: str) -> str:
    txt = (body_text or "").strip()
    if not txt:
        return ""
    try:
        obj = json.loads(txt)
        if isinstance(obj, dict):
            err = obj.get("error")
            if isinstance(err, dict):
                msg = err.get("message") or err.get("status") or err.get("code")
                if msg:
                    return str(msg)[:300]
            elif isinstance(err, str) and err.strip():
                return err.strip()[:300]
            for k in ("message", "detail", "msg"):
                if obj.get(k):
                    return str(obj[k])[:300]
    except Exception:
        pass
    return re.sub(r"\s+", " ", txt)[:240]


def _format_http_error(code: int, body_text: str, url: str) -> str:
    detail = _extract_error_detail(body_text)
    if code == 401:
        hint = "API Key 无效、未填写或已过期 (HTTP 401)"
    elif code == 403:
        hint = "接口访问被拒绝，请检查密钥权限、模型权限或代理地区 (HTTP 403)"
    elif code == 404:
        hint = "接口地址或模型名称不存在，请检查 Base URL 与模型 ID (HTTP 404)"
    elif code == 429:
        hint = "请求频率超限或账户余额/额度不足 (HTTP 429)"
    elif code in (500, 502, 503, 504):
        hint = f"上游模型服务暂时不可用或网关超时 (HTTP {code})"
    else:
        hint = f"上游接口返回错误 (HTTP {code})"
    return f"{hint}：{detail}" if detail else hint


def _http_request_bytes(
    url: str,
    *,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    body: Optional[bytes] = None,
    use_proxy: str = "auto",
    timeout: int = 30,
) -> Tuple[int, Dict[str, str], bytes]:
    req_headers = {"User-Agent": "SeerSkinStudio/2.1"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
    opener = _build_opener(url, use_proxy=use_proxy)
    try:
        with opener.open(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200))
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return status, resp_headers, resp.read()
    except urllib.error.HTTPError as e:
        raw_err = b""
        try:
            raw_err = e.read()
        except Exception:
            pass
        err_txt = raw_err.decode("utf-8", errors="replace")
        raise AIProviderError(_format_http_error(int(e.code), err_txt, url)) from e
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", e)
        raise AIProviderError(f"无法连接到 AI 服务（{url}）：{reason}") from e
    except TimeoutError as e:
        raise AIProviderError(f"请求 AI 服务超时（>{timeout}s），请检查网络或代理设置") from e
    except Exception as e:
        raise AIProviderError(f"请求 AI 服务失败：{e}") from e


def _http_json(
    url: str,
    *,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    payload: Optional[Dict[str, Any]] = None,
    use_proxy: str = "auto",
    timeout: int = 60,
) -> Any:
    req_headers = dict(headers or {})
    body: Optional[bytes] = None
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
    _, _, raw = _http_request_bytes(
        url,
        method=method,
        headers=req_headers,
        body=body,
        use_proxy=use_proxy,
        timeout=timeout,
    )
    txt = raw.decode("utf-8", errors="replace").strip()
    if not txt:
        return {}
    try:
        return json.loads(txt)
    except Exception as e:
        raise AIProviderError(f"接口返回了非 JSON 内容：{txt[:200]}") from e


def _clean_base_url(base_url: str) -> str:
    u = str(base_url or "").strip().rstrip("/")
    if not u:
        raise AIProviderError("请先填写 API Base URL")
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    return u


def _is_gemini_native_url(base_url: str, protocol: str = "auto") -> bool:
    p = _normalize_image_protocol(protocol)
    if p == "gemini_native":
        return True
    if p in ("openai_images", "openai_chat_image"):
        return False
    low = str(base_url or "").lower()
    return ("generativelanguage.googleapis.com" in low) and ("/openai" not in low)


def _normalize_gemini_base(base_url: str) -> str:
    u = _clean_base_url(base_url)
    low = u.lower()
    if not (low.endswith("/v1beta") or low.endswith("/v1")):
        if "/v1beta/" not in low and "/v1/" not in low:
            u = f"{u}/v1beta"
    return u


# ---------------------------------------------------------------------------
# Live Model Discovery
# ---------------------------------------------------------------------------
def _score_and_sort_models(role: str, raw_models: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: set[str] = set()
    scored: List[Tuple[int, str, Dict[str, Any]]] = []
    role_l = str(role or "llm").strip().lower()

    for m in raw_models:
        mid = str(m.get("id") or "").strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        low = mid.lower()
        name = str(m.get("name") or mid).strip()
        extra_methods = [str(x).lower() for x in (m.get("methods") or [])]

        recommended = False
        tag = ""
        rank = 2

        if role_l == "image":
            if any(tok in low for tok in _IMAGE_RECOMMENDED_TOKENS) or "predict" in extra_methods:
                recommended = True
                tag = "生图推荐"
                rank = 0
            elif "gemini" in low and ("flash" in low or "pro" in low):
                rank = 1
                tag = "多模态"
            elif any(tok in low for tok in ("embedding", "whisper", "tts", "moderation", "rerank")):
                rank = 4
        else:
            is_noise = any(tok in low for tok in _LLM_NOISE_TOKENS)
            if is_noise:
                rank = 4
                tag = "非对话"
            elif any(tok in low for tok in _LLM_RECOMMENDED_TOKENS):
                recommended = True
                tag = "推荐"
                rank = 0
            else:
                rank = 2

        scored.append(
            (
                rank,
                low,
                {
                    "id": mid,
                    "name": name,
                    "recommended": recommended,
                    "tag": tag,
                },
            )
        )

    scored.sort(key=lambda x: (x[0], x[1]))
    return [item[2] for item in scored]


def fetch_models(
    role: str,
    base_url: str,
    api_key: str,
    *,
    protocol: str = "auto",
    use_proxy: str = "auto",
    timeout: int = 20,
) -> Dict[str, Any]:
    """Fetch available models in real time from either Gemini Native or OpenAI-compatible endpoints."""
    key = str(api_key or "").strip()
    is_gemini = _is_gemini_native_url(base_url, protocol=protocol)
    raw_models: List[Dict[str, Any]] = []
    used_url = ""

    if is_gemini:
        ep = _normalize_gemini_base(base_url)
        if not key:
            raise AIProviderError("Gemini 原生接口需要填写 API Key 后才能拉取模型列表")
        used_url = f"{ep}/models?key={urllib.parse.quote(key, safe='')}&pageSize=200"
        data = _http_json(used_url, method="GET", use_proxy=use_proxy, timeout=timeout)
        items = data.get("models") if isinstance(data, dict) else []
        for it in items or []:
            if not isinstance(it, dict):
                continue
            mid = str(it.get("name") or "").strip()
            if mid.startswith("models/"):
                mid = mid[len("models/") :]
            if not mid:
                continue
            raw_models.append(
                {
                    "id": mid,
                    "name": str(it.get("displayName") or mid).strip(),
                    "methods": it.get("supportedGenerationMethods") or [],
                }
            )
        # Mask key in returned endpoint for safety
        used_url = f"{ep}/models?pageSize=200"
    else:
        ep = _clean_base_url(base_url)
        # If user pasted full /chat/completions or /images/generations, strip suffix
        for suffix in ("/chat/completions", "/images/generations", "/images/edits", "/models"):
            if ep.lower().endswith(suffix):
                ep = ep[: -len(suffix)]
        headers: Dict[str, str] = {}
        if key:
            headers["Authorization"] = f"Bearer {key}"

        candidates = [f"{ep}/models"]
        if "/v1" not in ep.lower():
            candidates.append(f"{ep}/v1/models")

        data = None
        last_err: Optional[Exception] = None
        for idx, cand in enumerate(candidates):
            try:
                data = _http_json(cand, method="GET", headers=headers, use_proxy=use_proxy, timeout=timeout)
                used_url = cand
                break
            except AIProviderError as e:
                last_err = e
                if idx == 0 and len(candidates) > 1 and "404" in str(e):
                    continue
                raise
        if data is None and last_err is not None:
            raise last_err

        items_list: List[Any] = []
        if isinstance(data, dict):
            if isinstance(data.get("data"), list):
                items_list = data["data"]
            elif isinstance(data.get("models"), list):
                items_list = data["models"]
        elif isinstance(data, list):
            items_list = data

        for it in items_list:
            if isinstance(it, str):
                raw_models.append({"id": it, "name": it})
            elif isinstance(it, dict):
                mid = str(it.get("id") or it.get("name") or it.get("model") or "").strip()
                if mid:
                    raw_models.append(
                        {
                            "id": mid,
                            "name": str(it.get("name") or it.get("display_name") or mid).strip(),
                        }
                    )

    models = _score_and_sort_models(role, raw_models)
    return {
        "ok": True,
        "models": models,
        "count": len(models),
        "endpoint": used_url,
    }


# ---------------------------------------------------------------------------
# LLM Chat Completions (OpenAI-Compatible + Tool Calling)
# ---------------------------------------------------------------------------
def _resolve_chat_endpoint(base_url: str) -> str:
    ep = _clean_base_url(base_url)
    if ep.lower().endswith("/chat/completions"):
        return ep
    return f"{ep}/chat/completions"


def _extract_text_from_content(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for p in content:
            if isinstance(p, str):
                parts.append(p)
            elif isinstance(p, dict):
                if p.get("type") == "text" and p.get("text"):
                    parts.append(str(p["text"]))
                elif "text" in p and isinstance(p["text"], str):
                    parts.append(p["text"])
        return "\n".join(parts)
    return str(content)


def call_llm_chat(
    llm_cfg: Dict[str, Any],
    messages: List[Dict[str, Any]],
    tools: Optional[List[Dict[str, Any]]] = None,
    *,
    timeout: int = 90,
) -> Dict[str, Any]:
    """Call OpenAI-compatible /chat/completions with optional tool-calling schema."""
    sec = llm_cfg.get("llm") if isinstance(llm_cfg, dict) and "llm" in llm_cfg else (llm_cfg or {})
    base_url = str(sec.get("base_url") or "").strip()
    api_key = str(sec.get("api_key") or "").strip()
    model = str(sec.get("model") or "").strip()
    use_proxy = _normalize_proxy_mode(sec.get("use_proxy"))
    if not base_url:
        raise AIProviderError("请先配置对话模型的 Base URL")
    if not model:
        raise AIProviderError("请先选择或填写对话模型名称")

    url = _resolve_chat_endpoint(base_url)
    headers: Dict[str, str] = {"Content-Type": "application/json; charset=utf-8"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload: Dict[str, Any] = {
        "model": model,
        "messages": messages,
    }
    if sec.get("temperature") is not None:
        try:
            payload["temperature"] = float(sec["temperature"])
        except Exception:
            pass
    if sec.get("max_tokens") is not None:
        try:
            payload["max_tokens"] = int(sec["max_tokens"])
        except Exception:
            pass
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    data = _http_json(url, method="POST", headers=headers, payload=payload, use_proxy=use_proxy, timeout=timeout)
    if not isinstance(data, dict):
        raise AIProviderError("模型返回格式异常（非 JSON 对象）")

    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        if data.get("error"):
            raise AIProviderError(_extract_error_detail(json.dumps(data, ensure_ascii=False)))
        raise AIProviderError("模型未返回有效回复（choices 为空）")

    choice0 = choices[0] if isinstance(choices[0], dict) else {}
    msg = choice0.get("message") if isinstance(choice0.get("message"), dict) else {}
    content = _extract_text_from_content(msg.get("content"))

    parsed_tool_calls: List[Dict[str, Any]] = []
    raw_tool_calls = msg.get("tool_calls") or []
    if isinstance(raw_tool_calls, list):
        for tc in raw_tool_calls:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
            fn_name = str(fn.get("name") or "").strip()
            raw_args = fn.get("arguments")
            parsed_args: Dict[str, Any] = {}
            parse_error = ""
            if isinstance(raw_args, dict):
                parsed_args = raw_args
                raw_args_str = json.dumps(raw_args, ensure_ascii=False)
            else:
                raw_args_str = str(raw_args or "").strip()
                if raw_args_str:
                    try:
                        loaded = json.loads(raw_args_str)
                        if isinstance(loaded, dict):
                            parsed_args = loaded
                        else:
                            parse_error = "工具参数非 JSON 对象"
                    except Exception as ex:
                        parse_error = f"JSON 解析失败: {ex}"
            parsed_tool_calls.append(
                {
                    "id": str(tc.get("id") or f"call_{uuid.uuid4().hex[:10]}"),
                    "type": str(tc.get("type") or "function"),
                    "name": fn_name,
                    "arguments": parsed_args,
                    "raw_arguments": raw_args_str,
                    "parse_error": parse_error,
                }
            )

    return {
        "content": content,
        "tool_calls": parsed_tool_calls,
        "raw_tool_calls": raw_tool_calls if isinstance(raw_tool_calls, list) else [],
        "raw_message": msg,
        "finish_reason": str(choice0.get("finish_reason") or ""),
        "usage": data.get("usage") if isinstance(data.get("usage"), dict) else {},
        "model": str(data.get("model") or model),
    }


# ---------------------------------------------------------------------------
# Connectivity Test
# ---------------------------------------------------------------------------
def test_connection(role: str, cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Verify connectivity for LLM (lightweight chat ping) or Image (model list check without burning quota)."""
    role_l = str(role or "llm").strip().lower()
    t0 = time.perf_counter()

    if role_l == "llm":
        sec = dict(cfg.get("llm") if isinstance(cfg, dict) and "llm" in cfg else (cfg or {}))
        sec["max_tokens"] = 16
        sec["temperature"] = 0.0
        res = call_llm_chat(
            sec,
            [{"role": "user", "content": "只回复OK"}],
            tools=None,
            timeout=30,
        )
        ms = int(round((time.perf_counter() - t0) * 1000))
        reply = (res.get("content") or "").strip()[:60]
        return {
            "ok": True,
            "role": "llm",
            "model": res.get("model") or sec.get("model") or "",
            "latency_ms": ms,
            "reply": reply or "OK",
            "message": f"对话模型连通成功（{ms} ms），回复：{reply or 'OK'}",
        }

    if role_l == "image":
        sec = dict(cfg.get("image") if isinstance(cfg, dict) and "image" in cfg else (cfg or {}))
        base_url = _clean_base_url(str(sec.get("base_url") or ""))
        api_key = str(sec.get("api_key") or "").strip()
        model = str(sec.get("model") or "").strip()
        protocol = _normalize_image_protocol(sec.get("protocol"))
        use_proxy = _normalize_proxy_mode(sec.get("use_proxy"))
        if not model:
            raise AIProviderError("请先选择或填写生图模型名称")
        try:
            mres = fetch_models(
                "image",
                base_url,
                api_key,
                protocol=protocol,
                use_proxy=use_proxy,
                timeout=20,
            )
            ms = int(round((time.perf_counter() - t0) * 1000))
            ids = {str(m.get("id") or "") for m in (mres.get("models") or [])}
            matched = model in ids or any(model.lower() == x.lower() for x in ids)
            msg = (
                f"生图接口连通成功（{ms} ms），已命中模型 {model}（共检测到 {len(ids)} 个模型，未消耗生图额度）"
                if matched
                else f"生图接口连通成功（{ms} ms，共 {len(ids)} 个模型），列表中未直接看到 {model}，仍可尝试调用"
            )
            return {
                "ok": True,
                "role": "image",
                "model": model,
                "latency_ms": ms,
                "model_found": matched,
                "model_count": len(ids),
                "message": msg,
            }
        except AIProviderError as e:
            ms = int(round((time.perf_counter() - t0) * 1000))
            if "404" in str(e):
                return {
                    "ok": True,
                    "role": "image",
                    "model": model,
                    "latency_ms": ms,
                    "model_found": None,
                    "model_count": 0,
                    "message": "接口未暴露 /models，配置格式已通过校验，可在对话中直接发起生图验证",
                }
            raise

    raise AIProviderError(f"不支持的测试角色：{role}")


# ---------------------------------------------------------------------------
# Multi-Protocol Image Generation & Editing + Clean Corner-BFS Background Removal
# ---------------------------------------------------------------------------
def _detect_image_protocol(base_url: str, model: str, protocol: str) -> str:
    p = _normalize_image_protocol(protocol)
    if p != "auto":
        return p
    low_u = str(base_url or "").lower()
    low_m = str(model or "").lower()
    if "generativelanguage.googleapis.com" in low_u and "/openai" not in low_u:
        return "gemini_native"
    if "openrouter.ai" in low_u:
        return "openai_chat_image"
    if "gemini" in low_m and ("image" in low_m or "flash" in low_m or "pro" in low_m):
        return "openai_chat_image"
    return "openai_images"


def _encode_multipart_formdata(
    fields: List[Tuple[str, str]],
    files: List[Tuple[str, str, str, bytes]],
) -> Tuple[str, bytes]:
    boundary = f"----SeerSkinBoundary{uuid.uuid4().hex}"
    chunks: List[bytes] = []
    for name, val in fields:
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        chunks.append(str(val).encode("utf-8"))
        chunks.append(b"\r\n")
    for name, filename, mime, data in files:
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(
            f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'.encode("utf-8")
        )
        chunks.append(f"Content-Type: {mime}\r\n\r\n".encode("ascii"))
        chunks.append(data)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("ascii"))
    return f"multipart/form-data; boundary={boundary}", b"".join(chunks)


def _load_ref_image_png_bytes(ref_image_path: str) -> Tuple[bytes, str]:
    if not os.path.isfile(ref_image_path):
        raise AIProviderError(f"参考图片不存在：{ref_image_path}")
    try:
        with Image.open(ref_image_path) as im0:
            im = im0.convert("RGBA")
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            return buf.getvalue(), "image/png"
    except Exception as e:
        raise AIProviderError(f"读取参考图片失败：{e}") from e


def _gen_image_gemini_native(
    base_url: str,
    api_key: str,
    model: str,
    prompt: str,
    *,
    ref_image_path: str,
    use_proxy: str,
    timeout: int,
) -> bytes:
    if not api_key:
        raise AIProviderError("Gemini 原生生图需要填写 API Key")
    ep = _normalize_gemini_base(base_url)
    clean_model = model[len("models/") :] if model.startswith("models/") else model
    url = f"{ep}/models/{urllib.parse.quote(clean_model, safe='')}:generateContent?key={urllib.parse.quote(api_key, safe='')}"

    parts: List[Dict[str, Any]] = []
    if ref_image_path:
        png_b, mime = _load_ref_image_png_bytes(ref_image_path)
        parts.append(
            {
                "inlineData": {
                    "mimeType": mime,
                    "data": base64.b64encode(png_b).decode("ascii"),
                }
            }
        )
    parts.append({"text": prompt})

    payload = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "responseModalities": ["IMAGE", "TEXT"],
        },
    }
    data = _http_json(url, method="POST", payload=payload, use_proxy=use_proxy, timeout=timeout)
    if not isinstance(data, dict):
        raise AIProviderError("Gemini 生图返回格式异常")

    for cand in data.get("candidates") or []:
        if not isinstance(cand, dict):
            continue
        content = cand.get("content") or {}
        for part in content.get("parts") or []:
            if not isinstance(part, dict):
                continue
            inline = part.get("inlineData") or part.get("inline_data")
            if isinstance(inline, dict) and inline.get("data"):
                try:
                    return base64.b64decode(inline["data"])
                except Exception as e:
                    raise AIProviderError(f"解析 Gemini 返回图片数据失败：{e}") from e

    # Surface text rejection if any
    texts: List[str] = []
    for cand in data.get("candidates") or []:
        for part in ((cand.get("content") or {}).get("parts") or []):
            if isinstance(part, dict) and part.get("text"):
                texts.append(str(part["text"]))
    extra = f"（模型说明：{' '.join(texts)[:180]}）" if texts else ""
    raise AIProviderError(f"Gemini 未返回图片内容，请检查模型是否支持生图或调整描述词{extra}")


def _extract_openai_image_item(item: Dict[str, Any], *, use_proxy: str, timeout: int) -> bytes:
    b64 = item.get("b64_json")
    if isinstance(b64, str) and b64.strip():
        s = b64.strip()
        if "," in s and s.lower().startswith("data:"):
            s = s.split(",", 1)[1]
        return base64.b64decode(s)
    url = item.get("url")
    if isinstance(url, str) and url.strip():
        _, _, raw = _http_request_bytes(url.strip(), method="GET", use_proxy=use_proxy, timeout=timeout)
        return raw
    raise AIProviderError("生图接口返回中未包含 b64_json 或图片 url")


def _gen_image_openai_images(
    base_url: str,
    api_key: str,
    model: str,
    prompt: str,
    *,
    ref_image_path: str,
    size: str,
    use_proxy: str,
    timeout: int,
) -> bytes:
    ep = _clean_base_url(base_url)
    for suffix in ("/images/generations", "/images/edits", "/chat/completions"):
        if ep.lower().endswith(suffix):
            ep = ep[: -len(suffix)]

    auth_headers: Dict[str, str] = {}
    if api_key:
        auth_headers["Authorization"] = f"Bearer {api_key}"

    if ref_image_path:
        url = f"{ep}/images/edits"
        png_b, mime = _load_ref_image_png_bytes(ref_image_path)
        fields: List[Tuple[str, str]] = [
            ("model", model),
            ("prompt", prompt),
            ("n", "1"),
        ]
        if size:
            fields.append(("size", size))
        ctype, body = _encode_multipart_formdata(
            fields,
            [("image", "reference.png", mime, png_b)],
        )
        headers = {**auth_headers, "Content-Type": ctype}
        try:
            _, _, raw = _http_request_bytes(
                url,
                method="POST",
                headers=headers,
                body=body,
                use_proxy=use_proxy,
                timeout=timeout,
            )
            data = json.loads(raw.decode("utf-8", errors="replace"))
        except AIProviderError as e:
            if "404" in str(e) or "405" in str(e):
                raise AIProviderError(
                    "当前生图服务商不支持 /images/edits 参考图编辑接口，建议在设置中切换为 Google Gemini 原生生图或支持改图的多模态模型"
                ) from e
            raise
    else:
        url = f"{ep}/images/generations"
        payload: Dict[str, Any] = {
            "model": model,
            "prompt": prompt,
            "n": 1,
        }
        if size:
            payload["size"] = size
        low_m = model.lower()
        want_b64 = not (low_m.startswith("gpt-image") or "flux" in low_m or "kolors" in low_m)
        if want_b64:
            payload["response_format"] = "b64_json"
        try:
            data = _http_json(url, method="POST", headers=auth_headers, payload=payload, use_proxy=use_proxy, timeout=timeout)
        except AIProviderError as e:
            if "response_format" in payload and "400" in str(e):
                payload.pop("response_format", None)
                data = _http_json(
                    url, method="POST", headers=auth_headers, payload=payload, use_proxy=use_proxy, timeout=timeout
                )
            else:
                raise

    if not isinstance(data, dict):
        raise AIProviderError("OpenAI Images 返回格式异常")
    items = data.get("data")
    if isinstance(items, list) and items and isinstance(items[0], dict):
        return _extract_openai_image_item(items[0], use_proxy=use_proxy, timeout=timeout)
    if isinstance(data.get("images"), list) and data["images"]:
        first = data["images"][0]
        if isinstance(first, dict):
            return _extract_openai_image_item(first, use_proxy=use_proxy, timeout=timeout)
    raise AIProviderError("生图接口未返回有效图片数据")


_DATA_URI_RE = re.compile(r"data:image/[a-zA-Z0-9.+-]+;base64,([A-Za-z0-9+/=\r\n]+)")
_MD_IMG_URL_RE = re.compile(r"!\[[^\]]*\]\((https?://[^\s)]+)\)")
_RAW_IMG_URL_RE = re.compile(r"(https?://[^\s\"'<>]+\.(?:png|jpg|jpeg|webp)(?:\?[^\s\"'<>]*)?)", re.I)


def _extract_image_from_chat_response(data: Dict[str, Any], *, use_proxy: str, timeout: int) -> bytes:
    choices = data.get("choices") or []
    msg = (choices[0].get("message") or {}) if choices and isinstance(choices[0], dict) else {}

    # 1. OpenRouter / Gemini-via-OpenAI `message.images` array
    for img_item in msg.get("images") or []:
        if isinstance(img_item, dict):
            u = img_item.get("url") or (img_item.get("image_url") or {}).get("url")
            if isinstance(u, str):
                m = _DATA_URI_RE.search(u)
                if m:
                    return base64.b64decode(m.group(1))
                if u.startswith(("http://", "https://")):
                    _, _, raw = _http_request_bytes(u, method="GET", use_proxy=use_proxy, timeout=timeout)
                    return raw
            if img_item.get("b64_json"):
                return base64.b64decode(img_item["b64_json"])

    # 2. Content parts array
    content = msg.get("content")
    if isinstance(content, list):
        for part in content:
            if not isinstance(part, dict):
                continue
            iu = part.get("image_url")
            u = iu.get("url") if isinstance(iu, dict) else (iu if isinstance(iu, str) else "")
            if u:
                m = _DATA_URI_RE.search(u)
                if m:
                    return base64.b64decode(m.group(1))
                if u.startswith(("http://", "https://")):
                    _, _, raw = _http_request_bytes(u, method="GET", use_proxy=use_proxy, timeout=timeout)
                    return raw
            inline = part.get("inline_data") or part.get("inlineData")
            if isinstance(inline, dict) and inline.get("data"):
                return base64.b64decode(inline["data"])

    # 3. Text content containing data URI or markdown/raw image URL
    txt = _extract_text_from_content(content)
    m_b64 = _DATA_URI_RE.search(txt)
    if m_b64:
        return base64.b64decode(re.sub(r"\s+", "", m_b64.group(1)))
    m_md = _MD_IMG_URL_RE.search(txt)
    if m_md:
        _, _, raw = _http_request_bytes(m_md.group(1), method="GET", use_proxy=use_proxy, timeout=timeout)
        return raw
    m_raw = _RAW_IMG_URL_RE.search(txt)
    if m_raw:
        _, _, raw = _http_request_bytes(m_raw.group(1), method="GET", use_proxy=use_proxy, timeout=timeout)
        return raw

    hint = f"（模型回复：{txt[:180]}）" if txt else ""
    raise AIProviderError(f"对话生图接口未返回可解析的图片{hint}")


def _gen_image_openai_chat(
    base_url: str,
    api_key: str,
    model: str,
    prompt: str,
    *,
    ref_image_path: str,
    use_proxy: str,
    timeout: int,
) -> bytes:
    url = _resolve_chat_endpoint(base_url)
    headers: Dict[str, str] = {"Content-Type": "application/json; charset=utf-8"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    if ref_image_path:
        png_b, mime = _load_ref_image_png_bytes(ref_image_path)
        data_uri = f"data:{mime};base64,{base64.b64encode(png_b).decode('ascii')}"
        user_content: Any = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": data_uri}},
        ]
    else:
        user_content = prompt

    payload: Dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": user_content}],
    }
    if "openrouter.ai" in url.lower():
        payload["modalities"] = ["image", "text"]

    try:
        data = _http_json(url, method="POST", headers=headers, payload=payload, use_proxy=use_proxy, timeout=timeout)
    except AIProviderError as e:
        if "modalities" in payload and "400" in str(e):
            payload.pop("modalities", None)
            data = _http_json(url, method="POST", headers=headers, payload=payload, use_proxy=use_proxy, timeout=timeout)
        else:
            raise
    if not isinstance(data, dict):
        raise AIProviderError("对话生图接口返回格式异常")
    return _extract_image_from_chat_response(data, use_proxy=use_proxy, timeout=timeout)


def _remove_bg_corner_bfs(im: Image.Image, tolerance: int = 34) -> Image.Image:
    """Clean corner-seeded BFS background removal with 1px soft edge feathering.

    Never touches enclosed interior pixels; skips if image is already substantially transparent.
    """
    rgba = im.convert("RGBA")
    w, h = rgba.size
    if w < 4 or h < 4:
        return rgba

    px = bytearray(rgba.tobytes("raw", "RGBA"))
    total = w * h

    # If >15% of pixels are already transparent, preserve existing alpha channel
    trans_cnt = 0
    for i in range(3, len(px), 4):
        if px[i] < 16:
            trans_cnt += 1
    if trans_cnt > total * 0.15:
        return rgba

    def _rgb_at(x: int, y: int) -> Tuple[int, int, int]:
        idx = (y * w + x) * 4
        return px[idx], px[idx + 1], px[idx + 2]

    # Sample the 4 corners + edge midpoints to determine dominant border background color
    sample_pts = [
        (0, 0),
        (w - 1, 0),
        (0, h - 1),
        (w - 1, h - 1),
        (w // 2, 0),
        (w // 2, h - 1),
        (0, h // 2),
        (w - 1, h // 2),
    ]
    samples = [_rgb_at(x, y) for x, y in sample_pts]

    # Pick the sample with the most neighbors within tolerance as seed background color
    best_bg = samples[0]
    best_hits = -1
    for c in samples:
        hits = sum(
            1
            for o in samples
            if max(abs(c[0] - o[0]), abs(c[1] - o[1]), abs(c[2] - o[2])) <= tolerance
        )
        if hits > best_hits:
            best_hits = hits
            best_bg = c

    # Require at least 3 border samples to agree so textured/scenic images aren't damaged
    if best_hits < 3:
        return rgba

    br, bg, bb = best_bg
    tol_sq = tolerance * tolerance * 3
    feather_tol_sq = int((tolerance * 1.65) ** 2 * 3)

    visited = bytearray(total)
    bg_mask = bytearray(total)
    q: deque[Tuple[int, int]] = deque()

    def _dist_sq(x: int, y: int) -> int:
        idx = (y * w + x) * 4
        dr = px[idx] - br
        dg = px[idx + 1] - bg
        db = px[idx + 2] - bb
        return dr * dr + dg * dg + db * db

    # Seed from all 4 outer borders that match the background color
    for x in range(w):
        for y in (0, h - 1):
            p = y * w + x
            if not visited[p] and _dist_sq(x, y) <= tol_sq:
                visited[p] = 1
                bg_mask[p] = 1
                q.append((x, y))
    for y in range(1, h - 1):
        for x in (0, w - 1):
            p = y * w + x
            if not visited[p] and _dist_sq(x, y) <= tol_sq:
                visited[p] = 1
                bg_mask[p] = 1
                q.append((x, y))

    while q:
        cx, cy = q.popleft()
        for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
            if 0 <= nx < w and 0 <= ny < h:
                np = ny * w + nx
                if not visited[np]:
                    visited[np] = 1
                    if _dist_sq(nx, ny) <= tol_sq:
                        bg_mask[np] = 1
                        q.append((nx, ny))

    # Zero out background alpha and apply 1px soft feathering on direct neighbors
    for y in range(h):
        row = y * w
        for x in range(w):
            p = row + x
            if bg_mask[p]:
                px[p * 4 + 3] = 0
                continue
            # Check if 4-neighbor is background for gentle edge smoothing
            touches_bg = (
                (x > 0 and bg_mask[p - 1])
                or (x + 1 < w and bg_mask[p + 1])
                or (y > 0 and bg_mask[p - w])
                or (y + 1 < h and bg_mask[p + w])
            )
            if touches_bg:
                dsq = _dist_sq(x, y)
                if dsq < feather_tol_sq:
                    ratio = max(0.0, min(1.0, (dsq - tol_sq) / max(1.0, float(feather_tol_sq - tol_sq))))
                    orig_a = px[p * 4 + 3]
                    px[p * 4 + 3] = int(round(orig_a * (0.25 + 0.75 * ratio)))

    return Image.frombytes("RGBA", (w, h), bytes(px))


def call_image_gen(
    img_cfg: Dict[str, Any],
    prompt: str,
    *,
    ref_image_path: str = "",
    size: str = "",
    remove_bg: bool = False,
    out_dir: str = "",
    timeout: int = 120,
) -> Dict[str, Any]:
    """Generate or edit an image using configured provider and save RGBA PNG locally."""
    sec = img_cfg.get("image") if isinstance(img_cfg, dict) and "image" in img_cfg else (img_cfg or {})
    clean_prompt = str(prompt or "").strip()
    if not clean_prompt:
        raise AIProviderError("生图提示词 (prompt) 不能为空")

    base_url = str(sec.get("base_url") or "").strip()
    api_key = str(sec.get("api_key") or "").strip()
    model = str(sec.get("model") or "").strip()
    protocol_cfg = _normalize_image_protocol(sec.get("protocol"))
    use_proxy = _normalize_proxy_mode(sec.get("use_proxy"))
    req_size = str(size or sec.get("size") or "1024x1024").strip()

    if not base_url:
        raise AIProviderError("请先在 AI 设置中配置生图接口的 Base URL")
    if not model:
        raise AIProviderError("请先在 AI 设置中配置生图模型名称")

    proto = _detect_image_protocol(base_url, model, protocol_cfg)

    raw_bytes: bytes
    if proto == "gemini_native":
        raw_bytes = _gen_image_gemini_native(
            base_url,
            api_key,
            model,
            clean_prompt,
            ref_image_path=ref_image_path,
            use_proxy=use_proxy,
            timeout=timeout,
        )
    elif proto == "openai_chat_image":
        try:
            raw_bytes = _gen_image_openai_chat(
                base_url,
                api_key,
                model,
                clean_prompt,
                ref_image_path=ref_image_path,
                use_proxy=use_proxy,
                timeout=timeout,
            )
        except AIProviderError:
            if protocol_cfg == "auto":
                proto = "openai_images"
                raw_bytes = _gen_image_openai_images(
                    base_url,
                    api_key,
                    model,
                    clean_prompt,
                    ref_image_path=ref_image_path,
                    size=req_size,
                    use_proxy=use_proxy,
                    timeout=timeout,
                )
            else:
                raise
    else:
        raw_bytes = _gen_image_openai_images(
            base_url,
            api_key,
            model,
            clean_prompt,
            ref_image_path=ref_image_path,
            size=req_size,
            use_proxy=use_proxy,
            timeout=timeout,
        )

    try:
        im = Image.open(io.BytesIO(raw_bytes)).convert("RGBA")
    except Exception as e:
        raise AIProviderError(f"解码生成的图片失败：{e}") from e

    if remove_bg:
        im = _remove_bg_corner_bfs(im)

    save_dir = out_dir.strip() if out_dir else os.path.join(ge.app_data_root(), "exports", "ai_generated")
    os.makedirs(save_dir, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    fn = f"ai_{ts}_{uuid.uuid4().hex[:6]}.png"
    abs_path = os.path.abspath(os.path.join(save_dir, fn))

    buf = io.BytesIO()
    im.save(buf, format="PNG")
    ge.atomic_write_bytes(abs_path, buf.getvalue())

    return {
        "path": abs_path,
        "filename": fn,
        "width": im.width,
        "height": im.height,
        "protocol_used": proto,
        "model": model,
        "remove_bg": bool(remove_bg),
    }
