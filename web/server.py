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
import threading
import traceback
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

from core import anim_preview as anim_p
from core import atlas_parts as ap
from core import builtin_skins as bskins
from core import game_env as ge
from core import skin_engine as se


class StudioController:
    """Thread-safe controller bridging local HTTP UI and SkinEngine."""

    def __init__(self, data_root: Optional[str] = None, game_root_override: Optional[str] = None):
        self.engine = se.SkinEngine(data_root=data_root)
        self.token = secrets.token_urlsafe(24)
        self.window = None  # optional pywebview window
        self._busy_lock = threading.Lock()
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
        # Group active swaps by target_pid for clean display
        grouped: Dict[str, Dict[str, Any]] = {}
        for r in active_swaps:
            pid = str(r.get("target_pid"))
            g = grouped.setdefault(
                pid,
                {
                    "target_pid": pid,
                    "skin_pid": r.get("skin_pid"),
                    "kind": r.get("kind", "swap"),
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
        if valid:
            try:
                cat = self.engine.get_monster_catalog(self.game_root)
                catalog_count = len(cat)
                name_map = {x["id"]: x["name"] for x in cat}
            except Exception:
                pass

        active_list = []
        for pid, info in sorted(grouped.items(), key=lambda kv: kv[1]["time"], reverse=True):
            info["target_name"] = name_map.get(pid, f"#{pid}")
            sk = str(info.get("skin_pid", ""))
            info["skin_name"] = name_map.get(sk, sk) if sk.isdigit() else sk
            active_list.append(info)

        return {
            "app_name": "SeerSkin Studio",
            "version": "1.0.0",
            "game_root": self.game_root,
            "game_root_valid": valid,
            "game_running": running or "",
            "catalog_count": catalog_count,
            "active_swaps": active_list,
            "active_record_count": len(active_swaps),
            "presets": self.engine.load_presets(),
            "swap_plan": self.engine.load_swap_plan(),
            "theme": self._config.get("theme", "dark"),
            "data_root": self.engine.data_root,
        }

    # ------------------------------------------------------------------
    # API methods
    # ------------------------------------------------------------------
    def api_state(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return self.get_state()

    def api_logs(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self.poll_logs(int(payload.get("since", 0) or 0))

    def api_catalog(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not ge.is_valid_game_root(self.game_root):
            return {"total": 0, "items": []}
        q = str(payload.get("query", "")).strip().lower()
        filt = str(payload.get("filter", "all")).strip()  # all | cached | skin | transform
        limit = min(max(int(payload.get("limit", 80) or 80), 10), 300)
        offset = max(int(payload.get("offset", 0) or 0), 0)

        items = self.engine.get_monster_catalog(self.game_root, force_refresh=bool(payload.get("refresh")))
        out = []
        for it in items:
            if filt == "cached" and not it["has_model"]:
                continue
            elif filt == "skin" and not it["is_skin_range"]:
                continue
            elif filt == "transform" and not it["transform"]:
                continue
            if q:
                if q not in it["id"] and q not in it["name"].lower():
                    continue
            out.append(it)
        return {"total": len(out), "items": out[offset : offset + limit]}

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

    def api_swap(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        target_pid = payload.get("target_pid")
        skin_pid = payload.get("skin_pid")
        head_target = payload.get("head_target") or None
        sync_head = bool(payload.get("sync_head", True))
        pair_transform = bool(payload.get("pair_transform", False))
        target_transform_pid = str(payload.get("target_transform_pid", "")).strip()
        skin_transform_pid = str(payload.get("skin_transform_pid", "")).strip()

        items = [(target_pid, skin_pid, head_target)]
        if pair_transform and target_transform_pid and skin_transform_pid:
            items.append((target_transform_pid, skin_transform_pid, target_transform_pid))

        return self._run_exclusive(
            lambda: {
                "result": self.engine.swap_batch(
                    self.game_root,
                    items,
                    sync_head=sync_head,
                    log=self.log,
                ),
                "state": self.get_state(),
            }
        )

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
        return anim_p.extract_pet_animation_data(self.game_root, pid)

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
        return self._run_exclusive(
            lambda: {
                "result": self.engine.restore(self.game_root, log=self.log),
                "state": self.get_state(),
            }
        )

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

    def api_reapply_plan(self, _payload: Dict[str, Any]) -> Dict[str, Any]:
        return self._run_exclusive(
            lambda: {
                "result": self.engine.reapply_swap_plan(self.game_root, log=self.log),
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

            if path in ("/static/icon.png", "/favicon.ico", "/static/notice_banner.jpg"):
                if path == "/favicon.ico":
                    fname, ct_type = "icon.ico", "image/x-icon"
                elif path == "/static/notice_banner.jpg":
                    fname, ct_type = "notice_banner.jpg", "image/jpeg"
                else:
                    fname, ct_type = "icon.png", "image/png"
                fp = os.path.join(ge.resource_root(), "web", "static", fname)
                if os.path.isfile(fp):
                    with open(fp, "rb") as f:
                        data = f.read()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", ct_type)
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "public, max-age=3600")
                    self.end_headers()
                    self.wfile.write(data)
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

            if path.startswith("/api/pet_atlas/"):
                pid_s = unquote(path[len("/api/pet_atlas/") :]).strip("/")
                if not pid_s.isdigit():
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid pid")
                    return
                qs = parse_qs(urlparse(self.path).query)
                mode = (qs.get("mode") or ["live"])[0]
                skin_id = (qs.get("skin_id") or [""])[0]
                try:
                    if mode == "builtin" and skin_id:
                        png_bytes, scale = bskins.render_builtin_atlas_png_bytes(
                            ctrl.game_root, ctrl.engine.data_root, skin_id, max_dim=2048
                        )
                    else:
                        png_bytes, scale = anim_p.render_pet_atlas_png_bytes(
                            ctrl.game_root, ctrl.engine.data_root, pid_s, mode=mode, max_dim=2048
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

            if path.startswith("/api/head/"):
                pid = unquote(path[len("/api/head/") :]).strip("/")
                if not pid.isdigit():
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid pid")
                    return
                prefer_live = "live=1" in self.path
                png = ctrl.engine.get_head_png(ctrl.game_root, pid, prefer_live=prefer_live)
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
            except se.SkinEngineError as e:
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
