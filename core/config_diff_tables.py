"""Deep ConfigPackage Binary Table Parser & Diff Engine (周更透视镜 2.0).

100% read-only parser for official `ConfigPackage/pgame_configs_bytes` binary tables:
  - `skillTypes.bytes`     (139 element types)
  - `skill_effect.bytes`   (2,443+ skill effect templates with `{0}/{1}` placeholders & tags)
  - `effectInfo.bytes`     (2,443+ rich templates with `[sprite name=iconHit]` / `[color=#...]` + 36 param enums)
  - `moves.bytes`          (27,500+ moves with SideEffect/FriendSideEffect & exact arg substitution)
  - `signIcon_fight.bytes` (battle sign/buff icons & generic effects e.g. `#236..#243`)
  - `effectDes.bytes`      (status/mechanic definitions & monster bindings)
  - `petEffectIcon.bytes`  (1,200+ pet soulmarks with rich text)
  - `monsters.bytes`       (6,700+ pets with full 6-stat base stats & transform links)
  - `mintmark.bytes`       (3,800+ mintmarks with rarity & stat summary)

Also supports compact gzipped snapshots (`userdata/manifest_radar/cfg_<ver>.json.gz`),
automatic historical diff against any two ConfigPackage versions, "Latest Entries" view
for instant out-of-the-box value, and shareable Markdown report generation.
"""

from __future__ import annotations

import gzip
import html as html_lib
import json
import os
import re
import struct
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import UnityPy

from . import game_env as ge
from . import mintmark_studio as mms
from . import yoo_manifest as ym

CFG_PKG = "ConfigPackage"
CFG_BUNDLE = "pgame_configs_bytes"

_CACHE_LOCK = threading.Lock()
_PARSED_CACHE: Dict[Tuple[str, str], Dict[str, Any]] = {}

_RARITY_LABELS = {
    1: "灰·普通",
    2: "绿·优秀",
    3: "蓝·精良",
    4: "紫·史诗",
    5: "金·传说",
    6: "红·隐藏",
}

_CAT_LABELS = {1: "物攻", 2: "特攻", 4: "属性"}

_SPRITE_BADGE_MAP = {
    "iconhit": ("[命中]", "badge-hit"),
    "iconinherent": ("[固有]", "badge-inh"),
    "iconfirst": ("[先手]", "badge-first"),
    "iconboss": ("[Boss有效]", "badge-boss"),
}


def _rstr(b: bytes, p: int) -> Tuple[str, int]:
    if p + 2 > len(b):
        return "", len(b)
    n = struct.unpack_from("<H", b, p)[0]
    p += 2
    if p + n > len(b):
        return b[p:].decode("utf-8", "replace"), len(b)
    return b[p : p + n].decode("utf-8", "replace"), p + n


def _ri32_arr(b: bytes, p: int) -> Tuple[List[int], int]:
    if p >= len(b):
        return [], len(b)
    if b[p]:
        p += 1
        if p + 4 > len(b):
            return [], len(b)
        n = struct.unpack_from("<i", b, p)[0]
        p += 4
        if n < 0 or p + 4 * n > len(b):
            return [], len(b)
        return list(struct.unpack_from(f"<{n}i", b, p)), p + 4 * n
    return [], p + 1


def _rstr_arr(b: bytes, p: int) -> Tuple[List[str], int]:
    if p >= len(b):
        return [], len(b)
    if b[p]:
        p += 1
        if p + 4 > len(b):
            return [], len(b)
        n = struct.unpack_from("<i", b, p)[0]
        p += 4
        out: List[str] = []
        for _ in range(max(0, n)):
            s, p = _rstr(b, p)
            out.append(s)
        return out, p
    return [], p + 1


def _extract_script_bytes(obj: Any) -> bytes:
    raw = obj.get_raw_data()
    if len(raw) >= 8:
        name_len = struct.unpack_from("<I", raw, 0)[0]
        pos = (4 + name_len + 3) & ~3
        if pos + 4 <= len(raw):
            slen = struct.unpack_from("<I", raw, pos)[0]
            if pos + 4 + slen <= len(raw):
                return raw[pos + 4 : pos + 4 + slen]
    d = obj.read()
    s = getattr(d, "m_Script", b"")
    if isinstance(s, (bytes, bytearray)):
        return bytes(s)
    return str(s).encode("utf-8", "surrogateescape")


# ---------------------------------------------------------------------------
# Individual binary table parsers (all verified 0-byte alignment error)
# ---------------------------------------------------------------------------
def parse_skill_types(b: bytes) -> Dict[int, str]:
    if len(b) < 6:
        return {}
    p = 2
    cnt = struct.unpack_from("<i", b, p)[0]
    p += 4
    out: Dict[int, str] = {}
    for _ in range(cnt):
        _s0, p = _rstr(b, p)
        cn, p = _rstr(b, p)
        _f0 = b[p]
        p += 1
        n_en = struct.unpack_from("<i", b, p)[0]
        p += 4
        for _ in range(max(0, n_en)):
            _, p = _rstr(b, p)
        tid, _f2 = struct.unpack_from("<ii", b, p)
        p += 8
        out[int(tid)] = cn
    return out


def parse_skill_effect(b: bytes) -> Dict[int, Dict[str, Any]]:
    if len(b) < 5:
        return {}
    p = 1
    cnt = struct.unpack_from("<i", b, p)[0]
    p += 4
    out: Dict[int, Dict[str, Any]] = {}
    for _ in range(cnt):
        if p + 12 > len(b):
            break
        f0, arg_cnt = struct.unpack_from("<2i", b, p)
        p += 8
        _s_pre, p = _rstr(b, p)
        eid = struct.unpack_from("<i", b, p)[0]
        p += 4
        cond, p = _rstr(b, p)
        desc, p = _rstr(b, p)
        _f2 = struct.unpack_from("<i", b, p)[0]
        p += 4
        tag, p = _rstr(b, p)
        _t1 = struct.unpack_from("<i", b, p)[0]
        p += 4
        _st1, p = _rstr(b, p)
        _t2 = struct.unpack_from("<i", b, p)[0]
        p += 4
        _st2, p = _rstr(b, p)
        _t3 = struct.unpack_from("<i", b, p)[0]
        p += 4
        out[int(eid)] = {
            "id": int(eid),
            "arg_cnt": int(arg_cnt),
            "tag": tag,
            "cond": cond,
            "desc": desc,
            "f0": int(f0),
        }
    return out


def parse_effect_info(b: bytes) -> Tuple[Dict[int, Dict[str, Any]], Dict[int, List[str]]]:
    if len(b) < 6:
        return {}, {}
    p = 2
    cnt = struct.unpack_from("<i", b, p)[0]
    p += 4
    infos: Dict[int, Dict[str, Any]] = {}
    for _ in range(cnt):
        if p >= len(b):
            break
        rich, p = _rstr(b, p)
        arg_cnt, eid = struct.unpack_from("<2i", b, p)
        p += 8
        plain, p = _rstr(b, p)
        s_extra, p = _rstr(b, p)
        param_arr, p = _ri32_arr(b, p)
        f_end = struct.unpack_from("<i", b, p)[0]
        p += 4
        infos[int(eid)] = {
            "id": int(eid),
            "arg_cnt": int(arg_cnt),
            "rich": rich,
            "plain": plain,
            "extra": s_extra,
            "param_arr": param_arr,
            "f_end": int(f_end),
        }
    enums: Dict[int, List[str]] = {}
    if p < len(b) and b[p]:
        p += 1
        if p + 4 <= len(b):
            cnt2 = struct.unpack_from("<i", b, p)[0]
            p += 4
            for _ in range(max(0, cnt2)):
                if p + 6 > len(b):
                    break
                tid = struct.unpack_from("<i", b, p)[0]
                p += 4
                s_val, p = _rstr(b, p)
                enums[int(tid)] = s_val.split("|")
    return infos, enums


def parse_effect_des(b: bytes) -> Dict[int, Dict[str, Any]]:
    if len(b) < 6:
        return {}
    p = 2
    cnt = struct.unpack_from("<i", b, p)[0]
    p += 4
    out: Dict[int, Dict[str, Any]] = {}
    for _ in range(cnt):
        if p >= len(b):
            break
        desc, p = _rstr(b, p)
        icon, eid, kind = struct.unpack_from("<3i", b, p)
        p += 12
        name, p = _rstr(b, p)
        s1, p = _rstr(b, p)
        monsters, p = _rstr(b, p)
        f4 = struct.unpack_from("<i", b, p)[0]
        p += 4
        out[int(eid)] = {
            "id": int(eid),
            "name": name,
            "kind": int(kind),
            "icon": int(icon),
            "desc": desc,
            "monsters": monsters,
            "s1": s1,
            "f4": int(f4),
        }
    return out


def parse_sign_icon_fight(b: bytes) -> Dict[int, Dict[str, Any]]:
    if len(b) < 6:
        return {}
    p = 2
    cnt = struct.unpack_from("<I", b, p)[0]
    p += 4
    out: Dict[int, Dict[str, Any]] = {}
    for _ in range(cnt):
        if p + 4 > len(b):
            break
        des, p = _rstr(b, p)
        num_des, p = _rstr(b, p)
        if p + 4 > len(b):
            break
        kind_flag = struct.unpack_from("<i", b, p)[0]
        p += 4
        s4, p = _rstr(b, p)
        name, p = _rstr(b, p)
        head_frames, p = _rstr_arr(b, p)
        if p + 8 > len(b):
            break
        rec_id = struct.unpack_from("<I", b, p)[0]
        p += 4
        has_tips = struct.unpack_from("<i", b, p)[0]
        p += 4
        monsters_arr, p = _rstr_arr(b, p)
        if p + 8 > len(b):
            break
        f_a, f_b = struct.unpack_from("<2i", b, p)
        p += 8
        sub_des, p = _rstr_arr(b, p)
        sub_icons, p = _rstr_arr(b, p)
        sub_names, p = _rstr_arr(b, p)
        s_tail, p = _rstr(b, p)

        pids: List[int] = []
        for m in monsters_arr:
            parts = m.split("_")
            cand = parts[1] if len(parts) >= 2 else parts[0]
            if cand.isdigit() and int(cand) > 0:
                pids.append(int(cand))

        tags: List[str] = []
        if not pids:
            tags.append("通用效果")
        else:
            tags.append(f"专属({len(set(pids))}宠)")
        if num_des:
            tags.append(num_des)
        if s4 or has_tips or sub_des:
            tags.append("tips")

        out[int(rec_id)] = {
            "id": int(rec_id),
            "name": name or s_tail or f"印记 #{rec_id}",
            "des": des,
            "num_des": num_des,
            "s4": s4,
            "head_frames": head_frames,
            "pids": sorted(set(pids)),
            "sub_names": sub_names,
            "sub_des": sub_des,
            "sub_icons": sub_icons,
            "tags": tags,
            "kind_flag": int(kind_flag),
        }
    return out


def parse_pet_effect_icon(b: bytes) -> Dict[int, Dict[str, Any]]:
    if len(b) < 5:
        return {}
    p = 1
    cnt = struct.unpack_from("<i", b, p)[0]
    p += 4
    out: Dict[int, Dict[str, Any]] = {}
    for _ in range(cnt):
        if p >= len(b):
            break
        rich, p = _rstr(b, p)
        f0, icon_id, eid, f2, pid = struct.unpack_from("<5i", b, p)
        p += 20
        plain = re.sub(r"<[^>]+>", "", rich).replace("\r\n", "\n").strip()
        out[int(eid)] = {
            "id": int(eid),
            "pet_id": int(pid),
            "icon_id": int(icon_id),
            "rich": rich,
            "plain": plain,
        }
    return out


def _skip_move_group(b: bytes, p: int) -> Tuple[int, int]:
    """Skip a monster move group and return (new_pos, count_moves)."""
    if p >= len(b):
        return len(b), 0
    flag = b[p]
    p += 1
    if not flag:
        return p, 0
    total = 0
    # AdvMove
    if b[p]:
        p += 1
        n = struct.unpack_from("<i", b, p)[0]
        p += 4 + n * 20
        total += n
    else:
        p += 1
    # Move
    if b[p]:
        p += 1
        n = struct.unpack_from("<i", b, p)[0]
        p += 4 + n * 16
        total += n
    else:
        p += 1
    # SpMove
    if b[p]:
        p += 1
        n = struct.unpack_from("<i", b, p)[0]
        p += 4 + n * 20
        total += n
    else:
        p += 1
    return p, total


def parse_monsters_stats(b: bytes, skill_types: Dict[int, str]) -> Dict[int, Dict[str, Any]]:
    if len(b) < 6:
        return {}
    cnt = struct.unpack_from("<i", b, 2)[0]
    p = 6
    out: Dict[int, Dict[str, Any]] = {}
    for _ in range(cnt):
        if p + 18 > len(b):
            break
        atk, _cap, _combo, df = struct.unpack_from("<4i", b, p)
        p += 16
        name, p = _rstr(b, p)
        p += 12  # EvolvFlag, EvolvesTo, EvolvingLv
        p, mc1 = _skip_move_group(b, p)
        _ff, gender, hp, pid = struct.unpack_from("<4i", b, p)
        p += 16
        p, mc2 = _skip_move_group(b, p)
        if b[p]:
            p += 17
        else:
            p += 1
        pet_class, real_id = struct.unpack_from("<2i", b, p)
        p += 8
        p, _ = _skip_move_group(b, p)
        spatk, spdef = struct.unpack_from("<2i", b, p)
        p += 8
        p, _ = _skip_move_group(b, p)
        spd, _sup, transform, type_id, _vip, _fly, _ride = struct.unpack_from("<7i", b, p)
        p += 28
        total = hp + atk + df + spatk + spdef + spd
        out[int(pid)] = {
            "id": int(pid),
            "name": name,
            "type_id": int(type_id),
            "type_name": skill_types.get(int(type_id), f"属性#{type_id}"),
            "hp": int(hp),
            "atk": int(atk),
            "def": int(df),
            "spatk": int(spatk),
            "spdef": int(spdef),
            "spd": int(spd),
            "total": int(total),
            "real_id": int(real_id),
            "transform": int(transform),
            "gender": int(gender),
            "moves_cnt": int(mc1 + mc2),
        }
    return out


def parse_moves_full(b: bytes) -> Dict[int, Dict[str, Any]]:
    if len(b) < 7 or b[0] == 0 or b[1] == 0 or b[2] == 0:
        return {}
    cnt = struct.unpack_from("<i", b, 3)[0]
    p = 7
    out: Dict[int, Dict[str, Any]] = {}
    for _ in range(cnt):
        if p + 20 > len(b):
            break
        acc, atk_num, atk_type, cat, crit = struct.unpack_from("<5i", b, p)
        p += 20
        fse, p = _ri32_arr(b, p)
        fsea, p = _ri32_arr(b, p)
        mid, max_pp, mon_id, must_hit = struct.unpack_from("<4i", b, p)
        p += 16
        name, p = _rstr(b, p)
        power, prio = struct.unpack_from("<2i", b, p)
        p += 8
        se, p = _ri32_arr(b, p)
        sea, p = _ri32_arr(b, p)
        _src_mv, tid = struct.unpack_from("<2i", b, p)
        p += 8
        info, p = _rstr(b, p)
        ordinary = struct.unpack_from("<i", b, p)[0]
        p += 4
        out[int(mid)] = {
            "id": int(mid),
            "name": name,
            "cat": int(cat),
            "cat_label": _CAT_LABELS.get(int(cat), "其他"),
            "type_id": int(tid),
            "power": int(power),
            "max_pp": int(max_pp),
            "prio": int(prio),
            "must_hit": int(must_hit),
            "mon_id": int(mon_id),
            "se": se,
            "sea": sea,
            "fse": fse,
            "fsea": fsea,
            "info": info,
            "ordinary": int(ordinary),
        }
    return out


# ---------------------------------------------------------------------------
# Official rich-text & parameter substitution renderer
# ---------------------------------------------------------------------------
def _format_arg_value(
    val: int,
    enum_id: Optional[int],
    enums: Dict[int, List[str]],
    skill_types: Dict[int, str],
) -> str:
    if enum_id is None:
        return str(val)
    if enum_id == 14:
        return f"+{val}" if val > 0 else str(val)
    if enum_id == 22:
        return skill_types.get(int(val), f"属性#{val}")
    arr = enums.get(enum_id)
    if arr and 0 <= val < len(arr) and arr[val].strip():
        return arr[val].strip()
    return str(val)


def _format_effect_template(
    tmpl: str,
    args: List[int],
    param_arr: List[int],
    enums: Dict[int, List[str]],
    skill_types: Dict[int, str],
) -> str:
    # Build arg_idx -> enum_id mapping from param_arr triples (enum_id, lo, hi)
    enum_by_idx: Dict[int, int] = {}
    for i in range(0, len(param_arr) - 2, 3):
        eid, lo, hi = param_arr[i], param_arr[i + 1], param_arr[i + 2]
        for k in range(lo, hi + 1):
            enum_by_idx[k] = eid

    def _repl(m: re.Match) -> str:
        idx = int(m.group(1))
        if idx < len(args):
            return _format_arg_value(args[idx], enum_by_idx.get(idx), enums, skill_types)
        return m.group(0)

    return re.sub(r"\{(\d+)\}", _repl, tmpl)


def rich_to_plain_and_html(rich_text: str) -> Tuple[str, str]:
    """Convert Seer `[sprite name=iconHit]` + `[color=#52a5f2]...[/color]` into plain & safe HTML."""
    s = str(rich_text or "")
    # Extract prefix badge if present
    badges_plain: List[str] = []
    badges_html: List[str] = []

    def _spr_repl(m: re.Match) -> str:
        key = m.group(1).strip().lower()
        lbl, cls = _SPRITE_BADGE_MAP.get(key, (f"[{m.group(1).strip()}]", "badge-hit"))
        badges_plain.append(lbl)
        badges_html.append(f'<span class="cfg-eff-badge {cls}">{html_lib.escape(lbl)}</span>')
        return ""

    body = re.sub(r"\[sprite\s+name=([^\]]+)\]", _spr_repl, s, flags=re.I)

    # Plain version
    plain_body = re.sub(r"\[color=[^\]]+\](.*?)\[/color\]", r"\1", body, flags=re.I | re.S)
    plain = (" ".join(badges_plain) + " " if badges_plain else "") + plain_body.strip()

    # HTML version: escape everything first, then revive [color=#hex]...[/color]
    esc = html_lib.escape(body.strip())
    esc = re.sub(
        r"\[color=(#[0-9a-fA-F]{3,8})\](.*?)\[/color\]",
        r'<span class="cfg-kw" style="color:\1">\2</span>',
        esc,
        flags=re.I | re.S,
    )
    html_out = ("".join(badges_html) + " " if badges_html else "") + esc
    return plain.strip(), html_out.strip()


def render_move_effects(
    mv: Dict[str, Any],
    effect_infos: Dict[int, Dict[str, Any]],
    skill_effects: Dict[int, Dict[str, Any]],
    enums: Dict[int, List[str]],
    skill_types: Dict[int, str],
) -> List[Dict[str, Any]]:
    """Render all SideEffect + FriendSideEffect items of a move with exact argument binding."""
    rendered: List[Dict[str, Any]] = []

    def _consume(eids: List[int], all_args: List[int], prefix_label: str = "") -> None:
        cursor = 0
        for eid in eids:
            ei = effect_infos.get(eid)
            se = skill_effects.get(eid)
            ac = ei["arg_cnt"] if ei is not None else (se["arg_cnt"] if se is not None else 0)
            if ac < 0:
                ac = 0
            my_args = all_args[cursor : cursor + ac]
            cursor += ac
            tmpl = (ei["rich"] or ei["plain"]) if ei else (se["desc"] if se else f"效果 #{eid}")
            pa = ei["param_arr"] if ei else []
            filled = _format_effect_template(tmpl, my_args, pa, enums, skill_types)
            plain, html_s = rich_to_plain_and_html(filled)
            if prefix_label and not plain.startswith("["):
                plain = f"{prefix_label} {plain}"
                html_s = f'<span class="cfg-eff-badge badge-inh">{html_lib.escape(prefix_label)}</span> {html_s}'
            rendered.append(
                {
                    "eid": int(eid),
                    "tag": (se["tag"] if se else ""),
                    "args": my_args,
                    "plain": plain,
                    "html": html_s,
                }
            )

    _consume(mv.get("se") or [], mv.get("sea") or [], "")
    _consume(mv.get("fse") or [], mv.get("fsea") or [], "[附加]")
    return rendered


# ---------------------------------------------------------------------------
# Parse a complete ConfigPackage bundle into a normalized snapshot dictionary
# ---------------------------------------------------------------------------
def parse_config_bundle_bytes(bundle_bytes: bytes, ver: str = "") -> Dict[str, Any]:
    env = UnityPy.load(bundle_bytes)
    raws: Dict[str, bytes] = {}
    want = {
        "skillTypes",
        "skill_effect",
        "effectInfo",
        "effectDes",
        "signIcon_fight",
        "petEffectIcon",
        "moves",
        "monsters",
        "mintmark",
    }
    for obj in env.objects:
        if obj.type.name != "TextAsset":
            continue
        d = obj.read()
        nm = str(getattr(d, "m_Name", "") or "")
        if nm in want:
            raws[nm] = _extract_script_bytes(obj)

    def _safe(fn, *args, default):
        try:
            return fn(*args)
        except Exception:
            return default

    skill_types = _safe(parse_skill_types, raws.get("skillTypes", b""), default={})
    skill_effects = _safe(parse_skill_effect, raws.get("skill_effect", b""), default={})
    effect_infos, enums = _safe(parse_effect_info, raws.get("effectInfo", b""), default=({}, {}))
    effect_des = _safe(parse_effect_des, raws.get("effectDes", b""), default={})
    sign_icons = _safe(parse_sign_icon_fight, raws.get("signIcon_fight", b""), default={})
    pet_effects = _safe(parse_pet_effect_icon, raws.get("petEffectIcon", b""), default={})
    monsters = _safe(parse_monsters_stats, raws.get("monsters", b""), skill_types, default={})
    moves_raw = _safe(parse_moves_full, raws.get("moves", b""), default={})

    # Count move references for each skill_effect id so blank/placeholder entries can be explained accurately
    eff_ref_moves: Dict[int, List[Tuple[int, str]]] = {}
    for mid, mv in moves_raw.items():
        mname = str(mv.get("name") or "")
        for eid in set((mv.get("se") or []) + (mv.get("fse") or [])):
            eff_ref_moves.setdefault(int(eid), []).append((int(mid), mname))

    # Merge skill_effect + effectInfo into unified effect template dict
    merged_effects: Dict[str, Dict[str, Any]] = {}
    all_eids = sorted(set(skill_effects.keys()) | set(effect_infos.keys()))
    for eid in all_eids:
        se = skill_effects.get(eid) or {}
        ei = effect_infos.get(eid) or {}
        rich = ei.get("rich") or ""
        plain_src = se.get("desc") or ei.get("plain") or ""
        plain_clean, html_clean = rich_to_plain_and_html(rich or plain_src)
        refs = eff_ref_moves.get(int(eid)) or []
        test_only = bool(refs) and all(("测试" in nm or mid >= 40000) for mid, nm in refs)
        sample_ref = f"#{refs[0][0]} {refs[0][1]}" if refs else ""
        merged_effects[str(eid)] = {
            "id": int(eid),
            "tag": se.get("tag") or "",
            "arg_cnt": int(ei.get("arg_cnt", se.get("arg_cnt", 0))),
            "desc": plain_src or plain_clean,
            "rich": rich,
            "html": html_clean,
            "param_arr": ei.get("param_arr") or [],
            "ref_count": len(refs),
            "test_only": test_only,
            "sample_ref": sample_ref,
        }

    # Build moves with pre-rendered effects
    moves_out: Dict[str, Dict[str, Any]] = {}
    for mid, mv in moves_raw.items():
        effs = render_move_effects(mv, effect_infos, skill_effects, enums, skill_types)
        moves_out[str(mid)] = {
            "id": int(mid),
            "name": mv["name"],
            "cat": mv["cat"],
            "cat_label": mv["cat_label"],
            "type_id": mv["type_id"],
            "type_name": skill_types.get(mv["type_id"], f"属性#{mv['type_id']}"),
            "power": mv["power"],
            "max_pp": mv["max_pp"],
            "prio": mv["prio"],
            "must_hit": mv["must_hit"],
            "mon_id": mv["mon_id"],
            "se": mv["se"],
            "sea": mv["sea"],
            "info": mv["info"],
            "effects": effs,
            "effects_plain": "；".join(e["plain"] for e in effs) or mv["info"],
        }

    # Mintmarks
    mintmarks_out: Dict[str, Dict[str, Any]] = {}
    mm_raw = raws.get("mintmark", b"")
    if mm_raw:
        try:
            mm_entries = mms.parse_mintmark_bytes(mm_raw)
            for e in mm_entries:
                r_code = int(e.get("rarity") or 1)
                mintmarks_out[str(e["id"])] = {
                    "id": int(e["id"]),
                    "name": str(e.get("name") or ""),
                    "effect": str(e.get("effect") or ""),
                    "rarity": r_code,
                    "rarity_label": _RARITY_LABELS.get(r_code, f"档位{r_code}"),
                    "type_label": str(e.get("type_label") or "刻印"),
                    "max_lv": int(e.get("max_level") or 0),
                    "mon_ids": list(e.get("mon_ids") or []),
                }
        except Exception:
            pass

    return {
        "version": ver,
        "captured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "counts": {
            "skill_effects": len(merged_effects),
            "moves": len(moves_out),
            "sign_icons": len(sign_icons),
            "effect_des": len(effect_des),
            "pet_effects": len(pet_effects),
            "monsters": len(monsters),
            "mintmarks": len(mintmarks_out),
        },
        "skill_types": {str(k): v for k, v in skill_types.items()},
        "skill_effects": merged_effects,
        "moves": moves_out,
        "sign_icons": {str(k): v for k, v in sign_icons.items()},
        "effect_des": {str(k): v for k, v in effect_des.items()},
        "pet_effects": {str(k): v for k, v in pet_effects.items()},
        "monsters": {str(k): v for k, v in monsters.items()},
        "mintmarks": mintmarks_out,
    }


def _cfg_radar_dir(data_root: str) -> str:
    d = os.path.join(data_root, "manifest_radar")
    os.makedirs(d, exist_ok=True)
    return d


def capture_current_config_snapshot(game_root: str, data_root: str, *, force: bool = False) -> Dict[str, Any]:
    """Capture compact gzipped config snapshot for current live ConfigPackage (read-only)."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"ok": False}
    try:
        ver, _mp, _hp, _raw, parsed = ym.load_package_manifest(norm, CFG_PKG)
        _, cdir = ym.package_dirs(norm, CFG_PKG)
        b = parsed.bundle_by_name.get(CFG_BUNDLE) or parsed.bundles[0]
        _, dp, _ = ym.bundle_cache_paths(cdir, b.fhash)
        if not os.path.isfile(dp):
            return {"ok": False}
    except Exception:
        return {"ok": False}

    out_fp = os.path.join(_cfg_radar_dir(data_root), f"cfg_{ver}.json.gz")
    if os.path.isfile(out_fp) and not force:
        return {"ok": True, "version": ver, "cached": True}

    with open(dp, "rb") as f:
        snap = parse_config_bundle_bytes(f.read(), ver=ver)
    buf = gzip.compress(json.dumps(snap, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), compresslevel=5)
    ge.atomic_write_bytes(out_fp, buf)
    with _CACHE_LOCK:
        _PARSED_CACHE[(data_root, ver)] = snap
    return {"ok": True, "version": ver, "size_bytes": len(buf), "counts": snap["counts"]}


def _format_ver_label(ver: str) -> str:
    s = str(ver or "").strip()
    if len(s) >= 14 and s[:14].isdigit():
        return f"{s[0:4]}-{s[4:6]}-{s[6:8]} {s[8:10]}:{s[10:12]}"
    return s


def discover_config_snapshots(game_root: str, data_root: str) -> List[Dict[str, Any]]:
    """Discover all available ConfigPackage versions (radar gz + historical cached bundles + live)."""
    capture_current_config_snapshot(game_root, data_root, force=False)
    by_ver: Dict[str, Dict[str, Any]] = {}
    norm = ge.normalize_game_root(game_root)
    cdir = ym.package_dirs(norm, CFG_PKG)[1] if norm else ""

    # 1. Historical manifest backups whose pgame_configs_bytes cache still exists on disk!
    snap_root = os.path.join(data_root, "backup", "manifest_snapshots")
    if os.path.isdir(snap_root) and cdir:
        for d in sorted(os.listdir(snap_root)):
            dp = os.path.join(snap_root, d)
            if not os.path.isdir(dp):
                continue
            for fn in os.listdir(dp):
                if fn.startswith("PackageManifest_ConfigPackage_") and fn.endswith(".bytes"):
                    ver = fn[len("PackageManifest_ConfigPackage_") : -6]
                    if ver in by_ver:
                        continue
                    try:
                        with open(os.path.join(dp, fn), "rb") as f:
                            pm = ym.parse_manifest_bytes(f.read())
                        b = pm.bundle_by_name.get(CFG_BUNDLE) or (pm.bundles[0] if pm.bundles else None)
                        if b:
                            _, bdp, _ = ym.bundle_cache_paths(cdir, b.fhash)
                            if os.path.isfile(bdp):
                                by_ver[ver] = {
                                    "version": ver,
                                    "label": _format_ver_label(ver),
                                    "source": "cache_backup",
                                    "bundle_path": bdp,
                                }
                    except Exception:
                        pass

    # 2. Dedicated cfg_<ver>.json.gz snapshots
    rdir = _cfg_radar_dir(data_root)
    if os.path.isdir(rdir):
        for fn in sorted(os.listdir(rdir)):
            if fn.startswith("cfg_") and fn.endswith(".json.gz"):
                ver = fn[4:-8]
                by_ver[ver] = {
                    "version": ver,
                    "label": _format_ver_label(ver),
                    "source": "radar",
                    "gz_path": os.path.join(rdir, fn),
                }

    # 3. Current live version
    if norm:
        try:
            ver, _mp, _hp, _raw, pm = ym.load_package_manifest(norm, CFG_PKG)
            b = pm.bundle_by_name.get(CFG_BUNDLE) or pm.bundles[0]
            _, bdp, _ = ym.bundle_cache_paths(cdir, b.fhash)
            if os.path.isfile(bdp):
                rec = by_ver.get(ver) or {"version": ver, "source": "live"}
                rec["label"] = _format_ver_label(ver) + "（当前）"
                rec["is_live"] = True
                rec["bundle_path"] = bdp
                by_ver[ver] = rec
        except Exception:
            pass

    return sorted(by_ver.values(), key=lambda x: x["version"], reverse=True)


def load_config_snapshot(game_root: str, data_root: str, ver: str) -> Dict[str, Any]:
    with _CACHE_LOCK:
        cached = _PARSED_CACHE.get((data_root, ver))
        if cached is not None:
            return cached
    snaps = {s["version"]: s for s in discover_config_snapshots(game_root, data_root)}
    meta = snaps.get(ver)
    if not meta:
        raise ValueError(f"未找到配置表版本快照：{ver}")
    if meta.get("gz_path") and os.path.isfile(meta["gz_path"]):
        with gzip.open(meta["gz_path"], "rt", encoding="utf-8") as f:
            snap = json.load(f)
        # Backfill ref_count / test_only / sample_ref for older cached gz snapshots on the fly
        se_map = snap.get("skill_effects") or {}
        if se_map and "ref_count" not in next(iter(se_map.values())):
            ref_moves: Dict[str, List[Tuple[int, str]]] = {}
            for mv in (snap.get("moves") or {}).values():
                mid = int(mv.get("id") or 0)
                mname = str(mv.get("name") or "")
                seen_e: set = set()
                for eid in (mv.get("se") or []):
                    seen_e.add(str(eid))
                for ef in (mv.get("effects") or []):
                    if ef.get("eid") is not None:
                        seen_e.add(str(ef["eid"]))
                for ek in seen_e:
                    ref_moves.setdefault(ek, []).append((mid, mname))
            for ek, item in se_map.items():
                refs = ref_moves.get(str(ek)) or []
                item["ref_count"] = len(refs)
                item["test_only"] = bool(refs) and all(("测试" in nm or mid >= 40000) for mid, nm in refs)
                item["sample_ref"] = f"#{refs[0][0]} {refs[0][1]}" if refs else ""
    elif meta.get("bundle_path") and os.path.isfile(meta["bundle_path"]):
        with open(meta["bundle_path"], "rb") as f:
            snap = parse_config_bundle_bytes(f.read(), ver=ver)
        # Persist lightweight gz for fast future loads
        out_fp = os.path.join(_cfg_radar_dir(data_root), f"cfg_{ver}.json.gz")
        if not os.path.isfile(out_fp):
            try:
                buf = gzip.compress(
                    json.dumps(snap, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
                    compresslevel=5,
                )
                ge.atomic_write_bytes(out_fp, buf)
            except Exception:
                pass
    else:
        raise ValueError(f"配置表版本 {ver} 缺少有效数据文件")
    with _CACHE_LOCK:
        if len(_PARSED_CACHE) > 4:
            _PARSED_CACHE.clear()
        _PARSED_CACHE[(data_root, ver)] = snap
    return snap


# ---------------------------------------------------------------------------
# Diff engine & Latest-entries inspector
# ---------------------------------------------------------------------------
def _diff_dict_table(
    old_map: Dict[str, Dict[str, Any]],
    new_map: Dict[str, Dict[str, Any]],
    compare_keys: Tuple[str, ...],
) -> Dict[str, List[Dict[str, Any]]]:
    old_ids = set(old_map.keys())
    new_ids = set(new_map.keys())
    added = [new_map[k] for k in sorted(new_ids - old_ids, key=lambda x: int(x), reverse=True)]
    removed = [old_map[k] for k in sorted(old_ids - new_ids, key=lambda x: int(x), reverse=True)]
    changed: List[Dict[str, Any]] = []
    for k in sorted(old_ids & new_ids, key=lambda x: int(x), reverse=True):
        o = old_map[k]
        n = new_map[k]
        diffs = {}
        for ck in compare_keys:
            if o.get(ck) != n.get(ck):
                diffs[ck] = {"old": o.get(ck), "new": n.get(ck)}
        if diffs:
            changed.append({"id": n.get("id"), "old": o, "new": n, "diffs": diffs})
    return {"added": added, "changed": changed, "removed": removed}


def diff_config_versions(
    game_root: str,
    data_root: str,
    old_ver: str,
    new_ver: str,
) -> Dict[str, Any]:
    s1 = load_config_snapshot(game_root, data_root, old_ver)
    s2 = load_config_snapshot(game_root, data_root, new_ver)

    mons2 = s2.get("monsters") or {}

    se_diff = _diff_dict_table(
        s1.get("skill_effects") or {},
        s2.get("skill_effects") or {},
        ("desc", "rich", "tag", "arg_cnt"),
    )
    mv_diff = _diff_dict_table(
        s1.get("moves") or {},
        s2.get("moves") or {},
        ("name", "cat", "type_id", "power", "max_pp", "prio", "must_hit", "effects_plain"),
    )
    si_diff = _diff_dict_table(
        s1.get("sign_icons") or {},
        s2.get("sign_icons") or {},
        ("name", "des", "num_des", "pids", "sub_names", "sub_des"),
    )
    ed_diff = _diff_dict_table(
        s1.get("effect_des") or {},
        s2.get("effect_des") or {},
        ("name", "desc", "kind", "monsters"),
    )
    pe_diff = _diff_dict_table(
        s1.get("pet_effects") or {},
        s2.get("pet_effects") or {},
        ("pet_id", "plain"),
    )
    mon_diff = _diff_dict_table(
        s1.get("monsters") or {},
        mons2,
        ("name", "type_id", "hp", "atk", "def", "spatk", "spdef", "spd", "real_id", "transform"),
    )
    mm_diff = _diff_dict_table(
        s1.get("mintmarks") or {},
        s2.get("mintmarks") or {},
        ("name", "rarity", "max_attr"),
    )

    # Enrich pet_effects & sign_icons with pet names
    for bucket in (pe_diff["added"], [c["new"] for c in pe_diff["changed"]]):
        for it in bucket:
            pid = str(it.get("pet_id") or "")
            it["pet_name"] = (mons2.get(pid) or {}).get("name") or (f"#{pid}" if pid else "")
    for bucket in (si_diff["added"], [c["new"] for c in si_diff["changed"]]):
        for it in bucket:
            it["pet_names"] = [
                (mons2.get(str(p)) or {}).get("name") or f"#{p}" for p in (it.get("pids") or [])[:6]
            ]

    summary = {
        "skill_effects_added": len(se_diff["added"]),
        "skill_effects_changed": len(se_diff["changed"]),
        "moves_added": len(mv_diff["added"]),
        "moves_changed": len(mv_diff["changed"]),
        "sign_icons_added": len(si_diff["added"]),
        "sign_icons_changed": len(si_diff["changed"]),
        "effect_des_added": len(ed_diff["added"]),
        "pet_effects_added": len(pe_diff["added"]),
        "pet_effects_changed": len(pe_diff["changed"]),
        "monsters_added": len(mon_diff["added"]),
        "monsters_changed": len(mon_diff["changed"]),
        "mintmarks_added": len(mm_diff["added"]),
    }

    md = _build_config_diff_markdown(old_ver, new_ver, summary, se_diff, mv_diff, si_diff, ed_diff, pe_diff, mon_diff, mm_diff)

    return {
        "old_ver": old_ver,
        "new_ver": new_ver,
        "old_label": _format_ver_label(old_ver),
        "new_label": _format_ver_label(new_ver),
        "summary": summary,
        "skill_effects": {k: v[:250] for k, v in se_diff.items()},
        "moves": {k: v[:250] for k, v in mv_diff.items()},
        "sign_icons": {k: v[:200] for k, v in si_diff.items()},
        "effect_des": {k: v[:200] for k, v in ed_diff.items()},
        "pet_effects": {k: v[:200] for k, v in pe_diff.items()},
        "monsters": {k: v[:200] for k, v in mon_diff.items()},
        "mintmarks": {k: v[:200] for k, v in mm_diff.items()},
        "markdown": md,
    }


def get_latest_config_entries(
    game_root: str,
    data_root: str,
    *,
    ver: str = "",
    limit: int = 36,
    query: str = "",
) -> Dict[str, Any]:
    """Return latest entries (or search results) across all 7 tables for instant out-of-the-box inspection."""
    snaps = discover_config_snapshots(game_root, data_root)
    if not snaps:
        return {"ok": False, "version": "", "counts": {}}
    target_ver = ver if any(s["version"] == ver for s in snaps) else snaps[0]["version"]
    snap = load_config_snapshot(game_root, data_root, target_ver)
    mons = snap.get("monsters") or {}
    q = str(query or "").strip().lower()
    lim = max(10, min(150, int(limit or 36)))

    def _top(table: Dict[str, Dict[str, Any]], key_fn=lambda x: int(x["id"]), filter_fn=None) -> List[Dict[str, Any]]:
        items = list(table.values())
        if filter_fn is not None:
            items = [it for it in items if filter_fn(it)]
        if q:
            matched = []
            for it in items:
                blob = " ".join(
                    str(it.get(k) or "")
                    for k in ("id", "name", "desc", "des", "tag", "plain", "effects_plain", "info", "pet_id", "type_name")
                ).lower()
                if q in blob:
                    matched.append(it)
            items = matched
        items.sort(key=key_fn, reverse=True)
        return items[:lim]

    latest_se = _top(snap.get("skill_effects") or {})
    # For moves, prioritize non-placeholder high-ID moves (skip 45000/49999 test ids unless searching)
    latest_moves = _top(
        snap.get("moves") or {},
        filter_fn=(None if q else lambda m: int(m["id"]) < 45000 and bool(m.get("effects") or m.get("info"))),
    )
    latest_si = _top(snap.get("sign_icons") or {})
    for it in latest_si:
        it["pet_names"] = [(mons.get(str(p)) or {}).get("name") or f"#{p}" for p in (it.get("pids") or [])[:6]]

    latest_ed = _top(snap.get("effect_des") or {})
    latest_pe = _top(snap.get("pet_effects") or {})
    for it in latest_pe:
        pid = str(it.get("pet_id") or "")
        it["pet_name"] = (mons.get(pid) or {}).get("name") or (f"#{pid}" if pid else "")

    latest_mons = _top(
        mons,
        filter_fn=(None if q else lambda m: 1000 <= int(m["id"]) < 10000),
    )
    latest_mms = _top(snap.get("mintmarks") or {})

    return {
        "ok": True,
        "version": target_ver,
        "label": _format_ver_label(target_ver),
        "counts": snap.get("counts") or {},
        "query": q,
        "skill_effects": latest_se,
        "moves": latest_moves,
        "sign_icons": latest_si,
        "effect_des": latest_ed,
        "pet_effects": latest_pe,
        "monsters": latest_mons,
        "mintmarks": latest_mms,
    }


def _build_config_diff_markdown(
    old_ver: str,
    new_ver: str,
    summary: Dict[str, int],
    se_diff: Dict[str, List[Any]],
    mv_diff: Dict[str, List[Any]],
    si_diff: Dict[str, List[Any]],
    ed_diff: Dict[str, List[Any]],
    pe_diff: Dict[str, List[Any]],
    mon_diff: Dict[str, List[Any]],
    mm_diff: Dict[str, List[Any]],
) -> str:
    lines = [
        "## 📜 赛尔号配置表深度解包速报（ConfigPackage）",
        f"- 对比版本：`{_format_ver_label(old_ver)}` → `{_format_ver_label(new_ver)}`",
        f"- 新增汇总：词条 **+{summary['skill_effects_added']}** / 技能 **+{summary['moves_added']}** / 战斗印记 **+{summary['sign_icons_added']}** / 精灵 **+{summary['monsters_added']}** / 魂印 **+{summary['pet_effects_added']}** / 刻印 **+{summary['mintmarks_added']}**",
    ]
    if mon_diff["added"]:
        lines += ["", "### 🧬 新增精灵"]
        for m in mon_diff["added"][:20]:
            lines.append(
                f"- `#{m['id']}` **{m['name']}**（{m['type_name']}｜总和 {m['total']}：`{m['hp']}/{m['atk']}/{m['def']}/{m['spatk']}/{m['spdef']}/{m['spd']}`）"
            )
    if si_diff["added"]:
        lines += ["", "### 🔖 新增战斗印记 / 通用效果"]
        for it in si_diff["added"][:25]:
            tags = " / ".join(it.get("tags") or [])
            lines.append(f"- `#{it['id']}` **{it['name']}**（{tags}）：{it.get('des') or ''}")
    if se_diff["added"]:
        lines += ["", "### 📝 新增技能词条模板"]
        for it in se_diff["added"][:30]:
            lines.append(f"- `#{it['id']}` [{it.get('tag') or '词条'}] {it.get('desc') or ''}")
    if mv_diff["added"]:
        lines += ["", "### ⚡ 新增技能完整效果"]
        for m in mv_diff["added"][:30]:
            prio_s = f" 先制{m['prio']:+d}" if m.get("prio") else ""
            lines.append(
                f"- `#{m['id']}` **{m['name']}**（{m['type_name']}·{m['cat_label']} 威力{m['power']} PP{m['max_pp']}{prio_s}）：{m.get('effects_plain') or ''}"
            )
    if pe_diff["added"]:
        lines += ["", "### ✨ 新增精灵魂印"]
        for it in pe_diff["added"][:15]:
            one_line = (it.get("plain") or "").replace("\n", " / ")
            lines.append(f"- `#{it['pet_id']}` **{it.get('pet_name') or ''}**：{one_line[:160]}")
    if mm_diff["added"]:
        lines += ["", "### 🔮 新增刻印"]
        for it in mm_diff["added"][:20]:
            lines.append(f"- `#{it['id']}` **{it['name']}**（{it['rarity_label']}）")
    return "\n".join(lines)
