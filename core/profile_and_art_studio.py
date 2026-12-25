"""Profile (NameCard / Avatar Head & Frame) & Pet Art (Half / Body Portrait) Studio.

Supports 100% local read-only browsing with 4-layer caching, custom image replacement,
official cross-swap, original PNG export, surgical single-item restore, and 100%
byte-exact full restore via YooAsset manifest patching.

Domains covered (all in DefaultPackage, dynamic scan -> auto-adapts to weekly updates):
  1. NameCards (`art_ui_namecard_cardbg_<id>` 1488x808 + synced `art_ui_namecard_smallcard`)
  2. Player Avatar Heads (`art_ui_avatar_head` SpriteAtlas, 79+ items)
  3. Player Avatar Frames (`art_ui_avatar_frame` SpriteAtlas, 117+ items)
  4. Pet Half Portraits (`art_ui_assets_pet_half_0..N.bundle`, 168x280)
  5. Pet Body Portraits (`art_ui_assets_pet_body_0..N.bundle`, full transparent body art)
"""

from __future__ import annotations

import base64
import hashlib
import io
import os
import re
import struct
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image
import UnityPy

from . import config_tables as ct
from . import game_env as ge
from . import skill_fx_studio as sfx
from . import ui_atlas_patcher as uap
from . import yoo_manifest as ym

DEF_PKG = "DefaultPackage"
CFG_PKG = "ConfigPackage"
NAMECARD_SMALL_BUNDLE = "art_ui_namecard_smallcard"
AVATAR_HEAD_BUNDLE = "art_ui_avatar_head"
AVATAR_FRAME_BUNDLE = "art_ui_avatar_frame"
EXPRESSION_BUNDLE = "art_ui_expression"

_DYNAMIC_CATEGORY_META = {
    "namecard": {"label": "动态名片", "u4": 3, "prefix": "Assets/Game/Spine/nameCard/smallCard/"},
    "avatar_head": {"label": "动态头像", "u4": 1, "prefix": "Assets/Game/Spine/avatar/head/"},
    "avatar_frame": {"label": "动态头像框", "u4": 2, "prefix": "Assets/Game/Spine/avatar/frame/"},
    "emoji": {"label": "动态表情", "u4": 6, "prefix": "Assets/Game/Spine/emo/"},
}

LogFn = Callable[[str], None]

_LOCK = threading.RLock()
_PROFILE_CFG_CACHE_LOCK = threading.Lock()
_PROFILE_CFG_CACHE: Dict[Tuple[str, str], Dict[str, Any]] = {}
_PET_ART_IDX_LOCK = threading.Lock()
_PET_ART_IDX_CACHE: Dict[Tuple[str, str], Dict[str, Any]] = {}


class ProfileArtError(RuntimeError):
    """Domain error for profile & pet art studio."""


def _now_str() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _state_path(data_root: str) -> str:
    return os.path.join(data_root, "profile_art_state.json")


def load_profile_art_state(data_root: str) -> Dict[str, Any]:
    st = ge.read_json(_state_path(data_root), {})
    if not isinstance(st, dict):
        st = {}
    st.setdefault("entries", [])
    st.setdefault("orig_bundles", {})
    st.setdefault("profilephoto_overrides", {})
    st.setdefault("orig_profilephoto_sha", "")
    return st


def save_profile_art_state(data_root: str, st: Dict[str, Any]) -> None:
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
        raise ProfileArtError("请先在设置页选择有效的赛尔号游戏目录")
    proc = ge.detect_running_game_process()
    if proc:
        raise ProfileArtError(f"检测到赛尔号客户端正在运行 ({proc})，请先关闭游戏后再写入修改")
    return norm


def _ensure_orig_bundle_bytes(
    game_root: str,
    data_root: str,
    st: Dict[str, Any],
    bname: str,
) -> Tuple[bytes, ym.BundleRecord, str]:
    """Read & cache pristine official bundle bytes before patching."""
    _, _, _, _, dm = ym.load_package_manifest(game_root, DEF_PKG)
    _, def_cdir = ym.package_dirs(game_root, DEF_PKG)
    b = dm.bundle_by_name.get(bname)
    if not b:
        raise ProfileArtError(f"未在 DefaultPackage 清单中找到资源包：{bname}")
    rec = _record_orig_bundle(st, DEF_PKG, bname, b.fhash, b.fcrc, b.fsize)
    orig_fhash = rec["orig_fhash"]
    bak_dir = os.path.join(data_root, "backup", "profile_art_orig")
    os.makedirs(bak_dir, exist_ok=True)
    bak_fp = os.path.join(bak_dir, f"{bname}_{orig_fhash}.bundle")
    if os.path.isfile(bak_fp):
        with open(bak_fp, "rb") as f:
            return f.read(), b, orig_fhash
    _, dp, _ = ym.bundle_cache_paths(def_cdir, orig_fhash)
    if not os.path.isfile(dp):
        _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        raise ProfileArtError(f"资源包 {bname} 尚未缓存到本地，请先在游戏内浏览相关界面后再试")
    with open(dp, "rb") as f:
        raw = f.read()
    ge.atomic_write_bytes(bak_fp, raw)
    return raw, b, orig_fhash


def _store_custom_png(data_root: str, kind: str, item_key: str, png_bytes: bytes) -> str:
    d = os.path.join(data_root, "backup", "profile_art_custom")
    os.makedirs(d, exist_ok=True)
    h = hashlib.sha256(png_bytes).hexdigest()[:12]
    safe = re.sub(r"[^A-Za-z0-9_\-\.]+", "_", f"{kind}_{item_key}")
    fp = os.path.join(d, f"{safe}_{h}.png")
    if not os.path.isfile(fp):
        ge.atomic_write_bytes(fp, png_bytes)
    return fp


def _read_image_to_png_bytes(image_path: str) -> bytes:
    if not image_path or not os.path.isfile(image_path):
        raise ProfileArtError(f"找不到图片文件：{image_path}")
    try:
        im = Image.open(image_path).convert("RGBA")
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        return buf.getvalue()
    except Exception as e:
        raise ProfileArtError(f"读取图片失败：{e}") from e


def _write_cache_bundle(cache_dir: str, data: bytes) -> Tuple[str, str, int]:
    fhash = ym.compute_md5(data)
    fcrc = ym.compute_crc32_hex(data)
    fsize = len(data)
    bdir, dp, ip = ym.bundle_cache_paths(cache_dir, fhash)
    os.makedirs(bdir, exist_ok=True)
    ge.atomic_write_bytes(dp, data)
    ge.atomic_write_bytes(ip, ym.build_cache_info_bytes(fcrc, fsize))
    return fhash, fcrc, fsize


def _write_patched_default_bundle(
    game_root: str,
    data_root: str,
    bname: str,
    patched_bytes: bytes,
    tag: str,
) -> Dict[str, Any]:
    ver, mp, hp, raw_m, parsed = ym.load_package_manifest(game_root, DEF_PKG)
    _, def_cdir = ym.package_dirs(game_root, DEF_PKG)
    b = parsed.bundle_by_name.get(bname)
    if not b:
        raise ProfileArtError(f"未在 DefaultPackage 清单中找到资源包：{bname}")
    nfh, nfc, nfs = _write_cache_bundle(def_cdir, patched_bytes)
    new_m = ym.patch_manifest_bytes(raw_m, [(b, nfh, nfc, nfs)])
    ge.atomic_write_bytes(mp, new_m)
    ge.atomic_write_bytes(hp, ym.compute_md5(new_m).encode("ascii"))
    return {"fhash": nfh, "fcrc": nfc, "fsize": nfs, "tag": tag}


def _restore_default_bundle_exact(
    game_root: str,
    data_root: str,
    st: Dict[str, Any],
    bname: str,
    tag: str,
) -> bool:
    ob = (st.get("orig_bundles") or {}).get(f"{DEF_PKG}:{bname}")
    if not ob:
        return False
    orig_fhash = ob["orig_fhash"]
    orig_fcrc = ob["orig_fcrc"]
    orig_fsize = int(ob["orig_fsize"])
    _, def_cdir = ym.package_dirs(game_root, DEF_PKG)
    _, dp, ip = ym.bundle_cache_paths(def_cdir, orig_fhash)
    if not os.path.isfile(dp):
        bak_fp = os.path.join(data_root, "backup", "profile_art_orig", f"{bname}_{orig_fhash}.bundle")
        if os.path.isfile(bak_fp):
            with open(bak_fp, "rb") as f:
                raw = f.read()
            os.makedirs(os.path.dirname(dp), exist_ok=True)
            ge.atomic_write_bytes(dp, raw)
            ge.atomic_write_bytes(ip, ym.build_cache_info_bytes(orig_fcrc, orig_fsize))
    ver, mp, hp, raw_m, parsed = ym.load_package_manifest(game_root, DEF_PKG)
    b = parsed.bundle_by_name.get(bname)
    if b and (b.fhash != orig_fhash or b.fcrc != orig_fcrc or b.fsize != orig_fsize):
        new_m = ym.patch_manifest_bytes(raw_m, [(b, orig_fhash, orig_fcrc, orig_fsize)])
        ge.atomic_write_bytes(mp, new_m)
        ge.atomic_write_bytes(hp, ym.compute_md5(new_m).encode("ascii"))
    st.get("orig_bundles", {}).pop(f"{DEF_PKG}:{bname}", None)
    return True


def _reapply_bundle_patches(
    game_root: str,
    data_root: str,
    st: Dict[str, Any],
    bname: str,
    tag: str,
) -> Dict[str, Any]:
    """Re-apply all active entries targeting `bname` onto pristine official bundle bytes."""
    active_for_bundle = [
        e for e in (st.get("entries") or []) if str(e.get("bundle_name") or "") == bname
    ]
    if not active_for_bundle:
        _restore_default_bundle_exact(game_root, data_root, st, bname, f"restore_{tag}")
        return {"restored": True, "bundle_name": bname}

    orig_bytes, _, _ = _ensure_orig_bundle_bytes(game_root, data_root, st, bname)
    by_fit: Dict[str, Dict[str, bytes]] = {}
    for e in active_for_bundle:
        png_fp = str(e.get("custom_png_path") or "")
        if not os.path.isfile(png_fp):
            continue
        with open(png_fp, "rb") as f:
            png_bytes = f.read()
        item_name = str(e.get("item_name") or "")
        fit_mode = str(e.get("fit_mode") or "cover")
        if item_name:
            by_fit.setdefault(fit_mode, {})[item_name] = png_bytes

    if not by_fit:
        _restore_default_bundle_exact(game_root, data_root, st, bname, f"restore_{tag}")
        return {"restored": True, "bundle_name": bname}

    cur_bytes = orig_bytes
    patched_all: List[str] = []
    for fm, repl_map in by_fit.items():
        cur_bytes, names = uap.patch_sprites_and_textures_in_bundle(cur_bytes, repl_map, fit_mode=fm)
        patched_all.extend(names)
    wr = _write_patched_default_bundle(game_root, data_root, bname, cur_bytes, tag)
    for e in active_for_bundle:
        e["new_fhash"] = wr["fhash"]
    return {"restored": False, "bundle_name": bname, "meta": patched_all, "write": wr}


# ------------------------------------------------------------------
# ConfigPackage/profilephoto.bytes exact bidirectional codec (340/340, 0 remaining)
# ------------------------------------------------------------------
def parse_profilephoto_records(raw: bytes) -> Tuple[int, List[Dict[str, Any]]]:
    """Lossless parser for ConfigPackage/profilephoto.bytes -> (header_ver, records)."""
    if len(raw) < 5 or raw[0] != 1:
        return 1, []
    cnt = struct.unpack_from("<I", raw, 1)[0]
    p = 5
    n = len(raw)

    def _rs(pos: int) -> Tuple[str, int]:
        ln = struct.unpack_from("<H", raw, pos)[0]
        pos += 2
        return raw[pos : pos + ln].decode("utf-8", errors="replace"), pos + ln

    recs: List[Dict[str, Any]] = []
    for _ in range(cnt):
        if p + 4 > n:
            break
        u0 = struct.unpack_from("<i", raw, p)[0]
        p += 4
        desc, p = _rs(p)
        u1 = struct.unpack_from("<i", raw, p)[0]
        p += 4
        jump, p = _rs(p)
        u2, icon, rid = struct.unpack_from("<iii", raw, p)
        p += 12
        name, p = _rs(p)
        quality = struct.unpack_from("<i", raw, p)[0]
        p += 4
        s3, p = _rs(p)
        tp = struct.unpack_from("<i", raw, p)[0]
        p += 4
        tag_s4, p = _rs(p)
        u4, u5, u6 = struct.unpack_from("<iii", raw, p)
        p += 12
        recs.append(
            {
                "u0": u0,
                "desc": desc,
                "u1": u1,
                "jump": jump,
                "u2": u2,
                "icon": icon,
                "id": rid,
                "name": name,
                "quality": quality,
                "s3": s3,
                "tp": tp,
                "tag_s4": tag_s4,
                "u4": u4,
                "u5": u5,
                "u6": u6,
            }
        )
    return int(raw[0]), recs


def build_profilephoto_bytes(ver_byte: int, records: List[Dict[str, Any]]) -> bytes:
    """Lossless encoder for ConfigPackage/profilephoto.bytes (byte-exact roundtrip)."""
    out = bytearray()
    out.append(int(ver_byte) & 0xFF)
    out.extend(struct.pack("<I", len(records)))

    def _ws(s: str) -> None:
        b = str(s or "").encode("utf-8")
        out.extend(struct.pack("<H", len(b)))
        out.extend(b)

    for r in records:
        out.extend(struct.pack("<i", int(r["u0"])))
        _ws(r["desc"])
        out.extend(struct.pack("<i", int(r["u1"])))
        _ws(r["jump"])
        out.extend(struct.pack("<iii", int(r["u2"]), int(r["icon"]), int(r["id"])))
        _ws(r["name"])
        out.extend(struct.pack("<i", int(r["quality"])))
        _ws(r["s3"])
        out.extend(struct.pack("<i", int(r["tp"])))
        _ws(r["tag_s4"])
        out.extend(struct.pack("<iii", int(r["u4"]), int(r["u5"]), int(r["u6"])))
    return bytes(out)


def _parse_profilephoto_bytes(raw: bytes) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """Parse profilephoto.bytes into {'namecards', 'heads', 'frames', 'emojis'} keyed by str(icon)."""
    out: Dict[str, Dict[str, Dict[str, Any]]] = {
        "namecards": {},
        "heads": {},
        "frames": {},
        "emojis": {},
    }
    try:
        _, recs = parse_profilephoto_records(raw)
        for r in recs:
            u4 = int(r["u4"])
            tag_s4 = str(r["tag_s4"] or "")
            icon_s = str(r["icon"])
            target_bucket = None
            if u4 == 3 or tag_s4 == "我是名片":
                target_bucket = out["namecards"]
            elif u4 == 1 or tag_s4 == "我是头像":
                target_bucket = out["heads"]
            elif u4 == 2 or tag_s4 == "我是头像框" or ("赛季" in tag_s4 and "证明" in tag_s4):
                target_bucket = out["frames"]
            elif u4 == 6 or tag_s4 == "[#emj]":
                target_bucket = out["emojis"]
            if target_bucket is not None and (icon_s not in target_bucket or not target_bucket[icon_s].get("name")):
                target_bucket[icon_s] = {
                    "id": int(r["id"]),
                    "icon": icon_s,
                    "name": str(r["name"] or "").strip(),
                    "desc": (str(r["desc"] or "").strip() or tag_s4.strip()),
                    "quality": int(r["quality"]),
                    "type": int(r["tp"]),
                    "spine_res": str(r["s3"] or "").strip(),
                    "u4": u4,
                }
    except Exception:
        pass
    return out


def _load_profile_meta(game_root: str) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """Cached metadata lookup for namecards, avatar_heads, avatar_frames, emojis."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"namecards": {}, "heads": {}, "frames": {}, "emojis": {}}
    ver, _, _, _, cfg_m = ym.load_package_manifest(norm, CFG_PKG)
    ck = (norm, ver, cfg_m.bundles[0].fhash if cfg_m.bundles else "")
    with _PROFILE_CFG_CACHE_LOCK:
        hit = _PROFILE_CFG_CACHE.get(ck)
        if hit is not None:
            return hit

    res = {"namecards": {}, "heads": {}, "frames": {}, "emojis": {}}
    raw_ta = ym.load_config_textasset_raw(norm, "profilephoto")
    if raw_ta:
        _, _, raw = sfx._extract_textasset_script(raw_ta)
        res = _parse_profilephoto_bytes(raw)
    with _PROFILE_CFG_CACHE_LOCK:
        _PROFILE_CFG_CACHE.clear()
        _PROFILE_CFG_CACHE[ck] = res
    return res


def _load_monsters_map(game_root: str) -> Dict[str, Dict[str, Any]]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {}
    raw_ta = ym.load_config_textasset_raw(norm, "monsters")
    if not raw_ta:
        return {}
    mons, _, _ = ct.parse_monsters_textasset_raw(raw_ta)
    return {
        str(pid): {"id": str(pid), "name": ent.name, "real_id": str(ent.real_id)}
        for pid, ent in mons.items()
    }


# ------------------------------------------------------------------
# 1. NameCards (art_ui_namecard_cardbg_<id> + art_ui_namecard_smallcard)
# ------------------------------------------------------------------
def list_namecards(
    game_root: str, data_root: str, *, query: str = "", only_modified: bool = False
) -> Dict[str, Any]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"items": [], "total": 0, "matched": 0, "modified_count": 0}
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, def_cdir = ym.package_dirs(norm, DEF_PKG)
    meta = _load_profile_meta(norm)["namecards"]
    st = load_profile_art_state(data_root)
    mod_ids = {
        str(e.get("item_key") or "")
        for e in (st.get("entries") or [])
        if e.get("kind") == "namecard"
    }
    dyn_ov = st.get("profilephoto_overrides") or {}

    small_b = dm.bundle_by_name.get(NAMECARD_SMALL_BUNDLE)
    small_ids: set[str] = set()
    if small_b:
        for ap, bid in dm.assets:
            if bid == small_b.index:
                stem = os.path.splitext(os.path.basename(ap))[0]
                if stem.isdigit():
                    small_ids.add(stem)

    all_items: List[Dict[str, Any]] = []
    for b in dm.bundles:
        m = re.match(r"^art_ui_namecard_cardbg_(\d+)$", b.name, re.I)
        if not m:
            continue
        cid = m.group(1)
        _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
        cached = os.path.isfile(dp)
        info = meta.get(cid) or {}
        ov = dyn_ov.get(f"namecard:{cid}")
        spine_res = str(info.get("spine_res") or "")
        all_items.append(
            {
                "id": cid,
                "name": info.get("name") or f"个人名片 #{cid}",
                "desc": info.get("desc") or "",
                "bundle_name": b.name,
                "cached": cached,
                "has_small": cid in small_ids,
                "size_bytes": int(b.fsize),
                "modified": (cid in mod_ids) or bool(ov),
                "img_modified": cid in mod_ids,
                "spine_res": spine_res,
                "dynamic_bound": str(ov.get("target_spine") or "") if ov else "",
                "orig_spine": str(ov.get("orig_spine") or "") if ov else spine_res,
                "preview_url": f"/api/pa/namecard_preview/{cid}",
            }
        )
    all_items.sort(key=lambda x: int(x["id"]))

    q = (query or "").strip().lower()
    filtered = []
    for it in all_items:
        if only_modified and not it["modified"]:
            continue
        if q and q not in f"{it['id']} {it['name']} {it['desc']}".lower():
            continue
        filtered.append(it)

    return {
        "items": filtered,
        "total": len(all_items),
        "matched": len(filtered),
        "modified_count": sum(1 for x in all_items if x["modified"]),
    }


def get_namecard_preview_png(
    game_root: str, data_root: str, card_id: str, *, full: bool = False
) -> Optional[bytes]:
    norm = ge.normalize_game_root(game_root)
    cid = str(card_id or "").strip()
    if not norm or not cid.isdigit():
        return None
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, def_cdir = ym.package_dirs(norm, DEF_PKG)
    bname = f"art_ui_namecard_cardbg_{cid}"
    b = dm.bundle_by_name.get(bname)
    if not b:
        return None
    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        return None
    raw_png = uap.extract_sprite_or_texture_png_cached(
        dp, b.fhash, cid, data_root=data_root, bundle_tag=bname
    )
    if full or not raw_png:
        return raw_png
    # Downscale thumbnail for snappy UI gallery rendering (520x282)
    im = Image.open(io.BytesIO(raw_png)).convert("RGBA")
    if im.width > 560:
        im.thumbnail((560, 320), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        return buf.getvalue()
    return raw_png


def replace_namecard(
    game_root: str,
    data_root: str,
    card_id: str,
    image_path: str = "",
    *,
    source_card_id: str = "",
    fit_mode: str = "cover",
    sync_small: bool = True,
    log: LogFn = print,
) -> Dict[str, Any]:
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        cid = str(card_id or "").strip()
        if not cid.isdigit():
            raise ProfileArtError(f"无效的名片编号：{card_id}")
        bname = f"art_ui_namecard_cardbg_{cid}"
        meta = _load_profile_meta(norm)["namecards"]
        card_label = (meta.get(cid) or {}).get("name") or f"个人名片 #{cid}"

        if source_card_id:
            src_id = str(source_card_id).strip()
            src_png = get_namecard_preview_png(norm, data_root, src_id, full=True)
            if not src_png:
                raise ProfileArtError(f"源名片 #{src_id} 尚未缓存或无法读取")
            src_label = (meta.get(src_id) or {}).get("name") or f"个人名片 #{src_id}"
            png_bytes = src_png
            source_desc = f"官方名片互换：{src_label} (#{src_id})"
        else:
            png_bytes = _read_image_to_png_bytes(image_path)
            source_desc = os.path.basename(image_path)

        st = load_profile_art_state(data_root)
        custom_fp = _store_custom_png(data_root, "namecard", cid, png_bytes)

        # Remove old entries for this card
        st["entries"] = [
            e
            for e in (st.get("entries") or [])
            if not (e.get("kind") in ("namecard", "namecard_small") and str(e.get("item_key")) == cid)
        ]
        st["entries"].append(
            {
                "id": f"namecard:{cid}",
                "kind": "namecard",
                "item_key": cid,
                "item_name": cid,
                "label": f"名片 · {card_label} (#{cid})",
                "bundle_name": bname,
                "custom_png_path": custom_fp,
                "fit_mode": fit_mode,
                "source_desc": source_desc,
                "time": _now_str(),
            }
        )
        _reapply_bundle_patches(norm, data_root, st, bname, f"namecard_{cid}")

        # Sync smallCard thumbnail in art_ui_namecard_smallcard if present
        small_synced = False
        if sync_small:
            _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
            sb = dm.bundle_by_name.get(NAMECARD_SMALL_BUNDLE)
            if sb:
                has_small = any(
                    bid == sb.index and os.path.splitext(os.path.basename(ap))[0] == cid
                    for ap, bid in dm.assets
                )
                if has_small:
                    st["entries"].append(
                        {
                            "id": f"namecard_small:{cid}",
                            "kind": "namecard_small",
                            "item_key": cid,
                            "item_name": cid,
                            "label": f"名片小卡 · {card_label} (#{cid})",
                            "bundle_name": NAMECARD_SMALL_BUNDLE,
                            "custom_png_path": custom_fp,
                            "fit_mode": fit_mode,
                            "source_desc": source_desc,
                            "hidden_in_active": True,
                            "time": _now_str(),
                        }
                    )
                    _reapply_bundle_patches(norm, data_root, st, NAMECARD_SMALL_BUNDLE, f"namecard_sm_{cid}")
                    small_synced = True

        save_profile_art_state(data_root, st)
        log(f"[个人名片] 已替换 {card_label} (#{cid}) <- {source_desc}" + ("（已同步小卡）" if small_synced else ""))
        return {"card_id": cid, "label": card_label, "small_synced": small_synced}


def restore_namecard(
    game_root: str, data_root: str, card_id: str, log: LogFn = print
) -> Dict[str, Any]:
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        cid = str(card_id or "").strip()
        bname = f"art_ui_namecard_cardbg_{cid}"
        st = load_profile_art_state(data_root)
        before = len(st.get("entries") or [])
        had_small = any(
            e.get("kind") == "namecard_small" and str(e.get("item_key")) == cid
            for e in (st.get("entries") or [])
        )
        st["entries"] = [
            e
            for e in (st.get("entries") or [])
            if not (e.get("kind") in ("namecard", "namecard_small") and str(e.get("item_key")) == cid)
        ]
        _reapply_bundle_patches(norm, data_root, st, bname, f"restore_nc_{cid}")
        if had_small:
            _reapply_bundle_patches(norm, data_root, st, NAMECARD_SMALL_BUNDLE, f"restore_ncsm_{cid}")
        ov_key = f"namecard:{cid}"
        if ov_key in (st.get("profilephoto_overrides") or {}):
            st["profilephoto_overrides"].pop(ov_key, None)
            st["entries"] = [
                e for e in (st.get("entries") or []) if e.get("id") != f"dyn_bind:{ov_key}"
            ]
            _apply_profilephoto_overrides(norm, data_root, st)
        save_profile_art_state(data_root, st)
        log(f"[个人名片] 已还原名片 #{cid}")
        return {"card_id": cid, "removed": before - len(st["entries"])}


def export_namecard(
    game_root: str, data_root: str, card_id: str, log: LogFn = print
) -> Dict[str, Any]:
    png = get_namecard_preview_png(game_root, data_root, card_id, full=True)
    if not png:
        raise ProfileArtError(f"无法导出名片 #{card_id}：未缓存或不存在")
    out_dir = os.path.join(data_root, "exports", "profile_art")
    os.makedirs(out_dir, exist_ok=True)
    fp = os.path.join(out_dir, f"namecard_{card_id}.png")
    ge.atomic_write_bytes(fp, png)
    log(f"[个人名片] 已导出原图 -> {fp}")
    return {"path": fp, "size": len(png)}


# ------------------------------------------------------------------
# 2. Player Avatar Heads (art_ui_avatar_head) & Frames (art_ui_avatar_frame)
# ------------------------------------------------------------------
def list_avatar_items(
    game_root: str,
    data_root: str,
    kind: str,  # "avatar_head" | "avatar_frame"
    *,
    query: str = "",
    only_modified: bool = False,
) -> Dict[str, Any]:
    if kind not in ("avatar_head", "avatar_frame"):
        raise ProfileArtError(f"不支持的类型：{kind}")
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"items": [], "total": 0, "matched": 0, "modified_count": 0}
    bname = AVATAR_HEAD_BUNDLE if kind == "avatar_head" else AVATAR_FRAME_BUNDLE
    meta_key = "heads" if kind == "avatar_head" else "frames"
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, def_cdir = ym.package_dirs(norm, DEF_PKG)
    b = dm.bundle_by_name.get(bname)
    if not b:
        return {"items": [], "total": 0, "matched": 0, "modified_count": 0}
    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        return {"items": [], "total": 0, "matched": 0, "modified_count": 0}

    insp = uap.inspect_bundle_cached(dp, b.fhash)
    meta = _load_profile_meta(norm)[meta_key]
    st = load_profile_art_state(data_root)
    mod_keys = {
        str(e.get("item_key") or "")
        for e in (st.get("entries") or [])
        if e.get("kind") == kind
    }
    dyn_ov = st.get("profilephoto_overrides") or {}

    all_items: List[Dict[str, Any]] = []
    for sp_name, sp in (insp.get("sprites") or {}).items():
        sp_name = str(sp_name or "")
        if not sp_name or sp_name.startswith("sactx-"):
            continue
        info = meta.get(sp_name) or {}
        ov = dyn_ov.get(f"{kind}:{sp_name}")
        spine_res = str(info.get("spine_res") or "")
        default_lbl = f"玩家头像 #{sp_name}" if kind == "avatar_head" else f"玩家头像框 #{sp_name}"
        all_items.append(
            {
                "id": sp_name,
                "name": info.get("name") or default_lbl,
                "desc": info.get("desc") or "",
                "width": int(sp.get("width") or 0),
                "height": int(sp.get("height") or 0),
                "bundle_name": bname,
                "modified": (sp_name in mod_keys) or bool(ov),
                "img_modified": sp_name in mod_keys,
                "spine_res": spine_res,
                "dynamic_bound": str(ov.get("target_spine") or "") if ov else "",
                "orig_spine": str(ov.get("orig_spine") or "") if ov else spine_res,
                "preview_url": f"/api/pa/avatar_preview/{kind}/{sp_name}",
            }
        )
    all_items.sort(key=lambda x: (0, int(x["id"])) if x["id"].isdigit() else (1, x["id"]))

    q = (query or "").strip().lower()
    filtered = []
    for it in all_items:
        if only_modified and not it["modified"]:
            continue
        if q and q not in f"{it['id']} {it['name']} {it['desc']}".lower():
            continue
        filtered.append(it)

    return {
        "kind": kind,
        "bundle_name": bname,
        "items": filtered,
        "total": len(all_items),
        "matched": len(filtered),
        "modified_count": sum(1 for x in all_items if x["modified"]),
    }


def get_avatar_preview_png(
    game_root: str, data_root: str, kind: str, item_id: str
) -> Optional[bytes]:
    if kind not in ("avatar_head", "avatar_frame"):
        return None
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return None
    bname = AVATAR_HEAD_BUNDLE if kind == "avatar_head" else AVATAR_FRAME_BUNDLE
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, def_cdir = ym.package_dirs(norm, DEF_PKG)
    b = dm.bundle_by_name.get(bname)
    if not b:
        return None
    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        return None
    return uap.extract_sprite_or_texture_png_cached(
        dp, b.fhash, str(item_id).strip(), data_root=data_root, bundle_tag=bname
    )


def replace_avatar_item(
    game_root: str,
    data_root: str,
    kind: str,
    item_id: str,
    image_path: str = "",
    *,
    source_item_id: str = "",
    fit_mode: str = "contain",
    log: LogFn = print,
) -> Dict[str, Any]:
    if kind not in ("avatar_head", "avatar_frame"):
        raise ProfileArtError(f"不支持的类型：{kind}")
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        key = str(item_id or "").strip()
        bname = AVATAR_HEAD_BUNDLE if kind == "avatar_head" else AVATAR_FRAME_BUNDLE
        meta_key = "heads" if kind == "avatar_head" else "frames"
        kind_cn = "玩家头像" if kind == "avatar_head" else "玩家头像框"
        meta = _load_profile_meta(norm)[meta_key]
        item_label = (meta.get(key) or {}).get("name") or f"{kind_cn} #{key}"

        if source_item_id:
            src_key = str(source_item_id).strip()
            src_png = get_avatar_preview_png(norm, data_root, kind, src_key)
            if not src_png:
                raise ProfileArtError(f"源{kind_cn} #{src_key} 读取失败")
            src_lbl = (meta.get(src_key) or {}).get("name") or f"{kind_cn} #{src_key}"
            png_bytes = src_png
            source_desc = f"官方互换：{src_lbl} (#{src_key})"
        else:
            png_bytes = _read_image_to_png_bytes(image_path)
            source_desc = os.path.basename(image_path)

        st = load_profile_art_state(data_root)
        custom_fp = _store_custom_png(data_root, kind, key, png_bytes)
        st["entries"] = [
            e
            for e in (st.get("entries") or [])
            if not (e.get("kind") == kind and str(e.get("item_key")) == key)
        ]
        st["entries"].append(
            {
                "id": f"{kind}:{key}",
                "kind": kind,
                "item_key": key,
                "item_name": key,
                "label": f"{kind_cn} · {item_label} (#{key})",
                "bundle_name": bname,
                "custom_png_path": custom_fp,
                "fit_mode": fit_mode,
                "source_desc": source_desc,
                "time": _now_str(),
            }
        )
        _reapply_bundle_patches(norm, data_root, st, bname, f"{kind}_{key}")
        save_profile_art_state(data_root, st)
        log(f"[{kind_cn}] 已替换 {item_label} (#{key}) <- {source_desc}")
        return {"kind": kind, "item_id": key, "label": item_label}


def restore_avatar_item(
    game_root: str, data_root: str, kind: str, item_id: str, log: LogFn = print
) -> Dict[str, Any]:
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        key = str(item_id or "").strip()
        bname = AVATAR_HEAD_BUNDLE if kind == "avatar_head" else AVATAR_FRAME_BUNDLE
        st = load_profile_art_state(data_root)
        before = len(st.get("entries") or [])
        st["entries"] = [
            e
            for e in (st.get("entries") or [])
            if not (e.get("kind") == kind and str(e.get("item_key")) == key)
        ]
        _reapply_bundle_patches(norm, data_root, st, bname, f"restore_{kind}_{key}")
        ov_key = f"{kind}:{key}"
        if ov_key in (st.get("profilephoto_overrides") or {}):
            st["profilephoto_overrides"].pop(ov_key, None)
            st["entries"] = [
                e for e in (st.get("entries") or []) if e.get("id") != f"dyn_bind:{ov_key}"
            ]
            _apply_profilephoto_overrides(norm, data_root, st)
        save_profile_art_state(data_root, st)
        log(f"[玩家装扮] 已还原 {kind} #{key}")
        return {"kind": kind, "item_id": key, "removed": before - len(st["entries"])}


def export_avatar_item(
    game_root: str, data_root: str, kind: str, item_id: str, log: LogFn = print
) -> Dict[str, Any]:
    png = get_avatar_preview_png(game_root, data_root, kind, item_id)
    if not png:
        raise ProfileArtError(f"无法导出 {kind} #{item_id}")
    out_dir = os.path.join(data_root, "exports", "profile_art")
    os.makedirs(out_dir, exist_ok=True)
    fp = os.path.join(out_dir, f"{kind}_{item_id}.png")
    ge.atomic_write_bytes(fp, png)
    log(f"[玩家装扮] 已导出原图 -> {fp}")
    return {"path": fp, "size": len(png)}


# ------------------------------------------------------------------
# 3. Pet Half Portraits (pet_half) & Full Body Art (pet_body)
# ------------------------------------------------------------------
def _get_pet_art_index(game_root: str) -> Dict[str, Any]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"half": {}, "body": {}, "all_pids": [], "monsters": {}}
    ver, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    ck = (norm, ver)
    with _PET_ART_IDX_LOCK:
        hit = _PET_ART_IDX_CACHE.get(ck)
        if hit is not None:
            return hit

    _, def_cdir = ym.package_dirs(norm, DEF_PKG)
    half_map: Dict[str, Tuple[str, bool]] = {}
    body_map: Dict[str, Tuple[str, bool]] = {}

    b_cached: Dict[int, Tuple[str, bool]] = {}
    for b in dm.bundles:
        low = b.name.lower()
        if "art_ui_assets_pet_half_" in low or "art_ui_assets_pet_body_" in low:
            _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
            b_cached[b.index] = (b.name, os.path.isfile(dp))

    for ap, bid in dm.assets:
        info = b_cached.get(bid)
        if not info:
            continue
        low_ap = ap.lower()
        stem = os.path.splitext(os.path.basename(ap))[0]
        if not stem.isdigit():
            continue
        if "/pet/half/" in low_ap:
            half_map[stem] = info
        elif "/pet/body/" in low_ap:
            body_map[stem] = info

    monsters = _load_monsters_map(norm)
    all_pids = sorted(
        set(half_map.keys()) | set(body_map.keys()),
        key=lambda x: int(x),
        reverse=True,
    )
    res = {"half": half_map, "body": body_map, "all_pids": all_pids, "monsters": monsters}
    with _PET_ART_IDX_LOCK:
        _PET_ART_IDX_CACHE.clear()
        _PET_ART_IDX_CACHE[ck] = res
    return res


def list_pet_art(
    game_root: str,
    data_root: str,
    *,
    query: str = "",
    art_filter: str = "all",  # all | both | half | body | modified
    offset: int = 0,
    limit: int = 48,
) -> Dict[str, Any]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"items": [], "total": 0, "matched": 0, "modified_count": 0}
    idx = _get_pet_art_index(norm)
    half_map = idx["half"]
    body_map = idx["body"]
    monsters = idx["monsters"]
    st = load_profile_art_state(data_root)
    mod_half = {str(e.get("item_key")) for e in (st.get("entries") or []) if e.get("kind") == "pet_half"}
    mod_body = {str(e.get("item_key")) for e in (st.get("entries") or []) if e.get("kind") == "pet_body"}

    q = (query or "").strip().lower()
    matched: List[Dict[str, Any]] = []
    for pid in idx["all_pids"]:
        h_info = half_map.get(pid)
        b_info = body_map.get(pid)
        has_h = h_info is not None and h_info[1]
        has_b = b_info is not None and b_info[1]
        mh = pid in mod_half
        mb = pid in mod_body
        if art_filter == "both" and not (has_h and has_b):
            continue
        elif art_filter == "half" and not has_h:
            continue
        elif art_filter == "body" and not has_b:
            continue
        elif art_filter == "modified" and not (mh or mb):
            continue

        nm = (monsters.get(pid) or {}).get("name") or f"精灵 #{pid}"
        if q and q not in f"{pid} {nm}".lower():
            continue
        matched.append(
            {
                "pid": pid,
                "name": nm,
                "has_half": has_h,
                "has_body": has_b,
                "half_bundle": h_info[0] if h_info else "",
                "body_bundle": b_info[0] if b_info else "",
                "half_modified": mh,
                "body_modified": mb,
                "half_url": f"/api/pa/pet_art_preview/pet_half/{pid}" if has_h else "",
                "body_url": f"/api/pa/pet_art_preview/pet_body/{pid}" if has_b else "",
            }
        )

    off = max(0, int(offset))
    lim = max(1, min(120, int(limit)))
    return {
        "items": matched[off : off + lim],
        "total": len(idx["all_pids"]),
        "matched": len(matched),
        "offset": off,
        "limit": lim,
        "modified_count": len(mod_half | mod_body),
        "half_total": len(half_map),
        "body_total": len(body_map),
    }


def get_pet_art_preview_png(
    game_root: str, data_root: str, art_kind: str, pid: str, *, full: bool = False
) -> Optional[bytes]:
    if art_kind not in ("pet_half", "pet_body"):
        return None
    norm = ge.normalize_game_root(game_root)
    pid_s = str(pid or "").strip()
    if not norm or not pid_s.isdigit():
        return None
    idx = _get_pet_art_index(norm)
    m = idx["half"] if art_kind == "pet_half" else idx["body"]
    info = m.get(pid_s)
    if not info:
        return None
    bname = info[0]
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, def_cdir = ym.package_dirs(norm, DEF_PKG)
    b = dm.bundle_by_name.get(bname)
    if not b:
        return None
    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        return None
    raw_png = uap.extract_sprite_or_texture_png_cached(
        dp, b.fhash, pid_s, data_root=data_root, bundle_tag=bname
    )
    if full or not raw_png:
        return raw_png
    im = Image.open(io.BytesIO(raw_png)).convert("RGBA")
    max_s = 320
    if max(im.size) > max_s:
        im.thumbnail((max_s, max_s), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="PNG", compress_level=1)
        return buf.getvalue()
    return raw_png


def replace_pet_art(
    game_root: str,
    data_root: str,
    art_kind: str,  # "pet_half" | "pet_body"
    pid: str,
    image_path: str = "",
    *,
    source_pid: str = "",
    fit_mode: str = "",
    log: LogFn = print,
) -> Dict[str, Any]:
    if art_kind not in ("pet_half", "pet_body"):
        raise ProfileArtError(f"不支持的立绘类型：{art_kind}")
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        pid_s = str(pid or "").strip()
        idx = _get_pet_art_index(norm)
        m = idx["half"] if art_kind == "pet_half" else idx["body"]
        info = m.get(pid_s)
        if not info:
            raise ProfileArtError(f"精灵 #{pid_s} 不存在对应的 {'半身像' if art_kind == 'pet_half' else '全身立绘'}")
        bname = info[0]
        kind_cn = "半身像" if art_kind == "pet_half" else "全身立绘"
        pet_name = (idx["monsters"].get(pid_s) or {}).get("name") or f"精灵 #{pid_s}"
        use_fit = fit_mode or ("cover" if art_kind == "pet_half" else "contain")

        if source_pid:
            src_s = str(source_pid).strip()
            src_png = get_pet_art_preview_png(norm, data_root, art_kind, src_s, full=True)
            if not src_png:
                raise ProfileArtError(f"源精灵 #{src_s} 没有可读取的{kind_cn}")
            src_name = (idx["monsters"].get(src_s) or {}).get("name") or f"精灵 #{src_s}"
            png_bytes = src_png
            source_desc = f"官方互换：{src_name} (#{src_s})"
        else:
            png_bytes = _read_image_to_png_bytes(image_path)
            source_desc = os.path.basename(image_path)

        st = load_profile_art_state(data_root)
        custom_fp = _store_custom_png(data_root, art_kind, pid_s, png_bytes)
        st["entries"] = [
            e
            for e in (st.get("entries") or [])
            if not (e.get("kind") == art_kind and str(e.get("item_key")) == pid_s)
        ]
        st["entries"].append(
            {
                "id": f"{art_kind}:{pid_s}",
                "kind": art_kind,
                "item_key": pid_s,
                "item_name": pid_s,
                "label": f"{kind_cn} · {pet_name} (#{pid_s})",
                "bundle_name": bname,
                "custom_png_path": custom_fp,
                "fit_mode": use_fit,
                "source_desc": source_desc,
                "time": _now_str(),
            }
        )
        _reapply_bundle_patches(norm, data_root, st, bname, f"{art_kind}_{pid_s}")
        save_profile_art_state(data_root, st)
        log(f"[精灵立绘] 已替换 {pet_name} (#{pid_s}) {kind_cn} <- {source_desc}")
        return {"art_kind": art_kind, "pid": pid_s, "name": pet_name}


def swap_pet_art_pair(
    game_root: str,
    data_root: str,
    target_pid: str,
    source_pid: str,
    log: LogFn = print,
) -> Dict[str, Any]:
    """One-click swap both half portrait & full body portrait from source_pid to target_pid."""
    done = []
    idx = _get_pet_art_index(ge.normalize_game_root(game_root) or game_root)
    t_s = str(target_pid).strip()
    s_s = str(source_pid).strip()
    if t_s in idx["half"] and s_s in idx["half"]:
        replace_pet_art(game_root, data_root, "pet_half", t_s, source_pid=s_s, log=log)
        done.append("pet_half")
    if t_s in idx["body"] and s_s in idx["body"]:
        replace_pet_art(game_root, data_root, "pet_body", t_s, source_pid=s_s, log=log)
        done.append("pet_body")
    if not done:
        raise ProfileArtError(f"#{t_s} 与 #{s_s} 之间无可同步互换的半身像或全身立绘")
    return {"target_pid": t_s, "source_pid": s_s, "swapped": done}


def restore_pet_art(
    game_root: str, data_root: str, art_kind: str, pid: str, log: LogFn = print
) -> Dict[str, Any]:
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        pid_s = str(pid or "").strip()
        st = load_profile_art_state(data_root)
        target_bundles = {
            str(e.get("bundle_name") or "")
            for e in (st.get("entries") or [])
            if e.get("kind") == art_kind and str(e.get("item_key")) == pid_s
        }
        before = len(st.get("entries") or [])
        st["entries"] = [
            e
            for e in (st.get("entries") or [])
            if not (e.get("kind") == art_kind and str(e.get("item_key")) == pid_s)
        ]
        for bname in target_bundles:
            if bname:
                _reapply_bundle_patches(norm, data_root, st, bname, f"restore_{art_kind}_{pid_s}")
        save_profile_art_state(data_root, st)
        log(f"[精灵立绘] 已还原 #{pid_s} ({art_kind})")
        return {"art_kind": art_kind, "pid": pid_s, "removed": before - len(st["entries"])}


def export_pet_art(
    game_root: str, data_root: str, art_kind: str, pid: str, log: LogFn = print
) -> Dict[str, Any]:
    png = get_pet_art_preview_png(game_root, data_root, art_kind, pid, full=True)
    if not png:
        raise ProfileArtError(f"无法导出 #{pid} 的 {art_kind}")
    out_dir = os.path.join(data_root, "exports", "profile_art")
    os.makedirs(out_dir, exist_ok=True)
    fp = os.path.join(out_dir, f"{art_kind}_{pid}.png")
    ge.atomic_write_bytes(fp, png)
    log(f"[精灵立绘] 已导出原图 -> {fp}")
    return {"path": fp, "size": len(png)}


# ------------------------------------------------------------------
# 4. Emojis / Expressions (`art_ui_expression` 81 static + Spine emo)
# ------------------------------------------------------------------
def _unpremultiply_rgba(im: Image.Image) -> Image.Image:
    im = im.convert("RGBA")
    px = bytearray(im.tobytes())
    for i in range(0, len(px), 4):
        a = px[i + 3]
        if 0 < a < 255:
            px[i] = min(255, (px[i] * 255 + (a >> 1)) // a)
            px[i + 1] = min(255, (px[i + 1] * 255 + (a >> 1)) // a)
            px[i + 2] = min(255, (px[i + 2] * 255 + (a >> 1)) // a)
    return Image.frombytes("RGBA", im.size, bytes(px))


def _premultiply_rgba(im: Image.Image) -> Image.Image:
    im = im.convert("RGBA")
    px = bytearray(im.tobytes())
    for i in range(0, len(px), 4):
        a = px[i + 3]
        if a == 0:
            px[i] = px[i + 1] = px[i + 2] = 0
        elif a < 255:
            px[i] = (px[i] * a + 127) // 255
            px[i + 1] = (px[i + 1] * a + 127) // 255
            px[i + 2] = (px[i + 2] * a + 127) // 255
    return Image.frombytes("RGBA", im.size, bytes(px))


def list_emojis(
    game_root: str,
    data_root: str,
    *,
    query: str = "",
    filter_mode: str = "all",
) -> Dict[str, Any]:
    """List all static emojis in `art_ui_expression` (81+) plus dynamic Spine emojis."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"items": [], "dynamic_spines": [], "total": 0, "matched": 0, "modified_count": 0}
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, def_cdir = ym.package_dirs(norm, DEF_PKG)
    b = dm.bundle_by_name.get(EXPRESSION_BUNDLE)
    if not b:
        return {"items": [], "dynamic_spines": [], "total": 0, "matched": 0, "modified_count": 0}
    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        return {"items": [], "dynamic_spines": [], "total": 0, "matched": 0, "modified_count": 0}

    insp = uap.inspect_bundle_cached(dp, b.fhash)
    meta = _load_profile_meta(norm).get("emojis") or {}
    st = load_profile_art_state(data_root)
    mod_keys = {
        str(e.get("item_key") or "")
        for e in (st.get("entries") or [])
        if e.get("kind") == "emoji"
    }
    dyn_ov = st.get("profilephoto_overrides") or {}

    all_items: List[Dict[str, Any]] = []
    for sp_name, sp in (insp.get("sprites") or {}).items():
        sp_name = str(sp_name or "")
        if not sp_name or sp_name.startswith("sactx-"):
            continue
        info = meta.get(sp_name) or {}
        is_classic = sp_name.startswith("1_")
        ov = dyn_ov.get(f"emoji:{sp_name}")
        spine_res = str(info.get("spine_res") or "")
        default_name = (
            f"经典表情 #{sp_name.split('_', 1)[1]}"
            if is_classic and "_" in sp_name
            else f"表情 #{sp_name}"
        )
        all_items.append(
            {
                "id": sp_name,
                "name": info.get("name") or default_name,
                "desc": info.get("desc") or ("游戏默认基础表情" if is_classic else ""),
                "is_classic": is_classic,
                "in_profilephoto": sp_name in meta,
                "width": int(sp.get("width") or 0),
                "height": int(sp.get("height") or 0),
                "bundle_name": EXPRESSION_BUNDLE,
                "modified": (sp_name in mod_keys) or bool(ov),
                "img_modified": sp_name in mod_keys,
                "spine_res": spine_res,
                "dynamic_bound": str(ov.get("target_spine") or "") if ov else "",
                "orig_spine": str(ov.get("orig_spine") or "") if ov else spine_res,
                "preview_url": f"/api/pa/emoji_preview/{sp_name}",
            }
        )

    def _emo_sort(x: Dict[str, Any]):
        s = x["id"]
        if s.startswith("1_") and s[2:].isdigit():
            return (0, int(s[2:]), s)
        if s.isdigit():
            return (1, int(s), s)
        return (2, 0, s)

    all_items.sort(key=_emo_sort)

    q = (query or "").strip().lower()
    fm = (filter_mode or "all").strip().lower()
    filtered = []
    for it in all_items:
        if fm == "modified" and not it["modified"]:
            continue
        if fm == "classic" and not it["is_classic"]:
            continue
        if fm == "dynamic" and not it["spine_res"]:
            continue
        if fm == "event" and it["is_classic"]:
            continue
        if q and q not in f"{it['id']} {it['name']} {it['desc']} {it['spine_res']}".lower():
            continue
        filtered.append(it)

    dyn_list = list_dynamic_spines(norm, data_root, category="emoji").get("items") or []
    return {
        "bundle_name": EXPRESSION_BUNDLE,
        "items": filtered,
        "dynamic_spines": dyn_list,
        "total": len(all_items),
        "matched": len(filtered),
        "modified_count": sum(1 for x in all_items if x["modified"]),
    }


def get_emoji_preview_png(
    game_root: str, data_root: str, item_id: str
) -> Optional[bytes]:
    norm = ge.normalize_game_root(game_root)
    key = str(item_id or "").strip()
    if not norm or not key:
        return None
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, def_cdir = ym.package_dirs(norm, DEF_PKG)
    b = dm.bundle_by_name.get(EXPRESSION_BUNDLE)
    if not b:
        return None
    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        return None
    return uap.extract_sprite_or_texture_png_cached(
        dp, b.fhash, key, data_root=data_root, bundle_tag=EXPRESSION_BUNDLE
    )


def replace_emoji(
    game_root: str,
    data_root: str,
    item_id: str,
    image_path: str = "",
    *,
    source_id: str = "",
    fit_mode: str = "contain",
    log: LogFn = print,
) -> Dict[str, Any]:
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        key = str(item_id or "").strip()
        if not key:
            raise ProfileArtError("请指定目标表情 ID")
        meta = _load_profile_meta(norm).get("emojis") or {}
        t_name = (meta.get(key) or {}).get("name") or f"表情 #{key}"

        if source_id:
            src_key = str(source_id).strip()
            src_png = get_emoji_preview_png(norm, data_root, src_key)
            if not src_png:
                raise ProfileArtError(f"无法读取源表情 #{src_key} 的贴图")
            s_name = (meta.get(src_key) or {}).get("name") or f"表情 #{src_key}"
            png_bytes = src_png
            source_desc = f"官方互换：{s_name} (#{src_key})"
        else:
            png_bytes = _read_image_to_png_bytes(image_path)
            source_desc = os.path.basename(image_path)

        st = load_profile_art_state(data_root)
        custom_fp = _store_custom_png(data_root, "emoji", key, png_bytes)
        st["entries"] = [
            e
            for e in (st.get("entries") or [])
            if not (e.get("kind") == "emoji" and str(e.get("item_key")) == key)
        ]
        st["entries"].append(
            {
                "id": f"emoji:{key}",
                "kind": "emoji",
                "item_key": key,
                "item_name": key,
                "label": f"游戏表情 · {t_name} (#{key})",
                "bundle_name": EXPRESSION_BUNDLE,
                "custom_png_path": custom_fp,
                "fit_mode": fit_mode or "contain",
                "source_desc": source_desc,
                "time": _now_str(),
            }
        )
        _reapply_bundle_patches(norm, data_root, st, EXPRESSION_BUNDLE, f"emoji_{key}")
        save_profile_art_state(data_root, st)
        log(f"[表情包工坊] 已替换表情 {t_name} (#{key}) <- {source_desc}")
        return {"item_id": key, "name": t_name, "source": source_desc}


def restore_emoji(
    game_root: str, data_root: str, item_id: str, log: LogFn = print
) -> Dict[str, Any]:
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        key = str(item_id or "").strip()
        st = load_profile_art_state(data_root)
        before = len(st.get("entries") or [])
        st["entries"] = [
            e
            for e in (st.get("entries") or [])
            if not (e.get("kind") == "emoji" and str(e.get("item_key")) == key)
        ]
        _reapply_bundle_patches(norm, data_root, st, EXPRESSION_BUNDLE, f"restore_emoji_{key}")
        ov_key = f"emoji:{key}"
        removed_ov = False
        if ov_key in (st.get("profilephoto_overrides") or {}):
            st["profilephoto_overrides"].pop(ov_key, None)
            st["entries"] = [
                e for e in (st.get("entries") or []) if e.get("id") != f"dyn_bind:{ov_key}"
            ]
            _apply_profilephoto_overrides(norm, data_root, st)
            removed_ov = True
        save_profile_art_state(data_root, st)
        log(f"[表情包工坊] 已还原表情 #{key}")
        return {"item_id": key, "removed": (before - len(st["entries"])) + (1 if removed_ov else 0)}


def export_emoji(
    game_root: str, data_root: str, item_id: str, log: LogFn = print
) -> Dict[str, Any]:
    png = get_emoji_preview_png(game_root, data_root, item_id)
    if not png:
        raise ProfileArtError(f"无法导出表情 #{item_id}")
    meta = _load_profile_meta(game_root).get("emojis") or {}
    nm = (meta.get(str(item_id)) or {}).get("name") or ""
    safe_nm = re.sub(r'[\\/:*?"<>|\s]+', "_", nm).strip("_")
    fname = f"emoji_{item_id}_{safe_nm}.png" if safe_nm else f"emoji_{item_id}.png"
    out_dir = os.path.join(data_root, "exports", "emojis")
    os.makedirs(out_dir, exist_ok=True)
    fp = os.path.join(out_dir, fname)
    ge.atomic_write_bytes(fp, png)
    log(f"[表情包工坊] 已导出表情 PNG -> {fp}")
    return {"path": fp, "size": len(png)}


def export_all_emojis(
    game_root: str, data_root: str, log: LogFn = print
) -> Dict[str, Any]:
    """Batch-export all static emojis from `art_ui_expression` to `userdata/exports/emojis/`."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise ProfileArtError("游戏目录无效")
    lst = list_emojis(norm, data_root).get("items") or []
    out_dir = os.path.join(data_root, "exports", "emojis")
    os.makedirs(out_dir, exist_ok=True)
    exported = 0
    for it in lst:
        eid = it["id"]
        png = get_emoji_preview_png(norm, data_root, eid)
        if not png:
            continue
        safe_nm = re.sub(r'[\\/:*?"<>|\s]+', "_", str(it.get("name") or "")).strip("_")
        fname = f"emoji_{eid}_{safe_nm}.png" if safe_nm else f"emoji_{eid}.png"
        ge.atomic_write_bytes(os.path.join(out_dir, fname), png)
        exported += 1
    log(f"[表情包工坊] 已批量导出 {exported} 枚游戏表情至 {out_dir}")
    return {"dir": out_dir, "exported": exported}


# ------------------------------------------------------------------
# 5. Dynamic Spine NameCards / Avatar Heads / Avatar Frames / Emojis
# ------------------------------------------------------------------
def _resolve_dynamic_spine_target(
    dm: ym.ParsedManifest, def_cdir: str, category: str, spine_key: str
) -> Optional[Dict[str, Any]]:
    """Locate the actual bundle containing `.skel`, `.atlas`, and `Texture2D` for a dynamic Spine."""
    spec = _DYNAMIC_CATEGORY_META.get(category)
    if not spec:
        return None
    prefix = spec["prefix"]
    target_skel_path = f"{prefix}{spine_key}/{spine_key}_SkeletonData.asset"
    rec = dm.find_asset_record(target_skel_path)
    if not rec:
        return None
    cand_bids = [rec.bundle_id] + list(rec.depend_ids or [])
    seen = set()
    for bid in cand_bids:
        if bid in seen or not (0 <= bid < len(dm.bundles)):
            continue
        seen.add(bid)
        b = dm.bundles[bid]
        _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
        if not os.path.isfile(dp):
            continue
        try:
            with open(dp, "rb") as f:
                env = UnityPy.load(f.read())
            has_skel = False
            has_atlas = False
            tex_names: List[Dict[str, Any]] = []
            for o in env.objects:
                if o.type.name == "TextAsset":
                    d = o.read()
                    nm = str(d.m_Name or "")
                    if nm.endswith(".skel"):
                        has_skel = True
                    elif nm.endswith(".atlas"):
                        has_atlas = True
                elif o.type.name == "Texture2D":
                    t = o.read()
                    tex_names.append(
                        {"name": str(t.m_Name), "width": int(t.m_Width), "height": int(t.m_Height)}
                    )
            if has_skel and has_atlas and tex_names:
                tex_names.sort(key=lambda x: x["name"])
                return {
                    "category": category,
                    "spine_key": spine_key,
                    "bundle": b,
                    "bundle_name": b.name,
                    "bundle_path": dp,
                    "textures": tex_names,
                }
        except Exception:
            continue
    return None


def list_dynamic_spines(
    game_root: str, data_root: str, *, category: str = ""
) -> Dict[str, Any]:
    """Dynamically discover all Spine NameCards / Avatar Heads / Avatar Frames / Emojis."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"items": [], "counts": {}}
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, def_cdir = ym.package_dirs(norm, DEF_PKG)
    meta_all = _load_profile_meta(norm)
    st = load_profile_art_state(data_root)
    mod_tex_keys = {
        str(e.get("item_key") or "")
        for e in (st.get("entries") or [])
        if e.get("kind") == "dynamic_spine_tex"
    }

    # Build reverse index: (category, spine_res) -> profilephoto row
    spine_to_meta: Dict[Tuple[str, str], Dict[str, Any]] = {}
    cat_bucket = {
        "namecard": "namecards",
        "avatar_head": "heads",
        "avatar_frame": "frames",
        "emoji": "emojis",
    }
    for cat, bkey in cat_bucket.items():
        for icon_id, info in (meta_all.get(bkey) or {}).items():
            sr = str(info.get("spine_res") or "").strip()
            if sr:
                spine_to_meta[(cat, sr)] = info

    cats = [category] if category in _DYNAMIC_CATEGORY_META else list(_DYNAMIC_CATEGORY_META.keys())
    items: List[Dict[str, Any]] = []
    counts: Dict[str, int] = {k: 0 for k in _DYNAMIC_CATEGORY_META}

    for cat in cats:
        spec = _DYNAMIC_CATEGORY_META[cat]
        prefix = spec["prefix"]
        spine_keys = sorted(
            {
                ap[len(prefix) :].split("/", 1)[0]
                for ap, _ in dm.assets
                if ap.startswith(prefix) and ap.endswith("_SkeletonData.asset")
            }
        )
        for sk in spine_keys:
            resolved = _resolve_dynamic_spine_target(dm, def_cdir, cat, sk)
            if not resolved:
                continue
            info = spine_to_meta.get((cat, sk)) or {}
            icon_id = str(info.get("icon") or "")
            cover_url = ""
            if icon_id:
                if cat == "namecard":
                    cover_url = f"/api/pa/namecard_preview/{icon_id}"
                elif cat in ("avatar_head", "avatar_frame"):
                    cover_url = f"/api/pa/avatar_preview/{cat}/{icon_id}"
                elif cat == "emoji":
                    cover_url = f"/api/pa/emoji_preview/{icon_id}"
            texs = resolved["textures"]
            if not cover_url and texs:
                cover_url = f"/api/pa/dynamic_spine_tex/{cat}/{sk}/{texs[0]['name']}?unpma=1"
            counts[cat] = counts.get(cat, 0) + 1
            items.append(
                {
                    "category": cat,
                    "category_label": spec["label"],
                    "spine_key": sk,
                    "name": info.get("name") or f"{spec['label']} · {sk}",
                    "desc": info.get("desc") or f"Spine 4.0 动态资源 ({sk})",
                    "icon_id": icon_id,
                    "bundle_name": resolved["bundle_name"],
                    "size_bytes": int(resolved["bundle"].fsize),
                    "textures": texs,
                    "cover_url": cover_url,
                    "modified": any(f"{cat}:{sk}:{t['name']}" in mod_tex_keys for t in texs),
                }
            )
    return {"items": items, "counts": counts}


def _extract_dynamic_prefab_viewport(
    dm: ym.ManifestData,
    def_cdir: str,
    category: str,
    spine_key: str,
    resolved_bundle_name: str,
) -> Dict[str, Any]:
    """Read official Unity Prefab Mask + SkeletonGraphic RectTransform viewport for accurate framing."""
    prefab_bn = resolved_bundle_name
    if category == "namecard":
        klow = str(spine_key or "").lower()
        for cand in (
            f"game_spine_namecard_cardbg_{klow}",
            f"game_spine_namecard_smallcard_{klow}",
        ):
            if cand in dm.bundle_by_name:
                prefab_bn = cand
                break
    b = dm.bundle_by_name.get(prefab_bn)
    if not b:
        return {}
    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        return {}
    try:
        with open(dp, "rb") as f:
            env = UnityPy.load(f.read())
    except Exception:
        return {}

    rts: Dict[int, Dict[str, Any]] = {}
    rt_by_go: Dict[int, Dict[str, Any]] = {}
    spine_go: Optional[int] = None
    mask_go: Optional[int] = None
    starting_anim = ""

    for o in env.objects:
        if o.type.name == "RectTransform":
            try:
                t = o.read_typetree()
            except Exception:
                continue
            rts[o.path_id] = t
            go_pid = (t.get("m_GameObject") or {}).get("m_PathID")
            if go_pid:
                rt_by_go[go_pid] = t
        elif o.type.name == "MonoBehaviour":
            try:
                t = o.read_typetree()
            except Exception:
                continue
            if "startingAnimation" in t and "skeletonDataAsset" in t:
                spine_go = (t.get("m_GameObject") or {}).get("m_PathID")
                sa = str(t.get("startingAnimation") or "").strip()
                if sa:
                    starting_anim = sa
            if "m_ShowMaskGraphic" in t or "m_Padding" in t:
                mask_go = (t.get("m_GameObject") or {}).get("m_PathID")

    out: Dict[str, Any] = {
        "prefab_bundle": prefab_bn,
        "starting_animation": starting_anim,
        "has_mask": mask_go is not None,
    }
    sp_rt = rt_by_go.get(spine_go) if spine_go else None
    if sp_rt:
        sx = float((sp_rt.get("m_LocalScale") or {}).get("x") or 1.0)
        sy = float((sp_rt.get("m_LocalScale") or {}).get("y") or 1.0)
        px = float((sp_rt.get("m_AnchoredPosition") or {}).get("x") or 0.0)
        py = float((sp_rt.get("m_AnchoredPosition") or {}).get("y") or 0.0)
        # Find mask or parent container RectTransform
        ref_rt = rt_by_go.get(mask_go) if mask_go else None
        if not ref_rt:
            father_pid = (sp_rt.get("m_Father") or {}).get("m_PathID")
            if father_pid:
                ref_rt = rts.get(father_pid)
        if ref_rt and abs(sx) > 1e-4 and abs(sy) > 1e-4:
            mw = float((ref_rt.get("m_SizeDelta") or {}).get("x") or 0.0)
            mh = float((ref_rt.get("m_SizeDelta") or {}).get("y") or 0.0)
            out["mask_w"] = mw
            out["mask_h"] = mh
            out["spine_scale_x"] = sx
            out["spine_scale_y"] = sy
            out["spine_pos_x"] = px
            out["spine_pos_y"] = py
            # Namecards have fixed 1344x736 / 1344x640 UI mask containers; avatars stretch at runtime
            if category == "namecard" and mw >= 400 and mh >= 200:
                out["vp_w"] = abs(mw / sx)
                out["vp_h"] = abs(mh / sy)
                out["vp_cx"] = -px / sx
                out["vp_cy"] = -py / sy
    return out


def get_dynamic_spine_bundle_data(
    game_root: str, category: str, spine_key: str
) -> Dict[str, Any]:
    """Extract `.skel` (base64), `.atlas` (text), and texture page names for Spine 4.0 WebGL preview."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise ProfileArtError("游戏目录无效")
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, def_cdir = ym.package_dirs(norm, DEF_PKG)
    resolved = _resolve_dynamic_spine_target(dm, def_cdir, category, spine_key)
    if not resolved:
        raise ProfileArtError(f"未找到动态 Spine 资源：{category}/{spine_key}")

    with open(resolved["bundle_path"], "rb") as f:
        env = UnityPy.load(f.read())
    skel_b64 = ""
    atlas_text = ""
    tex_pages: List[str] = []
    for o in env.objects:
        if o.type.name == "TextAsset":
            d = o.read()
            nm = str(d.m_Name or "")
            _, _, raw = sfx._extract_textasset_script(o.get_raw_data())
            if nm.endswith(".skel"):
                skel_b64 = base64.b64encode(raw).decode("ascii")
            elif nm.endswith(".atlas"):
                atlas_text = raw.decode("utf-8", errors="replace")
        elif o.type.name == "Texture2D":
            t = o.read()
            tex_pages.append(str(t.m_Name))
    if not skel_b64 or not atlas_text:
        raise ProfileArtError(f"动态 Spine {spine_key} 缺少 .skel 或 .atlas 数据")
    prefab_vp = _extract_dynamic_prefab_viewport(
        dm, def_cdir, category, spine_key, resolved["bundle_name"]
    )
    return {
        "category": category,
        "spine_key": spine_key,
        "bundle_name": resolved["bundle_name"],
        "skel_b64": skel_b64,
        "atlas_text": atlas_text,
        "textures": sorted(tex_pages),
        "tex_url_prefix": f"/api/pa/dynamic_spine_tex/{category}/{spine_key}/",
        "prefab_viewport": prefab_vp,
    }


def get_dynamic_spine_tex_png(
    game_root: str,
    data_root: str,
    category: str,
    spine_key: str,
    tex_name: str,
    *,
    unpremultiply: bool = False,
) -> Optional[bytes]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return None
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, def_cdir = ym.package_dirs(norm, DEF_PKG)
    resolved = _resolve_dynamic_spine_target(dm, def_cdir, category, spine_key)
    if not resolved:
        return None
    clean_tex = os.path.splitext(str(tex_name or "").strip())[0]
    with open(resolved["bundle_path"], "rb") as f:
        env = UnityPy.load(f.read())
    for o in env.objects:
        if o.type.name == "Texture2D":
            t = o.read()
            if str(t.m_Name) == clean_tex or not clean_tex:
                im = t.image.convert("RGBA")
                if unpremultiply:
                    im = _unpremultiply_rgba(im)
                buf = io.BytesIO()
                im.save(buf, format="PNG")
                return buf.getvalue()
    return None


def export_dynamic_spine_textures(
    game_root: str, data_root: str, category: str, spine_key: str, log: LogFn = print
) -> Dict[str, Any]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise ProfileArtError("游戏目录无效")
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, def_cdir = ym.package_dirs(norm, DEF_PKG)
    resolved = _resolve_dynamic_spine_target(dm, def_cdir, category, spine_key)
    if not resolved:
        raise ProfileArtError(f"未找到动态 Spine：{category}/{spine_key}")
    out_dir = os.path.join(data_root, "exports", "dynamic_spines", f"{category}_{spine_key}")
    os.makedirs(out_dir, exist_ok=True)
    paths: List[str] = []
    for tinfo in resolved["textures"]:
        tname = tinfo["name"]
        png = get_dynamic_spine_tex_png(norm, data_root, category, spine_key, tname, unpremultiply=True)
        if png:
            fp = os.path.join(out_dir, f"{tname}.png")
            ge.atomic_write_bytes(fp, png)
            paths.append(fp)
    log(f"[动态装扮] 已导出 {spine_key} 共 {len(paths)} 页高清直通图集 -> {out_dir}")
    return {"dir": out_dir, "paths": paths, "count": len(paths)}


def replace_dynamic_spine_texture(
    game_root: str,
    data_root: str,
    category: str,
    spine_key: str,
    tex_name: str,
    image_path: str,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Replace one Texture2D atlas page inside a dynamic Spine bundle (auto-premultiplies alpha)."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
        _, def_cdir = ym.package_dirs(norm, DEF_PKG)
        resolved = _resolve_dynamic_spine_target(dm, def_cdir, category, spine_key)
        if not resolved:
            raise ProfileArtError(f"未找到动态 Spine：{category}/{spine_key}")
        clean_tex = os.path.splitext(str(tex_name or "").strip())[0]
        valid_names = {t["name"] for t in resolved["textures"]}
        if clean_tex not in valid_names:
            raise ProfileArtError(f"图集页名无效：{clean_tex}（可选：{', '.join(sorted(valid_names))}）")

        src_im = Image.open(image_path).convert("RGBA")
        pma_im = _premultiply_rgba(src_im)
        buf = io.BytesIO()
        pma_im.save(buf, format="PNG")
        pma_png = buf.getvalue()

        bname = resolved["bundle_name"]
        st = load_profile_art_state(data_root)
        item_key = f"{category}:{spine_key}:{clean_tex}"
        custom_fp = _store_custom_png(data_root, "dyn_spine", item_key, pma_png)
        st["entries"] = [
            e
            for e in (st.get("entries") or [])
            if not (e.get("kind") == "dynamic_spine_tex" and str(e.get("item_key")) == item_key)
        ]
        spec_lbl = (_DYNAMIC_CATEGORY_META.get(category) or {}).get("label", "动态装扮")
        st["entries"].append(
            {
                "id": f"dynamic_spine_tex:{item_key}",
                "kind": "dynamic_spine_tex",
                "item_key": item_key,
                "item_name": clean_tex,
                "category": category,
                "spine_key": spine_key,
                "label": f"{spec_lbl}图集 · {spine_key}/{clean_tex}",
                "bundle_name": bname,
                "custom_png_path": custom_fp,
                "fit_mode": "stretch",
                "source_desc": os.path.basename(image_path),
                "time": _now_str(),
            }
        )
        _reapply_bundle_patches(norm, data_root, st, bname, f"dyn_tex_{spine_key}_{clean_tex}")
        save_profile_art_state(data_root, st)
        log(f"[动态装扮] 已替换 {spec_lbl} {spine_key} 图集页 {clean_tex} <- {os.path.basename(image_path)}")
        return {"category": category, "spine_key": spine_key, "tex_name": clean_tex}


def restore_dynamic_spine_texture(
    game_root: str,
    data_root: str,
    category: str,
    spine_key: str,
    tex_name: str = "",
    log: LogFn = print,
) -> Dict[str, Any]:
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        st = load_profile_art_state(data_root)
        prefix = f"{category}:{spine_key}:"
        clean_tex = os.path.splitext(str(tex_name or "").strip())[0]
        target_bundles = set()
        new_entries = []
        removed = 0
        for e in st.get("entries") or []:
            if e.get("kind") == "dynamic_spine_tex":
                ik = str(e.get("item_key") or "")
                match = (ik == f"{prefix}{clean_tex}") if clean_tex else ik.startswith(prefix)
                if match:
                    if e.get("bundle_name"):
                        target_bundles.add(str(e["bundle_name"]))
                    removed += 1
                    continue
            new_entries.append(e)
        st["entries"] = new_entries
        for bn in target_bundles:
            _reapply_bundle_patches(norm, data_root, st, bn, f"restore_dyn_{spine_key}")
        save_profile_art_state(data_root, st)
        log(f"[动态装扮] 已还原 {spine_key} 图集修改 ({removed} 项)")
        return {"removed": removed}


# ------------------------------------------------------------------
# 6. Static -> Dynamic Spine Upgrade via `ConfigPackage/profilephoto.bytes`
# ------------------------------------------------------------------
def _apply_profilephoto_overrides(
    game_root: str, data_root: str, st: Dict[str, Any]
) -> Dict[str, Any]:
    """Patch only `profilephoto.bytes` inside live ConfigPackage, preserving all other table mods."""
    ver, cmp_, chp, raw_cm, cm = ym.load_package_manifest(game_root, CFG_PKG)
    _, cc = ym.package_dirs(game_root, CFG_PKG)
    if not cm.bundles:
        raise ProfileArtError("ConfigPackage 清单异常")
    b = cm.bundles[0]
    _, dp, _ = ym.bundle_cache_paths(cc, b.fhash)
    if not os.path.isfile(dp):
        raise ProfileArtError("本地未找到 ConfigPackage 缓存文件")

    ge.preserve_original_bundle(data_root, CFG_PKG, b.fhash, dp)
    orig_rec = _record_orig_bundle(st, CFG_PKG, b.name, b.fhash, b.fcrc, b.fsize)

    overrides = st.get("profilephoto_overrides") or {}
    bak_dir = os.path.join(data_root, "backup", "profile_art_orig")
    os.makedirs(bak_dir, exist_ok=True)
    orig_pp_fp = os.path.join(bak_dir, f"profilephoto_{orig_rec['orig_fhash']}.bytes")

    # Fast exact restore when no overrides remain and no other module modified ConfigPackage
    if not overrides:
        if (
            st.get("last_cfg_fhash")
            and b.fhash == st.get("last_cfg_fhash")
            and orig_rec.get("orig_fhash")
        ):
            ofh = orig_rec["orig_fhash"]
            ofc = orig_rec["orig_fcrc"]
            ofs = int(orig_rec["orig_fsize"])
            _, odp, oip = ym.bundle_cache_paths(cc, ofh)
            if not os.path.isfile(odp):
                bak_bundle = os.path.join(data_root, "backup", "orig", CFG_PKG, f"{ofh}.bundle")
                if os.path.isfile(bak_bundle):
                    os.makedirs(os.path.dirname(odp), exist_ok=True)
                    with open(bak_bundle, "rb") as rf:
                        ge.atomic_write_bytes(odp, rf.read())
                    ge.atomic_write_bytes(oip, ym.build_cache_info_bytes(ofc, ofs))
            if os.path.isfile(odp):
                new_cm = ym.patch_manifest_bytes(raw_cm, [(b, ofh, ofc, ofs)])
                ge.atomic_write_bytes(cmp_, new_cm)
                ge.atomic_write_bytes(chp, ym.compute_md5(new_cm).encode("ascii"))
                st["last_cfg_fhash"] = ""
                st.get("orig_bundles", {}).pop(f"{CFG_PKG}:{b.name}", None)
                with _PROFILE_CFG_CACHE_LOCK:
                    _PROFILE_CFG_CACHE.clear()
                return {"restored": True, "exact": True, "fhash": ofh}
        if not os.path.isfile(orig_pp_fp):
            st["last_cfg_fhash"] = ""
            st.get("orig_bundles", {}).pop(f"{CFG_PKG}:{b.name}", None)
            return {"restored": True, "exact": False, "fhash": b.fhash}

    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    target_obj = None
    for o in env.objects:
        if o.type.name == "TextAsset":
            d = o.read()
            if str(d.m_Name) == "profilephoto":
                target_obj = o
                break
    if target_obj is None:
        raise ProfileArtError("ConfigPackage 中未找到 profilephoto.bytes")

    orig_ta = target_obj.get_raw_data()
    _, _, live_script = sfx._extract_textasset_script(orig_ta)
    if not os.path.isfile(orig_pp_fp):
        ge.atomic_write_bytes(orig_pp_fp, live_script)

    with open(orig_pp_fp, "rb") as f:
        base_script = f.read()

    if not overrides:
        new_script = base_script
    else:
        ver_b, recs = parse_profilephoto_records(base_script)
        u4_to_cat = {1: "avatar_head", 2: "avatar_frame", 3: "namecard", 6: "emoji"}
        for r in recs:
            cat = u4_to_cat.get(int(r["u4"]))
            if not cat:
                continue
            ov = overrides.get(f"{cat}:{r['icon']}")
            if ov is not None:
                r["s3"] = str(ov.get("target_spine") or "")
        new_script = build_profilephoto_bytes(ver_b, recs)

    if new_script == live_script:
        with _PROFILE_CFG_CACHE_LOCK:
            _PROFILE_CFG_CACHE.clear()
        return {"restored": not bool(overrides), "fhash": b.fhash}

    target_obj.set_raw_data(sfx._rebuild_textasset_raw(orig_ta, new_script))
    new_cfg_bytes = bytes(env.file.save(packer="lz4"))
    nfh, nfc, nfs = _write_cache_bundle(cc, new_cfg_bytes)
    new_cm = ym.patch_manifest_bytes(raw_cm, [(b, nfh, nfc, nfs)])
    ge.atomic_write_bytes(cmp_, new_cm)
    ge.atomic_write_bytes(chp, ym.compute_md5(new_cm).encode("ascii"))
    st["last_cfg_fhash"] = nfh if overrides else ""
    if not overrides:
        st.get("orig_bundles", {}).pop(f"{CFG_PKG}:{b.name}", None)
    for e in st.get("entries") or []:
        if e.get("kind") == "dynamic_bind":
            e["new_fhash"] = nfh
    with _PROFILE_CFG_CACHE_LOCK:
        _PROFILE_CFG_CACHE.clear()
    return {"restored": not bool(overrides), "fhash": nfh}


def bind_dynamic_spine(
    game_root: str,
    data_root: str,
    category: str,
    item_id: str,
    spine_key: str,
    *,
    sync_cover: bool = True,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Upgrade any static NameCard / Avatar Head / Avatar Frame / Emoji to an official Spine dynamic asset."""
    if category not in _DYNAMIC_CATEGORY_META:
        raise ProfileArtError(f"不支持的动态绑定类别：{category}")
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        key = str(item_id or "").strip()
        sk = str(spine_key or "").strip()
        if not key or not key.isdigit():
            raise ProfileArtError("仅支持对带有配置表数字编号的条目绑定动态 Spine（经典基础表情 1_1~1_24 仅支持图片替换）")
        dyn_items = list_dynamic_spines(norm, data_root, category=category).get("items") or []
        src_dyn = next((x for x in dyn_items if x["spine_key"] == sk), None)
        if not src_dyn:
            raise ProfileArtError(f"未找到该类别的动态 Spine：{sk}")

        meta_all = _load_profile_meta(norm)
        bkey = {"namecard": "namecards", "avatar_head": "heads", "avatar_frame": "frames", "emoji": "emojis"}[category]
        target_info = (meta_all.get(bkey) or {}).get(key)
        if not target_info:
            raise ProfileArtError(f"配置表 profilephoto 中未找到 #{key}（无法绑定动态 Spine）")

        st = load_profile_art_state(data_root)
        ov_key = f"{category}:{key}"
        orig_spine = (
            str((st.get("profilephoto_overrides") or {}).get(ov_key, {}).get("orig_spine", ""))
            if ov_key in (st.get("profilephoto_overrides") or {})
            else str(target_info.get("spine_res") or "")
        )
        t_name = target_info.get("name") or f"#{key}"
        s_name = src_dyn.get("name") or sk
        cat_cn = _DYNAMIC_CATEGORY_META[category]["label"]

        st.setdefault("profilephoto_overrides", {})[ov_key] = {
            "category": category,
            "item_id": key,
            "item_name": t_name,
            "orig_spine": orig_spine,
            "target_spine": sk,
            "spine_name": s_name,
            "time": _now_str(),
        }
        st["entries"] = [
            e for e in (st.get("entries") or []) if e.get("id") != f"dyn_bind:{ov_key}"
        ]
        st["entries"].append(
            {
                "id": f"dyn_bind:{ov_key}",
                "kind": "dynamic_bind",
                "category": category,
                "item_key": key,
                "ov_key": ov_key,
                "label": f"✨ {cat_cn}升级 · {t_name} (#{key}) → {s_name}",
                "bundle_name": "pgame_configs_bytes",
                "target_spine": sk,
                "source_desc": f"动态 Spine：{s_name} ({sk})",
                "time": _now_str(),
            }
        )
        wr = _apply_profilephoto_overrides(norm, data_root, st)
        save_profile_art_state(data_root, st)

        # Optionally sync static cover thumbnail/bg from the dynamic item's official icon
        src_icon = str(src_dyn.get("icon_id") or "")
        if sync_cover and src_icon and src_icon != key:
            try:
                if category == "namecard":
                    replace_namecard(norm, data_root, key, source_card_id=src_icon, log=log)
                elif category in ("avatar_head", "avatar_frame"):
                    replace_avatar_item(norm, data_root, category, key, source_item_id=src_icon, log=log)
                elif category == "emoji":
                    replace_emoji(norm, data_root, key, source_id=src_icon, log=log)
            except Exception as exc:
                log(f"[动态装扮] 静态封面同步跳过（动态 Spine 已生效）：{exc}")

        log(f"[动态装扮] 已将 {t_name} (#{key}) 升级为动态 Spine「{s_name}」({sk})")
        return {"category": category, "item_id": key, "spine_key": sk, "spine_name": s_name, "fhash": wr.get("fhash", "")}


def unbind_dynamic_spine(
    game_root: str, data_root: str, category: str, item_id: str, log: LogFn = print
) -> Dict[str, Any]:
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        key = str(item_id or "").strip()
        ov_key = f"{category}:{key}"
        st = load_profile_art_state(data_root)
        existed = ov_key in (st.get("profilephoto_overrides") or {})
        (st.get("profilephoto_overrides") or {}).pop(ov_key, None)
        st["entries"] = [
            e for e in (st.get("entries") or []) if e.get("id") != f"dyn_bind:{ov_key}"
        ]
        _apply_profilephoto_overrides(norm, data_root, st)
        save_profile_art_state(data_root, st)
        log(f"[动态装扮] 已还原 #{key} ({category}) 的动态 Spine 绑定")
        return {"removed": 1 if existed else 0}


# ------------------------------------------------------------------
# Unified active records & restore-all
# ------------------------------------------------------------------
def list_active_profile_art(data_root: str) -> List[Dict[str, Any]]:
    st = load_profile_art_state(data_root)
    return [
        e for e in (st.get("entries") or []) if not e.get("hidden_in_active")
    ]


def restore_entry_by_id(
    game_root: str, data_root: str, entry_id: str, log: LogFn = print
) -> Dict[str, Any]:
    st = load_profile_art_state(data_root)
    hit = next((e for e in (st.get("entries") or []) if e.get("id") == entry_id), None)
    if not hit:
        return {"removed": 0}
    k = hit.get("kind")
    item_key = str(hit.get("item_key") or "")
    if k == "namecard":
        return restore_namecard(game_root, data_root, item_key, log=log)
    if k in ("avatar_head", "avatar_frame"):
        return restore_avatar_item(game_root, data_root, k, item_key, log=log)
    if k in ("pet_half", "pet_body"):
        return restore_pet_art(game_root, data_root, k, item_key, log=log)
    if k == "emoji":
        return restore_emoji(game_root, data_root, item_key, log=log)
    if k == "dynamic_bind":
        return unbind_dynamic_spine(
            game_root, data_root, str(hit.get("category") or ""), item_key, log=log
        )
    if k == "dynamic_spine_tex":
        return restore_dynamic_spine_texture(
            game_root,
            data_root,
            str(hit.get("category") or ""),
            str(hit.get("spine_key") or ""),
            str(hit.get("item_name") or ""),
            log=log,
        )
    return {"removed": 0}


def restore_all_profile_art(
    game_root: str, data_root: str, log: LogFn = print
) -> Dict[str, Any]:
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        st = load_profile_art_state(data_root)
        had_pp_ov = bool(st.get("profilephoto_overrides"))
        if had_pp_ov:
            st["profilephoto_overrides"] = {}
            _apply_profilephoto_overrides(norm, data_root, st)

        bundles = sorted(
            {
                str(e.get("bundle_name") or "")
                for e in (st.get("entries") or [])
                if e.get("bundle_name") and e.get("kind") != "dynamic_bind"
            }
            | {
                v.get("bundle_name", "")
                for v in (st.get("orig_bundles") or {}).values()
                if v.get("bundle_name") and v.get("pkg", DEF_PKG) == DEF_PKG
            }
        )
        restored = 1 if had_pp_ov else 0
        for bname in bundles:
            if bname and _restore_default_bundle_exact(norm, data_root, st, bname, "restore_all_pa"):
                restored += 1
        removed_entries = len(st.get("entries") or [])
        st["entries"] = []
        st["orig_bundles"] = {}
        st["profilephoto_overrides"] = {}
        st["last_cfg_fhash"] = ""
        save_profile_art_state(data_root, st)
        log(f"[名片·表情与立绘] 已一键还原全部 {removed_entries} 条修改（恢复 {restored} 个原始资源包）")
        return {"restored_bundles": restored, "removed_entries": removed_entries}


def inspect_profile_art_live_status(game_root: str, data_root: str) -> Dict[str, Any]:
    """Check whether active namecard/avatar/emoji/dynamic-spine/pet-art patches are live."""
    st = load_profile_art_state(data_root)
    entries = list(st.get("entries") or [])
    if not entries:
        return {"active_count": 0, "inactive_count": 0, "inactive_bundles": [], "cfg_inactive": False}
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"active_count": 0, "inactive_count": len(entries), "inactive_bundles": [], "cfg_inactive": False}
    try:
        _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
        _, def_cdir = ym.package_dirs(norm, DEF_PKG)
        _, _, _, _, cm = ym.load_package_manifest(norm, CFG_PKG)
        _, cfg_cdir = ym.package_dirs(norm, CFG_PKG)
    except Exception:
        return {"active_count": 0, "inactive_count": len(entries), "inactive_bundles": [], "cfg_inactive": False}

    # Check live profilephoto.bytes s3 overrides if any exist
    live_meta = _load_profile_meta(norm) if st.get("profilephoto_overrides") else None
    bkey_map = {"namecard": "namecards", "avatar_head": "heads", "avatar_frame": "frames", "emoji": "emojis"}

    active_n = 0
    inactive_n = 0
    inactive_bundles = set()
    cfg_inactive = False
    for e in entries:
        if e.get("kind") == "dynamic_bind":
            cat = str(e.get("category") or "")
            key = str(e.get("item_key") or "")
            want = str(e.get("target_spine") or "")
            got = str(((live_meta or {}).get(bkey_map.get(cat, ""), {}).get(key) or {}).get("spine_res") or "")
            if got == want and cm.bundles:
                _, cdp, _ = ym.bundle_cache_paths(cfg_cdir, cm.bundles[0].fhash)
                live = os.path.isfile(cdp)
            else:
                live = False
            if live:
                active_n += 1
            else:
                inactive_n += 1
                cfg_inactive = True
            continue

        bn = str(e.get("bundle_name") or "")
        b = dm.bundle_by_name.get(bn) if bn else None
        nfh = str(e.get("new_fhash") or "")
        live = False
        if b and nfh and b.fhash == nfh:
            _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
            live = os.path.isfile(dp)
        if live:
            active_n += 1
        else:
            inactive_n += 1
            if bn:
                inactive_bundles.add(bn)
    return {
        "active_count": active_n,
        "inactive_count": inactive_n,
        "inactive_bundles": sorted(inactive_bundles),
        "cfg_inactive": cfg_inactive,
    }


def reload_inactive_profile_art(
    game_root: str,
    data_root: str,
    *,
    force: bool = False,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Reapply inactive namecard/avatar/emoji/dynamic-spine/pet-art entries after a weekly update."""
    with _LOCK:
        st = load_profile_art_state(data_root)
        entries = list(st.get("entries") or [])
        if not entries:
            return {"reloaded": 0, "failed": []}
        live_info = inspect_profile_art_live_status(game_root, data_root)
        target_bundles = (
            sorted(
                {
                    str(e.get("bundle_name") or "")
                    for e in entries
                    if e.get("bundle_name") and e.get("kind") != "dynamic_bind"
                }
            )
            if force
            else list(live_info.get("inactive_bundles") or [])
        )
        need_cfg = bool(st.get("profilephoto_overrides")) and (force or live_info.get("cfg_inactive"))
        if not target_bundles and not need_cfg:
            return {"reloaded": 0, "failed": []}

        norm = _ensure_game_writable(game_root)
        _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
        orig_map = st.setdefault("orig_bundles", {})
        reloaded = 0
        failed: List[str] = []
        for bn in target_bundles:
            try:
                cur_b = dm.bundle_by_name.get(bn)
                if not cur_b:
                    continue
                ob_key = f"{DEF_PKG}:{bn}"
                ob = orig_map.get(ob_key) or {}
                known_new = {str(e.get("new_fhash") or "") for e in entries if e.get("bundle_name") == bn}
                if cur_b.fhash != ob.get("orig_fhash") and cur_b.fhash not in known_new:
                    orig_map.pop(ob_key, None)
                _reapply_bundle_patches(norm, data_root, st, bn, f"weekly_reload_{bn}")
                reloaded += sum(
                    1
                    for e in entries
                    if e.get("bundle_name") == bn and not e.get("hidden_in_active")
                )
            except Exception as exc:
                failed.append(f"名片/表情/立绘 ({bn}): {exc}")

        if need_cfg:
            try:
                _, _, _, _, cm = ym.load_package_manifest(norm, CFG_PKG)
                if cm.bundles:
                    cb = cm.bundles[0]
                    ob_key = f"{CFG_PKG}:{cb.name}"
                    ob = orig_map.get(ob_key) or {}
                    if cb.fhash != ob.get("orig_fhash") and cb.fhash != st.get("last_cfg_fhash"):
                        orig_map.pop(ob_key, None)
                        st["last_cfg_fhash"] = ""
                _apply_profilephoto_overrides(norm, data_root, st)
                reloaded += len(st.get("profilephoto_overrides") or {})
            except Exception as exc:
                failed.append(f"动态装扮配置 (profilephoto): {exc}")

        save_profile_art_state(data_root, st)
        if reloaded:
            log(f"[名片·表情与立绘] 周更自动重载完成，已重新生效 {reloaded} 项")
        return {"reloaded": reloaded, "failed": failed}
