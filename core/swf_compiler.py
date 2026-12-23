"""Flash .swf to UnityFS FTRuntime .bundle compiler and library manager."""

from __future__ import annotations

from datetime import datetime
import glob
import hashlib
import json
import lzma
import os
import re
import shutil
import string
import struct
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
import urllib.error
import urllib.request
import zlib

from PIL import Image
import UnityPy
from UnityPy.enums import TextureFormat

from . import game_env as ge
from . import skill_fx_studio as sfx
from . import yoo_manifest as ym


class SwfCompilerError(RuntimeError):
    """Domain error raised during Flash .swf inspection or compilation."""


PET_PKG = "PetAnimPackage"

OFFICIAL_FLASH_SWF_URLS: Tuple[str, ...] = (
    "https://seer.61.com/resource/fightResource/pet/swf/{pid}.swf",
    "http://seer.61.com/resource/fightResource/pet/swf/{pid}.swf",
)

SEQ_LABELS: Dict[str, str] = {
    "standby": "待机",
    "attack": "物攻",
    "sa": "特攻",
    "cp": "属性",
    "hited": "受击",
    "appear": "登场",
    "transform": "变形",
    "transform1": "变形 1",
    "transform2": "变形 2",
    "win": "胜利",
    "dead": "阵亡",
}

SEQ_ORDER: List[str] = [
    "standby",
    "attack",
    "sa",
    "cp",
    "hited",
    "appear",
    "transform",
    "transform1",
    "transform2",
    "win",
    "dead",
]

SEQ_ALIASES: Dict[str, str] = {
    "standby": "standby",
    "idle": "standby",
    "await": "standby",
    "wait": "standby",
    "待机": "standby",
    "attack": "attack",
    "phy": "attack",
    "phys": "attack",
    "物攻": "attack",
    "攻击": "attack",
    "sa": "sa",
    "spec": "sa",
    "skill": "sa",
    "特攻": "sa",
    "必杀": "sa",
    "cp": "cp",
    "attr": "cp",
    "buff": "cp",
    "属性": "cp",
    "hited": "hited",
    "hit": "hited",
    "hurt": "hited",
    "受击": "hited",
    "受伤": "hited",
    "appear": "appear",
    "enter": "appear",
    "出场": "appear",
    "登场": "appear",
    "transform": "transform",
    "变形": "transform",
    "transform1": "transform1",
    "transform2": "transform2",
    "win": "win",
    "胜利": "win",
    "dead": "dead",
    "阵亡": "dead",
}

_WIN_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


# ---------------------------------------------------------------------------
# Paths & FFDec discovery
# ---------------------------------------------------------------------------
def swf_custom_dir(data_root: str) -> str:
    return os.path.join(data_root, "exports", "swf_custom")


def swf_official_cache_dir(data_root: str) -> str:
    return os.path.join(data_root, "exports", "swf_official_cache")


def normalize_official_swf_pid(raw_pid: str, is_skin: bool = False) -> str:
    """Normalize user pet/skin ID into official Flash SWF ID (skins < 1_000_000 map to 1400000 + id)."""
    s = str(raw_pid or "").strip().lstrip("#").strip()
    if not s.isdigit():
        raise SwfCompilerError(f"请输入纯数字精灵或皮肤序号：{raw_pid!r}")
    num = int(s)
    if num <= 0:
        raise SwfCompilerError(f"序号必须大于 0：{raw_pid!r}")
    if is_skin and num < 1_000_000:
        num = 1_400_000 + num
    return str(num)


def _fetch_swf_bytes_bypass_first(url: str, timeout: int = 25) -> bytes:
    """Fetch SWF bytes from domestic 61.com CDN bypassing local proxy first, then proxy fallback."""
    proxy_modes = (
        urllib.request.build_opener(urllib.request.ProxyHandler({})),
        urllib.request.build_opener(),
    )
    last_err: Optional[Exception] = None
    for idx, opener in enumerate(proxy_modes):
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with opener.open(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise
            last_err = e
        except Exception as e:
            last_err = e
        if idx == 0:
            continue
    if last_err is not None:
        raise last_err
    raise SwfCompilerError(f"下载失败：{url}")


def download_official_swf(
    pid: str,
    data_root: str,
    *,
    is_skin: bool = False,
    force: bool = False,
    timeout: int = 25,
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Download an official Flash-client .swf from seer.61.com into swf_official_cache."""
    norm_pid = normalize_official_swf_pid(pid, is_skin=is_skin)
    cache_dir = swf_official_cache_dir(data_root)
    os.makedirs(cache_dir, exist_ok=True)
    cache_path = os.path.join(cache_dir, f"{norm_pid}.swf")
    primary_url = OFFICIAL_FLASH_SWF_URLS[0].format(pid=norm_pid)

    if not force and os.path.isfile(cache_path):
        try:
            with open(cache_path, "rb") as f:
                hdr = f.read(3)
            if hdr in (b"FWS", b"CWS", b"ZWS") and os.path.getsize(cache_path) >= 12:
                return {
                    "pid": norm_pid,
                    "swf_path": cache_path,
                    "size_bytes": int(os.path.getsize(cache_path)),
                    "cached": True,
                    "url": primary_url,
                }
        except OSError:
            pass

    last_err: Optional[Exception] = None
    saw_404 = False
    for tmpl in OFFICIAL_FLASH_SWF_URLS:
        url = tmpl.format(pid=norm_pid)
        try:
            data = _fetch_swf_bytes_bypass_first(url, timeout=timeout)
            if len(data) < 12 or data[:3] not in (b"FWS", b"CWS", b"ZWS"):
                raise SwfCompilerError(f"官服 #{norm_pid} 返回内容不是有效 SWF 文件")
            ge.atomic_write_bytes(cache_path, data)
            if log:
                log(f"[官服F端拉取] 已下载 #{norm_pid}.swf ({len(data)//1024} KB)")
            return {
                "pid": norm_pid,
                "swf_path": cache_path,
                "size_bytes": len(data),
                "cached": False,
                "url": url,
            }
        except urllib.error.HTTPError as e:
            if e.code == 404:
                saw_404 = True
                continue
            last_err = e
        except Exception as e:
            last_err = e

    if saw_404 and last_err is None:
        raise SwfCompilerError(
            f"官服 F 端未找到 #{norm_pid}.swf（可能为纯配置表项或仅存在新版 Spine 资源）"
        )
    raise SwfCompilerError(f"官服 F 端下载 #{norm_pid}.swf 失败：{last_err or 'HTTP 404'}")


def _app_base_dir() -> str:
    import sys

    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def validate_ffdec_cli(raw_path: str) -> Tuple[bool, str]:
    """Validate a user/config path and resolve companion ffdec-cli.exe if ffdec.exe or a folder was given."""
    p = str(raw_path or "").strip().strip('"')
    if not p:
        return False, ""
    p = os.path.abspath(p)
    if os.path.isdir(p):
        for nm in ("ffdec-cli.exe", "ffdec.bat", "ffdec-cli", "ffdec.sh"):
            cand = os.path.join(p, nm)
            if os.path.isfile(cand):
                return True, cand
        return False, p
    if not os.path.isfile(p):
        return False, p
    bn = os.path.basename(p).lower()
    if bn == "ffdec.exe":
        cli_cand = os.path.join(os.path.dirname(p), "ffdec-cli.exe")
        if os.path.isfile(cli_cand):
            return True, cli_cand
        bat_cand = os.path.join(os.path.dirname(p), "ffdec.bat")
        if os.path.isfile(bat_cand):
            return True, bat_cand
    return True, p


def find_ffdec_cli(configured_path: str = "", data_root: str = "") -> Optional[str]:
    """Locate JPEXS FFDec CLI executable across configured path, env, PATH and common folders."""
    cands: List[str] = []
    if configured_path:
        cands.append(configured_path)
    for env_k in ("FFDEC_CLI", "FFDEC_HOME"):
        ev = os.environ.get(env_k, "").strip()
        if ev:
            cands.append(ev)
    for exe_nm in ("ffdec-cli", "ffdec-cli.exe", "ffdec"):
        w = shutil.which(exe_nm)
        if w:
            cands.append(w)

    base_app = _app_base_dir()
    if data_root:
        cands.append(os.path.join(data_root, "tools", "ffdec", "ffdec-cli.exe"))
        cands.append(os.path.join(data_root, "tools", "ffdec", "ffdec.bat"))
    cands.append(os.path.join(base_app, "tools", "ffdec", "ffdec-cli.exe"))
    cands.append(os.path.join(base_app, "tools", "ffdec", "ffdec.bat"))

    if os.name == "nt":
        for drv in "CDEFGHIJ":
            if os.path.exists(f"{drv}:\\"):
                cands.extend(
                    [
                        f"{drv}:\\Seer\\FFDec\\ffdec-cli.exe",
                        f"{drv}:\\FFDec\\ffdec-cli.exe",
                        f"{drv}:\\Program Files\\FFDec\\ffdec-cli.exe",
                        f"{drv}:\\Program Files (x86)\\FFDec\\ffdec-cli.exe",
                    ]
                )
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            cands.append(os.path.join(local_app, "FFDec", "ffdec-cli.exe"))
        prog_files = os.environ.get("ProgramFiles", "")
        prog_x86 = os.environ.get("ProgramFiles(x86)", "")
        if prog_files:
            cands.append(os.path.join(prog_files, "FFDec", "ffdec-cli.exe"))
        if prog_x86:
            cands.append(os.path.join(prog_x86, "FFDec", "ffdec-cli.exe"))

    seen = set()
    for c in cands:
        if not c:
            continue
        ok, norm = validate_ffdec_cli(c)
        key = norm.lower()
        if key in seen:
            continue
        seen.add(key)
        if ok:
            return norm
    return None


def _safe_filename_stem(name: str) -> str:
    raw = str(name or "").strip()
    bad = '<>:"/\\|?*\x00'
    cleaned = "".join("_" if (ch in bad or ord(ch) < 32) else ch for ch in raw).strip(" .")
    return cleaned or f"swf_custom_{int(time.time())}"


# ---------------------------------------------------------------------------
# Pure-Python SWF binary reader & structural inspection
# ---------------------------------------------------------------------------
def _read_swf_raw(swf_path: str) -> Tuple[str, int, float, int, List[Tuple[int, bytes]]]:
    with open(swf_path, "rb") as f:
        raw = f.read()
    if len(raw) < 12:
        raise SwfCompilerError("文件过小，不是有效的 SWF 文件")
    sig = raw[:3].decode("ascii", errors="replace")
    ver = int(raw[3])
    flen = struct.unpack_from("<I", raw, 4)[0]
    if sig == "FWS":
        body = raw[8:]
    elif sig == "CWS":
        body = zlib.decompress(raw[8:])
    elif sig == "ZWS":
        if len(raw) < 17:
            raise SwfCompilerError("ZWS 头部损坏")
        props = raw[12:17]
        body = lzma.decompress(props + struct.pack("<Q", max(0, flen - 8)) + raw[17:])
    else:
        raise SwfCompilerError(f"不支持的文件头标识：{sig}（请确认选择的是 Flash .swf 文件）")

    nbits = body[0] >> 3
    rect_bits = 5 + nbits * 4
    rect_bytes = (rect_bits + 7) // 8
    if rect_bytes + 4 > len(body):
        raise SwfCompilerError("SWF RECT 头部损坏")
    fps_fixed, frame_count = struct.unpack_from("<HH", body, rect_bytes)
    fps = round(fps_fixed / 256.0, 3) if fps_fixed else 24.0
    pos = rect_bytes + 4
    tags: List[Tuple[int, bytes]] = []
    blen = len(body)
    while pos + 2 <= blen:
        t = struct.unpack_from("<H", body, pos)[0]
        pos += 2
        tid = t >> 6
        tlen = t & 0x3F
        if tlen == 0x3F:
            if pos + 4 > blen:
                break
            tlen = struct.unpack_from("<I", body, pos)[0]
            pos += 4
        data = body[pos : pos + tlen]
        pos += tlen
        tags.append((tid, data))
        if tid == 0:
            break
    return sig, ver, fps, frame_count, tags


def _parse_sprite_tag(data: bytes) -> Tuple[int, int, List[Dict[str, Any]], int]:
    """Return (cid, frame_count, frames, filter_place_count)."""
    if len(data) < 4:
        return 0, 0, [], 0
    cid, fcount = struct.unpack_from("<HH", data, 0)
    pos = 4
    dlen = len(data)
    frames: List[Dict[str, Any]] = []
    cur_labels: List[str] = []
    cur_places: List[Tuple[int, int]] = []
    cur_sounds: List[int] = []
    filter_hits = 0

    while pos + 2 <= dlen:
        t = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        tid = t >> 6
        tlen = t & 0x3F
        if tlen == 0x3F:
            if pos + 4 > dlen:
                break
            tlen = struct.unpack_from("<I", data, pos)[0]
            pos += 4
        td = data[pos : pos + tlen]
        pos += tlen
        if tid == 0:
            break
        elif tid == 43:  # FrameLabel
            nul = td.find(b"\x00")
            lbl_b = td[:nul] if nul >= 0 else td
            lbl = lbl_b.decode("utf-8", errors="replace").strip()
            if lbl:
                cur_labels.append(lbl)
        elif tid == 26 and len(td) >= 3:  # PlaceObject2
            if td[0] & 0x02 and len(td) >= 5:
                depth = struct.unpack_from("<H", td, 1)[0]
                char_id = struct.unpack_from("<H", td, 3)[0]
                cur_places.append((depth, char_id))
        elif tid == 70 and len(td) >= 4:  # PlaceObject3
            flags1 = td[0]
            flags2 = td[1]
            if flags2 & 0x01:  # SpriteHasFilterList
                filter_hits += 1
            if flags1 & 0x02 and len(td) >= 6:
                depth = struct.unpack_from("<H", td, 2)[0]
                char_id = struct.unpack_from("<H", td, 4)[0]
                cur_places.append((depth, char_id))
        elif tid == 15 and len(td) >= 2:  # StartSound
            cur_sounds.append(int(struct.unpack_from("<H", td, 0)[0]))
        elif tid == 1:  # ShowFrame
            frames.append(
                {
                    "labels": cur_labels,
                    "places": cur_places,
                    "sounds": cur_sounds,
                }
            )
            cur_labels = []
            cur_places = []
            cur_sounds = []
    return int(cid), int(fcount), frames, filter_hits


def _canon_seq_name(label: str) -> str:
    low = str(label or "").strip().lower()
    if low in SEQ_ALIASES:
        return SEQ_ALIASES[low]
    return low


def _seq_sort_key(item: Dict[str, Any]) -> Tuple[int, str]:
    nm = item.get("name", "")
    try:
        idx = SEQ_ORDER.index(nm)
    except ValueError:
        idx = 100
    return (idx, nm)


def _count_placed_sprite_occurrences(
    frames: List[Dict[str, Any]],
    sprites: Dict[int, Tuple[int, List[Dict[str, Any]]]],
    target_cid: int,
) -> List[int]:
    """Return 0-based frame indices inside a sequence sprite where target_cid is placed."""
    hits: List[int] = []
    for fi, fr in enumerate(frames):
        for _, pcid in fr.get("places", []):
            if pcid == target_cid:
                hits.append(fi)
                break
            if pcid in sprites:
                _, sub_frs = sprites[pcid]
                if any(sub_cid == target_cid for sfr in sub_frs[:2] for _, sub_cid in sfr.get("places", [])):
                    hits.append(fi)
                    break
    return hits


def _unwrap_seq_sprite(
    cid: int,
    sprites: Dict[int, Tuple[int, List[Dict[str, Any]]]],
) -> int:
    """If a sprite is a 1-frame wrapper around a single child Timeline sprite, unwrap it."""
    seen = set()
    cur = cid
    while cur in sprites and cur not in seen:
        seen.add(cur)
        fc, frs = sprites[cur]
        if fc == 1 and len(frs) == 1:
            child_sprites = [pcid for _, pcid in frs[0].get("places", []) if pcid in sprites]
            if len(child_sprites) == 1:
                cur = child_sprites[0]
                continue
        break
    return cur


def parse_as_scripts_dir(
    script_dir: str,
    sequences: List[Dict[str, Any]],
    symbols: Optional[Dict[int, str]] = None,
) -> Tuple[Dict[str, List[int]], set[int]]:
    """Parse FFDec exported AS3 scripts (Pass 1 direct cid/symbol + Pass 2 anonymous Timeline_N fallback)."""
    hit_map: Dict[str, List[int]] = {}
    stop_cids: set[int] = set()

    cid_to_seq: Dict[int, Dict[str, Any]] = {}
    sym_to_seq: Dict[str, Dict[str, Any]] = {}
    for s in sequences:
        if s.get("cid"):
            cid_to_seq[int(s["cid"])] = s
        if s.get("raw_cid"):
            cid_to_seq[int(s["raw_cid"])] = s
        sn = str(s.get("symbol_name") or "").strip()
        if sn:
            sym_to_seq[sn] = s
            sym_to_seq[sn.split(".")[-1]] = s

    sym_to_cid: Dict[str, int] = {}
    for cid, sn in (symbols or {}).items():
        if sn:
            sym_to_cid[sn] = int(cid)
            sym_to_cid[sn.split(".")[-1]] = int(cid)

    unmatched_hit_scripts: List[Tuple[int, List[int]]] = []

    for fp in glob.glob(os.path.join(script_dir, "**", "*.as"), recursive=True):
        with open(fp, "rb") as f:
            txt = f.read().decode("utf-8", errors="replace")

        m_cls = re.search(r"\bclass\s+([A-Za-z0-9_$.]+)", txt)
        m_pkg = re.search(r"^\s*package\s+([A-Za-z0-9_.]+)", txt, re.MULTILINE)
        full_cls = ""
        cls_nm = ""
        if m_cls:
            cls_nm = m_cls.group(1)
            full_cls = f"{m_pkg.group(1)}.{cls_nm}" if m_pkg else cls_nm

        sp_cid: Optional[int] = None
        m_sym = re.search(r'symbol\s*=\s*"symbol(\d+)"', txt, re.IGNORECASE)
        if m_sym:
            sp_cid = int(m_sym.group(1))
        elif cls_nm:
            sp_cid = sym_to_cid.get(full_cls) or sym_to_cid.get(cls_nm)

        if sp_cid is not None and re.search(r"\bstop\s*\(\s*\)", txt):
            stop_cids.add(sp_cid)

        if "addframescript" not in txt.lower():
            continue

        m_afs = re.search(r"addFrameScript\s*\(([^)]+)\)", txt)
        if not m_afs:
            continue
        args = [x.strip() for x in m_afs.group(1).split(",") if x.strip()]
        fn_to_frames: Dict[str, List[int]] = {}
        all_afs_frames: List[int] = []
        for i in range(0, len(args) - 1, 2):
            try:
                fr_idx = int(args[i])
            except ValueError:
                continue
            all_afs_frames.append(fr_idx)
            fn_nm = args[i + 1].split(".")[-1].strip()
            fn_to_frames.setdefault(fn_nm, []).append(fr_idx)

        raw_hits: List[int] = []
        for fn_nm, f_indices in fn_to_frames.items():
            pat = re.compile(
                rf"function\s+{re.escape(fn_nm)}\s*\([^)]*\)[^{{]*\{{(.*?)\}}",
                re.DOTALL,
            )
            m_body = pat.search(txt)
            if not m_body:
                continue
            body = m_body.group(1)
            if re.search(r"\bhit\s*=\s*1\b|dispatchevent\s*\([^)]*hit", body, re.IGNORECASE):
                for fi in f_indices:
                    if fi >= 0 and fi not in raw_hits:
                        raw_hits.append(fi)
        if not raw_hits:
            continue

        matched_seq: Optional[Dict[str, Any]] = cid_to_seq.get(sp_cid) if sp_cid is not None else None
        if matched_seq is None and cls_nm:
            matched_seq = sym_to_seq.get(full_cls) or sym_to_seq.get(cls_nm)

        if matched_seq is not None:
            max_f = int(matched_seq.get("frame_count") or 0)
            valid_hits = sorted(fi for fi in raw_hits if 0 <= fi < max_f)
            if valid_hits:
                hit_map[matched_seq["name"]] = valid_hits
        else:
            max_fn_num = max(
                [int(n) for n in re.findall(r"function\s+frame(\d+)\b", txt)] or [0]
            )
            max_afs_f = max([fi + 1 for fi in all_afs_frames] or [0])
            script_max_f = max(max_fn_num, max_afs_f)
            if script_max_f > 0:
                unmatched_hit_scripts.append((script_max_f, sorted(raw_hits)))

    # Pass 2: Match anonymous timeline classes (e.g. _5357_fla\Timeline_2.as) uniquely by frame_count
    if unmatched_hit_scripts:
        for tol in (0, 1):
            for script_max_f, raw_hits in unmatched_hit_scripts:
                cands = [
                    s
                    for s in sequences
                    if s["name"] != "standby"
                    and s["name"] not in hit_map
                    and abs(int(s.get("frame_count") or 0) - script_max_f) <= tol
                ]
                if len(cands) == 1:
                    s = cands[0]
                    max_f = int(s.get("frame_count") or 0)
                    valid_hits = sorted(fi for fi in raw_hits if 0 <= fi < max_f)
                    if valid_hits:
                        hit_map[s["name"]] = valid_hits

    return hit_map, stop_cids


def _extract_hit_frames_via_ffdec(
    swf_path: str,
    sequences: List[Dict[str, Any]],
    ffdec_cli: str,
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, List[int]]:
    """Use FFDec script export (<2s) to locate exact AS3 `this.hit = 1` frames per sequence."""
    if not ffdec_cli or not os.path.isfile(ffdec_cli):
        return {}
    with tempfile.TemporaryDirectory(prefix="swf_as_") as td:
        cmd = [ffdec_cli, "-export", "script", td, swf_path]
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=_WIN_NO_WINDOW,
            timeout=45,
        )
        if proc.returncode != 0 and log:
            err_txt = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
            if err_txt:
                log(f"[SWF脚本提示] FFDec 返回 {proc.returncode}：{err_txt[:160]}")
        hit_map, _ = parse_as_scripts_dir(td, sequences)
        return hit_map


def inspect_swf(
    swf_path: str,
    ffdec_cli: Optional[str] = None,
    parse_scripts: bool = False,
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Inspect a Flash .swf and extract action sequences, anchors, sounds & optional AS3 hit frames."""
    if not swf_path or not os.path.isfile(swf_path):
        raise SwfCompilerError(f"SWF 文件不存在：{swf_path}")

    sig, ver, fps, main_fc, tags = _read_swf_raw(swf_path)
    sprites: Dict[int, Tuple[int, List[Dict[str, Any]]]] = {}
    symbols: Dict[int, str] = {}
    sounds: List[Dict[str, Any]] = []
    main_frames: List[Dict[str, Any]] = []
    cur_l: List[str] = []
    cur_p: List[Tuple[int, int]] = []
    total_filter_hits = 0
    shape_count = 0
    morph_count = 0
    bitmap_count = 0

    for tid, td in tags:
        if tid in (2, 22, 32, 83):
            shape_count += 1
        elif tid in (46, 84):
            morph_count += 1
        elif tid in (6, 20, 21, 35, 36, 90):
            bitmap_count += 1
        if tid == 39:
            cid, sfc, sfr, fhits = _parse_sprite_tag(td)
            if cid:
                sprites[cid] = (sfc, sfr)
            total_filter_hits += fhits
        elif tid == 76 and len(td) >= 2:
            cnt = struct.unpack_from("<H", td, 0)[0]
            pos = 2
            for _ in range(cnt):
                if pos + 2 > len(td):
                    break
                cid = struct.unpack_from("<H", td, pos)[0]
                pos += 2
                nul = td.find(b"\x00", pos)
                if nul < 0:
                    break
                nm = td[pos:nul].decode("utf-8", errors="replace").strip()
                pos = nul + 1
                symbols[cid] = nm
        elif tid == 14 and len(td) >= 7:
            sid = int(struct.unpack_from("<H", td, 0)[0])
            flags = td[2]
            fmt_id = (flags >> 4) & 0x0F
            sample_cnt = int(struct.unpack_from("<I", td, 3)[0])
            sounds.append({"cid": sid, "format_id": fmt_id, "samples": sample_cnt, "bytes": len(td)})
        elif tid == 43:
            nul = td.find(b"\x00")
            lbl = (td[:nul] if nul >= 0 else td).decode("utf-8", errors="replace").strip()
            if lbl:
                cur_l.append(lbl)
        elif tid == 26 and len(td) >= 5 and (td[0] & 0x02):
            cur_p.append((struct.unpack_from("<H", td, 1)[0], struct.unpack_from("<H", td, 3)[0]))
        elif tid == 70 and len(td) >= 6 and (td[0] & 0x02):
            if td[1] & 0x01:
                total_filter_hits += 1
            cur_p.append((struct.unpack_from("<H", td, 2)[0], struct.unpack_from("<H", td, 4)[0]))
        elif tid == 1:
            main_frames.append({"labels": cur_l, "places": cur_p})
            cur_l, cur_p = [], []

    # Locate controller sprite (`pet` symbol first, then any sprite whose FrameLabels match >= 2 standard actions)
    pet_cid: Optional[int] = None
    for cid, nm in symbols.items():
        low = nm.lower()
        if cid in sprites and (low == "pet" or low.endswith(".pet")):
            pet_cid = cid
            break

    ctrl_frames: List[Dict[str, Any]] = []
    if pet_cid is not None:
        ctrl_frames = sprites[pet_cid][1]
    else:
        best_score = 0
        for cid, (_fc, frs) in sprites.items():
            matched_labels = {
                _canon_seq_name(lb)
                for fr in frs
                for lb in fr.get("labels", [])
                if _canon_seq_name(lb) in SEQ_LABELS
            }
            if len(matched_labels) > best_score:
                best_score = len(matched_labels)
                pet_cid = cid
                ctrl_frames = frs
        if pet_cid is None or best_score < 2:
            ctrl_frames = main_frames

    # Collect raw labeled action sprites from controller timeline
    seq_by_name: Dict[str, Dict[str, Any]] = {}
    for fi, fr in enumerate(ctrl_frames):
        labels = fr.get("labels") or []
        if not labels:
            continue
        places = fr.get("places") or []
        sprite_places = [pcid for _, pcid in places if pcid in sprites]
        if not sprite_places:
            continue
        raw_lbl = labels[0]
        seq_name = _canon_seq_name(raw_lbl)
        raw_cid = sprite_places[0]
        target_cid = _unwrap_seq_sprite(raw_cid, sprites)
        if target_cid not in sprites:
            continue
        sfc, sfr = sprites[target_cid]
        if seq_name not in seq_by_name:
            seq_by_name[seq_name] = {
                "name": seq_name,
                "raw_label": raw_lbl,
                "label": SEQ_LABELS.get(seq_name, seq_name),
                "cid": target_cid,
                "raw_cid": raw_cid,
                "frame_count": max(sfc, len(sfr)),
                "symbol_name": symbols.get(target_cid, "") or symbols.get(raw_cid, ""),
                "anchor_frame": 0,
                "hit_frames": [],
                "is_standby_ref": seq_name == "standby",
            }

    # Fallback: if no `pet` labels found, promote top multi-frame named symbol sprites
    if not seq_by_name:
        for cid, nm in symbols.items():
            if cid in sprites and sprites[cid][0] > 1:
                canon = _canon_seq_name(nm.split(".")[-1])
                if canon not in seq_by_name:
                    seq_by_name[canon] = {
                        "name": canon,
                        "raw_label": nm,
                        "label": SEQ_LABELS.get(canon, nm),
                        "cid": cid,
                        "frame_count": sprites[cid][0],
                        "symbol_name": nm,
                        "anchor_frame": 0,
                        "hit_frames": [],
                        "is_standby_ref": canon == "standby",
                    }

    if not seq_by_name:
        raise SwfCompilerError("未在 SWF 中识别到任何可导出的动作时间轴 Sprite")

    # Auto-detect shared `standby` sprite when controller only holds attack/sa/cp/hited/appear
    standby_cid: Optional[int] = seq_by_name["standby"]["cid"] if "standby" in seq_by_name else None
    if standby_cid is None:
        freq: Dict[int, int] = {}
        for s in seq_by_name.values():
            cid = s["cid"]
            _, frs = sprites[cid]
            if not frs:
                continue
            cand_frames = [frs[0]] if s["name"] != "appear" else [frs[-1], frs[0]]
            for cfr in cand_frames:
                for _, pcid in cfr.get("places", []):
                    if pcid in sprites:
                        freq[pcid] = freq.get(pcid, 0) + 1
        if freq:
            standby_cid = max(freq.items(), key=lambda kv: (kv[1], sprites[kv[0]][0]))[0]
            sfc, sfr = sprites[standby_cid]
            seq_by_name["standby"] = {
                "name": "standby",
                "raw_label": "standby(auto)",
                "label": SEQ_LABELS["standby"],
                "cid": standby_cid,
                "frame_count": max(sfc, len(sfr)),
                "symbol_name": symbols.get(standby_cid, ""),
                "anchor_frame": 0,
                "hit_frames": [],
                "is_standby_ref": True,
            }

    # Resolve anchor_frame for every sequence relative to standby_cid
    for s in seq_by_name.values():
        if s["name"] == "standby" or standby_cid is None:
            s["anchor_frame"] = 0
            continue
        _, frs = sprites[s["cid"]]
        hits = _count_placed_sprite_occurrences(frs, sprites, standby_cid)
        if not hits:
            s["anchor_frame"] = 0
        elif s["name"] == "appear" and (len(frs) - 1) in hits:
            s["anchor_frame"] = -1
        elif 0 in hits:
            s["anchor_frame"] = 0
        elif hits[-1] == len(frs) - 1:
            s["anchor_frame"] = -1
        else:
            s["anchor_frame"] = int(hits[0])

    sequences = sorted(seq_by_name.values(), key=_seq_sort_key)

    hit_source = "none"
    if parse_scripts and ffdec_cli and os.path.isfile(ffdec_cli):
        as_hits = _extract_hit_frames_via_ffdec(swf_path, sequences, ffdec_cli, log=log)
        for s in sequences:
            nm = s["name"]
            if nm in as_hits:
                s["hit_frames"] = as_hits[nm]
                hit_source = "as3"
            elif nm in ("attack", "sa", "cp") and s["frame_count"] >= 4:
                s["hit_frames"] = [int(round(s["frame_count"] * 0.55))]

    total_frames = sum(int(s["frame_count"]) for s in sequences)
    default_name = _safe_filename_stem(os.path.splitext(os.path.basename(swf_path))[0])
    swf_size_bytes = int(os.path.getsize(swf_path))
    is_bitmap_heavy = bool(
        bitmap_count > 0
        and (swf_size_bytes >= 5 * 1024 * 1024 or bitmap_count >= max(10, shape_count // 2))
    )
    if is_bitmap_heavy:
        remaster_hint = (
            f"检测到内含 {bitmap_count} 张位图且体积 {swf_size_bytes/1048576:.1f} MB，"
            "属于后期位图反压 SWF（非纯矢量），建议直接使用 Unity 原生包。"
        )
    else:
        remaster_hint = (
            f"纯矢量特征良好（{shape_count} 矢量曲线 / {morph_count} 变形 / {bitmap_count} 位图），"
            "非常适合 2.0x 8K 矢量高清重制！"
        )

    filter_warning = ""
    if total_filter_hits > 300:
        filter_warning = (
            f"检测到 {total_filter_hits} 处 Flash 发光/模糊滤镜（部件超清引擎下可快速本地合成，推荐优先使用部件引擎）"
        )

    return {
        "swf_path": os.path.abspath(swf_path),
        "filename": os.path.basename(swf_path),
        "default_name": default_name,
        "sig": sig,
        "swf_version": ver,
        "fps": fps,
        "main_frames": main_fc,
        "pet_cid": pet_cid,
        "standby_cid": standby_cid,
        "sequences": sequences,
        "total_frames": total_frames,
        "sound_count": len(sounds),
        "sounds": sounds,
        "filter_hits": total_filter_hits,
        "filter_warning": filter_warning,
        "hit_source": hit_source,
        "shape_count": shape_count,
        "morph_count": morph_count,
        "bitmap_count": bitmap_count,
        "swf_size_bytes": swf_size_bytes,
        "is_bitmap_heavy": is_bitmap_heavy,
        "remaster_hint": remaster_hint,
    }


# ---------------------------------------------------------------------------
# Template shell locator + Geometry / Atlas / UnityFS Compiler
# ---------------------------------------------------------------------------
def find_template_ppets_bundle(game_root: str) -> str:
    """Find the smallest locally cached valid FTRuntime ppets_*.bundle to serve as 14-object shell."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise SwfCompilerError("游戏目录无效，无法定位基础模型模板")
    _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
    _, pet_cdir = ym.package_dirs(norm, PET_PKG)

    cands: List[Tuple[int, str]] = []
    for b in pet_m.bundles:
        bn = b.name.lower()
        if not (bn.startswith("ppets_") or bn.endswith(".bundle") and "ppets_" in bn):
            continue
        _, dp, _ = ym.bundle_cache_paths(pet_cdir, b.fhash)
        if os.path.isfile(dp):
            sz = os.path.getsize(dp)
            if sz >= 8192:
                cands.append((sz, dp))
    cands.sort(key=lambda x: x[0])

    for _sz, dp in cands[:40]:
        try:
            with open(dp, "rb") as f:
                env = UnityPy.load(f.read())
            has_tex = False
            has_sp = False
            has_clip = False
            for obj in env.objects:
                t = obj.type.name
                if t == "Texture2D":
                    has_tex = True
                elif t == "Sprite":
                    has_sp = True
                elif t == "MonoBehaviour":
                    d = obj.read_typetree()
                    if isinstance(d, dict) and "Sequences" in d:
                        for sq in d.get("Sequences") or []:
                            for fr in sq.get("Frames") or []:
                                if fr.get("Materials"):
                                    has_clip = True
                                    break
                            if has_clip:
                                break
                if has_tex and has_sp and has_clip:
                    return dp
        except Exception:
            continue
    raise SwfCompilerError("本地 PetAnimPackage 未缓存任何传统 ppets 模型包，请先在游戏图鉴中浏览任意一只精灵")


def _num_sort_key(path: str) -> int:
    m = re.search(r"(\d+)\.png$", os.path.basename(path), re.IGNORECASE)
    return int(m.group(1)) if m else 0


def _find_sprite_dir(sprites_root: str, cid: int) -> str:
    hits = sorted(glob.glob(os.path.join(sprites_root, f"DefineSprite_{cid}*")))
    hits = [h for h in hits if os.path.isdir(h)]
    if not hits:
        raise SwfCompilerError(f"FFDec 未导出 Sprite cid={cid} 的帧图")
    return hits[0]


def _align_anchor_offset(
    ref_crop: Image.Image,
    ref_crop_box: Tuple[int, int, int, int],
    cand_full: Image.Image,
) -> Tuple[int, int]:
    """Find integer shift (dx, dy) aligning standby reference silhouette to cand_full."""
    cb = cand_full.getbbox()
    if cb is None:
        return 0, 0
    rx0, ry0, rx1, ry1 = ref_crop_box
    rw, rh = rx1 - rx0, ry1 - ry0
    cw, ch = cb[2] - cb[0], cb[3] - cb[1]
    base_x, base_y = cb[0], cb[1]
    if abs(cw - rw) <= 2 and abs(ch - rh) <= 2:
        ref_b = ref_crop.tobytes("raw", "RGBA")
        best = (1e18, base_x - rx0, base_y - ry0)
        for ddx in range(-3, 4):
            for ddy in range(-3, 4):
                ox, oy = base_x + ddx, base_y + ddy
                if ox < 0 or oy < 0 or ox + rw > cand_full.width or oy + rh > cand_full.height:
                    continue
                sub = cand_full.crop((ox, oy, ox + rw, oy + rh)).tobytes("raw", "RGBA")
                err = sum(abs(ref_b[i] - sub[i]) for i in range(0, len(ref_b), 17))
                if err < best[0]:
                    best = (err, ox - rx0, oy - ry0)
                    if err == 0:
                        return best[1], best[2]
        return best[1], best[2]
    ref_cx = (rx0 + rx1) * 0.5
    ref_cy = (ry0 + ry1) * 0.5
    c_cx = (cb[0] + cb[2]) * 0.5
    c_cy = (cb[1] + cb[3]) * 0.5
    return int(round(c_cx - ref_cx)), int(round(c_cy - ref_cy))


def _shelf_pack(sizes: List[Tuple[int, int]], atlas_size: int, pad: int = 2) -> Optional[List[Tuple[int, int]]]:
    order = sorted(range(len(sizes)), key=lambda i: (-sizes[i][1], -sizes[i][0]))
    positions: List[Optional[Tuple[int, int]]] = [None] * len(sizes)
    x, y, row_h = pad, pad, 0
    for idx in order:
        w, h = sizes[idx]
        if w + 2 * pad > atlas_size or h + 2 * pad > atlas_size:
            return None
        if x + w + pad > atlas_size:
            x = pad
            y += row_h + pad
            row_h = 0
        if y + h + pad > atlas_size:
            return None
        positions[idx] = (x, y)
        x += w + pad
        if h > row_h:
            row_h = h
    return positions  # type: ignore[return-value]


def _pack_uv(u: float, v: float) -> int:
    ui = max(0, min(65535, int(round(u * 65535.0))))
    vi = max(0, min(65535, int(round(v * 65535.0))))
    return (ui << 16) | vi


def _smart_crop_head_200(standby_im: Image.Image) -> Image.Image:
    """Create a crisp 200x200 RGBA avatar centered on the upper body/head of standby frame 0."""
    bb = standby_im.getbbox()
    if bb is None:
        return Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    x0, y0, x1, y1 = bb
    cw, ch = x1 - x0, y1 - y0
    crop_side = max(128, int(round(min(max(cw, ch) * 0.62, min(cw, ch) * 0.92))))
    cx = (x0 + x1) * 0.5
    cy = y0 + ch * 0.34
    rx0 = int(round(cx - crop_side * 0.5))
    ry0 = int(round(cy - crop_side * 0.5))
    rx1 = rx0 + crop_side
    ry1 = ry0 + crop_side

    canvas = Image.new("RGBA", (crop_side, crop_side), (18, 26, 44, 255))
    sx0 = max(0, rx0)
    sy0 = max(0, ry0)
    sx1 = min(standby_im.width, rx1)
    sy1 = min(standby_im.height, ry1)
    if sx1 > sx0 and sy1 > sy0:
        part = standby_im.crop((sx0, sy0, sx1, sy1))
        canvas.paste(part, (sx0 - rx0, sy0 - ry0), part)
    return canvas.resize((200, 200), Image.Resampling.LANCZOS)


def _export_sprite_with_progress(
    ffdec_cli: str,
    swf_path: str,
    sprites_out: str,
    seq: Dict[str, Any],
    zoom: float,
    done_before: int,
    overall_total: int,
    progress_cb: Optional[Callable[[Dict[str, Any]], None]],
    cancel_event: Optional[threading.Event],
) -> None:
    cid = int(seq["cid"])
    seq_total = max(1, int(seq["frame_count"]))
    cmd = [
        ffdec_cli,
        "-zoom",
        f"{zoom:.3g}",
        "-selectid",
        str(cid),
        "-format",
        "sprite:png",
        "-export",
        "sprite",
        sprites_out,
        swf_path,
    ]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        creationflags=_WIN_NO_WINDOW,
    )
    last_count = -1
    try:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except Exception:
                    proc.kill()
                raise SwfCompilerError("已取消 SWF 转换任务")

            dirs = glob.glob(os.path.join(sprites_out, f"DefineSprite_{cid}*"))
            cur_done = 0
            if dirs and os.path.isdir(dirs[0]):
                cur_done = len(glob.glob(os.path.join(dirs[0], "*.png")))
            cur_done = min(cur_done, seq_total)
            if cur_done != last_count and progress_cb is not None:
                last_count = cur_done
                odone = min(overall_total, done_before + cur_done)
                pct = 10 + int(round((odone / max(1, overall_total)) * 68.0))
                progress_cb(
                    {
                        "stage": "export_frames",
                        "message": f"正在渲染动作「{seq['label']}」({cur_done}/{seq_total} 帧)...",
                        "seq": seq["name"],
                        "seq_label": seq["label"],
                        "seq_done": cur_done,
                        "seq_total": seq_total,
                        "overall_done": odone,
                        "overall_total": overall_total,
                        "percent": pct,
                    }
                )
            rc = proc.poll()
            if rc is not None:
                if rc != 0:
                    err_b = proc.stderr.read() if proc.stderr else b""
                    err_s = err_b.decode("utf-8", errors="replace").strip()
                    raise SwfCompilerError(f"FFDec 导出动作 {seq['label']} 失败 (rc={rc})：{err_s[:220]}")
                break
            time.sleep(0.35)
    finally:
        if proc.stderr:
            try:
                proc.stderr.close()
            except Exception:
                pass


def compile_swf_to_bundle(
    *,
    swf_path: str,
    game_root: str,
    data_root: str,
    ffdec_cli: Optional[str] = None,
    output_name: str = "",
    compile_mode: str = "vector_parts",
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
    """Full pipeline: dispatch between vector_parts (crisp & fast) and frame_bake (legacy fallback)."""
    mode_norm = str(compile_mode or "vector_parts").strip().lower()
    if mode_norm == "vector_parts":
        from . import swf_vector_compiler as svc

        return svc.compile_swf_vector_parts_to_bundle(
            swf_path=swf_path,
            game_root=game_root,
            data_root=data_root,
            ffdec_cli=ffdec_cli,
            output_name=output_name,
            zoom=zoom,
            tex_format=tex_format,
            fps_override=fps_override,
            scale_adjust=scale_adjust,
            offset_x=offset_x,
            offset_y=offset_y,
            max_atlas=max_atlas,
            export_head=export_head,
            export_sounds=export_sounds,
            hit_overrides=hit_overrides,
            selected_seqs=selected_seqs,
            widescreen_curtain=widescreen_curtain,
            align_official_pid=align_official_pid,
            source_pid=source_pid,
            source_community_id=source_community_id,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
            log=log,
        )

    t0 = time.time()

    def _report(payload: Dict[str, Any]) -> None:
        if progress_cb is not None:
            progress_cb(payload)

    def _check_cancel() -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise SwfCompilerError("已取消 SWF 转换任务")

    ffdec = find_ffdec_cli(ffdec_cli or "", data_root=data_root)
    if not ffdec:
        raise SwfCompilerError("未检测到 JPEXS FFDec (ffdec-cli.exe)，请先在界面中指定 FFDec 安装路径")

    zoom = max(0.5, min(3.0, float(zoom or 1.0)))
    scale_adjust = max(0.25, min(4.0, float(scale_adjust or 1.0)))
    tex_fmt_key = "rgba32" if str(tex_format).lower() == "rgba32" else "dxt5"
    unity_fmt = TextureFormat.RGBA32 if tex_fmt_key == "rgba32" else TextureFormat.DXT5

    _report({"stage": "inspect", "message": "正在解析 SWF 结构与命中帧脚本...", "percent": 3})
    info = inspect_swf(swf_path, ffdec_cli=ffdec, parse_scripts=True, log=log)
    _check_cancel()

    seqs = list(info["sequences"])
    if selected_seqs:
        wanted = {str(x).strip().lower() for x in selected_seqs if str(x).strip()}
        seqs = [s for s in seqs if s["name"].lower() in wanted or s["name"] == "standby"]
    if not seqs:
        raise SwfCompilerError("没有选中的可编译动作序列")
    # Ensure standby is always first as anchor reference
    seqs.sort(key=lambda s: (0 if s["name"] == "standby" else 1, _seq_sort_key(s)))

    hit_map: Dict[str, List[int]] = {s["name"]: list(s.get("hit_frames") or []) for s in seqs}
    if hit_overrides:
        for k, v in hit_overrides.items():
            if v is not None:
                hit_map[str(k)] = [int(x) for x in v if int(x) >= 0]

    tpl_bundle = find_template_ppets_bundle(game_root)
    fps = float(fps_override) if fps_override and fps_override > 0 else float(info["fps"] or 25.0)
    px_per_unit = (215.0 * zoom) / scale_adjust

    stem = _safe_filename_stem(output_name or info["default_name"])
    out_dir = swf_custom_dir(data_root)
    os.makedirs(out_dir, exist_ok=True)
    out_bundle_path = os.path.join(out_dir, f"{stem}.bundle")
    head_filename = f"{stem}_head.png"
    head_out_path = os.path.join(out_dir, head_filename)

    overall_total = max(1, sum(int(s["frame_count"]) for s in seqs))

    with tempfile.TemporaryDirectory(prefix="swf_build_") as td:
        sprites_root = os.path.join(td, "sprites")
        os.makedirs(sprites_root, exist_ok=True)

        done_before = 0
        # Deduplicate FFDec exports if two sequences share the exact same cid
        exported_cids = set()
        for seq in seqs:
            _check_cancel()
            cid = int(seq["cid"])
            if cid not in exported_cids:
                if log:
                    log(f"[SWF转换] 正在导出动作「{seq['label']}」(Sprite #{cid}, {seq['frame_count']} 帧, {zoom:g}x)...")
                _export_sprite_with_progress(
                    ffdec_cli=ffdec,
                    swf_path=swf_path,
                    sprites_out=sprites_root,
                    seq=seq,
                    zoom=zoom,
                    done_before=done_before,
                    overall_total=overall_total,
                    progress_cb=progress_cb,
                    cancel_event=cancel_event,
                )
                exported_cids.add(cid)
            done_before += int(seq["frame_count"])

        _check_cancel()
        _report(
            {
                "stage": "pack_atlas",
                "message": "正在对齐动作重心、去重并打包纹理图集...",
                "overall_done": overall_total,
                "overall_total": overall_total,
                "percent": 82,
            }
        )

        # Reference standby anchor
        sb_seq = seqs[0]
        sb_dir = _find_sprite_dir(sprites_root, int(sb_seq["cid"]))
        sb_files = sorted(glob.glob(os.path.join(sb_dir, "*.png")), key=_num_sort_key)
        if not sb_files:
            raise SwfCompilerError("待机参照动作未导出任何 PNG 帧")
        sb_anc = int(sb_seq.get("anchor_frame", 0))
        sb_anc_idx = sb_anc if sb_anc >= 0 else max(0, len(sb_files) + sb_anc)
        ref_full = Image.open(sb_files[min(sb_anc_idx, len(sb_files) - 1)]).convert("RGBA")
        ref_bbox = ref_full.getbbox()
        if not ref_bbox:
            for alt_fp in sb_files:
                cand = Image.open(alt_fp).convert("RGBA")
                bb0 = cand.getbbox()
                if bb0:
                    ref_full, ref_bbox = cand, bb0
                    break
        if not ref_bbox:
            raise SwfCompilerError("待机参考帧全部为空透明图，无法建立锚点坐标系")
        ref_crop = ref_full.crop(ref_bbox)
        origin_x_ref = (ref_bbox[0] + ref_bbox[2]) * 0.5
        origin_y_ref = (ref_bbox[1] + ref_bbox[3]) * 0.5

        unique_crops: Dict[str, Dict[str, Any]] = {}
        unique_list: List[Dict[str, Any]] = []
        seq_frames: Dict[str, List[Optional[Dict[str, Any]]]] = {}
        total_frames = 0

        for seq in seqs:
            _check_cancel()
            seq_name = seq["name"]
            cid = int(seq["cid"])
            sdir = _find_sprite_dir(sprites_root, cid)
            files = sorted(glob.glob(os.path.join(sdir, "*.png")), key=_num_sort_key)
            if not files:
                raise SwfCompilerError(f"动作 {seq_name} 未找到导出帧图")
            anc = int(seq.get("anchor_frame", 0))
            anc_idx = anc if anc >= 0 else max(0, len(files) + anc)
            anc_idx = min(anc_idx, len(files) - 1)
            anc_full = Image.open(files[anc_idx]).convert("RGBA")
            dx_anc, dy_anc = _align_anchor_offset(ref_crop, ref_bbox, anc_full)
            origin_x = origin_x_ref + dx_anc
            origin_y = origin_y_ref + dy_anc

            frames_out: List[Optional[Dict[str, Any]]] = []
            for fp in files:
                total_frames += 1
                with Image.open(fp) as im0:
                    im = im0.convert("RGBA")
                bb = im.getbbox()
                if not bb:
                    frames_out.append(None)
                    continue
                crop = im.crop(bb)
                digest = hashlib.sha256(crop.tobytes("raw", "RGBA")).hexdigest() + f"_{crop.width}x{crop.height}"
                entry = unique_crops.get(digest)
                if entry is None:
                    entry = {
                        "idx": len(unique_list),
                        "digest": digest,
                        "img": crop,
                        "w": crop.width,
                        "h": crop.height,
                    }
                    unique_crops[digest] = entry
                    unique_list.append(entry)
                wx0 = ((bb[0] - origin_x) / px_per_unit) + float(offset_x)
                wx1 = ((bb[2] - origin_x) / px_per_unit) + float(offset_x)
                wy_top = ((origin_y - bb[1]) / px_per_unit) + float(offset_y)
                wy_bot = ((origin_y - bb[3]) / px_per_unit) + float(offset_y)
                frames_out.append(
                    {
                        "uidx": entry["idx"],
                        "wx0": wx0,
                        "wx1": wx1,
                        "wy_top": wy_top,
                        "wy_bot": wy_bot,
                    }
                )
            seq_frames[seq_name] = frames_out

        if not unique_list:
            raise SwfCompilerError("所有导出帧均为空图像")

        raw_sizes = [(u["w"], u["h"]) for u in unique_list]
        chosen_atlas = 4096
        chosen_scale = 0.0
        chosen_pos = None

        for target_sz in (4096, max_atlas):
            pos1 = _shelf_pack(raw_sizes, target_sz, pad=2)
            if pos1 is not None:
                chosen_atlas = target_sz
                chosen_scale = 1.0
                chosen_pos = pos1
                break

        if chosen_pos is None:
            chosen_atlas = max_atlas
            lo, hi = 0.08, 1.0
            best_sc = 0.08
            best_pos = None
            for _ in range(18):
                mid = (lo + hi) * 0.5
                scaled_sz = [(max(1, int(round(w * mid))), max(1, int(round(h * mid)))) for w, h in raw_sizes]
                pos = _shelf_pack(scaled_sz, chosen_atlas, pad=2)
                if pos is not None:
                    best_sc = mid
                    best_pos = pos
                    lo = mid
                else:
                    hi = mid
            if best_pos is None:
                raise SwfCompilerError(f"帧数或单帧过大，无法打包进 {chosen_atlas}x{chosen_atlas} 图集")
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
            # Mandatory vertical flip so Pillow top-down + FTRuntime UV bottom-up align identically
            flipped = part_im.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
            atlas_im.paste(flipped, (px, py))
            uv_boxes.append((px, py, px + sw, py + sh))

        _check_cancel()
        _report(
            {
                "stage": "build_bundle",
                "message": f"正在生成 UnityFS .bundle ({chosen_atlas}×{chosen_atlas}, {tex_fmt_key.upper()})...",
                "percent": 92,
            }
        )

        with open(tpl_bundle, "rb") as f:
            env = UnityPy.load(f.read())

        normal_mat_ref = None
        for obj in env.objects:
            if obj.type.name == "MonoBehaviour":
                d = obj.read_typetree()
                if isinstance(d, dict) and "Sequences" in d:
                    for sq in d.get("Sequences") or []:
                        for fr in sq.get("Frames") or []:
                            if fr.get("Materials"):
                                normal_mat_ref = fr["Materials"][0]
                                break
                        if normal_mat_ref is not None:
                            break
                if normal_mat_ref is not None:
                    break
        if normal_mat_ref is None:
            raise SwfCompilerError("模板包中缺少默认 Normal Material 引用")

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
                        seq_name = seq["name"]
                        seq_list = seq_frames[seq_name]
                        n_frames = len(seq_list)
                        hit_set = set(hit_map.get(seq_name, []))
                        new_frames = []
                        for fi, fmeta in enumerate(seq_list):
                            frame_labels = []
                            if fi in hit_set:
                                frame_labels.append("action_hit")
                            if fi == n_frames - 1:
                                frame_labels.append("action_end")
                            if fmeta is None:
                                new_frames.append(
                                    {
                                        "Labels": frame_labels,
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
                            x0, y0, x1, y1 = uv_boxes[fmeta["uidx"]]
                            uv0 = _pack_uv(x0 / chosen_atlas, 1.0 - (y1 / chosen_atlas))
                            uv1 = _pack_uv(x1 / chosen_atlas, 1.0 - (y0 / chosen_atlas))
                            verts = [
                                {"x": float(fmeta["wx0"]), "y": float(fmeta["wy_top"])},
                                {"x": float(fmeta["wx1"]), "y": float(fmeta["wy_top"])},
                                {"x": float(fmeta["wx1"]), "y": float(fmeta["wy_bot"])},
                                {"x": float(fmeta["wx0"]), "y": float(fmeta["wy_bot"])},
                            ]
                            new_frames.append(
                                {
                                    "Labels": frame_labels,
                                    "MeshData": {
                                        "SubMeshes": [{"StartVertex": 0, "IndexCount": 6}],
                                        "Vertices": verts,
                                        "UVs": [uv0, uv1],
                                        "AddColors": [0, 0],
                                        "MulColors": [33554944, 33554944],
                                    },
                                    "Materials": [normal_mat_ref],
                                }
                            )
                        new_seqs.append({"Name": seq_name, "Frames": new_frames})
                    d["Sequences"] = new_seqs
                    obj.save_typetree(d)
                elif isinstance(d, dict) and "_sequence" in d and "_clip" in d:
                    d["_sequence"] = seqs[0]["name"]
                    d["_currentFrame"] = 0
                    obj.save_typetree(d)

        out_bytes = env.file.save(packer="lz4")
        ge.atomic_write_bytes(out_bundle_path, out_bytes)

        # Post-assets: optional custom 200x200 head crop & embedded sound export
        _report({"stage": "post_assets", "message": "正在生成配套头像与元信息...", "percent": 97})
        saved_head = ""
        if export_head:
            head_im = _smart_crop_head_200(ref_full)
            head_im.save(head_out_path, format="PNG")
            saved_head = head_filename

        audio_files: List[str] = []
        audio_dir_rel = ""
        if export_sounds and info["sound_count"] > 0:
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

    embedded_voices: Dict[str, Any] = {}
    has_embedded_appear_voice = False
    try:
        voices_dir_rel = f"{stem}_audio"
        voices_abs = os.path.join(out_dir, voices_dir_rel)
        embedded_voices = sfx.extract_swf_action_wavs(swf_path, voices_abs)
        if embedded_voices:
            audio_dir_rel = voices_dir_rel
            audio_files = sorted(os.path.basename(v["wav_path"]) for v in embedded_voices.values() if v.get("wav_path"))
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
    except Exception:
        pass

    dt = round(time.time() - t0, 2)
    meta = {
        "name": stem,
        "compile_mode": "frame_bake",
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
        "size_bytes": len(out_bytes),
        "sequences": [
            {
                "name": s["name"],
                "label": s["label"],
                "frame_count": len(seq_frames[s["name"]]),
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
        "aligned_official_pid": "",
        "elapsed_sec": dt,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    meta_path = os.path.join(out_dir, f"{stem}.meta.json")
    ge.atomic_write_json(meta_path, meta)
    if log:
        log(
            f"[SWF转换完成] {meta['bundle_filename']} ({len(out_bytes)//1024} KB, {chosen_atlas}px, {tex_fmt_key.upper()}, {dt}s)"
        )
    _report({"stage": "done", "message": "转换完成！", "percent": 100})
    return {
        **meta,
        "out_bundle_path": out_bundle_path,
        "head_path": head_out_path if saved_head else "",
        "out_dir": out_dir,
    }


# ---------------------------------------------------------------------------
# Compiled library listing & deletion
# ---------------------------------------------------------------------------
def list_compiled_swf_bundles(data_root: str) -> List[Dict[str, Any]]:
    out_dir = swf_custom_dir(data_root)
    if not os.path.isdir(out_dir):
        return []
    entries: List[Tuple[float, Dict[str, Any]]] = []
    for bn in os.listdir(out_dir):
        if not bn.lower().endswith(".bundle"):
            continue
        fp = os.path.join(out_dir, bn)
        if not os.path.isfile(fp):
            continue
        stem = os.path.splitext(bn)[0]
        meta_fp = os.path.join(out_dir, f"{stem}.meta.json")
        meta = ge.read_json(meta_fp, {}) if os.path.isfile(meta_fp) else {}
        if not isinstance(meta, dict):
            meta = {}
        st = os.stat(fp)
        head_fn = str(meta.get("head_filename") or "")
        if not head_fn:
            for cand in (f"{stem}_head.png", f"{stem}_head_200x200.png"):
                if os.path.isfile(os.path.join(out_dir, cand)):
                    head_fn = cand
                    break
        elif not os.path.isfile(os.path.join(out_dir, head_fn)):
            head_fn = ""

        audio_dir = str(meta.get("audio_dir") or "")
        if audio_dir and not os.path.isdir(os.path.join(out_dir, audio_dir)):
            audio_dir = ""

        item = {
            "name": meta.get("name") or stem,
            "compile_mode": meta.get("compile_mode", "frame_bake"),
            "tile_count": meta.get("tile_count", 0),
            "bundle_filename": bn,
            "bundle_path": fp,
            "size_bytes": int(st.st_size),
            "source_swf": meta.get("source_swf", ""),
            "fps": meta.get("fps", 25.0),
            "tex_format": meta.get("tex_format", ""),
            "atlas_size": meta.get("atlas_size", 0),
            "pack_scale": meta.get("pack_scale", 1.0),
            "total_frames": meta.get("total_frames", 0),
            "unique_frames": meta.get("unique_frames", 0),
            "sequences": meta.get("sequences", []),
            "head_filename": head_fn,
            "audio_dir": audio_dir,
            "audio_files": meta.get("audio_files", []),
            "embedded_voices": meta.get("embedded_voices", {}),
            "has_embedded_appear_voice": bool(meta.get("has_embedded_appear_voice", False)),
            "source_pid": str(meta.get("source_pid") or ""),
            "source_community_id": str(meta.get("source_community_id") or ""),
            "aligned_official_pid": str(meta.get("aligned_official_pid") or ""),
            "created_at": meta.get("created_at")
            or datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        }
        entries.append((st.st_mtime, item))
    entries.sort(key=lambda x: x[0], reverse=True)
    return [x[1] for x in entries]


def delete_compiled_swf_bundle(data_root: str, bundle_filename: str) -> Dict[str, Any]:
    out_dir = swf_custom_dir(data_root)
    bn = os.path.basename(str(bundle_filename or "").strip())
    if not bn or not bn.lower().endswith(".bundle"):
        raise SwfCompilerError("无效的 bundle 文件名")
    fp = os.path.join(out_dir, bn)
    if not os.path.isfile(fp):
        raise SwfCompilerError(f"成品文件不存在：{bn}")

    stem = os.path.splitext(bn)[0]
    meta_fp = os.path.join(out_dir, f"{stem}.meta.json")
    meta = ge.read_json(meta_fp, {}) if os.path.isfile(meta_fp) else {}
    removed: List[str] = []

    for cand in (fp, meta_fp, os.path.join(out_dir, f"{stem}_head.png")):
        if cand and os.path.isfile(cand):
            os.remove(cand)
            removed.append(os.path.basename(cand))

    if isinstance(meta, dict) and meta.get("head_filename"):
        hfp = os.path.join(out_dir, os.path.basename(str(meta["head_filename"])))
        if os.path.isfile(hfp):
            os.remove(hfp)
            removed.append(os.path.basename(hfp))

    if isinstance(meta, dict) and meta.get("audio_dir"):
        ad = os.path.join(out_dir, os.path.basename(str(meta["audio_dir"])))
        if os.path.isdir(ad):
            shutil.rmtree(ad, ignore_errors=True)
            removed.append(os.path.basename(ad))

    return {"deleted": bn, "removed": removed}
