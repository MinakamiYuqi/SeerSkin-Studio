"""Core clean-room skin swapping, custom mod workshop, backup & restore engine."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import copy
from datetime import datetime
import io
import json
import math
import os
import re
import struct
import threading
import time
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image
import UnityPy
from UnityPy.enums import TextureFormat
from UnityPy.streams import EndianBinaryReader

from . import config_tables as ct
from . import game_env as ge
from . import head_service as hs
from . import skill_fx_studio as sfx
from . import yoo_manifest as ym

PET_PKG = "PetAnimPackage"
HEAD_PKG = "DefaultPackage"
CONFIG_PKG = "ConfigPackage"
CONFIG_MONSTERS_ASSET = "Assets/Game/Configs/bytes/monsters.bytes"
PET_PREFAB_FMT = "Assets/Pets/%s.prefab"
SKILLTIMELINE_SPINE_PREFIX = "pskilltimeline_spines_"
SKILLTIMELINE_VIDEO_PREFIX = "pskilltimeline_videos_"
GAME_VIDEO_PREFIX = "pgame_videos_"

# PetAnimPackage ppets_<id> bundles at/below this manifest size are empty shells (no texture / no clip sequences)
EMPTY_SHELL_MAX_BYTES = 16384

SPECIAL_MODEL_NOTES: Dict[str, str] = {
    "2900500": "疑似混元天尊废案（未实装变形皮肤建模）",
    "15823": "疑似奥菲利娅剧情立绘（独立活动包）",
    "5357": "旧圣雷（圣霆雷伊 / 雷伊废案）",
    "5525": "疑似卡修斯废案",
    "5528": "疑似布莱克废案",
    "15003": "疑似机械塔克林剧情废案（独立旧建模）",
    "9999": "初代经典雷伊 / 2009 原版纪念建模",
    "13311": "圣光灵神 SP（特殊形态）",
    "5818": "绝版剧情对决建模（怒雷神裁·雷伊）",
    "5819": "绝版剧情对决建模（灭战神决·盖亚）",
    "5826": "绝版剧情建模（至高真神）",
    "5830": "绝版剧情对决建模（宿命的对决·雷伊）",
    "5831": "绝版剧情对决建模（宿命的对决·盖亚）",
    "15767": "官服号段错位旧包（实为 #1400573 黑猫惊魂·佩特菲德皮肤动画，非帕斯裟帝）",
    "15794": "官服号段错位旧包（仅129帧待机展示建模；真正卡布达巨人在 #5794 / #11400768）",
    "15795": "官服号段错位旧包（实为 #1400390 墨影星魂皮肤动画，非神裁·雷伊）",
    "15796": "官服号段错位旧包（早年测试皮肤建模，非神决·盖亚）",
    "15818": "官服号段错位旧包（实为 #1400612 布蕾里克皮肤动画；真正怒雷神裁·雷伊在 #5818）",
    "15819": "官服号段错位旧包（早年测试皮肤建模；真正灭战神决·盖亚在 #5819）",
    "15820": "官服号段错位旧包（带专属技能序列的红袍BOSS建模，非星光·纳多雷）",
    "15821": "官服号段错位旧包（同批81帧蓝底座建模，疑似王之查尔顿，非巡航赛尔）",
    "15822": "81帧蓝底座迷你建模（超算鲁比克同批活动底座）",
    "15824": "81帧蓝底座迷你建模（对神兵器肯扎特同批活动底座）",
    "15825": "81帧蓝底座迷你建模（镇魂约凡撒同批活动底座；原版剧情建模在 #5825）",
    "15827": "81帧蓝底座迷你建模（命运玛酷索同批活动底座）",
}

_THUMB_RENDER_SEM = threading.Semaphore(2)
_THUMB_LOCKS_GUARD = threading.Lock()
_THUMB_PID_LOCKS: Dict[str, threading.Lock] = {}


def _get_thumb_pid_lock(pid_s: str) -> threading.Lock:
    with _THUMB_LOCKS_GUARD:
        lk = _THUMB_PID_LOCKS.get(pid_s)
        if lk is None:
            lk = threading.Lock()
            _THUMB_PID_LOCKS[pid_s] = lk
        return lk


def find_pet_model_bundle(
    pet_m: ym.ParsedManifest, pid_s: str
) -> Optional[Tuple[str, ym.BundleRecord, str]]:
    """Locate a pet's model bundle: traditional ppets_<id> first, then pskilltimeline_spines_<id>."""
    hit = pet_m.find_asset(PET_PREFAB_FMT % pid_s)
    if hit:
        apath, bundle = hit
        return apath, bundle, "ppets"
    sb = pet_m.bundle_by_name.get(f"{SKILLTIMELINE_SPINE_PREFIX}{pid_s}")
    if sb:
        return f"Assets/SkillTimeline/Spines/{pid_s}/{pid_s}.prefab", sb, "skilltimeline"
    return None


def find_pet_video_bundle(pet_m: ym.ParsedManifest, pid_s: str) -> Optional[Tuple[ym.BundleRecord, str]]:
    """Locate a pet's skill/entrance video bundle (pskilltimeline_videos_* or pgame_videos_*)."""
    b = pet_m.bundle_by_name.get(f"{SKILLTIMELINE_VIDEO_PREFIX}{pid_s}")
    if b:
        return b, "skilltimeline"
    b = pet_m.bundle_by_name.get(f"{GAME_VIDEO_PREFIX}{pid_s}")
    if b:
        return b, "game_video"
    return None


# ------------------------------------------------------------------
# Pure-Python Lossless In-Place MP4 Speed Patcher & SkillTimeline Speed Patcher
# ------------------------------------------------------------------
def _iter_mp4_boxes(buf: bytearray, start: int, end: int) -> List[Tuple[str, int, int, int]]:
    """Yield (box_type, box_offset, box_size, header_size) within [start, end)."""
    out: List[Tuple[str, int, int, int]] = []
    p = start
    while p + 8 <= end:
        sz, typ = struct.unpack_from(">I4s", buf, p)
        hdr = 8
        if sz == 1:
            if p + 16 > end:
                break
            sz = struct.unpack_from(">Q", buf, p + 8)[0]
            hdr = 16
        elif sz == 0:
            sz = end - p
        if sz < hdr or p + sz > end:
            break
        out.append((typ.decode("latin1"), p, sz, hdr))
        p += sz
    return out


def patch_mp4_playback_speed(mp4_bytes: bytes, speed: float) -> Tuple[bytes, bool]:
    """Losslessly patch MP4 container timing in-place (0 re-encode, constant file size).

    - Scales mvhd.duration / speed
    - For video track: scales tkhd.duration / speed, elst.segment_duration / speed,
      and mdhd.timescale * speed (keeps mdhd.duration & sample tables intact!)
    - For audio track (when speed != 1.0): renames box type 'trak' -> 'free' in-place
      to avoid mismatched audio sample rates or trailing wait.
    """
    spd = float(speed)
    if spd <= 0:
        raise SkinEngineError(f"非法的视频倍速: {speed}")
    buf = bytearray(mp4_bytes)
    top_boxes = _iter_mp4_boxes(buf, 0, len(buf))
    moov = next((b for b in top_boxes if b[0] == "moov"), None)
    if not moov:
        raise SkinEngineError("MP4 文件缺少 moov 元数据盒，无法无损变速")
    _, m_off, m_sz, m_hdr = moov
    audio_muted = False

    def _scale_dur(val: int) -> int:
        if val <= 0:
            return val
        return max(1, int(round(val / spd)))

    def _scale_ts(val: int) -> int:
        if val <= 0:
            return val
        return max(1, int(round(val * spd)))

    for typ, off, sz, hdr in _iter_mp4_boxes(buf, m_off + m_hdr, m_off + m_sz):
        body = off + hdr
        if typ == "mvhd":
            ver = buf[body]
            if ver == 0 and body + 20 <= off + sz:
                ts, dur = struct.unpack_from(">II", buf, body + 12)
                struct.pack_into(">I", buf, body + 16, min(0xFFFFFFFF, _scale_dur(dur)))
            elif ver == 1 and body + 32 <= off + sz:
                ts = struct.unpack_from(">I", buf, body + 20)[0]
                dur = struct.unpack_from(">Q", buf, body + 24)[0]
                struct.pack_into(">Q", buf, body + 24, _scale_dur(dur))
        elif typ == "trak":
            t_children = _iter_mp4_boxes(buf, body, off + sz)
            mdia = next((b for b in t_children if b[0] == "mdia"), None)
            if not mdia:
                continue
            m_children = _iter_mp4_boxes(buf, mdia[1] + mdia[3], mdia[1] + mdia[2])
            hdlr = next((b for b in m_children if b[0] == "hdlr"), None)
            htype = b""
            if hdlr and hdlr[1] + hdlr[3] + 12 <= hdlr[1] + hdlr[2]:
                htype = bytes(buf[hdlr[1] + hdlr[3] + 8 : hdlr[1] + hdlr[3] + 12])
            if htype == b"vide":
                for c_typ, c_off, c_sz, c_hdr in t_children:
                    c_body = c_off + c_hdr
                    if c_typ == "tkhd":
                        ver = buf[c_body]
                        if ver == 0 and c_body + 24 <= c_off + c_sz:
                            dur = struct.unpack_from(">I", buf, c_body + 20)[0]
                            struct.pack_into(">I", buf, c_body + 20, min(0xFFFFFFFF, _scale_dur(dur)))
                        elif ver == 1 and c_body + 36 <= c_off + c_sz:
                            dur = struct.unpack_from(">Q", buf, c_body + 28)[0]
                            struct.pack_into(">Q", buf, c_body + 28, _scale_dur(dur))
                    elif c_typ == "edts":
                        for e_typ, e_off, e_sz, e_hdr in _iter_mp4_boxes(buf, c_body, c_off + c_sz):
                            if e_typ == "elst":
                                eb = e_off + e_hdr
                                ver = buf[eb]
                                cnt = struct.unpack_from(">I", buf, eb + 4)[0]
                                cur = eb + 8
                                for _ in range(cnt):
                                    if ver == 0 and cur + 12 <= e_off + e_sz:
                                        seg_dur = struct.unpack_from(">I", buf, cur)[0]
                                        if seg_dur > 0:
                                            struct.pack_into(">I", buf, cur, min(0xFFFFFFFF, _scale_dur(seg_dur)))
                                        cur += 12
                                    elif ver == 1 and cur + 20 <= e_off + e_sz:
                                        seg_dur = struct.unpack_from(">Q", buf, cur)[0]
                                        if seg_dur > 0:
                                            struct.pack_into(">Q", buf, cur, _scale_dur(seg_dur))
                                        cur += 20
                mdhd = next((b for b in m_children if b[0] == "mdhd"), None)
                if mdhd:
                    mb = mdhd[1] + mdhd[3]
                    ver = buf[mb]
                    if ver == 0 and mb + 20 <= mdhd[1] + mdhd[2]:
                        ts = struct.unpack_from(">I", buf, mb + 12)[0]
                        struct.pack_into(">I", buf, mb + 12, min(0xFFFFFFFF, _scale_ts(ts)))
                    elif ver == 1 and mb + 32 <= mdhd[1] + mdhd[2]:
                        ts = struct.unpack_from(">I", buf, mb + 20)[0]
                        struct.pack_into(">I", buf, mb + 20, _scale_ts(ts))
            elif htype == b"soun" and abs(spd - 1.0) > 1e-3:
                # Replace 'trak' box type with 'free' (same exact byte length!)
                buf[off + 4 : off + 8] = b"free"
                audio_muted = True

    return bytes(buf), audio_muted


def _scale_animation_clip_speed(clip_tt: Dict[str, Any], spd: float) -> float:
    """Scale an AnimationClip's duration, streamed/dense/legacy curves and events by 1/spd."""
    inv = 1.0 / spd
    spd2 = spd * spd
    spd3 = spd2 * spd

    def _u32_to_f32(u: int) -> float:
        return struct.unpack("<f", struct.pack("<I", u & 0xFFFFFFFF))[0]

    def _f32_to_u32(val: float) -> int:
        return struct.unpack("<I", struct.pack("<f", float(val)))[0]

    if "m_SampleRate" in clip_tt:
        sr = float(clip_tt.get("m_SampleRate") or 0.0)
        if sr > 0.0:
            clip_tt["m_SampleRate"] = sr * spd

    mc = clip_tt.get("m_MuscleClip") or {}
    if isinstance(mc, dict):
        if "m_StartTime" in mc:
            mc["m_StartTime"] = float(mc.get("m_StartTime") or 0.0) * inv
        if "m_StopTime" in mc:
            mc["m_StopTime"] = float(mc.get("m_StopTime") or 0.0) * inv
        clip_data = ((mc.get("m_Clip") or {}).get("data")) or {}
        if isinstance(clip_data, dict):
            dc = clip_data.get("m_DenseClip") or {}
            if isinstance(dc, dict):
                if "m_BeginTime" in dc:
                    dc["m_BeginTime"] = float(dc.get("m_BeginTime") or 0.0) * inv
                d_sr = float(dc.get("m_SampleRate") or 0.0)
                if d_sr > 0.0:
                    dc["m_SampleRate"] = d_sr * spd
            sc = clip_data.get("m_StreamedClip") or {}
            raw_data = sc.get("data") if isinstance(sc, dict) else None
            if isinstance(raw_data, list) and raw_data:
                new_data = list(raw_data)
                i = 0
                n = len(new_data)
                while i + 2 <= n:
                    t_val = _u32_to_f32(int(new_data[i]))
                    cnt = int(new_data[i + 1])
                    if cnt < 0 or i + 2 + cnt * 5 > n:
                        break
                    if math.isfinite(t_val) and abs(t_val) < 1e30:
                        nt = t_val * inv
                        if math.isfinite(nt):
                            new_data[i] = _f32_to_u32(nt)
                    base = i + 2
                    for k in range(cnt):
                        p = base + k * 5
                        c0 = _u32_to_f32(int(new_data[p + 1]))
                        c1 = _u32_to_f32(int(new_data[p + 2]))
                        c2 = _u32_to_f32(int(new_data[p + 3]))
                        nc0 = c0 * spd3
                        nc1 = c1 * spd2
                        nc2 = c2 * spd
                        if math.isfinite(nc0) and math.isfinite(nc1) and math.isfinite(nc2):
                            new_data[p + 1] = _f32_to_u32(nc0)
                            new_data[p + 2] = _f32_to_u32(nc1)
                            new_data[p + 3] = _f32_to_u32(nc2)
                    i += 2 + cnt * 5
                sc["data"] = new_data

    # Legacy keyframe curves (if present)
    for ckey in (
        "m_RotationCurves",
        "m_EulerCurves",
        "m_PositionCurves",
        "m_ScaleCurves",
        "m_FloatCurves",
        "m_PPtrCurves",
    ):
        for curve_entry in clip_tt.get(ckey) or []:
            curve_obj = curve_entry.get("curve") if isinstance(curve_entry, dict) else None
            if not isinstance(curve_obj, dict):
                continue
            for kf in curve_obj.get("m_Curve") or []:
                if not isinstance(kf, dict):
                    continue
                if "time" in kf:
                    kf["time"] = float(kf.get("time") or 0.0) * inv
                for sk in ("inSlope", "outSlope"):
                    if sk in kf:
                        sv = float(kf.get(sk) or 0.0)
                        if math.isfinite(sv) and abs(sv) < 1e20:
                            kf[sk] = sv * spd

    for ev in clip_tt.get("m_Events") or []:
        if isinstance(ev, dict) and "time" in ev:
            ev["time"] = float(ev.get("time") or 0.0) * inv

    return float(mc.get("m_StopTime") or 0.0) if isinstance(mc, dict) else 0.0


def patch_skilltimeline_speed_bytes(orig_bundle_bytes: bytes, speed: float) -> Tuple[bytes, int]:
    """Scale all clips, infinite AnimationClips, blends, markers & fixed duration inside video TimelineAsset(s)."""
    spd = float(speed)
    if spd <= 0:
        raise SkinEngineError(f"非法的倍速: {speed}")
    env = UnityPy.load(orig_bundle_bytes)
    objs_by_pid = {o.path_id: o for o in env.objects}
    patched_assets = 0

    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        try:
            tt = o.read_typetree()
        except Exception:
            continue
        if "m_Tracks" not in tt:
            continue

        # Gather all track PathIDs belonging to this TimelineAsset
        flat_tracks: List[Tuple[int, str, str]] = []
        visited_t: set[int] = set()

        def _walk(pid_val: int, parent_name: str) -> None:
            if not pid_val or pid_val in visited_t:
                return
            tr_o = objs_by_pid.get(pid_val)
            if not tr_o or tr_o.type.name != "MonoBehaviour":
                return
            visited_t.add(pid_val)
            try:
                tr_tt = tr_o.read_typetree()
            except Exception:
                return
            nm = str(tr_tt.get("m_Name") or "")
            flat_tracks.append((pid_val, nm, parent_name))
            for ch_ref in tr_tt.get("m_Children") or []:
                _walk(int((ch_ref or {}).get("m_PathID") or 0), nm)

        for tr_ref in tt.get("m_Tracks") or []:
            _walk(int((tr_ref or {}).get("m_PathID") or 0), "")
        mt_ref = (tt.get("m_MarkerTrack") or {}).get("m_PathID")
        if mt_ref:
            _walk(int(mt_ref), "")

        # Detect whether this TimelineAsset drives a Video Track
        has_video = False
        for pid_val, nm, pnm in flat_tracks:
            if nm.lower() == "video track" or (pnm.lower() == "videos" and nm.lower() != "signals"):
                tr_tt = objs_by_pid[pid_val].read_typetree()
                if tr_tt.get("m_Clips"):
                    has_video = True
                    break
        if not has_video:
            continue

        patched_assets += 1
        seen_anim_clips: set[int] = set()
        anim_clip_stops: Dict[int, float] = {}
        max_end = 0.0

        for pid_val, nm, pnm in flat_tracks:
            tr_o = objs_by_pid[pid_val]
            tr_tt = tr_o.read_typetree()
            is_vid_track = nm.lower() == "video track" or (
                pnm.lower() == "videos" and nm.lower() != "signals"
            )
            changed = False
            for c in tr_tt.get("m_Clips") or []:
                c_start = float(c.get("m_Start") or 0.0)
                c_dur = float(c.get("m_Duration") or 0.0)
                if "m_Start" in c:
                    c_start = c_start / spd
                    c["m_Start"] = c_start
                    changed = True
                if "m_Duration" in c:
                    c_dur = c_dur / spd
                    c["m_Duration"] = c_dur
                    changed = True
                for dkey in (
                    "m_BlendInDuration",
                    "m_BlendOutDuration",
                    "m_EaseInDuration",
                    "m_EaseOutDuration",
                ):
                    if dkey in c:
                        dv = float(c.get(dkey) or 0.0)
                        if 0.0 < dv < 1e20:
                            c[dkey] = dv / spd
                            changed = True
                if c_start + c_dur > max_end:
                    max_end = c_start + c_dur

                if is_vid_track:
                    c["m_TimeScale"] = 1.0
                    ap_pid = int(((c.get("m_Asset") or {}).get("m_PathID")) or 0)
                    ao = objs_by_pid.get(ap_pid)
                    if ao and ao.type.name == "MonoBehaviour":
                        try:
                            att = ao.read_typetree()
                            if "loop" in att and att["loop"] != 0:
                                att["loop"] = 0
                                ao.save_typetree(att)
                        except Exception:
                            pass
                elif "m_TimeScale" in c:
                    c["m_TimeScale"] = float(c.get("m_TimeScale") or 1.0) * spd
                    changed = True

            # Scale infinite / recorded AnimationClips on AnimationTrack
            ic_offset = float(tr_tt.get("m_InfiniteClipTimeOffset") or 0.0)
            if ic_offset != 0.0:
                ic_offset = ic_offset / spd
                tr_tt["m_InfiniteClipTimeOffset"] = ic_offset
                changed = True
            for ref_key in ("m_InfiniteClip", "m_AnimClip"):
                ref_obj = tr_tt.get(ref_key)
                if not isinstance(ref_obj, dict):
                    continue
                ac_pid = int(ref_obj.get("m_PathID") or 0)
                if not ac_pid:
                    continue
                aco = objs_by_pid.get(ac_pid)
                if not aco or aco.type.name != "AnimationClip":
                    continue
                if ac_pid not in seen_anim_clips:
                    seen_anim_clips.add(ac_pid)
                    try:
                        ac_tt = aco.read_typetree()
                        new_stop = _scale_animation_clip_speed(ac_tt, spd)
                        aco.save_typetree(ac_tt)
                        anim_clip_stops[ac_pid] = new_stop
                    except Exception:
                        pass
                stop_t = anim_clip_stops.get(ac_pid, 0.0)
                if stop_t + max(0.0, ic_offset) > max_end:
                    max_end = stop_t + max(0.0, ic_offset)

            # Shift markers (signals / damage emitters)
            markers = (tr_tt.get("m_Markers") or {}).get("m_Objects") or []
            for mr in markers:
                mpid = int((mr or {}).get("m_PathID") or 0)
                mo = objs_by_pid.get(mpid)
                if mo and mo.type.name == "MonoBehaviour":
                    try:
                        mtt = mo.read_typetree()
                        if "m_Time" in mtt:
                            mt = float(mtt["m_Time"]) / spd
                            mtt["m_Time"] = mt
                            mo.save_typetree(mtt)
                            if mt > max_end:
                                max_end = mt
                    except Exception:
                        pass
            if changed:
                tr_o.save_typetree(tr_tt)

        # Force FixedLength so PlayableDirector stops cleanly at the scaled end time
        if max_end > 0.0:
            tt["m_DurationMode"] = 1
            tt["m_FixedDuration"] = round(max_end, 6)
            o.save_typetree(tt)

    return bytes(env.file.save(packer="lz4")), patched_assets


def add_skilltimeline_effect_aliases_in_bundle(
    src_bytes: bytes, src_pid: str, target_pid: str
) -> Tuple[bytes, int]:
    """Add AssetBundle.m_Container aliases from effects/<src_pid>/* to effects/<target_pid>/*."""
    src_prefix = f"assets/skilltimeline/effects/{src_pid}/"
    dst_prefix = f"assets/skilltimeline/effects/{target_pid}/"
    env = UnityPy.load(src_bytes)
    added = 0
    for obj in env.objects:
        if obj.type.name != "AssetBundle":
            continue
        tt = obj.read_typetree()
        container = tt.get("m_Container")
        if not isinstance(container, list):
            continue
        existing = {str(k).lower() for k, _ in container}
        new_items: List[Tuple[str, Any]] = []
        for k, v in container:
            kl = str(k).lower()
            if kl.startswith(src_prefix):
                rest = kl[len(src_prefix) :]
                alias_k = dst_prefix + rest
                if alias_k not in existing:
                    new_items.append((alias_k, copy.deepcopy(v)))
                    existing.add(alias_k)
        if new_items:
            container.extend(new_items)
            tt["m_Container"] = container
            obj.save_typetree(tt)
            added += len(new_items)
        break
    if added == 0:
        return src_bytes, 0
    return bytes(env.file.save(packer="lz4")), added

LogFn = Callable[[str], None]


class SkinEngineError(RuntimeError):
    """Domain error raised for invalid input, missing cache, or safety blocks."""


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _clean_pid(pid: Any, label: str = "精灵序号") -> str:
    s = str(pid or "").strip()
    if not s.isdigit() or int(s) <= 0:
        raise SkinEngineError(f"{label}必须是正整数，收到: {pid!r}")
    return str(int(s))


class SkinEngine:
    """Clean-room, unrestricted YooAsset skin & modding engine."""

    def __init__(self, data_root: Optional[str] = None):
        self.data_root = os.path.abspath(data_root or ge.app_data_root())
        os.makedirs(self.data_root, exist_ok=True)
        self._lock = threading.RLock()
        self._catalog_cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
        self._catalog_index_cache: Dict[str, Tuple[int, Dict[str, Dict[str, Any]]]] = {}

    # ------------------------------------------------------------------
    # State, presets, swap plan paths
    # ------------------------------------------------------------------
    @property
    def state_file(self) -> str:
        return os.path.join(self.data_root, "backup", "active_swaps.json")

    @property
    def presets_file(self) -> str:
        return os.path.join(self.data_root, "presets.json")

    @property
    def plan_file(self) -> str:
        return os.path.join(self.data_root, "swap_plan.json")

    @property
    def head_cache_dir(self) -> str:
        return os.path.join(self.data_root, "head_cache")

    def load_active_swaps(self) -> List[Dict[str, Any]]:
        return list(ge.read_json(self.state_file, []))

    def save_active_swaps(self, records: List[Dict[str, Any]]) -> None:
        ge.atomic_write_json(self.state_file, records)

    def load_presets(self) -> List[Dict[str, Any]]:
        return list(ge.read_json(self.presets_file, []))

    def save_presets(self, presets: List[Dict[str, Any]]) -> None:
        ge.atomic_write_json(self.presets_file, presets)

    def load_swap_plan(self) -> List[Dict[str, Any]]:
        return list(ge.read_json(self.plan_file, []))

    def save_swap_plan(self, items: List[Dict[str, Any]]) -> None:
        ge.atomic_write_json(self.plan_file, items)

    def add_preset(self, name: str, target_pid: str, skin_pid: str, note: str = "") -> List[Dict[str, Any]]:
        name = name.strip()
        if not name:
            raise SkinEngineError("预设名称不能为空")
        t = _clean_pid(target_pid, "目标精灵序号")
        s = _clean_pid(skin_pid, "皮肤精灵序号")
        presets = self.load_presets()
        presets = [p for p in presets if p.get("name") != name]
        presets.append(
            {
                "name": name,
                "target": t,
                "skin": s,
                "note": note.strip(),
                "created_at": _now_str(),
            }
        )
        self.save_presets(presets)
        return presets

    def delete_preset(self, name: str) -> List[Dict[str, Any]]:
        presets = [p for p in self.load_presets() if p.get("name") != name]
        self.save_presets(presets)
        return presets

    def record_plan_entry(self, entry: Dict[str, Any]) -> None:
        plan = self.load_swap_plan()
        key = (entry.get("kind"), entry.get("target_pid"))
        plan = [x for x in plan if (x.get("kind"), x.get("target_pid")) != key]
        entry = dict(entry)
        entry["time"] = _now_str()
        plan.append(entry)
        self.save_swap_plan(plan)

    def remove_plan_index(self, index: int) -> List[Dict[str, Any]]:
        plan = self.load_swap_plan()
        if 0 <= index < len(plan):
            plan.pop(index)
            self.save_swap_plan(plan)
        return plan

    def clear_swap_plan(self) -> None:
        self.save_swap_plan([])

    # ------------------------------------------------------------------
    # Guardrails & backup helpers
    # ------------------------------------------------------------------
    def _ensure_game_writable(self, game_root: str) -> str:
        norm = ge.normalize_game_root(game_root)
        if not norm:
            raise SkinEngineError(f"无效的游戏目录（未找到 Seer_Data/yoo）: {game_root}")
        running = ge.detect_running_game_process()
        if running:
            raise SkinEngineError(f"检测到游戏进程 {running} 正在运行，请先关闭游戏再执行修改或还原！")
        return norm

    def _write_cache_bundle(self, cache_dir: str, data: bytes) -> Tuple[str, str, int, str]:
        fhash = ym.compute_md5(data)
        fcrc = ym.compute_crc32_hex(data)
        fsize = len(data)
        bdir, dpath, ipath = ym.bundle_cache_paths(cache_dir, fhash)
        os.makedirs(bdir, exist_ok=True)
        ge.atomic_write_bytes(dpath, data)
        ge.atomic_write_bytes(ipath, ym.build_cache_info_bytes(fcrc, fsize))
        return fhash, fcrc, fsize, bdir

    def _upsert_swap_record(
        self,
        records: List[Dict[str, Any]],
        *,
        version: str,
        package: str,
        target_pid: str,
        skin_pid: str,
        bundle: ym.BundleRecord,
        orig_backup_path: str,
        kind: str = "swap",
        new_fhash: str = "",
        extra: Optional[Dict[str, Any]] = None,
    ) -> None:
        # If this bundle was already modified earlier (shared bundle like head_20 or ConfigPackage),
        # inherit the earliest official original hash/crc/size/backup!
        orig_fhash = bundle.fhash
        orig_fcrc = bundle.fcrc
        orig_fsize = bundle.fsize
        orig_rel = os.path.relpath(orig_backup_path, os.path.join(self.data_root, "backup"))

        for r in records:
            if (
                r.get("version") == version
                and r.get("package") == package
                and r.get("bundle_name") == bundle.name
                and r.get("orig_fhash")
                and r.get("orig_fhash") != r.get("new_fhash")
            ):
                orig_fhash = r["orig_fhash"]
                orig_fcrc = r["orig_fcrc"]
                orig_fsize = r["orig_fsize"]
                orig_rel = r["orig_bundle"]
                break
        else:
            # Guard against idempotent re-patch onto an already-patched bundle (e.g. after a partial reload error):
            # never overwrite true official orig_fhash with our own patched new_fhash!
            if new_fhash and bundle.fhash == new_fhash:
                for r in records:
                    if (
                        r.get("package") == package
                        and r.get("bundle_name") == bundle.name
                        and r.get("orig_fhash")
                        and r.get("orig_fhash") != new_fhash
                    ):
                        orig_fhash = r["orig_fhash"]
                        orig_fcrc = r["orig_fcrc"]
                        orig_fsize = r["orig_fsize"]
                        orig_rel = r["orig_bundle"]
                        break

        now = _now_str()
        new_rec: Dict[str, Any] = {
            "version": version,
            "package": package,
            "target_pid": str(target_pid),
            "skin_pid": str(skin_pid),
            "bundle_name": bundle.name,
            "orig_fhash": orig_fhash,
            "orig_fcrc": orig_fcrc,
            "orig_fsize": int(orig_fsize),
            "orig_bundle": orig_rel,
            "new_fhash": str(new_fhash or ""),
            "kind": kind,
            "time": now,
        }
        if extra:
            new_rec["extra"] = extra

        # Remove stale older-version records for same (package, bundle_name, target_pid)
        records[:] = [
            r
            for r in records
            if not (
                r.get("package") == package
                and r.get("bundle_name") == bundle.name
                and r.get("target_pid") == str(target_pid)
                and r.get("version") != version
            )
        ]

        for idx, r in enumerate(records):
            if (
                r.get("version") == version
                and r.get("package") == package
                and r.get("bundle_name") == bundle.name
                and r.get("target_pid") == str(target_pid)
            ):
                records[idx] = new_rec
                return
        records.append(new_rec)

    def _snapshot_manifest(self, tag: str, mp: str, hp: str) -> None:
        ts = datetime.now().strftime("%Y%m%d%H%M%S_%f")
        snap_dir = os.path.join(self.data_root, "backup", "manifest_snapshots", f"{ts}_{tag}")
        os.makedirs(snap_dir, exist_ok=True)
        if os.path.isfile(mp):
            ge.atomic_copy_file(mp, os.path.join(snap_dir, os.path.basename(mp)))
        if os.path.isfile(hp):
            ge.atomic_copy_file(hp, os.path.join(snap_dir, os.path.basename(hp)))

    # ------------------------------------------------------------------
    # Live local catalog & head preview (zero third-party static zips!)
    # ------------------------------------------------------------------
    def get_monster_catalog(self, game_root: str, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """Build live pet catalog directly from local ConfigPackage/monsters.bytes."""
        norm = ge.normalize_game_root(game_root)
        if not norm:
            return []
        _, cfg_mp, _, _, cfg_m = ym.load_package_manifest(norm, CONFIG_PKG)
        mtime = os.path.getmtime(cfg_mp)
        cached = self._catalog_cache.get(norm)
        if not force_refresh and cached and cached[0] == mtime:
            return cached[1]

        _, cfg_cdir = ym.package_dirs(norm, CONFIG_PKG)
        cfg_hit = cfg_m.find_asset(CONFIG_MONSTERS_ASSET)
        if not cfg_hit:
            return []
        _, cfg_bundle = cfg_hit
        _, cfg_dpath, _ = ym.bundle_cache_paths(cfg_cdir, cfg_bundle.fhash)
        if not os.path.isfile(cfg_dpath):
            return []

        with open(cfg_dpath, "rb") as f:
            env = UnityPy.load(f.read())

        monsters: Dict[int, ct.MonsterEntry] = {}
        for obj in env.objects:
            if obj.type.name == "TextAsset":
                d = obj.read()
                if d.m_Name == "monsters":
                    monsters, _, _ = ct.parse_monsters_textasset_raw(obj.get_raw_data())
                    break

        # Cross-check PetAnimPackage & DefaultPackage for availability
        _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
        _, pet_cdir = ym.package_dirs(norm, PET_PKG)
        _, _, _, _, head_m = ym.load_package_manifest(norm, HEAD_PKG)
        _, head_cdir = ym.package_dirs(norm, HEAD_PKG)

        # Build reverse transform lookup so transformed models (e.g. 290003788 / 2900512) get clear Chinese names!
        transform_parent: Dict[int, ct.MonsterEntry] = {}
        for ent in monsters.values():
            if ent.transform:
                transform_parent[ent.transform] = ent

        # Also collect pet IDs present in PetAnimPackage that might not be in monsters.bytes (e.g. 29000xxxx / 15xxx / 2900871)
        pet_ids_in_anim: set[int] = set()
        for apath, _ in pet_m.assets:
            m_re = re.match(r"^Assets/Pets/(\d+)\.prefab$", apath, re.IGNORECASE)
            if m_re:
                pet_ids_in_anim.add(int(m_re.group(1)))

        cached_ppets_ids: set[str] = set()
        cached_tl_spine_ids: set[str] = set()
        tl_spine_bundles: Dict[str, ym.BundleRecord] = {}
        for b in pet_m.bundles:
            if b.name.startswith("ppets_"):
                _, bdp, _ = ym.bundle_cache_paths(pet_cdir, b.fhash)
                if os.path.isfile(bdp):
                    cached_ppets_ids.add(b.name[6:])
            elif b.name.startswith(SKILLTIMELINE_SPINE_PREFIX):
                sid = b.name[len(SKILLTIMELINE_SPINE_PREFIX) :]
                if sid.isdigit() and int(sid) > 0:
                    pet_ids_in_anim.add(int(sid))
                    tl_spine_bundles[sid] = b
                    _, bdp, _ = ym.bundle_cache_paths(pet_cdir, b.fhash)
                    if os.path.isfile(bdp):
                        cached_tl_spine_ids.add(sid)

        head_exists_cache: Dict[int, bool] = {}

        def _has_cached_head(target_pid: int) -> bool:
            if target_pid <= 0:
                return False
            hit_c = head_exists_cache.get(target_pid)
            if hit_c is not None:
                return hit_c
            hh = head_m.find_asset(hs.HEAD_ASSET_FMT % str(target_pid))
            ok = False
            if hh:
                _, hb = hh
                _, hdp, _ = ym.bundle_cache_paths(head_cdir, hb.fhash)
                ok = os.path.isfile(hdp)
            head_exists_cache[target_pid] = ok
            return ok

        all_ids = sorted(set(monsters.keys()) | pet_ids_in_anim)
        items: List[Dict[str, Any]] = []
        for pid in all_ids:
            pid_s = str(pid)
            ent = monsters.get(pid)
            parent_ent = transform_parent.get(pid)
            if parent_ent is None and 290_000_000 <= pid < 300_000_000:
                parent_ent = monsters.get(pid - 290_000_000)
            if ent:
                display_name = ent.name
            elif parent_ent:
                display_name = f"{parent_ent.name}（变形后）"
            else:
                # Reverse-lookup special/unlisted model names from monsters.bytes
                base_plus = monsters.get(pid + 10000)
                base_minus = monsters.get(pid - 10000) if pid > 10000 else None
                base_alt = None
                if 11_400_000 <= pid < 11_500_000:
                    base_alt = monsters.get(pid - 10_000_000)
                elif 1_900_000 <= pid < 2_000_000:
                    base_alt = monsters.get(pid - 500_000)
                elif 2_900_000 <= pid < 3_000_000:
                    _cand = monsters.get(pid - 1_500_000)
                    if _cand is not None and _cand.transform > 0:
                        base_alt = _cand
                elif 190_000_000 <= pid < 200_000_000:
                    base_alt = monsters.get(pid - 190_000_000)
                elif 14_000_000 <= pid < 15_000_000:
                    # 14,000,000+ variant ids belong to a base monster/skin via the trailing digit,
                    # e.g. #14004944 is the variant of #1400494 真相推定·未明 (NOT #4944 克律莎;
                    # pid - 14,000,000 is only a last-resort coincidence).
                    base_alt = monsters.get(pid // 10) or monsters.get(pid - 14_000_000)
                if base_plus:
                    display_name = base_plus.name
                elif base_minus:
                    display_name = f"{base_minus.name}（特殊/SP）"
                elif base_alt:
                    display_name = f"{base_alt.name}（特殊建模）"
                else:
                    display_name = f"特殊模型 #{pid_s}"

            p_hit = pet_m.find_asset(PET_PREFAB_FMT % pid_s)
            tl_bundle = tl_spine_bundles.get(pid_s)
            has_ppets_model = False
            if p_hit:
                _, pb = p_hit
                _, pdp, _ = ym.bundle_cache_paths(pet_cdir, pb.fhash)
                has_ppets_model = os.path.isfile(pdp)
            has_tl_spine_cached = pid_s in cached_tl_spine_ids
            has_model = has_ppets_model or has_tl_spine_cached
            _rid_for_anim = ent.real_id if ent else 0
            if p_hit:
                has_anim = p_hit[1].fsize > EMPTY_SHELL_MAX_BYTES
            elif tl_bundle is not None:
                has_anim = True
            elif _rid_for_anim > 0:
                _rh = pet_m.find_asset(PET_PREFAB_FMT % str(_rid_for_anim))
                has_anim = bool(_rh) and _rh[1].fsize > EMPTY_SHELL_MAX_BYTES
            else:
                has_anim = False
            is_empty_shell = bool(p_hit) and not has_anim
            bundle_fsize = int(p_hit[1].fsize) if p_hit else (int(tl_bundle.fsize) if tl_bundle is not None else 0)
            migrated_to = ""
            if is_empty_shell and pid < 10000:
                m10 = pet_m.find_asset(PET_PREFAB_FMT % str(pid + 10000))
                if m10 and int(m10[1].fsize) > EMPTY_SHELL_MAX_BYTES:
                    migrated_to = str(pid + 10000)
            if has_ppets_model:
                model_kind = "ppets"
            elif has_tl_spine_cached:
                model_kind = "skilltimeline"
            elif ent and ent.real_id and str(ent.real_id) in cached_ppets_ids:
                model_kind = "real_id"
            elif ent and ent.real_id and str(ent.real_id) in cached_tl_spine_ids:
                model_kind = "real_id"
            else:
                model_kind = "uncached"

            has_head = _has_cached_head(pid)
            real_id = ent.real_id if ent else 0
            real_id_name = monsters[real_id].name if (real_id and real_id in monsters) else ""
            has_real_id_conflict = bool(has_model and real_id > 0 and real_id != pid)

            # UI flying-pet assets (DefaultPackage flypet/flyPetAni) are NOT PetAnimPackage battle models.
            is_ui_flypet = bool(
                head_m.find_asset(f"Assets/Art/Ui/assets/flypet/{pid_s}.png")
                or head_m.find_asset(f"Assets/Art/Ui/assets/flyPetAni/{pid_s}/skeleton_Data.asset")
            )

            is_unlisted_anim = (ent is None and parent_ent is None)
            is_unique_event_boss = (10000 <= pid < 20000 and ent is not None and bool(p_hit))
            is_special_model = (5001 <= pid <= 6000) or is_unlisted_anim or is_unique_event_boss

            has_tl_bundle = any(
                pet_m.bundle_by_name.get(f"{pfx}{pid_s}") or pet_m.bundle_by_name.get(f"{pfx}{pid_s}.bundle")
                for pfx in ("pskilltimeline_spines_", "pskilltimeline_videos_", "pgame_videos_")
            )
            is_config_only = bool(
                ent is not None
                and not is_special_model
                and not is_ui_flypet
                and not p_hit
                and not has_tl_bundle
                and real_id == 0
            )

            if not is_special_model:
                special_group = ""
            elif 5001 <= pid <= 6000:
                if any(k in display_name for k in ("对决", "神裁", "神决", "至高真神")):
                    special_group = "duel"
                elif any(k in display_name for k in ("幻影", "分身", "真身", "暗黑", "倒影", "黑影", "之影")):
                    special_group = "shadow"
                else:
                    special_group = "5000"
            else:
                special_group = "10000"

            if 1_400_000 <= pid < 1_500_000 and not parent_ent:
                kind_tag = "skin"
            elif parent_ent is not None:
                kind_tag = "transform"
            elif is_special_model:
                kind_tag = "special"
            elif 10000 <= pid < 20000 and ent is not None:
                kind_tag = "boss"
            else:
                kind_tag = ""

            # Avatar policy: special/scrapped models NEVER borrow official head PNGs (they often differ from the
            # shipped look or have no performance at all) -> only real in-package frame-0 snapshots.
            if is_special_model:
                if has_anim and has_model:
                    avatar_src = f"/api/pet_thumb/{pid_s}"
                    avatar_kind = "model_thumb"
                elif not has_anim:
                    avatar_src = ""
                    avatar_kind = "no_anim"
                else:
                    avatar_src = ""
                    avatar_kind = "uncached"
            elif has_head:
                avatar_src = f"/api/head/{pid_s}"
                avatar_kind = "head"
            elif has_model and has_anim:
                avatar_src = f"/api/pet_thumb/{pid_s}"
                avatar_kind = "model_thumb"
            elif real_id > 0 and _has_cached_head(real_id):
                avatar_src = f"/api/head/{real_id}"
                avatar_kind = "head_real"
            elif parent_ent is not None and _has_cached_head(parent_ent.pet_id):
                avatar_src = f"/api/head/{parent_ent.pet_id}"
                avatar_kind = "head_real"
            else:
                avatar_src = ""
                avatar_kind = "none"

            # Verified F-end pure-vector SWF scope (100% HTTP 200 & 0 bitmap-heavy):
            # Only legacy special/scrapped models in 5001..5599 and their migrated 15001..15599 counterparts
            # suffer from low-res/black-face Unity auto-ports while having true pure-vector F-end SWFs.
            # Known 404 exclusions in that range: 5146, 15036, 15498.
            _is_legacy_vec_range = (5001 <= pid <= 5599) or (15001 <= pid <= 15599)
            _is_fend_404 = pid in (5146, 15036, 15498)
            _can_revive = bool(
                is_empty_shell and not migrated_to and 5001 <= pid <= 5599 and not _is_fend_404
            )
            _can_remaster = bool(
                p_hit
                and has_anim
                and not is_empty_shell
                and model_kind != "skilltimeline"
                and _is_legacy_vec_range
                and not _is_fend_404
            )

            items.append(
                {
                    "id": pid_s,
                    "name": display_name,
                    "special_note": SPECIAL_MODEL_NOTES.get(pid_s, ""),
                    "real_id": real_id,
                    "real_id_name": real_id_name,
                    "has_real_id_conflict": has_real_id_conflict,
                    "transform": ent.transform if ent else 0,
                    "base_form_id": str(parent_ent.pet_id) if parent_ent else "",
                    "has_model": has_model,
                    "model_kind": model_kind,
                    "has_head": has_head,
                    "is_skin_range": (kind_tag == "skin"),
                    "kind_tag": kind_tag,
                    "is_special_model": is_special_model,
                    "special_group": special_group,
                    "avatar_src": avatar_src,
                    "avatar_kind": avatar_kind,
                    "has_anim": has_anim,
                    "is_empty_shell": is_empty_shell,
                    "bundle_fsize": bundle_fsize,
                    "migrated_to": migrated_to,
                    "can_flash_revive": _can_revive,
                    "can_flash_remaster": _can_remaster,
                    "remaster_recommended": _can_remaster,
                    "is_config_only": is_config_only,
                    "is_ui_flypet": is_ui_flypet,
                }
            )

        self._catalog_cache[norm] = (mtime, items)
        return items

    def get_head_png(self, game_root: str, pid: str, prefer_live: bool = False) -> Optional[bytes]:
        """Get PNG bytes for a pet head directly from local DefaultPackage (with disk cache)."""
        pid_s = str(pid).strip()
        if not pid_s.isdigit():
            return None
        os.makedirs(self.head_cache_dir, exist_ok=True)
        cache_path = os.path.join(self.head_cache_dir, f"{pid_s}.png")
        if not prefer_live and os.path.isfile(cache_path):
            with open(cache_path, "rb") as f:
                return f.read()
        norm = ge.normalize_game_root(game_root)
        if not norm:
            return None
        png = hs.extract_head_png_from_game(norm, pid_s)
        if png and not prefer_live:
            try:
                ge.atomic_write_bytes(cache_path, png)
            except OSError:
                pass
        return png

    def get_catalog_item(self, game_root: str, pid: str) -> Optional[Dict[str, Any]]:
        """Look up a single catalog entry by id (indexed, reuses the cached catalog list)."""
        norm = ge.normalize_game_root(game_root)
        if not norm:
            return None
        items = self.get_monster_catalog(game_root)
        cached = self._catalog_index_cache.get(norm)
        if cached is None or cached[0] != id(items):
            idx = {str(it["id"]): it for it in items}
            self._catalog_index_cache[norm] = (id(items), idx)
        else:
            idx = cached[1]
        return idx.get(str(pid).strip())

    def get_pet_thumb_png(
        self,
        game_root: str,
        pid: str,
        prefer_live: bool = False,
        prefer_orig: bool = False,
        size: int = 200,
    ) -> Optional[bytes]:
        """Render & disk-cache a real-model standby frame-0 PNG thumbnail from local PetAnimPackage.

        When `prefer_orig=True`, checks `active_swaps` for the pet's original official backup bundle
        so Before/After comparison always renders the true pre-swap sprite even while swapped.
        """
        pid_s = str(pid).strip()
        if not pid_s.isdigit():
            return None
        norm = ge.normalize_game_root(game_root)
        if not norm:
            return None
        sz = max(128, min(768, int(size or 200)))

        bundle_override: Optional[str] = None
        use_hash = ""
        if prefer_orig:
            try:
                for rec in self.load_active_swaps():
                    if str(rec.get("target_pid", "")) == pid_s and rec.get("package") == PET_PKG:
                        ofh = str(rec.get("orig_fhash") or "").strip()
                        cands = []
                        if ofh:
                            cands.append(ge.original_bundle_backup_path(self.data_root, PET_PKG, ofh))
                        ob_rel = str(rec.get("orig_bundle") or "").strip()
                        if ob_rel:
                            cands.append(
                                ob_rel if os.path.isabs(ob_rel) else os.path.join(self.data_root, "backup", ob_rel)
                            )
                        for cp in cands:
                            if cp and os.path.isfile(cp):
                                bundle_override = cp
                                use_hash = ofh or "orig"
                                break
                        if bundle_override:
                            break
            except Exception:
                bundle_override = None

        if not bundle_override:
            try:
                _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
                _, pet_cdir = ym.package_dirs(norm, PET_PKG)
                p_hit = pet_m.find_asset(PET_PREFAB_FMT % pid_s)
                if not p_hit:
                    return None
                _, pb = p_hit
                _, pdp, _ = ym.bundle_cache_paths(pet_cdir, pb.fhash)
                if not os.path.isfile(pdp):
                    return None
                use_hash = pb.fhash
            except Exception:
                return None

        os.makedirs(self.head_cache_dir, exist_ok=True)
        size_tag = "" if sz == 200 else f"_s{sz}"
        orig_tag = "_orig" if bundle_override else ""
        cache_path = os.path.join(self.head_cache_dir, f"model_{pid_s}_{use_hash[:8]}{orig_tag}{size_tag}.png")
        if not prefer_live and os.path.isfile(cache_path):
            with open(cache_path, "rb") as f:
                return f.read()

        lk = _get_thumb_pid_lock(pid_s)
        with lk:
            if not prefer_live and os.path.isfile(cache_path):
                with open(cache_path, "rb") as f:
                    return f.read()
            from . import anim_preview as ap_mod

            with _THUMB_RENDER_SEM:
                png = ap_mod.render_pet_thumbnail_png(
                    norm, pid_s, size=sz, bundle_path_override=bundle_override
                )
            if png and not prefer_live:
                try:
                    ge.atomic_write_bytes(cache_path, png)
                except OSError:
                    pass
            return png

    # ------------------------------------------------------------------
    # PetAnimPackage bundle retargeting (works for normal swap & ANY custom .bundle!)
    # ------------------------------------------------------------------
    def retarget_pet_bundle_bytes(
        self,
        src_bundle_bytes: bytes,
        target_pid: str,
        target_bundle_name: str,
        source_prefab_path: Optional[str] = None,
    ) -> bytes:
        """Retarget any UnityFS pet AssetBundle so Unity loads it for target_pid."""
        env = UnityPy.load(src_bundle_bytes)
        target_path_lower = (PET_PREFAB_FMT % str(target_pid)).lower()
        ab_found = False

        for obj in env.objects:
            if obj.type.name != "AssetBundle":
                continue
            ab = obj.read()
            ab_found = True
            ab.m_Name = target_bundle_name

            new_container = []
            replaced = False
            src_lower = source_prefab_path.lower() if source_prefab_path else None

            for key, val in ab.m_Container:
                k_low = str(key).lower()
                if not replaced and (
                    (src_lower and k_low == src_lower)
                    or (src_lower is None and k_low.endswith(".prefab"))
                ):
                    new_container.append((target_path_lower, val))
                    replaced = True
                else:
                    new_container.append((key, val))

            # Fallback: if no .prefab key existed, retarget the first container entry
            if not replaced and new_container:
                _, first_val = new_container[0]
                new_container[0] = (target_path_lower, first_val)
                replaced = True

            if not replaced:
                raise SkinEngineError("来源 bundle 的 AssetBundle.m_Container 为空，无法重定位")

            ab.m_Container = new_container
            if hasattr(ab, "m_AssetBundleName"):
                ab.m_AssetBundleName = target_bundle_name
            ab.save()

        if not ab_found:
            raise SkinEngineError("来源文件不是包含 AssetBundle 对象的有效 UnityFS 模型包")

        # Rename internal CAB-<32-hex> archive ID so original pet & source skin never collide
        # when both are loaded in the same Unity game session!
        import hashlib as _hashlib
        old_cab = next((k for k in env.file.files.keys() if k.startswith("CAB-") and len(k) == 36), None)
        if old_cab:
            new_cab = "CAB-" + _hashlib.md5(f"seerskin_cab:{target_bundle_name}:{old_cab}".encode("utf-8")).hexdigest()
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
                            elif o.type.name == "AudioClip":
                                tr = o.read_typetree()
                                res_info = tr.get("m_Resource") or {}
                                src_p = str(res_info.get("m_Source") or "")
                                if old_cab in src_p:
                                    res_info["m_Source"] = src_p.replace(old_cab, new_cab)
                                    tr["m_Resource"] = res_info
                                    o.save_typetree(tr)
                            elif o.type.name == "AudioSource":
                                # Auto-upgrade embedded appear AudioSource to Battle-Only 3D Spatial Gate
                                # so bag/skin UI previews stay silent even for previously compiled .bundle files!
                                as_tr = o.read_typetree()
                                sfx.apply_audiosource_spatial_gate(as_tr, battle_only=True)
                                o.save_typetree(as_tr)
                    new_files[nk] = v
                env.file.files = new_files

        return bytes(env.file.save(packer="lz4"))

    # ------------------------------------------------------------------
    # 1. Normal / batch skin swap
    # ------------------------------------------------------------------
    def swap_batch(
        self,
        game_root: str,
        items: Sequence[Tuple[str, str, Optional[str]]],
        *,
        sync_head: bool = True,
        inherit_moves: bool = True,
        record_plan: bool = True,
        custom_head_png_bytes: Optional[bytes] = None,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Transaction-level swap for 1 or many (target_pid, skin_pid, head_target_pid) pairs."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            normalized_items: List[Tuple[str, str, str]] = []
            for item in items:
                t = _clean_pid(item[0], "目标精灵序号")
                s = _clean_pid(item[1], "皮肤精灵序号")
                ht = _clean_pid(item[2], "头像目标序号") if len(item) > 2 and item[2] else t
                normalized_items.append((t, s, ht))

            pet_ver, pet_mp, pet_hp, pet_raw, pet_m = ym.load_package_manifest(norm, PET_PKG)
            _, pet_cdir = ym.package_dirs(norm, PET_PKG)
            head_ver, head_mp, head_hp, head_raw, head_m = ym.load_package_manifest(norm, HEAD_PKG)
            _, head_cdir = ym.package_dirs(norm, HEAD_PKG)

            records = self.load_active_swaps()
            pet_updates: Dict[str, Tuple[ym.BundleRecord, str, str, int]] = {}
            head_updates: Dict[str, Tuple[ym.BundleRecord, str, str, int]] = {}
            # Track chained modifications to the same shared head bundle
            head_live_bytes: Dict[str, bytes] = {}
            results: List[Dict[str, Any]] = []

            real_id_map = self._resolve_monster_real_id_map(norm)

            # Seamless Spine (SkillTimeline) skin routing & atomic dual-form pairing (e.g. 4950 <- 1400871 + 290004950 <- 2900871)
            any_tl_spine_skin = any(
                (find_pet_model_bundle(pet_m, sp) or ("", None, ""))[2] == "skilltimeline"
                for _, sp, _ in normalized_items
            )
            if any_tl_spine_skin:
                base_t, base_s, base_ht = normalized_items[0]
                if base_t not in real_id_map:
                    raise SkinEngineError(
                        f"#{base_s} 为次世代 Spine 模型，无法单独写入传统变形包 #{base_t}；"
                        f"请将目标设为本体精灵并勾选「同时联动替换变形后形态」执行双形态换肤。"
                    )
                base_s_hit = find_pet_model_bundle(pet_m, base_s)
                if not base_s_hit:
                    raise SkinEngineError(f"PetAnimPackage 清单中未找到皮肤精灵 #{base_s}")
                self._ensure_bundle_cached(norm, PET_PKG, base_s_hit[1], log=log)

                tf_t = tf_s = tf_ht = ""
                if len(normalized_items) >= 2:
                    tf_t, tf_s, tf_ht = normalized_items[1]
                    tf_s_hit = find_pet_model_bundle(pet_m, tf_s)
                    if not tf_s_hit:
                        raise SkinEngineError(f"PetAnimPackage 清单中未找到变形皮肤模型 #{tf_s}")
                    self._ensure_bundle_cached(norm, PET_PKG, tf_s_hit[1], log=log)

                head_pairs: List[Tuple[str, str]] = []
                if sync_head:
                    if not custom_head_png_bytes:
                        head_pairs.append((base_ht, base_s))
                    if tf_t and tf_s:
                        head_pairs.append((tf_ht, tf_s))

                log(
                    f"[Spine换肤] 检测到次世代 Spine 皮肤 #{base_s}"
                    + (f"（同步联动变形形态 #{tf_t} <- #{tf_s}）" if tf_s else "")
                    + "，自动启用 ConfigPackage 配置调用 + SkillTimeline 特效别名路由..."
                )
                sc_res = self.install_special_call(
                    norm,
                    base_t,
                    base_s,
                    transform_id=tf_s or None,
                    head_pairs=head_pairs or None,
                    log=log,
                )
                if sync_head and custom_head_png_bytes:
                    self.update_pet_head_only(norm, base_ht, custom_head_png_bytes, log=log)
                if record_plan:
                    self.record_plan_entry(
                        {
                            "kind": "special_call",
                            "target_pid": base_t,
                            "real_id": base_s,
                            "transform_id": tf_s or "",
                            "head_pairs": [[a, b] for a, b in head_pairs],
                        }
                    )
                res_items = [
                    {
                        "target_pid": base_t,
                        "skin_pid": base_s,
                        "head_target": base_ht,
                        "new_model_hash": sc_res.get("config_hash", ""),
                        "head_synced": bool(sync_head),
                        "mode": "skilltimeline_special_call",
                    }
                ]
                if tf_t and tf_s:
                    res_items.append(
                        {
                            "target_pid": tf_t,
                            "skin_pid": tf_s,
                            "head_target": tf_ht,
                            "new_model_hash": sc_res.get("config_hash", ""),
                            "head_synced": bool(sync_head),
                            "mode": "skilltimeline_special_call",
                        }
                    )
                return {
                    "count": len(res_items),
                    "items": res_items,
                    "pet_bundles_updated": 0,
                    "head_bundles_updated": len(sc_res.get("head_bundles_updated") or []),
                    "special_call": sc_res,
                }

            # Pre-validate ALL pairs in a traditional ppets batch before mutating any cache/manifest (all-or-nothing)
            resolved_pairs: List[Tuple[str, str, str, str, ym.BundleRecord, str, ym.BundleRecord]] = []
            for target_pid, skin_pid, head_target in normalized_items:
                t_hit = pet_m.find_asset(PET_PREFAB_FMT % target_pid)
                if not t_hit:
                    t_info = real_id_map.get(target_pid)
                    if t_info and t_info[1] > 0:
                        raise SkinEngineError(
                            f"目标精灵 #{target_pid} ({t_info[0]}) 在游戏内复用本体 #{t_info[1]} 的模型（无独立模型包），"
                            f"请将目标设为 #{t_info[1]} 或前往「多形态改调用」修改。"
                        )
                    raise SkinEngineError(f"PetAnimPackage 清单中未找到目标精灵 #{target_pid}")

                eff_skin_pid = skin_pid
                s_hit = pet_m.find_asset(PET_PREFAB_FMT % eff_skin_pid)
                if not s_hit:
                    s_info = real_id_map.get(skin_pid)
                    if s_info and s_info[1] > 0 and pet_m.find_asset(PET_PREFAB_FMT % str(s_info[1])):
                        eff_skin_pid = str(s_info[1])
                        s_hit = pet_m.find_asset(PET_PREFAB_FMT % eff_skin_pid)
                        log(f"[模型解析] 皮肤 #{skin_pid} ({s_info[0]}) 复用本体 #{eff_skin_pid} 模型，已自动解析")
                    else:
                        raise SkinEngineError(f"PetAnimPackage 清单中未找到皮肤精灵 #{skin_pid}")

                _, t_bundle = t_hit
                s_path, s_bundle = s_hit
                self._ensure_bundle_cached(norm, PET_PKG, t_bundle, log=log)
                self._ensure_bundle_cached(norm, PET_PKG, s_bundle, log=log)
                resolved_pairs.append((target_pid, skin_pid, head_target, eff_skin_pid, t_bundle, s_path, s_bundle))

            for target_pid, skin_pid, head_target, eff_skin_pid, t_bundle, s_path, s_bundle in resolved_pairs:
                t_dpath = self._ensure_bundle_cached(norm, PET_PKG, t_bundle, log=log)
                s_dpath = self._ensure_bundle_cached(norm, PET_PKG, s_bundle, log=log)

                # Preserve original target bundle before first modification
                orig_pet_bak = ge.preserve_original_bundle(self.data_root, PET_PKG, t_bundle.fhash, t_dpath)

                # If source skin itself was replaced via normal `swap`, read clean original backup to prevent cyclic bugs;
                # if it carries `builtin_skin` / `recolor`, inherit its live custom bundle directly!
                src_read_path = s_dpath
                prev_src_rec = next(
                    (r for r in records if r.get("package") == PET_PKG and r.get("bundle_name") == s_bundle.name),
                    None,
                )
                if prev_src_rec and prev_src_rec.get("kind") == "swap":
                    bak_rel = prev_src_rec.get("orig_bundle") or ""
                    bak_abs = os.path.join(self.data_root, "backup", bak_rel) if bak_rel else ""
                    if bak_abs and os.path.isfile(bak_abs):
                        src_read_path = bak_abs
                elif prev_src_rec and prev_src_rec.get("kind") in ("builtin_skin", "recolor"):
                    log(f"[模型] 皮肤 #{eff_skin_pid} 已启用自制外观，将直接继承该自制模型")

                log(f"[模型] 目标 #{target_pid} ({t_bundle.name}) <- 皮肤 #{eff_skin_pid} ({s_bundle.name})")
                with open(src_read_path, "rb") as f:
                    src_bytes = f.read()

                new_pet_bytes = self.retarget_pet_bundle_bytes(
                    src_bytes,
                    target_pid=target_pid,
                    target_bundle_name=t_bundle.name,
                    source_prefab_path=s_path,
                )
                if inherit_moves and target_pid != eff_skin_pid:
                    try:
                        sk_info = sfx.list_pet_skills(norm, target_pid)
                        fifth_ids = sk_info.get("fifth_skill_ids") or []
                        if fifth_ids:
                            new_pet_bytes, inherited = sfx.rewrite_pet_bundle_inherit_moves(
                                new_pet_bytes, int(fifth_ids[0])
                            )
                            if inherited:
                                log(f"[专属大招继承] 已自动为 #{target_pid} 继承皮肤专属序列: {', '.join(inherited)}")
                    except Exception:
                        pass
                new_fhash, new_fcrc, new_fsize, _ = self._write_cache_bundle(pet_cdir, new_pet_bytes)
                pet_updates[t_bundle.name] = (t_bundle, new_fhash, new_fcrc, new_fsize)
                self._upsert_swap_record(
                    records,
                    version=pet_ver,
                    package=PET_PKG,
                    target_pid=target_pid,
                    skin_pid=skin_pid,
                    bundle=t_bundle,
                    orig_backup_path=orig_pet_bak,
                    kind="swap",
                    new_fhash=new_fhash,
                )
                log(f"[模型] 已生成新包: {new_fhash[:12]} ({new_fsize:,} B)")

                # Head sync (optional: user custom cropped head -> official head w/ auto-CDN -> rendered model head!)
                head_synced = False
                if sync_head:
                    th_hit = head_m.find_asset(hs.HEAD_ASSET_FMT % head_target)
                    if th_hit:
                        _, th_bundle = th_hit
                        try:
                            th_dpath = self._ensure_bundle_cached(norm, HEAD_PKG, th_bundle, log=log)
                            orig_head_bak = ge.preserve_original_bundle(
                                self.data_root, HEAD_PKG, th_bundle.fhash, th_dpath
                            )
                            if th_bundle.name not in head_live_bytes:
                                with open(th_dpath, "rb") as f:
                                    head_live_bytes[th_bundle.name] = f.read()

                            updated_head: Optional[bytes] = None
                            head_src_desc = ""

                            if custom_head_png_bytes:
                                updated_head = hs.inject_png_into_head_bundle(
                                    head_live_bytes[th_bundle.name], head_target, custom_head_png_bytes
                                )
                                head_src_desc = "用户微调自定义 200×200 头像"
                            else:
                                s_int = int(skin_pid) if skin_pid.isdigit() else 0
                                known_mismatched = skin_pid in ("5819", "15767")
                                cand_ids: List[str] = []
                                if not known_mismatched:
                                    for c in (
                                        skin_pid,
                                        eff_skin_pid,
                                        str(s_int + 10000) if 5001 <= s_int <= 9999 else "",
                                        skin_pid[1:] if len(skin_pid) == 8 and skin_pid.startswith("1140") else "",
                                        str(s_int - 290_000_000) if 290_000_000 <= s_int < 300_000_000 else "",
                                    ):
                                        if c and c not in cand_ids:
                                            cand_ids.append(c)

                                for sh_pid_eff in cand_ids:
                                    sh_hit = head_m.find_asset(hs.HEAD_ASSET_FMT % sh_pid_eff)
                                    if not sh_hit:
                                        continue
                                    _, sh_bundle = sh_hit
                                    try:
                                        sh_dpath = self._ensure_bundle_cached(norm, HEAD_PKG, sh_bundle, log=log)
                                        with open(sh_dpath, "rb") as f:
                                            sh_bytes = f.read()
                                        prev_src_head_rec = next(
                                            (
                                                r
                                                for r in records
                                                if r.get("package") == HEAD_PKG and str(r.get("target_pid")) == str(sh_pid_eff)
                                            ),
                                            None,
                                        )
                                        used_clean_bak = False
                                        if prev_src_head_rec:
                                            hbak_rel = prev_src_head_rec.get("orig_bundle") or ""
                                            hbak_abs = os.path.join(self.data_root, "backup", hbak_rel) if hbak_rel else ""
                                            if hbak_abs and os.path.isfile(hbak_abs):
                                                with open(hbak_abs, "rb") as f:
                                                    sh_bytes = f.read()
                                                used_clean_bak = True
                                        if not used_clean_bak and sh_bundle.name == th_bundle.name:
                                            sh_bytes = head_live_bytes[th_bundle.name]
                                        updated_head = hs.swap_heads_in_bundle(
                                            head_live_bytes[th_bundle.name],
                                            {head_target: (sh_bytes, sh_pid_eff)},
                                        )
                                        head_src_desc = f"#{sh_pid_eff}"
                                        break
                                    except Exception:
                                        continue

                                if updated_head is None:
                                    # Fallback: render crisp 200x200 head directly from the skin's own model!
                                    from . import anim_preview as _ap

                                    full_png = _ap.render_pet_thumbnail_png(norm, eff_skin_pid, size=320)
                                    if full_png:
                                        crop_png = self._smart_crop_head_png(full_png)
                                        updated_head = hs.inject_png_into_head_bundle(
                                            head_live_bytes[th_bundle.name], head_target, crop_png
                                        )
                                        head_src_desc = f"#{eff_skin_pid} 实机模型自动生成"

                            if updated_head is not None:
                                head_live_bytes[th_bundle.name] = updated_head
                                hh, hc, hsz, _ = self._write_cache_bundle(head_cdir, updated_head)
                                head_updates[th_bundle.name] = (th_bundle, hh, hc, hsz)
                                self._upsert_swap_record(
                                    records,
                                    version=head_ver,
                                    package=HEAD_PKG,
                                    target_pid=head_target,
                                    skin_pid=skin_pid,
                                    bundle=th_bundle,
                                    orig_backup_path=orig_head_bak,
                                    kind="swap",
                                    new_fhash=hh,
                                )
                                head_synced = True
                                log(f"[头像] #{head_target} 已同步 <- {head_src_desc} ({hsz:,} B)")
                        except Exception as hexc:
                            log(f"[头像] 跳过 #{head_target}：{hexc}")

                results.append(
                    {
                        "target_pid": target_pid,
                        "skin_pid": skin_pid,
                        "head_target": head_target,
                        "new_model_hash": new_fhash,
                        "head_synced": head_synced,
                    }
                )
                if record_plan:
                    self.record_plan_entry(
                        {
                            "kind": "swap",
                            "target_pid": target_pid,
                            "skin_pid": skin_pid,
                            "head_target": head_target,
                            "sync_head": sync_head,
                        }
                    )

            # Atomically commit patched manifests + hashes
            if pet_updates:
                self._snapshot_manifest("pet_swap", pet_mp, pet_hp)
                new_pet_raw = ym.patch_manifest_bytes(pet_raw, list(pet_updates.values()))
                ge.atomic_write_bytes(pet_mp, new_pet_raw)
                ge.atomic_write_bytes(pet_hp, ym.compute_md5(new_pet_raw).encode("ascii"))
                log("[清单] PetAnimPackage 清单已更新")

            if head_updates:
                self._snapshot_manifest("head_swap", head_mp, head_hp)
                new_head_raw = ym.patch_manifest_bytes(head_raw, list(head_updates.values()))
                ge.atomic_write_bytes(head_mp, new_head_raw)
                ge.atomic_write_bytes(head_hp, ym.compute_md5(new_head_raw).encode("ascii"))
                log("[清单] DefaultPackage 清单已更新")

            self.save_active_swaps(records)
            log(f"换肤完成：共处理 {len(results)} 项，请启动/重启游戏生效！")
            return {"count": len(results), "items": results}

    def swap_pet(
        self,
        game_root: str,
        target_pid: str,
        skin_pid: str,
        *,
        sync_head: bool = True,
        head_target: Optional[str] = None,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        return self.swap_batch(
            game_root,
            [(target_pid, skin_pid, head_target)],
            sync_head=sync_head,
            log=log,
        )

    # ------------------------------------------------------------------
    # 2. Custom Mod Workshop: Export Textures -> Recolor -> Reimport!
    # ------------------------------------------------------------------
    def inspect_pet_bundle(self, game_root: str, pid: str) -> Dict[str, Any]:
        """Inspect a pet's PetAnimPackage bundle (type, textures, containers)."""
        norm = ge.normalize_game_root(game_root)
        if not norm:
            raise SkinEngineError("游戏目录无效")
        pid_s = _clean_pid(pid)
        _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
        _, pet_cdir = ym.package_dirs(norm, PET_PKG)
        hit = find_pet_model_bundle(pet_m, pid_s)
        if not hit:
            raise SkinEngineError(f"未在 PetAnimPackage 找到精灵 #{pid_s}")
        apath, bundle, model_kind = hit
        _, dpath, _ = ym.bundle_cache_paths(pet_cdir, bundle.fhash)
        if not os.path.isfile(dpath):
            raise SkinEngineError(f"精灵 #{pid_s} 本地未缓存 ({bundle.name})，请先在游戏里查看该精灵")

        with open(dpath, "rb") as f:
            env = UnityPy.load(f.read())

        textures: List[Dict[str, Any]] = []
        has_spine = False
        has_swf_clip = False
        for obj in env.objects:
            t = obj.type.name
            if t == "Texture2D":
                d = obj.read()
                textures.append(
                    {
                        "name": d.m_Name,
                        "path_id": str(obj.path_id),
                        "width": int(d.m_Width),
                        "height": int(d.m_Height),
                        "format": str(d.m_TextureFormat),
                    }
                )
            elif t == "TextAsset":
                d = obj.read()
                nm = str(d.m_Name).lower()
                if "skel" in nm or "atlas" in nm:
                    has_spine = True
            elif t == "MonoBehaviour":
                # Quick script check without requiring typetree
                try:
                    raw_b = obj.get_raw_data()
                    if b"SwfClipAsset" in raw_b:
                        has_swf_clip = True
                except Exception:
                    pass

        kind = "SPINE" if has_spine else ("FTRUNTIME" if (has_swf_clip or textures) else "EMPTY")
        return {
            "pid": pid_s,
            "asset_path": apath,
            "bundle_name": bundle.name,
            "model_kind": model_kind,
            "fhash": bundle.fhash,
            "fsize": bundle.fsize,
            "kind": kind,
            "textures": textures,
        }

    def export_pet_textures(
        self,
        game_root: str,
        pid: str,
        out_dir: Optional[str] = None,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Export all Texture2D atlases of a pet bundle to PNG files for PS editing."""
        norm = ge.normalize_game_root(game_root)
        if not norm:
            raise SkinEngineError("游戏目录无效")
        pid_s = _clean_pid(pid)
        _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
        _, pet_cdir = ym.package_dirs(norm, PET_PKG)
        hit = find_pet_model_bundle(pet_m, pid_s)
        if not hit:
            raise SkinEngineError(f"未找到精灵 #{pid_s}")
        _, bundle, _ = hit
        _, dpath, _ = ym.bundle_cache_paths(pet_cdir, bundle.fhash)
        if not os.path.isfile(dpath):
            raise SkinEngineError(f"精灵 #{pid_s} 本地未缓存，无法导出贴图")

        if not out_dir:
            out_dir = os.path.join(self.data_root, "exports", f"pet_{pid_s}")
        os.makedirs(out_dir, exist_ok=True)

        with open(dpath, "rb") as f:
            env = UnityPy.load(f.read())

        exported: List[Dict[str, Any]] = []
        used_names: Dict[str, int] = {}
        for obj in env.objects:
            if obj.type.name != "Texture2D":
                continue
            d = obj.read()
            base = re.sub(r'[<>:"/\\|?*]', "_", d.m_Name or f"tex_{obj.path_id}")
            cnt = used_names.get(base, 0)
            used_names[base] = cnt + 1
            fname = f"{base}.png" if cnt == 0 else f"{base}_{obj.path_id}.png"
            out_path = os.path.join(out_dir, fname)
            d.image.save(out_path, format="PNG")
            exported.append(
                {
                    "name": d.m_Name,
                    "path_id": str(obj.path_id),
                    "file": out_path,
                    "filename": fname,
                    "width": int(d.m_Width),
                    "height": int(d.m_Height),
                    "format": str(d.m_TextureFormat),
                }
            )
            log(f"[导出贴图] {fname} ({d.m_Width}x{d.m_Height})")

        if not exported:
            raise SkinEngineError(f"精灵 #{pid_s} 的模型包中未包含 Texture2D 贴图")

        meta_path = os.path.join(out_dir, "export_meta.json")
        ge.atomic_write_json(
            meta_path,
            {
                "pid": pid_s,
                "bundle_name": bundle.name,
                "orig_fhash": bundle.fhash,
                "exported_at": _now_str(),
                "textures": exported,
            },
        )
        log(f"[导出完成] 共导出 {len(exported)} 张贴图到 {out_dir}")
        return {"pid": pid_s, "out_dir": out_dir, "textures": exported}

    def apply_recolored_textures(
        self,
        game_root: str,
        target_pid: str,
        texture_files: Dict[str, str],
        *,
        custom_head_png: Optional[bytes] = None,
        source_label: str = "",
        extra_meta: Optional[Dict[str, Any]] = None,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Re-import edited PNG texture atlas(es) back into target_pid's PetAnimPackage bundle.

        texture_files: {texture_m_Name_or_path_id: local_png_path}
        """
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            pid_s = _clean_pid(target_pid)
            if not texture_files:
                raise SkinEngineError("请至少提供一张要回填的 PNG 贴图")

            pet_ver, pet_mp, pet_hp, pet_raw, pet_m = ym.load_package_manifest(norm, PET_PKG)
            _, pet_cdir = ym.package_dirs(norm, PET_PKG)
            hit = find_pet_model_bundle(pet_m, pid_s)
            if not hit:
                raise SkinEngineError(f"未找到精灵 #{pid_s}")
            _, t_bundle, _ = hit
            _, t_dpath, _ = ym.bundle_cache_paths(pet_cdir, t_bundle.fhash)
            if not os.path.isfile(t_dpath):
                raise SkinEngineError(f"本地缺少精灵 #{pid_s} 缓存包")

            orig_bak = ge.preserve_original_bundle(self.data_root, PET_PKG, t_bundle.fhash, t_dpath)
            with open(t_dpath, "rb") as f:
                env = UnityPy.load(f.read())

            replaced_count = 0
            for obj in env.objects:
                if obj.type.name != "Texture2D":
                    continue
                tex = obj.read()
                png_path = texture_files.get(tex.m_Name) or texture_files.get(str(obj.path_id))
                if not png_path:
                    continue
                if not os.path.isfile(png_path):
                    raise SkinEngineError(f"找不到贴图文件: {png_path}")
                with Image.open(png_path) as im0:
                    im = im0.convert("RGBA")
                    # Preserve original atlas dimensions to keep UV coordinates 100% aligned
                    if im.size != (tex.m_Width, tex.m_Height):
                        log(
                            f"[提示] 贴图 {tex.m_Name} 尺寸 {im.size} 与原图 ({tex.m_Width}x{tex.m_Height}) 不同，已自动等比缩放对齐 UV"
                        )
                        im = im.resize((tex.m_Width, tex.m_Height), Image.Resampling.LANCZOS)
                    tex.set_image(im, target_format=TextureFormat.RGBA32)
                    tex.save()
                replaced_count += 1
                log(f"[回填贴图] 已替换 {tex.m_Name} <- {os.path.basename(png_path)}")

            if replaced_count == 0:
                raise SkinEngineError("没有任何贴图名称或 PathID 匹配目标精灵包内的 Texture2D")

            new_bytes = bytes(env.file.save(packer="lz4"))
            fhash, fcrc, fsize, _ = self._write_cache_bundle(pet_cdir, new_bytes)

            self._snapshot_manifest(f"recolor_{pid_s}", pet_mp, pet_hp)
            new_pet_raw = ym.patch_manifest_bytes(pet_raw, [(t_bundle, fhash, fcrc, fsize)])
            ge.atomic_write_bytes(pet_mp, new_pet_raw)
            ge.atomic_write_bytes(pet_hp, ym.compute_md5(new_pet_raw).encode("ascii"))

            records = self.load_active_swaps()
            meta = dict(extra_meta or {})
            meta.setdefault("tex_files", {k: os.path.abspath(v) for k, v in texture_files.items()})
            self._upsert_swap_record(
                records,
                version=pet_ver,
                package=PET_PKG,
                target_pid=pid_s,
                skin_pid=source_label or "custom_recolor",
                bundle=t_bundle,
                orig_backup_path=orig_bak,
                kind="builtin_skin" if meta.get("builtin_skin_id") else "recolor",
                new_fhash=fhash,
                extra=meta,
            )
            self.save_active_swaps(records)

            head_done = False
            if custom_head_png:
                self.install_custom_head(norm, pid_s, custom_head_png, log=log)
                head_done = True

            log(f"[改色完成] 精灵 #{pid_s} 共替换 {replaced_count} 张贴图 ({fsize:,} B)，重启游戏生效")
            return {
                "target_pid": pid_s,
                "replaced_count": replaced_count,
                "new_model_hash": fhash,
                "new_model_size": fsize,
                "head_synced": head_done,
            }

    # ------------------------------------------------------------------
    # 2b. Pet Skill / Entrance Video Extractor, Exporter & Injector (PetAnimPackage)
    # ------------------------------------------------------------------
    def _read_first_videoclip_meta(self, dpath: str) -> Optional[Dict[str, Any]]:
        if not os.path.isfile(dpath):
            return None
        with open(dpath, "rb") as f:
            env = UnityPy.load(f.read())
        for obj in env.objects:
            if obj.type.name != "VideoClip":
                continue
            tt = obj.read_typetree()
            er = tt.get("m_ExternalResources") or {}
            fps = float(tt.get("m_FrameRate") or 29.97)
            frames = int(tt.get("m_FrameCount") or 0)
            return {
                "clip_name": str(tt.get("m_Name", "")),
                "width": int(tt.get("Width") or tt.get("m_ProxyWidth") or 1920),
                "height": int(tt.get("Height") or tt.get("m_ProxyHeight") or 1080),
                "fps": round(fps, 2),
                "frames": frames,
                "duration_sec": round(frames / fps, 2) if fps > 0 else 0,
                "size_bytes": int(er.get("m_Size") or 0),
                "offset": int(er.get("m_Offset") or 0),
            }
        return None

    def _has_skilltimeline_bundle(self, game_root: str, pid_s: str) -> bool:
        try:
            _, _, _, _, dm = ym.load_package_manifest(game_root, HEAD_PKG)
            _, dcdir = ym.package_dirs(game_root, HEAD_PKG)
            b = dm.bundle_by_name.get(f"skilltimeline_timelines_{pid_s}")
            if not b:
                return False
            _, dp, _ = ym.bundle_cache_paths(dcdir, b.fhash)
            return os.path.isfile(dp)
        except Exception:
            return False

    def _transform_display_name_map(self, game_root: str) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for x in self.get_monster_catalog(game_root):
            out[x["id"]] = x["name"]
            if x.get("transform") and str(x["transform"]) not in out:
                out[str(x["transform"])] = f"{x['name']}（变形后）"
        return out

    def get_pet_video_info(self, game_root: str, pid: str) -> Optional[Dict[str, Any]]:
        norm = ge.normalize_game_root(game_root)
        if not norm:
            return None
        pid_s = _clean_pid(pid)
        _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
        _, pet_cdir = ym.package_dirs(norm, PET_PKG)
        vhit = find_pet_video_bundle(pet_m, pid_s)
        if not vhit:
            return None
        vb, vkind = vhit
        _, dp, _ = ym.bundle_cache_paths(pet_cdir, vb.fhash)
        cached = os.path.isfile(dp)
        meta = self._read_first_videoclip_meta(dp) if cached else None
        vid_recs = [
            r for r in self.load_active_swaps()
            if r.get("kind") == "pet_video" and str(r.get("target_pid")) == pid_s
        ]
        is_mod = bool(vid_recs)
        cur_speed = 1.0
        for r in vid_recs:
            ex = r.get("extra") or {}
            if ex.get("speed"):
                cur_speed = float(ex["speed"])
                break
        return {
            "pid": pid_s,
            "bundle_name": vb.name,
            "kind": vkind,
            "cached": cached,
            "is_modified": is_mod,
            "speed": cur_speed,
            "has_timeline": self._has_skilltimeline_bundle(norm, pid_s),
            "clip_name": meta["clip_name"] if meta else pid_s,
            "width": meta["width"] if meta else 0,
            "height": meta["height"] if meta else 0,
            "fps": meta["fps"] if meta else 0,
            "frames": meta["frames"] if meta else 0,
            "duration_sec": meta["duration_sec"] if meta else 0,
            "size_bytes": meta["size_bytes"] if meta else vb.fsize,
        }

    def list_all_pet_videos(self, game_root: str) -> List[Dict[str, Any]]:
        norm = ge.normalize_game_root(game_root)
        if not norm:
            return []
        _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
        _, pet_cdir = ym.package_dirs(norm, PET_PKG)
        name_map = self._transform_display_name_map(norm)
        active_by_pid: Dict[str, List[Dict[str, Any]]] = {}
        for r in self.load_active_swaps():
            if r.get("kind") == "pet_video":
                active_by_pid.setdefault(str(r.get("target_pid")), []).append(r)
        items: List[Dict[str, Any]] = []
        for b in pet_m.bundles:
            if b.name.startswith(SKILLTIMELINE_VIDEO_PREFIX):
                pid_s = b.name[len(SKILLTIMELINE_VIDEO_PREFIX) :]
                vkind = "skilltimeline"
            elif b.name.startswith(GAME_VIDEO_PREFIX):
                pid_s = b.name[len(GAME_VIDEO_PREFIX) :]
                vkind = "game_video"
            else:
                continue
            if not pid_s.isdigit() or int(pid_s) <= 0:
                continue
            _, dp, _ = ym.bundle_cache_paths(pet_cdir, b.fhash)
            cached = os.path.isfile(dp)
            meta = self._read_first_videoclip_meta(dp) if cached else None
            recs = active_by_pid.get(pid_s) or []
            cur_speed = 1.0
            for r in recs:
                ex = r.get("extra") or {}
                if ex.get("speed"):
                    cur_speed = float(ex["speed"])
                    break
            items.append(
                {
                    "pid": pid_s,
                    "name": name_map.get(pid_s, f"精灵 #{pid_s}"),
                    "bundle_name": b.name,
                    "kind": vkind,
                    "cached": cached,
                    "is_modified": bool(recs),
                    "speed": cur_speed,
                    "has_timeline": self._has_skilltimeline_bundle(norm, pid_s),
                    "clip_name": meta["clip_name"] if meta else pid_s,
                    "width": meta["width"] if meta else 0,
                    "height": meta["height"] if meta else 0,
                    "fps": meta["fps"] if meta else 0,
                    "frames": meta["frames"] if meta else 0,
                    "duration_sec": meta["duration_sec"] if meta else 0,
                    "size_bytes": meta["size_bytes"] if meta else b.fsize,
                }
            )
        items.sort(key=lambda x: (0 if x["kind"] == "skilltimeline" else 1, int(x["pid"])))
        return items

    def get_pet_video_mp4(self, game_root: str, pid: str) -> Optional[bytes]:
        norm = ge.normalize_game_root(game_root)
        if not norm:
            return None
        pid_s = _clean_pid(pid)
        _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
        _, pet_cdir = ym.package_dirs(norm, PET_PKG)
        vhit = find_pet_video_bundle(pet_m, pid_s)
        if not vhit:
            return None
        vb, _ = vhit
        _, dp, _ = ym.bundle_cache_paths(pet_cdir, vb.fhash)
        if not os.path.isfile(dp):
            return None
        with open(dp, "rb") as f:
            env = UnityPy.load(f.read())
        res_f = next((v for k, v in env.file.files.items() if k.endswith(".resource")), None)
        if res_f is None:
            return None
        for obj in env.objects:
            if obj.type.name != "VideoClip":
                continue
            tt = obj.read_typetree()
            er = tt.get("m_ExternalResources") or {}
            off = int(er.get("m_Offset", 0))
            sz = int(er.get("m_Size", 0))
            if sz > 0:
                return bytes(res_f.bytes[off : off + sz])
        return None

    def export_pet_video_mp4(self, game_root: str, pid: str, log: LogFn = print) -> Dict[str, Any]:
        pid_s = _clean_pid(pid)
        info = self.get_pet_video_info(game_root, pid_s)
        if not info:
            raise SkinEngineError(f"精灵 #{pid_s} 没有配套的技能演出视频包")
        mp4 = self.get_pet_video_mp4(game_root, pid_s)
        if not mp4:
            raise SkinEngineError(f"未能从 {info['bundle_name']} 提取 MP4 视频流")
        out_dir = os.path.join(self.data_root, "exports", "pet_videos")
        os.makedirs(out_dir, exist_ok=True)
        safe_clip = re.sub(r"[^A-Za-z0-9_\-]", "_", info["clip_name"] or pid_s)
        fname = f"pet_{pid_s}_{safe_clip}.mp4"
        fp = os.path.join(out_dir, fname)
        ge.atomic_write_bytes(fp, mp4)
        log(f"[演出视频导出] {fname} ({len(mp4)//1024} KB) -> {fp}")
        return {"file": fp, "filename": fname, "out_dir": out_dir, "size_bytes": len(mp4)}

    def replace_pet_video_mp4(
        self,
        game_root: str,
        pid: str,
        mp4_path: str,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        from . import littlehero_studio as lhs

        with self._lock:
            norm = self._ensure_game_writable(game_root)
            pid_s = _clean_pid(pid)
            if not mp4_path or not os.path.isfile(mp4_path):
                raise SkinEngineError(f"自定义视频文件不存在：{mp4_path}")
            with open(mp4_path, "rb") as f:
                mp4_bytes = f.read()
            if len(mp4_bytes) < 32 or b"ftyp" not in mp4_bytes[:32]:
                raise SkinEngineError("所选文件不是有效的 MP4 视频（缺少 ftyp 头）")

            pet_ver, pet_mp, pet_hp, pet_raw, pet_m = ym.load_package_manifest(norm, PET_PKG)
            _, pet_cdir = ym.package_dirs(norm, PET_PKG)
            vhit = find_pet_video_bundle(pet_m, pid_s)
            if not vhit:
                raise SkinEngineError(f"精灵 #{pid_s} 没有配套的技能演出视频包")
            vb, vkind = vhit
            _, dp, _ = ym.bundle_cache_paths(pet_cdir, vb.fhash)
            if not os.path.isfile(dp):
                raise SkinEngineError(f"本地未缓存精灵 #{pid_s} 的视频包：{vb.name}")

            orig_bak = ge.preserve_original_bundle(self.data_root, PET_PKG, vb.fhash, dp)
            with open(dp, "rb") as f:
                cur_bytes = f.read()
            meta = self._read_first_videoclip_meta(dp)
            if not meta or not meta.get("clip_name"):
                raise SkinEngineError(f"视频包 {vb.name} 中未找到 VideoClip 对象")
            clip_name = meta["clip_name"]

            new_bytes = lhs.patch_videoclips_in_bundle(cur_bytes, {clip_name: mp4_bytes})
            fhash, fcrc, fsize, _ = self._write_cache_bundle(pet_cdir, new_bytes)

            self._snapshot_manifest(f"pet_video_{pid_s}", pet_mp, pet_hp)
            new_pet_raw = ym.patch_manifest_bytes(pet_raw, [(vb, fhash, fcrc, fsize)])
            ge.atomic_write_bytes(pet_mp, new_pet_raw)
            ge.atomic_write_bytes(pet_hp, ym.compute_md5(new_pet_raw).encode("ascii"))

            records = self.load_active_swaps()
            self._upsert_swap_record(
                records,
                version=pet_ver,
                package=PET_PKG,
                target_pid=pid_s,
                skin_pid=os.path.basename(mp4_path),
                bundle=vb,
                orig_backup_path=orig_bak,
                kind="pet_video",
                new_fhash=fhash,
                extra={
                    "mp4_path": os.path.abspath(mp4_path),
                    "clip_name": clip_name,
                    "video_kind": vkind,
                },
            )
            self.save_active_swaps(records)
            log(f"[演出视频替换] 精灵 #{pid_s} ({vb.name}/{clip_name}) <- {os.path.basename(mp4_path)} ({len(mp4_bytes)//1024} KB)")
            return {
                "target_pid": pid_s,
                "bundle_name": vb.name,
                "clip_name": clip_name,
                "new_hash": fhash,
                "new_size": fsize,
            }

    def set_pet_video_speed(
        self,
        game_root: str,
        pid: str,
        speed: float,
        *,
        sync_timeline: bool = True,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Losslessly adjust playback speed of a pet's skill/entrance video (+ optional SkillTimeline sync).

        Always computes from the preserved official original backup so repeated changes
        (e.g. 3x -> 2x) never drift or stack rounding errors.
        """
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            pid_s = _clean_pid(pid)
            spd = round(float(speed), 3)
            if spd < 0.25 or spd > 10.0:
                raise SkinEngineError(f"倍速范围须在 0.25x ~ 10x 之间，收到: {spd}")
            if abs(spd - 1.0) < 1e-3:
                self.restore_pet_video(norm, pid_s, log=log)
                return {"target_pid": pid_s, "speed": 1.0, "restored": True}

            pet_ver, pet_mp, pet_hp, pet_raw, pet_m = ym.load_package_manifest(norm, PET_PKG)
            _, pet_cdir = ym.package_dirs(norm, PET_PKG)
            vhit = find_pet_video_bundle(pet_m, pid_s)
            if not vhit:
                raise SkinEngineError(f"精灵 #{pid_s} 没有配套的技能演出视频包")
            vb, vkind = vhit
            _, dp, _ = ym.bundle_cache_paths(pet_cdir, vb.fhash)
            if not os.path.isfile(dp):
                raise SkinEngineError(f"本地未缓存精灵 #{pid_s} 的视频包：{vb.name}")

            # Always base off official original backup!
            records = self.load_active_swaps()
            existing_vid_rec = next(
                (r for r in records if r.get("package") == PET_PKG and r.get("bundle_name") == vb.name and r.get("kind") == "pet_video"),
                None,
            )
            if existing_vid_rec:
                orig_bak = os.path.join(self.data_root, "backup", existing_vid_rec["orig_bundle"])
                if not os.path.isfile(orig_bak):
                    orig_bak = ge.original_bundle_backup_path(self.data_root, PET_PKG, existing_vid_rec["orig_fhash"])
            else:
                orig_bak = ge.preserve_original_bundle(self.data_root, PET_PKG, vb.fhash, dp)

            with open(orig_bak if os.path.isfile(orig_bak) else dp, "rb") as f:
                orig_bundle_bytes = f.read()

            env = UnityPy.load(orig_bundle_bytes)
            res_key = next((k for k in env.file.files if k.endswith(".resource")), None)
            if not res_key:
                raise SkinEngineError(f"视频包 {vb.name} 缺少 .resource 流文件")
            old_res_obj = env.file.files[res_key]
            old_res = bytes(old_res_obj.bytes)
            new_res = bytearray()
            clip_name = ""
            new_dur = 0.0
            audio_muted_any = False

            for obj in env.objects:
                if obj.type.name != "VideoClip":
                    continue
                tt = obj.read_typetree()
                nm = str(tt.get("m_Name", ""))
                er = tt.get("m_ExternalResources") or {}
                off = int(er.get("m_Offset", 0))
                sz = int(er.get("m_Size", 0))
                chunk = old_res[off : off + sz]
                new_off = len(new_res)
                if sz > 0 and b"ftyp" in chunk[:32]:
                    patched_mp4, muted = patch_mp4_playback_speed(chunk, spd)
                    new_res.extend(patched_mp4)
                    er["m_Offset"] = new_off
                    er["m_Size"] = len(patched_mp4)
                    tt["m_ExternalResources"] = er
                    orig_fps = float(tt.get("m_FrameRate") or 30.0)
                    new_fps = orig_fps * spd
                    tt["m_FrameRate"] = new_fps
                    fc = int(tt.get("m_FrameCount") or 0)
                    if fc > 0 and new_fps > 0:
                        new_dur = round(fc / new_fps, 2)
                    if muted:
                        tt["m_AudioChannelCount"] = []
                        tt["m_AudioSampleRate"] = []
                        tt["m_AudioLanguage"] = []
                        audio_muted_any = True
                    obj.save_typetree(tt)
                    if not clip_name:
                        clip_name = nm
                else:
                    new_res.extend(chunk)
                    er["m_Offset"] = new_off
                    er["m_Size"] = len(chunk)
                    tt["m_ExternalResources"] = er
                    obj.save_typetree(tt)

            new_reader = EndianBinaryReader(bytes(new_res))
            new_reader.flags = getattr(old_res_obj, "flags", 0)
            env.file.files[res_key] = new_reader
            new_bytes = bytes(env.file.save(packer="lz4"))
            fhash, fcrc, fsize, _ = self._write_cache_bundle(pet_cdir, new_bytes)

            self._snapshot_manifest(f"pet_vspeed_{pid_s}", pet_mp, pet_hp)
            new_pet_raw = ym.patch_manifest_bytes(pet_raw, [(vb, fhash, fcrc, fsize)])
            ge.atomic_write_bytes(pet_mp, new_pet_raw)
            ge.atomic_write_bytes(pet_hp, ym.compute_md5(new_pet_raw).encode("ascii"))

            speed_lbl = f"倍速 {spd:g}x"
            self._upsert_swap_record(
                records,
                version=pet_ver,
                package=PET_PKG,
                target_pid=pid_s,
                skin_pid=speed_lbl,
                bundle=vb,
                orig_backup_path=orig_bak,
                kind="pet_video",
                new_fhash=fhash,
                extra={
                    "speed": spd,
                    "sync_timeline": bool(sync_timeline),
                    "clip_name": clip_name,
                    "video_kind": vkind,
                    "audio_muted": audio_muted_any,
                },
            )

            # Optional SkillTimeline acceleration inside DefaultPackage
            tl_patched = 0
            tl_bname = f"skilltimeline_timelines_{pid_s}"
            if sync_timeline:
                try:
                    def_ver, def_mp, def_hp, def_raw, def_m = ym.load_package_manifest(norm, HEAD_PKG)
                    _, def_cdir = ym.package_dirs(norm, HEAD_PKG)
                    tl_b = def_m.bundle_by_name.get(tl_bname)
                    if tl_b:
                        _, tl_dp, _ = ym.bundle_cache_paths(def_cdir, tl_b.fhash)
                        if os.path.isfile(tl_dp):
                            ex_tl_rec = next(
                                (r for r in records if r.get("package") == HEAD_PKG and r.get("bundle_name") == tl_bname and r.get("kind") == "pet_video"),
                                None,
                            )
                            if ex_tl_rec:
                                tl_orig_bak = os.path.join(self.data_root, "backup", ex_tl_rec["orig_bundle"])
                                if not os.path.isfile(tl_orig_bak):
                                    tl_orig_bak = ge.original_bundle_backup_path(self.data_root, HEAD_PKG, ex_tl_rec["orig_fhash"])
                            else:
                                tl_orig_bak = ge.preserve_original_bundle(self.data_root, HEAD_PKG, tl_b.fhash, tl_dp)
                            with open(tl_orig_bak if os.path.isfile(tl_orig_bak) else tl_dp, "rb") as f:
                                tl_orig_bytes = f.read()
                            new_tl_bytes, tl_patched = patch_skilltimeline_speed_bytes(tl_orig_bytes, spd)
                            if tl_patched > 0:
                                th, tc, tsz, _ = self._write_cache_bundle(def_cdir, new_tl_bytes)
                                self._snapshot_manifest(f"pet_tlspeed_{pid_s}", def_mp, def_hp)
                                new_def_raw = ym.patch_manifest_bytes(def_raw, [(tl_b, th, tc, tsz)])
                                ge.atomic_write_bytes(def_mp, new_def_raw)
                                ge.atomic_write_bytes(def_hp, ym.compute_md5(new_def_raw).encode("ascii"))
                                self._upsert_swap_record(
                                    records,
                                    version=def_ver,
                                    package=HEAD_PKG,
                                    target_pid=pid_s,
                                    skin_pid=speed_lbl,
                                    bundle=tl_b,
                                    orig_backup_path=tl_orig_bak,
                                    kind="pet_video",
                                    new_fhash=th,
                                    extra={
                                        "speed": spd,
                                        "sync_timeline": True,
                                        "tl_patched": tl_patched,
                                    },
                                )
                except Exception as e:
                    log(f"[时间轴加速] 跳过精灵 #{pid_s} 时间轴同步：{e}")

            self.save_active_swaps(records)
            log(
                f"[演出倍速] 精灵 #{pid_s} -> {spd:g}x（新时长约 {new_dur}s"
                f"{'，已静音防错位' if audio_muted_any else ''}"
                f"{f'，已同步加速 {tl_patched} 条 SkillTimeline' if tl_patched else ''}）"
            )
            return {
                "target_pid": pid_s,
                "speed": spd,
                "duration_sec": new_dur,
                "audio_muted": audio_muted_any,
                "tl_patched": tl_patched,
                "new_hash": fhash,
            }

    def set_all_pet_videos_speed(
        self,
        game_root: str,
        speed: float,
        *,
        sync_timeline: bool = True,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        norm = self._ensure_game_writable(game_root)
        items = self.list_all_pet_videos(norm)
        results = []
        for it in items:
            if not it.get("cached"):
                continue
            r = self.set_pet_video_speed(norm, it["pid"], speed, sync_timeline=sync_timeline, log=log)
            results.append(r)
        return {"count": len(results), "speed": float(speed), "items": results}

    def restore_pet_video(self, game_root: str, pid: str, log: LogFn = print) -> Dict[str, Any]:
        """Restore only the pet_video active records (PetAnimPackage + optional DefaultPackage timeline) for target pid."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            pid_s = _clean_pid(pid)
            records = self.load_active_swaps()
            target_recs = [
                r for r in records if str(r.get("target_pid")) == pid_s and r.get("kind") == "pet_video"
            ]
            if not target_recs:
                log(f"未找到精灵 #{pid_s} 的演出视频替换记录。")
                return {"restored": 0, "remaining_records": len(records)}
            keep_recs = [
                r for r in records if not (str(r.get("target_pid")) == pid_s and r.get("kind") == "pet_video")
            ]
            by_pkg: Dict[str, List[Dict[str, Any]]] = {}
            for r in target_recs:
                by_pkg.setdefault(r["package"], []).append(r)
            total_restored = 0
            for pkg, pkg_recs in by_pkg.items():
                ver, mp, hp, raw, manifest = ym.load_package_manifest(norm, pkg)
                _, cdir = ym.package_dirs(norm, pkg)
                updates: Dict[str, Tuple[ym.BundleRecord, str, str, int]] = {}
                for r in pkg_recs:
                    bname = r["bundle_name"]
                    cur_bundle = manifest.bundle_by_name.get(bname)
                    if cur_bundle is None:
                        continue
                    orig_fhash = r["orig_fhash"]
                    orig_fcrc = r["orig_fcrc"]
                    orig_fsize = int(r["orig_fsize"])
                    bdir, dpath, ipath = ym.bundle_cache_paths(cdir, orig_fhash)
                    need_copy = True
                    if os.path.isfile(dpath) and os.path.getsize(dpath) == orig_fsize:
                        with open(dpath, "rb") as f:
                            if ym.compute_md5(f.read()) == orig_fhash:
                                need_copy = False
                    if need_copy:
                        bak_abs = os.path.join(self.data_root, "backup", r["orig_bundle"])
                        if not os.path.isfile(bak_abs):
                            bak_abs = ge.original_bundle_backup_path(self.data_root, pkg, orig_fhash)
                        if os.path.isfile(bak_abs):
                            os.makedirs(bdir, exist_ok=True)
                            ge.atomic_copy_file(bak_abs, dpath)
                            ge.atomic_write_bytes(ipath, ym.build_cache_info_bytes(orig_fcrc, orig_fsize))
                    elif not os.path.isfile(ipath):
                        ge.atomic_write_bytes(ipath, ym.build_cache_info_bytes(orig_fcrc, orig_fsize))
                    updates[bname] = (cur_bundle, orig_fhash, orig_fcrc, orig_fsize)
                    log(f"[演出视频还原] 已还原精灵 #{pid_s} [{pkg}] ({bname} -> {orig_fhash[:12]})")
                if updates:
                    new_raw = ym.patch_manifest_bytes(raw, list(updates.values()))
                    ge.atomic_write_bytes(mp, new_raw)
                    ge.atomic_write_bytes(hp, ym.compute_md5(new_raw).encode("ascii"))
                    total_restored += len(updates)
            self.save_active_swaps(keep_recs)
            return {"restored": total_restored, "remaining_records": len(keep_recs)}

    # ------------------------------------------------------------------
    # 3. Custom Mod Workshop: Install ANY custom .bundle (NO SHA256 whitelist!)
    # ------------------------------------------------------------------
    def install_custom_bundle(
        self,
        game_root: str,
        target_pid: str,
        bundle_path: str,
        *,
        custom_head_png: Optional[bytes] = None,
        source_label: str = "",
        apply_embedded_skill_voice: bool = False,
        skill_voice_skill_id: Optional[int] = None,
        skill_voice_action: str = "",
        skill_voice_speed_guard: float = 2.0,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Install ANY custom UnityFS .bundle onto target_pid with automatic container retargeting."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            pid_s = _clean_pid(target_pid)
            if not os.path.isfile(bundle_path):
                raise SkinEngineError(f"自定义模型文件不存在: {bundle_path}")

            with open(bundle_path, "rb") as f:
                src_bytes = f.read()

            if not src_bytes.startswith(b"UnityFS"):
                raise SkinEngineError("该文件不是有效的 UnityFS AssetBundle（文件头不是 UnityFS）")

            pet_ver, pet_mp, pet_hp, pet_raw, pet_m = ym.load_package_manifest(norm, PET_PKG)
            _, pet_cdir = ym.package_dirs(norm, PET_PKG)
            hit = pet_m.find_asset(PET_PREFAB_FMT % pid_s)
            if not hit:
                raise SkinEngineError(f"PetAnimPackage 清单中未找到目标精灵 #{pid_s}")
            _, t_bundle = hit
            _, t_dpath, _ = ym.bundle_cache_paths(pet_cdir, t_bundle.fhash)
            if os.path.isfile(t_dpath):
                orig_bak = ge.preserve_original_bundle(self.data_root, PET_PKG, t_bundle.fhash, t_dpath)
            else:
                orig_bak = ge.original_bundle_backup_path(self.data_root, PET_PKG, t_bundle.fhash)

            label = source_label.strip() or os.path.basename(bundle_path)
            log(f"[自制导入] 目标 #{pid_s} ({t_bundle.name}) <- {label} ({len(src_bytes):,} B)")

            new_bytes = self.retarget_pet_bundle_bytes(
                src_bytes,
                target_pid=pid_s,
                target_bundle_name=t_bundle.name,
                source_prefab_path=None,
            )
            # Dynamically bind any carried `moves_*` / `sa5` exclusive ultimate sequence onto the ACTUAL target
            # pet (or owning monster when target is a skin/transformed skin) at install time!
            try:
                sk_info = sfx.list_pet_skills(norm, pid_s)
                fifth_ids = sk_info.get("fifth_skill_ids") or []
                if fifth_ids:
                    new_bytes, inherited = sfx.rewrite_pet_bundle_inherit_moves(new_bytes, int(fifth_ids[0]))
                    if inherited:
                        log(f"[专属大招动态绑定] 已根据目标 #{pid_s} 真实第五技能自动绑定: {', '.join(inherited)}")
            except Exception:
                pass
            fhash, fcrc, fsize, _ = self._write_cache_bundle(pet_cdir, new_bytes)

            self._snapshot_manifest(f"custom_bundle_{pid_s}", pet_mp, pet_hp)
            new_pet_raw = ym.patch_manifest_bytes(pet_raw, [(t_bundle, fhash, fcrc, fsize)])
            ge.atomic_write_bytes(pet_mp, new_pet_raw)
            ge.atomic_write_bytes(pet_hp, ym.compute_md5(new_pet_raw).encode("ascii"))

            records = self.load_active_swaps()
            self._upsert_swap_record(
                records,
                version=pet_ver,
                package=PET_PKG,
                target_pid=pid_s,
                skin_pid=f"bundle:{label}",
                bundle=t_bundle,
                orig_backup_path=orig_bak,
                kind="custom_bundle",
                new_fhash=fhash,
                extra={"source_path": os.path.abspath(bundle_path)},
            )
            self.save_active_swaps(records)

            head_done = False
            if custom_head_png:
                self.install_custom_head(norm, pid_s, custom_head_png, log=log)
                head_done = True

            # Optional: if this compiled SWF bundle has sidecar embedded skill voices (e.g. chongsheng_ziyi),
            # bind ALL available attack / sa / cp voices across target_pid's exclusive skills simultaneously!
            skill_voice_res = None
            if apply_embedded_skill_voice:
                try:
                    stem = os.path.splitext(os.path.basename(bundle_path))[0]
                    meta_fp = os.path.join(os.path.dirname(bundle_path), f"{stem}.meta.json")
                    meta = ge.read_json(meta_fp, {}) if os.path.isfile(meta_fp) else {}
                    ev = (meta.get("embedded_voices") or {}) if isinstance(meta, dict) else {}
                    aud_dir = os.path.join(os.path.dirname(bundle_path), str(meta.get("audio_dir") or ""))
                    if skill_voice_skill_id and skill_voice_action and skill_voice_action in ev:
                        wav_fp = os.path.join(aud_dir, ev[skill_voice_action].get("wav_filename") or "")
                        if os.path.isfile(wav_fp):
                            skill_voice_res = sfx.install_pet_voice_pack(
                                norm,
                                self.data_root,
                                pid_s,
                                skill_id=int(skill_voice_skill_id),
                                skill_audio_path=wav_fp,
                                speed_guard=float(skill_voice_speed_guard or 2.0),
                                log=log,
                            )
                    else:
                        cat_map: Dict[str, str] = {}
                        for act_k in ("attack", "sa", "cp"):
                            if act_k in ev:
                                wfn = ev[act_k].get("wav_filename") or ""
                                wfp = os.path.join(aud_dir, wfn) if wfn else ""
                                if wfp and os.path.isfile(wfp):
                                    cat_map[act_k] = wfp
                        if cat_map:
                            skill_voice_res = sfx.install_pet_multi_skill_voices(
                                norm,
                                self.data_root,
                                pid_s,
                                category_audio_paths=cat_map,
                                speed_guard=float(skill_voice_speed_guard or 2.0),
                                log=log,
                            )
                except Exception as exc:
                    log(f"[内置技能语音] 绑定技能语音时跳过: {exc}")

            self.record_plan_entry(
                {
                    "kind": "custom_bundle",
                    "target_pid": pid_s,
                    "bundle_path": os.path.abspath(bundle_path),
                    "source_label": label,
                }
            )
            log(f"[自制导入] 成功写入 {fhash[:12]} ({fsize:,} B)，已纳入一键还原")
            return {
                "target_pid": pid_s,
                "skill_voice": skill_voice_res,
                "source_label": label,
                "new_model_hash": fhash,
                "new_model_size": fsize,
                "head_synced": head_done,
            }

    @staticmethod
    def _smart_crop_head_png(full_png_bytes: bytes, size: int = 200) -> bytes:
        from io import BytesIO
        from PIL import Image

        im = Image.open(BytesIO(full_png_bytes)).convert("RGBA")
        alpha = im.getchannel("A")
        bbox = alpha.point(lambda a: 255 if a > 12 else 0).getbbox()
        if bbox:
            x0, y0, x1, y1 = bbox
            bw = max(1, x1 - x0)
            bh = max(1, y1 - y0)
            side = int(max(bw, bh) * 0.78)
            side = max(32, min(side, min(im.width, im.height)))
            cx = (x0 + x1) // 2
            cy = int(y0 + bh * 0.36)
            left = max(0, min(im.width - side, cx - side // 2))
            top = max(0, min(im.height - side, cy - side // 2))
            im = im.crop((left, top, left + side, top + side))
        out = im.resize((size, size), Image.Resampling.LANCZOS)
        buf = BytesIO()
        out.save(buf, format="PNG")
        return buf.getvalue()

    def _save_custom_head_png(self, pid_s: str, png_bytes: bytes) -> str:
        """Persist 200x200 custom head PNG so weekly Friday updates can auto-reload it cleanly."""
        hdir = os.path.join(self.data_root, "backup", "custom_heads")
        os.makedirs(hdir, exist_ok=True)
        fp = os.path.join(hdir, f"head_{pid_s}.png")
        if os.path.isfile(fp):
            try:
                with open(fp, "rb") as _rf:
                    if _rf.read() == png_bytes:
                        return fp
            except OSError:
                pass
        ge.atomic_write_bytes(fp, png_bytes)
        return fp

    def _find_saved_custom_head_png(self, pid_s: str, head_rec: Optional[Dict[str, Any]] = None) -> Optional[str]:
        cand = str(((head_rec or {}).get("extra") or {}).get("custom_head_png") or "").strip()
        if cand and os.path.isfile(cand):
            return cand
        fallback = os.path.join(self.data_root, "backup", "custom_heads", f"head_{pid_s}.png")
        if os.path.isfile(fallback):
            return fallback
        return None

    def update_pet_head_only(
        self,
        game_root: str,
        target_pid: str,
        png_bytes: bytes,
        *,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Update ONLY DefaultPackage 200x200 head without touching PetAnimPackage or restoring anything."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            pid_s = _clean_pid(target_pid)
            head_ver, head_mp, head_hp, head_raw, head_m = ym.load_package_manifest(norm, HEAD_PKG)
            _, head_cdir = ym.package_dirs(norm, HEAD_PKG)
            hit = head_m.find_asset(hs.HEAD_ASSET_FMT % pid_s)
            if not hit:
                raise SkinEngineError(f"DefaultPackage 清单中未找到精灵 #{pid_s} 的头像槽位")
            _, h_bundle = hit
            h_dpath = self._ensure_bundle_cached(norm, HEAD_PKG, h_bundle, log=log)

            orig_bak = ge.preserve_original_bundle(self.data_root, HEAD_PKG, h_bundle.fhash, h_dpath)
            with open(h_dpath, "rb") as f:
                cur_bytes = f.read()

            new_head_bytes = hs.inject_png_into_head_bundle(cur_bytes, pid_s, png_bytes)
            fhash, fcrc, fsize, _ = self._write_cache_bundle(head_cdir, new_head_bytes)

            self._snapshot_manifest(f"update_head_{pid_s}", head_mp, head_hp)
            new_head_raw = ym.patch_manifest_bytes(head_raw, [(h_bundle, fhash, fcrc, fsize)])
            ge.atomic_write_bytes(head_mp, new_head_raw)
            ge.atomic_write_bytes(head_hp, ym.compute_md5(new_head_raw).encode("ascii"))

            records = self.load_active_swaps()
            existing = next(
                (r for r in records if str(r.get("target_pid")) == pid_s and r.get("kind") != "pet_video" and r.get("package") != HEAD_PKG),
                None,
            ) or next(
                (r for r in records if str(r.get("target_pid")) == pid_s and r.get("kind") != "pet_video"),
                None,
            )
            keep_kind = str(existing.get("kind") or "custom_head") if existing else "custom_head"
            keep_skin = str(existing.get("skin_pid") or "custom_png_head") if existing else "custom_png_head"
            head_png_fp = self._save_custom_head_png(pid_s, png_bytes)
            self._upsert_swap_record(
                records,
                version=head_ver,
                package=HEAD_PKG,
                target_pid=pid_s,
                skin_pid=keep_skin,
                bundle=h_bundle,
                orig_backup_path=orig_bak,
                kind=keep_kind,
                new_fhash=fhash,
                extra={"custom_head_png": head_png_fp},
            )
            self.save_active_swaps(records)
            log(f"[改头像] 已原地更新 #{pid_s} 头像（保留当前模型不变，{fsize:,} B）")
            return {"target_pid": pid_s, "new_head_hash": fhash, "new_head_size": fsize}

    def load_avatar_editor_sources(
        self,
        game_root: str,
        target_pid: str,
        *,
        skin_pid_hint: str = "",
        local_bundle_path: str = "",
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Return base64 PNG data URLs for both official head and 512px HD model render for QQ-style cropping."""
        import base64
        from io import BytesIO
        from . import anim_preview as _ap

        norm = ge.normalize_game_root(game_root)
        if not norm:
            raise SkinEngineError("游戏目录无效")
        t_pid = str(target_pid or "").strip().lstrip("#").strip()
        records = self.load_active_swaps()
        active_rec = next(
            (r for r in records if str(r.get("target_pid")) == t_pid and r.get("kind") != "pet_video" and r.get("package") == PET_PKG),
            None,
        ) or next(
            (r for r in records if str(r.get("target_pid")) == t_pid and r.get("kind") != "pet_video"),
            None,
        )
        res_bundle = str(local_bundle_path or "").strip()
        if not res_bundle and active_rec and active_rec.get("kind") == "custom_bundle":
            cand_bp = str((active_rec.get("extra") or {}).get("bundle_path") or "")
            if cand_bp and os.path.isfile(cand_bp):
                res_bundle = cand_bp
        res_skin = str(skin_pid_hint or "").strip().lstrip("#").strip()
        if not res_skin and active_rec and str(active_rec.get("skin_pid") or "").isdigit():
            res_skin = str(active_rec.get("skin_pid"))
        src_pid = res_skin or t_pid

        official_data_url = ""
        official_label = ""
        model_data_url = ""
        model_label = ""

        real_id_map = self._resolve_monster_real_id_map(norm)
        _, _, _, _, head_m = ym.load_package_manifest(norm, HEAD_PKG)
        _, head_cdir = ym.package_dirs(norm, HEAD_PKG)

        # 1) Official head PNG (auto-pulls from CDN if missing)
        if src_pid and src_pid.isdigit():
            s_int = int(src_pid)
            eff_pid = str(real_id_map.get(src_pid) or src_pid)
            cands: List[str] = []
            for c in (
                src_pid,
                eff_pid,
                str(s_int + 10000) if 5001 <= s_int <= 9999 else "",
                src_pid[1:] if len(src_pid) == 8 and src_pid.startswith("1140") else "",
                str(s_int - 290_000_000) if 290_000_000 <= s_int < 300_000_000 else "",
            ):
                if c and c not in cands:
                    cands.append(c)
            for cand in cands:
                hh = head_m.find_asset(hs.HEAD_ASSET_FMT % cand)
                if not hh:
                    continue
                _, hb = hh
                try:
                    dp = self._ensure_bundle_cached(norm, HEAD_PKG, hb, log=log)
                    raw_b: Optional[bytes] = None
                    src_rec = next(
                        (r for r in records if r.get("package") == HEAD_PKG and str(r.get("target_pid")) == cand),
                        None,
                    )
                    if src_rec:
                        hbak_rel = src_rec.get("orig_bundle") or ""
                        hbak_abs = os.path.join(self.data_root, "backup", hbak_rel) if hbak_rel else ""
                        if hbak_abs and os.path.isfile(hbak_abs):
                            with open(hbak_abs, "rb") as f:
                                raw_b = f.read()
                    if raw_b is None:
                        # Check if local head bundle was orphaned/modified without a swap record; if so, prefer true official CDN head
                        try:
                            head_ver, _, _, _, _ = ym.load_package_manifest(norm, HEAD_PKG)
                            raw_b = self._fetch_pristine_head_bundle_bytes(
                                norm, head_ver, hb.name, current_fhash=hb.fhash, fallback_path=dp, log=log
                            )
                        except Exception:
                            with open(dp, "rb") as f:
                                raw_b = f.read()
                    env = UnityPy.load(raw_b)
                    for obj in env.objects:
                        if obj.type.name == "Texture2D":
                            d = obj.read()
                            if str(d.m_Name).lower() == cand.lower():
                                buf = BytesIO()
                                d.image.convert("RGBA").save(buf, format="PNG")
                                official_data_url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
                                official_label = f"#{cand} 官方头像"
                                break
                    if official_data_url:
                        break
                except Exception:
                    continue

        # 2) High-res 512px model render (from local SWF .bundle or PetAnimPackage)
        if res_bundle and os.path.isfile(res_bundle):
            try:
                from PIL import Image

                # Check if sibling _head.png or render frame 0 from bundle directly
                anim_d = _ap.extract_bundle_animation_data(res_bundle, game_root=norm)
                atlas_bytes = _ap.render_bundle_atlas_png_bytes(res_bundle)
                seqs = anim_d.get("sequences") or []
                if seqs and atlas_bytes:
                    atlas_im = Image.open(BytesIO(atlas_bytes)).convert("RGBA")
                    from . import swf_vector_compiler as _svc

                    if hasattr(_svc, "render_frame_with_canvas_math"):
                        rendered = _svc.render_frame_with_canvas_math(
                            atlas_im, seqs[0]["frames"][0], anim_d.get("bounds"), size=512
                        )
                        buf = BytesIO()
                        rendered.save(buf, format="PNG")
                        model_data_url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
                        model_label = os.path.splitext(os.path.basename(res_bundle))[0]
            except Exception:
                pass
            if not model_data_url:
                # Fallback to compiled _head.png next to bundle
                stem = os.path.splitext(res_bundle)[0]
                hfp = stem + "_head.png"
                if os.path.isfile(hfp):
                    with open(hfp, "rb") as f:
                        model_data_url = "data:image/png;base64," + base64.b64encode(f.read()).decode("ascii")
                        model_label = os.path.basename(stem)

        if not model_data_url and src_pid and src_pid.isdigit():
            eff_model = src_pid
            _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
            if not pet_m.find_asset(PET_PREFAB_FMT % eff_model):
                rid = real_id_map.get(src_pid)
                if rid and pet_m.find_asset(PET_PREFAB_FMT % str(rid)):
                    eff_model = str(rid)
            try:
                hit = pet_m.find_asset(PET_PREFAB_FMT % eff_model)
                if hit:
                    self._ensure_bundle_cached(norm, PET_PKG, hit[1], log=log)
                png = _ap.render_pet_thumbnail_png(norm, eff_model, size=512)
                if png:
                    model_data_url = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
                    model_label = f"#{eff_model} 实机模型"
            except Exception:
                pass

        return {
            "official_head": official_data_url,
            "official_label": official_label,
            "model_full": model_data_url,
            "model_label": model_label,
        }

    # ------------------------------------------------------------------
    # 4. Custom Mod Workshop: Inject arbitrary PNG head
    # ------------------------------------------------------------------
    def install_custom_head(
        self,
        game_root: str,
        target_pid: str,
        png_bytes: bytes,
        *,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Inject any PNG image as 200x200 RGBA32 into DefaultPackage head bundle."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            pid_s = _clean_pid(target_pid)
            head_ver, head_mp, head_hp, head_raw, head_m = ym.load_package_manifest(norm, HEAD_PKG)
            _, head_cdir = ym.package_dirs(norm, HEAD_PKG)
            hit = head_m.find_asset(hs.HEAD_ASSET_FMT % pid_s)
            if not hit:
                raise SkinEngineError(f"DefaultPackage 清单中未找到精灵 #{pid_s} 的头像")
            _, h_bundle = hit
            _, h_dpath, _ = ym.bundle_cache_paths(head_cdir, h_bundle.fhash)
            if not os.path.isfile(h_dpath):
                raise SkinEngineError(f"本地未缓存头像包 {h_bundle.name}")

            orig_bak = ge.preserve_original_bundle(self.data_root, HEAD_PKG, h_bundle.fhash, h_dpath)
            with open(h_dpath, "rb") as f:
                orig_bytes = f.read()

            new_head_bytes = hs.inject_png_into_head_bundle(orig_bytes, pid_s, png_bytes)
            fhash, fcrc, fsize, _ = self._write_cache_bundle(head_cdir, new_head_bytes)

            self._snapshot_manifest(f"custom_head_{pid_s}", head_mp, head_hp)
            new_head_raw = ym.patch_manifest_bytes(head_raw, [(h_bundle, fhash, fcrc, fsize)])
            ge.atomic_write_bytes(head_mp, new_head_raw)
            ge.atomic_write_bytes(head_hp, ym.compute_md5(new_head_raw).encode("ascii"))

            head_png_fp = self._save_custom_head_png(pid_s, png_bytes)
            records = self.load_active_swaps()
            self._upsert_swap_record(
                records,
                version=head_ver,
                package=HEAD_PKG,
                target_pid=pid_s,
                skin_pid="custom_png_head",
                bundle=h_bundle,
                orig_backup_path=orig_bak,
                kind="custom_head",
                new_fhash=fhash,
                extra={"custom_head_png": head_png_fp},
            )
            self.save_active_swaps(records)
            log(f"[头像注入] 精灵 #{pid_s} 自定义 200x200 头像已写入 ({fsize:,} B)")
            return {"target_pid": pid_s, "new_head_hash": fhash, "new_head_size": fsize}

    # ------------------------------------------------------------------
    # 5. Special Call Swap (ConfigPackage monsters.bytes + pet_skin_poly)
    # ------------------------------------------------------------------
    def install_special_call(
        self,
        game_root: str,
        target_pid: str,
        real_id: str,
        transform_id: Optional[str] = None,
        *,
        extra_monster_ids: Optional[List[str]] = None,
        poly_updates: Optional[Dict[int, str]] = None,
        head_pairs: Optional[List[Tuple[str, str]]] = None,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Modify ConfigPackage monsters.bytes (RealId/Transform) & pet_skin_poly + optional heads."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            t_pid = int(_clean_pid(target_pid, "目标精灵序号"))
            r_id = int(_clean_pid(real_id, "借用本体模型序号"))
            tr_id = int(_clean_pid(transform_id, "借用变形模型序号")) if transform_id else None

            cfg_ver, cfg_mp, cfg_hp, cfg_raw, cfg_m = ym.load_package_manifest(norm, CONFIG_PKG)
            _, cfg_cdir = ym.package_dirs(norm, CONFIG_PKG)
            cfg_hit = cfg_m.find_asset(CONFIG_MONSTERS_ASSET)
            if not cfg_hit:
                raise SkinEngineError("ConfigPackage 中未找到 monsters.bytes")
            _, cfg_bundle = cfg_hit
            _, cfg_dpath, _ = ym.bundle_cache_paths(cfg_cdir, cfg_bundle.fhash)
            if not os.path.isfile(cfg_dpath):
                raise SkinEngineError("本地缺少 ConfigPackage 缓存文件")

            orig_cfg_bak = ge.preserve_original_bundle(self.data_root, CONFIG_PKG, cfg_bundle.fhash, cfg_dpath)
            with open(cfg_dpath, "rb") as f:
                cfg_env = UnityPy.load(f.read())

            monster_edits: Dict[int, Dict[str, int]] = {t_pid: {"real_id": r_id}}
            if tr_id is not None:
                monster_edits[t_pid]["transform"] = tr_id
            for eid in extra_monster_ids or []:
                eid_int = int(_clean_pid(eid))
                monster_edits[eid_int] = {"real_id": r_id}
                if tr_id is not None:
                    monster_edits[eid_int]["transform"] = tr_id

            patched_m = False
            patched_p = False
            for obj in cfg_env.objects:
                if obj.type.name != "TextAsset":
                    continue
                d = obj.read()
                if d.m_Name == "monsters":
                    new_m_raw = ct.patch_monsters_textasset_raw(obj.get_raw_data(), monster_edits)
                    obj.set_raw_data(new_m_raw)
                    patched_m = True
                    log(f"[配置] monsters.bytes 已更新 {list(monster_edits.keys())} -> RealId={r_id}, Transform={tr_id}")
                elif d.m_Name == "pet_skin_poly" and poly_updates:
                    new_p_raw = ct.patch_poly_textasset_raw(obj.get_raw_data(), poly_updates)
                    obj.set_raw_data(new_p_raw)
                    patched_p = True
                    log(f"[配置] pet_skin_poly 已更新索引 {poly_updates}")

            if not patched_m:
                raise SkinEngineError("未在 ConfigPackage 中定位到 monsters TextAsset")

            new_cfg_bytes = bytes(cfg_env.file.save(packer="lz4"))
            ch, cc, csz, _ = self._write_cache_bundle(cfg_cdir, new_cfg_bytes)
            self._snapshot_manifest(f"special_call_{t_pid}", cfg_mp, cfg_hp)
            new_cfg_raw = ym.patch_manifest_bytes(cfg_raw, [(cfg_bundle, ch, cc, csz)])
            ge.atomic_write_bytes(cfg_mp, new_cfg_raw)
            ge.atomic_write_bytes(cfg_hp, ym.compute_md5(new_cfg_raw).encode("ascii"))

            records = self.load_active_swaps()
            self._upsert_swap_record(
                records,
                version=cfg_ver,
                package=CONFIG_PKG,
                target_pid=str(t_pid),
                skin_pid=str(r_id),
                bundle=cfg_bundle,
                orig_backup_path=orig_cfg_bak,
                kind="special_call",
                new_fhash=ch,
                extra={
                    "transform_id": int(tr_id) if tr_id is not None else 0,
                    "extra_monster_ids": [str(x) for x in (extra_monster_ids or [])],
                    "poly_updates": {str(k): str(v) for k, v in (poly_updates or {}).items()},
                    "head_pairs": [[str(a), str(b)] for a, b in (head_pairs or [])],
                },
            )

            # Single atomic DefaultPackage transaction: optional head pairs + SkillTimeline Effects routing aliases
            effect_aliases_added = 0
            head_ver, head_mp, head_hp, head_raw, head_m = ym.load_package_manifest(norm, HEAD_PKG)
            _, head_cdir = ym.package_dirs(norm, HEAD_PKG)
            head_live: Dict[str, bytes] = {}
            head_updates: Dict[str, Tuple[ym.BundleRecord, str, str, int]] = {}
            extra_effect_assets: List[ym.AssetRecord] = []

            if head_pairs:
                for h_target, h_src in head_pairs:
                    ht_s = _clean_pid(h_target)
                    hs_s = _clean_pid(h_src)
                    th_hit = head_m.find_asset(hs.HEAD_ASSET_FMT % ht_s)
                    sh_hit = head_m.find_asset(hs.HEAD_ASSET_FMT % hs_s)
                    if not (th_hit and sh_hit):
                        continue
                    _, th_b = th_hit
                    _, sh_b = sh_hit
                    try:
                        th_dp = self._ensure_bundle_cached(norm, HEAD_PKG, th_b, log=log)
                        sh_dp = self._ensure_bundle_cached(norm, HEAD_PKG, sh_b, log=log)
                    except Exception as hexc:
                        log(f"[头像] 跳过 #{ht_s} <- #{hs_s}：{hexc}")
                        continue
                    orig_hb = ge.preserve_original_bundle(self.data_root, HEAD_PKG, th_b.fhash, th_dp)
                    if th_b.name not in head_live:
                        with open(th_dp, "rb") as f:
                            head_live[th_b.name] = f.read()
                    with open(sh_dp, "rb") as f:
                        sb = f.read()
                    if sh_b.name == th_b.name:
                        sb = head_live[th_b.name]
                    head_live[th_b.name] = hs.swap_heads_in_bundle(head_live[th_b.name], {ht_s: (sb, hs_s)})
                    hh, hc, hsz, _ = self._write_cache_bundle(head_cdir, head_live[th_b.name])
                    head_updates[th_b.name] = (th_b, hh, hc, hsz)
                    self._upsert_swap_record(
                        records,
                        version=head_ver,
                        package=HEAD_PKG,
                        target_pid=ht_s,
                        skin_pid=hs_s,
                        bundle=th_b,
                        orig_backup_path=orig_hb,
                        kind="special_call",
                        new_fhash=hh,
                    )

            # Inject SkillTimeline Effects routing aliases when target lacks its own effects bundle
            src_eff_name = f"skilltimeline_effects_{r_id}"
            dst_eff_name = f"skilltimeline_effects_{t_pid}"
            src_eff_b = head_m.bundle_by_name.get(src_eff_name)
            if src_eff_b and head_m.bundle_by_name.get(dst_eff_name) is None:
                try:
                    src_eff_dp = self._ensure_bundle_cached(norm, HEAD_PKG, src_eff_b, log=log)
                except Exception:
                    src_eff_dp = ""
                if src_eff_dp and os.path.isfile(src_eff_dp):
                    orig_eff_bak = ge.preserve_original_bundle(
                        self.data_root, HEAD_PKG, src_eff_b.fhash, src_eff_dp
                    )
                    with open(src_eff_dp, "rb") as f:
                        cur_eff_bytes = f.read()
                    new_eff_bytes, added_cnt = add_skilltimeline_effect_aliases_in_bundle(
                        cur_eff_bytes, str(r_id), str(t_pid)
                    )
                    if added_cnt > 0:
                        eh, ec, esz, _ = self._write_cache_bundle(head_cdir, new_eff_bytes)
                        head_updates[src_eff_b.name] = (src_eff_b, eh, ec, esz)
                    else:
                        eh = src_eff_b.fhash

                    src_prefix_lower = f"assets/skilltimeline/effects/{r_id}/"
                    alias_paths: List[str] = []
                    matched_alias_paths: List[str] = []
                    for ar in head_m.asset_records:
                        if ar.bundle_id == src_eff_b.index and ar.asset_path.lower().startswith(src_prefix_lower):
                            fname = ar.asset_path.rsplit("/", 1)[1]
                            alias_path = f"Assets/SkillTimeline/Effects/{t_pid}/{fname}"
                            matched_alias_paths.append(alias_path)
                            if head_m.find_asset(alias_path) is None:
                                alias_paths.append(alias_path)
                                extra_effect_assets.append(
                                    ym.AssetRecord(
                                        address="",
                                        asset_path=alias_path,
                                        asset_guid="",
                                        bundle_id=src_eff_b.index,
                                        depend_ids=list(ar.depend_ids),
                                    )
                                )
                    if alias_paths:
                        # Only record aliases this software actually appended; never mark pre-existing
                        # official/third-party aliases as removable (restore() would otherwise delete them).
                        # Keep previously recorded aliases too, so an earlier partial run is still undone.
                        prev_alias_paths: List[str] = []
                        for old_r in records:
                            if (
                                old_r.get("version") == head_ver
                                and old_r.get("package") == HEAD_PKG
                                and old_r.get("bundle_name") == src_eff_b.name
                                and str(old_r.get("target_pid")) == str(t_pid)
                            ):
                                prev_alias_paths = [
                                    str(x)
                                    for x in ((old_r.get("extra") or {}).get("alias_asset_paths") or [])
                                ]
                                break
                        recorded_alias_paths = list(dict.fromkeys(prev_alias_paths + alias_paths))
                        self._upsert_swap_record(
                            records,
                            version=head_ver,
                            package=HEAD_PKG,
                            target_pid=str(t_pid),
                            skin_pid=str(r_id),
                            bundle=src_eff_b,
                            orig_backup_path=orig_eff_bak,
                            kind="special_call",
                            new_fhash=eh,
                            extra={"alias_asset_paths": recorded_alias_paths},
                        )
                        log(
                            f"[时间轴路由] 已为 #{t_pid} 新增 {len(alias_paths)} 条 SkillTimeline 演出入口"
                            f"（共匹配 {len(matched_alias_paths)} 条）-> {src_eff_b.name}"
                        )
                    effect_aliases_added = len(matched_alias_paths)

            if head_updates or extra_effect_assets:
                self._snapshot_manifest(f"special_head_{t_pid}", head_mp, head_hp)
                if extra_effect_assets:
                    new_hr = ym.rebuild_manifest_bytes(
                        head_m,
                        bundle_updates={
                            b.name: (nfh, nfc, nfs) for b, nfh, nfc, nfs in head_updates.values()
                        },
                        extra_assets=extra_effect_assets,
                    )
                else:
                    new_hr = ym.patch_manifest_bytes(head_raw, list(head_updates.values()))
                ge.atomic_write_bytes(head_mp, new_hr)
                ge.atomic_write_bytes(head_hp, ym.compute_md5(new_hr).encode("ascii"))
                if head_pairs:
                    log(f"[头像] 已同步 {len(head_pairs)} 项配套头像")

            self.save_active_swaps(records)
            return {
                "target_pid": str(t_pid),
                "real_id": str(r_id),
                "transform_id": str(tr_id) if tr_id is not None else "",
                "poly_patched": patched_p,
                "new_config_hash": ch,
                "effect_aliases": effect_aliases_added,
            }

    # ------------------------------------------------------------------
    # 6. Restore (single pet or all) with byte-exact verification
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Official CDN direct-first fetch & manual/auto pet bundle caching
    # ------------------------------------------------------------------
    def _http_get_official_bytes(self, url: str, timeout: float = 30.0) -> bytes:
        """Fetch bytes from official NewSeer CDN: retry direct CN connection first, then system proxy."""
        headers = {"User-Agent": "UnityPlayer/2021.3"}
        req = urllib.request.Request(url, headers=headers)
        direct_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        last_err: Optional[Exception] = None
        for opener in (direct_opener, direct_opener, urllib.request.build_opener()):
            try:
                with opener.open(req, timeout=timeout) as resp:
                    status = getattr(resp, "status", 200)
                    if status != 200:
                        raise SkinEngineError(f"官服 CDN 返回 HTTP {status}: {url}")
                    return resp.read()
            except Exception as exc:
                last_err = exc
        raise SkinEngineError(f"官服 CDN 下载失败 ({url}): {last_err}")

    def _download_official_bundle(
        self,
        game_root: str,
        pkg: str,
        bundle: ym.BundleRecord,
        *,
        log: LogFn = print,
    ) -> str:
        """Download an official uncached bundle, verify MD5, write cache + __info + backup."""
        url = f"{ge.OFFICIAL_CDN_ROOT}/{pkg}/{bundle.fhash}"
        data = self._http_get_official_bytes(url, timeout=60.0)
        actual_md5 = ym.compute_md5(data)
        if actual_md5.lower() != bundle.fhash.lower():
            raise SkinEngineError(
                f"官服 CDN 校验失败：{bundle.name} 期望 MD5 {bundle.fhash}，实际 {actual_md5}"
            )
        _, cdir = ym.package_dirs(game_root, pkg)
        bdir, dpath, ipath = ym.bundle_cache_paths(cdir, bundle.fhash)
        os.makedirs(bdir, exist_ok=True)
        ge.atomic_write_bytes(dpath, data)
        ge.atomic_write_bytes(ipath, ym.build_cache_info_bytes(bundle.fcrc, int(bundle.fsize)))
        ge.preserve_original_bundle(self.data_root, pkg, bundle.fhash, dpath)
        log(f"[云端拉取] 已从官服 CDN 下载 {pkg}/{bundle.name}（{len(data) / 1024:.0f} KB，MD5 校验通过）")
        return dpath

    def _ensure_bundle_cached(
        self,
        game_root: str,
        pkg: str,
        bundle: ym.BundleRecord,
        *,
        log: LogFn = print,
    ) -> str:
        _, cdir = ym.package_dirs(game_root, pkg)
        _, dpath, _ = ym.bundle_cache_paths(cdir, bundle.fhash)
        if os.path.isfile(dpath):
            return dpath
        return self._download_official_bundle(game_root, pkg, bundle, log=log)

    def _resolve_monster_real_id_map(self, game_root: str) -> Dict[str, Tuple[str, int]]:
        try:
            cat = self.get_monster_catalog(game_root)
            return {str(x["id"]): (str(x.get("name") or f"#{x['id']}"), int(x.get("real_id") or 0)) for x in cat}
        except Exception:
            return {}

    def cache_pets_from_cdn(
        self,
        game_root: str,
        raw_pids: Any,
        *,
        include_head: bool = True,
        include_skilltimeline: bool = True,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Manually download official bundle cache(s) for arbitrary pet IDs (incl. hidden/test IDs)."""
        norm = ge.normalize_game_root(game_root)
        if not norm:
            raise SkinEngineError(f"无效的游戏目录: {game_root}")

        if isinstance(raw_pids, (list, tuple, set)):
            tokens = [str(x).strip() for x in raw_pids]
        else:
            tokens = re.split(r"[\s,，;；/]+", str(raw_pids or "").strip())
        pids: List[str] = []
        for tok in tokens:
            if not tok:
                continue
            if not tok.isdigit():
                raise SkinEngineError(f"非法的精灵序号: {tok!r}（请输入纯数字，多个序号用逗号或空格分隔）")
            if tok not in pids:
                pids.append(tok)
        if not pids:
            raise SkinEngineError("请输入至少一个需要拉取缓存的精灵序号")

        _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
        _, pet_cdir = ym.package_dirs(norm, PET_PKG)
        _, _, _, _, head_m = ym.load_package_manifest(norm, HEAD_PKG)
        _, head_cdir = ym.package_dirs(norm, HEAD_PKG)
        real_id_map = self._resolve_monster_real_id_map(norm)

        downloaded: List[str] = []
        skipped: List[str] = []
        resolved: Dict[str, str] = {}
        not_found: List[str] = []
        not_found_reasons: Dict[str, str] = {}

        for pid in pids:
            eff_pid = pid
            hit = pet_m.find_asset(PET_PREFAB_FMT % eff_pid)
            if not hit and pid in real_id_map and real_id_map[pid][1] > 0:
                rid = str(real_id_map[pid][1])
                if pet_m.find_asset(PET_PREFAB_FMT % rid):
                    eff_pid = rid
                    resolved[pid] = rid
                    hit = pet_m.find_asset(PET_PREFAB_FMT % rid)
                    log(f"[模型解析] #{pid} ({real_id_map[pid][0]}) 复用本体 #{rid} 模型，改为拉取 #{rid}")

            matched_any = False
            candidate_pet_bundles: List[ym.BundleRecord] = []
            seen_bn: set[str] = set()
            if hit:
                candidate_pet_bundles.append(hit[1])
                seen_bn.add(hit[1].name)
                try:
                    rec = pet_m.find_asset_record(hit[0])
                    if rec:
                        for bid in rec.depend_ids:
                            dep_b = pet_m.bundles[bid] if 0 <= bid < len(pet_m.bundles) else None
                            if dep_b and "share_assets_swf" in dep_b.name.lower() and dep_b.name not in seen_bn:
                                candidate_pet_bundles.append(dep_b)
                                seen_bn.add(dep_b.name)
                except Exception:
                    pass
                for dep_nm in (f"petanimpackage_share_assets_swf_{eff_pid}.bundle", f"petanimpackage_share_assets_swf_{eff_pid}"):
                    dep_b = pet_m.bundle_by_name.get(dep_nm)
                    if dep_b and dep_b.name not in seen_bn:
                        candidate_pet_bundles.append(dep_b)
                        seen_bn.add(dep_b.name)

            if include_skilltimeline:
                for check_id in dict.fromkeys((pid, eff_pid)):
                    for prefix in (
                        "pskilltimeline_spines_",
                        "pskilltimeline_videos_",
                        "pgame_videos_",
                    ):
                        bn = f"{prefix}{check_id}"
                        b = pet_m.bundle_by_name.get(bn) or pet_m.bundle_by_name.get(f"{bn}.bundle")
                        if b and b.name not in seen_bn:
                            candidate_pet_bundles.append(b)
                            seen_bn.add(b.name)

            for b in candidate_pet_bundles:
                matched_any = True
                _, dp, _ = ym.bundle_cache_paths(pet_cdir, b.fhash)
                if os.path.isfile(dp):
                    skipped.append(f"{PET_PKG}/{b.name}")
                else:
                    self._download_official_bundle(norm, PET_PKG, b, log=log)
                    downloaded.append(f"{PET_PKG}/{b.name}")

            if include_head:
                seen_hbn: set[str] = set()
                for check_id in dict.fromkeys((pid, eff_pid)):
                    hh = head_m.find_asset(hs.HEAD_ASSET_FMT % check_id)
                    if hh and hh[1].name not in seen_hbn:
                        seen_hbn.add(hh[1].name)
                        matched_any = True
                        hb = hh[1]
                        _, hdp, _ = ym.bundle_cache_paths(head_cdir, hb.fhash)
                        if os.path.isfile(hdp):
                            skipped.append(f"{HEAD_PKG}/{hb.name}")
                        else:
                            self._download_official_bundle(norm, HEAD_PKG, hb, log=log)
                            downloaded.append(f"{HEAD_PKG}/{hb.name}")

            if not matched_any:
                not_found.append(pid)
                flypet_hit = bool(
                    head_m.find_asset(f"Assets/Art/Ui/assets/flypet/{pid}.png")
                    or head_m.find_asset(f"Assets/Art/Ui/assets/flyPetAni/{pid}/skeleton_Data.asset")
                )
                if flypet_hit:
                    not_found_reasons[pid] = "ui_flypet"
                    log(
                        f"[云端拉取] 跳过 #{pid}：该序号仅存在 UI 飞宠资源（DefaultPackage flypet/flyPetAni），"
                        f"不属于 PetAnimPackage 精灵战斗模型，无法按精灵模型拉取"
                    )
                elif pid in real_id_map:
                    not_found_reasons[pid] = "config_only"
                    log(
                        f"[云端拉取] 跳过 #{pid}（{real_id_map[pid][0]}）：monsters.bytes 有配置记录，"
                        f"但官方资源清单中没有任何模型/头像资源（不是网络问题，也不是空壳模型包）"
                    )
                else:
                    not_found_reasons[pid] = "unknown"
                    log(f"[云端拉取] 跳过 #{pid}：PetAnimPackage/DefaultPackage 清单中未找到任何资源")

        # Refresh local catalog so newly cached pets immediately light up as cached!
        try:
            self.get_monster_catalog(norm, force_refresh=True)
        except Exception:
            pass

        return {
            "pids": pids,
            "downloaded": downloaded,
            "skipped": skipped,
            "resolved": resolved,
            "not_found": not_found,
            "not_found_reasons": not_found_reasons,
        }

    def inspect_special_anim_cache_summary(self, game_root: str) -> Dict[str, Any]:
        """Count uncached playable special models (`is_special_model && has_anim`) & download bytes."""
        norm = ge.normalize_game_root(game_root)
        if not norm:
            return {"total": 0, "cached": 0, "count": 0, "pids": [], "bytes": 0}
        cat = self.get_monster_catalog(norm)
        _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
        _, pet_cdir = ym.package_dirs(norm, PET_PKG)
        sp_anim = [it for it in cat if it.get("is_special_model") and it.get("has_anim")]
        uncached_pids: List[str] = []
        total_bytes = 0
        cached_cnt = 0
        for it in sp_anim:
            if it.get("has_model") or it.get("model_kind") in ("skilltimeline", "real_id"):
                cached_cnt += 1
                continue
            pid_s = str(it["id"])
            uncached_pids.append(pid_s)
            hit = pet_m.find_asset(PET_PREFAB_FMT % pid_s)
            if not hit:
                continue
            pb = hit[1]
            _, dp, _ = ym.bundle_cache_paths(pet_cdir, pb.fhash)
            if not os.path.isfile(dp):
                total_bytes += int(pb.fsize)
            rec = pet_m.find_asset_record(hit[0])
            if rec:
                seen_dep: set[str] = set()
                for bid in rec.depend_ids:
                    if 0 <= bid < len(pet_m.bundles):
                        db = pet_m.bundles[bid]
                        if "share_assets_swf" in db.name.lower() and db.name not in seen_dep:
                            seen_dep.add(db.name)
                            _, ddp, _ = ym.bundle_cache_paths(pet_cdir, db.fhash)
                            if not os.path.isfile(ddp):
                                total_bytes += int(db.fsize)
        return {
            "total": len(sp_anim),
            "cached": cached_cnt,
            "count": len(uncached_pids),
            "pids": uncached_pids,
            "bytes": total_bytes,
        }

    def _fetch_official_manifest(self, package: str, version: str, timeout: float = 8.0) -> Optional[ym.ParsedManifest]:
        url = f"{ge.OFFICIAL_CDN_ROOT}/{package}/PackageManifest_{package}_{version}.bytes"
        raw = self._http_get_official_bytes(url, timeout=timeout)
        return ym.parse_manifest_bytes(raw)

    def _fetch_pristine_head_bundle_bytes(
        self,
        norm: str,
        head_ver: str,
        bundle_name: str,
        *,
        current_fhash: str = "",
        fallback_path: str = "",
        official_manifest: Optional[ym.ParsedManifest] = None,
        log: LogFn = print,
    ) -> bytes:
        """Obtain guaranteed official pristine bytes for a DefaultPackage pet_head_* bundle (backup/cache/official CDN)."""
        _, head_cdir = ym.package_dirs(norm, HEAD_PKG)
        off_m = official_manifest
        if off_m is None:
            try:
                off_m = self._fetch_official_manifest(HEAD_PKG, head_ver, timeout=6.0)
            except Exception:
                off_m = None
        off_b = off_m.bundle_by_name.get(bundle_name) if off_m else None
        if off_b is not None:
            # 1) Already matches official hash locally
            if current_fhash and current_fhash == off_b.fhash and fallback_path and os.path.isfile(fallback_path):
                with open(fallback_path, "rb") as f:
                    return f.read()
            # 2) Pristine backup matching official hash
            bak_p = ge.original_bundle_backup_path(self.data_root, HEAD_PKG, off_b.fhash)
            if os.path.isfile(bak_p) and os.path.getsize(bak_p) == off_b.fsize:
                with open(bak_p, "rb") as f:
                    b = f.read()
                if ym.compute_md5(b) == off_b.fhash:
                    return b
            # 3) Official hash already in game cache
            _, off_dp, _ = ym.bundle_cache_paths(head_cdir, off_b.fhash)
            if os.path.isfile(off_dp) and os.path.getsize(off_dp) == off_b.fsize:
                with open(off_dp, "rb") as f:
                    b = f.read()
                if ym.compute_md5(b) == off_b.fhash:
                    ge.preserve_original_bundle(self.data_root, HEAD_PKG, off_b.fhash, off_dp)
                    return b
            # 4) Pull genuine official bundle from server CDN
            dl_dp = self._download_official_bundle(norm, HEAD_PKG, off_b, log=log)
            ge.preserve_original_bundle(self.data_root, HEAD_PKG, off_b.fhash, dl_dp)
            with open(dl_dp, "rb") as f:
                return f.read()
        if fallback_path and os.path.isfile(fallback_path):
            with open(fallback_path, "rb") as f:
                return f.read()
        raise SkinEngineError(f"无法获取官服原版头像包 {bundle_name}")

    def restore_official_head_from_cdn(
        self,
        game_root: str,
        target_pid: str,
        *,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Surgically restore ANY single pet's 200x200 head to true official CDN state (works even for orphaned heads)."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            pid_s = _clean_pid(target_pid, "目标精灵序号")
            head_ver, head_mp, head_hp, head_raw, head_m = ym.load_package_manifest(norm, HEAD_PKG)
            _, head_cdir = ym.package_dirs(norm, HEAD_PKG)
            hit = head_m.find_asset(hs.HEAD_ASSET_FMT % pid_s)
            if not hit:
                raise SkinEngineError(f"DefaultPackage 清单中未找到精灵 #{pid_s} 的头像槽位")
            _, cur_bundle = hit

            off_m = self._fetch_official_manifest(HEAD_PKG, head_ver, timeout=8.0)
            if off_m is None or cur_bundle.name not in off_m.bundle_by_name:
                raise SkinEngineError(f"联网获取官服 DefaultPackage v{head_ver} 清单失败，请检查网络")
            off_b = off_m.bundle_by_name[cur_bundle.name]

            records = self.load_active_swaps()
            # Check if any OTHER active pet shares this 300-head bundle
            other_same_bundle = [
                r
                for r in records
                if r.get("package") == HEAD_PKG
                and r.get("bundle_name") == cur_bundle.name
                and str(r.get("target_pid")) != pid_s
            ]

            orig_bytes = self._fetch_pristine_head_bundle_bytes(
                norm, head_ver, cur_bundle.name, current_fhash=cur_bundle.fhash, official_manifest=off_m, log=log
            )

            if not other_same_bundle:
                # No other active head mods in this bundle -> restore the entire bundle cleanly to exact official hash!
                bdir, dpath, ipath = ym.bundle_cache_paths(head_cdir, off_b.fhash)
                os.makedirs(bdir, exist_ok=True)
                ge.atomic_write_bytes(dpath, orig_bytes)
                ge.atomic_write_bytes(ipath, ym.build_cache_info_bytes(off_b.fcrc, off_b.fsize))
                new_fhash, new_fcrc, new_fsize = off_b.fhash, off_b.fcrc, off_b.fsize
            else:
                # Surgically overwrite ONLY pid_s back to official 200x200 head while preserving other modded pets!
                cur_dp = self._ensure_bundle_cached(norm, HEAD_PKG, cur_bundle, log=log)
                with open(cur_dp, "rb") as f:
                    cur_bytes = f.read()
                patched = hs.swap_heads_in_bundle(cur_bytes, {pid_s: (orig_bytes, pid_s)})
                new_fhash, new_fcrc, new_fsize, _ = self._write_cache_bundle(head_cdir, patched)
                for r in other_same_bundle:
                    r["new_fhash"] = new_fhash
                    r["orig_fhash"] = off_b.fhash
                    r["orig_fcrc"] = off_b.fcrc
                    r["orig_fsize"] = int(off_b.fsize)

            self._snapshot_manifest(f"restore_official_head_{pid_s}", head_mp, head_hp)
            new_raw = ym.patch_manifest_bytes(head_raw, [(cur_bundle, new_fhash, new_fcrc, new_fsize)])
            ge.atomic_write_bytes(head_mp, new_raw)
            ge.atomic_write_bytes(head_hp, ym.compute_md5(new_raw).encode("ascii"))

            records = [
                r
                for r in records
                if not (r.get("package") == HEAD_PKG and r.get("bundle_name") == cur_bundle.name and str(r.get("target_pid")) == pid_s)
            ]
            self.save_active_swaps(records)
            log(f"[头像救援] 已从官服拉取纯净原版并将 #{pid_s} 精准还原为官方头像（保留其余换肤记录）！")
            return {"target_pid": pid_s, "bundle_name": cur_bundle.name, "new_fhash": new_fhash}

    def repair_all_head_bundles_from_cdn(
        self,
        game_root: str,
        *,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Scan every DefaultPackage pet_head_* bundle against official CDN manifest & restore all drifted/orphaned ones."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            head_ver, head_mp, head_hp, head_raw, head_m = ym.load_package_manifest(norm, HEAD_PKG)
            _, head_cdir = ym.package_dirs(norm, HEAD_PKG)
            off_m = self._fetch_official_manifest(HEAD_PKG, head_ver, timeout=8.0)
            if off_m is None:
                raise SkinEngineError(f"联网获取官服 DefaultPackage v{head_ver} 清单失败，请检查网络")

            updates: List[Tuple[ym.BundleRecord, str, str, int]] = []
            repaired_names: List[str] = []
            for b in head_m.bundles:
                if "pet_head" not in b.name.lower():
                    continue
                off_b = off_m.bundle_by_name.get(b.name)
                if not off_b or b.fhash == off_b.fhash:
                    continue
                orig_bytes = self._fetch_pristine_head_bundle_bytes(
                    norm, head_ver, b.name, current_fhash=b.fhash, official_manifest=off_m, log=log
                )
                bdir, dpath, ipath = ym.bundle_cache_paths(head_cdir, off_b.fhash)
                os.makedirs(bdir, exist_ok=True)
                ge.atomic_write_bytes(dpath, orig_bytes)
                ge.atomic_write_bytes(ipath, ym.build_cache_info_bytes(off_b.fcrc, off_b.fsize))
                updates.append((b, off_b.fhash, off_b.fcrc, off_b.fsize))
                repaired_names.append(b.name)
                log(f"[头像包修复] {b.name} 已强制恢复至官服原版 ({off_b.fhash[:12]})")

            if updates:
                self._snapshot_manifest("repair_all_heads", head_mp, head_hp)
                new_raw = ym.patch_manifest_bytes(head_raw, updates)
                ge.atomic_write_bytes(head_mp, new_raw)
                ge.atomic_write_bytes(head_hp, ym.compute_md5(new_raw).encode("ascii"))

            # Remove stale HEAD_PKG pet_head_* records since all pet head bundles are now official
            records = self.load_active_swaps()
            kept = [
                r
                for r in records
                if not (r.get("package") == HEAD_PKG and "pet_head" in str(r.get("bundle_name") or "").lower())
            ]
            if len(kept) != len(records):
                self.save_active_swaps(kept)

            log(f"[头像包修复] 完成！共修复 {len(repaired_names)} 个偏离官方的头像合包。")
            return {"repaired_count": len(repaired_names), "repaired_bundles": repaired_names}

    def restore(
        self,
        game_root: str,
        *,
        only_pid: Optional[str] = None,
        try_official_cdn: bool = True,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Restore modified bundles & manifests back to exact official original bytes."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            records = self.load_active_swaps()
            if not records:
                log("当前没有活跃的换肤记录，无需还原。")
                return {"restored_pets": 0, "remaining_records": 0}

            only_s = _clean_pid(only_pid) if only_pid else None
            if only_s:
                target_recs = [r for r in records if str(r.get("target_pid")) == only_s]
                keep_recs = [r for r in records if str(r.get("target_pid")) != only_s]
            else:
                target_recs = list(records)
                keep_recs = []

            if not target_recs:
                log(f"未找到精灵 #{only_s} 的活跃换肤记录。")
                return {"restored_pets": 0, "remaining_records": len(records)}

            # Group by package
            by_pkg: Dict[str, List[Dict[str, Any]]] = {}
            for r in target_recs:
                by_pkg.setdefault(r["package"], []).append(r)

            restored_pids: set[str] = set()
            still_kept: List[Dict[str, Any]] = list(keep_recs)

            for pkg, pkg_recs in by_pkg.items():
                ver, mp, hp, raw, manifest = ym.load_package_manifest(norm, pkg)
                _, cdir = ym.package_dirs(norm, pkg)

                official_manifest: Optional[ym.ParsedManifest] = None
                if try_official_cdn:
                    try:
                        official_manifest = self._fetch_official_manifest(pkg, ver)
                        log(f"[{pkg}] 已联网核对服务器官方清单 v{ver}")
                    except Exception as e:
                        log(f"[{pkg}] 离线模式/无法连接官方清单，将使用本地原包备份还原 ({e})")

                # Bundles still referenced by keep_recs (shared head/config bundles during single restore)
                shared_active_bundles = {
                    (r["package"], r["bundle_name"]) for r in keep_recs
                }

                updates: Dict[str, Tuple[ym.BundleRecord, str, str, int]] = {}
                rm_asset_paths_lower: set[str] = set()
                partial_head_reverts: Dict[str, List[Dict[str, Any]]] = {}
                for r in pkg_recs:
                    bname = r["bundle_name"]
                    tpid = str(r["target_pid"])
                    extra_r = r.get("extra") or {}
                    for ap_str in extra_r.get("alias_asset_paths") or []:
                        if ap_str:
                            rm_asset_paths_lower.add(str(ap_str).lower())
                    if only_s and (pkg, bname) in shared_active_bundles:
                        if pkg == HEAD_PKG and "pet_head" in bname.lower():
                            partial_head_reverts.setdefault(bname, []).append(r)
                        else:
                            log(
                                f"[{pkg}] 提示：包 {bname} 与其他已换肤精灵共享，已保留该包共享态（执行「全部还原」可彻底恢复官方包）"
                            )
                        continue

                    cur_bundle = manifest.bundle_by_name.get(bname)
                    if cur_bundle is None:
                        log(f"[{pkg}] 清单中已不存在 {bname}（可能游戏已周更），跳过该条记录")
                        restored_pids.add(tpid)
                        continue

                    # Determine official orig metadata
                    off_b = official_manifest.bundle_by_name.get(bname) if official_manifest else None
                    orig_fhash = off_b.fhash if off_b else r["orig_fhash"]
                    orig_fcrc = off_b.fcrc if off_b else r["orig_fcrc"]
                    orig_fsize = off_b.fsize if off_b else int(r["orig_fsize"])

                    # Ensure original __data & __info exist in CacheBundleFiles
                    bdir, dpath, ipath = ym.bundle_cache_paths(cdir, orig_fhash)
                    need_copy = True
                    if os.path.isfile(dpath) and os.path.getsize(dpath) == orig_fsize:
                        with open(dpath, "rb") as f:
                            if ym.compute_md5(f.read()) == orig_fhash:
                                need_copy = False
                    if need_copy:
                        bak_abs = os.path.join(self.data_root, "backup", r["orig_bundle"])
                        if not os.path.isfile(bak_abs):
                            bak_abs = ge.original_bundle_backup_path(self.data_root, pkg, orig_fhash)
                        if os.path.isfile(bak_abs):
                            os.makedirs(bdir, exist_ok=True)
                            ge.atomic_copy_file(bak_abs, dpath)
                            ge.atomic_write_bytes(ipath, ym.build_cache_info_bytes(orig_fcrc, orig_fsize))
                        else:
                            log(f"[{pkg}] 警告：原包缓存与备份均缺失 ({orig_fhash[:12]})，仍将还原清单指针以便游戏自动补下")
                    elif not os.path.isfile(ipath):
                        ge.atomic_write_bytes(ipath, ym.build_cache_info_bytes(orig_fcrc, orig_fsize))

                    updates[bname] = (cur_bundle, orig_fhash, orig_fcrc, orig_fsize)
                    restored_pids.add(tpid)
                    log(f"[{pkg}] 已还原精灵 #{tpid} ({bname} -> {orig_fhash[:12]})")

                # Surgically revert individual pet heads inside shared DefaultPackage 300-head bundles
                for bname, rev_recs in partial_head_reverts.items():
                    cur_bundle = manifest.bundle_by_name.get(bname)
                    if cur_bundle is None:
                        continue
                    sample = rev_recs[0]
                    off_b = official_manifest.bundle_by_name.get(bname) if official_manifest else None
                    orig_fhash = off_b.fhash if off_b else sample["orig_fhash"]
                    bak_abs = os.path.join(self.data_root, "backup", sample.get("orig_bundle") or "")
                    if not os.path.isfile(bak_abs):
                        bak_abs = ge.original_bundle_backup_path(self.data_root, pkg, orig_fhash)
                    _, cur_dpath, _ = ym.bundle_cache_paths(cdir, cur_bundle.fhash)
                    if not os.path.isfile(cur_dpath):
                        log(f"[{pkg}] 共享头像包 {bname} 缺少当前缓存，无法局部还原头像（请点「联网修复头像」）")
                        continue
                    try:
                        orig_bytes = self._fetch_pristine_head_bundle_bytes(
                            norm,
                            ver,
                            bname,
                            current_fhash="",
                            fallback_path=bak_abs,
                            official_manifest=official_manifest,
                            log=log,
                        )
                        with open(cur_dpath, "rb") as f:
                            cur_bytes = f.read()
                        head_map = {str(rr["target_pid"]): (orig_bytes, str(rr["target_pid"])) for rr in rev_recs}
                        patched = hs.swap_heads_in_bundle(cur_bytes, head_map)
                        nh, nc, nsz, _ = self._write_cache_bundle(cdir, patched)
                        updates[bname] = (cur_bundle, nh, nc, nsz)
                        for kr in still_kept:
                            if kr.get("package") == HEAD_PKG and kr.get("bundle_name") == bname:
                                kr["new_fhash"] = nh
                        for rr in rev_recs:
                            restored_pids.add(str(rr["target_pid"]))
                            log(f"[{pkg}] 已将共享头像包 {bname} 中 #{rr['target_pid']} 精准还原为官方原版头像")
                    except Exception as hexc:
                        log(f"[{pkg}] 局部还原共享头像包 {bname} 失败：{hexc}")

                # During full restore, also sweep any drifted/orphaned pet_head_* bundles back to official CDN state!
                if only_s is None and pkg == HEAD_PKG and official_manifest is not None:
                    for b in manifest.bundles:
                        if "pet_head" not in b.name.lower() or b.name in updates:
                            continue
                        off_b = official_manifest.bundle_by_name.get(b.name)
                        if not off_b or b.fhash == off_b.fhash:
                            continue
                        try:
                            orig_bytes = self._fetch_pristine_head_bundle_bytes(
                                norm, ver, b.name, current_fhash=b.fhash, official_manifest=official_manifest, log=log
                            )
                            bdir, dpath, ipath = ym.bundle_cache_paths(cdir, off_b.fhash)
                            os.makedirs(bdir, exist_ok=True)
                            ge.atomic_write_bytes(dpath, orig_bytes)
                            ge.atomic_write_bytes(ipath, ym.build_cache_info_bytes(off_b.fcrc, off_b.fsize))
                            updates[b.name] = (b, off_b.fhash, off_b.fcrc, off_b.fsize)
                            log(f"[{pkg}] 已自动清理历史残留头像包 {b.name} -> 官方原版 ({off_b.fhash[:12]})")
                        except Exception as oexc:
                            log(f"[{pkg}] 清理残留头像包 {b.name} 跳过：{oexc}")

                if rm_asset_paths_lower:
                    new_raw = ym.rebuild_manifest_bytes(
                        manifest,
                        bundle_updates={
                            bname: (nfh, nfc, nfs) for bname, (_, nfh, nfc, nfs) in updates.items()
                        },
                        remove_asset_paths_lower=rm_asset_paths_lower,
                    )
                    ge.atomic_write_bytes(mp, new_raw)
                    ge.atomic_write_bytes(hp, ym.compute_md5(new_raw).encode("ascii"))
                elif updates:
                    new_raw = ym.patch_manifest_bytes(raw, list(updates.values()))
                    ge.atomic_write_bytes(mp, new_raw)
                    ge.atomic_write_bytes(hp, ym.compute_md5(new_raw).encode("ascii"))

            self.save_active_swaps(still_kept)
            # Also restore matching skill_fx entries when restoring all or the target pet
            try:
                sfx_st = sfx.load_skill_fx_state(self.data_root)
                if only_s is None:
                    if sfx_st.get("entries") or sfx_st.get("battle_video_audio"):
                        sfx.restore_skill_fx_entry(norm, self.data_root, entry_id=None, log=log)
                else:
                    for e in list(sfx_st.get("entries") or []):
                        if str(e.get("pet_id")) == only_s:
                            sfx.restore_skill_fx_entry(norm, self.data_root, entry_id=e.get("id"), log=log)
            except Exception as exc:
                log(f"[技能大招与语音] 联动还原提示: {exc}")
            log(f"还原完成：共恢复 {len(restored_pids)} 只精灵，剩余活跃记录 {len(still_kept)} 条")
            return {"restored_pets": len(restored_pids), "remaining_records": len(still_kept)}

    # ------------------------------------------------------------------
    # 7. Live status inspection, single-pet reload & weekly plan reapply
    # ------------------------------------------------------------------
    def inspect_active_live_status(self, game_root: str) -> Dict[str, Dict[str, Any]]:
        """Inspect whether each active pet swap in active_swaps.json is genuinely active in current game manifests."""
        norm = ge.normalize_game_root(game_root)
        records = self.load_active_swaps()
        if not norm or not records:
            return {}

        pkg_state: Dict[str, Tuple[str, ym.ParsedManifest, str]] = {}
        for pkg in (PET_PKG, HEAD_PKG, CONFIG_PKG):
            try:
                ver, _, _, _, m = ym.load_package_manifest(norm, pkg)
                _, cdir = ym.package_dirs(norm, pkg)
                pkg_state[pkg] = (ver, m, cdir)
            except Exception:
                pass

        by_pid: Dict[str, List[Dict[str, Any]]] = {}
        for r in records:
            pid_k = str(r.get("target_pid", ""))
            gkey = f"{pid_k}::video" if r.get("kind") == "pet_video" else pid_k
            by_pid.setdefault(gkey, []).append(r)

        out: Dict[str, Dict[str, Any]] = {}
        for pid, recs in by_pid.items():
            all_live = True
            reason = "已生效"
            for r in recs:
                pkg = r.get("package", "")
                st = pkg_state.get(pkg)
                if not st:
                    all_live = False
                    reason = f"未找到 {pkg} 清单"
                    break
                live_ver, live_m, cdir = st
                b = live_m.bundle_by_name.get(r.get("bundle_name", ""))
                if not b:
                    all_live = False
                    reason = "清单中缺少对应资源包"
                    break
                # Check version & hash match
                rec_new = str(r.get("new_fhash") or "")
                rec_orig = str(r.get("orig_fhash") or "")
                if live_ver != r.get("version"):
                    all_live = False
                    reason = f"游戏已周更至新版本 ({live_ver})"
                    break
                # For PetAnimPackage (1-pet-1-bundle), exact new_fhash check; for shared bundles (heads/config),
                # ensure hash is not reverted back to official orig_fhash
                if pkg == PET_PKG:
                    if rec_new and b.fhash != rec_new:
                        all_live = False
                        reason = "清单哈希已被覆盖"
                        break
                    if not rec_new and b.fhash == rec_orig:
                        all_live = False
                        reason = "已恢复官方原包"
                        break
                else:
                    if b.fhash == rec_orig and (not rec_new or rec_orig != rec_new):
                        all_live = False
                        reason = f"{pkg} 已恢复官方原包"
                        break
                _, dp, _ = ym.bundle_cache_paths(cdir, b.fhash)
                if not os.path.isfile(dp):
                    all_live = False
                    reason = "本地缓存文件缺失"
                    break
                alias_paths = (r.get("extra") or {}).get("alias_asset_paths") or []
                if alias_paths and any(live_m.find_asset(str(ap_str)) is None for ap_str in alias_paths):
                    all_live = False
                    reason = "SkillTimeline 路由别名缺失"
                    break
            out[pid] = {"live": all_live, "reason": reason}
        return out

    def reload_active_pet(self, game_root: str, target_pid: str, log: LogFn = print) -> Dict[str, Any]:
        """Force-reload one active pet swap (handles normal swap, builtin Nailong, custom bundle, custom head, recolor, special call & pet_video)."""
        from . import builtin_skins as bskins

        norm = self._ensure_game_writable(game_root)
        raw_key = str(target_pid or "").strip()
        is_video_only = raw_key.endswith("::video")
        pid_s = _clean_pid(raw_key[:-7] if is_video_only else raw_key, "目标精灵序号")
        all_pid_records = [r for r in self.load_active_swaps() if str(r.get("target_pid")) == pid_s]
        if is_video_only:
            records = [r for r in all_pid_records if r.get("kind") == "pet_video"]
        else:
            records = [r for r in all_pid_records if r.get("kind") != "pet_video"] or all_pid_records
        if not records:
            raise SkinEngineError(f"未在已生效列表中找到精灵 #{pid_s}")

        # Prefer model/config record over head-only record
        primary = next((r for r in records if r.get("package") in (PET_PKG, CONFIG_PKG)), records[0])
        kind = primary.get("kind", "swap")
        extra = primary.get("extra") or {}
        head_rec = next((r for r in records if r.get("package") == HEAD_PKG), None)
        has_head = head_rec is not None

        def _reapply_custom_head_if_needed(auto_render_fallback: bool = False) -> None:
            if not head_rec:
                return
            saved_png = self._find_saved_custom_head_png(pid_s, head_rec)
            if saved_png:
                try:
                    with open(saved_png, "rb") as _hf:
                        self.update_pet_head_only(norm, pid_s, _hf.read(), log=log)
                    return
                except Exception as _he:
                    log(f"[头像重载跳过] #{pid_s} 自定义头像重施失败：{_he}")
                    return
            if auto_render_fallback:
                try:
                    from . import anim_preview as _ap

                    thumb_png = _ap.render_pet_thumbnail_png(norm, pid_s, size=200)
                    if thumb_png:
                        self.update_pet_head_only(norm, pid_s, thumb_png, log=log)
                        log(f"[头像自动补齐] #{pid_s} 已从自制模型自动生成 200x200 头像并持久化")
                        return
                except Exception as _ae:
                    log(f"[头像自动补齐跳过] #{pid_s}：{_ae}")
                # Remove stale legacy head record only if target has no head slot in current manifest
                try:
                    _, _, _, _, hm = ym.load_package_manifest(norm, HEAD_PKG)
                    if hm.find_asset(hs.HEAD_ASSET_FMT % pid_s) is None:
                        cur_recs = [
                            r
                            for r in self.load_active_swaps()
                            if not (str(r.get("target_pid")) == pid_s and r.get("package") == HEAD_PKG)
                        ]
                        self.save_active_swaps(cur_recs)
                except Exception:
                    pass

        # 0) Head-only custom avatar record
        if kind == "custom_head" and primary.get("package") == HEAD_PKG:
            saved_png = self._find_saved_custom_head_png(pid_s, head_rec)
            if not saved_png:
                raise SkinEngineError(f"精灵 #{pid_s} 的自定义头像原图未备份，请重新点「改头像」上传一次（之后周更会自动重载）")
            with open(saved_png, "rb") as _hf:
                res = self.install_custom_head(norm, pid_s, _hf.read(), log=log)
            return {"target_pid": pid_s, "mode": "custom_head", "detail": res}

        # 1) Author built-in skin (explicit or auto-matched for legacy Nailong records)
        builtin_id = extra.get("builtin_skin_id")
        if not builtin_id and kind == "recolor":
            for cat_item in bskins.list_builtin_skins(None):
                if str(cat_item.get("pid")) == pid_s:
                    builtin_id = cat_item["id"]
                    break
        if builtin_id:
            res = bskins.apply_builtin_skin(self, norm, str(builtin_id), sync_head=bool(extra.get("sync_head", True)), log=log)
            if head_rec and self._find_saved_custom_head_png(pid_s, head_rec):
                _reapply_custom_head_if_needed(auto_render_fallback=False)
            return {"target_pid": pid_s, "mode": "builtin_skin", "detail": res}

        # 2) Normal swap
        if kind == "swap":
            skin_pid = str(primary.get("skin_pid", ""))
            if not skin_pid.isdigit():
                raise SkinEngineError(f"精灵 #{pid_s} 缺少有效的来源皮肤序号")
            res = self.swap_batch(
                norm,
                [(pid_s, skin_pid, pid_s if has_head else None)],
                record_plan=False,
                log=log,
            )
            if head_rec and self._find_saved_custom_head_png(pid_s, head_rec):
                _reapply_custom_head_if_needed(auto_render_fallback=False)
            return {"target_pid": pid_s, "mode": "swap", "detail": res}

        # 3) Custom .bundle (also syncs paired DefaultPackage custom head!)
        if kind == "custom_bundle":
            spath = str(extra.get("source_path") or "")
            if not spath or not os.path.isfile(spath):
                raise SkinEngineError(f"找不到原始自制模型文件：{spath}")
            res = self.install_custom_bundle(norm, pid_s, spath, log=log)
            _reapply_custom_head_if_needed(auto_render_fallback=True)
            return {"target_pid": pid_s, "mode": "custom_bundle", "detail": res}

        # 4) Recolor (from saved texture files or exported parts folder)
        if kind == "recolor":
            tex_files = extra.get("tex_files") or {}
            valid_files = {k: v for k, v in tex_files.items() if os.path.isfile(str(v))}
            if valid_files:
                res = self.apply_recolored_textures(norm, pid_s, valid_files, log=log)
                _reapply_custom_head_if_needed(auto_render_fallback=True)
                return {"target_pid": pid_s, "mode": "recolor", "detail": res}
            raise SkinEngineError(f"精灵 #{pid_s} 的改色源贴图已不在原路径，请在自制工坊中重新回填")

        # 5) Special call (multi-form ConfigPackage)
        if kind == "special_call":
            r_id = str(primary.get("skin_pid", "")).strip()
            tf_raw = extra.get("transform_id", 0)
            tf_id = str(int(tf_raw)) if tf_raw and int(tf_raw) > 0 else None
            if r_id.isdigit() and int(r_id) > 0:
                extra_ids = [str(x) for x in (extra.get("extra_monster_ids") or []) if str(x).isdigit()]
                poly_raw = extra.get("poly_updates") or {}
                poly_updates = {int(k): str(v) for k, v in poly_raw.items()} if poly_raw else None
                hp_raw = extra.get("head_pairs") or []
                head_pairs = [(str(p[0]), str(p[1])) for p in hp_raw if len(p) == 2] if hp_raw else None
                res = self.install_special_call(
                    norm,
                    target_pid=pid_s,
                    real_id=r_id,
                    transform_id=tf_id,
                    extra_monster_ids=extra_ids or None,
                    poly_updates=poly_updates,
                    head_pairs=head_pairs,
                    log=log,
                )
                return {"target_pid": pid_s, "mode": "special_call", "detail": res}
            raise SkinEngineError(f"精灵 #{pid_s} 缺少多形态变形参数，请在「多形态改调用」页重新应用")

        # 6) Pet skill / entrance video
        if kind == "pet_video":
            if extra.get("speed"):
                res = self.set_pet_video_speed(
                    norm,
                    pid_s,
                    float(extra["speed"]),
                    sync_timeline=bool(extra.get("sync_timeline", True)),
                    log=log,
                )
                return {"target_pid": pid_s, "mode": "pet_video_speed", "detail": res}
            mp4_p = str(extra.get("mp4_path") or "")
            if not mp4_p or not os.path.isfile(mp4_p):
                raise SkinEngineError(f"找不到原始替换视频文件：{mp4_p}")
            res = self.replace_pet_video_mp4(norm, pid_s, mp4_p, log=log)
            return {"target_pid": pid_s, "mode": "pet_video", "detail": res}

        raise SkinEngineError(f"暂不支持重载类型为 {kind} 的记录")

    def reapply_swap_plan(self, game_root: str, log: LogFn = print) -> Dict[str, Any]:
        from . import builtin_skins as bskins

        plan = self.load_swap_plan()
        normal_batch: List[Tuple[str, str, Optional[str]]] = []
        builtin_items: List[Dict[str, Any]] = []
        custom_bundles: List[Dict[str, Any]] = []
        for entry in plan:
            ek = entry.get("kind")
            if ek == "swap":
                normal_batch.append(
                    (entry["target_pid"], entry["skin_pid"], entry.get("head_target"))
                )
            elif ek == "builtin_skin":
                builtin_items.append(entry)
            elif ek == "custom_bundle":
                custom_bundles.append(entry)

        total = 0
        if normal_batch:
            res = self.swap_batch(game_root, normal_batch, record_plan=False, log=log)
            total += res["count"]
        for bi in builtin_items:
            try:
                bskins.apply_builtin_skin(
                    self,
                    game_root,
                    str(bi["skin_id"]),
                    sync_head=bool(bi.get("sync_head", True)),
                    log=log,
                )
                total += 1
            except Exception as e:
                log(f"[跳过] 内置皮肤 {bi.get('title', bi.get('skin_id'))} 重施失败: {e}")
        for cb in custom_bundles:
            if os.path.isfile(cb.get("bundle_path", "")):
                self.install_custom_bundle(
                    game_root,
                    cb["target_pid"],
                    cb["bundle_path"],
                    source_label=cb.get("source_label", ""),
                    log=log,
                )
                total += 1
            else:
                log(f"[跳过] 自制模型文件已不存在: {cb.get('bundle_path')}")
        return {"reapplied": total}

    # ------------------------------------------------------------------
    # 8. Official read-only package consistency check
    # ------------------------------------------------------------------
    def _check_one_package(self, game_root: str, pkg: str) -> Dict[str, Any]:
        t0 = time.monotonic()
        pdir = os.path.join(game_root, "Seer_Data", "yoo", pkg)
        if not os.path.isdir(pdir):
            return {"package": pkg, "status": "MISSING", "version": "", "diff_count": 0, "diff_names": [], "elapsed_ms": 0}
        try:
            ver, mp, hp, raw_local, local_m = ym.load_package_manifest(game_root, pkg)
            local_md5 = ym.compute_md5(raw_local)
        except Exception as e:
            return {"package": pkg, "status": "LOCAL_ERROR", "version": "", "error": str(e), "diff_count": 0, "diff_names": [], "elapsed_ms": int((time.monotonic() - t0) * 1000)}

        # Fast path: compare .hash with official CDN (direct-first, proxy fallback)
        hash_url = f"{ge.OFFICIAL_CDN_ROOT}/{pkg}/PackageManifest_{pkg}_{ver}.hash"
        try:
            official_hash = self._http_get_official_bytes(hash_url, timeout=8.0).decode("utf-8", errors="ignore").strip().lower()
            if official_hash == local_md5:
                return {
                    "package": pkg,
                    "status": "OFFICIAL",
                    "version": ver,
                    "local_count": len(local_m.bundles),
                    "diff_count": 0,
                    "diff_names": [],
                    "elapsed_ms": int((time.monotonic() - t0) * 1000),
                }
            # Detailed diff
            off_m = self._fetch_official_manifest(pkg, ver, timeout=12)
            diffs = []
            if off_m:
                for b in local_m.bundles:
                    ob = off_m.bundle_by_name.get(b.name)
                    if ob is None or ob.fhash != b.fhash or ob.fcrc != b.fcrc or ob.fsize != b.fsize:
                        diffs.append(b.name)
            return {
                "package": pkg,
                "status": "MODIFIED",
                "version": ver,
                "local_count": len(local_m.bundles),
                "diff_count": len(diffs),
                "diff_names": diffs[:30],
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
            }
        except Exception as e:
            return {
                "package": pkg,
                "status": "OFFLINE",
                "version": ver,
                "local_count": len(local_m.bundles),
                "diff_count": 0,
                "diff_names": [],
                "error": str(e),
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
            }

    def check_official_packages(self, game_root: str) -> List[Dict[str, Any]]:
        norm = ge.normalize_game_root(game_root)
        if not norm:
            raise SkinEngineError("无效的游戏目录")
        with ThreadPoolExecutor(max_workers=5) as ex:
            return list(ex.map(lambda p: self._check_one_package(norm, p), ym.YOO_PACKAGES))
