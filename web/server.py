"""Localhost-only (127.0.0.1) HTTP API server with session-token CSRF protection."""

from __future__ import annotations

from collections import deque
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import traceback
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

from core import agent_tools as atools
from core import ai_asset_radar as ar
from core import ai_copilot as aicop
from core import ai_providers as aip
from core import ai_stickers as astk
from core import anim_preview as anim_p
from core import app_updater as app_upd
from core import atlas_parts as ap
from core import avatar_dressup_studio as ads
from core import batch_import as bi
from core import battle_result_studio as brs
from core import builtin_skins as bskins
from core import community_swf as cswf
from core import config_diff_tables as cdt
from core import game_env as ge
from core import littlehero_studio as lhs
from core import mcp_server as mcps
from core import media_ui_studio as mus
from core import mintmark_studio as mms
from core import modes_catalog as mc
from core import modes_engine as me
from core import profile_and_art_studio as pas
from core import profile_manager as prof_m
from core import replay_manager as rpm
from core import replay_posters as rpost
from core import seerplan_videos as spv
from core import skill_fx_studio as sfx
from core import skin_engine as se
from core import sumo_studio as ss
from core import swf_compiler as swfc
from core import theme_pack as tpk
from core import tier2_studio as t2
from core import ui_layout_composer as ulc
from core import update_radar as ur
from core import weekly_digest as wdig
from core import yoo_manifest as ym


class StudioController:
    """Thread-safe controller bridging local HTTP UI and SkinEngine."""

    def __init__(self, data_root: Optional[str] = None, game_root_override: Optional[str] = None):
        self.engine = se.SkinEngine(data_root=data_root)
        self.modes = me.ModesEngine(data_root=self.engine.data_root, lock=self.engine._lock)
        self._mode_preview_cache_dir = os.path.join(self.engine.data_root, "mode_preview_cache")
        self._sumo_tex_cache_dir = os.path.join(self.engine.data_root, "sumo_spine_tex_cache")
        self.token = secrets.token_urlsafe(24)
        self.window = None  # optional pywebview window
        self.browser_mode = False
        self.shutdown_event = threading.Event()
        self._busy_lock = threading.Lock()
        self._swf_job_lock = threading.Lock()
        self._staged_preview_map: Dict[str, str] = {}
        self._ai_staged_files: set[str] = set()
        self._swf_job: Optional[Dict[str, Any]] = None
        self._swf_cancel_event = threading.Event()
        self._cswf_dl_lock = threading.Lock()
        self._cswf_dl_job: Dict[str, Any] = {"status": "idle"}
        self._cswf_dl_pause = threading.Event()
        self._cswf_dl_cancel = threading.Event()
        self._cswf_dl_queue: List[str] = []
        self._cswf_dl_send_to_workshop: bool = False
        self._allowed_preview_audio: set[str] = set()
        self._allowed_preview_video: set[str] = set()
        self._last_update_info: Optional[Dict[str, Any]] = None
        self.updater = app_upd.UpdateDownloadManager(self.engine.data_root, log=self.log)
        self._log_lock = threading.Lock()
        self._logs: deque[Tuple[int, str]] = deque(maxlen=500)
        self._log_seq = 0

        self._config_path = os.path.join(self.engine.data_root, "studio_config.json")
        self._config: Dict[str, Any] = ge.read_json(self._config_path, {})

        if game_root_override:
            self.game_root = ge.normalize_game_root(game_root_override) or game_root_override
        else:
            saved = self._config.get("game_root", "")
            self.game_root = ge.normalize_game_root(saved) or ge.detect_game_root() or saved or ""

        self.log("SeerSkin Studio 本地引擎已就绪（支持自由换肤、部件拆解、动画预览与自制皮肤）")
        if self.game_root and ge.is_valid_game_root(self.game_root):
            self.log(f"已定位游戏目录：{self.game_root}")
        else:
            self.log("未自动检测到游戏目录，请在界面中手动选择 NewSeer 目录。")

        self.replay_watcher = rpm.ReplayAutoWatcher(
            self.engine.data_root,
            enabled=bool(self._config.get("replay_auto_watch", True)),
            poll_interval=2.5,
            log_fn=self.log,
        )
        self.replay_watcher.start()
        self.copilot = aicop.CopilotManager(self)

    def _save_config(self) -> None:
        self._config["game_root"] = self.game_root
        ge.atomic_write_json(self._config_path, self._config)

    def log(self, msg: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        with self._log_lock:
            self._log_seq += 1
            self._logs.append((self._log_seq, line))

    def poll_logs(self, since: int = 0) -> Dict[str, Any]:
        with self._log_lock:
            items = [{"seq": s, "text": t} for s, t in self._logs if s > since]
            return {"seq": self._log_seq, "items": items}

    def get_state(self) -> Dict[str, Any]:
        valid = ge.is_valid_game_root(self.game_root)
        running = ge.detect_running_game_process()
        active_swaps = self.engine.load_active_swaps()
        # Group active swaps by target_pid (keeping pet_video entries separate) for clean display
        grouped: Dict[str, Dict[str, Any]] = {}
        for r in active_swaps:
            pid = str(r.get("target_pid"))
            is_vid = r.get("kind") == "pet_video"
            gkey = f"{pid}::video" if is_vid else pid
            g = grouped.setdefault(
                gkey,
                {
                    "target_pid": pid,
                    "skin_pid": r.get("skin_pid"),
                    "kind": r.get("kind", "swap"),
                    "is_video": is_vid,
                    "packages": [],
                    "time": r.get("time", ""),
                },
            )
            if r.get("package") not in g["packages"]:
                g["packages"].append(r.get("package"))
            if r.get("package") == se.PET_PKG or r.get("package") == se.CONFIG_PKG:
                g["skin_pid"] = r.get("skin_pid")
                g["kind"] = r.get("kind", "swap")

        catalog_count = 0
        name_map: Dict[str, str] = {}
        pet_live_map: Dict[str, Dict[str, Any]] = {}
        extra_live_map: Dict[str, Dict[str, Any]] = {}
        if valid:
            try:
                cat = self.engine.get_monster_catalog(self.game_root)
                catalog_count = len(cat)
                name_map = {x["id"]: x["name"] for x in cat}
            except Exception:
                pass
            try:
                pet_live_map = self.engine.inspect_active_live_status(self.game_root)
            except Exception:
                pass
            try:
                extra_live_map = self.modes.inspect_live_status(self.game_root)
            except Exception:
                pass

        builtin_by_pid = {str(x.get("pid")): x for x in bskins.list_builtin_skins(None)}
        active_list = []
        inactive_count = 0
        for gkey, info in sorted(grouped.items(), key=lambda kv: kv[1]["time"], reverse=True):
            pid = str(info["target_pid"])
            info["target_name"] = name_map.get(pid, f"#{pid}")
            sk = str(info.get("skin_pid", ""))
            # Upgrade legacy Nailong custom_recolor display gracefully
            if info.get("kind") == "recolor" and sk == "custom_recolor" and pid in builtin_by_pid:
                info["kind"] = "builtin_skin"
                info["skin_name"] = builtin_by_pid[pid].get("title", sk)
            else:
                info["skin_name"] = name_map.get(sk, sk) if sk.isdigit() else sk
            lv = pet_live_map.get(gkey, {"live": True, "reason": "已生效"})
            info["live"] = bool(lv.get("live", True))
            info["live_reason"] = str(lv.get("reason") or ("已生效" if info["live"] else "未生效"))
            if not info["live"]:
                inactive_count += 1
            active_list.append(info)

        extra_swaps_raw = self.modes.load_active_entries()
        extra_swaps = []
        for ent in extra_swaps_raw:
            e_copy = dict(ent)
            lv = extra_live_map.get(e_copy["id"], {"live": True, "reason": "已生效"})
            e_copy["live"] = bool(lv.get("live", True))
            e_copy["live_reason"] = str(lv.get("reason") or ("已生效" if e_copy["live"] else "未生效"))
            if not e_copy["live"]:
                inactive_count += 1
            extra_swaps.append(e_copy)

        sfx_raw = sfx.load_skill_fx_state(self.engine.data_root)
        sfx_entries_raw = sfx_raw.get("entries") or []
        sfx_live_items: Dict[str, Dict[str, Any]] = {}
        moves_map: Dict[int, Dict[str, Any]] = {}
        vid_audio: Dict[str, Any] = {"enabled": False, "modes": [], "cached": False}
        if valid:
            try:
                vid_audio = sfx.get_battle_video_audio_status(self.game_root)
            except Exception:
                pass
            if sfx_entries_raw:
                try:
                    sfx_live_items = (
                        sfx.inspect_skill_fx_live_status(self.game_root, self.engine.data_root).get("items") or {}
                    )
                except Exception:
                    pass
                try:
                    moves_map = sfx._load_skills_db(self.game_root).get("moves") or {}
                except Exception:
                    pass
        skill_fx_entries = self._enrich_skill_fx_entries(sfx_entries_raw, sfx_live_items, name_map, moves_map)
        for ent in skill_fx_entries:
            if not ent.get("live", True):
                inactive_count += 1

        mus_raw_entries = mus.load_media_ui_state(self.engine.data_root).get("entries") or []
        mus_inactive_ids: set = set()
        if valid and mus_raw_entries:
            try:
                mus_inactive_ids = set(
                    mus.inspect_media_ui_live_status(self.game_root, self.engine.data_root).get("inactive_ids") or []
                )
            except Exception:
                mus_inactive_ids = set()
        media_ui_entries = []
        for ent in mus_raw_entries:
            ec = dict(ent)
            is_live = str(ec.get("id") or "") not in mus_inactive_ids
            ec["live"] = is_live
            ec["can_reload"] = bool((not is_live) and os.path.isfile(str(ec.get("cache_path") or "")))
            if not is_live:
                inactive_count += 1
            media_ui_entries.append(ec)

        return {
            "app_name": "SeerSkin Studio",
            "version": app_upd.APP_VERSION,
            "is_frozen_exe": bool(getattr(sys, "frozen", False)),
            "browser_mode": bool(self.browser_mode),
            "game_root": self.game_root,
            "game_root_valid": valid,
            "game_running": running or "",
            "catalog_count": catalog_count,
            "active_swaps": active_list,
            "active_record_count": len(active_swaps),
            "extra_swaps": extra_swaps,
            "skill_fx_entries": skill_fx_entries,
            "mintmark_entries": mms.load_mintmark_state(self.engine.data_root).get("entries") or [],
            "media_ui_entries": media_ui_entries,
            "profile_art_entries": pas.list_active_profile_art(self.engine.data_root),
            "battle_result_active": brs.load_battle_result_state(self.engine.data_root),
            "battle_video_audio": vid_audio,
            "inactive_count": inactive_count,
            "auto_reapply_on_startup": bool(self._config.get("auto_reapply_on_startup", True)),
            "auto_check_update": bool(self._config.get("auto_check_update", True)),
            "presets": self.engine.load_presets(),
            "swap_plan": self.engine.load_swap_plan(),
            "theme": self._config.get("theme", "dark"),
            "data_root": self.engine.data_root,
        }

    def _enrich_skill_fx_entries(
        self,
        raw_entries: List[Dict[str, Any]],
        live_items: Dict[str, Dict[str, Any]],
        name_map: Dict[str, str],
        moves_map: Dict[int, Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for ent in raw_entries or []:
            e_copy = dict(ent)
            pid = str(e_copy.get("pet_id") or "").strip()
            e_copy["pet_name"] = name_map.get(pid, "")
            sid_val = e_copy.get("skill_id")
            if sid_val is not None and str(sid_val).isdigit():
                mv = moves_map.get(int(sid_val))
                if mv and mv.get("name"):
                    e_copy["skill_name"] = str(mv["name"])
            sv = e_copy.get("skill_voice")
            if isinstance(sv, dict) and sv.get("skill_id") and str(sv.get("skill_id")).isdigit():
                sv_copy = dict(sv)
                mv = moves_map.get(int(sv["skill_id"]))
                if mv and mv.get("name"):
                    sv_copy["skill_name"] = str(mv["name"])
                e_copy["skill_voice"] = sv_copy
            eid = str(e_copy.get("id") or "")
            lv = live_items.get(eid)
            if lv is not None:
                e_copy["live"] = bool(lv.get("live", True))
                e_copy["live_reason"] = str(lv.get("reason") or ("已生效" if e_copy["live"] else "需重载"))
            else:
                e_copy["live"] = True
                e_copy["live_reason"] = "已生效"
            out.append(e_copy)
        out.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
        return out

    # ------------------------------------------------------------------
    # API methods
    # ------------------------------------------------------------------
    def api_state(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return self.get_state()

    def api_logs(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self.poll_logs(int(payload.get("since", 0) or 0))

    def api_catalog(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not ge.is_valid_game_root(self.game_root):
            return {
                "total": 0,
                "items": [],
                "special_counts": {"all": 0, "5000": 0, "10000": 0, "duel": 0, "shadow": 0, "noanim": 0},
            }
        q = str(payload.get("query", "")).strip().lower()
        filt = str(payload.get("filter", "all")).strip()  # all | cached | uncached | special | spine | skin | transform | boss | real_id | ui_flypet | config_only | noanim
        subfilter = str(payload.get("subfilter", "all")).strip()  # all | 5000 | 10000 | duel | shadow | noanim
        order = str(payload.get("order", "desc")).strip()
        limit = min(max(int(payload.get("limit", 80) or 80), 10), 300)
        offset = max(int(payload.get("offset", 0) or 0), 0)

        items = self.engine.get_monster_catalog(self.game_root, force_refresh=bool(payload.get("refresh")))

        special_counts = {"all": 0, "5000": 0, "10000": 0, "duel": 0, "shadow": 0, "noanim": 0}
        for it in items:
            if not it.get("is_special_model"):
                continue
            if not it.get("has_anim"):
                special_counts["noanim"] += 1
                continue
            special_counts["all"] += 1
            pid_i = int(it["id"])
            sg = it.get("special_group", "")
            if 5001 <= pid_i <= 6000:
                special_counts["5000"] += 1
            if sg == "10000":
                special_counts["10000"] += 1
            elif sg == "duel":
                special_counts["duel"] += 1
            elif sg == "shadow":
                special_counts["shadow"] += 1

        out = []
        for it in items:
            if filt == "cached" and not (it["has_model"] or it.get("model_kind") == "skilltimeline"):
                continue
            elif filt == "uncached":
                if (
                    it["has_model"]
                    or it.get("model_kind") in ("skilltimeline", "real_id")
                    or it.get("is_empty_shell")
                    or it.get("is_config_only")
                    or it.get("is_ui_flypet")
                    or (int(it.get("real_id") or 0) > 0 and not it.get("is_special_model"))
                ):
                    continue
            elif filt == "special":
                if not it.get("is_special_model"):
                    continue
                if subfilter == "noanim":
                    if it.get("has_anim"):
                        continue
                else:
                    if not it.get("has_anim"):
                        continue
                    if subfilter == "5000":
                        if not (5001 <= int(it["id"]) <= 6000):
                            continue
                    elif subfilter in ("10000", "duel", "shadow"):
                        if it.get("special_group") != subfilter:
                            continue
            elif filt == "spine" and it.get("model_kind") != "skilltimeline":
                continue
            elif filt == "skin" and it.get("kind_tag") != "skin":
                continue
            elif filt == "transform" and not (it.get("transform") or it.get("base_form_id")):
                continue
            elif filt == "boss" and it.get("kind_tag") != "boss":
                continue
            elif filt == "real_id" and not (
                it.get("model_kind") == "real_id"
                or (int(it.get("real_id") or 0) > 0 and not it.get("has_model") and not it.get("is_special_model"))
            ):
                continue
            elif filt == "ui_flypet" and not it.get("is_ui_flypet"):
                continue
            elif filt == "config_only" and not it.get("is_config_only"):
                continue
            elif filt == "noanim" and not it.get("is_empty_shell"):
                continue
            if q:
                rid_s = str(it.get("real_id") or "")
                note_low = str(it.get("special_note") or "").lower()
                if q not in it["id"] and q not in it["name"].lower() and q != rid_s and q not in note_low:
                    continue
            out.append(it)
        if order != "asc":
            out.reverse()
        try:
            sp_uncached = self.engine.inspect_special_anim_cache_summary(self.game_root)
        except Exception:
            sp_uncached = {"total": 0, "cached": 0, "count": 0, "pids": [], "bytes": 0}
        return {
            "total": len(out),
            "items": out[offset : offset + limit],
            "special_counts": special_counts,
            "special_uncached": sp_uncached,
        }

    def api_set_theme(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        theme = "light" if payload.get("theme") == "light" else "dark"
        self._config["theme"] = theme
        self._save_config()
        return {"theme": theme}

    def api_set_game_dir(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        raw_path = str(payload.get("path", "")).strip()
        norm = ge.normalize_game_root(raw_path)
        if not norm:
            raise se.SkinEngineError(f"未在路径下找到 Seer_Data/yoo/PetAnimPackage：{raw_path}")
        self.game_root = norm
        self._save_config()
        self.log(f"游戏目录已更新为：{norm}")
        return self.get_state()

    def api_auto_detect_dir(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        found = ge.detect_game_root()
        if not found:
            raise se.SkinEngineError("未自动检测到赛尔号安装目录，请手动选择 NewSeer 文件夹")
        self.game_root = found
        self._save_config()
        self.log(f"自动检测到游戏目录：{found}")
        return self.get_state()

    def _resolve_initial_dir(
        self,
        hint_dir: str = "",
        pid: str = "",
        kind: str = "any",
    ) -> str:
        """Pick the most helpful initial folder for file dialogs."""
        cands: List[str] = []
        if hint_dir:
            d = hint_dir if os.path.isdir(hint_dir) else os.path.dirname(hint_dir)
            if d:
                cands.append(d)
        pid_s = str(pid or "").strip()
        if pid_s.isdigit():
            cands.append(os.path.join(self.engine.data_root, "exports", f"pet_{pid_s}_parts"))
            cands.append(os.path.join(self.engine.data_root, "exports", f"pet_{pid_s}"))
        last_dir = str(self._config.get(f"last_dir_{kind}", "")).strip()
        if last_dir:
            cands.append(last_dir)
        cands.append(os.path.join(self.engine.data_root, "exports"))
        cands.append(self.engine.data_root)
        for c in cands:
            if c and os.path.isdir(c):
                return os.path.abspath(c)
        return ""

    def _win32_open_file_dialog(
        self,
        filetypes: Optional[List[Tuple[str, str]]] = None,
        title: str = "选择文件",
        initial_dir: str = "",
    ) -> str:
        """Pure-ctypes Win32 GetOpenFileNameW dialog (works on Win7-11 without tkinter/pywebview)."""
        import ctypes
        from ctypes import wintypes

        class OPENFILENAMEW(ctypes.Structure):
            _fields_ = [
                ("lStructSize", wintypes.DWORD),
                ("hwndOwner", wintypes.HWND),
                ("hInstance", wintypes.HINSTANCE),
                ("lpstrFilter", wintypes.LPCWSTR),
                ("lpstrCustomFilter", wintypes.LPWSTR),
                ("nMaxCustFilter", wintypes.DWORD),
                ("nFilterIndex", wintypes.DWORD),
                ("lpstrFile", wintypes.LPWSTR),
                ("nMaxFile", wintypes.DWORD),
                ("lpstrFileTitle", wintypes.LPWSTR),
                ("nMaxFileTitle", wintypes.DWORD),
                ("lpstrInitialDir", wintypes.LPCWSTR),
                ("lpstrTitle", wintypes.LPCWSTR),
                ("Flags", wintypes.DWORD),
                ("nFileOffset", wintypes.WORD),
                ("nFileExtension", wintypes.WORD),
                ("lpstrDefExt", wintypes.LPCWSTR),
                ("lCustData", wintypes.LPARAM),
                ("lpfnHook", wintypes.LPVOID),
                ("lpTemplateName", wintypes.LPCWSTR),
                ("pvReserved", wintypes.LPVOID),
                ("dwReserved", wintypes.DWORD),
                ("FlagsEx", wintypes.DWORD),
            ]

        buf = ctypes.create_unicode_buffer(32768)
        pairs = filetypes or [("所有文件", "*.*")]
        filt_parts = []
        for lbl, pat in pairs:
            filt_parts.append(f"{lbl} ({pat})")
            filt_parts.append(pat)
        filt_str = "\0".join(filt_parts) + "\0\0"
        ofn = OPENFILENAMEW()
        ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
        ofn.lpstrFilter = filt_str
        ofn.lpstrFile = ctypes.cast(buf, wintypes.LPWSTR)
        ofn.nMaxFile = len(buf)
        ofn.lpstrInitialDir = initial_dir if (initial_dir and os.path.isdir(initial_dir)) else None
        ofn.lpstrTitle = title
        # OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR | OFN_EXPLORER
        ofn.Flags = 0x00001000 | 0x00000800 | 0x00000008 | 0x00080000
        if ctypes.windll.comdlg32.GetOpenFileNameW(ctypes.byref(ofn)):
            return buf.value
        return ""

    def _win32_browse_folder_dialog(self, title: str = "选择文件夹") -> str:
        """Pure-ctypes Win32 SHBrowseForFolderW dialog (works on Win7-11 without tkinter/pywebview)."""
        import ctypes
        from ctypes import wintypes

        class BROWSEINFOW(ctypes.Structure):
            _fields_ = [
                ("hwndOwner", wintypes.HWND),
                ("pidlRoot", wintypes.LPVOID),
                ("pszDisplayName", wintypes.LPWSTR),
                ("lpszTitle", wintypes.LPCWSTR),
                ("ulFlags", wintypes.UINT),
                ("lpfn", wintypes.LPVOID),
                ("lParam", wintypes.LPARAM),
                ("iImage", ctypes.c_int),
            ]

        display_buf = ctypes.create_unicode_buffer(260)
        bi = BROWSEINFOW()
        bi.pszDisplayName = ctypes.cast(display_buf, wintypes.LPWSTR)
        bi.lpszTitle = title
        # BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE
        bi.ulFlags = 0x00000001 | 0x00000040
        shell32 = ctypes.windll.shell32
        ole32 = ctypes.windll.ole32
        ole32.CoInitialize(None)
        shell32.SHBrowseForFolderW.restype = wintypes.LPVOID
        shell32.SHGetPathFromIDListW.argtypes = [wintypes.LPVOID, wintypes.LPWSTR]
        shell32.SHGetPathFromIDListW.restype = wintypes.BOOL
        ole32.CoTaskMemFree.argtypes = [wintypes.LPVOID]
        pidl = shell32.SHBrowseForFolderW(ctypes.byref(bi))
        if not pidl:
            return ""
        try:
            path_buf = ctypes.create_unicode_buffer(32768)
            if shell32.SHGetPathFromIDListW(pidl, path_buf):
                return path_buf.value
            return ""
        finally:
            ole32.CoTaskMemFree(pidl)

    def _tk_dialog(
        self,
        mode: str,
        filetypes: Optional[List[Tuple[str, str]]] = None,
        title: str = "选择文件",
        initial_dir: str = "",
    ) -> str:
        init_d = initial_dir if (initial_dir and os.path.isdir(initial_dir)) else ""
        # Prefer pywebview native dialog when running inside desktop window
        if self.window is not None:
            try:
                import webview
                fd_enum = getattr(webview, "FileDialog", None)
                dlg_folder = getattr(fd_enum, "FOLDER", None) if fd_enum is not None else getattr(webview, "FOLDER_DIALOG")
                dlg_open = getattr(fd_enum, "OPEN", None) if fd_enum is not None else getattr(webview, "OPEN_DIALOG")
                if mode == "dir":
                    res = self.window.create_file_dialog(dlg_folder, directory=init_d)
                else:
                    ft = tuple(f"{lbl} ({pat})" for lbl, pat in (filetypes or [("所有文件", "*.*")]))
                    res = self.window.create_file_dialog(
                        dlg_open, directory=init_d, allow_multiple=False, file_types=ft
                    )
                if res and len(res) > 0:
                    return str(res[0])
                return ""
            except Exception:
                pass
        # Pure Win32 fallback (works cleanly on Win7/browser mode where tkinter is absent)
        if os.name == "nt":
            try:
                if mode == "dir":
                    return self._win32_browse_folder_dialog(title=title)
                return self._win32_open_file_dialog(filetypes=filetypes, title=title, initial_dir=init_d)
            except Exception:
                pass
        # Fallback to tkinter dialog
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            if mode == "dir":
                return filedialog.askdirectory(title=title, initialdir=init_d or None) or ""
            return (
                filedialog.askopenfilename(
                    title=title,
                    filetypes=filetypes or [("所有文件", "*.*")],
                    initialdir=init_d or None,
                )
                or ""
            )
        finally:
            root.destroy()

    def api_cache_pets(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        raw_pids = payload.get("pids", "")
        include_head = bool(payload.get("include_head", True))
        return self._run_exclusive(
            lambda: {
                "result": self.engine.cache_pets_from_cdn(
                    self.game_root,
                    raw_pids,
                    include_head=include_head,
                    include_skilltimeline=True,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_shutdown(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        self.log("正在退出本地后台服务...")
        self.shutdown_event.set()
        return {"ok": True}

    def api_browse_dir(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        init_d = self.game_root if (self.game_root and os.path.isdir(self.game_root)) else ""
        chosen = self._tk_dialog("dir", title="选择赛尔号安装目录 (NewSeer)", initial_dir=init_d)
        if not chosen:
            return {"cancelled": True, "state": self.get_state()}
        norm = ge.normalize_game_root(chosen)
        if not norm:
            raise se.SkinEngineError(f"所选目录不含 Seer_Data/yoo：{chosen}")
        self.game_root = norm
        self._save_config()
        self.log(f"已选择游戏目录：{norm}")
        return {"cancelled": False, "state": self.get_state()}

    def api_browse_folder(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Read-only folder chooser dialog (does NOT alter game_root)."""
        title = str(payload.get("title") or "选择文件夹").strip()
        init_d = str(payload.get("initial_dir") or self._config.get("last_batch_folder") or "").strip()
        if init_d and not os.path.isdir(init_d):
            init_d = ""
        chosen = self._tk_dialog("dir", title=title, initial_dir=init_d)
        if chosen and os.path.isdir(chosen):
            self._config["last_batch_folder"] = chosen
            self._save_config()
        return {"cancelled": not bool(chosen), "path": chosen or ""}

    def api_browse_file(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        kind = str(payload.get("kind", "any"))
        hint_dir = str(payload.get("initial_dir", "")).strip()
        pid = str(payload.get("pid", "")).strip()
        if kind == "bundle":
            ft = [("Unity AssetBundle", "*.bundle;__data;*.*"), ("所有文件", "*.*")]
            title = "选择自定义模型文件 (.bundle / __data)"
        elif kind == "png":
            ft = [("图片文件", "*.png;*.jpg;*.jpeg;*.webp"), ("所有文件", "*.*")]
            title = "选择贴图或头像图片"
        elif kind == "mp4":
            ft = [("MP4 视频文件", "*.mp4"), ("所有文件", "*.*")]
            title = "选择自定义大招视频 (.mp4)"
        elif kind == "wav":
            ft = [("WAV 音频文件", "*.wav"), ("所有文件", "*.*")]
            title = "选择自定义语音文件 (.wav)"
        elif kind == "swf":
            ft = [("Flash SWF 精灵文件", "*.swf"), ("所有文件", "*.*")]
            title = "选择要转换的 Flash .swf 文件"
        elif kind == "ffdec":
            ft = [("JPEXS FFDec CLI", "ffdec-cli.exe;ffdec.bat;ffdec.exe"), ("可执行文件", "*.exe;*.bat"), ("所有文件", "*.*")]
            title = "定位 JPEXS FFDec (ffdec-cli.exe)"
        else:
            ft = [("所有文件", "*.*")]
            title = "选择文件"
        init_d = self._resolve_initial_dir(hint_dir=hint_dir, pid=pid, kind=kind)
        chosen = self._tk_dialog("file", filetypes=ft, title=title, initial_dir=init_d)
        if chosen:
            self._config[f"last_dir_{kind}"] = os.path.dirname(os.path.abspath(chosen))
            self._save_config()
        return {"cancelled": not bool(chosen), "path": chosen}

    def api_open_folder(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        folder = str(payload.get("path", "")).strip()
        if not folder or not os.path.isdir(folder):
            raise se.SkinEngineError(f"目录不存在：{folder}")
        if os.name == "nt":
            os.startfile(folder)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", folder])
        return {"opened": folder}

    def _run_exclusive(self, fn: Callable[[], Any]) -> Any:
        if not self._busy_lock.acquire(blocking=False):
            raise se.SkinEngineError("当前已有换肤或还原任务正在执行，请稍候完成")
        try:
            return fn()
        finally:
            self._busy_lock.release()

    @staticmethod
    def _decode_b64_png(raw: Any) -> Optional[bytes]:
        if not raw or not isinstance(raw, str):
            return None
        s = raw.strip()
        if not s:
            return None
        if "," in s and s.lower().startswith("data:"):
            s = s.split(",", 1)[1]
        import base64

        return base64.b64decode(s)

    def api_swap(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target_pid = payload.get("target_pid")
        skin_pid = payload.get("skin_pid")
        head_target = payload.get("head_target") or None
        sync_head = bool(payload.get("sync_head", True))
        inherit_moves = bool(payload.get("inherit_moves", True))
        pair_transform = bool(payload.get("pair_transform", False))
        target_transform_pid = str(payload.get("target_transform_pid", "")).strip()
        skin_transform_pid = str(payload.get("skin_transform_pid", "")).strip()
        custom_head_bytes = self._decode_b64_png(payload.get("custom_head_b64"))

        items = [(target_pid, skin_pid, head_target)]
        if pair_transform and target_transform_pid and skin_transform_pid:
            items.append((target_transform_pid, skin_transform_pid, target_transform_pid))

        return self._run_exclusive(
            lambda: {
                "result": self.engine.swap_batch(
                    self.game_root,
                    items,
                    sync_head=sync_head,
                    inherit_moves=inherit_moves,
                    custom_head_png_bytes=custom_head_bytes,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_avatar_sources(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target_pid = str(payload.get("target_pid", "") or "").strip()
        skin_pid_hint = str(payload.get("skin_pid", "") or "").strip()
        bundle_name = os.path.basename(str(payload.get("bundle_name", "") or "").strip())
        local_bp = ""
        if bundle_name:
            cand = os.path.join(swfc.swf_custom_dir(self.engine.data_root), bundle_name)
            if os.path.isfile(cand):
                local_bp = cand
        return self.engine.load_avatar_editor_sources(
            self.game_root,
            target_pid,
            skin_pid_hint=skin_pid_hint,
            local_bundle_path=local_bp,
            log=self.log,
        )

    def api_update_pet_head_only(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        raw_pids = payload.get("target_pids")
        if isinstance(raw_pids, list):
            pids = [str(x).strip().lstrip("#") for x in raw_pids if str(x).strip()]
        else:
            p1 = str(payload.get("target_pid", "") or "").strip().lstrip("#")
            pids = [p1] if p1 else []
        if not pids:
            raise se.SkinEngineError("请先选择至少一只目标精灵")
        head_bytes = self._decode_b64_png(payload.get("head_b64"))
        if not head_bytes:
            raise se.SkinEngineError("缺少裁剪后的 200×200 头像数据")

        def _do():
            res_list = []
            for pid in pids:
                res_list.append(
                    self.engine.update_pet_head_only(self.game_root, pid, head_bytes, log=self.log)
                )
            return {"count": len(res_list), "items": res_list, "state": self.get_state()}

        return self._run_exclusive(_do)

    def api_special_call(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        preset = str(payload.get("preset", "")).strip()
        target_pid = str(payload.get("target_pid", "")).strip()
        real_id = str(payload.get("real_id", "")).strip()
        transform_id = str(payload.get("transform_id", "")).strip() or None

        extra_ids: List[str] = []
        poly_updates: Optional[Dict[int, str]] = None
        head_pairs: Optional[List[Tuple[str, str]]] = None

        if preset == "4950":
            target_pid = "4950"
            if not transform_id:
                raise se.SkinEngineError("帝皇之戎改调用请同时填写本体与变形借用序号")
            extra_ids = ["1400871"]
            poly_updates = {1: transform_id, 5: transform_id}
            head_pairs = [
                ("4950", real_id),
                ("290004950", transform_id),
                ("1400871", real_id),
                ("2900871", transform_id),
            ]
        elif preset == "4950_to_1400871":
            target_pid = "4950"
            real_id = "1400871"
            transform_id = "2900871"
            extra_ids = []
            poly_updates = {1: "2900871"}
            head_pairs = [
                ("4950", "1400871"),
                ("290004950", "2900871"),
            ]
        else:
            if payload.get("sync_head", True):
                head_pairs = [(target_pid, real_id)]

        return self._run_exclusive(
            lambda: {
                "result": self.engine.install_special_call(
                    self.game_root,
                    target_pid=target_pid,
                    real_id=real_id,
                    transform_id=transform_id,
                    extra_monster_ids=extra_ids,
                    poly_updates=poly_updates,
                    head_pairs=head_pairs,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_inspect_pet(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = payload.get("pid")
        return self.engine.inspect_pet_bundle(self.game_root, pid)

    def api_pet_anim_data(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = payload.get("pid")
        use_official = bool(payload.get("official_backup", False))
        return anim_p.extract_pet_animation_data(
            self.game_root, pid, data_root=self.engine.data_root, use_official_backup=use_official
        )

    def api_pet_export_gif(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        frames = payload.get("frames") or []
        fps = int(payload.get("fps", 24) or 24)
        prefix = str(payload.get("filename_prefix", "pet")).strip() or "pet"
        target_size = int(payload.get("target_size", 512) or 512)
        bg_mode = str(payload.get("bg_mode", "transparent") or "transparent").strip()
        auto_crop = bool(payload.get("auto_crop", True))
        alpha_threshold = int(payload.get("alpha_threshold", 64) or 64)
        res = anim_p.export_pet_anim_gif(
            self.engine.data_root,
            frames,
            fps=fps,
            filename_prefix=prefix,
            target_size=target_size,
            bg_mode=bg_mode,
            auto_crop=auto_crop,
            alpha_threshold=alpha_threshold,
            out_subdir="pet_gifs",
        )
        bg_lbl = {"transparent": "透明底", "dark": "深色底", "light": "浅色底"}.get(res["bg_mode"], res["bg_mode"])
        self.log(
            f"[动画GIF] 已导出：{res['filename']}（{res['width']}×{res['height']} / {res['frames']} 帧 / "
            f"{res['fps']} FPS / {bg_lbl} / {max(1, res['size_bytes'] // 1024)} KB）"
        )
        return res

    def api_pet_export_png(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        frame = str(payload.get("frame", "")).strip()
        prefix = str(payload.get("filename_prefix", "pet")).strip() or "pet"
        target_size = int(payload.get("target_size", 720) or 720)
        bg_mode = str(payload.get("bg_mode", "transparent") or "transparent").strip()
        auto_crop = bool(payload.get("auto_crop", True))
        res = anim_p.export_pet_anim_png(
            self.engine.data_root,
            frame,
            filename_prefix=prefix,
            target_size=target_size,
            bg_mode=bg_mode,
            auto_crop=auto_crop,
            out_subdir="pet_gifs",
        )
        self.log(f"[动画快照] 已导出 PNG：{res['filename']}（{res['width']}×{res['height']}）")
        return res

    def api_pet_export_webp(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        frames = payload.get("frames") or []
        fps = int(payload.get("fps", 24) or 24)
        prefix = str(payload.get("filename_prefix", "pet")).strip() or "pet"
        target_size = int(payload.get("target_size", 512) or 512)
        bg_mode = str(payload.get("bg_mode", "transparent") or "transparent").strip()
        auto_crop = bool(payload.get("auto_crop", True))
        lossless = bool(payload.get("lossless", False))
        quality = int(payload.get("quality", 92) or 92)
        res = anim_p.export_pet_anim_webp(
            self.engine.data_root,
            frames,
            fps=fps,
            filename_prefix=prefix,
            target_size=target_size,
            bg_mode=bg_mode,
            auto_crop=auto_crop,
            lossless=lossless,
            quality=quality,
            out_subdir="pet_gifs",
        )
        self.log(
            f"[透明WebP] 已导出：{res['filename']}（{res['width']}×{res['height']} / {res['frames']} 帧 / "
            f"{res['fps']} FPS / {max(1, res['size_bytes'] // 1024)} KB）"
        )
        return res

    def api_pet_export_png_zip(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        frames = payload.get("frames") or []
        fps = int(payload.get("fps", 24) or 24)
        prefix = str(payload.get("filename_prefix", "pet")).strip() or "pet"
        target_size = int(payload.get("target_size", 512) or 512)
        bg_mode = str(payload.get("bg_mode", "transparent") or "transparent").strip()
        auto_crop = bool(payload.get("auto_crop", True))
        res = anim_p.export_pet_anim_png_zip(
            self.engine.data_root,
            frames,
            fps=fps,
            filename_prefix=prefix,
            target_size=target_size,
            bg_mode=bg_mode,
            auto_crop=auto_crop,
            out_subdir="pet_gifs",
        )
        self.log(
            f"[PNG序列ZIP] 已导出：{res['filename']}（{res['width']}×{res['height']} / {res['frames']} 帧 / "
            f"{max(1, res['size_bytes'] // 1024)} KB）"
        )
        return res

    def api_parts_reference_map(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(payload.get("pid", "")).strip()
        return ap.generate_parts_reference_map(self.game_root, self.engine.data_root, pid)

    def api_parts_dir_sig(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(payload.get("pid", "")).strip()
        return ap.get_parts_dir_signature(self.engine.data_root, pid)

    # ---- v2.0 Local Multi-Profile Loadout Manager ----
    def api_profiles_list(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return prof_m.list_profiles(self.engine.data_root)

    def api_profile_save(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return prof_m.save_current_as_profile(
            self.game_root,
            self.engine.data_root,
            name=str(payload.get("name") or ""),
            note=str(payload.get("note") or ""),
            icon=str(payload.get("icon") or "🎭"),
            author=str(payload.get("author") or ""),
            overwrite_id=str(payload.get("overwrite_id") or ""),
        )

    def api_profile_import(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return prof_m.import_seerskin_as_profile(
            self.engine.data_root,
            str(payload.get("path") or ""),
            name=str(payload.get("name") or ""),
            icon=str(payload.get("icon") or "📦"),
        )

    def api_profile_update(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return prof_m.update_profile_meta(
            self.engine.data_root,
            str(payload.get("profile_id") or ""),
            name=payload.get("name"),
            note=payload.get("note"),
            icon=payload.get("icon"),
        )

    def api_profile_delete(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return prof_m.delete_profile(self.engine.data_root, str(payload.get("profile_id") or ""))

    def api_profile_switch(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(payload.get("profile_id") or "").strip()
        clean_first = bool(payload.get("clean_first", True))

        def _do():
            res = prof_m.switch_profile(
                self.game_root,
                self.engine.data_root,
                pid,
                clean_first=clean_first,
                log=self.log,
            )
            res["state"] = self.get_state()
            return res

        return self._run_exclusive(_do)

    # ---- v2.0 Batch Folder Image Replacement ----
    def api_batch_import_preview(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return bi.preview_batch_folder(
            self.game_root,
            self.engine.data_root,
            str(payload.get("target_kind") or "pet_type"),
            folder_path=str(payload.get("folder_path") or ""),
            file_paths=payload.get("file_paths"),
            pack_id=str(payload.get("pack_id") or ""),
        )

    def api_batch_import_apply(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        def _do():
            res = bi.apply_batch_folder(
                self.game_root,
                self.engine.data_root,
                str(payload.get("target_kind") or "pet_type"),
                folder_path=str(payload.get("folder_path") or ""),
                file_paths=payload.get("file_paths"),
                pack_id=str(payload.get("pack_id") or ""),
                fit_mode=str(payload.get("fit_mode") or "contain"),
                selected_targets=payload.get("selected_targets"),
                log=self.log,
            )
            res["state"] = self.get_state()
            return res

        return self._run_exclusive(_do)

    # ---- v2.0 Replay Analytics & Battle Report Poster ----
    def api_replay_analytics(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        focus_uid = int(payload.get("focus_uid") or 0)
        return rpost.compute_replay_analytics(self.game_root, self.engine.data_root, focus_uid=focus_uid)

    def api_replay_export_poster(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        key = str(payload.get("key") or "").strip()
        res = rpost.render_replay_poster_png(self.game_root, self.engine.data_root, key)
        self.log(f"[战报海报] 已生成：{res['filename']}（{res['width']}×{res['height']}）")
        return res

    # ---- v2.0 Weekly Digest Poster & Preview Banners ----
    def api_radar_preview_banners(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        lim = int(payload.get("limit") or 16)
        items = wdig.list_weekly_preview_banners(self.game_root, self.engine.data_root, limit=lim)
        return {"items": items, "count": len(items)}

    def api_radar_export_digest_poster(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        res = wdig.render_weekly_digest_poster_png(
            self.game_root,
            self.engine.data_root,
            title=str(payload.get("title") or ""),
            include_diff_pkg=str(payload.get("include_diff_pkg") or ""),
            old_ver=str(payload.get("old_ver") or ""),
            new_ver=str(payload.get("new_ver") or ""),
        )
        self.log(f"[周更日报] 已出图：{res['filename']}（{res['width']}×{res['height']}）")
        return res

    # ---- v2.0 Seer Avatar Dressup / Suits / Wings / Mounts / Follow / NoNo ----
    def api_avatar_state(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return ads.load_avatar_state(self.engine.data_root)

    def api_avatar_list_suits(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return ads.list_suits(
            self.game_root,
            self.engine.data_root,
            query=str(payload.get("query") or ""),
            only_cached=bool(payload.get("only_cached", False)),
            limit=int(payload.get("limit") or 80),
            offset=int(payload.get("offset") or 0),
        )

    def api_avatar_list_cloths(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return ads.list_cloth_parts(
            self.game_root,
            self.engine.data_root,
            query=str(payload.get("query") or ""),
            part_filter=str(payload.get("part_filter") or ""),
            only_cached=bool(payload.get("only_cached", False)),
            limit=int(payload.get("limit") or 80),
            offset=int(payload.get("offset") or 0),
        )

    def api_avatar_list_fly_mounts(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return ads.list_fly_mounts(
            self.game_root,
            self.engine.data_root,
            query=str(payload.get("query") or ""),
        )

    def api_avatar_list_nono(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return ads.list_nono_targets(self.game_root, self.engine.data_root)

    def api_avatar_swap_suit(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        def _do():
            res = ads.swap_suit(
                self.game_root,
                self.engine.data_root,
                int(payload.get("target_suit_id") or 0),
                int(payload.get("source_suit_id") or 0),
                log=self.log,
            )
            res["state"] = self.get_state()
            return res

        return self._run_exclusive(_do)

    def api_avatar_swap_cloth(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        def _do():
            res = ads.swap_cloth_part(
                self.game_root,
                self.engine.data_root,
                int(payload.get("target_cloth_id") or 0),
                int(payload.get("source_cloth_id") or 0),
                log=self.log,
            )
            res["state"] = self.get_state()
            return res

        return self._run_exclusive(_do)

    def api_avatar_replace_cloth_tex(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        def _do():
            raw_id = payload.get("target_cloth_id")
            tid = int(raw_id) if str(raw_id).isdigit() else str(raw_id or "")
            res = ads.replace_cloth_texture(
                self.game_root,
                self.engine.data_root,
                tid,
                str(payload.get("image_path") or ""),
                log=self.log,
            )
            res["state"] = self.get_state()
            return res

        return self._run_exclusive(_do)

    def api_avatar_swap_fly(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        def _do():
            res = ads.swap_fly_mount(
                self.game_root,
                self.engine.data_root,
                str(payload.get("target_id") or ""),
                str(payload.get("source_id") or ""),
                log=self.log,
            )
            res["state"] = self.get_state()
            return res

        return self._run_exclusive(_do)

    def api_avatar_replace_fly_tex(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        def _do():
            res = ads.replace_fly_mount_texture(
                self.game_root,
                self.engine.data_root,
                str(payload.get("target_id") or ""),
                str(payload.get("image_path") or ""),
                log=self.log,
            )
            res["state"] = self.get_state()
            return res

        return self._run_exclusive(_do)

    def api_avatar_swap_follow(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        def _do():
            res = ads.swap_follow_pet(
                self.game_root,
                self.engine.data_root,
                str(payload.get("target_pid") or ""),
                str(payload.get("source_pid") or ""),
                log=self.log,
            )
            res["state"] = self.get_state()
            return res

        return self._run_exclusive(_do)

    def api_avatar_replace_nono(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        def _do():
            res = ads.replace_nono_texture(
                self.game_root,
                self.engine.data_root,
                str(payload.get("target_key") or ""),
                str(payload.get("image_path") or ""),
                log=self.log,
            )
            res["state"] = self.get_state()
            return res

        return self._run_exclusive(_do)

    def api_avatar_restore(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        def _do():
            eid = payload.get("entry_id")
            eid_norm = str(eid).strip() if eid else None
            res = ads.restore_avatar_entry(
                self.game_root,
                self.engine.data_root,
                entry_id=eid_norm,
                log=self.log,
            )
            res["state"] = self.get_state()
            return res

        return self._run_exclusive(_do)

    def api_avatar_export_tex(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        kind = str(payload.get("kind") or "cloth_tex").strip()
        iid = str(payload.get("id") or "").strip()
        label = str(payload.get("label") or "").strip()
        open_dir = bool(payload.get("open_folder", True))
        res = ads.export_preview_to_disk(self.game_root, self.engine.data_root, kind, iid, label=label)
        self.log(f"[赛尔装扮] {res['message']} -> {res['out_dir']}")
        if open_dir and os.path.isdir(res["out_dir"]):
            try:
                if os.name == "nt":
                    os.startfile(res["out_dir"])  # type: ignore[attr-defined]
            except Exception:
                pass
        return res

    def api_pet_videos(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        if not ge.is_valid_game_root(self.game_root):
            return {"items": []}
        return {"items": self.engine.list_all_pet_videos(self.game_root)}

    def api_pet_video_export(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(payload.get("pid", "")).strip()
        return self.engine.export_pet_video_mp4(self.game_root, pid, log=self.log)

    def api_pet_video_replace(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(payload.get("pid", "")).strip()
        mp4_path = str(payload.get("mp4_path", "")).strip()
        if not mp4_path:
            chosen = self._tk_dialog(
                "file",
                filetypes=[("MP4 视频文件", "*.mp4"), ("所有文件", "*.*")],
                title=f"选择替换精灵 #{pid} 技能演出视频 (.mp4)",
            )
            if not chosen:
                return {"cancelled": True}
            mp4_path = chosen
        return self._run_exclusive(
            lambda: {
                "cancelled": False,
                "result": self.engine.replace_pet_video_mp4(
                    self.game_root, pid, mp4_path, log=self.log
                ),
                "state": self.get_state(),
            }
        )

    def api_pet_video_restore(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(payload.get("pid", "")).strip()
        return self._run_exclusive(
            lambda: {
                "result": self.engine.restore_pet_video(self.game_root, pid, log=self.log),
                "state": self.get_state(),
            }
        )

    def api_pet_video_speed(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(payload.get("pid", "")).strip()
        speed = float(payload.get("speed", 1.0) or 1.0)
        sync_timeline = bool(payload.get("sync_timeline", True))
        return self._run_exclusive(
            lambda: {
                "result": self.engine.set_pet_video_speed(
                    self.game_root, pid, speed, sync_timeline=sync_timeline, log=self.log
                ),
                "state": self.get_state(),
            }
        )

    def api_pet_video_speed_all(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        speed = float(payload.get("speed", 1.0) or 1.0)
        sync_timeline = bool(payload.get("sync_timeline", True))
        return self._run_exclusive(
            lambda: {
                "result": self.engine.set_all_pet_videos_speed(
                    self.game_root, speed, sync_timeline=sync_timeline, log=self.log
                ),
                "state": self.get_state(),
            }
        )

    def api_export_textures(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = payload.get("pid")
        return self._run_exclusive(
            lambda: self.engine.export_pet_textures(self.game_root, pid, log=self.log)
        )

    def api_split_parts(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = payload.get("pid")
        return self._run_exclusive(
            lambda: ap.split_pet_atlas_parts(self.game_root, self.engine.data_root, pid, log=self.log)
        )

    def api_refresh_parts(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = payload.get("pid")
        meta = ap.load_pet_parts_status(self.engine.data_root, pid)
        if not meta:
            raise se.SkinEngineError(f"尚未拆解精灵 #{pid} 的部件，请先点击「一键拆解为独立部件」")
        return meta

    def api_replace_part(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(payload.get("pid", "")).strip()
        filename = os.path.basename(str(payload.get("filename", "")).strip())
        src_path = str(payload.get("src_path", "")).strip()
        meta = ap.load_pet_parts_status(self.engine.data_root, pid)
        if not meta:
            raise se.SkinEngineError("请先拆解部件")
        if not src_path:
            chosen = self._tk_dialog(
                "file",
                filetypes=[("图片文件", "*.png;*.webp;*.jpg;*.jpeg"), ("所有文件", "*.*")],
                title=f"选择替换图片 -> {filename}",
                initial_dir=meta.get("parts_dir") or meta.get("out_dir") or "",
            )
            if not chosen:
                return {"cancelled": True}
            src_path = chosen
        if not os.path.isfile(src_path):
            raise se.SkinEngineError(f"替换图片不存在：{src_path}")
        dst_path = os.path.join(meta["parts_dir"], filename)
        if not os.path.isfile(dst_path):
            raise se.SkinEngineError(f"目标部件文件不存在：{filename}")
        # Normalize to RGBA PNG when replacing
        from PIL import Image
        with Image.open(src_path) as im0:
            im0.convert("RGBA").save(dst_path, format="PNG")
        self.log(f"[部件替换] {filename} <- {os.path.basename(src_path)}")
        return {"cancelled": False, "meta": ap.load_pet_parts_status(self.engine.data_root, pid)}

    def api_apply_parts(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(payload.get("pid", "")).strip()
        head_png_path = str(payload.get("head_png_path", "")).strip()
        head_bytes = None
        if head_png_path:
            if not os.path.isfile(head_png_path):
                raise se.SkinEngineError(f"自定义头像文件不存在：{head_png_path}")
            with open(head_png_path, "rb") as f:
                head_bytes = f.read()

        def _do():
            rebuilt_map, changed_names = ap.rebuild_atlases_from_parts(
                self.engine.data_root, pid, log=self.log
            )
            res = self.engine.apply_recolored_textures(
                self.game_root,
                pid,
                rebuilt_map,
                custom_head_png=head_bytes,
                log=self.log,
            )
            res["changed_parts"] = changed_names
            return {"result": res, "state": self.get_state()}

        return self._run_exclusive(_do)

    def api_apply_recolor(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target_pid = payload.get("target_pid")
        texture_files = payload.get("texture_files") or {}
        head_png_path = str(payload.get("head_png_path", "")).strip()
        head_bytes = None
        if head_png_path:
            if not os.path.isfile(head_png_path):
                raise se.SkinEngineError(f"自定义头像文件不存在：{head_png_path}")
            with open(head_png_path, "rb") as f:
                head_bytes = f.read()
        return self._run_exclusive(
            lambda: {
                "result": self.engine.apply_recolored_textures(
                    self.game_root,
                    target_pid,
                    texture_files,
                    custom_head_png=head_bytes,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_install_custom_bundle(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target_pid = payload.get("target_pid")
        bundle_path = str(payload.get("bundle_path", "")).strip()
        source_label = str(payload.get("source_label", "")).strip()
        head_png_path = str(payload.get("head_png_path", "")).strip()
        head_bytes = None
        if head_png_path:
            if not os.path.isfile(head_png_path):
                raise se.SkinEngineError(f"自定义头像文件不存在：{head_png_path}")
            with open(head_png_path, "rb") as f:
                head_bytes = f.read()
        return self._run_exclusive(
            lambda: {
                "result": self.engine.install_custom_bundle(
                    self.game_root,
                    target_pid,
                    bundle_path,
                    custom_head_png=head_bytes,
                    source_label=source_label,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_install_custom_head(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target_pid = payload.get("target_pid")
        head_png_path = str(payload.get("head_png_path", "")).strip()
        if not head_png_path or not os.path.isfile(head_png_path):
            raise se.SkinEngineError(f"请选择有效的图片文件：{head_png_path}")
        with open(head_png_path, "rb") as f:
            head_bytes = f.read()
        return self._run_exclusive(
            lambda: {
                "result": self.engine.install_custom_head(
                    self.game_root,
                    target_pid,
                    head_bytes,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_restore_one(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = payload.get("target_pid")
        return self._run_exclusive(
            lambda: {
                "result": self.engine.restore(self.game_root, only_pid=pid, log=self.log),
                "state": self.get_state(),
            }
        )

    def api_restore_all(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        def _do():
            r_brs = None
            if brs.load_battle_result_state(self.engine.data_root).get("active"):
                r_brs = brs.restore_battle_result_layout(self.game_root, self.engine.data_root, log=self.log)
            r_av = None
            if ads.load_avatar_state(self.engine.data_root).get("entries"):
                r_av = ads.restore_avatar_entry(self.game_root, self.engine.data_root, entry_id=None, log=self.log)
            r_pa = None
            if pas.load_profile_art_state(self.engine.data_root).get("entries"):
                r_pa = pas.restore_all_profile_art(self.game_root, self.engine.data_root, log=self.log)
            r_mm = None
            if mms.load_mintmark_state(self.engine.data_root).get("entries"):
                r_mm = mms.restore_mintmark_entry(self.game_root, self.engine.data_root, entry_id=None, log=self.log)
            r_media = None
            if mus.load_media_ui_state(self.engine.data_root).get("entries"):
                r_media = mus.restore_media_ui_entry(
                    self.game_root, self.engine.data_root, entry_id=None, preserve_battle_audio=False, log=self.log
                )
            r_sfx = None
            sfx_st = sfx.load_skill_fx_state(self.engine.data_root)
            if (sfx_st.get("entries") or []) or sfx_st.get("battle_video_audio"):
                r_sfx = sfx.restore_skill_fx_entry(self.game_root, self.engine.data_root, entry_id=None, log=self.log)
            r_extra = self.modes.restore_all(self.game_root, log=self.log)
            r_pet = self.engine.restore(self.game_root, log=self.log)
            return {
                "result": {
                    "pet": r_pet,
                    "extra": r_extra,
                    "skill_fx": r_sfx,
                    "mintmark": r_mm,
                    "media_ui": r_media,
                    "profile_art": r_pa,
                    "avatar_dressup": r_av,
                    "battle_result": r_brs,
                },
                "state": self.get_state(),
            }

        return self._run_exclusive(_do)

    def api_add_preset(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.engine.add_preset(
            str(payload.get("name", "")),
            str(payload.get("target", "")),
            str(payload.get("skin", "")),
            str(payload.get("note", "")),
        )
        self.log(f"已保存预设「{payload.get('name')}」")
        return self.get_state()

    def api_delete_preset(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.engine.delete_preset(str(payload.get("name", "")))
        return self.get_state()

    def api_apply_preset(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self.api_swap(
            {
                "target_pid": payload.get("target"),
                "skin_pid": payload.get("skin"),
                "sync_head": True,
            }
        )

    def api_set_auto_reapply(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        enabled = bool(payload.get("enabled", True))
        self._config["auto_reapply_on_startup"] = enabled
        self._save_config()
        self.log(f"[设置] 启动自动检测并重载未生效换肤：{'已开启' if enabled else '已关闭'}")
        return {"auto_reapply_on_startup": enabled, "state": self.get_state()}

    def api_reload_pet(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target_pid = str(payload.get("target_pid", "")).strip()
        return self._run_exclusive(
            lambda: {
                "result": self.engine.reload_active_pet(self.game_root, target_pid, log=self.log),
                "state": self.get_state(),
            }
        )

    def api_extra_reload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        entry_id = str(payload.get("entry_id", "")).strip() or None
        domain = str(payload.get("domain", "")).strip() or None
        force = bool(payload.get("force", True))
        return self._run_exclusive(
            lambda: {
                "result": self.modes.reload_entries(
                    self.game_root,
                    entry_id=entry_id,
                    domain=domain,
                    force=force,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def _sync_all_impl(self, *, only_inactive: bool = True, include_plan: bool = True, is_startup: bool = False) -> Dict[str, Any]:
        if not ge.is_valid_game_root(self.game_root):
            return {"reloaded_pets": 0, "reloaded_extra": 0, "inactive_found": 0, "skipped_running": False, "errors": []}

        pet_live = self.engine.inspect_active_live_status(self.game_root)
        extra_live = self.modes.inspect_live_status(self.game_root)
        sfx_live = sfx.inspect_skill_fx_live_status(self.game_root, self.engine.data_root)
        mus_live = mus.inspect_media_ui_live_status(self.game_root, self.engine.data_root)
        mms_live = mms.inspect_mintmark_live_status(self.game_root, self.engine.data_root)
        pas_live = pas.inspect_profile_art_live_status(self.game_root, self.engine.data_root)
        brs_live = brs.inspect_battle_result_live_status(self.game_root, self.engine.data_root)
        inactive_pets = [pid for pid, st in pet_live.items() if not st.get("live", True)]
        inactive_extra = [eid for eid, st in extra_live.items() if not st.get("live", True)]
        inactive_sfx = int(sfx_live.get("inactive_count", 0))
        inactive_mus = int(mus_live.get("inactive_count", 0))
        inactive_mms = int(mms_live.get("inactive_count", 0))
        inactive_pas = int(pas_live.get("inactive_count", 0))
        inactive_brs = 1 if (brs_live.get("active") and not brs_live.get("live", True)) else 0

        # Also check if swap_plan contains entries not yet in active_swaps (e.g. after clean update)
        active_pids = set(pet_live.keys())
        plan_missing = []
        if include_plan:
            for item in self.engine.load_swap_plan():
                tpid = str(item.get("target_pid", ""))
                if tpid and tpid not in active_pids:
                    plan_missing.append(item)

        if is_startup and not ge.detect_running_game_process():
            try:
                sfx.rotate_appear_voice_pools(self.game_root, self.engine.data_root, log=self.log)
            except Exception:
                pass

        total_inactive = (
            len(inactive_pets)
            + len(inactive_extra)
            + len(plan_missing)
            + inactive_sfx
            + inactive_mus
            + inactive_mms
            + inactive_pas
            + inactive_brs
        )
        if only_inactive and total_inactive == 0:
            total_ok = (
                len(pet_live)
                + len(extra_live)
                + int(sfx_live.get("active_count", 0))
                + int(mus_live.get("active_count", 0))
                + int(mms_live.get("active_count", 0))
                + int(pas_live.get("active_count", 0))
                + (1 if brs_live.get("active") else 0)
            )
            if is_startup and total_ok > 0:
                self.log(f"[自检] 全部 {total_ok} 项换肤、大招语音、界面与结算排版均已正常生效")
            return {
                "reloaded_pets": 0,
                "reloaded_extra": 0,
                "reloaded_skill_fx": 0,
                "reloaded_media_ui": 0,
                "reloaded_mintmarks": 0,
                "reloaded_profile_art": 0,
                "reloaded_battle_result": 0,
                "inactive_found": 0,
                "skipped_running": False,
                "errors": [],
            }

        running = ge.detect_running_game_process()
        if running:
            self.log(f"[自检] 检测到 {total_inactive} 项换肤未生效，但游戏 {running} 正在运行，请关闭游戏后点击「一键重载」")
            return {
                "reloaded_pets": 0,
                "reloaded_extra": 0,
                "inactive_found": total_inactive,
                "skipped_running": True,
                "running_process": running,
                "errors": [],
            }

        reloaded_pets = 0
        reloaded_extra = 0
        errors: List[str] = []

        # 1) Reload active pet swaps (inactive only, or all if force); prioritize builtin/recolor before normal swap
        records = self.engine.load_active_swaps()
        def _reload_prio(pid_s: str) -> int:
            recs = [r for r in records if str(r.get("target_pid")) == pid_s]
            if any((r.get("extra") or {}).get("builtin_skin_id") or r.get("kind") in ("builtin_skin", "recolor", "custom_head") for r in recs):
                return 0
            if any(r.get("kind") == "special_call" for r in recs):
                return 1
            return 2

        pids_to_reload = sorted(inactive_pets if only_inactive else list(pet_live.keys()), key=_reload_prio)
        for pid in pids_to_reload:
            try:
                self.engine.reload_active_pet(self.game_root, pid, log=self.log)
                reloaded_pets += 1
            except Exception as e:
                errors.append(f"精灵 #{pid}: {e}")
                self.log(f"[自检重载跳过] 精灵 #{pid}：{e}")

        # 2) Reapply weekly plan items not already reloaded above
        if include_plan and (plan_missing or not only_inactive):
            handled_pids = set(pids_to_reload)
            for item in self.engine.load_swap_plan():
                tpid = str(item.get("target_pid", ""))
                if not tpid or tpid in handled_pids:
                    continue
                if only_inactive and tpid in active_pids and pet_live.get(tpid, {}).get("live", False):
                    continue
                try:
                    ek = item.get("kind")
                    if ek == "swap":
                        self.engine.swap_batch(
                            self.game_root,
                            [(tpid, str(item["skin_pid"]), item.get("head_target"))],
                            record_plan=False,
                            log=self.log,
                        )
                        reloaded_pets += 1
                    elif ek == "builtin_skin":
                        bskins.apply_builtin_skin(
                            self.engine,
                            self.game_root,
                            str(item["skin_id"]),
                            sync_head=bool(item.get("sync_head", True)),
                            log=self.log,
                        )
                        reloaded_pets += 1
                    elif ek == "custom_bundle" and os.path.isfile(item.get("bundle_path", "")):
                        self.engine.install_custom_bundle(
                            self.game_root,
                            tpid,
                            item["bundle_path"],
                            source_label=item.get("source_label", ""),
                            log=self.log,
                        )
                        reloaded_pets += 1
                    handled_pids.add(tpid)
                except Exception as e:
                    errors.append(f"方案 #{tpid}: {e}")
                    self.log(f"[方案重载跳过] #{tpid}：{e}")

        # 3) Reload Somua & AutoCard active entries
        if (not only_inactive and len(extra_live) > 0) or len(inactive_extra) > 0:
            try:
                eres = self.modes.reload_entries(
                    self.game_root,
                    force=True,
                    only_inactive=only_inactive,
                    log=self.log,
                )
                reloaded_extra = int(eres.get("reloaded", 0))
            except Exception as e:
                errors.append(f"苏摩/群星牌: {e}")
                self.log(f"[自检重载失败] 苏摩/群星牌：{e}")

        # 4) Reload SkillFX (battle video audio, signboard voices, SkillTimeline voices, skill actions)
        reloaded_sfx = 0
        if (not only_inactive and (int(sfx_live.get("active_count", 0)) + inactive_sfx) > 0) or inactive_sfx > 0:
            try:
                sres = sfx.reload_inactive_skill_fx(
                    self.game_root,
                    self.engine.data_root,
                    force=not only_inactive,
                    log=self.log,
                )
                reloaded_sfx = int(sres.get("reloaded", 0))
                for fe in sres.get("failed") or []:
                    errors.append(f"大招语音: {fe}")
            except Exception as e:
                errors.append(f"大招语音: {e}")
                self.log(f"[自检重载失败] 技能大招与语音：{e}")

        # 5) Reload Media/UI/Lobby/BGM (runs after SkillFX so game_ui_battle sprites stack cleanly on top of video audio)
        reloaded_mus = 0
        if (not only_inactive and (int(mus_live.get("active_count", 0)) + inactive_mus) > 0) or inactive_mus > 0:
            try:
                mres = mus.reload_inactive_media_ui(
                    self.game_root,
                    self.engine.data_root,
                    force=not only_inactive,
                    log=self.log,
                )
                reloaded_mus = int(mres.get("reloaded", 0))
                for fe in mres.get("failed") or []:
                    errors.append(f"界面/BGM: {fe}")
            except Exception as e:
                errors.append(f"界面/BGM: {e}")
                self.log(f"[自检重载失败] 首页/大厅/对战界面：{e}")

        # 6) Reload Mintmarks (rarity + custom icons/frames)
        reloaded_mms = 0
        if (not only_inactive and (int(mms_live.get("active_count", 0)) + inactive_mms) > 0) or inactive_mms > 0:
            try:
                mmres = mms.reload_inactive_mintmarks(
                    self.game_root,
                    self.engine.data_root,
                    force=not only_inactive,
                    log=self.log,
                )
                reloaded_mms = int(mmres.get("reloaded", 0))
                for fe in mmres.get("failed") or []:
                    errors.append(f"刻印: {fe}")
            except Exception as e:
                errors.append(f"刻印: {e}")
                self.log(f"[自检重载失败] 刻印工坊：{e}")

        # 7) Reload Profile & Pet Art (namecards / avatars / pet half & body)
        reloaded_pas = 0
        if (not only_inactive and (int(pas_live.get("active_count", 0)) + inactive_pas) > 0) or inactive_pas > 0:
            try:
                pres = pas.reload_inactive_profile_art(
                    self.game_root,
                    self.engine.data_root,
                    force=not only_inactive,
                    log=self.log,
                )
                reloaded_pas = int(pres.get("reloaded", 0))
                for fe in pres.get("failed") or []:
                    errors.append(f"名片/立绘: {fe}")
            except Exception as e:
                errors.append(f"名片/立绘: {e}")
                self.log(f"[自检重载失败] 名片与立绘：{e}")

        # 8) Reload Battle Result Custom Layout & Transparent Overlay PNG
        reloaded_brs = 0
        if (not only_inactive and brs_live.get("active")) or inactive_brs > 0:
            try:
                bres = brs.reload_battle_result_if_inactive(
                    self.game_root,
                    self.engine.data_root,
                    force=not only_inactive,
                    log=self.log,
                )
                reloaded_brs = int(bres.get("reloaded", 0))
                for fe in bres.get("failed") or []:
                    errors.append(fe)
            except Exception as e:
                errors.append(f"战斗结算版式: {e}")
                self.log(f"[自检重载失败] 战斗结算版式：{e}")

        reloaded_ui_all = reloaded_mus + reloaded_mms + reloaded_pas + reloaded_brs
        if reloaded_pets or reloaded_extra or reloaded_sfx or reloaded_ui_all:
            self.log(
                f"[自动重载完成] 已重新生效 {reloaded_pets} 项精灵换肤 + {reloaded_extra} 项苏摩/群星牌 + {reloaded_sfx} 项大招/语音 + {reloaded_ui_all} 项界面/刻印/结算"
            )
        return {
            "reloaded_pets": reloaded_pets,
            "reloaded_extra": reloaded_extra,
            "reloaded_skill_fx": reloaded_sfx,
            "reloaded_media_ui": reloaded_mus,
            "reloaded_mintmarks": reloaded_mms,
            "reloaded_profile_art": reloaded_pas,
            "reloaded_battle_result": reloaded_brs,
            "inactive_found": total_inactive,
            "skipped_running": False,
            "errors": errors,
        }

    def api_sync_all_inactive(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        only_inactive = bool(payload.get("only_inactive", True))
        include_plan = bool(payload.get("include_plan", True))
        is_startup = bool(payload.get("is_startup", False))
        return self._run_exclusive(
            lambda: {
                "result": self._sync_all_impl(
                    only_inactive=only_inactive,
                    include_plan=include_plan,
                    is_startup=is_startup,
                ),
                "state": self.get_state(),
            }
        )

    def api_reapply_plan(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return self._run_exclusive(
            lambda: {
                "result": self._sync_all_impl(only_inactive=False, include_plan=True, is_startup=False),
                "state": self.get_state(),
            }
        )

    def api_remove_plan_item(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.engine.remove_plan_index(int(payload.get("index", -1)))
        return self.get_state()

    def api_clear_plan(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        self.engine.clear_swap_plan()
        self.log("已清空周更重施方案队列")
        return self.get_state()

    def api_builtin_skins(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return {"items": bskins.list_builtin_skins(self.game_root)}

    def api_apply_builtin_skin(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        skin_id = str(payload.get("skin_id", "")).strip()
        sync_head = bool(payload.get("sync_head", True))
        return self._run_exclusive(
            lambda: {
                "result": bskins.apply_builtin_skin(
                    self.engine,
                    self.game_root,
                    skin_id,
                    sync_head=sync_head,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_official_check(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        self.log("开始并发只读校验 5 个 YooAsset 资源包...")
        results = self.engine.check_official_packages(self.game_root)
        for r in results:
            self.log(
                f"  [体检] {r['package']}: {r['status']} (版本 {r.get('version') or '-'}, 差异 {r.get('diff_count', 0)}, {r.get('elapsed_ms', 0)}ms)"
            )
        return {"packages": results}

    # ------------------------------------------------------------------
    # Somua (苏摩) & AutoCard (群星牌) APIs
    # ------------------------------------------------------------------
    def get_mode_preview_png(self, kind: str, item_id: str, prefer_live: bool = False) -> Optional[bytes]:
        safe_k = "".join(ch for ch in str(kind) if ch.isalnum() or ch == "_")
        safe_i = "".join(ch for ch in str(item_id) if ch.isalnum() or ch in ("_", "-"))
        if not safe_k or not safe_i:
            return None
        os.makedirs(self._mode_preview_cache_dir, exist_ok=True)
        cpath = os.path.join(self._mode_preview_cache_dir, f"{safe_k}__{safe_i}.png")
        if not prefer_live and os.path.isfile(cpath):
            with open(cpath, "rb") as f:
                return f.read()
        png = mc.extract_mode_preview_png(self.game_root, safe_k, safe_i)
        if png and not prefer_live:
            try:
                ge.atomic_write_bytes(cpath, png)
            except OSError:
                pass
        return png

    def api_sumo_catalog(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        if not ge.is_valid_game_root(self.game_root):
            return {"items": [], "stats": {}}
        return mc.get_sumo_catalog(self.game_root)

    def api_sumo_swap(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target_key = str(payload.get("target_key", "")).strip()
        source_key = str(payload.get("source_key", "")).strip()
        sync_portrait = bool(payload.get("sync_portrait", True))
        return self._run_exclusive(
            lambda: {
                "result": self.modes.swap_sumo(
                    self.game_root,
                    target_key,
                    source_key,
                    sync_portrait=sync_portrait,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_sumo_custom_portrait(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target_pid = str(payload.get("target_portrait_id", "")).strip()
        display_name = str(payload.get("display_name", "")).strip()
        img_path = str(payload.get("image_path", "")).strip()
        if not img_path or not os.path.isfile(img_path):
            raise me.ModesEngineError(f"请选择有效的图片文件：{img_path}")
        with open(img_path, "rb") as f:
            png_b = f.read()
        return self._run_exclusive(
            lambda: {
                "result": self.modes.inject_sumo_portrait(
                    self.game_root,
                    target_pid,
                    png_b,
                    display_name=display_name,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_sumo_export_spine(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        sumo_key = str(payload.get("sumo_key", "")).strip()
        return self._run_exclusive(
            lambda: self.modes.export_sumo_spine_texture(self.game_root, sumo_key, log=self.log)
        )

    def api_sumo_custom_spine(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        sumo_key = str(payload.get("sumo_key", "")).strip()
        display_name = str(payload.get("display_name", "")).strip()
        img_path = str(payload.get("image_path", "")).strip()
        pma = bool(payload.get("premultiply_alpha", True))
        if not img_path or not os.path.isfile(img_path):
            raise me.ModesEngineError(f"请选择有效的贴图文件：{img_path}")
        with open(img_path, "rb") as f:
            png_b = f.read()
        return self._run_exclusive(
            lambda: {
                "result": self.modes.inject_sumo_spine_texture(
                    self.game_root,
                    sumo_key,
                    png_b,
                    display_name=display_name,
                    premultiply_alpha=pma,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_sumo_master_export_tex(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        somua_id = str(payload.get("somua_id", "")).strip()
        unpremultiply = bool(payload.get("unpremultiply", True))
        return ss.export_master_somua_textures(
            self.game_root,
            self.engine.data_root,
            somua_id,
            unpremultiply=unpremultiply,
            log=self.log,
        )

    def api_sumo_master_custom_tex(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        somua_id = str(payload.get("somua_id", "")).strip()
        display_name = str(payload.get("display_name", "")).strip()
        pma = bool(payload.get("premultiply_alpha", True))
        tex_paths = payload.get("tex_paths")
        tex_png_map: Dict[str, bytes] = {}
        if isinstance(tex_paths, dict) and tex_paths:
            for tname, fp in tex_paths.items():
                p = str(fp or "").strip()
                if not p:
                    continue
                if not os.path.isfile(p):
                    raise me.ModesEngineError(f"请选择有效的贴图文件：{p}")
                with open(p, "rb") as f:
                    tex_png_map[str(tname)] = f.read()
        else:
            tname = str(payload.get("tex_name", "")).strip()
            img_path = str(payload.get("image_path", "")).strip()
            if not tname or not img_path or not os.path.isfile(img_path):
                raise me.ModesEngineError(f"请选择有效的贴图文件：{img_path}")
            with open(img_path, "rb") as f:
                tex_png_map[tname] = f.read()
        if not tex_png_map:
            raise me.ModesEngineError("请至少为 1 张图集页选择本地 PNG 文件")
        return self._run_exclusive(
            lambda: {
                "result": self.modes.inject_sumo_master_textures(
                    self.game_root,
                    somua_id,
                    tex_png_map,
                    display_name=display_name,
                    premultiply_alpha=pma,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_sumo_master_split_parts(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        somua_id = str(payload.get("somua_id", "")).strip()
        meta = ss.split_master_somua_parts(
            self.game_root,
            self.engine.data_root,
            somua_id,
            log=self.log,
        )
        return {"meta": meta}

    def api_sumo_master_refresh_parts(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        somua_id = str(payload.get("somua_id", "")).strip()
        return {"meta": ss.load_master_somua_parts_status(self.engine.data_root, somua_id)}

    def api_sumo_master_replace_part(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        somua_id = str(payload.get("somua_id", "")).strip()
        filename = os.path.basename(str(payload.get("filename", "")).strip())
        src_path = str(payload.get("image_path", "")).strip()
        meta = ss.load_master_somua_parts_status(self.engine.data_root, somua_id)
        if not meta:
            raise ss.SumoStudioError(f"尚未拆解苏摩 #{somua_id} 的部件，请先点击「一键按 .atlas 拆解部件」")
        if not src_path:
            chosen = self._tk_dialog(
                "file",
                filetypes=[("图片文件", "*.png;*.webp;*.jpg;*.jpeg"), ("所有文件", "*.*")],
                title=f"选择替换图片 -> {filename}",
                initial_dir=meta.get("parts_dir") or meta.get("out_dir") or "",
            )
            if not chosen:
                return {"cancelled": True}
            src_path = chosen
        updated = ss.replace_master_somua_part(self.engine.data_root, somua_id, filename, src_path)
        self.log(f"[苏摩部件] #{somua_id}/{filename} <- {os.path.basename(src_path)}")
        return {"cancelled": False, "meta": updated}

    def api_sumo_master_preview_parts(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        somua_id = str(payload.get("somua_id", "")).strip()
        rebuilt_map, changed_names = ss.rebuild_master_somua_atlas_from_parts(
            self.engine.data_root,
            somua_id,
            log=self.log,
        )
        return {"pages": [f"{tn}.png" for tn in rebuilt_map.keys()], "changed_parts": changed_names}

    def api_sumo_master_apply_parts(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        somua_id = str(payload.get("somua_id", "")).strip()
        display_name = str(payload.get("display_name", "")).strip()
        pma = bool(payload.get("premultiply_alpha", True))

        def _do():
            rebuilt_map, changed_names = ss.rebuild_master_somua_atlas_from_parts(
                self.engine.data_root,
                somua_id,
                log=self.log,
            )
            res = self.modes.inject_sumo_master_textures(
                self.game_root,
                somua_id,
                rebuilt_map,
                display_name=display_name,
                premultiply_alpha=pma,
                log=self.log,
            )
            res["changed_parts"] = changed_names
            return {"result": res, "state": self.get_state()}

        return self._run_exclusive(_do)

    def api_autocard_catalog(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        if not ge.is_valid_game_root(self.game_root):
            return {"scenes": [], "players": [], "skins": [], "cards": [], "roles": []}
        return mc.get_autocard_catalog(self.game_root)

    def api_autocard_scene_swap(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target_res = str(payload.get("target_res", "")).strip()
        source_res = str(payload.get("source_res", "")).strip()
        sync_preview = bool(payload.get("sync_preview", True))
        return self._run_exclusive(
            lambda: {
                "result": self.modes.swap_autocard_scene(
                    self.game_root,
                    target_res,
                    source_res,
                    sync_preview=sync_preview,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_autocard_player_swap(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target_id = str(payload.get("target_id", "")).strip()
        source_id = str(payload.get("source_id", "")).strip()
        sync_ui = bool(payload.get("sync_ui", True))
        sync_actions = bool(payload.get("sync_actions", True))
        return self._run_exclusive(
            lambda: {
                "result": self.modes.swap_autocard_player(
                    self.game_root,
                    target_id,
                    source_id,
                    sync_ui=sync_ui,
                    sync_actions=sync_actions,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_autocard_card_swap(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target_res = str(payload.get("target_card_res", "")).strip()
        source_res = str(payload.get("source_card_res", "")).strip()
        return self._run_exclusive(
            lambda: {
                "result": self.modes.swap_autocard_card(
                    self.game_root,
                    target_res,
                    source_res,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_autocard_card_custom(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target_res = str(payload.get("target_card_res", "")).strip()
        display_name = str(payload.get("display_name", "")).strip()
        img_path = str(payload.get("image_path", "")).strip()
        if not img_path or not os.path.isfile(img_path):
            raise me.ModesEngineError(f"请选择有效的卡面图片：{img_path}")
        with open(img_path, "rb") as f:
            png_b = f.read()
        return self._run_exclusive(
            lambda: {
                "result": self.modes.inject_autocard_card(
                    self.game_root,
                    target_res,
                    png_b,
                    display_name=display_name,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_autocard_role_swap(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target_id = str(payload.get("target_role_id", "")).strip()
        source_id = str(payload.get("source_role_id", "")).strip()
        sync_ui = bool(payload.get("sync_ui", True))
        return self._run_exclusive(
            lambda: {
                "result": self.modes.swap_autocard_role(
                    self.game_root,
                    target_id,
                    source_id,
                    sync_ui=sync_ui,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_autocard_role_custom(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target_id = str(payload.get("target_role_id", "")).strip()
        slot = str(payload.get("slot", "card")).strip()
        display_name = str(payload.get("display_name", "")).strip()
        img_path = str(payload.get("image_path", "")).strip()
        if not img_path or not os.path.isfile(img_path):
            raise me.ModesEngineError(f"请选择有效的图片文件：{img_path}")
        with open(img_path, "rb") as f:
            png_b = f.read()
        return self._run_exclusive(
            lambda: {
                "result": self.modes.inject_autocard_role_image(
                    self.game_root,
                    target_id,
                    png_b,
                    slot=slot,
                    display_name=display_name,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_extra_restore_one(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        entry_id = str(payload.get("entry_id", "")).strip()
        return self._run_exclusive(
            lambda: {
                "result": self.modes.restore_entry(self.game_root, entry_id, log=self.log),
                "state": self.get_state(),
            }
        )

    def api_extra_restore_all(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        domain = str(payload.get("domain", "")).strip() or None
        return self._run_exclusive(
            lambda: {
                "result": self.modes.restore_all(self.game_root, domain=domain, log=self.log),
                "state": self.get_state(),
            }
        )

    # ------------------------------------------------------------------
    # Somua Studio: Spine 4.0 Master/Tuanzi preview, GIF export, DIY & Dialogues
    # ------------------------------------------------------------------
    def api_sumo_master_meta(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        if not ge.is_valid_game_root(self.game_root):
            return {"somuas": [], "parts": [], "actions": [], "expressions": []}
        return ss.get_master_somua_meta(self.game_root)

    def api_sumo_tuanzi_asset(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        sumo_key = str(payload.get("sumo_key", "")).strip()
        return ss.get_tuanzi_spine_assets(self.game_root, sumo_key)

    def api_sumo_export_gif(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        frames = payload.get("frames") or []
        fps = int(payload.get("fps", 20) or 20)
        prefix = str(payload.get("filename_prefix", "sumo")).strip() or "sumo"
        target_size = int(payload.get("target_size", payload.get("max_size", 480)) or 480)
        auto_crop = bool(payload.get("auto_crop", True))
        bubble_text = str(payload.get("bubble_text", "") or "").strip()
        bubble_style = str(payload.get("bubble_style", "cute") or "cute").strip()
        res = ss.export_sumo_gif(
            self.engine.data_root,
            frames,
            fps=fps,
            filename_prefix=prefix,
            target_size=target_size,
            auto_crop=auto_crop,
            bubble_text=bubble_text,
            bubble_style=bubble_style,
        )
        self.log(f"[苏摩GIF] 已导出透明表情包：{res['filename']}（{res['width']}×{res['height']} / {res['frames']} 帧 / {res['fps']} FPS / {res['size_bytes']//1024} KB）")
        return res

    def api_sumo_export_png(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        frame = str(payload.get("frame", "")).strip()
        prefix = str(payload.get("filename_prefix", "sumo")).strip() or "sumo"
        target_size = int(payload.get("target_size", 600) or 600)
        auto_crop = bool(payload.get("auto_crop", True))
        bubble_text = str(payload.get("bubble_text", "") or "").strip()
        bubble_style = str(payload.get("bubble_style", "cute") or "cute").strip()
        res = ss.export_sumo_png(
            self.engine.data_root,
            frame,
            filename_prefix=prefix,
            target_size=target_size,
            auto_crop=auto_crop,
            bubble_text=bubble_text,
            bubble_style=bubble_style,
        )
        self.log(f"[苏摩快照] 已导出透明 PNG：{res['filename']}（{res['width']}×{res['height']}）")
        return res

    def api_sumo_diy_presets_list(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return {"presets": ss.list_diy_presets(self.engine.data_root)}

    def api_sumo_diy_preset_save(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        res = ss.save_diy_preset(
            self.engine.data_root,
            name=str(payload.get("name", "")),
            parts=payload.get("parts") or {},
            preset_id=str(payload.get("id", "")),
            thumb_b64=str(payload.get("thumb", "")),
            note=str(payload.get("note", "")),
        )
        self.log(f"[苏摩DIY] 已保存方案：{res['preset']['name']}")
        return res

    def api_sumo_diy_preset_delete(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(payload.get("id", "")).strip()
        res = ss.delete_diy_preset(self.engine.data_root, pid)
        self.log(f"[苏摩DIY] 已删除预设方案：{pid}")
        return res

    def api_sumo_diy_preset_import(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        raw_json = str(payload.get("json_text", "")).strip()
        res = ss.import_diy_presets_json(self.engine.data_root, raw_json)
        self.log(f"[苏摩DIY] 已导入 {res['imported']} 个方案")
        return res

    def api_sumo_diy_apply(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target_id = str(payload.get("target_somua_id", "")).strip()
        parts = payload.get("parts") or {}
        display_name = str(payload.get("display_name", "")).strip()
        sync_portrait = bool(payload.get("sync_portrait", True))
        portrait_b64 = str(payload.get("portrait_b64", "")).strip()
        portrait_bytes = ss._decode_data_url_png(portrait_b64) if portrait_b64 else None
        return self._run_exclusive(
            lambda: {
                "result": self.modes.apply_sumo_diy(
                    self.game_root,
                    target_id,
                    parts,
                    display_name=display_name,
                    portrait_png_bytes=portrait_bytes,
                    sync_portrait=sync_portrait,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_sumo_dialogues_get(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        if not ge.is_valid_game_root(self.game_root):
            return {"actions": [], "stories": [], "dango_choices": [], "cond_types": [], "anim_options": []}
        return ss.get_sumo_dialogues(self.game_root)

    def api_sumo_dialogues_save(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        actions = payload.get("actions")
        stories = payload.get("stories")
        return self._run_exclusive(
            lambda: {
                "result": self.modes.save_sumo_dialogues(
                    self.game_root,
                    actions=actions if isinstance(actions, list) else None,
                    stories=stories if isinstance(stories, list) else None,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    # ------------------------------------------------------------------
    # LittleHero Full-Spec Studio (小小精灵工坊) APIs
    # ------------------------------------------------------------------
    def api_lh_dossier(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        if not ge.is_valid_game_root(self.game_root):
            return {"players": [], "videos": [], "roles": [], "cv_sources": [], "shell_presets": [], "sfx_diduo": []}
        return lhs.get_littlehero_dossier(self.game_root, self.engine.data_root)

    def api_lh_spine_asset(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        kind = str(payload.get("kind", "player")).strip()
        key = str(payload.get("key", "")).strip()
        use_override = bool(payload.get("use_parts_override", False))
        return lhs.get_character_spine_assets(
            self.game_root,
            kind,
            key,
            data_root=self.engine.data_root,
            use_parts_override=use_override,
        )

    def api_lh_split_parts(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        res_key = str(payload.get("res_key", "")).strip()
        meta = lhs.split_littlehero_spine_parts(
            self.game_root,
            self.engine.data_root,
            res_key,
            log=self.log,
        )
        return {"meta": meta}

    def api_lh_refresh_parts(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        res_key = str(payload.get("res_key", "")).strip()
        return {"meta": lhs.load_littlehero_parts_status(self.engine.data_root, res_key)}

    def api_lh_replace_part(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        res_key = str(payload.get("res_key", "")).strip()
        filename = os.path.basename(str(payload.get("filename", "")).strip())
        src_path = str(payload.get("image_path", "")).strip()
        meta = lhs.load_littlehero_parts_status(self.engine.data_root, res_key)
        if not meta:
            raise lhs.LittleHeroStudioError(f"尚未拆解小小精灵 {res_key} 的部件，请先点击「一键拆解部件」")
        if not src_path:
            chosen = self._tk_dialog(
                "file",
                filetypes=[("图片文件", "*.png;*.webp;*.jpg;*.jpeg"), ("所有文件", "*.*")],
                title=f"选择替换图片 -> {filename}",
                initial_dir=meta.get("parts_dir") or meta.get("out_dir") or "",
            )
            if not chosen:
                return {"cancelled": True}
            src_path = chosen
        updated = lhs.replace_littlehero_part(self.engine.data_root, res_key, filename, src_path)
        self.log(f"[小小精灵部件] {res_key}/{filename} <- {os.path.basename(src_path)}")
        return {"cancelled": False, "meta": updated}

    def api_lh_apply_parts(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        res_key = str(payload.get("res_key", "")).strip()
        display_name = str(payload.get("display_name", "")).strip()
        pma = bool(payload.get("premultiply_alpha", True))

        def _do():
            rebuilt_map, changed_names = lhs.rebuild_littlehero_atlas_from_parts(
                self.engine.data_root, res_key, log=self.log
            )
            res = self.modes.inject_littlehero_spine_texture(
                self.game_root,
                res_key,
                rebuilt_map,
                display_name=display_name,
                premultiply_alpha=pma,
                log=self.log,
            )
            res["changed_parts"] = changed_names
            return {"result": res, "state": self.get_state()}

        return self._run_exclusive(_do)

    def api_lh_export_spine(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        res_key = str(payload.get("res_key", "")).strip()
        return lhs.export_littlehero_spine_texture(
            self.game_root, self.engine.data_root, res_key, log=self.log
        )

    def api_lh_custom_spine(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        res_key = str(payload.get("res_key", "")).strip()
        image_path = str(payload.get("image_path", "")).strip()
        tex_name = str(payload.get("tex_name", "")).strip()
        display_name = str(payload.get("display_name", "")).strip()
        pma = bool(payload.get("premultiply_alpha", True))
        if not image_path or not os.path.isfile(image_path):
            raise lhs.LittleHeroStudioError(f"请选择有效的 Spine 贴图文件：{image_path}")
        if not tex_name:
            asset = lhs.get_character_spine_assets(self.game_root, "player", res_key, data_root=self.engine.data_root)
            pages = asset.get("pages") or []
            if not pages:
                raise lhs.LittleHeroStudioError(f"未找到小小精灵 {res_key} 的图集页信息")
            tex_name = os.path.splitext(pages[0])[0]
        with open(image_path, "rb") as f:
            raw_bytes = f.read()
        return self._run_exclusive(
            lambda: {
                "result": self.modes.inject_littlehero_spine_texture(
                    self.game_root,
                    res_key,
                    {tex_name: raw_bytes},
                    display_name=display_name,
                    premultiply_alpha=pma,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_lh_ui_custom(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        player_id = str(payload.get("player_id", "")).strip()
        slot = str(payload.get("slot", "")).strip()
        image_path = str(payload.get("image_path", "")).strip()
        display_name = str(payload.get("display_name", "")).strip()
        if not image_path or not os.path.isfile(image_path):
            raise lhs.LittleHeroStudioError(f"请选择有效的图片文件：{image_path}")
        with open(image_path, "rb") as f:
            img_bytes = f.read()
        return self._run_exclusive(
            lambda: {
                "result": self.modes.inject_littlehero_ui_texture(
                    self.game_root,
                    player_id,
                    slot,
                    img_bytes,
                    display_name=display_name,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_lh_ui_export(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        player_id = str(payload.get("player_id", "")).strip()
        return lhs.export_littlehero_ui_textures(
            self.game_root, self.engine.data_root, player_id, log=self.log
        )

    def api_lh_audio_export(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        bundle_name = str(payload.get("bundle_name", "")).strip()
        clip_name = str(payload.get("clip_name", "")).strip()
        return lhs.export_audio_clip_wav(
            self.game_root, self.engine.data_root, bundle_name, clip_name, log=self.log
        )

    def api_lh_audio_custom(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        bundle_name = str(payload.get("bundle_name", "")).strip()
        clip_name = str(payload.get("clip_name", "")).strip()
        wav_path = str(payload.get("wav_path", "")).strip()
        display_name = str(payload.get("display_name", "")).strip()
        if not wav_path or not os.path.isfile(wav_path):
            raise lhs.LittleHeroStudioError(f"请选择有效的 WAV 音频文件：{wav_path}")
        with open(wav_path, "rb") as f:
            wav_bytes = f.read()
        return self._run_exclusive(
            lambda: {
                "result": self.modes.inject_autocard_cv_audio(
                    self.game_root,
                    bundle_name,
                    clip_name,
                    wav_bytes,
                    display_name=display_name,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_lh_cv_subtitles_save(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        rows = payload.get("rows")
        if not isinstance(rows, list):
            raise lhs.LittleHeroStudioError("无效的字幕列表数据")
        return self._run_exclusive(
            lambda: {
                "result": self.modes.save_autocard_cv_subtitles(
                    self.game_root, rows, log=self.log
                ),
                "state": self.get_state(),
            }
        )

    def api_lh_video_export(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        clip_name = str(payload.get("clip_name", "")).strip()
        return lhs.export_autocard_video_mp4(
            self.game_root, self.engine.data_root, clip_name, log=self.log
        )

    def api_lh_video_custom(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        clip_name = str(payload.get("clip_name", "")).strip()
        mp4_path = str(payload.get("mp4_path", "")).strip()
        display_name = str(payload.get("display_name", "")).strip()
        if not mp4_path or not os.path.isfile(mp4_path):
            raise lhs.LittleHeroStudioError(f"请选择有效的 MP4 视频文件：{mp4_path}")
        with open(mp4_path, "rb") as f:
            mp4_bytes = f.read()
        return self._run_exclusive(
            lambda: {
                "result": self.modes.inject_autocard_video(
                    self.game_root,
                    clip_name,
                    mp4_bytes,
                    display_name=display_name,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_lh_diy_presets_list(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return {"items": lhs.list_lh_presets(self.engine.data_root)}

    def api_lh_diy_preset_save(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        name = str(payload.get("name", "")).strip()
        recipe = payload.get("recipe") or {}
        note = str(payload.get("note", "")).strip()
        thumb_b64 = str(payload.get("thumb", "")).strip()
        preset_id = str(payload.get("id", "")).strip()
        res = lhs.save_lh_preset(
            self.engine.data_root,
            name=name,
            recipe=recipe,
            preset_id=preset_id,
            note=note,
            thumb_b64=thumb_b64,
        )
        self.log(f"[小小精灵DIY] 已保存预设：{res['preset']['name']}")
        return {"preset": res["preset"], "items": res["presets"]}

    def api_lh_diy_preset_delete(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        preset_id = str(payload.get("id", "")).strip()
        res = lhs.delete_lh_preset(self.engine.data_root, preset_id)
        self.log(f"[小小精灵DIY] 已删除预设：{preset_id}")
        return {"deleted": preset_id, "items": res["presets"]}

    def api_lh_diy_preset_import(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        raw_text = str(payload.get("json_text", "")).strip()
        res = lhs.import_lh_presets_json(self.engine.data_root, raw_text)
        self.log(f"[小小精灵DIY] 已导入 {res['imported']} 个预设方案")
        return {"imported": res["imported"], "items": res["presets"]}

    def api_lh_diy_apply(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target_id = str(payload.get("target_id", "")).strip()
        recipe = dict(payload.get("recipe") or {})
        display_name = str(payload.get("display_name", "")).strip()
        custom_video_path = str(payload.get("custom_video_path", "")).strip()
        custom_video_bytes = None
        if str(recipe.get("video_mode") or "") == "custom" and custom_video_path:
            if not os.path.isfile(custom_video_path):
                raise lhs.LittleHeroStudioError(f"自定义视频文件不存在：{custom_video_path}")
            with open(custom_video_path, "rb") as f:
                custom_video_bytes = f.read()
        return self._run_exclusive(
            lambda: {
                "result": self.modes.apply_littlehero_diy(
                    self.game_root,
                    target_id,
                    recipe,
                    custom_video_bytes=custom_video_bytes,
                    display_name=display_name,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_lh_export_gif(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        frames_b64 = payload.get("frames") or []
        fps = int(payload.get("fps", 20) or 20)
        prefix = str(payload.get("prefix", "littlehero") or "littlehero")
        target_size = int(payload.get("target_size", 480) or 480)
        auto_crop = bool(payload.get("auto_crop", True))
        bubble_text = str(payload.get("bubble_text", "") or "")
        bubble_style = str(payload.get("bubble_style", "cute") or "cute")
        res = ss.export_sumo_gif(
            self.engine.data_root,
            frames_b64,
            fps=fps,
            filename_prefix=prefix,
            target_size=target_size,
            auto_crop=auto_crop,
            bubble_text=bubble_text,
            bubble_style=bubble_style,
            out_subdir="lh_gifs",
        )
        self.log(
            f"[小小精灵GIF] 已导出 {res['filename']} ({res['width']}×{res['height']}, {res['frames']} 帧, {res['size_bytes']//1024} KB)"
        )
        return res

    def api_lh_export_png(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        frame_b64 = str(payload.get("frame", "") or "")
        prefix = str(payload.get("prefix", "littlehero") or "littlehero")
        target_size = int(payload.get("target_size", 600) or 600)
        auto_crop = bool(payload.get("auto_crop", True))
        bubble_text = str(payload.get("bubble_text", "") or "")
        bubble_style = str(payload.get("bubble_style", "cute") or "cute")
        res = ss.export_sumo_png(
            self.engine.data_root,
            frame_b64,
            filename_prefix=prefix,
            target_size=target_size,
            auto_crop=auto_crop,
            bubble_text=bubble_text,
            bubble_style=bubble_style,
            out_subdir="lh_gifs",
        )
        self.log(f"[小小精灵PNG] 已导出 {res['filename']} ({res['width']}×{res['height']})")
        return res

    # ------------------------------------------------------------------
    # Flash .swf -> UnityFS .bundle compiler APIs
    # ------------------------------------------------------------------
    def _swf_job_snapshot(self) -> Optional[Dict[str, Any]]:
        with self._swf_job_lock:
            if not self._swf_job:
                return None
            snap = dict(self._swf_job)
            if snap.get("status") == "running" and snap.get("started_at"):
                snap["elapsed_sec"] = round(max(0.0, datetime.now().timestamp() - float(snap["started_at"])), 1)
            return snap

    def api_swf_env(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        cfg_ffdec = str(self._config.get("ffdec_cli", "") or "")
        ffdec = swfc.find_ffdec_cli(cfg_ffdec, data_root=self.engine.data_root) or ""
        tpl_ok = False
        tpl_err = ""
        if ge.is_valid_game_root(self.game_root):
            try:
                swfc.find_template_ppets_bundle(self.game_root)
                tpl_ok = True
            except Exception as e:
                tpl_err = str(e)
        else:
            tpl_err = "请先选择有效的 NewSeer 游戏目录"
        out_dir = swfc.swf_custom_dir(self.engine.data_root)
        os.makedirs(out_dir, exist_ok=True)
        return {
            "ffdec_path": ffdec,
            "ffdec_ok": bool(ffdec and os.path.isfile(ffdec)),
            "ffdec_configured": cfg_ffdec,
            "template_ok": tpl_ok,
            "template_error": tpl_err,
            "out_dir": out_dir,
            "job": self._swf_job_snapshot(),
            "bundles": swfc.list_compiled_swf_bundles(self.engine.data_root),
        }

    def api_swf_set_ffdec(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        raw = str(payload.get("path", "") or "").strip()
        ok, norm = swfc.validate_ffdec_cli(raw)
        if not ok:
            raise swfc.SwfCompilerError(f"未找到有效的 ffdec-cli.exe：{raw}")
        self._config["ffdec_cli"] = norm
        self._save_config()
        self.log(f"[SWF工具] 已配置 FFDec CLI：{norm}")
        return self.api_swf_env({})

    def api_swf_inspect(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        swf_path = str(payload.get("swf_path", "") or "").strip()
        parse_scripts = bool(payload.get("parse_scripts", False))
        ffdec = swfc.find_ffdec_cli(
            str(self._config.get("ffdec_cli", "") or ""),
            data_root=self.engine.data_root,
        )
        return swfc.inspect_swf(swf_path, ffdec_cli=ffdec, parse_scripts=parse_scripts, log=self.log)

    def api_swf_fetch_official(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        raw_pid = str(payload.get("pid", "") or "").strip()
        is_skin = bool(payload.get("is_skin", False))
        force = bool(payload.get("force", False))
        preset = str(payload.get("preset", "") or "").strip().lower()

        dl = swfc.download_official_swf(
            raw_pid,
            self.engine.data_root,
            is_skin=is_skin,
            force=force,
            log=self.log,
        )
        ffdec = swfc.find_ffdec_cli(
            str(self._config.get("ffdec_cli", "") or ""),
            data_root=self.engine.data_root,
        )
        info = swfc.inspect_swf(
            dl["swf_path"],
            ffdec_cli=ffdec,
            parse_scripts=True,
            log=self.log,
        )

        pet_name = ""
        can_align_official = False
        is_shell = False
        if ge.is_valid_game_root(self.game_root):
            try:
                item = self.engine.get_catalog_item(self.game_root, dl["pid"])
                if item:
                    pet_name = str(item.get("name") or "")
                    can_align_official = bool(
                        item.get("has_model") and item.get("has_anim") and item.get("model_kind") == "ppets"
                    )
                    is_shell = bool(item.get("is_empty_shell"))
            except Exception:
                pass
            if not can_align_official:
                try:
                    _, _, _, _, pet_m = ym.load_package_manifest(self.game_root, swfc.PET_PKG)
                    _, pet_cdir = ym.package_dirs(self.game_root, swfc.PET_PKG)
                    ob = pet_m.bundle_by_name.get(f"ppets_{dl['pid']}")
                    if ob and int(ob.fsize) > se.EMPTY_SHELL_MAX_BYTES:
                        _, dp, _ = ym.bundle_cache_paths(pet_cdir, ob.fhash)
                        if os.path.isfile(dp):
                            can_align_official = True
                except Exception:
                    pass

        safe_pet = swfc._safe_filename_stem(pet_name) if pet_name else ""
        if preset == "revive" or (is_shell and preset != "remaster"):
            rec_name = f"{safe_pet}_{dl['pid']}_F端复活" if safe_pet else f"pet_{dl['pid']}_F端复活"
        else:
            rec_name = f"{safe_pet}_{dl['pid']}_8K重制" if safe_pet else f"pet_{dl['pid']}_8K重制"

        return {
            **info,
            "official_pid": dl["pid"],
            "official_url": dl["url"],
            "from_cache": bool(dl["cached"]),
            "pet_name": pet_name,
            "recommended_output_name": rec_name,
            "can_align_official": can_align_official,
            "preset": preset,
        }

    def api_swf_list(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        out_dir = swfc.swf_custom_dir(self.engine.data_root)
        os.makedirs(out_dir, exist_ok=True)
        return {
            "out_dir": out_dir,
            "items": swfc.list_compiled_swf_bundles(self.engine.data_root),
        }

    def api_swf_delete(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        bn = str(payload.get("bundle_name", "") or "").strip()
        res = swfc.delete_compiled_swf_bundle(self.engine.data_root, bn)
        self.log(f"[SWF成品库] 已删除 {bn}")
        return {**res, "items": swfc.list_compiled_swf_bundles(self.engine.data_root)}

    def api_swf_preview_data(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        bn = os.path.basename(str(payload.get("bundle_name", "") or "").strip())
        if not bn:
            raise swfc.SwfCompilerError("请指定要预览的 bundle 文件名")
        fp = os.path.join(swfc.swf_custom_dir(self.engine.data_root), bn)
        return anim_p.extract_bundle_animation_data(fp, game_root=self.game_root)

    def api_swf_apply_bundle(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target_pid = str(payload.get("target_pid", "") or "").strip()
        bn = os.path.basename(str(payload.get("bundle_name", "") or "").strip())
        use_head = bool(payload.get("use_head", True))
        if not bn:
            raise swfc.SwfCompilerError("请指定要安装的成品 .bundle")
        out_dir = swfc.swf_custom_dir(self.engine.data_root)
        fp = os.path.join(out_dir, bn)
        if not os.path.isfile(fp):
            raise swfc.SwfCompilerError(f"成品文件不存在：{bn}")

        stem = os.path.splitext(bn)[0]
        source_label = str(payload.get("source_label", "") or "").strip() or f"SWF转换：{stem}"

        head_bytes: Optional[bytes] = self._decode_b64_png(payload.get("custom_head_b64"))
        if use_head and head_bytes is None:
            for item in swfc.list_compiled_swf_bundles(self.engine.data_root):
                if item["bundle_filename"] == bn and item.get("head_filename"):
                    hfp = os.path.join(out_dir, os.path.basename(str(item["head_filename"])))
                    if os.path.isfile(hfp):
                        with open(hfp, "rb") as f:
                            head_bytes = f.read()
                    break

        apply_embedded_skill_voice = bool(payload.get("apply_embedded_skill_voice", False))
        skill_voice_skill_id = payload.get("skill_voice_skill_id")
        skill_voice_action = str(payload.get("skill_voice_action", "") or "").strip()
        skill_voice_speed_guard = float(payload.get("skill_voice_speed_guard", 2.0) or 2.0)

        return self._run_exclusive(
            lambda: {
                "result": self.engine.install_custom_bundle(
                    self.game_root,
                    target_pid,
                    fp,
                    custom_head_png=head_bytes,
                    source_label=source_label,
                    apply_embedded_skill_voice=apply_embedded_skill_voice,
                    skill_voice_skill_id=int(skill_voice_skill_id) if skill_voice_skill_id else None,
                    skill_voice_action=skill_voice_action,
                    skill_voice_speed_guard=skill_voice_speed_guard,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_swf_compile_start(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        swf_path = str(payload.get("swf_path", "") or "").strip()
        if not swf_path or not os.path.isfile(swf_path):
            raise swfc.SwfCompilerError(f"请选择有效的 .swf 文件：{swf_path}")
        if not ge.is_valid_game_root(self.game_root):
            raise swfc.SwfCompilerError("请先在顶栏选择有效的 NewSeer 游戏目录")

        ffdec = swfc.find_ffdec_cli(
            str(self._config.get("ffdec_cli", "") or ""),
            data_root=self.engine.data_root,
        )
        if not ffdec:
            raise swfc.SwfCompilerError("未检测到 JPEXS FFDec (ffdec-cli.exe)，请先点击上方按钮指定路径")

        with self._swf_job_lock:
            if self._swf_job and self._swf_job.get("status") == "running":
                raise swfc.SwfCompilerError("当前已有 SWF 转换任务在运行，请等待完成或先取消")
            job_id = secrets.token_hex(6)
            self._swf_cancel_event.clear()
            self._swf_job = {
                "id": job_id,
                "status": "running",
                "stage": "inspect",
                "message": "正在启动 SWF 转换任务...",
                "percent": 1,
                "seq": "",
                "seq_label": "",
                "seq_done": 0,
                "seq_total": 0,
                "overall_done": 0,
                "overall_total": 0,
                "started_at": datetime.now().timestamp(),
                "elapsed_sec": 0.0,
                "result": None,
                "error": "",
            }

        cfg_kwargs = {
            "swf_path": swf_path,
            "game_root": self.game_root,
            "data_root": self.engine.data_root,
            "ffdec_cli": ffdec,
            "output_name": str(payload.get("output_name", "") or "").strip(),
            "compile_mode": str(payload.get("compile_mode", "vector_parts") or "vector_parts").strip(),
            "zoom": float(payload.get("zoom", 1.5) or 1.5),
            "tex_format": str(payload.get("tex_format", "dxt5") or "dxt5"),
            "fps_override": float(payload.get("fps_override", 0.0) or 0.0),
            "scale_adjust": float(payload.get("scale_adjust", 1.0) or 1.0),
            "offset_x": float(payload.get("offset_x", 0.0) or 0.0),
            "offset_y": float(payload.get("offset_y", 0.0) or 0.0),
            "export_head": bool(payload.get("export_head", True)),
            "export_sounds": bool(payload.get("export_sounds", False)),
            "hit_overrides": payload.get("hit_overrides") or None,
            "selected_seqs": payload.get("selected_seqs") or None,
            "widescreen_curtain": bool(payload.get("widescreen_curtain", True)),
            "align_official_pid": str(payload.get("align_official_pid", "") or "").strip(),
            "source_pid": str(payload.get("source_pid", "") or "").strip(),
            "source_community_id": str(payload.get("source_community_id", "") or "").strip(),
            "cancel_event": self._swf_cancel_event,
            "log": self.log,
        }

        def _on_progress(prog: Dict[str, Any]) -> None:
            with self._swf_job_lock:
                if not self._swf_job or self._swf_job.get("id") != job_id:
                    return
                for k in (
                    "stage",
                    "message",
                    "percent",
                    "seq",
                    "seq_label",
                    "seq_done",
                    "seq_total",
                    "overall_done",
                    "overall_total",
                ):
                    if k in prog:
                        self._swf_job[k] = prog[k]

        def _worker() -> None:
            try:
                res = swfc.compile_swf_to_bundle(**cfg_kwargs, progress_cb=_on_progress)
                with self._swf_job_lock:
                    if self._swf_job and self._swf_job.get("id") == job_id:
                        self._swf_job["status"] = "done"
                        self._swf_job["stage"] = "done"
                        self._swf_job["percent"] = 100
                        self._swf_job["message"] = f"转换完成：{res['bundle_filename']}"
                        self._swf_job["elapsed_sec"] = res.get("elapsed_sec", 0.0)
                        self._swf_job["result"] = res
            except Exception as e:
                cancelled = self._swf_cancel_event.is_set()
                err_msg = str(e)
                self.log(f"[SWF转换{'已取消' if cancelled else '失败'}] {err_msg}")
                with self._swf_job_lock:
                    if self._swf_job and self._swf_job.get("id") == job_id:
                        self._swf_job["status"] = "cancelled" if cancelled else "error"
                        self._swf_job["stage"] = self._swf_job["status"]
                        self._swf_job["error"] = err_msg
                        self._swf_job["message"] = err_msg
                        self._swf_job["elapsed_sec"] = round(
                            max(0.0, datetime.now().timestamp() - float(self._swf_job["started_at"])), 1
                        )

        t = threading.Thread(target=_worker, daemon=True)
        t.start()
        return {"job": self._swf_job_snapshot()}

    def api_swf_compile_status(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return {"job": self._swf_job_snapshot()}

    def api_swf_compile_cancel(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        self._swf_cancel_event.set()
        return {"cancelling": True, "job": self._swf_job_snapshot()}

    def api_community_swf_list(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        refresh_remote = bool(payload.get("refresh_remote", False))
        return cswf.load_community_catalog(
            self.engine.data_root,
            refresh_remote=refresh_remote,
            log=self.log,
        )

    def _cswf_dl_snapshot(self) -> Dict[str, Any]:
        with self._cswf_dl_lock:
            return dict(self._cswf_dl_job)

    def _start_cswf_dl_thread(self, ids: List[str], send_to_workshop: bool) -> Dict[str, Any]:
        self._cswf_dl_pause.clear()
        self._cswf_dl_cancel.clear()
        self._cswf_dl_queue = list(ids)
        self._cswf_dl_send_to_workshop = send_to_workshop
        with self._cswf_dl_lock:
            self._cswf_dl_job = {
                "status": "running",
                "item_id": ids[0],
                "title": ids[0],
                "source_id": "gh_proxy",
                "downloaded_bytes": 0,
                "total_bytes": 0,
                "speed_bps": 0,
                "paused": False,
                "status_text": "准备连接国内加速节点...",
                "queue_index": 1,
                "queue_total": len(ids),
                "send_to_workshop": send_to_workshop,
                "result": None,
                "error": "",
            }

        def _worker():
            last_res: Optional[Dict[str, Any]] = None
            try:
                for idx, sid in enumerate(ids):
                    def _on_prog(p: Dict[str, Any], q_idx: int = idx + 1) -> None:
                        if self._cswf_dl_cancel.is_set():
                            return
                        with self._cswf_dl_lock:
                            self._cswf_dl_job.update(
                                {
                                    "status": "running",
                                    "item_id": p["item_id"],
                                    "title": p["title"],
                                    "source_id": p["source_id"],
                                    "downloaded_bytes": p["downloaded_bytes"],
                                    "total_bytes": p["total_bytes"],
                                    "speed_bps": p["speed_bps"],
                                    "paused": False,
                                    "status_text": p["status_text"],
                                    "queue_index": q_idx,
                                    "queue_total": len(ids),
                                }
                            )

                    dl = cswf.download_community_swf_streaming(
                        sid,
                        self.engine.data_root,
                        pause_event=self._cswf_dl_pause,
                        cancel_event=self._cswf_dl_cancel,
                        progress_cb=_on_prog,
                        log=self.log,
                    )
                    last_res = dl

                inspect_info = None
                if send_to_workshop and last_res:
                    ffdec = swfc.find_ffdec_cli(
                        str(self._config.get("ffdec_cli", "") or ""),
                        data_root=self.engine.data_root,
                    )
                    inspect_info = swfc.inspect_swf(
                        last_res["swf_path"],
                        ffdec_cli=ffdec,
                        parse_scripts=True,
                        log=self.log,
                    )
                with self._cswf_dl_lock:
                    self._cswf_dl_job.update(
                        {
                            "status": "done",
                            "paused": False,
                            "speed_bps": 0,
                            "status_text": "下载完成并校验通过",
                            "result": {
                                "item": last_res["item"] if last_res else None,
                                "swf_path": last_res["swf_path"] if last_res else "",
                                "from_cache": bool(last_res["from_cache"]) if last_res else False,
                                "source": last_res["source"] if last_res else "",
                                "inspect": inspect_info,
                            },
                        }
                    )
            except cswf.DownloadPausedError as pe:
                with self._cswf_dl_lock:
                    self._cswf_dl_job.update(
                        {
                            "status": "paused",
                            "paused": True,
                            "downloaded_bytes": pe.downloaded_bytes,
                            "speed_bps": 0,
                            "status_text": "已暂停（已保留断点，随时点继续）",
                        }
                    )
            except cswf.DownloadCancelledError:
                with self._cswf_dl_lock:
                    self._cswf_dl_job = {"status": "cancelled"}
            except Exception as e:
                with self._cswf_dl_lock:
                    self._cswf_dl_job.update(
                        {
                            "status": "paused",
                            "paused": True,
                            "speed_bps": 0,
                            "error": str(e),
                            "status_text": f"下载中断：{e}（点继续重试）",
                        }
                    )

        threading.Thread(target=_worker, daemon=True, name="cswf-downloader").start()
        return {"job": self._cswf_dl_snapshot()}

    def api_community_swf_download_start(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        raw_ids = payload.get("ids")
        if isinstance(raw_ids, list):
            ids = [str(x).strip() for x in raw_ids if str(x).strip()]
        else:
            sid = str(payload.get("id", "") or "").strip()
            ids = [sid] if sid else []
        if not ids:
            raise cswf.CommunitySwfError("请指定要下载的 SWF ID")
        send_to_workshop = bool(payload.get("send_to_workshop", True))
        return self._start_cswf_dl_thread(ids, send_to_workshop)

    def api_community_swf_download_status(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return {"job": self._cswf_dl_snapshot()}

    def api_community_swf_download_control(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        action = str(payload.get("action", "") or "").strip().lower()
        if action == "pause":
            self._cswf_dl_pause.set()
            with self._cswf_dl_lock:
                if self._cswf_dl_job.get("status") == "running":
                    self._cswf_dl_job["paused"] = True
                    self._cswf_dl_job["status"] = "paused"
                    self._cswf_dl_job["speed_bps"] = 0
                    self._cswf_dl_job["status_text"] = "正在暂停并保留断点..."
            return {"job": self._cswf_dl_snapshot()}
        if action == "cancel":
            self._cswf_dl_cancel.set()
            self._cswf_dl_pause.clear()
            for sid in list(self._cswf_dl_queue):
                cswf.clear_community_swf_part(sid, self.engine.data_root)
            self._cswf_dl_queue = []
            with self._cswf_dl_lock:
                self._cswf_dl_job = {"status": "idle"}
            return {"job": self._cswf_dl_snapshot()}
        if action == "resume":
            ids = list(self._cswf_dl_queue)
            if not ids:
                with self._cswf_dl_lock:
                    self._cswf_dl_job = {"status": "idle"}
                return {"job": self._cswf_dl_snapshot()}
            return self._start_cswf_dl_thread(ids, self._cswf_dl_send_to_workshop)
        raise cswf.CommunitySwfError(f"未知下载控制指令：{action}")

    def api_community_swf_download(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        item_id = str(payload.get("id", "") or "").strip()
        force = bool(payload.get("force", False))
        dl = cswf.download_community_swf(
            item_id,
            self.engine.data_root,
            force=force,
            log=self.log,
        )
        ffdec = swfc.find_ffdec_cli(
            str(self._config.get("ffdec_cli", "") or ""),
            data_root=self.engine.data_root,
        )
        info = swfc.inspect_swf(
            dl["swf_path"],
            ffdec_cli=ffdec,
            parse_scripts=True,
            log=self.log,
        )
        return {
            "item": dl["item"],
            "swf_path": dl["swf_path"],
            "from_cache": bool(dl["from_cache"]),
            "source": dl["source"],
            "source_url": dl["url"],
            "inspect": info,
        }

    def api_community_swf_delete_cache(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        item_id = str(payload.get("id", "") or "").strip()
        res = cswf.delete_community_swf_cache(item_id, self.engine.data_root)
        self.log(f"[玩家自制SWF] 已清理本地缓存：{res.get('filename')}")
        return {
            **res,
            "catalog": cswf.load_community_catalog(self.engine.data_root, refresh_remote=False),
        }

    # ------------------------------------------------------------------
    # Skill Exclusive Actions, Voiced Video Ultimates & Native Pet Voices
    # ------------------------------------------------------------------
    def api_skill_fx_state(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        st = sfx.load_skill_fx_state(self.engine.data_root)
        vid_audio = (
            sfx.get_battle_video_audio_status(self.game_root)
            if ge.is_valid_game_root(self.game_root)
            else {"enabled": False, "modes": [], "cached": False}
        )
        # Also expose compiled SWF bundles that have extracted voices for quick one-click selection
        swf_voices = []
        for item in swfc.list_compiled_swf_bundles(self.engine.data_root):
            ev = item.get("embedded_voices") or {}
            if ev:
                aud_dir = os.path.join(swfc.swf_custom_dir(self.engine.data_root), str(item.get("audio_dir") or ""))
                swf_voices.append(
                    {
                        "name": item.get("name"),
                        "bundle_filename": item.get("bundle_filename"),
                        "audio_dir": aud_dir,
                        "voices": ev,
                    }
                )
        live_status = (
            sfx.inspect_skill_fx_live_status(self.game_root, self.engine.data_root)
            if ge.is_valid_game_root(self.game_root)
            else {"active_count": 0, "inactive_count": 0, "items": {}}
        )
        name_map: Dict[str, str] = {}
        moves_map: Dict[int, Dict[str, Any]] = {}
        raw_entries = st.get("entries") or []
        if ge.is_valid_game_root(self.game_root) and raw_entries:
            try:
                name_map = {x["id"]: x["name"] for x in self.engine.get_monster_catalog(self.game_root)}
            except Exception:
                pass
            try:
                moves_map = sfx._load_skills_db(self.game_root).get("moves") or {}
            except Exception:
                pass
        enriched_entries = self._enrich_skill_fx_entries(
            raw_entries, live_status.get("items") or {}, name_map, moves_map
        )
        return {
            "battle_video_audio": vid_audio,
            "entries": enriched_entries,
            "swf_voices": swf_voices,
            "live_status": live_status,
            "ffmpeg_available": bool(spv.find_ffmpeg_exe()),
        }

    def api_skill_fx_pet_skills(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(payload.get("pet_id", "") or "").strip()
        if not ge.is_valid_game_root(self.game_root):
            raise sfx.SkillFxError("请先在顶栏选择有效的 NewSeer 游戏目录")
        return sfx.list_pet_skills(self.game_root, pid)

    def api_skill_fx_toggle_video_audio(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        enabled = bool(payload.get("enabled", True))
        return self._run_exclusive(
            lambda: {
                "result": sfx.set_battle_video_audio_enabled(
                    self.game_root, self.engine.data_root, enabled, log=self.log
                ),
                "skill_fx": self.api_skill_fx_state({}),
                "state": self.get_state(),
            }
        )

    def api_skill_fx_bind_action(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(payload.get("pet_id", "") or "").strip()
        sid = int(payload.get("skill_id", 0) or 0)
        src_seq = str(payload.get("source_seq", "") or "").strip()
        extra_seqs = payload.get("extra_seqs") or []
        return self._run_exclusive(
            lambda: {
                "result": sfx.bind_pet_skill_action(
                    self.game_root,
                    self.engine.data_root,
                    pid,
                    sid,
                    src_seq,
                    extra_seqs=extra_seqs if isinstance(extra_seqs, list) else None,
                    log=self.log,
                ),
                "skill_fx": self.api_skill_fx_state({}),
                "state": self.get_state(),
            }
        )

    def api_skill_fx_install_video(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(payload.get("pet_id", "") or "").strip()
        sid = int(payload.get("skill_id", 0) or 0)
        mp4_path = str(payload.get("mp4_path", "") or "").strip()
        src_seq = str(payload.get("source_seq", "__hit_tail__:auto") or "__hit_tail__:auto").strip()
        trig_frame = int(payload.get("trigger_frame", 0) or 0)
        enable_audio = bool(payload.get("enable_audio", True))
        return self._run_exclusive(
            lambda: {
                "result": sfx.install_pet_skill_video(
                    self.game_root,
                    self.engine.data_root,
                    pid,
                    sid,
                    mp4_path,
                    source_seq=src_seq,
                    trigger_frame=trig_frame,
                    enable_audio=enable_audio,
                    log=self.log,
                ),
                "skill_fx": self.api_skill_fx_state({}),
                "state": self.get_state(),
            }
        )

    def api_skill_fx_install_voice(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(payload.get("pet_id", "") or "").strip()
        appear_path = str(payload.get("appear_audio_path", "") or "").strip() or None
        sid_raw = payload.get("skill_id")
        sid = int(sid_raw) if sid_raw and str(sid_raw).isdigit() else None
        skill_path = str(payload.get("skill_audio_path", "") or "").strip() or None
        skill_action = str(payload.get("skill_action", "") or "").strip()
        speed_guard = float(payload.get("speed_guard", 2.0) or 2.0)
        volume = float(payload.get("volume", 1.0) or 1.0)
        return self._run_exclusive(
            lambda: {
                "result": sfx.install_pet_voice_pack(
                    self.game_root,
                    self.engine.data_root,
                    pid,
                    appear_audio_path=appear_path,
                    skill_id=sid,
                    skill_audio_path=skill_path,
                    skill_action=skill_action,
                    speed_guard=speed_guard,
                    volume=volume,
                    log=self.log,
                ),
                "skill_fx": self.api_skill_fx_state({}),
                "state": self.get_state(),
            }
        )

    def api_skill_fx_install_multi_voice(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(payload.get("pet_id", "") or "").strip()
        appear_path = str(payload.get("appear_audio_path", "") or "").strip() or None
        cat_map: Dict[str, str] = {}
        for k in ("attack", "sa", "cp"):
            p = str(payload.get(f"{k}_audio_path", "") or "").strip()
            if p:
                cat_map[k] = p
        fifth_path = str(payload.get("fifth_audio_path", "") or "").strip() or None
        speed_guard = float(payload.get("speed_guard", 2.0) or 2.0)
        trim_silence = bool(payload.get("trim_silence", True))
        battle_only_appear = bool(payload.get("battle_only_appear", True))
        volume = float(payload.get("volume", 1.0) or 1.0)
        return self._run_exclusive(
            lambda: {
                "result": sfx.install_pet_multi_skill_voices(
                    self.game_root,
                    self.engine.data_root,
                    pid,
                    appear_audio_path=appear_path,
                    category_audio_paths=cat_map,
                    fifth_override_audio_path=fifth_path,
                    speed_guard=speed_guard,
                    trim_silence=trim_silence,
                    battle_only_appear=battle_only_appear,
                    volume=volume,
                    log=self.log,
                ),
                "skill_fx": self.api_skill_fx_state({}),
                "state": self.get_state(),
            }
        )

    def api_skill_fx_restore(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        eid = str(payload.get("entry_id", "") or "").strip() or None
        return self._run_exclusive(
            lambda: {
                "result": sfx.restore_skill_fx_entry(
                    self.game_root, self.engine.data_root, entry_id=eid, log=self.log
                ),
                "skill_fx": self.api_skill_fx_state({}),
                "state": self.get_state(),
            }
        )

    def api_skill_fx_pick_file(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        kind = str(payload.get("kind", "audio") or "audio").strip()
        if kind == "mp4":
            fts = [("MP4 视频文件", "*.mp4"), ("所有文件", "*.*")]
            title = "选择要绑定的高清有声 MP4 技能视频"
        elif kind == "swf":
            fts = [("Flash SWF 文件", "*.swf"), ("所有文件", "*.*")]
            title = "选择含内嵌大招视频的旧 F 端 SWF 文件"
        elif kind == "archive":
            fts = [("压缩包或 MP4", "*.rar;*.zip;*.7z;*.mp4"), ("所有文件", "*.*")]
            title = "选择赛尔计划大招动画压缩包（如 赛寄大招动画.rar）或单个 MP4"
        elif kind == "folder":
            chosen = self._tk_dialog("folder", title="选择包含赛尔计划大招 MP4 的本地文件夹")
            return {"path": chosen or ""}
        else:
            fts = [("音频文件", "*.wav;*.mp3;*.m4a;*.aac;*.mp4"), ("所有文件", "*.*")]
            title = "选择精灵出场 / 技能 / 看板语音音频文件"
        chosen = self._tk_dialog("file", filetypes=fts, title=title)
        if chosen and kind == "audio":
            self._allowed_preview_audio.add(os.path.abspath(chosen).lower())
        elif chosen and kind == "mp4":
            self._allowed_preview_video.add(os.path.abspath(chosen).lower())
        return {"path": chosen or ""}

    def api_skill_fx_preview_profile(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(payload.get("pet_id", "") or "").strip()
        if not ge.is_valid_game_root(self.game_root):
            raise sfx.SkillFxError("请先在顶栏选择有效的 NewSeer 游戏目录")
        return sfx.get_pet_preview_profile(self.game_root, self.engine.data_root, pid)

    def api_skill_fx_reload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        force = bool(payload.get("force", False))
        return self._run_exclusive(
            lambda: {
                "result": sfx.reload_inactive_skill_fx(
                    self.game_root, self.engine.data_root, force=force, log=self.log
                ),
                "skill_fx": self.api_skill_fx_state({}),
                "state": self.get_state(),
            }
        )

    def api_skill_fx_signboard_list(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        if not ge.is_valid_game_root(self.game_root):
            return {"entries": [], "official_voices": [], "total": 0}
        return sfx.list_signboard_voices(self.game_root, self.engine.data_root)

    def api_skill_fx_signboard_save(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        monid = int(payload.get("monid", 0) or 0)
        content = str(payload.get("content", "") or "").strip()
        audio_path = str(payload.get("audio_path", "") or "").strip() or None
        existing_voice_id = str(payload.get("existing_voice_id", "") or "").strip()
        rec_id_raw = payload.get("rec_id")
        rec_id = int(rec_id_raw) if rec_id_raw and str(rec_id_raw).isdigit() else None
        x = int(payload.get("x", 250) or 250)
        y = int(payload.get("y", 175) or 175)
        trim_silence = bool(payload.get("trim_silence", True))
        return self._run_exclusive(
            lambda: {
                "result": sfx.install_signboard_voice(
                    self.game_root,
                    self.engine.data_root,
                    monid,
                    content,
                    audio_path=audio_path,
                    existing_voice_id=existing_voice_id,
                    rec_id=rec_id,
                    x=x,
                    y=y,
                    trim_silence=trim_silence,
                    log=self.log,
                ),
                "signboard": sfx.list_signboard_voices(self.game_root, self.engine.data_root),
                "skill_fx": self.api_skill_fx_state({}),
                "state": self.get_state(),
            }
        )

    def api_skill_fx_st_targets(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        if not ge.is_valid_game_root(self.game_root):
            return {"targets": []}
        return {"targets": sfx.list_skilltimeline_voice_targets(self.game_root)}

    def api_skill_fx_st_install_voice(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(payload.get("pet_id", "") or "").strip()
        mode = str(payload.get("action_mode", "") or "").strip()
        audio_path = str(payload.get("audio_path", "") or "").strip()
        delay_sec = float(payload.get("delay_sec", 0.0) or 0.0)
        trim_silence = bool(payload.get("trim_silence", True))
        volume = float(payload.get("volume", 1.0) or 1.0)
        return self._run_exclusive(
            lambda: {
                "result": sfx.install_skilltimeline_action_voice(
                    self.game_root,
                    self.engine.data_root,
                    pid,
                    mode,
                    audio_path,
                    delay_sec=delay_sec,
                    trim_silence=trim_silence,
                    volume=volume,
                    log=self.log,
                ),
                "skill_fx": self.api_skill_fx_state({}),
                "state": self.get_state(),
            }
        )

    def api_seerplan_list(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return spv.list_seerplan_videos(self.engine.data_root, game_root=self.game_root)

    def api_seerplan_download(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        item_id = str(payload.get("item_id", "") or "").strip()
        if not item_id:
            raise spv.SeerPlanVideoError("缺少大招条目 ID")
        res = spv.download_seerplan_item(self.engine.data_root, item_id, log=self.log)
        return {
            "result": res,
            "theater": spv.list_seerplan_videos(self.engine.data_root, game_root=self.game_root),
        }

    def api_seerplan_import(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        src = str(payload.get("source_path", "") or "").strip()
        if not src:
            kind = str(payload.get("pick_kind", "archive") or "archive")
            picked = self.api_skill_fx_pick_file({"kind": kind})
            src = str(picked.get("path") or "").strip()
            if not src:
                return {"cancelled": True, "theater": spv.list_seerplan_videos(self.engine.data_root, game_root=self.game_root)}
        res = spv.import_seerplan_videos_from_source(self.engine.data_root, src, log=self.log)
        return {
            "cancelled": False,
            "result": res,
            "theater": spv.list_seerplan_videos(self.engine.data_root, game_root=self.game_root),
        }

    def api_seerplan_bind(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        item_id = str(payload.get("item_id", "") or "").strip()
        mp4_path = spv.resolve_seerplan_video_path(self.engine.data_root, item_id)
        if not mp4_path:
            raise spv.SeerPlanVideoError("该赛尔计划大招 MP4 尚未导入本地，请先点击顶部「导入大招包 / 文件夹」")

        raw_pids = payload.get("pet_ids")
        if isinstance(raw_pids, list) and raw_pids:
            pet_ids = [str(x).strip() for x in raw_pids if str(x).strip().isdigit()]
        else:
            one_pid = str(payload.get("pet_id", "") or "").strip()
            pet_ids = [one_pid] if one_pid.isdigit() else []
        if not pet_ids:
            raise spv.SeerPlanVideoError("请至少选择 1 只目标精灵")

        sid_single = int(payload.get("skill_id", 0) or 0)
        src_seq = str(payload.get("source_seq", "__hit_tail__:auto") or "__hit_tail__:auto").strip()
        trig = int(payload.get("trigger_frame", 0) or 0)
        enable_audio = bool(payload.get("enable_audio", True))
        video_speed = float(payload.get("video_speed", 1.0) or 1.0)
        extra_audio_path = str(payload.get("extra_audio_path", "") or "").strip()
        audio_delay_sec = float(payload.get("audio_delay_sec", 0.0) or 0.0)
        keep_orig_audio = bool(payload.get("keep_orig_audio", True))
        appear_voice_path = str(payload.get("appear_voice_path", "") or "").strip()
        appear_voice_pool = payload.get("appear_voice_pool") or []
        rotate_appear_on_startup = bool(payload.get("rotate_appear_on_startup", False))
        bind_signboard_voices = payload.get("bind_signboard_voices") or []
        signboard_title = str(payload.get("signboard_title", "") or "").strip()

        def _do():
            eff_mp4_path = (
                spv.render_speed_adjusted_mp4(
                    mp4_path,
                    self.engine.data_root,
                    video_speed,
                    extra_audio_path=extra_audio_path,
                    audio_delay_sec=audio_delay_sec,
                    keep_orig_audio=keep_orig_audio,
                    log=self.log,
                )
                if (abs(video_speed - 1.0) >= 0.02 or (extra_audio_path and os.path.isfile(extra_audio_path)))
                else mp4_path
            )
            bound_results: List[Dict[str, Any]] = []
            for idx, pid in enumerate(pet_ids):
                sk = sfx.list_pet_skills(self.game_root, pid)
                if len(pet_ids) == 1 and sid_single > 0:
                    sid = sid_single
                elif sk.get("fifth_skill_ids"):
                    sid = int(sk["fifth_skill_ids"][0])
                elif sk.get("skills"):
                    sid = int(sk["skills"][0]["id"])
                else:
                    raise spv.SeerPlanVideoError(f"未能自动找到精灵 #{pid} 的技能 ID，请手动指定技能")
                # Pick valid source_seq for this pet (preserve smart modes __instant__ / __hit_tail__:*)
                if src_seq == "__instant__" or src_seq.startswith("__hit_tail__:"):
                    eff_seq = src_seq
                else:
                    avail_seqs = {s["name"] for s in (sk.get("sequences") or [])}
                    skill_obj = next((x for x in (sk.get("skills") or []) if int(x.get("id", 0)) == sid), None)
                    cat = int((skill_obj or {}).get("category", 0) or 0)
                    cat_pref = {1: "attack", 2: "sa", 4: "cp"}.get(cat, "sa")
                    eff_seq = src_seq if src_seq in avail_seqs else (
                        next((c for c in (cat_pref, "attack", "sa", "cp") if c in avail_seqs), src_seq)
                    )
                r = sfx.install_pet_skill_video(
                    self.game_root,
                    self.engine.data_root,
                    pid,
                    sid,
                    eff_mp4_path,
                    source_seq=eff_seq,
                    trigger_frame=trig,
                    enable_audio=enable_audio if idx == 0 else False,
                    log=self.log,
                )
                # Optional: also inject selected battle appear voice (3D battle-only gated + optional startup rotation pool)
                if appear_voice_path and os.path.isfile(appear_voice_path):
                    sfx.install_pet_multi_skill_voices(
                        self.game_root,
                        self.engine.data_root,
                        pid,
                        appear_audio_path=appear_voice_path,
                        category_audio_paths={},
                        appear_voice_pool=appear_voice_pool if isinstance(appear_voice_pool, list) else None,
                        rotate_appear_on_startup=rotate_appear_on_startup,
                        battle_only_appear=True,
                        trim_silence=True,
                        log=self.log,
                    )
                # Optional: register all 3 appear voices into Signboard.bytes so main-screen clicks play them randomly!
                if isinstance(bind_signboard_voices, list) and bind_signboard_voices:
                    pet_nm = sk.get("pet_name") or signboard_title or f"#{pid}"
                    for vi, vp in enumerate(bind_signboard_voices, 1):
                        vpath = str(vp or "").strip()
                        if vpath and os.path.isfile(vpath):
                            sfx.install_signboard_voice(
                                self.game_root,
                                self.engine.data_root,
                                int(pid),
                                f"{pet_nm} · 登场语音 {vi}",
                                audio_path=vpath,
                                trim_silence=True,
                                log=self.log,
                            )
                bound_results.append({"pet_id": pid, "pet_name": sk.get("pet_name", f"#{pid}"), "skill_id": sid, **r})
            return {
                "result": {
                    "count": len(bound_results),
                    "items": bound_results,
                    "skill_id": bound_results[0]["skill_id"] if bound_results else 0,
                },
                "skill_fx": self.api_skill_fx_state({}),
                "state": self.get_state(),
            }

        return self._run_exclusive(_do)

    def api_swf_extract_video_mp4(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        swf_path = str(payload.get("swf_path", "") or "").strip()
        if not swf_path:
            picked = self.api_skill_fx_pick_file({"kind": "swf"})
            swf_path = str(picked.get("path") or "").strip()
            if not swf_path:
                return {"cancelled": True}
        out_name = str(payload.get("output_name", "") or "").strip()
        res = spv.extract_swf_video_to_mp4(swf_path, self.engine.data_root, output_name=out_name, log=self.log)
        return {"cancelled": False, "result": res}

    def api_restore_official_head(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(payload.get("target_pid", "") or "").strip()
        if not pid:
            raise se.SkinEngineError("请输入需要恢复官方原版头像的精灵或皮肤序号")
        return self._run_exclusive(
            lambda: {
                "result": self.engine.restore_official_head_from_cdn(self.game_root, pid, log=self.log),
                "state": self.get_state(),
            }
        )

    def api_repair_all_heads(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return self._run_exclusive(
            lambda: {
                "result": self.engine.repair_all_head_bundles_from_cdn(self.game_root, log=self.log),
                "state": self.get_state(),
            }
        )

    def api_set_auto_check_update(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        self._config["auto_check_update"] = bool(payload.get("enabled", True))
        self._save_config()
        return {"state": self.get_state()}

    def api_update_check(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        silent = bool(payload.get("silent", False))
        try:
            info = app_upd.check_for_update(current_version=app_upd.APP_VERSION)
            self._last_update_info = info
            if info.get("has_update"):
                self.log(
                    f"[更新检测] 发现新版本 v{info['latest_version']}（当前 v{info['current_version']}，节点：{info.get('source_label')}），可在「官方体检 & 设置」或公告中按需下载"
                )
            elif not silent:
                self.log(f"[更新检测] 当前已是最新版本 v{info['current_version']}（节点：{info.get('source_label')}）")
            return info
        except Exception as exc:
            if not silent:
                self.log(f"[更新检测] {exc}")
            return {
                "ok": False,
                "current_version": app_upd.APP_VERSION,
                "latest_version": app_upd.APP_VERSION,
                "has_update": False,
                "error": str(exc),
                "is_frozen_exe": bool(getattr(sys, "frozen", False)),
            }

    def api_update_download_start(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        info = self._last_update_info
        if not info or not info.get("ok"):
            info = app_upd.check_for_update(current_version=app_upd.APP_VERSION)
            self._last_update_info = info
        return self.updater.start_download(info)

    def api_update_download_status(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return self.updater.get_status()

    def api_update_download_cancel(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return self.updater.cancel()

    def api_update_open_folder(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        st = self.updater.get_status()
        saved = st.get("saved_path") or ""
        if saved and os.path.isfile(saved):
            try:
                subprocess.Popen(["explorer.exe", "/select,", os.path.abspath(saved)])
                return {"opened": saved}
            except Exception:
                pass
        d = app_upd.resolve_download_dir(self.engine.data_root)
        os.startfile(d)
        return {"opened": d}

    def api_update_open_url(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        url = str(payload.get("url", "") or "").strip()
        if not url.startswith("https://"):
            raise app_upd.UpdaterError("无效的下载链接")
        import webbrowser

        webbrowser.open(url)
        return {"opened": url}

    def api_update_apply_restart(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        st = self.updater.get_status()
        saved = st.get("saved_path") or ""
        res = app_upd.apply_downloaded_exe_and_restart(saved)
        self.log("[在线更新] 已安排自动替换新版并重启，软件即将关闭...")

        def _exit_soon():
            time.sleep(0.4)
            self.shutdown_event.set()
            if self.window is not None:
                try:
                    self.window.destroy()
                except Exception:
                    pass
            time.sleep(0.6)
            os._exit(0)

        threading.Thread(target=_exit_soon, daemon=True).start()
        return res

    # ------------------------------------------------------------------
    # Mintmark Studio (Icons, Quality/Rarity Tiers & Quality Frames)
    # ------------------------------------------------------------------
    def api_mm_list(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        rar = payload.get("rarity")
        tcode = payload.get("type_code")
        return mms.list_mintmarks(
            self.game_root,
            self.engine.data_root,
            query=str(payload.get("query") or ""),
            rarity=int(rar) if (rar is not None and str(rar) != "") else None,
            type_code=int(tcode) if (tcode is not None and str(tcode) != "") else None,
            only_modified=bool(payload.get("only_modified", False)),
            limit=int(payload.get("limit") or 80),
            offset=int(payload.get("offset") or 0),
        )

    def api_mm_replace_icon(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        t_id = int(payload.get("target_mark_id") or 0)
        s_id = int(payload.get("source_mark_id") or 0)
        raw_extra = payload.get("extra_mark_ids") or []
        extra_ids = [int(x) for x in raw_extra if str(x).strip().isdigit()] if isinstance(raw_extra, list) else []
        img_path = str(payload.get("image_path") or "").strip()
        png_bytes = None
        label = str(payload.get("label") or "").strip()
        if img_path:
            if not os.path.isfile(img_path):
                raise mms.MintmarkError(f"图片文件不存在: {img_path}")
            with open(img_path, "rb") as f:
                png_bytes = f.read()
            if not label:
                label = os.path.basename(img_path)
        return self._run_exclusive(
            lambda: {
                "result": mms.replace_mintmark_icon(
                    self.game_root,
                    self.engine.data_root,
                    t_id,
                    png_bytes=png_bytes,
                    source_mark_id=s_id if s_id > 0 else None,
                    extra_mark_ids=extra_ids or None,
                    label=label,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_mm_export_icon(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        mid = int(payload.get("mark_id") or 0)
        png_b = mms.extract_mintmark_icon_png(self.game_root, mid)
        out_dir = os.path.join(self.engine.data_root, "exports", "mintmark_icons")
        os.makedirs(out_dir, exist_ok=True)
        out_p = os.path.join(out_dir, f"mintmark_{mid}.png")
        ge.atomic_write_bytes(out_p, png_b)
        try:
            subprocess.Popen(["explorer.exe", "/select,", os.path.abspath(out_p)])
        except Exception:
            pass
        self.log(f"[刻印导出] 已导出刻印 #{mid} 原图 -> {out_p}")
        return {"path": out_p}

    def api_mm_set_rarity(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        raw_ids = payload.get("mark_ids") or []
        if not isinstance(raw_ids, list):
            raw_ids = [raw_ids]
        ids = [int(x) for x in raw_ids if str(x).strip().isdigit()]
        new_r = int(payload.get("new_rarity", 5))
        return self._run_exclusive(
            lambda: {
                "result": mms.set_mintmark_rarity(
                    self.game_root, self.engine.data_root, ids, new_r, log=self.log
                ),
                "state": self.get_state(),
            }
        )

    def api_mm_replace_frame(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        sname = str(payload.get("sprite") or "").strip()
        img_path = str(payload.get("image_path") or "").strip()
        if not img_path or not os.path.isfile(img_path):
            raise mms.MintmarkError("请选择有效的品质底框图片文件")
        with open(img_path, "rb") as f:
            png_b = f.read()
        return self._run_exclusive(
            lambda: {
                "result": mms.replace_quality_frame(
                    self.game_root,
                    self.engine.data_root,
                    sname,
                    png_b,
                    label=os.path.basename(img_path),
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_mm_export_frame(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        sname = str(payload.get("sprite") or "").strip()
        png_b = mms.extract_quality_frame_png(self.game_root, sname)
        out_dir = os.path.join(self.engine.data_root, "exports", "mintmark_frames")
        os.makedirs(out_dir, exist_ok=True)
        out_p = os.path.join(out_dir, f"{sname}.png")
        ge.atomic_write_bytes(out_p, png_b)
        try:
            subprocess.Popen(["explorer.exe", "/select,", os.path.abspath(out_p)])
        except Exception:
            pass
        self.log(f"[底框导出] 已导出品质底框 {sname} -> {out_p}")
        return {"path": out_p}

    def api_mm_restore(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        eid = payload.get("entry_id")
        eid = str(eid).strip() if eid else None
        return self._run_exclusive(
            lambda: {
                "result": mms.restore_mintmark_entry(
                    self.game_root, self.engine.data_root, entry_id=eid, log=self.log
                ),
                "state": self.get_state(),
            }
        )

    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Peak Battle Replay Manager & Cross-Platform .seerskin Theme Pack
    # ------------------------------------------------------------------
    def api_replay_list(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        root = str(payload.get("record_root") or "").strip()
        res = rpm.list_replays(self.game_root, self.engine.data_root, record_root=root)
        res["watcher"] = self.replay_watcher.status()
        return res

    def api_replay_detail(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        key = str(payload.get("key") or "").strip()
        root = str(payload.get("record_root") or "").strip()
        auto_c = bool(payload.get("auto_complete", True))
        return rpm.get_replay_detail(
            self.game_root, self.engine.data_root, key, record_root=root, auto_complete=auto_c
        )

    def api_replay_complete(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        key = str(payload.get("key") or "").strip()
        root = str(payload.get("record_root") or "").strip()
        return rpm.complete_replay_from_cos(self.engine.data_root, key, record_root=root)

    def api_replay_complete_all(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        root = str(payload.get("record_root") or "").strip()
        return rpm.complete_all_incomplete_replays(self.engine.data_root, record_root=root)

    def api_replay_import_code(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        code = str(payload.get("code") or "").strip()
        root = str(payload.get("record_root") or "").strip()
        return rpm.import_replay_by_share_code(self.engine.data_root, code, record_root=root)

    def api_replay_watcher_status(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return self.replay_watcher.status()

    def api_replay_watcher_toggle(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        enabled = bool(payload.get("enabled", True))
        self._config["replay_auto_watch"] = enabled
        self._save_config()
        st = self.replay_watcher.set_enabled(enabled)
        self.log("🛡️ 已开启巅峰回放后台静默蹲守（自动留档 + 自动补全）" if enabled else "⏸️ 已暂停巅峰回放后台静默蹲守")
        return st

    def api_replay_save_note(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return rpm.save_replay_note(
            self.engine.data_root,
            str(payload.get("key") or ""),
            title=str(payload.get("title") or ""),
            note=str(payload.get("note") or ""),
            starred=bool(payload.get("starred", False)),
        )

    def api_replay_import_zip(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        zp = str(payload.get("zip_path") or "").strip()
        return rpm.import_replay_zip(zp, data_root=self.engine.data_root)

    def api_theme_pack_inspect(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pp = str(payload.get("pack_path") or "").strip()
        return tpk.inspect_theme_pack(pp)

    def api_theme_pack_apply(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pp = str(payload.get("pack_path") or "").strip()
        return self._run_exclusive(
            lambda: {
                "result": tpk.apply_theme_pack(
                    self.game_root,
                    self.engine.data_root,
                    pp,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    # Media, Startup/Login, BGM & Battle/Lobby UI Studio
    # ------------------------------------------------------------------
    def api_media_startup_overview(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return mus.get_startup_overview(self.game_root, self.engine.data_root)

    def api_media_takeoff_fast_skip(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        speed = float(payload.get("speed") or 10.0)
        return self._run_exclusive(
            lambda: {
                "result": mus.apply_login_takeoff_fast_skip(
                    self.game_root,
                    self.engine.data_root,
                    speed=speed,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_media_replace_startup_video(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        slots = payload.get("slot_ids") or ["login_v25", "login_startup", "login_def1"]
        mp4_path = str(payload.get("mp4_path") or "").strip()
        enable_audio = bool(payload.get("enable_audio", True))
        return self._run_exclusive(
            lambda: {
                "result": mus.replace_startup_video(
                    self.game_root,
                    self.engine.data_root,
                    slots,
                    mp4_path,
                    enable_audio=enable_audio,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_media_replace_startup_image(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        slot_id = str(payload.get("slot_id") or "").strip()
        img_path = str(payload.get("image_path") or "").strip()
        if not img_path or not os.path.isfile(img_path):
            raise mus.MediaUiError("请选择有效的 PNG/JPG 图片文件")
        with open(img_path, "rb") as f:
            png_b = f.read()
        return self._run_exclusive(
            lambda: {
                "result": mus.replace_startup_image(
                    self.game_root,
                    self.engine.data_root,
                    slot_id,
                    png_b,
                    label=os.path.basename(img_path),
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_media_export_startup_image(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        slot_id = str(payload.get("slot_id") or "").strip()
        png_b = mus.extract_startup_image_png(self.game_root, slot_id)
        out_dir = os.path.join(self.engine.data_root, "exports", "startup_ui")
        os.makedirs(out_dir, exist_ok=True)
        out_p = os.path.join(out_dir, f"{slot_id}.png")
        ge.atomic_write_bytes(out_p, png_b)
        try:
            subprocess.Popen(["explorer.exe", "/select,", os.path.abspath(out_p)])
        except Exception:
            pass
        self.log(f"[启动图导出] 已导出 {slot_id} 原图 -> {out_p}")
        return {"path": out_p}

    def api_media_bgm_list(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return mus.list_game_bgms(
            self.game_root,
            self.engine.data_root,
            query=str(payload.get("query") or ""),
            scene_filter=str(payload.get("scene_filter") or ""),
            only_featured=bool(payload.get("only_featured", False)),
            only_modified=bool(payload.get("only_modified", False)),
            limit=int(payload.get("limit") or 120),
        )

    def api_media_bgm_export(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        bn = str(payload.get("bundle") or "").strip()
        wav_b = mus.extract_bgm_wav(self.game_root, bn)
        out_dir = os.path.join(self.engine.data_root, "exports", "bgm")
        os.makedirs(out_dir, exist_ok=True)
        safe_nm = "".join(c if (c.isalnum() or c in "._-") else "_" for c in bn)
        out_p = os.path.join(out_dir, f"{safe_nm}.wav")
        ge.atomic_write_bytes(out_p, wav_b)
        try:
            subprocess.Popen(["explorer.exe", "/select,", os.path.abspath(out_p)])
        except Exception:
            pass
        self.log(f"[BGM导出] 已导出 {bn} 原声 -> {out_p}")
        return {"path": out_p}

    def api_media_sfx_list(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return t2.list_game_sfx(
            self.game_root,
            self.engine.data_root,
            query=str(payload.get("query") or ""),
            bundle_filter=str(payload.get("bundle") or ""),
            only_modified=bool(payload.get("only_modified", False)),
        )

    def api_media_sfx_replace(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        bn = str(payload.get("bundle") or "").strip()
        cn = str(payload.get("clip") or "").strip()
        audio_path = str(payload.get("audio_path") or "").strip()
        return self._run_exclusive(
            lambda: {
                "result": t2.replace_sfx_clip(
                    self.game_root, self.engine.data_root, bn, cn, audio_path, log=self.log
                ),
                "state": self.get_state(),
            }
        )

    def api_media_sfx_export(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        bn = str(payload.get("bundle") or "").strip()
        cn = str(payload.get("clip") or "").strip()
        wav_b = t2.extract_sfx_wav(self.game_root, bn, cn)
        out_dir = os.path.join(self.engine.data_root, "exports", "sfx")
        os.makedirs(out_dir, exist_ok=True)
        safe_nm = "".join(c if (c.isalnum() or c in "._-") else "_" for c in f"{bn}_{cn}")
        out_p = os.path.join(out_dir, f"{safe_nm}.wav")
        ge.atomic_write_bytes(out_p, wav_b)
        try:
            subprocess.Popen(["explorer.exe", "/select,", os.path.abspath(out_p)])
        except Exception:
            pass
        self.log(f"[音效导出] 已导出 {bn}/{cn} -> {out_p}")
        return {"path": out_p}

    def api_media_sbg_list(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return t2.list_standalone_bgs(
            self.game_root,
            self.engine.data_root,
            category=str(payload.get("category") or "peak_bg"),
            query=str(payload.get("query") or ""),
            only_modified=bool(payload.get("only_modified", False)),
        )

    def api_media_sbg_replace(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        bn = str(payload.get("bundle") or "").strip()
        fit_mode = str(payload.get("fit_mode") or "cover").strip()
        img_path = str(payload.get("image_path") or "").strip()
        if not img_path or not os.path.isfile(img_path):
            raise mus.MediaUiError("请选择有效的替换壁纸文件")
        with open(img_path, "rb") as f:
            png_b = f.read()
        return self._run_exclusive(
            lambda: {
                "result": t2.replace_standalone_bg(
                    self.game_root,
                    self.engine.data_root,
                    bn,
                    png_b,
                    fit_mode=fit_mode,
                    label=os.path.basename(img_path),
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_media_sbg_export(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        bn = str(payload.get("bundle") or "").strip()
        png_b = t2.extract_standalone_bg_png(
            self.game_root, bn, data_root=self.engine.data_root
        )
        out_dir = os.path.join(self.engine.data_root, "exports", "bg")
        os.makedirs(out_dir, exist_ok=True)
        safe_nm = "".join(c if (c.isalnum() or c in "._-") else "_" for c in bn)
        out_p = os.path.join(out_dir, f"{safe_nm}.png")
        ge.atomic_write_bytes(out_p, png_b)
        try:
            subprocess.Popen(["explorer.exe", "/select,", os.path.abspath(out_p)])
        except Exception:
            pass
        self.log(f"[背景导出] 已导出 {bn} 原图 -> {out_p}")
        return {"path": out_p}

    def api_ui_visual_scene(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        scene_id = str(payload.get("scene_id") or "petbag_main").strip()
        return ulc.extract_ui_scene_layout(self.game_root, self.engine.data_root, scene_id)

    def api_ui_visual_variants(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        group_id = str(payload.get("group_id") or "").strip()
        return ulc.get_variant_group_items(self.game_root, self.engine.data_root, group_id)

    def api_ui_battle_arena_3d(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return ulc.extract_battle_arena_3d_scene(self.game_root)

    def api_ui_visual_replace(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        bn = str(payload.get("bundle") or "").strip()
        item = str(payload.get("item") or "").strip()
        fit_mode = str(payload.get("fit_mode") or "stretch").strip()
        img_path = str(payload.get("image_path") or "").strip()
        if not img_path or not os.path.isfile(img_path):
            raise mus.MediaUiError("请选择有效的替换图片文件")
        with open(img_path, "rb") as f:
            png_b = f.read()
        return self._run_exclusive(
            lambda: {
                "result": ulc.replace_any_ui_sprite(
                    self.game_root,
                    self.engine.data_root,
                    bn,
                    item,
                    png_b,
                    fit_mode=fit_mode,
                    label=os.path.basename(img_path),
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_ui_visual_export(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        bn = str(payload.get("bundle") or "").strip()
        item = str(payload.get("item") or "").strip()
        png_b = ulc.extract_any_ui_sprite_png(
            self.game_root, bn, item, data_root=self.engine.data_root
        )
        out_dir = os.path.join(self.engine.data_root, "exports", f"ui_{bn}")
        os.makedirs(out_dir, exist_ok=True)
        safe_nm = "".join(c if (c.isalnum() or c in "._-") else "_" for c in item)
        out_p = os.path.join(out_dir, f"{safe_nm}.png")
        ge.atomic_write_bytes(out_p, png_b)
        try:
            subprocess.Popen(["explorer.exe", "/select,", os.path.abspath(out_p)])
        except Exception:
            pass
        self.log(f"[可视化拼图导出] 已导出 {bn}/{item} -> {out_p}")
        return {"path": out_p}

    def api_media_replace_bgm(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        bundles = payload.get("bundles") or []
        if isinstance(bundles, str):
            bundles = [bundles]
        audio_path = str(payload.get("audio_path") or "").strip()
        return self._run_exclusive(
            lambda: {
                "result": mus.replace_bgm_audio(
                    self.game_root, self.engine.data_root, bundles, audio_path, log=self.log
                ),
                "state": self.get_state(),
            }
        )

    def api_media_ui_inspect(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pack_id = str(payload.get("pack_id") or "battle").strip()
        return mus.inspect_ui_pack(
            self.game_root,
            self.engine.data_root,
            pack_id,
            query=str(payload.get("query") or ""),
            group=str(payload.get("group") or ""),
        )

    def api_media_ui_replace(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pack_id = str(payload.get("pack_id") or "battle").strip()
        item_name = str(payload.get("item") or "").strip()
        extra_items = payload.get("extra_items") or []
        if not isinstance(extra_items, list):
            extra_items = []
        fit_mode = str(payload.get("fit_mode") or "stretch").strip()
        img_path = str(payload.get("image_path") or "").strip()
        if not img_path or not os.path.isfile(img_path):
            raise mus.MediaUiError("请选择有效的替换图片文件")
        with open(img_path, "rb") as f:
            png_b = f.read()
        return self._run_exclusive(
            lambda: {
                "result": mus.replace_ui_pack_item(
                    self.game_root,
                    self.engine.data_root,
                    pack_id,
                    item_name,
                    png_b,
                    extra_items=[str(x) for x in extra_items if x],
                    fit_mode=fit_mode,
                    label=os.path.basename(img_path),
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_media_battle_effects_inspect(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pack_id = str(payload.get("pack_id") or "headframe").strip()
        pet_name_map: Dict[int, str] = {}
        try:
            for c in self.engine.get_monster_catalog(self.game_root):
                cid = str(c.get("id") or "")
                if cid.isdigit():
                    pet_name_map[int(cid)] = str(c.get("name") or "")
        except Exception:
            pass
        return mus.inspect_battle_effects_pack(
            self.game_root,
            self.engine.data_root,
            pack_id,
            pet_name_map=pet_name_map,
            query=str(payload.get("query") or ""),
            only_with_pet=bool(payload.get("only_with_pet", False)),
            only_modified=bool(payload.get("only_modified", False)),
            limit=int(payload.get("limit") or 80),
            offset=int(payload.get("offset") or 0),
        )

    def api_media_ui_export(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pack_id = str(payload.get("pack_id") or "battle").strip()
        item_name = str(payload.get("item") or "").strip()
        png_b = mus.extract_ui_pack_item_png(self.game_root, pack_id, item_name)
        out_dir = os.path.join(self.engine.data_root, "exports", f"ui_{pack_id}")
        os.makedirs(out_dir, exist_ok=True)
        safe_nm = "".join(c if (c.isalnum() or c in "._-") else "_" for c in item_name)
        out_p = os.path.join(out_dir, f"{safe_nm}.png")
        ge.atomic_write_bytes(out_p, png_b)
        try:
            subprocess.Popen(["explorer.exe", "/select,", os.path.abspath(out_p)])
        except Exception:
            pass
        self.log(f"[界面部件导出] 已导出 {pack_id}/{item_name} -> {out_p}")
        return {"path": out_p}

    def api_media_battle_scene_status(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return mus.get_battle_scene_bg_status(self.game_root, self.engine.data_root)

    def api_media_battle_scene_replace(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        mode = str(payload.get("mode") or "wallpaper_2d").strip()
        fit_mode = str(payload.get("fit_mode") or "cover").strip()
        tex_name = str(payload.get("tex_name") or "beijing_02").strip()
        img_path = str(payload.get("image_path") or "").strip()
        if not img_path or not os.path.isfile(img_path):
            raise mus.MediaUiError("请选择有效的 PNG/JPG 图片文件")
        with open(img_path, "rb") as f:
            img_b = f.read()
        return self._run_exclusive(
            lambda: {
                "result": mus.replace_battle_scene_bg(
                    self.game_root,
                    self.engine.data_root,
                    img_b,
                    mode=mode,
                    fit_mode=fit_mode,
                    tex_name=tex_name,
                    label=os.path.basename(img_path),
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_media_battle_scene_export(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        tex_name = str(payload.get("tex_name") or "beijing_02").strip()
        png_b = mus.extract_battle_scene_tex_png(self.game_root, tex_name=tex_name)
        out_dir = os.path.join(self.engine.data_root, "exports", "battle_scene_bg")
        os.makedirs(out_dir, exist_ok=True)
        out_p = os.path.join(out_dir, f"{tex_name}.png")
        ge.atomic_write_bytes(out_p, png_b)
        try:
            subprocess.Popen(["explorer.exe", "/select,", os.path.abspath(out_p)])
        except Exception:
            pass
        self.log(f"[对战背景导出] 已导出 {tex_name} 原图 -> {out_p}")
        return {"path": out_p}

    def api_media_lobby_bgs_overview(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return mus.get_lobby_bgs_overview(self.game_root, self.engine.data_root)

    def api_media_lobby_bg_replace_custom(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        slot_id = str(payload.get("slot_id") or "bg1").strip()
        fit_mode = str(payload.get("fit_mode") or "pc_16_9").strip()
        img_path = str(payload.get("image_path") or "").strip()
        if not img_path or not os.path.isfile(img_path):
            raise mus.MediaUiError("请选择有效的 PNG/JPG 图片文件")
        with open(img_path, "rb") as f:
            img_b = f.read()
        return self._run_exclusive(
            lambda: {
                "result": mus.replace_lobby_bg_custom(
                    self.game_root,
                    self.engine.data_root,
                    slot_id,
                    img_b,
                    fit_mode=fit_mode,
                    label=os.path.basename(img_path),
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_media_lobby_bg_replace_video(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        mp4_path = str(payload.get("mp4_path") or "").strip()
        fit_mode = str(payload.get("fit_mode") or "cover").strip()
        sync_bgm = bool(payload.get("sync_bgm", True))
        if not mp4_path or not os.path.isfile(mp4_path):
            raise mus.MediaUiError("请选择有效的本地 MP4 视频文件")
        return self._run_exclusive(
            lambda: {
                "result": mus.replace_lobby_bg_video(
                    self.game_root,
                    self.engine.data_root,
                    mp4_path,
                    fit_mode=fit_mode,
                    sync_bgm=sync_bgm,
                    label=os.path.basename(mp4_path),
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_media_lobby_bg_swap(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target_slot = str(payload.get("target_slot") or "bg1").strip()
        source_slot = str(payload.get("source_slot") or "bg2").strip()
        sync_bgm = bool(payload.get("sync_bgm", True))
        return self._run_exclusive(
            lambda: {
                "result": mus.swap_lobby_bg_official(
                    self.game_root,
                    self.engine.data_root,
                    target_slot,
                    source_slot,
                    sync_bgm=sync_bgm,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_media_lobby_bg_export(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        slot_id = str(payload.get("slot_id") or "bg1").strip()
        png_b = mus.extract_lobby_bg_preview_png(self.game_root, slot_id, data_root=self.engine.data_root)
        out_dir = os.path.join(self.engine.data_root, "exports", "lobby_bg")
        os.makedirs(out_dir, exist_ok=True)
        out_p = os.path.join(out_dir, f"lobby_{slot_id}.png")
        ge.atomic_write_bytes(out_p, png_b)
        try:
            subprocess.Popen(["explorer.exe", "/select,", os.path.abspath(out_p)])
        except Exception:
            pass
        self.log(f"[主页背景导出] 已导出 {slot_id} -> {out_p}")
        return {"path": out_p}

    def api_media_restore(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        eid = payload.get("entry_id")
        eid = str(eid).strip() if eid else None
        return self._run_exclusive(
            lambda: {
                "result": mus.restore_media_ui_entry(
                    self.game_root, self.engine.data_root, entry_id=eid, preserve_battle_audio=True, log=self.log
                ),
                "state": self.get_state(),
            }
        )

    def api_media_reload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        eids = payload.get("entry_ids")
        if not eids and payload.get("entry_id"):
            eids = [str(payload.get("entry_id")).strip()]
        eids_clean = [str(x).strip() for x in (eids or []) if str(x).strip()] or None
        force = bool(payload.get("force", False))
        return self._run_exclusive(
            lambda: {
                "result": mus.reload_inactive_media_ui(
                    self.game_root,
                    self.engine.data_root,
                    force=force,
                    entry_ids=eids_clean,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    # ------------------------------------------------------------------
    # Profile (NameCards / Avatar Heads & Frames) & Pet Art (Half / Body)
    # ------------------------------------------------------------------
    def api_pa_list_namecards(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return pas.list_namecards(
            self.game_root,
            self.engine.data_root,
            query=str(payload.get("query") or ""),
            only_modified=bool(payload.get("only_modified", False)),
        )

    def api_pa_replace_namecard(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        card_id = str(payload.get("card_id") or "").strip()
        img_path = str(payload.get("image_path") or "").strip()
        src_id = str(payload.get("source_card_id") or "").strip()
        fit_mode = str(payload.get("fit_mode") or "cover").strip()
        sync_small = bool(payload.get("sync_small", True))
        return self._run_exclusive(
            lambda: {
                "result": pas.replace_namecard(
                    self.game_root,
                    self.engine.data_root,
                    card_id,
                    img_path,
                    source_card_id=src_id,
                    fit_mode=fit_mode,
                    sync_small=sync_small,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_pa_restore_namecard(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        card_id = str(payload.get("card_id") or "").strip()
        return self._run_exclusive(
            lambda: {
                "result": pas.restore_namecard(self.game_root, self.engine.data_root, card_id, log=self.log),
                "state": self.get_state(),
            }
        )

    def api_pa_export_namecard(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        card_id = str(payload.get("card_id") or "").strip()
        res = pas.export_namecard(self.game_root, self.engine.data_root, card_id, log=self.log)
        try:
            subprocess.Popen(["explorer.exe", "/select,", os.path.abspath(res["path"])])
        except Exception:
            pass
        return res

    def api_pa_list_avatars(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        kind = str(payload.get("kind") or "avatar_head").strip()
        return pas.list_avatar_items(
            self.game_root,
            self.engine.data_root,
            kind,
            query=str(payload.get("query") or ""),
            only_modified=bool(payload.get("only_modified", False)),
        )

    def api_pa_replace_avatar(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        kind = str(payload.get("kind") or "avatar_head").strip()
        item_id = str(payload.get("item_id") or "").strip()
        img_path = str(payload.get("image_path") or "").strip()
        src_id = str(payload.get("source_item_id") or "").strip()
        fit_mode = str(payload.get("fit_mode") or "contain").strip()
        return self._run_exclusive(
            lambda: {
                "result": pas.replace_avatar_item(
                    self.game_root,
                    self.engine.data_root,
                    kind,
                    item_id,
                    img_path,
                    source_item_id=src_id,
                    fit_mode=fit_mode,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_pa_restore_avatar(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        kind = str(payload.get("kind") or "avatar_head").strip()
        item_id = str(payload.get("item_id") or "").strip()
        return self._run_exclusive(
            lambda: {
                "result": pas.restore_avatar_item(self.game_root, self.engine.data_root, kind, item_id, log=self.log),
                "state": self.get_state(),
            }
        )

    def api_pa_export_avatar(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        kind = str(payload.get("kind") or "avatar_head").strip()
        item_id = str(payload.get("item_id") or "").strip()
        res = pas.export_avatar_item(self.game_root, self.engine.data_root, kind, item_id, log=self.log)
        try:
            subprocess.Popen(["explorer.exe", "/select,", os.path.abspath(res["path"])])
        except Exception:
            pass
        return res

    def api_pa_list_pet_art(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return pas.list_pet_art(
            self.game_root,
            self.engine.data_root,
            query=str(payload.get("query") or ""),
            art_filter=str(payload.get("art_filter") or "all").strip(),
            offset=int(payload.get("offset") or 0),
            limit=int(payload.get("limit") or 48),
        )

    def api_pa_replace_pet_art(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        art_kind = str(payload.get("art_kind") or "pet_half").strip()
        pid = str(payload.get("pid") or "").strip()
        img_path = str(payload.get("image_path") or "").strip()
        src_pid = str(payload.get("source_pid") or "").strip()
        fit_mode = str(payload.get("fit_mode") or "").strip()
        return self._run_exclusive(
            lambda: {
                "result": pas.replace_pet_art(
                    self.game_root,
                    self.engine.data_root,
                    art_kind,
                    pid,
                    img_path,
                    source_pid=src_pid,
                    fit_mode=fit_mode,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_pa_swap_pet_art_pair(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target_pid = str(payload.get("target_pid") or "").strip()
        source_pid = str(payload.get("source_pid") or "").strip()
        return self._run_exclusive(
            lambda: {
                "result": pas.swap_pet_art_pair(
                    self.game_root, self.engine.data_root, target_pid, source_pid, log=self.log
                ),
                "state": self.get_state(),
            }
        )

    def api_pa_restore_pet_art(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        art_kind = str(payload.get("art_kind") or "pet_half").strip()
        pid = str(payload.get("pid") or "").strip()
        return self._run_exclusive(
            lambda: {
                "result": pas.restore_pet_art(self.game_root, self.engine.data_root, art_kind, pid, log=self.log),
                "state": self.get_state(),
            }
        )

    def api_pa_export_pet_art(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        art_kind = str(payload.get("art_kind") or "pet_half").strip()
        pid = str(payload.get("pid") or "").strip()
        res = pas.export_pet_art(self.game_root, self.engine.data_root, art_kind, pid, log=self.log)
        try:
            subprocess.Popen(["explorer.exe", "/select,", os.path.abspath(res["path"])])
        except Exception:
            pass
        return res

    def api_pa_restore(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        eid = str(payload.get("entry_id") or "").strip()
        return self._run_exclusive(
            lambda: {
                "result": (
                    pas.restore_entry_by_id(self.game_root, self.engine.data_root, eid, log=self.log)
                    if eid
                    else pas.restore_all_profile_art(self.game_root, self.engine.data_root, log=self.log)
                ),
                "state": self.get_state(),
            }
        )

    # ---- Emojis (art_ui_expression 81 static + dynamic Spine emo) ----
    def api_pa_list_emojis(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return pas.list_emojis(
            self.game_root,
            self.engine.data_root,
            query=str(payload.get("query") or ""),
            filter_mode=str(payload.get("filter_mode") or "all"),
        )

    def api_pa_replace_emoji(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        item_id = str(payload.get("item_id") or "").strip()
        img_path = str(payload.get("image_path") or "").strip()
        src_id = str(payload.get("source_id") or "").strip()
        fit_mode = str(payload.get("fit_mode") or "contain").strip()
        if not src_id and not img_path:
            img_path = self._pick_file_dialog(
                "选择自定义表情图片（建议透明底 PNG / 正方形）",
                "图片文件 (*.png;*.jpg;*.jpeg;*.webp)",
            )
            if not img_path:
                return {"cancelled": True}
        return self._run_exclusive(
            lambda: {
                "result": pas.replace_emoji(
                    self.game_root,
                    self.engine.data_root,
                    item_id,
                    img_path,
                    source_id=src_id,
                    fit_mode=fit_mode,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_pa_restore_emoji(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        item_id = str(payload.get("item_id") or "").strip()
        return self._run_exclusive(
            lambda: {
                "result": pas.restore_emoji(self.game_root, self.engine.data_root, item_id, log=self.log),
                "state": self.get_state(),
            }
        )

    def api_pa_export_emoji(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        item_id = str(payload.get("item_id") or "").strip()
        res = pas.export_emoji(self.game_root, self.engine.data_root, item_id, log=self.log)
        try:
            subprocess.Popen(["explorer.exe", "/select,", os.path.abspath(res["path"])])
        except Exception:
            pass
        return res

    def api_pa_export_all_emojis(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        res = pas.export_all_emojis(self.game_root, self.engine.data_root, log=self.log)
        try:
            subprocess.Popen(["explorer.exe", os.path.abspath(res["dir"])])
        except Exception:
            pass
        return res

    # ---- Dynamic Spine NameCards / Avatar Heads / Avatar Frames / Emojis ----
    def api_pa_list_dynamic_spines(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        cat = str(payload.get("category") or "").strip()
        return pas.list_dynamic_spines(self.game_root, self.engine.data_root, category=cat)

    def api_pa_dynamic_spine_bundle(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        cat = str(payload.get("category") or "").strip()
        sk = str(payload.get("spine_key") or "").strip()
        return pas.get_dynamic_spine_bundle_data(self.game_root, cat, sk)

    def api_pa_bind_dynamic_spine(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        cat = str(payload.get("category") or "").strip()
        item_id = str(payload.get("item_id") or "").strip()
        sk = str(payload.get("spine_key") or "").strip()
        sync_cover = bool(payload.get("sync_cover", True))
        return self._run_exclusive(
            lambda: {
                "result": pas.bind_dynamic_spine(
                    self.game_root,
                    self.engine.data_root,
                    cat,
                    item_id,
                    sk,
                    sync_cover=sync_cover,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

    def api_pa_unbind_dynamic_spine(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        cat = str(payload.get("category") or "").strip()
        item_id = str(payload.get("item_id") or "").strip()
        return self._run_exclusive(
            lambda: {
                "result": pas.unbind_dynamic_spine(
                    self.game_root, self.engine.data_root, cat, item_id, log=self.log
                ),
                "state": self.get_state(),
            }
        )

    def api_pa_export_dynamic_spine_tex(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        cat = str(payload.get("category") or "").strip()
        sk = str(payload.get("spine_key") or "").strip()
        res = pas.export_dynamic_spine_textures(self.game_root, self.engine.data_root, cat, sk, log=self.log)
        try:
            subprocess.Popen(["explorer.exe", os.path.abspath(res["dir"])])
        except Exception:
            pass
        return res

    def api_pa_replace_dynamic_spine_tex(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        cat = str(payload.get("category") or "").strip()
        sk = str(payload.get("spine_key") or "").strip()
        tex_name = str(payload.get("tex_name") or "").strip()
        img_path = str(payload.get("image_path") or "").strip()
        if not img_path:
            img_path = self._pick_file_dialog(
                f"选择替换动态图集 {sk}/{tex_name} 的 PNG 图片",
                "图片文件 (*.png;*.jpg;*.jpeg;*.webp)",
            )
            if not img_path:
                return {"cancelled": True}
        return self._run_exclusive(
            lambda: {
                "result": pas.replace_dynamic_spine_texture(
                    self.game_root, self.engine.data_root, cat, sk, tex_name, img_path, log=self.log
                ),
                "state": self.get_state(),
            }
        )

    def api_pa_restore_dynamic_spine_tex(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        cat = str(payload.get("category") or "").strip()
        sk = str(payload.get("spine_key") or "").strip()
        tex_name = str(payload.get("tex_name") or "").strip()
        return self._run_exclusive(
            lambda: {
                "result": pas.restore_dynamic_spine_texture(
                    self.game_root, self.engine.data_root, cat, sk, tex_name, log=self.log
                ),
                "state": self.get_state(),
            }
        )

    def api_pa_export_dynamic_gif(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Assemble transparent RGBA PNG data-URL frames into a crisp looping GIF."""
        import base64
        import io as _io
        import re as _re
        from PIL import Image as _Image

        frames_b64 = payload.get("frames") or []
        fps = max(5, min(30, int(payload.get("fps") or 18)))
        name_hint = _re.sub(r'[\\/:*?"<>|\s]+', "_", str(payload.get("name") or "dynamic_spine")).strip("_") or "dynamic_spine"
        if not frames_b64 or not isinstance(frames_b64, list):
            raise RuntimeError("没有可导出的动画帧")
        imgs = []
        for fstr in frames_b64[:120]:
            s = str(fstr or "")
            if "," in s:
                s = s.split(",", 1)[1]
            raw = base64.b64decode(s)
            im = _Image.open(_io.BytesIO(raw)).convert("RGBA")
            # Quantize with index 0 reserved for transparency
            alpha = im.split()[3]
            mask = _Image.eval(alpha, lambda a: 255 if a <= 16 else 0)
            rgb = im.convert("RGB")
            q = rgb.quantize(colors=255, method=_Image.Quantize.FASTOCTREE, dither=_Image.Dither.NONE)
            q_bytes = bytearray(q.tobytes())
            m_bytes = mask.tobytes()
            pal = q.getpalette() or [0] * 768
            # Shift indices +1 so index 0 is transparent
            new_pal = [0, 0, 0] + pal[: 255 * 3]
            for idx_p in range(len(q_bytes)):
                if m_bytes[idx_p]:
                    q_bytes[idx_p] = 0
                else:
                    v = q_bytes[idx_p] + 1
                    q_bytes[idx_p] = 255 if v > 255 else v
            pf = _Image.frombytes("P", im.size, bytes(q_bytes))
            pf.putpalette(new_pal)
            imgs.append(pf)
        out_dir = os.path.join(self.engine.data_root, "exports", "emojis")
        os.makedirs(out_dir, exist_ok=True)
        ts = time.strftime("%Y%m%d_%H%M%S")
        fp = os.path.join(out_dir, f"{name_hint}_{ts}.gif")
        dur_ms = max(20, int(round(1000.0 / fps)))
        imgs[0].save(
            fp,
            format="GIF",
            save_all=True,
            append_images=imgs[1:],
            duration=dur_ms,
            loop=0,
            transparency=0,
            disposal=2,
            optimize=False,
        )
        self.log(f"[动态表情/装扮] 已导出透明循环 GIF ({len(imgs)} 帧) -> {fp}")
        try:
            subprocess.Popen(["explorer.exe", "/select,", os.path.abspath(fp)])
        except Exception:
            pass
        return {"path": fp, "frames": len(imgs), "size": os.path.getsize(fp)}

    # ------------------------------------------------------------------
    # Weekly Update Radar (周更透视镜)
    # ------------------------------------------------------------------
    def api_radar_snapshots(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return ur.list_radar_snapshots(self.game_root, self.engine.data_root)

    def api_radar_capture(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        res = ur.capture_current_snapshots(self.game_root, self.engine.data_root, force=True)
        cfg_res = cdt.capture_current_config_snapshot(self.game_root, self.engine.data_root, force=True)
        self.log(f"[周更透视镜] 已保存当前官方清单与配置表基线快照（{len(res.get('captured') or [])} 包）")
        return {
            **res,
            **ur.list_radar_snapshots(self.game_root, self.engine.data_root),
            "config_captured": cfg_res,
            "config_snapshots": cdt.discover_config_snapshots(self.game_root, self.engine.data_root),
        }

    def api_radar_diff(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        pkg = str(payload.get("pkg") or "DefaultPackage").strip()
        old_ver = str(payload.get("old_ver") or "").strip()
        new_ver = str(payload.get("new_ver") or "").strip()
        return ur.diff_radar_versions(self.game_root, self.engine.data_root, pkg, old_ver, new_ver)

    def api_radar_config_snapshots(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return {"snapshots": cdt.discover_config_snapshots(self.game_root, self.engine.data_root)}

    def api_radar_config_diff(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        old_ver = str(payload.get("old_ver") or "").strip()
        new_ver = str(payload.get("new_ver") or "").strip()
        return cdt.diff_config_versions(self.game_root, self.engine.data_root, old_ver, new_ver)

    def api_radar_config_latest(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        ver = str(payload.get("ver") or "").strip()
        limit = int(payload.get("limit") or 40)
        query = str(payload.get("query") or "").strip()
        return cdt.get_latest_config_entries(
            self.game_root, self.engine.data_root, ver=ver, limit=limit, query=query
        )

    # ------------------------------------------------------------------
    # Battle Result Custom Layout & Transparent Overlay Studio (P5R-style)
    # ------------------------------------------------------------------
    def api_bresult_state(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        st = brs.load_battle_result_state(self.engine.data_root)
        return {
            "active": bool(st.get("active")),
            "layout": st.get("layout") or brs.default_layout(),
            "updated_at": st.get("updated_at") or "",
            "presets": brs.get_builtin_presets(),
        }

    def _register_staged_preview(self, file_path: str) -> Dict[str, Any]:
        """Validate a local file and register a short-lived preview ID if it is an image."""
        ap = os.path.abspath(str(file_path or "").strip().strip('"').strip("'"))
        if not ap or not os.path.isfile(ap):
            raise ValueError(f"找不到指定文件：{file_path}")
        orig_name = os.path.basename(ap)
        fsize = os.path.getsize(ap)
        is_img = False
        w, h = 0, 0
        preview_url = ""
        ext = os.path.splitext(orig_name)[1].lower()
        if ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tga", ".tif", ".tiff"):
            try:
                from PIL import Image

                with Image.open(ap) as im:
                    w, h = im.size
                    is_img = True
            except Exception:
                is_img = False
        if is_img:
            pid_tok = secrets.token_hex(12)
            # Keep map bounded to latest 128 staged previews
            if len(self._staged_preview_map) > 128:
                for old_k in list(self._staged_preview_map.keys())[:32]:
                    self._staged_preview_map.pop(old_k, None)
            self._staged_preview_map[pid_tok] = ap
            preview_url = f"/api/temp_upload_preview?id={pid_tok}"
        try:
            real_ap = os.path.realpath(ap)
            if len(self._ai_staged_files) > 256:
                self._ai_staged_files.clear()
            self._ai_staged_files.add(real_ap)
        except Exception:
            pass
        return {
            "path": ap,
            "orig_name": orig_name,
            "size": fsize,
            "is_image": is_img,
            "width": w,
            "height": h,
            "preview_url": preview_url,
        }

    def api_stage_local_file(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        raw_path = str(payload.get("path") or "").strip()
        if not raw_path:
            raise ValueError("请输入或选择一个有效的文件路径")
        info = self._register_staged_preview(raw_path)
        return info

    def api_bresult_pick_overlay(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        chosen = str((payload or {}).get("image_path") or "").strip()
        if not chosen:
            chosen = self._tk_dialog(
                "file",
                filetypes=[("透明底 PNG / 图片", "*.png;*.webp;*.jpg;*.jpeg"), ("所有文件", "*.*")],
                title="选择全屏透明底前景 PNG 框架图",
                initial_dir=self._resolve_initial_dir(kind="png"),
            )
            if not chosen:
                return {"cancelled": True}
            self._config["last_dir_png"] = os.path.dirname(chosen)
            self._save_config()
        if not os.path.isfile(chosen):
            raise brs.BattleResultStudioError(f"找不到图片文件：{chosen}")
        # Copy into managed backup_overlays so browser can safely preview it immediately
        from PIL import Image
        import io
        im = Image.open(chosen).convert("RGBA")
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        stored = brs._store_overlay_png(self.engine.data_root, buf.getvalue())
        return {
            "cancelled": False,
            "path": stored,
            "orig_name": os.path.basename(chosen),
            "width": im.width,
            "height": im.height,
        }

    def api_bresult_apply(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        layout = payload.get("layout") or {}
        ov_path = str(payload.get("overlay_image_path") or "").strip()
        clear_ov = bool(payload.get("clear_overlay", False))
        return self._run_exclusive(
            lambda: {
                "result": brs.apply_battle_result_layout(
                    self.game_root,
                    self.engine.data_root,
                    layout,
                    overlay_image_path=ov_path,
                    clear_overlay=clear_ov,
                    log=self.log,
                ),
                "bresult": self.api_bresult_state({}),
                "state": self.get_state(),
            }
        )

    def api_bresult_restore(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return self._run_exclusive(
            lambda: {
                "result": brs.restore_battle_result_layout(self.game_root, self.engine.data_root, log=self.log),
                "bresult": self.api_bresult_state({}),
                "state": self.get_state(),
            }
        )

    def api_bresult_export_zip(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        layout = payload.get("layout") or {}
        res = brs.export_layout_template_zip(self.engine.data_root, layout, log=self.log)
        try:
            subprocess.Popen(["explorer.exe", "/select,", os.path.abspath(res["path"])])
        except Exception:
            pass
        return res

    def api_bresult_import_zip(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        zp = str(payload.get("zip_path") or "").strip()
        if not zp:
            zp = self._tk_dialog(
                "file",
                filetypes=[("SeerSkin 结算模板包", "*.zip"), ("所有文件", "*.*")],
                title="导入战斗结算模板包 (.seerskin_result.zip)",
                initial_dir=os.path.join(self.engine.data_root, "exports", "battle_result_templates"),
            )
            if not zp:
                return {"cancelled": True}
        res = brs.import_layout_template_zip(self.engine.data_root, zp, log=self.log)
        return {"cancelled": False, **res}

    def api_radar_latest(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return ur.get_latest_additions_overview(self.game_root, self.engine.data_root)

    # ------------------------------------------------------------------
    # AI Copilot, Dual Provider Config & MCP Server Info (v2.1)
    # ------------------------------------------------------------------
    def _resolve_saved_ai_key(self, role: str, raw_key: str) -> str:
        k = str(raw_key or "").strip()
        if k in ("", "__SAVED__", "__KEEP__") or "****" in k:
            saved = aip.get_ai_config(self._config.get("ai_config"), mask_keys=False)
            sec = saved.get("image" if role == "image" else "llm") or {}
            return str(sec.get("api_key") or "").strip()
        return k

    def api_ai_config_get(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return aip.get_ai_config(self._config.get("ai_config"), mask_keys=True)

    def api_ai_config_save(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        merged = aip.merge_ai_config(self._config.get("ai_config"), payload or {})
        self._config["ai_config"] = merged
        self._save_config()
        self.log("[AI配置] 已保存本地 AI 模型配置（密钥仅保存在本机 studio_config.json）")
        return aip.get_ai_config(merged, mask_keys=True)

    def api_ai_fetch_models(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        role = str(payload.get("role") or "llm").strip().lower()
        if role not in ("llm", "image"):
            role = "llm"
        saved = aip.get_ai_config(self._config.get("ai_config"), mask_keys=False)
        sec = saved.get(role) or {}
        base_url = str(payload.get("base_url") or sec.get("base_url") or "").strip()
        api_key = self._resolve_saved_ai_key(role, str(payload.get("api_key") or ""))
        protocol = str(payload.get("protocol") or sec.get("protocol") or "auto").strip()
        use_proxy = str(payload.get("use_proxy") or sec.get("use_proxy") or "auto").strip()
        return aip.fetch_models(role, base_url, api_key, protocol=protocol, use_proxy=use_proxy)

    def api_ai_test_connection(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        role = str(payload.get("role") or "llm").strip().lower()
        if role not in ("llm", "image"):
            role = "llm"
        saved = aip.get_ai_config(self._config.get("ai_config"), mask_keys=False)
        base_sec = dict(saved.get(role) or {})
        override = payload.get("config") if isinstance(payload.get("config"), dict) else {}
        merged_sec = dict(base_sec)
        for k, v in override.items():
            if k == "api_key":
                merged_sec["api_key"] = self._resolve_saved_ai_key(role, str(v or ""))
            elif v is not None:
                merged_sec[k] = v
        return aip.test_connection(role, merged_sec)

    def api_ai_upload_image(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        import base64
        import io
        from PIL import Image

        raw_data = str(payload.get("data_url") or payload.get("base64") or "").strip()
        orig_name = str(payload.get("filename") or "image.png").strip()
        if not raw_data:
            raise aip.AIProviderError("缺少图片数据")
        if "," in raw_data and raw_data.lower().startswith("data:"):
            raw_data = raw_data.split(",", 1)[1]
        try:
            raw_bytes = base64.b64decode(raw_data, validate=False)
        except Exception as e:
            raise aip.AIProviderError(f"图片 Base64 解码失败：{e}") from e
        if not raw_bytes or len(raw_bytes) > 16 * 1024 * 1024:
            raise aip.AIProviderError("图片大小需在 1B ~ 16MB 之间")
        try:
            with Image.open(io.BytesIO(raw_bytes)) as im0:
                im = im0.convert("RGBA")
                w, h = im.size
                buf = io.BytesIO()
                im.save(buf, format="PNG", compress_level=2)
                png_bytes = buf.getvalue()
        except Exception as e:
            raise aip.AIProviderError(f"无法解析图片文件（请上传 PNG/JPG/WebP 等常见格式）：{e}") from e

        up_dir = os.path.join(self.engine.data_root, "exports", "ai_uploads")
        os.makedirs(up_dir, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        fn = f"up_{ts}_{secrets.token_hex(4)}.png"
        abs_path = os.path.abspath(os.path.join(up_dir, fn))
        ge.atomic_write_bytes(abs_path, png_bytes)
        try:
            self._ai_staged_files.add(os.path.realpath(abs_path))
        except Exception:
            pass
        self.log(f"[AI助手] 已上传图片附件：{fn} ({w}×{h})")
        return {
            "path": abs_path,
            "filename": fn,
            "orig_name": os.path.basename(orig_name) or fn,
            "url": f"/api/ai_media/uploads/{fn}",
            "width": w,
            "height": h,
        }

    def api_ai_chat_send(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        sid = str(payload.get("session_id") or "default").strip() or "default"
        msg = str(payload.get("message") or "").strip()
        raw_atts = payload.get("attachments")
        attachments = raw_atts if isinstance(raw_atts, list) else []
        auto_approve = payload.get("auto_approve") if "auto_approve" in payload else None
        if not msg and not attachments:
            raise aip.AIProviderError("请输入消息内容或附带图片")
        res = self.copilot.send_message(
            sid,
            msg,
            attachments=attachments,
            auto_approve=(bool(auto_approve) if auto_approve is not None else None),
        )
        if res.get("refresh_state"):
            try:
                res["state"] = self.get_state()
            except Exception:
                pass
        return res

    def api_ai_chat_approve(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        sid = str(payload.get("session_id") or "default").strip() or "default"
        aid = str(payload.get("approval_id") or "").strip()
        approved = bool(payload.get("approved", False))
        approve_all = bool(payload.get("approve_all", False))
        res = self.copilot.approve_action(sid, aid, approved, approve_all=approve_all)
        if approved and res.get("refresh_state"):
            try:
                res["state"] = self.get_state()
            except Exception:
                pass
        return res

    def api_ai_chat_reset(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        sid = str(payload.get("session_id") or "default").strip() or "default"
        return self.copilot.reset_session(sid)

    def api_ai_chat_history(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        sid = str(payload.get("session_id") or "default").strip() or "default"
        return self.copilot.get_session_history(sid)

    def api_ai_mcp_info(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        info = mcps.build_mcp_client_snippets()
        info["tools"] = atools.list_tools()
        return info

    def api_ai_pick_sticker_dir(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        chosen = self._tk_dialog("folder", title="选择本地自定义表情包文件夹（含 GIF / PNG / WebP）")
        if not chosen:
            return {"cancelled": True}
        cnt = len(astk.scan_custom_sticker_dir(chosen))
        return {"cancelled": False, "custom_dir": chosen, "count": cnt}

    def dispatch(self, method: str, payload: Dict[str, Any]) -> Any:
        fn = getattr(self, f"api_{method}", None)
        if fn is None or not callable(fn):
            raise KeyError(f"Unknown API method: {method}")
        return fn(payload)


def _index_html_bytes(token: str) -> bytes:
    html_path = os.path.join(ge.resource_root(), "web", "static", "index.html")
    with open(html_path, "r", encoding="utf-8") as f:
        html = f.read()
    inject = f'<script>window.__STUDIO_TOKEN__={json.dumps(token)};</script></head>'
    if "</head>" in html:
        html = html.replace("</head>", inject, 1)
    else:
        html = inject + html
    return html.encode("utf-8")


def start_local_server(
    ctrl: StudioController,
    host: str = "127.0.0.1",
    port: int = 0,
) -> Tuple[ThreadingHTTPServer, str]:
    """Start localhost-only ThreadingHTTPServer in background daemon thread."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return  # silence stderr access log

        def _send_json(self, status: int, obj: Any) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                body = _index_html_bytes(ctrl.token)
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return

            if path in (
                "/static/icon.png",
                "/favicon.ico",
                "/static/notice_banner.jpg",
                "/static/vendor/spine-webgl-4.0.js",
                "/static/sumo_studio.js",
                "/static/littlehero_studio.js",
                "/static/swf_studio.js",
                "/static/battle_sim_preview.js",
                "/static/skill_fx_studio.js",
                "/static/ext_studios.js",
                "/static/tier2_studio.js",
                "/static/ui_visual_composer.js",
                "/static/profile_radar_studio.js",
                "/static/battle_result_studio.js",
                "/static/pet_anim_hd.js",
                "/static/pet_picker.js",
                "/static/avatar_cropper.js",
                "/static/universal_upload_studio.js",
                "/static/compare_slider.js",
                "/static/v2_studios.js",
                "/static/ai_copilot.js",
            ):
                static_map = {
                    "/favicon.ico": ("icon.ico", "image/x-icon"),
                    "/static/icon.png": ("icon.png", "image/png"),
                    "/static/notice_banner.jpg": ("notice_banner.jpg", "image/jpeg"),
                    "/static/vendor/spine-webgl-4.0.js": (
                        os.path.join("vendor", "spine-webgl-4.0.js"),
                        "application/javascript; charset=utf-8",
                    ),
                    "/static/sumo_studio.js": (
                        "sumo_studio.js",
                        "application/javascript; charset=utf-8",
                    ),
                    "/static/littlehero_studio.js": (
                        "littlehero_studio.js",
                        "application/javascript; charset=utf-8",
                    ),
                    "/static/swf_studio.js": (
                        "swf_studio.js",
                        "application/javascript; charset=utf-8",
                    ),
                    "/static/battle_sim_preview.js": (
                        "battle_sim_preview.js",
                        "application/javascript; charset=utf-8",
                    ),
                    "/static/skill_fx_studio.js": (
                        "skill_fx_studio.js",
                        "application/javascript; charset=utf-8",
                    ),
                    "/static/ext_studios.js": (
                        "ext_studios.js",
                        "application/javascript; charset=utf-8",
                    ),
                    "/static/tier2_studio.js": (
                        "tier2_studio.js",
                        "application/javascript; charset=utf-8",
                    ),
                    "/static/ui_visual_composer.js": (
                        "ui_visual_composer.js",
                        "application/javascript; charset=utf-8",
                    ),
                    "/static/profile_radar_studio.js": (
                        "profile_radar_studio.js",
                        "application/javascript; charset=utf-8",
                    ),
                    "/static/battle_result_studio.js": (
                        "battle_result_studio.js",
                        "application/javascript; charset=utf-8",
                    ),
                    "/static/pet_anim_hd.js": (
                        "pet_anim_hd.js",
                        "application/javascript; charset=utf-8",
                    ),
                    "/static/pet_picker.js": (
                        "pet_picker.js",
                        "application/javascript; charset=utf-8",
                    ),
                    "/static/avatar_cropper.js": (
                        "avatar_cropper.js",
                        "application/javascript; charset=utf-8",
                    ),
                    "/static/universal_upload_studio.js": (
                        "universal_upload_studio.js",
                        "application/javascript; charset=utf-8",
                    ),
                    "/static/compare_slider.js": (
                        "compare_slider.js",
                        "application/javascript; charset=utf-8",
                    ),
                    "/static/v2_studios.js": (
                        "v2_studios.js",
                        "application/javascript; charset=utf-8",
                    ),
                    "/static/ai_copilot.js": (
                        "ai_copilot.js",
                        "application/javascript; charset=utf-8",
                    ),
                }
                fname, ct_type = static_map[path]
                fp = os.path.join(ge.resource_root(), "web", "static", fname)
                if os.path.isfile(fp):
                    with open(fp, "rb") as f:
                        data = f.read()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", ct_type)
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header(
                        "Cache-Control",
                        "no-store" if fname.endswith(".js") and not fname.startswith("vendor") else "public, max-age=3600",
                    )
                    self.end_headers()
                    self.wfile.write(data)
                    return

            if path.startswith("/api/pa/namecard_preview/"):
                cid = unquote(path[len("/api/pa/namecard_preview/") :]).strip("/")
                qs = parse_qs(urlparse(self.path).query)
                full = (qs.get("full") or ["0"])[0] == "1"
                try:
                    png_b = pas.get_namecard_preview_png(ctrl.game_root, ctrl.engine.data_root, cid, full=full)
                except Exception:
                    png_b = None
                if not png_b:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_b)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(png_b)
                return

            if path.startswith("/api/pa/avatar_preview/"):
                rest = unquote(path[len("/api/pa/avatar_preview/") :]).strip("/")
                segs = rest.split("/", 1)
                if len(segs) != 2:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid avatar_preview path")
                    return
                try:
                    png_b = pas.get_avatar_preview_png(ctrl.game_root, ctrl.engine.data_root, segs[0], segs[1])
                except Exception:
                    png_b = None
                if not png_b:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_b)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(png_b)
                return

            if path.startswith("/api/pa/pet_art_preview/"):
                rest = unquote(path[len("/api/pa/pet_art_preview/") :]).strip("/")
                segs = rest.split("/", 1)
                if len(segs) != 2:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid pet_art_preview path")
                    return
                qs = parse_qs(urlparse(self.path).query)
                full = (qs.get("full") or ["0"])[0] == "1"
                try:
                    png_b = pas.get_pet_art_preview_png(ctrl.game_root, ctrl.engine.data_root, segs[0], segs[1], full=full)
                except Exception:
                    png_b = None
                if not png_b:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_b)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(png_b)
                return

            if path.startswith("/api/pa/emoji_preview/"):
                eid = unquote(path[len("/api/pa/emoji_preview/") :]).strip("/")
                try:
                    png_b = pas.get_emoji_preview_png(ctrl.game_root, ctrl.engine.data_root, eid)
                except Exception:
                    png_b = None
                if not png_b:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_b)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(png_b)
                return

            if path.startswith("/api/pa/dynamic_spine_tex/"):
                rest = unquote(path[len("/api/pa/dynamic_spine_tex/") :]).strip("/")
                segs = rest.split("/", 2)
                if len(segs) != 3:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid dynamic_spine_tex path")
                    return
                qs = parse_qs(urlparse(self.path).query)
                unpma = (qs.get("unpma") or ["0"])[0] == "1"
                try:
                    png_b = pas.get_dynamic_spine_tex_png(
                        ctrl.game_root,
                        ctrl.engine.data_root,
                        segs[0],
                        segs[1],
                        segs[2],
                        unpremultiply=unpma,
                    )
                except Exception:
                    png_b = None
                if not png_b:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_b)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(png_b)
                return

            if path == "/api/temp_upload_preview":
                qs = parse_qs(urlparse(self.path).query)
                pid_tok = (qs.get("id") or [""])[0].strip()
                fp = ctrl._staged_preview_map.get(pid_tok, "")
                if not fp or not os.path.isfile(fp):
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                try:
                    from PIL import Image
                    import io as _io

                    with Image.open(fp) as im:
                        im_rgba = im.convert("RGBA")
                        # Keep full resolution up to 3840px for ultra-sharp client-side cropping
                        if max(im_rgba.size) > 3840:
                            im_rgba.thumbnail((3840, 3840), Image.Resampling.LANCZOS)
                        buf = _io.BytesIO()
                        im_rgba.save(buf, format="PNG")
                        png_b = buf.getvalue()
                except Exception:
                    self.send_response(HTTPStatus.BAD_REQUEST)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_b)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(png_b)
                return

            if path == "/api/bresult/overlay_preview":
                qs = parse_qs(urlparse(self.path).query)
                ov_p = (qs.get("path") or [""])[0].strip()
                # Security: allow builtin:// preset frames or overlays inside managed backup/battle_result_overlays dir
                ov_dir = os.path.abspath(os.path.join(ctrl.engine.data_root, "backup", "battle_result_overlays"))
                safe_p = ""
                if ov_p:
                    if ov_p.startswith(brs.BUILTIN_OVERLAY_PREFIX):
                        safe_p = ov_p
                    else:
                        abs_p = os.path.abspath(ov_p)
                        if abs_p.lower().startswith(ov_dir.lower() + os.sep):
                            safe_p = abs_p
                png_b = brs.get_overlay_preview_bytes(ctrl.engine.data_root, safe_p)
                if not png_b:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_b)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(png_b)
                return

            if path == "/api/radar/asset_preview":
                qs = parse_qs(urlparse(self.path).query)
                ap_q = (qs.get("path") or [""])[0].strip()
                try:
                    png_b = ur.extract_radar_asset_preview(ctrl.game_root, ctrl.engine.data_root, ap_q)
                except Exception:
                    png_b = None
                if not png_b:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_b)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(png_b)
                return

            if path.startswith("/api/ai_sticker/custom/"):
                fn = unquote(path[len("/api/ai_sticker/custom/") :]).strip("/")
                raw_ai = (ctrl._config or {}).get("ai_config")
                stk_cfg = (aip.get_ai_config(raw_ai, mask_keys=True).get("stickers") or {})
                fp = astk.resolve_custom_sticker_file(str(stk_cfg.get("custom_dir") or ""), fn)
                if not fp:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                ext = os.path.splitext(fp)[1].lower()
                ct_type = {
                    ".gif": "image/gif",
                    ".png": "image/png",
                    ".webp": "image/webp",
                    ".jpg": "image/jpeg",
                    ".jpeg": "image/jpeg",
                }.get(ext, "application/octet-stream")
                with open(fp, "rb") as f:
                    data = f.read()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", ct_type)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "public, max-age=3600")
                self.end_headers()
                self.wfile.write(data)
                return

            if path.startswith("/api/ai_media/"):
                rest = unquote(path[len("/api/ai_media/") :]).strip("/")
                segs = rest.split("/", 1)
                if len(segs) != 2 or segs[0] not in ("generated", "previews", "uploads"):
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid AI media path")
                    return
                sub_map = {"generated": "ai_generated", "previews": "ai_previews", "uploads": "ai_uploads"}
                fn = os.path.basename(segs[1])
                fp = os.path.join(ctrl.engine.data_root, "exports", sub_map[segs[0]], fn)
                if not fn or not os.path.isfile(fp):
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                ext = os.path.splitext(fn)[1].lower()
                ct_type = {
                    ".png": "image/png",
                    ".jpg": "image/jpeg",
                    ".jpeg": "image/jpeg",
                    ".webp": "image/webp",
                }.get(ext, "application/octet-stream")
                with open(fp, "rb") as f:
                    data = f.read()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", ct_type)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return

            if path.startswith("/api/exported_media/"):
                rest = unquote(path[len("/api/exported_media/") :]).strip("/")
                segs = rest.split("/", 1)
                import re as _re_em
                valid_sub = (
                    len(segs) == 2
                    and (
                        segs[0] in ("pet_gifs", "sumo_gifs", "lh_gifs", "replay_posters", "radar_posters")
                        or bool(_re_em.fullmatch(r"pet_\d+_parts", segs[0]))
                    )
                )
                if not valid_sub:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid media path")
                    return
                subdir, fn = segs[0], os.path.basename(segs[1])
                fp = os.path.join(ctrl.engine.data_root, "exports", subdir, fn)
                if not fn or not os.path.isfile(fp):
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                qs = parse_qs(urlparse(self.path).query)
                is_dl = (qs.get("download") or ["0"])[0] in ("1", "true", "yes")
                ext = os.path.splitext(fn)[1].lower()
                ct_type = {
                    ".gif": "image/gif",
                    ".png": "image/png",
                    ".webp": "image/webp",
                    ".zip": "application/zip",
                    ".jpg": "image/jpeg",
                    ".jpeg": "image/jpeg",
                }.get(ext, "application/octet-stream")
                with open(fp, "rb") as f:
                    data = f.read()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", ct_type)
                self.send_header("Content-Length", str(len(data)))
                if is_dl:
                    from urllib.parse import quote as _url_quote
                    self.send_header(
                        "Content-Disposition",
                        f"attachment; filename=\"export{ext}\"; filename*=UTF-8''{_url_quote(fn)}",
                    )
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return

            if path.startswith("/api/swf/bundle_atlas/"):
                bn = os.path.basename(unquote(path[len("/api/swf/bundle_atlas/") :]).strip("/"))
                fp = os.path.join(swfc.swf_custom_dir(ctrl.engine.data_root), bn)
                if not bn or not os.path.isfile(fp):
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                qs = parse_qs(urlparse(self.path).query)
                try:
                    req_max_dim = max(0, min(16384, int((qs.get("max_dim") or ["0"])[0] or 0)))
                except ValueError:
                    req_max_dim = 0
                try:
                    png_bytes, scale = anim_p.render_bundle_atlas_png_bytes(fp, max_dim=req_max_dim)
                except Exception as e:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(str(e).encode("utf-8"))
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_bytes)))
                self.send_header("X-Atlas-Scale", f"{scale:.6f}")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(png_bytes)
                return

            if path.startswith("/api/swf/head/"):
                hn = os.path.basename(unquote(path[len("/api/swf/head/") :]).strip("/"))
                fp = os.path.join(swfc.swf_custom_dir(ctrl.engine.data_root), hn)
                if not hn or not os.path.isfile(fp):
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                with open(fp, "rb") as f:
                    data = f.read()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return

            if path.startswith("/api/community_swf/preview/"):
                sid = os.path.basename(unquote(path[len("/api/community_swf/preview/") :]).strip("/"))
                hit = cswf.get_community_preview_bytes(sid, ctrl.engine.data_root)
                if not hit:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                img_b, mime = hit
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(img_b)))
                self.send_header("Cache-Control", "public, max-age=3600")
                self.end_headers()
                self.wfile.write(img_b)
                return

            if path.startswith("/api/lh/spine_tex/"):
                rest = unquote(path[len("/api/lh/spine_tex/") :]).strip("/")
                segs = rest.split("/", 2)
                if len(segs) != 3:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid lh spine_tex path")
                    return
                qs = parse_qs(urlparse(self.path).query)
                use_ov = (qs.get("override") or ["0"])[0] == "1"
                try:
                    png = lhs.get_character_spine_tex_png(
                        ctrl.game_root,
                        segs[0],
                        segs[1],
                        segs[2],
                        data_root=ctrl.engine.data_root,
                        use_parts_override=use_ov,
                    )
                except Exception:
                    png = None
                if not png:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(png)
                return

            if path.startswith("/api/lh/part_img/"):
                rest = unquote(path[len("/api/lh/part_img/") :]).strip("/")
                segs = rest.split("/", 1)
                if len(segs) != 2:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid lh part path")
                    return
                safe_res = "".join(ch for ch in segs[0] if ch.isalnum() or ch in ("_", "-"))
                fn = os.path.basename(segs[1])
                fp = os.path.join(
                    ctrl.engine.data_root, "exports", f"lh_{safe_res}_parts", "parts", fn
                )
                if not safe_res or not os.path.isfile(fp):
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                with open(fp, "rb") as f:
                    data = f.read()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return

            if path == "/api/skill_fx/audio_preview":
                qs = parse_qs(urlparse(self.path).query)
                ap_raw = (qs.get("path") or [""])[0].strip()
                swf_dir_abs = os.path.abspath(swfc.swf_custom_dir(ctrl.engine.data_root)).lower()
                sp_dir_abs = os.path.abspath(spv.seerplan_cache_dir(ctrl.engine.data_root)).lower()
                sfx_cache_abs = os.path.abspath(sfx.skill_fx_cache_dir(ctrl.engine.data_root)).lower()
                if not ap_raw:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Missing path")
                    return
                ap_abs = os.path.abspath(ap_raw)
                ap_low = ap_abs.lower()
                allowed = (
                    ap_low.startswith(swf_dir_abs + os.sep)
                    or ap_low.startswith(sp_dir_abs + os.sep)
                    or ap_low.startswith(sfx_cache_abs + os.sep)
                    or ap_low in ctrl._allowed_preview_audio
                )
                if not allowed or not os.path.isfile(ap_abs):
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                try:
                    wav_b = sfx.render_audio_preview_wav(ap_abs)
                except Exception:
                    self.send_response(HTTPStatus.INTERNAL_SERVER_ERROR)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(wav_b)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(wav_b)
                return

            if path.startswith("/api/skill_fx/live_appear_audio/"):
                pid_s = unquote(path[len("/api/skill_fx/live_appear_audio/") :]).strip("/")
                if not pid_s.isdigit():
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid pet id")
                    return
                try:
                    wav_b = sfx.extract_installed_pet_appear_wav(ctrl.game_root, pid_s)
                except Exception:
                    wav_b = None
                if not wav_b:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(wav_b)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(wav_b)
                return

            if path.startswith("/api/mm/icon/"):
                mid_s = unquote(path[len("/api/mm/icon/") :]).strip("/")
                if not mid_s.isdigit():
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid mark id")
                    return
                try:
                    png_b = mms.extract_mintmark_icon_png(
                        ctrl.game_root, int(mid_s), data_root=ctrl.engine.data_root
                    )
                except Exception:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_b)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(png_b)
                return

            if path.startswith("/api/mm/frame/"):
                sname = unquote(path[len("/api/mm/frame/") :]).strip("/")
                try:
                    png_b = mms.extract_quality_frame_png(
                        ctrl.game_root, sname, data_root=ctrl.engine.data_root
                    )
                except Exception:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_b)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(png_b)
                return

            if path.startswith("/api/replay/export/"):
                match_key = unquote(path[len("/api/replay/export/") :]).strip("/")
                try:
                    zbytes, fname = rpm.export_replay_zip_bytes(match_key, data_root=ctrl.engine.data_root)
                except Exception:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                self.send_header("Content-Length", str(len(zbytes)))
                self.end_headers()
                self.wfile.write(zbytes)
                return

            if path.startswith("/api/profile/download/"):
                prof_id = os.path.basename(unquote(path[len("/api/profile/download/") :]).strip("/"))
                plist = prof_m.list_profiles(ctrl.engine.data_root).get("profiles") or []
                hit_p = next((p for p in plist if str(p.get("id")) == prof_id), None)
                if not hit_p or not os.path.isfile(hit_p.get("pack_path", "")):
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                with open(hit_p["pack_path"], "rb") as f:
                    zbytes = f.read()
                from urllib.parse import quote as _uquote
                dl_name = f"{hit_p.get('name') or prof_id}.seerskin"
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Disposition", f"attachment; filename=\"profile.seerskin\"; filename*=UTF-8''{_uquote(dl_name)}")
                self.send_header("Content-Length", str(len(zbytes)))
                self.end_headers()
                self.wfile.write(zbytes)
                return

            if path == "/api/avatar_dressup/preview":
                qs = parse_qs(urlparse(self.path).query)
                kind = (qs.get("kind") or [""])[0]
                iid = (qs.get("id") or [""])[0]
                as_dl = (qs.get("download") or ["0"])[0] == "1"
                try:
                    png_b = ads.extract_preview_png(ctrl.game_root, ctrl.engine.data_root, kind, iid)
                except Exception:
                    png_b = None
                if not png_b:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                if as_dl:
                    self.send_header("Content-Disposition", f'attachment; filename="{kind}_{iid}.png"')
                self.send_header("Content-Length", str(len(png_b)))
                self.send_header("Cache-Control", "public, max-age=3600")
                self.end_headers()
                self.wfile.write(png_b)
                return

            if path == "/api/theme_pack/export":
                qs = parse_qs(urlparse(self.path).query)
                tname = (qs.get("name") or ["SeerSkin_Theme"])[0]
                tauthor = (qs.get("author") or [""])[0]
                tnote = (qs.get("note") or [""])[0]
                try:
                    zbytes, fname, _sum = tpk.export_theme_pack_bytes(
                        ctrl.game_root,
                        ctrl.engine.data_root,
                        name=tname,
                        author=tauthor,
                        note=tnote,
                    )
                except Exception:
                    self.send_response(HTTPStatus.INTERNAL_SERVER_ERROR)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                from urllib.parse import quote as _uquote
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Disposition", f"attachment; filename=\"theme.seerskin\"; filename*=UTF-8''{_uquote(fname)}")
                self.send_header("Content-Length", str(len(zbytes)))
                self.end_headers()
                self.wfile.write(zbytes)
                return

            if path.startswith("/api/media/startup_image/"):
                slot_id = unquote(path[len("/api/media/startup_image/") :]).strip("/")
                try:
                    png_b = mus.extract_startup_image_png(
                        ctrl.game_root, slot_id, data_root=ctrl.engine.data_root
                    )
                except Exception:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_b)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(png_b)
                return

            if path.startswith("/api/media/startup_video/"):
                slot_id = unquote(path[len("/api/media/startup_video/") :]).strip("/")
                try:
                    mp4_b = mus.extract_startup_video_mp4(ctrl.game_root, slot_id)
                except Exception:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                total = len(mp4_b)
                rng = self.headers.get("Range", "").strip()
                start, end, partial = 0, total - 1, False
                if rng.startswith("bytes="):
                    try:
                        s_part, e_part = rng[6:].split("-", 1)
                        if s_part:
                            start = int(s_part)
                        if e_part:
                            end = min(total - 1, int(e_part))
                        if start <= end < total:
                            partial = True
                    except Exception:
                        partial = False
                chunk = mp4_b[start : end + 1] if partial else mp4_b
                self.send_response(HTTPStatus.PARTIAL_CONTENT if partial else HTTPStatus.OK)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(chunk)))
                if partial:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
                return

            if path.startswith("/api/media/bgm_audio/"):
                bn = unquote(path[len("/api/media/bgm_audio/") :]).strip("/")
                try:
                    wav_b = mus.extract_bgm_wav(ctrl.game_root, bn)
                except Exception:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(wav_b)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(wav_b)
                return

            if path.startswith("/api/media/sfx_audio/"):
                rest = unquote(path[len("/api/media/sfx_audio/") :]).strip("/")
                segs = rest.split("/", 1)
                if len(segs) != 2:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid sfx_audio path")
                    return
                try:
                    wav_b = t2.extract_sfx_wav(ctrl.game_root, segs[0], segs[1])
                except Exception:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(wav_b)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(wav_b)
                return

            if path.startswith("/api/media/sbg_preview/"):
                bn = unquote(path[len("/api/media/sbg_preview/") :]).strip("/")
                try:
                    png_b = t2.extract_standalone_bg_png(
                        ctrl.game_root, bn, data_root=ctrl.engine.data_root
                    )
                except Exception:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_b)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(png_b)
                return

            if path.startswith("/api/media/any_ui_sprite/"):
                rest = unquote(path[len("/api/media/any_ui_sprite/") :]).strip("/")
                segs = rest.split("/", 1)
                if len(segs) != 2:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid any_ui_sprite path")
                    return
                qs = parse_qs(urlparse(self.path).query)
                prefer_orig = (qs.get("orig") or ["0"])[0] == "1"
                try:
                    png_b = ulc.extract_any_ui_sprite_png(
                        ctrl.game_root,
                        segs[0],
                        segs[1],
                        data_root=ctrl.engine.data_root,
                        prefer_original=prefer_orig,
                    )
                except Exception:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_b)))
                self.send_header("Cache-Control", "no-store" if prefer_orig else "public, max-age=86400")
                self.end_headers()
                self.wfile.write(png_b)
                return

            if path.startswith("/api/media/ui_spine/"):
                rest = unquote(path[len("/api/media/ui_spine/") :]).strip("/")
                segs = rest.split("/", 1)
                if len(segs) != 2:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid ui_spine path")
                    return
                qs = parse_qs(urlparse(self.path).query)
                pfx = (qs.get("prefix") or [""])[0]
                try:
                    data_b, ctype = ulc.extract_spine_bundle_asset(
                        ctrl.game_root, segs[0], segs[1], prefix=pfx
                    )
                except Exception:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data_b)))
                self.send_header("Cache-Control", "no-store" if pfx else "public, max-age=3600")
                self.end_headers()
                self.wfile.write(data_b)
                return

            if path == "/api/media/lobby_bg_video":
                try:
                    mp4_b = mus.extract_lobby_bg_video_mp4(ctrl.game_root, data_root=ctrl.engine.data_root)
                except Exception:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                total = len(mp4_b)
                rng = self.headers.get("Range", "").strip()
                start, end, partial = 0, total - 1, False
                if rng.startswith("bytes="):
                    try:
                        s_part, e_part = rng[6:].split("-", 1)
                        if s_part:
                            start = int(s_part)
                        if e_part:
                            end = min(total - 1, int(e_part))
                        if start <= end < total:
                            partial = True
                    except Exception:
                        partial = False
                chunk = mp4_b[start : end + 1] if partial else mp4_b
                self.send_response(HTTPStatus.PARTIAL_CONTENT if partial else HTTPStatus.OK)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(chunk)))
                if partial:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
                return

            if path.startswith("/api/media/lobby_bg_preview/"):
                slot_id = unquote(path[len("/api/media/lobby_bg_preview/") :]).strip("/")
                try:
                    png_b = mus.extract_lobby_bg_preview_png(
                        ctrl.game_root, slot_id, data_root=ctrl.engine.data_root
                    )
                except Exception:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_b)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(png_b)
                return

            if path.startswith("/api/media/battle_scene_tex/"):
                tex_name = unquote(path[len("/api/media/battle_scene_tex/") :]).strip("/")
                try:
                    png_b = mus.extract_battle_scene_tex_png(
                        ctrl.game_root, tex_name=tex_name, data_root=ctrl.engine.data_root
                    )
                except Exception:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_b)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(png_b)
                return

            if path.startswith("/api/media/ui_item/"):
                rest = unquote(path[len("/api/media/ui_item/") :]).strip("/")
                segs = rest.split("/", 1)
                if len(segs) != 2:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid ui_item path")
                    return
                try:
                    png_b = mus.extract_ui_pack_item_png(
                        ctrl.game_root, segs[0], segs[1], data_root=ctrl.engine.data_root
                    )
                except Exception:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_b)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(png_b)
                return

            if path.startswith("/api/skill_fx/live_skill_audio/"):
                sid_s = unquote(path[len("/api/skill_fx/live_skill_audio/") :]).strip("/")
                if not sid_s.isdigit():
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid skill id")
                    return
                try:
                    wav_b = sfx.extract_installed_skill_voice_wav(ctrl.game_root, int(sid_s))
                except Exception:
                    wav_b = None
                if not wav_b:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(wav_b)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(wav_b)
                return

            if path.startswith("/api/skill_fx/live_video/"):
                rest = unquote(path[len("/api/skill_fx/live_video/") :]).strip("/")
                segs = rest.split("/", 1)
                if len(segs) != 2 or not segs[0].isdigit():
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid live_video path")
                    return
                try:
                    mp4_b = sfx.extract_installed_pet_video_mp4(ctrl.game_root, segs[0], segs[1])
                except Exception:
                    mp4_b = None
                if not mp4_b:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                total = len(mp4_b)
                rng = self.headers.get("Range", "").strip()
                start, end, partial = 0, total - 1, False
                if rng.startswith("bytes="):
                    try:
                        s_part, e_part = rng[6:].split("-", 1)
                        if s_part:
                            start = int(s_part)
                        if e_part:
                            end = min(total - 1, int(e_part))
                        if start <= end < total:
                            partial = True
                    except Exception:
                        partial = False
                chunk = mp4_b[start : end + 1] if partial else mp4_b
                self.send_response(HTTPStatus.PARTIAL_CONTENT if partial else HTTPStatus.OK)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(chunk)))
                if partial:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
                return

            if path == "/api/skill_fx/local_video":
                qs = parse_qs(urlparse(self.path).query)
                vp_raw = (qs.get("path") or [""])[0].strip()
                if not vp_raw:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Missing path")
                    return
                vp_abs = os.path.abspath(vp_raw)
                vp_low = vp_abs.lower()
                sp_dir_abs = os.path.abspath(spv.seerplan_cache_dir(ctrl.engine.data_root)).lower()
                sfx_cache_abs = os.path.abspath(sfx.skill_fx_cache_dir(ctrl.engine.data_root)).lower()
                allowed = (
                    vp_low.startswith(sp_dir_abs + os.sep)
                    or vp_low.startswith(sfx_cache_abs + os.sep)
                    or vp_low in ctrl._allowed_preview_video
                )
                if not allowed or not os.path.isfile(vp_abs):
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                total = os.path.getsize(vp_abs)
                rng = self.headers.get("Range", "").strip()
                start, end, partial = 0, total - 1, False
                if rng.startswith("bytes="):
                    try:
                        s_part, e_part = rng[6:].split("-", 1)
                        if s_part:
                            start = int(s_part)
                        if e_part:
                            end = min(total - 1, int(e_part))
                        if start <= end < total:
                            partial = True
                    except Exception:
                        partial = False
                length = (end - start + 1) if partial else total
                with open(vp_abs, "rb") as f:
                    if partial:
                        f.seek(start)
                        chunk = f.read(length)
                    else:
                        chunk = f.read()
                self.send_response(HTTPStatus.PARTIAL_CONTENT if partial else HTTPStatus.OK)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(chunk)))
                if partial:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
                return

            if path.startswith("/api/skill_fx/signboard_audio/"):
                vid = unquote(path[len("/api/skill_fx/signboard_audio/") :]).strip("/")
                try:
                    wav_b = sfx.get_signboard_audio_wav(ctrl.game_root, vid)
                except Exception:
                    wav_b = None
                if not wav_b:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(wav_b)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(wav_b)
                return

            if path.startswith("/api/seerplan/preview/"):
                item_id = unquote(path[len("/api/seerplan/preview/") :]).strip("/")
                fp = spv.resolve_seerplan_preview_path(item_id)
                if not fp:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                with open(fp, "rb") as f:
                    data = f.read()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "public, max-age=3600")
                self.end_headers()
                self.wfile.write(data)
                return

            if path.startswith("/api/seerplan/video/"):
                item_id = unquote(path[len("/api/seerplan/video/") :]).strip("/")
                fp = spv.resolve_seerplan_video_path(ctrl.engine.data_root, item_id)
                if not fp or not os.path.isfile(fp):
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                total = os.path.getsize(fp)
                rng = self.headers.get("Range", "").strip()
                start, end = 0, total - 1
                partial = False
                if rng.startswith("bytes="):
                    try:
                        s_part, e_part = rng[6:].split("-", 1)
                        if s_part:
                            start = int(s_part)
                        if e_part:
                            end = min(total - 1, int(e_part))
                        if start <= end < total:
                            partial = True
                    except Exception:
                        partial = False
                length = (end - start + 1) if partial else total
                with open(fp, "rb") as f:
                    if partial:
                        f.seek(start)
                        chunk = f.read(length)
                    else:
                        chunk = f.read()
                self.send_response(HTTPStatus.PARTIAL_CONTENT if partial else HTTPStatus.OK)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(chunk)))
                if partial:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(chunk)
                return

            if path.startswith("/api/lh/audio/"):
                rest = unquote(path[len("/api/lh/audio/") :]).strip("/")
                segs = rest.split("/", 1)
                if len(segs) != 2:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid lh audio path")
                    return
                try:
                    wav = lhs.get_audio_clip_wav(ctrl.game_root, segs[0], segs[1])
                except Exception:
                    wav = None
                if not wav:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(wav)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(wav)
                return

            if path.startswith("/api/lh/video/"):
                clip_name = unquote(path[len("/api/lh/video/") :]).strip("/")
                if not clip_name:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid lh video name")
                    return
                try:
                    mp4 = lhs.get_autocard_video_mp4(ctrl.game_root, clip_name)
                except Exception:
                    mp4 = None
                if not mp4:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                total = len(mp4)
                rng = self.headers.get("Range", "").strip()
                if rng.startswith("bytes="):
                    try:
                        spec = rng[len("bytes=") :].split(",", 1)[0].strip()
                        s_str, e_str = spec.split("-", 1)
                        if s_str == "" and e_str != "":
                            suffix = int(e_str)
                            start = max(0, total - suffix)
                            end = total - 1
                        else:
                            start = int(s_str) if s_str else 0
                            end = int(e_str) if e_str else (total - 1)
                        end = min(end, total - 1)
                        if start < 0 or start > end or start >= total:
                            self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                            self.send_header("Content-Range", f"bytes */{total}")
                            self.end_headers()
                            return
                        chunk = mp4[start : end + 1]
                        self.send_response(HTTPStatus.PARTIAL_CONTENT)
                        self.send_header("Content-Type", "video/mp4")
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                        self.send_header("Content-Length", str(len(chunk)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        try:
                            self.wfile.write(chunk)
                        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                            pass
                        return
                    except Exception:
                        pass
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(total))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    self.wfile.write(mp4)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
                return

            if path == "/api/sumo_master/skel":
                try:
                    data = ss.get_master_skel_bytes(ctrl.game_root)
                except Exception as e:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(str(e).encode("utf-8"))
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return

            if path == "/api/sumo_master/atlas":
                try:
                    txt = ss.get_master_atlas_text(ctrl.game_root).encode("utf-8")
                except Exception as e:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(str(e).encode("utf-8"))
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(txt)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(txt)
                return

            if path.startswith("/api/sumo_master/tex/"):
                page = unquote(path[len("/api/sumo_master/tex/") :]).strip("/")
                qs = parse_qs(urlparse(self.path).query)
                override_sid = (qs.get("override_sid") or [""])[0].strip()
                png = ss.get_master_tex_png(
                    ctrl.game_root,
                    page,
                    cache_dir=ctrl._sumo_tex_cache_dir,
                    data_root=ctrl.engine.data_root,
                    override_sid=override_sid,
                )
                if not png:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png)))
                self.send_header(
                    "Cache-Control",
                    "no-store" if override_sid else "public, max-age=3600",
                )
                self.end_headers()
                self.wfile.write(png)
                return

            if path.startswith("/api/sumo_master/part_img/"):
                rest = unquote(path[len("/api/sumo_master/part_img/") :]).strip("/")
                segs = rest.split("/", 1)
                if len(segs) != 2:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid sumo master part path")
                    return
                safe_sid = "".join(ch for ch in segs[0] if ch.isalnum() or ch in ("_", "-"))
                fn = os.path.basename(segs[1])
                fp = os.path.join(
                    ctrl.engine.data_root, "exports", f"sumo_master_{safe_sid}_parts", "parts", fn
                )
                if not safe_sid or not os.path.isfile(fp):
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                with open(fp, "rb") as f:
                    data = f.read()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return

            if path.startswith("/api/sumo_tuanzi/tex/"):
                rest = unquote(path[len("/api/sumo_tuanzi/tex/") :]).strip("/")
                segs = rest.split("/", 1)
                if len(segs) != 2:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid tuanzi tex path")
                    return
                png = ss.get_tuanzi_tex_png(ctrl.game_root, segs[0], segs[1])
                if not png:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(png)
                return

            if path.startswith("/api/builtin_img/"):
                rest = unquote(path[len("/api/builtin_img/") :]).strip("/")
                segs = rest.split("/", 1)
                if len(segs) != 2:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid builtin image path")
                    return
                sid, kind = segs[0], segs[1].replace(".png", "")
                data = bskins.get_builtin_image_bytes(sid, kind)
                if not data:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "public, max-age=3600")
                self.end_headers()
                self.wfile.write(data)
                return

            if path.startswith("/api/pet_spine_tex/"):
                rest = unquote(path[len("/api/pet_spine_tex/") :]).strip("/")
                segs = rest.split("/", 1)
                if len(segs) != 2 or not segs[0].isdigit():
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid pet_spine_tex path")
                    return
                qs = parse_qs(urlparse(self.path).query)
                mode = (qs.get("mode") or ["live"])[0]
                bundle_ov = (qs.get("bundle") or [""])[0]
                try:
                    png = anim_p.render_pet_spine_tex_png(
                        ctrl.game_root,
                        ctrl.engine.data_root,
                        segs[0],
                        segs[1],
                        mode=mode,
                        bundle_override=bundle_ov,
                    )
                except Exception:
                    png = None
                if not png:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(png)
                return

            if path.startswith("/api/pet_video/"):
                pid_s = unquote(path[len("/api/pet_video/") :]).strip("/")
                if not pid_s.isdigit():
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid pet_video pid")
                    return
                try:
                    mp4 = ctrl.engine.get_pet_video_mp4(ctrl.game_root, pid_s)
                except Exception:
                    mp4 = None
                if not mp4:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                total = len(mp4)
                rng = self.headers.get("Range", "").strip()
                if rng.startswith("bytes="):
                    try:
                        spec = rng[len("bytes=") :].split(",", 1)[0].strip()
                        s_str, e_str = spec.split("-", 1)
                        if s_str == "" and e_str != "":
                            suffix = int(e_str)
                            start = max(0, total - suffix)
                            end = total - 1
                        else:
                            start = int(s_str) if s_str else 0
                            end = int(e_str) if e_str else (total - 1)
                        end = min(end, total - 1)
                        if start < 0 or start > end or start >= total:
                            self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                            self.send_header("Content-Range", f"bytes */{total}")
                            self.end_headers()
                            return
                        chunk = mp4[start : end + 1]
                        self.send_response(HTTPStatus.PARTIAL_CONTENT)
                        self.send_header("Content-Type", "video/mp4")
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                        self.send_header("Content-Length", str(len(chunk)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        try:
                            self.wfile.write(chunk)
                        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                            pass
                        return
                    except Exception:
                        pass
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(total))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    self.wfile.write(mp4)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
                return

            if path.startswith("/api/pet_atlas/"):
                pid_s = unquote(path[len("/api/pet_atlas/") :]).strip("/")
                if not pid_s.isdigit():
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid pid")
                    return
                qs = parse_qs(urlparse(self.path).query)
                mode = (qs.get("mode") or ["live"])[0]
                skin_id = (qs.get("skin_id") or [""])[0]
                try:
                    req_max_dim = max(0, min(16384, int((qs.get("max_dim") or ["0"])[0] or 0)))
                except ValueError:
                    req_max_dim = 0
                try:
                    if mode == "builtin" and skin_id:
                        png_bytes, scale = bskins.render_builtin_atlas_png_bytes(
                            ctrl.game_root, ctrl.engine.data_root, skin_id, max_dim=req_max_dim
                        )
                    else:
                        png_bytes, scale = anim_p.render_pet_atlas_png_bytes(
                            ctrl.game_root, ctrl.engine.data_root, pid_s, mode=mode, max_dim=req_max_dim
                        )
                except Exception as e:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(str(e).encode("utf-8"))
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_bytes)))
                self.send_header("X-Atlas-Scale", f"{scale:.6f}")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(png_bytes)
                return

            if path.startswith("/api/part_img/"):
                rest = unquote(path[len("/api/part_img/") :]).strip("/")
                segs = rest.split("/", 1)
                if len(segs) != 2 or not segs[0].isdigit():
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid part path")
                    return
                pid_s, fn = segs[0], os.path.basename(segs[1])
                fp = os.path.join(
                    ctrl.engine.data_root, "exports", f"pet_{pid_s}_parts", "parts", fn
                )
                if not os.path.isfile(fp):
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                with open(fp, "rb") as f:
                    data = f.read()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return

            if path.startswith("/api/mode_img/"):
                rest = unquote(path[len("/api/mode_img/") :]).strip("/")
                segs = rest.split("/", 1)
                if len(segs) != 2:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid mode image path")
                    return
                prefer_live = "live=1" in self.path
                png = ctrl.get_mode_preview_png(segs[0], segs[1], prefer_live=prefer_live)
                if not png:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png)))
                self.send_header("Cache-Control", "no-store" if prefer_live else "public, max-age=3600")
                self.end_headers()
                self.wfile.write(png)
                return

            if path.startswith("/api/avatar/"):
                pid = unquote(path[len("/api/avatar/") :]).strip("/")
                if not pid.isdigit():
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid pid")
                    return
                qs = parse_qs(urlparse(self.path).query)
                prefer_live = (qs.get("live") or ["0"])[0] == "1"
                item = ctrl.engine.get_catalog_item(ctrl.game_root, pid)
                png: Optional[bytes] = None
                if item is not None:
                    ak = item.get("avatar_kind", "")
                    if ak == "model_thumb":
                        png = ctrl.engine.get_pet_thumb_png(ctrl.game_root, pid, prefer_live=prefer_live)
                    elif ak in ("head", "head_real"):
                        head_pid = str(item.get("avatar_src") or "").rstrip("/").split("/")[-1]
                        if head_pid.isdigit():
                            png = ctrl.engine.get_head_png(ctrl.game_root, head_pid, prefer_live=prefer_live)
                else:
                    png = ctrl.engine.get_head_png(ctrl.game_root, pid, prefer_live=prefer_live)
                    if not png:
                        png = ctrl.engine.get_pet_thumb_png(ctrl.game_root, pid, prefer_live=prefer_live)
                if not png:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png)))
                self.send_header("Cache-Control", "no-store" if prefer_live else "public, max-age=3600")
                self.end_headers()
                self.wfile.write(png)
                return

            if path.startswith("/api/pet_thumb/"):
                pid = unquote(path[len("/api/pet_thumb/") :]).strip("/")
                if not pid.isdigit():
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid pid")
                    return
                qs = parse_qs(urlparse(self.path).query)
                prefer_live = (qs.get("live") or ["0"])[0] == "1"
                prefer_orig = (qs.get("orig") or ["0"])[0] == "1"
                try:
                    req_size = int((qs.get("size") or ["200"])[0])
                except ValueError:
                    req_size = 200
                req_size = max(128, min(768, req_size))
                png = ctrl.engine.get_pet_thumb_png(
                    ctrl.game_root,
                    pid,
                    prefer_live=prefer_live,
                    prefer_orig=prefer_orig,
                    size=req_size,
                )
                if not png:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png)))
                self.send_header("Cache-Control", "no-store" if (prefer_live or prefer_orig) else "public, max-age=3600")
                self.end_headers()
                self.wfile.write(png)
                return

            if path.startswith("/api/head/"):
                pid = unquote(path[len("/api/head/") :]).strip("/")
                if not pid.isdigit():
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid pid")
                    return
                qs = parse_qs(urlparse(self.path).query)
                prefer_live = (qs.get("live") or ["0"])[0] == "1"
                fallback_thumb = (qs.get("fallback") or [""])[0] == "thumb"
                png = ctrl.engine.get_head_png(ctrl.game_root, pid, prefer_live=prefer_live)
                if not png and fallback_thumb:
                    png = ctrl.engine.get_pet_thumb_png(ctrl.game_root, pid, prefer_live=prefer_live)
                if not png and fallback_thumb:
                    pid_i = int(pid)
                    if 5001 <= pid_i <= 6000:
                        png = ctrl.engine.get_head_png(ctrl.game_root, str(pid_i + 10000), prefer_live=prefer_live)
                if not png:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png)))
                self.send_header("Cache-Control", "no-store" if prefer_live else "public, max-age=3600")
                self.end_headers()
                self.wfile.write(png)
                return

            self.send_response(HTTPStatus.NOT_FOUND)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Not Found")

        def do_POST(self) -> None:
            path = self.path.split("?", 1)[0]
            if not path.startswith("/api/"):
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not Found"})
                return

            tok = self.headers.get("X-Studio-Token", "")
            if not secrets.compare_digest(tok, ctrl.token):
                self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "会话令牌无效"})
                return

            method = path[len("/api/") :].strip("/")
            length = int(self.headers.get("Content-Length", "0") or 0)

            # Fast raw-binary streaming upload endpoint (supports drag-and-drop & cropped PNGs up to 512MB)
            if method == "upload_temp_file":
                if length <= 0 or length > 512 * 1024 * 1024:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "上传文件大小无效（支持 1B ~ 512MB）"})
                    return
                raw_fn = unquote(self.headers.get("X-Filename", "upload.bin") or "upload.bin")
                base_fn = os.path.basename(raw_fn).strip() or "upload.bin"
                safe_fn = "".join(ch if ch not in '<>:"/\\|?*\x00' else "_" for ch in base_fn)[:120]
                if not safe_fn or safe_fn in (".", ".."):
                    safe_fn = "upload.bin"
                tmp_dir = os.path.join(ctrl.engine.data_root, "temp_uploads")
                os.makedirs(tmp_dir, exist_ok=True)
                # Opportunistically clean files older than 48h
                now_ts = time.time()
                try:
                    for old_n in os.listdir(tmp_dir):
                        old_p = os.path.join(tmp_dir, old_n)
                        if os.path.isfile(old_p) and (now_ts - os.path.getmtime(old_p)) > 172800:
                            try:
                                os.remove(old_p)
                            except OSError:
                                pass
                except OSError:
                    pass
                out_name = f"{int(now_ts)}_{secrets.token_hex(4)}_{safe_fn}"
                out_fp = os.path.join(tmp_dir, out_name)
                try:
                    rem = length
                    with open(out_fp, "wb") as fout:
                        while rem > 0:
                            chunk = self.rfile.read(min(65536, rem))
                            if not chunk:
                                break
                            fout.write(chunk)
                            rem -= len(chunk)
                    info = ctrl._register_staged_preview(out_fp)
                    info["orig_name"] = base_fn
                    self._send_json(HTTPStatus.OK, {"ok": True, "result": info})
                except Exception as e:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": f"保存上传文件失败：{e}"})
                return

            raw_body = self.rfile.read(length) if length > 0 else b"{}"
            try:
                payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                if not isinstance(payload, dict):
                    payload = {}
            except Exception:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "无效的 JSON 请求体"})
                return

            try:
                res = ctrl.dispatch(method, payload)
                self._send_json(HTTPStatus.OK, {"ok": True, "result": res})
            except KeyError as e:
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": str(e)})
            except (
                se.SkinEngineError,
                me.ModesEngineError,
                ss.SumoStudioError,
                lhs.LittleHeroStudioError,
                swfc.SwfCompilerError,
                cswf.CommunitySwfError,
                sfx.SkillFxError,
                spv.SeerPlanVideoError,
                app_upd.UpdaterError,
                mms.MintmarkError,
                mus.MediaUiError,
                pas.ProfileArtError,
                brs.BattleResultStudioError,
                prof_m.ProfileManagerError,
                bi.BatchImportError,
                ads.AvatarDressupError,
                aip.AIProviderError,
                atools.AgentToolError,
                ar.AssetRadarError,
            ) as e:
                ctrl.log(f"[错误] {e}")
                self._send_json(HTTPStatus.OK, {"ok": False, "error": str(e)})
            except Exception as e:
                ctrl.log(f"[异常] {type(e).__name__}: {e}")
                traceback.print_exc()
                self._send_json(HTTPStatus.OK, {"ok": False, "error": f"{type(e).__name__}: {e}"})

    server = ThreadingHTTPServer((host, port), Handler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    actual_port = server.server_address[1]
    return server, f"http://{host}:{actual_port}/"
