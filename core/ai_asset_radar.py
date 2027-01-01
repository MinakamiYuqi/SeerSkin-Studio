"""Universal Game Asset Radar, Visual Contact-Sheet Matcher & Arbitrary UI Sprite Patcher.

Allows AI Copilot / MCP tools to replicate the developer reverse-engineering funnel:
  1. Search `ConfigPackage/itemsOptimizeCatItems*` by Chinese name/ID (e.g. "蓝晶币" -> #1717451)
     and cross-reference `DefaultPackage` manifest paths immediately.
  2. Search all `DefaultPackage` asset paths & bundle names by keyword/module.
  3. Unpack any candidate bundle's Sprites / Texture2Ds, optionally rank them by visual similarity
     against a user-uploaded game screenshot (RGB histogram + dHash, pure Pillow), and render a
     crisp numbered Contact Sheet PNG (or single HD PNG on exact match).
  4. Surgically patch ANY `DefaultPackage` Sprite/Texture2D in-place with pristine official backup
     recorded in `media_ui_state.json` (so it appears in "已生效 & 还原" and supports 1-click restore).
"""

from __future__ import annotations

import datetime
import io
import math
import os
import re
import struct
import threading
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont
import UnityPy

from . import game_env as ge
from . import media_ui_studio as mus
from . import skill_fx_studio as sfx
from . import ui_atlas_patcher as uap
from . import yoo_manifest as ym

LogFn = Callable[[str], None]
DEF_PKG = "DefaultPackage"
CFG_PKG = "ConfigPackage"

_ITEMS_CACHE_LOCK = threading.Lock()
_ITEMS_CACHE: Dict[Tuple[str, str], List[Tuple[int, str]]] = {}

# Strict binary matcher for `itemsOptimizeCatItems*` records:
#   <uint32 item_id> + <14 bytes metadata> + <uint16 utf8_len> + <utf8_name>
_ITEM_NAME_VALID_RE = re.compile(r"^[\u4e00-\u9fffA-Za-z0-9·•\-\+\(\)（）\[\]【】《》\s：:!！?？%％\.、/&_~]+$")


class AssetRadarError(RuntimeError):
    """Raised on asset radar search/inspection/patch errors."""


def _load_items_index(game_root: str) -> List[Tuple[int, str]]:
    """Parse all `itemsOptimizeCatItems*` shards from `ConfigPackage` into cached [(id, name)]."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise AssetRadarError("尚未设置有效的赛尔号游戏目录")
    ver, _, _, _, cm = ym.load_package_manifest(norm, CFG_PKG)
    cache_key = (norm.lower(), ver)
    with _ITEMS_CACHE_LOCK:
        hit = _ITEMS_CACHE.get(cache_key)
        if hit is not None:
            return hit

    _, cfg_cdir = ym.package_dirs(norm, CFG_PKG)
    seen: Dict[int, str] = {}
    for b in cm.bundles:
        _, dp, _ = ym.bundle_cache_paths(cfg_cdir, b.fhash)
        if not os.path.isfile(dp):
            continue
        try:
            env = UnityPy.load(dp)
        except Exception:
            continue
        for obj in env.objects:
            if obj.type.name != "TextAsset":
                continue
            try:
                ta = obj.read()
                nm = str(getattr(ta, "m_Name", "") or "")
            except Exception:
                continue
            if not nm.startswith("itemsOptimizeCatItems"):
                continue
            raw_s = getattr(ta, "m_Script", b"")
            raw = raw_s.encode("utf-8", "surrogateescape") if isinstance(raw_s, str) else bytes(raw_s)
            _scan_item_shard_bytes(raw, seen)

    result = sorted(seen.items(), key=lambda kv: kv[0])
    with _ITEMS_CACHE_LOCK:
        if len(_ITEMS_CACHE) > 4:
            _ITEMS_CACHE.clear()
        _ITEMS_CACHE[cache_key] = result
    return result


def _scan_item_shard_bytes(raw: bytes, out_seen: Dict[int, str]) -> None:
    """Fast deterministic scanner for `(uint32 id, 14B, uint16 name_len, utf8 name)` entries."""
    n = len(raw)
    if n < 24:
        return
    # Scan for plausible UTF-8 length prefixes (2..90 bytes) preceded 16 bytes earlier by a valid item ID.
    # Valid Seer item IDs typically live in [100000, 9999999] (or small currency IDs [1, 99999]).
    pos = 18
    while pos < n - 3:
        slen = struct.unpack_from("<H", raw, pos - 2)[0]
        if 2 <= slen <= 96 and pos + slen <= n:
            # Check trailing null / small field boundary after name (records have zero-padded or int fields)
            cand_id = struct.unpack_from("<I", raw, pos - 18)[0]
            # In itemsOptimizeCatItems, bytes [pos-14 : pos-6] are mostly zeros (8B reserved/flags)
            mid_zero = raw[pos - 14 : pos - 6] == b"\x00\x00\x00\x00\x00\x00\x00\x00"
            if mid_zero and 1 <= cand_id <= 99999999:
                seg = raw[pos : pos + slen]
                # Reject control chars / null bytes inside name
                if b"\x00" not in seg and all(b >= 0x20 for b in seg):
                    try:
                        txt = seg.decode("utf-8").strip()
                    except UnicodeDecodeError:
                        txt = ""
                    if txt and len(txt) <= 40 and _ITEM_NAME_VALID_RE.match(txt):
                        # Must contain at least one CJK char or 2+ ASCII letters to avoid numeric noise
                        has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in txt)
                        if has_cjk or sum(ch.isalpha() for ch in txt) >= 2:
                            if cand_id not in out_seen:
                                out_seen[cand_id] = txt
                            pos += slen + 18
                            continue
        pos += 1


def search_game_assets(
    game_root: str,
    query: str,
    *,
    scope: str = "all",
    limit: int = 30,
) -> Dict[str, Any]:
    """Search official item table (Chinese names -> exact IDs) AND DefaultPackage manifest paths."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise AssetRadarError("尚未设置有效的赛尔号游戏目录")
    q = str(query or "").strip()
    if not q:
        raise AssetRadarError("请提供搜索关键词（如中文道具名“蓝晶币”，或界面关键词“peakjihad / battle / bag / icon”）")
    ql = q.lower()
    scope_l = str(scope or "all").strip().lower()
    lim = max(1, min(60, int(limit or 30)))

    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, def_cdir = ym.package_dirs(norm, DEF_PKG)

    # Build quick lookup from asset basename stem -> (asset_path, bundle_name, cached)
    icon_by_id: Dict[str, Tuple[str, str, bool]] = {}
    asset_matches: List[Dict[str, Any]] = []
    bundle_hits: Dict[str, int] = {}

    for asset_path, bid in dm.assets:
        if bid < 0 or bid >= len(dm.bundles):
            continue
        b = dm.bundles[bid]
        ap_s = str(asset_path or "")
        ap_low = ap_s.lower()
        bn_low = b.name.lower()

        # Index numeric icon filenames (e.g. Assets/Art/Ui/assets/item/doodle/icon/1717451.png)
        if "/item/" in ap_low or "/icon/" in ap_low:
            stem = os.path.splitext(os.path.basename(ap_s))[0]
            if stem.isdigit() and stem not in icon_by_id:
                _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
                icon_by_id[stem] = (ap_s, b.name, os.path.isfile(dp))

        if scope_l in ("all", "ui", "bundle"):
            if ql in ap_low or ql in bn_low:
                bundle_hits[b.name] = bundle_hits.get(b.name, 0) + 1
                if len(asset_matches) < lim:
                    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
                    asset_matches.append(
                        {
                            "asset_path": ap_s,
                            "sprite_hint": os.path.splitext(os.path.basename(ap_s))[0],
                            "bundle_name": b.name,
                            "cached": os.path.isfile(dp),
                        }
                    )

    item_matches: List[Dict[str, Any]] = []
    if scope_l in ("all", "items"):
        idx = _load_items_index(norm)
        # Prioritize exact match -> prefix -> substring
        exact_m: List[Tuple[int, str]] = []
        sub_m: List[Tuple[int, str]] = []
        for iid, nm in idx:
            iid_s = str(iid)
            nm_l = nm.lower()
            if ql == iid_s or ql == nm_l:
                exact_m.append((iid, nm))
            elif ql in nm_l or ql in iid_s:
                sub_m.append((iid, nm))
        for iid, nm in (exact_m + sub_m)[:lim]:
            iid_s = str(iid)
            ic = icon_by_id.get(iid_s)
            item_matches.append(
                {
                    "item_id": iid_s,
                    "name": nm,
                    "asset_path": ic[0] if ic else "",
                    "bundle_name": ic[1] if ic else "",
                    "sprite_name": iid_s if ic else "",
                    "cached": bool(ic[2]) if ic else False,
                }
            )

    top_bundles = [
        {"bundle_name": bn, "match_count": cnt}
        for bn, cnt in sorted(bundle_hits.items(), key=lambda kv: (-kv[1], kv[0]))[:15]
    ]
    return {
        "query": q,
        "scope": scope_l,
        "item_matches": item_matches,
        "asset_matches": asset_matches,
        "top_bundles": top_bundles,
        "summary": (
            f"道具表命中 {len(item_matches)} 项、资源清单命中 {len(asset_matches)} 条（涉及 {len(bundle_hits)} 个包）"
        ),
    }


def _compute_visual_sig(im_rgba: Image.Image) -> Tuple[int, List[float]]:
    """Compute lightweight 64-bit dHash + 12-bin RGB color signature (pure Pillow, <1ms)."""
    # Composite onto dark neutral bg so transparent edges match dark game UI screenshots cleanly
    bg = Image.new("RGBA", im_rgba.size, (26, 32, 48, 255))
    bg.alpha_composite(im_rgba)
    rgb = bg.convert("RGB")

    # 1. 9x8 grayscale dHash
    g = rgb.resize((9, 8), Image.Resampling.BILINEAR).convert("L")
    px = list(g.getdata())
    bits = 0
    for r in range(8):
        row_off = r * 9
        for c in range(8):
            if px[row_off + c] > px[row_off + c + 1]:
                bits |= 1 << (r * 8 + c)

    # 2. 12-bin normalized RGB histogram (4 bins per channel)
    small = rgb.resize((24, 24), Image.Resampling.BILINEAR)
    sp = list(small.getdata())
    bins = [0.0] * 12
    inv = 1.0 / max(1, len(sp))
    for r_v, g_v, b_v in sp:
        bins[min(3, r_v >> 6)] += inv
        bins[4 + min(3, g_v >> 6)] += inv
        bins[8 + min(3, b_v >> 6)] += inv
    return bits, bins


def _visual_similarity(sig_a: Tuple[int, List[float]], sig_b: Tuple[int, List[float]]) -> float:
    ha, ba = sig_a
    hb, bb = sig_b
    ham = (ha ^ hb).bit_count()
    hash_sim = 1.0 - (ham / 64.0)
    l1 = sum(abs(x - y) for x, y in zip(ba, bb)) / 6.0  # normalized 0..1
    color_sim = max(0.0, 1.0 - l1)
    return round(0.45 * hash_sim + 0.55 * color_sim, 4)


def inspect_bundle_sprites_contact_sheet(
    game_root: str,
    data_root: str,
    bundle_name: str,
    *,
    query: str = "",
    ref_image_path: str = "",
    min_dim: int = 0,
    max_dim: int = 0,
    limit: int = 24,
) -> Dict[str, Any]:
    """Inspect a DefaultPackage bundle's Sprites/Textures, optionally rank by visual similarity
    to `ref_image_path`, and render a numbered Contact Sheet PNG (or HD single PNG)."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise AssetRadarError("尚未设置有效的赛尔号游戏目录")
    bn = str(bundle_name or "").strip()
    if not bn:
        raise AssetRadarError("请提供资源包名称 (bundle_name)")

    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, def_cdir = ym.package_dirs(norm, DEF_PKG)
    b = dm.bundle_by_name.get(bn)
    if not b:
        raise AssetRadarError(f"未在 DefaultPackage 清单中找到资源包：{bn}")
    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        try:
            dp = sfx._ensure_cached_bundle_path(norm, DEF_PKG, bn)
        except Exception as e:
            raise AssetRadarError(f"资源包 {bn} 尚未缓存且自动拉取失败：{e}") from e

    info = uap.inspect_bundle_cached(dp, b.fhash) or {}
    raw_items: List[Dict[str, Any]] = []
    seen_names: set[str] = set()
    for kind_key, kind_lbl in (("sprites", "Sprite"), ("standalone_textures", "Texture2D"), ("textures", "Texture2D")):
        grp = info.get(kind_key)
        if isinstance(grp, dict):
            for k_nm, meta in grp.items():
                nm_s = str(k_nm or "").strip()
                if not nm_s or nm_s in seen_names:
                    continue
                seen_names.add(nm_s)
                m = meta if isinstance(meta, dict) else {}
                raw_items.append(
                    {
                        "name": nm_s,
                        "kind": kind_lbl,
                        "width": int(m.get("width") or m.get("w") or 0),
                        "height": int(m.get("height") or m.get("h") or 0),
                    }
                )
        elif isinstance(grp, list):
            for meta in grp:
                if isinstance(meta, dict):
                    nm_s = str(meta.get("name") or "").strip()
                    if not nm_s or nm_s in seen_names:
                        continue
                    seen_names.add(nm_s)
                    raw_items.append(
                        {
                            "name": nm_s,
                            "kind": str(meta.get("kind") or kind_lbl),
                            "width": int(meta.get("width") or meta.get("w") or 0),
                            "height": int(meta.get("height") or meta.get("h") or 0),
                        }
                    )
    ql = str(query or "").strip().lower()
    lim = max(1, min(36, int(limit or 24)))

    filtered: List[Dict[str, Any]] = []
    for it in raw_items:
        nm = str(it.get("name") or "")
        w = int(it.get("width") or 0)
        h = int(it.get("height") or 0)
        if ql and ql not in nm.lower():
            continue
        if min_dim > 0 and max(w, h) < min_dim:
            continue
        if max_dim > 0 and min(w, h) > max_dim:
            continue
        filtered.append(it)

    if not filtered:
        return {
            "bundle_name": bn,
            "total_in_bundle": len(raw_items),
            "matched_count": 0,
            "items": [],
            "message": f"包 {bn} 共含 {len(raw_items)} 个贴图，但按当前过滤条件未命中任何项。",
        }

    # Optional visual similarity ranking against a user screenshot!
    ref_sig: Optional[Tuple[int, List[float]]] = None
    if ref_image_path and os.path.isfile(ref_image_path):
        try:
            with Image.open(ref_image_path) as rim:
                ref_sig = _compute_visual_sig(rim.convert("RGBA"))
        except Exception:
            ref_sig = None

    # Cap visual scan at 520 candidates (covers standard 500-icon item sheets cleanly)
    scan_pool = filtered[:520] if ref_sig is not None else filtered[:lim]
    extracted: List[Tuple[float, Dict[str, Any], Optional[Image.Image]]] = []
    for it in scan_pool:
        nm = str(it.get("name") or "")
        png_b = uap.extract_sprite_or_texture_png_cached(dp, b.fhash, nm, data_root=data_root, bundle_tag=bn)
        im_obj: Optional[Image.Image] = None
        score = 0.0
        if png_b:
            try:
                with Image.open(io.BytesIO(png_b)) as im0:
                    im_obj = im0.convert("RGBA").copy()
                if ref_sig is not None:
                    score = _visual_similarity(ref_sig, _compute_visual_sig(im_obj))
            except Exception:
                im_obj = None
        extracted.append((score, it, im_obj))

    if ref_sig is not None:
        extracted.sort(key=lambda tup: (-tup[0], str(tup[1].get("name") or "")))
    top_rows = extracted[:lim]

    out_dir = os.path.join(data_root, "exports", "ai_previews")
    os.makedirs(out_dir, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_bn = re.sub(r"[^a-zA-Z0-9_-]+", "_", bn)[:40]

    # If exact single item matched, emit clean standalone HD PNG!
    if len(top_rows) == 1 and top_rows[0][2] is not None:
        score, it, im_single = top_rows[0]
        fn = f"asset_{safe_bn}_{ts}_{uuid.uuid4().hex[:4]}.png"
        abs_path = os.path.abspath(os.path.join(out_dir, fn))
        buf = io.BytesIO()
        im_single.save(buf, format="PNG", compress_level=2)
        ge.atomic_write_bytes(abs_path, buf.getvalue())
        nm = str(it.get("name") or "")
        w, h = im_single.size
        return {
            "bundle_name": bn,
            "total_in_bundle": len(raw_items),
            "matched_count": len(filtered),
            "ranked_by_screenshot": bool(ref_sig is not None),
            "items": [
                {
                    "index": 1,
                    "name": nm,
                    "kind": it.get("kind", "Sprite"),
                    "width": w,
                    "height": h,
                    "similarity": score if ref_sig is not None else None,
                }
            ],
            "preview_path": abs_path,
            "_preview_images": [
                {
                    "url": f"/api/ai_media/previews/{fn}",
                    "label": f"{nm} ({w}×{h}) · {bn}",
                    "path": abs_path,
                }
            ],
            "message": f"已精准提取 {bn} 中的「{nm}」（{w}×{h}）。",
        }

    # Otherwise render a numbered visual contact sheet
    cols = min(6, max(2, len(top_rows)))
    rows = max(1, math.ceil(len(top_rows) / cols))
    cell_w, cell_h = 152, 168
    sheet = Image.new("RGBA", (cols * cell_w, rows * cell_h), (20, 26, 40, 255))
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype(r"C:\Windows\Fonts\msyhbd.ttc", 12)
        font_sm = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 11)
    except Exception:
        font = ImageFont.load_default()
        font_sm = font

    items_out: List[Dict[str, Any]] = []
    for idx, (score, it, im_obj) in enumerate(top_rows, 1):
        nm = str(it.get("name") or "")
        w = int(it.get("width") or (im_obj.width if im_obj else 0))
        h = int(it.get("height") or (im_obj.height if im_obj else 0))
        r, c = divmod(idx - 1, cols)
        x0, y0 = c * cell_w, r * cell_h
        draw.rectangle(
            [x0 + 3, y0 + 3, x0 + cell_w - 4, y0 + cell_h - 4],
            fill=(31, 40, 59, 255),
            outline=(70, 92, 128, 255),
        )
        # Checkerboard subtle backdrop inside thumbnail zone
        tx0, ty0, tw, th = x0 + 10, y0 + 24, cell_w - 20, 100
        draw.rectangle([tx0, ty0, tx0 + tw, ty0 + th], fill=(42, 52, 74, 255))
        if im_obj is not None:
            thumb = im_obj.copy()
            thumb.thumbnail((tw - 6, th - 6), Image.Resampling.LANCZOS)
            ox = tx0 + (tw - thumb.width) // 2
            oy = ty0 + (th - thumb.height) // 2
            sheet.alpha_composite(thumb, (ox, oy))
        badge = f"#{idx}" + (f" {int(round(score * 100))}%" if ref_sig is not None else "")
        draw.text((x0 + 8, y0 + 6), badge, fill=(96, 165, 250, 255), font=font)
        draw.text((x0 + 8, y0 + 130), nm[:18], fill=(238, 243, 255, 255), font=font)
        draw.text((x0 + 8, y0 + 148), f"{w}×{h}", fill=(148, 163, 196, 255), font=font_sm)
        items_out.append(
            {
                "index": idx,
                "name": nm,
                "kind": it.get("kind", "Sprite"),
                "width": w,
                "height": h,
                "similarity": score if ref_sig is not None else None,
            }
        )

    fn = f"sheet_{safe_bn}_{ts}_{uuid.uuid4().hex[:4]}.png"
    abs_path = os.path.abspath(os.path.join(out_dir, fn))
    buf = io.BytesIO()
    sheet.convert("RGB").save(buf, format="PNG", compress_level=2)
    ge.atomic_write_bytes(abs_path, buf.getvalue())

    return {
        "bundle_name": bn,
        "total_in_bundle": len(raw_items),
        "matched_count": len(filtered),
        "shown_count": len(items_out),
        "ranked_by_screenshot": bool(ref_sig is not None),
        "items": items_out,
        "preview_path": abs_path,
        "_preview_images": [
            {
                "url": f"/api/ai_media/previews/{fn}",
                "label": f"{bn} 贴图联系表 (共 {len(items_out)} 项" + (" · 按截图相似度排序)" if ref_sig else ")"),
                "path": abs_path,
            }
        ],
        "message": f"已为资源包 {bn} 生成 {len(items_out)} 项编号联系表（总计 {len(raw_items)} 项）。",
    }


def replace_any_ui_sprite(
    game_root: str,
    data_root: str,
    bundle_name: str,
    item_name: str,
    image_path: str,
    *,
    fit_mode: str = "contain",
    label: str = "",
    log: LogFn = print,
) -> Dict[str, Any]:
    """Surgically replace ANY Sprite/Texture2D inside a `DefaultPackage` bundle with full
    official backup & `media_ui_state.json` tracking (1-click restorable!)."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise AssetRadarError("尚未设置有效的赛尔号游戏目录")
    if ge.detect_running_game_process():
        raise AssetRadarError("检测到赛尔号正在运行，请先关闭游戏再执行写入操作")

    bn = str(bundle_name or "").strip()
    nm = str(item_name or "").strip()
    if not bn or not nm:
        raise AssetRadarError("必须提供完整的资源包名 (bundle_name) 和贴图名 (item_name)")
    if not image_path or not os.path.isfile(image_path):
        raise AssetRadarError(f"待替换图片不存在：{image_path}")

    with Image.open(image_path) as im0:
        buf = io.BytesIO()
        im0.convert("RGBA").save(buf, format="PNG")
        png_bytes = buf.getvalue()

    with mus._LOCK:
        ver, mp, hp, raw_m, pm = ym.load_package_manifest(norm, DEF_PKG)
        _, pc = ym.package_dirs(norm, DEF_PKG)
        b = pm.bundle_by_name.get(bn)
        if not b:
            raise AssetRadarError(f"未在 DefaultPackage 清单中找到资源包：{bn}")
        _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
        if not os.path.isfile(dp):
            dp = sfx._ensure_cached_bundle_path(norm, DEF_PKG, bn)

        st = mus.load_media_ui_state(data_root)
        sfx_bva = (sfx.load_skill_fx_state(data_root).get("battle_video_audio") or {}) if bn == "game_ui_battle" else {}
        if sfx_bva.get("orig_fhash") and os.path.isfile(
            ge.original_bundle_backup_path(data_root, DEF_PKG, sfx_bva["orig_fhash"])
        ):
            orig_rec = mus._record_orig_bundle(
                st, DEF_PKG, bn, sfx_bva["orig_fhash"], sfx_bva["orig_fcrc"], int(sfx_bva["orig_fsize"])
            )
        else:
            ge.preserve_original_bundle(data_root, DEF_PKG, b.fhash, dp)
            orig_rec = mus._record_orig_bundle(st, DEF_PKG, bn, b.fhash, b.fcrc, b.fsize)

        with open(dp, "rb") as f:
            cur_bytes = f.read()

        fm = fit_mode if fit_mode in ("contain", "cover", "stretch") else "contain"
        new_bytes, patched = uap.patch_sprites_and_textures_in_bundle(cur_bytes, {nm: png_bytes}, fit_mode=fm)
        if not patched:
            raise AssetRadarError(f"在资源包 {bn} 中未找到名为「{nm}」的 Sprite 或 Texture2D")

        nfh, nfc, nfs = mus._write_cache_bundle(pc, new_bytes)
        new_m_raw = ym.patch_manifest_bytes(raw_m, [(b, nfh, nfc, nfs)])
        ge.atomic_write_bytes(mp, new_m_raw)
        ge.atomic_write_bytes(hp, ym.compute_md5(new_m_raw).encode("ascii"))

        if bn == "game_ui_battle" and sfx_bva.get("new_fhash"):
            sfx_st = sfx.load_skill_fx_state(data_root)
            if sfx_st.get("battle_video_audio"):
                sfx_st["battle_video_audio"]["new_fhash"] = nfh
                sfx.save_skill_fx_state(data_root, sfx_st)

        for _se in st["entries"]:
            if _se.get("pkg") == DEF_PKG and _se.get("bundle_name") == bn:
                _se["new_fhash"] = nfh

        safe_bn = re.sub(r"[^a-zA-Z0-9_]+", "_", bn)[:36]
        src_desc = label.strip() or f"AI万能换图:{os.path.basename(image_path)}"
        for p_nm in patched:
            eid = f"ui_any_{safe_bn}_{p_nm}"
            cached_ui = mus._cache_media_source(data_root, eid, png_bytes, ".png")
            st["entries"] = [e for e in st["entries"] if e.get("id") != eid]
            st["entries"].append(
                {
                    "id": eid,
                    "kind": "ui_any_sprite",
                    "pack_id": "ai_universal",
                    "item": p_nm,
                    "item_name": p_nm,
                    "pkg": DEF_PKG,
                    "bundle_name": bn,
                    "label": f"万能贴图 · {p_nm} ({bn})",
                    "source_desc": src_desc,
                    "cache_path": cached_ui,
                    "fit_mode": fm,
                    "orig_fhash": orig_rec["orig_fhash"],
                    "orig_fcrc": orig_rec["orig_fcrc"],
                    "orig_fsize": orig_rec["orig_fsize"],
                    "new_fhash": nfh,
                    "time": mus._now_str(),
                }
            )
        mus.save_media_ui_state(data_root, st)
        log(f"[万能贴图替换] 已替换 {DEF_PKG}/{bn} :: {patched}（已保留官服原包备份并计入已生效还原列表）")

    return {
        "ok": True,
        "bundle_name": bn,
        "patched_items": patched,
        "fit_mode": fm,
        "new_fhash": nfh,
        "message": f"已将贴图「{', '.join(patched)}」（位于 {bn}）替换为新图片，并已自动记入「已生效 & 还原」列表随时可还原！",
    }
