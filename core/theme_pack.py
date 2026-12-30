"""Cross-platform `.seerskin` Theme Share Pack Engine (PC <-> Android compatible, schema `seerskin_theme_v1`).

Exports ONLY lightweight JSON recipes and user-provided custom PNG overlays/wallpapers
(NEVER official game AssetBundles!), allowing players to share their entire custom setup
(pet swaps, built-in skins, P5R battle result layout, dynamic namecards/avatars, mintmark
rarities, custom wallpapers, and login takeoff fast-skip) in a single compact `.seerskin` file.
"""

from __future__ import annotations

import datetime
import io
import json
import os
import tempfile
import zipfile
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import battle_result_studio as brs
from . import builtin_skins as bs
from . import game_env as ge
from . import media_ui_studio as mus
from . import mintmark_studio as mms
from . import profile_and_art_studio as pas
from . import skin_engine as se

THEME_SCHEMA = "seerskin_theme_v1"
LogFn = Callable[[str], None]


def export_theme_pack_bytes(
    game_root: str,
    data_root: str,
    *,
    name: str = "我的 SeerSkin 主题包",
    author: str = "",
    note: str = "",
) -> Tuple[bytes, str, Dict[str, Any]]:
    """Export current PC active customizations into a cross-platform `.seerskin` ZIP archive."""
    theme: Dict[str, Any] = {
        "schema": THEME_SCHEMA,
        "name": (name or "我的 SeerSkin 主题包").strip()[:60],
        "author": (author or "").strip()[:40],
        "note": (note or "").strip()[:300],
        "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source_platform": "pc",
        "pet_swaps": [],
        "builtin_skins": [],
        "battle_result": None,
        "mintmark_rarities": [],
        "dynamic_binds": [],
        "custom_images": [],
        "takeoff_fast_skip": False,
    }
    asset_blobs: Dict[str, bytes] = {}

    # 1. Active pet swaps & built-in author skins from skin_engine
    try:
        eng = se.SkinEngine(data_root)
        active = eng.load_active_swaps()
        seen_swaps = set()
        seen_builtin = set()
        for r in active:
            if not isinstance(r, dict):
                continue
            kind = str(r.get("kind") or "")
            tpid = str(r.get("target_pid") or "").strip()
            spid = str(r.get("skin_pid") or r.get("source_pid") or "").strip()
            extra = r.get("extra_meta") if isinstance(r.get("extra_meta"), dict) else {}
            if kind in ("swap", "pet_swap") and tpid and spid and (tpid, spid) not in seen_swaps:
                seen_swaps.add((tpid, spid))
                theme["pet_swaps"].append(
                    {
                        "target_pid": tpid,
                        "source_pid": spid,
                        "sync_head": True,
                        "label": str(r.get("skin_label") or f"#{tpid} <- #{spid}"),
                    }
                )
            elif (kind == "builtin_skin" or extra.get("builtin_skin_id")) and tpid:
                bid = str(extra.get("builtin_skin_id") or r.get("builtin_id") or "").strip()
                if bid and (bid, tpid) not in seen_builtin:
                    seen_builtin.add((bid, tpid))
                    theme["builtin_skins"].append(
                        {
                            "skin_id": bid,
                            "target_pid": tpid,
                            "sync_head": bool(extra.get("sync_head", True)),
                            "label": str(extra.get("builtin_title") or bid),
                        }
                    )
    except Exception:
        pass

    # 2. Battle result P5R layout + overlay PNG
    try:
        br_st = brs.load_battle_result_state(data_root)
        if isinstance(br_st, dict) and br_st.get("active") and isinstance(br_st.get("layout"), dict):
            lay = dict(br_st["layout"])
            br_obj: Dict[str, Any] = {"layout": lay}
            ov_raw = str(lay.get("overlay_png_path") or "")
            ov_path = brs.resolve_overlay_path(ov_raw) if ov_raw else ""
            if ov_path and os.path.isfile(ov_path):
                with open(ov_path, "rb") as f:
                    asset_blobs["assets/battle_result_overlay.png"] = f.read()
                br_obj["overlay_file"] = "assets/battle_result_overlay.png"
            theme["battle_result"] = br_obj
    except Exception:
        pass

    # 3. Mintmark rarities
    try:
        mm_st = mms.load_mintmark_state(data_root)
        seen_mm = set()
        for ent in (mm_st.get("entries") or []):
            if not isinstance(ent, dict) or ent.get("kind") != "mintmark_rarity":
                continue
            mid = int(ent.get("mark_id") or 0)
            if mid <= 0 or mid in seen_mm:
                continue
            seen_mm.add(mid)
            rar = int(ent.get("new_rarity", ent.get("rarity", 5)))
            theme["mintmark_rarities"].append(
                {
                    "id": mid,
                    "name": str(ent.get("name") or f"刻印 #{mid}"),
                    "rarity": rar,
                    "same_name_ids": [mid],
                }
            )
    except Exception:
        pass

    # 4. Dynamic profile binds (namecard / avatar_head / avatar_frame / emoji -> official Spine)
    try:
        pa_st = pas.load_profile_art_state(data_root)
        overrides = pa_st.get("profilephoto_overrides") or {}
        if isinstance(overrides, dict):
            for key, rec in overrides.items():
                if not isinstance(rec, dict):
                    continue
                iid = str(rec.get("item_id") or "").strip()
                sk = str(rec.get("target_spine") or "").strip()
                if iid and sk:
                    theme["dynamic_binds"].append(
                        {
                            "category": str(rec.get("category") or "namecard"),
                            "icon_id": iid,
                            "spine_key": sk,
                            "name": str(rec.get("item_name") or key),
                        }
                    )
    except Exception:
        pass

    # 5. Custom battle scene / lobby wallpaper / takeoff fast skip from media_ui_state
    try:
        mu_st = mus.load_media_ui_state(data_root)
        entries = mu_st.get("entries") if isinstance(mu_st, dict) else []
        if isinstance(entries, list):
            img_idx = 0
            for ent in entries:
                if not isinstance(ent, dict):
                    continue
                kind = str(ent.get("kind") or "")
                if kind == "startup_video" and ent.get("slot_id") in ("login_def2", "login_enter_flash", "login_exit_takeoff"):
                    theme["takeoff_fast_skip"] = True
                    continue
                cp = str(ent.get("cache_path") or "")
                if cp and os.path.isfile(cp) and cp.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                    out_kind = ""
                    tkey = str(ent.get("slot_id") or ent.get("id") or "")
                    if kind == "battle_scene_bg":
                        out_kind = "battle_scene"
                        tkey = str(ent.get("mode") or "wallpaper_2d")
                    elif kind == "lobby_bg" and ent.get("mode") == "custom_image":
                        out_kind = "lobby_bg"
                        tkey = str(ent.get("slot_id") or "bg1")
                    if out_kind:
                        arc = f"assets/img_{img_idx}.png"
                        img_idx += 1
                        with open(cp, "rb") as f:
                            asset_blobs[arc] = f.read()
                        theme["custom_images"].append(
                            {
                                "kind": out_kind,
                                "target_key": tkey,
                                "fit_mode": str(ent.get("fit_mode") or "cover"),
                                "file": arc,
                                "label": str(ent.get("label") or tkey),
                            }
                        )
    except Exception:
        pass

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("theme.json", json.dumps(theme, ensure_ascii=False, indent=2).encode("utf-8"))
        for arc, data in asset_blobs.items():
            zf.writestr(arc, data)

    safe_stem = "".join(c if c.isalnum() or c in "-_." or ord(c) > 127 else "_" for c in theme["name"]).strip("_") or "SeerSkin_Theme"
    summary = summarize_theme_dict(theme)
    return buf.getvalue(), f"{safe_stem}.seerskin", summary


def summarize_theme_dict(theme: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "schema": theme.get("schema", THEME_SCHEMA),
        "name": theme.get("name", "未命名主题包"),
        "author": theme.get("author", ""),
        "note": theme.get("note", ""),
        "created_at": theme.get("created_at", ""),
        "source_platform": theme.get("source_platform", "unknown"),
        "counts": {
            "pet_swaps": len(theme.get("pet_swaps") or []),
            "builtin_skins": len(theme.get("builtin_skins") or []),
            "battle_result": 1 if theme.get("battle_result") else 0,
            "mintmark_rarities": len(theme.get("mintmark_rarities") or []),
            "dynamic_binds": len(theme.get("dynamic_binds") or []),
            "custom_images": len(theme.get("custom_images") or []),
            "takeoff_fast_skip": 1 if theme.get("takeoff_fast_skip") else 0,
        },
        "preview_lines": [
            f"精灵自由换肤：{len(theme.get('pet_swaps') or [])} 项",
            f"作者内置皮肤：{len(theme.get('builtin_skins') or [])} 项",
            f"战斗结算排版：{'含 P5R 版式' if theme.get('battle_result') else '无'}",
            f"动态名片/头像绑定：{len(theme.get('dynamic_binds') or [])} 项",
            f"刻印品质修改：{len(theme.get('mintmark_rarities') or [])} 枚",
            f"自定义壁纸/贴图：{len(theme.get('custom_images') or [])} 张",
            f"登录飞船起飞加速：{'开启' if theme.get('takeoff_fast_skip') else '否'}",
        ],
    }


def inspect_theme_pack(pack_path: str) -> Dict[str, Any]:
    if not pack_path or not os.path.isfile(pack_path):
        raise FileNotFoundError("未找到所选 .seerskin 主题包")
    with zipfile.ZipFile(pack_path, "r") as zf:
        if "theme.json" not in zf.namelist():
            raise ValueError("所选文件不是有效的 .seerskin 主题包（缺少 theme.json）")
        theme = json.loads(zf.read("theme.json").decode("utf-8"))
    if theme.get("schema") != THEME_SCHEMA:
        raise ValueError(f"不支持的主题包协议版本：{theme.get('schema')}")
    res = summarize_theme_dict(theme)
    res["pack_path"] = pack_path
    res["size_bytes"] = os.path.getsize(pack_path)
    return res


def apply_theme_pack(
    game_root: str,
    data_root: str,
    pack_path: str,
    *,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Import and apply all portable items inside a `.seerskin` theme pack cleanly on PC."""
    if not pack_path or not os.path.isfile(pack_path):
        raise FileNotFoundError("未找到所选 .seerskin 主题包")
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise RuntimeError("请先设置有效的赛尔号游戏目录")

    applied: List[str] = []
    skipped: List[str] = []

    with zipfile.ZipFile(pack_path, "r") as zf:
        theme = json.loads(zf.read("theme.json").decode("utf-8"))
        if theme.get("schema") != THEME_SCHEMA:
            raise ValueError(f"不支持的主题包版本：{theme.get('schema')}")
        eng = se.SkinEngine(data_root)

        # 1. Built-in author skins
        for item in theme.get("builtin_skins") or []:
            try:
                sid = str(item.get("skin_id") or "")
                if sid:
                    bs.apply_builtin_skin(
                        eng, norm, sid, sync_head=bool(item.get("sync_head", True)), log=log
                    )
                    applied.append(f"内置皮肤 {sid}")
            except Exception as e:
                skipped.append(f"内置皮肤 {item.get('skin_id')}: {e}")

        # 2. Pet swaps
        for item in theme.get("pet_swaps") or []:
            try:
                tpid = str(item.get("target_pid") or "")
                spid = str(item.get("source_pid") or "")
                if tpid and spid:
                    eng.swap_pet(
                        norm, tpid, spid, sync_head=bool(item.get("sync_head", True)), log=log
                    )
                    applied.append(f"换肤 #{tpid} <- #{spid}")
            except Exception as e:
                skipped.append(f"换肤 #{item.get('target_pid')}: {e}")

        # 3. Battle result P5R layout
        br = theme.get("battle_result")
        if isinstance(br, dict) and isinstance(br.get("layout"), dict):
            try:
                lay = dict(br["layout"])
                ov_arc = str(br.get("overlay_file") or "")
                with tempfile.TemporaryDirectory(prefix="seerskin_br_ov_") as ov_tmp:
                    ov_img_path = ""
                    if ov_arc and ov_arc in zf.namelist():
                        ov_img_path = os.path.join(ov_tmp, "overlay.png")
                        with open(ov_img_path, "wb") as f:
                            f.write(zf.read(ov_arc))
                    else:
                        # Clear unreachable local paths from another machine
                        old_p = str(lay.get("overlay_png_path") or "")
                        if old_p and not old_p.startswith("builtin://") and not os.path.isfile(old_p):
                            lay["overlay_png_path"] = ""
                    brs.apply_battle_result_layout(
                        norm, data_root, lay, overlay_image_path=ov_img_path, log=log
                    )
                applied.append("战斗结算 P5R 版式")
            except Exception as e:
                skipped.append(f"战斗结算版式: {e}")

        # 4. Dynamic binds
        for item in theme.get("dynamic_binds") or []:
            try:
                cat = str(item.get("category") or "")
                iid = str(item.get("icon_id") or "")
                sk = str(item.get("spine_key") or "")
                if cat and iid and sk:
                    pas.bind_dynamic_spine(norm, data_root, cat, iid, sk, log=log)
                    applied.append(f"动态装扮 {cat}#{iid} -> {sk}")
            except Exception as e:
                skipped.append(f"动态装扮 {item.get('icon_id')}: {e}")

        # 5. Mintmark rarities (batch by target rarity for speed)
        mm_edits = theme.get("mintmark_rarities") or []
        if mm_edits:
            try:
                by_rar: Dict[int, List[int]] = {}
                for item in mm_edits:
                    rar = int(item.get("rarity", 5))
                    ids = item.get("same_name_ids") or [item.get("id")]
                    for raw_id in ids:
                        mid = int(raw_id or 0)
                        if mid > 0:
                            by_rar.setdefault(rar, []).append(mid)
                total_mm = 0
                for rar, id_list in by_rar.items():
                    mms.set_mintmark_rarity(norm, data_root, id_list, rar, log=log)
                    total_mm += len(set(id_list))
                if total_mm:
                    applied.append(f"刻印品质 ×{total_mm}")
            except Exception as e:
                skipped.append(f"刻印品质: {e}")

        # 6. Custom wallpapers / images
        for item in theme.get("custom_images") or []:
            arc = str(item.get("file") or "")
            if not arc or arc not in zf.namelist():
                continue
            img_bytes = zf.read(arc)
            kind = str(item.get("kind") or "")
            tkey = str(item.get("target_key") or "")
            fit = str(item.get("fit_mode") or "cover")
            lbl = str(item.get("label") or tkey)
            try:
                if kind == "battle_scene":
                    mode = tkey if tkey in ("wallpaper_2d", "sky_3d") else "wallpaper_2d"
                    mus.replace_battle_scene_bg(
                        norm, data_root, img_bytes, mode=mode, fit_mode=fit, label=lbl, log=log
                    )
                    applied.append("实机对战背景")
                elif kind == "lobby_bg" and tkey:
                    mus.replace_lobby_bg_custom(
                        norm,
                        data_root,
                        tkey,
                        img_bytes,
                        fit_mode=fit if fit in ("pc_16_9", "cover", "contain") else "pc_16_9",
                        label=lbl,
                        log=log,
                    )
                    applied.append(f"主页动态壁纸 {tkey}")
            except Exception as e:
                skipped.append(f"壁纸 {tkey}: {e}")

        # 7. Takeoff fast skip
        if theme.get("takeoff_fast_skip"):
            try:
                mus.apply_login_takeoff_fast_skip(norm, data_root, speed=10.0, log=log)
                applied.append("登录飞船起飞 10x 加速")
            except Exception as e:
                skipped.append(f"起飞加速: {e}")

    return {
        "name": theme.get("name", "主题包"),
        "applied_count": len(applied),
        "skipped_count": len(skipped),
        "applied": applied,
        "skipped": skipped,
        "message": f"主题包「{theme.get('name', '')}」已应用 {len(applied)} 项"
        + (f"（跳过 {len(skipped)} 项）" if skipped else "！"),
    }
