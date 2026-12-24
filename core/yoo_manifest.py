"""Pure-Python YooAsset 1.5.2 binary manifest parser, in-place patcher & cache helpers."""

from __future__ import annotations

import hashlib
import os
import struct
import threading
import zlib
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

YOO_MANIFEST_MAGIC = 0x00594F4F  # b"OOY\x00"
YOO_PACKAGES = (
    "PetAnimPackage",
    "DefaultPackage",
    "ConfigPackage",
    "FollowPackage",
    "StartupPackage",
)


@dataclass
class AssetRecord:
    address: str
    asset_path: str
    asset_guid: str
    bundle_id: int
    depend_ids: List[int]


@dataclass
class BundleRecord:
    index: int
    name: str
    unity_crc: int
    fhash: str
    fcrc: str
    fsize: int
    is_raw: bool
    load_method: int
    tags: List[str]
    ref_ids: List[int]
    off: int
    fhash_off: int
    fcrc_off: int
    fsize_off: int


@dataclass
class ParsedManifest:
    file_version: str
    enable_addressable: bool
    location_to_lower: bool
    include_asset_guid: bool
    output_name_style: int
    package_name: str
    package_version: str
    assets: List[Tuple[str, int]]
    bundles: List[BundleRecord]
    asset_records: List[AssetRecord] = field(default_factory=list)
    asset_by_path: Dict[str, int] = field(default_factory=dict)
    asset_by_lower: Dict[str, Tuple[str, int]] = field(default_factory=dict)
    asset_record_by_lower: Dict[str, AssetRecord] = field(default_factory=dict)
    bundle_by_name: Dict[str, BundleRecord] = field(default_factory=dict)

    def build_indexes(self) -> None:
        self.asset_by_path = {p: bid for p, bid in self.assets}
        self.asset_by_lower = {p.lower(): (p, bid) for p, bid in self.assets}
        self.asset_record_by_lower = {ar.asset_path.lower(): ar for ar in self.asset_records}
        self.bundle_by_name = {b.name: b for b in self.bundles}

    def find_asset_record(self, asset_path: str) -> Optional[AssetRecord]:
        return self.asset_record_by_lower.get(asset_path.lower())

    def find_asset(self, asset_path: str) -> Optional[Tuple[str, BundleRecord]]:
        bid = self.asset_by_path.get(asset_path)
        if bid is not None:
            return asset_path, self.bundles[bid]
        hit = self.asset_by_lower.get(asset_path.lower())
        if hit is not None:
            orig_path, bid2 = hit
            return orig_path, self.bundles[bid2]
        return None


class _Reader:
    __slots__ = ("data", "pos", "size")

    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0
        self.size = len(data)

    def u8(self) -> int:
        v = self.data[self.pos]
        self.pos += 1
        return v

    def u16(self) -> int:
        v = struct.unpack_from("<H", self.data, self.pos)[0]
        self.pos += 2
        return v

    def i32(self) -> int:
        v = struct.unpack_from("<i", self.data, self.pos)[0]
        self.pos += 4
        return v

    def u32(self) -> int:
        v = struct.unpack_from("<I", self.data, self.pos)[0]
        self.pos += 4
        return v

    def i64(self) -> int:
        v = struct.unpack_from("<q", self.data, self.pos)[0]
        self.pos += 8
        return v

    def read_str(self) -> str:
        n = self.u16()
        if n == 0:
            return ""
        s = self.data[self.pos : self.pos + n].decode("utf-8")
        self.pos += n
        return s

    def read_str_list(self) -> List[str]:
        cnt = self.u16()
        return [self.read_str() for _ in range(cnt)]

    def read_i32_list(self) -> List[int]:
        cnt = self.u16()
        if cnt == 0:
            return []
        vals = list(struct.unpack_from(f"<{cnt}i", self.data, self.pos))
        self.pos += cnt * 4
        return vals


def parse_manifest_bytes(raw: bytes) -> ParsedManifest:
    """Parse YooAsset 1.5.x binary PackageManifest bytes and record exact patch offsets."""
    r = _Reader(raw)
    magic = r.u32()
    if magic != YOO_MANIFEST_MAGIC:
        raise ValueError(f"Not a valid YooAsset manifest (magic=0x{magic:08x})")

    file_version = r.read_str()
    enable_addressable = bool(r.u8())
    location_to_lower = bool(r.u8())
    include_asset_guid = bool(r.u8())
    output_name_style = r.i32()
    package_name = r.read_str()
    package_version = r.read_str()

    asset_count = r.i32()
    assets: List[Tuple[str, int]] = []
    asset_records: List[AssetRecord] = []
    for _ in range(asset_count):
        addr = r.read_str() if enable_addressable else ""
        asset_path = r.read_str()
        guid = r.read_str() if include_asset_guid else ""
        bundle_id = r.i32()
        depend_ids = r.read_i32_list()
        assets.append((asset_path, bundle_id))
        asset_records.append(
            AssetRecord(
                address=addr,
                asset_path=asset_path,
                asset_guid=guid,
                bundle_id=bundle_id,
                depend_ids=depend_ids,
            )
        )

    bundle_count = r.i32()
    bundles: List[BundleRecord] = []
    for idx in range(bundle_count):
        off = r.pos
        bname = r.read_str()
        ucrc = r.u32()

        fhash_len = r.u16()
        fhash_off = r.pos
        fhash = raw[r.pos : r.pos + fhash_len].decode("utf-8")
        r.pos += fhash_len

        fcrc_len = r.u16()
        fcrc_off = r.pos
        fcrc = raw[r.pos : r.pos + fcrc_len].decode("utf-8")
        r.pos += fcrc_len

        fsize_off = r.pos
        fsize = r.i64()

        is_raw = bool(r.u8())
        load_method = r.u8()
        tags: List[str] = []
        ref_ids = r.read_i32_list()

        bundles.append(
            BundleRecord(
                index=idx,
                name=bname,
                unity_crc=ucrc,
                fhash=fhash,
                fcrc=fcrc,
                fsize=fsize,
                is_raw=is_raw,
                load_method=load_method,
                tags=tags,
                ref_ids=ref_ids,
                off=off,
                fhash_off=fhash_off,
                fcrc_off=fcrc_off,
                fsize_off=fsize_off,
            )
        )

    if r.pos != r.size:
        raise ValueError(
            f"Manifest trailing bytes detected: parsed {r.pos} / {r.size} ({package_name})"
        )

    manifest = ParsedManifest(
        file_version=file_version,
        enable_addressable=enable_addressable,
        location_to_lower=location_to_lower,
        include_asset_guid=include_asset_guid,
        output_name_style=output_name_style,
        package_name=package_name,
        package_version=package_version,
        assets=assets,
        bundles=bundles,
        asset_records=asset_records,
    )
    manifest.build_indexes()
    return manifest


def package_dirs(game_root: str, package: str) -> Tuple[str, str]:
    base = os.path.join(game_root, "Seer_Data", "yoo", package)
    return os.path.join(base, "ManifestFiles"), os.path.join(base, "CacheBundleFiles")


def locate_current_manifest(game_root: str, package: str) -> Tuple[str, str, str]:
    """Return (version, manifest_bytes_path, manifest_hash_path)."""
    mdir, _ = package_dirs(game_root, package)
    if not os.path.isdir(mdir):
        raise FileNotFoundError(f"Manifest directory not found: {mdir}")

    ver_file = os.path.join(mdir, f"PackageManifest_{package}.version")
    version = ""
    if os.path.isfile(ver_file):
        with open(ver_file, "r", encoding="utf-8-sig") as f:
            version = f.read().strip()

    if version:
        mp = os.path.join(mdir, f"PackageManifest_{package}_{version}.bytes")
        hp = os.path.join(mdir, f"PackageManifest_{package}_{version}.hash")
        if os.path.isfile(mp):
            return version, mp, hp

    # Fallback: pick newest PackageManifest_<pkg>_*.bytes
    prefix = f"PackageManifest_{package}_"
    candidates = [
        fn for fn in os.listdir(mdir) if fn.startswith(prefix) and fn.endswith(".bytes")
    ]
    if not candidates:
        raise FileNotFoundError(f"No manifest .bytes file in {mdir}")
    candidates.sort(key=lambda fn: os.path.getmtime(os.path.join(mdir, fn)), reverse=True)
    best = candidates[0]
    version = best[len(prefix) : -len(".bytes")]
    mp = os.path.join(mdir, best)
    hp = os.path.join(mdir, f"PackageManifest_{package}_{version}.hash")
    return version, mp, hp


_MANIFEST_CACHE_LOCK = threading.Lock()
_MANIFEST_CACHE: Dict[Tuple[str, int, int, str], Tuple[str, str, str, bytes, ParsedManifest]] = {}


def load_package_manifest(game_root: str, package: str) -> Tuple[str, str, str, bytes, ParsedManifest]:
    version, mp, hp = locate_current_manifest(game_root, package)
    st = os.stat(mp)
    hp_sig = ""
    if os.path.isfile(hp):
        try:
            with open(hp, "rb") as hf:
                hp_sig = hf.read(64).decode("ascii", errors="ignore").strip()
        except OSError:
            pass
    ckey = (os.path.abspath(mp), st.st_mtime_ns, st.st_size, hp_sig)
    with _MANIFEST_CACHE_LOCK:
        hit = _MANIFEST_CACHE.get(ckey)
        if hit is not None:
            return hit
    with open(mp, "rb") as f:
        raw = f.read()
    manifest = parse_manifest_bytes(raw)
    res = (version, mp, hp, raw, manifest)
    with _MANIFEST_CACHE_LOCK:
        # Evict any older cached entries for the same manifest path
        stale_keys = [k for k in _MANIFEST_CACHE.keys() if k[0] == ckey[0] and k != ckey]
        for sk in stale_keys:
            _MANIFEST_CACHE.pop(sk, None)
        _MANIFEST_CACHE[ckey] = res
    return res


def bundle_cache_paths(cache_dir: str, fhash: str) -> Tuple[str, str, str]:
    """Return (bundle_dir, __data_path, __info_path)."""
    bdir = os.path.join(cache_dir, fhash[:2], fhash)
    return bdir, os.path.join(bdir, "__data"), os.path.join(bdir, "__info")


def compute_md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest().lower()


def compute_crc32_hex(data: bytes) -> str:
    """YooAsset stores CRC32 as little-endian 4-byte hex string."""
    return struct.pack("<I", zlib.crc32(data) & 0xFFFFFFFF).hex()


def build_cache_info_bytes(fcrc: str, fsize: int) -> bytes:
    """Build exact 18-byte YooAsset CacheBundleFiles __info payload."""
    crc_bytes = fcrc.encode("ascii")
    if len(crc_bytes) != 8:
        raise ValueError(f"Expected 8-char ASCII CRC32, got {fcrc!r}")
    return struct.pack("<H", 8) + crc_bytes + struct.pack("<q", int(fsize))


def patch_manifest_bytes(
    raw: bytes,
    updates: List[Tuple[BundleRecord, str, str, int]],
) -> bytes:
    """In-place fixed-length patch of (bundle_record, new_fhash, new_fcrc, new_fsize)."""
    buf = bytearray(raw)
    for bundle, new_fhash, new_fcrc, new_fsize in updates:
        fh_b = new_fhash.lower().encode("ascii")
        fc_b = new_fcrc.lower().encode("ascii")
        if len(fh_b) != len(bundle.fhash):
            raise ValueError(
                f"Hash length mismatch for {bundle.name}: {len(fh_b)} != {len(bundle.fhash)}"
            )
        if len(fc_b) != len(bundle.fcrc):
            raise ValueError(
                f"CRC length mismatch for {bundle.name}: {len(fc_b)} != {len(bundle.fcrc)}"
            )
        buf[bundle.fhash_off : bundle.fhash_off + len(fh_b)] = fh_b
        buf[bundle.fcrc_off : bundle.fcrc_off + len(fc_b)] = fc_b
        struct.pack_into("<q", buf, bundle.fsize_off, int(new_fsize))
    return bytes(buf)


def rebuild_manifest_bytes(
    manifest: ParsedManifest,
    bundle_updates: Optional[Dict[str, Tuple[str, str, int]]] = None,
    asset_depend_updates: Optional[Dict[str, List[int]]] = None,
    extra_bundles: Optional[List[BundleRecord]] = None,
    extra_assets: Optional[List[AssetRecord]] = None,
    remove_bundle_names: Optional[set[str]] = None,
    remove_asset_paths_lower: Optional[set[str]] = None,
) -> bytes:
    """Serialize a ParsedManifest back to exact YooAsset 1.5.x binary format.

    Supports bundle metadata updates, variable-length asset depend_ids updates,
    and optional appending/removal of virtual bundles & assets (e.g. LittleHero CV cloning).
    """
    b_upd = bundle_updates or {}
    a_dep_upd = {k.lower(): list(v) for k, v in (asset_depend_updates or {}).items()}
    rm_bundles = set(remove_bundle_names or ())
    rm_assets = {p.lower() for p in (remove_asset_paths_lower or ())}

    out = bytearray()

    def w_u8(v: int) -> None:
        out.append(v & 0xFF)

    def w_u16(v: int) -> None:
        out.extend(struct.pack("<H", v))

    def w_i32(v: int) -> None:
        out.extend(struct.pack("<i", v))

    def w_u32(v: int) -> None:
        out.extend(struct.pack("<I", v))

    def w_i64(v: int) -> None:
        out.extend(struct.pack("<q", v))

    def w_str(s: str) -> None:
        b = s.encode("utf-8")
        w_u16(len(b))
        out.extend(b)

    def w_i32_list(vals: List[int]) -> None:
        w_u16(len(vals))
        if vals:
            out.extend(struct.pack(f"<{len(vals)}i", *vals))

    # Build final asset list (preserve exact order of official records; deduplicate extra_assets)
    extra_asset_map: Dict[str, AssetRecord] = {}
    for ea in (extra_assets or []):
        extra_asset_map[ea.asset_path.lower()] = ea
    final_assets: List[AssetRecord] = []
    seen_asset_keys: set[str] = set()
    for ar in manifest.asset_records:
        al = ar.asset_path.lower()
        if al in rm_assets:
            continue
        if al in extra_asset_map:
            final_assets.append(extra_asset_map[al])
            seen_asset_keys.add(al)
        else:
            final_assets.append(ar)
            seen_asset_keys.add(al)
    for ea in (extra_assets or []):
        al = ea.asset_path.lower()
        if al not in seen_asset_keys:
            final_assets.append(ea)
            seen_asset_keys.add(al)

    # Build final bundle list (preserve exact official bundle indices; append new virtual bundles at end)
    extra_bundle_map: Dict[str, BundleRecord] = {}
    for eb in (extra_bundles or []):
        extra_bundle_map[eb.name] = eb
    final_bundles: List[BundleRecord] = []
    seen_bundle_names: set[str] = set()
    for b in manifest.bundles:
        if b.name in rm_bundles:
            continue
        if b.name in extra_bundle_map:
            final_bundles.append(extra_bundle_map[b.name])
        else:
            final_bundles.append(b)
        seen_bundle_names.add(b.name)
    for eb in (extra_bundles or []):
        if eb.name not in seen_bundle_names:
            final_bundles.append(eb)
            seen_bundle_names.add(eb.name)

    w_u32(YOO_MANIFEST_MAGIC)
    w_str(manifest.file_version)
    w_u8(1 if manifest.enable_addressable else 0)
    w_u8(1 if manifest.location_to_lower else 0)
    w_u8(1 if manifest.include_asset_guid else 0)
    w_i32(manifest.output_name_style)
    w_str(manifest.package_name)
    w_str(manifest.package_version)

    w_i32(len(final_assets))
    for ar in final_assets:
        if manifest.enable_addressable:
            w_str(ar.address)
        w_str(ar.asset_path)
        if manifest.include_asset_guid:
            w_str(ar.asset_guid)
        w_i32(ar.bundle_id)
        deps = a_dep_upd.get(ar.asset_path.lower(), ar.depend_ids)
        w_i32_list(deps)

    w_i32(len(final_bundles))
    for b in final_bundles:
        w_str(b.name)
        w_u32(b.unity_crc)
        if b.name in b_upd:
            nfh, nfc, nfs = b_upd[b.name]
            w_str(nfh.lower())
            w_str(nfc.lower())
            w_i64(int(nfs))
        else:
            w_str(b.fhash)
            w_str(b.fcrc)
            w_i64(int(b.fsize))
        w_u8(1 if b.is_raw else 0)
        w_u8(b.load_method)
        w_i32_list(b.ref_ids)

    return bytes(out)
