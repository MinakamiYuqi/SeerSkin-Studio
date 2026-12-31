"""Local Peak Battle Replay Manager, Permanent Archiver, COS Completer & Full Combat Telemetry Decoder.

100% read-only against the game's live `%USERPROFILE%\\AppData\\LocalLow\\taomee\\赛尔号\\record`
cache (except explicit user `.zip` import into `record/imported/`):
  - Automatically mirrors scanned matches into `userdata/replay_archive/` permanently.
  - Completes partially buffered replays directly from Taomee's official public COS
    (`http://seer-cosuploader.61.com/seer/product/<YYYY_MM_DD>/<key>_<n>.replay`).
  - Decodes full Seer PvP combat telemetry:
      * `_bp.replay`: 12-pet pools, 3 BAN, 6 PICK, stars, `catch_time -> pid`
      * `_0.replay` (`cmd 2503`): player nicknames & starters
      * `_1..N.replay`:
          - `cmd 2406` (`UsePetItemInfo`): exact potion name (via `ConfigPackage/itemsOptimizeCatItems*`) & HP healed
          - `cmd 2407` (`ChangePetInfo`): pet switches & switch-in HP
          - `cmd 2505` (`UseSkillInfo` / `AttackValue`): red direct dmg, fixed/true dmg, crit, heal, KO (`0/0`)
          - `cmd 2595` (`BUFF_REFRESH` / `BattleStageInfo`): exact shields, 45 abnormal statuses,
            6-stat boost/drop levels (`-6 ~ +6`), turn-based (`spType=1`) & count-based (`spType=2`)
            effects (via `ConfigPackage/buff.bytes`, 3,580 entries), and exclusive marks (`signIcon_fight.bytes`)
      * `_last.replay` (`cmd 2596`): winner UID, total rounds, `alive_self : alive_opp` scoreboard & ending reason.
"""

from __future__ import annotations

import datetime
import http.client
import io
import json
import os
import re
import shutil
import struct
import threading
import time
import urllib.error
import urllib.request
import zipfile
from typing import Any, Callable, Dict, List, Optional, Tuple

import UnityPy

from . import game_env as ge
from . import profile_and_art_studio as pas
from . import skill_fx_studio as sfx
from . import yoo_manifest as ym

REPLAY_RECORD_MAGIC = b"\x34\x19\xd8\xa2"
_MATCH_RE = re.compile(r"^(\d+)_(\d+)_(\d+)_(bp|\d+)\.replay$", re.IGNORECASE)
_SHARE_CODE_FULL_RE = re.compile(r"(?:SEER-RP:)?(\d{4}_\d{2}_\d{2})[/\\](\d+_\d+_\d+)", re.IGNORECASE)
_SHARE_CODE_KEY_RE = re.compile(r"(\d{4,12}_\d{4,12}_\d{9,12})")
COS_REPLAY_BASE = "http://seer-cosuploader.61.com/seer/product"
_COS_COMPLETE_LOCK = threading.Lock()

# Official 45 abnormal status names in exact index order (from `ConfigPackage/battle_effects.bytes`)
ABNORMAL_STATUS_NAMES: Tuple[str, ...] = (
    "麻痹", "中毒", "烧伤", "寄生对手", "寄生",
    "冻伤", "害怕", "疲惫", "睡眠", "石化",
    "混乱", "衰弱", "山神守护", "易燃", "狂暴",
    "冰封", "流血", "免疫弱化", "免疫异常", "瘫痪",
    "失明", "异常免疫", "焚烬", "诅咒", "烈焰诅咒",
    "致命诅咒", "虚弱诅咒", "感染", "束缚", "失神",
    "沉默", "臣服", "凝滞", "星赐", "星哲",
    "超频", "沸涌", "砥砺", "星赎", "神游",
    "空定", "狂信", "雷解", "渐冻", "魇昧",
)

# Statuses that prevent acting (control / hard CC)
HARD_CC_STATUS_INDICES = {0, 6, 7, 8, 9, 10, 15, 19, 22, 27, 28, 29, 30, 31, 32, 39, 40, 43, 44}

STAT_NAMES: Dict[int, str] = {
    1: "攻击",
    2: "防御",
    3: "特攻",
    4: "特防",
    5: "速度",
    6: "命中",
}
STAT_SHORT: Dict[int, str] = {1: "攻", 2: "防", 3: "特攻", 4: "特防", 5: "速", 6: "命"}

_COMBAT_DB_LOCK = threading.Lock()
_COMBAT_DB_CACHE: Dict[Tuple[str, float], Dict[str, Any]] = {}


def default_replay_root() -> str:
    prof = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    return os.path.join(prof, "AppData", "LocalLow", "taomee", "赛尔号", "record")


def archive_replay_root(data_root: str) -> str:
    return os.path.join(data_root, "replay_archive")


def _notes_path(data_root: str) -> str:
    return os.path.join(data_root, "replay_notes.json")


def _load_notes(data_root: str) -> Dict[str, Dict[str, Any]]:
    fp = _notes_path(data_root)
    if not os.path.isfile(fp):
        return {}
    try:
        with open(fp, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_notes(data_root: str, notes: Dict[str, Dict[str, Any]]) -> None:
    ge.atomic_write_json(_notes_path(data_root), notes)


def _text_asset_payload(obj: Any) -> bytes:
    raw = obj.get_raw_data()
    if len(raw) < 8:
        return b""
    nlen = struct.unpack_from("<I", raw, 0)[0]
    p = ((4 + nlen + 3) // 4) * 4
    if p + 4 > len(raw):
        return b""
    slen = struct.unpack_from("<I", raw, p)[0]
    p += 4
    return raw[p : p + slen]


def _read_u16_str(buf: bytes, pos: int) -> Tuple[str, int]:
    if pos + 2 > len(buf):
        return "", len(buf)
    ln = struct.unpack_from("<H", buf, pos)[0]
    pos += 2
    s = buf[pos : pos + ln].decode("utf-8", errors="replace")
    return s, pos + ln


def _load_combat_meta_db(game_root: str) -> Dict[str, Any]:
    """Cached loader for `ConfigPackage` combat lookup tables:
    - `buffs`: `{buff_id: {"tag": str, "desc": str}}` from `buff.bytes` (3,580 entries)
    - `items`: `{item_id: name}` from `itemsOptimizeCatItems3.bytes` (potions/meds)
    - `signs`: `{sign_id: {"name": str, "desc": str}}` from `signIcon_fight.bytes`
    - `natures`: `{nature_id: {"name": str, "desc": str}}` from `nature.bytes` (25 entries)
    - `suits`: `{"by_cloth": {cloth_id: (suit_id, name)}, "by_id": {suit_id: {"name": str, "pieces": int}}}` from `suit.bytes` (481 suits)
    - `titles`: `{title_id: {"name": str, "desc": str}}` from `achievements.bytes` (321 titles)
    - `traits`: `{"exact": ..., "prefix": ..., "by_eid": ...}` from `new_se.bytes` (400 entries)
    """
    empty: Dict[str, Any] = {
        "buffs": {},
        "items": {},
        "signs": {},
        "natures": {},
        "suits": {"by_cloth": {}, "by_id": {}},
        "titles": {},
        "traits": {"exact": {}, "prefix": {}, "by_eid": {}},
        "move_stones": {},
    }
    norm = ge.normalize_game_root(game_root) if game_root else ""
    if not norm:
        return empty
    try:
        _, _, _, _, cm = ym.load_package_manifest(norm, "ConfigPackage")
        _, cc = ym.package_dirs(norm, "ConfigPackage")
        _, cd, _ = ym.bundle_cache_paths(cc, cm.bundles[0].fhash)
        if not os.path.isfile(cd):
            return empty
        mtime = os.path.getmtime(cd)
    except Exception:
        return empty

    ckey = (norm, mtime)
    with _COMBAT_DB_LOCK:
        hit = _COMBAT_DB_CACHE.get(ckey)
        if hit is not None:
            return hit

    buffs: Dict[int, Dict[str, str]] = {}
    items: Dict[int, str] = {}
    signs: Dict[int, Dict[str, str]] = {}
    natures: Dict[int, Dict[str, str]] = {}
    suits_by_cloth: Dict[int, Tuple[int, str]] = {}
    suits_by_id: Dict[int, Dict[str, Any]] = {}
    titles: Dict[int, Dict[str, str]] = {}
    traits_exact: Dict[Tuple[int, str], Dict[str, Any]] = {}
    traits_prefix: Dict[Tuple[int, str], Dict[str, Any]] = {}
    traits_by_eid: Dict[int, Dict[str, Any]] = {}
    move_stones: Dict[int, str] = {}
    try:
        env = UnityPy.load(open(cd, "rb").read())
        for o in env.objects:
            if o.type.name != "TextAsset":
                continue
            d = o.read()
            nm = getattr(d, "m_Name", "")
            if nm == "buff":
                buf = _text_asset_payload(o)
                if len(buf) > 5:
                    bp = 1 if buf[0] == 1 else 0
                    cnt = struct.unpack_from("<I", buf, bp)[0]
                    bp += 4
                    for _ in range(min(cnt, 20000)):
                        if bp >= len(buf):
                            break
                        desc, bp = _read_u16_str(buf, bp)
                        tag, bp = _read_u16_str(buf, bp)
                        _dtag, bp = _read_u16_str(buf, bp)
                        if bp >= len(buf):
                            break
                        has_ic = buf[bp]
                        bp += 1
                        if has_ic and bp + 4 <= len(buf):
                            ic_cnt = struct.unpack_from("<i", buf, bp)[0]
                            bp += 4 + max(0, ic_cnt) * 4
                        if bp + 8 > len(buf):
                            break
                        _itype, bid = struct.unpack_from("<2i", buf, bp)
                        bp += 8
                        buffs[int(bid)] = {"tag": tag.strip(), "desc": desc.strip()}
            elif nm == "itemsOptimizeCatItems3":
                buf = _text_asset_payload(o)
                for m in re.finditer(rb"([\x00-\xff]{4})\x00\x00\x00\x00.{10}([\x03-\x40]\x00)([\xe4-\xe9][\x80-\xbf]{2,})", buf, flags=re.S):
                    iid = struct.unpack_from("<I", m.group(1), 0)[0]
                    if 100000 <= iid <= 9999999:
                        slen = struct.unpack_from("<H", m.group(2), 0)[0]
                        st_pos = m.start(3)
                        if st_pos + slen <= len(buf):
                            nm_s = buf[st_pos : st_pos + slen].decode("utf-8", errors="ignore").strip()
                            if nm_s and all(ord(ch) >= 32 for ch in nm_s):
                                items[int(iid)] = nm_s
            elif nm == "signIcon_fight":
                buf = _text_asset_payload(o)
                for m in re.finditer(rb"([\x01-\xff][\x00-\x0f]\x00\x00)\x00{8}.{8}([\x03-\x30]\x00)([\xe4-\xe9][\x80-\xbf]{2,})", buf, flags=re.S):
                    sid = struct.unpack_from("<I", m.group(1), 0)[0]
                    if 1 <= sid <= 5000:
                        slen = struct.unpack_from("<H", m.group(2), 0)[0]
                        st_pos = m.start(3)
                        if st_pos + slen <= len(buf):
                            sn = buf[st_pos : st_pos + slen].decode("utf-8", errors="ignore").strip()
                            if sn and all(ord(ch) >= 32 for ch in sn):
                                signs[int(sid)] = {"name": sn, "desc": ""}
            elif nm == "nature":
                buf = _text_asset_payload(o)
                if len(buf) > 6:
                    np = 2
                    ncnt = struct.unpack_from("<I", buf, np)[0]
                    np += 4
                    for _ in range(min(ncnt, 100)):
                        if np >= len(buf):
                            break
                        _des, np = _read_u16_str(buf, np)
                        des2, np = _read_u16_str(buf, np)
                        if np + 24 > len(buf):
                            break
                        nid = struct.unpack_from("<I", buf, np)[0]
                        np += 24
                        nname, np = _read_u16_str(buf, np)
                        natures[int(nid)] = {"name": nname.strip(), "desc": des2.strip()}
            elif nm == "suit":
                buf = _text_asset_payload(o)
                if len(buf) > 10:
                    sp = 2
                    if buf[0] == 1 and buf[1] != 1:
                        # Handle root u16-prefixed text added in 2026-12-31 suit.bytes
                        rlen = struct.unpack_from("<H", buf, 1)[0]
                        if 3 + rlen + 5 <= len(buf) and buf[3 + rlen] == 1:
                            sp = 3 + rlen + 1
                    scnt = struct.unpack_from("<I", buf, sp)[0]
                    sp += 4
                    for _ in range(min(scnt, 5000)):
                        if sp >= len(buf):
                            break
                        has_c = buf[sp]
                        sp += 1
                        cloths: List[int] = []
                        if has_c and sp + 4 <= len(buf):
                            ccnt = struct.unpack_from("<I", buf, sp)[0]
                            sp += 4
                            if sp + 4 * ccnt <= len(buf):
                                cloths = list(struct.unpack_from(f"<{ccnt}I", buf, sp))
                                sp += 4 * ccnt
                        if sp + 4 > len(buf):
                            break
                        sid = struct.unpack_from("<I", buf, sp)[0]
                        sp += 4
                        sname, sp = _read_u16_str(buf, sp)
                        _sdes, sp = _read_u16_str(buf, sp)
                        sp += 8
                        sname = sname.strip()
                        if sname:
                            suits_by_id[int(sid)] = {"name": sname, "pieces": len(cloths)}
                            for cid in cloths:
                                suits_by_cloth[int(cid)] = (int(sid), sname)
            elif nm == "new_se":
                buf = _text_asset_payload(o)
                if len(buf) > 6:
                    ep = 2
                    ecnt = struct.unpack_from("<I", buf, ep)[0]
                    ep += 4
                    for _ in range(min(ecnt, 2000)):
                        if ep + 8 > len(buf):
                            break
                        ep += 8
                        args_s, ep = _read_u16_str(buf, ep)
                        _s2, ep = _read_u16_str(buf, ep)
                        tname, ep = _read_u16_str(buf, ep)
                        if ep + 8 > len(buf):
                            break
                        eid, _idx = struct.unpack_from("<2I", buf, ep)
                        ep += 8
                        tdesc, ep = _read_u16_str(buf, ep)
                        if ep + 12 > len(buf):
                            break
                        _st0, star, _ex = struct.unpack_from("<3I", buf, ep)
                        ep += 12
                        tname = tname.strip()
                        if tname:
                            rec = {"name": tname, "desc": tdesc.strip(), "star": int(star)}
                            astr = args_s.strip()
                            traits_exact[(int(eid), astr)] = rec
                            p0 = astr.split(" ")[0] if astr else ""
                            if p0:
                                traits_prefix.setdefault((int(eid), p0), rec)
                            traits_by_eid.setdefault(int(eid), rec)
            elif nm == "achievements":
                buf = _text_asset_payload(o)
                for m in re.finditer(rb"\x08\x000x[0-9A-Fa-f]{6}", buf):
                    end_p = m.start()
                    t2 = ""
                    t2_start = -1
                    for back in range(3, 52):
                        st = end_p - back
                        if st < 12:
                            break
                        if struct.unpack_from("<H", buf, st - 2)[0] == back:
                            if all(b >= 0x20 for b in buf[st:end_p]):
                                try:
                                    t2 = buf[st:end_p].decode("utf-8")
                                    t2_start = st - 2
                                    break
                                except Exception:
                                    pass
                    if not t2 or t2_start < 16:
                        continue
                    t1_end = t2_start - 8
                    t2_b = t2.encode("utf-8")
                    t1_len = len(t2_b)
                    if t1_end - t1_len - 2 < 8:
                        continue
                    if buf[t1_end - t1_len : t1_end] != t2_b:
                        continue
                    if struct.unpack_from("<H", buf, t1_end - t1_len - 2)[0] != t1_len:
                        continue
                    ab_desc_end = t1_end - t1_len - 2
                    ab_desc = ""
                    ab_desc_start = -1
                    for back in range(0, 160):
                        st = ab_desc_end - back
                        if st < 8:
                            break
                        if struct.unpack_from("<H", buf, st - 2)[0] == back:
                            try:
                                ab_desc = buf[st:ab_desc_end].decode("utf-8")
                                ab_desc_start = st - 2
                                break
                            except Exception:
                                pass
                    if ab_desc_start < 8:
                        continue
                    ab_num_end = ab_desc_start
                    ab_num_start = -1
                    for back in range(0, 24):
                        st = ab_num_end - back
                        if st < 6:
                            break
                        if struct.unpack_from("<H", buf, st - 2)[0] == back:
                            try:
                                s_num = buf[st:ab_num_end].decode("ascii")
                                if all(ch.isalnum() or ch in "_-" for ch in s_num):
                                    ab_num_start = st - 2
                                    break
                            except Exception:
                                pass
                    if ab_num_start < 4:
                        continue
                    tid = struct.unpack_from("<I", buf, ab_num_start - 4)[0]
                    if 1 <= tid <= 50000:
                        titles[int(tid)] = {"name": t2.strip(), "desc": ab_desc.strip()}
            elif nm == "move_stones":
                buf = _text_asset_payload(o)
                # Each stone record stores its UTF-8 name followed by `<pw:u32><type:u32><acc:u32>` and next record's `<id:u32>`
                stone_names: List[str] = []
                for m in re.finditer(rb"([\x06-\x30]\x00)((?:[\xe4-\xe9][\x80-\xbf]{2})+-[A-Z])", buf):
                    ln = struct.unpack_from("<H", m.group(1), 0)[0]
                    st = m.start(2)
                    if st + ln <= len(buf):
                        nm_s = buf[st : st + ln].decode("utf-8", errors="ignore").strip()
                        if nm_s and "石" in nm_s:
                            stone_names.append(nm_s)
                for idx_st, st_name in enumerate(stone_names, start=1):
                    move_stones[idx_st] = st_name
    except Exception:
        pass

    # Built-in fallback names for the most common Peak Jihad potions
    for k, v in (
        (300749, "修的神奇药水"),
        (300751, "雷诺的急救包"),
        (300701, "全能恢复药剂"),
        (300750, "龙的振奋药水"),
        (300013, "高级体力药剂"),
        (300014, "超级体力药剂"),
        (300015, "巅峰体力药剂"),
        (300016, "初级活力药剂"),
        (300017, "中级活力药剂"),
        (300018, "高级活力药剂"),
    ):
        items.setdefault(k, v)

    res = {
        "buffs": buffs,
        "items": items,
        "signs": signs,
        "natures": natures,
        "suits": {"by_cloth": suits_by_cloth, "by_id": suits_by_id},
        "titles": titles,
        "traits": {"exact": traits_exact, "prefix": traits_prefix, "by_eid": traits_by_eid},
        "move_stones": move_stones,
    }
    with _COMBAT_DB_LOCK:
        _COMBAT_DB_CACHE.clear()
        _COMBAT_DB_CACHE[ckey] = res
    return res


def _resolve_suit_name(cloth_ids: List[int], suits_db: Dict[str, Any]) -> str:
    if not cloth_ids or not suits_db:
        return ""
    by_cloth = suits_db.get("by_cloth") or {}
    counts: Dict[int, Tuple[int, str]] = {}
    for cid in cloth_ids:
        hit = by_cloth.get(int(cid))
        if hit:
            sid, sname = hit
            prev = counts.get(sid)
            counts[sid] = ((prev[0] + 1) if prev else 1, sname)
    if not counts:
        return ""
    best_sid, (best_cnt, best_name) = max(counts.items(), key=lambda kv: kv[1][0])
    if best_cnt >= 2:
        return best_name
    return best_name if len(cloth_ids) <= 2 else ""


def _resolve_trait_info(
    trait_tuple: Optional[Tuple[int, int, int]],
    traits_db: Dict[str, Any],
) -> Dict[str, Any]:
    if not trait_tuple or not traits_db:
        return {}
    eid, a0, a1 = trait_tuple
    exact = traits_db.get("exact") or {}
    prefix = traits_db.get("prefix") or {}
    by_eid = traits_db.get("by_eid") or {}
    cands = []
    if a0 and a1:
        cands.append(f"{a0} {a1}")
    if a0 and not a1:
        cands.append(f"{a0}")
    if a1 and not a0:
        cands.append(f"{a1}")
    cands.append(f"{a0} {a1}")
    for key_s in cands:
        rec = exact.get((eid, key_s))
        if rec:
            return dict(rec)
    for p0 in (str(a0), str(a1)):
        if p0 and p0 != "0":
            rec = prefix.get((eid, p0))
            if rec:
                return dict(rec)
    rec = by_eid.get(eid)
    return dict(rec) if rec else {}


def _format_buff_desc(desc: str, common_num: int, extra_num: int, dvals: List[int]) -> str:
    if not desc:
        return ""
    s = desc
    # Replace placeholders like {0}, {1}, {roundnext[0]}, {roundType[0]} cleanly
    args = [common_num] + (dvals if dvals else ([extra_num] if extra_num else []))
    s = re.sub(r"\{round(?:next|Type)\[\d+\]\}", f"{common_num}回合内" if common_num > 0 else "本回合", s)
    s = re.sub(r"\{btlvInd\[\d+\]\}", "属性", s)
    s = re.sub(r"\{pOrm\[\d+\]\}", "提升", s)
    for i, val in enumerate(args[:4]):
        s = s.replace(f"{{{i}}}", str(val))
    return s


def _iter_replay_packets(raw: bytes):
    """Yield `(cmd, uid, res, body)` for every Seer TCP packet stored inside a `.replay` chunk."""
    n = len(raw)
    if n < 21:
        return
    pos = 4 if raw[:4] == REPLAY_RECORD_MAGIC else 0
    while pos + 17 <= n:
        if raw[pos : pos + 4] == REPLAY_RECORD_MAGIC:
            pos += 4
            if pos + 17 > n:
                break
        plen = struct.unpack_from(">I", raw, pos)[0]
        if plen < 17 or pos + plen > n:
            break
        cmd, uid, res = struct.unpack_from(">III", raw, pos + 5)
        body = raw[pos + 17 : pos + plen]
        yield cmd, uid, res, body
        pos += plen


def _parse_bp_replay(raw: bytes) -> Dict[int, Dict[str, Any]]:
    out: Dict[int, Dict[str, Any]] = {}
    if len(raw) < 20:
        return out
    pos = 4
    for _ in range(2):
        if pos + 16 > len(raw):
            break
        uid, rank_tier, stars, bag_cnt = struct.unpack_from("<4I", raw, pos)
        pos += 16
        if bag_cnt > 30 or pos + bag_cnt * 8 > len(raw):
            break
        ct_to_pid: Dict[int, int] = {}
        pool_pids: List[int] = []
        for _i in range(bag_cnt):
            pid, ct = struct.unpack_from("<2I", raw, pos)
            pos += 8
            pool_pids.append(pid)
            if ct:
                ct_to_pid[ct] = pid
        banned_pids: List[int] = []
        picked_pids: List[int] = []
        if pos + 36 <= len(raw):
            nine = struct.unpack_from("<9I", raw, pos)
            pos += 36
            for ct in nine[:3]:
                if ct in ct_to_pid:
                    banned_pids.append(ct_to_pid[ct])
            for ct in nine[3:]:
                if ct in ct_to_pid:
                    picked_pids.append(ct_to_pid[ct])
        out[int(uid)] = {
            "uid": int(uid),
            "rank_tier": int(rank_tier),
            "stars": int(stars),
            "ct_to_pid": ct_to_pid,
            "pool_pids": pool_pids,
            "banned_pids": banned_pids,
            "picked_pids": picked_pids,
        }
    return out


def _parse_ready_chunk(raw: bytes, uids: Tuple[int, int]) -> Dict[int, Dict[str, Any]]:
    """Decode `cmd 2503` (`NoteReadyToFightInfo`) in `_0.replay`.

    Byte-exact player & 6-pet lineup snapshot:
      - Player #0 (offset 8) is ALWAYS the room host (`is_host=True`, 🚩 房主 / 1P).
      - Each pet includes: `pid`, `dv`, `nature_id`, `level`, `hp`/`max_hp`,
        6 stats (`atk`, `def`, `sp_atk`, `sp_def`, `spd`), 6 EVs (`atk/def/sp_atk/sp_def/spd/hp`),
        all 5 skills + PP (including 5th skill), `catch_time`, trait (`status=1` in 24B effects),
        and `skin_id`.
      - Player tail includes equipped `cloth_ids` (suit pieces) and `title_id`.
    """
    info: Dict[int, Dict[str, Any]] = {}
    for cmd, _uid, _res, body in _iter_replay_packets(raw):
        if cmd != 2503 or len(body) < 40:
            continue
        parsed_ok = False
        try:
            p_cnt, _unk = struct.unpack_from(">2I", body, 0)
            if 1 <= p_cnt <= 4:
                pos = 8
                tmp: Dict[int, Dict[str, Any]] = {}
                for pi in range(p_cnt):
                    if pos + 32 > len(body):
                        raise ValueError("truncated player header")
                    p_uid = struct.unpack_from(">I", body, pos)[0]
                    pos += 4
                    nick_raw = body[pos : pos + 16].split(b"\x00", 1)[0]
                    nick = nick_raw.decode("utf-8", errors="replace").strip() or f"米米号 {p_uid}"
                    pos += 16
                    _m1, _m2, pet_cnt = struct.unpack_from(">3I", body, pos)
                    pos += 12
                    if pet_cnt > 12:
                        raise ValueError("unreasonable pet_cnt")
                    pets: List[Dict[str, Any]] = []
                    for _k in range(pet_cnt):
                        if pos + 174 > len(body):
                            raise ValueError("truncated pet header")
                        pid = struct.unpack_from(">I", body, pos)[0]
                        dv, nat, _u1, lvl = struct.unpack_from(">4I", body, pos + 20)
                        hp, mhp, atk, df, satk, sdf, spd = struct.unpack_from(">7I", body, pos + 48)
                        ev_hp, ev_atk, ev_def, ev_sa, ev_sd, ev_sp = struct.unpack_from(">6I", body, pos + 76)
                        sk_num = struct.unpack_from(">I", body, pos + 100)[0]
                        raw_sks = [struct.unpack_from(">2I", body, pos + 104 + j * 8) for j in range(5)]
                        ct = struct.unpack_from(">I", body, pos + 144)[0]
                        eff_cnt = struct.unpack_from(">H", body, pos + 172)[0]
                        if eff_cnt > 32 or pos + 174 + eff_cnt * 24 + 160 > len(body):
                            raise ValueError("truncated pet effects/tail")
                        trait_tuple: Optional[Tuple[int, int, int]] = None
                        ep = pos + 174
                        for _ei in range(eff_cnt):
                            eb = body[ep : ep + 24]
                            if eb[4] == 1 and trait_tuple is None:
                                eid = struct.unpack_from(">H", eb, 6)[0]
                                trait_tuple = (int(eid), int(eb[8]), int(eb[10]))
                            ep += 24
                        skin_id = struct.unpack_from(">I", body, ep + 56)[0]
                        pos = ep + 160
                        pets.append(
                            {
                                "pid": int(pid),
                                "catch_time": int(ct),
                                "level": int(lvl),
                                "dv": int(dv),
                                "nature_id": int(nat),
                                "hp": int(hp),
                                "max_hp": int(mhp),
                                "atk": int(atk),
                                "def": int(df),
                                "sp_atk": int(satk),
                                "sp_def": int(sdf),
                                "spd": int(spd),
                                "ev_hp": int(ev_hp),
                                "ev_atk": int(ev_atk),
                                "ev_def": int(ev_def),
                                "ev_sp_atk": int(ev_sa),
                                "ev_sp_def": int(ev_sd),
                                "ev_spd": int(ev_sp),
                                "sk_num": int(sk_num),
                                "skills": [(int(sid), int(pp)) for sid, pp in raw_sks if sid > 0],
                                "raw_skills": [(int(sid), int(pp)) for sid, pp in raw_sks],
                                "trait": trait_tuple,
                                "skin_id": int(skin_id),
                            }
                        )
                    cloth_ids: List[int] = []
                    title_id = 0
                    if pos + 4 <= len(body):
                        cloth_cnt = struct.unpack_from(">I", body, pos)[0]
                        pos += 4
                        if cloth_cnt <= 20 and pos + cloth_cnt * 8 <= len(body):
                            for _ci in range(cloth_cnt):
                                cid, _clv = struct.unpack_from(">2I", body, pos)
                                pos += 8
                                cloth_ids.append(int(cid))
                        if pos + 4 <= len(body):
                            title_id = int(struct.unpack_from(">I", body, pos)[0])
                            pos += 4
                    tmp[int(p_uid)] = {
                        "uid": int(p_uid),
                        "nick": nick,
                        "is_host": (pi == 0),
                        "pet_count": int(pet_cnt),
                        "first_pid": pets[0]["pid"] if pets else 0,
                        "pets": pets,
                        "cloth_ids": cloth_ids,
                        "title_id": title_id,
                    }
                if any(u in tmp for u in uids):
                    info = tmp
                    parsed_ok = True
        except Exception:
            parsed_ok = False

        if not parsed_ok:
            for target_uid in uids:
                needle = struct.pack(">I", target_uid)
                off = body.find(needle)
                if off >= 0 and off + 40 <= len(body):
                    nick_raw = body[off + 4 : off + 20].split(b"\x00", 1)[0]
                    nick = nick_raw.decode("utf-8", errors="replace").strip() or f"米米号 {target_uid}"
                    _, _, pet_cnt, first_pid = struct.unpack_from(">4I", body, off + 20)
                    info[int(target_uid)] = {
                        "uid": int(target_uid),
                        "nick": nick,
                        "is_host": (off == 8),
                        "pet_count": int(pet_cnt),
                        "first_pid": int(first_pid),
                        "pets": [],
                        "cloth_ids": [],
                        "title_id": 0,
                    }
        break
    return info


def _parse_finish_chunk(raw: bytes) -> Tuple[int, int]:
    for cmd, _uid, _res, body in _iter_replay_packets(raw):
        if cmd == 2596 and len(body) >= 8:
            winner_uid, total_rounds = struct.unpack_from(">II", body, 0)
            return int(winner_uid), int(total_rounds)
    return 0, 0


def _decode_battle_player_info(buf: bytes, pos: int) -> Tuple[Dict[str, Any], int]:
    """Decode `module.battle.BattlePlayerInfo` inside `cmd 2595` (`BUFF_REFRESH`)."""
    pid, ct, c_sh, k_sh = struct.unpack_from(">4i", buf, pos)
    pos += 16
    st_n = struct.unpack_from(">i", buf, pos)[0]
    pos += 4
    status_raw = buf[pos : pos + st_n]
    pos += st_n
    lv_n = struct.unpack_from(">i", buf, pos)[0]
    pos += 4
    lvs: List[Tuple[int, int, int]] = []
    for _ in range(lv_n):
        et, eid, av = struct.unpack_from(">3i", buf, pos)
        pos += 12
        lvs.append((et, eid, av))
    bf_n = struct.unpack_from(">i", buf, pos)[0]
    pos += 4
    buffs: List[Tuple[int, int, int, int, int, int, List[int]]] = []
    for _ in range(bf_n):
        bid, sp, _uq, stp, sid, cnum, enum, dcnt = struct.unpack_from(">8i", buf, pos)
        pos += 32
        dvals = list(struct.unpack_from(f">{dcnt}i", buf, pos)) if dcnt > 0 else []
        pos += 4 * max(0, dcnt)
        buffs.append((bid, sp, stp, sid, cnum, enum, dvals))
    yj_n = struct.unpack_from(">i", buf, pos)[0]
    pos += 4
    yinjis: List[Tuple[int, int, int, int]] = []
    for _ in range(yj_n):
        yid, _a, _b, _c, sid, cnum, enum, dcnt = struct.unpack_from(">8i", buf, pos)
        pos += 32
        pos += 4 * max(0, dcnt)
        yinjis.append((yid, sid, cnum, enum))
    ft_n = struct.unpack_from(">i", buf, pos)[0]
    pos += 4
    pos += 8 * max(0, ft_n)
    return {
        "uid": int(pid),
        "ct": int(ct),
        "common_shield": int(c_sh),
        "const_shield": int(k_sh),
        "status": [(i, v) for i, v in enumerate(status_raw) if v > 0],
        "lvs": lvs,
        "buffs": buffs,
        "yinjis": yinjis,
    }, pos


def _parse_buff_refresh_packet(body: bytes) -> Tuple[int, List[Tuple[int, Dict[str, Any], Dict[str, Any]]]]:
    """Decode `cmd 2595` (`BUFF_REFRESH`) into `(round, [(stageId, p1, p2), ...])`."""
    if len(body) < 8:
        return 0, []
    rnd, scnt = struct.unpack_from(">2I", body, 0)
    pos = 8
    stages: List[Tuple[int, Dict[str, Any], Dict[str, Any]]] = []
    try:
        for _ in range(min(scnt, 40)):
            if pos + 4 > len(body):
                break
            sid = struct.unpack_from(">i", body, pos)[0]
            pos += 4
            p1, pos = _decode_battle_player_info(body, pos)
            p2, pos = _decode_battle_player_info(body, pos)
            stages.append((int(sid), p1, p2))
    except Exception:
        pass
    return int(rnd), stages


def _format_player_state_snapshot(
    pinfo: Dict[str, Any],
    combat_db: Dict[str, Any],
) -> Dict[str, Any]:
    """Convert raw `BattlePlayerInfo` into compact human-readable PvP telemetry."""
    # 1. 6-stat boost/drop levels (effectId 1..6, level = argValue - 6)
    stat_map: Dict[int, int] = {}
    for et, eid, av in pinfo.get("lvs") or []:
        if et == 1 and 1 <= eid <= 6:
            lv = int(av) - 6
            if lv != 0:
                stat_map[eid] = lv
    stat_summary = ""
    stat_items: List[str] = []
    if len(stat_map) == 6 and len(set(stat_map.values())) == 1:
        v0 = next(iter(stat_map.values()))
        stat_summary = f"全属性{'+' if v0 > 0 else ''}{v0}"
        stat_items = [stat_summary]
    elif stat_map:
        for eid in range(1, 7):
            if eid in stat_map:
                v = stat_map[eid]
                stat_items.append(f"{STAT_SHORT[eid]}{'+' if v > 0 else ''}{v}")
        stat_summary = " ".join(stat_items)

    # 2. Abnormal statuses (0..44)
    statuses: List[Dict[str, Any]] = []
    cc_names: List[str] = []
    for idx, turns in pinfo.get("status") or []:
        nm = ABNORMAL_STATUS_NAMES[idx] if 0 <= idx < len(ABNORMAL_STATUS_NAMES) else f"异常#{idx}"
        is_cc = idx in HARD_CC_STATUS_INDICES
        statuses.append({"idx": idx, "name": nm, "turns": turns, "is_cc": is_cc})
        if is_cc:
            cc_names.append(f"{nm}({turns})")

    # 3. Turn-based (`spType=1`), Count-based (`spType=2`), and Soulmark/Passive (`spType=3`) buffs
    buff_db = combat_db.get("buffs") or {}
    turn_effects: List[Dict[str, Any]] = []
    count_effects: List[Dict[str, Any]] = []
    seen_t, seen_c = set(), set()
    for bid, sp, _stp, _sid, cnum, enum, dvals in pinfo.get("buffs") or []:
        if sp not in (1, 2):
            continue
        bmeta = buff_db.get(bid) or {}
        tag = bmeta.get("tag") or f"效果#{bid}"
        desc = _format_buff_desc(bmeta.get("desc") or "", cnum, enum, dvals)
        key = (bid, cnum)
        if sp == 1 and key not in seen_t:
            seen_t.add(key)
            turn_effects.append({"id": bid, "tag": tag, "num": cnum, "desc": desc})
        elif sp == 2 and key not in seen_c:
            seen_c.add(key)
            count_effects.append({"id": bid, "tag": tag, "num": cnum, "desc": desc})

    # 4. Exclusive marks (`battleYinJiInfos`)
    sign_db = combat_db.get("signs") or {}
    marks: List[Dict[str, Any]] = []
    for yid, _sid, cnum, enum in pinfo.get("yinjis") or []:
        sm = sign_db.get(yid) or {}
        marks.append({"id": yid, "name": sm.get("name") or f"印记#{yid}", "num": cnum, "extra": enum})

    return {
        "common_shield": pinfo.get("common_shield", 0),
        "const_shield": pinfo.get("const_shield", 0),
        "stats": stat_items,
        "stat_summary": stat_summary,
        "statuses": statuses,
        "cc_names": cc_names,
        "turn_effects": turn_effects,
        "count_effects": count_effects,
        "marks": marks,
    }


def _scan_match_groups(record_root: str) -> Dict[str, Dict[str, Any]]:
    groups: Dict[str, Dict[str, Any]] = {}
    if not record_root or not os.path.isdir(record_root):
        return groups
    for dirpath, _dirnames, filenames in os.walk(record_root):
        for fn in filenames:
            m = _MATCH_RE.match(fn)
            if not m:
                continue
            uid_a, uid_b, ts_str, suf = m.group(1), m.group(2), m.group(3), m.group(4).lower()
            key = f"{uid_a}_{uid_b}_{ts_str}"
            fp = os.path.join(dirpath, fn)
            g = groups.setdefault(
                key,
                {
                    "key": key,
                    "uid_a": int(uid_a),
                    "uid_b": int(uid_b),
                    "timestamp": int(ts_str),
                    "dir": dirpath,
                    "rel_dir": os.path.relpath(dirpath, record_root),
                    "files": {},
                    "total_bytes": 0,
                },
            )
            g["files"][suf] = fp
            try:
                g["total_bytes"] += os.path.getsize(fp)
            except OSError:
                pass
    return groups


def _sync_live_to_archive(live_root: str, arch_root: str) -> int:
    if not live_root or not os.path.isdir(live_root) or not arch_root:
        return 0
    copied = 0
    live_groups = _scan_match_groups(live_root)
    for key, g in live_groups.items():
        date_sub = g["rel_dir"]
        if not date_sub or date_sub == ".":
            date_sub = datetime.datetime.fromtimestamp(g["timestamp"]).strftime("%Y_%m_%d")
        dst_dir = os.path.join(arch_root, date_sub)
        os.makedirs(dst_dir, exist_ok=True)
        for _suf, src_fp in g["files"].items():
            dst_fp = os.path.join(dst_dir, os.path.basename(src_fp))
            try:
                if os.path.isfile(dst_fp) and os.path.getsize(dst_fp) == os.path.getsize(src_fp):
                    continue
                shutil.copy2(src_fp, dst_fp)
                copied += 1
            except OSError:
                pass
    return copied


def _merged_match_groups(data_root: str, record_root: str = "") -> Tuple[str, str, Dict[str, Dict[str, Any]]]:
    live_root = record_root.strip() or default_replay_root()
    arch_root = archive_replay_root(data_root) if data_root else ""
    if arch_root:
        _sync_live_to_archive(live_root, arch_root)

    live_g = _scan_match_groups(live_root)
    arch_g = _scan_match_groups(arch_root) if arch_root else {}

    merged: Dict[str, Dict[str, Any]] = {}
    for k, g in arch_g.items():
        g2 = dict(g)
        g2["files"] = dict(g["files"])
        g2["archived"] = True
        g2["in_game_cache"] = k in live_g
        merged[k] = g2
    for k, g in live_g.items():
        if k not in merged:
            g2 = dict(g)
            g2["files"] = dict(g["files"])
            g2["archived"] = k in arch_g
            g2["in_game_cache"] = True
            merged[k] = g2
        else:
            for suf, fp in g["files"].items():
                if suf not in merged[k]["files"]:
                    merged[k]["files"][suf] = fp
                    try:
                        merged[k]["total_bytes"] += os.path.getsize(fp)
                    except OSError:
                        pass
            merged[k]["in_game_cache"] = True
    return live_root, arch_root, merged


def _detect_local_uid(groups: Dict[str, Dict[str, Any]]) -> int:
    if len(groups) < 2:
        return 0
    freq: Dict[int, int] = {}
    for g in groups.values():
        for u in (g["uid_a"], g["uid_b"]):
            freq[u] = freq.get(u, 0) + 1
    best_u, best_c = max(freq.items(), key=lambda kv: kv[1])
    return best_u if best_c >= 2 else 0


def _enrich_pets(pids: List[int], mon_map: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for pid in pids:
        s = str(pid)
        ent = mon_map.get(s) or {}
        out.append({"pid": s, "name": ent.get("name") or f"#{s}"})
    return out


def _parse_attack_value_header(body: bytes, off: int) -> Optional[Dict[str, Any]]:
    """Decode `core.model.AttackValue.SetData` prefix + status + `_specailArr` checkpoints."""
    if off < 0 or off + 52 > len(body):
        return None
    vals = struct.unpack_from(">13i", body, off)
    uid, skill_id, rnd, pet_ct, _eff, atk_times, lost_hp, real_hurt, gain_hp, remain_hp, max_hp, m_state, pet_status = vals
    if uid <= 0 or rnd < 0 or rnd > 2000 or max_hp < 0 or max_hp > 5_000_000:
        return None
    if max_hp > 0 and (remain_hp < -1000 or remain_hp > max_hp + 50000):
        return None
    if max_hp == 0 and (remain_hp != 0):
        return None
    is_crit = False
    st_active: List[Tuple[int, int]] = []
    sp_arr: List[int] = []
    p = off + 52
    if p + 4 <= len(body):
        scnt = struct.unpack_from(">i", body, p)[0]
        p += 4
        if 0 <= scnt <= 20 and p + scnt * 8 + 4 <= len(body):
            p += scnt * 8
            is_crit = struct.unpack_from(">i", body, p)[0] != 0
            p += 4
            if p < len(body):
                st_len = body[p]
                p += 1
                if p + st_len <= len(body):
                    st_active = [(i, body[p + i]) for i in range(st_len) if body[p + i] > 0]
                    p += st_len
                    if p + 4 <= len(body):
                        sp_cnt = struct.unpack_from(">i", body, p)[0]
                        p += 4
                        if 0 < sp_cnt <= 64 and p + sp_cnt * 4 <= len(body):
                            sp_arr = list(struct.unpack_from(f">{sp_cnt}i", body, p))
    return {
        "uid": int(uid),
        "skill_id": int(skill_id),
        "round": int(rnd),
        "pet_ct": int(pet_ct),
        "atk_times": int(atk_times),
        "lost_hp": max(0, int(lost_hp)),
        "real_hurt": max(0, int(real_hurt)),
        "gain_hp": max(0, int(gain_hp)),
        "remain_hp": max(0, int(remain_hp)),
        "max_hp": int(max_hp),
        "is_crit": bool(is_crit),
        "is_ko": remain_hp == 0,
        "status": st_active,
        "sp_arr": sp_arr,
    }


def _extract_use_skill_pair(
    body: bytes,
    uids: Tuple[int, int],
    ct_maps: Dict[int, Dict[int, int]],
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    first = _parse_attack_value_header(body, 0)
    if not first or first["uid"] not in uids:
        return out
    out.append(first)

    other_uid = uids[1] if first["uid"] == uids[0] else uids[0]
    other_cts = set((ct_maps.get(other_uid) or {}).keys())
    needle = struct.pack(">i", other_uid)
    rnd_expected = first["round"]

    search_pos = 56
    best_cand: Optional[Dict[str, Any]] = None
    while True:
        idx = body.find(needle, search_pos)
        if idx < 0 or idx + 52 > len(body):
            break
        cand = _parse_attack_value_header(body, idx)
        if cand and cand["round"] == rnd_expected:
            if not other_cts or cand["pet_ct"] in other_cts or cand["pet_ct"] == 0:
                best_cand = cand
                break
            if best_cand is None:
                best_cand = cand
        search_pos = idx + 1
    if best_cand:
        out.append(best_cand)
    return out


def _parse_change_pet_packet(body: bytes, uids: Tuple[int, int]) -> Optional[Dict[str, Any]]:
    if len(body) < 40:
        return None
    uid, pid, ct = struct.unpack_from(">3i", body, 0)
    if uid not in uids or pid <= 0 or pid > 10_000_000:
        return None
    name_raw = body[12:28].split(b"\x00", 1)[0]
    lvl, hp, max_hp = struct.unpack_from(">3i", body, 28)
    if max_hp <= 0 or max_hp > 5_000_000 or hp < 0 or hp > max_hp + 50000:
        return None
    return {
        "uid": int(uid),
        "pet_id": int(pid),
        "pet_ct": int(ct),
        "pet_name_raw": name_raw.decode("utf-8", errors="replace").strip(),
        "level": int(lvl),
        "hp": int(hp),
        "max_hp": int(max_hp),
    }


def _parse_use_item_packet(body: bytes, uids: Tuple[int, int]) -> Optional[Dict[str, Any]]:
    """Decode `cmd 2406` (`UsePetItemInfo`: `userID, itemID, userHP, changeHp, round`)."""
    if len(body) < 20:
        return None
    uid, item_id, user_hp, change_hp, rnd = struct.unpack_from(">IIIii", body, 0)
    if uid not in uids or item_id <= 0:
        return None
    return {
        "uid": int(uid),
        "item_id": int(item_id),
        "user_hp": int(user_hp),
        "change_hp": int(change_hp),
        "round": int(rnd),
    }


def _date_dir_for_group(g: Dict[str, Any]) -> str:
    rel = str(g.get("rel_dir") or "").strip().replace("\\", "/")
    m = re.search(r"(\d{4}_\d{2}_\d{2})", rel)
    if m:
        return m.group(1)
    return datetime.datetime.fromtimestamp(int(g["timestamp"])).strftime("%Y_%m_%d")


def make_share_code(g: Dict[str, Any]) -> str:
    return f"SEER-RP:{_date_dir_for_group(g)}/{g['key']}"


def parse_share_code(raw_text: str) -> Tuple[str, str, int]:
    """Parse share code / COS URL / match key into `(date_hint, match_key, timestamp)`.

    Accepts:
      - `SEER-RP:2026_12_30/88402221_258806935_1798609180`
      - `2026_12_30/88402221_258806935_1798609180`
      - `http://seer-cosuploader.61.com/seer/product/2026_12_30/88402221_258806935_1798609180_bp.replay`
      - `88402221_258806935_1798609180`
    """
    txt = str(raw_text or "").strip()
    if not txt:
        raise ValueError("请输入或粘贴对局分享码（例如 SEER-RP:2026_12_30/88402221_258806935_1798609180）")
    date_hint = ""
    match_key = ""
    m_full = _SHARE_CODE_FULL_RE.search(txt)
    if m_full:
        date_hint = m_full.group(1)
        match_key = m_full.group(2)
    else:
        m_key = _SHARE_CODE_KEY_RE.search(txt)
        if m_key:
            match_key = m_key.group(1)
    if not match_key:
        raise ValueError("未能识别有效的对局分享码，请确认格式为 SEER-RP:YYYY_MM_DD/uidA_uidB_时间戳")
    parts = match_key.split("_")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        raise ValueError("对局分享码中的对局编号格式无效")
    ts = int(parts[2])
    if not date_hint:
        try:
            date_hint = datetime.datetime.fromtimestamp(ts).strftime("%Y_%m_%d")
        except Exception:
            date_hint = datetime.datetime.now().strftime("%Y_%m_%d")
    return date_hint, match_key, ts


def _candidate_date_dirs(date_hint: str, timestamp: int) -> List[str]:
    cands: List[str] = []
    if date_hint:
        cands.append(date_hint)
    try:
        dt0 = datetime.datetime.fromtimestamp(int(timestamp))
        for delta in (0, 1, -1):
            dstr = (dt0 + datetime.timedelta(days=delta)).strftime("%Y_%m_%d")
            if dstr not in cands:
                cands.append(dstr)
    except Exception:
        pass
    return cands


class _CosKeepAliveClient:
    """Reusable HTTP/1.1 Keep-Alive direct client for `seer-cosuploader.61.com` (10x faster than per-chunk urllib)."""

    HOST = "seer-cosuploader.61.com"
    PREFIX = "/seer/product"

    def __init__(self, timeout: float = 6.0) -> None:
        self.timeout = timeout
        self._conn: Optional[http.client.HTTPConnection] = None

    def _ensure_conn(self) -> http.client.HTTPConnection:
        if self._conn is None:
            self._conn = http.client.HTTPConnection(self.HOST, 80, timeout=self.timeout)
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def __enter__(self) -> "_CosKeepAliveClient":
        return self

    def __exit__(self, *_args: Any) -> None:
        self.close()

    def get_bytes(self, date_dir: str, filename: str) -> Optional[bytes]:
        path = f"{self.PREFIX}/{date_dir}/{filename}"
        for attempt in range(2):
            try:
                conn = self._ensure_conn()
                conn.request(
                    "GET",
                    path,
                    headers={"User-Agent": "UnityPlayer/2022.3", "Connection": "keep-alive"},
                )
                resp = conn.getresponse()
                data = resp.read()
                if resp.status == 200:
                    return data
                if resp.status == 404:
                    return None
                return None
            except Exception:
                self.close()
                if attempt == 1:
                    return None
        return None


def _download_cos_file(
    client: _CosKeepAliveClient,
    date_dirs: List[str],
    filename: str,
    *,
    expect_magic: bool = True,
) -> Tuple[Optional[bytes], str]:
    for cd in date_dirs:
        data = client.get_bytes(cd, filename)
        if data is None:
            continue
        if expect_magic:
            if len(data) >= 21 and data[:4] == REPLAY_RECORD_MAGIC:
                return data, cd
        else:
            if len(data) >= 20:
                return data, cd
    return None, ""


def complete_replay_from_cos(
    data_root: str,
    match_key: str,
    record_root: str = "",
    *,
    max_chunks: int = 80,
) -> Dict[str, Any]:
    with _COS_COMPLETE_LOCK:
        _live, arch_root, groups = _merged_match_groups(data_root, record_root)
        g = groups.get(match_key)
        if not g:
            raise FileNotFoundError(f"未找到回放对局：{match_key}")

        files: Dict[str, str] = g["files"]
        num_chunks = sorted(int(k) for k in files.keys() if k.isdigit())
        for cidx in reversed(num_chunks[-3:]):
            w, tr = _parse_finish_chunk(open(files[str(cidx)], "rb").read())
            if w or tr:
                return {
                    "key": match_key,
                    "downloaded": 0,
                    "complete": True,
                    "winner_uid": w,
                    "rounds": tr,
                    "message": "该场回放已是完整终局版本，无需补全！",
                }

        date_dir = _date_dir_for_group(g)
        dst_dir = os.path.join(arch_root or archive_replay_root(data_root), date_dir)
        os.makedirs(dst_dir, exist_ok=True)
        cand_dates = _candidate_date_dirs(date_dir, int(g["timestamp"]))
        active_date = date_dir
        downloaded = 0
        next_idx = (num_chunks[-1] + 1) if num_chunks else 0
        winner_uid, total_rounds = 0, 0
        hit_end = False

        with _CosKeepAliveClient(timeout=6.0) as client:
            if "bp" not in files:
                bp_blob, hit_d = _download_cos_file(
                    client, cand_dates, f"{match_key}_bp.replay", expect_magic=False
                )
                if bp_blob:
                    active_date = hit_d or active_date
                    ge.atomic_write_bytes(os.path.join(dst_dir, f"{match_key}_bp.replay"), bp_blob)
                    downloaded += 1

            for step in range(max_chunks):
                n = next_idx + step
                fn = f"{match_key}_{n}.replay"
                dates_try = [active_date] if step > 0 else cand_dates
                blob, hit_d = _download_cos_file(client, dates_try, fn, expect_magic=True)
                if blob is None:
                    hit_end = True
                    break
                if hit_d:
                    active_date = hit_d
                out_fp = os.path.join(dst_dir, fn)
                ge.atomic_write_bytes(out_fp, blob)
                downloaded += 1
                w, tr = _parse_finish_chunk(blob)
                if w or tr:
                    winner_uid, total_rounds = w, tr
                    hit_end = True
                    break

        return {
            "key": match_key,
            "downloaded": downloaded,
            "complete": bool(winner_uid or total_rounds),
            "winner_uid": winner_uid,
            "rounds": total_rounds,
            "hit_end": hit_end,
            "message": (
                f"已从官服回放源补全 {downloaded} 个回合分片，完整战报与胜负已解锁！"
                if downloaded > 0
                else "官服回放源暂无更多后续分片（该场录像可能已过期或本就止步于此回合）。"
            ),
        }


def import_replay_by_share_code(
    data_root: str,
    raw_code: str,
    record_root: str = "",
    *,
    max_chunks: int = 80,
) -> Dict[str, Any]:
    """Download a full peak battle replay directly from Taomee public COS using a short share code.

    Requires ZERO game login state, ZERO cookies, and ZERO game process interaction!
    """
    date_hint, match_key, ts = parse_share_code(raw_code)
    cand_dates = _candidate_date_dirs(date_hint, ts)

    with _CosKeepAliveClient(timeout=8.0) as client:
        bp_blob, hit_d = _download_cos_file(
            client, cand_dates, f"{match_key}_bp.replay", expect_magic=False
        )
        c0_blob: Optional[bytes] = None
        if bp_blob is None:
            c0_blob, hit_d = _download_cos_file(
                client, cand_dates, f"{match_key}_0.replay", expect_magic=True
            )
            if c0_blob is None:
                raise FileNotFoundError(
                    f"官服回放源未找到该分享码对应的录像（{date_hint}/{match_key}），请检查分享码是否完整或该录像是否已被官方定期清理。"
                )

    active_date = hit_d or date_hint
    dst_dir = os.path.join(archive_replay_root(data_root), active_date)
    os.makedirs(dst_dir, exist_ok=True)
    initial_dl = 0
    if bp_blob is not None:
        ge.atomic_write_bytes(os.path.join(dst_dir, f"{match_key}_bp.replay"), bp_blob)
        initial_dl += 1
    if c0_blob is not None:
        ge.atomic_write_bytes(os.path.join(dst_dir, f"{match_key}_0.replay"), c0_blob)
        initial_dl += 1

    comp = complete_replay_from_cos(data_root, match_key, record_root=record_root, max_chunks=max_chunks)
    total_dl = initial_dl + int(comp.get("downloaded") or 0)
    share_code = f"SEER-RP:{active_date}/{match_key}"
    return {
        "ok": True,
        "key": match_key,
        "date_dir": active_date,
        "share_code": share_code,
        "downloaded": total_dl,
        "complete": bool(comp.get("complete")),
        "winner_uid": int(comp.get("winner_uid") or 0),
        "rounds": int(comp.get("rounds") or 0),
        "message": (
            f"免登录直拉成功！已从官服 COS 获取 {total_dl} 个分片（共 {comp.get('rounds') or '?'} 回合）并永久归档！"
            if total_dl > 0
            else "该场对局此前已完整保存在你的永久归档中！"
        ),
    }


def complete_all_incomplete_replays(
    data_root: str,
    record_root: str = "",
) -> Dict[str, Any]:
    """Batch-complete every partially buffered replay from Taomee public COS."""
    _live, _arch, groups = _merged_match_groups(data_root, record_root)
    checked = 0
    completed_now = 0
    total_chunks = 0
    already_complete = 0
    details: List[Dict[str, Any]] = []

    for key, g in sorted(groups.items(), key=lambda kv: -kv[1]["timestamp"]):
        files = g["files"]
        num_chunks = sorted(int(k) for k in files.keys() if k.isdigit())
        is_done = False
        for cidx in reversed(num_chunks[-3:]):
            try:
                w, tr = _parse_finish_chunk(open(files[str(cidx)], "rb").read())
                if w or tr:
                    is_done = True
                    break
            except Exception:
                pass
        if is_done:
            already_complete += 1
            continue
        checked += 1
        try:
            r = complete_replay_from_cos(data_root, key, record_root=record_root)
            dl = int(r.get("downloaded") or 0)
            total_chunks += dl
            if r.get("complete"):
                completed_now += 1
            details.append({"key": key, "downloaded": dl, "complete": bool(r.get("complete"))})
        except Exception as exc:
            details.append({"key": key, "error": str(exc)})

    if checked == 0:
        msg = f"全部 {already_complete} 场已留档回放都已是完整终局版本，无需补全！"
    else:
        msg = f"批量扫描 {checked} 场未完录像：本次补全 {total_chunks} 个分片，新解锁 {completed_now} 场完整终局战报！"
    return {
        "checked": checked,
        "completed_now": completed_now,
        "total_chunks_downloaded": total_chunks,
        "already_complete": already_complete,
        "details": details,
        "message": msg,
    }


class ReplayAutoWatcher:
    """Zero-CPU-overhead background file watcher for the game's live `record/` folder.

    100% pure file-system polling (zero memory reading, zero process injection, zero packet hooks):
      - Wakes every `poll_interval` seconds (default 2.5s).
      - Detects newly buffered `.replay` files in `%USERPROFILE%\\AppData\\LocalLow\\taomee\\赛尔号\\record`.
      - Immediately archives them permanently into `userdata/replay_archive/` so the game's
        `TryClearInvalidCache` can never wipe them.
      - Automatically pulls remaining chunks up to finish (`cmd 2596`) from Taomee public COS
        in the background — so the player only needs to click「回放」for 1~2 seconds and close it!
    """

    def __init__(
        self,
        data_root: str,
        *,
        enabled: bool = True,
        poll_interval: float = 2.5,
        log_fn: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.data_root = data_root
        self.poll_interval = max(1.0, float(poll_interval))
        self._log_fn = log_fn
        self._lock = threading.Lock()
        self._enabled = bool(enabled)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_sig: Optional[Tuple[int, int, float]] = None
        self._attempted_complete: set[str] = set()
        self._version = 0
        self._captured_count = 0
        self._completed_count = 0
        self._last_event = ""
        self._last_event_time = ""

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            t = threading.Thread(target=self._loop, name="SeerReplayAutoWatcher", daemon=True)
            self._thread = t
            t.start()

    def stop(self) -> None:
        self._stop.set()

    def set_enabled(self, enabled: bool) -> Dict[str, Any]:
        with self._lock:
            self._enabled = bool(enabled)
            if self._enabled:
                # Reset signature so re-enabling immediately checks live folder once
                self._last_sig = None
        return self.status()

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "enabled": self._enabled,
                "running": bool(self._thread and self._thread.is_alive()),
                "poll_interval": self.poll_interval,
                "version": self._version,
                "captured_count": self._captured_count,
                "completed_count": self._completed_count,
                "last_event": self._last_event,
                "last_event_time": self._last_event_time,
            }

    def _quick_live_signature(self, live_root: str) -> Tuple[int, int, float]:
        if not live_root or not os.path.isdir(live_root):
            return (0, 0, 0.0)
        cnt = 0
        total_sz = 0
        max_mt = 0.0
        try:
            for dirpath, _dns, fns in os.walk(live_root):
                for fn in fns:
                    if not fn.lower().endswith(".replay"):
                        continue
                    fp = os.path.join(dirpath, fn)
                    try:
                        st = os.stat(fp)
                        cnt += 1
                        total_sz += st.st_size
                        if st.st_mtime > max_mt:
                            max_mt = st.st_mtime
                    except OSError:
                        pass
        except OSError:
            pass
        return (cnt, total_sz, max_mt)

    def _record_event(self, msg: str, *, captured: int = 0, completed: int = 0) -> None:
        now_s = datetime.datetime.now().strftime("%H:%M:%S")
        with self._lock:
            self._version += 1
            self._captured_count += captured
            self._completed_count += completed
            self._last_event = msg
            self._last_event_time = now_s
        if self._log_fn:
            try:
                self._log_fn(msg)
            except Exception:
                pass

    def _tick_once(self) -> None:
        live_root = default_replay_root()
        sig = self._quick_live_signature(live_root)
        with self._lock:
            if not self._enabled:
                return
            if sig == self._last_sig:
                return
            self._last_sig = sig

        arch_root = archive_replay_root(self.data_root)
        copied = _sync_live_to_archive(live_root, arch_root)
        live_groups = _scan_match_groups(live_root)
        if not live_groups:
            return

        new_completed = 0
        new_chunks = 0
        last_key = ""
        for key, g in sorted(live_groups.items(), key=lambda kv: -kv[1]["timestamp"]):
            if self._stop.is_set():
                return
            with self._lock:
                if not self._enabled:
                    return
            if key in self._attempted_complete:
                continue
            # Check whether archive already has finish packet
            _l, _a, merged = _merged_match_groups(self.data_root, live_root)
            mg = merged.get(key)
            if not mg:
                continue
            files = mg["files"]
            num_chunks = sorted(int(k) for k in files.keys() if k.isdigit())
            done = False
            for cidx in reversed(num_chunks[-3:]):
                try:
                    w, tr = _parse_finish_chunk(open(files[str(cidx)], "rb").read())
                    if w or tr:
                        done = True
                        break
                except Exception:
                    pass
            if done:
                self._attempted_complete.add(key)
                continue
            try:
                r = complete_replay_from_cos(self.data_root, key, record_root=live_root)
                dl = int(r.get("downloaded") or 0)
                if r.get("complete") or r.get("hit_end"):
                    self._attempted_complete.add(key)
                if dl > 0:
                    new_chunks += dl
                    last_key = key
                if r.get("complete"):
                    new_completed += 1
                    last_key = key
            except Exception:
                pass

        if copied > 0 or new_chunks > 0 or new_completed > 0:
            if new_completed > 0:
                self._record_event(
                    f"🛡️ 后台蹲守已自动留档并补全 {new_completed} 场完整终局回放（拉取 {new_chunks} 个分片 · {last_key}）",
                    captured=max(1 if copied > 0 else 0, new_completed),
                    completed=new_completed,
                )
            elif copied > 0:
                self._record_event(
                    f"🛡️ 后台蹲守捕获新缓存分片（{copied} 个文件），已自动永久留档至 userdata/replay_archive/",
                    captured=1,
                )

    def _loop(self) -> None:
        # Initial brief delay so startup stays instant
        if self._stop.wait(1.2):
            return
        while not self._stop.is_set():
            try:
                if self._enabled:
                    self._tick_once()
            except Exception:
                pass
            self._stop.wait(self.poll_interval)


def _analyze_match_chunks(
    g: Dict[str, Any],
    self_uid: int,
    opp_uid: int,
    mon_map: Dict[str, Dict[str, Any]],
    skills_map: Optional[Dict[int, Dict[str, Any]]] = None,
    combat_db: Optional[Dict[str, Any]] = None,
    *,
    build_timeline: bool = False,
) -> Dict[str, Any]:
    files: Dict[str, str] = g["files"]
    uid_a, uid_b = g["uid_a"], g["uid_b"]
    uids = (uid_a, uid_b)
    bp_info = _parse_bp_replay(open(files["bp"], "rb").read()) if "bp" in files else {}
    ready_info = _parse_ready_chunk(open(files["0"], "rb").read(), uids) if "0" in files else {}
    cdb = combat_db or {"buffs": {}, "items": {}, "signs": {}}
    item_db = cdb.get("items") or {}

    ct_maps: Dict[int, Dict[int, int]] = {
        uid: dict((bp_info.get(uid) or {}).get("ct_to_pid") or {}) for uid in uids
    }
    active_pid: Dict[int, int] = {
        uid: int((ready_info.get(uid) or {}).get("first_pid") or 0) for uid in uids
    }

    def pet_name(pid: int) -> str:
        if not pid:
            return "未知精灵"
        return (mon_map.get(str(pid)) or {}).get("name") or f"#{pid}"

    def skill_name(sid: int) -> str:
        if sid <= 0:
            return ""
        if skills_map:
            ent = skills_map.get(sid) or skills_map.get(str(sid))  # type: ignore[arg-type]
            if isinstance(ent, dict) and ent.get("name"):
                return str(ent["name"])
        if sid >= 100000:
            st_nm = (cdb.get("move_stones") or {}).get(sid % 1000)
            if st_nm:
                return st_nm
        return f"技能 #{sid}"

    pet_stats: Dict[int, Dict[int, Dict[str, Any]]] = {}
    for u in uids:
        pet_stats[u] = {}
        bp = bp_info.get(u) or {}
        picked = list(bp.get("picked_pids") or [])
        fp0 = active_pid.get(u, 0)
        if fp0 and fp0 not in picked:
            picked.insert(0, fp0)
        for pid in picked:
            pet_stats[u][pid] = {
                "pid": str(pid),
                "name": pet_name(pid),
                "appeared": (pid == fp0),
                "alive": True,
                "hp": -1,
                "max_hp": 0,
                "total_damage": 0,
                "kills": 0,
                "ko_round": 0,
            }

    def ensure_pet(u: int, pid: int) -> Optional[Dict[str, Any]]:
        if not pid:
            return None
        d = pet_stats.setdefault(u, {})
        if pid not in d:
            d[pid] = {
                "pid": str(pid),
                "name": pet_name(pid),
                "appeared": True,
                "alive": True,
                "hp": -1,
                "max_hp": 0,
                "total_damage": 0,
                "kills": 0,
                "ko_round": 0,
            }
        return d[pid]

    num_chunks = sorted(int(k) for k in files.keys() if k.isdigit())
    winner_uid, total_rounds = 0, 0
    rounds_map: Dict[int, List[Dict[str, Any]]] = {}
    round_states: Dict[int, Dict[str, Dict[str, Any]]] = {}
    cur_round = 1
    # Track last known HP per (uid, pid) to detect extra fixed/percent/end-of-round HP changes!
    last_hp: Dict[Tuple[int, int], int] = {}

    for idx in num_chunks:
        if idx >= 1:
            cur_round = max(cur_round, idx)
        raw = open(files[str(idx)], "rb").read()
        switched_in_round: set = set()
        drank_in_round: Dict[int, str] = {}
        stage_start_snap: Dict[int, Dict[str, Any]] = {}
        stage_end_snap: Dict[int, Dict[str, Any]] = {}

        for cmd, _pkt_uid, _res, body in _iter_replay_packets(raw):
            if cmd == 2596 and len(body) >= 8:
                winner_uid, total_rounds = struct.unpack_from(">II", body, 0)
            elif cmd == 2595 and build_timeline:
                _brnd, stages = _parse_buff_refresh_packet(body)
                if stages:
                    # Capture earliest stage snapshot (for checking CC before acting) and latest stage (end-of-round buffs/stats!)
                    for p in (stages[0][1], stages[0][2]):
                        if p["uid"] in uids and p["uid"] not in stage_start_snap:
                            stage_start_snap[p["uid"]] = p
                    for p in (stages[-1][1], stages[-1][2]):
                        if p["uid"] in uids:
                            stage_end_snap[p["uid"]] = p
            elif cmd == 2406:
                ui = _parse_use_item_packet(body, uids)
                if ui:
                    u = ui["uid"]
                    item_name = item_db.get(ui["item_id"]) or f"药剂 #{ui['item_id']}"
                    drank_in_round[u] = item_name
                    pid = active_pid.get(u, 0)
                    ps_obj = ensure_pet(u, pid)
                    if ps_obj:
                        ps_obj["hp"] = ui["user_hp"]
                        if ui["user_hp"] > ps_obj["max_hp"]:
                            ps_obj["max_hp"] = ui["user_hp"]
                    if pid:
                        last_hp[(u, pid)] = ui["user_hp"]
                    if build_timeline:
                        rounds_map.setdefault(cur_round, []).append(
                            {
                                "kind": "item",
                                "uid": u,
                                "side": "self" if u == self_uid else "opp",
                                "pet_id": str(pid) if pid else "0",
                                "pet_name": pet_name(pid),
                                "item_id": ui["item_id"],
                                "item_name": item_name,
                                "gain_hp": ui["change_hp"],
                                "hp": ui["user_hp"],
                                "max_hp": ps_obj["max_hp"] if ps_obj else 0,
                            }
                        )
            elif cmd in (2407, 2504):
                cp = _parse_change_pet_packet(body, uids)
                if cp:
                    u = cp["uid"]
                    pid = cp["pet_id"]
                    switched_in_round.add(u)
                    if cp["pet_ct"]:
                        ct_maps.setdefault(u, {})[cp["pet_ct"]] = pid
                    active_pid[u] = pid
                    last_hp[(u, pid)] = cp["hp"]
                    ps_obj = ensure_pet(u, pid)
                    if ps_obj:
                        ps_obj["appeared"] = True
                        ps_obj["hp"] = cp["hp"]
                        ps_obj["max_hp"] = max(ps_obj["max_hp"], cp["max_hp"])
                        if cp["hp"] > 0:
                            ps_obj["alive"] = True
                    if build_timeline:
                        rounds_map.setdefault(cur_round, []).append(
                            {
                                "kind": "switch",
                                "uid": u,
                                "side": "self" if u == self_uid else "opp",
                                "pet_id": str(pid),
                                "pet_name": pet_name(pid),
                                "hp": cp["hp"],
                                "max_hp": cp["max_hp"],
                            }
                        )
            elif cmd == 2505:
                pair = _extract_use_skill_pair(body, uids, ct_maps)
                for order_idx, av in enumerate(pair):
                    u = av["uid"]
                    rnd = av["round"] if av["round"] > 0 else cur_round
                    cur_round = max(cur_round, rnd)
                    pid = (ct_maps.get(u) or {}).get(av["pet_ct"], active_pid.get(u, 0))
                    if pid:
                        active_pid[u] = pid

                    # Classify exact damage breakdown!
                    # - lost_hp: direct attack red damage (红伤)
                    # - real_hurt: true/fixed/pink damage (粉伤/固伤/真伤); when lost_hp == real_hurt > 0, it's red damage whose real HP deduction equals lost_hp (no separate pink tick)
                    red_dmg = av["lost_hp"]
                    pink_dmg = av["real_hurt"] if av["real_hurt"] != av["lost_hp"] else 0
                    # Check opponent's actual HP delta if extra percent/fixed/reflect damage occurred!
                    prev_self_hp = last_hp.get((u, pid), -1) if pid else -1
                    hp_delta = (av["remain_hp"] - prev_self_hp) if (prev_self_hp >= 0 and not av["is_ko"]) else 0
                    if pid:
                        last_hp[(u, pid)] = av["remain_hp"]

                    total_hit_dmg = red_dmg + pink_dmg
                    ps_obj = ensure_pet(u, pid)
                    if ps_obj:
                        ps_obj["appeared"] = True
                        if av["max_hp"] > 0:
                            ps_obj["max_hp"] = max(ps_obj["max_hp"], av["max_hp"])
                        ps_obj["hp"] = av["remain_hp"]
                        ps_obj["total_damage"] += total_hit_dmg
                        if av["is_ko"]:
                            ps_obj["alive"] = False
                            ps_obj["hp"] = 0
                            if not ps_obj["ko_round"]:
                                ps_obj["ko_round"] = rnd
                            killer_av = next((x for x in pair if x["uid"] != u), None)
                            if killer_av:
                                ku = killer_av["uid"]
                                kpid = (ct_maps.get(ku) or {}).get(killer_av["pet_ct"], active_pid.get(ku, 0))
                                kobj = ensure_pet(ku, kpid)
                                if kobj:
                                    kobj["kills"] += 1

                    if build_timeline:
                        # Determine exact reason when skill_id == 0 (never guess "受控" blindly!)
                        no_act_reason = ""
                        if av["skill_id"] <= 0:
                            if u in drank_in_round:
                                no_act_reason = f"喝水（{drank_in_round[u]}）"
                            elif u in switched_in_round:
                                no_act_reason = "本回合换宠上场"
                            elif av["is_ko"]:
                                no_act_reason = "先手阵亡未出招"
                            else:
                                # Check active hard-CC statuses from round-start 2595 or AttackValue status!
                                cc_list = []
                                st_src = (stage_start_snap.get(u) or {}).get("status") or av.get("status") or []
                                for s_idx, s_t in st_src:
                                    if s_idx in HARD_CC_STATUS_INDICES and 0 <= s_idx < len(ABNORMAL_STATUS_NAMES):
                                        cc_list.append(f"{ABNORMAL_STATUS_NAMES[s_idx]}({s_t})")
                                if cc_list:
                                    no_act_reason = f"被控无法出招：{' / '.join(cc_list)}"
                                else:
                                    no_act_reason = "待机 / 回合跳过"

                        rounds_map.setdefault(rnd, []).append(
                            {
                                "kind": "skill",
                                "order": order_idx + 1,
                                "uid": u,
                                "side": "self" if u == self_uid else "opp",
                                "pet_id": str(pid) if pid else "0",
                                "pet_name": pet_name(pid),
                                "skill_id": av["skill_id"],
                                "skill_name": skill_name(av["skill_id"]),
                                "no_act_reason": no_act_reason,
                                "atk_times": av["atk_times"],
                                "red_dmg": red_dmg,
                                "pink_dmg": pink_dmg,
                                "real_hurt": av["real_hurt"],
                                "damage": total_hit_dmg,
                                "gain_hp": av["gain_hp"],
                                "hp_delta": hp_delta,
                                "remain_hp": av["remain_hp"],
                                "max_hp": av["max_hp"] or (ps_obj["max_hp"] if ps_obj else 0),
                                "is_crit": av["is_crit"],
                                "ko": av["is_ko"],
                            }
                        )

        # Save end-of-round telemetry snapshot (stats, shields, abnormal statuses, turn/count effects, marks)
        if build_timeline and stage_end_snap and idx >= 1:
            r_snap: Dict[str, Dict[str, Any]] = {}
            for side_key, target_u in (("self", self_uid), ("opp", opp_uid)):
                if target_u in stage_end_snap:
                    r_snap[side_key] = _format_player_state_snapshot(stage_end_snap[target_u], cdb)
            if r_snap:
                round_states[cur_round] = r_snap

    is_complete = bool(winner_uid or total_rounds)
    if total_rounds <= 0:
        total_rounds = max(rounds_map.keys()) if rounds_map else max(0, len(num_chunks) - 1)

    def alive_count(u: int) -> int:
        arr = list((pet_stats.get(u) or {}).values())
        return sum(1 for x in arr if x["alive"]) if arr else 0

    self_alive = alive_count(self_uid)
    opp_alive = alive_count(opp_uid)

    if not is_complete:
        end_reason = f"仅缓存至第 {total_rounds} 回合（未播完）"
    else:
        loser_alive = opp_alive if winner_uid == self_uid else (self_alive if winner_uid == opp_uid else -1)
        if loser_alive == 0:
            end_reason = "全灭完胜"
        elif total_rounds >= 50:
            end_reason = "50回合判定"
        else:
            loser_side = "对手" if winner_uid == self_uid else "己方"
            end_reason = f"{loser_side}认输/提前结算"

    def build_player(u: int, include_pool_status: bool) -> Dict[str, Any]:
        bp = bp_info.get(u) or {}
        rd = ready_info.get(u) or {}
        picked_ids = list(bp.get("picked_pids") or [])
        if not picked_ids and rd.get("first_pid"):
            picked_ids = [int(rd["first_pid"])]
        p_map = pet_stats.get(u) or {}
        picked_roster = []
        for pid in picked_ids:
            st = p_map.get(pid)
            picked_roster.append(
                dict(st)
                if st
                else {
                    "pid": str(pid),
                    "name": pet_name(pid),
                    "appeared": False,
                    "alive": True,
                    "hp": -1,
                    "max_hp": 0,
                    "total_damage": 0,
                    "kills": 0,
                    "ko_round": 0,
                }
            )
        title_id = int(rd.get("title_id") or 0)
        t_rec = (cdb.get("titles") or {}).get(title_id) or {}
        suit_name = _resolve_suit_name(rd.get("cloth_ids") or [], cdb.get("suits") or {})
        res_p: Dict[str, Any] = {
            "uid": u,
            "nick": rd.get("nick") or f"UID {u}",
            "stars": bp.get("stars", 0),
            "is_host": bool(rd.get("is_host", False)),
            "suit_name": suit_name,
            "title_id": title_id,
            "title_name": t_rec.get("name") or (f"称号 #{title_id}" if title_id > 0 else ""),
            "title_desc": t_rec.get("desc") or "",
            "is_winner": winner_uid != 0 and winner_uid == u,
            "alive_count": alive_count(u),
            "total_pets": len(picked_roster),
            "picked": picked_roster,
            "banned": _enrich_pets(bp.get("banned_pids") or [], mon_map),
        }
        if include_pool_status:
            picked_set = set(picked_ids)
            banned_set = set(bp.get("banned_pids") or [])
            res_p["pool"] = [
                {
                    "pid": str(pid),
                    "name": pet_name(pid),
                    "status": "picked" if pid in picked_set else ("banned" if pid in banned_set else "bench"),
                }
                for pid in (bp.get("pool_pids") or [])
            ]
            # Build full 6-pet config sheets from cmd 2503!
            nat_db = cdb.get("natures") or {}
            tr_db = cdb.get("traits") or {}
            cfg_list: List[Dict[str, Any]] = []
            for p_raw in (rd.get("pets") or []):
                pid = int(p_raw["pid"])
                n_rec = nat_db.get(int(p_raw["nature_id"])) or {}
                tr_rec = _resolve_trait_info(p_raw.get("trait"), tr_db)
                raw_sks = p_raw.get("raw_skills") or []
                sk_out = []
                for idx_s, (sid, pp) in enumerate(raw_sks):
                    if sid <= 0:
                        continue
                    sk_out.append(
                        {
                            "id": sid,
                            "name": skill_name(sid),
                            "pp": pp,
                            "is_fifth": (idx_s == 4),
                        }
                    )
                st_cur = p_map.get(pid) or {}
                cfg_list.append(
                    {
                        "pid": str(pid),
                        "name": pet_name(pid),
                        "skin_id": int(p_raw.get("skin_id") or 0),
                        "level": int(p_raw.get("level") or 100),
                        "dv": int(p_raw.get("dv") or 0),
                        "nature_name": n_rec.get("name") or f"性格#{p_raw.get('nature_id', 0)}",
                        "nature_desc": n_rec.get("desc") or "",
                        "trait_name": tr_rec.get("name") or "",
                        "trait_star": int(tr_rec.get("star") or 0),
                        "trait_desc": tr_rec.get("desc") or "",
                        "stats": {
                            "hp": int(p_raw.get("max_hp") or 0),
                            "atk": int(p_raw.get("atk") or 0),
                            "def": int(p_raw.get("def") or 0),
                            "sp_atk": int(p_raw.get("sp_atk") or 0),
                            "sp_def": int(p_raw.get("sp_def") or 0),
                            "spd": int(p_raw.get("spd") or 0),
                        },
                        "evs": {
                            "hp": int(p_raw.get("ev_hp") or 0),
                            "atk": int(p_raw.get("ev_atk") or 0),
                            "def": int(p_raw.get("ev_def") or 0),
                            "sp_atk": int(p_raw.get("ev_sp_atk") or 0),
                            "sp_def": int(p_raw.get("ev_sp_def") or 0),
                            "spd": int(p_raw.get("ev_spd") or 0),
                        },
                        "skills": sk_out,
                        "alive": bool(st_cur.get("alive", True)),
                        "kills": int(st_cur.get("kills") or 0),
                        "total_damage": int(st_cur.get("total_damage") or 0),
                    }
                )
            res_p["configs"] = cfg_list
        return res_p

    out: Dict[str, Any] = {
        "is_complete": is_complete,
        "rounds": total_rounds,
        "winner_uid": winner_uid,
        "self_alive": self_alive,
        "opp_alive": opp_alive,
        "score_text": f"{self_alive} : {opp_alive}",
        "end_reason": end_reason,
        "self_player": build_player(self_uid, build_timeline),
        "opp_player": build_player(opp_uid, build_timeline),
    }
    if build_timeline:
        timeline = [
            {
                "round": r,
                "events": rounds_map[r],
                "states": round_states.get(r) or {},
            }
            for r in sorted(rounds_map.keys())
        ]
        out["timeline"] = timeline
        out["timeline_count"] = sum(len(x["events"]) for x in timeline)
    return out


def list_replays(
    game_root: str,
    data_root: str,
    record_root: str = "",
) -> Dict[str, Any]:
    live_root, arch_root, groups = _merged_match_groups(data_root, record_root)
    notes = _load_notes(data_root)
    mon_map = pas._load_monsters_map(game_root) if game_root else {}
    combat_db = _load_combat_meta_db(game_root) if game_root else None
    local_uid = _detect_local_uid(groups)

    matches: List[Dict[str, Any]] = []
    for key, g in sorted(groups.items(), key=lambda kv: -kv[1]["timestamp"]):
        uid_a, uid_b = g["uid_a"], g["uid_b"]
        self_uid = local_uid if local_uid in (uid_a, uid_b) else uid_b
        opp_uid = uid_a if self_uid == uid_b else uid_b

        ana = _analyze_match_chunks(g, self_uid, opp_uid, mon_map, combat_db=combat_db, build_timeline=False)
        dt_str = datetime.datetime.fromtimestamp(g["timestamp"]).strftime("%Y-%m-%d %H:%M:%S")
        note_rec = notes.get(key) or {}

        matches.append(
            {
                "key": key,
                "share_code": make_share_code(g),
                "time_str": dt_str,
                "timestamp": g["timestamp"],
                "rel_dir": g["rel_dir"],
                "chunk_count": len(g["files"]),
                "rounds": ana["rounds"],
                "total_bytes": g["total_bytes"],
                "winner_uid": ana["winner_uid"],
                "is_complete": ana["is_complete"],
                "self_alive": ana["self_alive"],
                "opp_alive": ana["opp_alive"],
                "score_text": ana["score_text"],
                "end_reason": ana["end_reason"],
                "archived": bool(g.get("archived")),
                "in_game_cache": bool(g.get("in_game_cache")),
                "self_player": ana["self_player"],
                "opp_player": ana["opp_player"],
                "custom_title": str(note_rec.get("title") or ""),
                "note": str(note_rec.get("note") or ""),
                "starred": bool(note_rec.get("starred", False)),
            }
        )

    return {
        "record_root": live_root,
        "archive_root": arch_root,
        "exists": os.path.isdir(live_root),
        "count": len(matches),
        "matches": matches,
    }


def get_replay_detail(
    game_root: str,
    data_root: str,
    match_key: str,
    record_root: str = "",
    *,
    auto_complete: bool = True,
) -> Dict[str, Any]:
    if auto_complete:
        try:
            complete_replay_from_cos(data_root, match_key, record_root=record_root)
        except Exception:
            pass

    _live, _arch, groups = _merged_match_groups(data_root, record_root)
    g = groups.get(match_key)
    if not g:
        raise FileNotFoundError(f"未找到回放对局：{match_key}")

    local_uid = _detect_local_uid(groups)
    uid_a, uid_b = g["uid_a"], g["uid_b"]
    self_uid = local_uid if local_uid in (uid_a, uid_b) else uid_b
    opp_uid = uid_a if self_uid == uid_b else uid_b

    mon_map = pas._load_monsters_map(game_root) if game_root else {}
    skills_map: Dict[int, Dict[str, Any]] = {}
    if game_root:
        try:
            skills_map = sfx._load_skills_db(game_root).get("moves") or {}
        except Exception:
            skills_map = {}
    combat_db = _load_combat_meta_db(game_root) if game_root else None

    ana = _analyze_match_chunks(
        g, self_uid, opp_uid, mon_map, skills_map, combat_db, build_timeline=True
    )
    ana["key"] = match_key
    ana["share_code"] = make_share_code(g)
    ana["time_str"] = datetime.datetime.fromtimestamp(g["timestamp"]).strftime("%Y-%m-%d %H:%M:%S")
    return ana


def save_replay_note(
    data_root: str,
    match_key: str,
    *,
    title: str = "",
    note: str = "",
    starred: bool = False,
) -> Dict[str, Any]:
    key = str(match_key or "").strip()
    if not key:
        raise ValueError("无效的对局标识")
    notes = _load_notes(data_root)
    notes[key] = {"title": title.strip()[:80], "note": note.strip()[:500], "starred": bool(starred)}
    _save_notes(data_root, notes)
    return {"ok": True, "key": key, "record": notes[key]}


def export_replay_zip_bytes(
    match_key: str,
    record_root: str = "",
    data_root: str = "",
) -> Tuple[bytes, str]:
    _live, _arch, groups = _merged_match_groups(data_root, record_root)
    g = groups.get(match_key)
    if not g:
        raise FileNotFoundError(f"未找到回放对局：{match_key}")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for suf, fp in sorted(g["files"].items()):
            zf.write(fp, arcname=os.path.basename(fp))
    return buf.getvalue(), f"SeerReplay_{match_key}.zip"


def import_replay_zip(
    zip_path: str,
    record_root: str = "",
    data_root: str = "",
) -> Dict[str, Any]:
    if not zip_path or not os.path.isfile(zip_path):
        raise FileNotFoundError("未找到所选回放压缩包")
    root = record_root.strip() or default_replay_root()
    dst_dir = os.path.join(root, "imported")
    os.makedirs(dst_dir, exist_ok=True)
    arch_dir = os.path.join(archive_replay_root(data_root), "imported") if data_root else ""
    if arch_dir:
        os.makedirs(arch_dir, exist_ok=True)
    imported_files: List[str] = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            bn = os.path.basename(info.filename)
            if not bn or not _MATCH_RE.match(bn):
                continue
            blob = zf.read(info)
            with open(os.path.join(dst_dir, bn), "wb") as dst:
                dst.write(blob)
            if arch_dir:
                with open(os.path.join(arch_dir, bn), "wb") as adst:
                    adst.write(blob)
            imported_files.append(bn)
    if not imported_files:
        raise ValueError("压缩包中未检测到有效的赛尔号 .replay 回放分片文件")
    return {
        "imported_count": len(imported_files),
        "target_dir": dst_dir,
        "message": f"已导入 {len(imported_files)} 个回放分片至本机缓存并永久归档，点此列表可查看战报详情！",
    }
