"""Built-in author-made skins (delta-patch packs bundled inside the app / EXE)."""

from __future__ import annotations

import io
import json
import os
import tempfile
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image
import UnityPy

from core import game_env as ge
from core import skin_engine as se
from core import yoo_manifest as ym

LogFn = Callable[[str], None]


def builtin_skins_dir() -> str:
    return os.path.join(ge.resource_root(), "builtin_skins")


def _safe_skin_id(skin_id: str) -> str:
    s = str(skin_id or "").strip()
    if not s or "/" in s or "\\" in s or ".." in s:
        raise se.SkinEngineError(f"无效的内置皮肤 ID：{skin_id}")
    return s


def load_builtin_manifest(skin_id: str) -> Tuple[Dict[str, Any], str]:
    sid = _safe_skin_id(skin_id)
    sdir = os.path.join(builtin_skins_dir(), sid)
    mpath = os.path.join(sdir, "manifest.json")
    if not os.path.isfile(mpath):
        raise se.SkinEngineError(f"未找到作者自制皮肤：{sid}")
    with open(mpath, "r", encoding="utf-8") as f:
        return json.load(f), sdir


def list_builtin_skins(game_root: Optional[str] = None) -> List[Dict[str, Any]]:
    """Return catalog of bundled author-made skins annotated with local cache availability."""
    cpath = os.path.join(builtin_skins_dir(), "catalog.json")
    if not os.path.isfile(cpath):
        return []
    with open(cpath, "r", encoding="utf-8") as f:
        items = json.load(f)

    pet_m = None
    pet_cdir = ""
    norm = ge.normalize_game_root(game_root) if game_root else None
    if norm:
        try:
            _, _, _, _, pet_m = ym.load_package_manifest(norm, se.PET_PKG)
            _, pet_cdir = ym.package_dirs(norm, se.PET_PKG)
        except Exception:
            pet_m = None

    out: List[Dict[str, Any]] = []
    for it in items:
        row = dict(it)
        pid = str(row.get("pid", ""))
        cached = False
        if pet_m is not None and pid.isdigit():
            hit = pet_m.find_asset(se.PET_PREFAB_FMT % pid)
            if hit:
                _, b = hit
                _, dp, _ = ym.bundle_cache_paths(pet_cdir, b.fhash)
                cached = os.path.isfile(dp)
        row["cached"] = cached
        out.append(row)
    return out


def get_builtin_image_bytes(skin_id: str, kind: str) -> Optional[bytes]:
    sid = _safe_skin_id(skin_id)
    fname = "preview.png" if kind == "preview" else ("head.png" if kind == "head" else "")
    if not fname:
        return None
    fp = os.path.join(builtin_skins_dir(), sid, fname)
    if not os.path.isfile(fp):
        return None
    with open(fp, "rb") as f:
        return f.read()


def _locate_pristine_bundle_path(game_root: str, data_root: str, pid: str) -> str:
    """Locate the pet's bundle file, preferring preserved original backup if already modded."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise se.SkinEngineError("游戏目录无效，请先选择赛尔号安装目录 (NewSeer)")
    _, _, _, _, pet_m = ym.load_package_manifest(norm, se.PET_PKG)
    _, pet_cdir = ym.package_dirs(norm, se.PET_PKG)
    hit = pet_m.find_asset(se.PET_PREFAB_FMT % pid)
    if not hit:
        raise se.SkinEngineError(f"未在游戏清单中找到精灵 #{pid}")
    _, bundle = hit

    # If the user already applied a mod to this pet earlier, stamp patches onto the clean official backup!
    swaps_path = os.path.join(data_root, "active_swaps.json")
    for rec in ge.read_json(swaps_path, []):
        if (
            rec.get("package") == se.PET_PKG
            and str(rec.get("target_pid")) == str(pid)
            and rec.get("orig_backup_path")
            and os.path.isfile(rec["orig_backup_path"])
        ):
            return str(rec["orig_backup_path"])

    _, dp, _ = ym.bundle_cache_paths(pet_cdir, bundle.fhash)
    if not os.path.isfile(dp):
        raise se.SkinEngineError(
            f"本地尚未缓存精灵 #{pid} 的模型包，请先在游戏图鉴里查看一次该精灵后再应用！"
        )
    return dp


def build_builtin_patched_atlas(
    game_root: str,
    data_root: str,
    skin_id: str,
) -> Tuple[Dict[str, Any], str, Image.Image, Optional[bytes]]:
    """Stamp all delta patches of a built-in skin onto the official atlas in memory."""
    manifest, sdir = load_builtin_manifest(skin_id)
    pid = str(manifest["pid"])
    tex_target = str(manifest.get("tex_name") or "")
    bundle_dp = _locate_pristine_bundle_path(game_root, data_root, pid)

    with open(bundle_dp, "rb") as f:
        env = UnityPy.load(f.read())

    atlas_im: Optional[Image.Image] = None
    matched_tex_name = tex_target
    for obj in env.objects:
        if obj.type.name != "Texture2D":
            continue
        tex = obj.read()
        if not tex_target or tex.m_Name == tex_target:
            atlas_im = tex.image.convert("RGBA")
            matched_tex_name = tex.m_Name
            break
    if atlas_im is None:
        raise se.SkinEngineError(f"未在精灵 #{pid} 的模型包中找到贴图 {tex_target}")

    pdir = os.path.join(sdir, "patches")
    for patch in manifest.get("patches", []):
        pfile = os.path.join(pdir, patch["file"])
        if not os.path.isfile(pfile):
            continue
        x0, y0, x1, y1 = patch["rect"]
        tw, th = x1 - x0, y1 - y0
        with Image.open(pfile) as pim0:
            pim = pim0.convert("RGBA")
            if pim.size != (tw, th):
                pim = pim.resize((tw, th), Image.Resampling.LANCZOS)
        clear_box = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
        atlas_im.paste(clear_box, (x0, y0))
        atlas_im.paste(pim, (x0, y0), pim)

    head_bytes = get_builtin_image_bytes(skin_id, "head")
    return manifest, matched_tex_name, atlas_im, head_bytes


def render_builtin_atlas_png_bytes(
    game_root: str,
    data_root: str,
    skin_id: str,
    max_dim: int = 0,
) -> Tuple[bytes, float]:
    """Return lossless native-res (or max_dim-capped) PNG bytes for live WebGL/Canvas animation preview."""
    _, _, atlas_im, _ = build_builtin_patched_atlas(game_root, data_root, skin_id)
    orig_w, orig_h = atlas_im.size
    scale = 1.0
    if max_dim and max(orig_w, orig_h) > max_dim:
        scale = max_dim / float(max(orig_w, orig_h))
        atlas_im = atlas_im.resize(
            (max(1, int(round(orig_w * scale))), max(1, int(round(orig_h * scale)))),
            Image.Resampling.LANCZOS,
        )
    buf = io.BytesIO()
    atlas_im.save(buf, format="PNG", compress_level=1)
    return buf.getvalue(), scale


def apply_builtin_skin(
    engine: se.SkinEngine,
    game_root: str,
    skin_id: str,
    *,
    sync_head: bool = True,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Apply a bundled author-made skin (full lossless atlas + optional 200x200 head) into the game."""
    manifest, tex_name, atlas_im, head_bytes = build_builtin_patched_atlas(
        game_root, engine.data_root, skin_id
    )
    pid = str(manifest["pid"])
    title = str(manifest.get("title") or skin_id)
    log(f"[作者自制] 正在合成高清图集：{title} (#{pid}, {atlas_im.width}x{atlas_im.height})...")

    tmp_dir = os.path.join(engine.data_root, "exports", "builtin_applied", _safe_skin_id(skin_id))
    os.makedirs(tmp_dir, exist_ok=True)
    tmp_png = os.path.join(tmp_dir, f"{tex_name}.png")
    atlas_im.save(tmp_png, format="PNG", compress_level=3)

    res = engine.apply_recolored_textures(
        game_root,
        pid,
        {tex_name: tmp_png},
        custom_head_png=(head_bytes if sync_head else None),
        source_label=title,
        extra_meta={"builtin_skin_id": skin_id, "builtin_title": title, "sync_head": bool(sync_head)},
        log=log,
    )
    engine.record_plan_entry(
        {
            "kind": "builtin_skin",
            "target_pid": pid,
            "skin_id": skin_id,
            "title": title,
            "sync_head": bool(sync_head),
        }
    )
    res["skin_id"] = skin_id
    res["title"] = title
    res["head_synced"] = bool(sync_head and head_bytes)
    return res
