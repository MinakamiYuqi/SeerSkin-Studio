"""FTRuntime SwfClipAsset animation extractor for 60FPS HTML5 Canvas real-time preview."""

from __future__ import annotations

import io
import math
import os
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageChops
import UnityPy

from . import atlas_parts as ap
from . import config_tables as ct
from . import game_env as ge
from . import yoo_manifest as ym

PET_PKG = "PetAnimPackage"
CONFIG_PKG = "ConfigPackage"
CONFIG_MONSTERS_ASSET = "Assets/Game/Configs/bytes/monsters.bytes"
PET_PREFAB_FMT = "Assets/Pets/%s.prefab"
SHARED_MAT_BUNDLE = "petanimpackage_share_assets_flashtools_resources_materials_generated.bundle"

SEQ_LABELS: Dict[str, str] = {
    "standby": "待机",
    "idle": "待机",
    "await": "待机",
    "attack": "物攻",
    "sa": "特攻",
    "cp": "属性",
    "hited": "受击",
    "hit": "受击",
    "transform": "变形",
    "transform1": "变形 1",
    "transform2": "变形 2",
    "hidemove": "隐藏/潜行",
    "kong": "空帧",
    "win": "胜利",
    "dead": "阵亡",
    "appear": "登场",
}

# Known FlashTools shared material path_id -> compact blend code
DEFAULT_MAT_BLEND: Dict[int, str] = {
    -8829651964785685189: "normal",
    5153968912407617786: "normal",
    5600891845394965287: "normal",
    -8568644747829339649: "add",
    3268775101824798928: "add",
    3865382328993057323: "add",
    1023332466469250313: "screen",
    8253945722365281607: "screen",
    4633647443067385665: "multiply",
    6149604684880814196: "multiply",
    -5825414419149354349: "lighten",
    6389445892409629393: "darken",
    4302686352228801527: "overlay",
    -6221287246330516382: "overlay",
    3693667136763282965: "hard-light",
    1208344322948866379: "hard-light",
    -1443089619299642038: "normal",
    7822116813309631363: "mask_incr",
    -6851080937741916819: "mask_decr",
}

_MAT_MAP_CACHE: Dict[str, Dict[int, str]] = {}
_FORM_PAIRS_CACHE: Dict[str, Tuple[float, Dict[str, List[Dict[str, str]]]]] = {}


def _get_dual_form_lookup(game_root: str) -> Dict[str, List[Dict[str, str]]]:
    """Build {pid_str: [{'pid': base, 'label': '变形前', 'name': ...}, {'pid': trans, 'label': '变形后', 'name': ...}]}."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {}
    try:
        _, cfg_mp, _, _, cfg_m = ym.load_package_manifest(norm, CONFIG_PKG)
        mtime = os.path.getmtime(cfg_mp)
        cached = _FORM_PAIRS_CACHE.get(norm)
        if cached and cached[0] == mtime:
            return cached[1]
        _, cfg_cdir = ym.package_dirs(norm, CONFIG_PKG)
        hit = cfg_m.find_asset(CONFIG_MONSTERS_ASSET)
        if not hit:
            return {}
        _, cfg_b = hit
        _, cfg_dp, _ = ym.bundle_cache_paths(cfg_cdir, cfg_b.fhash)
        if not os.path.isfile(cfg_dp):
            return {}
        with open(cfg_dp, "rb") as f:
            env = UnityPy.load(f.read())
        monsters: Dict[int, ct.MonsterEntry] = {}
        for obj in env.objects:
            if obj.type.name == "TextAsset":
                d = obj.read()
                if d.m_Name == "monsters":
                    monsters, _, _ = ct.parse_monsters_textasset_raw(obj.get_raw_data())
                    break
        lookup: Dict[str, List[Dict[str, str]]] = {}
        for pid, ent in monsters.items():
            if ent.transform and ent.transform != pid:
                b_s = str(pid)
                t_s = str(ent.transform)
                pair = [
                    {"pid": b_s, "label": "变形前", "name": ent.name},
                    {"pid": t_s, "label": "变形后", "name": f"{ent.name}（变形后）"},
                ]
                lookup[b_s] = pair
                lookup[t_s] = pair
        _FORM_PAIRS_CACHE[norm] = (mtime, lookup)
        return lookup
    except Exception:
        return {}


def _blend_from_mat_name(name: str) -> str:
    low = name.lower()
    if "incrmask" in low:
        return "mask_incr"
    if "decrmask" in low:
        return "mask_decr"
    if "_add" in low:
        return "add"
    if "_screen" in low:
        return "screen"
    if "_multiply" in low:
        return "multiply"
    if "_lighten" in low:
        return "lighten"
    if "_darken" in low:
        return "darken"
    if "_overlay" in low:
        return "overlay"
    if "_hardlight" in low:
        return "hard-light"
    return "normal"


def _load_material_blend_map(game_root: str, pet_m: ym.ParsedManifest, pet_cdir: str) -> Dict[int, str]:
    cached = _MAT_MAP_CACHE.get(game_root)
    if cached is not None:
        return cached
    mapping = dict(DEFAULT_MAT_BLEND)
    mb = pet_m.bundle_by_name.get(SHARED_MAT_BUNDLE)
    if mb:
        _, dp, _ = ym.bundle_cache_paths(pet_cdir, mb.fhash)
        if os.path.isfile(dp):
            try:
                env = UnityPy.load(dp)
                for obj in env.objects:
                    if obj.type.name == "Material":
                        m = obj.read()
                        mapping[int(obj.path_id)] = _blend_from_mat_name(str(m.m_Name))
            except Exception:
                pass
    _MAT_MAP_CACHE[game_root] = mapping
    return mapping


def _unpack_uv(val: int) -> Tuple[float, float]:
    return ((val >> 16) & 0xFFFF) / 65535.0, (val & 0xFFFF) / 65535.0


def _unpack_alpha_mul(mul_c0: int, mul_c1: int) -> float:
    # FlashTools packs R/G in c0 (hi16/lo16) and B/A in c1 (hi16/lo16), scale=512
    a = (mul_c1 & 0xFFFF) / 512.0
    return max(0.0, min(1.0, a))


def _locate_pet_bundle(game_root: str, pid: str) -> Tuple[str, ym.BundleRecord, ym.ParsedManifest, str]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise RuntimeError("游戏目录无效")
    pid_s = str(int(str(pid).strip()))
    _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
    _, pet_cdir = ym.package_dirs(norm, PET_PKG)
    hit = pet_m.find_asset(PET_PREFAB_FMT % pid_s)
    if hit:
        _, bundle = hit
    else:
        bundle = pet_m.bundle_by_name.get(f"pskilltimeline_spines_{pid_s}")
    if not bundle:
        raise RuntimeError(f"PetAnimPackage 中未找到精灵 #{pid_s}")
    _, dp, _ = ym.bundle_cache_paths(pet_cdir, bundle.fhash)
    if not os.path.isfile(dp):
        raise RuntimeError(f"本地未缓存精灵 #{pid_s} 的模型包，请先在游戏图鉴查看一次")
    return dp, bundle, pet_m, pet_cdir


def _load_texture_from_dep_bundles(
    pid_s: str, pet_m: ym.ParsedManifest, pet_cdir: str
) -> Tuple[Optional[Image.Image], int, int, str]:
    """Fallback for split-atlas pets (e.g. #13291 / #11400184): Texture2D lives in the shared
    `petanimpackage_share_assets_swf_<pid>.bundle` dependency rather than the owning ppets bundle."""
    candidates: List[ym.BundleRecord] = []
    try:
        rec = pet_m.find_asset_record(PET_PREFAB_FMT % pid_s)
        for bid in (rec.depend_ids if rec else []):
            if 0 <= bid < len(pet_m.bundles):
                b = pet_m.bundles[bid]
                if "share_assets_swf" in b.name.lower():
                    candidates.append(b)
    except Exception:
        pass
    for nm in (
        f"petanimpackage_share_assets_swf_{pid_s}.bundle",
        f"petanimpackage_share_assets_swf_{pid_s}",
    ):
        b = pet_m.bundle_by_name.get(nm)
        if b is not None and all(c.index != b.index for c in candidates):
            candidates.append(b)

    for b in candidates:
        _, dp, _ = ym.bundle_cache_paths(pet_cdir, b.fhash)
        if not os.path.isfile(dp):
            continue
        try:
            with open(dp, "rb") as f:
                env = UnityPy.load(f.read())
            for obj in env.objects:
                if obj.type.name == "Texture2D":
                    d = obj.read()
                    im = d.image.convert("RGBA")
                    if im.width > 0 and im.height > 0:
                        return im, im.width, im.height, str(d.m_Name)
        except Exception:
            continue
    return None, 0, 0, ""


def _probe_pet_video_meta(game_root: str, data_root: str, pid_s: str) -> Optional[Dict[str, Any]]:
    if not data_root:
        return None
    try:
        from . import skin_engine as se

        eng = se.SkinEngine(data_root)
        return eng.get_pet_video_info(game_root, pid_s)
    except Exception:
        return None


def extract_pet_animation_data(
    game_root: str, pid: str, data_root: str = ""
) -> Dict[str, Any]:
    """Extract compact animation data for Canvas (FTRuntime) or WebGL (Spine 4.0) playback + video meta."""
    pid_s = str(int(str(pid).strip()))
    dp, bundle, pet_m, pet_cdir = _locate_pet_bundle(game_root, pid_s)
    mat_map = _load_material_blend_map(game_root, pet_m, pet_cdir)
    form_lookup = _get_dual_form_lookup(game_root)
    forms = form_lookup.get(pid_s, [])
    video_info = _probe_pet_video_meta(game_root, data_root, pid_s)

    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())

    tex_w = tex_h = 0
    tex_name = ""
    has_spine = False
    clip_tree = None
    skel_raw: Optional[bytes] = None
    atlas_text = ""

    for obj in env.objects:
        t = obj.type.name
        if t == "Texture2D" and tex_w == 0:
            d = obj.read()
            tex_w, tex_h, tex_name = int(d.m_Width), int(d.m_Height), str(d.m_Name)
        elif t == "TextAsset":
            from . import sumo_studio as ss

            try:
                nm, raw_b = ss.extract_textasset_raw_bytes(obj)
            except Exception:
                continue
            nml = str(nm).lower()
            if nml.endswith(".skel") or "skel" in nml:
                has_spine = True
                if skel_raw is None:
                    skel_raw = raw_b
            elif nml.endswith(".atlas") or "atlas" in nml:
                has_spine = True
                if not atlas_text:
                    atlas_text = raw_b.decode("utf-8", errors="replace")
        elif t == "MonoBehaviour" and clip_tree is None:
            try:
                tr = obj.read_typetree()
                if isinstance(tr, dict) and "Sequences" in tr:
                    clip_tree = tr
            except Exception:
                pass

    if clip_tree is None:
        if has_spine and skel_raw and atlas_text:
            import base64
            from . import littlehero_studio as lhs

            pages, _ = lhs.parse_spine_atlas_regions(atlas_text)
            try:
                anim_names = lhs.list_spine4_animations(skel_raw)
            except Exception:
                anim_names = []
            anims_out = [
                {"name": a, "label": SEQ_LABELS.get(a.lower(), a)} for a in anim_names
            ]
            return {
                "pid": pid_s,
                "kind": "SPINE4",
                "supported": True,
                "forms": forms,
                "bundle_name": bundle.name,
                "fhash": bundle.fhash,
                "skel_b64": base64.b64encode(skel_raw).decode("ascii"),
                "atlas_text": atlas_text,
                "pages": [p["name"] for p in pages],
                "animations": anims_out,
                "video": video_info,
            }
        if has_spine:
            return {
                "pid": pid_s,
                "kind": "SPINE",
                "supported": False,
                "forms": forms,
                "video": video_info,
                "message": "该精灵为 Spine 骨骼动画格式，但缺少完整的 .skel / .atlas 数据。",
            }
        return {
            "pid": pid_s,
            "kind": "EMPTY",
            "supported": False,
            "forms": forms,
            "video": video_info,
            "message": "该精灵包中未检测到 FTRuntime 或 Spine 4.0 动画序列。",
        }

    if tex_w <= 0 or tex_h <= 0:
        _dep_im, _dw, _dh, _dn = _load_texture_from_dep_bundles(pid_s, pet_m, pet_cdir)
        if _dep_im is not None and _dw > 0 and _dh > 0:
            tex_w, tex_h, tex_name = _dw, _dh, _dn
    if tex_w <= 0 or tex_h <= 0:
        tex_w = tex_h = 2048

    return _build_ft_animation_payload(
        clip_tree,
        tex_w,
        tex_h,
        tex_name,
        mat_map,
        pid=str(pid),
        bundle_name=bundle.name,
        fhash=bundle.fhash,
        forms=forms,
        video_info=video_info,
    )


def _build_ft_animation_payload(
    clip_tree: Dict[str, Any],
    tex_w: int,
    tex_h: int,
    tex_name: str,
    mat_map: Dict[int, str],
    *,
    pid: str,
    bundle_name: str,
    fhash: str,
    forms: List[Dict[str, str]],
    video_info: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    fps = float(clip_tree.get("FrameRate") or 24.0)
    sequences_out: List[Dict[str, Any]] = []

    # Compute tight camera bounds primarily from standby (fallback to first sequence)
    b_minx, b_miny, b_maxx, b_maxy = 1e9, 1e9, -1e9, -1e9
    standby_bounds = [1e9, 1e9, -1e9, -1e9]

    for seq in clip_tree.get("Sequences") or []:
        sname = str(seq.get("Name") or "anim")
        label = SEQ_LABELS.get(sname.lower(), sname)
        is_standby = sname.lower() in ("standby", "idle")
        seq_bounds = [1e9, 1e9, -1e9, -1e9]
        frames_out: List[List[List[Any]]] = []
        hit_frames: List[int] = []
        has_end_label = False
        raw_frames = seq.get("Frames") or []

        for fi, fr in enumerate(raw_frames):
            lbs = [str(lb) for lb in (fr.get("Labels") or [])]
            if "action_hit" in lbs:
                hit_frames.append(fi)
            if fi == len(raw_frames) - 1 and "action_end" in lbs:
                has_end_label = True
            md = fr.get("MeshData") or {}
            verts = md.get("Vertices") or []
            uvs = md.get("UVs") or []
            muls = md.get("MulColors") or []
            submeshes = md.get("SubMeshes") or []
            mats = fr.get("Materials") or []

            # Build per-quad blend mode from SubMeshes + Materials
            quad_count = min(len(verts) // 4, len(uvs) // 2)
            quad_blends = ["normal"] * quad_count
            for sm_idx, sm in enumerate(submeshes):
                sv = int(sm.get("StartVertex", 0))
                ic = int(sm.get("IndexCount", 0))
                q_start = sv // 4
                q_end = min(quad_count, q_start + (ic // 6))
                blend = "normal"
                if sm_idx < len(mats):
                    mpid = int(mats[sm_idx].get("m_PathID", 0))
                    blend = mat_map.get(mpid, "normal")
                for qi in range(q_start, q_end):
                    quad_blends[qi] = blend

            f_quads: List[List[Any]] = []
            for q in range(quad_count):
                blend = quad_blends[q]
                # Skip mask stencil helper quads from normal draw if alpha=0
                v0 = verts[4 * q]
                v1 = verts[4 * q + 1]
                v3 = verts[4 * q + 3]
                v0x, v0y = float(v0["x"]), float(v0["y"])
                v1x, v1y = float(v1["x"]), float(v1["y"])
                v3x, v3y = float(v3["x"]), float(v3["y"])

                u0, uv_v0 = _unpack_uv(int(uvs[2 * q]))
                u1, uv_v1 = _unpack_uv(int(uvs[2 * q + 1]))
                sx = u0 * tex_w
                ex = u1 * tex_w
                # Unity V=0 is bottom -> PIL top is (1 - v) * h
                sy_top = (1.0 - uv_v1) * tex_h
                sy_bot = (1.0 - uv_v0) * tex_h
                sw = ex - sx
                sh = sy_bot - sy_top
                if abs(sw) < 0.5 or abs(sh) < 0.5:
                    continue

                alpha = 1.0
                if 2 * q + 1 < len(muls):
                    alpha = _unpack_alpha_mul(int(muls[2 * q]), int(muls[2 * q + 1]))
                if alpha <= 0.004 and blend not in ("mask_incr", "mask_decr"):
                    continue

                # Update camera bounds on visible non-mask quads
                if blend not in ("mask_incr", "mask_decr"):
                    v2x = v1x + v3x - v0x
                    v2y = v1y + v3y - v0y
                    xs = (v0x, v1x, v2x, v3x)
                    ys = (v0y, v1y, v2y, v3y)
                    b_minx = min(b_minx, *xs)
                    b_maxx = max(b_maxx, *xs)
                    b_miny = min(b_miny, *ys)
                    b_maxy = max(b_maxy, *ys)
                    seq_bounds[0] = min(seq_bounds[0], *xs)
                    seq_bounds[1] = min(seq_bounds[1], *ys)
                    seq_bounds[2] = max(seq_bounds[2], *xs)
                    seq_bounds[3] = max(seq_bounds[3], *ys)
                    if is_standby:
                        standby_bounds[0] = min(standby_bounds[0], *xs)
                        standby_bounds[1] = min(standby_bounds[1], *ys)
                        standby_bounds[2] = max(standby_bounds[2], *xs)
                        standby_bounds[3] = max(standby_bounds[3], *ys)

                f_quads.append(
                    [
                        round(v0x, 4),
                        round(v0y, 4),
                        round(v1x, 4),
                        round(v1y, 4),
                        round(v3x, 4),
                        round(v3y, 4),
                        round(sx, 2),
                        round(sy_top, 2),
                        round(sw, 2),
                        round(sh, 2),
                        round(alpha, 3),
                        blend,
                    ]
                )
            frames_out.append(f_quads)

        sequences_out.append(
            {
                "name": sname,
                "label": label,
                "frame_count": len(frames_out),
                "hit_frames": hit_frames,
                "has_end_label": has_end_label,
                "bounds": [round(v, 3) for v in seq_bounds] if seq_bounds[0] < seq_bounds[2] else None,
                "frames": frames_out,
            }
        )

    cam_bounds = standby_bounds if standby_bounds[0] < standby_bounds[2] else [b_minx, b_miny, b_maxx, b_maxy]
    if cam_bounds[0] >= cam_bounds[2]:
        cam_bounds = [-2.0, 0.0, 2.0, 4.0]

    return {
        "pid": str(pid),
        "kind": "FTRUNTIME",
        "supported": True,
        "forms": forms,
        "bundle_name": bundle_name,
        "fhash": fhash,
        "tex_name": tex_name,
        "tex_width": tex_w,
        "tex_height": tex_h,
        "fps": fps,
        "bounds": [round(v, 3) for v in cam_bounds],
        "sequences": sequences_out,
        "video": video_info,
    }


def extract_bundle_animation_data(
    bundle_path: str, game_root: str = ""
) -> Dict[str, Any]:
    """Extract FTRuntime SwfClipAsset animation data directly from any standalone .bundle file."""
    if not bundle_path or not os.path.isfile(bundle_path):
        raise RuntimeError(f"模型文件不存在：{bundle_path}")

    mat_map = dict(DEFAULT_MAT_BLEND)
    norm = ge.normalize_game_root(game_root) if game_root else None
    if norm:
        try:
            _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
            _, pet_cdir = ym.package_dirs(norm, PET_PKG)
            mat_map = _load_material_blend_map(norm, pet_m, pet_cdir)
        except Exception:
            pass

    with open(bundle_path, "rb") as f:
        env = UnityPy.load(f.read())

    tex_w = tex_h = 0
    tex_name = ""
    clip_tree = None
    for obj in env.objects:
        t = obj.type.name
        if t == "Texture2D" and tex_w == 0:
            d = obj.read()
            tex_w, tex_h, tex_name = int(d.m_Width), int(d.m_Height), str(d.m_Name)
        elif t == "MonoBehaviour" and clip_tree is None:
            try:
                tr = obj.read_typetree()
                if isinstance(tr, dict) and "Sequences" in tr:
                    clip_tree = tr
            except Exception:
                pass

    if clip_tree is None:
        return {
            "pid": os.path.splitext(os.path.basename(bundle_path))[0],
            "kind": "EMPTY",
            "supported": False,
            "forms": [],
            "video": None,
            "message": "该 .bundle 中未检测到 FTRuntime SwfClipAsset 动画序列。",
        }

    if tex_w <= 0 or tex_h <= 0:
        tex_w = tex_h = 2048

    bn = os.path.basename(bundle_path)
    return _build_ft_animation_payload(
        clip_tree,
        tex_w,
        tex_h,
        tex_name,
        mat_map,
        pid=os.path.splitext(bn)[0],
        bundle_name=bn,
        fhash="",
        forms=[],
        video_info=None,
    )


def render_bundle_atlas_png_bytes(
    bundle_path: str, max_dim: int = 2048
) -> Tuple[bytes, float]:
    """Read Texture2D from a local .bundle and return scaled PNG bytes + scale ratio."""
    if not bundle_path or not os.path.isfile(bundle_path):
        raise RuntimeError(f"模型文件不存在：{bundle_path}")
    atlas_im: Optional[Image.Image] = None
    with open(bundle_path, "rb") as f:
        env = UnityPy.load(f.read())
    for obj in env.objects:
        if obj.type.name == "Texture2D":
            atlas_im = obj.read().image.convert("RGBA")
            break
    if atlas_im is None:
        raise RuntimeError(f"模型包中未找到 Texture2D 图集：{os.path.basename(bundle_path)}")
    orig_w, orig_h = atlas_im.size
    scale = 1.0
    if max_dim and max(orig_w, orig_h) > max_dim:
        scale = max_dim / float(max(orig_w, orig_h))
        nw = max(1, int(round(orig_w * scale)))
        nh = max(1, int(round(orig_h * scale)))
        atlas_im = atlas_im.resize((nw, nh), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    atlas_im.save(buf, format="PNG", compress_level=3)
    return buf.getvalue(), scale


def render_pet_spine_tex_png(
    game_root: str,
    data_root: str,
    pid: str,
    page_name: str,
    mode: str = "live",
) -> Optional[bytes]:
    """Return PNG bytes for a specific Spine atlas page (with optional in-memory parts override)."""
    pid_s = str(int(str(pid).strip()))
    target_stem = os.path.splitext(os.path.basename(page_name))[0].lower()
    atlas_im: Optional[Image.Image] = None
    matched_tex_name = ""

    if mode == "parts" and data_root:
        meta = ap.load_pet_parts_status(data_root, pid_s)
        if meta and meta.get("base_atlases"):
            for tn, bp in meta["base_atlases"].items():
                if tn.lower() == target_stem and os.path.isfile(bp):
                    atlas_im = Image.open(bp).convert("RGBA")
                    matched_tex_name = tn
                    for p in meta.get("parts", []):
                        if p.get("tex_name") == matched_tex_name and p.get("modified"):
                            ap.apply_part_patch_to_atlas(atlas_im, p)
                    break

    if atlas_im is None:
        dp, _, _, _ = _locate_pet_bundle(game_root, pid_s)
        with open(dp, "rb") as f:
            env = UnityPy.load(f.read())
        for obj in env.objects:
            if obj.type.name == "Texture2D":
                d = obj.read()
                if str(d.m_Name).lower() == target_stem:
                    atlas_im = d.image.convert("RGBA")
                    break

    if atlas_im is None:
        return None
    buf = io.BytesIO()
    atlas_im.save(buf, format="PNG", compress_level=3)
    return buf.getvalue()


def render_pet_atlas_png_bytes(
    game_root: str,
    data_root: str,
    pid: str,
    mode: str = "live",
    max_dim: int = 2048,
) -> Tuple[bytes, float]:
    """Return PNG bytes of the pet's atlas for Canvas playback + scale ratio (out_w / orig_w).

    mode='live'  -> reads directly from game's current PetAnimPackage bundle.
    mode='parts' -> merges any modified workshop part PNGs in memory WITHOUT writing to the game!
    """
    atlas_im: Optional[Image.Image] = None

    if mode == "parts":
        meta = ap.load_pet_parts_status(data_root, pid)
        if meta and meta.get("base_atlases"):
            first_tex = next(iter(meta["base_atlases"].keys()))
            base_path = meta["base_atlases"][first_tex]
            if os.path.isfile(base_path):
                atlas_im = Image.open(base_path).convert("RGBA")
                for p in meta.get("parts", []):
                    if p.get("tex_name") != first_tex or not p.get("modified"):
                        continue
                    fp = p.get("file", "")
                    if not os.path.isfile(fp):
                        continue
                    x0, y0, x1, y1 = p["rect"]
                    tw, th = x1 - x0, y1 - y0
                    with Image.open(fp) as pim0:
                        pim = pim0.convert("RGBA")
                        if pim.size != (tw, th):
                            pim = pim.resize((tw, th), Image.Resampling.LANCZOS)
                    clear_box = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
                    atlas_im.paste(clear_box, (x0, y0))
                    atlas_im.paste(pim, (x0, y0), pim)

    if atlas_im is None:
        dp, _pb, ppet_m, ppet_cdir = _locate_pet_bundle(game_root, pid)
        with open(dp, "rb") as f:
            env = UnityPy.load(f.read())
        for obj in env.objects:
            if obj.type.name == "Texture2D":
                atlas_im = obj.read().image.convert("RGBA")
                break
        if atlas_im is None:
            atlas_im, _, _, _tn = _load_texture_from_dep_bundles(str(int(str(pid).strip())), ppet_m, ppet_cdir)

    if atlas_im is None:
        raise RuntimeError(f"未找到精灵 #{pid} 的 Texture2D 图集")

    orig_w, orig_h = atlas_im.size
    scale = 1.0
    if max_dim and max(orig_w, orig_h) > max_dim:
        scale = max_dim / float(max(orig_w, orig_h))
        nw = max(1, int(round(orig_w * scale)))
        nh = max(1, int(round(orig_h * scale)))
        atlas_im = atlas_im.resize((nw, nh), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    atlas_im.save(buf, format="PNG", compress_level=3)
    return buf.getvalue(), scale


def _composite_additive(
    canvas: Image.Image, patch: Image.Image, ox0: int, oy0: int, mode: str
) -> None:
    """Blend a transparent RGBA patch onto canvas using add/screen (premultiplied by patch alpha)."""
    pw, ph = patch.size
    if pw <= 0 or ph <= 0:
        return
    dst = canvas.crop((ox0, oy0, ox0 + pw, oy0 + ph))
    pr, pg, pb, pa = patch.split()
    # Premultiply patch RGB by its alpha so transparent pixels contribute 0
    pr = ImageChops.multiply(pr, pa)
    pg = ImageChops.multiply(pg, pa)
    pb = ImageChops.multiply(pb, pa)
    dr, dg, db, da = dst.split()
    if mode == "screen":
        nr = ImageChops.screen(dr, pr)
        ng = ImageChops.screen(dg, pg)
        nb = ImageChops.screen(db, pb)
    else:
        nr = ImageChops.add(dr, pr)
        ng = ImageChops.add(dg, pg)
        nb = ImageChops.add(db, pb)
    # Alpha union: a_out = a_dst + a_src * (1 - a_dst) ≈ lighter / screen
    na = ImageChops.screen(da, pa)
    canvas.paste(Image.merge("RGBA", (nr, ng, nb, na)), (ox0, oy0))


def render_pet_thumbnail_png(
    game_root: str, pid: str, size: int = 200
) -> Optional[bytes]:
    """Render a crisp single-frame (standby frame 0) thumbnail directly from a cached FTRuntime bundle.

    Only parses the single chosen frame rather than the entire clip so even large 8K atlases stay fast.
    Returns None when uncached, unsupported (non-FTRuntime), or empty.
    """
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return None
    try:
        pid_s = str(int(str(pid).strip()))
        dp, _, pet_m, pet_cdir = _locate_pet_bundle(norm, pid_s)
    except Exception:
        return None

    mat_map = _load_material_blend_map(norm, pet_m, pet_cdir)
    atlas_im: Optional[Image.Image] = None
    clip_tree = None
    tex_w = tex_h = 0

    try:
        with open(dp, "rb") as f:
            env = UnityPy.load(f.read())

        for obj in env.objects:
            t = obj.type.name
            if t == "Texture2D" and atlas_im is None:
                d = obj.read()
                atlas_im = d.image.convert("RGBA")
                tex_w, tex_h = atlas_im.size
            elif t == "MonoBehaviour" and clip_tree is None:
                try:
                    tr = obj.read_typetree()
                    if isinstance(tr, dict) and "Sequences" in tr:
                        clip_tree = tr
                except Exception:
                    pass
            if atlas_im is not None and clip_tree is not None:
                break

        if atlas_im is None:
            atlas_im, tex_w, tex_h, _tn = _load_texture_from_dep_bundles(pid_s, pet_m, pet_cdir)

        if atlas_im is None or clip_tree is None or tex_w <= 0 or tex_h <= 0:
            return None

        seqs = clip_tree.get("Sequences") or []
        if not seqs:
            return None

        # Prefer standby / idle / await sequence first, then fall back to the rest
        preferred = []
        others = []
        for s in seqs:
            nm = str(s.get("Name") or "").lower()
            if nm in ("standby", "idle", "await"):
                preferred.append(s)
            else:
                others.append(s)
        ordered_seqs = preferred + others

        quads: List[Tuple[float, float, float, float, float, float, float, float, float, float, float, str]] = []
        b_minx, b_miny, b_maxx, b_maxy = 1e9, 1e9, -1e9, -1e9

        for seq in ordered_seqs:
            frames = seq.get("Frames") or []
            for fr in frames[:12]:
                md = fr.get("MeshData") or {}
                verts = md.get("Vertices") or []
                uvs = md.get("UVs") or []
                muls = md.get("MulColors") or []
                submeshes = md.get("SubMeshes") or []
                mats = fr.get("Materials") or []

                quad_count = min(len(verts) // 4, len(uvs) // 2)
                if quad_count <= 0:
                    continue
                quad_blends = ["normal"] * quad_count
                for sm_idx, sm in enumerate(submeshes):
                    sv = int(sm.get("StartVertex", 0))
                    ic = int(sm.get("IndexCount", 0))
                    q_start = sv // 4
                    q_end = min(quad_count, q_start + (ic // 6))
                    blend = "normal"
                    if sm_idx < len(mats):
                        mpid = int(mats[sm_idx].get("m_PathID", 0))
                        blend = mat_map.get(mpid, "normal")
                    for qi in range(q_start, q_end):
                        quad_blends[qi] = blend

                cand_quads = []
                c_minx, c_miny, c_maxx, c_maxy = 1e9, 1e9, -1e9, -1e9
                for q in range(quad_count):
                    blend = quad_blends[q]
                    if blend in ("mask_incr", "mask_decr"):
                        continue
                    v0 = verts[4 * q]
                    v1 = verts[4 * q + 1]
                    v3 = verts[4 * q + 3]
                    v0x, v0y = float(v0["x"]), float(v0["y"])
                    v1x, v1y = float(v1["x"]), float(v1["y"])
                    v3x, v3y = float(v3["x"]), float(v3["y"])

                    u0, uv_v0 = _unpack_uv(int(uvs[2 * q]))
                    u1, uv_v1 = _unpack_uv(int(uvs[2 * q + 1]))
                    sx = u0 * tex_w
                    ex = u1 * tex_w
                    sy_top = (1.0 - uv_v1) * tex_h
                    sy_bot = (1.0 - uv_v0) * tex_h
                    sw = ex - sx
                    sh = sy_bot - sy_top
                    if abs(sw) < 0.5 or abs(sh) < 0.5:
                        continue

                    alpha = 1.0
                    if 2 * q + 1 < len(muls):
                        alpha = _unpack_alpha_mul(int(muls[2 * q]), int(muls[2 * q + 1]))
                    if alpha <= 0.004:
                        continue

                    v2x = v1x + v3x - v0x
                    v2y = v1y + v3y - v0y
                    c_minx = min(c_minx, v0x, v1x, v2x, v3x)
                    c_maxx = max(c_maxx, v0x, v1x, v2x, v3x)
                    c_miny = min(c_miny, v0y, v1y, v2y, v3y)
                    c_maxy = max(c_maxy, v0y, v1y, v2y, v3y)
                    cand_quads.append((v0x, v0y, v1x, v1y, v3x, v3y, sx, sy_top, sw, sh, alpha, blend))

                if cand_quads and c_minx < c_maxx and c_miny < c_maxy:
                    quads = cand_quads
                    b_minx, b_miny, b_maxx, b_maxy = c_minx, c_miny, c_maxx, c_maxy
                    break
            if quads:
                break

        if not quads:
            return None

        bw = max(0.5, b_maxx - b_minx)
        bh = max(0.5, b_maxy - b_miny)
        cx = (b_minx + b_maxx) * 0.5
        cy = (b_miny + b_maxy) * 0.5
        scale = min((size * 0.86) / bw, (size * 0.86) / bh)
        cam_x = size * 0.5 - cx * scale
        cam_y = size * 0.5 + cy * scale

        canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))

        for (v0x, v0y, v1x, v1y, v3x, v3y, sx, sy_top, sw, sh, alpha, blend) in quads:
            rx = sx if sw >= 0 else sx + sw
            ry = sy_top if sh >= 0 else sy_top + sh
            rw = abs(sw)
            rh = abs(sh)
            if rw < 0.2 or rh < 0.2:
                continue

            x0_i = max(0, int(math.floor(rx)))
            y0_i = max(0, int(math.floor(ry)))
            x1_i = min(tex_w, int(math.ceil(rx + rw)))
            y1_i = min(tex_h, int(math.ceil(ry + rh)))
            if x1_i <= x0_i or y1_i <= y0_i:
                continue

            tile = atlas_im.crop((x0_i, y0_i, x1_i, y1_i))
            if tile.width < 1 or tile.height < 1:
                continue

            # Exact same affine mapping as index.html:drawAnimFrame
            a = (v1x - v0x) / sw
            b = -(v1y - v0y) / sw
            c = (v0x - v3x) / sh
            d = -(v0y - v3y) / sh
            e = v3x
            f = -v3y
            if sw < 0:
                e += a * sw
                f += b * sw
            if sh < 0:
                e += c * sh
                f += d * sh

            dx = rx - x0_i
            dy = ry - y0_i
            A = a * scale
            B = b * scale
            C = c * scale
            D = d * scale
            E = e * scale + cam_x - (A * dx + C * dy)
            F = f * scale + cam_y - (B * dx + D * dy)

            det = A * D - B * C
            if abs(det) < 1e-10:
                continue

            tw, th = float(tile.width), float(tile.height)
            pts = (
                (E, F),
                (A * tw + E, B * tw + F),
                (C * th + E, D * th + F),
                (A * tw + C * th + E, B * tw + D * th + F),
            )
            ox0 = max(0, int(math.floor(min(p[0] for p in pts))) - 2)
            oy0 = max(0, int(math.floor(min(p[1] for p in pts))) - 2)
            ox1 = min(size, int(math.ceil(max(p[0] for p in pts))) + 2)
            oy1 = min(size, int(math.ceil(max(p[1] for p in pts))) + 2)
            ow = ox1 - ox0
            oh = oy1 - oy0
            if ow <= 0 or oh <= 0:
                continue

            inv_det = 1.0 / det
            ia = D * inv_det
            ic = -C * inv_det
            ib = -B * inv_det
            id_ = A * inv_det
            tx = ox0 - E
            ty = oy0 - F
            ie_sub = ia * tx + ic * ty
            if_sub = ib * tx + id_ * ty

            warped = tile.transform(
                (ow, oh),
                Image.Transform.AFFINE,
                (ia, ic, ie_sub, ib, id_, if_sub),
                resample=Image.Resampling.BILINEAR,
            )
            if alpha < 0.999:
                r, g, bl, al = warped.split()
                al = al.point(lambda px, k=alpha: int(round(px * k)))
                warped = Image.merge("RGBA", (r, g, bl, al))

            if blend in ("add", "screen"):
                _composite_additive(canvas, warped, ox0, oy0, blend)
            else:
                canvas.alpha_composite(warped, (ox0, oy0))

        if canvas.getbbox() is None:
            return None
        buf = io.BytesIO()
        canvas.save(buf, format="PNG", compress_level=4)
        return buf.getvalue()
    finally:
        atlas_im = None
        clip_tree = None
