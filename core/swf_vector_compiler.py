"""SWF vector-parts & affine-matrix timeline compiler for FTRuntime SwfClipAsset.

Instead of rasterizing hundreds of full frames at degraded resolution, this engine:
1. Parses SWF DisplayList tags (DefineShape/DefineMorphShape/DefineSprite/PlaceObject2/3/RemoveObject2);
2. Expands nested timelines into exact world-space affine quads, CXForm Mul/Add colors,
   BlendModes (Normal/Add/Multiply/Screen/Lighten/Darken/Overlay/Hardlight) and ClipDepth masks;
3. Exports each referenced static Shape once via FFDec (and samples any MorphShape in ~1s),
   applies pure-Pillow Flash filters (DropShadow/Blur/Glow/ColorMatrix) once per unique subtree,
   packs crisp tiles into 4K/8K atlases (FLIP_TOP_BOTTOM), and writes multi-quad SubMeshes.
"""

from __future__ import annotations

from datetime import datetime
import glob
import hashlib
import math
import os
import re
import struct
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
import zlib

from PIL import Image, ImageChops, ImageFilter
import UnityPy
from UnityPy.enums import TextureFormat

from . import anim_preview as ap
from . import game_env as ge
from . import skill_fx_studio as sfx
from . import swf_compiler as swfc
from . import yoo_manifest as ym


_WIN_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# SWF PlaceObject3 BlendMode IDs -> normalized FlashTools blend names
SWF_BLEND_MAP: Dict[int, str] = {
    0: "normal",
    1: "normal",
    2: "normal",       # layer (falls back to normal when flat)
    3: "multiply",
    4: "screen",
    5: "lighten",
    6: "darken",
    7: "normal",       # difference fallback
    8: "add",
    9: "subtract",
    10: "normal",      # invert fallback
    11: "normal",      # alpha
    12: "normal",      # erase
    13: "overlay",
    14: "hard-light",
}


class SwfBitReader:
    """Bit-accurate SWF stream reader."""

    def __init__(self, data: bytes, pos: int = 0):
        self.data = data
        self.pos = pos
        self.bit_buf = 0
        self.bit_cnt = 0

    def align(self) -> None:
        self.bit_buf = 0
        self.bit_cnt = 0

    def read_ub(self, n: int) -> int:
        while self.bit_cnt < n:
            if self.pos >= len(self.data):
                return 0
            self.bit_buf = (self.bit_buf << 8) | self.data[self.pos]
            self.pos += 1
            self.bit_cnt += 8
        self.bit_cnt -= n
        return (self.bit_buf >> self.bit_cnt) & ((1 << n) - 1)

    def read_sb(self, n: int) -> int:
        v = self.read_ub(n)
        if n > 0 and (v & (1 << (n - 1))):
            v -= 1 << n
        return v

    def read_rect_twips(self) -> Tuple[int, int, int, int]:
        self.align()
        nb = self.read_ub(5)
        xmin = self.read_sb(nb)
        xmax = self.read_sb(nb)
        ymin = self.read_sb(nb)
        ymax = self.read_sb(nb)
        self.align()
        return xmin, xmax, ymin, ymax

    def read_matrix(self) -> Tuple[float, float, float, float, float, float]:
        """Parse SWF MATRIX into (a, b, c, d, tx_px, ty_px): x'=a*x+c*y+tx, y'=b*x+d*y+ty."""
        self.align()
        a = 1.0
        d = 1.0
        b = 0.0
        c = 0.0
        if self.read_ub(1):
            nb = self.read_ub(5)
            a = self.read_sb(nb) / 65536.0
            d = self.read_sb(nb) / 65536.0
        if self.read_ub(1):
            nb = self.read_ub(5)
            b = self.read_sb(nb) / 65536.0
            c = self.read_sb(nb) / 65536.0
        nb = self.read_ub(5)
        tx = self.read_sb(nb) / 20.0
        ty = self.read_sb(nb) / 20.0
        self.align()
        return (a, b, c, d, tx, ty)

    def read_cxform_alpha(self) -> Tuple[float, float, float, float, int, int, int, int]:
        """Parse CXFORMWITHALPHA: IMPORTANT - SWF writes MultTerms BEFORE AddTerms!"""
        self.align()
        has_add = self.read_ub(1)
        has_mul = self.read_ub(1)
        nb = self.read_ub(4)
        mr = mg = mb = ma = 1.0
        ar = ag = ab = aa = 0
        if has_mul:
            mr = self.read_sb(nb) / 256.0
            mg = self.read_sb(nb) / 256.0
            mb = self.read_sb(nb) / 256.0
            ma = self.read_sb(nb) / 256.0
        if has_add:
            ar = self.read_sb(nb)
            ag = self.read_sb(nb)
            ab = self.read_sb(nb)
            aa = self.read_sb(nb)
        self.align()
        return (mr, mg, mb, ma, ar, ag, ab, aa)


def _mat_mul(
    p: Tuple[float, float, float, float, float, float],
    c: Tuple[float, float, float, float, float, float],
) -> Tuple[float, float, float, float, float, float]:
    """Compose 2D affine transforms P * C where (x, y) -> (a*x + c*y + tx, b*x + d*y + ty)."""
    pa, pb, pc, pd, ptx, pty = p
    ca, cb, cc, cd, ctx, cty = c
    return (
        pa * ca + pc * cb,
        pb * ca + pd * cb,
        pa * cc + pc * cd,
        pb * cc + pd * cd,
        pa * ctx + pc * cty + ptx,
        pb * ctx + pd * cty + pty,
    )


def _mat_apply(m: Tuple[float, float, float, float, float, float], x: float, y: float) -> Tuple[float, float]:
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def _cx_mul(
    p: Tuple[float, float, float, float, int, int, int, int],
    c: Tuple[float, float, float, float, int, int, int, int],
) -> Tuple[float, float, float, float, int, int, int, int]:
    return (
        p[0] * c[0],
        p[1] * c[1],
        p[2] * c[2],
        p[3] * c[3],
        int(round(p[4] + p[0] * c[4])),
        int(round(p[5] + p[1] * c[5])),
        int(round(p[6] + p[2] * c[6])),
        int(round(p[7] + p[3] * c[7])),
    )


def _parse_filters(td: bytes, p: int) -> Tuple[List[Dict[str, Any]], int]:
    if p >= len(td):
        return [], p
    nf = td[p]
    p += 1
    out: List[Dict[str, Any]] = []
    for _ in range(nf):
        if p >= len(td):
            break
        fid = td[p]
        p += 1
        if fid == 0 and p + 23 <= len(td):  # DropShadow
            r, g, b, a = td[p], td[p + 1], td[p + 2], td[p + 3]
            bx, by, angle, dist = struct.unpack_from("<IIII", td, p + 4)
            strength = struct.unpack_from("<H", td, p + 20)[0] / 256.0
            flags = td[p + 22]
            p += 23
            out.append(
                {
                    "type": "dropshadow",
                    "color": (r, g, b, a),
                    "blur_x": bx / 65536.0,
                    "blur_y": by / 65536.0,
                    "angle": angle / 65536.0,
                    "distance": dist / 65536.0,
                    "strength": strength,
                    "inner": bool(flags & 0x80),
                    "knockout": bool(flags & 0x40),
                    "quality": flags & 0x1F,
                }
            )
        elif fid == 1 and p + 9 <= len(td):  # Blur
            bx, by = struct.unpack_from("<II", td, p)
            flags = td[p + 8]
            p += 9
            out.append(
                {
                    "type": "blur",
                    "blur_x": bx / 65536.0,
                    "blur_y": by / 65536.0,
                    "quality": (flags >> 3) & 0x1F,
                }
            )
        elif fid == 2 and p + 15 <= len(td):  # Glow
            r, g, b, a = td[p], td[p + 1], td[p + 2], td[p + 3]
            bx, by = struct.unpack_from("<II", td, p + 4)
            strength = struct.unpack_from("<H", td, p + 12)[0] / 256.0
            flags = td[p + 14]
            p += 15
            out.append(
                {
                    "type": "glow",
                    "color": (r, g, b, a),
                    "blur_x": bx / 65536.0,
                    "blur_y": by / 65536.0,
                    "strength": strength,
                    "inner": bool(flags & 0x80),
                    "knockout": bool(flags & 0x40),
                    "quality": flags & 0x1F,
                }
            )
        elif fid == 3 and p + 27 <= len(td):  # Bevel
            p += 27
        elif fid in (4, 7) and p < len(td):  # GradientGlow / GradientBevel
            nc = td[p]
            p += 1 + nc * 5 + 19
        elif fid == 5 and p + 2 <= len(td):  # Convolution
            mx, my = td[p], td[p + 1]
            p += 2 + 8 + mx * my * 4 + 4 + 1
        elif fid == 6 and p + 80 <= len(td):  # ColorMatrix (20 floats, little endian)
            mat = struct.unpack_from("<20f", td, p)
            p += 80
            out.append({"type": "colormatrix", "matrix": mat})
        else:
            break
    return out, p


def _parse_place_object(tid: int, td: bytes) -> Dict[str, Any]:
    if not td:
        return {}
    if tid == 26:  # PlaceObject2
        f1 = td[0]
        f2 = 0
        p = 1
    else:  # PlaceObject3 (70)
        f1 = td[0]
        f2 = td[1] if len(td) > 1 else 0
        p = 2
    depth = struct.unpack_from("<H", td, p)[0]
    p += 2

    class_name = ""
    if tid == 70 and ((f2 & 0x08) or ((f2 & 0x10) and (f1 & 0x02))):
        nul = td.find(b"\x00", p)
        if nul >= 0:
            class_name = td[p:nul].decode("utf-8", errors="replace")
            p = nul + 1
        else:
            p = len(td)

    has_move = bool(f1 & 0x01)
    has_char = bool(f1 & 0x02)
    char_id = None
    if has_char and p + 2 <= len(td):
        char_id = int(struct.unpack_from("<H", td, p)[0])
        p += 2

    br = SwfBitReader(td, p)
    matrix = br.read_matrix() if (f1 & 0x04) else None
    cxform = br.read_cxform_alpha() if (f1 & 0x08) else None
    p = br.pos

    ratio = None
    if (f1 & 0x10) and p + 2 <= len(td):
        ratio = int(struct.unpack_from("<H", td, p)[0])
        p += 2

    name = ""
    if f1 & 0x20:
        nul = td.find(b"\x00", p)
        if nul >= 0:
            name = td[p:nul].decode("utf-8", errors="replace")
            p = nul + 1
        else:
            p = len(td)

    clip_depth = None
    if (f1 & 0x40) and p + 2 <= len(td):
        clip_depth = int(struct.unpack_from("<H", td, p)[0])
        p += 2

    filters = None
    blend_mode = None
    if tid == 70:
        if f2 & 0x01:
            filters, p = _parse_filters(td, p)
        if (f2 & 0x02) and p < len(td):
            blend_mode = SWF_BLEND_MAP.get(int(td[p]), "normal")
            p += 1
        if (f2 & 0x04) and p < len(td):
            p += 1  # cacheAsBitmap

    return {
        "op": "place",
        "depth": int(depth),
        "has_move": has_move,
        "has_char": has_char,
        "char_id": char_id,
        "class_name": class_name,
        "name": name,
        "matrix": matrix,
        "cxform": cxform,
        "ratio": ratio,
        "clip_depth": clip_depth,
        "filters": filters,
        "blend_mode": blend_mode,
    }


def _parse_sprite_actions(sdata: bytes) -> List[List[Dict[str, Any]]]:
    """Parse DefineSprite inner tags into per-frame DisplayList command lists."""
    frames: List[List[Dict[str, Any]]] = []
    cur_cmds: List[Dict[str, Any]] = []
    pos = 0
    slen = len(sdata)
    while pos + 2 <= slen:
        t = struct.unpack_from("<H", sdata, pos)[0]
        pos += 2
        tid = t >> 6
        tlen = t & 0x3F
        if tlen == 0x3F:
            if pos + 4 > slen:
                break
            tlen = struct.unpack_from("<I", sdata, pos)[0]
            pos += 4
        td = sdata[pos : pos + tlen]
        pos += tlen
        if tid == 0:
            break
        elif tid in (26, 70):
            cmd = _parse_place_object(tid, td)
            if cmd:
                cur_cmds.append(cmd)
        elif tid == 28 and len(td) >= 2:  # RemoveObject2
            cur_cmds.append({"op": "remove", "depth": int(struct.unpack_from("<H", td, 0)[0])})
        elif tid == 5 and len(td) >= 4:  # RemoveObject
            cur_cmds.append({"op": "remove", "depth": int(struct.unpack_from("<H", td, 2)[0])})
        elif tid == 1:  # ShowFrame
            frames.append(cur_cmds)
            cur_cmds = []
    return frames


def _parse_morph_bounds(td: bytes) -> Tuple[int, Tuple[int, int, int, int], Tuple[int, int, int, int]]:
    cid = int(struct.unpack_from("<H", td, 0)[0])
    br = SwfBitReader(td, 2)
    sb = br.read_rect_twips()
    eb = br.read_rect_twips()
    return cid, sb, eb


def _parse_swf_full(swf_path: str) -> Dict[str, Any]:
    sig, ver, fps, main_fc, tags = swfc._read_swf_raw(swf_path)
    shapes: Dict[int, Tuple[float, float, float, float]] = {}
    morphs: Dict[int, Dict[str, Any]] = {}
    sprites: Dict[int, Dict[str, Any]] = {}
    symbols: Dict[int, str] = {}

    for tid, td in tags:
        if tid in (2, 22, 32, 83) and len(td) >= 4:
            cid = int(struct.unpack_from("<H", td, 0)[0])
            x0, x1, y0, y1 = SwfBitReader(td, 2).read_rect_twips()
            shapes[cid] = (x0 / 20.0, x1 / 20.0, y0 / 20.0, y1 / 20.0)
        elif tid in (46, 84) and len(td) >= 6:
            cid, sb, eb = _parse_morph_bounds(td)
            morphs[cid] = {
                "tid": tid,
                "start_bounds": (sb[0] / 20.0, sb[1] / 20.0, sb[2] / 20.0, sb[3] / 20.0),
                "end_bounds": (eb[0] / 20.0, eb[1] / 20.0, eb[2] / 20.0, eb[3] / 20.0),
            }
        elif tid == 39 and len(td) >= 4:
            cid, fc = struct.unpack_from("<HH", td, 0)
            frames = _parse_sprite_actions(td[4:])
            sprites[int(cid)] = {"frame_count": int(fc), "frames": frames}
        elif tid == 76 and len(td) >= 2:
            cnt = struct.unpack_from("<H", td, 0)[0]
            pos = 2
            for _ in range(cnt):
                if pos + 2 > len(td):
                    break
                cid = int(struct.unpack_from("<H", td, pos)[0])
                pos += 2
                nul = td.find(b"\x00", pos)
                if nul < 0:
                    break
                symbols[cid] = td[pos:nul].decode("utf-8", errors="replace").strip()
                pos = nul + 1

    return {
        "sig": sig,
        "ver": ver,
        "fps": fps,
        "main_fc": main_fc,
        "tags": tags,
        "shapes": shapes,
        "morphs": morphs,
        "sprites": sprites,
        "symbols": symbols,
    }


def _extract_as3_meta(
    swf_path: str,
    sequences: List[Dict[str, Any]],
    sprites: Dict[int, Dict[str, Any]],
    symbols: Dict[int, str],
    ffdec_cli: str,
    log: Optional[Callable[[str], None]] = None,
) -> Tuple[Dict[str, List[int]], set[int]]:
    """Extract AS3 `action_hit` frames and set of `DefineSprite` cids that invoke `stop()`."""
    if not ffdec_cli or not os.path.isfile(ffdec_cli):
        return {}, set()

    with tempfile.TemporaryDirectory(prefix="swf_as_") as td:
        proc = subprocess.run(
            [ffdec_cli, "-export", "script", td, swf_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=_WIN_NO_WINDOW,
            timeout=45,
        )
        if proc.returncode != 0 and log:
            err_txt = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
            if err_txt:
                log(f"[SWF脚本提示] FFDec 返回 {proc.returncode}：{err_txt[:140]}")

        return swfc.parse_as_scripts_dir(td, sequences, symbols=symbols)


# ---------------------------------------------------------------------------
# DisplayList Timeline Expansion & Subtree Signatures
# ---------------------------------------------------------------------------
class _DisplayInst:
    __slots__ = ("cid", "matrix", "cxform", "ratio", "clip_depth", "filters", "blend_mode", "age")

    def __init__(self, cid: int):
        self.cid = cid
        self.matrix: Tuple[float, float, float, float, float, float] = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        self.cxform: Tuple[float, float, float, float, int, int, int, int] = (1.0, 1.0, 1.0, 1.0, 0, 0, 0, 0)
        self.ratio: int = 0
        self.clip_depth: int = 0
        self.filters: List[Dict[str, Any]] = []
        self.blend_mode: Optional[str] = None
        self.age: int = 0


def _step_sprite_display_list(
    sprite_cid: int,
    sprites: Dict[int, Dict[str, Any]],
) -> List[List[_DisplayInst]]:
    """Simulate DisplayList over all frames of a sprite and return sorted snapshot per frame."""
    sp = sprites.get(sprite_cid)
    if not sp:
        return []
    frames_cmds = sp["frames"]
    dl: Dict[int, _DisplayInst] = {}
    snapshots: List[List[_DisplayInst]] = []

    for fi, cmds in enumerate(frames_cmds):
        if fi > 0:
            for inst in dl.values():
                inst.age += 1
        for cmd in cmds:
            op = cmd["op"]
            depth = cmd["depth"]
            if op == "remove":
                dl.pop(depth, None)
                continue
            has_move = cmd["has_move"]
            has_char = cmd["has_char"]
            cid = cmd["char_id"]
            existing = dl.get(depth)

            if not has_move and has_char and cid is not None:
                inst = _DisplayInst(cid)
                dl[depth] = inst
            elif has_move and existing is not None:
                inst = existing
                if has_char and cid is not None:
                    if cid != inst.cid:
                        inst.cid = cid
                        inst.age = 0
                        inst.ratio = 0
            elif has_char and cid is not None:
                inst = _DisplayInst(cid)
                dl[depth] = inst
            else:
                continue

            if cmd["matrix"] is not None:
                inst.matrix = cmd["matrix"]
            if cmd["cxform"] is not None:
                inst.cxform = cmd["cxform"]
            if cmd["ratio"] is not None:
                inst.ratio = cmd["ratio"]
            if cmd["clip_depth"] is not None:
                inst.clip_depth = cmd["clip_depth"]
            if cmd["filters"] is not None:
                inst.filters = cmd["filters"]
            if cmd["blend_mode"] is not None:
                inst.blend_mode = cmd["blend_mode"]

        snap = []
        for d in sorted(dl.keys()):
            src = dl[d]
            cp = _DisplayInst(src.cid)
            cp.matrix = src.matrix
            cp.cxform = src.cxform
            cp.ratio = src.ratio
            cp.clip_depth = src.clip_depth
            cp.filters = src.filters
            cp.blend_mode = src.blend_mode
            cp.age = src.age
            snap.append((d, cp))
        snapshots.append(snap)  # type: ignore[arg-type]
    return snapshots


def _filter_sig(filters: List[Dict[str, Any]]) -> Tuple[Any, ...]:
    items = []
    for f in filters:
        t = f["type"]
        if t == "colormatrix":
            items.append(("cm", tuple(round(float(x), 3) for x in f["matrix"])))
        elif t == "blur":
            items.append(("bl", round(f["blur_x"], 2), round(f["blur_y"], 2)))
        elif t == "glow":
            items.append(
                (
                    "gl",
                    f["color"],
                    round(f["blur_x"], 2),
                    round(f["blur_y"], 2),
                    round(f["strength"], 2),
                    f["inner"],
                    f["knockout"],
                )
            )
        elif t == "dropshadow":
            items.append(
                (
                    "ds",
                    f["color"],
                    round(f["blur_x"], 2),
                    round(f["blur_y"], 2),
                    round(f["angle"], 3),
                    round(f["distance"], 2),
                    round(f["strength"], 2),
                    f["inner"],
                    f["knockout"],
                )
            )
    return tuple(items)


def _quant_ratio(ratio: int) -> int:
    """Quantize morph ratio (0..65535) to 5 discrete levels (0, 16384, 32768, 49152, 65535)."""
    step = int(round(max(0, min(65535, ratio)) / 16384.0))
    return min(65535, step * 16384)


def _find_child_world_matrix(
    sprite_cid: int,
    frame_idx: int,
    target_cid: int,
    swf: Dict[str, Any],
    stop_cids: set[int],
    sprite_snaps_cache: Dict[int, List[Any]],
    parent_mat: Tuple[float, float, float, float, float, float] = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
) -> Optional[Tuple[float, float, float, float, float, float]]:
    if sprite_cid == target_cid:
        return parent_mat
    snaps = sprite_snaps_cache.get(sprite_cid)
    if snaps is None:
        snaps = _step_sprite_display_list(sprite_cid, swf["sprites"])
        sprite_snaps_cache[sprite_cid] = snaps
    if not snaps:
        return None
    idx = min(frame_idx, len(snaps) - 1) if (sprite_cid in stop_cids) else (frame_idx % len(snaps))
    for _depth, inst in snaps[idx]:
        m = _mat_mul(parent_mat, inst.matrix)
        if inst.cid == target_cid:
            return m
        if inst.cid in swf["sprites"]:
            sub = _find_child_world_matrix(inst.cid, inst.age, target_cid, swf, stop_cids, sprite_snaps_cache, m)
            if sub is not None:
                return sub
    return None


def _collect_frame_draws(
    sprite_cid: int,
    frame_idx: int,
    swf: Dict[str, Any],
    stop_cids: set[int],
    sprite_snaps_cache: Dict[int, List[Any]],
    parent_mat: Tuple[float, float, float, float, float, float] = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
    parent_cx: Tuple[float, float, float, float, int, int, int, int] = (1.0, 1.0, 1.0, 1.0, 0, 0, 0, 0),
    parent_blend: str = "normal",
    mask_depth: int = 0,
    out_cmds: Optional[List[Dict[str, Any]]] = None,
    used_shapes: Optional[set[int]] = None,
    used_morphs: Optional[set[Tuple[int, int]]] = None,
    inside_filter: bool = False,
) -> List[Dict[str, Any]]:
    """Flatten nested sprite hierarchy for one frame into ordered DrawCmd records."""
    if out_cmds is None:
        out_cmds = []
    snaps = sprite_snaps_cache.get(sprite_cid)
    if snaps is None:
        snaps = _step_sprite_display_list(sprite_cid, swf["sprites"])
        sprite_snaps_cache[sprite_cid] = snaps
    if not snaps:
        return out_cmds

    idx = min(frame_idx, len(snaps) - 1) if (sprite_cid in stop_cids) else (frame_idx % len(snaps))
    snap = snaps[idx]

    active_clips: List[Tuple[int, List[Dict[str, Any]]]] = []

    def _close_clips_up_to(next_depth: int) -> None:
        nonlocal active_clips
        while active_clips and next_depth > active_clips[-1][0]:
            _cd, decr_cmds = active_clips.pop()
            out_cmds.extend(decr_cmds)

    for depth, inst in snap:
        _close_clips_up_to(depth)

        eff_mat = _mat_mul(parent_mat, inst.matrix)
        eff_cx = _cx_mul(parent_cx, inst.cxform)
        eff_blend = inst.blend_mode if (inst.blend_mode and inst.blend_mode != "normal") else parent_blend
        cur_mask = mask_depth + len(active_clips)

        # Skip invisible nodes unless it is a mask setter
        is_clip_setter = inst.clip_depth > 0
        if not is_clip_setter:
            if eff_cx[3] <= 0.004 and eff_cx[7] <= 0:
                continue
            det = abs(eff_mat[0] * eff_mat[3] - eff_mat[1] * eff_mat[2])
            if det < 1e-8:
                continue

        # Handle clip mask layer:
        # - Outside filter: emit FlashTools stencil mask_incr / mask_decr commands
        # - Inside filter: emit mask_push / mask_pop for pure-Pillow alpha clipping during subtree bake
        if is_clip_setter and (inst.cid in swf["shapes"] or inst.cid in swf["sprites"] or inst.cid in swf["morphs"]):
            incr_cmds: List[Dict[str, Any]] = []
            _collect_node_leaves(
                inst,
                swf,
                stop_cids,
                sprite_snaps_cache,
                eff_mat,
                (1.0, 1.0, 1.0, 1.0, 0, 0, 0, 0),
                "mask_incr",
                cur_mask,
                incr_cmds,
                used_shapes,
                used_morphs,
                inside_filter=True,
            )
            if incr_cmds:
                if inside_filter:
                    mask_leaves = [c for c in incr_cmds if c["kind"] in ("shape", "morph")]
                    if mask_leaves:
                        out_cmds.append({"kind": "mask_push", "leaves": mask_leaves, "blend": "mask_push"})
                        active_clips.append((inst.clip_depth, [{"kind": "mask_pop", "blend": "mask_pop"}]))
                else:
                    out_cmds.extend(incr_cmds)
                    decr_cmds = [dict(c, blend="mask_decr") for c in reversed(incr_cmds)]
                    active_clips.append((inst.clip_depth, decr_cmds))
            continue

        # Filtered node (not inside another filter) -> collapse local subtree into a cached filtered tile
        if (not inside_filter) and inst.filters:
            # Resolve local children leaves (ignoring eff_mat so filtered bitmap is rendered in canonical local coords)
            id_mat = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
            id_cx = (1.0, 1.0, 1.0, 1.0, 0, 0, 0, 0)
            sub_leaves: List[Dict[str, Any]] = []
            _collect_node_leaves(
                inst,
                swf,
                stop_cids,
                sprite_snaps_cache,
                id_mat,
                id_cx,
                "normal",
                0,
                sub_leaves,
                used_shapes,
                used_morphs,
                inside_filter=True,
            )
            if not sub_leaves:
                continue

            def _leaf_sig(lf: Dict[str, Any]) -> Tuple[Any, ...]:
                k = lf["kind"]
                if k == "mask_pop":
                    return ("mask_pop",)
                if k == "mask_push":
                    return ("mask_push", tuple(_leaf_sig(ml) for ml in lf["leaves"]))
                return (
                    k,
                    lf["cid"],
                    lf.get("ratio", 0),
                    tuple(round(x, 3) for x in lf["matrix"]),
                    (
                        round(lf["cxform"][0], 3),
                        round(lf["cxform"][1], 3),
                        round(lf["cxform"][2], 3),
                        round(lf["cxform"][3], 3),
                        lf["cxform"][4],
                        lf["cxform"][5],
                        lf["cxform"][6],
                        lf["cxform"][7],
                    ),
                    lf["blend"],
                )

            sub_sig = tuple(_leaf_sig(lf) for lf in sub_leaves)
            f_sig = _filter_sig(inst.filters)
            out_cmds.append(
                {
                    "kind": "filtered",
                    "key": (sub_sig, f_sig),
                    "leaves": sub_leaves,
                    "filters": inst.filters,
                    "matrix": eff_mat,
                    "cxform": eff_cx,
                    "blend": eff_blend,
                    "mask_depth": min(2, cur_mask),
                }
            )
            continue

        _collect_node_leaves(
            inst,
            swf,
            stop_cids,
            sprite_snaps_cache,
            eff_mat,
            eff_cx,
            eff_blend,
            min(2, cur_mask),
            out_cmds,
            used_shapes,
            used_morphs,
            inside_filter=inside_filter,
        )

    _close_clips_up_to(1 << 30)
    return out_cmds


def _collect_node_leaves(
    inst: _DisplayInst,
    swf: Dict[str, Any],
    stop_cids: set[int],
    sprite_snaps_cache: Dict[int, List[Any]],
    eff_mat: Tuple[float, float, float, float, float, float],
    eff_cx: Tuple[float, float, float, float, int, int, int, int],
    eff_blend: str,
    mask_depth: int,
    out_cmds: List[Dict[str, Any]],
    used_shapes: Optional[set[int]],
    used_morphs: Optional[set[Tuple[int, int]]],
    inside_filter: bool,
) -> None:
    cid = inst.cid
    if cid in swf["shapes"]:
        if used_shapes is not None:
            used_shapes.add(cid)
        out_cmds.append(
            {
                "kind": "shape",
                "cid": cid,
                "ratio": 0,
                "matrix": eff_mat,
                "cxform": eff_cx,
                "blend": eff_blend,
                "mask_depth": mask_depth,
            }
        )
    elif cid in swf["morphs"]:
        qr = _quant_ratio(inst.ratio)
        if used_morphs is not None:
            used_morphs.add((cid, qr))
        out_cmds.append(
            {
                "kind": "morph",
                "cid": cid,
                "ratio": qr,
                "matrix": eff_mat,
                "cxform": eff_cx,
                "blend": eff_blend,
                "mask_depth": mask_depth,
            }
        )
    elif cid in swf["sprites"]:
        _collect_frame_draws(
            cid,
            inst.age,
            swf,
            stop_cids,
            sprite_snaps_cache,
            parent_mat=eff_mat,
            parent_cx=eff_cx,
            parent_blend=eff_blend,
            mask_depth=mask_depth,
            out_cmds=out_cmds,
            used_shapes=used_shapes,
            used_morphs=used_morphs,
            inside_filter=inside_filter,
        )


# ---------------------------------------------------------------------------
# Pure-Pillow Flash Filter Pipeline & Subtree Baking
# ---------------------------------------------------------------------------
def _invert_affine_2d(m: Tuple[float, float, float, float, float, float]) -> Optional[Tuple[float, float, float, float, float, float]]:
    a, b, c, d, tx, ty = m
    det = a * d - b * c
    if abs(det) < 1e-8:
        return None
    inv_a = d / det
    inv_c = -c / det
    inv_b = -b / det
    inv_d = a / det
    inv_tx = -(inv_a * tx + inv_c * ty)
    inv_ty = -(inv_b * tx + inv_d * ty)
    return (inv_a, inv_c, inv_tx, inv_b, inv_d, inv_ty)


def _apply_cxform_to_pil(im: Image.Image, cx: Tuple[float, float, float, float, int, int, int, int]) -> Image.Image:
    mr, mg, mb, ma, ar, ag, ab, aa = cx
    if (
        abs(mr - 1.0) < 1e-3
        and abs(mg - 1.0) < 1e-3
        and abs(mb - 1.0) < 1e-3
        and abs(ma - 1.0) < 1e-3
        and ar == 0
        and ag == 0
        and ab == 0
        and aa == 0
    ):
        return im
    r, g, b, a = im.split()
    if abs(mr - 1.0) >= 1e-3 or ar != 0:
        r = r.point(lambda v: max(0, min(255, int(round(v * mr + ar)))))
    if abs(mg - 1.0) >= 1e-3 or ag != 0:
        g = g.point(lambda v: max(0, min(255, int(round(v * mg + ag)))))
    if abs(mb - 1.0) >= 1e-3 or ab != 0:
        b = b.point(lambda v: max(0, min(255, int(round(v * mb + ab)))))
    if abs(ma - 1.0) >= 1e-3 or aa != 0:
        a = a.point(lambda v: max(0, min(255, int(round(v * ma + aa)))))
    return Image.merge("RGBA", (r, g, b, a))


def _apply_colormatrix_to_pil(im: Image.Image, mat: Tuple[float, ...]) -> Image.Image:
    """Apply Flash 4x5 ColorMatrixFilter where offsets mat[4],9,14,19 are in -255..+255 range."""
    if len(mat) != 20:
        return im
    raw = bytearray(im.tobytes("raw", "RGBA"))
    m0, m1, m2, m3, m4 = mat[0], mat[1], mat[2], mat[3], mat[4]
    m5, m6, m7, m8, m9 = mat[5], mat[6], mat[7], mat[8], mat[9]
    m10, m11, m12, m13, m14 = mat[10], mat[11], mat[12], mat[13], mat[14]
    m15, m16, m17, m18, m19 = mat[15], mat[16], mat[17], mat[18], mat[19]
    for i in range(0, len(raw), 4):
        a = raw[i + 3]
        if a == 0:
            continue
        r = raw[i]
        g = raw[i + 1]
        b = raw[i + 2]
        nr = int(round(m0 * r + m1 * g + m2 * b + m3 * a + m4))
        ng = int(round(m5 * r + m6 * g + m7 * b + m8 * a + m9))
        nb = int(round(m10 * r + m11 * g + m12 * b + m13 * a + m14))
        na = int(round(m15 * r + m16 * g + m17 * b + m18 * a + m19))
        raw[i] = 0 if nr < 0 else (255 if nr > 255 else nr)
        raw[i + 1] = 0 if ng < 0 else (255 if ng > 255 else ng)
        raw[i + 2] = 0 if nb < 0 else (255 if nb > 255 else nb)
        raw[i + 3] = 0 if na < 0 else (255 if na > 255 else na)
    return Image.frombytes("RGBA", im.size, bytes(raw))


def _apply_flash_filters(
    im: Image.Image,
    filters: List[Dict[str, Any]],
    zoom: float,
) -> Tuple[Image.Image, int, int]:
    """Apply Flash filters onto im; returns (filtered_im, pad_left_px, pad_top_px) at current zoom."""
    cur = im
    total_pad_x = 0
    total_pad_y = 0

    for f in filters:
        ft = f["type"]
        if ft == "colormatrix":
            cur = _apply_colormatrix_to_pil(cur, f["matrix"])
        elif ft == "blur":
            bx = max(0.0, float(f["blur_x"]) * zoom)
            by = max(0.0, float(f["blur_y"]) * zoom)
            rad = max(bx, by) * 0.38
            if rad < 0.2:
                continue
            pad = int(math.ceil(rad * 2.2)) + 2
            canvas = Image.new("RGBA", (cur.width + pad * 2, cur.height + pad * 2), (0, 0, 0, 0))
            canvas.paste(cur, (pad, pad))
            cur = canvas.filter(ImageFilter.GaussianBlur(radius=rad))
            total_pad_x += pad
            total_pad_y += pad
        elif ft in ("glow", "dropshadow"):
            r_c, g_c, b_c, a_c = f["color"]
            bx = max(0.0, float(f["blur_x"]) * zoom)
            by = max(0.0, float(f["blur_y"]) * zoom)
            strength = max(0.0, float(f.get("strength", 1.0)))
            inner = bool(f.get("inner", False))
            knockout = bool(f.get("knockout", False))
            rad = max(bx, by) * 0.38
            dx_off = 0
            dy_off = 0
            if ft == "dropshadow":
                dist = float(f.get("distance", 0.0)) * zoom
                ang = float(f.get("angle", 0.0))
                dx_off = int(round(dist * math.cos(ang)))
                dy_off = int(round(dist * math.sin(ang)))

            if inner:
                # Inner glow/shadow
                alpha = cur.split()[3]
                inv_a = Image.eval(alpha, lambda v: 255 - v)
                if rad >= 0.2:
                    inv_a = inv_a.filter(ImageFilter.GaussianBlur(radius=rad))
                if dx_off or dy_off:
                    shifted = Image.new("L", cur.size, 0)
                    shifted.paste(inv_a, (dx_off, dy_off))
                    inv_a = shifted
                a_scale = strength * (a_c / 255.0)
                glow_a = ImageChops.multiply(
                    alpha,
                    inv_a.point(lambda v: max(0, min(255, int(round(v * a_scale))))),
                )
                glow_layer = Image.merge(
                    "RGBA",
                    (
                        Image.new("L", cur.size, r_c),
                        Image.new("L", cur.size, g_c),
                        Image.new("L", cur.size, b_c),
                        glow_a,
                    ),
                )
                cur = glow_layer if knockout else Image.alpha_composite(cur, glow_layer)
                continue

            pad = int(math.ceil(rad * 2.4 + max(abs(dx_off), abs(dy_off)))) + 2
            nw, nh = cur.width + pad * 2, cur.height + pad * 2
            alpha_pad = Image.new("L", (nw, nh), 0)
            alpha_pad.paste(cur.split()[3], (pad + dx_off, pad + dy_off))
            if rad >= 0.2:
                alpha_pad = alpha_pad.filter(ImageFilter.GaussianBlur(radius=rad))
            a_scale = strength * (a_c / 255.0)
            alpha_scaled = alpha_pad.point(lambda v: max(0, min(255, int(round(v * a_scale)))))
            glow_layer = Image.merge(
                "RGBA",
                (
                    Image.new("L", (nw, nh), r_c),
                    Image.new("L", (nw, nh), g_c),
                    Image.new("L", (nw, nh), b_c),
                    alpha_scaled,
                ),
            )
            if not knockout:
                fg = Image.new("RGBA", (nw, nh), (0, 0, 0, 0))
                fg.paste(cur, (pad, pad))
                glow_layer = Image.alpha_composite(glow_layer, fg)
            cur = glow_layer
            total_pad_x += pad
            total_pad_y += pad
    return cur, total_pad_x, total_pad_y


# ---------------------------------------------------------------------------
# Material Table & UnityFS Encoding Helpers
# ---------------------------------------------------------------------------
def _load_full_material_refs(
    game_root: str, default_file_id: int, default_normal_pid: int
) -> Dict[str, Dict[str, int]]:
    """Build blend_key -> {'m_FileID': ..., 'm_PathID': ...} from official PetAnimPackage materials."""
    by_name: Dict[str, int] = {}
    for pid, bname in ap.DEFAULT_MAT_BLEND.items():
        # Prefer SwfSimpleShader_* for unmasked, SwfMaskedShader_* for masked
        pass
    # Seed explicit defaults verified from official petanimpackage_share_assets_flashtools_resources_materials_generated.bundle
    out: Dict[str, Dict[str, int]] = {
        "normal:0": {"m_FileID": default_file_id, "m_PathID": -8829651964785685189},
        "normal:1": {"m_FileID": default_file_id, "m_PathID": 5153968912407617786},
        "normal:2": {"m_FileID": default_file_id, "m_PathID": 5600891845394965287},
        "add:0": {"m_FileID": default_file_id, "m_PathID": -8568644747829339649},
        "add:1": {"m_FileID": default_file_id, "m_PathID": 3268775101824798928},
        "add:2": {"m_FileID": default_file_id, "m_PathID": 3865382328993057323},
        "screen:0": {"m_FileID": default_file_id, "m_PathID": 1023332466469250313},
        "screen:1": {"m_FileID": default_file_id, "m_PathID": 8253945722365281607},
        "multiply:0": {"m_FileID": default_file_id, "m_PathID": 4633647443067385665},
        "multiply:1": {"m_FileID": default_file_id, "m_PathID": 6149604684880814196},
        "lighten:0": {"m_FileID": default_file_id, "m_PathID": -5825414419149354349},
        "darken:0": {"m_FileID": default_file_id, "m_PathID": 6389445892409629393},
        "subtract:0": {"m_FileID": default_file_id, "m_PathID": -1443089619299642038},
        "overlay:0": {"m_FileID": default_file_id, "m_PathID": 4302686352228801527},
        "overlay:1": {"m_FileID": default_file_id, "m_PathID": -6221287246330516382},
        "hard-light:0": {"m_FileID": default_file_id, "m_PathID": 3693667136763282965},
        "hard-light:1": {"m_FileID": default_file_id, "m_PathID": 1208344322948866379},
        "mask_incr": {"m_FileID": default_file_id, "m_PathID": 7822116813309631363},
        "mask_decr": {"m_FileID": default_file_id, "m_PathID": -6851080937741916819},
    }
    norm = ge.normalize_game_root(game_root)
    if norm:
        try:
            _, _, _, _, pet_m = ym.load_package_manifest(norm, ap.PET_PKG)
            _, pet_cdir = ym.package_dirs(norm, ap.PET_PKG)
            mb = pet_m.bundle_by_name.get(ap.SHARED_MAT_BUNDLE)
            if mb:
                _, dp, _ = ym.bundle_cache_paths(pet_cdir, mb.fhash)
                if os.path.isfile(dp):
                    env = UnityPy.load(open(dp, "rb").read())
                    for obj in env.objects:
                        if obj.type.name == "Material":
                            m = obj.read()
                            by_name[str(m.m_Name).lower()] = int(obj.path_id)
        except Exception:
            pass
    for k, pid in by_name.items():
        if "incrmask" in k:
            out["mask_incr"] = {"m_FileID": default_file_id, "m_PathID": pid}
        elif "decrmask" in k:
            out["mask_decr"] = {"m_FileID": default_file_id, "m_PathID": pid}
    if default_normal_pid:
        out["normal:0"] = {"m_FileID": default_file_id, "m_PathID": default_normal_pid}
    return out


def _pick_material_ref(
    blend: str, mask_depth: int, mat_refs: Dict[str, Dict[str, int]]
) -> Dict[str, int]:
    if blend == "mask_incr":
        return mat_refs["mask_incr"]
    if blend == "mask_decr":
        return mat_refs["mask_decr"]
    md = min(2, max(0, int(mask_depth)))
    for d in (md, 1, 0):
        key = f"{blend}:{d}"
        if key in mat_refs:
            return mat_refs[key]
    return mat_refs[f"normal:{md}"] if f"normal:{md}" in mat_refs else mat_refs["normal:0"]


def _pack_mul_pair(mr: float, mg: float, mb: float, ma: float) -> Tuple[int, int]:
    def _q(v: float) -> int:
        return max(0, min(65535, int(round(v * 512.0)))) & 0xFFFF

    c0 = (_q(mr) << 16) | _q(mg)
    c1 = (_q(mb) << 16) | _q(ma)
    return c0, c1


def _pack_add_pair(ar: int, ag: int, ab: int, aa: int) -> Tuple[int, int]:
    def _q(v: int) -> int:
        # FlashTools stores AddColor as (add_255 * 2) in signed 16-bit (-512..+512 -> uint16)
        return max(-32768, min(32767, int(round(v * 2.0)))) & 0xFFFF

    c0 = (_q(ar) << 16) | _q(ag)
    c1 = (_q(ab) << 16) | _q(aa)
    return c0, c1


def _pack_uv(u: float, v: float) -> int:
    ui = max(0, min(65535, int(round(u * 65535.0))))
    vi = max(0, min(65535, int(round(v * 65535.0))))
    return (ui << 16) | vi


# ---------------------------------------------------------------------------
# Fast Shape & Morph Exporter (via stripped SWF -> FFDec)
# ---------------------------------------------------------------------------
def _pack_swf_tag(tid: int, td: bytes) -> bytes:
    l = len(td)
    if l >= 0x3F:
        return struct.pack("<HI", (tid << 6) | 0x3F, l) + td
    return struct.pack("<H", (tid << 6) | l) + td


def _sanitize_defineshape4_miter_join(td: bytes) -> bytes:
    """Work around JPEXS FFDec's DefineShape4 LINESTYLE2 MiterJoin (miter-clip) stroke polygon bug.

    In FFDec v24.x, DefineShape4 (tag 83) strokes with JoinStyle==2 (Miter) can explode their
    miter-clip contour across the top-left bounding box at non-1x zoom (producing huge solid black/
    brown rectangles over parts). Rewriting JoinStyle 2 -> 0 (Round) and dropping the 2-byte
    MiterLimitFactor inside our temporary stripped SWF avoids the FFDec rasterizer bug cleanly
    without ever modifying the user's original SWF.
    """
    try:
        n = len(td)
        if n < 12:
            return td
        bitpos = 0

        def align() -> None:
            nonlocal bitpos
            r = bitpos & 7
            if r:
                bitpos += 8 - r

        def read_ub(k: int) -> int:
            nonlocal bitpos
            v = 0
            for _ in range(k):
                bi = bitpos >> 3
                b = (td[bi] >> (7 - (bitpos & 7))) & 1 if bi < n else 0
                v = (v << 1) | b
                bitpos += 1
            return v

        def read_sb(k: int) -> int:
            v = read_ub(k)
            if k > 0 and (v & (1 << (k - 1))):
                v -= 1 << k
            return v

        def read_bytes(k: int) -> bytes:
            nonlocal bitpos
            align()
            p = bitpos >> 3
            if p + k > n:
                raise ValueError("EOF")
            bitpos += k * 8
            return td[p : p + k]

        def read_u8() -> int:
            return read_bytes(1)[0]

        def read_u16() -> int:
            return struct.unpack("<H", read_bytes(2))[0]

        def skip_rect() -> None:
            nonlocal bitpos
            align()
            nb = read_ub(5)
            bitpos += 4 * nb
            align()

        def skip_matrix() -> None:
            nonlocal bitpos
            align()
            if read_ub(1):
                nb = read_ub(5)
                bitpos += 2 * nb
            if read_ub(1):
                nb = read_ub(5)
                bitpos += 2 * nb
            nb = read_ub(5)
            bitpos += 2 * nb
            align()

        def skip_fillstyle() -> None:
            ft = read_u8()
            if ft == 0x00:
                read_bytes(4)
            elif ft in (0x10, 0x12, 0x13):
                skip_matrix()
                gh = read_u8()
                num_g = gh & 0x0F
                read_bytes(num_g * 5)
                if ft == 0x13:
                    read_bytes(2)
            elif ft in (0x40, 0x41, 0x42, 0x43):
                read_u16()
                skip_matrix()
            else:
                raise ValueError(f"Unknown fillstyle 0x{ft:02x}")

        def skip_fillstyle_array() -> None:
            cnt = read_u8()
            if cnt == 0xFF:
                cnt = read_u16()
            for _ in range(cnt):
                skip_fillstyle()

        out = bytearray()
        changed = False

        # ShapeId + ShapeBounds + EdgeBounds + Flags
        read_u16()
        skip_rect()
        skip_rect()
        read_u8()
        out.extend(td[0 : bitpos >> 3])

        def copy_fillstyle_array() -> None:
            p0 = bitpos >> 3
            skip_fillstyle_array()
            out.extend(td[p0 : bitpos >> 3])

        def rewrite_linestyle2_array() -> None:
            nonlocal changed
            cnt = read_u8()
            if cnt == 0xFF:
                cnt = read_u16()
                out.append(0xFF)
                out.extend(struct.pack("<H", cnt))
            else:
                out.append(cnt)
            for _ in range(cnt):
                w = read_u16()
                out.extend(struct.pack("<H", w))
                f0 = read_u8()
                f1 = read_u8()
                join_style = (f0 >> 4) & 0x03
                has_fill = (f0 >> 3) & 0x01
                if join_style == 2:
                    _miter = read_u16()  # drop MiterLimitFactor when changing Miter -> Round
                    f0 = f0 & ~0x30
                    changed = True
                out.append(f0)
                out.append(f1)
                if has_fill:
                    fp0 = bitpos >> 3
                    skip_fillstyle()
                    out.extend(td[fp0 : bitpos >> 3])
                else:
                    out.extend(read_bytes(4))

        copy_fillstyle_array()
        rewrite_linestyle2_array()

        rec_start = bitpos >> 3
        nfb = read_ub(4)
        nlb = read_ub(4)
        while (bitpos >> 3) < n:
            tflag = read_ub(1)
            if tflag == 0:
                flags = read_ub(5)
                if flags == 0:
                    break
                s_new = (flags >> 4) & 1
                s_ls = (flags >> 3) & 1
                s_f1 = (flags >> 2) & 1
                s_f0 = (flags >> 1) & 1
                s_mv = flags & 1
                if s_mv:
                    mb = read_ub(5)
                    read_sb(mb)
                    read_sb(mb)
                if s_f0:
                    read_ub(nfb)
                if s_f1:
                    read_ub(nfb)
                if s_ls:
                    read_ub(nlb)
                if s_new:
                    align()
                    out.extend(td[rec_start : bitpos >> 3])
                    copy_fillstyle_array()
                    rewrite_linestyle2_array()
                    rec_start = bitpos >> 3
                    nfb = read_ub(4)
                    nlb = read_ub(4)
            else:
                straight = read_ub(1)
                nb = read_ub(4) + 2
                if straight:
                    if read_ub(1):
                        read_sb(nb)
                        read_sb(nb)
                    else:
                        read_ub(1)
                        read_sb(nb)
                else:
                    read_sb(nb)
                    read_sb(nb)
                    read_sb(nb)
                    read_sb(nb)
        out.extend(td[rec_start:n])
        return bytes(out) if changed else td
    except Exception:
        return td


def _build_stripped_shapes_swf(swf: Dict[str, Any]) -> bytes:
    """Create a tiny valid SWF keeping only shapes/bitmaps (no sprites/AS3) for rapid FFDec export."""
    ver = max(9, int(swf["ver"]))
    tags = swf["tags"]
    kept: List[Tuple[int, bytes]] = []
    for tid, td in tags:
        if tid in (2, 6, 8, 9, 20, 21, 22, 32, 35, 36, 83):
            if tid == 83:
                td = _sanitize_defineshape4_miter_join(td)
            kept.append((tid, td))
    rect_b = struct.pack(">B", 0)  # empty minimal stage rect (nbits=0 -> 5 bits -> 1 byte)
    fps_b = struct.pack("<HH", max(256, int(round(float(swf["fps"] or 25.0) * 256.0))), 1)
    body = rect_b + fps_b + b"".join(_pack_swf_tag(ti, td) for ti, td in kept) + _pack_swf_tag(1, b"") + _pack_swf_tag(0, b"")
    return b"CWS" + bytes([ver]) + struct.pack("<I", 8 + len(body)) + zlib.compress(body)


def _export_morph_samples(
    ffdec_cli: str,
    swf: Dict[str, Any],
    used_morphs: set[Tuple[int, int]],
    zoom: float,
    out_dir: str,
    cancel_event: Optional[threading.Event],
) -> Dict[Tuple[int, int], Tuple[Image.Image, float, float]]:
    """Render each referenced (morph_cid, quant_ratio) into a cropped RGBA tile + local bounds."""
    out: Dict[Tuple[int, int], Tuple[Image.Image, float, float]] = {}
    if not used_morphs:
        return out

    by_cid: Dict[int, List[int]] = {}
    for cid, qr in used_morphs:
        by_cid.setdefault(cid, []).append(qr)

    # Extract supporting bitmap/JPEGTables/Morph tags
    asset_tags = [(ti, td) for ti, td in swf["tags"] if ti in (6, 8, 9, 20, 21, 35, 36)]
    morph_tag_map: Dict[int, Tuple[int, bytes]] = {}
    for ti, td in swf["tags"]:
        if ti in (46, 84) and len(td) >= 2:
            morph_tag_map[int(struct.unpack_from("<H", td, 0)[0])] = (ti, td)

    ver = max(9, int(swf["ver"]))
    rect_b = struct.pack(">B", 0)
    fps_b = struct.pack("<HH", 25 * 256, 1)

    with tempfile.TemporaryDirectory(prefix="swf_morph_") as td_tmp:
        for cid, ratios in by_cid.items():
            if cancel_event is not None and cancel_event.is_set():
                raise swfc.SwfCompilerError("已取消 SWF 转换任务")
            if cid not in morph_tag_map:
                continue
            ratios = sorted(set(ratios))
            sp_inner = b""
            for i, r in enumerate(ratios):
                if i == 0:
                    po = struct.pack("<BHHH", 0x12, 1, cid, r)
                else:
                    po = struct.pack("<BHH", 0x11, 1, r)
                sp_inner += _pack_swf_tag(26, po) + _pack_swf_tag(1, b"")
            sp_inner += _pack_swf_tag(0, b"")
            sp_tag = (39, struct.pack("<HH", 60000, len(ratios)) + sp_inner)

            body = (
                rect_b
                + fps_b
                + b"".join(_pack_swf_tag(ti, d) for ti, d in asset_tags)
                + _pack_swf_tag(*morph_tag_map[cid])
                + _pack_swf_tag(*sp_tag)
                + _pack_swf_tag(1, b"")
                + _pack_swf_tag(0, b"")
            )
            mswf = os.path.join(td_tmp, f"m_{cid}.swf")
            open(mswf, "wb").write(b"CWS" + bytes([ver]) + struct.pack("<I", 8 + len(body)) + zlib.compress(body))
            mdir = os.path.join(td_tmp, f"out_{cid}")
            os.makedirs(mdir, exist_ok=True)
            subprocess.run(
                [ffdec_cli, "-zoom", f"{zoom:.3g}", "-selectid", "60000", "-format", "sprite:png", "-export", "sprite", mdir, mswf],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=_WIN_NO_WINDOW,
                timeout=30,
            )
            pngs = sorted(glob.glob(os.path.join(mdir, "**", "*.png"), recursive=True), key=swfc._num_sort_key)
            if not pngs:
                continue

            # Determine coordinate origin by matching ratio=0 bbox against morph start_bounds
            sb = swf["morphs"][cid]["start_bounds"]
            eb = swf["morphs"][cid]["end_bounds"]
            min_sx = min(sb[0], eb[0])
            min_sy = min(sb[2], eb[2])
            for idx, r in enumerate(ratios):
                if idx >= len(pngs):
                    break
                with Image.open(pngs[idx]) as im0:
                    im = im0.convert("RGBA")
                bb = im.getbbox()
                if not bb:
                    continue
                crop = im.crop(bb)
                # FFDec pads sprite canvas to union of start/end bounds; anchor at min_sx, min_sy + pixel bbox offset
                # At ratio t = r / 65535, approximate local origin using interpolated start/end bounds
                t = r / 65535.0
                # FFDec sprite export encloses union bounds of the frames placed on sprite canvas
                if ratios[0] == 0:
                    # Wait: better compute precise canvas origin once from ratio=0 if available, else interpolated
                    lx = min_sx + (bb[0] / zoom)
                    ly = min_sy + (bb[1] / zoom)
                else:
                    lx = (sb[0] * (1.0 - t) + eb[0] * t) + (bb[0] / zoom)
                    ly = (sb[2] * (1.0 - t) + eb[2] * t) + (bb[1] / zoom)
                out[(cid, r)] = (crop, lx, ly)
    return out


# ---------------------------------------------------------------------------
# Main Vector-Parts Compiler Entry Point
# ---------------------------------------------------------------------------
def _detect_solid_color_rect(im: Image.Image) -> Optional[Tuple[int, int, int, int]]:
    """Detect >=128x128 solid-color rectangular tiles (ignoring 2px AA border) for swatch compression."""
    w, h = im.size
    if w < 128 or h < 128:
        return None
    inner = im.crop((2, 2, w - 2, h - 2))
    ext = inner.getextrema()
    if len(ext) < 4:
        return None
    for lo, hi in ext:
        if (hi - lo) > 2:
            return None
    if ext[3][0] < 20:
        return None
    for cx, cy in ((3, 3), (w - 4, 3), (3, h - 4), (w - 4, h - 4)):
        if im.getpixel((cx, cy))[3] < 20:
            return None
    px = im.getpixel((w // 2, h // 2))
    return (int(px[0]), int(px[1]), int(px[2]), int(px[3]))


def _measure_official_standby_bounds(
    game_root: str, pid: str
) -> Optional[Tuple[float, float, float, float]]:
    """Read-only measurement of official ppets_<pid> standby frame 0 visible world bounds."""
    norm = ge.normalize_game_root(game_root)
    pid_s = str(pid or "").strip().lstrip("#").strip()
    if not norm or not pid_s.isdigit():
        return None
    try:
        _, _, _, _, pet_m = ym.load_package_manifest(norm, ap.PET_PKG)
        _, pet_cdir = ym.package_dirs(norm, ap.PET_PKG)
        b = pet_m.bundle_by_name.get(f"ppets_{pid_s}")
        if b is None or int(b.fsize) <= 16384:
            return None
        _, dp, _ = ym.bundle_cache_paths(pet_cdir, b.fhash)
        if not os.path.isfile(dp):
            return None
        data = ap.extract_bundle_animation_data(dp, game_root=norm)
        if not data.get("supported"):
            return None
        seqs = data.get("sequences") or []
        if not seqs:
            return None
        sb_seq = next(
            (s for s in seqs if str(s.get("name") or "").lower() in ("standby", "idle", "await")),
            seqs[0],
        )
        frs = sb_seq.get("frames") or []
        if not frs or not frs[0]:
            return None
        minx = miny = 1e9
        maxx = maxy = -1e9
        for q in frs[0]:
            if len(q) >= 12 and q[11] in ("mask_incr", "mask_decr"):
                continue
            v0x, v0y, v1x, v1y, v3x, v3y = q[0], q[1], q[2], q[3], q[4], q[5]
            v2x = v1x + v3x - v0x
            v2y = v1y + v3y - v0y
            minx = min(minx, v0x, v1x, v2x, v3x)
            maxx = max(maxx, v0x, v1x, v2x, v3x)
            miny = min(miny, v0y, v1y, v2y, v3y)
            maxy = max(maxy, v0y, v1y, v2y, v3y)
        if minx < maxx and miny < maxy:
            return (minx, miny, maxx, maxy)
    except Exception:
        return None
    return None


def compile_swf_vector_parts_to_bundle(
    *,
    swf_path: str,
    game_root: str,
    data_root: str,
    ffdec_cli: Optional[str] = None,
    output_name: str = "",
    zoom: float = 1.5,
    tex_format: str = "dxt5",
    fps_override: float = 0.0,
    scale_adjust: float = 1.0,
    offset_x: float = 0.0,
    offset_y: float = 0.0,
    max_atlas: int = 8192,
    export_head: bool = True,
    export_sounds: bool = False,
    hit_overrides: Optional[Dict[str, List[int]]] = None,
    selected_seqs: Optional[List[str]] = None,
    widescreen_curtain: bool = True,
    align_official_pid: str = "",
    source_pid: str = "",
    source_community_id: str = "",
    progress_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Compile Flash .swf into an FTRuntime .bundle using vector parts + affine matrices."""
    t0 = time.time()

    def _report(payload: Dict[str, Any]) -> None:
        if progress_cb is not None:
            progress_cb(payload)

    def _check_cancel() -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise swfc.SwfCompilerError("已取消 SWF 转换任务")

    ffdec = swfc.find_ffdec_cli(ffdec_cli or "", data_root=data_root)
    if not ffdec:
        raise swfc.SwfCompilerError("未检测到 JPEXS FFDec (ffdec-cli.exe)，请先在界面中指定 FFDec 安装路径")

    zoom = max(0.5, min(3.0, float(zoom or 1.5)))
    scale_adjust = max(0.25, min(4.0, float(scale_adjust or 1.0)))
    tex_fmt_key = "rgba32" if str(tex_format).lower() == "rgba32" else "dxt5"
    unity_fmt = TextureFormat.RGBA32 if tex_fmt_key == "rgba32" else TextureFormat.DXT5

    _report({"stage": "inspect", "message": "正在解析 SWF 显示列表、矩阵与 AS3 脚本...", "percent": 5})
    info = swfc.inspect_swf(swf_path, ffdec_cli=ffdec, parse_scripts=False, log=log)
    _check_cancel()

    swf = _parse_swf_full(swf_path)
    seqs = list(info["sequences"])
    if selected_seqs:
        wanted = {str(x).strip().lower() for x in selected_seqs if str(x).strip()}
        seqs = [s for s in seqs if s["name"].lower() in wanted or s["name"] == "standby"]
    if not seqs:
        raise swfc.SwfCompilerError("没有选中的可编译动作序列")
    seqs.sort(key=lambda s: (0 if s["name"] == "standby" else 1, swfc._seq_sort_key(s)))

    as_hits, stop_cids = _extract_as3_meta(
        swf_path, seqs, swf["sprites"], swf["symbols"], ffdec, log=log
    )
    hit_map: Dict[str, List[int]] = {}
    for s in seqs:
        nm = s["name"]
        if nm in as_hits:
            hit_map[nm] = as_hits[nm]
        elif nm in ("attack", "sa", "cp") and s["frame_count"] >= 4:
            hit_map[nm] = [int(round(s["frame_count"] * 0.55))]
        else:
            hit_map[nm] = []
    if hit_overrides:
        for k, v in hit_overrides.items():
            if v is not None:
                hit_map[str(k)] = [int(x) for x in v if int(x) >= 0]

    tpl_bundle = swfc.find_template_ppets_bundle(game_root)
    fps = float(fps_override) if fps_override and fps_override > 0 else float(info["fps"] or 25.0)
    px_per_unit = 215.0 / scale_adjust

    stem = swfc._safe_filename_stem(output_name or info["default_name"])
    out_dir = swfc.swf_custom_dir(data_root)
    os.makedirs(out_dir, exist_ok=True)
    out_bundle_path = os.path.join(out_dir, f"{stem}.bundle")
    head_filename = f"{stem}_head.png"
    head_out_path = os.path.join(out_dir, head_filename)

    # 1. Expand timelines in pure Python and collect all actually referenced shapes/morphs
    _report({"stage": "expand_timeline", "message": "正在展开嵌套元件时间轴与递归仿射矩阵...", "percent": 15})
    snaps_cache: Dict[int, List[Any]] = {}
    used_shapes: set[int] = set()
    used_morphs: set[Tuple[int, int]] = set()
    seq_draw_frames: Dict[str, List[List[Dict[str, Any]]]] = {}
    total_frames = 0
    sb_cid = int(seqs[0]["cid"])

    for seq in seqs:
        _check_cancel()
        cid = int(seq["cid"])
        fc = int(seq["frame_count"])
        anc = int(seq.get("anchor_frame", 0))
        anc_idx = anc if anc >= 0 else max(0, fc + anc)
        anc_idx = min(max(0, anc_idx), max(0, fc - 1))

        # Match wrapper offset if sequence embeds standby sprite shifted inside its own timeline
        shift_tx = 0.0
        shift_ty = 0.0
        if cid != sb_cid:
            m_sb = _find_child_world_matrix(cid, anc_idx, sb_cid, swf, stop_cids, snaps_cache)
            if m_sb is not None:
                shift_tx = -m_sb[4]
                shift_ty = -m_sb[5]

        root_mat = (1.0, 0.0, 0.0, 1.0, shift_tx, shift_ty)
        frs_cmds: List[List[Dict[str, Any]]] = []
        for fi in range(fc):
            total_frames += 1
            cmds = _collect_frame_draws(
                cid,
                fi,
                swf,
                stop_cids,
                snaps_cache,
                parent_mat=root_mat,
                used_shapes=used_shapes,
                used_morphs=used_morphs,
            )
            frs_cmds.append(cmds)
        seq_draw_frames[seq["name"]] = frs_cmds

    if not used_shapes and not used_morphs:
        raise swfc.SwfCompilerError("未在选中动作中检测到任何可绘制的矢量或位图部件")

    # 1B. Adaptive Per-Shape Zoom: detect tiny shapes scaled up strongly in world timelines (e.g. 25px tail x4.81)
    def _mat_axis_max(mat: Tuple[float, float, float, float, float, float]) -> float:
        return max(math.hypot(mat[0], mat[1]), math.hypot(mat[2], mat[3]))

    shape_max_scale: Dict[int, float] = {}
    filter_max_scale: Dict[Any, float] = {}
    for frs in seq_draw_frames.values():
        for cmds in frs:
            for cmd in cmds:
                p_sc = _mat_axis_max(cmd["matrix"])
                if cmd["kind"] == "shape":
                    cid = cmd["cid"]
                    if p_sc > shape_max_scale.get(cid, 0.0):
                        shape_max_scale[cid] = p_sc
                elif cmd["kind"] == "filtered":
                    fkey = cmd["key"]
                    if p_sc > filter_max_scale.get(fkey, 0.0):
                        filter_max_scale[fkey] = p_sc
                    for lf in cmd["leaves"]:
                        if lf["kind"] == "shape":
                            lcid = lf["cid"]
                            tot = p_sc * _mat_axis_max(lf["matrix"])
                            if tot > shape_max_scale.get(lcid, 0.0):
                                shape_max_scale[lcid] = tot
                        elif lf["kind"] == "mask_push":
                            for ml in lf.get("leaves") or []:
                                if ml["kind"] == "shape":
                                    lcid = ml["cid"]
                                    tot = p_sc * _mat_axis_max(ml["matrix"])
                                    if tot > shape_max_scale.get(lcid, 0.0):
                                        shape_max_scale[lcid] = tot

    base_z = round(zoom, 3)
    # Pre-check total 1x pixel area & giant single shapes (e.g. 41MB bitmap-heavy SWFs like 8002am/8002sm
    # with 3724x3540px shapes totaling 177 Mpx): cap export zoom before FFDec so Java never OOMs or stalls
    # rendering huge tiles that Shelf-Pack would immediately shrink back down into 8192x8192 anyway!
    tot_1x_area = 0.0
    for cid in used_shapes:
        sb = swf["shapes"].get(cid)
        if sb:
            tot_1x_area += max(1.0, sb[1] - sb[0]) * max(1.0, sb[3] - sb[2])
    atlas_budget = float(max_atlas) * float(max_atlas)
    eff_base_z = base_z
    if tot_1x_area * (base_z * base_z) > atlas_budget * 1.35:
        est_z = math.sqrt((atlas_budget * 1.20) / max(1.0, tot_1x_area))
        eff_base_z = max(0.35, min(base_z, round(est_z * 4.0) / 4.0))
        if log and eff_base_z < base_z - 0.01:
            log(
                f"[SWF部件引擎] 检测到超大位图总面积 ({tot_1x_area/1e6:.1f} Mpx)，"
                f"智能预调基准导出倍率 {base_z:g}x -> {eff_base_z:g}x（防爆内存且不损图集上限画质）"
            )

    shape_target_zoom: Dict[int, float] = {}
    raw_hi_zooms: List[float] = []
    raw_lo_zooms: List[float] = []
    for cid in used_shapes:
        sb = swf["shapes"].get(cid)
        rw = max(1.0, (sb[1] - sb[0])) if sb else 100.0
        rh = max(1.0, (sb[3] - sb[2])) if sb else 100.0
        sc = shape_max_scale.get(cid, 1.0)
        # Giant single tile guard: cap any single exported tile <= 1600px max edge
        if max(rw, rh) * eff_base_z > 1600.0:
            cz = max(0.25, round((1600.0 / max(rw, rh)) * 10.0) / 10.0)
            shape_target_zoom[cid] = min(eff_base_z, cz)
            raw_lo_zooms.append(shape_target_zoom[cid])
            continue
        # Only boost shapes that are genuinely tiny at native zoom (min_dim*base_z < 120 or max_dim*base_z < 260)
        # AND undergo strong scaling (sc > 2.2), so atlas keeps pack_scale=1.0 for normal big shapes!
        min_dim_px = min(rw, rh) * eff_base_z
        max_dim_px = max(rw, rh) * eff_base_z
        if sc <= 2.2 or (min_dim_px >= 120.0 and max_dim_px >= 260.0):
            shape_target_zoom[cid] = eff_base_z
        else:
            # Cap single boosted tile to <= 650px max edge and target min_dim up to ~220px
            max_z_by_px = min(650.0 / max(rw, rh), 220.0 / max(1.0, min(rw, rh)))
            eff_z = max(eff_base_z, min(eff_base_z * sc, min(9.0, eff_base_z * 5.0), max_z_by_px))
            if eff_z > eff_base_z + 0.35:
                q_z = round(eff_z * 2.0) / 2.0
                shape_target_zoom[cid] = q_z
                raw_hi_zooms.append(q_z)
            else:
                shape_target_zoom[cid] = eff_base_z

    hi_levels = sorted(set(raw_hi_zooms))
    if len(hi_levels) > 3:
        picks = [hi_levels[int(i * (len(hi_levels) - 1) / 2)] for i in range(3)]
        for cid, qz in list(shape_target_zoom.items()):
            if qz > eff_base_z + 0.01:
                shape_target_zoom[cid] = min(picks, key=lambda p: abs(p - qz))

    lo_levels = sorted(set(raw_lo_zooms))
    if len(lo_levels) > 2:
        picks_lo = [lo_levels[0], lo_levels[-1]]
        for cid, qz in list(shape_target_zoom.items()):
            if qz < eff_base_z - 0.01:
                shape_target_zoom[cid] = min(picks_lo, key=lambda p: abs(p - qz))

    # Also enforce a target world pixel ceiling on filtered subtrees so filter baking keeps pack_scale=1.0
    _filter_cap_px = 680.0

    zoom_buckets: Dict[float, List[int]] = {}
    for cid in sorted(used_shapes):
        zoom_buckets.setdefault(shape_target_zoom[cid], []).append(cid)
    boosted_cnt = sum(len(v) for k, v in zoom_buckets.items() if k > eff_base_z + 0.01)
    max_boost_z = max(zoom_buckets.keys()) if zoom_buckets else eff_base_z

    # 2. Export only referenced static DefineShapes once per zoom bucket using stripped fast SWF
    _check_cancel()
    _report(
        {
            "stage": "export_shapes",
            "message": f"正在导出 {len(used_shapes)} 个底层部件（含 {boosted_cnt} 个小件自动提倍至 {max_boost_z:g}x）...",
            "overall_done": 0,
            "overall_total": max(1, len(used_shapes)),
            "percent": 25,
        }
    )
    if log:
        log(
            f"[SWF部件引擎] 动作展开完毕（{total_frames} 帧），共引用 {len(used_shapes)} 个静态部件"
            f"（其中 {boosted_cnt} 个缩放放大部件自动提倍至最高 {max_boost_z:g}x）、{len(used_morphs)} 个变形状态"
        )

    with tempfile.TemporaryDirectory(prefix="swf_vec_") as td:
        stripped_swf_path = os.path.join(td, "shapes_only.swf")
        with open(stripped_swf_path, "wb") as f:
            f.write(_build_stripped_shapes_swf(swf))

        # base_tiles[(kind, cid, ratio)] = (crop_im, lx0, ly0, lx1, ly1, tile_zoom)
        base_tiles: Dict[Tuple[str, int, int], Tuple[Image.Image, float, float, float, float, float]] = {}
        solid_shape_colors: Dict[int, Tuple[int, int, int, int]] = {}
        n_target = max(1, len(used_shapes))
        done_before = 0

        for b_idx, (bz, cids_in_bucket) in enumerate(sorted(zoom_buckets.items())):
            _check_cancel()
            b_dir = os.path.join(td, f"shapes_b{b_idx}")
            os.makedirs(b_dir, exist_ok=True)
            cmd = [
                ffdec,
                "-zoom",
                f"{bz:.3g}",
                "-selectid",
                ",".join(str(x) for x in cids_in_bucket),
                "-format",
                "shape:png",
                "-export",
                "shape",
                b_dir,
                stripped_swf_path,
            ]
            proc = subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=_WIN_NO_WINDOW
            )
            last_cnt = -1
            while True:
                _check_cancel()
                cur_b_cnt = min(len(cids_in_bucket), len(glob.glob(os.path.join(b_dir, "*.png"))))
                if cur_b_cnt != last_cnt:
                    last_cnt = cur_b_cnt
                    tot_cnt = min(n_target, done_before + cur_b_cnt)
                    pct = 25 + int(round((tot_cnt / n_target) * 35.0))
                    _report(
                        {
                            "stage": "export_shapes",
                            "message": f"正在以 {bz:g}x 导出部件 ({tot_cnt}/{len(used_shapes)})...",
                            "overall_done": tot_cnt,
                            "overall_total": len(used_shapes),
                            "percent": pct,
                        }
                    )
                rc = proc.poll()
                if rc is not None:
                    err_b = proc.stderr.read() if proc.stderr else b""
                    if proc.stderr:
                        proc.stderr.close()
                    if rc != 0:
                        err_s = err_b.decode("utf-8", errors="replace")
                        raise swfc.SwfCompilerError(f"FFDec 导出矢量部件失败 (rc={rc})：{err_s[:200]}")
                    break
                time.sleep(0.25)
            done_before += len(cids_in_bucket)

            for cid in cids_in_bucket:
                fp = os.path.join(b_dir, f"{cid}.png")
                if not os.path.isfile(fp):
                    continue
                with Image.open(fp) as im0:
                    im = im0.convert("RGBA")
                bb = im.getbbox()
                if not bb:
                    continue
                sb = swf["shapes"][cid]  # (x0, x1, y0, y1) in 1x px
                crop = im.crop(bb)
                lx0 = sb[0] + bb[0] / bz
                ly0 = sb[2] + bb[1] / bz
                lx1 = sb[0] + bb[2] / bz
                ly1 = sb[2] + bb[3] / bz
                solid_rgba = _detect_solid_color_rect(crop)
                if solid_rgba is not None:
                    solid_shape_colors[cid] = solid_rgba
                base_tiles[("shape", cid, 0)] = (crop, lx0, ly0, lx1, ly1, bz)

        if used_morphs:
            _report({"stage": "export_shapes", "message": f"正在采样 {len(used_morphs)} 个渐变形变部件...", "percent": 62})
            morph_map = _export_morph_samples(ffdec, swf, used_morphs, zoom, td, cancel_event)
            for (mcid, qr), (crop, lx0, ly0) in morph_map.items():
                base_tiles[("morph", mcid, qr)] = (crop, lx0, ly0, lx0 + crop.width / zoom, ly0 + crop.height / zoom, zoom)

        # 3. Bake unique filtered subtrees once using pure Pillow (at adaptive sub_zoom)
        _check_cancel()
        _report({"stage": "apply_filters", "message": "正在合成局部发光/模糊滤镜并去重部件...", "percent": 68})
        filtered_tiles: Dict[Any, Tuple[Image.Image, float, float, float, float]] = {}

        for seq_name, frs in seq_draw_frames.items():
            for cmds in frs:
                for cmd in cmds:
                    if cmd["kind"] != "filtered":
                        continue
                    fkey = cmd["key"]
                    if fkey in filtered_tiles:
                        continue
                    leaves = cmd["leaves"]
                    minx, miny, maxx, maxy = 1e9, 1e9, -1e9, -1e9
                    leaf_ops = []
                    for lf in leaves:
                        lk = lf["kind"]
                        if lk in ("mask_push", "mask_pop"):
                            leaf_ops.append((lf, None))
                            continue
                        bt = base_tiles.get((lk, lf["cid"], lf.get("ratio", 0)))
                        if not bt:
                            continue
                        _im, lx0, ly0, lx1, ly1, _lzoom = bt
                        lm = lf["matrix"]
                        pts = (
                            _mat_apply(lm, lx0, ly0),
                            _mat_apply(lm, lx1, ly0),
                            _mat_apply(lm, lx1, ly1),
                            _mat_apply(lm, lx0, ly1),
                        )
                        pxs = [p[0] for p in pts]
                        pys = [p[1] for p in pts]
                        minx = min(minx, *pxs)
                        maxx = max(maxx, *pxs)
                        miny = min(miny, *pys)
                        maxy = max(maxy, *pys)
                        leaf_ops.append((lf, bt))
                    if not leaf_ops or maxx <= minx or maxy <= miny:
                        continue

                    p_sc = max(1.0, filter_max_scale.get(fkey, 1.0))
                    sub_span = max(1.0, maxx - minx, maxy - miny)
                    sub_zoom = max(zoom, min(zoom * p_sc, min(6.0, zoom * 4.0), _filter_cap_px / sub_span))

                    cw = max(1, min(4096, int(math.ceil((maxx - minx) * sub_zoom)) + 4))
                    ch = max(1, min(4096, int(math.ceil((maxy - miny) * sub_zoom)) + 4))
                    sub_canvas = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
                    ox_px = minx * sub_zoom - 2.0
                    oy_px = miny * sub_zoom - 2.0

                    def _warp_leaf_to_sub(lf_item: Dict[str, Any], bt_item: Tuple[Any, ...]) -> Optional[Image.Image]:
                        lim, lx0, ly0, _lx1, _ly1, leaf_zoom = bt_item
                        a, b, c, d, tx, ty = lf_item["matrix"]
                        rz = sub_zoom / leaf_zoom
                        a_px = a * rz
                        b_px = b * rz
                        c_px = c * rz
                        d_px = d * rz
                        tx_px = (a * lx0 + c * ly0 + tx) * sub_zoom - ox_px
                        ty_px = (b * lx0 + d * ly0 + ty) * sub_zoom - oy_px
                        inv = _invert_affine_2d((a_px, b_px, c_px, d_px, tx_px, ty_px))
                        if inv is None:
                            return None
                        return lim.transform((cw, ch), Image.Transform.AFFINE, inv, resample=Image.Resampling.BICUBIC)

                    mask_stack: List[Image.Image] = []
                    for lf, bt in leaf_ops:
                        lk = lf["kind"]
                        if lk == "mask_push":
                            m_alpha = Image.new("L", (cw, ch), 0)
                            for ml in lf.get("leaves") or []:
                                mbt = base_tiles.get((ml["kind"], ml["cid"], ml.get("ratio", 0)))
                                if not mbt:
                                    continue
                                mw = _warp_leaf_to_sub(ml, mbt)
                                if mw is not None:
                                    m_alpha = ImageChops.lighter(m_alpha, mw.split()[3])
                            if mask_stack:
                                m_alpha = ImageChops.multiply(mask_stack[-1], m_alpha)
                            mask_stack.append(m_alpha)
                            continue
                        if lk == "mask_pop":
                            if mask_stack:
                                mask_stack.pop()
                            continue
                        if bt is None:
                            continue
                        warped = _warp_leaf_to_sub(lf, bt)
                        if warped is None:
                            continue
                        warped = _apply_cxform_to_pil(warped, lf["cxform"])
                        if mask_stack:
                            wr, wg, wb, wa = warped.split()
                            wa = ImageChops.multiply(wa, mask_stack[-1])
                            warped = Image.merge("RGBA", (wr, wg, wb, wa))
                        lf_blend = lf.get("blend") or "normal"
                        if lf_blend != "normal":
                            ap._composite_blend(sub_canvas, warped, 0, 0, lf_blend)
                        else:
                            sub_canvas = Image.alpha_composite(sub_canvas, warped)

                    pre_bb = sub_canvas.getbbox()
                    if not pre_bb:
                        continue
                    sub_crop = sub_canvas.crop(pre_bb)
                    pre_lx = (ox_px + pre_bb[0]) / sub_zoom
                    pre_ly = (oy_px + pre_bb[1]) / sub_zoom

                    flt_im, pad_l, pad_t = _apply_flash_filters(sub_crop, cmd["filters"], sub_zoom)
                    post_bb = flt_im.getbbox()
                    if not post_bb:
                        continue
                    final_crop = flt_im.crop(post_bb)
                    flx0 = pre_lx + (post_bb[0] - pad_l) / sub_zoom
                    fly0 = pre_ly + (post_bb[1] - pad_t) / sub_zoom
                    flx1 = flx0 + final_crop.width / sub_zoom
                    fly1 = fly0 + final_crop.height / sub_zoom
                    filtered_tiles[fkey] = (final_crop, flx0, fly0, flx1, fly1)

        # 4. Deduplicate tiles by SHA-256 and resolve standby frame 0 global origin
        unique_tiles: Dict[str, Dict[str, Any]] = {}
        unique_list: List[Dict[str, Any]] = []
        cmd_tile_map: Dict[Any, int] = {}
        solid_compressed_keys: set[Any] = set()
        curtain_expanded_quads = 0

        def _register_tile(key_obj: Any, tile_tuple: Tuple[Any, ...]) -> Tuple[int, float, float, float, float]:
            im, lx0, ly0, lx1, ly1 = tile_tuple[0], tile_tuple[1], tile_tuple[2], tile_tuple[3], tile_tuple[4]
            swatch_rgba = _detect_solid_color_rect(im)
            is_swatch = False
            if swatch_rgba is not None:
                im = Image.new("RGBA", (16, 16), swatch_rgba)
                is_swatch = True
                solid_compressed_keys.add(key_obj)
            dig = hashlib.sha256(im.tobytes("raw", "RGBA")).hexdigest() + f"_{im.width}x{im.height}"
            ent = unique_tiles.get(dig)
            if ent is None:
                ent = {
                    "idx": len(unique_list),
                    "img": im,
                    "w": im.width,
                    "h": im.height,
                    "solid_swatch": is_swatch,
                }
                unique_tiles[dig] = ent
                unique_list.append(ent)
            elif is_swatch:
                ent["solid_swatch"] = True
            return ent["idx"], lx0, ly0, lx1, ly1

        sb_cmds = seq_draw_frames[seqs[0]["name"]][0]
        sb_minx, sb_miny, sb_maxx, sb_maxy = 1e9, 1e9, -1e9, -1e9
        for cmd in sb_cmds:
            if cmd["blend"] in ("mask_incr", "mask_decr"):
                continue
            tt = filtered_tiles.get(cmd["key"]) if cmd["kind"] == "filtered" else base_tiles.get((cmd["kind"], cmd["cid"], cmd.get("ratio", 0)))
            if not tt:
                continue
            lx0, ly0, lx1, ly1 = tt[1], tt[2], tt[3], tt[4]
            m = cmd["matrix"]
            for cx, cy in ((lx0, ly0), (lx1, ly0), (lx1, ly1), (lx0, ly1)):
                wx, wy = _mat_apply(m, cx, cy)
                sb_minx = min(sb_minx, wx)
                sb_maxx = max(sb_maxx, wx)
                sb_miny = min(sb_miny, wy)
                sb_maxy = max(sb_maxy, wy)
        if sb_minx < sb_maxx:
            origin_x = (sb_minx + sb_maxx) * 0.5
            origin_y = (sb_miny + sb_maxy) * 0.5
        else:
            origin_x = 0.0
            origin_y = 0.0

        eff_offset_x = float(offset_x)
        eff_offset_y = float(offset_y)
        aligned_pid = ""
        align_cand = str(align_official_pid or "").strip().lstrip("#").strip()
        if align_cand and sb_minx < sb_maxx and sb_miny < sb_maxy:
            off_b = _measure_official_standby_bounds(game_root, align_cand)
            if off_b is not None:
                off_w = off_b[2] - off_b[0]
                off_h = off_b[3] - off_b[1]
                if off_w > 0.1 and off_h > 0.1:
                    auto_ppu = 0.5 * ((sb_maxx - sb_minx) / off_w + (sb_maxy - sb_miny) / off_h)
                    if auto_ppu > 10.0:
                        px_per_unit = auto_ppu / scale_adjust
                        eff_offset_x = (off_b[0] + off_b[2]) * 0.5 + float(offset_x)
                        eff_offset_y = (off_b[1] + off_b[3]) * 0.5 + float(offset_y)
                        aligned_pid = align_cand
                        if log:
                            log(
                                f"[官方站位对齐] 已对齐官服 #{aligned_pid} 待机基准"
                                f"（PPU={px_per_unit:.2f}, 偏移=({eff_offset_x:.3f}, {eff_offset_y:.3f})）"
                            )

        # Build compact flat quad instructions across all sequences
        resolved_seqs: Dict[str, List[List[Dict[str, Any]]]] = {}
        max_quads_per_frame = 0
        for s in seqs:
            sn = s["name"]
            frs_out: List[List[Dict[str, Any]]] = []
            for cmds in seq_draw_frames[sn]:
                qlist: List[Dict[str, Any]] = []
                for cmd in cmds:
                    tt = (
                        filtered_tiles.get(cmd["key"])
                        if cmd["kind"] == "filtered"
                        else base_tiles.get((cmd["kind"], cmd["cid"], cmd.get("ratio", 0)))
                    )
                    if not tt:
                        continue
                    tkey = cmd["key"] if cmd["kind"] == "filtered" else (cmd["kind"], cmd["cid"], cmd.get("ratio", 0))
                    if tkey not in cmd_tile_map:
                        t_idx, lx0, ly0, lx1, ly1 = _register_tile(tkey, tt)
                        cmd_tile_map[tkey] = (t_idx, lx0, ly0, lx1, ly1)  # type: ignore[assignment]
                    else:
                        t_idx, lx0, ly0, lx1, ly1 = cmd_tile_map[tkey]  # type: ignore[misc]

                    m = cmd["matrix"]
                    p0 = _mat_apply(m, lx0, ly0)  # top-left
                    p1 = _mat_apply(m, lx1, ly0)  # top-right
                    p2 = _mat_apply(m, lx1, ly1)  # bottom-right
                    p3 = _mat_apply(m, lx0, ly1)  # bottom-left
                    if (
                        widescreen_curtain
                        and cmd["kind"] == "shape"
                        and cmd.get("cid") in solid_shape_colors
                        and cmd["blend"] not in ("mask_incr", "mask_decr")
                        and int(cmd["mask_depth"]) == 0
                    ):
                        ww = abs(p1[0] - p0[0])
                        wh = abs(p3[1] - p0[1])
                        if abs(p1[1] - p0[1]) < 2.0 and abs(p3[0] - p0[0]) < 2.0 and ww >= 800.0 and wh >= 450.0:
                            pad_x = max(1200.0, ww * 0.6)
                            pad_y = max(800.0, wh * 0.6)
                            sx = 1.0 if p1[0] >= p0[0] else -1.0
                            sy = 1.0 if p3[1] >= p0[1] else -1.0
                            p0 = (p0[0] - sx * pad_x, p0[1] - sy * pad_y)
                            p1 = (p1[0] + sx * pad_x, p1[1] - sy * pad_y)
                            p2 = (p2[0] + sx * pad_x, p2[1] + sy * pad_y)
                            p3 = (p3[0] - sx * pad_x, p3[1] + sy * pad_y)
                            curtain_expanded_quads += 1
                    verts = [
                        {"x": float((px - origin_x) / px_per_unit + eff_offset_x), "y": float((origin_y - py) / px_per_unit + eff_offset_y)}
                        for px, py in (p0, p1, p2, p3)
                    ]
                    mr, mg, mb, ma, ar, ag, ab, aa = cmd["cxform"]
                    mul0, mul1 = _pack_mul_pair(mr, mg, mb, ma)
                    add0, add1 = _pack_add_pair(ar, ag, ab, aa)
                    qlist.append(
                        {
                            "tidx": t_idx,
                            "verts": verts,
                            "mul": (mul0, mul1),
                            "add": (add0, add1),
                            "blend": cmd["blend"],
                            "mask_depth": cmd["mask_depth"],
                        }
                    )
                if len(qlist) > max_quads_per_frame:
                    max_quads_per_frame = len(qlist)
                frs_out.append(qlist)
            resolved_seqs[sn] = frs_out

        if not unique_list:
            raise swfc.SwfCompilerError("所有绘制图层均为空")

        # 5. Shelf-pack tiles into smallest crisp atlas (2048 -> 4096 -> 8192)
        _check_cancel()
        _report({"stage": "pack_atlas", "message": f"正在打包 {len(unique_list)} 张超清部件贴片...", "percent": 78})
        raw_sizes = [(u["w"], u["h"]) for u in unique_list]
        chosen_atlas = 4096
        chosen_scale = 0.0
        chosen_pos = None

        for target_sz in (2048, 4096, max_atlas):
            pos1 = swfc._shelf_pack(raw_sizes, target_sz, pad=2)
            if pos1 is not None:
                chosen_atlas = target_sz
                chosen_scale = 1.0
                chosen_pos = pos1
                break

        if chosen_pos is None:
            chosen_atlas = max_atlas
            lo, hi = 0.1, 1.0
            best_sc = 0.1
            best_pos = None
            for _ in range(18):
                mid = (lo + hi) * 0.5
                scaled_sz = [(max(1, int(round(w * mid))), max(1, int(round(h * mid)))) for w, h in raw_sizes]
                pos = swfc._shelf_pack(scaled_sz, chosen_atlas, pad=2)
                if pos is not None:
                    best_sc = mid
                    best_pos = pos
                    lo = mid
                else:
                    hi = mid
            if best_pos is None:
                raise swfc.SwfCompilerError(f"部件贴片过多，无法打包进 {chosen_atlas}x{chosen_atlas} 图集")
            chosen_scale = best_sc
            chosen_pos = best_pos

        atlas_im = Image.new("RGBA", (chosen_atlas, chosen_atlas), (0, 0, 0, 0))
        uv_boxes: List[Tuple[int, int, int, int]] = []
        for i, u in enumerate(unique_list):
            px, py = chosen_pos[i]
            sw = max(1, int(round(u["w"] * chosen_scale))) if chosen_scale < 0.9999 else u["w"]
            sh = max(1, int(round(u["h"] * chosen_scale))) if chosen_scale < 0.9999 else u["h"]
            part_im = (
                u["img"].resize((sw, sh), Image.Resampling.LANCZOS)
                if (sw != u["w"] or sh != u["h"])
                else u["img"]
            )
            flipped = part_im.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
            atlas_im.paste(flipped, (px, py))
            uv_boxes.append((px, py, px + sw, py + sh))

        # 6. Write UnityFS .bundle with official FlashTools multi-material SubMeshes
        _check_cancel()
        _report(
            {
                "stage": "build_bundle",
                "message": f"正在写入 {chosen_atlas}×{chosen_atlas} {tex_fmt_key.upper()} 矢量级模型包...",
                "percent": 88,
            }
        )

        with open(tpl_bundle, "rb") as f:
            env = UnityPy.load(f.read())

        default_file_id = 1
        default_normal_pid = -8829651964785685189
        for obj in env.objects:
            if obj.type.name == "MonoBehaviour":
                d = obj.read_typetree()
                if isinstance(d, dict) and "Sequences" in d:
                    for sq in d.get("Sequences") or []:
                        for fr in sq.get("Frames") or []:
                            if fr.get("Materials"):
                                m0 = fr["Materials"][0]
                                default_file_id = int(m0.get("m_FileID", 1))
                                default_normal_pid = int(m0.get("m_PathID", default_normal_pid))
                                break
                        else:
                            continue
                        break
                    break

        mat_refs = _load_full_material_refs(game_root, default_file_id, default_normal_pid)

        for obj in env.objects:
            t = obj.type.name
            if t == "Texture2D":
                tex = obj.read()
                tex.m_Name = f"swf_{stem}._Atlas_"
                tex.set_image(atlas_im, target_format=unity_fmt)
                tex.save()
            elif t == "Sprite":
                sp = obj.read_typetree()
                sp["m_Name"] = f"swf_{stem}._Atlas_"
                sp["m_Rect"] = {
                    "x": 0.0,
                    "y": 0.0,
                    "width": float(chosen_atlas),
                    "height": float(chosen_atlas),
                }
                obj.save_typetree(sp)
            elif t == "MonoBehaviour":
                d = obj.read_typetree()
                if isinstance(d, dict) and "Sequences" in d:
                    d["m_Name"] = f"swf_{stem}.pet"
                    d["Name"] = "pet"
                    d["FrameRate"] = float(fps)
                    new_seqs = []
                    for seq in seqs:
                        sn = seq["name"]
                        frs_list = resolved_seqs[sn]
                        n_frames = len(frs_list)
                        hit_set = set(hit_map.get(sn, []))
                        new_frames = []
                        for fi, qlist in enumerate(frs_list):
                            labels = []
                            if fi in hit_set:
                                labels.append("action_hit")
                            if fi == n_frames - 1:
                                labels.append("action_end")
                            if not qlist:
                                new_frames.append(
                                    {
                                        "Labels": labels,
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
                                continue

                            verts_out: List[Dict[str, float]] = []
                            uvs_out: List[int] = []
                            adds_out: List[int] = []
                            muls_out: List[int] = []
                            submeshes_out: List[Dict[str, int]] = []
                            mats_out: List[Dict[str, int]] = []

                            cur_mat_pid: Optional[int] = None
                            cur_mat_ref: Optional[Dict[str, int]] = None
                            cur_start_vert = 0
                            cur_idx_cnt = 0

                            for qi, qd in enumerate(qlist):
                                x0, y0, x1, y1 = uv_boxes[qd["tidx"]]
                                if unique_list[qd["tidx"]].get("solid_swatch") and (x1 - x0) >= 8 and (y1 - y0) >= 8:
                                    u0x, u0y, u1x, u1y = x0 + 3.0, y0 + 3.0, x1 - 3.0, y1 - 3.0
                                else:
                                    u0x, u0y, u1x, u1y = float(x0), float(y0), float(x1), float(y1)
                                uv0 = _pack_uv(u0x / chosen_atlas, 1.0 - (u1y / chosen_atlas))
                                uv1 = _pack_uv(u1x / chosen_atlas, 1.0 - (u0y / chosen_atlas))
                                verts_out.extend(qd["verts"])
                                uvs_out.extend((uv0, uv1))
                                muls_out.extend(qd["mul"])
                                adds_out.extend(qd["add"])

                                mref = _pick_material_ref(qd["blend"], qd["mask_depth"], mat_refs)
                                mpid = int(mref["m_PathID"])
                                if cur_mat_pid is None:
                                    cur_mat_pid = mpid
                                    cur_mat_ref = mref
                                    cur_start_vert = qi * 4
                                    cur_idx_cnt = 6
                                elif mpid == cur_mat_pid:
                                    cur_idx_cnt += 6
                                else:
                                    submeshes_out.append({"StartVertex": cur_start_vert, "IndexCount": cur_idx_cnt})
                                    mats_out.append(cur_mat_ref)  # type: ignore[arg-type]
                                    cur_mat_pid = mpid
                                    cur_mat_ref = mref
                                    cur_start_vert = qi * 4
                                    cur_idx_cnt = 6
                            if cur_mat_ref is not None and cur_idx_cnt > 0:
                                submeshes_out.append({"StartVertex": cur_start_vert, "IndexCount": cur_idx_cnt})
                                mats_out.append(cur_mat_ref)

                            new_frames.append(
                                {
                                    "Labels": labels,
                                    "MeshData": {
                                        "SubMeshes": submeshes_out,
                                        "Vertices": verts_out,
                                        "UVs": uvs_out,
                                        "AddColors": adds_out,
                                        "MulColors": muls_out,
                                    },
                                    "Materials": mats_out,
                                }
                            )
                        new_seqs.append({"Name": sn, "Frames": new_frames})
                    d["Sequences"] = new_seqs
                    obj.save_typetree(d)
                elif isinstance(d, dict) and "_sequence" in d and "_clip" in d:
                    d["_sequence"] = seqs[0]["name"]
                    d["_currentFrame"] = 0
                    obj.save_typetree(d)

        out_bytes = env.file.save(packer="lz4")
        ge.atomic_write_bytes(out_bundle_path, out_bytes)

    # 7. Post-assets: render crisp 200x200 head from standby frame 0 + optional sounds
    _report({"stage": "post_assets", "message": "正在生成 200×200 专属头像与元信息...", "percent": 96})
    saved_head = ""
    if export_head:
        head_png = render_bundle_head_200(out_bundle_path, game_root=game_root)
        if head_png:
            ge.atomic_write_bytes(head_out_path, head_png)
            saved_head = head_filename

    audio_files: List[str] = []
    audio_dir_rel = ""
    embedded_voices: Dict[str, Any] = {}
    has_embedded_appear_voice = False
    try:
        voices_dir_rel = f"{stem}_audio"
        voices_abs = os.path.join(out_dir, voices_dir_rel)
        embedded_voices = sfx.extract_swf_action_wavs(swf_path, voices_abs)
        if embedded_voices:
            audio_dir_rel = voices_dir_rel
            audio_files = sorted(os.path.basename(v["wav_path"]) for v in embedded_voices.values() if v.get("wav_path"))
            # Auto-inject `appear` voice natively into the compiled .bundle (PlayOnAwake AudioSource on root GO!)
            appear_v = embedded_voices.get("appear")
            if appear_v and appear_v.get("wav_path") and game_root and ge.normalize_game_root(game_root):
                try:
                    pcm, sr, ch, dur = sfx.decode_audio_file_to_pcm16(appear_v["wav_path"])
                    pcm, dur = sfx.trim_pcm16_silence(pcm, sr, ch)
                    out_bytes = sfx.inject_audiosource_into_bundle_bytes(
                        ge.normalize_game_root(game_root),
                        out_bytes,
                        pcm,
                        sr,
                        ch,
                        clip_name="seerskin_appear_voice",
                        volume=1.0,
                        battle_only_gate=True,
                    )
                    ge.atomic_write_bytes(out_bundle_path, out_bytes)
                    has_embedded_appear_voice = True
                    if log:
                        log(f"[SWF内置语音] 已将出场语音 appear ({dur:.2f}s) 原生注入 {os.path.basename(out_bundle_path)}")
                except Exception as exc:
                    if log:
                        log(f"[SWF内置语音] 出场语音注入跳过: {exc}")
            if log:
                act_desc = ", ".join(f"{k}({v['duration']:.2f}s)" for k, v in embedded_voices.items())
                log(f"[SWF内置语音] 已提取 {len(embedded_voices)} 条动作语音: {act_desc}")
    except Exception as exc:
        if log:
            log(f"[SWF内置语音] 音频解析跳过: {exc}")

    if not audio_files and export_sounds and info["sound_count"] > 0:
        audio_dir_rel = f"{stem}_audio"
        audio_abs = os.path.join(out_dir, audio_dir_rel)
        os.makedirs(audio_abs, exist_ok=True)
        subprocess.run(
            [ffdec, "-format", "sound:mp3_wav", "-export", "sound", audio_abs, swf_path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            creationflags=_WIN_NO_WINDOW,
            timeout=45,
        )
        audio_files = sorted(
            os.path.basename(p)
            for p in glob.glob(os.path.join(audio_abs, "*.*"))
            if os.path.basename(p) != "-1.wav" and os.path.getsize(p) > 0
        )

    dt = round(time.time() - t0, 2)
    meta = {
        "name": stem,
        "compile_mode": "vector_parts",
        "bundle_filename": os.path.basename(out_bundle_path),
        "source_swf": os.path.basename(swf_path),
        "fps": fps,
        "zoom": zoom,
        "scale_adjust": scale_adjust,
        "offset_x": offset_x,
        "offset_y": offset_y,
        "tex_format": tex_fmt_key,
        "atlas_size": chosen_atlas,
        "pack_scale": round(chosen_scale, 4),
        "total_frames": total_frames,
        "unique_frames": len(unique_list),
        "tile_count": len(unique_list),
        "max_quads_per_frame": max_quads_per_frame,
        "size_bytes": len(out_bytes),
        "sequences": [
            {
                "name": s["name"],
                "label": s["label"],
                "frame_count": len(resolved_seqs[s["name"]]),
                "hit_frames": hit_map.get(s["name"], []),
            }
            for s in seqs
        ],
        "head_filename": saved_head,
        "audio_dir": audio_dir_rel,
        "audio_files": audio_files,
        "embedded_voices": {
            k: {
                "action": v["action"],
                "duration": v["duration"],
                "trigger_frame": v["trigger_frame"],
                "wav_filename": os.path.basename(v["wav_path"]),
            }
            for k, v in embedded_voices.items()
        },
        "has_embedded_appear_voice": has_embedded_appear_voice,
        "source_pid": str(source_pid or align_official_pid or ""),
        "source_community_id": str(source_community_id or ""),
        "aligned_official_pid": aligned_pid,
        "widescreen_curtain": bool(widescreen_curtain),
        "elapsed_sec": dt,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    meta_path = os.path.join(out_dir, f"{stem}.meta.json")
    ge.atomic_write_json(meta_path, meta)
    if log:
        extra_msg = ""
        if solid_compressed_keys or curtain_expanded_quads:
            extra_msg = f", 压缩 {len(solid_compressed_keys)} 个纯色大矩形/宽屏外扩 {curtain_expanded_quads} 帧次"
        log(
            f"[SWF部件编译完成] {meta['bundle_filename']} ({len(out_bytes)//1024} KB, "
            f"{chosen_atlas}px scale={chosen_scale:.2f}, {len(unique_list)} 贴片, maxQuads={max_quads_per_frame}{extra_msg}, {dt}s)"
        )
    _report({"stage": "done", "message": "转换完成！", "percent": 100})
    return {
        **meta,
        "out_bundle_path": out_bundle_path,
        "head_path": head_out_path if saved_head else "",
        "out_dir": out_dir,
    }


def render_bundle_head_200(bundle_path: str, game_root: str = "") -> Optional[bytes]:
    """Render standby frame 0 from a compiled FTRuntime bundle and crop a crisp 200x200 head PNG."""
    import io

    pdata = ap.extract_bundle_animation_data(bundle_path, game_root=game_root)
    if not pdata.get("supported"):
        return None
    with open(bundle_path, "rb") as _bf:
        env = UnityPy.load(_bf.read())
    atlas = None
    for o in env.objects:
        if o.type.name == "Texture2D":
            atlas = o.read().image.convert("RGBA")
            break
    if atlas is None:
        return None
    seqs = pdata.get("sequences") or []
    if not seqs or not seqs[0].get("frames"):
        return None
    quads = seqs[0]["frames"][0]
    b0, b1, b2, b3 = pdata["bounds"]
    bw = max(0.5, b2 - b0)
    bh = max(0.5, b3 - b1)
    canvas_sz = 512
    scale = (canvas_sz * 0.82) / max(bw, bh)
    cx = (b0 + b2) * 0.5
    cy = (b1 + b3) * 0.5
    cam_x = canvas_sz * 0.5 - cx * scale
    cam_y = canvas_sz * 0.5 + cy * scale
    im = Image.new("RGBA", (canvas_sz, canvas_sz), (0, 0, 0, 0))
    for q in quads:
        v0x, v0y, v1x, v1y, v3x, v3y, sx, sy, sw, sh, alpha, blend = q[:12]
        if blend in ("mask_incr", "mask_decr") or alpha <= 0.004:
            continue
        x0 = min(sx, sx + sw)
        y0 = min(sy, sy + sh)
        x1 = max(sx, sx + sw)
        y1 = max(sy, sy + sh)
        ix0 = max(0, int(math.floor(x0)))
        iy0 = max(0, int(math.floor(y0)))
        ix1 = min(atlas.width, int(math.ceil(x1)))
        iy1 = min(atlas.height, int(math.ceil(y1)))
        if ix1 <= ix0 or iy1 <= iy0:
            continue
        tile = atlas.crop((ix0, iy0, ix1, iy1))
        if sw < 0:
            tile = tile.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        if sh < 0:
            tile = tile.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        if alpha < 0.996:
            r, g, b, a = tile.split()
            a = a.point(lambda v: int(round(v * alpha)))
            tile = Image.merge("RGBA", (r, g, b, a))
        rw, rh = abs(sw), abs(sh)
        if rw < 0.5 or rh < 0.5:
            continue
        a_m = (v1x - v0x) / sw * scale
        b_m = -(v1y - v0y) / sw * scale
        c_m = (v0x - v3x) / sh * scale
        d_m = -(v0y - v3y) / sh * scale
        e_m = v3x * scale + cam_x
        f_m = -v3y * scale + cam_y
        if sw < 0:
            e_m += a_m * sw
            f_m += b_m * sw
        if sh < 0:
            e_m += c_m * sh
            f_m += d_m * sh
        xs = [e_m, e_m + a_m * rw, e_m + c_m * rh, e_m + a_m * rw + c_m * rh]
        ys = [f_m, f_m + b_m * rw, f_m + d_m * rh, f_m + b_m * rw + d_m * rh]
        ox0 = max(0, int(math.floor(min(xs))) - 1)
        oy0 = max(0, int(math.floor(min(ys))) - 1)
        ox1 = min(canvas_sz, int(math.ceil(max(xs))) + 1)
        oy1 = min(canvas_sz, int(math.ceil(max(ys))) + 1)
        if ox1 <= ox0 or oy1 <= oy0:
            continue
        inv = _invert_affine_2d((a_m, b_m, c_m, d_m, e_m - ox0, f_m - oy0))
        if inv is None:
            continue
        patch = tile.transform((ox1 - ox0, oy1 - oy0), Image.Transform.AFFINE, inv, resample=Image.Resampling.BICUBIC)
        if blend and blend != "normal":
            ap._composite_blend(im, patch, ox0, oy0, blend)
        else:
            sub = im.crop((ox0, oy0, ox1, oy1))
            im.paste(Image.alpha_composite(sub, patch), (ox0, oy0))
    head = swfc._smart_crop_head_200(im)
    buf = io.BytesIO()
    head.save(buf, format="PNG")
    return buf.getvalue()
