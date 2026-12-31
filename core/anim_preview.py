"""FTRuntime SwfClipAsset animation extractor for 60FPS HTML5 Canvas real-time preview."""

from __future__ import annotations

import base64
from collections import OrderedDict
from datetime import datetime
import io
import json
import math
import os
import re
import zipfile
from typing import Any, Dict, List, Optional, Sequence, Tuple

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
    "add1": "追击 1",
    "add2": "追击 2",
    "add3": "追击 3",
}

# Known FlashTools shared material path_id -> (blend, mask_ref)
DEFAULT_MAT_META: Dict[int, Tuple[str, int]] = {
    -8829651964785685189: ("normal", 0),
    5153968912407617786: ("normal", 1),
    5600891845394965287: ("normal", 2),
    -8568644747829339649: ("add", 0),
    3268775101824798928: ("add", 1),
    3865382328993057323: ("add", 2),
    1023332466469250313: ("screen", 0),
    8253945722365281607: ("screen", 1),
    4633647443067385665: ("multiply", 0),
    6149604684880814196: ("multiply", 1),
    -5825414419149354349: ("lighten", 0),
    6389445892409629393: ("darken", 0),
    4302686352228801527: ("overlay", 0),
    -6221287246330516382: ("overlay", 1),
    3693667136763282965: ("hard-light", 0),
    1208344322948866379: ("hard-light", 1),
    -1443089619299642038: ("subtract", 0),
    7822116813309631363: ("mask_incr", 0),
    -6851080937741916819: ("mask_decr", 0),
}
DEFAULT_MAT_BLEND: Dict[int, str] = {k: v[0] for k, v in DEFAULT_MAT_META.items()}

_MAT_MAP_CACHE: Dict[str, Dict[int, str]] = {}
_MAT_META_CACHE: Dict[str, Dict[int, Tuple[str, int]]] = {}
_FORM_PAIRS_CACHE: Dict[str, Tuple[float, Dict[str, List[Dict[str, str]]]]] = {}
_ATLAS_PNG_CACHE: "OrderedDict[Tuple[Any, ...], Tuple[bytes, float]]" = OrderedDict()
_ATLAS_PNG_CACHE_MAX = 4


def _atlas_cache_get(key: Tuple[Any, ...]) -> Optional[Tuple[bytes, float]]:
    hit = _ATLAS_PNG_CACHE.get(key)
    if hit is not None:
        _ATLAS_PNG_CACHE.move_to_end(key)
    return hit


def _atlas_cache_put(key: Tuple[Any, ...], val: Tuple[bytes, float]) -> None:
    _ATLAS_PNG_CACHE[key] = val
    _ATLAS_PNG_CACHE.move_to_end(key)
    while len(_ATLAS_PNG_CACHE) > _ATLAS_PNG_CACHE_MAX:
        _ATLAS_PNG_CACHE.popitem(last=False)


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
    if "_subtract" in low:
        return "subtract"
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


def _blend_and_mask_from_mat_name(name: str) -> Tuple[str, int]:
    blend = _blend_from_mat_name(name)
    mask_ref = 0
    low = name.lower()
    if "masked" in low:
        m = re.search(r"_(\d+)$", low)
        if m:
            mask_ref = max(0, min(8, int(m.group(1))))
        else:
            mask_ref = 1
    return blend, mask_ref


def _load_material_meta_map(
    game_root: str, pet_m: ym.ParsedManifest, pet_cdir: str
) -> Dict[int, Tuple[str, int]]:
    cached = _MAT_META_CACHE.get(game_root)
    if cached is not None:
        return cached
    mapping = dict(DEFAULT_MAT_META)
    mb = pet_m.bundle_by_name.get(SHARED_MAT_BUNDLE)
    if mb:
        _, dp, _ = ym.bundle_cache_paths(pet_cdir, mb.fhash)
        if os.path.isfile(dp):
            try:
                env = UnityPy.load(dp)
                for obj in env.objects:
                    if obj.type.name == "Material":
                        m = obj.read()
                        mapping[int(obj.path_id)] = _blend_and_mask_from_mat_name(str(m.m_Name))
            except Exception:
                pass
    _MAT_META_CACHE[game_root] = mapping
    _MAT_MAP_CACHE[game_root] = {k: v[0] for k, v in mapping.items()}
    return mapping


def _load_material_blend_map(game_root: str, pet_m: ym.ParsedManifest, pet_cdir: str) -> Dict[int, str]:
    cached = _MAT_MAP_CACHE.get(game_root)
    if cached is not None:
        return cached
    meta = _load_material_meta_map(game_root, pet_m, pet_cdir)
    return {k: v[0] for k, v in meta.items()}


def _unpack_uv(val: int) -> Tuple[float, float]:
    return ((val >> 16) & 0xFFFF) / 65535.0, (val & 0xFFFF) / 65535.0


def _unpack_alpha_mul(mul_c0: int, mul_c1: int) -> float:
    # FlashTools packs R/G in c0 (hi16/lo16) and B/A in c1 (hi16/lo16), scale=512
    a = (mul_c1 & 0xFFFF) / 512.0
    return max(0.0, min(1.0, a))


def _unpack_color_mul(mul_c0: int, mul_c1: int) -> Tuple[float, float, float, float]:
    r = max(0.0, min(2.0, ((mul_c0 >> 16) & 0xFFFF) / 512.0))
    g = max(0.0, min(2.0, (mul_c0 & 0xFFFF) / 512.0))
    b = max(0.0, min(2.0, ((mul_c1 >> 16) & 0xFFFF) / 512.0))
    a = max(0.0, min(1.0, (mul_c1 & 0xFFFF) / 512.0))
    return r, g, b, a


def _unpack_s16(v: int) -> int:
    v &= 0xFFFF
    return v - 65536 if v >= 32768 else v


def _unpack_color_add(add_c0: int, add_c1: int) -> Tuple[float, float, float]:
    if add_c0 == 0 and add_c1 == 0:
        return 0.0, 0.0, 0.0
    r = max(-1.0, min(1.0, _unpack_s16(add_c0 >> 16) / 512.0))
    g = max(-1.0, min(1.0, _unpack_s16(add_c0) / 512.0))
    b = max(-1.0, min(1.0, _unpack_s16(add_c1 >> 16) / 512.0))
    return r, g, b


def _locate_pet_bundle(game_root: str, pid: str) -> Tuple[str, ym.BundleRecord, ym.ParsedManifest, str]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise RuntimeError("游戏目录无效")
    pid_s = str(int(str(pid).strip()))
    _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
    _, pet_cdir = ym.package_dirs(norm, PET_PKG)
    eff_pid = pid_s
    hit = pet_m.find_asset(PET_PREFAB_FMT % eff_pid)
    if hit:
        _, bundle = hit
    else:
        bundle = pet_m.bundle_by_name.get(f"pskilltimeline_spines_{eff_pid}")
    if not bundle:
        # Auto-follow monsters.bytes real_id for classic/reused skins (e.g. #1400847 -> #3403, #1400840 -> #1400812)
        try:
            from . import skill_fx_studio as _sfx

            model_pid = _sfx._resolve_pet_model_pid(norm, pid_s, pet_m)
            if model_pid and model_pid != pid_s:
                eff_pid = model_pid
                hit2 = pet_m.find_asset(PET_PREFAB_FMT % eff_pid)
                if hit2:
                    _, bundle = hit2
                else:
                    bundle = pet_m.bundle_by_name.get(f"pskilltimeline_spines_{eff_pid}")
        except Exception:
            pass
    if not bundle:
        raise RuntimeError(f"PetAnimPackage 中未找到精灵 #{pid_s}")
    _, dp, _ = ym.bundle_cache_paths(pet_cdir, bundle.fhash)
    if not os.path.isfile(dp):
        if eff_pid != pid_s:
            raise RuntimeError(f"本地未缓存精灵 #{pid_s}（复用模型 #{eff_pid}）的模型包，请先在游戏图鉴查看一次")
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
    game_root: str, pid: str, data_root: str = "", *, use_official_backup: bool = False
) -> Dict[str, Any]:
    """Extract compact animation data for Canvas (FTRuntime) or WebGL (Spine 4.0) playback + video meta."""
    pid_s = str(int(str(pid).strip()))
    dp, bundle, pet_m, pet_cdir = _locate_pet_bundle(game_root, pid_s)
    is_official_backup = False
    if use_official_backup and data_root:
        try:
            from . import skill_fx_studio as _sfx

            st = _sfx.load_skill_fx_state(data_root)
            orig = (st.get("orig_bundles") or {}).get(f"{PET_PKG}:{bundle.name}") or (
                st.get("orig_bundles") or {}
            ).get(f"{PET_PKG}:ppets_{pid_s}")
            if orig and orig.get("orig_fhash"):
                _, orig_dp, _ = ym.bundle_cache_paths(pet_cdir, orig["orig_fhash"])
                if os.path.isfile(orig_dp):
                    dp = orig_dp
                    is_official_backup = True
        except Exception:
            pass
    mat_meta_map = _load_material_meta_map(game_root, pet_m, pet_cdir)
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

            # Auto-discover companion Spine bundles (e.g. `pskilltimeline_spines_1400901_base` for Shenliu's 3-starter summons!)
            companions: List[Dict[str, Any]] = []
            comp_prefix = f"{bundle.name}_"
            for cb in sorted(pet_m.bundles, key=lambda x: x.name):
                if not cb.name.startswith(comp_prefix):
                    continue
                _, cdp, _ = ym.bundle_cache_paths(pet_cdir, cb.fhash)
                if not os.path.isfile(cdp):
                    continue
                try:
                    with open(cdp, "rb") as cf:
                        cenv = UnityPy.load(cf.read())
                    c_skel: Optional[bytes] = None
                    c_atlas = ""
                    for co in cenv.objects:
                        if co.type.name == "TextAsset":
                            from . import sumo_studio as _ss
                            try:
                                cnm, craw = _ss.extract_textasset_raw_bytes(co)
                            except Exception:
                                continue
                            cnml = str(cnm).lower()
                            if (cnml.endswith(".skel") or "skel" in cnml) and c_skel is None:
                                c_skel = craw
                            elif (cnml.endswith(".atlas") or "atlas" in cnml) and not c_atlas:
                                c_atlas = craw.decode("utf-8", errors="replace")
                    if c_skel and c_atlas:
                        cpages, _ = lhs.parse_spine_atlas_regions(c_atlas)
                        try:
                            canims = lhs.list_spine4_animations(c_skel)
                        except Exception:
                            canims = []
                        cid = cb.name[len(comp_prefix) :]
                        companions.append(
                            {
                                "id": cid,
                                "bundle_name": cb.name,
                                "fhash": cb.fhash,
                                "skel_b64": base64.b64encode(c_skel).decode("ascii"),
                                "atlas_text": c_atlas,
                                "pages": [p["name"] for p in cpages],
                                "animations": canims,
                            }
                        )
                except Exception:
                    pass

            # Build unified animation list: combine main skeleton animations with companion summon combos!
            main_set = set(anim_names)
            idle_fallback = (
                "await" if "await" in main_set else ("standby" if "standby" in main_set else ("idle" if "idle" in main_set else ""))
            )
            attack_main = "attack" if "attack" in main_set else (anim_names[0] if anim_names else "")

            anims_out: List[Dict[str, Any]] = []
            handled_main: set = set()

            # 1) Put idle & appear first
            for a in ("await", "standby", "idle", "appear"):
                if a in main_set and a not in handled_main:
                    anims_out.append({"name": a, "main_anim": a, "label": SEQ_LABELS.get(a.lower(), a)})
                    handled_main.add(a)

            # 2) Companion combo skills (e.g. Shenliu 1400901_base: attack1=烈焰猩猩, sa1=鲁斯王, cp1=布布花)
            combo_entries: List[Dict[str, Any]] = []
            for comp in companions:
                cid = comp["id"]
                atlas_up = comp["atlas_text"]
                has_starters = ("BBH_" in atlas_up) and ("LS_" in atlas_up) and ("XX_" in atlas_up)
                for ca in comp["animations"]:
                    cal = ca.lower()
                    if cal.startswith("attack"):
                        lbl = "物攻 · 召唤鲁斯王" if has_starters else f"物攻 · 伴生演出 ({ca})"
                        m_anim = attack_main
                        order = 10
                    elif cal.startswith("sa"):
                        lbl = "特攻 · 召唤魔焰猩猩" if has_starters else f"特攻 · 伴生演出 ({ca})"
                        m_anim = "sa" if "sa" in main_set else attack_main
                        order = 20
                    elif cal.startswith("cp"):
                        lbl = "属性 · 召唤丽莎布布" if has_starters else f"属性 · 伴生演出 ({ca})"
                        m_anim = "cp" if "cp" in main_set else attack_main
                        order = 30
                    else:
                        lbl = f"{SEQ_LABELS.get(cal, ca)} · 伴生 ({cid})"
                        m_anim = idle_fallback or attack_main
                        order = 40
                    combo_entries.append(
                        {
                            "_order": order,
                            "name": f"{m_anim}+{ca}" if m_anim else ca,
                            "main_anim": m_anim,
                            "main_after": idle_fallback if (idle_fallback and m_anim != idle_fallback) else "",
                            "companion_id": cid,
                            "companion_anim": ca,
                            "label": lbl,
                        }
                    )
            combo_entries.sort(key=lambda x: x["_order"])
            for ce in combo_entries:
                ce.pop("_order", None)
                anims_out.append(ce)

            # 3) Remaining main-skeleton-only animations
            for a in anim_names:
                if a in handled_main:
                    continue
                lbl = SEQ_LABELS.get(a.lower(), a)
                if combo_entries and a.lower() == "attack":
                    lbl = "物攻 (仅本体)"
                anims_out.append({"name": a, "main_anim": a, "label": lbl})
                handled_main.add(a)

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
                "companion_spines": companions,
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

    res = _build_ft_animation_payload(
        clip_tree,
        tex_w,
        tex_h,
        tex_name,
        mat_meta_map,
        pid=str(pid),
        bundle_name=bundle.name,
        fhash=bundle.fhash,
        forms=forms,
        video_info=video_info,
    )
    res["is_official_backup"] = is_official_backup
    return res


def _build_ft_animation_payload(
    clip_tree: Dict[str, Any],
    tex_w: int,
    tex_h: int,
    tex_name: str,
    mat_meta_map: Dict[int, Any],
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
        sl = sname.lower()
        if sl in SEQ_LABELS:
            label = SEQ_LABELS[sl]
        elif sl.startswith("moves_"):
            label = f"第五/专属技 ({sname})"
        else:
            label = sname
        is_standby = sname.lower() in ("standby", "idle")
        seq_bounds = [1e9, 1e9, -1e9, -1e9]
        frames_out: List[List[List[Any]]] = []
        hit_frames: List[int] = []
        video_events: List[Dict[str, Any]] = []
        has_end_label = False
        raw_frames = seq.get("Frames") or []

        for fi, fr in enumerate(raw_frames):
            lbs = [str(lb) for lb in (fr.get("Labels") or [])]
            if "action_hit" in lbs:
                hit_frames.append(fi)
            for lb in lbs:
                if lb.startswith("event_video_"):
                    video_events.append({"frame": fi, "name": lb[len("event_video_") :]})
            if fi == len(raw_frames) - 1 and "action_end" in lbs:
                has_end_label = True
            md = fr.get("MeshData") or {}
            verts = md.get("Vertices") or []
            uvs = md.get("UVs") or []
            muls = md.get("MulColors") or []
            adds = md.get("AddColors") or []
            submeshes = md.get("SubMeshes") or []
            mats = fr.get("Materials") or []

            # Build per-quad (blend, mask_ref) from SubMeshes + Materials
            quad_count = min(len(verts) // 4, len(uvs) // 2)
            quad_blends = ["normal"] * quad_count
            quad_masks = [0] * quad_count
            for sm_idx, sm in enumerate(submeshes):
                sv = int(sm.get("StartVertex", 0))
                ic = int(sm.get("IndexCount", 0))
                q_start = sv // 4
                q_end = min(quad_count, q_start + (ic // 6))
                blend = "normal"
                mask_ref = 0
                if sm_idx < len(mats):
                    mpid = int(mats[sm_idx].get("m_PathID", 0))
                    mm = mat_meta_map.get(mpid, ("normal", 0))
                    if isinstance(mm, tuple):
                        blend, mask_ref = mm[0], int(mm[1])
                    else:
                        blend, mask_ref = str(mm), 0
                for qi in range(q_start, q_end):
                    quad_blends[qi] = blend
                    quad_masks[qi] = mask_ref

            f_quads: List[List[Any]] = []
            for q in range(quad_count):
                blend = quad_blends[q]
                mask_ref = quad_masks[q]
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

                mr, mg, mb, alpha = 1.0, 1.0, 1.0, 1.0
                if 2 * q + 1 < len(muls):
                    mr, mg, mb, alpha = _unpack_color_mul(int(muls[2 * q]), int(muls[2 * q + 1]))
                if alpha <= 0.004 and blend not in ("mask_incr", "mask_decr"):
                    continue

                ar, ag, ab = 0.0, 0.0, 0.0
                if 2 * q + 1 < len(adds):
                    ar, ag, ab = _unpack_color_add(int(adds[2 * q]), int(adds[2 * q + 1]))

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

                q_item: List[Any] = [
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
                has_cx = (
                    abs(mr - 1.0) > 0.006
                    or abs(mg - 1.0) > 0.006
                    or abs(mb - 1.0) > 0.006
                    or abs(ar) > 0.006
                    or abs(ag) > 0.006
                    or abs(ab) > 0.006
                )
                if mask_ref > 0 or has_cx:
                    q_item.append(mask_ref)
                    if has_cx:
                        q_item.append([
                            round(mr, 3),
                            round(mg, 3),
                            round(mb, 3),
                            round(ar, 3),
                            round(ag, 3),
                            round(ab, 3),
                        ])
                f_quads.append(q_item)
            frames_out.append(f_quads)

        sequences_out.append(
            {
                "name": sname,
                "label": label,
                "frame_count": len(frames_out),
                "hit_frames": hit_frames,
                "video_events": video_events,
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

    mat_meta_map = dict(DEFAULT_MAT_META)
    norm = ge.normalize_game_root(game_root) if game_root else None
    if norm:
        try:
            _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
            _, pet_cdir = ym.package_dirs(norm, PET_PKG)
            mat_meta_map = _load_material_meta_map(norm, pet_m, pet_cdir)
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
        mat_meta_map,
        pid=os.path.splitext(bn)[0],
        bundle_name=bn,
        fhash="",
        forms=[],
        video_info=None,
    )


def render_bundle_atlas_png_bytes(
    bundle_path: str, max_dim: int = 0
) -> Tuple[bytes, float]:
    """Read Texture2D from a local .bundle and return lossless native-res (or max_dim-capped) PNG bytes + scale."""
    if not bundle_path or not os.path.isfile(bundle_path):
        raise RuntimeError(f"模型文件不存在：{bundle_path}")
    try:
        mtime = os.path.getmtime(bundle_path)
    except OSError:
        mtime = 0.0
    ckey = ("bundle", os.path.abspath(bundle_path), int(max_dim or 0), mtime)
    hit = _atlas_cache_get(ckey)
    if hit is not None:
        return hit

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
    atlas_im.save(buf, format="PNG", compress_level=1)
    res = (buf.getvalue(), scale)
    _atlas_cache_put(ckey, res)
    return res


def render_pet_spine_tex_png(
    game_root: str,
    data_root: str,
    pid: str,
    page_name: str,
    mode: str = "live",
    bundle_override: str = "",
) -> Optional[bytes]:
    """Return PNG bytes for a specific Spine atlas page (supports companion Spine bundles & in-memory parts override)."""
    pid_s = str(int(str(pid).strip()))
    target_stem = os.path.splitext(os.path.basename(page_name))[0].lower()
    atlas_im: Optional[Image.Image] = None
    matched_tex_name = ""
    b_ov = str(bundle_override or "").strip()

    if not b_ov and mode == "parts" and data_root:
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
        if b_ov:
            norm = ge.normalize_game_root(game_root)
            if not norm or not b_ov.startswith(f"pskilltimeline_spines_{pid_s}_"):
                return None
            _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
            _, pet_cdir = ym.package_dirs(norm, PET_PKG)
            cb = pet_m.bundle_by_name.get(b_ov)
            if not cb:
                return None
            _, dp, _ = ym.bundle_cache_paths(pet_cdir, cb.fhash)
            if not os.path.isfile(dp):
                return None
        else:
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
    atlas_im.save(buf, format="PNG", compress_level=1)
    return buf.getvalue()


def render_pet_atlas_png_bytes(
    game_root: str,
    data_root: str,
    pid: str,
    mode: str = "live",
    max_dim: int = 0,
) -> Tuple[bytes, float]:
    """Return PNG bytes of the pet's atlas for WebGL/Canvas playback + scale ratio (out_w / orig_w).

    max_dim=0 (default) returns native full-resolution 4K/8K texture with zero downscaling.
    mode='live'  -> reads directly from game's current PetAnimPackage bundle.
    mode='parts' -> merges any modified workshop part PNGs in memory WITHOUT writing to the game!
    """
    atlas_im: Optional[Image.Image] = None
    ckey: Optional[Tuple[Any, ...]] = None

    if mode != "parts":
        dp, _pb, ppet_m, ppet_cdir = _locate_pet_bundle(game_root, pid)
        try:
            mtime = os.path.getmtime(dp)
        except OSError:
            mtime = 0.0
        ckey = ("pet_live", os.path.abspath(dp), int(max_dim or 0), mtime)
        hit = _atlas_cache_get(ckey)
        if hit is not None:
            return hit
        with open(dp, "rb") as f:
            env = UnityPy.load(f.read())
        for obj in env.objects:
            if obj.type.name == "Texture2D":
                atlas_im = obj.read().image.convert("RGBA")
                break
        if atlas_im is None:
            atlas_im, _, _, _tn = _load_texture_from_dep_bundles(str(int(str(pid).strip())), ppet_m, ppet_cdir)
    else:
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
    atlas_im.save(buf, format="PNG", compress_level=1)
    res = (buf.getvalue(), scale)
    if ckey is not None:
        _atlas_cache_put(ckey, res)
    return res


_BLEND_LUTS: Dict[str, bytes] = {}


def _get_blend_lut(mode: str) -> Optional[bytes]:
    """Build 256x256 uint8 LUT indexed by (dst << 8) | src for Flash blend modes."""
    lut = _BLEND_LUTS.get(mode)
    if lut is not None:
        return lut
    if mode not in ("overlay", "hard-light", "multiply", "darken", "lighten", "subtract", "screen"):
        return None
    buf = bytearray(65536)
    for d in range(256):
        df = d / 255.0
        base = d << 8
        for s in range(256):
            sf = s / 255.0
            if mode == "overlay":
                out = (2.0 * df * sf) if df < 0.5 else (1.0 - 2.0 * (1.0 - df) * (1.0 - sf))
            elif mode == "hard-light":
                out = (2.0 * sf * df) if sf < 0.5 else (1.0 - 2.0 * (1.0 - sf) * (1.0 - df))
            elif mode == "multiply":
                out = df * sf
            elif mode == "darken":
                out = df if df < sf else sf
            elif mode == "lighten":
                out = df if df > sf else sf
            elif mode == "subtract":
                out = df - sf
                if out < 0.0:
                    out = 0.0
            else:  # screen
                out = 1.0 - (1.0 - df) * (1.0 - sf)
            v = int(out * 255.0 + 0.5)
            buf[base | s] = 0 if v < 0 else (255 if v > 255 else v)
    lut = bytes(buf)
    _BLEND_LUTS[mode] = lut
    return lut


def _composite_blend(
    canvas: Image.Image, patch: Image.Image, ox0: int, oy0: int, mode: str
) -> None:
    """Blend a transparent RGBA patch onto canvas using Flash/Porter-Duff blend modes."""
    pw, ph = patch.size
    if pw <= 0 or ph <= 0:
        return
    m = str(mode or "normal").lower()
    if m == "normal":
        canvas.alpha_composite(patch, (ox0, oy0))
        return
    if m in ("add", "screen"):
        _composite_additive(canvas, patch, ox0, oy0, m)
        return
    lut = _get_blend_lut(m)
    if lut is None:
        canvas.alpha_composite(patch, (ox0, oy0))
        return

    # Tightly crop to non-zero alpha region of patch for speed
    bb = patch.getbbox()
    if not bb:
        return
    bx0, by0, bx1, by1 = bb
    # Clamp to canvas bounds
    cw, ch = canvas.size
    dx0 = max(0, ox0 + bx0)
    dy0 = max(0, oy0 + by0)
    dx1 = min(cw, ox0 + bx1)
    dy1 = min(ch, oy0 + by1)
    if dx1 <= dx0 or dy1 <= dy0:
        return
    sx0 = dx0 - ox0
    sy0 = dy0 - oy0
    sx1 = dx1 - ox0
    sy1 = dy1 - oy0

    dst_sub = canvas.crop((dx0, dy0, dx1, dy1))
    src_sub = patch.crop((sx0, sy0, sx1, sy1))
    db = bytearray(dst_sub.tobytes("raw", "RGBA"))
    sb = src_sub.tobytes("raw", "RGBA")
    n = len(db)
    for i in range(0, n, 4):
        sa = sb[i + 3]
        if sa == 0:
            continue
        da = db[i + 3]
        sr = sb[i]
        sg = sb[i + 1]
        sb_c = sb[i + 2]
        if da == 0:
            db[i] = sr
            db[i + 1] = sg
            db[i + 2] = sb_c
            db[i + 3] = sa
            continue
        dr = db[i]
        dg = db[i + 1]
        db_c = db[i + 2]
        br = lut[(dr << 8) | sr]
        bg = lut[(dg << 8) | sg]
        bb_c = lut[(db_c << 8) | sb_c]
        if sa == 255 and da == 255:
            db[i] = br
            db[i + 1] = bg
            db[i + 2] = bb_c
            db[i + 3] = 255
        else:
            # Standard Porter-Duff source-over with non-separable/separable blend B(Cd, Cs):
            # ao = as + ad * (1 - as)
            # Co * ao = as*(1-ad)*Cs + ad*(1-as)*Cd + as*ad*B(Cd, Cs)
            w_s = sa * (255 - da)
            w_d = da * (255 - sa)
            w_b = sa * da
            ao_num = sa * 255 + w_d  # ao * 255 * 255
            if ao_num <= 0:
                db[i + 3] = 0
                continue
            half = ao_num >> 1
            db[i] = (w_s * sr + w_d * dr + w_b * br + half) // ao_num
            db[i + 1] = (w_s * sg + w_d * dg + w_b * bg + half) // ao_num
            db[i + 2] = (w_s * sb_c + w_d * db_c + w_b * bb_c + half) // ao_num
            db[i + 3] = (ao_num + 127) // 255
    canvas.paste(Image.frombytes("RGBA", (dx1 - dx0, dy1 - dy0), bytes(db)), (dx0, dy0))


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
    game_root: str,
    pid: str,
    size: int = 200,
    *,
    bundle_path_override: Optional[str] = None,
) -> Optional[bytes]:
    """Render a crisp single-frame (standby frame 0) thumbnail directly from a cached FTRuntime bundle.

    Only parses the single chosen frame rather than the entire clip so even large 8K atlases stay fast.
    When `bundle_path_override` is given (e.g. a pristine official backup bundle), renders from that file
    instead of the live PetAnimPackage cache so Before/After comparisons show the true pre-swap sprite.
    Returns None when uncached, unsupported (non-FTRuntime), or empty.
    """
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return None
    try:
        pid_s = str(int(str(pid).strip()))
        if bundle_path_override and os.path.isfile(bundle_path_override):
            _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
            _, pet_cdir = ym.package_dirs(norm, PET_PKG)
            dp = bundle_path_override
        else:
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

            if blend and blend != "normal":
                _composite_blend(canvas, warped, ox0, oy0, blend)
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


# ------------------------------------------------------------------
# High-Quality Pet Animation GIF & PNG Exporter (FTRuntime & Spine 4.0)
# ------------------------------------------------------------------
_BG_SOLID_COLORS: Dict[str, Tuple[int, int, int, int]] = {
    "dark": (14, 21, 38, 255),
    "light": (248, 250, 252, 255),
}


def _decode_png_data_url(data_url: str) -> bytes:
    s = str(data_url or "").strip()
    if "," in s and s.startswith("data:"):
        s = s.split(",", 1)[1]
    return base64.b64decode(s)


def _union_alpha_bbox(frames: Sequence[Image.Image], alpha_min: int = 16) -> Optional[Tuple[int, int, int, int]]:
    ux0 = uy0 = 10**9
    ux1 = uy1 = -1
    for im in frames:
        a = im.getchannel("A")
        mask = a.point(lambda v, t=alpha_min: 255 if v >= t else 0)
        bb = mask.getbbox()
        if bb:
            ux0 = min(ux0, bb[0])
            uy0 = min(uy0, bb[1])
            ux1 = max(ux1, bb[2])
            uy1 = max(uy1, bb[3])
    if ux1 <= ux0 or uy1 <= uy0:
        return None
    return ux0, uy0, ux1, uy1


def _prepare_pet_export_frames(
    rgba_frames: Sequence[Image.Image],
    *,
    target_size: int = 512,
    auto_crop: bool = True,
) -> List[Image.Image]:
    if not rgba_frames:
        return []
    tsize = max(160, min(1024, int(target_size or 512)))
    src_w, src_h = rgba_frames[0].size

    if auto_crop:
        ubox = _union_alpha_bbox(rgba_frames, alpha_min=16)
    else:
        ubox = None

    if ubox:
        x0, y0, x1, y1 = ubox
        bw = max(1, x1 - x0)
        bh = max(1, y1 - y0)
        pad_x = max(6, int(round(bw * 0.045)))
        pad_y = max(6, int(round(bh * 0.045)))
        cx0 = max(0, x0 - pad_x)
        cy0 = max(0, y0 - pad_y)
        cx1 = min(src_w, x1 + pad_x)
        cy1 = min(src_h, y1 + pad_y)
        cropped = [im.crop((cx0, cy0, cx1, cy1)) for im in rgba_frames]
    else:
        cropped = list(rgba_frames)

    cw0, ch0 = cropped[0].size
    max_side = max(cw0, ch0)
    if max_side <= 0:
        return cropped
    scale = tsize / float(max_side)
    new_w = max(32, int(round(cw0 * scale)))
    new_h = max(32, int(round(ch0 * scale)))
    if (new_w, new_h) == (cw0, ch0):
        return cropped
    return [im.resize((new_w, new_h), Image.Resampling.LANCZOS) for im in cropped]


def _encode_gif_frame(
    im: Image.Image,
    *,
    bg_mode: str = "transparent",
    alpha_threshold: int = 64,
) -> Tuple[Image.Image, Optional[int]]:
    rgba = im.convert("RGBA")
    solid = _BG_SOLID_COLORS.get(bg_mode)
    if solid is not None:
        bg = Image.new("RGBA", rgba.size, solid)
        comp = Image.alpha_composite(bg, rgba).convert("RGB")
        # 256-color full palette with Floyd-Steinberg dithering keeps glowing VFX gradients super smooth
        q = comp.quantize(colors=256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.FLOYDSTEINBERG)
        return q, None

    # Transparent GIF89a: 255 colors + dedicated index 255 transparency, clean anti-halo matte
    alpha = rgba.getchannel("A")
    mask = alpha.point(lambda a, t=alpha_threshold: 255 if a < t else 0)
    matte = Image.new("RGBA", rgba.size, (242, 244, 248, 255))
    comp = Image.alpha_composite(matte, rgba).convert("RGB")
    q = comp.quantize(colors=255, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
    q.paste(255, mask=mask)
    return q, 255


def export_pet_anim_gif(
    data_root: str,
    frames_b64: Sequence[str],
    *,
    fps: int = 24,
    filename_prefix: str = "pet",
    target_size: int = 512,
    bg_mode: str = "transparent",
    auto_crop: bool = True,
    alpha_threshold: int = 64,
    out_subdir: str = "pet_gifs",
) -> Dict[str, Any]:
    """Encode rendered pet animation RGBA frames into a crisp looping GIF (transparent or solid bg)."""
    if not frames_b64:
        raise RuntimeError("没有收到任何动画帧数据")
    fps_clamped = max(5, min(50, int(fps or 24)))
    # GIF delay granularity is 10ms (centiseconds)
    duration_ms = max(20, int(round(1000.0 / fps_clamped / 10.0) * 10))
    bg_norm = bg_mode if bg_mode in ("transparent", "dark", "light") else "transparent"
    a_thr = max(12, min(200, int(alpha_threshold or 64)))

    rgba_frames: List[Image.Image] = []
    for raw_b64 in frames_b64:
        raw = _decode_png_data_url(raw_b64)
        with Image.open(io.BytesIO(raw)) as im0:
            rgba_frames.append(im0.convert("RGBA"))

    prepared = _prepare_pet_export_frames(
        rgba_frames,
        target_size=int(target_size or 512),
        auto_crop=bool(auto_crop),
    )
    encoded = [_encode_gif_frame(im, bg_mode=bg_norm, alpha_threshold=a_thr) for im in prepared]
    pil_frames = [x[0] for x in encoded]
    trans_idx = encoded[0][1]

    subdir = out_subdir or "pet_gifs"
    out_dir = os.path.join(os.path.abspath(data_root), "exports", subdir)
    os.makedirs(out_dir, exist_ok=True)
    safe_prefix = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+", "_", filename_prefix or "pet").strip("_") or "pet"
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    fname = f"{safe_prefix}_{ts}.gif"
    out_path = os.path.join(out_dir, fname)

    buf = io.BytesIO()
    save_kwargs: Dict[str, Any] = {
        "format": "GIF",
        "save_all": True,
        "append_images": pil_frames[1:],
        "duration": duration_ms,
        "loop": 0,
        "disposal": 2,
        "optimize": False,
    }
    if trans_idx is not None:
        save_kwargs["transparency"] = trans_idx
    pil_frames[0].save(buf, **save_kwargs)
    gif_bytes = buf.getvalue()
    ge.atomic_write_bytes(out_path, gif_bytes)

    return {
        "file": out_path,
        "filename": fname,
        "out_dir": out_dir,
        "url": f"/api/exported_media/{subdir}/{fname}",
        "frames": len(pil_frames),
        "fps": fps_clamped,
        "duration_ms": duration_ms,
        "bg_mode": bg_norm,
        "size_bytes": len(gif_bytes),
        "width": pil_frames[0].width,
        "height": pil_frames[0].height,
    }


def export_pet_anim_png(
    data_root: str,
    frame_b64: str,
    *,
    filename_prefix: str = "pet",
    target_size: int = 720,
    bg_mode: str = "transparent",
    auto_crop: bool = True,
    out_subdir: str = "pet_gifs",
) -> Dict[str, Any]:
    """Save a crisp tightly-cropped PNG snapshot from the pet animation preview."""
    if not frame_b64:
        raise RuntimeError("没有收到快照帧数据")
    bg_norm = bg_mode if bg_mode in ("transparent", "dark", "light") else "transparent"
    raw = _decode_png_data_url(frame_b64)
    with Image.open(io.BytesIO(raw)) as im0:
        prepared = _prepare_pet_export_frames(
            [im0.convert("RGBA")],
            target_size=int(target_size or 720),
            auto_crop=bool(auto_crop),
        )
        im = prepared[0]
        solid = _BG_SOLID_COLORS.get(bg_norm)
        if solid is not None:
            bg = Image.new("RGBA", im.size, solid)
            im = Image.alpha_composite(bg, im)

        subdir = out_subdir or "pet_gifs"
        out_dir = os.path.join(os.path.abspath(data_root), "exports", subdir)
        os.makedirs(out_dir, exist_ok=True)
        safe_prefix = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+", "_", filename_prefix or "pet").strip("_") or "pet"
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        fname = f"{safe_prefix}_{ts}.png"
        out_path = os.path.join(out_dir, fname)

        buf = io.BytesIO()
        im.save(buf, format="PNG")
        png_bytes = buf.getvalue()
        ge.atomic_write_bytes(out_path, png_bytes)
        return {
            "file": out_path,
            "filename": fname,
            "out_dir": out_dir,
            "url": f"/api/exported_media/{subdir}/{fname}",
            "bg_mode": bg_norm,
            "size_bytes": len(png_bytes),
            "width": im.width,
            "height": im.height,
        }


def export_pet_anim_webp(
    data_root: str,
    frames_b64: Sequence[str],
    *,
    fps: int = 24,
    filename_prefix: str = "pet",
    target_size: int = 512,
    bg_mode: str = "transparent",
    auto_crop: bool = True,
    lossless: bool = False,
    quality: int = 92,
    out_subdir: str = "pet_gifs",
) -> Dict[str, Any]:
    """Encode rendered pet animation RGBA frames into a full-alpha animated WebP (no 256-color GIF banding)."""
    if not frames_b64:
        raise RuntimeError("没有收到任何动画帧数据")
    fps_clamped = max(5, min(60, int(fps or 24)))
    duration_ms = max(16, int(round(1000.0 / fps_clamped)))
    bg_norm = bg_mode if bg_mode in ("transparent", "dark", "light") else "transparent"
    solid = _BG_SOLID_COLORS.get(bg_norm)

    rgba_frames: List[Image.Image] = []
    for raw_b64 in frames_b64:
        raw = _decode_png_data_url(raw_b64)
        with Image.open(io.BytesIO(raw)) as im0:
            rgba_frames.append(im0.convert("RGBA"))

    prepared = _prepare_pet_export_frames(
        rgba_frames,
        target_size=int(target_size or 512),
        auto_crop=bool(auto_crop),
    )
    out_frames: List[Image.Image] = []
    for im in prepared:
        if solid is not None:
            bg = Image.new("RGBA", im.size, solid)
            out_frames.append(Image.alpha_composite(bg, im).convert("RGBA"))
        else:
            out_frames.append(im.convert("RGBA"))

    subdir = out_subdir or "pet_gifs"
    out_dir = os.path.join(os.path.abspath(data_root), "exports", subdir)
    os.makedirs(out_dir, exist_ok=True)
    safe_prefix = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+", "_", filename_prefix or "pet").strip("_") or "pet"
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    fname = f"{safe_prefix}_{ts}.webp"
    out_path = os.path.join(out_dir, fname)

    buf = io.BytesIO()
    out_frames[0].save(
        buf,
        format="WEBP",
        save_all=True,
        append_images=out_frames[1:],
        duration=duration_ms,
        loop=0,
        lossless=bool(lossless),
        quality=max(60, min(100, int(quality or 92))),
        method=4,
        background=(0, 0, 0, 0),
    )
    webp_bytes = buf.getvalue()
    ge.atomic_write_bytes(out_path, webp_bytes)

    return {
        "file": out_path,
        "filename": fname,
        "out_dir": out_dir,
        "url": f"/api/exported_media/{subdir}/{fname}",
        "format": "webp",
        "frames": len(out_frames),
        "fps": fps_clamped,
        "duration_ms": duration_ms,
        "bg_mode": bg_norm,
        "lossless": bool(lossless),
        "size_bytes": len(webp_bytes),
        "width": out_frames[0].width,
        "height": out_frames[0].height,
    }


def export_pet_anim_png_zip(
    data_root: str,
    frames_b64: Sequence[str],
    *,
    fps: int = 24,
    filename_prefix: str = "pet",
    target_size: int = 512,
    bg_mode: str = "transparent",
    auto_crop: bool = True,
    out_subdir: str = "pet_gifs",
) -> Dict[str, Any]:
    """Export every animation frame as a lossless transparent RGBA PNG sequence packed into a `.zip`."""
    if not frames_b64:
        raise RuntimeError("没有收到任何动画帧数据")
    fps_clamped = max(5, min(60, int(fps or 24)))
    bg_norm = bg_mode if bg_mode in ("transparent", "dark", "light") else "transparent"
    solid = _BG_SOLID_COLORS.get(bg_norm)

    rgba_frames: List[Image.Image] = []
    for raw_b64 in frames_b64:
        raw = _decode_png_data_url(raw_b64)
        with Image.open(io.BytesIO(raw)) as im0:
            rgba_frames.append(im0.convert("RGBA"))

    prepared = _prepare_pet_export_frames(
        rgba_frames,
        target_size=int(target_size or 512),
        auto_crop=bool(auto_crop),
    )

    subdir = out_subdir or "pet_gifs"
    out_dir = os.path.join(os.path.abspath(data_root), "exports", subdir)
    os.makedirs(out_dir, exist_ok=True)
    safe_prefix = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+", "_", filename_prefix or "pet").strip("_") or "pet"
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    fname = f"{safe_prefix}_frames_{ts}.zip"
    out_path = os.path.join(out_dir, fname)

    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for idx, im in enumerate(prepared, start=1):
            frame_im = im
            if solid is not None:
                bg = Image.new("RGBA", im.size, solid)
                frame_im = Image.alpha_composite(bg, im)
            pbuf = io.BytesIO()
            frame_im.save(pbuf, format="PNG")
            zf.writestr(f"frame_{idx:04d}.png", pbuf.getvalue())
        meta = {
            "prefix": safe_prefix,
            "frames": len(prepared),
            "fps": fps_clamped,
            "width": prepared[0].width,
            "height": prepared[0].height,
            "bg_mode": bg_norm,
            "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "generator": "SeerSkin Studio v2.0 (Minakami佑栖 & 哈基米)",
        }
        zf.writestr("meta.json", json.dumps(meta, ensure_ascii=False, indent=2).encode("utf-8"))

    zip_bytes = zbuf.getvalue()
    ge.atomic_write_bytes(out_path, zip_bytes)

    return {
        "file": out_path,
        "filename": fname,
        "out_dir": out_dir,
        "url": f"/api/exported_media/{subdir}/{fname}",
        "format": "png_zip",
        "frames": len(prepared),
        "fps": fps_clamped,
        "bg_mode": bg_norm,
        "size_bytes": len(zip_bytes),
        "width": prepared[0].width,
        "height": prepared[0].height,
    }
