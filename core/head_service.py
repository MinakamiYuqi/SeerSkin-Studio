"""Local head texture extraction, cross-format texture swap & 200x200 PNG injection."""

from __future__ import annotations

import io
import os
from typing import Dict, Optional, Tuple

from PIL import Image
import UnityPy
from UnityPy.enums import TextureFormat

from . import yoo_manifest as ym

HEAD_PKG = "DefaultPackage"
HEAD_ASSET_FMT = "Assets/Art/Ui/assets/pet/head/%s.png"


def _find_ress_entry(env) -> Tuple[Optional[str], Optional[object]]:
    """Locate the .resS stream entry inside a loaded UnityPy BundleFile."""
    files = getattr(env.file, "files", None)
    if not isinstance(files, dict):
        return None, None
    for k, v in files.items():
        if str(k).lower().endswith(".ress"):
            return k, v
    return None, None


def _read_ress_bytes(entry) -> bytes:
    if isinstance(entry, (bytes, bytearray, memoryview)):
        return bytes(entry)
    if hasattr(entry, "bytes"):
        return bytes(entry.bytes)
    if hasattr(entry, "save"):
        return bytes(entry.save())
    if hasattr(entry, "Length") and hasattr(entry, "Position"):
        old = entry.Position
        entry.Position = 0
        raw = entry.read_bytes(entry.Length)
        entry.Position = old
        return bytes(raw)
    raise TypeError(f"Unsupported resS entry type: {type(entry)}")


def _write_ress_bytes(env, ress_key: str, new_data: bytes) -> None:
    """Update resS stream bytes in place on UnityPy's BundleFile (preserving flags/attrs)."""
    from UnityPy.streams import EndianBinaryReader

    existing = env.file.files[ress_key]
    flags = getattr(existing, "flags", 0)
    if hasattr(existing, "bytes") and not isinstance(existing, EndianBinaryReader):
        existing.bytes = new_data
        return
    reader = EndianBinaryReader(new_data)
    reader.flags = flags
    if hasattr(existing, "name"):
        reader.name = existing.name
    env.file.files[ress_key] = reader


def _sync_sprite_rect(env, tex_name: str, tex_path_id: int, width: int, height: int) -> None:
    """Update Sprite m_Rect, zero textureRectOffset, and reset Tight-Mesh to a clean 4-vertex FullRect quad."""
    import struct as _struct

    w = float(width)
    h = float(height)
    for obj in env.objects:
        if obj.type.name != "Sprite":
            continue
        sp = obj.read()
        rd = getattr(sp, "m_RD", None)
        rd_tex = getattr(rd, "texture", None)
        pid_match = rd_tex is not None and getattr(rd_tex, "path_id", None) == tex_path_id
        if sp.m_Name == tex_name or pid_match:
            sp.m_Rect.x = 0.0
            sp.m_Rect.y = 0.0
            sp.m_Rect.width = w
            sp.m_Rect.height = h
            if hasattr(sp, "m_Offset"):
                sp.m_Offset.x = 0.0
                sp.m_Offset.y = 0.0
            if rd is not None:
                if hasattr(rd, "textureRect"):
                    rd.textureRect.x = 0.0
                    rd.textureRect.y = 0.0
                    rd.textureRect.width = w
                    rd.textureRect.height = h
                if hasattr(rd, "textureRectOffset"):
                    rd.textureRectOffset.x = 0.0
                    rd.textureRectOffset.y = 0.0
                ppu = float(getattr(sp, "m_PixelsToUnits", 100.0) or 100.0)
                if hasattr(rd, "uvTransform"):
                    rd.uvTransform.x = ppu
                    rd.uvTransform.y = w * 0.5
                    rd.uvTransform.z = ppu
                    rd.uvTransform.w = h * 0.5
                # Rebuild standard 4-vertex FullRect quad when sprite has Stream0(pos3)+Stream1(uv2) Tight-Mesh
                vd = getattr(rd, "m_VertexData", None)
                submeshes = getattr(rd, "m_SubMeshes", None)
                if vd is not None and submeshes and len(submeshes) == 1:
                    ch = getattr(vd, "m_Channels", None) or []
                    if (
                        len(ch) >= 5
                        and ch[0].stream == 0
                        and ch[0].dimension == 3
                        and ch[4].stream == 1
                        and ch[4].dimension == 2
                    ):
                        px = float(getattr(getattr(sp, "m_Pivot", None), "x", 0.5))
                        py = float(getattr(getattr(sp, "m_Pivot", None), "y", 0.5))
                        x0 = (-w * px) / ppu
                        x1 = (w * (1.0 - px)) / ppu
                        y0 = (-h * py) / ppu
                        y1 = (h * (1.0 - py)) / ppu
                        # Stream 0: 4 x float3 (48 bytes, already 16-byte aligned)
                        pos_bytes = _struct.pack(
                            "<12f",
                            x0, y1, 0.0,
                            x1, y1, 0.0,
                            x0, y0, 0.0,
                            x1, y0, 0.0,
                        )
                        # Stream 1: 4 x float2 UV (32 bytes)
                        uv_bytes = _struct.pack(
                            "<8f",
                            0.0, 1.0,
                            1.0, 1.0,
                            0.0, 0.0,
                            1.0, 0.0,
                        )
                        vd.m_VertexCount = 4
                        vd.m_DataSize = pos_bytes + uv_bytes
                        rd.m_IndexBuffer = list(_struct.pack("<6H", 0, 1, 2, 2, 1, 3))
                        sm0 = submeshes[0]
                        sm0.firstByte = 0
                        sm0.indexCount = 6
                        sm0.baseVertex = 0
                        sm0.firstVertex = 0
                        sm0.vertexCount = 4
            sp.save()


def extract_head_png_from_bundle(bundle_bytes: bytes, pid: str) -> Optional[bytes]:
    """Read a pet head Texture2D from a DefaultPackage head bundle as PNG bytes."""
    env = UnityPy.load(bundle_bytes)
    target = str(pid)
    for obj in env.objects:
        if obj.type.name != "Texture2D":
            continue
        tex = obj.read()
        if tex.m_Name == target:
            img = tex.image
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            return buf.getvalue()
    return None


def extract_head_png_from_game(
    game_root: str,
    pid: str,
    manifest: Optional[ym.ParsedManifest] = None,
) -> Optional[bytes]:
    """Read pet head PNG directly from local game DefaultPackage cache."""
    if manifest is None:
        _, _, _, _, manifest = ym.load_package_manifest(game_root, HEAD_PKG)
    _, cdir = ym.package_dirs(game_root, HEAD_PKG)
    hit = manifest.find_asset(HEAD_ASSET_FMT % str(pid))
    if not hit:
        return None
    _, bundle = hit
    _, dpath, _ = ym.bundle_cache_paths(cdir, bundle.fhash)
    if not os.path.isfile(dpath):
        return None
    with open(dpath, "rb") as f:
        return extract_head_png_from_bundle(f.read(), str(pid))


def _write_texture_raw_to_env(
    env,
    target_name: str,
    raw_pixels: bytes,
    width: int,
    height: int,
    tex_format: int,
    mip_count: int = 1,
) -> bool:
    """Replace one Texture2D's pixel payload inside env (resS-aware) and sync its Sprite."""
    ress_key, ress_entry = _find_ress_entry(env)
    target_obj = None
    target_tex = None
    for obj in env.objects:
        if obj.type.name != "Texture2D":
            continue
        t = obj.read()
        if t.m_Name == target_name:
            target_obj = obj
            target_tex = t
            break

    if target_tex is None or target_obj is None:
        return False

    old_sd = getattr(target_tex, "m_StreamData", None)
    old_path = getattr(old_sd, "path", "") if old_sd else ""
    old_off = int(getattr(old_sd, "offset", 0)) if old_sd else 0
    old_size = int(getattr(old_sd, "size", 0)) if old_sd else 0

    if ress_key is not None and ress_entry is not None and old_sd is not None:
        ress_data = bytearray(_read_ress_bytes(ress_entry))
        if old_path and old_size == len(raw_pixels) and old_off + old_size <= len(ress_data):
            # Exact in-place overwrite (zero bundle growth, preserves every other texture)
            ress_data[old_off : old_off + old_size] = raw_pixels
            new_off = old_off
            new_path = old_path
        else:
            # Append to resS tail (zero impact on all other textures' offsets)
            new_off = len(ress_data)
            ress_data.extend(raw_pixels)
            cab_prefix = ress_key.rsplit(".", 1)[0]
            new_path = old_path if old_path else f"archive:/{cab_prefix}/{ress_key}"

        _write_ress_bytes(env, ress_key, bytes(ress_data))
        target_tex.m_StreamData.offset = new_off
        target_tex.m_StreamData.size = len(raw_pixels)
        target_tex.m_StreamData.path = new_path
        target_tex.image_data = b""
    else:
        # Embedded texture fallback
        if old_sd is not None:
            target_tex.m_StreamData.offset = 0
            target_tex.m_StreamData.size = 0
            target_tex.m_StreamData.path = ""
        target_tex.image_data = raw_pixels

    target_tex.m_Width = int(width)
    target_tex.m_Height = int(height)
    target_tex.m_CompleteImageSize = len(raw_pixels)
    target_tex.m_TextureFormat = int(tex_format)
    if hasattr(target_tex, "m_MipCount"):
        target_tex.m_MipCount = int(mip_count)
    target_tex.save()

    _sync_sprite_rect(env, target_name, target_obj.path_id, width, height)
    return True


def swap_heads_in_bundle(
    target_bundle_bytes: bytes,
    replacements: Dict[str, Tuple[bytes, str]],
) -> bytes:
    """Replace one or more head textures inside target_bundle_bytes.

    replacements: {target_head_name: (source_bundle_bytes, source_head_name)}
    Supports both same-format (in-place resS overwrite) and cross-format sync.
    """
    # Extract source textures first
    src_cache: Dict[int, object] = {}
    extracted: Dict[str, Tuple[bytes, int, int, int, int]] = {}
    for tname, (src_bytes, sname) in replacements.items():
        key = id(src_bytes)
        senv = src_cache.get(key)
        if senv is None:
            senv = UnityPy.load(src_bytes)
            src_cache[key] = senv
        found = None
        for obj in senv.objects:
            if obj.type.name != "Texture2D":
                continue
            st = obj.read()
            if st.m_Name == sname:
                found = st
                break
        if found is None:
            raise ValueError(f"Source head texture '{sname}' not found in source bundle")
        raw_px = bytes(found.get_image_data())
        mip = int(getattr(found, "m_MipCount", 1) or 1)
        extracted[tname] = (raw_px, int(found.m_Width), int(found.m_Height), int(found.m_TextureFormat), mip)

    tenv = UnityPy.load(target_bundle_bytes)
    for tname, (raw_px, w, h, fmt, mip) in extracted.items():
        ok = _write_texture_raw_to_env(tenv, tname, raw_px, w, h, fmt, mip)
        if not ok:
            raise ValueError(f"Target head texture '{tname}' not found in target bundle")

    return bytes(tenv.file.save(packer="lz4"))


def inject_png_into_head_bundle(
    target_bundle_bytes: bytes,
    target_name: str,
    png_bytes: bytes,
    target_size: Tuple[int, int] = (200, 200),
) -> bytes:
    """Encode arbitrary PNG as 200x200 RGBA32 into target head bundle (.resS) & sync Sprite."""
    with Image.open(io.BytesIO(png_bytes)) as im0:
        im = im0.convert("RGBA")
        if im.size != target_size:
            im = im.resize(target_size, Image.Resampling.LANCZOS)
        # Unity Texture2D stores rows bottom-to-top
        im_flipped = im.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        raw_rgba = im_flipped.tobytes("raw", "RGBA")
        w, h = im_flipped.size

    tenv = UnityPy.load(target_bundle_bytes)
    ok = _write_texture_raw_to_env(
        tenv,
        target_name=str(target_name),
        raw_pixels=raw_rgba,
        width=w,
        height=h,
        tex_format=int(TextureFormat.RGBA32),
        mip_count=1,
    )
    if not ok:
        raise ValueError(f"Target head texture '{target_name}' not found in target bundle")
    return bytes(tenv.file.save(packer="lz4"))
