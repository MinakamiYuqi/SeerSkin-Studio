"""Seer Avatar Dress-Up, Suits, Wings, Fly Mounts, Follow Pets & NoNo Studio.

Covers 5 customization domains with full state persistence (`userdata/avatar_dressup_state.json`),
isolated pristine bundle backups (`userdata/backup/avatar_dressup/`), replay-based multi-patch
stacking on shared bundles, and 100% byte-exact single/full restore:

1. Suits (`ConfigPackage/suit.bytes`, 481 suits) & Cloth Parts (`itemsOptimizeCatItems1` +
   `itemsOptimizeCatItems13` + 2,530 DragonBones `cloth/swf/<id>/skeleton_Data.asset` parts):
   - Safe surgical patching of exact `(dragonBonesJSON, textureAtlasJSON, Texture2D)` PathIDs
     per `cloth_id`, preserving all sibling parts in the same multi-part bundle untouched.
   - Full-suit part-aligned swap with detailed match/unmatched report, single-part swap,
     and custom PNG texture replacement (UV-compatible resize).
2. Fly Mounts (`DefaultPackage/art_ui_flypetani_<id>`, 36 DragonBones mounts):
   - Cross-swap between any two fly mounts (preserving target `armature[0]` name e.g. `<id>_Car`)
     and custom PNG texture replacement.
3. Map Follow Pets (`FollowPackage/ffollows_<pid>`, 5,841 FlashTools follow prefabs):
   - Bundle clone + `AssetBundle.m_Container` retargeting + deterministic `CAB-<32hex>` rename
     (with `.resS` `m_StreamData.path` sync) to prevent runtime CAB collisions.
4. NoNo Appearance & Chips (`game_spine_mainpanel` main NoNo Spine, scene NoNo forms,
   `game_spinedata_nono_nonopet_*` Spine forms, and `art_ui_nono_chip` chips):
   - Safe coexistence with `media_ui_studio`'s `game_spine_mainpanel` BG1/BG2/BG3 edits.
"""

from __future__ import annotations

from collections import OrderedDict
import hashlib
import io
import json
import os
import re
import shutil
import struct
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image
import UnityPy
from UnityPy.enums import TextureFormat

from . import game_env as ge
from . import skill_fx_studio as sfx
from . import ui_atlas_patcher as uap
from . import yoo_manifest as ym

DEF_PKG = "DefaultPackage"
CFG_PKG = "ConfigPackage"
FOLLOW_PKG = "FollowPackage"

MAINPANEL_SPINE_BUNDLE = "game_spine_mainpanel"
NONO_CHIP_BUNDLE = "art_ui_nono_chip"
FLY_ICON_BUNDLE = "art_ui_flypet"

PART_LABELS: Dict[str, str] = {
    "head": "头部",
    "eye": "眼部/面饰",
    "hand": "手部/武器",
    "waist": "腰部/上装",
    "foot": "脚部/底座",
    "back": "背部/翅膀",
    "bg": "背景/特效",
    "mount": "飞行坐骑",
    "other": "其他",
}

PART_SORT_ORDER: Dict[str, int] = {
    "head": 0,
    "eye": 1,
    "hand": 2,
    "waist": 3,
    "foot": 4,
    "back": 5,
    "bg": 6,
    "mount": 7,
    "other": 99,
}

# Fixed curated scene NoNo bundles (all verified in DefaultPackage)
_NONO_SCENE_SLOTS: List[Tuple[str, str, str, str]] = [
    ("scene_normal_nono", "art_ui_nono_scene_normal_nono", "texture", "普通 NoNo（地图跟随）"),
    ("scene_annual_extremenono", "art_ui_nono_scene_annual_extremenono", "texture", "年费至尊 NoNo（地图跟随）"),
    ("scene_super_1", "art_ui_nono_scene_super_supernono_1", "texture", "超能 NoNo · 1 级（地图跟随）"),
    ("scene_super_2", "art_ui_nono_scene_super_supernono_2", "texture", "超能 NoNo · 2 级（地图跟随）"),
    ("scene_super_3", "art_ui_nono_scene_super_supernono_3", "texture", "超能 NoNo · 3 级（地图跟随）"),
    ("scene_super_4", "art_ui_nono_scene_super_supernono_4", "texture", "超能 NoNo · 4 级（地图跟随）"),
    ("scene_super_5", "art_ui_nono_scene_super_supernono_5", "texture", "超能 NoNo · 5 级（地图跟随）"),
    ("scene_fly_1", "art_ui_nono_scene_nonofly_nonofly_1", "texture", "NoNo 飞行模式 · 1 型"),
    ("scene_fly_2", "art_ui_nono_scene_nonofly_nonofly_2", "texture", "NoNo 飞行模式 · 2 型"),
    ("scene_fly_3", "art_ui_nono_scene_nonofly_nonofly_3", "texture", "NoNo 飞行模式 · 3 型"),
    ("scene_fly_4", "art_ui_nono_scene_nonofly_nonofly_4", "texture", "NoNo 飞行模式 · 4 型"),
]

LogFn = Callable[[str], None]

_LOCK = threading.RLock()

_CATALOG_CACHE_LOCK = threading.Lock()
_CATALOG_CACHE: Dict[Tuple[str, str, str, str, str], Dict[str, Any]] = {}

_PREVIEW_RAM_LOCK = threading.Lock()
_PREVIEW_RAM_CACHE: "OrderedDict[Tuple[str, str, str], bytes]" = OrderedDict()
_PREVIEW_RAM_MAX = 512


class AvatarDressupError(RuntimeError):
    """Domain error for avatar dressup, fly mounts, follow pets & NoNo studio."""


# ---------------------------------------------------------------------------
# State & Backup Persistence (`userdata/avatar_dressup_state.json`,
#                             `userdata/backup/avatar_dressup/`)
# ---------------------------------------------------------------------------
def _now_str() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _state_path(data_root: str) -> str:
    return os.path.join(data_root, "avatar_dressup_state.json")


def _backup_root(data_root: str) -> str:
    return os.path.join(data_root, "backup", "avatar_dressup")


def _orig_bundle_backup_path(data_root: str, pkg: str, bname: str, orig_fhash: str) -> str:
    safe_b = re.sub(r"[^A-Za-z0-9_.\-]+", "_", bname)
    return os.path.join(_backup_root(data_root), "orig_bundles", pkg, f"{safe_b}_{orig_fhash}.bundle")


def _ops_cache_dir(data_root: str) -> str:
    d = os.path.join(_backup_root(data_root), "ops_cache")
    os.makedirs(d, exist_ok=True)
    return d


def _preview_cache_path(data_root: str, kind: str, bhash: str, item_id: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.\-]+", "_", str(item_id))
    h = hashlib.md5(f"{kind}:{item_id}".encode("utf-8")).hexdigest()[:8]
    return os.path.join(data_root, "cache", "avatar_dressup_previews", kind, bhash, f"{safe}_{h}.png")


def load_avatar_state(data_root: str) -> Dict[str, Any]:
    """Load persisted avatar dressup state (`userdata/avatar_dressup_state.json`)."""
    st = ge.read_json(_state_path(data_root), {})
    if not isinstance(st, dict):
        st = {}
    st.setdefault("version", 1)
    st.setdefault("entries", [])
    st.setdefault("orig_bundles", {})
    return st


def _save_avatar_state(data_root: str, st: Dict[str, Any]) -> None:
    ge.atomic_write_json(_state_path(data_root), st)


def _record_orig_bundle(
    st: Dict[str, Any],
    data_root: str,
    pkg: str,
    bname: str,
    fhash: str,
    fcrc: str,
    fsize: int,
    src_data_path: Optional[str] = None,
) -> Dict[str, Any]:
    ob = st.setdefault("orig_bundles", {})
    key = f"{pkg}:{bname}"
    bak_fp = _orig_bundle_backup_path(data_root, pkg, bname, fhash)
    if key not in ob:
        ob[key] = {
            "pkg": pkg,
            "bundle_name": bname,
            "orig_fhash": fhash,
            "orig_fcrc": fcrc,
            "orig_fsize": int(fsize),
            "backup_path": bak_fp,
        }
    rec = ob[key]
    orig_bak = rec.get("backup_path") or _orig_bundle_backup_path(data_root, pkg, bname, rec["orig_fhash"])
    rec["backup_path"] = orig_bak
    if src_data_path and os.path.isfile(src_data_path) and not os.path.isfile(orig_bak):
        if fhash == rec["orig_fhash"]:
            ge.atomic_copy_file(src_data_path, orig_bak)
    return rec


def _ensure_game_writable(game_root: str) -> str:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise AvatarDressupError("请先在设置页选择有效的赛尔号游戏目录")
    proc = ge.detect_running_game_process()
    if proc:
        raise AvatarDressupError(f"检测到赛尔号客户端正在运行 ({proc})，请先关闭游戏后再写入修改")
    return norm


def _ensure_cached_bundle(game_root: str, pkg: str, bname: str, *, allow_fetch: bool = True) -> str:
    _, _, _, _, m = ym.load_package_manifest(game_root, pkg)
    _, cdir = ym.package_dirs(game_root, pkg)
    b = m.bundle_by_name.get(bname)
    if not b:
        raise AvatarDressupError(f"[{pkg}] 清单中未找到资源包：{bname}")
    _, dp, _ = ym.bundle_cache_paths(cdir, b.fhash)
    if os.path.isfile(dp):
        return dp
    if not allow_fetch:
        raise AvatarDressupError(f"[{pkg}] 资源包 {bname} 尚未缓存到本地")
    try:
        return sfx._ensure_cached_bundle_path(game_root, pkg, bname)
    except Exception as exc:
        raise AvatarDressupError(f"[{pkg}] 资源包 {bname} 未缓存且自动拉取失败：{exc}") from exc


def _load_pristine_bundle_bytes(
    game_root: str,
    data_root: str,
    st: Dict[str, Any],
    pkg: str,
    bname: str,
    *,
    allow_fetch: bool = True,
) -> Tuple[bytes, ym.BundleRecord, Dict[str, Any]]:
    """Return pristine official bundle bytes (creating backup on first access)."""
    _, _, _, _, m = ym.load_package_manifest(game_root, pkg)
    _, cdir = ym.package_dirs(game_root, pkg)
    b = m.bundle_by_name.get(bname)
    if not b:
        raise AvatarDressupError(f"[{pkg}] 清单中未找到资源包：{bname}")

    ob_key = f"{pkg}:{bname}"
    existing = (st.get("orig_bundles") or {}).get(ob_key)
    if existing:
        bak_fp = existing.get("backup_path") or _orig_bundle_backup_path(
            data_root, pkg, bname, existing["orig_fhash"]
        )
        if os.path.isfile(bak_fp):
            with open(bak_fp, "rb") as f:
                return f.read(), b, existing
        # Fallback to cache dir by orig_fhash
        _, orig_dp, _ = ym.bundle_cache_paths(cdir, existing["orig_fhash"])
        if os.path.isfile(orig_dp):
            ge.atomic_copy_file(orig_dp, bak_fp)
            existing["backup_path"] = bak_fp
            with open(bak_fp, "rb") as f:
                return f.read(), b, existing

    dp = _ensure_cached_bundle(game_root, pkg, bname, allow_fetch=allow_fetch)
    rec = _record_orig_bundle(st, data_root, pkg, bname, b.fhash, b.fcrc, b.fsize, src_data_path=dp)
    bak_fp = rec["backup_path"]
    if os.path.isfile(bak_fp):
        with open(bak_fp, "rb") as f:
            return f.read(), b, rec
    with open(dp, "rb") as f:
        raw = f.read()
    ge.atomic_write_bytes(bak_fp, raw)
    return raw, b, rec


def _write_cache_bundle(cache_dir: str, data: bytes) -> Tuple[str, str, int]:
    fhash = ym.compute_md5(data)
    fcrc = ym.compute_crc32_hex(data)
    fsize = len(data)
    bdir, dp, ip = ym.bundle_cache_paths(cache_dir, fhash)
    os.makedirs(bdir, exist_ok=True)
    ge.atomic_write_bytes(dp, data)
    ge.atomic_write_bytes(ip, ym.build_cache_info_bytes(fcrc, fsize))
    return fhash, fcrc, fsize


def _patch_package_manifest_batch(
    game_root: str,
    pkg: str,
    updates: Sequence[Tuple[str, str, str, int]],
) -> None:
    """Apply a batch of (bundle_name, new_fhash, new_fcrc, new_fsize) patches atomically."""
    if not updates:
        return
    _, mp, hp, raw_m, pm = ym.load_package_manifest(game_root, pkg)
    patch_list: List[Tuple[ym.BundleRecord, str, str, int]] = []
    for bname, nfh, nfc, nfs in updates:
        b = pm.bundle_by_name.get(bname)
        if not b:
            raise AvatarDressupError(f"[{pkg}] 清单中未找到资源包：{bname}")
        if b.fhash != nfh or b.fcrc != nfc or b.fsize != int(nfs):
            patch_list.append((b, nfh, nfc, int(nfs)))
    if not patch_list:
        return
    new_m = ym.patch_manifest_bytes(raw_m, patch_list)
    ge.atomic_write_bytes(mp, new_m)
    ge.atomic_write_bytes(hp, ym.compute_md5(new_m).encode("ascii"))


def _cleanup_orphan_patched_cache(
    game_root: str,
    pkg: str,
    old_fhash: str,
    orig_fhash: str,
    st: Dict[str, Any],
) -> None:
    """Remove our temporary patched bundle folder once no longer referenced."""
    if not old_fhash or old_fhash == orig_fhash:
        return
    # Verify no other active entry references this fhash
    for e in st.get("entries") or []:
        if e.get("pkg") == pkg and e.get("new_fhash") == old_fhash:
            return
    # Also verify current manifest does not reference it
    try:
        _, _, _, _, pm = ym.load_package_manifest(game_root, pkg)
        if any(b.fhash == old_fhash for b in pm.bundles):
            return
        _, cdir = ym.package_dirs(game_root, pkg)
        bdir, _, _ = ym.bundle_cache_paths(cdir, old_fhash)
        if os.path.isdir(bdir):
            shutil.rmtree(bdir, ignore_errors=True)
    except Exception:
        pass


def _read_image_rgba_png(image_path: str) -> Tuple[Image.Image, bytes]:
    if not image_path or not os.path.isfile(image_path):
        raise AvatarDressupError(f"找不到图片文件：{image_path}")
    try:
        im = Image.open(image_path).convert("RGBA")
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        return im, buf.getvalue()
    except Exception as exc:
        raise AvatarDressupError(f"读取图片失败：{exc}") from exc


def _store_ops_file(data_root: str, prefix: str, raw: bytes, ext: str) -> str:
    h = hashlib.sha256(raw).hexdigest()[:14]
    safe = re.sub(r"[^A-Za-z0-9_.\-]+", "_", prefix)
    ext_clean = ext if ext.startswith(".") else f".{ext}"
    fp = os.path.join(_ops_cache_dir(data_root), f"{safe}_{h}{ext_clean}")
    if not os.path.isfile(fp):
        ge.atomic_write_bytes(fp, raw)
    return fp


def _safe_write_texture2d(tex_obj: Any, new_im: Image.Image) -> None:
    """Write RGBA PIL Image into a UnityPy Texture2D (inline RGBA32/DXT5, stream cleared)."""
    rgba = new_im.convert("RGBA")
    cur_fmt = int(getattr(tex_obj, "m_TextureFormat", TextureFormat.RGBA32))
    if cur_fmt in (TextureFormat.DXT5, TextureFormat.DXT1, TextureFormat.RGBA32, TextureFormat.RGB24):
        target_fmt = cur_fmt
    else:
        target_fmt = TextureFormat.RGBA32
    if getattr(tex_obj, "m_StreamData", None) is not None:
        tex_obj.m_StreamData.offset = 0
        tex_obj.m_StreamData.size = 0
        tex_obj.m_StreamData.path = ""
    tex_obj.m_MipCount = 1
    try:
        tex_obj.set_image(rgba, target_format=target_fmt)
        if getattr(tex_obj, "m_StreamData", None) is not None:
            tex_obj.m_StreamData.offset = 0
            tex_obj.m_StreamData.size = 0
            tex_obj.m_StreamData.path = ""
        tex_obj.save()
    except Exception:
        tex_obj.set_image(rgba, target_format=TextureFormat.RGBA32)
        if getattr(tex_obj, "m_StreamData", None) is not None:
            tex_obj.m_StreamData.offset = 0
            tex_obj.m_StreamData.size = 0
            tex_obj.m_StreamData.path = ""
        tex_obj.save()


def _media_ui_uses_mainpanel_spine(data_root: str) -> bool:
    """Return True if `media_ui_studio` currently has active patches on `game_spine_mainpanel`."""
    try:
        mst = ge.read_json(os.path.join(data_root, "media_ui_state.json"), {})
        if not isinstance(mst, dict):
            return False
        for e in mst.get("entries") or []:
            if str(e.get("bundle_name") or "") == MAINPANEL_SPINE_BUNDLE:
                return True
    except Exception:
        pass
    return False


# ---------------------------------------------------------------------------
# ConfigPackage Binary Parsers (`suit.bytes`, `itemsOptimizeCatItems1` & `13`)
# ---------------------------------------------------------------------------
def _locate_suit_list_offset(raw: bytes) -> int:
    """Locate the start of `(has_items=1, cnt:u32, first_suit...)` in ConfigPackage/suit.bytes.

    Normally starts at offset 1 (`raw[0]=1, raw[1]=1, raw[2:6]=cnt`), but official updates
    (e.g. 2026-12-31 2027 Year VIP) can include a root-level UTF-8 text prefix right after `raw[0]`:
      `raw[0]=1, u16_len, utf8_bytes, has_items=1, cnt:u32, ...`
    We validate candidates by checking the first suit record (`has_cloths`, `clen`, `cloth_ids`, `suit_id`).
    """
    n = len(raw)
    if n < 12 or raw[0] != 1:
        return -1

    def _looks_valid(pos: int) -> bool:
        if pos < 1 or pos + 5 > n or raw[pos] != 1:
            return False
        cnt = struct.unpack_from("<I", raw, pos + 1)[0]
        if not (50 <= cnt <= 10000):
            return False
        p = pos + 5
        if p >= n:
            return False
        has_c = raw[p]
        if has_c not in (0, 1):
            return False
        p += 1
        if has_c:
            if p + 4 > n:
                return False
            clen = struct.unpack_from("<I", raw, p)[0]
            if not (1 <= clen <= 30) or p + 4 + clen * 4 > n:
                return False
            p += 4 + clen * 4
        if p + 6 > n:
            return False
        sid = struct.unpack_from("<I", raw, p)[0]
        nlen = struct.unpack_from("<H", raw, p + 4)[0]
        return 1 <= sid <= 10000 and 1 <= nlen <= 120 and p + 6 + nlen <= n

    # Fast path 1: classic layout (offset 1)
    if _looks_valid(1):
        return 1
    # Fast path 2: root u16-prefixed string immediately after raw[0]
    if n > 8:
        rlen = struct.unpack_from("<H", raw, 1)[0]
        cand = 3 + rlen
        if _looks_valid(cand):
            return cand
    # Generic scan within first 2048 bytes for future-proof resilience
    for off in range(1, min(n - 10, 2048)):
        if raw[off] == 1 and _looks_valid(off):
            return off
    return -1


def parse_suit_bytes(raw: bytes) -> List[Dict[str, Any]]:
    """Exact parser for ConfigPackage/suit.bytes (handles both classic and root-prefixed layouts)."""
    start = _locate_suit_list_offset(raw)
    if start < 0:
        return []
    cnt = struct.unpack_from("<I", raw, start + 1)[0]
    pos = start + 5
    n = len(raw)
    out: List[Dict[str, Any]] = []
    for _ in range(cnt):
        if pos >= n:
            break
        has_cloths = raw[pos]
        pos += 1
        cloths: List[int] = []
        if has_cloths:
            if pos + 4 > n:
                break
            clen = struct.unpack_from("<I", raw, pos)[0]
            pos += 4
            if pos + clen * 4 > n:
                break
            cloths = list(struct.unpack_from(f"<{clen}I", raw, pos))
            pos += clen * 4
        if pos + 6 > n:
            break
        suit_id = struct.unpack_from("<I", raw, pos)[0]
        pos += 4
        nlen = struct.unpack_from("<H", raw, pos)[0]
        pos += 2
        name = raw[pos : pos + nlen].decode("utf-8", errors="replace")
        pos += nlen
        if pos + 2 > n:
            break
        dlen = struct.unpack_from("<H", raw, pos)[0]
        pos += 2
        desc = raw[pos : pos + dlen].decode("utf-8", errors="replace")
        pos += dlen
        if pos + 8 > n:
            break
        u1, u2 = struct.unpack_from("<II", raw, pos)
        pos += 8
        out.append(
            {
                "suit_id": int(suit_id),
                "name": name.strip(),
                "desc": desc.strip(),
                "cloth_ids": [int(c) for c in cloths],
                "u1": int(u1),
                "u2": int(u2),
            }
        )
    return out


def _parse_cat_items_exact(
    raw: bytes, pre_u32_count: int, post_u32_count: int
) -> Optional[List[Dict[str, Any]]]:
    """Exact binary parser for itemsOptimizeCatItems1 (5, 10) and itemsOptimizeCatItems13 (4, 7)."""
    if len(raw) < 5 or raw[0] != 1:
        return None
    cnt = struct.unpack_from("<I", raw, 1)[0]
    pos = 5
    n = len(raw)
    pre_bytes = pre_u32_count * 4
    post_bytes = post_u32_count * 4
    out: List[Dict[str, Any]] = []
    for _ in range(cnt):
        if pos + pre_bytes + 2 > n:
            return None
        pre_vals = struct.unpack_from(f"<{pre_u32_count}I", raw, pos)
        item_id = int(pre_vals[2])
        pos += pre_bytes
        nlen = struct.unpack_from("<H", raw, pos)[0]
        pos += 2
        if nlen > 256 or pos + nlen + post_bytes + 2 > n:
            return None
        name = raw[pos : pos + nlen].decode("utf-8", errors="replace").strip()
        pos += nlen
        pos += post_bytes
        plen = struct.unpack_from("<H", raw, pos)[0]
        pos += 2
        if plen > 32 or pos + plen + 4 > n:
            return None
        part = raw[pos : pos + plen].decode("utf-8", errors="replace").strip().lower()
        pos += plen
        pos += 4  # trailing uint32
        out.append({"cloth_id": item_id, "name": name, "part": part})
    if pos != n:
        return None
    return out


def _parse_cat_items_fallback(raw: bytes) -> List[Dict[str, Any]]:
    """Resilient fallback scanner if future game updates add fields to CatItems1/13."""
    parts = (b"foot", b"waist", b"head", b"hand", b"eye", b"back", b"mount", b"bg")
    pat = b"|".join(struct.pack("<H", len(p)) + p for p in parts)
    out: List[Dict[str, Any]] = []
    seen: set[int] = set()
    for m in re.finditer(pat, raw):
        part_off = m.start()
        plen = struct.unpack_from("<H", raw, part_off)[0]
        part = raw[part_off + 2 : part_off + 2 + plen].decode("ascii", errors="ignore")
        # Scan backward within 120 bytes for length-prefixed UTF-8 name and preceding item_id
        win_start = max(5, part_off - 120)
        best_item: Optional[Tuple[int, str]] = None
        for back in (28, 40, 32, 36, 44, 24):
            name_end = part_off - back
            if name_end <= win_start:
                continue
            for nlen in range(3, 64):
                nstart = name_end - nlen
                if nstart - 2 < win_start:
                    break
                if struct.unpack_from("<H", raw, nstart - 2)[0] == nlen:
                    try:
                        cand_name = raw[nstart:name_end].decode("utf-8")
                    except UnicodeDecodeError:
                        continue
                    if not cand_name.strip():
                        continue
                    for id_back in (8, 12, 4, 16):
                        id_off = nstart - 2 - id_back
                        if id_off >= 5:
                            cid = struct.unpack_from("<I", raw, id_off)[0]
                            if 100000 <= cid <= 9999999:
                                best_item = (cid, cand_name.strip())
                                break
                    if best_item:
                        break
            if best_item:
                break
        if best_item and best_item[0] not in seen:
            seen.add(best_item[0])
            out.append({"cloth_id": best_item[0], "name": best_item[1], "part": part})
    return out


def parse_items_cat_table(raw: bytes, cat_num: int) -> List[Dict[str, Any]]:
    """Parse itemsOptimizeCatItems1.bytes or itemsOptimizeCatItems13.bytes with fallback."""
    if cat_num == 1:
        res = _parse_cat_items_exact(raw, 5, 10)
        if res is not None:
            return res
    elif cat_num == 13:
        res = _parse_cat_items_exact(raw, 4, 7)
        if res is not None:
            return res
    # Try opposite exact layout before regex fallback
    for pre_c, post_c in ((5, 10), (4, 7)):
        res = _parse_cat_items_exact(raw, pre_c, post_c)
        if res is not None:
            return res
    return _parse_cat_items_fallback(raw)


# ---------------------------------------------------------------------------
# Unified Read-Only Catalog Builder (Cached per manifest versions)
# ---------------------------------------------------------------------------
def _build_catalog(game_root: str) -> Dict[str, Any]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise AvatarDressupError("请先在设置页选择有效的赛尔号游戏目录")
    cfg_ver, _, _, _, cfg_m = ym.load_package_manifest(norm, CFG_PKG)
    def_ver, _, _, _, def_m = ym.load_package_manifest(norm, DEF_PKG)
    cfg_fh = cfg_m.bundles[0].fhash if cfg_m.bundles else ""
    # Manifest path/version + bundle count signature (fhash changes don't change catalog asset layout)
    def_sig = f"{len(def_m.bundles)}:{len(def_m.assets)}"
    ckey = (norm, cfg_ver, cfg_fh, def_ver, def_sig)

    with _CATALOG_CACHE_LOCK:
        hit = _CATALOG_CACHE.get(ckey)
        if hit is not None:
            return hit

    # 1. ConfigPackage: suit.bytes + itemsOptimizeCatItems1 + itemsOptimizeCatItems13
    suits: List[Dict[str, Any]] = []
    raw_suit = ym.load_config_textasset_raw(norm, "suit")
    if raw_suit:
        _, _, sc = sfx._extract_textasset_script(raw_suit)
        suits = parse_suit_bytes(sc)

    cloth_meta: Dict[str, Dict[str, Any]] = {}
    for cat_num, tname in ((1, "itemsOptimizeCatItems1"), (13, "itemsOptimizeCatItems13")):
        raw_cat = ym.load_config_textasset_raw(norm, tname)
        if not raw_cat:
            continue
        _, _, sc = sfx._extract_textasset_script(raw_cat)
        for row in parse_items_cat_table(sc, cat_num):
            k = str(row["cloth_id"])
            if k not in cloth_meta or not cloth_meta[k].get("name"):
                cloth_meta[k] = {
                    "cloth_id": int(row["cloth_id"]),
                    "name": row["name"],
                    "part": row["part"] or "other",
                }

    # Map cloth_id -> suit_id/suit_name
    cloth_to_suit: Dict[str, Tuple[int, str]] = {}
    for s in suits:
        for cid in s["cloth_ids"]:
            cloth_to_suit.setdefault(str(cid), (s["suit_id"], s["name"]))

    # 2. Scan DefaultPackage manifest for cloth/swf, cloth/icon, suiticon, flyPetAni, flypet, nono
    swf_by_id: Dict[str, Tuple[str, str]] = {}  # cloth_id_str -> (bundle_name, asset_path)
    cloth_icon_by_id: Dict[str, Tuple[str, str]] = {}  # cloth_id_str -> (bundle_name, asset_path)
    suit_icon_by_id: Dict[str, Tuple[str, str]] = {}  # suit_id_str -> (bundle_name, asset_path)
    fly_by_id: Dict[str, Tuple[str, str]] = {}  # fly_id -> (bundle_name, asset_path)
    fly_icon_ids: set[str] = set()
    nonopet_bundles: Dict[str, str] = {}  # id -> bundle_name

    re_swf = re.compile(r"item/cloth/swf/([^/]+)/skeleton_data\.asset$", re.I)
    re_cicon = re.compile(r"item/cloth/icon/([^/]+)\.png$", re.I)
    re_sicon = re.compile(r"item/cloth/suiticon/([^/]+)\.png$", re.I)
    re_fly = re.compile(r"flypetani/([^/]+)/skeleton_data\.asset$", re.I)
    re_ficon = re.compile(r"assets/flypet/([^/]+)\.png$", re.I)
    re_nonopet = re.compile(r"^game_spinedata_nono_nonopet_(\d+)$", re.I)

    for ap, bid in def_m.assets:
        low = ap.lower()
        bname = def_m.bundles[bid].name
        if "item/cloth/" in low:
            m = re_swf.search(ap)
            if m:
                swf_by_id[m.group(1)] = (bname, ap)
                continue
            m = re_cicon.search(ap)
            if m:
                cloth_icon_by_id[m.group(1)] = (bname, ap)
                continue
            m = re_sicon.search(ap)
            if m:
                suit_icon_by_id[m.group(1)] = (bname, ap)
                continue
        elif "flypetani/" in low:
            m = re_fly.search(ap)
            if m:
                fly_by_id[m.group(1)] = (bname, ap)
        elif "assets/flypet/" in low:
            m = re_ficon.search(ap)
            if m:
                fly_icon_ids.add(m.group(1))

    for b in def_m.bundles:
        m = re_nonopet.match(b.name)
        if m:
            nonopet_bundles[m.group(1)] = b.name

    cat = {
        "suits": suits,
        "suits_by_id": {s["suit_id"]: s for s in suits},
        "cloth_meta": cloth_meta,
        "cloth_to_suit": cloth_to_suit,
        "swf_by_id": swf_by_id,
        "cloth_icon_by_id": cloth_icon_by_id,
        "suit_icon_by_id": suit_icon_by_id,
        "fly_by_id": fly_by_id,
        "fly_icon_ids": fly_icon_ids,
        "nonopet_bundles": nonopet_bundles,
    }
    with _CATALOG_CACHE_LOCK:
        _CATALOG_CACHE.clear()
        _CATALOG_CACHE[ckey] = cat
    return cat


def _resolve_cloth_meta(cat: Dict[str, Any], cid_str: str) -> Dict[str, Any]:
    cm = cat["cloth_meta"]
    info = cm.get(cid_str)
    if info:
        return info
    if "_" in cid_str:
        base_id, suffix = cid_str.split("_", 1)
        base_info = cm.get(base_id)
        if base_info:
            return {
                "cloth_id": cid_str,
                "name": f"{base_info['name']} (形态{suffix})",
                "part": base_info["part"],
            }
    return {
        "cloth_id": int(cid_str) if cid_str.isdigit() else cid_str,
        "name": f"装扮 #{cid_str}",
        "part": "other",
    }


def _bundle_cached_map(game_root: str, pkg: str) -> Tuple[ym.ParsedManifest, str, Dict[str, bool]]:
    _, _, _, _, pm = ym.load_package_manifest(game_root, pkg)
    _, cdir = ym.package_dirs(game_root, pkg)
    cache_flags: Dict[str, bool] = {}
    return pm, cdir, cache_flags


def _is_bundle_cached(pm: ym.ParsedManifest, cdir: str, cache_flags: Dict[str, bool], bname: str) -> bool:
    hit = cache_flags.get(bname)
    if hit is not None:
        return hit
    b = pm.bundle_by_name.get(bname)
    ok = bool(b and os.path.isfile(ym.bundle_cache_paths(cdir, b.fhash)[1]))
    cache_flags[bname] = ok
    return ok


# ---------------------------------------------------------------------------
# Public Listing APIs
# ---------------------------------------------------------------------------
def list_suits(
    game_root: str,
    data_root: str,
    *,
    query: str = "",
    only_cached: bool = False,
    limit: int = 80,
    offset: int = 0,
) -> Dict[str, Any]:
    """List official suits from ConfigPackage/suit.bytes with part & cache status."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"items": [], "total": 0, "matched": 0, "modified_count": 0, "limit": limit, "offset": offset}
    cat = _build_catalog(norm)
    dm, dcdir, cflags = _bundle_cached_map(norm, DEF_PKG)
    st = load_avatar_state(data_root)

    mod_cloth_map: Dict[str, Dict[str, Any]] = {}
    for e in st.get("entries") or []:
        if e.get("kind") in ("cloth_swap", "cloth_tex"):
            mod_cloth_map[str(e.get("target_id") or "")] = e

    q = (query or "").strip().lower()
    all_suits = cat["suits"]
    matched_rows: List[Dict[str, Any]] = []
    modified_suit_count = 0

    for s in all_suits:
        sid = s["suit_id"]
        sid_str = str(sid)
        sicon_hit = cat["suit_icon_by_id"].get(sid_str)
        icon_cached = bool(sicon_hit and _is_bundle_cached(dm, dcdir, cflags, sicon_hit[0]))

        parts_detail: List[Dict[str, Any]] = []
        swf_parts = 0
        cached_parts = 0
        mod_parts = 0
        part_search_tokens: List[str] = []

        for cid in s["cloth_ids"]:
            cid_str = str(cid)
            meta = _resolve_cloth_meta(cat, cid_str)
            swf_hit = cat["swf_by_id"].get(cid_str)
            has_swf = swf_hit is not None
            swf_cached = bool(swf_hit and _is_bundle_cached(dm, dcdir, cflags, swf_hit[0]))
            if has_swf:
                swf_parts += 1
                if swf_cached:
                    cached_parts += 1
            me = mod_cloth_map.get(cid_str)
            if me:
                mod_parts += 1
            part_code = meta["part"]
            part_search_tokens.append(f"{cid_str} {meta['name']}")
            parts_detail.append(
                {
                    "cloth_id": cid,
                    "name": meta["name"],
                    "part": part_code,
                    "part_label": PART_LABELS.get(part_code, part_code),
                    "has_swf": has_swf,
                    "swf_cached": swf_cached,
                    "bundle_name": swf_hit[0] if swf_hit else "",
                    "modified": me is not None,
                    "mod_desc": str(me.get("source_desc") or "") if me else "",
                }
            )

        parts_detail.sort(key=lambda x: (PART_SORT_ORDER.get(x["part"], 50), x["cloth_id"]))
        is_mod = mod_parts > 0
        if is_mod:
            modified_suit_count += 1

        all_cached = swf_parts > 0 and cached_parts == swf_parts
        any_cached = cached_parts > 0
        if only_cached and not any_cached:
            continue
        if q:
            hay = f"{sid_str} {s['name']} {s['desc']} {' '.join(part_search_tokens)}".lower()
            if q not in hay:
                continue

        matched_rows.append(
            {
                "suit_id": sid,
                "name": s["name"],
                "desc": s["desc"],
                "cloth_ids": s["cloth_ids"],
                "parts": parts_detail,
                "has_icon": sicon_hit is not None,
                "icon_cached": icon_cached,
                "cached": all_cached,
                "any_cached": any_cached,
                "swf_parts_count": swf_parts,
                "cached_parts_count": cached_parts,
                "modified": is_mod,
                "modified_parts_count": mod_parts,
            }
        )

    matched_rows.sort(key=lambda x: x["suit_id"])
    lim = max(1, min(500, int(limit or 80)))
    off = max(0, int(offset or 0))
    return {
        "items": matched_rows[off : off + lim],
        "total": len(all_suits),
        "matched": len(matched_rows),
        "modified_count": modified_suit_count,
        "limit": lim,
        "offset": off,
    }


def list_cloth_parts(
    game_root: str,
    data_root: str,
    *,
    query: str = "",
    part_filter: str = "",
    only_cached: bool = False,
    limit: int = 80,
    offset: int = 0,
) -> Dict[str, Any]:
    """List individual cloth parts (head/eye/hand/waist/foot/back/bg) across CatItems & swf."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {
            "items": [],
            "total": 0,
            "matched": 0,
            "modified_count": 0,
            "part_counts": {},
            "limit": limit,
            "offset": offset,
        }
    cat = _build_catalog(norm)
    dm, dcdir, cflags = _bundle_cached_map(norm, DEF_PKG)
    st = load_avatar_state(data_root)

    mod_map: Dict[str, Dict[str, Any]] = {}
    for e in st.get("entries") or []:
        if e.get("kind") in ("cloth_swap", "cloth_tex"):
            mod_map[str(e.get("target_id") or "")] = e

    # Union of all cloth/swf IDs and non-mount CatItems1/13 IDs
    all_ids: set[str] = set(cat["swf_by_id"].keys())
    for cid_str, info in cat["cloth_meta"].items():
        if info.get("part") != "mount":
            all_ids.add(cid_str)

    q = (query or "").strip().lower()
    pf = (part_filter or "").strip().lower()

    part_counts: Dict[str, int] = {}
    modified_count = 0
    matched_rows: List[Dict[str, Any]] = []

    def _sort_key(cid_s: str) -> Tuple[int, int, str]:
        if cid_s.isdigit():
            return (0, int(cid_s), "")
        head = cid_s.split("_", 1)[0]
        if head.isdigit():
            return (0, int(head), cid_s)
        return (1, 0, cid_s)

    for cid_str in sorted(all_ids, key=_sort_key):
        meta = _resolve_cloth_meta(cat, cid_str)
        part_code = meta["part"] or "other"
        if part_code == "mount" and cid_str not in cat["swf_by_id"]:
            continue
        part_counts[part_code] = part_counts.get(part_code, 0) + 1

        swf_hit = cat["swf_by_id"].get(cid_str)
        icon_hit = cat["cloth_icon_by_id"].get(cid_str)
        swf_cached = bool(swf_hit and _is_bundle_cached(dm, dcdir, cflags, swf_hit[0]))
        icon_cached = bool(icon_hit and _is_bundle_cached(dm, dcdir, cflags, icon_hit[0]))
        suit_info = cat["cloth_to_suit"].get(cid_str) or cat["cloth_to_suit"].get(cid_str.split("_", 1)[0])
        suit_id = suit_info[0] if suit_info else 0
        suit_name = suit_info[1] if suit_info else ""

        me = mod_map.get(cid_str)
        if me:
            modified_count += 1

        if only_cached and not swf_cached:
            continue
        if pf and pf != "all" and part_code != pf:
            continue
        if q:
            hay = f"{cid_str} {meta['name']} {part_code} {PART_LABELS.get(part_code, '')} {suit_name}".lower()
            if q not in hay:
                continue

        matched_rows.append(
            {
                "cloth_id": int(cid_str) if cid_str.isdigit() else cid_str,
                "id_str": cid_str,
                "name": meta["name"],
                "part": part_code,
                "part_label": PART_LABELS.get(part_code, part_code),
                "suit_id": suit_id,
                "suit_name": suit_name,
                "has_swf": swf_hit is not None,
                "swf_cached": swf_cached,
                "cached": swf_cached,
                "has_icon": icon_hit is not None,
                "icon_cached": icon_cached,
                "bundle_name": swf_hit[0] if swf_hit else "",
                "modified": me is not None,
                "mod_desc": str(me.get("source_desc") or "") if me else "",
                "entry_id": str(me.get("id") or "") if me else "",
            }
        )

    lim = max(1, min(500, int(limit or 80)))
    off = max(0, int(offset or 0))
    return {
        "items": matched_rows[off : off + lim],
        "total": len(all_ids),
        "matched": len(matched_rows),
        "modified_count": modified_count,
        "part_counts": part_counts,
        "limit": lim,
        "offset": off,
    }


def list_fly_mounts(
    game_root: str,
    data_root: str,
    *,
    query: str = "",
) -> Dict[str, Any]:
    """List all 36 DragonBones fly mounts (`DefaultPackage/art_ui_flypetani_<id>`)."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"items": [], "total": 0, "matched": 0, "modified_count": 0}
    cat = _build_catalog(norm)
    dm, dcdir, cflags = _bundle_cached_map(norm, DEF_PKG)
    st = load_avatar_state(data_root)
    icon_bundle_cached = _is_bundle_cached(dm, dcdir, cflags, FLY_ICON_BUNDLE)

    mod_map: Dict[str, Dict[str, Any]] = {}
    for e in st.get("entries") or []:
        if e.get("kind") in ("fly_swap", "fly_tex"):
            mod_map[str(e.get("target_id") or "")] = e

    q = (query or "").strip().lower()
    items: List[Dict[str, Any]] = []
    modified_count = 0

    for fid in sorted(cat["fly_by_id"].keys(), key=lambda s: (0, int(s)) if s.isdigit() else (1, s)):
        bname, ap = cat["fly_by_id"][fid]
        meta = cat["cloth_meta"].get(fid) or {}
        name = str(meta.get("name") or f"飞行坐骑 #{fid}")
        cached = _is_bundle_cached(dm, dcdir, cflags, bname)
        b = dm.bundle_by_name.get(bname)
        me = mod_map.get(fid)
        if me:
            modified_count += 1
        if q and q not in f"{fid} {name} {bname}".lower():
            continue
        items.append(
            {
                "id": fid,
                "name": name,
                "bundle_name": bname,
                "asset_path": ap,
                "fsize": int(b.fsize) if b else 0,
                "cached": cached,
                "has_icon": fid in cat["fly_icon_ids"],
                "icon_cached": icon_bundle_cached and (fid in cat["fly_icon_ids"]),
                "modified": me is not None,
                "mod_desc": str(me.get("source_desc") or "") if me else "",
                "entry_id": str(me.get("id") or "") if me else "",
            }
        )

    return {
        "items": items,
        "total": len(cat["fly_by_id"]),
        "matched": len(items),
        "modified_count": modified_count,
    }


def _enumerate_nono_targets_raw(game_root: str) -> List[Dict[str, Any]]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return []
    cat = _build_catalog(norm)
    dm, dcdir, cflags = _bundle_cached_map(norm, DEF_PKG)
    targets: List[Dict[str, Any]] = []

    # 1. MainPanel giant NoNo Spine (`game_spine_mainpanel` -> Texture2D `nono`)
    b_mp = dm.bundle_by_name.get(MAINPANEL_SPINE_BUNDLE)
    if b_mp:
        targets.append(
            {
                "target_key": "mainpanel_nono",
                "category": "mainpanel",
                "category_label": "主界面大 NoNo",
                "name": "大厅主界面 · 大 NoNo Spine 贴图",
                "desc": "飞船大厅右下角可点击的动态大 NoNo（game_spine_mainpanel / nono，249×149）",
                "bundle_name": MAINPANEL_SPINE_BUNDLE,
                "tex_name": "nono",
                "cached": _is_bundle_cached(dm, dcdir, cflags, MAINPANEL_SPINE_BUNDLE),
            }
        )

    # 2. Map scene NoNo forms
    for tkey, bname, tname, label in _NONO_SCENE_SLOTS:
        if dm.bundle_by_name.get(bname):
            targets.append(
                {
                    "target_key": tkey,
                    "category": "scene",
                    "category_label": "场景跟随 NoNo",
                    "name": label,
                    "desc": f"大地图场景跟随 NoNo 外观贴图（{bname}）",
                    "bundle_name": bname,
                    "tex_name": tname,
                    "cached": _is_bundle_cached(dm, dcdir, cflags, bname),
                }
            )

    # 3. NoNo Spine pet forms (`game_spinedata_nono_nonopet_<id>`)
    for np_id in sorted(cat["nonopet_bundles"].keys(), key=lambda s: int(s) if s.isdigit() else 0):
        bname = cat["nonopet_bundles"][np_id]
        targets.append(
            {
                "target_key": f"nonopet_{np_id}",
                "category": "nonopet",
                "category_label": "NoNo 形态 Spine",
                "name": f"NoNo 形态 #{np_id}",
                "desc": f"NoNo 变身/专属形态 Spine 贴图（{bname}）",
                "bundle_name": bname,
                "tex_name": f"nonoPet_{np_id}",
                "cached": _is_bundle_cached(dm, dcdir, cflags, bname),
            }
        )

    # 4. NoNo chip icons (`art_ui_nono_chip`)
    b_chip = dm.bundle_by_name.get(NONO_CHIP_BUNDLE)
    if b_chip:
        chip_cached = _is_bundle_cached(dm, dcdir, cflags, NONO_CHIP_BUNDLE)
        chip_ids: List[str] = []
        for ap, bid in dm.assets:
            if bid == b_chip.index:
                stem = os.path.splitext(os.path.basename(ap))[0]
                if stem:
                    chip_ids.append(stem)
        for cid in sorted(set(chip_ids), key=lambda s: (0, int(s)) if s.isdigit() else (1, s)):
            targets.append(
                {
                    "target_key": f"chip_{cid}",
                    "category": "chip",
                    "category_label": "NoNo 芯片图标",
                    "name": f"NoNo 芯片 #{cid}",
                    "desc": f"NoNo 芯片贴图（art_ui_nono_chip / {cid}，114×114）",
                    "bundle_name": NONO_CHIP_BUNDLE,
                    "tex_name": cid,
                    "cached": chip_cached,
                }
            )

    return targets


def list_nono_targets(game_root: str, data_root: str) -> Dict[str, Any]:
    """List customizable NoNo Spine & chip texture targets."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"items": [], "total": 0, "modified_count": 0, "categories": {}}
    raw_targets = _enumerate_nono_targets_raw(norm)
    st = load_avatar_state(data_root)
    mod_map: Dict[str, Dict[str, Any]] = {}
    for e in st.get("entries") or []:
        if e.get("kind") == "nono_tex":
            mod_map[str(e.get("target_id") or "")] = e

    cats: Dict[str, int] = {}
    modified_count = 0
    for item in raw_targets:
        cats[item["category"]] = cats.get(item["category"], 0) + 1
        me = mod_map.get(item["target_key"])
        item["modified"] = me is not None
        item["mod_desc"] = str(me.get("source_desc") or "") if me else ""
        item["entry_id"] = str(me.get("id") or "") if me else ""
        if me:
            modified_count += 1

    return {
        "items": raw_targets,
        "total": len(raw_targets),
        "modified_count": modified_count,
        "categories": cats,
    }


def _resolve_nono_target(game_root: str, target_key: str) -> Dict[str, Any]:
    tk = str(target_key or "").strip()
    if tk.lower() in ("nono", "mainpanel", "mainpanel_nono"):
        tk = "mainpanel_nono"
    for item in _enumerate_nono_targets_raw(game_root):
        if item["target_key"] == tk:
            return item
    raise AvatarDressupError(f"未找到指定的 NoNo 目标：{target_key}")


# ---------------------------------------------------------------------------
# DragonBones Bundle Surgical Helpers (Cloth Parts & Fly Mounts)
# ---------------------------------------------------------------------------
def _find_dragonbones_pids(
    env: Any, container_asset_path_lower: Optional[str] = None
) -> Tuple[Any, Any, Any, Any]:
    """Locate (mb_obj, db_json_obj, ta_json_obj, tex_obj) for a DragonBones asset in env."""
    objs = {o.path_id: o for o in env.objects}
    mb_obj = None

    if container_asset_path_lower:
        want = container_asset_path_lower.lower()
        for o in env.objects:
            if o.type.name == "AssetBundle":
                ab = o.read_typetree()
                for k, v in ab.get("m_Container") or []:
                    if str(k).lower() == want:
                        pid = int((v.get("asset") or {}).get("m_PathID", 0))
                        mb_obj = objs.get(pid)
                        break
                if mb_obj is not None:
                    break

    if mb_obj is None:
        # Single-item bundle fallback (e.g., flyPetAni)
        for o in env.objects:
            if o.type.name == "MonoBehaviour":
                try:
                    tr = o.read_typetree()
                except Exception:
                    continue
                if "dragonBonesJSON" in tr and tr.get("textureAtlas"):
                    mb_obj = o
                    break

    if mb_obj is None:
        raise AvatarDressupError(f"在资源包中未找到 DragonBones skeleton_Data：{container_asset_path_lower or ''}")

    tr = mb_obj.read_typetree()
    db_pid = int((tr.get("dragonBonesJSON") or {}).get("m_PathID", 0))
    ta_list = tr.get("textureAtlas") or []
    if not db_pid or not ta_list:
        raise AvatarDressupError("skeleton_Data 缺少 dragonBonesJSON 或 textureAtlas 引用")

    ta_entry = ta_list[0]
    ta_pid = int((ta_entry.get("textureAtlasJSON") or {}).get("m_PathID", 0))
    tx_pid = int((ta_entry.get("texture") or {}).get("m_PathID", 0))
    db_obj = objs.get(db_pid)
    ta_obj = objs.get(ta_pid)
    tx_obj = objs.get(tx_pid)
    if not (db_obj and ta_obj and tx_obj):
        raise AvatarDressupError("skeleton_Data 引用的内部 TextAsset/Texture2D 对象缺失")
    return mb_obj, db_obj, ta_obj, tx_obj


def _read_textasset_json(ta_obj: Any) -> Dict[str, Any]:
    raw = ta_obj.get_raw_data()
    _, _, script_bytes = sfx._extract_textasset_script(raw)
    return json.loads(script_bytes.decode("utf-8"))


def _write_textasset_json(ta_obj: Any, data: Dict[str, Any]) -> None:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    new_raw = sfx._rebuild_textasset_raw(ta_obj.get_raw_data(), payload)
    ta_obj.set_raw_data(new_raw)


def _extract_dragonbones_snapshot(
    bundle_bytes: bytes, asset_path_lower: Optional[str]
) -> Tuple[Dict[str, Any], Dict[str, Any], bytes]:
    """Read (db_json, ta_json, png_bytes) from a DragonBones bundle."""
    env = UnityPy.load(bundle_bytes)
    _, db_obj, ta_obj, tx_obj = _find_dragonbones_pids(env, asset_path_lower)
    db_js = _read_textasset_json(db_obj)
    ta_js = _read_textasset_json(ta_obj)
    im = tx_obj.read().image.convert("RGBA")
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return db_js, ta_js, buf.getvalue()


def _patch_dragonbones_swap_in_env(
    env: Any,
    target_id: str,
    target_asset_path_lower: Optional[str],
    src_db_js: Dict[str, Any],
    src_ta_js: Dict[str, Any],
    src_png_bytes: bytes,
) -> None:
    """Surgically overwrite ONE DragonBones item in `env`, preserving target's identity & siblings."""
    _, tgt_db_obj, tgt_ta_obj, tgt_tx_obj = _find_dragonbones_pids(env, target_asset_path_lower)
    orig_db = _read_textasset_json(tgt_db_obj)
    orig_ta = _read_textasset_json(tgt_ta_obj)

    new_db = json.loads(json.dumps(src_db_js))
    new_ta = json.loads(json.dumps(src_ta_js))

    new_db["name"] = str(target_id)
    orig_arms = orig_db.get("armature") or []
    new_arms = new_db.get("armature") or []
    if new_arms:
        if orig_arms and orig_arms[0].get("name"):
            new_arms[0]["name"] = orig_arms[0]["name"]
        else:
            new_arms[0]["name"] = f"cloth_{target_id}"

    new_ta["name"] = str(target_id)
    if orig_ta.get("imagePath"):
        new_ta["imagePath"] = orig_ta["imagePath"]

    _write_textasset_json(tgt_db_obj, new_db)
    _write_textasset_json(tgt_ta_obj, new_ta)

    src_im = Image.open(io.BytesIO(src_png_bytes)).convert("RGBA")
    _safe_write_texture2d(tgt_tx_obj.read(), src_im)


def _patch_dragonbones_tex_in_env(
    env: Any,
    target_asset_path_lower: Optional[str],
    custom_png_bytes: bytes,
) -> Tuple[Tuple[int, int], Tuple[int, int]]:
    """Surgically overwrite ONE DragonBones Texture2D, resizing to original dims for UV safety."""
    _, _, _, tgt_tx_obj = _find_dragonbones_pids(env, target_asset_path_lower)
    td = tgt_tx_obj.read()
    orig_w, orig_h = int(td.m_Width), int(td.m_Height)
    im = Image.open(io.BytesIO(custom_png_bytes)).convert("RGBA")
    in_size = im.size
    if orig_w > 0 and orig_h > 0 and im.size != (orig_w, orig_h):
        im = im.resize((orig_w, orig_h), Image.Resampling.LANCZOS)
    _safe_write_texture2d(td, im)
    return in_size, (orig_w, orig_h)


# ---------------------------------------------------------------------------
# Preview PNG Extraction (`extract_preview_png`)
# ---------------------------------------------------------------------------
def _ram_get_preview(key: Tuple[str, str, str]) -> Optional[bytes]:
    with _PREVIEW_RAM_LOCK:
        hit = _PREVIEW_RAM_CACHE.get(key)
        if hit is not None:
            _PREVIEW_RAM_CACHE.move_to_end(key)
        return hit


def _ram_put_preview(key: Tuple[str, str, str], data: bytes) -> None:
    if len(data) > 4_000_000:
        return
    with _PREVIEW_RAM_LOCK:
        _PREVIEW_RAM_CACHE[key] = data
        _PREVIEW_RAM_CACHE.move_to_end(key)
        while len(_PREVIEW_RAM_CACHE) > _PREVIEW_RAM_MAX:
            _PREVIEW_RAM_CACHE.popitem(last=False)


def _extract_named_texture_or_sprite_from_bundle(bundle_path: str, name: str) -> Optional[bytes]:
    """Extract a standalone Texture2D or direct Sprite by m_Name from a bundle."""
    with open(bundle_path, "rb") as f:
        env = UnityPy.load(f.read())
    want = str(name or "").strip()
    want_low = want.lower()
    tex_fallback = None
    for o in env.objects:
        if o.type.name == "Texture2D":
            td = o.read()
            if str(td.m_Name or "") == want:
                buf = io.BytesIO()
                td.image.convert("RGBA").save(buf, format="PNG")
                return buf.getvalue()
            if str(td.m_Name or "").lower() == want_low and tex_fallback is None:
                tex_fallback = td
    if tex_fallback is not None:
        buf = io.BytesIO()
        tex_fallback.image.convert("RGBA").save(buf, format="PNG")
        return buf.getvalue()
    for o in env.objects:
        if o.type.name == "Sprite":
            sp = o.read()
            if str(sp.m_Name or "").lower() == want_low:
                buf = io.BytesIO()
                sp.image.convert("RGBA").save(buf, format="PNG")
                return buf.getvalue()
    return None


def extract_preview_png(
    game_root: str,
    data_root: str,
    kind: str,
    item_id: str,
) -> Optional[bytes]:
    """Extract PNG preview bytes (strictly read-only on game_root; auto-cached by bundle hash).

    Supported `kind`:
    - `suit_icon`  : `Assets/Art/Ui/assets/item/cloth/suiticon/<item_id>.png`
    - `cloth_icon` : `Assets/Art/Ui/assets/item/cloth/icon/<item_id>.png`
    - `cloth_tex`  : DragonBones Texture2D of `cloth/swf/<item_id>/skeleton_Data.asset`
    - `fly_icon`   : SpriteAtlas icon of fly mount `<item_id>` from `art_ui_flypet`
    - `fly_tex`    : DragonBones Texture2D of `art_ui_flypetani_<item_id>`
    - `nono_tex`   : NoNo Texture2D for `target_key` (e.g. `mainpanel_nono`, `scene_normal_nono`, `chip_700800`)
    - `follow_tex` : FlashTools atlas Texture2D of `FollowPackage/ffollows_<item_id>`
    """
    norm = ge.normalize_game_root(game_root)
    k = str(kind or "").strip().lower()
    iid = str(item_id or "").strip()
    if not norm or not k or not iid:
        return None

    # FollowPackage preview (extra utility)
    if k == "follow_tex":
        try:
            _, _, _, _, fm = ym.load_package_manifest(norm, FOLLOW_PKG)
            _, fcdir = ym.package_dirs(norm, FOLLOW_PKG)
        except Exception:
            return None
        b = fm.bundle_by_name.get(f"ffollows_{iid}")
        if not b:
            return None
        _, dp, _ = ym.bundle_cache_paths(fcdir, b.fhash)
        if not os.path.isfile(dp):
            return None
        ck = (k, b.fhash, iid)
        hit = _ram_get_preview(ck)
        if hit is not None:
            return hit
        disk_p = _preview_cache_path(data_root, k, b.fhash, iid) if data_root else ""
        if disk_p and os.path.isfile(disk_p):
            with open(disk_p, "rb") as f:
                data = f.read()
            _ram_put_preview(ck, data)
            return data
        with open(dp, "rb") as f:
            env = UnityPy.load(f.read())
        for o in env.objects:
            if o.type.name == "Texture2D":
                buf = io.BytesIO()
                o.read().image.convert("RGBA").save(buf, format="PNG")
                data = buf.getvalue()
                if disk_p:
                    try:
                        ge.atomic_write_bytes(disk_p, data)
                    except Exception:
                        pass
                _ram_put_preview(ck, data)
                return data
        return None

    cat = _build_catalog(norm)
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, dcdir = ym.package_dirs(norm, DEF_PKG)

    bname = ""
    asset_path = ""
    tex_name = ""

    if k == "suit_icon":
        hit = cat["suit_icon_by_id"].get(iid)
        if not hit:
            return None
        bname, asset_path = hit
        tex_name = iid
    elif k == "cloth_icon":
        hit = cat["cloth_icon_by_id"].get(iid)
        if not hit:
            return None
        bname, asset_path = hit
        tex_name = iid
    elif k == "cloth_tex":
        hit = cat["swf_by_id"].get(iid)
        if not hit:
            return None
        bname, asset_path = hit
    elif k == "fly_icon":
        bname = FLY_ICON_BUNDLE
        tex_name = iid
    elif k == "fly_tex":
        hit = cat["fly_by_id"].get(iid)
        if not hit:
            return None
        bname, asset_path = hit
    elif k == "nono_tex":
        try:
            nt = _resolve_nono_target(norm, iid)
        except AvatarDressupError:
            return None
        bname = nt["bundle_name"]
        tex_name = nt["tex_name"]
        iid = nt["target_key"]
    else:
        return None

    b = dm.bundle_by_name.get(bname)
    if not b:
        return None
    _, dp, _ = ym.bundle_cache_paths(dcdir, b.fhash)
    if not os.path.isfile(dp):
        return None

    # Fly mount icon uses SpriteAtlas via ui_atlas_patcher's 3-layer cache
    if k == "fly_icon":
        try:
            return uap.extract_sprite_or_texture_png_cached(
                dp, b.fhash, tex_name, data_root=data_root, bundle_tag=bname
            )
        except Exception:
            return None

    ck = (k, b.fhash, iid)
    ram_hit = _ram_get_preview(ck)
    if ram_hit is not None:
        return ram_hit

    disk_p = _preview_cache_path(data_root, k, b.fhash, iid) if data_root else ""
    if disk_p and os.path.isfile(disk_p):
        try:
            with open(disk_p, "rb") as f:
                data = f.read()
            _ram_put_preview(ck, data)
            return data
        except OSError:
            pass

    png_bytes: Optional[bytes] = None
    if k in ("suit_icon", "cloth_icon", "nono_tex"):
        png_bytes = _extract_named_texture_or_sprite_from_bundle(dp, tex_name)
        if png_bytes is None and k == "nono_tex":
            # Fallback for single-texture NoNo bundles where Texture2D name differs slightly
            with open(dp, "rb") as f:
                env = UnityPy.load(f.read())
            tlist = [o for o in env.objects if o.type.name == "Texture2D"]
            if len(tlist) == 1:
                buf = io.BytesIO()
                tlist[0].read().image.convert("RGBA").save(buf, format="PNG")
                png_bytes = buf.getvalue()
    elif k in ("cloth_tex", "fly_tex"):
        with open(dp, "rb") as f:
            env = UnityPy.load(f.read())
        try:
            _, _, _, tx_obj = _find_dragonbones_pids(env, asset_path.lower())
            buf = io.BytesIO()
            tx_obj.read().image.convert("RGBA").save(buf, format="PNG")
            png_bytes = buf.getvalue()
        except Exception:
            png_bytes = None

    if png_bytes:
        if disk_p:
            try:
                ge.atomic_write_bytes(disk_p, png_bytes)
            except Exception:
                pass
        _ram_put_preview(ck, png_bytes)
    return png_bytes


# ---------------------------------------------------------------------------
# Replay-Based Bundle Patching & Byte-Exact Restore Engine
# ---------------------------------------------------------------------------
def _restore_bundle_exact(
    game_root: str,
    data_root: str,
    st: Dict[str, Any],
    pkg: str,
    bname: str,
    *,
    defer_manifest: Optional[List[Tuple[str, str, str, int]]] = None,
) -> bool:
    """Restore a bundle (both CacheBundleFiles and manifest entry) to exact original bytes."""
    ob_key = f"{pkg}:{bname}"
    ob = (st.get("orig_bundles") or {}).get(ob_key)
    if not ob:
        return False

    orig_fhash = ob["orig_fhash"]
    orig_fcrc = ob["orig_fcrc"]
    orig_fsize = int(ob["orig_fsize"])
    bak_fp = ob.get("backup_path") or _orig_bundle_backup_path(data_root, pkg, bname, orig_fhash)

    _, _, _, _, pm = ym.load_package_manifest(game_root, pkg)
    _, cdir = ym.package_dirs(game_root, pkg)
    b = pm.bundle_by_name.get(bname)
    prev_fhash = b.fhash if b else ""

    # Special coexistence check for `game_spine_mainpanel`
    if pkg == DEF_PKG and bname == MAINPANEL_SPINE_BUNDLE and _media_ui_uses_mainpanel_spine(data_root):
        if b and os.path.isfile(bak_fp):
            _, cur_dp, _ = ym.bundle_cache_paths(cdir, b.fhash)
            if os.path.isfile(cur_dp):
                # Restore ONLY the `nono` Texture2D from pristine backup onto current bundle
                orig_nono_png = _extract_named_texture_or_sprite_from_bundle(bak_fp, "nono")
                if orig_nono_png:
                    with open(cur_dp, "rb") as f:
                        env = UnityPy.load(f.read())
                    im = Image.open(io.BytesIO(orig_nono_png)).convert("RGBA")
                    for o in env.objects:
                        if o.type.name == "Texture2D":
                            td = o.read()
                            if str(td.m_Name or "").lower() == "nono":
                                _safe_write_texture2d(td, im)
                                break
                    new_bytes = bytes(env.file.save(packer="lz4"))
                    nfh, nfc, nfs = _write_cache_bundle(cdir, new_bytes)
                    if defer_manifest is not None:
                        defer_manifest.append((bname, nfh, nfc, nfs))
                    else:
                        _patch_package_manifest_batch(game_root, pkg, [(bname, nfh, nfc, nfs)])
                    st.get("orig_bundles", {}).pop(ob_key, None)
                    return True

    # Ensure pristine original __data and __info exist in CacheBundleFiles
    bdir, orig_dp, orig_ip = ym.bundle_cache_paths(cdir, orig_fhash)
    if os.path.isfile(bak_fp):
        if not os.path.isfile(orig_dp):
            os.makedirs(bdir, exist_ok=True)
            ge.atomic_copy_file(bak_fp, orig_dp)
        if not os.path.isfile(orig_ip):
            os.makedirs(bdir, exist_ok=True)
            ge.atomic_write_bytes(orig_ip, ym.build_cache_info_bytes(orig_fcrc, orig_fsize))

    if b and (b.fhash != orig_fhash or b.fcrc != orig_fcrc or b.fsize != orig_fsize):
        if defer_manifest is not None:
            defer_manifest.append((bname, orig_fhash, orig_fcrc, orig_fsize))
        else:
            _patch_package_manifest_batch(game_root, pkg, [(bname, orig_fhash, orig_fcrc, orig_fsize)])

    st.get("orig_bundles", {}).pop(ob_key, None)
    if defer_manifest is None:
        _cleanup_orphan_patched_cache(game_root, pkg, prev_fhash, orig_fhash, st)
    return True


def _reapply_default_bundle(
    game_root: str,
    data_root: str,
    st: Dict[str, Any],
    bname: str,
    *,
    defer_manifest: Optional[List[Tuple[str, str, str, int]]] = None,
) -> Dict[str, Any]:
    """Replay ALL active DefaultPackage entries for `bname` cleanly onto pristine backup."""
    active = [
        e
        for e in (st.get("entries") or [])
        if e.get("pkg") == DEF_PKG and e.get("bundle_name") == bname
    ]
    if not active:
        _restore_bundle_exact(game_root, data_root, st, DEF_PKG, bname, defer_manifest=defer_manifest)
        return {"restored": True, "bundle_name": bname}

    _, _, _, _, dm = ym.load_package_manifest(game_root, DEF_PKG)
    _, dcdir = ym.package_dirs(game_root, DEF_PKG)
    cur_b = dm.bundle_by_name.get(bname)
    prev_fhash = cur_b.fhash if cur_b else ""

    # Preserve pristine backup first
    orig_bytes, _, orig_rec = _load_pristine_bundle_bytes(game_root, data_root, st, DEF_PKG, bname)

    # Coexistence for `game_spine_mainpanel`: start from current disk bundle if media_ui modified BG1..3
    base_bytes = orig_bytes
    if bname == MAINPANEL_SPINE_BUNDLE and _media_ui_uses_mainpanel_spine(data_root) and cur_b:
        _, cur_dp, _ = ym.bundle_cache_paths(dcdir, cur_b.fhash)
        if os.path.isfile(cur_dp):
            with open(cur_dp, "rb") as f:
                base_bytes = f.read()

    env = UnityPy.load(base_bytes)

    for e in active:
        kind = str(e.get("kind") or "")
        payload = e.get("op_payload") or {}
        if kind in ("cloth_swap", "fly_swap"):
            snap_json_fp = str(payload.get("snapshot_json_path") or "")
            snap_png_fp = str(payload.get("snapshot_png_path") or "")
            if not (os.path.isfile(snap_json_fp) and os.path.isfile(snap_png_fp)):
                raise AvatarDressupError(f"缺少换肤缓存快照文件（{e.get('id')}），请重新应用或还原")
            snap = ge.read_json(snap_json_fp, {})
            with open(snap_png_fp, "rb") as f:
                png_bytes = f.read()
            _patch_dragonbones_swap_in_env(
                env,
                str(e.get("target_id") or ""),
                str(payload.get("target_asset_path") or "").lower() or None,
                snap["db_json"],
                snap["ta_json"],
                png_bytes,
            )
        elif kind in ("cloth_tex", "fly_tex"):
            png_fp = str(payload.get("custom_png_path") or "")
            if not os.path.isfile(png_fp):
                raise AvatarDressupError(f"缺少自定义贴图缓存文件（{e.get('id')}）")
            with open(png_fp, "rb") as f:
                png_bytes = f.read()
            _patch_dragonbones_tex_in_env(
                env,
                str(payload.get("target_asset_path") or "").lower() or None,
                png_bytes,
            )
        elif kind == "nono_tex":
            png_fp = str(payload.get("custom_png_path") or "")
            tex_name = str(payload.get("tex_name") or "")
            if not os.path.isfile(png_fp):
                raise AvatarDressupError(f"缺少 NoNo 贴图缓存文件（{e.get('id')}）")
            with open(png_fp, "rb") as f:
                im = Image.open(io.BytesIO(f.read())).convert("RGBA")
            matched_obj = None
            all_tex = [o for o in env.objects if o.type.name == "Texture2D"]
            for o in all_tex:
                td = o.read()
                if str(td.m_Name or "").lower() == tex_name.lower():
                    matched_obj = td
                    break
            if matched_obj is None and len(all_tex) == 1:
                matched_obj = all_tex[0].read()
            if matched_obj is None:
                raise AvatarDressupError(f"在 {bname} 中未找到 Texture2D：{tex_name}")
            orig_w, orig_h = int(matched_obj.m_Width), int(matched_obj.m_Height)
            if orig_w > 0 and orig_h > 0 and im.size != (orig_w, orig_h):
                im = im.resize((orig_w, orig_h), Image.Resampling.LANCZOS)
            _safe_write_texture2d(matched_obj, im)

    new_bytes = bytes(env.file.save(packer="lz4"))
    nfh, nfc, nfs = _write_cache_bundle(dcdir, new_bytes)
    for e in active:
        e["orig_fhash"] = orig_rec["orig_fhash"]
        e["new_fhash"] = nfh

    if defer_manifest is not None:
        defer_manifest.append((bname, nfh, nfc, nfs))
    else:
        _patch_package_manifest_batch(game_root, DEF_PKG, [(bname, nfh, nfc, nfs)])
        _cleanup_orphan_patched_cache(game_root, DEF_PKG, prev_fhash, orig_rec["orig_fhash"], st)

    return {"restored": False, "bundle_name": bname, "fhash": nfh, "fcrc": nfc, "fsize": nfs}


# ---------------------------------------------------------------------------
# Public Write APIs: Cloth Part Swap / Suit Swap / Cloth Custom Texture
# ---------------------------------------------------------------------------
def _prepare_cloth_swap_entry(
    norm: str,
    data_root: str,
    st: Dict[str, Any],
    cat: Dict[str, Any],
    target_cid_str: str,
    source_cid_str: str,
    *,
    group_id: str = "",
    suit_meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Read pristine source DragonBones snapshot and build a state entry for target_cid_str."""
    tgt_hit = cat["swf_by_id"].get(target_cid_str)
    if not tgt_hit:
        raise AvatarDressupError(f"目标装扮 #{target_cid_str} 在清单中没有 DragonBones 模型（skeleton_Data）")
    src_hit = cat["swf_by_id"].get(source_cid_str)
    if not src_hit:
        raise AvatarDressupError(f"来源装扮 #{source_cid_str} 在清单中没有 DragonBones 模型（skeleton_Data）")

    tgt_bname, tgt_ap = tgt_hit
    src_bname, src_ap = src_hit

    # Read pristine source bytes (from backup if src_bname was previously modified, else cache/CDN)
    ob_src = (st.get("orig_bundles") or {}).get(f"{DEF_PKG}:{src_bname}")
    if ob_src and os.path.isfile(ob_src.get("backup_path") or ""):
        with open(ob_src["backup_path"], "rb") as f:
            src_bytes = f.read()
    else:
        src_dp = _ensure_cached_bundle(norm, DEF_PKG, src_bname, allow_fetch=True)
        with open(src_dp, "rb") as f:
            src_bytes = f.read()

    src_db, src_ta, src_png = _extract_dragonbones_snapshot(src_bytes, src_ap.lower())
    snap_json_bytes = json.dumps({"db_json": src_db, "ta_json": src_ta}, ensure_ascii=False).encode("utf-8")
    snap_json_fp = _store_ops_file(data_root, f"cloth_db_{source_cid_str}", snap_json_bytes, ".json")
    snap_png_fp = _store_ops_file(data_root, f"cloth_tex_{source_cid_str}", src_png, ".png")

    tgt_meta = _resolve_cloth_meta(cat, target_cid_str)
    src_meta = _resolve_cloth_meta(cat, source_cid_str)
    eid = f"cloth_part:{target_cid_str}"
    entry: Dict[str, Any] = {
        "id": eid,
        "kind": "cloth_swap",
        "group_id": group_id,
        "pkg": DEF_PKG,
        "bundle_name": tgt_bname,
        "target_id": target_cid_str,
        "source_id": source_cid_str,
        "part": tgt_meta["part"],
        "part_label": PART_LABELS.get(tgt_meta["part"], tgt_meta["part"]),
        "label": f"{tgt_meta['name']} (#{target_cid_str})",
        "source_desc": f"替换为 {src_meta['name']} (#{source_cid_str})",
        "op_payload": {
            "target_asset_path": tgt_ap,
            "source_asset_path": src_ap,
            "snapshot_json_path": snap_json_fp,
            "snapshot_png_path": snap_png_fp,
        },
        "updated_at": _now_str(),
    }
    if suit_meta:
        entry["suit_meta"] = suit_meta
    return entry


def swap_cloth_part(
    game_root: str,
    data_root: str,
    target_cloth_id: int,
    source_cloth_id: int,
    *,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Replace a single cloth part (`target_cloth_id`) with another (`source_cloth_id`)."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        tgt_s = str(target_cloth_id).strip()
        src_s = str(source_cloth_id).strip()
        if not tgt_s or not src_s:
            raise AvatarDressupError("目标与来源装扮 ID 不能为空")
        if tgt_s == src_s:
            raise AvatarDressupError("目标装扮与来源装扮相同，无需替换")

        cat = _build_catalog(norm)
        st = load_avatar_state(data_root)
        entry = _prepare_cloth_swap_entry(norm, data_root, st, cat, tgt_s, src_s)

        st["entries"] = [e for e in (st.get("entries") or []) if e.get("id") != entry["id"]]
        st["entries"].append(entry)

        res = _reapply_default_bundle(norm, data_root, st, entry["bundle_name"])
        _save_avatar_state(data_root, st)
        log(f"[赛尔装扮] 已将 {entry['label']} {entry['source_desc']}（包：{entry['bundle_name']}）")
        return {
            "entry": entry,
            "bundle_name": entry["bundle_name"],
            "fhash": res.get("fhash", ""),
        }


def replace_cloth_texture(
    game_root: str,
    data_root: str,
    target_cloth_id: int,
    image_path: str,
    *,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Replace a single cloth part's DragonBones Texture2D with a custom PNG image."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        tgt_s = str(target_cloth_id).strip()
        if not tgt_s:
            raise AvatarDressupError("目标装扮 ID 不能为空")
        cat = _build_catalog(norm)
        tgt_hit = cat["swf_by_id"].get(tgt_s)
        if not tgt_hit:
            raise AvatarDressupError(f"目标装扮 #{tgt_s} 在清单中没有 DragonBones 模型")
        tgt_bname, tgt_ap = tgt_hit

        _, png_bytes = _read_image_rgba_png(image_path)
        png_fp = _store_ops_file(data_root, f"cloth_custom_{tgt_s}", png_bytes, ".png")
        tgt_meta = _resolve_cloth_meta(cat, tgt_s)
        eid = f"cloth_part:{tgt_s}"

        st = load_avatar_state(data_root)
        entry = {
            "id": eid,
            "kind": "cloth_tex",
            "group_id": "",
            "pkg": DEF_PKG,
            "bundle_name": tgt_bname,
            "target_id": tgt_s,
            "source_id": "",
            "part": tgt_meta["part"],
            "part_label": PART_LABELS.get(tgt_meta["part"], tgt_meta["part"]),
            "label": f"{tgt_meta['name']} (#{tgt_s})",
            "source_desc": f"自定义贴图：{os.path.basename(image_path)}",
            "op_payload": {
                "target_asset_path": tgt_ap,
                "custom_png_path": png_fp,
            },
            "updated_at": _now_str(),
        }
        st["entries"] = [e for e in (st.get("entries") or []) if e.get("id") != eid]
        st["entries"].append(entry)

        res = _reapply_default_bundle(norm, data_root, st, tgt_bname)
        _save_avatar_state(data_root, st)
        log(f"[赛尔装扮] 已替换 {entry['label']} 贴图 <- {os.path.basename(image_path)}")
        return {
            "entry": entry,
            "bundle_name": tgt_bname,
            "fhash": res.get("fhash", ""),
        }


def swap_suit(
    game_root: str,
    data_root: str,
    target_suit_id: int,
    source_suit_id: int,
    *,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Align & swap all matching cloth parts between `target_suit_id` and `source_suit_id`."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        tsid = int(target_suit_id)
        ssid = int(source_suit_id)
        if tsid == ssid:
            raise AvatarDressupError("目标套装与来源套装相同，无需互换")

        cat = _build_catalog(norm)
        tgt_suit = cat["suits_by_id"].get(tsid)
        src_suit = cat["suits_by_id"].get(ssid)
        if not tgt_suit:
            raise AvatarDressupError(f"未在 suit.bytes 中找到目标套装 #{tsid}")
        if not src_suit:
            raise AvatarDressupError(f"未在 suit.bytes 中找到来源套装 #{ssid}")

        def _group_by_part(cloth_ids: List[int]) -> Dict[str, List[Dict[str, Any]]]:
            buckets: Dict[str, List[Dict[str, Any]]] = {}
            for cid in cloth_ids:
                cs = str(cid)
                meta = _resolve_cloth_meta(cat, cs)
                p = meta["part"] or "other"
                buckets.setdefault(p, []).append(
                    {
                        "cloth_id": cid,
                        "id_str": cs,
                        "name": meta["name"],
                        "part": p,
                        "part_label": PART_LABELS.get(p, p),
                        "has_swf": cs in cat["swf_by_id"],
                    }
                )
            return buckets

        tgt_by_part = _group_by_part(tgt_suit["cloth_ids"])
        src_by_part = _group_by_part(src_suit["cloth_ids"])

        all_parts = sorted(
            set(tgt_by_part.keys()) | set(src_by_part.keys()),
            key=lambda p: (PART_SORT_ORDER.get(p, 50), p),
        )

        matched_pairs: List[Dict[str, Any]] = []
        unmatched_target_parts: List[Dict[str, Any]] = []
        unmatched_source_parts: List[Dict[str, Any]] = []

        for p in all_parts:
            tlist = tgt_by_part.get(p) or []
            slist = src_by_part.get(p) or []
            n_pair = min(len(tlist), len(slist))
            for i in range(n_pair):
                ti, si = tlist[i], slist[i]
                matched_pairs.append(
                    {
                        "part": p,
                        "part_label": PART_LABELS.get(p, p),
                        "target_cloth_id": ti["cloth_id"],
                        "target_name": ti["name"],
                        "source_cloth_id": si["cloth_id"],
                        "source_name": si["name"],
                        "status": "pending",
                        "reason": "",
                    }
                )
            for ti in tlist[n_pair:]:
                unmatched_target_parts.append(
                    {
                        "part": p,
                        "part_label": PART_LABELS.get(p, p),
                        "cloth_id": ti["cloth_id"],
                        "name": ti["name"],
                        "note": "来源套装无此部位，保持目标原样",
                    }
                )
            for si in slist[n_pair:]:
                unmatched_source_parts.append(
                    {
                        "part": p,
                        "part_label": PART_LABELS.get(p, p),
                        "cloth_id": si["cloth_id"],
                        "name": si["name"],
                        "note": "目标套装原本无此部位，未写入",
                    }
                )

        if not matched_pairs:
            raise AvatarDressupError(
                f"「{tgt_suit['name']}」与「{src_suit['name']}」没有任何可对齐的共同部位"
            )

        st = load_avatar_state(data_root)
        group_id = f"suit:{tsid}"
        suit_meta = {
            "target_suit_id": tsid,
            "target_suit_name": tgt_suit["name"],
            "source_suit_id": ssid,
            "source_suit_name": src_suit["name"],
        }

        touched_bundles: set[str] = set()
        applied_entries: List[Dict[str, Any]] = []
        _, _, _, _, dm_before = ym.load_package_manifest(norm, DEF_PKG)
        prev_fhashes: Dict[str, str] = {}

        for pair in matched_pairs:
            tc_s = str(pair["target_cloth_id"])
            sc_s = str(pair["source_cloth_id"])
            if tc_s == sc_s:
                pair["status"] = "skipped"
                pair["reason"] = "目标与来源部件 ID 相同"
                continue
            if tc_s not in cat["swf_by_id"]:
                pair["status"] = "skipped"
                pair["reason"] = "目标部件无 DragonBones 模型"
                continue
            if sc_s not in cat["swf_by_id"]:
                pair["status"] = "skipped"
                pair["reason"] = "来源部件无 DragonBones 模型"
                continue
            try:
                entry = _prepare_cloth_swap_entry(
                    norm, data_root, st, cat, tc_s, sc_s, group_id=group_id, suit_meta=suit_meta
                )
            except Exception as exc:
                pair["status"] = "skipped"
                pair["reason"] = str(exc)
                continue
            st["entries"] = [e for e in (st.get("entries") or []) if e.get("id") != entry["id"]]
            st["entries"].append(entry)
            bname = entry["bundle_name"]
            if bname not in prev_fhashes and bname in dm_before.bundle_by_name:
                prev_fhashes[bname] = dm_before.bundle_by_name[bname].fhash
            touched_bundles.add(bname)
            applied_entries.append(entry)
            pair["status"] = "applied"
            pair["entry_id"] = entry["id"]

        if not applied_entries:
            reasons = "; ".join(p["reason"] for p in matched_pairs if p.get("reason"))
            raise AvatarDressupError(f"未能成功替换任何套装部件：{reasons or '无可用模型'}")

        deferred_updates: List[Tuple[str, str, str, int]] = []
        for bname in sorted(touched_bundles):
            _reapply_default_bundle(norm, data_root, st, bname, defer_manifest=deferred_updates)
        _patch_package_manifest_batch(norm, DEF_PKG, deferred_updates)
        for bname, prev_fh in prev_fhashes.items():
            ob = (st.get("orig_bundles") or {}).get(f"{DEF_PKG}:{bname}")
            if ob:
                _cleanup_orphan_patched_cache(norm, DEF_PKG, prev_fh, ob["orig_fhash"], st)

        _save_avatar_state(data_root, st)
        log(
            f"[套装整套互换] 「{tgt_suit['name']}」(#{tsid}) <- 「{src_suit['name']}」(#{ssid})："
            f"已替换 {len(applied_entries)}/{len(matched_pairs)} 个对齐部位"
        )
        return {
            "group_id": group_id,
            "target_suit_id": tsid,
            "target_suit_name": tgt_suit["name"],
            "source_suit_id": ssid,
            "source_suit_name": src_suit["name"],
            "applied_count": len(applied_entries),
            "matched_pairs": matched_pairs,
            "unmatched_target_parts": unmatched_target_parts,
            "unmatched_source_parts": unmatched_source_parts,
            "touched_bundles": sorted(touched_bundles),
        }


# ---------------------------------------------------------------------------
# Public Write APIs: Fly Mount Swap & Custom Texture
# ---------------------------------------------------------------------------
def swap_fly_mount(
    game_root: str,
    data_root: str,
    target_id: str,
    source_id: str,
    *,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Replace fly mount `target_id` with `source_id` (`art_ui_flypetani_<id>`)."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        tgt_s = str(target_id or "").strip()
        src_s = str(source_id or "").strip()
        if not tgt_s or not src_s:
            raise AvatarDressupError("目标与来源飞行坐骑 ID 不能为空")
        if tgt_s == src_s:
            raise AvatarDressupError("目标与来源飞行坐骑相同，无需互换")

        cat = _build_catalog(norm)
        tgt_hit = cat["fly_by_id"].get(tgt_s)
        src_hit = cat["fly_by_id"].get(src_s)
        if not tgt_hit:
            raise AvatarDressupError(f"未找到目标飞行坐骑：{tgt_s}")
        if not src_hit:
            raise AvatarDressupError(f"未找到来源飞行坐骑：{src_s}")

        tgt_bname, tgt_ap = tgt_hit
        src_bname, src_ap = src_hit
        st = load_avatar_state(data_root)

        # Read pristine source mount
        ob_src = (st.get("orig_bundles") or {}).get(f"{DEF_PKG}:{src_bname}")
        if ob_src and os.path.isfile(ob_src.get("backup_path") or ""):
            with open(ob_src["backup_path"], "rb") as f:
                src_bytes = f.read()
        else:
            src_dp = _ensure_cached_bundle(norm, DEF_PKG, src_bname, allow_fetch=True)
            with open(src_dp, "rb") as f:
                src_bytes = f.read()

        src_db, src_ta, src_png = _extract_dragonbones_snapshot(src_bytes, src_ap.lower())
        snap_json_bytes = json.dumps({"db_json": src_db, "ta_json": src_ta}, ensure_ascii=False).encode("utf-8")
        snap_json_fp = _store_ops_file(data_root, f"fly_db_{src_s}", snap_json_bytes, ".json")
        snap_png_fp = _store_ops_file(data_root, f"fly_tex_{src_s}", src_png, ".png")

        tgt_name = (cat["cloth_meta"].get(tgt_s) or {}).get("name") or f"飞行坐骑 #{tgt_s}"
        src_name = (cat["cloth_meta"].get(src_s) or {}).get("name") or f"飞行坐骑 #{src_s}"
        eid = f"fly_mount:{tgt_s}"
        entry = {
            "id": eid,
            "kind": "fly_swap",
            "group_id": "",
            "pkg": DEF_PKG,
            "bundle_name": tgt_bname,
            "target_id": tgt_s,
            "source_id": src_s,
            "label": f"飞行坐骑 · {tgt_name} (#{tgt_s})",
            "source_desc": f"替换为 {src_name} (#{src_s})",
            "op_payload": {
                "target_asset_path": tgt_ap,
                "source_asset_path": src_ap,
                "snapshot_json_path": snap_json_fp,
                "snapshot_png_path": snap_png_fp,
            },
            "updated_at": _now_str(),
        }

        st["entries"] = [e for e in (st.get("entries") or []) if e.get("id") != eid]
        st["entries"].append(entry)
        res = _reapply_default_bundle(norm, data_root, st, tgt_bname)
        _save_avatar_state(data_root, st)
        log(f"[飞行坐骑] 已将 {entry['label']} {entry['source_desc']}")
        return {"entry": entry, "bundle_name": tgt_bname, "fhash": res.get("fhash", "")}


def replace_fly_mount_texture(
    game_root: str,
    data_root: str,
    target_id: str,
    image_path: str,
    *,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Replace fly mount `target_id`'s DragonBones Texture2D with a custom PNG image."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        tgt_s = str(target_id or "").strip()
        if not tgt_s:
            raise AvatarDressupError("目标飞行坐骑 ID 不能为空")
        cat = _build_catalog(norm)
        tgt_hit = cat["fly_by_id"].get(tgt_s)
        if not tgt_hit:
            raise AvatarDressupError(f"未找到目标飞行坐骑：{tgt_s}")
        tgt_bname, tgt_ap = tgt_hit

        _, png_bytes = _read_image_rgba_png(image_path)
        png_fp = _store_ops_file(data_root, f"fly_custom_{tgt_s}", png_bytes, ".png")
        tgt_name = (cat["cloth_meta"].get(tgt_s) or {}).get("name") or f"飞行坐骑 #{tgt_s}"
        eid = f"fly_mount:{tgt_s}"

        st = load_avatar_state(data_root)
        entry = {
            "id": eid,
            "kind": "fly_tex",
            "group_id": "",
            "pkg": DEF_PKG,
            "bundle_name": tgt_bname,
            "target_id": tgt_s,
            "source_id": "",
            "label": f"飞行坐骑 · {tgt_name} (#{tgt_s})",
            "source_desc": f"自定义贴图：{os.path.basename(image_path)}",
            "op_payload": {
                "target_asset_path": tgt_ap,
                "custom_png_path": png_fp,
            },
            "updated_at": _now_str(),
        }
        st["entries"] = [e for e in (st.get("entries") or []) if e.get("id") != eid]
        st["entries"].append(entry)
        res = _reapply_default_bundle(norm, data_root, st, tgt_bname)
        _save_avatar_state(data_root, st)
        log(f"[飞行坐骑] 已替换 {entry['label']} 贴图 <- {os.path.basename(image_path)}")
        return {"entry": entry, "bundle_name": tgt_bname, "fhash": res.get("fhash", "")}


# ---------------------------------------------------------------------------
# Public Write API: Follow Pet Swap (`FollowPackage/ffollows_<pid>`)
# ---------------------------------------------------------------------------
def _retarget_follow_bundle_bytes(
    src_bytes: bytes, target_pid: str, target_bundle_name: str
) -> bytes:
    """Clone & retarget a FollowPackage FlashTools bundle (`ffollows_<pid>`) with CAB rename."""
    env = UnityPy.load(src_bytes)
    target_path_lower = f"assets/follows/{target_pid}/{target_pid}.follow.prefab".lower()
    ab_found = False

    for o in env.objects:
        if o.type.name != "AssetBundle":
            continue
        ab = o.read()
        ab_found = True
        ab.m_Name = target_bundle_name
        if hasattr(ab, "m_AssetBundleName"):
            ab.m_AssetBundleName = target_bundle_name

        new_container = []
        replaced = False
        for key, val in ab.m_Container:
            if not replaced and str(key).lower().endswith(".follow.prefab"):
                new_container.append((target_path_lower, val))
                replaced = True
            else:
                new_container.append((key, val))
        if not replaced and new_container:
            _, first_val = new_container[0]
            new_container[0] = (target_path_lower, first_val)
            replaced = True
        if not replaced:
            raise AvatarDressupError("来源跟随精灵包的 AssetBundle.m_Container 为空，无法重定位")
        ab.m_Container = new_container
        ab.save()

    if not ab_found:
        raise AvatarDressupError("来源跟随精灵包不是有效的 UnityFS AssetBundle")

    # Rename internal CAB-<32hex> so target & source follow pets never collide if co-loaded
    old_cab = next((k for k in env.file.files.keys() if k.startswith("CAB-") and len(k) == 36), None)
    if old_cab:
        new_cab = "CAB-" + hashlib.md5(
            f"seerskin_follow_cab:{target_bundle_name}:{old_cab}".encode("utf-8")
        ).hexdigest()
        if new_cab != old_cab:
            new_files = {}
            for k, v in list(env.file.files.items()):
                nk = k.replace(old_cab, new_cab)
                if hasattr(v, "name") and isinstance(v.name, str):
                    v.name = v.name.replace(old_cab, new_cab)
                if hasattr(v, "objects"):
                    for o in v.objects.values():
                        if o.type.name == "Texture2D":
                            td = o.read()
                            if getattr(td, "m_StreamData", None) and old_cab in (td.m_StreamData.path or ""):
                                td.m_StreamData.path = td.m_StreamData.path.replace(old_cab, new_cab)
                                td.save()
                        elif o.type.name == "AudioClip":
                            tr = o.read_typetree()
                            res_info = tr.get("m_Resource") or {}
                            sp = str(res_info.get("m_Source") or "")
                            if old_cab in sp:
                                res_info["m_Source"] = sp.replace(old_cab, new_cab)
                                tr["m_Resource"] = res_info
                                o.save_typetree(tr)
                new_files[nk] = v
            env.file.files = new_files

    return bytes(env.file.save(packer="lz4"))


def swap_follow_pet(
    game_root: str,
    data_root: str,
    target_pid: str,
    source_pid: str,
    *,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Replace map follow pet `target_pid` with `source_pid` inside `FollowPackage`."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        tgt_p = str(target_pid or "").strip()
        src_p = str(source_pid or "").strip()
        if not tgt_p or not src_p:
            raise AvatarDressupError("目标与来源跟随精灵编号不能为空")
        if tgt_p == src_p:
            raise AvatarDressupError("目标与来源跟随精灵相同，无需替换")

        try:
            _, _, _, _, fm = ym.load_package_manifest(norm, FOLLOW_PKG)
            _, fcdir = ym.package_dirs(norm, FOLLOW_PKG)
        except Exception as exc:
            raise AvatarDressupError(f"当前游戏目录未包含 FollowPackage：{exc}") from exc

        tgt_bname = f"ffollows_{tgt_p}"
        src_bname = f"ffollows_{src_p}"
        tgt_b = fm.bundle_by_name.get(tgt_bname)
        src_b = fm.bundle_by_name.get(src_bname)
        if not tgt_b:
            raise AvatarDressupError(f"FollowPackage 清单中未找到目标跟随精灵：{tgt_bname}")
        if not src_b:
            raise AvatarDressupError(f"FollowPackage 清单中未找到来源跟随精灵：{src_bname}")

        st = load_avatar_state(data_root)
        prev_fhash = tgt_b.fhash

        # Record & backup target's pristine manifest metadata (and __data if cached)
        _, tgt_dp, _ = ym.bundle_cache_paths(fcdir, tgt_b.fhash)
        orig_rec = _record_orig_bundle(
            st,
            data_root,
            FOLLOW_PKG,
            tgt_bname,
            tgt_b.fhash,
            tgt_b.fcrc,
            tgt_b.fsize,
            src_data_path=tgt_dp if os.path.isfile(tgt_dp) else None,
        )

        # Read pristine source follow bundle (prefer backup if source was previously modified)
        ob_src = (st.get("orig_bundles") or {}).get(f"{FOLLOW_PKG}:{src_bname}")
        if ob_src and os.path.isfile(ob_src.get("backup_path") or ""):
            with open(ob_src["backup_path"], "rb") as f:
                src_bytes = f.read()
        else:
            src_dp = _ensure_cached_bundle(norm, FOLLOW_PKG, src_bname, allow_fetch=True)
            with open(src_dp, "rb") as f:
                src_bytes = f.read()

        patched_bytes = _retarget_follow_bundle_bytes(src_bytes, tgt_p, tgt_bname)
        nfh, nfc, nfs = _write_cache_bundle(fcdir, patched_bytes)
        _patch_package_manifest_batch(norm, FOLLOW_PKG, [(tgt_bname, nfh, nfc, nfs)])

        eid = f"follow_pet:{tgt_p}"
        entry = {
            "id": eid,
            "kind": "follow_swap",
            "group_id": "",
            "pkg": FOLLOW_PKG,
            "bundle_name": tgt_bname,
            "target_id": tgt_p,
            "source_id": src_p,
            "label": f"跟随精灵 #{tgt_p}",
            "source_desc": f"替换为跟随精灵 #{src_p}",
            "orig_fhash": orig_rec["orig_fhash"],
            "new_fhash": nfh,
            "op_payload": {"source_bundle_name": src_bname},
            "updated_at": _now_str(),
        }
        st["entries"] = [e for e in (st.get("entries") or []) if e.get("id") != eid]
        st["entries"].append(entry)
        _cleanup_orphan_patched_cache(norm, FOLLOW_PKG, prev_fhash, orig_rec["orig_fhash"], st)
        _save_avatar_state(data_root, st)
        log(f"[大地图跟随精灵] 已将 {tgt_bname} 替换为 {src_bname} ({nfs:,} B)")
        return {"entry": entry, "bundle_name": tgt_bname, "fhash": nfh, "fsize": nfs}


# ---------------------------------------------------------------------------
# Public Write API: NoNo Texture Replacement
# ---------------------------------------------------------------------------
def replace_nono_texture(
    game_root: str,
    data_root: str,
    target_key: str,
    image_path: str,
    *,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Replace a NoNo Spine / scene / chip Texture2D with a custom PNG image."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        nt = _resolve_nono_target(norm, target_key)
        tk = nt["target_key"]
        bname = nt["bundle_name"]
        tex_name = nt["tex_name"]

        _, png_bytes = _read_image_rgba_png(image_path)
        png_fp = _store_ops_file(data_root, f"nono_custom_{tk}", png_bytes, ".png")
        eid = f"nono:{tk}"

        st = load_avatar_state(data_root)
        entry = {
            "id": eid,
            "kind": "nono_tex",
            "group_id": "",
            "pkg": DEF_PKG,
            "bundle_name": bname,
            "target_id": tk,
            "source_id": "",
            "label": nt["name"],
            "source_desc": f"自定义贴图：{os.path.basename(image_path)}",
            "op_payload": {
                "tex_name": tex_name,
                "custom_png_path": png_fp,
            },
            "updated_at": _now_str(),
        }
        st["entries"] = [e for e in (st.get("entries") or []) if e.get("id") != eid]
        st["entries"].append(entry)
        res = _reapply_default_bundle(norm, data_root, st, bname)
        _save_avatar_state(data_root, st)
        log(f"[NoNo 外观] 已替换「{nt['name']}」({bname}/{tex_name}) <- {os.path.basename(image_path)}")
        return {"entry": entry, "bundle_name": bname, "fhash": res.get("fhash", "")}


# ---------------------------------------------------------------------------
# Public Restore API (Single Entry / Suit Group / Full Byte-Exact Restore)
# ---------------------------------------------------------------------------
def restore_avatar_entry(
    game_root: str,
    data_root: str,
    entry_id: Optional[str] = None,
    *,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Restore a single entry, a suit group (`suit:<id>`), or ALL modifications (`entry_id=None`)."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        st = load_avatar_state(data_root)
        entries = list(st.get("entries") or [])

        restore_all = entry_id is None or str(entry_id).strip().lower() in ("", "all", "*")
        if restore_all:
            removed = entries
            st["entries"] = []
            # Collect every bundle ever touched (both from entries and orig_bundles)
            touched: set[Tuple[str, str]] = set()
            for e in removed:
                touched.add((str(e.get("pkg") or DEF_PKG), str(e.get("bundle_name") or "")))
            for ob in (st.get("orig_bundles") or {}).values():
                touched.add((str(ob.get("pkg") or DEF_PKG), str(ob.get("bundle_name") or "")))

            # Track previous hashes for orphan cleanup
            prev_by_pkg: Dict[str, Dict[str, Tuple[str, str]]] = {}
            by_pkg: Dict[str, List[str]] = {}
            for pkg, bname in touched:
                if bname:
                    by_pkg.setdefault(pkg, []).append(bname)

            restored_bundles: List[str] = []
            for pkg, bnames in by_pkg.items():
                try:
                    _, _, _, _, pm = ym.load_package_manifest(norm, pkg)
                except Exception:
                    continue
                deferred: List[Tuple[str, str, str, int]] = []
                for bname in sorted(set(bnames)):
                    ob = (st.get("orig_bundles") or {}).get(f"{pkg}:{bname}")
                    cur_b = pm.bundle_by_name.get(bname)
                    if ob and cur_b:
                        prev_by_pkg.setdefault(pkg, {})[bname] = (cur_b.fhash, ob["orig_fhash"])
                    if _restore_bundle_exact(norm, data_root, st, pkg, bname, defer_manifest=deferred):
                        restored_bundles.append(f"{pkg}:{bname}")
                _patch_package_manifest_batch(norm, pkg, deferred)
                for bname, (prev_fh, orig_fh) in (prev_by_pkg.get(pkg) or {}).items():
                    _cleanup_orphan_patched_cache(norm, pkg, prev_fh, orig_fh, st)

            st["orig_bundles"] = {}
            _save_avatar_state(data_root, st)
            log(f"[赛尔装扮] 已一键全部还原（共恢复 {len(removed)} 条修改，{len(restored_bundles)} 个资源包）")
            return {
                "restored_all": True,
                "removed_count": len(removed),
                "restored_bundles": restored_bundles,
                "remaining_count": 0,
            }

        eid = str(entry_id).strip()
        removed = [e for e in entries if e.get("id") == eid or (e.get("group_id") and e.get("group_id") == eid)]
        if not removed:
            raise AvatarDressupError(f"未找到指定的修改记录：{eid}")

        removed_ids = {e.get("id") for e in removed}
        st["entries"] = [e for e in entries if e.get("id") not in removed_ids]

        affected_by_pkg: Dict[str, set[str]] = {}
        for e in removed:
            pkg = str(e.get("pkg") or DEF_PKG)
            bname = str(e.get("bundle_name") or "")
            if bname:
                affected_by_pkg.setdefault(pkg, set()).add(bname)

        replayed_bundles: List[str] = []
        restored_bundles_single: List[str] = []

        for pkg, bnames in affected_by_pkg.items():
            _, _, _, _, pm = ym.load_package_manifest(norm, pkg)
            deferred: List[Tuple[str, str, str, int]] = []
            prev_hashes: Dict[str, Tuple[str, str]] = {}
            for bname in sorted(bnames):
                ob = (st.get("orig_bundles") or {}).get(f"{pkg}:{bname}")
                cur_b = pm.bundle_by_name.get(bname)
                if ob and cur_b:
                    prev_hashes[bname] = (cur_b.fhash, ob["orig_fhash"])

                if pkg == DEF_PKG:
                    r = _reapply_default_bundle(norm, data_root, st, bname, defer_manifest=deferred)
                    if r.get("restored"):
                        restored_bundles_single.append(f"{pkg}:{bname}")
                    else:
                        replayed_bundles.append(f"{pkg}:{bname}")
                else:
                    # FollowPackage: each follow pet is an independent bundle
                    _restore_bundle_exact(norm, data_root, st, pkg, bname, defer_manifest=deferred)
                    restored_bundles_single.append(f"{pkg}:{bname}")

            _patch_package_manifest_batch(norm, pkg, deferred)
            for bname, (prev_fh, orig_fh) in prev_hashes.items():
                _cleanup_orphan_patched_cache(norm, pkg, prev_fh, orig_fh, st)

        _save_avatar_state(data_root, st)
        log(
            f"[赛尔装扮] 已还原 {eid}（移除 {len(removed)} 条，恢复原包 {len(restored_bundles_single)} 个，"
            f"重放叠加包 {len(replayed_bundles)} 个）"
        )
        return {
            "restored_all": False,
            "entry_id": eid,
            "removed_count": len(removed),
            "restored_bundles": restored_bundles_single,
            "replayed_bundles": replayed_bundles,
            "remaining_count": len(st["entries"]),
        }


def export_preview_to_disk(
    game_root: str,
    data_root: str,
    kind: str,
    item_id: str,
    *,
    label: str = "",
) -> Dict[str, Any]:
    """Extract a dressup/mount/NoNo PNG texture and save it directly into `userdata/exports/avatar_dressup/`."""
    png_bytes = extract_preview_png(game_root, data_root, kind, item_id)
    if not png_bytes:
        raise AvatarDressupError(f"未找到可导出的贴图（{kind}/{item_id}），请先在游戏内查看使其缓存到本地")
    out_dir = os.path.join(os.path.abspath(data_root), "exports", "avatar_dressup")
    os.makedirs(out_dir, exist_ok=True)
    safe_lbl = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", str(label or "")).strip("_")[:32]
    safe_id = re.sub(r"[^0-9A-Za-z_\-]+", "_", str(item_id or "")).strip("_")[:40]
    fname = f"{kind}_{safe_id}" + (f"_{safe_lbl}" if safe_lbl else "") + ".png"
    out_path = os.path.join(out_dir, fname)
    ge.atomic_write_bytes(out_path, png_bytes)
    with Image.open(io.BytesIO(png_bytes)) as im:
        w, h = im.size
    return {
        "file": out_path,
        "filename": fname,
        "out_dir": out_dir,
        "width": w,
        "height": h,
        "size_bytes": len(png_bytes),
        "message": f"已导出原图集：{fname}（{w}×{h}）",
    }
