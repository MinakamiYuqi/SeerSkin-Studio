"""Weekly Update Radar (周更透视镜) for SeerSkin Studio.

100% read-only against the game directory:
  1. Automatically captures lightweight JSON snapshots of official YooAsset manifests
     into `userdata/manifest_radar/<pkg>_<ver>.json.gz` (only when a new version is seen),
     AND auto-discovers existing binary manifest backups in `userdata/backup/manifest_snapshots/`.
  2. Computes instant categorized diffs between any two versions (added/changed pets,
     activity UIs, story CGs, battle signBuffs/effectIcons, avatar frames/heads,
     titles, doodles, BGMs, portraits, etc.) + generates one-click Markdown reports.
  3. On-demand preview extraction for any newly added image asset right inside the radar.
  4. Provides "Current Latest Additions" (newest pets / mintmarks / namecards / signBuffs)
     so first-time users immediately see value even before their next weekly update!
"""

from __future__ import annotations

import gzip
import io
import json
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image

from . import config_tables as ct
from . import game_env as ge
from . import mintmark_studio as mms
from . import profile_and_art_studio as pas
from . import ui_atlas_patcher as uap
from . import yoo_manifest as ym

RADAR_PKGS = ("PetAnimPackage", "DefaultPackage", "ConfigPackage")

ASSET_CATEGORY_RULES: List[Tuple[str, str, Tuple[str, ...]]] = [
    ("pet_model", "🧬 精灵战斗模型", ("assets/pets/", "skilltimeline/spines/", "skilltimeline/videos/")),
    ("pet_art", "🖼️ 精灵头像与立绘", ("/pet/head/", "/pet/half/", "/pet/body/", "pve/entry/monster")),
    ("battle_fx", "⚔️ 战斗印记/头像框/特效", ("/battleeffect/", "/effecticon/", "game/ui/battle")),
    ("profile", "🃏 名片/头像/头像框/称号", ("/namecard/", "/avatar/", "/achieve/")),
    ("story_cg", "🎬 剧情 CG 与立绘", ("/mainstoryline/", "/npc/", "game/videos/")),
    ("cloth_nono", "👕 装扮/涂鸦/NoNo/苏摩", ("/cloth/", "/doodle/", "/nono/", "/tuanzi/", "/dango", "/somua")),
    ("audio", "🎵 BGM 与语音音效", ("game/audios/", "/audio/", ".mp3", ".wav", ".ogg")),
    ("activity_ui", "🎪 活动界面与背景", ("game/ui/", "game/bg/", "/background/", "/maps/")),
]


def _radar_dir(data_root: str) -> str:
    d = os.path.join(data_root, "manifest_radar")
    os.makedirs(d, exist_ok=True)
    return d


def _format_ver_label(ver: str) -> str:
    s = str(ver or "").strip()
    if len(s) >= 14 and s[:14].isdigit():
        return f"{s[0:4]}-{s[4:6]}-{s[6:8]} {s[8:10]}:{s[10:12]}"
    return s


def _manifest_to_compact_dict(pkg: str, ver: str, parsed: ym.ParsedManifest) -> Dict[str, Any]:
    return {
        "pkg": pkg,
        "version": ver,
        "captured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "bundles": {b.name: [b.fhash, int(b.fsize)] for b in parsed.bundles},
        "assets": [ap for ap, _bid in parsed.assets if not ap.lower().endswith(".meta")],
    }


def _load_compact_snapshot(path: str, pkg: str, ver: str) -> Dict[str, Any]:
    if path.endswith(".json.gz"):
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return json.load(f)
    if path.endswith(".bytes"):
        with open(path, "rb") as _f:
            parsed = ym.parse_manifest_bytes(_f.read())
        return _manifest_to_compact_dict(pkg, ver, parsed)
    raise ValueError(f"Unsupported snapshot file: {path}")


def capture_current_snapshots(game_root: str, data_root: str, *, force: bool = False) -> Dict[str, Any]:
    """Capture lightweight snapshots of the current game manifests (skip if version already saved)."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"captured": [], "skipped": []}
    rdir = _radar_dir(data_root)
    captured = []
    skipped = []
    for pkg in RADAR_PKGS:
        try:
            ver, _mp, _hp, _raw, parsed = ym.load_package_manifest(norm, pkg)
        except Exception:
            continue
        out_fp = os.path.join(rdir, f"{pkg}_{ver}.json.gz")
        if os.path.isfile(out_fp) and not force:
            skipped.append({"pkg": pkg, "version": ver})
            continue
        compact = _manifest_to_compact_dict(pkg, ver, parsed)
        buf = gzip.compress(json.dumps(compact, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), compresslevel=6)
        ge.atomic_write_bytes(out_fp, buf)
        captured.append({"pkg": pkg, "version": ver, "size_bytes": len(buf)})
    return {"captured": captured, "skipped": skipped}


def _discover_all_snapshots(game_root: str, data_root: str) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """Discover snapshots from manifest_radar, backup/manifest_snapshots, and live game."""
    by_pkg: Dict[str, Dict[str, Dict[str, Any]]] = {p: {} for p in RADAR_PKGS}

    # 1. Existing backup/manifest_snapshots (earliest binary snapshot per version = closest to pristine official)
    snap_root = os.path.join(data_root, "backup", "manifest_snapshots")
    if os.path.isdir(snap_root):
        for d in sorted(os.listdir(snap_root)):
            dp = os.path.join(snap_root, d)
            if not os.path.isdir(dp):
                continue
            for fn in os.listdir(dp):
                if fn.startswith("PackageManifest_") and fn.endswith(".bytes"):
                    parts = fn[:-6].split("_")
                    if len(parts) >= 3 and parts[1] in by_pkg:
                        pkg, ver = parts[1], parts[2]
                        if ver not in by_pkg[pkg]:
                            by_pkg[pkg][ver] = {
                                "pkg": pkg,
                                "version": ver,
                                "label": _format_ver_label(ver),
                                "source": "backup",
                                "path": os.path.join(dp, fn),
                            }

    # 2. Dedicated manifest_radar lightweight snapshots
    rdir = _radar_dir(data_root)
    if os.path.isdir(rdir):
        for fn in sorted(os.listdir(rdir)):
            if fn.endswith(".json.gz"):
                base = fn[:-8]
                for pkg in RADAR_PKGS:
                    if base.startswith(pkg + "_"):
                        ver = base[len(pkg) + 1 :]
                        # Prefer json.gz over heavy .bytes backup for faster loading
                        by_pkg[pkg][ver] = {
                            "pkg": pkg,
                            "version": ver,
                            "label": _format_ver_label(ver),
                            "source": "radar",
                            "path": os.path.join(rdir, fn),
                        }

    # 3. Live current game manifest
    norm = ge.normalize_game_root(game_root)
    if norm:
        for pkg in RADAR_PKGS:
            try:
                ver, mp, _hp, _raw, _parsed = ym.load_package_manifest(norm, pkg)
                by_pkg[pkg][ver] = {
                    "pkg": pkg,
                    "version": ver,
                    "label": _format_ver_label(ver) + "（当前）",
                    "source": "live",
                    "path": mp,
                    "is_live": True,
                }
            except Exception:
                pass
    return by_pkg


def list_radar_snapshots(game_root: str, data_root: str) -> Dict[str, Any]:
    capture_current_snapshots(game_root, data_root, force=False)
    by_pkg = _discover_all_snapshots(game_root, data_root)
    out = {}
    for pkg, vmap in by_pkg.items():
        vers = sorted(vmap.values(), key=lambda x: x["version"], reverse=True)
        out[pkg] = vers
    return {"packages": out}


def _classify_asset_path(ap: str) -> Tuple[str, str]:
    low = ap.lower()
    for cid, clbl, needles in ASSET_CATEGORY_RULES:
        if any(nd in low for nd in needles):
            return cid, clbl
    return "other", "📦 其他资源"


def _load_pet_name_map(game_root: str) -> Dict[str, Dict[str, Any]]:
    return pas._load_monsters_map(game_root)


def diff_radar_versions(
    game_root: str,
    data_root: str,
    pkg: str,
    old_ver: str,
    new_ver: str,
) -> Dict[str, Any]:
    if pkg not in RADAR_PKGS:
        raise ValueError(f"不支持的资源包：{pkg}")
    by_pkg = _discover_all_snapshots(game_root, data_root)
    vmap = by_pkg.get(pkg) or {}
    if old_ver not in vmap or new_ver not in vmap:
        raise ValueError(f"未找到指定版本快照：{old_ver} 或 {new_ver}")

    s1 = _load_compact_snapshot(vmap[old_ver]["path"], pkg, old_ver)
    s2 = _load_compact_snapshot(vmap[new_ver]["path"], pkg, new_ver)

    b1 = s1.get("bundles") or {}
    b2 = s2.get("bundles") or {}
    added_b = sorted(set(b2.keys()) - set(b1.keys()))
    removed_b = sorted(set(b1.keys()) - set(b2.keys()))
    changed_b = sorted(k for k in (set(b1.keys()) & set(b2.keys())) if b1[k][0] != b2[k][0])

    a1 = set(s1.get("assets") or [])
    a2 = set(s2.get("assets") or [])
    added_assets = sorted(a2 - a1)
    removed_assets = sorted(a1 - a2)

    pet_names = _load_pet_name_map(game_root)
    new_pets: List[Dict[str, Any]] = []
    if pkg == "PetAnimPackage":
        for bn in added_b:
            m = re.match(r"^(?:ppets_|pskilltimeline_spines_)(\d+)$", bn, re.I)
            if m:
                pid = m.group(1)
                pinfo = pet_names.get(pid) or {}
                new_pets.append(
                    {
                        "pid": pid,
                        "name": pinfo.get("name") or f"未知新精灵 #{pid}",
                        "bundle": bn,
                        "size_bytes": int(b2[bn][1]),
                        "is_spine": bn.lower().startswith("pskilltimeline_"),
                    }
                )

    # Categorize added assets
    cat_map: Dict[str, Dict[str, Any]] = {}
    for ap in added_assets:
        cid, clbl = _classify_asset_path(ap)
        grp = cat_map.setdefault(cid, {"id": cid, "label": clbl, "items": []})
        ext = os.path.splitext(ap)[1].lower()
        can_preview = ext in (".png", ".jpg", ".jpeg") and pkg == "DefaultPackage"
        # Enrich pet id names if applicable
        extra = ""
        m_pet = re.search(r"/pet/(?:head|half|body)/(\d+)\.", ap, re.I)
        if m_pet:
            extra = (pet_names.get(m_pet.group(1)) or {}).get("name") or ""
        grp["items"].append(
            {
                "path": ap,
                "name": os.path.basename(ap),
                "extra": extra,
                "can_preview": can_preview,
            }
        )

    categories = sorted(cat_map.values(), key=lambda x: -len(x["items"]))
    added_bundles_detail = [
        {"name": bn, "size_bytes": int(b2[bn][1]), "fhash": b2[bn][0]} for bn in added_b
    ]
    changed_bundles_detail = [
        {
            "name": bn,
            "old_size": int(b1[bn][1]),
            "new_size": int(b2[bn][1]),
            "delta_bytes": int(b2[bn][1]) - int(b1[bn][1]),
        }
        for bn in changed_b
    ]

    # Build one-click shareable Markdown summary
    md_lines = [
        f"## 🔭 赛尔号周更透视速报 · {pkg}",
        f"- 对比版本：`{_format_ver_label(old_ver)}` → `{_format_ver_label(new_ver)}`",
        f"- 变更概览：新增 **{len(added_b)}** 个资源包 / 更新 **{len(changed_b)}** 个包 / 移除 **{len(removed_b)}** 个包 / 新增 **{len(added_assets)}** 个文件",
    ]
    if new_pets:
        md_lines.append("")
        md_lines.append("### 🧬 新增精灵 / 皮肤模型")
        for p in new_pets:
            md_lines.append(f"- `#{p['pid']}` **{p['name']}**（`{p['bundle']}`，{p['size_bytes']/1024:.0f} KB）")
    if categories:
        md_lines.append("")
        md_lines.append("### 🎨 新增资源分类")
        for c in categories:
            samples = ", ".join(it["name"] + (f"({it['extra']})" if it["extra"] else "") for it in c["items"][:6])
            more = f" 等共 {len(c['items'])} 项" if len(c["items"]) > 6 else ""
            md_lines.append(f"- **{c['label']}**（{len(c['items'])}）：{samples}{more}")

    return {
        "pkg": pkg,
        "old_ver": old_ver,
        "new_ver": new_ver,
        "old_label": _format_ver_label(old_ver),
        "new_label": _format_ver_label(new_ver),
        "summary": {
            "added_bundles": len(added_b),
            "changed_bundles": len(changed_b),
            "removed_bundles": len(removed_b),
            "added_assets": len(added_assets),
            "removed_assets": len(removed_assets),
        },
        "new_pets": new_pets,
        "categories": categories,
        "added_bundles_detail": added_bundles_detail[:200],
        "changed_bundles_detail": changed_bundles_detail[:200],
        "markdown": "\n".join(md_lines),
    }


def extract_radar_asset_preview(game_root: str, data_root: str, asset_path: str) -> Optional[bytes]:
    """On-demand read-only preview extraction for any image asset in DefaultPackage."""
    norm = ge.normalize_game_root(game_root)
    if not norm or not asset_path:
        return None
    _, _, _, _, dm = ym.load_package_manifest(norm, "DefaultPackage")
    _, def_cdir = ym.package_dirs(norm, "DefaultPackage")
    hit = dm.find_asset(asset_path)
    if not hit:
        return None
    _ap, b = hit
    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        return None
    stem = os.path.splitext(os.path.basename(asset_path))[0]
    raw_png = uap.extract_sprite_or_texture_png_cached(
        dp, b.fhash, stem, data_root=data_root, bundle_tag=f"radar_{b.name[:40]}"
    )
    if not raw_png:
        return None
    im = Image.open(io.BytesIO(raw_png)).convert("RGBA")
    if max(im.size) > 720:
        im.thumbnail((720, 720), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        return buf.getvalue()
    return raw_png


def get_latest_additions_overview(game_root: str, data_root: str) -> Dict[str, Any]:
    """Always-available snapshot of the newest pet IDs, skin IDs, mintmarks & namecards."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"latest_pets": [], "latest_skins": [], "latest_mintmarks": [], "latest_namecards": []}

    mons = _load_pet_name_map(norm)
    normal_pets = []
    skin_pets = []
    for pid_s, info in mons.items():
        pid = int(pid_s)
        if 1000 <= pid < 10000:
            normal_pets.append({"pid": pid_s, "name": info["name"]})
        elif 1400000 <= pid < 1500000:
            skin_pets.append({"pid": pid_s, "name": info["name"]})
    normal_pets.sort(key=lambda x: int(x["pid"]), reverse=True)
    skin_pets.sort(key=lambda x: int(x["pid"]), reverse=True)

    mm_res = mms.list_mintmarks(norm, data_root, offset=0, limit=24)
    mm_all = mms.list_mintmarks(norm, data_root, offset=max(0, mm_res.get("total_catalog", 0) - 24), limit=24)
    latest_mms = sorted(mm_all.get("items") or [], key=lambda x: int(x.get("id") or 0), reverse=True)[:18]

    nc_res = pas.list_namecards(norm, data_root)
    latest_ncs = sorted(nc_res.get("items") or [], key=lambda x: int(x["id"]), reverse=True)[:12]

    return {
        "latest_pets": normal_pets[:20],
        "latest_skins": skin_pets[:20],
        "latest_mintmarks": latest_mms,
        "latest_namecards": latest_ncs,
    }
