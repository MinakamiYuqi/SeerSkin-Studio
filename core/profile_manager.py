"""Local Multi-Profile Loadout Manager (本地多套整装方案一键秒切) for SeerSkin Studio v2.0.

Builds cleanly on top of `core/theme_pack.py` (`.seerskin` portable recipe engine) and
provides a unified `restore_all_modifications()` pipeline so players can:
  - Save their current active customizations as a named local profile (e.g. 整活奶龙套 / P5R巅峰套)
  - Import any `.seerskin` pack directly as a reusable profile slot
  - Switch between profiles with 1 click (atomic restore-all -> apply target profile)
  - Switch to the built-in "🧼 纯净官版（一键清空）" virtual slot at any time
  - Rename, overwrite/update, duplicate, export, or delete profiles
"""

from __future__ import annotations

import datetime
import json
import os
import shutil
import uuid
from typing import Any, Callable, Dict, List, Optional

from . import battle_result_studio as brs
from . import game_env as ge
from . import media_ui_studio as mus
from . import mintmark_studio as mms
from . import modes_engine as me
from . import profile_and_art_studio as pas
from . import skill_fx_studio as sfx
from . import skin_engine as se
from . import theme_pack as tp

LogFn = Callable[[str], None]

PROFILE_INDEX_FILE = "profiles_index.json"
OFFICIAL_CLEAN_ID = "__official_clean__"


class ProfileManagerError(RuntimeError):
    """Raised on local profile manager errors."""


def _profiles_dir(data_root: str) -> str:
    d = os.path.join(data_root, "profiles")
    os.makedirs(d, exist_ok=True)
    return d


def _index_path(data_root: str) -> str:
    return os.path.join(_profiles_dir(data_root), PROFILE_INDEX_FILE)


def _load_index(data_root: str) -> Dict[str, Any]:
    fp = _index_path(data_root)
    if os.path.isfile(fp):
        try:
            with open(fp, "r", encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict) and isinstance(d.get("profiles"), list):
                return d
        except Exception:
            pass
    return {"active_profile_id": "", "profiles": []}


def _save_index(data_root: str, idx: Dict[str, Any]) -> None:
    ge.atomic_write_json(_index_path(data_root), idx)


def restore_all_modifications(
    game_root: str,
    data_root: str,
    *,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Safely restore ALL active Studio modifications across every subsystem in dependency order.

    Order matters because shared bundles (e.g. `game_ui_battle`, `art_ui_common`) must be
    restored consistently without clobbering each other's rollback metadata.
    """
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise ProfileManagerError("请先设置有效的赛尔号游戏目录")

    steps_ok: List[str] = []
    steps_err: List[str] = []

    def _run(label: str, fn: Callable[[], Any]) -> None:
        try:
            fn()
            steps_ok.append(label)
        except Exception as e:
            steps_err.append(f"{label}: {e}")
            log(f"[还原警告] {label}: {e}")

    # 1. Battle Result P5R layout
    try:
        br_st = brs.load_battle_result_state(data_root)
        if isinstance(br_st, dict) and br_st.get("active"):
            _run("战斗结算排版", lambda: brs.restore_battle_result_layout(norm, data_root, log=log))
    except Exception:
        pass

    # 2. Avatar Dressup / Suits / Mounts / Follow / NoNo (v2.0 optional subsystem)
    try:
        from . import avatar_dressup_studio as ads

        av_st = ads.load_avatar_state(data_root)
        if isinstance(av_st, dict) and (av_st.get("entries") or []):
            _run("赛尔装扮/坐骑/NoNo", lambda: ads.restore_avatar_entry(norm, data_root, entry_id=None, log=log))
    except ImportError:
        pass
    except Exception as e:
        steps_err.append(f"赛尔装扮: {e}")

    # 3. Profile / Namecards / Avatars / Emojis / Pet Art / Dynamic Binds
    _run("名片/头像/表情/立绘", lambda: pas.restore_all_profile_art(norm, data_root, log=log))

    # 4. Mintmark Icons / Rarities / Frames
    _run("刻印贴图/品质/边框", lambda: mms.restore_mintmark_entry(norm, data_root, entry_id=None, log=log))

    # 5. Media / UI / Videos / BGM / Battle Scene / Lobby BG
    _run(
        "影音/背景/UI贴图",
        lambda: mus.restore_media_ui_entry(norm, data_root, entry_id=None, preserve_battle_audio=False, log=log),
    )

    # 6. Skill FX / Videos / Voice / Signboard
    _run("技能大招/配音/看板", lambda: sfx.restore_skill_fx_entry(norm, data_root, entry_id=None, log=log))

    # 7. Extended modes (Sumo / AutoCard / LittleHero)
    _run("苏摩/群星牌/小小精灵", lambda: me.ModesEngine(data_root).restore_all(norm, log=log))

    # 8. Core pet skins & heads
    _run("精灵模型与头像", lambda: se.SkinEngine(data_root).restore(norm, log=log))

    return {
        "restored_subsystems": steps_ok,
        "errors": steps_err,
        "ok": len(steps_err) == 0,
    }


def list_profiles(data_root: str) -> Dict[str, Any]:
    """Return built-in official clean slot + all user-saved local profiles."""
    pdir = _profiles_dir(data_root)
    idx = _load_index(data_root)
    active_id = str(idx.get("active_profile_id") or "")
    cleaned: List[Dict[str, Any]] = []
    dirty = False

    for rec in idx.get("profiles") or []:
        if not isinstance(rec, dict):
            dirty = True
            continue
        pid = str(rec.get("id") or "").strip()
        fname = str(rec.get("file") or f"{pid}.seerskin")
        fpath = os.path.join(pdir, fname)
        if not pid or not os.path.isfile(fpath):
            dirty = True
            continue
        item = dict(rec)
        item["pack_path"] = fpath
        item["size_bytes"] = os.path.getsize(fpath)
        item["is_active"] = (pid == active_id)
        cleaned.append(item)

    if dirty:
        idx["profiles"] = [
            {k: v for k, v in it.items() if k not in ("pack_path", "is_active")}
            for it in cleaned
        ]
        _save_index(data_root, idx)

    return {
        "active_profile_id": active_id,
        "profiles_dir": pdir,
        "official_slot": {
            "id": OFFICIAL_CLEAN_ID,
            "name": "纯净官版（一键清空）",
            "icon": "🧼",
            "note": "还原全部已生效的换肤、UI、背景、刻印与装扮修改，恢复 100% 官服原始外观（适合录屏或排障）。",
            "is_builtin": True,
            "is_active": (active_id == OFFICIAL_CLEAN_ID),
        },
        "profiles": cleaned,
    }


def save_current_as_profile(
    game_root: str,
    data_root: str,
    *,
    name: str,
    note: str = "",
    icon: str = "🎭",
    author: str = "",
    overwrite_id: str = "",
) -> Dict[str, Any]:
    """Snapshot current active customizations into a reusable local profile slot."""
    clean_name = (name or "").strip()[:50]
    if not clean_name:
        raise ProfileManagerError("请给整装方案起个名字（如：整活奶龙套 / P5R 巅峰套）")

    raw_bytes, _suggested, summary = tp.export_theme_pack_bytes(
        game_root,
        data_root,
        name=clean_name,
        author=author,
        note=note,
    )
    total_items = sum(int(v or 0) for v in (summary.get("counts") or {}).values())
    pdir = _profiles_dir(data_root)
    idx = _load_index(data_root)
    profiles = list(idx.get("profiles") or [])
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    target_id = (overwrite_id or "").strip()
    existing = next((p for p in profiles if str(p.get("id")) == target_id), None) if target_id else None
    if existing:
        pid = target_id
        fname = str(existing.get("file") or f"{pid}.seerskin")
    else:
        pid = "prof_" + uuid.uuid4().hex[:10]
        fname = f"{pid}.seerskin"

    fpath = os.path.join(pdir, fname)
    ge.atomic_write_bytes(fpath, raw_bytes)

    rec = {
        "id": pid,
        "name": clean_name,
        "icon": (icon or "🎭").strip()[:8] or "🎭",
        "note": (note or "").strip()[:200],
        "author": (author or "").strip()[:40],
        "file": fname,
        "created_at": existing.get("created_at", now_str) if existing else now_str,
        "updated_at": now_str,
        "size_bytes": len(raw_bytes),
        "total_items": total_items,
        "counts": summary.get("counts") or {},
        "preview_lines": summary.get("preview_lines") or [],
    }
    if existing:
        profiles = [rec if str(p.get("id")) == pid else p for p in profiles]
    else:
        profiles.insert(0, rec)

    idx["profiles"] = profiles
    idx["active_profile_id"] = pid
    _save_index(data_root, idx)
    return {
        "profile": rec,
        "warning": "当前可打包的生效修改为 0 项（已保存为空白方案）" if total_items == 0 else "",
        "message": f"已保存整装方案「{clean_name}」（包含 {total_items} 项配置）",
    }


def import_seerskin_as_profile(
    data_root: str,
    pack_path: str,
    *,
    name: str = "",
    icon: str = "📦",
) -> Dict[str, Any]:
    """Import an external `.seerskin` file into the local profiles library without applying yet."""
    info = tp.inspect_theme_pack(pack_path)
    pdir = _profiles_dir(data_root)
    idx = _load_index(data_root)
    profiles = list(idx.get("profiles") or [])
    pid = "prof_" + uuid.uuid4().hex[:10]
    fname = f"{pid}.seerskin"
    dst = os.path.join(pdir, fname)
    shutil.copy2(pack_path, dst)

    clean_name = (name or info.get("name") or "导入方案").strip()[:50]
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    total_items = sum(int(v or 0) for v in (info.get("counts") or {}).values())
    rec = {
        "id": pid,
        "name": clean_name,
        "icon": (icon or "📦").strip()[:8] or "📦",
        "note": str(info.get("note") or "")[:200],
        "author": str(info.get("author") or "")[:40],
        "file": fname,
        "created_at": now_str,
        "updated_at": now_str,
        "size_bytes": os.path.getsize(dst),
        "total_items": total_items,
        "counts": info.get("counts") or {},
        "preview_lines": info.get("preview_lines") or [],
    }
    profiles.insert(0, rec)
    idx["profiles"] = profiles
    _save_index(data_root, idx)
    return {"profile": rec, "message": f"已将「{clean_name}」收录到整装方案库"}


def update_profile_meta(
    data_root: str,
    profile_id: str,
    *,
    name: Optional[str] = None,
    note: Optional[str] = None,
    icon: Optional[str] = None,
) -> Dict[str, Any]:
    idx = _load_index(data_root)
    profiles = list(idx.get("profiles") or [])
    found = None
    for p in profiles:
        if str(p.get("id")) == profile_id:
            if name is not None and name.strip():
                p["name"] = name.strip()[:50]
            if note is not None:
                p["note"] = note.strip()[:200]
            if icon is not None and icon.strip():
                p["icon"] = icon.strip()[:8]
            p["updated_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            found = p
            break
    if not found:
        raise ProfileManagerError("未找到指定整装方案")
    idx["profiles"] = profiles
    _save_index(data_root, idx)
    return {"profile": found, "message": f"已更新方案「{found['name']}」"}


def delete_profile(data_root: str, profile_id: str) -> Dict[str, Any]:
    if profile_id == OFFICIAL_CLEAN_ID:
        raise ProfileManagerError("内置纯净官版槽位不可删除")
    pdir = _profiles_dir(data_root)
    idx = _load_index(data_root)
    profiles = list(idx.get("profiles") or [])
    target = next((p for p in profiles if str(p.get("id")) == profile_id), None)
    if not target:
        raise ProfileManagerError("未找到指定整装方案")
    fname = str(target.get("file") or f"{profile_id}.seerskin")
    fpath = os.path.join(pdir, fname)
    try:
        if os.path.isfile(fpath):
            os.remove(fpath)
    except OSError:
        pass
    idx["profiles"] = [p for p in profiles if str(p.get("id")) != profile_id]
    if idx.get("active_profile_id") == profile_id:
        idx["active_profile_id"] = ""
    _save_index(data_root, idx)
    return {"deleted_id": profile_id, "message": f"已删除方案「{target.get('name', profile_id)}」"}


def switch_profile(
    game_root: str,
    data_root: str,
    profile_id: str,
    *,
    clean_first: bool = True,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Atomically switch to a target profile (or OFFICIAL_CLEAN_ID)."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise ProfileManagerError("请先设置有效的赛尔号游戏目录")

    idx = _load_index(data_root)

    if profile_id == OFFICIAL_CLEAN_ID:
        log("[整装切换] 正在一键清空全部换肤修改，恢复纯净官版…")
        res = restore_all_modifications(norm, data_root, log=log)
        idx["active_profile_id"] = OFFICIAL_CLEAN_ID
        _save_index(data_root, idx)
        return {
            "profile_id": OFFICIAL_CLEAN_ID,
            "name": "纯净官版（一键清空）",
            "cleaned": True,
            "restore": res,
            "applied_count": 0,
            "skipped_count": 0,
            "message": "已切换至「🧼 纯净官版」，所有修改已恢复原版！",
        }

    pdir = _profiles_dir(data_root)
    target = next((p for p in (idx.get("profiles") or []) if str(p.get("id")) == profile_id), None)
    if not target:
        raise ProfileManagerError("未找到指定整装方案")
    fpath = os.path.join(pdir, str(target.get("file") or f"{profile_id}.seerskin"))
    if not os.path.isfile(fpath):
        raise ProfileManagerError("该方案的 .seerskin 数据文件已丢失")

    restore_res = None
    if clean_first:
        log(f"[整装切换] 第 1/2 步：先还原旧修改，避免残留冲突…")
        restore_res = restore_all_modifications(norm, data_root, log=log)

    log(f"[整装切换] 第 2/2 步：正在应用整装方案「{target.get('name')}」…")
    apply_res = tp.apply_theme_pack(norm, data_root, fpath, log=log)

    idx["active_profile_id"] = profile_id
    _save_index(data_root, idx)
    return {
        "profile_id": profile_id,
        "name": target.get("name", ""),
        "cleaned": clean_first,
        "restore": restore_res,
        "applied_count": apply_res.get("applied_count", 0),
        "skipped_count": apply_res.get("skipped_count", 0),
        "applied": apply_res.get("applied", []),
        "skipped": apply_res.get("skipped", []),
        "message": f"已一键切换至整装方案「{target.get('name', '')}」（生效 {apply_res.get('applied_count', 0)} 项）！",
    }
