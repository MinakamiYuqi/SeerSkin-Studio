"""Batch Folder Image Replacement Engine (按文件名一键批量替换散装图包) for SeerSkin Studio v2.0.

Allows creators and players to pick a local folder (or list of image files) and automatically
match filenames against target slots by exact name, numeric ID, stripped prefix, or Chinese
display name (e.g., `1.png` or `草.png` -> PetType 1; `40001.png` -> Mintmark 40001;
`imgHp1.png` -> UI sprite `imgHp1`).

Supported target kinds:
  - `pet_type`  : 142+ Pet attribute icons (`art_ui_pettype`)
  - `emoticon`  : 81+ In-game chat emojis (`art_ui_expression`)
  - `headframe` : 214+ Pet exclusive battle headframes (`art_ui_battleeffect_headframe`)
  - `signbuff`  : 346+ Battle signBuff icons (`art_ui_battleeffect_signbuff`)
  - `mintmark`  : 3800+ Mintmark icons (`countermark_icon_*.bundle`, grouped by bundle)
  - `ui_pack`   : Any UI pack sprite atlas (`battle`, `mainpanel`, `login`, `peak_first`, etc.)

Performance: Groups all matched files by `(package, bundle_name)` and calls
`ui_atlas_patcher.patch_sprites_and_textures_in_bundle` ONCE per bundle (10-50x faster than
per-image loops) while keeping full rollback metadata intact.
"""

from __future__ import annotations

import datetime
import io
import os
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image

from . import game_env as ge
from . import media_ui_studio as mus
from . import mintmark_studio as mms
from . import profile_and_art_studio as pas
from . import tier2_studio as t2s
from . import ui_atlas_patcher as uap
from . import ui_layout_composer as ulc
from . import yoo_manifest as ym

LogFn = Callable[[str], None]
IMG_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")


class BatchImportError(RuntimeError):
    """Raised on batch folder import errors."""


BATCH_TARGETS: Dict[str, Dict[str, str]] = {
    "pet_type": {
        "title": "属性图标 (142 款)",
        "hint": "支持按数字编号（如 1.png、72.png）或中文属性名（如 草.png、圣灵自然.png）自动匹配。",
    },
    "emoticon": {
        "title": "游戏表情包 (81+ 款)",
        "hint": "支持按表情 ID（如 1001.png、emoji_1.png）或表情中文名自动匹配。",
    },
    "headframe": {
        "title": "专属战斗头像框 (214+ 款)",
        "hint": "支持按贴图名 / 精灵 ID（如 5000.png、headframe_5000.png）自动匹配。",
    },
    "signbuff": {
        "title": "战斗印记 / BUFF 图标 (346+ 款)",
        "hint": "支持按印记编号 / 贴图名自动匹配。",
    },
    "mintmark": {
        "title": "刻印图标 (3800+ 枚)",
        "hint": "支持按刻印 ID（如 40001.png）或刻印中文名（如 庆典·全能.png）自动匹配。",
    },
    "ui_pack": {
        "title": "UI 界面图集包",
        "hint": "支持按导出图集的原始贴图名（不含扩展名，大小写不敏感）自动匹配。",
    },
}


def _collect_image_files(folder_path: str = "", file_paths: Optional[List[str]] = None) -> List[str]:
    out: List[str] = []
    if file_paths:
        for p in file_paths:
            if p and os.path.isfile(p) and os.path.splitext(p)[1].lower() in IMG_EXTS:
                out.append(os.path.abspath(p))
    if folder_path:
        if not os.path.isdir(folder_path):
            raise BatchImportError(f"文件夹不存在：{folder_path}")
        for fn in sorted(os.listdir(folder_path)):
            fp = os.path.join(folder_path, fn)
            if os.path.isfile(fp) and os.path.splitext(fn)[1].lower() in IMG_EXTS:
                out.append(os.path.abspath(fp))
    # Deduplicate preserving order
    seen = set()
    uniq = []
    for p in out:
        k = p.lower()
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq


def _norm_key(s: str) -> str:
    return re.sub(r"[\s_\-]+", "", str(s or "").strip().lower())


def _candidate_keys_for_stem(stem: str) -> List[str]:
    raw = str(stem or "").strip()
    cands = [raw, raw.lower(), _norm_key(raw)]
    # Strip common user/export prefixes like `type_1`, `pettype_1`, `emoji_12`, `mark_40001`, `headframe_5000`
    m = re.match(r"^(?:type|pettype|pet_type|emoji|emoticon|exp|mark|mintmark|headframe|signbuff|buff|icon|sprite|ui)[_\-\s]+(.+)$", raw, re.I)
    if m:
        rest = m.group(1).strip()
        cands.extend([rest, rest.lower(), _norm_key(rest)])
    # Also handle `<id>_<cn_name>` or `<id> <cn_name>` naming conventions
    m2 = re.match(r"^(\d+)[_\-\s]+(.+)$", raw)
    if m2:
        cands.extend([m2.group(1), m2.group(2).strip().lower(), _norm_key(m2.group(2))])
    seen = set()
    res = []
    for c in cands:
        if c and c not in seen:
            seen.add(c)
            res.append(c)
    return res


def _build_target_catalog(
    game_root: str,
    data_root: str,
    target_kind: str,
    pack_id: str = "",
) -> Tuple[str, Dict[str, Dict[str, Any]], Dict[str, str]]:
    """Build `(bundle_or_mode, items_by_id, lookup_key_to_id)` for the requested target kind."""
    items_by_id: Dict[str, Dict[str, Any]] = {}
    lookup: Dict[str, str] = {}

    def _reg(item_id: str, meta: Dict[str, Any], aliases: List[str]) -> None:
        items_by_id[item_id] = meta
        for al in [item_id, item_id.lower(), _norm_key(item_id)] + aliases:
            k = str(al or "").strip().lower()
            if k and k not in lookup:
                lookup[k] = item_id
            nk = _norm_key(al)
            if nk and nk not in lookup:
                lookup[nk] = item_id

    if target_kind == "pet_type":
        grp = ulc.get_variant_group_items(game_root, data_root, "pet_type_icons")
        for it in grp.get("items") or []:
            iid = str(it.get("item") or "").strip()
            if not iid:
                continue
            cn = str(it.get("type_cn") or it.get("label") or "").strip()
            _reg(
                iid,
                {
                    "id": iid,
                    "label": f"#{iid} {cn}" if cn else iid,
                    "bundle": str(it.get("bundle") or "art_ui_pettype"),
                    "width": int(it.get("src_w") or 0),
                    "height": int(it.get("src_h") or 0),
                    "preview_url": f"/api/media/any_ui_sprite/art_ui_pettype/{iid}",
                },
                [cn, cn.replace("·", ""), cn.replace("/", "")],
            )
        return "art_ui_pettype", items_by_id, lookup

    if target_kind == "emoticon":
        res = pas.list_emojis(game_root, data_root)
        for it in res.get("items") or []:
            iid = str(it.get("id") or "").strip()
            if not iid:
                continue
            nm = str(it.get("name") or "").strip()
            _reg(
                iid,
                {
                    "id": iid,
                    "label": f"{nm} ({iid})" if nm and nm != iid else iid,
                    "bundle": pas.EXPRESSION_BUNDLE,
                    "width": int(it.get("width") or 0),
                    "height": int(it.get("height") or 0),
                    "preview_url": str(it.get("preview_url") or ""),
                },
                [nm],
            )
        return pas.EXPRESSION_BUNDLE, items_by_id, lookup

    if target_kind in ("headframe", "signbuff"):
        pack_key = target_kind
        _, _, _, _, dm = ym.load_package_manifest(game_root, "DefaultPackage")
        _, cdir = ym.package_dirs(game_root, "DefaultPackage")
        cfg = mus.UI_PACK_TARGETS.get(pack_key) or mus.BATTLE_EFFECT_PACKS.get(pack_key)
        bname = cfg["bundle"] if isinstance(cfg, dict) else (
            "art_ui_battleeffect_headframe" if pack_key == "headframe" else "art_ui_battleeffect_signbuff"
        )
        b = dm.bundle_by_name.get(bname)
        if not b:
            raise BatchImportError(f"未在游戏清单中找到资源包：{bname}")
        _, dp, _ = ym.bundle_cache_paths(cdir, b.fhash)
        if not os.path.isfile(dp):
            raise BatchImportError(f"资源包尚未缓存到本地：{bname}")
        insp = uap.inspect_bundle_cached(dp, b.fhash)
        pet_names = pas._load_monsters_map(game_root)
        for it in insp.get("items") or []:
            iid = str(it.get("name") or "").strip()
            if not iid:
                continue
            aliases = []
            m_num = re.search(r"(\d+)", iid)
            lbl = iid
            if m_num:
                num = m_num.group(1)
                aliases.append(num)
                if pack_key == "headframe" and num in pet_names:
                    pn = pet_names[num].get("name") or ""
                    if pn:
                        aliases.append(pn)
                        lbl = f"{iid} ({pn})"
            _reg(
                iid,
                {
                    "id": iid,
                    "label": lbl,
                    "bundle": bname,
                    "width": int(it.get("width") or 0),
                    "height": int(it.get("height") or 0),
                    "preview_url": f"/api/media/ui_sprite/{pack_key}/{iid}",
                },
                aliases,
            )
        return bname, items_by_id, lookup

    if target_kind == "mintmark":
        res = mms.list_mintmarks(game_root, data_root, offset=0, limit=10000)
        for it in res.get("items") or []:
            mid = str(it.get("id") or "").strip()
            if not mid:
                continue
            nm = str(it.get("name") or "").strip()
            _reg(
                mid,
                {
                    "id": mid,
                    "label": f"#{mid} {nm}" if nm else f"#{mid}",
                    "bundle": str(it.get("bundle") or ""),
                    "width": 0,
                    "height": 0,
                    "preview_url": f"/api/mintmark/icon/{mid}",
                    "mark_id": int(mid),
                },
                [nm],
            )
        return "mintmark_multi", items_by_id, lookup

    if target_kind == "ui_pack":
        pid = (pack_id or "battle").strip()
        cfg = mus.UI_PACK_TARGETS.get(pid) or t2s.TIER2_UI_PACK_TARGETS.get(pid)
        if not cfg:
            raise BatchImportError(f"未知的 UI 图集包：{pid}")
        bname = str(cfg.get("bundle") or "")
        pkg = str(cfg.get("pkg") or "DefaultPackage")
        _, _, _, _, mf = ym.load_package_manifest(game_root, pkg)
        _, cdir = ym.package_dirs(game_root, pkg)
        b = mf.bundle_by_name.get(bname)
        if not b:
            raise BatchImportError(f"未在清单中找到资源包：{bname}")
        _, dp, _ = ym.bundle_cache_paths(cdir, b.fhash)
        if not os.path.isfile(dp):
            raise BatchImportError(f"资源包尚未缓存：{bname}")
        insp = uap.inspect_bundle_cached(dp, b.fhash)
        for it in insp.get("items") or []:
            iid = str(it.get("name") or "").strip()
            if not iid:
                continue
            _reg(
                iid,
                {
                    "id": iid,
                    "label": iid,
                    "bundle": bname,
                    "pkg": pkg,
                    "pack_id": pid,
                    "width": int(it.get("width") or 0),
                    "height": int(it.get("height") or 0),
                    "preview_url": f"/api/media/any_ui_sprite/{bname}/{iid}",
                },
                [],
            )
        return bname, items_by_id, lookup

    raise BatchImportError(f"不支持的批量导入目标类型：{target_kind}")


def preview_batch_folder(
    game_root: str,
    data_root: str,
    target_kind: str,
    *,
    folder_path: str = "",
    file_paths: Optional[List[str]] = None,
    pack_id: str = "",
) -> Dict[str, Any]:
    """Scan a folder or file list and preview exact filename-to-slot matches without writing anything."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise BatchImportError("请先设置有效的赛尔号游戏目录")
    if target_kind not in BATCH_TARGETS:
        raise BatchImportError(f"不支持的目标类型：{target_kind}")

    files = _collect_image_files(folder_path, file_paths)
    if not files:
        raise BatchImportError("所选文件夹或列表中没有找到支持的图片文件（.png / .jpg / .webp / .bmp）")

    bundle_tag, items_by_id, lookup = _build_target_catalog(norm, data_root, target_kind, pack_id=pack_id)

    matched: List[Dict[str, Any]] = []
    unmatched: List[Dict[str, Any]] = []
    used_targets = set()

    for fp in files:
        fn = os.path.basename(fp)
        stem = os.path.splitext(fn)[0]
        hit_id = None
        for cand in _candidate_keys_for_stem(stem):
            if cand in lookup:
                hit_id = lookup[cand]
                break
        w, h = 0, 0
        try:
            with Image.open(fp) as im:
                w, h = im.size
        except Exception:
            unmatched.append({"file": fp, "filename": fn, "reason": "图片无法解码"})
            continue

        if hit_id and hit_id not in used_targets:
            used_targets.add(hit_id)
            meta = items_by_id[hit_id]
            matched.append(
                {
                    "file": fp,
                    "filename": fn,
                    "src_w": w,
                    "src_h": h,
                    "target_id": hit_id,
                    "target_label": meta.get("label", hit_id),
                    "target_bundle": meta.get("bundle", ""),
                    "target_w": meta.get("width", 0),
                    "target_h": meta.get("height", 0),
                    "preview_url": meta.get("preview_url", ""),
                }
            )
        elif hit_id and hit_id in used_targets:
            unmatched.append({"file": fp, "filename": fn, "reason": f"重复命中目标 {hit_id}（已跳过）"})
        else:
            unmatched.append({"file": fp, "filename": fn, "reason": "文件名未匹配到对应槽位"})

    return {
        "target_kind": target_kind,
        "target_title": BATCH_TARGETS[target_kind]["title"],
        "pack_id": pack_id,
        "bundle_tag": bundle_tag,
        "folder_path": folder_path,
        "total_files": len(files),
        "matched_count": len(matched),
        "unmatched_count": len(unmatched),
        "catalog_size": len(items_by_id),
        "matched": matched,
        "unmatched": unmatched[:120],
    }


def _image_file_to_png_bytes(path: str) -> bytes:
    with Image.open(path) as im:
        rgba = im.convert("RGBA")
        buf = io.BytesIO()
        rgba.save(buf, format="PNG")
        return buf.getvalue()


def apply_batch_folder(
    game_root: str,
    data_root: str,
    target_kind: str,
    *,
    folder_path: str = "",
    file_paths: Optional[List[str]] = None,
    pack_id: str = "",
    fit_mode: str = "contain",
    selected_targets: Optional[List[str]] = None,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Batch-apply all matched images in a single pass per YooAsset bundle."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise BatchImportError("请先设置有效的赛尔号游戏目录")

    prev = preview_batch_folder(
        norm,
        data_root,
        target_kind,
        folder_path=folder_path,
        file_paths=file_paths,
        pack_id=pack_id,
    )
    matches = prev["matched"]
    if selected_targets is not None:
        allow = set(str(x) for x in selected_targets)
        matches = [m for m in matches if str(m["target_id"]) in allow]

    if not matches:
        raise BatchImportError("没有可写入的已匹配图片")

    applied: List[str] = []
    errors: List[str] = []
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # Fast batch paths by target kind
    if target_kind == "emoticon":
        # Patch art_ui_expression in one bundle pass using profile_and_art_studio's native state & replay
        st = pas.load_profile_art_state(data_root)
        entries = list(st.get("entries") or [])
        cache_dir = os.path.join(data_root, "profile_art_cache", "emojis")
        os.makedirs(cache_dir, exist_ok=True)
        for m in matches:
            try:
                iid = str(m["target_id"])
                png = _image_file_to_png_bytes(m["file"])
                cp = os.path.join(cache_dir, f"{iid}.png")
                ge.atomic_write_bytes(cp, png)
                eid = f"emoji_{iid}"
                entries = [e for e in entries if e.get("id") != eid]
                entries.append(
                    {
                        "id": eid,
                        "kind": "emoji",
                        "bundle": pas.EXPRESSION_BUNDLE,
                        "pkg": "DefaultPackage",
                        "item_id": iid,
                        "item_name": iid,
                        "label": f"批量替换表情 {m['target_label']}",
                        "cache_path": cp,
                        "fit_mode": fit_mode,
                        "updated_at": now_str,
                    }
                )
                applied.append(iid)
            except Exception as e:
                errors.append(f"{m['filename']}: {e}")
        st["entries"] = entries
        pas.save_profile_art_state(data_root, st)
        if applied:
            pas._reapply_bundle_patches(norm, data_root, st, pas.EXPRESSION_BUNDLE, log=log)
        return {
            "target_kind": target_kind,
            "applied_count": len(applied),
            "error_count": len(errors),
            "applied": applied[:80],
            "errors": errors[:30],
            "message": f"已批量替换 {len(applied)} 个游戏表情（单包一次打包完成）！",
        }

    if target_kind in ("pet_type", "headframe", "signbuff", "ui_pack"):
        # All live in a single DefaultPackage bundle -> patch once via uap.patch_sprites_and_textures_in_bundle
        # and record cleanly in media_ui_state.json so restore/reapply works 100% natively!
        bname = matches[0]["target_bundle"]
        pkg = "DefaultPackage"
        if target_kind == "ui_pack":
            cfg = mus.UI_PACK_TARGETS.get(pack_id) or t2s.TIER2_UI_PACK_TARGETS.get(pack_id) or {}
            pkg = str(cfg.get("pkg") or "DefaultPackage")

        ver, mp, hp, raw_mf, mf = ym.load_package_manifest(norm, pkg)
        _, cdir = ym.package_dirs(norm, pkg)
        b = mf.bundle_by_name.get(bname)
        if not b:
            raise BatchImportError(f"未找到资源包：{bname}")
        _, dp, _ = ym.bundle_cache_paths(cdir, b.fhash)
        if not os.path.isfile(dp):
            raise BatchImportError(f"资源包尚未缓存：{bname}")

        st = mus.load_media_ui_state(data_root)
        # Preserve pristine official bundle backup & record in media_ui_state
        from . import skill_fx_studio as sfx

        sfx_bva = (sfx.load_skill_fx_state(data_root).get("battle_video_audio") or {}) if bname == "game_ui_battle" else {}
        if sfx_bva.get("orig_fhash") and os.path.isfile(ge.original_bundle_backup_path(data_root, pkg, sfx_bva["orig_fhash"])):
            orig_rec = mus._record_orig_bundle(
                st, pkg, bname, sfx_bva["orig_fhash"], sfx_bva["orig_fcrc"], int(sfx_bva["orig_fsize"])
            )
        else:
            ge.preserve_original_bundle(data_root, pkg, b.fhash, dp)
            orig_rec = mus._record_orig_bundle(st, pkg, bname, b.fhash, b.fcrc, b.fsize)

        with open(dp, "rb") as f:
            cur_bytes = f.read()

        repl_map: Dict[str, bytes] = {}
        entries = list(st.get("entries") or [])
        kind_tag = "ui_canvas_sprite" if target_kind == "pet_type" else "ui_sprite"
        eff_pack_id = pack_id or target_kind
        pending_entries: List[Tuple[str, str, str, bytes]] = []

        for m in matches:
            try:
                iid = str(m["target_id"])
                png = _image_file_to_png_bytes(m["file"])
                repl_map[iid] = png
                pending_entries.append((iid, m["target_label"], m["filename"], png))
            except Exception as e:
                errors.append(f"{m['filename']}: {e}")

        if repl_map:
            log(f"[批量图包] 正在单次打包写入 {len(repl_map)} 张贴图到 {bname} …")
            new_bytes, patched_names = uap.patch_sprites_and_textures_in_bundle(
                cur_bytes, repl_map, fit_mode=fit_mode
            )
            nfh, nfc, nfs = mus._write_cache_bundle(cdir, new_bytes)
            patched_mf = ym.patch_manifest_bytes(raw_mf, [(b, nfh, nfc, nfs)])
            ge.atomic_write_bytes(mp, patched_mf)
            ge.atomic_write_bytes(hp, ym.compute_md5(patched_mf).encode("ascii"))

            if bname == "game_ui_battle" and sfx_bva.get("new_fhash"):
                sfx_st = sfx.load_skill_fx_state(data_root)
                if sfx_st.get("battle_video_audio"):
                    sfx_st["battle_video_audio"]["new_fhash"] = nfh
                    sfx.save_skill_fx_state(data_root, sfx_st)

            for _se in entries:
                if _se.get("pkg") == pkg and _se.get("bundle_name") == bname:
                    _se["new_fhash"] = nfh

            patched_set = set(patched_names)
            for iid, tlabel, fname, png in pending_entries:
                if iid not in patched_set:
                    continue
                eid = (f"ui_canvas_{bname}_{iid}" if kind_tag == "ui_canvas_sprite" else f"ui_{eff_pack_id}_{iid}")
                cached_ui = mus._cache_media_source(data_root, eid, png, ".png")
                entries = [e for e in entries if e.get("id") != eid]
                entries.append(
                    {
                        "id": eid,
                        "kind": kind_tag,
                        "pack_id": eff_pack_id,
                        "item": iid,
                        "fit_mode": fit_mode,
                        "label": f"批量替换 · {tlabel}",
                        "source_desc": fname,
                        "cache_path": cached_ui,
                        "pkg": pkg,
                        "bundle_name": bname,
                        "orig_fhash": orig_rec["orig_fhash"],
                        "new_fhash": nfh,
                        "applied_at": now_str,
                    }
                )
                applied.append(iid)

            st["entries"] = entries
            mus.save_media_ui_state(data_root, st)
            log(f"[批量图包] 写入完成，命中 {len(applied)} 项。")

        return {
            "target_kind": target_kind,
            "bundle": bname,
            "applied_count": len(applied),
            "error_count": len(errors),
            "applied": applied[:80],
            "errors": errors[:30],
            "message": f"已批量替换 {len(applied)} 张贴图至 {bname}（一次打包完成）！",
        }

    if target_kind == "mintmark":
        # Mintmarks are distributed across countermark_icon_N bundles; delegate per-item safely
        for m in matches:
            try:
                mid = int(m["target_id"])
                png = _image_file_to_png_bytes(m["file"])
                mms.replace_mintmark_icon(
                    norm,
                    data_root,
                    mid,
                    png_bytes=png,
                    label=f"批量替换 {m['target_label']}",
                    log=log,
                )
                applied.append(str(mid))
            except Exception as e:
                errors.append(f"{m['filename']}: {e}")
        return {
            "target_kind": target_kind,
            "applied_count": len(applied),
            "error_count": len(errors),
            "applied": applied[:80],
            "errors": errors[:30],
            "message": f"已批量替换 {len(applied)} 枚刻印图标！",
        }

    raise BatchImportError(f"不支持的批量导入目标：{target_kind}")
