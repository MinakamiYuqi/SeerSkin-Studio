"""Core clean-room skin swapping, custom mod workshop, backup & restore engine."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import io
import json
import os
import re
import threading
import time
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image
import UnityPy
from UnityPy.enums import TextureFormat

from . import config_tables as ct
from . import game_env as ge
from . import head_service as hs
from . import yoo_manifest as ym

PET_PKG = "PetAnimPackage"
HEAD_PKG = "DefaultPackage"
CONFIG_PKG = "ConfigPackage"
CONFIG_MONSTERS_ASSET = "Assets/Game/Configs/bytes/monsters.bytes"
PET_PREFAB_FMT = "Assets/Pets/%s.prefab"

LogFn = Callable[[str], None]


class SkinEngineError(RuntimeError):
    """Domain error raised for invalid input, missing cache, or safety blocks."""


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _clean_pid(pid: Any, label: str = "精灵序号") -> str:
    s = str(pid or "").strip()
    if not s.isdigit() or int(s) <= 0:
        raise SkinEngineError(f"{label}必须是正整数，收到: {pid!r}")
    return str(int(s))


class SkinEngine:
    """Clean-room, unrestricted YooAsset skin & modding engine."""

    def __init__(self, data_root: Optional[str] = None):
        self.data_root = os.path.abspath(data_root or ge.app_data_root())
        os.makedirs(self.data_root, exist_ok=True)
        self._lock = threading.RLock()
        self._catalog_cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}

    # ------------------------------------------------------------------
    # State, presets, swap plan paths
    # ------------------------------------------------------------------
    @property
    def state_file(self) -> str:
        return os.path.join(self.data_root, "backup", "active_swaps.json")

    @property
    def presets_file(self) -> str:
        return os.path.join(self.data_root, "presets.json")

    @property
    def plan_file(self) -> str:
        return os.path.join(self.data_root, "swap_plan.json")

    @property
    def head_cache_dir(self) -> str:
        return os.path.join(self.data_root, "head_cache")

    def load_active_swaps(self) -> List[Dict[str, Any]]:
        return list(ge.read_json(self.state_file, []))

    def save_active_swaps(self, records: List[Dict[str, Any]]) -> None:
        ge.atomic_write_json(self.state_file, records)

    def load_presets(self) -> List[Dict[str, Any]]:
        return list(ge.read_json(self.presets_file, []))

    def save_presets(self, presets: List[Dict[str, Any]]) -> None:
        ge.atomic_write_json(self.presets_file, presets)

    def load_swap_plan(self) -> List[Dict[str, Any]]:
        return list(ge.read_json(self.plan_file, []))

    def save_swap_plan(self, items: List[Dict[str, Any]]) -> None:
        ge.atomic_write_json(self.plan_file, items)

    def add_preset(self, name: str, target_pid: str, skin_pid: str, note: str = "") -> List[Dict[str, Any]]:
        name = name.strip()
        if not name:
            raise SkinEngineError("预设名称不能为空")
        t = _clean_pid(target_pid, "目标精灵序号")
        s = _clean_pid(skin_pid, "皮肤精灵序号")
        presets = self.load_presets()
        presets = [p for p in presets if p.get("name") != name]
        presets.append(
            {
                "name": name,
                "target": t,
                "skin": s,
                "note": note.strip(),
                "created_at": _now_str(),
            }
        )
        self.save_presets(presets)
        return presets

    def delete_preset(self, name: str) -> List[Dict[str, Any]]:
        presets = [p for p in self.load_presets() if p.get("name") != name]
        self.save_presets(presets)
        return presets

    def record_plan_entry(self, entry: Dict[str, Any]) -> None:
        plan = self.load_swap_plan()
        key = (entry.get("kind"), entry.get("target_pid"))
        plan = [x for x in plan if (x.get("kind"), x.get("target_pid")) != key]
        entry = dict(entry)
        entry["time"] = _now_str()
        plan.append(entry)
        self.save_swap_plan(plan)

    def remove_plan_index(self, index: int) -> List[Dict[str, Any]]:
        plan = self.load_swap_plan()
        if 0 <= index < len(plan):
            plan.pop(index)
            self.save_swap_plan(plan)
        return plan

    def clear_swap_plan(self) -> None:
        self.save_swap_plan([])

    # ------------------------------------------------------------------
    # Guardrails & backup helpers
    # ------------------------------------------------------------------
    def _ensure_game_writable(self, game_root: str) -> str:
        norm = ge.normalize_game_root(game_root)
        if not norm:
            raise SkinEngineError(f"无效的游戏目录（未找到 Seer_Data/yoo）: {game_root}")
        running = ge.detect_running_game_process()
        if running:
            raise SkinEngineError(f"检测到游戏进程 {running} 正在运行，请先关闭游戏再执行修改或还原！")
        return norm

    def _write_cache_bundle(self, cache_dir: str, data: bytes) -> Tuple[str, str, int, str]:
        fhash = ym.compute_md5(data)
        fcrc = ym.compute_crc32_hex(data)
        fsize = len(data)
        bdir, dpath, ipath = ym.bundle_cache_paths(cache_dir, fhash)
        os.makedirs(bdir, exist_ok=True)
        ge.atomic_write_bytes(dpath, data)
        ge.atomic_write_bytes(ipath, ym.build_cache_info_bytes(fcrc, fsize))
        return fhash, fcrc, fsize, bdir

    def _upsert_swap_record(
        self,
        records: List[Dict[str, Any]],
        *,
        version: str,
        package: str,
        target_pid: str,
        skin_pid: str,
        bundle: ym.BundleRecord,
        orig_backup_path: str,
        kind: str = "swap",
        new_fhash: str = "",
        extra: Optional[Dict[str, Any]] = None,
    ) -> None:
        # If this bundle was already modified earlier (shared bundle like head_20 or ConfigPackage),
        # inherit the earliest official original hash/crc/size/backup!
        orig_fhash = bundle.fhash
        orig_fcrc = bundle.fcrc
        orig_fsize = bundle.fsize
        orig_rel = os.path.relpath(orig_backup_path, os.path.join(self.data_root, "backup"))

        for r in records:
            if (
                r.get("version") == version
                and r.get("package") == package
                and r.get("bundle_name") == bundle.name
            ):
                orig_fhash = r["orig_fhash"]
                orig_fcrc = r["orig_fcrc"]
                orig_fsize = r["orig_fsize"]
                orig_rel = r["orig_bundle"]
                break

        now = _now_str()
        new_rec: Dict[str, Any] = {
            "version": version,
            "package": package,
            "target_pid": str(target_pid),
            "skin_pid": str(skin_pid),
            "bundle_name": bundle.name,
            "orig_fhash": orig_fhash,
            "orig_fcrc": orig_fcrc,
            "orig_fsize": int(orig_fsize),
            "orig_bundle": orig_rel,
            "new_fhash": str(new_fhash or ""),
            "kind": kind,
            "time": now,
        }
        if extra:
            new_rec["extra"] = extra

        # Remove stale older-version records for same (package, bundle_name, target_pid)
        records[:] = [
            r
            for r in records
            if not (
                r.get("package") == package
                and r.get("bundle_name") == bundle.name
                and r.get("target_pid") == str(target_pid)
                and r.get("version") != version
            )
        ]

        for idx, r in enumerate(records):
            if (
                r.get("version") == version
                and r.get("package") == package
                and r.get("bundle_name") == bundle.name
                and r.get("target_pid") == str(target_pid)
            ):
                records[idx] = new_rec
                return
        records.append(new_rec)

    def _snapshot_manifest(self, tag: str, mp: str, hp: str) -> None:
        ts = datetime.now().strftime("%Y%m%d%H%M%S_%f")
        snap_dir = os.path.join(self.data_root, "backup", "manifest_snapshots", f"{ts}_{tag}")
        os.makedirs(snap_dir, exist_ok=True)
        if os.path.isfile(mp):
            ge.atomic_copy_file(mp, os.path.join(snap_dir, os.path.basename(mp)))
        if os.path.isfile(hp):
            ge.atomic_copy_file(hp, os.path.join(snap_dir, os.path.basename(hp)))

    # ------------------------------------------------------------------
    # Live local catalog & head preview (zero third-party static zips!)
    # ------------------------------------------------------------------
    def get_monster_catalog(self, game_root: str, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """Build live pet catalog directly from local ConfigPackage/monsters.bytes."""
        norm = ge.normalize_game_root(game_root)
        if not norm:
            return []
        _, cfg_mp, _, _, cfg_m = ym.load_package_manifest(norm, CONFIG_PKG)
        mtime = os.path.getmtime(cfg_mp)
        cached = self._catalog_cache.get(norm)
        if not force_refresh and cached and cached[0] == mtime:
            return cached[1]

        _, cfg_cdir = ym.package_dirs(norm, CONFIG_PKG)
        cfg_hit = cfg_m.find_asset(CONFIG_MONSTERS_ASSET)
        if not cfg_hit:
            return []
        _, cfg_bundle = cfg_hit
        _, cfg_dpath, _ = ym.bundle_cache_paths(cfg_cdir, cfg_bundle.fhash)
        if not os.path.isfile(cfg_dpath):
            return []

        with open(cfg_dpath, "rb") as f:
            env = UnityPy.load(f.read())

        monsters: Dict[int, ct.MonsterEntry] = {}
        for obj in env.objects:
            if obj.type.name == "TextAsset":
                d = obj.read()
                if d.m_Name == "monsters":
                    monsters, _, _ = ct.parse_monsters_textasset_raw(obj.get_raw_data())
                    break

        # Cross-check PetAnimPackage & DefaultPackage for availability
        _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
        _, pet_cdir = ym.package_dirs(norm, PET_PKG)
        _, _, _, _, head_m = ym.load_package_manifest(norm, HEAD_PKG)
        _, head_cdir = ym.package_dirs(norm, HEAD_PKG)

        # Build reverse transform lookup so transformed models (e.g. 290003788 / 2900512) get clear Chinese names!
        transform_parent: Dict[int, ct.MonsterEntry] = {}
        for ent in monsters.values():
            if ent.transform:
                transform_parent[ent.transform] = ent

        # Also collect pet IDs present in PetAnimPackage that might not be in monsters.bytes (e.g. 29000xxxx / 15xxx)
        pet_ids_in_anim: set[int] = set()
        for apath, _ in pet_m.assets:
            m_re = re.match(r"^Assets/Pets/(\d+)\.prefab$", apath, re.IGNORECASE)
            if m_re:
                pet_ids_in_anim.add(int(m_re.group(1)))

        all_ids = sorted(set(monsters.keys()) | pet_ids_in_anim)
        items: List[Dict[str, Any]] = []
        for pid in all_ids:
            pid_s = str(pid)
            ent = monsters.get(pid)
            parent_ent = transform_parent.get(pid)
            if ent:
                display_name = ent.name
            elif parent_ent:
                display_name = f"{parent_ent.name}（变形后）"
            else:
                display_name = f"特殊模型 #{pid_s}"
            p_hit = pet_m.find_asset(PET_PREFAB_FMT % pid_s)
            has_model = False
            if p_hit:
                _, pb = p_hit
                _, pdp, _ = ym.bundle_cache_paths(pet_cdir, pb.fhash)
                has_model = os.path.isfile(pdp)
            h_hit = head_m.find_asset(hs.HEAD_ASSET_FMT % pid_s)
            has_head = False
            if h_hit:
                _, hb = h_hit
                _, hdp, _ = ym.bundle_cache_paths(head_cdir, hb.fhash)
                has_head = os.path.isfile(hdp)
            items.append(
                {
                    "id": pid_s,
                    "name": display_name,
                    "real_id": ent.real_id if ent else 0,
                    "transform": ent.transform if ent else 0,
                    "base_form_id": str(parent_ent.pet_id) if parent_ent else "",
                    "has_model": has_model,
                    "has_head": has_head,
                    "is_skin_range": pid > 6000 and not parent_ent,
                }
            )

        self._catalog_cache[norm] = (mtime, items)
        return items

    def get_head_png(self, game_root: str, pid: str, prefer_live: bool = False) -> Optional[bytes]:
        """Get PNG bytes for a pet head directly from local DefaultPackage (with disk cache)."""
        pid_s = str(pid).strip()
        if not pid_s.isdigit():
            return None
        os.makedirs(self.head_cache_dir, exist_ok=True)
        cache_path = os.path.join(self.head_cache_dir, f"{pid_s}.png")
        if not prefer_live and os.path.isfile(cache_path):
            with open(cache_path, "rb") as f:
                return f.read()
        norm = ge.normalize_game_root(game_root)
        if not norm:
            return None
        png = hs.extract_head_png_from_game(norm, pid_s)
        if png and not prefer_live:
            try:
                ge.atomic_write_bytes(cache_path, png)
            except OSError:
                pass
        return png

    # ------------------------------------------------------------------
    # PetAnimPackage bundle retargeting (works for normal swap & ANY custom .bundle!)
    # ------------------------------------------------------------------
    def retarget_pet_bundle_bytes(
        self,
        src_bundle_bytes: bytes,
        target_pid: str,
        target_bundle_name: str,
        source_prefab_path: Optional[str] = None,
    ) -> bytes:
        """Retarget any UnityFS pet AssetBundle so Unity loads it for target_pid."""
        env = UnityPy.load(src_bundle_bytes)
        target_path_lower = (PET_PREFAB_FMT % str(target_pid)).lower()
        ab_found = False

        for obj in env.objects:
            if obj.type.name != "AssetBundle":
                continue
            ab = obj.read()
            ab_found = True
            ab.m_Name = target_bundle_name

            new_container = []
            replaced = False
            src_lower = source_prefab_path.lower() if source_prefab_path else None

            for key, val in ab.m_Container:
                k_low = str(key).lower()
                if not replaced and (
                    (src_lower and k_low == src_lower)
                    or (src_lower is None and k_low.endswith(".prefab"))
                ):
                    new_container.append((target_path_lower, val))
                    replaced = True
                else:
                    new_container.append((key, val))

            # Fallback: if no .prefab key existed, retarget the first container entry
            if not replaced and new_container:
                _, first_val = new_container[0]
                new_container[0] = (target_path_lower, first_val)
                replaced = True

            if not replaced:
                raise SkinEngineError("来源 bundle 的 AssetBundle.m_Container 为空，无法重定位")

            ab.m_Container = new_container
            if hasattr(ab, "m_AssetBundleName"):
                ab.m_AssetBundleName = target_bundle_name
            ab.save()

        if not ab_found:
            raise SkinEngineError("来源文件不是包含 AssetBundle 对象的有效 UnityFS 模型包")

        # Rename internal CAB-<32-hex> archive ID so original pet & source skin never collide
        # when both are loaded in the same Unity game session!
        import hashlib as _hashlib
        old_cab = next((k for k in env.file.files.keys() if k.startswith("CAB-") and len(k) == 36), None)
        if old_cab:
            new_cab = "CAB-" + _hashlib.md5(f"seerskin_cab:{target_bundle_name}:{old_cab}".encode("utf-8")).hexdigest()
            if new_cab != old_cab:
                new_files = {}
                for k, v in list(env.file.files.items()):
                    nk = k.replace(old_cab, new_cab)
                    if hasattr(v, "name") and isinstance(v.name, str):
                        v.name = v.name.replace(old_cab, new_cab)
                    if hasattr(v, "objects"):
                        for o in v.objects.values():
                            if o.type.name == "Texture2D":
                                td = o.read()
                                if getattr(td, "m_StreamData", None) and old_cab in (td.m_StreamData.path or ""):
                                    td.m_StreamData.path = td.m_StreamData.path.replace(old_cab, new_cab)
                                    td.save()
                    new_files[nk] = v
                env.file.files = new_files

        return bytes(env.file.save(packer="lz4"))

    # ------------------------------------------------------------------
    # 1. Normal / batch skin swap
    # ------------------------------------------------------------------
    def swap_batch(
        self,
        game_root: str,
        items: Sequence[Tuple[str, str, Optional[str]]],
        *,
        sync_head: bool = True,
        record_plan: bool = True,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Transaction-level swap for 1 or many (target_pid, skin_pid, head_target_pid) pairs."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            normalized_items: List[Tuple[str, str, str]] = []
            for item in items:
                t = _clean_pid(item[0], "目标精灵序号")
                s = _clean_pid(item[1], "皮肤精灵序号")
                ht = _clean_pid(item[2], "头像目标序号") if len(item) > 2 and item[2] else t
                normalized_items.append((t, s, ht))

            pet_ver, pet_mp, pet_hp, pet_raw, pet_m = ym.load_package_manifest(norm, PET_PKG)
            _, pet_cdir = ym.package_dirs(norm, PET_PKG)
            head_ver, head_mp, head_hp, head_raw, head_m = ym.load_package_manifest(norm, HEAD_PKG)
            _, head_cdir = ym.package_dirs(norm, HEAD_PKG)

            records = self.load_active_swaps()
            pet_updates: Dict[str, Tuple[ym.BundleRecord, str, str, int]] = {}
            head_updates: Dict[str, Tuple[ym.BundleRecord, str, str, int]] = {}
            # Track chained modifications to the same shared head bundle
            head_live_bytes: Dict[str, bytes] = {}
            results: List[Dict[str, Any]] = []

            for target_pid, skin_pid, head_target in normalized_items:
                t_hit = pet_m.find_asset(PET_PREFAB_FMT % target_pid)
                s_hit = pet_m.find_asset(PET_PREFAB_FMT % skin_pid)
                if not t_hit:
                    raise SkinEngineError(f"PetAnimPackage 清单中未找到目标精灵 #{target_pid}")
                if not s_hit:
                    raise SkinEngineError(f"PetAnimPackage 清单中未找到皮肤精灵 #{skin_pid}")

                _, t_bundle = t_hit
                s_path, s_bundle = s_hit
                _, t_dpath, _ = ym.bundle_cache_paths(pet_cdir, t_bundle.fhash)
                _, s_dpath, _ = ym.bundle_cache_paths(pet_cdir, s_bundle.fhash)

                if not os.path.isfile(s_dpath):
                    raise SkinEngineError(
                        f"本地缺少皮肤精灵 #{skin_pid} 的缓存包 ({s_bundle.name})，请先在游戏图鉴查看一次该精灵以触发下载"
                    )

                # Preserve original target bundle before first modification
                if os.path.isfile(t_dpath):
                    orig_pet_bak = ge.preserve_original_bundle(self.data_root, PET_PKG, t_bundle.fhash, t_dpath)
                else:
                    orig_pet_bak = ge.original_bundle_backup_path(self.data_root, PET_PKG, t_bundle.fhash)

                log(f"[模型] 目标 #{target_pid} ({t_bundle.name}) <- 皮肤 #{skin_pid} ({s_bundle.name})")
                with open(s_dpath, "rb") as f:
                    src_bytes = f.read()

                new_pet_bytes = self.retarget_pet_bundle_bytes(
                    src_bytes,
                    target_pid=target_pid,
                    target_bundle_name=t_bundle.name,
                    source_prefab_path=s_path,
                )
                new_fhash, new_fcrc, new_fsize, _ = self._write_cache_bundle(pet_cdir, new_pet_bytes)
                pet_updates[t_bundle.name] = (t_bundle, new_fhash, new_fcrc, new_fsize)
                self._upsert_swap_record(
                    records,
                    version=pet_ver,
                    package=PET_PKG,
                    target_pid=target_pid,
                    skin_pid=skin_pid,
                    bundle=t_bundle,
                    orig_backup_path=orig_pet_bak,
                    kind="swap",
                    new_fhash=new_fhash,
                )
                log(f"[模型] 已生成新包: {new_fhash[:12]} ({new_fsize:,} B)")

                # Head sync (optional, graceful if head missing)
                head_synced = False
                if sync_head:
                    th_hit = head_m.find_asset(hs.HEAD_ASSET_FMT % head_target)
                    sh_hit = head_m.find_asset(hs.HEAD_ASSET_FMT % skin_pid)
                    if th_hit and sh_hit:
                        _, th_bundle = th_hit
                        _, sh_bundle = sh_hit
                        _, th_dpath, _ = ym.bundle_cache_paths(head_cdir, th_bundle.fhash)
                        _, sh_dpath, _ = ym.bundle_cache_paths(head_cdir, sh_bundle.fhash)
                        if os.path.isfile(th_dpath) and os.path.isfile(sh_dpath):
                            orig_head_bak = ge.preserve_original_bundle(
                                self.data_root, HEAD_PKG, th_bundle.fhash, th_dpath
                            )
                            if th_bundle.name not in head_live_bytes:
                                with open(th_dpath, "rb") as f:
                                    head_live_bytes[th_bundle.name] = f.read()
                            with open(sh_dpath, "rb") as f:
                                sh_bytes = f.read()
                            # If target and skin share the same head bundle, read from current live bytes
                            if sh_bundle.name == th_bundle.name:
                                sh_bytes = head_live_bytes[th_bundle.name]
                            updated_head = hs.swap_heads_in_bundle(
                                head_live_bytes[th_bundle.name],
                                {head_target: (sh_bytes, skin_pid)},
                            )
                            head_live_bytes[th_bundle.name] = updated_head
                            hh, hc, hsz, _ = self._write_cache_bundle(head_cdir, updated_head)
                            head_updates[th_bundle.name] = (th_bundle, hh, hc, hsz)
                            self._upsert_swap_record(
                                records,
                                version=head_ver,
                                package=HEAD_PKG,
                                target_pid=head_target,
                                skin_pid=skin_pid,
                                bundle=th_bundle,
                                orig_backup_path=orig_head_bak,
                                kind="swap",
                                new_fhash=hh,
                            )
                            head_synced = True
                            log(f"[头像] #{head_target} 已同步 <- #{skin_pid} ({hsz:,} B)")
                        else:
                            log(f"[头像] 跳过：本地未缓存 #{head_target} 或 #{skin_pid} 的头像包")

                results.append(
                    {
                        "target_pid": target_pid,
                        "skin_pid": skin_pid,
                        "head_target": head_target,
                        "new_model_hash": new_fhash,
                        "head_synced": head_synced,
                    }
                )
                if record_plan:
                    self.record_plan_entry(
                        {
                            "kind": "swap",
                            "target_pid": target_pid,
                            "skin_pid": skin_pid,
                            "head_target": head_target,
                            "sync_head": sync_head,
                        }
                    )

            # Atomically commit patched manifests + hashes
            if pet_updates:
                self._snapshot_manifest("pet_swap", pet_mp, pet_hp)
                new_pet_raw = ym.patch_manifest_bytes(pet_raw, list(pet_updates.values()))
                ge.atomic_write_bytes(pet_mp, new_pet_raw)
                ge.atomic_write_bytes(pet_hp, ym.compute_md5(new_pet_raw).encode("ascii"))
                log("[清单] PetAnimPackage 清单已更新")

            if head_updates:
                self._snapshot_manifest("head_swap", head_mp, head_hp)
                new_head_raw = ym.patch_manifest_bytes(head_raw, list(head_updates.values()))
                ge.atomic_write_bytes(head_mp, new_head_raw)
                ge.atomic_write_bytes(head_hp, ym.compute_md5(new_head_raw).encode("ascii"))
                log("[清单] DefaultPackage 清单已更新")

            self.save_active_swaps(records)
            log(f"换肤完成：共处理 {len(results)} 项，请启动/重启游戏生效！")
            return {"count": len(results), "items": results}

    def swap_pet(
        self,
        game_root: str,
        target_pid: str,
        skin_pid: str,
        *,
        sync_head: bool = True,
        head_target: Optional[str] = None,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        return self.swap_batch(
            game_root,
            [(target_pid, skin_pid, head_target)],
            sync_head=sync_head,
            log=log,
        )

    # ------------------------------------------------------------------
    # 2. Custom Mod Workshop: Export Textures -> Recolor -> Reimport!
    # ------------------------------------------------------------------
    def inspect_pet_bundle(self, game_root: str, pid: str) -> Dict[str, Any]:
        """Inspect a pet's PetAnimPackage bundle (type, textures, containers)."""
        norm = ge.normalize_game_root(game_root)
        if not norm:
            raise SkinEngineError("游戏目录无效")
        pid_s = _clean_pid(pid)
        _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
        _, pet_cdir = ym.package_dirs(norm, PET_PKG)
        hit = pet_m.find_asset(PET_PREFAB_FMT % pid_s)
        if not hit:
            raise SkinEngineError(f"未在 PetAnimPackage 找到精灵 #{pid_s}")
        apath, bundle = hit
        _, dpath, _ = ym.bundle_cache_paths(pet_cdir, bundle.fhash)
        if not os.path.isfile(dpath):
            raise SkinEngineError(f"精灵 #{pid_s} 本地未缓存 ({bundle.name})，请先在游戏里查看该精灵")

        with open(dpath, "rb") as f:
            env = UnityPy.load(f.read())

        textures: List[Dict[str, Any]] = []
        has_spine = False
        has_swf_clip = False
        for obj in env.objects:
            t = obj.type.name
            if t == "Texture2D":
                d = obj.read()
                textures.append(
                    {
                        "name": d.m_Name,
                        "path_id": str(obj.path_id),
                        "width": int(d.m_Width),
                        "height": int(d.m_Height),
                        "format": str(d.m_TextureFormat),
                    }
                )
            elif t == "TextAsset":
                d = obj.read()
                nm = str(d.m_Name).lower()
                if "skel" in nm or "atlas" in nm:
                    has_spine = True
            elif t == "MonoBehaviour":
                # Quick script check without requiring typetree
                try:
                    raw_b = obj.get_raw_data()
                    if b"SwfClipAsset" in raw_b:
                        has_swf_clip = True
                except Exception:
                    pass

        kind = "SPINE" if has_spine else ("FTRUNTIME" if (has_swf_clip or textures) else "EMPTY")
        return {
            "pid": pid_s,
            "asset_path": apath,
            "bundle_name": bundle.name,
            "fhash": bundle.fhash,
            "fsize": bundle.fsize,
            "kind": kind,
            "textures": textures,
        }

    def export_pet_textures(
        self,
        game_root: str,
        pid: str,
        out_dir: Optional[str] = None,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Export all Texture2D atlases of a pet bundle to PNG files for PS editing."""
        norm = ge.normalize_game_root(game_root)
        if not norm:
            raise SkinEngineError("游戏目录无效")
        pid_s = _clean_pid(pid)
        _, _, _, _, pet_m = ym.load_package_manifest(norm, PET_PKG)
        _, pet_cdir = ym.package_dirs(norm, PET_PKG)
        hit = pet_m.find_asset(PET_PREFAB_FMT % pid_s)
        if not hit:
            raise SkinEngineError(f"未找到精灵 #{pid_s}")
        _, bundle = hit
        _, dpath, _ = ym.bundle_cache_paths(pet_cdir, bundle.fhash)
        if not os.path.isfile(dpath):
            raise SkinEngineError(f"精灵 #{pid_s} 本地未缓存，无法导出贴图")

        if not out_dir:
            out_dir = os.path.join(self.data_root, "exports", f"pet_{pid_s}")
        os.makedirs(out_dir, exist_ok=True)

        with open(dpath, "rb") as f:
            env = UnityPy.load(f.read())

        exported: List[Dict[str, Any]] = []
        used_names: Dict[str, int] = {}
        for obj in env.objects:
            if obj.type.name != "Texture2D":
                continue
            d = obj.read()
            base = re.sub(r'[<>:"/\\|?*]', "_", d.m_Name or f"tex_{obj.path_id}")
            cnt = used_names.get(base, 0)
            used_names[base] = cnt + 1
            fname = f"{base}.png" if cnt == 0 else f"{base}_{obj.path_id}.png"
            out_path = os.path.join(out_dir, fname)
            d.image.save(out_path, format="PNG")
            exported.append(
                {
                    "name": d.m_Name,
                    "path_id": str(obj.path_id),
                    "file": out_path,
                    "filename": fname,
                    "width": int(d.m_Width),
                    "height": int(d.m_Height),
                    "format": str(d.m_TextureFormat),
                }
            )
            log(f"[导出贴图] {fname} ({d.m_Width}x{d.m_Height})")

        if not exported:
            raise SkinEngineError(f"精灵 #{pid_s} 的模型包中未包含 Texture2D 贴图")

        meta_path = os.path.join(out_dir, "export_meta.json")
        ge.atomic_write_json(
            meta_path,
            {
                "pid": pid_s,
                "bundle_name": bundle.name,
                "orig_fhash": bundle.fhash,
                "exported_at": _now_str(),
                "textures": exported,
            },
        )
        log(f"[导出完成] 共导出 {len(exported)} 张贴图到 {out_dir}")
        return {"pid": pid_s, "out_dir": out_dir, "textures": exported}

    def apply_recolored_textures(
        self,
        game_root: str,
        target_pid: str,
        texture_files: Dict[str, str],
        *,
        custom_head_png: Optional[bytes] = None,
        source_label: str = "",
        extra_meta: Optional[Dict[str, Any]] = None,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Re-import edited PNG texture atlas(es) back into target_pid's PetAnimPackage bundle.

        texture_files: {texture_m_Name_or_path_id: local_png_path}
        """
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            pid_s = _clean_pid(target_pid)
            if not texture_files:
                raise SkinEngineError("请至少提供一张要回填的 PNG 贴图")

            pet_ver, pet_mp, pet_hp, pet_raw, pet_m = ym.load_package_manifest(norm, PET_PKG)
            _, pet_cdir = ym.package_dirs(norm, PET_PKG)
            hit = pet_m.find_asset(PET_PREFAB_FMT % pid_s)
            if not hit:
                raise SkinEngineError(f"未找到精灵 #{pid_s}")
            _, t_bundle = hit
            _, t_dpath, _ = ym.bundle_cache_paths(pet_cdir, t_bundle.fhash)
            if not os.path.isfile(t_dpath):
                raise SkinEngineError(f"本地缺少精灵 #{pid_s} 缓存包")

            orig_bak = ge.preserve_original_bundle(self.data_root, PET_PKG, t_bundle.fhash, t_dpath)
            with open(t_dpath, "rb") as f:
                env = UnityPy.load(f.read())

            replaced_count = 0
            for obj in env.objects:
                if obj.type.name != "Texture2D":
                    continue
                tex = obj.read()
                png_path = texture_files.get(tex.m_Name) or texture_files.get(str(obj.path_id))
                if not png_path:
                    continue
                if not os.path.isfile(png_path):
                    raise SkinEngineError(f"找不到贴图文件: {png_path}")
                with Image.open(png_path) as im0:
                    im = im0.convert("RGBA")
                    # Preserve original atlas dimensions to keep UV coordinates 100% aligned
                    if im.size != (tex.m_Width, tex.m_Height):
                        log(
                            f"[提示] 贴图 {tex.m_Name} 尺寸 {im.size} 与原图 ({tex.m_Width}x{tex.m_Height}) 不同，已自动等比缩放对齐 UV"
                        )
                        im = im.resize((tex.m_Width, tex.m_Height), Image.Resampling.LANCZOS)
                    tex.set_image(im, target_format=TextureFormat.RGBA32)
                    tex.save()
                replaced_count += 1
                log(f"[回填贴图] 已替换 {tex.m_Name} <- {os.path.basename(png_path)}")

            if replaced_count == 0:
                raise SkinEngineError("没有任何贴图名称或 PathID 匹配目标精灵包内的 Texture2D")

            new_bytes = bytes(env.file.save(packer="lz4"))
            fhash, fcrc, fsize, _ = self._write_cache_bundle(pet_cdir, new_bytes)

            self._snapshot_manifest(f"recolor_{pid_s}", pet_mp, pet_hp)
            new_pet_raw = ym.patch_manifest_bytes(pet_raw, [(t_bundle, fhash, fcrc, fsize)])
            ge.atomic_write_bytes(pet_mp, new_pet_raw)
            ge.atomic_write_bytes(pet_hp, ym.compute_md5(new_pet_raw).encode("ascii"))

            records = self.load_active_swaps()
            meta = dict(extra_meta or {})
            meta.setdefault("tex_files", {k: os.path.abspath(v) for k, v in texture_files.items()})
            self._upsert_swap_record(
                records,
                version=pet_ver,
                package=PET_PKG,
                target_pid=pid_s,
                skin_pid=source_label or "custom_recolor",
                bundle=t_bundle,
                orig_backup_path=orig_bak,
                kind="builtin_skin" if meta.get("builtin_skin_id") else "recolor",
                new_fhash=fhash,
                extra=meta,
            )
            self.save_active_swaps(records)

            head_done = False
            if custom_head_png:
                self.install_custom_head(norm, pid_s, custom_head_png, log=log)
                head_done = True

            log(f"[改色完成] 精灵 #{pid_s} 共替换 {replaced_count} 张贴图 ({fsize:,} B)，重启游戏生效")
            return {
                "target_pid": pid_s,
                "replaced_count": replaced_count,
                "new_model_hash": fhash,
                "new_model_size": fsize,
                "head_synced": head_done,
            }

    # ------------------------------------------------------------------
    # 3. Custom Mod Workshop: Install ANY custom .bundle (NO SHA256 whitelist!)
    # ------------------------------------------------------------------
    def install_custom_bundle(
        self,
        game_root: str,
        target_pid: str,
        bundle_path: str,
        *,
        custom_head_png: Optional[bytes] = None,
        source_label: str = "",
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Install ANY custom UnityFS .bundle onto target_pid with automatic container retargeting."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            pid_s = _clean_pid(target_pid)
            if not os.path.isfile(bundle_path):
                raise SkinEngineError(f"自定义模型文件不存在: {bundle_path}")

            with open(bundle_path, "rb") as f:
                src_bytes = f.read()

            if not src_bytes.startswith(b"UnityFS"):
                raise SkinEngineError("该文件不是有效的 UnityFS AssetBundle（文件头不是 UnityFS）")

            pet_ver, pet_mp, pet_hp, pet_raw, pet_m = ym.load_package_manifest(norm, PET_PKG)
            _, pet_cdir = ym.package_dirs(norm, PET_PKG)
            hit = pet_m.find_asset(PET_PREFAB_FMT % pid_s)
            if not hit:
                raise SkinEngineError(f"PetAnimPackage 清单中未找到目标精灵 #{pid_s}")
            _, t_bundle = hit
            _, t_dpath, _ = ym.bundle_cache_paths(pet_cdir, t_bundle.fhash)
            if os.path.isfile(t_dpath):
                orig_bak = ge.preserve_original_bundle(self.data_root, PET_PKG, t_bundle.fhash, t_dpath)
            else:
                orig_bak = ge.original_bundle_backup_path(self.data_root, PET_PKG, t_bundle.fhash)

            label = source_label.strip() or os.path.basename(bundle_path)
            log(f"[自制导入] 目标 #{pid_s} ({t_bundle.name}) <- {label} ({len(src_bytes):,} B)")

            new_bytes = self.retarget_pet_bundle_bytes(
                src_bytes,
                target_pid=pid_s,
                target_bundle_name=t_bundle.name,
                source_prefab_path=None,
            )
            fhash, fcrc, fsize, _ = self._write_cache_bundle(pet_cdir, new_bytes)

            self._snapshot_manifest(f"custom_bundle_{pid_s}", pet_mp, pet_hp)
            new_pet_raw = ym.patch_manifest_bytes(pet_raw, [(t_bundle, fhash, fcrc, fsize)])
            ge.atomic_write_bytes(pet_mp, new_pet_raw)
            ge.atomic_write_bytes(pet_hp, ym.compute_md5(new_pet_raw).encode("ascii"))

            records = self.load_active_swaps()
            self._upsert_swap_record(
                records,
                version=pet_ver,
                package=PET_PKG,
                target_pid=pid_s,
                skin_pid=f"bundle:{label}",
                bundle=t_bundle,
                orig_backup_path=orig_bak,
                kind="custom_bundle",
                new_fhash=fhash,
                extra={"source_path": os.path.abspath(bundle_path)},
            )
            self.save_active_swaps(records)

            head_done = False
            if custom_head_png:
                self.install_custom_head(norm, pid_s, custom_head_png, log=log)
                head_done = True

            self.record_plan_entry(
                {
                    "kind": "custom_bundle",
                    "target_pid": pid_s,
                    "bundle_path": os.path.abspath(bundle_path),
                    "source_label": label,
                }
            )
            log(f"[自制导入] 成功写入 {fhash[:12]} ({fsize:,} B)，已纳入一键还原")
            return {
                "target_pid": pid_s,
                "source_label": label,
                "new_model_hash": fhash,
                "new_model_size": fsize,
                "head_synced": head_done,
            }

    # ------------------------------------------------------------------
    # 4. Custom Mod Workshop: Inject arbitrary PNG head
    # ------------------------------------------------------------------
    def install_custom_head(
        self,
        game_root: str,
        target_pid: str,
        png_bytes: bytes,
        *,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Inject any PNG image as 200x200 RGBA32 into DefaultPackage head bundle."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            pid_s = _clean_pid(target_pid)
            head_ver, head_mp, head_hp, head_raw, head_m = ym.load_package_manifest(norm, HEAD_PKG)
            _, head_cdir = ym.package_dirs(norm, HEAD_PKG)
            hit = head_m.find_asset(hs.HEAD_ASSET_FMT % pid_s)
            if not hit:
                raise SkinEngineError(f"DefaultPackage 清单中未找到精灵 #{pid_s} 的头像")
            _, h_bundle = hit
            _, h_dpath, _ = ym.bundle_cache_paths(head_cdir, h_bundle.fhash)
            if not os.path.isfile(h_dpath):
                raise SkinEngineError(f"本地未缓存头像包 {h_bundle.name}")

            orig_bak = ge.preserve_original_bundle(self.data_root, HEAD_PKG, h_bundle.fhash, h_dpath)
            with open(h_dpath, "rb") as f:
                orig_bytes = f.read()

            new_head_bytes = hs.inject_png_into_head_bundle(orig_bytes, pid_s, png_bytes)
            fhash, fcrc, fsize, _ = self._write_cache_bundle(head_cdir, new_head_bytes)

            self._snapshot_manifest(f"custom_head_{pid_s}", head_mp, head_hp)
            new_head_raw = ym.patch_manifest_bytes(head_raw, [(h_bundle, fhash, fcrc, fsize)])
            ge.atomic_write_bytes(head_mp, new_head_raw)
            ge.atomic_write_bytes(head_hp, ym.compute_md5(new_head_raw).encode("ascii"))

            records = self.load_active_swaps()
            self._upsert_swap_record(
                records,
                version=head_ver,
                package=HEAD_PKG,
                target_pid=pid_s,
                skin_pid="custom_png_head",
                bundle=h_bundle,
                orig_backup_path=orig_bak,
                kind="custom_head",
                new_fhash=fhash,
            )
            self.save_active_swaps(records)
            log(f"[头像注入] 精灵 #{pid_s} 自定义 200x200 头像已写入 ({fsize:,} B)")
            return {"target_pid": pid_s, "new_head_hash": fhash, "new_head_size": fsize}

    # ------------------------------------------------------------------
    # 5. Special Call Swap (ConfigPackage monsters.bytes + pet_skin_poly)
    # ------------------------------------------------------------------
    def install_special_call(
        self,
        game_root: str,
        target_pid: str,
        real_id: str,
        transform_id: Optional[str] = None,
        *,
        extra_monster_ids: Optional[List[str]] = None,
        poly_updates: Optional[Dict[int, str]] = None,
        head_pairs: Optional[List[Tuple[str, str]]] = None,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Modify ConfigPackage monsters.bytes (RealId/Transform) & pet_skin_poly + optional heads."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            t_pid = int(_clean_pid(target_pid, "目标精灵序号"))
            r_id = int(_clean_pid(real_id, "借用本体模型序号"))
            tr_id = int(_clean_pid(transform_id, "借用变形模型序号")) if transform_id else None

            cfg_ver, cfg_mp, cfg_hp, cfg_raw, cfg_m = ym.load_package_manifest(norm, CONFIG_PKG)
            _, cfg_cdir = ym.package_dirs(norm, CONFIG_PKG)
            cfg_hit = cfg_m.find_asset(CONFIG_MONSTERS_ASSET)
            if not cfg_hit:
                raise SkinEngineError("ConfigPackage 中未找到 monsters.bytes")
            _, cfg_bundle = cfg_hit
            _, cfg_dpath, _ = ym.bundle_cache_paths(cfg_cdir, cfg_bundle.fhash)
            if not os.path.isfile(cfg_dpath):
                raise SkinEngineError("本地缺少 ConfigPackage 缓存文件")

            orig_cfg_bak = ge.preserve_original_bundle(self.data_root, CONFIG_PKG, cfg_bundle.fhash, cfg_dpath)
            with open(cfg_dpath, "rb") as f:
                cfg_env = UnityPy.load(f.read())

            monster_edits: Dict[int, Dict[str, int]] = {t_pid: {"real_id": r_id}}
            if tr_id is not None:
                monster_edits[t_pid]["transform"] = tr_id
            for eid in extra_monster_ids or []:
                eid_int = int(_clean_pid(eid))
                monster_edits[eid_int] = {"real_id": r_id}
                if tr_id is not None:
                    monster_edits[eid_int]["transform"] = tr_id

            patched_m = False
            patched_p = False
            for obj in cfg_env.objects:
                if obj.type.name != "TextAsset":
                    continue
                d = obj.read()
                if d.m_Name == "monsters":
                    new_m_raw = ct.patch_monsters_textasset_raw(obj.get_raw_data(), monster_edits)
                    obj.set_raw_data(new_m_raw)
                    patched_m = True
                    log(f"[配置] monsters.bytes 已更新 {list(monster_edits.keys())} -> RealId={r_id}, Transform={tr_id}")
                elif d.m_Name == "pet_skin_poly" and poly_updates:
                    new_p_raw = ct.patch_poly_textasset_raw(obj.get_raw_data(), poly_updates)
                    obj.set_raw_data(new_p_raw)
                    patched_p = True
                    log(f"[配置] pet_skin_poly 已更新索引 {poly_updates}")

            if not patched_m:
                raise SkinEngineError("未在 ConfigPackage 中定位到 monsters TextAsset")

            new_cfg_bytes = bytes(cfg_env.file.save(packer="lz4"))
            ch, cc, csz, _ = self._write_cache_bundle(cfg_cdir, new_cfg_bytes)
            self._snapshot_manifest(f"special_call_{t_pid}", cfg_mp, cfg_hp)
            new_cfg_raw = ym.patch_manifest_bytes(cfg_raw, [(cfg_bundle, ch, cc, csz)])
            ge.atomic_write_bytes(cfg_mp, new_cfg_raw)
            ge.atomic_write_bytes(cfg_hp, ym.compute_md5(new_cfg_raw).encode("ascii"))

            records = self.load_active_swaps()
            self._upsert_swap_record(
                records,
                version=cfg_ver,
                package=CONFIG_PKG,
                target_pid=str(t_pid),
                skin_pid=str(r_id),
                bundle=cfg_bundle,
                orig_backup_path=orig_cfg_bak,
                kind="special_call",
                new_fhash=ch,
                extra={"transform_id": int(tr_id) if tr_id is not None else 0},
            )

            # Optional head sync pairs
            if head_pairs:
                head_ver, head_mp, head_hp, head_raw, head_m = ym.load_package_manifest(norm, HEAD_PKG)
                _, head_cdir = ym.package_dirs(norm, HEAD_PKG)
                head_live: Dict[str, bytes] = {}
                head_updates: Dict[str, Tuple[ym.BundleRecord, str, str, int]] = {}
                for h_target, h_src in head_pairs:
                    ht_s = _clean_pid(h_target)
                    hs_s = _clean_pid(h_src)
                    th_hit = head_m.find_asset(hs.HEAD_ASSET_FMT % ht_s)
                    sh_hit = head_m.find_asset(hs.HEAD_ASSET_FMT % hs_s)
                    if not (th_hit and sh_hit):
                        continue
                    _, th_b = th_hit
                    _, sh_b = sh_hit
                    _, th_dp, _ = ym.bundle_cache_paths(head_cdir, th_b.fhash)
                    _, sh_dp, _ = ym.bundle_cache_paths(head_cdir, sh_b.fhash)
                    if not (os.path.isfile(th_dp) and os.path.isfile(sh_dp)):
                        continue
                    orig_hb = ge.preserve_original_bundle(self.data_root, HEAD_PKG, th_b.fhash, th_dp)
                    if th_b.name not in head_live:
                        with open(th_dp, "rb") as f:
                            head_live[th_b.name] = f.read()
                    with open(sh_dp, "rb") as f:
                        sb = f.read()
                    if sh_b.name == th_b.name:
                        sb = head_live[th_b.name]
                    head_live[th_b.name] = hs.swap_heads_in_bundle(head_live[th_b.name], {ht_s: (sb, hs_s)})
                    hh, hc, hsz, _ = self._write_cache_bundle(head_cdir, head_live[th_b.name])
                    head_updates[th_b.name] = (th_b, hh, hc, hsz)
                    self._upsert_swap_record(
                        records,
                        version=head_ver,
                        package=HEAD_PKG,
                        target_pid=ht_s,
                        skin_pid=hs_s,
                        bundle=th_b,
                        orig_backup_path=orig_hb,
                        kind="special_call",
                        new_fhash=hh,
                    )
                if head_updates:
                    self._snapshot_manifest(f"special_head_{t_pid}", head_mp, head_hp)
                    new_hr = ym.patch_manifest_bytes(head_raw, list(head_updates.values()))
                    ge.atomic_write_bytes(head_mp, new_hr)
                    ge.atomic_write_bytes(head_hp, ym.compute_md5(new_hr).encode("ascii"))
                    log(f"[头像] 已同步 {len(head_pairs)} 项配套头像")

            self.save_active_swaps(records)
            return {
                "target_pid": str(t_pid),
                "real_id": str(r_id),
                "transform_id": str(tr_id) if tr_id is not None else "",
                "poly_patched": patched_p,
                "new_config_hash": ch,
            }

    # ------------------------------------------------------------------
    # 6. Restore (single pet or all) with byte-exact verification
    # ------------------------------------------------------------------
    def _fetch_official_manifest(self, package: str, version: str, timeout: float = 8.0) -> Optional[ym.ParsedManifest]:
        url = f"{ge.OFFICIAL_CDN_ROOT}/{package}/PackageManifest_{package}_{version}.bytes"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
        return ym.parse_manifest_bytes(raw)

    def restore(
        self,
        game_root: str,
        *,
        only_pid: Optional[str] = None,
        try_official_cdn: bool = True,
        log: LogFn = print,
    ) -> Dict[str, Any]:
        """Restore modified bundles & manifests back to exact official original bytes."""
        with self._lock:
            norm = self._ensure_game_writable(game_root)
            records = self.load_active_swaps()
            if not records:
                log("当前没有活跃的换肤记录，无需还原。")
                return {"restored_pets": 0, "remaining_records": 0}

            only_s = _clean_pid(only_pid) if only_pid else None
            if only_s:
                target_recs = [r for r in records if str(r.get("target_pid")) == only_s]
                keep_recs = [r for r in records if str(r.get("target_pid")) != only_s]
            else:
                target_recs = list(records)
                keep_recs = []

            if not target_recs:
                log(f"未找到精灵 #{only_s} 的活跃换肤记录。")
                return {"restored_pets": 0, "remaining_records": len(records)}

            # Group by package
            by_pkg: Dict[str, List[Dict[str, Any]]] = {}
            for r in target_recs:
                by_pkg.setdefault(r["package"], []).append(r)

            restored_pids: set[str] = set()
            still_kept: List[Dict[str, Any]] = list(keep_recs)

            for pkg, pkg_recs in by_pkg.items():
                ver, mp, hp, raw, manifest = ym.load_package_manifest(norm, pkg)
                _, cdir = ym.package_dirs(norm, pkg)

                official_manifest: Optional[ym.ParsedManifest] = None
                if try_official_cdn:
                    try:
                        official_manifest = self._fetch_official_manifest(pkg, ver)
                        log(f"[{pkg}] 已联网核对服务器官方清单 v{ver}")
                    except Exception as e:
                        log(f"[{pkg}] 离线模式/无法连接官方清单，将使用本地原包备份还原 ({e})")

                # Bundles still referenced by keep_recs (shared head/config bundles during single restore)
                shared_active_bundles = {
                    (r["package"], r["bundle_name"]) for r in keep_recs
                }

                updates: Dict[str, Tuple[ym.BundleRecord, str, str, int]] = {}
                for r in pkg_recs:
                    bname = r["bundle_name"]
                    tpid = str(r["target_pid"])
                    if only_s and (pkg, bname) in shared_active_bundles:
                        log(
                            f"[{pkg}] 提示：包 {bname} 与其他已换肤精灵共享，已保留该包共享态（执行「全部还原」可彻底恢复官方包）"
                        )
                        continue

                    cur_bundle = manifest.bundle_by_name.get(bname)
                    if cur_bundle is None:
                        log(f"[{pkg}] 清单中已不存在 {bname}（可能游戏已周更），跳过该条记录")
                        restored_pids.add(tpid)
                        continue

                    # Determine official orig metadata
                    off_b = official_manifest.bundle_by_name.get(bname) if official_manifest else None
                    orig_fhash = off_b.fhash if off_b else r["orig_fhash"]
                    orig_fcrc = off_b.fcrc if off_b else r["orig_fcrc"]
                    orig_fsize = off_b.fsize if off_b else int(r["orig_fsize"])

                    # Ensure original __data & __info exist in CacheBundleFiles
                    bdir, dpath, ipath = ym.bundle_cache_paths(cdir, orig_fhash)
                    need_copy = True
                    if os.path.isfile(dpath) and os.path.getsize(dpath) == orig_fsize:
                        with open(dpath, "rb") as f:
                            if ym.compute_md5(f.read()) == orig_fhash:
                                need_copy = False
                    if need_copy:
                        bak_abs = os.path.join(self.data_root, "backup", r["orig_bundle"])
                        if not os.path.isfile(bak_abs):
                            bak_abs = ge.original_bundle_backup_path(self.data_root, pkg, orig_fhash)
                        if os.path.isfile(bak_abs):
                            os.makedirs(bdir, exist_ok=True)
                            ge.atomic_copy_file(bak_abs, dpath)
                            ge.atomic_write_bytes(ipath, ym.build_cache_info_bytes(orig_fcrc, orig_fsize))
                        else:
                            log(f"[{pkg}] 警告：原包缓存与备份均缺失 ({orig_fhash[:12]})，仍将还原清单指针以便游戏自动补下")
                    elif not os.path.isfile(ipath):
                        ge.atomic_write_bytes(ipath, ym.build_cache_info_bytes(orig_fcrc, orig_fsize))

                    updates[bname] = (cur_bundle, orig_fhash, orig_fcrc, orig_fsize)
                    restored_pids.add(tpid)
                    log(f"[{pkg}] 已还原精灵 #{tpid} ({bname} -> {orig_fhash[:12]})")

                if updates:
                    new_raw = ym.patch_manifest_bytes(raw, list(updates.values()))
                    ge.atomic_write_bytes(mp, new_raw)
                    ge.atomic_write_bytes(hp, ym.compute_md5(new_raw).encode("ascii"))

            self.save_active_swaps(still_kept)
            log(f"还原完成：共恢复 {len(restored_pids)} 只精灵，剩余活跃记录 {len(still_kept)} 条")
            return {"restored_pets": len(restored_pids), "remaining_records": len(still_kept)}

    # ------------------------------------------------------------------
    # 7. Live status inspection, single-pet reload & weekly plan reapply
    # ------------------------------------------------------------------
    def inspect_active_live_status(self, game_root: str) -> Dict[str, Dict[str, Any]]:
        """Inspect whether each active pet swap in active_swaps.json is genuinely active in current game manifests."""
        norm = ge.normalize_game_root(game_root)
        records = self.load_active_swaps()
        if not norm or not records:
            return {}

        pkg_state: Dict[str, Tuple[str, ym.ParsedManifest, str]] = {}
        for pkg in (PET_PKG, HEAD_PKG, CONFIG_PKG):
            try:
                ver, _, _, _, m = ym.load_package_manifest(norm, pkg)
                _, cdir = ym.package_dirs(norm, pkg)
                pkg_state[pkg] = (ver, m, cdir)
            except Exception:
                pass

        by_pid: Dict[str, List[Dict[str, Any]]] = {}
        for r in records:
            by_pid.setdefault(str(r.get("target_pid", "")), []).append(r)

        out: Dict[str, Dict[str, Any]] = {}
        for pid, recs in by_pid.items():
            all_live = True
            reason = "已生效"
            for r in recs:
                pkg = r.get("package", "")
                st = pkg_state.get(pkg)
                if not st:
                    all_live = False
                    reason = f"未找到 {pkg} 清单"
                    break
                live_ver, live_m, cdir = st
                b = live_m.bundle_by_name.get(r.get("bundle_name", ""))
                if not b:
                    all_live = False
                    reason = "清单中缺少对应资源包"
                    break
                # Check version & hash match
                rec_new = str(r.get("new_fhash") or "")
                rec_orig = str(r.get("orig_fhash") or "")
                if live_ver != r.get("version"):
                    all_live = False
                    reason = f"游戏已周更至新版本 ({live_ver})"
                    break
                # For PetAnimPackage (1-pet-1-bundle), exact new_fhash check; for shared bundles (heads/config),
                # ensure hash is not reverted back to official orig_fhash
                if pkg == PET_PKG:
                    if rec_new and b.fhash != rec_new:
                        all_live = False
                        reason = "清单哈希已被覆盖"
                        break
                    if not rec_new and b.fhash == rec_orig:
                        all_live = False
                        reason = "已恢复官方原包"
                        break
                else:
                    if b.fhash == rec_orig:
                        all_live = False
                        reason = f"{pkg} 已恢复官方原包"
                        break
                _, dp, _ = ym.bundle_cache_paths(cdir, b.fhash)
                if not os.path.isfile(dp):
                    all_live = False
                    reason = "本地缓存文件缺失"
                    break
            out[pid] = {"live": all_live, "reason": reason}
        return out

    def reload_active_pet(self, game_root: str, target_pid: str, log: LogFn = print) -> Dict[str, Any]:
        """Force-reload one active pet swap (handles normal swap, builtin Nailong, custom bundle, recolor & special call)."""
        from . import builtin_skins as bskins

        norm = self._ensure_game_writable(game_root)
        pid_s = _clean_pid(target_pid, "目标精灵序号")
        records = [r for r in self.load_active_swaps() if str(r.get("target_pid")) == pid_s]
        if not records:
            raise SkinEngineError(f"未在已生效列表中找到精灵 #{pid_s}")

        # Prefer model/config record over head-only record
        primary = next((r for r in records if r.get("package") in (PET_PKG, CONFIG_PKG)), records[0])
        kind = primary.get("kind", "swap")
        extra = primary.get("extra") or {}
        has_head = any(r.get("package") == HEAD_PKG for r in records)

        # 1) Author built-in skin (explicit or auto-matched for legacy Nailong records)
        builtin_id = extra.get("builtin_skin_id")
        if not builtin_id and kind == "recolor":
            for cat_item in bskins.list_builtin_skins(None):
                if str(cat_item.get("pid")) == pid_s:
                    builtin_id = cat_item["id"]
                    break
        if builtin_id:
            res = bskins.apply_builtin_skin(self, norm, str(builtin_id), sync_head=bool(extra.get("sync_head", True)), log=log)
            return {"target_pid": pid_s, "mode": "builtin_skin", "detail": res}

        # 2) Normal swap
        if kind == "swap":
            skin_pid = str(primary.get("skin_pid", ""))
            if not skin_pid.isdigit():
                raise SkinEngineError(f"精灵 #{pid_s} 缺少有效的来源皮肤序号")
            res = self.swap_batch(
                norm,
                [(pid_s, skin_pid, pid_s if has_head else None)],
                record_plan=False,
                log=log,
            )
            return {"target_pid": pid_s, "mode": "swap", "detail": res}

        # 3) Custom .bundle
        if kind == "custom_bundle":
            spath = str(extra.get("source_path") or "")
            if not spath or not os.path.isfile(spath):
                raise SkinEngineError(f"找不到原始自制模型文件：{spath}")
            res = self.install_custom_bundle(norm, pid_s, spath, log=log)
            return {"target_pid": pid_s, "mode": "custom_bundle", "detail": res}

        # 4) Recolor (from saved texture files or exported parts folder)
        if kind == "recolor":
            tex_files = extra.get("tex_files") or {}
            valid_files = {k: v for k, v in tex_files.items() if os.path.isfile(str(v))}
            if valid_files:
                res = self.apply_recolored_textures(norm, pid_s, valid_files, log=log)
                return {"target_pid": pid_s, "mode": "recolor", "detail": res}
            raise SkinEngineError(f"精灵 #{pid_s} 的改色源贴图已不在原路径，请在自制工坊中重新回填")

        # 5) Special call (multi-form ConfigPackage)
        if kind == "special_call":
            r_id = int(str(primary.get("skin_pid", "0")) or 0)
            tf_id = int(extra.get("transform_id", 0) or 0)
            if r_id > 0 and tf_id > 0:
                res = self.special_call_swap(norm, int(pid_s), r_id, tf_id, sync_heads=has_head, log=log)
                return {"target_pid": pid_s, "mode": "special_call", "detail": res}
            raise SkinEngineError(f"精灵 #{pid_s} 缺少多形态变形参数，请在「多形态改调用」页重新应用")

        raise SkinEngineError(f"暂不支持重载类型为 {kind} 的记录")

    def reapply_swap_plan(self, game_root: str, log: LogFn = print) -> Dict[str, Any]:
        from . import builtin_skins as bskins

        plan = self.load_swap_plan()
        normal_batch: List[Tuple[str, str, Optional[str]]] = []
        builtin_items: List[Dict[str, Any]] = []
        custom_bundles: List[Dict[str, Any]] = []
        for entry in plan:
            ek = entry.get("kind")
            if ek == "swap":
                normal_batch.append(
                    (entry["target_pid"], entry["skin_pid"], entry.get("head_target"))
                )
            elif ek == "builtin_skin":
                builtin_items.append(entry)
            elif ek == "custom_bundle":
                custom_bundles.append(entry)

        total = 0
        if normal_batch:
            res = self.swap_batch(game_root, normal_batch, record_plan=False, log=log)
            total += res["count"]
        for bi in builtin_items:
            try:
                bskins.apply_builtin_skin(
                    self,
                    game_root,
                    str(bi["skin_id"]),
                    sync_head=bool(bi.get("sync_head", True)),
                    log=log,
                )
                total += 1
            except Exception as e:
                log(f"[跳过] 内置皮肤 {bi.get('title', bi.get('skin_id'))} 重施失败: {e}")
        for cb in custom_bundles:
            if os.path.isfile(cb.get("bundle_path", "")):
                self.install_custom_bundle(
                    game_root,
                    cb["target_pid"],
                    cb["bundle_path"],
                    source_label=cb.get("source_label", ""),
                    log=log,
                )
                total += 1
            else:
                log(f"[跳过] 自制模型文件已不存在: {cb.get('bundle_path')}")
        return {"reapplied": total}

    # ------------------------------------------------------------------
    # 8. Official read-only package consistency check
    # ------------------------------------------------------------------
    def _check_one_package(self, game_root: str, pkg: str) -> Dict[str, Any]:
        t0 = time.monotonic()
        pdir = os.path.join(game_root, "Seer_Data", "yoo", pkg)
        if not os.path.isdir(pdir):
            return {"package": pkg, "status": "MISSING", "version": "", "diff_count": 0, "diff_names": [], "elapsed_ms": 0}
        try:
            ver, mp, hp, raw_local, local_m = ym.load_package_manifest(game_root, pkg)
            local_md5 = ym.compute_md5(raw_local)
        except Exception as e:
            return {"package": pkg, "status": "LOCAL_ERROR", "version": "", "error": str(e), "diff_count": 0, "diff_names": [], "elapsed_ms": int((time.monotonic() - t0) * 1000)}

        # Fast path: compare .hash with official CDN
        hash_url = f"{ge.OFFICIAL_CDN_ROOT}/{pkg}/PackageManifest_{pkg}_{ver}.hash"
        try:
            req = urllib.request.Request(hash_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                official_hash = resp.read().decode("utf-8", errors="ignore").strip().lower()
            if official_hash == local_md5:
                return {
                    "package": pkg,
                    "status": "OFFICIAL",
                    "version": ver,
                    "local_count": len(local_m.bundles),
                    "diff_count": 0,
                    "diff_names": [],
                    "elapsed_ms": int((time.monotonic() - t0) * 1000),
                }
            # Detailed diff
            off_m = self._fetch_official_manifest(pkg, ver, timeout=12)
            diffs = []
            if off_m:
                for b in local_m.bundles:
                    ob = off_m.bundle_by_name.get(b.name)
                    if ob is None or ob.fhash != b.fhash or ob.fcrc != b.fcrc or ob.fsize != b.fsize:
                        diffs.append(b.name)
            return {
                "package": pkg,
                "status": "MODIFIED",
                "version": ver,
                "local_count": len(local_m.bundles),
                "diff_count": len(diffs),
                "diff_names": diffs[:30],
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
            }
        except Exception as e:
            return {
                "package": pkg,
                "status": "OFFLINE",
                "version": ver,
                "local_count": len(local_m.bundles),
                "diff_count": 0,
                "diff_names": [],
                "error": str(e),
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
            }

    def check_official_packages(self, game_root: str) -> List[Dict[str, Any]]:
        norm = ge.normalize_game_root(game_root)
        if not norm:
            raise SkinEngineError("无效的游戏目录")
        with ThreadPoolExecutor(max_workers=5) as ex:
            return list(ex.map(lambda p: self._check_one_package(norm, p), ym.YOO_PACKAGES))
