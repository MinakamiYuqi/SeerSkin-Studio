"""Transactional skin-swapping & custom-mod engine for Somua (苏摩) & AutoCard (群星牌)."""

from __future__ import annotations

from datetime import datetime
import copy
import hashlib
import io
import os
import re
import threading
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageOps
import UnityPy
from UnityPy.enums import TextureFormat

from . import game_env as ge
from . import head_service as hs
from . import littlehero_studio as lhs
from . import modes_catalog as mc
from . import sumo_studio as ss
from . import yoo_manifest as ym

LogFn = Callable[[str], None]


class ModesEngineError(RuntimeError):
    """Domain error for Somua / AutoCard skin operations."""


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _safe_id(val: Any) -> str:
    s = str(val or "").strip()
    if not s or not re.match(r"^[A-Za-z0-9_\-\.]+$", s):
        raise ModesEngineError(f"非法的资源标识: {val!r}")
    return s


def _encode_png_to_rgba32(
    png_bytes: bytes,
    target_size: Tuple[int, int],
    *,
    fit_mode: str = "cover",
    premultiply_alpha: bool = False,
) -> Tuple[bytes, int, int]:
    """Convert arbitrary image bytes to Unity bottom-up RGBA32 raw pixels."""
    with Image.open(io.BytesIO(png_bytes)) as im0:
        im = im0.convert("RGBA")
        tw, th = target_size
        if im.size != (tw, th) or fit_mode == "somua_portrait":
            if fit_mode == "somua_portrait":
                # Tightly crop subject and place into official 512x407 Somua portrait visual box
                # Official sprites align horizontally centered (cx=256) with bottom around y=356 (height~280)
                alpha = im.getchannel("A")
                bb = alpha.point(lambda a: 255 if a >= 24 else 0).getbbox()
                subj = im.crop(bb) if bb else im
                max_w = int(round(tw * 0.66))  # ~338px on 512
                max_h = int(round(th * 0.70))  # ~285px on 407
                subj = subj.copy()
                subj.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
                canvas = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
                ox = (tw - subj.width) // 2
                bottom_y = int(round(th * 0.875))  # ~356 on 407
                oy = max(12, bottom_y - subj.height)
                canvas.paste(subj, (ox, oy), subj)
                im = canvas
            elif fit_mode == "contain":
                im_copy = im.copy()
                im_copy.thumbnail((tw, th), Image.Resampling.LANCZOS)
                canvas = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
                ox = (tw - im_copy.width) // 2
                oy = (th - im_copy.height) // 2
                canvas.paste(im_copy, (ox, oy), im_copy)
                im = canvas
            elif fit_mode == "stretch":
                im = im.resize((tw, th), Image.Resampling.LANCZOS)
            else:
                im = ImageOps.fit(im, (tw, th), method=Image.Resampling.LANCZOS)

        if premultiply_alpha:
            px = bytearray(im.tobytes("raw", "RGBA"))
            for i in range(0, len(px), 4):
                a = px[i + 3]
                if a == 0:
                    px[i] = px[i + 1] = px[i + 2] = 0
                elif a < 255:
                    px[i] = (px[i] * a + 127) // 255
                    px[i + 1] = (px[i + 1] * a + 127) // 255
                    px[i + 2] = (px[i + 2] * a + 127) // 255
            im = Image.frombytes("RGBA", im.size, bytes(px))

        im_flipped = im.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        return im_flipped.tobytes("raw", "RGBA"), im_flipped.width, im_flipped.height


def _retarget_spine_bundle_bytes(
    src_bundle_bytes: bytes,
    target_bundle_name: str,
    target_atlas_path: str,
    target_skel_path: str,
) -> bytes:
    """Retarget an independent Spine AssetBundle (Somua tuanzi / AutoCard role) to a new target."""
    env = UnityPy.load(src_bundle_bytes)
    t_atlas_low = target_atlas_path.lower()
    t_skel_low = target_skel_path.lower()
    ab_found = False

    for obj in env.objects:
        if obj.type.name != "AssetBundle":
            continue
        ab = obj.read()
        ab_found = True
        ab.m_Name = target_bundle_name
        if hasattr(ab, "m_AssetBundleName"):
            ab.m_AssetBundleName = target_bundle_name

        new_cont = []
        atlas_done = False
        skel_done = False
        for k, v in ab.m_Container:
            kl = str(k).lower()
            if not atlas_done and kl.endswith("_atlas.asset"):
                new_cont.append((t_atlas_low, v))
                atlas_done = True
            elif not skel_done and kl.endswith("_skeletondata.asset"):
                new_cont.append((t_skel_low, v))
                skel_done = True
            else:
                new_cont.append((k, v))

        if not (atlas_done and skel_done):
            raise ModesEngineError("来源 Spine 模型包缺少 _atlas.asset 或 _skeletondata.asset 容器条目")

        ab.m_Container = new_cont
        ab.save()

    if not ab_found:
        raise ModesEngineError("来源文件不包含有效的 AssetBundle 对象")

    # Deterministic CAB-<32-hex> rename to avoid Unity same-session Archive collisions
    old_cab = next((k for k in env.file.files.keys() if k.startswith("CAB-") and len(k) == 36), None)
    if old_cab:
        new_cab = "CAB-" + hashlib.md5(f"seerskin_mode_cab:{target_bundle_name}:{old_cab}".encode("utf-8")).hexdigest()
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
                new_files[nk] = v
            env.file.files = new_files

    return bytes(env.file.save(packer="lz4"))


def _extract_littlehero_spine_refs(meta_bundle_bytes: bytes) -> Dict[str, Any]:
    """Extract SkeletonDataAsset & AnimationReferenceAsset path_ids + CAB from a LittleHero Spine meta bundle."""
    env = UnityPy.load(meta_bundle_bytes)
    cab = next((fn for fn in env.file.files if fn.startswith("CAB-") and "." not in fn), "")
    refs: Dict[str, Any] = {"cab": cab, "skel_pid": None, "anims": {}}
    for obj in env.objects:
        if obj.type.name != "MonoBehaviour":
            continue
        try:
            tt = obj.read_typetree()
        except Exception:
            continue
        if "skeletonJSON" in tt:
            refs["skel_pid"] = int(obj.path_id)
        elif "animationName" in tt:
            aname = str(tt.get("animationName") or tt.get("m_Name") or "").lower()
            if aname:
                refs["anims"][aname] = int(obj.path_id)
    return refs


def _patch_littlehero_prefab_bones_and_video(
    orig_lh_bundle_bytes: bytes,
    overrides: List[Dict[str, Any]],
) -> bytes:
    """Rewire shell prefab's SkeletonDataAsset / AnimationReferences / VideoPlayer.m_VideoClip inside art_autocard_littlehero.

    Each override dict: {shell_res, model_refs (or None), video_cab, video_clip_pid (or None)}.
    """
    if not overrides:
        return orig_lh_bundle_bytes
    env = UnityPy.load(orig_lh_bundle_bytes)
    ab_obj = next((o for o in env.objects if o.type.name == "AssetBundle"), None)
    if ab_obj is None:
        raise ModesEngineError("art_autocard_littlehero 缺少 AssetBundle 对象")
    ab = ab_obj.read()
    sf = ab_obj.assets_file
    pid_map = {o.path_id: o for o in env.objects}

    ext_cab_to_fid: Dict[str, int] = {}
    for idx, ex in enumerate(sf.externals, 1):
        cab = str(ex.path).split("/")[-1]
        if cab:
            ext_cab_to_fid[cab] = idx

    def ensure_external(cab: str) -> int:
        if cab in ext_cab_to_fid:
            return ext_cab_to_fid[cab]
        new_ex = copy.copy(sf.externals[0])
        new_ex.path = f"archive:/{cab}/{cab}"
        sf.externals.append(new_ex)
        fid = len(sf.externals)
        ext_cab_to_fid[cab] = fid
        return fid

    root_go_by_key: Dict[str, int] = {}
    for k, v in ab.m_Container:
        kl = str(k).lower()
        o = pid_map.get(v.asset.path_id)
        if o and o.type.name == "GameObject" and kl not in root_go_by_key:
            root_go_by_key[kl] = int(v.asset.path_id)

    for ov in overrides:
        shell_res = str(ov["shell_res"])
        key_low = (mc.AUTOCARD_LITTLEHERO_ASSET_FMT % shell_res).lower()
        root_pid = root_go_by_key.get(key_low)
        if root_pid is None:
            continue
        root_go = pid_map[root_pid]
        root_tt = root_go.read_typetree()

        model_refs = ov.get("model_refs")
        if model_refs and model_refs.get("cab") and model_refs.get("skel_pid"):
            fid = ensure_external(model_refs["cab"])
            skel_pid = int(model_refs["skel_pid"])
            anims = model_refs.get("anims") or {}
            # 1) Root controller MonoBehaviour
            for comp in root_tt.get("m_Component", []):
                co = pid_map.get(comp["component"]["m_PathID"])
                if not co or co.type.name != "MonoBehaviour":
                    continue
                try:
                    mtt = co.read_typetree()
                except Exception:
                    continue
                if "SkeletonDataAsset" not in mtt:
                    continue
                mtt["SkeletonDataAsset"] = {"m_FileID": fid, "m_PathID": skel_pid}
                for fld, cand_names in (
                    ("IdleAnimationReference", ("stay", "idle")),
                    ("InjuredAnimationReference", ("injured", "stay")),
                    ("DefeatedAnimationReference", ("defeated", "stay")),
                    ("AttackAnimationReference", ("attack", "stay")),
                ):
                    if fld in mtt:
                        for cn in cand_names:
                            if cn in anims:
                                mtt[fld] = {"m_FileID": fid, "m_PathID": int(anims[cn])}
                                break
                co.save_typetree(mtt)
                break

            # 2) Child spine SkeletonAnimation MonoBehaviour
            stack = [root_pid]
            seen: set[int] = set()
            while stack:
                gp = stack.pop()
                if gp in seen:
                    continue
                seen.add(gp)
                go = pid_map.get(gp)
                if not go:
                    continue
                gtt = go.read_typetree()
                for comp in gtt.get("m_Component", []):
                    co = pid_map.get(comp["component"]["m_PathID"])
                    if not co:
                        continue
                    if co.type.name in ("Transform", "RectTransform"):
                        for ch in co.read_typetree().get("m_Children", []):
                            tr = pid_map.get(ch["m_PathID"])
                            if tr:
                                stack.append(int(tr.read_typetree()["m_GameObject"]["m_PathID"]))
                    elif co.type.name == "MonoBehaviour":
                        try:
                            mtt = co.read_typetree()
                            if "skeletonDataAsset" in mtt:
                                mtt["skeletonDataAsset"] = {"m_FileID": fid, "m_PathID": skel_pid}
                                co.save_typetree(mtt)
                        except Exception:
                            pass

        # 3) Optional VideoPlayer clip swap
        v_cab = ov.get("video_cab")
        v_pid = ov.get("video_clip_pid")
        if v_cab and v_pid is not None:
            vfid = ensure_external(v_cab)
            stack = [root_pid]
            seen_v: set[int] = set()
            while stack:
                gp = stack.pop()
                if gp in seen_v:
                    continue
                seen_v.add(gp)
                go = pid_map.get(gp)
                if not go:
                    continue
                gtt = go.read_typetree()
                for comp in gtt.get("m_Component", []):
                    co = pid_map.get(comp["component"]["m_PathID"])
                    if not co:
                        continue
                    if co.type.name in ("Transform", "RectTransform"):
                        for ch in co.read_typetree().get("m_Children", []):
                            tr = pid_map.get(ch["m_PathID"])
                            if tr:
                                stack.append(int(tr.read_typetree()["m_GameObject"]["m_PathID"]))
                    elif co.type.name == "VideoPlayer":
                        vtt = co.read_typetree()
                        vtt["m_VideoClip"] = {"m_FileID": vfid, "m_PathID": int(v_pid)}
                        co.save_typetree(vtt)

    return bytes(env.file.save(packer="lz4"))


def _list_littlehero_meta_anim_names(meta_bytes: bytes) -> List[str]:
    """Return sorted unique AnimationReferenceAsset animation names inside a LittleHero meta bundle."""
    env = UnityPy.load(meta_bytes)
    names: List[str] = []
    seen: set[str] = set()
    for obj in env.objects:
        if obj.type.name != "MonoBehaviour":
            continue
        try:
            tt = obj.read_typetree()
        except Exception:
            continue
        if "animationName" in tt:
            an = str(tt.get("animationName") or "").strip()
            if an and an not in seen:
                seen.add(an)
                names.append(an)
    return sorted(names)


def _rewire_littlehero_meta_bundle(shell_meta_bytes: bytes, model_meta_bytes: bytes) -> Tuple[bytes, List[str]]:
    """Rewire shell's SkeletonDataAsset/AtlasAsset & single external reference to model's shared Spine bundle.

    Crucially keeps shell's own SkeletonData PathID and all AnimationReferenceAssets intact so every
    Timeline SpineAnimationStateClip in art_autocard_anim resolves directly against the swapped model!
    """
    m_env = UnityPy.load(model_meta_bytes)
    model_ext_path = ""
    for f in m_env.file.files.values():
        if hasattr(f, "externals") and f.externals:
            model_ext_path = str(f.externals[0].path)
            break
    if not model_ext_path:
        raise ModesEngineError("外观模型 Meta 包缺少共享 Spine 外部引用")

    m_skel_tt: Optional[Dict[str, Any]] = None
    m_atlas_tt: Optional[Dict[str, Any]] = None
    for obj in m_env.objects:
        if obj.type.name != "MonoBehaviour":
            continue
        try:
            tt = obj.read_typetree()
        except Exception:
            continue
        if "skeletonJSON" in tt and m_skel_tt is None:
            m_skel_tt = tt
        elif "atlasFile" in tt and m_atlas_tt is None:
            m_atlas_tt = tt
    if m_skel_tt is None or m_atlas_tt is None:
        raise ModesEngineError("外观模型 Meta 包缺少 SkeletonDataAsset 或 AtlasAsset")

    s_env = UnityPy.load(shell_meta_bytes)
    replaced_ext = False
    for f in s_env.file.files.values():
        if hasattr(f, "externals") and f.externals:
            f.externals[0].path = model_ext_path
            replaced_ext = True
            break
    if not replaced_ext:
        raise ModesEngineError("特效壳 Meta 包缺少外部引用槽位")

    shell_anim_names: List[str] = []
    seen_anims: set[str] = set()
    for obj in s_env.objects:
        if obj.type.name != "MonoBehaviour":
            continue
        try:
            tt = obj.read_typetree()
        except Exception:
            continue
        if "skeletonJSON" in tt:
            for fk in ("skeletonJSON", "scale", "blendModeMaterials", "fromAnimation", "toAnimation", "duration", "defaultMix"):
                if fk in m_skel_tt and fk in tt:
                    tt[fk] = m_skel_tt[fk]
            obj.save_typetree(tt)
        elif "atlasFile" in tt:
            for fk in ("atlasFile", "materials"):
                if fk in m_atlas_tt and fk in tt:
                    tt[fk] = m_atlas_tt[fk]
            obj.save_typetree(tt)
        elif "animationName" in tt:
            an = str(tt.get("animationName") or "").strip()
            if an and an not in seen_anims:
                seen_anims.add(an)
                shell_anim_names.append(an)

    return bytes(s_env.file.save(packer="lz4")), sorted(shell_anim_names)


def _get_video_bundle_cab_and_clip_pids(video_bundle_bytes: bytes) -> Tuple[str, Dict[str, int]]:
    env = UnityPy.load(video_bundle_bytes)
    cab = next((k for k in env.file.files if k.startswith("CAB-") and "." not in k), "")
    clips: Dict[str, int] = {}
    for obj in env.objects:
        if obj.type.name == "VideoClip":
            nm = str(obj.read().m_Name)
            clips[nm.lower()] = int(obj.path_id)
    return cab, clips


def _remap_container_keys_in_bundle(
    orig_bundle_bytes: bytes,
    key_map: Dict[str, str],
) -> bytes:
    """Remap AssetBundle.m_Container entries inside a shared bundle (target_key -> source_key).

    Both target_key and source_key must exist inside the same original bundle.
    Supports chained or mutual swaps cleanly because source entries are read from the unmodified map.
    """
    env = UnityPy.load(orig_bundle_bytes)
    norm_map = {k.lower(): v.lower() for k, v in key_map.items()}

    for obj in env.objects:
        if obj.type.name != "AssetBundle":
            continue
        ab = obj.read()
        orig_cont = list(ab.m_Container)
        entries_by_key: Dict[str, List[Any]] = {}
        for k, v in orig_cont:
            entries_by_key.setdefault(str(k).lower(), []).append(v)

        for dst_k, src_k in norm_map.items():
            if dst_k not in entries_by_key:
                raise ModesEngineError(f"合包中未找到目标容器项: {dst_k}")
            if src_k not in entries_by_key:
                raise ModesEngineError(f"合包中未找到来源容器项: {src_k}")

        new_cont = []
        handled: set[str] = set()
        for k, v in orig_cont:
            kl = str(k).lower()
            if kl in norm_map:
                if kl not in handled:
                    src_k = norm_map[kl]
                    for sv in entries_by_key[src_k]:
                        new_cont.append((k, sv))
                    handled.add(kl)
            else:
                new_cont.append((k, v))
        ab.m_Container = new_cont
        ab.save()
        break

    return bytes(env.file.save(packer="lz4"))



def _patch_textures_in_bundle(
    orig_bundle_bytes: bytes,
    tex_swaps: Dict[str, Tuple[bytes, str]],
    tex_custom: Dict[str, Tuple[bytes, Tuple[int, int], str, bool]],
) -> bytes:
    """Apply both texture-to-texture raw swaps and custom PNG injections to one shared bundle.

    tex_swaps: {target_tex_name: (source_bundle_bytes, source_tex_name)}
    tex_custom: {target_tex_name: (png_bytes, (w, h), fit_mode, premultiply_alpha)}
    """
    src_envs: Dict[int, Any] = {}
    extracted: Dict[str, Tuple[bytes, int, int, int, int]] = {}
    for tname, (sbytes, sname) in tex_swaps.items():
        sid = id(sbytes)
        senv = src_envs.get(sid)
        if senv is None:
            senv = UnityPy.load(sbytes)
            src_envs[sid] = senv
        found = None
        sn_low = sname.lower()
        for obj in senv.objects:
            if obj.type.name != "Texture2D":
                continue
            st = obj.read()
            if str(st.m_Name).lower() == sn_low:
                found = st
                break
        if found is None:
            raise ModesEngineError(f"来源包中未找到贴图 '{sname}'")
        raw_px = bytes(found.get_image_data())
        mip = int(getattr(found, "m_MipCount", 1) or 1)
        extracted[tname] = (raw_px, int(found.m_Width), int(found.m_Height), int(found.m_TextureFormat), mip)

    tenv = UnityPy.load(orig_bundle_bytes)
    # Build case-insensitive name lookup for target textures in tenv
    actual_name_map: Dict[str, str] = {}
    for obj in tenv.objects:
        if obj.type.name == "Texture2D":
            t = obj.read()
            actual_name_map[str(t.m_Name).lower()] = str(t.m_Name)

    for tname, (raw_px, w, h, fmt, mip) in extracted.items():
        real_tname = actual_name_map.get(tname.lower(), tname)
        ok = hs._write_texture_raw_to_env(tenv, real_tname, raw_px, w, h, fmt, mip)
        if not ok:
            raise ModesEngineError(f"目标合包中未找到贴图 '{tname}'")

    for tname, (png_b, tsize, fit_mode, pma) in tex_custom.items():
        real_tname = actual_name_map.get(tname.lower(), tname)
        # If target_size is (0, 0), inherit existing Texture2D dimensions
        if tsize == (0, 0):
            tw, th = 512, 512
            for obj in tenv.objects:
                if obj.type.name == "Texture2D":
                    t = obj.read()
                    if str(t.m_Name) == real_tname:
                        tw, th = int(t.m_Width), int(t.m_Height)
                        break
            tsize = (tw, th)
        raw_rgba, w, h = _encode_png_to_rgba32(png_b, tsize, fit_mode=fit_mode, premultiply_alpha=pma)
        ok = hs._write_texture_raw_to_env(
            tenv,
            target_name=real_tname,
            raw_pixels=raw_rgba,
            width=w,
            height=h,
            tex_format=int(TextureFormat.RGBA32),
            mip_count=1,
        )
        if not ok:
            raise ModesEngineError(f"目标合包中未找到贴图 '{tname}'")

    return bytes(tenv.file.save(packer="lz4"))


def _extract_bundle_cab_and_sprite_pid(bundle_bytes: bytes, sprite_name: str) -> Tuple[str, int]:
    """Return (CAB-32hex, Sprite path_id) for sprite_name inside a Unity AssetBundle."""
    env = UnityPy.load(bundle_bytes)
    cab = next((fn for fn in env.file.files.keys() if fn.startswith("CAB-") and "." not in fn), "")
    if not cab:
        raise ModesEngineError("无法从卡面贴图包解析 CAB 标识")
    target_low = sprite_name.lower()
    for obj in env.objects:
        if obj.type.name != "Sprite":
            continue
        sp = obj.read()
        if str(sp.m_Name).lower() == target_low:
            return cab, int(obj.path_id)
    raise ModesEngineError(f"卡面贴图包中未找到 Sprite '{sprite_name}'")


def _patch_autocard_ui_prefabs_to_static(
    orig_bundle_bytes: bytes,
    static_cards: Dict[str, Tuple[str, int]],
) -> bytes:
    """Switch legendary Spine UI card prefabs (card_500xx & card_500xx_book) to static petIcon Sprite."""
    if not static_cards:
        return orig_bundle_bytes

    env = UnityPy.load(orig_bundle_bytes)
    ab_obj = next((o for o in env.objects if o.type.name == "AssetBundle"), None)
    if ab_obj is None:
        raise ModesEngineError("UICardPrefab 包缺少 AssetBundle 对象")
    ab = ab_obj.read()
    sf = ab_obj.assets_file
    pid_map = {o.path_id: o for o in env.objects}

    ext_cab_to_fid: Dict[str, int] = {}
    for idx, ex in enumerate(sf.externals, 1):
        cab = str(ex.path).split("/")[-1]
        if cab:
            ext_cab_to_fid[cab] = idx

    def ensure_external(cab: str) -> int:
        if cab in ext_cab_to_fid:
            return ext_cab_to_fid[cab]
        if not sf.externals:
            raise ModesEngineError("UICardPrefab 包缺少基础 externals 模板")
        new_ex = copy.copy(sf.externals[0])
        new_ex.path = f"archive:/{cab}/{cab}"
        sf.externals.append(new_ex)
        fid = len(sf.externals)
        ext_cab_to_fid[cab] = fid
        return fid

    # Map lower container key -> root GameObject path_id
    root_go_by_key: Dict[str, int] = {}
    for k, v in ab.m_Container:
        kl = str(k).lower()
        o = pid_map.get(v.asset.path_id)
        if o and o.type.name == "GameObject" and kl not in root_go_by_key:
            root_go_by_key[kl] = int(v.asset.path_id)

    for card_res, (cards_cab, sprite_pid) in static_cards.items():
        fid = ensure_external(cards_cab)
        for fmt in (mc.AUTOCARD_UI_CARD_ASSET_FMT, mc.AUTOCARD_UI_CARD_BOOK_ASSET_FMT):
            key_low = (fmt % card_res).lower()
            root_pid = root_go_by_key.get(key_low)
            if root_pid is None:
                continue
            root_go = pid_map[root_pid]
            root_tt = root_go.read_typetree()

            # 1) Activate imgPet GameObject and bind its Image.m_Sprite directly to Sprite(card_res)
            img_pet_pid: Optional[int] = None
            for comp in root_tt.get("m_Component", []):
                co = pid_map.get(comp["component"]["m_PathID"])
                if co and co.type.name == "MonoBehaviour":
                    try:
                        mtt = co.read_typetree()
                        if "imgPet" in mtt and mtt["imgPet"].get("m_PathID"):
                            img_pet_pid = int(mtt["imgPet"]["m_PathID"])
                            break
                    except Exception:
                        pass

            if img_pet_pid is not None and img_pet_pid in pid_map:
                img_obj = pid_map[img_pet_pid]
                itt = img_obj.read_typetree()
                itt["m_Sprite"] = {"m_FileID": fid, "m_PathID": int(sprite_pid)}
                itt["m_Material"] = {"m_FileID": 0, "m_PathID": 0}
                itt["m_Enabled"] = 1
                img_obj.save_typetree(itt)
                pet_go = pid_map.get(itt["m_GameObject"]["m_PathID"])
                if pet_go:
                    ptt = pet_go.read_typetree()
                    ptt["m_IsActive"] = True
                    pet_go.save_typetree(ptt)

            # 2) Deactivate SkeletonGraphic child(ren) so static petIcon is unobstructed
            stack = [root_pid]
            visited: set[int] = set()
            while stack:
                gpid = stack.pop()
                if gpid in visited:
                    continue
                visited.add(gpid)
                go = pid_map.get(gpid)
                if not go:
                    continue
                gtt = go.read_typetree()
                nm = str(gtt.get("m_Name", ""))
                is_spine_go = "skeletongraphic" in nm.lower()
                for comp in gtt.get("m_Component", []):
                    co = pid_map.get(comp["component"]["m_PathID"])
                    if not co:
                        continue
                    if co.type.name in ("Transform", "RectTransform"):
                        ctt = co.read_typetree()
                        for ch in ctt.get("m_Children", []):
                            tr = pid_map.get(ch["m_PathID"])
                            if tr:
                                stack.append(int(tr.read_typetree()["m_GameObject"]["m_PathID"]))
                    elif co.type.name == "MonoBehaviour" and not is_spine_go:
                        try:
                            if "skeletonDataAsset" in co.read_typetree():
                                is_spine_go = True
                        except Exception:
                            pass
                if is_spine_go and gtt.get("m_IsActive", True):
                    gtt["m_IsActive"] = False
                    go.save_typetree(gtt)
                if nm == "M_StencilMask":
                    for comp in gtt.get("m_Component", []):
                        co = pid_map.get(comp["component"]["m_PathID"])
                        if co and co.type.name == "MonoBehaviour":
                            try:
                                mtt = co.read_typetree()
                                if "m_ShowMaskGraphic" in mtt and mtt["m_ShowMaskGraphic"]:
                                    mtt["m_ShowMaskGraphic"] = 0
                                    co.save_typetree(mtt)
                            except Exception:
                                pass

    return bytes(env.file.save(packer="lz4"))



def _patch_autocard_scene_prefabs_to_static(
    orig_bundle_bytes: bytes,
    static_card_names: Sequence[str],
) -> bytes:
    """Switch legendary Spine 3D SceneCardPrefab (card_500xx) from Spine branch to Texture branch."""
    if not static_card_names:
        return orig_bundle_bytes

    env = UnityPy.load(orig_bundle_bytes)
    ab_obj = next((o for o in env.objects if o.type.name == "AssetBundle"), None)
    if ab_obj is None:
        raise ModesEngineError("SceneCardPrefab 包缺少 AssetBundle 对象")
    ab = ab_obj.read()
    pid_map = {o.path_id: o for o in env.objects}

    root_go_by_key: Dict[str, int] = {}
    for k, v in ab.m_Container:
        kl = str(k).lower()
        o = pid_map.get(v.asset.path_id)
        if o and o.type.name == "GameObject" and kl not in root_go_by_key:
            root_go_by_key[kl] = int(v.asset.path_id)

    for card_res in static_card_names:
        key_low = (mc.AUTOCARD_SCENE_CARD_ASSET_FMT % card_res).lower()
        root_pid = root_go_by_key.get(key_low)
        if root_pid is None:
            continue
        # Walk subtree and toggle Pet/Spine -> False, Pet/Texture -> True
        stack: List[Tuple[int, str]] = [(root_pid, "")]
        visited: set[int] = set()
        while stack:
            gpid, parent_name = stack.pop()
            if gpid in visited:
                continue
            visited.add(gpid)
            go = pid_map.get(gpid)
            if not go:
                continue
            gtt = go.read_typetree()
            nm = str(gtt.get("m_Name", ""))
            if parent_name == "Pet":
                if nm == "Spine" and gtt.get("m_IsActive", True):
                    gtt["m_IsActive"] = False
                    go.save_typetree(gtt)
                elif nm == "Texture" and not gtt.get("m_IsActive", False):
                    gtt["m_IsActive"] = True
                    go.save_typetree(gtt)
            for comp in gtt.get("m_Component", []):
                co = pid_map.get(comp["component"]["m_PathID"])
                if co and co.type.name in ("Transform", "RectTransform"):
                    for ch in co.read_typetree().get("m_Children", []):
                        tr = pid_map.get(ch["m_PathID"])
                        if tr:
                            stack.append((int(tr.read_typetree()["m_GameObject"]["m_PathID"]), nm))

    return bytes(env.file.save(packer="lz4"))



class ModesEngine:
    """Transactional engine for Somua (苏摩) & AutoCard (群星牌) skin swapping & custom mods."""

    def __init__(self, data_root: Optional[str] = None, lock: Optional[threading.RLock] = None):
        self.data_root = os.path.abspath(data_root or ge.app_data_root())
        os.makedirs(self.data_root, exist_ok=True)
        self._lock = lock or threading.RLock()
        self._ac_skin_info_cache: Dict[Tuple[str, str], Dict[str, set[str]]] = {}

    @property
    def state_file(self) -> str:
        return os.path.join(self.data_root, "backup", "extra_swaps.json")

    @property
    def custom_store_dir(self) -> str:
        return os.path.join(self.data_root, "backup", "extra_custom")

    def _load_state(self) -> Dict[str, Any]:
        st = ge.read_json(self.state_file, None)
        if not isinstance(st, dict):
            return {"entries": [], "baselines": {}}
        st.setdefault("entries", [])
        st.setdefault("baselines", {})
        return st

    def _save_state(self, st: Dict[str, Any]) -> None:
        ge.atomic_write_json(self.state_file, st)

    def load_active_entries(self, domain: Optional[str] = None) -> List[Dict[str, Any]]:
        entries = list(self._load_state().get("entries", []))
        if domain:
            return [e for e in entries if e.get("domain") == domain]
        return entries

    def _ensure_game_writable(self, game_root: str) -> str:
        norm = ge.normalize_game_root(game_root)
        if not norm:
            raise ModesEngineError(f"无效的游戏目录: {game_root}")
        running = ge.detect_running_game_process()
        if running:
            raise ModesEngineError(f"检测到游戏进程 {running} 正在运行，请先关闭游戏再执行修改或还原！")
        return norm

    def _write_cache_bundle(self, cache_dir: str, data: bytes) -> Tuple[str, str, int]:
        fhash = ym.compute_md5(data)
        fcrc = ym.compute_crc32_hex(data)
        fsize = len(data)
        bdir, dpath, ipath = ym.bundle_cache_paths(cache_dir, fhash)
        os.makedirs(bdir, exist_ok=True)
        ge.atomic_write_bytes(dpath, data)
        ge.atomic_write_bytes(ipath, ym.build_cache_info_bytes(fcrc, fsize))
        return fhash, fcrc, fsize

    def _snapshot_manifest(self, tag: str, mp: str, hp: str) -> None:
        ts = datetime.now().strftime("%Y%m%d%H%M%S_%f")
        snap_dir = os.path.join(self.data_root, "backup", "manifest_snapshots", f"{ts}_{tag}")
        os.makedirs(snap_dir, exist_ok=True)
        if os.path.isfile(mp):
            ge.atomic_copy_file(mp, os.path.join(snap_dir, os.path.basename(mp)))
        if os.path.isfile(hp):
            ge.atomic_copy_file(hp, os.path.join(snap_dir, os.path.basename(hp)))

    def _get_ver_baseline(self, st: Dict[str, Any], ver: str) -> Dict[str, Any]:
        bmap = st.setdefault("baselines", {})
        vb = bmap.setdefault(ver, {})
        vb.setdefault("bundles", {})
        vb.setdefault("asset_depends", {})
        vb.setdefault("built_sigs", {})
        vb.setdefault("added_bundles", [])
        vb.setdefault("added_assets", [])
        return vb

    def _ensure_bundle_baseline(
        self,
        st: Dict[str, Any],
        ver: str,
        dm: ym.ParsedManifest,
        def_cdir: str,
        bname: str,
    ) -> bytes:
        """Ensure official original copy of DefaultPackage bundle is backed up, and return its original bytes."""
        vb = self._get_ver_baseline(st, ver)
        b_rec = vb["bundles"].get(bname)
        if b_rec:
            bak_path = os.path.join(self.data_root, "backup", b_rec["orig_rel"])
            if os.path.isfile(bak_path):
                with open(bak_path, "rb") as f:
                    return f.read()

        b = dm.bundle_by_name.get(bname)
        if not b:
            raise ModesEngineError(f"DefaultPackage 清单中未找到资源包: {bname}")
        _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
        if not os.path.isfile(dp):
            raise ModesEngineError(f"本地尚未缓存资源包 {bname}，请先在游戏内进入对应玩法触发资源下载")
        bak_path = ge.preserve_original_bundle(self.data_root, mc.DEFAULT_PKG, b.fhash, dp)
        vb["bundles"][bname] = {
            "orig_fhash": b.fhash,
            "orig_fcrc": b.fcrc,
            "orig_fsize": int(b.fsize),
            "orig_rel": os.path.relpath(bak_path, os.path.join(self.data_root, "backup")),
        }
        with open(bak_path, "rb") as f:
            return f.read()

    def _read_source_bundle_original_or_live(
        self,
        st: Dict[str, Any],
        ver: str,
        dm: ym.ParsedManifest,
        def_cdir: str,
        bname: str,
    ) -> bytes:
        """Read unmodified official source bundle bytes (using backup if source was itself modified)."""
        vb = self._get_ver_baseline(st, ver)
        b_rec = vb["bundles"].get(bname)
        if b_rec:
            bak_path = os.path.join(self.data_root, "backup", b_rec["orig_rel"])
            if os.path.isfile(bak_path):
                with open(bak_path, "rb") as f:
                    return f.read()
        b = dm.bundle_by_name.get(bname)
        if not b:
            raise ModesEngineError(f"未找到来源资源包: {bname}")
        _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
        if not os.path.isfile(dp):
            raise ModesEngineError(f"本地尚未缓存来源资源包 {bname}，请先在游戏中浏览对应界面")
        with open(dp, "rb") as f:
            return f.read()

    def _record_asset_dep_baseline(
        self,
        st: Dict[str, Any],
        ver: str,
        dm: ym.ParsedManifest,
        asset_path: str,
    ) -> None:
        vb = self._get_ver_baseline(st, ver)
        key = asset_path.lower()
        if key not in vb["asset_depends"]:
            ar = dm.find_asset_record(asset_path)
            if ar:
                vb["asset_depends"][key] = list(ar.depend_ids)

    def _get_orig_depend_ids(
        self,
        st: Dict[str, Any],
        ver: str,
        dm: ym.ParsedManifest,
        asset_path: str,
    ) -> List[int]:
        vb = self._get_ver_baseline(st, ver)
        key = asset_path.lower()
        if key in vb["asset_depends"]:
            return list(vb["asset_depends"][key])
        ar = dm.find_asset_record(asset_path)
        return list(ar.depend_ids) if ar else []

    def _save_custom_png(self, tag: str, png_bytes: bytes) -> str:
        return self._save_custom_binary(tag, png_bytes, ".png")

    def _save_custom_binary(self, tag: str, data: bytes, ext: str) -> str:
        os.makedirs(self.custom_store_dir, exist_ok=True)
        h = hashlib.md5(data).hexdigest()[:12]
        safe_tag = re.sub(r"[^A-Za-z0-9_\-]", "_", tag)
        ext_clean = ext if ext.startswith(".") else f".{ext}"
        fname = f"{safe_tag}_{h}{ext_clean}"
        fpath = os.path.join(self.custom_store_dir, fname)
        ge.atomic_write_bytes(fpath, data)
        return os.path.relpath(fpath, os.path.join(self.data_root, "backup"))

    def _load_custom_binary(self, rel_path: str) -> bytes:
        fpath = os.path.join(self.data_root, "backup", rel_path)
        if not os.path.isfile(fpath):
            raise ModesEngineError(f"找不到已保存的自定义资源缓存: {rel_path}")
        with open(fpath, "rb") as f:
            return f.read()

    def _load_custom_png(self, rel_path: str) -> bytes:
        return self._load_custom_binary(rel_path)

    def _get_autocard_skin_render_info(
        self,
        norm: str,
        ver: str,
        st: Dict[str, Any],
        dm: ym.ParsedManifest,
        def_cdir: str,
    ) -> Dict[str, set[str]]:
        """Auto-detect which AutoCard skins use Material-embedded textures, SceneCard textures, or Spine prefabs."""
        cache_key = (norm, ver)
        cached = self._ac_skin_info_cache.get(cache_key)
        if cached is not None:
            return cached

        mat_cards: set[str] = set()
        scene_cards: set[str] = set()
        spine_cards: set[str] = set()

        def _read_orig_if_cached(bname: str) -> Optional[bytes]:
            try:
                return self._read_source_bundle_original_or_live(st, ver, dm, def_cdir, bname)
            except Exception:
                return None

        mat_bytes = _read_orig_if_cached(mc.AUTOCARD_MATERIAL_BUNDLE)
        if mat_bytes:
            env = UnityPy.load(mat_bytes)
            for obj in env.objects:
                if obj.type.name == "Texture2D":
                    nm = str(obj.read().m_Name).lower()
                    if nm.startswith("card_"):
                        mat_cards.add(nm)

        sc_bytes = _read_orig_if_cached(mc.AUTOCARD_SCENE_CARD_PREFAB_BUNDLE)
        if sc_bytes:
            env = UnityPy.load(sc_bytes)
            for obj in env.objects:
                if obj.type.name == "Texture2D":
                    nm = str(obj.read().m_Name).lower()
                    if nm.startswith("card_"):
                        scene_cards.add(nm)

        ui_bytes = _read_orig_if_cached(mc.AUTOCARD_UI_CARD_PREFAB_BUNDLE)
        if ui_bytes:
            env = UnityPy.load(ui_bytes)
            ab_obj = next((o for o in env.objects if o.type.name == "AssetBundle"), None)
            if ab_obj is not None:
                ab = ab_obj.read()
                pid_map = {o.path_id: o for o in env.objects}
                for k, v in ab.m_Container:
                    kl = str(k).lower()
                    if "/card_" not in kl or not kl.endswith("_book.prefab"):
                        continue
                    root = pid_map.get(v.asset.path_id)
                    if not root or root.type.name != "GameObject":
                        continue
                    cid = os.path.basename(kl).replace("_book.prefab", "")
                    stack = [int(v.asset.path_id)]
                    seen: set[int] = set()
                    has_skel = False
                    while stack and not has_skel:
                        gpid = stack.pop()
                        if gpid in seen:
                            continue
                        seen.add(gpid)
                        go = pid_map.get(gpid)
                        if not go:
                            continue
                        gtt = go.read_typetree()
                        if "skeletongraphic" in str(gtt.get("m_Name", "")).lower():
                            has_skel = True
                            break
                        for comp in gtt.get("m_Component", []):
                            co = pid_map.get(comp["component"]["m_PathID"])
                            if co and co.type.name in ("Transform", "RectTransform"):
                                for ch in co.read_typetree().get("m_Children", []):
                                    tr = pid_map.get(ch["m_PathID"])
                                    if tr:
                                        stack.append(int(tr.read_typetree()["m_GameObject"]["m_PathID"]))
                    if has_skel:
                        spine_cards.add(cid)

        info = {"mat_cards": mat_cards, "scene_cards": scene_cards, "spine_cards": spine_cards}
        self._ac_skin_info_cache[cache_key] = info
        return info

    # ------------------------------------------------------------------
    # Transactional full replay of active entries onto DefaultPackage & ConfigPackage
    # ------------------------------------------------------------------
    def _reconcile(
        self,
        norm: str,
        st: Dict[str, Any],
        *,
        tag: str,
        log: LogFn = print,
    ) -> None:
        """Replay all active entries cleanly from official backups onto DefaultPackage & ConfigPackage."""
        ver, mp, hp, _, dm = ym.load_package_manifest(norm, mc.DEFAULT_PKG)
        _, def_cdir = ym.package_dirs(norm, mc.DEFAULT_PKG)
        vb = self._get_ver_baseline(st, ver)
        entries: List[Dict[str, Any]] = st.get("entries", [])

        # Plans accumulated per bundle
        # 1) Independent Spine replacements: bundle_name -> (src_bname, t_atlas_path, t_skel_path)
        spine_swaps: Dict[str, Tuple[str, str, str]] = {}
        # 2) In-bundle m_Container remaps: bundle_name -> {dst_key_lower: src_key_lower}
        container_remaps: Dict[str, Dict[str, str]] = {}
        # 3) Texture swaps inside bundles: bundle_name -> {dst_tex_name: (src_bundle_name, src_tex_name)}
        tex_swaps_plan: Dict[str, Dict[str, Tuple[str, str]]] = {}
        # 4) Custom PNG injections inside bundles: bundle_name -> {dst_tex_name: (custom_rel, (w,h), fit_mode, pma)}
        tex_custom_plan: Dict[str, Dict[str, Tuple[str, Tuple[int, int], str, bool]]] = {}
        # 5) Asset depend_ids overrides: asset_path_lower -> depend_ids
        asset_dep_overrides: Dict[str, List[int]] = {}
        # 6) AutoCard player action sync pairs: {target_player_id_int: source_player_id_int}
        player_action_syncs: Dict[int, int] = {}
        # 7) Master Somua DIY 9-part skin remaps: {target_somua_id: {part: source_id}}
        somua_diy_recipes: Dict[str, Dict[str, str]] = {}
        # 8) Somua dialogue ConfigPackage overrides (relative paths under backup/)
        dango_action_custom_rel: Optional[str] = None
        dango_story_custom_rel: Optional[str] = None
        # 9) AutoCard legendary Spine skin -> static petIcon fallback
        #    ui_card_static_plan: {card_res: (cards_bundle_name, card_res)}
        ui_card_static_plan: Dict[str, Tuple[str, str]] = {}
        scene_card_static_plan: set[str] = set()
        # 10) LittleHero full-spec DIY / Video / Audio / Subtitles
        #     lh_skel_alias_plan: {share_bundle_name: {new_anim: src_anim}}
        lh_skel_alias_plan: Dict[str, Dict[str, str]] = {}
        #     lh_meta_rewires: {shell_meta_bundle_name: model_meta_bundle_name}
        lh_meta_rewires: Dict[str, str] = {}
        #     lh_prefab_overrides: [{shell_res, model_res, video_clip_name}]
        lh_prefab_overrides: List[Dict[str, Any]] = []
        #     player_field_overrides: {target_id_int: {source_id, keep_res, ...}}
        player_field_overrides: Dict[int, Dict[str, Any]] = {}
        #     video_mp4_overrides: {clip_name: rel_path}
        video_mp4_overrides: Dict[str, str] = {}
        #     cv_audio_overrides: {bundle_name: {clip_name: rel_path}}
        cv_audio_overrides: Dict[str, Dict[str, str]] = {}
        #     cv_bundle_clones: {target_pid: {src_pid, custom_wavs: {clip_name: rel_path}}}
        cv_bundle_clones: Dict[str, Dict[str, Any]] = {}
        #     cv_clone_table_map: {target_pid_int: src_pid_int}
        cv_clone_table_map: Dict[int, int] = {}
        #     autocard_video_custom_rel: Optional[str]
        autocard_video_custom_rel: Optional[str] = None

        has_ac_card_entries = any(e.get("kind") in ("ac_card_swap", "ac_card_custom") for e in entries)
        ac_skin_info = (
            self._get_autocard_skin_render_info(norm, ver, st, dm, def_cdir)
            if has_ac_card_entries
            else {"mat_cards": set(), "scene_cards": set(), "spine_cards": set()}
        )
        ac_card_targets = {
            str(e["target"]).lower() for e in entries if e.get("kind") in ("ac_card_swap", "ac_card_custom")
        }

        def _append_asset_dep_bundle(asset_path: str, extra_bundle_id: int) -> None:
            self._record_asset_dep_baseline(st, ver, dm, asset_path)
            ap_low = asset_path.lower()
            cur_deps = list(asset_dep_overrides.get(ap_low, self._get_orig_depend_ids(st, ver, dm, asset_path)))
            if extra_bundle_id not in cur_deps:
                cur_deps.append(extra_bundle_id)
            asset_dep_overrides[ap_low] = cur_deps

        def _remap_card_skin_prefabs(t_card: str, s_card: str) -> None:
            for bname_p, fmt in (
                (mc.AUTOCARD_UI_CARD_PREFAB_BUNDLE, mc.AUTOCARD_UI_CARD_ASSET_FMT),
                (mc.AUTOCARD_UI_CARD_PREFAB_BUNDLE, mc.AUTOCARD_UI_CARD_BOOK_ASSET_FMT),
                (mc.AUTOCARD_SCENE_CARD_PREFAB_BUNDLE, mc.AUTOCARD_SCENE_CARD_ASSET_FMT),
            ):
                t_ap = fmt % t_card
                s_ap = fmt % s_card
                if dm.find_asset(t_ap) and dm.find_asset(s_ap):
                    container_remaps.setdefault(bname_p, {})[t_ap.lower()] = s_ap.lower()
                    self._record_asset_dep_baseline(st, ver, dm, t_ap)
                    asset_dep_overrides[t_ap.lower()] = self._get_orig_depend_ids(st, ver, dm, s_ap)

        for ent in entries:
            kind = ent.get("kind")
            opts = ent.get("options") or {}

            if kind == "sumo_swap":
                t_key = ent["target"]
                s_key = ent["source"]
                t_bn = f"art_ui_tuanzi_{t_key}"
                s_bn = f"art_ui_tuanzi_{s_key}"
                t_atlas = f"Assets/Art/Ui/assets/tuanzi/{t_key}/{t_key}_Atlas.asset"
                t_skel = f"Assets/Art/Ui/assets/tuanzi/{t_key}/{t_key}_SkeletonData.asset"
                s_atlas = f"Assets/Art/Ui/assets/tuanzi/{s_key}/{s_key}_Atlas.asset"
                s_skel = f"Assets/Art/Ui/assets/tuanzi/{s_key}/{s_key}_SkeletonData.asset"
                spine_swaps[t_bn] = (s_bn, t_atlas, t_skel)
                # Sync depend_ids for both atlas & skeletondata (handles dango_10 cleanly!)
                for t_ap, s_ap in ((t_atlas, s_atlas), (t_skel, s_skel)):
                    self._record_asset_dep_baseline(st, ver, dm, t_ap)
                    asset_dep_overrides[t_ap.lower()] = self._get_orig_depend_ids(st, ver, dm, s_ap)
                if opts.get("sync_portrait", True):
                    t_pid = opts.get("target_portrait_id")
                    s_pid = opts.get("source_portrait_id")
                    if t_pid and s_pid:
                        tex_swaps_plan.setdefault(mc.SOMUA_PORTRAIT_BUNDLE, {})[str(t_pid)] = (
                            mc.SOMUA_PORTRAIT_BUNDLE,
                            str(s_pid),
                        )

            elif kind == "sumo_portrait_swap":
                t_pid = ent["target"]
                s_pid = ent["source"]
                tex_swaps_plan.setdefault(mc.SOMUA_PORTRAIT_BUNDLE, {})[str(t_pid)] = (
                    mc.SOMUA_PORTRAIT_BUNDLE,
                    str(s_pid),
                )

            elif kind == "sumo_portrait_custom":
                t_pid = ent["target"]
                tex_custom_plan.setdefault(mc.SOMUA_PORTRAIT_BUNDLE, {})[str(t_pid)] = (
                    ent["custom_file"],
                    (512, 407),
                    "contain",
                    False,
                )

            elif kind == "sumo_spine_custom":
                t_key = ent["target"]
                t_bn = f"art_ui_tuanzi_{t_key}"
                t_tex = opts.get("tex_name") or t_key
                tex_custom_plan.setdefault(t_bn, {})[str(t_tex)] = (
                    ent["custom_file"],
                    (0, 0),
                    "stretch",
                    bool(opts.get("premultiply_alpha", True)),
                )

            elif kind == "sumo_master_tex_custom":
                tex_map = opts.get("tex_files") or {}
                pma = bool(opts.get("premultiply_alpha", True))
                if isinstance(tex_map, dict):
                    for tname, crel in tex_map.items():
                        if tname and crel:
                            tex_custom_plan.setdefault(ss.SOMUA_MASTER_BUNDLE, {})[str(tname)] = (
                                str(crel),
                                (0, 0),
                                "stretch",
                                pma,
                            )

            elif kind == "sumo_diy":
                t_sid = str(ent["target"])
                parts_map = opts.get("parts") or {}
                if isinstance(parts_map, dict):
                    somua_diy_recipes[t_sid] = {str(k): str(v or "") for k, v in parts_map.items()}
                if ent.get("custom_file") and opts.get("sync_portrait", True):
                    tex_custom_plan.setdefault(mc.SOMUA_PORTRAIT_BUNDLE, {})[t_sid] = (
                        ent["custom_file"],
                        (512, 407),
                        "somua_portrait",
                        False,
                    )

            elif kind == "sumo_dialogue_action":
                dango_action_custom_rel = ent.get("custom_file")

            elif kind == "sumo_dialogue_story":
                dango_story_custom_rel = ent.get("custom_file")

            elif kind == "ac_scene_swap":
                t_res = ent["target"]
                s_res = ent["source"]
                t_ap = mc.AUTOCARD_COMBATBOARD_ASSET_FMT % t_res
                s_ap = mc.AUTOCARD_COMBATBOARD_ASSET_FMT % s_res
                container_remaps.setdefault(mc.AUTOCARD_COMBATBOARD_BUNDLE, {})[t_ap.lower()] = s_ap.lower()
                self._record_asset_dep_baseline(st, ver, dm, t_ap)
                asset_dep_overrides[t_ap.lower()] = self._get_orig_depend_ids(st, ver, dm, s_ap)
                if opts.get("sync_preview", True):
                    tex_swaps_plan.setdefault(mc.AUTOCARD_SCENE_BG_BUNDLE, {})[t_res] = (
                        mc.AUTOCARD_SCENE_BG_BUNDLE,
                        s_res,
                    )

            elif kind == "ac_player_swap":
                t_res = opts["target_res"]
                s_res = opts["source_res"]
                t_id = str(ent["target"])
                s_id = str(ent["source"])
                t_ap = mc.AUTOCARD_LITTLEHERO_ASSET_FMT % t_res
                s_ap = mc.AUTOCARD_LITTLEHERO_ASSET_FMT % s_res
                container_remaps.setdefault(mc.AUTOCARD_LITTLEHERO_BUNDLE, {})[t_ap.lower()] = s_ap.lower()
                self._record_asset_dep_baseline(st, ver, dm, t_ap)
                asset_dep_overrides[t_ap.lower()] = self._get_orig_depend_ids(st, ver, dm, s_ap)
                if opts.get("sync_ui", True):
                    mp_map = tex_swaps_plan.setdefault(mc.AUTOCARD_MINIPET_BUNDLE, {})
                    for prefix in ("miniPet_", "miniPet_Bg_", "minPet_item_", "minpet_collection_"):
                        mp_map[f"{prefix}{t_id}"] = (mc.AUTOCARD_MINIPET_BUNDLE, f"{prefix}{s_id}")
                if opts.get("sync_actions", True) and t_id.isdigit() and s_id.isdigit():
                    player_action_syncs[int(t_id)] = int(s_id)

            elif kind == "ac_player_ui_custom":
                t_id = str(ent["target"])
                slot = str(opts.get("slot") or "miniPet")
                sz = tuple(opts.get("size") or (1280, 1280))
                fit_m = str(opts.get("fit_mode") or "contain")
                tex_custom_plan.setdefault(mc.AUTOCARD_MINIPET_BUNDLE, {})[f"{slot}_{t_id}"] = (
                    ent["custom_file"],
                    (int(sz[0]), int(sz[1])),
                    fit_m,
                    False,
                )

            elif kind == "ac_player_spine_custom":
                res_k = str(ent["target"])
                share_bn = mc.AUTOCARD_SPINE_CHAR_SHARE_FMT % res_k.lower()
                tex_map = opts.get("tex_files") or {}
                if isinstance(tex_map, dict) and tex_map:
                    for tname, crel in tex_map.items():
                        tex_custom_plan.setdefault(share_bn, {})[str(tname)] = (
                            str(crel),
                            (0, 0),
                            "stretch",
                            bool(opts.get("premultiply_alpha", True)),
                        )
                elif ent.get("custom_file"):
                    tname = str(opts.get("tex_name") or res_k)
                    tex_custom_plan.setdefault(share_bn, {})[tname] = (
                        ent["custom_file"],
                        (0, 0),
                        "stretch",
                        bool(opts.get("premultiply_alpha", True)),
                    )

            elif kind == "ac_video_custom":
                clip_name = str(ent["target"])
                if ent.get("custom_file"):
                    video_mp4_overrides[clip_name] = ent["custom_file"]

            elif kind == "ac_cv_subtitles":
                autocard_video_custom_rel = ent.get("custom_file")

            elif kind == "ac_cv_audio_custom":
                bn = str(opts.get("bundle_name") or (mc.AUTOCARD_CV_BUNDLE_FMT % str(ent["target"])))
                clip_name = str(opts.get("clip_name") or "")
                if clip_name and ent.get("custom_file"):
                    cv_audio_overrides.setdefault(bn, {})[clip_name] = ent["custom_file"]

            elif kind == "ac_player_diy":
                t_id = str(ent["target"])
                t_res = str(opts["target_orig_res"])
                m_res = str(opts["model_res"])
                sh_res = str(opts["shell_res"])
                sh_id = str(opts.get("shell_id") or "")
                m_id = str(opts.get("model_id") or "")
                alias_map = opts.get("anim_aliases") or {}
                video_mode = str(opts.get("video_mode") or "shell")
                cv_src_id = str(opts.get("cv_source_id") or "").strip()
                ui_src_id = str(opts.get("ui_source_id") or "").strip()
                custom_ui = opts.get("custom_ui_files") or {}
                custom_spine_files = opts.get("custom_spine_files") or {}
                custom_cv_wavs = opts.get("custom_cv_wavs") or {}

                # 1) Redirect target prefab -> shell prefab (if different)
                t_ap = mc.AUTOCARD_LITTLEHERO_ASSET_FMT % t_res
                sh_ap = mc.AUTOCARD_LITTLEHERO_ASSET_FMT % sh_res
                if t_res.lower() != sh_res.lower():
                    container_remaps.setdefault(mc.AUTOCARD_LITTLEHERO_BUNDLE, {})[t_ap.lower()] = sh_ap.lower()

                # 2) Target prefab depend_ids: preserve shell deps (+ model spine bundles when rewiring)
                merged_deps = list(self._get_orig_depend_ids(st, ver, dm, sh_ap))
                if sh_res.lower() != m_res.lower():
                    for extra_bn in (
                        mc.AUTOCARD_SPINE_CHAR_META_FMT % m_res.lower(),
                        mc.AUTOCARD_SPINE_CHAR_SHARE_FMT % m_res.lower(),
                    ):
                        eb = dm.bundle_by_name.get(extra_bn)
                        if eb and eb.index not in merged_deps:
                            merged_deps.append(eb.index)
                self._record_asset_dep_baseline(st, ver, dm, t_ap)
                asset_dep_overrides[t_ap.lower()] = merged_deps

                # 3) Clone missing animation aliases on model Spine .skel
                #    When using a different VFX shell, also auto-fill every AnimationReferenceAsset
                #    referenced by that shell's Timeline clips so no special action / attack stalls!
                m_share_bn = mc.AUTOCARD_SPINE_CHAR_SHARE_FMT % m_res.lower()
                alias_merged: Dict[str, str] = {
                    str(k): str(v) for k, v in (alias_map.items() if isinstance(alias_map, dict) else []) if k and v
                }
                if sh_res.lower() != m_res.lower():
                    sh_meta_bn = mc.AUTOCARD_SPINE_CHAR_META_FMT % sh_res.lower()
                    m_meta_bn = mc.AUTOCARD_SPINE_CHAR_META_FMT % m_res.lower()
                    sh_share_bn = mc.AUTOCARD_SPINE_CHAR_SHARE_FMT % sh_res.lower()
                    lh_meta_rewires[sh_meta_bn] = m_meta_bn

                    # Update DefaultPackage depend_ids for every AssetRecord inside shell meta bundle
                    sh_meta_b = dm.bundle_by_name.get(sh_meta_bn)
                    sh_share_b = dm.bundle_by_name.get(sh_share_bn)
                    m_share_b = dm.bundle_by_name.get(m_share_bn)
                    if sh_meta_b and m_share_b:
                        for ar in dm.asset_records:
                            if ar.bundle_id == sh_meta_b.index:
                                self._record_asset_dep_baseline(st, ver, dm, ar.asset_path)
                                orig_deps = list(vb["asset_depends"].get(ar.asset_path.lower(), ar.depend_ids))
                                new_deps: List[int] = []
                                replaced_dep = False
                                for did in orig_deps:
                                    if sh_share_b and did == sh_share_b.index:
                                        if m_share_b.index not in new_deps:
                                            new_deps.append(m_share_b.index)
                                        replaced_dep = True
                                    elif did not in new_deps:
                                        new_deps.append(did)
                                if not replaced_dep and m_share_b.index not in new_deps:
                                    new_deps.append(m_share_b.index)
                                asset_dep_overrides[ar.asset_path.lower()] = new_deps

                    # Auto-fill any AnimationReferenceAsset names present in shell meta bundle
                    sh_meta_bytes = self._read_source_bundle_original_or_live(st, ver, dm, def_cdir, sh_meta_bn)
                    shell_anim_names = _list_littlehero_meta_anim_names(sh_meta_bytes)
                    model_share_bytes = self._read_source_bundle_original_or_live(st, ver, dm, def_cdir, m_share_bn)
                    model_avail_anims: List[str] = []
                    env_ms = UnityPy.load(model_share_bytes)
                    for obj in env_ms.objects:
                        if obj.type.name == "TextAsset":
                            tn, pl = ss.extract_textasset_raw_bytes(obj)
                            if tn.lower().endswith(".skel"):
                                model_avail_anims = lhs.list_spine4_animations(pl)
                                break
                    avail_set = set(model_avail_anims)
                    fallback_first = model_avail_anims[0] if model_avail_anims else "stay"

                    def _pick_src(cands: Sequence[str]) -> str:
                        for c in cands:
                            if c in avail_set:
                                return c
                        return fallback_first

                    for aname in shell_anim_names:
                        if aname in avail_set or aname in alias_merged:
                            continue
                        al = aname.lower()
                        if al == "hit":
                            alias_merged[aname] = _pick_src(("injured", "attack", "stay"))
                        elif al in ("attack", "attack_sp", "skill_end"):
                            alias_merged[aname] = _pick_src(("attack", "walk", "stay"))
                        elif al == "walk":
                            alias_merged[aname] = _pick_src(("walk", "stay"))
                        elif al in ("spact_1", "spect_1"):
                            alias_merged[aname] = _pick_src(("walk", "stay", "attack"))
                        elif al in ("spact_2", "spect_2"):
                            alias_merged[aname] = _pick_src(("attack", "walk", "stay"))
                        else:
                            alias_merged[aname] = _pick_src(("stay", "walk", "attack"))

                if alias_merged:
                    lh_skel_alias_plan.setdefault(m_share_bn, {}).update(alias_merged)

                # 4) Overlay custom Spine texture(s) if provided
                for tn, crel in custom_spine_files.items():
                    if crel:
                        tex_custom_plan.setdefault(m_share_bn, {})[str(tn)] = (str(crel), (0, 0), "stretch", True)

                # 5) Determine video override
                preset_vid_name = ""
                if video_mode.startswith("preset:"):
                    preset_vid_name = video_mode.split(":", 1)[1].strip()
                elif video_mode == "custom" and ent.get("custom_video_file"):
                    # Replace shell's own video clip (or diduo clip if shell has none)
                    sh_clip = lhs.LH_VIDEO_BY_PLAYER_ID.get(sh_id, "")
                    if sh_clip:
                        video_mp4_overrides[sh_clip] = ent["custom_video_file"]

                # 6) Keep shell.prefab & all Timelines pointing at shell's own SkeletonDataAsset!
                #    Only patch shell prefab if overriding the VideoPlayer clip with another preset clip.
                if preset_vid_name:
                    lh_prefab_overrides.append(
                        {
                            "shell_res": sh_res,
                            "model_res": "",
                            "video_clip_name": preset_vid_name,
                        }
                    )

                # 7) UI 4 textures (optional follow ui_src_id + optional per-slot custom image)
                if ui_src_id and ui_src_id != t_id:
                    mp_map = tex_swaps_plan.setdefault(mc.AUTOCARD_MINIPET_BUNDLE, {})
                    for prefix, _, _, _ in lhs.LH_UI_SLOTS:
                        mp_map[f"{prefix}_{t_id}"] = (mc.AUTOCARD_MINIPET_BUNDLE, f"{prefix}_{ui_src_id}")
                for slot, crel in custom_ui.items():
                    slot_meta = next((x for x in lhs.LH_UI_SLOTS if x[0] == slot), None)
                    if slot_meta and crel:
                        tex_custom_plan.setdefault(mc.AUTOCARD_MINIPET_BUNDLE, {})[f"{slot}_{t_id}"] = (
                            str(crel),
                            slot_meta[2],
                            slot_meta[3],
                            False,
                        )

                # 8) autocardPlayer.bytes: inherit shell's action slots / rarity tier while keeping target_orig_res!
                if t_id.isdigit() and sh_id.isdigit() and t_id != sh_id:
                    player_field_overrides[int(t_id)] = {
                        "source_id": int(sh_id),
                        "keep_res": t_res,
                    }

                # 9) CV voice cloning (works even for #1 bubuzhongzi which has no official CV bundle!)
                if cv_src_id:
                    cv_bundle_clones[t_id] = {
                        "src_pid": cv_src_id,
                        "custom_wavs": {str(k): str(v) for k, v in custom_cv_wavs.items() if k and v},
                    }
                    if t_id.isdigit() and cv_src_id.isdigit():
                        cv_clone_table_map[int(t_id)] = int(cv_src_id)

            elif kind == "ac_card_swap":
                t_res = ent["target"]
                s_res = ent["source"]
                t_hit = dm.find_asset(mc.AUTOCARD_CARD_ASSET_FMT % t_res)
                s_hit = dm.find_asset(mc.AUTOCARD_CARD_ASSET_FMT % s_res)
                if not t_hit or not s_hit:
                    raise ModesEngineError(f"未在清单中定位到卡面资源: {t_res} / {s_res}")
                t_cards_bn = t_hit[1].name
                s_cards_bn = s_hit[1].name
                tex_swaps_plan.setdefault(t_cards_bn, {})[t_res] = (s_cards_bn, s_res)

                tl, sl = t_res.lower(), s_res.lower()
                # Epic foil skin: Texture2D is embedded directly inside autocard_material bundle
                if tl in ac_skin_info["mat_cards"] and dm.bundle_by_name.get(mc.AUTOCARD_MATERIAL_BUNDLE):
                    tex_swaps_plan.setdefault(mc.AUTOCARD_MATERIAL_BUNDLE, {})[t_res] = (s_cards_bn, s_res)
                    if sl in ac_skin_info["spine_cards"] and sl not in ac_card_targets:
                        _remap_card_skin_prefabs(t_res, s_res)
                # Special classic skin (e.g. card_50005): embedded Texture2D inside SceneCardPrefab bundle
                if tl in ac_skin_info["scene_cards"] and dm.bundle_by_name.get(mc.AUTOCARD_SCENE_CARD_PREFAB_BUNDLE):
                    tex_swaps_plan.setdefault(mc.AUTOCARD_SCENE_CARD_PREFAB_BUNDLE, {})[t_res] = (s_cards_bn, s_res)
                # Legendary Spine skin (card_50004 / 50009 / 50020): swap Spine prefab or switch to static Sprite
                if tl in ac_skin_info["spine_cards"]:
                    if sl in ac_skin_info["spine_cards"] and sl not in ac_card_targets:
                        _remap_card_skin_prefabs(t_res, s_res)
                    else:
                        ui_card_static_plan[t_res] = (t_cards_bn, t_res)
                        scene_card_static_plan.add(t_res)
                        for fmt in (mc.AUTOCARD_UI_CARD_ASSET_FMT, mc.AUTOCARD_UI_CARD_BOOK_ASSET_FMT):
                            if dm.find_asset(fmt % t_res):
                                _append_asset_dep_bundle(fmt % t_res, t_hit[1].index)

            elif kind == "ac_card_custom":
                t_res = ent["target"]
                t_hit = dm.find_asset(mc.AUTOCARD_CARD_ASSET_FMT % t_res)
                if not t_hit:
                    raise ModesEngineError(f"未在清单中定位到目标卡面: {t_res}")
                t_cards_bn = t_hit[1].name
                custom_spec = (ent["custom_file"], (340, 512), "cover", False)
                tex_custom_plan.setdefault(t_cards_bn, {})[t_res] = custom_spec

                tl = t_res.lower()
                if tl in ac_skin_info["mat_cards"] and dm.bundle_by_name.get(mc.AUTOCARD_MATERIAL_BUNDLE):
                    tex_custom_plan.setdefault(mc.AUTOCARD_MATERIAL_BUNDLE, {})[t_res] = custom_spec
                if tl in ac_skin_info["scene_cards"] and dm.bundle_by_name.get(mc.AUTOCARD_SCENE_CARD_PREFAB_BUNDLE):
                    tex_custom_plan.setdefault(mc.AUTOCARD_SCENE_CARD_PREFAB_BUNDLE, {})[t_res] = custom_spec
                if tl in ac_skin_info["spine_cards"]:
                    ui_card_static_plan[t_res] = (t_cards_bn, t_res)
                    scene_card_static_plan.add(t_res)
                    for fmt in (mc.AUTOCARD_UI_CARD_ASSET_FMT, mc.AUTOCARD_UI_CARD_BOOK_ASSET_FMT):
                        if dm.find_asset(fmt % t_res):
                            _append_asset_dep_bundle(fmt % t_res, t_hit[1].index)

            elif kind == "ac_role_swap":
                t_id = str(ent["target"])
                s_id = str(ent["source"])
                t_bn = f"art_autocard_spine_roles_role{t_id}_ani"
                s_bn = f"art_autocard_spine_roles_role{s_id}_ani"
                if dm.bundle_by_name.get(t_bn) and dm.bundle_by_name.get(s_bn):
                    t_atlas = f"Assets/Art/AutoCard/Spine/roles/role{t_id}_ani/role{t_id}_ani_Atlas.asset"
                    t_skel = f"Assets/Art/AutoCard/Spine/roles/role{t_id}_ani/role{t_id}_ani_SkeletonData.asset"
                    s_atlas = f"Assets/Art/AutoCard/Spine/roles/role{s_id}_ani/role{s_id}_ani_Atlas.asset"
                    s_skel = f"Assets/Art/AutoCard/Spine/roles/role{s_id}_ani/role{s_id}_ani_SkeletonData.asset"
                    spine_swaps[t_bn] = (s_bn, t_atlas, t_skel)
                    for t_ap, s_ap in ((t_atlas, s_atlas), (t_skel, s_skel)):
                        self._record_asset_dep_baseline(st, ver, dm, t_ap)
                        asset_dep_overrides[t_ap.lower()] = self._get_orig_depend_ids(st, ver, dm, s_ap)
                if opts.get("sync_ui", True):
                    if dm.find_asset(f"Assets/Art/AutoCard/Texture/roles/card/role_{t_id}.png") and dm.find_asset(
                        f"Assets/Art/AutoCard/Texture/roles/card/role_{s_id}.png"
                    ):
                        tex_swaps_plan.setdefault(mc.AUTOCARD_ROLE_CARD_BUNDLE, {})[f"role_{t_id}"] = (
                            mc.AUTOCARD_ROLE_CARD_BUNDLE,
                            f"role_{s_id}",
                        )
                    if dm.find_asset(f"Assets/Art/AutoCard/Texture/roles/head/head_{t_id}.png") and dm.find_asset(
                        f"Assets/Art/AutoCard/Texture/roles/head/head_{s_id}.png"
                    ):
                        tex_swaps_plan.setdefault(mc.AUTOCARD_ROLE_HEAD_BUNDLE, {})[f"head_{t_id}"] = (
                            mc.AUTOCARD_ROLE_HEAD_BUNDLE,
                            f"head_{s_id}",
                        )

            elif kind == "ac_role_custom":
                t_id = str(ent["target"])
                slot = opts.get("slot", "card")
                if slot == "head":
                    tex_custom_plan.setdefault(mc.AUTOCARD_ROLE_HEAD_BUNDLE, {})[f"head_{t_id}"] = (
                        ent["custom_file"],
                        (128, 128),
                        "cover",
                        False,
                    )
                else:
                    tex_custom_plan.setdefault(mc.AUTOCARD_ROLE_CARD_BUNDLE, {})[f"role_{t_id}"] = (
                        ent["custom_file"],
                        (352, 512),
                        "cover",
                        False,
                    )

        # All bundles touched either now or previously recorded in baseline for this version
        active_bundles = (
            set(spine_swaps.keys())
            | set(container_remaps.keys())
            | set(tex_swaps_plan.keys())
            | set(tex_custom_plan.keys())
        )
        if somua_diy_recipes:
            active_bundles.add(ss.SOMUA_MASTER_BUNDLE)
        if ui_card_static_plan and dm.bundle_by_name.get(mc.AUTOCARD_UI_CARD_PREFAB_BUNDLE):
            active_bundles.add(mc.AUTOCARD_UI_CARD_PREFAB_BUNDLE)
        if scene_card_static_plan and dm.bundle_by_name.get(mc.AUTOCARD_SCENE_CARD_PREFAB_BUNDLE):
            active_bundles.add(mc.AUTOCARD_SCENE_CARD_PREFAB_BUNDLE)
        if lh_skel_alias_plan:
            active_bundles.update(lh_skel_alias_plan.keys())
        if lh_meta_rewires:
            active_bundles.update(lh_meta_rewires.keys())
        if lh_prefab_overrides and dm.bundle_by_name.get(mc.AUTOCARD_LITTLEHERO_BUNDLE):
            active_bundles.add(mc.AUTOCARD_LITTLEHERO_BUNDLE)
        if video_mp4_overrides and dm.bundle_by_name.get(mc.AUTOCARD_VIDEO_BUNDLE):
            active_bundles.add(mc.AUTOCARD_VIDEO_BUNDLE)
        if cv_audio_overrides:
            active_bundles.update(bn for bn in cv_audio_overrides.keys() if dm.bundle_by_name.get(bn))
        # Official CV bundles replaced via cv_bundle_clones
        official_cv_clone_bns: Dict[str, str] = {}
        virtual_cv_clone_pids: List[str] = []
        for t_pid in sorted(cv_bundle_clones.keys()):
            cbn = mc.AUTOCARD_CV_BUNDLE_FMT % t_pid
            if dm.bundle_by_name.get(cbn) and cbn not in set(vb.get("added_bundles") or []):
                active_bundles.add(cbn)
                official_cv_clone_bns[cbn] = t_pid
            else:
                virtual_cv_clone_pids.append(t_pid)

        prev_bundles = set(vb["bundles"].keys())
        all_involved = active_bundles | prev_bundles

        bundle_updates: Dict[str, Tuple[str, str, int]] = {}
        manifest_changed = False

        # First ensure backups exist for all active target bundles BEFORE modifying anything
        orig_cache: Dict[str, bytes] = {}
        for bname in sorted(active_bundles):
            orig_cache[bname] = self._ensure_bundle_baseline(st, ver, dm, def_cdir, bname)

        # Build each active bundle fresh from its official backup (skip if bundle rule signature unchanged!)
        import json as _json
        built_sigs: Dict[str, Any] = vb.setdefault("built_sigs", {})
        for bname in sorted(active_bundles):
            rule_obj = {
                "spine": spine_swaps.get(bname),
                "container": sorted(container_remaps.get(bname, {}).items()),
                "tex_swaps": sorted(tex_swaps_plan.get(bname, {}).items()),
                "tex_custom": sorted(
                    (k, (v[0], list(v[1]), v[2], v[3]))
                    for k, v in tex_custom_plan.get(bname, {}).items()
                ),
                "somua_diy": sorted((k, sorted(v.items())) for k, v in somua_diy_recipes.items())
                if bname == ss.SOMUA_MASTER_BUNDLE
                else None,
                "somua_diy_v": 2 if (bname == ss.SOMUA_MASTER_BUNDLE and somua_diy_recipes) else None,
                "ui_card_static": sorted(ui_card_static_plan.items())
                if bname == mc.AUTOCARD_UI_CARD_PREFAB_BUNDLE
                else None,
                "scene_card_static": sorted(scene_card_static_plan)
                if bname == mc.AUTOCARD_SCENE_CARD_PREFAB_BUNDLE
                else None,
                "lh_skel_alias": sorted(lh_skel_alias_plan[bname].items())
                if bname in lh_skel_alias_plan
                else None,
                "lh_meta_rewire": lh_meta_rewires.get(bname)
                if bname in lh_meta_rewires
                else None,
                "lh_diy_v": 2
                if (bname == mc.AUTOCARD_LITTLEHERO_BUNDLE and any(e.get("kind") == "ac_player_diy" for e in entries))
                else None,
                "lh_prefab_ov": lh_prefab_overrides
                if bname == mc.AUTOCARD_LITTLEHERO_BUNDLE and lh_prefab_overrides
                else None,
                "video_mp4_ov": sorted(video_mp4_overrides.items())
                if bname == mc.AUTOCARD_VIDEO_BUNDLE and video_mp4_overrides
                else None,
                "cv_audio_ov": sorted(cv_audio_overrides[bname].items())
                if bname in cv_audio_overrides
                else None,
                "cv_clone_ov": cv_bundle_clones.get(official_cv_clone_bns[bname])
                if bname in official_cv_clone_bns
                else None,
            }
            sig = hashlib.sha256(
                _json.dumps(rule_obj, sort_keys=True, ensure_ascii=False).encode("utf-8")
            ).hexdigest()
            cached_sig = built_sigs.get(bname)
            cur_b = dm.bundle_by_name.get(bname)
            if (
                cached_sig
                and cached_sig.get("sig") == sig
                and cur_b
                and cur_b.fhash == cached_sig.get("fhash")
                and os.path.isfile(ym.bundle_cache_paths(def_cdir, cur_b.fhash)[1])
            ):
                continue

            data = orig_cache[bname]

            if bname in spine_swaps:
                s_bn, t_atlas, t_skel = spine_swaps[bname]
                src_bytes = self._read_source_bundle_original_or_live(st, ver, dm, def_cdir, s_bn)
                data = _retarget_spine_bundle_bytes(src_bytes, bname, t_atlas, t_skel)

            if bname in official_cv_clone_bns:
                t_pid = official_cv_clone_bns[bname]
                clone_spec = cv_bundle_clones[t_pid]
                src_cv_bn = mc.AUTOCARD_CV_BUNDLE_FMT % clone_spec["src_pid"]
                src_cv_bytes = self._read_source_bundle_original_or_live(st, ver, dm, def_cdir, src_cv_bn)
                wav_ov = {cn: self._load_custom_binary(rel) for cn, rel in (clone_spec.get("custom_wavs") or {}).items()}
                data, _ = lhs.retarget_cv_bundle_bytes(src_cv_bytes, t_pid, clone_spec["src_pid"], wav_ov or None)

            if bname in cv_audio_overrides:
                wav_ov = {cn: self._load_custom_binary(rel) for cn, rel in cv_audio_overrides[bname].items()}
                data = lhs.patch_audioclips_in_bundle(data, wav_ov)

            if bname in container_remaps:
                data = _remap_container_keys_in_bundle(data, container_remaps[bname])

            if bname in lh_meta_rewires:
                m_meta_bytes = self._read_source_bundle_original_or_live(st, ver, dm, def_cdir, lh_meta_rewires[bname])
                data, _ = _rewire_littlehero_meta_bundle(data, m_meta_bytes)

            if bname == mc.AUTOCARD_LITTLEHERO_BUNDLE and lh_prefab_overrides:
                vid_cab = ""
                vid_pids: Dict[str, int] = {}
                if any(ov.get("video_clip_name") for ov in lh_prefab_overrides):
                    vb_bytes = orig_cache.get(mc.AUTOCARD_VIDEO_BUNDLE) or self._read_source_bundle_original_or_live(
                        st, ver, dm, def_cdir, mc.AUTOCARD_VIDEO_BUNDLE
                    )
                    vid_cab, vid_pids = _get_video_bundle_cab_and_clip_pids(vb_bytes)
                resolved_ovs: List[Dict[str, Any]] = []
                for ov in lh_prefab_overrides:
                    m_refs = None
                    if ov.get("model_res"):
                        meta_bn = mc.AUTOCARD_SPINE_CHAR_META_FMT % ov["model_res"].lower()
                        meta_bytes = self._read_source_bundle_original_or_live(st, ver, dm, def_cdir, meta_bn)
                        m_refs = _extract_littlehero_spine_refs(meta_bytes)
                    v_pid = None
                    if ov.get("video_clip_name"):
                        v_pid = vid_pids.get(ov["video_clip_name"].lower())
                    resolved_ovs.append(
                        {
                            "shell_res": ov["shell_res"],
                            "model_refs": m_refs,
                            "video_cab": vid_cab if v_pid is not None else "",
                            "video_clip_pid": v_pid,
                        }
                    )
                data = _patch_littlehero_prefab_bones_and_video(data, resolved_ovs)

            if bname == mc.AUTOCARD_VIDEO_BUNDLE and video_mp4_overrides:
                mp4_map = {cn: self._load_custom_binary(rel) for cn, rel in video_mp4_overrides.items()}
                data = lhs.patch_videoclips_in_bundle(data, mp4_map)

            if bname in tex_swaps_plan or bname in tex_custom_plan:
                resolved_swaps: Dict[str, Tuple[bytes, str]] = {}
                for dst_tex, (src_bn, src_tex) in tex_swaps_plan.get(bname, {}).items():
                    s_bytes = self._read_source_bundle_original_or_live(st, ver, dm, def_cdir, src_bn)
                    resolved_swaps[dst_tex] = (s_bytes, src_tex)
                resolved_custom: Dict[str, Tuple[bytes, Tuple[int, int], str, bool]] = {}
                for dst_tex, (crel, tsize, fit_m, pma) in tex_custom_plan.get(bname, {}).items():
                    resolved_custom[dst_tex] = (self._load_custom_png(crel), tsize, fit_m, pma)
                data = _patch_textures_in_bundle(data, resolved_swaps, resolved_custom)

            if bname in lh_skel_alias_plan:
                env_s = UnityPy.load(data)
                patched_lh_skel = False
                for obj in env_s.objects:
                    if obj.type.name != "TextAsset":
                        continue
                    tname, payload = ss.extract_textasset_raw_bytes(obj)
                    if tname.lower().endswith(".skel"):
                        new_skel = lhs.clone_spine4_animations(payload, lh_skel_alias_plan[bname])
                        if new_skel != payload:
                            ss.set_textasset_raw_bytes(obj, new_skel)
                        patched_lh_skel = True
                        break
                if not patched_lh_skel:
                    raise ModesEngineError(f"小小精灵 Spine 包 {bname} 中未找到 .skel 文件")
                data = bytes(env_s.file.save(packer="lz4"))

            if bname == mc.AUTOCARD_UI_CARD_PREFAB_BUNDLE and ui_card_static_plan:
                resolved_ui_static: Dict[str, Tuple[str, int]] = {}
                for card_res, (cards_bn, sp_name) in ui_card_static_plan.items():
                    c_bytes = orig_cache.get(cards_bn) or self._read_source_bundle_original_or_live(
                        st, ver, dm, def_cdir, cards_bn
                    )
                    resolved_ui_static[card_res] = _extract_bundle_cab_and_sprite_pid(c_bytes, sp_name)
                data = _patch_autocard_ui_prefabs_to_static(data, resolved_ui_static)

            if bname == mc.AUTOCARD_SCENE_CARD_PREFAB_BUNDLE and scene_card_static_plan:
                data = _patch_autocard_scene_prefabs_to_static(data, sorted(scene_card_static_plan))

            if bname == ss.SOMUA_MASTER_BUNDLE and somua_diy_recipes:
                env_m = UnityPy.load(data)
                patched_skel = False
                for obj in env_m.objects:
                    if obj.type.name != "TextAsset":
                        continue
                    tname, payload = ss.extract_textasset_raw_bytes(obj)
                    if tname == "somua.skel":
                        new_skel = ss.remap_somua_skel_bytes(payload, somua_diy_recipes)
                        ss.set_textasset_raw_bytes(obj, new_skel)
                        patched_skel = True
                        break
                if not patched_skel:
                    raise ModesEngineError("somuamodel 资源包中未找到 somua.skel")
                data = bytes(env_m.file.save(packer="lz4"))

            fh, fc, fsz = self._write_cache_bundle(def_cdir, data)
            bundle_updates[bname] = (fh, fc, fsz)
            built_sigs[bname] = {
                "sig": sig,
                "fhash": fh,
                "fcrc": fc,
                "fsize": fsz,
                "diy_v": 2 if (bname == ss.SOMUA_MASTER_BUNDLE and somua_diy_recipes) else 0,
            }
            manifest_changed = True

        # Handle virtual CV bundles (for LittleHeroes like #1 bubuzhongzi with no official CV bundle)
        prev_added_bundles = list(vb.get("added_bundles") or [])
        prev_added_assets = list(vb.get("added_assets") or [])
        extra_bundles: List[ym.BundleRecord] = []
        extra_assets: List[ym.AssetRecord] = []
        new_added_bundles: List[str] = []
        new_added_assets: List[str] = []

        # Base bundle index for newly appended virtual bundles (excluding previously added ones)
        base_bundle_count = sum(1 for b in dm.bundles if b.name not in set(prev_added_bundles))
        for idx_off, t_pid in enumerate(virtual_cv_clone_pids):
            clone_spec = cv_bundle_clones[t_pid]
            src_pid = clone_spec["src_pid"]
            vbn = mc.AUTOCARD_CV_BUNDLE_FMT % t_pid
            src_cv_bn = mc.AUTOCARD_CV_BUNDLE_FMT % src_pid
            src_b = dm.bundle_by_name.get(src_cv_bn)
            if not src_b:
                continue
            rule_obj = {"virtual_cv": True, "t_pid": t_pid, "src_pid": src_pid, "custom_wavs": sorted((clone_spec.get("custom_wavs") or {}).items())}
            sig = hashlib.sha256(_json.dumps(rule_obj, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
            cached_sig = built_sigs.get(vbn)
            cur_b = dm.bundle_by_name.get(vbn)
            if (
                cached_sig
                and cached_sig.get("sig") == sig
                and cur_b
                and cur_b.fhash == cached_sig.get("fhash")
                and os.path.isfile(ym.bundle_cache_paths(def_cdir, cur_b.fhash)[1])
            ):
                # Keep existing virtual bundle & its assets intact (reindex cleanly if earlier virtual bundle was removed)
                new_added_bundles.append(vbn)
                vbid = base_bundle_count + idx_off
                if cur_b.index != vbid:
                    manifest_changed = True
                extra_bundles.append(
                    ym.BundleRecord(
                        index=vbid,
                        name=cur_b.name,
                        unity_crc=cur_b.unity_crc,
                        fhash=cur_b.fhash,
                        fcrc=cur_b.fcrc,
                        fsize=cur_b.fsize,
                        is_raw=cur_b.is_raw,
                        load_method=cur_b.load_method,
                        tags=list(cur_b.tags),
                        ref_ids=list(cur_b.ref_ids),
                        off=0,
                        fhash_off=0,
                        fcrc_off=0,
                        fsize_off=0,
                    )
                )
                for ar in dm.asset_records:
                    if ar.bundle_id == cur_b.index:
                        extra_assets.append(
                            ym.AssetRecord(
                                address=ar.address,
                                asset_path=ar.asset_path,
                                asset_guid=ar.asset_guid,
                                bundle_id=vbid,
                                depend_ids=list(ar.depend_ids),
                            )
                        )
                        new_added_assets.append(ar.asset_path.lower())
                continue

            src_cv_bytes = self._read_source_bundle_original_or_live(st, ver, dm, def_cdir, src_cv_bn)
            wav_ov = {cn: self._load_custom_binary(rel) for cn, rel in (clone_spec.get("custom_wavs") or {}).items()}
            vdata, asset_paths = lhs.retarget_cv_bundle_bytes(src_cv_bytes, t_pid, src_pid, wav_ov or None)
            fh, fc, fsz = self._write_cache_bundle(def_cdir, vdata)
            vbid = base_bundle_count + idx_off
            extra_bundles.append(
                ym.BundleRecord(
                    index=vbid,
                    name=vbn,
                    unity_crc=src_b.unity_crc,
                    fhash=fh,
                    fcrc=fc,
                    fsize=fsz,
                    is_raw=src_b.is_raw,
                    load_method=src_b.load_method,
                    tags=list(src_b.tags),
                    ref_ids=[],
                    off=0,
                    fhash_off=0,
                    fcrc_off=0,
                    fsize_off=0,
                )
            )
            new_added_bundles.append(vbn)
            for ap_low in asset_paths:
                # Match casing style from manifest if possible; YooAsset DefaultPackage uses lowercase address/path
                src_ap = ap_low.replace(f"/littlehero/{t_pid}/", f"/littlehero/{src_pid}/")
                src_ar = dm.find_asset_record(src_ap)
                exact_path = (
                    src_ar.asset_path.replace(f"/{src_pid}/", f"/{t_pid}/")
                    if src_ar
                    else ap_low
                )
                extra_assets.append(
                    ym.AssetRecord(
                        address=src_ar.address.replace(f"/{src_pid}/", f"/{t_pid}/") if (src_ar and src_ar.address) else "",
                        asset_path=exact_path,
                        asset_guid="",
                        bundle_id=vbid,
                        depend_ids=[],
                    )
                )
                new_added_assets.append(exact_path.lower())
            built_sigs[vbn] = {"sig": sig, "fhash": fh, "fcrc": fc, "fsize": fsz, "virtual": True}
            manifest_changed = True

        # Detect removed virtual bundles / assets (critical for byte-exact restore!)
        rm_virtual_bundles = set(prev_added_bundles) - set(new_added_bundles)
        rm_virtual_assets = set(prev_added_assets) - set(new_added_assets)
        if rm_virtual_bundles or rm_virtual_assets:
            manifest_changed = True
            for rbn in rm_virtual_bundles:
                built_sigs.pop(rbn, None)

        # Any bundle that was previously modified but now has 0 active rules -> restore to official original!
        restored_bundles: List[str] = []
        for bname in sorted(prev_bundles - active_bundles):
            brec = vb["bundles"][bname]
            orig_bak = os.path.join(self.data_root, "backup", brec["orig_rel"])
            if os.path.isfile(orig_bak):
                bdir, dpath, ipath = ym.bundle_cache_paths(def_cdir, brec["orig_fhash"])
                os.makedirs(bdir, exist_ok=True)
                ge.atomic_copy_file(orig_bak, dpath)
                ge.atomic_write_bytes(ipath, ym.build_cache_info_bytes(brec["orig_fcrc"], brec["orig_fsize"]))
            bundle_updates[bname] = (brec["orig_fhash"], brec["orig_fcrc"], int(brec["orig_fsize"]))
            restored_bundles.append(bname)
            manifest_changed = True

        # Asset depend_ids: restore any previously overridden asset_path that is no longer active
        final_dep_updates: Dict[str, List[int]] = {}
        for ap_low, orig_deps in list(vb["asset_depends"].items()):
            if ap_low in asset_dep_overrides:
                final_dep_updates[ap_low] = asset_dep_overrides[ap_low]
                manifest_changed = True
            else:
                final_dep_updates[ap_low] = list(orig_deps)
                del vb["asset_depends"][ap_low]
                manifest_changed = True

        if manifest_changed:
            self._snapshot_manifest(f"extra_{tag}", mp, hp)
            new_manifest_bytes = ym.rebuild_manifest_bytes(
                dm,
                bundle_updates=bundle_updates,
                asset_depend_updates=final_dep_updates,
                extra_bundles=extra_bundles or None,
                extra_assets=extra_assets or None,
                remove_bundle_names=set(prev_added_bundles) or None,
                remove_asset_paths_lower=set(prev_added_assets) or None,
            )
            ge.atomic_write_bytes(mp, new_manifest_bytes)
            ge.atomic_write_bytes(hp, ym.compute_md5(new_manifest_bytes).encode("ascii"))

        vb["added_bundles"] = new_added_bundles
        vb["added_assets"] = new_added_assets

        for bname in restored_bundles:
            vb["bundles"].pop(bname, None)
            vb.get("built_sigs", {}).pop(bname, None)

        # Reconcile ConfigPackage tables (autocardPlayer, autoCardVideo, SomuaModelConfig, dangoAction, dangoStory)
        self._reconcile_config_package(
            norm,
            st,
            player_action_syncs,
            player_field_overrides=player_field_overrides,
            cv_clone_table_map=cv_clone_table_map,
            autocard_video_custom_rel=autocard_video_custom_rel,
            somua_diy_recipes=somua_diy_recipes,
            dango_action_custom_rel=dango_action_custom_rel,
            dango_story_custom_rel=dango_story_custom_rel,
            tag=tag,
            log=log,
        )

        if (
            not vb["bundles"]
            and not vb["asset_depends"]
            and not vb.get("added_bundles")
            and not vb.get("added_assets")
            and not vb.get("config_autocard_player")
        ):
            st["baselines"].pop(ver, None)

        self._save_state(st)

    def _reconcile_config_package(
        self,
        norm: str,
        st: Dict[str, Any],
        sync_map: Dict[int, int],
        *,
        player_field_overrides: Optional[Dict[int, Dict[str, Any]]] = None,
        cv_clone_table_map: Optional[Dict[int, int]] = None,
        autocard_video_custom_rel: Optional[str] = None,
        somua_diy_recipes: Optional[Dict[str, Dict[str, str]]] = None,
        dango_action_custom_rel: Optional[str] = None,
        dango_story_custom_rel: Optional[str] = None,
        tag: str,
        log: LogFn = print,
    ) -> None:
        """Reconcile ConfigPackage TextAssets (autocardPlayer, autoCardVideo, SomuaModelConfig, dangoAction, dangoStory)."""
        cfg_ver, cfg_mp, cfg_hp, cfg_raw, cfg_m = ym.load_package_manifest(norm, mc.CONFIG_PKG)
        _, cfg_cdir = ym.package_dirs(norm, mc.CONFIG_PKG)
        if not cfg_m.bundles:
            return
        cfg_bundle = cfg_m.bundles[0]
        _, cfg_dp, _ = ym.bundle_cache_paths(cfg_cdir, cfg_bundle.fhash)
        if not os.path.isfile(cfg_dp):
            return

        cfg_bl = st.setdefault("config_baseline", {})
        rec = cfg_bl.get(cfg_ver)
        diy_map = somua_diy_recipes or {}
        p_ov = player_field_overrides or {}
        cv_clone = cv_clone_table_map or {}
        any_active = (
            bool(sync_map)
            or bool(p_ov)
            or bool(cv_clone)
            or bool(autocard_video_custom_rel)
            or bool(diy_map)
            or bool(dango_action_custom_rel)
            or bool(dango_story_custom_rel)
        )

        if not any_active and not rec:
            return

        with open(cfg_dp, "rb") as f:
            live_cfg_bytes = f.read()

        if not rec:
            orig_cfg_bak = ge.preserve_original_bundle(self.data_root, mc.CONFIG_PKG, cfg_bundle.fhash, cfg_dp)
            rec = {
                "orig_cfg_fhash": cfg_bundle.fhash,
                "orig_cfg_fcrc": cfg_bundle.fcrc,
                "orig_cfg_fsize": int(cfg_bundle.fsize),
                "orig_cfg_rel": os.path.relpath(orig_cfg_bak, os.path.join(self.data_root, "backup")),
                "orig_tables": {},
            }
            cfg_bl[cfg_ver] = rec

        # Migrate legacy orig_ap_rel field into orig_tables["autocardPlayer"]
        orig_tables: Dict[str, str] = rec.setdefault("orig_tables", {})
        if rec.get("orig_ap_rel") and "autocardPlayer" not in orig_tables:
            orig_tables["autocardPlayer"] = rec["orig_ap_rel"]

        # Ensure original backups exist for any table we need to modify or restore
        needed_tables = set(orig_tables.keys())
        if sync_map or p_ov:
            needed_tables.add("autocardPlayer")
        if cv_clone or autocard_video_custom_rel:
            needed_tables.add("autoCardVideo")
        if diy_map:
            needed_tables.add("SomuaModelConfig")
        if dango_action_custom_rel:
            needed_tables.add("dangoAction")
        if dango_story_custom_rel:
            needed_tables.add("dangoStory")

        missing_baks = [t for t in needed_tables if t not in orig_tables]
        if missing_baks:
            env0 = UnityPy.load(live_cfg_bytes)
            os.makedirs(self.custom_store_dir, exist_ok=True)
            for obj in env0.objects:
                if obj.type.name != "TextAsset":
                    continue
                tname, payload = ss.extract_textasset_raw_bytes(obj)
                if tname in missing_baks:
                    t_bak = os.path.join(self.custom_store_dir, f"orig_{tname}_{cfg_ver}.bytes")
                    ge.atomic_write_bytes(t_bak, payload)
                    rel = os.path.relpath(t_bak, os.path.join(self.data_root, "backup"))
                    orig_tables[tname] = rel
                    if tname == "autocardPlayer":
                        rec["orig_ap_rel"] = rel

        if not any_active:
            # All ConfigPackage overrides cleared! Restore byte-exact official ConfigPackage if SkinEngine didn't touch it
            skin_swaps = ge.read_json(os.path.join(self.data_root, "backup", "active_swaps.json"), [])
            has_skin_cfg = any(r.get("package") == mc.CONFIG_PKG for r in skin_swaps)
            if not has_skin_cfg:
                orig_cfg_full = os.path.join(self.data_root, "backup", rec["orig_cfg_rel"])
                if os.path.isfile(orig_cfg_full):
                    bdir, dp, ip = ym.bundle_cache_paths(cfg_cdir, rec["orig_cfg_fhash"])
                    os.makedirs(bdir, exist_ok=True)
                    ge.atomic_copy_file(orig_cfg_full, dp)
                    ge.atomic_write_bytes(ip, ym.build_cache_info_bytes(rec["orig_cfg_fcrc"], rec["orig_cfg_fsize"]))
                    self._snapshot_manifest(f"restore_cfg_{tag}", cfg_mp, cfg_hp)
                    new_cr = ym.patch_manifest_bytes(
                        cfg_raw,
                        [(cfg_bundle, rec["orig_cfg_fhash"], rec["orig_cfg_fcrc"], int(rec["orig_cfg_fsize"]))],
                    )
                    ge.atomic_write_bytes(cfg_mp, new_cr)
                    ge.atomic_write_bytes(cfg_hp, ym.compute_md5(new_cr).encode("ascii"))
                    cfg_bl.pop(cfg_ver, None)
                    log("[配置] 已无损还原 ConfigPackage (小小精灵、语音字幕与苏摩台词表)")
                    return

        # Compute target bytes for each tracked table
        table_payloads: Dict[str, bytes] = {}

        if "autocardPlayer" in orig_tables:
            ap_bak_full = os.path.join(self.data_root, "backup", orig_tables["autocardPlayer"])
            if os.path.isfile(ap_bak_full):
                with open(ap_bak_full, "rb") as f:
                    orig_ap = f.read()
                if sync_map or p_ov:
                    rows = mc.parse_autocard_player_bytes(orig_ap)
                    by_id = {r["id"]: dict(r) for r in rows}
                    for t_id, s_id in sync_map.items():
                        if t_id in by_id and s_id in by_id:
                            src_r = by_id[s_id]
                            for r in rows:
                                if r["id"] == t_id:
                                    for fld in ("res", "offset", "sp1", "sp2", "sp3", "acts", "atk", "atk_sp", "u0", "u3"):
                                        r[fld] = src_r[fld]
                                    break
                    for t_id, spec in p_ov.items():
                        s_id = int(spec["source_id"])
                        if t_id in by_id and s_id in by_id:
                            src_r = by_id[s_id]
                            for r in rows:
                                if r["id"] == t_id:
                                    for fld in ("offset", "sp1", "sp2", "sp3", "acts", "atk", "atk_sp", "u0", "u3"):
                                        r[fld] = src_r[fld]
                                    if spec.get("keep_res"):
                                        r["res"] = str(spec["keep_res"])
                                    break
                    table_payloads["autocardPlayer"] = mc.serialize_autocard_player_bytes(rows)
                else:
                    table_payloads["autocardPlayer"] = orig_ap

        if "autoCardVideo" in orig_tables:
            if autocard_video_custom_rel:
                cpath = os.path.join(self.data_root, "backup", autocard_video_custom_rel)
                with open(cpath, "rb") as f:
                    base_cv_bytes = f.read()
            else:
                obak = os.path.join(self.data_root, "backup", orig_tables["autoCardVideo"])
                base_cv_bytes = open(obak, "rb").read() if os.path.isfile(obak) else b""
            if base_cv_bytes:
                if cv_clone:
                    cv_rows = mc.parse_autocard_video_bytes(base_cv_bytes)
                    max_id = max((int(r["id"]) for r in cv_rows), default=0)
                    for t_pid, s_pid in cv_clone.items():
                        # Skip if target already has rows from custom subtitles; otherwise clone source player's rows
                        if any(int(r["player_id"]) == t_pid for r in cv_rows):
                            continue
                        src_rows = [r for r in cv_rows if int(r["player_id"]) == s_pid]
                        for sr in src_rows:
                            max_id += 1
                            cv_rows.append(
                                {
                                    "id": max_id,
                                    "player_id": t_pid,
                                    "voice_key": sr["voice_key"],
                                    "text": sr["text"],
                                    "trigger_desc": sr["trigger_desc"],
                                }
                            )
                    table_payloads["autoCardVideo"] = mc.serialize_autocard_video_bytes(cv_rows)
                else:
                    table_payloads["autoCardVideo"] = base_cv_bytes

        if "SomuaModelConfig" in orig_tables:
            sm_bak_full = os.path.join(self.data_root, "backup", orig_tables["SomuaModelConfig"])
            if os.path.isfile(sm_bak_full):
                with open(sm_bak_full, "rb") as f:
                    orig_sm = f.read()
                if diy_map:
                    rows = mc.parse_somua_model_full_bytes(orig_sm)
                    by_pid = {str(r["pet_id"]): r for r in rows}
                    orig_ints_by_pid = {str(r["pet_id"]): list(r["ints"]) for r in rows}
                    for t_pid, parts_map in diy_map.items():
                        t_row = by_pid.get(str(t_pid))
                        if not t_row:
                            continue
                        for part_key, int_idx in mc.SOMUA_MODEL_PART_INT_INDEX.items():
                            if part_key not in parts_map:
                                continue
                            src_pid = str(parts_map.get(part_key) or "").strip()
                            if not src_pid:
                                t_row["ints"][int_idx] = 0
                            else:
                                s_ints = orig_ints_by_pid.get(src_pid)
                                val = s_ints[int_idx] if s_ints else 1
                                t_row["ints"][int_idx] = val if val != 0 else 1
                    table_payloads["SomuaModelConfig"] = mc.serialize_somua_model_full_bytes(rows)
                else:
                    table_payloads["SomuaModelConfig"] = orig_sm

        if "dangoAction" in orig_tables:
            if dango_action_custom_rel:
                cpath = os.path.join(self.data_root, "backup", dango_action_custom_rel)
                with open(cpath, "rb") as f:
                    table_payloads["dangoAction"] = f.read()
            else:
                obak = os.path.join(self.data_root, "backup", orig_tables["dangoAction"])
                if os.path.isfile(obak):
                    with open(obak, "rb") as f:
                        table_payloads["dangoAction"] = f.read()

        if "dangoStory" in orig_tables:
            if dango_story_custom_rel:
                cpath = os.path.join(self.data_root, "backup", dango_story_custom_rel)
                with open(cpath, "rb") as f:
                    table_payloads["dangoStory"] = f.read()
            else:
                obak = os.path.join(self.data_root, "backup", orig_tables["dangoStory"])
                if os.path.isfile(obak):
                    with open(obak, "rb") as f:
                        table_payloads["dangoStory"] = f.read()

        if not table_payloads:
            return

        # Skip rebuilding ConfigPackage if every tracked table already matches live bytes
        env = UnityPy.load(live_cfg_bytes)
        changed_tables: List[str] = []
        for obj in env.objects:
            if obj.type.name != "TextAsset":
                continue
            tname, cur_payload = ss.extract_textasset_raw_bytes(obj)
            if tname in table_payloads and cur_payload != table_payloads[tname]:
                ss.set_textasset_raw_bytes(obj, table_payloads[tname])
                changed_tables.append(tname)

        if changed_tables:
            new_cfg = bytes(env.file.save(packer="lz4"))
            ch, cc, csz = self._write_cache_bundle(cfg_cdir, new_cfg)
            self._snapshot_manifest(f"cfg_{tag}", cfg_mp, cfg_hp)
            new_cr = ym.patch_manifest_bytes(cfg_raw, [(cfg_bundle, ch, cc, csz)])
            ge.atomic_write_bytes(cfg_mp, new_cr)
            ge.atomic_write_bytes(cfg_hp, ym.compute_md5(new_cr).encode("ascii"))
            log(f"[配置] ConfigPackage 已更新 ({', '.join(changed_tables)})")
        if not any_active:
            cfg_bl.pop(cfg_ver, None)

    def _upsert_entry(self, st: Dict[str, Any], entry: Dict[str, Any]) -> None:
        entries = st.setdefault("entries", [])
        eid = entry["id"]
        entry["time"] = _now_str()
        for i, e in enumerate(entries):
            if e.get("id") == eid:
                entries[i] = entry
                return
        entries.append(entry)

    # ------------------------------------------------------------------
    # Public operations: Somua (苏摩)
    # ------------------------------------------------------------------
    def swap_sumo(
        self,
        game_root: str,
        target_key: str,
        source_key: str,
        *,
        sync_portrait: bool = True,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Swap one Somua (dango/baby/teen/sp) Spine model + optional 512x407 portrait."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            tk = _safe_id(target_key)
            sk = _safe_id(source_key)
            if tk == sk:
                raise ModesEngineError("目标苏摩与来源苏摩不能相同")

            cat = mc.get_sumo_catalog(norm)
            by_key = {x["key"]: x for x in cat["items"]}
            t_item = by_key.get(tk)
            s_item = by_key.get(sk)
            if not t_item or not s_item:
                raise ModesEngineError(f"未在目录中找到苏摩: {tk} / {sk}")

            st = self._load_state()
            if t_item["has_spine"] and s_item["has_spine"]:
                entry = {
                    "id": f"sumo_swap:{tk}",
                    "domain": "sumo",
                    "kind": "sumo_swap",
                    "target": tk,
                    "source": sk,
                    "label": f"苏摩 {t_item['name']}({tk}) ← {s_item['name']}({sk})",
                    "options": {
                        "sync_portrait": bool(sync_portrait),
                        "target_portrait_id": t_item.get("portrait_id", ""),
                        "source_portrait_id": s_item.get("portrait_id", ""),
                    },
                }
            elif t_item["has_portrait"] and s_item["has_portrait"]:
                entry = {
                    "id": f"sumo_portrait:{t_item['portrait_id']}",
                    "domain": "sumo",
                    "kind": "sumo_portrait_swap",
                    "target": t_item["portrait_id"],
                    "source": s_item["portrait_id"],
                    "label": f"苏摩立绘 {t_item['name']} ← {s_item['name']}",
                    "options": {},
                }
            else:
                raise ModesEngineError("所选苏摩缺少可互换的 Spine 或静态立绘资源")

            self._upsert_entry(st, entry)
            self._reconcile(norm, st, tag=f"sumo_{tk}", log=log)
            log(f"[苏摩换肤] 成功：{entry['label']}")
            return {"entry": entry, "entries": st["entries"]}

    def inject_sumo_portrait(
        self,
        game_root: str,
        target_portrait_id: str,
        png_bytes: bytes,
        *,
        display_name: str = "",
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Inject custom PNG as 512x407 RGBA32 Somua battle/dex portrait."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            tpid = _safe_id(target_portrait_id)
            crel = self._save_custom_png(f"sumo_portrait_{tpid}", png_bytes)
            st = self._load_state()
            label_name = display_name or f"#{tpid}"
            entry = {
                "id": f"sumo_portrait_custom:{tpid}",
                "domain": "sumo",
                "kind": "sumo_portrait_custom",
                "target": tpid,
                "source": "自定义立绘",
                "custom_file": crel,
                "label": f"苏摩自制立绘 {label_name} ({tpid})",
                "options": {},
            }
            self._upsert_entry(st, entry)
            self._reconcile(norm, st, tag=f"sumo_pcustom_{tpid}", log=log)
            log(f"[苏摩自制] 成功注入 512×407 立绘：{label_name}")
            return {"entry": entry, "entries": st["entries"]}

    def export_sumo_spine_texture(self, game_root: str, sumo_key: str, log: LogFn = print) -> Dict[str, Any]:
        """Export a Somua Spine atlas Texture2D as PNG for custom repainting."""
        norm = ge.normalize_game_root(game_root)
        if not norm:
            raise ModesEngineError("游戏目录无效")
        sk = _safe_id(sumo_key)
        _, _, _, _, dm = ym.load_package_manifest(norm, mc.DEFAULT_PKG)
        _, def_cdir = ym.package_dirs(norm, mc.DEFAULT_PKG)
        b = dm.bundle_by_name.get(f"art_ui_tuanzi_{sk}")
        if not b:
            raise ModesEngineError(f"未找到团子模型包: art_ui_tuanzi_{sk}")
        _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
        if not os.path.isfile(dp):
            raise ModesEngineError(f"本地尚未缓存 art_ui_tuanzi_{sk}")

        out_dir = os.path.join(self.data_root, "exports", f"sumo_{sk}")
        os.makedirs(out_dir, exist_ok=True)
        with open(dp, "rb") as f:
            env = UnityPy.load(f.read())

        exported = []
        for obj in env.objects:
            if obj.type.name == "Texture2D":
                tex = obj.read()
                fname = f"{tex.m_Name}.png"
                out_p = os.path.join(out_dir, fname)
                tex.image.save(out_p, format="PNG")
                exported.append({"name": tex.m_Name, "file": out_p, "width": int(tex.m_Width), "height": int(tex.m_Height)})
                log(f"[苏摩导出] {fname} ({tex.m_Width}×{tex.m_Height}) -> {out_p}")
        if not exported:
            raise ModesEngineError(f"团子 {sk} 的包内未直接包含 Texture2D（可能是共享贴图包如 dango_10）")
        return {"key": sk, "out_dir": out_dir, "textures": exported}

    def inject_sumo_spine_texture(
        self,
        game_root: str,
        sumo_key: str,
        png_bytes: bytes,
        *,
        display_name: str = "",
        premultiply_alpha: bool = True,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Inject edited PNG back into a Somua Spine Texture2D."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            sk = _safe_id(sumo_key)
            _, _, _, _, dm = ym.load_package_manifest(norm, mc.DEFAULT_PKG)
            _, def_cdir = ym.package_dirs(norm, mc.DEFAULT_PKG)
            b = dm.bundle_by_name.get(f"art_ui_tuanzi_{sk}")
            if not b:
                raise ModesEngineError(f"未找到团子模型包: art_ui_tuanzi_{sk}")
            _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
            if not os.path.isfile(dp):
                raise ModesEngineError(f"本地尚未缓存 art_ui_tuanzi_{sk}")
            with open(dp, "rb") as f:
                env = UnityPy.load(f.read())
            tex_name = ""
            for obj in env.objects:
                if obj.type.name == "Texture2D":
                    tex_name = str(obj.read().m_Name)
                    break
            if not tex_name:
                raise ModesEngineError(f"团子 {sk} 不含独立 Texture2D，不支持直接贴图回填")

            crel = self._save_custom_png(f"sumo_spine_{sk}", png_bytes)
            st = self._load_state()
            entry = {
                "id": f"sumo_spine_custom:{sk}",
                "domain": "sumo",
                "kind": "sumo_spine_custom",
                "target": sk,
                "source": "自定义Spine贴图",
                "custom_file": crel,
                "label": f"苏摩自制贴图 {display_name or sk}",
                "options": {"tex_name": tex_name, "premultiply_alpha": bool(premultiply_alpha)},
            }
            self._upsert_entry(st, entry)
            self._reconcile(norm, st, tag=f"sumo_scustom_{sk}", log=log)
            log(f"[苏摩自制] 成功回填 Spine 贴图：{display_name or sk}")
            return {"entry": entry, "entries": st["entries"]}

    def inject_sumo_master_textures(
        self,
        game_root: str,
        somua_id: str,
        tex_png_map: Dict[str, bytes],
        *,
        display_name: str = "",
        premultiply_alpha: bool = True,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Inject custom PNG page(s) for one Somua into the shared somuamodel battle rig."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            sid = _safe_id(somua_id)
            if not tex_png_map:
                raise ModesEngineError("未提供任何需要回填的总骨架贴图页")

            meta = ss.get_master_somua_meta(norm)
            s_entry = next((s for s in meta.get("somuas", []) if str(s["id"]) == sid), None)
            if not s_entry:
                raise ModesEngineError(f"苏摩总骨架中未找到编号: #{sid}")

            own_pages = list(s_entry.get("own_pages") or [])
            allowed_stems = {os.path.splitext(p)[0].lower(): os.path.splitext(p)[0] for p in own_pages}
            if not allowed_stems:
                raise ModesEngineError(f"苏摩 {s_entry.get('name', sid)} (#{sid}) 未找到专属图集页")

            tex_files: Dict[str, str] = {}
            for raw_tname, png_b in tex_png_map.items():
                stem_key = os.path.splitext(str(raw_tname or "").strip())[0].lower()
                if stem_key not in allowed_stems:
                    raise ModesEngineError(
                        f"贴图页 '{raw_tname}' 不属于苏摩 {s_entry.get('name', sid)} (#{sid}) 的专属页 {own_pages}"
                    )
                real_tname = allowed_stems[stem_key]
                crel = self._save_custom_png(f"sumo_master_{sid}_{real_tname}", png_b)
                tex_files[real_tname] = crel

            st = self._load_state()
            label_name = display_name or s_entry.get("name") or f"#{sid}"
            entry = {
                "id": f"sumo_master_tex:{sid}",
                "domain": "sumo",
                "kind": "sumo_master_tex_custom",
                "target": sid,
                "source": f"大作战贴图({len(tex_files)}页)",
                "custom_file": next(iter(tex_files.values())),
                "label": f"苏摩大作战贴图 {label_name} (#{sid})",
                "options": {
                    "tex_files": tex_files,
                    "premultiply_alpha": bool(premultiply_alpha),
                },
            }
            self._upsert_entry(st, entry)
            self._reconcile(norm, st, tag=f"sumo_mtex_{sid}", log=log)
            log(f"[苏摩总骨架自制] 成功回填大作战贴图：{label_name} (#{sid}) · {sorted(tex_files.keys())}")
            return {"entry": entry, "entries": st["entries"]}

    def apply_sumo_diy(
        self,
        game_root: str,
        target_somua_id: str,
        parts: Dict[str, str],
        *,
        display_name: str = "",
        portrait_png_bytes: Optional[bytes] = None,
        sync_portrait: bool = True,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Apply a 9-part DIY Somua recipe directly into somua.skel (+ optional 512x407 portrait)."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            tid = _safe_id(target_somua_id)
            clean_parts: Dict[str, str] = {}
            for pk in ss.SOMUA_PART_KEYS:
                if pk in parts:
                    v = str(parts.get(pk) or "").strip()
                    clean_parts[pk] = _safe_id(v) if v else ""
            if not clean_parts.get("body") or not clean_parts.get("expression"):
                raise ModesEngineError("DIY 写入方案至少需要指定「身体」和「表情」部件来源")

            crel = ""
            if portrait_png_bytes and sync_portrait:
                crel = self._save_custom_png(f"sumo_diy_{tid}", portrait_png_bytes)

            st = self._load_state()
            label_name = display_name or f"苏摩 #{tid}"
            entry = {
                "id": f"sumo_diy:{tid}",
                "domain": "sumo",
                "kind": "sumo_diy",
                "target": tid,
                "source": "DIY 9部件混血",
                "custom_file": crel,
                "label": f"苏摩DIY混血 {label_name} (#{tid})",
                "options": {
                    "parts": clean_parts,
                    "sync_portrait": bool(sync_portrait and crel),
                },
            }
            self._upsert_entry(st, entry)
            self._reconcile(norm, st, tag=f"sumo_diy_{tid}", log=log)
            log(f"[苏摩DIY] 已写入总骨架 somua.skel：{label_name}（#{tid}）")
            return {"entry": entry, "entries": st["entries"]}

    def save_sumo_dialogues(
        self,
        game_root: str,
        *,
        actions: Optional[List[Dict[str, Any]]] = None,
        stories: Optional[List[Dict[str, Any]]] = None,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Save edited dangoAction and/or dangoStory dialogue tables into ConfigPackage."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            if actions is None and stories is None:
                raise ModesEngineError("未提供任何需要保存的台词数据")

            os.makedirs(self.custom_store_dir, exist_ok=True)
            st = self._load_state()
            updated: List[str] = []

            if actions is not None:
                raw_act = ss.serialize_dango_action_bytes(actions)
                # Verify round-trip before writing
                ss.parse_dango_action_bytes(raw_act)
                p = os.path.join(self.custom_store_dir, "custom_dangoAction.bytes")
                ge.atomic_write_bytes(p, raw_act)
                rel = os.path.relpath(p, os.path.join(self.data_root, "backup"))
                entry = {
                    "id": "sumo_dialogue:dangoAction",
                    "domain": "sumo",
                    "kind": "sumo_dialogue_action",
                    "target": "dangoAction",
                    "source": f"{len(actions)} 条台词",
                    "custom_file": rel,
                    "label": f"苏摩随机台词表 ({len(actions)} 条自定义)",
                    "options": {"count": len(actions)},
                }
                self._upsert_entry(st, entry)
                updated.append(f"dangoAction({len(actions)}条)")

            if stories is not None:
                raw_st = ss.serialize_dango_story_bytes(stories)
                ss.parse_dango_story_bytes(raw_st)
                p = os.path.join(self.custom_store_dir, "custom_dangoStory.bytes")
                ge.atomic_write_bytes(p, raw_st)
                rel = os.path.relpath(p, os.path.join(self.data_root, "backup"))
                entry = {
                    "id": "sumo_dialogue:dangoStory",
                    "domain": "sumo",
                    "kind": "sumo_dialogue_story",
                    "target": "dangoStory",
                    "source": f"{len(stories)} 条事件",
                    "custom_file": rel,
                    "label": f"苏摩互动事件文案 ({len(stories)} 条自定义)",
                    "options": {"count": len(stories)},
                }
                self._upsert_entry(st, entry)
                updated.append(f"dangoStory({len(stories)}条)")

            self._reconcile(norm, st, tag="sumo_dialogue", log=log)
            log(f"[苏摩台词] 已安全写入 ConfigPackage：{' / '.join(updated)}")
            return {"updated": updated, "entries": st["entries"]}

    # ------------------------------------------------------------------
    # Public operations: AutoCard (群星牌)
    # ------------------------------------------------------------------
    def swap_autocard_scene(
        self,
        game_root: str,
        target_res: str,
        source_res: str,
        *,
        sync_preview: bool = True,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Swap AutoCard 3D CombatBoard scene + preview image."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            tr = _safe_id(target_res)
            sr = _safe_id(source_res)
            if tr.lower() == sr.lower():
                raise ModesEngineError("目标棋盘与来源棋盘不能相同")

            cat = mc.get_autocard_catalog(norm)
            by_res = {x["res"].lower(): x for x in cat["scenes"]}
            t_sc = by_res.get(tr.lower())
            s_sc = by_res.get(sr.lower())
            if not t_sc or not s_sc:
                raise ModesEngineError(f"未找到棋盘场景: {tr} / {sr}")

            st = self._load_state()
            entry = {
                "id": f"ac_scene:{t_sc['res']}",
                "domain": "autocard",
                "kind": "ac_scene_swap",
                "target": t_sc["res"],
                "source": s_sc["res"],
                "label": f"群星牌棋盘 {t_sc['name']} ← {s_sc['name']}",
                "options": {"sync_preview": bool(sync_preview)},
            }
            self._upsert_entry(st, entry)
            self._reconcile(norm, st, tag=f"ac_scene_{t_sc['res']}", log=log)
            log(f"[群星牌棋盘] 成功：{entry['label']}（已同步 3D 棋盘依赖与预览图）")
            return {"entry": entry, "entries": st["entries"]}

    def swap_autocard_player(
        self,
        game_root: str,
        target_id: str,
        source_id: str,
        *,
        sync_ui: bool = True,
        sync_actions: bool = True,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Swap AutoCard LittleHero player (prefab + dependencies + 4 UI textures + optional actions)."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            tid = _safe_id(target_id)
            sid = _safe_id(source_id)
            if tid == sid:
                raise ModesEngineError("目标小小精灵与来源小小精灵不能相同")

            cat = mc.get_autocard_catalog(norm)
            by_id = {x["id"]: x for x in cat["players"]}
            t_pl = by_id.get(tid)
            s_pl = by_id.get(sid)
            if not t_pl or not s_pl:
                raise ModesEngineError(f"未找到小小精灵: #{tid} / #{sid}")

            st = self._load_state()
            # Mutually exclusive with full-spec DIY on the same player ID
            st["entries"] = [e for e in st["entries"] if e.get("id") != f"ac_player_diy:{tid}"]
            # Always resolve original official res names from backup if autocardPlayer.bytes was already patched
            orig_res_by_id: Dict[str, str] = {}
            cfg_ver, _, _, _, _ = ym.load_package_manifest(norm, mc.CONFIG_PKG)
            cfg_rec = (st.get("config_baseline") or {}).get(cfg_ver)
            if cfg_rec and cfg_rec.get("orig_ap_rel"):
                ap_bak = os.path.join(self.data_root, "backup", cfg_rec["orig_ap_rel"])
                if os.path.isfile(ap_bak):
                    with open(ap_bak, "rb") as f:
                        for row in mc.parse_autocard_player_bytes(f.read()):
                            orig_res_by_id[str(row["id"])] = row["res"]

            t_orig_res = orig_res_by_id.get(tid, t_pl["res"])
            s_orig_res = orig_res_by_id.get(sid, s_pl["res"])

            entry = {
                "id": f"ac_player:{tid}",
                "domain": "autocard",
                "kind": "ac_player_swap",
                "target": tid,
                "source": sid,
                "label": f"群星牌小小精灵 {t_pl['name']} ← {s_pl['name']}",
                "options": {
                    "target_res": t_orig_res,
                    "source_res": s_orig_res,
                    "sync_ui": bool(sync_ui),
                    "sync_actions": bool(sync_actions),
                },
            }
            self._upsert_entry(st, entry)
            self._reconcile(norm, st, tag=f"ac_player_{tid}", log=log)
            log(f"[群星牌小小精灵] 成功：{entry['label']}（已重定向预制体、全部特效/Spine依赖与UI立绘）")
            return {"entry": entry, "entries": st["entries"]}

    # ------------------------------------------------------------------
    # Public operations: LittleHero Full-Spec Studio (UI / Spine / Video / CV / DIY)
    # ------------------------------------------------------------------
    def _get_orig_player_res_map(self, game_root: str, st: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        cfg_ver, _, _, _, _ = ym.load_package_manifest(game_root, mc.CONFIG_PKG)
        cfg_rec = (st.get("config_baseline") or {}).get(cfg_ver)
        ap_raw = None
        if cfg_rec:
            rel = (cfg_rec.get("orig_tables") or {}).get("autocardPlayer") or cfg_rec.get("orig_ap_rel")
            if rel:
                fp = os.path.join(self.data_root, "backup", rel)
                if os.path.isfile(fp):
                    with open(fp, "rb") as f:
                        ap_raw = f.read()
        if ap_raw is None:
            ap_raw = mc.load_config_textassets(game_root, ("autocardPlayer",)).get("autocardPlayer")
        if not ap_raw:
            return {}
        return {str(r["id"]): r for r in mc.parse_autocard_player_bytes(ap_raw)}

    def inject_littlehero_ui(
        self,
        game_root: str,
        player_id: str,
        slot: str,
        img_bytes: bytes,
        *,
        display_name: str = "",
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Replace one of the 4 UI textures for a LittleHero (miniPet / miniPet_Bg / minPet_item / minpet_collection)."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            pid = _safe_id(player_id)
            meta = next((x for x in lhs.LH_UI_SLOTS if x[0] == slot), None)
            if not meta:
                raise ModesEngineError(f"非法的小小精灵 UI 槽位: {slot}")
            slot_key, slot_lbl, sz, fit_m = meta
            crel = self._save_custom_png(f"lh_ui_{slot_key}_{pid}", img_bytes)
            st = self._load_state()
            entry = {
                "id": f"ac_player_ui:{pid}:{slot_key}",
                "domain": "autocard",
                "kind": "ac_player_ui_custom",
                "target": pid,
                "source": f"自定义{slot_lbl}",
                "custom_file": crel,
                "label": f"小小精灵UI {display_name or ('#' + pid)} · {slot_lbl}",
                "options": {"slot": slot_key, "size": list(sz), "fit_mode": fit_m},
            }
            self._upsert_entry(st, entry)
            self._reconcile(norm, st, tag=f"lh_ui_{pid}_{slot_key}", log=log)
            log(f"[小小精灵UI] 成功替换 {entry['label']}")
            return {"entry": entry, "entries": st["entries"]}

    def inject_littlehero_spine_texture(
        self,
        game_root: str,
        res_key: str,
        tex_bytes_map: Dict[str, bytes],
        *,
        display_name: str = "",
        premultiply_alpha: bool = True,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Replace one or more Spine Texture2D pages for a LittleHero."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            rk = _safe_id(res_key)
            if not tex_bytes_map:
                raise ModesEngineError("未提供可回填的 Spine 贴图")
            tex_rels: Dict[str, str] = {}
            for tname, bdata in tex_bytes_map.items():
                tex_rels[str(tname)] = self._save_custom_png(f"lh_spine_{rk}_{tname}", bdata)
            st = self._load_state()
            entry = {
                "id": f"ac_player_spine:{rk}",
                "domain": "autocard",
                "kind": "ac_player_spine_custom",
                "target": rk,
                "source": "自定义 Spine 贴图",
                "label": f"小小精灵改绘 {display_name or rk} ({len(tex_rels)}张图集)",
                "options": {"tex_files": tex_rels, "premultiply_alpha": bool(premultiply_alpha)},
            }
            self._upsert_entry(st, entry)
            self._reconcile(norm, st, tag=f"lh_spine_{rk}", log=log)
            log(f"[小小精灵改绘] 成功写入 {entry['label']}")
            return {"entry": entry, "entries": st["entries"]}

    def inject_autocard_video(
        self,
        game_root: str,
        clip_name: str,
        mp4_bytes: bytes,
        *,
        display_name: str = "",
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Replace one MP4 VideoClip inside art_autocard_video."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            cn = _safe_id(clip_name)
            if len(mp4_bytes) < 32 or b"ftyp" not in mp4_bytes[:32]:
                raise ModesEngineError("请选择有效的 .mp4 视频文件（未检测到 ftyp 文件头）")
            crel = self._save_custom_binary(f"ac_video_{cn}", mp4_bytes, ".mp4")
            st = self._load_state()
            entry = {
                "id": f"ac_video:{cn}",
                "domain": "autocard",
                "kind": "ac_video_custom",
                "target": cn,
                "source": "自定义 MP4 视频",
                "custom_file": crel,
                "label": f"小小精灵大招视频 {display_name or lhs.LH_VIDEO_LABELS.get(cn, cn)}",
                "options": {},
            }
            self._upsert_entry(st, entry)
            self._reconcile(norm, st, tag=f"ac_vid_{cn}", log=log)
            log(f"[小小精灵视频] 成功替换视频：{cn} ({len(mp4_bytes)//1024} KB)")
            return {"entry": entry, "entries": st["entries"]}

    def save_autocard_cv_subtitles(
        self,
        game_root: str,
        rows: List[Dict[str, Any]],
        *,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Save edited LittleHero CV subtitle lines into ConfigPackage/autoCardVideo.bytes."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            payload = mc.serialize_autocard_video_bytes(rows)
            crel = self._save_custom_binary("autoCardVideo_custom", payload, ".bytes")
            st = self._load_state()
            entry = {
                "id": "ac_cv_subtitles",
                "domain": "autocard",
                "kind": "ac_cv_subtitles",
                "target": "autoCardVideo",
                "source": f"自定义字幕 ({len(rows)}条)",
                "custom_file": crel,
                "label": f"小小精灵配音字幕修改（共 {len(rows)} 条）",
                "options": {"row_count": len(rows)},
            }
            self._upsert_entry(st, entry)
            self._reconcile(norm, st, tag="ac_cv_subs", log=log)
            log(f"[小小精灵字幕] 已写入 autoCardVideo.bytes（{len(rows)} 条）")
            return {"entry": entry, "entries": st["entries"]}

    def inject_autocard_cv_audio(
        self,
        game_root: str,
        bundle_name: str,
        clip_name: str,
        wav_bytes: bytes,
        *,
        display_name: str = "",
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Replace one AudioClip inside an official CV/SFX bundle using pure-Python PCM16 FSB5 encoding."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            bn = _safe_id(bundle_name)
            cn = _safe_id(clip_name)
            # Validate WAV upfront before touching state
            lhs.wav_bytes_to_pcm16_fsb5(wav_bytes)
            crel = self._save_custom_binary(f"ac_wav_{bn}_{cn}", wav_bytes, ".wav")
            st = self._load_state()
            entry = {
                "id": f"ac_cv_audio:{bn}:{cn}",
                "domain": "autocard",
                "kind": "ac_cv_audio_custom",
                "target": cn,
                "source": "自定义 WAV 语音",
                "custom_file": crel,
                "label": f"小小精灵自定义语音 {display_name or cn}",
                "options": {"bundle_name": bn, "clip_name": cn},
            }
            self._upsert_entry(st, entry)
            self._reconcile(norm, st, tag=f"ac_wav_{cn}", log=log)
            log(f"[小小精灵配音] 成功注入语音：{bn}/{cn}")
            return {"entry": entry, "entries": st["entries"]}

    def apply_littlehero_diy(
        self,
        game_root: str,
        target_id: str,
        recipe: Dict[str, Any],
        *,
        custom_video_bytes: Optional[bytes] = None,
        display_name: str = "",
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Full-spec LittleHero DIY: model skeleton + legendary/epic VFX shell + animation alias clone
        + optional MP4 video override + optional CV voice cloning + UI 4-slot sync + custom Spine overlay."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            tid = _safe_id(target_id)
            st = self._load_state()
            orig_map = self._get_orig_player_res_map(norm, st)
            t_row = orig_map.get(tid)
            if not t_row:
                raise ModesEngineError(f"未找到目标小小精灵: #{tid}")
            m_id = _safe_id(recipe.get("model_id") or tid)
            sh_id = _safe_id(recipe.get("shell_id") or m_id)
            m_row = orig_map.get(m_id)
            sh_row = orig_map.get(sh_id)
            if not m_row or not sh_row:
                raise ModesEngineError("外观模型或特效母板 ID 无效")

            t_res = str(t_row["res"])
            m_res = str(m_row["res"])
            sh_res = str(sh_row["res"])
            alias_map = {str(k).strip(): str(v).strip() for k, v in (recipe.get("anim_aliases") or {}).items() if k and v}
            video_mode = str(recipe.get("video_mode") or "shell").strip()
            cv_src_id = str(recipe.get("cv_source_id") or "").strip()
            ui_src_id = str(recipe.get("ui_source_id") or "").strip()

            custom_video_rel = ""
            if video_mode == "custom" and custom_video_bytes:
                if len(custom_video_bytes) < 32 or b"ftyp" not in custom_video_bytes[:32]:
                    raise ModesEngineError("自定义淘汰视频必须是有效的 .mp4 文件")
                custom_video_rel = self._save_custom_binary(f"lh_diy_vid_{tid}", custom_video_bytes, ".mp4")
            elif video_mode == "custom" and recipe.get("custom_video_rel"):
                custom_video_rel = str(recipe["custom_video_rel"])

            # Optional: pull rebuilt parts texture if user enabled use_parts_override
            custom_spine_files: Dict[str, str] = {}
            if recipe.get("use_parts_override"):
                pmeta = lhs.load_littlehero_parts_status(self.data_root, m_res)
                if pmeta and pmeta.get("has_rebuilt"):
                    for tn in pmeta.get("textures", []):
                        rp = os.path.join(pmeta["rebuilt_dir"], f"{tn}.png")
                        if os.path.isfile(rp):
                            with open(rp, "rb") as f:
                                custom_spine_files[tn] = self._save_custom_png(f"lh_diy_sp_{m_res}_{tn}", f.read())

            # Mutually exclusive with plain swap on same target
            st["entries"] = [e for e in st["entries"] if e.get("id") != f"ac_player:{tid}"]

            lbl_name = display_name or f"{t_row['name']}（{m_row['name']} × {sh_row['name']}壳）"
            entry = {
                "id": f"ac_player_diy:{tid}",
                "domain": "autocard",
                "kind": "ac_player_diy",
                "target": tid,
                "source": f"{m_row['name']} + {sh_row['name']}特效壳",
                "custom_video_file": custom_video_rel,
                "label": f"顶配小小精灵DIY {lbl_name}",
                "options": {
                    "target_id": tid,
                    "target_orig_res": t_res,
                    "model_id": m_id,
                    "model_res": m_res,
                    "shell_id": sh_id,
                    "shell_res": sh_res,
                    "anim_aliases": alias_map,
                    "video_mode": video_mode,
                    "cv_source_id": cv_src_id,
                    "ui_source_id": ui_src_id,
                    "custom_ui_files": recipe.get("custom_ui_files") or {},
                    "custom_spine_files": custom_spine_files,
                    "custom_cv_wavs": recipe.get("custom_cv_wavs") or {},
                    "use_parts_override": bool(recipe.get("use_parts_override")),
                },
            }
            self._upsert_entry(st, entry)
            self._reconcile(norm, st, tag=f"lh_diy_{tid}", log=log)
            log(f"[顶配小小精灵DIY] 成功写入：{entry['label']}")
            return {"entry": entry, "entries": st["entries"]}

    def swap_autocard_card(
        self,
        game_root: str,
        target_card_res: str,
        source_card_res: str,
        *,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Swap any AutoCard card artwork (including 26 official skin artworks)."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            tr = _safe_id(target_card_res)
            sr = _safe_id(source_card_res)
            if tr.lower() == sr.lower():
                raise ModesEngineError("目标卡面与来源卡面不能相同")

            cat = mc.get_autocard_catalog(norm)
            by_res = {x["card_res"].lower(): x for x in cat["cards"]}
            t_c = by_res.get(tr.lower())
            s_c = by_res.get(sr.lower())
            if not t_c or not s_c:
                raise ModesEngineError(f"未找到卡面: {tr} / {sr}")

            st = self._load_state()
            # Remove any custom card entry on same target
            st["entries"] = [e for e in st["entries"] if e.get("id") != f"ac_card:{t_c['card_res']}"]
            entry = {
                "id": f"ac_card:{t_c['card_res']}",
                "domain": "autocard",
                "kind": "ac_card_swap",
                "target": t_c["card_res"],
                "source": s_c["card_res"],
                "label": f"群星牌卡面 {t_c['name']}({t_c['card_res']}) ← {s_c['name']}({s_c['card_res']})",
                "options": {},
            }
            self._upsert_entry(st, entry)
            self._reconcile(norm, st, tag=f"ac_card_{t_c['card_res']}", log=log)
            log(f"[群星牌卡面] 成功：{entry['label']}")
            return {"entry": entry, "entries": st["entries"]}

    def inject_autocard_card(
        self,
        game_root: str,
        target_card_res: str,
        png_bytes: bytes,
        *,
        display_name: str = "",
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Inject arbitrary image as 340x512 custom card artwork."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            tr = _safe_id(target_card_res)
            crel = self._save_custom_png(f"ac_card_{tr}", png_bytes)
            st = self._load_state()
            entry = {
                "id": f"ac_card:{tr}",
                "domain": "autocard",
                "kind": "ac_card_custom",
                "target": tr,
                "source": "自定义卡面",
                "custom_file": crel,
                "label": f"群星牌自制卡面 {display_name or tr} ({tr})",
                "options": {},
            }
            self._upsert_entry(st, entry)
            self._reconcile(norm, st, tag=f"ac_ccustom_{tr}", log=log)
            log(f"[群星牌自制] 成功注入 340×512 卡面：{display_name or tr}")
            return {"entry": entry, "entries": st["entries"]}

    def swap_autocard_role(
        self,
        game_root: str,
        target_role_id: str,
        source_role_id: str,
        *,
        sync_ui: bool = True,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Swap AutoCard Hero (Role) dynamic Spine + card + head textures."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            tid = _safe_id(target_role_id)
            sid = _safe_id(source_role_id)
            if tid == sid:
                raise ModesEngineError("目标赛尔与来源赛尔不能相同")

            cat = mc.get_autocard_catalog(norm)
            by_id = {x["id"]: x for x in cat["roles"]}
            t_r = by_id.get(tid)
            s_r = by_id.get(sid)
            if not t_r or not s_r:
                raise ModesEngineError(f"未找到群星牌赛尔: #{tid} / #{sid}")

            st = self._load_state()
            entry = {
                "id": f"ac_role:{tid}",
                "domain": "autocard",
                "kind": "ac_role_swap",
                "target": tid,
                "source": sid,
                "label": f"群星牌赛尔 {t_r['name']} ← {s_r['name']}",
                "options": {"sync_ui": bool(sync_ui)},
            }
            self._upsert_entry(st, entry)
            self._reconcile(norm, st, tag=f"ac_role_{tid}", log=log)
            log(f"[群星牌赛尔] 成功：{entry['label']}")
            return {"entry": entry, "entries": st["entries"]}

    def inject_autocard_role_image(
        self,
        game_root: str,
        target_role_id: str,
        png_bytes: bytes,
        *,
        slot: str = "card",
        display_name: str = "",
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Inject custom PNG into AutoCard Hero card (352x512) or head (128x128)."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            tid = _safe_id(target_role_id)
            slot_clean = "head" if slot == "head" else "card"
            crel = self._save_custom_png(f"ac_role_{slot_clean}_{tid}", png_bytes)
            st = self._load_state()
            entry = {
                "id": f"ac_role_custom_{slot_clean}:{tid}",
                "domain": "autocard",
                "kind": "ac_role_custom",
                "target": tid,
                "source": "自定义头像" if slot_clean == "head" else "自定义赛尔立绘",
                "custom_file": crel,
                "label": f"群星牌赛尔自制{'头像' if slot_clean == 'head' else '立绘'} {display_name or ('#' + tid)}",
                "options": {"slot": slot_clean},
            }
            self._upsert_entry(st, entry)
            self._reconcile(norm, st, tag=f"ac_rcustom_{tid}_{slot_clean}", log=log)
            log(f"[群星牌自制] 成功注入赛尔{'头像' if slot_clean == 'head' else '立绘'}：{display_name or tid}")
            return {"entry": entry, "entries": st["entries"]}

    # ------------------------------------------------------------------
    # Live status check & force reload (for weekly updates / engine upgrades)
    # ------------------------------------------------------------------
    def _bundles_for_entry(
        self,
        ent: Dict[str, Any],
        dm: ym.ParsedManifest,
        *,
        ac_skin_info: Optional[Dict[str, set[str]]] = None,
        all_ac_card_targets: Optional[set[str]] = None,
    ) -> Tuple[List[str], bool]:
        """Return (list of DefaultPackage bundle names touched by entry, touches_config_pkg)."""
        kind = ent.get("kind", "")
        opts = ent.get("options") or {}
        bnames: List[str] = []
        touches_cfg = False

        if kind == "sumo_swap":
            bnames.append(f"art_ui_tuanzi_{ent['target']}")
            if opts.get("sync_portrait", True) and opts.get("target_portrait_id") and opts.get("source_portrait_id"):
                bnames.append(mc.SOMUA_PORTRAIT_BUNDLE)
        elif kind in ("sumo_portrait_swap", "sumo_portrait_custom"):
            bnames.append(mc.SOMUA_PORTRAIT_BUNDLE)
        elif kind == "sumo_spine_custom":
            bnames.append(f"art_ui_tuanzi_{ent['target']}")
        elif kind == "sumo_master_tex_custom":
            bnames.append(ss.SOMUA_MASTER_BUNDLE)
        elif kind == "sumo_diy":
            bnames.append(ss.SOMUA_MASTER_BUNDLE)
            if ent.get("custom_file") and opts.get("sync_portrait", True):
                bnames.append(mc.SOMUA_PORTRAIT_BUNDLE)
            touches_cfg = True  # SomuaModelConfig.bytes
        elif kind in ("sumo_dialogue_action", "sumo_dialogue_story"):
            touches_cfg = True
        elif kind == "ac_scene_swap":
            bnames.append(mc.AUTOCARD_COMBATBOARD_BUNDLE)
            if opts.get("sync_preview", True):
                bnames.append(mc.AUTOCARD_SCENE_BG_BUNDLE)
        elif kind == "ac_player_swap":
            bnames.append(mc.AUTOCARD_LITTLEHERO_BUNDLE)
            if opts.get("sync_ui", True):
                bnames.append(mc.AUTOCARD_MINIPET_BUNDLE)
            if opts.get("sync_actions", True):
                touches_cfg = True
        elif kind in ("ac_card_swap", "ac_card_custom"):
            t_res = str(ent["target"])
            tl = t_res.lower()
            hit = dm.find_asset(mc.AUTOCARD_CARD_ASSET_FMT % t_res)
            if hit:
                bnames.append(hit[1].name)
            info = ac_skin_info or {"mat_cards": set(), "scene_cards": set(), "spine_cards": set()}
            if tl in info["mat_cards"] and dm.bundle_by_name.get(mc.AUTOCARD_MATERIAL_BUNDLE):
                bnames.append(mc.AUTOCARD_MATERIAL_BUNDLE)
                if kind == "ac_card_swap":
                    sl = str(ent.get("source", "")).lower()
                    if sl in info["spine_cards"] and sl not in (all_ac_card_targets or set()):
                        if dm.bundle_by_name.get(mc.AUTOCARD_UI_CARD_PREFAB_BUNDLE):
                            bnames.append(mc.AUTOCARD_UI_CARD_PREFAB_BUNDLE)
                        if dm.bundle_by_name.get(mc.AUTOCARD_SCENE_CARD_PREFAB_BUNDLE):
                            bnames.append(mc.AUTOCARD_SCENE_CARD_PREFAB_BUNDLE)
            if tl in info["scene_cards"] and dm.bundle_by_name.get(mc.AUTOCARD_SCENE_CARD_PREFAB_BUNDLE):
                bnames.append(mc.AUTOCARD_SCENE_CARD_PREFAB_BUNDLE)
            if tl in info["spine_cards"]:
                if dm.bundle_by_name.get(mc.AUTOCARD_UI_CARD_PREFAB_BUNDLE):
                    bnames.append(mc.AUTOCARD_UI_CARD_PREFAB_BUNDLE)
                if dm.bundle_by_name.get(mc.AUTOCARD_SCENE_CARD_PREFAB_BUNDLE):
                    bnames.append(mc.AUTOCARD_SCENE_CARD_PREFAB_BUNDLE)
        elif kind == "ac_role_swap":
            t_bn = f"art_autocard_spine_roles_role{ent['target']}_ani"
            if dm.bundle_by_name.get(t_bn):
                bnames.append(t_bn)
            if opts.get("sync_ui", True):
                bnames.append(mc.AUTOCARD_ROLE_CARD_BUNDLE)
                bnames.append(mc.AUTOCARD_ROLE_HEAD_BUNDLE)
        elif kind == "ac_role_custom":
            bnames.append(mc.AUTOCARD_ROLE_HEAD_BUNDLE if opts.get("slot") == "head" else mc.AUTOCARD_ROLE_CARD_BUNDLE)
        elif kind == "ac_player_ui_custom":
            bnames.append(mc.AUTOCARD_MINIPET_BUNDLE)
        elif kind == "ac_player_spine_custom":
            bnames.append(mc.AUTOCARD_SPINE_CHAR_SHARE_FMT % str(ent["target"]).lower())
        elif kind == "ac_video_custom":
            bnames.append(mc.AUTOCARD_VIDEO_BUNDLE)
        elif kind == "ac_cv_subtitles":
            touches_cfg = True
        elif kind == "ac_cv_audio_custom":
            bnames.append(str(opts.get("bundle_name") or (mc.AUTOCARD_CV_BUNDLE_FMT % str(ent["target"]))))
        elif kind == "ac_player_diy":
            t_orig_res = str(opts.get("target_orig_res") or "").lower()
            sh_res = str(opts.get("shell_res") or "").lower()
            m_res = str(opts.get("model_res") or "").lower()
            v_mode = str(opts.get("video_mode") or "")
            if (t_orig_res and sh_res and t_orig_res != sh_res) or v_mode.startswith("preset:"):
                bnames.append(mc.AUTOCARD_LITTLEHERO_BUNDLE)
            if sh_res and m_res and sh_res != m_res:
                bnames.append(mc.AUTOCARD_SPINE_CHAR_META_FMT % sh_res)
            if m_res and ((sh_res and sh_res != m_res) or opts.get("anim_aliases") or opts.get("custom_spine_files")):
                bnames.append(mc.AUTOCARD_SPINE_CHAR_SHARE_FMT % m_res)
            if opts.get("ui_source_id") or opts.get("custom_ui_files"):
                bnames.append(mc.AUTOCARD_MINIPET_BUNDLE)
            if v_mode.startswith("custom") and ent.get("custom_video_file"):
                bnames.append(mc.AUTOCARD_VIDEO_BUNDLE)
            if opts.get("cv_source_id"):
                bnames.append(mc.AUTOCARD_CV_BUNDLE_FMT % str(ent["target"]))
            touches_cfg = bool((t_orig_res and sh_res and t_orig_res != sh_res) or opts.get("cv_source_id"))

        # Deduplicate while preserving order
        dedup_bnames = list(dict.fromkeys(bnames))
        return dedup_bnames, touches_cfg

    def inspect_live_status(self, game_root: str) -> Dict[str, Dict[str, Any]]:
        """Check whether every active Somua/AutoCard entry is genuinely live in current DefaultPackage & ConfigPackage."""
        norm = ge.normalize_game_root(game_root)
        st = self._load_state()
        entries: List[Dict[str, Any]] = st.get("entries", [])
        if not norm or not entries:
            return {}

        try:
            ver, _, _, _, dm = ym.load_package_manifest(norm, mc.DEFAULT_PKG)
            _, def_cdir = ym.package_dirs(norm, mc.DEFAULT_PKG)
            cfg_ver, _, _, _, cfg_m = ym.load_package_manifest(norm, mc.CONFIG_PKG)
            _, cfg_cdir = ym.package_dirs(norm, mc.CONFIG_PKG)
        except Exception:
            return {e["id"]: {"live": False, "reason": "无法读取游戏清单"} for e in entries}

        vb = (st.get("baselines") or {}).get(ver) or {}
        built_sigs = vb.get("built_sigs") or {}
        cfg_rec = (st.get("config_baseline") or {}).get(cfg_ver)
        cfg_bundle = cfg_m.bundles[0] if cfg_m.bundles else None
        cfg_live_ok = False
        if cfg_rec and cfg_bundle and cfg_bundle.fhash != cfg_rec.get("orig_cfg_fhash"):
            _, cdp, _ = ym.bundle_cache_paths(cfg_cdir, cfg_bundle.fhash)
            cfg_live_ok = os.path.isfile(cdp)

        has_ac_cards = any(e.get("kind") in ("ac_card_swap", "ac_card_custom") for e in entries)
        ac_skin_info = (
            self._get_autocard_skin_render_info(norm, ver, st, dm, def_cdir) if has_ac_cards else None
        )
        all_ac_card_targets = {
            str(e["target"]).lower() for e in entries if e.get("kind") in ("ac_card_swap", "ac_card_custom")
        }

        out: Dict[str, Dict[str, Any]] = {}
        for ent in entries:
            eid = ent["id"]
            bnames, touches_cfg = self._bundles_for_entry(
                ent, dm, ac_skin_info=ac_skin_info, all_ac_card_targets=all_ac_card_targets
            )
            live = True
            reason = "已生效"
            for bn in bnames:
                sig_rec = built_sigs.get(bn)
                cur_b = dm.bundle_by_name.get(bn)
                if not sig_rec or not cur_b:
                    live = False
                    if bn in (
                        mc.AUTOCARD_MATERIAL_BUNDLE,
                        mc.AUTOCARD_UI_CARD_PREFAB_BUNDLE,
                        mc.AUTOCARD_SCENE_CARD_PREFAB_BUNDLE,
                    ):
                        reason = "需重载以同步史诗箔金/传说动态皮肤卡面"
                    else:
                        reason = "游戏清单已更新，需重载"
                    break
                if cur_b.fhash != sig_rec.get("fhash"):
                    live = False
                    reason = "清单哈希已被游戏覆盖，需重载"
                    break
                _, dp, _ = ym.bundle_cache_paths(def_cdir, cur_b.fhash)
                if not os.path.isfile(dp):
                    live = False
                    reason = "本地缓存文件缺失，需重载"
                    break
            if live and touches_cfg:
                if not cfg_live_ok:
                    live = False
                    reason = "配置表未同步或已被周更覆盖，需重载"
                elif ent.get("kind") == "sumo_diy" and built_sigs.get(ss.SOMUA_MASTER_BUNDLE, {}).get("diy_v") != 2:
                    live = False
                    reason = "需重载以合并全8部件进主皮肤（大厅/战斗全显）"
            out[eid] = {"live": live, "reason": reason}
        return out

    def reload_entries(
        self,
        game_root: str,
        *,
        entry_id: Optional[str] = None,
        domain: Optional[str] = None,
        force: bool = True,
        only_inactive: bool = False,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Force-reapply active Somua / AutoCard entries from official backups onto live game manifests."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            st = self._load_state()
            entries: List[Dict[str, Any]] = st.get("entries", [])
            if not entries:
                return {"reloaded": 0, "entries": []}

            if only_inactive:
                status_map = self.inspect_live_status(norm)
                target_entries = [
                    e
                    for e in entries
                    if (not domain or e.get("domain") == domain)
                    and (not entry_id or e.get("id") == entry_id)
                    and not status_map.get(e["id"], {}).get("live", False)
                ]
                if not target_entries:
                    return {"reloaded": 0, "entries": entries}
            else:
                target_entries = [
                    e
                    for e in entries
                    if (not domain or e.get("domain") == domain)
                    and (not entry_id or e.get("id") == entry_id)
                ]
                if not target_entries:
                    return {"reloaded": 0, "entries": entries}

            ver, _, _, _, dm = ym.load_package_manifest(norm, mc.DEFAULT_PKG)
            _, def_cdir = ym.package_dirs(norm, mc.DEFAULT_PKG)
            vb = self._get_ver_baseline(st, ver)
            built_sigs: Dict[str, Any] = vb.setdefault("built_sigs", {})

            if force:
                if not entry_id and not domain:
                    built_sigs.clear()
                else:
                    has_ac_cards = any(e.get("kind") in ("ac_card_swap", "ac_card_custom") for e in entries)
                    ac_skin_info = (
                        self._get_autocard_skin_render_info(norm, ver, st, dm, def_cdir) if has_ac_cards else None
                    )
                    all_ac_card_targets = {
                        str(e["target"]).lower() for e in entries if e.get("kind") in ("ac_card_swap", "ac_card_custom")
                    }
                    for ent in target_entries:
                        bnames, _ = self._bundles_for_entry(
                            ent, dm, ac_skin_info=ac_skin_info, all_ac_card_targets=all_ac_card_targets
                        )
                        for bn in bnames:
                            built_sigs.pop(bn, None)

            self._reconcile(norm, st, tag="reload", log=log)
            log(f"[一键重载] 已重新应用 {len(target_entries)} 项苏摩 / 群星牌换肤")
            return {"reloaded": len(target_entries), "entries": st["entries"]}

    # ------------------------------------------------------------------
    # Restore one / domain / all (byte-exact official restore!)
    # ------------------------------------------------------------------
    def restore_entry(self, game_root: str, entry_id: str, log: LogFn = print) -> Dict[str, Any]:
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            st = self._load_state()
            before = len(st["entries"])
            removed = [e for e in st["entries"] if e.get("id") == entry_id]
            st["entries"] = [e for e in st["entries"] if e.get("id") != entry_id]
            if len(st["entries"]) == before:
                return {"restored": 0, "entries": st["entries"]}
            self._reconcile(norm, st, tag="restore_one", log=log)
            log(f"[还原] 已撤销：{removed[0].get('label', entry_id)}")
            return {"restored": len(removed), "entries": st["entries"]}

    def restore_all(
        self,
        game_root: str,
        *,
        domain: Optional[str] = None,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            st = self._load_state()
            if domain:
                removed = [e for e in st["entries"] if e.get("domain") == domain]
                st["entries"] = [e for e in st["entries"] if e.get("domain") != domain]
            else:
                removed = list(st["entries"])
                st["entries"] = []
            has_leftover_baseline = bool(st.get("baselines")) or bool(st.get("config_baseline"))
            if not removed and not has_leftover_baseline:
                return {"restored": 0, "entries": st["entries"]}
            self._reconcile(norm, st, tag=f"restore_{domain or 'all'}", log=log)
            tag_cn = {"sumo": "苏摩", "autocard": "群星牌"}.get(domain or "", "苏摩与群星牌")
            log(f"[还原] 已无损还原全部 {tag_cn} 修改（共 {len(removed)} 项）")
            return {"restored": len(removed), "entries": st["entries"]}
