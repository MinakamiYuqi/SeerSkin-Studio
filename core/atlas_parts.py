"""Exact UV-based atlas part splitter & lossless re-assembler (FTRuntime / Spine / Alpha fallback)."""

from __future__ import annotations

from collections import deque
from datetime import datetime
import hashlib
import os
import re
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from PIL import Image
import UnityPy

from . import game_env as ge
from . import yoo_manifest as ym

LogFn = Callable[[str], None]
PET_PKG = "PetAnimPackage"
PET_PREFAB_FMT = "Assets/Pets/%s.prefab"


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _unpack_ft_uv(val: int) -> Tuple[float, float]:
    """FlashTools packs u in high 16 bits, v in low 16 bits."""
    return ((val >> 16) & 0xFFFF) / 65535.0, (val & 0xFFFF) / 65535.0


def _extract_ftruntime_rects(
    env, tex_w: int, tex_h: int
) -> List[Dict[str, Any]]:
    """Extract exact pixel-accurate UV rectangles from SwfClipAsset Sequences."""
    rect_seqs: Dict[Tuple[int, int, int, int], Set[str]] = {}
    for obj in env.objects:
        if obj.type.name != "MonoBehaviour":
            continue
        try:
            tr = obj.read_typetree()
        except Exception:
            continue
        if not isinstance(tr, dict) or "Sequences" not in tr:
            continue
        for seq in tr.get("Sequences") or []:
            sname = str(seq.get("Name") or "")
            for fr in seq.get("Frames") or []:
                uvs = (fr.get("MeshData") or {}).get("UVs") or []
                for i in range(0, len(uvs) - 1, 2):
                    u0, v0 = _unpack_ft_uv(int(uvs[i]))
                    u1, v1 = _unpack_ft_uv(int(uvs[i + 1]))
                    x0 = max(0, min(tex_w, int(round(min(u0, u1) * tex_w))))
                    x1 = max(0, min(tex_w, int(round(max(u0, u1) * tex_w))))
                    # Unity V=0 is bottom, PIL Y=0 is top
                    y0 = max(0, min(tex_h, int(round((1.0 - max(v0, v1)) * tex_h))))
                    y1 = max(0, min(tex_h, int(round((1.0 - min(v0, v1)) * tex_h))))
                    if x1 - x0 >= 4 and y1 - y0 >= 4:
                        rect_seqs.setdefault((x0, y0, x1, y1), set()).add(sname)

    parts: List[Dict[str, Any]] = []
    for (x0, y0, x1, y1), seqs in rect_seqs.items():
        seq_list = sorted(s for s in seqs if s)
        is_body = any(s.lower() in ("standby", "idle", "normal", "wait") for s in seq_list)
        parts.append(
            {
                "name": "",
                "group": "body" if is_body else "fx",
                "rect": [x0, y0, x1, y1],
                "seqs": seq_list,
                "rotate": 0,
            }
        )
    # Sort: body parts first, then largest area first
    parts.sort(
        key=lambda p: (
            0 if p["group"] == "body" else 1,
            -((p["rect"][2] - p["rect"][0]) * (p["rect"][3] - p["rect"][1])),
        )
    )
    return parts


def _parse_spine_atlas_text(atlas_text: str) -> Dict[str, List[Dict[str, Any]]]:
    """Parse Spine .atlas file into {page_stem_lower: [part_dicts]}."""
    pages: Dict[str, List[Dict[str, Any]]] = {}
    cur_page = ""
    cur_region: Optional[Dict[str, Any]] = None

    def flush():
        nonlocal cur_region
        if cur_region and cur_page and "rect" in cur_region:
            pages.setdefault(cur_page, []).append(cur_region)
        cur_region = None

    for raw_line in atlas_text.splitlines():
        line = raw_line.rstrip("\r\n")
        if not line.strip():
            flush()
            cur_page = ""
            continue
        if not line.startswith(" ") and not line.startswith("\t"):
            if "." in line and line.strip().lower().endswith((".png", ".jpg", ".webp")):
                flush()
                cur_page = os.path.splitext(os.path.basename(line.strip()))[0].lower()
            elif cur_page:
                flush()
                cur_region = {
                    "name": line.strip(),
                    "group": "body",
                    "seqs": ["spine"],
                    "rotate": 0,
                }
        elif cur_region is not None and ":" in line:
            k, v = [s.strip() for s in line.split(":", 1)]
            kl = k.lower()
            if kl == "xy":
                xs = [int(x.strip()) for x in v.split(",")]
                cur_region["_xy"] = (xs[0], xs[1])
            elif kl == "size":
                ss = [int(x.strip()) for x in v.split(",")]
                cur_region["_size"] = (ss[0], ss[1])
            elif kl == "bounds":
                bs = [int(x.strip()) for x in v.split(",")]
                cur_region["_xy"] = (bs[0], bs[1])
                cur_region["_size"] = (bs[2], bs[3])
            elif kl == "rotate":
                if v.lower() == "true":
                    cur_region["rotate"] = 90
                elif v.isdigit():
                    cur_region["rotate"] = int(v)
            if "_xy" in cur_region and "_size" in cur_region:
                x, y = cur_region["_xy"]
                rw, rh = cur_region["_size"]
                if cur_region.get("rotate") in (90, 270):
                    rw, rh = rh, rw
                cur_region["rect"] = [x, y, x + rw, y + rh]
    flush()
    return pages


def _extract_alpha_fallback_rects(im: Image.Image) -> List[Dict[str, Any]]:
    """Fallback connected-component splitter without dilation (for non-Swf/non-Spine atlases)."""
    w, h = im.size
    scale = max(1, max(w, h) // 1024)
    sw, sh = w // scale, h // scale
    alpha = im.getchannel("A").resize((sw, sh), Image.Resampling.BILINEAR)
    raw = alpha.point(lambda v: 255 if v > 16 else 0).tobytes()
    visited = bytearray(sw * sh)
    parts: List[Dict[str, Any]] = []

    for y in range(sh):
        roff = y * sw
        for x in range(sw):
            idx = roff + x
            if raw[idx] and not visited[idx]:
                visited[idx] = 1
                q = deque([(x, y)])
                minx = maxx = x
                miny = maxy = y
                area = 0
                while q:
                    cx, cy = q.popleft()
                    area += 1
                    if cx < minx:
                        minx = cx
                    if cx > maxx:
                        maxx = cx
                    if cy < miny:
                        miny = cy
                    if cy > maxy:
                        maxy = cy
                    for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                        if 0 <= nx < sw and 0 <= ny < sh:
                            nidx = ny * sw + nx
                            if raw[nidx] and not visited[nidx]:
                                visited[nidx] = 1
                                q.append((nx, ny))
                if area >= 25:
                    x0 = max(0, minx * scale)
                    y0 = max(0, miny * scale)
                    x1 = min(w, (maxx + 1) * scale)
                    y1 = min(h, (maxy + 1) * scale)
                    parts.append(
                        {
                            "name": "",
                            "group": "body",
                            "rect": [x0, y0, x1, y1],
                            "seqs": [],
                            "rotate": 0,
                        }
                    )
    parts.sort(key=lambda p: -((p["rect"][2] - p["rect"][0]) * (p["rect"][3] - p["rect"][1])))
    return parts


def split_pet_atlas_parts(
    game_root: str,
    data_root: str,
    pid: str,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Split a pet's PetAnimPackage atlas(es) into individual part PNGs using exact UV/Spine metadata."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise RuntimeError("游戏目录无效")
    pid_s = str(int(str(pid).strip()))
    _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
    _, pet_cdir = ym.package_dirs(norm, PET_PKG)
    hit = pet_m.find_asset(PET_PREFAB_FMT % pid_s)
    if not hit:
        raise RuntimeError(f"PetAnimPackage 中未找到精灵 #{pid_s}")
    _, bundle = hit
    _, dpath, _ = ym.bundle_cache_paths(pet_cdir, bundle.fhash)
    if not os.path.isfile(dpath):
        raise RuntimeError(f"本地缺少精灵 #{pid_s} 缓存包，请先在游戏图鉴查看一次")

    with open(dpath, "rb") as f:
        env = UnityPy.load(f.read())

    # Collect Texture2Ds and optional Spine .atlas TextAsset
    textures: List[Tuple[str, str, Image.Image]] = []
    spine_pages: Dict[str, List[Dict[str, Any]]] = {}
    for obj in env.objects:
        if obj.type.name == "Texture2D":
            d = obj.read()
            textures.append((d.m_Name, str(obj.path_id), d.image.convert("RGBA")))
        elif obj.type.name == "TextAsset":
            d = obj.read()
            if "atlas" in str(d.m_Name).lower():
                try:
                    parsed = _parse_spine_atlas_text(str(d.m_Script))
                    spine_pages.update(parsed)
                except Exception:
                    pass

    if not textures:
        raise RuntimeError(f"精灵 #{pid_s} 模型包中不含 Texture2D 贴图")

    out_dir = os.path.join(data_root, "exports", f"pet_{pid_s}_parts")
    parts_subdir = os.path.join(out_dir, "parts")
    os.makedirs(parts_subdir, exist_ok=True)
    # Clean old part PNGs so stale files don't confuse users
    for fn in os.listdir(parts_subdir):
        if fn.lower().endswith(".png"):
            try:
                os.remove(os.path.join(parts_subdir, fn))
            except OSError:
                pass

    base_atlases: Dict[str, str] = {}
    exported_parts: List[Dict[str, Any]] = []
    method = "alpha"

    body_idx = 0
    fx_idx = 0

    for tex_name, path_id, atlas_im in textures:
        safe_tex = re.sub(r'[<>:"/\\|?*]', "_", tex_name or f"tex_{path_id}")
        base_path = os.path.join(out_dir, f"base_{safe_tex}.png")
        atlas_im.save(base_path, format="PNG")
        base_atlases[tex_name] = base_path

        w, h = atlas_im.size
        raw_parts: List[Dict[str, Any]] = []

        # Strategy 1: Spine .atlas
        sp_hit = spine_pages.get(tex_name.lower())
        if sp_hit:
            raw_parts = sp_hit
            method = "spine_atlas"
        else:
            # Strategy 2: FTRuntime SwfClipAsset exact UV table
            ft_parts = _extract_ftruntime_rects(env, w, h)
            if ft_parts:
                raw_parts = ft_parts
                method = "ftruntime_uv"
            else:
                # Strategy 3: Alpha fallback
                raw_parts = _extract_alpha_fallback_rects(atlas_im)
                method = "alpha_cc"

        for p in raw_parts:
            x0, y0, x1, y1 = p["rect"]
            x0, y0 = max(0, x0), max(0, y0)
            x1, y1 = min(w, x1), min(h, y1)
            if x1 <= x0 or y1 <= y0:
                continue
            crop = atlas_im.crop((x0, y0, x1, y1))
            if crop.getbbox() is None:
                continue  # skip completely transparent tile

            grp = p.get("group", "body")
            pw, ph = x1 - x0, y1 - y0
            if p.get("name"):
                clean_nm = re.sub(r'[<>:"/\\|?*]', "_", p["name"])
                fname = f"{clean_nm}_{pw}x{ph}.png"
                part_id = clean_nm
            else:
                if grp == "body":
                    body_idx += 1
                    part_id = f"body_{body_idx:02d}"
                else:
                    fx_idx += 1
                    part_id = f"fx_{fx_idx:03d}"
                fname = f"{part_id}_{pw}x{ph}.png"

            # Avoid filename collision across pages
            fpath = os.path.join(parts_subdir, fname)
            if os.path.exists(fpath):
                fname = f"{part_id}_{x0}_{y0}_{pw}x{ph}.png"
                fpath = os.path.join(parts_subdir, fname)

            crop.save(fpath, format="PNG")
            orig_sha = _sha256_file(fpath)

            exported_parts.append(
                {
                    "id": part_id,
                    "filename": fname,
                    "file": fpath,
                    "group": grp,
                    "tex_name": tex_name,
                    "rect": [x0, y0, x1, y1],
                    "width": pw,
                    "height": ph,
                    "seqs": p.get("seqs", []),
                    "orig_sha256": orig_sha,
                    "modified": False,
                }
            )

    meta = {
        "pid": pid_s,
        "bundle_name": bundle.name,
        "method": method,
        "out_dir": out_dir,
        "parts_dir": parts_subdir,
        "base_atlases": base_atlases,
        "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "parts": exported_parts,
    }
    ge.atomic_write_json(os.path.join(out_dir, "parts_meta.json"), meta)

    body_cnt = sum(1 for p in exported_parts if p["group"] == "body")
    fx_cnt = len(exported_parts) - body_cnt
    log(
        f"[部件拆解] 精灵 #{pid_s} ({method}) 拆出 {len(exported_parts)} 个独立部件（本体核心 {body_cnt} + 特效 {fx_cnt}）-> {parts_subdir}"
    )
    return meta


def load_pet_parts_status(data_root: str, pid: str) -> Optional[Dict[str, Any]]:
    """Load existing parts_meta.json and refresh modified flags by SHA-256."""
    pid_s = str(int(str(pid).strip()))
    meta_path = os.path.join(data_root, "exports", f"pet_{pid_s}_parts", "parts_meta.json")
    meta = ge.read_json(meta_path, None)
    if not meta:
        return None
    for p in meta.get("parts", []):
        fp = p.get("file", "")
        if os.path.isfile(fp):
            p["modified"] = _sha256_file(fp) != p.get("orig_sha256")
        else:
            p["modified"] = False
    return meta


def rebuild_atlases_from_parts(
    data_root: str,
    pid: str,
    *,
    force_all: bool = False,
    log: LogFn = print,
) -> Tuple[Dict[str, str], List[str]]:
    """Merge modified part PNGs back into full-resolution atlas PNG(s).

    Returns ({tex_name: rebuilt_atlas_png_path}, [modified_part_filenames]).
    """
    meta = load_pet_parts_status(data_root, pid)
    if not meta:
        raise RuntimeError(f"未找到精灵 #{pid} 的部件拆解记录，请先执行「一键拆解为独立部件」")

    modified_parts = [p for p in meta["parts"] if p.get("modified") or force_all]
    if not modified_parts:
        raise RuntimeError("未检测到任何已修改的部件 PNG（请先在部件目录修改并保存 PNG，或使用「替换」按钮）")

    by_tex: Dict[str, List[Dict[str, Any]]] = {}
    for p in modified_parts:
        by_tex.setdefault(p["tex_name"], []).append(p)

    out_dir = meta["out_dir"]
    rebuilt_map: Dict[str, str] = {}
    changed_names: List[str] = []

    for tex_name, plist in by_tex.items():
        base_path = meta["base_atlases"].get(tex_name)
        if not base_path or not os.path.isfile(base_path):
            raise RuntimeError(f"缺少原始底图备份：{base_path}")
        atlas = Image.open(base_path).convert("RGBA")
        for p in plist:
            fp = p["file"]
            if not os.path.isfile(fp):
                continue
            x0, y0, x1, y1 = p["rect"]
            tw, th = x1 - x0, y1 - y0
            with Image.open(fp) as pim0:
                pim = pim0.convert("RGBA")
                if pim.size != (tw, th):
                    pim = pim.resize((tw, th), Image.Resampling.LANCZOS)
            # Clear original UV box first so deleted pixels stay truly transparent, then paste new part
            clear_box = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
            atlas.paste(clear_box, (x0, y0))
            atlas.paste(pim, (x0, y0), pim)
            changed_names.append(p["filename"])
            log(f"[拼回部件] {p['filename']} -> ({x0},{y0},{x1},{y1})")

        safe_tex = re.sub(r'[<>:"/\\|?*]', "_", tex_name)
        rebuilt_path = os.path.join(out_dir, f"rebuilt_{safe_tex}.png")
        atlas.save(rebuilt_path, format="PNG")
        rebuilt_map[tex_name] = rebuilt_path

    log(f"[拼图完成] 共合并 {len(changed_names)} 个已修改部件回完整高清图集")
    return rebuilt_map, changed_names
