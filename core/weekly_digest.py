"""Weekly Update Preview Banner Scanner & Magazine Digest Poster Renderer (周更图鉴日报).

100% read-only against the game directory:
  - `list_weekly_preview_banners(...)`: Scans cached DefaultPackage banners,
    login/lobby covers, key preview backgrounds, and recently added story CGs /
    activity UIs from `update_radar` diffs.
  - `render_weekly_digest_poster_png(...)`: Renders a 1080px-wide magazine-style
    "Seer Weekly Digest" PNG poster combining latest pets, skins, mintmarks,
    namecards, curated cover art, and optional version diff highlights.
"""

from __future__ import annotations

import datetime
import io
import math
import os
import re
import time
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageOps, ImageStat

from . import config_diff_tables as cdt
from . import game_env as ge
from . import mintmark_studio as mms
from . import profile_and_art_studio as pas
from . import replay_posters as rp
from . import ui_atlas_patcher as uap
from . import update_radar as ur
from . import yoo_manifest as ym
from .skin_engine import SkinEngine

_IMG_EXTS = (".png", ".jpg", ".jpeg")
_EXCLUDE_BASE_TOKENS = (
    "btn",
    "button",
    "mask",
    "title",
    "itembg",
    "item_bg",
    "jianbian",
    "_di.",
    "img_name",
    "img_role",
    "saijitag",
    "anniubg",
    "imgepetbg",
    "head",
    "avatar",
    "frame",
    "loading_bar",
    "shadow",
    "keli",
    "particle",
    "overlay",
    "recover",
    "glow",
    "effect",
    "dot",
)

_FRIENDLY_BANNER_NAMES: Dict[str, str] = {
    "monthlypetin2026": "2026 年度月费精灵主题横幅",
    "monthlypetin2025_1": "月费精灵主题横幅",
    "danaotiangongbanner": "大闹天宫主题活动横幅",
    "godofpibanner": "主题活动精选横幅",
    "summerholidaysign": "假日签到活动横幅",
    "main_bg": "飞船大厅主题主封面",
    "luolinkapreviewbg": "新版本预告主题封面",
    "peakjihadordermain_bg": "巅峰圣战赛季主封面",
    "peakjihad_common_panel_bg": "巅峰圣战主题背景",
    "langlangshanartcoursemain_bg": "主题活动艺术主封面",
    "hm_main_bg": "重磅主题活动主封面",
}


def _extract_raw_default_asset_png(
    game_root: str,
    data_root: str,
    dm: ym.ParsedManifest,
    def_cdir: str,
    asset_path: str,
) -> Optional[bytes]:
    """Read raw full-resolution PNG/Texture bytes from a cached DefaultPackage bundle."""
    hit = dm.find_asset(asset_path)
    if not hit:
        return None
    _ap, b = hit
    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        return None
    stem = os.path.splitext(os.path.basename(asset_path))[0]
    try:
        return uap.extract_sprite_or_texture_png_cached(
            dp, b.fhash, stem, data_root=data_root, bundle_tag=f"digest_{b.name[:40]}"
        )
    except Exception:
        return None


def _friendly_asset_name(asset_path: str, category: str) -> str:
    stem = os.path.splitext(os.path.basename(asset_path))[0]
    low = stem.lower()
    if low in _FRIENDLY_BANNER_NAMES:
        return _FRIENDLY_BANNER_NAMES[low]
    m_story = re.match(r"^story(\d+)_(\d+)_(cg|bg)$", low)
    if m_story:
        kind_s = "剧情 CG" if m_story.group(3) == "cg" else "剧情场景"
        return f"主线剧情 #{m_story.group(1)} · {kind_s} {m_story.group(2)}"
    cleaned = re.sub(r"[_\-]+", " ", stem).strip()
    if category == "activity_banner":
        return f"活动横幅 · {cleaned}"
    if category == "login_cover":
        return f"登录/大厅封面 · {cleaned}"
    if category == "story_cg":
        return f"最新剧情 CG · {cleaned}"
    if category == "activity_ui":
        return f"最新活动主图 · {cleaned}"
    return cleaned


def _parse_hex_rgb(hex_color: str, fallback: Tuple[int, int, int] = (148, 163, 184)) -> Tuple[int, int, int]:
    s = str(hex_color or "").strip().lstrip("#")
    if len(s) == 6:
        try:
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
        except Exception:
            pass
    return fallback


# ---------------------------------------------------------------------------
# Public API 1: Weekly Preview Banner Scanner
# ---------------------------------------------------------------------------
def list_weekly_preview_banners(
    game_root: str,
    data_root: str,
    *,
    limit: int = 16,
) -> List[Dict[str, Any]]:
    """Read-only scan of cached DefaultPackage banners, covers, preview BGs & recent diff CGs."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return []

    lim = max(1, min(60, int(limit or 16)))
    try:
        _ver, _mp, _hp, _raw, dm = ym.load_package_manifest(norm, "DefaultPackage")
        _, def_cdir = ym.package_dirs(norm, "DefaultPackage")
    except Exception:
        return []

    # Collect prioritized candidates: (priority_rank, fsize_desc, asset_path, bundle_name, category)
    candidates: List[Tuple[int, int, str, str, str]] = []
    seen_low: set[str] = set()

    def _add_candidate(prio: int, ap: str, category: str) -> None:
        low = ap.lower()
        base_low = os.path.basename(low)
        if low in seen_low or not low.endswith(_IMG_EXTS):
            return
        if any(tok in base_low for tok in _EXCLUDE_BASE_TOKENS):
            return
        hit = dm.find_asset(ap)
        if not hit:
            return
        orig_ap, b = hit
        _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
        if not os.path.isfile(dp):
            return
        seen_low.add(low)
        candidates.append((prio, int(b.fsize), orig_ap, b.name, category))

    # 1. Recent update_radar diff: newly added story_cg / activity_ui wide images
    try:
        snaps = ur.list_radar_snapshots(norm, data_root).get("packages") or {}
        def_vers = snaps.get("DefaultPackage") or []
        for idx in range(min(3, max(0, len(def_vers) - 1))):
            v_old = def_vers[idx + 1]["version"]
            v_new = def_vers[idx]["version"]
            diff = ur.diff_radar_versions(norm, data_root, "DefaultPackage", v_old, v_new)
            found_any = 0
            for cat in diff.get("categories") or []:
                cid = cat.get("id")
                if cid not in ("story_cg", "activity_ui"):
                    continue
                for it in cat.get("items") or []:
                    if not it.get("can_preview"):
                        continue
                    ap = str(it.get("path") or "")
                    low = ap.lower()
                    if "/head/" in low or "/icon" in low:
                        continue
                    _add_candidate(10 + idx * 5, ap, cid)
                    found_any += 1
                    if found_any >= 14:
                        break
            if found_any >= 6:
                break
    except Exception:
        pass

    # 2. Manifest scan: mainIcon/banner, login/lobby cover, key preview/year/2026/2027 backgrounds
    for ap, bid in dm.assets:
        low = ap.lower()
        if not low.endswith(_IMG_EXTS):
            continue
        if "assets/art/ui/assets/mainicon/banner/" in low:
            _add_candidate(20, ap, "activity_banner")
        elif "assets/art/ui/background/" in low:
            b = dm.bundles[bid]
            if b.fsize < 250_000:
                continue
            base_low = os.path.basename(low)
            if base_low in ("main_bg.png", "main_bg.jpg") or re.search(r"(?:^|[_\-])(login|welcome|cover)(?:[_\-\.]|$)", base_low):
                _add_candidate(25, ap, "login_cover")
            elif any(k in base_low for k in ("preview", "2026", "2027", "year")):
                _add_candidate(28, ap, "preview_bg")
            elif any(k in base_low for k in ("peakjihadordermain_bg", "main_panel_bg", "mainpanel_bg", "hm_main_bg", "langlangshan")):
                _add_candidate(35, ap, "preview_bg")

    # Sort by priority ascending, then bundle size descending (larger textures = crisper covers)
    candidates.sort(key=lambda x: (x[0], -x[1], x[2]))

    # Validate actual decoded image dimensions, opacity (skip transparent FX layers), and visual richness
    results: List[Dict[str, Any]] = []
    # Cap probing work so we stay fast even on huge manifests
    for _prio, _fsz, ap, bname, cat in candidates[: max(lim * 3, 44)]:
        if len(results) >= lim:
            break
        raw_png = _extract_raw_default_asset_png(norm, data_root, dm, def_cdir, ap)
        if not raw_png:
            continue
        try:
            with Image.open(io.BytesIO(raw_png)) as im:
                w, h = im.size
                if w < 320 or h < 120:
                    continue
                aspect = w / float(h)
                if aspect < 1.2 or aspect > 3.8:
                    continue
                thumb = im.convert("RGBA").resize((96, 48), Image.Resampling.BILINEAR)
                ahist = thumb.getchannel("A").histogram()
                total_px = sum(ahist) or 1
                opaque_ratio = sum(ahist[200:]) / float(total_px)
                if opaque_ratio < 0.85:
                    continue
                rgb_std = sum(ImageStat.Stat(thumb.convert("RGB")).stddev) / 3.0
                if rgb_std < 16.0:
                    continue
        except Exception:
            continue
        results.append(
            {
                "asset_path": ap,
                "name": _friendly_asset_name(ap, cat),
                "bundle": bname,
                "category": cat,
                "width": int(w),
                "height": int(h),
                "preview_url": f"/api/radar/asset_preview?path={urllib.parse.quote(ap, safe='')}",
            }
        )

    return results


# ---------------------------------------------------------------------------
# Helpers for Magazine Digest Poster
# ---------------------------------------------------------------------------
def _fit_cover_image(im: Image.Image, target_w: int, target_h: int, radius: int = 20) -> Image.Image:
    fitted = ImageOps.fit(im.convert("RGBA"), (target_w, target_h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.45))
    mask = Image.new("L", (target_w, target_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, target_w - 1, target_h - 1), radius=radius, fill=255)
    out = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
    out.paste(fitted, (0, 0), mask)
    return out


def _select_hero_cover(
    norm_game_root: str,
    data_root: str,
    banners: List[Dict[str, Any]],
) -> Tuple[Optional[Image.Image], str, str]:
    """Pick the sharpest high-res widescreen banner/CG as the magazine cover image."""
    if not banners:
        return None, "", ""
    try:
        _, _, _, _, dm = ym.load_package_manifest(norm_game_root, "DefaultPackage")
        _, def_cdir = ym.package_dirs(norm_game_root, "DefaultPackage")
    except Exception:
        return None, "", ""

    # Score banners: strongly prefer >= 800px wide crisp CG/preview/cover over small 396px mini banners
    def _rank(b: Dict[str, Any]) -> Tuple[int, int, int]:
        w = int(b.get("width") or 0)
        h = int(b.get("height") or 0)
        cat = str(b.get("category") or "")
        hi_res = 1 if (w >= 700 and h >= 280) else 0
        cat_bonus = {"story_cg": 4, "preview_bg": 3, "login_cover": 3, "activity_ui": 2, "activity_banner": 1}.get(cat, 0)
        return (hi_res, cat_bonus, w * h)

    ordered = sorted(banners, key=_rank, reverse=True)
    cat_labels = {
        "story_cg": "最新剧情 CG",
        "activity_ui": "最新活动主图",
        "activity_banner": "精选活动横幅",
        "login_cover": "版本封面主图",
        "preview_bg": "版本预告背景",
    }
    for b in ordered[:6]:
        raw = _extract_raw_default_asset_png(norm_game_root, data_root, dm, def_cdir, str(b["asset_path"]))
        if not raw:
            continue
        try:
            im = Image.open(io.BytesIO(raw)).convert("RGBA")
            return im, str(b.get("name") or ""), cat_labels.get(str(b.get("category") or ""), "精选封面")
        except Exception:
            continue
    return None, "", ""


def _load_latest_quality_mintmarks(
    norm_game_root: str,
    data_root: str,
    fallback_items: List[Dict[str, Any]],
    limit: int = 8,
) -> List[Dict[str, Any]]:
    """Prefer newest high-ID real mintmarks (filtering out 5000x fragment placeholders)."""
    picked: List[Dict[str, Any]] = []
    try:
        top_res = mms.list_mintmarks(norm_game_root, data_root, offset=0, limit=24)
        for it in top_res.get("items") or []:
            mid = int(it.get("id") or 0)
            if mid >= 50000:
                continue
            if not str(it.get("name") or "").strip():
                continue
            picked.append(it)
            if len(picked) >= limit:
                break
    except Exception:
        pass
    if len(picked) < limit:
        seen = {int(x.get("id") or 0) for x in picked}
        for it in fallback_items:
            mid = int(it.get("id") or 0)
            if mid not in seen:
                picked.append(it)
                seen.add(mid)
            if len(picked) >= limit:
                break
    return picked[:limit]


def _collect_diff_summary(
    norm_game_root: str,
    data_root: str,
    *,
    include_diff_pkg: str = "",
    old_ver: str = "",
    new_ver: str = "",
) -> Optional[Dict[str, Any]]:
    """Collect optional manifest + config diff highlights when snapshots exist."""
    try:
        snaps = ur.list_radar_snapshots(norm_game_root, data_root).get("packages") or {}
    except Exception:
        snaps = {}

    pkg = str(include_diff_pkg or "").strip()
    ov = str(old_ver or "").strip()
    nv = str(new_ver or "").strip()

    manifest_diff: Optional[Dict[str, Any]] = None
    if pkg and ov and nv:
        try:
            manifest_diff = ur.diff_radar_versions(norm_game_root, data_root, pkg, ov, nv)
        except Exception:
            manifest_diff = None
    else:
        # Auto-pick the latest pair with actual changes (prefer DefaultPackage, then PetAnimPackage)
        for cand_pkg in ("DefaultPackage", "PetAnimPackage"):
            vers = snaps.get(cand_pkg) or []
            if len(vers) >= 2:
                try:
                    d = ur.diff_radar_versions(norm_game_root, data_root, cand_pkg, vers[1]["version"], vers[0]["version"])
                    sm = d.get("summary") or {}
                    if sm.get("added_bundles", 0) + sm.get("changed_bundles", 0) + sm.get("added_assets", 0) > 0:
                        manifest_diff = d
                        break
                except Exception:
                    continue

    cfg_summary: Optional[Dict[str, Any]] = None
    try:
        cfg_snaps = cdt.discover_config_snapshots(norm_game_root, data_root)
        if len(cfg_snaps) >= 2:
            c_old = ov if (pkg == "ConfigPackage" and ov) else cfg_snaps[1]["version"]
            c_new = nv if (pkg == "ConfigPackage" and nv) else cfg_snaps[0]["version"]
            if c_old != c_new:
                cd = cdt.diff_config_versions(norm_game_root, data_root, c_old, c_new)
                cfg_summary = cd.get("summary") or None
    except Exception:
        cfg_summary = None

    if not manifest_diff and not cfg_summary:
        return None
    return {"manifest": manifest_diff, "config": cfg_summary}


# ---------------------------------------------------------------------------
# Public API 2: Magazine Weekly Digest Poster Renderer
# ---------------------------------------------------------------------------
def render_weekly_digest_poster_png(
    game_root: str,
    data_root: str,
    *,
    title: str = "",
    include_diff_pkg: str = "",
    old_ver: str = "",
    new_ver: str = "",
) -> Dict[str, Any]:
    """Render a 1080px-wide magazine-grade weekly update digest poster PNG."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise FileNotFoundError("未检测到有效的赛尔号游戏目录")

    overview = ur.get_latest_additions_overview(norm, data_root)
    engine = SkinEngine(data_root)
    avatar_cache: Dict[str, Optional[Image.Image]] = {}

    def _pick_with_cached_heads(items: List[Dict[str, Any]], count: int) -> List[Dict[str, Any]]:
        with_head: List[Dict[str, Any]] = []
        without_head: List[Dict[str, Any]] = []
        for it in items:
            pid = str(it.get("pid") or "")
            raw = None
            try:
                raw = engine.get_head_png(norm, pid) if pid else None
            except Exception:
                raw = None
            if raw:
                try:
                    avatar_cache[pid] = Image.open(io.BytesIO(raw)).convert("RGBA")
                except Exception:
                    avatar_cache[pid] = None
                if avatar_cache[pid] is not None:
                    with_head.append(it)
                    continue
            else:
                avatar_cache[pid] = None
            without_head.append(it)
        return (with_head + without_head)[:count]

    latest_pets = _pick_with_cached_heads(list(overview.get("latest_pets") or [])[:20], 12)
    latest_skins = _pick_with_cached_heads(list(overview.get("latest_skins") or [])[:20], 12)
    latest_mms = _load_latest_quality_mintmarks(norm, data_root, list(overview.get("latest_mintmarks") or []), limit=8)
    latest_ncs = list(overview.get("latest_namecards") or [])[:6]

    banners = list_weekly_preview_banners(norm, data_root, limit=12)
    hero_im, hero_name, hero_cat = _select_hero_cover(norm, data_root, banners)
    diff_info = _collect_diff_summary(
        norm, data_root, include_diff_pkg=include_diff_pkg, old_ver=old_ver, new_ver=new_ver
    )

    # Current manifest version label
    ver_label = ""
    try:
        def_ver, _, _, _, _ = ym.load_package_manifest(norm, "DefaultPackage")
        ver_label = ur._format_ver_label(def_ver)
    except Exception:
        ver_label = time.strftime("%Y-%m-%d")

    today_str = datetime.datetime.now().strftime("%Y-%m-%d")
    main_title = rp._sanitize_text(title) or "赛尔号周更图鉴日报"

    # Layout geometry (1080px wide)
    W = 1080
    PAD = 40
    CW = W - PAD * 2  # 1000

    header_h = 212
    cover_h = 432 if hero_im is not None else 0
    diff_h = 114 if diff_info is not None else 0
    sec_hdr_h = 54

    # Grid 1 & 2: Pets & Skins (4 cols x up to 3 rows)
    GRID_COLS = 4
    GRID_GAP = 16
    TILE_W = (CW - GRID_GAP * (GRID_COLS - 1)) // GRID_COLS  # 238
    TILE_H = 148
    pet_rows = max(1, math.ceil(len(latest_pets) / GRID_COLS)) if latest_pets else 0
    skin_rows = max(1, math.ceil(len(latest_skins) / GRID_COLS)) if latest_skins else 0
    pets_grid_h = (pet_rows * TILE_H + max(0, pet_rows - 1) * GRID_GAP) if pet_rows else 0
    skins_grid_h = (skin_rows * TILE_H + max(0, skin_rows - 1) * GRID_GAP) if skin_rows else 0

    # Grid 3: Mintmarks (2 cols x up to 4 rows)
    MM_COLS = 2
    MM_GAP = 16
    MM_W = (CW - MM_GAP) // MM_COLS  # 492
    MM_H = 88
    mm_rows = max(1, math.ceil(len(latest_mms) / MM_COLS)) if latest_mms else 0
    mm_grid_h = (mm_rows * MM_H + max(0, mm_rows - 1) * 14) if mm_rows else 0

    # Grid 4: Namecards (3 cols x up to 2 rows)
    NC_COLS = 3
    NC_GAP = 16
    NC_W = (CW - NC_GAP * (NC_COLS - 1)) // NC_COLS  # 322
    NC_H = 224
    nc_rows = max(1, math.ceil(len(latest_ncs) / NC_COLS)) if latest_ncs else 0
    nc_grid_h = (nc_rows * NC_H + max(0, nc_rows - 1) * 16) if nc_rows else 0

    footer_h = 94

    total_h = (
        34
        + header_h
        + (24 + cover_h if cover_h else 0)
        + (22 + diff_h if diff_h else 0)
        + (28 + sec_hdr_h + pets_grid_h if pets_grid_h else 0)
        + (28 + sec_hdr_h + skins_grid_h if skins_grid_h else 0)
        + (28 + sec_hdr_h + mm_grid_h if mm_grid_h else 0)
        + (28 + sec_hdr_h + nc_grid_h if nc_grid_h else 0)
        + 26
        + footer_h
    )

    # Cosmic magazine backdrop
    canvas = rp._make_vertical_gradient(W, total_h, (13, 18, 46), (15, 20, 50), (9, 13, 32))
    rp._add_radial_glow(canvas, 180, 110, 360, (56, 189, 248), peak_alpha=72)
    rp._add_radial_glow(canvas, 900, 150, 360, (168, 85, 247), peak_alpha=68)
    rp._add_radial_glow(canvas, 540, total_h // 2, 420, (79, 70, 229), peak_alpha=36)
    rp._add_radial_glow(canvas, 540, total_h - 180, 360, (56, 189, 248), peak_alpha=40)
    rp._draw_starfield(canvas, seed_val=202612)

    draw = ImageDraw.Draw(canvas)

    y = 34

    # ------------------------------------------------------------------
    # 1. Magazine Nebula Header
    # ------------------------------------------------------------------
    rp._draw_horizontal_gradient_rect(
        canvas,
        (PAD, y, PAD + CW, y + header_h),
        radius=24,
        left_rgba=(22, 39, 88, 240),
        right_rgba=(63, 31, 108, 240),
        outline=(129, 160, 255, 155),
        width=2,
    )
    rp._draw_horizontal_gradient_rect(
        canvas,
        (PAD + 28, y + 2, PAD + CW - 28, y + 6),
        radius=2,
        left_rgba=(56, 189, 248, 240),
        right_rgba=(192, 132, 252, 240),
    )

    # Kicker pill
    f_kicker = rp._load_font(14, bold=True)
    kicker_txt = "SEER WEEKLY DIGEST  ·  周更透视镜"
    kw = rp._text_bbox(draw, kicker_txt, f_kicker)[0] + 28
    rp._rounded_rect_card(
        canvas,
        (PAD + 28, y + 22, PAD + 28 + kw, y + 48),
        radius=13,
        fill=(14, 165, 233, 46),
        outline=(125, 211, 252, 175),
        width=1,
    )
    rp._draw_text_centered(draw, PAD + 28 + kw / 2, y + 35, kicker_txt, f_kicker, (186, 230, 253, 255))

    # Right version & date pill
    f_ver = rp._load_font(14, bold=False)
    ver_pill = f"客户端版本 {ver_label}  ·  {today_str}"
    vw = rp._text_bbox(draw, ver_pill, f_ver)[0] + 26
    rp._rounded_rect_card(
        canvas,
        (PAD + CW - 28 - vw, y + 22, PAD + CW - 28, y + 48),
        radius=13,
        fill=(10, 15, 36, 185),
        outline=(148, 163, 210, 110),
        width=1,
    )
    rp._draw_text_centered(draw, PAD + CW - 28 - vw / 2, y + 35, ver_pill, f_ver, (203, 218, 248, 240))

    # Main Title
    f_h1 = rp._load_font(42, bold=True)
    disp_title = rp._truncate_text(draw, main_title, f_h1, CW - 56)
    rp._draw_text_vc(draw, PAD + 28, y + 96, disp_title, f_h1, (250, 252, 255, 255))

    # 4 Stat Pills
    stat_specs = [
        ("最新登场精灵", f"TOP {len(latest_pets)}", (56, 189, 248)),
        ("最新精灵皮肤", f"TOP {len(latest_skins)}", (192, 132, 252)),
        ("最新精选刻印", f"TOP {len(latest_mms)}", (251, 191, 36)),
        ("最新个性名片", f"TOP {len(latest_ncs)}", (244, 114, 182)),
    ]
    pill_w = (CW - 56 - 36) // 4
    py0 = y + 142
    f_pl = rp._load_font(13, bold=False)
    f_pv = rp._load_font(18, bold=True)
    for si, (lbl, val, rgb) in enumerate(stat_specs):
        px0 = PAD + 28 + si * (pill_w + 12)
        rp._rounded_rect_card(
            canvas,
            (px0, py0, px0 + pill_w, py0 + 48),
            radius=12,
            fill=(11, 17, 38, 200),
            outline=(rgb[0], rgb[1], rgb[2], 145),
            width=1,
        )
        rp._draw_horizontal_gradient_rect(
            canvas,
            (px0 + 10, py0 + 10, px0 + 14, py0 + 38),
            radius=2,
            left_rgba=(rgb[0], rgb[1], rgb[2], 255),
            right_rgba=(rgb[0], rgb[1], rgb[2], 160),
        )
        rp._draw_text_vc(draw, px0 + 24, py0 + 17, lbl, f_pl, (176, 194, 232, 230))
        rp._draw_text_vc(draw, px0 + 24, py0 + 35, val, f_pv, (245, 249, 255, 255))

    y += header_h

    # ------------------------------------------------------------------
    # 2. Featured Cover Banner
    # ------------------------------------------------------------------
    if hero_im is not None and cover_h > 0:
        y += 24
        fitted = _fit_cover_image(hero_im, CW, cover_h, radius=22)
        canvas.alpha_composite(fitted, (PAD, y))

        # Soft bottom dark scrim for legible caption
        scrim_h = 92
        scrim = Image.new("RGBA", (CW, scrim_h), (0, 0, 0, 0))
        spx = scrim.load()
        for sy in range(scrim_h):
            alpha = int(218 * ((sy / float(max(1, scrim_h - 1))) ** 1.35))
            for sx in range(CW):
                spx[sx, sy] = (9, 13, 30, alpha)
        smask = Image.new("L", (CW, cover_h), 0)
        ImageDraw.Draw(smask).rounded_rectangle((0, 0, CW - 1, cover_h - 1), radius=22, fill=255)
        scrim_full = Image.new("RGBA", (CW, cover_h), (0, 0, 0, 0))
        scrim_full.paste(scrim, (0, cover_h - scrim_h))
        scrim_full.putalpha(Image.composite(scrim_full.getchannel("A"), Image.new("L", (CW, cover_h), 0), smask))
        canvas.alpha_composite(scrim_full, (PAD, y))

        # Outer crisp border
        ol = Image.new("RGBA", (CW, cover_h), (0, 0, 0, 0))
        ImageDraw.Draw(ol).rounded_rectangle((1, 1, CW - 2, cover_h - 2), radius=22, outline=(147, 197, 253, 155), width=2)
        canvas.alpha_composite(ol, (PAD, y))

        # Cover category tag + title
        f_ctag = rp._load_font(14, bold=True)
        cw_tag = rp._text_bbox(draw, hero_cat, f_ctag)[0] + 24
        rp._draw_horizontal_gradient_rect(
            canvas,
            (PAD + 22, y + cover_h - 68, PAD + 22 + cw_tag, y + cover_h - 42),
            radius=13,
            left_rgba=(14, 165, 233, 230),
            right_rgba=(139, 92, 246, 230),
        )
        rp._draw_text_centered(draw, PAD + 22 + cw_tag / 2, y + cover_h - 55, hero_cat, f_ctag, (255, 255, 255, 255))

        f_cname = rp._load_font(22, bold=True)
        cn_txt = rp._truncate_text(draw, hero_name or "赛尔号最新活动封面", f_cname, CW - 44)
        rp._draw_text_vc(draw, PAD + 22, y + cover_h - 24, cn_txt, f_cname, (248, 251, 255, 255))
        y += cover_h

    # ------------------------------------------------------------------
    # 3. Optional Version Diff Pulse Strip
    # ------------------------------------------------------------------
    if diff_info is not None and diff_h > 0:
        y += 22
        rp._rounded_rect_card(
            canvas,
            (PAD, y, PAD + CW, y + diff_h),
            radius=18,
            fill=(18, 27, 58, 232),
            outline=(129, 140, 248, 125),
            width=1,
        )
        md = diff_info.get("manifest")
        cd = diff_info.get("config")
        if md:
            hdr_sub = f"{md.get('pkg', '')}  {md.get('old_label', '')}  ->  {md.get('new_label', '')}"
        else:
            hdr_sub = "ConfigPackage 最近版本配置表变化"
        rp._draw_text_vc(draw, PAD + 20, y + 24, "近期版本更新速递", rp._load_font(17, bold=True), (224, 238, 255, 255))
        rp._draw_text_vc(
            draw,
            PAD + CW - 20,
            y + 24,
            rp._truncate_text(draw, hdr_sub, rp._load_font(13), 580),
            rp._load_font(13),
            (156, 178, 222, 230),
            align_right=True,
        )

        metrics: List[Tuple[str, str, Tuple[int, int, int]]] = []
        if md:
            sm = md.get("summary") or {}
            metrics.append(("新增资源包", f"+{int(sm.get('added_bundles') or 0)}", (56, 189, 248)))
            metrics.append(("更新资源包", f"{int(sm.get('changed_bundles') or 0)} 个", (167, 139, 250)))
            metrics.append(("新增资源文件", f"+{int(sm.get('added_assets') or 0)}", (52, 211, 153)))
        if cd:
            if len(metrics) < 4:
                metrics.append(("新增技能 / 词条", f"+{int(cd.get('moves_added') or 0)} / +{int(cd.get('skill_effects_added') or 0)}", (251, 191, 36)))
            if len(metrics) < 4:
                metrics.append(("新增精灵 / 魂印", f"+{int(cd.get('monsters_added') or 0)} / +{int(cd.get('pet_effects_added') or 0)}", (244, 114, 182)))
        if len(metrics) < 4 and md:
            sm = md.get("summary") or {}
            if md.get("new_pets"):
                metrics.append(("新精灵模型", f"+{len(md.get('new_pets') or [])}", (251, 191, 36)))
            else:
                cats = md.get("categories") or []
                top_cat = cats[0] if cats else None
                if top_cat:
                    cid = str(top_cat.get("id") or "")
                    short_cat = {
                        "pet_model": "精灵模型",
                        "pet_art": "精灵立绘",
                        "battle_fx": "战斗特效",
                        "profile": "名片头像",
                        "story_cg": "剧情 CG",
                        "cloth_nono": "装扮涂鸦",
                        "audio": "BGM/语音",
                        "activity_ui": "活动界面",
                    }.get(cid, rp._sanitize_text(str(top_cat.get("label") or "新增分类"))[:6])
                    metrics.append(("主要新增分类", f"{short_cat} +{len(top_cat.get('items') or [])}", (251, 191, 36)))
                else:
                    metrics.append(("变更资源总计", f"{int(sm.get('added_bundles') or 0) + int(sm.get('changed_bundles') or 0)} 包", (251, 191, 36)))
        metrics = metrics[:4]

        if metrics:
            mw = (CW - 40 - 12 * (len(metrics) - 1)) // len(metrics)
            my0 = y + 48
            for mi, (mlbl, mval, mrgb) in enumerate(metrics):
                mx0 = PAD + 20 + mi * (mw + 12)
                rp._rounded_rect_card(
                    canvas,
                    (mx0, my0, mx0 + mw, my0 + 50),
                    radius=12,
                    fill=(12, 18, 40, 220),
                    outline=(mrgb[0], mrgb[1], mrgb[2], 120),
                    width=1,
                )
                rp._draw_text_vc(draw, mx0 + 14, my0 + 16, mlbl, rp._load_font(12), (165, 185, 225, 225))
                rp._draw_text_vc(draw, mx0 + 14, my0 + 36, mval, rp._load_font(18, bold=True), (mrgb[0], mrgb[1], mrgb[2], 255))
        y += diff_h

    # ------------------------------------------------------------------
    # 4. Latest Monsters Grid (4 x 3)
    # ------------------------------------------------------------------
    def _render_pet_grid(items: List[Dict[str, Any]], start_y: int, accent: Tuple[int, int, int]) -> int:
        f_pid = rp._load_font(12, bold=True)
        f_nm = rp._load_font(16, bold=True)
        for idx, it in enumerate(items):
            col = idx % GRID_COLS
            row = idx // GRID_COLS
            cx = PAD + col * (TILE_W + GRID_GAP)
            cy = start_y + row * (TILE_H + GRID_GAP)
            pid = str(it.get("pid") or "")
            name = str(it.get("name") or f"#{pid}")

            rp._rounded_rect_card(
                canvas,
                (cx, cy, cx + TILE_W, cy + TILE_H),
                radius=16,
                fill=(20, 29, 60, 232),
                outline=(accent[0], accent[1], accent[2], 105),
                width=1,
            )
            av = rp._load_pet_avatar(
                engine, norm, pid, name, 84, radius=14, border_rgb=accent, cache=avatar_cache
            )
            canvas.alpha_composite(av, (cx + (TILE_W - 84) // 2, cy + 12))

            # ID pill
            id_txt = f"#{pid}"
            iw = rp._text_bbox(draw, id_txt, f_pid)[0] + 16
            ix0 = cx + (TILE_W - iw) // 2
            rp._rounded_rect_card(
                canvas,
                (ix0, cy + 101, ix0 + iw, cy + 119),
                radius=9,
                fill=(accent[0], accent[1], accent[2], 42),
                outline=(accent[0], accent[1], accent[2], 140),
                width=1,
            )
            rp._draw_text_centered(draw, cx + TILE_W / 2, cy + 110, id_txt, f_pid, (214, 234, 255, 255))

            nm_s = rp._truncate_text(draw, name, f_nm, TILE_W - 18)
            rp._draw_text_centered(draw, cx + TILE_W / 2, cy + 134, nm_s, f_nm, (245, 249, 255, 255))
        rows = max(1, math.ceil(len(items) / GRID_COLS))
        return start_y + rows * TILE_H + max(0, rows - 1) * GRID_GAP

    if latest_pets:
        y += 28
        rp._draw_section_header(canvas, draw, PAD, y, CW, "最新登场精灵", f"NEW MONSTERS  ·  最新 {len(latest_pets)} 只图鉴编号", (56, 189, 248))
        y += sec_hdr_h
        y = _render_pet_grid(latest_pets, y, (56, 189, 248))

    # ------------------------------------------------------------------
    # 5. Latest Skins Grid (4 x 3)
    # ------------------------------------------------------------------
    if latest_skins:
        y += 28
        rp._draw_section_header(canvas, draw, PAD, y, CW, "最新精灵皮肤", f"NEW SKINS  ·  最新 {len(latest_skins)} 款皮肤图鉴", (192, 132, 252))
        y += sec_hdr_h
        y = _render_pet_grid(latest_skins, y, (192, 132, 252))

    # ------------------------------------------------------------------
    # 6. Latest Mintmarks Section (2 x 4)
    # ------------------------------------------------------------------
    if latest_mms:
        y += 28
        rp._draw_section_header(canvas, draw, PAD, y, CW, "最新精选刻印", f"LATEST MINTMARKS  ·  精选 {len(latest_mms)} 枚", (251, 191, 36))
        y += sec_hdr_h

        f_mm_name = rp._load_font(17, bold=True)
        f_mm_tag = rp._load_font(12, bold=True)
        f_mm_eff = rp._load_font(13, bold=False)

        for idx, mm in enumerate(latest_mms):
            col = idx % MM_COLS
            row = idx // MM_COLS
            cx = PAD + col * (MM_W + MM_GAP)
            cy = y + row * (MM_H + 14)

            rar_rgb = _parse_hex_rgb(str(mm.get("rarity_color") or ""), (251, 191, 36))
            rp._rounded_rect_card(
                canvas,
                (cx, cy, cx + MM_W, cy + MM_H),
                radius=15,
                fill=(20, 28, 56, 232),
                outline=(rar_rgb[0], rar_rgb[1], rar_rgb[2], 125),
                width=1,
            )

            # Mintmark icon (60x60)
            ic_sz = 60
            ic_x = cx + 14
            ic_y = cy + (MM_H - ic_sz) // 2
            rp._rounded_rect_card(
                canvas,
                (ic_x, ic_y, ic_x + ic_sz, ic_y + ic_sz),
                radius=12,
                fill=(12, 18, 38, 240),
                outline=(rar_rgb[0], rar_rgb[1], rar_rgb[2], 150),
                width=1,
            )
            mm_im: Optional[Image.Image] = None
            try:
                raw_ic = mms.extract_mintmark_icon_png(norm, int(mm["id"]), data_root=data_root)
                if raw_ic:
                    mm_im = Image.open(io.BytesIO(raw_ic)).convert("RGBA")
            except Exception:
                mm_im = None
            if mm_im is not None:
                mm_im.thumbnail((ic_sz - 6, ic_sz - 6), Image.Resampling.LANCZOS)
                canvas.alpha_composite(mm_im, (ic_x + (ic_sz - mm_im.width) // 2, ic_y + (ic_sz - mm_im.height) // 2))
            else:
                rp._draw_text_centered(draw, ic_x + ic_sz / 2, ic_y + ic_sz / 2, "印", rp._load_font(22, bold=True), (rar_rgb[0], rar_rgb[1], rar_rgb[2], 240))

            # Right info: Name + Rarity Pill + Effect
            rx = ic_x + ic_sz + 14
            rw = cx + MM_W - rx - 14

            rar_lbl = rp._sanitize_text(str(mm.get("rarity_label") or mm.get("type_label") or "刻印"))
            tag_w = rp._text_bbox(draw, rar_lbl, f_mm_tag)[0] + 18
            tx0 = cx + MM_W - 14 - tag_w
            rp._rounded_rect_card(
                canvas,
                (tx0, cy + 16, tx0 + tag_w, cy + 38),
                radius=10,
                fill=(rar_rgb[0], rar_rgb[1], rar_rgb[2], 42),
                outline=(rar_rgb[0], rar_rgb[1], rar_rgb[2], 175),
                width=1,
            )
            rp._draw_text_centered(draw, tx0 + tag_w / 2, cy + 27, rar_lbl, f_mm_tag, (248, 250, 255, 255))

            nm_s = rp._truncate_text(draw, f"{mm.get('name', '')}  #{mm.get('id', '')}", f_mm_name, rw - tag_w - 10)
            rp._draw_text_vc(draw, rx, cy + 27, nm_s, f_mm_name, (245, 249, 255, 255))

            eff_raw = str(mm.get("effect") or "").strip() or str(mm.get("type_label") or "专属/通用能力刻印")
            eff_s = rp._truncate_text(draw, eff_raw, f_mm_eff, rw)
            rp._draw_text_vc(draw, rx, cy + 60, eff_s, f_mm_eff, (172, 196, 238, 235))

        y += mm_grid_h

    # ------------------------------------------------------------------
    # 7. Latest Namecards Section (3 x 2)
    # ------------------------------------------------------------------
    if latest_ncs:
        y += 28
        rp._draw_section_header(canvas, draw, PAD, y, CW, "最新个性名片", f"LATEST NAMECARDS  ·  最新 {len(latest_ncs)} 款", (244, 114, 182))
        y += sec_hdr_h

        f_nc_nm = rp._load_font(16, bold=True)
        f_nc_desc = rp._load_font(12, bold=False)
        f_nc_id = rp._load_font(12, bold=True)

        img_h = 148
        for idx, nc in enumerate(latest_ncs):
            col = idx % NC_COLS
            row = idx // NC_COLS
            cx = PAD + col * (NC_W + NC_GAP)
            cy = y + row * (NC_H + 16)

            rp._rounded_rect_card(
                canvas,
                (cx, cy, cx + NC_W, cy + NC_H),
                radius=16,
                fill=(20, 27, 56, 234),
                outline=(244, 114, 182, 115),
                width=1,
            )

            # Namecard thumbnail (NC_W - 16 x img_h)
            tw, th = NC_W - 16, img_h
            nc_im: Optional[Image.Image] = None
            try:
                raw_nc = pas.get_namecard_preview_png(norm, data_root, str(nc["id"]), full=False)
                if raw_nc:
                    nc_im = Image.open(io.BytesIO(raw_nc)).convert("RGBA")
            except Exception:
                nc_im = None

            if nc_im is not None:
                fitted_nc = _fit_cover_image(nc_im, tw, th, radius=11)
                canvas.alpha_composite(fitted_nc, (cx + 8, cy + 8))
            else:
                rp._draw_horizontal_gradient_rect(
                    canvas,
                    (cx + 8, cy + 8, cx + 8 + tw, cy + 8 + th),
                    radius=11,
                    left_rgba=(42, 34, 86, 240),
                    right_rgba=(78, 36, 98, 240),
                )
                rp._draw_text_centered(draw, cx + NC_W / 2, cy + 8 + th / 2, str(nc.get("name") or "名片"), rp._load_font(18, bold=True), (240, 224, 255, 230))

            # ID badge on top-left of card image
            id_txt = f"#{nc.get('id', '')}"
            id_w = rp._text_bbox(draw, id_txt, f_nc_id)[0] + 16
            rp._rounded_rect_card(
                canvas,
                (cx + 16, cy + 16, cx + 16 + id_w, cy + 36),
                radius=10,
                fill=(10, 15, 36, 210),
                outline=(244, 114, 182, 180),
                width=1,
            )
            rp._draw_text_centered(draw, cx + 16 + id_w / 2, cy + 26, id_txt, f_nc_id, (251, 207, 232, 255))

            # Name + acquisition desc
            nm_s = rp._truncate_text(draw, str(nc.get("name") or f"名片 #{nc.get('id', '')}"), f_nc_nm, NC_W - 24)
            rp._draw_text_vc(draw, cx + 12, cy + img_h + 26, nm_s, f_nc_nm, (248, 250, 255, 255))

            desc_raw = str(nc.get("desc") or "").strip() or "限时活动/玩法获取"
            desc_s = rp._truncate_text(draw, desc_raw, f_nc_desc, NC_W - 24)
            rp._draw_text_vc(draw, cx + 12, cy + img_h + 50, desc_s, f_nc_desc, (164, 182, 222, 225))

        y += nc_grid_h

    # ------------------------------------------------------------------
    # 8. Branded Magazine Footer
    # ------------------------------------------------------------------
    y += 26
    rp._draw_horizontal_gradient_rect(
        canvas,
        (PAD + 90, y, PAD + CW - 90, y + 2),
        radius=1,
        left_rgba=(56, 189, 248, 30),
        right_rgba=(192, 132, 252, 165),
    )
    rp._draw_text_centered(
        draw,
        W / 2,
        y + 34,
        "SeerSkin Studio v2.0 周更透视镜  ·  Minakami佑栖 & 哈基米 (Gemini)",
        rp._load_font(18, bold=True),
        (216, 230, 255, 245),
    )
    rp._draw_text_centered(
        draw,
        W / 2,
        y + 62,
        f"本地只读解包自动排版  ·  生成日期 {today_str}",
        rp._load_font(13, bold=False),
        (138, 158, 200, 215),
    )

    out_dir = os.path.join(data_root, "exports", "radar_posters")
    os.makedirs(out_dir, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    fname = f"weekly_digest_{ts}.png"
    abs_path = os.path.abspath(os.path.join(out_dir, fname))
    canvas.convert("RGB").save(abs_path, format="PNG", optimize=True)
    sz = os.path.getsize(abs_path)

    return {
        "file": abs_path,
        "filename": fname,
        "out_dir": os.path.abspath(out_dir),
        "url": f"/api/exported_media/radar_posters/{fname}",
        "width": canvas.width,
        "height": canvas.height,
        "size_bytes": sz,
    }
