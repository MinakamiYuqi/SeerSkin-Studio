"""Pure-Python parsers & patchers for ConfigPackage/monsters.bytes and pet_skin_poly."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple


@dataclass
class MonsterEntry:
    pet_id: int
    name: str
    pet_class: int
    type_id: int
    real_id: int
    transform: int
    lo: int
    hi: int
    real_id_off: int
    transform_off: int


@dataclass
class PolyEntry:
    idx: int  # 1-based record index
    rec_id: int
    mon_id: int
    replace_id: str
    extra: int
    start_off: int


def _skip_move_group(data: bytes, pos: int) -> int:
    flag = data[pos]
    pos += 1
    if not flag:
        return pos
    # AdvMove: u8 flag + optional (i32 cnt + cnt * 5 * i32)
    adv_flag = data[pos]
    pos += 1
    if adv_flag:
        cnt = struct.unpack_from("<i", data, pos)[0]
        pos += 4 + cnt * 20
    # Move: u8 flag + optional (i32 cnt + cnt * 4 * i32)
    mv_flag = data[pos]
    pos += 1
    if mv_flag:
        cnt = struct.unpack_from("<i", data, pos)[0]
        pos += 4 + cnt * 16
    # SpMove: u8 flag + optional (i32 cnt + cnt * 5 * i32)
    sp_flag = data[pos]
    pos += 1
    if sp_flag:
        cnt = struct.unpack_from("<i", data, pos)[0]
        pos += 4 + cnt * 20
    return pos


def parse_monsters_textasset_raw(raw: bytes) -> Tuple[Dict[int, MonsterEntry], int, int]:
    """Parse Unity TextAsset raw serialized bytes of monsters.bytes.

    Returns (by_id_dict, total_records, script_end_offset).
    """
    name_len = struct.unpack_from("<I", raw, 0)[0]
    pos = 4 + name_len
    pos = (pos + 3) & ~3  # 4-byte align
    script_len = struct.unpack_from("<I", raw, pos)[0]
    pos += 4
    script_end = pos + script_len

    # m_Script header: u8 flag1, u8 flag2, i32 total_records
    _f1 = raw[pos]
    _f2 = raw[pos + 1]
    total = struct.unpack_from("<i", raw, pos + 2)[0]
    pos += 6

    by_id: Dict[int, MonsterEntry] = {}
    for _ in range(total):
        lo = pos
        # Atk, CharacterAttrParam, Combo, Def (4 * i32 = 16B)
        pos += 16
        # DefName: u16 len + utf8
        dlen = struct.unpack_from("<H", raw, pos)[0]
        pos += 2
        name = raw[pos : pos + dlen].decode("utf-8", errors="replace")
        pos += dlen
        # EvolvFlag, EvolvesTo, EvolvingLv (3 * i32 = 12B)
        pos += 12
        # ExtraMoves
        pos = _skip_move_group(raw, pos)
        # FreeForbidden, Gender, HP, ID (4 * i32 = 16B)
        pet_id = struct.unpack_from("<i", raw, pos + 12)[0]
        pos += 16
        # LearnableMoves
        pos = _skip_move_group(raw, pos)
        # Single Move: u8 flag + optional 4*i32
        if raw[pos]:
            pos += 17
        else:
            pos += 1
        # PetClass, RealId
        pet_class = struct.unpack_from("<i", raw, pos)[0]
        real_id_off = pos + 4
        real_id = struct.unpack_from("<i", raw, real_id_off)[0]
        pos += 8
        # ShowExtraMoves
        pos = _skip_move_group(raw, pos)
        # SpAtk, SpDef (2 * i32 = 8B)
        pos += 8
        # SpExtraMoves
        pos = _skip_move_group(raw, pos)
        # Spd, Support, Transform, Type, Vip, isFlyPet, isRidePet (7 * i32 = 28B)
        transform_off = pos + 8
        transform = struct.unpack_from("<i", raw, transform_off)[0]
        type_id = struct.unpack_from("<i", raw, pos + 12)[0]
        pos += 28
        hi = pos

        by_id[pet_id] = MonsterEntry(
            pet_id=pet_id,
            name=name,
            pet_class=pet_class,
            type_id=type_id,
            real_id=real_id,
            transform=transform,
            lo=lo,
            hi=hi,
            real_id_off=real_id_off,
            transform_off=transform_off,
        )

    if pos != script_end:
        raise ValueError(
            f"monsters.bytes alignment check failed: cursor={pos} != script_end={script_end}"
        )
    return by_id, total, script_end


def patch_monsters_textasset_raw(
    raw: bytes,
    edits: Dict[int, Dict[str, int]],
) -> bytes:
    """In-place patch RealId and/or Transform for specified pet IDs."""
    by_id, _, _ = parse_monsters_textasset_raw(raw)
    buf = bytearray(raw)
    for pid, changes in edits.items():
        entry = by_id.get(int(pid))
        if entry is None:
            raise KeyError(f"Monster ID {pid} not found in monsters.bytes")
        if "real_id" in changes and changes["real_id"] is not None:
            struct.pack_into("<i", buf, entry.real_id_off, int(changes["real_id"]))
        if "transform" in changes and changes["transform"] is not None:
            struct.pack_into("<i", buf, entry.transform_off, int(changes["transform"]))
    return bytes(buf)


def parse_poly_textasset_raw(raw: bytes) -> Tuple[bytes, int, List[PolyEntry]]:
    """Parse Unity TextAsset raw serialized bytes of pet_skin_poly.

    Returns (header_prefix_before_slen, flag_byte, entries).
    """
    name_len = struct.unpack_from("<I", raw, 0)[0]
    pos = 4 + name_len
    pos = (pos + 3) & ~3
    header_prefix = raw[:pos]
    script_len = struct.unpack_from("<I", raw, pos)[0]
    pos += 4
    script_end = pos + script_len

    flag = raw[pos]
    cnt = struct.unpack_from("<i", raw, pos + 1)[0]
    pos += 5

    entries: List[PolyEntry] = []
    for i in range(cnt):
        st = pos
        rec_id, mon_id = struct.unpack_from("<ii", raw, pos)
        pos += 8
        slen = struct.unpack_from("<H", raw, pos)[0]
        pos += 2
        val = raw[pos : pos + slen].decode("utf-8", errors="replace")
        pos += slen
        extra = struct.unpack_from("<i", raw, pos)[0]
        pos += 4
        entries.append(
            PolyEntry(
                idx=i + 1,
                rec_id=rec_id,
                mon_id=mon_id,
                replace_id=val,
                extra=extra,
                start_off=st,
            )
        )

    if pos != script_end:
        raise ValueError(
            f"pet_skin_poly alignment check failed: cursor={pos} != script_end={script_end}"
        )
    return header_prefix, flag, entries


def patch_poly_textasset_raw(raw: bytes, idx_to_replace: Dict[int, str]) -> bytes:
    """Rebuild pet_skin_poly TextAsset raw bytes with updated replace_id strings."""
    header_prefix, flag, entries = parse_poly_textasset_raw(raw)
    body = bytearray()
    body.append(flag)
    body += struct.pack("<i", len(entries))
    for e in entries:
        new_val = str(idx_to_replace.get(e.idx, e.replace_id)).encode("utf-8")
        body += struct.pack("<iiH", e.rec_id, e.mon_id, len(new_val))
        body += new_val
        body += struct.pack("<i", e.extra)

    out = bytearray(header_prefix)
    out += struct.pack("<I", len(body))
    out += body
    # 4-byte align Unity TextAsset m_Script
    pad = (-len(out)) & 3
    if pad:
        out += b"\x00" * pad
    return bytes(out)
