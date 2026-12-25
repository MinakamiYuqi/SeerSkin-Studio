"""Skill Exclusive Actions, Voiced Video Ultimates & Native Pet/Skill Voice Studio.

Zero changes to GameLogic.dll — pure YooAsset bundle/manifest & ConfigPackage patching:
1. Pure-Python Windows Media Foundation (mfplat/mfreadwrite) audio decoder -> PCM16 WAV (Win7~Win11, zero external exe).
2. SWF media inspector (DefineSound / StartSound per action label + DefineVideoStream) for player-made SWFs
   such as chongsheng_ziyi.swf and 3740/4643/4644.swf.
3. Native Unity 2022.3 AudioSource (ClassID 82) + AudioClip (ClassID 83, PCM16 FSB5) injector for any Prefab bundle.
4. Battle VideoPlayer audio output toggle (DefaultPackage/game_ui_battle m_AudioOutputMode 0 <-> 2).
5. Pet skill catalog parser (monsters.bytes + moves.bytes + hide_moves.bytes) & PetFightSkinSkillReplace.bytes codec.
6. Four reversible workflows:
   - Battle video audio enable/disable
   - Skill action rebinding (`moves_<skillId>` + multi-action random `_1/_2`) & skin-swap `moves_*` inheritance
   - Voiced HD MP4 skill ultimate (`moves_<skillId>` + `event_video_s<skillId>` + virtual VideoClip bundle)
   - Native pet entrance voice (AudioSource on ppets_<id>) & skill voice (virtual transparent .skill.prefab + AudioSource)
"""

from __future__ import annotations

import copy
import ctypes
from datetime import datetime
import hashlib
import io
import json
import math
import os
import re
import shutil
import struct
import tempfile
import threading
import urllib.request
import uuid
import wave
import zlib
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import UnityPy
from UnityPy.enums import ClassIDType
from UnityPy.streams import EndianBinaryReader

from . import config_tables as ct
from . import game_env as ge
from . import littlehero_studio as lhs
from . import yoo_manifest as ym

LogFn = Callable[[str], None]

PET_PKG = "PetAnimPackage"
DEF_PKG = "DefaultPackage"
CFG_PKG = "ConfigPackage"
PET_PREFAB_FMT = "Assets/Pets/%s.prefab"
SKILL_REPLACE_ASSET = "Assets/Game/Configs/bytes/PetFightSkinSkillReplace.bytes"

_LOCK = threading.RLock()
_TPL_CACHE_LOCK = threading.Lock()
_TPL_CACHE: Dict[str, Any] = {}
_SKILLS_CACHE_LOCK = threading.Lock()
_SKILLS_CACHE: Dict[Tuple[str, float], Dict[str, Any]] = {}


class SkillFxError(RuntimeError):
    """Domain error for Skill FX & Voice Studio."""


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _clean_pid(pid: Any) -> str:
    s = str(pid or "").strip()
    if not s.isdigit():
        raise SkillFxError(f"非法的精灵序号: {pid!r}")
    return s


def _clean_sid(sid: Any) -> int:
    s = str(sid or "").strip()
    if not s.isdigit() or int(s) <= 0:
        raise SkillFxError(f"非法的技能 ID: {sid!r}")
    return int(s)


class _ResourceEntry:
    """Minimal bundle file entry compatible with UnityPy BundleFile.save_fs."""

    def __init__(self, data: bytes, flags: int = 0):
        self.bytes = bytes(data)
        self.flags = int(flags)

    def save(self) -> bytes:
        return self.bytes


# ---------------------------------------------------------------------------
# 1. Pure-Python Audio Decoder (WAV + Windows Media Foundation MP3/AAC/M4A)
# ---------------------------------------------------------------------------
def _encode_wav_bytes(pcm_bytes: bytes, sample_rate: int, channels: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def _decode_wav_bytes(raw: bytes) -> Tuple[bytes, int, int, float]:
    with wave.open(io.BytesIO(raw), "rb") as wf:
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr = wf.getframerate()
        frames = wf.readframes(wf.getnframes())
    if sw == 2:
        pcm = frames
    elif sw == 1:
        pcm = b"".join(struct.pack("<h", (b - 128) << 8) for b in frames)
    elif sw == 3:
        out = bytearray()
        for i in range(0, len(frames) - 2, 3):
            out.extend(frames[i + 1 : i + 3])
        pcm = bytes(out)
    elif sw == 4:
        out = bytearray()
        for i in range(0, len(frames) - 3, 4):
            val = struct.unpack_from("<i", frames, i)[0] >> 16
            out.extend(struct.pack("<h", max(-32768, min(32767, val))))
        pcm = bytes(out)
    else:
        raise SkillFxError(f"不支持的 WAV 位深: {sw * 8}-bit")
    n_samples = len(pcm) // (2 * max(1, ch))
    dur = n_samples / float(sr) if sr > 0 else 0.0
    return pcm, int(sr), int(ch), float(dur)


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_uuid(cls, s: str) -> "_GUID":
        u = uuid.UUID(s)
        b = u.bytes_le
        g = cls()
        ctypes.memmove(ctypes.byref(g), b, 16)
        return g


_MF_MT_MAJOR_TYPE = _GUID.from_uuid("48eba18e-f8c9-4687-bf11-0a74c9f96a8f")
_MF_MT_SUBTYPE = _GUID.from_uuid("f7e34c9a-42e8-4714-b74b-cb29d72c35e5")
_MFMediaType_Audio = _GUID.from_uuid("73647561-0000-0010-8000-00aa00389b71")
_MFAudioFormat_PCM = _GUID.from_uuid("00000001-0000-0010-8000-00aa00389b71")
_MF_MT_AUDIO_BITS_PER_SAMPLE = _GUID.from_uuid("f2deb57f-40fa-4764-aa33-ed4f2d1ff669")
_MF_MT_AUDIO_SAMPLES_PER_SECOND = _GUID.from_uuid("5faeeae7-0290-4c31-9e8a-c534f68d9dba")
_MF_MT_AUDIO_NUM_CHANNELS = _GUID.from_uuid("37e48bf5-645e-4c5b-89de-ada9e29b696a")


def _com_vtable_fn(obj_ptr: ctypes.c_void_p, slot: int, restype: Any, *argtypes: Any) -> Any:
    vtable = ctypes.cast(obj_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    func_ptr = vtable[slot]
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(func_ptr)


def _com_release(obj_ptr: ctypes.c_void_p) -> None:
    if obj_ptr and obj_ptr.value:
        try:
            _com_vtable_fn(obj_ptr, 2, ctypes.c_uint32)(obj_ptr)
        except Exception:
            pass


def _decode_with_windows_mf(audio_bytes: bytes, ext_hint: str = ".mp3") -> Tuple[bytes, int, int, float]:
    """Decode MP3/AAC/M4A/WMA/MP4 audio stream to PCM16 via Windows native Media Foundation."""
    if os.name != "nt":
        raise SkillFxError("非 Windows 环境仅支持直接导入 PCM WAV 音频")
    ext = ext_hint if ext_hint.startswith(".") else f".{ext_hint}"
    tmp_path = ""
    try:
        fd, tmp_path = tempfile.mkstemp(suffix=ext, prefix="seerskin_aud_")
        os.close(fd)
        with open(tmp_path, "wb") as f:
            f.write(audio_bytes)

        mfplat = ctypes.windll.mfplat
        mfreadwrite = ctypes.windll.mfreadwrite
        mfplat.MFStartup.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
        mfplat.MFStartup.restype = ctypes.c_int32
        mfplat.MFShutdown.argtypes = []
        mfplat.MFShutdown.restype = ctypes.c_int32
        mfplat.MFCreateMediaType.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
        mfplat.MFCreateMediaType.restype = ctypes.c_int32
        mfreadwrite.MFCreateSourceReaderFromURL.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        mfreadwrite.MFCreateSourceReaderFromURL.restype = ctypes.c_int32

        hr = mfplat.MFStartup(0x00020070, 0)
        if hr < 0:
            raise SkillFxError(f"Windows Media Foundation 初始化失败 (hr=0x{hr & 0xFFFFFFFF:08X})")
        reader = ctypes.c_void_p(0)
        mt = ctypes.c_void_p(0)
        cur_mt = ctypes.c_void_p(0)
        try:
            hr = mfreadwrite.MFCreateSourceReaderFromURL(tmp_path, None, ctypes.byref(reader))
            if hr < 0 or not reader.value:
                raise SkillFxError(f"无法打开音频文件 ({ext}, hr=0x{hr & 0xFFFFFFFF:08X})")

            first_audio = 0xFFFFFFFD
            hr = mfplat.MFCreateMediaType(ctypes.byref(mt))
            if hr < 0 or not mt.value:
                raise SkillFxError("MFCreateMediaType 失败")

            # IMFMediaType inherits 30 IMFAttributes methods starting at slot 3:
            # GetUINT32 = 3+4=7, SetUINT32 = 3+18=21, SetGUID = 3+21=24
            set_guid = _com_vtable_fn(mt, 24, ctypes.c_int32, ctypes.POINTER(_GUID), ctypes.POINTER(_GUID))
            set_u32 = _com_vtable_fn(mt, 21, ctypes.c_int32, ctypes.POINTER(_GUID), ctypes.c_uint32)
            set_guid(mt, ctypes.byref(_MF_MT_MAJOR_TYPE), ctypes.byref(_MFMediaType_Audio))
            set_guid(mt, ctypes.byref(_MF_MT_SUBTYPE), ctypes.byref(_MFAudioFormat_PCM))
            set_u32(mt, ctypes.byref(_MF_MT_AUDIO_BITS_PER_SAMPLE), 16)

            # IMFSourceReader: GetCurrentMediaType=6, SetCurrentMediaType=7, ReadSample=9
            set_cur_mt = _com_vtable_fn(
                reader, 7, ctypes.c_int32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p
            )
            hr = set_cur_mt(reader, first_audio, None, mt)
            if hr < 0:
                raise SkillFxError(f"该文件不含可解码音轨或编码不受支持 (hr=0x{hr & 0xFFFFFFFF:08X})")

            get_cur_mt = _com_vtable_fn(
                reader, 6, ctypes.c_int32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)
            )
            hr = get_cur_mt(reader, first_audio, ctypes.byref(cur_mt))
            if hr < 0 or not cur_mt.value:
                raise SkillFxError("无法读取解码后音频格式")

            get_u32 = _com_vtable_fn(cur_mt, 7, ctypes.c_int32, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_uint32))
            sr = ctypes.c_uint32(0)
            ch = ctypes.c_uint32(0)
            get_u32(cur_mt, ctypes.byref(_MF_MT_AUDIO_SAMPLES_PER_SECOND), ctypes.byref(sr))
            get_u32(cur_mt, ctypes.byref(_MF_MT_AUDIO_NUM_CHANNELS), ctypes.byref(ch))

            read_sample = _com_vtable_fn(
                reader,
                9,
                ctypes.c_int32,
                ctypes.c_uint32,
                ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_uint32),
                ctypes.POINTER(ctypes.c_uint32),
                ctypes.POINTER(ctypes.c_int64),
                ctypes.POINTER(ctypes.c_void_p),
            )
            pcm_chunks: List[bytes] = []
            while True:
                act_idx = ctypes.c_uint32(0)
                flags = ctypes.c_uint32(0)
                ts = ctypes.c_int64(0)
                samp = ctypes.c_void_p(0)
                hr = read_sample(
                    reader,
                    first_audio,
                    0,
                    ctypes.byref(act_idx),
                    ctypes.byref(flags),
                    ctypes.byref(ts),
                    ctypes.byref(samp),
                )
                if hr < 0 or (flags.value & 2):  # MF_SOURCE_READERF_ENDOFSTREAM
                    _com_release(samp)
                    break
                if not samp.value:
                    continue
                buf_ptr = ctypes.c_void_p(0)
                try:
                    # IMFSample: 30 IMFAttributes (3..32) + ConvertToContiguousBuffer at slot 3+30+8 = 41
                    conv_buf = _com_vtable_fn(samp, 41, ctypes.c_int32, ctypes.POINTER(ctypes.c_void_p))
                    if conv_buf(samp, ctypes.byref(buf_ptr)) >= 0 and buf_ptr.value:
                        # IMFMediaBuffer: Lock=3, Unlock=4
                        lock_fn = _com_vtable_fn(
                            buf_ptr,
                            3,
                            ctypes.c_int32,
                            ctypes.POINTER(ctypes.c_void_p),
                            ctypes.POINTER(ctypes.c_uint32),
                            ctypes.POINTER(ctypes.c_uint32),
                        )
                        unlock_fn = _com_vtable_fn(buf_ptr, 4, ctypes.c_int32)
                        data_ptr = ctypes.c_void_p(0)
                        max_len = ctypes.c_uint32(0)
                        cur_len = ctypes.c_uint32(0)
                        if lock_fn(buf_ptr, ctypes.byref(data_ptr), ctypes.byref(max_len), ctypes.byref(cur_len)) >= 0:
                            try:
                                if cur_len.value > 0 and data_ptr.value:
                                    pcm_chunks.append(ctypes.string_at(data_ptr.value, cur_len.value))
                            finally:
                                unlock_fn(buf_ptr)
                finally:
                    _com_release(buf_ptr)
                    _com_release(samp)

            pcm = b"".join(pcm_chunks)
            if not pcm:
                raise SkillFxError("解码音频失败：得到空采样数据")
            sr_i = int(sr.value or 44100)
            ch_i = int(ch.value or 1)
            dur = (len(pcm) // (2 * max(1, ch_i))) / float(sr_i)
            return pcm, sr_i, ch_i, dur
        finally:
            _com_release(cur_mt)
            _com_release(mt)
            _com_release(reader)
            mfplat.MFShutdown()
    finally:
        if tmp_path and os.path.isfile(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def decode_audio_to_pcm16(audio_bytes: bytes, ext_hint: str = ".wav") -> Tuple[bytes, int, int, float]:
    """Decode WAV/MP3/AAC/M4A/MP4 audio bytes into (pcm16_bytes, sample_rate, channels, duration_sec)."""
    if len(audio_bytes) >= 12 and audio_bytes[:4] == b"RIFF" and audio_bytes[8:12] == b"WAVE":
        return _decode_wav_bytes(audio_bytes)
    return _decode_with_windows_mf(audio_bytes, ext_hint=ext_hint)


def decode_audio_file_to_pcm16(path: str) -> Tuple[bytes, int, int, float]:
    if not os.path.isfile(path):
        raise SkillFxError(f"音频文件不存在: {path}")
    ext = os.path.splitext(path)[1].lower() or ".mp3"
    with open(path, "rb") as f:
        raw = f.read()
    return decode_audio_to_pcm16(raw, ext_hint=ext)


def trim_pcm16_silence(
    pcm_bytes: bytes,
    sample_rate: int,
    channels: int,
    *,
    threshold: int = 280,
    tail_threshold: int = 650,
    pad_ms: int = 18,
) -> Tuple[bytes, float]:
    """Trim leading and trailing near-silence from PCM16 audio for crisp zero-lag playback."""
    ch = max(1, int(channels))
    sr = max(1, int(sample_rate))
    frame_bytes = 2 * ch
    n_frames = len(pcm_bytes) // frame_bytes
    if n_frames == 0:
        return pcm_bytes, 0.0
    step = max(1, sr // 200)  # 5ms blocks
    first_block = None
    last_block = None
    hi_thr = max(threshold, tail_threshold)
    total_blocks = (n_frames + step - 1) // step
    for b_idx in range(total_blocks):
        f_start = b_idx * step
        f_end = min(n_frames, f_start + step)
        pk = 0
        for fi in range(f_start, f_end):
            base = fi * frame_bytes
            for c in range(ch):
                v = abs(struct.unpack_from("<h", pcm_bytes, base + c * 2)[0])
                if v > pk:
                    pk = v
            if pk >= hi_thr:
                break
        if pk >= threshold and first_block is None:
            first_block = b_idx
        if pk >= tail_threshold:
            last_block = b_idx
    if first_block is None:
        return pcm_bytes, n_frames / float(sr)
    if last_block is None or last_block < first_block:
        last_block = first_block
    pad_frames = int(sr * pad_ms / 1000.0)
    lo = max(0, first_block * step - pad_frames)
    hi = min(n_frames, (last_block + 1) * step + pad_frames)
    trimmed = pcm_bytes[lo * frame_bytes : hi * frame_bytes]
    return trimmed, (hi - lo) / float(sr)


def render_audio_preview_wav(path: str) -> bytes:
    """Convert any supported local audio file into browser-playable WAV bytes."""
    if not path or not os.path.isfile(path):
        raise SkillFxError(f"找不到音频文件: {path}")
    with open(path, "rb") as f:
        raw = f.read()
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        return raw
    pcm, sr, ch, _ = decode_audio_to_pcm16(raw, ext_hint=os.path.splitext(path)[1].lower() or ".mp3")
    return _encode_wav_bytes(pcm, sr, ch)


# ---------------------------------------------------------------------------
# 2. SWF Embedded Media Inspector (DefineSound / StartSound / DefineVideoStream)
# ---------------------------------------------------------------------------
def _iter_swf_tags(body: bytes, start: int = 0):
    pos = start
    n = len(body)
    while pos + 2 <= n:
        cl = struct.unpack_from("<H", body, pos)[0]
        pos += 2
        tag = cl >> 6
        ln = cl & 0x3F
        if ln == 0x3F:
            if pos + 4 > n:
                break
            ln = struct.unpack_from("<I", body, pos)[0]
            pos += 4
        pl = body[pos : pos + ln]
        pos += ln
        yield tag, pl
        if tag == 0:
            break


def inspect_swf_media(swf_path: str) -> Dict[str, Any]:
    """Inspect DefineSound/StartSound (per action sequence) and DefineVideoStream in a Flash .swf."""
    if not os.path.isfile(swf_path):
        raise SkillFxError(f"SWF 文件不存在: {swf_path}")
    with open(swf_path, "rb") as f:
        raw = f.read()
    sig = raw[:3].decode("ascii", "replace")
    if sig == "CWS":
        body = zlib.decompress(raw[8:])
    elif sig == "FWS":
        body = raw[8:]
    else:
        return {"sounds": [], "action_sounds": {}, "videos": [], "fps": 25.0}

    nbits = body[0] >> 3
    pos = ((5 + 4 * nbits + 7) // 8)
    fps = struct.unpack_from("<H", body, pos)[0] / 256.0
    pos += 4

    sounds_by_cid: Dict[int, Dict[str, Any]] = {}
    videos_by_cid: Dict[int, Dict[str, Any]] = {}
    sprites: Dict[int, Dict[str, Any]] = {}
    pet_cid: Optional[int] = None

    for tag, pl in _iter_swf_tags(body, pos):
        if tag == 14 and len(pl) >= 7:  # DefineSound
            cid = struct.unpack_from("<H", pl, 0)[0]
            fl = pl[2]
            fmt = fl >> 4
            rate = [5500, 11025, 22050, 44100][(fl >> 2) & 3]
            is_16bit = bool((fl >> 1) & 1)
            ch = 2 if (fl & 1) else 1
            scnt = struct.unpack_from("<I", pl, 3)[0]
            dur = scnt / float(rate) if rate > 0 else 0.0
            if fmt == 2:  # MP3
                audio_data = pl[9:]
                ext = ".mp3"
            elif fmt in (0, 3):  # Raw / Uncompressed little-endian PCM
                audio_data = pl[7:]
                ext = ".pcm"
            else:
                audio_data = pl[7:]
                ext = ".bin"
            sounds_by_cid[cid] = {
                "cid": cid,
                "format": fmt,
                "ext": ext,
                "rate": rate,
                "channels": ch,
                "is_16bit": is_16bit,
                "samples": scnt,
                "duration": round(dur, 3),
                "bytes": audio_data,
            }
        elif tag == 60 and len(pl) >= 10:  # DefineVideoStream
            cid, nf, w, h, _, codec = struct.unpack_from("<HHHHBB", pl, 0)
            videos_by_cid[cid] = {
                "cid": cid,
                "frames": nf,
                "width": w,
                "height": h,
                "codec": codec,
                "actual_frames": 0,
            }
        elif tag == 76 and len(pl) >= 2:  # SymbolClass
            cnt = struct.unpack_from("<H", pl, 0)[0]
            q = 2
            for _ in range(cnt):
                cid = struct.unpack_from("<H", pl, q)[0]
                q += 2
                z = pl.find(b"\x00", q)
                if z < 0:
                    break
                nm = pl[q:z].decode("utf-8", "replace")
                q = z + 1
                if nm == "pet":
                    pet_cid = cid
        elif tag == 39 and len(pl) >= 4:  # DefineSprite
            cid, scnt = struct.unpack_from("<HH", pl, 0)
            fr = 1
            lbls: List[Tuple[int, str]] = []
            snd_events: List[Tuple[int, int]] = []
            vids_used: set[int] = set()
            placed_by_frame: Dict[int, List[int]] = {}
            for st, spl in _iter_swf_tags(pl, 4):
                if st == 1:
                    fr += 1
                elif st == 43:
                    lbl = spl.split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
                    if lbl:
                        lbls.append((fr, lbl))
                elif st == 15 and len(spl) >= 2:  # StartSound
                    sid = struct.unpack_from("<H", spl, 0)[0]
                    sflags = spl[2] if len(spl) > 2 else 0
                    if not (sflags & 0x20):  # ignore syncStop
                        snd_events.append((fr, sid))
                elif st == 61 and len(spl) >= 4:  # VideoFrame
                    vcid = struct.unpack_from("<H", spl, 0)[0]
                    vids_used.add(vcid)
                    if vcid in videos_by_cid:
                        videos_by_cid[vcid]["actual_frames"] += 1
                elif st in (26, 70) and len(spl) >= 5:
                    fl = spl[0]
                    off = 3 if st == 26 else 4
                    if (fl & 0x02) and off + 2 <= len(spl):
                        placed_by_frame.setdefault(fr, []).append(struct.unpack_from("<H", spl, off)[0])
            sprites[cid] = {
                "frames": scnt,
                "labels": lbls,
                "snd_events": snd_events,
                "vids": vids_used,
                "placed_by_frame": placed_by_frame,
            }

    # Recursively gather sounds/videos inside a sprite tree
    def _collect_media(sp_id: int, visited: set[int]) -> Tuple[List[Tuple[int, int]], set[int]]:
        if sp_id in visited or sp_id not in sprites:
            return [], set()
        visited.add(sp_id)
        sp = sprites[sp_id]
        ev = list(sp["snd_events"])
        vs = set(sp["vids"])
        for cids in sp["placed_by_frame"].values():
            for c in cids:
                if c in videos_by_cid:
                    vs.add(c)
                elif c in sprites:
                    cev, cvs = _collect_media(c, visited)
                    ev.extend(cev)
                    vs.update(cvs)
        return ev, vs

    # Normalize action label names
    alias_map = {
        "appear": "appear", "出场": "appear", "登场": "appear", "enter": "appear",
        "attack": "attack", "物攻": "attack", "攻击": "attack",
        "sa": "sa", "特攻": "sa", "必杀": "sa",
        "cp": "cp", "属性": "cp",
        "hited": "hited", "受击": "hited",
        "standby": "standby", "待机": "standby",
        "transform": "transform", "变形": "transform",
    }
    action_sounds: Dict[str, Dict[str, Any]] = {}
    action_videos: Dict[str, List[int]] = {}
    if pet_cid and pet_cid in sprites:
        pet_sp = sprites[pet_cid]
        lbls = pet_sp["labels"]
        for i, (fr, raw_lbl) in enumerate(lbls):
            end_fr = lbls[i + 1][0] if i + 1 < len(lbls) else pet_sp["frames"] + 1
            norm_lbl = alias_map.get(raw_lbl.lower(), raw_lbl)
            found_ev: List[Tuple[int, int]] = []
            found_vs: set[int] = set()
            for f_idx in range(fr, end_fr):
                for c in pet_sp["placed_by_frame"].get(f_idx, []):
                    if c in sprites:
                        ev, vs = _collect_media(c, set())
                        found_ev.extend(ev)
                        found_vs.update(vs)
            # Pick first valid DefineSound
            for trig_fr, sid in found_ev:
                if sid in sounds_by_cid and norm_lbl not in action_sounds:
                    s_info = sounds_by_cid[sid]
                    action_sounds[norm_lbl] = {
                        "action": norm_lbl,
                        "cid": sid,
                        "trigger_frame": trig_fr,
                        "duration": s_info["duration"],
                        "rate": s_info["rate"],
                        "channels": s_info["channels"],
                        "ext": s_info["ext"],
                        "bytes": s_info["bytes"],
                    }
                    break
            if found_vs:
                action_videos[norm_lbl] = sorted(found_vs)

    return {
        "fps": round(fps, 2),
        "sounds": [
            {k: v for k, v in s.items() if k != "bytes"} for s in sounds_by_cid.values()
        ],
        "action_sounds": action_sounds,
        "action_videos": action_videos,
        "videos": list(videos_by_cid.values()),
    }


def extract_swf_action_wavs(swf_path: str, out_dir: str) -> Dict[str, Dict[str, Any]]:
    """Decode all action-bound DefineSound tracks in an SWF into WAV files in out_dir."""
    info = inspect_swf_media(swf_path)
    act_sounds = info.get("action_sounds") or {}
    if not act_sounds:
        return {}
    os.makedirs(out_dir, exist_ok=True)
    exported: Dict[str, Dict[str, Any]] = {}
    for act, s in act_sounds.items():
        raw_audio = s["bytes"]
        ext = s["ext"]
        try:
            if ext == ".pcm":
                pcm = raw_audio
                sr = int(s["rate"])
                ch = int(s["channels"])
                dur = float(s["duration"])
            else:
                pcm, sr, ch, dur = decode_audio_to_pcm16(raw_audio, ext_hint=ext)
            wav_bytes = _encode_wav_bytes(pcm, sr, ch)
            safe_act = re.sub(r"[^A-Za-z0-9_\-]", "_", act)
            out_wav = os.path.join(out_dir, f"voice_{safe_act}.wav")
            ge.atomic_write_bytes(out_wav, wav_bytes)
            exported[act] = {
                "action": act,
                "cid": s["cid"],
                "trigger_frame": s["trigger_frame"],
                "sample_rate": sr,
                "channels": ch,
                "duration": round(dur, 3),
                "wav_path": out_wav,
                "size": len(wav_bytes),
            }
        except Exception:
            continue
    return exported


# ---------------------------------------------------------------------------
# 3. Official Unity 2022.3 Templates & AudioSource/AudioClip Bundle Injector
# ---------------------------------------------------------------------------
def _http_get_official(url: str, timeout: float = 30.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "UnityPlayer/2021.3"})
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    last_err: Optional[Exception] = None
    for opener in (direct, urllib.request.build_opener()):
        try:
            with opener.open(req, timeout=timeout) as resp:
                return resp.read()
        except Exception as e:
            last_err = e
    raise SkillFxError(f"无法从官服拉取基础模板 ({url}): {last_err}")


def _ensure_cached_bundle_path(game_root: str, pkg: str, bname: str) -> str:
    _, _, _, _, m = ym.load_package_manifest(game_root, pkg)
    _, cdir = ym.package_dirs(game_root, pkg)
    b = m.bundle_by_name.get(bname)
    if not b:
        raise SkillFxError(f"[{pkg}] 清单中未找到基础包 {bname}")
    bdir, dp, ip = ym.bundle_cache_paths(cdir, b.fhash)
    if os.path.isfile(dp):
        return dp
    # On-demand fetch from official CDN
    url = f"{ge.OFFICIAL_CDN_ROOT}/{pkg}/{b.fhash}"
    raw = _http_get_official(url)
    os.makedirs(bdir, exist_ok=True)
    ge.atomic_write_bytes(dp, raw)
    ge.atomic_write_bytes(ip, ym.build_cache_info_bytes(b.fcrc, len(raw)))
    return dp


def _get_audio_templates(game_root: str) -> Tuple[Any, Dict[str, Any], Any, Dict[str, Any]]:
    """Return cached (audio_source_stype, audio_source_dict, audio_clip_stype, audio_clip_dict)."""
    with _TPL_CACHE_LOCK:
        if "audio_tpl" in _TPL_CACHE:
            return _TPL_CACHE["audio_tpl"]

    # AudioClip template from game_audios_cv_petspeaker
    dp_ac = _ensure_cached_bundle_path(game_root, DEF_PKG, "game_audios_cv_petspeaker")
    with open(dp_ac, "rb") as f:
        env_ac = UnityPy.load(f.read())
    ac_obj = next((o for o in env_ac.objects if o.type.name == "AudioClip"), None)
    if not ac_obj:
        raise SkillFxError("未能提取官方 AudioClip 模板")
    ac_stype = copy.copy(ac_obj.assets_file.types[ac_obj.type_id])
    ac_dict = ac_obj.read_typetree()

    # AudioSource template from game_scenes_map_2168 (or any cached map scene with AudioSource)
    dp_as = _ensure_cached_bundle_path(game_root, DEF_PKG, "game_scenes_map_2168")
    with open(dp_as, "rb") as f:
        env_as = UnityPy.load(f.read())
    as_obj = next((o for o in env_as.objects if o.type.name == "AudioSource"), None)
    if not as_obj:
        raise SkillFxError("未能提取官方 AudioSource 模板")
    as_stype = copy.copy(as_obj.assets_file.types[as_obj.type_id])
    as_dict = as_obj.read_typetree()

    res = (as_stype, as_dict, ac_stype, ac_dict)
    with _TPL_CACHE_LOCK:
        _TPL_CACHE["audio_tpl"] = res
    return res


def _make_curve_kf(t: float, val: float) -> Dict[str, Any]:
    return {
        "time": float(t),
        "value": float(val),
        "inSlope": 0.0,
        "outSlope": 0.0,
        "weightedMode": 0,
        "inWeight": 0.3333333432674408,
        "outWeight": 0.3333333432674408,
    }


def apply_audiosource_spatial_gate(as_dict: Dict[str, Any], *, battle_only: bool) -> None:
    """Configure AudioSource 2D vs Battle-Only 3D Spatial Gate.

    Measured runtime world distances from the active AudioListener (UICamera at (0, 1, -10)):
      - Battle SWF pets (Scene_SC_PVE -> Root/SWFPets at (0, 2.3, 0), x=+-4): d ~= 10.85 units (< 20).
      - Bag / Skin / Handbook UI previews (ShowPetModel -> Canvas/PetModel/petContainer):
        d ~= 100..1340 units (ScreenSpaceCamera planeDistance=100 or ScreenSpaceOverlay y+400).

    Using Custom Rolloff (MaxDistance=40, flat 1.0 up to d=28, drop to 0.0 at d>=34) + 180deg Spread
    + 0 Doppler yields full centered stereo volume in battle and exact 0.0 silence in UI preview screens!
    """
    as_dict["DopplerLevel"] = 0.0
    if battle_only:
        as_dict["MinDistance"] = 1.0
        as_dict["MaxDistance"] = 40.0
        as_dict["rolloffMode"] = 2  # AudioRolloffMode.Custom
        as_dict["panLevelCustomCurve"] = {
            "m_Curve": [_make_curve_kf(0.0, 1.0)],
            "m_PreInfinity": 2,
            "m_PostInfinity": 2,
            "m_RotationOrder": 4,
        }
        as_dict["spreadCustomCurve"] = {
            "m_Curve": [_make_curve_kf(0.0, 0.5)],  # 180deg -> centered stereo in battle
            "m_PreInfinity": 2,
            "m_PostInfinity": 2,
            "m_RotationOrder": 4,
        }
        as_dict["rolloffCustomCurve"] = {
            "m_Curve": [
                _make_curve_kf(0.0, 1.0),
                _make_curve_kf(0.70, 1.0),  # d <= 28: full 100% volume (battle d ~= 10.85)
                _make_curve_kf(0.85, 0.0),  # d >= 34: hard silence (bag/skin d >= 100)
                _make_curve_kf(1.0, 0.0),
            ],
            "m_PreInfinity": 2,
            "m_PostInfinity": 2,
            "m_RotationOrder": 4,
        }
    else:
        as_dict["MinDistance"] = 1.0
        as_dict["MaxDistance"] = 500.0
        as_dict["rolloffMode"] = 0
        as_dict["panLevelCustomCurve"] = {
            "m_Curve": [_make_curve_kf(0.0, 0.0)],  # Pure 2D sound
            "m_PreInfinity": 2,
            "m_PostInfinity": 2,
            "m_RotationOrder": 4,
        }
        as_dict["spreadCustomCurve"] = {
            "m_Curve": [_make_curve_kf(0.0, 0.0)],
            "m_PreInfinity": 2,
            "m_PostInfinity": 2,
            "m_RotationOrder": 4,
        }


def inject_audiosource_into_bundle_bytes(
    game_root: str,
    bundle_bytes: bytes,
    pcm_bytes: bytes,
    sample_rate: int,
    channels: int,
    *,
    clip_name: str = "seerskin_voice",
    volume: float = 1.0,
    battle_only_gate: bool = False,
) -> bytes:
    """Idempotently inject (or replace) a PlayOnAwake AudioSource + PCM16 FSB5 AudioClip on the root GameObject."""
    as_stype, as_dict_tpl, ac_stype, ac_dict_tpl = _get_audio_templates(game_root)
    env = UnityPy.load(bundle_bytes)
    sf = next((f for f in env.file.files.values() if hasattr(f, "objects")), None)
    if sf is None:
        raise SkillFxError("目标 UnityFS Bundle 中缺少 SerializedFile")
    cab_name = next(k for k, v in env.file.files.items() if v is sf)

    # Identify root GameObject (prefer AssetBundle.m_Container[0] target, else first GameObject)
    ab_obj = next((o for o in sf.objects.values() if o.type.name == "AssetBundle"), None)
    root_go = None
    if ab_obj is not None:
        ab_tr = ab_obj.read_typetree()
        for _, info in ab_tr.get("m_Container", []):
            pid = (info.get("asset") or {}).get("m_PathID", 0)
            if pid in sf.objects and sf.objects[pid].type.name == "GameObject":
                root_go = sf.objects[pid]
                break
    if root_go is None:
        root_go = next((o for o in sf.objects.values() if o.type.name == "GameObject"), None)
    if root_go is None:
        raise SkillFxError("目标 Prefab Bundle 中未找到根 GameObject")

    fsb_bytes = lhs.build_pcm16_fsb5(pcm_bytes, int(sample_rate), int(channels))
    n_samples = len(pcm_bytes) // (2 * max(1, int(channels)))
    duration_sec = n_samples / float(sample_rate) if sample_rate > 0 else 0.0

    # Write FSB5 payload into bundle's .resource file (separate custom resource name avoids clobbering existing .resource)
    res_name = f"{cab_name}_seerskin_voice.resource"
    env.file.files[res_name] = _ResourceEntry(fsb_bytes, flags=0)

    # Ensure AudioClip (83) and AudioSource (82) SerializedTypes exist in sf.types
    def _ensure_type_idx(stype_tpl) -> int:
        for i, t in enumerate(sf.types):
            if t.class_id == stype_tpl.class_id and getattr(t, "script_type_index", -1) == getattr(stype_tpl, "script_type_index", -1):
                if getattr(t, "nodes", None):
                    return i
        idx = len(sf.types)
        sf.types.append(copy.copy(stype_tpl))
        return idx

    ac_type_idx = _ensure_type_idx(ac_stype)
    as_type_idx = _ensure_type_idx(as_stype)

    # Check if we already injected an AudioClip named clip_name
    existing_ac = None
    for o in sf.objects.values():
        if o.type.name == "AudioClip":
            tr = o.read_typetree()
            if tr.get("m_Name") == clip_name:
                existing_ac = o
                break

    existing_as = None
    if existing_ac is not None:
        for o in sf.objects.values():
            if o.type.name == "AudioSource":
                tr = o.read_typetree()
                if (tr.get("m_audioClip") or {}).get("m_PathID") == existing_ac.path_id:
                    existing_as = o
                    break

    ac_dict = copy.deepcopy(ac_dict_tpl)
    ac_dict["m_Name"] = clip_name
    ac_dict["m_LoadType"] = 0
    ac_dict["m_Channels"] = int(channels)
    ac_dict["m_Frequency"] = int(sample_rate)
    ac_dict["m_BitsPerSample"] = 16
    ac_dict["m_Length"] = float(duration_sec)
    ac_dict["m_IsTrackerFormat"] = False
    ac_dict["m_Ambisonic"] = False
    ac_dict["m_SubsoundIndex"] = 0
    ac_dict["m_PreloadAudioData"] = True
    ac_dict["m_LoadInBackground"] = False
    ac_dict["m_Legacy3D"] = False
    ac_dict["m_CompressionFormat"] = 0  # PCM
    ac_dict["m_Resource"] = {
        "m_Source": f"archive:/{cab_name}/{res_name}",
        "m_Offset": 0,
        "m_Size": len(fsb_bytes),
    }

    def _add_obj(pid: int, tidx: int, stype_obj: Any, data_dict: Dict[str, Any]):
        proto = copy.copy(root_go)
        proto.path_id = pid
        proto.type_id = tidx
        proto.class_id = stype_obj.class_id
        proto.serialized_type = stype_obj
        proto.type = ClassIDType(stype_obj.class_id)
        proto.save_typetree(data_dict, nodes=stype_obj.nodes)
        sf.objects[pid] = proto
        return proto

    if existing_ac is not None:
        ac_pid = existing_ac.path_id
        existing_ac.save_typetree(ac_dict, nodes=sf.types[ac_type_idx].nodes)
    else:
        ac_pid = 7770001001
        while ac_pid in sf.objects:
            ac_pid += 1
        _add_obj(ac_pid, ac_type_idx, sf.types[ac_type_idx], ac_dict)

    as_dict = copy.deepcopy(as_dict_tpl)
    as_dict["m_GameObject"] = {"m_FileID": 0, "m_PathID": root_go.path_id}
    as_dict["m_Enabled"] = 1
    as_dict["OutputAudioMixerGroup"] = {"m_FileID": 0, "m_PathID": 0}
    as_dict["m_audioClip"] = {"m_FileID": 0, "m_PathID": ac_pid}
    as_dict["m_PlayOnAwake"] = True
    as_dict["m_Volume"] = float(max(0.0, min(1.0, volume)))
    as_dict["m_Pitch"] = 1.0
    as_dict["Loop"] = False
    as_dict["Mute"] = False
    as_dict["Spatialize"] = False
    as_dict["SpatializePostEffects"] = False
    apply_audiosource_spatial_gate(as_dict, battle_only=bool(battle_only_gate))

    if existing_as is not None:
        as_pid = existing_as.path_id
        existing_as.save_typetree(as_dict, nodes=sf.types[as_type_idx].nodes)
    else:
        as_pid = ac_pid + 1
        while as_pid in sf.objects:
            as_pid += 1
        _add_obj(as_pid, as_type_idx, sf.types[as_type_idx], as_dict)

        go_tr = root_go.read_typetree()
        comps = go_tr.get("m_Component", [])
        if not any((c.get("component") or {}).get("m_PathID") == as_pid for c in comps):
            comps.append({"component": {"m_FileID": 0, "m_PathID": as_pid}})
            go_tr["m_Component"] = comps
            root_go.save_typetree(go_tr)

        if ab_obj is not None:
            ab_tr = ab_obj.read_typetree()
            pt = ab_tr.get("m_PreloadTable", [])
            existing_pt_pids = {p.get("m_PathID") for p in pt if p.get("m_FileID", 0) == 0}
            for new_pid in (ac_pid, as_pid):
                if new_pid not in existing_pt_pids:
                    pt.append({"m_FileID": 0, "m_PathID": new_pid})
            ab_tr["m_PreloadTable"] = pt
            for _, info in ab_tr.get("m_Container", []):
                if info.get("preloadIndex", 0) == 0:
                    info["preloadSize"] = len(pt)
            ab_obj.save_typetree(ab_tr)

    return bytes(env.file.save(packer="lz4"))


# ---------------------------------------------------------------------------
# 4. ConfigPackage Parsers: PetFightSkinSkillReplace, moves, hide_moves, monsters
# ---------------------------------------------------------------------------
def _extract_textasset_script(raw: bytes) -> Tuple[int, int, bytes]:
    """Return (script_len_offset, script_start_offset, script_bytes) from Unity TextAsset raw."""
    nlen = struct.unpack_from("<I", raw, 0)[0]
    off = 4 + ((nlen + 3) & ~3)
    dlen = struct.unpack_from("<I", raw, off)[0]
    return off, off + 4, raw[off + 4 : off + 4 + dlen]


def _rebuild_textasset_raw(orig_raw: bytes, new_script: bytes) -> bytes:
    nlen = struct.unpack_from("<I", orig_raw, 0)[0]
    off = 4 + ((nlen + 3) & ~3)
    prefix = orig_raw[:off]
    pad = (-len(new_script)) & 3
    return prefix + struct.pack("<I", len(new_script)) + new_script + (b"\x00" * pad)


def parse_skill_replace_bytes(data: bytes) -> List[Dict[str, Any]]:
    """Exact parser for ConfigPackage/PetFightSkinSkillReplace.bytes."""
    pos = 0
    if not data or data[pos] == 0:
        return []
    pos += 1
    if pos >= len(data) or data[pos] == 0:
        return []
    pos += 1
    cnt = struct.unpack_from("<i", data, pos)[0]
    pos += 4
    items: List[Dict[str, Any]] = []
    for _ in range(cnt):
        petid = struct.unpack_from("<i", data, pos)[0]
        pos += 4
        has_skill = data[pos] != 0
        pos += 1
        skill = None
        if has_skill:
            alen = struct.unpack_from("<H", data, pos)[0]
            pos += 2
            action = data[pos : pos + alen].decode("utf-8", "replace")
            pos += alen
            sid, rid = struct.unpack_from("<ii", data, pos)
            pos += 8
            skill = {"action": action, "id": sid, "replaceId": rid}
        skinid = struct.unpack_from("<i", data, pos)[0]
        pos += 4
        items.append({"petid": petid, "skill": skill, "skinid": skinid})
    if pos != len(data):
        raise SkillFxError(f"PetFightSkinSkillReplace.bytes 解析偏移不一致: {pos} != {len(data)}")
    return items


def serialize_skill_replace_bytes(items: List[Dict[str, Any]]) -> bytes:
    out = bytearray()
    out.append(1)  # hasRoot
    out.append(1)  # hasItems
    out.extend(struct.pack("<i", len(items)))
    for it in items:
        out.extend(struct.pack("<i", int(it.get("petid", 0))))
        sk = it.get("skill")
        if sk is not None:
            out.append(1)
            ab = str(sk.get("action", "")).encode("utf-8")
            out.extend(struct.pack("<H", len(ab)))
            out.extend(ab)
            out.extend(struct.pack("<ii", int(sk.get("id", 0)), int(sk.get("replaceId", 0))))
        else:
            out.append(0)
        out.extend(struct.pack("<i", int(it.get("skinid", 0))))
    return bytes(out)


def _parse_moves_bytes(data: bytes) -> Dict[int, Dict[str, Any]]:
    """Parse ConfigPackage/moves.bytes into {skill_id: {id, name, category, type, power, ordinary}}."""
    pos = 0
    if len(data) < 6 or data[0] == 0:
        return {}
    pos = 1
    if data[pos] == 0:
        return {}
    pos += 1
    if data[pos] == 0:
        return {}
    pos += 1
    cnt = struct.unpack_from("<i", data, pos)[0]
    pos += 4
    moves: Dict[int, Dict[str, Any]] = {}
    for _ in range(cnt):
        if pos + 20 > len(data):
            break
        # Accuracy, AtkNum, AtkType, Category, CritRate (5*i32 = 20B)
        category = struct.unpack_from("<i", data, pos + 12)[0]
        pos += 20
        # FriendSideEffect: bool + [i32 len + i32*len]
        if data[pos]:
            pos += 1
            n = struct.unpack_from("<i", data, pos)[0]
            pos += 4 + n * 4
        else:
            pos += 1
        # FriendSideEffectArg: bool + [i32 len + i32*len]
        if data[pos]:
            pos += 1
            n = struct.unpack_from("<i", data, pos)[0]
            pos += 4 + n * 4
        else:
            pos += 1
        # ID, MaxPP, MonID, MustHit (4*i32 = 16B)
        mid, max_pp, mon_id, must_hit = struct.unpack_from("<iiii", data, pos)
        pos += 16
        # Name: u16 + utf8
        nlen = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        name = data[pos : pos + nlen].decode("utf-8", "replace")
        pos += nlen
        # Power, Priority (2*i32 = 8B)
        power = struct.unpack_from("<i", data, pos)[0]
        pos += 8
        # SideEffect
        if data[pos]:
            pos += 1
            n = struct.unpack_from("<i", data, pos)[0]
            pos += 4 + n * 4
        else:
            pos += 1
        # SideEffectArg
        if data[pos]:
            pos += 1
            n = struct.unpack_from("<i", data, pos)[0]
            pos += 4 + n * 4
        else:
            pos += 1
        # Soercemove, Type (2*i32 = 8B)
        type_id = struct.unpack_from("<i", data, pos + 4)[0]
        pos += 8
        # info: u16 + utf8
        ilen = struct.unpack_from("<H", data, pos)[0]
        pos += 2 + ilen
        # ordinary: i32
        ordinary_off = pos
        ordinary = struct.unpack_from("<i", data, pos)[0]
        pos += 4
        moves[mid] = {
            "id": mid,
            "name": name,
            "category": category,  # 1=物攻, 2=特攻, 4=属性
            "category_label": {1: "物攻", 2: "特攻", 4: "属性"}.get(category, "其他"),
            "type": type_id,
            "power": power,
            "ordinary": ordinary,
            "ordinary_off": ordinary_off,
        }
    return moves


def _parse_hide_moves_bytes(data: bytes) -> Dict[int, List[int]]:
    """Parse ConfigPackage/hide_moves.bytes into {pet_id: [fifth_skill_ids]}."""
    pos = 0
    if len(data) < 6 or data[0] == 0:
        return {}
    pos = 1
    if data[pos] == 0:
        return {}
    pos += 1
    cnt = struct.unpack_from("<i", data, pos)[0]
    pos += 4
    by_pet: Dict[int, List[int]] = {}
    for _ in range(cnt):
        if pos + 8 > len(data):
            break
        mid = struct.unpack_from("<i", data, pos)[0]
        pos += 4
        l1 = struct.unpack_from("<H", data, pos)[0]
        pos += 2 + l1
        l2 = struct.unpack_from("<H", data, pos)[0]
        pos += 2 + l2
        pid = struct.unpack_from("<i", data, pos)[0]
        pos += 4
        if pid > 0 and mid > 0:
            by_pet.setdefault(pid, []).append(mid)
    return by_pet


def _parse_monster_move_ids(raw_textasset: bytes) -> Dict[int, Dict[str, Any]]:
    """Parse monsters.bytes to extract per-monster learnable/extra/sp move IDs."""
    nlen = struct.unpack_from("<I", raw_textasset, 0)[0]
    pos = 4 + ((nlen + 3) & ~3)
    slen = struct.unpack_from("<I", raw_textasset, pos)[0]
    pos += 4
    script_end = pos + slen
    total = struct.unpack_from("<i", raw_textasset, pos + 2)[0]
    pos += 6

    def _read_group(buf: bytes, p: int) -> Tuple[List[int], int]:
        ids: List[int] = []
        if not buf[p]:
            return ids, p + 1
        p += 1
        # AdvMove: flag + cnt * 5*i32 (ID at offset 0? wait: AdvMove/Move/SpMove first i32 is ID)
        if buf[p]:
            p += 1
            c = struct.unpack_from("<i", buf, p)[0]
            p += 4
            for _ in range(c):
                ids.append(struct.unpack_from("<i", buf, p)[0])
                p += 20
        else:
            p += 1
        if buf[p]:
            p += 1
            c = struct.unpack_from("<i", buf, p)[0]
            p += 4
            for _ in range(c):
                ids.append(struct.unpack_from("<i", buf, p)[0])
                p += 16
        else:
            p += 1
        if buf[p]:
            p += 1
            c = struct.unpack_from("<i", buf, p)[0]
            p += 4
            for _ in range(c):
                ids.append(struct.unpack_from("<i", buf, p)[0])
                p += 20
        else:
            p += 1
        return ids, p

    res: Dict[int, Dict[str, Any]] = {}
    for _ in range(total):
        pos += 16
        dlen = struct.unpack_from("<H", raw_textasset, pos)[0]
        pos += 2
        name = raw_textasset[pos : pos + dlen].decode("utf-8", "replace")
        pos += dlen
        pos += 12
        extra_ids, pos = _read_group(raw_textasset, pos)
        pet_id = struct.unpack_from("<i", raw_textasset, pos + 12)[0]
        pos += 16
        learn_ids, pos = _read_group(raw_textasset, pos)
        if raw_textasset[pos]:
            single_id = struct.unpack_from("<i", raw_textasset, pos + 1)[0]
            pos += 17
            if single_id > 0:
                learn_ids.append(single_id)
        else:
            pos += 1
        real_id = struct.unpack_from("<i", raw_textasset, pos + 4)[0]
        pos += 8
        show_extra_ids, pos = _read_group(raw_textasset, pos)
        pos += 8
        sp_extra_ids, pos = _read_group(raw_textasset, pos)
        transform = struct.unpack_from("<i", raw_textasset, pos + 8)[0]
        pos += 28
        res[pet_id] = {
            "id": pet_id,
            "name": name,
            "real_id": real_id,
            "transform": transform,
            "learn_ids": learn_ids,
            "extra_ids": extra_ids + show_extra_ids + sp_extra_ids,
        }
    return res


def _parse_pet_skin_bytes(tb: bytes) -> Tuple[Dict[int, int], Dict[int, str]]:
    """Parse ConfigPackage/pet_skin.bytes -> (skin_pid_to_mon_id, skin_pid_to_name).
    Skin pet IDs use the official `1400000 + skin_id` convention."""
    skin_to_mon: Dict[int, int] = {}
    skin_names: Dict[int, str] = {}
    if len(tb) < 6:
        return skin_to_mon, skin_names
    pos = 2
    cnt = struct.unpack_from("<I", tb, pos)[0]
    pos += 4
    for _ in range(cnt):
        if pos + 4 > len(tb):
            break
        s1len = struct.unpack_from("<H", tb, pos)[0]
        pos += 2 + s1len
        if pos + 2 > len(tb):
            break
        s2len = struct.unpack_from("<H", tb, pos)[0]
        pos += 2 + s2len
        if pos + 14 > len(tb):
            break
        sid, _item_id, mon_id = struct.unpack_from("<III", tb, pos)
        pos += 12
        nlen = struct.unpack_from("<H", tb, pos)[0]
        pos += 2
        if pos + nlen + 29 > len(tb):
            break
        name = tb[pos : pos + nlen].decode("utf-8", errors="replace")
        pos += nlen + 1 + 28  # 1 flag byte + 7 uint32 fields
        if sid > 0 and mon_id > 0:
            spid = 1400000 + int(sid)
            skin_to_mon[spid] = int(mon_id)
            if name:
                skin_names[spid] = name
    return skin_to_mon, skin_names


def _load_skills_db(game_root: str) -> Dict[str, Any]:
    norm = ge.normalize_game_root(game_root)
    _, mp, _, _, cm = ym.load_package_manifest(norm, CFG_PKG)
    _, cc = ym.package_dirs(norm, CFG_PKG)
    _, cd, _ = ym.bundle_cache_paths(cc, cm.bundles[0].fhash)
    mtime = os.path.getmtime(cd) if os.path.isfile(cd) else 0.0
    key = (norm, mtime)
    with _SKILLS_CACHE_LOCK:
        if key in _SKILLS_CACHE:
            return _SKILLS_CACHE[key]

    with open(cd, "rb") as f:
        env = UnityPy.load(f.read())
    moves: Dict[int, Dict[str, Any]] = {}
    hide_moves: Dict[int, List[int]] = {}
    monsters_moves: Dict[int, Dict[str, Any]] = {}
    skin_to_mon: Dict[int, int] = {}
    skin_names: Dict[int, str] = {}
    poly_raw: Optional[bytes] = None
    for o in env.objects:
        if o.type.name != "TextAsset":
            continue
        d = o.read()
        nm = getattr(d, "m_Name", "")
        if nm == "moves":
            _, _, tb = _extract_textasset_script(o.get_raw_data())
            moves = _parse_moves_bytes(tb)
        elif nm == "hide_moves":
            _, _, tb = _extract_textasset_script(o.get_raw_data())
            hide_moves = _parse_hide_moves_bytes(tb)
        elif nm == "monsters":
            monsters_moves = _parse_monster_move_ids(o.get_raw_data())
        elif nm == "pet_skin":
            _, _, tb = _extract_textasset_script(o.get_raw_data())
            skin_to_mon, skin_names = _parse_pet_skin_bytes(tb)
        elif nm == "pet_skin_poly":
            poly_raw = o.get_raw_data()

    # Also map transformed skins in pet_skin_poly (e.g. 2900871 -> 4950)
    if poly_raw:
        try:
            from . import config_tables as ct

            _, _, poly_entries = ct.parse_poly_textasset_raw(poly_raw)
            for rec in poly_entries:
                base_mon = int(rec.mon_id or 0)
                if base_mon > 0:
                    for tok in re.findall(r"\d+", str(rec.replace_id or "")):
                        rpid = int(tok)
                        if rpid > 0 and rpid not in skin_to_mon:
                            skin_to_mon[rpid] = base_mon
        except Exception:
            pass

    # Reverse index: model_pid -> list of classic/reused skins that render using `ppets_<model_pid>`
    # e.g. 3403 -> [{skin_pid: 1400847, owner_mon_id: 4911, ...}], 1400812 -> [{skin_pid: 1400840, owner_mon_id: 4911, ...}]
    reused_by: Dict[int, List[Dict[str, Any]]] = {}
    for m_id, m_ent in monsters_moves.items():
        rid = int(m_ent.get("real_id") or 0)
        if rid <= 0:
            continue
        # Follow real_id up to 3 hops to the ultimate source model ID
        cur = rid
        visited = {m_id, cur}
        for _ in range(2):
            nxt_m = monsters_moves.get(cur)
            nxt_r = int(nxt_m.get("real_id") or 0) if nxt_m else 0
            if nxt_r <= 0 or nxt_r in visited:
                break
            visited.add(nxt_r)
            cur = nxt_r
        own_id = int(skin_to_mon.get(m_id) or m_id)
        root_own_id = int(skin_to_mon.get(cur) or cur)
        if own_id <= 0 or own_id == root_own_id:
            continue
        own_m = monsters_moves.get(own_id)
        if not own_m and not hide_moves.get(own_id):
            continue
        own_name = (own_m.get("name") if own_m else "") or f"#{own_id}"
        sk_name = skin_names.get(m_id) or m_ent.get("name") or f"#{m_id}"
        reused_by.setdefault(cur, []).append(
            {
                "skin_pid": int(m_id),
                "skin_name": sk_name,
                "owner_mon_id": own_id,
                "owner_mon_name": own_name,
            }
        )

    db = {
        "moves": moves,
        "hide_moves": hide_moves,
        "monsters": monsters_moves,
        "skin_to_mon": skin_to_mon,
        "skin_names": skin_names,
        "reused_by": reused_by,
    }
    # Precompute how many monsters own each move ID so we can identify pet-exclusive moves safely
    owner_cnt: Dict[int, int] = {}
    for m_ent in monsters_moves.values():
        for sid in set(m_ent["learn_ids"] + m_ent["extra_ids"]):
            owner_cnt[sid] = owner_cnt.get(sid, 0) + 1
    for sids in hide_moves.values():
        for sid in set(sids):
            owner_cnt[sid] = owner_cnt.get(sid, 0) + 1
    db["move_owners"] = owner_cnt
    with _SKILLS_CACHE_LOCK:
        _SKILLS_CACHE.clear()
        _SKILLS_CACHE[key] = db
    return db


def _resolve_pet_model_pid(
    norm: str, pid_s: str, pm: Optional[ym.ParsedManifest] = None
) -> str:
    """Resolve the actual PetAnimPackage `ppets_<model_pid>` bundle owner for a pet or reused/classic skin.

    If `ppets_<pid_s>` exists directly in PetAnimPackage, return `pid_s`.
    Otherwise follow `monsters.bytes` `real_id` (up to 3 hops, e.g. #1400847 -> #3403, #1400840 -> #1400812)
    until an existing `ppets_<cur>` bundle is found.
    """
    if pm is None:
        _, _, _, _, pm = ym.load_package_manifest(norm, PET_PKG)
    if f"ppets_{pid_s}" in pm.bundle_by_name:
        return pid_s
    try:
        mon_map = _load_skills_db(norm).get("monsters") or {}
        cur = int(pid_s)
        visited = {cur}
        for _ in range(3):
            m = mon_map.get(cur)
            if not m:
                break
            rid = int(m.get("real_id") or 0)
            if rid <= 0 or rid in visited:
                break
            visited.add(rid)
            if f"ppets_{rid}" in pm.bundle_by_name:
                return str(rid)
            cur = rid
    except Exception:
        pass
    return pid_s


def list_pet_skills(game_root: str, pet_id: str) -> Dict[str, Any]:
    """Return a pet's fifth skill(s), learnable/exclusive skills, and existing SwfClipAsset sequences."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise SkillFxError("未找到有效的游戏目录")
    pid_s = _clean_pid(pet_id)
    pid_i = int(pid_s)
    db = _load_skills_db(norm)
    moves = db["moves"]
    hide_moves = db["hide_moves"]
    mon_map = db["monsters"]

    # If pet_id is a skin (1400xxx) or transformed skin (2900xxx), its monsters.bytes stub row has no skills;
    # resolve to the owning base monster ID from pet_skin / pet_skin_poly!
    skin_to_mon = db.get("skin_to_mon") or {}
    skin_names = db.get("skin_names") or {}
    mon_self = mon_map.get(pid_i)
    has_own_skills = bool(
        hide_moves.get(pid_i)
        or (mon_self and (mon_self.get("learn_ids") or mon_self.get("extra_ids")))
    )
    skill_owner_id = pid_i
    if not has_own_skills:
        mapped = skin_to_mon.get(pid_i)
        if mapped:
            skill_owner_id = int(mapped)

    mon = mon_map.get(skill_owner_id)
    # Sort descending so newly released fifth skills (higher skill ID, e.g. #37808 over #32669) always come first!
    fifth_ids = sorted(dict.fromkeys(hide_moves.get(skill_owner_id, [])), reverse=True)
    extra_ids = list(mon["extra_ids"]) if mon else []
    learn_ids = list(mon["learn_ids"]) if mon else []

    # Inspect current ppets_<model_pid> sequences & embedded AudioSource (follows real_id for classic/reused skins)
    _, _, _, _, pm = ym.load_package_manifest(norm, PET_PKG)
    _, pc = ym.package_dirs(norm, PET_PKG)
    model_pid = _resolve_pet_model_pid(norm, pid_s, pm)
    sequences: List[Dict[str, Any]] = []
    has_appear_voice = False
    b = pm.bundle_by_name.get(f"ppets_{model_pid}")
    if b:
        _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
        if os.path.isfile(dp):
            with open(dp, "rb") as f:
                env = UnityPy.load(f.read())
            for o in env.objects:
                if o.type.name == "AudioSource":
                    has_appear_voice = True
                elif o.type.name == "MonoBehaviour":
                    tr = o.read_typetree()
                    if "Sequences" in tr:
                        for sq in tr.get("Sequences", []):
                            lbls = [
                                (fi, lb)
                                for fi, fr in enumerate(sq.get("Frames", []))
                                for lb in fr.get("Labels", [])
                            ]
                            sequences.append(
                                {
                                    "name": sq.get("Name", ""),
                                    "frames": len(sq.get("Frames", [])),
                                    "labels": lbls,
                                }
                            )

    seq_names = {s["name"] for s in sequences}
    seen: set[int] = set()
    skills: List[Dict[str, Any]] = []

    def _add_skill(
        sid: int,
        is_fifth: bool = False,
        is_extra: bool = False,
        *,
        reused_owner_id: int = 0,
        reused_owner_name: str = "",
        reused_skin_id: int = 0,
    ):
        if sid <= 0 or sid in seen:
            return
        seen.add(sid)
        m = moves.get(sid)
        if not m:
            return
        nm = m["name"]
        if reused_owner_id > 0 and reused_owner_name:
            nm = f"{nm} [复用·{reused_owner_name}]"
        entry: Dict[str, Any] = {
            "id": sid,
            "name": nm,
            "category": m["category"],
            "category_label": m["category_label"],
            "power": m["power"],
            "ordinary": m["ordinary"],
            "owners": db.get("move_owners", {}).get(sid, 99),
            "is_fifth": is_fifth,
            "is_extra": is_extra,
            "has_moves_seq": f"moves_{sid}" in seq_names,
        }
        if reused_owner_id > 0:
            entry["reused_owner_id"] = reused_owner_id
            entry["reused_owner_name"] = reused_owner_name
            entry["reused_skin_id"] = reused_skin_id
        skills.append(entry)

    for sid in fifth_ids:
        _add_skill(sid, is_fifth=True)
    for sid in reversed(extra_ids):
        _add_skill(sid, is_extra=True)
    for sid in reversed(learn_ids):
        _add_skill(sid)

    # Also surface skills of other monsters whose classic/reused skins share `ppets_<model_pid>`
    # (e.g. picking #1400812 or #3403 directly still lets players pick #4911's fifth #38419!)
    reused_list = (db.get("reused_by") or {}).get(int(model_pid), []) if model_pid.isdigit() else []
    reused_owners_seen: set[int] = {skill_owner_id}
    for rref in reused_list:
        r_own = int(rref.get("owner_mon_id") or 0)
        if r_own <= 0 or r_own in reused_owners_seen:
            continue
        reused_owners_seen.add(r_own)
        r_mon = mon_map.get(r_own)
        r_name = str(rref.get("owner_mon_name") or (r_mon["name"] if r_mon else f"#{r_own}"))
        r_skin = int(rref.get("skin_pid") or 0)
        for sid in sorted(dict.fromkeys(hide_moves.get(r_own, [])), reverse=True):
            _add_skill(sid, is_fifth=True, reused_owner_id=r_own, reused_owner_name=r_name, reused_skin_id=r_skin)
        if r_mon:
            for sid in reversed(list(r_mon.get("extra_ids") or [])):
                _add_skill(sid, is_extra=True, reused_owner_id=r_own, reused_owner_name=r_name, reused_skin_id=r_skin)
            for sid in reversed(list(r_mon.get("learn_ids") or [])):
                _add_skill(sid, reused_owner_id=r_own, reused_owner_name=r_name, reused_skin_id=r_skin)

    display_name = skin_names.get(pid_i) or (mon["name"] if mon and skill_owner_id == pid_i else f"#{pid_s}")
    return {
        "pet_id": pid_s,
        "pet_name": display_name,
        "base_pet_id": str(skill_owner_id),
        "base_pet_name": mon["name"] if mon else "",
        "model_pid": model_pid,
        "is_reused_model": model_pid != pid_s,
        "reused_by": reused_list,
        "fifth_skill_ids": fifth_ids,
        "skills": skills,
        "sequences": sequences,
        "has_appear_voice": has_appear_voice,
    }


# ---------------------------------------------------------------------------
# 5. State Store & Manifest Helpers
# ---------------------------------------------------------------------------
def _state_path(data_root: str) -> str:
    return os.path.join(data_root, "skill_fx_state.json")


def skill_fx_cache_dir(data_root: str) -> str:
    d = os.path.join(data_root, "skill_fx_cache")
    os.makedirs(d, exist_ok=True)
    return d


def _cache_skill_fx_media(data_root: str, src_path: Optional[str], prefix: str) -> str:
    """Persist a stable copy of user-selected MP4/audio under userdata/skill_fx_cache for weekly auto-reload & preview."""
    p = str(src_path or "").strip()
    if not p or not os.path.isfile(p):
        return ""
    cdir = skill_fx_cache_dir(data_root)
    abs_p = os.path.abspath(p)
    if abs_p.lower().startswith(os.path.abspath(cdir).lower() + os.sep):
        return abs_p
    h = hashlib.md5()
    with open(abs_p, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    ext = os.path.splitext(abs_p)[1].lower() or ".bin"
    safe_pre = re.sub(r"[^A-Za-z0-9_\-]", "_", prefix)
    dst = os.path.join(cdir, f"{safe_pre}_{h.hexdigest()[:10]}{ext}")
    if not os.path.isfile(dst):
        shutil.copy2(abs_p, dst)
    return dst


def _list_native_moves_from_backup(game_root: str, data_root: str, pid_s: str) -> set[str]:
    """Read backup bundle ONCE and return all clean official `moves_*` sequence names (no event_video_)."""
    out: set[str] = set()
    try:
        st = load_skill_fx_state(data_root)
        orig_map = st.get("orig_bundles") or {}
        orig = orig_map.get(f"{PET_PKG}:ppets_{pid_s}")
        if not orig:
            model_pid = _resolve_pet_model_pid(game_root, pid_s)
            orig = orig_map.get(f"{PET_PKG}:ppets_{model_pid}")
        if not orig or not orig.get("orig_fhash"):
            return out
        _, pc = ym.package_dirs(game_root, PET_PKG)
        _, dp, _ = ym.bundle_cache_paths(pc, orig["orig_fhash"])
        if not os.path.isfile(dp):
            return out
        with open(dp, "rb") as f:
            env = UnityPy.load(f.read())
        for o in env.objects:
            if o.type.name != "MonoBehaviour":
                continue
            tr = o.read_typetree()
            if "Sequences" not in tr:
                continue
            for sq in tr.get("Sequences") or []:
                nm = str(sq.get("Name") or "")
                if nm.startswith("moves_") and sq.get("Frames"):
                    has_ev = any(
                        str(lb).startswith("event_video_")
                        for fr in sq.get("Frames") or []
                        for lb in (fr.get("Labels") or [])
                    )
                    if not has_ev:
                        out.add(nm)
            break
    except Exception:
        pass
    return out


def _load_native_moves_seq_from_backup(
    game_root: str, data_root: str, pid_s: str, target_seq_name: str
) -> Optional[Dict[str, Any]]:
    """Look up an unmodified official `moves_<sid>` sequence from orig_bundles backup if available."""
    try:
        st = load_skill_fx_state(data_root)
        orig_map = st.get("orig_bundles") or {}
        orig = orig_map.get(f"{PET_PKG}:ppets_{pid_s}")
        if not orig:
            model_pid = _resolve_pet_model_pid(game_root, pid_s)
            orig = orig_map.get(f"{PET_PKG}:ppets_{model_pid}")
        if not orig or not orig.get("orig_fhash"):
            return None
        _, pc = ym.package_dirs(game_root, PET_PKG)
        _, dp, _ = ym.bundle_cache_paths(pc, orig["orig_fhash"])
        if not os.path.isfile(dp):
            return None
        with open(dp, "rb") as f:
            env = UnityPy.load(f.read())
        for o in env.objects:
            if o.type.name != "MonoBehaviour":
                continue
            tr = o.read_typetree()
            if "Sequences" not in tr:
                continue
            for sq in tr.get("Sequences") or []:
                if sq.get("Name") == target_seq_name and sq.get("Frames"):
                    has_ev = any(
                        str(lb).startswith("event_video_")
                        for fr in sq.get("Frames") or []
                        for lb in (fr.get("Labels") or [])
                    )
                    if not has_ev:
                        return copy.deepcopy(sq)
            break
    except Exception:
        pass
    return None


def load_skill_fx_state(data_root: str) -> Dict[str, Any]:
    p = _state_path(data_root)
    if not os.path.isfile(p):
        return {"battle_video_audio": None, "entries": [], "orig_bundles": {}}
    try:
        with open(p, "r", encoding="utf-8") as f:
            st = json.load(f)
        if not isinstance(st, dict):
            return {"battle_video_audio": None, "entries": [], "orig_bundles": {}}
        st.setdefault("battle_video_audio", None)
        st.setdefault("entries", [])
        st.setdefault("orig_bundles", {})
        return st
    except Exception:
        return {"battle_video_audio": None, "entries": [], "orig_bundles": {}}


def _record_orig_bundle(st: Dict[str, Any], pkg: str, bundle_name: str, orig_fhash: str, orig_fcrc: str, orig_fsize: int) -> Dict[str, Any]:
    ob = st.setdefault("orig_bundles", {})
    key = f"{pkg}:{bundle_name}"
    if key not in ob:
        ob[key] = {
            "orig_fhash": orig_fhash,
            "orig_fcrc": orig_fcrc,
            "orig_fsize": int(orig_fsize),
        }
    return ob[key]


def save_skill_fx_state(data_root: str, st: Dict[str, Any]) -> None:
    ge.atomic_write_json(_state_path(data_root), st)


def _write_cache_bundle(cache_dir: str, data: bytes) -> Tuple[str, str, int]:
    fhash = ym.compute_md5(data)
    fcrc = ym.compute_crc32_hex(data)
    fsize = len(data)
    bdir, dp, ip = ym.bundle_cache_paths(cache_dir, fhash)
    os.makedirs(bdir, exist_ok=True)
    ge.atomic_write_bytes(dp, data)
    ge.atomic_write_bytes(ip, ym.build_cache_info_bytes(fcrc, fsize))
    return fhash, fcrc, fsize


def _ensure_game_writable(game_root: str) -> str:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise SkillFxError("未找到有效的游戏目录")
    proc = ge.detect_running_game_process()
    if proc:
        raise SkillFxError(f"检测到赛尔号游戏（{proc}）正在运行，请先完全关闭游戏后再写入/还原！")
    return norm


# ---------------------------------------------------------------------------
# 6. Feature A: Battle VideoPlayer Direct Audio Switch (game_ui_battle)
# ---------------------------------------------------------------------------
def get_battle_video_audio_status(game_root: str) -> Dict[str, Any]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"enabled": False, "modes": [], "cached": False}
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, dc = ym.package_dirs(norm, DEF_PKG)
    b = dm.bundle_by_name.get("game_ui_battle")
    if not b:
        return {"enabled": False, "modes": [], "cached": False}
    _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
    if not os.path.isfile(dp):
        return {"enabled": False, "modes": [], "cached": False}
    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    modes: List[int] = []
    for o in env.objects:
        if o.type.name == "VideoPlayer":
            tr = o.read_typetree()
            modes.append(int(tr.get("m_AudioOutputMode", 0)))
    return {
        "enabled": bool(modes) and all(m == 2 for m in modes),
        "modes": modes,
        "cached": True,
        "bundle_fhash": b.fhash,
    }


def set_battle_video_audio_enabled(
    game_root: str,
    data_root: str,
    enabled: bool,
    *,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Toggle DefaultPackage/game_ui_battle VideoPlayer m_AudioOutputMode between 2 (Direct) and 0 (None)."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        st = load_skill_fx_state(data_root)
        ver, mp, hp, raw, dm = ym.load_package_manifest(norm, DEF_PKG)
        _, dc = ym.package_dirs(norm, DEF_PKG)
        b = dm.bundle_by_name.get("game_ui_battle")
        if not b:
            raise SkillFxError("DefaultPackage 中未找到 game_ui_battle")
        _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
        if not os.path.isfile(dp):
            dp = _ensure_cached_bundle_path(norm, DEF_PKG, "game_ui_battle")

        rec = st.get("battle_video_audio")
        if not enabled:
            # Restore exact original bytes if we modified it
            if rec and rec.get("orig_fhash"):
                orig_fh = rec["orig_fhash"]
                orig_fc = rec["orig_fcrc"]
                orig_fs = int(rec["orig_fsize"])
                bak = ge.original_bundle_backup_path(data_root, DEF_PKG, orig_fh)
                if os.path.isfile(bak):
                    bdir, dst_d, dst_i = ym.bundle_cache_paths(dc, orig_fh)
                    os.makedirs(bdir, exist_ok=True)
                    ge.atomic_copy_file(bak, dst_d)
                    ge.atomic_write_bytes(dst_i, ym.build_cache_info_bytes(orig_fc, orig_fs))
                    new_raw = ym.patch_manifest_bytes(raw, [(b, orig_fh, orig_fc, orig_fs)])
                    ge.atomic_write_bytes(mp, new_raw)
                    ge.atomic_write_bytes(hp, ym.compute_md5(new_raw).encode("ascii"))
            st["battle_video_audio"] = None
            save_skill_fx_state(data_root, st)
            log("[战斗视频声音] 已还原 game_ui_battle 至官方静音原版")
            return {"enabled": False, "restored": True}

        # Preserve original bundle before modifying
        if not rec or not rec.get("orig_fhash"):
            ge.preserve_original_bundle(data_root, DEF_PKG, b.fhash, dp)
            rec = {
                "version": ver,
                "bundle_name": b.name,
                "orig_fhash": b.fhash,
                "orig_fcrc": b.fcrc,
                "orig_fsize": int(b.fsize),
            }

        with open(dp, "rb") as f:
            env = UnityPy.load(f.read())
        patched = 0
        for o in env.objects:
            if o.type.name == "VideoPlayer":
                tr = o.read_typetree()
                tr["m_AudioOutputMode"] = 2  # VideoAudioOutputMode.Direct
                tr["m_ControlledAudioTrackCount"] = max(1, int(tr.get("m_ControlledAudioTrackCount", 1)))
                tr["m_EnabledAudioTracks"] = [True]
                tr["m_DirectAudioVolumes"] = [1.0]
                tr["m_DirectAudioMutes"] = [False]
                o.save_typetree(tr)
                patched += 1
        if patched == 0:
            raise SkillFxError("game_ui_battle 中未找到 VideoPlayer 组件")

        new_bytes = bytes(env.file.save(packer="lz4"))
        nfh, nfc, nfs = _write_cache_bundle(dc, new_bytes)
        new_raw = ym.patch_manifest_bytes(raw, [(b, nfh, nfc, nfs)])
        ge.atomic_write_bytes(mp, new_raw)
        ge.atomic_write_bytes(hp, ym.compute_md5(new_raw).encode("ascii"))

        rec["new_fhash"] = nfh
        rec["updated_at"] = _now_str()
        st["battle_video_audio"] = rec
        save_skill_fx_state(data_root, st)
        # Keep co-resident MediaUI `game_ui_battle` sprite edits in sync since we patched in-place on live bundle!
        try:
            mui_p = os.path.join(data_root, "media_ui_state.json")
            if os.path.isfile(mui_p):
                mst = ge.read_json(mui_p, {})
                changed_mui = False
                for me_item in mst.get("entries") or []:
                    if str(me_item.get("bundle_name") or "") == "game_ui_battle" and me_item.get("new_fhash") == b.fhash:
                        me_item["new_fhash"] = nfh
                        changed_mui = True
                if changed_mui:
                    ge.atomic_write_json(mui_p, mst)
        except Exception:
            pass
        log(f"[战斗视频声音] 已开启 game_ui_battle 直出音频（修改 {patched} 个 VideoPlayer -> Direct）")
        return {"enabled": True, "patched": patched, "new_fhash": nfh}


# ---------------------------------------------------------------------------
# 7. Feature B: Same-Pet Skill Action Rebind & Skin-Swap `moves_*` Inheritance
# ---------------------------------------------------------------------------
def rewrite_pet_bundle_inherit_moves(
    bundle_bytes: bytes,
    target_fifth_skill_id: int,
) -> Tuple[bytes, List[str]]:
    """In a skin bundle being applied to target_pid, clone any existing `moves_*` / `sa5`
    sequences to `moves_<target_fifth_skill_id>` (supporting `_1/_2` variants)."""
    if target_fifth_skill_id <= 0:
        return bundle_bytes, []
    env = UnityPy.load(bundle_bytes)
    added: List[str] = []
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        tr = o.read_typetree()
        if "Sequences" not in tr:
            continue
        seqs = tr.get("Sequences", [])
        existing_names = {s.get("Name", "") for s in seqs}
        target_name = f"moves_{target_fifth_skill_id}"
        if target_name in existing_names:
            continue
        # Find source exclusive sequences: moves_<id>, moves_<id>_1, sa5
        src_moves = [s for s in seqs if re.match(r"^moves_\d+(_\d+)?$", s.get("Name", ""))]
        if not src_moves:
            src_moves = [s for s in seqs if s.get("Name", "") == "sa5"]
        if not src_moves:
            continue
        if len(src_moves) == 1:
            cloned = copy.deepcopy(src_moves[0])
            cloned["Name"] = target_name
            seqs.append(cloned)
            added.append(f"{src_moves[0].get('Name')} -> {target_name}")
        else:
            for idx, sm in enumerate(src_moves, 1):
                nm = target_name if idx == 1 else f"{target_name}_{idx - 1}"
                if nm in existing_names:
                    continue
                cloned = copy.deepcopy(sm)
                cloned["Name"] = nm
                seqs.append(cloned)
                added.append(f"{sm.get('Name')} -> {nm}")
        if added:
            tr["Sequences"] = seqs
            o.save_typetree(tr)
        break
    if not added:
        return bundle_bytes, []
    return bytes(env.file.save(packer="lz4")), added


def _build_virtual_videoclip_bundle(
    game_root: str,
    pet_id: str,
    video_name: str,
    mp4_bytes: bytes,
    *,
    extra_alias_pids: Optional[Sequence[str]] = None,
) -> Tuple[bytes, str, str, List[str]]:
    """Package an arbitrary MP4 into a standalone UnityFS VideoClip bundle matching official pgame_videos_* layout.

    When `extra_alias_pids` is provided (e.g. reused skin's `model_pid` and owning `base_pet_id`),
    registers all unique `Assets/Game/Videos/<pid>/<video_name>.mp4` aliases in `AssetBundle.m_Container`
    pointing to the exact same embedded VideoClip (zero extra MP4 bytes).
    """
    # Load an official pgame_videos_* bundle as template
    _, _, _, _, pm = ym.load_package_manifest(game_root, PET_PKG)
    _, pc = ym.package_dirs(game_root, PET_PKG)
    tpl_b = None
    for cand in ("pgame_videos_4853", "pgame_videos_4706", "pgame_videos_1400691"):
        b = pm.bundle_by_name.get(cand)
        if b:
            _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
            if os.path.isfile(dp):
                tpl_b = (b, dp)
                break
    if tpl_b is None:
        dp = _ensure_cached_bundle_path(game_root, PET_PKG, "pgame_videos_1400691")
        tpl_b = (pm.bundle_by_name["pgame_videos_1400691"], dp)

    with open(tpl_b[1], "rb") as f:
        env = UnityPy.load(f.read())

    # Extract basic video FPS / frame count / audio tracks from MP4 boxes
    fps = 30.0
    frame_cnt = 90
    aud_ch: List[int] = []
    aud_sr: List[int] = []
    try:
        pos = 0
        moov_pos = mp4_bytes.find(b"moov")
        if moov_pos >= 4:
            msz = struct.unpack_from(">I", mp4_bytes, moov_pos - 4)[0]
            moov = mp4_bytes[moov_pos + 4 : moov_pos - 4 + msz]
            # scan traks
            p = 0
            while p + 8 <= len(moov):
                sz, bt = struct.unpack_from(">I4s", moov, p)
                if sz < 8 or p + sz > len(moov):
                    break
                if bt == b"trak":
                    tk = moov[p + 8 : p + sz]
                    if b"vide" in tk:
                        stsz_i = tk.find(b"stsz")
                        if stsz_i >= 0 and stsz_i + 16 <= len(tk):
                            frame_cnt = struct.unpack_from(">I", tk, stsz_i + 12)[0] or frame_cnt
                        mdhd_i = tk.find(b"mdhd")
                        if mdhd_i >= 0 and mdhd_i + 24 <= len(tk):
                            ver = tk[mdhd_i + 4]
                            if ver == 0:
                                ts, dur = struct.unpack_from(">II", tk, mdhd_i + 16)
                            else:
                                ts = struct.unpack_from(">I", tk, mdhd_i + 24)[0]
                                dur = struct.unpack_from(">Q", tk, mdhd_i + 28)[0]
                            sec = dur / float(ts) if ts else 0
                            if sec > 0 and frame_cnt > 0:
                                fps = round(frame_cnt / sec, 3)
                    elif b"soun" in tk:
                        mp4a_i = tk.find(b"mp4a")
                        ch = 2
                        sr = 48000
                        if mp4a_i >= 0 and mp4a_i + 32 <= len(tk):
                            ch = struct.unpack_from(">H", tk, mp4a_i + 20)[0] or 2
                            sr = struct.unpack_from(">H", tk, mp4a_i + 28)[0] or 48000
                        aud_ch.append(ch)
                        aud_sr.append(sr)
                p += sz
    except Exception:
        pass

    alias_pids: List[str] = []
    for cand_p in [str(pet_id)] + [str(x) for x in (extra_alias_pids or [])]:
        cs = cand_p.strip()
        if cs and cs.isdigit() and int(cs) > 0 and cs not in alias_pids:
            alias_pids.append(cs)
    all_asset_paths = [f"Assets/Game/Videos/{p}/{video_name}.mp4" for p in alias_pids]
    asset_path = all_asset_paths[0]
    bundle_name = f"seerskin_vid_{pet_id}_{video_name}".lower()
    new_cab = "CAB-" + hashlib.md5(f"{bundle_name}_{len(mp4_bytes)}".encode()).hexdigest()
    new_res_name = f"{new_cab}.resource"

    # Rename internal CAB and .resource to avoid Unity duplicate-CAB collision
    old_sf_key = next(k for k, v in env.file.files.items() if hasattr(v, "objects"))
    old_res_key = next((k for k in env.file.files.keys() if k.endswith(".resource")), None)
    sf = env.file.files.pop(old_sf_key)
    if old_res_key:
        env.file.files.pop(old_res_key)
    env.file.files[new_cab] = sf
    env.file.files[new_res_name] = _ResourceEntry(mp4_bytes, flags=0)

    for o in sf.objects.values():
        if o.type.name == "VideoClip":
            tr = o.read_typetree()
            tr["m_Name"] = video_name
            tr["m_OriginalPath"] = asset_path
            tr["m_FrameRate"] = float(fps)
            tr["m_FrameCount"] = int(frame_cnt)
            tr["m_AudioChannelCount"] = aud_ch
            tr["m_AudioSampleRate"] = aud_sr
            tr["m_ExternalResources"] = {
                "m_Source": f"archive:/{new_cab}/{new_res_name}",
                "m_Offset": 0,
                "m_Size": len(mp4_bytes),
            }
            o.save_typetree(tr)
        elif o.type.name == "AssetBundle":
            tr = o.read_typetree()
            tr["m_Name"] = bundle_name
            tr["m_AssetBundleName"] = bundle_name
            orig_cont = tr.get("m_Container", [])
            new_cont = []
            if orig_cont:
                first_info = orig_cont[0][1]
                for ap in all_asset_paths:
                    new_cont.append((ap.lower(), copy.deepcopy(first_info)))
            tr["m_Container"] = new_cont
            o.save_typetree(tr)

    return bytes(env.file.save(packer="lz4")), bundle_name, asset_path, all_asset_paths


def _build_virtual_skill_voice_bundle(
    game_root: str,
    bundle_tag: str,
    asset_paths: List[str],
    pcm_bytes: bytes,
    sample_rate: int,
    channels: int,
    *,
    speed_guard: float = 2.0,
) -> Tuple[bytes, str, List[str]]:
    """Build a tiny transparent .skill.prefab UnityFS bundle containing a blank SwfClip
    lasting `dur_sec * speed_guard` (prevents 2x/3x battle speed from cutting off voice!)
    + an embedded 2D PlayOnAwake AudioSource. Supports multiple skill asset_paths in one bundle."""
    # Borrow a small existing ppets bundle as clean FTRuntime SwfClip + SwfClipController prefab skeleton
    _, _, _, _, pm = ym.load_package_manifest(game_root, PET_PKG)
    _, pc = ym.package_dirs(game_root, PET_PKG)
    tpl_path = None
    cands = sorted(
        (b for b in pm.bundles if b.name.startswith("ppets_") and 20_000 < b.fsize < 2_500_000),
        key=lambda x: x.fsize,
    )
    for b in cands:
        _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
        if os.path.isfile(dp):
            tpl_path = dp
            break
    if not tpl_path:
        raise SkillFxError("本地未找到可用的 SwfClip 基础模板包")

    with open(tpl_path, "rb") as f:
        env = UnityPy.load(f.read())

    sf = next(f for f in env.file.files.values() if hasattr(f, "objects"))
    old_cab = next(k for k, v in env.file.files.items() if v is sf)
    safe_tag = re.sub(r"[^A-Za-z0-9_]", "_", str(bundle_tag)).lower()
    bundle_name = f"seerskin_skillvoice_{safe_tag}"
    new_cab = "CAB-" + hashlib.md5(f"{bundle_name}_{len(pcm_bytes)}_{speed_guard}".encode()).hexdigest()

    env.file.files.pop(old_cab)
    for k in list(env.file.files.keys()):
        if k.endswith(".resS") or k.endswith(".resource"):
            env.file.files.pop(k)
    env.file.files[new_cab] = sf

    n_samples = len(pcm_bytes) // (2 * max(1, int(channels)))
    dur_sec = n_samples / float(sample_rate) if sample_rate > 0 else 1.0
    # Multiply by speed_guard matching the player's actual battle GameSpeed (official PVE: 1x/2x/5x/10x, PVP: 1x/2x)
    # so BaseSkillAnimator fires action_end (damage popup + turn end) right as the voice finishes!
    guard = max(0.5, min(10.0, float(speed_guard or 2.0)))
    fps = 25.0
    hold_frames = max(6, min(600, int(round(dur_sec * fps * guard))))

    from PIL import Image
    from UnityPy.enums import TextureFormat

    tiny_im = Image.new("RGBA", (4, 4), (0, 0, 0, 0))
    for o in sf.objects.values():
        if o.type.name == "Texture2D":
            tex = o.read()
            tex.set_image(tiny_im, target_format=TextureFormat.RGBA32)
            tex.save()
        elif o.type.name == "GameObject":
            tr = o.read_typetree()
            tr["m_Name"] = f"{safe_tag}.skill"
            o.save_typetree(tr)
        elif o.type.name == "AssetBundle":
            tr = o.read_typetree()
            tr["m_Name"] = bundle_name
            tr["m_AssetBundleName"] = bundle_name
            first_info = tr.get("m_Container", [("", {})])[0][1]
            tr["m_Container"] = [(ap.lower(), copy.deepcopy(first_info)) for ap in asset_paths]
            o.save_typetree(tr)
        elif o.type.name == "MonoBehaviour":
            tr = o.read_typetree()
            if "Sequences" in tr:
                frames = []
                for fi in range(hold_frames):
                    lbls: List[str] = []
                    if fi == 0:
                        lbls.append("action_hit")
                    if fi == hold_frames - 1:
                        lbls.append("action_end")
                    frames.append(
                        {
                            "Labels": lbls,
                            "MeshData": {
                                "SubMeshes": [],
                                "Vertices": [],
                                "UVs": [],
                                "AddColors": [],
                                "MulColors": [],
                            },
                            "Materials": [],
                        }
                    )
                tr["m_Name"] = f"{safe_tag}.skill"
                tr["FrameRate"] = float(fps)
                tr["Sequences"] = [{"Name": "Default", "Frames": frames}]
                o.save_typetree(tr)
            elif "_sequence" in tr and "_clip" in tr:
                tr["_sequence"] = "Default"
                tr["_currentFrame"] = 0
                o.save_typetree(tr)
            elif "sequence" in tr and "clip" in tr:
                tr["sequence"] = "Default"
                o.save_typetree(tr)

    base_bytes = bytes(env.file.save(packer="lz4"))
    voiced_bytes = inject_audiosource_into_bundle_bytes(
        game_root,
        base_bytes,
        pcm_bytes,
        sample_rate,
        channels,
        clip_name=f"skill_voice_{safe_tag}",
        volume=1.0,
    )
    return voiced_bytes, bundle_name, list(asset_paths)


# ---------------------------------------------------------------------------
# 8. High-Level Install & Restore APIs
# ---------------------------------------------------------------------------
def _apply_pet_bundle_patch(
    norm: str,
    data_root: str,
    pid_s: str,
    mutator: Callable[[bytes], bytes],
    *,
    extra_bundles: Optional[List[Tuple[str, str, str, int]]] = None,
    extra_assets: Optional[List[Tuple[str, str]]] = None,
) -> Dict[str, Any]:
    """Patch ppets_<model_pid> in PetAnimPackage (auto-following real_id for classic/reused skins)."""
    ver, mp, hp, raw, pm = ym.load_package_manifest(norm, PET_PKG)
    _, pc = ym.package_dirs(norm, PET_PKG)
    model_pid = _resolve_pet_model_pid(norm, pid_s, pm)
    b = pm.bundle_by_name.get(f"ppets_{model_pid}")
    if not b:
        raise SkillFxError(f"PetAnimPackage 中未找到精灵 #{pid_s} 的模型包 ppets_{model_pid}")
    _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
    if not os.path.isfile(dp):
        dp = _ensure_cached_bundle_path(norm, PET_PKG, b.name)
    ge.preserve_original_bundle(data_root, PET_PKG, b.fhash, dp)

    with open(dp, "rb") as f:
        cur_bytes = f.read()
    new_bytes = mutator(cur_bytes)
    nfh, nfc, nfs = _write_cache_bundle(pc, new_bytes)

    bundle_updates: Dict[str, Tuple[str, str, int]] = {b.name: (nfh, nfc, nfs)}
    new_extra_bundles: List[ym.BundleRecord] = []
    new_extra_assets: List[ym.AssetRecord] = []
    remove_bnames: set[str] = set()
    remove_apaths: set[str] = set()

    if extra_bundles:
        next_idx = len(pm.bundles)
        bname_to_idx: Dict[str, int] = {}
        for eb_name, eb_fh, eb_fc, eb_fs in extra_bundles:
            if eb_name in pm.bundle_by_name:
                bundle_updates[eb_name] = (eb_fh, eb_fc, eb_fs)
                bname_to_idx[eb_name] = pm.bundle_by_name[eb_name].index
            else:
                rec = ym.BundleRecord(
                    index=next_idx,
                    name=eb_name,
                    unity_crc=0,
                    fhash=eb_fh,
                    fcrc=eb_fc,
                    fsize=eb_fs,
                    is_raw=False,
                    load_method=0,
                    tags=[],
                    ref_ids=[],
                    off=0,
                    fhash_off=0,
                    fcrc_off=0,
                    fsize_off=0,
                )
                new_extra_bundles.append(rec)
                bname_to_idx[eb_name] = next_idx
                next_idx += 1
        for apath, eb_name in (extra_assets or []):
            if pm.find_asset(apath):
                remove_apaths.add(apath.lower())
            new_extra_assets.append(
                ym.AssetRecord(
                    address="",
                    asset_path=apath,
                    asset_guid="",
                    bundle_id=bname_to_idx[eb_name],
                    depend_ids=[],
                )
            )

    if new_extra_bundles or new_extra_assets or remove_apaths:
        new_raw = ym.rebuild_manifest_bytes(
            pm,
            bundle_updates=bundle_updates,
            extra_bundles=new_extra_bundles,
            extra_assets=new_extra_assets,
            remove_asset_paths_lower=remove_apaths or None,
        )
    else:
        new_raw = ym.patch_manifest_bytes(raw, [(b, nfh, nfc, nfs)])
    ge.atomic_write_bytes(mp, new_raw)
    ge.atomic_write_bytes(hp, ym.compute_md5(new_raw).encode("ascii"))
    return {
        "version": ver,
        "bundle_name": b.name,
        "model_pid": model_pid,
        "orig_fhash": b.fhash,
        "orig_fcrc": b.fcrc,
        "orig_fsize": int(b.fsize),
        "new_fhash": nfh,
    }


def bind_pet_skill_action(
    game_root: str,
    data_root: str,
    pet_id: str,
    skill_id: int,
    source_seq: str,
    *,
    extra_seqs: Optional[List[str]] = None,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Bind `moves_<skill_id>` (and optional `_1/_2` random variants) inside ppets_<pet_id>."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        pid_s = _clean_pid(pet_id)
        sid = _clean_sid(skill_id)
        seq_list = [s.strip() for s in ([source_seq] + list(extra_seqs or [])) if s and s.strip()]
        if not seq_list:
            raise SkillFxError("请至少选择一个源动作序列")

        def _mut(bbytes: bytes) -> bytes:
            env = UnityPy.load(bbytes)
            for o in env.objects:
                if o.type.name != "MonoBehaviour":
                    continue
                tr = o.read_typetree()
                if "Sequences" not in tr:
                    continue
                seqs = tr.get("Sequences", [])
                by_name = {s.get("Name", ""): s for s in seqs}
                for sn in seq_list:
                    if sn not in by_name:
                        raise SkillFxError(f"精灵 #{pid_s} 模型包中不存在动作序列 {sn!r}")
                # Remove old moves_<sid> and moves_<sid>_*
                pat = re.compile(rf"^moves_{sid}(_\d+)?$")
                seqs = [s for s in seqs if not pat.match(s.get("Name", ""))]
                for idx, sn in enumerate(seq_list):
                    cloned = copy.deepcopy(by_name[sn])
                    cloned["Name"] = f"moves_{sid}" if idx == 0 else f"moves_{sid}_{idx}"
                    seqs.append(cloned)
                tr["Sequences"] = seqs
                o.save_typetree(tr)
                return bytes(env.file.save(packer="lz4"))
            raise SkillFxError(f"精灵 #{pid_s} 中未找到 SwfClipAsset")

        res = _apply_pet_bundle_patch(norm, data_root, pid_s, _mut)
        st = load_skill_fx_state(data_root)
        orig_rec = _record_orig_bundle(st, PET_PKG, res["bundle_name"], res["orig_fhash"], res["orig_fcrc"], res["orig_fsize"])
        res.update(orig_rec)
        eid = f"action_{pid_s}_{sid}"
        st["entries"] = [e for e in st["entries"] if e.get("id") != eid]
        st["entries"].append(
            {
                "id": eid,
                "kind": "skill_action",
                "pet_id": pid_s,
                "skill_id": sid,
                "source_seqs": seq_list,
                "pet_patch": res,
                "updated_at": _now_str(),
            }
        )
        save_skill_fx_state(data_root, st)
        log(f"[技能动作改绑] 已将 #{pid_s} 技能 #{sid} 绑定至 {seq_list}")
        return {"id": eid, "pet_id": pid_s, "skill_id": sid, "source_seqs": seq_list}


def install_pet_skill_video(
    game_root: str,
    data_root: str,
    pet_id: str,
    skill_id: int,
    mp4_path: str,
    *,
    source_seq: str = "__hit_tail__:auto",
    trigger_frame: int = 0,
    enable_audio: bool = True,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Bind a custom HD MP4 (with optional AAC voice/SFX) to `moves_<skill_id>` via `event_video_s<skill_id>`.

    `source_seq` supports:
    - `"__instant__"` (default): 8-frame clean finisher (frame 0 = video, frame 1 = action_hit, frame 7 = action_end),
      so damage pops immediately when the video finishes (~0.3s, zero idle standing!).
    - `"__hit_tail__:auto"` or `"__hit_tail__:<seq>"`: skips long wind-up and keeps only the hit-strike & recovery tail.
    - Literal sequence name (`"attack"`, `"sa"`, `"cp"`, etc., or `"auto"` matched to skill category): full animation after video.
    """
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        pid_s = _clean_pid(pet_id)
        sid = _clean_sid(skill_id)
        if not os.path.isfile(mp4_path):
            raise SkillFxError(f"MP4 视频文件不存在: {mp4_path}")
        with open(mp4_path, "rb") as f:
            mp4_bytes = f.read()
        if b"ftyp" not in mp4_bytes[:64]:
            raise SkillFxError("所选文件不是有效的 MP4 视频")

        # Resolve preferred base sequence matching the skill's actual category (物攻->attack, 特攻->sa, 属性->cp)
        pref_seq_by_cat = "sa"
        skill_owner_id = int(pid_s)
        reused_refs: List[Dict[str, Any]] = []
        model_pid = _resolve_pet_model_pid(norm, pid_s)
        is_cross_owner_skill = False
        try:
            db_s = _load_skills_db(norm)
            mv = (db_s.get("moves") or {}).get(sid)
            if mv:
                cat = int(mv.get("category", 0) or 0)
                if cat == 1:
                    pref_seq_by_cat = "attack"
                elif cat == 2:
                    pref_seq_by_cat = "sa"
                elif cat == 4:
                    pref_seq_by_cat = "cp"
            mapped_mon = (db_s.get("skin_to_mon") or {}).get(int(pid_s))
            if mapped_mon:
                skill_owner_id = int(mapped_mon)
            if model_pid.isdigit():
                reused_refs = list((db_s.get("reused_by") or {}).get(int(model_pid), []))
            # Check if `sid` belongs to one of the monsters reusing this model rather than `skill_owner_id`
            own_hide = set((db_s.get("hide_moves") or {}).get(skill_owner_id, []))
            own_m = (db_s.get("monsters") or {}).get(skill_owner_id) or {}
            own_all = own_hide | set(own_m.get("learn_ids") or []) | set(own_m.get("extra_ids") or [])
            if sid not in own_all and reused_refs:
                is_cross_owner_skill = True
        except Exception:
            pass

        # Reused/classic skins (e.g. #1400847 -> ppets_3403, #1400840 -> ppets_1400812) or cross-owner bindings on
        # a shared source model use a skin-scoped video_name (`s<sid>_k<pid_s>`) + multi-alias AssetPaths covering
        # {pid_s, model_pid, owner_mon_id, all reusing skin/owner IDs} so they hit 100% and never overwrite base pet!
        video_name = f"s{sid}" if (model_pid == pid_s and not is_cross_owner_skill) else f"s{sid}_k{pid_s}"
        alias_cands = [model_pid, str(skill_owner_id)]
        for rref in reused_refs:
            alias_cands.append(str(rref.get("skin_pid") or ""))
            alias_cands.append(str(rref.get("owner_mon_id") or ""))
        alias_pids: List[str] = []
        for c in alias_cands:
            if c and c.isdigit() and int(c) > 0 and c != pid_s and c not in alias_pids:
                alias_pids.append(c)
        mp4_cached = _cache_skill_fx_media(data_root, mp4_path, f"vid_{pid_s}_{sid}")
        v_bytes, v_bname, v_apath, v_all_apaths = _build_virtual_videoclip_bundle(
            norm, pid_s, video_name, mp4_bytes, extra_alias_pids=alias_pids
        )
        _, pc = ym.package_dirs(norm, PET_PKG)
        vfh, vfc, vfs = _write_cache_bundle(pc, v_bytes)

        req_seq = str(source_seq or "__hit_tail__:auto").strip()
        native_moves_bak = _load_native_moves_seq_from_backup(norm, data_root, pid_s, f"moves_{sid}")

        def _pick_seq(by_name: Dict[str, Any], seqs_list: List[Dict[str, Any]], wanted: str) -> Optional[Dict[str, Any]]:
            for cand in (wanted, pref_seq_by_cat, "attack", "sa", "cp"):
                if cand and cand in by_name:
                    return by_name[cand]
            return seqs_list[0] if seqs_list else None

        def _find_clean_native_moves(by_name: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            if native_moves_bak:
                return copy.deepcopy(native_moves_bak)
            cur = by_name.get(f"moves_{sid}")
            if cur and cur.get("Frames"):
                has_ev = any(
                    str(lb).startswith("event_video_")
                    for fr in cur.get("Frames") or []
                    for lb in (fr.get("Labels") or [])
                )
                if not has_ev:
                    return copy.deepcopy(cur)
            return None

        def _mut(bbytes: bytes) -> bytes:
            env = UnityPy.load(bbytes)
            for o in env.objects:
                if o.type.name != "MonoBehaviour":
                    continue
                tr = o.read_typetree()
                if "Sequences" not in tr:
                    continue
                seqs = tr.get("Sequences", [])
                by_name = {s.get("Name", ""): s for s in seqs}
                ev_lbl = f"event_video_{video_name}"

                if req_seq == "__instant__":
                    base = by_name.get("standby") or _pick_seq(by_name, seqs, pref_seq_by_cat)
                    if not base or not base.get("Frames"):
                        raise SkillFxError(f"精灵 #{pid_s} 模型包没有可用的基础动作序列")
                    src_frames = base["Frames"]
                    cloned = copy.deepcopy(base)
                    cloned["Name"] = f"moves_{sid}"
                    out_frames = [copy.deepcopy(src_frames[min(i, len(src_frames) - 1)]) for i in range(8)]
                    for fr in out_frames:
                        fr["Labels"] = []
                    out_frames[0]["Labels"] = [ev_lbl]
                    out_frames[1]["Labels"] = ["action_hit"]
                    out_frames[-1]["Labels"] = ["action_end"]
                    cloned["Frames"] = out_frames
                elif req_seq.startswith("__hit_tail__:"):
                    raw_target = req_seq.split(":", 1)[1].strip()
                    base = None
                    if not raw_target or raw_target in ("auto", "native_moves"):
                        base = _find_clean_native_moves(by_name)
                        if not base:
                            raw_target = pref_seq_by_cat
                    if not base:
                        base = _pick_seq(by_name, seqs, raw_target)
                    if not base or not base.get("Frames"):
                        raise SkillFxError(f"精灵 #{pid_s} 模型包没有可用的基础动作序列")
                    cloned = copy.deepcopy(base)
                    cloned["Name"] = f"moves_{sid}"
                    frames = cloned.get("Frames", [])
                    hit_idx = next(
                        (i for i, fr in enumerate(frames) if "action_hit" in (fr.get("Labels") or [])),
                        max(0, len(frames) // 2),
                    )
                    start = max(0, hit_idx - 5)
                    sliced = frames[start:]
                    if len(sliced) < 4:
                        sliced = frames[-min(len(frames), 8) :]
                    for fr in sliced:
                        fr["Labels"] = [lb for lb in fr.get("Labels", []) if not str(lb).startswith("event_video_")]
                    if ev_lbl not in sliced[0]["Labels"]:
                        sliced[0]["Labels"].insert(0, ev_lbl)
                    if not any("action_hit" in (fr.get("Labels") or []) for fr in sliced):
                        sliced[min(1, len(sliced) - 1)]["Labels"].append("action_hit")
                    if "action_end" not in sliced[-1]["Labels"]:
                        sliced[-1]["Labels"].append("action_end")
                    cloned["Frames"] = sliced
                else:
                    wanted = pref_seq_by_cat if req_seq in ("", "auto") else req_seq
                    base = _find_clean_native_moves(by_name) if wanted == "native_moves" else _pick_seq(by_name, seqs, wanted)
                    if not base:
                        base = _pick_seq(by_name, seqs, pref_seq_by_cat)
                    if not base:
                        raise SkillFxError(f"精灵 #{pid_s} 模型包没有可用的基础动作序列")
                    cloned = copy.deepcopy(base)
                    cloned["Name"] = f"moves_{sid}"
                    frames = cloned.get("Frames", [])
                    if not frames:
                        raise SkillFxError("源动作序列帧数为 0")
                    for fr in frames:
                        fr["Labels"] = [lb for lb in fr.get("Labels", []) if not str(lb).startswith("event_video_")]
                    tf = max(0, min(len(frames) - 1, int(trigger_frame)))
                    if ev_lbl not in frames[tf]["Labels"]:
                        frames[tf]["Labels"].insert(0, ev_lbl)
                    if not any("action_hit" in (fr.get("Labels") or []) for fr in frames):
                        frames[min(tf + 1, len(frames) - 1)]["Labels"].append("action_hit")
                    if "action_end" not in frames[-1]["Labels"]:
                        frames[-1]["Labels"].append("action_end")

                seqs = [s for s in seqs if s.get("Name") != f"moves_{sid}"]
                seqs.append(cloned)
                tr["Sequences"] = seqs
                o.save_typetree(tr)
                return bytes(env.file.save(packer="lz4"))
            raise SkillFxError(f"精灵 #{pid_s} 中未找到 SwfClipAsset")

        res = _apply_pet_bundle_patch(
            norm,
            data_root,
            pid_s,
            _mut,
            extra_bundles=[(v_bname, vfh, vfc, vfs)],
            extra_assets=[(ap, v_bname) for ap in v_all_apaths],
        )

        audio_enabled = False
        if enable_audio:
            cur_st = get_battle_video_audio_status(norm)
            if not cur_st.get("enabled"):
                set_battle_video_audio_enabled(norm, data_root, True, log=log)
            audio_enabled = True

        st = load_skill_fx_state(data_root)
        orig_rec = _record_orig_bundle(st, PET_PKG, res["bundle_name"], res["orig_fhash"], res["orig_fcrc"], res["orig_fsize"])
        res.update(orig_rec)
        eid = f"video_{pid_s}_{sid}"
        st["entries"] = [e for e in st["entries"] if e.get("id") != eid]
        st["entries"].append(
            {
                "id": eid,
                "kind": "skill_video",
                "pet_id": pid_s,
                "model_pid": model_pid,
                "skill_id": sid,
                "source_seq": req_seq,
                "trigger_frame": int(trigger_frame),
                "enable_audio": bool(enable_audio),
                "mp4_name": os.path.basename(mp4_path),
                "mp4_cache_path": mp4_cached,
                "video_name": video_name,
                "video_bundle": v_bname,
                "video_asset": v_apath,
                "video_assets": v_all_apaths,
                "video_fhash": vfh,
                "pet_patch": res,
                "updated_at": _now_str(),
            }
        )
        save_skill_fx_state(data_root, st)
        reuse_note = f"，穿透复用模型 ppets_{model_pid}" if model_pid != pid_s else ""
        log(f"[视频大招] 已为 #{pid_s} 技能 #{sid} 绑定视频 {os.path.basename(mp4_path)}（衔接模式: {req_seq}{reuse_note}，{vfs:,} B）")
        return {
            "id": eid,
            "pet_id": pid_s,
            "model_pid": model_pid,
            "skill_id": sid,
            "video_asset": v_apath,
            "video_assets": v_all_apaths,
            "video_bundle": v_bname,
            "battle_audio_enabled": audio_enabled,
        }


def _patch_skill_replace_config(
    norm: str,
    data_root: str,
    pet_id_int: int,
    skill_id: int,
    replace_id: int,
    action_name: str = "",
    *,
    remove: bool = False,
) -> Dict[str, Any]:
    """Add/update/remove a PetFightSkinSkillReplace.bytes entry in ConfigPackage."""
    ver, mp, hp, raw, cm = ym.load_package_manifest(norm, CFG_PKG)
    _, cc = ym.package_dirs(norm, CFG_PKG)
    b = cm.bundles[0]
    _, dp, _ = ym.bundle_cache_paths(cc, b.fhash)
    ge.preserve_original_bundle(data_root, CFG_PKG, b.fhash, dp)

    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    target_obj = None
    for o in env.objects:
        if o.type.name == "TextAsset":
            d = o.read()
            if getattr(d, "m_Name", "") == "PetFightSkinSkillReplace":
                target_obj = o
                break
    if target_obj is None:
        raise SkillFxError("ConfigPackage 中未找到 PetFightSkinSkillReplace.bytes")

    orig_ta = target_obj.get_raw_data()
    _, _, script_bytes = _extract_textasset_script(orig_ta)
    items = parse_skill_replace_bytes(script_bytes)

    is_skin = pet_id_int >= 1_400_000
    # Remove any existing entry for this petid/skinid
    filtered = [
        it
        for it in items
        if not (
            (is_skin and int(it.get("skinid", 0)) == pet_id_int)
            or (not is_skin and int(it.get("petid", 0)) == pet_id_int and int(it.get("skinid", 0)) == 0)
        )
    ]
    if not remove:
        filtered.append(
            {
                "petid": 0 if is_skin else pet_id_int,
                "skinid": pet_id_int if is_skin else 0,
                "skill": {
                    "action": action_name,
                    "id": int(skill_id),
                    "replaceId": int(replace_id),
                },
            }
        )

    new_script = serialize_skill_replace_bytes(filtered)
    new_ta = _rebuild_textasset_raw(orig_ta, new_script)
    target_obj.set_raw_data(new_ta)

    new_cfg_bytes = bytes(env.file.save(packer="lz4"))
    nfh, nfc, nfs = _write_cache_bundle(cc, new_cfg_bytes)
    new_raw = ym.patch_manifest_bytes(raw, [(b, nfh, nfc, nfs)])
    ge.atomic_write_bytes(mp, new_raw)
    ge.atomic_write_bytes(hp, ym.compute_md5(new_raw).encode("ascii"))
    return {
        "version": ver,
        "bundle_name": b.name,
        "model_pid": str(pet_id_int),
        "orig_fhash": b.fhash,
        "orig_fcrc": b.fcrc,
        "orig_fsize": int(b.fsize),
        "new_fhash": nfh,
    }


def _patch_moves_ordinary_in_config(
    norm: str,
    data_root: str,
    skill_ids: Sequence[int],
    value: int = 1,
) -> Dict[str, Any]:
    """In-place 4-byte patch `ordinary` field for specified move IDs in ConfigPackage/moves.bytes."""
    sids = sorted({int(x) for x in skill_ids if int(x) > 0})
    if not sids:
        return {}
    ver, mp, hp, raw, cm = ym.load_package_manifest(norm, CFG_PKG)
    _, cc = ym.package_dirs(norm, CFG_PKG)
    b = cm.bundles[0]
    _, dp, _ = ym.bundle_cache_paths(cc, b.fhash)
    ge.preserve_original_bundle(data_root, CFG_PKG, b.fhash, dp)

    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    target_obj = None
    for o in env.objects:
        if o.type.name == "TextAsset":
            d = o.read()
            if getattr(d, "m_Name", "") == "moves":
                target_obj = o
                break
    if target_obj is None:
        raise SkillFxError("ConfigPackage 中未找到 moves.bytes")

    orig_ta = target_obj.get_raw_data()
    _, script_start, script_bytes = _extract_textasset_script(orig_ta)
    moves = _parse_moves_bytes(script_bytes)
    buf = bytearray(orig_ta)
    patched_ids: List[int] = []
    for sid in sids:
        m = moves.get(sid)
        if not m:
            continue
        off = script_start + int(m["ordinary_off"])
        struct.pack_into("<i", buf, off, int(value))
        patched_ids.append(sid)

    if not patched_ids:
        return {}
    target_obj.set_raw_data(bytes(buf))
    new_cfg_bytes = bytes(env.file.save(packer="lz4"))
    nfh, nfc, nfs = _write_cache_bundle(cc, new_cfg_bytes)
    new_raw = ym.patch_manifest_bytes(raw, [(b, nfh, nfc, nfs)])
    ge.atomic_write_bytes(mp, new_raw)
    ge.atomic_write_bytes(hp, ym.compute_md5(new_raw).encode("ascii"))
    return {
        "version": ver,
        "bundle_name": b.name,
        "orig_fhash": b.fhash,
        "orig_fcrc": b.fcrc,
        "orig_fsize": int(b.fsize),
        "new_fhash": nfh,
        "patched_move_ids": patched_ids,
    }


def install_pet_voice_pack(
    game_root: str,
    data_root: str,
    pet_id: str,
    *,
    appear_audio_path: Optional[str] = None,
    skill_id: Optional[int] = None,
    skill_audio_path: Optional[str] = None,
    skill_action: str = "",
    speed_guard: float = 2.0,
    battle_only_appear: bool = True,
    volume: float = 1.0,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Inject native Unity AudioSource voices (zero video occlusion):
    - appear_audio_path -> injected onto ppets_<pet_id> root GameObject (plays automatically on pet entrance!)
    - skill_id + skill_audio_path -> virtual transparent .skill.prefab in DefaultPackage + PetFightSkinSkillReplace
      (plays automatically when that pet uses that skill!)
    """
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        pid_s = _clean_pid(pet_id)
        if not appear_audio_path and not (skill_id and skill_audio_path):
            raise SkillFxError("请至少提供出场语音或指定技能语音之一")

        pet_patch = None
        if appear_audio_path:
            pcm, sr, ch, dur = decode_audio_file_to_pcm16(appear_audio_path)
            log(f"[出场语音] 解码 {os.path.basename(appear_audio_path)} ({sr}Hz {ch}ch {dur:.2f}s)")
            pet_patch = _apply_pet_bundle_patch(
                norm,
                data_root,
                pid_s,
                lambda bb: inject_audiosource_into_bundle_bytes(
                    norm,
                    bb,
                    pcm,
                    sr,
                    ch,
                    clip_name="seerskin_appear_voice",
                    volume=volume,
                    battle_only_gate=battle_only_appear,
                ),
            )
            log(f"[出场语音] 已将原生 AudioSource 注入 {pet_patch['bundle_name']}（{'仅战斗触发' if battle_only_appear else '全场景触发'}）")

        skill_voice_info = None
        cfg_patch = None
        if skill_id and skill_audio_path:
            sid = _clean_sid(skill_id)
            pcm, sr, ch, dur = decode_audio_file_to_pcm16(skill_audio_path)
            log(f"[技能语音] 解码 {os.path.basename(skill_audio_path)} ({sr}Hz {ch}ch {dur:.2f}s, 倍速保护 {speed_guard}x)")
            vsid = 88000000 + (int(hashlib.md5(f"{pid_s}_{sid}".encode()).hexdigest()[:6], 16) % 900000)
            sb_apath = f"Assets/Game/Prefabs/Swf/skill/{vsid}/{vsid}.skill.prefab"
            sb_bytes, sb_name, _ = _build_virtual_skill_voice_bundle(
                norm, str(vsid), [sb_apath], pcm, sr, ch, speed_guard=speed_guard
            )

            dver, dmp, dhp, _, dm = ym.load_package_manifest(norm, DEF_PKG)
            _, dc = ym.package_dirs(norm, DEF_PKG)
            sfh, sfc, sfs = _write_cache_bundle(dc, sb_bytes)
            extra_bundles = []
            bundle_updates: Dict[str, Tuple[str, str, int]] = {}
            remove_apaths: set[str] = set()
            if sb_name in dm.bundle_by_name:
                bundle_updates[sb_name] = (sfh, sfc, sfs)
                b_idx = dm.bundle_by_name[sb_name].index
            else:
                b_idx = len(dm.bundles)
                extra_bundles.append(
                    ym.BundleRecord(
                        index=b_idx,
                        name=sb_name,
                        unity_crc=0,
                        fhash=sfh,
                        fcrc=sfc,
                        fsize=sfs,
                        is_raw=False,
                        load_method=0,
                        tags=[],
                        ref_ids=[],
                        off=0,
                        fhash_off=0,
                        fcrc_off=0,
                        fsize_off=0,
                    )
                )
            if dm.find_asset(sb_apath):
                remove_apaths.add(sb_apath.lower())
            extra_assets = [
                ym.AssetRecord(
                    address="",
                    asset_path=sb_apath,
                    asset_guid="",
                    bundle_id=b_idx,
                    depend_ids=[],
                )
            ]
            new_dm_raw = ym.rebuild_manifest_bytes(
                dm,
                bundle_updates=bundle_updates,
                extra_bundles=extra_bundles,
                extra_assets=extra_assets,
                remove_asset_paths_lower=remove_apaths or None,
            )
            ge.atomic_write_bytes(dmp, new_dm_raw)
            ge.atomic_write_bytes(dhp, ym.compute_md5(new_dm_raw).encode("ascii"))

            cfg_patch = _patch_skill_replace_config(
                norm, data_root, int(pid_s), sid, vsid, action_name=skill_action or ""
            )
            skill_voice_info = {
                "skill_id": sid,
                "virtual_skill_id": vsid,
                "skill_bundle": sb_name,
                "skill_asset": sb_apath,
                "skill_bundles": [sb_name],
                "skill_assets": [sb_apath],
                "skill_fhash": sfh,
                "audio_name": os.path.basename(skill_audio_path),
                "duration": round(dur, 2),
                "speed_guard": float(speed_guard),
            }
            log(
                f"[技能语音] 已注册虚拟语音特效包 {sb_name} ({sfs:,} B) 并绑定 #{pid_s} 技能 #{sid} -> replaceId={vsid}"
            )

        st = load_skill_fx_state(data_root)
        if pet_patch:
            orig_p = _record_orig_bundle(st, PET_PKG, pet_patch["bundle_name"], pet_patch["orig_fhash"], pet_patch["orig_fcrc"], pet_patch["orig_fsize"])
            pet_patch.update(orig_p)
        if cfg_patch:
            orig_c = _record_orig_bundle(st, CFG_PKG, cfg_patch["bundle_name"], cfg_patch["orig_fhash"], cfg_patch["orig_fcrc"], cfg_patch["orig_fsize"])
            cfg_patch.update(orig_c)
        eid = f"voice_{pid_s}"
        st["entries"] = [e for e in st["entries"] if e.get("id") != eid]
        st["entries"].append(
            {
                "id": eid,
                "kind": "pet_voice",
                "pet_id": pid_s,
                "appear_audio": os.path.basename(appear_audio_path) if appear_audio_path else "",
                "pet_patch": pet_patch,
                "skill_voice": skill_voice_info,
                "cfg_patch": cfg_patch,
                "updated_at": _now_str(),
            }
        )
        save_skill_fx_state(data_root, st)
        return {
            "id": eid,
            "pet_id": pid_s,
            "has_appear_voice": bool(pet_patch),
            "skill_voice": skill_voice_info,
        }


def install_pet_multi_skill_voices(
    game_root: str,
    data_root: str,
    pet_id: str,
    *,
    appear_audio_path: Optional[str] = None,
    category_audio_paths: Optional[Dict[str, str]] = None,
    fifth_override_audio_path: Optional[str] = None,
    appear_voice_pool: Optional[List[str]] = None,
    rotate_appear_on_startup: bool = False,
    speed_guard: float = 2.0,
    trim_silence: bool = True,
    battle_only_appear: bool = True,
    volume: float = 1.0,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Bind ALL action voices (appear / attack / sa / cp / optional fifth override) across all exclusive skills!

    Uses in-place 4-byte `moves.bytes` `ordinary=1` patch for pet-exclusive skills (owners <= 4 or fifth skill)
    so each skill loads `Assets/Game/Prefabs/Swf/skill/<sid>/<sid>.skill.prefab` directly from a shared compact
    virtual voice bundle per category (1 bundle per voice, zero bloat, zero cross-pet pollution).
    """
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        pid_s = _clean_pid(pet_id)
        cat_audios = {k: v for k, v in (category_audio_paths or {}).items() if v and os.path.isfile(v)}
        fifth_ov = fifth_override_audio_path if (fifth_override_audio_path and os.path.isfile(fifth_override_audio_path)) else None
        if not appear_audio_path and not cat_audios and not fifth_ov:
            raise SkillFxError("请至少为一个语音槽位（登场 / 物攻 / 特攻 / 属性 / 第五）选择有效音频")

        pet_patch = None
        if appear_audio_path and os.path.isfile(appear_audio_path):
            pcm, sr, ch, dur = decode_audio_file_to_pcm16(appear_audio_path)
            if trim_silence:
                pcm, dur = trim_pcm16_silence(pcm, sr, ch)
            pet_patch = _apply_pet_bundle_patch(
                norm,
                data_root,
                pid_s,
                lambda bb: inject_audiosource_into_bundle_bytes(
                    norm,
                    bb,
                    pcm,
                    sr,
                    ch,
                    clip_name="seerskin_appear_voice",
                    volume=volume,
                    battle_only_gate=battle_only_appear,
                ),
            )
            log(f"[出场语音] 已将原生出场语音 ({dur:.2f}s, {'仅战斗触发' if battle_only_appear else '全场景触发'}) 注入 {pet_patch['bundle_name']}")

        sk_info = list_pet_skills(norm, pid_s)
        all_skills = sk_info.get("skills") or []
        excl_skills = [s for s in all_skills if s.get("is_fifth") or int(s.get("owners", 99)) <= 4]
        if not excl_skills and all_skills:
            excl_skills = all_skills[:4]

        # Group exclusive skills by action voice key: fifth override -> 'fifth', else 1->attack, 2->sa, 4->cp
        cat_to_key = {1: "attack", 2: "sa", 4: "cp"}
        eff_audios = dict(cat_audios)
        if fifth_ov:
            eff_audios["fifth"] = fifth_ov
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for s in excl_skills:
            if s.get("is_fifth") and fifth_ov:
                grouped.setdefault("fifth", []).append(s)
                continue
            ck = cat_to_key.get(int(s.get("category", 0)))
            if not ck:
                continue
            if ck not in eff_audios:
                if s.get("is_fifth"):
                    ck = next((k for k in ("attack", "sa", "cp") if k in eff_audios), "")
                else:
                    ck = ""
            if ck and ck in eff_audios:
                grouped.setdefault(ck, []).append(s)

        if not grouped and not pet_patch:
            raise SkillFxError(f"精灵 #{pid_s} 没有可匹配的专属技能可供绑定语音")

        bound_bundles: List[str] = []
        bound_assets: List[str] = []
        bound_skills_summary: List[Dict[str, Any]] = []
        all_sids: List[int] = []
        cfg_patch = None

        if grouped:
            dver, dmp, dhp, _, dm = ym.load_package_manifest(norm, DEF_PKG)
            _, dc = ym.package_dirs(norm, DEF_PKG)
            extra_bundles: List[ym.BundleRecord] = []
            extra_assets: List[ym.AssetRecord] = []
            bundle_updates: Dict[str, Tuple[str, str, int]] = {}
            remove_apaths: set[str] = set()
            next_idx = len(dm.bundles)

            for act_key, sk_list in grouped.items():
                wav_p = eff_audios[act_key]
                pcm, sr, ch, dur = decode_audio_file_to_pcm16(wav_p)
                if trim_silence:
                    pcm, dur = trim_pcm16_silence(pcm, sr, ch)
                apaths = [
                    f"Assets/Game/Prefabs/Swf/skill/{int(s['id'])}/{int(s['id'])}.skill.prefab"
                    for s in sk_list
                ]
                sb_bytes, sb_name, _ = _build_virtual_skill_voice_bundle(
                    norm, f"p{pid_s}_{act_key}", apaths, pcm, sr, ch, speed_guard=speed_guard
                )
                sfh, sfc, sfs = _write_cache_bundle(dc, sb_bytes)
                if sb_name in dm.bundle_by_name:
                    bundle_updates[sb_name] = (sfh, sfc, sfs)
                    b_idx = dm.bundle_by_name[sb_name].index
                else:
                    b_idx = next_idx
                    next_idx += 1
                    extra_bundles.append(
                        ym.BundleRecord(
                            index=b_idx,
                            name=sb_name,
                            unity_crc=0,
                            fhash=sfh,
                            fcrc=sfc,
                            fsize=sfs,
                            is_raw=False,
                            load_method=0,
                            tags=[],
                            ref_ids=[],
                            off=0,
                            fhash_off=0,
                            fcrc_off=0,
                            fsize_off=0,
                        )
                    )
                bound_bundles.append(sb_name)
                for ap in apaths:
                    if dm.find_asset(ap):
                        remove_apaths.add(ap.lower())
                    extra_assets.append(
                        ym.AssetRecord(
                            address="",
                            asset_path=ap,
                            asset_guid="",
                            bundle_id=b_idx,
                            depend_ids=[],
                        )
                    )
                    bound_assets.append(ap)
                for s in sk_list:
                    all_sids.append(int(s["id"]))
                    bound_skills_summary.append(
                        {
                            "id": int(s["id"]),
                            "name": s["name"],
                            "action": act_key,
                            "audio": os.path.basename(wav_p),
                            "duration": round(dur, 2),
                        }
                    )
                log(
                    f"[全技能语音] {act_key}({dur:.2f}s, {speed_guard}x保护) -> "
                    + "、".join(f"#{s['id']}{s['name']}" for s in sk_list)
                )

            new_dm_raw = ym.rebuild_manifest_bytes(
                dm,
                bundle_updates=bundle_updates,
                extra_bundles=extra_bundles,
                extra_assets=extra_assets,
                remove_asset_paths_lower=remove_apaths or None,
            )
            ge.atomic_write_bytes(dmp, new_dm_raw)
            ge.atomic_write_bytes(dhp, ym.compute_md5(new_dm_raw).encode("ascii"))

            cfg_patch = _patch_moves_ordinary_in_config(norm, data_root, all_sids, value=1)

        st = load_skill_fx_state(data_root)
        if pet_patch:
            orig_p = _record_orig_bundle(
                st, PET_PKG, pet_patch["bundle_name"], pet_patch["orig_fhash"], pet_patch["orig_fcrc"], pet_patch["orig_fsize"]
            )
            pet_patch.update(orig_p)
        if cfg_patch:
            orig_c = _record_orig_bundle(
                st, CFG_PKG, cfg_patch["bundle_name"], cfg_patch["orig_fhash"], cfg_patch["orig_fcrc"], cfg_patch["orig_fsize"]
            )
            cfg_patch.update(orig_c)

        eid = f"voice_{pid_s}"
        prev_entries = [e for e in st["entries"] if e.get("id") == eid]
        prev_bundles: List[str] = []
        prev_assets: List[str] = []
        for pe in prev_entries:
            psv = pe.get("skill_voice") or {}
            prev_bundles.extend(psv.get("skill_bundles") or ([psv["skill_bundle"]] if psv.get("skill_bundle") else []))
            prev_assets.extend(psv.get("skill_assets") or ([psv["skill_asset"]] if psv.get("skill_asset") else []))

        appear_cached = _cache_skill_fx_media(data_root, appear_audio_path, f"v_{pid_s}_appear") if appear_audio_path else ""
        cat_cached = {k: _cache_skill_fx_media(data_root, vp, f"v_{pid_s}_{k}") for k, vp in cat_audios.items()}
        fifth_cached = _cache_skill_fx_media(data_root, fifth_ov, f"v_{pid_s}_fifth") if fifth_ov else ""
        pool_cached: List[str] = []
        if isinstance(appear_voice_pool, list):
            for idx_p, vp in enumerate(appear_voice_pool):
                cp = _cache_skill_fx_media(data_root, vp, f"v_{pid_s}_pool{idx_p}")
                if cp and cp not in pool_cached:
                    pool_cached.append(cp)

        skill_voice_info = (
            {
                "mode": "multi_category",
                "skill_ids": all_sids,
                "skill_bundles": list(dict.fromkeys(prev_bundles + bound_bundles)),
                "skill_assets": list(dict.fromkeys(prev_assets + bound_assets)),
                "bound_skills": bound_skills_summary,
                "speed_guard": float(speed_guard),
                "trim_silence": bool(trim_silence),
            }
            if grouped
            else None
        )
        st["entries"] = [e for e in st["entries"] if e.get("id") != eid]
        st["entries"].append(
            {
                "id": eid,
                "kind": "pet_voice",
                "pet_id": pid_s,
                "appear_audio": os.path.basename(appear_audio_path) if appear_audio_path else "",
                "appear_cache_path": appear_cached,
                "category_cache_paths": cat_cached,
                "fifth_cache_path": fifth_cached,
                "appear_voice_pool": pool_cached,
                "appear_pool_index": 0,
                "rotate_appear_on_startup": bool(rotate_appear_on_startup and len(pool_cached) >= 2),
                "speed_guard": float(speed_guard),
                "trim_silence": bool(trim_silence),
                "battle_only_appear": bool(battle_only_appear),
                "pet_patch": pet_patch,
                "skill_voice": skill_voice_info,
                "cfg_patch": cfg_patch,
                "updated_at": _now_str(),
            }
        )
        save_skill_fx_state(data_root, st)
        return {
            "id": eid,
            "pet_id": pid_s,
            "has_appear_voice": bool(pet_patch),
            "skill_voice": skill_voice_info,
        }


def restore_skill_fx_entry(
    game_root: str,
    data_root: str,
    entry_id: Optional[str] = None,
    *,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Restore one skill_fx entry or all skill_fx entries (including battle video audio switch)."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        st = load_skill_fx_state(data_root)
        entries = list(st.get("entries") or [])
        if entry_id:
            targets = [e for e in entries if e.get("id") == entry_id]
            keep = [e for e in entries if e.get("id") != entry_id]
        else:
            targets = entries
            keep = []

        restored_cnt = 0
        # 1. Restore PetAnimPackage virtual video bundles & modified ppets_*
        pet_rm_bundles: set[str] = set()
        pet_rm_assets: set[str] = set()
        pet_restore_bundles: Dict[str, Tuple[str, str, int]] = {}
        pet_shared_rm_seqs: Dict[str, set[int]] = {}
        keep_pet_bundles = {
            (e.get("pet_patch") or {}).get("bundle_name")
            for e in keep
            if e.get("pet_patch")
        }
        keep_bundle_skills = {
            ((e.get("pet_patch") or {}).get("bundle_name"), int(e.get("skill_id") or 0))
            for e in keep
            if e.get("pet_patch") and e.get("skill_id")
        }
        for e in targets:
            if e.get("video_bundle"):
                pet_rm_bundles.add(e["video_bundle"])
            if e.get("video_asset"):
                pet_rm_assets.add(str(e["video_asset"]).lower())
            for ap in e.get("video_assets") or []:
                if ap:
                    pet_rm_assets.add(str(ap).lower())
            pp = e.get("pet_patch")
            if pp and pp.get("bundle_name"):
                bn = pp["bundle_name"]
                if bn not in keep_pet_bundles:
                    orig_info = (st.get("orig_bundles") or {}).get(f"{PET_PKG}:{bn}") or pp
                    pet_restore_bundles[bn] = (
                        orig_info["orig_fhash"],
                        orig_info["orig_fcrc"],
                        int(orig_info["orig_fsize"]),
                    )
                elif e.get("kind") in ("skill_video", "skill_action") and e.get("skill_id"):
                    sid_i = int(e["skill_id"])
                    if (bn, sid_i) not in keep_bundle_skills:
                        pet_shared_rm_seqs.setdefault(bn, set()).add(sid_i)

        if pet_rm_bundles or pet_rm_assets or pet_restore_bundles or pet_shared_rm_seqs:
            _, pmp, php, _, pm = ym.load_package_manifest(norm, PET_PKG)
            _, pc = ym.package_dirs(norm, PET_PKG)
            b_updates: Dict[str, Tuple[str, str, int]] = {}
            for bn, (ofh, ofc, ofs) in pet_restore_bundles.items():
                if bn in pm.bundle_by_name:
                    bak = ge.original_bundle_backup_path(data_root, PET_PKG, ofh)
                    if os.path.isfile(bak):
                        bdir, dp, ip = ym.bundle_cache_paths(pc, ofh)
                        os.makedirs(bdir, exist_ok=True)
                        ge.atomic_copy_file(bak, dp)
                        ge.atomic_write_bytes(ip, ym.build_cache_info_bytes(ofc, ofs))
                    b_updates[bn] = (ofh, ofc, ofs)
            # Surgically remove reverted moves_<sid> sequences from shared ppets_* bundles (e.g. reused skins)
            for bn, rm_sids in pet_shared_rm_seqs.items():
                if bn in b_updates or bn not in pm.bundle_by_name:
                    continue
                cur_b = pm.bundle_by_name[bn]
                _, cur_dp, _ = ym.bundle_cache_paths(pc, cur_b.fhash)
                if not os.path.isfile(cur_dp):
                    continue
                try:
                    with open(cur_dp, "rb") as f:
                        env_cur = UnityPy.load(f.read())
                    # Load official backup sequences if present so native moves_<sid> can be restored verbatim
                    bak_native: Dict[str, Any] = {}
                    orig_rec_b = (st.get("orig_bundles") or {}).get(f"{PET_PKG}:{bn}")
                    if orig_rec_b and orig_rec_b.get("orig_fhash"):
                        bak_p = ge.original_bundle_backup_path(data_root, PET_PKG, orig_rec_b["orig_fhash"])
                        if os.path.isfile(bak_p):
                            with open(bak_p, "rb") as bf:
                                env_bak = UnityPy.load(bf.read())
                            for bo in env_bak.objects:
                                if bo.type.name == "MonoBehaviour":
                                    btr = bo.read_typetree()
                                    if "Sequences" in btr:
                                        for sq in btr.get("Sequences") or []:
                                            bak_native[str(sq.get("Name") or "")] = sq
                                        break
                    changed_seq = False
                    for o in env_cur.objects:
                        if o.type.name != "MonoBehaviour":
                            continue
                        tr = o.read_typetree()
                        if "Sequences" not in tr:
                            continue
                        seqs = tr.get("Sequences") or []
                        pats = [re.compile(rf"^moves_{sid_i}(_\d+)?$") for sid_i in rm_sids]
                        new_seqs = [sq for sq in seqs if not any(p.match(str(sq.get("Name") or "")) for p in pats)]
                        for sid_i in rm_sids:
                            nat_nm = f"moves_{sid_i}"
                            if nat_nm in bak_native:
                                new_seqs.append(copy.deepcopy(bak_native[nat_nm]))
                        if len(new_seqs) != len(seqs) or any(f"moves_{sid_i}" in bak_native for sid_i in rm_sids):
                            tr["Sequences"] = new_seqs
                            o.save_typetree(tr)
                            changed_seq = True
                        break
                    if changed_seq:
                        nfh, nfc, nfs = _write_cache_bundle(pc, bytes(env_cur.file.save(packer="lz4")))
                        b_updates[bn] = (nfh, nfc, nfs)
                        for ke in keep:
                            kpp = ke.get("pet_patch")
                            if kpp and kpp.get("bundle_name") == bn:
                                kpp["new_fhash"] = nfh
                except Exception:
                    pass
            new_pm_raw = ym.rebuild_manifest_bytes(
                pm,
                bundle_updates=b_updates,
                remove_bundle_names=pet_rm_bundles or None,
                remove_asset_paths_lower=pet_rm_assets or None,
            )
            ge.atomic_write_bytes(pmp, new_pm_raw)
            ge.atomic_write_bytes(php, ym.compute_md5(new_pm_raw).encode("ascii"))
            restored_cnt += len(targets)

        # 2. Restore DefaultPackage virtual skill voice bundles, signboard voice bundles & SkillTimeline effects
        def_rm_bundles: set[str] = set()
        def_rm_assets: set[str] = set()
        def_restore_bundles: Dict[str, Tuple[str, str, int]] = {}
        keep_def_bundles = {
            (e.get("def_patch") or {}).get("bundle_name")
            for e in keep
            if e.get("def_patch")
        }
        for e in targets:
            sv = e.get("skill_voice") or {}
            if sv.get("skill_bundle"):
                def_rm_bundles.add(sv["skill_bundle"])
            if sv.get("skill_asset"):
                def_rm_assets.add(sv["skill_asset"].lower())
            for bn in sv.get("skill_bundles") or []:
                def_rm_bundles.add(bn)
            for ap in sv.get("skill_assets") or []:
                def_rm_assets.add(str(ap).lower())
            if e.get("signboard_bundle"):
                def_rm_bundles.add(e["signboard_bundle"])
            if e.get("signboard_asset"):
                def_rm_assets.add(str(e["signboard_asset"]).lower())
            dp_rec = e.get("def_patch")
            if dp_rec and dp_rec.get("bundle_name") and dp_rec["bundle_name"] not in keep_def_bundles:
                bn = dp_rec["bundle_name"]
                orig_d = (st.get("orig_bundles") or {}).get(f"{DEF_PKG}:{bn}") or dp_rec
                def_restore_bundles[bn] = (
                    orig_d["orig_fhash"],
                    orig_d["orig_fcrc"],
                    int(orig_d["orig_fsize"]),
                )
        if def_rm_bundles or def_rm_assets or def_restore_bundles:
            _, dmp, dhp, _, dm = ym.load_package_manifest(norm, DEF_PKG)
            _, dc = ym.package_dirs(norm, DEF_PKG)
            d_updates: Dict[str, Tuple[str, str, int]] = {}
            for bn, (ofh, ofc, ofs) in def_restore_bundles.items():
                if bn in dm.bundle_by_name:
                    bak = ge.original_bundle_backup_path(data_root, DEF_PKG, ofh)
                    if os.path.isfile(bak):
                        bdir, dp_, ip_ = ym.bundle_cache_paths(dc, ofh)
                        os.makedirs(bdir, exist_ok=True)
                        ge.atomic_copy_file(bak, dp_)
                        ge.atomic_write_bytes(ip_, ym.build_cache_info_bytes(ofc, ofs))
                    d_updates[bn] = (ofh, ofc, ofs)
            new_dm_raw = ym.rebuild_manifest_bytes(
                dm,
                bundle_updates=d_updates or None,
                remove_bundle_names=def_rm_bundles or None,
                remove_asset_paths_lower=def_rm_assets or None,
            )
            ge.atomic_write_bytes(dmp, new_dm_raw)
            ge.atomic_write_bytes(dhp, ym.compute_md5(new_dm_raw).encode("ascii"))

        # 3. Restore ConfigPackage (PetFightSkinSkillReplace, moves.bytes ordinary, Signboard.bytes)
        for e in targets:
            if e.get("cfg_patch"):
                cp = e["cfg_patch"]
                if not keep or not any(k.get("cfg_patch") for k in keep):
                    orig_c = (st.get("orig_bundles") or {}).get(f"{CFG_PKG}:{cp.get('bundle_name', '')}") or cp
                    _, cmp_, chp, craw, cm = ym.load_package_manifest(norm, CFG_PKG)
                    _, cc = ym.package_dirs(norm, CFG_PKG)
                    bak = ge.original_bundle_backup_path(data_root, CFG_PKG, orig_c["orig_fhash"])
                    if os.path.isfile(bak):
                        bdir, dp, ip = ym.bundle_cache_paths(cc, orig_c["orig_fhash"])
                        os.makedirs(bdir, exist_ok=True)
                        ge.atomic_copy_file(bak, dp)
                        ge.atomic_write_bytes(ip, ym.build_cache_info_bytes(orig_c["orig_fcrc"], int(orig_c["orig_fsize"])))
                        new_cr = ym.patch_manifest_bytes(
                            craw, [(cm.bundles[0], orig_c["orig_fhash"], orig_c["orig_fcrc"], int(orig_c["orig_fsize"]))]
                        )
                        ge.atomic_write_bytes(cmp_, new_cr)
                        ge.atomic_write_bytes(chp, ym.compute_md5(new_cr).encode("ascii"))
                else:
                    if cp.get("patched_move_ids"):
                        _patch_moves_ordinary_in_config(norm, data_root, cp["patched_move_ids"], value=0)
                    elif cp.get("signboard_rec_id") is not None:
                        _remove_signboard_record_in_config(
                            norm,
                            data_root,
                            int(cp["signboard_rec_id"]),
                            orig_record=cp.get("signboard_orig_record"),
                        )
                    else:
                        _patch_skill_replace_config(norm, data_root, int(e["pet_id"]), 0, 0, remove=True)

        st["entries"] = keep
        if not keep:
            st["orig_bundles"] = {}
        save_skill_fx_state(data_root, st)

        if entry_id is None and st.get("battle_video_audio"):
            set_battle_video_audio_enabled(norm, data_root, False, log=log)
            restored_cnt += 1

        log(f"[技能大招与语音] 还原完成（处理 {len(targets)} 条记录，剩余 {len(keep)} 条）")
        return {"restored": restored_cnt, "remaining": len(keep)}


# ---------------------------------------------------------------------------
# 9. Feature D: Main-Screen Signboard Voice Studio (ConfigPackage/Signboard.bytes + petSpeaker/*.wav)
# ---------------------------------------------------------------------------
def parse_signboard_bytes(data: bytes) -> List[Dict[str, Any]]:
    """Exact byte-for-byte parser for ConfigPackage/Signboard.bytes (ISignboardInfo)."""
    pos = 0
    if not data or data[pos] == 0:
        return []
    pos += 1
    cnt = struct.unpack_from("<i", data, pos)[0]
    pos += 4
    items: List[Dict[str, Any]] = []
    for _ in range(cnt):
        clen = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        content = data[pos : pos + clen].decode("utf-8", "replace")
        pos += clen
        if data[pos]:
            pos += 1
            n = struct.unpack_from("<i", data, pos)[0]
            pos += 4
            endtime: Optional[List[int]] = list(struct.unpack_from(f"<{n}i", data, pos))
            pos += n * 4
        else:
            pos += 1
            endtime = None
        rec_id, monid = struct.unpack_from("<ii", data, pos)
        pos += 8
        if data[pos]:
            pos += 1
            n = struct.unpack_from("<i", data, pos)[0]
            pos += 4
            month: Optional[List[int]] = list(struct.unpack_from(f"<{n}i", data, pos))
            pos += n * 4
        else:
            pos += 1
            month = None
        if data[pos]:
            pos += 1
            n = struct.unpack_from("<i", data, pos)[0]
            pos += 4
            starttime: Optional[List[int]] = list(struct.unpack_from(f"<{n}i", data, pos))
            pos += n * 4
        else:
            pos += 1
            starttime = None
        vlen = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        voice = data[pos : pos + vlen].decode("utf-8", "replace")
        pos += vlen
        x, y = struct.unpack_from("<ii", data, pos)
        pos += 8
        items.append(
            {
                "id": int(rec_id),
                "monid": int(monid),
                "content": content,
                "endtime": endtime,
                "month": month,
                "starttime": starttime,
                "voice": voice,
                "x": int(x),
                "y": int(y),
            }
        )
    if pos != len(data):
        raise SkillFxError(f"Signboard.bytes 解析偏移不一致: {pos} != {len(data)}")
    return items


def serialize_signboard_bytes(items: List[Dict[str, Any]]) -> bytes:
    out = bytearray()
    out.append(1)
    out.extend(struct.pack("<i", len(items)))
    for it in items:
        cb = str(it.get("content", "")).encode("utf-8")
        out.extend(struct.pack("<H", len(cb)))
        out.extend(cb)
        et = it.get("endtime")
        if et is None:
            out.append(0)
        else:
            out.append(1)
            out.extend(struct.pack(f"<i{len(et)}i", len(et), *[int(v) for v in et]))
        out.extend(struct.pack("<ii", int(it.get("id", 0)), int(it.get("monid", 0))))
        for k in ("month", "starttime"):
            arr = it.get(k)
            if arr is None:
                out.append(0)
            else:
                out.append(1)
                out.extend(struct.pack(f"<i{len(arr)}i", len(arr), *[int(v) for v in arr]))
        vb = str(it.get("voice", "")).encode("utf-8")
        out.extend(struct.pack("<H", len(vb)))
        out.extend(vb)
        out.extend(struct.pack("<ii", int(it.get("x", 260)), int(it.get("y", 160))))
    return bytes(out)


def _remove_signboard_record_in_config(
    norm: str,
    data_root: str,
    rec_id: int,
    *,
    orig_record: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    ver, cmp_, chp, craw, cm = ym.load_package_manifest(norm, CFG_PKG)
    _, cc = ym.package_dirs(norm, CFG_PKG)
    b = cm.bundles[0]
    _, cdp, _ = ym.bundle_cache_paths(cc, b.fhash)
    ge.preserve_original_bundle(data_root, CFG_PKG, b.fhash, cdp)
    with open(cdp, "rb") as f:
        env = UnityPy.load(f.read())
    for o in env.objects:
        if o.type.name == "TextAsset" and getattr(o.read(), "m_Name", "").lower() == "signboard":
            raw = o.get_raw_data()
            _, _, script = _extract_textasset_script(raw)
            items = parse_signboard_bytes(script)
            if orig_record:
                items = [orig_record if int(it["id"]) == rec_id else it for it in items]
            else:
                items = [it for it in items if int(it["id"]) != rec_id]
            new_script = serialize_signboard_bytes(items)
            o.set_raw_data(_rebuild_textasset_raw(raw, new_script))
            break
    new_bytes = bytes(env.file.save(packer="lz4"))
    nfh, nfc, nfs = _write_cache_bundle(cc, new_bytes)
    new_raw = ym.patch_manifest_bytes(craw, [(b, nfh, nfc, nfs)])
    ge.atomic_write_bytes(cmp_, new_raw)
    ge.atomic_write_bytes(chp, ym.compute_md5(new_raw).encode("ascii"))
    return {"version": ver, "bundle_name": b.name, "orig_fhash": b.fhash, "orig_fcrc": b.fcrc, "orig_fsize": int(b.fsize), "new_fhash": nfh}


def _build_virtual_petspeaker_bundle(
    game_root: str,
    voice_id: str,
    pcm_bytes: bytes,
    sample_rate: int,
    channels: int,
) -> Tuple[bytes, str, str]:
    """Build a standalone AudioClip UnityFS bundle for `Assets/Game/Audios/CV/petSpeaker/<voice_id>.wav`."""
    _, _, _, _, dm = ym.load_package_manifest(game_root, DEF_PKG)
    _, dc = ym.package_dirs(game_root, DEF_PKG)
    b_tpl = dm.bundle_by_name.get("game_audios_cv_petspeaker")
    if not b_tpl:
        raise SkillFxError("DefaultPackage 中未找到 game_audios_cv_petspeaker 模板包")
    _, dp, _ = ym.bundle_cache_paths(dc, b_tpl.fhash)
    if not os.path.isfile(dp):
        dp = _ensure_cached_bundle_path(game_root, DEF_PKG, "game_audios_cv_petspeaker")

    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    sf = next(f for f in env.file.files.values() if hasattr(f, "objects"))
    old_cab = next(k for k, v in env.file.files.items() if v is sf)

    safe_vid = re.sub(r"[^A-Za-z0-9_\-]", "_", str(voice_id)).strip("_") or "custom"
    bundle_name = f"seerskin_petspeaker_{safe_vid}".lower()
    asset_path = f"Assets/Game/Audios/CV/petSpeaker/{safe_vid}.wav"
    new_cab = "CAB-" + hashlib.md5(f"{bundle_name}_{len(pcm_bytes)}".encode()).hexdigest()
    new_res = f"{new_cab}.resS"

    fsb_bytes = lhs.build_pcm16_fsb5(pcm_bytes, int(sample_rate), int(channels))
    n_samples = len(pcm_bytes) // (2 * max(1, int(channels)))
    dur_sec = n_samples / float(sample_rate) if sample_rate > 0 else 0.0

    env.file.files.pop(old_cab)
    for k in list(env.file.files.keys()):
        if k.endswith(".resS") or k.endswith(".resource"):
            env.file.files.pop(k)
    env.file.files[new_cab] = sf
    env.file.files[new_res] = _ResourceEntry(fsb_bytes, flags=0)

    # Keep only the first AudioClip + AssetBundle; drop extra AudioClips cleanly
    ac_objs = [o for o in sf.objects.values() if o.type.name == "AudioClip"]
    if not ac_objs:
        raise SkillFxError("game_audios_cv_petspeaker 模板中缺少 AudioClip")
    keep_ac = ac_objs[0]
    for extra in ac_objs[1:]:
        sf.objects.pop(extra.path_id, None)

    tr = keep_ac.read_typetree()
    tr["m_Name"] = safe_vid
    tr["m_LoadType"] = 0
    tr["m_Channels"] = int(channels)
    tr["m_Frequency"] = int(sample_rate)
    tr["m_BitsPerSample"] = 16
    tr["m_Length"] = float(dur_sec)
    tr["m_CompressionFormat"] = 0
    tr["m_PreloadAudioData"] = True
    tr["m_Resource"] = {
        "m_Source": f"archive:/{new_cab}/{new_res}",
        "m_Offset": 0,
        "m_Size": len(fsb_bytes),
    }
    keep_ac.save_typetree(tr)

    for o in sf.objects.values():
        if o.type.name == "AssetBundle":
            ab = o.read_typetree()
            ab["m_Name"] = bundle_name
            ab["m_AssetBundleName"] = bundle_name
            ab["m_PreloadTable"] = [{"m_FileID": 0, "m_PathID": keep_ac.path_id}]
            ab["m_Container"] = [
                (
                    asset_path.lower(),
                    {
                        "preloadIndex": 0,
                        "preloadSize": 1,
                        "asset": {"m_FileID": 0, "m_PathID": keep_ac.path_id},
                    },
                )
            ]
            o.save_typetree(ab)

    return bytes(env.file.save(packer="lz4")), bundle_name, asset_path


def list_signboard_voices(game_root: str, data_root: str) -> Dict[str, Any]:
    """List official & custom Signboard.bytes entries + all playable petSpeaker voice clips (including hidden 2.wav!)."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"entries": [], "official_voices": [], "total": 0}
    _, _, _, _, cm = ym.load_package_manifest(norm, CFG_PKG)
    _, cc = ym.package_dirs(norm, CFG_PKG)
    _, cdp, _ = ym.bundle_cache_paths(cc, cm.bundles[0].fhash)
    items: List[Dict[str, Any]] = []
    mon_names: Dict[int, str] = {}
    if os.path.isfile(cdp):
        with open(cdp, "rb") as f:
            env = UnityPy.load(f.read())
        for o in env.objects:
            if o.type.name == "TextAsset":
                nm = getattr(o.read(), "m_Name", "")
                if nm.lower() == "signboard":
                    _, _, script = _extract_textasset_script(o.get_raw_data())
                    items = parse_signboard_bytes(script)
                elif nm == "monsters":
                    mons, _, _ = ct.parse_monsters_textasset_raw(o.get_raw_data())
                    mon_names = {int(k): v.name for k, v in mons.items()}

    # Inspect official & virtual petSpeaker voices in DefaultPackage
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, dc = ym.package_dirs(norm, DEF_PKG)
    official_voices: List[Dict[str, Any]] = []
    b_ps = dm.bundle_by_name.get("game_audios_cv_petspeaker")
    if b_ps:
        _, dp, _ = ym.bundle_cache_paths(dc, b_ps.fhash)
        if os.path.isfile(dp):
            with open(dp, "rb") as f:
                env_p = UnityPy.load(f.read())
            used_vids = {str(x.get("voice") or "") for x in items if x.get("voice")}
            for o in env_p.objects:
                if o.type.name == "AudioClip":
                    ac = o.read()
                    vid = str(ac.m_Name)
                    official_voices.append(
                        {
                            "voice_id": vid,
                            "duration": round(float(ac.m_Length), 2),
                            "freq": int(ac.m_Frequency),
                            "in_table": vid in used_vids,
                            "note": (
                                "官方未入表彩蛋真人语音（隐藏资源）"
                                if vid == "2" and vid not in used_vids
                                else ("#1400586 临川·空元行者" if vid == "1" else ("#4586 空元行者" if vid == "3" else "官方原版"))
                            ),
                        }
                    )
            official_voices.sort(key=lambda x: x["voice_id"])

    st = load_skill_fx_state(data_root)
    custom_rec_ids = {
        int((e.get("cfg_patch") or {}).get("signboard_rec_id", -1))
        for e in (st.get("entries") or [])
        if e.get("kind") == "signboard_voice"
    }
    enriched: List[Dict[str, Any]] = []
    for it in items:
        mid = int(it["monid"])
        row = dict(it)
        row["pet_name"] = mon_names.get(mid, f"#{mid}")
        row["is_custom"] = int(it["id"]) in custom_rec_ids
        enriched.append(row)
    # Sort: custom first, then voiced, then by monid
    enriched.sort(key=lambda x: (0 if x["is_custom"] else 1, 0 if x["voice"] else 1, int(x["monid"]), int(x["id"])))
    return {
        "total": len(enriched),
        "voiced_count": sum(1 for x in enriched if x.get("voice")),
        "official_voices": official_voices,
        "entries": enriched,
    }


def get_signboard_audio_wav(game_root: str, voice_id: str) -> Optional[bytes]:
    """Extract playable WAV bytes for any petSpeaker voice_id (official 1/2/3 or custom seerskin_*)."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return None
    vid = re.sub(r"[^A-Za-z0-9_\-]", "", str(voice_id or "").strip())
    if not vid:
        return None
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, dc = ym.package_dirs(norm, DEF_PKG)
    hit = dm.find_asset(f"Assets/Game/Audios/CV/petSpeaker/{vid}.wav")
    if not hit:
        return None
    _, b = hit
    _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
    if not os.path.isfile(dp):
        return None
    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    for o in env.objects:
        if o.type.name == "AudioClip":
            ac = o.read()
            if str(ac.m_Name).lower() == vid.lower():
                samples = ac.samples
                if samples:
                    return next(iter(samples.values()))
    return None


def install_signboard_voice(
    game_root: str,
    data_root: str,
    monid: int,
    content: str,
    *,
    audio_path: Optional[str] = None,
    existing_voice_id: str = "",
    rec_id: Optional[int] = None,
    x: int = 250,
    y: int = 175,
    trim_silence: bool = True,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Add or update a main-screen PetSpeaker signboard line + optional custom CV voice for ANY pet!"""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        mid = int(_clean_pid(monid))
        text = str(content or "").strip()
        if not text:
            raise SkillFxError("看板气泡台词不能为空")

        voice_id = re.sub(r"[^A-Za-z0-9_\-]", "", str(existing_voice_id or "").strip())
        sb_bundle = ""
        sb_asset = ""
        dur = 0.0

        if audio_path and os.path.isfile(audio_path):
            pcm, sr, ch, dur = decode_audio_file_to_pcm16(audio_path)
            if trim_silence:
                pcm, dur = trim_pcm16_silence(pcm, sr, ch)
            voice_id = f"seerskin_{mid}_{hashlib.md5(f'{mid}:{os.path.basename(audio_path)}:{len(pcm)}'.encode()).hexdigest()[:6]}"
            b_bytes, sb_bundle, sb_asset = _build_virtual_petspeaker_bundle(norm, voice_id, pcm, sr, ch)
            _, dmp, dhp, _, dm = ym.load_package_manifest(norm, DEF_PKG)
            _, dc = ym.package_dirs(norm, DEF_PKG)
            sfh, sfc, sfs = _write_cache_bundle(dc, b_bytes)
            extra_bundles = []
            b_updates: Dict[str, Tuple[str, str, int]] = {}
            rm_apaths: set[str] = set()
            if sb_bundle in dm.bundle_by_name:
                b_updates[sb_bundle] = (sfh, sfc, sfs)
                b_idx = dm.bundle_by_name[sb_bundle].index
            else:
                b_idx = len(dm.bundles)
                extra_bundles.append(
                    ym.BundleRecord(
                        index=b_idx,
                        name=sb_bundle,
                        unity_crc=0,
                        fhash=sfh,
                        fcrc=sfc,
                        fsize=sfs,
                        is_raw=False,
                        load_method=0,
                        tags=[],
                        ref_ids=[],
                        off=0,
                        fhash_off=0,
                        fcrc_off=0,
                        fsize_off=0,
                    )
                )
            if dm.find_asset(sb_asset):
                rm_apaths.add(sb_asset.lower())
            extra_assets = [ym.AssetRecord(address="", asset_path=sb_asset, asset_guid="", bundle_id=b_idx, depend_ids=[])]
            new_dm_raw = ym.rebuild_manifest_bytes(
                dm,
                bundle_updates=b_updates or None,
                extra_bundles=extra_bundles or None,
                extra_assets=extra_assets,
                remove_asset_paths_lower=rm_apaths or None,
            )
            ge.atomic_write_bytes(dmp, new_dm_raw)
            ge.atomic_write_bytes(dhp, ym.compute_md5(new_dm_raw).encode("ascii"))
            log(f"[看板语音] 已注册主界面 CV 语音包 {sb_bundle} ({dur:.2f}s) -> {sb_asset}")

        # Patch ConfigPackage/Signboard.bytes
        cver, cmp_, chp, craw, cm = ym.load_package_manifest(norm, CFG_PKG)
        _, cc = ym.package_dirs(norm, CFG_PKG)
        cb = cm.bundles[0]
        _, cdp, _ = ym.bundle_cache_paths(cc, cb.fhash)
        ge.preserve_original_bundle(data_root, CFG_PKG, cb.fhash, cdp)
        with open(cdp, "rb") as f:
            env = UnityPy.load(f.read())
        orig_rec = None
        final_rec_id = int(rec_id) if rec_id else 0
        for o in env.objects:
            if o.type.name == "TextAsset" and getattr(o.read(), "m_Name", "").lower() == "signboard":
                raw = o.get_raw_data()
                _, _, script = _extract_textasset_script(raw)
                items = parse_signboard_bytes(script)
                target_idx = -1
                if final_rec_id > 0:
                    for idx, it in enumerate(items):
                        if int(it["id"]) == final_rec_id:
                            target_idx = idx
                            break
                if target_idx >= 0:
                    orig_rec = copy.deepcopy(items[target_idx])
                    items[target_idx]["monid"] = mid
                    items[target_idx]["content"] = text
                    items[target_idx]["voice"] = voice_id
                    items[target_idx]["x"] = int(x)
                    items[target_idx]["y"] = int(y)
                    items[target_idx]["starttime"] = None
                    items[target_idx]["endtime"] = None
                    items[target_idx]["month"] = None
                else:
                    max_id = max((int(it["id"]) for it in items), default=200)
                    final_rec_id = max(max_id + 1, 9001)
                    items.append(
                        {
                            "id": final_rec_id,
                            "monid": mid,
                            "content": text,
                            "endtime": None,
                            "month": None,
                            "starttime": None,
                            "voice": voice_id,
                            "x": int(x),
                            "y": int(y),
                        }
                    )
                new_script = serialize_signboard_bytes(items)
                o.set_raw_data(_rebuild_textasset_raw(raw, new_script))
                break

        new_cfg = bytes(env.file.save(packer="lz4"))
        cfh, cfc, cfs = _write_cache_bundle(cc, new_cfg)
        new_craw = ym.patch_manifest_bytes(craw, [(cb, cfh, cfc, cfs)])
        ge.atomic_write_bytes(cmp_, new_craw)
        ge.atomic_write_bytes(chp, ym.compute_md5(new_craw).encode("ascii"))

        st = load_skill_fx_state(data_root)
        orig_c = _record_orig_bundle(st, CFG_PKG, cb.name, cb.fhash, cb.fcrc, int(cb.fsize))
        cfg_patch = {
            **orig_c,
            "version": cver,
            "bundle_name": cb.name,
            "new_fhash": cfh,
            "signboard_rec_id": final_rec_id,
            "signboard_orig_record": orig_rec,
        }
        eid = f"signboard_{mid}_{final_rec_id}"
        st["entries"] = [e for e in st["entries"] if e.get("id") != eid]
        st["entries"].append(
            {
                "id": eid,
                "kind": "signboard_voice",
                "pet_id": str(mid),
                "rec_id": final_rec_id,
                "content": text,
                "voice_id": voice_id,
                "audio_path": os.path.abspath(audio_path) if (audio_path and os.path.isfile(audio_path)) else "",
                "signboard_bundle": sb_bundle,
                "signboard_asset": sb_asset,
                "cfg_patch": cfg_patch,
                "updated_at": _now_str(),
            }
        )
        save_skill_fx_state(data_root, st)
        log(f"[看板语音] 已为 #{mid} 写入主界面看板台词「{text[:24]}」" + (f" + CV语音 {voice_id}" if voice_id else ""))
        return {
            "id": eid,
            "pet_id": str(mid),
            "rec_id": final_rec_id,
            "voice_id": voice_id,
            "duration": round(dur, 2),
        }


# ---------------------------------------------------------------------------
# 10. Feature E: Next-Gen SkillTimeline Per-Action Native Audio Injection
# ---------------------------------------------------------------------------
def list_skilltimeline_voice_targets(game_root: str) -> List[Dict[str, Any]]:
    """List all SkillTimeline pets with cached `skilltimeline_effects_<pid>` & their action prefabs."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return []
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, dc = ym.package_dirs(norm, DEF_PKG)
    # Map monster names
    mon_names: Dict[str, str] = {}
    try:
        _, _, _, _, cm = ym.load_package_manifest(norm, CFG_PKG)
        _, cc = ym.package_dirs(norm, CFG_PKG)
        _, cdp, _ = ym.bundle_cache_paths(cc, cm.bundles[0].fhash)
        if os.path.isfile(cdp):
            with open(cdp, "rb") as f:
                envc = UnityPy.load(f.read())
            for o in envc.objects:
                if o.type.name == "TextAsset" and getattr(o.read(), "m_Name", "") == "monsters":
                    mons, _, _ = ct.parse_monsters_textasset_raw(o.get_raw_data())
                    mon_names = {str(k): v.name for k, v in mons.items()}
                    break
    except Exception:
        pass

    # Group Assets/SkillTimeline/Effects/<pid>/<mode>.prefab
    by_pid: Dict[str, Dict[str, Any]] = {}
    for ap, bid in dm.assets:
        m = re.match(r"^assets/skilltimeline/effects/(\d+)/([a-z0-9_]+)\.prefab$", ap.lower())
        if not m:
            continue
        pid, mode = m.group(1), m.group(2)
        b = dm.bundles[bid]
        if not b.name.startswith("skilltimeline_effects_"):
            continue
        rec = by_pid.setdefault(
            pid,
            {
                "pet_id": pid,
                "pet_name": mon_names.get(pid, "直至烈阳升起·帝皇之戎（变形后）" if pid == "2900871" else f"#{pid}"),
                "bundle_name": b.name,
                "cached": os.path.isfile(ym.bundle_cache_paths(dc, b.fhash)[1]),
                "modes": [],
            },
        )
        if mode not in rec["modes"]:
            rec["modes"].append(mode)
    out = sorted(by_pid.values(), key=lambda x: int(x["pet_id"]))
    for r in out:
        r["modes"].sort()
    return out


def install_skilltimeline_action_voice(
    game_root: str,
    data_root: str,
    pet_id: str,
    action_mode: str,
    audio_path: str,
    *,
    delay_sec: float = 0.0,
    trim_silence: bool = True,
    volume: float = 1.0,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Inject a pure native PlayOnAwake AudioSource onto `Assets/SkillTimeline/Effects/<pid>/<mode>.prefab`.

    Zero video occlusion, zero turn-end delay, millisecond-accurate start via optional leading silence padding!
    """
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        pid_s = _clean_pid(pet_id)
        mode = re.sub(r"[^a-z0-9_]", "", str(action_mode or "").strip().lower())
        if not mode:
            raise SkillFxError("请选择动作槽位（如 attack / sa / cp / appear / hidemove / transform）")
        if not audio_path or not os.path.isfile(audio_path):
            raise SkillFxError(f"找不到音频文件：{audio_path}")

        dver, dmp, dhp, draw, dm = ym.load_package_manifest(norm, DEF_PKG)
        _, dc = ym.package_dirs(norm, DEF_PKG)
        target_ap = f"assets/skilltimeline/effects/{pid_s}/{mode}.prefab"
        hit = dm.find_asset(target_ap)
        if not hit:
            raise SkillFxError(f"DefaultPackage 中未找到次世代演出包 {target_ap}")
        _, b = hit
        _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
        if not os.path.isfile(dp):
            dp = _ensure_cached_bundle_path(norm, DEF_PKG, b.name)
        ge.preserve_original_bundle(data_root, DEF_PKG, b.fhash, dp)

        pcm, sr, ch, dur = decode_audio_file_to_pcm16(audio_path)
        if trim_silence:
            pcm, dur = trim_pcm16_silence(pcm, sr, ch)
        dly = max(0.0, min(15.0, float(delay_sec or 0.0)))
        if dly > 0.005:
            pad_samples = int(round(dly * sr)) * ch
            pcm = (b"\x00\x00" * pad_samples) + pcm
            dur += dly

        as_stype, as_dict_tpl, ac_stype, ac_dict_tpl = _get_audio_templates(norm)
        with open(dp, "rb") as f:
            env = UnityPy.load(f.read())
        sf = next(f for f in env.file.files.values() if hasattr(f, "objects"))
        cab_name = next(k for k, v in env.file.files.items() if v is sf)
        ab_obj = next((o for o in sf.objects.values() if o.type.name == "AssetBundle"), None)
        if ab_obj is None:
            raise SkillFxError(f"{b.name} 中缺少 AssetBundle 对象")

        ab_tr = ab_obj.read_typetree()
        root_go = None
        target_cont_idx = -1
        for idx, (ck, cinfo) in enumerate(ab_tr.get("m_Container", [])):
            if str(ck).lower() == target_ap:
                gpid = (cinfo.get("asset") or {}).get("m_PathID", 0)
                if gpid in sf.objects and sf.objects[gpid].type.name == "GameObject":
                    root_go = sf.objects[gpid]
                    target_cont_idx = idx
                    break
        if root_go is None:
            raise SkillFxError(f"{b.name} 容器中未找到 {target_ap} 的根 GameObject")

        clip_name = f"seerskin_st_{pid_s}_{mode}"
        fsb_bytes = lhs.build_pcm16_fsb5(pcm, int(sr), int(ch))
        res_name = f"{cab_name}_{clip_name}.resource"
        env.file.files[res_name] = _ResourceEntry(fsb_bytes, flags=0)

        def _ensure_type_idx(stype_tpl) -> int:
            for i, t in enumerate(sf.types):
                if t.class_id == stype_tpl.class_id and getattr(t, "script_type_index", -1) == getattr(stype_tpl, "script_type_index", -1):
                    if getattr(t, "nodes", None):
                        return i
            idx = len(sf.types)
            sf.types.append(copy.copy(stype_tpl))
            return idx

        ac_tidx = _ensure_type_idx(ac_stype)
        as_tidx = _ensure_type_idx(as_stype)

        existing_ac = next(
            (o for o in sf.objects.values() if o.type.name == "AudioClip" and o.read_typetree().get("m_Name") == clip_name),
            None,
        )
        existing_as = (
            next(
                (
                    o
                    for o in sf.objects.values()
                    if o.type.name == "AudioSource"
                    and (o.read_typetree().get("m_audioClip") or {}).get("m_PathID") == existing_ac.path_id
                ),
                None,
            )
            if existing_ac is not None
            else None
        )

        ac_dict = copy.deepcopy(ac_dict_tpl)
        ac_dict["m_Name"] = clip_name
        ac_dict["m_LoadType"] = 0
        ac_dict["m_Channels"] = int(ch)
        ac_dict["m_Frequency"] = int(sr)
        ac_dict["m_BitsPerSample"] = 16
        ac_dict["m_Length"] = float(dur)
        ac_dict["m_CompressionFormat"] = 0
        ac_dict["m_PreloadAudioData"] = True
        ac_dict["m_Resource"] = {"m_Source": f"archive:/{cab_name}/{res_name}", "m_Offset": 0, "m_Size": len(fsb_bytes)}

        def _add_obj(pid_: int, tidx_: int, stype_: Any, d_: Dict[str, Any]):
            proto = copy.copy(root_go)
            proto.path_id = pid_
            proto.type_id = tidx_
            proto.class_id = stype_.class_id
            proto.serialized_type = stype_
            proto.type = ClassIDType(stype_.class_id)
            proto.save_typetree(d_, nodes=stype_.nodes)
            sf.objects[pid_] = proto
            return proto

        if existing_ac is not None:
            ac_pid = existing_ac.path_id
            existing_ac.save_typetree(ac_dict, nodes=sf.types[ac_tidx].nodes)
        else:
            ac_pid = 7770020001
            while ac_pid in sf.objects:
                ac_pid += 1
            _add_obj(ac_pid, ac_tidx, sf.types[ac_tidx], ac_dict)

        as_dict = copy.deepcopy(as_dict_tpl)
        as_dict["m_GameObject"] = {"m_FileID": 0, "m_PathID": root_go.path_id}
        as_dict["m_Enabled"] = 1
        as_dict["OutputAudioMixerGroup"] = {"m_FileID": 0, "m_PathID": 0}
        as_dict["m_audioClip"] = {"m_FileID": 0, "m_PathID": ac_pid}
        as_dict["m_PlayOnAwake"] = True
        as_dict["m_Volume"] = float(max(0.0, min(1.0, volume)))
        as_dict["m_Pitch"] = 1.0
        as_dict["Loop"] = False
        as_dict["Mute"] = False
        apply_audiosource_spatial_gate(as_dict, battle_only=False)

        if existing_as is not None:
            as_pid = existing_as.path_id
            existing_as.save_typetree(as_dict, nodes=sf.types[as_tidx].nodes)
        else:
            as_pid = ac_pid + 1
            while as_pid in sf.objects:
                as_pid += 1
            _add_obj(as_pid, as_tidx, sf.types[as_tidx], as_dict)
            go_tr = root_go.read_typetree()
            comps = go_tr.get("m_Component", [])
            if not any((c.get("component") or {}).get("m_PathID") == as_pid for c in comps):
                comps.append({"component": {"m_FileID": 0, "m_PathID": as_pid}})
                go_tr["m_Component"] = comps
                root_go.save_typetree(go_tr)
            # Insert into m_PreloadTable right at target container's slice (shift later preloadIndices by +2)
            pt = list(ab_tr.get("m_PreloadTable", []))
            cont = list(ab_tr.get("m_Container", []))
            if target_cont_idx >= 0:
                cinfo = cont[target_cont_idx][1]
                ins_at = int(cinfo.get("preloadIndex", 0)) + int(cinfo.get("preloadSize", 0))
                pt.insert(ins_at, {"m_FileID": 0, "m_PathID": as_pid})
                pt.insert(ins_at, {"m_FileID": 0, "m_PathID": ac_pid})
                cinfo["preloadSize"] = int(cinfo.get("preloadSize", 0)) + 2
                for j, (_, oinfo) in enumerate(cont):
                    if j != target_cont_idx and int(oinfo.get("preloadIndex", 0)) >= ins_at:
                        oinfo["preloadIndex"] = int(oinfo.get("preloadIndex", 0)) + 2
                ab_tr["m_PreloadTable"] = pt
                ab_tr["m_Container"] = cont
                ab_obj.save_typetree(ab_tr)

        new_b = bytes(env.file.save(packer="lz4"))
        nfh, nfc, nfs = _write_cache_bundle(dc, new_b)
        new_dm_raw = ym.patch_manifest_bytes(draw, [(b, nfh, nfc, nfs)])
        ge.atomic_write_bytes(dmp, new_dm_raw)
        ge.atomic_write_bytes(dhp, ym.compute_md5(new_dm_raw).encode("ascii"))

        st = load_skill_fx_state(data_root)
        orig_d = _record_orig_bundle(st, DEF_PKG, b.name, b.fhash, b.fcrc, int(b.fsize))
        eid = f"st_voice_{pid_s}_{mode}"
        st["entries"] = [e for e in st["entries"] if e.get("id") != eid]
        st["entries"].append(
            {
                "id": eid,
                "kind": "st_voice",
                "pet_id": pid_s,
                "action_mode": mode,
                "audio_name": os.path.basename(audio_path),
                "audio_path": os.path.abspath(audio_path),
                "delay_sec": dly,
                "duration": round(dur, 2),
                "def_patch": {**orig_d, "version": dver, "bundle_name": b.name, "new_fhash": nfh},
                "updated_at": _now_str(),
            }
        )
        save_skill_fx_state(data_root, st)
        log(f"[次世代演出语音] 已为 #{pid_s} 动作 {mode} 注入原生语音 {os.path.basename(audio_path)} ({dur:.2f}s, 延时 {dly:.2f}s)")
        return {"id": eid, "pet_id": pid_s, "action_mode": mode, "duration": round(dur, 2), "delay_sec": dly}


# ---------------------------------------------------------------------------
# 11. Live-Status Inspection & Weekly-Update Auto-Reload for All SkillFX Entries
# ---------------------------------------------------------------------------
def inspect_skill_fx_live_status(game_root: str, data_root: str) -> Dict[str, Any]:
    """Check whether each recorded skill_fx entry & battle video audio switch is currently active in live manifests."""
    norm = ge.normalize_game_root(game_root)
    st = load_skill_fx_state(data_root)
    if not norm:
        return {"active_count": 0, "inactive_count": 0, "items": {}}
    _, _, _, _, pm = ym.load_package_manifest(norm, PET_PKG)
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, _, _, _, cm = ym.load_package_manifest(norm, CFG_PKG)
    cfg_fh = cm.bundles[0].fhash if cm.bundles else ""

    items: Dict[str, Dict[str, Any]] = {}
    active_cnt = 0
    inactive_cnt = 0

    bva = st.get("battle_video_audio")
    if bva and bva.get("new_fhash"):
        cur_b = dm.bundle_by_name.get("game_ui_battle")
        ok = bool(cur_b and cur_b.fhash == bva["new_fhash"])
        if not ok and cur_b:
            try:
                ok = bool(get_battle_video_audio_status(norm).get("enabled"))
            except Exception:
                ok = False
        items["battle_video_audio"] = {"live": ok, "reason": "已生效" if ok else "周更已覆盖，需重载"}
        if ok:
            active_cnt += 1
        else:
            inactive_cnt += 1

    for e in st.get("entries") or []:
        eid = str(e.get("id") or "")
        ok = True
        reasons: List[str] = []
        vid_paths = [str(ap) for ap in (e.get("video_assets") or []) if ap]
        if not vid_paths and e.get("video_asset"):
            vid_paths = [str(e["video_asset"])]
        for vap in vid_paths:
            if not dm.find_asset(vap) and not pm.find_asset(vap):
                ok = False
                reasons.append("虚拟视频未注册")
                break
        pp = e.get("pet_patch")
        if pp and pp.get("bundle_name") and pp.get("new_fhash"):
            cur = pm.bundle_by_name.get(pp["bundle_name"])
            if not cur or cur.fhash != pp["new_fhash"]:
                # Allow stacked edits on same ppets bundle by checking orig_fhash changed
                if not cur or cur.fhash == pp.get("orig_fhash"):
                    ok = False
                    reasons.append("模型包已回退官方")
        sv = e.get("skill_voice") or {}
        for ap in sv.get("skill_assets") or ([sv["skill_asset"]] if sv.get("skill_asset") else []):
            if not dm.find_asset(ap):
                ok = False
                reasons.append("虚拟技能语音缺失")
                break
        if e.get("signboard_asset") and not dm.find_asset(e["signboard_asset"]):
            ok = False
            reasons.append("看板语音缺失")
        dp_rec = e.get("def_patch")
        if dp_rec and dp_rec.get("bundle_name"):
            cur = dm.bundle_by_name.get(dp_rec["bundle_name"])
            if not cur or cur.fhash == dp_rec.get("orig_fhash"):
                ok = False
                reasons.append("演出包已回退官方")
        cp = e.get("cfg_patch")
        if cp and cp.get("orig_fhash") and cfg_fh == cp.get("orig_fhash"):
            ok = False
            reasons.append("配置表已回退官方")
        items[eid] = {"live": ok, "reason": "已生效" if ok else (" / ".join(reasons) or "需重载")}
        if ok:
            active_cnt += 1
        else:
            inactive_cnt += 1

    return {"active_count": active_cnt, "inactive_count": inactive_cnt, "items": items}


def reload_inactive_skill_fx(
    game_root: str,
    data_root: str,
    *,
    force: bool = False,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Re-apply any skill_fx entries invalidated by a weekly game update."""
    norm = _ensure_game_writable(game_root)
    live = inspect_skill_fx_live_status(norm, data_root)
    st = load_skill_fx_state(data_root)
    reloaded = 0
    failed: List[str] = []

    bva = st.get("battle_video_audio")
    if bva and (force or not (live["items"].get("battle_video_audio") or {}).get("live", True)):
        try:
            set_battle_video_audio_enabled(norm, data_root, True, log=log)
            reloaded += 1
        except Exception as exc:
            failed.append(f"战斗视频声音: {exc}")

    for e in list(st.get("entries") or []):
        eid = str(e.get("id") or "")
        if not force and (live["items"].get(eid) or {}).get("live", True):
            continue
        kind = e.get("kind")
        try:
            if kind == "signboard_voice":
                install_signboard_voice(
                    norm,
                    data_root,
                    int(e["pet_id"]),
                    str(e.get("content") or ""),
                    audio_path=e.get("audio_path") or None,
                    existing_voice_id="" if e.get("audio_path") else str(e.get("voice_id") or ""),
                    rec_id=e.get("rec_id"),
                    log=log,
                )
                reloaded += 1
            elif kind == "st_voice" and e.get("audio_path") and os.path.isfile(e["audio_path"]):
                install_skilltimeline_action_voice(
                    norm,
                    data_root,
                    str(e["pet_id"]),
                    str(e.get("action_mode") or ""),
                    str(e["audio_path"]),
                    delay_sec=float(e.get("delay_sec") or 0.0),
                    log=log,
                )
                reloaded += 1
            elif kind == "skill_video":
                mp4_p = str(e.get("mp4_cache_path") or "").strip()
                if not (mp4_p and os.path.isfile(mp4_p)):
                    mp4_nm = os.path.basename(str(e.get("mp4_name") or "").strip())
                    cands: List[str] = []
                    if mp4_nm:
                        base_alt = mp4_nm.replace("_x1p25.mp4", ".mp4")
                        for fn_c in (mp4_nm, base_alt):
                            cands.extend(
                                [
                                    os.path.join(data_root, "skill_fx_cache", fn_c),
                                    os.path.join(data_root, "exports", "seerplan_videos", "_speed_cache", fn_c),
                                    os.path.join(data_root, "exports", "seerplan_videos", fn_c),
                                    os.path.join(data_root, "exports", "seerplan_videos", "videos", fn_c),
                                ]
                            )
                    mp4_p = next((p for p in cands if p and os.path.isfile(p)), "")
                if mp4_p:
                    install_pet_skill_video(
                        norm,
                        data_root,
                        str(e["pet_id"]),
                        int(e["skill_id"]),
                        mp4_p,
                        source_seq=str(e.get("source_seq") or "__hit_tail__:auto"),
                        trigger_frame=int(e.get("trigger_frame", 0) or 0),
                        enable_audio=bool(e.get("enable_audio", True)),
                        log=log,
                    )
                    reloaded += 1
                else:
                    msg = f"{eid}: 找不到缓存视频文件 ({e.get('mp4_name') or '无'})"
                    failed.append(msg)
                    log(f"[大招重载跳过] {msg}")
            elif kind == "pet_voice":
                ap_p = str(e.get("appear_cache_path") or "").strip()
                if not (ap_p and os.path.isfile(ap_p)):
                    ap_nm = os.path.basename(str(e.get("appear_audio") or "").strip())
                    pid_s = str(e.get("pet_id") or "").strip()
                    vcands = []
                    if ap_nm:
                        vcands = [
                            os.path.join(data_root, "skill_fx_cache", ap_nm),
                            os.path.join(data_root, "exports", "seerplan_videos", "voices", pid_s, ap_nm),
                            os.path.join(data_root, "exports", "seerplan_videos", "voices", ap_nm),
                        ]
                    ap_p = next((p for p in vcands if p and os.path.isfile(p)), "")
                cat_paths = {
                    k: v for k, v in (e.get("category_cache_paths") or {}).items() if v and os.path.isfile(str(v))
                }
                fifth_p = str(e.get("fifth_cache_path") or "").strip()
                if not (fifth_p and os.path.isfile(fifth_p)):
                    fifth_p = ""
                if ap_p or cat_paths or fifth_p:
                    install_pet_multi_skill_voices(
                        norm,
                        data_root,
                        str(e["pet_id"]),
                        appear_audio_path=ap_p or None,
                        category_audio_paths=cat_paths,
                        fifth_override_audio_path=fifth_p or None,
                        appear_voice_pool=e.get("appear_voice_pool") or None,
                        rotate_appear_on_startup=bool(e.get("rotate_appear_on_startup", False)),
                        speed_guard=float(e.get("speed_guard", 2.0) or 2.0),
                        trim_silence=bool(e.get("trim_silence", True)),
                        battle_only_appear=bool(e.get("battle_only_appear", True)),
                        log=log,
                    )
                    reloaded += 1
                else:
                    msg = f"{eid}: 找不到缓存语音文件 ({e.get('appear_audio') or '无'})"
                    failed.append(msg)
                    log(f"[语音重载跳过] {msg}")
            elif kind == "skill_action" and e.get("seqs"):
                seqs = list(e["seqs"])
                bind_pet_skill_action(
                    norm, data_root, str(e["pet_id"]), int(e["skill_id"]), seqs[0], extra_seqs=seqs[1:], log=log
                )
                reloaded += 1
        except Exception as exc:
            failed.append(f"{eid}: {exc}")

    return {"reloaded": reloaded, "failed": failed}


def rotate_appear_voice_pools(
    game_root: str,
    data_root: str,
    *,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Rotate multi-line battle appear voice pools to the next line on startup (only when game is closed)."""
    if ge.detect_running_game_process():
        return {"rotated": 0}
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"rotated": 0}
    st = load_skill_fx_state(data_root)
    rotated = 0
    for e in list(st.get("entries") or []):
        if e.get("kind") != "pet_voice" or not e.get("rotate_appear_on_startup"):
            continue
        pool = [p for p in (e.get("appear_voice_pool") or []) if p and os.path.isfile(p)]
        if len(pool) < 2:
            continue
        next_idx = (int(e.get("appear_pool_index", 0) or 0) + 1) % len(pool)
        next_ap = pool[next_idx]
        try:
            install_pet_multi_skill_voices(
                norm,
                data_root,
                str(e["pet_id"]),
                appear_audio_path=next_ap,
                category_audio_paths=e.get("category_cache_paths") or {},
                fifth_override_audio_path=e.get("fifth_cache_path") or None,
                appear_voice_pool=pool,
                rotate_appear_on_startup=True,
                speed_guard=float(e.get("speed_guard", 2.0) or 2.0),
                trim_silence=bool(e.get("trim_silence", True)),
                battle_only_appear=bool(e.get("battle_only_appear", True)),
                log=log,
            )
            st2 = load_skill_fx_state(data_root)
            for item in st2.get("entries") or []:
                if item.get("id") == e.get("id"):
                    item["appear_pool_index"] = next_idx
            save_skill_fx_state(data_root, st2)
            log(f"[登场语音轮换] #{e['pet_id']} 已自动切换至第 {next_idx + 1}/{len(pool)} 句登场语音")
            rotated += 1
        except Exception:
            pass
    return {"rotated": rotated}


def extract_installed_pet_video_mp4(game_root: str, pet_id: str, video_name: str) -> Optional[bytes]:
    """Read a live installed MP4 (official or SeerSkin virtual) from PetAnimPackage `Assets/Game/Videos/<pid>/<name>.mp4`."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return None
    pid_s = _clean_pid(pet_id)
    vname = re.sub(r"[^A-Za-z0-9_\-]", "", str(video_name or ""))
    if not vname:
        return None
    _, _, _, _, pm = ym.load_package_manifest(norm, PET_PKG)
    _, pc = ym.package_dirs(norm, PET_PKG)
    apath = f"Assets/Game/Videos/{pid_s}/{vname}.mp4"
    hit = pm.find_asset(apath)
    if not hit:
        model_pid = _resolve_pet_model_pid(norm, pid_s, pm)
        if model_pid != pid_s:
            hit = pm.find_asset(f"Assets/Game/Videos/{model_pid}/{vname}.mp4")
    if not hit:
        return None
    _, b = hit
    _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
    if not os.path.isfile(dp):
        return None
    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    for k, v in env.file.files.items():
        if k.endswith(".resource"):
            if hasattr(v, "bytes"):
                return bytes(v.bytes)
            if hasattr(v, "save"):
                return bytes(v.save())
            if hasattr(v, "read"):
                try:
                    v.seek(0)
                except Exception:
                    pass
                return bytes(v.read())
    return None


def extract_installed_pet_appear_wav(game_root: str, pet_id: str) -> Optional[bytes]:
    """Extract playable WAV bytes from a pet's live installed `ppets_<pid>` AudioClip (appear voice)."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return None
    pid_s = _clean_pid(pet_id)
    _, _, _, _, pm = ym.load_package_manifest(norm, PET_PKG)
    _, pc = ym.package_dirs(norm, PET_PKG)
    model_pid = _resolve_pet_model_pid(norm, pid_s, pm)
    b = pm.bundle_by_name.get(f"ppets_{model_pid}")
    if not b:
        return None
    _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
    if not os.path.isfile(dp):
        return None
    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    for o in env.objects:
        if o.type.name == "AudioClip":
            ac = o.read()
            samples = ac.samples
            if samples:
                return next(iter(samples.values()))
    return None


def extract_installed_skill_voice_wav(game_root: str, skill_id: int) -> Optional[bytes]:
    """Extract playable WAV bytes from a skill's live installed virtual voice bundle in DefaultPackage."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return None
    sid = int(skill_id or 0)
    if sid <= 0:
        return None
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, dc = ym.package_dirs(norm, DEF_PKG)
    hit = dm.find_asset(f"Assets/Game/Prefabs/Swf/skill/{sid}/{sid}.skill.prefab")
    if not hit:
        return None
    _, b = hit
    _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
    if not os.path.isfile(dp):
        return None
    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    for o in env.objects:
        if o.type.name == "AudioClip":
            ac = o.read()
            samples = ac.samples
            if samples:
                return next(iter(samples.values()))
    return None


def get_pet_preview_profile(game_root: str, data_root: str, pet_id: str) -> Dict[str, Any]:
    """Return full battle-simulator preview profile for a pet: skills, native moves flags, installed live videos & voices."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise SkillFxError("请先选择有效的游戏目录")
    pid_s = _clean_pid(pet_id)
    sk_info = list_pet_skills(norm, pid_s)
    st = load_skill_fx_state(data_root)
    entries = st.get("entries") or []

    # Check native official moves_<sid> availability in ONE single backup pass!
    native_moves: Dict[str, bool] = {}
    bak_native_names = _list_native_moves_from_backup(norm, data_root, pid_s)
    for s in sk_info.get("skills") or []:
        sid = int(s["id"])
        seq_nm = f"moves_{sid}"
        if seq_nm in bak_native_names:
            native_moves[str(sid)] = True
        elif s.get("has_moves_seq"):
            cur_sq = next((x for x in (sk_info.get("sequences") or []) if x.get("name") == seq_nm), None)
            if cur_sq and not any(str(lb).startswith("event_video_") for _, lb in (cur_sq.get("labels") or [])):
                native_moves[str(sid)] = True

    installed_videos: Dict[str, Dict[str, Any]] = {}
    installed_voices: Dict[str, Any] = {"appear": "", "by_action": {}, "by_skill": {}}

    # Always detect live embedded appear voice directly from ppets_<pid> (works even for pre-cache installs & SWF bundles!)
    if sk_info.get("has_appear_voice"):
        installed_voices["appear"] = f"/api/skill_fx/live_appear_audio/{pid_s}"

    # Detect live installed virtual skill voices directly from DefaultPackage (works even for pre-cache installs!)
    try:
        _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
        for s in sk_info.get("skills") or []:
            sid = int(s["id"])
            hit = dm.find_asset(f"Assets/Game/Prefabs/Swf/skill/{sid}/{sid}.skill.prefab")
            if hit and str(hit[1].name).startswith("seerskin_skillvoice_"):
                installed_voices["by_skill"][str(sid)] = f"/api/skill_fx/live_skill_audio/{sid}"
    except Exception:
        pass

    for e in entries:
        if str(e.get("pet_id")) != pid_s:
            continue
        if e.get("kind") == "skill_video":
            sid_s = str(e.get("skill_id") or "")
            vname = str(e.get("video_name") or f"s{sid_s}")
            installed_videos[sid_s] = {
                "skill_id": int(sid_s) if sid_s.isdigit() else 0,
                "video_name": vname,
                "mp4_name": e.get("mp4_name") or "",
                "source_seq": e.get("source_seq") or "__hit_tail__:auto",
                "url": f"/api/skill_fx/live_video/{pid_s}/{vname}",
            }
        elif e.get("kind") == "pet_voice":
            if not installed_voices["appear"] and e.get("appear_cache_path") and os.path.isfile(e["appear_cache_path"]):
                installed_voices["appear"] = e["appear_cache_path"]
            for ak, ap in (e.get("category_cache_paths") or {}).items():
                if ap and os.path.isfile(ap):
                    installed_voices["by_action"][ak] = ap
            if e.get("fifth_cache_path") and os.path.isfile(e["fifth_cache_path"]):
                installed_voices["by_action"]["fifth"] = e["fifth_cache_path"]
            sv = e.get("skill_voice") or {}
            for bs in sv.get("bound_skills") or []:
                sid_s = str(bs["id"])
                if sid_s not in installed_voices["by_skill"]:
                    act = bs.get("action")
                    if act and act in installed_voices["by_action"]:
                        installed_voices["by_skill"][sid_s] = installed_voices["by_action"][act]

    has_official_backup = False
    model_pid = str(sk_info.get("model_pid") or pid_s)
    orig_map = st.get("orig_bundles") or {}
    orig_rec = orig_map.get(f"{PET_PKG}:ppets_{model_pid}") or orig_map.get(f"{PET_PKG}:ppets_{pid_s}")
    if orig_rec and orig_rec.get("orig_fhash"):
        _, pc_chk = ym.package_dirs(norm, PET_PKG)
        _, orig_dp_chk, _ = ym.bundle_cache_paths(pc_chk, orig_rec["orig_fhash"])
        has_official_backup = os.path.isfile(orig_dp_chk)

    return {
        **sk_info,
        "native_moves": native_moves,
        "has_official_backup": has_official_backup,
        "installed_videos": installed_videos,
        "installed_voices": installed_voices,
    }
