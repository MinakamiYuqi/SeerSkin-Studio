"""SeerPlan (赛尔计划) Ultimate Video Theater & Old-Flash Video-SWF -> Voiced MP4 Extractor.

Provides:
1. Lightweight catalog (`seerplan_videos/catalog.json` + `previews/*.jpg`) for the 99 SeerPlan
   HD ultimate MP4 clips (mapped automatically to Seer pet IDs & names).
2. Zero-dependency local import from `赛寄大招动画.rar` (via Windows built-in `tar.exe`) or any local folder,
   storing cached MP4s in `userdata/exports/seerplan_videos/` so the 235 MB videos never bloat the EXE/repo.
3. One-click extraction of Flash `DefineVideoStream` (Sorenson H.263 FLV) + optional `DefineSound` (MP3)
   from old-F video-ultimate SWFs (e.g. `3322.swf`, `4643.swf`, `4644.swf`) into Unity-ready H.264 + AAC `.mp4`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import urllib.request
import zlib
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import game_env as ge
from . import skill_fx_studio as sfx

LogFn = Callable[[str], None]
_WIN_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class SeerPlanVideoError(RuntimeError):
    """Domain error for SeerPlan theater or SWF-video extraction."""


def seerplan_builtin_dir() -> str:
    return os.path.join(ge.resource_root(), "seerplan_videos")


def seerplan_cache_dir(data_root: str) -> str:
    return os.path.join(data_root, "exports", "seerplan_videos")


def swf_extracted_video_dir(data_root: str) -> str:
    return os.path.join(data_root, "exports", "swf_video_mp4")


def find_ffmpeg_exe() -> Optional[str]:
    p = shutil.which("ffmpeg")
    if p and os.path.isfile(p):
        return p
    for cand in (
        r"C:\ffmpeg\bin\ffmpeg.exe",
        r"D:\ffmpeg\bin\ffmpeg.exe",
        r"G:\ffmpeg\bin\ffmpeg.exe",
        os.path.join(ge.app_data_root(), "tools", "ffmpeg.exe"),
    ):
        if os.path.isfile(cand):
            return cand
    # Check WinGet Gyan.FFmpeg install path
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        wg = os.path.join(local_app, "Microsoft", "WinGet", "Packages")
        if os.path.isdir(wg):
            for root, _, files in os.walk(wg):
                if "ffmpeg.exe" in [fn.lower() for fn in files]:
                    for fn in files:
                        if fn.lower() == "ffmpeg.exe":
                            return os.path.join(root, fn)
    return None


def parse_mp4_basic_info(mp4_path: str) -> Dict[str, Any]:
    """Pure-Python fast MP4 header inspector (size, duration, has_audio, codec)."""
    size = os.path.getsize(mp4_path)
    with open(mp4_path, "rb") as f:
        # Read first 256KB + last 256KB so both faststart and moov-at-end MP4s work instantly
        head = f.read(262144)
        tail = b""
        if size > 262144:
            f.seek(max(0, size - 262144))
            tail = f.read(262144)
    blob = head + tail
    dur = 0.0
    mi = blob.find(b"mvhd")
    if mi >= 0 and mi + 28 <= len(blob):
        ver = blob[mi + 4]
        if ver == 0:
            ts, d = struct.unpack_from(">II", blob, mi + 16)
        else:
            ts = struct.unpack_from(">I", blob, mi + 24)[0]
            d = struct.unpack_from(">Q", blob, mi + 28)[0]
        if ts:
            dur = round(d / float(ts), 2)
    w = h = 0
    # Parse tkhd display width/height (16.16 fixed point at offset +76 for v0 or +88 for v1 inside tkhd)
    pos = 0
    while True:
        ti = blob.find(b"tkhd", pos)
        if ti < 0:
            break
        ver = blob[ti + 4] if ti + 5 <= len(blob) else 0
        wh_off = ti + (80 if ver == 0 else 92)
        if wh_off + 8 <= len(blob):
            tw, th = struct.unpack_from(">II", blob, wh_off)
            tw >>= 16
            th >>= 16
            if 100 <= tw <= 4096 and 100 <= th <= 4096:
                w, h = tw, th
                break
        pos = ti + 4
    return {
        "size_bytes": size,
        "duration": dur,
        "width": w,
        "height": h,
        "has_audio": b"soun" in blob,
        "is_h264": b"avc1" in blob,
    }


def parse_seerplan_filename(filename: str) -> Dict[str, str]:
    """Parse `Video_Skill3_<pid>[_<variant>].mp4` into id, target_pid, variant_label."""
    stem = os.path.splitext(os.path.basename(filename))[0]
    m = re.match(r"^Video_Skill\d*_(\d+)(?:_(.+))?$", stem, re.IGNORECASE)
    if not m:
        return {"id": re.sub(r"[^A-Za-z0-9_]", "_", stem).lower(), "target_pid": "", "variant": ""}
    pid = m.group(1)
    var = (m.group(2) or "").strip()
    var_cn = ""
    if var:
        if var.lower().startswith("pifu"):
            num = var[4:] or "1"
            var_cn = f"皮肤{num}"
        elif var.isdigit():
            var_cn = f"形态/版本{var}"
        else:
            var_cn = var
    vid = f"sp_{pid}_{var.lower()}" if var else f"sp_{pid}"
    return {"id": vid, "target_pid": pid, "variant": var_cn}


def list_seerplan_videos(
    data_root: str,
    game_root: Optional[str] = None,
) -> Dict[str, Any]:
    """Return all catalogued SeerPlan ultimate videos + any extra local MP4s in cache dir."""
    cat_path = os.path.join(seerplan_builtin_dir(), "catalog.json")
    cat = ge.read_json(cat_path, {}) if os.path.isfile(cat_path) else {}
    items_raw = list(cat.get("items") or []) if isinstance(cat, dict) else []
    cdir = seerplan_cache_dir(data_root)
    os.makedirs(cdir, exist_ok=True)

    # Index local cached files by lowercase filename
    local_files: Dict[str, str] = {}
    for fn in os.listdir(cdir):
        if fn.lower().endswith(".mp4"):
            local_files[fn.lower()] = os.path.join(cdir, fn)

    # Also build monster names map if game_root is available
    mon_names: Dict[str, str] = {}
    if game_root and ge.normalize_game_root(game_root):
        try:
            norm = ge.normalize_game_root(game_root)
            from . import config_tables as ct, yoo_manifest as ym
            import UnityPy

            _, _, _, _, cm = ym.load_package_manifest(norm, "ConfigPackage")
            _, cc = ym.package_dirs(norm, "ConfigPackage")
            _, cdp, _ = ym.bundle_cache_paths(cc, cm.bundles[0].fhash)
            if os.path.isfile(cdp):
                with open(cdp, "rb") as f:
                    env = UnityPy.load(f.read())
                for o in env.objects:
                    if o.type.name == "TextAsset" and getattr(o.read(), "m_Name", "") == "monsters":
                        mons, _, _ = ct.parse_monsters_textasset_raw(o.get_raw_data())
                        mon_names = {str(k): v.name for k, v in mons.items()}
                        break
        except Exception:
            pass

    items: List[Dict[str, Any]] = []
    seen_fns: set[str] = set()
    cached_count = 0
    for it in items_raw:
        fn = str(it.get("filename") or "")
        seen_fns.add(fn.lower())
        lp = local_files.get(fn.lower(), "")
        is_cached = bool(lp and os.path.isfile(lp))
        if is_cached:
            cached_count += 1
        pid = str(it.get("target_pid") or "")
        tname = str(it.get("target_name") or mon_names.get(pid, ""))
        row = dict(it)
        row["target_name"] = tname
        row["cached"] = is_cached
        row["local_path"] = lp
        row["preview_url"] = f"/api/seerplan/preview/{it['id']}" if it.get("preview") else ""
        row["video_url"] = f"/api/seerplan/video/{it['id']}" if is_cached else ""
        # Resolve sidecar extra voices (e.g. 4643/4644 3 appear voices extracted from author SWF)
        ev_raw = it.get("extra_voices") or []
        ev_out: List[Dict[str, Any]] = []
        for ev in ev_raw:
            rel = str(ev.get("rel_path") or "").replace("/", os.sep)
            abs_p = os.path.join(cdir, rel) if rel else ""
            if abs_p and os.path.isfile(abs_p):
                ev_out.append({**ev, "abs_path": abs_p})
        row["extra_voices"] = ev_out
        row["extra_voices_total"] = len(ev_raw)
        items.append(row)

    # Include any extra user-dropped MP4 files in cache dir not yet in catalog
    for low_fn, fp in sorted(local_files.items()):
        if low_fn in seen_fns:
            continue
        fn = os.path.basename(fp)
        parsed = parse_seerplan_filename(fn)
        meta = parse_mp4_basic_info(fp)
        pid = parsed["target_pid"]
        tname = mon_names.get(pid, "")
        title = f"{tname or ('#' + pid if pid else os.path.splitext(fn)[0])}"
        if parsed["variant"]:
            title += f"（{parsed['variant']}）"
        cached_count += 1
        items.append(
            {
                "id": parsed["id"],
                "title": title,
                "filename": fn,
                "preview": "",
                "target_pid": pid,
                "target_name": tname,
                "variant": parsed["variant"],
                "size_bytes": meta["size_bytes"],
                "duration": meta["duration"],
                "width": meta["width"],
                "height": meta["height"],
                "has_audio": meta["has_audio"],
                "cached": True,
                "local_path": fp,
                "preview_url": "",
                "video_url": f"/api/seerplan/video/{parsed['id']}",
            }
        )

    return {
        "total": len(items),
        "cached_count": cached_count,
        "cache_dir": cdir,
        "ffmpeg_available": bool(find_ffmpeg_exe()),
        "items": items,
    }


def resolve_seerplan_video_path(data_root: str, item_id: str) -> Optional[str]:
    info = list_seerplan_videos(data_root)
    for it in info["items"]:
        if it["id"] == item_id and it.get("local_path") and os.path.isfile(it["local_path"]):
            return it["local_path"]
    return None


def resolve_seerplan_preview_path(item_id: str) -> Optional[str]:
    safe = re.sub(r"[^A-Za-z0-9_\-]", "", str(item_id or ""))
    if not safe:
        return None
    p = os.path.join(seerplan_builtin_dir(), "previews", f"{safe}.jpg")
    return p if os.path.isfile(p) else None


SEERPLAN_ASSETS_REPO = "MinakamiYuqi/SeerSkin-Assets"
SEERPLAN_ASSETS_BRANCH = "main"

_SEERPLAN_RAW_MIRRORS: Tuple[Tuple[str, str, str, bool], ...] = (
    ("gh_proxy", "国内直连 (gh-proxy)", "https://gh-proxy.com/https://raw.githubusercontent.com/{repo}/{branch}/seerplan_videos/{rel}", False),
    ("gcore_jsdelivr", "国内直连 (gcore CDN)", "https://gcore.jsdelivr.net/gh/{repo}@{branch}/seerplan_videos/{rel}", False),
    ("testingcf_jsdelivr", "国内直连 (testingcf CDN)", "https://testingcf.jsdelivr.net/gh/{repo}@{branch}/seerplan_videos/{rel}", False),
    ("ghfast", "国内直连 (ghfast)", "https://ghfast.top/https://raw.githubusercontent.com/{repo}/{branch}/seerplan_videos/{rel}", False),
    ("github_raw", "GitHub Raw", "https://raw.githubusercontent.com/{repo}/{branch}/seerplan_videos/{rel}", True),
)


def _download_asset_file_china_direct(
    rel_path: str,
    dst_path: str,
    *,
    repo: str = SEERPLAN_ASSETS_REPO,
    branch: str = SEERPLAN_ASSETS_BRANCH,
    expected_sha256: str = "",
    expect_mp4: bool = False,
    log: LogFn = print,
) -> str:
    """Download a single SeerPlan asset (MP4 or WAV) from SeerSkin-Assets prioritizing China-direct mirrors."""
    clean_rel = str(rel_path).replace("\\", "/").lstrip("/")
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    part_path = dst_path + ".part"
    last_err: Optional[Exception] = None

    attempts: List[Tuple[str, str, str, bool]] = []
    for nid, label, tmpl, prefer_proxy in _SEERPLAN_RAW_MIRRORS:
        url = tmpl.format(repo=repo, branch=branch, rel=clean_rel)
        attempts.append((nid, label, url, prefer_proxy))
        if not prefer_proxy:
            attempts.append((nid + "_proxy", label + " (代理)", url, True))

    for _nid, label, url, use_proxy in attempts:
        try:
            opener = urllib.request.build_opener() if use_proxy else urllib.request.build_opener(urllib.request.ProxyHandler({}))
            req = urllib.request.Request(url, headers={"User-Agent": "SeerSkinStudio/1.6.2"})
            with opener.open(req, timeout=20) as resp:
                if getattr(resp, "status", 200) >= 400:
                    raise SeerPlanVideoError(f"HTTP {resp.status}")
                hasher = hashlib.sha256()
                first_chunk = b""
                total = 0
                with open(part_path, "wb") as f:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        if not first_chunk:
                            first_chunk = chunk[:16]
                            if expect_mp4 and (len(first_chunk) < 8 or first_chunk[4:8] != b"ftyp"):
                                raise SeerPlanVideoError("返回内容不是有效 MP4 文件")
                        f.write(chunk)
                        hasher.update(chunk)
                        total += len(chunk)
            if total < 1024:
                raise SeerPlanVideoError(f"下载文件过小 ({total} B)")
            if expected_sha256:
                got = hasher.hexdigest().lower()
                if got != expected_sha256.lower():
                    raise SeerPlanVideoError("SHA-256 校验不一致")
            os.replace(part_path, dst_path)
            return label
        except Exception as exc:
            last_err = exc
            try:
                if os.path.isfile(part_path):
                    os.remove(part_path)
            except Exception:
                pass
            continue
    raise SeerPlanVideoError(f"云端下载 {clean_rel} 失败：{last_err}")


def download_seerplan_item(
    data_root: str,
    item_id: str,
    *,
    log: LogFn = print,
) -> Dict[str, Any]:
    """On-demand download a single SeerPlan MP4 (plus any companion appear WAVs) via China-direct mirrors."""
    cat_path = os.path.join(seerplan_builtin_dir(), "catalog.json")
    if not os.path.isfile(cat_path):
        raise SeerPlanVideoError("缺少内置赛尔计划大招索引 catalog.json")
    with open(cat_path, "r", encoding="utf-8") as f:
        cat = json.load(f)
    repo = str(cat.get("repo") or SEERPLAN_ASSETS_REPO).strip()
    branch = str(cat.get("branch") or SEERPLAN_ASSETS_BRANCH).strip()
    target = next((x for x in (cat.get("items") or []) if str(x.get("id")) == str(item_id)), None)
    if not target:
        raise SeerPlanVideoError(f"未在索引中找到大招条目：{item_id}")

    cdir = seerplan_cache_dir(data_root)
    os.makedirs(cdir, exist_ok=True)
    fn = str(target["filename"])
    dst_mp4 = os.path.join(cdir, fn)
    exp_sha = str(target.get("sha256") or "").strip().lower()
    used_node = "本地已缓存"

    need_dl = not os.path.isfile(dst_mp4)
    if not need_dl and exp_sha:
        h = hashlib.sha256()
        with open(dst_mp4, "rb") as f:
            h.update(f.read())
        if h.hexdigest().lower() != exp_sha:
            need_dl = True

    if need_dl:
        log(f"[赛计云端] 正在按需下载 {target.get('title', fn)} ({fn})...")
        used_node = _download_asset_file_china_direct(
            f"files/{fn}",
            dst_mp4,
            repo=repo,
            branch=branch,
            expected_sha256=exp_sha,
            expect_mp4=True,
            log=log,
        )
        log(f"[赛计云端] 已下载并校验 {fn}（节点：{used_node}）")

    # Download any companion appear voices (e.g. 4643 / 4644)
    voices_dl = 0
    for ev in target.get("extra_voices") or []:
        rel = str(ev.get("rel_path") or "").replace("\\", "/").lstrip("/")
        if not rel:
            continue
        dst_w = os.path.join(cdir, rel.replace("/", os.sep))
        if not os.path.isfile(dst_w):
            try:
                _download_asset_file_china_direct(
                    rel,
                    dst_w,
                    repo=repo,
                    branch=branch,
                    expected_sha256=str(ev.get("sha256") or ""),
                    expect_mp4=False,
                    log=log,
                )
                voices_dl += 1
            except Exception as exc:
                log(f"[赛计云端] 附带语音 {rel} 下载跳过：{exc}")

    return {
        "id": item_id,
        "filename": fn,
        "local_path": dst_mp4,
        "source_label": used_node,
        "voices_downloaded": voices_dl,
    }


def import_seerplan_videos_from_source(
    data_root: str,
    source_path: str,
    *,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Import SeerPlan MP4s from a `.rar`/`.zip` archive (using Windows built-in `tar.exe`) or a local folder."""
    src = os.path.abspath(str(source_path or "").strip())
    if not src or not os.path.exists(src):
        raise SeerPlanVideoError(f"找不到来源路径：{source_path}")
    dst_dir = seerplan_cache_dir(data_root)
    os.makedirs(dst_dir, exist_ok=True)
    imported = 0
    skipped = 0

    if os.path.isdir(src):
        for root, _, files in os.walk(src):
            for fn in files:
                if not fn.lower().endswith(".mp4"):
                    continue
                fp = os.path.join(root, fn)
                out_p = os.path.join(dst_dir, fn)
                if os.path.isfile(out_p) and os.path.getsize(out_p) == os.path.getsize(fp):
                    skipped += 1
                    continue
                shutil.copy2(fp, out_p)
                imported += 1
    else:
        ext = os.path.splitext(src)[1].lower()
        if ext == ".mp4":
            out_p = os.path.join(dst_dir, os.path.basename(src))
            shutil.copy2(src, out_p)
            imported = 1
        elif ext in (".rar", ".zip", ".7z", ".tar"):
            with tempfile.TemporaryDirectory(prefix="seerskin_sp_imp_") as td:
                p = subprocess.run(
                    ["tar.exe", "-xf", src, "-C", td],
                    capture_output=True,
                    creationflags=_WIN_NO_WINDOW,
                )
                if p.returncode != 0:
                    err = p.stderr.decode("gbk", errors="replace").strip()
                    raise SeerPlanVideoError(f"解压 {os.path.basename(src)} 失败：{err[:200]}")
                for root, _, files in os.walk(td):
                    for fn in files:
                        if not fn.lower().endswith(".mp4"):
                            continue
                        fp = os.path.join(root, fn)
                        out_p = os.path.join(dst_dir, fn)
                        if os.path.isfile(out_p) and os.path.getsize(out_p) == os.path.getsize(fp):
                            skipped += 1
                            continue
                        shutil.copy2(fp, out_p)
                        imported += 1
        else:
            raise SeerPlanVideoError(f"不支持的文件格式：{ext}（请选 .rar / .zip / .mp4 或文件夹）")

    log(f"[赛尔计划影院] 导入完成：新增 {imported} 支 MP4，已有跳过 {skipped} 支 -> {dst_dir}")
    return {"imported": imported, "skipped": skipped, "cache_dir": dst_dir}


# ---------------------------------------------------------------------------
# Old-Flash Video-Ultimate SWF -> Voiced H.264/AAC MP4 Extractor
# ---------------------------------------------------------------------------
def _extract_flv_from_swf(swf_path: str) -> Tuple[bytes, Dict[str, Any]]:
    """Extract embedded `DefineVideoStream` (Tag 60) + `VideoFrame` (Tag 61) into a standard FLV stream."""
    with open(swf_path, "rb") as f:
        raw = f.read()
    sig = raw[:3]
    if sig == b"CWS":
        body = zlib.decompress(raw[8:])
    elif sig == b"FWS":
        body = raw[8:]
    elif sig == b"ZWS":
        import lzma

        body = lzma.decompress(raw[12:])
    else:
        raise SeerPlanVideoError("无效的 SWF 文件头")

    nb = body[0] >> 3
    rect_bytes = (5 + 4 * nb + 7) // 8
    fps_u16, _fcnt = struct.unpack_from("<HH", body, rect_bytes)
    fps = fps_u16 / 256.0 if fps_u16 else 25.0
    pos = rect_bytes + 4

    streams: Dict[int, Dict[str, Any]] = {}
    frames_by_sid: Dict[int, List[Tuple[int, bytes]]] = {}
    # Also track StartSound & first VideoFrame frame-index inside the same DefineSprite
    sprite_sounds: Dict[int, List[Tuple[int, int]]] = {}  # sid -> [(frame_idx, sound_cid)]
    sprite_vid_start: Dict[int, int] = {}  # sid -> first sprite frame hosting VideoFrame

    def _scan_tags(buf: bytes, start: int, in_sprite: bool = False) -> None:
        p = start
        cur_frame = 0
        local_sids: set[int] = set()
        local_snds: List[Tuple[int, int]] = []
        while p + 2 <= len(buf):
            cl = struct.unpack_from("<H", buf, p)[0]
            p += 2
            tag = cl >> 6
            ln = cl & 0x3F
            if ln == 0x3F:
                if p + 4 > len(buf):
                    break
                ln = struct.unpack_from("<I", buf, p)[0]
                p += 4
            pl = buf[p : p + ln]
            p += ln
            if tag == 60 and len(pl) >= 10:  # DefineVideoStream
                cid, nframes, w, h, _flags, codec_id = struct.unpack_from("<HHHHBB", pl, 0)
                streams[cid] = {"cid": cid, "frames": nframes, "width": w, "height": h, "codec_id": codec_id}
            elif tag == 61 and len(pl) >= 4:  # VideoFrame (often inside DefineSprite!)
                sid, fnum = struct.unpack_from("<HH", pl, 0)
                frames_by_sid.setdefault(sid, []).append((fnum, pl[4:]))
                local_sids.add(sid)
                if in_sprite and sid not in sprite_vid_start:
                    sprite_vid_start[sid] = cur_frame
            elif tag == 15 and len(pl) >= 2 and in_sprite:  # StartSound inside sprite
                scid = struct.unpack_from("<H", pl, 0)[0]
                local_snds.append((cur_frame, scid))
            elif tag == 1:  # ShowFrame
                cur_frame += 1
            elif tag == 39 and len(pl) >= 4 and not in_sprite:  # DefineSprite
                _scan_tags(pl, 4, in_sprite=True)
            elif tag == 0:
                break
        if in_sprite and local_sids and local_snds:
            for sid in local_sids:
                sprite_sounds.setdefault(sid, []).extend(local_snds)

    _scan_tags(body, pos, in_sprite=False)

    if not streams or not frames_by_sid:
        raise SeerPlanVideoError(f"{os.path.basename(swf_path)} 中未检测到内嵌 DefineVideoStream 视频流")

    # Pick longest video stream
    best_sid = max(frames_by_sid.keys(), key=lambda s: len(frames_by_sid[s]))
    vinfo = streams.get(best_sid, {"cid": best_sid, "width": 0, "height": 0, "codec_id": 2})
    vframes = sorted(frames_by_sid[best_sid], key=lambda x: x[0])
    codec_id = int(vinfo.get("codec_id", 2))
    vinfo["sprite_sounds"] = sprite_sounds.get(best_sid, [])
    vinfo["video_start_frame"] = sprite_vid_start.get(best_sid, 0)

    # Build minimal valid FLV container (Header 9B + PreviousTagSize0 4B + video tags)
    out = bytearray()
    out.extend(b"FLV\x01\x01\x00\x00\x00\x09")  # Flags=0x01 (video only)
    out.extend(struct.pack(">I", 0))
    ms_per_frame = 1000.0 / max(1.0, fps)
    for idx, (_fnum, fdata) in enumerate(vframes):
        ts = int(round(idx * ms_per_frame))
        # Determine keyframe for Sorenson H.263 (codec_id == 2): bits 29..30 of H263 header
        is_key = idx == 0
        if codec_id == 2 and len(fdata) >= 9:
            # Quick check: H.263 PictureStartCode (17 bits) + Version(5) + TR(8) + PSize(3) -> PictureType
            # Safe fallback: treat frame 0 as keyframe, others as interframe unless first packet
            pass
        ft = 1 if is_key else 2
        tag_body = bytes([(ft << 4) | (codec_id & 0x0F)]) + fdata
        dlen = len(tag_body)
        out.append(9)  # Video tag
        out.extend(struct.pack(">I", dlen)[1:])  # 24-bit DataSize
        out.extend(struct.pack(">I", ts & 0xFFFFFF)[1:])  # 24-bit Timestamp
        out.append((ts >> 24) & 0xFF)  # TimestampExtended
        out.extend(b"\x00\x00\x00")  # StreamID = 0
        out.extend(tag_body)
        out.extend(struct.pack(">I", 11 + dlen))

    vinfo["fps"] = fps
    vinfo["extracted_frames"] = len(vframes)
    vinfo["duration"] = round(len(vframes) / max(1.0, fps), 2)
    return bytes(out), vinfo


def extract_swf_video_to_mp4(
    swf_path: str,
    data_root: str,
    *,
    output_name: str = "",
    log: LogFn = print,
) -> Dict[str, Any]:
    """Extract embedded Flash video stream (+ optional embedded MP3 sound) from an old-F SWF into H.264/AAC MP4."""
    if not os.path.isfile(swf_path):
        raise SeerPlanVideoError(f"找不到 SWF 文件：{swf_path}")
    ffmpeg = find_ffmpeg_exe()
    if not ffmpeg:
        raise SeerPlanVideoError("本机未检测到 ffmpeg，无法将 Flash H.263 视频流转封装为 MP4（可先安装 ffmpeg）")

    flv_bytes, vinfo = _extract_flv_from_swf(swf_path)
    out_dir = swf_extracted_video_dir(data_root)
    os.makedirs(out_dir, exist_ok=True)
    stem = re.sub(r'[\\/:*?"<>|]+', "_", output_name.strip() or os.path.splitext(os.path.basename(swf_path))[0])
    out_mp4 = os.path.join(out_dir, f"{stem}.mp4")

    # Also detect any embedded sound in this SWF (e.g. 4643.swf / 4644.swf author-made audio!)
    media = sfx.inspect_swf_media(swf_path)
    sound_wav = None
    sound_delay_ms = 0
    with tempfile.TemporaryDirectory(prefix="swf_v2mp4_") as td:
        flv_fp = os.path.join(td, "video.flv")
        with open(flv_fp, "wb") as f:
            f.write(flv_bytes)

        # Prefer exact StartSound inside the same video sprite (e.g. 4643.swf sp#555 cid=551!)
        spr_snds = vinfo.get("sprite_sounds") or []
        if spr_snds and media.get("sounds"):
            snd_by_cid = {int(s["cid"]): s for s in media["sounds"]}
            for f_idx, scid in spr_snds:
                s_item = snd_by_cid.get(int(scid))
                raw_aud = (s_item.get("bytes") or s_item.get("raw_audio")) if s_item else None
                if s_item and raw_aud:
                    try:
                        pcm, sr, ch, _ = sfx.decode_audio_to_pcm16(
                            raw_aud, ext_hint=s_item.get("ext") or ".mp3"
                        )
                        wav_out = os.path.join(td, f"spr_snd_{scid}.wav")
                        with open(wav_out, "wb") as wf:
                            wf.write(sfx._encode_wav_bytes(pcm, sr, ch))
                        sound_wav = wav_out
                        sound_delay_ms = int(round((int(f_idx) / max(1.0, float(vinfo.get("fps", 25.0)))) * 1000.0))
                        break
                    except Exception:
                        pass

        # Fallback: check if SWF has an action sound; trim leading silence & compute delay relative to video start!
        v_start = int(vinfo.get("video_start_frame", 0) or 0)
        if not sound_wav:
            act_wavs = sfx.extract_swf_action_wavs(swf_path, os.path.join(td, "aud"))
            if act_wavs:
                pick_key = next(
                    (k for k in act_wavs.keys() if k.startswith("moves_")),
                    next((k for k in ("sa", "attack", "cp") if k in act_wavs), next(iter(act_wavs.keys()))),
                )
                raw_wav = act_wavs[pick_key]["wav_path"]
                pcm, sr, ch, _ = sfx.decode_audio_file_to_pcm16(raw_wav)
                pcm_t, _ = sfx.trim_pcm16_silence(pcm, sr, ch, threshold=320, tail_threshold=500, pad_ms=15)
                trim_fp = os.path.join(td, "act_trimmed.wav")
                with open(trim_fp, "wb") as wf:
                    wf.write(sfx._encode_wav_bytes(pcm_t, sr, ch))
                sound_wav = trim_fp
                tf = int(act_wavs[pick_key].get("trigger_frame", 0) or 0)
                rel_f = max(0, tf - v_start) if v_start > 0 else 0
                sound_delay_ms = int(round((rel_f / 30.0) * 1000.0))

        cmd = [ffmpeg, "-y", "-i", flv_fp]
        if sound_wav and os.path.isfile(sound_wav):
            cmd.extend(["-i", sound_wav])
            if sound_delay_ms > 40:
                cmd.extend(["-af", f"adelay={sound_delay_ms}|{sound_delay_ms}"])
            cmd.extend(["-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", "128k"])
        else:
            cmd.extend(["-an"])
        # Render at silky 30fps (matches original SeerPlan 3.0s timing instead of slow 21-25fps Flash)
        cmd.extend(
            [
                "-vf",
                "setpts=N/(30*TB),scale=trunc(iw/2)*2:trunc(ih/2)*2",
                "-r",
                "30",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-preset",
                "fast",
                "-crf",
                "18",
                "-movflags",
                "+faststart",
                out_mp4,
            ]
        )
        p = subprocess.run(cmd, capture_output=True, creationflags=_WIN_NO_WINDOW)
        if p.returncode != 0 or not os.path.isfile(out_mp4):
            err = p.stderr.decode("utf-8", errors="replace")
            raise SeerPlanVideoError(f"ffmpeg 转码失败 (rc={p.returncode})：{err[-300:]}")

    meta = parse_mp4_basic_info(out_mp4)
    # Also try guessing target_pid from SWF filename (e.g. `4643.swf` or `3437（完整版）.swf`)
    m_pid = re.match(r"^(\d+)", os.path.basename(swf_path))
    guessed_pid = m_pid.group(1) if m_pid else ""
    log(
        f"[SWF视频提取] {os.path.basename(swf_path)} -> {os.path.basename(out_mp4)} "
        f"({meta['size_bytes']//1024} KB, {meta['width']}x{meta['height']}, {meta['duration']}s, "
        f"{'含原声音轨' if meta['has_audio'] else '无音轨'})"
    )
    return {
        "mp4_path": out_mp4,
        "filename": os.path.basename(out_mp4),
        "guessed_pid": guessed_pid,
        "has_audio": meta["has_audio"],
        "duration": meta["duration"],
        "width": meta["width"],
        "height": meta["height"],
        "size_bytes": meta["size_bytes"],
        "source_video_info": vinfo,
        "media_summary": {
            "sound_count": len(media.get("sounds") or []),
            "video_count": len(media.get("videos") or []),
        },
    }


def render_speed_adjusted_mp4(
    mp4_path: str,
    data_root: str,
    speed: float,
    *,
    extra_audio_path: str = "",
    audio_delay_sec: float = 0.0,
    keep_orig_audio: bool = True,
    log: LogFn = print,
) -> str:
    """Create a smooth speed-adjusted MP4 (with pitch-preserving `atempo` audio and optional custom voice/BGM mix)."""
    spd = max(0.5, min(2.5, float(speed or 1.0)))
    extra_ap = str(extra_audio_path or "").strip()
    has_extra = bool(extra_ap and os.path.isfile(extra_ap))
    delay_ms = max(0, int(round(float(audio_delay_sec or 0.0) * 1000.0)))
    if abs(spd - 1.0) < 0.02 and not has_extra:
        return mp4_path
    ffmpeg = find_ffmpeg_exe()
    if not ffmpeg:
        if has_extra:
            raise SeerPlanVideoError("未找到 ffmpeg，无法为大招叠加自定义语音/BGM")
        return mp4_path

    out_dir = os.path.join(seerplan_cache_dir(data_root), "_speed_cache")
    os.makedirs(out_dir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(mp4_path))[0]
    tag = f"{spd:.2f}".replace(".", "p")
    src_mtime = os.path.getmtime(mp4_path)
    if has_extra:
        ah = hashlib.md5(
            f"{os.path.abspath(extra_ap)}|{os.path.getmtime(extra_ap)}|{delay_ms}|{int(bool(keep_orig_audio))}".encode("utf-8")
        ).hexdigest()[:8]
        out_mp4 = os.path.join(out_dir, f"{stem}_x{tag}_aud_{ah}.mp4")
        latest_mtime = max(src_mtime, os.path.getmtime(extra_ap))
    else:
        out_mp4 = os.path.join(out_dir, f"{stem}_x{tag}.mp4")
        latest_mtime = src_mtime

    if os.path.isfile(out_mp4) and os.path.getmtime(out_mp4) >= latest_mtime and os.path.getsize(out_mp4) > 4096:
        return out_mp4

    meta = parse_mp4_basic_info(mp4_path)
    orig_has_audio = bool(meta.get("has_audio"))
    vf_expr = f"setpts=PTS/{spd:.4f},scale=trunc(iw/2)*2:trunc(ih/2)*2"

    cmd = [ffmpeg, "-y", "-i", mp4_path]
    if has_extra:
        cmd.extend(["-i", extra_ap])
        atempo_orig = f"atempo={spd:.4f}" if spd <= 2.0 else f"atempo=2.0,atempo={(spd / 2.0):.4f}"
        extra_chain = f"[1:a]aresample=48000,aformat=channel_layouts=stereo"
        if delay_ms > 0:
            extra_chain += f",adelay={delay_ms}|{delay_ms}"
        extra_chain += "[ea]"
        if orig_has_audio and keep_orig_audio:
            filt = (
                f"[0:v]{vf_expr}[v];"
                f"[0:a]{atempo_orig},aresample=48000,aformat=channel_layouts=stereo[oa];"
                f"{extra_chain};"
                f"[oa][ea]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[aout]"
            )
        else:
            filt = f"[0:v]{vf_expr}[v];{extra_chain}"
            # Map ea directly and truncate to video duration via -shortest
        if orig_has_audio and keep_orig_audio:
            cmd.extend(["-filter_complex", filt, "-map", "[v]", "-map", "[aout]", "-r", "30", "-c:a", "aac", "-b:a", "128k"])
        else:
            cmd.extend(["-filter_complex", filt, "-map", "[v]", "-map", "[ea]", "-r", "30", "-c:a", "aac", "-b:a", "128k", "-shortest"])
    else:
        cmd.extend(["-vf", vf_expr, "-r", "30"])
        if orig_has_audio:
            af = f"atempo={spd:.4f}" if spd <= 2.0 else f"atempo=2.0,atempo={(spd / 2.0):.4f}"
            cmd.extend(["-af", af, "-c:a", "aac", "-b:a", "128k"])
        else:
            cmd.extend(["-an"])

    cmd.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "fast", "-crf", "18", "-movflags", "+faststart", out_mp4])
    p = subprocess.run(cmd, capture_output=True, creationflags=_WIN_NO_WINDOW)
    if p.returncode != 0 or not os.path.isfile(out_mp4):
        if has_extra:
            err = p.stderr.decode("utf-8", errors="replace")[-260:]
            raise SeerPlanVideoError(f"叠音转码失败：{err}")
        return mp4_path
    log(
        f"[赛尔计划影院] 已生成 {spd:g}x 大招"
        + (f"（叠加音频 {os.path.basename(extra_ap)}）" if has_extra else "")
        + f"：{os.path.basename(out_mp4)}"
    )
    return out_mp4
