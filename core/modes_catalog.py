"""Catalog parser & read-only preview extractor for Somua (Dango) & AutoCard (群星牌)."""

from __future__ import annotations

import io
import os
import re
import struct
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image
import UnityPy

from . import game_env as ge
from . import yoo_manifest as ym

DEFAULT_PKG = "DefaultPackage"
CONFIG_PKG = "ConfigPackage"

SOMUA_PORTRAIT_BUNDLE = "art_ui_dangoactivity_somua"
AUTOCARD_SCENE_BG_BUNDLE = "game_bg_dyna_autocardscene"
AUTOCARD_COMBATBOARD_BUNDLE = "art_autocard_combatboard"
AUTOCARD_LITTLEHERO_BUNDLE = "art_autocard_littlehero"
AUTOCARD_MINIPET_BUNDLE = "art_autocard_texture_minipet"
AUTOCARD_ROLE_CARD_BUNDLE = "defaultpackage_assets_art_autocard_texture_roles_card_0.bundle"
AUTOCARD_ROLE_HEAD_BUNDLE = "defaultpackage_assets_art_autocard_texture_roles_head_0.bundle"
AUTOCARD_MATERIAL_BUNDLE = "defaultpackage_share_assets_art_autocard_material.bundle"
AUTOCARD_UI_CARD_PREFAB_BUNDLE = "art_autocard_uicardprefab"
AUTOCARD_SCENE_CARD_PREFAB_BUNDLE = "art_autocard_scenecardprefab"
AUTOCARD_VIDEO_BUNDLE = "art_autocard_video"
AUTOCARD_CV_BUNDLE_FMT = "art_autocard_audio_cv_littlehero_%s"
AUTOCARD_SFX_DIDUO_BUNDLE = "art_autocard_audio_sfx_diduo"
AUTOCARD_SPINE_CHAR_META_FMT = "art_autocard_spine_character_%s"
AUTOCARD_SPINE_CHAR_SHARE_FMT = "defaultpackage_share_assets_art_autocard_spine_character_%s.bundle"

SOMUA_PORTRAIT_ASSET_FMT = "Assets/Art/Ui/assets/dangoActivity/somua/%s.png"
AUTOCARD_CARD_ASSET_FMT = "Assets/Art/AutoCard/Texture/cards/%s.png"
AUTOCARD_UI_CARD_ASSET_FMT = "Assets/Art/AutoCard/UICardPrefab/%s.prefab"
AUTOCARD_UI_CARD_BOOK_ASSET_FMT = "Assets/Art/AutoCard/UICardPrefab/%s_book.prefab"
AUTOCARD_SCENE_CARD_ASSET_FMT = "Assets/Art/AutoCard/SceneCardPrefab/%s.prefab"
AUTOCARD_COMBATBOARD_ASSET_FMT = "Assets/Art/AutoCard/CombatBoard/%s.prefab"
AUTOCARD_LITTLEHERO_ASSET_FMT = "Assets/Art/AutoCard/LittleHero/%s.prefab"


class _BinReader:
    __slots__ = ("d", "p", "n")

    def __init__(self, data: bytes):
        self.d = data
        self.p = 0
        self.n = len(data)

    def u8(self) -> int:
        v = self.d[self.p]
        self.p += 1
        return v

    def i32(self) -> int:
        v = struct.unpack_from("<i", self.d, self.p)[0]
        self.p += 4
        return v

    def u32(self) -> int:
        v = struct.unpack_from("<I", self.d, self.p)[0]
        self.p += 4
        return v

    def s(self) -> str:
        ln = struct.unpack_from("<H", self.d, self.p)[0]
        self.p += 2
        val = self.d[self.p : self.p + ln].decode("utf-8")
        self.p += ln
        return val


class _BinWriter:
    __slots__ = ("buf",)

    def __init__(self):
        self.buf = bytearray()

    def u8(self, v: int) -> None:
        self.buf.append(v & 0xFF)

    def i32(self, v: int) -> None:
        self.buf.extend(struct.pack("<i", int(v)))

    def u32(self, v: int) -> None:
        self.buf.extend(struct.pack("<I", int(v)))

    def s(self, v: str) -> None:
        b = (v or "").encode("utf-8")
        self.buf.extend(struct.pack("<H", len(b)))
        self.buf.extend(b)

    def to_bytes(self) -> bytes:
        return bytes(self.buf)


# ------------------------------------------------------------------
# Exact binary table parsers (verified byte-exact against live game)
# ------------------------------------------------------------------
def _extract_textasset_payload(raw_script: Any) -> bytes:
    if isinstance(raw_script, str):
        return raw_script.encode("utf-8", errors="surrogateescape")
    return bytes(raw_script)


def parse_dango_bytes(raw: bytes) -> List[Dict[str, Any]]:
    r = _BinReader(raw)
    if r.u8() != 1:
        raise ValueError("Invalid dango.bytes header")
    cnt = r.u32()
    rows: List[Dict[str, Any]] = []
    for _ in range(cnt):
        desc = r.s()
        gene = r.s()
        u1 = r.i32()
        row_id = r.i32()
        name = r.s()
        pet_id = r.i32()
        res = r.s()
        u2 = r.i32()
        rows.append(
            {
                "id": row_id,
                "name": name,
                "pet_id": pet_id,
                "res": res,
                "gene": gene,
                "desc": desc,
                "u1": u1,
                "u2": u2,
            }
        )
    return rows


SOMUA_MODEL_PART_INT_INDEX: Dict[str, int] = {
    "back": 1,
    "body": 2,
    "ear": 3,
    "expression": 4,
    "hand": 5,
    "hair": 6,
    "surrounding": 7,
    "tail": 8,
    "topwear": 9,
}


def parse_somua_model_full_bytes(raw: bytes) -> List[Dict[str, Any]]:
    """Byte-exact full parser for SomuaModelConfig.bytes (preserves all fields & 9-part toggles)."""
    r = _BinReader(raw)
    if r.u8() != 1:
        raise ValueError("Invalid SomuaModelConfig.bytes header")
    cnt = r.u32()
    rows: List[Dict[str, Any]] = []
    for _ in range(cnt):
        s1 = r.s()
        s2 = r.s()
        u1 = r.i32()
        u2 = r.i32()
        desc = r.s()
        ints = [r.i32() for _ in range(10)]
        tag_raw = r.s()
        name = r.s()
        s3 = r.s()
        pet_id = r.i32()
        s4 = r.s()
        rows.append(
            {
                "s1": s1,
                "s2": s2,
                "u1": u1,
                "u2": u2,
                "desc": desc,
                "ints": ints,
                "tag_raw": tag_raw,
                "name": name,
                "s3": s3,
                "pet_id": pet_id,
                "s4": s4,
            }
        )
    if r.p != len(raw):
        raise ValueError(f"SomuaModelConfig.bytes trailing bytes: {r.p}/{len(raw)}")
    return rows


def serialize_somua_model_full_bytes(rows: List[Dict[str, Any]]) -> bytes:
    w = _BinWriter()
    w.u8(1)
    w.u32(len(rows))
    for x in rows:
        w.s(x["s1"])
        w.s(x["s2"])
        w.i32(x["u1"])
        w.i32(x["u2"])
        w.s(x["desc"])
        for v in x["ints"]:
            w.i32(v)
        w.s(x["tag_raw"])
        w.s(x["name"])
        w.s(x["s3"])
        w.i32(x["pet_id"])
        w.s(x["s4"])
    return w.to_bytes()


def parse_somua_model_bytes(raw: bytes) -> List[Dict[str, Any]]:
    rows = parse_somua_model_full_bytes(raw)
    return [
        {
            "index": x["ints"][0],
            "pet_id": x["pet_id"],
            "name": x["name"],
            "tag": re.sub(r"<[^>]+>", "", x["tag_raw"]),
            "desc": x["desc"],
        }
        for x in rows
    ]


def parse_autocard_scene_bytes(raw: bytes) -> List[Dict[str, Any]]:
    r = _BinReader(raw)
    if r.u8() != 1:
        raise ValueError("Invalid autocardScene.bytes header")
    cnt = r.u32()
    rows: List[Dict[str, Any]] = []
    for _ in range(cnt):
        map_code = r.s()
        desc = r.s()
        scene_id = r.i32()
        name = r.s()
        is_default = r.i32()
        res = r.s()
        u1 = r.i32()
        tag = r.s()
        rows.append(
            {
                "id": scene_id,
                "map": map_code,
                "name": name,
                "res": res,
                "desc": desc,
                "tag": tag.split("_", 1)[-1] if "_" in tag else tag,
                "is_default": is_default == 1,
                "u1": u1,
            }
        )
    return rows


def parse_autocard_player_bytes(raw: bytes) -> List[Dict[str, Any]]:
    r = _BinReader(raw)
    if r.u8() != 1:
        raise ValueError("Invalid autocardPlayer.bytes header")
    cnt = r.u32()
    rows: List[Dict[str, Any]] = []
    for _ in range(cnt):
        u0 = r.i32()
        offset = r.s()
        sp1 = r.s()
        sp2 = r.s()
        sp3 = r.s()
        acts = r.s()
        atk = r.s()
        atk_sp = r.s()
        desc = r.s()
        gain = r.s()
        pid = r.i32()
        item_id = r.i32()
        u2 = r.i32()
        title = r.s()
        u3 = r.i32()
        res = r.s()
        name = r.s()
        u4 = r.i32()
        rarity = r.s()
        rows.append(
            {
                "u0": u0,
                "offset": offset,
                "sp1": sp1,
                "sp2": sp2,
                "sp3": sp3,
                "acts": acts,
                "atk": atk,
                "atk_sp": atk_sp,
                "desc": desc,
                "gain": gain,
                "id": pid,
                "item_id": item_id,
                "u2": u2,
                "title": title,
                "u3": u3,
                "res": res,
                "name": name,
                "u4": u4,
                "rarity_raw": rarity,
                "rarity": rarity.split("_", 1)[-1] if "_" in rarity else rarity,
            }
        )
    return rows


def serialize_autocard_player_bytes(rows: List[Dict[str, Any]]) -> bytes:
    w = _BinWriter()
    w.u8(1)
    w.u32(len(rows))
    for row in rows:
        w.i32(row["u0"])
        w.s(row["offset"])
        w.s(row["sp1"])
        w.s(row["sp2"])
        w.s(row["sp3"])
        w.s(row["acts"])
        w.s(row["atk"])
        w.s(row["atk_sp"])
        w.s(row["desc"])
        w.s(row["gain"])
        w.i32(row["id"])
        w.i32(row["item_id"])
        w.i32(row["u2"])
        w.s(row["title"])
        w.i32(row["u3"])
        w.s(row["res"])
        w.s(row["name"])
        w.i32(row["u4"])
        w.s(row["rarity_raw"])
    return w.to_bytes()


def parse_autocard_video_bytes(raw: bytes) -> List[Dict[str, Any]]:
    """Byte-exact parser for autoCardVideo.bytes (LittleHero CV voice lines & trigger hints)."""
    r = _BinReader(raw)
    if r.u8() != 1:
        raise ValueError("Invalid autoCardVideo.bytes header")
    cnt = r.u32()
    rows: List[Dict[str, Any]] = []
    for _ in range(cnt):
        voice_key = r.s()
        rid = r.i32()
        player_id = r.i32()
        text = r.s()
        trigger_desc = r.s()
        rows.append(
            {
                "id": rid,
                "player_id": player_id,
                "voice_key": voice_key,
                "text": text,
                "trigger_desc": trigger_desc,
            }
        )
    if r.p != len(raw):
        raise ValueError(f"autoCardVideo.bytes trailing bytes: {r.p}/{len(raw)}")
    return rows


def serialize_autocard_video_bytes(rows: List[Dict[str, Any]]) -> bytes:
    """Byte-exact serializer for autoCardVideo.bytes."""
    w = _BinWriter()
    w.u8(1)
    w.u32(len(rows))
    for row in rows:
        w.s(str(row.get("voice_key") or ""))
        w.i32(int(row.get("id", 0)))
        w.i32(int(row.get("player_id", 0)))
        w.s(str(row.get("text") or ""))
        w.s(str(row.get("trigger_desc") or ""))
    return w.to_bytes()


def parse_autocard_skin_bytes(raw: bytes) -> List[Dict[str, Any]]:
    r = _BinReader(raw)
    if r.u8() != 1:
        raise ValueError("Invalid autocardSkin.bytes header")
    cnt = r.u32()
    rows: List[Dict[str, Any]] = []
    for _ in range(cnt):
        base_card_id = r.i32()
        desc = r.s()
        skin_id = r.i32()
        is_show = r.i32()
        item_id = r.i32()
        card_res = r.s()
        pos_str = r.s()
        rarity_lv = r.i32()
        spine = r.s()
        u2 = r.i32()
        u3 = r.i32()
        name = r.s()
        u4 = r.i32()
        rarity = r.s()
        u5 = r.i32()
        rows.append(
            {
                "skin_id": skin_id,
                "base_card_id": base_card_id,
                "card_res": card_res,
                "name": name,
                "rarity": rarity.split("_", 1)[-1] if "_" in rarity else rarity,
                "rarity_lv": rarity_lv,
                "spine": spine,
                "desc": desc,
            }
        )
    return rows


def parse_autocard_role_bytes(raw: bytes) -> List[Dict[str, Any]]:
    r = _BinReader(raw)
    if r.u8() != 1:
        raise ValueError("Invalid autocardRole.bytes header")
    cnt = r.u32()
    rows: List[Dict[str, Any]] = []
    for _ in range(cnt):
        s1 = r.s()
        s2 = r.s()
        u1 = r.i32()
        u2 = r.i32()
        desc = r.s()
        u3 = r.i32()
        rid = r.i32()
        name = r.s()
        u4 = r.i32()
        u5 = r.i32()
        u6 = r.i32()
        u7 = r.i32()
        u8 = r.i32()
        skill_name = r.s()
        u9 = r.i32()
        skill_desc = r.s()
        u10 = r.i32()
        s3 = r.s()
        rows.append(
            {
                "id": rid,
                "name": name,
                "skill_name": skill_name,
                "skill_desc": skill_desc,
                "desc": desc,
            }
        )
    return rows


def parse_autocard_content_bytes(raw: bytes) -> List[Dict[str, Any]]:
    r = _BinReader(raw)
    if r.u8() != 1:
        raise ValueError("Invalid autocardContent.bytes header")
    cnt = r.u32()
    rows: List[Dict[str, Any]] = []
    for _ in range(cnt):
        s1 = r.s()
        s2 = r.s()
        u1 = r.i32()
        u2 = r.i32()
        u3 = r.i32()
        u4 = r.i32()
        desc = r.s()
        u5 = r.i32()
        content_id = r.i32()
        u7 = r.i32()
        s3 = r.s()
        u8 = r.i32()
        u9 = r.i32()
        u10 = r.i32()
        u11 = r.i32()
        u12 = r.i32()
        name = r.s()
        u13 = r.i32()
        card_res_id = r.i32()
        skins_str = r.s()
        u15 = r.i32()
        u16 = r.i32()
        skin_ids = [x.strip() for x in skins_str.split(",") if x.strip() and x.strip() != "0"]
        rows.append(
            {
                "content_id": content_id,
                "card_res_id": card_res_id,
                "card_res": f"card_{card_res_id}" if card_res_id > 0 else "",
                "name": name,
                "desc": desc,
                "skin_ids": skin_ids,
            }
        )
    return rows


def load_config_textassets(game_root: str, names: Tuple[str, ...]) -> Dict[str, bytes]:
    """Read requested config .bytes TextAssets from local ConfigPackage cache (read-only)."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {}
    _, _, _, _, cfg_m = ym.load_package_manifest(norm, CONFIG_PKG)
    _, cfg_cdir = ym.package_dirs(norm, CONFIG_PKG)
    if not cfg_m.bundles:
        return {}
    _, dp, _ = ym.bundle_cache_paths(cfg_cdir, cfg_m.bundles[0].fhash)
    if not os.path.isfile(dp):
        return {}
    wanted = set(names)
    out: Dict[str, bytes] = {}
    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    for obj in env.objects:
        if obj.type.name != "TextAsset":
            continue
        ta = obj.read()
        nm = getattr(ta, "m_Name", "")
        if nm in wanted:
            out[nm] = _extract_textasset_payload(ta.m_Script)
    return out


def _is_bundle_cached(cdir: str, b: Optional[ym.BundleRecord]) -> bool:
    if not b:
        return False
    _, dp, _ = ym.bundle_cache_paths(cdir, b.fhash)
    return os.path.isfile(dp)


# ------------------------------------------------------------------
# Structured catalog builders
# ------------------------------------------------------------------
BABY_GENE_NAMES = {
    "1": "宝宝(原始)",
    "2": "白色幼年",
    "3": "黑色幼年",
    "4": "红色幼年",
    "5": "绿色幼年",
    "6": "紫色幼年",
    "7": "黄色幼年",
    "8": "蓝色幼年",
}

TEEN_GENE_NAMES = {
    "1": "原始成长",
    "2": "白色成长",
    "3": "黑色成长",
    "4": "红色成长",
    "5": "绿色成长",
    "6": "紫色成长",
    "7": "黄色成长",
    "8": "蓝色成长",
}


def get_sumo_catalog(game_root: str) -> Dict[str, Any]:
    """Return full Somua (Dango) catalog combining ConfigPackage & DefaultPackage."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"items": [], "stats": {}}

    _, _, _, _, dm = ym.load_package_manifest(norm, DEFAULT_PKG)
    _, def_cdir = ym.package_dirs(norm, DEFAULT_PKG)
    cfgs = load_config_textassets(norm, ("dango", "SomuaModelConfig"))

    dango_rows = parse_dango_bytes(cfgs["dango"]) if "dango" in cfgs else []
    somua_rows = parse_somua_model_bytes(cfgs["SomuaModelConfig"]) if "SomuaModelConfig" in cfgs else []

    dango_by_res: Dict[str, Dict[str, Any]] = {r["res"]: r for r in dango_rows}
    somua_by_pid: Dict[str, Dict[str, Any]] = {str(r["pet_id"]): r for r in somua_rows}

    portrait_bundle = dm.bundle_by_name.get(SOMUA_PORTRAIT_BUNDLE)
    portrait_cached = _is_bundle_cached(def_cdir, portrait_bundle)
    portrait_ids: set[str] = set()
    if portrait_bundle:
        for ap, bid in dm.assets:
            if bid == portrait_bundle.index and ap.lower().endswith(".png"):
                portrait_ids.add(os.path.splitext(os.path.basename(ap))[0])

    items: List[Dict[str, Any]] = []
    seen_keys: set[str] = set()

    # 1. All art_ui_tuanzi_* Spine bundles
    for b in sorted(dm.bundles, key=lambda x: x.name):
        if not b.name.startswith("art_ui_tuanzi_"):
            continue
        key = b.name[len("art_ui_tuanzi_") :]
        seen_keys.add(key)
        cached = _is_bundle_cached(def_cdir, b)
        d_row = dango_by_res.get(key)

        if key.startswith("dango_"):
            pid = key[len("dango_") :]
            s_row = somua_by_pid.get(pid)
            name = (d_row["name"] if d_row else None) or (s_row["name"] if s_row else f"苏摩 #{pid}")
            stage = "adult"
            stage_label = "成年团子"
            portrait_id = pid if pid in portrait_ids else ""
            tag = s_row["tag"] if s_row else ""
        elif key.startswith("baby_"):
            idx = key[len("baby_") :]
            name = BABY_GENE_NAMES.get(idx, f"幼年团子 #{idx}")
            stage = "baby"
            stage_label = "幼年期"
            portrait_id = ""
            tag = "幼年形态"
        elif key.startswith("teen_"):
            idx = key[len("teen_") :]
            name = TEEN_GENE_NAMES.get(idx, f"成长团子 #{idx}")
            stage = "teen"
            stage_label = "成长期"
            portrait_id = ""
            tag = "成长形态"
        else:
            name = d_row["name"] if d_row else f"特殊团子 ({key})"
            stage = "sp"
            stage_label = "特殊建模"
            portrait_id = ""
            tag = "特殊"

        items.append(
            {
                "key": key,
                "name": name,
                "stage": stage,
                "stage_label": stage_label,
                "tag": tag,
                "bundle_name": b.name,
                "has_spine": True,
                "spine_cached": cached,
                "portrait_id": portrait_id,
                "has_portrait": bool(portrait_id),
                "portrait_cached": bool(portrait_id) and portrait_cached,
                "preview_kind": "sumo_portrait" if portrait_id else "sumo_spine",
                "preview_id": portrait_id if portrait_id else key,
            }
        )

    # 2. Battle-only Somua portraits without standalone dango Spine
    for pid in sorted(portrait_ids, key=lambda x: (0, int(x)) if x.isdigit() else (1, x)):
        key = f"dango_{pid}"
        if key in seen_keys:
            continue
        s_row = somua_by_pid.get(pid)
        name = s_row["name"] if s_row else f"苏摩立绘 #{pid}"
        items.append(
            {
                "key": f"portrait_{pid}",
                "name": name,
                "stage": "portrait_only",
                "stage_label": "大作战专属",
                "tag": s_row["tag"] if s_row else "大作战",
                "bundle_name": "",
                "has_spine": False,
                "spine_cached": False,
                "portrait_id": pid,
                "has_portrait": True,
                "portrait_cached": portrait_cached,
                "preview_kind": "sumo_portrait",
                "preview_id": pid,
            }
        )

    stage_order = {"adult": 0, "sp": 1, "teen": 2, "baby": 3, "portrait_only": 4}
    items.sort(key=lambda x: (stage_order.get(x["stage"], 9), x["name"]))
    return {
        "items": items,
        "stats": {
            "total": len(items),
            "spine_count": sum(1 for x in items if x["has_spine"]),
            "portrait_count": sum(1 for x in items if x["has_portrait"]),
        },
    }


def get_autocard_catalog(game_root: str) -> Dict[str, Any]:
    """Return full AutoCard (群星牌) catalog: scenes, players, cards, skins, roles."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"scenes": [], "players": [], "cards": [], "skins": [], "roles": []}

    _, _, _, _, dm = ym.load_package_manifest(norm, DEFAULT_PKG)
    _, def_cdir = ym.package_dirs(norm, DEFAULT_PKG)
    cfgs = load_config_textassets(
        norm,
        ("autocardScene", "autocardPlayer", "autocardSkin", "autocardRole", "autocardContent"),
    )

    # 1. Scenes (CombatBoard)
    cb_bundle = dm.bundle_by_name.get(AUTOCARD_COMBATBOARD_BUNDLE)
    cb_cached = _is_bundle_cached(def_cdir, cb_bundle)
    bg_bundle = dm.bundle_by_name.get(AUTOCARD_SCENE_BG_BUNDLE)
    bg_cached = _is_bundle_cached(def_cdir, bg_bundle)
    scenes_raw = parse_autocard_scene_bytes(cfgs["autocardScene"]) if "autocardScene" in cfgs else []
    scenes: List[Dict[str, Any]] = []
    for sc in scenes_raw:
        scenes.append(
            {
                **sc,
                "cached": cb_cached,
                "preview_cached": bg_cached,
            }
        )

    # 2. LittleHero Players
    lh_bundle = dm.bundle_by_name.get(AUTOCARD_LITTLEHERO_BUNDLE)
    lh_cached = _is_bundle_cached(def_cdir, lh_bundle)
    mp_bundle = dm.bundle_by_name.get(AUTOCARD_MINIPET_BUNDLE)
    mp_cached = _is_bundle_cached(def_cdir, mp_bundle)
    lh_prefabs: set[str] = set()
    if lh_bundle:
        for ap, bid in dm.assets:
            if bid == lh_bundle.index and ap.lower().endswith(".prefab"):
                lh_prefabs.add(os.path.splitext(os.path.basename(ap))[0].lower())

    players_raw = parse_autocard_player_bytes(cfgs["autocardPlayer"]) if "autocardPlayer" in cfgs else []
    players: List[Dict[str, Any]] = []
    for pl in players_raw:
        has_prefab = pl["res"].lower() in lh_prefabs
        players.append(
            {
                "id": str(pl["id"]),
                "res": pl["res"],
                "name": pl["name"],
                "rarity": pl["rarity"],
                "acts": pl["acts"],
                "desc": pl["desc"],
                "gain": pl["gain"],
                "cached": lh_cached and has_prefab,
                "ui_cached": mp_cached,
            }
        )

    # 3. Cards & Official Skins
    skins_raw = parse_autocard_skin_bytes(cfgs["autocardSkin"]) if "autocardSkin" in cfgs else []
    content_raw = parse_autocard_content_bytes(cfgs["autocardContent"]) if "autocardContent" in cfgs else []
    skin_by_res: Dict[str, Dict[str, Any]] = {s["card_res"].lower(): s for s in skins_raw}
    content_by_res: Dict[str, Dict[str, Any]] = {}
    for c in content_raw:
        if c["card_res"]:
            content_by_res.setdefault(c["card_res"].lower(), c)

    # Enumerate all card_*.png assets in DefaultPackage
    cards: List[Dict[str, Any]] = []
    skins_out: List[Dict[str, Any]] = []
    card_bundle_map: Dict[str, Tuple[str, bool]] = {}
    for ap, bid in dm.assets:
        low = ap.lower()
        if low.startswith("assets/art/autocard/texture/cards/") and low.endswith(".png"):
            res_name = os.path.splitext(os.path.basename(ap))[0]
            b = dm.bundles[bid]
            cached = _is_bundle_cached(def_cdir, b)
            card_bundle_map[res_name.lower()] = (b.name, cached)
            sk = skin_by_res.get(res_name.lower())
            ct_row = content_by_res.get(res_name.lower())
            m_num = re.search(r"(\d+)$", res_name)
            num_id = int(m_num.group(1)) if m_num else 0
            if sk:
                name = sk["name"]
                rarity = sk["rarity"]
                is_skin = True
                desc = sk["desc"]
                skin_ids = []
            elif ct_row:
                name = ct_row["name"]
                rarity = "普通卡"
                is_skin = False
                desc = ct_row["desc"]
                skin_ids = ct_row["skin_ids"]
            else:
                name = f"卡牌 {res_name}"
                rarity = "普通卡"
                is_skin = res_name.lower().startswith("card_500") and len(res_name) >= 10
                desc = ""
                skin_ids = []

            cards.append(
                {
                    "card_res": res_name,
                    "num_id": num_id,
                    "name": name,
                    "rarity": rarity,
                    "is_skin": is_skin,
                    "has_spine": bool(sk and sk["spine"]),
                    "spine": sk["spine"] if sk else "",
                    "base_card_id": str(sk["base_card_id"]) if sk else "",
                    "skin_ids": skin_ids,
                    "desc": desc,
                    "bundle_name": b.name,
                    "cached": cached,
                }
            )

    for sk in skins_raw:
        bname, cached = card_bundle_map.get(sk["card_res"].lower(), ("", False))
        base_ct = content_by_res.get(f"card_{sk['base_card_id']}")
        skins_out.append(
            {
                **sk,
                "base_card_res": f"card_{sk['base_card_id']}" if sk["base_card_id"] > 0 else "",
                "base_card_name": base_ct["name"] if base_ct else f"#{sk['base_card_id']}",
                "bundle_name": bname,
                "cached": cached,
            }
        )

    cards.sort(key=lambda x: (0 if x["is_skin"] else 1, x["num_id"], x["card_res"]))

    # 4. AutoCard Roles (Heroes)
    roles_raw = parse_autocard_role_bytes(cfgs["autocardRole"]) if "autocardRole" in cfgs else []
    rc_bundle = dm.bundle_by_name.get(AUTOCARD_ROLE_CARD_BUNDLE)
    rh_bundle = dm.bundle_by_name.get(AUTOCARD_ROLE_HEAD_BUNDLE)
    rc_cached = _is_bundle_cached(def_cdir, rc_bundle)
    rh_cached = _is_bundle_cached(def_cdir, rh_bundle)

    role_card_ids: set[str] = set()
    role_head_ids: set[str] = set()
    if rc_bundle:
        for ap, bid in dm.assets:
            if bid == rc_bundle.index:
                m_r = re.search(r"role_(\d+)\.png$", ap, re.I)
                if m_r:
                    role_card_ids.add(m_r.group(1))
    if rh_bundle:
        for ap, bid in dm.assets:
            if bid == rh_bundle.index:
                m_r = re.search(r"head_(\d+)\.png$", ap, re.I)
                if m_r:
                    role_head_ids.add(m_r.group(1))

    roles: List[Dict[str, Any]] = []
    for rl in roles_raw:
        rid_s = str(rl["id"])
        spine_bname = f"art_autocard_spine_roles_role{rid_s}_ani"
        sb = dm.bundle_by_name.get(spine_bname)
        roles.append(
            {
                "id": rid_s,
                "name": rl["name"],
                "skill_name": rl["skill_name"],
                "skill_desc": rl["skill_desc"],
                "desc": rl["desc"],
                "spine_bundle": spine_bname if sb else "",
                "has_spine": sb is not None,
                "spine_cached": _is_bundle_cached(def_cdir, sb),
                "has_card": rid_s in role_card_ids,
                "card_cached": (rid_s in role_card_ids) and rc_cached,
                "has_head": rid_s in role_head_ids,
                "head_cached": (rid_s in role_head_ids) and rh_cached,
            }
        )
    roles.sort(key=lambda x: int(x["id"]) if x["id"].isdigit() else 9999)

    return {
        "scenes": scenes,
        "players": players,
        "skins": skins_out,
        "cards": cards,
        "roles": roles,
    }


# ------------------------------------------------------------------
# Read-only preview PNG extraction (with optional max-side downscale)
# ------------------------------------------------------------------
def _extract_tex_png(bundle_path: str, tex_name: Optional[str] = None, max_side: int = 360) -> Optional[bytes]:
    if not os.path.isfile(bundle_path):
        return None
    with open(bundle_path, "rb") as f:
        env = UnityPy.load(f.read())
    target_low = tex_name.lower() if tex_name else None
    fallback_img = None
    for obj in env.objects:
        if obj.type.name != "Texture2D":
            continue
        tex = obj.read()
        nm = str(getattr(tex, "m_Name", ""))
        if target_low is None or nm.lower() == target_low:
            img = tex.image.convert("RGBA")
            if max_side and max(img.size) > max_side:
                img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            return buf.getvalue()
        if fallback_img is None:
            fallback_img = tex
    if target_low is None and fallback_img is not None:
        img = fallback_img.image.convert("RGBA")
        if max_side and max(img.size) > max_side:
            img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    return None


def extract_mode_preview_png(game_root: str, kind: str, item_id: str) -> Optional[bytes]:
    """Read-only thumbnail PNG extraction from DefaultPackage for UI preview."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return None
    _, _, _, _, dm = ym.load_package_manifest(norm, DEFAULT_PKG)
    _, def_cdir = ym.package_dirs(norm, DEFAULT_PKG)

    item_s = str(item_id).strip()
    if not item_s:
        return None

    if kind == "sumo_portrait":
        b = dm.bundle_by_name.get(SOMUA_PORTRAIT_BUNDLE)
        if not b:
            return None
        _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
        return _extract_tex_png(dp, item_s, max_side=280)

    if kind == "sumo_spine":
        b = dm.bundle_by_name.get(f"art_ui_tuanzi_{item_s}")
        if not b:
            return None
        _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
        return _extract_tex_png(dp, None, max_side=256)

    if kind == "ac_scene":
        b = dm.bundle_by_name.get(AUTOCARD_SCENE_BG_BUNDLE)
        if not b:
            return None
        _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
        return _extract_tex_png(dp, item_s, max_side=520)

    if kind in ("ac_player", "ac_player_head"):
        b = dm.bundle_by_name.get(AUTOCARD_MINIPET_BUNDLE)
        if not b:
            return None
        _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
        png = _extract_tex_png(dp, f"minpet_collection_{item_s}", max_side=240)
        if png:
            return png
        return _extract_tex_png(dp, f"miniPet_{item_s}", max_side=240)

    if kind == "ac_player_art":
        b = dm.bundle_by_name.get(AUTOCARD_MINIPET_BUNDLE)
        if not b:
            return None
        _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
        return _extract_tex_png(dp, f"miniPet_{item_s}", max_side=480)

    if kind == "ac_player_bg":
        b = dm.bundle_by_name.get(AUTOCARD_MINIPET_BUNDLE)
        if not b:
            return None
        _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
        return _extract_tex_png(dp, f"miniPet_Bg_{item_s}", max_side=480)

    if kind == "ac_player_item":
        b = dm.bundle_by_name.get(AUTOCARD_MINIPET_BUNDLE)
        if not b:
            return None
        _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
        return _extract_tex_png(dp, f"minPet_item_{item_s}", max_side=240)

    if kind == "ac_card":
        hit = dm.find_asset(AUTOCARD_CARD_ASSET_FMT % item_s)
        if not hit:
            return None
        _, b = hit
        _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
        return _extract_tex_png(dp, item_s, max_side=280)

    if kind == "ac_role_head":
        b = dm.bundle_by_name.get(AUTOCARD_ROLE_HEAD_BUNDLE)
        if not b:
            return None
        _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
        return _extract_tex_png(dp, f"head_{item_s}", max_side=160)

    if kind == "ac_role_card":
        b = dm.bundle_by_name.get(AUTOCARD_ROLE_CARD_BUNDLE)
        if not b:
            return None
        _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
        return _extract_tex_png(dp, f"role_{item_s}", max_side=280)

    return None
