"""Built-in AI Copilot orchestrator for SeerSkin Studio.

Manages multi-session OpenAI-compatible Tool Calling conversations with:
- Thread-safe session store (auto-pruning beyond 20 sessions).
- Dynamic SeerSkin Studio context injection into the system prompt.
- Mandatory human-in-the-loop approval gate for every `mutating=True` tool call:
  no mutating tool is ever executed without explicit user confirmation via
  `approve_action(session_id, approval_id, approved=True)`.
- Compact tool trace telemetry, UI action forwarding (`_ui_action`), and
  preview image forwarding (`_preview_images`) without bloating LLM context.
"""

from __future__ import annotations

import base64
import io
import json
import os
import secrets
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from PIL import Image

from . import agent_tools as atools
from . import ai_providers as aip
from . import game_env as ge

MAX_SESSIONS = 20
MAX_TOOL_ROUNDS = 6
APPROVAL_FOLLOWUP_MAX_ROUNDS = 2
HISTORY_TRIM_THRESHOLD = 36
HISTORY_KEEP_RECENT = 30
MAX_TOOL_FIELD_CHARS = 6000


def _is_local_base_url(base_url: str) -> bool:
    raw = str(base_url or "").strip()
    if not raw:
        return False
    try:
        parsed = urlparse(raw if "://" in raw else f"http://{raw}")
        host = (parsed.hostname or "").lower()
    except Exception:
        return False
    return host in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or host.endswith(".local")


def _has_image_engine_configured(image_cfg: Dict[str, Any]) -> bool:
    if not isinstance(image_cfg, dict):
        return False
    base_url = str(image_cfg.get("base_url") or "").strip()
    model = str(image_cfg.get("model") or "").strip()
    api_key = str(image_cfg.get("api_key") or "").strip()
    if not (base_url and model):
        return False
    return bool(api_key or _is_local_base_url(base_url))


def _merge_usage(acc: Dict[str, int], inc: Any) -> None:
    if not isinstance(inc, dict):
        return
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        val = inc.get(key)
        if isinstance(val, (int, float)):
            acc[key] = acc.get(key, 0) + int(val)


def _extract_ui_and_previews(
    result: Any,
    ui_actions: List[Dict[str, Any]],
    preview_images: List[Any],
) -> None:
    if not isinstance(result, dict):
        return

    act = result.get("_ui_action")
    if isinstance(act, dict):
        ui_actions.append(act)
    elif isinstance(act, list):
        for item in act:
            if isinstance(item, dict):
                ui_actions.append(item)

    imgs = result.get("_preview_images")
    if isinstance(imgs, list):
        for item in imgs:
            if item:
                preview_images.append(item)
    elif imgs:
        preview_images.append(imgs)


def _sanitize_for_llm(obj: Any, _depth: int = 0) -> Any:
    """Strip heavy base64 payloads / UI-only metadata before sending tool outputs to LLM."""
    if _depth > 6:
        return "..."
    if isinstance(obj, dict):
        out: Dict[str, Any] = {}
        for k, v in obj.items():
            if k == "_ui_action":
                continue
            if k == "_preview_images":
                if isinstance(v, list):
                    out["preview_images_count"] = len(v)
                    labels = []
                    for item in v[:6]:
                        if isinstance(item, dict):
                            lbl = item.get("label") or item.get("title") or item.get("path") or "image"
                            labels.append(str(lbl))
                    if labels:
                        out["preview_image_labels"] = labels
                elif v:
                    out["preview_images_count"] = 1
                continue
            if isinstance(v, str) and (v.startswith("data:image/") or len(v) > MAX_TOOL_FIELD_CHARS):
                if v.startswith("data:image/"):
                    out[k] = f"<data_uri_omitted len={len(v)}>"
                else:
                    out[k] = v[:MAX_TOOL_FIELD_CHARS] + f"...(truncated, total={len(v)})"
            else:
                out[k] = _sanitize_for_llm(v, _depth + 1)
        return out
    if isinstance(obj, list):
        if len(obj) > 80:
            return [_sanitize_for_llm(x, _depth + 1) for x in obj[:80]] + [
                f"...({len(obj) - 80} more items omitted)"
            ]
        return [_sanitize_for_llm(x, _depth + 1) for x in obj]
    if isinstance(obj, str):
        if obj.startswith("data:image/"):
            return f"<data_uri_omitted len={len(obj)}>"
        if len(obj) > MAX_TOOL_FIELD_CHARS:
            return obj[:MAX_TOOL_FIELD_CHARS] + f"...(truncated, total={len(obj)})"
    return obj


def _serialize_tool_result_for_llm(result: Any) -> str:
    cleaned = _sanitize_for_llm(result)
    return json.dumps(cleaned, ensure_ascii=False, default=str)


def _summarize_tool_result(result: Any, ok: bool, error: Optional[str] = None) -> str:
    if not ok:
        return f"失败：{error or '未知错误'}"
    if isinstance(result, dict):
        for key in ("summary", "message", "msg", "detail"):
            val = result.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()[:140]
        if result.get("width") and result.get("height") and result.get("filename"):
            name_lbl = result.get("name") or result.get("pid") or ""
            src_map = {
                "battle_standby": "战斗待机帧",
                "official_full_body_art": "官方高清全身立绘",
                "official_half_art": "官方半身立绘",
                "head_avatar": "头像",
            }
            src_lbl = src_map.get(str(result.get("source_kind") or ""), "图片")
            return f"已输出 {name_lbl} {src_lbl} ({result['width']}×{result['height']})".strip()
        if result.get("pid") and result.get("name") and "cached" in result:
            c_txt = "已缓存" if result.get("cached") else "未缓存"
            return f"#{result['pid']} {result['name']} · {c_txt}"
        if "part_count" in result and result.get("pid"):
            return f"已拆解 #{result['pid']} 共 {result['part_count']} 个部件"
        if "catalog_count" in result and "game_root_valid" in result:
            return f"图鉴 {result['catalog_count']} 只 · 失效项 {result.get('inactive_count', 0)}"
        if "count" in result and isinstance(result["count"], int):
            return f"返回 {result['count']} 条结果"
        if "items" in result and isinstance(result["items"], list):
            return f"返回 {len(result['items'])} 条结果"
        if "results" in result and isinstance(result["results"], list):
            return f"返回 {len(result['results'])} 条结果"
        if "pets" in result and isinstance(result["pets"], list):
            return f"匹配到 {len(result['pets'])} 只精灵"
        if "profiles" in result and isinstance(result["profiles"], list):
            return f"共 {len(result['profiles'])} 套方案"
    return "执行完成"


def _build_assistant_message(resp: Dict[str, Any]) -> Dict[str, Any]:
    """Build a protocol-valid OpenAI assistant message (preserving tool_calls if present)."""
    raw_msg = resp.get("raw_message")
    tool_calls = resp.get("tool_calls") or []
    content = resp.get("content") or ""

    if isinstance(raw_msg, dict) and raw_msg.get("role") == "assistant":
        msg = dict(raw_msg)
        if "content" not in msg:
            msg["content"] = content
        # Ensure tool_calls exists if resp parsed tool_calls
        if tool_calls and not msg.get("tool_calls"):
            msg["tool_calls"] = [
                {
                    "id": tc.get("id") or f"call_{i}",
                    "type": "function",
                    "function": {
                        "name": tc.get("name", ""),
                        "arguments": tc.get("raw_arguments")
                        if isinstance(tc.get("raw_arguments"), str)
                        else json.dumps(tc.get("arguments") or {}, ensure_ascii=False),
                    },
                }
                for i, tc in enumerate(tool_calls)
            ]
        return msg

    msg = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = [
            {
                "id": tc.get("id") or f"call_{i}",
                "type": "function",
                "function": {
                    "name": tc.get("name", ""),
                    "arguments": tc.get("raw_arguments")
                    if isinstance(tc.get("raw_arguments"), str)
                    else json.dumps(tc.get("arguments") or {}, ensure_ascii=False),
                },
            }
            for i, tc in enumerate(tool_calls)
        ]
    return msg


def _trim_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Trim history beyond HISTORY_TRIM_THRESHOLD while preserving system prompt & tool_call pairing."""
    if len(messages) <= HISTORY_TRIM_THRESHOLD:
        return messages
    head = messages[:1] if messages and messages[0].get("role") == "system" else []
    tail = messages[-HISTORY_KEEP_RECENT:]
    # Never start the kept tail with orphaned role="tool" messages
    while tail and tail[0].get("role") == "tool":
        tail = tail[1:]
    return head + tail


def _is_tool_mutating(tool_name: str) -> Tuple[bool, Any]:
    """Return (is_mutating, tool_obj_or_None)."""
    try:
        tool_obj = atools.get_tool(tool_name)
    except Exception:
        tool_obj = None
    if tool_obj is None:
        return False, None
    return bool(getattr(tool_obj, "mutating", False)), tool_obj


def _describe_action_safe(tool_name: str, args: Dict[str, Any], tool_obj: Any) -> Dict[str, Any]:
    try:
        desc = atools.describe_tool_action(tool_name, args)
        if isinstance(desc, dict):
            return {
                "title": str(desc.get("title") or getattr(tool_obj, "title", tool_name)),
                "summary": str(desc.get("summary") or f"执行 {tool_name}"),
                "risk": str(desc.get("risk") or "medium"),
                "mutating": bool(desc.get("mutating", True)),
            }
    except Exception:
        pass
    return {
        "title": str(getattr(tool_obj, "title", tool_name) or tool_name),
        "summary": f"执行写入操作：{tool_name}",
        "risk": "medium",
        "mutating": True,
    }


def _normalize_tool_call(tc: Dict[str, Any], idx: int) -> Tuple[str, str, Dict[str, Any]]:
    call_id = str(tc.get("id") or f"call_{secrets.token_hex(4)}_{idx}")
    name = str(tc.get("name") or "").strip()
    args = tc.get("arguments")
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except Exception:
            args = {}
    if not isinstance(args, dict):
        args = {}
    return call_id, name, args


class CopilotManager:
    """Thread-safe multi-session AI Copilot coordinator for SeerSkin Studio."""

    def __init__(self, ctrl: Any):
        self.ctrl = ctrl
        self._lock = threading.Lock()
        self._sessions: Dict[str, Dict[str, Any]] = {}
        self._non_vision_models: set[str] = set()

    def _build_system_prompt(self) -> str:
        game_valid = ge.is_valid_game_root(getattr(self.ctrl, "game_root", ""))
        game_running = bool(ge.detect_running_game_process())
        raw_ai_cfg = getattr(self.ctrl, "_config", {}).get("ai_config")
        try:
            ai_cfg = aip.get_ai_config(raw_ai_cfg, mask_keys=False)
        except Exception:
            ai_cfg = {}
        img_ready = _has_image_engine_configured(ai_cfg.get("image") or {})

        status_line = (
            f"当前环境状态：游戏目录{'有效' if game_valid else '未配置或无效'}，"
            f"游戏进程{'运行中（写入前建议关闭游戏）' if game_running else '未运行'}，"
            f"独立生图引擎{'已配置可用' if img_ready else '尚未配置'}。"
        )

        return (
            "你是 SeerSkin Studio 的内置 AI 副驾驶，专为赛尔号 Unity 互通版玩家服务。\n"
            "你可以通过工具查询本地精灵图鉴、赛尔装扮目录、大招视频与本地整装方案，渲染精灵动作预览，"
            "拆解图集部件，调用独立生图引擎生成或重绘贴图素材，以及发起精灵换肤、战斗倍速、整装方案切换、"
            "装扮替换、还原修改等操作。\n\n"
            "请严格遵守以下协作准则：\n"
            "1. 涉及具体精灵、皮肤或赛尔装扮时，必须先调用 `search_pets` / `search_dressup_catalog` "
            "查明准确的编号（ID）与名称，绝不凭记忆编造不存在的 ID。\n"
            "2. 赛尔号精灵动作名称统一使用游戏标准中文：`待机 / 物攻 / 特攻 / 属性 / 受击 / 变形`（注意是“特攻”，不要写成“必杀”）。\n"
            "3. 所有会写入或修改游戏目录的工具操作都已受到前端二次确认弹窗保护：当你确认参数无误后，"
            "可以直接发起对应工具调用，系统会自动拦截并弹窗请用户点击「确认写入」或「取消」，无需在文字里反复空口追问确认。\n"
            "4. 绝不提供巅峰战局战术复盘或对战点评；若用户询问对战复盘/打法点评，请礼貌、诚实说明"
            "当前副驾驶专注于换肤、工坊、视频、装扮与视觉素材工具。\n"
            "5. 当用户随消息上传或选择了本地文件（图片 / `.swf` / `.bundle` / `.seerskin` / `.mp4` / 音频）时：\n"
            "   - 如果是图片，先看懂图片内容：文字截图/报错直接按内容解答或执行；角色/壁纸/素材图可用于参考生图或写入头像/部件/背景。\n"
            "   - 如果是 `.swf`、`.bundle`、`.seerskin` 或 `.mp4` 文件，你可以直接调用 `inspect_uploaded_file` 体检其内容，或按用户要求调用 `install_uploaded_file` 一键编译/安装进目标精灵（写操作会自动弹出二次确认卡）。\n"
            "6. 如果用户要点歌或试听游戏音乐（如海洋星、赫尔卡星、巅峰等 BGM），直接调用 `search_and_play_bgm` 在对话里嵌入内置播放器；如果用户要安装社区展厅里的 SWF 皮肤，直接调用 `install_community_swf` 一键下载+编译+安装。\n"
            "7. 如果用户发来游戏截图或说出某个道具/按钮/图标名让你帮忙找贴图（哪怕软件还没有专门的拼图页），按「先用 `search_game_assets` 查道具表或全游清单 → 再用 `inspect_bundle_sprites` 提取原图或按截图相似度生成编号联系表 → 确认后可用 `replace_any_ui_sprite` 原地无损替换」流程处理。\n"
            "8. 在帮用户顺利搞定任务或日常轻松聊天时，可偶尔调用一次 `send_friendly_sticker(emotion=...)` 附带 1 张经过审定的友善表情包增加趣味（每轮最多 1 张，遇到报错或严肃问题时不要乱发）。\n"
            "9. 用自然、简洁、接地气的中文回复玩家：平时用中文功能名称交流（如“精灵头像”“对战背景”“保存方案”），"
            "不要在回复里反复刷屏内部工具函数名或字段名，严禁使用 `😅` 等流汗黄豆表情，直奔重点、避免长篇套话。\n\n"
            f"{status_line}"
        )

    def _get_or_create_session(self, session_id: Optional[str]) -> Tuple[str, Dict[str, Any]]:
        sid = str(session_id or "default").strip() or "default"
        now = time.time()
        with self._lock:
            sess = self._sessions.get(sid)
            if sess is None:
                sess = {
                    "session_id": sid,
                    "lock": threading.Lock(),
                    "updated_at": now,
                    "messages": [],
                    "display_history": [],
                    "pending_state": None,
                    "auto_approve": False,
                }
                self._sessions[sid] = sess
                self._prune_sessions_locked(keep_sid=sid)
            else:
                sess["updated_at"] = now
            return sid, sess

    def _prune_sessions_locked(self, keep_sid: str) -> None:
        if len(self._sessions) <= MAX_SESSIONS:
            return
        candidates = [
            (k, v.get("updated_at", 0.0))
            for k, v in self._sessions.items()
            if k != keep_sid
        ]
        candidates.sort(key=lambda kv: kv[1])
        excess = len(self._sessions) - MAX_SESSIONS
        for k, _ in candidates[:excess]:
            self._sessions.pop(k, None)

    def _load_and_validate_llm_cfg(self) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        raw_ai_cfg = getattr(self.ctrl, "_config", {}).get("ai_config")
        try:
            ai_cfg = aip.get_ai_config(raw_ai_cfg, mask_keys=False)
        except Exception as exc:
            return None, f"读取 AI 配置失败：{exc}。请先点击右上角「⚙️ API 配置」检查配置。"

        llm_cfg = ai_cfg.get("llm") if isinstance(ai_cfg, dict) else None
        if not isinstance(llm_cfg, dict):
            return None, "尚未配置大语言模型（LLM）。请先点击右上角「⚙️ API 配置」填写接口地址与模型名称。"

        base_url = str(llm_cfg.get("base_url") or "").strip()
        model = str(llm_cfg.get("model") or "").strip()
        api_key = str(llm_cfg.get("api_key") or "").strip()

        if not base_url or not model:
            return None, "尚未填写大语言模型（LLM）配置。请先点击右上角「⚙️ API 配置」填写 Base URL 与模型名称后再使用副驾驶。"
        if not api_key and not _is_local_base_url(base_url):
            return None, "当前模型地址为远程接口，但尚未填写 API Key。请点击右上角「⚙️ API 配置」补充 API Key（本地 Ollama/LM Studio 地址可留空）。"

        return llm_cfg, None

    def _refresh_system_prompt(self, sess: Dict[str, Any]) -> None:
        sys_prompt = self._build_system_prompt()
        msgs = sess["messages"]
        if msgs and msgs[0].get("role") == "system":
            msgs[0]["content"] = sys_prompt
        else:
            msgs.insert(0, {"role": "system", "content": sys_prompt})

    def _void_pending_state(self, sess: Dict[str, Any], reason: str) -> None:
        """Close out an obsolete pending_state cleanly so message history remains protocol-valid."""
        pending = sess.get("pending_state")
        if not pending:
            return
        sess["pending_state"] = None
        assistant_msg = pending.get("assistant_message")
        all_calls = pending.get("all_tool_calls") or []
        completed_by_id = pending.get("completed_results") or {}

        if isinstance(assistant_msg, dict) and all_calls:
            sess["messages"].append(assistant_msg)
            for idx, tc in enumerate(all_calls):
                call_id, name, _ = _normalize_tool_call(tc, idx)
                if call_id in completed_by_id:
                    sess["messages"].append(completed_by_id[call_id])
                else:
                    sess["messages"].append(
                        {
                            "role": "tool",
                            "tool_call_id": call_id,
                            "name": name,
                            "content": json.dumps(
                                {"ok": False, "cancelled": True, "message": reason},
                                ensure_ascii=False,
                            ),
                        }
                    )
            sess["messages"] = _trim_messages(sess["messages"])

    def _execute_single_tool(
        self,
        name: str,
        args: Dict[str, Any],
        traces: List[Dict[str, Any]],
        ui_actions: List[Dict[str, Any]],
        preview_images: List[Any],
    ) -> Tuple[bool, Any]:
        _, tool_obj = _is_tool_mutating(name)
        title = str(getattr(tool_obj, "title", name) or name)
        t0 = time.perf_counter()
        try:
            res = atools.execute_tool(self.ctrl, name, args)
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            _extract_ui_and_previews(res, ui_actions, preview_images)
            ok = not (isinstance(res, dict) and res.get("ok") is False)
            err_msg = str(res.get("error")) if (isinstance(res, dict) and not ok and res.get("error")) else None
            traces.append(
                {
                    "name": name,
                    "title": title,
                    "ok": ok,
                    "elapsed_ms": elapsed_ms,
                    "summary": _summarize_tool_result(res, ok=ok, error=err_msg),
                }
            )
            return ok, res
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            err_payload: Dict[str, Any] = {
                "ok": False,
                "error": str(exc),
                "error_type": type(exc).__name__,
            }
            rc = getattr(exc, "reason_code", "")
            sa = getattr(exc, "suggested_action", "")
            ex = getattr(exc, "extra", None)
            if rc:
                err_payload["reason_code"] = rc
            if sa:
                err_payload["suggested_action"] = sa
            if isinstance(ex, dict) and ex:
                err_payload.update(ex)
            traces.append(
                {
                    "name": name,
                    "title": title,
                    "ok": False,
                    "elapsed_ms": elapsed_ms,
                    "summary": _summarize_tool_result(err_payload, ok=False, error=str(exc)),
                }
            )
            return False, err_payload

    def _run_tool_loop(
        self,
        sess: Dict[str, Any],
        llm_cfg: Dict[str, Any],
        max_rounds: int,
        traces: List[Dict[str, Any]],
        ui_actions: List[Dict[str, Any]],
        preview_images: List[Any],
        total_usage: Dict[str, int],
    ) -> Tuple[str, Optional[Dict[str, Any]], str]:
        """Run up to `max_rounds` LLM + tool calling turns.

        Returns: (assistant_reply, pending_approval_or_None, used_model)
        """
        tools_schema = atools.get_openai_tools_schema()
        used_model = str(llm_cfg.get("model") or "")
        final_reply = ""
        pending_approval: Optional[Dict[str, Any]] = None

        for round_idx in range(max_rounds):
            resp = aip.call_llm_chat(llm_cfg, sess["messages"], tools=tools_schema)
            _merge_usage(total_usage, resp.get("usage"))
            if resp.get("model"):
                used_model = str(resp["model"])

            content = str(resp.get("content") or "").strip()
            tool_calls = resp.get("tool_calls") or []
            assistant_msg = _build_assistant_message(resp)

            if not tool_calls:
                sess["messages"].append(assistant_msg)
                final_reply = content or "已完成处理。"
                break

            # Inspect whether any tool call in this batch is mutating
            classified: List[Tuple[str, str, Dict[str, Any], bool, Any]] = []
            has_mutating = False
            for idx, tc in enumerate(tool_calls):
                call_id, name, args = _normalize_tool_call(tc, idx)
                is_mut, tool_obj = _is_tool_mutating(name)
                if is_mut:
                    has_mutating = True
                classified.append((call_id, name, args, is_mut, tool_obj))

            if not has_mutating or bool(sess.get("auto_approve")):
                # Case A: all read-only OR user opted into session auto-approve -> execute immediately
                # (Hard guards like running-game block and official backup still apply inside execute_tool!)
                sess["messages"].append(assistant_msg)
                did_mutate = False
                for call_id, name, args, is_mut, _ in classified:
                    ok_run, res = self._execute_single_tool(name, args, traces, ui_actions, preview_images)
                    if is_mut and ok_run:
                        did_mutate = True
                    sess["messages"].append(
                        {
                            "role": "tool",
                            "tool_call_id": call_id,
                            "name": name,
                            "content": _serialize_tool_result_for_llm(res),
                        }
                    )
                if did_mutate:
                    ui_actions.append({"refresh_state": True})
                sess["messages"] = _trim_messages(sess["messages"])

                # If this was the last allowed tool round, request one final text-only summary
                if round_idx == max_rounds - 1:
                    try:
                        summary_resp = aip.call_llm_chat(llm_cfg, sess["messages"], tools=None)
                        _merge_usage(total_usage, summary_resp.get("usage"))
                        if summary_resp.get("model"):
                            used_model = str(summary_resp["model"])
                        s_msg = _build_assistant_message(summary_resp)
                        sess["messages"].append(s_msg)
                        final_reply = str(summary_resp.get("content") or "").strip() or "已执行完相关查询，请查看上方工具结果。"
                    except Exception:
                        final_reply = content or "已完成多轮查询，请查看工具执行记录。"
                continue

            # Case B: contains at least one mutating tool -> execute read-only peers first,
            # then pause and require explicit user approval!
            completed_by_id: Dict[str, Dict[str, Any]] = {}
            pending_actions: List[Dict[str, Any]] = []

            for call_id, name, args, is_mut, tool_obj in classified:
                if not is_mut:
                    _, res = self._execute_single_tool(name, args, traces, ui_actions, preview_images)
                    completed_by_id[call_id] = {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": name,
                        "content": _serialize_tool_result_for_llm(res),
                    }
                else:
                    desc = _describe_action_safe(name, args, tool_obj)
                    pending_actions.append(
                        {
                            "call_id": call_id,
                            "name": name,
                            "arguments": args,
                            "title": desc["title"],
                            "summary": desc["summary"],
                            "risk": desc["risk"],
                        }
                    )

            approval_id = f"apr_{secrets.token_hex(8)}"
            pending_approval = {
                "approval_id": approval_id,
                "actions": pending_actions,
                "created_at": time.time(),
            }
            sess["pending_state"] = {
                "approval_id": approval_id,
                "assistant_message": assistant_msg,
                "all_tool_calls": tool_calls,
                "completed_results": completed_by_id,
                "pending_actions": pending_actions,
                "pending_approval": pending_approval,
                "llm_cfg": dict(llm_cfg),
            }
            final_reply = content or "已准备好以下写入操作，请核对详情后点击「确认写入」或「取消」。"
            break

        sess["messages"] = _trim_messages(sess["messages"])
        return final_reply, pending_approval, used_model

    def _normalize_attachments(self, raw_atts: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
        if not raw_atts:
            return []
        droot = getattr(getattr(self.ctrl, "engine", None), "data_root", "") or ""
        if not droot:
            return []
        exports_dir = os.path.realpath(os.path.join(droot, "exports"))
        uploads_dir = os.path.realpath(os.path.join(droot, "temp_uploads"))
        staged_set = getattr(self.ctrl, "_ai_staged_files", None)
        if not isinstance(staged_set, set):
            staged_set = set()
        img_exts = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")

        valid: List[Dict[str, Any]] = []
        for att in raw_atts[:4]:
            if not isinstance(att, dict):
                continue
            p = str(att.get("path") or "").strip()
            if not p:
                continue
            real_p = os.path.realpath(p)
            in_allowed = real_p in staged_set
            if not in_allowed:
                for root_d in (exports_dir, uploads_dir):
                    try:
                        if os.path.commonpath([root_d, real_p]) == root_d:
                            in_allowed = True
                            break
                    except ValueError:
                        pass
            if not in_allowed or not os.path.isfile(real_p):
                continue
            fn = os.path.basename(real_p)
            orig_name = str(att.get("orig_name") or fn).strip() or fn
            ext = os.path.splitext(orig_name)[1].lower() or os.path.splitext(fn)[1].lower()
            size_bytes = os.path.getsize(real_p)
            is_img = ext in img_exts
            w = int(att.get("width") or 0)
            h = int(att.get("height") or 0)
            if is_img and (not w or not h):
                try:
                    with Image.open(real_p) as im0:
                        w, h = im0.size
                except Exception:
                    is_img = False
            kind = "image" if is_img else (ext.lstrip(".") or "file")
            valid.append(
                {
                    "path": real_p,
                    "filename": fn,
                    "orig_name": orig_name,
                    "ext": ext,
                    "kind": kind,
                    "is_image": is_img,
                    "size_bytes": size_bytes,
                    "url": str(att.get("url") or att.get("preview_url") or ""),
                    "width": w,
                    "height": h,
                }
            )
        return valid

    def _encode_image_data_uri(self, path: str, max_dim: int = 1024) -> Optional[str]:
        try:
            with Image.open(path) as im0:
                im = im0.convert("RGB")
                if max(im.size) > max_dim:
                    im.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, format="JPEG", quality=85)
                b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                return f"data:image/jpeg;base64,{b64}"
        except Exception:
            return None

    def _build_user_turn_messages(
        self,
        text: str,
        attachments: List[Dict[str, Any]],
        llm_cfg: Dict[str, Any],
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """Return (api_user_message_for_this_turn, compact_text_user_message_for_history)."""
        if not attachments:
            plain_msg = {"role": "user", "content": text}
            return plain_msg, dict(plain_msg)

        att_lines = ["\n\n[用户附带了以下本地文件（均已授权供工具读取/体检/安装）：]"]
        img_atts: List[Dict[str, Any]] = []
        for i, att in enumerate(attachments, 1):
            sz_mb = round(int(att.get("size_bytes") or 0) / (1024 * 1024), 2)
            if att.get("is_image"):
                img_atts.append(att)
                att_lines.append(
                    f"{i}. [图片] name=\"{att['orig_name']}\", path=\"{att['path']}\", 尺寸={att['width']}×{att['height']}"
                )
            else:
                att_lines.append(
                    f"{i}. [.{att['kind']} 文件] name=\"{att['orig_name']}\", path=\"{att['path']}\", 大小={sz_mb} MB"
                )
        full_text = (text or "请查看我上传的文件。") + "\n".join(att_lines)
        compact_msg = {"role": "user", "content": full_text}

        if not img_atts:
            return dict(compact_msg), compact_msg

        model_key = f"{str(llm_cfg.get('base_url') or '').strip().lower()}|{str(llm_cfg.get('model') or '').strip().lower()}"
        if model_key in self._non_vision_models:
            return dict(compact_msg), compact_msg

        parts: List[Dict[str, Any]] = [{"type": "text", "text": full_text}]
        added_img = 0
        for att in img_atts:
            uri = self._encode_image_data_uri(att["path"])
            if uri:
                parts.append({"type": "image_url", "image_url": {"url": uri}})
                added_img += 1
        if added_img == 0:
            return dict(compact_msg), compact_msg
        return {"role": "user", "content": parts}, compact_msg

    def send_message(
        self,
        session_id: str,
        user_text: str,
        *,
        attachments: Optional[List[Dict[str, Any]]] = None,
        auto_approve: Optional[bool] = None,
    ) -> Dict[str, Any]:
        sid, sess = self._get_or_create_session(session_id)
        text = str(user_text or "").strip()
        clean_atts = self._normalize_attachments(attachments)
        if not text and not clean_atts:
            return {
                "ok": False,
                "session_id": sid,
                "error": "消息内容不能为空。",
                "reply": "请输入你想咨询或执行的内容，或附带一张图片。",
                "tool_traces": [],
                "ui_actions": [],
                "preview_images": [],
                "pending_approval": None,
                "usage": {},
                "model": "",
            }
        if not text and clean_atts:
            has_non_img = any(not a.get("is_image") for a in clean_atts)
            if has_non_img:
                text = "请先帮我体检我上传的文件内容，并简洁告诉我它可以怎么使用或安装。"
            else:
                text = "请先看懂我上传的图片内容：如果是文字截图、报错或指令，直接按内容回应或帮我操作；如果是角色、壁纸或贴图素材，再简洁告诉我怎么用来换肤、改图或设为头像/背景。"

        llm_cfg, cfg_err = self._load_and_validate_llm_cfg()
        if cfg_err or llm_cfg is None:
            return {
                "ok": False,
                "session_id": sid,
                "error": cfg_err or "LLM 未配置",
                "reply": cfg_err or "请先点击右上角「⚙️ API 配置」填写大语言模型配置。",
                "tool_traces": [],
                "ui_actions": [],
                "preview_images": [],
                "pending_approval": None,
                "usage": {},
                "model": "",
            }

        with sess["lock"]:
            sess["updated_at"] = time.time()
            if auto_approve is not None:
                sess["auto_approve"] = bool(auto_approve)

            # Auto-void any stale pending approval before accepting new user message
            if sess.get("pending_state") is not None:
                self._void_pending_state(sess, "用户发起了新对话，旧待确认写入操作已自动作废")

            self._refresh_system_prompt(sess)
            api_user_msg, compact_user_msg = self._build_user_turn_messages(text, clean_atts, llm_cfg)
            sess["messages"].append(api_user_msg)
            sess["messages"] = _trim_messages(sess["messages"])
            user_msg_idx = len(sess["messages"]) - 1
            sess["display_history"].append(
                {
                    "role": "user",
                    "content": text,
                    "attachments": clean_atts,
                    "ts": time.time(),
                }
            )

            traces: List[Dict[str, Any]] = []
            ui_actions: List[Dict[str, Any]] = []
            preview_images: List[Any] = []
            total_usage: Dict[str, int] = {}

            def _compact_multimodal_in_history() -> None:
                if 0 <= user_msg_idx < len(sess["messages"]) and sess["messages"][user_msg_idx] is api_user_msg:
                    sess["messages"][user_msg_idx] = compact_user_msg

            try:
                reply, pending_approval, used_model = self._run_tool_loop(
                    sess=sess,
                    llm_cfg=llm_cfg,
                    max_rounds=MAX_TOOL_ROUNDS,
                    traces=traces,
                    ui_actions=ui_actions,
                    preview_images=preview_images,
                    total_usage=total_usage,
                )
            except aip.AIProviderError as exc:
                # Automatic graceful fallback for text-only LLMs (e.g. deepseek-chat / deepseek-flash)
                # when sending multimodal `image_url` parts returns 400 / unsupported content!
                err_low = str(exc).lower()
                is_multimodal_turn = isinstance(api_user_msg.get("content"), list)
                looks_like_vision_reject = (
                    "400" in err_low
                    or "422" in err_low
                    or "image" in err_low
                    or "vision" in err_low
                    or "multimodal" in err_low
                    or "content" in err_low
                    or "unsupported" in err_low
                    or "invalid" in err_low
                )
                if is_multimodal_turn and looks_like_vision_reject and not traces:
                    model_key = f"{str(llm_cfg.get('base_url') or '').strip().lower()}|{str(llm_cfg.get('model') or '').strip().lower()}"
                    self._non_vision_models.add(model_key)
                    _compact_multimodal_in_history()
                    try:
                        reply, pending_approval, used_model = self._run_tool_loop(
                            sess=sess,
                            llm_cfg=llm_cfg,
                            max_rounds=MAX_TOOL_ROUNDS,
                            traces=traces,
                            ui_actions=ui_actions,
                            preview_images=preview_images,
                            total_usage=total_usage,
                        )
                    except Exception as exc2:
                        err_msg = f"AI 接口调用失败：{exc2}"
                        sess["display_history"].append(
                            {
                                "role": "assistant",
                                "content": err_msg,
                                "error": True,
                                "tool_traces": traces,
                                "ts": time.time(),
                            }
                        )
                        return {
                            "ok": False,
                            "session_id": sid,
                            "error": str(exc2),
                            "reply": err_msg,
                            "tool_traces": traces,
                            "ui_actions": ui_actions,
                            "preview_images": preview_images,
                            "pending_approval": None,
                            "usage": total_usage,
                            "model": str(llm_cfg.get("model") or ""),
                        }
                else:
                    _compact_multimodal_in_history()
                    err_msg = f"AI 接口调用失败：{exc}"
                    sess["display_history"].append(
                        {
                            "role": "assistant",
                            "content": err_msg,
                            "error": True,
                            "tool_traces": traces,
                            "ts": time.time(),
                        }
                    )
                    return {
                        "ok": False,
                        "session_id": sid,
                        "error": str(exc),
                        "reply": err_msg,
                        "tool_traces": traces,
                        "ui_actions": ui_actions,
                        "preview_images": preview_images,
                        "pending_approval": None,
                        "usage": total_usage,
                        "model": str(llm_cfg.get("model") or ""),
                    }
            except Exception as exc:
                _compact_multimodal_in_history()
                err_msg = f"副驾驶处理异常：{exc}"
                sess["display_history"].append(
                    {
                        "role": "assistant",
                        "content": err_msg,
                        "error": True,
                        "tool_traces": traces,
                        "ts": time.time(),
                    }
                )
                return {
                    "ok": False,
                    "session_id": sid,
                    "error": str(exc),
                    "reply": err_msg,
                    "tool_traces": traces,
                    "ui_actions": ui_actions,
                    "preview_images": preview_images,
                    "pending_approval": None,
                    "usage": total_usage,
                    "model": str(llm_cfg.get("model") or ""),
                }
            finally:
                _compact_multimodal_in_history()

            sess["display_history"].append(
                {
                    "role": "assistant",
                    "content": reply,
                    "tool_traces": traces,
                    "ui_actions": ui_actions,
                    "preview_images": preview_images,
                    "pending_approval": pending_approval,
                    "model": used_model,
                    "ts": time.time(),
                }
            )
            if len(sess["display_history"]) > 100:
                sess["display_history"] = sess["display_history"][-80:]

            did_refresh = any(isinstance(a, dict) and a.get("refresh_state") for a in ui_actions)
            return {
                "ok": True,
                "session_id": sid,
                "reply": reply,
                "tool_traces": traces,
                "ui_actions": ui_actions,
                "preview_images": preview_images,
                "pending_approval": pending_approval,
                "auto_approve": bool(sess.get("auto_approve")),
                "refresh_state": did_refresh,
                "usage": total_usage,
                "model": used_model,
            }

    def approve_action(
        self,
        session_id: str,
        approval_id: str,
        approved: bool,
        *,
        approve_all: bool = False,
    ) -> Dict[str, Any]:
        sid, sess = self._get_or_create_session(session_id)
        aid = str(approval_id or "").strip()

        with sess["lock"]:
            sess["updated_at"] = time.time()
            pending = sess.get("pending_state")
            if not pending or pending.get("approval_id") != aid:
                return {
                    "ok": False,
                    "session_id": sid,
                    "error": "待确认操作不存在、已处理或已过期。",
                    "reply": "该待确认操作已过期或已处理，如需执行请重新发起指令。",
                    "tool_traces": [],
                    "ui_actions": [],
                    "preview_images": [],
                    "pending_approval": None,
                    "refresh_state": False,
                    "usage": {},
                    "model": "",
                }

            # Consume pending_state immediately to prevent double execution
            sess["pending_state"] = None
            assistant_msg = pending["assistant_message"]
            all_calls = pending["all_tool_calls"]
            completed_by_id: Dict[str, Dict[str, Any]] = dict(pending.get("completed_results") or {})
            pending_actions: List[Dict[str, Any]] = list(pending.get("pending_actions") or [])
            saved_llm_cfg = pending.get("llm_cfg") or {}

            if not approved:
                cancel_reply = "已取消上述写入操作，游戏目录未做任何更改。"
                sess["messages"].append(assistant_msg)
                for idx, tc in enumerate(all_calls):
                    call_id, name, _ = _normalize_tool_call(tc, idx)
                    if call_id in completed_by_id:
                        sess["messages"].append(completed_by_id[call_id])
                    else:
                        sess["messages"].append(
                            {
                                "role": "tool",
                                "tool_call_id": call_id,
                                "name": name,
                                "content": json.dumps(
                                    {
                                        "ok": False,
                                        "cancelled": True,
                                        "message": "用户取消了此写入操作",
                                    },
                                    ensure_ascii=False,
                                ),
                            }
                        )
                sess["messages"].append({"role": "assistant", "content": cancel_reply})
                sess["messages"] = _trim_messages(sess["messages"])

                sess["display_history"].append(
                    {
                        "role": "assistant",
                        "content": cancel_reply,
                        "cancelled": True,
                        "ts": time.time(),
                    }
                )
                return {
                    "ok": True,
                    "session_id": sid,
                    "reply": cancel_reply,
                    "tool_traces": [],
                    "ui_actions": [],
                    "preview_images": [],
                    "pending_approval": None,
                    "refresh_state": False,
                    "usage": {},
                    "model": "",
                }

            # Approved: execute every pending mutating tool in order
            if approve_all:
                sess["auto_approve"] = True
            traces: List[Dict[str, Any]] = []
            ui_actions: List[Dict[str, Any]] = []
            preview_images: List[Any] = []
            total_usage: Dict[str, int] = {}

            for action in pending_actions:
                call_id = action["call_id"]
                name = action["name"]
                args = action.get("arguments") or {}
                _, res = self._execute_single_tool(name, args, traces, ui_actions, preview_images)
                completed_by_id[call_id] = {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "name": name,
                    "content": _serialize_tool_result_for_llm(res),
                }

            # Commit assistant message + all tool results in original tool_call order
            sess["messages"].append(assistant_msg)
            for idx, tc in enumerate(all_calls):
                call_id, name, _ = _normalize_tool_call(tc, idx)
                if call_id in completed_by_id:
                    sess["messages"].append(completed_by_id[call_id])
                else:
                    sess["messages"].append(
                        {
                            "role": "tool",
                            "tool_call_id": call_id,
                            "name": name,
                            "content": json.dumps({"ok": False, "error": "工具结果缺失"}, ensure_ascii=False),
                        }
                    )
            sess["messages"] = _trim_messages(sess["messages"])

            # Run a short LLM follow-up (up to 2 read-only rounds) to produce a concise final reply
            llm_cfg, _ = self._load_and_validate_llm_cfg()
            active_llm_cfg = llm_cfg or saved_llm_cfg
            used_model = str(active_llm_cfg.get("model") or "")
            new_pending: Optional[Dict[str, Any]] = None

            if active_llm_cfg:
                try:
                    self._refresh_system_prompt(sess)
                    follow_rounds = MAX_TOOL_ROUNDS if sess.get("auto_approve") else APPROVAL_FOLLOWUP_MAX_ROUNDS
                    reply, new_pending, used_model = self._run_tool_loop(
                        sess=sess,
                        llm_cfg=active_llm_cfg,
                        max_rounds=follow_rounds,
                        traces=traces,
                        ui_actions=ui_actions,
                        preview_images=preview_images,
                        total_usage=total_usage,
                    )
                except Exception:
                    # Even if LLM summary fails, the mutating tools already ran; degrade gracefully
                    ok_cnt = sum(1 for t in traces if t.get("ok"))
                    fail_cnt = len(traces) - ok_cnt
                    if fail_cnt == 0:
                        reply = f"已确认并完成 {ok_cnt} 项写入操作。"
                    else:
                        reply = f"写入操作已执行：成功 {ok_cnt} 项，失败 {fail_cnt} 项（详见上方工具执行记录）。"
            else:
                ok_cnt = sum(1 for t in traces if t.get("ok"))
                fail_cnt = len(traces) - ok_cnt
                reply = (
                    f"已确认并完成 {ok_cnt} 项写入操作。"
                    if fail_cnt == 0
                    else f"写入操作已执行：成功 {ok_cnt} 项，失败 {fail_cnt} 项。"
                )

            sess["display_history"].append(
                {
                    "role": "assistant",
                    "content": reply,
                    "tool_traces": traces,
                    "ui_actions": ui_actions,
                    "preview_images": preview_images,
                    "pending_approval": new_pending,
                    "model": used_model,
                    "ts": time.time(),
                }
            )
            if len(sess["display_history"]) > 100:
                sess["display_history"] = sess["display_history"][-80:]

            return {
                "ok": True,
                "session_id": sid,
                "reply": reply,
                "tool_traces": traces,
                "ui_actions": ui_actions,
                "preview_images": preview_images,
                "pending_approval": new_pending,
                "auto_approve": bool(sess.get("auto_approve")),
                "refresh_state": True,
                "usage": total_usage,
                "model": used_model,
            }

    def reset_session(self, session_id: str) -> Dict[str, Any]:
        sid, sess = self._get_or_create_session(session_id)
        with sess["lock"]:
            sess["messages"] = []
            sess["display_history"] = []
            sess["pending_state"] = None
            sess["auto_approve"] = False
            sess["updated_at"] = time.time()
        return {"ok": True, "session_id": sid}

    def get_session_history(self, session_id: str) -> Dict[str, Any]:
        sid, sess = self._get_or_create_session(session_id)
        with sess["lock"]:
            pending = sess.get("pending_state")
            pending_approval = pending.get("pending_approval") if isinstance(pending, dict) else None
            return {
                "ok": True,
                "session_id": sid,
                "messages": list(sess["display_history"]),
                "pending_approval": pending_approval,
            }
