"""Battle Result Custom Layout & Transparent Overlay Studio (P5R-style 6-slot WYSIWYG editor).

Modifies `DefaultPackage/game_ui_battleresultpanel` (`BattleResultPVE.prefab`,
`BattleResultPVE_Openwin.anim`, `sactx-0`, `pass_di` Sprite & `SpriteAtlas`):
  1. Freely positions, resizes, rotates, z-orders, and scales each of the 6 battle result
     pet slots (`~petItem` .. `~petItem_5`) in BattleResultPVE's 1136x640 reference space.
  2. Shifts `BattleResultPVE_Openwin.anim` slide-in X curves to match each slot's new target X
     so the winning animation keeps its sleek staggered slide-in and lands exactly on target.
  3. Injects an optional full-screen transparent foreground PNG overlay (e.g., P5R All-Out Attack
     cutout frame / comic panel frame) above the 6 pet portraits and below victory/defeat text
     and interactive buttons (`m_RaycastTarget = 0`), by extending `sactx-0` (2048x2048 -> 2048x4096
     bottom-preserving RGBA32) and redirecting `pass_di` in the SpriteAtlas — ZERO new Unity
     objects added and ZERO breakage to existing atlas sprites!
  4. Supports toggling original slot dark grid, top/bottom vignette, and Lv.100/exp stats.
  5. Exports & imports shareable `.zip` templates and guarantees 100% byte-exact restore.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import re
import struct
import threading
import time
import zipfile
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image
import UnityPy

from . import game_env as ge
from . import ui_atlas_patcher as uap
from . import yoo_manifest as ym

DEF_PKG = "DefaultPackage"
RESULT_BUNDLE = "game_ui_battleresultpanel"
CANVAS_W = 1136.0
CANVAS_H = 640.0
OVERLAY_W = 1920
OVERLAY_H = 1080
OVERLAY_Y_UNITY = 2048  # Placed above original 2048x2048 sactx-0 content (y=0 at bottom in Unity)

# Verified exact Unity constants from BattleResultPVE.prefab
GRPRIGHT_POS_X = 369.0491943359375
GRPRIGHT_SD_X = -738.098876953125
ORIG_SLOT_NAMES = ["~petItem", "~petItem_1", "~petItem_2", "~petItem_3", "~petItem_4", "~petItem_5"]
ORIG_SLOT_XS = [60.5, 183.5, 306.5, 429.5, 552.5, 675.5]
BUILTIN_OVERLAY_PREFIX = "builtin://"


def resolve_overlay_path(raw_path: str) -> str:
    """Resolve `builtin://<name>` inside web/static/presets (works in dev & frozen EXE)."""
    p = str(raw_path or "").strip()
    if not p:
        return ""
    if p.startswith(BUILTIN_OVERLAY_PREFIX):
        fname = os.path.basename(p[len(BUILTIN_OVERLAY_PREFIX) :]).strip()
        if not fname or fname in (".", ".."):
            return ""
        cand = os.path.join(ge.resource_root(), "web", "static", "presets", fname)
        return cand if os.path.isfile(cand) else ""
    return p

LogFn = Callable[[str], None]
_LOCK = threading.RLock()


class BattleResultStudioError(RuntimeError):
    """Domain error for battle result layout studio."""


def _now_str() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _state_path(data_root: str) -> str:
    return os.path.join(data_root, "battle_result_state.json")


def load_battle_result_state(data_root: str) -> Dict[str, Any]:
    st = ge.read_json(_state_path(data_root), {})
    if not isinstance(st, dict):
        st = {}
    st.setdefault("active", False)
    st.setdefault("layout", default_layout())
    st.setdefault("orig_bundle", {})
    st.setdefault("updated_at", "")
    return st


def save_battle_result_state(data_root: str, st: Dict[str, Any]) -> None:
    ge.atomic_write_json(_state_path(data_root), st)


def default_layout() -> Dict[str, Any]:
    """Official 6-column vertical layout in 1136x640 top-left canvas coordinates."""
    slots = []
    for i, cx in enumerate(ORIG_SLOT_XS):
        slots.append(
            {
                "index": i,
                "x": cx,
                "y": 320.0,
                "w": 121.0,
                "h": 640.0,
                "rot": 0.0,
                "pet_scale": 1.0,
                "pet_ox": 0.0,
                "pet_oy": 0.0,
                "upright_pet": True,
                "z_order": i,
                "visible": True,
            }
        )
    return {
        "name": "官方原版 6 竖条",
        "canvas_w": CANVAS_W,
        "canvas_h": CANVAS_H,
        "slots": slots,
        "overlay_png_path": "",
        "overlay_fit": "stretch",
        "hide_slot_bg": False,
        "hide_slot_vignette": False,
        "hide_slot_stats": False,
        "hide_right_shade": False,
        "preview_pids": ["4903", "4147", "4911", "3711", "4422", "4429"],
    }


def get_builtin_presets() -> List[Dict[str, Any]]:
    """Built-in layout presets: 5 self-contained 1080p transparent-frame themes + 3 frameless starter grids."""
    base_pids = ["4903", "4147", "4911", "3711", "4422", "4429"]

    def _make_slots(rows: List[Tuple[float, float, float, float, float, float, float]]) -> List[Dict[str, Any]]:
        out = []
        for i, (cx, cy, cw, ch, rot, sc, oy) in enumerate(rows):
            out.append(
                {
                    "index": i,
                    "x": cx,
                    "y": cy,
                    "w": cw,
                    "h": ch,
                    "rot": rot,
                    "pet_scale": sc,
                    "pet_ox": 0.0,
                    "pet_oy": oy,
                    "upright_pet": True,
                    "z_order": i,
                    "visible": True,
                }
            )
        return out

    p_p5r6 = {
        "id": "p5r_6panel",
        "name": "💥 P5R 总攻击六格",
        "short_tag": "红黑裂框",
        "desc": "内置 1920×1080 真透明 P5R 红黑错位六格前景框 + 精确零穿帮 -15° 六槽摆位，开箱即用！",
        "canvas_w": CANVAS_W,
        "canvas_h": CANVAS_H,
        "slots": _make_slots(
            [
                (84.1, 186.5, 242.3, 369.0, -15.0, 1.04, 18.0),
                (337.1, 140.4, 249.8, 326.9, -15.0, 1.04, 26.0),
                (635.1, 96.6, 328.2, 257.3, -15.0, 1.02, 48.0),
                (104.4, 523.3, 227.4, 271.9, -15.0, 1.04, 22.0),
                (340.8, 492.5, 224.8, 334.8, -15.0, 1.04, 24.0),
                (634.8, 441.1, 349.3, 387.7, -15.0, 1.05, 12.0),
            ]
        ),
        "overlay_png_path": f"{BUILTIN_OVERLAY_PREFIX}p5r_6panel_frame.png",
        "overlay_fit": "stretch",
        "hide_slot_bg": True,
        "hide_slot_vignette": True,
        "hide_slot_stats": True,
        "hide_right_shade": False,
        "preview_pids": base_pids,
    }

    p_p5r_burst = {
        "id": "p5r_burst",
        "name": "🔥 P5R 爆裂王牌",
        "short_tag": "大主格+集中线",
        "desc": "1 号位通高大主格 + 5 格极速斜切分镜，叠加右侧漫画集中线与 ALL-OUT 红黑饰带！",
        "canvas_w": CANVAS_W,
        "canvas_h": CANVAS_H,
        "slots": _make_slots(
            [
                (98.5, 335.2, 294.8, 663.3, -13.0, 1.04, 12.0),
                (344.8, 145.4, 249.4, 325.6, -13.0, 1.04, 26.0),
                (638.8, 108.3, 318.9, 265.5, -13.0, 1.02, 44.0),
                (369.1, 483.8, 144.4, 323.6, -13.0, 1.05, 20.0),
                (519.0, 466.3, 134.4, 357.1, -13.0, 1.05, 20.0),
                (693.4, 434.2, 198.7, 372.8, -13.0, 1.05, 14.0),
            ]
        ),
        "overlay_png_path": f"{BUILTIN_OVERLAY_PREFIX}p5r_burst_frame.png",
        "overlay_fit": "stretch",
        "hide_slot_bg": True,
        "hide_slot_vignette": True,
        "hide_slot_stats": True,
        "hide_right_shade": False,
        "preview_pids": base_pids,
    }

    p_ace = {
        "id": "ace_magazine",
        "name": "🏆 王牌 C 位杂志",
        "short_tag": "高定黑金封面",
        "desc": "1 号位占左侧半屏竖幅 MVP 特写 + 2~6 号位 2+3 胶片副画幅，香槟金极细双线高定杂志封面！",
        "canvas_w": CANVAS_W,
        "canvas_h": CANVAS_H,
        "slots": _make_slots(
            [
                (180.0, 321.0, 320.0, 562.0, 0.0, 1.02, 18.0),
                (443.0, 179.0, 182.0, 278.0, 0.0, 1.05, 26.0),
                (635.0, 179.0, 182.0, 278.0, 0.0, 1.05, 28.0),
                (412.0, 466.0, 120.0, 272.0, 0.0, 1.04, 10.0),
                (539.0, 466.0, 120.0, 272.0, 0.0, 1.04, 12.0),
                (666.0, 466.0, 120.0, 272.0, 0.0, 1.04, 10.0),
            ]
        ),
        "overlay_png_path": f"{BUILTIN_OVERLAY_PREFIX}ace_magazine_frame.png",
        "overlay_fit": "stretch",
        "hide_slot_bg": True,
        "hide_slot_vignette": True,
        "hide_slot_stats": True,
        "hide_right_shade": False,
        "preview_pids": base_pids,
    }

    p_hud = {
        "id": "cyber_hud",
        "name": "🌌 赛尔舰桥 HUD",
        "short_tag": "青金科幻终端",
        "desc": "6 格切角战术监测窗（UNIT-01~06）+ 扫描线与星舰标尺，最贴合赛尔号本家科幻世界观！",
        "canvas_w": CANVAS_W,
        "canvas_h": CANVAS_H,
        "slots": _make_slots(
            [
                (133.0, 189.0, 226.0, 274.0, 0.0, 1.05, 20.0),
                (371.0, 177.0, 226.0, 274.0, 0.0, 1.05, 24.0),
                (609.0, 189.0, 226.0, 274.0, 0.0, 1.05, 24.0),
                (133.0, 477.0, 226.0, 266.0, 0.0, 1.05, 18.0),
                (371.0, 465.0, 226.0, 266.0, 0.0, 1.05, 20.0),
                (609.0, 477.0, 226.0, 266.0, 0.0, 1.05, 14.0),
            ]
        ),
        "overlay_png_path": f"{BUILTIN_OVERLAY_PREFIX}cyber_hud_frame.png",
        "overlay_fit": "stretch",
        "hide_slot_bg": True,
        "hide_slot_vignette": True,
        "hide_slot_stats": True,
        "hide_right_shade": False,
        "preview_pids": base_pids,
    }

    p_tarot = {
        "id": "tarot_polaroid",
        "name": "🎴 鎏金塔罗拍立得",
        "short_tag": "错落倾角相纸",
        "desc": "6 张不同倾角的奶油金边塔罗拍立得相片（I~VI）错落铺陈在星尘暗绒桌面上，颜值皮肤党必试！",
        "canvas_w": CANVAS_W,
        "canvas_h": CANVAS_H,
        "slots": _make_slots(
            [
                (130.0, 166.0, 174.0, 220.0, -5.0, 1.08, 16.0),
                (364.0, 156.0, 176.0, 224.0, 2.5, 1.08, 22.0),
                (598.0, 168.0, 174.0, 220.0, -4.0, 1.08, 24.0),
                (142.0, 468.0, 174.0, 220.0, 4.5, 1.08, 16.0),
                (376.0, 478.0, 176.0, 224.0, -2.5, 1.08, 18.0),
                (608.0, 466.0, 174.0, 220.0, 5.0, 1.08, 12.0),
            ]
        ),
        "overlay_png_path": f"{BUILTIN_OVERLAY_PREFIX}tarot_polaroid_frame.png",
        "overlay_fit": "stretch",
        "hide_slot_bg": True,
        "hide_slot_vignette": True,
        "hide_slot_stats": True,
        "hide_right_shade": False,
        "preview_pids": base_pids,
    }

    p_def = default_layout()
    p_def["id"] = "default"
    p_def["short_tag"] = "无框底板"
    p_def["desc"] = "官方默认左侧 6 根等宽竖条，适合微调位置或叠加自己的透明边框。"

    p_p5r = {
        "id": "p5r_slash",
        "name": "⚔️ 斜切 6 连条",
        "short_tag": "无框底板",
        "desc": "6 个出战位以 -10.5° 错落斜切，适合叠加自制斜切条透明框。",
        "canvas_w": CANVAS_W,
        "canvas_h": CANVAS_H,
        "slots": _make_slots(
            [
                (95.0, 308.0, 128.0, 610.0, -10.5, 1.15, 10.0),
                (218.0, 332.0, 128.0, 610.0, -10.5, 1.15, 10.0),
                (341.0, 304.0, 128.0, 610.0, -10.5, 1.15, 10.0),
                (464.0, 334.0, 128.0, 610.0, -10.5, 1.15, 10.0),
                (587.0, 308.0, 128.0, 610.0, -10.5, 1.15, 10.0),
                (710.0, 330.0, 128.0, 610.0, -10.5, 1.15, 10.0),
            ]
        ),
        "overlay_png_path": "",
        "overlay_fit": "stretch",
        "hide_slot_bg": True,
        "hide_slot_vignette": True,
        "hide_slot_stats": False,
        "hide_right_shade": False,
        "preview_pids": base_pids,
    }

    p_comic = {
        "id": "comic_2x3",
        "name": "🎞️ 漫画 2×3 六宫格",
        "short_tag": "无框底板",
        "desc": "上 3 下 3 略带倾斜的日漫六宫格排版，适合搭配自绘六格漫画边框 PNG！",
        "canvas_w": CANVAS_W,
        "canvas_h": CANVAS_H,
        "slots": _make_slots(
            [
                (145.0, 175.0, 235.0, 295.0, -3.5, 1.15, 0.0),
                (395.0, 170.0, 235.0, 295.0, 2.0, 1.15, 0.0),
                (645.0, 175.0, 235.0, 295.0, -2.0, 1.15, 0.0),
                (165.0, 475.0, 235.0, 295.0, 2.5, 1.15, 0.0),
                (415.0, 480.0, 235.0, 295.0, -2.5, 1.15, 0.0),
                (665.0, 475.0, 235.0, 295.0, 3.0, 1.15, 0.0),
            ]
        ),
        "overlay_png_path": "",
        "overlay_fit": "stretch",
        "hide_slot_bg": True,
        "hide_slot_vignette": True,
        "hide_slot_stats": True,
        "hide_right_shade": False,
        "preview_pids": base_pids,
    }
    return [p_p5r6, p_p5r_burst, p_ace, p_hud, p_tarot, p_def, p_p5r, p_comic]


def _normalize_layout(raw: Dict[str, Any]) -> Dict[str, Any]:
    base = default_layout()
    if not isinstance(raw, dict):
        return base
    out = dict(base)
    out["name"] = str(raw.get("name") or base["name"]).strip()[:60]
    out["overlay_png_path"] = str(raw.get("overlay_png_path") or "").strip()
    fit = str(raw.get("overlay_fit") or "stretch").strip().lower()
    out["overlay_fit"] = fit if fit in ("stretch", "cover", "contain") else "stretch"
    out["hide_slot_bg"] = bool(raw.get("hide_slot_bg", False))
    out["hide_slot_vignette"] = bool(raw.get("hide_slot_vignette", False))
    out["hide_slot_stats"] = bool(raw.get("hide_slot_stats", False))
    out["hide_right_shade"] = bool(raw.get("hide_right_shade", False))

    pids = raw.get("preview_pids")
    if isinstance(pids, list) and len(pids) == 6:
        out["preview_pids"] = [str(x or "").strip() for x in pids]

    raw_slots = raw.get("slots")
    if isinstance(raw_slots, list) and len(raw_slots) >= 6:
        slots = []
        for i in range(6):
            s = raw_slots[i] if isinstance(raw_slots[i], dict) else {}
            d0 = base["slots"][i]
            slots.append(
                {
                    "index": i,
                    "x": max(-300.0, min(1500.0, float(s.get("x", d0["x"])))),
                    "y": max(-300.0, min(950.0, float(s.get("y", d0["y"])))),
                    "w": max(20.0, min(1200.0, float(s.get("w", d0["w"])))),
                    "h": max(20.0, min(900.0, float(s.get("h", d0["h"])))),
                    "rot": max(-180.0, min(180.0, float(s.get("rot", 0.0)))),
                    "pet_scale": max(0.2, min(4.0, float(s.get("pet_scale", 1.0)))),
                    "pet_ox": max(-400.0, min(400.0, float(s.get("pet_ox", 0.0)))),
                    "pet_oy": max(-400.0, min(400.0, float(s.get("pet_oy", 0.0)))),
                    "upright_pet": bool(s.get("upright_pet", True)),
                    "z_order": int(s.get("z_order", i)),
                    "visible": bool(s.get("visible", True)),
                }
            )
        out["slots"] = slots
    return out


def _ensure_game_writable(game_root: str) -> str:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise BattleResultStudioError("请先在设置页选择有效的赛尔号游戏目录")
    proc = ge.detect_running_game_process()
    if proc:
        raise BattleResultStudioError(f"检测到赛尔号客户端正在运行 ({proc})，请先关闭游戏后再写入修改")
    return norm


def _ensure_orig_result_bundle(
    game_root: str, data_root: str, st: Dict[str, Any]
) -> Tuple[bytes, ym.BundleRecord]:
    _, _, _, _, dm = ym.load_package_manifest(game_root, DEF_PKG)
    _, def_cdir = ym.package_dirs(game_root, DEF_PKG)
    b = dm.bundle_by_name.get(RESULT_BUNDLE)
    if not b:
        raise BattleResultStudioError(f"未在 DefaultPackage 清单中找到 {RESULT_BUNDLE}")
    ob = st.get("orig_bundle") or {}
    if not ob.get("orig_fhash"):
        ob = {
            "pkg": DEF_PKG,
            "bundle_name": RESULT_BUNDLE,
            "orig_fhash": b.fhash,
            "orig_fcrc": b.fcrc,
            "orig_fsize": int(b.fsize),
        }
        st["orig_bundle"] = ob
    orig_fhash = ob["orig_fhash"]
    bak_dir = os.path.join(data_root, "backup", "battle_result_orig")
    os.makedirs(bak_dir, exist_ok=True)
    bak_fp = os.path.join(bak_dir, f"{RESULT_BUNDLE}_{orig_fhash}.bundle")
    if os.path.isfile(bak_fp):
        with open(bak_fp, "rb") as f:
            return f.read(), b
    _, dp, _ = ym.bundle_cache_paths(def_cdir, orig_fhash)
    if not os.path.isfile(dp):
        _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        raise BattleResultStudioError("战斗结算资源包尚未缓存到本地，请先在游戏内完成 1 场战斗后再试")
    with open(dp, "rb") as f:
        raw = f.read()
    ge.atomic_write_bytes(bak_fp, raw)
    return raw, b


def _store_overlay_png(data_root: str, png_bytes: bytes) -> str:
    d = os.path.join(data_root, "backup", "battle_result_overlays")
    os.makedirs(d, exist_ok=True)
    h = hashlib.sha256(png_bytes).hexdigest()[:14]
    fp = os.path.join(d, f"overlay_{h}.png")
    if not os.path.isfile(fp):
        ge.atomic_write_bytes(fp, png_bytes)
    return fp


def _quat_z(deg_cw: float) -> Dict[str, float]:
    """Convert canvas CW rotation degrees into Unity Z-axis quaternion (CCW is +Z in Unity)."""
    rad = math.radians(-float(deg_cw)) * 0.5
    return {"x": 0.0, "y": 0.0, "z": math.sin(rad), "w": math.cos(rad)}


def _build_sprite_vertex_data_4(w: float, h: float, ppu: float = 100.0) -> bytes:
    """Build Unity 4-vertex full-rect Sprite VertexData (stream0: 4x3f pos, stream1: 4x2f zero)."""
    hw = float(w) / (2.0 * ppu)
    hh = float(h) / (2.0 * ppu)
    pts = [
        (-hw, hh, 0.0),
        (hw, hh, 0.0),
        (-hw, -hh, 0.0),
        (hw, -hh, 0.0),
    ]
    buf = bytearray()
    for x, y, z in pts:
        buf.extend(struct.pack("<fff", x, y, z))
    buf.extend(b"\x00" * 32)  # 4 x (u,v) zeroed; SpriteAtlas computes UV from uvTransform
    return bytes(buf)


def patch_battle_result_bundle(
    orig_bundle_bytes: bytes,
    layout: Dict[str, Any],
    overlay_png_bytes: Optional[bytes] = None,
) -> bytes:
    """Apply custom 6-slot layout + optional transparent overlay PNG to game_ui_battleresultpanel."""
    lay = _normalize_layout(layout)
    env = UnityPy.load(orig_bundle_bytes)

    by_pid = {o.path_id: o for o in env.objects}
    go_objs: Dict[int, Tuple[Any, Dict[str, Any]]] = {}
    rt_objs: Dict[int, Tuple[Any, Dict[str, Any]]] = {}

    for o in env.objects:
        if o.type.name == "GameObject":
            go_objs[o.path_id] = (o, o.read_typetree())
        elif o.type.name == "RectTransform":
            rt_objs[o.path_id] = (o, o.read_typetree())

    # 1. Locate BattleResultPVE root GameObject
    pve_root_pid = None
    for o in env.objects:
        if o.type.name == "AssetBundle":
            ab = o.read()
            for k, v in ab.m_Container:
                if "battleresultpve.prefab" in k.lower():
                    pve_root_pid = v.asset.path_id
                    break
            if pve_root_pid is not None:
                break
    if pve_root_pid is None or pve_root_pid not in go_objs:
        raise BattleResultStudioError("未能定位 BattleResultPVE.prefab 根节点")

    def _find_rt(go_pid: int) -> Tuple[Any, Dict[str, Any]]:
        for c in go_objs[go_pid][1].get("m_Component", []):
            cp = c["component"]["m_PathID"]
            if cp in rt_objs:
                return rt_objs[cp]
        raise BattleResultStudioError(f"节点 {go_pid} 缺少 RectTransform")

    def _find_child_by_name(parent_rt: Dict[str, Any], name: str) -> Optional[int]:
        for ch in parent_rt.get("m_Children", []):
            crt = rt_objs.get(ch["m_PathID"])
            if crt:
                cg = crt[1]["m_GameObject"]["m_PathID"]
                if go_objs[cg][1].get("m_Name") == name:
                    return cg
        return None

    def _find_image_mb(go_pid: int) -> Optional[Tuple[Any, Dict[str, Any]]]:
        for c in go_objs[go_pid][1].get("m_Component", []):
            co = by_pid.get(c["component"]["m_PathID"])
            if co and co.type.name == "MonoBehaviour":
                try:
                    tr = co.read_typetree()
                    if "m_Sprite" in tr and "m_Color" in tr:
                        return co, tr
                except Exception:
                    pass
        return None

    def _hide_subtree_permanently(root_rt_obj: Any, root_rt: Dict[str, Any]) -> None:
        """Permanently hide a UI subtree even if runtime C#/Lua SetVisible resets root localScale=(1,1,1)."""
        root_rt["m_AnchoredPosition"]["y"] = -9999.0
        root_rt["m_LocalScale"] = {"x": 0.0, "y": 0.0, "z": 0.0}
        root_rt_obj.save_typetree(root_rt)

        stack = list(root_rt.get("m_Children", []))
        while stack:
            ref = stack.pop()
            pair = rt_objs.get(ref["m_PathID"])
            if not pair:
                continue
            c_rt_obj, c_rt = pair
            c_rt["m_LocalScale"] = {"x": 0.0, "y": 0.0, "z": 0.0}
            c_rt_obj.save_typetree(c_rt)
            c_go = c_rt["m_GameObject"]["m_PathID"]
            for comp_ref in go_objs[c_go][1].get("m_Component", []):
                co = by_pid.get(comp_ref["component"]["m_PathID"])
                if not co:
                    continue
                if co.type.name == "MonoBehaviour":
                    try:
                        tr = co.read_typetree()
                        if "m_Color" in tr and isinstance(tr["m_Color"], dict):
                            tr["m_Color"]["a"] = 0.0
                            co.save_typetree(tr)
                    except Exception:
                        pass
                elif co.type.name == "CanvasGroup":
                    try:
                        tr = co.read_typetree()
                        if "m_Alpha" in tr:
                            tr["m_Alpha"] = 0.0
                            co.save_typetree(tr)
                    except Exception:
                        pass
            stack.extend(c_rt.get("m_Children", []))

    _, root_rt = _find_rt(pve_root_pid)
    grp_pet_go = _find_child_by_name(root_rt, "grpPet")
    grp_right_go = _find_child_by_name(root_rt, "grpRight")
    if grp_pet_go is None or grp_right_go is None:
        raise BattleResultStudioError("未在 BattleResultPVE 中找到 grpPet 或 grpRight 节点")

    grp_pet_rt_obj, grp_pet_rt = _find_rt(grp_pet_go)
    _, grp_right_rt = _find_rt(grp_right_go)

    # Ensure grpPet HorizontalLayoutGroup stays disabled so custom positions are respected
    for c in go_objs[grp_pet_go][1].get("m_Component", []):
        co = by_pid.get(c["component"]["m_PathID"])
        if co and co.type.name == "MonoBehaviour":
            try:
                tr = co.read_typetree()
                if "m_Spacing" in tr and "m_ChildAlignment" in tr:
                    tr["m_Enabled"] = 0
                    co.save_typetree(tr)
            except Exception:
                pass

    # Map ~petItem .. ~petItem_5
    slot_go_by_idx: Dict[int, int] = {}
    slot_rt_ref_by_idx: Dict[int, Dict[str, Any]] = {}
    other_pet_children: List[Dict[str, Any]] = []
    for ch in grp_pet_rt.get("m_Children", []):
        crt = rt_objs.get(ch["m_PathID"])
        if not crt:
            other_pet_children.append(ch)
            continue
        cg = crt[1]["m_GameObject"]["m_PathID"]
        nm = go_objs[cg][1].get("m_Name", "")
        if nm in ORIG_SLOT_NAMES:
            idx = ORIG_SLOT_NAMES.index(nm)
            slot_go_by_idx[idx] = cg
            slot_rt_ref_by_idx[idx] = ch
        else:
            other_pet_children.append(ch)

    if len(slot_go_by_idx) != 6:
        raise BattleResultStudioError(f"预期 6 个精灵槽位，实际找到 {len(slot_go_by_idx)} 个")

    # 2. Apply slot transforms, inner pet scaling/counter-rotation, visibility toggles, and z-order
    slots_cfg = lay["slots"]
    slot_target_x: Dict[int, float] = {}
    for s in slots_cfg:
        idx = int(s["index"])
        s_go = slot_go_by_idx[idx]
        s_rt_obj, s_rt = _find_rt(s_go)

        # Unity anchoredPosition relative to grpPet top-left (anchor 0,1): (x, -y)
        cx = float(s["x"])
        cy = float(s["y"])
        cw = float(s["w"])
        ch = float(s["h"])
        rot = float(s["rot"])
        vis = bool(s["visible"])

        slot_target_x[idx] = cx
        s_rt["m_AnchoredPosition"]["x"] = cx
        s_rt["m_AnchoredPosition"]["y"] = -cy
        s_rt["m_SizeDelta"]["x"] = cw
        s_rt["m_SizeDelta"]["y"] = ch
        s_rt["m_LocalRotation"] = _quat_z(rot)
        s_rt["m_LocalScale"] = (
            {"x": 1.0, "y": 1.0, "z": 1.0} if vis else {"x": 0.0, "y": 0.0, "z": 0.0}
        )
        s_rt_obj.save_typetree(s_rt)

        # Configure child nodes inside ~petItem
        for ch_ref in s_rt.get("m_Children", []):
            ch_pair = rt_objs.get(ch_ref["m_PathID"])
            if not ch_pair:
                continue
            ch_rt_obj, ch_rt = ch_pair
            cg = ch_rt["m_GameObject"]["m_PathID"]
            cnm = go_objs[cg][1].get("m_Name", "")

            if cnm in ("imgNull", "imgNotNull"):
                # Resize background card to match slot, or hide via alpha=0
                ch_rt["m_SizeDelta"]["x"] = cw
                ch_rt["m_SizeDelta"]["y"] = ch
                ch_rt_obj.save_typetree(ch_rt)
                if lay["hide_slot_bg"]:
                    imb = _find_image_mb(cg)
                    if imb:
                        imb[1]["m_Color"]["a"] = 0.0
                        imb[0].save_typetree(imb[1])

            elif cnm == "img":
                # Top / bottom dark vignette strips
                ch_rt["m_SizeDelta"]["x"] = cw
                ch_rt_obj.save_typetree(ch_rt)
                if lay["hide_slot_vignette"]:
                    imb = _find_image_mb(cg)
                    if imb:
                        imb[1]["m_Color"]["a"] = 0.0
                        imb[0].save_typetree(imb[1])

            elif cnm == "grpNotNull":
                # Lv.100 / EXP / EV stats bar
                if lay["hide_slot_stats"]:
                    _hide_subtree_permanently(ch_rt_obj, ch_rt)
                else:
                    # Keep near bottom of custom slot box
                    ch_rt["m_AnchoredPosition"]["y"] = -ch * 0.5 + 58.0
                    ch_rt["m_SizeDelta"]["x"] = cw
                    ch_rt_obj.save_typetree(ch_rt)

            elif cnm == "viewport":
                # Inside viewport -> grpPetContainer
                pet_cont_go = _find_child_by_name(ch_rt, "grpPetContainer")
                if pet_cont_go is not None:
                    pc_rt_obj, pc_rt = _find_rt(pet_cont_go)
                    # Center pivot so scaling & counter-rotation pivot cleanly around slot center
                    pc_rt["m_Pivot"] = {"x": 0.5, "y": 0.5}
                    pc_rt["m_AnchoredPosition"]["x"] = float(s["pet_ox"])
                    pc_rt["m_AnchoredPosition"]["y"] = -float(s["pet_oy"])
                    ps = float(s["pet_scale"])
                    pc_rt["m_LocalScale"] = {"x": ps, "y": ps, "z": 1.0}
                    if bool(s["upright_pet"]) and abs(rot) > 1e-3:
                        pc_rt["m_LocalRotation"] = _quat_z(-rot)
                    else:
                        pc_rt["m_LocalRotation"] = {"x": 0.0, "y": 0.0, "z": 0.0, "w": 1.0}
                    pc_rt_obj.save_typetree(pc_rt)

    # Reorder grpPet.m_Children according to z_order (higher z_order renders on top)
    ordered_slots = sorted(slots_cfg, key=lambda s: (int(s["z_order"]), int(s["index"])))
    grp_pet_rt["m_Children"] = [slot_rt_ref_by_idx[int(s["index"])] for s in ordered_slots] + other_pet_children
    grp_pet_rt_obj.save_typetree(grp_pet_rt)

    # 3. Shift BattleResultPVE_Openwin.anim slide-in X curves so slots land on user's exact X!
    for o in env.objects:
        if o.type.name == "AnimationClip":
            d = o.read()
            if d.m_Name == "BattleResultPVE_Openwin":
                tr = o.read_typetree()
                modified_clip = False
                for fc in tr.get("m_FloatCurves") or []:
                    path = str(fc.get("path") or "")
                    attr = str(fc.get("attribute") or "")
                    if attr == "m_AnchoredPosition.x" and path.startswith("grpPet/"):
                        tail = path[len("grpPet/") :]
                        if tail in ORIG_SLOT_NAMES:
                            idx = ORIG_SLOT_NAMES.index(tail)
                            keys = (fc.get("curve") or {}).get("m_Curve") or []
                            if keys:
                                orig_end = float(keys[-1]["value"])
                                delta = float(slot_target_x[idx]) - orig_end
                                for k in keys:
                                    k["value"] = float(k["value"]) + delta
                                modified_clip = True
                if modified_clip:
                    o.save_typetree(tr)
                break

    # 4. Inject full-screen transparent foreground PNG onto grpRight/img (pass_di -> sactx-0 expanded)
    right_img_go = _find_child_by_name(grp_right_rt, "img")
    if right_img_go is not None:
        r_img_rt_obj, r_img_rt = _find_rt(right_img_go)
        r_img_mb = _find_image_mb(right_img_go)

        if overlay_png_bytes:
            # Find pass_di Sprite, SpriteAtlas, and sactx-0 Texture2D
            pass_di_obj = None
            pass_di_tr = None
            atlas_obj = None
            atlas_tr = None
            sactx0_obj = None

            for o in env.objects:
                if o.type.name == "Sprite":
                    tr = o.read_typetree()
                    if tr.get("m_Name") == "pass_di":
                        pass_di_obj, pass_di_tr = o, tr
                elif o.type.name == "SpriteAtlas":
                    atlas_obj = o
                    atlas_tr = o.read_typetree()
                elif o.type.name == "Texture2D":
                    td = o.read()
                    if "sactx-0-" in str(td.m_Name):
                        sactx0_obj = o

            if not (pass_di_obj and atlas_obj and sactx0_obj):
                raise BattleResultStudioError("未能定位结算图集 sactx-0 / pass_di / SpriteAtlas")

            # Expand sactx-0 from 2048x2048 -> 2048x4096 preserving original bottom 2048x2048 pixels
            # (Idempotent even if run against an already-expanded 2048x4096 bundle)
            s0_tex = sactx0_obj.read()
            orig_im = s0_tex.image.convert("RGBA")
            ow, oh = orig_im.size
            if oh >= OVERLAY_Y_UNITY + OVERLAY_H:
                orig_im = orig_im.crop((0, oh - OVERLAY_Y_UNITY, ow, oh))
                ow, oh = orig_im.size
            new_w = max(ow, 2048)
            new_h = max(oh + OVERLAY_H + 64, 4096)
            expanded = Image.new("RGBA", (new_w, new_h), (0, 0, 0, 0))
            # Unity y=0 is bottom -> original (0..oh) sits at PIL y = [new_h - oh .. new_h]
            expanded.paste(orig_im, (0, new_h - oh))

            # Fit user's transparent foreground PNG to 1920x1080 and paste into Unity y=[2048..3128]
            ov_im = uap._fit_rgba_to_box(overlay_png_bytes, OVERLAY_W, OVERLAY_H, mode=lay["overlay_fit"])
            pil_top = new_h - (OVERLAY_Y_UNITY + OVERLAY_H)
            expanded.paste(ov_im, (0, pil_top))
            uap._safe_save_texture2d(s0_tex, expanded)

            # Update SpriteAtlas.m_RenderDataMap entry for pass_di
            pd_rdk = uap._norm_rdk(pass_di_tr.get("m_RenderDataKey"))
            updated_atlas = False
            for k_obj, val in atlas_tr.get("m_RenderDataMap") or []:
                if uap._norm_rdk(k_obj) == pd_rdk:
                    val["texture"] = {"m_FileID": 0, "m_PathID": sactx0_obj.path_id}
                    val["textureRect"] = {
                        "x": 0.0,
                        "y": float(OVERLAY_Y_UNITY),
                        "width": float(OVERLAY_W),
                        "height": float(OVERLAY_H),
                    }
                    val["textureRectOffset"] = {"x": 0.0, "y": 0.0}
                    val["atlasRectOffset"] = {"x": 0.0, "y": float(OVERLAY_Y_UNITY)}
                    val["uvTransform"] = {
                        "x": 100.0,
                        "y": float(OVERLAY_W) * 0.5,
                        "z": 100.0,
                        "w": float(OVERLAY_Y_UNITY) + float(OVERLAY_H) * 0.5,
                    }
                    val["settingsRaw"] = 67  # packed + full rect + no rotation
                    updated_atlas = True
                    break
            if not updated_atlas:
                raise BattleResultStudioError("未能在 SpriteAtlas 中找到 pass_di 映射条目")
            atlas_obj.save_typetree(atlas_tr)

            # Update pass_di Sprite metadata & 4-vertex mesh
            pass_di_tr["m_Rect"] = {"x": 0.0, "y": 0.0, "width": float(OVERLAY_W), "height": float(OVERLAY_H)}
            pass_di_tr["m_Border"] = {"x": 0.0, "y": 0.0, "z": 0.0, "w": 0.0}
            rd = pass_di_tr["m_RD"]
            rd["textureRect"] = {"x": 0.0, "y": 0.0, "width": float(OVERLAY_W), "height": float(OVERLAY_H)}
            rd["uvTransform"] = {
                "x": 100.0,
                "y": float(OVERLAY_W) * 0.5,
                "z": 100.0,
                "w": float(OVERLAY_H) * 0.5,
            }
            rd["m_VertexData"]["m_DataSize"] = _build_sprite_vertex_data_4(OVERLAY_W, OVERLAY_H, 100.0)
            pass_di_obj.save_typetree(pass_di_tr)

            # Stretch grpRight/img across the entire BattleResultPVE full-screen canvas!
            r_img_rt["m_AnchorMin"] = {"x": 0.0, "y": 0.0}
            r_img_rt["m_AnchorMax"] = {"x": 1.0, "y": 1.0}
            r_img_rt["m_Pivot"] = {"x": 0.5, "y": 0.5}
            r_img_rt["m_AnchoredPosition"] = {"x": -GRPRIGHT_POS_X, "y": 0.0}
            r_img_rt["m_SizeDelta"] = {"x": -GRPRIGHT_SD_X, "y": 0.0}
            r_img_rt_obj.save_typetree(r_img_rt)

            if r_img_mb:
                r_img_mb[1]["m_Type"] = 0  # Simple (not Sliced)
                r_img_mb[1]["m_PreserveAspect"] = 0
                r_img_mb[1]["m_Color"] = {"r": 1.0, "g": 1.0, "b": 1.0, "a": 1.0}
                r_img_mb[1]["m_RaycastTarget"] = 0
                r_img_mb[0].save_typetree(r_img_mb[1])
        elif lay["hide_right_shade"] and r_img_mb:
            r_img_mb[1]["m_Color"]["a"] = 0.0
            r_img_mb[0].save_typetree(r_img_mb[1])

    return bytes(env.file.save(packer="lz4"))


def apply_battle_result_layout(
    game_root: str,
    data_root: str,
    layout: Dict[str, Any],
    *,
    overlay_image_path: str = "",
    clear_overlay: bool = False,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Persist custom 6-slot layout + optional transparent overlay PNG into live game."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        st = load_battle_result_state(data_root)
        lay = _normalize_layout(layout)

        # Resolve overlay PNG bytes
        overlay_bytes: Optional[bytes] = None
        if clear_overlay:
            lay["overlay_png_path"] = ""
        else:
            cand_raw = overlay_image_path.strip() or lay.get("overlay_png_path") or ""
            cand_path = resolve_overlay_path(cand_raw)
            if cand_raw:
                if not cand_path or not os.path.isfile(cand_path):
                    raise BattleResultStudioError(f"找不到透明前景图片文件：{cand_raw}")
                try:
                    im = Image.open(cand_path).convert("RGBA")
                    buf = io.BytesIO()
                    im.save(buf, format="PNG")
                    overlay_bytes = buf.getvalue()
                except Exception as e:
                    raise BattleResultStudioError(f"读取透明前景图片失败：{e}") from e
                if cand_raw.startswith(BUILTIN_OVERLAY_PREFIX):
                    lay["overlay_png_path"] = cand_raw
                else:
                    stored_fp = _store_overlay_png(data_root, overlay_bytes)
                    lay["overlay_png_path"] = stored_fp

        orig_bytes, _ = _ensure_orig_result_bundle(norm, data_root, st)
        patched_bytes = patch_battle_result_bundle(orig_bytes, lay, overlay_png_bytes=overlay_bytes)

        # Write cache bundle & patch DefaultPackage manifest
        _, mp, hp, raw_m, parsed = ym.load_package_manifest(norm, DEF_PKG)
        _, def_cdir = ym.package_dirs(norm, DEF_PKG)
        b = parsed.bundle_by_name.get(RESULT_BUNDLE)
        if not b:
            raise BattleResultStudioError(f"清单中找不到 {RESULT_BUNDLE}")
        nfh = ym.compute_md5(patched_bytes)
        nfc = ym.compute_crc32_hex(patched_bytes)
        nfs = len(patched_bytes)
        bdir, dp, ip = ym.bundle_cache_paths(def_cdir, nfh)
        os.makedirs(bdir, exist_ok=True)
        ge.atomic_write_bytes(dp, patched_bytes)
        ge.atomic_write_bytes(ip, ym.build_cache_info_bytes(nfc, nfs))

        new_m = ym.patch_manifest_bytes(raw_m, [(b, nfh, nfc, nfs)])
        ge.atomic_write_bytes(mp, new_m)
        ge.atomic_write_bytes(hp, ym.compute_md5(new_m).encode("ascii"))

        st["active"] = True
        st["layout"] = lay
        st["new_fhash"] = nfh
        st["updated_at"] = _now_str()
        save_battle_result_state(data_root, st)
        ov_msg = " + 全屏透明前景 PNG" if overlay_bytes else ""
        log(f"[战斗结算版式] 已写入自定义 6 槽排版「{lay['name']}」{ov_msg}（{nfs // 1024} KB）")
        return {
            "active": True,
            "name": lay["name"],
            "has_overlay": bool(overlay_bytes),
            "size_bytes": nfs,
            "fhash": nfh,
        }


def restore_battle_result_layout(
    game_root: str, data_root: str, log: LogFn = print
) -> Dict[str, Any]:
    """100% byte-exact restore of game_ui_battleresultpanel & DefaultPackage manifest."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        st = load_battle_result_state(data_root)
        ob = st.get("orig_bundle") or {}
        restored = False
        if ob.get("orig_fhash"):
            ofh = ob["orig_fhash"]
            ofc = ob["orig_fcrc"]
            ofs = int(ob["orig_fsize"])
            _, def_cdir = ym.package_dirs(norm, DEF_PKG)
            _, dp, ip = ym.bundle_cache_paths(def_cdir, ofh)
            if not os.path.isfile(dp):
                bak_fp = os.path.join(data_root, "backup", "battle_result_orig", f"{RESULT_BUNDLE}_{ofh}.bundle")
                if os.path.isfile(bak_fp):
                    with open(bak_fp, "rb") as f:
                        raw = f.read()
                    os.makedirs(os.path.dirname(dp), exist_ok=True)
                    ge.atomic_write_bytes(dp, raw)
                    ge.atomic_write_bytes(ip, ym.build_cache_info_bytes(ofc, ofs))
            _, mp, hp, raw_m, parsed = ym.load_package_manifest(norm, DEF_PKG)
            b = parsed.bundle_by_name.get(RESULT_BUNDLE)
            if b and (b.fhash != ofh or b.fcrc != ofc or b.fsize != ofs):
                new_m = ym.patch_manifest_bytes(raw_m, [(b, ofh, ofc, ofs)])
                ge.atomic_write_bytes(mp, new_m)
                ge.atomic_write_bytes(hp, ym.compute_md5(new_m).encode("ascii"))
                restored = True
        st["active"] = False
        st["orig_bundle"] = {}
        st["new_fhash"] = ""
        st["updated_at"] = _now_str()
        save_battle_result_state(data_root, st)
        log("[战斗结算版式] 已一键还原为官方原版战斗结算界面！")
        return {"restored": restored}


def get_overlay_preview_bytes(data_root: str, override_path: str = "") -> Optional[bytes]:
    st = load_battle_result_state(data_root)
    raw_fp = override_path.strip() or str((st.get("layout") or {}).get("overlay_png_path") or "")
    fp = resolve_overlay_path(raw_fp)
    if fp and os.path.isfile(fp):
        with open(fp, "rb") as f:
            return f.read()
    return None


def export_layout_template_zip(
    data_root: str, layout: Dict[str, Any], log: LogFn = print
) -> Dict[str, Any]:
    """Export shareable .seerskin_result.zip containing layout.json + overlay.png."""
    lay = _normalize_layout(layout)
    out_dir = os.path.join(data_root, "exports", "battle_result_templates")
    os.makedirs(out_dir, exist_ok=True)
    safe_nm = re.sub(r'[<>:"/\\|?*\s]+', "_", lay["name"]).strip("_") or "custom_result"
    zip_path = os.path.join(out_dir, f"{safe_nm}.seerskin_result.zip")

    export_lay = dict(lay)
    ov_path = resolve_overlay_path(str(lay.get("overlay_png_path") or ""))
    has_ov = bool(ov_path and os.path.isfile(ov_path))
    export_lay["overlay_png_path"] = "overlay.png" if has_ov else ""

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("layout.json", json.dumps(export_lay, ensure_ascii=False, indent=2))
        if has_ov:
            zf.write(ov_path, "overlay.png")

    log(f"[战斗结算模板] 已导出分享模板包 -> {zip_path}")
    return {"path": zip_path, "has_overlay": has_ov, "size_bytes": os.path.getsize(zip_path)}


def import_layout_template_zip(
    data_root: str, zip_path: str, log: LogFn = print
) -> Dict[str, Any]:
    """Import shareable .seerskin_result.zip into local workspace layout."""
    if not zip_path or not os.path.isfile(zip_path):
        raise BattleResultStudioError(f"找不到模板压缩包：{zip_path}")
    with zipfile.ZipFile(zip_path, "r") as zf:
        if "layout.json" not in zf.namelist():
            raise BattleResultStudioError("无效的战斗结算模板包：缺少 layout.json")
        raw_lay = json.loads(zf.read("layout.json").decode("utf-8"))
        lay = _normalize_layout(raw_lay)
        if "overlay.png" in zf.namelist():
            ov_bytes = zf.read("overlay.png")
            lay["overlay_png_path"] = _store_overlay_png(data_root, ov_bytes)
        else:
            lay["overlay_png_path"] = ""

    st = load_battle_result_state(data_root)
    st["layout"] = lay
    save_battle_result_state(data_root, st)
    log(f"[战斗结算模板] 已导入模板「{lay['name']}」" + ("（含透明前景 PNG）" if lay["overlay_png_path"] else ""))
    return {"layout": lay}


def inspect_battle_result_live_status(game_root: str, data_root: str) -> Dict[str, Any]:
    """Check whether custom battle result layout is still live in current DefaultPackage manifest."""
    st = load_battle_result_state(data_root)
    if not st.get("active"):
        return {"active": False, "live": True, "reason": "未启用"}
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"active": True, "live": False, "reason": "游戏目录无效"}
    try:
        _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
        _, def_cdir = ym.package_dirs(norm, DEF_PKG)
        b = dm.bundle_by_name.get(RESULT_BUNDLE)
        if not b:
            return {"active": True, "live": False, "reason": "未找到战斗结算包"}
        new_fh = str(st.get("new_fhash") or "")
        orig_fh = str((st.get("orig_bundle") or {}).get("orig_fhash") or "")
        if new_fh:
            if b.fhash != new_fh:
                return {"active": True, "live": False, "reason": "游戏已周更覆盖战斗结算包"}
        elif orig_fh and b.fhash == orig_fh:
            return {"active": True, "live": False, "reason": "战斗结算包已回退官方"}
        _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
        if not os.path.isfile(dp):
            return {"active": True, "live": False, "reason": "本地结算缓存缺失"}
        return {"active": True, "live": True, "reason": "已生效"}
    except Exception as e:
        return {"active": True, "live": False, "reason": str(e)}


def reload_battle_result_if_inactive(
    game_root: str,
    data_root: str,
    *,
    force: bool = False,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Auto-reapply saved custom battle result layout & overlay PNG after weekly update."""
    st = load_battle_result_state(data_root)
    if not st.get("active"):
        return {"reloaded": 0, "failed": []}
    live_info = inspect_battle_result_live_status(game_root, data_root)
    if not force and live_info.get("live", True):
        return {"reloaded": 0, "failed": []}
    try:
        norm = _ensure_game_writable(game_root)
        # If Friday update replaced game_ui_battleresultpanel with a newer official bundle,
        # clear stale orig_bundle so we patch cleanly on top of the new official prefab!
        _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
        b = dm.bundle_by_name.get(RESULT_BUNDLE)
        ob = st.get("orig_bundle") or {}
        if b and b.fhash not in (ob.get("orig_fhash"), st.get("new_fhash")):
            st["orig_bundle"] = {}
            save_battle_result_state(data_root, st)
        lay = st.get("layout") or default_layout()
        apply_battle_result_layout(
            norm,
            data_root,
            lay,
            overlay_image_path=str(lay.get("overlay_png_path") or ""),
            clear_overlay=not bool(lay.get("overlay_png_path")),
            log=log,
        )
        return {"reloaded": 1, "failed": []}
    except Exception as e:
        return {"reloaded": 0, "failed": [f"战斗结算版式: {e}"]}
