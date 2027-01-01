"""Unified Tool Registry & Safe Execution Engine for SeerSkin Studio AI Copilot & Local MCP Server.

Exposes 21 strictly scoped tools (read-only inspection, non-destructive previews/part splitting,
AI visual generation, and guarded engine write operations):
- Every mutating tool enforces `ge.detect_running_game_process()` BEFORE execution.
- Every write goes through official engine methods with pristine bundle backups.
- All file paths for AI image reading/writing are restricted under `userdata/exports/`.
- Zero third-party pip dependencies beyond Python 3.13 stdlib + existing project modules.
"""

from __future__ import annotations

from dataclasses import dataclass
import datetime
import io
import os
import re
from typing import Any, Callable, Dict, List, Optional, Tuple
import uuid

from PIL import Image
import UnityPy
from UnityPy.enums import TextureFormat

from . import ai_asset_radar as ar
from . import ai_providers as aip
from . import ai_stickers as astk
from . import atlas_parts as ap
from . import avatar_dressup_studio as ads
from . import builtin_skins as bskins
from . import community_swf as cswf
from . import config_diff_tables as cdt
from . import game_env as ge
from . import media_ui_studio as mus
from . import profile_and_art_studio as pas
from . import profile_manager as prof_m
from . import skin_engine as se
from . import swf_compiler as swfc
from . import theme_pack as tpk
from . import update_radar as ur


class AgentToolError(RuntimeError):
    """Domain error raised when an AI agent tool fails validation or execution."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: str = "",
        suggested_action: str = "",
        extra: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.suggested_action = suggested_action
        self.extra = extra or {}


_TOOL_TITLES: Dict[str, str] = {
    "get_studio_status": "📊 获取软件全局状态",
    "search_pets": "🔍 搜索精灵图鉴",
    "inspect_pet_details": "📋 查询精灵详情",
    "list_active_modifications": "📦 查看已生效修改",
    "list_profiles": "🎛️ 查看整装方案列表",
    "list_pet_videos": "🎞️ 查看大招视频列表",
    "list_builtin_and_community_skins": "✨ 查询内置与社区皮肤",
    "inspect_weekly_update": "🔭 查看周更透视摘要",
    "search_dressup_catalog": "👔 搜索赛尔装扮与坐骑",
    "render_pet_preview": "🖼️ 渲染精灵高清预览",
    "split_pet_parts": "🧩 拆解精灵图集部件",
    "navigate_ui": "🧭 切换软件界面页面",
    "generate_or_edit_image": "🎨 AI 生成 / 改图",
    "swap_pet_skin": "✨ 写入精灵换肤",
    "apply_builtin_skin": "🐉 应用内置作者皮肤",
    "set_video_speed": "⚡ 设置视频倍速",
    "manage_profile": "🎛️ 管理整装方案",
    "dressup_swap": "👔 替换赛尔装扮 / 坐骑",
    "restore_modifications": "↩️ 还原官服文件",
    "reload_inactive_all": "🔄 重载周更失效项",
    "apply_generated_image": "🖌️ 回填图片至游戏",
    "inspect_uploaded_file": "🔎 体检上传文件",
    "install_uploaded_file": "📦 安装上传文件至游戏",
    "install_community_swf": "⚡ 一键下载编译并安装社区 SWF",
    "search_and_play_bgm": "🎵 全游 BGM 电台点歌",
    "search_game_assets": "📡 全游贴图 / 道具表雷达",
    "inspect_bundle_sprites": "🔍 拆包预览贴图联系表",
    "replace_any_ui_sprite": "🖌️ 万能原地替换任意 UI 贴图",
    "send_friendly_sticker": "😸 发送友善互动表情包",
}


@dataclass(frozen=True)
class ToolDef:
    name: str
    description: str
    parameters: Dict[str, Any]
    mutating: bool
    category: str
    handler: Callable[[Any, Dict[str, Any]], Dict[str, Any]]

    @property
    def title(self) -> str:
        return _TOOL_TITLES.get(self.name, self.name)


_ALLOWED_NAV_PAGES: Tuple[str, ...] = (
    "swap",
    "workshop",
    "anim",
    "videos",
    "transform",
    "seerplan",
    "skillfx",
    "modes_sumo",
    "modes_card",
    "modes_lh",
    "mintmark",
    "media",
    "battleui",
    "tier2",
    "profile_art",
    "avatar_dressup",
    "radar",
    "replays",
    "active",
    "settings",
    "logs",
)

_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
_UPLOAD_ALLOWED_EXTS = (
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif",
    ".swf", ".bundle", ".seerskin", ".zip",
    ".mp4", ".mov", ".webm",
    ".mp3", ".wav", ".ogg", ".flac",
)


def _validate_authorized_file_path(
    ctrl: Any,
    raw_path: str,
    *,
    allowed_exts: Optional[Tuple[str, ...]] = None,
    label: str = "文件路径",
) -> str:
    """Validate file path is within `userdata/exports/`, `userdata/temp_uploads/`, or user-staged whitelist."""
    p = str(raw_path or "").strip()
    if not p:
        raise AgentToolError(f"缺少{label}")

    data_root = _data_root(ctrl)
    exports_root = os.path.realpath(os.path.join(data_root, "exports"))
    uploads_root = os.path.realpath(os.path.join(data_root, "temp_uploads"))
    os.makedirs(exports_root, exist_ok=True)
    os.makedirs(uploads_root, exist_ok=True)
    staged_set = getattr(ctrl, "_ai_staged_files", None)
    if not isinstance(staged_set, set):
        staged_set = set()

    candidates: List[str] = []
    if os.path.isabs(p):
        candidates.append(p)
    else:
        candidates.extend(
            [
                os.path.join(exports_root, p),
                os.path.join(exports_root, "ai_generated", p),
                os.path.join(exports_root, "ai_previews", p),
                os.path.join(exports_root, "ai_uploads", p),
                os.path.join(uploads_root, p),
            ]
        )

    resolved = ""
    for cand in candidates:
        real_c = os.path.realpath(cand)
        in_allowed_dir = False
        for root_dir in (exports_root, uploads_root):
            try:
                if os.path.commonpath([root_dir, real_c]) == root_dir:
                    in_allowed_dir = True
                    break
            except ValueError:
                pass
        if not in_allowed_dir and real_c not in staged_set:
            continue
        if os.path.isfile(real_c):
            resolved = real_c
            break

    if not resolved:
        raise AgentToolError(f"{label}无效、不存在或未通过上传渠道授权：{raw_path}")

    ext = os.path.splitext(resolved)[1].lower()
    check_exts = allowed_exts if allowed_exts is not None else _UPLOAD_ALLOWED_EXTS
    if check_exts and ext not in check_exts:
        raise AgentToolError(f"不支持的文件格式（{ext or '无后缀'}），支持：{', '.join(check_exts)}")
    return resolved


# ---------------------------------------------------------------------------
# Internal Helpers & Safety Guards
# ---------------------------------------------------------------------------
def _clean_pid(raw: Any, label: str = "精灵 ID") -> str:
    s = str(raw or "").strip().lstrip("#").strip()
    if not s or not s.isdigit():
        raise AgentToolError(f"无效的{label}：{raw!r}（需要纯数字编号）")
    return str(int(s))


def _ensure_valid_game_root(ctrl: Any) -> str:
    game_root = str(getattr(ctrl, "game_root", "") or "").strip()
    if not game_root or not ge.is_valid_game_root(game_root):
        raise AgentToolError("尚未设置有效的赛尔号游戏目录 (NewSeer)，请先在设置页定位游戏目录")
    return game_root


def _data_root(ctrl: Any) -> str:
    return str(ctrl.engine.data_root)


def _run_exclusive(ctrl: Any, fn: Callable[[], Any]) -> Any:
    runner = getattr(ctrl, "_run_exclusive", None)
    if callable(runner):
        return runner(fn)
    return fn()


def _log(ctrl: Any, msg: str) -> None:
    fn = getattr(ctrl, "log", None)
    if callable(fn):
        try:
            fn(msg)
        except Exception:
            pass


def _validate_exports_image_path(data_root: str, raw_path: str, label: str = "图片路径") -> str:
    """Strictly restrict image paths to existing image files inside `userdata/exports/`."""
    p = str(raw_path or "").strip()
    if not p:
        raise AgentToolError(f"缺少{label}")

    exports_root = os.path.realpath(os.path.join(data_root, "exports"))
    os.makedirs(exports_root, exist_ok=True)

    candidates: List[str] = []
    if os.path.isabs(p):
        candidates.append(p)
    else:
        candidates.extend(
            [
                os.path.join(exports_root, p),
                os.path.join(exports_root, "ai_generated", p),
                os.path.join(exports_root, "ai_previews", p),
            ]
        )

    resolved = ""
    for cand in candidates:
        real_c = os.path.realpath(cand)
        try:
            if os.path.commonpath([exports_root, real_c]) != exports_root:
                continue
        except ValueError:
            continue
        if os.path.isfile(real_c):
            resolved = real_c
            break

    if not resolved:
        # Distinguish path traversal vs missing file
        real_first = os.path.realpath(candidates[0])
        try:
            inside = os.path.commonpath([exports_root, real_first]) == exports_root
        except ValueError:
            inside = False
        if not inside:
            raise AgentToolError(f"{label}越界：仅允许访问工坊导出目录 (userdata/exports/) 下的图片文件")
        raise AgentToolError(f"{label}不存在：{p}")

    ext = os.path.splitext(resolved)[1].lower()
    if ext not in _IMAGE_EXTS:
        raise AgentToolError(f"{label}必须是 PNG/JPG/WEBP 图片文件（当前为 {ext or '无后缀'}）")
    return resolved


def _ensure_previews_dir(data_root: str) -> str:
    d = os.path.join(data_root, "exports", "ai_previews")
    os.makedirs(d, exist_ok=True)
    return d


def _ensure_generated_dir(data_root: str) -> str:
    d = os.path.join(data_root, "exports", "ai_generated")
    os.makedirs(d, exist_ok=True)
    return d


# ---------------------------------------------------------------------------
# Tool Handlers (1 ~ 12: Read-only & Non-destructive Tools)
# ---------------------------------------------------------------------------
def _tool_get_studio_status(ctrl: Any, _args: Dict[str, Any]) -> Dict[str, Any]:
    st = ctrl.get_state()
    droot = _data_root(ctrl)
    prof_info = prof_m.list_profiles(droot)
    active_pid = str(prof_info.get("active_profile_id") or "")
    active_pname = ""
    if active_pid == prof_m.OFFICIAL_CLEAN_ID:
        active_pname = "纯净官版（一键清空）"
    elif active_pid:
        hit = next((p for p in (prof_info.get("profiles") or []) if str(p.get("id")) == active_pid), None)
        if hit:
            active_pname = str(hit.get("name") or "")

    av_entries = (ads.load_avatar_state(droot).get("entries") or [])
    raw_ai_cfg = (getattr(ctrl, "_config", None) or {}).get("ai_config")
    ai_cfg = aip.get_ai_config(raw_ai_cfg, mask_keys=True)

    inactive_summary: List[str] = []
    for it in (st.get("active_swaps") or []):
        if not it.get("live", True):
            inactive_summary.append(f"精灵 #{it.get('target_pid')} {it.get('target_name', '')} ({it.get('live_reason', '未生效')})")
    for it in (st.get("extra_swaps") or []):
        if not it.get("live", True):
            inactive_summary.append(f"模式 {it.get('label') or it.get('id')} ({it.get('live_reason', '未生效')})")
    for it in (st.get("skill_fx_entries") or []):
        if not it.get("live", True):
            inactive_summary.append(f"技能声画 {it.get('label') or it.get('id')} (未生效)")
    for it in (st.get("media_ui_entries") or []):
        if not it.get("live", True):
            inactive_summary.append(f"影音/UI {it.get('label') or it.get('id')} (周更覆盖)")

    prof_cnt = len(prof_info.get("profiles") or [])
    default_prof_label = "尚未创建命名方案（当前为自由配置）" if prof_cnt == 0 else "当前为自由配置（未绑定方案）"

    return {
        "version": st.get("version", ""),
        "game_root": st.get("game_root", ""),
        "game_root_valid": bool(st.get("game_root_valid")),
        "game_running": bool(st.get("game_running")),
        "game_running_process": st.get("game_running", ""),
        "catalog_count": int(st.get("catalog_count") or 0),
        "active_counts": {
            "pet_swaps": len(st.get("active_swaps") or []),
            "extra_swaps": len(st.get("extra_swaps") or []),
            "skill_fx": len(st.get("skill_fx_entries") or []),
            "media_ui": len(st.get("media_ui_entries") or []),
            "mintmarks": len(st.get("mintmark_entries") or []),
            "profile_art": len(st.get("profile_art_entries") or []),
            "avatar_dressup": len(av_entries),
            "battle_result_active": bool((st.get("battle_result_active") or {}).get("active")),
        },
        "inactive_count": int(st.get("inactive_count") or 0),
        "inactive_summary": inactive_summary[:10],
        "active_profile_id": active_pid,
        "active_profile_name": active_pname or default_prof_label,
        "profile_count": prof_cnt,
        "ai_image_enabled": bool((ai_cfg.get("image") or {}).get("enabled")),
        "ai_image_has_key": bool((ai_cfg.get("image") or {}).get("has_key")),
    }


def _tool_search_pets(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    _ensure_valid_game_root(ctrl)
    query = str(args.get("query") or "").strip()
    filt = str(args.get("filter") or "all").strip().lower()
    filt_map = {
        "all": "all",
        "cached": "cached",
        "uncached": "uncached",
        "skin": "skin",
        "spine": "spine",
        "transform": "transform",
        "fly_pet": "ui_flypet",
        "ui_flypet": "ui_flypet",
    }
    mapped_filt = filt_map.get(filt, "all")
    limit = max(1, min(40, int(args.get("limit") or 15)))

    res = ctrl.api_catalog({"query": query, "filter": mapped_filt, "limit": limit, "offset": 0})
    compact_items = []
    for it in res.get("items") or []:
        compact_items.append(
            {
                "id": str(it.get("id") or ""),
                "name": str(it.get("name") or ""),
                "kind_tag": str(it.get("kind_tag") or ""),
                "cached": bool(it.get("has_model") or it.get("model_kind") == "skilltimeline"),
                "model_kind": str(it.get("model_kind") or ""),
                "transform_id": str(it.get("transform") or ""),
                "base_form_id": str(it.get("base_form_id") or ""),
                "real_id": str(it.get("real_id") or ""),
                "special_note": str(it.get("special_note") or ""),
            }
        )
    return {
        "query": query,
        "filter": filt,
        "total": int(res.get("total") or 0),
        "returned": len(compact_items),
        "items": compact_items,
    }


def _tool_inspect_pet_details(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    game_root = _ensure_valid_game_root(ctrl)
    pid = _clean_pid(args.get("pid"))
    cat_item = ctrl.engine.get_catalog_item(game_root, pid)

    transform_info: Dict[str, Any] = {"has_transform": False}
    if cat_item:
        trans_id = str(cat_item.get("transform") or "").strip()
        base_id = str(cat_item.get("base_form_id") or "").strip()
        if trans_id:
            t_item = ctrl.engine.get_catalog_item(game_root, trans_id)
            transform_info = {
                "has_transform": True,
                "role": "base_form",
                "base_pid": pid,
                "transform_pid": trans_id,
                "transform_name": (t_item or {}).get("name") or f"#{trans_id}",
            }
        elif base_id:
            b_item = ctrl.engine.get_catalog_item(game_root, base_id)
            transform_info = {
                "has_transform": True,
                "role": "transformed_form",
                "base_pid": base_id,
                "base_name": (b_item or {}).get("name") or f"#{base_id}",
                "transform_pid": pid,
            }

    bundle_info: Optional[Dict[str, Any]] = None
    bundle_error = ""
    try:
        bundle_info = ctrl.engine.inspect_pet_bundle(game_root, pid)
    except Exception as e:
        bundle_error = str(e)

    video_info: Optional[Dict[str, Any]] = None
    try:
        v = ctrl.engine.get_pet_video_info(game_root, pid)
        if v:
            video_info = v
    except Exception:
        pass

    st = ctrl.get_state()
    active_mods = [
        x for x in (st.get("active_swaps") or []) if str(x.get("target_pid") or "") == pid
    ]

    return {
        "pid": pid,
        "name": (cat_item or {}).get("name") or f"#{pid}",
        "catalog_item": cat_item,
        "transform_info": transform_info,
        "cached": bundle_info is not None,
        "bundle_info": bundle_info,
        "bundle_note": bundle_error,
        "supports_video": video_info is not None,
        "video_info": video_info,
        "is_modded": len(active_mods) > 0,
        "active_modifications": active_mods,
    }


def _tool_list_active_modifications(ctrl: Any, _args: Dict[str, Any]) -> Dict[str, Any]:
    st = ctrl.get_state()
    droot = _data_root(ctrl)
    av_entries = ads.load_avatar_state(droot).get("entries") or []

    inactive_items: List[Dict[str, Any]] = []
    pet_swaps = []
    for x in st.get("active_swaps") or []:
        row = {
            "target_pid": x.get("target_pid"),
            "target_name": x.get("target_name"),
            "skin_pid": x.get("skin_pid"),
            "skin_name": x.get("skin_name"),
            "kind": x.get("kind"),
            "is_video": bool(x.get("is_video")),
            "live": bool(x.get("live", True)),
            "live_reason": x.get("live_reason", ""),
            "time": x.get("time", ""),
        }
        pet_swaps.append(row)
        if not row["live"]:
            inactive_items.append({"domain": "pet_swap", "label": f"{row['target_name']}(#{row['target_pid']})", "reason": row["live_reason"]})

    extra_swaps = []
    for x in st.get("extra_swaps") or []:
        row = {
            "id": x.get("id"),
            "mode": x.get("mode"),
            "label": x.get("label") or x.get("target_name") or x.get("id"),
            "live": bool(x.get("live", True)),
            "live_reason": x.get("live_reason", ""),
        }
        extra_swaps.append(row)
        if not row["live"]:
            inactive_items.append({"domain": "extra_mode", "label": str(row["label"]), "reason": row["live_reason"]})

    media_ui = []
    for x in st.get("media_ui_entries") or []:
        row = {
            "id": x.get("id"),
            "kind": x.get("kind"),
            "label": x.get("label") or x.get("slot_id") or x.get("id"),
            "source_desc": x.get("source_desc") or "",
            "live": bool(x.get("live", True)),
        }
        media_ui.append(row)
        if not row["live"]:
            inactive_items.append({"domain": "media_ui", "label": str(row["label"]), "reason": "周更后需重载"})

    skill_fx = []
    for x in st.get("skill_fx_entries") or []:
        row = {
            "id": x.get("id"),
            "pet_id": x.get("pet_id"),
            "pet_name": x.get("pet_name"),
            "kind": x.get("kind"),
            "live": bool(x.get("live", True)),
            "live_reason": x.get("live_reason", ""),
        }
        skill_fx.append(row)
        if not row["live"]:
            inactive_items.append({"domain": "skill_fx", "label": f"{row['pet_name'] or row['pet_id']}", "reason": row["live_reason"]})

    avatar_dressup = [
        {
            "id": e.get("id"),
            "kind": e.get("kind"),
            "label": e.get("label") or e.get("target_id"),
            "source_desc": e.get("source_desc") or "",
        }
        for e in av_entries
    ]

    return {
        "pet_swaps": pet_swaps,
        "extra_swaps": extra_swaps,
        "skill_fx": skill_fx,
        "media_ui": media_ui,
        "mintmarks_count": len(st.get("mintmark_entries") or []),
        "profile_art_count": len(st.get("profile_art_entries") or []),
        "avatar_dressup": avatar_dressup,
        "battle_result_active": bool((st.get("battle_result_active") or {}).get("active")),
        "inactive_count": int(st.get("inactive_count") or len(inactive_items)),
        "inactive_items": inactive_items,
    }


def _tool_list_profiles(ctrl: Any, _args: Dict[str, Any]) -> Dict[str, Any]:
    res = prof_m.list_profiles(_data_root(ctrl))
    compact = [
        {
            "id": p.get("id"),
            "name": p.get("name"),
            "icon": p.get("icon"),
            "note": p.get("note", ""),
            "total_items": int(p.get("total_items") or 0),
            "counts": p.get("counts") or {},
            "updated_at": p.get("updated_at", ""),
            "is_active": bool(p.get("is_active")),
        }
        for p in (res.get("profiles") or [])
    ]
    return {
        "active_profile_id": res.get("active_profile_id") or "",
        "official_slot": res.get("official_slot"),
        "profiles": compact,
        "count": len(compact),
    }


def _tool_list_pet_videos(ctrl: Any, _args: Dict[str, Any]) -> Dict[str, Any]:
    game_root = _ensure_valid_game_root(ctrl)
    items = ctrl.engine.list_all_pet_videos(game_root)
    return {
        "count": len(items),
        "items": items,
    }


def _tool_list_builtin_and_community_skins(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    query = str(args.get("query") or "").strip().lower()
    source = str(args.get("source") or "all").strip().lower()
    if source not in ("all", "builtin", "community"):
        source = "all"

    game_root = ctrl.game_root if ge.is_valid_game_root(ctrl.game_root) else None
    builtin_out: List[Dict[str, Any]] = []
    community_out: List[Dict[str, Any]] = []

    if source in ("all", "builtin"):
        for it in bskins.list_builtin_skins(game_root):
            hay = " ".join(
                [
                    str(it.get("id") or ""),
                    str(it.get("title") or ""),
                    str(it.get("pid") or ""),
                    str(it.get("desc") or ""),
                    str(it.get("author") or ""),
                ]
            ).lower()
            if query and query not in hay:
                continue
            builtin_out.append(
                {
                    "id": it.get("id"),
                    "title": it.get("title"),
                    "pid": str(it.get("pid") or ""),
                    "author": it.get("author", ""),
                    "desc": it.get("desc", ""),
                    "cached": bool(it.get("cached")),
                }
            )

    if source in ("all", "community"):
        cat = cswf.load_community_catalog(_data_root(ctrl), refresh_remote=False)
        for it in cat.get("items") or []:
            hay = " ".join(
                [
                    str(it.get("id") or ""),
                    str(it.get("title") or ""),
                    str(it.get("author") or ""),
                    str(it.get("category") or ""),
                    " ".join(str(t) for t in (it.get("tags") or [])),
                ]
            ).lower()
            if query and query not in hay:
                continue
            community_out.append(
                {
                    "id": it.get("id"),
                    "title": it.get("title"),
                    "category": it.get("category", ""),
                    "author": it.get("author", ""),
                    "size_kb": int((int(it.get("size_bytes") or 0)) // 1024),
                    "downloaded": bool(it.get("downloaded")),
                    "compiled_bundle": it.get("compiled_bundle") or "",
                }
            )

    return {
        "query": query,
        "source": source,
        "builtin_count": len(builtin_out),
        "builtin_skins": builtin_out,
        "community_count": len(community_out),
        "community_swf_skins": community_out[:50],
    }


def _tool_inspect_weekly_update(ctrl: Any, _args: Dict[str, Any]) -> Dict[str, Any]:
    game_root = _ensure_valid_game_root(ctrl)
    droot = _data_root(ctrl)

    snaps = ur.list_radar_snapshots(game_root, droot).get("packages") or {}
    latest = ur.get_latest_additions_overview(game_root, droot)

    manifest_diffs: Dict[str, Any] = {}
    for pkg in ("PetAnimPackage", "DefaultPackage"):
        vers = snaps.get(pkg) or []
        if len(vers) >= 2:
            try:
                d = ur.diff_radar_versions(game_root, droot, pkg, vers[1]["version"], vers[0]["version"])
                manifest_diffs[pkg] = {
                    "old_ver": d.get("old_label"),
                    "new_ver": d.get("new_label"),
                    "summary": d.get("summary"),
                    "new_pets": (d.get("new_pets") or [])[:20],
                    "top_categories": [
                        {"label": c.get("label"), "count": len(c.get("items") or [])}
                        for c in (d.get("categories") or [])[:8]
                    ],
                }
            except Exception:
                pass

    config_diff_summary: Optional[Dict[str, Any]] = None
    try:
        cdt.capture_current_config_snapshot(game_root, droot, force=False)
        c_snaps = cdt.discover_config_snapshots(game_root, droot)
        if isinstance(c_snaps, list) and len(c_snaps) >= 2:
            v_new = str(c_snaps[0].get("version") or "")
            v_old = str(c_snaps[1].get("version") or "")
            if v_new and v_old:
                cd = cdt.diff_config_versions(game_root, droot, v_old, v_new)
                config_diff_summary = {
                    "old_ver": v_old,
                    "new_ver": v_new,
                    "summary": cd.get("summary") or {},
                    "added_monsters_sample": [
                        {"id": m.get("id"), "name": m.get("name")}
                        for m in ((cd.get("monsters") or {}).get("added") or [])[:15]
                    ],
                }
    except Exception:
        pass

    return {
        "snapshot_counts": {k: len(v) for k, v in snaps.items()},
        "manifest_diffs": manifest_diffs,
        "config_diff": config_diff_summary,
        "latest_pets": (latest.get("latest_pets") or [])[:12],
        "latest_skins": (latest.get("latest_skins") or [])[:12],
        "latest_mintmarks_count": len(latest.get("latest_mintmarks") or []),
        "latest_namecards_count": len(latest.get("latest_namecards") or []),
    }


def _tool_search_dressup_catalog(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    game_root = _ensure_valid_game_root(ctrl)
    droot = _data_root(ctrl)
    kind = str(args.get("kind") or "suit").strip().lower()
    query = str(args.get("query") or "").strip()
    limit = max(1, min(50, int(args.get("limit") or 20)))

    if kind == "suit":
        res = ads.list_suits(game_root, droot, query=query, limit=limit, offset=0)
        items = [
            {
                "id": str(it.get("suit_id") if it.get("suit_id") is not None else (it.get("id") or "")),
                "suit_id": it.get("suit_id"),
                "name": it.get("name", ""),
                "part_count": len(it.get("cloth_ids") or []),
                "cached_parts": int(it.get("cached_parts_count") if it.get("cached_parts_count") is not None else (it.get("cached_parts") or 0)),
                "cached": bool(it.get("cached")),
                "modified": bool(it.get("modified")),
            }
            for it in (res.get("items") or [])
        ]
        return {"kind": "suit", "total": int(res.get("total") or len(items)), "items": items}

    if kind == "fly_mount":
        res = ads.list_fly_mounts(game_root, droot, query=query)
        items = [
            {
                "id": str(it.get("id") or ""),
                "name": it.get("name", ""),
                "cached": bool(it.get("cached")),
                "modified": bool(it.get("modified")),
            }
            for it in (res.get("items") or [])[:limit]
        ]
        return {"kind": "fly_mount", "total": int(res.get("total") or len(items)), "items": items}

    if kind == "nono":
        res = ads.list_nono_targets(game_root, droot)
        ql = query.lower()
        all_items = res.get("items") or []
        if ql:
            all_items = [
                it
                for it in all_items
                if ql in str(it.get("name") or "").lower()
                or ql in str(it.get("target_key") or "").lower()
                or ql in str(it.get("category") or "").lower()
            ]
        items = [
            {
                "target_key": it.get("target_key"),
                "name": it.get("name"),
                "category": it.get("category"),
                "modified": bool(it.get("modified")),
            }
            for it in all_items[:limit]
        ]
        return {"kind": "nono", "total": len(all_items), "items": items}

    if kind == "part":
        res = ads.list_cloth_parts(game_root, droot, query=query, limit=limit, offset=0)
        items = [
            {
                "id": str(it.get("id_str") or it.get("cloth_id") or it.get("id") or ""),
                "cloth_id": it.get("cloth_id"),
                "name": it.get("name", ""),
                "part_type": it.get("part") or it.get("part_type") or "",
                "part_label": it.get("part_label", ""),
                "suit_name": it.get("suit_name", ""),
                "cached": bool(it.get("cached")),
                "modified": bool(it.get("modified")),
            }
            for it in (res.get("items") or [])
        ]
        return {"kind": "part", "total": int(res.get("total") or len(items)), "items": items}

    raise AgentToolError(f"不支持的装扮类别：{kind}（支持 suit / fly_mount / nono / part）")


def _tool_render_pet_preview(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    game_root = _ensure_valid_game_root(ctrl)
    droot = _data_root(ctrl)
    pid = _clean_pid(args.get("pid"))
    mode = str(args.get("mode") or "live").strip().lower()
    if mode not in ("live", "orig"):
        mode = "live"
    size = max(128, min(1024, int(args.get("size") or 512)))

    cat_item = ctrl.engine.get_catalog_item(game_root, pid) or {}
    pet_name = str(cat_item.get("name") or f"#{pid}")
    is_spine = bool(
        str(cat_item.get("anim_kind") or "").lower() == "spine"
        or "spine" in str(cat_item.get("render_mode") or "").lower()
    )

    source_kind = "battle_standby"
    fallback_note = ""
    png_bytes = ctrl.engine.get_pet_thumb_png(
        game_root,
        pid,
        prefer_live=(mode == "live"),
        prefer_orig=(mode == "orig"),
        size=size,
    )

    # For Spine 4.0 / SkillTimeline pets (no static SwfClipAsset frame) or uncached battle packs,
    # fall back to official transparent HD full-body portrait (`pet_body`) first, then `pet_half`, then head!
    if not png_bytes:
        art_b = pas.get_pet_art_preview_png(game_root, droot, "pet_body", pid, full=True)
        art_kind_used = "pet_body"
        if not art_b:
            art_b = pas.get_pet_art_preview_png(game_root, droot, "pet_half", pid, full=True)
            art_kind_used = "pet_half"
        if art_b:
            with Image.open(io.BytesIO(art_b)) as im_art:
                im_rgba = im_art.convert("RGBA")
                if max(im_rgba.size) > size:
                    im_rgba.thumbnail((size, size), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                im_rgba.save(buf, format="PNG", compress_level=2)
                png_bytes = buf.getvalue()
            source_kind = "official_full_body_art" if art_kind_used == "pet_body" else "official_half_art"
            art_lbl = "官方高清全身透明立绘" if art_kind_used == "pet_body" else "官方半身立绘"
            if is_spine:
                fallback_note = f"该精灵采用 Spine 4.0 动态骨骼模型，已为你提取{art_lbl}（如需查看 60FPS 动态演出，可前往「动画预览」页）"
            else:
                fallback_note = f"已提取该精灵的{art_lbl}作为高清预览"

    if not png_bytes:
        png_bytes = ctrl.engine.get_head_png(game_root, pid, prefer_live=(mode == "live"))
        if png_bytes:
            source_kind = "head_avatar"
            fallback_note = (
                "该精灵为 Spine 4.0 骨骼模型且本地未找到全身立绘，已回退渲染 200×200 头像"
                if is_spine
                else "该精灵本地尚未缓存战斗模型包与立绘，已自动回退渲染头像预览"
            )

    if not png_bytes:
        raise AgentToolError(f"无法渲染精灵 #{pid} 的预览图：本地尚未缓存其模型包、立绘与头像，请先在游戏中查看或通过图鉴缓存")

    with Image.open(io.BytesIO(png_bytes)) as im0:
        w, h = im0.size

    pdir = _ensure_previews_dir(droot)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    fn = f"pet_{pid}_{mode}_{ts}_{uuid.uuid4().hex[:4]}.png"
    abs_path = os.path.abspath(os.path.join(pdir, fn))
    ge.atomic_write_bytes(abs_path, png_bytes)

    mode_lbl = {
        "battle_standby": "当前实机待机" if mode == "live" else "官服原版待机",
        "official_full_body_art": "官方高清全身立绘",
        "official_half_art": "官方半身立绘",
        "head_avatar": "精灵头像",
    }.get(source_kind, "预览")
    return {
        "pid": pid,
        "name": pet_name,
        "mode": mode,
        "source_kind": source_kind,
        "path": abs_path,
        "filename": fn,
        "width": w,
        "height": h,
        "note": fallback_note,
        "_preview_images": [
            {
                "url": f"/api/ai_media/previews/{fn}",
                "label": f"{pet_name} (#{pid}) · {mode_lbl} ({w}×{h})",
                "path": abs_path,
            }
        ],
    }


def _tool_split_pet_parts(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    game_root = _ensure_valid_game_root(ctrl)
    droot = _data_root(ctrl)
    pid = _clean_pid(args.get("pid"))

    meta = _run_exclusive(ctrl, lambda: ap.split_pet_atlas_parts(game_root, droot, pid, log=ctrl.log))
    parts_raw = meta.get("parts") or []
    orients: Dict[str, str] = {}
    try:
        orients = ap._estimate_ft_part_orientations(game_root, pid, parts_raw)
    except Exception:
        pass

    parts_dir = str(meta.get("parts_dir") or "")
    compact_parts = []
    for p in parts_raw:
        fn = str(p.get("filename") or "")
        rect = p.get("rect") or [0, 0, 0, 0]
        pw = int(p.get("width") or (rect[2] - rect[0]))
        ph = int(p.get("height") or (rect[3] - rect[1]))
        compact_parts.append(
            {
                "id": p.get("id"),
                "filename": fn,
                "group": p.get("group", "body"),
                "width": pw,
                "height": ph,
                "orient": orients.get(str(p.get("id") or ""), "正向"),
                "path": os.path.abspath(os.path.join(parts_dir, fn)) if fn else "",
            }
        )

    preview_images: List[Dict[str, str]] = []
    ref_map_path = str(meta.get("reference_map") or "")
    if ref_map_path and os.path.isfile(ref_map_path):
        pdir = _ensure_previews_dir(droot)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        ref_fn = f"parts_ref_{pid}_{ts}.png"
        dst_ref = os.path.join(pdir, ref_fn)
        try:
            with open(ref_map_path, "rb") as rf:
                ge.atomic_write_bytes(dst_ref, rf.read())
            preview_images.append(
                {
                    "url": f"/api/ai_media/previews/{ref_fn}",
                    "label": f"精灵 #{pid} 部件编号总览图",
                    "path": os.path.abspath(dst_ref),
                }
            )
        except Exception:
            pass

    return {
        "pid": pid,
        "method": meta.get("method", ""),
        "out_dir": meta.get("out_dir", ""),
        "parts_dir": parts_dir,
        "part_count": len(compact_parts),
        "reference_map_path": ref_map_path,
        "parts": compact_parts[:80],
        "_preview_images": preview_images,
    }


_NAV_PAGE_LABELS: Dict[str, str] = {
    "swap": "自由换肤 & 图鉴",
    "workshop": "皮肤工坊 & SWF",
    "anim": "动画预览 & GIF",
    "videos": "技能视频 & 倍速",
    "transform": "多形态改调用",
    "seerplan": "赛尔计划大招影院",
    "skillfx": "技能大招 & 配音台",
    "modes_sumo": "苏摩全能工作台",
    "modes_card": "群星牌换肤",
    "modes_lh": "小小精灵工坊",
    "mintmark": "刻印贴图 & 品质",
    "media": "首页 · 大厅 & BGM",
    "battleui": "对战界面换肤",
    "tier2": "巅峰 · 背包 & 小屋",
    "profile_art": "名片 · 表情 & 精灵立绘",
    "avatar_dressup": "赛尔装扮 & 坐骑",
    "radar": "周更透视镜",
    "replays": "巅峰回放管理",
    "active": "已生效 & 还原",
    "settings": "官方体检 & 设置",
    "logs": "运行日志",
}


def _tool_navigate_ui(_ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    page = str(args.get("page") or "").strip()
    if page not in _ALLOWED_NAV_PAGES:
        raise AgentToolError(
            f"不支持的目标页面：{page}",
            reason_code="INVALID_PARAM",
            suggested_action=f"请使用有效页面标识：{', '.join(_ALLOWED_NAV_PAGES)}",
        )
    pid = str(args.get("pid") or "").strip().lstrip("#")
    page_cn = _NAV_PAGE_LABELS.get(page, page)
    return {
        "ok": True,
        "page": page,
        "page_label": page_cn,
        "pid": pid,
        "message": f"已将主界面切换至「{page_cn}」" + (f"（并定位精灵 #{pid}）" if pid else ""),
        "_ui_action": {"navigate": page, "pid": pid},
    }


# ---------------------------------------------------------------------------
# Tool Handlers (13 ~ 19: Guarded Mutating Operations)
# ---------------------------------------------------------------------------
def _tool_swap_pet_skin(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    game_root = _ensure_valid_game_root(ctrl)
    raw_targets = args.get("target_pids")
    if isinstance(raw_targets, list):
        target_pids = [_clean_pid(x, "目标精灵 ID") for x in raw_targets if str(x).strip()]
    elif isinstance(raw_targets, str):
        target_pids = [_clean_pid(x, "目标精灵 ID") for x in re.split(r"[,，\s]+", raw_targets.strip()) if x.strip()]
    else:
        target_pids = []
    if not target_pids:
        raise AgentToolError("请提供至少一个目标精灵 ID (target_pids)")

    skin_pid = _clean_pid(args.get("skin_pid"), "目标外观皮肤 ID")
    sync_head = bool(args.get("sync_head", True))
    auto_transform = bool(args.get("auto_transform", True))

    items: List[Tuple[str, str, Optional[str]]] = []
    paired_transforms: List[Tuple[str, str]] = []
    skin_item = ctrl.engine.get_catalog_item(game_root, skin_pid)
    skin_trans = str((skin_item or {}).get("transform") or "").strip()

    for tpid in target_pids:
        items.append((tpid, skin_pid, None))
        if auto_transform and skin_trans:
            t_item = ctrl.engine.get_catalog_item(game_root, tpid)
            t_trans = str((t_item or {}).get("transform") or "").strip()
            if t_trans and t_trans != tpid:
                items.append((t_trans, skin_trans, t_trans))
                paired_transforms.append((t_trans, skin_trans))

    res = _run_exclusive(
        ctrl,
        lambda: ctrl.engine.swap_batch(
            game_root,
            items,
            sync_head=sync_head,
            inherit_moves=True,
            log=ctrl.log,
        ),
    )
    return {
        "ok": True,
        "target_pids": target_pids,
        "skin_pid": skin_pid,
        "sync_head": sync_head,
        "paired_transforms": paired_transforms,
        "result": res,
        "message": f"已完成换肤：{', '.join('#' + p for p in target_pids)} → #{skin_pid}"
        + (f"（含 {len(paired_transforms)} 对双形态变形同步）" if paired_transforms else ""),
    }


def _tool_apply_builtin_skin(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    game_root = _ensure_valid_game_root(ctrl)
    droot = _data_root(ctrl)
    skin_id = str(args.get("skin_id") or "").strip()
    if not skin_id:
        raise AgentToolError("请提供内置自制皮肤 ID (skin_id)")
    # Friendly fallback: if the model passed a community SWF catalog ID by mistake, route cleanly!
    all_builtins = {str(it.get("id") or "") for it in (bskins.list_builtin_skins(None) or [])}
    if skin_id not in all_builtins:
        cat_items = (cswf.load_community_catalog(droot, refresh_remote=False).get("items") or [])
        if any(str(it.get("id") or "") == skin_id for it in cat_items):
            return _tool_install_community_swf(
                ctrl,
                {
                    "swf_id": skin_id,
                    "target_pid": args.get("target_pid"),
                    "quality": args.get("quality") or "hd_4k",
                },
            )
    sync_head = bool(args.get("sync_head", True))
    raw_tpid = str(args.get("target_pid") or "").strip().lstrip("#")
    target_pid = _clean_pid(raw_tpid, "目标精灵 ID") if raw_tpid else ""

    manifest, _ = bskins.load_builtin_manifest(skin_id)
    native_pid = str(manifest.get("pid") or "").strip()
    title = str(manifest.get("title") or skin_id)

    if not target_pid or target_pid == native_pid:
        res = _run_exclusive(
            ctrl,
            lambda: bskins.apply_builtin_skin(
                ctrl.engine,
                game_root,
                skin_id,
                sync_head=sync_head,
                log=ctrl.log,
            ),
        )
        return {
            "ok": True,
            "skin_id": skin_id,
            "title": title,
            "target_pid": native_pid,
            "sync_head": sync_head,
            "result": res,
            "message": f"已为原生目标精灵 #{native_pid} 应用内置自制皮肤「{title}」",
        }

    # Cross-pet install: patch pristine native bundle in memory, save to exports, install onto target_pid
    def _cross_apply() -> Dict[str, Any]:
        _, tex_name, atlas_im, head_bytes = bskins.build_builtin_patched_atlas(game_root, droot, skin_id)
        pristine_bp = bskins._locate_pristine_bundle_path(game_root, droot, native_pid)
        with open(pristine_bp, "rb") as f:
            env = UnityPy.load(f.read())
        replaced = False
        for obj in env.objects:
            if obj.type.name != "Texture2D":
                continue
            tex = obj.read()
            if not tex_name or tex.m_Name == tex_name:
                tex.image = atlas_im.convert("RGBA")
                tex.m_TextureFormat = TextureFormat.RGBA32
                if hasattr(tex, "m_StreamData") and tex.m_StreamData is not None:
                    tex.m_StreamData.offset = 0
                    tex.m_StreamData.size = 0
                    tex.m_StreamData.path = ""
                tex.save()
                replaced = True
                break
        if not replaced:
            raise AgentToolError(f"内置皮肤 {skin_id} 的图集贴图 {tex_name} 写入失败")
        out_dir = os.path.join(droot, "exports", "builtin_applied")
        os.makedirs(out_dir, exist_ok=True)
        tmp_bundle = os.path.join(out_dir, f"{skin_id}_for_{target_pid}.bundle")
        ge.atomic_write_bytes(tmp_bundle, env.file.save(packer="lz4"))
        return ctrl.engine.install_custom_bundle(
            game_root,
            target_pid,
            tmp_bundle,
            custom_head_png=(head_bytes if sync_head else None),
            source_label=f"{title} (跨宠)",
            log=ctrl.log,
        )

    res = _run_exclusive(ctrl, _cross_apply)
    return {
        "ok": True,
        "skin_id": skin_id,
        "title": title,
        "target_pid": target_pid,
        "native_pid": native_pid,
        "sync_head": sync_head,
        "result": res,
        "message": f"已将内置自制皮肤「{title}」安全封装并应用到精灵 #{target_pid}",
    }


def _tool_set_video_speed(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    game_root = _ensure_valid_game_root(ctrl)
    droot = _data_root(ctrl)
    mode = str(args.get("mode") or "single_pet").strip().lower()
    sync_timeline = bool(args.get("sync_timeline", True))

    if mode == "login_takeoff_10x":
        spd = float(args.get("speed") or 10.0)
        spd = max(1.0, min(15.0, spd))
        res = _run_exclusive(
            ctrl,
            lambda: mus.apply_login_takeoff_fast_skip(game_root, droot, speed=spd, log=ctrl.log),
        )
        return {
            "ok": True,
            "mode": mode,
            "speed": spd,
            "result": res,
            "message": f"已对登录飞船起飞/跃迁三段过场视频应用 {spd:g}x 极速跳过",
        }

    spd = float(args.get("speed") or 3.0)
    if spd < 0.5 or spd > 8.0:
        raise AgentToolError(f"精灵大招视频倍速需在 0.5 ~ 8.0 之间（收到 {spd}）")

    if mode == "all_pets":
        res = _run_exclusive(
            ctrl,
            lambda: ctrl.engine.set_all_pet_videos_speed(
                game_root, spd, sync_timeline=sync_timeline, log=ctrl.log
            ),
        )
        return {
            "ok": True,
            "mode": mode,
            "speed": spd,
            "sync_timeline": sync_timeline,
            "result": res,
            "message": f"已一键将全部已缓存精灵大招视频设置为 {spd:g}x 倍速",
        }

    if mode == "single_pet":
        pid = _clean_pid(args.get("pid"), "视频精灵 ID")
        res = _run_exclusive(
            ctrl,
            lambda: ctrl.engine.set_pet_video_speed(
                game_root, pid, spd, sync_timeline=sync_timeline, log=ctrl.log
            ),
        )
        return {
            "ok": True,
            "mode": mode,
            "pid": pid,
            "speed": spd,
            "sync_timeline": sync_timeline,
            "result": res,
            "message": f"已将精灵 #{pid} 的大招视频设置为 {spd:g}x 倍速",
        }

    raise AgentToolError(f"不支持的视频变速模式：{mode}（支持 single_pet / all_pets / login_takeoff_10x）")


def _resolve_profile_id(data_root: str, profile_id: str, name: str) -> str:
    pid = str(profile_id or "").strip()
    if pid == prof_m.OFFICIAL_CLEAN_ID:
        return pid
    idx = prof_m.list_profiles(data_root)
    profiles = idx.get("profiles") or []
    if pid:
        if any(str(p.get("id")) == pid for p in profiles):
            return pid
    nm = str(name or "").strip()
    if nm in ("纯净官版", "官版", "清空", "还原全部", prof_m.OFFICIAL_CLEAN_ID):
        return prof_m.OFFICIAL_CLEAN_ID
    if nm:
        for p in profiles:
            if str(p.get("name") or "").strip().lower() == nm.lower():
                return str(p["id"])
        for p in profiles:
            if nm.lower() in str(p.get("name") or "").lower():
                return str(p["id"])
    raise AgentToolError(f"未找到匹配的本地整装方案：{profile_id or name}")


def _tool_manage_profile(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    droot = _data_root(ctrl)
    action = str(args.get("action") or "").strip().lower()
    name = str(args.get("name") or "").strip()
    profile_id = str(args.get("profile_id") or "").strip()
    note = str(args.get("note") or "").strip()
    icon = str(args.get("icon") or "🎭").strip()

    if action == "save":
        game_root = _ensure_valid_game_root(ctrl)
        if not name:
            raise AgentToolError("保存方案时请提供方案名称 (name)")
        res = _run_exclusive(
            ctrl,
            lambda: prof_m.save_current_as_profile(
                game_root, droot, name=name, note=note, icon=icon, overwrite_id=profile_id
            ),
        )
        _log(ctrl, f"[AI副驾驶] {res.get('message', '')}")
        return {"ok": True, "action": "save", **res}

    if action == "switch":
        game_root = _ensure_valid_game_root(ctrl)
        target_id = _resolve_profile_id(droot, profile_id, name)
        res = _run_exclusive(
            ctrl,
            lambda: prof_m.switch_profile(game_root, droot, target_id, clean_first=True, log=ctrl.log),
        )
        return {"ok": True, "action": "switch", **res}

    if action == "delete":
        target_id = _resolve_profile_id(droot, profile_id, name)
        res = _run_exclusive(ctrl, lambda: prof_m.delete_profile(droot, target_id))
        _log(ctrl, f"[AI副驾驶] {res.get('message', '')}")
        return {"ok": True, "action": "delete", **res}

    raise AgentToolError(f"不支持的方案操作：{action}（支持 save / switch / delete）")


def _tool_dressup_swap(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    game_root = _ensure_valid_game_root(ctrl)
    droot = _data_root(ctrl)
    kind = str(args.get("kind") or "").strip().lower()
    target_id = str(args.get("target_id") or "").strip()
    source_id = str(args.get("source_id") or "").strip()
    if not target_id or not source_id:
        raise AgentToolError("请同时提供 target_id 与 source_id")

    if kind == "suit":
        tid = int(_clean_pid(target_id, "目标套装 ID"))
        sid = int(_clean_pid(source_id, "源套装 ID"))
        res = _run_exclusive(ctrl, lambda: ads.swap_suit(game_root, droot, tid, sid, log=ctrl.log))
        return {"ok": True, "kind": "suit", "target_id": str(tid), "source_id": str(sid), "result": res}

    if kind == "part":
        tid = int(_clean_pid(target_id, "目标装扮单件 ID"))
        sid = int(_clean_pid(source_id, "源装扮单件 ID"))
        res = _run_exclusive(ctrl, lambda: ads.swap_cloth_part(game_root, droot, tid, sid, log=ctrl.log))
        return {"ok": True, "kind": "part", "target_id": str(tid), "source_id": str(sid), "result": res}

    if kind == "fly_mount":
        res = _run_exclusive(
            ctrl, lambda: ads.swap_fly_mount(game_root, droot, target_id, source_id, log=ctrl.log)
        )
        return {"ok": True, "kind": "fly_mount", "target_id": target_id, "source_id": source_id, "result": res}

    if kind == "follow_pet":
        tpid = _clean_pid(target_id, "目标跟随精灵 ID")
        spid = _clean_pid(source_id, "源跟随精灵 ID")
        res = _run_exclusive(
            ctrl, lambda: ads.swap_follow_pet(game_root, droot, tpid, spid, log=ctrl.log)
        )
        return {"ok": True, "kind": "follow_pet", "target_id": tpid, "source_id": spid, "result": res}

    if kind == "nono":
        # Allow either a safe exports image path or another NoNo target_key
        img_path = ""
        if any(source_id.lower().endswith(ext) for ext in _IMAGE_EXTS) or os.path.sep in source_id or "/" in source_id:
            img_path = _validate_exports_image_path(droot, source_id, label="NoNo 贴图路径")
        else:
            raw_png = ads.extract_preview_png(game_root, droot, "nono", source_id)
            if not raw_png:
                raise AgentToolError(f"无法提取源 NoNo ({source_id}) 的贴图，请确认目标 key 或传入导出图片路径")
            tmp_dir = _ensure_previews_dir(droot)
            img_path = os.path.join(tmp_dir, f"nono_src_{uuid.uuid4().hex[:8]}.png")
            ge.atomic_write_bytes(img_path, raw_png)

        res = _run_exclusive(
            ctrl, lambda: ads.replace_nono_texture(game_root, droot, target_id, img_path, log=ctrl.log)
        )
        return {"ok": True, "kind": "nono", "target_id": target_id, "source_id": source_id, "result": res}

    raise AgentToolError(f"不支持的装扮替换类别：{kind}（支持 suit / fly_mount / follow_pet / nono / part）")


def _tool_restore_modifications(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    game_root = _ensure_valid_game_root(ctrl)
    droot = _data_root(ctrl)
    scope = str(args.get("scope") or "pet").strip().lower()
    head_only = bool(args.get("head_only", False))

    if scope == "pet":
        pid = _clean_pid(args.get("pid"), "待还原精灵 ID")
        if head_only:
            res = _run_exclusive(
                ctrl, lambda: ctrl.engine.restore_official_head_from_cdn(game_root, pid, log=ctrl.log)
            )
            return {"ok": True, "scope": "pet", "pid": pid, "head_only": True, "result": res, "message": f"已还原精灵 #{pid} 的官服原版头像"}
        res = _run_exclusive(ctrl, lambda: ctrl.engine.restore(game_root, only_pid=pid, log=ctrl.log))
        return {"ok": True, "scope": "pet", "pid": pid, "head_only": False, "result": res, "message": f"已还原精灵 #{pid} 的模型与头像修改"}

    if scope == "all":
        res = _run_exclusive(ctrl, lambda: prof_m.restore_all_modifications(game_root, droot, log=ctrl.log))
        return {"ok": True, "scope": "all", "result": res, "message": "已全面还原所有已生效的换肤、影音 UI、刻印与装扮修改"}

    raise AgentToolError(f"不支持的还原范围：{scope}（支持 pet / all）")


def _tool_reload_inactive_all(ctrl: Any, _args: Dict[str, Any]) -> Dict[str, Any]:
    _ensure_valid_game_root(ctrl)
    res = ctrl.api_sync_all_inactive({"only_inactive": True, "include_plan": True, "is_startup": False})
    inner = res.get("result") if isinstance(res, dict) else res
    return {
        "ok": True,
        "result": inner,
        "message": "已完成周更后全部失效修改项的自动检测与重载",
    }


# ---------------------------------------------------------------------------
# Tool Handlers (20 ~ 21: AI Visual Generation & Apply)
# ---------------------------------------------------------------------------
def _tool_generate_or_edit_image(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    droot = _data_root(ctrl)
    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        raise AgentToolError("请提供详细的生图画面描述 (prompt)")

    ref_raw = str(args.get("ref_image_path") or "").strip()
    ref_path = (
        _validate_authorized_file_path(ctrl, ref_raw, allowed_exts=_IMAGE_EXTS, label="参考图片路径")
        if ref_raw
        else ""
    )
    size = str(args.get("size") or "").strip()
    remove_bg = bool(args.get("remove_bg", False))

    raw_ai_cfg = (getattr(ctrl, "_config", None) or {}).get("ai_config")
    full_cfg = aip.get_ai_config(raw_ai_cfg, mask_keys=False)
    img_cfg = full_cfg.get("image") or {}
    if not img_cfg.get("enabled"):
        raise AgentToolError("AI 生图引擎尚未开启，请先在「AI 设置」中勾选启用生图接口并配置模型")

    out_dir = _ensure_generated_dir(droot)
    _log(ctrl, f"[AI生图] 正在调用 {img_cfg.get('model') or '生图模型'} 生成图片...")
    res = aip.call_image_gen(
        img_cfg,
        prompt,
        ref_image_path=ref_path,
        size=size,
        remove_bg=remove_bg,
        out_dir=out_dir,
    )
    fn = str(res["filename"])
    _log(ctrl, f"[AI生图] 已生成图片：{fn} ({res['width']}x{res['height']})")
    return {
        **res,
        "ref_image_used": ref_path,
        "_preview_images": [
            {
                "url": f"/api/ai_media/generated/{fn}",
                "label": f"AI 生成图 ({res['width']}×{res['height']})" + (" · 已透明抠底" if remove_bg else ""),
                "path": str(res.get("path") or ""),
            }
        ],
    }


def _tool_apply_generated_image(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    game_root = _ensure_valid_game_root(ctrl)
    droot = _data_root(ctrl)
    img_path = _validate_authorized_file_path(
        ctrl, str(args.get("image_path") or ""), allowed_exts=_IMAGE_EXTS, label="待写入图片路径"
    )
    target_kind = str(args.get("target_kind") or "").strip().lower()
    fit_mode = str(args.get("fit_mode") or "cover").strip().lower()
    if fit_mode not in ("cover", "contain", "stretch"):
        fit_mode = "cover"

    if target_kind == "pet_head":
        pid = _clean_pid(args.get("pid"), "目标精灵 ID")
        with Image.open(img_path) as im0:
            buf = io.BytesIO()
            im0.convert("RGBA").save(buf, format="PNG")
            png_bytes = buf.getvalue()
        res = _run_exclusive(
            ctrl,
            lambda: ctrl.engine.install_custom_head(game_root, pid, png_bytes, log=ctrl.log),
        )
        return {
            "ok": True,
            "target_kind": "pet_head",
            "pid": pid,
            "image_path": img_path,
            "result": res,
            "message": f"已将图片写入精灵 #{pid} 的游戏头像（已保留官服原头像备份）",
        }

    if target_kind == "battle_scene_bg":
        with open(img_path, "rb") as f:
            img_bytes = f.read()
        fn = os.path.basename(img_path)
        res = _run_exclusive(
            ctrl,
            lambda: mus.replace_battle_scene_bg(
                game_root,
                droot,
                img_bytes,
                mode="wallpaper_2d",
                fit_mode=fit_mode,
                label=f"AI生成:{fn}",
                log=ctrl.log,
            ),
        )
        return {
            "ok": True,
            "target_kind": "battle_scene_bg",
            "fit_mode": fit_mode,
            "image_path": img_path,
            "result": res,
            "message": f"已将图片设为实机对战擂台全屏 2D 背景（适配模式：{fit_mode}）",
        }

    if target_kind == "pet_part":
        pid = _clean_pid(args.get("pid"), "目标精灵 ID")
        part_name = str(args.get("part_name") or "").strip()
        if not part_name:
            raise AgentToolError("写入精灵部件时必须提供 part_name（可先调用 split_pet_parts 查看部件文件名）")

        def _apply_part() -> Dict[str, Any]:
            meta = ap.load_pet_parts_status(droot, pid)
            if not meta:
                meta = ap.split_pet_atlas_parts(game_root, droot, pid, log=ctrl.log)
            parts = meta.get("parts") or []
            pn_low = part_name.lower()
            matched = None
            for p in parts:
                fn = str(p.get("filename") or "")
                stem = os.path.splitext(fn)[0].lower()
                pid_tag = str(p.get("id") or "").lower()
                if pn_low in (fn.lower(), stem, pid_tag):
                    matched = p
                    break
            if matched is None:
                for p in parts:
                    fn = str(p.get("filename") or "")
                    if pn_low in fn.lower():
                        matched = p
                        break
            if matched is None:
                avail = ", ".join(str(p.get("filename") or "") for p in parts[:12])
                raise AgentToolError(f"未在精灵 #{pid} 拆解部件中找到「{part_name}」（可用示例：{avail}）")

            matched_fn = str(matched["filename"])
            dst_path = os.path.join(meta["parts_dir"], matched_fn)
            with Image.open(img_path) as im0:
                im_rgba = im0.convert("RGBA")
                im_rgba.save(dst_path, format="PNG")
            rebuilt_map, changed_names = ap.rebuild_atlases_from_parts(droot, pid, log=ctrl.log)
            apply_res = ctrl.engine.apply_recolored_textures(
                game_root,
                pid,
                rebuilt_map,
                source_label=f"AI部件改皮:{matched_fn}",
                log=ctrl.log,
            )
            apply_res["matched_part"] = matched_fn
            apply_res["changed_parts"] = changed_names
            return apply_res

        res = _run_exclusive(ctrl, _apply_part)
        return {
            "ok": True,
            "target_kind": "pet_part",
            "pid": pid,
            "part_name": res.get("matched_part", part_name),
            "image_path": img_path,
            "result": res,
            "message": f"已将图片替换精灵 #{pid} 的部件「{res.get('matched_part', part_name)}」并回装图集生效",
        }

    raise AgentToolError(f"不支持的写入目标 target_kind：{target_kind}（支持 pet_head / battle_scene_bg / pet_part）")


# ---------------------------------------------------------------------------
# Tool Handlers (22 ~ 23: General Uploaded File Inspect & Install: SWF/Bundle/SeerSkin/MP4)
# ---------------------------------------------------------------------------
def _tool_inspect_uploaded_file(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    fp = _validate_authorized_file_path(ctrl, str(args.get("file_path") or ""), label="待体检文件路径")
    fn = os.path.basename(fp)
    ext = os.path.splitext(fn)[1].lower()
    size_bytes = os.path.getsize(fp)

    if ext == ".swf":
        info = swfc.inspect_swf(fp, log=ctrl.log)
        seqs = info.get("sequences") or []
        seq_names = [
            f"{c.get('label') or c.get('name') or ''}({c.get('frames', 0)}帧)"
            for c in (seqs[:20] if isinstance(seqs, list) else [])
        ]
        swf_ver = info.get("swf_version")
        fps_v = info.get("fps")
        total_f = info.get("total_frames")
        return {
            "kind": "swf",
            "path": fp,
            "filename": fn,
            "size_bytes": size_bytes,
            "swf_version": swf_ver,
            "fps": fps_v,
            "total_frames": total_f,
            "sequences": [x for x in seq_names if x],
            "sound_count": int(info.get("sound_count") or 0),
            "bitmap_count": int(info.get("bitmap_count") or 0),
            "remaster_hint": str(info.get("remaster_hint") or ""),
            "summary": f"Flash SWF 皮肤文件（v{swf_ver}, {fps_v}fps, {len(seqs)} 个动作 / 共 {total_f} 帧），可直接高清编译并安装给任意精灵。",
        }

    if ext == ".bundle":
        env = UnityPy.load(fp)
        type_counts: Dict[str, int] = {}
        tex_sizes: List[str] = []
        has_swf_clip = False
        has_spine = False
        containers: List[str] = []
        for obj in env.objects:
            tn = obj.type.name
            type_counts[tn] = type_counts.get(tn, 0) + 1
            if tn == "Texture2D" and len(tex_sizes) < 8:
                try:
                    t = obj.read()
                    tex_sizes.append(f"{t.m_Name}({t.m_Width}×{t.m_Height})")
                except Exception:
                    pass
            elif tn == "AssetBundle":
                try:
                    ab = obj.read()
                    for k in list((getattr(ab, "m_Container", None) or {}).keys())[:10]:
                        containers.append(str(k))
                except Exception:
                    pass
            elif tn == "MonoBehaviour":
                try:
                    raw = obj.get_raw_data()
                    if b"SwfClipAsset" in raw or b"Sequences" in raw:
                        has_swf_clip = True
                    if b"SkeletonData" in raw:
                        has_spine = True
                except Exception:
                    pass
        if any("swf" in c.lower() for c in containers):
            has_swf_clip = True
        if any("spine" in c.lower() or "skel" in c.lower() for c in containers):
            has_spine = True
        model_type = "Spine 骨骼模型包" if has_spine else ("SwfClipAsset 精灵模型包" if has_swf_clip else "Unity AssetBundle 资源包")
        return {
            "kind": "bundle",
            "path": fp,
            "filename": fn,
            "size_bytes": size_bytes,
            "model_type": model_type,
            "asset_types": type_counts,
            "textures": tex_sizes,
            "containers": containers[:10],
            "summary": f"{model_type}（{round(size_bytes/1024/1024, 2)} MB，含 {type_counts.get('Texture2D', 0)} 张贴图），可直接安装替换任意目标精灵。",
        }

    if ext == ".seerskin":
        info = tpk.inspect_theme_pack(fp)
        return {
            "kind": "seerskin",
            "path": fp,
            "filename": fn,
            "size_bytes": size_bytes,
            "theme_info": info,
            "summary": f"SeerSkin 整套主题包「{info.get('name', fn)}」（来源：{info.get('source_platform', 'unknown')}），可直接一键导入应用。",
        }

    if ext in _IMAGE_EXTS:
        with Image.open(fp) as im0:
            w, h = im0.size
            mode = im0.mode
        return {
            "kind": "image",
            "path": fp,
            "filename": fn,
            "size_bytes": size_bytes,
            "width": w,
            "height": h,
            "mode": mode,
            "summary": f"图片文件（{w}×{h}, {mode}），可用于参考改图、写入精灵头像/部件或设为实机对战 2D 背景。",
        }

    return {
        "kind": ext.lstrip(".") or "file",
        "path": fp,
        "filename": fn,
        "size_bytes": size_bytes,
        "summary": f"已定位文件 {fn}（{round(size_bytes/1024/1024, 2)} MB）。",
    }


def _tool_install_uploaded_file(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    game_root = _ensure_valid_game_root(ctrl)
    droot = _data_root(ctrl)
    fp = _validate_authorized_file_path(ctrl, str(args.get("file_path") or ""), label="待安装文件路径")
    fn = os.path.basename(fp)
    ext = os.path.splitext(fn)[1].lower()
    action = str(args.get("action") or "auto").strip().lower()
    if action == "auto":
        if ext == ".bundle":
            action = "install_bundle"
        elif ext == ".swf":
            action = "compile_and_install_swf"
        elif ext == ".seerskin":
            action = "import_theme_pack"
        elif ext == ".mp4":
            action = "replace_pet_video"
        else:
            raise AgentToolError(f"无法自动判断文件 {fn} 的安装方式（图片请使用 apply_generated_image）")

    if action == "install_bundle":
        pid = _clean_pid(args.get("target_pid"), "目标精灵 ID")
        res = _run_exclusive(
            ctrl,
            lambda: ctrl.engine.install_custom_bundle(
                game_root,
                pid,
                fp,
                source_label=f"AI导入:{fn}",
                log=ctrl.log,
            ),
        )
        return {
            "ok": True,
            "action": action,
            "target_pid": pid,
            "file_path": fp,
            "result": res,
            "message": f"已将模型包「{fn}」成功安装到精灵 #{pid}（已保留官服原包备份）",
        }

    if action == "compile_and_install_swf":
        pid = _clean_pid(args.get("target_pid"), "目标精灵 ID")
        quality = str(args.get("quality") or "hd_4k").strip().lower()
        zoom = 2.0 if quality == "ultra_8k" else 1.5
        max_atlas = 8192 if quality == "ultra_8k" else 4096

        def _compile_and_install() -> Dict[str, Any]:
            comp = swfc.compile_swf_to_bundle(
                swf_path=fp,
                game_root=game_root,
                data_root=droot,
                compile_mode="vector_parts",
                zoom=zoom,
                max_atlas=max_atlas,
                log=ctrl.log,
            )
            bpath = str(comp.get("out_bundle_path") or comp.get("bundle_path") or "")
            if not bpath or not os.path.isfile(bpath):
                raise AgentToolError("SWF 编译完成但未找到生成的 .bundle 文件")
            head_png = None
            hpath = str(comp.get("head_path") or "")
            if hpath and os.path.isfile(hpath):
                try:
                    with open(hpath, "rb") as hf:
                        head_png = hf.read()
                except Exception:
                    head_png = None
            inst = ctrl.engine.install_custom_bundle(
                game_root,
                pid,
                bpath,
                custom_head_png=head_png,
                source_label=f"AI编译SWF:{fn}",
                log=ctrl.log,
            )
            return {"compile": comp, "install": inst}

        res = _run_exclusive(ctrl, _compile_and_install)
        return {
            "ok": True,
            "action": action,
            "target_pid": pid,
            "quality": quality,
            "file_path": fp,
            "result": res,
            "message": f"已将 SWF「{fn}」高清编译并安装到精灵 #{pid}！",
        }

    if action == "import_theme_pack":
        res = _run_exclusive(ctrl, lambda: tpk.apply_theme_pack(game_root, droot, fp, log=ctrl.log))
        return {
            "ok": True,
            "action": action,
            "file_path": fp,
            "result": res,
            "message": f"已导入并应用整套主题包「{fn}」",
        }

    if action == "replace_pet_video":
        pid = _clean_pid(args.get("target_pid"), "目标精灵 ID")
        res = _run_exclusive(
            ctrl,
            lambda: ctrl.engine.replace_pet_video_mp4(game_root, pid, fp, log=ctrl.log),
        )
        return {
            "ok": True,
            "action": action,
            "target_pid": pid,
            "file_path": fp,
            "result": res,
            "message": f"已将视频「{fn}」写入精灵 #{pid} 的大招演出槽位",
        }

    raise AgentToolError(f"不支持的安装动作：{action}")


# ---------------------------------------------------------------------------
# Tool Handlers (24 ~ 25: Community SWF One-Click Install & BGM Radio Player)
# ---------------------------------------------------------------------------
def _tool_install_community_swf(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    game_root = _ensure_valid_game_root(ctrl)
    droot = _data_root(ctrl)
    swf_id = str(args.get("swf_id") or args.get("skin_id") or "").strip()
    if not swf_id:
        raise AgentToolError("请提供云端社区 SWF 编号 (swf_id)，可先用 list_builtin_and_community_skins 查询")
    pid = _clean_pid(args.get("target_pid"), "目标精灵 ID")
    quality = str(args.get("quality") or "hd_4k").strip().lower()
    zoom = 2.0 if quality == "ultra_8k" else 1.5
    max_atlas = 8192 if quality == "ultra_8k" else 4096

    def _run_pipeline() -> Dict[str, Any]:
        dl = cswf.download_community_swf(swf_id, droot, log=ctrl.log)
        swf_path = str(dl.get("swf_path") or "")
        item_meta = dl.get("item") if isinstance(dl.get("item"), dict) else {}
        title = str(item_meta.get("title") or swf_id)
        if not swf_path or not os.path.isfile(swf_path):
            raise AgentToolError(f"下载社区 SWF 失败：{swf_id}")

        # Reuse precompiled bundle if already compiled with same output name, otherwise compile fresh
        comp = swfc.compile_swf_to_bundle(
            swf_path=swf_path,
            game_root=game_root,
            data_root=droot,
            output_name=swf_id,
            compile_mode="vector_parts",
            zoom=zoom,
            max_atlas=max_atlas,
            log=ctrl.log,
        )
        bpath = str(comp.get("out_bundle_path") or comp.get("bundle_path") or "")
        if not bpath or not os.path.isfile(bpath):
            raise AgentToolError("社区 SWF 编译完成但未生成有效的 .bundle 文件")

        head_png = None
        hpath = str(comp.get("head_path") or "")
        if hpath and os.path.isfile(hpath):
            try:
                with open(hpath, "rb") as hf:
                    head_png = hf.read()
            except Exception:
                head_png = None

        inst = ctrl.engine.install_custom_bundle(
            game_root,
            pid,
            bpath,
            custom_head_png=head_png,
            source_label=f"社区SWF:{title}",
            log=ctrl.log,
        )
        return {
            "title": title,
            "from_cache": bool(dl.get("from_cache")),
            "source": str(dl.get("source") or ""),
            "swf_path": swf_path,
            "bundle_path": bpath,
            "install": inst,
        }

    res = _run_exclusive(ctrl, _run_pipeline)
    return {
        "ok": True,
        "swf_id": swf_id,
        "title": res.get("title") or swf_id,
        "target_pid": pid,
        "quality": quality,
        "from_cache": res.get("from_cache", False),
        "bundle_path": res.get("bundle_path", ""),
        "message": f"已完成「{res.get('title') or swf_id}」的下载、高清编译与安装，现已应用到精灵 #{pid}（保留官服原包随时可还原）！",
    }


def _tool_search_and_play_bgm(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    game_root = _ensure_valid_game_root(ctrl)
    droot = _data_root(ctrl)
    query = str(args.get("query") or "").strip()
    limit = max(1, min(20, int(args.get("limit") or 8)))
    autoplay = bool(args.get("autoplay", True))

    res = mus.list_game_bgms(game_root, droot, query=query, limit=limit)
    items_raw = res.get("items") or []
    tracks_compact: List[Dict[str, Any]] = []
    audio_cards: List[Dict[str, Any]] = []

    for it in items_raw:
        bn = str(it.get("bundle") or "")
        title = str(it.get("title") or it.get("file_name") or bn)
        scene = str(it.get("scene") or "")
        cached = bool(it.get("cached"))
        tracks_compact.append(
            {
                "bundle": bn,
                "title": title,
                "scene": scene,
                "map_names": (it.get("map_names") or [])[:6],
                "cached": cached,
                "modified": bool(it.get("modified")),
            }
        )
        if cached and bn and len(audio_cards) < 3:
            audio_cards.append(
                {
                    "url": f"/api/media/bgm_audio/{bn}",
                    "title": title,
                    "scene": scene,
                    "bundle": bn,
                    "autoplay": bool(autoplay and len(audio_cards) == 0),
                }
            )

    if not tracks_compact:
        return {
            "query": query,
            "total": 0,
            "items": [],
            "message": f"未在全游 971 首 BGM 中找到与「{query}」匹配的曲目，可以换个星球名或关键词再搜。",
        }

    msg = (
        f"已找到 {len(tracks_compact)} 首匹配 BGM，已为你把《{audio_cards[0]['title']}》加载进对话播放器！"
        if audio_cards
        else f"已找到 {len(tracks_compact)} 首匹配 BGM，但本地尚未缓存对应音频包。"
    )
    out: Dict[str, Any] = {
        "query": query,
        "total": int(res.get("total") or len(tracks_compact)),
        "items": tracks_compact,
        "playable_count": len(audio_cards),
        "message": msg,
    }
    if audio_cards:
        out["_ui_action"] = {"audio_tracks": audio_cards}
    return out


# ---------------------------------------------------------------------------
# Tool Handlers (26 ~ 29: Universal Asset Radar, Contact Sheet, Patch & Friendly Stickers)
# ---------------------------------------------------------------------------
def _tool_search_game_assets(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    game_root = _ensure_valid_game_root(ctrl)
    query = str(args.get("query") or "").strip()
    scope = str(args.get("scope") or "all").strip().lower()
    limit = max(1, min(60, int(args.get("limit") or 25)))
    return ar.search_game_assets(game_root, query, scope=scope, limit=limit)


def _tool_inspect_bundle_sprites(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    game_root = _ensure_valid_game_root(ctrl)
    droot = _data_root(ctrl)
    bundle_name = str(args.get("bundle_name") or "").strip()
    query = str(args.get("query") or "").strip()
    ref_raw = str(args.get("ref_image_path") or "").strip()
    ref_path = (
        _validate_authorized_file_path(ctrl, ref_raw, allowed_exts=_IMAGE_EXTS, label="参考截图路径")
        if ref_raw
        else ""
    )
    min_dim = max(0, int(args.get("min_dim") or 0))
    max_dim = max(0, int(args.get("max_dim") or 0))
    limit = max(1, min(36, int(args.get("limit") or 24)))
    return ar.inspect_bundle_sprites_contact_sheet(
        game_root,
        droot,
        bundle_name,
        query=query,
        ref_image_path=ref_path,
        min_dim=min_dim,
        max_dim=max_dim,
        limit=limit,
    )


def _tool_replace_any_ui_sprite(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    game_root = _ensure_valid_game_root(ctrl)
    droot = _data_root(ctrl)
    bundle_name = str(args.get("bundle_name") or "").strip()
    item_name = str(args.get("item_name") or "").strip()
    img_path = _validate_authorized_file_path(
        ctrl, str(args.get("image_path") or ""), allowed_exts=_IMAGE_EXTS, label="替换图片路径"
    )
    fit_mode = str(args.get("fit_mode") or "contain").strip().lower()
    return _run_exclusive(
        ctrl,
        lambda: ar.replace_any_ui_sprite(
            game_root,
            droot,
            bundle_name,
            item_name,
            img_path,
            fit_mode=fit_mode,
            log=ctrl.log,
        ),
    )


def _tool_send_friendly_sticker(ctrl: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    emotion = str(args.get("emotion") or "开心").strip()
    raw_ai_cfg = (getattr(ctrl, "_config", None) or {}).get("ai_config")
    full_cfg = aip.get_ai_config(raw_ai_cfg, mask_keys=True)
    stk_cfg = full_cfg.get("stickers") or {}
    if not stk_cfg.get("enabled", True):
        return {"ok": False, "skipped": True, "message": "用户当前已关闭副驾驶表情包开关"}
    picked = astk.pick_friendly_sticker(emotion, stk_cfg)
    if not picked:
        return {"ok": False, "skipped": True, "message": "当前表情包来源中暂无可用表情"}
    return {
        "ok": True,
        "sticker": picked,
        "message": f"已附带友善表情「{picked['name']}」",
        "_ui_action": {"sticker": picked},
    }


# ---------------------------------------------------------------------------
# Tool Registry (29 Tools)
# ---------------------------------------------------------------------------
_TOOL_DEFS: List[ToolDef] = [
    ToolDef(
        name="get_studio_status",
        description="获取 SeerSkin Studio 当前全局状态：游戏目录有效性、赛尔号是否运行、图鉴数量、各换肤板块生效数量、周更失效项数、当前方案与 AI 生图开关状态。",
        parameters={"type": "object", "properties": {}, "required": []},
        mutating=False,
        category="query",
        handler=_tool_get_studio_status,
    ),
    ToolDef(
        name="search_pets",
        description="按名称关键词或精灵数字 ID 搜索赛尔号图鉴与皮肤列表，支持按已缓存/未缓存/皮肤/Spine/双形态变形/飞行精灵筛选。",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "精灵名称关键词或 PID（留空则返回最新条目）"},
                "filter": {
                    "type": "string",
                    "enum": ["all", "cached", "uncached", "skin", "spine", "transform", "fly_pet"],
                    "description": "过滤类别，默认 all",
                },
                "limit": {"type": "integer", "description": "返回条数上限（默认 15，最大 40）"},
            },
            "required": [],
        },
        mutating=False,
        category="query",
        handler=_tool_search_pets,
    ),
    ToolDef(
        name="inspect_pet_details",
        description="查询单只精灵的完整详情：图鉴信息、双形态/变形关联、本地缓存与模型类型（FTRuntime/Spine）、大招视频支持与当前换肤状态。",
        parameters={
            "type": "object",
            "properties": {
                "pid": {"type": "string", "description": "精灵数字编号（如 3972、5000、1400768）"},
            },
            "required": ["pid"],
        },
        mutating=False,
        category="query",
        handler=_tool_inspect_pet_details,
    ),
    ToolDef(
        name="list_active_modifications",
        description="列出当前所有已生效的精灵换肤、大招视频倍速、模式换肤、影音/UI、装扮修改摘要以及周更后已失效的修改项。",
        parameters={"type": "object", "properties": {}, "required": []},
        mutating=False,
        category="query",
        handler=_tool_list_active_modifications,
    ),
    ToolDef(
        name="list_profiles",
        description="列出内置「纯净官版」槽位与全部本地整装方案（.seerskin）及当前激活方案。",
        parameters={"type": "object", "properties": {}, "required": []},
        mutating=False,
        category="query",
        handler=_tool_list_profiles,
    ),
    ToolDef(
        name="list_pet_videos",
        description="列出游戏内全部精灵大招/过场演出视频（PID、精灵名、分辨率、时长、当前倍速与本地缓存状态）。",
        parameters={"type": "object", "properties": {}, "required": []},
        mutating=False,
        category="query",
        handler=_tool_list_pet_videos,
    ),
    ToolDef(
        name="list_builtin_and_community_skins",
        description="检索内置作者自制皮肤与云端玩家投稿 SWF 展厅列表。",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "可选关键词（名称、ID、标签或作者）"},
                "source": {
                    "type": "string",
                    "enum": ["all", "builtin", "community"],
                    "description": "检索范围，默认 all",
                },
            },
            "required": [],
        },
        mutating=False,
        category="query",
        handler=_tool_list_builtin_and_community_skins,
    ),
    ToolDef(
        name="inspect_weekly_update",
        description="只读查询最近一次周更透视雷达摘要：新增精灵、资源包更新分类、配置表技能/词条/魂印变化统计与最新条目。",
        parameters={"type": "object", "properties": {}, "required": []},
        mutating=False,
        category="query",
        handler=_tool_inspect_weekly_update,
    ),
    ToolDef(
        name="search_dressup_catalog",
        description="检索赛尔装扮图鉴：套装 (suit)、飞行坐骑 (fly_mount)、NoNo 外观 (nono) 或单件装扮 (part)。",
        parameters={
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": ["suit", "fly_mount", "nono", "part"],
                    "description": "装扮类别",
                },
                "query": {"type": "string", "description": "搜索关键词或编号"},
                "limit": {"type": "integer", "description": "返回数量上限（默认 20，最大 50）"},
            },
            "required": ["kind"],
        },
        mutating=False,
        category="query",
        handler=_tool_search_dressup_catalog,
    ),
    ToolDef(
        name="render_pet_preview",
        description="渲染精灵的高清静态待机预览 PNG（支持当前实机 live 或官服原版 orig），返回本地路径与聊天框可展示的预览图。",
        parameters={
            "type": "object",
            "properties": {
                "pid": {"type": "string", "description": "精灵数字编号"},
                "mode": {
                    "type": "string",
                    "enum": ["live", "orig"],
                    "description": "预览模式：live=当前实机外观，orig=官服原版，默认 live",
                },
                "size": {"type": "integer", "description": "输出分辨率（128~768，默认 512）"},
            },
            "required": ["pid"],
        },
        mutating=False,
        category="preview",
        handler=_tool_render_pet_preview,
    ),
    ToolDef(
        name="split_pet_parts",
        description="非破坏性拆解精灵图集为独立部件 PNG（输出到 userdata/exports/pet_<pid>_parts/），返回部件列表、尺寸、游戏内真实朝向及编号参考总览图。动作术语遵循待机/物攻/特攻/属性/受击/变形。",
        parameters={
            "type": "object",
            "properties": {
                "pid": {"type": "string", "description": "待拆解的精灵数字编号"},
            },
            "required": ["pid"],
        },
        mutating=False,
        category="workshop",
        handler=_tool_split_pet_parts,
    ),
    ToolDef(
        name="navigate_ui",
        description="引导前端工作台自动跳转到指定功能页面（可选附带定位精灵 PID）。",
        parameters={
            "type": "object",
            "properties": {
                "page": {
                    "type": "string",
                    "enum": list(_ALLOWED_NAV_PAGES),
                    "description": "目标功能页面 ID",
                },
                "pid": {"type": "string", "description": "可选：跳转后自动定位的精灵编号"},
            },
            "required": ["page"],
        },
        mutating=False,
        category="ui",
        handler=_tool_navigate_ui,
    ),
    ToolDef(
        name="swap_pet_skin",
        description="将一只或多只目标精灵（支持批量 1→N）的外观替换为指定精灵/皮肤模型，支持同步替换头像与自动配对双形态变形。",
        parameters={
            "type": "object",
            "properties": {
                "target_pids": {
                    "oneOf": [
                        {"type": "array", "items": {"type": "string"}},
                        {"type": "string"},
                    ],
                    "description": "要被换肤的目标精灵 ID 列表（或单个/逗号分隔 ID 字符串）",
                },
                "skin_pid": {"type": "string", "description": "作为外观来源的皮肤/精灵 ID"},
                "sync_head": {"type": "boolean", "description": "是否同步替换精灵头像，默认 true"},
                "auto_transform": {"type": "boolean", "description": "若双方均具备变形形态，是否自动成对同步变形后模型，默认 true"},
            },
            "required": ["target_pids", "skin_pid"],
        },
        mutating=True,
        category="write_pet",
        handler=_tool_swap_pet_skin,
    ),
    ToolDef(
        name="apply_builtin_skin",
        description="一键应用内置作者自制高清皮肤包（如奶龙等）；默认写入原生目标精灵，也可指定 target_pid 跨宠安全封装应用。",
        parameters={
            "type": "object",
            "properties": {
                "skin_id": {"type": "string", "description": "内置皮肤 ID（可先调用 list_builtin_and_community_skins 查询）"},
                "target_pid": {"type": "string", "description": "可选：目标精灵 ID，留空则应用到该皮肤原生目标精灵"},
                "sync_head": {"type": "boolean", "description": "是否同步写入配套头像，默认 true"},
            },
            "required": ["skin_id"],
        },
        mutating=True,
        category="write_pet",
        handler=_tool_apply_builtin_skin,
    ),
    ToolDef(
        name="set_video_speed",
        description="无损调整精灵大招演出视频倍速（单精灵或一键全部），或开启登录飞船起飞/跃迁三段过场 10x 极速跳过。",
        parameters={
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["single_pet", "all_pets", "login_takeoff_10x"],
                    "description": "变速模式：single_pet=单精灵，all_pets=全部大招视频，login_takeoff_10x=登录飞船三段极速跳过",
                },
                "pid": {"type": "string", "description": "mode=single_pet 时必填的精灵 ID"},
                "speed": {"type": "number", "description": "播放倍速（大招视频 0.5~8.0 默认 3.0；登录过场默认 10.0）"},
                "sync_timeline": {"type": "boolean", "description": "是否同步加速 SkillTimeline 演出时间轴，默认 true"},
            },
            "required": ["mode"],
        },
        mutating=True,
        category="write_video",
        handler=_tool_set_video_speed,
    ),
    ToolDef(
        name="manage_profile",
        description="管理本地多套整装方案：保存当前生效修改为新方案 (save)、一键切换至指定方案或纯净官版 __official_clean__ (switch)、或删除方案 (delete)。",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["save", "switch", "delete"], "description": "操作类型"},
                "name": {"type": "string", "description": "方案名称（save 时必填，switch/delete 时也可按名称匹配）"},
                "profile_id": {"type": "string", "description": "方案 ID（switch 支持 __official_clean__）"},
                "note": {"type": "string", "description": "方案备注说明（save 时可选）"},
                "icon": {"type": "string", "description": "方案图标 emoji（save 时可选）"},
            },
            "required": ["action"],
        },
        mutating=True,
        category="write_profile",
        handler=_tool_manage_profile,
    ),
    ToolDef(
        name="dressup_swap",
        description="替换赛尔套装 (suit)、单件装扮 (part)、飞行坐骑 (fly_mount)、大地图跟随精灵 (follow_pet) 或 NoNo 外观 (nono)。",
        parameters={
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": ["suit", "fly_mount", "follow_pet", "nono", "part"],
                    "description": "装扮替换类别",
                },
                "target_id": {"type": "string", "description": "被替换的目标 ID（或 NoNo target_key）"},
                "source_id": {"type": "string", "description": "来源外观 ID（nono 类型也可传 userdata/exports/ 下的图片路径）"},
            },
            "required": ["kind", "target_id", "source_id"],
        },
        mutating=True,
        category="write_dressup",
        handler=_tool_dressup_swap,
    ),
    ToolDef(
        name="restore_modifications",
        description="从官服原始备份中精准还原单只精灵的换肤/头像，或一键全面还原所有板块的修改。",
        parameters={
            "type": "object",
            "properties": {
                "scope": {"type": "string", "enum": ["pet", "all"], "description": "还原范围：pet=单精灵，all=全部修改"},
                "pid": {"type": "string", "description": "scope=pet 时必填的精灵编号"},
                "head_only": {"type": "boolean", "description": "scope=pet 时是否仅还原官服原版头像，默认 false"},
            },
            "required": ["scope"],
        },
        mutating=True,
        category="write_restore",
        handler=_tool_restore_modifications,
    ),
    ToolDef(
        name="reload_inactive_all",
        description="周更后一键重新应用所有检测为已失效的换肤、UI、影音与刻印修改项。",
        parameters={"type": "object", "properties": {}, "required": []},
        mutating=True,
        category="write_reload",
        handler=_tool_reload_inactive_all,
    ),
    ToolDef(
        name="generate_or_edit_image",
        description="调用已配置的 AI 生图/改图模型创作图片，或基于拆件/预览图做参考图改色与重绘。仅保存到 userdata/exports/ai_generated/ 供用户预览，绝不直接写入游戏。",
        parameters={
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "详尽的画面描述词（建议包含画风、主体、构图、色彩与光效）"},
                "ref_image_path": {"type": "string", "description": "可选：参考图路径（须位于 userdata/exports/ 内，如拆出的部件图或预览图）"},
                "size": {"type": "string", "description": "可选：目标分辨率（如 1024x1024、1536x1024）"},
                "remove_bg": {"type": "boolean", "description": "生成头像、精灵部件或透明贴纸时设为 true，自动干净抠透明背景"},
            },
            "required": ["prompt"],
        },
        mutating=False,
        category="ai_image",
        handler=_tool_generate_or_edit_image,
    ),
    ToolDef(
        name="apply_generated_image",
        description="将 userdata/exports/ 中已预览确认的图片一键写入游戏：设为精灵头像 (pet_head)、替换拆件并回装图集 (pet_part)、或设为实机对战擂台全屏 2D 背景 (battle_scene_bg)。",
        parameters={
            "type": "object",
            "properties": {
                "image_path": {"type": "string", "description": "位于 userdata/exports/ 下的图片路径或 ai_generated 文件名"},
                "target_kind": {
                    "type": "string",
                    "enum": ["pet_head", "battle_scene_bg", "pet_part"],
                    "description": "写入目标类型",
                },
                "pid": {"type": "string", "description": "target_kind 为 pet_head 或 pet_part 时必填的精灵编号"},
                "part_name": {"type": "string", "description": "target_kind 为 pet_part 时必填的部件文件名或编号"},
                "fit_mode": {
                    "type": "string",
                    "enum": ["cover", "contain", "stretch"],
                    "description": "target_kind 为 battle_scene_bg 时的画面铺满模式，默认 cover",
                },
            },
            "required": ["image_path", "target_kind"],
        },
        mutating=True,
        category="write_image",
        handler=_tool_apply_generated_image,
    ),
    ToolDef(
        name="inspect_uploaded_file",
        description="只读体检用户上传或选中的本地文件（支持 .swf 皮肤、.bundle 模型包、.seerskin 整套主题包、.mp4 视频与图片），返回结构、贴图数、动作列表或主题包清单。",
        parameters={
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "用户上传附件的本地文件路径"},
            },
            "required": ["file_path"],
        },
        mutating=False,
        category="query",
        handler=_tool_inspect_uploaded_file,
    ),
    ToolDef(
        name="install_uploaded_file",
        description="将用户上传或选中的 .bundle 模型包、.swf 皮肤（自动高清编译为 bundle）、.seerskin 整套主题包或 .mp4 大招视频一键安装进游戏（写操作，会弹窗确认）。",
        parameters={
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "用户上传附件的本地文件路径"},
                "target_pid": {"type": "string", "description": "安装 .bundle / .swf / .mp4 时必填的目标精灵编号"},
                "action": {
                    "type": "string",
                    "enum": ["auto", "install_bundle", "compile_and_install_swf", "import_theme_pack", "replace_pet_video"],
                    "description": "安装动作，默认 auto 按后缀自动判断",
                },
                "quality": {
                    "type": "string",
                    "enum": ["hd_4k", "ultra_8k"],
                    "description": "仅编译 .swf 时生效，默认 hd_4k",
                },
            },
            "required": ["file_path"],
        },
        mutating=True,
        category="write_file",
        handler=_tool_install_uploaded_file,
    ),
    ToolDef(
        name="install_community_swf",
        description="从云端玩家投稿 SWF 展厅一键下载（国内免梯镜像 + SHA-256 校验）、高清矢量编译为 .bundle 并安装到目标精灵（写操作，会弹窗确认）。",
        parameters={
            "type": "object",
            "properties": {
                "swf_id": {"type": "string", "description": "社区 SWF 展厅条目 ID（如 xingyuzhihun_tw，可先用 list_builtin_and_community_skins 查询）"},
                "target_pid": {"type": "string", "description": "目标精灵数字编号（如 3430）"},
                "quality": {
                    "type": "string",
                    "enum": ["hd_4k", "ultra_8k"],
                    "description": "编译清晰度，默认 hd_4k",
                },
            },
            "required": ["swf_id", "target_pid"],
        },
        mutating=True,
        category="write_skin",
        handler=_tool_install_community_swf,
    ),
    ToolDef(
        name="search_and_play_bgm",
        description="搜索赛尔号全游 971 首官方 BGM（如海洋星、赫尔卡星、克洛斯星、登录曲、巅峰圣战等），并将已缓存曲目直接嵌入对话内置音乐播放器播放。",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "星球名、场景名或 BGM 编号关键词（如 海洋星 / 赫尔卡星 / 巅峰）"},
                "limit": {"type": "integer", "description": "返回曲目数量，默认 8"},
                "autoplay": {"type": "boolean", "description": "是否在对话框播放器中自动开始播放首曲，默认 true"},
            },
            "required": ["query"],
        },
        mutating=False,
        category="query",
        handler=_tool_search_and_play_bgm,
    ),
    ToolDef(
        name="search_game_assets",
        description="全游贴图与道具表定位雷达：按中文道具/货币名（如「蓝晶币」「赛尔豆」）查 ConfigPackage 道具表锁定精确 ID 和对应资源包，或按界面/模块关键词（如 peakjihad/battle/bag/shop/icon）检索 DefaultPackage 全部资产清单。",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "中文道具名、数字 ID 或界面英文关键词"},
                "scope": {"type": "string", "enum": ["all", "items", "ui"], "description": "搜索范围，默认 all"},
                "limit": {"type": "integer", "description": "返回数量上限，默认 25"},
            },
            "required": ["query"],
        },
        mutating=False,
        category="query",
        handler=_tool_search_game_assets,
    ),
    ToolDef(
        name="inspect_bundle_sprites",
        description="拆解任意 DefaultPackage 资源包里的 Sprite/Texture2D 贴图：支持按名称过滤、按用户上传截图计算视觉相似度排序，输出精确高清单图或带编号网格联系表 PNG 供核对。",
        parameters={
            "type": "object",
            "properties": {
                "bundle_name": {"type": "string", "description": "DefaultPackage 资源包名（可由 search_game_assets 查得）"},
                "query": {"type": "string", "description": "可选：贴图名称过滤关键词或精确 ID（如 1717451）"},
                "ref_image_path": {"type": "string", "description": "可选：用户上传的截图路径，传入后按视觉相似度把最像的贴图排到前面"},
                "min_dim": {"type": "integer", "description": "可选：最小边长像素过滤"},
                "max_dim": {"type": "integer", "description": "可选：最大边长像素过滤"},
                "limit": {"type": "integer", "description": "最多展示项数（1~36，默认 24）"},
            },
            "required": ["bundle_name"],
        },
        mutating=False,
        category="query",
        handler=_tool_inspect_bundle_sprites,
    ),
    ToolDef(
        name="replace_any_ui_sprite",
        description="万能原地替换任意 DefaultPackage 资源包中的 Sprite 或 Texture2D（如道具图标、商城按钮、散落界面贴图等），自动备份官服原包并记入「已生效 & 还原」列表随时可还原（写操作，会弹窗确认）。",
        parameters={
            "type": "object",
            "properties": {
                "bundle_name": {"type": "string", "description": "目标资源包名"},
                "item_name": {"type": "string", "description": "目标 Sprite 或 Texture2D 名称（如 1717451）"},
                "image_path": {"type": "string", "description": "用户上传或 AI 生成的替换图片本地路径"},
                "fit_mode": {"type": "string", "enum": ["contain", "cover", "stretch"], "description": "尺寸适配方式，默认 contain"},
            },
            "required": ["bundle_name", "item_name", "image_path"],
        },
        mutating=True,
        category="write_image",
        handler=_tool_replace_any_ui_sprite,
    ),
    ToolDef(
        name="send_friendly_sticker",
        description="在回复末尾附带 1 张经过审定的友善互动表情包（优先用户本地自定义表情目录，否则用 28 张无攻击性赛尔号官方表情）。仅在对话轻松/帮用户搞定任务时适度使用，每轮最多 1 张。",
        parameters={
            "type": "object",
            "properties": {
                "emotion": {"type": "string", "description": "情绪或场景词，如：搞定 / 开心 / 点赞 / 稳了 / 加油 / 思考 / 疑惑 / 感谢 / 灵感 / 音乐 / 你好 / 安慰"},
            },
            "required": ["emotion"],
        },
        mutating=False,
        category="query",
        handler=_tool_send_friendly_sticker,
    ),
]

_TOOL_MAP: Dict[str, ToolDef] = {t.name: t for t in _TOOL_DEFS}


# ---------------------------------------------------------------------------
# Public Registry & Execution APIs
# ---------------------------------------------------------------------------
def get_tool(name: str) -> Optional[ToolDef]:
    return _TOOL_MAP.get(str(name or "").strip())


def list_tools() -> List[Dict[str, Any]]:
    return [
        {
            "name": t.name,
            "title": t.title,
            "description": t.description,
            "parameters": t.parameters,
            "mutating": t.mutating,
            "category": t.category,
        }
        for t in _TOOL_DEFS
    ]


def get_openai_tools_schema() -> List[Dict[str, Any]]:
    """Export all tools in OpenAI Function Calling (`tools`) schema format."""
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            },
        }
        for t in _TOOL_DEFS
    ]


def get_mcp_tools_schema() -> List[Dict[str, Any]]:
    """Export all tools in MCP (`tools/list`) schema format."""
    return [
        {
            "name": t.name,
            "description": t.description,
            "inputSchema": t.parameters,
            "annotations": {
                "readOnlyHint": not t.mutating,
                "destructiveHint": t.mutating,
                "idempotentHint": not t.mutating,
            },
        }
        for t in _TOOL_DEFS
    ]


def describe_tool_action(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """Generate a human-readable Chinese action card for HITL confirmation modals & logs."""
    td = get_tool(name)
    a = args if isinstance(args, dict) else {}
    if td is None:
        return {
            "tool": name,
            "title": f"未知工具：{name}",
            "summary": "未注册的工具调用",
            "mutating": False,
            "risk": "read",
            "category": "unknown",
            "details": [],
        }

    title = td.name
    summary = td.description
    details: List[str] = []

    if name == "swap_pet_skin":
        raw_t = a.get("target_pids")
        t_txt = ", ".join(str(x) for x in raw_t) if isinstance(raw_t, list) else str(raw_t or "")
        s_txt = str(a.get("skin_pid") or "")
        title = "写入精灵换肤"
        summary = f"将精灵 {t_txt} 的战斗外观替换为皮肤 #{s_txt}"
        details = [
            f"目标精灵：{t_txt}",
            f"皮肤来源：#{s_txt}",
            f"同步头像：{'是' if a.get('sync_head', True) else '否'}",
            f"自动双形态变形配对：{'是' if a.get('auto_transform', True) else '否'}",
        ]
    elif name == "apply_builtin_skin":
        sid = str(a.get("skin_id") or "")
        tpid = str(a.get("target_pid") or "默认原生精灵")
        title = "应用内置自制皮肤"
        summary = f"将内置皮肤「{sid}」写入目标精灵 {tpid}"
        details = [f"内置皮肤 ID：{sid}", f"目标精灵：{tpid}", f"同步头像：{'是' if a.get('sync_head', True) else '否'}"]
    elif name == "set_video_speed":
        mode = str(a.get("mode") or "single_pet")
        spd = a.get("speed") or (10.0 if mode == "login_takeoff_10x" else 3.0)
        title = "修改视频播放倍速"
        if mode == "login_takeoff_10x":
            summary = f"将登录飞船起飞/跃迁三段过场设为 {spd}x 极速跳过"
        elif mode == "all_pets":
            summary = f"一键将全部已缓存精灵大招视频设为 {spd}x 倍速"
        else:
            summary = f"将精灵 #{a.get('pid', '')} 的大招视频设为 {spd}x 倍速"
        details = [f"模式：{mode}", f"目标倍速：{spd}x", f"同步时间轴：{'是' if a.get('sync_timeline', True) else '否'}"]
    elif name == "manage_profile":
        act = str(a.get("action") or "").strip()
        target = str(a.get("name") or a.get("profile_id") or "").strip()
        act_lbl = {"save": "保存整装方案", "switch": "切换整装方案", "delete": "删除整装方案"}.get(act, act or "管理整装方案")
        title = act_lbl
        summary = f"{act_lbl}：{target}" if target else act_lbl
        details = [f"动作：{act_lbl}", f"方案：{target or '-'}"]
    elif name == "dressup_swap":
        kind_lbl = {
            "suit": "赛尔套装",
            "fly_mount": "飞行坐骑",
            "follow_pet": "跟随精灵",
            "nono": "NoNo 外观",
            "part": "装扮单件",
        }.get(str(a.get("kind") or ""), str(a.get("kind") or ""))
        title = f"替换{kind_lbl}"
        summary = f"将{kind_lbl} {a.get('target_id', '')} 替换为 {a.get('source_id', '')}"
        details = [f"类别：{kind_lbl}", f"目标：{a.get('target_id', '')}", f"来源：{a.get('source_id', '')}"]
    elif name == "restore_modifications":
        scope = str(a.get("scope") or "pet")
        title = "还原官服原始文件"
        if scope == "all":
            summary = "全面还原全部已生效的换肤、影音 UI、刻印与装扮修改"
        else:
            summary = f"还原精灵 #{a.get('pid', '')} 的{'原版头像' if a.get('head_only') else '模型与头像'}"
        details = [f"范围：{scope}", f"精灵：{a.get('pid', '-')}", f"仅头像：{'是' if a.get('head_only') else '否'}"]
    elif name == "reload_inactive_all":
        title = "重载全部周更失效项"
        summary = "重新同步并应用周更后检测为未生效的全部修改项"
        details = ["保留所有原始备份，仅重载已失效条目"]
    elif name == "apply_generated_image":
        tk = str(a.get("target_kind") or "")
        tk_lbl = {
            "pet_head": f"精灵 #{a.get('pid', '')} 头像",
            "battle_scene_bg": "实机对战擂台全屏 2D 背景",
            "pet_part": f"精灵 #{a.get('pid', '')} 部件 {a.get('part_name', '')}",
        }.get(tk, tk)
        title = "写入 AI 生成图片到游戏"
        summary = f"将图片「{os.path.basename(str(a.get('image_path') or ''))}」写入为 {tk_lbl}"
        details = [f"图片来源：{a.get('image_path', '')}", f"写入目标：{tk_lbl}"]
    elif name == "generate_or_edit_image":
        title = "AI 生成/编辑图片"
        summary = f"根据提示词创作预览图片（仅存导出目录，不改游戏）"
        details = [f"提示词：{str(a.get('prompt') or '')[:80]}"]
    elif name == "install_uploaded_file":
        fn = os.path.basename(str(a.get("file_path") or ""))
        tpid = str(a.get("target_pid") or "").strip()
        act = str(a.get("action") or "auto")
        title = "安装上传文件至游戏"
        if act == "import_theme_pack" or fn.lower().endswith(".seerskin"):
            summary = f"导入并应用整套主题包「{fn}」"
        elif act == "compile_and_install_swf" or fn.lower().endswith(".swf"):
            summary = f"高清编译 SWF「{fn}」并安装到精灵 #{tpid}"
        elif act == "replace_pet_video" or fn.lower().endswith(".mp4"):
            summary = f"将视频「{fn}」替换精灵 #{tpid} 的大招演出视频"
        else:
            summary = f"将模型包「{fn}」安装到精灵 #{tpid}"
        details = [f"文件：{fn}", f"目标精灵：#{tpid}" if tpid else "范围：整套主题包"]
    elif name == "install_community_swf":
        sid = str(a.get("swf_id") or a.get("skin_id") or "")
        tpid = str(a.get("target_pid") or "")
        q = str(a.get("quality") or "hd_4k")
        title = "一键下载编译并安装社区 SWF"
        summary = f"从云展厅下载「{sid}」高清编译（{q}）并安装到精灵 #{tpid}"
        details = [f"展厅条目：{sid}", f"目标精灵：#{tpid}", f"画质：{q}"]
    elif name == "replace_any_ui_sprite":
        bn = str(a.get("bundle_name") or "")
        nm = str(a.get("item_name") or "")
        fn = os.path.basename(str(a.get("image_path") or ""))
        title = "万能替换任意 UI / 道具贴图"
        summary = f"将 {bn} 中的贴图「{nm}」替换为图片「{fn}」（可随时一键还原）"
        details = [f"资源包：{bn}", f"贴图名：{nm}", f"新图片：{fn}"]
    else:
        title = f"只读查询 · {td.name}"
        summary = td.description

    return {
        "tool": td.name,
        "title": title,
        "summary": summary,
        "mutating": td.mutating,
        "risk": "write" if td.mutating else "read",
        "category": td.category,
        "details": details,
    }


def execute_tool(ctrl: Any, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """Execute a registered tool with strict running-game protection for all mutating operations."""
    td = get_tool(name)
    if td is None:
        raise AgentToolError(f"未注册的工具：{name}")

    safe_args = args if isinstance(args, dict) else {}

    # Hard safety invariant: NEVER allow any write while the game client is running
    if td.mutating:
        running = ge.detect_running_game_process()
        if running:
            raise AgentToolError(
                f"检测到游戏进程正在运行（{running}），请先关闭游戏再执行写入操作",
                reason_code="GAME_RUNNING",
                suggested_action=f"请先关闭正在运行的游戏进程 {running}，关闭后再重试本次操作",
                extra={"running_process": running},
            )

    try:
        result = td.handler(ctrl, safe_args)
    except AgentToolError:
        raise
    except (
        aip.AIProviderError,
        se.SkinEngineError,
        prof_m.ProfileManagerError,
        ads.AvatarDressupError,
        mus.MediaUiError,
        cswf.CommunitySwfError,
        swfc.SwfCompilerError,
        ar.AssetRadarError,
    ) as e:
        raise AgentToolError(str(e)) from e
    except Exception as e:
        raise AgentToolError(f"执行工具 {td.name} 失败：{e}") from e

    if not isinstance(result, dict):
        result = {"result": result}
    return result
