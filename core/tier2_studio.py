"""Tier-2 PC Workbench Extensions for SeerSkin Studio:
1. Full-game BGM map-name resolver (`map.bytes`) + 101-clip System/Battle SFX Studio (`game_audios_effect*`)
   - Multi-clip shared `.resource` lossless repacker (32-byte aligned FSB5 slicing, surgical single-clip restore)
2. Peak Jihad (巅峰圣战) & PetBag (精灵背包) UI Packs + Standalone Wallpapers
3. Base Room Wallpapers (`room.bytes` × 36 HD 1920x1120) + 506 Furniture Items (`furniture.bytes` + `itemsOptimizeCatItems5.bytes`)
   + Map Player Trail & Chat Bubble Customization (`game_prefabs_sceneobjects`, `art_ui_common`)
"""

from __future__ import annotations

import os
import re
import struct
import threading
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import UnityPy

from . import game_env as ge
from . import littlehero_studio as lhs
from . import skill_fx_studio as sfx
from . import ui_atlas_patcher as uap
from . import yoo_manifest as ym

DEF_PKG = "DefaultPackage"
LogFn = Callable[[str], None]

_CFG_CACHE_LOCK = threading.Lock()
_MAP_BGM_CACHE: Dict[str, Dict[str, List[str]]] = {}
_ROOM_NAME_CACHE: Dict[str, Dict[int, str]] = {}
_FURN_NAME_CACHE: Dict[str, Dict[str, str]] = {}

_SFX_META_LOCK = threading.Lock()
_SFX_META_CACHE: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}


# ---------------------------------------------------------------------------
# 1. Exact Read-Only ConfigPackage Name Resolvers (`map`, `room`, `furniture`)
# ---------------------------------------------------------------------------
def _extract_textasset_payload(raw_ta: Optional[bytes]) -> Optional[bytes]:
    if not raw_ta or len(raw_ta) < 8:
        return None
    nlen = struct.unpack_from("<I", raw_ta, 0)[0]
    pos = 4 + ((nlen + 3) & ~3)
    if pos + 4 > len(raw_ta):
        return None
    slen = struct.unpack_from("<I", raw_ta, pos)[0]
    if pos + 4 + slen > len(raw_ta):
        return None
    return raw_ta[pos + 4 : pos + 4 + slen]


def _cfg_version_key(game_root: str) -> str:
    try:
        ver, _, _, _, _ = ym.load_package_manifest(game_root, "ConfigPackage")
        return f"{os.path.abspath(game_root)}::{ver}"
    except Exception:
        return os.path.abspath(game_root)


def parse_map_bgm_names(game_root: str) -> Dict[str, List[str]]:
    """Parse `map.bytes` -> {bgm_key_lower: [Chinese map names]}."""
    ck = _cfg_version_key(game_root)
    with _CFG_CACHE_LOCK:
        hit = _MAP_BGM_CACHE.get(ck)
        if hit is not None:
            return hit

    out: Dict[str, List[str]] = {}
    try:
        mb = _extract_textasset_payload(ym.load_config_textasset_raw(game_root, "map"))
        if mb and len(mb) >= 5:
            cnt = struct.unpack_from("<i", mb, 1)[0]
            p = 5

            def _skip_i32_arr(pos: int) -> int:
                if pos >= len(mb):
                    return len(mb)
                if mb[pos]:
                    pos += 1
                    n = struct.unpack_from("<i", mb, pos)[0]
                    return pos + 4 + 4 * max(0, n)
                return pos + 1

            for _ in range(cnt):
                if p + 4 > len(mb):
                    break
                ln0 = struct.unpack_from("<H", mb, p)[0]
                p += 2 + ln0
                ln1 = struct.unpack_from("<H", mb, p)[0]
                p += 2 + ln1
                p += 8
                for _ in range(6):
                    p = _skip_i32_arr(p)
                p += 4
                if p + 6 > len(mb):
                    break
                p += 4  # mapId
                ln2 = struct.unpack_from("<H", mb, p)[0]
                p += 2
                mname = mb[p : p + ln2].decode("utf-8", errors="ignore").strip()
                p += ln2
                ln3 = struct.unpack_from("<H", mb, p)[0]
                p += 2 + ln3
                p += 4  # resId
                ln4 = struct.unpack_from("<H", mb, p)[0]
                p += 2
                bgm = mb[p : p + ln4].decode("utf-8", errors="ignore").strip()
                p += ln4
                if bgm and mname and not mname.startswith("暂未开放"):
                    k = bgm.lower()
                    lst = out.setdefault(k, [])
                    if mname not in lst:
                        lst.append(mname)
    except Exception:
        pass

    with _CFG_CACHE_LOCK:
        _MAP_BGM_CACHE.clear()
        _MAP_BGM_CACHE[ck] = out
    return out


def parse_room_names(game_root: str) -> Dict[int, str]:
    """Parse `room.bytes` -> {room_id (500001..): Chinese room name}."""
    ck = _cfg_version_key(game_root)
    with _CFG_CACHE_LOCK:
        hit = _ROOM_NAME_CACHE.get(ck)
        if hit is not None:
            return hit

    out: Dict[int, str] = {}
    try:
        rb = _extract_textasset_payload(ym.load_config_textasset_raw(game_root, "room"))
        if rb and len(rb) >= 5:
            cnt = struct.unpack_from("<i", rb, 1)[0]
            p = 5

            def _skip_arr(pos: int) -> int:
                if pos >= len(rb):
                    return len(rb)
                if rb[pos]:
                    pos += 1
                    n = struct.unpack_from("<i", rb, pos)[0]
                    return pos + 4 + 4 * max(0, n)
                return pos + 1

            for _ in range(cnt):
                p = _skip_arr(p)
                if p + 6 > len(rb):
                    break
                rid = struct.unpack_from("<i", rb, p)[0]
                p += 4
                nlen = struct.unpack_from("<H", rb, p)[0]
                p += 2
                nm = rb[p : p + nlen].decode("utf-8", errors="ignore").strip()
                p += nlen
                p = _skip_arr(p)
                p += 4
                p = _skip_arr(p)
                if nm:
                    out[rid] = nm
    except Exception:
        pass

    with _CFG_CACHE_LOCK:
        _ROOM_NAME_CACHE.clear()
        _ROOM_NAME_CACHE[ck] = out
    return out


def parse_furniture_names(game_root: str) -> Dict[str, str]:
    """Merge `furniture.bytes` + `itemsOptimizeCatItems5.bytes` -> {item_id_str: Chinese name}."""
    ck = _cfg_version_key(game_root)
    with _CFG_CACHE_LOCK:
        hit = _FURN_NAME_CACHE.get(ck)
        if hit is not None:
            return hit

    out: Dict[str, str] = {}
    try:
        ib = _extract_textasset_payload(ym.load_config_textasset_raw(game_root, "itemsOptimizeCatItems5"))
        if ib and len(ib) >= 5:
            cnt = struct.unpack_from("<i", ib, 1)[0]
            p = 5
            for _ in range(cnt):
                if p + 18 > len(ib):
                    break
                p += 8
                fid = struct.unpack_from("<i", ib, p)[0]
                p += 8
                ln = struct.unpack_from("<H", ib, p)[0]
                p += 2
                nm = ib[p : p + ln].decode("utf-8", errors="ignore").strip()
                p += ln + 24
                if nm:
                    out[str(fid)] = nm
    except Exception:
        pass

    try:
        fb = _extract_textasset_payload(ym.load_config_textasset_raw(game_root, "furniture"))
        if fb and len(fb) >= 5:
            cnt = struct.unpack_from("<i", fb, 1)[0]
            p = 5
            for _ in range(cnt):
                if p + 16 > len(fb):
                    break
                p += 8
                ln0 = struct.unpack_from("<H", fb, p)[0]
                p += 2 + ln0
                fid = struct.unpack_from("<i", fb, p)[0]
                p += 4
                ln1 = struct.unpack_from("<H", fb, p)[0]
                p += 2
                nm = fb[p : p + ln1].decode("utf-8", errors="ignore").strip()
                p += ln1 + 8
                if nm:
                    out[str(fid)] = nm
    except Exception:
        pass

    with _CFG_CACHE_LOCK:
        _FURN_NAME_CACHE.clear()
        _FURN_NAME_CACHE[ck] = out
    return out


# ---------------------------------------------------------------------------
# 2. Extra Featured BGMs + 101-Clip SFX Studio
# ---------------------------------------------------------------------------
EXTRA_FEATURED_BGMS: List[Dict[str, str]] = [
    {"bundle": "game_audios_bgm_topfight_sound", "title": "巅峰圣战 · 竞技对战 BGM（TopFight_Sound）", "scene": "对战音乐"},
    {"bundle": "game_audios_bgm_sound_souma_bgm_6000day_pro", "title": "苏摩 · 6000天纪念主题曲（Pro）", "scene": "主题活动"},
    {"bundle": "game_audios_bgm_sound_souma_bgm_6000day_pre", "title": "苏摩 · 6000天纪念主题曲（Pre）", "scene": "主题活动"},
    {"bundle": "game_audios_bgm_bgm_206", "title": "克洛斯星 · 经典怀旧原声（BGM_206）", "scene": "经典地图"},
    {"bundle": "game_audios_bgm_bgm_006", "title": "海洋星 · 深水区经典原声（BGM_006）", "scene": "经典地图"},
    {"bundle": "game_audios_bgm_bgm_104a", "title": "瞭望舱 · 飞船观测室原声（BGM_104A）", "scene": "经典地图"},
    {"bundle": "game_audios_bgm_swordcoralbgm", "title": "剑影珊瑚 · 主题配乐", "scene": "主题活动"},
]

SFX_BUNDLE_LABELS: Dict[str, str] = {
    "game_audios_effect": "核心系统与战斗音效",
    "game_audios_effect_aurumendgame": "秘境/活动技能音效",
    "game_audios_effect_bagtower": "背包爬塔攻击音效",
    "game_audios_effect_cavernshuttle": "洞穴穿梭玩法音效",
    "game_audios_effect_chessgame": "自走棋战棋音效",
    "game_audios_effect_deepsea": "深海探索玩法音效",
    "game_audios_effect_duelgame": "对决小游戏音效",
    "game_audios_effect_legendofdice": "骰子传说玩法音效",
    "game_audios_effect_mark_wheel": "刻印轮盘抽奖音效",
    "game_audios_effect_oceanstar": "海洋星音符乐器音效",
    "game_audios_effect_pet_recruit": "精灵招募抽卡音效",
    "game_audios_effect_puchushow": "演出展示音效",
    "game_audios_effect_snowballgame": "滚雪球玩法音效",
    "game_audios_effect_zuma": "祖玛玩法音效",
}

SFX_CLIP_LABELS: Dict[str, str] = {
    "Sound_Win": "战斗胜利结算音效",
    "Sound_Lost": "战斗失败结算音效",
    "ButtonHit": "通用按钮点击音效（主）",
    "Effect_ClickOnButton": "界面按钮点击音效",
    "Effect_ClickOnTab": "页签切换点击音效",
    "Effcet_ClickOnDialog": "对话框点击音效",
    "click": "轻触点击音效（通用）",
    "Effect_WoodClick": "木质轻敲点击音效",
    "dangoClick": "团子/活动点击音效",
    "Effect_GetPet": "获得新精灵庆祝音效",
    "Effect_GetItems": "获得道具弹窗音效",
    "Effect_GetAchieve": "解锁成就称号音效",
    "Effect_GetHeadFrame": "获得头像框音效",
    "Effect_DrawPet": "精灵抽卡演出音效",
    "Effect_DrawPetSkip": "跳过抽卡演出音效",
    "Effect_DrawMark": "刻印抽取轮盘音效",
    "Effect_DrawMarkOpen": "刻印开箱揭示音效",
    "Effect_EquipmentMark": "镶嵌/装配刻印音效",
    "Effect_DiamondUpgrade": "钻石/高级强化音效",
    "Effect_Upgrade": "常规升级强化音效",
    "Effect_Interlude": "过场转场提示音效",
    "flipPage": "图鉴/书页翻页音效",
    "pencilWriting": "书写笔记音效",
    "crystalloop": "水晶共鸣循环音效",
    "dangoLv": "团子升级音效",
    "spring_baozhu": "新春爆竹音效",
    "spring_drum": "新春锣鼓音效",
    "spring_laohuji": "抽奖机转动音效",
    "spring_nienie": "软萌捏捏音效",
    "xinshou3": "新手引导提示音效",
    "mark_wheel_effect": "刻印轮盘完整转动音效",
    "bagTowerSound_atk": "爬塔攻击打击音效",
    "duelClick": "对决界面点击音效",
}


def _inspect_sfx_bundle_clips(dp: str, bname: str, fhash: str) -> List[Dict[str, Any]]:
    ck = (bname, fhash)
    with _SFX_META_LOCK:
        hit = _SFX_META_CACHE.get(ck)
        if hit is not None:
            return hit
    clips: List[Dict[str, Any]] = []
    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    for o in env.objects:
        if o.type.name == "AudioClip":
            d = o.read()
            nm = str(getattr(d, "m_Name", "") or "")
            if not nm:
                continue
            clips.append(
                {
                    "clip": nm,
                    "duration": round(float(getattr(d, "m_Length", 0.0) or 0.0), 2),
                    "channels": int(getattr(d, "m_Channels", 1) or 1),
                    "frequency": int(getattr(d, "m_Frequency", 22050) or 22050),
                }
            )
    clips.sort(key=lambda x: (0 if x["clip"] in SFX_CLIP_LABELS else 1, x["clip"].lower()))
    with _SFX_META_LOCK:
        _SFX_META_CACHE[ck] = clips
    return clips


def list_game_sfx(
    game_root: str,
    data_root: str,
    *,
    query: str = "",
    bundle_filter: str = "",
    only_modified: bool = False,
) -> Dict[str, Any]:
    from . import media_ui_studio as mus

    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise mus.MediaUiError("请先选择有效的游戏目录")
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, dc = ym.package_dirs(norm, DEF_PKG)
    st = mus.load_media_ui_state(data_root)
    mod_map = {
        (str(e.get("bundle_name") or ""), str(e.get("clip_name") or "")): e
        for e in (st.get("entries") or [])
        if e.get("kind") == "game_sfx"
    }

    q = str(query or "").strip().lower()
    bf = str(bundle_filter or "").strip().lower()

    sfx_bundles = sorted(
        [b for b in dm.bundles if "audios_effect" in b.name.lower()],
        key=lambda x: (0 if x.name == "game_audios_effect" else 1, x.name),
    )
    bundle_summaries: List[Dict[str, Any]] = []
    items: List[Dict[str, Any]] = []
    total_clips = 0

    for b in sfx_bundles:
        _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
        if not os.path.isfile(dp):
            continue
        clips = _inspect_sfx_bundle_clips(dp, b.name, b.fhash)
        total_clips += len(clips)
        blabel = SFX_BUNDLE_LABELS.get(b.name, b.name.replace("game_audios_effect_", ""))
        bundle_summaries.append({"bundle": b.name, "label": blabel, "count": len(clips)})
        if bf and b.name.lower() != bf:
            continue
        for c in clips:
            cn = c["clip"]
            title = SFX_CLIP_LABELS.get(cn, cn)
            mod_e = mod_map.get((b.name, cn))
            if only_modified and not mod_e:
                continue
            if q and (
                q not in cn.lower()
                and q not in title.lower()
                and q not in blabel.lower()
                and q not in b.name.lower()
            ):
                continue
            items.append(
                {
                    "bundle": b.name,
                    "bundle_label": blabel,
                    "clip": cn,
                    "title": title,
                    "duration": c["duration"],
                    "channels": c["channels"],
                    "frequency": c["frequency"],
                    "is_core": b.name == "game_audios_effect",
                    "featured": cn in SFX_CLIP_LABELS,
                    "modified": mod_e is not None,
                    "mod_desc": (mod_e or {}).get("source_desc", ""),
                    "entry_id": (mod_e or {}).get("id", ""),
                }
            )

    items.sort(
        key=lambda x: (
            0 if x["modified"] else 1,
            0 if x["is_core"] else 1,
            0 if x["featured"] else 1,
            x["bundle"],
            x["clip"].lower(),
        )
    )
    return {
        "total_all": total_clips,
        "matched": len(items),
        "bundles": bundle_summaries,
        "items": items,
    }


def extract_sfx_wav(game_root: str, bundle_name: str, clip_name: str) -> bytes:
    from . import media_ui_studio as mus

    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise mus.MediaUiError("游戏目录无效")
    bn = str(bundle_name or "").strip()
    cn = str(clip_name or "").strip()
    if "audios_effect" not in bn.lower() or not cn:
        raise mus.MediaUiError("无效的音效包或音效名")
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, dc = ym.package_dirs(norm, DEF_PKG)
    b = dm.bundle_by_name.get(bn)
    if not b:
        raise mus.MediaUiError(f"未找到音效包 {bn}")
    _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
    if not os.path.isfile(dp):
        dp = sfx._ensure_cached_bundle_path(norm, DEF_PKG, b.name)
    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    for o in env.objects:
        if o.type.name == "AudioClip":
            ac = o.read()
            if str(getattr(ac, "m_Name", "")) == cn:
                samps = ac.samples
                if samps:
                    return bytes(next(iter(samps.values())))
                raise mus.MediaUiError(f"音效 {cn} 解码为空")
    raise mus.MediaUiError(f"在 {bn} 中未找到音效 {cn}")


def _read_resource_bytes(env: Any) -> Tuple[str, str, bytes]:
    cab_key = next(k for k, v in env.file.files.items() if hasattr(v, "objects"))
    res_key = next((k for k in env.file.files.keys() if k.endswith(".resource") or k.endswith(".resS")), None)
    if res_key is None:
        return cab_key, f"{cab_key}.resource", b""
    entry = env.file.files[res_key]
    if hasattr(entry, "bytes"):
        raw = bytes(entry.bytes)
    elif hasattr(entry, "save"):
        raw = bytes(entry.save())
    else:
        raw = bytes(entry)
    return cab_key, res_key, raw


def _rebuild_multi_clip_bundle_bytes(
    bundle_bytes: bytes,
    replacements: Dict[str, Tuple[bytes, Dict[str, Any]]],
) -> bytes:
    """Losslessly repack a multi-AudioClip bundle's shared `.resource` stream.

    `replacements`: {clip_name: (fsb5_bytes, {m_Channels, m_Frequency, m_BitsPerSample, m_Length, m_CompressionFormat})}
    Unmodified clips keep their exact original FSB5 slice bytes & headers!
    """
    from . import media_ui_studio as mus

    env = UnityPy.load(bundle_bytes)
    cab_key, res_key, old_res = _read_resource_bytes(env)
    new_chunks = bytearray()
    hit_clips: set[str] = set()

    for o in env.objects:
        if o.type.name != "AudioClip":
            continue
        tr = o.read_typetree()
        nm = str(tr.get("m_Name") or "")
        # 32-byte alignment for FMOD/FSB5 stream safety
        pad = (-len(new_chunks)) & 31
        if pad:
            new_chunks.extend(b"\x00" * pad)
        off = len(new_chunks)

        if nm in replacements:
            fsb_data, meta = replacements[nm]
            new_chunks.extend(fsb_data)
            for mk, mv in meta.items():
                tr[mk] = mv
            tr["m_Resource"] = {
                "m_Source": f"archive:/{cab_key}/{res_key}",
                "m_Offset": off,
                "m_Size": len(fsb_data),
            }
            o.save_typetree(tr)
            hit_clips.add(nm)
        else:
            rinfo = tr.get("m_Resource") or {}
            old_off = int(rinfo.get("m_Offset", 0) or 0)
            old_sz = int(rinfo.get("m_Size", 0) or 0)
            if old_sz > 0 and old_off + old_sz <= len(old_res):
                slice_bytes = old_res[old_off : old_off + old_sz]
                new_chunks.extend(slice_bytes)
                tr["m_Resource"] = {
                    "m_Source": f"archive:/{cab_key}/{res_key}",
                    "m_Offset": off,
                    "m_Size": len(slice_bytes),
                }
                o.save_typetree(tr)

    if not hit_clips:
        raise mus.MediaUiError(f"未在资源包内匹配到目标音效: {', '.join(replacements.keys())}")

    env.file.files[res_key] = mus._ResourceBlob(bytes(new_chunks), flags=0)
    return bytes(env.file.save(packer="lz4"))


def restore_sfx_clips_in_bundle_bytes(cur_bytes: bytes, orig_bytes: bytes, clip_names: Sequence[str]) -> bytes:
    """Surgically restore specific AudioClip(s) from original bundle backup while keeping other modified clips intact."""
    want = set(clip_names)
    orig_env = UnityPy.load(orig_bytes)
    _, _, orig_res = _read_resource_bytes(orig_env)
    replacements: Dict[str, Tuple[bytes, Dict[str, Any]]] = {}
    for o in orig_env.objects:
        if o.type.name != "AudioClip":
            continue
        tr = o.read_typetree()
        nm = str(tr.get("m_Name") or "")
        if nm not in want:
            continue
        rinfo = tr.get("m_Resource") or {}
        off = int(rinfo.get("m_Offset", 0) or 0)
        sz = int(rinfo.get("m_Size", 0) or 0)
        if sz > 0 and off + sz <= len(orig_res):
            replacements[nm] = (
                orig_res[off : off + sz],
                {
                    "m_Channels": int(tr.get("m_Channels", 1)),
                    "m_Frequency": int(tr.get("m_Frequency", 22050)),
                    "m_BitsPerSample": int(tr.get("m_BitsPerSample", 16)),
                    "m_Length": float(tr.get("m_Length", 0.0)),
                    "m_CompressionFormat": int(tr.get("m_CompressionFormat", 0)),
                },
            )
    if not replacements:
        return cur_bytes
    return _rebuild_multi_clip_bundle_bytes(cur_bytes, replacements)


def replace_sfx_clip(
    game_root: str,
    data_root: str,
    bundle_name: str,
    clip_name: str,
    audio_path: str,
    *,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Replace a single AudioClip inside any `DefaultPackage/game_audios_effect*` bundle."""
    from . import media_ui_studio as mus

    with mus._LOCK:
        norm = mus._ensure_game_writable(game_root)
        bn = str(bundle_name or "").strip()
        cn = str(clip_name or "").strip()
        if "audios_effect" not in bn.lower() or not cn:
            raise mus.MediaUiError("请选择有效的音效包和音效条目")
        if not os.path.isfile(audio_path):
            raise mus.MediaUiError(f"音频文件不存在: {audio_path}")

        pcm, sr, ch, dur = sfx.decode_audio_file_to_pcm16(audio_path)
        if not pcm or dur <= 0.02:
            raise mus.MediaUiError("所选音频文件解码后为空")
        fsb5_bytes = lhs.build_pcm16_fsb5(pcm, sr, ch)
        aud_name = os.path.basename(audio_path)

        _, dmp, dhp, raw_dm, dm = ym.load_package_manifest(norm, DEF_PKG)
        _, dc = ym.package_dirs(norm, DEF_PKG)
        b = dm.bundle_by_name.get(bn)
        if not b:
            raise mus.MediaUiError(f"未找到音效包 {bn}")
        _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
        if not os.path.isfile(dp):
            dp = sfx._ensure_cached_bundle_path(norm, DEF_PKG, b.name)
        ge.preserve_original_bundle(data_root, DEF_PKG, b.fhash, dp)

        st = mus.load_media_ui_state(data_root)
        orig_rec = mus._record_orig_bundle(st, DEF_PKG, b.name, b.fhash, b.fcrc, b.fsize)

        with open(dp, "rb") as f:
            cur_bytes = f.read()
        new_bytes = _rebuild_multi_clip_bundle_bytes(
            cur_bytes,
            {
                cn: (
                    fsb5_bytes,
                    {
                        "m_Channels": int(ch),
                        "m_Frequency": int(sr),
                        "m_BitsPerSample": 16,
                        "m_Length": float(dur),
                        "m_CompressionFormat": 0,
                    },
                )
            },
        )
        nfh, nfc, nfs = mus._write_cache_bundle(dc, new_bytes)
        new_dm_raw = ym.patch_manifest_bytes(raw_dm, [(b, nfh, nfc, nfs)])
        ge.atomic_write_bytes(dmp, new_dm_raw)
        ge.atomic_write_bytes(dhp, ym.compute_md5(new_dm_raw).encode("ascii"))

        eid = f"sfx_{bn}__{cn}"
        cached_aud = ""
        try:
            ext_a = os.path.splitext(audio_path)[1] or ".wav"
            with open(audio_path, "rb") as _af:
                cached_aud = mus._cache_media_source(data_root, eid, _af.read(), ext_a)
        except Exception:
            cached_aud = audio_path

        title = SFX_CLIP_LABELS.get(cn, cn)
        # Update any sibling entries on the same bundle to the new live fhash so live-check stays true!
        for e in st["entries"]:
            if e.get("pkg") == DEF_PKG and e.get("bundle_name") == bn:
                e["new_fhash"] = nfh

        st["entries"] = [e for e in st["entries"] if e.get("id") != eid]
        st["entries"].append(
            {
                "id": eid,
                "kind": "game_sfx",
                "label": f"音效 · {title} ({cn})",
                "source_desc": f"{aud_name} ({dur:.2f}s)",
                "cache_path": cached_aud,
                "pkg": DEF_PKG,
                "bundle_name": bn,
                "clip_name": cn,
                "orig_fhash": orig_rec["orig_fhash"],
                "new_fhash": nfh,
                "updated_at": mus._now_str(),
            }
        )
        mus.save_media_ui_state(data_root, st)
        log(f"[音效替换] 已将「{title}」({bn}/{cn}) 替换为 {aud_name} ({dur:.2f}s)")
        return {"id": eid, "bundle": bn, "clip": cn, "audio_name": aud_name, "duration": round(dur, 2), "new_fhash": nfh}


# ---------------------------------------------------------------------------
# 3. Standalone Wallpapers Studio: Peak Jihad Backgrounds & 36 Base Rooms
# ---------------------------------------------------------------------------
PEAK_BG_CURATED: List[Dict[str, str]] = [
    {"bundle": "game_bg_static_yearvip2026", "title": "巅峰竞技模式 · 默认大背景（2026赛季）", "desc": "竞技模式界面默认全景背景（2016×960）", "group": "巅峰全景背景"},
    {"bundle": "art_ui_background_dfbg", "title": "巅峰首页 · 静态默认背景（dfbg）", "desc": "巅峰圣战首页视频回退/静态背景（1136×640）", "group": "巅峰全景背景"},
    {"bundle": "game_bg_static_peakjihadcostmode", "title": "巅峰费用模式 · 默认大背景", "desc": "巅峰大师/费用模式全景大背景（2016×960）", "group": "巅峰全景背景"},
    {"bundle": "art_ui_background_peakjihadroompanel_bg", "title": "巅峰圣战 · 房间主背景", "desc": "巅峰自由/竞技对战房间全景背景（2016×960）", "group": "巅峰全景背景"},
    {"bundle": "art_ui_background_peakjihad_common_panel_bg", "title": "巅峰圣战 · 通用大厅背景", "desc": "巅峰圣战通用模块大底图（2016×960）", "group": "巅峰全景背景"},
    {"bundle": "art_ui_background_peakjihadordermain_bg", "title": "巅峰圣战令 · 主界面背景", "desc": "巅峰战令主界面全景背景（2016×960）", "group": "巅峰全景背景"},
    {"bundle": "art_ui_background_peakjihadorder_bg_jinjie", "title": "巅峰圣战令 · 进阶页面背景", "desc": "巅峰战令进阶界面全景背景（2016×960）", "group": "巅峰全景背景"},
    {"bundle": "art_ui_background_peakjihadordermain_bg_keli", "title": "巅峰圣战令 · 光粒叠加层", "desc": "巅峰战令粒子光效叠加层（2048×1149）", "group": "巅峰全景背景"},
    {"bundle": "art_ui_background_peakjihadmatchwaitmodepanel_bg", "title": "巅峰匹配 · 等待横幅底图", "desc": "匹配寻找对手时的横向底图（1136×248）", "group": "匹配与模式卡片"},
    {"bundle": "game_spinedata_peakjihad_pipei", "title": "巅峰匹配 · Spine 动态特效贴图", "desc": "匹配倒计时 Spine 动效图集（2048×1024）", "group": "匹配与模式卡片"},
    {"bundle": "art_ui_background_peakjihad_anniubg", "title": "巅峰首页 · 底部模式入口底板", "desc": "巅峰首页功能按钮大底板（1844×492）", "group": "匹配与模式卡片"},
    {"bundle": "art_ui_background_peakjihad_sports_mode_rightbg", "title": "竞技模式 · 右侧海报底图", "desc": "巅峰竞技模式右侧展示卡片（640×640）", "group": "匹配与模式卡片"},
    {"bundle": "art_ui_background_peakjihad_sports_mode_rightbg_costmode", "title": "巅峰费用模式 · 右侧海报底图", "desc": "费用模式右侧展示卡片（640×640）", "group": "匹配与模式卡片"},
    {"bundle": "art_ui_background_peakjihad_wild_mode_rightbg", "title": "狂野模式 · 右侧海报底图", "desc": "巅峰狂野模式右侧展示卡片（640×640）", "group": "匹配与模式卡片"},
    {"bundle": "art_ui_background_peakjihad_leisure_mode_ima6", "title": "休闲 6v6 模式卡片图", "desc": "巅峰休闲 6v6 竖版卡片（416×864）", "group": "匹配与模式卡片"},
    {"bundle": "art_ui_background_peakjihad_leisure_mode_ima3", "title": "休闲 3v3 模式卡片图", "desc": "巅峰休闲 3v3 竖版卡片（408×864）", "group": "匹配与模式卡片"},
    {"bundle": "art_ui_background_peakjihad_leisure_mode_imafree", "title": "自由模式卡片图", "desc": "巅峰自由模式竖版卡片（408×864）", "group": "匹配与模式卡片"},
    {"bundle": "art_ui_background_peakjihadfirstpage_train_itembg", "title": "训练模式入口竖图", "desc": "巅峰首页训练项卡片（484×816）", "group": "匹配与模式卡片"},
    {"bundle": "art_ui_background_peakjihadordermain_img_role", "title": "巅峰战令 · 主角立绘大图", "desc": "巅峰战令右侧大立绘（1937×2048）", "group": "战令与奖励装饰"},
]


def _pick_primary_tex_name(bundle_path: str, bundle_hash: str) -> Tuple[str, int, int]:
    info = uap.inspect_bundle_cached(bundle_path, bundle_hash)
    if info["standalone_textures"]:
        best = max(info["standalone_textures"], key=lambda x: x["width"] * x["height"])
        return best["name"], int(best["width"]), int(best["height"])
    if info["sprites"]:
        best_nm, best_sp = max(info["sprites"].items(), key=lambda kv: kv[1]["width"] * kv[1]["height"])
        return best_nm, int(best_sp["width"]), int(best_sp["height"])
    return "", 0, 0


def list_standalone_bgs(
    game_root: str,
    data_root: str,
    category: str = "peak_bg",
    *,
    query: str = "",
    only_modified: bool = False,
) -> Dict[str, Any]:
    """List standalone single-texture wallpaper bundles (`peak_bg` or `room_bg`)."""
    from . import media_ui_studio as mus

    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise mus.MediaUiError("请先选择有效的游戏目录")
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, dc = ym.package_dirs(norm, DEF_PKG)
    st = mus.load_media_ui_state(data_root)
    mod_by_bn = {
        str(e.get("bundle_name") or ""): e
        for e in (st.get("entries") or [])
        if e.get("kind") == "standalone_bg"
    }

    q = str(query or "").strip().lower()
    cat = str(category or "peak_bg").strip().lower()
    items: List[Dict[str, Any]] = []

    if cat == "room_bg":
        room_names = parse_room_names(norm)
        rbs = sorted([b for b in dm.bundles if b.name.startswith("art_ui_roombg_")], key=lambda x: x.name)
        for idx, b in enumerate(rbs):
            m_id = re.search(r"map_(\d+)_bg", b.name)
            rid = int(m_id.group(1)) if m_id else 0
            rname = room_names.get(rid, f"基地房型 #{rid or (idx + 1)}")
            title = f"{rname}（#{rid}）" if rid else rname
            mod_e = mod_by_bn.get(b.name)
            if only_modified and not mod_e:
                continue
            if q and q not in title.lower() and q not in b.name.lower() and q not in str(rid):
                continue
            _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
            cached = os.path.isfile(dp)
            w, h = 1920, 1120
            if cached:
                try:
                    _, tw, th = _pick_primary_tex_name(dp, b.fhash)
                    if tw > 0 and th > 0:
                        w, h = tw, th
                except Exception:
                    pass
            items.append(
                {
                    "category": "room_bg",
                    "bundle": b.name,
                    "room_id": rid,
                    "title": title,
                    "desc": f"基地小屋全屏壁纸 · {w}×{h}",
                    "group": "基地小屋壁纸",
                    "width": w,
                    "height": h,
                    "cached": cached,
                    "featured": idx < 12,
                    "order": idx,
                    "modified": mod_e is not None,
                    "mod_desc": (mod_e or {}).get("source_desc", ""),
                    "entry_id": (mod_e or {}).get("id", ""),
                }
            )
    else:
        cur_map = {c["bundle"]: (i, c) for i, c in enumerate(PEAK_BG_CURATED)}
        pbs = [
            b
            for b in dm.bundles
            if (b.name.startswith("art_ui_background_") and ("peak" in b.name.lower() or "jihad" in b.name.lower()))
            or b.name in ("game_spinedata_peakjihad_pipei", "art_ui_background_dfbg", "game_bg_static_yearvip2026", "game_bg_static_peakjihadcostmode")
        ]
        for b in pbs:
            ci = cur_map.get(b.name)
            order = ci[0] if ci else 999
            meta = ci[1] if ci else None
            short = b.name.replace("art_ui_background_", "")
            title = meta["title"] if meta else f"巅峰背景 · {short}"
            desc = meta["desc"] if meta else b.name
            grp = meta["group"] if meta else "其他巅峰组件背景"
            mod_e = mod_by_bn.get(b.name)
            if only_modified and not mod_e:
                continue
            if q and q not in title.lower() and q not in desc.lower() and q not in b.name.lower() and q not in grp.lower():
                continue
            _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
            cached = os.path.isfile(dp)
            w, h = 0, 0
            if cached:
                try:
                    _, w, h = _pick_primary_tex_name(dp, b.fhash)
                except Exception:
                    pass
            items.append(
                {
                    "category": "peak_bg",
                    "bundle": b.name,
                    "title": title,
                    "desc": desc if not (w and h) else f"{desc}（{w}×{h}）" if "×" not in desc else desc,
                    "group": grp,
                    "width": w,
                    "height": h,
                    "cached": cached,
                    "featured": meta is not None,
                    "order": order,
                    "modified": mod_e is not None,
                    "mod_desc": (mod_e or {}).get("source_desc", ""),
                    "entry_id": (mod_e or {}).get("id", ""),
                }
            )
        items.sort(key=lambda x: (0 if x["modified"] else 1, x["order"], x["bundle"]))

    return {"category": cat, "total": len(items), "items": items}


def _is_allowed_standalone_bg_bundle(bn: str) -> bool:
    low = bn.lower()
    return (
        low.startswith("art_ui_roombg_")
        or (low.startswith("art_ui_background_") and ("peak" in low or "jihad" in low))
        or low in ("game_spinedata_peakjihad_pipei", "art_ui_background_dfbg", "game_bg_static_yearvip2026", "game_bg_static_peakjihadcostmode")
    )


def extract_standalone_bg_png(game_root: str, bundle_name: str, *, data_root: Optional[str] = None) -> bytes:
    from . import media_ui_studio as mus

    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise mus.MediaUiError("游戏目录无效")
    bn = str(bundle_name or "").strip()
    if not _is_allowed_standalone_bg_bundle(bn):
        raise mus.MediaUiError(f"不支持的背景包: {bn}")
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, dc = ym.package_dirs(norm, DEF_PKG)
    b = dm.bundle_by_name.get(bn)
    if not b:
        raise mus.MediaUiError(f"未找到背景包 {bn}")
    _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
    if not os.path.isfile(dp):
        dp = sfx._ensure_cached_bundle_path(norm, DEF_PKG, b.name)
    item_nm, _, _ = _pick_primary_tex_name(dp, b.fhash)
    if not item_nm:
        raise mus.MediaUiError(f"{bn} 中未发现可预览纹理")
    return uap.extract_sprite_or_texture_png_cached(
        dp,
        b.fhash,
        item_nm,
        data_root=data_root,
        bundle_tag=f"{DEF_PKG}:{b.name}",
        allow_bulk=False,
    )


def replace_standalone_bg(
    game_root: str,
    data_root: str,
    bundle_name: str,
    png_bytes: bytes,
    *,
    fit_mode: str = "cover",
    label: str = "",
    log: LogFn = print,
) -> Dict[str, Any]:
    """Replace the primary Texture2D in a standalone Peak Jihad / Base Room background bundle."""
    from . import media_ui_studio as mus

    with mus._LOCK:
        norm = mus._ensure_game_writable(game_root)
        bn = str(bundle_name or "").strip()
        if not _is_allowed_standalone_bg_bundle(bn):
            raise mus.MediaUiError(f"不支持的背景包: {bn}")
        _, dmp, dhp, raw_dm, dm = ym.load_package_manifest(norm, DEF_PKG)
        _, dc = ym.package_dirs(norm, DEF_PKG)
        b = dm.bundle_by_name.get(bn)
        if not b:
            raise mus.MediaUiError(f"未找到背景包 {bn}")
        _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
        if not os.path.isfile(dp):
            dp = sfx._ensure_cached_bundle_path(norm, DEF_PKG, b.name)
        ge.preserve_original_bundle(data_root, DEF_PKG, b.fhash, dp)

        st = mus.load_media_ui_state(data_root)
        orig_rec = mus._record_orig_bundle(st, DEF_PKG, b.name, b.fhash, b.fcrc, b.fsize)

        item_nm, tw, th = _pick_primary_tex_name(dp, b.fhash)
        if not item_nm:
            raise mus.MediaUiError(f"{bn} 中未发现主纹理")

        with open(dp, "rb") as f:
            cur_bytes = f.read()
        new_bytes, summary = uap.patch_sprites_and_textures_in_bundle(
            cur_bytes,
            {item_nm: png_bytes},
            fit_mode=fit_mode or "cover",
        )
        nfh, nfc, nfs = mus._write_cache_bundle(dc, new_bytes)
        new_dm_raw = ym.patch_manifest_bytes(raw_dm, [(b, nfh, nfc, nfs)])
        ge.atomic_write_bytes(dmp, new_dm_raw)
        ge.atomic_write_bytes(dhp, ym.compute_md5(new_dm_raw).encode("ascii"))

        cat = "room_bg" if bn.startswith("art_ui_roombg_") else "peak_bg"
        display_title = bn
        if cat == "room_bg":
            m_id = re.search(r"map_(\d+)_bg", bn)
            rid = int(m_id.group(1)) if m_id else 0
            rnm = parse_room_names(norm).get(rid, f"基地房型 #{rid}")
            display_title = f"基地小屋 · {rnm}"
        else:
            cur = next((c for c in PEAK_BG_CURATED if c["bundle"] == bn), None)
            display_title = cur["title"] if cur else f"巅峰背景 · {bn.replace('art_ui_background_', '')}"

        eid = f"sbg_{bn}"
        cached_png = mus._cache_media_source(data_root, eid, png_bytes, ".png")
        src_desc = label or f"自定义壁纸 ({tw}×{th})"
        st["entries"] = [e for e in st["entries"] if e.get("id") != eid]
        st["entries"].append(
            {
                "id": eid,
                "kind": "standalone_bg",
                "category": cat,
                "label": display_title,
                "source_desc": src_desc,
                "cache_path": cached_png,
                "fit_mode": fit_mode or "cover",
                "pkg": DEF_PKG,
                "bundle_name": bn,
                "item": item_nm,
                "orig_fhash": orig_rec["orig_fhash"],
                "new_fhash": nfh,
                "updated_at": mus._now_str(),
            }
        )
        mus.save_media_ui_state(data_root, st)
        log(f"[背景换肤] 已替换「{display_title}」({bn}/{item_nm}) <- {src_desc}")
        return {"id": eid, "bundle": bn, "item": item_nm, "new_fhash": nfh, "summary": summary}


# ---------------------------------------------------------------------------
# 4. Tier-2 UI Pack Targets (Peak First / Peak BP / PetBag / Fitment / Trail / Bubble)
# ---------------------------------------------------------------------------
TIER2_UI_PACK_TARGETS: Dict[str, Dict[str, Any]] = {
    "peak_first": {
        "pkg": DEF_PKG,
        "bundle": "game_ui_peakjihadfirstpage",
        "title": "巅峰圣战 · 首页主界面（game_ui_peakjihadfirstpage）",
        "quick_items": [
            {"item": "imgBgNew", "label": "巅峰首页全景大背景", "desc": "2016×960 新版巅峰首页背景"},
            {"item": "imgPetSkin", "label": "巅峰首页展示立绘", "desc": "843×838 首页赛季精灵展示图"},
            {"item": "peakjihad_btnjingji", "label": "竞技模式大按钮", "desc": "375×375 巅峰竞技入口图标"},
            {"item": "pea_jihad_achieve_pop_achieveitembg", "label": "巅峰成就条底板", "desc": "1082×159 成就条目背景"},
            {"item": "peakjihadladder_reward_itembg", "label": "天梯奖励条底板", "desc": "1183×135 赛季奖励背景"},
        ],
    },
    "peak_bp": {
        "pkg": DEF_PKG,
        "bundle": "game_ui_peakjihadexpertmodebanpickpanel",
        "title": "巅峰圣战 · 禁选 BP 界面（peakJihadExpertModeBanPickPanel）",
        "quick_items": [
            {"item": "bg", "label": "BP 禁选全景场地背景", "desc": "2016×960 巅峰禁选界面主背景"},
            {"item": "hongdi_ufx", "label": "红方选中特效底光", "desc": "1068×341 红方阵营高亮光带"},
            {"item": "landi_ufx", "label": "蓝方选中特效底光", "desc": "1067×341 蓝方阵营高亮光带"},
            {"item": "red", "label": "红方阵营标识底板", "desc": "801×256 红方顶部状态底板"},
            {"item": "blue", "label": "蓝方阵营标识底板", "desc": "801×256 蓝方顶部状态底板"},
            {"item": "youbianpian", "label": "右侧信息边栏底板", "desc": "1074×1280 禁选右侧面板底图"},
        ],
    },
    "petbag_main": {
        "pkg": DEF_PKG,
        "bundle": "game_ui_petbag",
        "title": "精灵背包 · 主界面 UI（game_ui_petbag）",
        "quick_items": [
            {"item": "SEffectPreview_shiyi_2", "label": "魂印预览横幅底图", "desc": "1112×376 魂印效果预览图"},
            {"item": "btn_qian", "label": "精灵养成主按钮底盘", "desc": "720×720 圆形主按钮贴图"},
            {"item": "DreamStoneCompose_bgleft", "label": "梦境石合成左侧底盘", "desc": "666×666 合成轮盘底图"},
            {"item": "newpetbagskill2_tipsditu", "label": "技能详情弹窗底图", "desc": "434×678 技能说明卡底板"},
            {"item": "newpetbagMainPanel_di2", "label": "背包信息卡片底板", "desc": "482×319 背包右侧信息卡片"},
        ],
    },
    "petbag_modules": {
        "pkg": DEF_PKG,
        "bundle": "art_ui_modules_petbag",
        "title": "精灵背包 · 通用模块图集（art_ui_modules_petbag）",
        "quick_items": [
            {"item": "pet_bag_dream_stone_compose_zuocebg", "label": "梦境石左侧背景", "desc": "443×443 模块底图"},
            {"item": "pet_bag_empty_sign", "label": "空位占位图标", "desc": "454×270 背包无精灵/空位底图"},
            {"item": "pet_bag_resisetting1", "label": "抗性设置栏底板", "desc": "460×98 抗性配置卡片"},
            {"item": "pet_bag_detail_pop_imgleftbg", "label": "精灵详情弹窗左底", "desc": "182×399 详情弹窗侧栏"},
        ],
    },
    "fitment": {
        "pkg": DEF_PKG,
        "bundle": "art_ui_fitment_item",
        "title": "基地小屋 · 全部家具贴图（art_ui_fitment_item）",
        "quick_items": [],
    },
    "scene_fx": {
        "pkg": DEF_PKG,
        "bundle": "game_prefabs_sceneobjects",
        "title": "地图行走脚印 / 拖尾特效（game_prefabs_sceneobjects）",
        "quick_items": [
            {"item": "trail_006_wq", "label": "赛尔行走脚印 / 移动拖尾贴图", "desc": "1024×1024 玩家在星际地图移动时的炫彩拖尾粒子贴图"},
            {"item": "line_002_wq", "label": "场景光带 / 瞄准引导线贴图", "desc": "256×256 玩家移动与瞄准引导光带贴图"},
        ],
    },
    "chat_bubble": {
        "pkg": DEF_PKG,
        "bundle": "art_ui_common",
        "title": "地图聊天气泡与消息框（art_ui_common）",
        "allowed_items": ["common_bubble_bg", "common_bubble_bg 1", "msg_bubble_bg"],
        "quick_items": [
            {"item": "common_bubble_bg", "label": "通用聊天气泡底框（宽）", "desc": "642×48 地图头顶与界面提示气泡底图"},
            {"item": "common_bubble_bg 1", "label": "通用聊天气泡底框（标准）", "desc": "551×42 聊天气泡变体底图"},
            {"item": "msg_bubble_bg", "label": "消息角标气泡底图", "desc": "33×28 聊天与红点消息小气泡"},
        ],
    },
}


def classify_tier2_ui_sprite(pack_id: str, name: str) -> str:
    low = name.lower()
    if pack_id in ("peak_first", "peak_bp"):
        if any(k in low for k in ("bg", "di", "ufx", "red", "blue")):
            return "背景与阵营光效"
        if any(k in low for k in ("btn", "icon", "jingji", "rank", "reward")):
            return "按钮与图标"
        return "巅峰界面部件"
    if pack_id in ("petbag_main", "petbag_modules"):
        if any(k in low for k in ("bg", "di", "ditu", "panel", "frame")):
            return "面板与底板"
        if any(k in low for k in ("skill", "mark", "resi", "dream", "seffect")):
            return "技能 / 刻印 / 抗性"
        if any(k in low for k in ("btn", "icon", "star", "tab")):
            return "按钮与图标"
        return "背包部件"
    if pack_id == "fitment":
        return "基地家具"
    if pack_id == "scene_fx":
        return "脚印拖尾特效"
    if pack_id == "chat_bubble":
        return "聊天气泡"
    return "界面部件"
