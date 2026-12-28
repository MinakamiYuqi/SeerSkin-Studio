"""Reusable Unity SpriteAtlas & Texture2D sprite inspector / surgical patcher for SeerSkin Studio.

Supports both:
- Packed sprites inside a `SpriteAtlas` (`m_RenderDataMap` UV rects, bottom-up Y, packed rotation aware)
- Standalone `Texture2D` / direct `Sprite` assets (e.g. `battle_bg`, `LOGO_V250321`, `seer_walk`)
"""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import threading
from collections import OrderedDict
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

import UnityPy
from PIL import Image
from UnityPy.enums import TextureFormat

from . import game_env as ge
from . import yoo_manifest as ym


class UiAtlasError(RuntimeError):
    """Raised when reading or patching a Unity UI atlas / texture fails."""


# ---------------------------------------------------------------------------
# Three-Layer Smart Preview & Metadata Cache (Auto-Invalidated by Bundle Hash)
# ---------------------------------------------------------------------------
_INSPECT_CACHE_LOCK = threading.Lock()
_INSPECT_CACHE: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
_INSPECT_CACHE_MAX = 48

_PNG_RAM_LOCK = threading.Lock()
_PNG_RAM_CACHE: "OrderedDict[Tuple[str, str], bytes]" = OrderedDict()
_PNG_RAM_CACHE_MAX = 900

_BUNDLE_LOCKS_GUARD = threading.Lock()
_BUNDLE_LOCKS: Dict[str, threading.Lock] = {}
_BULK_DONE_HASHES: set[str] = set()
_TAG_HASH_MAP_LOCK = threading.Lock()


def _get_bundle_lock(bhash: str) -> threading.Lock:
    with _BUNDLE_LOCKS_GUARD:
        lk = _BUNDLE_LOCKS.get(bhash)
        if lk is None:
            lk = threading.Lock()
            _BUNDLE_LOCKS[bhash] = lk
        return lk


def _safe_cache_filename(item_name: str) -> str:
    # Deterministic safe filename for Windows (preserves case uniqueness via short hash suffix if needed)
    clean = "".join(c if (c.isalnum() or c in "._-") else "_" for c in item_name)
    h = hashlib.md5(item_name.encode("utf-8")).hexdigest()[:8]
    if len(clean) > 64:
        clean = clean[:64]
    return f"{clean}__{h}.png"


def _ram_get_png(bhash: str, item_name: str) -> Optional[bytes]:
    key = (bhash, item_name)
    with _PNG_RAM_LOCK:
        val = _PNG_RAM_CACHE.get(key)
        if val is not None:
            _PNG_RAM_CACHE.move_to_end(key)
        return val


def _ram_put_png(bhash: str, item_name: str, data: bytes) -> None:
    if len(data) > 2_500_000:
        return  # Keep RAM cache lightweight; large 1080p textures stay on disk cache
    key = (bhash, item_name)
    with _PNG_RAM_LOCK:
        _PNG_RAM_CACHE[key] = data
        _PNG_RAM_CACHE.move_to_end(key)
        while len(_PNG_RAM_CACHE) > _PNG_RAM_CACHE_MAX:
            _PNG_RAM_CACHE.popitem(last=False)


def _prune_old_tag_cache(cache_root: str, bundle_tag: str, active_hash: str) -> None:
    """When a bundle is edited/updated to a new hash, remove its previous cached hash folder to save disk space."""
    if not bundle_tag or not cache_root:
        return
    with _TAG_HASH_MAP_LOCK:
        meta_path = os.path.join(cache_root, "_tag_index.json")
        idx = ge.read_json(meta_path, {})
        if not isinstance(idx, dict):
            idx = {}
        prev = idx.get(bundle_tag)
        if prev and prev != active_hash:
            old_dir = os.path.join(cache_root, str(prev))
            if os.path.isdir(old_dir):
                shutil.rmtree(old_dir, ignore_errors=True)
            _BULK_DONE_HASHES.discard(str(prev))
        if prev != active_hash:
            idx[bundle_tag] = active_hash
            try:
                os.makedirs(cache_root, exist_ok=True)
                ge.atomic_write_json(meta_path, idx)
            except Exception:
                pass


def inspect_bundle_cached(bundle_path: str, bundle_hash: str) -> Dict[str, Any]:
    """Cached wrapper over `inspect_bundle_sprites_and_textures` keyed by bundle MD5 hash."""
    with _INSPECT_CACHE_LOCK:
        hit = _INSPECT_CACHE.get(bundle_hash)
        if hit is not None:
            _INSPECT_CACHE.move_to_end(bundle_hash)
            return hit
    lk = _get_bundle_lock(f"insp:{bundle_hash}")
    with lk:
        with _INSPECT_CACHE_LOCK:
            hit = _INSPECT_CACHE.get(bundle_hash)
            if hit is not None:
                _INSPECT_CACHE.move_to_end(bundle_hash)
                return hit
        with open(bundle_path, "rb") as f:
            info = inspect_bundle_sprites_and_textures(f.read())
        with _INSPECT_CACHE_LOCK:
            _INSPECT_CACHE[bundle_hash] = info
            _INSPECT_CACHE.move_to_end(bundle_hash)
            while len(_INSPECT_CACHE) > _INSPECT_CACHE_MAX:
                _INSPECT_CACHE.popitem(last=False)
        return info


def extract_sprite_or_texture_png_cached(
    bundle_path: str,
    bundle_hash: str,
    item_name: str,
    data_root: Optional[str] = None,
    *,
    bundle_tag: str = "",
    allow_bulk: bool = True,
) -> bytes:
    """Fast 3-layer cached extraction (RAM LRU -> persistent disk cache -> single-flight bulk/single extract).

    When `allow_bulk=True` and the bundle has <= 560 sprites (e.g., mintmark icon pages, headframes,
    signbuffs, battle/lobby UI atlases), the first miss parses UnityPy ONCE, decodes each atlas page
    ONCE, and writes all sprites to `userdata/cache/ui_previews/<bundle_hash>/` in ~0.2-0.4s so every
    subsequent request (including across app restarts!) serves in <1 ms.
    """
    ram = _ram_get_png(bundle_hash, item_name)
    if ram is not None:
        return ram

    cache_root = os.path.join(data_root, "cache", "ui_previews") if data_root else ""
    b_cache_dir = os.path.join(cache_root, bundle_hash) if cache_root else ""
    fname = _safe_cache_filename(item_name)
    disk_p = os.path.join(b_cache_dir, fname) if b_cache_dir else ""

    if disk_p and os.path.isfile(disk_p):
        try:
            with open(disk_p, "rb") as f:
                raw = f.read()
            if raw.startswith(b"\x89PNG"):
                _ram_put_png(bundle_hash, item_name, raw)
                return raw
        except OSError:
            pass

    lk = _get_bundle_lock(bundle_hash)
    with lk:
        # Double-check RAM & disk after acquiring per-bundle single-flight lock
        ram = _ram_get_png(bundle_hash, item_name)
        if ram is not None:
            return ram
        if disk_p and os.path.isfile(disk_p):
            try:
                with open(disk_p, "rb") as f:
                    raw = f.read()
                if raw.startswith(b"\x89PNG"):
                    _ram_put_png(bundle_hash, item_name, raw)
                    return raw
            except OSError:
                pass

        with open(bundle_path, "rb") as f:
            bundle_bytes = f.read()

        if allow_bulk and b_cache_dir and bundle_hash not in _BULK_DONE_HASHES:
            done_marker = os.path.join(b_cache_dir, ".bulk_done")
            if os.path.isfile(done_marker):
                _BULK_DONE_HASHES.add(bundle_hash)
            else:
                extracted = _bulk_extract_bundle_to_disk(bundle_bytes, b_cache_dir, max_sprites=560)
                if extracted:
                    _BULK_DONE_HASHES.add(bundle_hash)
                    _prune_old_tag_cache(cache_root, bundle_tag, bundle_hash)
                    if os.path.isfile(disk_p):
                        with open(disk_p, "rb") as f:
                            raw = f.read()
                        _ram_put_png(bundle_hash, item_name, raw)
                        return raw

        # Fallback: single-item extraction (used for huge bundles like art_ui_common or standalone 1080p textures)
        raw = extract_sprite_or_texture_png(bundle_bytes, item_name)
        if disk_p:
            try:
                os.makedirs(b_cache_dir, exist_ok=True)
                ge.atomic_write_bytes(disk_p, raw)
                _prune_old_tag_cache(cache_root, bundle_tag, bundle_hash)
            except Exception:
                pass
        _ram_put_png(bundle_hash, item_name, raw)
        return raw


def _bulk_extract_bundle_to_disk(bundle_bytes: bytes, out_dir: str, *, max_sprites: int = 560) -> bool:
    """Decode each atlas page ONCE and bulk-save all sprites/standalone textures in `bundle_bytes` to `out_dir`.
    Returns True if bulk extraction ran, False if bundle exceeded `max_sprites` (caller should extract single)."""
    env = UnityPy.load(bundle_bytes)
    tex_objs: Dict[int, Any] = {}
    tex_by_name: Dict[str, Any] = {}
    for o in env.objects:
        if o.type.name == "Texture2D":
            d = o.read()
            tex_objs[o.path_id] = d
            nm = str(d.m_Name or "")
            if nm:
                tex_by_name[nm] = d

    # Collect all sprite crop descriptors grouped by texture path_id
    sp_by_rdk: Dict[Tuple[Tuple[int, ...], int], str] = {}
    # list of (name, tpid, x, y, w, h, rot)
    jobs: List[Tuple[str, int, int, int, int, int, int]] = []
    seen_names: set[str] = set()

    for o in env.objects:
        if o.type.name != "Sprite":
            continue
        tr = o.read_typetree()
        nm = str(tr.get("m_Name") or "")
        if not nm:
            continue
        rd = tr.get("m_RD") or {}
        tpid = int((rd.get("texture") or {}).get("m_PathID", 0))
        if tpid and tpid in tex_objs:
            rect = rd.get("textureRect") or tr.get("m_Rect") or {}
            x = int(round(float(rect.get("x", 0))))
            y = int(round(float(rect.get("y", 0))))
            w = int(round(float(rect.get("width", tex_objs[tpid].m_Width))))
            h = int(round(float(rect.get("height", tex_objs[tpid].m_Height))))
            rot = (int(rd.get("settingsRaw", 0)) >> 2) & 0xF
            jobs.append((nm, tpid, x, y, w, h, rot))
            seen_names.add(nm)
        else:
            key = _norm_rdk(tr.get("m_RenderDataKey"))
            if key:
                sp_by_rdk[key] = nm

    for o in env.objects:
        if o.type.name != "SpriteAtlas":
            continue
        tr = o.read_typetree()
        rdm = tr.get("m_RenderDataMap") or []
        packed_names = tr.get("m_PackedSpriteNamesToIndex") or []
        for idx_r, (k_obj, val) in enumerate(rdm):
            key = _norm_rdk(k_obj)
            nm = sp_by_rdk.get(key) if key in sp_by_rdk else None
            if not nm and idx_r < len(packed_names):
                nm = str(packed_names[idx_r] or "")
            if not nm or nm in seen_names:
                continue
            tpid = int((val.get("texture") or {}).get("m_PathID", 0))
            if tpid not in tex_objs:
                continue
            rect = val.get("textureRect") or {}
            x = int(round(float(rect.get("x", 0))))
            y = int(round(float(rect.get("y", 0))))
            w = int(round(float(rect.get("width", 0))))
            h = int(round(float(rect.get("height", 0))))
            rot = (int(val.get("settingsRaw", 0)) >> 2) & 0xF
            jobs.append((nm, tpid, x, y, w, h, rot))
            seen_names.add(nm)

    if len(jobs) > max_sprites:
        return False

    os.makedirs(out_dir, exist_ok=True)
    # Decode each atlas page ONCE!
    by_tpid: Dict[int, List[Tuple[str, int, int, int, int, int]]] = {}
    for nm, tpid, x, y, w, h, rot in jobs:
        by_tpid.setdefault(tpid, []).append((nm, x, y, w, h, rot))

    for tpid, items in by_tpid.items():
        try:
            tim = tex_objs[tpid].image.convert("RGBA")
        except Exception:
            continue
        th = tim.height
        for nm, x, y, w, h, rot in items:
            if w <= 0 or h <= 0:
                continue
            top = th - y - h
            try:
                crop = tim.crop((x, top, x + w, top + h))
                crop = _unrotate_packed_crop(crop, rot)
                out_p = os.path.join(out_dir, _safe_cache_filename(nm))
                crop.save(out_p, format="PNG", compress_level=1)
            except Exception:
                pass

    # Also save standalone non-atlas Texture2Ds (e.g. battle_loding_leftBg)
    for nm, d in tex_by_name.items():
        if nm in seen_names or nm.startswith("sactx-"):
            continue
        if int(d.m_Width) < 16 or int(d.m_Height) < 16:
            continue
        try:
            im = d.image.convert("RGBA")
            out_p = os.path.join(out_dir, _safe_cache_filename(nm))
            im.save(out_p, format="PNG", compress_level=1)
        except Exception:
            pass

    try:
        with open(os.path.join(out_dir, ".bulk_done"), "w", encoding="utf-8") as f:
            f.write("1")
    except OSError:
        pass
    return True


def _norm_rdk(rdk: Any) -> Optional[Tuple[Tuple[int, ...], int]]:
    if isinstance(rdk, (list, tuple)) and len(rdk) == 2:
        first, second = rdk
    elif isinstance(rdk, dict):
        first, second = rdk.get("first") or {}, rdk.get("second", 0)
    else:
        return None
    if isinstance(first, dict):
        ft = tuple(int(first.get(f"data[{i}]", 0)) for i in range(4))
    else:
        ft = tuple(int(x) for x in first)
    return (ft, int(second))


def _unrotate_packed_crop(im: Image.Image, packed_rot: int) -> Image.Image:
    # Unity SpritePackingRotation: 0=None, 1=FlipH, 2=FlipV, 3=Rotate180, 4=Rotate90CW
    if packed_rot == 1:
        return im.transpose(Image.FLIP_LEFT_RIGHT)
    if packed_rot == 2:
        return im.transpose(Image.FLIP_TOP_BOTTOM)
    if packed_rot == 3:
        return im.rotate(180)
    if packed_rot == 4:
        return im.rotate(90, expand=True)
    return im


def _rerotate_for_atlas(im: Image.Image, packed_rot: int) -> Image.Image:
    if packed_rot == 1:
        return im.transpose(Image.FLIP_LEFT_RIGHT)
    if packed_rot == 2:
        return im.transpose(Image.FLIP_TOP_BOTTOM)
    if packed_rot == 3:
        return im.rotate(180)
    if packed_rot == 4:
        return im.rotate(-90, expand=True)
    return im


def _fit_rgba_to_box(png_bytes: bytes, target_w: int, target_h: int, *, mode: str = "stretch") -> Image.Image:
    im = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
    if im.size == (target_w, target_h):
        return im
    if mode == "cover":
        sc = max(target_w / max(1, im.width), target_h / max(1, im.height))
        nw = max(target_w, int(round(im.width * sc)))
        nh = max(target_h, int(round(im.height * sc)))
        resized = im.resize((nw, nh), Image.LANCZOS)
        ox = max(0, (nw - target_w) // 2)
        oy = max(0, (nh - target_h) // 2)
        return resized.crop((ox, oy, ox + target_w, oy + target_h))
    if mode == "contain":
        canvas = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
        im_copy = im.copy()
        im_copy.thumbnail((target_w, target_h), Image.LANCZOS)
        ox = (target_w - im_copy.width) // 2
        oy = (target_h - im_copy.height) // 2
        canvas.alpha_composite(im_copy, (ox, oy))
        return canvas
    return im.resize((target_w, target_h), Image.LANCZOS)


def inspect_bundle_sprites_and_textures(bundle_bytes: bytes) -> Dict[str, Any]:
    """Return metadata for every Sprite (atlas-packed or direct) and standalone Texture2D in a bundle."""
    env = UnityPy.load(bundle_bytes)
    tex_meta: Dict[int, Dict[str, Any]] = {}
    tex_by_name: Dict[str, int] = {}
    for o in env.objects:
        if o.type.name == "Texture2D":
            d = o.read()
            nm = str(d.m_Name or "")
            tex_meta[o.path_id] = {
                "path_id": o.path_id,
                "name": nm,
                "width": int(d.m_Width),
                "height": int(d.m_Height),
                "format": int(d.m_TextureFormat),
            }
            if nm:
                tex_by_name[nm] = o.path_id

    sp_by_key: Dict[Tuple[Tuple[int, ...], int], Dict[str, Any]] = {}
    sprites: Dict[str, Dict[str, Any]] = {}

    for o in env.objects:
        if o.type.name != "Sprite":
            continue
        tr = o.read_typetree()
        nm = str(tr.get("m_Name") or "")
        if not nm:
            continue
        rd = tr.get("m_RD") or {}
        tpid = int((rd.get("texture") or {}).get("m_PathID", 0))
        if tpid and tpid in tex_meta:
            rect = rd.get("textureRect") or tr.get("m_Rect") or {}
            sraw = int(rd.get("settingsRaw", 0))
            sprites[nm] = {
                "name": nm,
                "kind": "direct_sprite",
                "tex_path_id": tpid,
                "tex_name": tex_meta[tpid]["name"],
                "x": int(round(float(rect.get("x", 0)))),
                "y": int(round(float(rect.get("y", 0)))),
                "width": int(round(float(rect.get("width", tex_meta[tpid]["width"])))),
                "height": int(round(float(rect.get("height", tex_meta[tpid]["height"])))),
                "packed_rot": (sraw >> 2) & 0xF,
            }
        else:
            key = _norm_rdk(tr.get("m_RenderDataKey"))
            if key:
                sp_by_key[key] = {"name": nm, "path_id": o.path_id}

    for o in env.objects:
        if o.type.name != "SpriteAtlas":
            continue
        tr = o.read_typetree()
        rdm = tr.get("m_RenderDataMap") or []
        packed_names = tr.get("m_PackedSpriteNamesToIndex") or []
        for idx_r, (k_obj, val) in enumerate(rdm):
            key = _norm_rdk(k_obj)
            nm = sp_by_key[key]["name"] if key in sp_by_key else (str(packed_names[idx_r] or "") if idx_r < len(packed_names) else "")
            if not nm or nm in sprites:
                continue
            tpid = int((val.get("texture") or {}).get("m_PathID", 0))
            if tpid not in tex_meta:
                continue
            rect = val.get("textureRect") or {}
            sraw = int(val.get("settingsRaw", 0))
            sprites[nm] = {
                "name": nm,
                "kind": "atlas_sprite",
                "tex_path_id": tpid,
                "tex_name": tex_meta[tpid]["name"],
                "x": int(round(float(rect.get("x", 0)))),
                "y": int(round(float(rect.get("y", 0)))),
                "width": int(round(float(rect.get("width", 0)))),
                "height": int(round(float(rect.get("height", 0)))),
                "packed_rot": (sraw >> 2) & 0xF,
            }

    # Standalone Texture2Ds (not sactx-* SpriteAtlas pages)
    standalone_textures: List[Dict[str, Any]] = []
    for tm in tex_meta.values():
        nm = tm["name"]
        if nm and not nm.startswith("sactx-") and tm["width"] >= 32 and tm["height"] >= 32:
            standalone_textures.append(tm)

    return {
        "textures": list(tex_meta.values()),
        "standalone_textures": sorted(standalone_textures, key=lambda x: -(x["width"] * x["height"])),
        "sprites": sprites,
    }


def extract_sprite_or_texture_png(bundle_bytes: bytes, item_name: str) -> bytes:
    """Extract a Sprite (atlas-packed or direct) or standalone Texture2D as RGBA PNG bytes."""
    env = UnityPy.load(bundle_bytes)
    tex_objs: Dict[int, Any] = {}
    tex_by_name: Dict[str, Any] = {}
    for o in env.objects:
        if o.type.name == "Texture2D":
            d = o.read()
            tex_objs[o.path_id] = d
            tex_by_name[str(d.m_Name or "")] = d

    # 1. Check Sprite first (exact name match)
    target_key = None
    for o in env.objects:
        if o.type.name != "Sprite":
            continue
        tr = o.read_typetree()
        if str(tr.get("m_Name") or "") != item_name:
            continue
        rd = tr.get("m_RD") or {}
        tpid = int((rd.get("texture") or {}).get("m_PathID", 0))
        if tpid and tpid in tex_objs:
            tim = tex_objs[tpid].image.convert("RGBA")
            rect = rd.get("textureRect") or tr.get("m_Rect") or {}
            x = int(round(float(rect.get("x", 0))))
            y = int(round(float(rect.get("y", 0))))
            w = int(round(float(rect.get("width", tim.width))))
            h = int(round(float(rect.get("height", tim.height))))
            top = tim.height - y - h
            crop = tim.crop((x, top, x + w, top + h))
            crop = _unrotate_packed_crop(crop, (int(rd.get("settingsRaw", 0)) >> 2) & 0xF)
            buf = io.BytesIO()
            crop.save(buf, format="PNG")
            return buf.getvalue()
        target_key = _norm_rdk(tr.get("m_RenderDataKey"))
        break

    for o in env.objects:
        if o.type.name != "SpriteAtlas":
            continue
        tr = o.read_typetree()
        rdm = tr.get("m_RenderDataMap") or []
        packed_names = tr.get("m_PackedSpriteNamesToIndex") or []
        hit_val = None
        if target_key is not None:
            for k_obj, val in rdm:
                if _norm_rdk(k_obj) == target_key:
                    hit_val = val
                    break
        if hit_val is None:
            for idx_r, nm_p in enumerate(packed_names):
                if str(nm_p or "") == item_name and idx_r < len(rdm):
                    hit_val = rdm[idx_r][1]
                    break
        if hit_val is not None:
            tpid = int((hit_val.get("texture") or {}).get("m_PathID", 0))
            if tpid not in tex_objs:
                raise UiAtlasError(f"图集贴图对象缺失: {item_name}")
            tim = tex_objs[tpid].image.convert("RGBA")
            rect = hit_val.get("textureRect") or {}
            x = int(round(float(rect.get("x", 0))))
            y = int(round(float(rect.get("y", 0))))
            w = int(round(float(rect.get("width", 0))))
            h = int(round(float(rect.get("height", 0))))
            top = tim.height - y - h
            crop = tim.crop((x, top, x + w, top + h))
            crop = _unrotate_packed_crop(crop, (int(hit_val.get("settingsRaw", 0)) >> 2) & 0xF)
            buf = io.BytesIO()
            crop.save(buf, format="PNG")
            return buf.getvalue()

    # 2. Fallback: standalone Texture2D by name
    if item_name in tex_by_name:
        im = tex_by_name[item_name].image.convert("RGBA")
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        return buf.getvalue()

    raise UiAtlasError(f"资源包中未找到贴图或部件 '{item_name}'")


def _safe_save_texture2d(tex_obj: Any, new_im: Image.Image) -> None:
    """Save RGBA PIL image into a UnityPy Texture2D preserving compatible format (RGBA32 fallback)."""
    cur_fmt = int(tex_obj.m_TextureFormat)
    # Prefer DXT5/BC3 (12) or RGBA32 (4) for fast lossless/clean PC encoding; avoid slow BC7 re-encode stalls
    if cur_fmt in (TextureFormat.DXT5, TextureFormat.DXT1, TextureFormat.RGBA32, TextureFormat.RGB24):
        target_fmt = cur_fmt
    else:
        target_fmt = TextureFormat.RGBA32
    try:
        tex_obj.set_image(new_im, target_format=target_fmt)
        tex_obj.save()
    except Exception:
        tex_obj.set_image(new_im, target_format=TextureFormat.RGBA32)
        tex_obj.save()


def patch_sprites_and_textures_in_bundle(
    bundle_bytes: bytes,
    replacements: Dict[str, bytes],
    *,
    fit_mode: str = "stretch",
) -> Tuple[bytes, List[str]]:
    """Surgically patch one or more Sprites (atlas-packed or direct) or standalone Texture2Ds inside a bundle.

    `replacements`: mapping `{sprite_or_texture_name: png_or_image_bytes}`.
    Returns `(new_bundle_bytes, list_of_patched_names)`.
    """
    if not replacements:
        return bundle_bytes, []

    env = UnityPy.load(bundle_bytes)
    tex_objs: Dict[int, Any] = {}
    tex_by_name: Dict[str, Any] = {}
    for o in env.objects:
        if o.type.name == "Texture2D":
            d = o.read()
            tex_objs[o.path_id] = d
            tex_by_name[str(d.m_Name or "")] = d

    # Resolve target sprites
    wanted = set(replacements.keys())
    rdk_to_name: Dict[Tuple[Tuple[int, ...], int], str] = {}
    # tex_path_id -> list of (name, x, y, w, h, packed_rot)
    tex_edits: Dict[int, List[Tuple[str, int, int, int, int, int]]] = {}
    full_tex_edits: Dict[int, str] = {}
    matched_names: set[str] = set()

    for o in env.objects:
        if o.type.name != "Sprite":
            continue
        tr = o.read_typetree()
        nm = str(tr.get("m_Name") or "")
        if nm not in wanted:
            continue
        rd = tr.get("m_RD") or {}
        tpid = int((rd.get("texture") or {}).get("m_PathID", 0))
        if tpid and tpid in tex_objs:
            rect = rd.get("textureRect") or tr.get("m_Rect") or {}
            x = int(round(float(rect.get("x", 0))))
            y = int(round(float(rect.get("y", 0))))
            w = int(round(float(rect.get("width", tex_objs[tpid].m_Width))))
            h = int(round(float(rect.get("height", tex_objs[tpid].m_Height))))
            rot = (int(rd.get("settingsRaw", 0)) >> 2) & 0xF
            tex_edits.setdefault(tpid, []).append((nm, x, y, w, h, rot))
            matched_names.add(nm)
        else:
            key = _norm_rdk(tr.get("m_RenderDataKey"))
            if key:
                rdk_to_name[key] = nm

    for o in env.objects:
        if o.type.name != "SpriteAtlas":
            continue
        tr = o.read_typetree()
        rdm = tr.get("m_RenderDataMap") or []
        packed_names = tr.get("m_PackedSpriteNamesToIndex") or []
        for idx_r, (k_obj, val) in enumerate(rdm):
            key = _norm_rdk(k_obj)
            nm = rdk_to_name.get(key) if key in rdk_to_name else None
            if not nm and idx_r < len(packed_names):
                cand = str(packed_names[idx_r] or "")
                if cand in wanted and cand not in matched_names:
                    nm = cand
            if not nm or nm in matched_names:
                continue
            tpid = int((val.get("texture") or {}).get("m_PathID", 0))
            if tpid not in tex_objs:
                continue
            rect = val.get("textureRect") or {}
            x = int(round(float(rect.get("x", 0))))
            y = int(round(float(rect.get("y", 0))))
            w = int(round(float(rect.get("width", 0))))
            h = int(round(float(rect.get("height", 0))))
            rot = (int(val.get("settingsRaw", 0)) >> 2) & 0xF
            tex_edits.setdefault(tpid, []).append((nm, x, y, w, h, rot))
            matched_names.add(nm)

    # Any remaining unmatched name -> try standalone Texture2D
    for nm in list(wanted - matched_names):
        if nm in tex_by_name:
            d = tex_by_name[nm]
            full_tex_edits[d.object_reader.path_id] = nm
            matched_names.add(nm)

    if not matched_names:
        raise UiAtlasError(f"未在资源包中找到目标贴图/部件：{', '.join(sorted(wanted))}")

    # Apply edits per Texture2D page
    for tpid, edits in tex_edits.items():
        d = tex_objs[tpid]
        canvas = d.image.convert("RGBA")
        for nm, x, y, w, h, rot in edits:
            if w <= 0 or h <= 0:
                continue
            # If packed_rot == 4 (90 deg), logical sprite dims are (h, w)
            log_w, log_h = (h, w) if rot == 4 else (w, h)
            patch_im = _fit_rgba_to_box(replacements[nm], log_w, log_h, mode=fit_mode)
            patch_im = _rerotate_for_atlas(patch_im, rot)
            if patch_im.size != (w, h):
                patch_im = patch_im.resize((w, h), Image.LANCZOS)
            top = canvas.height - y - h
            # Clear destination box completely first so transparent pixels don't bleed old art!
            blank = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            canvas.paste(blank, (x, top))
            canvas.paste(patch_im, (x, top))
        _safe_save_texture2d(d, canvas)

    for tpid, nm in full_tex_edits.items():
        if tpid in tex_edits:
            continue
        d = tex_objs[tpid]
        tw = max(1, int(d.m_Width))
        th = max(1, int(d.m_Height))
        new_im = _fit_rgba_to_box(replacements[nm], tw, th, mode=fit_mode)
        _safe_save_texture2d(d, new_im)

    return bytes(env.file.save(packer="lz4")), sorted(matched_names)
