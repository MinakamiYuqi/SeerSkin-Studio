"""LittleHero Studio: dossier, Spine 4.0 preview/part-splitter/animation cloner,
AudioClip WAV/FSB5 codec, VideoClip MP4 extractor/injector & DIY preset vault."""

from __future__ import annotations

import base64
from datetime import datetime
import hashlib
import io
import json
import os
import re
import struct
import threading
import uuid
import wave
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image
import UnityPy
from UnityPy.streams import EndianBinaryReader

from . import game_env as ge
from . import modes_catalog as mc
from . import sumo_studio as ss
from . import yoo_manifest as ym

LogFn = Callable[[str], None]

LH_UI_SLOTS: List[Tuple[str, str, Tuple[int, int], str]] = [
    ("miniPet", "藏品大图 / 展示立绘", (1280, 1280), "contain"),
    ("miniPet_Bg", "竖条背景 / 选人条幅", (204, 692), "cover"),
    ("minPet_item", "道具 / 奖励小图标", (128, 128), "contain"),
    ("minpet_collection", "藏品列表与对局头像", (128, 128), "cover"),
]

LH_ANIM_LABELS: Dict[str, str] = {
    "stay": "待机 (stay)",
    "walk": "移动 / 跑步 (walk)",
    "attack": "普攻 (attack)",
    "attack_sp": "淘汰大招 (attack_sp)",
    "injured": "受击 (injured)",
    "defeated": "战败 (defeated)",
    "spact_1": "个性动作 1 (spact_1)",
    "spact_2": "个性动作 2 (spact_2)",
    "spact_3": "个性动作 3 (spact_3)",
    "spect_1": "个性动作 1 (spect_1)",
    "spect_2": "个性动作 2 (spect_2)",
    "enter": "入场动画 (enter)",
    "upgrade": "升星动画 (upgrade)",
    "hit": "命中动作 (hit)",
    "skill_end": "大招收尾 (skill_end)",
    "hat": "帽子形态 1 (hat)",
    "hat2": "帽子形态 2 (hat2)",
    "idle": "待机 (idle)",
    "animation": "默认动画 (animation)",
}

# Known video clips mapped to LittleHero IDs
LH_VIDEO_BY_PLAYER_ID: Dict[str, str] = {
    "4": "diduo_effect_attack_sp_mov",
    "13": "akexiya_effect_attack_sp_mov",
    "20": "lingshenSP_effect_attack_sp_mov",
}

LH_VIDEO_LABELS: Dict[str, str] = {
    "diduo_effect_attack_sp_mov": "蒂朵 · 专属淘汰大招动画",
    "akexiya_effect_attack_sp_mov": "极度冰凌·阿克希亚 · 专属淘汰大招动画",
    "lingshenSP_effect_attack_sp_mov": "圣光灵神SP · 专属淘汰大招动画",
    "autocard_loadScene": "群星牌 · 进场加载过场视频",
}

_PRESETS_LOCK = threading.RLock()
_BYTES_CACHE_LOCK = threading.RLock()
_BYTES_CACHE: Dict[Tuple[str, str, str], Any] = {}


class LittleHeroStudioError(RuntimeError):
    """Domain error for LittleHero Studio operations."""


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_key(val: Any) -> str:
    s = str(val or "").strip()
    if not s or not re.match(r"^[A-Za-z0-9_\-\.]+$", s):
        raise LittleHeroStudioError(f"非法的资源标识: {val!r}")
    return s


# ------------------------------------------------------------------
# Spine 4.0.x Binary Animation Inspector & Lossless Alias Cloner
# ------------------------------------------------------------------
class _Spine4AnimInspector(ss._Spine4BinInspector):
    """Exact Spine 4.0.x binary reader extending skin parser through events & animations."""

    def __init__(self, data: bytes):
        super().__init__(data)
        self.event_audio_flags: List[bool] = []
        self.animations: List[Dict[str, Any]] = []
        self.anims_count_offset: int = 0
        self.anims_count_bytes: bytes = b""
        self.anims_end_offset: int = 0

    def _skip_curve(self, bezier_channels: int) -> None:
        ct = self.u8()
        if ct == 2:  # CURVE_BEZIER
            self.p += 16 * bezier_channels

    def _skip_timeline1(self, frame_count: int) -> None:
        self.varint(True)  # bezierCount
        for frame in range(frame_count):
            self.p += 8  # time(4) + value(4)
            if frame > 0:
                self._skip_curve(1)

    def _skip_timeline2(self, frame_count: int) -> None:
        self.varint(True)  # bezierCount
        for frame in range(frame_count):
            self.p += 12  # time(4) + v1(4) + v2(4)
            if frame > 0:
                self._skip_curve(2)

    def parse_all_animations(self) -> Dict[str, Any]:
        skin_info = self.parse()
        self.p = int(skin_info["skins_section_end"])

        # Events section
        ev_cnt = self.varint(True)
        self.event_audio_flags = []
        for _ in range(ev_cnt):
            self.read_str_ref()  # name
            self.varint(False)  # intValue
            self.p += 4  # floatValue
            self.read_str()  # stringValue
            audio_path = self.read_str()
            if audio_path:
                self.p += 8  # volume(4) + balance(4)
                self.event_audio_flags.append(True)
            else:
                self.event_audio_flags.append(False)

        # Animations section
        self.anims_count_offset = self.p
        anim_cnt = self.varint(True)
        self.anims_count_bytes = self.d[self.anims_count_offset : self.p]
        self.animations = []

        for _ in range(anim_cnt):
            a_start = self.p
            a_name = self.read_str() or ""
            body_start = self.p
            self.varint(True)  # numTimelines

            # 1) Slot timelines
            for _ in range(self.varint(True)):
                self.varint(True)  # slotIndex
                for _ in range(self.varint(True)):
                    tl_type = self.u8()
                    fc = self.varint(True)
                    if tl_type == 0:  # SLOT_ATTACHMENT
                        for _ in range(fc):
                            self.p += 4  # time
                            self.read_str_ref()
                    elif tl_type == 1:  # SLOT_RGBA
                        self.varint(True)  # bezierCount
                        for frame in range(fc):
                            self.p += 8  # time(4) + rgba(4)
                            if frame > 0:
                                self._skip_curve(4)
                    elif tl_type == 2:  # SLOT_RGB
                        self.varint(True)
                        for frame in range(fc):
                            self.p += 7  # time(4) + rgb(3)
                            if frame > 0:
                                self._skip_curve(3)
                    elif tl_type == 3:  # SLOT_RGBA2
                        self.varint(True)
                        for frame in range(fc):
                            self.p += 11  # time(4) + rgba(4) + rgb2(3)
                            if frame > 0:
                                self._skip_curve(7)
                    elif tl_type == 4:  # SLOT_RGB2
                        self.varint(True)
                        for frame in range(fc):
                            self.p += 10  # time(4) + rgb(3) + rgb2(3)
                            if frame > 0:
                                self._skip_curve(6)
                    elif tl_type == 5:  # SLOT_ALPHA
                        self.varint(True)
                        for frame in range(fc):
                            self.p += 5  # time(4) + a(1)
                            if frame > 0:
                                self._skip_curve(1)
                    else:
                        raise LittleHeroStudioError(f"未知的 Spine Slot Timeline 类型: {tl_type}")

            # 2) Bone timelines
            for _ in range(self.varint(True)):
                self.varint(True)  # boneIndex
                for _ in range(self.varint(True)):
                    tl_type = self.u8()
                    fc = self.varint(True)
                    if tl_type in (0, 2, 3, 5, 6, 8, 9):
                        self._skip_timeline1(fc)
                    elif tl_type in (1, 4, 7):
                        self._skip_timeline2(fc)
                    else:
                        raise LittleHeroStudioError(f"未知的 Spine Bone Timeline 类型: {tl_type}")

            # 3) IK constraint timelines
            for _ in range(self.varint(True)):
                self.varint(True)  # index
                fc = self.varint(True)
                self.varint(True)  # bezierCount
                for frame in range(fc):
                    self.p += 4 + 4 + 4  # time, mix, softness
                    if frame > 0:
                        self._skip_curve(2)
                    self.p += 3  # bendDir, compress, stretch

            # 4) Transform constraint timelines
            for _ in range(self.varint(True)):
                self.varint(True)  # index
                fc = self.varint(True)
                self.varint(True)  # bezierCount
                for frame in range(fc):
                    self.p += 4 + 4 * 6  # time + 6 mixes
                    if frame > 0:
                        self._skip_curve(6)

            # 5) Path constraint timelines
            for _ in range(self.varint(True)):
                self.varint(True)  # index
                for _ in range(self.varint(True)):
                    tl_type = self.u8()
                    fc = self.varint(True)
                    if tl_type in (0, 1):  # POSITION / SPACING
                        self._skip_timeline1(fc)
                    elif tl_type == 2:  # MIX
                        self.varint(True)  # bezierCount
                        for frame in range(fc):
                            self.p += 4 + 4 * 3  # time + mixRotate, mixX, mixY
                            if frame > 0:
                                self._skip_curve(3)
                    else:
                        raise LittleHeroStudioError(f"未知的 Spine Path Timeline 类型: {tl_type}")

            # 6) Deform timelines
            for _ in range(self.varint(True)):
                self.varint(True)  # skinIndex
                for _ in range(self.varint(True)):
                    self.varint(True)  # slotIndex
                    for _ in range(self.varint(True)):
                        self.read_str_ref()  # attachmentName
                        fc = self.varint(True)
                        self.varint(True)  # bezierCount
                        for frame in range(fc):
                            self.p += 4  # time
                            if frame > 0:
                                self._skip_curve(1)
                            end_len = self.varint(True)
                            if end_len > 0:
                                self.varint(True)  # start
                                self.p += 4 * end_len

            # 7) DrawOrder timeline
            do_cnt = self.varint(True)
            for _ in range(do_cnt):
                self.p += 4  # time
                oc = self.varint(True)
                for _ in range(oc):
                    self.varint(True)  # slotIndex
                    self.varint(True)  # offset

            # 8) Event timeline
            ev_tl_cnt = self.varint(True)
            for _ in range(ev_tl_cnt):
                self.p += 4  # time
                ev_idx = self.varint(True)
                self.varint(False)  # intValue
                self.p += 4  # floatValue
                if self.bool():  # has string override
                    self.read_str()
                if ev_idx < len(self.event_audio_flags) and self.event_audio_flags[ev_idx]:
                    self.p += 8  # volume + balance

            a_end = self.p
            self.animations.append(
                {
                    "name": a_name,
                    "start": a_start,
                    "body_start": body_start,
                    "end": a_end,
                    "body_bytes": self.d[body_start:a_end],
                }
            )

        self.anims_end_offset = self.p
        return {
            "version": skin_info["version"],
            "animations": self.animations,
            "anims_count_offset": self.anims_count_offset,
            "anims_end_offset": self.anims_end_offset,
            "trailing_bytes": len(self.d) - self.anims_end_offset,
        }


def _encode_spine_str(s: str) -> bytes:
    b = s.encode("utf-8")
    return ss._encode_varint_pos(len(b) + 1) + b


def list_spine4_animations(skel_bytes: bytes) -> List[str]:
    """Return ordered list of animation names inside a Spine 4.0 .skel binary."""
    insp = _Spine4AnimInspector(skel_bytes)
    info = insp.parse_all_animations()
    return [a["name"] for a in info["animations"]]


def clone_spine4_animations(skel_bytes: bytes, alias_map: Dict[str, str]) -> bytes:
    """Losslessly append cloned animation aliases (new_name -> existing_src_name) to a Spine 4.0 .skel."""
    if not alias_map:
        return skel_bytes
    insp = _Spine4AnimInspector(skel_bytes)
    info = insp.parse_all_animations()
    if info["trailing_bytes"] != 0:
        raise LittleHeroStudioError(
            f"Spine .skel 动画段末尾存在未知残留字节 ({info['trailing_bytes']} B)，已中止安全克隆"
        )
    by_name = {a["name"]: a for a in info["animations"]}
    to_append = bytearray()
    added = 0
    for new_name, src_name in alias_map.items():
        nn = str(new_name or "").strip()
        sn = str(src_name or "").strip()
        if not nn or not sn or nn in by_name:
            continue
        src = by_name.get(sn)
        if src is None:
            continue
        to_append.extend(_encode_spine_str(nn))
        to_append.extend(src["body_bytes"])
        by_name[nn] = src
        added += 1

    if added == 0:
        return skel_bytes

    cnt_off = insp.anims_count_offset
    cnt_end = cnt_off + len(insp.anims_count_bytes)
    new_cnt = len(info["animations"]) + added
    return (
        skel_bytes[:cnt_off]
        + ss._encode_varint_pos(new_cnt)
        + skel_bytes[cnt_end : insp.anims_end_offset]
        + bytes(to_append)
    )


# ------------------------------------------------------------------
# Spine 4.0 .atlas Region Parser & Part Splitter / Rebuilder
# ------------------------------------------------------------------
def parse_spine_atlas_regions(atlas_text: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Parse Spine 4.0 .atlas (supports both bounds/offsets and xy/size/orig/offset syntax).

    Returns (pages, regions).
    """
    lines = atlas_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    pages: List[Dict[str, Any]] = []
    regions: List[Dict[str, Any]] = []
    cur_page: Optional[Dict[str, Any]] = None
    cur_reg: Optional[Dict[str, Any]] = None
    expect_page = True

    def flush_reg() -> None:
        nonlocal cur_reg
        if cur_reg is not None:
            regions.append(cur_reg)
            cur_reg = None

    for raw_ln in lines:
        ln = raw_ln.strip()
        if not ln:
            flush_reg()
            cur_page = None
            expect_page = True
            continue
        if ":" not in ln:
            flush_reg()
            if expect_page:
                cur_page = {"name": ln, "width": 0, "height": 0, "pma": False}
                pages.append(cur_page)
                expect_page = False
            else:
                cur_reg = {
                    "page": cur_page["name"] if cur_page else "",
                    "name": ln,
                    "x": 0,
                    "y": 0,
                    "w": 0,
                    "h": 0,
                    "rotate": 0,  # CW degrees in atlas: 0, 90, 180, 270
                    "orig_w": 0,
                    "orig_h": 0,
                    "off_x": 0,
                    "off_y": 0,
                    "index": -1,
                }
        else:
            k, v = ln.split(":", 1)
            k = k.strip().lower()
            v = v.strip()
            if cur_reg is None and cur_page is not None:
                if k == "size":
                    parts = [int(p.strip()) for p in v.split(",")]
                    if len(parts) >= 2:
                        cur_page["width"], cur_page["height"] = parts[0], parts[1]
                elif k == "pma":
                    cur_page["pma"] = v.lower() == "true"
            elif cur_reg is not None:
                if k == "bounds":
                    p = [int(x.strip()) for x in v.split(",")]
                    if len(p) >= 4:
                        cur_reg["x"], cur_reg["y"], cur_reg["w"], cur_reg["h"] = p[:4]
                elif k == "xy":
                    p = [int(x.strip()) for x in v.split(",")]
                    if len(p) >= 2:
                        cur_reg["x"], cur_reg["y"] = p[:2]
                elif k == "size":
                    p = [int(x.strip()) for x in v.split(",")]
                    if len(p) >= 2:
                        cur_reg["w"], cur_reg["h"] = p[:2]
                elif k == "offsets":
                    p = [int(x.strip()) for x in v.split(",")]
                    if len(p) >= 4:
                        cur_reg["off_x"], cur_reg["off_y"], cur_reg["orig_w"], cur_reg["orig_h"] = p[:4]
                elif k == "orig":
                    p = [int(x.strip()) for x in v.split(",")]
                    if len(p) >= 2:
                        cur_reg["orig_w"], cur_reg["orig_h"] = p[:2]
                elif k == "offset":
                    p = [int(x.strip()) for x in v.split(",")]
                    if len(p) >= 2:
                        cur_reg["off_x"], cur_reg["off_y"] = p[:2]
                elif k == "rotate":
                    vl = v.lower()
                    if vl == "true":
                        cur_reg["rotate"] = 90
                    elif vl == "false":
                        cur_reg["rotate"] = 0
                    else:
                        try:
                            cur_reg["rotate"] = int(v) % 360
                        except ValueError:
                            cur_reg["rotate"] = 0
                elif k == "index":
                    try:
                        cur_reg["index"] = int(v)
                    except ValueError:
                        cur_reg["index"] = -1

    flush_reg()
    return pages, regions


def _atlas_crop_and_unrotate(atlas_im: Image.Image, reg: Dict[str, Any]) -> Image.Image:
    """Crop region from atlas image and rotate upright (undo Spine packing rotation)."""
    rot = int(reg.get("rotate", 0)) % 360
    x, y, w, h = int(reg["x"]), int(reg["y"]), int(reg["w"]), int(reg["h"])
    # In Spine atlas, when rotate=90/270 the packed box width & height are swapped
    pw, ph = (h, w) if rot in (90, 270) else (w, h)
    crop = atlas_im.crop((x, y, x + pw, y + ph))
    if rot == 90:
        # Packed 90° CCW in Spine -> rotate 90° CW (-90 in PIL) to restore upright
        return crop.transpose(Image.Transpose.ROTATE_270)
    elif rot == 270:
        return crop.transpose(Image.Transpose.ROTATE_90)
    elif rot == 180:
        return crop.transpose(Image.Transpose.ROTATE_180)
    return crop


def _part_rotate_for_atlas(part_im: Image.Image, reg: Dict[str, Any]) -> Image.Image:
    """Resize upright part PNG back to (w, h) and apply Spine packing rotation."""
    rot = int(reg.get("rotate", 0)) % 360
    w, h = int(reg["w"]), int(reg["h"])
    im = part_im.convert("RGBA")
    if im.size != (w, h):
        im = im.resize((w, h), Image.Resampling.LANCZOS)
    if rot == 90:
        return im.transpose(Image.Transpose.ROTATE_90)
    elif rot == 270:
        return im.transpose(Image.Transpose.ROTATE_270)
    elif rot == 180:
        return im.transpose(Image.Transpose.ROTATE_180)
    return im


def _safe_filename(name: str, idx: int) -> str:
    clean = re.sub(r'[<>:"/\\|?*]+', "_", str(name or f"part_{idx}")).strip(" .")
    return f"{idx:03d}_{clean}.png"


def _lh_parts_dir(data_root: str, res_key: str) -> str:
    return os.path.join(os.path.abspath(data_root), "exports", f"lh_{_safe_key(res_key)}_parts")


def split_littlehero_spine_parts(
    game_root: str,
    data_root: str,
    res_key: str,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Split a LittleHero Spine atlas into individual upright transparent PNG parts."""
    rk = _safe_key(res_key)
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise LittleHeroStudioError("游戏目录无效")
    _, _, _, _, dm = ym.load_package_manifest(norm, mc.DEFAULT_PKG)
    _, def_cdir = ym.package_dirs(norm, mc.DEFAULT_PKG)
    bn = mc.AUTOCARD_SPINE_CHAR_SHARE_FMT % rk.lower()
    b = dm.bundle_by_name.get(bn)
    if not b:
        raise LittleHeroStudioError(f"未找到小小精灵 Spine 资源包: {bn}")
    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        raise LittleHeroStudioError(f"本地尚未缓存小小精灵 Spine 包: {bn}")

    out_dir = _lh_parts_dir(data_root, rk)
    orig_dir = os.path.join(out_dir, "orig")
    parts_dir = os.path.join(out_dir, "parts")
    rebuilt_dir = os.path.join(out_dir, "rebuilt")
    for d in (orig_dir, parts_dir, rebuilt_dir):
        os.makedirs(d, exist_ok=True)

    env = UnityPy.load(dp)
    atlas_text = ""
    tex_images: Dict[str, Image.Image] = {}
    tex_sizes: Dict[str, Tuple[int, int]] = {}
    for obj in env.objects:
        if obj.type.name == "TextAsset":
            nm, raw = ss.extract_textasset_raw_bytes(obj)
            if nm.lower().endswith(".atlas"):
                atlas_text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
        elif obj.type.name == "Texture2D":
            t = obj.read()
            im = t.image.convert("RGBA")
            tex_images[t.m_Name] = im
            tex_sizes[t.m_Name] = im.size
            im.save(os.path.join(orig_dir, f"{t.m_Name}.png"), format="PNG")

    if not atlas_text or not tex_images:
        raise LittleHeroStudioError(f"小小精灵 {rk} 的 Spine 资源包中缺少 .atlas 或 Texture2D")

    pages, regions = parse_spine_atlas_regions(atlas_text)
    page_pma = {p["name"]: bool(p.get("pma")) for p in pages}

    # Resolve atlas page -> Texture2D name (stem match, case-insensitive)
    tex_by_low = {k.lower(): k for k in tex_images.keys()}
    manifest_parts: List[Dict[str, Any]] = []
    for idx, reg in enumerate(regions, 1):
        p_stem = os.path.splitext(reg["page"])[0]
        tname = tex_by_low.get(p_stem.lower()) or next(iter(tex_images.keys()))
        im_src = tex_images[tname]
        # Spine atlas coordinates may be scaled relative to actual texture dimensions
        declared_page = next((p for p in pages if p["name"] == reg["page"]), None)
        sx = (im_src.width / declared_page["width"]) if (declared_page and declared_page["width"] > 0) else 1.0
        sy = (im_src.height / declared_page["height"]) if (declared_page and declared_page["height"] > 0) else 1.0
        scaled_reg = dict(reg)
        if abs(sx - 1.0) > 1e-3 or abs(sy - 1.0) > 1e-3:
            scaled_reg["x"] = int(round(reg["x"] * sx))
            scaled_reg["y"] = int(round(reg["y"] * sy))
            scaled_reg["w"] = max(1, int(round(reg["w"] * sx)))
            scaled_reg["h"] = max(1, int(round(reg["h"] * sy)))
        part_im = _atlas_crop_and_unrotate(im_src, scaled_reg)
        fname = _safe_filename(reg["name"], idx)
        buf = io.BytesIO()
        part_im.save(buf, format="PNG")
        part_bytes = buf.getvalue()
        ge.atomic_write_bytes(os.path.join(parts_dir, fname), part_bytes)
        manifest_parts.append(
            {
                "filename": fname,
                "name": reg["name"],
                "page": reg["page"],
                "tex_name": tname,
                "pma": page_pma.get(reg["page"], True),
                "x": scaled_reg["x"],
                "y": scaled_reg["y"],
                "w": scaled_reg["w"],
                "h": scaled_reg["h"],
                "rotate": int(reg["rotate"]),
                "orig_sha256": _sha256_bytes(part_bytes),
                "tex_width": im_src.width,
                "tex_height": im_src.height,
            }
        )

    meta = {
        "res_key": rk,
        "out_dir": out_dir,
        "orig_dir": orig_dir,
        "parts_dir": parts_dir,
        "rebuilt_dir": rebuilt_dir,
        "textures": list(tex_images.keys()),
        "pages": pages,
        "parts": manifest_parts,
    }
    ge.atomic_write_json(os.path.join(out_dir, "manifest.json"), meta)
    log(f"[小小精灵拆件] {rk} 已拆解 {len(manifest_parts)} 个独立部件 -> {parts_dir}")
    return load_littlehero_parts_status(data_root, rk) or meta


def load_littlehero_parts_status(data_root: str, res_key: str) -> Optional[Dict[str, Any]]:
    rk = _safe_key(res_key)
    out_dir = _lh_parts_dir(data_root, rk)
    mpath = os.path.join(out_dir, "manifest.json")
    if not os.path.isfile(mpath):
        return None
    meta = ge.read_json(mpath, None)
    if not isinstance(meta, dict):
        return None
    parts_dir = meta.get("parts_dir") or os.path.join(out_dir, "parts")
    changed_count = 0
    for p in meta.get("parts", []):
        fp = os.path.join(parts_dir, p["filename"])
        if os.path.isfile(fp):
            with open(fp, "rb") as f:
                cur_sha = _sha256_bytes(f.read())
            is_chg = cur_sha != p.get("orig_sha256")
        else:
            is_chg = False
        p["changed"] = is_chg
        if is_chg:
            changed_count += 1
    meta["changed_count"] = changed_count
    meta["has_rebuilt"] = any(
        os.path.isfile(os.path.join(meta.get("rebuilt_dir") or os.path.join(out_dir, "rebuilt"), f"{tn}.png"))
        for tn in meta.get("textures", [])
    )
    return meta


def replace_littlehero_part(data_root: str, res_key: str, filename: str, src_path: str) -> Dict[str, Any]:
    meta = load_littlehero_parts_status(data_root, res_key)
    if not meta:
        raise LittleHeroStudioError("请先拆解该小小精灵部件")
    safe_fn = os.path.basename(filename)
    dst_path = os.path.join(meta["parts_dir"], safe_fn)
    if not os.path.isfile(dst_path):
        raise LittleHeroStudioError(f"目标部件不存在: {safe_fn}")
    if not os.path.isfile(src_path):
        raise LittleHeroStudioError(f"替换图片不存在: {src_path}")
    with Image.open(src_path) as im0:
        im0.convert("RGBA").save(dst_path, format="PNG")
    return load_littlehero_parts_status(data_root, res_key) or meta


def rebuild_littlehero_atlas_from_parts(
    data_root: str,
    res_key: str,
    log: LogFn = print,
) -> Tuple[Dict[str, bytes], List[str]]:
    """Rebuild full Spine Texture2D PNG(s) from original atlas + modified upright parts."""
    meta = load_littlehero_parts_status(data_root, res_key)
    if not meta:
        raise LittleHeroStudioError("尚未拆解部件，请先点击「一键按 Atlas 拆解部件」")
    orig_dir = meta["orig_dir"]
    parts_dir = meta["parts_dir"]
    rebuilt_dir = meta["rebuilt_dir"]
    os.makedirs(rebuilt_dir, exist_ok=True)

    changed_parts = [p for p in meta.get("parts", []) if p.get("changed")]
    canvases: Dict[str, Image.Image] = {}
    for tn in meta.get("textures", []):
        op = os.path.join(orig_dir, f"{tn}.png")
        if os.path.isfile(op):
            with Image.open(op) as im:
                canvases[tn] = im.convert("RGBA").copy()

    changed_names: List[str] = []
    for p in changed_parts:
        tn = p["tex_name"]
        if tn not in canvases:
            continue
        fp = os.path.join(parts_dir, p["filename"])
        with Image.open(fp) as pim:
            packed = _part_rotate_for_atlas(pim, p)
        x, y = int(p["x"]), int(p["y"])
        # Clear exact region before pasting so transparent areas replace original pixels cleanly
        empty = Image.new("RGBA", packed.size, (0, 0, 0, 0))
        canvases[tn].paste(empty, (x, y))
        canvases[tn].paste(packed, (x, y))
        changed_names.append(p["name"])

    out_map: Dict[str, bytes] = {}
    for tn, im in canvases.items():
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        b = buf.getvalue()
        ge.atomic_write_bytes(os.path.join(rebuilt_dir, f"{tn}.png"), b)
        out_map[tn] = b

    log(f"[小小精灵回填] {res_key} 已重拼 {len(out_map)} 张图集（含 {len(changed_names)} 个已改部件）")
    return out_map, changed_names


# ------------------------------------------------------------------
# Spine 4.0 Asset Extractors (24 LittleHeroes + celebrate + 52 Roles)
# ------------------------------------------------------------------
def _resolve_spine_bundle_for_char(dm: ym.ParsedManifest, kind: str, key: str) -> str:
    k = _safe_key(key)
    if kind == "role":
        return f"art_autocard_spine_roles_role{k}_ani"
    return mc.AUTOCARD_SPINE_CHAR_SHARE_FMT % k.lower()


def get_character_spine_assets(
    game_root: str,
    kind: str,
    key: str,
    data_root: str = "",
    use_parts_override: bool = False,
) -> Dict[str, Any]:
    """Extract Spine 4.0 .skel (b64), .atlas, texture pages & animations for a LittleHero or Role."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise LittleHeroStudioError("游戏目录无效")
    kind_c = "role" if kind == "role" else "player"
    k = _safe_key(key)
    _, _, _, _, dm = ym.load_package_manifest(norm, mc.DEFAULT_PKG)
    _, def_cdir = ym.package_dirs(norm, mc.DEFAULT_PKG)
    bn = _resolve_spine_bundle_for_char(dm, kind_c, k)
    b = dm.bundle_by_name.get(bn)
    if not b:
        raise LittleHeroStudioError(f"未找到 Spine 资源包: {bn}")
    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        raise LittleHeroStudioError(f"本地尚未缓存 Spine 资源包: {bn}，请先在游戏中浏览对应界面")

    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    skel_bytes = b""
    atlas_text = ""
    tex_names: List[str] = []
    for obj in env.objects:
        if obj.type.name == "TextAsset":
            nm, raw = ss.extract_textasset_raw_bytes(obj)
            nl = nm.lower()
            if nl.endswith(".skel"):
                skel_bytes = raw
            elif nl.endswith(".atlas"):
                atlas_text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
        elif obj.type.name == "Texture2D":
            tex_names.append(obj.read().m_Name)

    if not skel_bytes or not atlas_text:
        raise LittleHeroStudioError(f"{bn} 缺少 .skel 或 .atlas 文件")

    pages, _ = parse_spine_atlas_regions(atlas_text)
    page_names = [p["name"] for p in pages] or [f"{tn}.png" for tn in tex_names]

    try:
        anim_ids = list_spine4_animations(skel_bytes)
    except Exception:
        anim_ids = []
    animations = [{"id": aid, "label": LH_ANIM_LABELS.get(aid, aid)} for aid in anim_ids]

    has_override = False
    if use_parts_override and data_root and kind_c == "player":
        reb_dir = os.path.join(_lh_parts_dir(data_root, k), "rebuilt")
        has_override = any(os.path.isfile(os.path.join(reb_dir, f"{tn}.png")) for tn in tex_names)

    return {
        "kind": kind_c,
        "key": k,
        "bundle_name": bn,
        "skel_b64": base64.b64encode(skel_bytes).decode("ascii"),
        "atlas_text": atlas_text,
        "pages": page_names,
        "textures": tex_names,
        "animations": animations,
        "using_parts_override": has_override,
    }


def get_character_spine_tex_png(
    game_root: str,
    kind: str,
    key: str,
    page_name: str,
    data_root: str = "",
    use_parts_override: bool = False,
) -> Optional[bytes]:
    k = _safe_key(key)
    kind_c = "role" if kind == "role" else "player"
    stem = os.path.splitext(os.path.basename(page_name))[0]

    if use_parts_override and data_root and kind_c == "player":
        reb_path = os.path.join(_lh_parts_dir(data_root, k), "rebuilt", f"{stem}.png")
        if os.path.isfile(reb_path):
            with open(reb_path, "rb") as f:
                return f.read()

    norm = ge.normalize_game_root(game_root)
    if not norm:
        return None
    _, _, _, _, dm = ym.load_package_manifest(norm, mc.DEFAULT_PKG)
    _, def_cdir = ym.package_dirs(norm, mc.DEFAULT_PKG)
    bn = _resolve_spine_bundle_for_char(dm, kind_c, k)
    b = dm.bundle_by_name.get(bn)
    if not b:
        return None
    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        return None
    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    target_low = stem.lower()
    fallback = None
    for obj in env.objects:
        if obj.type.name != "Texture2D":
            continue
        t = obj.read()
        if t.m_Name.lower() == target_low:
            buf = io.BytesIO()
            t.image.convert("RGBA").save(buf, format="PNG")
            return buf.getvalue()
        if fallback is None:
            fallback = t
    if fallback is not None:
        buf = io.BytesIO()
        fallback.image.convert("RGBA").save(buf, format="PNG")
        return buf.getvalue()
    return None


def export_littlehero_spine_texture(game_root: str, data_root: str, res_key: str, log: LogFn = print) -> Dict[str, Any]:
    rk = _safe_key(res_key)
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise LittleHeroStudioError("游戏目录无效")
    _, _, _, _, dm = ym.load_package_manifest(norm, mc.DEFAULT_PKG)
    _, def_cdir = ym.package_dirs(norm, mc.DEFAULT_PKG)
    bn = mc.AUTOCARD_SPINE_CHAR_SHARE_FMT % rk.lower()
    b = dm.bundle_by_name.get(bn)
    if not b:
        raise LittleHeroStudioError(f"未找到小小精灵 Spine 资源包: {bn}")
    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        raise LittleHeroStudioError(f"本地尚未缓存: {bn}")
    out_dir = os.path.join(os.path.abspath(data_root), "exports", f"lh_{rk}")
    os.makedirs(out_dir, exist_ok=True)
    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    exported = []
    for obj in env.objects:
        if obj.type.name == "Texture2D":
            t = obj.read()
            fp = os.path.join(out_dir, f"{t.m_Name}.png")
            t.image.convert("RGBA").save(fp, format="PNG")
            exported.append({"name": t.m_Name, "file": fp, "width": int(t.m_Width), "height": int(t.m_Height)})
            log(f"[小小精灵导出] {t.m_Name}.png ({t.m_Width}×{t.m_Height}) -> {fp}")
    return {"res_key": rk, "out_dir": out_dir, "textures": exported}


def export_littlehero_ui_textures(game_root: str, data_root: str, player_id: str, log: LogFn = print) -> Dict[str, Any]:
    pid = _safe_key(player_id)
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise LittleHeroStudioError("游戏目录无效")
    _, _, _, _, dm = ym.load_package_manifest(norm, mc.DEFAULT_PKG)
    _, def_cdir = ym.package_dirs(norm, mc.DEFAULT_PKG)
    b = dm.bundle_by_name.get(mc.AUTOCARD_MINIPET_BUNDLE)
    if not b:
        raise LittleHeroStudioError("清单中未找到 miniPet UI 合包")
    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        raise LittleHeroStudioError("本地尚未缓存 miniPet UI 合包")
    wanted = {f"{prefix}_{pid}".lower() for prefix, _, _, _ in LH_UI_SLOTS}
    out_dir = os.path.join(os.path.abspath(data_root), "exports", f"lh_ui_{pid}")
    os.makedirs(out_dir, exist_ok=True)
    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    exported = []
    for obj in env.objects:
        if obj.type.name != "Texture2D":
            continue
        t = obj.read()
        if t.m_Name.lower() in wanted:
            fp = os.path.join(out_dir, f"{t.m_Name}.png")
            t.image.convert("RGBA").save(fp, format="PNG")
            exported.append({"name": t.m_Name, "file": fp, "width": int(t.m_Width), "height": int(t.m_Height)})
            log(f"[小小精灵UI导出] {t.m_Name}.png ({t.m_Width}×{t.m_Height})")
    return {"player_id": pid, "out_dir": out_dir, "textures": exported}


# ------------------------------------------------------------------
# AudioClip WAV Reader & Pure-Python PCM16 FSB5 Encoder
# ------------------------------------------------------------------
def get_audio_clip_wav(game_root: str, bundle_name: str, clip_name: str) -> Optional[bytes]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return None
    bn = _safe_key(bundle_name)
    cn = str(clip_name or "").strip()
    if not cn:
        return None
    _, _, _, _, dm = ym.load_package_manifest(norm, mc.DEFAULT_PKG)
    _, def_cdir = ym.package_dirs(norm, mc.DEFAULT_PKG)
    b = dm.bundle_by_name.get(bn)
    if not b:
        return None
    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        return None

    ck = (bn, b.fhash, cn.lower())
    with _BYTES_CACHE_LOCK:
        if ck in _BYTES_CACHE:
            return _BYTES_CACHE[ck]

    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    target_low = cn.lower()
    for obj in env.objects:
        if obj.type.name != "AudioClip":
            continue
        ac = obj.read()
        if str(ac.m_Name).lower() == target_low:
            samps = ac.samples
            if not samps:
                return None
            wav_bytes = next(iter(samps.values()))
            with _BYTES_CACHE_LOCK:
                if len(_BYTES_CACHE) > 96:
                    _BYTES_CACHE.clear()
                _BYTES_CACHE[ck] = wav_bytes
            return wav_bytes
    return None


def export_audio_clip_wav(game_root: str, data_root: str, bundle_name: str, clip_name: str, log: LogFn = print) -> Dict[str, Any]:
    wav_bytes = get_audio_clip_wav(game_root, bundle_name, clip_name)
    if not wav_bytes:
        raise LittleHeroStudioError(f"无法从 {bundle_name} 解码音频 {clip_name}")
    out_dir = os.path.join(os.path.abspath(data_root), "exports", "lh_audio")
    os.makedirs(out_dir, exist_ok=True)
    safe_c = re.sub(r"[^A-Za-z0-9_\-]", "_", clip_name)
    fp = os.path.join(out_dir, f"{safe_c}.wav")
    ge.atomic_write_bytes(fp, wav_bytes)
    log(f"[小小精灵音频导出] {safe_c}.wav ({len(wav_bytes)//1024} KB) -> {fp}")
    return {"file": fp, "out_dir": out_dir, "size_bytes": len(wav_bytes)}


def build_pcm16_fsb5(pcm_bytes: bytes, sample_rate: int = 48000, channels: int = 1) -> bytes:
    """Wrap raw little-endian PCM16 frames in a valid FMOD FSB5 bank (verified by FMOD decoder)."""
    ch = 1 if channels <= 1 else 2
    freq_map = {8000: 1, 11000: 2, 11025: 3, 16000: 4, 22050: 5, 24000: 6, 32000: 7, 44100: 8, 48000: 9}
    if sample_rate not in freq_map:
        sample_rate = 48000
    freq_idx = freq_map[sample_rate]
    ch_bits = 0 if ch == 1 else 1
    num_frames = len(pcm_bytes) // (2 * ch)
    sh = 0 | (freq_idx << 1) | (ch_bits << 5) | (0 << 6) | (num_frames << 34)
    sample_hdr = struct.pack("<Q", sh)
    pad = (-len(pcm_bytes)) & 15
    data = pcm_bytes + (b"\x00" * pad)
    digest = hashlib.md5(pcm_bytes[:4096]).digest()
    hdr = struct.pack(
        "<4sIIIIIIII16s8s",
        b"FSB5",
        1,
        1,
        len(sample_hdr),
        0,
        len(data),
        2,  # FMOD_SOUND_FORMAT_PCM16
        0,
        0,
        digest,
        b"\x00" * 8,
    )
    return hdr + sample_hdr + data


def wav_bytes_to_pcm16_fsb5(wav_bytes: bytes) -> Tuple[bytes, int, int, float]:
    """Convert standard RIFF WAV bytes (8/16/24-bit PCM, mono/stereo) into PCM16 FSB5 bank."""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            ch = wf.getnchannels()
            sw = wf.getsampwidth()
            sr = wf.getframerate()
            nframes = wf.getnframes()
            raw = wf.readframes(nframes)
    except Exception as e:
        raise LittleHeroStudioError(f"无法读取 WAV 音频（请提供标准 PCM .wav 文件）: {e}")

    if ch < 1 or nframes <= 0:
        raise LittleHeroStudioError("WAV 音频为空或声道无效")

    # Convert sample width -> signed 16-bit ints per sample
    if sw == 1:
        samples = [(b - 128) << 8 for b in raw]
    elif sw == 2:
        samples = list(struct.unpack(f"<{len(raw)//2}h", raw))
    elif sw == 3:
        samples = []
        for i in range(0, len(raw) - 2, 3):
            v = raw[i] | (raw[i + 1] << 8) | (raw[i + 2] << 16)
            if v & 0x800000:
                v -= 0x1000000
            samples.append(v >> 8)
    elif sw == 4:
        samples = [int(v >> 16) for v in struct.unpack(f"<{len(raw)//4}i", raw)]
    else:
        raise LittleHeroStudioError(f"不支持的 WAV 位深: {sw * 8}-bit")

    # Collapse >2 channels to stereo
    if ch > 2:
        out_s = []
        for i in range(0, len(samples) - ch + 1, ch):
            out_s.append(samples[i])
            out_s.append(samples[i + 1])
        samples = out_s
        ch = 2

    # Resample to 48000 or 44100 if unsupported by FSB5 header index
    supported = {8000, 11000, 11025, 16000, 22050, 24000, 32000, 44100, 48000}
    target_sr = sr if sr in supported else (48000 if sr > 44100 else 44100)
    if target_sr != sr:
        in_frames = len(samples) // ch
        out_frames = max(1, int(round(in_frames * target_sr / sr)))
        resamp = []
        for of in range(out_frames):
            pos = of * (in_frames - 1) / max(1, out_frames - 1) if out_frames > 1 else 0.0
            i0 = int(pos)
            i1 = min(in_frames - 1, i0 + 1)
            frac = pos - i0
            for c in range(ch):
                v = samples[i0 * ch + c] * (1.0 - frac) + samples[i1 * ch + c] * frac
                resamp.append(max(-32768, min(32767, int(round(v)))))
        samples = resamp
        sr = target_sr

    pcm16 = struct.pack(f"<{len(samples)}h", *samples)
    duration = (len(samples) // ch) / float(sr)
    fsb5 = build_pcm16_fsb5(pcm16, sample_rate=sr, channels=ch)
    return fsb5, ch, sr, duration


def patch_audioclips_in_bundle(orig_bundle_bytes: bytes, clip_wav_overrides: Dict[str, bytes]) -> bytes:
    """Replace one or more AudioClip payloads inside a Unity AssetBundle with custom WAV -> PCM16 FSB5."""
    if not clip_wav_overrides:
        return orig_bundle_bytes
    norm_ov = {k.lower(): v for k, v in clip_wav_overrides.items()}
    env = UnityPy.load(orig_bundle_bytes)
    res_key = next((k for k in env.file.files if k.endswith(".resource")), None)
    if res_key is None:
        raise LittleHeroStudioError("音频包内缺少 .resource 流文件")
    old_res_obj = env.file.files[res_key]
    old_res = bytes(old_res_obj.bytes)
    new_res = bytearray()

    audio_objs = [o for o in env.objects if o.type.name == "AudioClip"]
    matched = 0
    for obj in audio_objs:
        tt = obj.read_typetree()
        nm = str(tt.get("m_Name", ""))
        mr = tt.get("m_Resource") or {}
        cur_off = int(mr.get("m_Offset", 0))
        cur_sz = int(mr.get("m_Size", 0))

        # Align each FSB5 sub-bank to 16 bytes
        align_pad = (-len(new_res)) & 15
        if align_pad:
            new_res.extend(b"\x00" * align_pad)
        new_off = len(new_res)

        if nm.lower() in norm_ov:
            fsb_bytes, ch, sr, dur = wav_bytes_to_pcm16_fsb5(norm_ov[nm.lower()])
            new_res.extend(fsb_bytes)
            mr["m_Offset"] = new_off
            mr["m_Size"] = len(fsb_bytes)
            tt["m_Resource"] = mr
            tt["m_Channels"] = ch
            tt["m_Frequency"] = sr
            tt["m_BitsPerSample"] = 16
            tt["m_Length"] = float(dur)
            tt["m_CompressionFormat"] = 0  # PCM
            obj.save_typetree(tt)
            matched += 1
        else:
            chunk = old_res[cur_off : cur_off + cur_sz]
            new_res.extend(chunk)
            mr["m_Offset"] = new_off
            mr["m_Size"] = len(chunk)
            tt["m_Resource"] = mr
            obj.save_typetree(tt)

    if matched == 0:
        raise LittleHeroStudioError(f"音频包中未找到要替换的语音: {list(clip_wav_overrides.keys())}")

    new_reader = EndianBinaryReader(bytes(new_res))
    new_reader.flags = getattr(old_res_obj, "flags", 0)
    env.file.files[res_key] = new_reader
    return bytes(env.file.save(packer="lz4"))


def retarget_cv_bundle_bytes(
    src_bundle_bytes: bytes,
    target_player_id: str,
    src_player_id: str,
    clip_wav_overrides: Optional[Dict[str, bytes]] = None,
) -> Tuple[bytes, List[str]]:
    """Retarget a LittleHero CV AssetBundle (e.g. 4 -> 1) and return (bundle_bytes, container_asset_paths)."""
    data = src_bundle_bytes
    if clip_wav_overrides:
        data = patch_audioclips_in_bundle(data, clip_wav_overrides)

    env = UnityPy.load(data)
    t_bn = mc.AUTOCARD_CV_BUNDLE_FMT % str(target_player_id)
    src_seg = f"/littlehero/{src_player_id}/"
    dst_seg = f"/littlehero/{target_player_id}/"
    new_paths: List[str] = []

    ab_found = False
    for obj in env.objects:
        if obj.type.name != "AssetBundle":
            continue
        ab = obj.read()
        ab_found = True
        ab.m_Name = t_bn
        if hasattr(ab, "m_AssetBundleName"):
            ab.m_AssetBundleName = t_bn
        new_cont = []
        for k, v in ab.m_Container:
            ks = str(k)
            nk = re.sub(re.escape(src_seg), dst_seg, ks, flags=re.IGNORECASE)
            new_cont.append((nk.lower(), v))
            if nk.lower().endswith(".wav") and nk.lower() not in new_paths:
                new_paths.append(nk.lower())
        ab.m_Container = new_cont
        ab.save()
        break

    if not ab_found:
        raise LittleHeroStudioError("来源 CV 语音包缺少 AssetBundle 对象")

    # Deterministic CAB rename to prevent Unity archive collision
    old_cab = next((k for k in env.file.files.keys() if k.startswith("CAB-") and "." not in k), None)
    if old_cab:
        new_cab = "CAB-" + hashlib.md5(f"seerskin_cv_cab:{target_player_id}:{src_player_id}:{old_cab}".encode("utf-8")).hexdigest()
        if new_cab != old_cab:
            new_files = {}
            for k, v in list(env.file.files.items()):
                nk = k.replace(old_cab, new_cab)
                if hasattr(v, "name") and isinstance(v.name, str):
                    v.name = v.name.replace(old_cab, new_cab)
                new_files[nk] = v
            env.file.files = new_files
            for obj in env.objects:
                if obj.type.name == "AudioClip":
                    tt = obj.read_typetree()
                    mr = tt.get("m_Resource") or {}
                    src_p = str(mr.get("m_Source") or "")
                    if old_cab in src_p:
                        mr["m_Source"] = src_p.replace(old_cab, new_cab)
                        tt["m_Resource"] = mr
                        obj.save_typetree(tt)

    return bytes(env.file.save(packer="lz4")), new_paths


# ------------------------------------------------------------------
# VideoClip MP4 Reader / Injector (art_autocard_video)
# ------------------------------------------------------------------
def _probe_mp4_duration_frames(mp4_bytes: bytes, fallback_fps: float = 29.97) -> Tuple[Optional[float], Optional[int]]:
    """Best-effort MP4 mvhd duration parser (pure Python, no ffmpeg required)."""
    idx = mp4_bytes.find(b"mvhd")
    if idx < 4 or idx + 28 > len(mp4_bytes):
        return None, None
    try:
        ver = mp4_bytes[idx + 4]
        if ver == 0 and idx + 24 <= len(mp4_bytes):
            timescale, duration = struct.unpack_from(">II", mp4_bytes, idx + 16)
        elif ver == 1 and idx + 36 <= len(mp4_bytes):
            timescale = struct.unpack_from(">I", mp4_bytes, idx + 24)[0]
            duration = struct.unpack_from(">Q", mp4_bytes, idx + 28)[0]
        else:
            return None, None
        if timescale > 0 and duration > 0:
            dur_s = duration / float(timescale)
            return dur_s, max(1, int(round(dur_s * fallback_fps)))
    except Exception:
        pass
    return None, None


def list_autocard_videos(game_root: str) -> List[Dict[str, Any]]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return []
    _, _, _, _, dm = ym.load_package_manifest(norm, mc.DEFAULT_PKG)
    _, def_cdir = ym.package_dirs(norm, mc.DEFAULT_PKG)
    b = dm.bundle_by_name.get(mc.AUTOCARD_VIDEO_BUNDLE)
    if not b:
        return []
    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        return []
    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    out: List[Dict[str, Any]] = []
    for obj in env.objects:
        if obj.type.name != "VideoClip":
            continue
        tt = obj.read_typetree()
        nm = str(tt.get("m_Name", ""))
        er = tt.get("m_ExternalResources") or {}
        fps = float(tt.get("m_FrameRate") or 29.97)
        frames = int(tt.get("m_FrameCount") or 0)
        out.append(
            {
                "name": nm,
                "label": LH_VIDEO_LABELS.get(nm, nm),
                "path_id": str(obj.path_id),
                "size_bytes": int(er.get("m_Size") or 0),
                "width": int(tt.get("Width") or tt.get("m_ProxyWidth") or 1920),
                "height": int(tt.get("Height") or tt.get("m_ProxyHeight") or 1080),
                "fps": round(fps, 2),
                "frames": frames,
                "duration_sec": round(frames / fps, 2) if fps > 0 else 0,
            }
        )
    out.sort(key=lambda x: x["name"])
    return out


def get_autocard_video_mp4(game_root: str, clip_name: str) -> Optional[bytes]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return None
    cn = _safe_key(clip_name)
    _, _, _, _, dm = ym.load_package_manifest(norm, mc.DEFAULT_PKG)
    _, def_cdir = ym.package_dirs(norm, mc.DEFAULT_PKG)
    b = dm.bundle_by_name.get(mc.AUTOCARD_VIDEO_BUNDLE)
    if not b:
        return None
    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        return None
    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    res_f = next((v for k, v in env.file.files.items() if k.endswith(".resource")), None)
    if res_f is None:
        return None
    target_low = cn.lower()
    for obj in env.objects:
        if obj.type.name != "VideoClip":
            continue
        tt = obj.read_typetree()
        if str(tt.get("m_Name", "")).lower() == target_low:
            er = tt.get("m_ExternalResources") or {}
            off = int(er.get("m_Offset", 0))
            sz = int(er.get("m_Size", 0))
            return bytes(res_f.bytes[off : off + sz])
    return None


def export_autocard_video_mp4(game_root: str, data_root: str, clip_name: str, log: LogFn = print) -> Dict[str, Any]:
    mp4 = get_autocard_video_mp4(game_root, clip_name)
    if not mp4:
        raise LittleHeroStudioError(f"未找到视频 {clip_name}")
    out_dir = os.path.join(os.path.abspath(data_root), "exports", "lh_videos")
    os.makedirs(out_dir, exist_ok=True)
    safe_c = re.sub(r"[^A-Za-z0-9_\-]", "_", clip_name)
    fp = os.path.join(out_dir, f"{safe_c}.mp4")
    ge.atomic_write_bytes(fp, mp4)
    log(f"[小小精灵视频导出] {safe_c}.mp4 ({len(mp4)//1024} KB) -> {fp}")
    return {"file": fp, "out_dir": out_dir, "size_bytes": len(mp4)}


def patch_videoclips_in_bundle(orig_bundle_bytes: bytes, mp4_overrides: Dict[str, bytes]) -> bytes:
    """Replace one or more VideoClip MP4 payloads inside art_autocard_video."""
    if not mp4_overrides:
        return orig_bundle_bytes
    norm_ov = {k.lower(): v for k, v in mp4_overrides.items()}
    env = UnityPy.load(orig_bundle_bytes)
    res_key = next((k for k in env.file.files if k.endswith(".resource")), None)
    if res_key is None:
        raise LittleHeroStudioError("视频包缺少 .resource 流文件")
    old_res_obj = env.file.files[res_key]
    old_res = bytes(old_res_obj.bytes)
    new_res = bytearray()
    matched = 0

    for obj in env.objects:
        if obj.type.name != "VideoClip":
            continue
        tt = obj.read_typetree()
        nm = str(tt.get("m_Name", ""))
        er = tt.get("m_ExternalResources") or {}
        cur_off = int(er.get("m_Offset", 0))
        cur_sz = int(er.get("m_Size", 0))
        new_off = len(new_res)
        if nm.lower() in norm_ov:
            mp4_b = norm_ov[nm.lower()]
            if len(mp4_b) < 32 or b"ftyp" not in mp4_b[:32]:
                raise LittleHeroStudioError(f"提供的文件不是有效的 MP4 视频 ({nm})")
            new_res.extend(mp4_b)
            er["m_Offset"] = new_off
            er["m_Size"] = len(mp4_b)
            tt["m_ExternalResources"] = er
            fps = float(tt.get("m_FrameRate") or 29.97)
            _, fc = _probe_mp4_duration_frames(mp4_b, fallback_fps=fps)
            if fc:
                tt["m_FrameCount"] = fc
            obj.save_typetree(tt)
            matched += 1
        else:
            chunk = old_res[cur_off : cur_off + cur_sz]
            new_res.extend(chunk)
            er["m_Offset"] = new_off
            er["m_Size"] = len(chunk)
            tt["m_ExternalResources"] = er
            obj.save_typetree(tt)

    if matched == 0:
        raise LittleHeroStudioError(f"视频包中未找到目标视频: {list(mp4_overrides.keys())}")

    new_reader = EndianBinaryReader(bytes(new_res))
    new_reader.flags = getattr(old_res_obj, "flags", 0)
    env.file.files[res_key] = new_reader
    return bytes(env.file.save(packer="lz4"))


# ------------------------------------------------------------------
# Full 6-Module Dossier Builder (24 LittleHeroes + 4 Videos + 52 Roles)
# ------------------------------------------------------------------
_CV_LEGACY_KEY_MAP: Dict[str, str] = {
    "voice_match_1": "voice_matchSuccess_1",
    "voice_match_2": "voice_matchSuccess_2",
    "voice_scene": "voice_gameStart",
    "voice_gamestart_1": "voice_battleRound_1",
    "voice_gamestart_2": "voice_battleRound_2",
}

_CV_EXTRA_LABELS: Dict[str, str] = {
    "voice_battleround_leiyi": "隐藏彩蛋 · 对阵雷伊-战斗开始",
    "voice_battlewin_leiyi": "隐藏彩蛋 · 对阵雷伊-胜利",
    "voice_battledraw_leiyi": "隐藏彩蛋 · 对阵雷伊-平局",
    "voice_battlelose_leiyi": "隐藏彩蛋 · 对阵雷伊-失败",
}


def _resolve_cv_audio_clip(voice_key: str, trigger_desc: str, clips_lower_map: Dict[str, str]) -> str:
    """Resolve official autoCardVideo.bytes voice_key to the real AudioClip name inside its bundle."""
    if "平局" in (trigger_desc or "") and "voice_battledraw" in clips_lower_map:
        return clips_lower_map["voice_battledraw"]
    kl = str(voice_key or "").strip().lower()
    if kl in clips_lower_map:
        return clips_lower_map[kl]
    mapped = _CV_LEGACY_KEY_MAP.get(kl)
    if mapped and mapped.lower() in clips_lower_map:
        return clips_lower_map[mapped.lower()]
    return voice_key


def _load_orig_or_live_config_table(game_root: str, data_root: str, table_name: str) -> Optional[bytes]:
    bak_dir = os.path.join(os.path.abspath(data_root), "backup", "extra_custom")
    if os.path.isdir(bak_dir):
        cands = sorted(
            fn for fn in os.listdir(bak_dir) if fn.startswith(f"orig_{table_name}_") and fn.endswith(".bytes")
        )
        if cands:
            with open(os.path.join(bak_dir, cands[-1]), "rb") as f:
                return f.read()
    cfgs = mc.load_config_textassets(game_root, (table_name,))
    return cfgs.get(table_name)


def get_littlehero_dossier(game_root: str, data_root: str = "") -> Dict[str, Any]:
    """Return full 6-module dossier for all 24 LittleHeroes, 4 Videos, and 52 AutoCard Roles."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"players": [], "videos": [], "roles": [], "cv_sources": [], "shell_presets": [], "sfx_diduo": []}
    _, _, _, _, dm = ym.load_package_manifest(norm, mc.DEFAULT_PKG)
    _, def_cdir = ym.package_dirs(norm, mc.DEFAULT_PKG)

    # Prefer official backups for clean catalog identity when swaps are active
    ap_raw = _load_orig_or_live_config_table(norm, data_root, "autocardPlayer") if data_root else None
    if not ap_raw:
        ap_raw = mc.load_config_textassets(norm, ("autocardPlayer",)).get("autocardPlayer")
    players_raw = mc.parse_autocard_player_bytes(ap_raw) if ap_raw else []

    # Read LIVE autoCardVideo.bytes so user-edited subtitles reflect immediately in studio
    cv_raw_live = mc.load_config_textassets(norm, ("autoCardVideo",)).get("autoCardVideo")
    cv_rows_all = mc.parse_autocard_video_bytes(cv_raw_live) if cv_raw_live else []
    cv_by_pid: Dict[str, List[Dict[str, Any]]] = {}
    for row in cv_rows_all:
        cv_by_pid.setdefault(str(row["player_id"]), []).append(row)

    # Index effects & CV assets per character
    effects_by_res: Dict[str, List[str]] = {}
    cv_assets_by_pid: Dict[str, List[str]] = {}
    sfx_diduo: List[str] = []
    for ap, _bid in dm.assets:
        al = ap.lower()
        if "/effect/" in al and al.endswith(".prefab") and "/autocard/effect/" in al:
            segs = ap.split("/")
            try:
                eidx = [s.lower() for s in segs].index("effect")
                if eidx + 2 < len(segs):
                    effects_by_res.setdefault(segs[eidx + 1].lower(), []).append(segs[-1])
            except ValueError:
                pass
        elif "/audio/cv/littlehero/" in al and al.endswith(".wav"):
            segs = ap.split("/")
            try:
                lidx = [s.lower() for s in segs].index("littlehero")
                if lidx + 2 < len(segs):
                    cv_assets_by_pid.setdefault(segs[lidx + 1], []).append(os.path.splitext(segs[-1])[0])
            except ValueError:
                pass
        elif "/audio/sfx/diduo/" in al and al.endswith(".mp3"):
            sfx_diduo.append(os.path.splitext(os.path.basename(ap))[0])

    # Read active backup metadata (for clean native_animations & skipping virtual CV bundles in cv_sources)
    orig_bundle_baks: Dict[str, str] = {}
    virtual_cv_bns: set[str] = set()
    if data_root:
        st_p = os.path.join(os.path.abspath(data_root), "backup", "extra_swaps.json")
        ust = ge.read_json(st_p, {}) if os.path.isfile(st_p) else {}
        if isinstance(ust, dict):
            try:
                def_ver = ym.locate_current_manifest(norm, mc.DEFAULT_PKG)[0]
            except Exception:
                def_ver = ""
            vb = (ust.get("baselines") or {}).get(def_ver) or {}
            for rbn, brec in (vb.get("bundles") or {}).items():
                rel = brec.get("orig_rel", "")
                if rel:
                    bp = os.path.join(os.path.abspath(data_root), "backup", rel)
                    if os.path.isfile(bp):
                        orig_bundle_baks[rbn] = bp
            virtual_cv_bns = set(vb.get("added_bundles") or [])

    mp_bundle = dm.bundle_by_name.get(mc.AUTOCARD_MINIPET_BUNDLE)
    mp_cached = bool(mp_bundle and os.path.isfile(ym.bundle_cache_paths(def_cdir, mp_bundle.fhash)[1]))

    players: List[Dict[str, Any]] = []
    cv_sources: List[Dict[str, Any]] = []
    shell_presets: List[Dict[str, Any]] = []
    for pl in sorted(players_raw, key=lambda x: int(x["id"])):
        pid = str(pl["id"])
        res = str(pl["res"])
        res_l = res.lower()
        meta_bn = mc.AUTOCARD_SPINE_CHAR_META_FMT % res_l
        share_bn = mc.AUTOCARD_SPINE_CHAR_SHARE_FMT % res_l
        b_share = dm.bundle_by_name.get(share_bn)
        spine_cached = bool(b_share and os.path.isfile(ym.bundle_cache_paths(def_cdir, b_share.fhash)[1]))

        # List animations from cached Spine bundle (fast, read-only)
        anims: List[str] = []
        native_anims: List[str] = []
        if spine_cached and b_share:
            _, dp_sh, _ = ym.bundle_cache_paths(def_cdir, b_share.fhash)
            try:
                with open(dp_sh, "rb") as f:
                    env_s = UnityPy.load(f.read())
                for o in env_s.objects:
                    if o.type.name == "TextAsset":
                        nm, raw = ss.extract_textasset_raw_bytes(o)
                        if nm.lower().endswith(".skel"):
                            anims = list_spine4_animations(raw)
                            break
            except Exception:
                pass
        # If share bundle has an official unmodified backup, read pure native_animations from it
        orig_sh_bak = orig_bundle_baks.get(share_bn)
        if orig_sh_bak:
            try:
                with open(orig_sh_bak, "rb") as f:
                    env_ob = UnityPy.load(f.read())
                for o in env_ob.objects:
                    if o.type.name == "TextAsset":
                        nm, raw = ss.extract_textasset_raw_bytes(o)
                        if nm.lower().endswith(".skel"):
                            native_anims = list_spine4_animations(raw)
                            break
            except Exception:
                native_anims = []
        if not native_anims:
            native_anims = list(anims)

        cv_bn = mc.AUTOCARD_CV_BUNDLE_FMT % pid
        b_cv = dm.bundle_by_name.get(cv_bn)
        cv_cached = bool(b_cv and os.path.isfile(ym.bundle_cache_paths(def_cdir, b_cv.fhash)[1]))
        cv_clips = sorted(cv_assets_by_pid.get(pid, []))
        clips_low = {c.lower(): c for c in cv_clips}
        matched_clips_low: set[str] = set()
        cv_rows: List[Dict[str, Any]] = []
        for raw_row in cv_by_pid.get(pid, []):
            row = dict(raw_row)
            resolved_clip = _resolve_cv_audio_clip(row.get("voice_key", ""), row.get("trigger_desc", ""), clips_low)
            row["audio_clip"] = resolved_clip
            if resolved_clip.lower() in clips_low:
                matched_clips_low.add(resolved_clip.lower())
            cv_rows.append(row)
        cv_extra_clips = [
            {
                "audio_clip": c,
                "trigger_desc": _CV_EXTRA_LABELS.get(c.lower(), "隐藏语音 / 未入表音频"),
            }
            for c in cv_clips
            if c.lower() not in matched_clips_low
        ]
        vid_name = LH_VIDEO_BY_PLAYER_ID.get(pid, "")
        effs = sorted(effects_by_res.get(res_l, []))
        has_cel = bool(
            res == "lingshenSP"
            and dm.bundle_by_name.get(mc.AUTOCARD_SPINE_CHAR_SHARE_FMT % "lingshenspcelebrate")
        )

        # Build UI 4-slot descriptor
        ui_tex = [
            {
                "slot": slot,
                "label": lbl,
                "tex_name": f"{slot}_{pid}",
                "width": sz[0],
                "height": sz[1],
                "fit_mode": fm,
                "cached": mp_cached,
            }
            for slot, lbl, sz, fm in LH_UI_SLOTS
        ]

        p_obj = {
            "id": pid,
            "name": pl["name"],
            "title": pl["title"],
            "rarity": pl["rarity"],
            "rarity_raw": pl["rarity_raw"],
            "res": res,
            "offset": pl["offset"],
            "acts": pl["acts"],
            "sp1": pl["sp1"],
            "sp2": pl["sp2"],
            "sp3": pl["sp3"],
            "atk": pl["atk"],
            "atk_sp": pl["atk_sp"],
            "u0": pl["u0"],
            "u3": pl["u3"],
            "ui_textures": ui_tex,
            "spine_bundle_meta": meta_bn,
            "spine_bundle_share": share_bn,
            "spine_cached": spine_cached,
            "animations": anims,
            "native_animations": native_anims,
            "has_celebrate_spine": has_cel,
            "effect_bundle": f"art_autocard_effect_{res_l}",
            "effect_prefabs": effs,
            "cv_bundle": cv_bn if b_cv else "",
            "cv_cached": cv_cached,
            "cv_clips": cv_clips,
            "cv_count": len(cv_clips),
            "cv_rows": cv_rows,
            "cv_extra_clips": cv_extra_clips,
            "sfx_bundle": mc.AUTOCARD_SFX_DIDUO_BUNDLE if pid == "4" else "",
            "sfx_count": len(sfx_diduo) if pid == "4" else 0,
            "video_clip_name": vid_name,
        }
        players.append(p_obj)
        if b_cv and cv_cached and cv_clips and cv_bn not in virtual_cv_bns:
            cv_sources.append({"id": pid, "name": pl["name"], "rarity": pl["rarity"], "count": len(cv_clips)})
        if pl["rarity"] == "传说" or pl["atk_sp"]:
            shell_presets.append(
                {
                    "id": pid,
                    "name": pl["name"],
                    "res": res,
                    "rarity": pl["rarity"],
                    "acts": pl["acts"],
                    "has_video": bool(vid_name),
                    "video_clip_name": vid_name,
                    "has_cv": bool(b_cv and cv_clips),
                    "effect_count": len(effs),
                    "required_anims": [
                        a
                        for a in (
                            ["stay", "walk", "attack", "injured", "defeated"]
                            + [x.strip() for x in (pl["acts"] or "").split(",") if x.strip()]
                            + ([pl["atk_sp"]] if pl["atk_sp"] else [])
                        )
                    ],
                }
            )

    # Sort shell presets: Legendary first
    shell_presets.sort(key=lambda x: (0 if x["rarity"] == "传说" else 1, int(x["id"])))

    # 52 AutoCard Hero Roles
    ac_cat = mc.get_autocard_catalog(norm)
    roles_out = [
        {
            "id": str(r["id"]),
            "name": r["name"],
            "skill_name": r.get("skill_name", ""),
            "has_spine": bool(r.get("has_spine")),
            "spine_cached": bool(r.get("spine_cached")),
        }
        for r in ac_cat.get("roles", [])
        if r.get("has_spine")
    ]

    return {
        "players": players,
        "videos": list_autocard_videos(norm),
        "roles": roles_out,
        "cv_sources": cv_sources,
        "shell_presets": shell_presets,
        "sfx_diduo": sorted(sfx_diduo),
    }


# ------------------------------------------------------------------
# LittleHero DIY Preset Vault (userdata/diy_littlehero_presets.json)
# ------------------------------------------------------------------
def _lh_presets_path(data_root: str) -> str:
    return os.path.join(os.path.abspath(data_root), "diy_littlehero_presets.json")


def list_lh_presets(data_root: str) -> List[Dict[str, Any]]:
    with _PRESETS_LOCK:
        items = ge.read_json(_lh_presets_path(data_root), [])
        return items if isinstance(items, list) else []


def save_lh_preset(
    data_root: str,
    *,
    name: str,
    recipe: Dict[str, Any],
    preset_id: str = "",
    note: str = "",
    thumb_b64: str = "",
) -> Dict[str, Any]:
    clean_name = str(name or "").strip() or "未命名顶配小小精灵"
    if not isinstance(recipe, dict) or not recipe.get("model_id"):
        raise LittleHeroStudioError("预设配方缺少外观模型 model_id")
    pid = str(preset_id or "").strip() or f"lh_{uuid.uuid4().hex[:10]}"
    obj = {
        "id": pid,
        "name": clean_name,
        "recipe": recipe,
        "note": str(note or "").strip(),
        "thumb": str(thumb_b64 or "").strip(),
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    with _PRESETS_LOCK:
        items = list_lh_presets(data_root)
        replaced = False
        for i, it in enumerate(items):
            if it.get("id") == pid:
                items[i] = obj
                replaced = True
                break
        if not replaced:
            items.insert(0, obj)
        ge.atomic_write_json(_lh_presets_path(data_root), items)
    return {"preset": obj, "presets": items}


def delete_lh_preset(data_root: str, preset_id: str) -> Dict[str, Any]:
    with _PRESETS_LOCK:
        items = [it for it in list_lh_presets(data_root) if it.get("id") != preset_id]
        ge.atomic_write_json(_lh_presets_path(data_root), items)
    return {"presets": items}


def import_lh_presets_json(data_root: str, raw_json: str) -> Dict[str, Any]:
    try:
        parsed = json.loads(raw_json)
    except Exception as e:
        raise LittleHeroStudioError(f"分享码 JSON 解析失败: {e}")
    entries = parsed if isinstance(parsed, list) else [parsed]
    imported = 0
    for ent in entries:
        if not isinstance(ent, dict):
            continue
        recipe = ent.get("recipe")
        if not isinstance(recipe, dict) or not recipe.get("model_id"):
            continue
        save_lh_preset(
            data_root,
            name=str(ent.get("name") or "导入的小小精灵方案"),
            recipe=recipe,
            note=str(ent.get("note") or ""),
            thumb_b64=str(ent.get("thumb") or ""),
        )
        imported += 1
    if imported == 0:
        raise LittleHeroStudioError("未在分享码中找到有效的小小精灵 DIY 方案")
    return {"imported": imported, "presets": list_lh_presets(data_root)}
