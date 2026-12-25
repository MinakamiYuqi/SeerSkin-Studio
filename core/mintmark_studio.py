"""Mintmark (刻印) Studio for SeerSkin Studio:
1. Full offline catalog parsed from ConfigPackage/mintmark.bytes (3,848+ entries)
2. 128x128 Mintmark icon preview, export, official swap & custom PNG replacement
   (`DefaultPackage/defaultpackage_assets_art_ui_assets_countermark_icon_0..7.bundle`)
3. In-place 4-byte rarity / quality tier editing in `ConfigPackage/mintmark.bytes`
   (1=灰白普通 / 2=绿精良 / 3=蓝稀有 / 4=紫史诗 / 5=金传说 / 6=红隐藏)
4. Custom quality frame (`rarity_item_0..6`) & quality tag (`quality_tag_0..3`) patching
   inside `DefaultPackage/art_ui_common` SpriteAtlas
5. Full backup, surgical single-entry restore & 100% byte-exact full restore.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import struct
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import UnityPy
from PIL import Image

from . import game_env as ge
from . import skill_fx_studio as sfx
from . import ui_atlas_patcher as uap
from . import yoo_manifest as ym

CFG_PKG = "ConfigPackage"
DEF_PKG = "DefaultPackage"
COMMON_BUNDLE = "art_ui_common"
ICON_ASSET_PREFIX = "assets/art/ui/assets/countermark/icon/"

LogFn = Callable[[str], None]

_LOCK = threading.RLock()
_MM_CACHE_LOCK = threading.Lock()
_MM_CACHE: Dict[Tuple[str, float], Dict[str, Any]] = {}
_ICON_PNG_CACHE: "OrderedDict[Tuple[str, str, int], bytes]" = OrderedDict()
_ICON_PNG_CACHE_MAX = 400

RARITY_TIERS: List[Dict[str, Any]] = [
    {"value": 5, "label": "金色（传说最高档）", "short": "金·传说", "color": "#f59e0b", "sprite": "rarity_item_5"},
    {"value": 4, "label": "紫色（史诗次高档）", "short": "紫·史诗", "color": "#a855f7", "sprite": "rarity_item_4"},
    {"value": 3, "label": "蓝色（稀有档）", "short": "蓝·稀有", "color": "#3b82f6", "sprite": "rarity_item_3"},
    {"value": 2, "label": "绿色（精良档）", "short": "绿·精良", "color": "#10b981", "sprite": "rarity_item_2"},
    {"value": 1, "label": "灰白（普通基础档）", "short": "灰·普通", "color": "#94a3b8", "sprite": "rarity_item_1"},
    {"value": 6, "label": "绯红（隐藏神框体验）", "short": "红·隐藏", "color": "#ef4444", "sprite": "rarity_item_6"},
    {"value": 0, "label": "默认底框（碎片/无档）", "short": "默认", "color": "#64748b", "sprite": "rarity_item_0"},
]
RARITY_BY_VAL = {r["value"]: r for r in RARITY_TIERS}

QUALITY_FRAME_ITEMS: List[Dict[str, Any]] = [
    {"sprite": "rarity_item_5", "label": "金色底框（传说 · 5档）", "group": "品质底框"},
    {"sprite": "rarity_item_4", "label": "紫色底框（史诗 · 4档）", "group": "品质底框"},
    {"sprite": "rarity_item_3", "label": "蓝色底框（稀有 · 3档）", "group": "品质底框"},
    {"sprite": "rarity_item_2", "label": "绿色底框（精良 · 2档）", "group": "品质底框"},
    {"sprite": "rarity_item_1", "label": "灰白底框（普通 · 1档）", "group": "品质底框"},
    {"sprite": "rarity_item_6", "label": "绯红底框（隐藏 · 6档）", "group": "品质底框"},
    {"sprite": "rarity_item_0", "label": "默认蓝框（0档兜底）", "group": "品质底框"},
    {"sprite": "quality_tag_3", "label": "「传说」角标", "group": "品质角标"},
    {"sprite": "quality_tag_2", "label": "「史诗」角标", "group": "品质角标"},
    {"sprite": "quality_tag_1", "label": "「稀有」角标", "group": "品质角标"},
    {"sprite": "quality_tag_0", "label": "「普通」角标", "group": "品质角标"},
]

TYPE_LABELS = {0: "能力刻印", 1: "技能刻印", 3: "全能刻印", 4: "刻印碎片"}


class MintmarkError(RuntimeError):
    """Raised on mintmark studio errors."""


def _now_str() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _state_path(data_root: str) -> str:
    return os.path.join(data_root, "mintmark_state.json")


def load_mintmark_state(data_root: str) -> Dict[str, Any]:
    st = ge.read_json(_state_path(data_root), {})
    if not isinstance(st, dict):
        st = {}
    st.setdefault("entries", [])
    st.setdefault("orig_bundles", {})
    return st


def save_mintmark_state(data_root: str, st: Dict[str, Any]) -> None:
    ge.atomic_write_json(_state_path(data_root), st)


def _record_orig_bundle(
    st: Dict[str, Any], pkg: str, bname: str, fhash: str, fcrc: str, fsize: int
) -> Dict[str, Any]:
    ob = st.setdefault("orig_bundles", {})
    key = f"{pkg}:{bname}"
    if key not in ob:
        ob[key] = {
            "pkg": pkg,
            "bundle_name": bname,
            "orig_fhash": fhash,
            "orig_fcrc": fcrc,
            "orig_fsize": int(fsize),
        }
    return ob[key]


def _ensure_game_writable(game_root: str) -> str:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise MintmarkError("请先在设置页选择有效的赛尔号游戏目录")
    proc = ge.detect_running_game_process()
    if proc:
        raise MintmarkError(f"检测到赛尔号客户端正在运行 ({proc})，请先关闭游戏后再写入修改")
    return norm


def _cache_mintmark_png(data_root: str, key: str, png_bytes: bytes) -> str:
    cdir = os.path.join(data_root, "backup", "mintmark_cache")
    os.makedirs(cdir, exist_ok=True)
    safe = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in str(key))
    fp = os.path.join(cdir, f"{safe}.png")
    ge.atomic_write_bytes(fp, png_bytes)
    return fp


def _write_cache_bundle(cache_dir: str, data: bytes) -> Tuple[str, str, int]:
    fhash = ym.compute_md5(data)
    fcrc = ym.compute_crc32_hex(data)
    fsize = len(data)
    bdir, dp, ip = ym.bundle_cache_paths(cache_dir, fhash)
    os.makedirs(bdir, exist_ok=True)
    ge.atomic_write_bytes(dp, data)
    ge.atomic_write_bytes(ip, ym.build_cache_info_bytes(fcrc, fsize))
    return fhash, fcrc, fsize


def _clear_icon_cache(mark_id: Optional[int] = None) -> None:
    if mark_id is None:
        _ICON_PNG_CACHE.clear()
        return
    for k in [k for k in _ICON_PNG_CACHE.keys() if k[2] == int(mark_id)]:
        _ICON_PNG_CACHE.pop(k, None)


# ---------------------------------------------------------------------------
# 1. Binary Parser for ConfigPackage/mintmark.bytes (all 3,848+ entries)
# ---------------------------------------------------------------------------
def parse_mintmark_bytes(raw: bytes) -> List[Dict[str, Any]]:
    """Exact binary parser for `ConfigPackage/mintmark.bytes`, capturing exact `rarity_off` for 4-byte patching."""
    if len(raw) < 6 or raw[0] != 1 or raw[1] != 1:
        raise MintmarkError("mintmark.bytes 文件头格式不匹配")
    cnt = struct.unpack_from("<I", raw, 2)[0]
    p = 6

    def r_arr() -> Optional[List[int]]:
        nonlocal p
        if raw[p]:
            p += 1
            n = struct.unpack_from("<i", raw, p)[0]
            p += 4
            vals = list(struct.unpack_from(f"<{n}i", raw, p))
            p += n * 4
            return vals
        p += 1
        return None

    def r_str() -> str:
        nonlocal p
        n = struct.unpack_from("<H", raw, p)[0]
        p += 2
        s = raw[p : p + n].decode("utf-8", "replace")
        p += n
        return s

    items: List[Dict[str, Any]] = []
    for _ in range(cnt):
        base_attr = r_arr()
        arg_arr = r_arr()
        _pre = struct.unpack_from("<i", raw, p)[0]
        p += 4
        name = r_str()
        eff = r_str()
        extra_attr = r_arr()
        max_lvl, _u2, mid, _v0, max_stack = struct.unpack_from("<iiiii", raw, p)
        p += 20
        max_attr = r_arr()
        series_id = struct.unpack_from("<i", raw, p)[0]
        p += 4
        mon_ids = r_arr()
        move_ids = r_arr()
        q_off = p
        level_grade, rarity, _q2, _q3, type_code = struct.unpack_from("<iiiii", raw, p)
        p += 20
        items.append(
            {
                "id": int(mid),
                "name": name,
                "effect": eff,
                "max_level": int(max_lvl),
                "max_stack": int(max_stack),
                "series_id": int(series_id),
                "mon_ids": mon_ids or [],
                "move_ids": move_ids or [],
                "level_grade": int(level_grade),
                "rarity": int(rarity),
                "rarity_off": int(q_off + 4),  # exact 4-byte little-endian int32 offset inside mintmark script!
                "type_code": int(type_code),
                "type_label": TYPE_LABELS.get(int(type_code), "刻印"),
                "base_attr": base_attr or [],
                "max_attr": max_attr or [],
                "extra_attr": extra_attr or [],
            }
        )
    return items


def _load_mintmark_db(game_root: str) -> Dict[str, Any]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise MintmarkError("游戏目录无效")
    _, _, _, _, cm = ym.load_package_manifest(norm, CFG_PKG)
    _, cc = ym.package_dirs(norm, CFG_PKG)
    _, cdp, _ = ym.bundle_cache_paths(cc, cm.bundles[0].fhash)
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, dc = ym.package_dirs(norm, DEF_PKG)
    mtime = (os.path.getmtime(cdp) if os.path.isfile(cdp) else 0.0) + len(dm.assets) * 1e-6
    key = (norm, mtime)
    with _MM_CACHE_LOCK:
        if key in _MM_CACHE:
            return _MM_CACHE[key]

    raw_mm_ta = ym.load_config_textasset_raw(norm, "mintmark")
    if raw_mm_ta is None:
        raise MintmarkError("ConfigPackage 中未找到 mintmark.bytes")
    _, _, mm_raw = sfx._extract_textasset_script(raw_mm_ta)

    items = parse_mintmark_bytes(mm_raw)
    by_id: Dict[int, Dict[str, Any]] = {it["id"]: it for it in items}

    # Map every countermark icon asset path -> bundle name
    icon_bundle_map: Dict[int, str] = {}
    for ap, bid in dm.assets:
        low = ap.lower()
        if low.startswith(ICON_ASSET_PREFIX) and low.endswith(".png"):
            stem = low[len(ICON_ASSET_PREFIX) : -4]
            if stem.isdigit():
                icon_bundle_map[int(stem)] = dm.bundles[bid].name

    for it in items:
        bn = icon_bundle_map.get(it["id"], "")
        it["icon_bundle"] = bn
        if bn and bn in dm.bundle_by_name:
            _, dp, _ = ym.bundle_cache_paths(dc, dm.bundle_by_name[bn].fhash)
            it["icon_cached"] = os.path.isfile(dp)
        else:
            it["icon_cached"] = False

    db = {"items": items, "by_id": by_id, "icon_bundle_map": icon_bundle_map}
    with _MM_CACHE_LOCK:
        _MM_CACHE.clear()
        _MM_CACHE[key] = db
    return db


def list_mintmarks(
    game_root: str,
    data_root: str,
    *,
    query: str = "",
    rarity: Optional[int] = None,
    type_code: Optional[int] = None,
    only_modified: bool = False,
    limit: int = 80,
    offset: int = 0,
) -> Dict[str, Any]:
    """Query local mintmark catalog with rarity/type filters & active modification annotations."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise MintmarkError("请先选择有效的游戏目录")
    db = _load_mintmark_db(norm)
    st = load_mintmark_state(data_root)
    entries = st.get("entries") or []

    mod_icons = {int(e["mark_id"]): e for e in entries if e.get("kind") == "mintmark_icon" and e.get("mark_id")}
    mod_rarities = {int(e["mark_id"]): e for e in entries if e.get("kind") == "mintmark_rarity" and e.get("mark_id")}
    mod_frames = {str(e["sprite"]): e for e in entries if e.get("kind") == "mintmark_frame" and e.get("sprite")}

    # Group same-name + same-type mintmarks so users never miss duplicate IDs (e.g. 航行6000天 #42611 & #45075)
    siblings_by_key: Dict[Tuple[str, int], List[int]] = {}
    for it in db["items"]:
        k = (it["name"], int(it["type_code"]))
        siblings_by_key.setdefault(k, []).append(int(it["id"]))

    q = str(query or "").strip().lower()
    filtered: List[Dict[str, Any]] = []
    # Sort newest/highest-ID first so popular endgame mintmarks appear first by default
    for it in reversed(db["items"]):
        mid = it["id"]
        is_mod = (mid in mod_icons) or (mid in mod_rarities)
        if only_modified and not is_mod:
            continue
        if rarity is not None and int(it["rarity"]) != int(rarity):
            continue
        if type_code is not None and int(it["type_code"]) != int(type_code):
            continue
        if q:
            if q not in str(mid) and q not in it["name"].lower() and q not in it["effect"].lower():
                continue
        rmeta = RARITY_BY_VAL.get(it["rarity"], RARITY_BY_VAL[1])
        sibs = siblings_by_key.get((it["name"], int(it["type_code"])), [mid])
        filtered.append(
            {
                "id": mid,
                "name": it["name"],
                "effect": it["effect"],
                "rarity": it["rarity"],
                "rarity_label": rmeta["short"],
                "rarity_color": rmeta["color"],
                "rarity_sprite": rmeta["sprite"],
                "type_code": it["type_code"],
                "type_label": it["type_label"],
                "has_icon": bool(it["icon_bundle"]),
                "icon_cached": bool(it["icon_cached"]),
                "icon_modified": mid in mod_icons,
                "rarity_modified": mid in mod_rarities,
                "orig_rarity": int(mod_rarities[mid]["orig_rarity"]) if mid in mod_rarities else it["rarity"],
                "sibling_ids": sibs,
            }
        )

    total = len(filtered)
    lim = max(1, min(300, int(limit or 80)))
    off = max(0, int(offset or 0))
    page = filtered[off : off + lim]

    # Rarity distribution summary
    dist: Dict[int, int] = {}
    for it in db["items"]:
        dist[it["rarity"]] = dist.get(it["rarity"], 0) + 1

    frames = [
        {**fr, "modified": fr["sprite"] in mod_frames}
        for fr in QUALITY_FRAME_ITEMS
    ]
    return {
        "total_catalog": len(db["items"]),
        "matched": total,
        "offset": off,
        "limit": lim,
        "items": page,
        "rarity_tiers": RARITY_TIERS,
        "rarity_counts": {str(k): v for k, v in dist.items()},
        "frames": frames,
        "entries": entries,
    }


# ---------------------------------------------------------------------------
# 2. Mintmark Icon Extraction & Replacement (128x128 Texture2D in shared bundle)
# ---------------------------------------------------------------------------
def extract_mintmark_icon_png(game_root: str, mark_id: int, *, data_root: Optional[str] = None) -> bytes:
    """Extract a 128x128 mintmark icon PNG from DefaultPackage countermark_icon_* bundle (3-layer cached)."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise MintmarkError("游戏目录无效")
    mid = int(mark_id)
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, dc = ym.package_dirs(norm, DEF_PKG)
    hit = dm.find_asset(f"Assets/Art/Ui/assets/countermark/icon/{mid}.png")
    if not hit:
        raise MintmarkError(f"未在 DefaultPackage 清单中找到刻印 #{mid} 的图标资源")
    _, b = hit
    _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
    if not os.path.isfile(dp):
        dp = sfx._ensure_cached_bundle_path(norm, DEF_PKG, b.name)
    return uap.extract_sprite_or_texture_png_cached(
        dp,
        b.fhash,
        str(mid),
        data_root=data_root,
        bundle_tag=f"{DEF_PKG}:{b.name}",
        allow_bulk=True,
    )


def replace_mintmark_icon(
    game_root: str,
    data_root: str,
    target_mark_id: int,
    *,
    png_bytes: Optional[bytes] = None,
    source_mark_id: Optional[int] = None,
    extra_mark_ids: Optional[Sequence[int]] = None,
    label: str = "",
    log: LogFn = print,
) -> Dict[str, Any]:
    """Replace one or more mintmarks' icons inside `countermark_icon_N.bundle` (e.g. syncing same-name duplicate IDs)."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        t_id = int(target_mark_id)
        if t_id <= 0:
            raise MintmarkError("请输入有效的目标刻印 ID")
        all_target_ids: List[int] = [t_id]
        for x in extra_mark_ids or []:
            xi = int(x)
            if xi > 0 and xi not in all_target_ids:
                all_target_ids.append(xi)

        db = _load_mintmark_db(norm)
        t_info = db["by_id"].get(t_id)
        t_name = t_info["name"] if t_info else f"刻印#{t_id}"

        ver, dmp, dhp, raw_dm, dm = ym.load_package_manifest(norm, DEF_PKG)
        _, dc = ym.package_dirs(norm, DEF_PKG)
        st = load_mintmark_state(data_root)

        src_desc = label.strip()
        if png_bytes:
            use_png = bytes(png_bytes)
            if not src_desc:
                src_desc = "自定义PNG贴图"
        elif source_mark_id and int(source_mark_id) > 0:
            s_id = int(source_mark_id)
            s_info = db["by_id"].get(s_id)
            s_name = s_info["name"] if s_info else f"刻印#{s_id}"
            s_hit = dm.find_asset(f"Assets/Art/Ui/assets/countermark/icon/{s_id}.png")
            if not s_hit:
                raise MintmarkError(f"未找到来源刻印 #{s_id} ({s_name}) 的图标")
            _, s_bundle = s_hit
            s_orig = (st.get("orig_bundles") or {}).get(f"{DEF_PKG}:{s_bundle.name}")
            s_bak = ge.original_bundle_backup_path(data_root, DEF_PKG, s_orig["orig_fhash"]) if s_orig else ""
            if s_bak and os.path.isfile(s_bak):
                s_read_p = s_bak
            else:
                _, s_dp, _ = ym.bundle_cache_paths(dc, s_bundle.fhash)
                s_read_p = s_dp if os.path.isfile(s_dp) else sfx._ensure_cached_bundle_path(norm, DEF_PKG, s_bundle.name)
            with open(s_read_p, "rb") as f:
                use_png = uap.extract_sprite_or_texture_png(f.read(), str(s_id))
            if not src_desc:
                src_desc = f"#{s_id} {s_name}"
        else:
            raise MintmarkError("请提供自定义图片或选择一枚官方来源刻印")

        # Group targets by owning bundle so shared bundles are packed ONCE!
        by_bundle: Dict[str, Tuple[ym.BundleRecord, List[int]]] = {}
        for mid in all_target_ids:
            hit = dm.find_asset(f"Assets/Art/Ui/assets/countermark/icon/{mid}.png")
            if not hit:
                if mid == t_id:
                    raise MintmarkError(f"DefaultPackage 中未找到刻印 #{t_id} ({t_name}) 的图标")
                continue
            _, b = hit
            by_bundle.setdefault(b.name, (b, []))[1].append(mid)

        patches: List[Tuple[ym.BundleRecord, str, str, int]] = []
        applied_ids: List[int] = []
        last_nfh = ""
        for bn, (b, mids) in by_bundle.items():
            _, t_dp, _ = ym.bundle_cache_paths(dc, b.fhash)
            if not os.path.isfile(t_dp):
                t_dp = sfx._ensure_cached_bundle_path(norm, DEF_PKG, b.name)
            ge.preserve_original_bundle(data_root, DEF_PKG, b.fhash, t_dp)
            orig_rec = _record_orig_bundle(st, DEF_PKG, b.name, b.fhash, b.fcrc, b.fsize)
            with open(t_dp, "rb") as f:
                cur_bundle_bytes = f.read()
            rep_map = {str(mid): use_png for mid in mids}
            new_bundle_bytes, _ = uap.patch_sprites_and_textures_in_bundle(
                cur_bundle_bytes, rep_map, fit_mode="contain"
            )
            nfh, nfc, nfs = _write_cache_bundle(dc, new_bundle_bytes)
            patches.append((b, nfh, nfc, nfs))
            last_nfh = nfh
            for mid in mids:
                _clear_icon_cache(mid)
                minfo = db["by_id"].get(mid)
                mname = minfo["name"] if minfo else f"刻印#{mid}"
                eid = f"mm_icon_{mid}"
                cached_png = _cache_mintmark_png(data_root, eid, use_png)
                st["entries"] = [e for e in st["entries"] if e.get("id") != eid]
                st["entries"].append(
                    {
                        "id": eid,
                        "kind": "mintmark_icon",
                        "mark_id": mid,
                        "mark_name": mname,
                        "source_desc": src_desc,
                        "cache_path": cached_png,
                        "bundle_name": b.name,
                        "orig_fhash": orig_rec["orig_fhash"],
                        "new_fhash": nfh,
                        "updated_at": _now_str(),
                    }
                )
                applied_ids.append(mid)
            for e in st["entries"]:
                if e.get("kind") == "mintmark_icon" and e.get("bundle_name") == b.name:
                    e["new_fhash"] = nfh

        new_dm_raw = ym.patch_manifest_bytes(raw_dm, patches)
        ge.atomic_write_bytes(dmp, new_dm_raw)
        ge.atomic_write_bytes(dhp, ym.compute_md5(new_dm_raw).encode("ascii"))
        save_mintmark_state(data_root, st)
        sync_note = f"（已同步 {len(applied_ids)} 枚同名序号: {', '.join('#'+str(x) for x in applied_ids)}）" if len(applied_ids) > 1 else ""
        log(f"[刻印贴图] 已将 #{t_id} {t_name} 图标替换为「{src_desc}」{sync_note}")
        return {
            "id": f"mm_icon_{t_id}",
            "mark_id": t_id,
            "applied_ids": applied_ids,
            "mark_name": t_name,
            "source_desc": src_desc,
            "new_fhash": last_nfh,
        }


# ---------------------------------------------------------------------------
# 3. Mintmark Quality / Rarity In-Place 4-Byte Patching (`ConfigPackage/mintmark.bytes`)
# ---------------------------------------------------------------------------
def set_mintmark_rarity(
    game_root: str,
    data_root: str,
    mark_ids: Sequence[int],
    new_rarity: int,
    *,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Patch one or many mintmarks' displayed quality tier (0..6) in-place inside `ConfigPackage/mintmark.bytes`."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        r_val = int(new_rarity)
        if r_val < 0 or r_val > 6:
            raise MintmarkError("刻印品质档位必须在 0 ~ 6 之间（1灰 / 2绿 / 3蓝 / 4紫 / 5金 / 6红）")
        ids = sorted({int(x) for x in mark_ids if int(x) > 0})
        if not ids:
            raise MintmarkError("请至少选择一枚刻印")

        ver, cmp_, chp, raw_cm, cm = ym.load_package_manifest(norm, CFG_PKG)
        _, cc = ym.package_dirs(norm, CFG_PKG)
        b = cm.bundles[0]
        _, dp, _ = ym.bundle_cache_paths(cc, b.fhash)
        if not os.path.isfile(dp):
            raise MintmarkError("本地未找到 ConfigPackage 缓存文件")

        st = load_mintmark_state(data_root)
        ge.preserve_original_bundle(data_root, CFG_PKG, b.fhash, dp)
        orig_rec = _record_orig_bundle(st, CFG_PKG, b.name, b.fhash, b.fcrc, b.fsize)

        with open(dp, "rb") as f:
            env = UnityPy.load(f.read())
        target_obj = None
        for o in env.objects:
            if o.type.name == "TextAsset":
                d = o.read()
                if getattr(d, "m_Name", "") == "mintmark":
                    target_obj = o
                    break
        if target_obj is None:
            raise MintmarkError("ConfigPackage 中未找到 mintmark.bytes")

        orig_ta = target_obj.get_raw_data()
        _, script_start, script_bytes = sfx._extract_textasset_script(orig_ta)
        parsed = parse_mintmark_bytes(script_bytes)
        by_id = {it["id"]: it for it in parsed}

        existing_map = {
            int(e["mark_id"]): e for e in st["entries"] if e.get("kind") == "mintmark_rarity" and e.get("mark_id")
        }
        buf = bytearray(orig_ta)
        patched_items: List[Dict[str, Any]] = []
        for mid in ids:
            it = by_id.get(mid)
            if not it:
                continue
            off = script_start + int(it["rarity_off"])
            cur_val = struct.unpack_from("<i", buf, off)[0]
            true_orig = int(existing_map[mid]["orig_rarity"]) if mid in existing_map else int(cur_val)
            struct.pack_into("<i", buf, off, r_val)
            patched_items.append({"id": mid, "name": it["name"], "orig_rarity": true_orig, "new_rarity": r_val})

        if not patched_items:
            raise MintmarkError("选中的刻印未在 mintmark.bytes 中找到")

        target_obj.set_raw_data(bytes(buf))
        new_cfg_bytes = bytes(env.file.save(packer="lz4"))
        nfh, nfc, nfs = _write_cache_bundle(cc, new_cfg_bytes)
        new_cm_raw = ym.patch_manifest_bytes(raw_cm, [(b, nfh, nfc, nfs)])
        ge.atomic_write_bytes(cmp_, new_cm_raw)
        ge.atomic_write_bytes(chp, ym.compute_md5(new_cm_raw).encode("ascii"))

        with _MM_CACHE_LOCK:
            _MM_CACHE.clear()

        rmeta = RARITY_BY_VAL.get(r_val, RARITY_BY_VAL[5])
        for p_it in patched_items:
            eid = f"mm_rarity_{p_it['id']}"
            st["entries"] = [e for e in st["entries"] if e.get("id") != eid]
            if p_it["new_rarity"] != p_it["orig_rarity"]:
                st["entries"].append(
                    {
                        "id": eid,
                        "kind": "mintmark_rarity",
                        "mark_id": p_it["id"],
                        "mark_name": p_it["name"],
                        "orig_rarity": p_it["orig_rarity"],
                        "new_rarity": p_it["new_rarity"],
                        "rarity_label": rmeta["short"],
                        "bundle_name": b.name,
                        "orig_fhash": orig_rec["orig_fhash"],
                        "new_fhash": nfh,
                        "updated_at": _now_str(),
                    }
                )
        save_mintmark_state(data_root, st)
        names_preview = "、".join(f"#{x['id']}{x['name']}" for x in patched_items[:4])
        if len(patched_items) > 4:
            names_preview += f" 等 {len(patched_items)} 枚"
        log(f"[刻印品质] 已将 {names_preview} 的显示品质设为「{rmeta['label']}」")
        return {"patched": len(patched_items), "new_rarity": r_val, "rarity_label": rmeta["short"]}


# ---------------------------------------------------------------------------
# 4. Quality Frame & Tag Sprite Customization (`DefaultPackage/art_ui_common`)
# ---------------------------------------------------------------------------
def extract_quality_frame_png(game_root: str, sprite_name: str, *, data_root: Optional[str] = None) -> bytes:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise MintmarkError("游戏目录无效")
    sname = str(sprite_name or "").strip()
    if sname not in {x["sprite"] for x in QUALITY_FRAME_ITEMS}:
        raise MintmarkError(f"不支持的品质底框名称: {sname}")
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, dc = ym.package_dirs(norm, DEF_PKG)
    b = dm.bundle_by_name.get(COMMON_BUNDLE)
    if not b:
        raise MintmarkError(f"DefaultPackage 中未找到 {COMMON_BUNDLE}")
    _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
    if not os.path.isfile(dp):
        dp = sfx._ensure_cached_bundle_path(norm, DEF_PKG, b.name)
    return uap.extract_sprite_or_texture_png_cached(
        dp,
        b.fhash,
        sname,
        data_root=data_root,
        bundle_tag=f"{DEF_PKG}:{COMMON_BUNDLE}",
        allow_bulk=False,
    )


def replace_quality_frame(
    game_root: str,
    data_root: str,
    sprite_name: str,
    png_bytes: bytes,
    *,
    label: str = "",
    log: LogFn = print,
) -> Dict[str, Any]:
    """Replace one of `rarity_item_0..6` or `quality_tag_0..3` inside `DefaultPackage/art_ui_common` SpriteAtlas."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        sname = str(sprite_name or "").strip()
        fmeta = next((x for x in QUALITY_FRAME_ITEMS if x["sprite"] == sname), None)
        if not fmeta:
            raise MintmarkError(f"不支持的品质底框名称: {sname}")

        ver, dmp, dhp, raw_dm, dm = ym.load_package_manifest(norm, DEF_PKG)
        _, dc = ym.package_dirs(norm, DEF_PKG)
        b = dm.bundle_by_name.get(COMMON_BUNDLE)
        if not b:
            raise MintmarkError(f"DefaultPackage 中未找到 {COMMON_BUNDLE}")
        _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
        if not os.path.isfile(dp):
            dp = sfx._ensure_cached_bundle_path(norm, DEF_PKG, b.name)

        st = load_mintmark_state(data_root)
        # Share pristine art_ui_common backup with media_ui_studio if already recorded there
        from . import media_ui_studio as _mus

        mus_orig = (_mus.load_media_ui_state(data_root).get("orig_bundles") or {}).get(f"{DEF_PKG}:{b.name}")
        if mus_orig and os.path.isfile(ge.original_bundle_backup_path(data_root, DEF_PKG, mus_orig["orig_fhash"])):
            orig_rec = _record_orig_bundle(
                st, DEF_PKG, b.name, mus_orig["orig_fhash"], mus_orig["orig_fcrc"], int(mus_orig["orig_fsize"])
            )
        else:
            ge.preserve_original_bundle(data_root, DEF_PKG, b.fhash, dp)
            orig_rec = _record_orig_bundle(st, DEF_PKG, b.name, b.fhash, b.fcrc, b.fsize)

        with open(dp, "rb") as f:
            cur_bytes = f.read()
        new_bytes, _ = uap.patch_sprites_and_textures_in_bundle(cur_bytes, {sname: png_bytes}, fit_mode="stretch")
        nfh, nfc, nfs = _write_cache_bundle(dc, new_bytes)
        new_dm_raw = ym.patch_manifest_bytes(raw_dm, [(b, nfh, nfc, nfs)])
        ge.atomic_write_bytes(dmp, new_dm_raw)
        ge.atomic_write_bytes(dhp, ym.compute_md5(new_dm_raw).encode("ascii"))

        eid = f"mm_frame_{sname}"
        cached_png = _cache_mintmark_png(data_root, eid, png_bytes)
        st["entries"] = [e for e in st["entries"] if e.get("id") != eid]
        st["entries"].append(
            {
                "id": eid,
                "kind": "mintmark_frame",
                "sprite": sname,
                "frame_label": fmeta["label"],
                "source_desc": label.strip() or "自定义底框PNG",
                "cache_path": cached_png,
                "bundle_name": b.name,
                "orig_fhash": orig_rec["orig_fhash"],
                "new_fhash": nfh,
                "updated_at": _now_str(),
            }
        )
        for e in st["entries"]:
            if e.get("kind") == "mintmark_frame" and e.get("bundle_name") == b.name:
                e["new_fhash"] = nfh
        save_mintmark_state(data_root, st)
        log(f"[刻印底框] 已替换「{fmeta['label']}」({sname}, {nfs:,} B)")
        return {"id": eid, "sprite": sname, "frame_label": fmeta["label"], "new_fhash": nfh}


# ---------------------------------------------------------------------------
# 5. Surgical Single-Entry & Byte-Exact Full Restore
# ---------------------------------------------------------------------------
def restore_mintmark_entry(
    game_root: str,
    data_root: str,
    entry_id: Optional[str] = None,
    *,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Restore a single mintmark edit (surgically on shared bundles) or ALL mintmark edits byte-exact."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        st = load_mintmark_state(data_root)
        entries = list(st.get("entries") or [])
        if entry_id is None:
            targets = entries
            keep: List[Dict[str, Any]] = []
        else:
            targets = [e for e in entries if e.get("id") == entry_id]
            keep = [e for e in entries if e.get("id") != entry_id]
        if not targets:
            return {"restored": 0, "remaining": len(keep)}

        orig_map = st.get("orig_bundles") or {}

        # 1. Restore DefaultPackage shared bundles (`countermark_icon_*` & `art_ui_common`)
        def_targets = [e for e in targets if e.get("kind") in ("mintmark_icon", "mintmark_frame")]
        if def_targets:
            _, dmp, dhp, raw_dm, dm = ym.load_package_manifest(norm, DEF_PKG)
            _, dc = ym.package_dirs(norm, DEF_PKG)
            keep_def_bundles = {
                e.get("bundle_name")
                for e in keep
                if e.get("kind") in ("mintmark_icon", "mintmark_frame") and e.get("bundle_name")
            }
            # Also keep art_ui_common surgical if media_ui_studio has active edits on it (e.g. loading bar)
            from . import media_ui_studio as _mus

            for me in (_mus.load_media_ui_state(data_root).get("entries") or []):
                if me.get("pkg") == DEF_PKG and me.get("bundle_name") == COMMON_BUNDLE:
                    keep_def_bundles.add(COMMON_BUNDLE)
            by_bundle: Dict[str, List[Dict[str, Any]]] = {}
            for e in def_targets:
                bn = str(e.get("bundle_name") or "")
                if bn:
                    by_bundle.setdefault(bn, []).append(e)

            patches: List[Tuple[ym.BundleRecord, str, str, int]] = []
            for bn, elist in by_bundle.items():
                cur_b = dm.bundle_by_name.get(bn)
                if not cur_b:
                    continue
                orig_info = orig_map.get(f"{DEF_PKG}:{bn}")
                if bn not in keep_def_bundles and orig_info:
                    # Full byte-exact restore of this bundle!
                    ofh, ofc, ofs = orig_info["orig_fhash"], orig_info["orig_fcrc"], int(orig_info["orig_fsize"])
                    bak = ge.original_bundle_backup_path(data_root, DEF_PKG, ofh)
                    if os.path.isfile(bak):
                        bdir, dp, ip = ym.bundle_cache_paths(dc, ofh)
                        os.makedirs(bdir, exist_ok=True)
                        ge.atomic_copy_file(bak, dp)
                        ge.atomic_write_bytes(ip, ym.build_cache_info_bytes(ofc, ofs))
                    patches.append((cur_b, ofh, ofc, ofs))
                elif orig_info:
                    # Surgical restore of individual icons/sprites while keeping sibling edits alive!
                    bak = ge.original_bundle_backup_path(data_root, DEF_PKG, orig_info["orig_fhash"])
                    _, cur_dp, _ = ym.bundle_cache_paths(dc, cur_b.fhash)
                    if os.path.isfile(bak) and os.path.isfile(cur_dp):
                        with open(bak, "rb") as f:
                            bak_bytes = f.read()
                        with open(cur_dp, "rb") as f:
                            cur_bytes = f.read()
                        rep_map: Dict[str, bytes] = {}
                        for e in elist:
                            nm = str(e["mark_id"]) if e.get("kind") == "mintmark_icon" else str(e["sprite"])
                            rep_map[nm] = uap.extract_sprite_or_texture_png(bak_bytes, nm)
                        new_bytes, _ = uap.patch_sprites_and_textures_in_bundle(cur_bytes, rep_map, fit_mode="stretch")
                        nfh, nfc, nfs = _write_cache_bundle(dc, new_bytes)
                        patches.append((cur_b, nfh, nfc, nfs))
                        for ke in keep:
                            if ke.get("bundle_name") == bn:
                                ke["new_fhash"] = nfh
                for e in elist:
                    if e.get("mark_id"):
                        _clear_icon_cache(int(e["mark_id"]))

            if patches:
                new_dm_raw = ym.patch_manifest_bytes(raw_dm, patches)
                ge.atomic_write_bytes(dmp, new_dm_raw)
                ge.atomic_write_bytes(dhp, ym.compute_md5(new_dm_raw).encode("ascii"))

        # 2. Restore ConfigPackage (`mintmark.bytes` rarity values)
        cfg_targets = [e for e in targets if e.get("kind") == "mintmark_rarity"]
        if cfg_targets:
            _, cmp_, chp, raw_cm, cm = ym.load_package_manifest(norm, CFG_PKG)
            _, cc = ym.package_dirs(norm, CFG_PKG)
            b = cm.bundles[0]
            orig_c = orig_map.get(f"{CFG_PKG}:{b.name}")
            keep_cfg = [e for e in keep if e.get("kind") == "mintmark_rarity"]
            # Check whether ConfigPackage only has our mintmark_rarity changes (no other modules modified it)
            _, cur_dp, _ = ym.bundle_cache_paths(cc, b.fhash)
            restored_exact = False
            if not keep_cfg and orig_c:
                # If no other active entry modified ConfigPackage, or if writing back orig_rarity restores exact bytes:
                # Write back orig_rarity surgically first; if resulting bundle matches orig_fhash, restore exact!
                pass
            if os.path.isfile(cur_dp):
                with open(cur_dp, "rb") as f:
                    env = UnityPy.load(f.read())
                for o in env.objects:
                    if o.type.name == "TextAsset":
                        d = o.read()
                        if getattr(d, "m_Name", "") == "mintmark":
                            orig_ta = o.get_raw_data()
                            _, s_start, s_bytes = sfx._extract_textasset_script(orig_ta)
                            by_id = {it["id"]: it for it in parse_mintmark_bytes(s_bytes)}
                            buf = bytearray(orig_ta)
                            for e in cfg_targets:
                                mid = int(e["mark_id"])
                                it = by_id.get(mid)
                                if it:
                                    struct.pack_into("<i", buf, s_start + int(it["rarity_off"]), int(e["orig_rarity"]))
                            o.set_raw_data(bytes(buf))
                            break
                # If no other rarity edits remain and pristine backup has identical other TextAssets, restore backup verbatim!
                if not keep_cfg and orig_c:
                    bak_p = ge.original_bundle_backup_path(data_root, CFG_PKG, orig_c["orig_fhash"])
                    if os.path.isfile(bak_p):
                        # Compare non-mintmark bytes or check if skill_fx / skin_engine has active cfg edits
                        sfx_st = sfx.load_skill_fx_state(data_root)
                        has_other_cfg = any(x.get("cfg_patch") for x in (sfx_st.get("entries") or []))
                        if not has_other_cfg:
                            ofh, ofc, ofs = orig_c["orig_fhash"], orig_c["orig_fcrc"], int(orig_c["orig_fsize"])
                            bdir, dp_o, ip_o = ym.bundle_cache_paths(cc, ofh)
                            os.makedirs(bdir, exist_ok=True)
                            ge.atomic_copy_file(bak_p, dp_o)
                            ge.atomic_write_bytes(ip_o, ym.build_cache_info_bytes(ofc, ofs))
                            new_cm_raw = ym.patch_manifest_bytes(raw_cm, [(b, ofh, ofc, ofs)])
                            ge.atomic_write_bytes(cmp_, new_cm_raw)
                            ge.atomic_write_bytes(chp, ym.compute_md5(new_cm_raw).encode("ascii"))
                            restored_exact = True
                if not restored_exact:
                    nfh, nfc, nfs = _write_cache_bundle(cc, bytes(env.file.save(packer="lz4")))
                    new_cm_raw = ym.patch_manifest_bytes(raw_cm, [(b, nfh, nfc, nfs)])
                    ge.atomic_write_bytes(cmp_, new_cm_raw)
                    ge.atomic_write_bytes(chp, ym.compute_md5(new_cm_raw).encode("ascii"))
            with _MM_CACHE_LOCK:
                _MM_CACHE.clear()

        st["entries"] = keep
        if not keep:
            st["orig_bundles"] = {}
        save_mintmark_state(data_root, st)
        log(f"[刻印工坊] 已还原 {len(targets)} 项修改（剩余 {len(keep)} 项）")
        return {"restored": len(targets), "remaining": len(keep)}


def inspect_mintmark_live_status(game_root: str, data_root: str) -> Dict[str, Any]:
    """Inspect whether mintmark rarity/icon/frame edits are live in current manifests."""
    st = load_mintmark_state(data_root)
    entries = list(st.get("entries") or [])
    if not entries:
        return {"active_count": 0, "inactive_count": 0, "inactive_ids": []}
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"active_count": 0, "inactive_count": len(entries), "inactive_ids": [e.get("id") for e in entries]}
    pkg_maps: Dict[str, Tuple[ym.ParsedManifest, str]] = {}
    for pkg in (DEF_PKG, CFG_PKG):
        try:
            _, _, _, _, m = ym.load_package_manifest(norm, pkg)
            _, c = ym.package_dirs(norm, pkg)
            pkg_maps[pkg] = (m, c)
        except Exception:
            pass
    active_n = 0
    inactive_ids: List[str] = []
    for e in entries:
        k = e.get("kind")
        pkg = CFG_PKG if k == "mintmark_rarity" else DEF_PKG
        pm_pair = pkg_maps.get(pkg)
        bn = str(e.get("bundle_name") or "")
        live = False
        if pm_pair and bn:
            m, c = pm_pair
            b = m.bundles[0] if pkg == CFG_PKG and m.bundles else m.bundle_by_name.get(bn)
            nfh = str(e.get("new_fhash") or "")
            if b and nfh and b.fhash == nfh:
                _, dp, _ = ym.bundle_cache_paths(c, b.fhash)
                live = os.path.isfile(dp)
            elif pkg == CFG_PKG and b and b.fhash != e.get("orig_fhash"):
                # Shared ConfigPackage may have been patched by another module on top of our rarity patch; verify 4-byte value!
                _, dp, _ = ym.bundle_cache_paths(c, b.fhash)
                if os.path.isfile(dp):
                    try:
                        db = _load_mintmark_db(norm)
                        it = db["by_id"].get(int(e.get("mark_id") or 0))
                        live = bool(it and int(it["rarity"]) == int(e.get("new_rarity", -1)))
                    except Exception:
                        live = False
        if live:
            active_n += 1
        else:
            inactive_ids.append(str(e.get("id") or ""))
    return {"active_count": active_n, "inactive_count": len(inactive_ids), "inactive_ids": inactive_ids}


def reload_inactive_mintmarks(
    game_root: str,
    data_root: str,
    *,
    force: bool = False,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Reapply inactive mintmark rarity/icon/frame edits after a weekly update."""
    st = load_mintmark_state(data_root)
    entries = list(st.get("entries") or [])
    if not entries:
        return {"reloaded": 0, "failed": []}
    live_info = inspect_mintmark_live_status(game_root, data_root)
    inactive_set = set(live_info.get("inactive_ids") or [])
    targets = entries if force else [e for e in entries if str(e.get("id") or "") in inactive_set]
    if not targets:
        return {"reloaded": 0, "failed": []}

    norm = _ensure_game_writable(game_root)
    # Refresh stale orig_bundles if weekly update changed official bundle hashes
    orig_map = st.setdefault("orig_bundles", {})
    for pkg in (DEF_PKG, CFG_PKG):
        try:
            _, _, _, _, m = ym.load_package_manifest(norm, pkg)
            for ob_key in list(orig_map.keys()):
                if not ob_key.startswith(pkg + ":"):
                    continue
                bn = ob_key.split(":", 1)[1]
                cur_b = m.bundles[0] if pkg == CFG_PKG and m.bundles else m.bundle_by_name.get(bn)
                if not cur_b:
                    continue
                ob = orig_map[ob_key]
                known_new = {str(e.get("new_fhash") or "") for e in entries if e.get("bundle_name") == bn}
                if cur_b.fhash != ob.get("orig_fhash") and cur_b.fhash not in known_new:
                    orig_map.pop(ob_key, None)
        except Exception:
            pass
    save_mintmark_state(data_root, st)

    reloaded = 0
    failed: List[str] = []
    # 1) Batch rarity edits by new_rarity
    by_rarity: Dict[int, List[int]] = {}
    for e in targets:
        if e.get("kind") == "mintmark_rarity" and e.get("mark_id"):
            by_rarity.setdefault(int(e["new_rarity"]), []).append(int(e["mark_id"]))
    for rv, mids in by_rarity.items():
        try:
            set_mintmark_rarity(norm, data_root, mids, rv, log=log)
            reloaded += len(mids)
        except Exception as exc:
            failed.append(f"刻印品质({rv}): {exc}")

    # 2) Icons & frames from cached PNG
    for e in targets:
        k = e.get("kind")
        cp = str(e.get("cache_path") or "").strip()
        if k == "mintmark_icon" and e.get("mark_id"):
            if cp and os.path.isfile(cp):
                try:
                    with open(cp, "rb") as _f:
                        replace_mintmark_icon(
                            norm,
                            data_root,
                            int(e["mark_id"]),
                            png_bytes=_f.read(),
                            label=str(e.get("source_desc") or ""),
                            sync_same_name=False,
                            log=log,
                        )
                    reloaded += 1
                except Exception as exc:
                    failed.append(f"刻印贴图#{e['mark_id']}: {exc}")
            else:
                failed.append(f"刻印贴图#{e['mark_id']}: 缺少缓存原图，请重新替换一次")
        elif k == "mintmark_frame" and e.get("sprite"):
            if cp and os.path.isfile(cp):
                try:
                    with open(cp, "rb") as _f:
                        replace_quality_frame(
                            norm,
                            data_root,
                            str(e["sprite"]),
                            _f.read(),
                            label=str(e.get("source_desc") or ""),
                            log=log,
                        )
                    reloaded += 1
                except Exception as exc:
                    failed.append(f"刻印底框({e['sprite']}): {exc}")
            else:
                failed.append(f"刻印底框({e['sprite']}): 缺少缓存原图，请重新替换一次")

    return {"reloaded": reloaded, "failed": failed}
