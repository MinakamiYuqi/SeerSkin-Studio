"""Somua Studio: Spine 4.0 master/tuanzi extractor, DIY 9-part binary skin remapper,
transparent GIF sticker encoder, DIY preset vault, and dangoAction/dangoStory dialogue codecs."""

from __future__ import annotations

import base64
from datetime import datetime
import hashlib
import io
import json
import math
import os
import re
import struct
import threading
import uuid
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFont
import UnityPy

from . import game_env as ge
from . import modes_catalog as mc
from . import yoo_manifest as ym

LogFn = Callable[[str], None]

SOMUA_MASTER_BUNDLE = "defaultpackage_share_assets_game_spine_somuamodel.bundle"
MASTER_NON_NUMERIC_PREFIXES: Dict[str, str] = {
    "2652": "tianxie",
    "3788": "hunyuan",
    "999999": "sp_0",
}

SOMUA_PARTS: List[Tuple[str, str]] = [
    ("body", "身体"),
    ("expression", "表情"),
    ("hair", "头发"),
    ("topwear", "头饰"),
    ("ear", "耳饰"),
    ("hand", "手持"),
    ("back", "背饰"),
    ("tail", "尾巴"),
    ("surrounding", "光环"),
]
SOMUA_PART_KEYS = [k for k, _ in SOMUA_PARTS]
REQUIRED_PARTS = {"body", "expression"}

COND_TYPE_LABELS: Dict[int, str] = {
    1: "日常冒泡 / 同屋彩蛋",
    2: "事件触发 / 关系反应",
    3: "抚摸 / 贴贴 / 抱抱互动",
}

ANIM_LABELS: Dict[str, str] = {
    "": "默认（跟随当前动作）",
    "happy": "开心 (happy)",
    "power": "元气 / 发威 (power)",
    "sad": "难过 (sad)",
    "pain": "委屈 / 痛痛 (pain)",
    "normal": "平常 (normal)",
}

MASTER_ACTION_META: List[Dict[str, str]] = [
    {"id": "await", "label": "待机 (await)", "kind": "action"},
    {"id": "move", "label": "移动 (move)", "kind": "action"},
    {"id": "attack", "label": "攻击 (attack)", "kind": "action"},
    {"id": "hit", "label": "受击 (hit)", "kind": "action"},
    {"id": "victory", "label": "胜利 (victory)", "kind": "action"},
    {"id": "fail", "label": "失败 (fail)", "kind": "action"},
]

MASTER_EXPR_META: List[Dict[str, str]] = [
    {"id": "normal", "label": "默认 (normal)", "kind": "expr"},
    {"id": "happy", "label": "开心 (happy)", "kind": "expr"},
    {"id": "sad", "label": "难过 (sad)", "kind": "expr"},
    {"id": "pain", "label": "委屈 (pain)", "kind": "expr"},
    {"id": "power", "label": "元气 (power)", "kind": "expr"},
]

TUANZI_ANIM_LABELS: Dict[str, str] = {
    "wait": "待机 (wait)",
    "walk": "走路 (walk)",
    "happy": "开心 (happy)",
    "normal": "平常 (normal)",
    "sad": "难过 (sad)",
    "sick": "生病 (sick)",
}


class SumoStudioError(RuntimeError):
    """Domain error for Somua Studio operations."""


# ------------------------------------------------------------------
# Unity TextAsset raw payload helpers (100% binary-safe)
# ------------------------------------------------------------------
def extract_textasset_raw_bytes(obj: Any) -> Tuple[str, bytes]:
    """Extract exact (m_Name, raw m_Script bytes) directly from TextAsset raw binary object."""
    raw_obj = obj.get_raw_data()
    nm_len = struct.unpack_from("<i", raw_obj, 0)[0]
    name = raw_obj[4 : 4 + nm_len].decode("utf-8", errors="replace")
    off = (4 + nm_len + 3) & ~3
    data_len = struct.unpack_from("<i", raw_obj, off)[0]
    payload = bytes(raw_obj[off + 4 : off + 4 + data_len])
    return name, payload


def set_textasset_raw_bytes(obj: Any, new_payload: bytes) -> None:
    """Write exact binary payload into a Unity TextAsset object without UTF-8 corruption."""
    raw_obj = obj.get_raw_data()
    nm_len = struct.unpack_from("<i", raw_obj, 0)[0]
    off = (4 + nm_len + 3) & ~3
    header = bytes(raw_obj[:off])
    pad_len = (-len(new_payload)) & 3
    new_raw = header + struct.pack("<i", len(new_payload)) + new_payload + (b"\x00" * pad_len)
    obj.set_raw_data(new_raw)


# ------------------------------------------------------------------
# Exact ConfigPackage dialogue codecs: dangoAction & dangoStory
# ------------------------------------------------------------------
def parse_dango_action_bytes(raw: bytes) -> List[Dict[str, Any]]:
    r = mc._BinReader(raw)
    if r.u8() != 1:
        raise SumoStudioError("Invalid dangoAction.bytes header")
    cnt = r.u32()
    rows: List[Dict[str, Any]] = []
    for _ in range(cnt):
        anim = r.s()
        cond_type = r.i32()
        has_params = r.u8()
        params: List[int] = []
        if has_params:
            plen = r.i32()
            for _ in range(plen):
                params.append(r.i32())
        text = r.s()
        rid = r.i32()
        pet_id = r.i32()
        stage = r.i32()
        weight = r.i32()
        rows.append(
            {
                "id": rid,
                "pet_id": pet_id,
                "stage": stage,
                "cond_type": cond_type,
                "cond_params": params,
                "anim": anim,
                "text": text,
                "weight": weight,
            }
        )
    if r.p != len(raw):
        raise SumoStudioError(f"dangoAction.bytes trailing bytes: {r.p}/{len(raw)}")
    return rows


def serialize_dango_action_bytes(rows: Sequence[Dict[str, Any]]) -> bytes:
    w = mc._BinWriter()
    w.u8(1)
    w.u32(len(rows))
    for row in rows:
        w.s(str(row.get("anim") or ""))
        w.i32(int(row.get("cond_type", 1)))
        params = [int(x) for x in (row.get("cond_params") or []) if str(x).strip() != ""]
        if params:
            w.u8(1)
            w.i32(len(params))
            for p in params:
                w.i32(p)
        else:
            w.u8(0)
        w.s(str(row.get("text") or ""))
        w.i32(int(row.get("id", 0)))
        w.i32(int(row.get("pet_id", 0)))
        w.i32(int(row.get("stage", 1)))
        w.i32(max(1, int(row.get("weight", 30))))
    return w.to_bytes()


def parse_dango_story_bytes(raw: bytes) -> List[Dict[str, Any]]:
    r = mc._BinReader(raw)
    if r.u8() != 1:
        raise SumoStudioError("Invalid dangoStory.bytes header")
    cnt = r.u32()
    rows: List[Dict[str, Any]] = []
    for _ in range(cnt):
        param1 = r.i32()
        param2 = r.i32()
        desc = r.s()
        rid = r.i32()
        rows.append(
            {
                "id": rid,
                "param1": param1,
                "param2": param2,
                "desc": desc,
            }
        )
    if r.p != len(raw):
        raise SumoStudioError(f"dangoStory.bytes trailing bytes: {r.p}/{len(raw)}")
    return rows


def serialize_dango_story_bytes(rows: Sequence[Dict[str, Any]]) -> bytes:
    w = mc._BinWriter()
    w.u8(1)
    w.u32(len(rows))
    for row in rows:
        w.i32(int(row.get("param1", 0)))
        w.i32(int(row.get("param2", 0)))
        w.s(str(row.get("desc") or ""))
        w.i32(int(row.get("id", 0)))
    return w.to_bytes()


def _format_cond_summary(row: Dict[str, Any], dango_by_id: Dict[int, str]) -> str:
    ct = int(row.get("cond_type", 1))
    pid = int(row.get("pet_id", 0))
    params = row.get("cond_params") or []
    who = f"专属：{dango_by_id.get(pid, f'#{pid}')}" if pid > 0 else "通用（任意苏摩）"
    base = COND_TYPE_LABELS.get(ct, f"条件类型 {ct}")
    if params:
        p_names = [dango_by_id.get(int(p), f"#{p}") for p in params]
        if ct == 1:
            return f"{who} · 同屋包含 [{' / '.join(p_names)}] 时触发"
        elif ct == 2:
            return f"{who} · 遇到/互动对象 [{' / '.join(p_names)}] 时触发"
        else:
            return f"{who} · {base} · 关联 [{' / '.join(p_names)}]"
    stage = int(row.get("stage", 1))
    st_tag = " · 幼年/成长阶段2" if stage == 2 else ""
    return f"{who} · {base}{st_tag}"


def get_sumo_dialogues(game_root: str) -> Dict[str, Any]:
    """Read live dangoAction (300 rows) + dangoStory (15 rows) + dango character lookup."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise SumoStudioError("无效的游戏目录")
    cfgs = mc.load_config_textassets(norm, ("dango", "SomuaModelConfig", "dangoAction", "dangoStory"))
    dango_rows = mc.parse_dango_bytes(cfgs["dango"]) if "dango" in cfgs else []
    model_rows = mc.parse_somua_model_bytes(cfgs["SomuaModelConfig"]) if "SomuaModelConfig" in cfgs else []
    dango_by_id: Dict[int, str] = {}
    dango_choices: List[Dict[str, Any]] = []
    for d in dango_rows:
        did = int(d["id"])
        nm = str(d["name"] or f"苏摩 #{did}")
        dango_by_id[did] = nm
        dango_choices.append({"id": did, "name": nm, "pet_id": int(d["pet_id"]), "res": d["res"]})
    # Fill #58-#68 (and any other SomuaModelConfig-only entries) by model index!
    for m in model_rows:
        midx = int(m.get("index", 0) or 0)
        if midx > 0 and midx not in dango_by_id:
            nm = str(m.get("name") or f"苏摩 #{midx}")
            dango_by_id[midx] = nm
            dango_choices.append({"id": midx, "name": nm, "pet_id": int(m.get("pet_id", 0)), "res": ""})
    dango_choices.sort(key=lambda x: x["id"])

    actions_raw = parse_dango_action_bytes(cfgs["dangoAction"]) if "dangoAction" in cfgs else []
    actions: List[Dict[str, Any]] = []
    for row in actions_raw:
        pid = int(row["pet_id"])
        actions.append(
            {
                **row,
                "pet_name": dango_by_id.get(pid, f"#{pid}") if pid > 0 else "通用（所有苏摩）",
                "cond_label": COND_TYPE_LABELS.get(int(row["cond_type"]), f"类型 {row['cond_type']}"),
                "anim_label": ANIM_LABELS.get(row["anim"], row["anim"] or "默认"),
                "param_names": [dango_by_id.get(int(p), f"#{p}") for p in row["cond_params"]],
                "cond_summary": _format_cond_summary(row, dango_by_id),
            }
        )

    stories_raw = parse_dango_story_bytes(cfgs["dangoStory"]) if "dangoStory" in cfgs else []
    stories: List[Dict[str, Any]] = []
    for s in stories_raw:
        p1, p2 = int(s["param1"]), int(s["param2"])
        if p1 == 0 and p2 == 0:
            trigger_desc = "默认通用出行 / 抱抱反馈"
        else:
            trigger_desc = f"特定组合/事件触发 (参数1={p1}, 参数2={p2})"
        stories.append({**s, "trigger_desc": trigger_desc})

    return {
        "actions": actions,
        "stories": stories,
        "dango_choices": dango_choices,
        "cond_types": [{"id": k, "label": v} for k, v in COND_TYPE_LABELS.items()],
        "anim_options": [{"id": k, "label": v} for k, v in ANIM_LABELS.items()],
    }


# ------------------------------------------------------------------
# Spine 4.0 binary Skin parser & safe LinkedMesh-aware remapper
# ------------------------------------------------------------------
def _encode_varint_pos(v: int) -> bytes:
    out = bytearray()
    v = int(v)
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


class _Spine4BinInspector:
    """Exact Spine 4.0.x binary reader for skin blocks, attachment metadata & LinkedMesh resolution."""

    def __init__(self, data: bytes):
        self.d = data
        self.p = 0
        self.strings: List[Optional[str]] = []
        self.nonessential: bool = False

    def u8(self) -> int:
        v = self.d[self.p]
        self.p += 1
        return v

    def i8(self) -> int:
        v = struct.unpack_from(">b", self.d, self.p)[0]
        self.p += 1
        return v

    def bool(self) -> bool:
        return self.u8() != 0

    def varint(self, optimize_positive: bool = True) -> int:
        b = self.u8()
        res = b & 0x7F
        if b & 0x80:
            b = self.u8()
            res |= (b & 0x7F) << 7
            if b & 0x80:
                b = self.u8()
                res |= (b & 0x7F) << 14
                if b & 0x80:
                    b = self.u8()
                    res |= (b & 0x7F) << 21
                    if b & 0x80:
                        b = self.u8()
                        res |= (b & 0x7F) << 28
        if not optimize_positive:
            res = (res >> 1) ^ -(res & 1)
        return res

    def read_str(self) -> Optional[str]:
        n = self.varint(True)
        if n == 0:
            return None
        if n == 1:
            return ""
        n -= 1
        s = self.d[self.p : self.p + n].decode("utf-8")
        self.p += n
        return s

    def read_str_ref_with_bytes(self) -> Tuple[Optional[str], bytes]:
        st = self.p
        idx = self.varint(True)
        val = None if idx == 0 else self.strings[idx - 1]
        return val, self.d[st : self.p]

    def read_str_ref(self) -> Optional[str]:
        idx = self.varint(True)
        return None if idx == 0 else self.strings[idx - 1]

    def skip_short_arr(self) -> None:
        n = self.varint(True)
        self.p += 2 * n

    def skip_vertices(self, vc: int) -> None:
        if not self.bool():
            self.p += 4 * (vc << 1)
            return
        for _ in range(vc):
            bc = self.varint(True)
            for _ in range(bc):
                self.varint(True)
                self.p += 12

    def read_attachment_info(self, skin_name: str, slot_idx: int, att_key: str) -> Dict[str, Any]:
        att_start = self.p
        name_val, name_bytes = self.read_str_ref_with_bytes()
        eff_name = name_val or att_key
        atype = self.u8()
        info: Dict[str, Any] = {
            "skin": skin_name,
            "slot_idx": slot_idx,
            "att_key": att_key,
            "name": eff_name,
            "name_bytes": name_bytes,
            "type": atype,
            "start": att_start,
            "path": None,
            "path_bytes": b"",
            "color_bytes": b"",
            "mesh_geom_bytes": b"",
            "ref_skin": None,
            "ref_parent": None,
        }
        if atype == 0:  # Region
            pval, pbytes = self.read_str_ref_with_bytes()
            info["path"] = pval or eff_name
            info["path_bytes"] = pbytes
            self.p += 4 * 7 + 4
        elif atype == 1:  # BoundingBox
            vc = self.varint(True)
            self.skip_vertices(vc)
            if self.nonessential:
                self.p += 4
        elif atype == 2:  # Mesh
            pval, pbytes = self.read_str_ref_with_bytes()
            info["path"] = pval or eff_name
            info["path_bytes"] = pbytes
            c_start = self.p
            self.p += 4
            info["color_bytes"] = self.d[c_start : self.p]
            g_start = self.p
            vc = self.varint(True)
            self.p += 4 * (vc << 1)
            self.skip_short_arr()
            self.skip_vertices(vc)
            self.varint(True)  # hullLength
            if self.nonessential:
                self.skip_short_arr()  # edges
                self.p += 8  # width, height
            info["mesh_geom_bytes"] = self.d[g_start : self.p]
        elif atype == 3:  # LinkedMesh
            pval, pbytes = self.read_str_ref_with_bytes()
            info["path"] = pval or eff_name
            info["path_bytes"] = pbytes
            c_start = self.p
            self.p += 4
            info["color_bytes"] = self.d[c_start : self.p]
            info["ref_skin"] = self.read_str_ref()
            info["ref_parent"] = self.read_str_ref()
            self.bool()  # inheritDeform
            if self.nonessential:
                self.p += 8
        elif atype == 4:  # Path
            self.bool()
            self.bool()
            vc = self.varint(True)
            self.skip_vertices(vc)
            self.p += 4 * (vc // 3)
            if self.nonessential:
                self.p += 4
        elif atype == 5:  # Point
            self.p += 12
            if self.nonessential:
                self.p += 4
        elif atype == 6:  # Clipping
            self.varint(True)
            vc = self.varint(True)
            self.skip_vertices(vc)
            if self.nonessential:
                self.p += 4
        else:
            raise SumoStudioError(f"Unsupported Spine 4.0 attachment type {atype} at offset {self.p}")
        info["end"] = self.p
        return info

    def parse(self) -> Dict[str, Any]:
        # Header
        self.p += 8  # hash
        ver = self.read_str() or ""
        self.p += 16  # x, y, w, h
        self.nonessential = self.bool()
        if self.nonessential:
            self.p += 4  # fps
            self.read_str()
            self.read_str()

        n_str = self.varint(True)
        self.strings = [self.read_str() for _ in range(n_str)]

        n_bones = self.varint(True)
        for i in range(n_bones):
            self.read_str()
            if i != 0:
                self.varint(True)
            self.p += 4 * 8
            self.varint(True)
            self.bool()
            if self.nonessential:
                self.p += 4

        n_slots = self.varint(True)
        for _ in range(n_slots):
            self.read_str()
            self.varint(True)
            self.p += 8
            self.read_str_ref()
            self.varint(True)

        n_ik = self.varint(True)
        for _ in range(n_ik):
            self.read_str()
            self.varint(True)
            self.bool()
            for _ in range(self.varint(True)):
                self.varint(True)
            self.varint(True)
            self.p += 8
            self.i8()
            self.bool()
            self.bool()
            self.bool()

        n_tr = self.varint(True)
        for _ in range(n_tr):
            self.read_str()
            self.varint(True)
            self.bool()
            for _ in range(self.varint(True)):
                self.varint(True)
            self.varint(True)
            self.bool()
            self.bool()
            self.p += 4 * 12

        n_pa = self.varint(True)
        for _ in range(n_pa):
            self.read_str()
            self.varint(True)
            self.bool()
            for _ in range(self.varint(True)):
                self.varint(True)
            for _ in range(4):
                self.varint(True)
            self.p += 4 * 6

        # Default skin
        def_slots = self.varint(True)
        for _ in range(def_slots):
            sidx = self.varint(True)
            for _ in range(self.varint(True)):
                akey = self.read_str_ref() or ""
                self.read_attachment_info("default", sidx, akey)

        # Named skins
        n_skins = self.varint(True)
        named_skins_data_start = self.p
        skins: List[Dict[str, Any]] = []
        meshes_index: Dict[Tuple[str, int, str], Dict[str, Any]] = {}
        linked_targets: set[str] = set()

        for _ in range(n_skins):
            sname, name_bytes = self.read_str_ref_with_bytes()
            sname = sname or ""
            body_start = self.p
            bones = [self.varint(True) for _ in range(self.varint(True))]
            ik = [self.varint(True) for _ in range(self.varint(True))]
            transform = [self.varint(True) for _ in range(self.varint(True))]
            path_c = [self.varint(True) for _ in range(self.varint(True))]
            slots_cnt = self.varint(True)
            attachments: List[Dict[str, Any]] = []
            slot_entries: List[Tuple[int, str, bytes, Dict[str, Any]]] = []
            for _ in range(slots_cnt):
                sidx = self.varint(True)
                for _ in range(self.varint(True)):
                    akey, akey_bytes = self.read_str_ref_with_bytes()
                    akey = akey or ""
                    ainfo = self.read_attachment_info(sname, sidx, akey)
                    attachments.append(ainfo)
                    slot_entries.append((sidx, akey, akey_bytes, ainfo))
                    if ainfo["type"] == 2:  # real Mesh
                        meshes_index[(sname, sidx, akey)] = ainfo
                    elif ainfo["type"] == 3 and ainfo["ref_skin"]:
                        linked_targets.add(ainfo["ref_skin"])
            body_end = self.p
            skins.append(
                {
                    "name": sname,
                    "name_bytes": name_bytes,
                    "body_start": body_start,
                    "body_end": body_end,
                    "bones": bones,
                    "ik": ik,
                    "transform": transform,
                    "path": path_c,
                    "attachments": attachments,
                    "slot_entries": slot_entries,
                }
            )

        return {
            "version": ver,
            "named_skins_data_start": named_skins_data_start,
            "skins_section_end": self.p,
            "skins": skins,
            "meshes_index": meshes_index,
            "linked_targets": linked_targets,
        }


def _attachment_bytes_with_safe_inline(
    raw: bytes,
    a: Dict[str, Any],
    forbidden_ref_skins: set[str],
    meshes_index: Dict[Tuple[str, int, str], Dict[str, Any]],
) -> bytes:
    """Return exact attachment bytes, inlining LinkedMesh into a standalone Mesh if its ref_skin is forbidden."""
    if a["type"] == 3:
        ref_skin = a.get("ref_skin") or ""
        if ref_skin in forbidden_ref_skins:
            parent = meshes_index.get((ref_skin, a["slot_idx"], a["ref_parent"] or a["att_key"]))
            if not parent:
                for (ms, _mslot, mkey), minfo in meshes_index.items():
                    if ms == ref_skin and mkey == (a["ref_parent"] or a["att_key"]):
                        parent = minfo
                        break
            if parent:
                return a["name_bytes"] + b"\x02" + a["path_bytes"] + a["color_bytes"] + parent["mesh_geom_bytes"]
    return raw[a["start"] : a["end"]]


def _build_merged_skin_body(
    raw: bytes,
    src_skins: Sequence[Dict[str, Any]],
    forbidden_ref_skins: set[str],
    meshes_index: Dict[Tuple[str, int, str], Dict[str, Any]],
) -> bytes:
    """Merge multiple decoupled part skins (bones, constraints & slot attachments) into one valid Spine 4.0 skin body."""
    bones: List[int] = []
    ik: List[int] = []
    transform: List[int] = []
    path_c: List[int] = []
    seen_b: set[int] = set()
    seen_ik: set[int] = set()
    seen_tr: set[int] = set()
    seen_pa: set[int] = set()

    # slot_idx -> ordered list of (att_key, att_key_bytes, ainfo)
    slots_map: Dict[int, Dict[str, Tuple[bytes, Dict[str, Any]]]] = {}

    for sk in src_skins:
        for b in sk["bones"]:
            if b not in seen_b:
                seen_b.add(b)
                bones.append(b)
        for c in sk["ik"]:
            if c not in seen_ik:
                seen_ik.add(c)
                ik.append(c)
        for c in sk["transform"]:
            if c not in seen_tr:
                seen_tr.add(c)
                transform.append(c)
        for c in sk["path"]:
            if c not in seen_pa:
                seen_pa.add(c)
                path_c.append(c)
        for sidx, akey, akey_bytes, ainfo in sk["slot_entries"]:
            slots_map.setdefault(sidx, {})[akey] = (akey_bytes, ainfo)

    out = bytearray()
    for arr in (bones, ik, transform, path_c):
        out.extend(_encode_varint_pos(len(arr)))
        for idx in arr:
            out.extend(_encode_varint_pos(idx))

    out.extend(_encode_varint_pos(len(slots_map)))
    for sidx, atts_dict in slots_map.items():
        out.extend(_encode_varint_pos(sidx))
        out.extend(_encode_varint_pos(len(atts_dict)))
        for _akey, (akey_bytes, ainfo) in atts_dict.items():
            out.extend(akey_bytes)
            out.extend(_attachment_bytes_with_safe_inline(raw, ainfo, forbidden_ref_skins, meshes_index))
    return bytes(out)


def remap_somua_skel_bytes(
    orig_skel_bytes: bytes,
    recipes_by_target: Dict[str, Dict[str, str]],
) -> bytes:
    """Remap named skins inside somua.skel according to DIY recipes.

    Crucial live-game insight: for owned Somua instances, the game server sends each instance's active part list
    (always including <body> and <expression>, while omitting parts the original Somua didn't own).
    Therefore, we pack ALL non-expression DIY parts (body + hair + topwear + ear + hand + back + tail + surrounding)
    directly into `<target_id>/body`, put the chosen expression into `<target_id>/expression`, and clear the other
    7 part skins on `<target_id>` so server-sent legacy part lists can never drop new parts or double-draw old ones!
    """
    if not recipes_by_target:
        return orig_skel_bytes

    parsed = _Spine4BinInspector(orig_skel_bytes).parse()
    skins = parsed["skins"]
    skin_by_name = {s["name"]: s for s in skins}
    meshes_index = parsed["meshes_index"]
    linked_targets = parsed["linked_targets"]

    # Plan per target skin name: list of source skins to merge (empty list => empty skin)
    skin_plans: Dict[str, List[Dict[str, Any]]] = {}
    body_merge_parts = [p for p in SOMUA_PART_KEYS if p != "expression"]

    for target_id, part_map in recipes_by_target.items():
        tid = str(target_id).strip()
        dst_body = f"{tid}/body"
        dst_expr = f"{tid}/expression"
        if dst_body not in skin_by_name:
            continue

        # 1) Pack body + all selected non-expression parts into `<tid>/body`
        merge_list: List[Dict[str, Any]] = []
        for part in body_merge_parts:
            if part in part_map:
                src_id = str(part_map.get(part) or "").strip()
            else:
                # If caller omitted a part key, preserve target's original part
                src_id = tid if part == "body" else ""
            if not src_id:
                continue
            sk = skin_by_name.get(f"{src_id}/{part}")
            if sk:
                merge_list.append(sk)
        if not merge_list:
            merge_list.append(skin_by_name[dst_body])
        skin_plans[dst_body] = merge_list

        # 2) Expression stays in `<tid>/expression` so normal/happy/sad/pain/power animations work natively
        if dst_expr in skin_by_name:
            expr_src_id = str(part_map.get("expression") or tid).strip()
            expr_sk = skin_by_name.get(f"{expr_src_id}/expression") or skin_by_name[dst_expr]
            skin_plans[dst_expr] = [expr_sk]

        # 3) Clear the remaining 7 part skins on `<tid>` to prevent server-sent old parts from overlaying
        for part in body_merge_parts:
            if part == "body":
                continue
            dst_p = f"{tid}/{part}"
            if dst_p in skin_by_name and dst_p not in linked_targets:
                skin_plans[dst_p] = []

    if not skin_plans:
        return orig_skel_bytes

    modified_parent_names = set(skin_plans.keys()) & linked_targets
    out = bytearray(orig_skel_bytes[: parsed["named_skins_data_start"]])
    empty_skin_body = b"\x00\x00\x00\x00\x00"  # 0 bones, 0 ik, 0 transform, 0 path, 0 slots

    for s in skins:
        sname = s["name"]
        out.extend(s["name_bytes"])
        if sname in skin_plans:
            src_list = skin_plans[sname]
            if not src_list:
                out.extend(empty_skin_body)
            else:
                body_bytes = _build_merged_skin_body(
                    orig_skel_bytes,
                    src_list,
                    modified_parent_names | {sname},
                    meshes_index,
                )
                out.extend(body_bytes)
        else:
            out.extend(orig_skel_bytes[s["body_start"] : s["body_end"]])

    out.extend(orig_skel_bytes[parsed["skins_section_end"] :])
    return bytes(out)


# ------------------------------------------------------------------
# Atlas parser (maps regions -> texture pages for lazy per-page loading)
# ------------------------------------------------------------------
def _parse_atlas_pages_and_regions(atlas_text: str) -> Tuple[List[str], Dict[str, str]]:
    """Return (ordered page filenames, {region_name: page_filename})."""
    lines = atlas_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    pages: List[str] = []
    region_to_page: Dict[str, str] = {}
    cur_page: Optional[str] = None
    in_page_header = False

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            cur_page = None
            in_page_header = False
            continue
        if cur_page is None:
            cur_page = line
            pages.append(cur_page)
            in_page_header = True
            continue
        if ":" in line:
            continue
        # Non-empty line without ":" inside a page => region name
        in_page_header = False
        region_to_page[line] = cur_page
    return pages, region_to_page


# ------------------------------------------------------------------
# Cached read-only Spine asset provider (Master Somua + 73 Tuanzi)
# ------------------------------------------------------------------
_CACHE_LOCK = threading.RLock()
_MASTER_CACHE: Dict[str, Any] = {}  # key: (bundle_fhash) -> parsed assets & metadata


def _load_master_bundle_cached(game_root: str) -> Dict[str, Any]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise SumoStudioError("无效的游戏目录")
    _, _, _, _, dm = ym.load_package_manifest(norm, mc.DEFAULT_PKG)
    _, def_cdir = ym.package_dirs(norm, mc.DEFAULT_PKG)
    b = dm.bundle_by_name.get(SOMUA_MASTER_BUNDLE)
    if not b:
        raise SumoStudioError("DefaultPackage 中未找到苏摩总骨架包 (somuamodel)")
    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        raise SumoStudioError("本地尚未缓存苏摩总骨架包，请先在游戏内进入苏摩界面触发下载")

    cache_key = f"{norm}::{b.fhash}"
    with _CACHE_LOCK:
        cached = _MASTER_CACHE.get(cache_key)
        if cached is not None:
            return cached

    with open(dp, "rb") as f:
        raw_bundle = f.read()
    env = UnityPy.load(raw_bundle)

    skel_bytes: Optional[bytes] = None
    atlas_text: Optional[str] = None
    tex_names: List[str] = []
    for obj in env.objects:
        if obj.type.name == "TextAsset":
            tname, payload = extract_textasset_raw_bytes(obj)
            if tname == "somua.skel":
                skel_bytes = payload
            elif tname == "somua.atlas":
                atlas_text = payload.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        elif obj.type.name == "Texture2D":
            tex = obj.read()
            tex_names.append(str(tex.m_Name))

    if not skel_bytes or not atlas_text:
        raise SumoStudioError("somuamodel 资源包中缺少 somua.skel 或 somua.atlas")

    parsed = _Spine4BinInspector(skel_bytes).parse()
    pages, region_to_page = _parse_atlas_pages_and_regions(atlas_text)

    # Parse full atlas regions once to build immutable region-prefix ownership
    # (immune to any active sumo_diy skin remaps in somua.skel!)
    from . import littlehero_studio as lhs
    atlas_pages_info, atlas_regions = lhs.parse_spine_atlas_regions(atlas_text)
    regions_by_prefix: Dict[str, List[Dict[str, Any]]] = {}
    for reg in atlas_regions:
        if reg["page"] == "somua.png":
            continue
        rname = str(reg["name"])
        if "/" in rname:
            pref = rname.split("/", 1)[0]
            regions_by_prefix.setdefault(pref, []).append(reg)

    # Map somua_id -> {part: {non_empty: bool, pages: [page_name, ...]}}
    somua_parts_map: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for s in parsed["skins"]:
        sname = s["name"]
        if "/" not in sname:
            continue
        sid, part = sname.split("/", 1)
        used_pages: List[str] = []
        for a in s["attachments"]:
            p = a.get("path")
            if p and p in region_to_page:
                pg = region_to_page[p]
                if pg not in used_pages:
                    used_pages.append(pg)
        somua_parts_map.setdefault(sid, {})[part] = {
            "non_empty": len(s["attachments"]) > 0,
            "count": len(s["attachments"]),
            "pages": used_pages,
        }

    # Build display metadata merged with SomuaModelConfig & dango
    cfgs = mc.load_config_textassets(norm, ("dango", "SomuaModelConfig"))
    model_rows = mc.parse_somua_model_bytes(cfgs["SomuaModelConfig"]) if "SomuaModelConfig" in cfgs else []
    dango_rows = mc.parse_dango_bytes(cfgs["dango"]) if "dango" in cfgs else []
    model_by_pid = {str(m["pet_id"]): m for m in model_rows}
    dango_by_pid = {str(d["pet_id"]): d for d in dango_rows}

    somuas: List[Dict[str, Any]] = []
    for sid in sorted(somua_parts_map.keys(), key=lambda x: (0, int(x)) if x.isdigit() else (1, x)):
        m = model_by_pid.get(sid)
        d = dango_by_pid.get(sid)
        name = (m["name"] if m and m.get("name") else (d["name"] if d and d.get("name") else f"苏摩 #{sid}"))
        tag = (m["tag"] if m and m.get("tag") else "")
        desc = (m["desc"] if m and m.get("desc") else (d["desc"] if d and d.get("desc") else ""))
        pmap = somua_parts_map[sid]
        all_pages: List[str] = ["somua.png"]
        parts_avail: Dict[str, bool] = {}
        part_pages: Dict[str, List[str]] = {}
        for pk in SOMUA_PART_KEYS:
            pi = pmap.get(pk) or {"non_empty": False, "pages": []}
            parts_avail[pk] = bool(pi["non_empty"])
            part_pages[pk] = list(pi["pages"])
            for pg in pi["pages"]:
                if pg not in all_pages:
                    all_pages.append(pg)

        own_prefix, own_pages, own_regions = _resolve_master_somua_prefix_and_pages(
            regions_by_prefix, part_pages, sid
        )
        tuanzi_res = str(d.get("res") or "").strip() if d else ""
        has_tuanzi = bool(
            (tuanzi_res and f"art_ui_tuanzi_{tuanzi_res}" in dm.bundle_by_name)
            or (f"art_ui_tuanzi_dango_{sid}" in dm.bundle_by_name)
        )
        somuas.append(
            {
                "id": sid,
                "name": name,
                "tag": tag,
                "desc": desc,
                "parts_avail": parts_avail,
                "part_pages": part_pages,
                "pages": all_pages,
                "own_prefix": own_prefix,
                "own_pages": own_pages,
                "own_region_count": len(own_regions),
                "has_tuanzi": has_tuanzi,
            }
        )

    result = {
        "bundle_path": dp,
        "fhash": b.fhash,
        "skel_bytes": skel_bytes,
        "atlas_text": atlas_text,
        "atlas_pages_info": atlas_pages_info,
        "atlas_regions": atlas_regions,
        "pages": pages,
        "tex_names": tex_names,
        "somuas": somuas,
    }
    with _CACHE_LOCK:
        _MASTER_CACHE.clear()
        _MASTER_CACHE[cache_key] = result
    return result


def get_master_somua_meta(game_root: str) -> Dict[str, Any]:
    """Return full metadata for the 68-Somua master Spine rig & available parts."""
    data = _load_master_bundle_cached(game_root)
    return {
        "fhash": data["fhash"],
        "somuas": data["somuas"],
        "parts": [{"key": k, "label": lbl, "required": k in REQUIRED_PARTS} for k, lbl in SOMUA_PARTS],
        "actions": MASTER_ACTION_META,
        "expressions": MASTER_EXPR_META,
        "page_count": len(data["pages"]),
    }


def get_master_skel_bytes(game_root: str) -> bytes:
    return _load_master_bundle_cached(game_root)["skel_bytes"]


def get_master_atlas_text(game_root: str) -> str:
    return _load_master_bundle_cached(game_root)["atlas_text"]


def unpremultiply_rgba(im: Image.Image) -> Image.Image:
    """Convert premultiplied-alpha RGBA image to straight-alpha RGBA for clean painting."""
    rgba = im.convert("RGBA")
    px = bytearray(rgba.tobytes("raw", "RGBA"))
    for i in range(0, len(px), 4):
        a = px[i + 3]
        if a == 0:
            px[i] = px[i + 1] = px[i + 2] = 0
        elif a < 255:
            px[i] = min(255, (px[i] * 255 + (a >> 1)) // a)
            px[i + 1] = min(255, (px[i + 1] * 255 + (a >> 1)) // a)
            px[i + 2] = min(255, (px[i + 2] * 255 + (a >> 1)) // a)
    return Image.frombytes("RGBA", rgba.size, bytes(px))


def premultiply_rgba(im: Image.Image) -> Image.Image:
    """Convert straight-alpha RGBA image to premultiplied-alpha RGBA (matches Spine pma:true)."""
    rgba = im.convert("RGBA")
    px = bytearray(rgba.tobytes("raw", "RGBA"))
    for i in range(0, len(px), 4):
        a = px[i + 3]
        if a == 0:
            px[i] = px[i + 1] = px[i + 2] = 0
        elif a < 255:
            px[i] = (px[i] * a + 127) // 255
            px[i + 1] = (px[i + 1] * a + 127) // 255
            px[i + 2] = (px[i + 2] * a + 127) // 255
    return Image.frombytes("RGBA", rgba.size, bytes(px))


def _resolve_master_somua_prefix_and_pages(
    regions_by_prefix: Dict[str, List[Dict[str, Any]]],
    skel_part_pages: Dict[str, List[str]],
    sid: str,
) -> Tuple[str, List[str], List[Dict[str, Any]]]:
    """Resolve immutable (atlas_prefix, own_pages_no_shadow, own_regions) for one Somua ID."""
    own_prefix = ""
    own_regions: List[Dict[str, Any]] = []
    if sid in regions_by_prefix:
        own_prefix = sid
        own_regions = regions_by_prefix[sid]
    else:
        mapped = MASTER_NON_NUMERIC_PREFIXES.get(sid)
        if mapped and mapped in regions_by_prefix:
            own_prefix = mapped
            own_regions = regions_by_prefix[mapped]
        else:
            # Dynamic fallback: inspect non-shadow pages referenced by skeleton
            cand_pages = {
                pg
                for pgs in skel_part_pages.values()
                for pg in pgs
                if pg and pg != "somua.png"
            }
            for pref, regs in regions_by_prefix.items():
                if any(r["page"] in cand_pages for r in regs) and not pref.isdigit():
                    own_prefix = pref
                    own_regions = regs
                    break

    own_pages: List[str] = []
    for reg in own_regions:
        pg = reg["page"]
        if pg and pg != "somua.png" and pg not in own_pages:
            own_pages.append(pg)
    own_pages.sort(
        key=lambda p: (
            int(re.search(r"_(\d+)\.", p).group(1)) if re.search(r"_(\d+)\.", p) else 0,
            p,
        )
    )
    return own_prefix, own_pages, own_regions


def _safe_sid(val: Any) -> str:
    s = str(val or "").strip()
    if not s or not re.match(r"^[A-Za-z0-9_\-]+$", s):
        raise SumoStudioError(f"非法的苏摩编号: {val!r}")
    return s


def _master_parts_dir(data_root: str, somua_id: str) -> str:
    return os.path.join(os.path.abspath(data_root), "exports", f"sumo_master_{_safe_sid(somua_id)}_parts")


def _master_export_dir(data_root: str, somua_id: str) -> str:
    return os.path.join(os.path.abspath(data_root), "exports", f"sumo_master_{_safe_sid(somua_id)}")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _find_master_somua_entry(data: Dict[str, Any], somua_id: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    sid = _safe_sid(somua_id)
    entry = next((s for s in data["somuas"] if str(s["id"]) == sid), None)
    if not entry:
        raise SumoStudioError(f"苏摩总骨架中未找到编号: {sid}")
    own_pages = list(entry.get("own_pages") or [])
    if not own_pages:
        raise SumoStudioError(f"苏摩 {entry.get('name', sid)} (#{sid}) 未找到专属图集页")
    own_page_set = set(own_pages)
    prefix = str(entry.get("own_prefix") or sid)
    regions = [
        r
        for r in data["atlas_regions"]
        if r["page"] in own_page_set and str(r["name"]).startswith(f"{prefix}/")
    ]
    return entry, regions


def export_master_somua_textures(
    game_root: str,
    data_root: str,
    somua_id: str,
    *,
    unpremultiply: bool = True,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Export the dedicated atlas page PNG(s) of a master Somua (straight-alpha when unpremultiply=True)."""
    data = _load_master_bundle_cached(game_root)
    entry, _ = _find_master_somua_entry(data, somua_id)
    sid = str(entry["id"])
    own_pages = list(entry["own_pages"])
    page_pma = {p["name"]: bool(p.get("pma", True)) for p in data["atlas_pages_info"]}
    wanted_stems = {os.path.splitext(p)[0].lower(): p for p in own_pages}

    out_dir = _master_export_dir(data_root, sid)
    os.makedirs(out_dir, exist_ok=True)

    with open(data["bundle_path"], "rb") as f:
        env = UnityPy.load(f.read())

    exported: List[Dict[str, Any]] = []
    for obj in env.objects:
        if obj.type.name != "Texture2D":
            continue
        tex = obj.read()
        tname = str(tex.m_Name)
        page_fn = wanted_stems.get(tname.lower())
        if not page_fn:
            continue
        im = tex.image.convert("RGBA")
        is_pma = page_pma.get(page_fn, True)
        if unpremultiply and is_pma:
            im = unpremultiply_rgba(im)
        fp = os.path.join(out_dir, f"{tname}.png")
        im.save(fp, format="PNG")
        exported.append(
            {
                "name": tname,
                "page": page_fn,
                "file": fp,
                "width": int(im.width),
                "height": int(im.height),
                "pma": is_pma,
                "unpremultiplied": bool(unpremultiply and is_pma),
            }
        )
        log(
            f"[苏摩总骨架导出] {entry['name']}(#{sid}) {tname}.png "
            f"({im.width}×{im.height}{', 已解预乘' if (unpremultiply and is_pma) else ''}) -> {fp}"
        )

    exported.sort(
        key=lambda x: (
            int(re.search(r"_(\d+)$", x["name"]).group(1)) if re.search(r"_(\d+)$", x["name"]) else 0,
            x["name"],
        )
    )
    if not exported:
        raise SumoStudioError(f"未能在 somuamodel 中找到苏摩 #{sid} 的专属贴图页: {own_pages}")
    return {"somua_id": sid, "name": entry["name"], "out_dir": out_dir, "textures": exported}


def split_master_somua_parts(
    game_root: str,
    data_root: str,
    somua_id: str,
    *,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Split a master Somua's dedicated atlas page(s) into upright straight-alpha PNG parts."""
    from . import littlehero_studio as lhs

    data = _load_master_bundle_cached(game_root)
    entry, regions = _find_master_somua_entry(data, somua_id)
    sid = str(entry["id"])
    own_pages = list(entry["own_pages"])
    page_info_map = {p["name"]: p for p in data["atlas_pages_info"]}
    wanted_stems = {os.path.splitext(p)[0].lower(): p for p in own_pages}

    out_dir = _master_parts_dir(data_root, sid)
    orig_dir = os.path.join(out_dir, "orig")
    parts_dir = os.path.join(out_dir, "parts")
    rebuilt_dir = os.path.join(out_dir, "rebuilt")
    for d in (orig_dir, parts_dir, rebuilt_dir):
        os.makedirs(d, exist_ok=True)

    with open(data["bundle_path"], "rb") as f:
        env = UnityPy.load(f.read())

    tex_images: Dict[str, Image.Image] = {}
    for obj in env.objects:
        if obj.type.name != "Texture2D":
            continue
        tex = obj.read()
        tname = str(tex.m_Name)
        page_fn = wanted_stems.get(tname.lower())
        if not page_fn:
            continue
        im = tex.image.convert("RGBA")
        is_pma = bool((page_info_map.get(page_fn) or {}).get("pma", True))
        if is_pma:
            im = unpremultiply_rgba(im)
        tex_images[tname] = im
        im.save(os.path.join(orig_dir, f"{tname}.png"), format="PNG")

    if not tex_images:
        raise SumoStudioError(f"未能在 somuamodel 中找到苏摩 #{sid} 的专属贴图页: {own_pages}")

    tex_by_low = {k.lower(): k for k in tex_images.keys()}
    manifest_parts: List[Dict[str, Any]] = []
    for idx, reg in enumerate(regions, 1):
        p_stem = os.path.splitext(reg["page"])[0]
        tname = tex_by_low.get(p_stem.lower())
        if not tname:
            continue
        im_src = tex_images[tname]
        declared_page = page_info_map.get(reg["page"])
        sx = (im_src.width / declared_page["width"]) if (declared_page and declared_page.get("width", 0) > 0) else 1.0
        sy = (im_src.height / declared_page["height"]) if (declared_page and declared_page.get("height", 0) > 0) else 1.0
        scaled_reg = dict(reg)
        if abs(sx - 1.0) > 1e-3 or abs(sy - 1.0) > 1e-3:
            scaled_reg["x"] = int(round(reg["x"] * sx))
            scaled_reg["y"] = int(round(reg["y"] * sy))
            scaled_reg["w"] = max(1, int(round(reg["w"] * sx)))
            scaled_reg["h"] = max(1, int(round(reg["h"] * sy)))
        part_im = lhs._atlas_crop_and_unrotate(im_src, scaled_reg)
        short_name = reg["name"].split("/", 1)[1] if "/" in reg["name"] else reg["name"]
        fname = lhs._safe_filename(short_name, idx)
        buf = io.BytesIO()
        part_im.save(buf, format="PNG")
        part_bytes = buf.getvalue()
        ge.atomic_write_bytes(os.path.join(parts_dir, fname), part_bytes)
        manifest_parts.append(
            {
                "filename": fname,
                "name": reg["name"],
                "short_name": short_name,
                "page": reg["page"],
                "tex_name": tname,
                "pma": bool((declared_page or {}).get("pma", True)),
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

    ordered_tex = sorted(
        tex_images.keys(),
        key=lambda tn: (
            int(re.search(r"_(\d+)$", tn).group(1)) if re.search(r"_(\d+)$", tn) else 0,
            tn,
        ),
    )
    meta = {
        "somua_id": sid,
        "name": entry["name"],
        "prefix": entry.get("own_prefix") or sid,
        "out_dir": out_dir,
        "orig_dir": orig_dir,
        "parts_dir": parts_dir,
        "rebuilt_dir": rebuilt_dir,
        "textures": ordered_tex,
        "pages": [page_info_map[p] for p in own_pages if p in page_info_map],
        "parts": manifest_parts,
    }
    ge.atomic_write_json(os.path.join(out_dir, "manifest.json"), meta)
    log(f"[苏摩拆件] {entry['name']}(#{sid}) 已拆解 {len(manifest_parts)} 个独立部件（{len(ordered_tex)} 页） -> {parts_dir}")
    return load_master_somua_parts_status(data_root, sid) or meta


def load_master_somua_parts_status(data_root: str, somua_id: str) -> Optional[Dict[str, Any]]:
    sid = _safe_sid(somua_id)
    out_dir = _master_parts_dir(data_root, sid)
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


def replace_master_somua_part(data_root: str, somua_id: str, filename: str, src_path: str) -> Dict[str, Any]:
    meta = load_master_somua_parts_status(data_root, somua_id)
    if not meta:
        raise SumoStudioError("请先拆解该苏摩的部件")
    safe_fn = os.path.basename(filename)
    dst_path = os.path.join(meta["parts_dir"], safe_fn)
    if not os.path.isfile(dst_path):
        raise SumoStudioError(f"目标部件不存在: {safe_fn}")
    if not os.path.isfile(src_path):
        raise SumoStudioError(f"替换图片不存在: {src_path}")
    with Image.open(src_path) as im0:
        im0.convert("RGBA").save(dst_path, format="PNG")
    return load_master_somua_parts_status(data_root, somua_id) or meta


def rebuild_master_somua_atlas_from_parts(
    data_root: str,
    somua_id: str,
    *,
    log: LogFn = print,
) -> Tuple[Dict[str, bytes], List[str]]:
    """Rebuild straight-alpha atlas PNG(s) from original straight-alpha pages + modified upright parts."""
    from . import littlehero_studio as lhs

    meta = load_master_somua_parts_status(data_root, somua_id)
    if not meta:
        raise SumoStudioError("尚未拆解部件，请先点击「一键按 .atlas 拆解部件」")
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
            packed = lhs._part_rotate_for_atlas(pim, p)
        x, y = int(p["x"]), int(p["y"])
        empty = Image.new("RGBA", packed.size, (0, 0, 0, 0))
        canvases[tn].paste(empty, (x, y))
        canvases[tn].paste(packed, (x, y))
        changed_names.append(p.get("short_name") or p["name"])

    out_map: Dict[str, bytes] = {}
    for tn, im in canvases.items():
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        b = buf.getvalue()
        ge.atomic_write_bytes(os.path.join(rebuilt_dir, f"{tn}.png"), b)
        out_map[tn] = b

    log(f"[苏摩重拼] #{meta.get('somua_id')} 已重拼 {len(out_map)} 张图集页（含 {len(changed_names)} 个已改部件）")
    return out_map, changed_names


def get_master_tex_png(
    game_root: str,
    page_filename: str,
    cache_dir: Optional[str] = None,
    *,
    data_root: str = "",
    override_sid: str = "",
) -> Optional[bytes]:
    """Extract a single Texture2D page from somuamodel bundle (or premultiplied workshop rebuilt override)."""
    base = os.path.splitext(os.path.basename(page_filename))[0]
    if not base or not re.match(r"^[A-Za-z0-9_\-]+$", base):
        return None

    # Workshop live-preview override: premultiply straight-alpha rebuilt PNG for WebGL Spine pma:true
    if override_sid and data_root:
        try:
            reb_path = os.path.join(_master_parts_dir(data_root, override_sid), "rebuilt", f"{base}.png")
        except SumoStudioError:
            reb_path = ""
        if reb_path and os.path.isfile(reb_path):
            with Image.open(reb_path) as im:
                pma_im = premultiply_rgba(im)
                buf = io.BytesIO()
                pma_im.save(buf, format="PNG")
                return buf.getvalue()

    data = _load_master_bundle_cached(game_root)
    fhash = data["fhash"]

    if cache_dir:
        os.makedirs(cache_dir, exist_ok=True)
        cpath = os.path.join(cache_dir, f"master_{fhash[:8]}_{base}.png")
        if os.path.isfile(cpath):
            with open(cpath, "rb") as f:
                return f.read()

    with open(data["bundle_path"], "rb") as f:
        env = UnityPy.load(f.read())
    base_low = base.lower()
    for obj in env.objects:
        if obj.type.name != "Texture2D":
            continue
        tex = obj.read()
        if str(tex.m_Name).lower() == base_low:
            img = tex.image.convert("RGBA")
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            png = buf.getvalue()
            if cache_dir:
                try:
                    ge.atomic_write_bytes(os.path.join(cache_dir, f"master_{fhash[:8]}_{base}.png"), png)
                except OSError:
                    pass
            return png
    return None


def get_tuanzi_spine_assets(game_root: str, sumo_key: str) -> Dict[str, Any]:
    """Extract .skel (base64), .atlas (text), and page list for an individual art_ui_tuanzi_<key> bundle."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise SumoStudioError("无效的游戏目录")
    sk = str(sumo_key or "").strip()
    if not sk or not re.match(r"^[A-Za-z0-9_\-]+$", sk):
        raise SumoStudioError(f"非法的团子标识: {sumo_key!r}")

    _, _, _, _, dm = ym.load_package_manifest(norm, mc.DEFAULT_PKG)
    _, def_cdir = ym.package_dirs(norm, mc.DEFAULT_PKG)
    bname = f"art_ui_tuanzi_{sk}"
    b = dm.bundle_by_name.get(bname)
    if not b:
        raise SumoStudioError(f"未找到团子模型包: {bname}")
    _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
    if not os.path.isfile(dp):
        raise SumoStudioError(f"本地尚未缓存 {bname}")

    skel_bytes: Optional[bytes] = None
    atlas_text: Optional[str] = None
    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    for obj in env.objects:
        if obj.type.name == "TextAsset":
            tname, payload = extract_textasset_raw_bytes(obj)
            low = tname.lower()
            if low.endswith(".skel"):
                skel_bytes = payload
            elif low.endswith(".atlas"):
                atlas_text = payload.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")

    # Fallback: check dependency bundles if skel/atlas was split into shared bundle (e.g. dango_10)
    if not skel_bytes or not atlas_text:
        ar = dm.find_asset_record(f"Assets/Art/Ui/assets/tuanzi/{sk}/{sk}_SkeletonData.asset")
        if ar:
            for dep_idx in ar.depend_ids:
                db = dm.bundles[dep_idx]
                if "tuanzi" not in db.name.lower():
                    continue
                _, ddp, _ = ym.bundle_cache_paths(def_cdir, db.fhash)
                if not os.path.isfile(ddp):
                    continue
                with open(ddp, "rb") as f:
                    denv = UnityPy.load(f.read())
                for obj in denv.objects:
                    if obj.type.name == "TextAsset":
                        tname, payload = extract_textasset_raw_bytes(obj)
                        low = tname.lower()
                        if not skel_bytes and low.endswith(".skel"):
                            skel_bytes = payload
                        elif not atlas_text and low.endswith(".atlas"):
                            atlas_text = payload.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")

    if not skel_bytes or not atlas_text:
        raise SumoStudioError(f"团子 {sk} 缺少 .skel 或 .atlas 资源")

    pages, _ = _parse_atlas_pages_and_regions(atlas_text)
    return {
        "key": sk,
        "fhash": b.fhash,
        "skel_b64": base64.b64encode(skel_bytes).decode("ascii"),
        "atlas_text": atlas_text,
        "pages": pages,
        "anim_labels": TUANZI_ANIM_LABELS,
    }


def get_tuanzi_tex_png(game_root: str, sumo_key: str, page_filename: str) -> Optional[bytes]:
    """Extract a Texture2D page for an individual art_ui_tuanzi_<key> (searching main + tuanzi deps)."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return None
    sk = str(sumo_key or "").strip()
    base = os.path.splitext(os.path.basename(page_filename))[0]
    if not sk or not base:
        return None

    _, _, _, _, dm = ym.load_package_manifest(norm, mc.DEFAULT_PKG)
    _, def_cdir = ym.package_dirs(norm, mc.DEFAULT_PKG)
    b = dm.bundle_by_name.get(f"art_ui_tuanzi_{sk}")
    if not b:
        return None

    candidate_bundles = [b]
    ar = dm.find_asset_record(f"Assets/Art/Ui/assets/tuanzi/{sk}/{sk}_Atlas.asset")
    if ar:
        for dep_idx in ar.depend_ids:
            db = dm.bundles[dep_idx]
            if "tuanzi" in db.name.lower() and db.name != b.name:
                candidate_bundles.append(db)

    base_low = base.lower()
    fallback_tex = None
    for cb in candidate_bundles:
        _, dp, _ = ym.bundle_cache_paths(def_cdir, cb.fhash)
        if not os.path.isfile(dp):
            continue
        with open(dp, "rb") as f:
            env = UnityPy.load(f.read())
        for obj in env.objects:
            if obj.type.name != "Texture2D":
                continue
            tex = obj.read()
            if str(tex.m_Name).lower() == base_low:
                buf = io.BytesIO()
                tex.image.convert("RGBA").save(buf, format="PNG")
                return buf.getvalue()
            if fallback_tex is None:
                fallback_tex = tex.image.convert("RGBA")

    if fallback_tex is not None:
        buf = io.BytesIO()
        fallback_tex.save(buf, format="PNG")
        return buf.getvalue()
    return None


# ------------------------------------------------------------------
# Transparent GIF / PNG sticker exporter (Auto-crop + Game Bubble + FASTOCTREE)
# ------------------------------------------------------------------
def _decode_data_url_png(data_url: str) -> bytes:
    s = str(data_url or "").strip()
    if "," in s and s.startswith("data:"):
        s = s.split(",", 1)[1]
    return base64.b64decode(s)


_FONT_CANDIDATES = (
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\STZHONGS.TTF",
)


def _load_cjk_font(size: int) -> Any:
    for fp in _FONT_CANDIDATES:
        if os.path.isfile(fp):
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def _wrap_bubble_lines(draw: ImageDraw.ImageDraw, text: str, font: Any, max_w: int) -> List[str]:
    clean = str(text or "").strip()
    if not clean:
        return []
    lines: List[str] = []
    cur = ""
    for ch in clean:
        if ch == "\n":
            if cur:
                lines.append(cur)
                cur = ""
            if len(lines) >= 2:
                break
            continue
        bbox = draw.textbbox((0, 0), cur + ch, font=font)
        w = bbox[2] - bbox[0]
        if w > max_w and cur:
            lines.append(cur)
            cur = ch
            if len(lines) >= 2:
                break
        else:
            cur += ch
    if cur and len(lines) < 2:
        lines.append(cur)
    return lines


def _compute_union_alpha_bbox(frames: Sequence[Image.Image], alpha_min: int = 36) -> Optional[Tuple[int, int, int, int]]:
    min_x, min_y = 10**9, 10**9
    max_x, max_y = -1, -1
    for im in frames:
        alpha = im.getchannel("A")
        mask = alpha.point(lambda a: 255 if a >= alpha_min else 0)
        bb = mask.getbbox()
        if bb:
            if bb[0] < min_x:
                min_x = bb[0]
            if bb[1] < min_y:
                min_y = bb[1]
            if bb[2] > max_x:
                max_x = bb[2]
            if bb[3] > max_y:
                max_y = bb[3]
    if max_x <= min_x or max_y <= min_y:
        return None
    return (min_x, min_y, max_x, max_y)


def _draw_styled_bubble(
    canvas: Image.Image,
    text: str,
    style: str,
    *,
    char_top_y: int,
    float_dy: float = 0.0,
) -> None:
    """Draw a crisp, cute game-style speech bubble right above the character's head."""
    clean = str(text or "").strip()
    if not clean:
        return
    cw, ch = canvas.size
    draw = ImageDraw.Draw(canvas)
    font_size = max(18, min(40, int(round(cw * 0.072))))
    font = _load_cjk_font(font_size)
    max_text_w = max(120, int(cw * 0.84))
    lines = _wrap_bubble_lines(draw, clean, font, max_text_w)
    if not lines:
        return

    line_boxes = [draw.textbbox((0, 0), ln, font=font) for ln in lines]
    line_ws = [b[2] - b[0] for b in line_boxes]
    line_hs = [b[3] - b[1] for b in line_boxes]
    text_w = max(line_ws)
    line_step = max(max(line_hs) + 8, int(font_size * 1.24))
    total_text_h = line_step * len(lines) - 6

    if style == "meme":
        # Clean QQ sticker style: bold white text with thick dark outline right above head
        stroke_w = max(3, int(round(font_size * 0.14)))
        start_y = max(6, int(round(char_top_y - total_text_h - 10 + float_dy)))
        for idx, ln in enumerate(lines):
            lw = line_ws[idx]
            tx = int(round((cw - lw) * 0.5))
            ty = start_y + idx * line_step
            draw.text(
                (tx, ty),
                ln,
                font=font,
                fill=(255, 255, 255, 255),
                stroke_width=stroke_w,
                stroke_fill=(56, 38, 32, 255),
            )
        return

    pad_x = max(16, int(round(font_size * 0.72)))
    pad_y = max(10, int(round(font_size * 0.44)))
    tail_h = max(9, int(round(font_size * 0.36)))
    tail_half_w = max(7, int(round(font_size * 0.28)))
    bw = min(cw - 12, text_w + pad_x * 2)
    bh = total_text_h + pad_y * 2
    bx0 = int(round((cw - bw) * 0.5))
    bx1 = bx0 + bw
    # Snuggle right above character's real top edge!
    by1 = max(bh + 6, int(round(char_top_y - tail_h - 4 + float_dy)))
    by0 = max(4, by1 - bh)
    by1 = by0 + bh
    radius = min(bh // 2, max(14, int(round(font_size * 0.68))))
    border_w = max(3, int(round(font_size * 0.11)))

    if style == "cyber":
        bg_fill = (24, 34, 66, 244)
        border_col = (118, 162, 255, 255)
        shadow_col = (12, 18, 42, 120)
        text_col = (248, 251, 255, 255)
    else:
        # Default "cute": warm creamy game-style rounded bubble
        bg_fill = (255, 253, 246, 252)
        border_col = (94, 68, 56, 255)
        shadow_col = (94, 68, 56, 75)
        text_col = (64, 44, 35, 255)

    cx = cw // 2
    # Soft drop shadow
    draw.rounded_rectangle(
        (bx0 + 2, by0 + 3, bx1 + 2, by1 + 3),
        radius=radius,
        fill=shadow_col,
    )
    # Main rounded pill
    draw.rounded_rectangle(
        (bx0, by0, bx1, by1),
        radius=radius,
        fill=bg_fill,
        outline=border_col,
        width=border_w,
    )
    # Cute speech tail pointing down toward the Somua
    tail_pts = [(cx - tail_half_w, by1 - 2), (cx, by1 + tail_h), (cx + tail_half_w, by1 - 2)]
    draw.polygon(tail_pts, fill=bg_fill)
    draw.line([(cx - tail_half_w, by1 - 1), (cx, by1 + tail_h)], fill=border_col, width=border_w)
    draw.line([(cx, by1 + tail_h), (cx + tail_half_w, by1 - 1)], fill=border_col, width=border_w)
    # Cleanly blend top edge of tail into pill interior
    draw.line([(cx - tail_half_w + border_w, by1 - 1), (cx + tail_half_w - border_w, by1 - 1)], fill=bg_fill, width=border_w + 1)

    # Centered bold text
    text_top = by0 + (bh - total_text_h) // 2 - 2
    for idx, ln in enumerate(lines):
        lw = line_ws[idx]
        tx = int(round((cw - lw) * 0.5))
        ty = text_top + idx * line_step
        draw.text((tx, ty), ln, font=font, fill=text_col)


def _prepare_sticker_frames(
    rgba_frames: Sequence[Image.Image],
    *,
    target_size: int = 480,
    auto_crop: bool = True,
    bubble_text: str = "",
    bubble_style: str = "cute",
) -> List[Image.Image]:
    """Tightly auto-crop union bounds across all frames (~92% fill), scale cleanly, and composite snug floating bubble."""
    if not rgba_frames:
        return []
    tsize = max(160, min(800, int(target_size or 480)))

    # 1. Union tight crop across all frames
    src_w, src_h = rgba_frames[0].size
    if auto_crop:
        ubox = _compute_union_alpha_bbox(rgba_frames, alpha_min=36)
    else:
        ubox = None

    if ubox:
        x0, y0, x1, y1 = ubox
        bw = max(1, x1 - x0)
        bh = max(1, y1 - y0)
        # Keep ~4% breathing margin on each side -> ~92% subject fill like crisp QQ stickers
        pad_x = max(4, int(round(bw * 0.045)))
        pad_y = max(4, int(round(bh * 0.045)))
        cx0 = max(0, x0 - pad_x)
        cy0 = max(0, y0 - pad_y)
        cx1 = min(src_w, x1 + pad_x)
        cy1 = min(src_h, y1 + pad_y)
        cropped = [im.crop((cx0, cy0, cx1, cy1)) for im in rgba_frames]
    else:
        cropped = list(rgba_frames)

    # 2. High-quality resize so subject max dimension == target_size
    cw0, ch0 = cropped[0].size
    scale = tsize / float(max(cw0, ch0))
    new_w = max(32, int(round(cw0 * scale)))
    new_h = max(32, int(round(ch0 * scale)))
    scaled = [im.resize((new_w, new_h), Image.Resampling.LANCZOS) for im in cropped]

    clean_bubble = str(bubble_text or "").strip()
    if not clean_bubble:
        return scaled

    # 3. Measure bubble space needed right above character's head
    tmp = Image.new("RGBA", (max(new_w, int(tsize * 0.85)), 200), (0, 0, 0, 0))
    tmp_draw = ImageDraw.Draw(tmp)
    final_w = max(new_w, int(round(tsize * 0.88)))
    font_size = max(18, min(40, int(round(final_w * 0.072))))
    font = _load_cjk_font(font_size)
    lines = _wrap_bubble_lines(tmp_draw, clean_bubble, font, max(120, int(final_w * 0.84)))
    line_step = int(font_size * 1.24)
    total_text_h = line_step * max(1, len(lines))
    pad_y = max(10, int(round(font_size * 0.44)))
    tail_h = max(9, int(round(font_size * 0.36))) if bubble_style != "meme" else 4
    extra_top = total_text_h + pad_y * 2 + tail_h + 14

    final_h = new_h + extra_top
    out_frames: List[Image.Image] = []
    n = len(scaled)
    char_dx = (final_w - new_w) // 2
    for idx, im in enumerate(scaled):
        canvas = Image.new("RGBA", (final_w, final_h), (0, 0, 0, 0))
        canvas.paste(im, (char_dx, extra_top), im)
        # Gentle breathing float on GIF frames (0 on single-frame PNG)
        float_dy = math.sin(2.0 * math.pi * idx / n) * 2.5 if n > 1 else 0.0
        _draw_styled_bubble(
            canvas,
            clean_bubble,
            bubble_style or "cute",
            char_top_y=extra_top + 4,
            float_dy=float_dy,
        )
        out_frames.append(canvas)
    return out_frames


def _rgba_to_gif_frame(im: Image.Image, alpha_threshold: int = 72) -> Tuple[Image.Image, int]:
    """Quantize one RGBA frame to 255 colors + 1 dedicated transparent index (255) with clean anti-halo edge."""
    rgba = im.convert("RGBA")
    alpha = rgba.getchannel("A")
    # Transparent where alpha < threshold (eliminates muddy black/gray shadow halo in 1-bit GIF transparency)
    mask = alpha.point(lambda a: 255 if a < alpha_threshold else 0)
    # Composite semi-transparent kept fringe onto soft light neutral matte so edges stay bright & clean in QQ
    matte = Image.new("RGBA", rgba.size, (245, 245, 248, 255))
    comp = Image.alpha_composite(matte, rgba).convert("RGB")
    q = comp.quantize(colors=255, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
    q.paste(255, mask=mask)
    return q, 255


def export_sumo_gif(
    data_root: str,
    frames_b64: Sequence[str],
    *,
    fps: int = 20,
    filename_prefix: str = "sumo",
    target_size: int = 480,
    auto_crop: bool = True,
    bubble_text: str = "",
    bubble_style: str = "cute",
    max_size: int = 0,
    out_subdir: str = "sumo_gifs",
) -> Dict[str, Any]:
    """Encode transparent RGBA PNG frames into a large, crisp, tightly-cropped looping transparent GIF sticker."""
    if not frames_b64:
        raise SumoStudioError("没有收到任何动画帧数据")
    fps_clamped = max(5, min(50, int(fps or 20)))
    duration_ms = max(20, int(round(1000.0 / fps_clamped)))
    eff_size = int(target_size or max_size or 480)

    rgba_frames: List[Image.Image] = []
    for raw_b64 in frames_b64:
        raw = _decode_data_url_png(raw_b64)
        with Image.open(io.BytesIO(raw)) as im0:
            rgba_frames.append(im0.convert("RGBA"))

    prepared = _prepare_sticker_frames(
        rgba_frames,
        target_size=eff_size,
        auto_crop=auto_crop,
        bubble_text=bubble_text,
        bubble_style=bubble_style,
    )
    pil_frames = [_rgba_to_gif_frame(im)[0] for im in prepared]

    out_dir = os.path.join(os.path.abspath(data_root), "exports", out_subdir or "sumo_gifs")
    os.makedirs(out_dir, exist_ok=True)
    safe_prefix = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+", "_", filename_prefix or "sumo").strip("_") or "sumo"
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    fname = f"{safe_prefix}_{ts}.gif"
    out_path = os.path.join(out_dir, fname)

    buf = io.BytesIO()
    pil_frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=pil_frames[1:],
        duration=duration_ms,
        loop=0,
        disposal=2,
        transparency=255,
        optimize=False,
    )
    gif_bytes = buf.getvalue()
    ge.atomic_write_bytes(out_path, gif_bytes)
    return {
        "file": out_path,
        "filename": fname,
        "out_dir": out_dir,
        "frames": len(pil_frames),
        "fps": fps_clamped,
        "size_bytes": len(gif_bytes),
        "width": pil_frames[0].width,
        "height": pil_frames[0].height,
    }


def export_sumo_png(
    data_root: str,
    frame_b64: str,
    *,
    filename_prefix: str = "sumo",
    target_size: int = 600,
    auto_crop: bool = True,
    bubble_text: str = "",
    bubble_style: str = "cute",
    out_subdir: str = "sumo_gifs",
) -> Dict[str, Any]:
    """Save a tightly-cropped crisp transparent PNG snapshot to userdata/exports/<out_subdir>/."""
    raw = _decode_data_url_png(frame_b64)
    with Image.open(io.BytesIO(raw)) as im0:
        prepared = _prepare_sticker_frames(
            [im0.convert("RGBA")],
            target_size=int(target_size or 600),
            auto_crop=auto_crop,
            bubble_text=bubble_text,
            bubble_style=bubble_style,
        )
        im = prepared[0]
        out_dir = os.path.join(os.path.abspath(data_root), "exports", out_subdir or "sumo_gifs")
        os.makedirs(out_dir, exist_ok=True)
        safe_prefix = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+", "_", filename_prefix or "sumo").strip("_") or "sumo"
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        fname = f"{safe_prefix}_{ts}.png"
        out_path = os.path.join(out_dir, fname)
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        png_bytes = buf.getvalue()
        ge.atomic_write_bytes(out_path, png_bytes)
        return {
            "file": out_path,
            "filename": fname,
            "out_dir": out_dir,
            "size_bytes": len(png_bytes),
            "width": im.width,
            "height": im.height,
        }


# ------------------------------------------------------------------
# DIY Somua Preset Vault (userdata/diy_sumo_presets.json)
# ------------------------------------------------------------------
def _presets_path(data_root: str) -> str:
    return os.path.join(os.path.abspath(data_root), "diy_sumo_presets.json")


def list_diy_presets(data_root: str) -> List[Dict[str, Any]]:
    items = ge.read_json(_presets_path(data_root), [])
    return items if isinstance(items, list) else []


def save_diy_preset(
    data_root: str,
    name: str,
    parts: Dict[str, str],
    *,
    preset_id: str = "",
    thumb_b64: str = "",
    note: str = "",
) -> Dict[str, Any]:
    clean_name = str(name or "").strip() or f"DIY苏摩_{datetime.now().strftime('%H%M%S')}"
    clean_parts: Dict[str, str] = {}
    for pk in SOMUA_PART_KEYS:
        clean_parts[pk] = str(parts.get(pk) or "").strip()
    if not clean_parts.get("body") or not clean_parts.get("expression"):
        raise SumoStudioError("DIY 方案至少需要选择「身体」和「表情」来源苏摩")

    items = list_diy_presets(data_root)
    pid = str(preset_id or "").strip() or uuid.uuid4().hex[:10]
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rec = {
        "id": pid,
        "name": clean_name,
        "parts": clean_parts,
        "note": str(note or "").strip(),
        "thumb": str(thumb_b64 or "").strip(),
        "updated_at": now,
    }
    replaced = False
    for i, it in enumerate(items):
        if it.get("id") == pid:
            items[i] = rec
            replaced = True
            break
    if not replaced:
        items.insert(0, rec)
    ge.atomic_write_json(_presets_path(data_root), items)
    return {"preset": rec, "presets": items}


def delete_diy_preset(data_root: str, preset_id: str) -> Dict[str, Any]:
    pid = str(preset_id or "").strip()
    items = [it for it in list_diy_presets(data_root) if it.get("id") != pid]
    ge.atomic_write_json(_presets_path(data_root), items)
    return {"deleted": pid, "presets": items}


def import_diy_presets_json(data_root: str, payload_json: str) -> Dict[str, Any]:
    """Import one or multiple DIY Somua presets from a JSON string."""
    try:
        parsed = json.loads(payload_json)
    except Exception as exc:
        raise SumoStudioError(f"分享码 JSON 格式无效: {exc}") from exc

    incoming = parsed if isinstance(parsed, list) else [parsed]
    imported = 0
    items = list_diy_presets(data_root)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for obj in incoming:
        if not isinstance(obj, dict) or not isinstance(obj.get("parts"), dict):
            continue
        clean_parts = {pk: str(obj["parts"].get(pk) or "").strip() for pk in SOMUA_PART_KEYS}
        if not clean_parts.get("body") or not clean_parts.get("expression"):
            continue
        rec = {
            "id": uuid.uuid4().hex[:10],
            "name": str(obj.get("name") or "导入的DIY苏摩").strip(),
            "parts": clean_parts,
            "note": str(obj.get("note") or "").strip(),
            "thumb": str(obj.get("thumb") or "").strip(),
            "updated_at": now,
        }
        items.insert(0, rec)
        imported += 1
    if imported == 0:
        raise SumoStudioError("未在 JSON 中找到有效的 DIY 苏摩方案（需要包含 parts.body 与 parts.expression）")
    ge.atomic_write_json(_presets_path(data_root), items)
    return {"imported": imported, "presets": items}
